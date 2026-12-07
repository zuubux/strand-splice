"""Offline tests for `StrandBridge` and the `strand` QML window (offscreen, all I/O mocked)."""

import json
import os
import subprocess
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from strand_splice.core import SpliceOutcome, TriageReport  # noqa: E402
from strand_splice.core.contract import SpliceResult  # noqa: E402
from strand_splice.core.strand_client import GraphStats, StrandUnreachableError  # noqa: E402
from strand_splice.ui import bridge as bridge_mod  # noqa: E402
from strand_splice.ui.bridge import StrandBridge  # noqa: E402

MAIN_THREAD = threading.main_thread()


class FakeClient:
    healthy = True
    stats = GraphStats(entities=3, edges=2, episodes=5, by_archetype={"system": 3})
    threads: list = []

    def __init__(self, config=None, **kw):
        pass

    def health(self):
        type(self).threads.append(threading.current_thread())
        return type(self).healthy

    def graph_stats(self):
        return type(self).stats


@pytest.fixture
def fake_client(monkeypatch):
    FakeClient.healthy = True
    FakeClient.threads = []
    FakeClient.stats = GraphStats(entities=3, edges=2, episodes=5, by_archetype={"system": 3})
    monkeypatch.setattr(bridge_mod, "StrandClient", FakeClient)
    return FakeClient


def ok(name, **data):
    return SpliceOutcome(name, True, SpliceResult(text=f"{name} text", data=data))


class FakeOrchestrator:
    calls: list = []
    brief_outcome = None
    report = None
    gather_result = None
    threads: list = []

    def run(self, name, argv=(), *, ctx=None):
        type(self).threads.append(threading.current_thread())
        type(self).calls.append(("run", name, list(argv)))
        return type(self).brief_outcome

    def triage_host(self, *, synthesize=False, days=7.0, ctx=None):
        type(self).threads.append(threading.current_thread())
        type(self).calls.append(("triage", synthesize))
        return type(self).report

    def gather(self, calls, *, ctx=None, max_workers=4):
        type(self).threads.append(threading.current_thread())
        type(self).calls.append(("gather", [(k, n, list(a)) for k, n, a in calls]))
        return type(self).gather_result


@pytest.fixture
def orch(monkeypatch):
    FakeOrchestrator.calls = []
    FakeOrchestrator.threads = []
    monkeypatch.setattr(bridge_mod, "SpliceOrchestrator", FakeOrchestrator)
    return FakeOrchestrator


MATCH = {"name": "nginx", "archetype": "service", "summary": "Web server", "confidence": 0.9,
         "edges": [{"relation": "runs_on"}, {"relation": "uses"}]}
EPISODE = {"timestamp": "2026-03-04T10:15:00Z", "narrative": "Restarted nginx.",
           "entities": [{"name": "nginx"}]}


# ---- health & stats -----------------------------------------------------------------
def test_refresh_status_connected(home, qapp, pump, fake_client):
    b = StrandBridge()
    seen = []
    b.statusChanged.connect(lambda: seen.append(b.connected))
    b.refreshStatus()
    assert b.refreshing is True  # returns immediately, worker still pending
    pump(b)
    assert (b.connected, b.statusText) == (True, "Connected")
    assert (b.entities, b.edges, b.episodes) == (3, 2, 5)
    assert b.byArchetype == {"system": 3}
    assert b.refreshing is False and seen == [True]
    assert all(t is not MAIN_THREAD for t in fake_client.threads)  # never on the Qt thread


def test_refresh_status_unreachable(home, qapp, pump, fake_client):
    b = StrandBridge()
    b.refreshStatus()
    pump(b)
    assert b.connected is True
    fake_client.healthy = False
    b.refreshStatus()
    pump(b)
    assert (b.connected, b.statusText) == (False, "Offline")
    assert (b.entities, b.edges, b.episodes) == (0, 0, 0)
    assert b.byArchetype == {}
    assert "unreachable" in b.message


def test_refresh_status_worker_exception_is_offline(home, qapp, pump, monkeypatch, fake_client):
    def boom(self):
        raise StrandUnreachableError("nope")

    monkeypatch.setattr(FakeClient, "health", boom)
    b = StrandBridge()
    b.refreshStatus()
    pump(b)
    assert b.connected is False and "nope" in b.message


def test_stats_failure_keeps_connected(home, qapp, pump, monkeypatch, fake_client):
    def bad(self):
        raise RuntimeError("stats broke")

    monkeypatch.setattr(FakeClient, "graph_stats", bad)
    b = StrandBridge()
    b.refreshStatus()
    pump(b)
    assert b.connected is True and "stats broke" in b.message


