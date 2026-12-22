"""What counts as one reaction: shared by the chat log, the host of a team channel and its members."""
import unicodedata

ALLOWED = "\u200d\ufe0f\u20e3#*0123456789"  # joiners, the emoji form and keycaps


def reaction_emoji(value) -> str | None:
    """One emoji as typed by the picker or the quick bar, "" to take one back, None when it is not an emoji."""
    if value == "":
        return ""
    if not isinstance(value, str) or not 0 < len(value) <= 16 or value != value.strip():
        return None
    if any(unicodedata.category(c)[0] in "LNPZC" and c not in ALLOWED for c in value):
        return None
    if not any(unicodedata.category(c) == "So" or c == "\u20e3" for c in value):  # at least one picture
        return None
    return value
