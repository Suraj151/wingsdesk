"""Full text, reading order and keyboard navigation across Rules grid widths."""
from live_harness import LiveRoom
from panel_tools import Desk, check


def main():
    with LiveRoom() as room:
        desk = Desk(room)
        desk.open()
        desk.go("general")
        desk.click("#rules-toggle")
        rules = ["Keep edits local", "Check " + "long-path-" * 35 + " END",
                 "Review all changes before delivery. " * 10 + "Done", "Ask before publishing"]
        for index, rule in enumerate(rules, 1):
            desk.click("#rules-panel .jobs-create-btn")
            desk.type(rule)
            desk.click((".create-btn", "Save draft"))
            desk.click((".rule-controls button", "Activate"))
            desk.wait(f"document.querySelector('#rules-counter').textContent === '{index} active'", "active")
        expected = desk.api("rules/active?channel=general")["rules"]
        check("all four rules saved", sorted(expected) == sorted(rules))
        for width in (1526, 375, 820, 1920):
            room.resize(width, 860)
            actual, fits, boxes = desk.js("""(() => {
                const texts = [...document.querySelectorAll('#rules-list .rule-text')];
                return [texts.map(t => t.innerText), texts.every(t =>
                    t.clientHeight > 0 && t.scrollHeight <= t.clientHeight + 1 &&
                    t.scrollWidth <= t.clientWidth + 1 && t.getBoundingClientRect().right <= innerWidth),
                    texts.map(t => {
                        const b = t.closest('.rule-card').getBoundingClientRect();
                        return [b.top, b.left];
                    })];
            })()""")
            check(f"complete text at {width}", actual == expected[::-1] and fits, actual)
            check(f"reading order at {width}", boxes == sorted(boxes), boxes)
            if width != 820:
                check(f"columns at {width}", (boxes[0][0] == boxes[1][0]) == (width > 375), boxes)
            desk.js("document.querySelector('.rule-controls button').focus()")
            desk.key("Tab")
            check(f"Tab reaches next action at {width}", desk.js(
                "document.activeElement === document.querySelector('.rule-controls button').nextElementSibling"))
        check("no page errors", not desk.js("__errors.length"))


if __name__ == "__main__":
    main()
