"""The contract every splice implements."""

from __future__ import annotations

import argparse
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable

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

    @abstractmethod
    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        """Add this splice's arguments to its subparser."""

    @abstractmethod
    def run(self, args: argparse.Namespace, ctx: SpliceContext) -> SpliceResult:
        """Execute. Honour ctx.dry_run by not calling Strand."""
