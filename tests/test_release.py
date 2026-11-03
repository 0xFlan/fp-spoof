"""Release packaging, checksums, and the secret scanner."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
import zipfile
from pathlib import Path

import pytest

from tools import build_release
from tools import portable_scan
from tools import secret_scan


def test_secret_scan_accepts_the_real_artifact(tmp_path):
    out = tmp_path / "dist"
    report = build_release.build(out)
    zip_path = out / report["zip"]
    assert zip_path.exists()
    assert secret_scan.scan_path(zip_path) == []
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    assert digest == report["sha256"]
    checksum = (out / report["checksum"]).read_text()
    assert digest in checksum


def test_release_zip_matches_the_runtime_tree_byte_for_byte(tmp_path):
    out = tmp_path / "dist"
    report = build_release.build(out)
    expected = {
        str(path.relative_to(build_release.EXTENSION)): path.read_bytes()
        for path in build_release.runtime_files()
    }
    with zipfile.ZipFile(out / report["zip"]) as archive:
        assert set(archive.namelist()) == set(expected)
        assert {name: archive.read(name) for name in expected} == expected
    assert json.loads((build_release.EXTENSION / "manifest.json").read_text())["version"] == report["version"]
    assert report["version"] in (build_release.ROOT / "README.md").read_text()
    assert report["version"] in (build_release.ROOT / "CHANGELOG.md").read_text()


def test_release_version_requires_a_readme_marker(tmp_path, monkeypatch):
    extension = tmp_path / "extension"
    extension.mkdir()
    (extension / "manifest.json").write_text(
        json.dumps({"version": "9.9.9"}), encoding="utf-8"
    )
    (tmp_path / "pyproject.toml").write_text('version = "9.9.9"\n', encoding="utf-8")
    (tmp_path / "README.md").write_text("no release marker\n", encoding="utf-8")
    monkeypatch.setattr(build_release, "ROOT", tmp_path)
    monkeypatch.setattr(build_release, "EXTENSION", extension)
    with pytest.raises(RuntimeError, match="README"):
        build_release.version()


def test_release_zip_contains_only_runtime_assets_and_metadata(tmp_path):
    out = tmp_path / "dist"
    report = build_release.build(out)
    names = set(zipfile.ZipFile(out / report["zip"]).namelist())
    assert "manifest.json" in names
    assert "personas.json" in names
    assert "src/patch.js" in names
    assert "src/workspace.js" in names
    assert "icons/icon32.png" in names
    # Local VPN inventory contains machine-specific interface names and must
    # never be shipped. `fps vpn --sync` writes it locally for the unpacked UI.
    assert "data/vpn.json" not in names
    assert not any(name.startswith("tests/") for name in names)
    assert not any(name.endswith(".pyc") or "__pycache__" in name for name in names)
    assert not any(name.endswith(".map") for name in names)
    assert not any(name.startswith(".") for name in names)
    meta = json.loads((out / "release.json").read_text())
    assert meta["version"] == report["version"]
    assert meta["bytes"] == (out / report["zip"]).stat().st_size


def test_release_report_paths_are_relative_and_artifact_tree_is_portable(tmp_path):
    out = tmp_path / "dist"
    report = build_release.build(out)
    assert report["zip"] == Path(report["zip"]).name
    assert report["checksum"] == Path(report["checksum"]).name
    assert not Path(report["zip"]).is_absolute()
    assert not Path(report["checksum"]).is_absolute()
    assert portable_scan.scan_path(out) == []


def test_portable_scan_rejects_local_paths_in_zip(tmp_path):
    planted = tmp_path / "leak.zip"
    with zipfile.ZipFile(planted, "w") as archive:
        archive.writestr("release.json", json.dumps({
            "zip": "/" + "Users/alice/fp-spoof/dist/fp-spoof-extension-0.4.0.zip"
        }))
    findings = portable_scan.scan_path(planted)
    assert findings
    assert any("local absolute path" in message for _, message in findings)


def test_secret_scan_fails_on_a_planted_credential(tmp_path):
    planted = tmp_path / "planted.zip"
    with zipfile.ZipFile(planted, "w") as archive:
        archive.writestr("personas.json", json.dumps({
            "personas": {"leak": {"proxy": {"username": "alice", "password": "s3cret"}}}
        }))
    findings = secret_scan.scan_path(planted)
    assert findings
    assert any("username" in message or "credential" in message for _, message in findings)


def test_portable_scan_rejects_machine_identity_in_a_directory(tmp_path):
    planted = tmp_path / "staging"
    planted.mkdir()
    (planted / "release.json").write_text(
        json.dumps({"home": "/" + "home/alice/.fp-spoof"}), encoding="utf-8"
    )
    assert portable_scan.scan_path(planted)


def test_secret_scan_checks_tar_gz_members(tmp_path):
    planted = tmp_path / "planted.tar.gz"
    payload = json.dumps({
        "personas": {"leak": {"proxy": {"username": "alice", "password": "s3cret"}}}
    }).encode()
    with tarfile.open(planted, "w:gz") as archive:
        info = tarfile.TarInfo("bundle/personas.json")
        info.size = len(payload)
        archive.addfile(info, io.BytesIO(payload))
    assert secret_scan.scan_path(planted)


def test_secret_scan_fails_on_a_planted_proxy_url(tmp_path):
    planted = tmp_path / "url.txt"
    planted.write_text("proxy=socks5://alice:s3cret@10.0.0.1:1080", encoding="utf-8")
    assert secret_scan.scan_path(planted)


def test_secret_scan_accepts_a_clean_tar_gz(tmp_path):
    clean = tmp_path / "clean.tar.gz"
    payload = b'{"personas": {"safe": {}}}\n'
    with tarfile.open(clean, "w:gz") as archive:
        info = tarfile.TarInfo("bundle/personas.json")
        info.size = len(payload)
        archive.addfile(info, io.BytesIO(payload))
    assert secret_scan.scan_path(clean) == []


def test_secret_scan_catches_mixed_case_and_username_only_forms(tmp_path):
    structured = tmp_path / "mixed.json"
    structured.write_text(json.dumps({
        "proxy": {"Username": "alice", "Password": "s3cret"}
    }), encoding="utf-8")
    assert secret_scan.scan_path(structured)
    url = tmp_path / "username-only.txt"
    url.write_text("proxy=socks5://alice@10.0.0.1:1080", encoding="utf-8")
    assert secret_scan.scan_path(url)
