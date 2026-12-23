"""One rule in two channels. Check scope, filtering, failed saves and reopening the page."""
import base64
import sys
from pathlib import Path

from live_harness import LiveRoom
from panel_tools import Desk, check

shots = Path(sys.argv[2]) if sys.argv[1:2] == ['--shots'] else None


def main():
    with LiveRoom() as room:
        desk = Desk(room)
        desk.open()
        desk.js("ws.send(JSON.stringify({type:'channel_create', name:'design'}))")
        desk.wait("channelList.includes('design')", "second channel")
        desk.go("general")
        check("one Rules button just above Approvals", desk.js(
            "!!document.querySelector('#side-foot #rules-toggle + #approvals-toggle') && !document.getElementById('side-rule')"))
        desk.click("#rules-toggle")
        desk.click("#rules-panel .jobs-create-btn")
        desk.type("Test first #design")
        desk.click("#rules-list .channel-picker-chosen [aria-label='Remove from #general']")
        desk.click((".create-btn", "Save draft"))
        desk.told("Select at least one channel.")
        check("typing a channel name cannot set scope", desk.api("rules") == [])
        lookup = "#rules-list .channel-picker-lookup input"
        desk.click(lookup)
        desk.type("#GEN")
        desk.key("Enter")
        desk.type("des")
        desk.click(("#rules-list .channel-picker-options button", "#design"))
        desk.key("Backspace")
        check("empty backspace removes the last tag", desk.js("[...document.querySelectorAll('#rules-list .channel-picker-chosen .channel-tag')].map(e => e.textContent)") == ["#general×"])
        desk.type("design")
        desk.key("Enter")
        desk.click("#rules-list .channel-picker input[type=checkbox]")
        check("all hides private tags and search", not desk.sees(lookup) and not desk.sees("#rules-list .channel-picker-chosen button"))
        desk.click("#rules-list .channel-picker input[type=checkbox]")
        desk.key("Escape")
        check("switching back keeps the tags", len(desk.texts("#rules-list .channel-picker-chosen button")) == 2)
        desk.click((".create-btn", "Save draft"))
        desk.click((".rule-controls button", "Activate"))
        desk.wait("document.querySelector('#rules-counter').textContent === '1 active'", "activated")
        active = lambda c: desk.api('rules/active?channel=' + c)['rules']
        check("the same rule in both places", active("general") == active("design") == ["Test first #design"])
        desk.click(".rule-tags [aria-label='Remove from #general']")
        desk.until(lambda: not active('general') and active('design'), "removed in one place")
        desk.js("document.querySelector('#rule-filter').value='general'; document.querySelector('#rule-filter').dispatchEvent(new Event('change'))")
        desk.wait("!document.querySelector('.rule-card')", "channel filter")
        desk.js("document.querySelector('#rule-filter').value='design'; document.querySelector('#rule-filter').dispatchEvent(new Event('change'))")
        desk.click((".rule-controls button", "Edit"))
        desk.fill(".rule-edit-field", "Revised")
        # The shared search bar (find-lists.js) takes the place of the old box when the room has the search engine.
        search = "#rule-find .fb-text" if desk.sees("#rule-find") else "#rule-search"
        desk.fill(search, "no match")
        desk.fill(search, "TEST")
        check("a search cannot discard an edit", desk.js("document.querySelector('.rule-edit-field')?.value") == "Revised")
        if search != "#rule-search":
            desk.wait("document.querySelector('#rule-find .fb-count')?.textContent === '1 rule'", "the bar finds the rule of #design")
        desk.click(".rule-edit-area .save-btn")
        desk.until(lambda: active('design') == ['Revised'], 'edited')
        desk.fill(search, "")
        desk.click(".rule-tags [aria-label='Edit channels']")
        desk.type("gen")
        desk.net("(m,p) => m==='POST' && p.endsWith('/channels') ? [500,{error:'Retry later'}] : null")
        desk.key("Enter")
        desk.told("Retry later")
        check("failed change keeps the selection", desk.js("document.querySelector('#rules-list .channel-picker-lookup input').value === 'gen'") and not active('general'))
        desk.net(None)
        desk.key("Enter")
        desk.until(lambda: active('general') == active('design') == ['Revised'], 'retried')
        desk.click(("#rules-list .channel-picker button", "Done"))
        desk.click(".rule-tags [aria-label='Remove from #general']")
        desk.wait("!document.querySelector('.rule-tags [aria-label=\"Remove from #general\"]')", "first tag gone")
        desk.click(".rule-tags [aria-label='Remove from #design']")
        desk.until(lambda: not active('design') and not active('general'), 'last tag does not mean everywhere')
        # The first click returns from the Design filter to all rules.
        # Where a rule applies and its text are two things. A click beside a button opens neither.
        desk.js("document.querySelector('#rule-filter').value = ''; document.querySelector('#rule-filter').dispatchEvent(new Event('change'))")
        tags = lambda: desk.js("document.querySelector('.rule-tags').textContent")
        box, tick = ".rule-card .channel-picker", ".rule-card .channel-picker input[type=checkbox]"
        editing = lambda: desk.js("!!document.querySelector('.rule-edit-field')")
        desk.wait("document.querySelector('.rule-tags')?.textContent.includes('No channels')", "the rule without a filter")
        desk.click(".rule-tags [aria-label='Edit channels']")
        desk.wait("document.querySelector('#rules-list .channel-picker-options').checkVisibility({visibilityProperty: true})", "the list of channels is open")
        spots = lambda: desk.js("[...document.querySelectorAll('.rule-card button:not(#rules-list .channel-picker-options button), .rule-card input')].map(b => b.getBoundingClientRect().y).join()")
        before = spots()
        desk.js("document.activeElement.blur()")
        check("closing the list moves nothing", spots() == before, (before, spots()))
        desk.click(lookup)
        for on in (True, False, True):
            desk.click(tick)
            if on:
                desk.wait("document.querySelector('.rule-tags').textContent.includes('All my channels') && document.querySelector('.rule-card .channel-picker input').checked", "applies everywhere")
                check("the box stays open with the keyboard on the tick", desk.js("document.activeElement.matches('.rule-card .channel-picker input[type=checkbox]')"))
            else:
                check("without the tick it asks for a channel", "Pick a channel" in desk.text(box), desk.text(box))
            check("the text is not opened", not editing())
        x, y = desk.js("(r => [r.x + r.width / 2, r.y + r.height / 2])(document.querySelector('.rule-card .channel-picker input').getBoundingClientRect())")
        desk.click((box + " button", "Done"))
        desk.wait(f"!document.querySelector('{box}')", "closed")
        for kind in ("mousePressed", "mouseReleased"):  # one click more at the same place, as by hand
            room.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
        for place in (".rule-card", ".rule-text", ".rule-tags", ".rule-card-header"):
            desk.js(f"document.querySelector('{place}').click()")
        check("only Edit opens the text", not editing())
        desk.click(".rule-tags [aria-label='Edit channels']")
        desk.click(tick)
        for name in ("gen", "des"):  # several channels one after the other, with the keyboard only
            desk.type(name)
            desk.key("Enter")
            desk.wait(f"document.querySelector('.rule-tags').textContent.includes('#{name}')", name)
            desk.wait("document.activeElement.matches('#rules-list .channel-picker-lookup input') && !document.activeElement.value", "ready for the next one")
        check("both are there, not everywhere", "All my channels" not in tags(), tags())
        desk.key("Backspace")
        check("Backspace in the empty field takes no saved channel away", "#general" in tags() and "#design" in tags(), tags())
        desk.click(tick)
        desk.wait("document.querySelector('.rule-tags').textContent.includes('All my channels')", "everywhere")
        desk.click(tick)
        desk.wait("document.querySelector('.rule-tags').textContent.includes('#design')", "back to the channels from before")
        check("both of them", "#general" in tags() and "All my channels" not in tags(), tags())
        desk.js("document.querySelector('.rule-tags .channel-tag').click()")
        check("a click on the name removes nothing", "#general" in tags() and "#design" in tags(), tags())
        desk.js("document.querySelector('.rule-card .channel-picker input[type=checkbox]').focus()")
        desk.key("Escape")
        desk.wait(f"!document.querySelector('{box}')", "Escape closes it, also from the tick")
        check("and the keyboard is back on the button", desk.js("document.activeElement.textContent") == "Edit channels")
        for name in ("general", "design"):
            desk.click(f".rule-tags [aria-label='Remove from #{name}']")
            desk.wait(f"!document.querySelector('.rule-tags [aria-label=\"Remove from #{name}\"]')", "removed")
        desk.click(".rule-tags [aria-label='Edit channels']")
        desk.click(lookup)
        check("the whole list can be seen, also under the last rule", desk.js("""[...document.querySelectorAll('#rules-list .channel-picker-options button')].every(b => { const r = b.getBoundingClientRect();
            return document.elementFromPoint(r.x + 5, r.y + r.height / 2) === b; })"""))
        if shots: (shots / "rules-channels.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))
        desk.js("document.querySelector('#rule-filter').value='design'; document.querySelector('#rule-filter').dispatchEvent(new Event('change'))")
        desk.click("#rules-toggle")
        desk.wait("!document.querySelector('#rule-filter').value && !document.querySelector('#rules-panel').classList.contains('hidden')", "filter reset")
        desk.click("#rules-toggle")
        desk.wait("document.querySelector('#rules-panel').classList.contains('hidden')", "Rules closed")
        desk.click("#rules-toggle")
        desk.wait("!document.querySelector('#rules-panel').classList.contains('hidden')", "Rules reopened")
        desk.wait("document.querySelector('.rule-tags')?.textContent.includes('No channels')", "unassigned rule after reopening")
        # Synthetic channel names only in this browser. Nothing is saved to the server.
        desk.js("window.channelList = ['general', ...Array.from({length:300}, (_, i) => 'studio-' + i)]")
        desk.click("#rules-panel .jobs-create-btn")
        desk.click(lookup)
        desk.type("studio")
        check("many channels can be scrolled, up to 200 at once", desk.js("document.querySelectorAll('#rules-list .channel-picker-options button').length") == 200)
        desk.key("ArrowDown")
        desk.key("Enter")
        check("keyboard selects the second match", "#studio-1×" in desk.js("[...document.querySelectorAll('#rules-list .channel-picker-chosen .channel-tag')].map(e => e.textContent)"))
        desk.type("studio-299")
        desk.key("Enter")
        check("search reaches the last channel", "#studio-299×" in desk.js("[...document.querySelectorAll('#rules-list .channel-picker-chosen .channel-tag')].map(e => e.textContent)"))
        desk.type("studio-299")
        check("selected tags cannot be duplicated", not desk.sees("#rules-list .channel-picker-options button"))
        desk.key("Escape")
        check("Escape hides suggestions without losing tags", not desk.sees("#rules-list .channel-picker-options") and len(desk.texts("#rules-list .channel-picker-chosen button")) == 3)
        check("one rule, no errors", len(desk.api('rules')) == 1 and not desk.js('__errors.length'), desk.js('__errors'))
    print('rule_book: all passed')


if __name__ == '__main__':
    main()
