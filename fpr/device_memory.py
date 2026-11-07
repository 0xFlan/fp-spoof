"""Which ``deviceMemory`` readings a Chromium build can actually produce.

The Device Memory API does not report RAM. It rounds the machine's memory to a
power-of-two rung before exposing it, then clamps the result inside
implementation bounds, so the property is a small enum rather than a hardware
readout (W3C Device Memory; MDN: "coarsened to a power of two value, clamped to
implement-defined limits").

The bounds moved. Before Chrome 147 Chromium reported one of ``0.25, 0.5, 1, 2,
4, 8``; from 147 on, desktop reports ``2, 4, 8, 16, 32`` and Android reports
``1, 2, 4, 8`` (Chromium "Intent to Ship: Update Device Memory API limits",
January 2026; MDN's compatibility table records the same split per version).

A persona carrying any other number is not describing a device an engine could
have produced, and a null on a browser that always reports the field is missing
a value every other request has. Both are the kind of cross-field tell
FP-Inconsistent (ACM IMC 2025) scores: the fingerprint has been written by
something other than the engine.

One table lives here so the generator, the reconciler and ``fps verify`` cannot
drift apart.
"""

from __future__ import annotations

from typing import Any, Optional, Sequence, Tuple

LEGACY: Tuple[float, ...] = (0.25, 0.5, 1, 2, 4, 8)
MODERN_DESKTOP: Tuple[float, ...] = (2, 4, 8, 16, 32)
MODERN_MOBILE: Tuple[float, ...] = (1, 2, 4, 8)

# The release that widened the bounds. Anything older reports at most 8 GiB no
# matter how much RAM the machine has.
CHROMIUM_CHANGE = 147
CHROMIUM = ("chrome", "edge")
MOBILE_PLATFORMS = ("android", "ios")


def major(version: Any) -> Optional[int]:
    """Major version of a ``"131.0.6778.86"``-style string, or ``None``."""
    try:
        return int(str(version).split(".")[0])
    except (TypeError, ValueError):
        return None


def rungs(browser: Any, version: Any, platform: Any) -> Sequence[float]:
    """Readings this browser/version/platform can report.

    An empty sequence means the browser does not expose ``deviceMemory`` at all
    (Firefox and Safari), where ``null`` is the only correct reading.
    """
    if str(browser or "").lower() not in CHROMIUM:
        return ()
    current = major(version)
    mobile = str(platform or "").lower() in MOBILE_PLATFORMS
    if current is not None and current >= CHROMIUM_CHANGE:
        return MODERN_MOBILE if mobile else MODERN_DESKTOP
    return LEGACY


def legal(value: Any, browser: Any, version: Any, platform: Any) -> bool:
    """Is ``value`` a reading this engine could have produced?"""
    allowed = rungs(browser, version, platform)
    if not allowed:
        return value is None
    if value is None:
        return False
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    return number in allowed
