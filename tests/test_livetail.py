"""The live plot of the newest triggers (v1.0.42): read from the end of the data file testDAQ writes, and their age
put on the clock by the records read. Each test fails on v1.0.41."""

import os
import time
import unittest
from unittest import mock

import numpy as np

from xiaolab_daq_gui.core import rawstream
from xiaolab_daq_gui.core.rawstream import HEADER, RawFollower, parse_records
from xiaolab_daq_gui.web import runs as runs_module
from xiaolab_daq_gui.web.station import default_config
from tests.test_web import TMP, WebTestCase, write_records

TICK_S = runs_module.TTT_NS * 1e-9


def fake_records(n: int) -> bytes:
    """n records of 4 samples, packed one after the other, as sample values: a record whose samples look like
    records (no ADC of 14 bits gives such values, but a cut inside a record must not be taken for a start)."""
    one = HEADER.pack((0xB1 << 24) | 32, 10080, 10 ** 12, 0) + bytes(8)
    return one * n


class NewestInTailTests(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.join(TMP, "livetail")
        os.makedirs(self.dir, exist_ok=True)
        self.path = os.path.join(self.dir, "run00001_file0000_x.dat")

    def test_newest_of_each_channel_from_a_cut(self):
        """The bytes begin inside a record whose samples look like 3 records: the start is found after it; the
        record testDAQ is writing (half there) is left out; each channel's newest complete record comes with its
        samples and its place in the file."""
        chids = [10080, 10081, 10082, 10083, 10084, 10010]
        with open(self.path, "wb") as f:
            for k in range(60):
                if k == 40:                                # its samples: 3 'records' and 4 samples more
                    body = fake_records(3) + np.full(4, 8040, "<u2").tobytes()
                    host_at = f.tell()
                    f.write(HEADER.pack((0xB1 << 24) | (24 + len(body)), 10081, 40_000, 7) + body)
                    continue
                samples = np.full(16 + 4 * (k % 3), 8000 + k, "<u2")
                f.write(HEADER.pack((0xB1 << 24) | (24 + 2 * len(samples)), chids[k % 6], 1000 * k, 7) + samples.tobytes())
            f.write(HEADER.pack((0xB1 << 24) | (24 + 64), 10082, 10 ** 9, 7) + bytes(10))   # being written: 34 of 88 bytes
            size = f.tell()
        with open(self.path, "rb") as f:
            whole = parse_records(f.read(), 0, True)[0]
        want = {r.chid: r for r in whole}                  # each channel's newest complete record
        nbytes = size - (host_at + 30)                     # the cut: 6 bytes into the samples of record 40
        got, seen = rawstream.newest_in_tail(self.path, nbytes, set(chids))
        self.assertEqual(seen, size)
        self.assertEqual(sorted(got), sorted(chids))
        for chid, r in got.items():
            w = want[chid]
            self.assertEqual((r.ttt, r.offset, r.nsamps, r.samples.tolist()), (w.ttt, w.offset, w.nsamps, w.samples.tolist()))
        self.assertNotIn(10 ** 12, [r.ttt for r in got.values()])
        all_of_it, _ = rawstream.newest_in_tail(self.path, size + 100, set(chids))    # the whole file
        self.assertEqual({c: r.ttt for c, r in all_of_it.items()}, {c: r.ttt for c, r in want.items()})
        none, _ = rawstream.newest_in_tail(self.path, nbytes, {10080})     # a start needs records of the run's channels
        self.assertEqual(none, {})


class ClockTests(unittest.TestCase):
    def test_age_by_the_records_read(self):
        """The file's anchor came 1 s late (the log line read after its first triggers): the old age is 0.0 for a
        trigger 0.8 s old; the records read give 0.8. A damaged trigger time is left out; trigger times that begin
        again give a new clock."""
        cfg = default_config()
        a = runs_module.Active("/x", cfg, [], 1000.0, "t", True, 0, runs_module.OutputParser(cfg), runs_module.LiveStats(cfg))
        a.clock = (1003.0, 0)
        ttt = lambda s: int(round(s / TICK_S))
        self.assertEqual(runs_module.data_age(a.clock, ttt(2.79), 1003.6), 0.0)           # before: too young
        self.assertEqual(runs_module.run_clock(a), (1003.0, 0))                          # nothing read yet: the anchor
        runs_module.note_clock(a, 1002.30, ttt(2.25))
        runs_module.note_clock(a, 1002.80, ttt(2.79))
        self.assertAlmostEqual(a.t0, 1000.01, places=6)
        self.assertEqual(runs_module.data_age(runs_module.run_clock(a), ttt(2.79), 1003.6), 0.8)
        runs_module.note_clock(a, 1003.0, 10 ** 15)                                       # 23 days: damaged
        self.assertAlmostEqual(a.t0, 1000.01, places=6)
        runs_module.note_clock(a, 1100.5, ttt(100.0))
        runs_module.note_clock(a, 1101.0, ttt(1.0))                                       # 99 s back: counted again
        self.assertAlmostEqual(a.t0, 1100.0, places=6)
        self.assertIsNone(runs_module.run_clock(None))

    def test_a_reader_behind_keeps_the_clock(self):
        """The counters' reader is 60 s behind the end of the file (a slow server, or a restart in the middle of a
        run, when it begins again at file 0). Its trigger times are older than the tail's, but no new clock: the
        age of the tail's record stays right without a new read of the tail (before, its note set the clock late by
        the whole lag, and the age said 0.0)."""
        cfg = default_config()
        a = runs_module.Active("/x", cfg, [], 1000.0, "t", True, 0, runs_module.OutputParser(cfg), runs_module.LiveStats(cfg))
        ttt = lambda s: int(round(s / TICK_S))
        runs_module.note_clock(a, 1100.0, ttt(99.99), "tail")
        runs_module.note_clock(a, 1100.1, ttt(39.99), "reader")                          # 60 s behind
        self.assertAlmostEqual(a.t0, 1000.01, places=6)
        self.assertEqual(runs_module.data_age(runs_module.run_clock(a), ttt(99.99), 1100.33), 0.3)
        self.assertEqual(runs_module.data_age(runs_module.run_clock(a), ttt(60.0), 1100.33), 40.3)   # "40 s ago"
        runs_module.note_clock(a, 1101.0, ttt(40.5), "reader")                           # it goes on: still no new clock
        runs_module.note_clock(a, 1101.2, ttt(1.0), "tail")                              # the tail's own 99 s back: new
        self.assertAlmostEqual(a.t0, 1100.2, places=6)


class LiveTailApiTests(WebTestCase):
    async def test_plain_view_takes_the_newest(self):
        """The counters' reader is behind (here it does not read at all): the plain live plot shows each channel's
        newest record from the end of the data file, or the reader's if that is newer, with an age; newer records
        written to the file give a new answer to a page that has the last one."""
        st = self.station
        cfg = st.cfg
        b = next(b for b in cfg.boards if len(b.enabled_channels()) >= 3)
        c0, c1, c2 = b.enabled_channels()[:3]
        ch = [b.channel_id(c) for c in (c0, c1, c2)]
        path = os.path.join(self.root, "raw", "run00001_file0000_20261230_200000.dat")
        write_records(path, [(ch[k % 3], (k + 1) * 1000, [8000 + k] * 16) for k in range(40)])
        a = runs_module.Active(self.root, cfg, [], time.time(), "t", True, 0, runs_module.OutputParser(cfg),
                               runs_module.LiveStats(cfg))
        a.followers = [RawFollower(path, with_samples="newest")]
        rec = lambda chid, ttt, v: rawstream.Record(chid, ttt, 7, 16, 0xB1, 0, np.full(16, v, "<u2"))
        a.latest = {ch[0]: (rec(ch[0], 1000, 1), 1), ch[2]: (rec(ch[2], 45_000, 2), 99)}
        params = {"board": b.brdID, "channels": f"{c0},{c1},{c2}"}
        with mock.patch.object(st.runs, "tick", mock.AsyncMock()), mock.patch.object(runs_module, "TAIL_EVERY_S", 0.0, create=True):
            st.runs.active = a
            try:
                await self.login("view1")
                view = await (await self.client.get("/api/live/waveforms", params=params)).json()
                got = [(x.get("ttt"), x["trigger"]) for x in view["channels"]]
                self.assertEqual(got, [(40_000, None), (38_000, None), (45_000, 99)])
                self.assertEqual(view["channels"][0]["data"]["y"][:1], [8039])
                self.assertLessEqual(view["channels"][0]["age_s"], 0.5)
                with open(path, "ab") as f:                # testDAQ writes on
                    for k in range(40, 43):
                        samples = np.full(16, 8000 + k, "<u2")
                        f.write(HEADER.pack((0xB1 << 24) | 56, ch[k % 3], (k + 1) * 1000, 7) + samples.tobytes())
                again = await (await self.client.get("/api/live/waveforms", params={**params, "since": view["seq"]})).json()
                self.assertNotIn("same", again)
                self.assertEqual(again["channels"][0]["ttt"], 43_000)
            finally:
                st.runs.active = None
                a.followers[0].close()


if __name__ == "__main__":
    unittest.main()
