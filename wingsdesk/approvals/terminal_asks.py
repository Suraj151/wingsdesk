"""What an agent's terminal asks of its owner, in plain words. For display only: nothing here answers or sends a key.

The words are those of the installed programs (Claude Code 2.1.353, Codex 0.179.0); tests/screens has the recordings.
"""
import re

from wingsdesk.approvals import requests

STILL = 5  # seconds without a change before an unknown screen counts as waiting

# (words of the question, what the app says after the agent's name). The first match counts, so the exact ones come first.
_ASKS = (
    (r"Select login method|Choose how you want to use Codex|Paste code here|Finish signing in|one-time code", None),
    (r"Trust this folder\?|Do you trust ", "asks whether it may trust this folder."),
    (r"Hooks need review", "found new or changed hooks and asks whether they may run."),
    (r"New MCP servers? found|\d+ new MCP servers", "found a new tool server (MCP) and asks whether to use it."),
    (r"MCP server to run tool", "asks whether it may use a tool."),
    (r"Detected a custom API key", "found an API key on this computer and asks whether to use it."),
    (r"Choose the text style", "asks which colours to use."),
    (r"Bypass Permissions mode", "asks whether it may work without asking for permission."),
    (r"Enable full access\?", "asks whether it may have full access."),
    (r"Update available", "asks whether to update now."),
    (r"Select model|Try new model|Use existing model", "asks which model to use."),
    (r"Settings (?:Error|Warning)", "found a problem in its settings and asks how to go on."),
    (r"Implement this plan\?|Ready to code\?", "has a plan ready and asks whether to start."),
    (r"Resume from summary", "asks how to continue the earlier session."),
)
QUESTION = "needs your answer."
SIGN_IN = "needs you to sign in."
WAITS = "is waiting for something in its terminal."
_HIDDEN = "(hidden)"
_SECRET = re.compile(r"(?i)token|password|secret|api.?key|bearer|credential|\bsk-|\bcode\b.*\d")


# Account switches can put a branch title inside Claude's top divider.
_BRANCH = r"[─━]+[ \t]+.*\(Branch\)[ \t]*[─━]+"
# A named session puts its name at the left of the same rule: " #general | Private… ─". Seen 2026-12-23.
_TITLED = r"[^\n]*\S[ \t]+[─━]+"
_DIVIDER = re.compile(rf"^(?:[─━]{{5,}}.*|{_BRANCH}|{_TITLED}(?=\n❯))$", re.M)


def ask(pane):
    """(state, words) for a question that stands at the bottom of this screen."""
    # Only the question's own part is read, never an answer of the agent further up. Claude draws a line above it.
    part = _DIVIDER.split(pane)[-1]
    text = " ".join(" ".join([line for line in part.splitlines() if line.strip()][-18:]).split())
    found = [(m.start(), said) for words, said in _ASKS for m in [_last(words, text)] if m]
    if not found:
        return "question", QUESTION
    said = max(found, key=lambda f: f[0])[1]
    tool = re.search(r'Allow the ([\w.-]{1,40}) MCP server to run tool "([\w.-]{1,60})"\?', text)
    if tool and "use a tool" in (said or ""):
        said = f"asks whether it may use the tool {tool[2]} of {tool[1]}."
    return ("question", said) if said else ("signin", SIGN_IN)


def _last(words, text):
    found = None
    for found in re.finditer(words, text):
        pass
    return found


def signed_out(provider, pane):
    """Claude's line below the message box says so from the start, before anything was asked."""
    if provider != "claude":
        return False
    below = _DIVIDER.split(pane)
    return len(below) > 2 and bool(re.search(r"(?:Not logged in|Login expired) · (?:Please )?run /login\s*$", below[-1], re.M))


def ready(provider, pane):
    """Is the message box there? Then the agent can be written to, whatever its answers say."""
    # Claude lists its background tasks below the box (up to six lines and "↓ n more"), so it looks further up.
    lines = [line.strip() for line in pane.rstrip().splitlines() if line.strip()][-(24 if provider == "claude" else 14):]
    mark = {"claude": "❯", "codex": "›"}.get(provider)
    for n, line in enumerate(lines):
        if not mark or not re.match(mark + r"(?:\s|$)", line):
            continue
        if provider == "claude" and n and re.match(r"[─━]{5,}", lines[n - 1]):
            return True
        # After an account switch Claude can interrupt the upper rule with
        # a branch title. Require the lower rule too, so a menu is not an input.
        if (provider == "claude" and 0 < n < len(lines) - 1
                and (re.fullmatch(_BRANCH, lines[n - 1]) or re.fullmatch(_TITLED, lines[n - 1]))
                and re.fullmatch(r"[─━]{5,}", lines[n + 1])):
            return True
        if provider == "codex" and not re.match(r"›\s*\d+\.", line) and not any(re.match(r"\d+\.\s", x) for x in lines[n + 1:]):
            return True
    return False


def last_lines(pane, count=8):
    """The last lines as plain text. Keys, codes, links and e-mail addresses stay in the terminal."""
    kept = []
    for line in pane.splitlines():
        line = re.sub(r"[\u2500-\u259f\u2800-\u28ff]+", " ", line).strip()
        if not line:
            continue
        if _SECRET.search(line):
            line = _HIDDEN
        line = re.sub(r"\S+@\S+|\w+://\S+|[\w%&=+/.~-]{32,}|\b[A-Z0-9]{4}-[A-Z0-9]{4,5}\b", _HIDDEN, line)
        kept.append(line[:160])
    return "\n".join(kept[-count:])


class Still:
    """Remembers since when each terminal shows the same words. The overview is read every few seconds anyway."""

    def __init__(self):
        self.seen = {}

    def waits(self, name, provider, pane, now):
        # Moving pictures don't count as a change, a running clock does.
        words = hash(" ".join(re.findall(r"\w+", pane)))
        same, since = self.seen.get(name, (None, now))
        if same != words:
            since = now
        self.seen[name] = words, since
        return (now - since >= STILL and bool(re.search(r"\w", pane)) and not ready(provider, pane)
                and not re.search(r"(?i)(?:esc|ctrl\+c) (?:to )?interrupt", pane))


def look(provider, pane):
    """What to show for this screen: {} or state, asks, lines, error. `requests` recognizes permissions itself."""
    if requests.terminal_question(pane) or provider == "codex" and requests.visible_request(provider, pane) == requests.QUESTION:
        state, said = ask(pane)
        return dict(state=state, asks=said, **({"lines": last_lines(pane)} if said == QUESTION else {}))
    state, error = requests.terminal_problem(provider, pane)
    if error:
        return dict(state=state, error=error)
    if signed_out(provider, pane):
        return dict(state="signin", asks=SIGN_IN)
    return {}
