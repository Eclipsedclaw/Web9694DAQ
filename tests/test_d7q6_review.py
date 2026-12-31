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


class NoteClashTests(PageCase):
    def test_s1_note_typed_kept_when_both_changed_the_boards(self):
        """S1: B12 keeps a note typed while it goes, but when both pages had changed the list of boards meanwhile (B7),
        the page took the other's configuration, with the server's note of before in the box, and sent that note:
        "Cs-137 at 10 cm, HV 1450 V" went, then "the note of before", and the message spoke only of the boards (the
        senior reviewer's run). Now the box keeps what was typed over that, and the second try sends it."""
        out = self.run_page(config_page(r"""
            const clone = (x) => JSON.parse(JSON.stringify(x));
            const extra = { ...clone(CONF.config.boards[0]), brdID: 77, IP: "0.77" };
            const other = { ...CONF, version: CONF.version + 1,             // someone else added a board meanwhile
                            config: { ...CONF.config, boards: [...clone(CONF.config.boards), extra] } };
            const notes = [];
            let answerFirst = null;
            globalThis.answer = (url, opts) => {
              if (url.startsWith("/api/config")) return reply(200, { ...other, version: other.version + 5, config: JSON.parse(opts.body).config });
              if (!url.startsWith("/api/note")) return reply(404, { error: "not here" });
              notes.push(JSON.parse(opts.body).note);
              if (notes.length === 1) return new Promise((ok) => { answerFirst = ok; });     // on its way
              return reply(200, { ...other, version: other.version + 1, note: notes[notes.length - 1] });
            };
            const root = document.createElement("main");
            const page = configPage(root, app);
            const box = byLabel(root, "Note");
            box.value = "__TYPED__";
            box.fire("input");                                     // sent 600 ms after the last key
            for (let i = 0; i < 100 && !answerFirst; i++) await sleep(20);
            findAll(root, (n) => n.tagName === "BUTTON" && n.textContent.includes("Add board"))[0].fire("click");   // this page too
            app.state.config = other;                              // the other's message, while the note goes
            page.update("config", { type: "config", config: other });
            answerFirst(reply(409, { error: "changed by someone else meanwhile", conflict: true, current: other }));
            for (let i = 0; i < 100 && notes.length < 2; i++) await sleep(20);
            await sleep(700);
            done({ notes, shown: box.value, toasts: document.getElementById("toasts").children.map((c) => c.textContent) });
        """.replace("__TYPED__", TYPED)))
        self.assertEqual((out["notes"], out["shown"], out["errors"]), ([TYPED, TYPED], TYPED, []))
        self.assertTrue([x for x in out["toasts"] if "added, removed or moved boards" in x], out["toasts"])


# the dialogs (ui.js) look for the field to put the focus in: none in the stand-in browser
QUERY = r"""
FakeElement.prototype.querySelector = function () { return null; };
FakeElement.prototype.querySelectorAll = function () { return []; };
"""


class DiscardTests(PageCase):
    def test_s2_note_box_follows_again_after_discard(self):
        """S2: a note the server did not take, then Reload from file and "Discard": the page still held its note as
        not sent, so the box no longer took the server's note (someone else's edit, while a field of the form had the
        focus) until a note was sent again. Discard now clears that too."""
        out = self.run_page(config_page(r"""
            const theirs = { ...CONF, version: CONF.version + 3, note: "someone else's note" };
            globalThis.answer = (url) => {
              if (url.startsWith("/api/note")) return reply(400, { error: "the note was refused" });       // not taken
              if (url.startsWith("/api/config/reload")) return reply(200, { ...CONF, version: CONF.version + 2, note: "the note in the file" });
              return reply(404, { error: "not here" });
            };
            const root = document.createElement("main");
            const page = configPage(root, app);
            const box = byLabel(root, "Note");
            box.value = "__TYPED__";
            box.fire("input");                                     // sent 600 ms after the last key: refused
            await sleep(900);
            findAll(root, (n) => n.tagName === "BUTTON" && n.textContent.includes("Reload from file"))[0].fire("click");
            let discard = null;
            for (let i = 0; i < 100 && !discard; i++) {
              discard = findAll(document.body, (n) => n.tagName === "BUTTON" && n.textContent === "Discard")[0];
              if (!discard) await sleep(20);
            }
            discard.fire("click");                                 // what was not on the server is discarded
            await sleep(100);
            const reloaded = box.value;
            document.activeElement = findAll(root, (n) => n.tagName === "INPUT")[0];   // a field of the form is in use
            app.state.config = theirs;                             // someone else's note
            page.update("config", { type: "config", config: theirs });
            done({ reloaded, shown: box.value });
        """.replace("__TYPED__", TYPED)), browser=test_d7q8.FAKE_BROWSER + QUERY)
        self.assertEqual(out, {"reloaded": "the note in the file", "shown": "someone else's note", "errors": []})


class LongNumberTests(WebTestCase):
    async def test_s3_long_whole_number_is_a_400(self):
        """S3: a whole number of 309 to 4300 digits (JSON allows it; Python reads it as an int) still gave a bare
        server error (500): math.isfinite makes a float of it, which overflows (D10 took only Infinity)."""
        await self.login("view1")
        for digits in (309, 400, 4300):
            for sign, why in (("", "no such job"), ("-", "id must be from 0")):
                r = await self.client.post("/api/tools/cancel", data='{"id": %s%s}' % (sign, "9" * digits),
                                           headers={**CHANGE, "Content-Type": "application/json"})
                self.assertEqual(r.status, 400, (sign, digits))
                self.assertTrue((await r.json())["error"].startswith(why), (sign, digits))


class RelativeStartFileTests(WebTestCase):
    async def test_s4_relative_start_file_is_saved_by_save(self):
        """S4: "testdaq.conf loaded at start" is kept as a full path since B1/B5, but an older web.json may hold a path
        that counts from the server's working folder: loaded so, plain Save then refused it ("give the whole path of
        the file"). It is taken as the full path at start now."""
        rel = os.path.relpath(self.conf)
        self.assertFalse(os.path.isabs(rel))
        save_settings(ServerSettings(**{**asdict(self.station.settings), "config_file": rel}))     # as an old web.json
        await self.client.close()
        self.client = await self.start_server()
        await self.login("oper1")
        c = await (await self.client.get("/api/config")).json()
        self.assertEqual((c["path"], c["load_error"]), (self.conf, None))
        r = await self.client.post("/api/config/save", json={}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())


class OldEventWindowTests(unittest.TestCase):
    def test_s8_old_event_window_takes_the_limit(self):
        """S8: since D16 the event window is at most 1,000,000 ns, but an older web.json may hold more (it took up to
        1e9): that became the default (1000 ns) at the next start, without a word. Now it takes the limit; other
        values as before."""
        path = os.path.abspath(os.path.join(TMP, "s8_web.json"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.addCleanup(os.remove, path)
        for old, now in ((1_000_001, 1_000_000), (5_000_000, 1_000_000), (10 ** 9, 1_000_000), (2000, 2000),
                         (0, 1000), ("x", 1000)):
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"event_window_ns": old}, f)
            self.assertEqual(load_settings(path).event_window_ns, now, old)


if __name__ == "__main__":
    unittest.main()
