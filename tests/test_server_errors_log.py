"""What goes wrong in the server is kept in a small private file, because the window starts it without a terminal."""
import logging
import tempfile
import unittest
from pathlib import Path


class ErrorLog(unittest.TestCase):
    def test_errors_of_the_server_are_kept_small_and_private(self):
        import run
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "data"
        root = logging.getLogger()
        before = list(root.handlers)
        try:
            run._keep_errors(folder)
            log = logging.getLogger("wingsdesk.test")
            log.propagate = True
            for i in range(1300):
                log.error("%04d %s", i, "x" * 1000)
            log.warning("no error")
        finally:
            for handler in [h for h in root.handlers if h not in before]:
                root.removeHandler(handler)
                handler.close()
        files = sorted(folder.iterdir())
        self.assertEqual([f.name for f in files], ["server-errors.log", "server-errors.log.1"])
        self.assertTrue(all(f.stat().st_size <= 500_000 for f in files))
        text = files[0].read_text()
        self.assertIn("1299 xxx", text)
        self.assertNotIn("no error", text)
        self.assertEqual(files[0].stat().st_mode & 0o077, 0)


if __name__ == "__main__":
    unittest.main()
