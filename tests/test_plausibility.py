"""Cross-field plausibility rules, and the generator's side of the same table."""

from __future__ import annotations

import random

import pytest

from fpr import catalog
from fpr.device_memory import legal
from fpr.fingerprint import gen
from launcher import plausibility

WINDOWS_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.6778.86 Safari/537.36"
)
MODERN_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36"
)
MAC_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.6778.86 Safari/537.36"
)
IPHONE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_6 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
)
SAFARI_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Safari/605.1.15"
)
ANDROID_UA = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/156.0.0.0 Mobile Safari/537.36"
)

RULES = {"ua/platform pair", "touch points", "plugin family", "screen frame",
         "device memory rung"}

BASE = {
    "ua": WINDOWS_UA,
    "platform": "Win32",
    "maxTouchPoints": 0,
    "pluginsLength": 5,
    "pluginNames": "PDF Viewer,Chrome PDF Viewer,Chromium PDF Viewer",
    "pdfViewerEnabled": True,
    "deviceMemory": 8,
    "screenW": 1600,
    "screenH": 900,
    "availW": 1600,
    "availH": 860,
    "innerW": 1580,
    "innerH": 820,
    "outerW": 1600,
    "outerH": 900,
}

IPHONE = {
    "ua": IPHONE_UA,
    "platform": "iPhone",
    "maxTouchPoints": 5,
    "pluginsLength": 0,
    "pluginNames": "",
    "pdfViewerEnabled": False,
    "deviceMemory": None,
    "screenW": 375,
    "screenH": 812,
    "availW": 375,
    "availH": 812,
    "innerW": 375,
    "innerH": 748,
    "outerW": 375,
    "outerH": 812,
}


def scored(**overrides):
    observed = dict(BASE)
    observed.update(overrides)
    return {row["name"]: row for row in plausibility.rows(observed)}


def test_every_rule_is_reported_once():
    rows = scored()
    assert set(rows) == RULES
    assert all(row["ok"] for row in rows.values()), rows


def test_a_coherent_iphone_passes_every_rule():
    rows = {row["name"]: row for row in plausibility.rows(IPHONE)}
    assert all(row["ok"] for row in rows.values()), rows


def test_iphone_without_touch_points_fails():
    rows = scored(**{**IPHONE, "maxTouchPoints": 0})
    assert not rows["touch points"]["ok"]
    assert rows["touch points"]["expected"] == 5


def test_android_phone_without_touch_points_fails():
    rows = scored(ua=ANDROID_UA, platform="Linux armv81", maxTouchPoints=0,
                  pluginsLength=0, pluginNames="", pdfViewerEnabled=False,
                  deviceMemory=4)
    assert not rows["touch points"]["ok"]
    assert rows["plugin family"]["ok"], "mobile browsers are not scored for plugins"


def test_mac_desktop_with_touch_points_fails():
    rows = scored(ua=MAC_UA, platform="MacIntel", maxTouchPoints=3)
    assert not rows["touch points"]["ok"]


def test_windows_touch_laptop_is_allowed():
    rows = scored(maxTouchPoints=10)
    assert rows["touch points"]["ok"]


def test_desktop_chromium_without_a_plugin_family_fails():
    rows = scored(pluginsLength=0, pluginNames="", pdfViewerEnabled=False)
    assert not rows["plugin family"]["ok"]


def test_plugin_family_needs_the_pdf_viewer():
    rows = scored(pluginsLength=1, pluginNames="Shockwave Flash")
    assert not rows["plugin family"]["ok"]


def test_safari_plugin_family_is_not_scored():
    rows = scored(ua=SAFARI_UA, platform="MacIntel", pluginsLength=0,
                  pluginNames="", pdfViewerEnabled=False, deviceMemory=None)
    assert rows["plugin family"]["ok"]


def test_avail_height_cannot_exceed_the_screen():
    rows = scored(screenH=812, availH=900)
    assert not rows["screen frame"]["ok"]


def test_viewport_cannot_exceed_its_window():
    rows = scored(innerW=1700, outerW=1600)
    assert not rows["screen frame"]["ok"]


def test_mobile_layout_viewport_is_not_scored_against_the_window():
    # A phone without a viewport meta tag lays out at ~980 CSS px while the
    # window and screen stay at the device size; that is what real phones report.
    rows = scored(**{**IPHONE, "innerW": 981, "innerH": 2123})
    assert rows["screen frame"]["ok"]
    assert rows["screen frame"]["expected"] == "avail <= screen"


def test_mobile_still_checks_the_screen_frame():
    rows = scored(**{**IPHONE, "availH": 900})
    assert not rows["screen frame"]["ok"]


def test_device_memory_outside_the_rung_table_fails():
    rows = scored(deviceMemory=64)
    assert not rows["device memory rung"]["ok"]


def test_chrome_before_147_cannot_report_16_gib():
    rows = scored(deviceMemory=16)
    assert not rows["device memory rung"]["ok"]
    assert "16" not in rows["device memory rung"]["expected"]


def test_modern_chrome_accepts_16_gib():
    rows = scored(ua=MODERN_UA, deviceMemory=16)
    assert rows["device memory rung"]["ok"]


def test_chromium_without_device_memory_fails():
    rows = scored(deviceMemory=None)
    assert not rows["device memory rung"]["ok"]


def test_safari_without_device_memory_passes():
    rows = scored(ua=SAFARI_UA, platform="MacIntel", deviceMemory=None)
    assert rows["device memory rung"]["ok"]


def test_ua_and_platform_have_to_agree():
    rows = scored(platform="MacIntel")
    assert not rows["ua/platform pair"]["ok"]


@pytest.mark.parametrize("browser", sorted(catalog.browsers()))
def test_generated_personas_only_carry_legal_memory(browser):
    rng = random.Random(7)
    for platform in catalog.platforms_for(browser):
        for _ in range(5):
            persona = gen(rng, browser, platform)
            assert legal(persona["deviceMemory"], browser, persona["version"], platform), (
                persona["name"], persona["deviceMemory"])
