"""Owner and read-only guest expand a Git repository inside a plain workspace."""
import subprocess

from live_harness import LiveRoom, wait_text, file_locked
from panel_tools import Agent, Desk
from user_member import LONG, invite, workspaces, shot, SHOTS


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
        folder = host.tmp / "shop"
        folder.mkdir()
        ben.wait("Shared.canJoin()", "ready to join")
        invite(maya, ben)
        repo=folder/'electronicwings-workspace'
        (repo/'apps').mkdir(parents=True)
        subprocess.run(['git','init','-q',str(repo)],check=True)
        (repo/'.gitignore').write_text('build/\n')
        (repo/'build').mkdir()
        (repo/'apps'/'sample.txt').write_text('opened correctly')
        maya.api("workspaces?channel=launch", "POST", dict(name="shop", folder=workspaces.pick(host.tmp / "data", folder)["pick"]))
        ben.js("Changes.toggle(true)")
        maya.js("WorkspaceUse.load().then(() => 1)")
        ben.wait("document.querySelector('#workspace-list').innerText.includes('Ask for access')", "can ask", LONG)
        ben.click(("#workspace-list button", "Ask for access"))
        maya.wait("!!document.querySelector('#workspace-asks button.review-main')", "request", LONG)
        maya.click(("#workspace-asks button", "Choose access…"))
        maya.js("[...document.querySelectorAll('.review-share input[type=radio]')].find(r=>r.closest('label').innerText.startsWith('Read only')).click()")
        maya.click((".review-share button", "Allow"))
        ben.wait("document.querySelector('#workspace-list').innerText.includes('Read only')", "guest access", LONG)
        maya.js("Changes.toggle(true)")
        for desk, room, role in [(maya, host, "owner"), (ben, guest, "guest")]:
            desk.click(("#workspace-list button", "Open files"))
            for label in ("electronicwings-workspace", "apps", "sample.txt"):
                selector = f'.wt-row[data-path$="{label}"]'
                desk.wait(f"!!document.querySelector('{selector}')", label, LONG)
                desk.click(selector)
            wait_text(room, "opened correctly", role, LONG)
            # Git ignores build: dimmed for the owner, never shown to a teammate (docs/features/workspaces.md)
            build = "document.querySelector('.wt-row[data-path$=\"/build\"]')"
            if role == "owner":
                desk.wait(f"{build}?.dataset.ignored === 'true'", "the ignored folder is dimmed", LONG)
            else:
                assert not desk.js(f"!!{build} || document.querySelector('.wt-pane').innerText.includes('build')")
            if role == "guest":
                assert file_locked(room)
            if SHOTS:
                SHOTS.mkdir(exist_ok=True, parents=True)
                import time
                time.sleep(0.6)
                desk.js("document.body.offsetWidth")
                shot(desk, "nested-" + role)
            print(role, "passed")

if __name__ == "__main__":
    main()
