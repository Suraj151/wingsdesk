"""Another website open in the person's browser must not reach the running app, even with the right tokens."""
import json
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests.sharing_server import Server


class ForeignOrigin(unittest.TestCase):
    def test_other_sites_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            s = Server(folder + "/app")
            try:
                def status(method, path, body=None, key=True, **more):
                    data = None if body is None else json.dumps(body).encode()
                    head = {**(s.desktop if key else {}), "content-type": "application/json", **more}
                    try:
                        return urlopen(Request(f"http://127.0.0.1:{s.port}{path}", data, head, method=method), timeout=10).status
                    except HTTPError as error:
                        return error.code
                own = f"http://127.0.0.1:{s.port}"
                calls = [("GET", "/api/workspace-use?channel=general", None), ("GET", "/api/jobs", None),
                         ("POST", "/api/jobs", {"title": "x", "body": "", "channel": "general", "type": "job"})]
                for method, path, body in calls:
                    with self.subTest(path=path, method=method):
                        self.assertEqual(status(method, path, body, origin=own), 200)
                        for bad in ("https://evil.example", "null", f"http://127.0.0.1:{s.port}.evil.example", "http://127.0.0.1:1"):
                            self.assertEqual(status(method, path, body, origin=bad), 403, bad)
                        # A site whose name is pointed at this computer has no desktop key, so it gets nothing.
                        self.assertEqual(status(method, path, body, key=False, host="evil.example"), 403)
                self.assertEqual(status("GET", "/", key=False, host="evil.example"), 403, "the page holds the token")
                jobs = json.load(urlopen(Request(own + "/api/jobs", headers=s.desktop), timeout=10))
                self.assertEqual(len(jobs if isinstance(jobs, list) else jobs["jobs"]), 1)
            finally:
                s.stop()


if __name__ == "__main__":
    unittest.main()
