"""Offline tests for the security / contract hardening pass."""

import argparse
import json
import subprocess

import httpx
import pytest

from strand_splice import cli
from strand_splice.core import capture
from strand_splice.core.config import Config
from strand_splice.core.contract import BaseSplice, SpliceContext, SpliceResult
from strand_splice.core.strand_client import (
    ProbeEdge, ProbeMatch, StrandClient, StrandError, StrandRequestError, StrandUnreachableError,
    StrandUpstreamError,
)
from strand_splice.splices._template.splice import Splice as TemplateSplice

BASELINE = {"intent", "input_source", "signal", "matched_entities", "matches", "snippet"}


def _ns(**kw):
    base = dict(text=None, stdin=False, primary=False, clipboard=False,
                selection_or_clipboard=False, no_ocr=False)
    base.update(kw)
    return argparse.Namespace(**base)


# ---- config / error codes ----
def test_api_key_hidden_from_repr():
    cfg = Config(socket_path=None, tcp_url="http://x", api_key="sk-secret-123",
                 splice={"api_key": "sk-secret-123"})
    assert "sk-secret-123" not in repr(cfg)
    assert cfg.api_key == "sk-secret-123"


def test_error_codes():
    assert StrandError.code == "strand_error"
    assert StrandUnreachableError.code == "strand_unreachable"
    assert StrandUpstreamError.code == "strand_upstream"
    assert StrandRequestError.code == "strand_request"
    assert capture.CaptureError("x").code == "capture_error"
    assert capture.CaptureError("x", "empty_input").code == "empty_input"


class _Boom(BaseSplice):
    name, description = "boom", "raises"

    def __init__(self, exc):
        self.exc = exc

    def configure_parser(self, parser):
        pass

    def run(self, args, ctx):
        raise self.exc


@pytest.mark.parametrize("exc,code", [
    (capture.CaptureError("nothing", "empty_input"), "empty_input"),
    (capture.CaptureError("nothing"), "capture_error"),
    (StrandUnreachableError("down"), "strand_unreachable"),
    (StrandRequestError("401"), "strand_request"),
])
def test_json_error_includes_error_code(tmp_path, monkeypatch, capsys, exc, code):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.main(["--json", "boom"], splices={"boom": _Boom(exc)}) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False and payload["error_code"] == code
    assert "title" in payload and "text" in payload


# ---- ProbeMatch ----
def _client(body):
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=body))
    return StrandClient(Config(socket_path=None, tcp_url="http://x"), transport=transport)


def test_probe_matches_normalises_and_filters():
    body = {"matches": [
        {"id": 1, "name": "M3", "archetype": "part", "score": 1},
        {"id": "abc", "name": 5, "archetype": 2, "score": "hi"},
        {"id": True, "name": "b", "score": True},
        "junk", None, 7,
    ]}
    got = _client(body).probe_matches("q")
    assert got == [
        ProbeMatch(1, "M3", "part", 1.0),
        ProbeMatch("abc", "", None, None),
        ProbeMatch(None, "b", None, None),
    ]
    assert got[0].to_dict() == {"id": 1, "name": "M3", "archetype": "part", "score": 1.0, "summary": None, "confidence": None, "edges": []}
    with pytest.raises(Exception):
        got[0].name = "x"  # frozen


@pytest.mark.parametrize("body", [{}, {"matches": None}, {"matches": "zzz"}, {"matches": {}}])
def test_probe_matches_bad_shape_is_empty(body):
    assert _client(body).probe_matches("q") == []


# ---- image MIME preference ----
@pytest.mark.parametrize("types,expected", [
    (["image/bmp", "image/png", "image/jpeg"], "image/png"),
    (["image/tiff", "image/webp", "image/bmp"], "image/webp"),
    (["image/x-foo", "image/bmp", "image/jpeg"], "image/jpeg"),
    (["image/gif", "image/avif"], "image/gif"),
    (["image/bmp", "image/tiff"], "image/tiff"),
    (["image/webp;q=1", "image/jpeg"], "image/jpeg"),
    (["image/png", "text/plain"], None),
])
def test_image_mime_preference(types, expected):
    assert capture._image_type(types) == expected


