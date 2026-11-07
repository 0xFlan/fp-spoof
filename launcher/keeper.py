"""Hold a browsing session's persona between commands.

``fps browse`` runs one command per process, and CDP emulation belongs to the
session that sent it: when a command's socket closes, the page goes back to the
stock browser.  A page that computes after the command returned -- a fingerprint
test on a timer, a worker started late, a request whose promise resolves later --
was therefore measured as stock Chrome while every command reported success.

This module is the holder.  ``browse open`` starts it as a detached process, so
it outlives the command that created the session.  It attaches to the page,
applies the persona, installs the worker coverage, and re-applies whenever the
page stops reporting the persona -- which is what a page sees after a command's
override went away.

Commands attach and act without applying anything themselves.  Chrome allows one
locale override per target at a time: a second session's
``Emulation.setLocaleOverride`` is rejected with "Another locale override is
already in effect", so two holders cannot coexist.  One keeper, held for the
whole session, is the way to have the persona survive the command.

A tab that navigates keeps the override: it belongs to the target, not the
document.  A worker that starts while nothing else is attached is paused and
configured by the installer this keeper owns, so it does not have to wait for
the next command either.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from launcher.cdp import CDPError
from launcher.ws import SocketCDP, WebSocketError, http_json

# Everything an emulation override controls that a page can read back.  The user
# agent is not enough: `Emulation.clearDeviceMetricsOverride` leaves the user
# agent in place and takes the viewport with it, so a keeper watching the user
# agent alone reported the persona while the page measured the host window.
CHECK_JS = r"""JSON.stringify({
  ua: navigator.userAgent,
  tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
  screen: [screen.width, screen.height],
  avail: [screen.availWidth, screen.availHeight],
  inner: [innerWidth, innerHeight],
  dpr: devicePixelRatio
})"""


class Keeper:
    """Keep one page reporting the persona, and keep its workers covered."""

    def __init__(self, cdp: Any, persona: Dict[str, Any], source: str,
                 interval: float = 0.5,
                 apply: Optional[Callable[[], Any]] = None) -> None:
        from launcher.worker_targets import WorkerTargets

        self.cdp = cdp
        self.persona = persona
        self.source = source
        self.interval = interval
        self.applied = False
        # The reading the page gave after the last successful apply.  Drift from
        # it is what "the persona is gone" means, whatever part went missing.
        self.held: Optional[Dict[str, Any]] = None
        self.applied_at: Optional[str] = None
        # Called with what happened, so `fps browse state` can show a session
        # whose keeper is alive but has never managed to apply the persona.
        self.heartbeat: Optional[Callable[[Dict[str, Any]], None]] = None
        self._apply = apply or self._send_apply
        self._next_check = 0.0
        self._last_error: Optional[str] = None
        self.workers = WorkerTargets(cdp, persona, self.sources)

    # -- the two halves ----------------------------------------------------

    def sources(self) -> Any:
        from launcher.worker_targets import SOURCES_JS

        try:
            return self.cdp.evaluate(SOURCES_JS)
        except (CDPError, WebSocketError):
            return None

    def _send_apply(self) -> None:
        from launcher.launch import apply_persona_overrides

        apply_persona_overrides(lambda method, params: self.cdp.call(method, params),
                                self.persona, self.source)

    # -- what a tick does --------------------------------------------------

    def install(self) -> int:
        """Configure workers, then put the persona on the page."""
        configured = self.workers.install()
        self.restore()
        return configured

    def read(self) -> Optional[Dict[str, Any]]:
        """What the page reports now, or ``None`` if it could not be read."""
        try:
            raw = self.cdp.evaluate(CHECK_JS)
        except (CDPError, WebSocketError):
            return None
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                return None
        return raw if isinstance(raw, dict) else None

    def matches(self) -> bool:
        """Whether the page still reads exactly as it did after the last apply.

        Comparing against the recorded reading rather than the persona's own
        values keeps this honest about facts the persona does not name: the
        emulated viewport height is the window minus its frame, which no persona
        field states, and a page that lost only that had to be caught anyway.
        """
        if self.held is None:
            return False
        return self.read() == self.held

    def restore(self) -> bool:
        try:
            self._apply()
        except (CDPError, WebSocketError) as exc:
            # Most likely a command's session is holding the locale override at
            # this instant.  Nothing is wrong with the keeper; try next tick.
            # Report the first of each failure: an apply that keeps failing used
            # to be indistinguishable from a page that never needed one.
            message = str(exc)
            if message != self._last_error:
                self._last_error = message
                print("keeper: apply failed, retrying: %s" % message, file=sys.stderr)
            self._beat(message)
            return False
        self._last_error = None
        # Record what the page says with the persona in place, so the next tick
        # can tell a page that kept it from one that lost any part of it.
        reading = self.read()
        if reading is not None:
            self.held = reading
        self.applied = True
        self.applied_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self._beat(None)
        return True

    def _beat(self, error: Optional[str]) -> None:
        """Write down this tick's outcome, if anyone is listening."""
        if self.heartbeat is not None:
            self.heartbeat({"applied_at": self.applied_at, "held": self.held,
                            "error": error})

    def tick(self, now: Optional[float] = None) -> bool:
        """Pump worker targets, and re-apply if the page lost the persona."""
        self.workers.pump(budget=0.2)
        now = time.time() if now is None else now
        if self.applied:
            if now < self._next_check:
                return False
            self._next_check = now + self.interval
            if self.matches():
                return False
        return self.restore()

    def run(self, alive: Callable[[], bool], sleep: float = 0.05) -> None:
        while alive():
            self.tick()
            time.sleep(sleep)


