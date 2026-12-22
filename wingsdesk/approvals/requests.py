"""Detect visible CLI approval prompts. Never return a command or send keys."""
import os
from pathlib import Path
import re
import shutil
import subprocess

from wingsdesk import paths


MODEL_CHOICE = "Choose whether to switch models or keep the current model in the Codex terminal."


def model_menu(pane):
    """Recognize a live Codex rate-limit menu, never a usage percentage or old output."""
    lines = [line.strip() for line in pane[-3000:].splitlines() if line.strip()][-16:]
    if not lines:
        return False
    # Compact terminals wrap descriptions and may omit the confirmation footer.
    if re.fullmatch(r"(?i)(?:press )?enter (?:to )?(?:confirm|select|continue|submit)(?:.*esc.*)?", lines[-1]):
        lines.pop()
    text = " ".join(lines)
    menu = re.search(r"(?i)(?:^| )([›❯>] ?)?1\.\s+switch to .{1,240}? "
                     r"([›❯>] ?)?2\.\s+(?:keep (?:the )?|continue with (?:the )?)current model"
                     r"(?: (?:[›❯>] ?)?3\.\s+keep current model \(never show again\)"
                     r"(?: hide future rate limit reminders about switching models)?)?$", text)
    return bool(menu and re.search(r"[›❯>] ?[123]\.", menu[0]))


LIMIT_NOTICE = "Usage limit reached"


def parse_prompt(provider, pane):
    if provider == "claude":
        from wingsdesk.agents.claude_account import NOTICE, visible
        if visible(pane):
            return NOTICE
    if provider == "codex" and model_menu(pane):
        return MODEL_CHOICE
    tail = pane[-12000:].strip()
    # Only match a CLI error at the bottom, never arbitrary message content.
    if provider == "codex" and re.search(
            r"(?im)^[ \t]*[■✖][ \t]+(?:you.ve hit your usage limit|usage limit reached)\b[^\n]*"
            r"(?:\n[ \t]+[^\n›■]{1,160}){0,3}\s*(?:›[^\n]*\n?[^\n]*)?\Z", tail):
        return LIMIT_NOTICE
    questions = {
        "codex": r"Would you like to (?:run the following command|make the following edits)\?",
        "claude": r"(?:Do you want to \w+|Would you like to proceed)",
    }
    if provider not in questions:
        return None
    markers = list(re.finditer(r"(?im)^[ \t]*" + questions[provider], tail))
    if not markers:
        return None
    block = tail[markers[-1].start():]
    # Answered menus remain in visible history. Only allow the CLI's own
    # confirmation footer below the final choice, never later tool output.
    yes = r"Yes, proceed" if provider == "codex" else r"Yes\b"
    menu = re.search(r"(?m)^[ \t›❯>]*1\.\s+" + yes, block)
    if not menu:
        return None
    no = re.search(r"(?m)^[ \t›❯>]*\d+\.[ \t]+No\b[^\n]*", block[menu.end():])
    if not no:
        return None
    footer = block[menu.end() + no.end():].strip()
    if footer and not _hints(footer):
        return None
    if provider == "claude":
        return "Review the requested action in Claude Code."
    if provider == "codex":
        # Codex wraps its question to the width of the terminal. Never join
        # shell lines into a reason, even if the first line was cut short.
        reason = re.search(r"(?im)^[ \t│┃]*(?:Reason|Justification):[ \t]*([^\n]+)", block)
        if reason:
            lines = [reason[1].strip()]
            for raw in block[reason.end():].splitlines()[1:7]:
                line = raw.strip(" │┃\t")
                if (not line or lines[-1].endswith(("?", ".")) or
                        re.match(r"[$>›❯#]|\d+\.|(?:Command|Shell):", line)):
                    break
                lines.append(line)
            text = " ".join(lines)
            if (4 <= len(text) <= 500 and
                    not re.search(r"(?i)token|password|secret|api.key|bearer|credential|://|[=\x00-\x1f`$<>|]|[\w-]{32}", text)):
                return text
        # Fall back to a known program and a sanitized working directory only.
        cmd = re.search(r"(?m)^\s*\$\s+([^\n]+)", block)
        if cmd:
            cwd = re.match(r"cd +(/[\w./-]+)\s*&&", cmd[1])
            location = (" in " + cwd[1].split("/")[-1]) if cwd else ""
            known = re.search(r"\b(python3?|node|npm|cargo|git|systemctl|gnome-terminal|bash)\b", cmd[1])
            if known:
                return "Run " + known[1] + location + ". Inspect the full command in the terminal."
        return "Review the proposed command or edits in Codex."


