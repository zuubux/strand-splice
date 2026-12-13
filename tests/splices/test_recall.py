"""Offline tests for the `recall` splice."""

import argparse
import json

import httpx
import pytest

from strand_splice import cli
from strand_splice.core import config as cfgmod
from strand_splice.core.contract import SpliceContext
from strand_splice.core.strand_client import StrandClient
from strand_splice.splices.recall import Splice

EPISODES = [
    {"id": 1, "timestamp": "2026-03-04T10:15:00Z", "created_at": "2026-03-04T10:16:00Z",
     "session_id": "sess-a", "narrative": "Debugged the\nKeychron firmware.",
     "entities": [{"id": 7, "name": "Keychron K2 Pro", "archetype": "system"},
                  {"id": "e2", "name": "Alice", "archetype": None}],
     "compacted": False},
    {"id": 2, "timestamp": None, "created_at": "2026-03-01T08:00:00Z",
     "session_id": None, "narrative": "Older note.", "entities": [], "compacted": True},
]

BASELINE = {"intent", "input_source", "signal", "matched_entities", "matches", "snippet"}
EXTRA = {"total", "limit", "offset", "query", "entity", "days", "compact"}


def make_cfg(**kw):
    base = dict(socket_path=None, tcp_url="http://127.0.0.1:8088", api_key=None, model=None)
    base.update(kw)
    return cfgmod.Config(**base)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("STRAND_SOCKET_PATH", raising=False)
    rec = {"requests": [], "episodes": list(EPISODES), "total": None}

    def handler(request):
        rec["requests"].append(request)
        if request.url.path == "/v1/memory/episodes":
            eps = rec["episodes"]
            total = rec["total"] if rec["total"] is not None else len(eps)
            return httpx.Response(200, json={"episodes": eps, "count": len(eps), "total": total})
        return httpx.Response(500, json={})

    monkeypatch.setattr(
        cli, "StrandClient",
        lambda config: StrandClient(config, transport=httpx.MockTransport(handler)),
    )
    return rec


def run(argv):
    return cli.main(argv, splices={"recall": Splice()})


def json_run(argv, capsys):
    code = run(["--json", *argv])
    return code, json.loads(capsys.readouterr().out)


def test_autodiscovered_and_metadata():
    found = cli.discover_splices()
    assert "recall" in found
    assert found["recall"].name == "recall" and found["recall"].intent == "read"


def test_help_has_no_input_flags(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["recall", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for flag in ("--query", "--entity", "--days", "--limit", "--offset", "--compact"):
        assert flag in out
    assert "--clipboard" not in out and "--selection" not in out


def test_default_listing_text_and_json(env, capsys):
    code, out = json_run(["recall"], capsys)
    assert code == 0 and out["ok"] is True
    assert out["text"] == (
        "[2026-03-04 10:15] (sess-a) Keychron K2 Pro [system], Alice\n"
        "  Debugged the Keychron firmware.\n"
        "\n"
        "[2026-03-01 08:00]\n"
        "  Older note."
    )
    assert BASELINE <= set(out) and EXTRA <= set(out)
    assert out["intent"] == "read" and out["input_source"] == "none" and out["snippet"] == ""
    assert out["signal"] is True and out["matched_entities"] == 2
    assert out["matches"] == EPISODES
    assert (out["total"], out["limit"], out["offset"]) == (2, 20, 0)
    assert out["query"] is None and out["entity"] is None and out["days"] is None
    assert out["compact"] is False
    (req,) = env["requests"]
    assert req.method == "GET" and "x-strand-allow-private" not in req.headers


def test_empty_listing(env, capsys):
    env["episodes"] = []
    code, out = json_run(["recall"], capsys)
    assert code == 0
    assert out["text"] == "No matching episodes in memory."
    assert out["signal"] is False and out["matched_entities"] == 0 and out["matches"] == []
    assert BASELINE <= set(out) and EXTRA <= set(out)


def test_filters_and_pagination_are_forwarded(env, capsys):
    env["total"] = 50
    code, out = json_run(
        ["recall", "--query", "  firmware ", "--entity", " 7 ", "--days", "7",
         "--limit", "2", "--offset", "4"], capsys,
    )
    assert code == 0
    assert dict(env["requests"][0].url.params) == {
        "query": "firmware", "entity": "7", "since_days": "7.0", "limit": "2", "offset": "4",
    }
    assert (out["total"], out["limit"], out["offset"]) == (50, 2, 4)
    assert (out["query"], out["entity"], out["days"]) == ("firmware", "7", 7.0)
    assert out["snippet"] == "query=firmware, entity=7, days=7"
    assert out["text"].splitlines()[-1] == "Showing 5-6 of 50"


def test_compact_format(env, capsys):
    code, out = json_run(["recall", "--compact"], capsys)
    assert code == 0 and out["compact"] is True
    assert out["text"] == (
        "2026-03-04 \u2014 Debugged the Keychron firmware. (Keychron K2 Pro, Alice)\n"
        "2026-03-01 \u2014 Older note."
    )
    assert len(out["matches"]) == 2


def test_unparseable_time_falls_back_to_raw(env, capsys):
    env["episodes"] = [{"id": 1, "timestamp": "last tuesday", "narrative": "x"},
                       {"id": 2, "narrative": ""}]
    code, out = json_run(["recall"], capsys)
    assert code == 0
    assert out["text"] == "[last tuesday]\n  x\n\n[unknown time]\n  (no narrative)"


def test_dry_run_makes_no_calls(env, capsys):
    code, out = json_run(["--dry-run", "recall", "--query", "k", "--days", "3"], capsys)
    assert code == 0 and env["requests"] == []
    assert out["text"] == "[dry-run] would list episodes (limit=20, offset=0, query=k, days=3)"
    assert out["signal"] is False and out["matches"] == [] and out["matched_entities"] == 0
    assert BASELINE <= set(out) and EXTRA <= set(out)
    code, out = json_run(["--dry-run", "recall"], capsys)
    assert out["text"] == "[dry-run] would list episodes (limit=20, offset=0)"


def test_dry_run_direct_context():
    ns = argparse.Namespace(query=None, entity=None, days=None, limit=20, offset=0, compact=False)
    res = Splice().run(ns, SpliceContext(config=make_cfg(), dry_run=True))
    assert res.data["signal"] is False and res.quiet is False


def test_text_output_on_stdout(env, capsys):
    assert run(["--surface", "stdout", "recall", "--limit", "1"]) == 0
    assert "Keychron K2 Pro [system]" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [
    ["--query", "   "], ["--query", ""], ["--entity", "  "], ["--entity", ""],
    ["--days", "0"], ["--days", "-1"], ["--days", "nan"], ["--days", "inf"],
    ["--limit", "0"], ["--limit", "101"], ["--offset", "-1"],
])
def test_invalid_arguments(env, capsys, argv):
    code, out = json_run(["recall", *argv], capsys)
    assert code == 1 and out["ok"] is False and out["error_code"] == "invalid_argument"
    assert env["requests"] == []


def test_boundary_values_are_accepted(env, capsys):
    for limit in ("1", "100"):
        assert json_run(["recall", "--limit", limit], capsys)[0] == 0


def test_upstream_error_code(env, capsys, monkeypatch):
    monkeypatch.setattr(
        cli, "StrandClient",
        lambda config: StrandClient(
            config, transport=httpx.MockTransport(lambda r: httpx.Response(503, text="down"))
        ),
    )
    code, out = json_run(["recall"], capsys)
    assert code == 1 and out["error_code"] == "strand_upstream"
