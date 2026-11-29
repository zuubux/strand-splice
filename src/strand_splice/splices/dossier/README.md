# dossier

Look up what Strand's memory knows about some text. No LLM is called: `dossier`
only issues `POST /v1/memory/probe` and lists the matching entities.

```sh
splice dossier --text "Keychron"
splice dossier --selection             # Wayland primary selection (also the default)
splice dossier --clipboard
printf 'text' | splice dossier --stdin
splice --json dossier --selection-or-clipboard --limit 10
splice dossier --text "Keychron" --compact   # one line per entity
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
| `--compact` | One line per entity; omit summary and relationships from `text` (`--json` still has them) |
| `--limit N` | Maximum matches to return, `1`-`20` (default `5`). Out of range fails with `error_code` `invalid_argument` (exit 1) |
| `--min-score FLOAT` | Keep only matches whose `score` is present and `>=` FLOAT. Must be finite and `>= 0` |
| `--min-confidence FLOAT` | Keep only matches whose `confidence` is present and `>=` FLOAT. Must be finite, `0.0`-`1.0` |
| `--archetype NAME` | Keep only matches of this archetype (case-insensitive, trimmed; repeatable, any may match). Blank fails |

Invalid filter values fail with `error_code` `invalid_argument` (exit 1). Filters are applied client-side: when any is
active, `dossier` probes with `limit=20`, filters, then slices to `--limit`. If every hit is filtered out the result is
`No matching entities in memory.` with `signal: false`, `probed: true`.

```sh
splice --json dossier --text "Keychron" --min-score 0.6 --min-confidence 0.5 --archetype system --archetype person
```

Global flags (`--json`, `--surface`, `--dry-run`) work as for every splice.

## Output

`text` is `No matching entities in memory.` when nothing matches. Otherwise, by default, one block per
match (blank line between blocks): a header `Name [archetype] (score) conf C`, the summary (when present), and
one line per 1-hop edge, directional relative to the entity. Strand leaves the matched entity out of each edge:
an incoming edge has only `source` (`target` is `null`) and renders `<- relation: source`; an outgoing edge has only
`target` (`source` is `null`) and renders `-> relation: target`. An endpoint that names the entity (by id or
case-insensitive name) is treated the same way. Only an edge with both ends set and neither being the entity falls
back to `source -[relation]-> target`:

```
Keychron K2 Pro [system] (0.90) conf 0.85
  Wireless mechanical keyboard.
  -> uses: Gateron switches (weight 2.00, conf 0.70)
  <- owned_by: Nic

Gateron switches
```

With `--compact`: one line per match, `Name [archetype] (score)`, e.g. `Keychron K2 Pro [system] (0.90)`
(archetype and score are omitted when Strand does not provide them).

`--json` `data` fields (built with `SpliceResult.persona()`; identical keys for every outcome):
`intent` (`"read"`), `input_source` (`text`/`stdin`/`selection`/`clipboard`/`image-ocr`),
`signal` (true when there is at least one match after filtering), `matched_entities` (filtered count),
`matches` (`[{"id", "name", "archetype", "score", "summary", "confidence", "edges"}]`, edges being
`{"relation", "source", "target", "weight", "confidence"}`; missing values are `null`/`[]`; malformed edges are dropped),
`snippet`, `limit`, `probed`, `compact`, `min_score` (`null` if unset), `min_confidence` (`null` if unset),
`archetypes` (normalised lowercase list, `[]` if unset). The graph context is kept regardless of `--compact`.

`--dry-run` makes no HTTP request: `text` is `[dry-run] would probe (limit=N): <snippet>`,
`probed: false`, `signal: false`, `matches: []`.

## Behaviour

- Read-only and ephemeral: never calls `/v1/chat/completions` and never writes to memory.
- Explicit on-demand lookup, so the result is not `quiet`: a notification is shown even with no match.
- Errors (`empty_input`, `invalid_argument`, `strand_unreachable`, ...) exit 1; `--json` adds `error_code`.
- Input is whitespace-normalised and clamped to `max_input_chars` (default 4000).

Tests: `tests/splices/test_dossier.py` (offline).
