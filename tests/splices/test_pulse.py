"""Offline tests for the `pulse` splice (all subprocesses, HTTP and disk probes mocked)."""

import json
import subprocess
from collections import namedtuple

import httpx
import pytest

from strand_splice import cli
from strand_splice.core import surface
from strand_splice.core.strand_client import StrandClient
from strand_splice.core import host as collectors
from strand_splice.splices.pulse import Splice


Usage = namedtuple("Usage", "total used free")
MEMINFO = "MemTotal:       16000000 kB\nMemFree:         1000000 kB\nMemAvailable:    4000000 kB\n"
SYSTEMCTL = (
    "foo.service loaded failed failed Foo daemon\n"
    "\u25cf bar.service loaded failed failed Bar\n"
)
PODMAN = json.dumps([
    {"Names": ["web"], "Image": "nginx", "State": "running", "Status": "Up 1 hour"},
    {"Names": ["db"], "Image": "pg", "State": "exited", "Status": "Exited (1) 2 hours ago"},
])
NVIDIA = "RTX 4090, 12, 2048, 24564\n"
GIT = "## main...origin/main [ahead 2, behind 1]\n M a.py\n?? b.py\n"
BASELINE = {"intent", "input_source", "signal", "matched_entities", "matches", "snippet"}
EXTRA = {"sections", "compact", "probed", "resources", "services", "containers",
         "workspace", "anomalies"}
ALL_TOOLS = {"systemctl", "podman", "docker", "nvidia-smi", "git"}


class Host:
    """Fake subprocess/which environment."""

    def __init__(self):
        self.tools = set(ALL_TOOLS)
        self.outputs = {
            "systemctl": SYSTEMCTL, "podman": PODMAN, "docker": PODMAN,
            "nvidia-smi": NVIDIA, "git": GIT,
        }
        self.codes: dict[str, int] = {}
        self.calls: list[list[str]] = []

    def which(self, name):
        return f"/usr/bin/{name}" if name in self.tools else None

    def run(self, argv, **kw):
        self.calls.append(list(argv))
        assert kw.get("timeout") == 3
        tool = argv[0]
        if tool == "git" and argv[1] == "rev-parse":
            return subprocess.CompletedProcess(argv, 0, "/work/proj\n", "")
        return subprocess.CompletedProcess(
            argv, self.codes.get(tool, 0), self.outputs.get(tool, ""), ""
        )


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("STRAND_SOCKET_PATH", raising=False)
    monkeypatch.chdir(tmp_path)
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(MEMINFO)
    monkeypatch.setattr(collectors, "MEMINFO_PATH", str(meminfo))
    monkeypatch.setattr(collectors.shutil, "disk_usage", lambda p: Usage(100 * 1024**3, 50 * 1024**3, 50 * 1024**3))
    monkeypatch.setattr(collectors.platform, "node", lambda: "box")
    monkeypatch.setattr(collectors.os, "cpu_count", lambda: 8)
    h = Host()
    monkeypatch.setattr(collectors.shutil, "which", h.which)
    monkeypatch.setattr(collectors.subprocess, "run", h.run)
    h.requests = []
    h.entities = {}

    def handler(request):
        h.requests.append(request)
        if request.url.path == "/v1/memory/probe":
            q = json.loads(request.content)["query"]
            return httpx.Response(200, json={"matches": h.entities.get(q, []), "count": 0})
        return httpx.Response(500, json={})

    monkeypatch.setattr(
        cli, "StrandClient",
        lambda config: StrandClient(config, transport=httpx.MockTransport(handler)),
    )
    return h


def json_run(argv, capsys):
    code = cli.main(["--json", *argv], splices={"pulse": Splice()})
    return code, json.loads(capsys.readouterr().out)


def test_autodiscovered_and_metadata():
    found = cli.discover_splices()
    assert "pulse" in found
    assert found["pulse"].intent == "read"


