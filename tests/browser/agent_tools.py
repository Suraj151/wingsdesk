"""Agents → Tools with a fresh desktop profile and a loopback MCP fixture. No external credentials."""
import json
import shutil
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import live_harness
from layout_matrix import THEMES
from page_tools import check, click, finish, key, one, ready, settled, write


class Server(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(data["method"])
        if "id" not in data:
            self.send_response(202)
            self.end_headers()
            return
        if data["method"] == "initialize":
            result = dict(protocolVersion=data["params"]["protocolVersion"], capabilities={"tools": {}},
                          serverInfo=dict(name="Fixture", version="1"))
        elif data["method"] == "tools/list":
            result = dict(tools=[dict(name="fixture", description="Fixture", inputSchema={"type": "object"})])
        else:
            self.send_error(400)
            return
        blob = json.dumps(dict(jsonrpc="2.0", id=data["id"], result=result)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(blob)))
        self.end_headers()
        self.wfile.write(blob)


BUTTON = "#agent-tools button"
FORM = "document.querySelector('#at-name')?.checkVisibility({visibilityProperty: true})"
TEXT = "document.querySelector('#agent-tools').innerText"


def open_tools(page):
    page.js("document.querySelector('#overview-toggle').click()")
    page.wait("document.querySelector('#agent-overview').open", "Agents open")
    click(page, "#agent-tab-tools")
    page.wait("!!" + one(BUTTON, "Add server"), "Tools ready")


def enter(page, selector, value):
    click(page, selector)
    write(page, value, over=True)


def provider(page, name, enabled):
    selector = "#at-" + name
    if page.js(f"document.querySelector('{selector}').checked") != enabled:
        click(page, selector)


def fits(page, label):
    bounds = page.js("""(() => {
        const box = document.querySelector('#agent-tools');
        return [box.scrollWidth, box.clientWidth, [...box.querySelectorAll('button,input')]
            .filter(e => e.checkVisibility({visibilityProperty: true}) && (e.getBoundingClientRect().right > innerWidth + 1 ||
                     e.getBoundingClientRect().left < -1)).map(e => e.id || e.innerText)];
    })()""")
    check(label, bounds[0] <= bounds[1] + 1 and bounds[1] > 0 and not bounds[2], bounds)


