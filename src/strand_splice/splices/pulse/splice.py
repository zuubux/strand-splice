"""`pulse` splice: zero-LLM host telemetry; orchestration only (probes and rendering live in core/host.py)."""

from __future__ import annotations

import argparse
import os
from typing import Any

from strand_splice.core import host
from strand_splice.core.contract import BaseSplice, SpliceContext, SpliceResult
from strand_splice.core.host import render

TITLE = "Strand: pulse"
SECTIONS = ("resources", "services", "containers", "workspace")
# CLI flag dest -> section name
FLAG_SECTIONS = {
    "resources": "resources", "services": "services",
    "containers": "containers", "git": "workspace",
}
PROBE_LIMIT = 3
MAX_PROBE_ENTITIES = 10


class Splice(BaseSplice):
    name = "pulse"
    description = "Host and workstation status (resources, services, containers, git) without an LLM"
    intent = "read"

    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--resources", action="store_true",
                            help="Hostname, CPU, RAM, disk and GPU/VRAM")
        parser.add_argument("--services", action="store_true",
                            help="Failed systemd user services")
        parser.add_argument("--containers", action="store_true",
                            help="Running and exited podman/docker containers")
        parser.add_argument("--git", action="store_true",
                            help="Git status of the current working directory")
        parser.add_argument("--compact", action="store_true", help="One line per section")
        parser.add_argument(
            "--probe", action="store_true", default=False,
            help="Cross-reference hostname, failed units, containers and repo with Strand memory",
        )

    def run(self, args: argparse.Namespace, ctx: SpliceContext) -> SpliceResult:
        chosen = {s for flag, s in FLAG_SECTIONS.items() if getattr(args, flag, False)}
        sections = [s for s in SECTIONS if s in chosen] if chosen else list(SECTIONS)
        compact = bool(getattr(args, "compact", False))
        probe = bool(getattr(args, "probe", False))

        def result(
            text: str, *, signal: bool, matches: list[Any] | None = None, probed: bool = False,
            collected: dict[str, dict[str, Any]] | None = None,
            anomalies: list[str] | None = None, snippet: str = "",
        ) -> SpliceResult:
            collected = collected or {}
            return SpliceResult.persona(
                text, title=TITLE, input_source="none", snippet=snippet, signal=signal,
                matches=matches or [],
                extra={
                    "sections": sections, "compact": compact, "probed": probed,
                    **{s: collected.get(s) for s in SECTIONS},
                    "anomalies": list(anomalies or []),
                },
            )

        if ctx.dry_run:  # no subprocess, no Strand call
            flags = (", compact" if compact else "") + (", probe" if probe else "")
            return result(
                f"[dry-run] would collect host pulse (sections={','.join(sections)}{flags})",
                signal=False,
            )

        # Read-only and zero-LLM: local probes, plus POST /v1/memory/probe only with --probe.
        collected = {s: host.COLLECTORS[s](os.getcwd()) for s in sections}
        anomalies = [a for s, d in collected.items() for a in host.anomalies_for(s, d)]
        matches: list[Any] = []
        if probe:
            names: list[str] = []
            for s, d in collected.items():
                names += [n for n in host.entities_for(s, d) if n not in names]
            seen: set[Any] = set()
            for n in names[:MAX_PROBE_ENTITIES]:
                for m in ctx.client.probe_matches(n, limit=PROBE_LIMIT):
                    key = m.id if m.id is not None else m.name.casefold()
                    if key not in seen:
                        seen.add(key)
                        matches.append(m)
        any_collected = any(d.get("available") for d in collected.values())
        return result(
            render(collected, anomalies, matches, compact),
            signal=any_collected or bool(anomalies) or bool(matches),
            matches=matches, probed=probe, collected=collected, anomalies=anomalies,
            snippet="; ".join(anomalies),
        )
