#!/bin/sh
cd "$(dirname "$0")" || exit 1
sh install_desktop.sh "$@"
result=$?
if [ "$result" != 0 ]; then
    printf "Setup did not finish. Press Return to close. "
    read -r answer
fi
exit "$result"
