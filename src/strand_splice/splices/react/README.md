# react

Ask Strand whether highlighted text connects to anything it remembers.

```sh
splice react --selection     # Wayland primary selection (also the default)
splice react --clipboard
splice react --text "M3 bolts are 12mm"
printf 'text' | splice react --stdin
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
  project, part, preference or prior conversation. Concrete tie: 1-3 peer-level
  sentences. Otherwise exactly `[NO_SIGNAL]`.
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
- Exit codes: 0 ok (including no signal), 1 input/Strand error.

## KDE Plasma shortcut

1. System Settings > Keyboard > Shortcuts > Add New > Command or Script.
2. Command: `splice react --selection` (or the absolute path to `.venv/bin/splice`).
3. Assign a trigger, e.g. Meta+Shift+R. Requires `wl-paste` and `notify-send`.
4. Highlight text, press the shortcut; a notification appears only on a real tie (or the optional no-signal toast). Errors (e.g. empty
   selection, daemon down) show a critical "Strand Splice: error" toast.

Tests: `tests/splices/test_react.py` (offline).
