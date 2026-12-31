"""Tests of the items E2 and A7 of group 3 of the full check of 2026-12-30 (card D7Q6, report
/HDD/jiancheng/report/261230_web9694daq_check), each failing on v1.0.120 (df0caf4), the code before its fix.

E2: in the Combined view, Pause did nothing: zoom, Reset zoom, the y axis and Match within fetched the newest live
event while the page said "paused". Now Pause keeps the event shown with every sample (/api/live/combined full=1, the
event named by its reference record's time tag `ref`); zoom, Reset zoom and the y axis work on that copy; Match within,
Time 0 or other channels take the newest event again and say so. A7: the page and the README say that events are built
per 2 GiB part. The page's scripts run in node with the stand-in browser of tests/test_d7q6_group3_page.py."""

import json
import re
import unittest

from tests.test_web import PROJECT, STATIC


class BuiltPerPartTests(unittest.TestCase):
    def test_a7_events_built_per_part_said(self):
        """A7: Build events takes one .dat file, so a trigger split over two 2 GiB parts becomes two incomplete events:
        the Tools page says so beside Build events (and the Run page's switch), in Chinese too, and the README."""
        note = "Built per 2 GiB part: a trigger split over two parts gives two incomplete events (up to about 0.5–1 % of events)"
        js = {name: open(STATIC / "js" / name, encoding="utf-8").read() for name in ("tools/datafile.js", "pages/run.js")}
        self.assertTrue(all(f't("{note}")' in text for text in js.values()))
        with open(STATIC / "i18n" / "zh.json", encoding="utf-8") as f:
            self.assertIn(note, json.load(f))
        with open(PROJECT / "src" / "xiaolab_daq_gui" / "core" / "README.md", encoding="utf-8") as f:
            readme = f.read()
        self.assertTrue(re.search(r"\*\*Each 2 GiB part alone\*\*.*two incomplete events.*0\.5–1 %", readme))
