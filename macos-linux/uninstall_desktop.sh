#!/bin/sh
# Offline uninstall, including systems whose default Python is older than 3.11.
set -eu
cd "$(dirname "$0")/.."
home=${WINGSDESK_HOME:-"$HOME/.wingsdesk"}
for py in "$home/app/.tools/desktop-qt/bin/python" "$PWD/.tools/desktop-qt/bin/python" \
          python3.12 python3.11 python3.13 python3 "$home"/app/.tools/python/cpython-*/bin/python3; do
    if command -v "$py" >/dev/null 2>&1 &&
       "$py" -c 'import sys; sys.exit(sys.version_info < (3,11))' >/dev/null 2>&1; then
        exec "$py" uninstall_desktop.py
    fi
done
echo "Could not find Python 3.11 or newer. Install it and run this command again." >&2
exit 1
