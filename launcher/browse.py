"""A persona browser an agent drives, one command at a time.

``fps agent`` fetches a page. Real work on a site is a sequence -- read what is
on screen, decide, click, type, read again -- so this module keeps a real
browser running between commands and lets every later command attach to it.
Chrome is the only process that stays alive: there is no server of ours, no
protocol version to keep compatible, and no account anywhere.  The browser
listens on a loopback DevTools port that dies with it.

The persona is applied before the first navigation, exactly as the launcher
does it, and the same ``patch.js`` is the code that runs -- a browsing session
and a human's browser are the same browser with the same identity.

A human-check is cleared in place, not by stepping out of the browser: the
checkbox of a Turnstile, reCAPTCHA or hCaptcha widget is clicked with a real
pointer aimed from the frame's own box, a PerimeterX or DataDome slider is
pressed and held for a human length of time, and an image grid goes to a
solving service when a key is present.  ``fps browse solve`` reports which of
those cleared the page; ``fps browse wait --until free`` still waits when a
person clears it by hand.

Between purchases, ``fps browse swap`` closes the session with its profile
thrown away, moves to a device no other live session is using, and reopens the
same page: different user agent, screen, GPU and cookie jar in one command.
``fps browse wipe`` does the same forgetting without changing device.
"""

from __future__ import annotations

import json
import os
import random
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from fix.redact import redact_persona
from fpr import catalog, net
from fpr.fingerprint import gen
from launcher.launch import (
    LaunchError,
    apply_persona_overrides,
    chrome_path,
    patch_source,
    proxy_args,
    webrtc_args,
)
from launcher.worker_targets import SOURCES_JS, WorkerTargets
from launcher.ws import SocketCDP, WebSocketError, http_json


class BrowseError(RuntimeError):
    """Raised for a session that cannot start, attach or act."""


def fresh_persona(browser: str = "chrome", platform: str = "mac",
                  route: bool = True) -> Dict[str, Any]:
    """Draw, validate and store a persona that no profile uses yet.

    So an agent can start work in one command instead of `gen`, reading a list,
    and `open`.  The draw is system-random: two calls must not hand back the
    same device, which a seeded generator would.  When the route pool has a
    free entry it is claimed here too, so the one call also moves the exit.
    """
    from fpr import proxypool
    from models import store
    from verify.score import score as acceptance

    if platform not in catalog.platforms_for(browser):
        raise BrowseError("%r is not available on %r" % (platform, browser))
    for _ in range(25):
        persona = gen(random.SystemRandom(), browser, platform)
        ok, details = acceptance(persona)
        if not ok:
            continue
        for number in range(10_000):
            name = "%s-%s-%04d" % (browser, platform, number)
            if store.get(name) is None:
                break
        else:
            raise BrowseError("no free profile name under %s-%s-" % (browser, platform))
        persona["name"] = name
        if route:
            proxypool.take(persona)
        store.upsert(name, browser=browser, platform=platform,
                     entropy=float(details.get("bits") or 0.0),
                     fpjs=float(details.get("fpjs") or 0.0), persona=persona)
        return persona
    raise BrowseError("could not draw an acceptable %s/%s persona" % (browser, platform))


# --------------------------------------------------------------------------
# where sessions live
# --------------------------------------------------------------------------

def _home() -> Path:
    return Path(os.environ.get("FPSPOOF_HOME") or (Path.home() / ".fp-spoof")).expanduser()


def sessions_dir() -> Path:
    path = _home() / "sessions"
    path.mkdir(parents=True, exist_ok=True)
    try:
        path.chmod(0o700)
    except OSError:
        pass
    return path


def _state_path(name: str) -> Path:
    return sessions_dir() / ("%s.json" % name)


def _name_ok(name: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9._-]{1,40}", name or ""))


def _write_state(name: str, state: Dict[str, Any]) -> None:
    path = _state_path(name)
    path.write_text(json.dumps(state, indent=2, default=str))
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _pid_alive(pid: int) -> bool:
    """Whether the process still runs; a zombie is gone.

    Chrome is started by whichever command ran `open`, so when that parent is
    still around (a test, a script, a long-lived tool) the dead browser keeps a
    pid until it is reaped and `kill(0)` answers yes for a corpse.  A session
    reported as "did not exit" then blocked every `swap` that follows it.
    """
    if not pid or pid < 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        stat = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)],
                              capture_output=True, text=True, timeout=2).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return True
    return bool(stat) and not stat.startswith("Z")


def _truthy(value: Any) -> bool:
    """State is written as text; `bool('False')` is true, which flipped flags."""
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _keeper_alive(state: Dict[str, Any]) -> bool:
    """Whether the process holding this session's persona is still running."""
    return _pid_alive(int(state.get("keeper_pid") or 0))


def _start_keeper(name: str) -> Optional[int]:
    """Start the process that keeps the persona applied between commands.

    Emulation belongs to the session that sent it, so a command's overrides go
    away with its socket and a page computing afterwards reads the stock
    browser.  The keeper holds one session open for the life of the browser, and
    ``launcher/keeper.py`` explains why there is exactly one holder.
    """
    root = Path(__file__).resolve().parents[1]
    directory = sessions_dir() / name
    directory.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(root) + (os.pathsep + existing if existing else "")
    log = open(directory / "keeper.log", "ab")
    try:
        process = subprocess.Popen(
            [sys.executable, "-m", "launcher.keeper", name],
            cwd=str(root),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            # Detached: it has to outlive the command that started the session.
            start_new_session=True,
        )
    except OSError:
        return None
    finally:
        log.close()
    return process.pid


def _persona_visible(cdp: SocketCDP, persona: Dict[str, Any], timeout: float = 0.0) -> bool:
    """Whether the page already reports this persona's user agent."""
    expected = persona.get("ua")
    deadline = time.time() + max(0.0, timeout)
    while True:
        try:
            if cdp.evaluate("navigator.userAgent") == expected:
                return True
        except (WebSocketError, LaunchError):
            return False
        if time.time() >= deadline:
            return False
        time.sleep(0.1)


def _apply_here(cdp: SocketCDP, persona: Dict[str, Any]) -> None:
    """Apply the persona on this command's own session, workers included."""
    try:
        apply_persona_overrides(lambda method, params: cdp.call(method, params),
                                persona, patch_source(persona))
    except (LaunchError, WebSocketError) as exc:
        raise BrowseError("cannot apply the persona to this session: %s" % exc) from exc
    # Chrome starts a service worker in a target of its own, where neither the
    # new-document script nor the page's emulation reaches.  Hold each worker at
    # its first line until it has the persona, then resume it.
    workers = WorkerTargets(cdp, persona, lambda: cdp.evaluate(SOURCES_JS))
    workers.install()
    cdp.workers = workers


def load_state(name: str) -> Dict[str, Any]:
    if not _name_ok(name):
        raise BrowseError("%r is not a session name; use letters, digits, dot, dash" % name)
    path = _state_path(name)
    if not path.exists():
        raise BrowseError("no browsing session named %r; start one with `fps browse open`" % name)
    try:
        state = json.loads(path.read_text())
    except ValueError as exc:
        raise BrowseError("session file %s is not readable: %s" % (path, exc)) from exc
    if not _pid_alive(int(state.get("pid") or 0)):
        path.unlink(missing_ok=True)
        raise BrowseError("session %r is no longer running; start it again with `fps browse open`" % name)
    return state


def keeper_report(name: str, state: Dict[str, Any]) -> Dict[str, Any]:
    """Whether this session's keeper is running, and what it last applied.

    A keeper that cannot apply -- another session holding the locale override,
    a page that keeps losing the persona -- used to be indistinguishable from
    one that is working, because every failure was swallowed.  The heartbeat it
    writes lets `fps browse state` show the difference: ``running`` with an
    ``error`` is a session whose pages are not the persona right now.
    """
    running = _keeper_alive(state)
    report: Dict[str, Any] = {"running": running,
                              "pid": int(state.get("keeper_pid") or 0) or None}
    if not running:
        return report
    try:
        data = json.loads((sessions_dir() / name / "keeper.status").read_text())
    except (OSError, ValueError):
        data = None
    if isinstance(data, dict):
        report["applied_at"] = data.get("applied_at")
        report["held"] = data.get("held")
        report["error"] = data.get("error")
    return report


def restart_keeper(name: str, timeout: float = 5.0) -> Dict[str, Any]:
    """Replace a session's keeper without touching its browser.

    A keeper that died, or one alive but never applying the persona, used to
    leave only one recovery: close the session and open another, which throws
    away the profile's tabs and anything the page held in memory.  This starts a
    replacement against the same browser and the same tab, waits for the
    replacement's first heartbeat, and reports what it read.
    """
    state = load_state(name)
    previous = int(state.get("keeper_pid") or 0)
    # Only a keeper that was running is replaced; a pid left behind by one that
    # died is not something this command stopped.
    replaced = previous if previous and _pid_alive(previous) else None
    if previous and _pid_alive(previous):
        try:
            os.kill(previous, signal.SIGTERM)
        except OSError:
            pass
        deadline = time.time() + timeout
        while time.time() < deadline and _pid_alive(previous):
            time.sleep(0.05)
        if _pid_alive(previous):
            # A keeper stuck in a blocked read does not act on SIGTERM; one
            # holder has to be gone before another can take the locale override.
            try:
                os.kill(previous, signal.SIGKILL)
            except OSError:
                pass
            deadline = time.time() + 2
            while time.time() < deadline and _pid_alive(previous):
                time.sleep(0.05)
    # A heartbeat left by the old keeper would be read as the new one's.
    (sessions_dir() / name / "keeper.status").unlink(missing_ok=True)
    pid = _start_keeper(name)
    if not pid:
        raise BrowseError("could not start a keeper for session %r" % name)
    state["keeper_pid"] = pid
    _write_state(name, state)
    report = keeper_report(name, state)
    deadline = time.time() + timeout
    while time.time() < deadline and report.get("held") is None and not report.get("error"):
        time.sleep(0.1)
        report = keeper_report(name, state)
    if report.get("held") is None and not report.get("error"):
        report["error"] = "the new keeper wrote no reading within %.0fs" % timeout
    ok = bool(report.get("running")) and not report.get("error")
    result: Dict[str, Any] = {
        "ok": ok,
        "session": name,
        "replaced_pid": replaced,
        "pid": pid,
        "url": state.get("last_url"),
        "keeper": report,
    }
    if not ok:
        # The exit status is read by scripts, so the reason travels with it.
        result["error"] = report.get("error") or "the replacement keeper is not running"
    return result


