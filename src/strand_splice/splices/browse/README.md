# browse

Enumerate what Strand's memory holds. No LLM is called and nothing is captured or written: `browse` only issues
`GET /v1/memory/entities` (or `GET /v1/memory/stats` with `--stats`).

```sh
splice browse                                   # 20 most recently updated entities
splice browse --archetype person --sort name
splice browse --min-confidence 0.7 --limit 50 --offset 50
splice browse --stats                           # totals + archetype counts
splice --json browse --dry-run                  # no Strand call
```

## Flags

| Flag | Meaning |
|------|---------|
| `--archetype NAME` | Only this archetype (trimmed, case-insensitive; sent lowercase). Blank fails with `invalid_argument` |
| `--min-confidence FLOAT` | Only entities with confidence `>=` FLOAT. Must be finite, `0.0`-`1.0` |
| `--limit N` | Page size, `1`-`100` (default `20`) |
| `--offset N` | Rows to skip, `>= 0` (default `0`) |
| `--sort {updated,confidence,name}` | Sort order (default `updated`) |
| `--stats` | Show graph totals (entities, edges, episodes, per-archetype counts) instead of entity rows |

Invalid values fail with `error_code` `invalid_argument` (exit 1). Unlike `react`/`dossier`, there are no input flags
(`--text`, `--selection`, `--clipboard`, ...). Global flags (`--json`, `--surface`, `--dry-run`) work as usual.

## Output

Entities, one per line (parts omitted when absent), plus `Showing A-B of TOTAL` when more rows exist:

```
Keychron K2 Pro [system] (conf 0.60, 2 edges) — Wireless keyboard.
Alice [person] (1 edge)
```

Empty memory: `No entities in memory.` With `--stats`:

```
Entities: 12, edges: 30, episodes: 4
By archetype: system 9, person 3
```

`--dry-run` makes no HTTP request: `[dry-run] would list entities (limit=N, offset=N, sort=S[, filters])` or
`[dry-run] would fetch graph stats`, with `signal: false` and `matches: []`.

`--json` `data` (built with `SpliceResult.persona()`; same keys for every outcome, including `--dry-run` and `--stats`):
`intent` (`"read"`), `input_source` (`"none"`), `signal` (any entities returned; with `--stats`, `stats.entities > 0`),
`matched_entities`, `matches` (`[{"id", "name", "archetype", "summary", "confidence", "origin", "updated_at", "edge_count"}]`;
empty with `--stats`), `snippet` (active filter summary such as `archetype=person, min_confidence=0.7`, else `""`), `total`
(all matching entities; the entity total with `--stats`), `limit`, `offset`, `sort`, `archetype` (lowercase or `null`),
`min_confidence` (or `null`), `stats_mode` and `stats` (`{"entities", "edges", "episodes", "by_archetype"}` or `null`).

## Behaviour

- Read-only and zero-LLM: never calls `/v1/chat/completions`, never writes to memory, never sends `X-Strand-Allow-Private`.
- Explicit on-demand listing, so the result is never `quiet`.
- Errors (`invalid_argument`, `strand_unreachable`, `strand_upstream`, `strand_request`) exit 1; `--json` adds `error_code`.

Tests: `tests/splices/test_browse.py` (offline).
