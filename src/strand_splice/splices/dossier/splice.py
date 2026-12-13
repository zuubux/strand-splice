"""`dossier` splice: zero-LLM lookup of matching entities in Strand memory."""

from __future__ import annotations

import argparse
import math

from strand_splice.core.capture import CaptureError, add_input_arguments, capture
from strand_splice.core.contract import BaseSplice, SpliceContext, SpliceResult
from strand_splice.core.strand_client import ProbeEdge, ProbeMatch

TITLE = "Strand: dossier"
NO_MATCHES = "No matching entities in memory."
MIN_LIMIT = 1
MAX_LIMIT = 20
_INPUT_FLAGS = ("text", "stdin", "primary", "clipboard", "selection_or_clipboard")


def format_match(match: ProbeMatch) -> str:
    """`Name [archetype] (0.90)`; archetype and score are omitted when absent."""
    line = match.name or "(unnamed)"
    if match.archetype:
        line += f" [{match.archetype}]"
    if match.score is not None:
        line += f" ({match.score:.2f})"
    return line


def _is_self(value: int | str | None, match: ProbeMatch) -> bool:
    """True when an edge endpoint refers to `match` (by id or case-insensitive name)."""
    if value is None:
        return False
    if match.id is not None and str(value) == str(match.id):
        return True
    return bool(match.name) and isinstance(value, str) and value.casefold() == match.name.casefold()


def _edge_stats(edge: ProbeEdge) -> str:
    parts = []
    if edge.weight is not None:
        parts.append(f"weight {edge.weight:.2f}")
    if edge.confidence is not None:
        parts.append(f"conf {edge.confidence:.2f}")
    return f" ({', '.join(parts)})" if parts else ""


def format_edge(edge: ProbeEdge, match: ProbeMatch) -> str:
    """Directional edge line, relative to `match`.

    Strand omits the matched entity from the edge it returns, so an incoming edge carries only
    `source` and an outgoing edge only `target`:
    - only `source` (or `target` is the match) -> `<- relation: source`
    - only `target` (or `source` is the match) -> `-> relation: target`
    - both set and neither is the match -> `source -[relation]-> target`
    """
    relation = edge.relation or "related to"
    src, tgt = edge.source, edge.target
    if src is not None and tgt is None:
        line = f"<- {relation}: {src}"
    elif tgt is not None and src is None:
        line = f"-> {relation}: {tgt}"
    elif _is_self(src, match):
        line = f"-> {relation}: {tgt}"
    elif _is_self(tgt, match):
        line = f"<- {relation}: {src}"
    else:
        line = f"{src} -[{relation}]-> {tgt}"
    return line + _edge_stats(edge)


def format_match_full(match: ProbeMatch) -> str:
    """Header line (as `format_match`, plus confidence), summary, then one line per edge."""
    header = format_match(match)
    if match.confidence is not None:
        header += f" conf {match.confidence:.2f}"
    lines = [header]
    if match.summary:
        lines.append(f"  {match.summary}")
    lines.extend(f"  {format_edge(e, match)}" for e in match.edges)
    return "\n".join(lines)


class Splice(BaseSplice):
    name = "dossier"
    description = "Look up an entity in memory with its summary and relationships"
    intent = "read"
    toggleable = False  # core memory verb: always available, not a desktop toggle

    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        add_input_arguments(parser)
        parser.add_argument(
            "--limit", type=int, default=5, metavar="N",
            help=f"Maximum number of matches to return (valid range {MIN_LIMIT}-{MAX_LIMIT}; default: 5)",
        )
        parser.add_argument(
            "--compact", action="store_true",
            help="One line per entity (no summary or relationships)",
        )
        parser.add_argument(
            "--min-score", type=float, default=None, metavar="FLOAT",
            help="Keep only matches with a score >= FLOAT (finite, >= 0); matches without a score are dropped",
        )
        parser.add_argument(
            "--min-confidence", type=float, default=None, metavar="FLOAT",
            help="Keep only matches with a confidence >= FLOAT (0.0-1.0); matches without confidence are dropped",
        )
        parser.add_argument(
            "--archetype", action="append", default=None, metavar="NAME",
            help="Keep only matches of this archetype (case-insensitive; repeatable)",
        )

    def run(self, args: argparse.Namespace, ctx: SpliceContext) -> SpliceResult:
        if not MIN_LIMIT <= args.limit <= MAX_LIMIT:
            raise CaptureError("limit must be between 1 and 20", code="invalid_argument")
        min_score = getattr(args, "min_score", None)
        min_confidence = getattr(args, "min_confidence", None)
        if min_score is not None and (not math.isfinite(min_score) or min_score < 0):
            raise CaptureError("min-score must be a finite number >= 0", code="invalid_argument")
        if min_confidence is not None and (
            not math.isfinite(min_confidence) or not 0.0 <= min_confidence <= 1.0
        ):
            raise CaptureError("min-confidence must be between 0.0 and 1.0", code="invalid_argument")
        archetypes: list[str] = []
        for raw in getattr(args, "archetype", None) or []:
            value = str(raw).strip().casefold()
            if not value:
                raise CaptureError("archetype must not be blank", code="invalid_argument")
            if value not in archetypes:
                archetypes.append(value)
        filtered = min_score is not None or min_confidence is not None or bool(archetypes)
        if not (args.text is not None or any(getattr(args, f, None) for f in _INPUT_FLAGS if f != "text")):
            args.primary = True  # default input: primary selection
        compact = bool(getattr(args, "compact", False))
        captured = capture(args, ctx.config.max_input_chars)

        def result(text: str, matches: list[ProbeMatch], probed: bool) -> SpliceResult:
            return SpliceResult.persona(
                text, title=TITLE, input_source=captured.source, snippet=captured.text,
                intent="read", signal=bool(matches), matches=[m.to_dict() for m in matches],
                extra={
                    "limit": args.limit, "probed": probed, "compact": compact,
                    "min_score": min_score, "min_confidence": min_confidence,
                    "archetypes": archetypes,
                },
            )

        if ctx.dry_run:
            return result(
                f"[dry-run] would probe (limit={args.limit}): {captured.text}", [], False
            )

        # Read-only and zero-LLM: only POST /v1/memory/probe; never complete().
        # With filters, over-fetch (MAX_LIMIT) so non-matching hits cannot crowd out valid ones.
        matches = ctx.client.probe_matches(
            captured.text, limit=MAX_LIMIT if filtered else args.limit
        )
        if filtered:
            matches = [
                m for m in matches
                if (min_score is None or (m.score is not None and m.score >= min_score))
                and (
                    min_confidence is None
                    or (m.confidence is not None and m.confidence >= min_confidence)
                )
                and (not archetypes or (m.archetype or "").strip().casefold() in archetypes)
            ][: args.limit]
        if not matches:
            return result(NO_MATCHES, matches, True)
        if compact:
            return result("\n".join(format_match(m) for m in matches), matches, True)
        return result("\n\n".join(format_match_full(m) for m in matches), matches, True)
