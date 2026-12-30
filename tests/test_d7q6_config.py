"""Card D7Q6 (2026-12-30): the configuration group of the full check of v1.0.41 (report 261230_web9694daq_check,
items 1.3, 1.4, 1.7, 1.9, 2.1 and 2.6; the reviewer's IDs B1-B5, B15, D1, D3 in brackets), each test failing on the
code before its fix."""

import unittest

from xiaolab_daq_gui.core.daqconfig import check_config
from xiaolab_daq_gui.web.station import default_config
from tests.test_web import STATIC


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


if __name__ == "__main__":
    unittest.main()
