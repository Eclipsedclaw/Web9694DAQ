"""Card D7Q6, group 3b (file access and writes) of the full check of v1.0.41 (report 261230_web9694daq_check: the
reviewers' IDs D12, B13, B14, D2, B6, and the overflows O1, O2), each test failing on the code before its fix."""

import json
import os
import stat
import sys
from pathlib import Path
from unittest import mock

from xiaolab_daq_gui.core.daqconfig import ConfigError, check_config, config_from_text, save_config
from xiaolab_daq_gui.web.files import DataFiles, FileAccessError
from xiaolab_daq_gui.web.settings import ServerSettings, load_settings, save_settings, settings_path
from tests.test_core import lab_config
from tests.test_d7q6_runs import disk
from tests.test_web import CHANGE, WebTestCase, write_dat

SECRET = "hunter2Secret"            # a line of a file that is not a configuration, e.g. a key or a password


class DataFolderTests(WebTestCase):
    async def test_d12_whole_computer_never_a_data_folder(self):
        """D12: a data folder written "//" or /proc/self/root (or a link to /) passed the "never /" rule, which compared
        abspath, so guests could open every file the service account reads. Settings refuse it now, and one saved
        before is left out of the list, and out of the "inside a data folder" test."""
        await self.login("oper1")
        link = os.path.join(self.root, "to_root")
        os.symlink("/", link)
        for bad in ("//", "/proc/self/root", link, "/", "/proc/1/root"):
            r = await self.client.put("/api/settings", json={"changes": {"data_dirs": [bad]}}, headers=CHANGE)
            self.assertEqual(r.status, 400, bad)
            self.assertIn("data_dirs: " + bad, (await r.json())["error"])
        self.assertEqual(self.station.settings.data_dirs, [os.path.join(self.root, "data")])     # nothing saved
        good = os.path.join(self.root, "more")
        os.makedirs(good)
        r = await self.client.put("/api/settings", json={"changes": {"data_dirs": [good]}}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        self.station.settings.data_dirs = ["//", "/proc/self/root", link, good]      # saved by an older version
        self.station._roots_cache = None
        roots = [path for _, path in self.station.data_roots()]
        self.assertIn(good, roots)
        self.assertFalse({"//", "/proc/self/root", link} & set(roots), roots)
        for files in (self.station.files, DataFiles(lambda: [("data", "//"), ("data", "/proc/self/root"),
                                                             ("data", link)])):
            with self.assertRaises(FileAccessError):
                files.check("/etc", want_file=False)
        await self.logout()
        r = await self.client.get("/api/files/list", params={"dir": "/etc"})     # a guest
        self.assertEqual(r.status, 403, await r.text())


class ReadingErrorTests(WebTestCase):
    async def test_b13_errors_name_the_line_not_the_text(self):
        """B13: an error of Open… quoted the file it read (20 characters, a word, a value), so an operator could read
        pieces of any file the service account reads. The errors now give the line and the kind of problem; a name
        only when it is a setting of a configuration."""
        s = SECRET
        cases = {f"api_key: {s};\n": "line 1: expected a value, found a name",
                 f"user = 1;\npassword = ${s};\n": "line 2: a character a testdaq.conf does not use",
                 f'token = "{s}\n': "line 1: text in quotes that is not closed",
                 f"{s} {s}\n": "line 1: expected '=', found a name",
                 f"{s} = 1;\n{s} = 2;\n": "line 2: a setting is set a second time",
                 f"x = 1;\n{s} = (": "line 2: expected a value, found the end of the file",
                 f'global_config = {{ daqruntime = "{s}"; }};\nboard_config = ();\n':
                     "global_config.daqruntime: testDAQ reads a whole number here",
                 f'global_config = {{ }};\nboard_config = ({{ brdID = 1; IP = 7{len(s)}; }});\n':
                     "board 1.IP: testDAQ reads text in double quotes here",
                 f'global_config = {{ }};\nboard_config = ({{ brdID = 1; IP = "{s}"; pulse_lim = 9{len(s)}99999; }});\n':
                     "board 1.pulse_lim is outside"}
        for text, said in cases.items():
            with self.assertRaises(ConfigError, msg=text) as caught:
                config_from_text(text)
            self.assertIn(said, str(caught.exception))
            self.assertNotIn(s, str(caught.exception))
            self.assertNotIn(str(len(s)), str(caught.exception))
        with self.assertRaisesRegex(ConfigError, r"^line 3: daqruntime is set a second time"):     # a setting: named
            config_from_text("global_config = {\n daqruntime = 1;\n daqruntime = 2; };")
        await self.login("oper1")
        path = os.path.join(self.root, "keys.txt")
        with open(path, "w") as f:
            f.write(f"# the keys\npassword = {s};\n")
        r = await self.client.post("/api/config/open", json={"path": path}, headers=CHANGE)
        self.assertEqual(r.status, 400, await r.text())
        self.assertIn("line 2: expected a value, found a name", (await r.json())["error"])
        self.assertNotIn(s, await r.text())


class ShellFolderTests(WebTestCase):
    def shell_errors(self, cfg, base):
        return [p.message for p in check_config(cfg, check_paths=False, base=base)
                if p.where == "global.rawdataFileDir" and p.level == "error" and "shell" in p.message]

    async def test_b14_resolved_raw_folder_checked(self):
        """B14: the shell check looked at the raw data folder as written, so a relative one ("raw") of a configuration
        in a folder such as "my confs" or "a;b" passed, and testDAQ got the full path, which its shell cuts or runs.
        The folder testDAQ gets is checked now; normal folders start as before."""
        cfg = lab_config()
        cfg.global_config.rawdataFileDir, cfg.global_config.daqruntime = "raw", 4
        for name in ("my confs", "a;b", "x$(id)", "c#1"):
            self.assertTrue(self.shell_errors(cfg, os.path.join(self.root, name)), name)
        self.assertEqual(self.shell_errors(cfg, os.path.join(self.root, "confs")), [])
        await self.login("oper1")
        for name, status in (("my confs", 409), ("confs", 200)):
            os.makedirs(os.path.join(self.root, name, "raw"))
            path = os.path.join(self.root, name, "test.conf")
            save_config(cfg, path)
            r = await self.client.post("/api/config/open", json={"path": path}, headers=CHANGE)
            self.assertEqual(r.status, 200, await r.text())
            r = await self.client.post("/api/run/start", json={}, headers=CHANGE)
            self.assertEqual(r.status, status, await r.text())
        self.assertIn("my confs/raw: it must not contain blanks", self.shell_errors(cfg, os.path.join(self.root,
                                                                                                    "my confs"))[0])
        self.assertEqual((await self.client.post("/api/run/stop", headers=CHANGE)).status, 200)

        async def ended():
            return self.station.runs.active is None
        await self.wait(ended, 30, "the end of the run")


class OverflowTests(WebTestCase):
    async def test_o1_settings_number_too_large_for_a_float(self):
        """O1: a whole number too large for a float (9**400) raised OverflowError in the settings' check: a bare 500
        on Save of the Settings page, and in web.json it escaped the fallback, so the server did not start."""
        await self.login("admin1")
        for key, said in (("refresh_ms", "refresh_ms must be from 100 to 5000"),
                          ("event_window_ns", "event_window_ns must be from 2 to 1000000")):
            r = await self.client.put("/api/settings", json={"changes": {key: 9 ** 400}}, headers=CHANGE)
            self.assertEqual(r.status, 400, await r.text())
            self.assertEqual((await r.json())["error"], said)
        path = os.path.join(self.root, "web_huge.json")
        with open(path, "w") as f:
            json.dump({"refresh_ms": 9 ** 400, "finish_read_s": -9 ** 400, "event_window_ns": 9 ** 400,
                       "guests": "maybe", "runs_dir": "/x/runs"}, f)
        s = load_settings(Path(path))                    # what the server's start reads: the defaults, as for the
        self.assertEqual((s.refresh_ms, s.finish_read_s, s.event_window_ns, s.guests, s.runs_dir),   # other bad values
                         (500, 10, 1_000_000, True, "/x/runs"))

    async def test_o2_configuration_number_too_large_for_a_float(self):
        """O2: the same number in a configuration edit (daqruntime, a threshold) gave a bare 500."""
        await self.login("oper1")
        for change in (lambda c: c["global"].update(daqruntime=9 ** 400),
                       lambda c: c["boards"][0]["thresholds"].__setitem__(0, -9 ** 400)):
            c = await (await self.client.get("/api/config")).json()
            change(c["config"])
            r = await self.client.put("/api/config", json={"config": c["config"], "base": c["version"]},
                                      headers=CHANGE)
            self.assertEqual(r.status, 400, await r.text())
            self.assertIn("must be a whole number", (await r.json())["error"])
        c = await (await self.client.get("/api/config")).json()       # a number that fits is taken as before
        c["config"]["global"]["daqruntime"] = 77
        r = await self.client.put("/api/config", json={"config": c["config"], "base": c["version"]}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        self.assertEqual(self.station.cfg.global_config.daqruntime, 77)


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class SettingsFileTests(WebTestCase):
    async def test_b6_web_json_private(self):
        """B6: web.json was written group-readable, in a folder made group-writable under UMask 0002, so a group member
        could set the programs the service runs (testdaq, raw2root). It is 0600 now, its new folder 0700; a folder of
        the service account's that exists loses group and other write; another account's folder is left as it is."""
        self.addCleanup(os.umask, os.umask(0o002))
        folder = os.path.join(self.root, "config_new", "xiaolab_daq_gui")
        path = Path(folder) / "web.json"
        save_settings(ServerSettings(refresh_ms=300), path)
        self.assertEqual((mode(folder), mode(path)), (0o700, 0o600))
        self.assertEqual(json.loads(path.read_text())["refresh_ms"], 300)
        os.chmod(folder, 0o777)
        with mock.patch.object(os, "getuid", return_value=os.getuid() + 1):     # as if another account's folder
            save_settings(ServerSettings(), path)
        self.assertEqual((mode(folder), mode(path)), (0o777, 0o600))
        save_settings(ServerSettings(), path)
        self.assertEqual(mode(folder), 0o755)
        await self.login("admin1")                                  # Save on the Settings page
        os.chmod(settings_path(), 0o644)
        os.chmod(settings_path().parent, 0o775)
        r = await self.client.put("/api/settings", json={"changes": {"refresh_ms": 300}}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        self.assertEqual((mode(settings_path().parent), mode(settings_path())), (0o755, 0o600))
        self.assertEqual(load_settings().refresh_ms, 300)


class WorkFolderTests(WebTestCase):
    async def idle(self):
        return not self.station.converter.busy()

    async def test_d2_logs_never_through_a_link(self):
        """D2: the work folders were made group-writable under UMask 0002 (the lab's), and the conversion and build
        logs in them were opened through links: a group member's link made the service account append to its own
        files. A link (raw2root.log, eventbuild.log, raw2root_new's info.txt) is now never written through: the job
        does not run and says why, and the link stays. The folders the server makes have no group write."""
        self.addCleanup(os.umask, os.umask(0o002))
        conv, raw2root = self.station.converter, self.station.settings.raw2root
        dat = os.path.join(self.root, "data", "run00093.dat")
        write_dat(dat, [(10010 + k % 2, 1000 * k, 0) for k in range(200)])
        victim = os.path.join(self.root, "victim.txt")          # stands for a file of the service account's
        with open(victim, "w") as f:
            f.write("keep\n")
        shared = os.path.join(self.root, "shared")              # a work folder made group-writable before
        os.makedirs(shared, mode=0o775)
        links = [os.path.join(shared, name) for name in ("raw2root.log", "eventbuild.log")]
        for link in links:
            os.symlink(victim, link)
        conv.add([dat], shared, raw2root)
        conv.add_builds([dat], shared, 1000)
        await self.wait(self.idle, 30, "the jobs")
        os.remove(links[0])
        os.symlink(victim, os.path.join(shared, "info.txt"))   # raw2root_new would write it through the link
        conv.add([dat], shared, raw2root)
        await self.wait(self.idle, 30, "the job")
        for result, link in zip(list(conv.history)[-3:], links + [os.path.join(shared, "info.txt")]):
            self.assertEqual(result["status"], "failed", result)
            self.assertEqual(result["message"], f"{link} is a link, not a plain file, or a file of another account: "
                                                "the server never writes through one, so this job did not run")
        with open(victim) as f:
            self.assertEqual(f.read(), "keep\n")
        self.assertTrue(os.path.islink(links[1]) and os.path.islink(os.path.join(shared, "info.txt")))
        self.assertEqual(mode(shared), 0o775)                   # a folder that was there keeps its mode
        with disk(free=150e9):                                  # a guest builds events: as before, in folders of
            r = await self.client.post("/api/root/build", json={"path": dat}, headers=CHANGE)    # the server's own
            self.assertEqual(r.status, 200, await r.text())
            await self.wait(self.idle, 60, "the events")
        self.assertEqual(conv.history[-1]["status"], "ok", conv.history[-1])
        users = os.path.join(self.root, "runs", "users")
        for folder in (users, os.path.join(users, "guest"), os.path.join(users, "guest", "convert")):
            self.assertEqual(mode(folder), 0o755, folder)
        log = os.path.join(users, "guest", "convert", "eventbuild.log")
        self.assertEqual(mode(log), 0o664)                      # 0666 less the umask, as before
        with open(log) as f:
            self.assertIn("run00093.dat: ok", f.read())
        scripts = os.path.join(self.root, "scripts")            # an analysis job: its output folder
        os.makedirs(scripts)
        with open(os.path.join(scripts, "analyze_baseline.py"), "w") as f:
            f.write("print('done')\n")
        s = self.station.settings
        s.scripts_dir, s.analysis_python, s.root_setup = scripts, sys.executable, ""
        r = await self.client.post("/api/tools/run", json={"kind": "baseline", "path": dat[:-4] + "_events.root"},
                                   headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        job_id = (await r.json())["id"]

        async def done():
            return self.station.tools.jobs[job_id]["status"] in ("done", "failed")
        await self.wait(done, 30, "the analysis job")
        self.assertEqual(self.station.tools.jobs[job_id]["status"], "done", self.station.tools.jobs[job_id])
        self.assertEqual(mode(os.path.join(users, "guest", "run00093_events_baseline")), 0o755)
        await self.login("oper1")                               # and a run's own folder
        r = await self.client.post("/api/run/start", json={}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        self.assertEqual(mode((await r.json())["run_dir"]), 0o755)
        self.assertEqual((await self.client.post("/api/run/stop", headers=CHANGE)).status, 200)

        async def ended():
            return self.station.runs.active is None
        await self.wait(ended, 30, "the end of the run")
