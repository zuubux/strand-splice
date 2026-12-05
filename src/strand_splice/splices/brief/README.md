# brief

Situational synthesis: a crisp 3-5 sentence status report built from the memory graph, recent episodes and local workstation state.

- `intent = "read"`, never `quiet`, `input_source = "none"` (no clipboard/selection capture).
- Always calls `ctx.client.complete(..., distill=False)`: briefings are ephemeral and never touch `memory.db`.
- Delivery is stdout / `--json` only; no desktop notifications.

## Inputs

| Source | Call |
|--------|------|
| Graph totals | `ctx.client.graph_stats()` (`GET /v1/memory/stats`) |
| Active entities | `ctx.client.list_entities(limit=--entities, sort="updated")` |
| Episodic trail | `ctx.client.list_episodes(since_days=--days, limit=--episodes)` |
| Host (unless `--no-host`) | `strand_splice.core.host.COLLECTORS`; anomalies = failed units, exited containers, disks >= 90% |

The state is rendered and wrapped in `<situational_context>...</situational_context>`; the system prompt (`prompt.py`) treats it strictly as data.

## Options

| Flag | Meaning |
|------|---------|
| `--days FLOAT` | Episode recency horizon (finite, > 0; default 7) |
| `--episodes N` | Max recent episodes (1-20; default 5) |
| `--entities N` | Max recently updated entities (1-20; default 8) |
| `--no-host` | Skip local telemetry (no subprocess) |
| `--no-llm` | Deterministic structured summary; no `/v1/chat/completions` call |
| `--compact` | Concise formatting |

Invalid values fail with `error_code` `invalid_argument`. `--dry-run` makes no subprocess or Strand call and prints `[dry-run] would synthesize situational brief (...)`.

## `--json` data

Baseline Persona keys (`intent`, `input_source`, `signal`, `matched_entities`, `matches`, `snippet`) plus `days`, `episodes_limit`, `entities_limit`, `include_host`, `llm_used`,
`compact`, `stats`, `recent_episodes`, `host` and `anomalies`. `matches` are the recent entity dicts; `signal` is true when entities, episodes or host telemetry are present (false on `--dry-run`);
`snippet` is the anomaly summary.

```sh
splice brief
splice brief --no-llm --compact
splice --json brief --no-host --days 2
```
