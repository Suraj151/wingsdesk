"""Exercise a real Qt WebEngine click and paste on an isolated clipboard."""
import os
from pathlib import Path
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--disable-gpu"  # the hidden screen can lose the graphics card, and Qt then crashes at the end
from PySide6 import QtCore, QtWidgets, QtWebEngineWidgets, QtTest

app = QtWidgets.QApplication([])
view = QtWebEngineWidgets.QWebEngineView()
view.resize(500, 300)
view.show()
source = (Path(__file__).resolve().parents[2] / 'static/chat.js').read_text()
copy = source[source.index('async function copyChatContent'):source.index('function startReply')]
toast = source[source.index('function placeToasts'):source.index('// --- Export / Import')]
loaded = []
view.loadFinished.connect(loaded.append)
view.setHtml("""<html class="desktop"><body>
<div class="message" data-id="1" data-raw-text="**hello** Ω">
<button class="bubble-copy" onclick="copyMessage(1,event)">Copy message</button>
<div class="msg-text"><strong>hello</strong> Ω</div></div>
<script>const messageRow = id => document.querySelector(`.message[data-id="${id}"]`);""" + toast + copy + "</script></body></html>")
def wait(condition):
    for _ in range(200):
        QtTest.QTest.qWait(10)
        if condition():
            return
    raise AssertionError("Timed out")

def js(expr):
    result = []
    view.page().runJavaScript(expr, result.append)
    wait(lambda: result)
    return result[0]

wait(lambda: loaded)
assert loaded[0]
def click():
    QtTest.QTest.mouseClick(view.focusProxy(), QtCore.Qt.LeftButton,
                            QtCore.Qt.NoModifier, QtCore.QPoint(30, 17))

click()
wait(lambda: js("!!document.querySelector('.toast')"))
assert js("document.querySelector('.toast').textContent") == 'Message copied'
target = QtWidgets.QPlainTextEdit()
target.paste()
assert target.toPlainText() == '**hello** Ω', repr(target.toPlainText())
assert '<strong>hello</strong>' in app.clipboard().mimeData().html()
# Plain text, as the channel invite, Help and Changes buttons send it.
js("""document.querySelector('.bubble-copy').onclick = async () => {
    try { await copyChatContent('http://127.0.0.1:8310#invite'); window.done = 'ok'; } catch (_) { window.done = 'failed'; }
}""")
click()
wait(lambda: js("window.done"))
assert js("window.done") == 'ok'
assert app.clipboard().text() == 'http://127.0.0.1:8310#invite', repr(app.clipboard().text())
print('Qt plain text copy passed')
js("document.querySelector('.bubble-copy').onclick = event => copyMessage(1, event)")
js("document.execCommand=()=>false; Object.defineProperty(navigator,'clipboard',{configurable:true,value:undefined})")
click()
wait(lambda: js("!!document.querySelector('.toast--error')"))
print('Qt message paste, HTML and failure notice passed')
js("""document.documentElement.classList.remove("desktop");
    Object.defineProperty(navigator, "clipboard", {configurable:true, value:{
        write: async () => {throw Error("rich denied")},
        writeText: async text => {window.plain = text}
    }})""")
click()
wait(lambda: js("window.plain === '**hello** Ω'"))
print("Plain text fallback passed", flush=True)
view.close()
os._exit(0)  # Without a screen, Chromium sometimes crashes while it closes
