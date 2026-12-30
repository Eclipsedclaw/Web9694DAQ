"""The fixes of the run and its records from group 3 of the full check of v1.0.41 (report 261230_web9694daq_check,
section 3; the user's card D7Q6, 2026-12-30: fix all), each test failing on the code before its fix. The IDs are the
reviewers' findings (A: the data path, B: configuration, C: the run's life, D: the server)."""

import errno
import json
import os
import shutil
import subprocess
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from xiaolab_daq_gui.core.daqconfig import check_config
from xiaolab_daq_gui.core.livestats import LiveStats
from xiaolab_daq_gui.core.rawstream import RawFollower, Record, StreamError
from xiaolab_daq_gui.core.testdaq_output import OutputParser
from xiaolab_daq_gui.web import runs as runs_module
from xiaolab_daq_gui.web import sequence as sequence_module
from xiaolab_daq_gui.web.settings import ServerSettings
from xiaolab_daq_gui.web.station import default_config
from tests.test_d7q6_page import PAGE_STUBS, PageScriptCase
from tests.test_web import write_dat

TMP = os.environ.get("XIAOLAB_DAQ_TEST_TMP", os.path.join(os.path.dirname(__file__), "..", ".test_tmp"))


def folder(name):
    root = os.path.abspath(os.path.join(TMP, "d7q6_group3_run", name))
    shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root)
    return root


def station(root, **settings):
    """A stand-in for the server's station: what RunManager and SequenceManager use of it (no server, no testDAQ)."""
    values = dict(runs_dir=os.path.join(root, "runs"), use_simulator=True, finish_read_s=1)
    values.update(settings)
    st = SimpleNamespace(settings=ServerSettings(**values), state_dir=Path(root) / "state", cfg=default_config(),
                         cfg_base=lambda: None, run_note="", log=[], messages=[], sequence=None,
                         converter=SimpleNamespace(left=lambda: 0))
    st.activity = lambda user, action, detail="": st.log.append((user, action, detail))
    st.publish = st.messages.append
    st.set_note = lambda note, user: setattr(st, "run_note", note)
    os.makedirs(st.state_dir)
    return st


