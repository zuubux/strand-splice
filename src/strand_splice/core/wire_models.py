"""Wire-response dataclasses for Strand memory endpoints and their tolerant parsers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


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
