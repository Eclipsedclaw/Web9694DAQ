"""Tests of the parts without Qt: config files, the raw stream, ROOT files, the live counters, testDAQ output."""

import contextlib
import glob
import io
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

import numpy as np

import xiaolab_daq_gui
from xiaolab_daq_gui import __version__
from xiaolab_daq_gui.core.daqconfig import (BoardConfig, ConfigError, DaqConfig, check_config, clean_note,
                                            config_from_text, config_to_text, data_folders, load_config,
                                            new_run_folder, next_run_number, note_from_text, parse_libconfig,
                                            read_note, save_config, valid_ip_suffix)
from xiaolab_daq_gui.core.livestats import LiveStats
from xiaolab_daq_gui.core import rootfile
from xiaolab_daq_gui.core.rawstream import HEADER, RawFollower, index_file, parse_records, read_samples
from xiaolab_daq_gui.core.rootfile import RootFile, RootFormatError, open_data_file
from xiaolab_daq_gui.core.system import folder_writable
from xiaolab_daq_gui.core.testdaq_output import OutputParser

# real data and programs, when present: in XIAOLAB_DAQ_WORKSPACE, else in the folder above this one
WORKSPACE = os.environ.get("XIAOLAB_DAQ_WORKSPACE") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
USER_CONF = os.path.join(WORKSPACE, "ad9694daqtrigchain", "build", "testdaq.conf")
RUN00001 = os.environ.get("XIAOLAB_DAQ_TEST_RUN") or next(iter(sorted(
    f for where in ("raw", "run00001/dat", "raw/run00001/dat")     # flat, or in run folders
    for f in glob.glob(os.path.join(WORKSPACE, "data", "*", "DAQ_yy_data", where, "run00001_file0000_*.dat")))), "")
RAW2ROOT = os.path.join(WORKSPACE, "ad9694daqtrigchain", "build", "raw2root_new")
TMP = os.environ.get("XIAOLAB_DAQ_TEST_TMP", tempfile.gettempdir())
APP = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(xiaolab_daq_gui.__file__))))  # tested folder
VERSION_SH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "version.sh")
# lab run 470's NAME.conf (no pulse_lim; folder and user names replaced), and that file loaded and saved by v1.0.40
LAB_CONF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "lab_run00470.conf")
LAB_SAVED_V1040 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "lab_run00470_saved_by_v1040.conf")


def lab_config():
    """The 8-card configuration the tests use, the same on every computer (F5): the cards of LAB_CONF with the
    settings of the lab's testdaq.conf that run00001 was taken with (records of 32042 samples, trigger mode 3, every
    channel read out, negative pulses, threshold 100). Until v1.0.88 the tests read the lab's testdaq.conf itself,
    so on another computer (or with another file there) they failed or tested something else."""
    cfg = load_config(LAB_CONF)[0]
    g = cfg.global_config
    g.rawdataFileDir, g.pulse_pre, g.pulse_post, g.trigmode, g.trig_post, g.daqruntime = \
        "/data/DAQ_yy_data/raw", 1020, 15000, 3, 100, 4
    for b in cfg.boards:
        b.channelenable, b.pulsePolarity, b.thresholds = 255, 0, [100] * 8
    return cfg


def pulse_lim_lines(text: str) -> tuple[dict, int]:
    """The pulse_lim lines of a configuration's text: {brdID: the lines in its board group}, and how many lie outside
    every board group."""
    groups = re.findall(r"^\{[^\n]*\n(.*?)^\}", text[text.index("board_config"):], flags=re.M | re.S)
    inside = {int(re.search(r"^\s*brdID\s*=\s*(\d+);", g, flags=re.M).group(1)):
              re.findall(r"^\s*pulse_lim\b.*$", g, flags=re.M) for g in groups}
    return inside, len(re.findall(r"^\s*pulse_lim\b", text, flags=re.M)) - sum(map(len, inside.values()))


def lab_conf_with_pulse_lim(value: str, brd: int = 8) -> str:
    """The lab file with pulse_lim written by hand into board brd's group (blanks around =, a comment)."""
    with open(LAB_CONF, encoding="utf-8") as f:
        text, n = re.subn(rf"^(\s*)brdID={brd};", rf"\g<0>\n\1pulse_lim = {value};   # by hand", f.read(), count=1,
                          flags=re.M)
    assert n == 1
    return text