# A generic question is for display only. It must never become an approval
# or a command that the permission or session controls can answer.
QUESTION = "Needs your answer"


# The line of keys below a menu: "enter to confirm · esc to cancel", in Codex also "enter confirm · esc skip".
_ANSWER = r"(?:press )?enter (?:to )?(?:confirm|select|submit|continue|accept|save)"
_HINT = (_ANSWER + r"|(?:press )?(?:(?:esc|tab|space|shift\+tab|ctrl\+\w|\^\w|[↑↓←→/]+|(?:tab/)?arrow keys) (?:to )?|\w to )"
         r"(?:cancel|exit|quit|go back|back|skip|reject(?: all)?|dismiss|navigate|move|select|toggle|switch|amend|explain|adjust|add notes"
         r"|use this session only|(?:dis|en)able highlighting|edit(?: in \w+)?)")


def _hints(line):
    """The keys named in a menu's last line, or [] if anything else stands there."""
    hints = re.split(r"\s*[·•|,]\s*|\s+or\s+", " ".join(line.lower().split()))
    return hints if all(re.fullmatch(_HINT, h) for h in hints) else []


def terminal_question(pane):
    """Recognize active controls at the bottom of the visible terminal only."""
    lines = [s.strip() for s in pane[-4096:].splitlines() if s.strip()][-20:]
    if not lines:
        return False
    last = lines[-1]
    # Explicit input cues. Ordinary prose ending with a question mark is common.
    if re.search(r"(?i)(?:\[y/n\]|\(y/n\)|\[yes/no\]|\(yes/no\))\s*[:?]?\s*$", last):
        return True
    if re.fullmatch(r"(?i)(?:your (?:answer|choice)|enter (?:your )?(?:answer|choice|selection))\s*:", last):
        return True
    # Match keyboard hints even when split on a narrow terminal. Nothing
    # following a footer may be treated as part of the same menu.
    footers = [_hints(" ".join(lines[-count:])) for count in (1, 2, 3)]
    if any(re.fullmatch(_ANSWER, h) for hints in footers for h in hints):
        return True
    if footers[0]:  # only "esc to cancel": the menu above decides
        lines.pop()
    # Claude's sign-in has no line of keys, and its options wrap in a narrow window. An input box below means it is only quoted.
    if re.search(r"Select login method: (?:❯ ?)?1\. (?:(?!──).){20,400}$|Paste code here(?: if prompted)? ?>[^─]{0,400}$", " ".join(lines)):
        return True
    # Some CLIs omit the footer. Require a selected option in a final
    # numbered list directly below a question, never a bare numbered list.
    i = len(lines)
    selected = False
    while i and re.match(r"^[❯›▶>]?\s*\d+[.)]\s+\S", lines[i-1]):
        selected |= lines[i-1][0] in "❯›▶"
        i -= 1
    return bool(selected and len(lines) - i >= 2 and i and lines[i-1].endswith("?"))


def _codex_access_question(pane):
    """Display only. The overlay can leave bits of old output on either side."""
    from wingsdesk.approvals.codex_live_permissions import full_question
    if full_question(pane) is not None:
        return True
    _, title, tail = pane[-3000:].rpartition("Enable full access?")
    if not title:
        return False
    menu, footer, below = tail.partition("enter select · esc back")
    if not footer:
        return False
    # Some terminals show selection by colour only. The input frame and
    # model status remain below the overlay and may wrap on narrow screens.
    lines = [line.strip() for line in below.splitlines() if line.strip()]
    rest = [line for line in lines if not re.fullmatch(r"[─━]{5,}", line)]
    framed = len(rest) < len(lines)
    if rest:
        if not (rest[0].startswith("› ") or rest[0] == "Ask Codex to do anything"):
            return False
        if len(rest) > 3 or any("·" not in line for line in rest[1:]):
            return False
    selected = re.search(r"[›❯>] *[12]\. ", menu)
    if selected:
        return bool(re.search(r"1\. +Yes, continue anyway.*?2\. +Cancel", menu, re.S))
    if not (framed and rest):
        return False
    return bool(re.search(
        r"1\. +Yes, continue anyway\s+Apply full access for this session.*?"
        r"2\. +Cancel\s+Go back without enabling full access", menu, re.S))


def visible_request(provider, pane):
    if provider == "codex" and _codex_access_question(pane):
        return QUESTION
    known = parse_prompt(provider, pane)
    if known is not None:
        return known
    return QUESTION if terminal_question(pane) else None


