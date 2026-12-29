import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException

from wingsdesk.server.changes import ChangesError
from wingsdesk.server.workspace_errors import public_error


class WorkspaceErrors(unittest.TestCase):
    def test_status_and_message(self):
        for code in (403, 429, 503):
            for error in (HTTPException(code, "Try later"), ChangesError(code, "Try later")):
                self.assertEqual(public_error(error), (code, "Try later"))

    def test_unknown_failure_is_private(self):
        with self.assertLogs("wingsdesk.server.workspace_errors") as logs:
            try:
                raise RuntimeError("/private/file")
            except RuntimeError as error:
                self.assertEqual(public_error(error), (409, "The other app could not do this."))
        self.assertIn("Traceback", logs.output[0])

    def test_database_busy(self):
        from contextlib import closing
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "data"
            with closing(sqlite3.connect(db)) as one, closing(sqlite3.connect(db, timeout=0)) as two:
                one.execute("BEGIN EXCLUSIVE")
                with self.assertRaises(sqlite3.OperationalError) as raised:
                    two.execute("BEGIN IMMEDIATE")
                code, message = public_error(raised.exception)
                self.assertEqual(code, 503)
                self.assertIn("busy", message)
