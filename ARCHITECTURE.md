# Architecture

```
src/strand_splice/
  cli.py              entry point `splice`; discovery, global flags, error mapping
  core/
    config.py         socket/TCP/token/model resolution (env + splice config only)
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
   Global flags (`--surface/--json/--dry-run/--model`) are registered on the main
   parser and again on every subparser with `default=argparse.SUPPRESS`, so they
   work before or after the splice name without a later default clobbering an
   earlier value.
3. `load_config()` builds a `Config` (including the default `model`; `--model`
   replaces it via `dataclasses.replace`); a `SpliceContext` carries config, flags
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
- Model: `complete(model=...)` or `Config.model`, resolved as `--model` >
  `STRAND_SPLICE_MODEL` > splice config `model` > `None`. `"model"` is included in
  the payload only when set; otherwise it is omitted and Strand applies its own
  `model_default`.
- `probe(query, *, limit=5)` -> `POST /v1/memory/probe` with `{"query", "limit"}`,
  same transport, headers (`Content-Type`, optional Bearer; never
  `X-Strand-Allow-Private`) and error mapping; returns the JSON dict.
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
`--stdin`) -> stage 1 `ctx.client.probe(snippet)` (skipped by `--no-probe`) ->
if `matches` is empty, return `[NO_SIGNAL]` (`signal=False`, `probed=True`,
`matched_entities=0`, quiet when `--quiet-if-irrelevant` is on) with no
`/v1/chat/completions` call -> otherwise stage 2 `ctx.client.complete()` with
`react.prompt.SYSTEM_PROMPT` -> reply. Strand injects its memory delta
server-side, so the splice sends only the snippet. It always passes `distill=False`, so background/hotkey probes are
ephemeral and never trigger distillation into Strand's memory. A reply equal to `[NO_SIGNAL]` (tolerating whitespace/quotes) or empty
is normalised to `[NO_SIGNAL]`, `data["signal"]=False`, and `quiet=True` when
`--quiet-if-irrelevant` is on (default: on when `resolve_surface` is `notify`).
Only core modules are used; no direct `httpx`/`subprocess`.

## Black-box boundary

strand-splice never reads Strand's config (`~/.config/strand/config.json`) or
opens its database; the only interface is the HTTP API over the UDS (or TCP).

## Assumptions

- Strand exposes `GET /health`, `POST /v1/memory/probe` (JSON object with an
  `matches` list and `count`) and an OpenAI-compatible chat completions
  response (`choices[0].message.content`). These were not verified against a
  running daemon; the tests use mocked transports.
- Strand's `X-Strand-Distill` header is a documented Strand feature; the splice
  side is tested only against mocked transports (header presence/value), not a
  live daemon.
- UDS access is authenticated by POSIX 0600 socket permissions; a bearer token is optional and comes only from `STRAND_API_KEY` or the splice config.
- That Strand injects relevant memory into plain chat completions, and obeys the `[NO_SIGNAL]` convention, is assumed, not verified.
- Build backend is hatchling (needs network on first install).
