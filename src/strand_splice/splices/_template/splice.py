"""Template splice: copy, rename `name`, change SYSTEM_PROMPT and the result."""

from __future__ import annotations

import argparse

from strand_splice.core.capture import add_input_arguments, capture
from strand_splice.core.contract import BaseSplice, SpliceContext, SpliceResult

SYSTEM_PROMPT = "Reply with a one-sentence summary of the user's text."


class Splice(BaseSplice):
    name = "template"  # the CLI subcommand name
    description = "Starter splice: summarise the input in one sentence"

    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        add_input_arguments(parser)  # --text/--stdin/--selection/--clipboard/--selection-or-clipboard/--no-ocr

    def run(self, args: argparse.Namespace, ctx: SpliceContext) -> SpliceResult:
        captured = capture(args, ctx.config.max_input_chars)  # CaptureResult; raises CaptureError
        # Persona-ready metadata: deterministic provenance, never prose to parse.
        data = {"input_source": captured.source, "snippet": captured.text}
        if ctx.dry_run:  # never touch Strand in dry-run
            return SpliceResult(
                text=f"[dry-run] would send: {captured.text}", title="Template",
                data={**data, "dry_run": True},
            )
        reply = ctx.client.complete(
            [{"role": "user", "content": captured.text}], system_prompt=SYSTEM_PROMPT
        )
        return SpliceResult(text=reply.strip(), title="Template", data=data)
