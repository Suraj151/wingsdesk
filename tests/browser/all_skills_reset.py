"""Real workspace, channel and skill picker. No active agents required."""
import json
from live_harness import LiveRoom
from panel_tools import Desk
from live_harness import ROOT
import sys
sys.path.insert(0,str(ROOT))
from wingsdesk.server.skills import SkillStore
class SkillsRoom(LiveRoom):
    def _start_server(self):
        db=SkillStore(str(self.tmp/'data'/'skills.json'))
        for name in ('general','review-code'):
            db.create(name,'Example test','Check the file','maya')
        return super()._start_server()
with SkillsRoom() as room:
    d=Desk(room)
    d.open()
    js,wait=d.js,d.wait
    # Adjust selectors against final integrated UI.
    sidebar="#side-skill .side-name"
    all_link="#side-skill .side-more"
    cards="#skills-page .skill-card"
    details="#skills-page .skill-view"
    def visible(selector):
        return f"[...document.querySelectorAll({json.dumps(selector)})].filter(el=>el.checkVisibility({{visibilityProperty: true}}))"
    def reset():
        d.click(all_link)
        wait(visible(cards)+".length===2", "both skill cards visible")
        assert js(visible(details)+".length===0")
    wait(visible(sidebar)+".length===2", "both sidebar skills loaded")
    d.click(sidebar)
    wait(visible(details)+".length===1", "sidebar detail")
    reset()
    d.click(cards+" [data-action=view]")
    wait(visible(details)+".length===1", "card detail")
    reset()
    print("All Skills resets from both details")
