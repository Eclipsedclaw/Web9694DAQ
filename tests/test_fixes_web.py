"""One test for each defect found by the debug check of 2026-11-13 in the server (reports/xiaolab_debug_report.md),
each failing on the code before its fix. The IDs are the report's (S: system test, L/A: review, I: integration)."""

import json
import os

from tests.test_web import CHANGE, WebTestCase


class FuzzFixTests(WebTestCase):
    """System test B (the fuzzer): odd requests got a 500 (an unhandled exception) instead of a clear 4xx."""

    async def status(self, method, path, headers=None, **kw):
        r = await self.client.request(method, path, headers={**CHANGE, **(headers or {})}, **kw)
        return r.status, await r.text()

    async def test_s1_deep_json(self):
        await self.login("admin1")
        deep = b"[" * 100000
        for method, path in (("POST", "/api/login"), ("PUT", "/api/config"), ("POST", "/api/run/start"),
                             ("POST", "/api/sequence/plan"), ("PUT", "/api/settings"), ("POST", "/api/files/close")):
            status, text = await self.status(method, path, data=deep, headers={**CHANGE, "Content-Type": "application/json"})
            self.assertEqual(status, 400, (path, text[:120]))

    async def test_s2_s3_config_paths(self):
        await self.login("oper1")
        for bad in (True, -1, 1.5, [1], {"a": 1}):
            status, text = await self.status("POST", "/api/config/save", json={"path": bad})
            self.assertEqual(status, 400, (bad, text[:120]))
        status, text = await self.status("POST", "/api/config/save", json={"path": os.path.join(self.root, "x" * 300)})
        self.assertEqual(status, 400, text[:120])                 # a name too long: said so, no 500
        for bad in ("", " ", self.root, os.path.join(self.root, "nothing.conf"), "x" * 5000, None, 5):
            status, text = await self.status("POST", "/api/config/open", json={"path": bad})
            self.assertIn(status, (400, 404), (bad, text[:120]))
        self.assertEqual(self.station.cfg_path, self.conf)          # none of them changed what is open

    async def test_s4_settings_changes(self):
        await self.login("admin1")
        for bad in (True, 5, "x", [1, 2]):
            status, text = await self.status("PUT", "/api/settings", json={"changes": bad})
            self.assertEqual(status, 400, (bad, text[:120]))

    async def test_s5_timestamps_far_time(self):
        from tests.test_web import write_dat
        dat = os.path.join(self.root, "data", "run00095.dat")
        write_dat(dat, [(10010, 1000 * k, 0) for k in range(5)])
        for at in ("1e12", "999999999999", "1e300"):
            r = await self.client.get("/api/files/timestamps", params={"path": dat, "at": at})
            self.assertEqual(r.status, 200, (at, await r.text()))
            self.assertEqual((await r.json())["mark"], 4)          # after the last waveform: the last page

    async def test_s6_tools_cancel_id(self):
        for bad in (None, [], {}, "x", True, 1.5):
            status, text = await self.status("POST", "/api/tools/cancel", json={"id": bad})
            self.assertEqual(status, 400, (bad, text[:120]))

    async def test_s7_status_codes(self):
        r = await self.client.get("/api/files/info")
        self.assertEqual(r.status, 400)                            # no path: a bad request, not "forbidden"
        r = await self.client.post("/api/password", json={"old": "a", "new": "b"}, headers=CHANGE)
        self.assertEqual(r.status, 401)                            # not signed in


