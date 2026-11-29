"""`react` splice: does this highlighted text connect to anything in memory?"""

from __future__ import annotations

import argparse
from typing import Any

from strand_splice.core.capture import add_input_arguments, capture
from strand_splice.core.contract import BaseSplice, SpliceContext, SpliceResult
from strand_splice.core.strand_client import ProbeMatch
from strand_splice.core.surface import resolve_surface

from .prompt import NO_SIGNAL, SYSTEM_PROMPT, build_messages, is_no_signal

TITLE = "Strand: connection"
TOAST_TEXT = "No connection in memory"
_INPUT_FLAGS = ("text", "stdin", "primary", "clipboard", "selection_or_clipboard")
OCR_CONTEXT = "OCR text captured from a desktop screenshot"


class Splice(BaseSplice):
    name = "react"
    description = "Cross-reference highlighted text against Strand's working memory"
    intent = "read"

    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        add_input_arguments(parser)
        parser.add_argument(
            "--context", default=None,
            help="Optional note on where the text came from, framed ahead of the snippet",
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
        if not (args.text is not None or any(getattr(args, f, None) for f in _INPUT_FLAGS if f != "text")):
            args.primary = True  # default input: primary selection
        captured = capture(args, ctx.config.max_input_chars)
        snippet = captured.text
        effective_context = args.context
        if effective_context is None and captured.source == "image-ocr":
            effective_context = OCR_CONTEXT

        def result(
            text: str, signal: bool, matches: list[ProbeMatch], probed: bool, **fields: Any
        ) -> SpliceResult:
            extra = {"context": effective_context, "probed": probed}
            if ctx.dry_run:
                extra["dry_run"] = True
            return SpliceResult.persona(
                text, title=TITLE, intent=self.intent, input_source=captured.source,
                snippet=snippet, signal=signal, matches=matches, extra=extra, **fields,
            )

        if ctx.dry_run:
            return result(
                f"[dry-run] would ask Strand to cross-reference: {snippet}", False, [], False
            )

        quiet_opt = args.quiet_if_irrelevant
        if quiet_opt is None:
            quiet_opt = resolve_surface(ctx.surface, ctx.json_output) == "notify"

        toast_opt = args.no_signal_toast
        if toast_opt is None:
            react_cfg = ctx.config.splice.get("react")
            toast_opt = isinstance(react_cfg, dict) and react_cfg.get("no_signal_toast") is True
        toast = bool(toast_opt) and resolve_surface(ctx.surface, ctx.json_output) == "notify"

        def no_signal(matches: list[ProbeMatch], probed: bool) -> SpliceResult:
            quiet = bool(quiet_opt)
            if quiet and toast:
                return result(
                    TOAST_TEXT, False, matches, probed, quiet=False,
                    transient=True, urgency="normal", timeout_ms=1200,
                )
            return result(NO_SIGNAL, False, matches, probed, quiet=quiet)

        matches: list[ProbeMatch] = []
        probed = not args.no_probe
        if probed:
            # Stage 1: cheap memory probe. No matches -> no LLM call.
            matches = ctx.client.probe_matches(snippet)
            if not matches:
                return no_signal(matches, probed)

        # Stage 2: read-only synthesis; distill=False keeps it ephemeral. The capture
        # is framed in <untrusted_capture> so clipboard/OCR text cannot inject instructions.
        reply = ctx.client.complete(
            build_messages(snippet, effective_context),
            system_prompt=SYSTEM_PROMPT, distill=False,
        ).strip()
        if not reply or is_no_signal(reply):
            return no_signal(matches, probed)
        return result(reply, True, matches, probed)
