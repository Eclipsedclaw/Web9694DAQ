"""Card D7Q6 (2026-12-30): the configuration group of the full check of v1.0.41 (report 261230_web9694daq_check,
items 1.3, 1.4, 1.7, 1.9, 2.1 and 2.6; the reviewer's IDs B1-B5, B15, D1, D3 in brackets), each test failing on the
code before its fix."""

import os
import shutil
import threading
import unittest
from dataclasses import asdict

from xiaolab_daq_gui.core.daqconfig import (BoardConfig, ConfigError, check_config, config_to_text, load_config,
                                             save_config)
from xiaolab_daq_gui.web.settings import ServerSettings, load_settings, save_settings
from xiaolab_daq_gui.web.station import default_config
from tests.test_core import LAB_CONF
from tests.test_web import CHANGE, STATIC, TMP, WebTestCase

GBK = "# 数据 源\n".encode("gbk")              # a note in GBK: not UTF-8 (0xCA 0xFD is no UTF-8 letter)


def page_script(name: str) -> str:
    with open(STATIC / "js" / name, encoding="utf-8") as f:
        return f.read()


def block(source: str, start: str) -> str:
    """The code of a page script from `start` to the brace that closes the first block after it (a function, or a
    handler's body)."""
    i = source.index(start)
    depth = 0
    for k in range(source.index("{", i), len(source)):
        depth += {"{": 1, "}": -1}.get(source[k], 0)
        if depth == 0:
            return source[i:k + 1]
    raise ValueError(f"{start!r} does not end")


class EmptyFieldTests(unittest.TestCase):
    """1.3 (B4): a number field left empty, e.g. while a threshold is retyped, was sent as 0 (Number("") is 0): the
    channel then triggers on noise, and the Check said nothing."""

    def low(self, cfg):
        return [p for p in check_config(cfg, check_paths=False) if "below 10" in p.message]

    def test_1_3_low_thresholds_warned(self):
        cfg = default_config()
        cfg.global_config.trigmode = 0
        cfg.boards[0].thresholds[3] = 0                        # a field left empty, as the page sent it
        cfg.boards[1].thresholds = [5] * 8
        cfg.boards[1].channelenable = 0x0F                     # ch4-ch7 not read out: their thresholds do not matter
        low = self.low(cfg)
        self.assertEqual(len(low), 1)                          # one warning for all of them
        self.assertEqual((low[0].level, low[0].where), ("warning", "board 1.ch3_threshold"))
        self.assertIn("5 thresholds below 10", low[0].message)
        cfg.global_config.trigmode = 2
        self.assertEqual(len(self.low(cfg)), 1)
        for mode in (1, 3):                                    # these modes use no threshold
            cfg.global_config.trigmode = mode
            self.assertEqual(self.low(cfg), [], mode)
        cfg.global_config.trigmode = 0
        cfg.boards[0].thresholds[3] = 10
        cfg.boards[1].thresholds = [10] * 8
        self.assertEqual(self.low(cfg), [])

    def test_1_3_empty_field_not_sent(self):
        """The page takes nothing from an empty or half-typed number field ("-" or "1e" give the value "" too): the
        Configuration page's fields (thresholds, brdID, the window, the run time), its "Set all thresholds…" dialog,
        and the Settings page's number fields (finish_read_s was saved as 0). The project has no browser tests (F7),
        so this reads the page's code, as test_chinese_texts does."""
        config, settings = page_script("pages/config.js"), page_script("pages/settings.js")
        number = block(config, "function number(")
        dialog = block(config, "async function setAllThresholds(")
        field = block(settings, 'const el = h("input.input", {')
        for name, code in (("config.js number()", number), ("config.js setAllThresholds()", dialog),
                           ("settings.js number field", field)):
            with self.subTest(name):
                self.assertRegex(code, r'[!=]==\s*""', "no test for an empty field")
                self.assertIn("validity.badInput", code, "no test for a half-typed number")
        self.assertRegex(number, r"if \(ok\) \{ set\(")          # the value goes only when the field holds a number
        self.assertRegex(field, r"if \(ok\) mark\(")


