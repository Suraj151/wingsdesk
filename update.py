"""Refresh WingsDesk on Linux or macOS. Use --local for already updated files."""
import argparse
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true", help="Skip Git and use the files already here")
    parser.add_argument("--no-launch", action="store_true")
    parser.add_argument("--shortcut-only", action="store_true", help="Refresh the launcher without opening the app")
    parser.add_argument("--user-services", action="store_true")
    args = parser.parse_args()
    if not sys.platform.startswith(("linux", "darwin")):
        parser.error("Use the Windows installer on Windows")
    root = Path(__file__).resolve().parent
    script = "install_desktop.sh" if args.local else "update.sh"
    flags = ["--" + key.replace("_", "-") for key, value in vars(args).items() if value and key != "local"]
    return subprocess.call(["sh", "macos-linux/" + script, *flags], cwd=root)


if __name__ == "__main__":
    sys.exit(main())