def test_ocr_fetches_preferred_type(monkeypatch, popen_via_run):
    calls = []
    monkeypatch.setattr(capture.shutil, "which", lambda n: f"/usr/bin/{n}")

    def run(cmd, **kw):
        calls.append(cmd)
        if cmd[0] == "tesseract":
            return subprocess.CompletedProcess(cmd, 0, stdout=b"hi", stderr=b"")
        if "--list-types" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="image/bmp\nimage/png\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"DATA", stderr=b"")

    monkeypatch.setattr(capture.subprocess, "run", run)
    assert capture.capture(_ns(clipboard=True)).mime_type == "image/png"
    assert ["wl-paste", "--type", "image/png"] in calls


# ---- oversized images ----
def test_oversized_raw_image_rejected(monkeypatch, popen_via_run):
    monkeypatch.setattr(capture.shutil, "which", lambda n: f"/usr/bin/{n}")
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        if "--list-types" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="image/png\n", stderr="")
        return subprocess.CompletedProcess(
            cmd, 0, stdout=b"0" * (capture.MAX_IMAGE_BYTES + 1), stderr=b"")

    monkeypatch.setattr(capture.subprocess, "run", run)
    with pytest.raises(capture.CaptureError) as ei:
        capture.capture(_ns(clipboard=True))
    assert ei.value.code == "image_too_large"
    assert all(c[0] != "tesseract" for c in calls)


def _uri_env(monkeypatch, uri, calls):
    monkeypatch.setattr(capture.shutil, "which", lambda n: f"/usr/bin/{n}")

    def run(cmd, **kw):
        calls.append(cmd)
        if cmd[0] == "tesseract":
            return subprocess.CompletedProcess(cmd, 0, stdout=b"ocr text", stderr=b"")
        if "--list-types" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="text/uri-list\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout=uri, stderr="")

    monkeypatch.setattr(capture.subprocess, "run", run)


def test_oversized_uri_file_rejected(monkeypatch, tmp_path):
    img = tmp_path / "big.png"
    img.write_bytes(b"x")
    calls = []
    _uri_env(monkeypatch, img.as_uri(), calls)
    monkeypatch.setattr(capture, "MAX_IMAGE_BYTES", 0)
    with pytest.raises(capture.CaptureError) as ei:
        capture.capture(_ns(clipboard=True))
    assert ei.value.code == "image_too_large"
    assert all(c[0] != "tesseract" for c in calls)


