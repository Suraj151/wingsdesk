"""A channel name with 100 characters: made, renamed and used everywhere, and nothing is pushed out of the window.

Run: ../../.tools/desktop-qt/bin/python long_channel_name.py
"""
import base64
import json
import os

from live_harness import LiveRoom
from page_tools import check, click, finish, hover, key, ready, soon, write

LONG, WORDS = "x" * 100, ("release-notes-for-the-embedded-board-" * 3)[:100]
BOX = ".channel-inline-create input"
OUT = """(() => { const wide = innerWidth + 1, bad = [];
  if (document.documentElement.scrollWidth > wide) bad.push('the page scrolls sideways');
  for (const e of document.querySelectorAll('dialog[open], #app-main > aside:not(.hidden), #ask-once')) if (e.checkVisibility({visibilityProperty: true}) && e.scrollWidth > e.clientWidth + 1) bad.push((e.id || e.className) + ' is too wide: ' + e.scrollWidth + ' > ' + e.clientWidth);
  for (const e of document.querySelectorAll('#channel-head button, #channel-head-name, footer button, dialog[open] button, #app-main > aside:not(.hidden) button, .channel-sidebar-row, .channel-tab.active')) {
    if (!e.checkVisibility({visibilityProperty: true, opacityProperty: true}) || e.closest('[hidden]')) continue;
    const r = e.getBoundingClientRect(); if (r.width && (r.right > wide || r.left < -1)) bad.push((e.id || e.className || e.textContent) + ' ' + Math.round(r.left) + '-' + Math.round(r.right)); }
  return bad; })()"""


def picture(room, name):
    folder = os.environ.get("WD_SHOTS")
    if folder:
        with open(f"{folder}/long-{name}.png", "wb") as f:
            f.write(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))


with LiveRoom(1280, 800) as room:
    ready(room)
    js = room.js
    js("window.__errors = []; addEventListener('error', e => __errors.push(e.message)); addEventListener('unhandledrejection', e => __errors.push(String(e.reason)))")

    def make(name):
        click(room, "#channel-sidebar-add, #channel-add-btn")
        click(room, "#channel-add-menu button", js("document.querySelector('#channel-add-menu button').textContent.trim()"))
        write(room, name)

    make(WORDS + "more")
    check("the box stops at 100", js(f"document.querySelector('{BOX}').value") == WORDS, js(f"document.querySelector('{BOX}').value.length"))
    key(room, "Enter")
    soon(room, f"activeChannel === '{WORDS}'", "a name with 100 characters opens")
    make(LONG)
    key(room, "Enter")
    soon(room, f"activeChannel === '{LONG}'", "also without any hyphen")
    js(f"ws.send(JSON.stringify({{type: 'channel_create', name: '{'y' * 101}'}})); ws.send(JSON.stringify({{type: 'channel_create', name: 'after'}}))")
    soon(room, "channelList.includes('after')", "the next name is made")
    check("101 characters are refused by the server", js("channelList.filter(n => n.startsWith('y')).length") == 0)

    click(room, "#input")
    write(room, "hello in the long one")
    key(room, "Enter")
    soon(room, f"[...document.querySelectorAll('.message')].some(m => m.checkVisibility({{visibilityProperty: true}}) && m.dataset.channel === '{LONG}' && m.innerText.includes('hello in the long one'))", "a message stands in it")
    label = f".channel-sidebar-row[data-channel={LONG}]"
    check("shortened on the left, the whole name on pointing", js(f"(r => [r.querySelector('span').scrollWidth > r.querySelector('span').clientWidth, r.title])(document.querySelector('{label}'))") == [True, "#" + LONG])

    for width in (1280, 800, 375):
        room.resize(width, 800)
        js(f"switchChannel('{LONG}')")
        js("new Promise(r => setTimeout(r, 300))")
        check(f"{width}: the chat", js(OUT) == [], js(OUT))
        picture(room, f"chat-{width}")
        for name, way in {"members": "document.querySelector('#members-btn').click()", "jobs": "pageButton('jobs-panel')", "rules": "pageButton('rules-panel')",
                          "workspaces": "pageButton('changes-panel')", "agents": "pageButton('agents-page')", "settings": "pageButton('settings-page')",
                          "invite": "document.querySelector('#invite-btn')?.click()"}.items():
            js(way)
            js("new Promise(r => setTimeout(r, 350))")
            check(f"{width}: {name}", js(OUT) == [], js(OUT))
            picture(room, f"{name}-{width}")
            js("[...document.querySelectorAll('dialog[open]')].forEach(d => d.close()); closePages()")

    # Rename and delete at the normal width
    room.resize(1280, 800)
    hover(room, label)
    click(room, label + " button[title=Rename]")
    write(room, "z" * 100, over=True)
    key(room, "Enter")
    soon(room, f"activeChannel === '{'z' * 100}'", "renamed to another long name")
    check("its message came along", js("[...document.querySelectorAll('.message')].some(m => m.checkVisibility({visibilityProperty: true}) && m.innerText.includes('hello in the long one'))"))
    room.call("Page.reload")
    soon(room, f"window.channelList?.includes('{'z' * 100}') && channelList.includes('{WORDS}')", "both are there after loading the page again", 10)
    hover(room, f".channel-sidebar-row[data-channel={'z' * 100}]")
    click(room, f".channel-sidebar-row[data-channel={'z' * 100}] button[title=Delete]")
    js("new Promise(r => setTimeout(r, 300))")
    check("the question before deleting", js(OUT) == [], js(OUT))
    picture(room, "delete")
    key(room, "Escape")
    check("no page errors", js("window.__errors || []") == [], js("window.__errors"))
finish("long_channel_name")
