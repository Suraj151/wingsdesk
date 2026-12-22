"""The jump button belongs to visible chat, even when a reader opens beside it."""
from live_harness import LiveRoom
from panel_tools import Desk, check


def main():
    with LiveRoom() as room:
        d = Desk(room)
        d.open()
        d.go("general")
        room.resize(1450, 840)
        visible = "document.querySelector('#scroll-anchor').checkVisibility({visibilityProperty:true})"
        for button, page in [("#side-skill .side-more", "#skills-page"),
                             ("#side-job .side-more", "#jobs-panel"),
                             ("#side-workspace .side-more", "#changes-panel"),
                             ("#rules-toggle", "#rules-panel"),
                             ("#overview-toggle", "#agents-page"),
                             ("#settings-toggle", "#settings-page")]:
            d.js("autoScroll = false; unreadCount = 11; updateScrollAnchor(); true")
            check("chat shows 11", d.js(visible) and d.text("#scroll-anchor .unread-badge") == "11")
            d.click(button)
            d.wait(f"document.querySelector('{page}')?.checkVisibility({{visibilityProperty:true}})", page)
            check(f"no chat button over {page}", not d.js(visible))
            if page == "#skills-page":
                d.js("document.querySelector('#skills-page').beside(true)")
                check("visible in split chat", d.js(visible))
                d.js("document.querySelector('#skills-page').beside(false)")
                check("hidden again", not d.js(visible))
            d.key("Escape")
            d.wait(visible, "chat button returns")
            check("count preserved", d.text("#scroll-anchor .unread-badge") == "11")
        check("no errors", not d.js("__errors.length"))


if __name__ == "__main__":
    main()
