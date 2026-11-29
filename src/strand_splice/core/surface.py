"""Output adapters: desktop notification and stdout."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from typing import Mapping

from .contract import SpliceResult

APP_NAME = "Strand Splice"


def to_stdout(result: SpliceResult, as_json: bool = False) -> None:
    if as_json:
        payload = {"ok": result.ok, "title": result.title, "text": result.text, **result.data}
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(result.text)


def notify_available(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    if shutil.which("notify-send") is None:
        return False
    return bool(env.get("WAYLAND_DISPLAY") or env.get("DISPLAY") or env.get("DBUS_SESSION_BUS_ADDRESS"))


def to_notify(result: SpliceResult) -> bool:
    """Send a notification. Returns False (nothing shown) if it was not possible."""
    if not notify_available():
        return False
    try:
        proc = subprocess.run(
            ["notify-send", f"--app-name={APP_NAME}", result.title, result.text],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def resolve_surface(surface: str = "auto", as_json: bool = False) -> str:
    """Which surface `emit` will try first: 'stdout' or 'notify'."""
    if as_json or surface == "stdout":
        return "stdout"
    if surface == "auto" and sys.stdout.isatty():
        return "stdout"
    return "notify"


def emit(result: SpliceResult, surface: str = "auto", as_json: bool = False) -> str:
    """Deliver a result. Returns the surface actually used ('notify' or 'stdout')."""
    if as_json or surface == "stdout":
        to_stdout(result, as_json)
        return "stdout"
    if surface == "auto" and sys.stdout.isatty():
        to_stdout(result)
        return "stdout"
    if to_notify(result):
        return "notify"
    to_stdout(result)  # clean fallback when headless/unavailable
    return "stdout"
