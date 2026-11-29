"""`react` splice: does this highlighted text connect to anything in memory?"""

from __future__ import annotations

import argparse

from strand_splice.core.capture import add_input_arguments, capture, from_primary, normalize
from strand_splice.core.contract import BaseSplice, SpliceContext, SpliceResult
from strand_splice.core.surface import resolve_surface

from .prompt import NO_SIGNAL, SYSTEM_PROMPT, build_messages, is_no_signal

TITLE = "Strand: connection"
TOAST_TEXT = "No connection in memory"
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
            "--no-signal-toast", dest="no_signal_toast",
            action="store_true", default=None,
            help=f"On a notification surface, show a brief normal-urgency toast instead of staying "
                 f"silent on {NO_SIGNAL} (config: react.no_signal_toast; default: off)",
        )
        parser.add_argument(
            "--no-probe", dest="no_probe", action="store_true",
            help="Skip the pre-flight POST /v1/memory/probe gate and always ask for a completion",
        )

    def run(self, args: argparse.Namespace, ctx: SpliceContext) -> SpliceResult:
        if any(getattr(args, f, None) for f in _INPUT_FLAGS if f != "text") or args.text is not None:
            snippet = capture(args, ctx.config.max_input_chars)
        else:
            snippet = normalize(from_primary(), ctx.config.max_input_chars)  # default input: primary selection

        if ctx.dry_run:
            return SpliceResult(
                text=f"[dry-run] would ask Strand to cross-reference: {snippet}",
                title=TITLE,
                data={"dry_run": True, "snippet": snippet},
            )

        quiet_opt = args.quiet_if_irrelevant
        if quiet_opt is None:
            quiet_opt = resolve_surface(ctx.surface, ctx.json_output) == "notify"

        toast_opt = args.no_signal_toast
        if toast_opt is None:
            react_cfg = ctx.config.splice.get("react")
            toast_opt = isinstance(react_cfg, dict) and react_cfg.get("no_signal_toast") is True
        toast = bool(toast_opt) and resolve_surface(ctx.surface, ctx.json_output) == "notify"

        def no_signal_result(extra: dict) -> SpliceResult:
            quiet = bool(quiet_opt)
            if quiet and toast:
                return SpliceResult(
                    text=TOAST_TEXT, title=TITLE, data=extra, quiet=False,
                    transient=True, urgency="normal", timeout_ms=1200,
                )
            return SpliceResult(text=NO_SIGNAL, title=TITLE, data=extra, quiet=quiet)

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
                return no_signal_result({"signal": False, "snippet": snippet,
                                         "probed": True, "matched_entities": 0})
            data.update(probed=True, matched_entities=matched)

        # Stage 2: read-only synthesis; distill=False keeps it ephemeral.
        reply = ctx.client.complete(
            build_messages(snippet), system_prompt=SYSTEM_PROMPT, distill=False
        ).strip()
        no_signal = is_no_signal(reply) or not reply

        if no_signal:
            return no_signal_result({**data, "signal": False})
        return SpliceResult(
            text=reply,
            title=TITLE,
            data={**data, "signal": True},
        )
