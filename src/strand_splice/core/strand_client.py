"""HTTP client for the local Strand daemon (UDS first, TCP fallback).

Error types live in `errors`, wire dataclasses and parsers in `wire_models`; both are
re-exported here so `strand_splice.core.strand_client` stays the compatible import path.
"""

from __future__ import annotations

import os
import threading
import uuid
from typing import Any, Sequence

import httpx

from .config import Config
from .errors import (
    StrandError,
    StrandRequestError,
    StrandUnreachableError,
    StrandUpstreamError,
)
from .wire_models import (
    EntityListing,
    EntityRow,
    EpisodeEntity,
    EpisodeListing,
    EpisodeRow,
    GraphStats,
    ProbeEdge,
    ProbeMatch,
    _count,
    _endpoint,
    _id,
    _number,
    _parse_edge,
    _parse_entity,
    _parse_episode,
    _parse_episode_entity,
    _parse_match,
    _stamp,
    _text,
)

__all__ = [
    "BASE_URL",
    "EntityListing",
    "EntityRow",
    "EpisodeEntity",
    "EpisodeListing",
    "EpisodeRow",
    "GraphStats",
    "ProbeEdge",
    "ProbeMatch",
    "StrandClient",
    "StrandError",
    "StrandRequestError",
    "StrandUnreachableError",
    "StrandUpstreamError",
    "new_session_id",
    "_count",
    "_endpoint",
    "_id",
    "_number",
    "_parse_edge",
    "_parse_entity",
    "_parse_episode",
    "_parse_episode_entity",
    "_parse_match",
    "_stamp",
    "_text",
]

BASE_URL = "http://strand"


def new_session_id() -> str:
    return f"splice-{uuid.uuid4().hex}"


