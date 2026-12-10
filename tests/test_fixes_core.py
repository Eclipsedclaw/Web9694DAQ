"""One test for each defect found by the debug check of 2026-11-13 in the core (reports/xiaolab_debug_report.md),
each failing on the code before its fix."""

import unittest

from xiaolab_daq_gui.core.testdaq_output import is_error_line


class OutputFixTests(unittest.TestCase):
    def test_s8_error_words_in_paths(self):
        """A path with an error word in it (a folder named failed_runs or error_tests) made every line that names
        it an error line: red in the log, and the first 'errors' of a failed run were paths."""
        for line in ("Raw Data Dir: /data/failed_runs/raw", "data file /home/x/error_tests/run00001_file0000.dat",
                     "$ /opt/testDAQ -c /runs/invalid_cfg/testdaq.conf", "  Raw Data Dir: ./missing_cables/"):
            self.assertFalse(is_error_line(line), line)
        for line in ("ERROR: board 3 not connected", "brd 192.168.63.19 link timeouted", "fail to open /dev/x",
                     "cannot open file /data/raw/run00001.dat", "duplicate brdID 3"):
            self.assertTrue(is_error_line(line), line)


if __name__ == "__main__":
    unittest.main()


import os
import shutil
import struct

import numpy as np

from xiaolab_daq_gui.core import eventbuild
from xiaolab_daq_gui.core.daqconfig import (ConfigError, SHELL_UNSAFE, check_config, config_from_text, config_to_text,
                                             load_config, note_from_text, note_lines, quoted, raw_folder, save_config,
                                             unescape)
from xiaolab_daq_gui.core.livestats import LiveStats
from xiaolab_daq_gui.core.rawstream import HEADER, RawFollower, Record, StreamError, index_headers
from xiaolab_daq_gui.core.testdaq_output import OutputParser
from xiaolab_daq_gui.web.station import default_config

TMP = os.environ.get("XIAOLAB_DAQ_TEST_TMP", os.path.join(os.path.dirname(__file__), "..", ".test_tmp"))


def records(recs):
    out = b""
    for chid, ttt, samples in recs:
        samples = np.asarray(samples, "<u2")
        out += HEADER.pack((0xB1 << 24) | (24 + 2 * len(samples)), chid, ttt, 0) + samples.tobytes()
    return out


def folder(name):
    root = os.path.join(TMP, "fixes_core", name)
    shutil.rmtree(root, ignore_errors=True)
    os.makedirs(root)
    return root


class FollowerFixTests(unittest.TestCase):
    def test_c1_read_error_and_damage(self):
        """C1/L2: after a read error the follower went on from byte 0 (every record twice); after a bad header its
        waiting bytes grew by a whole read at every poll."""
        path = os.path.join(folder("follow"), "a.dat")
        with open(path, "wb") as f:
            f.write(records([(10010, k, [1, 2, 3]) for k in range(5)]))
        fol = RawFollower(path)
        self.assertEqual(len(fol.poll()), 5)
        fol.close()                                       # as after an NFS error
        with open(path, "ab") as f:
            f.write(records([(10010, 5, [4, 5])]))
        self.assertEqual([r.ttt for r in fol.poll()], [5])  # only the new one
        with open(path, "ab") as f:
            f.write(b"\0" * 64)
        with self.assertRaises(StreamError):
            fol.poll()
        self.assertTrue(fol.damaged)
        with open(path, "ab") as f:
            f.write(b"\0" * (1 << 20))
        self.assertEqual(fol.poll(), [])                  # not read further, nothing waits
        self.assertEqual(len(fol._pending), 0)

    def test_c6_damaged_file_tolerant(self):
        path = os.path.join(folder("damaged"), "b.dat")
        with open(path, "wb") as f:
            f.write(records([(10010, k, [1, 2]) for k in range(3)]) + b"\0" * 100)
        h = index_headers(path)
        self.assertEqual((len(h), bool(h.damaged)), (3, True))
        with self.assertRaises(StreamError):
            index_headers(path, tolerant=False)


class LiveStatsFixTests(unittest.TestCase):
    def cfg(self, trigmode, enable=(0xFF, 0xFF)):
        cfg = default_config()
        cfg.global_config.trigmode = trigmode
        cfg.boards = cfg.boards[:2]
        for b, e in zip(cfg.boards, enable):
            b.channelenable = e
        return cfg

    def test_c2_moments_only_when_shown(self):
        st = LiveStats(self.cfg(1))
        b = st.cfg_boards = None
        brd = self.cfg(1).boards[0].brdID
        for k in range(100):
            st.add(Record(10000 + 10 * brd, 1000 + k, 0, 4, 0xB1, 0, np.array([1, 2, 3, 4 + k], np.uint16)))
        ch = st.channels[10000 + 10 * brd]
        self.assertIsNone(ch._moments)                    # nothing worked out while counting (C2)
        self.assertAlmostEqual(ch.last_mean, (1 + 2 + 3 + 103) / 4)

    def test_c5_mode2_no_missing(self):
        cfg = self.cfg(2)
        st = LiveStats(cfg)
        brd = cfg.boards[0].brdID
        for k in range(10):                               # one channel over its threshold per trigger
            st.add(Record(10000 + 10 * brd, 1000 * k, 0, 4, 0xB1, 0))
        st.finish()
        self.assertEqual(st.totals()["missing"], 0)

    def test_c19_master_without_channels(self):
        cfg = self.cfg(1, enable=(0x00, 0xFF))
        st = LiveStats(cfg)
        brd = cfg.boards[1].brdID
        for k in range(7):
            st.add(Record(10000 + 10 * brd, 1000 * k, 0, 4, 0xB1, 0))
        self.assertEqual(st.totals()["triggers"], 7)


