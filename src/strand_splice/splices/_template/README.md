# _template

Minimal starter splice. Folders starting with `_` are never loaded by the CLI.

1. `cp -r src/strand_splice/splices/_template src/strand_splice/splices/<name>`
2. In `splice.py` set `name`, `description`, `SYSTEM_PROMPT`, and adjust `run`.
3. Use only `strand_splice.core` (`capture`, `surface`, `strand_client` via `ctx.client`, `contract`).
4. Honour `ctx.dry_run`; do not print, return a `SpliceResult`.
5. Add an offline test under `tests/splices/`.

6. Populate `SpliceResult.data` with structured provenance (`input_source` from the `CaptureResult`, ids/scores, flags): see the Persona-First Output Rule in `CONSTRAINTS.md`.

Optional: set `quiet=True` on the `SpliceResult` to skip a desktop notification
(stdout / `--json` still print it). See `../react/` for a full example.
