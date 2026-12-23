// The grey lines about workspaces in a team channel: what happened is read here, not on the workspace's card.
// Many lines of one kind in a row become one, and the owner goes from a line straight to what it tells about.
(function () {
    'use strict';
    const LINE = /^(.+?)(?:’s agent ([\w-]+))? (changed|suggested a change to) (\d+) files? in (.+?)\/(.+)\.$/;
    const open = new Set();  // groups shown in full, by the id of their first line
    let soon = 0;
    const later = new Set();  // file lines seen before their file could be looked up: asked again at the next refresh

    function line(row, msg) {
        if (msg.file) return file(row, msg);
        const m = LINE.exec(msg.text || '');
        if (!m) return;
        const [, who, agent = '', verb, count, owner, name] = m;
        Object.assign(row.dataset, { workspaceLine: JSON.stringify([who, agent, verb, owner, name]), files: count });
        row.dataset.lineChannel = row.dataset.channel || msg.channel || '';
        look(row);
        if (!soon) soon = requestAnimationFrame(fold);
    }
    /** The owner's button on a line. Lines drawn before the page knew who this person is in the channel (just after a
     *  reload) get it as soon as that is known. */
    function look(row) {
        if (row.querySelector(':scope > .team-look:not(.line-fold)')) return;
        const [who, , verb, owner, name] = JSON.parse(row.dataset.workspaceLine);
        if (owner !== window.Shared?.me(row.dataset.lineChannel)) return;
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'review-plain team-look';
        b.textContent = verb === 'changed' ? 'See what changed' : 'Look at it';
        b.onclick = () => window.WorkspaceUse.fromLine(name, who, verb === 'changed');
        const fold = row.querySelector(':scope > .line-fold');
        if (fold) fold.before(b, ' '); else row.append(' ', b);
    }
    /** Who is who in the channels changed (shared.js): the lines get the owner's buttons they lacked. */
    function refresh() {
        if (!soon) soon = requestAnimationFrame(fold);
        for (const ask of [...later]) ask();
    }

    /** One line for each file: the newest. Who may open the file reads its name, and sees who changed what and when. */
    function file(row, msg) {
        const m = /^(.+) (edited|discussed) a file in (.+?)\/([^:]+?)(: [^:]+)?\.$/.exec(msg.text || ''), where = row.dataset.channel || msg.channel;
        if (!m) return;
        row.dataset.workspaceFile = msg.file;
        if (!soon) soon = requestAnimationFrame(fold);
        // Only a line somebody sees asks for its name. Asked before the page knew the channel and its copies (just after a
        // reload), the answer may be "nothing": the line asks again when they are known (refresh), as the owner's buttons do.
        const ask = async () => {
            later.delete(ask);
            const got = await window.WorkspaceUse?.fileOf(m[3], m[4], msg.file, where, m[2] === 'edited' ? 'Versions' : 'Discussion').catch(() => null);
            if (!row.isConnected || row.querySelector(':scope > .team-look')) return;
            if (!got) { later.add(ask); return; }
            const look = document.createElement('button');
            look.type = 'button';
            look.className = 'review-plain team-look';
            look.textContent = m[2] === 'edited' ? 'Who changed what' : 'Open discussion';
            look.onclick = got.open;
            row.querySelector('.msg-text').textContent = `${m[1]} ${m[2]} ${got.path} in ${m[3]}/${m[4]}${m[5] || ''}.`;
            row.append(' ', look);
        };
        const seen = new IntersectionObserver(found => {
            if (!found.some(f => f.isIntersecting)) return;
            seen.disconnect();
            ask();
        });
        seen.observe(row);
    }
    function files() {
        const last = new Map();
        for (const row of window.messageRows()) {
            if (!row.dataset.workspaceFile) continue;
            const key = row.dataset.channel + row.dataset.workspaceFile, old = last.get(key);
            if (old) old.classList.add('file-folded');
            row.classList.remove('file-folded');
            last.set(key, row);
        }
    }

    /** Lines of the same person, kind and workspace that follow each other: the last one stands for all. */
    function fold() {
        soon = 0;
        files();
        const runs = new Map();  // channel -> the run that is still going on
        const done = run => {
            const last = run?.at(-1);
            run?.forEach(row => row.classList.remove('line-folded'));
            document.querySelectorAll('.line-fold').forEach(b => { if (run?.includes(b.parentElement)) b.remove(); });
            if (!run || run.length < 3) return;
            const id = run[0].dataset.id, all = open.has(id), files = run.reduce((n, row) => n + Number(row.dataset.files), 0), b = document.createElement('button');
            b.type = 'button';
            b.className = 'review-plain team-look line-fold';
            b.setAttribute('aria-expanded', String(all));
            b.textContent = all ? 'Show less' : `${run.length} times, ${files} files. Show all`;
            b.onclick = () => { open[all ? 'delete' : 'add'](id); fold(); };
            if (!all) run.slice(0, -1).forEach(row => row.classList.add('line-folded'));
            last.append(' ', b);
        };
        for (const row of window.messageRows()) {
            const channel = row.dataset.channel, run = runs.get(channel), key = row.dataset.workspaceLine;
            if (key) look(row);
            if (key && run?.[0].dataset.workspaceLine === key) { run.push(row); continue; }
            done(run);
            if (key) runs.set(channel, [row]); else runs.delete(channel);
        }
        runs.forEach(done);
    }

    window.WorkspaceLines = { line, refresh };
})();
