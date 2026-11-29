"""Input readers: explicit text, stdin, Wayland primary selection, clipboard."""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from typing import TextIO


DEFAULT_MAX_CHARS = 4000


class CaptureError(Exception):
    """Input could not be obtained."""


def from_text(text: str) -> str:
    if not text.strip():
        raise CaptureError("--text was empty")
    return text


def from_stdin(stream: TextIO | None = None) -> str:
    stream = stream or sys.stdin
    data = stream.read()
    if not data.strip():
        raise CaptureError("stdin was empty")
    return data


def _wl_paste(extra: list[str], what: str) -> str:
    if shutil.which("wl-paste") is None:
        raise CaptureError(f"wl-paste not found; install wl-clipboard to read the {what}")
    try:
        proc = subprocess.run(
            ["wl-paste", *extra, "--no-newline"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CaptureError(f"wl-paste failed: {exc}") from exc
    if proc.returncode != 0 or not proc.stdout.strip():
        raise CaptureError(f"The {what} is empty or unavailable")
    return proc.stdout


def from_primary() -> str:
    return _wl_paste(["--primary"], "primary selection")


def from_clipboard() -> str:
    return _wl_paste([], "clipboard")


def add_input_arguments(parser: argparse.ArgumentParser) -> None:
    """Standard input flags a splice can opt into."""
    group = parser.add_argument_group("input (first match wins)")
    group.add_argument("--text", help="Use this text as input ('-' reads stdin)")
    group.add_argument("--stdin", dest="stdin", action="store_true", help="Read input from stdin")
    group.add_argument("--primary", action="store_true", help="Read the Wayland primary selection")
    group.add_argument("--clipboard", action="store_true", help="Read the Wayland clipboard")


def normalize(text: str, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """Strip trailing whitespace per line, collapse runs of blank lines to one,
    trim the ends and clamp to `max_chars`, so an accidental full-page selection
    cannot overwhelm probe() or completions."""
    text = re.sub(r"[ \t\r\f\v]+(?=\n|$)", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if max_chars > 0 and len(text) > max_chars:
        text = text[:max_chars].rstrip()
    return text


def capture(args: argparse.Namespace, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """Resolve input per flags set by `add_input_arguments`, normalised and
    clamped to `max_chars` (`Config.max_input_chars`)."""
    return normalize(_capture_raw(args), max_chars)


def _capture_raw(args: argparse.Namespace) -> str:
    if getattr(args, "text", None) is not None:
        return from_stdin() if args.text == "-" else from_text(args.text)
    if getattr(args, "stdin", False):
        return from_stdin()
    if getattr(args, "primary", False):
        return from_primary()
    if getattr(args, "clipboard", False):
        return from_clipboard()
    raise CaptureError("No input given: use --text, --stdin, --primary or --clipboard")
