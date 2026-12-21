#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
umask 077
if [ ! -x .venv/bin/python ]; then
    python3 -m venv .venv
fi
if [ "${1:-}" != "--check" ] && [ "${1:-}" != "--uninstall" ]; then
    .venv/bin/python -m pip install -q -r requirements.txt
    .venv/bin/python -m wingsdesk.server.voice_engine || echo "Voice setup failed. Retry the installer when online." >&2
fi
exec .venv/bin/python -B desktop_setup.py "$@"
