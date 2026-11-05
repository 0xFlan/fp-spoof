"""Single release/CI entrypoint.

Run from the repository root:

    python tools/ci.py

It runs the Python suite, syntax-checks every shipped JavaScript file, audits
the UI capability map, builds the release zip, and scans that artifact for
credentials. Any failure exits non-zero.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

from launcher.launch import chrome_path  # noqa: E402
EXTENSION = ROOT / "extension"


def version() -> str:
    """Project version, so artifact names never go stale after a bump."""
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise SystemExit("pyproject.toml has no project version")
    return match.group(1)


def run(label: str, command: list[str]) -> None:
    print("== %s ==" % label, flush=True)
    result = subprocess.run(command, cwd=str(ROOT))
    if result.returncode != 0:
        raise SystemExit("%s failed with exit %d" % (label, result.returncode))


def main() -> int:
    run("python tests", [sys.executable, "-m", "pytest", "-q", "-rs"])
    for path in sorted((EXTENSION / "src").glob("*.js")):
        run("node --check %s" % path.name, ["node", "--check", str(path)])
    run("capability audit", [sys.executable, "tools/capability_audit.py"])
    # The fingerprint-surface probe needs a real browser. On a machine without
    # one the step is skipped out loud rather than reported as passing.
    if chrome_path() is None:
        print("== stealth probe ==\nskipped: no Chromium-family browser installed", flush=True)
    else:
        run("stealth probe", [sys.executable, "tools/stealth_probe.py",
                              "--save", "artifacts/stealth"])
    run("release build", [sys.executable, "tools/build_release.py"])
    report = (ROOT / "dist" / "release.json").read_text(encoding="utf-8")
    print(report)
    zip_name = "fp-spoof-extension-%s.zip" % json.loads(report)["version"]
    run("artifact secret scan", [sys.executable, "tools/secret_scan.py",
                                 str(ROOT / "dist" / zip_name)])
    run("store package check", [sys.executable, "tools/store_check.py",
                               str(EXTENSION), str(ROOT / "dist" / zip_name)])
    run("python distributions", [sys.executable, "-m", "build", "--no-isolation"])
    wheel = "fp_spoof-%s-py3-none-any.whl" % version()
    run("wheel secret scan", [sys.executable, "tools/secret_scan.py",
                              str(ROOT / "dist" / wheel)])
    run("portable artifact scan", [sys.executable, "tools/portable_scan.py", str(ROOT / "dist")])
    # Audit only: a green run must not rewrite a tracked file. `--write` is a
    # deliberate release step, because distribution digests are not reproducible.
    run("distribution asset audit", [sys.executable, "tools/check_dist.py"])
    print("CI passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
