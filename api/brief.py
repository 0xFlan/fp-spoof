"""The state an AI — or a person — needs before proposing work.

This is a command, not a server: ``fps brief`` reads this project's own files and
prints what the audit currently says. A skill tells an agent how to work here;
nothing has to stay running, and there is no protocol to keep compatible.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
LATEST = ROOT / "artifacts" / "stealth" / "latest.json"

MISSION = "A browser that reports a stored persona, and proves it did."

INVARIANTS = [
    "Every claim about what the browser reports is backed by a check that fails "
    "when the spoof leaks.",
    "No hardcoded native values: the audit compares stock and patched in the same "
    "binary.",
    "A failure the stock browser also has is reported, not blamed on the patch.",
    "A detector behaviour is encoded only after a published source shows it.",
    "A persona is one device: headers, JavaScript, pixels, audio, timezone and "
    "egress agree with each other.",
]

DONE = [
    "python -m pytest -q is green",
    "python tools/stealth_probe.py --diff scores 100.0 with no regression",
    "fps verify is green in launcher mode and with the extension mounted",
    "fps validate --json reports every stored persona ok",
    "python tools/capability_audit.py reports missing control ids: 0",
]

COMMANDS = [
    "fps brief --json",
    "fps validate NAME --json",
    "fps verify --browser chrome --platform windows --json",
    "fps verify --extension --name NAME --json",
    "python tools/stealth_probe.py --save artifacts/stealth --diff",
    "fps gen --browser chrome --platform windows --seed 7",
    "fps agent --persona NAME --render --json URL",
]


def latest_audit() -> Optional[Dict[str, Any]]:
    """The last saved scored audit, trimmed to what a reader needs."""
    if not LATEST.exists():
        return None
    try:
        data = json.loads(LATEST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    total = int(data.get("total") or 0)
    failed = int(data.get("failed") or 0)
    failures = []
    for row in data.get("checks") or []:
        if row.get("ok"):
            continue
        failures.append({"id": row.get("id"), "actual": row.get("actual"),
                         "note": row.get("note", "")})
    return {
        "when": data.get("when"),
        "persona": data.get("persona") or "the default persona",
        "score": data.get("score"),
        "total": total,
        "failed": failed,
        "groups": data.get("groups") or {},
        "failures": failures,
    }


def brief_payload() -> Dict[str, Any]:
    return {
        "mission": MISSION,
        "invariants": INVARIANTS,
        "done": DONE,
        "audit": latest_audit(),
        "commands": COMMANDS,
        "plan": "docs/MISSION.md",
        "skill": "skill/facet/SKILL.md",
    }


def brief_text() -> str:
    lines: List[str] = ["Facet (fp-spoof) - " + MISSION, "", "Invariants:"]
    lines += ["- " + line for line in INVARIANTS]
    lines += ["", "Done means:"]
    lines += ["- " + line for line in DONE]
    lines += ["", "Latest saved audit:"]
    audit = latest_audit()
    if audit is None:
        lines.append("- none saved yet; run: python tools/stealth_probe.py "
                     "--save artifacts/stealth")
    else:
        lines.append("- score %s%% (%d/%d checks) for %s at %s" % (
            audit["score"], audit["total"] - audit["failed"], audit["total"],
            audit["persona"], audit["when"]))
        if not audit["failures"]:
            lines.append("  no failed checks")
        for failure in audit["failures"]:
            lines.append("  FAIL %s (actual %s)" % (failure["id"], failure["actual"]))
    lines += ["", "Commands:"]
    lines += ["- " + command for command in COMMANDS]
    lines += ["", "Plan and bar: docs/MISSION.md. Skill: skill/facet/SKILL.md."]
    return "\n".join(lines)


def main() -> int:
    print(brief_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
