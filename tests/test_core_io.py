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
        out = "text/plain\n" if "--list-types" in cmd else "sel"
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr(capture.subprocess, "run", run)
    assert capture.from_primary() == "sel"
    assert capture.from_clipboard() == "sel"
    assert calls[0] == ["wl-paste", "--primary", "--list-types"]
    assert calls[1] == ["wl-paste", "--primary", "--no-newline"]
    assert calls[2] == ["wl-paste", "--list-types"]
    assert calls[3] == ["wl-paste", "--no-newline"]


def test_wl_paste_empty(monkeypatch):
    monkeypatch.setattr(capture.shutil, "which", lambda n: "/usr/bin/wl-paste")
    monkeypatch.setattr(capture.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="e"))
    with pytest.raises(capture.CaptureError, match="empty"):
        capture.from_primary()


def _fake_wl(monkeypatch, types, calls):
    monkeypatch.setattr(capture.shutil, "which", lambda n: "/usr/bin/wl-paste")

    def run(cmd, **kw):
        calls.append(cmd)
        if "--list-types" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=types, stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="stale text", stderr="")

    monkeypatch.setattr(capture.subprocess, "run", run)


@pytest.mark.parametrize("reader", [capture.from_clipboard, capture.from_primary])
def test_wl_paste_image_only_raises(monkeypatch, reader):
    calls = []
    _fake_wl(monkeypatch, "image/png\n", calls)
    with pytest.raises(capture.CaptureError, match="image"):
        reader()
    assert all("--no-newline" not in c for c in calls)


def test_wl_paste_image_with_text_ok(monkeypatch):
    _fake_wl(monkeypatch, "image/png\ntext/plain\n", [])
    assert capture.from_clipboard() == "stale text"


def test_wl_paste_text_utf8_ok(monkeypatch):
    _fake_wl(monkeypatch, "text/plain;charset=utf-8\nTEXT\n", [])
    assert capture.from_clipboard() == "stale text"


def test_capture_dispatch_and_none():
    ns = argparse.Namespace(text="hello", stdin=False, primary=False, clipboard=False)
    assert capture.capture(ns) == capture.CaptureResult(text="hello", source="text")
    assert capture.capture_text(ns) == "hello"
    with pytest.raises(capture.CaptureError):
        capture.capture(argparse.Namespace(text=None, stdin=False, primary=False, clipboard=False))


# ---- OCR / selection-or-clipboard ----
def _ns(**kw):
    base = dict(text=None, stdin=False, primary=False, clipboard=False,
                selection_or_clipboard=False, no_ocr=False)
    base.update(kw)
    return argparse.Namespace(**base)


def _fake_image(monkeypatch, calls, *, tesseract=True, ocr_out="  hello   world \n\n\n\nbye ", ocr_rc=0):
    monkeypatch.setattr(
        capture.shutil, "which",
        lambda n: None if (n == "tesseract" and not tesseract) else f"/usr/bin/{n}",
    )

    def run(cmd, **kw):
        calls.append((cmd, kw))
        if cmd[0] == "tesseract":
            return subprocess.CompletedProcess(cmd, ocr_rc, stdout=ocr_out.encode(), stderr=b"")
        if "--list-types" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="image/png\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"PNGDATA", stderr=b"")

    monkeypatch.setattr(capture.subprocess, "run", run)


def test_image_clipboard_ocr(monkeypatch):
    calls = []
    _fake_image(monkeypatch, calls)
    res = capture.capture(_ns(clipboard=True))
    assert res == capture.CaptureResult(
        text="hello world\n\nbye".replace("hello world", "hello   world"),
        source="image-ocr", mime_type="image/png",
    )
    assert ["wl-paste", "--type", "image/png"] in [c for c, _ in calls]
    tess = [(c, kw) for c, kw in calls if c[0] == "tesseract"][0]
    assert tess[0] == ["tesseract", "stdin", "stdout", "quiet"]
    assert tess[1]["input"] == b"PNGDATA" and tess[1]["timeout"] == 10


def test_image_primary_ocr_uses_primary_flag_and_clamps(monkeypatch):
    calls = []
    _fake_image(monkeypatch, calls, ocr_out="x" * 50)
    res = capture.capture(_ns(primary=True), max_chars=10)
    assert res.source == "image-ocr" and res.text == "x" * 10
    assert ["wl-paste", "--primary", "--type", "image/png"] in [c for c, _ in calls]


@pytest.mark.parametrize("kw,fake", [
    ({"no_ocr": True}, {}),
    ({}, {"tesseract": False}),
    ({}, {"ocr_out": "  \n "}),
    ({}, {"ocr_rc": 1}),
])
def test_image_clipboard_without_ocr_raises(monkeypatch, kw, fake):
    calls = []
    _fake_image(monkeypatch, calls, **fake)
    with pytest.raises(capture.CaptureError, match="Clipboard contains an image, not text"):
        capture.capture(_ns(clipboard=True, **kw))
    if kw.get("no_ocr") or fake.get("tesseract") is False:
        assert all(c[0] != "tesseract" for c, _ in calls)


