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
        add_input_arguments(parser)  # --text / --stdin / --primary / --clipboard

    def run(self, args: argparse.Namespace, ctx: SpliceContext) -> SpliceResult:
        text = capture(args)  # raises CaptureError on missing/empty input
        if ctx.dry_run:  # never touch Strand in dry-run
            return SpliceResult(text=f"[dry-run] would send: {text}", title="Template")
        reply = ctx.client.complete(
            [{"role": "user", "content": text}], system_prompt=SYSTEM_PROMPT
        )
        return SpliceResult(text=reply.strip(), title="Template")
