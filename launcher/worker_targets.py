"""Give worker targets the same persona the page has.

``patch.js`` wraps the page's ``Worker`` and ``SharedWorker`` constructors, so a
worker the page creates starts from the persona before its first line.  A
service worker is different: the browser starts it from the registration, in a
target of its own, and neither a new-document script nor
``Emulation.setUserAgentOverride`` sent to the page reaches it.  Chrome 156
reported that gap on `abrahamjuliot.github.io/creepjs`, whose
``ServiceWorkerGlobalScope`` block read ``Chrome/156.0.0.0``,
``userAgentData: Google Chrome 156`` and the physical GPU while the page frame
read the Safari persona.

``Target.setAutoAttach`` with ``waitForDebuggerOnStart`` pauses each worker
before it runs.  The same bootstrap the constructor shim builds is evaluated in
that paused target -- the page publishes its own
``__FPS_WORKER_CONTEXT_SOURCE__`` and ``__FPS_WORKER_TIME_SOURCE__``, so a
worker target and a worker the page made run one implementation -- and then the
worker is resumed.  Every path that resumes is in a ``finally``: a paused worker
left paused is worse than an unpatched one, because it stalls the page.
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from fix.redact import redact_persona
from launcher.cdp import CDPError
from launcher.ws import WebSocketError

WORKER_TYPES = ("service_worker", "shared_worker", "worker")

# Read once, on the page: the sources the constructor shim already uses.
SOURCES_JS = (
    "({context: globalThis.__FPS_WORKER_CONTEXT_SOURCE__ || null,"
    " time: globalThis.__FPS_WORKER_TIME_SOURCE__ || null})"
)

# What a worker target is worth pausing for.  The catch-all keeps pages and
# iframes out: this installer configures workers, and only workers.
def worker_filter() -> List[Dict[str, Any]]:
    return [{"type": kind, "exclude": False} for kind in WORKER_TYPES] + [{"exclude": True}]


def bootstrap_expression(sources: Optional[Dict[str, Any]],
                         persona: Dict[str, Any]) -> Optional[str]:
    """The body ``patch.js`` builds for a worker, or ``None`` without sources.

    The persona is the redacted copy the page already holds: a credential in
    persona storage has no business inside a worker target either.
    """
    source = sources or {}
    context = source.get("context")
    clock = source.get("time")
    if not context or not clock:
        return None
    payload = json.dumps(redact_persona(persona), default=str, sort_keys=True)
    return ("self.__FPS_PERSONA__ = %s;\n(%s)(self, self.__FPS_PERSONA__, %s);"
            % (payload, context, clock))


class WorkerTargets:
    """Pause, configure and resume every worker target of one page."""

    def __init__(self, cdp: Any, persona: Dict[str, Any],
                 page_eval: Callable[[], Any], session_id: Optional[str] = None) -> None:
        self.cdp = cdp
        self.persona = persona
        self.page_eval = page_eval
        self.session_id = session_id
        self.installed = False
        self.configured = 0
        # Events that are not a worker attaching still matter to the caller:
        # ``Page.loadEventFired`` arrives through the same queue, and dropping
        # it here left every navigation waiting out its timeout.
        self.events: List[Dict[str, Any]] = []
        self._bootstrap: Optional[str] = None
        self._sources_missing = False
        self._busy = False
        self._handled = set()

    # -- setup -------------------------------------------------------------

    def install(self) -> int:
        """Ask the browser to pause each new worker, then drain what is pending."""
        try:
            self.cdp.call(
                "Target.setAutoAttach",
                {
                    "autoAttach": True,
                    "waitForDebuggerOnStart": True,
                    "flatten": True,
                    "filter": worker_filter(),
                },
                session_id=self.session_id,
            )
        except (CDPError, WebSocketError):
            # A build without worker filters still gets the page and its
            # constructor shim; there is nothing to resume, so nothing hangs.
            self.installed = False
            return 0
        self.installed = True
        # The transport hands over an attachment as soon as it reads one, so a
        # worker created during a long evaluate is resumed instead of waiting
        # for that evaluate to return.
        self.cdp.listener = self._on_event
        return self.pump()

    def _on_event(self, message: Dict[str, Any]) -> None:
        if self._busy or not self.installed:
            return
        if message.get("method") != "Target.attachedToTarget":
            return
        self._busy = True
        try:
            self._handle(message.get("params") or {})
        finally:
            self._busy = False

    # -- the loop ----------------------------------------------------------

    def pump(self, budget: float = 0.2) -> int:
        """Act on worker targets that attached since the last look."""
        if not self.installed:
            return 0
        deadline = time.time() + max(0.0, budget)
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                return self.configured
            try:
                event = self.cdp.poll(timeout=min(remaining, 0.05))
            except (CDPError, WebSocketError):
                return self.configured
            if event is None:
                continue
            if event.get("method") == "Target.attachedToTarget":
                self._handle(event.get("params") or {})
                continue
            self.events.append(event)
            if len(self.events) > 50:
                del self.events[:-50]

    def forget(self) -> None:
        """Drop kept events, so a navigation cannot match an earlier one's load."""
        self.events.clear()

    def saw(self, method: str) -> bool:
        return any(event.get("method") == method for event in self.events)

    def _handle(self, params: Dict[str, Any]) -> None:
        session = params.get("sessionId")
        if not session or session in self._handled:
            return
        self._handled.add(session)
        kind = str((params.get("targetInfo") or {}).get("type") or "")
        try:
            if kind in WORKER_TYPES:
                self._apply(session)
        finally:
            # Even a worker this module cannot configure has to run.
            self._resume(session)

    def _apply(self, session: str) -> bool:
        for method, params in self._emulation():
            try:
                self.cdp.call(method, params, session_id=session)
            except (CDPError, WebSocketError):
                # Not every domain answers on a service worker; the script
                # below is what carries the persona there.
                continue
        expression = self.bootstrap()
        if expression is None:
            return False
        try:
            self.cdp.call(
                "Runtime.evaluate",
                {"expression": expression, "returnByValue": False, "awaitPromise": False},
                session_id=session,
            )
        except (CDPError, WebSocketError):
            return False
        self.configured += 1
        return True

    def _resume(self, session: str) -> None:
        try:
            self.cdp.call("Runtime.runIfWaitingForDebugger", {}, session_id=session)
        except (CDPError, WebSocketError):
            pass

    # -- what a worker is told --------------------------------------------

    def _emulation(self) -> List[Tuple[str, Dict[str, Any]]]:
        # Imported here: ``launch`` imports this module at import time.
        from launcher.launch import user_agent_metadata

        override: Dict[str, Any] = {
            "userAgent": self.persona.get("ua") or "",
            "acceptLanguage": ",".join(self.persona.get("languagesZ") or ["en-US"]),
            "platform": self.persona.get("platformKey") or "Win32",
        }
        metadata = user_agent_metadata(self.persona)
        if metadata is not None:
            override["userAgentMetadata"] = metadata
        calls: List[Tuple[str, Dict[str, Any]]] = [("Emulation.setUserAgentOverride", override)]
        if self.persona.get("timezone"):
            calls.append(("Emulation.setTimezoneOverride",
                          {"timezoneId": self.persona["timezone"]}))
        if self.persona.get("languagesZ"):
            calls.append(("Emulation.setLocaleOverride",
                          {"locale": self.persona["languagesZ"][0]}))
        return calls

    def bootstrap(self) -> Optional[str]:
        if self._bootstrap is not None:
            return self._bootstrap
        if self._sources_missing:
            return None
        try:
            sources = self.page_eval()
        except (CDPError, WebSocketError):
            sources = None
        expression = bootstrap_expression(sources if isinstance(sources, dict) else None,
                                          self.persona)
        if expression is None:
            # The patch has not run on the page yet; ask again next time
            # instead of caching the failure.
            return None
        self._bootstrap = expression
        return self._bootstrap
