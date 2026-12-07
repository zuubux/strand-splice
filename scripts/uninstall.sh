#!/usr/bin/env bash
# Strand Suite per-user uninstaller (idempotent, no root).
set -euo pipefail

usage() {
    cat <<USAGE
Usage: $0 [--purge] [--keep-core] [--core-dir PATH] [-h|--help]

Removes strand-splice (the 'strand' tray UI and 'splice' CLI) and, by default, Strand Core.

Options:
  --purge           Also delete configuration, data and caches (including memory.db
                    and ~/.config/strand-splice).
  --keep-core       Leave Strand Core (and the shared icon) installed.
  --core-dir PATH   Strand checkout whose scripts/uninstall.sh to use (default: sibling ../strand).
  -h, --help        Show this help.
USAGE
}

PURGE=0
KEEP_CORE=0
CORE_DIR=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        --purge) PURGE=1 ;;
        --keep-core) KEEP_CORE=1 ;;
        --core-dir)
            [ "$#" -ge 2 ] || { echo "error: --core-dir requires a path" >&2; exit 2; }
            CORE_DIR="$2"; shift ;;
        --core-dir=*) CORE_DIR="${1#--core-dir=}" ;;
        -h|--help) usage; exit 0 ;;
        *) echo "error: unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

info() { printf '==> %s\n' "$*"; }

if [ "$(id -u)" -eq 0 ]; then
    printf 'error: do not run as root; the Strand suite is a per-user installation.\n' >&2
    exit 1
fi

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USER_NAME="${USER:-$(id -un)}"

# --- Stop running UI/tray ---------------------------------------------------
# pkill never matches this script: its command line is 'bash .../uninstall.sh', not these patterns.
info "Stopping running strand UI/tray processes"
pkill -u "$USER_NAME" -f "strand_splice.ui.app" 2>/dev/null || true
pkill -u "$USER_NAME" -x "strand" 2>/dev/null || true

# --- strand-splice ----------------------------------------------------------
info "Removing strand-splice"
if command -v pipx >/dev/null 2>&1; then
    pipx uninstall strand-splice 2>/dev/null || true
else
    echo "note: pipx not found; skipping package removal."
fi

info "Removing launcher, autostart entry and icon"
rm -f "$HOME/.local/share/applications/strand.desktop"
rm -f "$HOME/.config/autostart/strand.desktop"
if [ "$KEEP_CORE" -eq 0 ]; then
    rm -f "$HOME/.local/share/icons/hicolor/scalable/apps/strand.svg"
else
    echo "note: --keep-core: shared icon strand.svg preserved."
fi

# --- Strand Core ------------------------------------------------------------
if [ "$KEEP_CORE" -eq 0 ]; then
    if [ -z "$CORE_DIR" ] && [ -f "$REPO_DIR/../strand/scripts/uninstall.sh" ]; then
        CORE_DIR="$REPO_DIR/../strand"
    fi
    if [ -n "$CORE_DIR" ] && [ -f "$CORE_DIR/scripts/uninstall.sh" ]; then
        info "Uninstalling Strand Core via $CORE_DIR/scripts/uninstall.sh"
        if [ "$PURGE" -eq 1 ]; then
            "$CORE_DIR/scripts/uninstall.sh" --purge
        else
            "$CORE_DIR/scripts/uninstall.sh"
        fi
    else
        [ -z "$CORE_DIR" ] || echo "warning: no scripts/uninstall.sh in --core-dir '$CORE_DIR'; using built-in fallback." >&2
        info "No local Strand checkout found; removing Strand Core directly"
        pkill -u "$USER_NAME" -f "strand-workbench" 2>/dev/null || true
        systemctl --user stop strand.service 2>/dev/null || true
        systemctl --user disable strand.service 2>/dev/null || true
        rm -f "$HOME/.config/systemd/user/strand.service"
        systemctl --user daemon-reload 2>/dev/null || true
        systemctl --user reset-failed strand.service 2>/dev/null || true
        if command -v pipx >/dev/null 2>&1; then
            pipx uninstall strand 2>/dev/null || true
        fi
        rm -f "$HOME/.local/share/applications/strand-workbench.desktop"
        if [ "$PURGE" -eq 1 ]; then
            rm -rf "$HOME/.config/strand" "$HOME/.local/share/strand" "$HOME/.cache/strand"
        else
            echo "note: preserved ~/.config/strand, ~/.local/share/strand, ~/.cache/strand (use --purge to delete)."
        fi
    fi
else
    info "Keeping Strand Core (--keep-core)"
fi

# --- strand-splice config ---------------------------------------------------
if [ "$PURGE" -eq 1 ]; then
    info "Purging ~/.config/strand-splice"
    rm -rf "$HOME/.config/strand-splice"
else
    echo "note: preserved ~/.config/strand-splice (use --purge to delete)."
fi

# --- Caches -----------------------------------------------------------------
info "Updating desktop & icon caches"
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
if command -v kbuildsycoca6 >/dev/null 2>&1; then
    kbuildsycoca6 --noincremental >/dev/null 2>&1 || kbuildsycoca6 >/dev/null 2>&1 || true
elif command -v kbuildsycoca5 >/dev/null 2>&1; then
    kbuildsycoca5 --noincremental >/dev/null 2>&1 || kbuildsycoca5 >/dev/null 2>&1 || true
fi

info "Strand suite uninstalled."
exit 0
