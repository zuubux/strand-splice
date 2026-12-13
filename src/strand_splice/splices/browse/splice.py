"""`browse` splice: zero-LLM enumeration of Strand's memory graph (entities and stats)."""

from __future__ import annotations

import argparse
import math

from strand_splice.core.capture import CaptureError
from strand_splice.core.contract import BaseSplice, SpliceContext, SpliceResult
from strand_splice.core.strand_client import EntityRow, GraphStats

TITLE = "Strand: browse"
NO_ENTITIES = "No entities in memory."
MIN_LIMIT = 1
MAX_LIMIT = 100
SORTS = ("updated", "confidence", "name")


def format_entity(entity: EntityRow) -> str:
    """`Name [archetype] (conf 0.60, 2 edges) — summary`; absent parts are omitted."""
    line = entity.name or "(unnamed)"
    if entity.archetype:
        line += f" [{entity.archetype}]"
    parts = []
    if entity.confidence is not None:
        parts.append(f"conf {entity.confidence:.2f}")
    parts.append(f"{entity.edge_count} {'edge' if entity.edge_count == 1 else 'edges'}")
    line += f" ({', '.join(parts)})"
    if entity.summary:
        line += f" — {' '.join(entity.summary.split())}"
    return line


def format_stats(stats: GraphStats) -> str:
    """Totals line plus an archetype breakdown (largest first, then by name)."""
    lines = [f"Entities: {stats.entities}, edges: {stats.edges}, episodes: {stats.episodes}"]
    if stats.by_archetype:
        ordered = sorted(stats.by_archetype.items(), key=lambda kv: (-kv[1], kv[0].casefold()))
        lines.append("By archetype: " + ", ".join(f"{k} {v}" for k, v in ordered))
    return "\n".join(lines)


class Splice(BaseSplice):
    name = "browse"
    description = "Browse the entities and graph totals stored in Strand memory"
    intent = "read"
    toggleable = False  # core memory verb: always available, not a desktop toggle

    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--archetype", default=None, metavar="NAME",
            help="Only entities of this archetype (case-insensitive, trimmed)",
        )
        parser.add_argument(
            "--min-confidence", type=float, default=None, metavar="FLOAT",
            help="Only entities with confidence >= FLOAT (finite, 0.0-1.0)",
        )
        parser.add_argument(
            "--limit", type=int, default=20, metavar="N",
            help=f"Maximum entities to return (valid range {MIN_LIMIT}-{MAX_LIMIT}; default: 20)",
        )
        parser.add_argument(
            "--offset", type=int, default=0, metavar="N",
            help="Number of entities to skip (>= 0; default: 0)",
        )
        parser.add_argument(
            "--sort", choices=SORTS, default="updated",
            help="Sort order (default: updated)",
        )
        parser.add_argument(
            "--stats", action="store_true",
            help="Show graph totals (entities, edges, episodes, archetype counts) instead of entities",
        )

    def run(self, args: argparse.Namespace, ctx: SpliceContext) -> SpliceResult:
        archetype: str | None = None
        raw_archetype = getattr(args, "archetype", None)
        if raw_archetype is not None:
            archetype = str(raw_archetype).strip().casefold()
            if not archetype:
                raise CaptureError("archetype must not be blank", code="invalid_argument")
        min_confidence = getattr(args, "min_confidence", None)
        if min_confidence is not None and (
            not math.isfinite(min_confidence) or not 0.0 <= min_confidence <= 1.0
        ):
            raise CaptureError("min-confidence must be between 0.0 and 1.0", code="invalid_argument")
        limit = getattr(args, "limit", 20)
        if not MIN_LIMIT <= limit <= MAX_LIMIT:
            raise CaptureError(
                f"limit must be between {MIN_LIMIT} and {MAX_LIMIT}", code="invalid_argument"
            )
        offset = getattr(args, "offset", 0)
        if offset < 0:
            raise CaptureError("offset must be >= 0", code="invalid_argument")
        sort = getattr(args, "sort", "updated")
        stats_mode = bool(getattr(args, "stats", False))

        filters = []
        if archetype is not None:
            filters.append(f"archetype={archetype}")
        if min_confidence is not None:
            filters.append(f"min_confidence={min_confidence:g}")
        summary = ", ".join(filters)

        def result(
            text: str, entities: list[EntityRow], total: int, signal: bool,
            stats: GraphStats | None = None,
        ) -> SpliceResult:
            return SpliceResult.persona(
                text, title=TITLE, input_source="none", snippet=summary,
                intent="read", signal=signal, matches=[e.to_dict() for e in entities],
                extra={
                    "total": total, "limit": limit, "offset": offset, "sort": sort,
                    "archetype": archetype, "min_confidence": min_confidence,
                    "stats_mode": stats_mode,
                    "stats": stats.to_dict() if stats is not None else None,
                },
            )

        if ctx.dry_run:
            if stats_mode:
                return result("[dry-run] would fetch graph stats", [], 0, False)
            text = f"[dry-run] would list entities (limit={limit}, offset={offset}, sort={sort}"
            text += f", {summary})" if summary else ")"
            return result(text, [], 0, False)

        # Read-only and zero-LLM: only GET /v1/memory/{entities,stats}; never complete().
        if stats_mode:
            stats = ctx.client.graph_stats()
            return result(format_stats(stats), [], stats.entities, stats.entities > 0, stats)
        listing = ctx.client.list_entities(
            archetype=archetype, min_confidence=min_confidence,
            limit=limit, offset=offset, sort=sort,
        )
        entities = list(listing.entities)
        if not entities:
            return result(NO_ENTITIES, entities, listing.total, False)
        lines = [format_entity(e) for e in entities]
        if listing.total > offset + len(entities):
            lines.append(f"Showing {offset + 1}-{offset + len(entities)} of {listing.total}")
        return result("\n".join(lines), entities, listing.total, True)
