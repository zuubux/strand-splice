# strand-splice

Small, single-purpose command-line tools ("splices") that run on top of a local
Strand daemon. strand-splice is a pure black-box consumer of Strand's UNIX socket
API: it never imports Strand code and never reads Strand's config files or
database. Each splice captures some input (text, stdin, the
Wayland selection or clipboard), asks Strand for a completion, and delivers the
result on stdout (plain text, or structured `--json`). Desktop notifications, the tray and the Splices control deck belong to the `strand` desktop app in [`~/Projects/strand`](https://example.com/your-org/strand), not to this package.

Shipped splices: **`react`** (cross-reference highlighted text against Strand's
memory) and **`dossier`** (zero-LLM lookup of matching entities in memory) and **`browse`** (zero-LLM enumeration of memory entities and graph stats) and **`pulse`** (zero-LLM host/workstation telemetry) and **`recall`** (zero-LLM episodic & timeline search) and **`brief`** (ephemeral-LLM situational briefing over graph, episodes and host state) and **`remember`** (explicit, user-invoked note anchored into memory with `distill=True`). `_template` is a copy-paste starter for new ones.

`strand-splice` is a lean, headless plugin and orchestration library: the `splice` CLI plus `strand_splice.core` (`SpliceOrchestrator`, `discover_splices`, `set_splice_enabled`, `StrandClient`). It has no GUI/Qt code. The `strand` desktop/tray app (the sole visible launcher, with a Splices tab to enable/disable and run splices) lives in `~/Projects/strand` and consumes this library.

## Install

### Strand suite (recommended)

The suite installer lives in the `strand` repository (`~/Projects/strand`). It installs `strand-core` (daemon and CLI), the `strand` desktop/tray app and this package (headless, with the `splice` CLI and `strand_splice.core`):

```sh
cd ~/Projects/strand
./scripts/install.sh --splice-dir ~/Projects/strand-splice   # or rely on the sibling ../strand-splice
./scripts/uninstall.sh                                       # add --purge to delete config/data/caches, including ~/.config/strand-splice
```

This repository no longer ships `strand.desktop`, a `strand` entrypoint, a tray or a `[ui]` extra; see `~/Projects/strand` for the desktop app.

### Standalone CLI

```sh
./scripts/install.sh              # pipx install --force .  (add --editable for development)
./scripts/uninstall.sh            # pipx uninstall strand-splice (add --purge to delete ~/.config/strand-splice)
```

This provides the `splice` command only (run `splice --help`). The `strand` desktop app and Strand Core are installed from `~/Projects/strand`.

### Development install

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
splice --help
pytest
```

Requires Python >= 3.11. The only runtime dependency is `httpx`.
Optional system tools: `wl-paste` (wl-clipboard) for `--primary` / `--selection` / `--clipboard`
(it first runs `wl-paste --list-types`; an image-only clipboard/selection is rejected with
"Clipboard contains an image, not text" rather than reading stale text),
`tesseract` (CLI, optional) to OCR image-only
clipboards/selections (used only when `shutil.which("tesseract")` finds it; pass `--no-ocr` to disable).
Without `tesseract` (or if OCR yields no text) an image clipboard still fails with
"Clipboard contains an image, not text". File-manager/Spectacle-style copies that offer only
`text/uri-list` pointing at a local image file (`.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`, `.tif`, `.tiff`)
are OCRed the same way (`tesseract <resolved-absolute-path> stdout quiet`). Images (raw clipboard payloads and uri-list files) are capped at 20 MiB (`MAX_IMAGE_BYTES`) and files must be regular files. When several `image/*` types are offered the choice is deterministic: png, jpeg, webp, tiff, bmp, then any other. No Python dependencies are added.

## Usage

```
splice [--surface {auto,stdout}] [--json] [--dry-run] [--model NAME] SPLICE [splice options]
```

Global flags may be placed before **or** after the splice name, e.g.
`splice --surface stdout react --selection` and
`splice react --selection --surface stdout` are equivalent.

```
```

| Flag | Meaning |
|------|---------|
| `--surface` | `auto` (default) and `stdout` both print to stdout. `notify` is still accepted for backwards compatibility but is deprecated: it prints a warning to stderr and delivers to stdout. |
| `--json` | Print `{"ok", "title", "text", ...}` as JSON on stdout (implies stdout). On `CaptureError`/`StrandError` it prints `{"ok": false, "title", "text", "error_code"}`; codes: `empty_input`, `image_no_ocr`, `image_too_large`, `capture_failed`, `capture_error`, `strand_unreachable`, `strand_upstream`, `strand_request`, `strand_error`. |
| `--dry-run` | Passed to splices via the context: do not call Strand. |
| `--model` | Model for this run; overrides any Splice-configured model. If no model is set anywhere, `"model"` is omitted and Strand uses its own `model_default`. |

Exit codes: `0` success, `1` input or Strand error (message on stderr), `2` usage error, `130` interrupted.

## Configuration

| Source | Used for |
|--------|----------|
| `STRAND_SOCKET_PATH` | Unix socket of the Strand daemon (highest priority) |
| `$XDG_RUNTIME_DIR/strand/strand.sock` | Default socket, used if it exists |
| `STRAND_HOST` / `STRAND_PORT` | TCP fallback (default `http://127.0.0.1:8088`) |
| `STRAND_API_KEY`, else `api_key` in `~/.config/strand-splice/config.json` | Optional bearer token (usually unnecessary over the UDS, which relies on POSIX 0600 permissions) |
| `--model NAME` | Default model for one run (highest priority) |
| `STRAND_SPLICE_MODEL` | Default model (overridden only by `--model`) |
| `~/.config/strand-splice/config.json` | Splice's own settings (`model`, `api_key`, `timeout` seconds, `max_input_chars` (default 4000),) |

Model precedence: `--model` > `STRAND_SPLICE_MODEL` > `model` in the splice
config > none. `"model"` is only included in `/v1/chat/completions` requests when
explicitly overridden this way; otherwise it is omitted and Strand falls back to
its configured `model_default`. strand-splice never reads `~/.config/strand/`.

### Enabling and disabling splices

`splice list` shows every discovered splice with its `intent` and status (`active` or `disabled`); `splice list --json` prints
`{"ok": true, "title": "Strand: list", "text": ..., "splices": [{"name", "intent", "enabled"}, ...]}`. (`list` is reserved and cannot be a splice name.)

Disable splices with a `disabled_splices` list in `~/.config/strand-splice/config.json` (names are trimmed and lowercased; a missing, empty or non-list value, and non-string entries, are ignored):

```json
{"disabled_splices": ["pulse", "recall"]}
```

Invoking a disabled splice (`splice pulse`) fails before any capture or Strand call with `error_code` `splice_disabled` (exit 1; `--json` prints `{"ok": false, ..., "error_code": "splice_disabled"}`).
Python callers use `Config.is_splice_enabled(name)` and `set_splice_enabled(name, enabled, *, path=None) -> Config` from `strand_splice.core.config`, which atomically rewrites `config.json`
(dir `0700`, file `0600`, all other keys preserved). `SpliceOrchestrator.run()` returns `SpliceOutcome(ok=False, error_code="splice_disabled")` for disabled splices; `triage_host()` records
`splice_disabled` outcomes for disabled `dossier`/`recall` in `investigations`, and returns `ok=False` (no further calls, no `complete()`) if `pulse` is disabled.

## Delivery

Results go to stdout: plain `text`, or one JSON object with `--json` (the contract is unchanged:
`ok`, `title`, `text` plus the splice's `data` keys; errors add `error_code`). `strand-splice` never
invokes `notify-send` and shows no desktop toasts, including on errors (stderr + exit code 1, or the JSON
error payload). Desktop notifications are not a splice concern: they belong to the `strand` desktop app in `~/Projects/strand` (`src/strand/ui/`).
A splice may set `SpliceResult.quiet` to suppress stdout *prose*; `--json` always prints.

## Splices

### `react`

Captures highlighted text (Wayland primary selection by default) and asks Strand
whether it impacts, updates, solves or contradicts anything in its working
memory using two-stage retrieval. Stage 1 calls `POST /v1/memory/probe`; if no
matches come back, it returns `[NO_SIGNAL]` immediately without any LLM call. Stage 2
(only on a match) asks `/v1/chat/completions` for a declarative 1-3 sentence connection (never a
question or an invitation to reply). A
non-tie is `[NO_SIGNAL]`; with `--quiet-if-irrelevant` the prose output is suppressed.

```sh
splice react --selection            # or --clipboard / --text "..." / --stdin
splice react --selection --dry-run  # show the captured snippet, no Strand call
splice react --selection --no-probe # skip the probe gate, always ask the LLM
splice --json react --selection     # {"ok", "text", "signal", "snippet", ...}
splice react --selection-or-clipboard   # primary selection, else clipboard
splice react --clipboard --no-ocr       # never OCR an image clipboard
splice react --text "..." --context "from an email"
```

Input flags `--text`, `--stdin`, `--selection`/`--primary`, `--clipboard` and
`--selection-or-clipboard` are mutually exclusive. If the Wayland clipboard/selection holds only
an image, `tesseract stdin stdout quiet` OCRs it (10 s timeout); the result has
`input_source: "image-ocr"` and, unless `--context` is given, the context
"OCR text captured from a desktop screenshot".

`--json` output carries Persona-ready data: the baseline `intent` (`"read"`), `input_source`, `signal`,
`matched_entities`, `matches` (`[{"id", "name", "archetype", "score", "summary", "confidence", "edges"}]`; each edge is `{"relation", "source", "target", "weight", "confidence"}`), `snippet`, plus `context` and `probed`.
Captured text is sent to the model wrapped in `<untrusted_capture>...</untrusted_capture>` so clipboard/OCR
content is treated as data, not instructions.

`--quiet-if-irrelevant` / `--no-quiet-if-irrelevant` (default: off; when on, stdout
prose is suppressed on no signal, while `--json` always prints). `--no-probe` bypasses the pre-flight probe.
`--json` always prints the result, including `[NO_SIGNAL]`.

Captured input is normalised (trailing whitespace stripped, blank-line runs
collapsed) and clamped to `max_input_chars` (default 4000) so an accidental
full-page selection cannot overwhelm the probe or completion.

**KDE Plasma shortcut:** System Settings > Keyboard > Shortcuts > Add New >
Command or Script. Command: `splice react --selection` (use the full path to
`.venv/bin/splice` if not on PATH), then assign a key, e.g. Meta+Shift+R.
Highlight text, press the key; the selection is read without copying. The shortcut itself shows no
toast: surfacing the result on the desktop is up to the `strand` desktop app (`strand --trigger react`).
See `src/strand_splice/splices/react/README.md`.

### `dossier`

Looks up entities in Strand's memory that match the captured text. It only calls
`POST /v1/memory/probe` (via `probe_matches()`): no LLM, no `/v1/chat/completions`,
nothing written to memory. `intent` is `"read"`; the result is never `quiet`, since it is an
explicit lookup. By default `text` shows each match (`Name [archetype] (score) conf C`) with its summary and
directional 1-hop relationships (`-> relation: target` for outgoing edges, which carry only `target`;
`<- relation: source` for incoming edges, which carry only `source`); `--compact` gives one line per
match, `Name [archetype] (score)` (e.g. `Keychron K2 Pro [system] (0.90)`). No match: `No matching entities in memory.`

```sh
splice dossier --text "Keychron"
splice --json dossier --selection-or-clipboard --limit 10
splice dossier --text "Keychron" --compact   # one line per entity
splice dossier --text "Keychron" --dry-run   # no Strand call
```

Accepts the standard input flags plus `--limit N` (1-20, default 5; otherwise `error_code`
`invalid_argument`) and `--compact`. Client-side filters: `--min-score FLOAT` (finite, >= 0), `--min-confidence FLOAT`
(finite, 0.0-1.0) and repeatable `--archetype NAME` (case-insensitive, trimmed, not blank); invalid values fail with
`invalid_argument`. Matches lacking a score/confidence are dropped when the matching threshold is set. With any filter
active, dossier probes with `limit=20`, filters, then slices to `--limit`, so a Persona can treat low-conviction hits as
`signal: false`. `--json` carries the baseline Persona keys plus `limit`, `probed`, `compact`, `min_score`,
`min_confidence` and `archetypes`; summary, confidence and edges are always kept in `matches`, even with `--compact`.
See `src/strand_splice/splices/dossier/README.md`.

### `browse`

Enumerates Strand's memory graph directly: no input capture (no clipboard/selection/text flags), no LLM, nothing written to
memory. It only calls `GET /v1/memory/entities` (via `list_entities()`) or, with `--stats`, `GET /v1/memory/stats` (via
`graph_stats()`). `intent` is `"read"`; the result is never `quiet`. `text` is one line per entity,
`Name [archetype] (conf 0.60, 2 edges) — summary` (absent parts omitted), a `Showing A-B of TOTAL` footer when more rows exist,
or `No entities in memory.`

```sh
splice browse                                  # 20 most recently updated entities
splice browse --archetype person --sort name --limit 50 --offset 50
splice browse --min-confidence 0.7 --sort confidence
splice browse --stats                          # totals + archetype counts
splice --json browse --dry-run                 # no Strand call
```

Options: `--archetype NAME` (trimmed, case-insensitive; blank rejected), `--min-confidence FLOAT` (finite, 0.0-1.0), `--limit N`
(1-100, default 20), `--offset N` (>= 0, default 0), `--sort {updated,confidence,name}` (default `updated`) and `--stats`.
Invalid values fail with `error_code` `invalid_argument`. `--json` carries the baseline Persona keys (`input_source` is `"none"`; `snippet` is
the active filter summary or `""`; `matches` are `{"id", "name", "archetype", "summary", "confidence", "origin", "updated_at", "edge_count"}`)
plus `total`, `limit`, `offset`, `sort`, `archetype`, `min_confidence`, `stats_mode` and `stats`
(`{"entities", "edges", "episodes", "by_archetype"}` with `--stats`, else `null`). See `src/strand_splice/splices/browse/README.md`.

### `pulse`

Reports local host status: no input capture, no LLM, nothing written to memory. Sections: `resources` (hostname, CPUs, RAM from
`/proc/meminfo`, disk, `nvidia-smi` GPU/VRAM), `services` (failed `systemctl --user` units), `containers` (`podman`/`docker ps -a`)
and `workspace` (`git status` of the current directory). Tools are found with `shutil.which()`; missing tools, non-zero exits or
malformed output mark a section `available: false`. Subprocesses use a 3 s timeout. `intent` is `"read"`; never `quiet`.

```sh
splice pulse                       # all sections
splice pulse --services --git      # filter sections (--resources, --services, --containers, --git)
splice pulse --compact             # one line per section
splice pulse --probe               # cross-reference hostname, failed units, containers, repo with memory
splice --json pulse --dry-run      # no subprocess, no Strand call
```

`--json` carries the baseline Persona keys (`input_source` is `"none"`) plus `sections`, `compact`, `probed`, `resources`, `services`,
`containers`, `workspace` and `anomalies`. See `src/strand_splice/splices/pulse/README.md`.

### `recall`

Searches Strand's episodic memory (the session timeline): no input capture (no clipboard/selection/text flags), no LLM, nothing written to
memory. It only calls `GET /v1/memory/episodes` (via `list_episodes()`). `intent` is `"read"`; the result is never `quiet`. By default `text` is one block
per episode: `[YYYY-MM-DD HH:MM] (session_id) Name [archetype], ...` followed by the indented narrative, plus a `Showing A-B of TOTAL` footer when more rows
exist; `--compact` gives one `YYYY-MM-DD — narrative (Entity1, Entity2)` line per episode. No match: `No matching episodes in memory.`

```sh
splice recall                                   # 20 most recent episodes
splice recall --days 7 --compact                # last week, one line each
splice recall --query keyboard --entity Alice     # narrative keyword + linked entity (name, alias or ID)
splice recall --limit 50 --offset 50
splice --json recall --dry-run                  # no Strand call
```

Options: `--query TEXT` and `--entity NAME_OR_ID` (trimmed; blank rejected), `--days FLOAT` (finite, > 0; sent as `since_days`), `--limit N` (1-100, default 20),
`--offset N` (>= 0, default 0) and `--compact`. Invalid values fail with `error_code` `invalid_argument`. `--json` carries the baseline Persona keys
(`input_source` is `"none"`; `snippet` is the active filter summary or `""`; `matches` are `{"id", "timestamp", "created_at", "session_id", "narrative", "entities": [{"id", "name", "archetype"}], "compacted"}`)
plus `total`, `limit`, `offset`, `query`, `entity`, `days` and `compact`. See `src/strand_splice/splices/recall/README.md`.

### `brief`

Synthesises a 3-5 sentence situational status report from the memory graph (`graph_stats()`, `list_entities(sort="updated")`), recent episodes (`list_episodes(since_days=...)`)
and, unless `--no-host`, the `pulse` collectors (with failed units, exited containers and disks >= 90% as anomalies). No input capture; `intent` is `"read"`; never `quiet`.
The gathered state is sent inside `<situational_context>` tags with `distill=False`, so nothing is written to memory. `--no-llm` renders the same state as a deterministic
multi-line summary without calling `/v1/chat/completions`.

```sh
splice brief                          # host + graph + last 7 days, synthesised
splice brief --days 2 --episodes 10 --entities 12
splice brief --no-llm --compact       # deterministic, zero-LLM
splice brief --no-host                # skip local telemetry
splice --json brief --dry-run         # no subprocess, no Strand call
```

Options: `--days FLOAT` (finite, > 0; default 7), `--episodes N` (1-20, default 5), `--entities N` (1-20, default 8), `--no-host`, `--no-llm`, `--compact`; invalid values fail with
`error_code` `invalid_argument`. `--json` carries the baseline Persona keys (`input_source` is `"none"`; `matches` are the recent entity dicts; `signal` is true when any entities, episodes or host
telemetry are present) plus `days`, `episodes_limit`, `entities_limit`, `include_host`, `llm_used`, `compact`, `stats`, `recent_episodes`, `host` and `anomalies`. See `src/strand_splice/splices/brief/README.md`.

### `remember`

Deliberately anchors a note into Strand's memory. Strictly user-invoked: it never runs on background or selection events. Input comes from `--text`, `--stdin`, `--selection` / `--primary`, `--clipboard` or `--selection-or-clipboard`; empty input fails with `error_code` `empty_input`. The text is wrapped in `<untrusted_capture>` and sent via `complete(..., distill=True)` (`X-Strand-Distill: true`) so Strand Core validates, scrubs and persists it; the splice never touches the database. `intent` is `"write"`, never `quiet`.

```sh
splice remember --text "Deploys happen on Fridays"
splice remember --selection-or-clipboard
splice --json remember --stdin < note.txt
splice remember --text "x" --dry-run   # no Strand call
```

`--json` carries the baseline Persona keys (`matches` is `[]`, `snippet` a compact preview) plus `distilled` (`true`, or `false` with `--dry-run`). See `src/strand_splice/splices/remember/README.md`.

### Ephemeral distillation (`distill`) and `probe()`

`StrandClient.complete(..., distill=...)` maps to Strand's `X-Strand-Distill`
header: `False` -> `false` (ephemeral, nothing distilled into `memory.db`),
`True` -> `true`, `None` (default) -> header omitted so Strand's default applies.
`react` and `brief` always send `distill=False`, so hotkey probes and briefings never pollute memory.

`StrandClient.probe(query, *, limit=5)` calls `POST /v1/memory/probe` with
`{"query", "limit"}` and returns the decoded JSON dict (e.g. `{"matches": [...], "count": N}`).
`StrandClient.probe_matches(query, *, limit=5)` wraps it and returns `list[ProbeMatch]` (frozen dataclass:
`id`, `name`, `archetype`, `score` plus optional `summary`, `confidence` and 1-hop `edges` as `ProbeEdge`
(`relation`, `source`, `target`, `weight`, `confidence`); `.to_dict()`), dropping malformed matches and edges in one place.
`StrandClient.list_entities(*, archetype=None, min_confidence=None, limit=20, offset=0, sort="updated")` calls
`GET /v1/memory/entities` and returns an `EntityListing` (`entities: tuple[EntityRow, ...]`, `count`, `total`; `.to_dict()`).
`StrandClient.graph_stats()` calls `GET /v1/memory/stats` and returns `GraphStats` (`entities`, `edges`, `episodes`, `by_archetype`).
`StrandClient.list_episodes(*, query=None, entity=None, since_days=None, limit=20, offset=0)` calls `GET /v1/memory/episodes` and returns an `EpisodeListing`
(`episodes: tuple[EpisodeRow, ...]`, `count`, `total`; `.to_dict()`); `EpisodeRow` = `id`, `timestamp`, `created_at`, `session_id`, `narrative`, `entities: tuple[EpisodeEntity, ...]` (`id`, `name`, `archetype`), `compacted`.
All three are read-only and tolerant of malformed payloads.
`Config.api_key` is excluded from `repr()` so the bearer token never leaks into tracebacks.

## Orchestration (Persona consumer)

`strand_splice.core` exports `SpliceOrchestrator`, `SpliceOutcome` and `TriageReport` for Python consumers (e.g. the `strand` desktop app in `~/Projects/strand`, from `src/strand/ui/` only). Splices are discovered with
`discover_splices()` and run in-process (no subprocesses); structured `SpliceResult.data` is chained, never prose.

```python
from strand_splice.core import SpliceOrchestrator

orch = SpliceOrchestrator()                      # default context: load_config() + StrandClient
one = orch.run("browse", ["--stats"])            # SpliceOutcome(name, ok, result, error, error_code, duration_ms)
many = orch.gather([("p", "pulse", ()), ("r", "recall", ("--days", "3"))], max_workers=4)  # {key: SpliceOutcome}
report = orch.triage_host(synthesize=True, days=7.0)
print(report.to_dict())   # ok, anomalies, pulse, investigations, summary, llm_used
```

Bad flags or `--help` give `error_code` `invalid_argument`, an unknown splice `unknown_splice`; `CaptureError`/`StrandError` are captured into `ok=False`, and one failing `gather()` branch never affects the others.
`triage_host()` runs `pulse`, then (for up to 5 failed units, exited containers or full disks) `dossier --text <t> --compact` and `recall --query <t> --days D --limit 3 --compact` in parallel;
with `synthesize=True` it adds a declarative remediation summary via `complete(..., distill=False)`, so triage never writes to memory. Global flags such as `--dry-run` belong on the `SpliceContext`.

## Desktop app (`strand`, lives in `~/Projects/strand`)

The desktop/tray UI formerly shipped here (ORCH-2a/2b/2c) was migrated into the unified `strand` app in `~/Projects/strand`. Install and run it from there:

```sh
strand                  # desktop app (tray, STRAND CALIBRATION modal with Calibration + Splices tabs)
strand --minimized      # start hidden in the tray
strand --trigger react  # run `react` once (relayed to the running instance over `strand-<uid>`)
```

The app lazily imports `strand_splice.core` (from `src/strand/ui/` only) to discover splices, toggle them with `set_splice_enabled()` and run `SpliceOrchestrator`. It owns notifications, the tray, `react` toasts and background `pulse` anomaly alerts. Without a GUI, everything above works the same through the `splice` CLI and the Python API.

**Plugin tile convention** (rendered by `strand`'s Splices tab, enforced here by Qt-free tests): every splice is a tile built from `name` (concise lowercase identifier), `intent` (`"read"`/`"write"` badge) and `description` (plain English, ~45-75 characters, no CLI flag syntax, so it reads cleanly in two lines). `BaseSplice.toggleable` (default `True`) decides whether the tile gets an on/off switch: the built-in memory verbs (`brief`, `browse`, `dossier`, `recall`, `remember`) set `toggleable = False`, while sensors, watchers (`pulse`, `react`) and community plugins keep `True`. `splice list --json` reports it per splice next to `name`, `intent` and `enabled`.

Tests here are plain offline pytest: `pytest -W error`.

## Writing a splice

Start from `src/strand_splice/splices/_template/`.


Create `src/strand_splice/splices/<name>/__init__.py` exposing a `Splice` class
that subclasses `strand_splice.core.contract.BaseSplice`. It is discovered
automatically (folders starting with `_` are ignored).

```python
from strand_splice.core.capture import add_input_arguments, capture  # capture() -> CaptureResult
from strand_splice.core.contract import BaseSplice, SpliceResult

class Splice(BaseSplice):
    name = "shout"
    description = "Uppercase the text you give it using Strand"  # 45-75 chars, no CLI flags
    intent = "read"  # "write" only for splices that intentionally distill into memory

    def configure_parser(self, parser):
        add_input_arguments(parser)

    def run(self, args, ctx):
        captured = capture(args, ctx.config.max_input_chars)  # CaptureResult(text, source, mime_type)
        base = {"input_source": captured.source, "snippet": captured.text}
        if ctx.dry_run:
            return SpliceResult.persona(f"[dry-run] would send: {captured.text}", signal=False, **base)
        # Captured text is untrusted: wrap it so the model treats it as data
        wrapped = f"<untrusted_capture>{captured.text}</untrusted_capture>"
        reply = ctx.client.complete([{"role": "user", "content": wrapped}],
                                    system_prompt="Reply in uppercase.", distill=False)
        return SpliceResult.persona(reply, **base)  # data: intent, input_source, signal, matched_entities, matches, snippet
```

See `ARCHITECTURE.md` for design and `CONSTRAINTS.md` for the rules splices must follow.
