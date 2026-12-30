"""The fixes of the run's group from the full check of v1.0.41 (report 261230_web9694daq_check; the user's card D7Q6,
2026-12-30: fix all), each test failing on the code before its fix. The IDs are the report's items (1.x: can lose
data, 2.x: can stop the page or the server) and the reviewers' findings (A1, C2, ...)."""

import asyncio
import errno
import json
import math
import os
import shutil
import subprocess
import sys
import time
import unittest
from collections import namedtuple
from unittest import mock

from xiaolab_daq_gui.core import system
from xiaolab_daq_gui.core.livestats import LiveStats
from xiaolab_daq_gui.core.rawstream import RawFollower
from xiaolab_daq_gui.core.testdaq_output import OutputParser
from xiaolab_daq_gui.web import converter as converter_module
from xiaolab_daq_gui.web import files as files_module
from xiaolab_daq_gui.web import runs as runs_module
from xiaolab_daq_gui.web import sequence as sequence_module
from xiaolab_daq_gui.web.station import default_config
from tests.test_web import CHANGE, WebTestCase, write_dat

TMP = os.environ.get("XIAOLAB_DAQ_TEST_TMP", os.path.join(os.path.dirname(__file__), "..", ".test_tmp"))
Usage = namedtuple("Usage", "total used free")          # what shutil.disk_usage gives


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


