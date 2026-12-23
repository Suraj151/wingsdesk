"""Two installations. Changing the host folder must end access even if the guest is away.
Run workspace_moved.py [--shots DIR] with the desktop test interpreter.
"""
import json

from live_harness import WINDOW, LiveRoom, files_ready, open_file, wait_text
from panel_tools import Agent, Desk
from user_member import LONG, SHOTS, ask, invite, shot, workspaces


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
        new = host.tmp / "replacement"
        new.mkdir()
        (new / "README.md").write_text("Replacement only\n")
        (new / "new.txt").write_text("New\n")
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

        def move(path):
            got = workspaces.pick(data, path)
            maya.js("window.__pick = " + json.dumps(got) + "; Changes.toggle(true)")
            maya.wait("!!document.querySelector('#workspace-list details')", "folder settings")
            maya.js("document.querySelector('#workspace-list details').open = true")
            # The list may be drawn again (overview polling) while it opens: click only once the button is really shown.
            maya.wait("""[...document.querySelectorAll('#workspace-list button')].some(b => b.textContent === 'Change folder…'
                && b.offsetParent && !b.disabled && b.closest('details')?.open)""", "Change folder… shown")
            maya.click(("#workspace-list button", "Change folder…"))
            maya.wait(f"document.querySelector('.workspace-folder strong')?.textContent === {json.dumps(path.name)}", "host chose another folder", LONG)
            maya.js("Changes.toggle(false)")
            print("Changed folder to", path.name)

        def locked():
            # The notices must arrive without the guest having to provoke a denial.
            ben.wait("""document.querySelector('#workspace-list').innerText.includes('Ask for access')
                && /folder/i.test(document.querySelector('#side-workspace').innerText)
                && /folder/i.test(document.querySelector('#workspace-list').innerText)""",
                     "both views explain the folder change", LONG)
            status, body = ask(ben, "workspace-use/read", dict(base, path="README.md"))
            assert status in (403, 409) and "Replacement only" not in body and "Shop" not in body, (status, body)
            print("Read refused", status)
            status, body = ask(ben, "workspace-use/files", base)
            assert status in (403, 409) and "README.md" not in body, (status, body)
            ben.wait("""['#workspace-list','#side-workspace'].every(s => {
                const text = document.querySelector(s).innerText;
                return text.includes('maya/shop') && !/Full access|Suggest edits|Open files|Read only/.test(text);
            })""", "no stale permission or Open files on either surface", LONG)
            assert str(new) not in ben.text(card)
            print(ben.text(card), ben.text(side))

        approve("Full access")
        read("Shop\n")
        move(new)
        locked()
        for page in (maya, ben):
            page.wait("document.querySelector('#messages').textContent.includes('maya chose another folder for maya/shop. The access of ben has ended.')", "the line in the channel", LONG)
            assert not page.js("document.querySelector('#messages').textContent.includes('does not let')")
        if SHOTS:
            SHOTS.mkdir(exist_ok=True, parents=True)
            for page in (maya, ben):
                page.wait("!document.querySelector('.toast')", "earlier notices cleared")
        shot(ben, "moved")
        shot(maya, "moved-owner")
        approve("Suggest edits")
        read("Replacement only\n")
        version = ben.api("workspace-use/read", "POST", dict(base, path="README.md"))["version"]
        edit = dict(path="README.md", op="modify", version=version, text="pending suggestion\n")
        status, body = ask(ben, "workspace-use/change", dict(base, files=[edit], note="pending"))
        assert status == 200, body
        maya.wait("document.querySelector('#workspace-asks').innerText.includes('suggests a change')", "pending suggestion", LONG)
        pending = maya.api("workspace-use?channel=launch")["workspaces"][0]["requests"][0]["id"]
        guest.call("Page.navigate", url="about:blank")
        guest.server.terminate()
        guest.server.wait(timeout=10)
        move(old)
        stale = dict(channel="launch", workspace=wid, request=pending, paths=["README.md"])
        assert ask(maya, "workspace-use/decide", stale)[0] in (400, 403, 404, 409)
        guest.restart_server()
        ben.open()
        ben.wait(f"Shared.is({json.dumps(key)})", "shared channel restored", LONG)
        ben.go(key)
        ben.js("Changes.toggle(true)")
        ben.wait("document.querySelector('#workspace-list').innerText.includes('maya/shop')", "host back online", LONG)
        locked()
        approve("Read only")
        read("Shop\n")
        move(new)
        locked()
        assert ask(maya, "workspace-use/decide", stale)[0] in (400, 403, 404, 409)
        assert (old / "README.md").read_text() == "Shop\n"
        assert (new / "README.md").read_text() == "Replacement only\n"
        # Pre-upgrade state. The old trigger removed grants without keeping recipients.
        # Seed that state on the disposable owner only. Use the actual Open files path.
        approve("Full access")
        with workspaces.database(data) as db:
            db.execute("DELETE FROM gate_records WHERE link=?", (made["link_id"],))
        ben.click((card + " button", "Open files"))
        ben.wait("[...document.querySelectorAll('.toast')].some(t => t.innerText.includes('has to allow this workspace again'))", "the owner refused the stale grant")
        print("Old installation", ben.text(card), ben.text(".toast"))
        ben.wait("document.querySelector('#workspace-list').innerText.includes('Ask for access')", "offer a fresh request")
        shot(ben, "moved-upgrade")
        locked()
        ben.click((card + " button", "Ask for access"))
        approve("Read only")
        read("Replacement only\n")
        # Simulate the new removed state on the member's copy, with a real shared channel.
        ben.js("""(() => {
            const real = window.fetch;
            window.fetch = async (url, opts) => {
                if (String(url) === '/api/workspace-use/ask') {
                    window.askedAgain = JSON.parse(opts.body);
                    return Response.json({});
                }
                const response = await real(url, opts);
                if (!String(url).startsWith('/api/workspace-use?channel=')) return response;
                const data = await response.json();
                for (const w of data.workspaces) for (const c of w.copies) c.state = 'removed';
                return Response.json(data);
            };
            return WorkspaceUse.load().then(() => Workspaces.show());
        })()""")
        ben.wait("""['#workspace-list','#side-workspace'].every(s => {
            const text = document.querySelector(s).innerText;
            return text.includes('Access removed from #launch') && !/Folder changed|Open files|Read only/.test(text);
        })""", "removed status on card and sidebar")
        ben.click((card + " button", "Ask for access"))
        ben.wait("!!window.askedAgain", "new request")
        assert ben.js("askedAgain.channel") == key and ben.js("askedAgain.workspace") == wid
        print("workspace_moved passed")


if __name__ == "__main__":
    main()
