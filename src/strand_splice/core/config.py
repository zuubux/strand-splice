"""Configuration resolution.

strand-splice is a black-box consumer of Strand's UNIX socket API. It never
reads Strand's config files or database paths: every setting comes from the
environment, CLI flags, or strand-splice's own config file.
"""

from __future__ import annotations

import json
import os
import tempfile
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


def _norm_name(name: Any) -> str:
    return name.strip().lower() if isinstance(name, str) else ""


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
    splice: dict[str, Any] = field(default_factory=dict, repr=False)  # raw config may hold api_key
    disabled_splices: frozenset[str] = frozenset()

    def is_splice_enabled(self, name: str) -> bool:
        return _norm_name(name) not in self.disabled_splices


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


def _disabled_set(cfg: Mapping[str, Any]) -> frozenset[str]:
    """Lowercased, trimmed names from `disabled_splices`; non-lists and non-strings are ignored."""
    raw = cfg.get("disabled_splices")
    if not isinstance(raw, list):
        return frozenset()
    return frozenset(n for n in (_norm_name(v) for v in raw) if n)


def _build_config(env: Mapping[str, str], splice_cfg: dict[str, Any]) -> Config:
    timeout = splice_cfg.get("timeout", 120.0)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        timeout = 120.0
    return Config(
        socket_path=resolve_socket_path(env),
        tcp_url=resolve_tcp_url(env),
        api_key=resolve_api_key(env, splice_cfg),
        model=resolve_model(env, splice_cfg),
        timeout=float(timeout),
        max_input_chars=_pos_int(splice_cfg, "max_input_chars", DEFAULT_MAX_INPUT_CHARS),
        splice=splice_cfg,
        disabled_splices=_disabled_set(splice_cfg),
    )


def load_config(env: Mapping[str, str] | None = None) -> Config:
    env = os.environ if env is None else env
    return _build_config(env, _load_json(splice_config_path()))


def _backup_if_malformed(target: Path) -> None:
    """If `target` exists but is not a valid JSON object, keep a `.bak` copy (0600)
    so the rewrite cannot silently destroy the user's hand edits."""
    try:
        raw = target.read_bytes()
    except OSError:
        return
    try:
        ok = isinstance(json.loads(raw.decode("utf-8")), dict)
    except ValueError:
        ok = False
    if ok:
        return
    backup = target.with_name(target.name + ".bak")
    fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(raw)


def set_splice_enabled(name: str, enabled: bool, *, path: Path | None = None) -> Config:
    """Persist a splice's enabled state in `config.json` (default
    `~/.config/strand-splice/config.json`) and return the reloaded `Config`.

    Atomic (temp file + `os.replace`); directory is 0700, file 0600; every other
    existing key is preserved. `disabled_splices` is stored sorted and lowercase."""
    key = _norm_name(name)
    if not key:
        raise ValueError("splice name must be a non-empty string")
    target = Path(path) if path is not None else splice_config_path()
    data = _load_json(target)
    _backup_if_malformed(target)
    disabled = set(_disabled_set(data))
    if enabled:
        disabled.discard(key)
    else:
        disabled.add(key)
    data["disabled_splices"] = sorted(disabled)

    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(target.parent, 0o700)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".config-", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.chmod(target, 0o600)
    return _build_config(os.environ, data)
