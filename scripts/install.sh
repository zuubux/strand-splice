#!/usr/bin/env bash
# strand-splice per-user installer: the lean `splice` CLI + strand_splice.core library via pipx.
# The full suite and the `strand` desktop launcher are installed from ~/Projects/strand.
# Idempotent, no root.
set -euo pipefail

usage() {
    cat <<USAGE
Usage: $0 [--editable] [-h|--help]

Installs strand-splice (the 'splice' CLI and strand_splice.core) for the current user via pipx.

Options:
  --editable        Install in editable mode (development).
  -h, --help        Show this help.
USAGE
}

EDITABLE=0
while [ "$#" -gt 0 ]; do
    case "$1" in
        --editable) EDITABLE=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "error: unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

info() { printf '==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

# --- Root guard -------------------------------------------------------------
if [ "$(id -u)" -eq 0 ]; then
    die "do not run as root. strand-splice is a per-user installation; root execution breaks user-owned config and sockets. Re-run as your normal user."
fi

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -f "$REPO_DIR/pyproject.toml" ] || die "pyproject.toml not found in $REPO_DIR"

# --- Prerequisites ----------------------------------------------------------
info "Checking prerequisites"
PYTHON="$(command -v python3 || true)"
[ -n "$PYTHON" ] || die "python3 not found. Python >= 3.11 is required."
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
    || die "Python >= 3.11 required (found $("$PYTHON" -c 'import sys; print("%d.%d" % sys.version_info[:2])'))."
if ! command -v pipx >/dev/null 2>&1; then
    die "pipx is not installed. Install it, then re-run:
    Fedora:  sudo dnf install pipx
    Debian/Ubuntu:  sudo apt install pipx
    Arch:  sudo pacman -S python-pipx"
fi

# --- strand-splice ----------------------------------------------------------
info "Installing strand-splice via pipx"
cd "$REPO_DIR"
# pipx may delegate to `uv venv`, which refuses to replace an existing venv unless told to.
export UV_VENV_CLEAR=1
if [ "$EDITABLE" -eq 1 ]; then
    pipx install --force --editable .
else
    pipx install --force .
fi

# --- Summary ----------------------------------------------------------------
BIN_DIR="$HOME/.local/bin"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "note: $BIN_DIR is not on PATH; run 'pipx ensurepath' and restart your shell." ;; esac

info "strand-splice installed"
echo "    splice    ready (CLI): run 'splice --help'"
echo "    For the 'strand' desktop app (tray, Splices tab) and Strand Core, install from ~/Projects/strand (scripts/install.sh)."
exit 0
