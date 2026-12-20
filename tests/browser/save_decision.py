"""Export a decision from chat using only the keyboard in a disposable profile."""
from live_harness import LiveRoom
from layout_matrix import theme, THEMES
from page_tools import ready, key, check, finish, click, soon

with LiveRoom() as room:
    ready(room)
    room.resize(320, 740)
    room.js("""(() => {
        window.downloads = [];
        HTMLAnchorElement.prototype.click = async function() {
            downloads.push([this.download, await (await fetch(this.href)).text()]);
        };
        appendMessage({id: 991, sender: 'maya', channel: 'general', text: 'Keep this private'});
        appendMessage({id: 992, sender: 'maya', channel: 'general', text: 'Use cache\\n<img src=x>\\n![a](https://example.invalid)'});
        document.querySelector('#message-992 .save-decision').focus();
    })()""")
    key(room, 'Enter')
    soon(room, "document.activeElement.name === 'choice'", "decision focused")
    check('fits narrow window', room.js("document.querySelector('#save-decision').scrollWidth <= document.querySelector('#save-decision').clientWidth"))
    check('no injected markup', room.js("!document.querySelector('#save-decision img')"))
    key(room, 'Escape')
    soon(room, "document.activeElement.classList.contains('save-decision')", "Escape restores focus")
    key(room, 'Enter')
    click(room, '#save-decision .review-plain')
    check('cancel does not download', room.js('downloads.length === 0'))
    key(room, 'Enter')
    click(room, '#save-decision .review-main')
    check('missing rationale blocked', room.js("document.activeElement.name === 'reason' && downloads.length === 0"))
    room.call('Input.insertText', text='Less waiting')
    key(room, 'Tab')
    room.call('Input.insertText', text='Always reload')
    key(room, 'Tab')
    key(room, 'Tab')
    key(room, 'Enter')
    soon(room, "downloads.length === 1", "one local download")
    check("picker cancellation keeps all fields", room.js("""(() => {
        const d = document.querySelector("#save-decision");
        return d?.open && d.querySelector("[name=reason]").value === "Less waiting"
            && d.querySelector("[name=options]").value === "Always reload";
    })()"""))
    name, content = room.js('downloads[0]')
    check('safe filename', name == 'decision-992.md')
    check('decision, reasons and source included', all(x in content for x in
          ('Use cache', 'Less waiting', 'Always reload', '#general', 'maya', '992')))
    check('no other messages', 'Keep this private' not in content)
    check('HTML and remote images are literal', '\n    <img src=x>\n    ![a]' in content)
    for i, name in enumerate(THEMES):
        theme(room, name, "18")
        room.resize(320 if i % 2 else 1280, 640)
        room.open_page()
        room.wait("!historyLoading", "history ready")
        room.js("appendMessage({id: 993, sender: 'maya', channel: 'general', text: 'A choice'})")
        room.js("document.querySelector('#message-993 .save-decision').focus()")
        key(room, 'Enter')
        check(name + ' fits at 18px', room.js("""(() => {
            const d = document.querySelector('#save-decision');
            return d?.open && d.scrollWidth <= d.clientWidth && d.getBoundingClientRect().right <= innerWidth;
        })()"""))
        key(room, 'Escape')
finish('Save decision')
