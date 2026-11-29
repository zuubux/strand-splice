# react

Ask Strand whether highlighted text connects to anything it remembers.

```sh
splice react --selection     # Wayland primary selection (also the default)
splice react --clipboard
splice react --text "M3 bolts are 12mm"
printf 'text' | splice react --stdin
splice react --selection-or-clipboard   # primary selection, else clipboard
splice react --clipboard --no-ocr       # never OCR an image clipboard
splice react --clipboard --context "from a meeting slide"
splice react --selection --dry-run
splice react --selection --no-probe   # skip the probe gate
splice react --selection --no-signal-toast   # brief toast when nothing connects
splice --json react --selection
```

## Behaviour

- **Two-stage retrieval:** first `POST /v1/memory/probe` with the snippet. If
  `matches` is empty, `react` returns `[NO_SIGNAL]` at once (`signal: false`,
  `probed: true`, `matched_entities: 0`) without calling
  `/v1/chat/completions`, so no LLM tokens are spent. If one or more matches
  are returned, it proceeds to the completion below (`data.matched_entities` = count).
  `--no-probe` bypasses the gate. `--dry-run` calls neither.
- `prompt.py` tells the model (which receives Strand's injected memory delta)
  to check whether the snippet impacts, updates, solves or contradicts a known
  project, part, preference or prior conversation. Concrete tie: a concise, declarative 1-3
  sentence connection only; never follow-up questions or invitations to reply (notifications are statements,
  not a conversation). No concrete tie: exactly `[NO_SIGNAL]`.
- **Image clipboard:** if the clipboard/selection holds only an image (`wl-paste --list-types` shows `image/*` and no
  text type), `react` OCRs it with `tesseract stdin stdout quiet` (when installed and `--no-ocr` is absent):
  `input_source` is `image-ocr` and the context defaults to "OCR text captured from a desktop screenshot".
  With `--no-ocr`, no `tesseract`, a tesseract failure or empty OCR text, capture fails with
  "Clipboard contains an image, not text" instead of probing stale text.
- **Image file copies:** if the offer has only `text/uri-list` pointing at a local image file (e.g. a KDE Spectacle
  screenshot saved to disk; `.png`/`.jpg`/`.jpeg`/`.webp`/`.bmp`/`.tif`/`.tiff`), `react` OCRs the file with
  `tesseract <file> stdout quiet` under the same rules (`input_source: image-ocr`, same default context;
  `--no-ocr`, missing `tesseract`, failure or empty text raise "Clipboard contains an image, not text").
- **Prompt-injection guard:** the captured text is sent inside `<untrusted_capture>...</untrusted_capture>` and the system prompt tells the model to treat it as data only; a literal tag inside the capture is defanged.
- **Image limits:** OCR inputs over 20 MiB or non-regular files fail with `error_code` `image_too_large` / `capture_failed`; `tesseract` receives the resolved absolute path; with several `image/*` types png > jpeg > webp > tiff > bmp > other is used.
- **`--context`:** optional note; the completion message becomes `Context: <context>\n\n<untrusted_capture>...</untrusted_capture>`,
  while `probe()` still queries only the snippet.
- **Persona-grade `data`** (built with `SpliceResult.persona()`; identical keys for `[NO_SIGNAL]` and signal results; `--json` shows them; `intent` is `"read"`):
  `intent`, `input_source` (`text`/`stdin`/`selection`/`clipboard`/`image-ocr`), `context`, `matched_entities`,
  `matches` (`[{"id", "name", "archetype", "score", "summary", "confidence", "edges"}]`; `edges` are 1-hop
  `{"relation", "source", "target", "weight", "confidence"}`, preserved from the probe but not sent to the model), `signal`, `probed`, `snippet`. `text` stays
  a short human-facing sentence; orchestrators should read `data`, not parse prose.
- **Quiet gate:** `--quiet-if-irrelevant` (default on when the surface resolves
  to `notify`; `--no-quiet-if-irrelevant` to disable) suppresses the
  notification on `[NO_SIGNAL]` (including the probe short-circuit). With `--json` or stdout, the result is always
  printed (`text: "[NO_SIGNAL]"`, `signal: false`).
- **No-signal toast (opt-in):** `--no-signal-toast` or `"react": {"no_signal_toast": true}` in
  `~/.config/strand-splice/config.json`. On a notify surface, `[NO_SIGNAL]` then shows a brief
  transient normal-urgency toast (low urgency is silently filtered by KDE Plasma) ("No connection in memory", 1200 ms) confirming the hotkey fired.
  Default remains silent.
- **Input guardrail:** the snippet is whitespace-normalised and clamped to `max_input_chars`
  (default 4000).
- **Ephemeral:** every request carries `X-Strand-Distill: false` (via
  `complete(..., distill=False)`), so highlighted-snippet checks, including
  hotkey probes, are never distilled into Strand's `memory.db`.
- Matches come from `ctx.client.probe_matches()` (typed `ProbeMatch`).
- Exit codes: 0 ok (including no signal), 1 input/Strand error (`--json` adds `error_code`).

## KDE Plasma shortcut

1. System Settings > Keyboard > Shortcuts > Add New > Command or Script.
2. Command: `splice react --selection` (or the absolute path to `.venv/bin/splice`).
3. Assign a trigger, e.g. Meta+Shift+R. Requires `wl-paste` and `notify-send`.
4. Highlight text, press the shortcut; a notification appears only on a real tie (or the optional no-signal toast). Errors (e.g. empty
   selection, daemon down) show a critical "Strand Splice: error" toast.

Tests: `tests/splices/test_react.py` (offline).
