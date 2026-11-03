"""Scan a directory or release zip for credential material.

The scanner intentionally checks structured JSON keys and explicit
``user:password@`` URLs.  It ignores the two documentation placeholders shipped
by the editor, which are not credentials.
"""

from __future__ import annotations

import json
import re
import sys
import tarfile
import zipfile
from pathlib import Path
from typing import Iterable, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
SENSITIVE_KEY = re.compile(r'(?i)"(?:username|password|passwd|credential|credentials)"\s*:\s*"([^"]*)"')
URL_CREDENTIALS = re.compile(
    r"(?i)\b(?:https?|socks|socks4|socks5|socks5h)://[^\s/:@" + "'" + r"]+"
    r"(?::[^\s/@" + "'" + r"]*)?@"
)
PLACEHOLDERS = {
    "socks5://user:pass@host:1080",
    "http://user:pass@proxy.example:8080",
}


def _scan_text(name: str, text: str) -> List[Tuple[str, str]]:
    findings: List[Tuple[str, str]] = []
    if name.endswith(".json"):
        try:
            payload = json.loads(text)
        except ValueError:
            payload = None
        if isinstance(payload, (dict, list)):
            stack = [("", payload)]
            while stack:
                path, value = stack.pop()
                if isinstance(value, dict):
                    for key, child in value.items():
                        where = "%s.%s" % (path, key) if path else str(key)
                        if (str(key).lower() in ("username", "password", "passwd",
                                                 "credential", "credentials")
                                and child not in (None, "")):
                            findings.append((name, "%s is a non-empty credential field" % where))
                        stack.append((where, child))
                elif isinstance(value, list):
                    for index, child in enumerate(value):
                        stack.append(("%s[%d]" % (path, index), child))
    for match in SENSITIVE_KEY.finditer(text):
        value = match.group(1)
        if value and not value.startswith("$") and "user:pass" not in value:
            findings.append((name, "credential-shaped JSON field"))
    for match in URL_CREDENTIALS.finditer(text):
        value = match.group(0)
        if value in PLACEHOLDERS or "user:pass@" in value:
            continue
        findings.append((name, "credential-bearing proxy URL"))
    return findings


def scan_path(path: Path) -> List[Tuple[str, str]]:
    findings: List[Tuple[str, str]] = []
    if path.is_dir():
        files = sorted(item for item in path.rglob("*") if item.is_file())
        for item in files:
            try:
                text = item.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            findings.extend(_scan_text(str(item.relative_to(path)), text))
        return findings
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            for name in archive.namelist():
                try:
                    text = archive.read(name).decode("utf-8")
                except (KeyError, UnicodeDecodeError):
                    continue
                findings.extend(_scan_text(name, text))
        return findings
    if tarfile.is_tarfile(path):
        with tarfile.open(path, "r:*") as archive:
            for member in archive.getmembers():
                if not member.isfile():
                    continue
                handle = archive.extractfile(member)
                if handle is None:
                    continue
                try:
                    text = handle.read().decode("utf-8")
                except UnicodeDecodeError:
                    continue
                findings.extend(_scan_text(member.name, text))
        return findings
    return _scan_text(str(path), path.read_text(encoding="utf-8"))


def main(argv: Iterable[str] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: python tools/secret_scan.py PATH", file=sys.stderr)
        return 2
    path = Path(args[0])
    if not path.exists():
        print("missing: %s" % path, file=sys.stderr)
        return 2
    findings = scan_path(path)
    if findings:
        print("SECRET SCAN FAILED: %d finding(s)" % len(findings), file=sys.stderr)
        for name, message in findings:
            print("  %s: %s" % (name, message), file=sys.stderr)
        return 1
    print("secret scan clean: %s" % path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
