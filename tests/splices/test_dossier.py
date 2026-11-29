"""Offline tests for the `dossier` splice."""

import json
import subprocess
from argparse import Namespace

import httpx
import pytest

from strand_splice import cli
from strand_splice.core import capture, surface
from strand_splice.core.config import load_config
from strand_splice.core.contract import SpliceContext
from strand_splice.core.strand_client import StrandClient
from strand_splice.splices.dossier import Splice

MATCHES = [
    {"id": 1, "name": "Keychron K2 Pro", "archetype": "system", "score": 0.9},
    {"id": "e2", "name": "Gateron switches", "archetype": None, "score": None},
]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("STRAND_SOCKET_PATH", raising=False)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    rec = {"paths": [], "probes": [], "cmds": [], "matches": list(MATCHES),
           "selection": "selected keyboard", "fail": None}

    monkeypatch.setattr(capture.shutil, "which", lambda n: f"/usr/bin/{n}")

    def fake_run(cmd, **kw):
        rec["cmds"].append(cmd)
        out = rec["selection"] if cmd[0] == "wl-paste" else ""
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    def handler(request):
        rec["paths"].append(request.url.path)
        if rec["fail"] is not None:
            raise rec["fail"]
        if request.url.path == "/v1/memory/probe":
            rec["probes"].append(json.loads(request.content))
            return httpx.Response(200, json={"matches": rec["matches"], "count": len(rec["matches"])})
        return httpx.Response(500, json={})

    monkeypatch.setattr(
        cli, "StrandClient",
        lambda config: StrandClient(config, transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(surface.sys.stdout, "isatty", lambda: False, raising=False)
    return rec


def run(argv):
    return cli.main(argv, splices={"dossier": Splice()})


def json_run(argv, capsys):
    code = run(["--json", *argv])
    return code, json.loads(capsys.readouterr().out)


def test_autodiscovered():
    found = cli.discover_splices()
    assert "dossier" in found
    assert found["dossier"].intent == "read"


def test_help(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["dossier", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "--limit" in out and "--selection-or-clipboard" in out and "--no-ocr" in out


def test_positive_match(env, capsys):
    code, out = json_run(["dossier", "--text", "Keychron"], capsys)
    assert code == 0
    assert env["probes"] == [{"query": "Keychron", "limit": 5}]
    assert "/v1/chat/completions" not in env["paths"]
    assert out["ok"] is True
    assert out["text"] == "Keychron K2 Pro [system] (0.90)\nGateron switches"
    assert out["title"] == "Strand: dossier"
    assert out["intent"] == "read"
    assert out["signal"] is True
    assert out["probed"] is True
    assert out["limit"] == 5
    assert out["input_source"] == "text"
    assert out["matched_entities"] == 2
    assert out["matches"][0] == {"id": 1, "name": "Keychron K2 Pro", "archetype": "system", "score": 0.9}
    assert out["snippet"] == "Keychron"


def test_empty_probe(env, capsys):
    env["matches"] = []
    code, out = json_run(["dossier", "--text", "nothing"], capsys)
    assert code == 0
    assert out["text"] == "No matching entities in memory."
    assert out["signal"] is False and out["probed"] is True
    assert out["matched_entities"] == 0 and out["matches"] == []
    assert env["paths"] == ["/v1/memory/probe"]


def test_text_output_on_stdout(env, capsys):
    assert run(["--surface", "stdout", "dossier", "--text", "Keychron"]) == 0
    assert "Keychron K2 Pro [system] (0.90)" in capsys.readouterr().out


def test_limit_forwarded(env, capsys):
    code, out = json_run(["dossier", "--text", "x", "--limit", "10"], capsys)
    assert code == 0
    assert env["probes"] == [{"query": "x", "limit": 10}]
    assert out["limit"] == 10


def test_default_input_is_selection(env, capsys):
    code, out = json_run(["dossier"], capsys)
    assert code == 0
    assert out["input_source"] == "selection"
    assert env["probes"][0]["query"] == "selected keyboard"


@pytest.mark.parametrize("bad", ["0", "21", "-3"])
def test_invalid_limit(env, capsys, bad):
    code, out = json_run(["dossier", "--text", "x", f"--limit={bad}"], capsys)
    assert code == 1
    assert out["ok"] is False
    assert out["error_code"] == "invalid_argument"
    assert "limit must be between 1 and 20" in out["text"]
    assert env["paths"] == []


def test_non_integer_limit_is_usage_error(env):
    with pytest.raises(SystemExit) as exc:
        run(["dossier", "--text", "x", "--limit", "abc"])
    assert exc.value.code == 2


def test_dry_run(env, capsys):
    code, out = json_run(["--dry-run", "dossier", "--text", "Keychron", "--limit", "3"], capsys)
    assert code == 0
    assert env["paths"] == []
    assert out["text"] == "[dry-run] would probe (limit=3): Keychron"
    assert out["title"] == "Strand: dossier"
    assert out["probed"] is False and out["signal"] is False
    assert out["limit"] == 3
    assert out["intent"] == "read" and out["input_source"] == "text"
    assert out["matched_entities"] == 0 and out["matches"] == []
    assert out["snippet"] == "Keychron"


def test_dry_run_never_builds_client(env):
    def boom():
        raise AssertionError("client must not be built")

    args = Namespace(text="hi", stdin=False, primary=False, clipboard=False,
                     selection_or_clipboard=False, no_ocr=False, limit=5)
    ctx = SpliceContext(config=load_config(), dry_run=True, client_factory=boom)
    assert Splice().run(args, ctx).quiet is False


def test_empty_input_error(env, capsys):
    code, out = json_run(["dossier", "--text", "   "], capsys)
    assert code == 1
    assert out["ok"] is False
    assert out["error_code"] == "empty_input"
    assert env["paths"] == []


def test_strand_unreachable_error(env, capsys):
    env["fail"] = httpx.ConnectError("refused")
    code, out = json_run(["dossier", "--text", "x"], capsys)
    assert code == 1
    assert out["ok"] is False
    assert out["error_code"] == "strand_unreachable"