def test_selection_or_clipboard_falls_back(monkeypatch):
    monkeypatch.setattr(capture.shutil, "which", lambda n: f"/usr/bin/{n}")
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        if "--primary" in cmd:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="none")
        out = "text/plain\n" if "--list-types" in cmd else "from clipboard"
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr(capture.subprocess, "run", run)
    res = capture.capture(_ns(selection_or_clipboard=True))
    assert res == capture.CaptureResult(text="from clipboard", source="clipboard")
    assert calls[0] == ["wl-paste", "--primary", "--list-types"]


def test_selection_or_clipboard_prefers_primary(monkeypatch):
    _fake_wl(monkeypatch, "text/plain\n", [])
    res = capture.capture(_ns(selection_or_clipboard=True))
    assert res.source == "selection" and res.text == "stale text"


def test_input_flags_mutually_exclusive():
    parser = argparse.ArgumentParser()
    capture.add_input_arguments(parser)
    ns = parser.parse_args(["--selection-or-clipboard", "--no-ocr"])
    assert ns.selection_or_clipboard and ns.no_ocr
    assert parser.parse_args(["--selection"]).primary is True
    assert parser.parse_args([]).no_ocr is False
    with pytest.raises(SystemExit):
        parser.parse_args(["--selection-or-clipboard", "--clipboard"])


# ---- text/uri-list image files ----
def _fake_uri(monkeypatch, calls, uri_text, *, types="text/uri-list\n", tesseract=True,
              ocr_out="  screenshot   text \n", ocr_rc=0):
    monkeypatch.setattr(
        capture.shutil, "which",
        lambda n: None if (n == "tesseract" and not tesseract) else f"/usr/bin/{n}",
    )

    def run(cmd, **kw):
        calls.append((cmd, kw))
        if cmd[0] == "tesseract":
            return subprocess.CompletedProcess(cmd, ocr_rc, stdout=ocr_out.encode(), stderr=b"")
        if "--list-types" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=types, stderr="")
        if "text/uri-list" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=uri_text, stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="plain", stderr="")

    monkeypatch.setattr(capture.subprocess, "run", run)


@pytest.mark.parametrize("name,mime", [
    ("Screenshot 1.png", "image/png"),
    ("shot.JPG", "image/jpeg"),
])
@pytest.mark.parametrize("flag,extra", [("clipboard", []), ("primary", ["--primary"])])
def test_uri_list_image_ocr(monkeypatch, tmp_path, name, mime, flag, extra):
    img = tmp_path / name
    img.write_bytes(b"x")
    calls = []
    _fake_uri(monkeypatch, calls, f"# comment\n{img.as_uri()}\n")
    res = capture.capture(_ns(**{flag: True}))
    assert res == capture.CaptureResult(text="screenshot   text", source="image-ocr", mime_type=mime)
    assert ["wl-paste", *extra, "--type", "text/uri-list"] in [c for c, _ in calls]
    tess = [(c, kw) for c, kw in calls if c[0] == "tesseract"][0]
    assert tess[0] == ["tesseract", str(img), "stdout", "quiet"]
    assert tess[1]["timeout"] == 10


def test_uri_list_image_clamps(monkeypatch, tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(b"x")
    _fake_uri(monkeypatch, [], img.as_uri(), ocr_out="y" * 50)
    assert capture.capture(_ns(clipboard=True), max_chars=10).text == "y" * 10


@pytest.mark.parametrize("kw,fake", [
    ({"no_ocr": True}, {}),
    ({}, {"tesseract": False}),
    ({}, {"ocr_out": " \n "}),
    ({}, {"ocr_rc": 1}),
])
def test_uri_list_image_without_ocr_raises(monkeypatch, tmp_path, kw, fake):
    img = tmp_path / "a.jpg"
    img.write_bytes(b"x")
    calls = []
    _fake_uri(monkeypatch, calls, img.as_uri(), **fake)
    with pytest.raises(capture.CaptureError, match="Clipboard contains an image, not text"):
        capture.capture(_ns(clipboard=True, **kw))
    if kw.get("no_ocr") or fake.get("tesseract") is False:
        assert all(c[0] != "tesseract" for c, _ in calls)


def test_uri_list_ignored_when_text_present(monkeypatch, tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(b"x")
    calls = []
    _fake_uri(monkeypatch, calls, img.as_uri(), types="text/uri-list\ntext/plain\n")
    assert capture.capture(_ns(clipboard=True)).source == "clipboard"
    assert all(c[0] != "tesseract" for c, _ in calls)


@pytest.mark.parametrize("uri", ["file:///nonexistent/zzz.png", "file:///etc/hostname", "https://x/a.png"])
def test_uri_list_non_image_falls_through(monkeypatch, uri):
    calls = []
    _fake_uri(monkeypatch, calls, uri)
    res = capture.capture(_ns(clipboard=True))
    assert res.source == "clipboard"
    assert all(c[0] != "tesseract" for c, _ in calls)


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
        "notify-send", "--app-name=Strand Splice", "--transient",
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
