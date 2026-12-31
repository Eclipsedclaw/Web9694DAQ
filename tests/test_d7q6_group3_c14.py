"""C14 and the senior's run-end items (S6, S7, O3) of the full check of v1.0.41 (report 261230_web9694daq_check; the
user's card D7Q6, 2026-12-30: fix all), each test failing on the code before its fix.

C14 (option a, the lab manager): a run without the .dat file has testDAQ write its parts into the server's own folder
(state folder/display_only/RUN), and the server deletes each part once read. While no server ran nobody did, and the
state disk filled. Now the wrapper, which outlives the server, deletes the parts testDAQ has finished while no server
runs (none holds the state folder's lock): only in that folder, given at the run's start, only by the parts' names,
never the newest; a server that comes back says which parts it could not read, and the run goes on."""

import asyncio
import contextlib
import fcntl
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from xiaolab_daq_gui.core.daqconfig import save_config
from xiaolab_daq_gui.core.livestats import LiveStats
from xiaolab_daq_gui.core.rawstream import RawFollower
from xiaolab_daq_gui.core.testdaq_output import OutputParser
from xiaolab_daq_gui.web import runs as runs_module
from xiaolab_daq_gui.web import sequence as sequence_module
from xiaolab_daq_gui.web import station as station_module
from xiaolab_daq_gui.web import wrapper as wrapper_module
from xiaolab_daq_gui.web.station import default_config
from tests.test_d7q6_group3_run import TMP, station
from tests.test_web import write_dat


def folder(name):
    root = os.path.abspath(os.path.join(TMP, "d7q6_group3_c14", name))
    shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root)
    return root


def part(k):
    """testDAQ's name of a run's k-th part (testDAQ.cpp openFile)."""
    return f"run00000_file{k:04d}_20261231_1500{k:02d}.dat"


