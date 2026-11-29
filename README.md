# strand-splice

Small, single-purpose command-line tools ("splices") that run on top of a local
Strand daemon. Each splice captures some input (text, stdin, the
Wayland selection or clipboard), asks Strand for a completion, and delivers the
result as a desktop notification or on stdout.

Shipped splices: **`react`** (cross-reference highlighted text against Strand's
memory). `_template` is a copy-paste starter for new ones.

## Install

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
splice --help
pytest
```

Requires Python >= 3.11. The only runtime dependency is `httpx`.
Optional system tools: `wl-paste` (wl-clipboard) for `--primary` / `--selection` / `--clipboard`,
`notify-send` (libnotify) for the `notify` surface.

## Usage

```
splice [--surface {auto,notify,stdout}] [--json] [--dry-run] SPLICE [splice options]
```

| Flag | Meaning |
|------|---------|
| `--surface` | `auto` (default): stdout on a TTY, otherwise notification with stdout fallback. `notify`: notification, falling back to stdout if unavailable. `stdout`: always print. |
| `--json` | Print `{"ok", "title", "text", ...}` as JSON on stdout (implies stdout). |
| `--dry-run` | Passed to splices via the context: do not call Strand. |

Exit codes: `0` success, `1` input or Strand error (message on stderr), `2` usage error, `130` interrupted.

## Configuration

| Source | Used for |
|--------|----------|
| `STRAND_SOCKET_PATH` | Unix socket of the Strand daemon (highest priority) |
| `$XDG_RUNTIME_DIR/strand/strand.sock` | Default socket, used if it exists |
| `STRAND_HOST` / `STRAND_PORT` | TCP fallback (default `http://127.0.0.1:8088`) |
| `STRAND_API_KEY`, else `~/.config/strand/config.json` (`api_key`) | Optional bearer token |
| `~/.config/strand-splice/config.json` | Splice's own settings (`timeout` seconds, plus per-splice keys) |

## Splices

### `react`

Captures highlighted text (Wayland primary selection by default) and asks Strand
whether it impacts, updates, solves or contradicts anything in its working
memory. A concrete tie is shown as a 1-3 sentence notification; otherwise Strand
answers `[NO_SIGNAL]` and the notification is suppressed.

```sh
splice react --selection            # or --clipboard / --text "..." / --stdin
splice react --selection --dry-run  # show the captured snippet, no Strand call
splice --json react --selection     # {"ok", "text", "signal", "snippet", ...}
```

`--quiet-if-irrelevant` / `--no-quiet-if-irrelevant` (default: on when the
surface resolves to a notification). `--json` and stdout always print the
result, including `[NO_SIGNAL]`.

**KDE Plasma shortcut:** System Settings > Keyboard > Shortcuts > Add New >
Command or Script. Command: `splice react --selection` (use the full path to
`.venv/bin/splice` if not on PATH), then assign a key, e.g. Meta+Shift+R.
Highlight text, press the key; the selection is read without copying.
See `src/strand_splice/splices/react/README.md`.

### Ephemeral distillation (`distill`)

`StrandClient.complete(..., distill=...)` maps to Strand's `X-Strand-Distill`
header: `False` -> `false` (ephemeral, nothing distilled into `memory.db`),
`True` -> `true`, `None` (default) -> header omitted so Strand's default applies.
`react` always sends `distill=False`, so hotkey probes never pollute memory.

## Writing a splice

Start from `src/strand_splice/splices/_template/`.


Create `src/strand_splice/splices/<name>/__init__.py` exposing a `Splice` class
that subclasses `strand_splice.core.contract.BaseSplice`. It is discovered
automatically (folders starting with `_` are ignored).

```python
from strand_splice.core.capture import add_input_arguments, capture
from strand_splice.core.contract import BaseSplice, SpliceResult

class Splice(BaseSplice):
    name = "shout"
    description = "Uppercase the input via Strand"

    def configure_parser(self, parser):
        add_input_arguments(parser)

    def run(self, args, ctx):
        text = capture(args)
        if ctx.dry_run:
            return SpliceResult(text=f"[dry-run] would send: {text}")
        reply = ctx.client.complete([{"role": "user", "content": text}],
                                    system_prompt="Reply in uppercase.")
        return SpliceResult(text=reply)
```

See `ARCHITECTURE.md` for design and `CONSTRAINTS.md` for the rules splices must follow.