def watch_keeper(name: str, timeout: float = 60.0, interval: float = 0.25) -> Dict[str, Any]:
    """Block until this session's keeper holds a clean reading.

    `fps browse open` returns once the browser answers; the keeper applies the
    persona a moment later, and a page that loads in that gap is the stock
    browser.  A script that wants to work on a persona page waits here for the
    reading the keeper recorded, instead of timing a sleep and hoping.
    """
    state = load_state(name)
    deadline = time.time() + max(0.0, timeout)
    while True:
        report = keeper_report(name, state)
        if report.get("running") and report.get("held") and not report.get("error"):
            return {"ok": True, "session": name, "keeper": report}
        if not report.get("running"):
            # A keeper that is gone does not come back on its own; another
            # process restarting the session records a new pid, so look once.
            try:
                fresh = load_state(name)
            except BrowseError as exc:
                return {"ok": False, "session": name, "keeper": report,
                        "error": str(exc)}
            if int(fresh.get("keeper_pid") or 0) != int(state.get("keeper_pid") or 0):
                state = fresh
                continue
            return {"ok": False, "session": name, "keeper": report,
                    "error": "session %r has no keeper running; `fps browse restart "
                             "--session %s` starts one" % (name, name)}
        if time.time() >= deadline:
            # Waiting is not the same as being clean: say what the keeper
            # reported, so the caller knows what to clear.
            return {"ok": False, "session": name, "keeper": report,
                    "error": report.get("error") or
                             "the keeper held no reading within %.0fs" % timeout}
        time.sleep(min(interval, max(0.02, deadline - time.time())))


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _report_event(event: Dict[str, Any]) -> None:
    """One JSON line per event, where a supervisor's log can catch it."""
    print(json.dumps(event, default=str), file=sys.stderr, flush=True)


def _stale_state(name: str) -> Optional[Dict[str, Any]]:
    """A session's record without requiring its browser to be alive."""
    try:
        state = json.loads(_state_path(name).read_text())
    except (OSError, ValueError):
        return None
    return state if isinstance(state, dict) else None


# How many endings a session keeps.  One says how the last browser ended; a few
# say whether ending badly is this session's habit, which is the difference
# between redoing one login and abandoning a profile that keeps losing writes.
ENDING_WINDOW = 5

# Endings that cost writes, within the window, before `state` calls a profile
# failing: one is the incident `open` already warns about, two is a habit.
COSTING_WRITES = 2

_UNSET = object()


def _endings_path(name: str) -> Path:
    return sessions_dir() / name / "endings.json"


def _endings(name: str) -> List[Dict[str, Any]]:
    """The endings this session's closes recorded, oldest first."""
    try:
        raw = json.loads(_endings_path(name).read_text())
    except (OSError, ValueError):
        return []
    items = raw.get("endings") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return []
    return [entry for entry in items
            if isinstance(entry, dict) and entry.get("ended_with")]


def _record_ending(name: str, how: Dict[str, Any], pid: int,
                   ended_with: Optional[str] = None) -> List[Dict[str, Any]]:
    """Append how this session's browser ended, keeping the last few, and return them."""
    kind = ended_with or ("clean" if not how.get("signalled") else str(how["signalled"]))
    endings = (_endings(name) + [{"at": _stamp(), "pid": pid, "ended_with": kind}])[-ENDING_WINDOW:]
    path = _endings_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"endings": endings}, indent=2, default=str))
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return endings


def _recent(endings: List[Dict[str, Any]]) -> Dict[str, Any]:
    """How many of the kept endings cost writes, and what they were, oldest first."""
    return {
        "endings": len(endings),
        "cost_writes": sum(1 for entry in endings if entry.get("ended_with") != "clean"),
        "ended": [entry.get("ended_with") for entry in endings],
    }


