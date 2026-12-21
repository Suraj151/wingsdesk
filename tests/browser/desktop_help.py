"""The header Help button shows only in a plain browser; the desktop Help menu's actions still work without it."""
from live_harness import LiveRoom

with LiveRoom() as room:
    shown = "document.getElementById('help-btn').getClientRects().length > 0"
    room.open_page()
    assert room.js(shown), "browser keeps the button"
    room.js("document.documentElement.classList.add('desktop')")
    assert not room.js(shown), "desktop hides the button"
    room.js("HelpMenu.openAbout(), true")
    room.wait("!!document.querySelector('dialog[open]')", "About opens from the native menu")
    room.js("document.querySelector('dialog[open]').close()")
    room.js("HelpMenu.openUpdate(true), true")
    room.wait("!!document.querySelector('dialog[open]')", "Updates opens from the native menu")
    room.js("document.querySelector('dialog[open]').close()")
    room.js("toggleHelp(), true")
    room.wait("[...document.querySelectorAll('.hg-module-title')].some(e => e.getClientRects().length > 0)", "Guide opens")
    room.js("toggleHelp(), true")
    room.wait("![...document.querySelectorAll('.hg-module-title')].some(e => e.getClientRects().length > 0)", "Guide closes")
    print("Desktop help passed")
