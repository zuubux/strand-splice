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
DEFAULT_TIMEOUT_MS = 12000
URGENCIES = ("low", "normal", "critical")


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


def build_notify_command(result: SpliceResult, replace_id: int | None = None) -> list[str]:
    """The notify-send argv (Plasma-friendly: named app, transient, timed).

    `--replace-id` is only added when `replace_id` is explicitly set; KDE Plasma
    can drop toasts that reuse a replace id."""
    timeout = DEFAULT_TIMEOUT_MS if result.timeout_ms is None else result.timeout_ms
    cmd = ["notify-send", f"--app-name={APP_NAME}"]
    if result.transient:
        cmd.append("--transient")
    if replace_id is not None:
        cmd.append(f"--replace-id={replace_id}")
    cmd += ["-t", str(timeout)]
    if result.urgency in URGENCIES:
        cmd += ["-u", result.urgency]
    if result.icon:
        cmd += ["-i", result.icon]
    cmd += [result.title, result.text]
    return cmd


def to_notify(result: SpliceResult, replace_id: int | None = None) -> bool:
    """Send a notification. Returns False (nothing shown) if it was not possible,
    including when notify-send exits non-zero (e.g. it rejects a flag)."""
    if not notify_available():
        return False
    try:
        proc = subprocess.run(
            build_notify_command(result, replace_id),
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


def emit(
    result: SpliceResult,
    surface: str = "auto",
    as_json: bool = False,
    replace_id: int | None = None,
) -> str:
    """Deliver a result. Returns the surface actually used ('notify' or 'stdout')."""
    if as_json or surface == "stdout":
        to_stdout(result, as_json)
        return "stdout"
    if surface == "auto" and sys.stdout.isatty():
        to_stdout(result)
        return "stdout"
    if to_notify(result, replace_id):
        return "notify"
    to_stdout(result)  # clean fallback when headless/unavailable
    return "stdout"
