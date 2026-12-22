// The empty channel is a guide. Agent launches belong to the desktop menu.
(function () {
    'use strict';
    const $ = id => document.getElementById(id);
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    };
    const name = n => window.agentConfig?.[n]?.label || n;
    const nameless = () => username.toLowerCase() === 'user';
    const guide = () => { const at = document.body.classList.contains('channels-in-sidebar') ? 'at the bottom left' : 'at the top right'; return [
        'Start an agent from the WingsDesk menu at the top.',
        'Type @ to mention an agent or a team member.',
        'Open Terminals in the WingsDesk menu to answer setup questions.',
        'Channels keep conversations separate. Jobs track tasks.',
        'Workspaces show your project folders and file changes.',
        'Rules tell your agents how to work. Open Rules ' + at + ' to add one.',
        'Check Approvals ' + at + ' for permission requests.',
        ...(nameless() ? ['Your messages go out as “user”. Open Settings ' + at + ' to enter your name.'] : []),
    ]; };

    function draw() {
        turn();
        const box = $('empty-chat');
        if (!box || box.hidden || window.Shared?.is(activeChannel)) return;
        const invite = !!window.Shared?.canInvite(), key = [activeChannel, invite, document.body.classList.contains('channels-in-sidebar'), nameless()].join(' ');
        if (box._key === key && box.querySelector('.first-steps')) return;
        box._key = key;
        const list = el('ul', 'first-steps');
        for (const sentence of [...(invite ? ['Click Invite at the top right to bring in your team.'] : []), ...guide()]) list.append(el('li', '', sentence));
        box.replaceChildren(el('h2', '', 'WingsDesk is a shared chat where you, your AI agents and your team work together.'), list);
    }

    function turn() {
        const box = $('who-answers');
        if (!box) return;
        const s = window.activeSessionNow?.();
        const text = s ? (s.state === 'review' ? 'Your words go back to the discussion.' : s.state === 'paused' ? 'The session is paused.'
            : s.current_agent === username ? 'It is your turn in the session.' : s.current_agent ? `${name(s.current_agent)} answers next in the session.` : '')
            : '';
        if (box._key === text) return;
        box._key = text;
        box.hidden = !text;
        box.textContent = text;
    }

    window.FirstSteps = { draw };
})();
