#!/bin/sh
# WingsDesk setup. Finds a usable Python (3.11+ with venv), otherwise
# uses uv, and if neither exists downloads uv (official installer, this folder
# only, no sudo, PATH untouched) to fetch a private Python 3.12.
set -eu
cd "$(dirname "$0")/.."
ROOT=$(pwd)

for py in "$ROOT/.tools/desktop-qt/bin/python" python3.12 python3.11 python3.13 python3 "$ROOT"/.tools/python/cpython-3.12-*/bin/python3.12; do
    if command -v "$py" >/dev/null 2>&1 &&
       "$py" -c 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3,11))' >/dev/null 2>&1; then
        exec "$py" install_desktop.py "$@"
    fi
done

find_uv() {
    for uv in "$ROOT/.tools/uv/uv" "$(command -v uv 2>/dev/null || true)" \
              "$ROOT/.tools/bin/uv" "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
        if [ -n "$uv" ] && [ -x "$uv" ] && "$uv" --version >/dev/null 2>&1; then
            echo "$uv"
            return 0
        fi
    done
    return 1
}

if ! UV=$(find_uv); then
    echo "No Python 3.11+ found. Downloading uv to fetch a private Python 3.12 (this folder only, no sudo)..."
    mkdir -p "$ROOT/.tools/uv"
    script="$ROOT/.tools/uv/install.sh"
    if command -v curl >/dev/null 2>&1; then
        curl --proto '=https' --tlsv1.2 -LsSf https://astral.sh/uv/install.sh -o "$script"
    elif command -v wget >/dev/null 2>&1; then
        wget -q --https-only -O "$script" https://astral.sh/uv/install.sh
    else
        echo "Setup needs curl or wget to download Python. Install one of them and run this again." >&2
        exit 1
    fi
    # Official installer options: install into our folder, do not edit shell profiles.
    UV_INSTALL_DIR="$ROOT/.tools/uv" UV_NO_MODIFY_PATH=1 INSTALLER_NO_MODIFY_PATH=1 sh "$script" >/dev/null
    rm -f "$script"
    if ! UV=$(find_uv); then
        echo "Could not set up Python automatically. Check the network connection and run this again." >&2
        exit 1
    fi
fi
exec "$UV" run --no-project --python 3.12 install_desktop.py "$@"