class ParserFixTests(unittest.TestCase):
    def test_c7_failure_on_its_own_card(self):
        cfg = default_config()
        cfg.boards = cfg.boards[:3]
        p = OutputParser(cfg)
        for line in ("setting para", "configuring para", " my_ad9694[j].getStatus = 2",
                     "setting para", "configuring para", " my_ad9694[j].getStatus = 1",
                     "error Message = configure timeout", " board is not configured correctly ! "):
            p.feed(line)
        st = p.finish(1)
        self.assertEqual([b.state for b in st.boards], ["configured", "error", "waiting"])
        self.assertEqual(st.boards[1].message, "configure timeout")


class ConfigFixTests(unittest.TestCase):
    def test_c10_c11_strings(self):
        for v in ("/data/数据/raw", 'a"b', "c\\d", "x\ny"):
            self.assertEqual(unescape(quoted(v)[1:-1]), v)
            self.assertNotIn("\n", quoted(v))
        cfg = default_config()
        cfg.global_config.rawdataFileDir = "/data/张三/raw"
        self.assertEqual(config_from_text(config_to_text(cfg))[0].global_config.rawdataFileDir, "/data/张三/raw")

    def test_c12_c13_types_and_odd_files(self):
        text = config_to_text(default_config())
        for bad in (text.replace('IP="63.19"', "IP=110.10", 1), text.replace("pulse_pre=", "pulse_pre=true;#", 1),
                    text.replace("daqruntime=", 'daqruntime="5";#', 1), "a = " + "(" * 3000 + ")" * 3000 + ";"):
            with self.assertRaises(ConfigError):
                config_from_text(bad)

    def test_c9_c14_raw_folder(self):
        self.assertEqual(raw_folder("./raw", "/x/cfg"), "/x/cfg/raw")
        for bad in ("/tmp/a b", "/tmp/x;id", "/tmp/$(id)", "~/raw"):
            self.assertTrue(SHELL_UNSAFE.search(bad), bad)
            cfg = default_config()
            cfg.global_config.rawdataFileDir = bad
            self.assertTrue(any(p.where == "global.rawdataFileDir" and p.level == "error" for p in check_config(cfg)))

    def test_c16_note_markers(self):
        note = "a\n---- end of note ----\n\\b\nc"
        self.assertEqual(note_from_text("\n".join(note_lines(note))), note)

    def test_c17_save_through_no_link(self):
        root = folder("savelink")
        target = os.path.join(root, "precious.txt")
        with open(target, "w") as f:
            f.write("keep me")
        path = os.path.join(root, "test.conf")
        os.symlink(target, f"{path}.tmp{os.getpid()}")    # the name it used to write through
        save_config(default_config(), path)
        self.assertEqual(open(target).read(), "keep me")
        self.assertEqual(load_config(path)[0].global_config.pulse_pre, default_config().global_config.pulse_pre)
        self.assertEqual(sorted(os.listdir(root)), sorted(["precious.txt", "test.conf", f"test.conf.tmp{os.getpid()}"]))


class EventFixTests(unittest.TestCase):
    def test_c4_c18_software_trigger_and_order(self):
        root = folder("swtrig")
        dat = os.path.join(root, "run00001_file0000.dat")
        recs = []
        for k in range(3):                                # software trigger: the cards 200 us apart, once a second
            for card in (1, 2):
                recs.append((10000 + 10 * card, 500_000_000 * k + (card - 1) * 100_000, [8000] * 4))
        with open(dat, "wb") as f:
            f.write(records(recs))
        cfg = default_config()
        cfg.global_config.trigmode, cfg.global_config.ctrlmode = 3, 3
        save_config(cfg, dat[:-4] + ".conf")
        s = eventbuild.build(dat, os.path.join(root, "out.root"))
        self.assertEqual((s["events"], s["waveforms"]), (3, 6))  # one event per software trigger, both cards (C4)
        self.assertTrue(s["widened"])
        order, starts = eventbuild.group(np.array([300, 100, 200, 50], np.uint64), np.array([10010, 10010, 10020, 10020]),
                                         10, per_card=True)
        first = np.array([300, 100, 200, 50])[order[starts]]
        self.assertEqual(first.tolist(), [50, 100, 200, 300])     # in time order (C18)
