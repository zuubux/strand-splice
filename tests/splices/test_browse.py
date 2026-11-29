"""Offline tests for the `browse` splice and the client's entity/stats helpers."""

import argparse
import json

import httpx
import pytest

from strand_splice import cli
from strand_splice.core import config as cfgmod, surface
from strand_splice.core.contract import SpliceContext
from strand_splice.core.strand_client import (
    StrandClient,
    StrandRequestError,
    StrandUnreachableError,
    StrandUpstreamError,
)
from strand_splice.splices.browse import Splice

ENTITIES = [
    {"id": 1, "name": "Keychron K2 Pro", "archetype": "system", "summary": "Wireless\nkeyboard.",
     "confidence": 0.6, "origin": "chat", "updated_at": "2026-01-02T00:00:00Z", "edge_count": 2},
    {"id": "e2", "name": "Nic", "archetype": "person", "summary": None,
     "confidence": None, "origin": None, "updated_at": None, "edge_count": 1},
]
STATS = {"entities": 12, "edges": 30, "episodes": 4, "by_archetype": {"person": 3, "system": 9}}


def make_cfg(**kw):
    base = dict(socket_path=None, tcp_url="http://127.0.0.1:8088", api_key=None, model=None)
    base.update(kw)
    return cfgmod.Config(**base)


def client_for(handler, **kw):
    return StrandClient(make_cfg(**kw), transport=httpx.MockTransport(handler))


# ---- StrandClient.list_entities ----
def test_list_entities_request_and_normalisation():
    seen = {}

    def handler(request):
        seen["req"] = request
        return httpx.Response(200, json={"entities": ENTITIES, "count": 2, "total": 7})

    listing = client_for(handler, api_key="tok").list_entities(
        archetype="system", min_confidence=0.5, limit=5, offset=10, sort="name"
    )
    req = seen["req"]
    assert req.method == "GET" and req.url.path == "/v1/memory/entities"
    assert dict(req.url.params) == {
        "limit": "5", "offset": "10", "sort": "name",
        "archetype": "system", "min_confidence": "0.5",
    }
    assert req.headers["authorization"] == "Bearer tok"
    assert "x-strand-allow-private" not in req.headers
    assert (listing.count, listing.total) == (2, 7)
    first, second = listing.entities
    assert first.to_dict() == {
        "id": 1, "name": "Keychron K2 Pro", "archetype": "system", "summary": "Wireless\nkeyboard.",
        "confidence": 0.6, "origin": "chat", "updated_at": "2026-01-02T00:00:00Z", "edge_count": 2,
    }
    assert second.summary is None and second.confidence is None and second.edge_count == 1


def test_list_entities_defaults_omit_filters_and_auth():
    seen = {}

    def handler(request):
        seen["req"] = request
        return httpx.Response(200, json={"entities": [], "count": 0, "total": 0})

    client_for(handler).list_entities()
    assert dict(seen["req"].url.params) == {"limit": "20", "offset": "0", "sort": "updated"}
    assert "authorization" not in seen["req"].headers


@pytest.mark.parametrize("payload", [
    {}, {"entities": "nope"}, {"entities": None, "count": "x", "total": -1},
    {"entities": [1, None, "x", [], True], "count": True},
])
def test_list_entities_malformed_payload_is_empty(payload):
    listing = client_for(lambda r: httpx.Response(200, json=payload)).list_entities()
    assert listing.entities == () and listing.count == 0 and listing.total == 0


def test_list_entities_defensive_fields_and_count_fallbacks():
    raw = {"entities": [
        {"id": True, "name": 5, "archetype": "  ", "summary": 3, "confidence": float("nan"),
         "origin": [], "updated_at": 1700000000, "edge_count": "many"},
        "junk",
    ]}
    listing = client_for(
        lambda r: httpx.Response(200, content=json.dumps(raw).encode())  # emits bare NaN
    ).list_entities()
    (row,) = listing.entities
    assert row.id is None and row.name == "" and row.archetype is None and row.summary is None
    assert row.confidence is None and row.origin is None and row.edge_count == 0
    assert row.updated_at == "1700000000"
    assert (listing.count, listing.total) == (1, 1)


def test_list_entities_non_json_and_non_object_are_upstream_errors():
    with pytest.raises(StrandUpstreamError):
        client_for(lambda r: httpx.Response(200, content=b"not json")).list_entities()
    with pytest.raises(StrandUpstreamError):
        client_for(lambda r: httpx.Response(200, json=[1])).list_entities()


