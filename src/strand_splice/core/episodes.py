"""Episode formatting shared by `recall` and `brief` (pure functions, no I/O)."""

from __future__ import annotations

from datetime import datetime, timezone

from strand_splice.core.strand_client import EpisodeRow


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


def narrative(episode: EpisodeRow) -> str:
    return " ".join(episode.narrative.split()) or "(no narrative)"


def format_compact(episode: EpisodeRow) -> str:
    """`YYYY-MM-DD — narrative (Entity1, Entity2)`."""
    line = f"{format_date(episode)} — {narrative(episode)}"
    names = [e.name for e in episode.entities if e.name]
    if names:
        line += f" ({', '.join(names)})"
    return line