# ---- splice switchboard ---------------------------------------------------------------
def test_refresh_splices_lists_discovered(home, qapp):
    b = StrandBridge()
    b.refreshSplices()
    rows = {s["name"]: s for s in b.splices}
    assert {"brief", "dossier", "pulse", "recall", "react", "browse"} <= set(rows)
    assert list(rows) == sorted(rows)
    for row in rows.values():
        assert row["intent"] in ("read", "write")
        assert row["enabled"] is True
        assert set(row) == {"name", "intent", "description", "enabled"}
    assert rows["dossier"]["description"]
    for name in ("brief", "browse", "dossier", "pulse", "react", "recall"):
        row = rows[name]
        assert name == name.lower() and name.isidentifier()
        assert 45 <= len(row["description"]) <= 75, name
        assert "--" not in row["description"], name


def test_active_counter_tracks_enabled_splices(home, qapp):
    b = StrandBridge()
    assert (b.spliceCount, b.activeCount, b.activeSummary) == (0, 0, "0 active")
    b.refreshSplices()
    total = b.spliceCount
    assert total >= 6 and b.activeCount == total and b.activeSummary == f"{total} active"
    b.toggleSplice("react", False)
    assert b.activeCount == total - 1
    assert b.activeSummary == f"{total - 1} of {total} active"
    b.toggleSplice("react", True)
    assert b.activeSummary == f"{total} active"


def test_toggle_splice_persists_and_refreshes(home, qapp):
    b = StrandBridge()
    changed = []
    b.splicesChanged.connect(lambda: changed.append(1))
    b.refreshSplices()
    b.toggleSplice("react", False)
    cfg = home / ".config" / "strand-splice" / "config.json"
    assert json.loads(cfg.read_text())["disabled_splices"] == ["react"]
    assert {s["name"]: s["enabled"] for s in b.splices}["react"] is False
    assert len(changed) == 2
    b.toggleSplice("react", True)
    assert json.loads(cfg.read_text())["disabled_splices"] == []
    assert {s["name"]: s["enabled"] for s in b.splices}["react"] is True


def test_toggle_splice_error_surfaces_message(home, qapp):
    b = StrandBridge()
    b.toggleSplice("  ", False)
    assert "Could not update" in b.message
    assert not (home / ".config" / "strand-splice" / "config.json").exists()


# ---- situational actions ----------------------------------------------------------------
def test_run_brief_publishes_structured_cards(home, qapp, pump, orch):
    orch.brief_outcome = ok(
        "brief", llm_used=False, anomalies=["disk / 95% used"],
        stats={"entities": 3, "edges": 2, "episodes": 5},
        recent_episodes=[EPISODE],
        host={"resources": {"available": True, "hostname": "box", "os": "linux", "cpu_count": 8},
              "services": {"available": True, "failed": [{"unit": "foo.service"}]},
              "containers": {"available": False}, "workspace": {"available": False}},
    )
    b = StrandBridge()
    states = []
    b.busyChanged.connect(lambda: states.append(b.busy))
    b.runBrief(True)
    assert b.busy is True and "brief" in b.busyLabel.lower()
    pump(b)
    assert orch.calls == [("run", "brief", ["--no-llm"])]  # --no-llm is a splice flag
    assert b.busy is False and states[0] is True and states[-1] is False
    assert b.feedKind == "brief"
    r = b.briefResult
    assert r["ok"] is True and r["noLlm"] is True and r["llmUsed"] is False
    assert r["text"] == "brief text"
    assert r["stats"] == {"entities": 3, "edges": 2, "episodes": 5}
    assert r["anomalies"] == ["disk / 95% used"]
    assert [c["section"] for c in r["hostCards"]] == ["resources", "services"]
    assert r["hostCards"][1]["alert"] is True and "foo.service" in r["hostCards"][1]["detail"]
    assert r["episodeCards"] == [{"timestamp": "2026-03-04T10:15:00Z",
                                  "narrative": "Restarted nginx.", "entities": ["nginx"]}]
    assert all(t is not MAIN_THREAD for t in orch.threads)


def test_run_brief_with_llm_passes_no_flags(home, qapp, pump, orch):
    orch.brief_outcome = ok("brief", llm_used=True)
    b = StrandBridge()
    b.runBrief(False)
    pump(b)
    assert orch.calls == [("run", "brief", [])]
    assert b.briefResult["llmUsed"] is True


def test_run_brief_failure_becomes_error_card(home, qapp, pump, orch):
    orch.brief_outcome = SpliceOutcome("brief", False, None, "Splice 'brief' is disabled",
                                       "splice_disabled")
    b = StrandBridge()
    b.runBrief(False)
    pump(b)
    assert b.briefResult == {"ok": False, "error": "Splice 'brief' is disabled"}
    assert "disabled" in b.message