# --------------------------------------------------------------------------
# process
# --------------------------------------------------------------------------

def write_heartbeat(name: str, payload: Dict[str, Any]) -> None:
    """Record what the keeper last did, where the next command can read it.

    The file is not named ``.json`` because ``list_sessions`` scans that suffix
    for session state; a heartbeat is about a session, not one of them.
    """
    from launcher import browse

    path = browse.sessions_dir() / name / "keeper.status"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name("keeper.status.tmp")
        temporary.write_text(json.dumps(payload, indent=2, default=str))
        temporary.replace(path)
    except OSError:
        pass


def attach(state: Dict[str, Any]) -> SocketCDP:
    """Connect to the page of a running session."""
    from launcher import browse

    targets = http_json(int(state["port"]), "/json/list")
    page = None
    if state.get("target"):
        page = next((entry for entry in targets if entry.get("id") == state["target"]), None)
    page = page or next((entry for entry in targets if entry.get("type") == "page"), None)
    if page is None:
        raise browse.BrowseError("session %r has no open page" % state.get("session"))
    return SocketCDP.connect(page["webSocketDebuggerUrl"])


def main(argv: Optional[list] = None) -> int:
    from launcher import browse
    from launcher.launch import LaunchError, patch_source

    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print("usage: python -m launcher.keeper SESSION", file=sys.stderr)
        return 2
    name = argv[0]
    try:
        state = browse.load_state(name)
        persona = state.get("persona_values") or {}
        if not persona:
            print("keeper: session %r holds no persona values" % name, file=sys.stderr)
            return 3
        cdp = attach(state)
    except (browse.BrowseError, WebSocketError, LaunchError) as exc:
        print("keeper: %s" % exc, file=sys.stderr)
        return 1

    pid = int(state.get("pid") or 0)
    try:
        keeper = Keeper(cdp, persona, patch_source(persona))
        keeper.heartbeat = lambda payload: write_heartbeat(
            name, dict(payload, pid=os.getpid()))
        keeper.install()
        keeper.run(lambda: browse._pid_alive(pid))
    except (CDPError, WebSocketError, KeyboardInterrupt):
        return 0
    finally:
        cdp.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
