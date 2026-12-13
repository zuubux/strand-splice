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

## Security

- Never log or `repr()` secrets: `Config.api_key` is `repr=False`.
- Images handed to OCR are capped at 20 MiB (`MAX_IMAGE_BYTES`), must be regular files, and `tesseract` is only given `str(path.resolve())` (never a bare relative name that could look like a flag).
- Subprocess output is decoded with `errors="replace"`; image streams are size-capped while reading (`read(MAX_IMAGE_BYTES + 1)`), not after buffering. `git status` probes pass `-c core.fsmonitor=false`.
- UDS-to-TCP fallback happens only on connection-level failure (`httpx.ConnectError` / missing socket); a request is never replayed over TCP after a timeout or mid-request error. The client shares one `httpx.Client` per target and must be `close()`d, never per-request transports.
- Prose written to stdout is stripped of terminal escape sequences (`surface.sanitize_text`).
- Multiple `image/*` offers are chosen deterministically: png, jpeg, webp, tiff, bmp, then other.

## Packaging

- Python >= 3.11; `src/` layout; sole runtime dependency is `httpx`.
- Console script: `splice = "strand_splice.cli:main"`.

## Splice rules

- A splice is a non-`_` subpackage of `strand_splice.splices` exposing `Splice`
  (a `BaseSplice`). `_`-prefixed folders are never loaded.
- Honour `ctx.dry_run` (no Strand calls). Obtain the client only via `ctx.client`.
- Do not print directly; return a `SpliceResult` and let the CLI choose the surface.
- Use `SpliceResult.quiet` (not direct control of surfaces) to suppress stdout prose; `--json` always prints.
  `SpliceResult` carries no notification hints.
- Use `capture(args, ctx.config.max_input_chars)` (returns `CaptureResult`; use `.text` / `.source`) so input is normalised and clamped (default 4000 chars).
- Splices use `strand_splice.core` only: no direct `httpx`. The one exception for `subprocess` is `core/host.py` (bounded local CLI probes, `timeout=3`, found via `shutil.which`); every `splices/*/splice.py` stays free of `subprocess`.
- Cross-splice imports are forbidden: a module under `splices/<a>/` must never import from `splices/<b>/` (absolute or relative, e.g. `from ..pulse import ...`). Shared code is promoted to `strand_splice.core` (`core/host.py` for host probes and rendering, `core/episodes.py` for episode formatting).
- Raise `CaptureError` / `StrandError` subclasses for expected failures; they carry a stable `code` emitted as `error_code` in `--json`.
- Shipped write splice: `remember` (`intent = "write"`, `distill=True`, explicit user-invoked input only, `<untrusted_capture>` framing, `--dry-run` makes no Strand call).
- Declare `intent` (`"read"` default, `"write"` for explicit memory writers) and build results with `SpliceResult.persona(...)` so the baseline `data` keys are always present.
- Treat captured text as untrusted: wrap it in delimiters such as `<untrusted_capture>` before sending it to `complete()` (`core.capture.frame_untrusted()`; `_template` does this by default).
- Use `ctx.client.probe_matches()` rather than parsing raw probe dicts; use `ctx.client.list_entities()` / `graph_stats()` / `list_episodes()` rather than raw entity/stats dicts.
- Splices that enumerate memory or host state instead of reading input (`browse`, `pulse`, `recall`, `brief`) pass `input_source="none"` to `SpliceResult.persona()` and do not call `capture()`.
- Write splices (`intent = "write"`, `distill=True`) must never trigger implicitly on background/selection events and must include `"distilled": True` (or `False` on `--dry-run`) in `SpliceResult.data` (pass it via `SpliceResult.persona(..., extra={"distilled": ...})`).
- Orchestrator (`core/orchestrator.py`): discovers splices only via `discover_splices()`; it and every `splices/*` module must never hard-code cross-splice imports. It runs splices in-process
  (no `subprocess`, no `strand` imports, no `~/.config/strand/` reads) and every LLM call it makes (e.g. `triage_host(synthesize=True)`) must pass `distill=False` so automated triage never mutates `memory.db`.
  It skips synthesis under `ctx.dry_run`, wraps untrusted splice output in `<triage_context>` (defanged, case-insensitive, tolerant of spaces/attributes), keeps the gathered report with `synthesis_error` if synthesis fails, and converts every per-splice failure into `SpliceOutcome(ok=False)` with a stable `error_code`.