def test_worker_exception_is_reported(home, qapp, pump, orch):
    orch.brief_outcome = None  # summarize_brief(None) raises inside the worker
    b = StrandBridge()
    b.runBrief(False)
    pump(b)
    assert b.briefResult["ok"] is False and b.busy is False


def test_run_host_triage_publishes_pulse_and_investigations(home, qapp, pump, orch):
    pulse = ok("pulse", anomalies=["foo.service failed"], services={"available": True,
               "failed": [{"unit": "foo.service"}]})
    inv = {"foo.service": {
        "dossier": ok("dossier", matches=[MATCH]),
        "recall": ok("recall", matches=[EPISODE]),
    }}
    orch.report = TriageReport(ok=True, anomalies=("foo.service failed",),
                               targets=("foo.service",), pulse=pulse, investigations=inv,
                               summary="Restart foo.", llm_used=True)
    b = StrandBridge()
    b.runHostTriage(True)
    pump(b)
    assert orch.calls == [("triage", True)]
    assert b.feedKind == "triage"
    r = b.triageResult
    assert r["ok"] and not r["clean"] and r["llmUsed"] and r["summary"] == "Restart foo."
    assert r["anomalies"] == ["foo.service failed"] and r["targets"] == ["foo.service"]
    (item,) = r["investigations"]
    assert item["target"] == "foo.service" and item["errors"] == []
    assert item["dossier"][0]["name"] == "nginx" and item["dossier"][0]["edgeCount"] == 2
    assert item["dossier"][0]["relations"] == ["runs_on", "uses"]
    assert item["recall"][0]["narrative"] == "Restarted nginx."


def test_run_host_triage_clean_and_failed(home, qapp, pump, orch):
    orch.report = TriageReport(ok=True, pulse=ok("pulse"))
    b = StrandBridge()
    b.runHostTriage(False)
    pump(b)
    assert b.triageResult["clean"] is True and b.triageResult["investigations"] == []
    orch.report = TriageReport(ok=False, pulse=SpliceOutcome("pulse", False, None, "no probes",
                                                              "unexpected_error"))
    b.runHostTriage(False)
    pump(b)
    assert b.triageResult == {"ok": False, "error": "no probes"}


def test_quick_lookup_runs_dossier_and_recall(home, qapp, pump, orch):
    orch.gather_result = {"dossier": ok("dossier", matches=[MATCH]),
                          "recall": ok("recall", matches=[EPISODE])}
    b = StrandBridge()
    b.quickLookup("  nginx ")
    assert "nginx" in b.busyLabel
    pump(b)
    ((kind, specs),) = orch.calls
    assert kind == "gather"
    assert [(k, n) for k, n, _ in specs] == [("dossier", "dossier"), ("recall", "recall")]
    assert "--text=nginx" in specs[0][2] and "--query=nginx" in specs[1][2]
    r = b.lookupResult
    assert b.feedKind == "lookup" and r["ok"] and r["query"] == "nginx"
    assert r["entities"][0]["name"] == "nginx" and r["episodes"][0]["entities"] == ["nginx"]


def test_quick_lookup_partial_and_total_failure(home, qapp, pump, orch):
    bad = SpliceOutcome("recall", False, None, "unreachable", "strand_unreachable")
    orch.gather_result = {"dossier": ok("dossier", matches=[MATCH]), "recall": bad}
    b = StrandBridge()
    b.quickLookup("nginx")
    pump(b)
    assert b.lookupResult["ok"] is True and b.lookupResult["errors"] == ["unreachable"]
    orch.gather_result = {"dossier": SpliceOutcome("dossier", False, None, "down", "x"),
                          "recall": bad}
    b.quickLookup("nginx")
    pump(b)
    assert b.lookupResult["ok"] is False and b.lookupResult["entities"] == []


def test_quick_lookup_blank_does_nothing(home, qapp, orch):
    b = StrandBridge()
    b.quickLookup("   ")
    assert orch.calls == [] and b.busy is False and "Enter" in b.message


def test_stale_results_are_dropped(home, qapp, pump, orch):
    gate = threading.Event()
    first = ok("dossier", matches=[{"name": "old"}])
    second = ok("dossier", matches=[{"name": "new"}])
    answers = [{"dossier": first}, {"dossier": second}]

    def gather(self, calls, **kw):
        mine = answers.pop(0)
        if mine is first:
            gate.wait(2)
        return mine

    orch.gather = gather
    b = StrandBridge()
    b.quickLookup("old")
    b.quickLookup("new")
    gate.set()
    pump(b)
    assert b.lookupResult["query"] == "new"
    assert b.lookupResult["entities"][0]["name"] == "new"


