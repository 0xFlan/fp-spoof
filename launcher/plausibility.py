"""Cross-field plausibility rules for an observed persona.

Every other check in ``fps verify`` compares the browser against the persona.
These rules compare the browser against itself: two fields that are individually
possible but jointly describe a device no engine produces. That is the signal
FP-Inconsistent (ACM IMC 2025) scores, and the paper names three of the pairs
this module tests:

* UA device against ``maxTouchPoints`` -- "a genuine iPhone can only have five
  simultaneous touch points", and bots that imitate phones report 0, 3, 9 or 10.
* the plugin family -- evasive bots pass BotD by presenting at least one standard
  PDF plugin, so a desktop Chromium with no plugin family, or one whose
  ``pdfViewerEnabled`` contradicts its list, is describing an engine that does
  not exist.
* ``deviceMemory`` -- the field is a quantised rung, so a value outside the
  engine's table, or a missing value where the engine always reports one, cannot
  come from that engine. The rung table is shared with the generator via
  :mod:`fpr.device_memory`.

The screen-frame rule is the fourth pair in the paper's list; it tests the
definitional relation instead of a population -- ``screen.avail*`` is the screen
minus OS chrome, and on desktop a viewport cannot exceed its window. Mobile is
only scored for the screen/avail relation: a phone's layout viewport is not
inside its window. Without a viewport meta tag a phone lays out at roughly 980
CSS px while ``screen`` and ``outer*`` stay at the device size, so
``innerWidth > outerWidth`` is what real phones report too.

Each rule returns one row shaped like a verification check, so the report prints
them in the same table and a contradiction fails the run by name.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fpr.device_memory import legal as memory_legal, rungs as memory_rungs


def _row(name: str, expected: Any, actual: Any, ok: bool) -> Dict[str, Any]:
    return {"name": name, "expected": expected, "actual": actual, "ok": bool(ok)}


def _device(ua: str) -> str:
    """Which device class the user agent string claims."""
    if "iPhone" in ua:
        return "iphone"
    if "iPad" in ua:
        return "ipad"
    if "Android" in ua:
        return "android"
    if "Macintosh" in ua or "Mac OS X" in ua:
        return "mac"
    if "Windows NT" in ua:
        return "windows"
    if "Linux" in ua:
        return "linux"
    return "unknown"


def _browser(ua: str) -> str:
    if "Edg/" in ua:
        return "edge"
    if "Firefox/" in ua:
        return "firefox"
    if "Chrome/" in ua or "Chromium/" in ua:
        return "chrome"
    if "Safari/" in ua:
        return "safari"
    return "unknown"


def _version(ua: str, browser: str) -> Optional[str]:
    token = {"edge": "Edg/", "firefox": "Firefox/", "chrome": "Chrome/"}.get(browser)
    if not token or token not in ua:
        return None
    return ua.split(token, 1)[1].split(" ", 1)[0]


def _platform_row(device: str, platform_key: str) -> Dict[str, Any]:
    """``navigator.platform`` is a fixed string per OS, not a free choice."""
    allowed = {
        "iphone": ("iPhone",),
        "ipad": ("iPad", "MacIntel"),
        "android": ("Linux armv8l", "Linux armv81", "Linux aarch64", "Linux i686"),
        "mac": ("MacIntel",),
        "windows": ("Win32", "Win64"),
        "linux": ("Linux x86_64", "Linux i686", "Linux aarch64", "Linux armv7l"),
    }.get(device)
    if not allowed:
        return _row("ua/platform pair", "a known device", platform_key or "(empty)", False)
    if device in ("android", "linux"):
        ok = platform_key.startswith("Linux")
    else:
        ok = platform_key in allowed
    return _row("ua/platform pair", " | ".join(allowed), platform_key or "(empty)", ok)


def _touch_row(device: str, touch: Any) -> Dict[str, Any]:
    """Touch points follow the device; a phone with none is not a phone."""
    if device in ("iphone", "ipad"):
        return _row("touch points", 5, touch, touch == 5)
    if device == "android":
        return _row("touch points", ">= 1", touch,
                    isinstance(touch, int) and touch >= 1)
    if device == "mac":
        return _row("touch points", 0, touch, touch == 0)
    return _row("touch points", "any", touch,
                isinstance(touch, int) and touch >= 0)


def _plugin_row(browser: str, device: str, observed: Dict[str, Any]) -> Dict[str, Any]:
    """Desktop Chromium always exposes its built-in plugin family."""
    desktop = device in ("mac", "windows", "linux")
    if browser not in ("chrome", "edge") or not desktop:
        return _row("plugin family", "not scored", "%s/%s" % (browser, device), True)
    count = observed.get("pluginsLength")
    names = str(observed.get("pluginNames") or "")
    viewer = observed.get("pdfViewerEnabled")
    ok = bool(count) and "PDF Viewer" in names and viewer is True
    return _row("plugin family", "PDF Viewer present",
                "%s plugins, viewer=%s" % (count, viewer), ok)


def _frame_row(observed: Dict[str, Any], device: str) -> Dict[str, Any]:
    """The screen frame cannot contradict itself by construction."""

    def number(key: str) -> Optional[float]:
        value = observed.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    width, height = number("screenW"), number("screenH")
    avail_w, avail_h = number("availW"), number("availH")
    inner_w, inner_h = number("innerW"), number("innerH")
    outer_w, outer_h = number("outerW"), number("outerH")

    problems: List[str] = []
    if not width or not height or width <= 0 or height <= 0:
        problems.append("screen empty")
    if avail_w is not None and width is not None and avail_w > width:
        problems.append("availW>width")
    if avail_h is not None and height is not None and avail_h > height:
        problems.append("availH>height")
    mobile = device in ("iphone", "ipad", "android")
    if not mobile:
        if outer_w and inner_w is not None and inner_w > outer_w:
            problems.append("innerW>outerW")
        if outer_h and inner_h is not None and inner_h > outer_h:
            problems.append("innerH>outerH")

    actual = ("%gx%g avail %gx%g" % (width, height, avail_w or 0, avail_h or 0)
              if not problems else ", ".join(problems))
    expected = "avail <= screen" if mobile else "avail <= screen, inner <= outer"
    return _row("screen frame", expected, actual, not problems)


def _memory_row(device: str, browser: str, version: Optional[str],
                memory: Any) -> Dict[str, Any]:
    platform = {"iphone": "ios", "ipad": "ios"}.get(device, device)
    allowed = memory_rungs(browser, version, platform)
    if not allowed:
        return _row("device memory rung", "absent", memory, memory is None)
    want = ", ".join("%g" % value for value in allowed)
    return _row("device memory rung", want, memory,
                memory_legal(memory, browser, version, platform))


def rows(observed: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Score every rule against one observation set."""
    ua = str(observed.get("ua") or "")
    device = _device(ua)
    browser = _browser(ua)
    version = _version(ua, browser)
    return [
        _platform_row(device, str(observed.get("platform") or "")),
        _touch_row(device, observed.get("maxTouchPoints")),
        _plugin_row(browser, device, observed),
        _frame_row(observed, device),
        _memory_row(device, browser, version, observed.get("deviceMemory")),
    ]
