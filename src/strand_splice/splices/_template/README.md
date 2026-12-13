# _template

Minimal, Persona-ready starter splice (~30 lines). Folders starting with `_` are never loaded by the CLI.

1. `cp -r src/strand_splice/splices/_template src/strand_splice/splices/<name>`
2. In `splice.py` set the plugin tile metadata (below), `SYSTEM_PROMPT`, and adjust `run`.
3. Use only `strand_splice.core` (`capture`, `strand_client` via `ctx.client`, `contract`); no direct `httpx`/`subprocess`.
4. Honour `ctx.dry_run`; do not print, return a `SpliceResult`.
5. Keep `intent = "read"` (calls use `distill=False`). Only an explicit write splice sets `"write"` and `distill=True`.
6. Build results with `SpliceResult.persona(text, input_source=..., snippet=..., signal=..., matches=..., extra={...})`.
   `data` then always carries `intent`, `input_source`, `signal`, `matched_entities`, `matches`, `snippet`
   (see the Persona-First Output Rule in `CONSTRAINTS.md`); put splice-specific keys in `extra`.
7. If you query memory, use `ctx.client.probe_matches()` (typed `ProbeMatch` list).
8. If captured text goes to a model alongside instructions, wrap it in `<untrusted_capture>...</untrusted_capture>` (see `../react/prompt.py`).
9. Add an offline test under `tests/splices/`; `tests/test_hardening.py` shows the template contract test.

## Plugin tile metadata

Every discovered splice is a plugin tile in the `strand` desktop control deck (Installed Splices grid). Three `BaseSplice` attributes drive the tile:

| Attribute | Convention |
|---|---|
| `name` | Concise lowercase single identifier (`brief`, `pulse`, `recall`); also the CLI subcommand. Never `list` (reserved). |
| `intent` | `"read"` or `"write"`; shown as the tile's badge. |
| `description` | Plain-English summary of ~45-75 characters with no CLI flag syntax, so it reads cleanly inside a 2-line tile (longer text is elided). |

Example: `description = "Check this machine's services, containers, disks and git state"`.
`tests/test_tile_contract.py` checks the length and flag-free rules for the shipped splices.

Optional: set `quiet=True` on the result to skip stdout prose (`--json` still prints it).
See `../react/` for a full example.