def test_list_entities_http_and_connection_errors():
    with pytest.raises(StrandRequestError):
        client_for(lambda r: httpx.Response(401, text="no")).list_entities()
    with pytest.raises(StrandUpstreamError):
        client_for(lambda r: httpx.Response(503, text="down")).list_entities()

    def boom(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(StrandUnreachableError):
        client_for(boom).list_entities()


# ---- StrandClient.graph_stats ----
def test_graph_stats_request_and_normalisation():
    seen = {}

    def handler(request):
        seen["req"] = request
        return httpx.Response(200, json=STATS)

    stats = client_for(handler, api_key="tok").graph_stats()
    req = seen["req"]
    assert req.method == "GET" and req.url.path == "/v1/memory/stats"
    assert req.headers["authorization"] == "Bearer tok"
    assert "x-strand-allow-private" not in req.headers
    assert stats.to_dict() == STATS


def test_graph_stats_malformed_values_default_to_zero():
    payload = {"entities": "x", "edges": -3, "episodes": True,
               "by_archetype": {"person": 2, "bad": "x", " ": 4, "neg": -1}}
    stats = client_for(lambda r: httpx.Response(200, json=payload)).graph_stats()
    assert (stats.entities, stats.edges, stats.episodes) == (0, 0, 0)
    assert stats.by_archetype == {"person": 2}
    assert client_for(lambda r: httpx.Response(200, json={"by_archetype": [1]})).graph_stats().by_archetype == {}


def test_graph_stats_errors():
    with pytest.raises(StrandRequestError):
        client_for(lambda r: httpx.Response(404, text="x")).graph_stats()
    with pytest.raises(StrandUpstreamError):
        client_for(lambda r: httpx.Response(500, text="x")).graph_stats()
    with pytest.raises(StrandUpstreamError):
        client_for(lambda r: httpx.Response(200, json="str")).graph_stats()

    def boom(request):
        raise httpx.ConnectTimeout("slow")

    with pytest.raises(StrandUnreachableError):
        client_for(boom).graph_stats()


# ---- browse splice ----
@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("STRAND_SOCKET_PATH", raising=False)
    rec = {"requests": [], "entities": list(ENTITIES), "total": None, "stats": dict(STATS)}

    def handler(request):
        rec["requests"].append(request)
        if request.url.path == "/v1/memory/entities":
            ents = rec["entities"]
            total = rec["total"] if rec["total"] is not None else len(ents)
            return httpx.Response(200, json={"entities": ents, "count": len(ents), "total": total})
        if request.url.path == "/v1/memory/stats":
            return httpx.Response(200, json=rec["stats"])
        return httpx.Response(500, json={})

    monkeypatch.setattr(
        cli, "StrandClient",
        lambda config: StrandClient(config, transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(surface.sys.stdout, "isatty", lambda: False, raising=False)
    return rec


def run(argv):
    return cli.main(argv, splices={"browse": Splice()})


def json_run(argv, capsys):
    code = run(["--json", *argv])
    return code, json.loads(capsys.readouterr().out)


BASELINE = {"intent", "input_source", "signal", "matched_entities", "matches", "snippet"}
EXTRA = {"total", "limit", "offset", "sort", "archetype", "min_confidence", "stats_mode", "stats"}


def test_autodiscovered_and_metadata():
    found = cli.discover_splices()
    assert "browse" in found
    assert found["browse"].intent == "read"


def test_help_has_no_input_flags(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["browse", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for flag in ("--archetype", "--min-confidence", "--limit", "--offset", "--sort", "--stats"):
        assert flag in out
    assert "--clipboard" not in out and "--selection" not in out


def test_listing_text_and_json(env, capsys):
    code, out = json_run(["browse"], capsys)
    assert code == 0 and out["ok"] is True
    assert out["text"] == (
        "Keychron K2 Pro [system] (conf 0.60, 2 edges) \u2014 Wireless keyboard.\n"
        "Nic [person] (1 edge)"
    )
    assert BASELINE <= set(out) and EXTRA <= set(out)
    assert out["intent"] == "read" and out["input_source"] == "none" and out["snippet"] == ""
    assert out["signal"] is True and out["matched_entities"] == 2
    assert out["matches"] == [
        {**ENTITIES[0], "summary": "Wireless\nkeyboard."},
        {**ENTITIES[1]},
    ]
    assert (out["total"], out["limit"], out["offset"], out["sort"]) == (2, 20, 0, "updated")
    assert out["archetype"] is None and out["min_confidence"] is None
    assert out["stats_mode"] is False and out["stats"] is None
    (req,) = env["requests"]
    assert req.method == "GET" and "x-strand-allow-private" not in req.headers
    assert not any(r.url.path == "/v1/chat/completions" for r in env["requests"])


def test_empty_listing(env, capsys):
    env["entities"] = []
    code, out = json_run(["browse"], capsys)
    assert code == 0
    assert out["text"] == "No entities in memory."
    assert out["signal"] is False and out["matched_entities"] == 0 and out["matches"] == []
    assert BASELINE <= set(out) and EXTRA <= set(out)


def test_filters_sort_and_pagination_are_forwarded(env, capsys):
    env["total"] = 50
    code, out = json_run(
        ["browse", "--archetype", "  System ", "--min-confidence", "0.5",
         "--limit", "2", "--offset", "4", "--sort", "confidence"], capsys,
    )
    assert code == 0
    params = dict(env["requests"][0].url.params)
    assert params == {"archetype": "system", "min_confidence": "0.5", "limit": "2",
                      "offset": "4", "sort": "confidence"}
    assert (out["total"], out["limit"], out["offset"], out["sort"]) == (50, 2, 4, "confidence")
    assert out["archetype"] == "system" and out["min_confidence"] == 0.5
    assert out["snippet"] == "archetype=system, min_confidence=0.5"
    assert out["text"].splitlines()[-1] == "Showing 5-6 of 50"


def test_stats_mode(env, capsys):
    code, out = json_run(["browse", "--stats"], capsys)
    assert code == 0
    assert [r.url.path for r in env["requests"]] == ["/v1/memory/stats"]
    assert out["text"] == (
        "Entities: 12, edges: 30, episodes: 4\nBy archetype: system 9, person 3"
    )
    assert out["stats_mode"] is True and out["stats"] == STATS
    assert out["signal"] is True and out["matches"] == [] and out["matched_entities"] == 0
    assert out["input_source"] == "none" and BASELINE <= set(out) and EXTRA <= set(out)


def test_stats_mode_empty_graph(env, capsys):
    env["stats"] = {"entities": 0, "edges": 0, "episodes": 0, "by_archetype": {}}
    code, out = json_run(["browse", "--stats"], capsys)
    assert code == 0 and out["signal"] is False
    assert out["text"] == "Entities: 0, edges: 0, episodes: 0"


def test_text_output_on_stdout(env, capsys):
    assert run(["--surface", "stdout", "browse", "--limit", "1"]) == 0
    assert "Keychron K2 Pro [system]" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [
    ["--archetype", "   "], ["--archetype", ""],
    ["--min-confidence", "1.5"], ["--min-confidence", "-0.1"],
    ["--min-confidence", "nan"], ["--min-confidence", "inf"],
    ["--limit", "0"], ["--limit", "101"], ["--offset", "-1"],
])
def test_invalid_arguments(env, capsys, argv):
    code, out = json_run(["browse", *argv], capsys)
    assert code == 1 and out["ok"] is False and out["error_code"] == "invalid_argument"
    assert env["requests"] == []


def test_boundary_values_are_accepted(env, capsys):
    for argv in (["--limit", "1"], ["--limit", "100"], ["--offset", "0"],
                 ["--min-confidence", "0"], ["--min-confidence", "1.0"]):
        code, _ = json_run(["browse", *argv], capsys)
        assert code == 0


def test_invalid_sort_is_usage_error(env):
    with pytest.raises(SystemExit) as exc:
        run(["browse", "--sort", "bogus"])
    assert exc.value.code == 2


def test_dry_run_listing_makes_no_requests(env, capsys):
    code, out = json_run(["--dry-run", "browse", "--archetype", "Person", "--limit", "3"], capsys)
    assert code == 0 and env["requests"] == []
    assert out["text"] == (
        "[dry-run] would list entities (limit=3, offset=0, sort=updated, archetype=person)"
    )
    assert out["signal"] is False and out["matches"] == [] and out["input_source"] == "none"
    assert BASELINE <= set(out) and EXTRA <= set(out)
    assert out["archetype"] == "person"


def test_dry_run_stats_makes_no_requests(env, capsys):
    code, out = json_run(["browse", "--stats", "--dry-run"], capsys)
    assert code == 0 and env["requests"] == []
    assert out["text"] == "[dry-run] would fetch graph stats"
    assert out["stats_mode"] is True and out["stats"] is None
    assert BASELINE <= set(out) and EXTRA <= set(out)


def test_not_quiet_and_needs_no_input(env):
    args = argparse.Namespace(
        archetype=None, min_confidence=None, limit=20, offset=0, sort="updated", stats=False
    )
    ctx = SpliceContext(
        config=make_cfg(),
        client_factory=lambda: StrandClient(
            make_cfg(),
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"entities": [], "count": 0, "total": 0})
            ),
        ),
    )
    assert Splice().run(args, ctx).quiet is False


def test_upstream_and_unreachable_errors(env, capsys, monkeypatch):
    monkeypatch.setattr(
        cli, "StrandClient",
        lambda config: StrandClient(
            config, transport=httpx.MockTransport(lambda r: httpx.Response(503, text="down"))
        ),
    )
    code, out = json_run(["browse"], capsys)
    assert code == 1 and out["error_code"] == "strand_upstream"

    def boom(request):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(
        cli, "StrandClient", lambda config: StrandClient(config, transport=httpx.MockTransport(boom))
    )
    code, out = json_run(["browse", "--stats"], capsys)
    assert code == 1 and out["error_code"] == "strand_unreachable"
