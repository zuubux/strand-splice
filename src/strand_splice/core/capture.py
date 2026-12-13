"""Input readers: explicit text, stdin, Wayland primary selection, clipboard (with tesseract OCR for images)."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO


DEFAULT_MAX_CHARS = 4000
MAX_IMAGE_BYTES = 20 * 1024 * 1024  # 20 MiB cap on any image handed to OCR

IMAGE_ERROR = "Clipboard contains an image, not text"


class CaptureError(Exception):
    """Input could not be obtained.

    `code` is a stable machine-readable reason (`--json` emits it as `error_code`):
    `empty_input`, `image_no_ocr`, `image_too_large`, `capture_failed`, or the
    generic `capture_error`."""

    code: str = "capture_error"

    def __init__(self, message: str = "", code: str | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code


@dataclass(frozen=True)
class CaptureResult:
    """Captured input plus provenance.

    `source` is one of "text", "stdin", "selection", "clipboard", "image-ocr"."""

    text: str
    source: str
    mime_type: str | None = None


def from_text(text: str) -> str:
    if not text.strip():
        raise CaptureError("--text was empty", "empty_input")
    return text


def from_stdin(stream: TextIO | None = None) -> str:
    stream = stream or sys.stdin
    data = stream.read()
    if not data.strip():
        raise CaptureError("stdin was empty", "empty_input")
    return data


_TEXT_TYPES = {"text/plain", "utf8_string", "string", "text"}


def _is_text_type(mime: str) -> bool:
    return mime.split(";", 1)[0].strip().lower() in _TEXT_TYPES


class _EmptyCapture(CaptureError):
    """Selection/clipboard is empty or unavailable (eligible for fallback)."""

    code = "empty_input"


def _decode(data: object) -> str:
    """Subprocess output as text; invalid UTF-8 becomes U+FFFD, never an exception."""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data if isinstance(data, str) else ""


def _read_bounded(argv: list[str], limit: int, timeout: float) -> tuple[int, bytes]:
    """Run `argv`, reading at most `limit + 1` bytes of stdout. If more than `limit`
    bytes arrive the child is killed and `image_too_large` is raised, so an oversized
    stream is never buffered in full. Returns (returncode, stdout)."""
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    timed_out = threading.Event()

    def expire() -> None:
        timed_out.set()
        proc.kill()

    timer = threading.Timer(timeout, expire)
    timer.start()
    try:
        data = proc.stdout.read(limit + 1) if proc.stdout is not None else b""
        if len(data) > limit:
            raise _too_large()
        proc.wait()
        if timed_out.is_set():
            raise subprocess.TimeoutExpired(argv, timeout)
        return proc.returncode, data
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
        if proc.stdout is not None:
            proc.stdout.close()
        proc.wait()


def _list_types(extra: list[str], what: str) -> list[str]:
    try:
        proc = subprocess.run(
            ["wl-paste", *extra, "--list-types"],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CaptureError(f"wl-paste failed: {exc}", "capture_failed") from exc
    if proc.returncode != 0:
        raise _EmptyCapture(f"The {what} is empty or unavailable")
    return [t.strip() for t in _decode(proc.stdout).splitlines() if t.strip()]


_IMAGE_PREFERENCE = ("image/png", "image/jpeg", "image/webp", "image/tiff", "image/bmp")


def _image_type(types: list[str]) -> str | None:
    """The preferred image/* MIME type if the offer has an image but no text.

    Order is deterministic: png, jpeg, webp, tiff, bmp, then the first other image/*."""
    if any(_is_text_type(t) for t in types):
        return None
    images = [t.split(";", 1)[0].strip() for t in types if t.lower().startswith("image/")]
    for preferred in _IMAGE_PREFERENCE:
        for t in images:
            if t.lower() == preferred:
                return t
    return images[0] if images else None


def _too_large() -> CaptureError:
    return CaptureError(
        f"Image is larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MiB; refusing to OCR",
        "image_too_large",
    )


def _ocr_image(extra: list[str], mime: str, max_chars: int) -> str:
    """OCR the clipboard image with the `tesseract` CLI. Returns normalised,
    clamped text, or "" on any failure."""
    try:
        rc, img = _read_bounded(["wl-paste", *extra, "--type", mime], MAX_IMAGE_BYTES, 5)
        if rc != 0 or not img:
            return ""
        ocr = subprocess.run(
            ["tesseract", "stdin", "stdout", "quiet"],
            input=img,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if ocr.returncode != 0:
        return ""
    out = ocr.stdout
    if isinstance(out, bytes):
        out = out.decode("utf-8", errors="replace")
    return normalize(out or "", max_chars)


_IMAGE_EXT_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}


def _has_uri_list(types: list[str]) -> bool:
    """True if the offer has `text/uri-list` but no text type and no image/* type."""
    if any(_is_text_type(t) for t in types) or _image_type(types) is not None:
        return False
    return any(t.split(";", 1)[0].strip().lower() == "text/uri-list" for t in types)


def _uri_list_image(extra: list[str]) -> tuple[Path, str] | None:
    """Read `text/uri-list` and return (path, mime) for the first non-comment
    `file://` URI if it is an existing local image file, else None."""
    try:
        proc = subprocess.run(
            ["wl-paste", *extra, "--type", "text/uri-list"],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    for line in _decode(proc.stdout).splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parsed = urllib.parse.urlparse(line)
        if parsed.scheme != "file" or parsed.netloc not in ("", "localhost"):
            return None
        path = Path(urllib.request.url2pathname(parsed.path))
        mime = _IMAGE_EXT_MIME.get(path.suffix.lower())
        if mime is None:
            return None
        try:
            if not path.is_file():
                return None
        except OSError:
            return None
        return path, mime
    return None


def _ocr_file(path: Path, max_chars: int) -> str:
    """OCR a local image file with the `tesseract` CLI. Returns normalised,
    clamped text, or "" on any failure. Raises `CaptureError` for non-regular or
    oversized files. The absolute resolved path is always passed so a name
    starting with `-` can never be read as a tesseract flag."""
    try:
        resolved = path.resolve()
        st = os.stat(resolved)
    except OSError:
        return ""
    if not stat.S_ISREG(st.st_mode):
        raise CaptureError("Image path is not a regular file", "capture_failed")
    if st.st_size > MAX_IMAGE_BYTES:
        raise _too_large()
    try:
        ocr = subprocess.run(
            ["tesseract", str(resolved), "stdout", "quiet"],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if ocr.returncode != 0:
        return ""
    out = ocr.stdout
    if isinstance(out, bytes):
        out = out.decode("utf-8", errors="replace")
    return normalize(out or "", max_chars)


def _read_wl(
    extra: list[str], what: str, source: str, *, ocr: bool = False,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> CaptureResult:
    if shutil.which("wl-paste") is None:
        raise CaptureError(
            f"wl-paste not found; install wl-clipboard to read the {what}", "capture_failed"
        )
    types = _list_types(extra, what)
    image_mime = _image_type(types)
    if image_mime is not None:
        if ocr and shutil.which("tesseract") is not None:
            text = _ocr_image(extra, image_mime, max_chars)
            if text:
                return CaptureResult(text=text, source="image-ocr", mime_type=image_mime)
        raise CaptureError(IMAGE_ERROR, "image_no_ocr")
    if _has_uri_list(types):
        found = _uri_list_image(extra)
        if found is not None:
            path, mime = found
            if ocr and shutil.which("tesseract") is not None:
                text = _ocr_file(path, max_chars)
                if text:
                    return CaptureResult(text=text, source="image-ocr", mime_type=mime)
            raise CaptureError(IMAGE_ERROR, "image_no_ocr")
    try:
        proc = subprocess.run(
            ["wl-paste", *extra, "--no-newline"],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CaptureError(f"wl-paste failed: {exc}", "capture_failed") from exc
    text = _decode(proc.stdout)
    if proc.returncode != 0 or not text.strip():
        raise _EmptyCapture(f"The {what} is empty or unavailable")
    return CaptureResult(text=text, source=source)


def from_primary() -> str:
    return _read_wl(["--primary"], "primary selection", "selection").text


def from_clipboard() -> str:
    return _read_wl([], "clipboard", "clipboard").text


def add_input_arguments(parser: argparse.ArgumentParser) -> None:
    """Standard input flags a splice can opt into."""
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--text", help="Use this text as input ('-' reads stdin)")
    group.add_argument("--stdin", dest="stdin", action="store_true", help="Read input from stdin")
    group.add_argument(
        "--primary", "--selection", dest="primary", action="store_true",
        help="Read the Wayland primary selection (--selection is an alias)",
    )
    group.add_argument("--clipboard", action="store_true", help="Read the Wayland clipboard")
    group.add_argument(
        "--selection-or-clipboard", dest="selection_or_clipboard", action="store_true",
        help="Read the primary selection, falling back to the clipboard if it is empty",
    )
    parser.add_argument(
        "--no-ocr", dest="no_ocr", action="store_true", default=False,
        help="Do not OCR image clipboards with tesseract; fail instead",
    )


def frame_untrusted(text: str, tag: str = "untrusted_capture") -> str:
    """Wrap captured text in `<tag>` delimiters; any opening/closing spelling of the
    tag inside the text (any case, inner spaces, attributes) is defanged."""
    safe = re.sub(rf"<\s*(/?)\s*{re.escape(tag)}", rf"<\1{tag}_", text, flags=re.I)
    return f"<{tag}>\n{safe}\n</{tag}>"


def normalize(text: str, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """Strip trailing whitespace per line, collapse runs of blank lines to one,
    trim the ends and clamp to `max_chars`, so an accidental full-page selection
    cannot overwhelm probe() or completions."""
    # Linear: split on newlines and rstrip each line (a regex with a trailing
    # lookahead is quadratic on long whitespace runs).
    lines = [line.rstrip(" \t\r\f\v") for line in text.split("\n")]
    out: list[str] = []
    blanks = 0
    for line in lines:
        if line:
            blanks = 0
        else:
            blanks += 1
            if blanks > 1:
                continue
        out.append(line)
    text = "\n".join(out).strip()
    if max_chars > 0 and len(text) > max_chars:
        text = text[:max_chars].rstrip()
    return text


def capture(args: argparse.Namespace, max_chars: int = DEFAULT_MAX_CHARS) -> CaptureResult:
    """Resolve input per flags set by `add_input_arguments`, normalised and
    clamped to `max_chars` (`Config.max_input_chars`)."""
    raw = _capture_raw(args, max_chars)
    return CaptureResult(
        text=normalize(raw.text, max_chars), source=raw.source, mime_type=raw.mime_type
    )


def capture_text(args: argparse.Namespace, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """Like `capture()` for callers that only need the text."""
    return capture(args, max_chars).text


def _capture_raw(args: argparse.Namespace, max_chars: int) -> CaptureResult:
    ocr = not getattr(args, "no_ocr", False)
    if getattr(args, "text", None) is not None:
        if args.text == "-":
            return CaptureResult(text=from_stdin(), source="stdin")
        return CaptureResult(text=from_text(args.text), source="text")
    if getattr(args, "stdin", False):
        return CaptureResult(text=from_stdin(), source="stdin")
    if getattr(args, "primary", False):
        return _read_wl(["--primary"], "primary selection", "selection", ocr=ocr, max_chars=max_chars)
    if getattr(args, "clipboard", False):
        return _read_wl([], "clipboard", "clipboard", ocr=ocr, max_chars=max_chars)
    if getattr(args, "selection_or_clipboard", False):
        try:
            return _read_wl(["--primary"], "primary selection", "selection", ocr=ocr, max_chars=max_chars)
        except _EmptyCapture:
            return _read_wl([], "clipboard", "clipboard", ocr=ocr, max_chars=max_chars)
    raise CaptureError(
        "No input given: use --text, --stdin, --selection, --clipboard or --selection-or-clipboard",
        "empty_input",
    )
