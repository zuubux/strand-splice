# recall

Search Strand's episodic memory (the session timeline). No LLM is called and nothing is captured or written: `recall` only issues
`GET /v1/memory/episodes`.

```sh
splice recall                                   # 20 most recent episodes
splice recall --days 7 --compact                # last week, one line each
splice recall --query firmware --entity Alice
splice recall --limit 50 --offset 50
splice --json recall --dry-run                  # no Strand call
```

## Flags

| Flag | Meaning |
|------|---------|
| `--query TEXT` | Narrative keyword filter (trimmed). Blank fails with `invalid_argument` |
| `--entity NAME_OR_ID` | Linked entity name, alias or numeric ID (trimmed). Blank fails with `invalid_argument` |
| `--days FLOAT` | Recency window sent as `since_days`. Must be finite and `> 0` |
| `--limit N` | Page size, `1`-`100` (default `20`) |
| `--offset N` | Rows to skip, `>= 0` (default `0`) |
| `--compact` | One line per episode |

Invalid values fail with `error_code` `invalid_argument` (exit 1). There are no input flags (`--text`, `--selection`, `--clipboard`, ...).
Global flags (`--json`, `--surface`, `--dry-run`) work as usual.

## Output

Default: one block per episode, plus `Showing A-B of TOTAL` when more rows exist:

```
[2026-03-04 10:15] (sess-a) Keychron K2 Pro [system], Alice
  Debugged the Keychron firmware.

[2026-03-01 08:00]
  Older note.
```

`--compact`:

```
2026-03-04 — Debugged the Keychron firmware. (Keychron K2 Pro, Alice)
2026-03-01 — Older note.
```

No rows: `No matching episodes in memory.` Timestamps use `timestamp`, falling back to `created_at`; unparseable values are shown raw.

`--dry-run` makes no HTTP request: `[dry-run] would list episodes (limit=N, offset=N[, filters])`, with `signal: false` and `matches: []`.

`--json` `data` (built with `SpliceResult.persona()`; same keys for every outcome, including `--dry-run`): `intent` (`"read"`), `input_source` (`"none"`),
`signal` (any episodes returned), `matched_entities` (episodes returned), `matches` (`[{"id", "timestamp", "created_at", "session_id", "narrative",
"entities": [{"id", "name", "archetype"}], "compacted"}]`), `snippet` (active filter summary such as `query=firmware, days=7`, else `""`), `total`,
`limit`, `offset`, `query`, `entity`, `days` (or `null`) and `compact`.

## Behaviour

- Read-only and zero-LLM: never calls `/v1/chat/completions`, never writes to memory, never sends `X-Strand-Allow-Private`.
- Explicit on-demand listing, so the result is never `quiet`.
- Errors (`invalid_argument`, `strand_unreachable`, `strand_upstream`, `strand_request`) exit 1; `--json` adds `error_code`.

Tests: `tests/splices/test_recall.py`, `tests/test_strand_client.py` (offline).
