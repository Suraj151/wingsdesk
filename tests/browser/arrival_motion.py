"""The short "it arrives" movement belongs to a message that has just come, once. It used to run again for every row on
the screen at each switch of the channel, which kept the window busy for a quarter of a second."""
import json, sys, time
from live_harness import LiveRoom

class Room(LiveRoom):
    def _start_server(self):
        data = self.tmp / "data"; data.mkdir(exist_ok=True)
        (data / "settings.json").write_text(json.dumps(dict(channels=["general", "second"])))
        return super()._start_server()

bad = []
def check(name, ok, more=""):
    print(("ok: " if ok else "BAD: ") + name, "" if ok else more, flush=True)
    if not ok: bad.append(name)

with Room(1280, 800) as room:
    room.open_page()
    js, wait = room.js, room.wait
    wait("typeof historyLoading !== 'undefined' && !historyLoading && ws?.readyState === 1", "open")
    js("""window.moves=[]; addEventListener('animationstart', e => { if (e.animationName==='msg-in') moves.push(e.target.dataset.id); }, true);
          window.say=(id,channel,text)=>appendMessage({id,channel,text,sender:'claude',type:'chat',time:'10:00:00'})""")
    js("for (let i=1;i<=30;i++) say(9000+i, i%2 ? 'general' : 'second', 'message '+i)")
    wait("moves.length >= 1", "the first ones move")
    time.sleep(.5)
    check("a message that comes moves in", js("moves.length") == 15, js("moves.length"))
    check("afterwards nothing is left on the rows", js("document.querySelectorAll('.message.arrived').length") == 0)
    js("moves.length=0")
    for i in range(6):
        js(f"switchChannel('{'general' if i % 2 else 'second'}')"); time.sleep(.15)
    check("switching the channel moves no message", js("moves.length") == 0, js("moves"))
    check("and all of them are there", js("[...document.querySelectorAll('#messages > .message')].filter(e=>e.offsetHeight).length") >= 15)
    js("say(9100,'general','one more'); switchChannel('second')")   # hidden before it was ever painted
    time.sleep(.4); js("moves.length=0; switchChannel('general')"); time.sleep(.2)
    check("one that was hidden at once does not move later", js("moves.length") == 0, js("moves"))
    # The button "to the newest message" stands over the middle of the chat after every change of the width.
    for width in (900, 1280):
        room.resize(width, 800); time.sleep(.2)
        off = js("(()=>{const r=document.querySelector('#timeline').getBoundingClientRect();return Math.abs(parseFloat(document.querySelector('#scroll-anchor').style.left)-(r.left+r.width/2))})()")
        check(f"{width}: the button to the newest message is in the middle", off <= 1, off)

print("arrival_motion:", "all passed" if not bad else f"BAD {bad}")
sys.exit(bool(bad))
