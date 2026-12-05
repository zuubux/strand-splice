"""Output adapter: stdout (prose) or stdout (JSON).

Desktop notifications are intentionally not handled here: splices are stateless
CLI tools, and toasts belong to the higher-level Bridge / HUD consumer that reads
`--json`."""

from __future__ import annotations

import json

from .contract import SpliceResult

SURFACES = ("auto", "stdout")
DEPRECATED_SURFACES = ("notify",)  # accepted on the CLI, mapped to stdout


def to_stdout(result: SpliceResult, as_json: bool = False) -> None:
    if as_json:
        payload = {"ok": result.ok, "title": result.title, "text": result.text, **result.data}
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(result.text)


def resolve_surface(surface: str = "auto", as_json: bool = False) -> str:
    """The surface `emit` uses. Always 'stdout' (`auto`, `stdout`, `--json` and the
    deprecated `notify` alias all deliver to stdout)."""
    return "stdout"


def emit(result: SpliceResult, surface: str = "auto", as_json: bool = False) -> str:
    """Deliver a result to stdout. Returns the surface used ('stdout')."""
    to_stdout(result, as_json)
    return "stdout"
