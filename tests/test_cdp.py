"""The CDP transport turns every pipe failure into a CDPError."""

from __future__ import annotations

import os
import subprocess

import pytest

from launcher.cdp import CDPError, PipeCDP


def _client():
    cmd_read, cmd_write = os.pipe()
    out_read, out_write = os.pipe()
    process = subprocess.Popen(["/bin/sleep", "2"])
    return process, cmd_read, cmd_write, out_read, out_write


def _cleanup(process, fds, cdp=None):
    if cdp is not None:
        cdp.close()
    for fd in fds:
        try:
            os.close(fd)
        except OSError:
            pass
    process.terminate()
    process.wait()


def test_a_closed_read_pipe_is_a_cdp_error():
    process, cmd_read, cmd_write, out_read, out_write = _client()
    os.close(out_read)
    cdp = PipeCDP(process, out_read, cmd_write)
    try:
        with pytest.raises(CDPError, match="pipe failed"):
            cdp.call("Browser.getVersion", timeout=0.2)
    finally:
        _cleanup(process, (cmd_read, cmd_write, out_read, out_write), cdp)


def test_a_dead_browser_pipe_is_a_cdp_error():
    process, cmd_read, cmd_write, out_read, out_write = _client()
    os.close(out_write)
    cdp = PipeCDP(process, out_read, cmd_write)
    try:
        with pytest.raises(CDPError, match="closed the debugging pipe"):
            cdp.call("Browser.getVersion", timeout=0.2)
    finally:
        _cleanup(process, (cmd_read, cmd_write, out_read, out_write), cdp)


def test_a_silent_browser_times_out_as_a_cdp_error():
    process, cmd_read, cmd_write, out_read, out_write = _client()
    cdp = PipeCDP(process, out_read, cmd_write)
    try:
        with pytest.raises(CDPError, match="timed out"):
            cdp.call("Browser.getVersion", timeout=0.05)
    finally:
        _cleanup(process, (cmd_read, cmd_write, out_read, out_write), cdp)
