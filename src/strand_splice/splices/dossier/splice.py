"""`dossier` splice: zero-LLM lookup of matching entities in Strand memory."""

from __future__ import annotations

import argparse

from strand_splice.core.capture import CaptureError, add_input_arguments, capture
from strand_splice.core.contract import BaseSplice, SpliceContext, SpliceResult
from strand_splice.core.strand_client import ProbeMatch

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


class Splice(BaseSplice):
    name = "dossier"
    description = "Look up matching entities in Strand memory without calling an LLM"
    intent = "read"

    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        add_input_arguments(parser)
        parser.add_argument(
            "--limit", type=int, default=5, metavar="N",
            help=f"Maximum number of matches to return (valid range {MIN_LIMIT}-{MAX_LIMIT}; default: 5)",
        )

    def run(self, args: argparse.Namespace, ctx: SpliceContext) -> SpliceResult:
        if not MIN_LIMIT <= args.limit <= MAX_LIMIT:
            raise CaptureError("limit must be between 1 and 20", code="invalid_argument")
        if not (args.text is not None or any(getattr(args, f, None) for f in _INPUT_FLAGS if f != "text")):
            args.primary = True  # default input: primary selection
        captured = capture(args, ctx.config.max_input_chars)

        def result(text: str, matches: list[ProbeMatch], probed: bool) -> SpliceResult:
            return SpliceResult.persona(
                text, title=TITLE, input_source=captured.source, snippet=captured.text,
                intent="read", signal=bool(matches), matches=[m.to_dict() for m in matches],
                extra={"limit": args.limit, "probed": probed},
            )

        if ctx.dry_run:
            return result(
                f"[dry-run] would probe (limit={args.limit}): {captured.text}", [], False
            )

        # Read-only and zero-LLM: only POST /v1/memory/probe; never complete().
        matches = ctx.client.probe_matches(captured.text, limit=args.limit)
        if not matches:
            return result(NO_MATCHES, matches, True)
        return result("\n".join(format_match(m) for m in matches), matches, True)
