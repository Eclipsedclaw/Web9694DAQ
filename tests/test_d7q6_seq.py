"""Card D7Q6 (2026-12-30, the user: fix all 100 findings of report 261230_web9694daq_check): the run sequences and
Start. One test (or more) for each item, failing on v1.0.41: 1.1 with the resume after a server restart, K1, 1.15,
1.11, 1.12, 1.14 and 1.6 (the free space before each run of a sequence)."""

import asyncio
import glob
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time

from tests.test_web import CHANGE, STATIC, WebTestCase, load_config, read_note
import xiaolab_daq_gui
from xiaolab_daq_gui.web import runs as runs_module
from xiaolab_daq_gui.web import sequence as sequence_module
from xiaolab_daq_gui.web import station as station_module


class SeqTestCase(WebTestCase):
    """A server of its own with the simulator; the .dat file written (the tests' built-in configuration has it off,
    the lab's on) and a short pause between two runs."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.addCleanup(setattr, sequence_module, "PAUSE_S", sequence_module.PAUSE_S)
        sequence_module.PAUSE_S = 0.3
        self.station.cfg.global_config.writeRawFile = 1

    async def seq(self):
        return (await (await self.client.get("/api/state")).json())["sequence"]

    async def post(self, path, data=None):
        r = await self.client.post(path, json=data or {}, headers=CHANGE)
        return r.status, await r.json()

    async def restart(self):
        """The server stops (testDAQ goes on) and a new one starts, as at an install or after a crash."""
        await self.client.close()
        self.client = await self.start_server()
        await self.login("oper1")

    async def hardware(self, script='exec "$PY" -m xiaolab_daq_gui.testing.fake_testdaq "$@"'):
        """Runs without the simulator: testDAQ is a script (by default the fake testDAQ behind it); a testDAQ of the
        lab running on this computer is not seen. Signs in as admin1 (the settings)."""
        path = os.path.join(self.root, "testdaq.sh")
        with open(path, "w") as f:
            f.write(f"#!/bin/sh\nPY='{sys.executable}'\n{script}\n")
        os.chmod(path, 0o755)
        await self.login("admin1")
        r = await self.client.put("/api/settings", json={"changes": {"use_simulator": False, "testdaq": path}},
                                  headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        self.addCleanup(setattr, runs_module, "running_programs", runs_module.running_programs)
        runs_module.running_programs = lambda names: []

    async def wait_running(self, what="the run"):
        async def running():
            return (await self.run_state()).get("phase") == "running"
        await self.wait(running, 30, what)

    async def wait_ended(self, timeout_s=60):
        async def ended():
            return not (await self.run_state())["active"]
        await self.wait(ended, timeout_s, "the end of the run")
        return (await self.run_state())["last"]

    async def wait_seq(self, state, timeout_s):
        async def there():
            s = await self.seq()
            return s is not None and s["state"] == state and not (await self.run_state())["active"]
        await self.wait(there, timeout_s, f"the sequence {state}")
        return await self.seq()

    async def wait_seq_end(self, timeout_s, seen=None):
        """The sequence's record once it ended (seen: a list that gets every message shown meanwhile)."""
        async def ended():
            s = await self.seq()
            if seen is not None and s and s.get("message") and s["message"] not in seen:
                seen.append(s["message"])
            return s is not None and s["state"] != "running" and not (await self.run_state())["active"]
        await self.wait(ended, timeout_s, "the end of the sequence")
        return await self.seq()

    async def wait_file(self, path, timeout_s):
        end = time.time() + timeout_s
        while not os.path.exists(path) and time.time() < end:
            await asyncio.sleep(0.2)
        self.assertTrue(os.path.exists(path), f"{path} did not appear within {timeout_s} s")

    def edit_seq_file(self, change):
        """Changes the sequence's record in the state folder (while no server runs)."""
        path = os.path.join(self.station.state_dir, "sequence.json")
        with open(path, encoding="utf-8") as f:
            s = json.load(f)
        change(s)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(s, f)

    def activities(self, action):
        return [a["detail"] for a in self.station.activity_log if a["action"] == action]