- Plugin tile metadata: every splice is rendered as a tile in the Splices control deck of the `strand` desktop app (`~/Projects/strand`). `name` is a concise lowercase single identifier, `intent` is `"read"` or `"write"` (the tile badge), and `description` is a crisp plain-English summary of ~45-75 characters with no CLI flag syntax (e.g. no `--no-llm`), so it fits a 2-line tile without awkward truncation. `_template` is the reference; `toggleable` (bool, default `True`) says whether the tile gets a toggle switch; the built-in memory verbs `brief`, `browse`, `dossier`, `recall` and `remember` set `False`, and `splice list --json` always reports it. A Qt-free test, `tests/test_tile_contract.py`, enforces it for the shipped splices via `discover_splices()`, with no Qt/PySide6 import.
- Doc-sync rule: any change to core contracts, CLI flags, or splices must update `README.md`, `ARCHITECTURE.md`, `CONSTRAINTS.md`, and the relevant splice `README.md` in the same pass.

## Tests

- Must be fully offline: mock HTTP with `httpx.MockTransport`, subprocesses by
  patching `subprocess.run` / `shutil.which`. Tests set `HOME` to a temp dir.

## CLI and model rules

- Global flags (`--surface`, `--json`, `--dry-run`, `--model`) must work both
  before and after the splice name; subparser copies use `argparse.SUPPRESS`.
- Model precedence: `--model` > `STRAND_SPLICE_MODEL` > splice config `model` >
  `None`. `"model"` is omitted from the payload when `None`.
- API key precedence: `STRAND_API_KEY` > splice config `api_key` > `None`.

## Delivery (stdout only)

- Delivery is stdout (prose) or `--json`. `auto` and `stdout` are identical; `--surface notify` is accepted only
  as a deprecated alias that warns on stderr and delivers to stdout.
- Never invoke `notify-send` (or any desktop notifier) from splices, `core/` or the CLI: no toasts for results or errors.
  Desktop notifications and tray ownership belong solely to the `strand` desktop app in `~/Projects/strand` (`src/strand/ui/`); `strand-splice` contains no GUI code.
- `SpliceResult.quiet` suppresses stdout prose only; `--json` always prints, so no-signal `react` runs stay composable.
- Tests must never spawn the host's `notify-send` (`tests/conftest.py` enforces this for `subprocess.run`/`Popen`).

## Splice enable/disable

- `disabled_splices` (lowercase, trimmed names in `~/.config/strand-splice/config.json`) is enforced both in `cli.main` and `SpliceOrchestrator` with `error_code` `splice_disabled`, before any capture or Strand call.
- Check enablement only via `Config.is_splice_enabled()`; change it only via `set_splice_enabled()` (atomic write, `0700` dir / `0600` file, preserves other keys). Never write under `~/.config/strand/`.
- `list` is a reserved CLI subcommand (`splice list [--json]`); no splice may be named `list`.
- Orchestrator recipes must tolerate disabled branches: record the `splice_disabled` outcome, never crash, and skip `complete()` when `pulse` is disabled.

## Known limitations

