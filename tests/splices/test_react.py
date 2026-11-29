"""Offline tests for the `react` splice."""

import json
import subprocess

import httpx
import pytest

from strand_splice import cli
from strand_splice.core import capture, surface
from strand_splice.core.strand_client import StrandClient
from strand_splice.splices.react import Splice
from strand_splice.splices.react.prompt import NO_SIGNAL, SYSTEM_PROMPT


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Fake HOME, fake wl-paste/notify-send, mocked Strand. Returns recorder dict."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("STRAND_SOCKET_PATH", raising=False)
    monkeypatch.setenv("STRAND_SPLICE_MODEL", "test-model")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    rec = {"cmds": [], "requests": [], "headers": [], "reply": "x",
           "selection": "highlighted M3 bolt", "probes": [], "paths": [],
           "matches": [{"name": "M3 bolt"}]}

    monkeypatch.setattr(capture.shutil, "which", lambda n: f"/usr/bin/{n}")

    def fake_run(cmd, **kw):
        rec["cmds"].append(cmd)
        out = rec["selection"] if cmd[0] == "wl-paste" else ""
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    def handler(request):
        rec["paths"].append(request.url.path)
        if request.url.path == "/v1/memory/probe":
            rec["probes"].append(json.loads(request.content))
            return httpx.Response(200, json={"matches": rec["matches"], "count": len(rec["matches"])})
        rec["requests"].append(json.loads(request.content))
        rec["headers"].append(request.headers)
        return httpx.Response(200, json={"choices": [{"message": {"content": rec["reply"]}}]})

    monkeypatch.setattr(
        cli, "StrandClient",
        lambda config: StrandClient(config, transport=httpx.MockTransport(handler)),
    )
    # Pretend stdout is not a TTY so `auto` resolves to notify.
    monkeypatch.setattr(surface.sys.stdout, "isatty", lambda: False, raising=False)
    return rec


def run(argv):
    return cli.main(argv, splices={"react": Splice()})


def notifications(rec):
    return [c for c in rec["cmds"] if c[0] == "notify-send"]


def test_selection_capture_sends_snippet(env, capsys):
    env["reply"] = "This is the M3 bolt from your bracket project; it's the wrong length."
    assert run(["--surface", "notify", "react", "--selection"]) == 0
    assert ["wl-paste", "--primary", "--no-newline"] in env["cmds"]
    msgs = env["requests"][0]["messages"]
    assert msgs[0] == {"role": "system", "content": SYSTEM_PROMPT}
    assert "highlighted M3 bolt" in msgs[-1]["content"]
    assert env["requests"][0]["stream"] is False


def test_react_sends_distill_false(env):
    assert run(["--surface", "notify", "react", "--selection"]) == 0
    assert env["headers"][0]["x-strand-distill"] == "false"


def test_default_input_is_primary_selection(env):
    assert run(["--surface", "notify", "react"]) == 0
    assert ["wl-paste", "--primary", "--no-newline"] in env["cmds"]


def test_clipboard_and_text_inputs(env):
    run(["--surface", "notify", "react", "--clipboard"])
    assert ["wl-paste", "--no-newline"] in env["cmds"]
    run(["--surface", "notify", "react", "--text", "hello there"])
    assert "hello there" in env["requests"][-1]["messages"][-1]["content"]


def test_no_signal_suppresses_notification(env, capsys):
    env["reply"] = NO_SIGNAL
    assert run(["--surface", "notify", "react", "--selection"]) == 0
    assert notifications(env) == []
    assert capsys.readouterr().out == ""


def test_no_signal_with_surrounding_whitespace_suppressed(env):
    env["reply"] = f"  {NO_SIGNAL}\n"
    run(["--surface", "notify", "react", "--selection"])
    assert notifications(env) == []


