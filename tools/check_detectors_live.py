"""Read creepjs and sannysoft for one stored persona, in a single held session.

`fps browse` applies the persona per command, and CDP emulation dies with the
socket that sent it, so a page that computes asynchronously is measured while
nothing is applied.  This keeps one session open for the whole reading.

    .venv/bin/python tools/check_detectors_live.py safari-mac-0000
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from launcher import launch as L  # noqa: E402
from models import store  # noqa: E402

SECTIONS = ("WebRTC", "Timezone", "Headless", "ServiceWorkerGlobalScope", "WebGL")


def block(text: str, name: str, length: int = 520) -> str:
    index = text.find(name)
    if index < 0:
        return "(no %s block)" % name
    return text[index:index + length]


def main(name: str = "safari-mac-0000") -> int:
    row = store.get(name)
    if row is None:
        print("no persona named %r" % name, file=sys.stderr)
        return 2
    persona = dict(row.get("persona") or {})
    persona.setdefault("name", row.get("name"))

    session = L.launch(persona, url="https://bot.sannysoft.com", headless=False)
    try:
        time.sleep(10)
        sanny = session.evaluate(
            'JSON.stringify(Array.from(document.querySelectorAll("table tr")).map(function (row) {'
            ' return Array.from(row.querySelectorAll("td,th")).map(function (cell) {'
            ' return cell.innerText.replace(/\\s+/g, " ").trim(); }).filter(Boolean).join(" | ");'
            ' }).filter(Boolean))'
        )
        session.goto("https://abrahamjuliot.github.io/creepjs/")
        time.sleep(45)
        creep = session.evaluate("document.body.innerText")
        main_frame = session.evaluate(
            'JSON.stringify({ua: navigator.userAgent, uad: typeof navigator.userAgentData,'
            ' tz: Intl.DateTimeFormat().resolvedOptions().timeZone})'
        )
    finally:
        session.close()

    rows = json.loads(sanny or "[]")
    print("persona:", name)
    print("sannysoft rows:", len(rows))
    for row_text in rows:
        if any(marker in row_text for marker in ("Test Name", "WebDriver", "Plugin", "PHANTOM_UA")):
            print("  " + row_text)
    print("main frame:", main_frame)
    for section in SECTIONS:
        print("\n=== %s ===" % section)
        print(block(creep or "", section))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