class ResumeTests(SeqTestCase):
    """1.1 (F1, C1) and the user's choice in card D7Q6: after a server restart a sequence goes on by itself (the run
    going is followed to its end, then the next run starts as planned), but not after a restart of the computer (its
    boot ID changed): then it ends as interrupted, with an end time and an activity line, and the page shows it. In
    v1.0.41 every restart left it 'interrupted: the server restarted' without an end time, and the page never showed it."""

    async def test_goes_on_after_restarts(self):
        """Two restarts in a row during the first run: the sequence goes on with its own configuration (the edits of
        the configuration it started from were not saved: a new server reads the file again), and says so."""
        self.station.cfg.boards[0].thresholds = [77] * 8
        await self.login("oper1")
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 2, "duration_s": 5})
        self.assertEqual(status, 200, body)
        first = body["sequence"]["runs"][0]["run_dir"]
        await self.wait_running("the first run")
        for k in (1, 2):
            await self.restart()
            seq = await self.seq()
            self.assertEqual(seq["state"], "running")
            self.assertEqual(len(seq["resumed"]), k)
            self.assertRegex(seq["resumed"][-1], r"^resumed after a server restart at \d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
            self.assertEqual(len([d for d in self.activities("run sequence")
                                  if d.startswith("resumed after a server restart at ")]), k)
            self.assertNotIn("config", seq)                     # the page gets no configuration text
        seq = await self.wait_seq("finished", 90)
        self.assertEqual([r["phase"] for r in seq["runs"]], ["finished", "finished"])
        self.assertEqual(seq["runs"][0]["run_dir"], first)
        second = seq["runs"][1]["run_dir"]
        cfg, _ = load_config(os.path.join(second, "testdaq.conf"))
        self.assertEqual((cfg.boards[0].thresholds, cfg.global_config.daqruntime, cfg.global_config.writeRawFile),
                         ([77] * 8, 5, 1))
        self.assertTrue(read_note(os.path.join(second, "testdaq.conf")).endswith("run 2 of 2 · repeat 2 of 2"))
        with open(os.path.join(second, "run.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["sequence"]["run"], 2)

    async def test_run_ended_while_the_server_was_down(self):
        """The first run ends while no server runs: the next server writes its record and starts the second run."""
        await self.login("oper1")
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 2, "duration_s": 2})
        self.assertEqual(status, 200, body)
        first = body["sequence"]["runs"][0]["run_dir"]
        await self.wait_running("the first run")
        await self.client.close()
        await self.wait_file(os.path.join(first, "testdaq.exit"), 30)
        self.assertFalse(os.path.exists(os.path.join(first, "run.json")))
        self.client = await self.start_server()
        await self.login("oper1")
        seq = await self.wait_seq("finished", 60)
        self.assertEqual([(r["run_dir"] == first, r["phase"]) for r in seq["runs"]], [(True, "finished"), (False, "finished")])

    async def test_records_written_but_not_heard(self):
        """Two moments a server can stop at: the run's record written but not yet the sequence's (it goes on from
        the record), and the run started but not yet in the sequence's record (that run is taken, not started twice)."""
        await self.login("oper1")
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 2, "duration_s": 2})
        self.assertEqual(status, 200, body)
        first = body["sequence"]["runs"][0]["run_dir"]
        await self.wait_running("the first run")
        await self.client.close()
        await self.wait_file(os.path.join(first, "testdaq.exit"), 30)
        with open(os.path.join(first, "run.json"), "w", encoding="utf-8") as f:     # as the server writes it at the
            json.dump({"run_folder": first, "phase": "finished", "data_files": []}, f)  # end, before the sequence hears
        os.remove(os.path.join(self.station.state_dir, "current_run.json"))
        self.client = await self.start_server()
        await self.login("oper1")
        seq = await self.wait_seq("finished", 60)
        self.assertEqual([r["phase"] for r in seq["runs"]], ["finished", "finished"])

        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 2, "duration_s": 3})
        self.assertEqual(status, 200, body)
        first = body["sequence"]["runs"][0]["run_dir"]
        await self.wait_running("the first run of the second sequence")
        await self.client.close()
        self.edit_seq_file(lambda s: s.update(runs=[]))
        self.client = await self.start_server()
        await self.login("oper1")
        seq = await self.wait_seq("finished", 60)
        self.assertEqual([(r["run_dir"] == first, r["phase"]) for r in seq["runs"]], [(True, "finished"), (False, "finished")])
        self.assertEqual(len(os.listdir(self.station.settings.runs_folder())), 4)     # no run taken twice

    async def test_interrupted_when_the_computer_restarted(self):
        """Another boot ID (the computer restarted: the setup may be off) or none known (a sequence of an older
        version): the sequence ends as interrupted, with an end time and an activity line; the run going is
        still followed to its end, and no further run starts."""
        await self.login("oper1")
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 2, "duration_s": 4})
        self.assertEqual(status, 200, body)
        await self.wait_running("the first run")
        await self.client.close()
        self.edit_seq_file(lambda s: s.update(boot_id="a start of the computer before this one"))
        before = time.time()
        self.client = await self.start_server()
        await self.login("oper1")
        seq = await self.seq()
        self.assertEqual(seq["state"], "interrupted: the computer restarted")
        self.assertGreaterEqual(seq["ended"], before)
        self.assertIn("interrupted: the computer restarted", self.activities("run sequence"))
        self.assertTrue((await self.run_state())["active"])            # the run going is followed ...
        seq = await self.wait_seq("interrupted: the computer restarted", 40)
        await asyncio.sleep(1)
        self.assertFalse((await self.run_state())["active"])           # ... and no second run starts
        self.assertEqual(len(seq["runs"]), 1)

        await self.client.close()                                       # a sequence of v1.0.41: no boot ID kept
        self.edit_seq_file(lambda s: [s.update(state="running", runs=[]), s.pop("boot_id", None), s.pop("ended", None)])
        self.client = await self.start_server()
        seq = await self.seq()
        unknown = "interrupted: the server restarted, and it is not known whether the computer restarted"
        self.assertEqual(seq["state"], unknown)
        self.assertIn("ended", seq)
        self.assertIn(unknown, self.activities("run sequence"))

    async def test_stop_before_a_restart_stays(self):
        """Stop after this run, then a restart: the sequence stays stopped; the run going finishes, no other starts."""
        await self.login("oper1")
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 3, "duration_s": 4})
        self.assertEqual(status, 200, body)
        await self.wait_running("the first run")
        status, body = await self.post("/api/sequence/stop", {"now": False})
        self.assertEqual((status, body["sequence"]["state"]), (200, "stopped by oper1"))
        await self.restart()
        self.assertEqual((await self.seq())["state"], "stopped by oper1")
        seq = await self.wait_seq("stopped by oper1", 40)
        await asyncio.sleep(1)
        self.assertFalse((await self.run_state())["active"])
        self.assertEqual(len(seq["runs"]), 1)


