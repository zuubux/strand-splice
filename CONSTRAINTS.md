# Constraints

## Strand boundary (hard rules)

1. Never import from `strand` internals.
2. Never read or write Strand's database or any other file under
   `~/.config/strand/`. There is no DB helper in the codebase.
3. Talk to Strand only over its local HTTP API: UDS via `STRAND_SOCKET_PATH` or
   `$XDG_RUNTIME_DIR/strand/strand.sock`, else TCP `STRAND_HOST`:`STRAND_PORT`
   (default `127.0.0.1:8088`).
4. Never send `X-Strand-Allow-Private: true` by default. A splice that needs it
   must make it an explicit, opt-in user choice. The client does not support it today.
5. Never read Strand's config file. Token and model come only from env vars, CLI
   flags, or `~/.config/strand-splice/config.json`; with no model override Strand's
   `model_default` applies.
6. Ephemeral distillation: read-only splices (e.g. `react`) must call
   `ctx.client.complete(..., distill=False)` so Strand sends
   `X-Strand-Distill: false` and does not write to `memory.db` from background or
   hotkey probes. `distill=None` omits the header (Strand default); `True` is only
   for splices that intentionally want their exchange distilled.
7. Two-stage retrieval: `react` calls `ctx.client.probe()` (`POST
   /v1/memory/probe`) first and must not call `/v1/chat/completions` when no
   matches are returned, unless `--no-probe` is passed.

## Packaging

- Python >= 3.11; `src/` layout; sole runtime dependency is `httpx`.
- Console script: `splice = "strand_splice.cli:main"`.

## Splice rules

- A splice is a non-`_` subpackage of `strand_splice.splices` exposing `Splice`
  (a `BaseSplice`). `_`-prefixed folders are never loaded.
- Honour `ctx.dry_run` (no Strand calls). Obtain the client only via `ctx.client`.
- Do not print directly; return a `SpliceResult` and let the CLI choose the surface.
- Use `SpliceResult.quiet` (not direct control of surfaces) to suppress notifications.
- Splices use `strand_splice.core` only: no direct `httpx`/`subprocess`.
- Raise `CaptureError` / `StrandError` subclasses for expected failures.

## Tests

- Must be fully offline: mock HTTP with `httpx.MockTransport`, subprocesses by
  patching `subprocess.run` / `shutil.which`. Tests set `HOME` to a temp dir.

## Process

- No git commands are run by the tooling in this pass.

## CLI and model rules

- Global flags (`--surface`, `--json`, `--dry-run`, `--model`) must work both
  before and after the splice name; subparser copies use `argparse.SUPPRESS`.
- Model precedence: `--model` > `STRAND_SPLICE_MODEL` > splice config `model` >
  `None`. `"model"` is omitted from the payload when `None`.
- API key precedence: `STRAND_API_KEY` > splice config `api_key` > `None`.

## Known limitations

- No streaming; `stream=False` only.
- Wayland only for clipboard/selection (`wl-paste`); no X11 fallback.
- Only `react` ships so far; `_template` is the starter.
- `react` quality depends on Strand's probe and memory injection; it sends no memory itself.
- The `/v1/memory/probe` response shape (`{"matches": [...], "count": N}`) follows Strand's wire schema, but is tested only with mocks.
- Behaviour against a real Strand daemon is unverified; the `X-Strand-Distill`
  contract is tested only with mocked transports (the header is sent, not its effect).