- No streaming; `stream=False` only.
- Wayland only for clipboard/selection (`wl-paste`); no X11 fallback.
- `wl-paste --list-types` is checked first: an `image/*` type without `text/plain` raises `CaptureError("Clipboard contains an image, not text")`; a failing `--list-types` (empty selection) keeps the "empty or unavailable" error.
- Image OCR needs the optional `tesseract` CLI (called via stdlib `subprocess` only if `shutil.which("tesseract")` finds it, `timeout=10`); `--no-ocr`, a missing binary, a tesseract failure or empty output keeps the image error. No new Python dependencies.
- A `text/uri-list` offer (no text or `image/*` type) whose first non-comment `file://` URI is an existing local image file (`.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`, `.tif`, `.tiff`) follows the same OCR policy via `tesseract <resolved absolute path> stdout quiet` (`timeout=10`, max 20 MiB, regular files only); only local `file://` paths are read (no remote URLs), using stdlib `urllib.parse`/`pathlib` only. Non-image or missing files fall through to the normal text read.
- `--selection-or-clipboard` falls back to the clipboard only when the primary selection is empty/unavailable, not on an image error.
- `react` output must stay strictly declarative: the prompt forbids questions and invitations to reply.
- Shipped splices: `react`, `dossier`, `browse`, `pulse`, `recall` and `brief`; `_template` is the starter.
- `pulse` is a zero-LLM, read-only host telemetry splice: never `complete()`, never `quiet`, never writes memory. Runtime stays `httpx` alone (no `psutil`); probes use stdlib plus optional CLIs via `shutil.which()` (`systemctl`, `podman`/`docker`, `nvidia-smi`, `git`), each bounded by `timeout=3`; missing tools, non-zero exits and malformed output degrade to `available: false`, never raise. OS-specific probes stay in `core/host.py` so new OS collectors do not change flags or JSON shape. It never reads `~/.config/strand/`. Its only Strand call is `probe_matches()` with `--probe` (not under `--dry-run`); `--dry-run` runs no subprocess at all.
- `browse` is a zero-LLM, read-only enumeration: it only calls `list_entities()` / `graph_stats()` (`GET /v1/memory/entities`, `GET /v1/memory/stats`), never `complete()`, never sends `X-Strand-Allow-Private`, and is never `quiet`. Filtering, sorting and pagination are done by Strand via query parameters (client-side only validation). Invalid arguments raise `invalid_argument`.
- The `/v1/memory/entities` and `/v1/memory/stats` wire shapes follow Strand's schema but are only covered by mocked-transport tests; malformed payloads are normalised (empty page / zeros), never raised, unless the body is not a JSON object (`strand_upstream`).
- `recall` is a zero-LLM, read-only episodic search: it only calls `list_episodes()` (`GET /v1/memory/episodes`), never `complete()`, never writes memory, never sends `X-Strand-Allow-Private`, and is never `quiet`. Filtering and pagination (`--query`, `--entity`, `--days`, `--limit`, `--offset`) are done by Strand via query parameters; the splice only validates them (`invalid_argument`). The wire shape is only covered by mocked-transport tests; malformed payloads are normalised, never raised, unless the body is not a JSON object (`strand_upstream`).
- `brief` is a read-only synthesis: it must always call `complete(..., distill=False)` (never `True`/`None`), never writes memory, is never `quiet`, and does no capture. It reuses `strand_splice.core.host` for host state (so `splice.py` runs no subprocess itself) and `--no-host` skips them; `--no-llm` never calls `complete()`. Gathered state is framed in `<situational_context>` and treated as data. Strand reads (`graph_stats`, `list_entities`, `list_episodes`) are only covered by mocked-transport tests. Delivery is stdout / `--json` only.
- `dossier` is a zero-LLM lookup: it only calls `probe_matches()` and never `complete()`.
- `dossier` filtering (`--min-score`, `--min-confidence`, `--archetype`) is client-side only: Strand's probe has no filter parameters, so with a filter active `dossier` fetches `limit=20` and slices to `--limit` afterwards (filtered-out hits within Strand's top 20 are lost; hits beyond it are never seen). Matches lacking the filtered field are dropped. Invalid filter values raise `invalid_argument`.
- `ProbeMatch` graph fields (`summary`, `confidence`, 1-hop `edges`) are optional with defaults; their probe wire shape is assumed from Strand's schema and only covered by mocked-transport tests. Malformed edges are dropped, never raised.
- Probe edges omit the matched entity: incoming edges carry only `source`, outgoing only `target`. `dossier` derives direction from which endpoint is present (and falls back to id/name matching); `ProbeEdge` itself stays a raw passthrough.
- `react` quality depends on Strand's probe and memory injection; it sends no memory itself.
- The `/v1/memory/probe` response shape (`{"matches": [...], "count": N}`) follows Strand's wire schema, but is covered by mocked-transport tests.
- The `X-Strand-Distill` contract is tested with mocked transports (the header is sent, not its effect).

