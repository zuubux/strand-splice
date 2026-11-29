# Constraints

## Strand boundary (hard rules)

1. Never import from `strand` internals.
2. Never write to `~/.config/strand/memory.db`. If read, use only
   `file:~/.config/strand/memory.db?mode=ro`.
3. Talk to Strand only over its local HTTP API: UDS via `STRAND_SOCKET_PATH` or
   `$XDG_RUNTIME_DIR/strand/strand.sock`, else TCP `STRAND_HOST`:`STRAND_PORT`
   (default `127.0.0.1:8088`).
4. Never send `X-Strand-Allow-Private: true` by default. A splice that needs it
   must make it an explicit, opt-in user choice. The client does not support it today.
5. Strand's own config file is read-only and optional (token lookup only).
6. Ephemeral distillation: read-only splices (e.g. `react`) must call
   `ctx.client.complete(..., distill=False)` so Strand sends
   `X-Strand-Distill: false` and does not write to `memory.db` from background or
   hotkey probes. `distill=None` omits the header (Strand default); `True` is only
   for splices that intentionally want their exchange distilled.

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

## Known limitations

- No streaming; `stream=False` only.
- Wayland only for clipboard/selection (`wl-paste`); no X11 fallback.
- Only `react` ships so far; `_template` is the starter.
- `react` quality depends on Strand injecting memory; it sends no memory itself.
- Behaviour against a real Strand daemon is unverified; the `X-Strand-Distill`
  contract is tested only with mocked transports (the header is sent, not its effect).
