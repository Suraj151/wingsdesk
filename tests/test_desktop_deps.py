"""desktop_deps: discovery with a minimal PATH, verified installs, no unverified code."""
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wingsdesk.desktop import deps as dd  # noqa: E402


def script(path: Path, body: str = "exit 0") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


@unittest.skipIf(os.name == "nt", "POSIX discovery")
class Discovery(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="deps-home-"))
        self.tools = Path(tempfile.mkdtemp(prefix="deps-tools-"))
        p = mock.patch.object(dd, "TOOLS", self.tools)
        p.start(); self.addCleanup(p.stop)
        e = mock.patch.dict(os.environ, {"PATH": "/nonexistent"})
        e.start(); self.addCleanup(e.stop)
        # keep real system folders out of the search so results are deterministic
        s = mock.patch.object(dd, "search_dirs", lambda home=None, _o=dd.search_dirs:
                              [d for d in _o(home) if str(d).startswith((str(self.home), str(self.tools)))])
        s.start(); self.addCleanup(s.stop)

    def test_finds_cli_in_local_bin_without_path(self):
        script(self.home / ".local/bin/claude")
        self.assertEqual(dd.find("claude", home=self.home), str(self.home / ".local/bin/claude"))

    def test_broken_wrapper_is_not_found(self):
        script(self.home / ".local/bin/codex", "exit 127")
        self.assertIsNone(dd.find("codex", home=self.home))

    def test_own_tools_take_priority(self):
        script(self.home / ".local/bin/tmux")
        script(self.tools / "bin/tmux")
        self.assertEqual(dd.find("tmux", home=self.home), str(self.tools / "bin/tmux"))

    def test_vscode_bundled_codex_newest_wins(self):
        for v in ("26.1.2", "26.10.0", "26.9.9"):
            script(self.home / f".vscode/extensions/openai.chatgpt-{v}/bin/linux-x86_64/codex")
        self.assertIn("openai.chatgpt-26.10.0", dd.find("codex", home=self.home))

    def test_detect_has_all_names(self):
        out = dd.detect(home=self.home)
        self.assertEqual(set(out), set(dd.NAMES))
        self.assertTrue(all(v is None for v in out.values()))

    def test_non_executable_is_ignored(self):
        p = self.home / ".local/bin/claude"
        script(p); p.chmod(stat.S_IRUSR | stat.S_IWUSR)
        self.assertIsNone(dd.find("claude", home=self.home))


def codex_release(data: bytes, digest: str | None):
    name = f"codex-{dd._target()}.tar.gz"
    asset = {"name": name, "browser_download_url": "https://example.invalid/" + name}
    if digest is not None:
        asset["digest"] = digest
    return {"tag_name": "rust-v9.9.9", "assets": [asset]}


def codex_tar() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        body = b"#!/bin/sh\necho codex 9.9.9\n"
        info = tarfile.TarInfo(f"codex-{dd._target()}"); info.size = len(body); info.mode = 0o755
        t.addfile(info, io.BytesIO(body))
    return buf.getvalue()


@unittest.skipIf(os.name == "nt", "POSIX archive")
class CodexInstall(unittest.TestCase):
    def setUp(self):
        self.tools = Path(tempfile.mkdtemp(prefix="deps-tools-"))
        p = mock.patch.object(dd, "TOOLS", self.tools)
        p.start(); self.addCleanup(p.stop)

    def fetcher(self, release, data):
        def fetch(url, accept=None):
            return json.dumps(release).encode() if url == dd.CODEX_RELEASE_API else data
        return fetch

    def test_verified_install_writes_working_wrapper(self):
        data = codex_tar()
        rel = codex_release(data, "sha256:" + hashlib.sha256(data).hexdigest())
        steps = []
        path = dd.install_codex(steps.append, fetch=self.fetcher(rel, data))
        self.assertEqual(path, self.tools / "bin/codex")
        self.assertTrue(dd.works(path, "codex"))
        self.assertTrue(any("Downloading Codex" in s for s in steps))

    def test_checksum_mismatch_installs_nothing(self):
        data = codex_tar()
        rel = codex_release(data, "sha256:" + "0" * 64)
        with self.assertRaisesRegex(dd.DepError, "checksum"):
            dd.install_codex(lambda s: None, fetch=self.fetcher(rel, data))
        self.assertFalse((self.tools / "bin/codex").exists())

    def test_missing_digest_refuses(self):
        data = codex_tar()
        with self.assertRaisesRegex(dd.DepError, "unverified"):
            dd.install_codex(lambda s: None, fetch=self.fetcher(codex_release(data, None), data))

    def test_unsafe_archive_rejected(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            info = tarfile.TarInfo("../../escape"); info.size = 1
            t.addfile(info, io.BytesIO(b"x"))
        data = buf.getvalue()
        rel = codex_release(data, "sha256:" + hashlib.sha256(data).hexdigest())
        with self.assertRaises(Exception):
            dd.install_codex(lambda s: None, fetch=self.fetcher(rel, data))
        self.assertFalse((self.tools.parent / "escape").exists())


class Misc(unittest.TestCase):
    def test_refuses_plain_http(self):
        with self.assertRaisesRegex(dd.DepError, "non-HTTPS"):
            dd._fetch("http://example.invalid/x")

    def test_unknown_name_rejected(self):
        with self.assertRaises(dd.DepError):
            dd.install("rm")

    def test_install_reuses_existing(self):
        with mock.patch.object(dd, "find", return_value="/x/claude"):
            msgs = []
            self.assertEqual(dd.install("claude", msgs.append), "/x/claude")
            self.assertIn("already installed", msgs[0])

    @unittest.skipIf(os.name == "nt", "POSIX")
    def test_claude_installer_failure_is_reported(self):
        fail = subprocess.CompletedProcess([], 1, "", "network down\n")
        with self.assertRaisesRegex(dd.DepError, "network down"):
            dd.install_claude(lambda s: None, fetch=lambda u, a=None: b"exit 1",
                              run=lambda *a, **k: fail)

    @unittest.skipIf(os.name == "nt", "POSIX")
    def test_tmux_without_apt_gives_exact_command(self):
        with mock.patch.object(dd.sys, "platform", "linux"), \
             mock.patch.object(dd.shutil, "which", return_value=None):
            with self.assertRaisesRegex(dd.DepError, "dnf install tmux"):
                dd.install_tmux(lambda s: None)



class HttpsRedirectTests(unittest.TestCase):
    def test_redirect_to_http_is_refused(self):
        h = dd._HttpsOnlyRedirects()
        req = dd.urllib.request.Request("https://example.invalid/a")
        with self.assertRaises(dd.DepError):
            h.redirect_request(req, None, 302, "Found", {}, "http://example.invalid/b")

    def test_redirect_to_https_is_followed(self):
        h = dd._HttpsOnlyRedirects()
        req = dd.urllib.request.Request("https://example.invalid/a")
        self.assertEqual(h.redirect_request(req, None, 302, "Found", {}, "https://cdn.invalid/b").full_url,
                         "https://cdn.invalid/b")

if __name__ == "__main__":
    unittest.main()
