"""Offline tests for `StrandClient.list_episodes`."""

import httpx
import pytest

from strand_splice.core import config as cfgmod
from strand_splice.core.strand_client import (
    EpisodeListing,
    StrandClient,
    StrandRequestError,
    StrandUnreachableError,
    StrandUpstreamError,
)

EPISODES = [
    {"id": 1, "timestamp": "2026-03-04T10:15:00Z", "created_at": "2026-03-04T10:16:00Z",
     "session_id": "sess-a", "narrative": "Debugged the\nKeychron firmware.",
     "entities": [{"id": 7, "name": "Keychron K2 Pro", "archetype": "system"},
                  {"id": "e2", "name": "Alice", "archetype": None}],
     "compacted": False},
    {"id": 2, "timestamp": None, "created_at": "2026-03-01T08:00:00Z",
     "session_id": None, "narrative": "Older note.", "entities": [], "compacted": True},
]


def make_cfg(**kw):
    base = dict(socket_path=None, tcp_url="http://127.0.0.1:8088", api_key=None, model=None)
    base.update(kw)
    return cfgmod.Config(**base)


def client_for(handler, **kw):
    return StrandClient(make_cfg(**kw), transport=httpx.MockTransport(handler))


def test_list_episodes_request_and_parsing():
    seen = {}

    def handler(request):
        seen["req"] = request
        return httpx.Response(200, json={"episodes": EPISODES, "count": 2, "total": 9})

    listing = client_for(handler, api_key="tok").list_episodes(
        query="firmware", entity="Alice", since_days=7, limit=5, offset=10
    )
    req = seen["req"]
    assert req.method == "GET" and req.url.path == "/v1/memory/episodes"
    assert dict(req.url.params) == {
        "limit": "5", "offset": "10", "query": "firmware", "entity": "Alice", "since_days": "7",
    }
    assert req.headers["authorization"] == "Bearer tok"
    assert "x-strand-allow-private" not in req.headers
    assert isinstance(listing, EpisodeListing) and (listing.count, listing.total) == (2, 9)
    first, second = listing.episodes
    assert first.to_dict() == EPISODES[0]
    assert second.timestamp is None and second.compacted is True and second.entities == ()
    assert listing.to_dict()["total"] == 9 and len(listing.to_dict()["episodes"]) == 2


def test_list_episodes_defaults_omit_filters_and_auth():
    seen = {}

    def handler(request):
        seen["req"] = request
        return httpx.Response(200, json={"episodes": [], "count": 0, "total": 0})

    client_for(handler).list_episodes()
    assert dict(seen["req"].url.params) == {"limit": "20", "offset": "0"}
    assert "authorization" not in seen["req"].headers


@pytest.mark.parametrize("payload", [
    {}, {"episodes": "nope"}, {"episodes": None, "count": "x", "total": -1},
])
def test_list_episodes_malformed_payload_is_empty(payload):
    listing = client_for(lambda r: httpx.Response(200, json=payload)).list_episodes()
    assert listing.episodes == () and (listing.count, listing.total) == (0, 0)


def test_list_episodes_defensive_fields_and_fallbacks():
    payload = {"episodes": [
        "junk", 5, None,
        {"id": True, "timestamp": 1700000000, "created_at": "  ", "session_id": 3,
         "narrative": 9, "compacted": "yes",
         "entities": ["x", {"id": [1], "name": None, "archetype": " "},
                      {"name": " Bob ", "archetype": "person"}]},
    ]}
    listing = client_for(lambda r: httpx.Response(200, json=payload)).list_episodes()
    (row,) = listing.episodes
    assert row.id is None and row.timestamp == "1700000000" and row.created_at is None
    assert row.session_id is None and row.narrative == "" and row.compacted is False
    assert [(e.id, e.name, e.archetype) for e in row.entities] == [
        (None, "", None), (None, "Bob", "person"),
    ]
    assert (listing.count, listing.total) == (1, 1)


def test_list_episodes_non_json_and_non_object_are_upstream_errors():
    with pytest.raises(StrandUpstreamError):
        client_for(lambda r: httpx.Response(200, content=b"not json")).list_episodes()
    with pytest.raises(StrandUpstreamError):
        client_for(lambda r: httpx.Response(200, json=[1])).list_episodes()


def test_list_episodes_http_and_connection_errors():
    with pytest.raises(StrandRequestError):
        client_for(lambda r: httpx.Response(401, text="no")).list_episodes()
    with pytest.raises(StrandUpstreamError):
        client_for(lambda r: httpx.Response(503, text="down")).list_episodes()

    def boom(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(StrandUnreachableError):
        client_for(boom).list_episodes()