def make_run(rm, root, name, lines, records=0, **fields):
    """A run of RunManager rm whose testDAQ printed lines (after a data file of `records` waveforms, if any), begun
    and read as the server does it; no testDAQ runs: its end is given to rm._finish."""
    cfg = default_config()
    cfg.global_config.rawdataFileDir, cfg.global_config.daqruntime = os.path.join(root, "raw"), 1800
    run_dir = os.path.join(root, "runs", name)
    os.makedirs(run_dir)
    lines = list(lines)
    if records:
        os.makedirs(cfg.global_config.rawdataFileDir, exist_ok=True)
        dat = os.path.join(cfg.global_config.rawdataFileDir, "run00470_file0000_20261231_050000.dat")
        write_dat(dat, [(10010, 1000 + k, 0) for k in range(records)])
        lines.insert(0, f"data file {dat}")
    with open(os.path.join(run_dir, "testdaq.log"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    a = runs_module.Active(run_dir, cfg, ["testDAQ"], time.time() - 208, "operator", False, 0, OutputParser(cfg),
                           LiveStats(cfg), **fields)
    rm._begin(a)
    rm._read_log(a)
    return a


def run_json(a):
    with open(a.path("run.json"), encoding="utf-8") as f:
        return json.load(f)


# testDAQ's lines up to the run of two boards (testDAQ.cpp; board 2 with pulse_lim in its group)
HEAD = ["Reading configuration from: /x/testdaq.conf", "Found 2 boards in configuration.",
        "runNum 473 (from the configuration)", "lib ver = daqlibfortrigchain_20261021", "expected fwdate=2026/10/21",
        "setting para", "192.168.63.19 is board Master ", "configuring para", " my_ad9694[j].getStatus = 2",
        "setting para", "configuring para", " my_ad9694[j].getStatus = 2"]
RUN = ["brd 192.168.59.19 running =1", "brd 192.168.63.19 running =1",
       "run started due to first ext trigger within 0.000123 sec", "trgmode 0",
       "data file /raw/run00473/dat/run00473_file0000_20261230_120000.dat",
       "FPGA ver=0x3004 (0x3003 for FW1, 0x3004 for FW2)",
       "multi-thread reading: 2 board threads and a writer thread", "t 2 s  bandwidth 95.3 MB/s  nEvtTot 12345",
       "warning: writing is slower than reading: 812.3 MB wait to be written, the board threads wait for room"]
END = ["t 23 s  bandwidth 93.1 MB/s  nEvtTot 99999", "daq run time 23 evtTime_max 22.98 sec "]


def parse(lines, code=None):
    cfg = default_config()
    cfg.boards = cfg.boards[:2]
    p = OutputParser(cfg)
    for line in lines:
        p.feed(line)
    return p.state if code is None else p.finish(code)


# ---- A2 ----
class DamagedReadTests(unittest.TestCase):
    """A2: a record header that is not one dropped every good record read with it (up to 64 MB a read), and the run's
    count was that much too low. Now the records before the damage are counted, as every other reader of the file
    (index_headers, raw2root_new) counts them, and the damage is said once."""

    def test_good_records_before_the_damage(self):
        d = folder("a2")
        path = os.path.join(d, "run00001_file0000_20261231_050000.dat")
        write_dat(path, [(10010 + k % 2, 1000 * k, 0) for k in range(6)])
        with open(path, "ab") as f:
            f.write(b"\0" * 24)                         # in the same read as the six
        cfg = default_config()
        a = runs_module.Active(d, cfg, [], time.time(), "t", True, 0, OutputParser(cfg), LiveStats(cfg))
        a.followers = [RawFollower(path, with_samples="newest")]
        got = runs_module.RunManager._poll_followers(a)
        self.assertEqual([r.ttt for _, r in got], [1000 * k for k in range(6)])
        self.assertEqual([r.samples is not None for _, r in got], [False] * 4 + [True] * 2)  # each channel's newest
        self.assertTrue(a.followers[0].damaged)
        self.assertEqual(len(a.problems), 1)
        self.assertIn("is damaged (bad record header 0x00000000 at byte 192)", a.problems[0])
        self.assertEqual(runs_module.RunManager._poll_followers(a), [])      # not read further
        with self.assertRaises(StreamError) as caught:                    # a follower still says it
            RawFollower(path).poll()
        self.assertEqual((str(caught.exception), len(caught.exception.records)),
                         ("bad record header 0x00000000 at byte 192", 6))


# ---- A3 ----
class FatalLinesTests(unittest.TestCase):
    """A3: testDAQ's errors that end a run ("cannot open data file", "wrong eventSize") were kept only while the boards
    were set up; a run that ended so showed only "testDAQ ended with exit code 1"."""

    def test_reason_kept(self):
        full = "error: cannot open data file /raw/run00473/dat/run00473_file0001_20261230_120022.dat: No space left on device"
        s = parse(HEAD + RUN + ["closing file ", "data file /raw/run00473/dat/run00473_file0001_20261230_120022.dat",
                                full] + END, 1)
        self.assertEqual((s.phase, s.errors), ("failed", [full]))         # the warning is no error
        wrong = "wrong eventSize !1048000 1048576 (board index 1)"
        s = parse(HEAD + RUN + [wrong] + END, 1)
        self.assertEqual(s.errors, [wrong])
        s = parse(HEAD + RUN + END, 1)                                    # no reason printed: the exit code
        self.assertEqual(s.errors, ["testDAQ ended with exit code 1"])


# ---- A4 ----
class GluedDataFileLineTests(unittest.TestCase):
    """A4: with debugLevel 4 and more and one reading thread per board, the board library's own output (not under
    testDAQ's lock) can come between testDAQ's "data file" line and its line end; the whole rest of the line was taken
    as the file's name, and that part was never followed."""

    def test_name_ends_with_its_dat(self):
        name = "/raw/run00473/dat/run00473_file0002_20261230_120044.dat"
        lines = [f"data file {name}65536 bytes received from board ",            # the library's text after it
                 "data file /HDD/x.data/raw/run00001_file0000_20261231_050000.dat",  # ".dat" in a folder's name
                 "data file /x/run00008_file0000_a.dat  ",                         # blanks at the end
                 "data file ./raw/notes"]                                          # no .dat: as before, all of it
        self.assertEqual(parse(lines).data_files, [name, "/HDD/x.data/raw/run00001_file0000_20261231_050000.dat",
                                                   "/x/run00008_file0000_a.dat", "./raw/notes"])


# ---- A5 ----
class ReadBackFailedTests(unittest.TestCase):
    """A5: testDAQ's read-back check of the record limit (since v1.0.41) can fail on a card; the run does not start,
    but the card still showed "configured"."""

    def test_card_shows_the_failure(self):
        fail = ["board 2 pulse_lim (reg 0x03), try 3: 32500 -> 1200  (expected 32500 -> 1200)",
                "  ch0_threshold (reg 0x6): 100 -> 101  (.conf 100)  DIFFERENT",
                "  use_dynamicBase (reg 0x0f): 1 -> 1  (expected 1 = moving baseline on)",
                "read-back check FAILED in 3 tries, run not started"]
        s = parse(HEAD + fail, 1)
        self.assertEqual([(b.brdID, b.state) for b in s.boards], [(1, "configured"), (2, "error")])
        self.assertEqual(s.boards[1].message, "read-back check FAILED in 3 tries, run not started")
        self.assertEqual(s.errors, ["read-back check FAILED in 3 tries, run not started"])


# ---- A6 ----
class SelfTriggerCountTests(unittest.TestCase):
    """A6: in self-trigger mode a card's triggers are the distinct trigger times of its channels; a time was known
    again only among the newest 4, so records of two channels at the same tick that came further apart (one channel's
    block, then the other's) counted one trigger twice."""

    def test_same_tick_far_apart(self):
        cfg = default_config()
        cfg.global_config.trigmode = 0
        stats = LiveStats(cfg)
        for chid in (10080, 10081):                     # board 8: ten records of channel 0, then channel 1's
            for k in range(10):
                self.assertIsNone(stats.add(Record(chid, 1000 * k, 0, cfg.window_samples, 0xB1, 0)))
        self.assertEqual((stats.boards[8].triggers, stats.totals()["missing"]), (10, 0))
        stats.add(Record(10082, 10_000, 0, cfg.window_samples, 0xB1, 0))
        self.assertEqual(stats.boards[8].triggers, 11)


# ---- A8 + B9 ----
class RecordLimitWindowTests(unittest.TestCase):
    """A8, B9: a board's record limit (pulse_lim) was not compared with the window: one that ends every record before
    the window's end makes every record of that board "short", and the Check was silent."""

    def test_limit_below_the_window(self):
        cfg = default_config()
        g = cfg.global_config
        g.pulse_pre, g.pulse_post = 100, 1100           # a window of 2402 samples
        cfg.boards[7].pulse_lim = 1200                  # records end after 2390 samples (lab runs from 473 on)
        warned = [p for p in check_config(cfg, check_paths=False) if p.where == "board 8.pulse_lim"]
        self.assertEqual([p.level for p in warned], ["warning"])
        self.assertIn("2390 samples", warned[0].message)
        self.assertIn("2402", warned[0].message)
        cfg.boards[7].pulse_lim = 2000                  # 3990 samples: the window fits
        self.assertEqual([p for p in check_config(cfg, check_paths=False) if p.where.endswith(".pulse_lim")], [])
        g.pulse_pre, g.pulse_post, cfg.boards[7].pulse_lim = 20, 50, 1200      # the lab's settings
        self.assertEqual([p for p in check_config(cfg, check_paths=False) if p.where.endswith(".pulse_lim")], [])


# ---- C5 ----
class StopAfterThisRunTests(unittest.TestCase):
    """C5: after "Stop after this run" the sequence was no longer going when its run ended, and that run stayed
    "running" in the sequence's record: the page counted one finished run too few."""

    def test_last_run_recorded(self):
        root = folder("c5")
        st = station(root)

        class Runs:
            active, last, started = None, None, []

            def start(self, user, cfg=None, note_suffix="", extra=None, simulator=None, simulator_options=None,
                      from_sequence=False, display_only_ok=False):
                self.active = os.path.join(root, f"run{len(self.started) + 1}")
                self.started.append(self.active)
                return self.active

            def stop(self, user):
                pass
        st.runs = Runs()
        seq = sequence_module.SequenceManager(st)
        seq.start("oper1", {"kind": "repeat", "count": 3, "duration_s": 5})
        seq.stop("oper1", now=False)                    # Stop after this run
        run_dir, st.runs.active = st.runs.active, None
        seq.run_ended(run_dir, "finished")
        self.assertEqual((seq.view()["state"], [r["phase"] for r in seq.view()["runs"]]),
                         ("stopped by oper1", ["finished"]))
        with open(st.state_dir / "sequence.json", encoding="utf-8") as f:
            self.assertEqual([r["phase"] for r in json.load(f)["runs"]], ["finished"])
        self.assertEqual(len(st.runs.started), 1)        # and no run after it
        seq.run_ended(run_dir, "failed")                 # said once
        self.assertEqual([r["phase"] for r in seq.view()["runs"]], ["finished"])


# ---- C6 ----
class KilledRunErrorsTests(unittest.IsolatedAsyncioTestCase):
    """C6: a run ended by a signal (Kill) or whose end no server saw also got "testDAQ ended with exit code 1", which
    contradicts the reason given next to it."""

    async def test_one_reason(self):
        root = folder("c6")
        rm = runs_module.RunManager(station(root))
        a = make_run(rm, root, "killed", ["t 20 s  bandwidth 1.0 MB/s  nEvtTot 10"], killed_by="operator")
        await rm._finish(a, -9)
        self.assertEqual((run_json(a)["exit_code"], run_json(a)["errors"]), (-9, ["testDAQ was ended by signal 9 (Kill)"]))
        a = make_run(rm, root, "unknown", ["t 20 s  bandwidth 1.0 MB/s  nEvtTot 10"])
        await rm._finish(a, runs_module.UNKNOWN_EXIT)
        self.assertEqual((run_json(a)["exit_code"], run_json(a)["errors"]),
                         (None, ["the run ended while the web server was not watching; testDAQ's exit code is unknown"]))
        a = make_run(rm, root, "failed", ["t 20 s  bandwidth 1.0 MB/s  nEvtTot 10"])
        await rm._finish(a, 1)                          # an exit code without a reason printed: as before
        self.assertEqual(run_json(a)["errors"], ["testDAQ ended with exit code 1"])


# ---- C9 ----
class StoppedRunRecordTests(unittest.IsolatedAsyncioTestCase):
    """C9: a stopped run's end line in NAME.conf did not say it was stopped (daqruntime 1800 next to 208 s); run.json's
    "ended" was when the live view's reading ended (up to finish_read_s later), and testDAQ's run time was not kept."""

    async def test_stopped_run(self):
        root = folder("c9")
        rm = runs_module.RunManager(station(root))
        a = make_run(rm, root, "stopped", ["t 2 s  bandwidth 1.0 MB/s  nEvtTot 4", "stop requested at t 205 s, ending "
                                           "the run", "t 205 s  bandwidth 1.0 MB/s  nEvtTot 10", "closing file ",
                                           "daq run time 205 evtTime_max 204.9 sec "], records=10)
        a.stop_sent_at, a.stopped_by = time.time() - 40, "operator"
        with open(a.path("testdaq.exit"), "w") as f:     # the wrapper wrote it when testDAQ ended,
            f.write("0\n")
        ended = time.time() - 30                         # 30 s before the end of the reading
        os.utime(a.path("testdaq.exit"), (ended, ended))
        await rm._finish(a, 0)
        s = run_json(a)
        self.assertEqual((s["phase"], s["ended"], s.get("run_time_s")),
                         ("finished", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ended)), 205))
        with open(s["config_files"][0], encoding="utf-8") as f:
            self.assertIn(f"# ended {s['ended']}: finished, stopped by operator after 205 s of 1800 s, 10 waveforms in "
                          "the run's data files", f.read())
        a = make_run(rm, root, "whole", ["t 1800 s  bandwidth 1.0 MB/s  nEvtTot 0", "daq run time 1800 evtTime_max 0 "
                                         "sec "])          # a run of its whole run time: its line as before
        await rm._finish(a, 0)
        self.assertEqual(run_json(a)["run_time_s"], 1800)