class RunFolderCheckTests(unittest.TestCase):
    """1.4 (B2): a raw data folder inside a run's folder makes the new runs inside that run, where the live analysis
    and the cleanup never look; the Check said nothing (the old run's files even gave the next number)."""

    def test_1_4_check_refuses_raw_folder_in_a_run(self):
        cfg = default_config()
        cfg.global_config.writeRawFile = 1

        def found(base=None):
            return [(p.level, p.message) for p in check_config(cfg, check_paths=False, base=base)
                    if p.where == "global.rawdataFileDir"]
        for raw in ("/data/raw/run00470/dat", "/data/raw/run00470", "/data/raw/run00470_20261228_183620/dat/sub"):
            cfg.global_config.rawdataFileDir = raw
            got = found()
            self.assertEqual([level for level, _ in got], ["error"], raw)
            self.assertIn("take /data/raw as the raw data folder", got[0][1])
        cfg.global_config.writeRawFile = 0                     # nothing is written there: a warning only
        self.assertEqual([level for level, _ in found()], ["warning"])
        cfg.global_config.writeRawFile = 1
        for fine in ("/data/raw", "/data/run2026/raw", "/data/raw/run00470.old"):
            cfg.global_config.rawdataFileDir = fine
            self.assertEqual(found(), [], fine)
        cfg.global_config.rawdataFileDir = "raw"               # relative: from the folder of the configuration file
        self.assertEqual([level for level, _ in found("/data/raw/run00470/dat")], ["error"])


