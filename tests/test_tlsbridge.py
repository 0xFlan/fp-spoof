"""The optional TLS bridge chooses a profile and scopes Chrome's trust."""

import pytest

from fpr.tlsbridge import TlsBridge, TlsBridgeError, _bridge_upstream, _upstream_url, fingerprint_for


def test_profiles_follow_browser_families():
    assert fingerprint_for({"browser": "chrome", "platform": "windows"}) == "chrome@131"
    assert fingerprint_for({"browser": "edge", "platform": "linux"}) == "chrome@131"
    assert fingerprint_for({"browser": "safari", "platform": "mac"}) == "safari@16.0"
    assert fingerprint_for({"browser": "safari", "platform": "ios"}) == "ios@14"


def test_upstream_proxy_keeps_credentials_out_of_the_browser():
    url = _upstream_url(
        {"scheme": "socks5", "host": "proxy.example", "port": 1080,
         "username": "alice", "password": "p@ss word"}
    )
    assert url == "socks5://alice:p%40ss%20word@proxy.example:1080"
    assert _upstream_url({"mode": "direct"}) is None


def test_authenticated_socks_upstream_is_wrapped_before_argv():
    url, relay = _bridge_upstream(
        {"scheme": "socks5", "host": "proxy.example", "port": 1080,
         "username": "alice", "password": "p@ss word"}
    )
    try:
        assert url.startswith("socks5://127.0.0.1:"), url
        assert "alice" not in url and "p%40ss" not in url
        assert relay is not None and relay.has_credentials
    finally:
        if relay is not None:
            relay.close()


def test_authenticated_http_upstream_is_refused_instead_of_leaked():
    with pytest.raises(TlsBridgeError, match="authenticated HTTP/SOCKS4"):
        _bridge_upstream(
            {"scheme": "http", "host": "proxy.example", "port": 8080,
             "username": "alice", "password": "p@ss word"}
        )


def test_chrome_flags_pin_only_the_bridge_leaf_and_disable_quic():
    bridge = object.__new__(TlsBridge)
    bridge.spki = "abc123"
    flags = bridge.chrome_args()
    assert "--ignore-certificate-errors-spki-list=abc123" in flags
    assert "--disable-quic" in flags
    assert "--proxy-bypass-list=<-loopback>" in flags


def test_bridge_respects_the_webrtc_guard_off_choice():
    bridge = object.__new__(TlsBridge)
    bridge.spki = "abc123"
    policy = "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"
    assert policy in bridge.chrome_args()
    assert policy in bridge.chrome_args("filter")
    assert policy not in bridge.chrome_args("off")