class ScenarioFixTests(WebTestCase):
    """System test C (whole runs through the server)."""

    async def run_state(self):
        r = await self.client.get("/api/state")
        return await r.json()

    async def test_s10_unwritable_run_folder(self):
        """run.json cannot be written at the end (a full disk, a quota, a folder made read-only): the run used to stay
        'active' for ever, with 'error while following the run' every 2 s and no new run possible."""
        import asyncio
        import stat
        self.station.cfg.global_config.daqruntime = 2
        await self.login("oper1")
        r = await self.client.post("/api/run/start", headers=CHANGE)
        run_dir = (await r.json())["run_dir"]

        async def running():
            return (await self.run_state())["run"].get("phase") == "running"
        await self.wait(running, 30, "the run going")
        os.chmod(run_dir, stat.S_IRUSR | stat.S_IXUSR)
        try:
            async def ended():
                return not (await self.run_state())["run"]["active"]
            await self.wait(ended, 30, "the end of the run")
            last = (await self.run_state())["run"]["last"]
            self.assertTrue(any("run.json" in e for e in last["errors"]), last["errors"])
            kept = os.path.join(self.station.state_dir, "unsaved_runs")
            self.assertTrue(os.listdir(kept))                            # the summary is kept in the state folder
        finally:
            os.chmod(run_dir, 0o755)
        self.assertFalse(os.path.exists(self.station.runs._current_file()))
        r = await self.client.post("/api/run/start", headers=CHANGE)      # the next run can start
        self.assertEqual(r.status, 200, await r.text())

    async def test_s9_one_open_per_file(self):
        """Several requests for a file that is not open yet each read the whole file and built its index (6 requests
        on run 50 at once took 106 s and that much memory 6 times); now the first reads it and the others wait."""
        import asyncio
        import time
        from tests.test_web import write_dat
        from xiaolab_daq_gui.web import files as files_module
        dat = os.path.join(self.root, "data", "run00094.dat")
        write_dat(dat, [(10010 + c, 100 * k, 0) for k in range(3000) for c in range(8)], nsamps=16)
        made = []
        real = files_module.OpenFile.__init__

        def counting(this, path):           # as slow as a big file over the network: the requests overlap
            made.append(path)
            time.sleep(0.3)
            real(this, path)
        files_module.OpenFile.__init__ = counting
        try:
            q = {"path": dat}
            out = await asyncio.gather(
                self.client.get("/api/files/info", params=q),
                self.client.get("/api/files/waveforms", params={**q, "board": "1", "trigger": "3", "bins": "50"}),
                self.client.get("/api/files/timestamps", params={**q, "page": "2"}),
                self.client.get("/api/files/overview", params=q))
        finally:
            files_module.OpenFile.__init__ = real
        self.assertEqual([r.status for r in out], [200] * 4)
        self.assertEqual(len(made), 1, made)

    async def test_i1_last_log_after_restart(self):
        """After a server restart the page showed the last run's result but an empty testDAQ output."""
        self.station.cfg.global_config.daqruntime = 2
        await self.login("oper1")
        await self.client.post("/api/run/start", headers=CHANGE)

        async def ended():
            s = await self.run_state()
            return not s["run"]["active"] and s["run"]["last"] is not None
        await self.wait(ended, 40, "the end of the run")
        before = [line[1] for line in (await self.run_state())["log"]]
        await self.client.close()
        self.client = await self.start_server()
        after = [line[1] for line in (await self.run_state())["log"]]
        self.assertTrue(after)
        self.assertEqual(after[-5:], before[-5:])

    async def test_i2_shutdown_closes_pages(self):
        """A server that stops closes the pages' live connections at once (they used to stay open for the shutdown
        time, the page showing 'connected' while every request failed)."""
        import asyncio
        import time
        import aiohttp
        ws = await self.client.ws_connect("/api/events")
        await ws.receive_json()                                  # the hello
        t0 = time.monotonic()
        closing = asyncio.create_task(self.client.app.shutdown())
        msg = await asyncio.wait_for(ws.receive(), 20)        # wrong: it stays open until the server ends
        await closing
        self.assertIn(msg.type, (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING))
        self.assertLess(time.monotonic() - t0, 10)            # at once when right; room for a busy computer (F20)