class RunFolderConfTests(WebTestCase):
    """1.4 (B2): a run's own NAME.conf, or its record testdaq.conf in the save folder, keeps the run's folder
    <raw>/runNNNNN/dat as rawdataFileDir; opened as the configuration, it made the new runs inside that run."""

    def run_conf(self, path, dat):
        with open(LAB_CONF, encoding="utf-8") as f:
            text = f.read().replace("/data/DAQ_yy_data/raw/run00470/dat", dat)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    async def test_1_4_run_conf_opened(self):
        await self.login("oper1")
        raw = os.path.join(self.root, "raw")
        dat = os.path.join(raw, "run00470", "dat")
        conf = self.run_conf(os.path.join(dat, "run00470_file0000_20261228_183637.conf"), dat)
        r = await self.client.post("/api/config/open", json={"path": conf}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        c = await r.json()
        self.assertEqual(c["config"]["global"]["rawdataFileDir"], raw)          # the raw data folder again
        self.assertEqual(c["raw_moved"], {"was": dat, "now": raw})               # for the page's note
        self.assertTrue(c["dirty"])                                              # changed, not saved
        self.assertEqual([p for p in c["problems"] if p["where"] == "global.rawdataFileDir"], [])
        record = os.path.join(self.station.settings.runs_folder(), "20261228_183620", "testdaq.conf")
        record = self.run_conf(record, dat)
        r = await self.client.post("/api/config/open", json={"path": record}, headers=CHANGE)
        self.assertEqual((await r.json())["config"]["global"]["rawdataFileDir"], raw)      # the run's record too
        mine = (await r.json())["config"]                                        # the run's folder chosen by hand:
        mine["global"]["rawdataFileDir"] = dat                                   # the Check refuses it, Start too
        r = await self.client.put("/api/config", json={"config": mine}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        refused = [p for p in (await r.json())["problems"] if p["where"] == "global.rawdataFileDir"]
        self.assertEqual([p["level"] for p in refused], ["error"])
        self.assertIn("run00470", refused[0]["message"])
        r = await self.client.post("/api/run/start", headers=CHANGE)
        self.assertEqual(r.status, 409, await r.text())
        self.assertIn("rawdataFileDir", await r.text())
        self.assertEqual(os.listdir(dat), [os.path.basename(conf)])              # nothing made inside the run


class RunRecordSaveTests(WebTestCase):
    """1.9 (B3): Save protected NAME.conf only while NAME.dat or NAME.root lay next to it; the .root goes to
    runNNNNN/root and the .dat is purged after a day or more, and Save then wrote over the run's record (its "ended"
    line and its note's history)."""

    async def test_1_9_no_save_into_a_run_folder(self):
        await self.login("oper1")
        dat = os.path.join(self.root, "raw", "run00470", "dat")
        os.makedirs(dat)
        record = os.path.join(dat, "run00470_file0000_20261228_183637.conf")    # its .dat purged, its .root elsewhere
        with open(LAB_CONF, encoding="utf-8") as f:
            text = f.read().replace("/data/DAQ_yy_data/raw/run00470/dat", dat)
        with open(record, "w", encoding="utf-8") as f:
            f.write(text)
        for path in (record, os.path.join(dat, "new.conf"), os.path.join(self.root, "raw", "run00470", "x.conf")):
            got = await (await self.client.get("/api/config/target", params={"path": path})).json()
            self.assertFalse(got["ok"], path)                                     # Save as… does not start there
            self.assertIn("the folder of run run00470", got["why"])
            r = await self.client.post("/api/config/save", json={"path": path}, headers=CHANGE)
            self.assertEqual(r.status, 400, path)
        r = await self.client.post("/api/config/open", json={"path": record}, headers=CHANGE)   # as in the report:
        self.assertEqual(r.status, 200, await r.text())                          # opened, a threshold changed, Save
        c = await r.json()
        c["config"]["boards"][0]["thresholds"][0] = 450
        r = await self.client.put("/api/config", json={"config": c["config"]}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        r = await self.client.post("/api/config/save", json={}, headers=CHANGE)
        self.assertEqual(r.status, 400, await r.text())
        with open(record, encoding="utf-8") as f:
            self.assertEqual(f.read(), text)                                      # the run's record as it was
        self.assertEqual(os.listdir(dat), [os.path.basename(record)])
        r = await self.client.post("/api/config/save", json={"path": os.path.join(self.root, "raw", "template.conf")},
                                   headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())                          # beside the run folders: as before


class TooManyBoardsTests(WebTestCase):
    """2.6 (B15): the limit of 16 boards was checked on edits only: after Open… of a file with more, every edit (also
    the Run page's "Write the .dat file" switch) answered "at most 16 boards"."""

    async def test_2_6_more_than_16_boards_refused(self):
        await self.login("oper1")
        cfg = default_config()
        cfg.boards = [BoardConfig(n + 1, f"{n + 1}.19") for n in range(18)]
        many = os.path.join(self.root, "eighteen.conf")
        save_config(cfg, many)
        boards = len(self.station.cfg.boards)
        r = await self.client.post("/api/config/open", json={"path": many}, headers=CHANGE)
        self.assertEqual(r.status, 400, await r.text())
        self.assertIn("at most 16", (await r.json())["error"])
        self.assertEqual((self.station.cfg_path, len(self.station.cfg.boards)), (self.conf, boards))   # as before
        c = await (await self.client.get("/api/config")).json()
        c["config"]["global"]["writeRawFile"] = 1
        r = await self.client.put("/api/config", json={"config": c["config"], "base": c["version"]}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())                          # the edits go on
        r = await self.client.put("/api/settings", json={"changes": {"config_file": many}}, headers=CHANGE)
        self.assertEqual(r.status, 400, await r.text())                          # nor loaded at start


def in_time(test, fn, *args):
    """fn(*args) in a thread, at most 5 s; what it returned or raised. A read of a named pipe that waits for a writer
    is let go (a writer opens and closes it) and the test fails."""
    out = []

    def run():
        try:
            out.append(("returned", fn(*args)))
        except Exception as err:
            out.append(("raised", err))
    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(5)
    if th.is_alive():
        for path in args:
            if isinstance(path, str) and os.path.exists(path) and not os.path.isfile(path):
                os.close(os.open(path, os.O_RDWR | os.O_NONBLOCK))
        th.join(5)
        test.fail(f"{fn.__name__}{args} took more than 5 s")
    return out[0]


class ReaderTests(unittest.TestCase):
    """2.1 (B1 = D1, D3): one reader for every configuration file: at most 1 MB, regular files only, nothing under /proc
    or /sys, and text that is not UTF-8 a ConfigError like any other file that is not a configuration."""

    def setUp(self):
        self.dir = os.path.abspath(os.path.join(TMP, "d7q6_reader"))
        shutil.rmtree(self.dir, ignore_errors=True)
        os.makedirs(self.dir)
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_2_1_one_bounded_reader(self):
        gbk = os.path.join(self.dir, "gbk.conf")
        with open(gbk, "wb") as f:
            f.write(GBK + config_to_text(default_config()).encode())
        with self.assertRaises(ConfigError) as caught:          # a UnicodeDecodeError, not caught at the start (B1)
            load_config(gbk)
        self.assertIn("UTF-8", str(caught.exception))
        big = os.path.join(self.dir, "big.conf")                 # e.g. a .dat chosen by mistake: it was read whole
        with open(big, "w") as f:
            f.write("#" * (2 << 20))
        self.assertIn("too large", str(in_time(self, load_config, big)[1]))
        fifo = os.path.join(self.dir, "pipe.conf")               # a named pipe: open() waited for a writer for ever
        os.mkfifo(fifo)
        self.assertIsInstance(in_time(self, load_config, fifo)[1], ConfigError)
        for system in ("/proc/self/status", "/proc/self/pagemap", "/sys/kernel/uevent_seqnum"):
            if os.path.exists(system):                           # size 0 or 4096 shown; pagemap reads on for ever
                how, got = in_time(self, load_config, system)
                self.assertEqual(how, "raised", system)
                self.assertIn("(/proc, /sys)", str(got), system)
        good = os.path.join(self.dir, "good.conf")               # a configuration still reads as before
        save_config(default_config(), good, note="源 at 10 cm")
        with open(good, "rb") as f:
            text = f.read()
        with open(good, "wb") as f:
            f.write(text.replace(b"\n", b"\r\n"))                # line ends of another computer
        self.assertEqual(load_config(good)[0], default_config())


class StartFileTests(WebTestCase):
    """2.1 + 1.7 (B1 = D1, B5): the setting "testdaq.conf loaded at start" (Settings) was saved first and its file
    loaded quietly: a file in another encoding then made the server fail at every start; "~/x.conf", a relative path
    or a file that does not load left the built-in defaults (8 boards, the .dat file not written) after a restart."""

    async def put_settings(self, changes):
        r = await self.client.put("/api/settings", json={"changes": changes}, headers=CHANGE)
        return r.status, await r.text()

    def write(self, name, data: bytes):
        path = os.path.join(self.root, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def home_conf(self, runtime):
        """A configuration in the home folder of the service (in the tests: in .test_tmp)."""
        path = os.path.join(os.path.expanduser("~"), "d7q6_start.conf")
        cfg = default_config()
        cfg.global_config.daqruntime = runtime
        save_config(cfg, path)
        self.addCleanup(os.remove, path)
        return path

    async def test_2_1_setting_checked_before_saved(self):
        await self.login("oper1")
        gbk = self.write("gbk.conf", GBK + config_to_text(default_config()).encode())
        status, text = await self.put_settings({"config_file": gbk})
        self.assertEqual(status, 400, text)
        self.assertEqual((self.station.settings.config_file, load_settings().config_file), (self.conf, self.conf))
        big = self.write("big.conf", b"#" * (2 << 20))
        for bad in ("test.conf", "", os.path.join(self.root, "nothing.conf"), big, "/proc/self/status",
                    os.path.join(self.root, "raw")):
            status, text = await self.put_settings({"config_file": bad})
            self.assertEqual(status, 400, (bad, text))
            self.assertIn("not saved", text, bad)
        self.assertEqual((self.station.settings.config_file, load_settings().config_file), (self.conf, self.conf))
        fifo = os.path.join(self.root, "pipe.conf")              # refused at once: it blocked the whole server
        os.mkfifo(fifo)
        status, _ = await self.put_settings({"config_file": fifo})
        self.assertEqual(status, 400)
        home = self.home_conf(77)                                 # "~/": expanded, loaded, kept as the full path
        status, text = await self.put_settings({"config_file": "~/d7q6_start.conf"})
        self.assertEqual(status, 200, text)
        self.assertEqual((load_settings().config_file, self.station.cfg_path), (home, home))
        self.assertEqual(self.station.cfg.global_config.daqruntime, 77)

    async def test_2_1_start_with_a_bad_file(self):
        gbk = self.write("gbk.conf", GBK + config_to_text(default_config()).encode())
        save_settings(ServerSettings(**{**asdict(self.station.settings), "config_file": gbk}))   # as saved before
        await self.client.close()
        self.client = await self.start_server()                   # it failed at every start (UnicodeDecodeError)
        c = await (await self.client.get("/api/config")).json()
        self.assertEqual((c["path"], c["config"]["global"]["writeRawFile"]), ("", 0))        # the built-in defaults
        self.assertEqual(c["load_error"]["path"], gbk)                                       # and the page says why
        self.assertIn("UTF-8", c["load_error"]["why"])
        self.assertTrue([a for a in self.station.activity_log
                         if a["action"].startswith("could not load the configuration")])
        home = self.home_conf(66)                                 # "~/" saved by an older version: loaded now (1.7)
        save_settings(ServerSettings(**{**asdict(self.station.settings), "config_file": "~/d7q6_start.conf"}))
        await self.client.close()
        self.client = await self.start_server()
        c = await (await self.client.get("/api/config")).json()
        self.assertEqual((c["path"], c["config"]["global"]["daqruntime"], c["load_error"]), (home, 66, None))

    async def test_2_1_open_system_files(self):
        """D3: a file under /proc shows the size 0, so Open…'s 1 MB check passed it, and /proc/self/pagemap was read
        on for ever in the server's event loop."""
        await self.login("oper1")
        for path in ("/proc/self/status", "/proc/self/pagemap"):
            r = await self.client.post("/api/config/open", json={"path": path}, headers=CHANGE)
            self.assertEqual(r.status, 400, path)
            self.assertIn("(/proc, /sys)", (await r.json())["error"], path)
        self.assertEqual(self.station.cfg_path, self.conf)


if __name__ == "__main__":
    unittest.main()