def test_help(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["pulse", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for flag in ("--services", "--containers", "--resources", "--git", "--compact", "--probe"):
        assert flag in out
    assert "--clipboard" not in out


def test_full_collection(host, capsys):
    code, out = json_run(["pulse"], capsys)
    assert code == 0
    d = out
    assert BASELINE | EXTRA <= set(d)
    assert d["intent"] == "read" and d["input_source"] == "none" and d["signal"] is True
    assert d["sections"] == ["resources", "services", "containers", "workspace"]
    assert d["compact"] is False and d["probed"] is False and d["matches"] == []
    res = d["resources"]
    assert res["hostname"] == "box" and res["cpu_count"] == 8
    assert res["memory"]["total_bytes"] == 16000000 * 1024
    assert res["memory"]["used_bytes"] == 12000000 * 1024
    assert res["disks"][0]["path"] == "/" and res["disks"][0]["percent_used"] == 50.0
    assert res["gpus"] == [{"name": "RTX 4090", "utilization_percent": 12,
                            "memory_used_mb": 2048, "memory_total_mb": 24564}]
    assert [u["unit"] for u in d["services"]["failed"]] == ["foo.service", "bar.service"]
    assert d["containers"]["engine"] == "podman"
    assert [c["name"] for c in d["containers"]["running"]] == ["web"]
    assert [c["name"] for c in d["containers"]["exited"]] == ["db"]
    ws = d["workspace"]
    assert (ws["repo"], ws["branch"], ws["ahead"], ws["behind"]) == ("proj", "main", 2, 1)
    assert (ws["changed"], ws["untracked"], ws["dirty"]) == (1, 1, True)
    assert d["anomalies"] == [
        "failed unit: foo.service", "failed unit: bar.service",
        "exited container: db (Exited (1) 2 hours ago)",
    ]
    assert ["systemctl", "--user", "--failed", "--no-legend", "--plain"] in host.calls
    assert ["podman", "ps", "-a", "--format", "json"] in host.calls
    assert ["git", "-c", "core.fsmonitor=false", "status", "--porcelain=v1", "-b"] in host.calls
    assert host.requests == []
    for needle in ("Resources:", "Services:", "Containers:", "Workspace:", "Anomalies:", "foo.service"):
        assert needle in out["text"]


@pytest.mark.parametrize("flag,section", [
    ("--services", "services"), ("--containers", "containers"),
    ("--resources", "resources"), ("--git", "workspace"),
])
def test_section_filters(host, capsys, flag, section):
    code, out = json_run(["pulse", flag], capsys)
    d = out
    assert code == 0 and d["sections"] == [section]
    for s in ("resources", "services", "containers", "workspace"):
        assert (d[s] is not None) == (s == section)


def test_multiple_filters_keep_canonical_order(host, capsys):
    _, out = json_run(["pulse", "--git", "--services"], capsys)
    assert out["sections"] == ["services", "workspace"]
    assert [c[0] for c in host.calls if c[0] == "podman"] == []


def test_compact_is_one_line_per_section(host, capsys):
    _, out = json_run(["pulse", "--compact"], capsys)
    assert out["compact"] is True
    lines = out["text"].splitlines()
    assert [ln.split(":")[0] for ln in lines] == [
        "Resources", "Services", "Containers", "Workspace", "Anomalies"]


def test_global_flags_before_and_after(host, capsys):
    splices = {"pulse": Splice()}
    assert cli.main(["--json", "--surface", "stdout", "pulse", "--git"], splices=splices) == 0
    before = json.loads(capsys.readouterr().out)
    assert cli.main(["pulse", "--git", "--json", "--surface", "stdout"], splices=splices) == 0
    after = json.loads(capsys.readouterr().out)
    assert before == after


def test_text_on_stdout(host, capsys):
    assert cli.main(["--surface", "stdout", "pulse", "--services"], splices={"pulse": Splice()}) == 0
    assert "foo.service" in capsys.readouterr().out


def test_dry_run_runs_nothing(host, capsys):
    code, out = json_run(["--dry-run", "pulse", "--compact", "--probe", "--git"], capsys)
    d = out
    assert code == 0 and out["text"].startswith("[dry-run] would collect host pulse (")
    assert d["signal"] is False and d["matches"] == [] and d["matched_entities"] == 0
    assert BASELINE | EXTRA <= set(d) and d["input_source"] == "none"
    assert d["sections"] == ["workspace"] and d["probed"] is False
    assert host.calls == [] and host.requests == []


def test_missing_tools_degrade_gracefully(host, capsys):
    host.tools = set()
    code, out = json_run(["pulse"], capsys)
    d = out
    assert code == 0
    assert d["services"]["available"] is False and d["services"]["failed"] == []
    assert d["containers"]["available"] is False
    assert d["workspace"]["available"] is False
    assert d["resources"]["available"] is True and d["resources"]["gpus"] is None
    assert d["anomalies"] == [] and d["signal"] is True
    assert host.calls == []
    assert "unavailable" in out["text"]


def test_nonzero_exit_and_garbage_degrade(host, capsys):
    host.codes = {"systemctl": 1, "podman": 125, "docker": 1, "nvidia-smi": 9, "git": 128}
    code, out = json_run(["pulse"], capsys)
    d = out
    assert code == 0
    assert not d["services"]["available"] and not d["containers"]["available"]
    assert not d["workspace"]["available"] and d["resources"]["gpus"] is None


def test_malformed_output_is_tolerated(host, capsys):
    host.outputs.update({
        "podman": "not json", "docker": '{"Names": "api", "State": "Exited"}\n{oops',
        "nvidia-smi": "garbage\na, b, c, d\n", "systemctl": "x\n", "git": "",
    })
    code, out = json_run(["pulse"], capsys)
    d = out
    assert code == 0
    assert d["containers"]["available"] is False
    assert d["resources"]["gpus"] == []
    assert d["services"] == {"available": True, "reason": None, "failed": []}
    assert d["workspace"]["available"] is True and d["workspace"]["dirty"] is False


def test_docker_used_when_podman_missing_with_json_lines(host, capsys):
    host.tools.discard("podman")
    host.outputs["docker"] = '{"Names": "api", "State": "Exited", "Status": "Exited (0)"}\n'
    _, out = json_run(["pulse", "--containers"], capsys)
    c = out["containers"]
    assert c["engine"] == "docker" and [x["name"] for x in c["exited"]] == ["api"]


def test_timeout_and_oserror_are_tolerated(host, monkeypatch, capsys):
    def boom(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 3)

    monkeypatch.setattr(collectors.subprocess, "run", boom)
    code, out = json_run(["pulse"], capsys)
    assert code == 0 and out["services"]["available"] is False

    def nope(argv, **kw):
        raise FileNotFoundError(argv[0])

    monkeypatch.setattr(collectors.subprocess, "run", nope)
    assert json_run(["pulse"], capsys)[0] == 0


def test_missing_meminfo_and_high_disk(host, monkeypatch, capsys):
    monkeypatch.setattr(collectors, "MEMINFO_PATH", "/nonexistent/meminfo")
    monkeypatch.setattr(collectors.shutil, "disk_usage", lambda p: Usage(100, 95, 5))
    _, out = json_run(["pulse", "--resources"], capsys)
    d = out
    assert d["resources"]["memory"] is None
    assert "disk / 95% used" in d["anomalies"]


def test_probe_populates_matches_without_chat(host, capsys):
    host.entities = {
        "foo.service": [{"id": 7, "name": "Foo", "archetype": "system", "score": 0.9,
                         "summary": "Foo daemon"}],
        "proj": [{"id": 7, "name": "Foo", "archetype": "system", "score": 0.5},
                 {"id": 8, "name": "Proj", "archetype": "project", "score": 0.7}],
    }
    code, out = json_run(["pulse", "--probe"], capsys)
    d = out
    assert code == 0 and d["probed"] is True and d["signal"] is True
    assert [m["name"] for m in d["matches"]] == ["Foo", "Proj"] and d["matched_entities"] == 2
    assert "Memory:" in out["text"]
    paths = {r.url.path for r in host.requests}
    assert paths == {"/v1/memory/probe"}
    queries = [json.loads(r.content)["query"] for r in host.requests]
    assert queries == ["box", "foo.service", "bar.service", "db", "web", "proj"]
    assert all("x-strand-allow-private" not in r.headers for r in host.requests)


def test_no_probe_by_default(host, capsys):
    json_run(["pulse"], capsys)
    assert host.requests == []


def _fake_stat(devs):
    real = collectors.os.stat

    def stat(path, *a, **kw):
        if str(path) in devs:
            return type("St", (), {"st_dev": devs[str(path)]})()
        return real(path, *a, **kw)
    return stat


def test_shared_pool_disk_is_deduplicated(host, monkeypatch, tmp_path, capsys):
    # Btrfs-style subvolumes: st_dev differs, but (total, used) are identical.
    monkeypatch.setattr(collectors.os, "stat", _fake_stat({"/": 1, str(tmp_path): 2}))
    _, out = json_run(["pulse", "--resources"], capsys)
    assert [d["path"] for d in out["resources"]["disks"]] == ["/"]


def test_distinct_disk_is_kept(host, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(collectors.os, "stat", _fake_stat({"/": 1, str(tmp_path): 2}))
    sizes = {"/": Usage(100, 50, 50)}
    monkeypatch.setattr(
        collectors.shutil, "disk_usage", lambda p: sizes.get(p, Usage(200, 10, 190))
    )
    _, out = json_run(["pulse", "--resources"], capsys)
    assert [d["path"] for d in out["resources"]["disks"]] == ["/", str(tmp_path)]


def test_same_st_dev_is_not_duplicated(host, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(collectors.os, "stat", _fake_stat({"/": 1, str(tmp_path): 1}))
    monkeypatch.setattr(collectors.shutil, "disk_usage", lambda p: Usage(200, 10, 190))
    _, out = json_run(["pulse", "--resources"], capsys)
    assert [d["path"] for d in out["resources"]["disks"]] == ["/"]


def test_systemd_hex_escapes_are_unescaped(host, capsys):
    host.outputs["systemctl"] = (
        "app-imsettings\\x2dstart@autostart.service loaded failed failed IM settings\n"
    )
    host.entities = {"app-imsettings-start@autostart.service": [
        {"id": 3, "name": "IM", "archetype": "system", "score": 0.8}]}
    _, out = json_run(["pulse", "--services", "--probe"], capsys)
    unit = "app-imsettings-start@autostart.service"
    assert [u["unit"] for u in out["services"]["failed"]] == [unit]
    assert out["anomalies"] == [f"failed unit: {unit}"]
    assert unit in out["text"] and "\\x2d" not in out["text"]
    assert [json.loads(r.content)["query"] for r in host.requests] == [unit]
    assert out["matched_entities"] == 1


def test_unescape_unit_helper():
    assert collectors.unescape_unit("a\\x2db\\x2Fc\\xZZ") == "a-b/c\\xZZ"
    assert collectors.unescape_unit("plain.service") == "plain.service"
