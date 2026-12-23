"""Two real CodeMirror editors typing at the same place on a slow owner that loses some answers (MC25).

The owner here acts as live_text.LiveText.push does for a push at the same place: stale when made on an older version, a
repeated update id counts once (stale), and some answers are lost after the change was applied (lost echo). The editors
must keep every edit until the owner has it, rebase it on what came meanwhile and send it again with the same id: in the
end every typed marker is in the text exactly once, both editors show that text, and nothing is left unsent.
"""
import time
from live_harness import LiveRoom
from panel_tools import Desk

with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    js(r"""(async () => {
        await import('/static/live-people.js?v=3');
        await import('/static/file-feedback.js');
        window.mod = await import('/static/code-editor.js?v=10');
        window.cm = await import('/static/vendor/codemirror.js?v=3');
        const surface = document.createElement('div');
        surface.style.cssText = 'position:fixed;inset:0;z-index:99999;background:var(--bg);padding:10px;overflow:auto';
        document.body.append(surface);
        window.initial = 'start\n';
        window.log = []; window.known = new Set(); window.stats = {ok: 0, stale: 0, repeat: 0, lost: 0, errors: 0};
        window.doc = cm.EditorState.create({doc: initial}).doc;
        let seed = 7;
        const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
        const slow = () => new Promise(r => setTimeout(r, 60 + rnd() * 240));
        window.client = id => {
            const b = document.createElement('div');
            b.className = 'workspace-text code'; b.style.height = '120px';
            surface.append(b);
            return mod.mount(b, {path: 'same.txt', text: initial, readOnly: false, live: {
                client: id, version: 0,
                pull: async since => { await slow(); return {updates: log.slice(since), version: log.length}; },
                push: async (updates, version) => {
                    await slow();
                    if (rnd() < .1) { stats.errors++; throw Object.assign(Error('timeout'), {status: 504}); }  // not applied
                    if (updates.some(u => known.has(id + '/' + u.id))) { stats.repeat++; return {stale: true}; }
                    if (version !== log.length) { stats.stale++; return {stale: true}; }
                    for (const u of updates) {
                        doc = cm.ChangeSet.fromJSON(u.changes).apply(doc);
                        log.push({...u, version: log.length + 1, client: id});
                        known.add(id + '/' + u.id);
                    }
                    stats.ok++;  // the first answer is always lost: a slow computer batches more and pushes less
                    if (rnd() < .25 || !stats.lost) { stats.lost++; await slow(); throw Object.assign(Error('answer lost'), {status: 502}); }
                    return {ok: true};
                }}});
        };
        window.a = client('a'); window.b = client('b');
        window.typed = [];
        window.typing = (e, name, n) => (async () => {
            for (let k = 1; k <= n; k++) {
                const marker = String.fromCharCode(0x4E00 + typed.length) + `<${name}-${k}>`;  // a new first letter: the change is exactly this insert at 0
                typed.push(marker);
                e.goTo(0);  // both at the same place, every time
                e.setText(marker + e.getText());
                await new Promise(r => setTimeout(r, 150 + rnd() * 250));
            }
        })();
        window.done = Promise.all([typing(a, 'a', 25), typing(b, 'b', 25)]);
    })()""")
    wait("typed.length === 50", "all typed", 200)
    # Both editors have nothing left to send and the owner has every edit. An editor learns about the other's last
    # edits only from the owner's broadcast (live_text sends every update to every window); this owner has none, so
    # that broadcast is given here. Before, the wait also asked for both versions at the end of the log, which only
    # held when an editor happened to pull after the other's last push (lost on a slow computer).
    wait("!a.unsent() && !b.unsent() && typed.every(m => doc.toString().includes(m))", "both acknowledged", 900)
    js("a.receive(log); b.receive(log)")
    assert js("a.version() === log.length && b.version() === log.length"), js("[a.version(), b.version(), log.length]")
    result = js("""(() => {
        const text = doc.toString(), count = m => text.split(m).length - 1;
        return {missing: typed.filter(m => count(m) === 0), doubled: typed.filter(m => count(m) > 1),
                same: a.getText() === text && b.getText() === text, stats};
    })()""")
    print("conflicts on a slow owner:", result)
    assert result["missing"] == [] and result["doubled"] == [] and result["same"], result
    assert result["stats"]["stale"] + result["stats"]["repeat"] > 0 and result["stats"]["lost"] > 0, result
    js("a.destroy(); b.destroy()")
    assert not js("__errors.length"), js("__errors")
    print("PASS two editors at the same place on a slow owner: every edit once, lost answers and stale pushes rebased")
