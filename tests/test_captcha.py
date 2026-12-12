"""The captcha solver, driven against a fake page and a fake provider.

No browser and no network: the frame tree, the widget box and the vendor's
JSON are all stubs, so the parts under test are the ones that decide where a
click lands and what is written back, which is where a solver actually fails.
"""

import json

import pytest

from launcher import captcha

TURNSTILE_FRAME = ("https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/b/"
                   "turnstile?k=0x4AAAAAAABsitekey123&theme=auto")


class FakeCDP:
    """Just enough CDP: frames, boxes, one isolated world, one clickable box."""

    def __init__(self, frame_url=TURNSTILE_FRAME, box=(100.0, 200.0, 400.0, 265.0),
                 checkbox=(30.0, 32.0), token_after=1, drops_frame_after=None):
        self.frame_url = frame_url
        self.drops_frame_after = drops_frame_after
        self.box = box
        self.checkbox = checkbox
        self.token_after = token_after
        self.presses = 0
        self.calls = []
        self.released_after = None

    def call(self, method, params=None):
        params = params or {}
        self.calls.append((method, params))
        if method == "Page.getFrameTree":
            children = [{"frame": {"id": "f1", "url": self.frame_url}}]
            if self.drops_frame_after is not None and self.presses >= self.drops_frame_after:
                children = []
            return {"frameTree": {"frame": {"id": "main", "url": "https://shop.test/cart"},
                                  "childFrames": children}}
        if method == "DOM.getFrameOwner":
            return {"backendNodeId": 5}
        if method == "DOM.getBoxModel":
            x1, y1, x2, y2 = self.box
            return {"model": {"content": [x1, y1, x2, y1, x2, y2, x1, y2]}}
        if method == "Page.createIsolatedWorld":
            return {"executionContextId": 3}
        if method == "Runtime.evaluate":
            if params.get("contextId") == 3:
                if self.checkbox is None:
                    return {"result": {"value": None}}
                return {"result": {"value": {"x": self.checkbox[0], "y": self.checkbox[1]}}}
            return {"result": {"value": None}}
        if method == "Input.dispatchMouseEvent":
            if params.get("type") == "mousePressed":
                self.presses += 1
            if params.get("type") == "mouseReleased":
                self.released_after = self.presses
        return {}

    def evaluate(self, expression):
        if expression is captcha.TOKEN_JS:
            return {"tokens": ["turnstile"] if self.presses >= self.token_after else [],
                    "frame": self.frame_url}
        if expression.startswith("(") and "cf-turnstile-response" in expression:
            return True
        return "https://shop.test/cart"


def test_a_frame_is_matched_to_its_vendor():
    assert captcha._frame_kind(TURNSTILE_FRAME) == "turnstile"
    assert captcha._frame_kind("https://www.google.com/recaptcha/api2/anchor?k=x") == "recaptcha"
    assert captcha._frame_kind("https://geo.captcha-delivery.com/captcha/?x=1") == "datadome"
    assert captcha._frame_kind("https://shop.test/") is None


def test_the_sitekey_comes_out_of_the_frame_url():
    assert captcha._sitekey(TURNSTILE_FRAME) == "0x4AAAAAAABsitekey123"
    assert captcha._sitekey("https://www.google.com/recaptcha/api2/anchor?k=6Lc_real_key") == "6Lc_real_key"
    assert captcha._sitekey("https://challenges.cloudflare.com/x?render=explicit") is None


def test_a_widget_is_found_with_the_box_it_occupies():
    widgets = captcha.find_widgets(FakeCDP())
    assert len(widgets) == 1
    assert widgets[0]["kind"] == "turnstile"
    assert widgets[0]["rect"] == {"x": 100.0, "y": 200.0, "width": 300.0, "height": 65.0}


def test_the_click_is_aimed_at_the_checkbox_inside_the_frame():
    widget = captcha.find_widgets(FakeCDP())[0]
    point = captcha._checkbox_point(FakeCDP(), widget)
    # Frame origin (100,200) plus the checkbox centre (30,32).
    assert point == {"x": 130.0, "y": 232.0}


def test_without_a_reachable_checkbox_the_widget_edge_is_used():
    cdp = FakeCDP(checkbox=None)
    widget = captcha.find_widgets(cdp)[0]
    point = captcha._checkbox_point(cdp, widget)
    assert point["x"] == pytest.approx(134.0)
    assert point["y"] == pytest.approx(232.5)


def test_a_human_check_clears_on_the_click_and_the_mouse_is_lifted():
    cdp = FakeCDP(token_after=1)
    widget = captcha.find_widgets(cdp)[0]
    result = captcha.solve_local(cdp, widget, timeout=3)
    assert result["ok"] is True
    assert cdp.presses == 1
    assert cdp.released_after == 1