class LostWritesTests(WebTestCase):
    """1.6 (C3): testDAQ does not check its writes (testDAQ.cpp processBlock) and still ends with exit code 0, so a full
    disk lost the rest of a run while run.json and NAME.conf said "finished". Now a run whose files hold fewer
    waveforms than testDAQ counted fails with that reason; a run that wrote everything stays finished."""

    async def ended(self):
        return not (await self.run_state())["active"]

    async def one_run(self, options, runtime, stop_after_s=None):
        self.station.settings.simulator_options = options
        g = self.station.cfg.global_config
        g.daqruntime, g.writeRawFile = runtime, 1          # the data kept (the default configuration keeps none)
        r = await self.client.post("/api/run/start", headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        run_dir = (await r.json())["run_dir"]
        if stop_after_s is not None:
            async def running():
                return (await self.run_state()).get("phase") == "running"
            await self.wait(running, 30, "the run start")
            await asyncio.sleep(stop_after_s)
            self.assertEqual((await self.client.post("/api/run/stop", headers=CHANGE)).status, 200)
        await self.wait(self.ended, 60, "the end of the run")
        with open(os.path.join(run_dir, "run.json")) as f:
            return json.load(f)

    async def test_lost_writes_fail_the_run(self):
        await self.login("oper1")
        s = await self.one_run("--seed 3 --disk-full-after 20000", 3)     # full in the second of three triggers
        n, counted = s["waveforms_in_files"], s["events"]
        self.assertEqual((s["exit_code"], s["live_stats_complete"]), (0, True))
        self.assertLess(n, counted)
        self.assertEqual(s["phase"], "failed")
        self.assertEqual(s["errors"][0], f"testDAQ counted {counted} waveforms, the data files hold {n}: {counted - n} "
                                         "were not written (a full disk? testDAQ does not check its writes)")
        last = (await self.run_state())["last"]
        self.assertEqual((last["phase"], last["exit_code"]), ("failed", 0))
        with open(files_module.side_conf(s["data_files"][0]), encoding="utf-8") as f:     # NAME.conf says it too
            self.assertIn(f": failed: testDAQ counted {counted} waveforms, the data files hold {n}", f.read())
        self.assertIn("run ended: failed", [e["action"] for e in self.station.activity_log])

    async def test_whole_runs_stay_finished(self):
        """Several data files with short and missing waveforms, and a run ended by Stop: the files hold what testDAQ
        counted, and the runs are finished."""
        await self.login("oper1")
        parts = await self.one_run("--short 0.1 --missing 0.03 --seed 3 --part-bytes 20000", 4)
        stopped = await self.one_run("--seed 4", 60, stop_after_s=1.5)
        for s in (parts, stopped):
            self.assertEqual((s["phase"], s["exit_code"], s["errors"]), ("finished", 0, []))
            self.assertEqual(s["waveforms_in_files"], s["events"])
            self.assertGreater(s["events"], 0)
        self.assertGreater(len(parts["data_files"]), 1)
        self.assertTrue(stopped["stop_requested"])


class LostWritesRuleTests(unittest.TestCase):
    """1.6: when the files' count is compared with testDAQ's, and when not (it would fail a run that lost nothing)."""

    def setUp(self):
        self.dir = folder("lost_writes_rule")
        self.cfg = default_config()

    def judge(self, written, counted, per_channel=None, final=True, code=0, gone=False, **active):
        """A run whose data file holds `written` waveforms (ch 10010 and 10011 in turn), read to its end (gone: then
        deleted), and testDAQ's lines: nEvtTot `counted` (the last count only when final) and the channels'
        (per_channel: their counts)."""
        dat = os.path.join(self.dir, "run00007_file0000_20261230_120000.dat")
        write_dat(dat, [(10010 + k % 2, 1000 * k, 0) for k in range(written)])
        a = runs_module.Active(self.dir, self.cfg, [], time.time(), "t", True, 0, OutputParser(self.cfg),
                               LiveStats(self.cfg), **active)
        f = RawFollower(dat)
        for rec in f.poll():
            a.stats.add(rec)
        f.close()
        a.followers = [f]
        if gone:
            os.remove(dat)
        per_channel = per_channel or [(counted + 1) // 2, counted // 2]
        lines = [f"data file {dat}", f"t 3 s  bandwidth 0.01 MB/s  nEvtTot {counted}", "closing file "]
        if final:
            lines += ["daq run time 3 evtTime_max 2.5 sec "] + [
                f"ch {10010 + c} rate {n / 2.5:g} Hz  tmax 2.5 tbusy 0 sec " for c, n in enumerate(per_channel)]
        for line in lines:
            a.parser.feed(line)
        return runs_module.RunManager._missing_waveforms(a, a.parser.finish(code))

    def test_when_compared(self):
        self.assertEqual(self.judge(10, 10), "")
        self.assertIn("testDAQ counted 10 waveforms, the data files hold 6: 4 were not written", self.judge(6, 10))
        self.assertEqual(self.judge(6, 10, code=1), "")                  # failed already: its own reason
        self.assertEqual(self.judge(6, 10, final=False), "")             # no last count (a testDAQ before 2026-11-07)
        self.assertEqual(self.judge(6, 10, complete=False), "")          # the live view did not read it all
        self.assertEqual(self.judge(6, 10, display_dir=self.dir), "")    # shown live only: nothing is kept
        self.assertEqual(self.judge(6, 10, per_channel=[3, 3]), "")      # the channels' lines count no loss
        self.assertEqual(self.judge(6, 10, gone=True), "")               # a data file not there: not known
        # a data file of the run that the live view did not follow (its "data file" line garbled, A4)
        write_dat(os.path.join(self.dir, "run00007_file0001_20261230_120500.dat"), [(10010, 1, 0)])
        self.assertEqual(self.judge(6, 10), "")
        os.remove(os.path.join(self.dir, "run00007_file0001_20261230_120500.dat"))
        write_dat(os.path.join(self.dir, "run00008_file0000_20261230_121000.dat"), [(10010, 1, 0)])   # another run's
        self.assertIn("4 were not written", self.judge(6, 10))


class RunNoteEditTests(WebTestCase):
    """1.10 (C2): an edit of the run's note did not say which run it was for, so one saved after the next run of a
    sequence had started went into that run, and two operators editing the note overwrote each other. Now the edit
    names its run and the note it started from; otherwise a 409 says what changed, and nothing is saved."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self._pause, sequence_module.PAUSE_S = sequence_module.PAUSE_S, 0.3

    async def asyncTearDown(self):
        sequence_module.PAUSE_S = self._pause
        await super().asyncTearDown()

    async def test_edit_names_its_run_and_note(self):
        await self.login("oper1")
        r = await self.client.post("/api/sequence/start", json={"kind": "repeat", "count": 2, "duration_s": 3},
                                   headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        first = await self.run_state()                      # the editor opens on run 1 of 2
        run1, base1 = first["run_dir"], first["note_editable"]

        async def second():
            s = await self.run_state()
            return s["active"] and s["run_dir"] != run1
        await self.wait(second, 60, "the second run of the sequence")

        async def put(note, run_dir, base):
            r = await self.client.put("/api/run/note", json={"note": note, "run_dir": run_dir, "base": base},
                                      headers=CHANGE)
            return r.status, await r.json()
        status, answer = await put("for run 1", run1, base1)                # saved once run 2 had begun
        self.assertEqual((status, answer.get("changed")), (409, "run"), answer)
        now = await self.run_state()
        run2 = now["run_dir"]
        self.assertEqual((now["note_editable"], now["note_edits"]), ("", 0))    # run 2 keeps its own note
        self.assertEqual((await put("mine", run2, ""))[0], 200)              # one operator saves ...
        status, answer = await put("theirs", run2, "")                        # ... the other, from the same note
        self.assertEqual((status, answer.get("changed")), (409, "note"), answer)
        self.assertEqual((await self.run_state())["note_editable"], "mine")
        self.assertEqual((await put("theirs", run2, "mine"))[0], 200)         # once they have seen it
        self.assertEqual((await self.run_state())["note_editable"], "theirs")
        r = await self.client.put("/api/run/note", json={"note": "script"}, headers=CHANGE)   # as before 1.10:
        self.assertEqual(r.status, 200, await r.text())                                     # the run going
        r = await self.client.put("/api/run/note", json={"note": "x", "run_dir": 5}, headers=CHANGE)
        self.assertEqual(r.status, 400)
        self.assertEqual((await self.client.post("/api/run/stop", headers=CHANGE)).status, 200)   # run and sequence

        async def ended():
            return not (await self.run_state())["active"]
        await self.wait(ended, 30, "the end of the run")
        for run_dir, edits in ((run1, []), (run2, ["mine", "theirs", "script"])):
            with open(os.path.join(run_dir, "run.json")) as f:
                kept = json.load(f)["note_edits"]
            self.assertEqual([e["note"].split("\n")[0] for e in kept], edits)


def disk(free, total=1e12):
    """A disk of total bytes with free bytes free, as shutil.disk_usage sees it (no real disk is filled)."""
    return mock.patch.object(shutil, "disk_usage", lambda path: Usage(int(total), int(total - free), int(free)))


class FreeSpaceTests(WebTestCase):
    """1.13 (D5): conversions and event builds wrote next to the .dat without a look at the free space, so many of them
    (a guest's too) could fill the disk testDAQ writes on while a run records (its writes then fail unseen, 1.6). Now
    one is refused, when asked for and again when it begins (after-run ones too), unless its disk has room for its file
    and a margin that stays free for the data. Guests still convert."""

    async def idle(self):
        return not self.station.converter.busy()

    async def test_room_for_the_file_and_the_margin(self):
        data = os.path.join(self.root, "data")
        dat = os.path.join(data, "run00093.dat")
        write_dat(dat, [(10010 + k % 2, 1000 * k, 0) for k in range(200)])
        conv = self.station.converter
        with disk(free=99e9):                   # a 1 TB disk keeps 100 GB free (10 % of it): nothing is queued
            for path in ("/api/root/convert", "/api/root/build"):
                r = await self.client.post(path, json={"path": dat}, headers=CHANGE)
                self.assertEqual(r.status, 409, path)
                self.assertIn("not enough free space", (await r.json())["error"])
            self.assertFalse(conv.busy())
        with disk(free=150e9):                  # room: a guest builds the events, as before
            r = await self.client.post("/api/root/build", json={"path": dat}, headers=CHANGE)
            self.assertEqual(r.status, 200, await r.text())
            await self.wait(self.idle, 60, "the events")
        self.assertEqual(conv.history[-1]["status"], "ok", conv.history[-1])
        os.remove(dat[:-4] + "_events.root")
        with disk(free=99e9):                   # after a run: queued without asking, refused when it begins
            conv.add_builds([dat], data, 1000)
            conv.add([dat], data, self.station.settings.raw2root)
            await self.wait(self.idle, 60, "the jobs")
        for result in list(conv.history)[-2:]:
            self.assertEqual(result["status"], "failed", result)
            self.assertTrue(result["message"].startswith("not enough free space for run00093"), result)
        self.assertEqual(sorted(os.listdir(data)), ["eventbuild.log", "raw2root.log", "run00093.dat"])   # no file left


class FreeSpaceRuleTests(unittest.TestCase):
    """1.13: the room asked for: the file (1.1 x its .dat) and the margin (200 GB, or 10 % of a smaller disk)."""

    def test_room(self):
        d = folder("free_space")
        dat = os.path.join(d, "run00012", "dat", "run00012_file0000_20261230_120000.dat")
        os.makedirs(os.path.dirname(dat))
        with open(dat, "wb") as f:
            f.truncate(2 << 30)                 # a whole 2 GiB part of testDAQ (sparse: it takes no room)
        out = os.path.join(d, "run00012", "root", "run00012_file0000_20261230_120000.root")      # not made yet
        asked = []

        def room(free, total):
            def usage(path):
                asked.append(path)
                return Usage(int(total), int(total - free), int(free))
            with mock.patch.object(shutil, "disk_usage", usage):
                return converter_module.no_room(dat, out)
        need = math.ceil(1.1 * (2 << 30))         # whole bytes, as the disk counts them
        self.assertEqual(room(200e9 + need, 15e12), "")                     # the lab's /HDD: 200 GB stay free
        self.assertIn("not enough free space", room(200e9 + need - 1e6, 15e12))
        self.assertEqual(room(50e9 + need, 500e9), "")                      # a small disk: 10 % of it
        self.assertIn("not enough free space", room(50e9 + need - 1e6, 500e9))
        self.assertEqual(set(asked), {os.path.join(d, "run00012")})        # the root folder comes with its first file
        with mock.patch.object(shutil, "disk_usage", side_effect=OSError(5, "Input/output error")):
            self.assertEqual(converter_module.no_room(dat, out), "")         # not known: the writing says what is wrong



class CurrentRecordTests(WebTestCase):
    """2.5 (C8): current_run.json (what a restarted server follows) is written once testDAQ has started; on a full
    state disk its error left Start as a 500 for a run that was going (a sequence then said "run k could not start").
    Now it is a problem of that run, which goes on and ends as usual."""

    async def test_record_not_written(self):
        real = runs_module.write_atomic

        def full_disk(path, *args, **kwargs):
            if os.path.basename(str(path)) == "current_run.json":
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(path))
            return real(path, *args, **kwargs)
        self.station.cfg.global_config.daqruntime = 2
        await self.login("oper1")
        problem = (f"could not write {self.station.state_dir / 'current_run.json'} (No space left on device): a server "
                   "restarted during this run could not follow it")
        with mock.patch.object(runs_module, "write_atomic", full_disk):
            r = await self.client.post("/api/run/start", headers=CHANGE)
            self.assertEqual(r.status, 200, await r.text())
            run_dir = (await r.json())["run_dir"]
            state = await self.run_state()
            self.assertEqual((state["active"], state["run_dir"]), (True, run_dir))
            self.assertIn(problem, state["errors"])

            async def ended():
                return not (await self.run_state())["active"]
            await self.wait(ended, 30, "the end of the run")
        with open(os.path.join(run_dir, "run.json")) as f:
            summary = json.load(f)
        self.assertEqual(summary["phase"], "finished")
        self.assertIn(problem, summary["errors"])

    def full_record_disk(self):
        """write_atomic as on a full state disk, for current_run.json only."""
        real = runs_module.write_atomic

        def full_disk(path, *args, **kwargs):
            if os.path.basename(str(path)) == "current_run.json":
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(path))
            return real(path, *args, **kwargs)
        return mock.patch.object(runs_module, "write_atomic", full_disk)

    async def run_going(self, runtime):
        self.station.cfg.global_config.daqruntime = runtime
        await self.login("oper1")
        r = await self.client.post("/api/run/start", headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())

        async def running():
            return (await self.run_state()).get("phase") == "running"
        await self.wait(running, 30, "the run start")
        return (await r.json())["run_dir"]

    async def ended_record(self, run_dir):
        async def ended():
            return not (await self.run_state())["active"]
        await self.wait(ended, 30, "the end of the run")
        with open(os.path.join(run_dir, "run.json")) as f:
            return json.load(f)

    async def test_stop_with_record_not_written(self):
        """The senior's point: Stop never answers with an error for a stop that worked; the record of the stop not
        written is a problem of the run (a restarted server would offer Stop again)."""
        run_dir = await self.run_going(60)
        with self.full_record_disk():
            r = await self.client.post("/api/run/stop", headers=CHANGE)
            self.assertEqual(r.status, 200, await r.text())
        summary = await self.ended_record(run_dir)
        self.assertEqual((summary["phase"], summary["stop_requested"]), ("finished", True))
        self.assertIn(f"could not write {self.station.state_dir / 'current_run.json'} (No space left on device): a "
                      "server restarted during this run would not know that Stop was sent", summary["errors"])

    async def test_note_edit_with_record_not_written(self):
        run_dir = await self.run_going(3)
        with self.full_record_disk():
            r = await self.client.put("/api/run/note", json={"note": "edited"}, headers=CHANGE)
            self.assertEqual(r.status, 200, await r.text())
        summary = await self.ended_record(run_dir)
        self.assertEqual((summary["phase"], summary["note"]), ("finished", "edited"))
        self.assertIn(f"could not write {self.station.state_dir / 'current_run.json'} (No space left on device): a "
                      "server restarted during this run would not have this note", summary["errors"])


class UnfollowedRunTests(WebTestCase):
    """2.4 (C11): a server that could not read the run's testdaq.conf after a restart gave up without a word: the Run
    page showed no run while Start was refused ("testDAQ is running already"), and for a run without the .dat file the
    start-up cleanup deleted the folder testDAQ wrote into. Now the activity and the Run page say so, and that folder
    is kept until the testDAQ ends; then it goes, with the run's record."""

    async def test_conf_unreadable_after_restart(self):
        g = self.station.cfg.global_config
        g.daqruntime, g.writeRawFile = 8, 0             # shown live only: testDAQ writes into the server's folder
        await self.login("oper1")
        r = await self.client.post("/api/run/start", headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        run_dir = (await r.json())["run_dir"]

        async def running():
            return (await self.run_state()).get("phase") == "running"
        await self.wait(running, 30, "the run start")
        display = self.station.runs.active.display_dir
        self.assertTrue(os.path.isdir(display))
        await self.client.close()                       # the server stops; testDAQ goes on
        os.rename(os.path.join(run_dir, "testdaq.conf"), os.path.join(run_dir, "testdaq.conf.away"))
        self.client = await self.start_server()
        await self.login("oper1")
        state = await self.run_state()
        unfollowed = state.get("unfollowed") or {}
        self.assertEqual(unfollowed.get("run_dir"), run_dir, state)
        self.assertFalse(state["active"])
        self.assertIn("testdaq.conf cannot be read", unfollowed["why"])
        said = [e["detail"] for e in self.station.activity_log
                if e["action"] == "could not follow the run of the server before"]
        self.assertTrue(said and said[-1].startswith(run_dir), said)
        self.assertTrue(os.path.isdir(display))         # testDAQ still writes there

        async def ended():
            return (await self.run_state()).get("unfollowed") is None
        await self.wait(ended, 30, "the end of the run no server followed")
        self.assertFalse(os.path.exists(display))
        self.assertFalse(os.path.exists(self.station.state_dir / "current_run.json"))
        self.assertIn("the run the server could not follow has ended", [e["action"] for e in self.station.activity_log])



class RecordFolderGuardTests(WebTestCase):
    """2.4, the senior's guard: the folder a restarted server empties and deletes for a run without the .dat file comes
    from current_run.json. A record that names another folder (here a data folder) must not make the server delete
    anything in it, neither while the run goes nor at its end: only a folder in the state folder's display_only is
    taken."""

    async def restart_with_record_naming(self, move_conf):
        """A run without the .dat file; the server restarts with its record naming a data folder of three files as
        the run's folder (and its testdaq.conf moved away: move_conf). Returns (run folder, data folder, its files)."""
        g = self.station.cfg.global_config
        g.daqruntime, g.writeRawFile = 6, 0
        await self.login("oper1")
        r = await self.client.post("/api/run/start", headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        run_dir = (await r.json())["run_dir"]

        async def running():
            return (await self.run_state()).get("phase") == "running"
        await self.wait(running, 30, "the run start")
        data = os.path.join(self.root, "data", "kept")
        os.makedirs(data)
        names = [f"run00042_file000{k}_20261230_12000{k}.dat" for k in range(3)]
        for k, name in enumerate(names):
            with open(os.path.join(data, name), "wb") as f:
                f.write(b"data")
            os.utime(os.path.join(data, name), (1000 + 10 * k, 1000 + 10 * k))
        await self.client.close()
        record = os.path.join(self.station.state_dir, "current_run.json")
        with open(record, encoding="utf-8") as f:
            info = json.load(f)
        info["display_dir"] = data
        with open(record, "w", encoding="utf-8") as f:
            json.dump(info, f)
        if move_conf:
            os.rename(os.path.join(run_dir, "testdaq.conf"), os.path.join(run_dir, "testdaq.conf.away"))
        self.client = await self.start_server()
        await self.login("oper1")
        return run_dir, data, names

    async def test_unfollowed(self):
        run_dir, data, names = await self.restart_with_record_naming(move_conf=True)
        self.assertEqual(((await self.run_state()).get("unfollowed") or {}).get("run_dir"), run_dir)
        await asyncio.sleep(2.5)                        # the server looks at it every second
        self.assertEqual(sorted(os.listdir(data)), names)

        async def ended():
            return (await self.run_state()).get("unfollowed") is None
        await self.wait(ended, 30, "the end of the run no server followed")
        self.assertEqual(sorted(os.listdir(data)), names)

    async def test_followed(self):
        run_dir, data, names = await self.restart_with_record_naming(move_conf=False)
        self.assertTrue((await self.run_state())["reattached"])

        async def ended():
            return not (await self.run_state())["active"]
        await self.wait(ended, 30, "the end of the run")
        self.assertEqual(sorted(os.listdir(data)), names)


class UnfollowedPartsTests(unittest.TestCase):
    def test_older_parts_go(self):
        """2.4: while no server reads them, the parts an unfollowed testDAQ has finished are deleted (the live view
        would have; else they fill the disk); the newest, which testDAQ writes, stays."""
        d = folder("unfollowed_parts")
        for k, name in enumerate(["run00000_file0002_x.dat", "run00000_file0000_x.dat", "run00000_file0001_x.dat"]):
            with open(os.path.join(d, name), "wb") as f:
                f.write(b"part")
            os.utime(os.path.join(d, name), (1000 + 10 * k, 1000 + 10 * k))
        runs_module.drop_old_parts(d)
        self.assertEqual(os.listdir(d), ["run00000_file0001_x.dat"])


if __name__ == "__main__":
    unittest.main()
