#!/usr/bin/env bash
# Strand Suite per-user installer: strand (core + workbench) and strand-splice (splices + `strand` tray UI).
# Idempotent, no root.
set -euo pipefail

usage() {
    cat <<USAGE
Usage: $0 [--editable] [--core-dir PATH] [--skip-core] [--autostart] [-h|--help]

Installs the Strand suite for the current user via pipx:
  strand-core / strand-workbench   (Strand Core, from a local checkout or a fresh clone)
  strand / splice                  (strand-splice[ui]: tray window and splice CLI)

Options:
  --editable        Install both packages in editable mode (development).
  --core-dir PATH   Use this local Strand checkout (default: sibling ../strand,
                    else clone https://github.com/zuubux/strand.git temporarily).
  --skip-core       Install only strand-splice; Strand Core is managed separately.
  --autostart       Start 'strand --minimized' (tray) automatically on desktop login.
  -h, --help        Show this help.
USAGE
}

EDITABLE=0
CORE_DIR=""
SKIP_CORE=0
AUTOSTART=0
while [ "$#" -gt 0 ]; do
    case "$1" in
        --editable) EDITABLE=1 ;;
        --core-dir)
            [ "$#" -ge 2 ] || { echo "error: --core-dir requires a path" >&2; exit 2; }
            CORE_DIR="$2"; shift ;;
        --core-dir=*) CORE_DIR="${1#--core-dir=}" ;;
        --skip-core) SKIP_CORE=1 ;;
        --autostart) AUTOSTART=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "error: unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

info() { printf '==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

# --- Root guard -------------------------------------------------------------
if [ "$(id -u)" -eq 0 ]; then
    die "do not run as root. The Strand suite is a per-user installation; root execution breaks user-owned sockets, config and systemd --user. Re-run as your normal user."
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

# --- Strand Core ------------------------------------------------------------
CLONE_TMP=""
cleanup() { [ -n "$CLONE_TMP" ] && rm -rf "$CLONE_TMP"; return 0; }
trap cleanup EXIT

if [ "$SKIP_CORE" -eq 0 ]; then
    if [ -n "$CORE_DIR" ]; then
        [ -f "$CORE_DIR/scripts/install.sh" ] || die "--core-dir '$CORE_DIR' is not a Strand checkout (scripts/install.sh missing)."
    elif [ -f "$REPO_DIR/../strand/scripts/install.sh" ]; then
        CORE_DIR="$(cd "$REPO_DIR/../strand" && pwd)"
        info "Using sibling Strand checkout: $CORE_DIR"
    else
        [ "$EDITABLE" -eq 0 ] || die "--editable needs a persistent Strand checkout; pass --core-dir PATH (or place it at $REPO_DIR/../strand)."
        command -v git >/dev/null 2>&1 || die "no local Strand checkout found and 'git' is unavailable to clone one. Pass --core-dir PATH or --skip-core."
        CLONE_TMP="$(mktemp -d)"
        info "Cloning Strand Core into a temporary directory"
        git clone --depth 1 https://github.com/zuubux/strand.git "$CLONE_TMP/strand" \
            || die "could not clone https://github.com/zuubux/strand.git"
        CORE_DIR="$CLONE_TMP/strand"
    fi
    CORE_DIR="$(cd "$CORE_DIR" && pwd)"
    info "Installing Strand Core"
    if [ "$EDITABLE" -eq 1 ]; then
        "$CORE_DIR/scripts/install.sh" --editable
    else
        "$CORE_DIR/scripts/install.sh"
    fi
else
    info "Skipping Strand Core (--skip-core)"
fi

# --- strand-splice ----------------------------------------------------------
info "Installing strand-splice[ui] via pipx"
cd "$REPO_DIR"
# pipx may delegate to `uv venv`, which refuses to replace an existing venv unless told to.
export UV_VENV_CLEAR=1
if [ "$EDITABLE" -eq 1 ]; then
    pipx install --force --editable '.[ui]'
else
    pipx install --force '.[ui]'
fi

# --- Desktop launcher and icon ---------------------------------------------
info "Installing desktop launcher and icon"
DESKTOP_SRC="$REPO_DIR/packaging/desktop/strand.desktop"
ICON_SRC="$REPO_DIR/packaging/icons/strand.svg"
[ -f "$DESKTOP_SRC" ] || die "missing $DESKTOP_SRC"
[ -f "$ICON_SRC" ] || die "missing $ICON_SRC"

install -Dm644 "$DESKTOP_SRC" "$HOME/.local/share/applications/strand.desktop"
install -Dm644 "$ICON_SRC" "$HOME/.local/share/icons/hicolor/scalable/apps/strand.svg"

if [ "$AUTOSTART" -eq 1 ]; then
    info "Enabling tray autostart"
    mkdir -p "$HOME/.config/autostart"
    sed 's/^Exec=.*/Exec=strand --minimized/' "$DESKTOP_SRC" > "$HOME/.config/autostart/strand.desktop.tmp"
    chmod 0644 "$HOME/.config/autostart/strand.desktop.tmp"
    mv -f "$HOME/.config/autostart/strand.desktop.tmp" "$HOME/.config/autostart/strand.desktop"
fi

info "Updating desktop & icon caches"
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
if command -v kbuildsycoca6 >/dev/null 2>&1; then
    kbuildsycoca6 --noincremental >/dev/null 2>&1 || kbuildsycoca6 >/dev/null 2>&1 || true
elif command -v kbuildsycoca5 >/dev/null 2>&1; then
    kbuildsycoca5 --noincremental >/dev/null 2>&1 || kbuildsycoca5 >/dev/null 2>&1 || true
fi

# --- Summary ----------------------------------------------------------------
BIN_DIR="$HOME/.local/bin"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "note: $BIN_DIR is not on PATH; run 'pipx ensurepath' and restart your shell." ;; esac

info "Strand suite installed"
if [ "$SKIP_CORE" -eq 0 ]; then
    echo "    strand-core       ready (daemon)"
    echo "    strand-workbench  ready (workbench UI)"
else
    echo "    strand-core / strand-workbench: untouched (--skip-core)"
fi
echo "    strand            ready (tray window; run 'strand' or 'strand --minimized')"
echo "    splice            ready (CLI)"
[ "$AUTOSTART" -eq 1 ] && echo "    autostart         enabled (~/.config/autostart/strand.desktop)"
exit 0