class StrandClient:
    """Thread-safe client. One long-lived `httpx.Client` per target (UDS first, then
    TCP) is shared by all requests, so a finished request never closes a transport
    that sibling threads are still using. Call `close()` when done."""

    def __init__(
        self,
        config: Config,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._config = config
        # (base_url, transport) targets tried in order on connection failure.
        self._targets: list[tuple[str, httpx.BaseTransport | None]]
        if transport is not None:
            self._targets = [(BASE_URL, transport)]
        else:
            self._targets = []
            if config.socket_path:
                self._targets.append((BASE_URL, httpx.HTTPTransport(uds=config.socket_path)))
            self._targets.append((config.tcp_url, None))
        self._uds_path = config.socket_path if transport is None else None
        self._clients: dict[int, httpx.Client] = {}
        self._lock = threading.Lock()

    def _client_for(self, index: int) -> httpx.Client:
        with self._lock:
            client = self._clients.get(index)
            if client is None:
                base_url, transport = self._targets[index]
                client = httpx.Client(
                    base_url=base_url, transport=transport, timeout=self._config.timeout
                )
                self._clients[index] = client
            return client

    def close(self) -> None:
        """Close every underlying client. Safe to call repeatedly; later requests
        transparently open fresh clients."""
        with self._lock:
            clients, self._clients = list(self._clients.values()), {}
        for client in clients:
            client.close()

    def __enter__(self) -> "StrandClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _headers(
        self, session_id: str | None = None, distill: bool | None = None
    ) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._config.api_key:
            headers["Authorization"] = f"Bearer {self._config.api_key}"
        if session_id:
            headers["X-Session-Id"] = session_id
        if distill is not None:
            headers["X-Strand-Distill"] = "true" if distill else "false"
        return headers

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Send one request. Only a *connection-level* failure (`httpx.ConnectError`,
        i.e. nothing was sent: refused connection or missing socket file) falls
        through to the next target. Timeouts and mid-request failures are never
        replayed on another transport, so a POST and its Bearer token are not
        re-sent after the daemon may already have received them."""
        last: Exception | None = None
        for index in range(len(self._targets)):
            if index == 0 and self._uds_path and not os.path.exists(self._uds_path):
                # Missing socket file == connection-level failure; skip without
                # opening a socket that httpcore would leak on a failed connect.
                last = httpx.ConnectError(f"socket not found: {self._uds_path}")
                continue
            try:
                return self._client_for(index).request(method, path, **kwargs)
            except httpx.ConnectError as exc:
                last = exc
            except (httpx.TransportError, OSError) as exc:
                raise StrandUnreachableError(
                    f"Strand request failed ({type(exc).__name__}: {exc}); not retried"
                ) from exc
        raise StrandUnreachableError(
            f"Cannot reach Strand daemon ({type(last).__name__}: {last}). Is it running?"
        ) from last

    @staticmethod
    def _raise_for_status(resp: httpx.Response) -> None:
        if resp.status_code >= 500:
            raise StrandUpstreamError(
                f"Strand/upstream error {resp.status_code}: {resp.text[:300]}"
            )
        if resp.status_code >= 400:
            raise StrandRequestError(
                f"Strand rejected request {resp.status_code}: {resp.text[:300]}"
            )

    def health(self) -> bool:
        """True if the daemon answers GET /health with a 2xx."""
        try:
            resp = self._request("GET", "/health", headers=self._headers())
        except StrandUnreachableError:
            return False
        return resp.is_success

    def complete(
        self,
        messages: Sequence[dict[str, str]],
        *,
        session_id: str | None = None,
        system_prompt: str | None = None,
        model: str | None = None,
        distill: bool | None = None,
    ) -> str:
        """Request a completion.

        ``distill`` controls Strand's background distillation into memory via
        ``X-Strand-Distill``: False = ephemeral (no memory writes), True = force
        on, None = omit the header and let Strand use its default.
        """
        msgs = list(messages)
        if system_prompt:
            msgs.insert(0, {"role": "system", "content": system_prompt})
        resolved = model or self._config.model
        payload: dict[str, Any] = {"messages": msgs, "stream": False}
        if resolved:
            # Only an explicit Splice override is sent; otherwise Strand applies
            # its own configured `model_default`.
            payload["model"] = resolved
        resp = self._request(
            "POST",
            "/v1/chat/completions",
            json=payload,
            headers=self._headers(session_id or new_session_id(), distill),
        )
        self._raise_for_status(resp)
        try:
            return resp.json()["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise StrandUpstreamError("Malformed completion response from Strand") from exc

    def probe(self, query: str, *, limit: int = 5) -> dict[str, Any]:
        """POST /v1/memory/probe: cheap memory lookup, no LLM call.

        Returns the decoded JSON object (e.g. ``{"matches": [...], "count": N}``). Never
        sends ``X-Strand-Allow-Private``.
        """
        resp = self._request(
            "POST",
            "/v1/memory/probe",
            json={"query": query, "limit": limit},
            headers=self._headers(),
        )
        self._raise_for_status(resp)
        try:
            data = resp.json()
        except ValueError as exc:
            raise StrandUpstreamError("Malformed probe response from Strand") from exc
        if not isinstance(data, dict):
            raise StrandUpstreamError("Malformed probe response from Strand")
        return data

    def probe_matches(self, query: str, *, limit: int = 5) -> list[ProbeMatch]:
        """`probe()` with the `matches` list normalised into `ProbeMatch`es.

        A missing or non-list `matches` yields `[]`; non-object items are dropped."""
        raw = self.probe(query, limit=limit).get("matches")
        if not isinstance(raw, list):
            return []
        return [m for m in map(_parse_match, raw) if m is not None]

    def _get_object(self, path: str, label: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """GET `path` and return the decoded JSON object. Never sends `X-Strand-Allow-Private`."""
        resp = self._request("GET", path, params=params, headers=self._headers())
        self._raise_for_status(resp)
        try:
            data = resp.json()
        except ValueError as exc:
            raise StrandUpstreamError(f"Malformed {label} response from Strand") from exc
        if not isinstance(data, dict):
            raise StrandUpstreamError(f"Malformed {label} response from Strand")
        return data

    def list_entities(
        self,
        *,
        archetype: str | None = None,
        min_confidence: float | None = None,
        limit: int = 20,
        offset: int = 0,
        sort: str = "updated",
    ) -> EntityListing:
        """GET /v1/memory/entities: read-only enumeration, no LLM call.

        A missing/non-list `entities` yields an empty page; non-object rows are dropped;
        a missing/invalid `count` falls back to the rows kept and `total` to `count`."""
        params: dict[str, Any] = {"limit": limit, "offset": offset, "sort": sort}
        if archetype is not None:
            params["archetype"] = archetype
        if min_confidence is not None:
            params["min_confidence"] = min_confidence
        data = self._get_object("/v1/memory/entities", "entities", params)
        raw = data.get("entities")
        rows = tuple(
            e for e in map(_parse_entity, raw if isinstance(raw, list) else []) if e is not None
        )
        count = _count(data.get("count"))
        count = len(rows) if count is None else count
        total = _count(data.get("total"))
        total = max(count, len(rows)) if total is None else total
        return EntityListing(entities=rows, count=count, total=total)

    def list_episodes(
        self,
        *,
        query: str | None = None,
        entity: str | None = None,
        since_days: float | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> EpisodeListing:
        """GET /v1/memory/episodes: read-only episodic/timeline search, no LLM call.

        Query params: `limit`, `offset`, plus `query`, `entity` and `since_days` when given.
        A missing/non-list `episodes` yields an empty page; non-object rows are dropped;
        a missing/invalid `count` falls back to the rows kept and `total` to `count`."""
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if query is not None:
            params["query"] = query
        if entity is not None:
            params["entity"] = entity
        if since_days is not None:
            params["since_days"] = since_days
        data = self._get_object("/v1/memory/episodes", "episodes", params)
        raw = data.get("episodes")
        rows = tuple(
            e for e in map(_parse_episode, raw if isinstance(raw, list) else []) if e is not None
        )
        count = _count(data.get("count"))
        count = len(rows) if count is None else count
        total = _count(data.get("total"))
        total = max(count, len(rows)) if total is None else total
        return EpisodeListing(episodes=rows, count=count, total=total)

    def graph_stats(self) -> GraphStats:
        """GET /v1/memory/stats: graph totals. Missing/invalid numbers become 0; malformed
        `by_archetype` entries are dropped."""
        data = self._get_object("/v1/memory/stats", "stats")
        raw = data.get("by_archetype")
        by_archetype: dict[str, int] = {}
        if isinstance(raw, dict):
            for key, value in raw.items():
                n = _count(value)
                if isinstance(key, str) and key.strip() and n is not None:
                    by_archetype[key.strip()] = n
        return GraphStats(
            entities=_count(data.get("entities")) or 0,
            edges=_count(data.get("edges")) or 0,
            episodes=_count(data.get("episodes")) or 0,
            by_archetype=by_archetype,
        )
