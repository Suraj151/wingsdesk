"""Which text is a command of the chat. Everything that reads commands asks here; the page has the same rule (chat.js, composerCommand).

A command that takes no words counts only alone: "/clear the cache, then test" is a message to the agents, not an order to
delete the chat.
"""
ALONE = ("/clear", "/continue", "/hatmaking", "/roastreview")
WITH_WORDS = ("/artchallenge", "/poetry")


def command(text):
    """-> (the command, the words after it), or ("", "") for an ordinary message."""
    first, *rest = text.split(None, 1) or [""]
    name, words = first.lower(), rest[0].strip() if rest else ""
    if name in WITH_WORDS or name in ALONE and not words:
        return name, words
    return "", ""
