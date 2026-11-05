"""Publish the last scored audit to the extension's data mirror.

The advanced page cannot run the audit — it needs the launcher and a browser —
and it should not pretend to. This copies the saved result into the one place a
page can read, exactly as ``fps vpn --sync`` publishes its inventory.

Run: python tools/sync_audit.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_SOURCE = ROOT / "artifacts" / "stealth" / "latest.json"


def payload_for(report: dict) -> dict:
    """Trim a saved run to what the page shows: score, groups and failures."""
    failures = []
    for row in report.get("checks") or []:
        if row.get("ok"):
            continue
        entry = {"id": row.get("id"), "expected": row.get("expected"),
                 "actual": row.get("actual")}
        if row.get("note"):
            entry["note"] = row["note"]
        failures.append(entry)
    return {
        "when": report.get("when"),
        "persona": report.get("persona"),
        "score": report.get("score"),
        "total": report.get("total"),
        "failed": report.get("failed"),
        "groups": report.get("groups") or {},
        "failures": failures,
    }


def sync(source: Path = DEFAULT_SOURCE, target: Path = None) -> Path:
    report = json.loads(Path(source).read_text(encoding="utf-8"))
    destination = Path(target) if target else extension_audit_path()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(payload_for(report), indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    return destination


def extension_audit_path() -> Path:
    from fpr.assets import extension_dir

    return extension_dir() / "data" / "audit.json"


def main() -> int:
    if not DEFAULT_SOURCE.exists():
        print("no saved audit at %s — run: python tools/stealth_probe.py "
              "--save artifacts/stealth" % DEFAULT_SOURCE)
        return 1
    print("wrote %s" % sync())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
