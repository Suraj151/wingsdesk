"""Exercise center pages and their controls from a populated room in headless Chrome."""
import json
import sys

from every_page import Faults, House
from page_tools import key

SIZES = [(1521, 867), (1024, 600), (760, 900), (375, 740)]
TOOLS = {"approvals": ("#approvals-toggle", "#approvals-dialog"),
         "agents": ("#overview-toggle", "#agent-overview"),
         "settings": ("#settings-toggle", "#settings-dialog")}
READERS = {"skills": ("Skills.open()", "#skills-page"),
           "channels": ("AllChannels.open()", "#all-channels-page"),
           "decisions": ("Expect.decisions()", "#expect-decisions"),
           "help": ("openHelp()", "#guide-dialog")}
# Require a real hit target after scrolling, including buttons below the fold.
AUDIT = """(selector, full) => {
    const root = document.querySelector(selector), errors = [];
    const box = root.getBoundingClientRect();
    const main = (document.querySelector('#app-main.reader-beside .center-reader[open]') || document.querySelector('#app-main')).getBoundingClientRect();
    if (full && (root.matches(':modal') || root.closest('[inert]') || !root.closest('#app-main') ||
        Math.abs(box.left - main.left) > 2 || Math.abs(box.right - main.right) > 2))
        errors.push('not a middle page ' + [box.left, box.right, main.left, main.right]);
    if (box.left < -1 || box.right > innerWidth + 1 || root.scrollWidth > root.clientWidth + 1)
        errors.push('horizontal overflow');
    for (const b of root.querySelectorAll('button:enabled, a[href], [role=button], iframe')) {
        if (!b.checkVisibility({visibilityProperty:true, opacityProperty:true}) ||
            !b.getClientRects().length || b.closest('[inert]') || getComputedStyle(b).pointerEvents === 'none') continue;
        b.scrollIntoView({block:'center', inline:'nearest', behavior:'instant'});
        const r = b.getBoundingClientRect();
        if (r.left < -1 || r.right > innerWidth + 1 || !__point(b)) errors.push(__key(b));
    }
    return errors;
}"""


def audit(h, selector, full=True):
    h.desk.wait(f"!!document.querySelector('{selector}')?.checkVisibility({{visibilityProperty:true}})", selector, 50)
    h.calm()
    issues = h.desk.js(f"({AUDIT})({json.dumps(selector)}, {json.dumps(full)})")
    assert not issues, issues


