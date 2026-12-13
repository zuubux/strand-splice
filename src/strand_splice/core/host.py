"""Host telemetry collectors and renderer shared by `pulse` and `brief` (Linux today; other OSes plug in via `COLLECTORS`).

Stdlib only, plus optional CLI tools found with `shutil.which()`. A missing tool, a non-zero
exit, a timeout or malformed output yields an "unavailable" section, never an exception.
Every collector takes the working directory and returns a JSON-safe dict that always has
`available` (bool) and `reason` (str | None), so a future macOS/Windows collector can replace
an entry in `COLLECTORS` without changing CLI flags or the JSON shape.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
from typing import Any, Callable

TIMEOUT = 3  # seconds, per subprocess
MEMINFO_PATH = "/proc/meminfo"
DISK_WARN_PERCENT = 90.0
CONTAINER_ENGINES = ("podman", "docker")
_HEX_ESCAPE = re.compile(r"\\x([0-9a-fA-F]{2})")


def unescape_unit(name: str) -> str:
    """Decode `systemd-escape` `\\xHH` sequences (e.g. `\\x2d` -> `-`) in a unit name."""
    return _HEX_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), name)


def _run(argv: list[str]) -> str | None:
    """stdout of `argv`, or None if the tool is missing, times out, or exits non-zero."""
    if not shutil.which(argv[0]):
        return None
    try:
        proc = subprocess.run(
            argv, capture_output=True, timeout=TIMEOUT, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    out = proc.stdout
    if isinstance(out, bytes):
        return out.decode("utf-8", errors="replace")
    return out if isinstance(out, str) else None


def _unavailable(reason: str, **extra: Any) -> dict[str, Any]:
    return {"available": False, "reason": reason, **extra}


# ---- resources ----
def _disk(path: str) -> dict[str, Any] | None:
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    percent = round(usage.used / usage.total * 100, 1) if usage.total else 0.0
    return {
        "path": path, "total_bytes": usage.total, "used_bytes": usage.used,
        "free_bytes": usage.free, "percent_used": percent,
    }


def _memory() -> dict[str, Any] | None:
    try:
        with open(MEMINFO_PATH, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return None
    values: dict[str, int] = {}
    for line in lines:
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            values[key.strip()] = int(parts[0]) * (1024 if len(parts) > 1 else 1)
    total = values.get("MemTotal")
    if not total:
        return None
    available = values.get("MemAvailable", values.get("MemFree", 0))
    used = max(total - available, 0)
    return {
        "total_bytes": total, "available_bytes": available, "used_bytes": used,
        "percent_used": round(used / total * 100, 1),
    }


def _gpus() -> list[dict[str, Any]] | None:
    out = _run([
        "nvidia-smi",
        "--query-gpu=name,utilization.gpu,memory.used,memory.total",
        "--format=csv,noheader,nounits",
    ])
    if out is None:
        return None
    gpus = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 4 or not parts[0]:
            continue
        try:
            util, used, total = (int(float(p)) for p in parts[1:])
        except ValueError:
            continue
        gpus.append({
            "name": parts[0], "utilization_percent": util,
            "memory_used_mb": used, "memory_total_mb": total,
        })
    return gpus


def collect_resources(cwd: str) -> dict[str, Any]:
    disks: list[dict[str, Any]] = []
    root = _disk("/")
    if root:
        disks.append(root)
    try:
        same_fs = os.stat("/").st_dev == os.stat(cwd).st_dev
    except OSError:
        same_fs = True
    if cwd != "/" and not same_fs:
        workspace = _disk(cwd)
        # Btrfs/ZFS subvolumes differ in st_dev but share one pool: identical (total, used).
        shared = root and workspace and (
            (workspace["total_bytes"], workspace["used_bytes"])
            == (root["total_bytes"], root["used_bytes"])
        )
        if workspace and not shared:
            disks.append(workspace)
    return {
        "available": True,
        "reason": None,
        "hostname": platform.node(),
        "os": platform.system().lower(),
        "cpu_count": os.cpu_count(),
        "memory": _memory(),
        "disks": disks,
        "gpus": _gpus(),
    }


# ---- services ----
def collect_services(cwd: str) -> dict[str, Any]:
    if not shutil.which("systemctl"):
        return _unavailable("systemctl not found", failed=[])
    out = _run(["systemctl", "--user", "--failed", "--no-legend", "--plain"])
    if out is None:
        return _unavailable("systemctl --user --failed did not succeed", failed=[])
    failed = []
    for line in out.splitlines():
        parts = line.replace("\u25cf", " ").split(None, 4)
        if len(parts) < 4:
            continue
        failed.append({
            "unit": unescape_unit(parts[0]), "active": parts[2], "sub": parts[3],
            "description": parts[4].strip() if len(parts) > 4 else "",
        })
    return {"available": True, "reason": None, "failed": failed}


# ---- containers ----
def _container_rows(out: str) -> list[dict[str, Any]] | None:
    """Parse a JSON array (podman) or JSON lines (docker) of containers; None if malformed."""
    text = out.strip()
    if not text:
        return []
    try:
        data = json.loads(text)
        raw = data if isinstance(data, list) else [data]
    except ValueError:
        raw = []
        for line in text.splitlines():
            try:
                raw.append(json.loads(line))
            except ValueError:
                return None
    rows = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        names = item.get("Names", item.get("Name"))
        if isinstance(names, list):
            name = str(names[0]) if names else ""
        else:
            name = str(names or "").split(",")[0]
        if not name:
            continue
        rows.append({
            "name": name,
            "image": str(item.get("Image") or ""),
            "state": str(item.get("State") or "").lower(),
            "status": str(item.get("Status") or ""),
        })
    return rows


def collect_containers(cwd: str) -> dict[str, Any]:
    engines = [e for e in CONTAINER_ENGINES if shutil.which(e)]
    if not engines:
        return _unavailable("no podman or docker found", engine=None, running=[], exited=[])
    for engine in engines:
        out = _run([engine, "ps", "-a", "--format", "json"])
        rows = _container_rows(out) if out is not None else None
        if rows is None:
            continue
        return {
            "available": True, "reason": None, "engine": engine,
            "running": [r for r in rows if r["state"] == "running"],
            "exited": [r for r in rows if r["state"] == "exited"],
        }
    return _unavailable(
        f"{' / '.join(engines)} ps did not succeed", engine=None, running=[], exited=[]
    )


# ---- workspace (git) ----
def collect_workspace(cwd: str) -> dict[str, Any]:
    if not shutil.which("git"):
        return _unavailable("git not found")
    out = _run(["git", "-c", "core.fsmonitor=false", "status", "--porcelain=v1", "-b"])
    if out is None:
        return _unavailable("not inside a git repository")
    lines = out.splitlines()
    branch, upstream, ahead, behind = None, None, 0, 0
    if lines and lines[0].startswith("## "):
        head = lines.pop(0)[3:]
        info = ""
        if head.endswith("]") and " [" in head:
            head, _, info = head[:-1].partition(" [")
        if head.startswith("No commits yet on "):
            branch = head[len("No commits yet on "):]
        elif head.startswith("HEAD (no branch)"):
            branch = "(detached)"
        else:
            branch, _, up = head.partition("...")
            upstream = up or None
        for part in info.split(","):
            word = part.strip().split()
            if len(word) == 2 and word[1].isdigit():
                if word[0] == "ahead":
                    ahead = int(word[1])
                elif word[0] == "behind":
                    behind = int(word[1])
    untracked = sum(1 for ln in lines if ln.startswith("??"))
    changed = sum(1 for ln in lines if ln.strip() and not ln.startswith("??"))
    top = _run(["git", "rev-parse", "--show-toplevel"])
    root = top.strip() if top and top.strip() else cwd
    return {
        "available": True, "reason": None, "root": root,
        "repo": os.path.basename(root.rstrip("/")) or root,
        "branch": branch, "upstream": upstream, "ahead": ahead, "behind": behind,
        "changed": changed, "untracked": untracked, "dirty": bool(lines),
    }


COLLECTORS: dict[str, Callable[[str], dict[str, Any]]] = {
    "resources": collect_resources,
    "services": collect_services,
    "containers": collect_containers,
    "workspace": collect_workspace,
}


# ---- derived: anomalies and memory-probe entities ----
def anomalies_for(section: str, data: dict[str, Any]) -> list[str]:
    """Concise issue strings for one collected section."""
    if not data.get("available"):
        return []
    if section == "services":
        return [f"failed unit: {u['unit']}" for u in data.get("failed", [])]
    if section == "containers":
        return [
            f"exited container: {c['name']}" + (f" ({c['status']})" if c["status"] else "")
            for c in data.get("exited", [])
        ]
    if section == "resources":
        return [
            f"disk {d['path']} {d['percent_used']:.0f}% used"
            for d in data.get("disks", []) if d["percent_used"] >= DISK_WARN_PERCENT
        ]
    return []


def entities_for(section: str, data: dict[str, Any]) -> list[str]:
    """Names worth cross-referencing against Strand memory."""
    if not data.get("available"):
        return []
    if section == "resources":
        return [data["hostname"]] if data.get("hostname") else []
    if section == "services":
        return [u["unit"] for u in data.get("failed", [])]
    if section == "containers":
        return [c["name"] for c in data.get("exited", []) + data.get("running", [])]
    if section == "workspace":
        return [data["repo"]] if data.get("repo") else []
    return []


LABELS = {
    "resources": "Resources", "services": "Services",
    "containers": "Containers", "workspace": "Workspace",
}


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


def _container_lines(d: dict[str, Any]) -> list[str]:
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
    "containers": _container_lines, "workspace": _workspace_rows,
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
