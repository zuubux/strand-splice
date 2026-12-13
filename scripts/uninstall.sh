#!/usr/bin/env bash
# strand-splice per-user uninstaller (idempotent, no root).
# The strand desktop app and Strand Core are removed via ~/Projects/strand/scripts/uninstall.sh.
set -euo pipefail

usage() {
    cat <<USAGE
Usage: $0 [--purge] [-h|--help]

Removes strand-splice (the 'splice' CLI and strand_splice.core) via pipx.

Options:
  --purge           Also delete ~/.config/strand-splice.
  -h, --help        Show this help.
USAGE
}

PURGE=0
while [ "$#" -gt 0 ]; do
    case "$1" in
        --purge) PURGE=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "error: unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

info() { printf '==> %s\n' "$*"; }

if [ "$(id -u)" -eq 0 ]; then
    printf 'error: do not run as root; strand-splice is a per-user installation.\n' >&2
    exit 1
fi

# --- strand-splice ----------------------------------------------------------
info "Removing strand-splice"
if command -v pipx >/dev/null 2>&1; then
    pipx uninstall strand-splice 2>/dev/null || true
else
    echo "note: pipx not found; skipping package removal."
fi

# --- strand-splice config ---------------------------------------------------
if [ "$PURGE" -eq 1 ]; then
    info "Purging ~/.config/strand-splice"
    rm -rf "$HOME/.config/strand-splice"
else
    echo "note: preserved ~/.config/strand-splice (use --purge to delete)."
fi

info "strand-splice uninstalled."
echo "    The 'strand' desktop app and Strand Core are removed with ~/Projects/strand/scripts/uninstall.sh."
exit 0
