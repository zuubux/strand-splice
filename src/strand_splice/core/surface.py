"""Output adapter: stdout (prose) or stdout (JSON).

Desktop notifications are intentionally not handled here: splices are stateless
CLI tools, and toasts belong to the higher-level Bridge / HUD consumer that reads
`--json`."""

from __future__ import annotations

import json
import re

from .contract import SpliceResult

SURFACES = ("auto", "stdout")
DEPRECATED_SURFACES = ("notify",)  # accepted on the CLI, mapped to stdout


# CSI (ESC [ ... final), OSC (ESC ] ... BEL/ST), other two-byte ESC sequences, and
# raw C0/C1 control bytes other than tab/newline.
_ANSI = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?"
    r"|\x1b[PX^_][^\x1b]*(?:\x1b\\)?"
    r"|\x1b[@-Z\\-_]"
    r"|\x9b[0-?]*[ -/]*[@-~]"
)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def sanitize_text(text: str) -> str:
    """Remove terminal escape sequences and control characters (keeps tab/newline) so
    untrusted memory or model text cannot manipulate the terminal."""
    return _CONTROL.sub("", _ANSI.sub("", text))


def to_stdout(result: SpliceResult, as_json: bool = False) -> None:
    if as_json:
        payload = {"ok": result.ok, "title": result.title, "text": result.text, **result.data}
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(sanitize_text(result.text))


def resolve_surface(surface: str = "auto", as_json: bool = False) -> str:
    """The surface `emit` uses. Always 'stdout' (`auto`, `stdout`, `--json` and the
    deprecated `notify` alias all deliver to stdout)."""
    return "stdout"


def emit(result: SpliceResult, surface: str = "auto", as_json: bool = False) -> str:
    """Deliver a result to stdout. Returns the surface used ('stdout')."""
    to_stdout(result, as_json)
    return "stdout"
