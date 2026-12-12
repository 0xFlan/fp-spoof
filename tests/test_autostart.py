"""The login job, rendered and (without a real launchctl) installed."""

import pytest

from launcher import autostart


@pytest.fixture()
def mac(monkeypatch, tmp_path):
    monkeypatch.setattr(autostart.platform_module, "system", lambda: "Darwin")
    monkeypatch.setattr(autostart, "_plist_path", lambda: tmp_path / "com.fp-spoof.supervise.plist")
    monkeypatch.setattr(autostart, "_program", lambda: ["/fake/fps", "browse", "supervise", "--wait"])
    calls = []

    def fake_run(argv, check=False):
        calls.append(argv)

        class Done:
            returncode = 0
            stdout = "state = running\n"
            stderr = ""

        return Done()

    monkeypatch.setattr(autostart, "_run", fake_run)
    return tmp_path, calls


def test_the_plist_names_the_job_and_the_real_program(mac):
    tmp_path, _ = mac
    text = autostart._plist(["/fake/fps", "browse", "supervise", "--wait"],
                            {"out": tmp_path / "o.log", "err": tmp_path / "e.log"})
    assert "<string>com.fp-spoof.supervise</string>" in text
    assert "/fake/fps" in text
    assert "<key>KeepAlive</key>" in text
    assert str(tmp_path / "e.log") in text


def test_install_writes_the_job_and_boots_it_out_before_loading(mac, monkeypatch):
    tmp_path, calls = mac
    monkeypatch.setenv("FPSPOOF_HOME", str(tmp_path / "home"))
    result = autostart.install()
    target = tmp_path / "com.fp-spoof.supervise.plist"
    assert result["ok"] is True
    assert target.exists()
    assert calls[0][:2] == ["launchctl", "bootout"]
    assert "bootstrap" in calls[1]
    assert str(tmp_path / "home") in target.read_text()


def test_remove_deletes_the_job(mac):
    tmp_path, _ = mac
    target = tmp_path / "com.fp-spoof.supervise.plist"
    target.write_text("x")
    result = autostart.remove()
    assert result["existed"] is True
    assert not target.exists()


def test_status_reports_a_running_job(mac):
    tmp_path, _ = mac
    (tmp_path / "com.fp-spoof.supervise.plist").write_text("x")
    report = autostart.status()
    assert report["installed"] is True
    assert report["running"] is True


def test_a_refused_load_is_an_error(mac, monkeypatch):
    tmp_path, _ = mac

    def refuse(argv, check=False):
        class Done:
            returncode = 1
            stdout = ""
            stderr = "Bootstrap failed: 5: Input/output error"

        return Done()

    monkeypatch.setattr(autostart, "_run", refuse)
    with pytest.raises(autostart.AutostartError, match="Bootstrap failed"):
        autostart.install()
