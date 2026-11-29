"""Configuration resolution.

strand-splice is a black-box consumer of Strand's UNIX socket API. It never
reads Strand's config files or database paths: every setting comes from the
environment, CLI flags, or strand-splice's own config file.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8088
DEFAULT_MAX_INPUT_CHARS = 4000


def _home() -> Path:
    return Path(os.path.expanduser("~"))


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
    api_key: str | None = field(default=None, repr=False)  # never leak the bearer token
    model: str | None = None
    timeout: float = 120.0
    max_input_chars: int = DEFAULT_MAX_INPUT_CHARS
    notify_replace_id: int | None = None
    splice: dict[str, Any] = field(default_factory=dict, repr=False)  # raw config may hold api_key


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


def resolve_api_key(env: Mapping[str, str], splice_cfg: Mapping[str, Any]) -> str | None:
    """STRAND_API_KEY > splice config `api_key` > None (UDS uses 0600 perms)."""
    key = env.get("STRAND_API_KEY")
    if key:
        return key
    return _str_value(splice_cfg, "api_key")


def _str_value(cfg: Mapping[str, Any], *names: str) -> str | None:
    for name in names:
        value = cfg.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def resolve_model(env: Mapping[str, str], splice_cfg: Mapping[str, Any]) -> str | None:
    """Splice override: STRAND_SPLICE_MODEL > splice config `model` > None.

    (The --model CLI flag is applied on top by the CLI.) None means Strand's own
    `model_default` applies."""
    explicit = env.get("STRAND_SPLICE_MODEL")
    if explicit and explicit.strip():
        return explicit.strip()
    return _str_value(splice_cfg, "model")


def _pos_int(cfg: Mapping[str, Any], name: str, default: int) -> int:
    value = cfg.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return default
    return value


def _opt_pos_int(cfg: Mapping[str, Any], name: str) -> int | None:
    value = cfg.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def load_config(env: Mapping[str, str] | None = None) -> Config:
    env = os.environ if env is None else env
    splice_cfg = _load_json(splice_config_path())
    timeout = splice_cfg.get("timeout", 120.0)
    if not isinstance(timeout, (int, float)) or timeout <= 0:
        timeout = 120.0
    return Config(
        socket_path=resolve_socket_path(env),
        tcp_url=resolve_tcp_url(env),
        api_key=resolve_api_key(env, splice_cfg),
        model=resolve_model(env, splice_cfg),
        timeout=float(timeout),
        max_input_chars=_pos_int(splice_cfg, "max_input_chars", DEFAULT_MAX_INPUT_CHARS),
        notify_replace_id=_opt_pos_int(splice_cfg, "notify_replace_id"),
        splice=splice_cfg,
    )
