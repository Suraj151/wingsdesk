"""The owner configures servers. Provider launches consume only their own connection settings."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from wingsdesk.agents import tool_servers as tools
from wingsdesk.agents.wrapper import _build_provider_launch
from wingsdesk.server import state
from wingsdesk.server.routes import agent_tools

URL = "http://127.0.0.1:8123/mcp"
ROW = dict(name="Local docs", url=URL, providers=["claude"], revision="")


class Servers(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "agent-tools.json"

    def test_address(self):
        for url in ("http://localhost:8000/mcp", "http://[::1]:8080/api/mcp", "https://tools.example.net/v1/mcp"):
            self.assertEqual(tools.address(url), url)
        for url in (None, [], 1, "", "ftp://localhost/a", "http://example.org", "http://localhost:0",
                    "http://localhost:65536", "https://alice:secret@example.org/mcp", URL + "?token=test",
                    URL + "#secret", URL + "\n", URL + '"', "http://localhost.evil/mcp", "https://[::1]other/mcp"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                tools.address(url)

    def test_validation(self):
        for extra in (dict(name=" "), dict(name="a"*49), dict(name="line\nbreak"), dict(providers=[]),
                      dict(providers="codex"), dict(providers=["other"]), dict(providers=[{}])):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                tools.update(self.root, ROW | extra)
        self.assertFalse(self.path.exists())

    def test_revision_and_duplicate(self):
        data = tools.update(self.root, ROW)
        with self.assertRaises(tools.Conflict):
            tools.update(self.root, ROW | dict(name="other"))
        with self.assertRaises(ValueError):
            tools.update(self.root, ROW | dict(name=" LOCAL DOCS ", revision=data["revision"]))
        self.assertEqual(tools.read(self.root), data)

    def test_no_overwrite_on_error(self):
        data = tools.update(self.root, ROW)
        item = data["servers"][0]
        with patch.object(tools, "write_json", side_effect=OSError("disk full")), self.assertRaises(OSError):
            tools.update(self.root, dict(id=item["id"], revision=data["revision"], remove=True))
        self.assertEqual(tools.read(self.root), data)
        self.path.write_bytes(b"{")
        self.assertEqual(tools.selected(self.root, "claude"), {})
        with self.assertRaises(OSError):
            tools.update(self.root, ROW)
        self.assertEqual(self.path.read_bytes(), b"{")

    def test_recovery_refuses_stale_healthy_missing_and_linked(self):
        self.path.write_bytes(b"{")
        with self.assertRaises(tools.Damaged) as failure:
            tools.read(self.root)
        request = dict(confirm=True, revision=failure.exception.revision)
        self.path.write_bytes(b"new damage")
        with self.assertRaises(tools.Conflict):
            tools.recover(self.root, request)
        self.assertEqual(self.path.read_bytes(), b"new damage")
        self.path.unlink()
        with self.assertRaises(tools.Conflict):
            tools.recover(self.root, request)
        normal = tools.update(self.root, ROW)
        with self.assertRaises(tools.Conflict):
            tools.recover(self.root, request)
        self.assertEqual(tools.read(self.root), normal)
        target = self.path.rename(self.root / "other")
        self.path.symlink_to(target)
        with self.assertRaises(OSError):
            tools.recover(self.root, request)
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(json.loads(target.read_bytes()), normal)

    def test_recovery_rechecks_before_replacing(self):
        self.path.write_bytes(b"broken")
        with self.assertRaises(tools.Damaged) as failure:
            tools.read(self.root)
        write = tools.write_json

        def another_writer(path, data):
            write(path, data)
            self.path.write_bytes(b"changed again")

        with patch.object(tools, "write_json", another_writer), self.assertRaises(tools.Conflict):
            tools.recover(self.root, dict(confirm=True, revision=failure.exception.revision))
        self.assertEqual(self.path.read_bytes(), b"changed again")

    def test_failed_backup_does_not_change_the_original(self):
        self.path.write_bytes(b"bad")
        with self.assertRaises(tools.Damaged) as failure:
            tools.read(self.root)
        with patch("os.fsync", side_effect=OSError("disk full")), self.assertRaises(OSError):
            tools.recover(self.root, dict(confirm=True, revision=failure.exception.revision))
        self.assertEqual(self.path.read_bytes(), b"bad")
        self.assertFalse(list(self.root.glob("agent-tools.json.damaged-*")))
        with patch("os.open", side_effect=PermissionError), self.assertRaises(PermissionError):
            tools.recover(self.root, dict(confirm=True, revision=failure.exception.revision))

    def launch(self, provider):
        return _build_provider_launch(agent="second", agent_cfg={"command": provider},
                                      instance_name="second", data_dir=self.root, proxy_url="http://localhost:8111/mcp",
                                      extra_args=["--other"], env={}, token="private", project_dir=self.root)

    def test_provider_selection(self):
        project = {"mcpServers": {"existing": {"url": "http://localhost:8099/mcp"}}}
        (self.root / ".mcp.json").write_text(json.dumps(project))
        current = ""
        for providers in (["claude"], ["codex"], ["claude", "codex"]):
            change = ROW | dict(providers=providers, revision=current)
            if current:
                change["id"] = key
            data = tools.update(self.root, change)
            key, current = data["servers"][0]["id"], data["revision"]
            args, _, _, path = self.launch("claude")
            self.assertIn("--mcp-config", args)
            servers = json.loads(path.read_text())["mcpServers"]
            self.assertEqual(servers["existing"], project["mcpServers"]["existing"])
            self.assertIn("wingsdesk", servers)
            self.assertEqual(servers.get("local_docs"), {"url": URL, "type": "http"} if "claude" in providers else None)
            args, _, _, _ = self.launch("codex")
            self.assertEqual(f'mcp_servers.local_docs.url="{URL}"' in args, "codex" in providers)
            self.assertNotIn("private", str(args))
            self.assertEqual(args[-1], "--other")
        tools.update(self.root, dict(id=key, revision=current, remove=True))
        self.assertNotIn(URL, str(self.launch("codex")[0]))
        self.assertNotIn(URL, self.launch("claude")[3].read_text())

    def test_readable_provider_keys(self):
        revision = ""
        names = ["Project docs", "Project.docs!", "WingsDesk", "Café Tools", "文書", "資料"]
        for name in names:
            revision = tools.update(self.root, ROW | dict(name=name, revision=revision,
                                                         providers=["claude", "codex"]))["revision"]
        expected = ["project_docs", "project_docs_2", "wingsdesk_2", "cafe_tools", "tool", "tool_2"]
        for provider in tools.PROVIDERS:
            self.assertEqual(list(tools.selected(self.root, provider)), expected)
        self.assertEqual([r["name"] for r in tools.read(self.root)["servers"]], names)

    def test_existing_project_keeps_its_names(self):
        project = {"local_docs": {"url": URL + "/existing"}, "local_docs_2": {"url": URL + "/other"}}
        (self.root / ".mcp.json").write_text(json.dumps({"mcpServers": project}))
        tools.update(self.root, ROW | dict(providers=["claude", "codex"]))
        servers = json.loads(self.launch("claude")[3].read_text())["mcpServers"]
        for key, config in project.items():
            self.assertEqual(servers[key], config)
        self.assertEqual(servers["local_docs_3"]["url"], URL)
        self.assertIn(f'mcp_servers.local_docs.url="{URL}"', self.launch("codex")[0])

    def test_owner_only(self):
        app = FastAPI()
        app.include_router(agent_tools.routes)
        self.enterContext(patch.multiple(state, config={"server": {"data_dir": str(self.root)}},
                                         session_token="session", desktop_key="desktop", create=True))
        url = "/api/agent-tools"
        with TestClient(app, client=("127.0.0.1", 12345)) as client, patch.object(
                agent_tools, "probe", AsyncMock(return_value={"count": 2})) as probe:
            session = {"x-session-token": "session"}
            owner = {"x-wingsdesk-desktop": "desktop"}
            for headers in ({}, session, owner, {"Authorization": "Bearer agent"}):
                self.assertEqual(client.get(url, headers=headers).status_code, 403)
                self.assertEqual(client.post(url, headers=headers, json=ROW).status_code, 403)
                self.assertEqual(client.post(url + "/test", headers=headers, json=ROW).status_code, 403)
                self.assertEqual(client.post(url + "/recover", headers=headers, json=ROW).status_code, 403)
            probe.assert_not_called()
            client.headers.update(session | owner)
            self.assertEqual(client.post(url, json=ROW).status_code, 200)
            self.assertEqual(client.post(url, json=ROW).status_code, 409)
            self.assertEqual(client.post(url + "/test", json=ROW).json(), {"count": 2})
            probe.assert_awaited_once_with(URL)
            probe.side_effect = RuntimeError("private detail")
            result = client.post(url + "/test", json=ROW)
            self.assertEqual(result.status_code, 502)
            self.assertNotIn("private detail", result.text)

            raw = b"private detail\xff"
            self.path.write_bytes(raw)
            broken = client.get(url)
            self.assertEqual(broken.status_code, 503)
            self.assertNotIn("private detail", broken.text)
            revision = broken.json()["detail"]["damaged"]
            for confirm in (False, 1, "true", None):
                self.assertEqual(client.post(url + "/recover", json=dict(confirm=confirm, revision=revision)).status_code, 422)
                self.assertEqual(self.path.read_bytes(), raw)
            saved = client.post(url + "/recover", json=dict(confirm=True, revision=revision)).json()
            backup = self.root / saved["backup"]
            self.assertEqual(backup.read_bytes(), raw)
            self.assertEqual(tools.read(self.root)["servers"], [])
            self.assertEqual(client.post(url + "/recover", json=dict(confirm=True, revision=revision)).status_code, 409)
