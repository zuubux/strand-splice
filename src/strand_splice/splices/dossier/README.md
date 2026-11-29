# dossier

Look up what Strand's memory knows about some text. No LLM is called: `dossier`
only issues `POST /v1/memory/probe` and lists the matching entities.

```sh
splice dossier --text "Keychron"
splice dossier --selection             # Wayland primary selection (also the default)
splice dossier --clipboard
printf 'text' | splice dossier --stdin
splice --json dossier --selection-or-clipboard --limit 10
splice dossier --text "Keychron" --dry-run   # no Strand call
```

## Flags

| Flag | Meaning |
|------|---------|
| `--selection` / `--primary` | Wayland primary selection (default input) |
| `--clipboard` | Wayland clipboard |
| `--selection-or-clipboard` | Primary selection, else clipboard |
| `--text TEXT` | Use this text (`-` reads stdin) |
| `--stdin` | Read stdin |
| `--no-ocr` | Never OCR an image clipboard |
| `--limit N` | Maximum matches to return, `1`-`20` (default `5`). Out of range fails with `error_code` `invalid_argument` (exit 1) |

Global flags (`--json`, `--surface`, `--dry-run`) work as for every splice.

## Output

`text` is `No matching entities in memory.` when nothing matches; otherwise one
line per match: `Name [archetype] (score)`, e.g. `Keychron K2 Pro [system] (0.90)`
(archetype and score are omitted when Strand does not provide them).

`--json` `data` fields (built with `SpliceResult.persona()`; identical keys for every outcome):
`intent` (`"read"`), `input_source` (`text`/`stdin`/`selection`/`clipboard`/`image-ocr`),
`signal` (true when there is at least one match), `matched_entities`,
`matches` (`[{"id", "name", "archetype", "score"}]`), `snippet`, `limit`, `probed`.

`--dry-run` makes no HTTP request: `text` is `[dry-run] would probe (limit=N): <snippet>`,
`probed: false`, `signal: false`, `matches: []`.

## Behaviour

- Read-only and ephemeral: never calls `/v1/chat/completions` and never writes to memory.
- Explicit on-demand lookup, so the result is not `quiet`: a notification is shown even with no match.
- Errors (`empty_input`, `invalid_argument`, `strand_unreachable`, ...) exit 1; `--json` adds `error_code`.
- Input is whitespace-normalised and clamped to `max_input_chars` (default 4000).

Tests: `tests/splices/test_dossier.py` (offline).
