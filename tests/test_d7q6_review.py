"""The senior reviewer's few-line points on v1.0.114 (8da0193), card D7Q6: S1-S5 and S8, each test failing on v1.0.114
and passing with its fix.

The page's own scripts run in node (Node.js) with the stand-in browser of tests/test_d7q6_group3_page.py (skipped
without node); the server's parts with the aiohttp test client of tests/test_web.py."""

import json
import os
import unittest
from dataclasses import asdict

from xiaolab_daq_gui.web.settings import ServerSettings, load_settings, save_settings
from tests import test_d7q8
from tests.test_d7q6_group3_page import PANEL, PageCase, config_page
from tests.test_web import CHANGE, TMP, WebTestCase

TYPED = "Cs-137 at 10 cm, HV 1450 V"


class EndingAgeTests(PageCase):
    def test_s5_no_lag_line_while_the_last_data_are_read(self):
        """S5: while the server reads a run's last data (phase "ending": testDAQ has ended) the live view still
        counts as running, so after 5 s the page said "N s ago, so the plots lag behind the run" at every run's end.
        Now the line is hidden in that phase."""
        out = self.run_page(PANEL + r"""
            performance.now = () => 1_000_000;                      // the page's clock stands still: the age as sent
            localStorage.setItem("xiaolab.wave.sel.1", "[0]");
            const app = { state: { run: { ...RUN, phase: "running" }, config: { config: { boards: [CARD] } } } };
            globalThis.answer = (url) => reply(200, url.includes("since=") ? { same: true, seq: 3 }
                                                                     : { ...liveView([record(0)]), data_age_s: 7.2 });
            const panel = wavePanel(app);
            const line = panel.el.children[1];                      // how old the newest trigger shown is
            const text = () => (line.classList.contains("hidden") ? "" : line.textContent);
            for (let i = 0; i < 100 && !text(); i++) await sleep(20);
            const running = text();
            app.state.run = { ...app.state.run, phase: "ending" };  // testDAQ has ended: the server reads its last data
            panel.update("run");
            await sleep(1200);                                      // the panel's 1-s timer shows the line again
            done({ running, ending: text() });
        """)
        self.assertEqual(out, {"running": "Newest trigger shown: 7.2 s ago, so the plots lag behind the run",
                               "ending": "", "errors": []})


if __name__ == "__main__":
    unittest.main()