# ---- C10 ----
class LastDataReadTests(unittest.IsolatedAsyncioTestCase):
    """C10: while the last data of an ended run were read (up to finish_read_s), the page still showed "Running" with
    Stop, and Stop answered "testDAQ has ended already"."""

    async def test_ending_run(self):
        root = folder("c10")
        st = station(root)
        rm = runs_module.RunManager(st)
        a = make_run(rm, root, "ending", ["t 20 s  bandwidth 1.0 MB/s  nEvtTot 10"])
        seen = []

        async def reading(run, rounds=1, until=None):   # while the last data are read
            snap = rm.snapshot()
            try:
                rm.stop("oper2")
                answer = "ok"
            except runs_module.RunError as err:
                answer = str(err)
            seen.append((snap["active"], snap["phase"], answer))
            return False
        rm._poll_data = reading
        await rm._finish(a, 0)
        self.assertEqual(seen, [(True, "ending", "ok")])
        self.assertIn("ending", [m["run"].get("phase") for m in st.messages if m.get("type") == "run"])
        self.assertEqual((run_json(a)["phase"], run_json(a)["stopped_by"]), ("finished", None))


class EndingPhaseTextTests(PageScriptCase):
    def test_page_names_the_phase(self):
        """C10, on the page: the run's new phase "ending" has its name (Run page, the bar at the top), not the bare
        word."""
        out = self.run_page("""
            import { bootApp, done } from "./browser.js";
            await bootApp();
            done({ text: window.xiaolab.phaseText({ active: true, phase: "ending" }) });
        """, PAGE_STUBS)
        self.assertEqual(out["text"], "Reading the last data")