@contextlib.contextmanager
def server_lock(state):
    """The state folder's lock, as a running server holds it (Station._lock_state)."""
    fd = os.open(os.path.join(state, "server.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


# ---- C14 ----
class WrapperPartsTests(unittest.TestCase):
    def setUp(self):
        self.root = folder(self.id().rsplit(".", 1)[-1])
        self.state = os.path.join(self.root, "state")
        self.parts = os.path.join(self.state, "display_only", "20261231_150000")
        os.makedirs(self.parts)
        with server_lock(self.state):           # a server ran here once: its lock file is there
            pass

    def write(self, where, names):
        for name in names:
            with open(os.path.join(where, name), "wb") as f:
                f.write(b"part")

    def test_finished_parts_only(self):
        """No server runs: the parts testDAQ has finished go; the newest (it writes it), files not named as its
        parts and links stay, and so does what a link points to."""
        names = [part(k) for k in range(1, 5)]
        others = ["notes.txt", "run00000_file0009_x.dat", part(10) + ".part"]
        self.write(self.parts, names + others)
        data = os.path.join(self.root, "data")
        os.makedirs(data)
        self.write(data, ["kept.dat"])
        os.symlink(os.path.join(data, "kept.dat"), os.path.join(self.parts, part(0)))
        self.assertEqual(wrapper_module.drop_finished_parts(self.state, self.parts), names[:3])
        self.assertEqual(sorted(os.listdir(self.parts)), sorted([part(0), names[3]] + others))
        self.assertEqual(os.listdir(data), ["kept.dat"])

    def test_not_while_a_server_runs(self):
        """A server that runs holds the lock: it reads the parts and deletes them itself, the wrapper deletes none. A
        part gone already is no error."""
        names = [part(k) for k in range(4)]
        self.write(self.parts, names)
        with server_lock(self.state):
            self.assertEqual(wrapper_module.drop_finished_parts(self.state, self.parts), [])
        self.assertEqual(sorted(os.listdir(self.parts)), names)
        listed = wrapper_module.finished_parts(self.parts)
        os.remove(listed[0])                    # the server deleted it between the look and the deletion
        with mock.patch.object(wrapper_module, "finished_parts", return_value=listed):
            self.assertEqual(wrapper_module.drop_finished_parts(self.state, self.parts), names[1:3])
        self.assertEqual(os.listdir(self.parts), [names[3]])

    def test_only_in_its_own_folder(self):
        """Never in a folder that is not one of the server's own in display_only: a data folder, a link in
        display_only to a data folder, a folder deeper down."""
        data = os.path.join(self.root, "data", "run00042")
        deeper = os.path.join(self.parts, "deeper")
        link = os.path.join(self.state, "display_only", "link")
        for where in (data, deeper):
            os.makedirs(where)
            self.write(where, [part(k) for k in range(3)])
        os.symlink(data, link)
        for where in (data, deeper, link, os.path.join(self.state, "display_only")):
            self.assertEqual(wrapper_module.drop_finished_parts(self.state, where), [])
        self.assertEqual(sorted(os.listdir(data)), [part(k) for k in range(3)])
        self.assertEqual(sorted(os.listdir(deeper)), [part(k) for k in range(3)])

    def run_wrapper(self, options):
        """The wrapper (its parts looked at every 0.05 s) around a testDAQ that writes four parts one after the
        other; returns what it printed and the exit code it wrote."""
        script = ("import os, sys, time\n"
                  "for k in range(4):\n"
                  f"    with open(os.path.join({self.parts!r}, 'run00000_file%04d_20261231_1500%02d.dat' % (k, k)),"
                  " 'wb') as f:\n"
                  "        f.write(b'part')\n"
                  "    time.sleep(0.3)\n")
        exit_file = os.path.join(self.root, "testdaq.exit")
        out = io.StringIO()
        with mock.patch.object(wrapper_module, "CHECK_S", 0.05), mock.patch.object(wrapper_module.signal, "signal"), \
                contextlib.redirect_stdout(out):
            wrapper_module.main(["--pid-file", os.path.join(self.root, "testdaq.pid"), "--exit-file", exit_file]
                                + options + ["--", sys.executable, "-c", script])
        with open(exit_file) as f:
            return out.getvalue(), f.read().strip()

    def test_wrapper_while_no_server_runs(self):
        """A run without the .dat file: while testDAQ runs, the wrapper deletes each part it has finished and says so
        in the run's log; the newest stays. A run with the .dat file (no such options): every file stays."""
        printed, code = self.run_wrapper(["--state-dir", self.state, "--display-dir", self.parts])
        self.assertEqual((os.listdir(self.parts), code), ([part(3)], "0"))
        self.assertIn(f"no web server runs: deleted {part(0)}", printed)
        os.remove(os.path.join(self.parts, part(3)))
        printed, code = self.run_wrapper([])
        self.assertEqual((sorted(os.listdir(self.parts)), printed, code), ([part(k) for k in range(4)], "", "0"))


class ServerSideTests(unittest.TestCase):
    def fake_popen(self, cmd, **_):
        self.cmd = cmd
        return SimpleNamespace(pid=0, poll=lambda: None)

    def test_start_gives_its_own_folder(self):
        """The server gives the wrapper the run's folder in its state folder at the start, and only for a run without
        the .dat file."""
        root = folder("start")
        st = station(root)
        rm = runs_module.RunManager(st)
        st.cfg.global_config.writeRawFile = 0
        with mock.patch.object(runs_module.subprocess, "Popen", side_effect=self.fake_popen):
            run_dir = rm.start("oper1", display_only_ok=True)
        own = os.path.join(st.state_dir, "display_only", os.path.basename(run_dir))
        self.assertEqual(self.cmd[self.cmd.index("--") - 4:self.cmd.index("--")],
                         ["--state-dir", str(st.state_dir), "--display-dir", own])
        self.assertEqual(wrapper_module.own_display_dir(st.state_dir, own), own)
        rm.active.log_file.close()
        rm.active = None
        st.cfg.global_config.writeRawFile = 1
        with mock.patch.object(runs_module.subprocess, "Popen", side_effect=self.fake_popen):
            rm.start("oper1")
        self.assertFalse({"--state-dir", "--display-dir"} & set(self.cmd))
        rm.active.log_file.close()

    def test_server_back_after_parts_went(self):
        """The server is away while testDAQ writes five parts; the wrapper deletes the four it has finished. The server
        that comes back follows the run, reads the part still there, says which four it could not read (their
        waveforms are not in the counts) and the run goes on. While it runs, the wrapper deletes nothing more."""
        root = folder("back")
        st = station(root)
        name = "20261231_150000"
        run_dir, parts = os.path.join(root, "runs", name), os.path.join(st.state_dir, "display_only", name)
        os.makedirs(run_dir)
        os.makedirs(parts)
        cfg = st.cfg.copy()
        cfg.global_config.rawdataFileDir = parts
        save_config(cfg, os.path.join(run_dir, "testdaq.conf"))
        for k in range(5):
            write_dat(os.path.join(parts, part(k)), [(10010, 1000 * k + j, 0) for j in range(3)])
        with open(os.path.join(run_dir, "testdaq.log"), "w", encoding="utf-8") as f:
            f.write("".join(f"data file {os.path.join(parts, part(k))}\n" for k in range(5)))
        with open(os.path.join(st.state_dir, "current_run.json"), "w", encoding="utf-8") as f:
            json.dump({"run_dir": run_dir, "wrapper_pid": 0, "started": time.time() - 100, "display_dir": parts}, f)
        with server_lock(st.state_dir):         # the server ran, and is away now
            pass
        self.assertEqual(wrapper_module.drop_finished_parts(str(st.state_dir), parts), [part(k) for k in range(4)])

        rm = runs_module.RunManager(st)
        with server_lock(st.state_dir):         # the server is back
            rm.reattach()
            a = rm.active
            self.assertEqual(a.display_dir, parts)
            a.proc = SimpleNamespace(poll=lambda: None)     # the wrapper still runs
            rm._read_log(a)
            asyncio.run(rm._poll_data(a))
            self.assertEqual(a.stats.totals()["waveforms"], 3)
            self.assertEqual(a.problems, [f"4 part(s) of the data were deleted while this server was away, before it "
                                          f"read them ({part(0)} to {part(3)}): their waveforms are not in the counts"])
            self.assertEqual((rm.active, rm._ended(a), a.ending, a.stop_sent_at), (a, None, False, None))
            write_dat(os.path.join(parts, part(5)), [(10010, 5000, 0)])     # testDAQ opens the next part
            with open(os.path.join(run_dir, "testdaq.log"), "a", encoding="utf-8") as f:
                f.write(f"data file {os.path.join(parts, part(5))}\n")
            self.assertEqual(wrapper_module.drop_finished_parts(str(st.state_dir), parts), [])
            rm._read_log(a)
            asyncio.run(rm._poll_data(a))       # the server reads part 4 to its end and deletes it itself
            self.assertEqual((os.listdir(parts), a.stats.totals()["waveforms"], len(a.problems)), ([part(5)], 4, 1))
        for f in a.followers:
            f.close()
        a.log_file.close()


# ---- S6 ----
class DamagedFileReasonTests(unittest.TestCase):
    """S6 (the senior): a run with a damaged data file failed with the reason "... were not written (a full disk?)":
    _read_share counts such a file as read, so testDAQ's count was compared with what the live view could read before
    the damage. That such a run fails is right; the reason now names the damaged file."""

    def test_reason_names_the_file(self):
        d = folder("s6")
        dat = os.path.join(d, "run00007_file0000_20261230_120000.dat")
        write_dat(dat, [(10010 + k % 2, 1000 * k, 0) for k in range(6)])
        with open(dat, "ab") as f:
            f.write(b"\0" * 128)                # four records testDAQ wrote, damaged
        cfg = default_config()
        a = runs_module.Active(d, cfg, [], time.time(), "t", True, 0, OutputParser(cfg), LiveStats(cfg))
        a.followers = [RawFollower(dat, with_samples="newest")]
        for _, rec in runs_module.RunManager._poll_followers(a):
            a.stats.add(rec)
        a.followers[0].close()
        a.bytes_read, a.bytes_in_files, a.complete = runs_module.RunManager._read_share(a)
        for line in [f"data file {dat}", "t 3 s  bandwidth 0.01 MB/s  nEvtTot 10", "closing file ",
                     "daq run time 3 evtTime_max 2.5 sec "] + [f"ch {chid} rate 2 Hz  tmax 2.5 tbusy 0 sec "
                                                               for chid in (10010, 10011)]:
            a.parser.feed(line)
        self.assertEqual(runs_module.RunManager._missing_waveforms(a, a.parser.finish(0)),
                         f"{os.path.basename(dat)} is damaged (bad record header 0x00000000 at byte 192): testDAQ "
                         "counted 10 waveforms, the live view could read 6 of them")


# ---- S7 ----
class WrapperOfThisRunTests(unittest.TestCase):
    """S7 (the senior): Stop (_signal) and the end of a run (_ended) took any process with the wrapper's module name in
    its command line as the run's wrapper: another run's wrapper that got the old pid was sent Stop, and the run was
    not seen to end. Now only the process that names this run's testdaq.pid, as Kill looks for it (C15)."""

    def test_only_this_runs_wrapper(self):
        root = folder("s7")
        rm = runs_module.RunManager(station(root))
        cfg = default_config()
        sleep = [sys.executable, "-c", "import time; time.sleep(30)"]
        other = subprocess.Popen(sleep + ["xiaolab_daq_gui.web.wrapper", "--pid-file",
                                          os.path.join(root, "other_run", "testdaq.pid")])
        mine = subprocess.Popen(sleep + ["xiaolab_daq_gui.web.wrapper", "--pid-file", os.path.join(root, "testdaq.pid")])
        try:
            a = runs_module.Active(root, cfg, [], time.time() - 100, "t", False, other.pid, OutputParser(cfg),
                                   LiveStats(cfg))
            self.assertFalse(rm._signal(a, signal.SIGTERM))
            self.assertEqual(rm._ended(a), runs_module.UNKNOWN_EXIT)    # its wrapper has gone, testDAQ is not known
            time.sleep(0.2)
            self.assertIsNone(other.poll())                             # not sent Stop
            a.wrapper_pid = mine.pid
            self.assertTrue(rm._signal(a, 0))                           # 0: only whether it would be sent
            self.assertIsNone(rm._ended(a))
        finally:
            for p in (other, mine):
                p.kill()
                p.wait()


# ---- O3 ----
class SequenceHugeNumberTests(unittest.TestCase):
    """O3 (the senior): a whole number too large for a float in a sequence (9**400 runs) was a bare 500
    (OverflowError); now a clear 400 (ValueError), as the server's whole() since v1.0.118."""

    def test_clear_refusal(self):
        clean = sequence_module.SequenceManager.clean
        with self.assertRaisesRegex(ValueError, "^from 1 to"):
            clean({"kind": "repeat", "count": 9 ** 400, "duration_s": 5})
        with self.assertRaisesRegex(ValueError, "needs a run time from"):
            clean({"kind": "scan", "target": "threshold", "values": [100], "duration_s": -9 ** 400})
        self.assertEqual(clean({"kind": "repeat", "count": 3, "duration_s": "5"})["count"], 3)      # as before
        with self.assertRaisesRegex(ValueError, "count must be a whole number"):
            clean({"kind": "repeat", "count": 2.5, "duration_s": 5})


# ---- S9 ----
class StoppedSequenceRestartTests(unittest.TestCase):
    """S9 (the senior): a sequence stopped "after this run", whose run ended while no server ran: the server after the
    restart did not follow that run (it had its run.json), and the run stayed "running" in the sequence's record. Now
    its end comes from its run.json, as for a sequence that goes on; a run the server follows ends in run_ended."""

    def test_end_from_its_record(self):
        root = folder("s9")
        st = station(root)

        class Runs:
            active, last, started = None, None, []

            def start(self, user, **_):
                self.active = os.path.join(root, f"run{len(self.started) + 1}")
                self.started.append(self.active)
                return self.active
        st.runs = Runs()
        sequence_module.SequenceManager(st).start("oper1", {"kind": "repeat", "count": 3, "duration_s": 5})
        sequence_module.SequenceManager(st).stop("oper1")       # Stop after this run (a new manager: its record)
        run_dir, st.runs.active = st.runs.active, None          # the server stops; the run ends while none runs

        def phases():
            seq = sequence_module.SequenceManager(st)           # the server after the restart
            seq.resume()
            with open(st.state_dir / "sequence.json", encoding="utf-8") as f:
                saved = [r["phase"] for r in json.load(f)["runs"]]
            return seq.view()["state"], [r["phase"] for r in seq.view()["runs"]], saved
        self.assertEqual(phases(), ("stopped by oper1", ["running"], ["running"]))     # no record: not known
        os.makedirs(run_dir)
        with open(os.path.join(run_dir, "run.json"), "w", encoding="utf-8") as f:
            json.dump({"phase": "failed"}, f)
        st.runs.active = SimpleNamespace(run_dir=run_dir)       # a server that follows it: its end comes at its end
        self.assertEqual(phases(), ("stopped by oper1", ["running"], ["running"]))
        st.runs.active = None
        self.assertEqual(phases(), ("stopped by oper1", ["failed"], ["failed"]))
        self.assertEqual(len(st.runs.started), 1)               # and no run after it


if __name__ == "__main__":
    unittest.main()


# ---- reader 3, finding 1 (the senior's review, 2026-12-31) ----
class PartsLockHeldShortTests(unittest.TestCase):
    """The wrapper held the server's lock while it deleted all finished parts of one look (7.6 s for 68 small parts on
    a busy disk); a server that started meanwhile waited 4 s, gave up and named the pid in server.lock: the dead
    server's. Now one part per hold, the lock free at least 0.3 s between two, and the pid named only if it lives."""

    def setUp(self):
        self.root = folder(self.id().rsplit(".", 1)[-1])
        self.state = os.path.join(self.root, "state")
        self.parts = os.path.join(self.state, "display_only", "20261231_150000")
        os.makedirs(self.parts)
        self.lock = os.path.join(self.state, "server.lock")
        with server_lock(self.state):           # a server ran here once: its lock file is there
            pass

    def lock_now(self):
        """'held' or 'free': the server's lock, as a server that starts finds it."""
        fd = os.open(self.lock, os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return "free"
        except BlockingIOError:
            return "held"
        finally:
            os.close(fd)

    def test_one_part_per_hold(self):
        """4 parts, 3 finished: each deleted while the lock is held, the lock free 0.15 s after each, and at least
        0.3 s between two deletions."""
        names = [part(k) for k in range(4)]
        for name in names:
            with open(os.path.join(self.parts, name), "wb") as f:
                f.write(b"part")
        unlink, seen, after, probes = os.unlink, [], [], []

        def spy(path, *args, **kwargs):
            if os.path.dirname(path) == self.parts:
                seen.append((time.monotonic(), self.lock_now()))
                probes.append(threading.Timer(0.15, lambda: after.append(self.lock_now())))
                probes[-1].start()
            return unlink(path, *args, **kwargs)
        with mock.patch.object(wrapper_module.os, "unlink", spy):
            gone = wrapper_module.drop_finished_parts(self.state, self.parts)
        for probe in probes:
            probe.join()
        self.assertEqual(gone, names[:3])
        self.assertEqual([lock for _, lock in seen], ["held"] * 3)
        self.assertEqual(after, ["free"] * 3)
        self.assertTrue(all(b - a >= 0.3 for (a, _), (b, _) in zip(seen, seen[1:])), seen)

    def test_pid_named_only_if_it_lives(self):
        """A server that cannot get the lock names the pid in server.lock only if that process lives: 999999999 is
        above any pid Linux gives, this test's own pid lives."""
        self.addCleanup(setattr, station_module, "LOCK_WAIT_S", station_module.LOCK_WAIT_S)
        station_module.LOCK_WAIT_S = 0.3
        for pid, named in (("999999999", False), (str(os.getpid()), True)):
            with open(self.lock, "w") as f:
                f.write(pid + "\n")
            me = SimpleNamespace(state_dir=Path(self.state), activity=lambda *a: None, _lock_fd=None)
            with server_lock(self.state):       # held by another (here this test, as the wrapper would)
                with self.assertRaises(station_module.StateFolderBusy) as caught:
                    asyncio.run(station_module.Station._lock_state(me))
            self.assertEqual("(pid " in str(caught.exception), named, str(caught.exception))
            self.assertEqual(f"(pid {pid})" in str(caught.exception), named)
