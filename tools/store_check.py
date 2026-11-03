"""Check the extension and its release ZIP for Chromium store requirements.

The same package is submitted to the Chrome Web Store, Microsoft Edge Add-ons,
and the Chrome-compatible Brave browser.  This is a packaging/static check, not
a substitute for the stores' review or for the live browser verification.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Iterable, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import portable_scan  # noqa: E402
from tools import secret_scan  # noqa: E402

ICON_SIZES = ("16", "32", "48", "128")
REQUIRED_TOP = ("manifest.json", "src/background.js", "src/popup.html",
                "src/options.html", "src/patch.js", "src/persona.js")


def _finding(message: str) -> Tuple[str, str]:
    return ("store", message)


def _manifest_findings(manifest: dict) -> List[Tuple[str, str]]:
    findings: List[Tuple[str, str]] = []
    if manifest.get("manifest_version") != 3:
        findings.append(_finding("manifest_version must be 3"))
    for key in ("name", "version", "description"):
        if not isinstance(manifest.get(key), str) or not manifest[key].strip():
            findings.append(_finding("missing manifest field %s" % key))
    version = str(manifest.get("version") or "")
    if not re.match(r"^[0-9]+(?:\.[0-9]+){1,3}$", version):
        findings.append(_finding("version must be numeric and store-compatible"))
    icons = manifest.get("icons") or {}
    for size in ICON_SIZES:
        if not icons.get(size):
            findings.append(_finding("missing %spx icon" % size))
    action = manifest.get("action") or {}
    if not action.get("default_popup"):
        findings.append(_finding("action.default_popup is required"))
    if not action.get("default_icon"):
        findings.append(_finding("action.default_icon is required"))
    background = manifest.get("background") or {}
    if background.get("service_worker") != "src/background.js":
        findings.append(_finding("expected the MV3 background service worker"))
    if not manifest.get("content_scripts"):
        findings.append(_finding("content_scripts are required for document_start"))
    if not manifest.get("host_permissions"):
        findings.append(_finding("host_permissions are required"))
    if manifest.get("update_url") or manifest.get("key"):
        findings.append(_finding("store packages must not declare update_url or key"))
    csp = json.dumps(manifest.get("content_security_policy") or {})
    if re.search(r"unsafe-eval|https?://", csp):
        findings.append(_finding("CSP must not enable remote code or unsafe-eval"))
    return findings


def _content_findings(names: Iterable[str], read_text) -> List[Tuple[str, str]]:
    findings: List[Tuple[str, str]] = []
    for name in sorted(names):
        if not name.endswith((".js", ".html")):
            continue
        text = read_text(name)
        if text is None:
            continue
        if re.search(r"(?<![\w.])eval\s*\(|\bnew\s+Function\b", text):
            findings.append(_finding("%s contains dynamic code evaluation" % name))
        if "data/vpn.json" in name:
            findings.append(_finding("local VPN inventory must not be packaged"))
    return findings


def _check_tree(path: Path) -> List[Tuple[str, str]]:
    if not path.is_dir():
        return [_finding("extension path is not a directory: %s" % path)]
    manifest_path = path / "manifest.json"
    if not manifest_path.is_file():
        return [_finding("missing manifest.json")]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [_finding("manifest.json is not valid JSON: %s" % exc)]
    findings = _manifest_findings(manifest)
    for relative in REQUIRED_TOP:
        if not (path / relative).is_file():
            findings.append(_finding("missing %s" % relative))
    referenced = [manifest.get("background", {}).get("service_worker"),
                  manifest.get("action", {}).get("default_popup"),
                  manifest.get("options_ui", {}).get("page")]
    for entry in manifest.get("content_scripts") or []:
        referenced.extend(entry.get("js") or [])
    for relative in referenced:
        if relative and not (path / relative).is_file():
            findings.append(_finding("manifest references missing file %s" % relative))
    for item in sorted(path.rglob("*")):
        if item.is_file() and (item.name == "vpn.json" or "__pycache__" in item.parts):
            findings.append(_finding("non-store file packaged: %s" % item.relative_to(path)))
    findings.extend(_content_findings(
        (str(item.relative_to(path)) for item in path.rglob("*") if item.is_file()),
        lambda name: (path / name).read_text(encoding="utf-8", errors="replace"),
    ))
    findings.extend(portable_scan.scan_path(path))
    findings.extend(secret_scan.scan_path(path))
    return findings


def _check_zip(path: Path) -> List[Tuple[str, str]]:
    if not path.is_file():
        return [_finding("missing release ZIP: %s" % path)]
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            if "manifest.json" not in names:
                return [_finding("release ZIP has no manifest.json")]
            try:
                manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            except (KeyError, ValueError) as exc:
                return [_finding("release ZIP manifest is invalid: %s" % exc)]
            findings = _manifest_findings(manifest)
            for relative in REQUIRED_TOP:
                if relative not in names:
                    findings.append(_finding("release ZIP is missing %s" % relative))
            if any(name.endswith((".map", ".pyc")) or "__pycache__" in name for name in names):
                findings.append(_finding("release ZIP contains build-only files"))
            if any(name.startswith("tests/") or name == "data/vpn.json" for name in names):
                findings.append(_finding("release ZIP contains non-runtime files"))
            findings.extend(_content_findings(
                names,
                lambda name: archive.read(name).decode("utf-8") if name.endswith((".js", ".html")) else None,
            ))
    except (OSError, zipfile.BadZipFile) as exc:
        return [_finding("release ZIP is unreadable: %s" % exc)]
    findings.extend(portable_scan.scan_path(path))
    findings.extend(secret_scan.scan_path(path))
    return findings


def check_path(path: Path) -> List[Tuple[str, str]]:
    """Validate an unpacked extension directory or its release ZIP."""
    return _check_tree(path) if path.is_dir() else _check_zip(path)


def main(argv: List[str] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="+", help="extension directory or release ZIP")
    args = parser.parse_args(argv)
    findings: List[Tuple[str, str]] = []
    for value in args.path:
        path = Path(value)
        if not path.exists():
            print("missing: %s" % path, file=sys.stderr)
            return 2
        findings.extend(check_path(path))
    if findings:
        print("STORE CHECK FAILED: %d finding(s)" % len(findings), file=sys.stderr)
        for name, message in findings:
            print("  %s: %s" % (name, message), file=sys.stderr)
        return 1
    print("store check clean: %s" % " ".join(args.path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
