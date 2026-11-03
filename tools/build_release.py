"""Build a clean, deterministic extension release and its integrity report."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Iterable, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
EXTENSION = ROOT / "extension"
DIST = ROOT / "dist"
IGNORE_NAMES = {".DS_Store", "Thumbs.db"}

RUNTIME_GLOBS = (
    "manifest.json",
    "personas.json",
    "geo.json",
    "icons/*.png",
    "src/*.js",
    "src/*.css",
    "src/*.html",
)


def version() -> str:
    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.MULTILINE)
    if not match:
        raise RuntimeError("pyproject.toml has no project version")
    py_version = match.group(1)
    if manifest.get("version") != py_version:
        raise RuntimeError("manifest version %r != pyproject version %r"
                           % (manifest.get("version"), py_version))
    if not re.match(r"^[0-9]+\.[0-9]+\.[0-9]+$", py_version):
        raise RuntimeError("version must be major.minor.patch")
    readme = ROOT / "README.md"
    if not readme.exists() or py_version not in readme.read_text(encoding="utf-8"):
        raise RuntimeError("README.md has no release marker for %s" % py_version)
    return py_version


def bump_version(part: str = "patch") -> str:
    current = version()
    major, minor, patch = (int(item) for item in current.split("."))
    if part == "major":
        major, minor, patch = major + 1, 0, 0
    elif part == "minor":
        minor, patch = minor + 1, 0
    elif part == "patch":
        patch += 1
    else:
        raise ValueError("part must be major, minor, or patch")
    new = "%d.%d.%d" % (major, minor, patch)
    manifest_path = EXTENSION / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["version"] = new
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    pyproject = re.sub(r'^version\s*=\s*"[^"]+"', 'version = "%s"' % new,
                       pyproject, count=1, flags=re.MULTILINE)
    (ROOT / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    return new


def runtime_files() -> List[Path]:
    files: List[Path] = []
    for pattern in RUNTIME_GLOBS:
        files.extend(EXTENSION.glob(pattern))
    selected = []
    for path in sorted(set(files)):
        if not path.is_file() or path.name in IGNORE_NAMES:
            continue
        if "__pycache__" in path.parts or path.suffix == ".map":
            continue
        selected.append(path)
    required = {"manifest.json", "personas.json", "src/persona.js", "src/patch.js"}
    names = {str(path.relative_to(EXTENSION)) for path in selected}
    missing = sorted(required - names)
    if missing:
        raise RuntimeError("extension is missing runtime files: %s" % ", ".join(missing))
    return selected


def _zip_info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    return info


def build(out_dir: Path = DIST) -> dict:
    release_version = version()
    changelog = ROOT / "CHANGELOG.md"
    if not changelog.exists() or release_version not in changelog.read_text(encoding="utf-8"):
        raise RuntimeError("CHANGELOG.md has no entry for %s" % release_version)

    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / ("fp-spoof-extension-%s.zip" % release_version)
    files = runtime_files()
    with tempfile.NamedTemporaryFile(prefix="fp-spoof-release-", suffix=".zip",
                                     dir=str(out_dir), delete=False) as handle:
        temp_name = Path(handle.name)
    try:
        with zipfile.ZipFile(temp_name, "w") as archive:
            for path in files:
                archive.writestr(_zip_info(str(path.relative_to(EXTENSION))), path.read_bytes())
        temp_name.replace(zip_path)
    except Exception:
        temp_name.unlink(missing_ok=True)
        raise

    from tools.secret_scan import scan_path
    findings = scan_path(zip_path)
    if findings:
        zip_path.unlink(missing_ok=True)
        raise RuntimeError("secret scan failed: %s" % "; ".join(
            "%s: %s" % item for item in findings))

    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    checksum = out_dir / (zip_path.name + ".sha256")
    checksum.write_text("%s  %s\n" % (digest, zip_path.name), encoding="utf-8")
    report = {
        "version": release_version,
        "zip": str(zip_path),
        "sha256": digest,
        "bytes": zip_path.stat().st_size,
        "files": len(files),
        "checksum": str(checksum),
    }
    (out_dir / "release.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main(argv: Iterable[str] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(DIST), help="output directory")
    parser.add_argument("--bump", choices=("major", "minor", "patch"),
                        help="bump both manifest and pyproject versions first")
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    try:
        if args.bump:
            print("bumped to %s" % bump_version(args.bump))
        report = build(Path(args.out))
    except Exception as exc:
        print("release failed: %s" % exc, file=sys.stderr)
        return 1
    print("release %s" % report["version"])
    print("zip      %s" % report["zip"])
    print("size     %d bytes" % report["bytes"])
    print("files    %d" % report["files"])
    print("sha256   %s" % report["sha256"])
    print("checksum %s" % report["checksum"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
