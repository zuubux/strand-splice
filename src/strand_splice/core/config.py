"""Configuration resolution.

Everything here is read-only with respect to Strand: we only *read* Strand's
config file (if readable) to pick up an optional bearer token.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8088


def _home() -> Path:
    return Path(os.path.expanduser("~"))


def strand_config_path() -> Path:
    return _home() / ".config" / "strand" / "config.json"


def strand_db_uri() -> str:
    """Read-only SQLite URI for Strand's memory DB (never opened for write)."""
    return f"file:{_home() / '.config' / 'strand' / 'memory.db'}?mode=ro"


def splice_config_path() -> Path:
    return _home() / ".config" / "strand-splice" / "config.json"


def _load_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


@dataclass(frozen=True)
class Config:
    socket_path: str | None
    tcp_url: str
    api_key: str | None = None
    timeout: float = 120.0
    splice: dict[str, Any] = field(default_factory=dict)

    @property
    def db_uri(self) -> str:
        return strand_db_uri()


def resolve_socket_path(env: Mapping[str, str]) -> str | None:
    """Explicit STRAND_SOCKET_PATH wins; otherwise the XDG default if it exists."""
    explicit = env.get("STRAND_SOCKET_PATH")
    if explicit:
        return explicit
    runtime = env.get("XDG_RUNTIME_DIR")
    if runtime:
        candidate = Path(runtime) / "strand" / "strand.sock"
        if candidate.exists():
            return str(candidate)
    return None


def resolve_tcp_url(env: Mapping[str, str]) -> str:
    host = env.get("STRAND_HOST") or DEFAULT_HOST
    port = env.get("STRAND_PORT") or str(DEFAULT_PORT)
    return f"http://{host}:{port}"


def resolve_api_key(env: Mapping[str, str], strand_cfg: Mapping[str, Any]) -> str | None:
    key = env.get("STRAND_API_KEY")
    if key:
        return key
    for name in ("api_key", "STRAND_API_KEY"):
        value = strand_cfg.get(name)
        if isinstance(value, str) and value:
            return value
    return None


def load_config(env: Mapping[str, str] | None = None) -> Config:
    env = os.environ if env is None else env
    splice_cfg = _load_json(splice_config_path())
    timeout = splice_cfg.get("timeout", 120.0)
    if not isinstance(timeout, (int, float)) or timeout <= 0:
        timeout = 120.0
    return Config(
        socket_path=resolve_socket_path(env),
        tcp_url=resolve_tcp_url(env),
        api_key=resolve_api_key(env, _load_json(strand_config_path())),
        timeout=float(timeout),
        splice=splice_cfg,
    )