class NoDataConfirmTests(SeqTestCase):
    """K1: with "Write the .dat file" off a run of the hardware keeps no data, it is only shown live; on 12-28 a
    sequence started so ran unnoticed. The server starts such a run or sequence only when the request says that it
    was asked (display_only_ok), and the page asks first. The simulator keeps no real data either way: not asked."""

    async def test_asked_first(self):
        await self.hardware()
        self.station.cfg.global_config.writeRawFile = 0
        repeat = {"kind": "repeat", "count": 1, "duration_s": 2}
        for path, data in (("/api/run/start", {}), ("/api/sequence/start", repeat)):
            status, body = await self.post(path, data)
            self.assertEqual((status, body.get("ask")), (409, "display_only"), body)
            self.assertIn("Write the .dat file", body["error"])
        self.assertIsNone(await self.seq())
        self.assertFalse((await self.run_state())["active"])
        runs = self.station.settings.runs_folder()
        self.assertFalse(os.path.isdir(runs) and os.listdir(runs))               # nothing was started
        status, body = await self.post("/api/sequence/start", {**repeat, "display_only_ok": True})
        self.assertEqual(status, 200, body)
        self.assertEqual([r["phase"] for r in (await self.wait_seq("finished", 60))["runs"]], ["finished"])
        status, body = await self.post("/api/run/start", {"display_only_ok": True})
        self.assertEqual(status, 200, body)
        self.assertEqual((await self.wait_ended())["phase"], "finished")
        self.station.cfg.global_config.writeRawFile = 1                         # writing on: no question
        status, body = await self.post("/api/run/start")
        self.assertEqual(status, 200, body)
        self.assertTrue((await self.wait_ended())["data_files"])
        r = await self.client.put("/api/settings", json={"changes": {"use_simulator": True}}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        self.station.cfg.global_config.writeRawFile = 0                         # the simulator: no question
        status, body = await self.post("/api/run/start")
        self.assertEqual(status, 200, body)
        await self.wait_ended()


class StaleStartTests(SeqTestCase):
    """1.15 (C4): Start and the start of a sequence send the version of the configuration their question showed (base);
    a change made in between (another operator turned writing off, or changed the run time) is refused with 409, and
    the page says that the settings changed. Without base (scripts) a start takes the settings as they are."""

    async def test_refused_after_a_change(self):
        await self.login("oper1")
        shown = await (await self.client.get("/api/config")).json()
        config = shown["config"]
        config["global"]["daqruntime"] = 3                                      # another operator, meanwhile
        r = await self.client.put("/api/config", json={"config": config, "base": shown["version"]}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        now = (await r.json())["version"]
        repeat = {"kind": "repeat", "count": 1, "duration_s": 2}
        for path, data in (("/api/run/start", {}), ("/api/sequence/start", repeat)):
            status, body = await self.post(path, {**data, "base": shown["version"]})
            self.assertEqual((status, body.get("conflict")), (409, True), body)
        self.assertFalse((await self.run_state())["active"])
        self.assertIsNone(await self.seq())
        p = await (await self.client.get("/api/run/preview")).json()
        self.assertEqual((p["config_version"], p["runtime"]), (now, 3))
        status, body = await self.post("/api/run/start", {"base": now, "note": "a note"})
        self.assertEqual(status, 200, body)
        self.assertEqual((await self.wait_ended())["phase"], "finished")
        now = (await (await self.client.get("/api/config")).json())["version"]     # the start set the note
        status, body = await self.post("/api/sequence/start", {**repeat, "base": now})
        self.assertEqual(status, 200, body)
        await self.wait_seq("finished", 60)
        for bad in ("1", True, 1.5):
            status, body = await self.post("/api/run/start", {"base": bad})
            self.assertEqual(status, 400, body)
        self.assertFalse((await self.run_state())["active"])


class StartRetryTests(SeqTestCase):
    """1.11 (C12): a run of a sequence that cannot start for a file-system error (a network folder or the disk away for
    a moment; a raw data folder missing then) is tried again a few times before the sequence stops. In v1.0.41 the
    first such error ended a long sequence; only a testDAQ still running was waited for."""

    def flaky_start(self, failures):
        """RunManager.start, with the errors of failures raised in turn from the second run on (None: it starts)."""
        real = self._real_start = getattr(self, "_real_start", self.station.runs.start)
        calls = []

        def start(*args, **kwargs):
            calls.append(1)
            if len(calls) >= 2 and failures:
                failure = failures.pop(0)
                if failure is not None:
                    raise failure
            return real(*args, **kwargs)
        self.station.runs.start = start
        self.addCleanup(setattr, sequence_module, "START_RETRY_S", getattr(sequence_module, "START_RETRY_S", None))
        sequence_module.START_RETRY_S = 0.3

    async def test_tried_again(self):
        folder = "the configuration has errors: global.rawdataFileDir: folder /net/raw does not exist (testDAQ stops)"
        self.flaky_start([OSError(5, "Input/output error", "/net/raw"), runs_module.RunError(folder)])
        await self.login("oper1")
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 2, "duration_s": 2})
        self.assertEqual(status, 200, body)
        seq = await self.wait_seq_end(60)
        self.assertEqual(seq["state"], "finished")
        self.assertEqual([r["phase"] for r in seq["runs"]], ["finished", "finished"])
        tried = [d for d in self.activities("run sequence") if "trying again" in d]
        self.assertEqual(len(tried), 2, tried)
        self.assertIn("Input/output error", tried[0])

    async def test_stops_after_the_tries(self):
        """An error that stays ends the sequence after the tries; an error that is not of the file system at once."""
        self.flaky_start([OSError(28, "No space left on device", "/raw")] * 10)
        await self.login("oper1")
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 2, "duration_s": 2})
        self.assertEqual(status, 200, body)
        seen = []
        seq = await self.wait_seq_end(60, seen)
        self.assertEqual(seq["state"], "stopped: run 2 could not start ([Errno 28] No space left on device: '/raw')")
        tried = [d for d in self.activities("run sequence") if "trying again" in d]
        self.assertEqual(len(tried), sequence_module.START_TRIES, tried)
        self.assertTrue(all(m.startswith("retrying ") for m in seen), seen)    # as the page reads them (run.js)
        self.assertEqual(seq["message"], "")
        self.flaky_start([runs_module.RunError("testDAQ not found or not executable: /x")])
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 2, "duration_s": 2})
        self.assertEqual(status, 200, body)
        seq = await self.wait_seq_end(60)
        self.assertEqual(seq["state"], "stopped: run 2 could not start (testDAQ not found or not executable: /x)")
        self.assertEqual(len([d for d in self.activities("run sequence") if "trying again" in d]), len(tried))


