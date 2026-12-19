"""The channel's port can be busy for a moment when the host starts again. Members must not wait long for that."""
import socket
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing

from tests.sharing_server import Server, free_port
from wingsdesk.sharing import network


class PortReopens(unittest.TestCase):
    def test_a_port_that_was_busy_for_a_moment(self):
        with tempfile.TemporaryDirectory() as folder:
            s = Server(folder + "/app")
            try:
                s.api("POST", "/api/sharing/one/invites", {"uses": 2})
                s.stop()
                ip, port = network.interfaces()[0], free_port()  # Its own port: other tests use the usual one.
                with closing(sqlite3.connect(s.data / "channel-sharing.sqlite3")) as db, db:
                    db.execute("UPDATE lan_listener SET port=?", (port,))
                other = socket.socket()
                other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                other.bind((ip, port))
                other.listen()
                s.start()
                time.sleep(.5)
                other.close()
                began = time.monotonic()
                while time.monotonic() - began < 12:
                    try:
                        socket.create_connection((ip, port), 1).close()
                        break
                    except OSError:
                        time.sleep(.02)
                self.assertLess(time.monotonic() - began, 2)
            finally:
                s.stop()


if __name__ == "__main__":
    unittest.main()
