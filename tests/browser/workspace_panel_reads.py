"""Count reads when several workspace panel actions occur in one turn."""
from live_harness import LiveRoom
from panel_tools import Desk, check


def main():
    with LiveRoom() as room:
        d = Desk(room)
        d.open()
        d.js("""(() => {
            const real = window.fetch;
            window.counts = {access: 0, list: 0, elsewhere: 0};
            Shared.is = name => name === activeChannel;
            window.fetch = async (url, options) => {
                const u = new URL(url, location.href);
                if (u.pathname === '/api/workspace-use') {
                    counts.access++;
                    const answer = {workspaces: []};
                    if (u.searchParams.has('listing') && !window.legacy) answer.listing = [];
                    return Response.json(answer);
                }
                if (u.pathname === '/api/workspaces') {
                    counts.list++;
                    return Response.json({workspaces: []});
                }
                if (u.pathname === '/api/workspaces/elsewhere') {
                    counts.elsewhere++;
                    return Response.json({workspaces: []});
                }
                return real(url, options);
            };
        })()""")
        d.js("Changes.toggle(true); Workspaces.show(); Workspaces.refresh()")
        got = d.js("counts")
        check("one fresh shared listing for simultaneous draws", got == {"access": 1, "list": 0, "elsewhere": 1}, got)
        d.js("window.legacy = true; Workspaces.show()")
        check("old server uses list endpoint", d.js("counts.list === 1"))
        d.js("window.legacy = false; Workspaces.show()")
        check("later redraw fetches again", d.js("counts.access === 3 && counts.list === 1"))
        check("no browser errors", not d.js("__errors"), d.js("__errors"))


if __name__ == "__main__":
    main()
