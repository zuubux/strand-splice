# strand-splice Roadmap

Check items off as they land. Every phase must keep `pytest` green, 100% offline (mocked HTTP/subprocesses, `HOME` isolated to temp dirs), at $0 API cost, and preserve the black-box UDS boundary (`CONSTRAINTS.md`).

## Phase 1: Core Runtime & Initial Read Splices
- [x] **CORE-1 Black-Box UDS Client & CLI (`cli.py`, `config.py`, `strand_client.py`)**: UDS-first `httpx` client (`$XDG_RUNTIME_DIR/strand/strand.sock`, TCP fallback), optional Bearer auth, `X-Strand-Distill` control, default model omission, and global flags before or after the splice name.
- [x] **CORE-2 Wayland Capture & Local OCR (`capture.py`)**: `--text`, `--stdin`, `--selection`/`--primary`, `--clipboard`, `--selection-or-clipboard` via `wl-paste`, whitespace normalization, 4,000-char clamp, and local `tesseract` OCR (`20 MiB` cap) for image clipboards and `text/uri-list` image files.
- [x] **CORE-3 Adaptive Surfaces & Persona Contract (`surface.py`, `contract.py`)**: `auto` / `stdout` / `--json` delivery (stdout-only; `notify-send` toasts retired, `--surface notify` kept as a deprecated alias), and `SpliceResult.persona(...)` deterministic baseline `data` keys (`intent`, `input_source`, `signal`, `matched_entities`, `matches`, `snippet`).
- [x] **SPL-1 `react` (Ambient Hotkey Cross-Reference)**: two-stage retrieval (`POST /v1/memory/probe` gate -> ephemeral `/v1/chat/completions` with `distill=False`), `<untrusted_capture>` prompt-injection framing, declarative 1–3 sentence output, and opt-in `--quiet-if-irrelevant` `[NO_SIGNAL]` suppression of stdout prose (`--json` always prints).
- [x] **SPL-2 `dossier` (Zero-LLM Entity & Relationship Lookup)**: direct `probe_matches()` card showing summary, confidence, directional 1-hop edges (`->` / `<-`), `--compact`, and client-side `--min-score`, `--min-confidence`, and `--archetype` filters.
- [x] **SPL-3 `browse` (Zero-LLM Graph Enumeration & Stats)**: paginated `GET /v1/memory/entities` listing (`--archetype`, `--min-confidence`, `--sort updated|confidence|name`, `--limit`, `--offset`) and `GET /v1/memory/stats` totals without input capture or LLM calls.

## Phase 2: Read-Only Workstation & Timeline Splices
- [x] **SPL-4 `pulse` (Host & Workstation Telemetry)**: `intent = "read"`, zero-LLM (`input_source="none"`). Isolates OS-specific probes behind pluggable collectors (`core/host.py`) emitting an OS-agnostic JSON schema (`services`, `containers`, `resources`, `workspace`) with graceful `shutil.which` skipping, plus optional memory cross-referencing via `probe_matches()`.
- [x] **SPL-5 `recall` (Episodic & Timeline Search)**: `intent = "read"`, zero-LLM. Queries recent episodic history and temporal trails so a Persona can reconstruct recent sessions and cold context without touching SQLite directly.
- [x] **SPL-6 `brief` (Situational Synthesis)**: `intent = "read"`, ephemeral LLM (`distill=False`). Combines `browse`, `pulse`, and `recall` into a concise, declarative "status report" briefing.

## Phase 3: Persona Orchestration & Bridge Layer
- [x] **ORCH-1 Persona Consumer & Multi-Splice Chaining**: `core/orchestrator.py` (`SpliceOrchestrator`, `SpliceOutcome`, `TriageReport`) runs discovered splices in-process (`run()`), fans them out in parallel with per-branch failure isolation (`gather()`), and ships a conditional `triage_host()` recipe (`pulse` -> `dossier` + `recall` per anomaly -> optional ephemeral `distill=False` synthesis) over structured `SpliceResult.data`, never prose.
- [ ] **ORCH-2 Mission Control / Bridge Interface**: dedicated front-end / HUD surfacing live Strand Core health (`GET /health`, `GET /v1/memory/stats`), active splice inventory (`splice list`, toggled via `set_splice_enabled()`), and ambient desktop triggers. Owns desktop notifications/toasts (retired from the CLI splices), driven by `--json` output.

## Phase 4: Explicit Memory Write Splices (Deferred)
- [ ] **SPL-7 `remember` (Deliberate Memory Anchor)**: `intent = "write"`, `distill=True` (`"distilled": True` in `SpliceResult.data`). Strictly user-invoked (`--text`, `--selection`, `--clipboard`, `--stdin`)—never triggered implicitly on background or selection events—to commit explicit facts, decisions, or directives into Strand's graph.