"""Three channels, 17 jobs, three skills and no sessions, as in a busy team."""
import base64
import sys
from pathlib import Path

from live_harness import LiveRoom
from panel_tools import Desk, check


def main():
    with LiveRoom(1280, 860) as room:
        d = Desk(room)
        d.open()
        d.go("general")
        d.js("for (const name of ['design','release']) ws.send(JSON.stringify({type:'channel_create', name}))")
        for name in ("review", "release-notes", "accessibility"):
            d.api("skills", "POST", dict(name=name, description=name, body=name, all=True))
        for i in range(17):
            d.api("jobs", "POST", dict(title=f"Review checkout flow {i + 1}", channel="general"))
        d.api("workspaces?channel=general", "POST", dict(name="storefront"))
        d.js("Tags.load('general')")
        d.wait("document.querySelectorAll('#side-skill .side-item').length === 3 && document.querySelector('#side-workspace .side-item') && document.querySelector('#side-job-count').textContent.trim() === '17'", "busy panel")
        settle = "new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(r))))"
        for height, size in [(1000, 14), (870, 14), (860, 14), (480, 18), (680, 16), (1000, 14)]:
            room.resize(1280, height)
            d.js(f"document.documentElement.style.setProperty('--app-font-size','{size}px')")
            d.js(settle)
            metrics = d.js("""(() => {
                const get = s => document.querySelector(s);
                const rect = s => get(s).getBoundingClientRect();
                const foot = rect('#side-foot'), space = rect('#side-workspace .side-name');
                const skills = get('#side-skill'), jobs = get('#side-job');
                return {skills: !skills.hidden, jobs: !jobs.hidden,
                    gap:rect('#side-skill').bottom - rect('#side-skill .side-more').bottom,
                    footer:foot.bottom <= innerHeight + 1 && rect('#side-scroll').bottom <= foot.top + 1,
                    space:space.bottom <= foot.top && space.top >= 0 &&
                        !!document.elementFromPoint(space.x + 8, space.y + space.height / 2)?.closest('#side-workspace'),
                    scroll:get('#side-job .side-rows').scrollHeight > get('#side-job .side-rows').clientHeight};
            })()""")
            print(height, size, metrics, flush=True)
            if height == 1000:
                check("lists return when space permits", metrics["skills"] and metrics["jobs"])
            if height == 480:
                check("low priority lists temporarily fold", not metrics["skills"] and not metrics["jobs"])
            if metrics["skills"]:
                check("no empty block below All skills", 0 <= metrics["gap"] <= 10, metrics)
            check("fixed tools outside the scrolling area", metrics["footer"], metrics)
            check("workspace visible and clickable", metrics["space"], metrics)
            if metrics["jobs"]:
                check("long jobs list scrolls", metrics["scroll"], metrics)
        if len(sys.argv) == 2:
            clip = d.js("document.querySelector('#channel-sidebar').getBoundingClientRect().toJSON()")
            clip = {key: clip[key] for key in ("x", "y", "width", "height")}
            shot = room.call("Page.captureScreenshot", format="png", clip=dict(clip, scale=1))
            Path(sys.argv[1]).write_bytes(base64.b64decode(shot["data"]))
        d.js("document.querySelector('#side-skill .side-more').focus()")
        room.resize(1280, 480)
        d.js(settle)
        check("a focused list stays open", d.js("document.activeElement.matches('#side-skill .side-more')"))
        room.resize(1280, 1000)
        d.js(settle)
        d.key("Tab")
        check("Tab reaches Sessions above the tools", d.js("""(() => {
            const a = document.activeElement, r = a.getBoundingClientRect();
            return a.getAttribute('aria-controls') === 'session-dock-list' &&
                r.bottom <= document.querySelector('#side-foot').getBoundingClientRect().top + 1;
        })()"""))
        room.resize(1280, 480)
        d.wait("document.querySelector('#side-skill').hidden", "Skills automatically collapsed")
        d.js("document.querySelector('[aria-controls=side-skill]').focus()")
        d.key("Enter")
        d.wait("document.querySelector('#side-skill .side-more').checkVisibility({visibilityProperty: true})", "Enter opens Skills")
        for height in (1000, 480):
            room.resize(1280, height)
            d.js(settle)
            check("explicitly reopened Skills stays open", d.js("!document.querySelector('#side-skill').hidden"))
        check("no browser errors", not d.js("__errors.length"))


if __name__ == "__main__":
    main()