# ---- C15 ----
class KillCheckTests(unittest.TestCase):
    """C15: Kill's last resort (testDAQ's pid not known) sent SIGKILL to the wrapper's pid without looking whether that
    process is still the run's wrapper: a pid used again by another program was killed."""

    def test_only_the_wrapper(self):
        root = folder("c15")
        rm = runs_module.RunManager(station(root))
        cfg = default_config()
        other = subprocess.Popen([shutil.which("sleep"), "30"])     # a program that got the wrapper's old pid
        try:
            rm.active = runs_module.Active(root, cfg, [], time.time() - 100, "t", False, other.pid, OutputParser(cfg),
                                           LiveStats(cfg), stop_sent_at=time.time() - 60)
            with self.assertRaises(runs_module.RunError):
                rm.kill("oper1")
            time.sleep(0.2)
            self.assertIsNone(other.poll())                         # still running
        finally:
            other.kill()
            other.wait()


# ---- C16 ----
class FailedStartTests(unittest.TestCase):
    """C16: a start that failed before testDAQ ran (a full disk, a program that cannot be started) left its run folder
    and an empty runNNNNN/dat behind, and the next run took the next number."""

    def test_nothing_left(self):
        root = folder("c16")
        raw = os.path.join(root, "raw")
        os.makedirs(raw)
        st = station(root, use_simulator=False, testdaq=shutil.which("true"))
        st.cfg.global_config.writeRawFile, st.cfg.global_config.rawdataFileDir = 1, raw
        rm = runs_module.RunManager(st)
        full = OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        with mock.patch.object(runs_module, "running_programs", lambda names=("testDAQ",): []):
            for patch in (mock.patch.object(runs_module, "save_config", side_effect=full),
                          mock.patch.object(runs_module.subprocess, "Popen", side_effect=full)):
                with patch, self.assertRaises(OSError):
                    rm.start("oper1")
                self.assertEqual((os.listdir(raw), os.listdir(os.path.join(root, "runs"))), ([], []))
                self.assertIsNone(rm.active)
            with mock.patch.object(runs_module.subprocess, "Popen", side_effect=full):
                st.cfg.global_config.writeRawFile = 0             # shown live only: its folder in the state folder
                with self.assertRaises(OSError):
                    rm.start("oper1", display_only_ok=True)
        self.assertEqual(os.listdir(st.state_dir / runs_module.DISPLAY_FOLDER), [])
        self.assertEqual(os.listdir(os.path.join(root, "runs")), [])


# ---- D16 ----
class EventWindowSettingTests(unittest.TestCase):
    """D16: the setting event_window_ns took up to 1e9 ns, but Build events and the text export refuse more than 1e6
    ns (1 ms), and the Data file tool takes the setting as its window."""

    def test_setting_within_what_builds_take(self):
        from xiaolab_daq_gui.web.settings import coerce
        self.assertEqual(coerce("event_window_ns", 1_000_000, 1000), 1_000_000)
        with self.assertRaises(ValueError):
            coerce("event_window_ns", 1_000_001, 1000)


if __name__ == "__main__":
    unittest.main()
