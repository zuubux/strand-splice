"""`react` splice: does this highlighted text connect to anything in memory?"""

from __future__ import annotations

import argparse

from strand_splice.core.capture import add_input_arguments, capture
from strand_splice.core.contract import BaseSplice, SpliceContext, SpliceResult
from strand_splice.core.surface import resolve_surface

from .prompt import NO_SIGNAL, SYSTEM_PROMPT, build_messages, is_no_signal

TITLE = "Strand: connection"
TOAST_TEXT = "No connection in memory"
_INPUT_FLAGS = ("text", "stdin", "primary", "clipboard", "selection_or_clipboard")
OCR_CONTEXT = "OCR text captured from a desktop screenshot"


class Splice(BaseSplice):
    name = "react"
    description = "Cross-reference highlighted text against Strand's working memory"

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

        if ctx.dry_run:
            return SpliceResult(
                text=f"[dry-run] would ask Strand to cross-reference: {snippet}",
                title=TITLE,
                data={"dry_run": True, "snippet": snippet, "input_source": captured.source,
                      "context": effective_context},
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

        matches: list[dict] = []
        probed = False
        if not args.no_probe:
            # Stage 1: cheap memory probe. No matches -> no LLM call.
            # Strand's wire schema is {"matches": [...], "count": N}.
            probe_res = ctx.client.probe(snippet)
            raw_matches = probe_res.get("matches", [])
            if not isinstance(raw_matches, list):
                raw_matches = []
            probed = True
            matches = [
                {"id": m.get("id"), "name": m.get("name"),
                 "archetype": m.get("archetype"), "score": m.get("score")}
                for m in raw_matches if isinstance(m, dict)
            ]

        def make_data(signal: bool) -> dict:
            return {
                "input_source": captured.source,
                "context": effective_context,
                "matched_entities": len(matches),
                "matches": matches,
                "signal": signal,
                "probed": probed,
                "snippet": snippet,
            }

        if probed and not matches:
            return no_signal_result(make_data(False))

        # Stage 2: read-only synthesis; distill=False keeps it ephemeral.
        messages = build_messages(snippet)
        if effective_context:
            messages = [{"role": "user",
                         "content": f"Context: {effective_context}\n\n{snippet}"}]
        reply = ctx.client.complete(
            messages, system_prompt=SYSTEM_PROMPT, distill=False
        ).strip()
        no_signal = is_no_signal(reply) or not reply

        if no_signal:
            return no_signal_result(make_data(False))
        return SpliceResult(text=reply, title=TITLE, data=make_data(True))
