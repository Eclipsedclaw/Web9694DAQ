"""The web server, without a browser: accounts and roles, a whole run with the simulator, Stop and Kill, a
server restart during a run, ROOT conversion, the tools, data files, and the page's files.

Every test has its own settings, accounts and save folder in .test_tmp/web/<test>.
"""

import asyncio
import contextlib
import glob
import io
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import types
import unittest
from collections import Counter
from unittest import mock

import numpy as np
from aiohttp.test_utils import TestClient, TestServer

from xiaolab_daq_gui.core.daqconfig import load_config, read_note, save_config
from xiaolab_daq_gui.core.livestats import LiveStats
from xiaolab_daq_gui.core.rawstream import (HEADER, HEADER_SIZE, RawFollower, index_file, parse_records, read_samples,
                                            read_samples_many)
from xiaolab_daq_gui.core import eventbuild
from xiaolab_daq_gui.web import runs as runs_module
from xiaolab_daq_gui.web import sequence as sequence_module
from xiaolab_daq_gui.web.accounts import AccountError, Accounts, check_password, hash_password
from xiaolab_daq_gui.web import files as files_module
from xiaolab_daq_gui.web import converter as converter_module
from xiaolab_daq_gui.web.files import DataFiles, RunRecords, envelope, measure, reference_lines
from xiaolab_daq_gui.web.settings import PROJECT, ServerSettings, load_settings, save_settings
from xiaolab_daq_gui.web.station import Station, default_config
from tests.test_core import lab_conf_with_pulse_lim, lab_config, pulse_lim_lines

TMP = os.environ.get("XIAOLAB_DAQ_TEST_TMP", os.path.join(os.path.dirname(__file__), "..", ".test_tmp"))
# real data and programs, when present: in XIAOLAB_DAQ_WORKSPACE, else in the folder above this one
WORKSPACE = os.environ.get("XIAOLAB_DAQ_WORKSPACE") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
USER_CONF = os.path.join(WORKSPACE, "ad9694daqtrigchain", "build", "testdaq.conf")
RUN00001 = os.environ.get("XIAOLAB_DAQ_TEST_RUN") or next(iter(sorted(
    f for where in ("raw", "run00001/dat", "raw/run00001/dat")     # flat, or in run folders
    for f in glob.glob(os.path.join(WORKSPACE, "data", "*", "DAQ_yy_data", where, "run00001_file0000_*.dat")))), "")
RAW2ROOT = os.path.join(WORKSPACE, "ad9694daqtrigchain", "build", "raw2root_new")
STATIC = PROJECT / "src" / "xiaolab_daq_gui" / "web" / "static"
CHANGE = {"X-XIAOLAB": "1"}
NOTE = "Cs-137 源 at 10 cm\nHV 1450 V"
PASSWORD = "correct horse 42"


class EnvelopeTests(unittest.TestCase):
    def test_raw_and_envelope(self):
        s = np.full(32042, 8500, dtype=np.uint16)
        s[12345] = 9000                                     # one spike among 32 000 samples
        e = envelope(s, 0, None, 400)
        self.assertEqual(e["mode"], "envelope")
        self.assertIn(9000, e["y"])                         # the spike survives the thinning
        self.assertLessEqual(len(e["y"]), 2 * 401)
        r = envelope(s, 12300, 12400, 400)                  # zoomed in: every sample
        self.assertEqual((r["mode"], r["x0"], len(r["y"]), r["y"][45]), ("raw", 12300, 100, 9000))


class LinesAndMeasureTests(unittest.TestCase):
    def test_measure(self):
        """The range's numbers from every sample: a pulse of -50 at sample 30 on a baseline of 100."""
        s = np.full(100, 100, dtype=np.uint16)
        s[30], s[31] = 50, 75
        m = measure(s, 25, 40, 100.0)
        self.assertEqual((m["x0"], m["x1"], m["n"], m["min"], m["max"], m["peak"], m["peak_at"]), (25, 40, 15, 50, 100, -50.0, 30))
        self.assertAlmostEqual(m["area"], (-50 - 25) * 2.0)             # ADC x 2 ns per sample
        self.assertAlmostEqual(m["mean"], (13 * 100 + 50 + 75) / 15)
        self.assertEqual(measure(s, 90, 200, 100.0)["n"], 10)            # as many samples as the waveform has
        self.assertEqual(measure(s, 120, 200, 100.0)["n"], 0)

    def test_reference_lines(self):
        """The trigger at 2*pulse_pre; the threshold below the baseline for negative pulses, above for positive."""
        cfg = default_config()
        cfg.global_config.pulse_pre, cfg.global_config.trigmode = 100, 0
        b = cfg.boards[0]
        b.pulsePolarity, b.thresholds = 0b100, [100, 120, 140, 0, 0, 0, 0, 0]
        self.assertEqual(reference_lines(cfg, b.brdID, 1), {"trigger_at": 200, "threshold": -120, "threshold_used": True})
        self.assertEqual(reference_lines(cfg, b.brdID, 2)["threshold"], 140)
        cfg.global_config.trigmode = 3                                    # the software trigger uses no threshold
        self.assertFalse(reference_lines(cfg, b.brdID, 0)["threshold_used"])
        self.assertIsNone(reference_lines(None, b.brdID, 0)["trigger_at"])     # no settings known


def js_power(samples):
    """dsp.js powerSpectrum, line by line with its own radix-2 FFT: what the page's FFT plot computed (P6)."""
    m = len(samples)
    n = 1
    while n < max(2, m):
        n <<= 1
    mean = sum(samples) / m
    re, im = [0.0] * n, [0.0] * n
    for i in range(m):
        re[i] = (samples[i] - mean) * (0.5 - 0.5 * math.cos(2 * math.pi * i / max(1, m - 1)))
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j ^= bit
        if i < j:
            re[i], re[j], im[i], im[j] = re[j], re[i], im[j], im[i]
    size = 2
    while size <= n:
        ang, half = -2 * math.pi / size, size >> 1
        wr, wi = math.cos(ang), math.sin(ang)
        for i in range(0, n, size):
            cr, ci = 1.0, 0.0
            for k in range(half):
                a, b = i + k, i + k + half
                tr, ti = re[b] * cr - im[b] * ci, re[b] * ci + im[b] * cr
                re[b], im[b] = re[a] - tr, im[a] - ti
                re[a] += tr
                im[a] += ti
                cr, ci = cr * wr - ci * wi, cr * wi + ci * wr
        size <<= 1
    return [(re[k] ** 2 + im[k] ** 2) * (4 / m) ** 2 for k in range(n // 2 + 1)], n     # scaledPower


class LiveNewestSecondTests(unittest.TestCase):
    """The live plot of the newest second (v1.0.39): the records of each channel's last second of the board's
    data; their mean, FFT and histogram made by the server as the page made them; the data's age."""

    def setUp(self):
        self.dir = os.path.abspath(os.path.join(TMP, "newest_second"))
        shutil.rmtree(self.dir, ignore_errors=True)
        os.makedirs(self.dir)
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_spectrum_as_the_page(self):
        rng = np.random.default_rng(5)
        arrays = [rng.normal(8200, 3, 142).round() for _ in range(3)] + [rng.normal(8200, 3, 200).round(),
                                                                         rng.normal(8200, 3, 100).round()]
        got = files_module.spectrum_db(arrays)
        powers = [js_power(list(a)) for a in arrays if len(a) > 8]
        same_n = [p for p, n in powers if n == powers[0][1]]                 # 142 and 200 samples: n = 256
        total = [sum(p[k] for p in same_n) for k in range(len(same_n[0]))]
        ref_db = [20 * math.log10(max(math.sqrt(v / len(same_n)) / 8192, 1e-12)) for v in total]
        self.assertEqual((got["n"], got["count"], len(got["db"])), (256, 4, 129))
        np.testing.assert_allclose(got["db"], ref_db, atol=0.011)
        self.assertAlmostEqual(got["freq"][1], 1000 / (256 * 2), places=3)    # MHz
        sine = 8192 + 8191 * np.sin(2 * np.pi * 32 * np.arange(256) / 256)   # a full-scale sine: about 0 dBFS
        peak = files_module.spectrum_db([sine])
        self.assertEqual(int(np.argmax(peak["db"])), 32)
        self.assertLess(abs(max(peak["db"])), 0.5)
        self.assertIsNone(files_module.spectrum_db([np.arange(8)]))           # 8 samples or fewer: none

    def test_histogram_as_the_page(self):
        arrays = [np.array([8200, 8201, 8201, 8199]), np.array([8205, 8200])]
        h = files_module.sample_histogram(arrays)
        counts = Counter(int(v) for a in arrays for v in a)
        self.assertEqual((h["lo"], h["width"], h["records"], h["n"]), (8199, 1, 2, 6))
        self.assertEqual({h["lo"] + i: c for i, c in enumerate(h["counts"]) if c}, dict(counts))
        both = np.concatenate(arrays)
        self.assertAlmostEqual(h["mean"], both.mean())
        self.assertAlmostEqual(h["std"], both.std())                         # as dsp.js stats(): the population σ
        wide = files_module.sample_histogram([np.array([0, 16383, 8000])])   # more than 4096 codes: bins of 4
        self.assertEqual((wide["width"], sum(wide["counts"]), len(wide["counts"])), (4, 3, 4096))
        self.assertIsNone(files_module.sample_histogram([]))

    def test_read_many_and_the_newest_second(self):
        path = os.path.join(self.dir, "run00007_file0000_20261224_170000.dat")
        tick = 500_000_000                                     # ticks of a second
        t_end = 10 * tick
        recs = [(10010, t_end - 2 * tick, [8100] * 16),        # board 1 ch 0: 2 s before the newest, left out
                (10010, t_end - tick // 2, [8200] * 16),
                (10011, t_end - 3 * tick, [8300] * 16),        # ch 1: none in the newest second: its own (D7Q8)
                (10010, t_end, [8210] * 8 + [8190] * 8),
                (10020, t_end + tick, [1] * 16)]               # board 2: not this board's newest
        write_records(path, recs)
        headers = parse_records(open(path, "rb").read(), 0, False)[0]
        got = read_samples_many([(path, r) for r in headers] + [(os.path.join(self.dir, "gone.dat"), headers[0])])
        self.assertEqual([int(a[0]) for a in got[:5]], [8100, 8200, 8300, 8210, 1])
        self.assertIsNone(got[5])                                              # a file that is not there
        kept = headers[1].__class__(**{**{f: getattr(headers[1], f) for f in ("chid", "ttt", "tbusy", "nsamps",
                                                                          "protocol", "offset")},
                                     "samples": np.full(16, 7, "<u2")})
        self.assertEqual(int(read_samples_many([("", kept)])[0][0]), 7)       # samples kept: no file needed
        cfg = default_config()
        snap = {"recent": {0: [(path, headers[0]), (path, headers[1]), (path, headers[3])], 1: [(path, headers[2])]},
                "newest": t_end, "cfg": cfg, "clock": (1000.0, 0), "seq": 3, "running": True, "run_dir": "/x/run"}
        agg = runs_module.RunManager.live_aggregate
        mean = agg(snap, 1, [0, 1], "mean", 4, 0, None, 800)
        ch0, ch1 = mean["channels"]
        self.assertEqual((ch0["agg"]["count"], ch0["agg"]["kind"], ch1["agg"]["count"], ch1["agg"]["own"]), (2, "mean", 1, True))
        self.assertEqual(ch0["data"]["y"], [8205.0] * 8 + [8195.0] * 8)        # (newest + the one before) / 2
        self.assertEqual(ch0["ttt"], t_end)                                     # the newest record's header
        kept = agg(snap, 1, [0], "mean", 4, 0, None, 800, (6, 10), True)["channels"][0]     # at Pause
        self.assertEqual((kept["data"]["mode"], kept["data"]["y"][7:9]), ("raw", [8205.0, 8195.0]))
        self.assertEqual((kept["measure"]["min"], kept["measure"]["first"], kept["measure"]["last"]), (8195.0, 8205.0, 8195.0))
        half = files_module.measure(np.array([8200.5, 8199.25]), 0, 2, 8200.0)             # a mean: not whole counts
        self.assertEqual((half["min"], half["max"], half["first"]), (8199.25, 8200.5, 8200.5))
        whole = files_module.measure(np.array([8200, 8199], dtype="<u2"), 0, 2, 8200.0)
        self.assertEqual((whole["min"], type(whole["min"]), type(whole["last"])), (8199, int, int))
        fft = agg(snap, 1, [0], "fft", 1, 0, None, 800)["channels"][0]
        self.assertEqual((fft["agg"]["count"], fft["fft"]["count"], "data" in fft), (1, 1, False))
        hist = agg(snap, 1, [0], "hist", 1, 0, None, 800)["channels"][0]
        self.assertEqual((hist["hist"]["records"], hist["hist"]["n"], hist["hist"]["lo"]), (2, 32, 8190))
        self.assertIsNotNone(mean["data_age_s"])

    def test_long_records_cost_no_more(self):
        """A second of long records: fewer of them in a mean, spectrum or histogram (AGG_SAMPLES, HIST_SAMPLES), and
        a spectrum of at most SPECTRUM_POINTS frequencies that keeps its highest line and 0 Hz."""
        def rec(m):
            return ("", types.SimpleNamespace(nsamps=m))
        pick = runs_module.newest_within
        self.assertEqual(len(pick([rec(32042)] * 64, 64, runs_module.AGG_SAMPLES)), 8)       # 8 x 32042 <= 2^18
        self.assertEqual(len(pick([rec(142)] * 600, runs_module.HIST_RECORDS, runs_module.HIST_SAMPLES)), 512)
        self.assertEqual(len(pick([rec(10 ** 7)] * 3, 64, runs_module.AGG_SAMPLES)), 1)       # one at least
        sine = 8192 + 4000 * np.sin(2 * np.pi * 1234.2 * np.arange(32042) / 32768)   # no tie of two bins
        thin = files_module.spectrum_db([sine])
        with mock.patch.object(files_module, "SPECTRUM_POINTS", 10 ** 9):
            whole = files_module.spectrum_db([sine])
        self.assertEqual((len(whole["db"]), len(thin["db"]), len(thin["freq"])), (16385, 4097, 4097))
        top, top_thin = int(np.argmax(whole["db"][1:])) + 1, int(np.argmax(thin["db"][1:])) + 1
        self.assertEqual((thin["db"][top_thin], thin["freq"][top_thin]), (whole["db"][top], whole["freq"][top]))
        self.assertEqual((thin["db"][0], thin["freq"][0]), (whole["db"][0], whole["freq"][0]))

    def test_data_age(self):
        self.assertEqual(runs_module.data_age((1000.0, 0), 500_000_000, 1003.0), 2.0)   # 1 s after the anchor
        self.assertEqual(runs_module.data_age((1000.0, 0), 500_000_000, 1000.5), 0.0)   # never below 0
        self.assertIsNone(runs_module.data_age(None, 5, 1003.0))
        t = runs_module.opened_time("/x/run00301_file0003_20261224_152825.dat")
        self.assertEqual(time.strftime("%Y%m%d_%H%M%S", time.localtime(t)), "20261224_152825")
        self.assertAlmostEqual(t % 1, 0.5)


class RunRecordTests(unittest.TestCase):
    def test_which_run_wrote_a_file(self):
        """A data file listed in a run's run.json (relative paths count from the run folder) has that run's
        testdaq.conf; its ROOT file too; without testdaq.conf or a run record there is nothing to find."""
        root = os.path.abspath(os.path.join(TMP, "web", "run_records"))
        shutil.rmtree(root, ignore_errors=True)
        run = os.path.join(root, "runs", "20261106_091245")
        os.makedirs(os.path.join(run, "raw"))
        cfg = default_config()
        cfg.global_config.pulse_pre, cfg.global_config.pulse_post = 96, 2000
        save_config(cfg, os.path.join(run, "testdaq.conf"))
        with open(os.path.join(run, "run.json"), "w") as f:
            json.dump({"data_files": ["raw/run00004.dat"], "note": "LED test"}, f)
        broken = os.path.join(root, "runs", "no_conf")
        os.makedirs(broken)
        with open(os.path.join(broken, "run.json"), "w") as f:
            json.dump({"data_files": [os.path.join(root, "x.dat")]}, f)
        records = RunRecords(lambda: os.path.join(root, "runs"))
        found = records.find(os.path.join(run, "raw", "run00004.dat"))
        self.assertEqual((found[0].window_samples, found[1], found[2]), (4194, run, "LED test"))
        self.assertEqual(records.find(os.path.join(run, "raw", "run00004.root"))[1], run)
        self.assertIsNone(records.find(os.path.join(root, "x.dat")))
        self.assertIsNone(records.find(os.path.join(root, "elsewhere.dat")))


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.join(TMP, "web", "accounts")
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_accounts(self):
        h = hash_password("secret-pass")
        self.assertTrue(check_password("secret-pass", h))
        self.assertFalse(check_password("secret-pas", h))
        acc = Accounts(os.path.join(self.dir, "users.json"))
        acc.add("Alice", "alice-pass", "admin")             # names are lower case
        acc.add("bob", "bob-password", "operator")
        self.assertEqual((acc.role("alice"), acc.role("bob"), acc.role("carol")), ("admin", "operator", None))
        self.assertTrue(acc.verify("alice", "alice-pass"))
        self.assertFalse(acc.verify("alice", "wrong-pass"))
        self.assertFalse(acc.verify("nobody", "alice-pass"))
        for bad in (lambda: acc.add("guest", "long-enough", "viewer"),      # kept for people not signed in
                    lambda: acc.add("x", "long-enough", "viewer"),          # too short a name
                    lambda: acc.add("carol", "short", "viewer"),            # too short a password
                    lambda: acc.set_role("alice", "operator"),              # the last admin
                    lambda: acc.remove("alice")):
            with self.assertRaises(AccountError):
                bad()
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.dir, "users.json")).st_mode), 0o600)
        other = Accounts(os.path.join(self.dir, "users.json"))      # e.g. the command line, while the server runs
        other.set_role("bob", "viewer")
        self.assertEqual(acc.role("bob"), "viewer")                 # the server sees the change


