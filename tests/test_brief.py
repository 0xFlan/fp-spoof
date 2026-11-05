"""`fps brief` is the state an agent reads before proposing work.

It must work with no browser, no server and no saved audit, and it must name the
gates the repository actually enforces.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_brief(*args):
    return subprocess.run(
        [sys.executable, "-m", "api.cli", "brief", *args],
        capture_output=True, text=True, timeout=60, cwd=str(ROOT),
    )


def test_brief_text_states_the_mission_and_the_done_gates():
    result = run_brief()
    assert result.returncode == 0, result.stderr
    assert "A browser that reports a stored persona" in result.stdout
    assert "Done means:" in result.stdout
    assert "tools/stealth_probe.py" in result.stdout
    assert "fps verify" in result.stdout
    assert "skill/facet/SKILL.md" in result.stdout


def test_brief_json_is_machine_readable():
    result = run_brief("--json")
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["mission"].startswith("A browser")
    assert payload["invariants"] and payload["done"] and payload["commands"]
    assert payload["plan"] == "docs/MISSION.md"
    assert payload["skill"] == "skill/facet/SKILL.md"
    audit = payload["audit"]
    if audit is not None:
        assert set(audit) >= {"score", "total", "failed", "failures", "persona"}
        assert isinstance(audit["failures"], list)


def test_the_skill_ships_with_the_rules_that_keep_it_honest():
    skill = ROOT / "skill" / "facet" / "SKILL.md"
    text = skill.read_text(encoding="utf-8")
    assert text.startswith("---")
    assert "name: facet" in text
    assert "Never report a score you did not run" in text
    assert "fps brief" in text and "stealth_probe" in text
