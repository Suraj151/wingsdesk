/* Help menu: Guide, About, Check for updates, Keyboard shortcuts; plus a bottom-right update notice.
 *
 * Server contract (local only):
 *   GET /api/app-info       -> {current, install: 'git'|'zip', revision, branch, python, repo, url, steps: string[]}
 *   GET /api/version_check  -> the same plus {state: 'current'|'update_available'|'unknown', latest, available,
 *                              notes, checked_at, error}; '?refresh=true' forces a fresh check.
 * 'latest' (a short commit for dev builds) is what a dismissed notice remembers, so each new update notifies once.
 * Unknown or failed checks are shown as such, never as "up to date".
 */
(function () {
    'use strict';
    const headers = () => ({ 'X-Session-Token': window.__SESSION_TOKEN__ || (typeof SESSION_TOKEN === 'string' ? SESSION_TOKEN : '') });
    const DISMISS_KEY = 'wingsdesk-dismissed-update';
    const INSTALL = { git: 'Git clone', zip: 'ZIP download', app: 'Installed app' };
    let menu, button, about, update, notice;
    let lastCheck = null;

    function el(tag, cls, text) {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    }
    async function getJSON(url) {
        const r = await (window.Held?.fetch || fetch)(url, { headers: headers(), cache: 'no-store', signal: AbortSignal.timeout(15000) });
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
    }
    function dialog(id, title) {
        const d = el('dialog', 'help-dialog');
        d.id = id;
        d.setAttribute('aria-labelledby', id + '-title');
        const top = el('div', 'help-top');
        const h = el('h2', null, title);
        h.id = id + '-title';
        const close = el('button', 'help-close', '×');
        close.type = 'button';
        close.setAttribute('aria-label', 'Close');
        close.onclick = () => d.close();
        top.append(h, close);
        const body = el('div', 'help-body');
        d.append(top, body);
        window.closeOnClickBeside(d, () => d.close(), e => {  // only beside the window: a click on its own empty edge keeps it, and what was typed
            const r = d.getBoundingClientRect();
            return e.target === d && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom);
        });
        document.body.append(d);
        return { d, body };
    }
    function rows(pairs) {
        const dl = el('dl', 'help-dl');
        for (const [k, v] of pairs) {
            if (v == null || v === '') continue;
            dl.append(el('dt', null, k), el('dd', null, String(v)));
        }
        return dl;
    }
    function steps(list) {
        const ol = el('ol', 'help-steps');
        for (const s of list || []) {
            const li = el('li');
            // Steps are plain text; anything in `backticks` is shown as a copyable command.
            String(s).split(/(`[^`]+`)/).forEach(part => {
                if (/^`[^`]+`$/.test(part)) {
                    const code = el('code', null, part.slice(1, -1));
                    code.title = 'Click to copy';
                    code.tabIndex = 0;
                    const copy = () => copyChatContent(code.textContent).then(
                        () => window.showToast?.('Copied'),
                        () => window.showToast?.('Copy failed. Select the text and press Ctrl+C.', 'error'));
                    code.onclick = copy;
                    code.onkeydown = e => { if (e.key === 'Enter') copy(); };
                    li.append(code);
                } else if (part) li.append(document.createTextNode(part));
            });
            ol.append(li);
        }
        return ol;
    }
    function link(text, href) {
        if (!href || !/^https:\/\//.test(href)) return null;
        const a = el('a', 'help-link', text);
        a.href = href;
        a.target = '_blank';
        a.rel = 'noopener';
        return a;
    }

    // --- About ---
    async function openAbout() {
        closeMenu();
        about.body.replaceChildren(el('p', 'help-muted', 'Loading…'));
        if (!about.d.open) about.d.showModal();
        let info;
        try { info = await getJSON('/api/app-info'); } catch (_) { info = null; }
        const body = [];
        body.push(el('p', 'help-lead', 'WingsDesk is a local chat room where you and your AI coding agents (Claude, Codex, Gemini) coordinate work: mentions, channels, jobs, rules, schedules and approvals, in a desktop app.'));
        if (info) {
            body.push(rows([
                ['Version', info.current],
                ['Revision', info.revision],
                ['Branch', info.branch],
                ['Installed from', INSTALL[info.install] || info.install],
                ['Python', info.python],
                ['Repository', info.repo],
            ]));
        } else body.push(el('p', 'help-muted', 'Version details are unavailable right now.'));
        const actions = el('div', 'help-actions');
        const copy = el('button', null, 'Copy details');
        copy.type = 'button';
        copy.onclick = () => copyChatContent(info ? ['WingsDesk ' + info.current,
            info.revision && 'revision ' + info.revision, info.branch && 'branch ' + info.branch,
            info.install && 'install ' + info.install, info.python && 'python ' + info.python].filter(Boolean).join('\n') : 'WingsDesk')
            .then(() => window.showToast?.('Details copied'),
                () => window.showToast?.('Copy failed. Select the text and press Ctrl+C.', 'error'));
        const check = el('button', null, 'Check for updates');
        check.type = 'button';
        check.onclick = () => { about.d.close(); openUpdate(true); };
        actions.append(copy, check);
        const repo = link('Project page', info?.url);
        if (repo) actions.append(repo);
        body.push(actions);
        about.body.replaceChildren(...body);
    }

    /** The end of the Guide: where the rest is written. Without an answer the Guide simply has no such line. */
    async function docsLink(box) {
        let info;
        try { info = await getJSON('/api/app-info'); } catch (_) { return; }
        const a = link('Open the documentation', info.url && info.url + '#feature-docs');
        if (a) box.append(a);
    }

    // --- Updates ---
    function updateBody(d) {
        const out = [];
        if (!d || d.state === 'unknown') {
            out.push(el('p', 'help-state unknown', "Couldn't check for updates."));
            out.push(el('p', 'help-muted', d?.error ? String(d.error) : 'You may be offline, or the update server could not be reached. Your current version keeps working.'));
            if (d?.steps?.length) {
                out.push(el('h3', null, 'How to update manually (' + (INSTALL[d.install] || 'your install') + ')'));
                out.push(steps(d.steps));
            }
        } else if (d.state === 'update_available' || d.available) {
            out.push(el('p', 'help-state available', 'Update available: ' + fromTo(d)));
            if (d.notes) out.push(el('p', 'help-notes', String(d.notes)));
            const now = d.install === 'app' && updateNow();
            if (now) {
                const other = el('details');
                other.append(el('summary', null, 'Update in a terminal instead'), steps(d.steps));
                out.push(...now, other);
            } else {
                out.push(el('h3', null, 'How to update (' + (INSTALL[d.install] || 'your install') + ')'));
                out.push(steps(d.steps));
            }
            if (d.install !== 'app') out.push(el('p', 'help-muted', 'Your chat history, settings and uploads (config.toml, data/ and uploads/) are kept. Restart WingsDesk after updating.'));
        } else {
            out.push(el('p', 'help-state current', "You're up to date" + (d.current ? ' (' + d.current + (d.revision ? ' · ' + d.revision : '') + ')' : '') + '.'));
            if (d.steps?.length) {
                const more = el('details');
                more.append(el('summary', null, 'How updates work for this install'), steps(d.steps));
                out.push(more);
            }
        }
        if (d?.checked_at) out.push(el('p', 'help-muted', 'Checked ' + new Date(d.checked_at * 1000).toLocaleString()));
        const actions = el('div', 'help-actions');
        const again = el('button', null, 'Check again');
        again.type = 'button';
        again.onclick = () => openUpdate(true);
        actions.append(again);
        const page = link(d?.state === 'update_available' ? 'Release page' : 'Project page', d?.url);
        if (page) actions.append(page);
        out.push(actions);
        return out;
    }
    // Only the owner's own window has this call. It opens a native window that asks before it stops anything.
    function updateNow() {
        if (!window.pywebview?.api?.update_now) return null;
        const button = el('button', 'update-now', 'Update now');
        const said = el('p', 'help-muted');
        button.type = 'button';
        said.setAttribute('role', 'status');
        button.onclick = async () => {
            button.disabled = true;
            said.textContent = 'Opening the update window…';
            let answer;
            try { answer = await window.pywebview.api.update_now(); } catch (_) { answer = 'failed'; }
            said.textContent = {
                '': 'The update window is open. It asks you there before it stops or closes anything.',
                running: 'An update is already running. Look for its window.',
                unsaved: 'A file in the workspace is not saved yet. Save it, then choose Update now again.',
            }[answer] ?? 'The update window did not open. Use the terminal command below instead.';
            setTimeout(() => { button.disabled = false; }, 3000);
        };
        return [el('p', null, 'Update now shows which agents are still working and asks before it stops them. Then it downloads and '
            + 'installs the new version and opens WingsDesk again, usually within a few minutes. '
            + 'Your chats, settings and uploads stay.'), button, said];
    }
    // After an update: the update window has closed WingsDesk and opened this version. It says once how it went.
    async function showResult() {
        const result = await window.pywebview?.api?.update_result?.();
        if (!result) return;
        const card = el('div', 'update-notice update-result' + (result.ok ? ' ok' : ''));
        card.setAttribute('role', 'status');
        const text = el('div', 'update-notice-text');
        text.append(el('strong', null, result.ok ? 'WingsDesk is updated' : 'The update did not work'), el('span', null, result.text));
        const x = el('button', 'update-notice-close', '×');
        x.type = 'button';
        x.setAttribute('aria-label', 'Close');
        x.onclick = () => card.remove();
        card.append(text, x);
        document.getElementById('app').append(card);
    }
    async function openUpdate(refresh) {
        closeMenu();
        update.body.replaceChildren(el('p', 'help-muted', 'Checking for updates…'));
        if (!update.d.open) update.d.showModal();
        let d = null;
        try { d = await getJSON('/api/version_check' + (refresh ? '?refresh=true' : '')); } catch (e) { d = { state: 'unknown', error: '' }; }
        lastCheck = d;
        update.body.replaceChildren(...updateBody(d));
        showNotice(d);
    }

    // Dev builds compare commits: show revision → latest; releases show version → latest.
    function fromTo(d) {
        const from = d.revision || d.current || '?';
        return from + ' → ' + (d.latest || 'newer version') + (d.revision && d.current ? ' (version ' + d.current + ')' : '');
    }

    // --- The strip at the bottom ---
    function showNotice(d) {
        const available = d && (d.state === 'update_available' || d.available) && d.latest;
        if (!available || localStorage.getItem(DISMISS_KEY) === String(d.latest)) { notice.hidden = true; return; }
        notice.replaceChildren();
        const text = el('div', 'update-notice-text');
        text.append(el('strong', null, 'Update available'), el('span', null, (d.revision || d.current ? (d.revision || d.current) + ' → ' : '') + d.latest));
        const how = el('button', 'update-notice-how', 'How to update');
        how.type = 'button';
        how.onclick = () => { update.body.replaceChildren(...updateBody(d)); update.d.showModal(); };
        const x = el('button', 'update-notice-close', '×');
        x.type = 'button';
        x.setAttribute('aria-label', 'Dismiss update notice');
        x.onclick = () => { localStorage.setItem(DISMISS_KEY, String(d.latest)); notice.hidden = true; };
        notice.append(text, how, x);
        notice.hidden = false;
    }
    async function backgroundCheck() {
        try { showNotice(lastCheck = await getJSON('/api/version_check')); } catch (_) { /* never block the UI */ }
    }

    // --- Menu ---
    function closeMenu() {
        if (!menu || menu.hidden) return;
        menu.hidden = true;
        button?.setAttribute('aria-expanded', 'false');
    }
    function toggle() {
        if (!menu.hidden) return closeMenu();
        const r = button.getBoundingClientRect();
        menu.style.top = Math.round(r.bottom + 6) + 'px';
        menu.style.right = Math.max(8, Math.round(innerWidth - r.right)) + 'px';
        menu.hidden = false;
        button.setAttribute('aria-expanded', 'true');
        menu.querySelector('[role=menuitem]')?.focus();
    }
    function item(label, action, hint) {
        const b = el('button', 'help-item');
        b.type = 'button';
        b.setAttribute('role', 'menuitem');
        b.append(el('span', null, label));
        if (hint) b.append(el('kbd', null, hint));
        b.onclick = () => { closeMenu(); action(); };
        return b;
    }

    function init() {
        button = document.getElementById('help-btn');
        menu = el('div', 'help-menu');
        menu.id = 'help-menu';
        menu.setAttribute('role', 'menu');
        menu.setAttribute('aria-label', 'Help');
        menu.hidden = true;
        menu.append(
            item('Guide', () => typeof toggleHelp === 'function' && toggleHelp()),
            item('Keyboard shortcuts', () => window.SettingsDialog?.open('shortcuts')),
            el('hr'),
            item('Check for updates…', () => openUpdate(true)),
            item('About WingsDesk', openAbout));
        document.body.append(menu);
        if (button) {
            button.removeAttribute('onclick');
            button.setAttribute('aria-haspopup', 'menu');
            button.setAttribute('aria-expanded', 'false');
            button.setAttribute('aria-controls', 'help-menu');
            button.onclick = e => { e.stopPropagation(); toggle(); };
        }
        menu.addEventListener('keydown', e => {
            const items = [...menu.querySelectorAll('[role=menuitem]')];
            const i = items.indexOf(document.activeElement);
            if (e.key === 'Escape') { closeMenu(); button?.focus(); }
            else if (e.key === 'ArrowDown') { e.preventDefault(); items[(i + 1) % items.length].focus(); }
            else if (e.key === 'ArrowUp') { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
        });
        document.addEventListener('click', e => { if (!menu.contains(e.target)) closeMenu(); });
        about = dialog('about-dialog', 'About WingsDesk');
        update = dialog('update-dialog', 'Software update');
        notice = el('div', 'update-notice');
        notice.id = 'update-notice';
        notice.setAttribute('role', 'status');
        notice.hidden = true;
        document.getElementById('app').append(notice);
        if (window.pywebview?.api) showResult();
        else window.addEventListener('pywebviewready', showResult, { once: true });
        // A suspended window may miss the timer. Use one deadline for all wake events.
        const hour = 60 * 60 * 1000;
        let due = Date.now() + 4000;
        let timer = setTimeout(checkWhenDue, 4000);
        function checkWhenDue() {
            clearTimeout(timer);
            const now = Date.now();
            if (now >= due || due - now > hour) {
                due = now + hour;
                backgroundCheck();
            }
            timer = setTimeout(checkWhenDue, due - now);
        }
        window.addEventListener('focus', checkWhenDue);
        window.addEventListener('pageshow', checkWhenDue);
        document.addEventListener('visibilitychange', () => {
            if (!document.hidden) checkWhenDue();
        });
    }

    window.HelpMenu = { docsLink, openAbout, openUpdate, backgroundCheck, toggle };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
