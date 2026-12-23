"""Room for 300+ members on the guest listener (suraj #4056): two long polls each, open files, one address not too many."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

from wingsdesk.sharing import lan

ROOT = Path(__file__).resolve().parents[1]


class Capacity(unittest.TestCase):
    def test_room_for_a_thousand_members(self):
        self.assertGreaterEqual(lan.CONNECTIONS, 2 * 1000 + 256)  # /sync and /quick of each, and their sending

    @unittest.skipUnless(os.name == "posix", "open-file limits")
    def test_open_file_limit_is_raised_and_never_lowered(self):
        code = ("import resource; from wingsdesk.sharing import lan; hard = resource.getrlimit(resource.RLIMIT_NOFILE)[1];"
                "resource.setrlimit(resource.RLIMIT_NOFILE, (512, hard)); got = lan.room_for_connections();"
                "now = resource.getrlimit(resource.RLIMIT_NOFILE)[0];"
                "want = lan.CONNECTIONS + 512 if hard == resource.RLIM_INFINITY else min(lan.CONNECTIONS + 512, hard);"
                "assert now == got == want, (now, got, want);"
                "resource.setrlimit(resource.RLIMIT_NOFILE, (want + 1000 if hard == resource.RLIM_INFINITY else hard, hard));"
                "before = resource.getrlimit(resource.RLIMIT_NOFILE)[0]; lan.room_for_connections();"
                "assert resource.getrlimit(resource.RLIMIT_NOFILE)[0] == before")
        subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True, env=dict(os.environ, PYTHONPATH=os.pathsep.join(
            [str(ROOT), os.environ.get("PYTHONPATH", "")])))

    def test_per_address_cap_stays_and_can_be_set_for_tests(self):
        code = "from wingsdesk.sharing import lan; print(lan.PER_ADDRESS)"
        run = lambda env: subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True,
                                         env=dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT), os.environ.get("PYTHONPATH", "")]), **env)).stdout.strip()
        self.assertEqual(run({"WINGSDESK_LAN_PER_ADDRESS": ""}), "256")
        self.assertEqual(run({"WINGSDESK_LAN_PER_ADDRESS": "1200"}), "1200")


if __name__ == "__main__":
    unittest.main()
