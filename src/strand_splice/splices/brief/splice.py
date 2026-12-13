"""`brief` splice: situational synthesis of graph, episodes and host state (ephemeral LLM)."""

from __future__ import annotations

import argparse
import math
import os
from typing import Any

from strand_splice.core.capture import CaptureError
from strand_splice.core import host as host_probes
from strand_splice.core.contract import BaseSplice, SpliceContext, SpliceResult
from strand_splice.core.episodes import format_compact as format_episode_compact
from strand_splice.core.episodes import format_date
from strand_splice.core.host import render as render_host
from strand_splice.core.strand_client import EntityRow, EpisodeRow, GraphStats

from .prompt import SYSTEM_PROMPT, build_messages

TITLE = "Strand: brief"
MIN_COUNT = 1
MAX_COUNT = 20
DEFAULT_DAYS = 7.0
DEFAULT_EPISODES = 5
DEFAULT_ENTITIES = 8
HOST_SECTIONS = ("resources", "services", "containers", "workspace")


def _entity_line(e: EntityRow) -> str:
    line = e.name + (f" [{e.archetype}]" if e.archetype else "")
    if e.summary:
        line += f" — {' '.join(e.summary.split())}"
    return line


def _stats_line(stats: GraphStats) -> str:
    line = f"{stats.entities} entities, {stats.edges} edges, {stats.episodes} episodes"
    if stats.by_archetype:
        line += " (" + ", ".join(f"{k} {v}" for k, v in sorted(stats.by_archetype.items())) + ")"
    return line


def _episode_line(e: EpisodeRow) -> str:
    names = ", ".join(x.name for x in e.entities)
    line = f"{format_date(e)} — {' '.join(e.narrative.split()) or '(no narrative)'}"
    return line + (f" ({names})" if names else "")


def render_context(
    stats: GraphStats, entities: list[EntityRow], episodes: list[EpisodeRow],
    host: dict[str, dict[str, Any]], anomalies: list[str], compact: bool,
) -> str:
    """Deterministic structured summary; also the body sent to the model."""
    lines: list[str] = []
    if host:
        lines += ["Host:", *[f"  {ln}" for ln in render_host(host, anomalies, [], compact).splitlines()]]
    lines.append(f"Memory graph: {_stats_line(stats)}")
    if entities:
        if compact:
            lines.append("Active entities: " + "; ".join(e.name for e in entities))
        else:
            lines += ["Active entities:", *[f"  {_entity_line(e)}" for e in entities]]
    if episodes:
        if compact:
            lines.append("Recent episodes: " + " | ".join(format_episode_compact(e) for e in episodes))
        else:
            lines += ["Recent episodes:", *[f"  {_episode_line(e)}" for e in episodes]]
    else:
        lines.append("Recent episodes: none")
    return "\n".join(lines)


class Splice(BaseSplice):
    name = "brief"
    description = "Situational status report from memory, recent episodes and your host"
    intent = "read"
    toggleable = False  # core memory verb: always available, not a desktop toggle

    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--days", type=float, default=DEFAULT_DAYS, metavar="FLOAT",
            help=f"Recency horizon for episodes (finite, > 0; default: {DEFAULT_DAYS:g})",
        )
        parser.add_argument(
            "--episodes", type=int, default=DEFAULT_EPISODES, metavar="N",
            help=f"Maximum recent episodes ({MIN_COUNT}-{MAX_COUNT}; default: {DEFAULT_EPISODES})",
        )
        parser.add_argument(
            "--entities", type=int, default=DEFAULT_ENTITIES, metavar="N",
            help=f"Maximum recently updated entities ({MIN_COUNT}-{MAX_COUNT}; default: {DEFAULT_ENTITIES})",
        )
        parser.add_argument("--no-host", action="store_true",
                            help="Skip local workstation telemetry")
        parser.add_argument("--no-llm", action="store_true",
                            help="Render a deterministic summary without calling the model")
        parser.add_argument("--compact", action="store_true", help="Concise output")

    def run(self, args: argparse.Namespace, ctx: SpliceContext) -> SpliceResult:
        days = getattr(args, "days", DEFAULT_DAYS)
        if not math.isfinite(days) or days <= 0:
            raise CaptureError("days must be a finite number > 0", code="invalid_argument")
        n_episodes = getattr(args, "episodes", DEFAULT_EPISODES)
        if not MIN_COUNT <= n_episodes <= MAX_COUNT:
            raise CaptureError(
                f"episodes must be between {MIN_COUNT} and {MAX_COUNT}", code="invalid_argument"
            )
        n_entities = getattr(args, "entities", DEFAULT_ENTITIES)
        if not MIN_COUNT <= n_entities <= MAX_COUNT:
            raise CaptureError(
                f"entities must be between {MIN_COUNT} and {MAX_COUNT}", code="invalid_argument"
            )
        include_host = not getattr(args, "no_host", False)
        use_llm = not getattr(args, "no_llm", False)
        compact = bool(getattr(args, "compact", False))

        def result(
            text: str, *, signal: bool, matches: list[dict[str, Any]], llm_used: bool = False,
            stats: GraphStats | None = None, episodes: list[EpisodeRow] | None = None,
            host: dict[str, dict[str, Any]] | None = None,
            anomalies: list[str] | None = None, snippet: str = "",
        ) -> SpliceResult:
            return SpliceResult.persona(
                text, title=TITLE, input_source="none", snippet=snippet, intent="read",
                signal=signal, matches=matches,
                extra={
                    "days": days, "episodes_limit": n_episodes, "entities_limit": n_entities,
                    "include_host": include_host, "llm_used": llm_used, "compact": compact,
                    "stats": stats.to_dict() if stats else None,
                    "recent_episodes": [e.to_dict() for e in episodes or []],
                    "host": host or {}, "anomalies": list(anomalies or []),
                },
            )

        if ctx.dry_run:  # no subprocess, no Strand call
            text = (
                f"[dry-run] would synthesize situational brief (days={days:g}, "
                f"episodes={n_episodes}, entities={n_entities}, "
                f"host={'on' if include_host else 'off'}, llm={'on' if use_llm else 'off'})"
            )
            return result(text, signal=False, matches=[])

        stats = ctx.client.graph_stats()
        entity_listing = ctx.client.list_entities(limit=n_entities, sort="updated")
        episode_listing = ctx.client.list_episodes(since_days=days, limit=n_episodes)
        entities = list(entity_listing.entities)
        episodes = list(episode_listing.episodes)
        host: dict[str, dict[str, Any]] = {}
        anomalies: list[str] = []
        if include_host:
            cwd = os.getcwd()
            host = {s: host_probes.COLLECTORS[s](cwd) for s in HOST_SECTIONS}
            anomalies = [a for s, d in host.items() for a in host_probes.anomalies_for(s, d)]

        body = render_context(stats, entities, episodes, host, anomalies, compact)
        if use_llm:
            text = ctx.client.complete(
                build_messages(body), system_prompt=SYSTEM_PROMPT, distill=False
            ).strip()
        else:
            text = body
        signal = (
            bool(entities) or bool(episodes) or bool(anomalies)
            or any(d.get("available") for d in host.values())
        )
        return result(
            text, signal=signal, matches=[e.to_dict() for e in entities], llm_used=use_llm,
            stats=stats, episodes=episodes, host=host, anomalies=anomalies,
            snippet="; ".join(anomalies),
        )
