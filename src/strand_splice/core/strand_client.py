"""HTTP client for the local Strand daemon (UDS first, TCP fallback)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Sequence

import httpx

from .config import Config

BASE_URL = "http://strand"


class StrandError(Exception):
    """Base class for client errors. `code` is the stable `error_code` for `--json`."""

    code: str = "strand_error"


class StrandUnreachableError(StrandError):
    """The Strand daemon could not be contacted (socket missing, refused, timeout)."""

    code = "strand_unreachable"


class StrandUpstreamError(StrandError):
    """Strand answered, but the upstream model/provider failed (5xx / bad payload)."""

    code = "strand_upstream"


class StrandRequestError(StrandError):
    """Strand rejected the request (4xx, e.g. auth)."""

    code = "strand_request"


def _number(value: Any) -> float | None:
    """A real number as float; bools and non-numbers (and NaN/inf) give None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if number == number and number not in (float("inf"), float("-inf")) else None


def _endpoint(value: Any) -> int | str | None:
    """An edge endpoint (entity id or name); empty strings, bools and other types give None."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    return value if value != "" else None


@dataclass(frozen=True)
class ProbeEdge:
    """One 1-hop relationship attached to a probe match."""

    relation: str
    source: int | str | None
    target: int | str | None
    weight: float | None = None
    confidence: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "relation": self.relation, "source": self.source, "target": self.target,
            "weight": self.weight, "confidence": self.confidence,
        }


@dataclass(frozen=True)
class ProbeMatch:
    """One normalised `/v1/memory/probe` match (with optional summary, confidence, 1-hop edges)."""

    id: int | str | None
    name: str
    archetype: str | None
    score: float | None
    summary: str | None = None
    confidence: float | None = None
    edges: tuple[ProbeEdge, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "archetype": self.archetype, "score": self.score,
            "summary": self.summary, "confidence": self.confidence,
            "edges": [e.to_dict() for e in self.edges],
        }


def _parse_edge(item: Any) -> ProbeEdge | None:
    """Normalise one raw edge; None if it is not an object or has neither endpoint."""
    if not isinstance(item, dict):
        return None
    source = _endpoint(item.get("source"))
    target = _endpoint(item.get("target"))
    if source is None and target is None:
        return None
    relation = item.get("relation")
    return ProbeEdge(
        relation=relation.strip() if isinstance(relation, str) else "",
        source=source,
        target=target,
        weight=_number(item.get("weight")),
        confidence=_number(item.get("confidence")),
    )


def _parse_match(item: Any) -> ProbeMatch | None:
    """Normalise one raw match; None if it is not a usable object."""
    if not isinstance(item, dict):
        return None
    ident = item.get("id")
    if isinstance(ident, bool) or not isinstance(ident, (int, str)):
        ident = None
    name = item.get("name")
    archetype = item.get("archetype")
    summary = item.get("summary")
    raw_edges = item.get("edges")
    edges = (
        tuple(e for e in map(_parse_edge, raw_edges) if e is not None)
        if isinstance(raw_edges, list) else ()
    )
    return ProbeMatch(
        id=ident,
        name=name if isinstance(name, str) else "",
        archetype=archetype if isinstance(archetype, str) else None,
        score=_number(item.get("score")),
        summary=summary.strip() if isinstance(summary, str) and summary.strip() else None,
        confidence=_number(item.get("confidence")),
        edges=edges,
    )


def _text(value: Any) -> str | None:
    """A non-blank string (stripped); anything else gives None."""
    return value.strip() if isinstance(value, str) and value.strip() else None


def _count(value: Any) -> int | None:
    """A non-negative integer count; bools, negatives and non-integers give None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float) and value == value and value not in (float("inf"), float("-inf")):
        return int(value) if value >= 0 and value == int(value) else None
    return None


@dataclass(frozen=True)
class EntityRow:
    """One normalised entity from `GET /v1/memory/entities`."""

    id: int | str | None
    name: str
    archetype: str | None = None
    summary: str | None = None
    confidence: float | None = None
    origin: str | None = None
    updated_at: str | None = None
    edge_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "archetype": self.archetype,
            "summary": self.summary, "confidence": self.confidence, "origin": self.origin,
            "updated_at": self.updated_at, "edge_count": self.edge_count,
        }