def _with_recent(previous: Dict[str, Any],
                 endings: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Attach the short history, so a session that keeps losing writes reads as a pattern."""
    previous["recent"] = _recent(endings)
    return previous


def endings(name: str) -> Dict[str, Any]:
    """The endings this session recorded, so its profile can be judged without reopening it.

    Read-only: a session record for a dead browser is reported as `unreported`
    and left in place, because reading this verb must not consume the evidence
    the next `open` reports as `no close`.
    """
    if not _name_ok(name):
        raise BrowseError("%r is not a session name; use letters, digits, dot, dash" % name)
    kept = _endings(name)
    result: Dict[str, Any] = {"ok": True, "session": name, "window": ENDING_WINDOW,
                              "endings": kept, "recent": _recent(kept)}
    record = _stale_state(name)
    if record and not _pid_alive(int(record.get("pid") or 0)):
        result["unreported"] = {"pid": int(record.get("pid") or 0),
                                "started": record.get("started"),
                                "note": "this browser is gone and was never closed; the "
                                        "next open reports it as `no close`"}
    if not kept:
        result["note"] = "no ending is recorded for this session yet"
    return result


def _previous_exit(name: str, record: Any = None) -> Optional[Dict[str, Any]]:
    """How the previous browser for this session ended, when that cost it writes.

    A session record still on disk means nothing closed that browser: `close`
    removes the record only after the browser is gone.  A caller that read the
    record before `load_state` removed it passes it in, so the evidence is the
    record rather than whatever the files say afterwards.  Otherwise the endings
    the closes recorded say whether the profile was written on the way out;
    each death and each close adds one, and the last few come back as `recent`
    so a browser killed again and again is a pattern and not a single note.
    """
    if record is None:
        record = _stale_state(name)
    if record and not _pid_alive(int(record.get("pid") or 0)):
        pid = int(record.get("pid") or 0)
        endings = _record_ending(name, {"signalled": None}, pid, "no close")
        return _with_recent(
            {"ended_with": "no close", "pid": pid, "started": record.get("started"),
             "writes_at_risk": True,
             "note": "the previous browser ended without `fps browse close`, so "
                     "cookies and storage it had not written are gone"},
            endings)
    endings = _endings(name)
    if not endings:
        return None
    latest = endings[-1]
    kind = latest.get("ended_with")
    if not kind or kind == "clean":
        return None
    if kind == "no close":
        # Recorded from a death an earlier command reported; nothing has run on
        # the profile since, so the warning still holds but is not a new death.
        note = ("the previous browser ended without `fps browse close`, so cookies and "
                "storage it had not written are gone")
    else:
        note = ("the previous browser was signalled (%s), which does not write "
                "the profile; cookies written just before it may be missing" % kind)
    return _with_recent(
        {"ended_with": kind, "pid": latest.get("pid"), "at": latest.get("at"),
         "writes_at_risk": True, "note": note},
        endings)


def reopen_session(name: str, prior: Dict[str, Any], timeout: float = 30.0,
                   previous: Any = _UNSET) -> Dict[str, Any]:
    """Open a session's browser again after it died, on the same profile.

    The profile directory is the same one, so what Chrome had already written to
    it is there; writes it had not committed are lost, as they are for any
    browser crash.  The tabs never come back, so it reopens the last URL the
    session recorded.
    The persona is the one the session stored -- the same values the keeper
    applies -- so the reopened browser is the same identity, not a fresh one.
    """
    if _pid_alive(int(prior.get("pid") or 0)):
        raise BrowseError("session %r still has a browser running (pid %s)"
                          % (name, prior.get("pid")))
    persona = dict(prior.get("persona_values") or {})
    if not persona:
        raise BrowseError("session %r recorded no persona to open with" % name)
    proxy = persona.get("proxy")
    if isinstance(proxy, dict) and proxy.get("authRequired"):
        # Credentials are deliberately never written to a session record, so a
        # proxied session cannot be reopened faithfully and is not faked.
        raise BrowseError("the proxy for session %r needs credentials that are never "
                          "written to the session record; run `fps browse open` again" % name)
    persona.setdefault("name", prior.get("persona"))
    _state_path(name).unlink(missing_ok=True)
    # The endings are kept rather than cleared: the caller reports this death's
    # warning and the history it belongs to, so the reopened session says the
    # same thing `fps browse open` would instead of guessing again from files
    # that have changed since the browser died.
    return open_session(name, persona, headless=bool(prior.get("headless")),
                        chrome=prior.get("chrome"),
                        url=prior.get("last_url") or "about:blank", timeout=timeout,
                        previous=previous)


def supervise(names: Optional[List[str]] = None, interval: float = 2.0,
              duration: float = 0.0, grace: float = 3.0,
              wait: bool = False) -> Dict[str, Any]:
    """Keep keepers alive, replacing them in place, and reopen dead browsers.

    `fps browse watch` waits for one clean reading; this is the loop that keeps
    a session worth waiting for.  A keeper is replaced around the browser, so the
    profile, the tabs and whatever the pages hold stay where they are.  When the
    browser itself is gone there is nothing to replace it in, so the session is
    opened again on its own profile and its last URL: the tabs died with the
    browser, the cookies did not.
    """
    started = time.time()
    deadline = started + duration if duration > 0 else None
    watched = list(names) if names is not None else None
    known: Dict[str, Dict[str, Any]] = {}
    # The warning each reopened session was reopened over, so a caller reading
    # the summary learns writes may be missing without parsing the event log.
    reported: Dict[str, Dict[str, Any]] = {}
    events: List[Dict[str, Any]] = []
    gone: List[str] = []
    failing_since: Dict[str, Optional[float]] = {}
    next_try: Dict[str, float] = {}
    restarts: Dict[str, int] = {}
    stopped = "finished"
    try:
        while True:
            targets = (list(watched) if watched is not None
                       else sorted(set(entry["session"] for entry in list_sessions())
                                   | set(known)))
            if not targets:
                if not wait:
                    break
                # A login-time supervisor starts before any session exists and
                # must still be there when the first one is opened later.
                time.sleep(max(interval, 1.0))
                continue
            for name in targets:
                # Read the record before `load_state`, which removes a dead
                # session's file: a browser that dies while this runs has to be
                # reopened from what it recorded, not from a missing file.
                record = _stale_state(name)
                try:
                    state = load_state(name)
                except BrowseError as exc:
                    prior = known.get(name) or record
                    if not (prior and prior.get("persona_values")):
                        # No record to open anything from: nothing a supervisor
                        # can do for this name.
                        event = {"at": _stamp(), "session": name, "action": "gone",
                                 "error": str(exc)}
                        events.append(event)
                        gone.append(name)
                        _report_event(event)
                        if watched is not None:
                            watched = [other for other in watched if other != name]
                        continue
                    # `load_state` removed the dead session's file, so keep the
                    # record here: a retry and the final report both need it.
                    known[name] = prior
                    # Only the record proves this browser died unclosed, and only
                    # the read that precedes `load_state` still has it; a retry
                    # after that reports the ending already worked out.
                    previous = reported.get(name)
                    if record is not None:
                        previous = _previous_exit(name, record=record)
                    if previous:
                        reported[name] = previous
                    now = time.time()
                    if now < next_try.get(name, 0.0):
                        continue
                    try:
                        result = reopen_session(name, prior, previous=previous)
                    except BrowseError as reopen_error:
                        result = {"ok": False, "error": str(reopen_error)}
                    restarts[name] = restarts.get(name, 0) + 1
                    next_try[name] = time.time() + max(
                        interval, grace if result.get("ok")
                        else min(60.0, grace * (2 ** restarts[name])))
                    event = {"at": _stamp(), "session": name,
                             "action": "reopen: browser was gone",
                             "ok": bool(result.get("ok")), "pid": result.get("pid"),
                             "restarts": restarts[name], "error": result.get("error")}
                    if previous:
                        event["previous"] = previous
                    events.append(event)
                    _report_event(event)
                    if result.get("ok"):
                        try:
                            known[name] = load_state(name)
                        except BrowseError:
                            known.pop(name, None)
                    continue
                known[name] = state
                report = keeper_report(name, state)
                healthy = (bool(report.get("running")) and bool(report.get("held"))
                           and not report.get("error"))
                if healthy:
                    failing_since[name] = None
                    next_try[name] = 0.0
                    continue
                now = time.time()
                if now < next_try.get(name, 0.0):
                    continue
                if report.get("running"):
                    if failing_since.get(name) is None:
                        failing_since[name] = now
                    # A failed apply is often a command's own socket holding
                    # the locale override; give it the grace period first.
                    if now - float(failing_since[name]) < grace:
                        continue
                    action = "restart: %s" % (report.get("error") or "no reading held")
                else:
                    action = "restart: no keeper running"
                result = restart_keeper(name)
                restarts[name] = restarts.get(name, 0) + 1
                failing_since[name] = None
                # A replacement that did not come back clean is not retried in a
                # tight loop: back off, up to a minute.
                delay = max(interval, grace if result.get("ok")
                            else min(60.0, grace * (2 ** restarts[name])))
                next_try[name] = time.time() + delay
                event = {"at": _stamp(), "session": name, "action": action,
                         "ok": bool(result.get("ok")), "pid": result.get("pid"),
                         "restarts": restarts[name], "error": result.get("error")}
                events.append(event)
                _report_event(event)
            if deadline is not None and time.time() >= deadline:
                break
            pause = (interval if deadline is None
                     else min(interval, max(0.05, deadline - time.time())))
            time.sleep(pause)
    except KeyboardInterrupt:
        stopped = "signal"

    final: Dict[str, Dict[str, Any]] = {}
    final_names = (watched if watched is not None
                   else sorted(set(entry["session"] for entry in list_sessions())
                               | set(known)))
    for name in final_names:
        try:
            state = load_state(name)
        except BrowseError as exc:
            # A session whose browser never came back is not healthy, whatever
            # else it did.
            final[name] = {"running": False, "held": False, "error": str(exc)}
            continue
        report = keeper_report(name, state)
        final[name] = {"running": bool(report.get("running")),
                       "held": bool(report.get("held")),
                       "error": report.get("error")}
    unhealthy = sorted(name for name, entry in final.items()
                       if not (entry["running"] and entry["held"] and not entry["error"]))
    summary: Dict[str, Any] = {
        "ok": not unhealthy,
        "stopped": stopped,
        "seconds": round(time.time() - started, 2),
        "events": events,
        "restarts": restarts,
        "gone": gone,
        "unhealthy": unhealthy,
    }
    if reported:
        summary["previous"] = reported
    if unhealthy:
        summary["error"] = ("%d session(s) still without a clean reading: %s"
                            % (len(unhealthy), ", ".join(unhealthy)))
    return summary


def list_sessions() -> List[Dict[str, Any]]:
    """Every session whose browser is still alive; a dead record becomes an ending."""
    found: List[Dict[str, Any]] = []
    for path in sorted(sessions_dir().glob("*.json")):
        try:
            state = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        pid = int(state.get("pid") or 0)
        if not _pid_alive(pid):
            # Listing must not be what erases a death: the record is the only
            # proof this browser was never closed, and the next open reports it
            # from the ending written here.
            _record_ending(path.stem, {"signalled": None}, pid, "no close")
            path.unlink(missing_ok=True)
            continue
        found.append({
            "session": path.stem,
            "pid": pid,
            "persona": state.get("persona"),
            "port": state.get("port"),
            "headless": state.get("headless"),
            "started": state.get("started"),
            "url": state.get("last_url"),
            "keeper": keeper_report(path.stem, state),
            # The same block `open` reports, so a profile that keeps losing
            # writes is visible while its browser is still running.
            "recent": _recent(_endings(path.stem)),
        })
    return found


# --------------------------------------------------------------------------
# start
# --------------------------------------------------------------------------

def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_devtools(port: int, timeout: float) -> Dict[str, Any]:
    """Wait until Chrome answers on the loopback port we gave it.

    Chrome 156 announces ``DevTools listening on ...`` on stderr and does not
    write ``DevToolsActivePort`` for an explicit port, so the endpoint itself is
    the readiness signal.  An open socket or a banner proves nothing on its own.
    """
    deadline = time.time() + timeout
    last: Optional[BaseException] = None
    while time.time() < deadline:
        try:
            return http_json(port, "/json/version", timeout=2.0)
        except WebSocketError as exc:
            last = exc
            time.sleep(0.15)
    raise BrowseError("the browser did not answer on 127.0.0.1:%d within %.0fs (%s)"
                      % (port, timeout, last))


def _log_tail(path: Path, limit: int = 500) -> str:
    """What Chrome said, so a session that will not start is diagnosable."""
    try:
        text = path.read_text(errors="replace").strip()
    except OSError:
        return ""
    return text[-limit:]


def _persona(name: str) -> Dict[str, Any]:
    from models import store

    row = store.get(name)
    if row is None:
        raise BrowseError("no persona named %r; list them with `fps list`" % name)
    persona = dict(row.get("persona") or {})
    persona.setdefault("name", row.get("name"))
    return persona


def _await_reading(name: str, state: Dict[str, Any], timeout: float,
                   interval: float = 0.1) -> Dict[str, Any]:
    """Wait for the keeper's first clean reading, or return what it said.

    `open` used to return the moment the keeper process existed, so the caller's
    first command could land in the gap before the persona was applied -- the
    same stock-browser window this keeper exists to close, just moved into the
    caller's hands.  The wait ends on the recorded reading, not on a sleep, and
    ends early if the keeper is gone: waiting does not bring a process back.
    """
    deadline = time.time() + max(0.0, timeout)
    report = keeper_report(name, state)
    while not (report.get("held") and not report.get("error")):
        if not report.get("running") or time.time() >= deadline:
            break
        time.sleep(min(interval, max(0.02, deadline - time.time())))
        report = keeper_report(name, state)
    return report


def open_session(
    name: str,
    persona: Dict[str, Any],
    headless: bool = False,
    chrome: Optional[str] = None,
    proxy: Optional[str] = None,
    url: str = "about:blank",
    timeout: float = 30.0,
    previous: Any = _UNSET,
) -> Dict[str, Any]:
    """Start a persona browser that later commands attach to."""
    if not _name_ok(name):
        raise BrowseError("%r is not a session name; use letters, digits, dot, dash" % name)
    # Read this before `load_state`, which removes a dead session's record: that
    # record is the evidence the previous browser was never closed.  A reopen
    # passes the ending its caller already read, so the same warning is reported
    # once and the history keeps it for the next one.
    if previous is _UNSET:
        previous = _previous_exit(name)
    existing = None
    if _state_path(name).exists():
        try:
            existing = load_state(name)
        except BrowseError:
            existing = None
    if existing is not None:
        raise BrowseError("session %r is already running (pid %s); close it or pick another --session"
                          % (name, existing.get("pid")))

    binary = chrome or chrome_path()
    if not binary or not Path(binary).exists():
        raise BrowseError("no Chrome/Chromium/Brave/Edge binary found; pass --chrome PATH")

    try:
        source = patch_source(persona)
    except LaunchError as exc:
        raise BrowseError(str(exc)) from exc

    route = proxy if proxy is not None else persona.get("proxy")
    try:
        parsed = net.parse(route)
    except net.ProxyError as exc:
        raise BrowseError(str(exc)) from exc
    # A credentialed SOCKS5 route needs a relay to stay up for the whole
    # session; `fps relay` is that process, so point the persona at it instead
    # of starting one here and losing it when this command exits.
    if parsed and str(parsed.get("scheme") or "").lower() == "socks5" and parsed.get("username") is not None:
        raise BrowseError("a SOCKS5 route with credentials needs a relay: run `fps relay %s` and "
                          "set the persona's proxy to that loopback port" % (persona.get("name") or "NAME"))

    session_dir = sessions_dir() / name
    profile = session_dir / "profile"
    profile.mkdir(parents=True, exist_ok=True)
    log_path = session_dir / "chrome.log"
    port = _free_port()
    args: List[str] = [
        binary,
        "--remote-debugging-port=%d" % port,
        "--user-data-dir=%s" % profile,
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-sync",
        "--disable-default-apps",
        "--disable-client-side-phishing-detection",
        "--enable-unsafe-swiftshader",
        "--metrics-recording-only",
        "--password-store=basic",
        "--use-mock-keychain",
        "--lang=%s" % ((persona.get("languagesZ") or ["en-US"])[0]),
        # The viewport CDP emulates is the persona's screen, so the real window
        # has to be at least that large.  Without this a 1200px window held a
        # 1600px viewport, which is the contradiction the screen-frame rule
        # exists to catch -- and bot.sannysoft.com reported it as
        # `wInnerWidth 1600` against `wOuterWidth 1200`.
        "--window-size=%d,%d" % (int(persona.get("screenX") or 1920),
                                 int(persona.get("screenY") or 1080)),
    ]
    args.extend(proxy_args(parsed, persona))
    # proxy_args only adds the guard when a proxy carries the traffic; a
    # session with no proxy would otherwise gather ICE candidates with the
    # host's own address in them.
    for flag in webrtc_args(persona):
        if flag not in args:
            args.append(flag)
    if headless:
        args.append("--headless=new")
    args.append("about:blank")

    log_file = open(log_path, "wb")
    try:
        process = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=log_file,
            # Detached: the browser has to outlive the command that started it.
            start_new_session=True,
        )
    except OSError as exc:
        log_file.close()
        raise BrowseError("could not start %s: %s" % (binary, exc)) from exc
    finally:
        # The child holds its own descriptor; the parent does not need one.
        if not log_file.closed:
            log_file.close()

    try:
        version = _wait_for_devtools(port, timeout)
        deadline = time.time() + timeout
        target = None
        while time.time() < deadline and target is None:
            try:
                targets = http_json(port, "/json/list")
            except WebSocketError:
                time.sleep(0.1)
                continue
            target = next((t for t in targets if t.get("type") == "page"), None)
        if target is None:
            raise BrowseError("the browser opened but served no page target")
        cdp = SocketCDP.connect(target["webSocketDebuggerUrl"], timeout=timeout)
        try:
            apply_persona_overrides(lambda method, params: cdp.call(method, params),
                                    persona, source)
            if url and url != "about:blank":
                _navigate(cdp, url, timeout)
        finally:
            cdp.close()
    except (BrowseError, WebSocketError) as exc:
        said = _log_tail(log_path)
        # Ended the way `close` ends a browser: asked to close so the profile it
        # already opened is written, rather than signalled while it holds it.
        _stop_browser(process.pid, port=port, timeout=3.0)
        message = "could not configure the browser: %s" % exc
        if said:
            message += " (chrome said: %s)" % said.replace("\n", " ")[:300]
        raise BrowseError(message) from exc

    state = {
        "session": name,
        "pid": process.pid,
        "port": port,
        "target": target.get("id"),
        "profile": str(profile),
        "persona": persona.get("name"),
        "chrome": binary,
        "headless": headless,
        "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "last_url": url,
        "cdp": version.get("webSocketDebuggerUrl"),
        # Kept so any later command can restore the identity without reading
        # the persona store, and without proxy credentials ever being written.
        "persona_values": redact_persona(persona),
    }
    # The keeper finds its session by reading this file, so it has to exist
    # first: a keeper started before the write found no session, exited, and
    # left the page on the stock browser while `open` reported success.  Measured
    # once as a session reporting `innerHeight 813` (the real window) where the
    # emulated viewport is 900, and again as a page that read
    # `HeadlessChrome/156` right after its first navigation.
    _write_state(name, state)
    keeper = _start_keeper(name)
    report: Optional[Dict[str, Any]] = None
    if keeper:
        # One holder for the whole session: every later command attaches to a
        # page that still reports the persona, and code the page runs after a
        # command returns is measured with the persona applied.
        state["keeper_pid"] = keeper
        _write_state(name, state)
        # Handing the session back before the keeper applied hands the caller a
        # stock browser, so this waits for the reading the keeper recorded.
        report = _await_reading(name, state, timeout)
    result: Dict[str, Any] = {
        "ok": True,
        "session": name,
        "pid": process.pid,
        "persona": persona.get("name"),
        "headless": headless,
        "port": port,
        "profile": str(profile),
        "cdp": state["cdp"],
        "next": "fps browse snapshot --session %s" % name,
    }
    if previous:
        # Said before the caller assumes the profile still holds what the last
        # session wrote: an agent that knows cookies may be gone can redo the
        # login instead of debugging a site that silently logged it out.
        result["previous"] = previous
    if report is not None:
        result["keeper"] = report
        if not (report.get("held") and not report.get("error")):
            result["ok"] = False
            if not report.get("running"):
                result["error"] = ("the keeper exited before it applied the persona "
                                   "(log: %s)" % (sessions_dir() / name / "keeper.log"))
            else:
                result["error"] = report.get("error") or (
                    "the keeper held no reading within %.0fs" % timeout)
            # The browser is up and its state file is written, so the session is
            # recoverable rather than thrown away by a failed open.
            result["recover"] = "fps browse restart --session %s" % name
    return result


def _connect(name: str) -> Tuple[SocketCDP, Dict[str, Any]]:
    state = load_state(name)
    try:
        targets = http_json(int(state["port"]), "/json/list")
    except WebSocketError as exc:
        raise BrowseError("session %r is not answering: %s" % (name, exc)) from exc
    page = None
    if state.get("target"):
        page = next((t for t in targets if t.get("id") == state["target"]), None)
    page = page or next((t for t in targets if t.get("type") == "page"), None)
    if page is None:
        raise BrowseError("session %r has no open page" % name)
    try:
        cdp = SocketCDP.connect(page["webSocketDebuggerUrl"])
    except WebSocketError as exc:
        raise BrowseError("cannot attach to session %r: %s" % (name, exc)) from exc
    # CDP emulation belongs to the session that sent it: when a command's
    # socket closes, the override goes with it, and the next command would read
    # the browser's own user agent. One `eval navigator.userAgent` from a second
    # command proved it (it said HeadlessChrome). So every attach re-applies the
    # persona before it acts, and the new-document script is registered for the
    # documents this command creates.
    persona_values = state.get("persona_values") or {}
    if persona_values:
        if _keeper_alive(state):
            # The keeper holds the persona for the whole session, so this
            # command attaches and acts instead of applying a second copy:
            # Chrome rejects a second locale override outright, and the
            # keeper's worker installer already covers workers created while
            # no command is open.  If it has not landed its calls yet, give it
            # a moment -- then apply here rather than read a stock browser.
            if not _persona_visible(cdp, persona_values, timeout=3.0):
                try:
                    _apply_here(cdp, persona_values)
                except BrowseError:
                    cdp.close()
                    raise
        else:
            # No keeper (an older session, or one that died): behave as before
            # for this command, and start a keeper so the page is not left on
            # the stock browser when this socket closes.
            try:
                _apply_here(cdp, persona_values)
            except BrowseError:
                cdp.close()
                raise
            pid = _start_keeper(name)
            if pid:
                state["keeper_pid"] = pid
                _write_state(name, state)
    return cdp, state


# --------------------------------------------------------------------------
# what the page reports
# --------------------------------------------------------------------------

SNAPSHOT_JS = r"""
(() => {
  const clean = (text) => String(text || '').replace(/\s+/g, ' ').trim();
  const visible = (el) => {
    const rect = el.getBoundingClientRect();
    if (rect.width < 1 || rect.height < 1) return false;
    const style = getComputedStyle(el);
    return style.visibility !== 'hidden' && style.display !== 'none' && Number(style.opacity || 1) > 0.05;
  };
  const label = (el) => {
    if (el.labels && el.labels.length) return clean(el.labels[0].textContent);
    return clean(el.getAttribute('aria-label') || el.getAttribute('title') ||
      el.getAttribute('placeholder') || el.getAttribute('alt') ||
      (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' ? el.value : '') ||
      el.textContent || '');
  };
  const selectorFor = (el) => {
    if (el.id && document.querySelectorAll('#' + CSS.escape(el.id)).length === 1) {
      return '#' + CSS.escape(el.id);
    }
    const name = el.getAttribute('name');
    if (name) {
      const candidate = el.tagName.toLowerCase() + '[name="' + name.replace(/"/g, '\\"') + '"]';
      if (document.querySelectorAll(candidate).length === 1) return candidate;
    }
    for (const attr of ['data-testid', 'data-test']) {
      const value = el.getAttribute(attr);
      if (!value) continue;
      const candidate = el.tagName.toLowerCase() + '[' + attr + '="' + value.replace(/"/g, '\\"') + '"]';
      if (document.querySelectorAll(candidate).length === 1) return candidate;
    }
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && node !== document.documentElement) {
      let part = node.tagName.toLowerCase();
      const parent = node.parentElement;
      if (!parent) break;
      const siblings = Array.prototype.filter.call(parent.children, (child) => child.tagName === node.tagName);
      if (siblings.length > 1) part += ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')';
      parts.unshift(part);
      node = parent;
    }
    return parts.join(' > ');
  };
  const INTERACTIVE = 'a[href], button, input, select, textarea, summary, [role=button], [role=link], [role=checkbox], [role=switch], [role=tab], [role=menuitem], [role=combobox], [contenteditable=""], [contenteditable=true], [onclick], label[for]';
  let nodes = [];
  try { nodes = Array.prototype.slice.call(document.querySelectorAll(INTERACTIVE)); } catch (e) { nodes = []; }
  const elements = [];
  for (const el of nodes) {
    if (elements.length >= 300) break;
    if (!visible(el)) continue;
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (type === 'hidden') continue;
    const rect = el.getBoundingClientRect();
    elements.push({
      ref: 'e' + elements.length,
      tag: el.tagName.toLowerCase(),
      type: type || null,
      role: el.getAttribute('role') || (el.tagName === 'A' ? 'link' : el.tagName.toLowerCase()),
      name: label(el).slice(0, 120),
      href: el.tagName === 'A' ? String(el.href || '').slice(0, 300) : null,
      value: ['INPUT', 'TEXTAREA', 'SELECT'].indexOf(el.tagName) >= 0 ? clean(el.value).slice(0, 120) : null,
      disabled: !!el.disabled,
      selector: selectorFor(el),
      box: [Math.round(rect.left + window.scrollX), Math.round(rect.top + window.scrollY),
            Math.round(rect.width), Math.round(rect.height)]
    });
  }
  const text = clean(document.body ? document.body.innerText : '');
  const frames = Array.prototype.map.call(document.querySelectorAll('iframe'),
    (frame) => String(frame.src || '')).slice(0, 40);
  const nav = (performance.getEntriesByType('navigation') || [])[0] || {};
  return {
    url: location.href,
    title: document.title || '',
    status: typeof nav.responseStatus === 'number' ? nav.responseStatus : null,
    ready: document.readyState,
    text: text.slice(0, 8000),
    truncated: text.length > 8000,
    elements: elements,
    frames: frames,
    html: document.documentElement ? document.documentElement.outerHTML.slice(0, 40000) : ''
  };
})()
"""

# Vendor markers, from what each vendor serves rather than from a claim about
# scoring.  Order matters: the most specific marker wins.
VENDORS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("cloudflare", ("challenges.cloudflare.com", "just a moment", "checking your browser",
                    "cf-chl", "attention required")),
    ("datadome", ("captcha-delivery.com", "datadome-captcha")),
    ("perimeterx", ("px-captcha", "press & hold", "perimeterx")),
    ("akamai", ("reference #", "sec-if-cpt")),
    ("imperva", ("incapsula", "request unsuccessful")),
    ("hcaptcha", ("hcaptcha.com", "h-captcha")),
    ("recaptcha", ("recaptcha", "g-recaptcha")),
)

ACTIONS = {
    "challenge": ("the window is visible: clear it there as a person, then run "
                  "`fps browse wait --until free` and continue"),
    "denied": ("the site refused this exit; run `fps browse evade` to move the route, "
               "or `fps browse swap` for a new device -- not a different header"),
    "rate-limited": ("run `fps browse evade` to retry on another exit; this was the route's "
                     "request rate, not the identity"),
    "script-only": ("this page needs JavaScript or a different route; read `frames` and `html`"),
}


def classify_block(view: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Which vendor served this page, if it is a challenge or a refusal.

    A CAPTCHA widget embedded in a page that otherwise has content is a form
    control, not a wall, so the frame alone is not enough: a challenge also has
    to read like one (short body, challenge title) or arrive as an error status.
    """
    title = str(view.get("title") or "").lower()
    text = str(view.get("text") or "").lower()
    frames = " ".join(str(frame).lower() for frame in (view.get("frames") or []))
    try:
        status = int(view.get("status")) if view.get("status") is not None else None
    except (TypeError, ValueError):
        status = None
    haystack = " ".join((title, text[:2000], frames))

    vendor = next((name for name, markers in VENDORS
                   if any(marker in haystack for marker in markers)), None)
    if vendor is None:
        if status in (401, 403, 407):
            return {"vendor": "denied", "kind": "denied", "status": status,
                    "action": ACTIONS["denied"]}
        if status == 429:
            return {"vendor": "rate-limited", "kind": "rate-limited", "status": status,
                    "action": ACTIONS["rate-limited"]}
        if status in (503, 520) and len(text) < 400:
            return {"vendor": "denied", "kind": "denied", "status": status,
                    "action": ACTIONS["denied"]}
        return None

    challenge_title = any(marker in title for marker in
                          ("just a moment", "attention required", "access denied",
                           "are you a robot", "verify"))
    challenge_text = any(marker in text[:600] for marker in
                         ("verify you are human", "checking your browser", "press & hold",
                          "enable javascript and cookies", "unusual traffic"))
    short_body = len(text) < 600
    if not (challenge_title or challenge_text or status in (403, 429, 503) or short_body):
        # A real page with a captcha on it: report the widget, not a block.
        return None
    kind = "challenge"
    if status == 429:
        kind = "rate-limited"
    elif vendor in ("akamai", "imperva") and not challenge_text:
        kind = "denied"
    return {"vendor": vendor, "kind": kind, "status": status, "action": ACTIONS[kind]}


def _view(cdp: SocketCDP) -> Dict[str, Any]:
    workers = getattr(cdp, "workers", None)
    if workers is not None:
        workers.pump(budget=0.1)
    data = cdp.evaluate(SNAPSHOT_JS)
    if not isinstance(data, dict):
        raise BrowseError("the page returned no view")
    return data


def _present(view: Dict[str, Any], html: bool = False) -> Dict[str, Any]:
    """The view an agent reads: everything it needs, nothing it must skip."""
    shown = dict(view)
    if not html:
        shown.pop("html", None)
    shown["blocked"] = classify_block(view)
    return shown


# --------------------------------------------------------------------------
# acting
# --------------------------------------------------------------------------

KEYS = {
    "Enter": (13, "Enter", "\r"),
    "Tab": (9, "Tab", None),
    "Escape": (27, "Escape", None),
    "Backspace": (8, "Backspace", None),
    "Delete": (46, "Delete", None),
    "ArrowUp": (38, "ArrowUp", None),
    "ArrowDown": (40, "ArrowDown", None),
    "ArrowLeft": (37, "ArrowLeft", None),
    "ArrowRight": (39, "ArrowRight", None),
    "PageUp": (33, "PageUp", None),
    "PageDown": (34, "PageDown", None),
    "Home": (36, "Home", None),
    "End": (35, "End", None),
    "Space": (32, "Space", " "),
}


def _navigate(cdp: SocketCDP, url: str, timeout: float) -> None:
    result = cdp.call("Page.navigate", {"url": url}, timeout=timeout)
    error = result.get("errorText")
    if error:
        raise BrowseError("could not load %s: %s" % (url, error))
    deadline = time.time() + timeout
    workers = getattr(cdp, "workers", None)
    while time.time() < deadline:
        if workers is not None:
            workers.pump(budget=0.1)
        try:
            if cdp.evaluate("document.readyState") == "complete":
                return
        except WebSocketError:
            pass
        time.sleep(0.15)


def _point(cdp: SocketCDP, ref: str) -> Dict[str, Any]:
    """Viewport coordinates for a snapshot ref (``e3``) or a CSS selector."""
    ref = (ref or "").strip()
    if not ref:
        raise BrowseError("pass an element ref from `fps browse snapshot`, or a CSS selector")
    if re.fullmatch(r"e\d+", ref):
        elements = _view(cdp).get("elements") or []
        index = int(ref[1:])
        if index >= len(elements):
            raise BrowseError("no %s on this page; run `fps browse snapshot` again" % ref)
        selector = elements[index]["selector"]
    else:
        selector = ref
    expression = """(() => {
      const el = document.querySelector(%s);
      if (!el) return null;
      el.scrollIntoView({block: 'center', inline: 'center'});
      const rect = el.getBoundingClientRect();
      return {x: rect.left + rect.width / 2, y: rect.top + rect.height / 2,
              tag: el.tagName.toLowerCase(),
              name: (el.getAttribute('aria-label') || el.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 80),
              selector: %s};
    })()""" % (json.dumps(selector), json.dumps(selector))
    point = cdp.evaluate(expression)
    if not isinstance(point, dict):
        raise BrowseError("nothing matches %r on this page" % selector)
    return point


def _click_at(cdp: SocketCDP, x: float, y: float) -> None:
    """Move, then press and release, so the pointer does not teleport."""
    start_x, start_y = x - 90.0, y - 60.0
    for step in range(1, 6):
        ratio = step / 5.0
        cdp.call("Input.dispatchMouseEvent", {
            "type": "mouseMoved",
            "x": round(start_x + (x - start_x) * ratio, 2),
            "y": round(start_y + (y - start_y) * ratio, 2),
            "buttons": 0,
        })
        time.sleep(0.012)
    cdp.call("Input.dispatchMouseEvent", {
        "type": "mousePressed", "x": x, "y": y, "button": "left",
        "clickCount": 1, "buttons": 1,
    })
    time.sleep(0.05)
    cdp.call("Input.dispatchMouseEvent", {
        "type": "mouseReleased", "x": x, "y": y, "button": "left",
        "clickCount": 1, "buttons": 0,
    })


def _settle(cdp: SocketCDP, wait: float) -> None:
    if wait > 0:
        time.sleep(wait)
        return
    deadline = time.time() + 1.5
    while time.time() < deadline:
        try:
            if cdp.evaluate("document.readyState") == "complete":
                return
        except WebSocketError:
            return
        time.sleep(0.1)


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def navigate(name: str, url: str, timeout: float = 30.0) -> Dict[str, Any]:
    cdp, state = _connect(name)
    try:
        _navigate(cdp, url, timeout)
        view = _view(cdp)
    finally:
        cdp.close()
    state["last_url"] = view.get("url")
    _write_state(name, state)
    return {
        "ok": classify_block(view) is None,
        "session": name,
        "url": view.get("url"),
        "title": view.get("title"),
        "status": view.get("status"),
        "blocked": classify_block(view),
        "text": str(view.get("text") or "")[:1500],
    }


def snapshot(name: str, html: bool = False) -> Dict[str, Any]:
    cdp, state = _connect(name)
    try:
        view = _view(cdp)
    finally:
        cdp.close()
    state["last_url"] = view.get("url")
    _write_state(name, state)
    shown = _present(view, html=html)
    # A blocked page still has content worth reading, so the verb succeeds and
    # reports the block; only `go` treats a wall as a failed navigation.
    result = {"ok": True, "session": name}
    result.update(shown)
    return result


def read(name: str) -> Dict[str, Any]:
    cdp, _ = _connect(name)
    try:
        view = _view(cdp)
    finally:
        cdp.close()
    return {
        "ok": True,
        "session": name,
        "url": view.get("url"),
        "title": view.get("title"),
        "text": view.get("text") or "",
        "truncated": view.get("truncated"),
        "blocked": classify_block(view),
    }


# --------------------------------------------------------------------------
# media capture
# --------------------------------------------------------------------------

MEDIA_SUFFIXES = (".m3u8", ".mpd", ".mp4", ".m4s", ".webm")
MEDIA_MIMES = ("application/vnd.apple.mpegurl", "application/x-mpegurl",
               "application/dash+xml", "video/")


def _media_url(url: str, mime: str = "") -> bool:
    """Whether a response is a stream a local player could open itself."""
    if not url or url.startswith(("blob:", "data:")):
        return False
    mime = str(mime or "").lower()
    base = urlsplit(url).path.lower()
    if base.endswith((".m3u8", ".mpd")):
        return True
    return mime.startswith(MEDIA_MIMES) or base.endswith(MEDIA_SUFFIXES)


def _player_binary(explicit: Optional[str] = None) -> Optional[str]:
    for name in ([explicit] if explicit else []) + ["mpv", "ffplay", "vlc"]:
        found = shutil.which(name)
        if found:
            return found
    return None


def stream(name: str, seconds: float = 20.0, play: bool = False,
           player: Optional[str] = None) -> Dict[str, Any]:
    """Reload the page and list the media streams it requests.

    ``--play`` starts the first playlist in a local player through the
    session's own route, so the stream is fetched from the exit the page was
    read from.  It is a separate process on purpose: a live stream outlives a
    browsing command, and closing the browser should not end it.
    """
    from models import store

    cdp, state = _connect(name)
    found: List[Dict[str, Any]] = []
    seen = set()

    def remember(url: str, mime: str, kind: str) -> None:
        if not _media_url(url, mime) or url in seen:
            return
        seen.add(url)
        found.append({"url": url, "mime": mime or None, "via": kind})

    def listener(message: Dict[str, Any]) -> None:
        if message.get("method") == "Network.responseReceived":
            response = ((message.get("params") or {}).get("response") or {})
            remember(str(response.get("url") or ""), str(response.get("mimeType") or ""),
                     "network")

    try:
        cdp.listener = listener
        try:
            cdp.call("Network.enable", {})
        except WebSocketError:
            pass
        cdp.call("Page.reload", {"ignoreCache": True}, timeout=30.0)
        deadline = time.time() + max(1.0, seconds)
        while time.time() < deadline:
            cdp.poll(0.2)
        # Cached or already-live sources have no fresh response; the DOM and
        # the resource timeline still name them.
        try:
            named = cdp.evaluate("""(() => {
              const out = [];
              for (const el of document.querySelectorAll('video, audio, source')) {
                if (el.currentSrc) out.push(el.currentSrc);
                if (el.src) out.push(el.src);
              }
              for (const entry of performance.getEntriesByType('resource')) out.push(entry.name);
              return out;
            })()""") or []
        except WebSocketError:
            named = []
        for url in named:
            if isinstance(url, str):
                remember(url, "", "page")
        try:
            view = _view(cdp)
        except WebSocketError:
            view = {}
        block = classify_block(view) if view else None
    finally:
        cdp.close()
    result: Dict[str, Any] = {
        "ok": bool(found) and block is None,
        "session": name,
        "url": view.get("url") if view else state.get("last_url"),
        "seconds": seconds,
        "streams": found,
        "blocked": block,
    }
    if block is not None:
        result["error"] = "the page is %s; clear it (`fps browse evade` / `solve`) then retry" % (
            block.get("kind") or "blocked")
    if play and found:
        playlist = next((item for item in found
                         if item["url"].lower().split("?")[0].endswith((".m3u8", ".mpd"))),
                        found[0])
        binary = _player_binary(player)
        if not binary:
            result["player_error"] = "no mpv, ffplay or vlc found; install one to use --play"
            return result
        row = store.get(str(state.get("persona") or ""))
        persona = dict((row or {}).get("persona") or {})
        route = None
        if persona.get("proxy"):
            try:
                from fpr import proxypool

                route = proxypool.to_url(persona["proxy"])
            except Exception:
                route = None
        referer = view.get("url") if view else state.get("last_url")
        headers = "Referer: %s\r\nUser-Agent: %s\r\n" % (
            referer or "", persona.get("ua") or "Mozilla/5.0")
        command = [binary]
        if Path(binary).name == "mpv":
            command += ["--force-window=yes", "--no-terminal",
                        "--http-header-fields=Referer: %s,User-Agent: %s"
                        % (referer or "", persona.get("ua") or "Mozilla/5.0")]
            if route and route.startswith(("http://", "https://")):
                command.append("--proxy=%s" % route)
        elif Path(binary).name == "ffplay":
            command += ["-headers", headers, "-user_agent", persona.get("ua") or "Mozilla/5.0",
                        "-i"]
            if route and route.startswith(("http://", "https://")):
                command += ["-http_proxy", route]
        elif Path(binary).name == "vlc":
            command += ["--http-referrer=%s" % (referer or ""),
                        "--http-user-agent=%s" % (persona.get("ua") or "Mozilla/5.0")]
            if route:
                command += ["--http-proxy=%s" % route]
        command.append(playlist["url"])
        log = sessions_dir() / name / "player.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "ab") as handle:
            process = subprocess.Popen(command, stdout=handle, stderr=handle,
                                       stdin=subprocess.DEVNULL, start_new_session=True)
        result["player"] = {"binary": Path(binary).name, "pid": process.pid,
                            "playing": playlist["url"],
                            "route": net.proxy_url(persona.get("proxy")),
                            "log": str(log)}
        if route and route.startswith("socks"):
            result["player"]["note"] = ("a SOCKS5 route is given to mpv/vlc only; ffplay "
                                        "needs it as an HTTP proxy")
    return result


def click(name: str, ref: str, wait: float = 0.0) -> Dict[str, Any]:
    cdp, _ = _connect(name)
    try:
        point = _point(cdp, ref)
        _click_at(cdp, float(point["x"]), float(point["y"]))
        _settle(cdp, wait)
        view = _view(cdp)
    finally:
        cdp.close()
    return {
        "ok": True,
        "session": name,
        "clicked": {"ref": ref, "tag": point.get("tag"), "name": point.get("name")},
        "url": view.get("url"),
        "title": view.get("title"),
        "blocked": classify_block(view),
        "elements": len(view.get("elements") or []),
    }


def type_text(name: str, ref: str, text: str, submit: bool = False) -> Dict[str, Any]:
    cdp, _ = _connect(name)
    try:
        point = _point(cdp, ref)
        _click_at(cdp, float(point["x"]), float(point["y"]))
        for char in text:
            cdp.call("Input.dispatchKeyEvent", {
                "type": "keyDown", "text": char, "unmodifiedText": char, "key": char,
            })
            cdp.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": char})
            time.sleep(0.025)
        if submit:
            press_keys(cdp, "Enter")
        _settle(cdp, 0.0)
        view = _view(cdp)
    finally:
        cdp.close()
    return {
        "ok": True,
        "session": name,
        "typed": {"ref": ref, "chars": len(text), "submit": bool(submit)},
        "url": view.get("url"),
        "blocked": classify_block(view),
    }


def press_keys(cdp: SocketCDP, key: str) -> None:
    entry = KEYS.get(key)
    if entry is None:
        raise BrowseError("unknown key %r; use one of %s" % (key, ", ".join(sorted(KEYS))))
    code, name, text = entry
    base = {"key": name, "code": name, "windowsVirtualKeyCode": code, "nativeVirtualKeyCode": code}
    if text:
        base["text"] = text
        base["unmodifiedText"] = text
    cdp.call("Input.dispatchKeyEvent", dict(base, type="keyDown"))
    # ``text`` belongs on keyDown only: CDP rejects an empty string on keyUp.
    cdp.call("Input.dispatchKeyEvent", dict(base, type="keyUp"))


def press(name: str, key: str) -> Dict[str, Any]:
    cdp, _ = _connect(name)
    try:
        press_keys(cdp, key)
        _settle(cdp, 0.0)
        view = _view(cdp)
    finally:
        cdp.close()
    return {"ok": True, "session": name, "key": key, "url": view.get("url"),
            "blocked": classify_block(view)}


def scroll(name: str, delta: int) -> Dict[str, Any]:
    cdp, _ = _connect(name)
    try:
        size = cdp.evaluate("({w: window.innerWidth, h: window.innerHeight})") or {}
        cdp.call("Input.dispatchMouseEvent", {
            "type": "mouseWheel",
            "x": int(size.get("w") or 800) // 2,
            "y": int(size.get("h") or 600) // 2,
            "deltaX": 0,
            "deltaY": int(delta),
        })
        time.sleep(0.3)
        where = cdp.evaluate("({y: window.scrollY, height: document.body ? document.body.scrollHeight : 0})")
    finally:
        cdp.close()
    return {"ok": True, "session": name, "scrollY": (where or {}).get("y"),
            "pageHeight": (where or {}).get("height")}


SELECT_JS = r"""(() => {
  const el = document.querySelector(%s);
  if (!el) return {ok: false, error: 'nothing matches that selector'};
  if (el.tagName !== 'SELECT') return {ok: false, error: 'that element is a ' + el.tagName.toLowerCase() + ', not a <select>'};
  const options = Array.prototype.map.call(el.options, (option) => ({
    value: String(option.value),
    label: String(option.label || option.textContent || '').replace(/\s+/g, ' ').trim(),
    disabled: !!option.disabled
  }));
  const wanted = String(%s);
  const hit = options.find((option) => option.value === wanted) ||
              options.find((option) => option.label.toLowerCase() === wanted.toLowerCase());
  if (!hit) return {ok: false, error: 'no option is named ' + wanted, options: options.slice(0, 40)};
  if (hit.disabled) return {ok: false, error: 'that option is disabled', options: options.slice(0, 40)};
  el.value = hit.value;
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  return {ok: true, chosen: hit, value: el.value, options: options.slice(0, 40)};
})()"""


def match_elements(elements: Any, query: str, limit: int = 10) -> List[Dict[str, Any]]:
    """Every interactive element whose label, value, href or role contains ``query``.

    ``snapshot`` answers "what is on this page"; an agent usually has the other
    question -- which ref does the thing I want -- and paging through 300 entries
    to find it is how a step gets wasted.
    """
    needle = " ".join(str(query or "").split()).lower()
    if not needle:
        return []
    matches: List[Dict[str, Any]] = []
    for element in elements or []:
        if not isinstance(element, dict):
            continue
        haystack = " ".join(str(element.get(field) or "")
                            for field in ("name", "value", "href", "role")).lower()
        if needle not in haystack:
            continue
        matches.append({key: element.get(key) for key in
                        ("ref", "tag", "type", "role", "name", "value", "href", "selector")})
        if len(matches) >= limit:
            break
    return matches


def find(name: str, query: str, limit: int = 10) -> Dict[str, Any]:
    """Locate elements by what they say, so a step names a ref instead of a guess."""
    cdp, _ = _connect(name)
    try:
        view = _view(cdp)
    finally:
        cdp.close()
    matches = match_elements(view.get("elements"), query, limit=limit)
    return {
        "ok": bool(matches),
        "session": name,
        "url": view.get("url"),
        "query": query,
        "count": len(matches),
        "matches": matches,
        "blocked": classify_block(view),
    }


def select_option(name: str, ref: str, value: str) -> Dict[str, Any]:
    """Choose a ``<select>`` option by its value or its visible label.

    A native dropdown opens an operating-system menu, which CDP cannot click in,
    so the control is driven the way the control itself changes: set the value
    and fire ``input`` and ``change``.  The list of options comes back whether or
    not the choice matched, so a miss costs one command, not two.
    """
    cdp, _ = _connect(name)
    try:
        point = _point(cdp, ref)
        chosen = cdp.evaluate(SELECT_JS % (json.dumps(point["selector"]), json.dumps(value)))
        if not isinstance(chosen, dict) or not chosen.get("ok"):
            chosen = chosen if isinstance(chosen, dict) else {}
            return {"ok": False, "session": name,
                    "error": str(chosen.get("error") or "the option was not chosen"),
                    "options": chosen.get("options")}
        _settle(cdp, 0.0)
        view = _view(cdp)
    finally:
        cdp.close()
    return {
        "ok": True,
        "session": name,
        "selected": {"ref": ref, "value": chosen.get("value"), "option": chosen.get("chosen")},
        "options": chosen.get("options"),
        "url": view.get("url"),
        "blocked": classify_block(view),
    }


def back(name: str, steps: int = 1) -> Dict[str, Any]:
    """Walk back through the tab's own history entries."""
    if int(steps) < 1:
        raise BrowseError("--steps has to be at least 1")
    cdp, state = _connect(name)
    try:
        history = cdp.call("Page.getNavigationHistory")
        entries = history.get("entries") or []
        current = int(history.get("currentIndex") or 0)
        target = current - int(steps)
        if not entries or target < 0:
            raise BrowseError("this tab has no page %d back; `fps browse state` shows where it is" % int(steps))
        cdp.call("Page.navigateToHistoryEntry", {"entryId": entries[target]["id"]})
        _settle(cdp, 0.0)
        view = _view(cdp)
    finally:
        cdp.close()
    state["last_url"] = view.get("url")
    _write_state(name, state)
    return {
        "ok": classify_block(view) is None,
        "session": name,
        "url": view.get("url"),
        "title": view.get("title"),
        "blocked": classify_block(view),
    }


def evaluate(name: str, expression: str) -> Dict[str, Any]:
    cdp, _ = _connect(name)
    try:
        value = cdp.evaluate(expression)
    finally:
        cdp.close()
    return {"ok": True, "session": name, "value": value}


def screenshot(name: str, path: str) -> Dict[str, Any]:
    cdp, _ = _connect(name)
    try:
        data = cdp.call("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})
    finally:
        cdp.close()
    import base64

    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(base64.b64decode(data.get("data") or ""))
    return {"ok": True, "session": name, "path": str(target), "bytes": target.stat().st_size}


def _frames_in(tree: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flatten a frame tree into its frames."""
    found: List[Dict[str, Any]] = []
    stack = [tree]
    while stack:
        node = stack.pop() or {}
        frame = node.get("frame") or {}
        if frame:
            found.append(frame)
        stack.extend(node.get("childFrames") or [])
    return found


def _origins(cdp: SocketCDP) -> List[str]:
    """Every origin this session has loaded, in the whole frame tree."""
    origins: List[str] = []
    try:
        tree = cdp.call("Page.getFrameTree", {}).get("frameTree") or {}
    except (WebSocketError, LaunchError):
        tree = {}
    for frame in _frames_in(tree):
        url = str(frame.get("url") or "")
        if not url or url.startswith(("about:", "data:", "blob:", "devtools:")):
            continue
        try:
            origin = "%s://%s" % (urlsplit(url).scheme, urlsplit(url).netloc)
        except ValueError:
            continue
        if origin not in origins:
            origins.append(origin)
    return origins


def wipe(name: str, origins: Sequence[str] = ()) -> Dict[str, Any]:
    """Forget every trace the session's sites left in the profile.

    A restart used to keep cookies, storage and service workers, which is what
    makes a second purchase from the same persona recognisably the same
    shopper.  Everything a site can read back is dropped here: cookies, cache,
    localStorage, IndexedDB, CacheStorage, service worker registrations and
    trust tokens, per origin.  The page that is open is reloaded afterwards so
    the caller is looking at the new, empty state rather than stale DOM.
    """
    cdp, state = _connect(name)
    try:
        cdp.call("Network.enable", {})
        before = cdp.call("Network.getAllCookies", {}).get("cookies") or []
        current = str(state.get("last_url") or "")
        targets = list(origins) or _origins(cdp)
        cdp.call("Network.clearBrowserCookies", {})
        try:
            cdp.call("Network.clearBrowserCache", {})
        except (WebSocketError, LaunchError):
            pass
        cleared: List[str] = []
        for origin in targets:
            try:
                cdp.call("Storage.clearDataForOrigin",
                         {"origin": origin, "storageTypes": "all"})
                cleared.append(origin)
            except (WebSocketError, LaunchError) as exc:
                cleared.append("%s (%s)" % (origin, exc))
        try:
            cdp.call("Storage.clearSharedStorageEntries", {})
        except (WebSocketError, LaunchError):
            pass
        try:
            cdp.call("HeapProfiler.collectGarbage", {})
        except (WebSocketError, LaunchError):
            pass
        try:
            remaining = cdp.evaluate(
                "(() => ({cookies: document.cookie.length,"
                " local: (() => { try { return localStorage.length } catch (e) { return -1 } })(),"
                " session: (() => { try { return sessionStorage.length } catch (e) { return -1 } })()}))()"
            )
        except (WebSocketError, LaunchError):
            remaining = None
        if current and current.startswith(("http://", "https://")):
            try:
                cdp.call("Page.reload", {"ignoreCache": True})
            except (WebSocketError, LaunchError):
                pass
    finally:
        cdp.close()
    return {"ok": True, "session": name, "cookies_dropped": len(before),
            "origins": cleared, "remaining": remaining}


def solve(name: str, timeout: float = 20.0, provider: Optional[str] = None,
          key: Optional[str] = None, service: bool = True,
          service_timeout: float = 120.0) -> Dict[str, Any]:
    """Clear a human-check on the session's current page."""
    from launcher import captcha

    cdp, state = _connect(name)
    headless = _truthy(state.get("headless"))
    try:
        result = captcha.solve(cdp, timeout=timeout, provider=provider, key=key,
                               allow_service=service, service_timeout=service_timeout)
        try:
            url = cdp.evaluate("location.href")
        except (WebSocketError, LaunchError):
            url = None
        after: Any = None
        try:
            view = cdp.evaluate("({title: document.title, url: location.href, "
                                "text: (document.body && document.body.innerText) || ''})")
            if isinstance(view, dict):
                after = {"url": view.get("url"), "title": view.get("title"),
                         "blocked": classify_block(view)}
        except (WebSocketError, LaunchError):
            pass
    finally:
        cdp.close()
    if result.get("needs") and headless:
        result["needs"] += " (this session is headless; a visible one can be clicked by hand)"
    return {"session": name, "url": url, "after": after, **result}


def swap(name: str, persona: Optional[str] = None, purge: bool = True,
         keep_url: bool = True, headless: Optional[bool] = None,
         chrome: Optional[str] = None, proxy: Optional[str] = None,
         timeout: float = 30.0, exclude: Sequence[str] = (),
         keep_route: bool = False, reroute: bool = False) -> Dict[str, Any]:
    """Put a different device at the same address in one step.

    `roll` followed by `restart` is the same three commands every time and each
    can be forgotten halfway.  This closes the session with its profile already
    thrown away, picks a persona on the same browser and platform that no other
    live session is using (the old one included, unless `--persona` names it),
    and reopens the page the caller was on.  The result is a different user
    agent, screen, GPU, canvas noise and cookie jar at the same URL: to the
    next site visited, a first-time visitor on a machine they have never used
    before.

    The *route* swaps with the device when the route pool has an entry the old
    persona did not hold: changing the fingerprint while keeping the exit IP
    leaves a thread that joins both visits.  ``keep_route`` stays on the old
    exit (right when the destination pins sessions to an IP), ``reroute`` also
    replaces a route the chosen persona carries itself.
    """
    from fpr import proxypool
    from models import store

    state = load_state(name)
    if not state or not int(state.get("pid") or 0) or not _pid_alive(int(state["pid"])):
        raise BrowseError("session %r is not running" % name)
    current = str(state.get("persona") or "")
    old = _persona(current) if current else {}
    browser = str(old.get("browser") or (old.get("ch") or {}).get("brand") or "").lower()
    platform = str(old.get("platform") or "")

    if persona:
        row = store.get(persona)
        if row is None:
            raise BrowseError("no persona named %r; list them with `fps list`" % persona)
        replacement = dict(row.get("persona") or {})
        replacement["name"] = row.get("name")
    else:
        taken = {str(item.get("persona") or "") for item in list_sessions()}
        taken.add(current)
        taken.update(exclude)
        pool = [row for row in store.list_profiles()
                if str(row.get("platform") or "") == platform
                and row.get("browser") == browser
                and row.get("name") not in taken]
        if not pool:
            pool = [row for row in store.list_profiles()
                    if row.get("name") not in taken and str(row.get("platform") or "") == platform]
        if not pool:
            raise BrowseError("no unused %s persona to swap in; add one with `fps gen --count 1 "
                              "--browser %s --platform %s`" % (platform or "matching", browser, platform))
        # Least-used first, so a pool is spent evenly instead of hammering one device.
        fewest = min(int(row.get("hits") or 0) for row in pool)
        pool = [row for row in pool if int(row.get("hits") or 0) == fewest]
        row = random.choice(pool)
        replacement = dict(row.get("persona") or {})
        replacement["name"] = row.get("name")

    old_url = None
    if old.get("proxy"):
        try:
            old_url = old.get("proxyUrl") or proxypool.to_url(old["proxy"])
        except proxypool.PoolError:
            old_url = old.get("proxyUrl")
    reused_route = False

    def free_outgoing() -> None:
        """The persona left behind stops holding a route (one holder per URL)."""
        if not current or current == replacement.get("name"):
            return
        left = store.get(current)
        if left is None:
            return
        persona_left = dict(left.get("persona") or {})
        for key in ("proxy", "proxyUrl", "proxyMeta"):
            persona_left.pop(key, None)
        store.upsert(name=current, pool=left.get("pool") or "default",
                     browser=left.get("browser") or browser,
                     platform=left.get("platform") or platform,
                     entropy=float(left.get("entropy_bits") or 0.0),
                     fpjs=float(left.get("score") or 0.0), persona=persona_left)

    def carry_route() -> None:
        """Move the old exit onto the incoming persona and give one holder."""
        replacement["proxy"] = dict(old["proxy"])
        if old_url:
            replacement["proxyUrl"] = old_url
        if old.get("proxyMeta"):
            replacement["proxyMeta"] = dict(old["proxyMeta"])
        stored = store.get(str(replacement.get("name") or ""))
        if stored is not None:
            store.upsert(name=str(replacement["name"]),
                         pool=stored.get("pool") or "default",
                         browser=stored.get("browser") or browser,
                         platform=stored.get("platform") or platform,
                         entropy=float(stored.get("entropy_bits") or 0.0),
                         fpjs=float(stored.get("score") or 0.0),
                         persona=replacement)
        free_outgoing()

    if proxy is None and keep_route and old.get("proxy"):
        # Carrying the exit on purpose keeps a destination that pins sessions
        # to an IP working.
        carry_route()
    elif proxy is None and not keep_route:
        held = {item for item in (old_url, replacement.get("proxyUrl")) if item}
        if reroute or not replacement.get("proxy"):
            entry = proxypool.take(replacement, avoid=held)
            if entry is not None:
                stored = store.get(str(replacement.get("name") or ""))
                if stored is not None:
                    store.upsert(name=str(replacement["name"]),
                                 pool=stored.get("pool") or "default",
                                 browser=stored.get("browser") or browser,
                                 platform=stored.get("platform") or platform,
                                 entropy=float(stored.get("entropy_bits") or 0.0),
                                 fpjs=float(stored.get("score") or 0.0),
                                 persona=replacement)
                free_outgoing()
            elif old.get("proxy") and old_url and not replacement.get("proxyUrl"):
                # Pool spent: staying on the old exit is better than falling
                # back to the host's real address, but it is a shared thread.
                carry_route()
                reused_route = True
            elif old.get("proxy") and old_url and replacement.get("proxyUrl") == old_url:
                reused_route = True

    url = str(state.get("last_url") or "about:blank") if keep_url else "about:blank"
    was_headless = _truthy(state.get("headless"))
    closed = close_session(name, purge=purge, timeout=timeout)
    if not closed.get("ok"):
        raise BrowseError(closed.get("error") or "could not close session %r" % name)
    result = open_session(
        name, replacement,
        headless=was_headless if headless is None else headless,
        chrome=chrome or state.get("chrome"), proxy=proxy or state.get("proxy"),
        url=url, timeout=timeout, previous=state.get("persona"),
    )
    store.bump_hits(str(replacement.get("name") or ""))
    clash = [item["session"] for item in list_sessions()
             if item["session"] != name
             and item.get("persona") == replacement.get("name")]
    out = {"ok": True, "session": name, "from": current or None,
           "to": replacement.get("name"), "url": url, "purged": purge,
           "headless": result.get("headless", was_headless)}
    if proxy is None:
        out["route"] = (replacement.get("proxyUrl") or None)
        if reused_route:
            out["route_warning"] = ("no free route in the pool: the old exit %r was kept"
                                    % (old_url or "?"))
    if clash:
        # Two sessions on one persona is not wrong, but a collector that sees
        # both can join them, which is the thing a swap is for.
        out["warning"] = ("persona %r is also open in %s"
                          % (replacement.get("name"), ", ".join(clash)))
    return out


# A refusal by address is worth another exit; a challenge can also be the
# browser or the reputation, so it is retried only when asked.
EVADABLE = ("denied", "rate-limited")


def evade(name: str, timeout: float = 30.0, force: bool = False,
          chrome: Optional[str] = None) -> Dict[str, Any]:
    """Move the same session to a different exit and retry the page.

    The device, profile and cookies stay; only the route changes, so a block
    that was about the address (403/429) is not retried behind a brand-new
    identity that the site would read as a different visitor.  The refused
    route is cooled for this host so neither the immediate retry nor a later
    claim hands it back.
    """
    from fpr import proxypool
    from models import store

    state = load_state(name)
    cdp, _ = _connect(name)
    try:
        view = _view(cdp)
    finally:
        cdp.close()
    block = classify_block(view)
    url = str(view.get("url") or state.get("last_url") or "")
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if not host:
        raise BrowseError("the session has no http(s) page to retry")
    if block is None and not force:
        raise BrowseError("the page is not blocked; run `fps browse evade --force` to move anyway")
    if block is not None and block.get("kind") not in EVADABLE and not force:
        raise BrowseError("this is a %s page; clear it with `fps browse solve` (or pass --force)"
                          % block.get("kind"))

    current = str(state.get("persona") or "")
    row = store.get(current) if current else None
    if row is None:
        raise BrowseError("the session's persona %r is gone; use `fps browse swap`" % current)
    persona = dict(row.get("persona") or {})
    persona["name"] = current
    old_payload = dict(persona.get("proxy") or {}) or None
    old_url = persona.get("proxyUrl")
    if not old_url and persona.get("proxy"):
        try:
            old_url = proxypool.to_url(persona["proxy"])
        except proxypool.PoolError:
            old_url = None
    if not old_url:
        raise BrowseError("the session has no route to move: open it with a pool route first "
                          "(or use `fps browse swap`)")

    if state.get("proxy"):
        raise BrowseError("the session was opened with an explicit --proxy; swap it there")
    old_display = net.proxy_url(persona.get("proxy")) or None
    headless = _truthy(state.get("headless"))
    if block is not None:
        proxypool.cool(host, old_url)
    held = {old_url} | set(proxypool.cooled(host))
    entry = proxypool.take(persona, avoid=held)
    if entry is None:
        return {"ok": False, "session": name, "url": url, "host": host,
                "blocked": block, "route": net.proxy_url(persona.get("proxy")),
                "error": "no other free route for %s: every unheld route is cooling here" % host,
                "next": "add routes with `fps pool add URL`, or `fps browse swap`"}

    closed = close_session(name, purge=False, timeout=timeout)
    if not closed.get("ok"):
        raise BrowseError(closed.get("error") or "could not close the session for the route move")
    retry_url = url if url.startswith(("http://", "https://")) else state.get("last_url")
    try:
        opened = open_session(
            name, persona, headless=headless, chrome=chrome,
            proxy=entry["url"], url=retry_url, timeout=timeout,
            previous=state.get("persona"),
        )
    except BrowseError:
        # Put the refused route back rather than leave the session down.
        if old_payload is not None:
            persona["proxy"] = old_payload
            persona["proxyUrl"] = old_url
        store.upsert(name=current, pool=row.get("pool") or "default",
                     browser=row.get("browser") or "chrome",
                     platform=row.get("platform") or "windows",
                     entropy=float(row.get("entropy_bits") or 0.0),
                     fpjs=float(row.get("score") or 0.0), persona=persona)
        open_session(name, persona, headless=headless, chrome=chrome,
                     proxy=old_url, url=retry_url, timeout=timeout)
        raise
    cdp, _ = _connect(name)
    try:
        after_view = _view(cdp)
    finally:
        cdp.close()
    after = classify_block(after_view)
    if after is not None:
        proxypool.cool(host, entry["url"])
    blank = (after_view.get("url") or "").split("#", 1)[0]
    result = {
        "ok": after is None,
        "session": name,
        "url": after_view.get("url"),
        "host": host,
        "evaded": after is None,
        "from": old_display,
        "route": net.proxy_url(entry["proxy"]),
        "blocked": after,
        "before": block,
        "title": after_view.get("title"),
        "headless": opened.get("headless", headless),
    }
    if after is not None:
        result["error"] = ("the new exit is %s too; the wall is not only the address"
                           % (after.get("kind") or "blocked"))
        result["next"] = "`fps browse solve` for a challenge, or `fps browse swap` for a new device"
    elif block is not None:
        result["retried"] = retry_url == url
    return result


def wait_until(name: str, until: str = "free", selector: Optional[str] = None,
               timeout: float = 30.0) -> Dict[str, Any]:
    """Wait for a challenge to clear, or for an element to appear."""
    started = time.time()
    deadline = started + timeout
    last: Dict[str, Any] = {}
    while time.time() < deadline:
        cdp, _ = _connect(name)
        try:
            view = _view(cdp)
            blocked = classify_block(view)
            last = {"url": view.get("url"), "blocked": blocked}
            if until == "free":
                if blocked is None:
                    return {"ok": True, "session": name,
                            "waited": round(time.time() - started, 1),
                            "url": view.get("url"), "title": view.get("title")}
            elif until == "selector":
                if not selector:
                    raise BrowseError("--until selector needs --selector")
                found = cdp.evaluate("!!document.querySelector(%s)" % json.dumps(selector))
                if found:
                    return {"ok": True, "session": name, "url": view.get("url"),
                            "selector": selector}
            else:
                raise BrowseError("--until must be `free` or `selector`")
        finally:
            cdp.close()
        time.sleep(0.5)
    return {"ok": False, "session": name, "error": "timed out after %.0fs" % timeout, "last": last}


def _stop_browser(pid: int, cdp_url: Optional[str] = None, port: Optional[int] = None,
                  timeout: float = 5.0) -> Dict[str, Any]:
    """End a browser the way quitting does, so its profile keeps what it was told.

    Asked to close, Chrome writes cookies, storage and history to the profile on
    the way out; signalled, it does not write what it had not already written.
    Measured on this machine: a `max-age` cookie set immediately before a clean
    close was there after reopening, and the same cookie after SIGTERM was not.
    So the close is asked for first, over the stored debug URL or one found from
    the port, and signals are the fallback for a browser that will not go.
    """
    if pid <= 0:
        return {"exited": True, "asked": False, "signalled": None}
    asked = False
    url = cdp_url
    if not url and port:
        try:
            url = (http_json(int(port), "/json/version") or {}).get("webSocketDebuggerUrl")
        except (WebSocketError, OSError, ValueError):
            url = None
    if url:
        try:
            cdp = SocketCDP.connect(url, timeout=min(timeout, 5.0))
            try:
                cdp.call("Browser.close", timeout=min(timeout, 5.0))
                asked = True
            finally:
                cdp.close()
        except (WebSocketError, OSError):
            asked = False
    end = time.time() + timeout
    while time.time() < end and _pid_alive(pid):
        time.sleep(0.05)
    signalled = None
    if _pid_alive(pid):
        for sig, wait in ((signal.SIGTERM, timeout / 2), (signal.SIGKILL, 2.0)):
            signalled = "sigterm" if sig == signal.SIGTERM else "sigkill"
            try:
                os.kill(pid, sig)
            except OSError:
                break
            stop_at = time.time() + wait
            while time.time() < stop_at and _pid_alive(pid):
                time.sleep(0.05)
            if not _pid_alive(pid):
                break
    return {"exited": not _pid_alive(pid), "asked": asked, "signalled": signalled}


def close_session(name: str, purge: bool = False, timeout: float = 5.0) -> Dict[str, Any]:
    """End a session's browser the way quitting does; `timeout` is the wait before signals."""
    timeout = float(timeout)
    if timeout <= 0:
        raise BrowseError("--timeout must be greater than zero")
    state = load_state(name)
    keeper = int(state.get("keeper_pid") or 0)
    if keeper:
        try:
            os.kill(keeper, signal.SIGTERM)
        except OSError:
            pass
    pid = int(state.get("pid") or 0)
    stopped = _stop_browser(pid, state.get("cdp"), port=state.get("port"), timeout=timeout)
    if not stopped["exited"]:
        # The record is the only thing that can find this browser again, so a
        # browser that ignored both the close and the signals keeps its session
        # instead of being orphaned under a deleted name.
        return {"ok": False, "session": name, "closed": False,
                "error": "the browser (pid %s) did not exit; it was asked to close and then "
                         "signalled, and its session record is kept so it can be found"
                         % state.get("pid"),
                "how": stopped}
    _record_ending(name, stopped, pid)
    _state_path(name).unlink(missing_ok=True)
    (sessions_dir() / name / "keeper.status").unlink(missing_ok=True)
    if purge:
        shutil.rmtree(sessions_dir() / name, ignore_errors=True)
    return {"ok": True, "session": name, "closed": True, "profile_kept": not purge,
            "how": stopped}


# --------------------------------------------------------------------------
# one entry point for the CLI
# --------------------------------------------------------------------------

def run(args: Any) -> Dict[str, Any]:
    """Dispatch one ``fps browse`` verb and translate every failure."""
    command = getattr(args, "browse_command", None)
    name = getattr(args, "session", "default") or "default"
    try:
        if command == "open":
            if not args.persona and not getattr(args, "fresh", False):
                raise BrowseError("open needs --persona NAME, or --fresh to draw one")
            persona = (_persona(args.persona) if args.persona else fresh_persona(
                args.browser or "chrome", args.platform or "mac",
                route=not getattr(args, "no_route", False)))
            out = open_session(name, persona, headless=args.headless,
                               chrome=args.chrome, proxy=args.proxy,
                               url=args.url, timeout=args.timeout)
            route = persona.get("proxy")
            if args.proxy:
                try:
                    route = net.parse(args.proxy)
                except net.ProxyError:
                    route = None
            if route:
                from fpr import egress

                audit_persona = dict(persona)
                if args.proxy:
                    audit_persona["proxy"] = route
                info: Dict[str, Any] = {"scheme": route.get("scheme"), "host": route.get("host"),
                                        "expected_ip": egress.expected_ip(audit_persona)}
                if getattr(args, "check_route", True):
                    cdp, _ = _connect(name)
                    try:
                        report = egress.audit(cdp, audit_persona)
                    finally:
                        cdp.close()
                    info["audit"] = report
                    # An open is not undone by a bad route: the caller sees both
                    # and decides.  The warning text is the summary, not a log.
                    if not report.get("ok"):
                        parts = [report.get("status") or "unknown"] + list(report.get("leaks") or [])
                        info["warning"] = "; ".join(parts)
                out["route"] = info
            return out
        if command == "state":
            sessions = list_sessions()
            # A keeper alive but failing means the pages here are not the
            # persona right now.  The verb still lists every session; the exit
            # status is what a script reads, and the names say which one.
            wedged = [entry["session"] for entry in sessions
                      if entry["keeper"]["running"] and entry["keeper"].get("error")]
            # `ok` and the exit status stay about keepers: a script that treats
            # this verb's failure as "a keeper is broken" keeps working.  A
            # profile whose endings keep costing writes is named separately.
            costing = [entry["session"] for entry in sessions
                       if entry["recent"]["cost_writes"] >= COSTING_WRITES]
            summary = {"ok": not wedged, "sessions": sessions, "wedged": wedged}
            if costing:
                summary["costing_writes"] = costing
            return summary
        if command == "endings":
            return endings(name)
        if command == "restart":
            return restart_keeper(name)
        if command == "watch":
            return watch_keeper(name, timeout=args.timeout)
        if command == "supervise":
            return supervise(args.session, interval=args.interval, wait=args.wait,
                             duration=args.duration, grace=args.grace)
        if command == "go":
            result = navigate(name, args.url, timeout=args.timeout)
            if args.evade and not result.get("ok") and \
                    (result.get("blocked") or {}).get("kind") in EVADABLE:
                retried = evade(name, timeout=args.timeout)
                retried["attempts"] = 2
                retried["first"] = result.get("blocked")
                return retried
            return result
        if command == "snapshot":
            return snapshot(name, html=args.html)
        if command == "read":
            return read(name)
        if command == "click":
            return click(name, args.ref, wait=args.wait)
        if command == "type":
            return type_text(name, args.ref, args.text, submit=args.submit)
        if command == "find":
            return find(name, args.query, limit=args.limit)
        if command == "select":
            return select_option(name, args.ref, args.value)
        if command == "back":
            return back(name, steps=args.steps)
        if command == "key":
            return press(name, args.key)
        if command == "scroll":
            return scroll(name, args.delta)
        if command == "eval":
            return evaluate(name, args.expression)
        if command == "shot":
            return screenshot(name, args.path)
        if command == "wait":
            return wait_until(name, until=args.until, selector=args.selector,
                              timeout=args.timeout)
        if command == "stream":
            return stream(name, seconds=args.seconds, play=args.play, player=args.player)
        if command == "evade":
            return evade(name, timeout=args.timeout, force=args.force,
                         chrome=args.chrome)
        if command == "close":
            return close_session(name, purge=args.purge, timeout=args.timeout)
        if command == "wipe":
            return wipe(name, origins=args.origin or ())
        if command == "solve":
            return solve(name, timeout=args.timeout, provider=args.provider,
                         key=args.key, service=not args.no_service,
                         service_timeout=args.service_timeout)
        if command == "swap":
            return swap(name, persona=args.persona, purge=not args.keep_profile,
                        keep_url=not args.blank, headless=args.headless,
                        chrome=args.chrome, proxy=args.proxy, timeout=args.timeout,
                        exclude=args.exclude or (), keep_route=args.keep_route,
                        reroute=args.reroute)
        raise BrowseError("unknown browse command %r" % (command,))
    except BrowseError:
        raise
    except (WebSocketError, LaunchError) as exc:
        raise BrowseError(str(exc)) from exc
