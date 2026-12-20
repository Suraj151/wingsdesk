// An empty channel shows what to do next: at most three steps, only those that fit now. And one line above the message
// box says who can answer, or whose turn it is. Nothing here starts an agent: the app's own menu and dialog do that.
(function () {
    'use strict';
    const $ = id => document.getElementById(id);
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    };
    const button = (text, act, cls = 'review-plain') => { const b = el('button', cls, text); b.type = 'button'; b.onclick = act; return b; };
    const agents = () => window.Recipients?.running() || [];
    const name = n => window.agentConfig?.[n]?.label || n;
    const joined = () => !!window.Shared?.is(activeChannel);

    /** The button that opens the app's own "Start agent" menu. In a browser there is none, so the words say where it is. */
    function start(cls) {
        const native = window.pywebview?.api?.start_agent_menu;
        return native ? button('Start an agent…', () => native(), cls) : el('span', 'first-where', 'In WingsDesk’s own window: WingsDesk → Start agent.');
    }

    function steps() {
        const live = agents(), list = [];
        if (!live.length) list.push(['Start an agent', 'It answers you here and works on your project.', start('review-main')]);
        if (live.length) {
            const project = window.tagWorkspaces?.()[0]?.name, words = project ? `@${live[0]} how do I run #${project}? Show me the file that says so. If there is none, suggest one safe first check. Don’t run anything yet.`
                : `@${live[0]} why does this list skip the last item?\n\`\`\`python\nnames = ["Asha", "Ben", "Maya"]\nfor i in range(len(names) - 1):\n    print(names[i])\n\`\`\``;
            const access = `${name(live[0])} can read the folder you started it in, and answers may count toward your plan.`;
            list.push([`Ask ${name(live[0])} something`, project ? `A first question about ${project} is ready. You read it before it is sent. ${access}` : `No project needed: a small example is ready. You read it before it is sent. ${access}`, button('Try an example', () => {
                const input = $('input');
                if (!input.value.trim()) { input.value = words; input.dispatchEvent(new Event('input', { bubbles: true })); }
                input.focus();
            }, list.length ? 'review-plain' : 'review-main')]);
        }
        if (!window.tagWorkspaces?.().length) list.push(['Add your project', 'Give it a name and a folder. Agents can then show you what changes in it.',
            button('Add a project…', () => { if ($('changes-panel').classList.contains('hidden')) Changes.toggle(true); setTimeout(() => $('workspace-name')?.focus(), 300); }, list.length ? 'review-plain' : 'review-main')]);
        return list.slice(0, 3);
    }

    /** Called when messages, agents or workspaces change. Writes only when something is different. */
    function draw() {
        turn();
        const box = $('empty-chat');
        if (!box || joined()) { if (box) box._key = ''; return; }
        if (box.hidden) return;
        const list = steps(), key = activeChannel + JSON.stringify(list.map(([a, b, c]) => [a, b, c.className, c.textContent]));
        if (box._key === key && box.querySelector('.first-steps')) return;
        box._key = key;
        const all = el('ol', 'first-steps');
        all.append(...list.map(([title, why, act]) => { const row = el('li'), words = el('div'); words.append(el('strong', '', title), el('span', '', why)); row.append(words, act); return row; }));
        box.replaceChildren(el('h2', '', `Nothing in #${activeChannel} yet`), all);
    }

    function turn() {
        const box = $('who-answers');
        if (!box) return;
        const s = window.activeSessionNow?.(), none = !window.Shared?.is(activeChannel) && !agents().length;  // in a channel hosted elsewhere, others may answer
        const text = s ? (s.state === 'review' ? 'Your words go back to the discussion.' : s.state === 'paused' ? 'The session is paused.'
            : s.current_agent === username ? 'It is your turn in the session.' : s.current_agent ? `${name(s.current_agent)} answers next in the session.` : '')
            : none ? 'No agent is running, so nobody answers yet.' : '';
        const key = text + !!window.pywebview?.api?.start_agent_menu;
        if (box._key === key) return;
        box._key = key;
        box.hidden = !text;
        box.replaceChildren(...(text ? [el('span', '', text)] : []), ...(text && none && !s ? [start('review-plain')] : []));
    }

    window.addEventListener('pywebviewready', draw);  // the app's own menu can be opened from now on
    window.FirstSteps = { draw, start };
})();