def test_a_check_that_never_takes_is_reported_and_not_claimed():
    cdp = FakeCDP(token_after=99)
    widget = captcha.find_widgets(cdp)[0]
    result = captcha.solve_local(cdp, widget, timeout=0.5)
    assert result["ok"] is False
    assert "no token" in result["reason"]


def test_a_slider_is_held_before_it_is_released():
    holds = []
    # DataDome answers by taking its frame down, not by writing another name.
    cdp = FakeCDP(frame_url="https://geo.captcha-delivery.com/captcha/?x=1",
                  token_after=99, drops_frame_after=1)
    widget = captcha.find_widgets(cdp)[0]
    real_sleep = captcha.time.sleep
    captcha.time.sleep = lambda seconds: holds.append(seconds)
    try:
        result = captcha.solve_local(cdp, widget, timeout=2)
    finally:
        captcha.time.sleep = real_sleep
    assert result["ok"] is True
    assert any(seconds >= 4 for seconds in holds), "the button has to dwell"


def test_two_captcha_is_submitted_and_polled(monkeypatch):
    monkeypatch.setattr(captcha.time, "sleep", lambda seconds: None)
    answers = iter([{"status": 1, "request": "42"},
                    {"status": 0, "request": "CAPCHA_NOT_READY"},
                    {"status": 1, "request": "TOKEN-VALUE"}])
    monkeypatch.setattr(captcha, "_http_json", lambda url, payload=None, timeout=30: next(answers))
    token = captcha._service_task("turnstile", "SITEKEY", "https://shop.test/", "2captcha",
                                  "KEY", timeout=30)
    assert token == "TOKEN-VALUE"


def test_a_refusal_from_the_service_is_not_swallowed(monkeypatch):
    monkeypatch.setattr(captcha.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(captcha, "_http_json",
                        lambda url, payload=None, timeout=30: {"status": 0, "request": "ERROR_KEY"})
    with pytest.raises(captcha.CaptchaError):
        captcha._service_task("recaptcha", "SITEKEY", "https://shop.test/", "2captcha",
                              "KEY", timeout=30)


def test_the_key_prefers_an_explicit_argument_over_the_environment(monkeypatch):
    monkeypatch.setenv("FPS_CAPTCHA_KEY", "from-env")
    assert captcha.provider_key("explicit") == "explicit"
    assert captcha.provider_key() == "from-env"
    monkeypatch.delenv("FPS_CAPTCHA_KEY")
    assert captcha.provider_key() is None


def test_a_vendor_specific_key_is_found_for_that_vendor(monkeypatch):
    monkeypatch.setenv("CAPSOLVER_KEY", "capsolver-only")
    assert captcha.provider_key(None, "capsolver") == "capsolver-only"
    assert captcha.provider_key(None, "2captcha") is None


def test_a_page_with_no_widget_says_so():
    cdp = FakeCDP(frame_url="https://shop.test/")
    result = captcha.solve(cdp)
    assert result["ok"] is False
    assert result["widgets"] == 0
    assert "no captcha widget" in result["reason"]


class GridCDP(FakeCDP):
    """A page whose challenge frame is an image grid, no language involved."""

    def call(self, method, params=None):
        params = params or {}
        if method == "Runtime.evaluate" and params.get("contextId") == 3:
            return {"result": {"value": {"text": "", "cells": 9}}}
        return super().call(method, params)


def test_an_image_grid_is_recognised_without_english():
    cdp = GridCDP()
    assert captcha._image_grid(cdp) is True


def test_the_challenge_frame_is_not_clicked_after_the_anchor():
    widgets = [
        {"kind": "recaptcha", "url": "https://www.google.com/recaptcha/api2/bframe?bft=1",
         "rect": {"x": 0.0, "y": 0.0, "width": 400.0, "height": 580.0}},
        {"kind": "recaptcha", "url": "https://www.google.com/recaptcha/api2/anchor?k=1",
         "rect": {"x": 0.0, "y": 0.0, "width": 304.0, "height": 78.0}},
    ]
    kept = captcha._clickable(widgets)
    assert [w["url"] for w in kept] == ["https://www.google.com/recaptcha/api2/anchor?k=1"]


def test_the_grid_is_reported_as_needing_eyes(monkeypatch):
    cdp = GridCDP(frame_url="https://www.google.com/recaptcha/api2/anchor?k=1",
                  token_after=99)
    monkeypatch.setattr(captcha, "find_widgets", lambda c: [
        {"kind": "recaptcha", "frame_id": "f1", "url": "https://www.google.com/recaptcha/api2/anchor?k=1",
         "rect": {"x": 0.0, "y": 0.0, "width": 304.0, "height": 78.0}, "sitekey": None}])
    monkeypatch.setattr(captcha, "_image_grid", lambda c: True)
    result = captcha.solve(cdp, timeout=0.4, allow_service=False)
    assert result["ok"] is False
    assert "images" in result["needs"]
