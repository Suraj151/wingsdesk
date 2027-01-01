const form = document.querySelector('form');
const statusLine = document.querySelector('#result');
const cards = document.querySelector('main');
let key = sessionStorage.getItem('owner') || '';
let desktop = false;
let pairing = false;
window.addEventListener('pagehide', () => {
    if (!desktop || !key) return;
    fetch('/depart', {method:'POST', keepalive:true, cache:'no-store',
        headers:{'Content-Type':'application/json', 'X-Owner':key}, body:'{}'}).catch(() => {});
});
const received = new Set();
let previous = '';
async function request(path, body) {
    const r = await fetch(path, {
        method: body ? 'POST' : 'GET',
        headers: {'Content-Type':'application/json', 'X-Owner':key},
        body: body && JSON.stringify(body), cache: 'no-store', signal: AbortSignal.timeout(path === '/pair-desktop' ? 65000 : 6000)
    });
    if (!r.ok) {
        if (r.status === 403) {
            received.clear();
            document.querySelector('#private-handoff')?.remove();
            sessionStorage.removeItem('owner');
            key = '';
            form.hidden = false;
        }
        if (r.status === 429 && desktop) {
            const block = await r.json().catch(() => ({}));
            throw Object.assign(Error('Check the previous window and Ubuntu prompt before retrying.'), {block});
        }
        if (path === '/pair-desktop' && r.status === 403) {
            const info = await fetch('/pair-mode', {cache:'no-store', signal:AbortSignal.timeout(5000)});
            const block = info.ok ? await info.json() : {};
            throw Object.assign(Error('Pairing canceled or unavailable. Retry after 10 seconds.'), {block});
        }
        throw Object.assign(Error(r.status === 409 ? 'This request has expired.' : 'Pair again in the private panel.'), {over: r.status === 409, status: r.status});
    }
    return r.json();
}
function item(tag, text) {
    const el = document.createElement(tag);
    el.textContent = text;
    return el;
}
function privateHandoff(who) {
    // The hook owns the original command. Only show routing information here.
    const notice = item('section', '');
    notice.setAttribute('role', 'status');
    notice.id = 'private-handoff';
    notice.append(item('strong', 'Private review requested for ' + who),
        item('p', 'Look for the separate WingsDesk · Private review window on the agent’s desktop. If it is hidden, use your window switcher. If it could not open, open the agent terminal from WingsDesk → Terminals on that computer. This step grants no permission.'));
    const dismiss = item('button', 'Dismiss notice');
    dismiss.type = 'button';
    dismiss.onclick = () => notice.remove();
    notice.append(dismiss);
    document.querySelector('#private-handoff')?.remove();
    cards.before(notice);
    setTimeout(() => notice.remove(), 30000);
}
// The cards move up when one goes. A click that was meant for the one before must not decide the next one.
let settled = 0;
function moved() { settled = performance.now() + 700; }
/** Answered in another window or the terminal, or expired: it says so and stays in its place until it is dismissed. */
function over(box) {
    if (box.classList.contains('over')) return;
    box.classList.add('over');
    box.querySelectorAll('button, textarea').forEach(b => b.disabled = true);
    const note = item('p', 'No longer waiting: it was answered somewhere else, or its time is over. Nothing was decided here.');
    note.setAttribute('role', 'status');
    const dismiss = item('button', 'Dismiss');
    dismiss.type = 'button';
    dismiss.onclick = () => { box.remove(); moved(); };
    box.append(note, dismiss);
}
function show(record) {
    const box = document.createElement('section');
    const feedback = document.createElement('textarea');
    feedback.maxLength = 1000;
    feedback.placeholder = 'Optional feedback when declining';
    feedback.setAttribute('aria-label', feedback.placeholder);
    const who = record.provider === 'gemini' ? 'Gemini' : record.provider === 'codex' ? 'Codex' : 'Claude';
    const settings = record.tool === 'Save launch settings';
    let title = who + ' requests permission for ' + record.tool;
    let text = record.detail;
    let allow = 'Allow once';
    let data;
    try { data = JSON.parse(record.detail); } catch { /* Plain text settings */ }
    const input = data?.tool_input;
    if (settings) {
        title = 'Save ' + who + ' settings for future launches?';
        allow = 'Save settings';
    } else if (['mcp__wingsdesk__chat_send', 'mcp__wingsdesk__chat_read'].includes(record.tool)
               && input && typeof input === 'object' && !Array.isArray(input)) {
        const send = record.tool.endsWith('__chat_send');
        title = who + (send ? ' wants to send a chat message' : ' wants to read chat messages');
        allow = send ? 'Send once' : 'Read once';
        const fields = {channel:'Channel', job_id:'Job', sender:'Sender', reply_to:'Reply to',
            image_path:'Image', choices:'Choices', since_id:'After message', limit:'Message limit'};
        const lines = [];
        if (!input.channel && !input.job_id) lines.push('Destination selected by WingsDesk');
        for (const [key, value] of Object.entries(input)) {
            if (key === 'message' && typeof value === 'string') continue;
            const label = Object.hasOwn(fields, key) ? fields[key] : JSON.stringify(key);
            lines.push(label + ': ' + (typeof value === 'string' && !/\p{C}/u.test(value)
                ? value : JSON.stringify(value)));
        }
        if (typeof input.message === 'string') lines.push('\nMessage\n' + input.message);
        text = lines.join('\n');
    } else if (record.tool === 'Bash' && typeof input?.command === 'string') {
        title = who + ' wants to run this command';
        allow = 'Run once';
        text = input.command;
        if (typeof data.cwd === 'string') text += '\n\nFolder: ' + data.cwd;
        if (input.description) text += '\n' + input.description;
        if (Object.keys(input).some(k => !['description','command'].includes(k))) {
            text += '\n\nOptions: ' + JSON.stringify({...input,command:undefined,description:undefined}, null, 2);
        }
    } else if (['Edit','Write','apply_patch'].includes(record.tool)) {
        title = who + ' wants to change files';
        allow = 'Apply once';
        text = input?.patch || JSON.stringify(input, null, 2) || text;
        if (typeof data?.cwd === 'string') text += '\n\nFolder: ' + data.cwd;
    }
    const heading = item('strong', title);
    box.append(heading, item('small', 'Until ' + new Date(1000*record.deadline).toLocaleTimeString()),
               item('pre', text));
    if (text !== record.detail) {
        const details = document.createElement('details');
        details.append(item('summary', 'Full request'), item('pre', record.detail));
        box.append(details);
    }
    if (!settings) {
        const note = document.createElement('details');
        note.append(item('summary', 'Add feedback when declining'), feedback);
        box.append(note);
    }
    const masked = record.detail.includes('[masked]');
    if (masked) {
        box.append(item('p', settings
            ? 'Some details are hidden. Cancel and review your settings before saving.'
            : record.review ? 'Some details are hidden. Review privately opens the full request on the agent’s desktop. Nothing is approved until you choose Allow once there.'
            : 'Some details are hidden because they resemble a secret. Choose Use terminal to review the full request in ' + who + ' before deciding, or deny it here.'));
    }
    const choices = settings ? [['deny','Cancel']] : [['deny','Deny'],['defer','Use terminal']];
    if (!masked) choices.push(['allow', allow]);
    else if (!settings && record.review) choices.push(['review', 'Review privately']);
    for (const [decision, label] of choices) {
        const btn = item('button', label);
        btn.type = 'button';
        btn.onclick = async e => {
            if (!e.isTrusted || performance.now() < settled || record.deadline * 1000 <= Date.now()) return;
            if (feedback.value && decision !== 'deny') {
                statusLine.textContent = 'Choose Deny to send feedback, or clear it first.';
                return;
            }
            box.querySelectorAll('button').forEach(b => b.disabled = true);
            box.querySelector('.trouble')?.remove();
            btn.textContent = 'Sending…';
            box.setAttribute('aria-busy', 'true');
            try {
                await request('/decide', {id:record.id, decision, feedback:feedback.value});
                if (decision === 'review') privateHandoff(who);
                if (decision === 'defer') {
                    const notice = item('p', 'For ' + who + ', open WingsDesk → Terminals on the agent’s computer.');
                    notice.setAttribute('role', 'status');
                    cards.before(notice);
                    setTimeout(() => notice.remove(), 30000);
                }
                box.remove();
                moved();
            } catch (err) {
                statusLine.textContent = err.message;
                btn.textContent = label;
                box.removeAttribute('aria-busy');
                if (err.over) over(box);
                else if (!box.classList.contains('over')) {
                    box.querySelectorAll('button').forEach(b => b.disabled = false);
                    // On the card: the line above is written anew with the next look at the list.
                    const trouble = item('p', 'No answer to your choice (' + err.message + '). If this card stays, choose again.');
                    trouble.className = 'trouble';
                    trouble.setAttribute('role', 'status');
                    btn.before(trouble);
                }
            }
            previous = '';
            refresh();
        };
        box.append(btn);
    }
    return box;
}
let state = 'checking', seconds = 0;
function ready() { parent.postMessage({type:'owner-ready', state, seconds}, '*'); }
function publish(next) {
    state = next;
    ready();
}
// Keyboard events inside the private frame do not bubble to the desktop.
window.addEventListener('keydown', e => {
    if (parent === window || e.key !== 'Escape' || e.defaultPrevented || e.isComposing || e.repeat) return;
    e.preventDefault();
    parent.postMessage({type:'close-approvals'}, '*');
});
window.addEventListener('message', e => {
    if (parent === window || e.source !== parent) return;
    if (!['http://127.0.0.1:8300','http://localhost:8300','http://127.0.0.1:8311'].includes(e.origin)) return;
    if (e.data?.type === 'appearance') {
        const {theme, accent} = e.data;
        if (['default','vscode','midnight','dimmed','solarized','nord','light'].includes(theme))
            document.documentElement.dataset.theme = theme;
        if (['violet','blue','teal','orange','green','pink','vscode'].includes(accent))
            document.documentElement.dataset.accent = accent;
        return;
    }
    // The Approvals window just opened: show current requests now, not on the next tick.
    if (e.data?.type === 'refresh') {
        ready();
        // A poll that began before this click can miss a newly queued request.
        if (refresh.busy || checkBlock.busy) refresh.again = true;
        else refresh();
        return;
    }
    if (e.data?.type !== 'start-pair') return;
    if (desktop && !key && !pairing && !blocked) form.requestSubmit();
    else ready();
});
ready();
setInterval(ready, 2000);
let blocked = false;
function showBlock(info) {
    seconds = Number.isInteger(info.seconds) ? info.seconds : 0;
    const messages = {
        request: seconds > 0 && seconds < 26 ? 'Waiting for the paired window. Recovery in ' + seconds + ' s if it stays disconnected.' :
            'Finish the request in the paired window or close it to pair here.',
        prompt: 'An Ubuntu confirmation is already open. Cancel any unexpected prompt.',
        cooldown: 'You can pair again in ' + info.seconds + ' s.'
    };
    blocked = Object.hasOwn(messages, info.reason);
    form.querySelector('button').disabled = blocked;
    statusLine.textContent = blocked ? messages[info.reason] + ' Pair unlocks automatically.' :
        'Ready to pair. Click Pair to open the Ubuntu confirmation.';
    publish(blocked ? info.reason : 'desktop');
}
async function checkBlock() {
    if (checkBlock.busy) return;
    checkBlock.busy = true;
    try {
        const r = await fetch('/pair-mode', {cache:'no-store', signal:AbortSignal.timeout(5000),
            headers:{'X-Pair-Standby':'1'}});
        if (!r.ok) throw Error();
        const info = await r.json();
        if (key || pairing) return;
        const count = Number.isInteger(info.waiting) ? info.waiting : 0;
        parent.postMessage({type:'approval-count', count}, '*');
        showBlock(info);
        if (count && !blocked) {
            statusLine.textContent = count + ' waiting. Pair now to review before the original five-minute deadline.';
        }
    } catch {
        if (!key && !pairing) statusLine.textContent = 'Checking the connection to the approval panel…';
    } finally {
        checkBlock.busy = false;
        if (refresh.again) { refresh.again = false; refresh(); }
    }
}
async function refresh() {
    if (pairing) return;
    if (!key && desktop) { form.hidden = false; return checkBlock(); }
    form.hidden = !!key;
    if (!key) {
        if (state !== 'retry') publish(desktop ? 'desktop' : 'code');
        return;
    }
    if (refresh.busy) return;
    refresh.busy = true;
    try {
        const records = await request('/pending');
        publish('paired');
        const stamp = records.map(r => r.id).join(',') || 'empty';
        if (stamp !== previous) {
            previous = stamp;
            // Cards that are there stay untouched, with the cursor and the words in them. New ones go below.
            const there = new Map(Array.from(cards.children, node => [node.dataset.id, node]));
            for (const [id, node] of there) if (!records.some(r => String(r.id) === id)) over(node);
            for (const r of records) {
                if (there.has(String(r.id))) continue;
                const box = show(r);
                box.dataset.id = r.id;
                cards.append(box);
            }
            for (const record of records) {
                if (record.tool !== 'Save launch settings') received.add(record.provider);
            }
            const signals = received.size ? 'Requests arrived from ' + [...received].join(', ')
                : 'No agent has asked since you opened this window. For terminal questions, open WingsDesk → Terminals on the agent’s computer.';
            statusLine.textContent = 'Paired in this window · ' +
                (records.length ? records.length + ' awaiting your decision' : 'No requests to answer here') + ' · ' + signals;
        }
        parent.postMessage({type:'approval-count', count:records.length}, '*');
    } catch (err) {
        // No answer says nothing about the requests: they stay, with the words written in them. A clear no takes them away.
        const stays = key && (!err.status || err.status === 429 || err.status >= 500);
        previous = '';
        if (!stays) cards.replaceChildren();
        parent.postMessage({type:'approval-count',count:cards.childElementCount,stamp:0}, '*');
        publish(key ? 'reconnecting' : (desktop ? 'desktop' : 'code'));
        statusLine.textContent = stays ? 'Could not refresh. Trying again…' : err.message;
    } finally {
        refresh.busy = false;
        if (refresh.again) { refresh.again = false; refresh(); }
    }
}
form.onsubmit = async e => {
    e.preventDefault();
    if (pairing || key || blocked) return;
    pairing = true;
    if (desktop) publish('waiting');
    const button = form.querySelector('button');
    button.disabled = true;
    statusLine.textContent = desktop ? 'Waiting for Ubuntu… Use only the system dialog.' : 'Pairing…';
    try {
        const response = desktop ? await request('/pair-desktop', {pair:true})
            : await request('/pair', {code:form.elements.code.value.trim()});
        key = response.owner;
        sessionStorage.setItem('owner', key);
        form.reset();
    } catch (err) {
        if (err.block?.reason) showBlock(err.block);
        else {
            if (desktop) publish('retry');
            statusLine.textContent = err.message;
        }
    }
    finally {
        pairing = false;
        button.disabled = blocked;
        refresh();
    }
};
async function init() {
    const response = await fetch('/pair-mode', {cache:'no-store', headers:key ? {} : {'X-Pair-Standby':'1'}});
    // Older code-only servers have no mode endpoint.
    if (response.status !== 404 && !response.ok) throw Error();
    const info = response.ok ? await response.json() : {};
    desktop = !!info.desktop;
    if (desktop) {
        form.querySelector('label').remove();
        if (!key && info.reason) { form.hidden = false; showBlock(info); }
        form.append(item('small', 'Confirm in Ubuntu for 8 hours. This replaces any previous pairing.'));
    }
    refresh();
    setInterval(refresh, 1500);
}
function initRetry() {
    init().catch(() => {
        publish('reconnecting');
        statusLine.textContent = 'Reconnect to the owner panel.';
        setTimeout(initRetry, 5000);
    });
}
initRetry();
