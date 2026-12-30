"""The fixes of the run's group from the full check of v1.0.41 (report 261230_web9694daq_check; the user's card D7Q6,
2026-12-30: fix all), each test failing on the code before its fix. The IDs are the report's items (1.x: can lose
data, 2.x: can stop the page or the server) and the reviewers' findings (A1, C2, ...)."""

import os
import shutil
import subprocess
import sys
import unittest

from xiaolab_daq_gui.core import system

TMP = os.environ.get("XIAOLAB_DAQ_TEST_TMP", os.path.join(os.path.dirname(__file__), "..", ".test_tmp"))


def folder(name):
    root = os.path.abspath(os.path.join(TMP, "d7q6_runs", name))
    shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root)
    return root


class RenamedTestdaqTests(unittest.TestCase):
    """1.5 (A1): other testDAQs were looked for by the exact program name "testDAQ"; the renamed test builds on the
    DAQ computer (testDAQ_reclimit, testDAQ_585a6c6f, testDAQ.before_*) were not seen, so the page or a sequence
    could start a second testDAQ on the same cards. Stand-ins: copies of sleep (never named testDAQ itself: the
    installed server would wait for them)."""

    def test_renamed_copies_are_seen(self):
        d = folder("renamed")
        sleep = shutil.which("sleep")
        procs = []

        def start(name, argv0=None, *args):
            exe = os.path.join(d, name)
            shutil.copy(sleep, exe)
            procs.append(subprocess.Popen([argv0 or exe, "60", *args], executable=exe))
            return procs[-1].pid
        try:
            seen = [start("testDAQ_d7q6"),
                    start("testDAQ.before_d7q6_capacity_fix"),     # longer than the kernel's 15-character name
                    start("testDAQ_d7q6_argv", "daq_d7q6")]        # started under another argv[0]: its file counts
            procs.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "testDAQ"]))
            not_seen = [procs[-1].pid,                              # testDAQ as an argument
                        start("my_testDAQ_d7q6")]                   # only contains the name
            found = {pid for pid, _ in system.running_programs()}
            self.assertEqual([pid in found for pid in seen], [True, True, True])
            self.assertEqual([pid in found for pid in not_seen], [False, False])
            commands = dict(system.running_programs())
            self.assertTrue(commands[seen[1]].startswith(os.path.join(d, "testDAQ.before_d7q6_capacity_fix")))
        finally:
            for p in procs:                     # only the stand-ins this test started
                p.kill()
                p.wait()


if __name__ == "__main__":
    unittest.main()
