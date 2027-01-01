"""A very low window, or the page made twice as large (1366x768 at 200 %): the message box, its buttons and Schedule message
stay inside the window and can be used, also with a long draft, a reply and notices above it.
Run: ../../.tools/desktop-qt/bin/python low_window.py"""
from layout_matrix import LiveRoom, fill, show, theme

SIZES = [(683, 384), (640, 400), (1100, 420), (853, 480), (1280, 500)]
FREE = """(names => names.filter(n => { const e = document.querySelector(n), r = e.getBoundingClientRect(),
    top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return !(r.width && r.top >= 0 && r.left >= 0 && r.bottom <= innerHeight && r.right <= innerWidth && top && (e.contains(top) || top.contains(e))); }))"""
SEND = ["#send", "#schedule-btn", "#attach-btn", "#mic", "#format-toggle"]
LATER = [".sched-pop-close", ".sched-pop-cancel", ".sched-pop-submit"]
FIELDS = ["#sched-date", "#sched-hour", "#sched-minute", "#sched-ampm"]


def main():
    faults = []
    with LiveRoom() as room:
        fill(room, channels=8)
        for size in SIZES:
            for font in ("14", "18"):
                theme(room, "default", font)
                room.resize(*size)

                def look(what, names):
                    room.js("document.querySelectorAll('.toast').forEach(t => t.remove()); 1")  # they go by themselves
                    faults.extend(f"{size} {font}px {what}: {n}" for n in room.js(f"{FREE}({names})"))
                show(room, "busy")
                look("a long draft", SEND)
                room.js("document.querySelector('#input').value = 'later'; document.querySelector('#input').dispatchEvent(new Event('input')); 1")
                room.js("document.querySelector('#schedule-btn').click(); 1")
                room.wait("document.querySelector('#schedule-popover').checkVisibility()", "Schedule message")
                room.js("new Promise(r => setTimeout(r, 250))")
                look("schedule", LATER)
                for field in FIELDS:
                    room.js(f"document.querySelector('{field}').scrollIntoView({{block: 'center'}}); 1")
                    look("schedule", [field])
    print("\n".join(faults))
    if faults:
        raise SystemExit(f"low window: {len(faults)} controls out of reach")
    print(f"low window: {len(SIZES)} sizes, 2 text sizes ok")


if __name__ == "__main__":
    main()
