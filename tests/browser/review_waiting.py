"""After "show me the changes" or "explain the file", the review's card says who prepares it, until it is there or nobody works on it.

Run: ../../.tools/desktop-qt/bin/python review_waiting.py [--shots DIR]
"""
import base64
import json
import sys
import time
from pathlib import Path

from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
CARD = "#review-card"


def main():
    with LiveRoom(1280, 720) as room:
        desk = Desk(room)
        desk.open()
        claude, codex = Agent(room, "claude"), Agent(room, "codex")
        desk.wait("Object.keys(agentConfig).length >= 2", "two agents")
        works = lambda agent, on: room.post(f"/api/heartbeat/{agent.name}", {"active": on}, agent.token)
        ask = lambda text: desk.js(f"ws.send(JSON.stringify({{type: 'message', text: {json.dumps(text)}, sender: username, channel: activeChannel}}))")
        told = "I asked in the review window, went to the next change and came back. The show changes button is slow too."
        check("talking about a review asks for nothing", desk.js(f"Reviews.wanted({{text: {json.dumps(told)}}})") == "")
        check("a request is one", desk.js("[Reviews.wanted({text: '@claude can you show me the changes in #shop'}), Reviews.wanted({text: 'Looks good. Please explain the file cart.py'})]") == ["changes", "file"])
        says = lambda words, tries=200: desk.wait(f"!document.querySelector('{CARD}').hidden && document.querySelector('{CARD}').innerText.includes({json.dumps(words)})", words, tries)
        gone = lambda what, tries=200: desk.wait(f"document.querySelector('{CARD}').hidden", what, tries)

        ask("@claude how many changes did we make today?")
        time.sleep(.5)
        check("an ordinary question shows nothing", not desk.sees(CARD))

        ask("@claude show me the changes in online-shop and explain them")
        says("Claude is preparing the review…")
        check("only the agent that was asked", "Codex" not in desk.text(CARD), desk.text(CARD))
        check("the one button hides it", desk.js(f"[...document.querySelectorAll('{CARD} button')].map(b => b.title)") == ["Hide"])
        check("nothing sticks out", not desk.fits(CARD), desk.fits(CARD))
        if SHOTS:
            (SHOTS / "review-waiting.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))
        works(claude, True)
        claude.tool("chat_send", channel="general", message="I am looking at it.", choices=[])
        time.sleep(1)
        says("Claude is preparing the review…")
        desk.open()
        says("Claude is preparing the review…")
        print("ok: still there while the agent works, also after opening the page again")

        # The review arrives: the same card offers it.
        desk.js("""(() => { const real = window.fetch; window.__review = true;
            window.fetch = (url, ...more) => __review && String(url).startsWith('/api/reviews?') ? Promise.resolve(new Response(JSON.stringify({reviews:
                [{id: 'r1', title: 'Cart totals', agent: 'claude', kind: 'changes', created: Date.now() / 1000}]}))) : real(url, ...more); })()""")
        desk.js("handleServerEvent({type: 'reviews_changed'})")
        says("Cart totals")
        check("with its button", desk.js(f"document.querySelector('{CARD} .review-main').textContent") == "Open review")
        desk.js("__review = false; handleServerEvent({type: 'reviews_changed'})")
        gone("no review left")

        # An answer without a review, then no more work.
        ask("@claude explain the file cart.py in online-shop")
        says("Claude is preparing the explanation…")
        claude.tool("chat_send", channel="general", message="There is no file with this name.", choices=[])
        works(claude, False)
        gone("the answer ends it", 400)

        # It stops without a word.
        ask("@codex review the changes in online-shop")
        says("Codex is preparing the review…")
        works(codex, True)
        time.sleep(1)
        works(codex, False)
        says("Codex stopped without a review. Please ask again.", 600)
        desk.click((CARD + " button", "×"))
        gone("hidden")

        # It goes offline.
        ask("@codex review the changes in online-shop")
        says("Codex is preparing the review…")
        desk.js("handleServerEvent({type: 'status', data: {claude: {available: true, busy: false}}})")
        says("Codex is offline. Start the agent and ask again.")
        desk.click((CARD + " button", "×"))
        check("no error in the page", not desk.js("__errors.length"), desk.js("__errors"))
        claude.on = codex.on = False
    print("review_waiting: all passed")


if __name__ == "__main__":
    main()
