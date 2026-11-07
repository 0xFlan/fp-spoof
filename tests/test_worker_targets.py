from launcher.cdp import CDPError
from launcher.worker_targets import (
    SOURCES_JS,
    WORKER_TYPES,
    WorkerTargets,
    bootstrap_expression,
    worker_filter,
)


class FakeCDP:
    """A client with the same ``call``/``poll``/``evaluate`` shape the installer uses."""

    def __init__(self, events=None, sources=None, fail=()):
        self.events = list(events or [])
        self.calls = []
        self.sources = sources if sources is not None else {"context": "function c() {}", "time": "function t() {}"}
        self.fail = set(fail)

    def poll(self, timeout=0.2):
        return self.events.pop(0) if self.events else None

    def call(self, method, params=None, timeout=30.0, session_id=None):
        if method in self.fail:
            raise CDPError("%s failed" % method)
        self.calls.append((method, params or {}, session_id))
        return {}

    def evaluate(self, expression, session_id=None, await_promise=False):
        return self.sources


def attached(kind, session, waiting=True):
    return {
        "method": "Target.attachedToTarget",
        "params": {
            "sessionId": session,
            "waitingForDebugger": waiting,
            "targetInfo": {"type": kind, "targetId": "t-" + session},
        },
    }


def test_the_installer_only_asks_to_pause_workers():
    cdp = FakeCDP()
    WorkerTargets(cdp, {"ua": "x"}, lambda: cdp.sources).install()
    method, params, _ = cdp.calls[0]
    assert method == "Target.setAutoAttach"
    assert params["autoAttach"] is True
    assert params["waitForDebuggerOnStart"] is True
    assert params["flatten"] is True
    kinds = [entry.get("type") for entry in params["filter"] if entry.get("type")]
    assert kinds == list(WORKER_TYPES)
    # The last entry catches everything else, so pages and iframes are never paused.
    assert params["filter"][-1] == {"exclude": True}
    assert worker_filter()[-1] == {"exclude": True}


def test_a_service_worker_gets_the_persona_before_it_runs_and_is_resumed():
    persona = {"ua": "Mozilla/5.0 (Macintosh) Safari/605.1.15", "seed": 7, "platformKey": "MacIntel"}
    cdp = FakeCDP(events=[attached("service_worker", "sw1")])
    targets = WorkerTargets(cdp, persona, lambda: cdp.sources)
    targets.install()

    assert targets.configured == 1
    methods = [call[0] for call in cdp.calls]
    assert "Emulation.setUserAgentOverride" in methods
    assert "Runtime.evaluate" in methods
    # Resuming is the last thing done to that target, and it always happens.
    worker_calls = [call for call in cdp.calls if call[2] == "sw1"]
    assert worker_calls[-1][0] == "Runtime.runIfWaitingForDebugger"

    expression = next(params["expression"] for method, params, session in cdp.calls
                      if method == "Runtime.evaluate")
    assert "__FPS_PERSONA__" in expression
    assert "Safari/605.1.15" in expression
    # The same bootstrap the constructor shim builds, from the page's own sources.
    assert cdp.sources["context"] in expression and cdp.sources["time"] in expression


def test_a_shared_worker_is_covered_too():
    cdp = FakeCDP(events=[attached("shared_worker", "shared1")])
    targets = WorkerTargets(cdp, {"ua": "x"}, lambda: cdp.sources)
    targets.install()
    assert targets.configured == 1
    assert any(call[0] == "Runtime.runIfWaitingForDebugger" and call[2] == "shared1"
               for call in cdp.calls)


def test_a_page_target_is_released_without_being_patched():
    cdp = FakeCDP(events=[attached("page", "page1")])
    targets = WorkerTargets(cdp, {"ua": "x"}, lambda: cdp.sources)
    targets.install()
    assert targets.configured == 0
    page_calls = [call[0] for call in cdp.calls if call[2] == "page1"]
    assert page_calls == ["Runtime.runIfWaitingForDebugger"]


def test_a_failing_injection_still_resumes_the_worker():
    cdp = FakeCDP(events=[attached("service_worker", "sw2")], fail={"Runtime.evaluate"})
    targets = WorkerTargets(cdp, {"ua": "x"}, lambda: cdp.sources)
    targets.install()
    resumed = [call for call in cdp.calls
               if call[0] == "Runtime.runIfWaitingForDebugger" and call[2] == "sw2"]
    assert resumed, "a paused worker that is never resumed stalls the page"


def test_without_page_sources_the_worker_is_resumed_unpatched():
    cdp = FakeCDP(events=[attached("service_worker", "sw3")], sources={})
    targets = WorkerTargets(cdp, {"ua": "x"}, lambda: cdp.sources)
    targets.install()
    assert targets.configured == 0
    assert any(call[0] == "Runtime.runIfWaitingForDebugger" and call[2] == "sw3"
               for call in cdp.calls)
    # Not cached as a permanent failure: a later pump may find the patch loaded.
    assert targets.bootstrap() is None


def test_bootstrap_expression_needs_both_sources():
    persona = {"ua": "x"}
    assert bootstrap_expression(None, persona) is None
    assert bootstrap_expression({"context": "c"}, persona) is None
    expression = bootstrap_expression({"context": "c", "time": "t"}, persona)
    assert expression and expression.startswith("self.__FPS_PERSONA__ = ")
    assert "(c)(self, self.__FPS_PERSONA__, t)" in expression


def test_a_client_without_auto_attach_reports_no_coverage():
    class Old(FakeCDP):
        def call(self, method, params=None, timeout=30.0, session_id=None):
            raise CDPError("'Target.setAutoAttach' wasn't found")

    targets = WorkerTargets(Old(), {"ua": "x"}, lambda: {})
    assert targets.install() == 0
    assert targets.installed is False
    assert targets.pump() == 0


def test_sources_are_read_from_the_page():
    cdp = FakeCDP()
    targets = WorkerTargets(cdp, {"ua": "x"}, lambda: cdp.evaluate(SOURCES_JS))
    targets.install()
    assert targets.bootstrap() is not None
    assert SOURCES_JS.startswith("({context:")
