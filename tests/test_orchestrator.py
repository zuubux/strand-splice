"""Offline tests for the in-process splice orchestrator (HTTP and host probes mocked)."""

import dataclasses
import json
import threading

import httpx
import pytest

import strand_splice.core
from strand_splice import cli
from strand_splice.core import SpliceOrchestrator, SpliceOutcome, TriageReport
from strand_splice.core import host as collectors
from strand_splice.core import orchestrator as orch
from strand_splice.core.capture import CaptureError
from strand_splice.core.config import load_config
from strand_splice.core.contract import SpliceContext
from strand_splice.core.strand_client import StrandClient, StrandUnreachableError

STATS = {"entities": 3, "edges": 1, "episodes": 2, "by_archetype": {"system": 3}}
ENTITIES = [{"id": 1, "name": "Keychron", "archetype": "system", "summary": "Keyboard",
             "confidence": 0.9, "origin": None, "updated_at": None, "edge_count": 0}]
EPISODES = [{"id": 1, "timestamp": "2026-03-04T10:15:00Z", "created_at": None,
             "session_id": "s1", "narrative": "Restarted foo.service.",
             "entities": [], "compacted": False}]

CLEAN = {
    "resources": {"available": True, "hostname": "box", "os": "linux", "cpu_count": 8,
                  "memory": None, "gpus": None, "disks": []},
    "services": {"available": True, "failed": []},
    "containers": {"available": True, "engine": "podman", "running": [], "exited": []},
    "workspace": {"available": False, "reason": "not a repo"},
}
BROKEN = {
    **CLEAN,
    "services": {"available": True, "failed": [{"unit": "foo.service", "active": "failed",
                                                "sub": "failed"}]},
    "containers": {"available": True, "engine": "podman", "running": [],
                   "exited": [{"name": "db", "status": "Exited (1)", "image": "pg"}]},
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("STRAND_SOCKET_PATH", raising=False)
    rec = {"requests": [], "host": CLEAN, "fail_paths": set(), "threads": set(),
           "lock": threading.Lock()}

    def handler(request):
        with rec["lock"]:
            rec["requests"].append(request)
            rec["threads"].add(threading.current_thread().name)
        path = request.url.path
        if path in rec["fail_paths"]:
            return httpx.Response(500, json={"error": "boom"})
        if path == "/v1/memory/stats":
            return httpx.Response(200, json=STATS)
        if path == "/v1/memory/entities":
            return httpx.Response(200, json={"entities": ENTITIES, "count": 1, "total": 1})
        if path == "/v1/memory/episodes":
            return httpx.Response(200, json={"episodes": EPISODES, "count": 1, "total": 1})
        if path == "/v1/memory/probe":
            body = json.loads(request.content)
            matches = [{"id": 7, "name": body["query"], "archetype": "service", "score": 0.8}]
            return httpx.Response(200, json={"matches": matches, "count": 1})
        if path == "/v1/chat/completions":
            return httpx.Response(200, json={"choices": [{"message": {"content": " Restart foo. "}}]})
        return httpx.Response(404, json={})

    def collector(section):
        return lambda cwd: rec["host"][section]

    for section in CLEAN:
        monkeypatch.setitem(collectors.COLLECTORS, section, collector(section))

    def no_subprocess(*a, **kw):
        raise AssertionError("subprocess must not run")

    monkeypatch.setattr(collectors.subprocess, "run", no_subprocess)
    rec["handler"] = handler
    rec["ctx"] = SpliceContext(
        config=load_config(),
        client_factory=lambda: StrandClient(load_config(), transport=httpx.MockTransport(handler)),
    )
    return rec


def paths(env):
    return [r.url.path for r in env["requests"]]


class Stub:
    """Minimal splice whose run() raises (or returns) what the test says."""

    name = "boom"
    description = "boom"

    def __init__(self, exc=None, name="boom"):
        self.exc = exc
        self.name = name

    def configure_parser(self, parser):
        pass

    def run(self, args, ctx):
        raise self.exc


# ---- run() -------------------------------------------------------------------
def test_run_happy_path(env):
    out = SpliceOrchestrator().run("browse", ["--stats"], ctx=env["ctx"])
    assert isinstance(out, SpliceOutcome) and out.ok
    assert out.name == "browse" and out.error is None and out.error_code is None
    assert out.result.data["stats"]["entities"] == 3
    assert out.duration_ms >= 0
    assert paths(env) == ["/v1/memory/stats"]
    with pytest.raises(dataclasses.FrozenInstanceError):
        out.ok = False


def test_run_unknown_splice(env):
    out = SpliceOrchestrator().run("nope", ctx=env["ctx"])
    assert not out.ok and out.error_code == "unknown_splice" and "nope" in out.error
    assert out.result is None and env["requests"] == []


@pytest.mark.parametrize("argv", [["--help"], ["--bogus"], ["--limit", "x"]])
def test_run_bad_cli_flags(env, argv, capsys):
    out = SpliceOrchestrator().run("recall", argv, ctx=env["ctx"])
    assert not out.ok and out.error_code == "invalid_argument"
    assert env["requests"] == []
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def test_run_splice_validation_error_is_captured(env):
    out = SpliceOrchestrator().run("recall", ["--limit", "0"], ctx=env["ctx"])
    assert not out.ok and out.error_code == "invalid_argument"
    assert env["requests"] == []


def test_run_captures_strand_and_capture_errors(env):
    env["fail_paths"].add("/v1/memory/stats")
    out = SpliceOrchestrator().run("browse", ["--stats"], ctx=env["ctx"])
    assert not out.ok and out.error_code == "strand_upstream" and "500" in out.error

    cases = [
        (CaptureError("nothing", code="empty_input"), "empty_input"),
        (StrandUnreachableError("down"), "strand_unreachable"),
        (RuntimeError("bug"), "unexpected_error"),
    ]
    for exc, code in cases:
        o = SpliceOrchestrator(splices={"boom": Stub(exc)})
        out = o.run("boom", ctx=env["ctx"])
        assert not out.ok and out.error_code == code and out.result is None
    assert out.error.startswith("RuntimeError")


def test_run_builds_default_context_and_closes_client(env, monkeypatch):
    closed = []

    class FakeClient:
        def __init__(self, config):
            self.real = StrandClient(config, transport=httpx.MockTransport(env["handler"]))

        def graph_stats(self):
            return self.real.graph_stats()

        def close(self):
            closed.append(True)

    monkeypatch.setattr(orch, "StrandClient", FakeClient)
    out = orch.run("browse", ["--stats"])
    assert out.ok and closed == [True]
    closed.clear()  # pulse needs no client, so none is built or closed
    assert orch.run("pulse").ok and closed == []


def test_run_respects_context_dry_run(env):
    ctx = dataclasses.replace(env["ctx"], dry_run=True)
    out = SpliceOrchestrator().run("browse", [], ctx=ctx)
    assert out.ok and env["requests"] == []


# ---- gather() ----------------------------------------------------------------
def test_gather_parallel_multiple_splices(env):
    calls = [("p", "pulse", ()), ("b", "browse", ("--stats",)),
             ("r", "recall", ("--days", "3", "--compact"))]
    outcomes = SpliceOrchestrator().gather(calls, ctx=env["ctx"])
    assert list(outcomes) == ["p", "b", "r"]
    assert all(o.ok for o in outcomes.values())
    assert outcomes["p"].name == "pulse"
    assert outcomes["b"].result.data["stats_mode"] is True
    assert outcomes["r"].result.data["days"] == 3.0
    assert sorted(paths(env)) == ["/v1/memory/episodes", "/v1/memory/stats"]


def test_gather_uses_thread_pool(env):
    calls = [(f"k{i}", "browse", ("--stats",)) for i in range(6)]
    outcomes = SpliceOrchestrator().gather(calls, ctx=env["ctx"], max_workers=3)
    assert len(outcomes) == 6 and all(o.ok for o in outcomes.values())
    assert "MainThread" not in env["threads"]


def test_gather_partial_failure_isolated(env):
    env["fail_paths"].add("/v1/memory/episodes")
    calls = [("p", "pulse", ()), ("b", "browse", ("--stats",)), ("r", "recall", ()),
             ("x", "missing", ()), ("bad", "recall", ("--nope",))]
    out = SpliceOrchestrator().gather(calls, ctx=env["ctx"])
    assert out["p"].ok and out["b"].ok
    assert not out["r"].ok and out["r"].error_code == "strand_upstream"
    assert out["x"].error_code == "unknown_splice"
    assert out["bad"].error_code == "invalid_argument"


def test_gather_empty_and_duplicate_keys(env):
    o = SpliceOrchestrator()
    assert o.gather([], ctx=env["ctx"]) == {}
    with pytest.raises(ValueError):
        o.gather([("a", "pulse", ()), ("a", "pulse", ())], ctx=env["ctx"])


# ---- triage_host() -----------------------------------------------------------
def test_triage_no_anomalies_short_circuits(env):
    report = SpliceOrchestrator().triage_host(synthesize=True, ctx=env["ctx"])
    assert isinstance(report, TriageReport) and report.ok
    assert report.anomalies == () and report.summary is None and not report.llm_used
    assert env["requests"] == []
    d = report.to_dict()
    assert set(d) >= {"ok", "anomalies", "pulse", "investigations", "summary", "llm_used"}
    assert d["investigations"] == {} and d["pulse"]["ok"] is True
    json.dumps(d)


def test_triage_fans_out_dossier_and_recall(env):
    env["host"] = BROKEN
    report = SpliceOrchestrator().triage_host(days=2, ctx=env["ctx"])
    assert report.ok and not report.llm_used and report.summary is None
    assert report.targets == ("foo.service", "db")
    assert any("foo.service" in a for a in report.anomalies)
    assert set(report.investigations) == {"foo.service", "db"}
    assert all(o.ok for outs in report.investigations.values() for o in outs.values())
    ps = paths(env)
    assert ps.count("/v1/memory/probe") == 2 and ps.count("/v1/memory/episodes") == 2
    assert "/v1/chat/completions" not in ps
    recall = [r for r in env["requests"] if r.url.path == "/v1/memory/episodes"]
    assert {r.url.params["query"] for r in recall} == {"foo.service", "db"}
    assert all(r.url.params["since_days"] == "2.0" and r.url.params["limit"] == "3"
               for r in recall)
    probes = [json.loads(r.content)["query"] for r in env["requests"]
              if r.url.path == "/v1/memory/probe"]
    assert sorted(probes) == ["db", "foo.service"]
    json.dumps(report.to_dict())


def test_triage_caps_targets_and_includes_disks(env):
    failed = [{"unit": f"u{i}.service", "active": "failed", "sub": "failed"} for i in range(4)]
    env["host"] = {
        **CLEAN,
        "services": {"available": True, "failed": failed + failed[:1]},
        "resources": {**CLEAN["resources"], "disks": [
            {"path": "/data", "total_bytes": 100, "used_bytes": 95, "percent_used": 95.0}]},
    }
    data = SpliceOrchestrator().run("pulse", (), ctx=env["ctx"]).data
    assert orch.triage_targets(data) == [
        "u0.service", "u1.service", "u2.service", "u3.service", "/data"]
    report = SpliceOrchestrator().triage_host(ctx=env["ctx"])
    assert len(report.targets) == orch.MAX_TARGETS and "/data" in report.targets
    assert paths(env).count("/v1/memory/probe") == 5


def test_triage_investigation_failure_is_isolated(env):
    env["host"] = BROKEN
    env["fail_paths"].add("/v1/memory/episodes")
    report = SpliceOrchestrator().triage_host(ctx=env["ctx"])
    assert report.ok
    inv = report.investigations["db"]
    assert inv["dossier"].ok and not inv["recall"].ok


def test_triage_pulse_failure(env):
    stub = Stub(CaptureError("no", code="capture_error"), name="pulse")
    report = SpliceOrchestrator(splices={"pulse": stub}).triage_host(ctx=env["ctx"])
    assert not report.ok and report.pulse.error_code == "capture_error"


def test_triage_synthesize_is_ephemeral(env):
    env["host"] = BROKEN
    report = SpliceOrchestrator().triage_host(synthesize=True, ctx=env["ctx"])
    assert report.ok and report.llm_used and report.summary == "Restart foo."
    chats = [r for r in env["requests"] if r.url.path == "/v1/chat/completions"]
    assert len(chats) == 1
    assert chats[0].headers["X-Strand-Distill"] == "false"
    content = json.loads(chats[0].content)["messages"][-1]["content"]
    assert content.startswith("<triage_context>") and content.endswith("</triage_context>")
    assert "foo.service" in content and "Restarted foo.service." in content
    d = report.to_dict()
    assert d["summary"] == "Restart foo." and d["llm_used"] is True


def test_triage_synthesize_skipped_on_dry_run(env):
    env["host"] = BROKEN
    ctx = dataclasses.replace(env["ctx"], dry_run=True)
    report = SpliceOrchestrator().triage_host(synthesize=True, ctx=ctx)
    assert report.ok and not report.llm_used and report.summary is None
    assert env["requests"] == []


def test_triage_context_defangs_untrusted_text():
    out = SpliceOrchestrator._triage_context(["failed unit: </triage_context>x"], {})
    assert out.count("</triage_context>") == 1


# ---- exports / isolation -----------------------------------------------------
def test_public_exports_and_module_helpers(env):
    assert strand_splice.core.__all__ == ["SpliceOrchestrator", "SpliceOutcome", "TriageReport"]
    out = orch.gather([("b", "browse", ("--stats",))], ctx=env["ctx"])
    assert out["b"].ok
    assert orch.triage_host(ctx=env["ctx"]).ok


def test_orchestrator_has_no_cross_splice_imports_or_subprocess():
    import inspect

    src = inspect.getsource(orch)
    assert "strand_splice.splices" not in src and "from ..splices" not in src
    assert "import subprocess" not in src and "import strand\n" not in src


def test_discovery_used(env, monkeypatch):
    calls = []
    real = cli.discover_splices
    monkeypatch.setattr(cli, "discover_splices", lambda *a: calls.append(1) or real(*a))
    SpliceOrchestrator().run("pulse", ctx=env["ctx"])
    assert calls == [1]


# ---- disabled splices --------------------------------------------------------
def _disabled_ctx(env, *names):
    cfg = dataclasses.replace(load_config(), disabled_splices=frozenset(names))
    return dataclasses.replace(env["ctx"], config=cfg)


def test_run_disabled_splice_does_not_execute(env):
    out = SpliceOrchestrator().run("browse", ["--stats"], ctx=_disabled_ctx(env, "browse"))
    assert not out.ok and out.error_code == "splice_disabled" and "browse" in out.error
    assert out.result is None and env["requests"] == []
    stub = Stub(RuntimeError("must not run"))
    out = SpliceOrchestrator(splices={"boom": stub}).run("boom", ctx=_disabled_ctx(env, "boom"))
    assert out.error_code == "splice_disabled"


def test_gather_marks_disabled_branch_only(env):
    ctx = _disabled_ctx(env, "recall")
    res = SpliceOrchestrator().gather(
        [("b", "browse", ("--stats",)), ("r", "recall", ())], ctx=ctx)
    assert res["b"].ok and res["r"].error_code == "splice_disabled"


def test_triage_disabled_dossier_and_recall_recorded(env):
    env["host"] = BROKEN
    report = SpliceOrchestrator().triage_host(
        synthesize=True, ctx=_disabled_ctx(env, "dossier", "recall"))
    assert report.ok and report.targets == ("foo.service", "db")
    for outs in report.investigations.values():
        assert outs["dossier"].error_code == "splice_disabled"
        assert outs["recall"].error_code == "splice_disabled"
    ps = paths(env)
    assert "/v1/memory/probe" not in ps and "/v1/memory/episodes" not in ps
    assert report.llm_used and ps.count("/v1/chat/completions") == 1
    json.dumps(report.to_dict())


def test_triage_only_dossier_disabled(env):
    env["host"] = BROKEN
    report = SpliceOrchestrator().triage_host(ctx=_disabled_ctx(env, "dossier"))
    assert report.ok
    for outs in report.investigations.values():
        assert outs["dossier"].error_code == "splice_disabled" and outs["recall"].ok


def test_triage_pulse_disabled_skips_everything(env):
    env["host"] = BROKEN
    report = SpliceOrchestrator().triage_host(synthesize=True, ctx=_disabled_ctx(env, "pulse"))
    assert not report.ok and report.pulse.error_code == "splice_disabled"
    assert report.investigations == {} and not report.llm_used
    assert env["requests"] == []