class ReviewFixTests(WebTestCase):
    """The independent reviews (A: requests and security, L: the run's life)."""

    async def put(self, path, data):
        r = await self.client.put(path, json=data, headers=CHANGE)
        return r.status, await r.text()

    async def post(self, path, data=None):
        r = await self.client.post(path, json=data or {}, headers=CHANGE)
        return r.status, await r.text()

    async def test_a1_save_targets_and_strings(self):
        """Save wrote any file the service account may write (users.json, a .dat file, a run's record), and a
        string with a line end could put a line of its own into it (an ssh key)."""
        await self.login("oper1")
        st = self.station
        os.makedirs(os.path.join(os.path.expanduser("~"), ".ssh"), exist_ok=True)
        dat = os.path.join(self.root, "data", "run00093.dat")
        open(dat, "wb").close()
        for bad in (os.path.join(os.path.expanduser("~"), ".ssh", "authorized_keys"),
                    os.path.join(os.path.expanduser("~"), ".ssh", "x.conf"),
                    os.path.join(str(st.state_dir), "users.conf"), dat, dat[:-4] + ".conf",
                    os.path.join(self.root, "notes.txt")):
            status, text = await self.post("/api/config/save", {"path": bad})
            self.assertEqual(status, 400, (bad, text))
        self.assertTrue(os.path.getsize(dat) == 0)
        c = json.loads((await (await self.client.get("/api/config")).text()))["config"]
        c["global"]["rawdataFileDir"] = 'x";\nssh-ed25519 AAAA me\n#'
        status, _ = await self.put("/api/config", {"config": c})
        self.assertEqual(status, 400)
        status, text = await self.post("/api/config/save", {"path": os.path.join(self.root, "ok.conf")})
        self.assertEqual(status, 200, text)

    async def test_a3_a19_login_names_and_version(self):
        r = await self.client.post("/api/login", json={"name": "x" * 100000, "password": "y"}, headers=CHANGE)
        self.assertEqual(r.status, 401)
        self.assertFalse(any(len(k) > 40 for k in self.client.app["login_fails"]))
        self.assertFalse(any("xxxxx" in str(a.get("detail")) for a in self.station.activity_log))
        self.assertGreater(self.station.cfg_version, 1000)        # not 1 after every start (A19)

    async def test_a9_fifo_refused(self):
        fifo = os.path.join(self.root, "data", "pipe.dat")
        os.mkfifo(fifo)
        r = await self.client.get("/api/files/info", params={"path": fifo}, timeout=10)
        self.assertEqual(r.status, 403)

    async def test_a10_guests_off_closes_their_pages(self):
        import asyncio
        import aiohttp
        ws = await self.client.ws_connect("/api/events")
        await ws.receive_json()
        self.station.update_settings({"guests": False}, "admin1", True)
        for _ in range(20):
            msg = await asyncio.wait_for(ws.receive(), 5)
            if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING):
                break
        else:
            self.fail("the guest's page was not closed")

    async def test_a11_password_change_ends_old_sessions(self):
        await self.login("view1")
        self.assertEqual((await (await self.client.get("/api/me")).json())["user"], "view1")
        self.station.accounts.set_password("view1", "a new password 1")        # as the command line does
        self.assertIsNone((await (await self.client.get("/api/me")).json())["user"])

    async def test_a15_programs_for_admins_only(self):
        await self.login("oper1")
        for key in ("testdaq", "raw2root", "analysis_python", "root_setup", "scripts_dir"):
            status, _ = await self.put("/api/settings", {"changes": {key: "/bin/true"}})
            self.assertEqual(status, 403, key)
        status, _ = await self.put("/api/settings", {"changes": {"refresh_ms": 300}})
        self.assertEqual(status, 200)
        await self.login("admin1")
        status, _ = await self.put("/api/settings", {"changes": {"testdaq": "/bin/true"}})
        self.assertEqual(status, 200)

    async def test_a16_output_folder_link(self):
        users = os.path.join(self.station.settings.runs_folder(), "users")
        os.makedirs(users, exist_ok=True)
        os.symlink(str(self.station.state_dir), os.path.join(users, "guest"))
        with open(os.path.join(str(self.station.state_dir), "x.png"), "w") as f:
            f.write("secret")
        r = await self.client.get("/api/tools/output", params={"path": "x.png"})
        self.assertEqual(r.status, 403)

    async def test_a17_a21_settings_and_open(self):
        await self.login("admin1")
        for changes in ({"refresh_ms": None}, {"refresh_ms": 2.9}, {"refresh_ms": "1e999"}, {"data_dirs": 5},
                        {"simulator_options": ["a"]}, {"use_simulator": 1}):
            status, text = await self.put("/api/settings", {"changes": changes})
            self.assertEqual(status, 400, (changes, text))
        big = os.path.join(self.root, "big.conf")
        with open(big, "w") as f:
            f.write("#" * (2 << 20))
        status, _ = await self.post("/api/config/open", {"path": big})
        self.assertEqual(status, 400)

    async def test_a20_queue_caps(self):
        from xiaolab_daq_gui.web import converter
        dat = os.path.join(self.root, "data", "run00092.dat")
        open(dat, "wb").close()
        self.station.converter.queue = [{"dat": f"/x/{k}.dat", "by": "guest", "kind": "convert"}
                                        for k in range(converter.MAX_WAITING_PER_USER)]
        status, text = await self.post("/api/root/convert", {"path": dat})
        self.assertEqual(status, 409, text)
        self.station.converter.queue = []

    async def test_a13_a25_start_safely(self):
        self.assertIn(" -P -m xiaolab_daq_gui.web", open(os.path.join(os.path.dirname(__file__), "..", "run_web.sh")).read())
        from xiaolab_daq_gui.web import cli
        with self.assertRaises(SystemExit):
            cli.main(["serve", "--host", "0.0.0.0", "--port", "1"])

    async def test_l5_second_stop_and_l14_problems(self):
        import asyncio
        self.station.cfg.global_config.daqruntime = 30
        await self.login("oper1")
        await self.post("/api/run/start")

        async def running():
            return (await (await self.client.get("/api/state")).json())["run"].get("phase") == "running"
        await self.wait(running, 30, "the run going")
        self.assertEqual((await self.post("/api/run/stop"))[0], 200)
        self.assertEqual((await self.post("/api/run/stop"))[0], 200)       # sent once only (a second SIGTERM ...)

        async def ended():
            return not (await (await self.client.get("/api/state")).json())["run"]["active"]
        await self.wait(ended, 30, "the end")
        last = (await (await self.client.get("/api/state")).json())["run"]["last"]
        self.assertEqual((last["phase"], last["stop_requested"]), ("finished", True))   # ... ended it as failed

    async def test_l7_l10_restart_records(self):
        runs = self.station.settings.runs_folder()
        for name, mtime in (("20261101_100000", 2000), ("20261102_100000", 1000)):
            d = os.path.join(runs, name)
            os.makedirs(d)
            save_cfg = os.path.join(d, "testdaq.conf")
            from xiaolab_daq_gui.core.daqconfig import save_config
            save_config(self.station.cfg, save_cfg)
            with open(os.path.join(d, "run.json"), "w") as f:
                json.dump({"phase": "finished", "started": "not a time", "data_files": []}, f)
            os.utime(os.path.join(d, "run.json"), (mtime, mtime))
        with open(os.path.join(str(self.station.state_dir), "current_run.json"), "w") as f:
            json.dump({"run_dir": os.path.join(runs, "20261102_100000_gone"), "wrapper_pid": 1}, f)
        await self.client.close()
        self.client = await self.start_server()                            # starts, whatever the records say
        last = (await (await self.client.get("/api/state")).json())["run"]["last"]
        self.assertTrue(last["run_dir"].endswith("20261102_100000"))       # the newest by its name, not its mtime

    async def test_l11_sequence_with_bad_options(self):
        await self.login("admin1")
        await self.put("/api/settings", {"changes": {"simulator_options": "--seed 'unclosed"}})
        status, _ = await self.post("/api/sequence/start", {"kind": "repeat", "count": 2, "duration_s": 1})
        self.assertEqual(status, 409)
        seq = (await (await self.client.get("/api/state")).json())["sequence"]
        self.assertNotEqual(seq["state"], "running")