def test_non_regular_file_rejected_by_ocr_file(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(capture.subprocess, "run", lambda *a, **k: called.append(a))
    with pytest.raises(capture.CaptureError) as ei:
        capture._ocr_file(tmp_path, 100)  # a directory is not a regular file
    assert ei.value.code == "capture_failed" and called == []


def test_fifo_uri_never_reaches_tesseract(monkeypatch, tmp_path):
    import os
    fifo = tmp_path / "pipe.png"
    os.mkfifo(fifo)
    calls = []
    _uri_env(monkeypatch, fifo.as_uri(), calls)
    assert capture.capture(_ns(clipboard=True)).source == "clipboard"
    assert all(c[0] != "tesseract" for c in calls)


def test_tesseract_gets_resolved_absolute_path(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "-psm.png").write_bytes(b"x")
    calls = []
    _uri_env(monkeypatch, "file://localhost" + str(tmp_path / "-psm.png"), calls)
    assert capture.capture(_ns(clipboard=True)).source == "image-ocr"
    tess = [c for c in calls if c[0] == "tesseract"][0]
    assert tess[1] == str((tmp_path / "-psm.png").resolve()) and tess[1].startswith("/")
    # Directly: even a relative leading-dash path is made absolute.
    seen = []
    monkeypatch.setattr(
        capture.subprocess, "run",
        lambda cmd, **kw: seen.append(cmd) or subprocess.CompletedProcess(cmd, 0, stdout=b"t"),
    )
    assert capture._ocr_file(capture.Path("-psm.png"), 100) == "t"
    assert seen[0][1].startswith("/")


# ---- Persona contract ----
def test_persona_factory_baseline_and_merge():
    res = SpliceResult.persona(
        "hi", input_source="text", snippet="s",
        matches=[ProbeMatch(1, "a", None, 0.5), {"name": "b"}],
        extra={"custom": 1, "signal": "override-attempt"}, title="T", quiet=True,
    )
    assert BASELINE <= set(res.data) and res.data["custom"] == 1
    assert res.data["intent"] == "read" and res.data["signal"] is True
    assert res.data["matched_entities"] == 2 and res.title == "T" and res.quiet
    assert res.data["matches"][0]["id"] == 1


def test_base_splice_default_intent():
    assert BaseSplice.intent == "read"


# ---- _template contract compliance ----
def _template_ctx(reply="A summary.", dry_run=False):
    seen = {}

    def handler(req):
        seen["headers"], seen["body"] = req.headers, json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    cfg = Config(socket_path=None, tcp_url="http://x")
    client = StrandClient(cfg, transport=httpx.MockTransport(handler))
    return SpliceContext(config=cfg, dry_run=dry_run, client_factory=lambda: client), seen


def test_template_contract():
    splice = TemplateSplice()
    assert splice.intent == "read" and isinstance(splice, BaseSplice)
    ctx, seen = _template_ctx()
    res = splice.run(_ns(text="hello world"), ctx)
    assert BASELINE <= set(res.data)
    assert res.data["intent"] == "read" and res.data["input_source"] == "text"
    assert res.data["signal"] is True and res.data["matches"] == []
    assert res.data["matched_entities"] == 0 and res.data["snippet"] == "hello world"
    assert seen["headers"]["x-strand-distill"] == "false"


def test_template_dry_run_never_calls_strand():
    ctx, seen = _template_ctx(dry_run=True)
    res = TemplateSplice().run(_ns(text="hello"), ctx)
    assert seen == {} and res.data["dry_run"] is True and BASELINE <= set(res.data)


def test_template_is_concise():
    import inspect
    from strand_splice.splices._template import splice as mod
    assert len(inspect.getsource(mod).splitlines()) <= 35


# ---- probe graph context: summary, confidence, 1-hop edges ----
def test_probe_matches_parse_summary_confidence_edges():
    body = {"matches": [{
        "id": 1, "name": "Keychron", "archetype": "system", "score": 0.9,
        "summary": "  A keyboard.  ", "confidence": 0.8,
        "edges": [
            {"relation": "uses", "source": 1, "target": "Gateron", "weight": 2, "confidence": 0.7},
            {"relation": "part_of", "source": "Switch", "target": 1},
        ],
    }]}
    (m,) = _client(body).probe_matches("q")
    assert m.summary == "A keyboard." and m.confidence == 0.8
    assert m.edges == (
        ProbeEdge("uses", 1, "Gateron", 2.0, 0.7),
        ProbeEdge("part_of", "Switch", 1, None, None),
    )
    assert m.to_dict()["edges"][0] == {
        "relation": "uses", "source": 1, "target": "Gateron", "weight": 2.0, "confidence": 0.7,
    }


def test_probe_matches_backward_compatible_defaults():
    assert ProbeMatch(1, "a", None, None) == ProbeMatch(1, "a", None, None, None, None, ())
    (m,) = _client({"matches": [{"id": 1, "name": "a"}]}).probe_matches("q")
    assert (m.summary, m.confidence, m.edges) == (None, None, ())


def test_probe_matches_malformed_edges_and_fields():
    body = {"matches": [
        {"name": "a", "summary": 5, "confidence": "high", "edges": "nope"},
        {"name": "b", "summary": "   ", "confidence": True, "edges": [
            "junk", None, 3, [], {}, {"relation": "x"},
            {"relation": "x", "source": True, "target": ""},
            {"relation": 5, "source": 1, "target": 2, "weight": "heavy", "confidence": True},
            {"relation": "ok", "source": "s", "target": None},
        ]},
    ]}
    a, b = _client(body).probe_matches("q")
    assert (a.summary, a.confidence, a.edges) == (None, None, ())
    assert b.summary is None and b.confidence is None
    assert b.edges == (
        ProbeEdge("", 1, 2, None, None),
        ProbeEdge("ok", "s", None, None, None),
    )



def test_parse_edge_rejects_non_finite_numbers():
    from strand_splice.core.strand_client import _parse_edge
    edge = _parse_edge({"relation": "r", "source": 1, "target": 2,
                        "weight": float("nan"), "confidence": float("inf")})
    assert edge == ProbeEdge("r", 1, 2, None, None)
