# Architecture

`strand-splice` is a lean, headless plugin and orchestration library: the `splice` CLI plus `strand_splice.core` (`SpliceOrchestrator`, `discover_splices`, `set_splice_enabled`, `StrandClient`). It contains no GUI/Qt code. The unified `strand` desktop/tray app lives in `~/Projects/strand` (`src/strand/ui/`) and is the only consumer that imports `strand_splice.core` for UI purposes; this library never imports `strand` and treats Strand Core as a pure black-box UDS/HTTP service.

```
src/strand_splice/
  cli.py              entry point `splice`; discovery, global flags, error mapping
  core/
    config.py         socket/TCP/token/model resolution (env + splice config only)
    strand_client.py  httpx client (UDS first, TCP fallback); re-exports `errors` and `wire_models` names so existing imports keep working
    errors.py         `StrandError` and subclasses (`StrandUnreachableError`, `StrandUpstreamError`, `StrandRequestError`) with stable `code`s
    wire_models.py    frozen wire dataclasses (`ProbeMatch`, `EntityRow`, `EpisodeRow`, `GraphStats`, ...) and tolerant `_parse_*` helpers; no I/O
    capture.py        input readers returning `CaptureResult(text, source, mime_type)` (text, stdin, wl-paste primary/clipboard/`--selection-or-clipboard`; image-only offers via `--list-types` are OCRed with the `tesseract` CLI or rejected; `text/uri-list` pointing at a local image file is OCRed from the file); normalise + clamp
    surface.py        output adapter (stdout / JSON only)
    contract.py       BaseSplice ABC (`intent`), SpliceContext, SpliceResult (+ `SpliceResult.persona()`)
    host.py           host telemetry collectors (`COLLECTORS`, `anomalies_for`, `render`); the only `subprocess` user
    episodes.py       pure episode formatting (`format_time/date/compact`) shared by recall and brief
    orchestrator.py   in-process multi-splice orchestration (`SpliceOrchestrator`, `SpliceOutcome`, `TriageReport`); discovers splices, never imports from `splices/*`, no `subprocess`
  splices/
    _template/        copy-paste starter (never loaded)
    react/            splice.py (run + quiet gate), prompt.py (prompt, NO_SIGNAL)
    dossier/          splice.py (zero-LLM probe lookup, `--limit`)
    browse/           splice.py (zero-LLM entity enumeration / `--stats`, no input capture)
    recall/           splice.py (zero-LLM episodic/timeline search via `list_episodes()`, no input capture)
    brief/            splice.py (orchestration), prompt.py (synthesis prompt; uses core/host.py and core/episodes.py, no cross-splice imports; no input capture)
    remember/         splice.py (explicit write splice: captured note, `<untrusted_capture>` framing, `complete(distill=True)`)
    pulse/            splice.py (zero-LLM orchestration; probes and rendering come from core/host.py; no input capture)
tests/                offline, Qt-free pytest suite (tests/splices/ per-splice, tests/test_orchestrator.py; tests/test_tile_contract.py enforces tile metadata)
```

Retired from this repo (now owned by `~/Projects/strand`): `src/strand_splice/ui/` (app, bridge, QML, assets), `packaging/` (`strand.desktop`, icon), `tests/ui/`, the `strand` console script and the `PySide6` `[ui]` extra. `splice` is the sole console script.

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
  Only *connection-level* failures on UDS (`httpx.ConnectError`, or a missing socket file)
  fall through to TCP. A timeout, pool timeout or mid-request failure is never replayed over
  another transport (no POST/Bearer re-send) and surfaces as `StrandUnreachableError`.
- One long-lived `httpx.Client` per target is shared by all (thread-pool) requests, so a
  finished request never closes a transport sibling `gather()`/`triage_host()` requests are
  using. `StrandClient.close()` (also a context manager) releases them; the CLI and
  orchestrator close the shared client when a run ends.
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
- `probe_matches(query, *, limit=5)` wraps `probe()` and returns `list[ProbeMatch]` (frozen dataclass `id`, `name`, `archetype`, `score` plus defaulted `summary`, `confidence`, `edges: tuple[ProbeEdge, ...]`, with `.to_dict()`; `ProbeEdge` = `relation`, `source`, `target`, `weight`, `confidence`); non-list `matches` give `[]`, non-object items are dropped, wrongly typed fields become `None`/`""`/`()`. Edges that are not objects or have neither `source` nor `target` are dropped; bools, NaN/inf and non-numbers for `weight`/`confidence`/`score` become `None`; a blank summary becomes `None`. Both `react` and `dossier` emit these in `--json` `matches`.
- `list_entities(*, archetype=None, min_confidence=None, limit=20, offset=0, sort="updated")` -> `GET /v1/memory/entities`
  (query params; `archetype`/`min_confidence` only when set) and `graph_stats()` -> `GET /v1/memory/stats`. Same transport, headers
  (optional Bearer; never `X-Strand-Allow-Private`) and error mapping as `probe()`; a non-JSON or non-object body is `StrandUpstreamError`.
  `list_entities` returns a frozen `EntityListing(entities: tuple[EntityRow, ...], count, total)`; `EntityRow` = `id`, `name`, `archetype`,
  `summary`, `confidence`, `origin`, `updated_at`, `edge_count` (`.to_dict()`). A non-list `entities` gives an empty page, non-object rows are
  dropped, wrongly typed fields become `None`/`""`/`0`, and a missing/invalid `count` falls back to the rows kept and `total` to `count`.
  `graph_stats` returns `GraphStats(entities, edges, episodes, by_archetype)`; invalid numbers become `0` and malformed `by_archetype` entries are dropped.
- `list_episodes(*, query=None, entity=None, since_days=None, limit=20, offset=0)` -> `GET /v1/memory/episodes` (query params `limit`, `offset`, and
  `query`/`entity`/`since_days` only when set). Same transport, headers (optional Bearer; never `X-Strand-Allow-Private`) and error mapping as `list_entities`.
  Returns a frozen `EpisodeListing(episodes: tuple[EpisodeRow, ...], count, total)`; `EpisodeRow` = `id`, `timestamp`, `created_at`, `session_id`, `narrative`,
  `entities: tuple[EpisodeEntity, ...]` (`id`, `name`, `archetype`), `compacted` (`.to_dict()`). A non-list `episodes` gives an empty page, non-object rows/entities are dropped,
  wrongly typed fields become `None`/`""`/`()`/`False`, and a missing/invalid `count` falls back to the rows kept and `total` to `count`.
- Error classes, each with a stable `code` (surfaced as `error_code` in `--json`): `StrandUnreachableError` (`strand_unreachable`; connect/timeout), `StrandUpstreamError` (`strand_upstream`; 5xx or malformed body), `StrandRequestError` (`strand_request`; 4xx, e.g. auth), base `StrandError` (`strand_error`). `CaptureError.code` defaults to `capture_error`; also `empty_input`, `image_no_ocr`, `image_too_large`, `capture_failed`.
- `Config.api_key` (and the raw `splice` dict) are `repr=False`, so tokens never appear in `repr()`/tracebacks.
- A `transport=` parameter allows injecting `httpx.MockTransport` in tests.

## Surfaces

`auto` and `stdout` both deliver to stdout (`surface.emit`, `surface.resolve_surface` always return
`"stdout"`); `--json` prints the structured payload on stdout. `--surface notify` is still accepted for
backwards compatibility but is deprecated: `cli.main` prints a warning to stderr and treats it as `stdout`.
`surface.py` has no `subprocess`/`notify-send` code, and `SpliceResult` carries no notification hints
(`timeout_ms`, `transient`, `urgency`, `icon` and the `notify_replace_id` config key were removed).
Desktop notifications are not a splice concern: they belong to the `strand` desktop app (`~/Projects/strand`), which consumes `strand_splice.core` and structured results.

**Errors:** in `cli.main`, a `CaptureError`/`StrandError` prints to stderr and exits 1, with no desktop
toast. With `--json` the error payload is `{"ok": false, "title", "text", "error_code": exc.code}` on stdout.

**Persona contract:** `BaseSplice.intent` (`"read"` default | `"write"`) and `SpliceResult.persona(text, *, input_source, snippet, intent="read", signal=True, matches=(), extra=None, **result_fields)` guarantee every `data` dict has `intent`, `input_source`, `signal` (bool), `matched_entities` (int), `matches` (list of dicts) and `snippet` (str); splice-specific keys go in `extra` and cannot override the baseline.

**Capture result and OCR:** `capture(args, max_chars)` returns a frozen
`CaptureResult(text, source, mime_type=None)`; `source` is `text`, `stdin`, `selection`,
`clipboard` or `image-ocr` (`capture_text()` returns just the string). `--selection-or-clipboard`
tries `wl-paste --primary` and falls back to the clipboard only when the selection is empty or
unavailable. If `--list-types` shows `image/*` and no text type, and `--no-ocr` is not set and
`shutil.which("tesseract")` succeeds, the image is fetched with `wl-paste [--primary] --type <mime>`
and piped to `tesseract stdin stdout quiet` (stdlib `subprocess`, `timeout=10`); non-empty
normalised output yields `source="image-ocr"`. Otherwise (`--no-ocr`, no tesseract, failure, empty
output) `CaptureError("Clipboard contains an image, not text")` is raised.

**`text/uri-list` image files:** if `--list-types` has no text type and no `image/*` type but does
list `text/uri-list` (e.g. KDE Spectacle), `wl-paste [--primary] --type text/uri-list` is read and the first
non-comment (`#`) `file://` URI is parsed with `urllib.parse.urlparse` + `urllib.request.url2pathname`.
If it is an existing local file with an image extension (`.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`, `.tif`,
`.tiff`), the same OCR policy applies, but tesseract reads the file directly
(`tesseract <path> stdout quiet`, `timeout=10`); `mime_type` is guessed from the extension
(`image/png`, `image/jpeg`, ...). Failure, `--no-ocr`, missing tesseract or empty output raises the same
image `CaptureError`. A uri-list that is not a local existing image file falls through to the normal text read.

**Output bounds:** `wl-paste`/`systemctl` output is decoded with `errors="replace"` (never a traceback); image streams are read with `read(MAX_IMAGE_BYTES + 1)` and the child is killed as soon as the cap is exceeded; `normalize()` is linear-time. `surface.to_stdout` strips ANSI/OSC/CSI escapes and control characters from prose (`--json` text is untouched). `git status` probes run with `-c core.fsmonitor=false`.

**Image hardening:** raw `wl-paste` image payloads and `text/uri-list` files are limited to `MAX_IMAGE_BYTES` (20 MiB, `image_too_large`); files are `os.stat`ed and must satisfy `stat.S_ISREG` (`capture_failed` otherwise, so FIFOs/devices are never read). `tesseract` always receives `str(path.resolve())`, so a leading `-` can never be parsed as a flag. With several `image/*` types the order is `image/png`, `image/jpeg`, `image/webp`, `image/tiff`, `image/bmp`, then the first other `image/*`.

**Capture guardrails:** `capture(args, max_chars)` collapses blank-line runs, strips
trailing whitespace and clamps to `Config.max_input_chars` (`max_input_chars` in the
splice config, default 4000). Splices pass `ctx.config.max_input_chars`.

`SpliceResult.quiet=True` tells the CLI to skip stdout *prose* (it is ignored
for `--json`, which always prints).

## The `react` splice

Flow: capture (`--selection`/`--primary` default, `--clipboard`, `--selection-or-clipboard`, `--text`,
`--stdin`; image clipboards OCRed unless `--no-ocr`) -> stage 1 `ctx.client.probe(snippet)` (skipped by `--no-probe`) ->
if `matches` is empty, return `[NO_SIGNAL]` (`signal=False`, `probed=True`,
`matched_entities=0`, quiet when `--quiet-if-irrelevant` is on) with no
`/v1/chat/completions` call -> otherwise stage 2 `ctx.client.complete()` with
`react.prompt.SYSTEM_PROMPT` (strictly declarative: 1-3 sentences, no questions or invitations to reply, else `[NO_SIGNAL]`) -> reply. With `--context` (or the auto context
"OCR text captured from a desktop screenshot" for `image-ocr`) the user message is
`Context: <context>\n\n<snippet>`; `probe()` always queries the bare snippet. Every result's
`data` has `input_source`, `context`, `matched_entities`, `matches` (`id`, `name`, `archetype`,
`score`, `summary`, `confidence`, `edges` per probe match), `signal`, `probed`, `snippet`. `react` and `_template` are the
reference model for the future Persona consumer. Strand injects its memory delta
server-side, so the splice sends only the snippet (plus context). It always passes `distill=False`, so background/hotkey probes are
ephemeral and never trigger distillation into Strand's memory. A reply equal to `[NO_SIGNAL]` (tolerating whitespace/quotes) or empty
is normalised to `[NO_SIGNAL]`, `data["signal"]=False`, and `quiet=True` when
`--quiet-if-irrelevant` is on (default: off). `--json` always prints the structured result.

#### The dossier splice

`intent = "read"`, zero LLM. Flow: validate `--limit` (1-20, default 5; else
`CaptureError(code="invalid_argument")`) -> capture (standard input flags, default primary
selection) -> `ctx.client.probe_matches(text, limit=limit)` -> format. `complete()` is never
called and nothing is written to memory. By default `text` is `No matching entities in memory.` or one block per match, separated by a blank line: a header
`Name [archetype] (score:.2f) conf C` (parts omitted when absent), the indented summary, then one indented line per
edge. Strand omits the matched entity from each edge (incoming: only `source`, `target=None`; outgoing: only
`target`, `source=None`), so: only `source` (or `target` is the entity) -> `<- relation: source`; only `target` (or
`source` is the entity) -> `-> relation: target`; the `source -[relation]-> target` fallback is used only when both
are set and neither matches the entity (by id or case-insensitive name). `(weight, conf)` is appended when present.
`--compact` keeps one `Name [archetype] (score:.2f)` line per match. Client-side filters
(`--min-score`, `--min-confidence`, repeatable `--archetype`) are validated up front (non-finite, negative
score, confidence outside 0..1 or blank archetype -> `CaptureError(code="invalid_argument")`). When any is active the
probe uses `limit=20` (`MAX_LIMIT`) instead of `--limit`, matches with a missing score/confidence are dropped for the
corresponding threshold, archetypes compare case-insensitively after trimming, and the result is sliced to `--limit`.
`data` is built with `SpliceResult.persona()` (`signal=bool(filtered_matches)`, `matched_entities=len(filtered_matches)`)
plus `extra` `limit`, `probed`, `compact`, `min_score`, `min_confidence` and `archetypes` (normalised lowercase list);
`matches` always carries the full graph context regardless of `--compact`. With
`--dry-run` no request is made: `text` is `[dry-run] would probe (limit=N): <snippet>`, `probed=False`,
`signal=False`, `matches=[]`. The result is not `quiet` (explicit on-demand lookup). Only core
modules are used; no direct `httpx`/`subprocess`.

#### The browse splice

`intent = "read"`, zero LLM, never `quiet`. Unlike `react`/`dossier` it captures nothing (no input flags; `input_source="none"`).
Flow: validate (`--archetype` not blank, `--min-confidence` finite 0..1, `--limit` 1-100, `--offset` >= 0; else
`CaptureError(code="invalid_argument")`; `--sort` is an argparse choice of `updated|confidence|name`) ->
`ctx.client.list_entities(...)`, or `ctx.client.graph_stats()` with `--stats`. `complete()` is never called and nothing is written.
`text` is one `Name [archetype] (conf C, N edges) — summary` line per entity (+ `Showing A-B of TOTAL` when more remain), `No entities in memory.`,
or with `--stats` `Entities: E, edges: D, episodes: P` plus `By archetype: ...`. `data` comes from `SpliceResult.persona()`
(`signal=bool(entities)`, or `stats.entities > 0` with `--stats`; `matches` are the entity dicts; `snippet` is the filter summary or `""`) with
`extra` `total`, `limit`, `offset`, `sort`, `archetype` (normalised lowercase), `min_confidence`, `stats_mode`, `stats`. `--dry-run` makes no request:
`[dry-run] would list entities (...)` / `[dry-run] would fetch graph stats`, `signal=false`, `matches=[]`. Only core modules are used.

#### The recall splice

`intent = "read"`, zero LLM, never `quiet`, `input_source="none"` (no `capture()`). `run()` validates `--query`/`--entity` (non-blank), `--days` (finite, > 0),
`--limit` (1-100) and `--offset` (>= 0) with `CaptureError(code="invalid_argument")`, then calls `ctx.client.list_episodes(...)` (`--days` -> `since_days`).
`complete()` is never called and nothing is written. `text` is one `[YYYY-MM-DD HH:MM] (session)` block per episode with entity tags and indented narrative
(+ `Showing A-B of TOTAL` when more remain), `--compact` gives `YYYY-MM-DD — narrative (Entities)` lines, or `No matching episodes in memory.` `data` comes from
`SpliceResult.persona()` (`signal=bool(episodes)`, `matches` are the episode dicts, `snippet` is the filter summary or `""`) with `extra` `total`, `limit`, `offset`,
`query`, `entity`, `days`, `compact`. `--dry-run` makes no Strand call: `[dry-run] would list episodes (...)`, `signal=false`, `matches=[]`.

#### The remember splice

`intent = "write"`, `toggleable = False`, never `quiet`. Captures via `capture(args, ctx.config.max_input_chars)` (`--text`, `--stdin`, `--selection`/`--primary`, `--clipboard`, `--selection-or-clipboard`; empty input raises `CaptureError(code="empty_input")`) and only ever runs when the user invokes it. With `ctx.dry_run` it makes no Strand call and returns `[dry-run] would anchor note into memory (...)` with `signal=false`, `distilled=false`. Otherwise it calls `ctx.client.complete(..., distill=True)` with the note framed by `frame_untrusted()` and a system prompt asking for one brief confirmation sentence; sanitising, distillation, grounding and persistence stay inside Strand Core (no DB access here). `data` comes from `SpliceResult.persona()` (`signal=true`, `matches=[]`, `matched_entities=0`, `snippet` a compact preview) with `extra` `distilled`.

#### The pulse splice

`intent = "read"`, zero LLM, never `quiet`, `input_source="none"` (no `capture()`). `core/host.py` holds every OS-specific probe and the shared `render()`
(`COLLECTORS`: `resources`, `services`, `containers`, `workspace`), built on stdlib plus `shutil.which()`-gated CLIs
(`systemctl --user --failed`, `podman`/`docker ps -a --format json`, `nvidia-smi`, `git status --porcelain=v1 -b`), each subprocess
bounded by `timeout=3`. Disk entries are de-duplicated (same `st_dev` or identical total/used bytes as `/`, e.g. Btrfs/ZFS subvolumes) and failed unit names are `\xHH`-unescaped. Every collector returns a dict with `available`/`reason` and degrades instead of raising, so another OS
can swap in a collector without changing flags or the JSON shape. `splice.py` is orchestration only: pick sections (`--resources`,
`--services`, `--containers`, `--git`; all when none), collect, derive `anomalies` (failed units, exited containers, disks >= 90%),
optionally (`--probe`) run `ctx.client.probe_matches()` for hostname, failed units, containers and repo (max 10 names, de-duplicated
matches), and render a card (or one line per section with `--compact`). `data` comes from `SpliceResult.persona()` with `extra`
`sections`, `compact`, `probed`, `resources`, `services`, `containers`, `workspace`, `anomalies`. `--dry-run` runs no subprocess and
makes no Strand call: `[dry-run] would collect host pulse (...)`, `signal=false`, `matches=[]`.

#### The brief splice

`intent = "read"`, never `quiet`, `input_source="none"` (no `capture()`). `run()` validates `--days` (finite, > 0), `--episodes` and `--entities` (1-20) with
`CaptureError(code="invalid_argument")`, then gathers `ctx.client.graph_stats()`, `list_entities(limit=entities, sort="updated")`, `list_episodes(since_days=days, limit=episodes)` and, unless
`--no-host`, every `core.host.COLLECTORS` entry plus `anomalies_for()` (failed units, exited containers, disks >= 90%). Unless `--no-llm`, the rendered state is wrapped in
`<situational_context>` (`prompt.py`, tags defanged) and sent via `complete(..., distill=False)` with a system prompt demanding a declarative 3-5 sentence status report; with `--no-llm` the
rendered summary is the text and `complete()` is never called. `data` comes from `SpliceResult.persona()` (`signal` when entities, episodes or host sections exist, `matches` are the entity dicts)
with `extra` `days`, `episodes_limit`, `entities_limit`, `include_host`, `llm_used`, `compact`, `stats`, `recent_episodes`, `host`, `anomalies`. `--dry-run` makes no subprocess or Strand call:
`[dry-run] would synthesize situational brief (...)`, `signal=false`, `matches=[]`. `splice.py` stays free of `subprocess`.

## Orchestration layer

`core/orchestrator.py` is the reusable Persona consumer (exported from `strand_splice.core`) and is the integration point used by the `strand` desktop app's Splices tab (ORCH-2, migrated to `~/Projects/strand`). It never
hard-codes splices: `discover_splices()` (the CLI's discovery, imported lazily) finds them, so `core` has no import of `splices/*`, and splice isolation is unchanged.
Nothing is spawned: splices run in-process.

- `SpliceOrchestrator(ctx=None, *, splices=None).run(name, argv=(), *, ctx=None) -> SpliceOutcome`: builds a quiet `ArgumentParser`, calls the splice's `configure_parser()`, parses `argv`
  (a bad flag or `--help` raises `SystemExit`/usage error, mapped to `error_code="invalid_argument"`; nothing is printed), fills the global flag attributes (`surface`, `json`, `dry_run`, `model`)
  from the context and calls `splice.run(ns, ctx)`. `CaptureError`/`StrandError` (and any other exception, as `unexpected_error`) become a failed outcome; an unknown name is `unknown_splice`.
  A splice returning `ok=False` yields `ok=False` with its `error_code`. Global flags such as `--dry-run` are therefore set on the `SpliceContext`, not in `argv`.
- `SpliceOutcome(name, ok, result, error, error_code, duration_ms)` is frozen; `.data` is the `SpliceResult.data` dict (or `{}`); `.to_dict()` is JSON-ready.
- `gather(calls, *, ctx=None, max_workers=4) -> dict[str, SpliceOutcome]` runs `(key, splice_name, argv)` specs via `ThreadPoolExecutor`; keys must be unique and results keep call order.
  Each branch is isolated, so one failure never affects its siblings. A shared `StrandClient` is built lazily (thread-safe) when no context is given.
- `triage_host(*, synthesize=False, days=7.0, ctx=None) -> TriageReport`: (1) run `pulse`; (2) collect unique targets from `services.failed`, `containers.exited` and `disk <path> N% used` anomalies;
  (3) with targets (capped at 5), `gather` `dossier --text=<t> --compact` and `recall --query=<t> --days D --limit 3 --compact`; (4) with `synthesize=True`, anomalies and no `ctx.dry_run`, send the data
  wrapped in `<triage_context>` (tags defanged case-insensitively, incl. inner spaces/attributes; each block clipped) through `ctx.client.complete(..., distill=False)`. If `complete()` fails the gathered `pulse`/`investigations` are still returned (`ok=True`, `summary=None`, `llm_used=False`) with `TriageReport.synthesis_error` set (also in `to_dict()`). No anomalies: short-circuits with no further calls. A failed `pulse` gives `ok=False`.
  `TriageReport.to_dict()`: `ok`, `anomalies`, `targets`, `pulse`, `investigations` (`{target: {"dossier", "recall"}}`), `summary`, `llm_used`.
- Without a context, `load_config()` plus a lazily created `StrandClient` are used and closed (if the client has `close()`) on exit; a caller-supplied context is never closed.
- Module-level `run()`, `gather()` and `triage_host()` wrap a fresh orchestrator.

## Splice enable/disable (`disabled_splices`)

- `Config.disabled_splices: frozenset[str]` is loaded from `config.json` key `"disabled_splices"` (trimmed, lowercased; non-list values and non-string entries ignored). `Config.is_splice_enabled(name)` is the single check.
- `set_splice_enabled(name, enabled, *, path=None) -> Config` (in `core/config.py`) writes the file atomically (temp file + `os.replace`), dir `0700` / file `0600`, preserving every other key; it is the write API for the CLI and for the `strand` desktop app's Splices tab (`~/Projects/strand`).
- `cli.main` handles the reserved `list` subcommand (`splice list [--json]`: `name`, `intent`, `enabled` per discovered splice) and, before `run()` (so before `capture()` or any Strand call), raises `CaptureError(code="splice_disabled")` for a disabled splice.
- `SpliceOrchestrator._run` (hence `run()`, `gather()`, `triage_host()`) returns `SpliceOutcome(ok=False, error_code="splice_disabled")` without parsing arguments or executing. `triage_host()` keeps disabled `dossier`/`recall` outcomes in `investigations`; a disabled `pulse` yields `ok=False` and no synthesis.
- `core` still never imports `splices/*`; enforcement is name-based only.

## Consumption by the `strand` desktop app (ORCH-2, migrated)

The desktop interface formerly shipped here (`strand = "strand_splice.ui.app:main"`, `ui/bridge.py`, QML, tray, `QLocalServer` `strand-ui-<uid>`, `strand.desktop`, the `[ui]` extra) was migrated into `~/Projects/strand` as the unified `strand` app (ROADMAP `UNIFY-001` there). This library no longer contains or depends on Qt. What `strand` consumes, and what must stay stable here:

- Imports, from `src/strand/ui/` only (`splices_bridge.py`, `tray.py`), lazy and graceful: `discover_splices()`, `set_splice_enabled()`, `load_config()`, `StrandClient`, `SpliceOrchestrator` (`run`, `gather`, `triage_host`).
- **Plugin tile contract:** each discovered splice renders as one tile in `strand`'s Splices tab from `BaseSplice` attributes: `name` (concise lowercase single identifier), `intent` (`"read"`/`"write"` badge) and `description` (plain English, ~45-75 characters, no CLI flag syntax, readable in a 2-line tile). `toggleable: bool = True` controls whether the tile shows an on/off switch: built-in memory verbs (`brief`, `browse`, `dossier`, `recall`, `remember`) set `False`; `splice list --json` rows carry `toggleable` while still inventorying every splice. The UI never hard-codes splice names. The metadata rules are enforced by Qt-free tests under `tests/`.
- Actions map to orchestrator calls: brief = `SpliceOrchestrator().run("brief", ["--no-llm"]?)`, host triage = `triage_host()`, quick lookup = `gather()` of `dossier --text=<q>` and `recall --query=<q> --days 30`, hotkey/tray trigger = `run("react", [])`, background alerts = periodic `run("pulse", [])` diffed by the consumer. `--dry-run`/`--json`/`--model` stay on `SpliceContext`, never in argv.
- Notifications, the tray, hide-on-close, the single-instance relay (`strand-<uid>`, `show` / `trigger:react`), `react` toasts (only on `signal`) and `pulse` anomaly alerts are owned by `strand`, not by this repo. Failures never toast.
- The global hotkey is a desktop-environment binding to `strand --trigger react` (or `splice react --selection` for a stdout-only workflow).

### Suite installer (`scripts/install.sh`, `scripts/uninstall.sh`)

The suite installer is owned by `~/Projects/strand` (`scripts/install.sh`, `scripts/uninstall.sh`), which installs `strand-core`, `strand` and this package (headless, no `[ui]` extra, providing the `splice` CLI and `strand_splice.core`). This repo installs nothing desktop-related: no `strand.desktop`, icon, autostart entry or tray. Standalone use: `scripts/install.sh [--editable]` runs `pipx install --force [--editable] .` (root-refusing, idempotent, `UV_VENV_CLEAR=1`) for the `splice` CLI; `scripts/uninstall.sh` runs `pipx uninstall strand-splice` and removes `~/.config/strand-splice` only with `--purge`. Strand Core and desktop-launcher install/removal belong to `~/Projects/strand/scripts/`. Any helper scripts retained here are shell-only and import no Python, so the black-box boundary is untouched.

## Black-box boundary

strand-splice never reads Strand's config (`~/.config/strand/config.json`) or
opens its database; the only interface is the HTTP API over the UDS (or TCP).

## Assumptions

- Strand exposes `GET /health`, `GET /v1/memory/entities` (`entities`, `count`, `total`), `GET /v1/memory/stats` (`entities`, `edges`, `episodes`, `by_archetype`), `GET /v1/memory/episodes` (`episodes`, `count`, `total`), `POST /v1/memory/probe` (JSON object with an
  `matches` list and `count`) and an OpenAI-compatible chat completions
  response (`choices[0].message.content`). The tests use mocked transports.
- Strand's `X-Strand-Distill` header is a documented Strand feature; the splice
  side is tested against mocked transports (header presence/value).
- UDS access is authenticated by POSIX 0600 socket permissions; a bearer token is optional and comes only from `STRAND_API_KEY` or the splice config.
- That Strand injects relevant memory into plain chat completions, and obeys the `[NO_SIGNAL]` convention, is assumed.
- Build backend is hatchling (needs network on first install).
