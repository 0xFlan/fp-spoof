"""Start the supervisor at login so the browser is simply always there.

The point of the tool is that a person turns it on once and then forgets it:
sessions that die are reopened, keepers that wedge are replaced, and the next
agent call finds a browser instead of a lesson about starting one.  That means
a process outside the terminal that owns the supervisor, not a shell command
somebody has to remember.

macOS gets a LaunchAgent, Linux a user systemd unit.  Both are written for the
current interpreter and home, and both are idempotent: installing twice
replaces the file and restarts the job.
"""

from __future__ import annotations

import os
import platform as platform_module
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict

LABEL = "com.fp-spoof.supervise"
UNIT = "fp-spoof-supervise.service"


class AutostartError(RuntimeError):
    """The job could not be written or loaded."""


def _home() -> Path:
    return Path(os.environ.get("FPSPOOF_HOME") or (Path.home() / ".fp-spoof")).expanduser()


def _program() -> list:
    """The command that runs the supervisor, resolved once and absolutely.

    A login job has none of the shell's PATH, the venv's activation or the
    caller's cwd, so `fps` is taken from beside the running interpreter and
    `api` is imported as a module rather than found by directory.
    """
    candidate = Path(sys.executable).parent / "fps"
    if candidate.exists():
        return [str(candidate), "browse", "supervise", "--wait"]
    return [sys.executable, "-m", "api", "browse", "supervise", "--wait"]


def _logs() -> Dict[str, Path]:
    out = _home() / "logs"
    out.mkdir(parents=True, exist_ok=True)
    return {"out": out / "supervise.log", "err": out / "supervise.err.log"}


def _plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / (LABEL + ".plist")


def _unit_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / UNIT


def _run(argv: list, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=30, check=check)


def _plist(program: list, logs: Dict[str, Path]) -> str:
    def quoted(values: list) -> str:
        return "\n".join("        <string>%s</string>" % value for value in values)

    environment = ""
    if os.environ.get("FPSPOOF_HOME"):
        environment = (
            "    <key>EnvironmentVariables</key>\n"
            "    <dict>\n"
            "        <key>FPSPOOF_HOME</key>\n"
            "        <string>%s</string>\n"
            "    </dict>\n" % os.environ["FPSPOOF_HOME"]
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n'
        "<dict>\n"
        "    <key>Label</key>\n"
        "    <string>%s</string>\n"
        "    <key>ProgramArguments</key>\n"
        "    <array>\n%s\n    </array>\n"
        "%s"
        "    <key>RunAtLoad</key>\n    <true/>\n"
        "    <key>KeepAlive</key>\n    <true/>\n"
        "    <key>ThrottleInterval</key>\n    <integer>5</integer>\n"
        "    <key>StandardOutPath</key>\n    <string>%s</string>\n"
        "    <key>StandardErrorPath</key>\n    <string>%s</string>\n"
        "    <key>ProcessType</key>\n    <string>Background</string>\n"
        "</dict>\n"
        "</plist>\n" % (LABEL, quoted(program), environment, logs["out"], logs["err"])
    )


def _unit(program: list, logs: Dict[str, Path]) -> str:
    environment = ""
    if os.environ.get("FPSPOOF_HOME"):
        environment = "Environment=FPSPOOF_HOME=%s\n" % os.environ["FPSPOOF_HOME"]
    return (
        "[Unit]\n"
        "Description=Facet session supervisor\n"
        "After=default.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        "ExecStart=%s\n"
        "%s"
        "Restart=always\n"
        "RestartSec=5\n"
        "StandardOutput=append:%s\n"
        "StandardError=append:%s\n\n"
        "[Install]\n"
        "WantedBy=default.target\n" % (" ".join(program), environment, logs["out"], logs["err"])
    )


def install() -> Dict[str, Any]:
    """Write and load the job. Re-running replaces it."""
    program = _program()
    logs = _logs()
    if platform_module.system() == "Darwin":
        target = _plist_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_plist(program, logs))
        # bootout first so a replaced file is picked up; a missing job is fine.
        _run(["launchctl", "bootout", "gui/%d/%s" % (os.getuid(), LABEL)])
        loaded = _run(["launchctl", "bootstrap", "gui/%d" % os.getuid(), str(target)])
        if loaded.returncode != 0:
            fallback = _run(["launchctl", "load", "-w", str(target)])
            if fallback.returncode != 0:
                raise AutostartError((loaded.stderr or fallback.stderr or "launchctl refused").strip())
        return {"ok": True, "kind": "launchd", "path": str(target), "program": program,
                "logs": {key: str(value) for key, value in logs.items()}}

    if platform_module.system() == "Linux":
        target = _unit_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_unit(program, logs))
        _run(["systemctl", "--user", "daemon-reload"])
        started = _run(["systemctl", "--user", "enable", "--now", UNIT])
        if started.returncode != 0:
            raise AutostartError((started.stderr or "systemctl refused").strip())
        return {"ok": True, "kind": "systemd", "path": str(target), "program": program,
                "logs": {key: str(value) for key, value in logs.items()}}

    raise AutostartError("no login manager known for %s" % platform_module.system())


def remove() -> Dict[str, Any]:
    """Unload and delete the job. Removing a job that is not there is fine."""
    if platform_module.system() == "Darwin":
        target = _plist_path()
        _run(["launchctl", "bootout", "gui/%d/%s" % (os.getuid(), LABEL)])
        existed = target.exists()
        target.unlink(missing_ok=True)
        return {"ok": True, "kind": "launchd", "path": str(target), "existed": existed}

    if platform_module.system() == "Linux":
        target = _unit_path()
        _run(["systemctl", "--user", "disable", "--now", UNIT])
        existed = target.exists()
        target.unlink(missing_ok=True)
        _run(["systemctl", "--user", "daemon-reload"])
        return {"ok": True, "kind": "systemd", "path": str(target), "existed": existed}

    raise AutostartError("no login manager known for %s" % platform_module.system())


def status() -> Dict[str, Any]:
    """Whether the supervisor is installed and whether the manager runs it."""
    if platform_module.system() == "Darwin":
        target = _plist_path()
        found = _run(["launchctl", "print", "gui/%d/%s" % (os.getuid(), LABEL)])
        text = found.stdout or ""
        return {"installed": target.exists(), "running": "state = running" in text,
                "kind": "launchd", "path": str(target),
                "loaded": found.returncode == 0}

    if platform_module.system() == "Linux":
        target = _unit_path()
        active = _run(["systemctl", "--user", "is-active", UNIT])
        return {"installed": target.exists(), "running": active.stdout.strip() == "active",
                "kind": "systemd", "path": str(target)}

    return {"installed": False, "running": False, "kind": platform_module.system()}
