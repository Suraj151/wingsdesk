"""Offline state combinations and real desktop middleware with inert handlers."""
import asyncio
import itertools
import unittest
from unittest.mock import patch

from fastapi import FastAPI, Request, Response

from wingsdesk.server import app, security, state
from wingsdesk.team.agents import TeamAgents


class InteractionMatrix(unittest.TestCase):
    def test_picker_transitions(self):
        names = ("codex", "codex-2", "claude", "gemini")
        transitions = ("same", "busy", "offline", "pending", "removed", "replace", "epoch", "restart")
        for scenario in itertools.product(transitions, repeat=len(names)):
            with self.subTest(scenario=scenario):
                instances = {n: dict(identity_id=n, state="active", epoch=1, registered_at=1) for n in names}
                status = {n: dict(available=True) for n in names}
                picker = TeamAgents()
                picker.options(instances, status)
                picker.select(instances, status, list(names))
                remaining = []
                for name, action in zip(names, scenario):
                    if action in ("same", "busy"):
                        status[name]["busy"] = action == "busy"
                        remaining.append(name)
                    elif action == "offline":
                        status[name]["available"] = False
                    elif action == "pending":
                        instances[name]["state"] = "pending"
                    elif action == "removed":
                        del instances[name]
                    elif action == "replace":
                        instances[name]["identity_id"] += "-new"
                    elif action == "epoch":
                        instances[name]["epoch"] += 1
                    else:
                        instances[name]["registered_at"] += 1
                self.assertEqual(picker.shared(instances, status), remaining)
                if len(remaining) < len(names):
                    with self.assertRaises(ValueError):
                        picker.select(instances, status, list(names))
                picker.options(instances, status)
                self.assertEqual(picker.shared(instances, status), remaining)
                self.assertEqual(picker.select(instances, status, []),
                                 picker.options(instances, status))
                self.assertEqual(picker.shared(instances, status), [])

    def test_desktop_route_gate(self):
        routes = [(path, method.upper()) for path, methods in app.app.openapi()["paths"].items()
                  if path.startswith("/api/") for method in methods]
        self.assertGreater(len(routes), 30)
        isolated = FastAPI()
        with patch.object(app, "app", isolated), patch.object(state, "session_token", "test"), \
                patch.object(state, "desktop_key", ""):
            security._install_security_middleware("test", {})
            gate = isolated.user_middleware[0].cls(isolated)

            async def inert(request):
                return Response(status_code=204)

            async def run():
                for (path, method), ip, token, origin in itertools.product(
                        routes, ("127.0.0.1", "192.0.2.1"), (None, "invalid", "test"),
                        (None, "http://localhost:8300", "https://example.invalid")):
                    with self.subTest(path=path, method=method, ip=ip, token=token, origin=origin):
                        headers = [(k, v.encode()) for k, v in ((b"origin", origin),
                                   (b"x-session-token", token)) if v]
                        request = Request(dict(type="http", method=method, path=path,
                                               client=(ip, 1), headers=headers, query_string=b""))
                        if path.startswith(("/api/register", "/api/deregister/", "/api/heartbeat/")):
                            allowed = ip == "127.0.0.1" and not origin and (path != "/api/register" or token == "test")
                        elif path == "/api/roles" and method == "GET":
                            allowed = token == "test" or not origin
                        else:
                            allowed = token == "test" and origin != "https://example.invalid"
                        self.assertEqual((await gate.dispatch(request, inert)).status_code,
                                         204 if allowed else 403)
                from wingsdesk.server import gate as credentials
                body = b'{"base":"codex"}'
                async def receive():
                    return {"type":"http.request", "body":body, "more_body":False}
                with patch.object(state, "desktop_key", "test-launch-key"):
                    proof = credentials.registration_proof("test-launch-key", body)
                    for signature, expected in (("invalid", 403), (proof, 204), (proof, 403)):
                        request = Request(dict(type="http", method="POST", path="/api/register",
                                               client=("127.0.0.1", 1), query_string=b"",
                                               headers=[(b"x-wingsdesk-registration", signature.encode())]), receive)
                        self.assertEqual((await gate.dispatch(request, inert)).status_code, expected)
            asyncio.run(run())