class ConfigTests(unittest.TestCase):
    def test_libconfig_syntax(self):
        root = parse_libconfig('a = 0xFF; # comment\nb : "x" "y"; c = (1, 2.5, true); d = { e = -3; };')
        self.assertEqual(root, {"a": 255, "b": "xy", "c": [1, 2.5, True], "d": {"e": -3}})

    def test_lab_config_round_trip(self):
        cfg = lab_config()
        self.assertEqual(len(cfg.boards), 8)
        self.assertEqual(cfg.boards[0].IP, "63.19")
        self.assertEqual(cfg.window_samples, 32042)       # the length seen in run00001
        again, notes = config_from_text(config_to_text(cfg))
        self.assertEqual((again, notes), (cfg, []))

    @unittest.skipUnless(os.path.exists(USER_CONF), "testdaq.conf not here")
    def test_user_config_round_trip(self):
        """The testdaq.conf of this computer, whatever its settings, reads without notes and is written back the same."""
        cfg, notes = load_config(USER_CONF)
        self.assertEqual(notes, [])
        again, _ = config_from_text(config_to_text(cfg))
        self.assertEqual(again, cfg)

    def test_note(self):
        """The note rides along as # comments: the configuration reads the same, and the note comes back."""
        cfg = lab_config()
        note = clean_note("Cs-137 源 at 10 cm  \r\nHV 1450 V\n\n  indented\tline\x07")
        self.assertEqual(note, "Cs-137 源 at 10 cm\nHV 1450 V\n\n  indented\tline")
        text = config_to_text(cfg, note=note, header=["run folder /x", "started by someone"])
        self.assertEqual(note_from_text(text), note)
        self.assertEqual(config_from_text(text)[0], cfg)
        self.assertEqual(note_from_text(config_to_text(cfg)), "")
        self.assertEqual(len(clean_note("x" * 9000)), 4000)

    def test_checks(self):
        cfg = DaqConfig(boards=[BoardConfig(1, "63.19"), BoardConfig(1, "63.19"), BoardConfig(3, "1.019")])
        cfg.global_config.pulse_pre = 2000
        where = {p.where for p in check_config(cfg, check_paths=False) if p.level == "error"}
        self.assertIn("global.pulse_pre", where)
        self.assertIn("board 2.brdID", where)
        self.assertIn("board 2.IP", where)
        self.assertIn("board 3.IP", where)                # leading zero, testDAQ refuses it
        self.assertTrue(valid_ip_suffix("110.19"))
        self.assertFalse(valid_ip_suffix("192.168.63.19"))

    def test_threshold_checks(self):
        """A threshold counts from the baseline: negative ones are refused (testDAQ would send them as 65536 - n),
        and from 8192 up one warning says the level is outside the ADC range (only where thresholds are used)."""
        cfg = DaqConfig(boards=[BoardConfig(1, "63.19"), BoardConfig(2, "59.19")])
        cfg.global_config.trigmode = 0
        cfg.boards[0].thresholds[2] = -100
        cfg.boards[1].thresholds = [8500] * 8
        cfg.boards[1].channelenable = 0x7F                 # ch7 is off: its threshold does not matter
        problems = check_config(cfg, check_paths=False)
        errors = [p for p in problems if p.level == "error"]
        self.assertEqual([p.where for p in errors], ["board 1.ch2_threshold"])
        self.assertIn("65436", errors[0].message)
        far = [p for p in problems if "never trigger" in p.message]
        self.assertEqual(len(far), 1)                                       # one warning for all of them
        self.assertEqual((far[0].level, far[0].where), ("warning", "board 2.ch0_threshold"))
        self.assertIn("7 thresholds of 8192 or more", far[0].message)
        cfg.boards[1].thresholds = [8191] * 8
        self.assertFalse([p for p in check_config(cfg, check_paths=False) if "never trigger" in p.message])
        cfg.boards[1].thresholds = [9000] * 8
        cfg.global_config.trigmode = 3                                      # software trigger: thresholds unused
        self.assertFalse([p for p in check_config(cfg, check_paths=False) if "never trigger" in p.message])
        cfg.boards[0].thresholds[2] = 70000
        self.assertIn("outside [0, 65535]", [p for p in check_config(cfg, check_paths=False) if p.level == "error"][0].message)