class WebTestCase(unittest.IsolatedAsyncioTestCase):
    """A server of its own for every test, with the simulator."""

    convert_to_root = False
    settings_extra: dict = {}

    async def asyncSetUp(self):
        self.root = os.path.abspath(os.path.join(TMP, "web", self.id().rsplit(".", 1)[-1]))
        shutil.rmtree(self.root, ignore_errors=True)
        os.makedirs(os.path.join(self.root, "raw"))
        self._env = {k: os.environ.get(k) for k in ("XDG_CONFIG_HOME", "XDG_STATE_HOME")}
        os.environ["XDG_CONFIG_HOME"] = os.path.join(self.root, "config")
        os.environ["XDG_STATE_HOME"] = os.path.join(self.root, "state")
        cfg = lab_config()                 # the same 8 cards on every computer, not this computer's testdaq.conf (F5)
        cfg.global_config.rawdataFileDir = os.path.join(self.root, "raw")
        cfg.global_config.daqruntime = 4
        self.conf = os.path.join(self.root, "test.conf")
        save_config(cfg, self.conf)
        values = dict(config_file=self.conf, use_simulator=True, simulator_options="--short 0.1 --missing 0.03 --seed 3",
                      runs_dir=os.path.join(self.root, "runs"), refresh_ms=200, convert_to_root=self.convert_to_root,
                      data_dirs=[os.path.join(self.root, "data")])
        values.update(self.settings_extra)
        save_settings(ServerSettings(**values))
        os.makedirs(os.path.join(self.root, "data"))
        self.client = await self.start_server()
        acc = self.station.accounts
        acc.add("admin1", PASSWORD, "admin")
        acc.add("oper1", PASSWORD, "operator")
        acc.add("view1", PASSWORD, "viewer")

    async def start_server(self):
        from xiaolab_daq_gui.web.server import create_app
        self.station = Station()
        client = TestClient(TestServer(create_app(self.station)))
        await client.start_server()
        return client

    async def asyncTearDown(self):
        await self.client.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    async def login(self, name, password=PASSWORD, client=None):
        client = client or self.client
        r = await client.post("/api/login", json={"name": name, "password": password}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())

    async def logout(self):
        await self.client.post("/api/logout", headers=CHANGE)

    async def wait(self, condition, timeout_s, what="it"):
        end = time.time() + timeout_s
        while time.time() < end:
            if await condition():
                return
            await asyncio.sleep(0.1)
        self.fail(f"{what} did not happen within {timeout_s} s")

    async def run_state(self):
        r = await self.client.get("/api/state")
        return (await r.json())["run"]


class LiveAggregateApiTests(WebTestCase):
    async def test_agg_parameters(self):
        await self.login("view1")
        bad = await self.client.get("/api/live/waveforms", params={"board": 1, "agg": "median"})
        self.assertEqual(bad.status, 400)
        many = await self.client.get("/api/live/waveforms", params={"board": 1, "agg": "mean", "n": 65})
        self.assertEqual(many.status, 400)
        r = await self.client.get("/api/live/waveforms", params={"board": 1, "agg": "hist", "channels": "0,1"})
        self.assertEqual(r.status, 200, await r.text())
        view = await r.json()                                   # no run yet: nothing in the newest second
        self.assertEqual([(c["ch"], c["present"], c["agg"]["count"]) for c in view["channels"]], [(0, False, 0), (1, False, 0)])
        self.assertIsNone(view["data_age_s"])
        plain = await (await self.client.get("/api/live/waveforms", params={"board": 1, "channels": "0"})).json()
        self.assertIn("server_time", plain)
        self.assertIsNone(plain["channels"][0]["age_s"])


class RoleTests(WebTestCase):
    async def test_who_may_do_what(self):
        c = self.client
        me = await (await c.get("/api/me")).json()
        self.assertEqual((me["user"], me["role"]), (None, "viewer"))       # a guest views
        self.assertEqual((await c.get("/api/state")).status, 200)
        self.assertEqual((await c.post("/api/run/start")).status, 403)    # no page header: refused
        self.assertEqual((await c.post("/api/run/start", headers=CHANGE)).status, 401)
        r = await c.post("/api/login", json={"name": "oper1", "password": "wrong-password"}, headers=CHANGE)
        self.assertEqual(r.status, 401)
        await self.login("view1")
        self.assertEqual((await c.post("/api/run/start", headers=CHANGE)).status, 403)
        log = os.environ["XIAOLAB_DAQ_TEST_PING_LOG"]
        with contextlib.suppress(FileNotFoundError):
            os.remove(log)
        self.assertEqual((await c.post("/api/links/check", headers=CHANGE)).status, 200)    # viewers may ping
        for _ in range(100):                    # the check ends in about a moment: the stand-in answers at once
            await asyncio.sleep(0.05)
            if not self.station.links.running:
                break
        self.assertFalse(self.station.links.running)
        with open(log) as f:                    # the stand-in of tests/stubs got every card, the real ping none (F3)
            pinged = sorted(line.split()[-1] for line in f)
        self.assertEqual(pinged, sorted(b.address for b in self.station.cfg.boards))
        self.assertEqual({r["ok"] for r in self.station.links.view()["results"]}, {False})
        await self.login("oper1")
        self.assertEqual((await (await c.get("/api/me")).json())["role"], "operator")
        self.assertEqual((await c.get("/api/run/preview")).status, 200)
        self.assertEqual((await c.get("/api/users")).status, 403)
        r = await c.put("/api/settings", json={"changes": {"guests": False}}, headers=CHANGE)
        self.assertEqual(r.status, 403)                                    # only admins decide about guests

        await self.login("admin1")
        r = await c.post("/api/users", json={"name": "carol", "password": "carol-pass", "role": "viewer"},
                         headers=CHANGE)
        self.assertEqual(r.status, 200)
        r = await c.put("/api/users/carol", json={"role": "operator"}, headers=CHANGE)
        self.assertEqual(r.status, 200)
        self.assertEqual(self.station.accounts.role("carol"), "operator")
        r = await c.put("/api/users/admin1", json={"role": "viewer"}, headers=CHANGE)
        self.assertEqual(r.status, 400)                                    # the last admin stays admin
        self.assertEqual((await c.delete("/api/users/carol", headers=CHANGE)).status, 200)
        r = await c.put("/api/settings", json={"changes": {"guests": False}}, headers=CHANGE)
        self.assertEqual(r.status, 200)
        activity = (await (await c.get("/api/activity")).json())["activity"]
        self.assertIn("added an account", [a["action"] for a in activity])

        await self.logout()
        self.assertEqual((await c.get("/api/state")).status, 401)          # no guests now
        self.assertEqual((await c.get("/api/me")).status, 200)             # but the page can show the sign-in
        self.assertEqual((await c.get("/api/state", headers={"Host": "evil.example:80"})).status, 403)
        await self.login("view1")
        r = await c.post("/api/links/check", headers={**CHANGE, "Origin": "http://evil.example"})
        self.assertEqual(r.status, 403)                                    # a foreign page cannot act
        # wrong passwords of a name are checked one at a time, and after one the next try waits (0.5 s, 1 s, 2 s, ...):
        # tries that come at once are refused (429), not held (2.3, D6); the right password still signs in afterwards
        t0 = time.monotonic()
        wrong = await asyncio.gather(*[c.post("/api/login", json={"name": "view1", "password": "nope-nope"},
                                              headers=CHANGE) for _ in range(3)])
        self.assertEqual(sorted(r.status for r in wrong), [401, 429, 429])
        self.assertGreater(time.monotonic() - t0, 0.45)                    # the wrong one's answer: after its 0.5 s
        r = await c.post("/api/login", json={"name": "view1", "password": PASSWORD}, headers=CHANGE)
        self.assertEqual(r.status, 200)


