"""`recall` splice: zero-LLM episodic & timeline search over Strand's memory."""

from __future__ import annotations

import argparse
import math
from datetime import datetime, timezone

from strand_splice.core.capture import CaptureError
from strand_splice.core.contract import BaseSplice, SpliceContext, SpliceResult
from strand_splice.core.strand_client import EpisodeRow

TITLE = "Strand: recall"
NO_EPISODES = "No matching episodes in memory."
MIN_LIMIT = 1
MAX_LIMIT = 100


def _parse_time(value: str | None) -> datetime | None:
    """Parse epoch seconds or an ISO-8601 string (UTC); None when unparseable."""
    if not value:
        return None
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    except (ValueError, OverflowError, OSError):
        pass
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _format_when(episode: EpisodeRow, fmt: str, fallback: str) -> str:
    raw = episode.timestamp or episode.created_at
    parsed = _parse_time(raw)
    if parsed is not None:
        return parsed.strftime(fmt)
    return raw or fallback


def format_time(episode: EpisodeRow) -> str:
    """`YYYY-MM-DD HH:MM`, falling back to the raw value (or `unknown time`)."""
    return _format_when(episode, "%Y-%m-%d %H:%M", "unknown time")


def format_date(episode: EpisodeRow) -> str:
    """`YYYY-MM-DD`, falling back to the raw value (or `unknown date`)."""
    return _format_when(episode, "%Y-%m-%d", "unknown date")


def _narrative(episode: EpisodeRow) -> str:
    return " ".join(episode.narrative.split()) or "(no narrative)"


def format_episode(episode: EpisodeRow) -> str:
    """Header `[YYYY-MM-DD HH:MM] (session)` + entity tags, then the indented narrative."""
    header = f"[{format_time(episode)}]"
    if episode.session_id:
        header += f" ({episode.session_id})"
    tags = [
        f"{e.name or '(unnamed)'} [{e.archetype}]" if e.archetype else (e.name or "(unnamed)")
        for e in episode.entities
    ]
    if tags:
        header += " " + ", ".join(tags)
    return f"{header}\n  {_narrative(episode)}"


def format_compact(episode: EpisodeRow) -> str:
    """`YYYY-MM-DD — narrative (Entity1, Entity2)`."""
    line = f"{format_date(episode)} — {_narrative(episode)}"
    names = [e.name for e in episode.entities if e.name]
    if names:
        line += f" ({', '.join(names)})"
    return line


class Splice(BaseSplice):
    name = "recall"
    description = "Search episodic memory and the recent timeline without calling an LLM"
    intent = "read"

    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--query", default=None, metavar="TEXT",
            help="Only episodes whose narrative matches this keyword",
        )
        parser.add_argument(
            "--entity", default=None, metavar="NAME_OR_ID",
            help="Only episodes linked to this entity (name, alias, or numeric ID)",
        )
        parser.add_argument(
            "--days", type=float, default=None, metavar="FLOAT",
            help="Only episodes from the last FLOAT days (finite, > 0; e.g. 7)",
        )
        parser.add_argument(
            "--limit", type=int, default=20, metavar="N",
            help=f"Maximum episodes to return (valid range {MIN_LIMIT}-{MAX_LIMIT}; default: 20)",
        )
        parser.add_argument(
            "--offset", type=int, default=0, metavar="N",
            help="Number of episodes to skip (>= 0; default: 0)",
        )
        parser.add_argument(
            "--compact", action="store_true",
            help="One line per episode: date — narrative (entities)",
        )

    def run(self, args: argparse.Namespace, ctx: SpliceContext) -> SpliceResult:
        query: str | None = None
        raw_query = getattr(args, "query", None)
        if raw_query is not None:
            query = str(raw_query).strip()
            if not query:
                raise CaptureError("query must not be blank", code="invalid_argument")
        entity: str | None = None
        raw_entity = getattr(args, "entity", None)
        if raw_entity is not None:
            entity = str(raw_entity).strip()
            if not entity:
                raise CaptureError("entity must not be blank", code="invalid_argument")
        days = getattr(args, "days", None)
        if days is not None and (not math.isfinite(days) or days <= 0):
            raise CaptureError("days must be a finite number > 0", code="invalid_argument")
        limit = getattr(args, "limit", 20)
        if not MIN_LIMIT <= limit <= MAX_LIMIT:
            raise CaptureError(
                f"limit must be between {MIN_LIMIT} and {MAX_LIMIT}", code="invalid_argument"
            )
        offset = getattr(args, "offset", 0)
        if offset < 0:
            raise CaptureError("offset must be >= 0", code="invalid_argument")
        compact = bool(getattr(args, "compact", False))

        filters = []
        if query is not None:
            filters.append(f"query={query}")
        if entity is not None:
            filters.append(f"entity={entity}")
        if days is not None:
            filters.append(f"days={days:g}")
        summary = ", ".join(filters)

        def result(text: str, episodes: list[EpisodeRow], total: int, signal: bool) -> SpliceResult:
            return SpliceResult.persona(
                text, title=TITLE, input_source="none", snippet=summary,
                intent="read", signal=signal, matches=[e.to_dict() for e in episodes],
                extra={
                    "total": total, "limit": limit, "offset": offset, "query": query,
                    "entity": entity, "days": days, "compact": compact,
                },
            )

        if ctx.dry_run:
            text = f"[dry-run] would list episodes (limit={limit}, offset={offset}"
            text += f", {summary})" if summary else ")"
            return result(text, [], 0, False)

        # Read-only and zero-LLM: only GET /v1/memory/episodes; never complete().
        listing = ctx.client.list_episodes(
            query=query, entity=entity, since_days=days, limit=limit, offset=offset,
        )
        episodes = list(listing.episodes)
        if not episodes:
            return result(NO_EPISODES, episodes, listing.total, False)
        if compact:
            lines = [format_compact(e) for e in episodes]
        else:
            lines = ["\n\n".join(format_episode(e) for e in episodes)]
        if listing.total > offset + len(episodes):
            lines.append(f"Showing {offset + 1}-{offset + len(episodes)} of {listing.total}")
        return result("\n".join(lines), episodes, listing.total, True)
