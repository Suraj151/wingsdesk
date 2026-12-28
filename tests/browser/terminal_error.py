"""An agent that stopped with an error says so above the message box, with its terminal one click away."""
import json
from live_harness import LiveRoom

ROW = {"name": "codex", "label": "Codex", "provider": "codex", "state": "failed",
       "error": "failed to load <b>workspace</b> requirements: invalid configuration at /home/x/.codex/config.toml:23:14"}
ROW["error"] += "/" + "x" * 160

if __name__ == "__main__":
    with LiveRoom() as room:
        room.open_page()
        room.js("window.opened = []; window.pywebview = {api: {open_terminal: name => { opened.push(name); return Promise.resolve(''); }}}, true")
        box = "document.getElementById('terminal-questions')"

        def tell(*rows):
            return room.js(f"document.dispatchEvent(new CustomEvent('agents-overview', {{detail: {json.dumps(rows)}}})), "
                           f"{{text: {box}.textContent, shown: !{box}.hidden && {box}.getClientRects().length > 0, html: !!{box}.querySelector('b'), "
                           f"right: {box}.scrollWidth <= {box}.clientWidth}}")
        for width, height in ((1280, 800), (360, 740)):
            room.resize(width, height)
            got = tell(ROW)
            assert got["shown"] and got["right"] and not got["html"], got
            assert got["text"] == "Codex stopped with an error: " + ROW["error"] + " Open terminal×", got
            room.js(f"{box}.querySelector('button').click(), true")
            room.wait("opened.length > 0 && opened.at(-1) === 'codex'", "the terminal opens")
            got = tell({**ROW, "state": "question", "error": None})
            assert got["text"].startswith("Codex needs your answer in the terminal."), got
            assert not tell({**ROW, "state": "working", "error": None})["shown"]
            room.js("delete window.pywebview")
            assert 'WingsDesk → Terminals' in tell(ROW)['text']
            assert not room.js(f"!!{box}.querySelector('button:not(.notice-close)')")
            room.js("window.pywebview = {api: {open_terminal: async name => false}}")
            assert 'Open terminal' in tell(ROW)['text']
            room.js(f"{box}.querySelector('button').click()")
            room.wait("[...document.querySelectorAll('.toast')].some(t=>t.innerText.includes('WingsDesk → Terminals'))", "fallback")
            assert 'Switch to the window' in tell({**ROW, 'provider':'gemini', 'name':'gemini'})['text']
            assert not room.js(f"!!{box}.querySelector('button:not(.notice-close)')")
            room.js("window.pywebview.api.open_terminal = async name => {opened.push(name); return true}")
            # 23 Dec 2026 (#5729): the notice could not be closed. × closes it for this agent and this sentence only.
            limited = {**ROW, "state": "limited", "error": "You've hit your usage limit."}
            other = {**ROW, "name": "claude", "label": "Claude", "provider": "claude"}
            got = tell(limited, other)
            assert got["shown"] and "Codex reached its usage limit." in got["text"] and "Claude stopped" in got["text"], got
            close = f"{box}.querySelector('button.notice-close')"
            fits = room.js(f"(() => {{ const b = {close}.getBoundingClientRect(), r = {box}.getBoundingClientRect(); "
                           f"return b.width >= 24 && b.height >= 24 && b.right <= r.right + 1 && b.left >= r.left; }})()")
            assert fits, "the × is 24 px and inside the notice"
            assert room.js(f"{close}.getAttribute('aria-label')") == "Close the notice of Codex"
            room.js(f"{close}.click(), true")
            got = tell(limited, other)
            assert got["shown"] and "Codex" not in got["text"] and "Claude stopped" in got["text"], got
            room.js(f"{close}.click(), true")
            assert not tell(limited, other)["shown"], "both closed: the box is gone"
            room.open_page()   # a reload keeps it closed
            room.js("window.pywebview = {api: {open_terminal: async name => {opened.push(name); return true}}}; window.opened = []; true")
            assert not tell(limited, other)["shown"], "closed over a reload"
            got = tell({**limited, "error": "You've hit your usage limit again."}, other)
            assert got["shown"] and "usage limit again" in got["text"] and "Claude" not in got["text"], got   # a new sentence shows again
            assert not tell({**limited, "state": "working", "error": None}, {**other, "state": "working", "error": None})["shown"]
            assert tell(limited, other)["shown"] and "Claude stopped" in tell(limited, other)["text"], "over, then back: shown again"
            room.js("localStorage.removeItem('wingsdesk-closed-notices'), true")
            room.open_page()
            room.js("window.opened = []; window.pywebview = {api: {open_terminal: name => { opened.push(name); return Promise.resolve(''); }}}, true")
        print("terminal_error: all passed")
