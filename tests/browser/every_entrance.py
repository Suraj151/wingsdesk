"""Every main button opens its first view, whatever was open before: any page, a window, a list, the other channel.

The buttons in the left panel, at the top and above the chat are pressed with the mouse from each place the house
knows. What opens must be the view the button names, with nothing of the place before left over it.
Run: ../../.tools/desktop-qt/bin/python every_entrance.py [from,from] [--narrow]
"""
import json
import sys
import time

from every_page import Faults, House

# button: the page it leads to (a name of House.pages), found as a person finds it
BUTTONS = {
    ("#rules-toggle", None): "rules",
    ("#approvals-toggle", None): "approvals",
    ("#overview-toggle", None): "agents",
    ("#settings-toggle", None): "settings",
    ("#side-job .side-more", None): "jobs",
    ("#side-workspace .side-more", None): "workspaces",
    ("#pins-toggle", None): "pins",
    ("#members-btn", None): "members",
    ("#local-search-toggle", None): "search",
    ("#session-new", None): "new session",
    ("#side-head-job .channel-sidebar-header-add", None): "new job",
    ("#side-head-workspace .channel-sidebar-header-add", None): "new workspace",
    ("#channel-sidebar-list .channel-sidebar-row", "#garden"): "garden",
}


def main():
    names = [a for a in sys.argv[1:] if not a.startswith("--")]
    faults = Faults("every entrance")
    with House(*((390, 800) if "--narrow" in sys.argv else (1280, 900))) as house:
        js = lambda text: house.desk.js(text)
        pages = dict(house.pages, garden=("switchChannel('garden')", "activeChannel === 'garden' && !historyLoading && !__open().pages && !__open().dialogs"))
        for before in names[0].split(",") if names else list(pages):
            start, tried = time.time(), faults.tried
            for (selector, words), goal in BUTTONS.items():
                if goal == before or (goal, before) == ("rules", "new rule"):
                    continue  # pressed on its own page it leads back to the chat (page_start.py)
                with faults.case(before):
                    house.go(before) if before != "garden" else (house.reset(), js(pages["garden"][0]), house.desk.wait(pages["garden"][1], "garden"))
                    house.calm()
                    at = js(f"""(() => {{ const e = [...document.querySelectorAll({json.dumps(selector)})].find(e => e.checkVisibility({{visibilityProperty: true}}) && ({json.dumps(words)} === null || e.textContent.trim() === {json.dumps(words)}));
                        return e && __point(e); }})()""")
                    if not at:
                        continue  # covered by a window: Escape or its own button first, which focus_kept and steady_under_mouse press
                    house.press(*at)
                    house.release(*at)
                    try:
                        house.desk.wait(pages[goal][1], goal, 80)
                    except AssertionError:
                        faults.add(before, f"{selector} {words or ''} does not open {goal}: " + str(js("JSON.stringify([__open(), __layers()])")))
                        continue
                    left = js("JSON.stringify([__open(), __layers()])")
                    want = {"search": "local-search", "new session": "session-launcher-modal"}.get(goal, "")
                    # A file can stay mounted under a tool page. Only search is a popup.
                    if goal in ("approvals", "agents", "settings", "members") and not js(
                        f"!!document.querySelector('#{goal}-page:not(.hidden):not([inert]) dialog[open]:not(:modal)')"
                    ):
                        faults.add(before, f"{selector} did not open a middle page")
                    rest = js("""[...document.querySelectorAll('dialog[open]')]
                        .filter(d => !d.closest('aside') && !d.matches('.center-reader[inert]'))
                        .map(d => d.id || d.className).join()""")
                    if rest not in ("", want) and goal != "search":
                        faults.add(before, f"{selector} opened {goal}, but {left} is still open")
            for error in house.errors():
                faults.add(before, "error in the page: " + error)
            print(f"from {before}: {faults.tried - tried} ({time.time() - start:.0f} s)", flush=True)
    faults.finish(0 if names else 200)


if __name__ == "__main__":
    main()
