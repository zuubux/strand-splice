# _template

Minimal, Persona-ready starter splice (~30 lines). Folders starting with `_` are never loaded by the CLI.

1. `cp -r src/strand_splice/splices/_template src/strand_splice/splices/<name>`
2. In `splice.py` set `name`, `description`, `SYSTEM_PROMPT`, and adjust `run`.
3. Use only `strand_splice.core` (`capture`, `strand_client` via `ctx.client`, `contract`); no direct `httpx`/`subprocess`.
4. Honour `ctx.dry_run`; do not print, return a `SpliceResult`.
5. Keep `intent = "read"` (calls use `distill=False`). Only an explicit write splice sets `"write"` and `distill=True`.
6. Build results with `SpliceResult.persona(text, input_source=..., snippet=..., signal=..., matches=..., extra={...})`.
   `data` then always carries `intent`, `input_source`, `signal`, `matched_entities`, `matches`, `snippet`
   (see the Persona-First Output Rule in `CONSTRAINTS.md`); put splice-specific keys in `extra`.
7. If you query memory, use `ctx.client.probe_matches()` (typed `ProbeMatch` list).
8. If captured text goes to a model alongside instructions, wrap it in `<untrusted_capture>...</untrusted_capture>` (see `../react/prompt.py`).
9. Add an offline test under `tests/splices/`; `tests/test_hardening.py` shows the template contract test.

Optional: set `quiet=True` on the result to skip a desktop notification (stdout / `--json` still print it).
See `../react/` for a full example.