class OverdueTests(SeqTestCase):
    """1.12 (C13): a testDAQ that goes on past its run time (it hangs) gets Stop from the server 2 min after the run
    time, and Kill 5 min after that; the run is marked failed with the reason. In v1.0.41 nothing watched the time,
    and a sequence waited for ever. Here 5 s and 1 s, and a testDAQ that ignores Stop."""

    def kill_left(self):
        """A testDAQ of this test still running (the one that ignores Stop, if the server did not end it): killed by
        its pid, if its command line is this test's."""
        for pid_file in glob.glob(os.path.join(self.root, "runs", "*", "testdaq.pid")):
            try:
                with open(pid_file) as f:
                    pid = int(f.read().strip())
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    mine = self.root.encode() in f.read()
                if mine:
                    os.kill(pid, signal.SIGKILL)
            except (OSError, ValueError):
                pass

    def record(self, run_dir):
        with open(os.path.join(run_dir, "run.json"), encoding="utf-8") as f:
            return json.load(f)

    async def test_stopped_then_killed(self):
        for name, value in (("OVERDUE_STOP_S", 5), ("OVERDUE_KILL_S", 1), ("KILL_AFTER_S", 0.5)):
            self.addCleanup(setattr, runs_module, name, getattr(runs_module, name, None))
            setattr(runs_module, name, value)
        self.station.cfg.global_config.daqruntime = 2
        await self.hardware()                                   # a run that ends on time is not touched
        status, body = await self.post("/api/run/start")
        self.assertEqual(status, 200, body)
        await self.wait_ended(30)
        run = self.record(body["run_dir"])
        self.assertEqual((run["phase"], run["stopped_by"], run["killed_by"]), ("finished", None, None))
        self.addCleanup(self.kill_left)
        await self.hardware("trap '' TERM\necho 'Found 8 boards in configuration.'\nwhile true; do sleep 0.2; done")
        status, body = await self.post("/api/run/start")
        self.assertEqual(status, 200, body)
        await self.wait_ended(30)
        run = self.record(body["run_dir"])
        self.assertEqual((run["phase"], run["stopped_by"], run["killed_by"], run["exit_code"]),
                         ("failed", "server", "server", -9))
        reason = "testDAQ was still running 5 s after its run time of 2 s: the server sent Stop, and Kill 1 s later"
        self.assertEqual(run["errors"][0], reason)
        self.assertIn(reason, self.activities("run overdue"))


