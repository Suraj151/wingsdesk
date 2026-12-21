"""Verify the fallback for speech input that dispatches no input events."""
import time
from live_harness import LiveRoom
from panel_tools import Desk

with LiveRoom() as p:
    p.call("Page.addScriptToEvaluateOnNewDocument", source="""
        window.dictationTimers = new Set();
        const startTimer = window.setInterval, stopTimer = window.clearInterval;
        window.setInterval = (fn, ms, ...args) => {
            const id = startTimer(fn, ms, ...args);
            if (ms === 300) dictationTimers.add(id);
            return id;
        };
        window.clearInterval = id => { dictationTimers.delete(id); stopTimer(id); };
    """)
    p.call("Emulation.setFocusEmulationEnabled", enabled=True)
    Desk(p).open()
    time.sleep(1)
    p.js("window.composerTest = document.querySelector('#input'); composerTest.blur()")
    assert p.js("dictationTimers.size") == 0
    p.js("for (let i=0; i<100; i++) { composerTest.focus(); composerTest.blur(); }")
    assert p.js("dictationTimers.size") == 0
    p.js("composerTest.focus(); composerTest.value='voice'")
    assert p.js("dictationTimers.size") == 1
    time.sleep(.65)
    assert not p.js("document.querySelector('#input-row .send-group').classList.contains('inactive')")
    p.js("Object.defineProperty(document,'hidden',{configurable:true,value:true}); document.dispatchEvent(new Event('visibilitychange'))")
    assert p.js("dictationTimers.size") == 0
    p.js("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))")
    assert p.js("dictationTimers.size") == 1
    p.js("composerTest.blur()")
    assert p.js("dictationTimers.size") == 0
    print("Dictation, 100 focus cycles and visibility passed")
