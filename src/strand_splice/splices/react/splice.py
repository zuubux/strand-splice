"""`react` splice: does this highlighted text connect to anything in memory?"""

from __future__ import annotations

import argparse

from strand_splice.core.capture import add_input_arguments, capture, from_primary
from strand_splice.core.contract import BaseSplice, SpliceContext, SpliceResult
from strand_splice.core.surface import resolve_surface

from .prompt import NO_SIGNAL, SYSTEM_PROMPT, build_messages, is_no_signal

TITLE = "Strand: connection"
_INPUT_FLAGS = ("text", "stdin", "primary", "clipboard")


class Splice(BaseSplice):
    name = "react"
    description = "Cross-reference highlighted text against Strand's working memory"

    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        add_input_arguments(parser)
        parser.add_argument(
            "--selection", dest="primary", action="store_true",
            help="Read the Wayland primary selection (alias of --primary; the default input)",
        )
        parser.add_argument(
            "--quiet-if-irrelevant", dest="quiet_if_irrelevant",
            action=argparse.BooleanOptionalAction, default=None,
            help=f"Suppress the notification when Strand answers {NO_SIGNAL} "
                 "(default: on when output goes to a notification)",
        )

        parser.add_argument(
            "--no-probe", dest="no_probe", action="store_true",
            help="Skip the pre-flight POST /v1/memory/probe gate and always ask for a completion",
        )

    def run(self, args: argparse.Namespace, ctx: SpliceContext) -> SpliceResult:
        if any(getattr(args, f, None) for f in _INPUT_FLAGS if f != "text") or args.text is not None:
            snippet = capture(args)
        else:
            snippet = from_primary()  # default input: primary selection

        if ctx.dry_run:
            return SpliceResult(
                text=f"[dry-run] would ask Strand to cross-reference: {snippet}",
                title=TITLE,
                data={"dry_run": True, "snippet": snippet},
            )

        quiet_opt = args.quiet_if_irrelevant
        if quiet_opt is None:
            quiet_opt = resolve_surface(ctx.surface, ctx.json_output) == "notify"

        data: dict = {"snippet": snippet}
        if not args.no_probe:
            # Stage 1: cheap memory probe. No matches -> no LLM call.
            # Strand's wire schema is {"matches": [...], "count": N}.
            probe_res = ctx.client.probe(snippet)
            matches = probe_res.get("matches", [])
            if not isinstance(matches, list):
                matches = []
            matched = len(matches)
            if matched == 0:
                return SpliceResult(
                    text=NO_SIGNAL,
                    title=TITLE,
                    data={"signal": False, "snippet": snippet,
                          "probed": True, "matched_entities": 0},
                    quiet=bool(quiet_opt),
                )
            data.update(probed=True, matched_entities=matched)

        # Stage 2: read-only synthesis; distill=False keeps it ephemeral.
        reply = ctx.client.complete(
            build_messages(snippet), system_prompt=SYSTEM_PROMPT, distill=False
        ).strip()
        no_signal = is_no_signal(reply) or not reply

        text = NO_SIGNAL if no_signal else reply
        return SpliceResult(
            text=text,
            title=TITLE,
            data={**data, "signal": not no_signal},
            quiet=bool(quiet_opt and no_signal),
        )
