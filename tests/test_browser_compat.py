"""Chromium-family browser discovery, including Brave and Edge."""

from __future__ import annotations

from launcher.launch import CHROME_CANDIDATES, chrome_path


def test_chromium_family_candidates_include_brave_and_edge():
    candidates = "\n".join(CHROME_CANDIDATES)
    assert "Brave Browser" in candidates
    assert "Microsoft Edge" in candidates


def test_explicit_brave_override_wins(monkeypatch, tmp_path):
    binary = tmp_path / "Brave Browser"
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("FPSPOOF_CHROME", str(binary))
    assert chrome_path() == str(binary)
