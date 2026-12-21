"""Check actual icon geometry including CSS pseudo-elements and hover targets."""
from live_harness import LiveRoom
from panel_tools import Desk

with LiveRoom(1280, 800) as room:
    d = Desk(room)
    d.open()
    d.click('#side-rail-toggle')
    d.wait("document.body.classList.contains('side-folded')", "folded")
    root = room.call("DOM.getDocument")["root"]["nodeId"]

    def center(selector, before=False):
        node = room.call("DOM.querySelector", nodeId=root, selector=selector)["nodeId"]
        if before:
            pseudos = room.call("DOM.describeNode", nodeId=node)["node"]["pseudoElements"]
            node = next(p["nodeId"] for p in pseudos if p["pseudoType"] == "before")
        rect = room.call("DOM.getBoxModel", nodeId=node)["model"]["border"]
        return (rect[0]+rect[2])/2

    for state in ("ov-unpaired", "ov-pending", ""):
        d.js(f"document.querySelector('#approvals-toggle').className='{state}'")
        for key in ('rules', 'approvals', 'overview', 'settings', 'side-rail'):
            selector = '#' + key + '-toggle'
            pseudo = key in ('approvals', 'overview')
            actual = center(selector if pseudo else selector + ' svg', pseudo)
            expected = center('#channel-sidebar')
            assert abs(actual - expected) <= 1, (key, state, actual, expected)
            x, y = d.spot(selector)
            room.call('Input.dispatchMouseEvent', type='mouseMoved', x=x, y=y)
            title = d.js(f"document.elementFromPoint({x},{y}).closest('button').title")
            assert title.strip(), (key, state)
            if key == 'overview':
                assert title == 'Agents', title
    print("PASS centered icons and hover titles for unpaired, pending and idle states")
