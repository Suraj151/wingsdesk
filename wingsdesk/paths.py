"""Where this copy of the program keeps the owner's settings, chats, uploads and older copies.

An installed app lies in ~/.wingsdesk/app, with the owner's folders beside it, so an update replaces only app/.
Any other copy, such as a Git checkout or a test, keeps everything in its own folder and never opens the owner's chats.
Nothing here moves or creates anything. Server, window and agents all ask this module, so they can't disagree.
"""
from collections import namedtuple
from pathlib import Path

from wingsdesk import places

ROOT = Path(__file__).resolve().parents[1]
Paths = namedtuple("Paths", "config data uploads backups")


def profile(root=None):
    """The folder around an installed program, or None for a program that stands alone."""
    root = Path(root or ROOT)
    home = root.parent
    beside = root.name == "app" and any((home / name).exists() for name in ("installed.json", ".pending", *places.PARTS))
    return home if beside else None


def current(root=None):
    """The folders to use now. Raises places.RecoveryRequired rather than showing an empty chat."""
    root = Path(root or ROOT)
    home = profile(root)
    if home is None:
        return Paths(root, root / "data", root / "uploads", None)
    if places.inspect_profile(home)[0] not in ("active", "repair"):
        raise places.RecoveryRequired(f"The installation in {home} was not finished")
    return Paths(home / "config", home / "data", home / "uploads", home / "backups")


def ready(root=None):
    """Before the first write of a start. An installation that stands alone needs nothing."""
    home = profile(root)
    if home:
        current(root)
        places.activate(home)