# ---- workbench hand-off ---------------------------------------------------------------------
def test_open_workbench_launches_detached(home, qapp, monkeypatch):
    seen = {}

    def popen(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw

    monkeypatch.setattr(subprocess, "Popen", popen)
    b = StrandBridge()
    b.openWorkbench()
    assert seen["cmd"] == ["strand-workbench"]
    assert seen["kw"]["start_new_session"] is True
    assert "Opened" in b.message


def test_open_workbench_missing_binary(home, qapp, monkeypatch):
    def popen(cmd, **kw):
        raise FileNotFoundError(cmd[0])

    monkeypatch.setattr(subprocess, "Popen", popen)
    b = StrandBridge()
    b.openWorkbench()
    assert "strand-workbench" in b.message and "PATH" in b.message


def test_open_workbench_os_error(home, qapp, monkeypatch):
    def popen(cmd, **kw):
        raise PermissionError("denied")

    monkeypatch.setattr(subprocess, "Popen", popen)
    b = StrandBridge()
    b.openWorkbench()
    assert "denied" in b.message


def test_shutdown_stops_delivery(home, qapp, pump, fake_client):
    b = StrandBridge()
    b.shutdown()
    b.refreshStatus()
    assert b.refreshing is False and b.idle


# ---- isolation / entry point -------------------------------------------------------------------
def test_bridge_sources_respect_black_box_boundary():
    import pathlib

    ui = pathlib.Path(bridge_mod.__file__).parent
    for path in ui.glob("*.py"):
        src = path.read_text()
        assert "import strand\n" not in src and "from strand " not in src, path
        assert "memory.db" not in src and ".config/strand/" not in src, path


def test_main_prints_install_hint_without_pyside(monkeypatch, capsys):
    import importlib.util

    from strand_splice.ui import app

    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: None)
    assert app.main(["strand"]) == 1
    err = capsys.readouterr().err
    assert "strand-splice[ui]" in err and "PySide6" in err


# ---- QML ------------------------------------------------------------------------------------------
def _load(bridge):
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler

    from strand_splice.ui.app import create_engine

    messages = []
    previous = qInstallMessageHandler(lambda mode, ctx, msg: messages.append((mode, msg)))
    try:
        engine = create_engine(bridge)
    finally:
        qInstallMessageHandler(previous)
    problems = [m for mode, m in messages if mode != QtMsgType.QtDebugMsg]
    return engine, problems


def test_qml_loads_without_errors(home, qapp, pump, fake_client, orch):
    from PySide6.QtCore import QObject

    b = StrandBridge()
    engine, problems = _load(b)
    assert problems == []
    (win,) = engine.rootObjects()
    assert win.property("title") == "Strand"
    assert (win.property("width"), win.property("height")) == (760, 720)
    pump(b)  # Component.onCompleted refreshes status + splices
    assert b.connected is True
    assert len(b.splices) >= 6
    label = win.findChild(QObject, "statusLabel")
    assert label.property("text") == "Strand Core: Connected"
    badge = win.findChild(QObject, "activeBadge")
    assert badge.property("label") == f"{b.spliceCount} active"
    engine.deleteLater()


def test_qml_renders_feed_states(home, qapp, pump, fake_client, orch):
    from PySide6.QtCore import QObject

    orch.brief_outcome = ok("brief", llm_used=False, stats={"entities": 1}, recent_episodes=[EPISODE],
                            host={"services": {"available": True, "failed": []}})
    orch.gather_result = {"dossier": ok("dossier", matches=[MATCH]),
                          "recall": ok("recall", matches=[EPISODE])}
    orch.report = TriageReport(ok=True, anomalies=("x",), targets=("x",), pulse=ok("pulse"),
                               investigations={"x": {"dossier": ok("dossier", matches=[MATCH]),
                                                     "recall": ok("recall", matches=[])}})
    b = StrandBridge()
    engine, problems = _load(b)
    assert problems == []
    pump(b)
    for action in (lambda: b.runBrief(True), lambda: b.runHostTriage(False),
                   lambda: b.quickLookup("nginx")):
        action()
        pump(b)
    qapp.processEvents()
    (win,) = engine.rootObjects()
    grid = win.findChild(QObject, "spliceGrid")
    assert grid is not None
    assert grid.property("columns") == 2  # 760px wide window
    repeater = win.findChild(QObject, "spliceRepeater")
    assert repeater.property("count") == b.spliceCount >= 6
    assert win.findChild(QObject, "activeBadge") is not None
    engine.deleteLater()


def test_qml_offline_state(home, qapp, pump, fake_client, orch):
    from PySide6.QtCore import QObject

    fake_client.healthy = False
    b = StrandBridge()
    engine, problems = _load(b)
    assert problems == []
    pump(b)
    (win,) = engine.rootObjects()
    assert win.findChild(QObject, "statusLabel").property("text") == "Strand Core: Offline"
    engine.deleteLater()