def test_no_signal_json_still_returns_clean_result(env, capsys):
    env["reply"] = NO_SIGNAL
    assert run(["--json", "react", "--selection"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["text"] == NO_SIGNAL
    assert payload["signal"] is False
    assert notifications(env) == []


def test_no_signal_stdout_prints(env, capsys):
    env["reply"] = NO_SIGNAL
    assert run(["--surface", "stdout", "react", "--selection"]) == 0
    assert capsys.readouterr().out.strip() == NO_SIGNAL


def test_positive_match_sends_notification(env, capsys):
    env["reply"] = "Contradicts your note that the bracket uses M4 bolts."
    assert run(["--surface", "notify", "react", "--selection"]) == 0
    notes = notifications(env)
    assert len(notes) == 1
    assert notes[0][-1] == env["reply"]
    assert capsys.readouterr().out == ""


def test_no_quiet_flag_notifies_on_no_signal(env):
    env["reply"] = NO_SIGNAL
    run(["--surface", "notify", "react", "--selection", "--no-quiet-if-irrelevant"])
    assert len(notifications(env)) == 1


def test_dry_run_does_not_call_strand(env, capsys):
    assert run(["--dry-run", "--surface", "stdout", "react", "--selection"]) == 0
    assert env["requests"] == []
    out = capsys.readouterr().out
    assert "dry-run" in out and "highlighted M3 bolt" in out


def test_empty_selection_is_input_error(env, monkeypatch, capsys):
    monkeypatch.setattr(
        subprocess, "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="none"),
    )
    assert run(["--surface", "notify", "react", "--selection"]) == 1
    assert "Input error" in capsys.readouterr().err
    assert env["requests"] == []


def test_trailing_flags_and_model_override(env):
    assert run(["react", "--selection", "--surface", "stdout", "--model", "other"]) == 0
    assert env["requests"][0]["model"] == "other"


def test_default_model_sent(env):
    assert run(["--surface", "stdout", "react", "--selection"]) == 0
    assert env["requests"][0]["model"] == "test-model"


def completions(rec):
    return [p for p in rec["paths"] if p == "/v1/chat/completions"]


def test_probe_called_before_completion(env):
    assert run(["--surface", "stdout", "react", "--text", "M3 bolts"]) == 0
    assert env["paths"] == ["/v1/memory/probe", "/v1/chat/completions"]
    assert env["probes"] == [{"query": "M3 bolts", "limit": 5}]


def test_empty_probe_short_circuits(env, capsys):
    env["matches"] = []
    assert run(["--json", "react", "--selection"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["text"] == NO_SIGNAL
    assert payload["signal"] is False
    assert payload["probed"] is True and payload["matched_entities"] == 0
    assert completions(env) == [] and env["requests"] == []


def test_empty_probe_quiet_notification_suppressed(env):
    env["matches"] = []
    assert run(["--surface", "notify", "react", "--selection"]) == 0
    assert notifications(env) == [] and completions(env) == []


def test_empty_probe_no_quiet_flag_notifies(env):
    env["matches"] = []
    run(["--surface", "notify", "react", "--selection", "--no-quiet-if-irrelevant"])
    assert len(notifications(env)) == 1 and completions(env) == []


def test_empty_probe_stdout_prints_no_signal(env, capsys):
    env["matches"] = []
    assert run(["--surface", "stdout", "react", "--selection"]) == 0
    assert capsys.readouterr().out.strip() == NO_SIGNAL


def test_matched_probe_proceeds_with_metadata(env, capsys):
    env["matches"] = [{"name": "a"}, {"name": "b"}]
    env["reply"] = "Contradicts your M4 note."
    assert run(["--json", "react", "--selection"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["signal"] is True
    assert payload["probed"] is True and payload["matched_entities"] == 2
    assert len(completions(env)) == 1
    assert env["headers"][0]["x-strand-distill"] == "false"


def test_no_probe_flag_skips_probe(env):
    env["matches"] = []
    assert run(["--surface", "stdout", "react", "--selection", "--no-probe"]) == 0
    assert env["paths"] == ["/v1/chat/completions"] and env["probes"] == []


def test_dry_run_does_not_probe(env):
    assert run(["--dry-run", "--surface", "stdout", "react", "--selection"]) == 0
    assert env["paths"] == []


def test_no_model_omits_model_field(env, monkeypatch):
    monkeypatch.delenv("STRAND_SPLICE_MODEL")
    assert run(["--surface", "stdout", "react", "--selection"]) == 0
    assert "model" not in env["requests"][0]


def test_no_signal_toast_flag_emits_normal_urgency_toast(env, capsys):
    env["matches"] = []
    assert run(["--surface", "notify", "react", "--selection", "--no-signal-toast"]) == 0
    notes = notifications(env)
    assert len(notes) == 1
    cmd = notes[0]
    assert cmd[-1] == "No connection in memory"
    assert cmd[cmd.index("-u") + 1] == "normal"
    assert cmd[cmd.index("-t") + 1] == "1200" and "--transient" in cmd
    assert completions(env) == [] and capsys.readouterr().out == ""


def test_no_signal_toast_after_completion_no_signal(env):
    env["reply"] = NO_SIGNAL
    run(["--surface", "notify", "react", "--selection", "--no-signal-toast"])
    notes = notifications(env)
    assert len(notes) == 1 and notes[0][-1] == "No connection in memory"


def test_no_signal_toast_from_config(env, tmp_path):
    cfg = tmp_path / ".config" / "strand-splice"
    cfg.mkdir(parents=True)
    (cfg / "config.json").write_text(json.dumps({"react": {"no_signal_toast": True}}))
    env["matches"] = []
    run(["--surface", "notify", "react", "--selection"])
    assert notifications(env)[0][-1] == "No connection in memory"


def test_no_signal_toast_default_is_silent(env):
    env["matches"] = []
    run(["--surface", "notify", "react", "--selection"])
    assert notifications(env) == []


def test_no_signal_toast_not_on_stdout_or_json(env, capsys):
    env["matches"] = []
    run(["--surface", "stdout", "react", "--selection", "--no-signal-toast"])
    assert capsys.readouterr().out.strip() == NO_SIGNAL and notifications(env) == []
    run(["--json", "react", "--selection", "--no-signal-toast"])
    assert json.loads(capsys.readouterr().out)["text"] == NO_SIGNAL


def test_react_clamps_selection(env, monkeypatch):
    env["selection"] = "z" * 9000 + "\n\n\n\n\nend"
    run(["--surface", "stdout", "react", "--selection"])
    assert len(env["probes"][0]["query"]) == 4000
