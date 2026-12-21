"""When the usual port is taken, the new one stays out of the range that outgoing connections get."""
import socket
import unittest

from wingsdesk.sharing.lan import free


class Port(unittest.TestCase):
    def test_next_free_port_of_the_fixed_range(self):
        first, port = free("127.0.0.1", 18311)
        self.addCleanup(first.close)
        second, other = free("127.0.0.1", 18311)
        self.addCleanup(second.close)
        self.assertTrue(18311 < port < other < 18371, (port, other))

    def test_any_port_when_all_are_taken(self):
        held = []
        self.addCleanup(lambda: [s.close() for s in held])
        for port in range(18401, 18460):
            s = socket.socket()
            held.append(s)
            try:
                s.bind(("127.0.0.1", port))
                s.listen()
            except OSError:
                pass  # somebody else has it, also fine
        sock, port = free("127.0.0.1", 18400)
        held.append(sock)
        self.assertFalse(18400 <= port < 18460, port)


if __name__ == "__main__":
    unittest.main()