@dataclass(frozen=True)
class EntityListing:
    """A normalised page of entities: `entities`, `count` (rows returned), `total` (all matching)."""

    entities: tuple[EntityRow, ...] = ()
    count: int = 0
    total: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "entities": [e.to_dict() for e in self.entities],
            "count": self.count, "total": self.total,
        }


@dataclass(frozen=True)
class GraphStats:
    """Normalised `GET /v1/memory/stats` totals."""

    entities: int = 0
    edges: int = 0
    episodes: int = 0
    by_archetype: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "entities": self.entities, "edges": self.edges, "episodes": self.episodes,
            "by_archetype": dict(self.by_archetype),
        }


def _parse_entity(item: Any) -> EntityRow | None:
    """Normalise one raw entity; None if it is not an object."""
    if not isinstance(item, dict):
        return None
    ident = item.get("id")
    if isinstance(ident, bool) or not isinstance(ident, (int, str)):
        ident = None
    name = item.get("name")
    edge_count = _count(item.get("edge_count"))
    updated = item.get("updated_at")
    if isinstance(updated, (int, float)) and not isinstance(updated, bool):
        updated = str(updated)
    return EntityRow(
        id=ident,
        name=name if isinstance(name, str) else "",
        archetype=_text(item.get("archetype")),
        summary=_text(item.get("summary")),
        confidence=_number(item.get("confidence")),
        origin=_text(item.get("origin")),
        updated_at=_text(updated),
        edge_count=edge_count if edge_count is not None else 0,
    )


@dataclass(frozen=True)
class EpisodeEntity:
    """An entity linked to an episode."""

    id: int | str | None
    name: str
    archetype: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "archetype": self.archetype}


@dataclass(frozen=True)
class EpisodeRow:
    """One normalised episode from `GET /v1/memory/episodes`."""

    id: int | str | None
    timestamp: str | None = None
    created_at: str | None = None
    session_id: str | None = None
    narrative: str = ""
    entities: tuple[EpisodeEntity, ...] = ()
    compacted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "timestamp": self.timestamp, "created_at": self.created_at,
            "session_id": self.session_id, "narrative": self.narrative,
            "entities": [e.to_dict() for e in self.entities], "compacted": self.compacted,
        }


@dataclass(frozen=True)
class EpisodeListing:
    """A normalised page of episodes: `episodes`, `count` (rows returned), `total` (all matching)."""

    episodes: tuple[EpisodeRow, ...] = ()
    count: int = 0
    total: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "episodes": [e.to_dict() for e in self.episodes],
            "count": self.count, "total": self.total,
        }


def _id(value: Any) -> int | str | None:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    return value


def _stamp(value: Any) -> str | None:
    """A timestamp as text: non-blank strings and finite numbers; anything else gives None."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = _number(value)
        return None if number is None else str(value)
    return _text(value)


def _parse_episode_entity(item: Any) -> EpisodeEntity | None:
    if not isinstance(item, dict):
        return None
    name = item.get("name")
    return EpisodeEntity(
        id=_id(item.get("id")),
        name=name.strip() if isinstance(name, str) else "",
        archetype=_text(item.get("archetype")),
    )


def _parse_episode(item: Any) -> EpisodeRow | None:
    """Normalise one raw episode; None if it is not an object."""
    if not isinstance(item, dict):
        return None
    raw_entities = item.get("entities")
    entities = tuple(
        e for e in map(_parse_episode_entity, raw_entities if isinstance(raw_entities, list) else [])
        if e is not None
    )
    narrative = item.get("narrative")
    return EpisodeRow(
        id=_id(item.get("id")),
        timestamp=_stamp(item.get("timestamp")),
        created_at=_stamp(item.get("created_at")),
        session_id=_text(item.get("session_id")),
        narrative=narrative.strip() if isinstance(narrative, str) else "",
        entities=entities,
        compacted=item.get("compacted") is True,
    )


def new_session_id() -> str:
    return f"splice-{uuid.uuid4().hex}"


class StrandClient:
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
        last: Exception | None = None
        for base_url, transport in self._targets:
            try:
                with httpx.Client(
                    base_url=base_url, transport=transport, timeout=self._config.timeout
                ) as http:
                    return http.request(method, path, **kwargs)
            except (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError, OSError) as exc:
                last = exc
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
