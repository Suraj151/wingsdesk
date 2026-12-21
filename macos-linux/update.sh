#!/bin/sh
# Update the installed WingsDesk. Always run as the desktop user.
# A Git checkout on a branch is brought up to date and installed. A ZIP folder, or the installed app itself,
# downloads the newest version from GitHub.
set -eu
cd "$(dirname "$0")/.."
if [ ! -e .git ] || ! git symbolic-ref -q HEAD >/dev/null; then
    exec sh macos-linux/install_desktop.sh --download "$@"
fi
# Never merge, rebase, reset, or stash local changes.
git -c merge.autoStash=false -c rebase.autoStash=false pull --no-rebase --ff-only --no-autostash
exec sh macos-linux/install_desktop.sh "$@"
