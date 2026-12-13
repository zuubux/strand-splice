"""Offline tests for the `brief` splice (HTTP and host collectors mocked)."""

import json

import httpx
import pytest

from strand_splice import cli
from strand_splice.core.strand_client import StrandClient
from strand_splice.splices.brief import Splice
from strand_splice.core import host as collectors

ENTITIES = [
    {"id": 1, "name": "Keychron K2 Pro", "archetype": "system", "summary": "Keyboard",
     "confidence": 0.9, "origin": None, "updated_at": None, "edge_count": 2},
    {"id": 2, "name": "Alice", "archetype": "person", "summary": None,
     "confidence": None, "origin": None, "updated_at": None, "edge_count": 0},
]
EPISODES = [
    {"id": 1, "timestamp": "2026-03-04T10:15:00Z", "created_at": None, "session_id": "s1",
     "narrative": "Debugged firmware.", "entities": [{"id": 1, "name": "Keychron K2 Pro",
                                                      "archetype": "system"}],
     "compacted": False},
]
STATS = {"entities": 12, "edges": 30, "episodes": 4, "by_archetype": {"person": 3, "system": 9}}
BASELINE = {"intent", "input_source", "signal", "matched_entities", "matches", "snippet"}
EXTRA = {"days", "episodes_limit", "entities_limit", "include_host", "llm_used", "compact",
         "stats", "recent_episodes", "host", "anomalies"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("STRAND_SOCKET_PATH", raising=False)
    rec = {"requests": [], "host_calls": [], "subprocess": []}

    def handler(request):
        rec["requests"].append(request)
        path = request.url.path
        if path == "/v1/memory/stats":
            return httpx.Response(200, json=STATS)
        if path == "/v1/memory/entities":
            return httpx.Response(200, json={"entities": ENTITIES, "count": 2, "total": 2})
        if path == "/v1/memory/episodes":
            return httpx.Response(200, json={"episodes": EPISODES, "count": 1, "total": 1})
        if path == "/v1/chat/completions":
            return httpx.Response(200, json={"choices": [{"message": {"content": " All nominal. "}}]})
        return httpx.Response(500, json={})

    monkeypatch.setattr(
        cli, "StrandClient",
        lambda config: StrandClient(config, transport=httpx.MockTransport(handler)),
    )

    def fake(section, data):
        def collect(cwd):
            rec["host_calls"].append(section)
            return data
        return collect

    host = {
        "resources": {"available": True, "hostname": "box", "os": "linux", "cpu_count": 8,
                      "memory": None, "gpus": None,
                      "disks": [{"path": "/", "total_bytes": 100, "used_bytes": 95,
                                 "percent_used": 95.0}]},
        "services": {"available": True, "failed": [{"unit": "foo.service", "active": "failed",
                                                    "sub": "failed"}]},
        "containers": {"available": False, "reason": "no engine"},
        "workspace": {"available": False, "reason": "not a repo"},
    }
    for section, data in host.items():
        monkeypatch.setitem(collectors.COLLECTORS, section, fake(section, data))

    def no_subprocess(*a, **kw):
        rec["subprocess"].append(a)
        raise AssertionError("subprocess must not run")

    monkeypatch.setattr(collectors.subprocess, "run", no_subprocess)
    return rec


def json_run(argv, capsys):
    code = cli.main(["--json", *argv], splices={"brief": Splice()})
    return code, json.loads(capsys.readouterr().out)


def paths(env):
    return [r.url.path for r in env["requests"]]


def test_autodiscovered_and_metadata():
    found = cli.discover_splices()
    assert "brief" in found
    assert found["brief"].intent == "read"


def test_help(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["brief", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for flag in ("--days", "--episodes", "--entities", "--no-host", "--no-llm", "--compact"):
        assert flag in out
    assert "--clipboard" not in out


def test_dry_run(env, capsys):
    code, d = json_run(["brief", "--dry-run"], capsys)
    assert code == 0
    assert d["text"].startswith("[dry-run] would synthesize situational brief (")
    assert d["signal"] is False and d["matches"] == [] and d["matched_entities"] == 0
    assert BASELINE | EXTRA <= set(d)
    assert d["input_source"] == "none"
    assert env["requests"] == [] and env["host_calls"] == [] and env["subprocess"] == []


@pytest.mark.parametrize("before", [True, False])
def test_global_flags_before_and_after(env, capsys, before):
    argv = ["--json", "--dry-run", "brief"] if before else ["brief", "--json", "--dry-run"]
    assert cli.main(argv, splices={"brief": Splice()}) == 0
    assert json.loads(capsys.readouterr().out)["text"].startswith("[dry-run]")
    assert env["requests"] == []


def test_full_synthesis(env, capsys):
    code, d = json_run(["brief", "--days", "3", "--episodes", "2", "--entities", "4"], capsys)
    assert code == 0
    assert d["text"] == "All nominal."
    assert BASELINE | EXTRA <= set(d)
    assert d["intent"] == "read" and d["input_source"] == "none" and d["signal"] is True
    assert d["matches"] == ENTITIES and d["matched_entities"] == 2
    assert (d["days"], d["episodes_limit"], d["entities_limit"]) == (3.0, 2, 4)
    assert d["include_host"] is True and d["llm_used"] is True and d["compact"] is False
    assert d["stats"] == STATS
    assert [e["id"] for e in d["recent_episodes"]] == [1]
    assert d["host"]["services"]["failed"][0]["unit"] == "foo.service"
    assert "failed unit: foo.service" in d["anomalies"]
    assert "disk / 95% used" in d["anomalies"]
    by_path = {r.url.path: r for r in env["requests"]}
    assert by_path["/v1/memory/entities"].url.params["limit"] == "4"
    assert by_path["/v1/memory/entities"].url.params["sort"] == "updated"
    assert by_path["/v1/memory/episodes"].url.params["limit"] == "2"
    assert float(by_path["/v1/memory/episodes"].url.params["since_days"]) == 3.0
    chat = by_path["/v1/chat/completions"]
    assert chat.headers["x-strand-distill"] == "false"
    payload = json.loads(chat.content)
    user = payload["messages"][-1]["content"]
    assert user.startswith("<situational_context>") and user.endswith("</situational_context>")
    assert "Keychron K2 Pro" in user and "foo.service" in user and "Debugged firmware." in user
    assert "12 entities" in user


def test_no_llm(env, capsys):
    code, d = json_run(["brief", "--no-llm"], capsys)
    assert code == 0
    assert "/v1/chat/completions" not in paths(env)
    assert d["llm_used"] is False and d["signal"] is True
    assert "Memory graph: 12 entities, 30 edges, 4 episodes" in d["text"]
    assert "Keychron K2 Pro [system] — Keyboard" in d["text"]
    assert "Debugged firmware." in d["text"]
    assert d["stats"] == STATS and len(d["recent_episodes"]) == 1
    assert d["anomalies"] and d["host"]["resources"]["hostname"] == "box"


def test_no_llm_compact_plain_text(env, capsys):
    assert cli.main(["brief", "--no-llm", "--compact"], splices={"brief": Splice()}) == 0
    out = capsys.readouterr().out
    assert "Active entities: Keychron K2 Pro; Alice" in out
    assert "/v1/chat/completions" not in paths(env)


def test_no_host(env, capsys):
    code, d = json_run(["brief", "--no-host"], capsys)
    assert code == 0
    assert env["host_calls"] == [] and env["subprocess"] == []
    assert d["include_host"] is False and d["host"] == {} and d["anomalies"] == []
    assert d["signal"] is True  # graph entities remain
    assert "Host:" not in json.loads(env["requests"][-1].content)["messages"][-1]["content"]


@pytest.mark.parametrize("flags", [
    ["--days", "0"], ["--days", "nan"], ["--days", "inf"], ["--days", "-1"],
    ["--episodes", "0"], ["--episodes", "21"], ["--entities", "0"], ["--entities", "50"],
])
def test_invalid_arguments(env, capsys, flags):
    code, d = json_run(["brief", *flags], capsys)
    assert code == 1 and d["ok"] is False and d["error_code"] == "invalid_argument"
    assert env["requests"] == []
