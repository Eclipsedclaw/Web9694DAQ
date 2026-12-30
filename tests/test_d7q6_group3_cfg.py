"""Card D7Q6, group 3 (configuration and inputs) of the full check of v1.0.41 (report 261230_web9694daq_check,
section 3c: the reviewer's IDs B7, B8, B10, B11, B16, B19, D9, D10, D11, E16), each test failing on v1.0.89."""

import os
import unittest

from xiaolab_daq_gui.core.daqconfig import check_config, valid_ip_suffix
from tests.test_core import lab_config


class IpDigitTests(unittest.TestCase):
    def test_b19_only_ascii_digits(self):
        """B19: after a first digit 1-9 the card address check took any Unicode digit ("6٣.19", "63.1９"), which testDAQ
        cannot read."""
        self.assertTrue(valid_ip_suffix("63.19"))
        for ip in ("٣.19", "6٣.19", "63.1９", "63.19\u0663"):
            self.assertFalse(valid_ip_suffix(ip), ip)
        cfg = lab_config()
        cfg.boards[0].IP = "6٣.19"
        self.assertIn("board 1.IP", {p.where for p in check_config(cfg, check_paths=False) if p.level == "error"})


if __name__ == "__main__":
    unittest.main()