def exercise(page, server):
    url = f"http://127.0.0.1:{server.server_port}/mcp"
    ready(page)
    open_tools(page)
    page.js(one(BUTTON, "Add server") + ".focus()")
    key(page, "Enter")
    page.wait(FORM, "keyboard opens form")
    enter(page, "#at-name", "Local docs")
    key(page, "Tab")
    check("URL follows name by Tab", page.js("document.activeElement.id === 'at-url'"))
    enter(page, "#at-url", "invalid address")
    provider(page, "claude", True)
    click(page, BUTTON, "Save")
    check("invalid URL keeps form open", page.js(FORM + " && !!document.querySelector('#at-url:invalid')"))
    enter(page, "#at-url", url)
    provider(page, "claude", False)
    provider(page, "codex", False)
    click(page, BUTTON, "Save")
    page.wait(TEXT + ".includes('Choose Claude or Codex')", "no provider explained")
    provider(page, "claude", True)
    enter(page, "#at-url", url + "?query=not-a-credential")
    click(page, BUTTON, "Save")
    page.wait(TEXT + ".includes('without credentials')", "query string refused")
    enter(page, "#at-url", url)
    click(page, BUTTON, "Save")
    page.wait("!!" + one(BUTTON, "Edit"), "saved")
    check("saving alone sends no MCP requests", not server.calls)
    click(page, BUTTON, "Add server")
    enter(page, "#at-name", "LOCAL DOCS")
    enter(page, "#at-url", url)
    provider(page, "claude", True)
    click(page, BUTTON, "Save")
    page.wait(TEXT + ".includes('name is taken')", "duplicate name explained")
    click(page, BUTTON, "Cancel")
    check("cancel returns focus to Add server", page.js("document.activeElement.innerText === 'Add server'"))
    page.js("""(() => {
        const fetchNow = window.fetch;
        window.fetch = async (...args) => {
            if (args[0] === '/api/agent-tools/test') {
                window.fetch = fetchNow;
                await new Promise(resolve => window.resumeTest = resolve);
            }
            return fetchNow(...args);
        };
    })()""")
    click(page, BUTTON, "Test connection")
    page.wait("!!window.resumeTest && [...document.querySelectorAll('.toast')].some(t=>t.textContent==='Testing connection…' && t.querySelector('.loading-spinner'))", "slow connection")
    page.js("resumeTest()")
    page.wait("!document.querySelector('.toast .loading-spinner')", "progress cleared")
    page.wait(TEXT + ".includes('Connected · 1 tool')", "loopback server connected")
    check("test lists tools without invoking them", "tools/list" in server.calls and "tools/call" not in server.calls, server.calls)
    click(page, BUTTON, "Edit")
    page.wait(FORM, "edit")
    enter(page, "#at-url", url + "/cancelled")
    provider(page, "codex", True)
    page.js("window.AgentTools.open()")
    page.wait("!!document.querySelector('#at-url, #agent-tools button')", "form or list")
    check("returning to Tools preserves an unsaved draft", page.js(
        f"document.querySelector('#at-url')?.value === {json.dumps(url + '/cancelled')}"))
    click(page, BUTTON, "Cancel")
    click(page, BUTTON, "Edit")
    check("cancel restores URL and provider", page.js(f"document.querySelector('#at-url').value === {json.dumps(url)}"
          " && !document.querySelector('#at-codex').checked && document.querySelector('#at-claude').checked"))
    provider(page, "codex", True)
    provider(page, "claude", False)
    click(page, BUTTON, "Save")
    page.wait("!!" + one(BUTTON, "Edit"), "provider change saved")
    page.restart_server()
    page.open_page()
    settled(page)
    open_tools(page)
    click(page, BUTTON, "Edit")
    check("server restart preserves provider choice", page.js("document.querySelector('#at-codex').checked"
          " && !document.querySelector('#at-claude').checked"))
    click(page, BUTTON, "Cancel")
    for theme in THEMES:
        page.js(f"document.documentElement.dataset.theme = '{theme}'")
        page.resize(320, 720)
        fits(page, theme + " list at 320")
        click(page, BUTTON, "Edit")
        fits(page, theme + " form at 320")
        click(page, BUTTON, "Cancel")
    page.resize(1280, 800)
    click(page, BUTTON, "Remove")
    click(page, BUTTON, "Cancel")
    check("removal can be cancelled", page.js("!!" + one(BUTTON, "Edit")))
    click(page, BUTTON, "Remove")
    check("confirmation defaults to Cancel", page.js("document.activeElement.innerText === 'Cancel'"))
    click(page, BUTTON, "Confirm removal")
    page.wait("!!" + one(BUTTON, "Undo"), "Undo available")
    check("removed row has no edit action", not page.js("!!" + one(BUTTON, "Edit")))
    click(page, BUTTON, "Undo")
    page.wait("!!" + one(BUTTON, "Edit"), "restored")
    check("undo restored one copy", page.js(TEXT + ".includes('Local docs')"))
    click(page, BUTTON, "Edit")
    check("undo restored saved provider and URL", page.js(f"document.querySelector('#at-url').value === {json.dumps(url)}"
          " && document.querySelector('#at-codex').checked && !document.querySelector('#at-claude').checked"))
    click(page, BUTTON, "Cancel")
    page.call("Performance.enable")

    def measure():
        page.call("HeapProfiler.collectGarbage")
        metrics = {m["name"]: m["value"] for m in page.call("Performance.getMetrics")["metrics"]}
        return {k: metrics[k] for k in ("JSHeapUsedSize", "Nodes", "TaskDuration")}

    before = measure()
    for _ in range(10):
        page.js("window.AgentTools.open()")
        page.wait("!!" + one(BUTTON, "Edit"), "reopen")
    time.sleep(.5)
    after = measure()
    time.sleep(1)
    idle = measure()
    print("10 opens before/after and 1 s idle", before, after, idle)
    check("no duplicate edit buttons", page.js("[...document.querySelectorAll('#agent-tools button')]"
          ".filter(e => e.innerText.trim() === 'Edit').length === 1"))
    check("reopening never calls the MCP server", server.calls.count("tools/list") == 1)

    path = page.tmp / "data/agent-tools.json"
    path.write_bytes(b"damaged")
    page.js("AgentTools.open()")
    page.wait("!!" + one(BUTTON, "Start over…"), "recovery offered")
    click(page, BUTTON, "Start over…")
    check("Cancel has focus", page.js("document.activeElement.textContent === 'Cancel'"))
    click(page, BUTTON, "Cancel")
    check("cancel preserves original", path.read_bytes() == b"damaged")
    click(page, BUTTON, "Start over…")
    path.write_bytes(b"new damage")
    click(page, BUTTON, "Back up and start over")
    page.wait("!!" + one(BUTTON, "Reload Tools"), "stale confirmation refused")
    check("stale confirmation leaves file alone", path.read_bytes() == b"new damage")
    click(page, BUTTON, "Reload Tools")
    page.wait("!!" + one(BUTTON, "Start over…"), "fresh confirmation available")
    click(page, BUTTON, "Start over…")
    click(page, BUTTON, "Back up and start over")
    page.wait("!!" + one(BUTTON, "Add server"), "repaired")
    backup, = path.parent.glob("agent-tools.json.damaged-*")
    check("backup named and intact", backup.name in page.js(TEXT) and backup.read_bytes() == b"new damage")
    check("empty list after recovery", json.loads(path.read_bytes())["servers"] == [])
    check("repair made no connection", server.calls.count("tools/list") == 1)


def main():
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Server) as server:
        server.calls = []
        threading.Thread(target=server.serve_forever, daemon=True).start()
        root = Path(tmp) / "app"
        shutil.copytree(live_harness.ROOT, root, ignore=shutil.ignore_patterns(
            ".git", ".tools", ".venv", "data", "uploads", "tests", "docs", "qa", "__pycache__", "config.local.toml"))
        try:
            with patch.object(live_harness, "ROOT", root), live_harness.LiveRoom() as page:
                exercise(page, server)
        finally:
            server.shutdown()
    finish("Agent tools")


if __name__ == "__main__":
    main()
