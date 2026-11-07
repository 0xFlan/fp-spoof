"""Who sends Chromium's client hints, and what the launcher hands Chrome.

Chrome builds every ``sec-ch-ua*`` request header and the values behind
``navigator.userAgentData`` from the ``userAgentMetadata`` it is given.  A
Safari or Firefox persona has neither, so the launcher must not hand it any
metadata at all -- omitting the parameter is the only form Chrome accepts,
because it rejects ``null`` outright.
"""

import random

from fpr.fingerprint import gen
from launcher import launch


def _override(persona):
    sent = []
    launch.apply_persona_overrides(
        lambda method, params: sent.append((method, params)),
        persona, None, emulate_timezone=False,
    )
    return next(params for method, params in sent
                if method == "Emulation.setUserAgentOverride")


def test_chromium_personas_carry_hint_metadata():
    for seed, browser, platform in ((5, "chrome", "mac"), (6, "edge", "windows"),
                                    (8, "chrome", "linux")):
        persona = gen(random.Random(seed), browser, platform)
        metadata = launch.user_agent_metadata(persona)
        assert launch.sends_client_hints(persona), browser
        assert metadata is not None, browser
        assert metadata["brands"], browser
        assert metadata["fullVersionList"], browser


def test_safari_personas_carry_no_hint_metadata():
    for seed, platform in ((3, "mac"), (7, "ios")):
        persona = gen(random.Random(seed), "safari", platform)
        assert not launch.sends_client_hints(persona)
        assert launch.user_agent_metadata(persona) is None


def test_every_hint_the_launcher_counts_is_a_chromium_header():
    for name in ("sec-ch-ua", "sec-ch-prefers-color-scheme", "sec-ch-dpr",
                 "sec-ch-viewport-width", "sec-ch-device-memory", "rtt",
                 "downlink", "ect"):
        assert launch._is_hint_header(name), name
    for name in ("user-agent", "accept-language", "accept-encoding", "cookie"):
        assert not launch._is_hint_header(name), name


def test_the_opt_in_list_asks_for_everything_a_detector_asks_for():
    for name in ("viewport-width", "viewport-height", "dpr", "device-memory",
                 "rtt", "downlink", "ect", "sec-ch-prefers-color-scheme",
                 "sec-ch-prefers-reduced-motion"):
        assert name in launch.ACCEPT_CH_HINTS, name
    # The identity trio is sent without asking, and is not an Accept-CH token.
    assert "sec-ch-ua" not in launch.ACCEPT_CH_HINTS


def test_an_unknown_engine_sends_no_hints():
    assert not launch.sends_client_hints({"browser": "firefox"})
    assert not launch.sends_client_hints({"browser": "Safari"})
    assert not launch.sends_client_hints({})
    assert not launch.sends_client_hints(None)


def test_the_override_omits_the_metadata_a_safari_persona_has_none_of():
    persona = gen(random.Random(3), "safari", "mac")
    override = _override(persona)
    assert "userAgentMetadata" not in override
    assert override["userAgent"] == persona["ua"]
    assert override["platform"] == persona["platformKey"]


def test_a_chromium_persona_still_sends_its_metadata():
    persona = gen(random.Random(5), "chrome", "mac")
    override = _override(persona)
    assert override["userAgentMetadata"]["brands"]
    assert override["userAgentMetadata"]["platform"] == "macOS"
