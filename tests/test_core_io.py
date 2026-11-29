import argparse
import io
import json
import subprocess

import pytest

from strand_splice.core import capture, surface
from strand_splice.core.contract import SpliceResult


# ---- capture ----
def test_text_and_stdin():
    assert capture.from_text("a") == "a"
    with pytest.raises(capture.CaptureError):
        capture.from_text("  ")
    assert capture.from_stdin(io.StringIO("data")) == "data"
    with pytest.raises(capture.CaptureError):
        capture.from_stdin(io.StringIO(""))


def test_wl_paste_missing(monkeypatch):
    monkeypatch.setattr(capture.shutil, "which", lambda n: None)
    with pytest.raises(capture.CaptureError, match="wl-paste not found"):
        capture.from_clipboard()


def test_wl_paste_commands(monkeypatch):
    calls = []
    monkeypatch.setattr(capture.shutil, "which", lambda n: "/usr/bin/wl-paste")

    def run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="sel", stderr="")

    monkeypatch.setattr(capture.subprocess, "run", run)
    assert capture.from_primary() == "sel"
    assert capture.from_clipboard() == "sel"
    assert calls[0] == ["wl-paste", "--primary", "--no-newline"]
    assert calls[1] == ["wl-paste", "--no-newline"]


def test_wl_paste_empty(monkeypatch):
    monkeypatch.setattr(capture.shutil, "which", lambda n: "/usr/bin/wl-paste")
    monkeypatch.setattr(capture.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="e"))
    with pytest.raises(capture.CaptureError, match="empty"):
        capture.from_primary()


def test_capture_dispatch_and_none():
    ns = argparse.Namespace(text="hello", stdin=False, primary=False, clipboard=False)
    assert capture.capture(ns) == "hello"
    with pytest.raises(capture.CaptureError):
        capture.capture(argparse.Namespace(text=None, stdin=False, primary=False, clipboard=False))


# ---- surface ----
def test_stdout_json(capsys):
    surface.to_stdout(SpliceResult(text="t", data={"k": 1}), as_json=True)
    assert json.loads(capsys.readouterr().out) == {"ok": True, "title": "Strand Splice", "text": "t", "k": 1}


def test_notify_command(monkeypatch):
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setattr(surface.shutil, "which", lambda n: "/usr/bin/notify-send")
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(surface.subprocess, "run", run)
    assert surface.emit(SpliceResult(text="body", title="T"), "notify") == "notify"
    assert calls[0] == [
        "notify-send", "--app-name=Strand Splice", "--transient", "--replace-id=73819",
        "-t", "12000", "-i", "strand", "T", "body",
    ]


def test_notify_falls_back_to_stdout(monkeypatch, capsys):
    monkeypatch.setattr(surface.shutil, "which", lambda n: None)
    assert surface.emit(SpliceResult(text="body"), "notify") == "stdout"
    assert "body" in capsys.readouterr().out


def test_notify_failure_falls_back(monkeypatch):
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(surface.shutil, "which", lambda n: "/x")

    def boom(cmd, **kw):
        raise OSError("no")

    monkeypatch.setattr(surface.subprocess, "run", boom)
    assert surface.emit(SpliceResult(text="body"), "notify") == "stdout"
