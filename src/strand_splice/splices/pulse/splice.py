"""`pulse` splice: zero-LLM host telemetry; orchestration only (probes live in collectors.py)."""

from __future__ import annotations

import argparse
import os
from typing import Any

from strand_splice.core.contract import BaseSplice, SpliceContext, SpliceResult

from . import collectors

TITLE = "Strand: pulse"
SECTIONS = ("resources", "services", "containers", "workspace")
# CLI flag dest -> section name
FLAG_SECTIONS = {
    "resources": "resources", "services": "services",
    "containers": "containers", "git": "workspace",
}
LABELS = {
    "resources": "Resources", "services": "Services",
    "containers": "Containers", "workspace": "Workspace",
}
PROBE_LIMIT = 3
MAX_PROBE_ENTITIES = 10


def _gib(n: int) -> str:
    return f"{n / 1024 ** 3:.1f} GiB"


def _resource_rows(d: dict[str, Any]) -> list[str]:
    rows = [f"host {d['hostname'] or '?'} ({d['os']}), {d['cpu_count']} CPUs"]
    mem = d.get("memory")
    if mem:
        rows.append(
            f"RAM {_gib(mem['used_bytes'])}/{_gib(mem['total_bytes'])} ({mem['percent_used']:.0f}%)"
        )
    for disk in d.get("disks", []):
        rows.append(
            f"disk {disk['path']} {_gib(disk['used_bytes'])}/{_gib(disk['total_bytes'])} "
            f"({disk['percent_used']:.0f}%)"
        )
    for gpu in d.get("gpus") or []:
        rows.append(
            f"GPU {gpu['name']} {gpu['utilization_percent']}% "
            f"VRAM {gpu['memory_used_mb']}/{gpu['memory_total_mb']} MiB"
        )
    return rows


def _service_rows(d: dict[str, Any]) -> list[str]:
    return [f"failed {u['unit']} ({u['active']}/{u['sub']})" for u in d["failed"]] or ["no failed units"]


def _container_rows(d: dict[str, Any]) -> list[str]:
    rows = [f"{d['engine']}: {len(d['running'])} running, {len(d['exited'])} exited"]
    rows += [f"running {c['name']} [{c['image']}]" for c in d["running"]]
    rows += [f"exited {c['name']} [{c['image']}]" for c in d["exited"]]
    return rows


def _workspace_rows(d: dict[str, Any]) -> list[str]:
    head = f"{d['repo']} @ {d['branch'] or '?'}"
    if d["upstream"]:
        head += f" -> {d['upstream']}"
    if d["ahead"] or d["behind"]:
        head += f" (ahead {d['ahead']}, behind {d['behind']})"
    state = f"{d['changed']} changed, {d['untracked']} untracked" if d["dirty"] else "clean"
    return [head, state]


ROWS = {
    "resources": _resource_rows, "services": _service_rows,
    "containers": _container_rows, "workspace": _workspace_rows,
}


def render(
    collected: dict[str, dict[str, Any]], anomalies: list[str], matches: list[Any], compact: bool
) -> str:
    """Multi-section card, or with `compact` one line per section."""
    lines: list[str] = []
    for section, data in collected.items():
        label = LABELS[section]
        if not data.get("available"):
            lines.append(f"{label}: unavailable ({data.get('reason')})")
        elif compact:
            lines.append(f"{label}: " + "; ".join(ROWS[section](data)))
        else:
            lines.append(f"{label}:")
            lines += [f"  {row}" for row in ROWS[section](data)]
    if anomalies:
        if compact:
            lines.append("Anomalies: " + "; ".join(anomalies))
        else:
            lines += ["Anomalies:", *[f"  {a}" for a in anomalies]]
    if matches:
        if compact:
            lines.append("Memory: " + ", ".join(m.name for m in matches))
        else:
            lines.append("Memory:")
            for m in matches:
                row = f"  {m.name}" + (f" [{m.archetype}]" if m.archetype else "")
                if m.summary:
                    row += f" — {' '.join(m.summary.split())}"
                lines.append(row)
    return "\n".join(lines)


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
        collected = {s: collectors.COLLECTORS[s](os.getcwd()) for s in sections}
        anomalies = [a for s, d in collected.items() for a in collectors.anomalies_for(s, d)]
        matches: list[Any] = []
        if probe:
            names: list[str] = []
            for s, d in collected.items():
                names += [n for n in collectors.entities_for(s, d) if n not in names]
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