def run(width, height, faults):
    with House(width, height) as h:
        js = h.desk.js
        if width > 900:
            with faults.case(f'{width} Approvals beside chat'):
                h.go('files')
                h.desk.click('.workspace-window .workspace-chat')
                h.desk.wait("!!document.querySelector('#app-main.reader-beside')", 'chat beside files')
                h.desk.click('#approvals-toggle')
                audit(h, '#approvals-dialog')
                h.desk.click('#approvals-close')
                assert js("!!document.querySelector('.workspace-window.with-chat[open]:not([inert])')")
        for origin in ('files', 'new session', 'workspace', 'chat', 'job', 'rules', 'pins', 'team chat'):
            for name, (button, selector) in TOOLS.items():
                with faults.case(f'{width} {origin} to {name}'):
                    h.go(origin)
                    if origin in ('files', 'new session'):
                        js("window.originalReader = document.querySelector('.center-reader[open]'); 0")
                    if h.desk.sees(button):
                        h.desk.click(button)
                    else:
                        # A narrow reader hides the sidebar. Exercise the shared route directly.
                        js(f"document.querySelector('{button}').click()")
                    audit(h, selector)
                    key(h.room, 'Escape')
                    h.desk.wait(f"!document.querySelector('{selector}').open", 'closed ' + name, 30)
                    if origin in ('files', 'new session'):
                        assert js("originalReader.open && originalReader.isConnected && !originalReader.inert"), 'underlying reader lost'
        for name, (action, selector) in READERS.items():
            with faults.case(f'{width} {name}'):
                h.reset()
                js(action + '; 0')
                audit(h, selector)
        for name, selector in [('team members', '#members-dialog'), ('new session', '#session-launcher-modal'),
                               ('team invite', '#invite-dialog'), ('search', '#local-search')]:
            with faults.case(f'{width} {name}'):
                h.go(name)
                audit(h, selector, name in ('team members', 'new session'))
        with faults.case(f'{width} settings shortcut'):
            h.go('files')
            key(h.room, ',', 2)
            audit(h, '#settings-dialog')
        for name in ('Approvals', 'Agents'):
            with faults.case(f'{width} Settings link to {name}'):
                h.reset()
                js("SettingsDialog.open('agents')")
                h.desk.click(('#settings-dialog button', 'Open ' + name + '…'))
                audit(h, TOOLS[name.lower()][1])
        with faults.case(f'{width} Rules after Decisions and Approvals'):
            h.go('rules')
            js("Expect.decisions(); 0")
            audit(h, '#expect-decisions')
            js("document.querySelector('#approvals-toggle').click()")
            audit(h, '#approvals-dialog')
            key(h.room, 'Escape')
            h.go('rules')
            assert js("!document.querySelector('#rules-panel').inert"), 'Rules remains inert'
        for status in (200, 503):
            for destination in ('approvals', 'garden'):
                with faults.case(f'{width} late Decisions {status} after {destination}'):
                    h.reset()
                    js("window.answerDecisions = null")
                    h.desk.net("""(m, url) => url.startsWith('/api/expectations/earlier?') &&
                        new Promise(resolve => { window.answerDecisions = resolve; })""")
                    js("Expect.decisions(); 0")
                    h.desk.wait("!!window.answerDecisions", 'request held')
                    if destination == 'garden':
                        js("switchChannel('garden')")
                        seen = "activeChannel === 'garden' && !historyLoading"
                    else:
                        js("document.querySelector('#approvals-toggle').click()")
                        seen = "document.querySelector('#approvals-dialog').open"
                    h.desk.wait(seen, destination)
                    js(f"answerDecisions([{status}, {{points:[], detail:'late failure'}}]); 0")
                    h.calm()
                    assert js(f"({seen}) && !document.querySelector('#expect-decisions').open"), 'late Decisions took over'
        for name, action, selector in [
            ('send card', "CardSend.open('Job','Example','Draft')", '#card-send'),
            ('export', "saveDecision(document.querySelector('#messages .message'))", '#save-decision'),
            ('share review', "ReviewShare.choose({files:[{path:'a.py'},{path:'b.py'}]}, document.body)",
             'dialog[aria-labelledby=review-share-title]'),
            ('schedule', "ScheduleEdit.open({prompt:'Review', channel:'general'})", '.schedule-dialog[open]'),
            ('delete schedule', "ScheduleEdit.remove({prompt:'Review'})", '.schedule-dialog[open]'),
        ]:
            with faults.case(f'{width} {name}'):
                h.reset()
                js(action + '; 0')
                audit(h, selector, False)
        with faults.case(f'{width} activity chip'):
            h.reset()
            js("Activity.apply({codex:{activity:'waiting:approval',channel:'general'}}, true)")
            h.desk.click('.activity-chip[data-activity="waiting:approval"]')
            audit(h, '#approvals-dialog')
        with faults.case(f'{width} pending request'):
            h.reset()
            js("ws.send(JSON.stringify({type:'message', text:'@codex Check totals', sender:username, channel:'general'}))")
            h.desk.wait("!!document.querySelector('#pending-list button')", 'pending request')
            js("document.querySelector('#pending-list button').click()")
            audit(h, '#pending-detail')
            detail = "document.querySelector('#pending-detail[open]')?.innerText || ''"
            assert "Awaiting a reply" in js(detail)
            for added in (False, True):
                h.desk.api("channel-agents", "POST", {"channel": "general", "agent": "codex", "added": added})
                expected = "Awaiting a reply" if added else "is not in this channel"
                h.desk.wait(f"({detail}).includes('{expected}')", expected, 60)
                text = js(detail)
                assert "Check totals" in text and ("Awaiting a reply" in text) == added, text
                assert ("is not in this channel" in text) != added, text
        with faults.case(f'{width} pending approval from a confirmation'):
            h.reset()
            js("askOnce('Discard changes?', ['Unsaved text'], 'Discard', () => {})")
            h.desk.net("""(method, url) => url === '/api/overview' && new Promise(resolve =>
                setTimeout(() => resolve([200, {agents:[{name:'codex', provider:'codex', label:'Codex',
                approval:'Run tests?', state:'approval', updated:Date.now()/1000, registered_at:1}]}]), 250))""")
            js("AgentsPanel.refresh(true); 0")
            h.desk.click('#ask-once .waits-above')
            audit(h, '#approvals-dialog')
            h.desk.click('#approvals-close')
            h.desk.wait("!!document.querySelector('#ask-once:modal')", 'original question restored', 40)
            audit(h, '#ask-once', False)
        for name, action, selector in [('about', 'HelpMenu.openAbout()', '#about-dialog'),
                                       ('update', 'HelpMenu.openUpdate(false)', '#update-dialog')]:
            with faults.case(f'{width} {name}'):
                h.reset()
                h.desk.net("(m, url) => url.startsWith('/api/version_check') && [200, {available:false}]")
                js(action + '; 0')
                audit(h, selector, False)
        print(width, faults.tried, 'cases so far', flush=True)


if __name__ == '__main__':
    faults = Faults('middle pages')
    for size in SIZES:
        if not sys.argv[1:] or str(size[0]) in sys.argv[1:]:
            run(*size, faults)
    faults.finish(50)
