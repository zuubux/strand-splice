# pulse

Host and workstation status in one card. No LLM is called, nothing is captured and nothing is written to Strand's
memory. Probes are stdlib plus optional CLI tools found with `shutil.which()`; a missing tool, non-zero exit, timeout
(3 s per subprocess) or malformed output marks that section `available: false` instead of failing.

```sh
splice pulse                       # everything
splice pulse --services --git      # only these sections
splice pulse --compact             # one line per section
splice pulse --probe               # also cross-reference names with Strand memory
splice --json pulse --dry-run      # no subprocess, no Strand call
```

## Flags

| Flag | Meaning |
|------|---------|
| `--resources` | Hostname, CPU count, RAM (`/proc/meminfo`), disk usage of `/` (and the working directory if it is on another filesystem; a second entry with the same `st_dev`, or the same total/used bytes as `/` such as Btrfs/ZFS subvolumes, is dropped), GPU/VRAM via `nvidia-smi` |
| `--services` | Failed systemd user units (`systemctl --user --failed --no-legend --plain`); `systemd-escape` `\xHH` escapes in unit names (`\x2d`) are decoded (`-`) everywhere, including anomalies and `--probe` queries |
| `--containers` | Running/exited containers (`podman ps -a --format json`, else `docker ps -a --format json`) |
| `--git` | `git status --porcelain=v1 -b` in the current directory (section key `workspace`) |
| `--compact` | One line per section |
| `--probe` | Cross-reference hostname, failed units, container names and repo name via `probe_matches()` (`POST /v1/memory/probe`, up to 10 names, 3 matches each, de-duplicated). Ignored by `--dry-run` |

With no section flag all four sections are collected (in the order resources, services, containers, workspace).
There are no input flags (`--text`, `--clipboard`, ...).

## Output

```
Resources:
  host box (linux), 8 CPUs
  RAM 11.4 GiB/15.3 GiB (75%)
  disk / 50.0 GiB/100.0 GiB (50%)
Services:
  failed foo.service (failed/failed)
Containers:
  podman: 1 running, 1 exited
  ...
Workspace:
  proj @ main -> origin/main (ahead 2, behind 1)
  1 changed, 1 untracked
Anomalies:
  failed unit: foo.service
```

`--dry-run`: `[dry-run] would collect host pulse (sections=..., [compact], [probe])`, `signal: false`, `matches: []`,
`probed: false`.

`--json` carries the baseline Persona keys (`intent` `"read"`, `input_source` `"none"`, `signal`, `matched_entities`,
`matches`, `snippet` = anomalies joined by `; `) plus `sections` (requested, canonical order), `compact`, `probed`,
`resources`, `services`, `containers`, `workspace` (each a dict with `available` and `reason`, or `null` when not requested)
and `anomalies` (failed units, exited containers, disks >= 90% full). `signal` is true when any section was collected or
an anomaly/match exists.

## Behaviour

- Read-only and zero-LLM: never calls `/v1/chat/completions`; `--probe` is the only Strand call. Never `quiet`.
- OS-specific probes live in `strand_splice/core/host.py` (`COLLECTORS` maps section -> function), so macOS/Windows collectors can be added without changing flags or JSON shape.

Tests: `tests/splices/test_pulse.py` (offline; `subprocess.run`, `shutil.which` and HTTP mocked).