class ConfFolderTests(WebTestCase):
    async def test_conf_dir_setting(self):
        """v1.0.37: the folder that Open… of the Configuration page starts in is a setting the operators change; empty
        by default (the folder of the configuration loaded, as before)."""
        c = self.client
        self.assertEqual((await (await c.get("/api/settings")).json())["values"]["conf_dir"], "")
        folder = os.path.join(self.root, "configs")
        os.makedirs(folder)
        await self.login("view1")
        r = await c.put("/api/settings", json={"changes": {"conf_dir": folder}}, headers=CHANGE)
        self.assertEqual(r.status, 403)                                    # viewers do not change settings
        await self.login("oper1")
        r = await c.put("/api/settings", json={"changes": {"conf_dir": ["a", "b"]}}, headers=CHANGE)
        self.assertEqual(r.status, 400)                                    # one folder, as text
        r = await c.put("/api/settings", json={"changes": {"conf_dir": folder}}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        payload = await r.json()
        self.assertEqual((payload["values"]["conf_dir"], payload["kinds"]["conf_dir"]), (folder, "folder"))
        self.assertEqual(load_settings().conf_dir, folder)                 # kept for the next start

    async def test_save_target_check(self):
        """v1.0.38: Save as… starts next to the file loaded only when Save may write it; the page asks the server,
        which uses Save's own checks and the service account's write permission."""
        c = self.client
        await self.login("view1")
        self.assertEqual((await c.get("/api/config/target")).status, 403)       # operators save
        await self.login("oper1")

        async def check(path=None):
            r = await c.get("/api/config/target", params={"path": path} if path else None)
            self.assertEqual(r.status, 200, await r.text())
            return await r.json()

        self.assertEqual(await check(), {"ok": True, "why": None})              # the file loaded (test.conf)
        self.assertTrue((await check(os.path.join(self.root, "new.conf")))["ok"])     # a new file in a folder it may write
        record = os.path.join(self.root, "runs", "run00001", "testdaq.conf")  # a run's record
        os.makedirs(os.path.dirname(record))
        shutil.copy(self.conf, record)
        data = os.path.join(self.root, "raw", "run00002.conf")                 # NAME.conf next to its data file
        shutil.copy(self.conf, data)
        open(os.path.join(self.root, "raw", "run00002.dat"), "wb").close()
        cases = [(record, "record of a run"), (data, "record of a data file"), (os.path.join(self.root, "x.txt"), "NAME.conf"),
                 (os.path.join(self.root, "nothere", "x.conf"), "may not write")]
        if os.geteuid() != 0:                                                   # root may write anything
            locked = os.path.join(self.root, "locked.conf")
            shutil.copy(self.conf, locked)
            os.chmod(locked, 0o444)
            cases.append((locked, "is read-only"))                             # named as such since B11
        for path, why in cases:
            got = await check(path)
            self.assertFalse(got["ok"], path)
            self.assertIn(why, got["why"], path)


class RunTests(WebTestCase):
    convert_to_root = True

    @unittest.skipUnless(os.access(RAW2ROOT, os.X_OK), "needs raw2root_new: the run's ROOT conversion is part of the test")
    async def test_whole_run(self):
        """An operator starts a run; a viewer's page follows it live; run.json, ROOT, files afterwards."""
        await self.login("oper1")
        ws = await self.client.ws_connect("/api/events")
        hello = await ws.receive_json(timeout=10)
        self.assertEqual(hello["type"], "hello")
        self.assertFalse(hello["state"]["run"]["active"])
        r = await self.client.post("/api/run/start", json={"note": NOTE}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        run_dir = (await r.json())["run_dir"]
        self.assertEqual((await self.client.post("/api/run/start", headers=CHANGE)).status, 409)  # one at a time
        seen, phases, live_ok, stats = set(), set(), False, None
        end = time.time() + 60
        while time.time() < end:
            msg = await ws.receive_json(timeout=30)
            seen.add(msg["type"])
            if msg["type"] == "stats":
                stats = msg["stats"]
            if msg["type"] == "run":
                run = msg["run"]
                phases.add(run.get("phase") if run["active"] else "ended")
                if run["active"] and run["phase"] == "running" and not live_ok:
                    live = await (await self.client.get("/api/live/waveforms?board=1&bins=300")).json()
                    live_ok = any(ch.get("data") for ch in live["channels"])
                if not run["active"]:
                    break
        await ws.close()
        self.assertIn("running", phases)
        self.assertIn("ended", phases)
        self.assertTrue({"log", "stats"} <= seen, seen)
        self.assertTrue(live_ok, "the live waveforms showed no data")
        # every card's counters: triggers, the rate of the simulator's 1 Hz software trigger, seconds since the last
        cfg = load_config(os.path.join(run_dir, "testdaq.conf"))[0]
        self.assertEqual(sorted(stats["boards"]), sorted(str(b.brdID) for b in cfg.boards))
        for b in stats["boards"].values():
            self.assertGreaterEqual(b["triggers"], 3)
            self.assertTrue(0.5 < b["recent_rate"] < 2, b)
            self.assertIsNotNone(b["age"])
        master = str(cfg.boards[0].brdID)                  # the Triggers tile: of the master card
        self.assertEqual(stats["totals"]["triggers"], stats["boards"][master]["triggers"])
        self.assertTrue(0.5 < stats["totals"]["trigger_rate"] < 2)
        with open(os.path.join(run_dir, "run.json")) as f:
            summary = json.load(f)
        self.assertEqual((summary["phase"], summary["exit_code"], summary["started_by"]), ("finished", 0, "oper1"))
        dat = summary["data_files"][0]
        self.assertEqual(summary["waveforms_in_files"], len(index_file(dat)))
        self.assertIs(summary["live_stats_complete"], True)                 # read to its end (v1.0.35)
        # the data file is converted to ROOT after the run, and checked
        await self.wait(lambda: self._converted(dat), 90, "the ROOT conversion")
        root = dat[:-4] + ".root"
        with open(os.path.join(run_dir, "run.json")) as f:
            self.assertEqual(json.load(f)["root_files"][os.path.basename(dat)]["status"], "ok")
        # the ROOT file and the .dat file show the same waveforms and counts
        views = {}
        for path in (dat, root):
            w = await (await self.client.get("/api/files/waveforms", params={"path": path, "board": "1", "trigger": "1",
                                                                             "bins": "500"})).json()
            o = await (await self.client.get("/api/files/overview", params={"path": path})).json()
            views[path] = ([ch.get("data") for ch in w["channels"]], o["totals"])
        self.assertTrue(all(views[root][0]))
        self.assertEqual(views[dat], views[root])
        info = await (await self.client.get("/api/files/info", params={"path": root})).json()
        self.assertEqual(info["waveforms"], summary["waveforms_in_files"])
        r = await self.client.get("/api/files/info", params={"path": "/etc/passwd"})
        self.assertEqual(r.status, 403)                                    # only the data folders
        await self._compared_with_the_run(run_dir, dat)
        await self._lines_and_measure(run_dir, dat)
        await self._kept_with_the_data(run_dir, dat)

    async def _kept_with_the_data(self, run_dir, dat):
        """The run's configuration and note: in the run folder, in run.json, and as NAME.conf next to the data;
        a copy of the data with its NAME.conf is still compared with those settings."""
        conf = dat[:-4] + ".conf"
        cfg = load_config(os.path.join(run_dir, "testdaq.conf"))[0]
        self.assertEqual(load_config(conf)[0], cfg)                          # the same settings, readable
        self.assertEqual(read_note(conf), NOTE)
        self.assertEqual(read_note(os.path.join(run_dir, "testdaq.conf")), NOTE)
        with open(conf, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("ended ", text)
        self.assertIn(os.path.basename(dat), text)
        with open(os.path.join(run_dir, "run.json")) as f:
            summary = json.load(f)
        self.assertEqual((summary["note"], summary["config_files"]), (NOTE, [conf]))
        self.assertEqual(self.station.run_note, NOTE)                         # and the next runs keep it
        info = await (await self.client.get("/api/files/info", params={"path": dat})).json()
        self.assertEqual(info["settings"]["note"], NOTE)
        copy = os.path.join(self.root, "data", "copy2.dat")
        shutil.copy(dat, copy)
        shutil.copy(conf, copy[:-4] + ".conf")
        self.station.cfg.global_config.pulse_post += 500                      # the server's settings differ
        info = await (await self.client.get("/api/files/info", params={"path": copy})).json()
        s = info["settings"]
        self.assertEqual((s["source"], s["expected"], s["note"], s["conf"]), ("conf", cfg.window_samples, NOTE, "copy2.conf"))

    async def _lines_and_measure(self, run_dir, dat):
        """A range to measure comes back per channel, from the full samples; the lines from the run's settings."""
        cfg = load_config(os.path.join(run_dir, "testdaq.conf"))[0]
        q = {"path": dat, "board": "1", "trigger": "0", "bins": "300", "m0": "100", "m1": "160"}
        w = await (await self.client.get("/api/files/waveforms", params=q)).json()
        records = {r.chid: r for r in reversed(index_file(dat)) if r.brdID == 1}
        for ch in w["channels"]:
            self.assertEqual(ch["trigger_at"], 2 * cfg.global_config.pulse_pre)
            if not ch["present"]:
                continue
            m = ch["measure"]
            self.assertEqual((m["x0"], m["x1"], m["n"]), (100, 160, 60))
            self.assertLessEqual(m["min"], m["mean"])
            self.assertLessEqual(m["mean"], m["max"])
        bad = await self.client.get("/api/files/waveforms", params={**q, "m1": "100"})
        self.assertEqual(bad.status, 400)                                  # an empty range
        live = await (await self.client.get("/api/live/waveforms", params={"board": "1", "bins": "300", "m0": "0", "m1": "20"})).json()
        for ch in live["channels"]:
            if ch.get("data"):
                self.assertEqual(ch["measure"]["n"], 20)
                self.assertAlmostEqual(ch["measure"]["mean"], ch["baseline"])   # the baseline is these 20 samples
        self.assertTrue(records)

    async def _compared_with_the_run(self, run_dir, dat):
        """Short means fewer samples than the run's own record length, whatever the server's configuration
        says today; a file without a run record is compared with its most common record length."""
        full = load_config(os.path.join(run_dir, "testdaq.conf"))[0].window_samples
        records = index_file(dat)
        n_short = sum(r.nsamps < full for r in records)
        self.assertGreater(n_short, 0)                                     # the simulator cuts 10 %
        g = self.station.cfg.global_config
        g.pulse_post += 500                                                # another record length now
        copy = os.path.join(self.root, "data", "copy.dat")
        shutil.copy(dat, copy)
        t0 = min(r.ttt for r in records if r.brdID == 1)
        first = {}                                                         # the records of board 1's trigger 0
        for r in records:
            if r.brdID == 1 and r.ttt == t0:
                first.setdefault(r.chid, r)
        for path, source in ((dat, "run"), (dat[:-4] + ".root", "run"), (copy, "data")):
            w = await (await self.client.get("/api/files/waveforms", params={"path": path, "board": "1",
                                                                             "trigger": "0", "bins": "300"})).json()
            self.assertEqual((w["settings"]["source"], w["settings"]["expected"]), (source, full), path)
            for ch in w["channels"]:
                if ch["chid"] in first:
                    self.assertEqual(ch["short"], first[ch["chid"]].nsamps < full)
            o = await (await self.client.get("/api/files/overview", params={"path": path})).json()
            self.assertEqual(o["totals"]["short"], n_short, path)
        g.pulse_post -= 500                                                # the server's configuration fits again
        w = await (await self.client.get("/api/files/info", params={"path": copy})).json()
        self.assertEqual((w["settings"]["source"], w["settings"]["expected"]), ("server", full))

    async def _converted(self, dat):
        return os.path.exists(dat[:-4] + ".root") and not self.station.converter.busy()


class StopTests(WebTestCase):
    async def test_stop(self):
        self.station.cfg.global_config.daqruntime = 60
        await self.login("oper1")
        self.assertEqual((await self.client.post("/api/run/start", headers=CHANGE)).status, 200)

        async def running():
            return (await self.run_state()).get("phase") == "running"
        await self.wait(running, 30, "the run start")
        await asyncio.sleep(2)
        self.assertEqual((await self.client.post("/api/run/stop", headers=CHANGE)).status, 200)

        async def ended():
            return not (await self.run_state())["active"]
        await self.wait(ended, 20, "the end after Stop")
        last = (await self.run_state())["last"]
        self.assertEqual((last["phase"], last["exit_code"], last["stop_requested"], last["stopped_by"]),
                         ("finished", 0, True, "oper1"))


class KillTests(WebTestCase):
    async def test_kill(self):
        """A testDAQ that does not react to Stop can be killed (here: a script that ignores SIGTERM)."""
        hang = os.path.join(self.root, "hang.sh")
        with open(hang, "w") as f:
            f.write("#!/bin/sh\ntrap '' TERM\necho 'Found 8 boards in configuration.'\nwhile true; do sleep 0.2; done\n")
        os.chmod(hang, 0o755)
        await self.login("admin1")
        r = await self.client.put("/api/settings", json={"changes": {"use_simulator": False, "testdaq": hang}},
                                  headers=CHANGE)
        self.assertEqual(r.status, 200)
        old, runs_module.KILL_AFTER_S = runs_module.KILL_AFTER_S, 0.5
        others, runs_module.running_programs = runs_module.running_programs, lambda names: []   # a real testDAQ of
        try:                                                                                 # the lab may be running
            r = await self.client.post("/api/run/start", json={"display_only_ok": True},  # the built-in configuration
                                       headers=CHANGE)                                  # writes no .dat file (K1)
            self.assertEqual(r.status, 200, await r.text())

            async def trapped():            # the script prints only after its trap is set (slow under load)
                state = await (await self.client.get("/api/state")).json()
                return any("Found 8 boards" in line[1] for line in state["log"])
            await self.wait(trapped, 15, "the script's first line")
            self.assertEqual((await self.client.post("/api/run/kill", headers=CHANGE)).status, 409)   # Stop first
            await self.client.post("/api/run/stop", headers=CHANGE)
            await asyncio.sleep(1.5)
            self.assertTrue((await self.run_state())["active"], "the script should ignore Stop")
            self.assertEqual((await self.client.post("/api/run/kill", headers=CHANGE)).status, 200)

            async def ended():
                return not (await self.run_state())["active"]
            await self.wait(ended, 15, "the end after Kill")
        finally:
            runs_module.KILL_AFTER_S = old
            runs_module.running_programs = others
        last = (await self.run_state())["last"]
        self.assertEqual((last["phase"], last["exit_code"], last["killed_by"]), ("failed", -9, "admin1"))


class RunFolderTests(WebTestCase):
    async def test_run_in_its_folder(self):
        """A run (testDAQ: the simulator behind a script) gets <raw data folder>/runNNNNN/dat with the number after
        the highest one there; testDAQ is told it; the .dat and its .conf lie there, ROOT files would go to root."""
        raw = os.path.join(self.root, "raw")
        open(os.path.join(raw, "run00041_file0000_20261126_000000.dat"), "w").close()     # an older run, flat
        fake = os.path.join(self.root, "testdaq.sh")
        with open(fake, "w") as f:
            f.write(f"#!/bin/sh\nexec {sys.executable} -m xiaolab_daq_gui.testing.fake_testdaq \"$@\"\n")
        os.chmod(fake, 0o755)
        await self.login("admin1")
        r = await self.client.put("/api/settings", json={"changes": {"use_simulator": False, "testdaq": fake}},
                                  headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        others, runs_module.running_programs = runs_module.running_programs, lambda names: []   # the lab's testDAQ
        try:
            p = await (await self.client.get("/api/run/preview")).json()
            self.assertEqual(p["raw_folder"], os.path.join(raw, "run00042", "dat"))
            r = await self.client.post("/api/run/start", headers=CHANGE)
            self.assertEqual(r.status, 200, await r.text())

            async def ended():
                return not (await self.run_state())["active"]
            await self.wait(ended, 60, "the end of the run")
        finally:
            runs_module.running_programs = others
        self.assertEqual((await self.run_state())["last"]["phase"], "finished")
        dats = sorted(glob.glob(os.path.join(raw, "run00042", "dat", "run00042_file*.dat")))
        self.assertTrue(dats, sorted(os.listdir(raw)))
        self.assertTrue(os.path.isfile(dats[0][:-4] + ".conf"))
        (record,) = glob.glob(os.path.join(self.root, "runs", "*", "testdaq.conf"))
        text = open(record, encoding="utf-8").read()
        self.assertIn("runNumber=42;", text)
        self.assertIn(os.path.join(raw, "run00042", "dat"), text)
        self.assertEqual(converter_module.root_names(dats[0])[0],
                         os.path.join(raw, "run00042", "root", os.path.basename(dats[0])[:-4] + ".root"))
        self.assertEqual(files_module.side_conf(converter_module.root_names(dats[0])[0]), dats[0][:-4] + ".conf")

    async def test_runs_one_folder_up(self):
        """The raw data folder holds no run but the folder above it does (raw/ after its runs were moved up):
        a start is refused, as the numbers would start again at 0."""
        os.makedirs(os.path.join(self.root, "run00050", "dat"))
        await self.login("admin1")
        r = await self.client.put("/api/settings", json={"changes": {"use_simulator": False}}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        p = await (await self.client.get("/api/run/preview")).json()
        self.assertTrue(any("start again at 0" in e["message"] for e in p["errors"]), p["errors"])


class RestartTests(WebTestCase):
    async def test_run_goes_on_after_a_restart(self):
        self.station.cfg.global_config.daqruntime = 6
        await self.login("oper1")
        r = await self.client.post("/api/run/start", headers=CHANGE)
        run_dir = (await r.json())["run_dir"]

        async def running():
            return (await self.run_state()).get("phase") == "running"
        await self.wait(running, 30, "the run start")
        await self.client.close()                       # the server stops (testDAQ goes on) ...
        self.assertFalse(os.path.exists(os.path.join(run_dir, "run.json")))
        self.client = await self.start_server()         # ... and a new one starts
        state = await self.run_state()
        self.assertTrue(state["active"] and state["reattached"])

        async def ended():
            return not (await self.run_state())["active"]
        await self.wait(ended, 40, "the end of the run")
        with open(os.path.join(run_dir, "run.json")) as f:
            summary = json.load(f)
        self.assertEqual((summary["phase"], summary["exit_code"]), ("finished", 0))
        self.assertEqual(summary["waveforms_in_files"], len(index_file(summary["data_files"][0])))
        self.assertIs(summary["live_stats_complete"], True)
        self.assertIn("found a run going after a restart and follows it again",
                      [a["action"] for a in self.station.activity_log])
        await self.client.close()                       # one more restart: the page still shows that run
        self.client = await self.start_server()
        last = (await self.run_state())["last"]
        self.assertEqual((last["run_dir"], last["phase"], last["started_by"]), (run_dir, "finished", "oper1"))


class DisplayOnlyTests(WebTestCase):
    """Raw file off: the run is shown live from testDAQ's files in a folder of the server's, each deleted once read;
    nothing of the data is kept."""
    convert_to_root = True                                  # nothing to convert all the same
    settings_extra = {"simulator_options": "--seed 3 --part-bytes 3000000"}     # a new file at every trigger

    def folder_of(self, run_dir):
        return os.path.join(self.station.state_dir, runs_module.DISPLAY_FOLDER, os.path.basename(run_dir))

    async def ended(self):
        return not (await self.run_state())["active"]

    async def test_shown_live_nothing_kept(self):
        self.station.cfg.global_config.writeRawFile = 0
        await self.login("oper1")
        p = await (await self.client.get("/api/run/preview")).json()
        self.assertEqual((p["display_only"], p["raw_folder"], p["errors"]), (True, None, []))
        r = await self.client.post("/api/run/start", headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        run_dir = (await r.json())["run_dir"]
        folder = self.folder_of(run_dir)
        live_ok, most, deleted, refused = False, 0, 0, None
        end = time.time() + 40
        while time.time() < end:
            state, a = await self.run_state(), self.station.runs.active
            if not state["active"] or a is None:
                break
            self.assertEqual((state["data_files"], state["display_only"], state["write_raw"]), ([], True, False))
            parts = glob.glob(os.path.join(folder, "*.dat"))
            most, deleted = max(most, len(parts)), max(deleted, len(a.display_gone))
            if parts and refused is None:                   # the files are the server's own: no page opens them
                refused = (await self.client.get("/api/files/info", params={"path": parts[0]})).status
            if state["phase"] == "running" and not live_ok:
                live = await (await self.client.get("/api/live/waveforms?board=1&bins=300")).json()
                live_ok = any(ch.get("data") for ch in live["channels"])
            await asyncio.sleep(0.1)
        await self.wait(self.ended, 30, "the end of the run")
        self.assertTrue(live_ok, "the live waveforms showed no data")
        self.assertEqual(refused, 403)
        self.assertGreaterEqual(deleted, 2)                 # deleted during the run once read: two wait at most
        self.assertLessEqual(most, runs_module.DISPLAY_PARTS + 1)       # (a third between two polls)
        self.assertFalse(os.path.exists(folder))            # the rest when it ended
        with open(os.path.join(run_dir, "run.json")) as f:
            summary = json.load(f)
        self.assertEqual((summary["phase"], summary["display_only"], summary["data_files"], summary["config_files"]),
                         ("finished", True, [], []))
        self.assertEqual(summary["waveforms_in_files"], summary["events"])          # every waveform was shown
        self.assertIs(summary["live_stats_complete"], True)
        with open(os.path.join(run_dir, "testdaq.log")) as f:
            self.assertGreaterEqual(f.read().count("data file "), 3)               # testDAQ wrote several files
        kept = [q for q in glob.glob(os.path.join(self.root, "**", "*"), recursive=True) if q.endswith((".dat", ".root"))]
        self.assertEqual(kept, [])                          # no data anywhere, nothing converted
        self.assertEqual(os.listdir(os.path.join(self.root, "raw")), [])
        b = self.station.cfg.boards[0]                      # the combined view still shows the end of the run
        traces = ",".join(f"{b.brdID}:{c}" for c in b.enabled_channels()[:2])
        live = await (await self.client.get("/api/live/combined", params={"traces": traces})).json()
        self.assertEqual([x["present"] for x in live["traces"]], [True, True], live["traces"])
        self.assertTrue((await self.run_state())["last"]["display_only"])

    async def test_start_checks(self):
        """With the cards (not the simulator) Start needs room for the files and a state folder the shell takes;
        a missing raw data folder is only a warning while the .dat file is not written."""
        cfg = self.station.cfg.copy()
        cfg.global_config.writeRawFile = 0

        def errors(free):
            real, runs_module.disk_free = runs_module.disk_free, lambda path: free
            try:
                return [e["message"] for e in self.station.runs.preview(cfg, simulator=False)["errors"]]
            finally:
                runs_module.disk_free = real
        self.assertTrue(any("the live view needs up to" in e for e in errors(10 ** 6)))
        self.assertFalse(any("the live view" in e for e in errors(10 ** 12)))
        real_dir, self.station.state_dir = self.station.state_dir, os.path.join(self.root, "state dir")
        try:
            self.assertTrue(any("character the shell would read" in e for e in errors(10 ** 12)))
        finally:
            self.station.state_dir = real_dir
        cfg.global_config.rawdataFileDir = os.path.join(self.root, "nowhere")
        levels = lambda: [q.level for q in runs_module.check_config(cfg) if q.where == "global.rawdataFileDir"]
        self.assertEqual(levels(), ["warning"])
        cfg.global_config.writeRawFile = 1
        self.assertEqual(levels(), ["error"])

    async def test_files_deleted_once_read_or_skipped(self):
        """A file read to its end is deleted; when testDAQ is two files ahead of the reader the oldest is skipped
        (said once); a file the server before this one deleted is passed quietly."""
        d = os.path.join(self.root, "parts")
        os.makedirs(d)
        rec = HEADER.pack((0xB1 << 24) | (24 + 2 * 4), 10010, 5, 0) + bytes(8)     # a waveform of 4 samples: 32 bytes
        paths = [os.path.join(d, f"run00000_file{k:04d}_x.dat") for k in range(5)]
        for path in paths[1:]:                              # paths[0] was deleted already
            with open(path, "wb") as f:
                f.write(rec * 3)
        cfg = self.station.cfg
        a = runs_module.Active(self.root, cfg, [], time.time(), "t", True, 0, runs_module.OutputParser(cfg),
                               runs_module.LiveStats(cfg), display_dir=d)
        a.followers = [runs_module.RawFollower(p, max_bytes_per_poll=40) for p in paths[:4]]    # a waveform a poll
        poll = runs_module.RunManager._poll_followers
        exists = lambda: [os.path.exists(p) for p in paths]
        skipped = lambda: len([e for e in a.problems if "fell behind" in e])
        self.assertEqual(len(poll(a)), 1)                   # file 1 begun with files 2 and 3 waiting: skipped
        self.assertEqual((exists(), skipped()), ([False, False, True, True, True], 1))
        self.assertEqual(sum(len(poll(a)) for _ in range(4)), 5)    # file 2 read to its end, file 3 begun
        self.assertEqual(exists(), [False, False, False, True, True])
        a.followers.append(runs_module.RawFollower(paths[4], max_bytes_per_poll=40))
        poll(a), poll(a)                                    # file 3 read to its end: deleted, not skipped
        self.assertEqual((exists(), skipped(), a.display_gone), ([False, False, False, False, True], 1, paths[:4]))
        self.assertFalse([e for e in a.problems if "could not delete" in e])
        for f in a.followers:
            f.close()

    async def test_restart_and_leftovers(self):
        """A server started during such a run follows it and deletes its folder at the end; a folder left by a run
        that ended while no server ran is deleted at the next start, never what a link in it points to."""
        self.station.cfg.global_config.writeRawFile = 0
        self.station.cfg.global_config.daqruntime = 6
        await self.login("oper1")
        run_dir = (await (await self.client.post("/api/run/start", headers=CHANGE)).json())["run_dir"]
        folder = self.folder_of(run_dir)

        async def running():
            return (await self.run_state()).get("phase") == "running"
        await self.wait(running, 30, "the run start")
        await self.client.close()
        self.client = await self.start_server()
        self.assertEqual(self.station.runs.active.display_dir, folder)
        self.assertTrue(os.path.isdir(folder))              # the run going keeps its folder
        await self.wait(self.ended, 40, "the end of the run")
        self.assertFalse(os.path.exists(folder))
        with open(os.path.join(run_dir, "run.json")) as f:
            self.assertEqual(json.load(f)["display_only"], True)
        old = os.path.join(self.station.state_dir, runs_module.DISPLAY_FOLDER, "20200101_000000")
        os.makedirs(old)
        outside = os.path.join(self.root, "outside.txt")
        with open(outside, "w") as f:
            f.write("kept")
        open(os.path.join(old, "run00000_file0000_x.dat"), "wb").close()
        os.symlink(outside, os.path.join(old, "link.dat"))
        await self.client.close()
        self.client = await self.start_server()
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(outside))


class SlowFollower(RawFollower):
    """A live view slower than testDAQ: round_bytes a read, and 0.1 s for each (as a fast run on a busy server)."""
    round_bytes = 0

    def __init__(self, path, max_bytes_per_poll=64 << 20, with_samples=True):
        super().__init__(path, self.round_bytes or max_bytes_per_poll, with_samples)

    def poll(self):
        time.sleep(0.1)                 # in the polling thread, as a slow read is
        return super().poll()


class FinishTests(WebTestCase):
    """v1.0.35: when a run ends, the live view reads the rest of its data for finish_read_s at most; a run it could
    not finish ends all the same, its counts marked incomplete (it read on to the last byte, and the next run waited:
    the 70 ADC runs of 2026-12-21 took 50-85 min for 30 min of data)."""
    settings_extra = {"finish_read_s": 1}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self._follower, runs_module.RawFollower = runs_module.RawFollower, SlowFollower
        SlowFollower.round_bytes = 2 * (HEADER_SIZE + 2 * self.station.cfg.window_samples)     # two records a read

    async def asyncTearDown(self):
        runs_module.RawFollower = self._follower
        await super().asyncTearDown()

    async def ended(self):
        return not (await self.run_state())["active"]

    @staticmethod
    def took(run_dir, name):
        """Seconds from the end of testDAQ (the wrapper's exit file) to the file name of run_dir being written."""
        return os.path.getmtime(os.path.join(run_dir, name)) - os.path.getmtime(os.path.join(run_dir, "testdaq.exit"))

    async def test_incomplete_finish(self):
        await self.login("oper1")
        r = await self.client.post("/api/run/start", json={"note": NOTE}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        run_dir = (await r.json())["run_dir"]
        await self.wait(self.ended, 60, "the end of the run")
        with open(os.path.join(run_dir, "run.json")) as f:
            summary = json.load(f)
        dat = summary["data_files"][0]
        self.assertEqual((summary["phase"], summary["exit_code"]), ("finished", 0))
        self.assertIsNone(summary["waveforms_in_files"])                    # not known
        self.assertIs(summary["live_stats_complete"], False)
        self.assertEqual(summary["bytes_in_files"], os.path.getsize(dat))
        self.assertLess(summary["bytes_read"], summary["bytes_in_files"])
        # 1 s when right, ~10 s when the rest is read too: the limit lies halfway, so a busy computer passes (F20)
        self.assertLess(self.took(run_dir, "run.json"), 6)
        # the counts are those of the records read; the newest triggers are not settled, else the waveforms of
        # theirs not read yet would count as missing
        with open(dat, "rb") as f:
            records, _ = parse_records(f.read(summary["bytes_read"]), 0, False)
        mine = LiveStats(load_config(os.path.join(run_dir, "testdaq.conf"))[0])
        for rec in records:
            mine.add(rec)
        stats = self.station.runs.live_stats()
        self.assertEqual(summary["waveforms_read"], len(records))
        self.assertLess(len(records), len(index_file(dat)))
        self.assertEqual((stats["totals"]["waveforms"], stats["totals"]["missing"]), (len(records), mine.totals()["missing"]))
        share = 100 * summary["bytes_read"] // summary["bytes_in_files"]
        self.assertEqual(stats["read_percent"], share)
        with open(dat[:-4] + ".conf", encoding="utf-8") as f:              # NAME.conf says it too
            self.assertIn(f"{len(records)} waveforms in the first {share} % of the run's data (the live view's count is "
                          "incomplete: it reads for 1 s at most after a run; the data files are complete)", f.read())
        last = (await self.run_state())["last"]
        self.assertEqual((last["waveforms_in_files"], last["live_stats_complete"], last["waveforms_read"]),
                         (None, False, len(records)))
        info = await (await self.client.get("/api/files/info", params={"path": dat})).json()
        self.assertEqual(info["waveforms"], len(index_file(dat)))          # the file itself is whole

        # a new server serves the run's record as it is: no total, what was read
        await self.client.close()
        self.client = await self.start_server()
        last = (await self.run_state())["last"]
        self.assertEqual((last["run_dir"], last["phase"], last["waveforms_in_files"], last["live_stats_complete"]),
                         (run_dir, "finished", None, False))
        self.assertEqual([last[k] for k in ("waveforms_read", "bytes_read", "bytes_in_files")],
                         [summary[k] for k in ("waveforms_read", "bytes_read", "bytes_in_files")])
        # a record of a version before v1.0.35 (no live_stats_complete) was read to its end
        old = {k: v for k, v in summary.items() if k not in ("live_stats_complete", "waveforms_read", "bytes_read",
                                                             "bytes_in_files")}
        with open(os.path.join(run_dir, "run.json"), "w") as f:
            json.dump({**old, "waveforms_in_files": 7}, f)
        await self.client.close()
        self.client = await self.start_server()
        last = (await self.run_state())["last"]
        self.assertEqual((last["waveforms_in_files"], last["live_stats_complete"], "waveforms_read" in last), (7, True, False))

    async def test_sequence_does_not_wait(self):
        """The next run of a sequence starts a pause after the run before, not once the live view has read all of
        its data."""
        self._pause, sequence_module.PAUSE_S = sequence_module.PAUSE_S, 0.3
        try:
            await self.login("oper1")
            r = await self.client.post("/api/sequence/start", json={"kind": "repeat", "count": 2, "duration_s": 4},
                                       headers=CHANGE)
            self.assertEqual(r.status, 200, await r.text())

            async def done():
                s = (await (await self.client.get("/api/state")).json())["sequence"]
                return s is not None and s["state"] == "finished" and not (await self.run_state())["active"]
            await self.wait(done, 120, "the end of the sequence")
            seq = (await (await self.client.get("/api/state")).json())["sequence"]
        finally:
            sequence_module.PAUSE_S = self._pause
        self.assertEqual([r["phase"] for r in seq["runs"]], ["finished", "finished"])
        first, second = (r["run_dir"] for r in seq["runs"])
        for run_dir in (first, second):
            with open(os.path.join(run_dir, "run.json")) as f:
                summary = json.load(f)
            self.assertEqual((summary["waveforms_in_files"], summary["live_stats_complete"]), (None, False))
        # the second run began within 1 s (reading) + 0.3 s (pause) of the first one's end, not after ~10 s of reading
        # all of it: the limit lies halfway, so a busy computer passes (F20)
        gap = os.path.getmtime(os.path.join(second, "testdaq.conf")) - os.path.getmtime(os.path.join(first, "testdaq.exit"))
        self.assertLess(gap, 6)


class SequenceTests(WebTestCase):
    """Run sequences: the plan and its checks, a threshold scan, a failed run, Stop after this run, Stop, and a
    server restart in the middle of one."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self._pause, sequence_module.PAUSE_S = sequence_module.PAUSE_S, 0.3

    async def asyncTearDown(self):
        sequence_module.PAUSE_S = self._pause
        await super().asyncTearDown()

    async def seq(self):
        return (await (await self.client.get("/api/state")).json())["sequence"]

    async def wait_seq(self, state, timeout_s):
        async def there():
            s = await self.seq()
            return s is not None and s["state"] == state and not (await self.run_state())["active"]
        await self.wait(there, timeout_s, f"the sequence {state}")
        return await self.seq()

    async def post(self, path, data):
        r = await self.client.post(path, json=data, headers=CHANGE)
        return r.status, await r.json()

    async def test_plan(self):
        await self.login("view1")
        self.assertEqual((await self.post("/api/sequence/plan", {"kind": "repeat", "count": 2, "duration_s": 1}))[0], 403)
        await self.login("oper1")
        bad = [{}, {"kind": "repeat", "count": 2}, {"kind": "repeat", "count": 0, "duration_s": 1},
               {"kind": "repeat", "count": 2, "duration_s": 70000}, {"kind": "repeat", "count": 2.5, "duration_s": 1},
               {"kind": "repeat", "count": True, "duration_s": 1}, {"kind": "repeat", "count": [2], "duration_s": 1},
               {"kind": "repeat", "count": 2, "duration_s": 1, "stop_on_failure": "no"},
               {"kind": "scan", "target": "dc_offset", "values": "1", "duration_s": 1},
               {"kind": "scan", "target": "threshold", "values": "100, x", "duration_s": 1},
               {"kind": "scan", "target": "threshold", "values": [100.5], "duration_s": 1},
               {"kind": "scan", "target": "threshold", "values": ",,", "duration_s": 1},
               {"kind": "scan", "target": "threshold", "values": "100", "board": 999, "duration_s": 1},
               {"kind": "scan", "target": "threshold", "values": "70000", "duration_s": 1},       # out of range
               {"kind": "scan", "target": "pulse_pre", "values": "2, 50", "duration_s": 1},       # 2 is too small
               {"kind": "scan", "target": "pulse_pre", "values": list(range(5, 205)), "runs_per_value": 6,
                "duration_s": 1}]                                                                # 1200 runs
        for spec in bad:
            status, body = await self.post("/api/sequence/plan", spec)
            self.assertEqual(status, 400, (spec, body))
            self.assertTrue(body["error"])
        status, body = await self.post("/api/sequence/plan", {"kind": "scan", "target": "threshold", "values": "100; 200",
                                                              "runs_per_value": 2, "duration_s": 3})
        self.assertEqual(status, 200, body)
        self.assertEqual((body["count"], body["total_s"]), (4, 12))
        self.assertEqual(body["runs"][:2], ["threshold = 100 on every board (1 of 2)",
                                            "threshold = 100 on every board (2 of 2)"])
        self.assertEqual(body["steps"][3], {"target": "threshold", "value": 200, "board": None, "r": 2, "per": 2})
        status, body = await self.post("/api/sequence/plan", {"kind": "repeat", "count": "3", "duration_s": "2"})
        self.assertEqual((status, body["runs"]), (200, ["repeat 1 of 3", "repeat 2 of 3", "repeat 3 of 3"]))
        self.assertIsNone(await self.seq())                         # a plan starts nothing
        self.assertFalse((await self.run_state())["active"])

    async def test_threshold_scan(self):
        """Every run is a run of a copy of the configuration with the step's change; the notes and run.json say
        which step it was; no other run starts meanwhile; the configuration being edited stays as it was."""
        st = self.station
        board = st.cfg.boards[-1]
        board.channelenable = 0x0F                                  # 4 channels read out, 4 not
        await self.login("oper1")
        self.assertEqual((await self.client.put("/api/note", json={"note": NOTE}, headers=CHANGE)).status, 200)
        before = [list(b.thresholds) for b in st.cfg.boards]
        status, body = await self.post("/api/sequence/start", {"kind": "scan", "target": "threshold", "values": "120, 250",
                                                               "board": board.brdID, "duration_s": 1})
        self.assertEqual(status, 200, body)
        self.assertEqual((await self.client.post("/api/run/start", headers=CHANGE)).status, 409)   # the sequence runs
        status, _ = await self.post("/api/sequence/start", {"kind": "repeat", "count": 2, "duration_s": 1})
        self.assertEqual(status, 409)                                                               # one at a time
        seq = await self.wait_seq("finished", 90)
        self.assertEqual([r["phase"] for r in seq["runs"]], ["finished", "finished"])
        self.assertEqual([b.thresholds for b in st.cfg.boards], before)       # the configuration being edited
        for k, (run, value) in enumerate(zip(seq["runs"], (120, 250))):
            cfg, _ = load_config(os.path.join(run["run_dir"], "testdaq.conf"))
            b = cfg.board_by_id(board.brdID)
            self.assertEqual(b.thresholds, [value] * 4 + before[-1][4:])        # only the read-out channels
            self.assertEqual([x.thresholds for x in cfg.boards[:-1]], before[:-1])  # only that board
            self.assertEqual(cfg.global_config.daqruntime, 1)
            note = read_note(os.path.join(run["run_dir"], "testdaq.conf"))
            self.assertEqual(note, f"{NOTE}\nsequence {seq['id']}: run {k + 1} of 2 · threshold = {value} on brdID {board.brdID}")
            with open(os.path.join(run["run_dir"], "run.json")) as f:
                summary = json.load(f)
            self.assertEqual(summary["sequence"], {"id": seq["id"], "run": k + 1, "of": 2,
                                                   "step": f"threshold = {value} on brdID {board.brdID}"})
            self.assertEqual(summary["note"], note)
        self.assertEqual(st.run_note, NOTE)                         # the note of the next runs: without the line
        self.assertEqual((await self.client.post("/api/run/start", headers=CHANGE)).status, 200)    # free again

    async def test_failed_run(self):
        await self.login("admin1")
        r = await self.client.put("/api/settings", json={"changes": {"simulator_options": "--fail link:1"}}, headers=CHANGE)
        self.assertEqual(r.status, 200)
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 3, "duration_s": 1})
        self.assertEqual(status, 200, body)
        seq = await self.wait_seq("stopped: run 1 failed", 60)
        self.assertEqual([r["phase"] for r in seq["runs"]], ["failed"])
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 2, "duration_s": 1,
                                                               "stop_on_failure": False})
        self.assertEqual(status, 200, body)
        seq = await self.wait_seq("finished", 60)                   # it goes on: both runs were tried
        self.assertEqual([r["phase"] for r in seq["runs"]], ["failed", "failed"])

    async def test_stop(self):
        """Stop after this run lets the run finish and starts no further one; Stop ends both."""
        await self.login("oper1")
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 3, "duration_s": 3})
        self.assertEqual(status, 200, body)
        first = body["sequence"]["runs"][0]["run_dir"]
        status, body = await self.post("/api/sequence/stop", {"now": False})
        self.assertEqual((status, body["sequence"]["state"]), (200, "stopped by oper1"))
        self.assertTrue((await self.run_state())["active"])         # the run goes on
        await self.wait_seq("stopped by oper1", 40)
        with open(os.path.join(first, "run.json")) as f:
            summary = json.load(f)
        self.assertEqual((summary["phase"], summary["stop_requested"]), ("finished", False))
        await asyncio.sleep(1)
        self.assertFalse((await self.run_state())["active"])        # and no second run started
        self.assertEqual(len((await self.seq())["runs"]), 1)
        self.assertEqual((await self.post("/api/sequence/stop", {}))[0], 409)          # none is going now

        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 3, "duration_s": 30})
        self.assertEqual(status, 200, body)

        async def running():
            return (await self.run_state()).get("phase") == "running"
        await self.wait(running, 30, "the first run")
        self.assertEqual((await self.client.post("/api/run/stop", headers=CHANGE)).status, 200)
        seq = await self.wait_seq("stopped by oper1", 30)
        self.assertEqual(len(seq["runs"]), 1)
        last = (await self.run_state())["last"]
        self.assertEqual((last["phase"], last["stop_requested"]), ("finished", True))

    async def test_restart(self):
        """After a server restart the sequence goes on (card D7Q6; it was interrupted before): its run goes on and
        keeps its entry, then the next run starts (more in test_d7q6_seq.py)."""
        await self.login("oper1")
        status, body = await self.post("/api/sequence/start", {"kind": "repeat", "count": 2, "duration_s": 5})
        self.assertEqual(status, 200, body)
        run_dir = body["sequence"]["runs"][0]["run_dir"]

        async def running():
            return (await self.run_state()).get("phase") == "running"
        await self.wait(running, 30, "the first run")
        await self.client.close()
        self.client = await self.start_server()
        await self.login("oper1")
        self.assertEqual((await self.seq())["state"], "running")
        self.assertTrue((await self.run_state())["active"])
        seq = await self.wait_seq("finished", 60)
        self.assertEqual([r["phase"] for r in seq["runs"]], ["finished", "finished"])
        with open(os.path.join(run_dir, "run.json")) as f:
            summary = json.load(f)
        self.assertEqual((summary["phase"], summary["sequence"]["run"], summary["sequence"]["of"]), ("finished", 1, 2))
        self.assertTrue(read_note(os.path.join(run_dir, "testdaq.conf")).endswith("run 1 of 2 · repeat 1 of 2"))


@unittest.skipUnless(os.path.exists(RUN00001) and os.access(RAW2ROOT, os.X_OK), "needs run00001 and raw2root_new")
class ToolTests(WebTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.dat = os.path.join(self.root, "data", "run00001.dat")
        shutil.copy(RUN00001, self.dat)
        scripts = os.path.join(self.root, "scripts")
        os.makedirs(scripts)
        with open(os.path.join(scripts, "analyze_baseline.py"), "w") as f:      # a quick stand-in
            f.write("import os, sys\nout = sys.argv[sys.argv.index('--out') + 1]\nos.makedirs(out, exist_ok=True)\n"
                    "open(os.path.join(out, 'summary.png'), 'wb').write(b'\\x89PNG\\r\\n')\nprint('done', sys.argv[1])\n")
        self.station.settings.scripts_dir, self.station.settings.analysis_python = scripts, sys.executable

    async def test_guest_tools(self):
        """A guest converts a .dat file, runs an analysis, and sees only its own outputs."""
        c = self.client
        r = await c.post("/api/root/convert", json={"path": self.dat}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        root = self.dat[:-4] + ".root"

        async def converted():
            return os.path.exists(root) and not self.station.converter.busy()
        await self.wait(converted, 90, "the conversion")
        self.assertEqual(self.station.converter.history[-1]["status"], "ok")
        r = await c.post("/api/root/convert", json={"path": self.dat}, headers=CHANGE)
        self.assertEqual(r.status, 409)                                    # never over an existing ROOT file
        r = await c.post("/api/root/convert", json={"path": RUN00001}, headers=CHANGE)
        self.assertEqual(r.status, 403)                                    # not in a data folder of this server

        r = await c.post("/api/tools/run", json={"kind": "baseline", "path": root}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        job_id = (await r.json())["id"]

        async def done():
            job = await (await c.get("/api/tools/job", params={"id": str(job_id)})).json()
            return job["status"] in ("done", "failed")
        await self.wait(done, 30, "the analysis job")
        job = await (await c.get("/api/tools/job", params={"id": str(job_id)})).json()
        self.assertEqual(job["status"], "done", job["output"])
        outputs = await (await c.get("/api/tools/outputs")).json()
        paths = [f["path"] for f in outputs["files"]]
        self.assertEqual(paths[0], "run00001_baseline/summary.png")       # the newest first
        self.assertIn("convert/raw2root.log", paths)                      # and the log of the conversion
        self.assertTrue(outputs["folder"].endswith("/users/guest"))
        r = await c.get("/api/tools/output", params={"path": "run00001_baseline/summary.png"})
        self.assertEqual((r.status, r.headers["Content-Type"]), (200, "image/png"))
        r = await c.get("/api/tools/output", params={"path": "../../runs"})
        self.assertEqual(r.status, 403)
        await self.login("view1")                                          # another user: other outputs
        self.assertEqual((await (await c.get("/api/tools/outputs")).json())["files"], [])


class CommandLineTests(unittest.TestCase):
    def test_user_commands(self):
        state = os.path.join(TMP, "web", "cli_state")
        shutil.rmtree(state, ignore_errors=True)
        env = dict(os.environ, XDG_STATE_HOME=state, PYTHONPATH=str(PROJECT / "src"))

        def cli(*args, password=None):
            return subprocess.run([sys.executable, "-m", "xiaolab_daq_gui.web", "user", *args], env=env,
                                  input=password, capture_output=True, text=True)
        self.assertEqual(cli("add", "boss", "--role", "admin", "--password-stdin", password="boss-pass\n").returncode, 0)
        self.assertEqual(cli("add", "boss", "--password-stdin", password="boss-pass\n").returncode, 1)   # exists
        self.assertEqual(cli("role", "boss", "viewer").returncode, 1)          # the last admin
        listing = cli("list").stdout
        self.assertRegex(listing, r"boss\s+admin")


class NoteTests(WebTestCase):
    async def test_note(self):
        """Operators write the note; Save puts it into the configuration file, and opening the file brings it back."""
        await self.login("view1")
        self.assertEqual((await self.client.put("/api/note", json={"note": "x"}, headers=CHANGE)).status, 403)
        await self.logout()
        await self.login("oper1")
        r = await self.client.put("/api/note", json={"note": NOTE}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        c = await r.json()
        self.assertEqual((c["note"], c["dirty"]), (NOTE, True))
        saved = os.path.join(self.root, "saved.conf")
        r = await self.client.post("/api/config/save", json={"path": saved}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        self.assertEqual(read_note(saved), NOTE)
        await self.client.put("/api/note", json={"note": "something else"}, headers=CHANGE)
        r = await self.client.post("/api/config/reload", headers=CHANGE)
        self.assertEqual((await r.json())["note"], NOTE)
        self.assertEqual((await self.client.put("/api/note", json={"note": 5}, headers=CHANGE)).status, 400)

    async def test_note_of_the_run_going(self):
        """D1Q11 (v1.0.40): the Configuration page's note is for the next runs and no longer changes the run going;
        the run going gets its own edit (PUT /api/run/note), its NAME.conf files follow with a line per edit, run.json
        keeps the note at the start and every edit, testdaq.conf the note at the start; a restart keeps the edits."""
        self.station.cfg.global_config.daqruntime = 10
        await self.login("view1")
        self.assertEqual((await self.client.put("/api/run/note", json={"note": "x"}, headers=CHANGE)).status, 403)
        await self.logout()
        await self.login("oper1")
        self.assertEqual((await self.client.put("/api/run/note", json={"note": "x"}, headers=CHANGE)).status, 409)
        r = await self.client.post("/api/run/start", json={"note": NOTE}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        run_dir = (await r.json())["run_dir"]

        async def has_side_conf():
            a = self.station.runs.active
            return a is not None and bool(a.side_confs)
        await self.wait(has_side_conf, 30, "the first NAME.conf")
        conf = files_module.side_conf(self.station.runs.active.side_confs[0])
        self.assertEqual(read_note(conf), NOTE)
        r = await self.client.put("/api/note", json={"note": "next runs"}, headers=CHANGE)    # the next runs' note
        self.assertEqual(r.status, 200, await r.text())
        self.assertEqual(((await self.run_state())["note"], read_note(conf)), (NOTE, NOTE))  # the run going keeps its own
        self.assertEqual((await self.client.put("/api/run/note", json={"note": 5}, headers=CHANGE)).status, 400)
        r = await self.client.put("/api/run/note", json={"note": "edited\nsecond line"}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        self.assertEqual((await r.json())["note"], "edited\nsecond line")
        await self.client.put("/api/run/note", json={"note": "edited\nsecond line"}, headers=CHANGE)   # the same: no edit
        state = await self.run_state()
        self.assertEqual((state["note"], state["note_at_start"], state["note_edits"], state["note_editable"]),
                         ("edited\nsecond line", NOTE, 1, "edited\nsecond line"))
        self.assertEqual(read_note(conf), "edited\nsecond line")
        with open(conf, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("# the note at the start: " + NOTE.replace("\n", " · "), text)
        self.assertIn("# note edited ", text)
        self.assertIn(" by oper1", text)
        self.assertEqual(read_note(os.path.join(run_dir, "testdaq.conf")), NOTE)      # the record of the start
        self.assertIn("edited the note of the run going", [a["action"] for a in self.station.activity_log])
        self.assertEqual(self.station.run_note, "next runs")                  # the next runs' note: untouched
        await self.client.close()                       # a restart while the run goes: the edits are kept
        self.client = await self.start_server()
        await self.login("oper1")
        state = await self.run_state()
        self.assertTrue(state["active"] and state["reattached"])
        self.assertEqual((state["note"], state["note_at_start"], state["note_edits"]), ("edited\nsecond line", NOTE, 1))

        async def ended():
            return not (await self.run_state())["active"]
        await self.wait(ended, 60, "the end of the run")
        with open(os.path.join(run_dir, "run.json")) as f:
            summary = json.load(f)
        self.assertEqual((summary["note"], summary["note_at_start"]), ("edited\nsecond line", NOTE))
        self.assertEqual([(e["by"], e["note"]) for e in summary["note_edits"]], [("oper1", "edited\nsecond line")])
        self.assertEqual(read_note(conf), "edited\nsecond line")                      # the end kept the edit


class RunNoteSuffixTests(unittest.TestCase):
    def test_editable_part(self):
        """A run of a sequence: the part of its note that can be edited is the note without the sequence's line."""
        from xiaolab_daq_gui.web.runs import note_without_suffix, run_note
        line = "sequence 20261225_085706: run 1 of 24 · repeat 1 of 24"
        for note in ("", "LYSO at 100 ADC", "two\nlines", line):
            self.assertEqual(note_without_suffix(run_note(note, line), line), note)
            self.assertEqual(note_without_suffix(note, ""), note)


def write_dat(path, recs, nsamps=4):
    """A .dat file of records (chid, ttt, tbusy), each nsamps samples of 8192."""
    with open(path, "wb") as f:
        for chid, ttt, tbusy in recs:
            f.write(HEADER.pack((0xB1 << 24) | (24 + 2 * nsamps), chid, ttt, tbusy) + np.full(nsamps, 8192, "<u2").tobytes())


class ConfigEditTests(WebTestCase):
    """Safe configuration edits: an edit names the version it started from; one made on an older version (someone
    else's edit, a server restart, a note) is refused with the configuration as it is now (409), so that the page can
    put its changes onto it. Values must be whole numbers (true or 3.7 were taken as 1 and 3)."""

    async def put(self, path, data):
        r = await self.client.put(path, json=data, headers=CHANGE)
        return r.status, await r.json()

    async def test_versions_and_values(self):
        await self.login("oper1")
        c = await (await self.client.get("/api/config")).json()
        mine = json.loads(json.dumps(c["config"]))
        mine["global"]["pulse_post"] = 321
        status, a = await self.put("/api/config", {"config": mine, "base": c["version"]})
        self.assertEqual(status, 200, a)
        self.assertEqual(a["config"]["global"]["pulse_post"], 321)
        stale = json.loads(json.dumps(c["config"]))
        stale["boards"][0]["thresholds"][3] = 77
        status, b = await self.put("/api/config", {"config": stale, "base": c["version"]})     # started before that edit
        self.assertEqual(status, 409)
        self.assertTrue(b["conflict"])
        self.assertEqual(b["current"]["version"], a["version"])
        self.assertEqual(b["current"]["config"]["global"]["pulse_post"], 321)                # nothing overwritten
        self.assertEqual(self.station.cfg.global_config.pulse_post, 321)
        status, b = await self.put("/api/note", {"note": "x", "base": c["version"]})
        self.assertEqual(status, 409)
        status, n = await self.put("/api/note", {"note": "x", "base": a["version"]})
        self.assertEqual((status, n["note"]), (200, "x"))
        status, _ = await self.put("/api/config", {"config": mine, "base": a["version"]})     # the note made a version
        self.assertEqual(status, 409)
        for bad in ("7", True, 1.5, [1]):
            status, _ = await self.put("/api/config", {"config": mine, "base": bad})
            self.assertEqual(status, 400, bad)
        status, _ = await self.put("/api/config", {"config": stale})          # without base: taken as it comes
        self.assertEqual(status, 200)
        self.assertEqual(self.station.cfg.boards[0].thresholds[3], 77)
        for where, value in ((("global", "pulse_pre"), 3.7), (("global", "pulse_pre"), True), (("global", "pulse_pre"), None),
                             (("global", "rawdataFileDir"), 5), (("global", "trigmode"), "x")):
            bad = json.loads(json.dumps(mine))
            bad[where[0]][where[1]] = value
            status, body = await self.put("/api/config", {"config": bad})
            self.assertEqual(status, 400, (where, value, body))
        for bad in ({"global": {}, "boards": [{"brdID": 1, "IP": "1.19"}] * 17}, {"global": [], "boards": []},
                    {"global": {}, "boards": [{"brdID": 1, "IP": "1.19", "thresholds": [1.5]}]}, "x", None):
            status, body = await self.put("/api/config", {"config": bad})
            self.assertEqual(status, 400, (bad, body))
        self.assertEqual(self.station.cfg.boards[0].thresholds[3], 77)        # none of them changed anything


class RecordLimitWebTests(WebTestCase):
    """pulse_lim, a board's record limit (card D5Q7), through the page's API and into the runs: the page gets it and
    sends it back, Save keeps it, and each run's testdaq.conf and NAME.conf hold it in its board's group only."""

    async def put(self, data):
        r = await self.client.put("/api/config", json=data, headers=CHANGE)
        return r.status, await r.json()

    def lines(self, path):
        with open(path, encoding="utf-8") as f:
            inside, outside = pulse_lim_lines(f.read())
        return {brd: len(found) for brd, found in inside.items() if found}, outside, inside

    def test_analysis_note(self):
        """Card D8Q4: under the record limit and in its tooltip the page says, in English and in Chinese, that the live
        analysis skips runs whose record limit it does not know."""
        note = "The live analysis skips runs whose record limit it does not know: ask data analysis before you change it."
        with open(STATIC / "js" / "pages" / "config.js", encoding="utf-8") as f:
            js = f.read()
        with open(STATIC / "i18n" / "zh.json", encoding="utf-8") as f:
            zh = json.load(f)
        self.assertEqual((js.count(f't("{note}")'), zh.get(note)), (1, "实时分析会跳过它不知道其记录长度上限的运行：修改前请先询问数据分析。"))

    async def test_page_round_trip(self):
        """Open a file with pulse_lim in board 8; the page's GET, its unchanged PUT, Save: still there, once, in
        board 8. Values out of range, decimals, text, true: refused (400), nothing changed. Emptied: no line."""
        await self.login("oper1")
        conf = os.path.join(self.root, "lab.conf")
        with open(conf, "w", encoding="utf-8") as f:
            f.write(lab_conf_with_pulse_lim("2000"))
        r = await self.client.post("/api/config/open", json={"path": conf}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        c = await (await self.client.get("/api/config")).json()
        self.assertEqual({b["brdID"]: b["pulse_lim"] for b in c["config"]["boards"]}, {**dict.fromkeys(range(1, 8)), 8: 2000})
        self.assertEqual((c["pulse_lim_spec"]["lo"], c["pulse_lim_spec"]["hi"]), (10, 32500))   # the user, 2026-12-31
        status, p = await self.put({"config": c["config"], "base": c["version"]})       # as the page sends it back
        self.assertEqual(status, 200, p)
        r = await self.client.post("/api/config/save", json={}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        found, outside, inside = self.lines(conf)
        self.assertEqual((found, outside), ({8: 1}, 0))
        self.assertRegex(inside[8][0], r"^\s*pulse_lim=2000;")
        for bad in (9, 32501, 2000.0, 2000.5, "abc", "2000", True, [2000]):
            mine = json.loads(json.dumps(p["config"]))
            mine["boards"][7]["pulse_lim"] = bad
            status, body = await self.put({"config": mine})
            self.assertEqual(status, 400, (bad, body))
            self.assertIn("boards[7].pulse_lim", body["error"])
        self.assertEqual([b.pulse_lim for b in self.station.cfg.boards], [None] * 7 + [2000])
        mine = json.loads(json.dumps(p["config"]))
        mine["boards"][7]["pulse_lim"] = None                                        # the field emptied
        mine["boards"][0]["pulse_lim"] = 32500
        self.assertEqual((await self.put({"config": mine}))[0], 200)
        r = await self.client.post("/api/config/save", json={}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        self.assertEqual(self.lines(conf)[:2], ({1: 1}, 0))

    async def test_runs_keep_it(self):
        """A run and a run of a sequence: testdaq.conf in the run folder and NAME.conf next to each data file hold
        pulse_lim=2000; in the last board's group only."""
        self._pause, sequence_module.PAUSE_S = sequence_module.PAUSE_S, 0.3
        self.addCleanup(setattr, sequence_module, "PAUSE_S", self._pause)
        await self.login("oper1")
        c = await (await self.client.get("/api/config")).json()
        mine = json.loads(json.dumps(c["config"]))
        mine["boards"][-1]["pulse_lim"] = 2000
        brd = mine["boards"][-1]["brdID"]
        self.assertEqual((await self.put({"config": mine, "base": c["version"]}))[0], 200)
        r = await self.client.post("/api/run/start", headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        run_dirs = [(await r.json())["run_dir"]]

        async def idle():
            return not (await self.run_state())["active"]
        await self.wait(idle, 60, "the end of the run")
        r = await self.client.post("/api/sequence/start", json={"kind": "repeat", "count": 1, "duration_s": 1}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())

        async def finished():
            s = (await (await self.client.get("/api/state")).json())["sequence"]
            return s is not None and s["state"] == "finished" and await idle()
        await self.wait(finished, 90, "the end of the sequence")
        seq = (await (await self.client.get("/api/state")).json())["sequence"]
        self.assertEqual([x["phase"] for x in seq["runs"]], ["finished"])
        run_dirs.append(seq["runs"][0]["run_dir"])
        for run_dir in run_dirs:
            with open(os.path.join(run_dir, "run.json"), encoding="utf-8") as f:
                summary = json.load(f)
            self.assertEqual(summary["phase"], "finished")
            self.assertTrue(summary["data_files"])
            for path in [os.path.join(run_dir, "testdaq.conf")] + [d[:-4] + ".conf" for d in summary["data_files"]]:
                found, outside, inside = self.lines(path)
                self.assertEqual((found, outside), ({brd: 1}, 0), path)
                self.assertRegex(inside[brd][0], r"^\s*pulse_lim=2000;")
                self.assertEqual(load_config(path)[0].board_by_id(brd).pulse_lim, 2000)

    async def test_saved_sequence_keeps_it(self):
        """Saved into the configuration file and the server restarted: the configuration read back has it, every run
        of a sequence (a threshold scan: copies with a change) keeps it, and so does a sequence's run that goes on
        over a restart (its NAME.conf written by the new server from the run's testdaq.conf)."""
        self._pause, sequence_module.PAUSE_S = sequence_module.PAUSE_S, 0.3
        self.addCleanup(setattr, sequence_module, "PAUSE_S", self._pause)
        await self.login("oper1")
        c = await (await self.client.get("/api/config")).json()
        mine = json.loads(json.dumps(c["config"]))
        mine["boards"][-1]["pulse_lim"] = 2000
        brd, first = mine["boards"][-1]["brdID"], mine["boards"][0]["brdID"]
        self.assertEqual((await self.put({"config": mine, "base": c["version"]}))[0], 200)
        r = await self.client.post("/api/config/save", json={}, headers=CHANGE)            # into the server's file
        self.assertEqual(r.status, 200, await r.text())
        await self.client.close()                                                          # restart: read back
        self.client = await self.start_server()
        await self.login("oper1")
        self.assertEqual(self.station.cfg.board_by_id(brd).pulse_lim, 2000)

        async def state():
            return (await (await self.client.get("/api/state")).json())

        async def ended(what):
            async def done():
                s = await state()
                return s["sequence"] is not None and s["sequence"]["state"] == what and not s["run"]["active"]
            return done

        r = await self.client.post("/api/sequence/start", json={"kind": "scan", "target": "threshold", "board": first,
                                                                "values": "120, 250, 300", "duration_s": 1}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        await self.wait(await ended("finished"), 120, "the end of the scan")
        seq = (await state())["sequence"]
        self.assertEqual([x["phase"] for x in seq["runs"]], ["finished"] * 3)
        checked = 0
        for run, value in zip(seq["runs"], (120, 250, 300)):
            with open(os.path.join(run["run_dir"], "run.json"), encoding="utf-8") as f:
                dats = json.load(f)["data_files"]
            self.assertTrue(dats)
            for path in [os.path.join(run["run_dir"], "testdaq.conf")] + [d[:-4] + ".conf" for d in dats]:
                self.assertEqual(self.lines(path)[:2], ({brd: 1}, 0), path)
                cfg = load_config(path)[0]
                self.assertEqual(cfg.board_by_id(brd).pulse_lim, 2000)
                b = cfg.board_by_id(first)
                self.assertEqual([b.thresholds[ch] for ch in b.enabled_channels()], [value] * len(b.enabled_channels()))
                checked += 1
        r = await self.client.post("/api/sequence/start", json={"kind": "repeat", "count": 2, "duration_s": 5}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        run_dir = (await r.json())["sequence"]["runs"][0]["run_dir"]

        async def running():
            return (await self.run_state()).get("phase") == "running"
        await self.wait(running, 30, "the sequence's first run")
        await self.client.close()                                                          # restart during the run
        self.client = await self.start_server()
        await self.login("oper1")
        await self.wait(await ended("finished"), 60, "the end of the sequence (it goes on after a restart: D7Q6)")
        with open(os.path.join(run_dir, "run.json"), encoding="utf-8") as f:
            summary = json.load(f)
        self.assertEqual(summary["phase"], "finished")
        for path in [os.path.join(run_dir, "testdaq.conf")] + [d[:-4] + ".conf" for d in summary["data_files"]]:
            self.assertEqual(self.lines(path)[:2], ({brd: 1}, 0), path)
            self.assertEqual(load_config(path)[0].board_by_id(brd).pulse_lim, 2000, path)     # its value too (F19)
            checked += 1
        with open(summary["data_files"][0][:-4] + ".conf", encoding="utf-8") as f:
            self.assertRegex(f.read(), r"(?m)^# ended .*: finished")                   # written by the new server
        self.assertGreaterEqual(checked, 8)


class FileCacheTests(unittest.TestCase):
    """The open data files of the page are closed only when no request uses them: Close file, a file that changed
    and the cache of 4 files all wait for the requests that are reading it (they used to close it under them)."""

    def test_users_keep_a_file_open(self):
        root = os.path.join(TMP, "web", "filecache")
        shutil.rmtree(root, ignore_errors=True)
        os.makedirs(root)
        paths = [os.path.join(root, f"run0000{k}.dat") for k in range(2)]
        for p in paths:
            write_dat(p, [(10010, 100, 0)])
        closed = []
        real_close = files_module.OpenFile.close
        files_module.OpenFile.close = lambda f: closed.append(f.path)
        try:
            df = DataFiles(lambda: [("data", root)], cache_size=1)
            with df.using(paths[0]) as f0:
                self.assertEqual(df.close_paths([paths[0], "/nowhere.dat", 3]), 1)    # Close file during a request
                self.assertEqual(closed, [])
            self.assertEqual(closed, [paths[0]])                                    # when the request is done
            with df.using(paths[0]) as f0:
                with df.using(paths[1]):                                            # the cache of 1 lets paths[0] go
                    self.assertEqual(closed, [paths[0]])
                self.assertIs(f0.retired, True)
            self.assertEqual(closed, [paths[0], paths[0]])
            self.assertEqual(df.close_paths([paths[1]]), 1)
            self.assertEqual(closed[-1], paths[1])
            self.assertEqual(df.close_paths([paths[1]]), 0)                         # closed already
        finally:
            files_module.OpenFile.close = real_close


class FileViewTests(WebTestCase):
    async def test_channels_and_close(self):
        """The plots ask only for the channels shown (channels=), and Close file lets the server close the file."""
        dat = os.path.join(self.root, "data", "run00098.dat")
        write_dat(dat, [(10010 + c, 5000, 0) for c in range(8)] + [(10010 + c, 9000, 0) for c in (0, 3)])
        q = {"path": dat, "board": "1", "trigger": "0", "bins": "100"}
        d = await (await self.client.get("/api/files/waveforms", params=q)).json()
        self.assertEqual([ch["ch"] for ch in d["channels"]], list(range(8)))             # all, when not said
        d = await (await self.client.get("/api/files/waveforms", params={**q, "channels": "3,0,3"})).json()
        self.assertEqual([(ch["ch"], ch["chid"], ch["present"]) for ch in d["channels"]], [(3, 10013, True), (0, 10010, True)])
        d = await (await self.client.get("/api/files/waveforms", params={**q, "channels": ""})).json()
        self.assertEqual(d["channels"], [])
        r = await self.client.get("/api/files/waveforms", params={**q, "channels": "8"})
        self.assertEqual(r.status, 400)
        live = await (await self.client.get("/api/live/waveforms", params={"board": "1", "bins": "100", "channels": "2"})).json()
        self.assertEqual([ch["ch"] for ch in live["channels"]], [2])
        r = await self.client.post("/api/files/close", json={"paths": [dat]}, headers=CHANGE)
        self.assertEqual((r.status, (await r.json())["closed"]), (200, 1))
        r = await self.client.post("/api/files/close", json={"paths": [dat]}, headers=CHANGE)
        self.assertEqual((await r.json())["closed"], 0)
        for bad in ({"paths": "x"}, {"paths": [1]}, {"paths": ["a"] * 65}, {}):
            r = await self.client.post("/api/files/close", json=bad, headers=CHANGE)
            self.assertEqual(r.status, 400, bad)
        d = await (await self.client.get("/api/files/waveforms", params=q)).json()   # opened again when asked again
        self.assertEqual(len(d["channels"]), 8)

    async def test_combined(self):
        """The combined view: channels of several boards in one plot, record k of the first channel and of the others
        the record nearest in time within the matching window; time 0 at each trigger or placed by the timestamps."""
        dat = os.path.join(self.root, "data", "run00096.dat")
        write_dat(dat, [(10010, 1000, 0), (10021, 1002, 0), (10032, 2000, 0), (10010, 3000, 0), (10021, 2999, 0)], nsamps=40)
        q = {"path": dat, "traces": "1:0,2:1,3:2", "bins": "100", "y": "raw"}
        d = await (await self.client.get("/api/files/combined", params=q)).json()
        self.assertEqual((d["events"], d["event"], d["window_ns"]), (2, 0, 1000))
        got = [(x["board"], x["ch"], x["present"], x["dt_ns"], x["why"]) for x in d["traces"]]
        self.assertEqual(got, [(1, 0, True, 0.0, ""), (2, 1, True, 4.0, ""), (3, 2, False, None, "nothing within the matching window")])
        self.assertEqual(d["traces"][1]["x0_ns"], d["traces"][0]["x0_ns"])          # time 0: each one's trigger
        d = await (await self.client.get("/api/files/combined", params={**q, "align": "timestamp", "window": "3000", "event": "1"})).json()
        t = d["traces"]
        self.assertEqual([x["present"] for x in t], [True, True, True])            # 2000 is 1000 ticks = 2 µs from 3000
        self.assertEqual((t[1]["dt_ns"], t[1]["x0_ns"] - t[0]["x0_ns"]), (-2.0, -2.0))   # placed by its timestamp
        self.assertEqual(d["spread_ns"], 2000.0)
        mv = (await (await self.client.get("/api/files/combined", params={**q, "y": "mv"})).json())["traces"][0]
        self.assertEqual(set(mv["y"]), {0.0})                                         # the samples are all 8192: 0 mV
        live = await (await self.client.get("/api/live/combined", params={"traces": "1:0,2:1"})).json()
        self.assertEqual([x["why"] for x in live["traces"]], ["no waveform of the first channel yet"] * 2)
        for bad in ({"traces": "1-0"}, {"traces": "1:9"}, {"traces": ",".join(f"{b}:{c}" for b in range(1, 4) for c in range(8))},
                    {"y": "volts"}, {"align": "x"}, {"window": "1"}, {"t0": "nan"}):
            r = await self.client.get("/api/files/combined", params={**q, **bad})
            self.assertEqual(r.status, 400, bad)

    async def test_full_samples_and_edges(self):
        """The scope tools: full=1 sends every sample (not the thinned curve), and a range measured gives the samples
        at both of its edges."""
        dat = os.path.join(self.root, "data", "run00097.dat")
        with open(dat, "wb") as f:
            y = (8192 + np.arange(3000) % 7).astype("<u2")                     # 3000 samples: thinned for 100 bins
            f.write(HEADER.pack((0xB1 << 24) | (24 + 2 * len(y)), 10010, 100, 0) + y.tobytes())
        q = {"path": dat, "board": "1", "trigger": "0", "bins": "100", "channels": "0", "m0": "10", "m1": "20"}
        thin = (await (await self.client.get("/api/files/waveforms", params=q)).json())["channels"][0]
        self.assertEqual(thin["data"]["mode"], "envelope")
        self.assertEqual((thin["measure"]["first"], thin["measure"]["last"]), (8192 + 10 % 7, 8192 + 19 % 7))
        full = (await (await self.client.get("/api/files/waveforms", params={**q, "full": "1"})).json())["channels"][0]
        self.assertEqual((full["data"]["mode"], full["data"]["x0"], len(full["data"]["y"]), full["data"]["cut"]), ("raw", 0, 3000, False))
        self.assertEqual(full["data"]["y"][:8], [8192, 8193, 8194, 8195, 8196, 8197, 8198, 8192])
        self.assertEqual((await self.client.get("/api/files/waveforms", params={**q, "full": "2"})).status, 400)


def write_records(path, recs):
    """A .dat file of records (chid, ttt, samples)."""
    with open(path, "wb") as f:
        for chid, ttt, samples in recs:
            samples = np.asarray(samples, "<u2")
            f.write(HEADER.pack((0xB1 << 24) | (24 + 2 * len(samples)), chid, ttt, 7) + samples.tobytes())


def quiet_main(argv):
    """The builder's command line, without its printing."""
    with contextlib.redirect_stdout(io.StringIO()):
        return eventbuild.main(argv)


class EventBuildTests(unittest.TestCase):
    """Every card per trigger (core/eventbuild.py): the grouping, and NAME_events.root read back."""

    def test_group(self):
        chid = np.array([10010, 10021, 10032, 10010, 10021, 10010, 10043])
        ttt = np.array([100, 102, 600, 103, 2000, 2001, 9000], np.uint64)
        order, starts = eventbuild.group(ttt, chid, 500)
        ends = np.append(starts[1:], len(order))
        got = [[(int(chid[i]), int(ttt[i])) for i in order[a:b]] for a, b in zip(starts, ends)]
        self.assertEqual(got, [[(10010, 100), (10021, 102)],          # 10010 again: the next event begins
                               [(10010, 103), (10032, 600)],          # 497 ticks: still in the window
                               [(10021, 2000), (10010, 2001)], [(10043, 9000)]])
        order, starts = eventbuild.group(ttt, chid, 500, per_card=True)
        self.assertEqual(len(starts), 7)                              # four cards: never two in one event
        self.assertEqual(sorted(order.tolist()), list(range(7)))      # every waveform once
        self.assertEqual(len(eventbuild.group(ttt[:0], chid[:0], 500)[1]), 0)
        self.assertFalse(eventbuild.cards_apart(3, 8))
        self.assertTrue(eventbuild.cards_apart(0, 2))
        self.assertFalse(eventbuild.cards_apart(0, 1))
        self.assertFalse(eventbuild.cards_apart(None, 8))

    def test_build(self):
        import uproot
        root = os.path.join(TMP, "eventbuild")
        shutil.rmtree(root, ignore_errors=True)
        os.makedirs(root)
        dat = os.path.join(root, "run00090_file0000.dat")
        rng = np.random.default_rng(5)
        wave = {}
        recs = []
        for k, t0 in enumerate((10_000, 20_000, 30_000)):            # 3 triggers on 2 cards of 2 channels
            for chid, off in ((10010, 0), (10011, 0), (10020, 2), (10021, 3)):
                n = 40 if chid != 10021 else 60
                w = rng.integers(8000, 8300, n)
                wave[(k, chid)] = w
                recs.append((chid, t0 + off, w))
        recs.append((10020, 50_000, np.arange(30)))                    # a lone waveform: an event of its own
        recs[2], recs[5] = recs[5], recs[2]                           # not in time order in the file
        write_records(dat, recs)
        self.assertEqual(quiet_main([dat]), 0)                    # NAME_events.root next to it
        out = eventbuild.events_name(dat)
        self.assertTrue(out.endswith("run00090_file0000_events.root"))
        with uproot.open(out) as f:
            t = f["events"]
            self.assertEqual(t.num_entries, 4)
            a = t.arrays(library="np")
            settings = json.loads(str(f["settings"]))
        self.assertEqual(a["n_channels"].tolist(), [4, 4, 4, 1])
        self.assertEqual(a["n_cards"].tolist(), [2, 2, 2, 1])
        self.assertEqual(a["ttt"].tolist(), [10_000, 20_000, 30_000, 50_000])
        self.assertEqual(a["time_ns"].tolist(), [20_000, 40_000, 60_000, 100_000])
        self.assertEqual(a["ch10021_dt_ns"].tolist(), [6, 6, 6, 0])
        self.assertEqual(a["ch10020_found"].tolist(), [True] * 4)
        self.assertEqual(a["ch10011_found"].tolist(), [True, True, True, False])
        self.assertEqual(a["ch10021_nsamps"].tolist(), [60, 60, 60, 0])
        for k in range(3):
            for chid in (10010, 10011, 10020, 10021):
                self.assertEqual(a[f"ch{chid}_chdata"][k].tolist(), wave[(k, chid)].tolist())
            self.assertAlmostEqual(float(a["ch10010_baseline"][k]), float(wave[(k, 10010)][:20].mean()), places=3)
        self.assertEqual(a["ch10020_chdata"][3].tolist(), list(range(30)))
        self.assertEqual(len(a["ch10010_chdata"][3]), 0)
        self.assertEqual((settings["events"], settings["waveforms"], settings["cards"], settings["window_ns"],
                          settings["events_with_every_channel"]), (4, 13, "together", 1000.0, 3))
        # start mode 0 (software start) with two cards: their tags do not compare, each card has its own events
        cfg = default_config()
        cfg.global_config.ctrlmode = 0
        save_config(cfg, os.path.join(root, "run00090_file0000.conf"))
        os.remove(out)
        self.assertEqual(quiet_main([dat, out, "--window", "100"]), 0)
        with uproot.open(out) as f:
            self.assertEqual(f["events"]["n_cards"].array(library="np").tolist(), [1] * 7)
            self.assertEqual(json.loads(str(f["settings"]))["cards"], "apart")
        os.remove(out)
        self.assertEqual(quiet_main([dat, out, "--across-cards"]), 0)     # unless asked
        with uproot.open(out) as f:
            self.assertEqual(f["events"].num_entries, 4)
        with open(dat, "r+b") as f:                                     # a damaged file
            f.seek(0)
            f.write(b"\0" * 4)
        self.assertEqual(quiet_main([dat, out]), 2)


class EventWebTests(WebTestCase):
    """Events after a run (the setting build_events), on request (Tools, Data file), and as a text file."""
    settings_extra = {"build_events": True, "event_window_ns": 1000}

    async def test_events(self):
        self.station.cfg.global_config.daqruntime = 2
        await self.login("oper1")
        r = await self.client.post("/api/run/start", headers=CHANGE)
        run_dir = (await r.json())["run_dir"]

        async def built():
            h = self.station.converter.history
            return not self.station.runs.active and any(x["kind"] == "build" for x in h) and not self.station.converter.busy()
        await self.wait(built, 90, "the events of the run")
        result = [x for x in self.station.converter.history if x["kind"] == "build"][-1]
        self.assertEqual(result["status"], "ok", result)
        with open(os.path.join(run_dir, "run.json")) as f:
            summary = json.load(f)
        dat = summary["data_files"][0]
        self.assertEqual(result["root"], dat[:-4] + "_events.root")
        self.assertEqual(summary["event_files"][os.path.basename(dat)]["status"], "ok")
        self.assertEqual(result["waveforms_dat"], len(index_file(dat)))
        self.assertTrue(result["events"] > 0)
        # asked for on the Tools page: refused over an existing file, queued for a file of the data folder
        r = await self.client.post("/api/root/build", json={"path": dat}, headers=CHANGE)
        self.assertEqual(r.status, 409)                                 # it has its events already: not again
        self.assertIn("exists already", (await r.json())["error"])
        mine = os.path.join(self.root, "data", "run00091.dat")
        shutil.copy(dat, mine)
        shutil.copy(dat[:-4] + ".conf", mine[:-4] + ".conf")       # its configuration goes with it
        for bad in ({"path": mine, "window_ns": 1}, {"path": mine, "window_ns": "x"}, {"path": mine, "window_ns": True}):
            r = await self.client.post("/api/root/build", json=bad, headers=CHANGE)
            self.assertEqual(r.status, 400, bad)
        r = await self.client.post("/api/root/build", json={"path": mine, "window_ns": 200}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        out = (await r.json())["out"]

        async def done():
            return os.path.exists(out) and not self.station.converter.busy()
        await self.wait(done, 60, "the requested events")
        r = await self.client.post("/api/root/build", json={"path": mine}, headers=CHANGE)
        self.assertEqual(r.status, 409)                                 # never over an existing file
        # the same events as text: asked first, then sent
        await self.logout()                                             # guests may save them too
        q = {"path": mine, "first": "0", "count": "3", "window": "200"}
        r = await self.client.get("/api/files/events_text", params={**q, "check": "1"})
        self.assertEqual(r.status, 200, await r.text())
        info = await r.json()
        n = min(3, info["total"])                   # software trigger (the lab's mode): one event per trigger round
        self.assertEqual((info["events"], info["name"]), (n, f"run00091_events0-{n - 1}.txt"))
        r = await self.client.get("/api/files/events_text", params=q)
        self.assertEqual(r.status, 200)
        self.assertIn(info["name"], r.headers["Content-Disposition"])
        text = await r.text()
        self.assertIn("software trigger", text.split("\n")[1])     # the window was made wider, and it says so
        blocks = text.split("Event number: ")[1:]
        self.assertEqual([int(b.split("\n", 1)[0]) for b in blocks], list(range(n)))
        import uproot
        with uproot.open(out) as f:
            a = f["events"].arrays(["n_channels", "ch10010_nsamps", "ch10010_chdata"], entry_start=0, entry_stop=n,
                                   library="np")
        for b, n, cnt, data in zip(blocks, a["n_channels"], a["ch10010_nsamps"], a["ch10010_chdata"]):
            head = dict(line.split(": ", 1) for line in b.split("\n")[1:5])
            chans = head["Channels"].split()
            self.assertEqual(len(chans), n)                             # the same events as the ROOT file
            rows = [line.split("\t") for line in b.split("\n")[5:] if line]
            self.assertEqual(len(rows), max(int(x) for x in head["Samples"].split()))
            if cnt:
                col = chans.index("10010")
                self.assertEqual([int(r[col]) for r in rows[:cnt]], data.tolist())
        for bad in ({**q, "first": "100000000"}, {**q, "count": "0"}, {**q, "window": "1"}, {**q, "count": "100001"}):
            r = await self.client.get("/api/files/events_text", params={**bad, "check": "1"})
            self.assertEqual(r.status, 400, (bad, await r.text()))
        r = await self.client.get("/api/files/events_text", params={**q, "count": "100000", "check": "1"})
        self.assertEqual((r.status, (await r.json())["events"]), (200, info["total"]))         # to the last event
        old, files_module.EXPORT_MAX_SAMPLES = files_module.EXPORT_MAX_SAMPLES, 100
        try:
            r = await self.client.get("/api/files/events_text", params=q)
            self.assertEqual(r.status, 400)
            self.assertIn("too many", (await r.json())["error"])
        finally:
            files_module.EXPORT_MAX_SAMPLES = old


class TimestampTests(WebTestCase):
    async def test_timestamps(self):
        """The Timestamps tool: a file's waveforms in time order (not in file order), each with the interval to
        the previous waveform of its channel; pages, a card or channel only, and the page of a time."""
        dat = os.path.join(self.root, "data", "run00099.dat")
        recs = [(10021, 1000 * k + 500, 3 * k) for k in range(1, 6)]               # card 2 first in the file
        recs += [(10010, 1000 * k, 7 * k) for k in range(1, 21)] + [(10013, 3000, 1)]
        with open(dat, "wb") as f:
            for chid, ttt, tbusy in recs:
                f.write(HEADER.pack((0xB1 << 24) | (24 + 2 * 4), chid, ttt, tbusy) + np.full(4, 8192, "<u2").tobytes())
        q = {"path": dat, "size": "10"}
        r = await self.client.get("/api/files/timestamps", params=q)                # a guest may look
        self.assertEqual(r.status, 200, await r.text())
        d = await r.json()
        self.assertEqual((d["waveforms"], d["rows_total"], d["pages"], d["boards"], d["first"], d["last"]),
                         (26, 26, 3, [1, 2], 1000, 20000))
        self.assertEqual([row[3] for row in d["rows"]], [1000, 1500, 2000, 2500, 3000, 3000, 3500, 4000, 4500, 5000])
        self.assertEqual(d["rows"][0], [1, 1, 0, 1000, -1, 4, 7])                  # number, card, channel, ttt, dt, ...
        self.assertEqual(d["rows"][4], [5, 1, 0, 3000, 1000, 4, 21])
        self.assertEqual(d["rows"][5], [6, 1, 3, 3000, -1, 4, 1])                  # the same time: by chid
        d = await (await self.client.get("/api/files/timestamps", params={**q, "page": "1"})).json()
        self.assertEqual((d["page"], d["rows"][0][0], d["rows"][-1][0]), (1, 11, 20))
        d = await (await self.client.get("/api/files/timestamps", params={**q, "board": "2"})).json()
        self.assertEqual((d["rows_total"], d["first"], d["last"]), (5, 1500, 5500))
        self.assertEqual([(row[1], row[4]) for row in d["rows"]], [(2, -1)] + [(2, 1000)] * 4)
        d = await (await self.client.get("/api/files/timestamps", params={**q, "channel": "3"})).json()
        self.assertEqual([row[2] for row in d["rows"]], [3])
        d = await (await self.client.get("/api/files/timestamps", params={**q, "at": str(9000 * 2e-9)})).json()
        self.assertEqual((d["mark"], d["page"]), (14, 1))                            # 14 waveforms before 9000
        for bad in ({"path": RUN00001}, {**q, "at": "-1"}, {**q, "size": "5"}, {**q, "board": "x"}):
            r = await self.client.get("/api/files/timestamps", params=bad)
            self.assertIn(r.status, (400, 403), bad)


class BrowseTests(WebTestCase):
    async def test_browse(self):
        """Operators may look into any folder the server can read (to choose a configuration, a program or a
        folder); viewers may not. A file's path gives its folder with that file named; dot-files only on request."""
        folder = os.path.join(self.root, "elsewhere")
        os.makedirs(os.path.join(folder, "sub"))
        for name in ("b.conf", "A.conf", ".hidden.conf", "run.sh"):
            with open(os.path.join(folder, name), "w") as f:
                f.write("x")
        os.chmod(os.path.join(folder, "run.sh"), 0o755)
        q = {"dir": folder}
        self.assertEqual((await self.client.get("/api/browse", params=q)).status, 401)     # a guest
        await self.login("view1")
        self.assertEqual((await self.client.get("/api/browse", params=q)).status, 403)     # a viewer
        await self.login("oper1")
        r = await self.client.get("/api/browse", params=q)
        self.assertEqual(r.status, 200, await r.text())
        d = await r.json()
        self.assertEqual(d["folder"], folder)
        self.assertEqual(d["parent"], self.root)
        self.assertEqual([e["name"] for e in d["entries"]], ["sub", "A.conf", "b.conf", "run.sh"])   # folders first
        self.assertEqual({e["name"]: e.get("exec") for e in d["entries"]}["run.sh"], True)
        self.assertIn({"label": "configuration", "path": self.root}, d["places"])
        self.assertEqual(d["places"][-1], {"label": "computer", "path": "/"})
        d = await (await self.client.get("/api/browse", params={**q, "hidden": "1"})).json()
        self.assertIn(".hidden.conf", [e["name"] for e in d["entries"]])
        d = await (await self.client.get("/api/browse", params={"dir": os.path.join(folder, "b.conf")})).json()
        self.assertEqual((d["folder"], d["file"]), (folder, "b.conf"))
        d = await (await self.client.get("/api/browse")).json()                           # no dir: the configuration's
        self.assertEqual(d["folder"], self.root)
        r = await self.client.get("/api/browse", params={"dir": os.path.join(folder, "nothing")})
        self.assertEqual(r.status, 404)
        locked = os.path.join(folder, "locked")
        os.makedirs(locked)
        os.chmod(locked, 0)
        try:
            if not os.access(locked, os.R_OK):                                             # (not as root)
                self.assertEqual((await self.client.get("/api/browse", params={"dir": locked})).status, 403)
        finally:
            os.chmod(locked, 0o755)


class PageTests(WebTestCase):
    async def test_page_files(self):
        r = await self.client.get("/")
        html = await r.text()
        self.assertEqual(r.status, 200)
        self.assertIn("XIAOLAB DAQ", html)
        self.assertNotIn("{{version}}", html)
        self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
        for src in re.findall(r'(?:src|href)="(/static/[^"?]+)', html):
            self.assertEqual((await self.client.get(src)).status, 200, src)

    def test_chinese_texts(self):
        """Every text of the page that goes through t() or is marked T() in a table has a Chinese translation,
        and so has every word the server sends for the page to show (modes, statuses, roles, ...)."""
        js = "".join(open(p, encoding="utf-8").read() for p in glob.glob(str(STATIC / "js" / "**" / "*.js"),
                                                                           recursive=True))
        if not js:
            self.skipTest("no page scripts yet")
        with open(STATIC / "i18n" / "zh.json", encoding="utf-8") as f:
            zh = json.load(f)
        used = {text.replace("\\'", "'").replace('\\"', '"')
                for _, text in re.findall(r"""\b[tT]\(\s*(["'])((?:\\.|(?!\1).)*)\1""", js)}
        from xiaolab_daq_gui.core.daqconfig import CTRL_MODES, GLOBAL_SPECS, THRESHOLD_SPEC, TRIG_MODES
        from xiaolab_daq_gui.web.accounts import ROLES
        used |= set(TRIG_MODES.values()) | set(CTRL_MODES.values()) | {s.help for s in GLOBAL_SPECS.values()}
        used |= {s.unit for s in GLOBAL_SPECS.values() if s.unit} | {THRESHOLD_SPEC.unit}           # the units
        used |= {THRESHOLD_SPEC.help, "not documented", *ROLES, "raw data", "runs", "data",
                 "home", "configuration", "testDAQ", "computer",                    # chooser places
                 "the first channel has no waveform in this file", "no waveform of this channel in the file",
                 "nothing within the matching window", "no waveform of the first channel yet", "no waveform yet",
                 "not read out", "no waveform"}                                    # why a combined trace is missing
        used |= {"ok", "failed", "mismatch", "unchecked", "unreadable", "cancelled", "exists", "damaged",   # conversions
                 "queued", "running", "cancelling", "done"}                                      # jobs
        # the activity log (Users page: t(a.action)): the action of every station.activity(user, action, ...) call
        # (E13); the one action made from a value, "run ended: <phase>", with the phases a run ends in
        py = "".join(open(p, encoding="utf-8").read() for p in glob.glob(str(PROJECT / "src" / "**" / "*.py"),
                                                                           recursive=True))
        actions = re.findall(r"""\.activity\(\s*[^,()]+(?:\([^()]*\))?\s*,\s*(f?)(["'])((?:\\.|(?!\2).)*)\2""", py)
        self.assertEqual(len(actions), py.count(".activity("), "a station.activity call this test cannot read")
        self.assertEqual(sorted(text for f, _, text in actions if f), ["run ended: {state.phase}"])
        used |= {text for f, _, text in actions if not f} | {"run ended: finished", "run ended: failed"}
        missing = sorted(text for text in used if text not in zh)
        self.assertEqual(missing, [])
        # and no entry that nothing uses any more (E19): each is one of the texts above or written in a script or
        # in the server's code (as it is, or escaped in a JS or Python string)
        code = js + py + "".join(open(p, encoding="utf-8").read() for p in glob.glob(str(STATIC / "*.html")))
        unused = sorted(k for k in zh if k not in used and
                        not any(v in code for v in (k, json.dumps(k, ensure_ascii=False)[1:-1], k.replace("'", "\\'"))))
        self.assertEqual(unused, [])


class PageScriptTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node") or shutil.which("nodejs"), "needs node (Node.js)")
    def test_every_script_parses(self):
        """Every script of the page parses (F7): a syntax error in any of them leaves the page blank or without
        a tab. The scripts index.html loads with a plain <script> are read as classic scripts, all others as ES
        modules (app.js and what it imports). Through stdin: node --check of a file does not look at an ES
        module's syntax (node 22 passed a broken one)."""
        node = shutil.which("node") or shutil.which("nodejs")
        with open(STATIC / "index.html", encoding="utf-8") as f:
            classic = {m for m in re.findall(r'<script src="/static/([^"?]+)', f.read())}
        scripts = sorted(os.path.relpath(p, STATIC) for p in glob.glob(str(STATIC / "**" / "*.js"), recursive=True))
        self.assertIn("js/app.js", scripts)
        self.assertTrue(classic and classic <= set(scripts), classic)
        bad = []
        for name in scripts:
            kind = "commonjs" if name in classic else "module"
            with open(STATIC / name, "rb") as f:
                p = subprocess.run([node, f"--input-type={kind}", "--check"], stdin=f, capture_output=True, timeout=60)
            if p.returncode:
                err = p.stderr.decode(errors="replace").splitlines()
                bad.append(f"{name}: " + next((line for line in err if "Error" in line), err[-1] if err else "?"))
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