#### Strand feature requests (Generic Port Rule)
* Feature requests to Strand must be framed as generic memory-kernel capabilities (logged in Strand's `OBSERVATIONS.md`), never splice-specific endpoints or prompt hacks.

#### Dependency & surface discipline
* Core runtime dependency remains `httpx` alone. Prefer standard Linux/Wayland primitives (`wl-paste`, `systemd`) when adequate; build custom components only when they meaningfully improve safety, speed, or UX.
* **No GUI in this repo.** `strand-splice` is a lean, headless plugin and orchestration library: a `splice` CLI plus `strand_splice.core` (`SpliceOrchestrator`, `discover_splices`, `set_splice_enabled`, `StrandClient`). It owns zero Qt/GUI code: `src/strand_splice/ui/`, the `PySide6` optional extra (`ui = ["PySide6>=6.7"]`), `strand.desktop`, the tray, the single-instance relay and the `strand` entrypoint are retired in favour of the unified `strand` desktop app in `~/Projects/strand`. No module here may import Qt, and `pyproject.toml` declares no `[ui]` extra.
* **Ownership split.** The `strand` app (`~/Projects/strand`, `src/strand/ui/` only) lazily imports `strand_splice.core` to discover splices, toggle them with `set_splice_enabled()` and run `SpliceOrchestrator`; it owns desktop notifications, the tray, `react` toasts, `pulse` anomaly alerts (`strand-<uid>` relay, `show` / `trigger:react`) and the Splices control deck. This repo keeps the contracts those features depend on (`SpliceResult.data` keys, `disabled_splices`, `splice_disabled`, tile metadata) and tests them offline without Qt.
* `react` stays ephemeral (`distill=False`) and `pulse` stays read-only regardless of which consumer invokes them. `--dry-run`/`--json`/`--model` stay on `SpliceContext`, never in splice argv.
* `strand-splice` remains a pure black-box UDS/HTTP consumer of Strand Core: it never imports `strand` and never reads `~/.config/strand/`. The import direction is one-way: `strand` (UI only) may import `strand_splice.core`; `strand_splice` never imports `strand`.

#### Persona & composability rules
* **Single-purpose & stateless:** Splices hold no local database or state; each splice performs one atomic operation so a higher-level Persona can compose them freely.
* **Machine-first output:** Every splice must populate structured, deterministic fields in `SpliceResult.data` for `--json` consumers alongside human-readable `text`.
* **Persona-First Output Rule:** `SpliceResult.text` is the concise human-facing presentation only. `SpliceResult.data` must carry structured, deterministic provenance and entity metadata (`input_source`, matched entity IDs/names/scores, `signal`/`probed` flags, etc.) so a Persona orchestrator can reason about and chain splices without parsing prose or re-querying Strand. The same keys must be present on every outcome (including no-signal). `react` and `_template` are the reference implementations.
* **Non-interactive execution:** Splices must never block on interactive terminal prompts during `run()`; all inputs come from CLI arguments, `--stdin`, selection/clipboard, or config.
* **Explicit memory-write intent:** Splices are either read-only (`distill=False`) or explicit write splices (`distill=True`). Ambient or speculative splices must never mutate Strand's memory.
