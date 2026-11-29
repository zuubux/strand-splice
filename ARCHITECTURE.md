# Architecture

```
src/strand_splice/
  cli.py              entry point `splice`; discovery, global flags, error mapping
  core/
    config.py         socket/TCP/token/config-file resolution
    strand_client.py  httpx client (UDS first, TCP fallback), error classes
    capture.py        input readers (text, stdin, wl-paste primary/clipboard)
    surface.py        output adapters (notify, stdout/JSON)
    contract.py       BaseSplice ABC, SpliceContext, SpliceResult
  splices/
    _template/        copy-paste starter (never loaded)
    react/            splice.py (run + quiet gate), prompt.py (prompt, NO_SIGNAL)
tests/                offline pytest suite (tests/splices/ per-splice)
```

## Flow

1. `main()` discovers splices with `pkgutil.iter_modules` over
   `strand_splice.splices`. Subpackages whose name starts with `_` are skipped,
   as are those without a `Splice` attribute. A splice that fails to import is
   reported on stderr and skipped, so one broken splice never breaks the CLI.
2. Each splice's `configure_parser` populates its own argparse subparser.
3. `load_config()` builds a `Config`; a `SpliceContext` carries config, flags
   and a lazy `client` (so `--dry-run` never needs the daemon).
4. `splice.run(args, ctx)` returns a `SpliceResult`.
5. `surface.emit` delivers it. `CaptureError` / `StrandError` become exit code 1.

## Strand client

- Transport order: UDS (`httpx.HTTPTransport(uds=...)`, base URL `http://strand`)
  when a socket path is configured/exists, then TCP (`http://HOST:PORT`).
  Connection-level failures on UDS fall through to TCP.
- `health()` -> `GET /health`, returns bool, never raises for connectivity.
- `complete()` -> `POST /v1/chat/completions` with `stream=false`,
  `Content-Type: application/json`, `X-Session-Id: splice-<uuid hex>` (generated
  when not supplied), optional `Authorization: Bearer`.
- `complete(..., distill: bool | None = None)` controls `X-Strand-Distill`:
  `False` sends `X-Strand-Distill: false` (ephemeral; Strand must not distill the
  exchange into `memory.db`), `True` sends `true`, `None` (default) omits the
  header so Strand applies its own default.
- Error classes: `StrandUnreachableError` (connect/timeout), `StrandUpstreamError`
  (5xx or malformed body), `StrandRequestError` (4xx, e.g. auth).
- A `transport=` parameter allows injecting `httpx.MockTransport` in tests.

## Surfaces

`auto` uses stdout on a TTY; otherwise `notify-send --app-name="Strand Splice"`.
Notify requires the binary plus a display/DBus environment variable; any failure
falls back to stdout. `--json` always goes to stdout.

`SpliceResult.quiet=True` tells the CLI to skip the *notification* (it is ignored
for `--json`/stdout, which always print). `surface.resolve_surface()` reports
whether output will go to `notify` or `stdout` so a splice can pick defaults.

## The `react` splice

Flow: capture (`--selection`/`--primary` default, `--clipboard`, `--text`,
`--stdin`) -> `ctx.client.complete()` with `react.prompt.SYSTEM_PROMPT` ->
reply. Strand injects its memory delta server-side, so the splice sends only the
snippet. It always passes `distill=False`, so background/hotkey probes are
ephemeral and never trigger distillation into Strand's memory. A reply equal to `[NO_SIGNAL]` (tolerating whitespace/quotes) or empty
is normalised to `[NO_SIGNAL]`, `data["signal"]=False`, and `quiet=True` when
`--quiet-if-irrelevant` is on (default: on when `resolve_surface` is `notify`).
Only core modules are used; no direct `httpx`/`subprocess`.

## Read-only DB

`config.strand_db_uri()` returns `file:~/.config/strand/memory.db?mode=ro`. It is
only a URI helper; no splice in this pass opens it.

## Assumptions

- Strand exposes `GET /health` and an OpenAI-compatible chat completions
  response (`choices[0].message.content`). These were not verified against a
  running daemon; the tests use mocked transports.
- Strand's `X-Strand-Distill` header is a documented Strand feature; the splice
  side is tested only against mocked transports (header presence/value), not a
  live daemon.
- Strand's config key for its token is assumed to be `api_key` (or `STRAND_API_KEY`).
- That Strand injects relevant memory into plain chat completions, and obeys the `[NO_SIGNAL]` convention, is assumed, not verified.
- Build backend is hatchling (needs network on first install).
