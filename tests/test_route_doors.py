"""Every route of a running server, asked by those who have no business there: nobody, a browser page without the desktop's
key, a page of another site that even knows the token, a program with a made-up agent token, and an agent with its own token."""
import json
from pathlib import Path
import re
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests.sharing_server import ROOT, Server
from wingsdesk.server import gate

ROLES = ("GET", "/api/roles")  # the names of the roles: the wrapper reads them before it has a token
BROWSER = {"User-Agent": "Mozilla/5.0", "Sec-Fetch-Mode": "cors"}
LAST = "/api/deregister/{name}"  # with its token the agent signs itself off: asked last, or all others meet a dead token


class Doors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server(Path(cls.enterClassContext(tempfile.TemporaryDirectory())) / "app")
        cls.addClassCleanup(cls.server.stop)
        listed = json.loads((ROOT / "tests" / "route_contract.json").read_text())["routes"]
        cls.routes = sorted(((m, r["path"]) for r in listed for m in r["methods"]), key=lambda x: x[1] == LAST)

    def agent(self):
        body = json.dumps({"base": "claude"}).encode()
        key = gate.key_path(self.server.port, self.server.home).read_text(encoding="ascii").strip()
        return self.server.api("POST", "/api/register", {"base": "claude"}, {"X-WingsDesk-Registration": gate.registration_proof(key, body)})

    def ask(self, method, path, headers):
        request = Request(f"http://127.0.0.1:{self.server.port}" + re.sub(r"\{[^}]*\}", "1", path), None if method in ("GET", "HEAD") else b"{}",
                          {"Content-Type": "application/json", **headers}, method=method)
        try:
            with urlopen(request, timeout=20) as answer:
                return answer.status
        except HTTPError as error:
            return error.code

    def opened(self, headers):
        """The routes that did not refuse. 409 is the answer to a token that is not valid (any more)."""
        answers = {(m, p): self.ask(m, p, headers) for m, p in self.routes}
        self.assertEqual({k: v for k, v in answers.items() if v >= 500}, {})
        return {k for k, v in answers.items() if v not in (401, 403, 405, 409)}

    def test_strangers(self):
        origin = f"http://127.0.0.1:{self.server.port}"
        token = self.server.desktop["x-session-token"]
        self.assertGreater(len(self.routes), 200)
        for who, headers, may in (
                ("nobody", {}, {ROLES}),
                ("a page without the key", BROWSER | {"Origin": origin, "Sec-Fetch-Site": "same-origin"}, set()),
                ("another site", BROWSER | {"Origin": "http://evil.example", "Sec-Fetch-Site": "cross-site"}, set()),
                ("a made-up agent", {"Authorization": "Bearer " + "0" * 32}, {ROLES})):
            self.assertEqual(self.opened(headers), may, who)
        stolen = self.opened(BROWSER | {"Origin": "http://evil.example", "Sec-Fetch-Site": "cross-site", "X-Session-Token": token})
        self.assertEqual(stolen, {ROLES}, "another site that knows the token")

    def test_an_agent_with_its_own_token(self):
        """It may only do what the wrapper needs, as itself. The chat goes through the agent's tools."""
        got = self.agent()
        opened = self.opened({"Authorization": "Bearer " + got["token"]})
        self.assertEqual({p for _, p in opened if not p.startswith("/api/rules/")}, AGENT, sorted(opened))
        self.assertEqual(self.ask("POST", "/api/heartbeat/" + got["name"], {"Authorization": "Bearer " + got["token"]}), 409, "signed off")


AGENT = {"/api/roles", "/api/messages", "/api/send", "/api/heartbeat/{agent_name}", LAST}

if __name__ == "__main__":
    unittest.main()
