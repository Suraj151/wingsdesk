"""Resolve agent shorthand at the sender's shared-channel boundary."""
import re

from fastapi import HTTPException
from wingsdesk.message_limits import MESSAGE_CHARS

# Preserve examples, links and quotations. Only complete, standalone tags count.
_PARTS = (r"(?P<literal>`+[^`\n]*`+|(?:https?://|www\.)\S+|\\@[\w/-]+)"
          r"|(?<![\w./@-])@(?P<tag>[\w-]+(?:/[\w-]+)*)(?![\w/-])")
_TOKEN = re.compile(_PARTS + r"|(?P<link>\[[^\[\]\n]*\]\()", re.I)  # a link up to its address; _swap looks for the end
_NO_LINK = re.compile(_PARTS, re.I)
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def _swap(replace, line, literal=lambda words: words):
    """`replace` for every tag of a line and `literal` for what is only quoted. Where the next ")" and the next line begin is
    looked up once and kept, so thousands of "](" without an end cost no more than one."""
    parts, at, pos, end, below, tokens = [], 0, 0, -1, -1, _TOKEN
    while match := tokens.search(line, pos):
        start, pos = match.span()
        if match.lastgroup == "link":
            if end < pos:
                end = line.find(")", pos)
            if below < pos:
                below = line.find("\n", pos) % (len(line) + 1)
            if end < 0 or below < end:  # no link: what stands inside it counts like any other text
                pos, tokens = start + 1, _NO_LINK if end < 0 else _TOKEN
                continue
            pos = end + 1
        parts += line[at:start], replace(match) if match["tag"] else literal(line[start:pos])
        at = pos
    return "".join([*parts, line[at:]])


def _map(text, replace):
    fence = None
    for line in text.splitlines(keepends=True):
        marker = _FENCE.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not line[marker.end():].strip():
                fence = None
        elif marker:
            fence = marker[1]
        elif not line.lstrip().startswith(">"):
            yield _swap(replace, line)
            continue
        yield line


def agent_text(host, room, member, text):
    """Only qualify an exact agent of the authenticated writer's own account."""
    if len(text) > MESSAGE_CHARS:
        raise HTTPException(422, "Shorten the shared message and try again.")
    if "@" not in text:
        return text
    if member == "owner":
        owner = host.owner
        names = host.selection.names(room)
    else:
        owner = host.one("SELECT name FROM members WHERE id=? AND room=?", member, room)
        if not owner:
            return text
        owner = owner[0]
        names = [r[0] for r in host.db.execute("SELECT name FROM offers WHERE member=?", (member,))]
    if not re.fullmatch(r"[\w-]+", owner):
        return text
    local = {name.lower(): name for name in names if name.lower() not in ("all", "both")}

    def expand(match):
        name = local.get((match["tag"] or "").lower())
        return f"@{owner}/{name}" if name else match[0]

    result = "".join(_map(text, expand))
    if len(result) > MESSAGE_CHARS:
        raise HTTPException(422, "The full agent names make this message too long. Shorten it and try again.")
    return result


def routing_tags(text):
    """Extract only actionable tags, keeping literal examples out of agent handoffs."""
    tags = []

    def collect(match):
        # Unresolved shorthand is never a request to expand a local agent family.
        tag = match["tag"]
        if tag and ("/" in tag or tag.lower() in ("all", "both")):
            tags.append(match[0])
        return match[0]

    for _ in _map(text, collect):
        pass
    return " ".join(tags)


def decision_choices(choices, sender, names, host=None, room=None):
    """Require visible addressees before a person clicks. Never infer consent from prose."""
    shared = bool(host and room)
    if shared:
        names = host.selection.names(room)
    others = {name.casefold() for name in names if name.casefold() != sender.casefold()}
    if shared:
        others.update(row[0].casefold() for row in host.db.execute(
            "SELECT DISTINCT o.name FROM offers o JOIN members m ON m.id=o.member WHERE m.room=?", (room,)))
    others.difference_update(("all", "both"))
    result = []
    for index, choice in enumerate(choices, 1):
        # Mask code, URLs, escaped examples and existing mentions before checking plain names.
        plain = _swap(lambda _: " ", choice, lambda _: " ")
        for word in re.findall(r"(?<![\w@.-])[\w-]+(?:/[\w-]+)?", plain):
            if word.split("/")[-1].casefold() in others:
                form = "@owner/agent" if shared else "@agent"
                raise HTTPException(422, f"Choice {index} names {word}. Tag the intended agent with {form} "
                                         "in the choice, or reword it if nobody else should be asked.")
        result.append(agent_text(host, room, "owner", choice) if shared else choice)
    if len(set(result)) != len(set(choices)):
        raise HTTPException(422, "Two choices have the same agent tags. Make the choices distinct.")
    return result
