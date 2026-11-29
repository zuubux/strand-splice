"""The contract every splice implements."""

from __future__ import annotations

import argparse
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, ClassVar, Iterable, Literal

from .config import Config


@dataclass
class SpliceResult:
    text: str
    title: str = "Strand Splice"
    ok: bool = True
    data: dict[str, Any] = field(default_factory=dict)
    # A splice may ask the CLI not to show a desktop notification (never affects
    # --json / stdout delivery, which always print the result).
    quiet: bool = False
    # Optional notification hints (ignored by stdout / --json delivery).
    timeout_ms: int | None = None  # None -> surface default (12000 ms)
    transient: bool = True
    urgency: str | None = None  # "low" | "normal" | "critical"
    icon: str | None = "strand"

    @classmethod
    def persona(
        cls,
        text: str,
        *,
        input_source: str,
        snippet: str,
        intent: Literal["read", "write"] = "read",
        signal: bool = True,
        matches: Iterable[Any] = (),
        extra: dict[str, Any] | None = None,
        **fields: Any,
    ) -> SpliceResult:
        """Build a result whose `data` always has the Persona baseline schema:
        `intent`, `input_source`, `signal` (bool), `matched_entities` (int),
        `matches` (list of dicts) and `snippet` (str), merged with splice-specific
        `extra` keys (which may not override the baseline). Other keyword
        arguments (`title`, `quiet`, `urgency`, ...) pass to `SpliceResult`."""
        match_dicts = [m.to_dict() if hasattr(m, "to_dict") else dict(m) for m in matches]
        data = {
            **(extra or {}),
            "intent": intent,
            "input_source": input_source,
            "signal": bool(signal),
            "matched_entities": len(match_dicts),
            "matches": match_dicts,
            "snippet": snippet,
        }
        return cls(text=text, data=data, **fields)


@dataclass
class SpliceContext:
    """Everything a splice receives from the CLI."""

    config: Config
    dry_run: bool = False
    json_output: bool = False
    surface: str = "auto"
    # Lazily builds a StrandClient so --dry-run splices never need the daemon.
    client_factory: Callable[[], Any] | None = None

    @property
    def client(self) -> Any:
        if self.client_factory is None:
            raise RuntimeError("No Strand client available in this context")
        return self.client_factory()


class BaseSplice(ABC):
    name: str
    description: str
    # "read" splices are ephemeral (distill=False); "write" splices intentionally
    # mutate Strand memory (distill=True).
    intent: ClassVar[Literal["read", "write"]] = "read"

    @abstractmethod
    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        """Add this splice's arguments to its subparser."""

    @abstractmethod
    def run(self, args: argparse.Namespace, ctx: SpliceContext) -> SpliceResult:
        """Execute. Honour ctx.dry_run by not calling Strand."""
