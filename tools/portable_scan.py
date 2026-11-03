"""Reject machine-specific paths from release artifacts.

Release metadata and package files must be usable on another machine.  This
scanner rejects expanded user/home paths such as ``/Users/alice/...``,
``/home/alice/...``, ``/private/...``, ``/tmp/...``, and Windows user paths.
It deliberately allows portable home notation such as ``~/.fp-spoof`` and
placeholder paths such as ``/path/to/chrome``.

It scans a directory, ZIP, or tar archive, so the same check covers the wheel,
sdist, extension ZIP, and ``release.json``.
"""

from __future__ import annotations

import argparse
import getpass
import re
import socket
import sys
import tarfile
import zipfile
from pathlib import Path
from typing import List, Pattern, Tuple

LOCAL_PATH = re.compile(
    r"""(?<![\w.-])(?:/(?:Users|home|private|var/folders|tmp)/[^\s"'`<>]*"""
    r"""|[A-Za-z]:\\Users\\[^\s"'`<>]*)""",
    re.IGNORECASE,
)


def _machine_tokens() -> List[str]:
    """Values that identify this machine or its user, not the product."""
    values = {getpass.getuser(), Path.home().name}
    hostname = socket.gethostname().strip()
    if hostname:
        values.add(hostname)
        values.add(hostname.split(".")[0])
    return sorted(value for value in values if len(value) >= 3)


def _identity_patterns() -> List[Tuple[str, Pattern[str]]]:
    return [
        (token, re.compile(r"(?<![\w.-])" + re.escape(token) + r"(?![\w.-])", re.IGNORECASE))
        for token in _machine_tokens()
    ]


def _scan_text(name: str, text: str) -> List[Tuple[str, str]]:
    findings: List[Tuple[str, str]] = []
    for match in LOCAL_PATH.finditer(text):
        findings.append((name, "local absolute path %r" % match.group(0)))
    for token, pattern in _identity_patterns():
        match = pattern.search(text)
        if match:
            findings.append((name, "machine/user identifier %r" % token))
    return findings


def _scan_archive(path: Path) -> List[Tuple[str, str]]:
    findings: List[Tuple[str, str]] = []
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            for name in archive.namelist():
                if name.endswith("/"):
                    continue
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
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    return _scan_text(str(path), text)


def scan_path(path: Path) -> List[Tuple[str, str]]:
    """Return every portable-path/identity finding below *path*."""
    if path.is_dir():
        findings: List[Tuple[str, str]] = []
        for item in sorted(path.rglob("*")):
            if item.is_file():
                findings.extend(_scan_archive(item))
        return findings
    return _scan_archive(path)


def main(argv: List[str] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="+", help="artifact directory or file to scan")
    args = parser.parse_args(argv)
    findings: List[Tuple[str, str]] = []
    for value in args.path:
        path = Path(value)
        if not path.exists():
            print("missing: %s" % path, file=sys.stderr)
            return 2
        findings.extend(scan_path(path))
    if findings:
        print("PORTABLE SCAN FAILED: %d finding(s)" % len(findings), file=sys.stderr)
        for name, message in findings:
            print("  %s: %s" % (name, message), file=sys.stderr)
        return 1
    print("portable scan clean: %s" % " ".join(args.path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
