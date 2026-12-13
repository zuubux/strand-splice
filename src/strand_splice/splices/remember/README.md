# remember

Explicitly anchor a note into Strand's memory. Strictly user-invoked: never run it from background or selection events.

```sh
splice remember --text "Deploys happen on Fridays"
splice remember --selection-or-clipboard
splice --json remember --stdin < note.txt
splice remember --text "x" --dry-run   # no Strand call
```

## Input

`--text`, `--stdin`, `--selection` / `--primary`, `--clipboard`, `--selection-or-clipboard` (plus `--no-ocr`), resolved by `capture(args, ctx.config.max_input_chars)`. Empty or whitespace input fails with `error_code` `empty_input`.

## Behaviour

- `intent = "write"`, `toggleable = False` (always-available core verb, no desktop toggle).
- The note is wrapped with `frame_untrusted()` (`<untrusted_capture>`, defanged) so it cannot spoof instructions.
- Calls `ctx.client.complete(..., distill=True)` (`X-Strand-Distill: true`); Strand Core sanitises, distils, deduplicates and persists. This splice never touches the database.
- `--dry-run` makes no Strand call: `[dry-run] would anchor note into memory (...)`, `signal=false`, `distilled=false`.

## `--json`

Baseline Persona keys (`intent="write"`, `input_source`, `signal=true`, `matched_entities=0`, `matches=[]`, `snippet` preview) plus `distilled` (`true`; `false` on `--dry-run`). Never `quiet`.