def terminal_problem(provider, pane):
    """(state, the agent's own words) for the error it stopped with: signin, limited or failed. ("", "") without one."""
    error = terminal_error(provider, pane)
    if not error:
        return "", ""
    if re.search(r"(?i)/login|\b401\b|sign in again|invalid api key|not logged in|login expired", error):
        return "signin", error
    return "limited" if re.search(r"(?i)hit your .{0,30}limit|usage limit reached", error) else "failed", error


def terminal_error(provider, pane):
    """The error an agent stopped with, in its own words, or "". Only if nothing came after it: no new question and no work."""
    lines = [line.strip() for line in pane[-4096:].splitlines()]
    mark = {"codex": r"■\s*(?!Conversation interrupted)(\S.*)",
            "claude": r"(?:[⎿●⏺∷]\s*(?=API Error|Invalid API key|Error:|Please run /login)"
                      r"|[⎿∷]\s*(?=(?:Not logged in|Login expired) · |You.ve hit your [\w -]{1,30}limit\b|Credit balance is too low))(\S.*)"
            }.get(provider)
    if not mark:
        return ""
    for i in range(len(lines) - 1, -1, -1):
        found = re.fullmatch(mark, lines[i])
        if found:
            break
    else:
        return ""
    words, rest = [found[1]], i + 1
    while rest < len(lines) and lines[rest] and not re.match(r"[─━]{5,}|[›❯>•●⏺■⚠✻✽✶∷⎿▸✗]", lines[rest]):
        words.append(lines[rest])
        rest += 1
    below = lines[rest:]
    prompts = [n for n, line in enumerate(below) if re.match(r"[›❯>](?:\s|$)", line)]
    # One prompt below is the empty input line. A second one, an answer or a working line came after the error.
    if len(prompts) > 1 or any(re.match(r"[•●⏺✻✽✶◦▸✗⎿]", line) for line in below[:prompts[0] if prompts else None]) \
            or re.search(r"(?i)esc (?:to )?interrupt", "\n".join(below)):
        return ""
    text = " ".join(words)
    text = re.sub(r"(?<=/)\s(?=\S)|(?<=\w/)\s+", "", text)  # a path that was cut at the edge of the window
    if re.search(r"(?i)\bsk-|bearer\s|(?:token|password|secret|api.key)\s*[=:]|[\w-]{40}", text):
        return "Details are in its terminal."
    return re.sub(r"\S+@\S+", "(hidden)", text)[:300]


def screen(directory, name, provider, *, single=False):
    """The visible text of this agent's terminal, or ""."""
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name):
        return ""
    root = Path(directory).resolve()
    if provider == "claude":
        from wingsdesk.agents.claude_account import active_prompt
        shown = active_prompt(root, name)
        if shown is not None:
            return shown
    # An agent may run in its own tmux folder or in the usual one. The folder can also be left from an earlier start.
    private = root / ("tmux-" + provider)
    if private.is_dir():
        own = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        shown = _pane(root, name, provider, {**own, "TMUX_TMPDIR": str(private)}, single and provider in {"codex", "claude"})
        if shown:
            return shown
    # In the usual place another WingsDesk may have an agent of the same name. Its words must never show here.
    from wingsdesk.desktop.terminal import target
    try:
        owner = target(root, name).identity
    except (OSError, ValueError):
        owner = None  # started without the app
        if not os.environ.get("TMUX_TMPDIR") and root != paths.current().data:
            return ""
    return _pane(root, name, provider, os.environ.copy(), False, owner)


def _pane(root, name, provider, env, single, owner=None):
    binary = shutil.which("tmux") or str(paths.ROOT / ".tools/bin/tmux")
    def tmux(*args):
        return subprocess.run([binary, *args], env=env, timeout=0.5,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              check=True).stdout.decode("utf-8", "replace")

    target = "wingsdesk-" + name
    try:
        if owner:
            # "server pid, session, pane, pane pid", as noted when the app started this agent.
            pane = owner.split()[2].decode("ascii")
            found = tmux("display-message", "-p", "-t", pane, "#{pid} #{session_id} #{pane_id} #{pane_pid}")
            return tmux("capture-pane", "-p", "-J", "-t", pane) if found.strip().encode() == owner else ""
        # A chat rename leaves the wrapper's original tmux name unchanged.
        # Never guess between multiple terminals or inspect unrelated sessions.
        if single:
            candidates = [n for n in tmux("list-sessions", "-F", "#{session_name}").splitlines()
                          if re.fullmatch("wingsdesk-" + provider + "(-[0-9]+)?", n)]
            if target not in candidates and len(candidates) == 1:
                target = candidates[0]
        return tmux("capture-pane", "-p", "-J", "-t", "=" + target + ":")
    except (OSError, subprocess.SubprocessError):
        return ""
