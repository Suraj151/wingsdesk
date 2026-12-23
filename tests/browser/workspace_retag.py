"""Two apps. Removing then restoring a channel must leave its former grant revoked."""
import json

from live_harness import WINDOW, LiveRoom, files_ready, open_file, wait_text
from panel_tools import Agent, Desk
from user_member import LONG, ask, invite, workspaces


def main():
    with LiveRoom(1280, 900) as host, LiveRoom(1280, 900) as guest:
        (guest.home / ".local").chmod(0o700)  # sharing credentials require a private home
        maya, ben = Desk(host), Desk(guest)
        maya.open()
        ben.open()
        Agent(host, "claude")
        maya.wait("!!agentConfig.claude && Shared.canHost()", "ready to share")
        maya.js("ws.send(JSON.stringify({type:'channel_create', name:'launch'}))")
        maya.wait("channelList.includes('launch')", "host channel")
        old = host.tmp / "shop"
        old.mkdir()
        (old / "README.md").write_text("Shop\n")
        (old / "old.txt").write_text("Old\n")
        ben.wait("Shared.canJoin()", "ready to join")
        key = invite(maya, ben)
        data = host.tmp / "data"
        made = maya.api("workspaces?channel=launch", "POST", dict(name="shop", folder=workspaces.pick(data, old)["pick"]))
        wid = made["id"]
        base = dict(channel=key, workspace=wid, owner="owner")
        card = "#workspace-list"
        side = "#side-workspace"
        maya.js("window.pywebview = {api: {choose_workspace_folder: async () => window.__pick}}")
        ben.js("Changes.toggle(true)")
        maya.js("WorkspaceUse.load().then(() => 1)")
        ben.wait("document.querySelector('#workspace-list').innerText.includes('Ask for access')", "can ask", LONG)
        ben.click((card + " button", "Ask for access"))

        def approve(choice):
            maya.wait("!!document.querySelector('#workspace-asks button.review-main')", "new permission question", LONG)
            maya.click(("#workspace-asks button", "Choose access…"))
            maya.js(f"[...document.querySelectorAll('.review-share input[type=radio]')].find(r => r.closest('label').innerText.startsWith({json.dumps(choice)})).click()")
            if choice == "Full access":
                maya.click(".workspace-danger input")
            maya.click((".review-share button", "Allow"))
            ben.wait(f"['#workspace-list','#side-workspace'].every(s => document.querySelector(s).innerText.includes({json.dumps(choice)}))", choice, LONG)

        def read(text):
            ben.click((card + " button", "Open files"))
            files_ready(guest, 2)
            open_file(guest, "README.md")
            wait_text(guest, text, "current folder contents")
            ben.js(f"{WINDOW}.querySelector('.workspace-corner .review-x').click()")
            ben.wait(f"!{WINDOW}", "file window closed")

        approve("Full access")
        read("Shop\n")
        own = maya.api('workspaces?channel=launch')['workspaces'][0]['own_id']
        def update(prev, new):
            got = maya.api('workspaces/own/'+own+'/channels', 'PUT', dict(previous=prev, channels=new))
            print('links', new, got.get('problems'))
            assert got['problems'] == []
        both = ['general','launch']
        update(['launch'], both)
        update(both,['general'])
        ben.wait("!document.querySelector('#workspace-list').innerText.includes('Open files')", 'closed access', LONG)
        update(['general'],both)
        ben.wait("""['#workspace-list','#side-workspace'].every(s => {
            const t=document.querySelector(s).innerText;
            return t.includes('Access removed from #launch') && !/Folder changed|Open files|Full access/.test(t);
        })""", 'correct reason both surfaces', LONG)
        assert ask(ben, "workspace-use/read", dict(base, path="README.md"))[0] >= 400
        ben.click((card + " button", "Ask for access"))
        approve("Read only")
        read("Shop\n")
        print("retag real: PASS")

if __name__ == "__main__":
    main()