class RecordLimitTests(unittest.TestCase):
    """pulse_lim, a board's record limit (card D5Q7): optional, kept in its board's group only, a whole number from
    10 to 32500 (600 before 2026-12-31, 1200 before card D8Q4); a file without it is saved exactly as before."""

    def setUp(self):
        os.makedirs(TMP, exist_ok=True)
        self.root = tempfile.mkdtemp(dir=TMP)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    @staticmethod
    def read(path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_without_it_saved_as_before(self):
        """A file without pulse_lim (lab run 470) loads and saves as v1.0.40 saved it, byte for byte but the time."""
        cfg, notes = load_config(LAB_CONF)
        self.assertEqual(notes, [])
        self.assertEqual([b.pulse_lim for b in cfg.boards], [None] * 8)
        path = os.path.join(self.root, "saved.conf")
        save_config(cfg, path, note=read_note(LAB_CONF))                    # as Save on the Configuration page
        new, old = self.read(path), self.read(LAB_SAVED_V1040)
        self.assertNotIn("pulse_lim", new)
        stamp = r" on \d{4}-\d\d-\d\d \d\d:\d\d:\d\d\n"
        self.assertEqual(re.sub(stamp, "\n", new, count=1), re.sub(stamp, "\n", old, count=1))

    def test_kept_in_its_board_only(self):
        """pulse_lim=2000 in board 8's group; another board's threshold changed; saved: exactly one line
        pulse_lim=2000; in board 8's group and none anywhere else, and it is the only line added."""
        src = os.path.join(self.root, "lab.conf")
        with open(src, "w", encoding="utf-8") as f:
            f.write(lab_conf_with_pulse_lim("2000"))
        cfg, notes = load_config(src)
        self.assertEqual(notes, [])
        self.assertEqual({b.brdID: b.pulse_lim for b in cfg.boards}, {**dict.fromkeys(range(1, 8)), 8: 2000})
        cfg.board_by_id(1).thresholds[0] = 450                              # another setting of another board
        path = os.path.join(self.root, "saved.conf")
        save_config(cfg, path, note=read_note(src))
        text = self.read(path)
        line = "    " + "pulse_lim=2000;".ljust(34) + "# record limit, pairs of samples; library default 32500"
        self.assertEqual(pulse_lim_lines(text), ({**{n: [] for n in range(1, 8)}, 8: [line]}, 0))
        self.assertEqual(len(re.findall(r"^\s*pulse_lim=2000;", text, flags=re.M)), 1)
        self.assertEqual(load_config(path)[0], cfg)                         # the threshold too
        cfg.board_by_id(8).pulse_lim = None                                 # the same file without it: one line less
        self.assertEqual(text.split("\n", 1)[1].replace(line + "\n", ""),
                         config_to_text(cfg, note=read_note(src)).split("\n", 1)[1])

    def test_refused_values(self):
        """Out of range, a decimal, text or true are refused with the place (testDAQ would stop at the first two and
        pass over the others without a word, so the board would keep 32500); 10, 32500 and hex are taken."""
        for value in ("9", "32501", "0", "-2000", "2000.0", "2e3", '"abc"', '"2000"', "true", "abc"):
            with self.subTest(value=value):
                with self.assertRaises(ConfigError) as caught:
                    config_from_text(lab_conf_with_pulse_lim(value))
                if value != "abc":                      # not libconfig at all: the parser names the line
                    self.assertIn("board 8.pulse_lim", str(caught.exception))
        for value, number in (("10", 10), ("600", 600), ("32500", 32500), ("0x7D0", 2000)):
            self.assertEqual(config_from_text(lab_conf_with_pulse_lim(value))[0].board_by_id(8).pulse_lim, number)
        cfg = config_from_text(lab_conf_with_pulse_lim("2000"))[0]
        self.assertFalse([p for p in check_config(cfg, check_paths=False) if "pulse_lim" in p.where])
        cfg.board_by_id(8).pulse_lim = 9                        # set by the program: the check stops the run
        self.assertIn("board 8.pulse_lim", {p.where for p in check_config(cfg, check_paths=False) if p.level == "error"})

    def test_from_10(self):
        """The user's request of 2026-12-31 (other uses later; the runs keep 600): the range starts at 10 pairs of
        samples (records of 10 samples, 20 ns; it was 600, and 1200 before card D8Q4). 10 and 600 are read and saved
        in their board's group; 600 passes the Check, 10 gets its warning (every record ends inside the trigger
        window) and no error; 9 is refused with the new range, by the file reader and by the Check."""
        for value in (10, 600):
            cfg = config_from_text(lab_conf_with_pulse_lim(str(value)))[0]
            self.assertEqual(cfg.board_by_id(8).pulse_lim, value)
            self.assertEqual([p.level for p in check_config(cfg, check_paths=False) if "pulse_lim" in p.where],
                             ["warning"] if value == 10 else [])
            path = os.path.join(self.root, f"saved_{value}.conf")
            save_config(cfg, path)
            line = "    " + f"pulse_lim={value};".ljust(34) + "# record limit, pairs of samples; library default 32500"
            self.assertEqual(pulse_lim_lines(self.read(path)), ({**{n: [] for n in range(1, 8)}, 8: [line]}, 0))
        with self.assertRaises(ConfigError) as caught:
            config_from_text(lab_conf_with_pulse_lim("9"))
        self.assertIn("board 8.pulse_lim is outside [10, 32500] (the record limit in pairs of samples; leave it out "
                      "for the board library's 32500)", str(caught.exception))
        cfg.board_by_id(8).pulse_lim = 9
        self.assertEqual([(p.level, p.message) for p in check_config(cfg, check_paths=False)
                          if p.where == "board 8.pulse_lim"],
                         [("error", "pulse_lim = 9 is outside [10, 32500] (testDAQ stops)")])
        # the senior (2026-12-31): records that end before the trigger (2 x limit - 10 <= 2 x pulse_pre) hold no pulse
        edge = (2 * cfg.global_config.pulse_pre + 10) // 2           # the highest such limit: 25 for pulse_pre 20
        for value, words in ((edge, "hold only baseline, no pulse"), (edge + 1, "counted as short")):
            cfg.board_by_id(8).pulse_lim = value
            [found] = [p for p in check_config(cfg, check_paths=False) if p.where == "board 8.pulse_lim"]
            self.assertEqual(found.level, "warning")
            self.assertIn(words, found.message)


class RunFolderTests(unittest.TestCase):
    """A folder per run: <raw data folder>/runNNNNN/dat (.dat, .conf) and runNNNNN/root (.root)."""

    def setUp(self):
        os.makedirs(TMP, exist_ok=True)
        self.root = tempfile.mkdtemp(dir=TMP)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def touch(self, name):
        path = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        return path

    def test_next_number(self):
        """1 + the highest number anywhere a run's files lie, not the newest file's (that gave numbers twice)."""
        self.assertEqual(next_run_number(self.root), 0)
        self.touch("raw/run00074_file0000_20261126_180656.dat")
        self.touch("raw/run00073_file0001_20261126_170256.root")
        self.touch("raw/run00068_file0000_20261126_154402.dat")           # the newest file: no matter
        self.assertEqual(next_run_number(self.root), 75)
        self.touch("run00080/dat/run00080_file0000_20261127_100000.dat")
        self.assertEqual(next_run_number(self.root), 81)
        self.touch("run00090/muon/plots/run00999_file0000_20990101_000000.dat")   # deeper than a run's files
        self.assertEqual(next_run_number(self.root), 91)
        self.touch("run00095_20261119_175732/root/run00095_file0000_20261119_175732.root")   # an old number's twin
        self.assertEqual(next_run_number(self.root), 96)
        shutil.rmtree(os.path.join(self.root, "run00095_20261119_175732"))
        number, dat = new_run_folder(self.root)
        self.assertEqual((number, dat), (91, os.path.join(self.root, "run00091", "dat")))
        self.assertTrue(os.path.isdir(dat))
        self.assertEqual(new_run_folder(self.root)[0], 92)

    def test_paths(self):
        """In a run folder the .conf lies with the .dat and the ROOT files in root; elsewhere all side by side."""
        run = os.path.join(self.root, "run00075")
        dat = os.path.join(run, "dat", "run00075_file0000_20261127_100000.dat")
        root = os.path.join(run, "root", "run00075_file0000_20261127_100000.root")
        self.assertEqual(data_folders(dat), (os.path.join(run, "dat"), os.path.join(run, "root")))
        self.assertEqual(data_folders(root), data_folders(dat))
        flat = os.path.join(self.root, "raw", "run00071_file0000_20261126_154749.dat")
        self.assertEqual(data_folders(flat), (os.path.join(self.root, "raw"),) * 2)
        twin = os.path.join(self.root, "run00068_20261119_175732", "root", "run00068_file0000_20261119_175732.root")
        self.assertEqual(data_folders(twin)[0], os.path.join(self.root, "run00068_20261119_175732", "dat"))
        other = os.path.join(self.root, "x", "dat", "run00001_file0000_20261028_172125.dat")   # dat, not in a run folder
        self.assertEqual(data_folders(other), (os.path.join(self.root, "x", "dat"),) * 2)

    def test_run_number_line(self):
        """The run's number goes into its testdaq.conf only, as runNumber; reading the file back ignores it."""
        cfg = DaqConfig()
        text = config_to_text(cfg, run_number=75)
        self.assertEqual(parse_libconfig(text)["global_config"]["runNumber"], 75)
        self.assertNotIn("runNumber", config_to_text(cfg))
        again, notes = config_from_text(text)
        self.assertFalse(any("runNumber" in n for n in notes))
        self.assertEqual(again.global_config.daqruntime, cfg.global_config.daqruntime)

    def test_multi_thread_setting(self):
        """multiThread (testDAQ of 2026-12-16): 1 when the file has none, without a note; written into every file;
        only 0 and 1, as testDAQ stops at other values."""
        text = config_to_text(DaqConfig(boards=[BoardConfig(1, "63.19")]))
        self.assertEqual(parse_libconfig(text)["global_config"]["multiThread"], 1)
        cfg, notes = config_from_text(re.sub(r"^\s*multiThread=.*\n", "", text, flags=re.M))
        self.assertEqual((cfg.global_config.multiThread, notes), (1, []))
        cfg.global_config.multiThread = 0
        self.assertEqual(config_from_text(config_to_text(cfg))[0].global_config.multiThread, 0)
        self.assertEqual([p for p in check_config(cfg, check_paths=False) if "multiThread" in p.where], [])
        cfg.global_config.multiThread = 2
        self.assertIn("global.multiThread", {p.where for p in check_config(cfg, check_paths=False) if p.level == "error"})


@unittest.skipUnless(os.path.exists(RUN00001), "needs run00001")
class RealRunTests(unittest.TestCase):
    """run00001 (2026-10-28): the numbers analyze_baseline.py found."""

    def test_counts(self):
        cfg = lab_config()
        stats = LiveStats(cfg)
        for r in index_file(RUN00001):
            stats.add(r)
        stats.finish()
        t = stats.totals()
        self.assertEqual((t["waveforms"], t["short"], t["missing"], t["triggers"]), (315, 70, 5, 5))
        self.assertEqual({b.triggers for b in stats.boards.values()}, {5})              # every card
        self.assertTrue(all(0.5 < b.recent_rate_hz < 2 for b in stats.boards.values()))   # the ~1 Hz software trigger
        cfg.global_config.trigmode = 0              # self-trigger: the same triggers per card, but none missing
        stats = LiveStats(cfg)
        for r in index_file(RUN00001):
            stats.add(r)
        stats.finish()
        self.assertEqual((stats.totals()["missing"], {b.triggers for b in stats.boards.values()}), (0, {5}))

    def test_growing_file(self):
        """Reading the file in random pieces, as while testDAQ writes it, gives the same records."""
        with open(RUN00001, "rb") as f:
            data = f.read()
        whole, _ = parse_records(data)
        path = os.path.join(TMP, "growing.dat")
        follower, got, pos = RawFollower(path), [], 0
        rng = random.Random(1)
        with open(path, "wb") as out:
            while pos < len(data):
                step = rng.randint(1, 300000)
                out.write(data[pos:pos + step])
                out.flush()
                pos += step
                got += follower.poll()
        got += follower.poll()
        follower.close()
        os.remove(path)
        self.assertEqual([(r.chid, r.ttt, r.nsamps) for r in got], [(r.chid, r.ttt, r.nsamps) for r in whole])


@unittest.skipUnless(os.path.exists(RUN00001) and os.access(RAW2ROOT, os.X_OK),
                     "needs run00001 and raw2root_new")
class RootTests(unittest.TestCase):
    """raw2root_new's ROOT file of run00001 holds the same waveforms as the .dat file, and reads the same."""

    @classmethod
    def setUpClass(cls):
        cls.dir = os.path.join(TMP, "root")
        shutil.rmtree(cls.dir, ignore_errors=True)
        os.makedirs(cls.dir)
        cls.root = os.path.join(cls.dir, "run00001.root")
        subprocess.run([RAW2ROOT, RUN00001, cls.root], cwd=cls.dir, env=dict(os.environ, ROOT_HIST="0"),
                       check=True, capture_output=True)

    def test_same_waveforms(self):
        f = RootFile(self.root)
        try:
            records, dat = f.records(), index_file(RUN00001)
            key = lambda r: (r.chid, r.ttt, r.tbusy, r.nsamps)   # noqa: E731
            self.assertEqual(sorted(map(key, records)), sorted(map(key, dat)))
            self.assertEqual([r.ttt for r in records], sorted(r.ttt for r in records))     # in time order
            by_trigger = {(r.chid, r.ttt): r for r in dat}
            for r in records[::25]:
                self.assertTrue(np.array_equal(f.samples(r), read_samples(RUN00001, by_trigger[(r.chid, r.ttt)])))
        finally:
            f.close()

    def test_counts(self):
        """From the ROOT file, the live counters find the numbers of the .dat file (RealRunTests)."""
        cfg = lab_config()
        records, _, close = open_data_file(self.root)
        close()
        stats = LiveStats(cfg)
        for r in records:
            stats.add(r)
        stats.finish()
        t = stats.totals()
        self.assertEqual((t["waveforms"], t["short"], t["missing"], t["triggers"]), (315, 70, 5, 5))

    def test_check(self):
        """python -m xiaolab_daq_gui.core.rootfile: 0 the same waveforms, 1 different, 2 not readable."""
        shorter = os.path.join(self.dir, "first_100.dat")      # the first 100 waveforms of run00001
        with open(RUN00001, "rb") as f:
            data = f.read(index_file(RUN00001)[100].offset)
        with open(shorter, "wb") as f:
            f.write(data)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(rootfile.main([RUN00001, self.root]), 0)
            self.assertEqual(rootfile.main([shorter, self.root]), 1)
            self.assertEqual(rootfile.main([RUN00001, RUN00001]), 2)
        with self.assertRaises(RootFormatError):
            RootFile(RUN00001)


class StreamTests(unittest.TestCase):
    def test_bad_header(self):
        from xiaolab_daq_gui.core.rawstream import StreamError
        with self.assertRaises(StreamError):
            parse_records(HEADER.pack(0x12000040, 10010, 0, 0) + bytes(40))

    def test_newest_samples_only(self):
        """with_samples="newest" (the live view): every header, the samples only of each channel's newest record
        and of its newest one with samples; those as a full read gives them."""
        def rec(chid, ttt, values):
            return HEADER.pack(0xB1 << 24 | 24 + 2 * len(values), chid, ttt, ttt) + struct.pack(f"<{len(values)}H", *values)
        data = (rec(10010, 1, [5, 6, 7, 8]) + rec(10011, 1, [1, 2]) + rec(10010, 2, [9, 10, 11])
                + rec(10011, 2, [3, 4, 5, 6, 7]) + rec(10010, 3, []) + rec(10012, 3, [42]) + b"\xb1\x00")   # + a partial one
        full, used = parse_records(data)
        newest, used2 = parse_records(data, 100, with_samples="newest")
        heads = lambda rs, base: [(r.chid, r.ttt, r.tbusy, r.nsamps, r.protocol, r.offset - base) for r in rs]
        self.assertEqual((heads(newest, 100), used2), (heads(full, 0), used))
        self.assertEqual([i for i, r in enumerate(newest) if r.samples is not None], [2, 3, 4, 5])
        for a, b in zip(full, newest):
            if b.samples is not None:
                self.assertEqual(b.samples.tolist(), a.samples.tolist())
        self.assertTrue(all(r.samples is None for r in parse_records(data, with_samples=False)[0]))


class OutputTests(unittest.TestCase):
    def test_lines(self):
        cfg = DaqConfig(boards=[BoardConfig(1, "63.19"), BoardConfig(2, "59.19")])
        p = OutputParser(cfg)
        for line in ["Found 2 boards in configuration.", "runNum 7", "setting para",
                     "192.168.63.19 is board Master ", "configuring para", " my_ad9694[j].getStatus = 2",
                     "setting para", "configuring para", " my_ad9694[j].getStatus = 2",
                     "brd 192.168.63.19 running =1", "brd 192.168.59.19 running =1",
                     "run started due to first ext trigger within 0.5 sec", "data file /x/run00008_file0000_a.dat",
                     "t 2 s  bandwidth 3.91 MB/s  nEvtTot 128", "stop requested at t 2 s, ending the run",
                     "ch 10010 rate 1.24 Hz  tmax 4.09 tbusy 1.00 sec "]:
            p.feed(line)
        s = p.finish(0)
        self.assertEqual(s.next_run_number, 8)
        self.assertEqual((s.t, s.bandwidth, s.events), (2, 3.91, 128))
        self.assertTrue(s.stop_requested)
        self.assertEqual(s.channel_rates[10010][0], 1.24)
        self.assertEqual([b.state for b in s.boards], ["closed", "closed"])

    def test_errors_go_to_the_right_board(self):
        cfg = DaqConfig(boards=[BoardConfig(1, "63.19"), BoardConfig(2, "59.19")])
        p = OutputParser(cfg)
        for line in ["setting para", "configuring para", " my_ad9694[j].getStatus = 2",
                     "error Message = no ack", " board is not connected!!! "]:
            p.feed(line)
        s = p.finish(1)
        self.assertEqual((s.boards[0].state, s.boards[1].state), ("configured", "error"))
        self.assertEqual(s.phase, "failed")


class SimulatorTests(unittest.TestCase):
    def test_run_length(self):
        """Like testDAQ since 2026-11-07, the simulator ends the run at daqruntime (it used to round 1 s up to
        2 s), and its last 't N s' line comes after its last read, with the final count of the data file."""
        cfg = lab_config()
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            cfg.global_config.rawdataFileDir, cfg.global_config.daqruntime = d, 1
            conf = os.path.join(d, "t.conf")
            save_config(cfg, conf)
            run = subprocess.run([sys.executable, "-m", "xiaolab_daq_gui.testing.fake_testdaq", "-c", conf,
                                  "--rate", "10", "--seed", "1"], capture_output=True, text=True, timeout=60, cwd=d)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertRegex(run.stdout, r"multi-thread reading: \d+ board threads and a writer thread")
            parser = OutputParser(cfg)
            for line in run.stdout.splitlines():
                parser.feed(line)
            records = index_file(parser.state.data_files[0])
            self.assertEqual((parser.state.t, parser.state.run_time), (1, 1))
            self.assertEqual(parser.state.events, len(records))
            span = (max(r.ttt for r in records) - min(r.ttt for r in records)) * 2e-9
            self.assertLess(span, 1.0)          # 10 Hz for 1 s: at most 10 triggers, 0.9 s apart
            self.assertGreater(len(records), 0)

    def test_record_limit(self):
        """The senior's review (2026-12-31): the simulator obeys a board's pulse_lim as the boards do, records of
        2 x pulse_lim - 10 samples (10 gives 10, 300 gives 590 of the window's 32042), so that the tests can cover
        short records; it ignored the key before. The other boards keep the whole window."""
        cfg = lab_config()
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            cfg.global_config.rawdataFileDir, cfg.global_config.daqruntime = d, 1
            cfg.boards[0].pulse_lim, cfg.boards[-1].pulse_lim = 300, 10
            conf = os.path.join(d, "t.conf")
            save_config(cfg, conf)
            run = subprocess.run([sys.executable, "-m", "xiaolab_daq_gui.testing.fake_testdaq", "-c", conf,
                                  "--rate", "10", "--seed", "1"], capture_output=True, text=True, timeout=60, cwd=d)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            parser = OutputParser(cfg)
            for line in run.stdout.splitlines():
                parser.feed(line)
            lengths = {}
            for r in index_file(parser.state.data_files[0]):
                lengths.setdefault(r.brdID, set()).add(r.nsamps)
        full = cfg.window_samples
        self.assertEqual(lengths, {b.brdID: {min(full, 2 * b.pulse_lim - 10) if b.pulse_lim else full}
                                   for b in cfg.boards if b.channelenable})
        self.assertEqual((lengths[cfg.boards[0].brdID], lengths[cfg.boards[-1].brdID]), ({590}, {10}))


class SystemTests(unittest.TestCase):
    def test_folder_writable(self):
        self.assertTrue(folder_writable(os.path.join(TMP, "not", "made", "yet")))     # it could be made
        self.assertFalse(folder_writable("/proc/xiaolab_daq_test"))                    # nobody can make it
        self.assertFalse(folder_writable("/etc/hostname"))                             # a file, not a folder


class VersionTests(unittest.TestCase):
    def test_version_in_changelog(self):
        """The code's version has its own heading in CHANGELOG.md (in the source folder and in a build)."""
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")
        with open(os.path.join(APP, "CHANGELOG.md"), encoding="utf-8") as f:
            self.assertIn(f"\n## v{__version__} (", f.read())

    @unittest.skipUnless(shutil.which("git") and os.path.exists(VERSION_SH), "needs git and version.sh")
    def test_version_steps(self):
        """version.sh in a repository of its own: patch, minor and major steps, notes, commits and tags."""
        repo = os.path.join(TMP, "version_repo")
        shutil.rmtree(repo, ignore_errors=True)
        os.makedirs(os.path.join(repo, "src", "xiaolab_daq_gui"))
        shutil.copy(VERSION_SH, repo)
        init = os.path.join(repo, "src", "xiaolab_daq_gui", "__init__.py")
        with open(init, "w") as f:
            f.write('"""x"""\n\n__version__ = "0.0.0"\n')
        log = os.path.join(repo, "CHANGELOG.md")
        with open(log, "w") as f:
            f.write("# Changelog\n\n## Unreleased\n\n- First change\n  over two lines\n\n"
                    "## v0.0.0 (2026-11-06)\n\n- Start\n")

        def run(*args, ok=True):
            p = subprocess.run(args, cwd=repo, capture_output=True, text=True)
            self.assertEqual(p.returncode == 0, ok, p.stdout + p.stderr)
            return p.stdout

        def version():
            with open(init) as f:
                return f.read().split('__version__ = "')[1].split('"')[0]

        run("git", "init", "-q", "-b", "main")
        run("git", "config", "user.name", "Test")
        run("git", "config", "user.email", "test@example.com")
        run("git", "add", "-A")
        run("git", "commit", "-q", "-m", "v0.0.0")
        run("git", "tag", "-a", "v0.0.0", "-m", "v0.0.0")
        self.assertIn("version  v0.0.0", run("./version.sh"))

        run("./version.sh", "patch")
        self.assertEqual(version(), "0.0.1")
        with open(log) as f:
            text = f.read()
        self.assertIn("## Unreleased\n\n## v0.0.1 (", text)                   # notes moved, heading kept
        self.assertIn("- First change\n  over two lines\n\n## v0.0.0", text)
        self.assertEqual(run("git", "log", "-1", "--format=%s"), "v0.0.1: First change over two lines\n")
        self.assertEqual(run("git", "describe", "--tags"), "v0.0.1\n")
        self.assertIn("nothing since the last commit", run("./version.sh"))

        run("./version.sh", "patch", ok=False)                                # no notes: refused, nothing changed
        self.assertEqual((version(), run("git", "status", "--porcelain")), ("0.0.1", ""))
        run("./version.sh", "minor", "-m", "Bigger step: with details after the label")
        self.assertEqual(version(), "0.1.0")
        self.assertEqual(run("git", "log", "-1", "--format=%s"), "v0.1.0: Bigger step\n")
        run("./version.sh", "patch", "-m", "Fix")
        self.assertEqual(version(), "0.1.1")
        run("./version.sh", "major", "-m", "Release", "--", "--trailer", "Co-Authored-By: Test <t@example.com>")
        self.assertEqual(version(), "1.0.0")
        self.assertIn("Co-Authored-By: Test <t@example.com>", run("git", "log", "-1", "--format=%B"))
        self.assertEqual(run("git", "tag", "--sort=v:refname").split(),
                         ["v0.0.0", "v0.0.1", "v0.1.0", "v0.1.1", "v1.0.0"])
        # a new file is listed but never committed (F9: it could be a local configuration or a key), while a merge
        # in progress (git merge --no-ff --no-commit, as the releases are made) is committed with its new files
        with open(os.path.join(repo, "local.conf"), "w") as f:
            f.write("secret\n")
        run("git", "checkout", "-q", "-b", "side")
        with open(os.path.join(repo, "added.txt"), "w") as f:
            f.write("from side\n")
        run("git", "add", "added.txt")
        run("git", "commit", "-q", "-m", "side work")
        run("git", "checkout", "-q", "main")
        run("git", "merge", "-q", "--no-ff", "--no-commit", "side")
        self.assertIn("local.conf", run("./version.sh").split("new      files")[1])
        p = subprocess.run(["./version.sh", "patch", "-m", "Merge side"], cwd=repo, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("local.conf", p.stderr)
        self.assertEqual(version(), "1.0.1")
        self.assertEqual(len(run("git", "log", "-1", "--format=%P").split()), 2)       # a merge commit
        files = run("git", "ls-tree", "-r", "--name-only", "HEAD").split()
        self.assertIn("added.txt", files)
        self.assertNotIn("local.conf", files)
        self.assertEqual(run("git", "status", "--porcelain"), "?? local.conf\n")        # left as it was
        os.remove(os.path.join(repo, "local.conf"))
        with open(init) as f:
            self.assertIn('"1.0.1"', f.read())
        with open(log) as f:
            self.assertIn("## v1.0.1 (", f.read())
        with open(init) as f:                           # the number changed by hand, as for a release
            text = f.read()
        with open(init, "w") as f:
            f.write(text.replace('"1.0.1"', '"3.0.0"'))
        self.assertIn("none has the tag v3.0.0 yet", run("./version.sh"))
        run("./version.sh", "commit", "-m", "Set by hand")
        self.assertEqual((version(), run("git", "describe", "--tags")), ("3.0.0", "v3.0.0\n"))
        run("./version.sh", "commit", "-m", "Again", ok=False)       # that number is committed already
        shutil.rmtree(repo)


if __name__ == "__main__":
    unittest.main()