class SequenceNoteNoticeTests(SeqTestCase):
    """1.14 (C7; the user's choice in card D7Q6: the note on the Configuration page, as now): each later run of a
    sequence takes the Configuration page's note as it starts, with the sequence's own settings; while a sequence
    goes, that page says so near Open… and the note."""

    TEXT = ("A run sequence is going: each of its later runs takes the note shown here as it starts, with the settings "
            "the sequence started with. Opening another configuration (Open…) or editing this note changes the note "
            "of those runs too.")

    async def test_said_and_so(self):
        with open(os.path.join(STATIC, "js", "pages", "config.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn(f't("{self.TEXT}")', js)
        self.assertIn('app.state.sequence && app.state.sequence.state === "running"', js)
        with open(os.path.join(STATIC, "i18n", "zh.json"), encoding="utf-8") as f:
            self.assertIn(self.TEXT, json.load(f))
        await self.login("oper1")                               # what it says: the note edited during run 1 ...
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 2, "duration_s": 3})
        self.assertEqual(status, 200, body)
        first = body["sequence"]["runs"][0]["run_dir"]
        await self.wait_running("the first run")
        version = (await (await self.client.get("/api/config")).json())["version"]
        r = await self.client.put("/api/note", json={"note": "another note", "base": version}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        seq = await self.wait_seq("finished", 60)
        self.assertTrue(read_note(os.path.join(seq["runs"][1]["run_dir"], "testdaq.conf")).startswith("another note"))
        self.assertFalse(read_note(os.path.join(first, "testdaq.conf")).startswith("another note"))   # ... is run 2's


class FreeSpaceTests(SeqTestCase):
    """1.6, the part of the sequences (C3): testDAQ does not check its writes, and a run on a full disk lost the rest
    of its data (in v1.0.41 nothing looked at the free space before a sequence's next run). Now each run of a sequence
    needs room in its raw data folder: SPACE_KEEP, plus SPACE_GROWTH times what the run before wrote. Without it the
    sequence waits and stays running (the senior: the cleanup every 6 hours frees about 1 TB, and an ended sequence
    loses the night): it says why, looks again every ROOM_RETRY_S and starts the run once there is room; Stop still
    works. The first run, started by a person, is refused with the same sentence."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.addCleanup(setattr, sequence_module, "disk_free", sequence_module.disk_free)
        self.addCleanup(setattr, sequence_module, "ROOM_RETRY_S", getattr(sequence_module, "ROOM_RETRY_S", None))
        sequence_module.ROOM_RETRY_S = 0.5
        self.looks = 0

    def free(self, room):
        """The free space is room(); self.looks counts how often the sequence looked at it."""
        def free(path):
            self.looks += 1
            return room()
        sequence_module.disk_free = free

    async def wait_for_room(self, timeout_s=60):
        """The sequence once its next run waits for room (or once it ended: v1.0.41 and 8734af2 ended it)."""
        async def waiting():
            s = await self.seq()
            return s is not None and (s["state"] != "running" or s.get("message", "").startswith("no room: "))
        await self.wait(waiting, timeout_s, "the wait for room")
        return await self.seq()

    async def test_waits_for_room(self):
        await self.hardware()
        written = lambda: sum(os.path.getsize(p) for p in glob.glob(os.path.join(self.root, "raw", "**", "*.dat"),
                                                                    recursive=True))
        room = [None]
        # room for the margin and a bit more than run 1 wrote: run 1 starts, run 2 (needs 1.2 times as much) waits
        self.free(lambda: sequence_module.SPACE_KEEP + 1.1 * written() if room[0] is None else room[0])
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 2, "duration_s": 2})
        self.assertEqual(status, 200, body)
        seq = await self.wait_for_room()
        self.assertEqual(seq["state"], "running")
        self.assertRegex(seq["message"], r"^no room: \d+\.\d GB free in .+, \d+\.\d GB needed; looking again every "
                                         r"0\.5 s$")
        self.assertIn(os.path.join(self.root, "raw"), seq["message"])
        with open(os.path.join(STATIC, "js", "pages", "run.js"), encoding="utf-8") as f:   # the page reads it so
            js = f.read()
        self.assertRegex(seq["message"], re.search(r"/(\^no room: .+?\$)/\.exec\(text\)", js).group(1))
        self.assertIn('t("waiting for room: {free} GB free in {folder}, {need} GB needed; looking again every {s} s"', js)
        self.assertEqual([r["phase"] for r in seq["runs"]], ["finished"])
        self.assertEqual(seq["runs"][0]["bytes"], written())
        looks = self.looks
        await asyncio.sleep(2)                                  # it looks again and again; run 2 still waits
        self.assertGreaterEqual(self.looks - looks, 2)
        self.assertFalse((await self.run_state())["active"])
        self.assertEqual((await self.seq())["state"], "running")
        self.assertEqual(len([a for a in self.activities("run sequence") if "waits for room" in a]), 1)
        room[0] = 10 ** 13                                      # the cleanup made room: run 2 starts
        seq = await self.wait_seq_end(60)
        self.assertEqual(seq["state"], "finished")
        self.assertEqual([r["phase"] for r in seq["runs"]], ["finished", "finished"])

    async def test_stop_while_waiting(self):
        await self.hardware()
        room = [10 ** 13]
        self.free(lambda: room[0])
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 3, "duration_s": 2})
        self.assertEqual(status, 200, body)
        room[0] = 10 ** 9                                       # the disk fills during run 1: run 2 waits
        seq = await self.wait_for_room()
        self.assertEqual(seq["state"], "running")
        self.assertRegex(seq["message"], r"^no room: 1\.0 GB free in .+, \d+\.\d GB needed; looking again every "
                                         r"0\.5 s$")
        status, body = await self.post("/api/sequence/stop", {"now": False})
        self.assertEqual(status, 200, body)
        self.assertEqual((await self.seq())["state"], "stopped by admin1")
        room[0] = 10 ** 13                                      # room again: nothing starts any more
        await asyncio.sleep(1.5)
        self.assertFalse((await self.run_state())["active"])
        self.assertEqual([r["phase"] for r in (await self.seq())["runs"]], ["finished"])

    async def test_first_run_refused(self):
        await self.hardware()
        self.free(lambda: 10 ** 9)
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 2, "duration_s": 2})
        self.assertEqual(status, 409, body)
        self.assertRegex(body["error"], r"^stopped: run 1 not started: 1\.0 GB free in .+, 10\.0 GB needed$")
        self.assertFalse((await self.run_state())["active"])
        self.assertIn(body["error"], self.activities("run sequence"))


class OneServerTests(SeqTestCase):
    """One server per state folder (the senior's check of the resume, D7Q6): a second server of the same account
    (another port; a trial server "as yourself") resumed the first one's sequence and started each of its next runs a
    second time. Now a second server does not start while one uses the state folder, and says so; it waits a little
    for one that is stopping (a restart), and starts once that one has stopped."""

    async def test_second_server_refused(self):
        self.addCleanup(setattr, station_module, "LOCK_WAIT_S", getattr(station_module, "LOCK_WAIT_S", None))
        station_module.LOCK_WAIT_S = 0.5
        second, why = station_module.Station(), None
        try:
            await second.start()
        except RuntimeError as err:
            why = str(err)
        else:
            self.addAsyncCleanup(second.stop)
        self.assertIsNotNone(why, "a second server started on the same state folder")
        self.assertIn(str(self.station.state_dir), why)
        with socket.socket() as s:                              # the command line says so, and ends (after the
            s.bind(("127.0.0.1", 0))                            # 10 s a restart may take)
            port = s.getsockname()[1]
        src = os.path.dirname(os.path.dirname(os.path.abspath(xiaolab_daq_gui.__file__)))
        out = await asyncio.to_thread(subprocess.run, [sys.executable, "-m", "xiaolab_daq_gui.web", "serve", "--port",
                                                       str(port)], capture_output=True, text=True, timeout=60,
                                      env={**os.environ, "PYTHONPATH": src})
        self.assertEqual(out.returncode, 1, out.stderr[-800:])
        self.assertIn(f"uses the state folder {self.station.state_dir}", out.stderr)
        station_module.LOCK_WAIT_S = 10.0                       # a restart: the new server waits for the old one
        third = station_module.Station()
        starting = asyncio.create_task(third.start())
        await asyncio.sleep(1)
        self.assertFalse(starting.done())
        await self.client.close()                               # the old one stops ...
        await asyncio.wait_for(starting, 15)                    # ... and the new one starts
        await third.stop()
