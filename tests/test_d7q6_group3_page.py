"""One test for each item of the page part of group 3 of the full check of 2026-12-30 (card D7Q6, report
/HDD/jiancheng/report/261230_web9694daq_check, section 3), each failing on v1.0.88 (5ab27a5), the code before its fix.
The names give the report's item (E3, E4, ..., B12, B17, B18).

The page's own scripts run in node (Node.js), with the stand-in for the browser of tests/test_d7q8.py (the wave panel,
the pages; the plots stubbed) or of tests/test_d7q6_page.py (app.js and its live connection), each with what these
tests need more (MORE); without node the tests are skipped."""

import json
import os
import shutil
import subprocess
import types
import unittest

from xiaolab_daq_gui.web.settings import ServerSettings
from xiaolab_daq_gui.web.station import Station, default_config
from tests import test_d7q6_page, test_d7q8
from tests.test_web import STATIC, TMP

NODE = shutil.which("node") or shutil.which("nodejs")

# More of a browser, after either stand-in (it uses their classes): contains, insertBefore, an event fired on an
# element, pointer capture, a field's validity, the tab's visibility, the computed style; and finding elements.
MORE = r"""
FakeNode.prototype.contains = function (n) { for (; n; n = n.parentNode) if (n === this) return true; return false; };
FakeNode.prototype.insertBefore = function (c, ref) {
  if (c.parentNode) c.parentNode.removeChild(c);
  const i = ref ? this.childNodes.indexOf(ref) : -1;
  c.parentNode = this;
  if (i < 0) this.childNodes.push(c); else this.childNodes.splice(i, 0, c);
  return c;
};
FakeNode.prototype.fire = function (type, ev = {}) {
  for (const fn of [...(this.listeners[type] || [])]) fn({ type, target: this, preventDefault() {}, stopPropagation() {}, ...ev });
};
FakeElement.prototype.setPointerCapture = function () {};
FakeElement.prototype.releasePointerCapture = function () {};
Object.defineProperty(FakeElement.prototype, "validity", { get() { return { badInput: false }; }, configurable: true });
document.activeElement = null;
document.hidden = false;
for (const [name, value] of Object.entries({
  getComputedStyle: () => ({ getPropertyValue: () => "" }),
  dispatchEvent: globalThis.dispatchEvent || (() => true),
})) Object.defineProperty(globalThis, name, { value, writable: true, configurable: true });

// the elements under el (el too) that pass test, depth first
export function findAll(el, test) {
  const out = [];
  const walk = (n) => { if (n instanceof FakeElement && test(n)) out.push(n); n.childNodes.forEach(walk); };
  walk(el);
  return out;
}
export const byClass = (el, name) => findAll(el, (n) => n.classList.contains(name));
export const byText = (el, tag, text) => findAll(el, (n) => n.tagName === tag && n.textContent === text)[0];
export const byLabel = (el, label) => findAll(el, (n) => n.getAttribute("aria-label") === label)[0];
export const toastTexts = () => document.getElementById("toasts").children.map((c) => c.textContent);
// a plain uPlot: what the plots were made with, their scales; nothing drawn
export const made = [];
globalThis.uPlot = class {
  constructor(opts, data) { this.opts = opts; this.data = data; this.over = document.createElement("div"); this.scales = { x: {} }; made.push(this); }
  setData(d) { this.data = d; }
  setScale(k, r) { this.scales[k] = { ...r }; }
  setSelect() {} setSize() {} redraw() {} destroy() { this.destroyed = true; }
};
globalThis.uPlot.join = (pairs) => [pairs[0][0], ...pairs.map((p) => p[1])];
"""

# the wave panel's tests: the run going, its one card (board 1), the channels shown
PANEL = r"""
import { CARD, cardsOf, clock, done, liveView, reply, seen, sleep, byClass, byLabel, byText, findAll, made, toastTexts } from "./browser.js";
const { wavePanel } = await import("./js/wavepanel.js");
const RUN = { active: true, run_dir: "/runs/20261231_001000", has_data_file: true, cards: [CARD] };
const DATA = { mode: "raw", x0: 0, y: [8200, 8201] };
const record = (ch, more = {}) => ({ ch, present: true, data: DATA, mean: 8200, std: 1, nsamps: 2, ...more });
"""


class PageCase(unittest.TestCase):
    """Runs a script with the page's modules in node: a copy of static/js, some of them replaced by stubs."""

    def run_page(self, script, browser=None, stubs=None):
        if not NODE:
            self.skipTest("needs node (Node.js) to run the page's scripts")
        work = os.path.abspath(os.path.join(TMP, "page_js_group3", self.id().rsplit(".", 1)[-1]))
        shutil.rmtree(work, ignore_errors=True)
        shutil.copytree(STATIC / "js", os.path.join(work, "js"))
        files = {"package.json": '{"type": "module"}\n', "browser.js": (browser or test_d7q8.FAKE_BROWSER) + MORE,
                 "main.js": script,
                 **{os.path.join("js", name): text for name, text in (test_d7q8.STUBS if stubs is None else stubs).items()}}
        for name, text in files.items():
            with open(os.path.join(work, name), "w", encoding="utf-8") as f:
                f.write(text)
        p = subprocess.run([NODE, "main.js"], cwd=work, capture_output=True, text=True, timeout=60)
        found = [line[7:] for line in p.stdout.splitlines() if line.startswith("RESULT ")]
        self.assertTrue(found, f"no result (exit code {p.returncode}):\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}")
        return json.loads(found[-1])


def config_payload(note="the note of before", version=5):
    """The configuration as the server sends it to the page (Station.config_payload, on a stand-in for the station)."""
    return Station.config_payload(types.SimpleNamespace(
        cfg=default_config(), cfg_version=version, cfg_path="/lab/conf/testdaq.conf", cfg_dirty=False, cfg_notes=[],
        run_note=note, raw_moved=None, cfg_load_error=None, settings=types.SimpleNamespace(use_simulator=True),
        cfg_base=lambda: "/lab/conf"))


def settings_payload():
    """The server's settings as it sends them to the page (Station.settings_payload, the defaults)."""
    return Station.settings_payload(types.SimpleNamespace(settings=ServerSettings()))


OPERATOR_APP = r"""
const OPERATOR = { me: { user: "oper1", role: "operator", can: { view: true, control: true, admin: false } },
                   can: (what) => what !== "admin" };
"""


class SplitterTests(PageCase):
    def test_e15_drag_ends_when_the_browser_takes_the_touch(self):
        """E15: a divider's drag ended only at pointerup. A touch drag that the browser takes over for a scroll ends
        with pointercancel instead, and the divider then stayed stuck to the pointer (it went on following every move,
        and its place was not kept). Now pointercancel and a lost capture end it too, and the handle takes the touch
        itself (touch-action: none), so a touch drag moves the divider."""
        out = self.run_page(r"""
            import { done } from "./browser.js";
            const { splitter } = await import("./js/ui.js");
            const box = splitter(document.createElement("div"), document.createElement("div"),
                                 { key: "test", vertical: true, initial: 0.5, min: 10 });
            box.clientHeight = 414;                                  // 400 px to share (the handle takes 14)
            const [paneA, handle] = box.children;
            handle.fire("pointerdown", { pointerId: 1, clientX: 0, clientY: 100 });
            handle.fire("pointermove", { pointerId: 1, clientX: 0, clientY: 140 });       // 40 px down: 0.6
            const dragged = paneA.style.flex;
            handle.fire("pointercancel", { pointerId: 1 });          // the browser took the touch over (a scroll)
            handle.fire("pointermove", { pointerId: 1, clientX: 0, clientY: 300 });       // the drag is over
            done({ dragged, after: paneA.style.flex, dragging: handle.classList.contains("dragging"),
                   kept: localStorage.getItem("xiaolab.split.test") });
        """)
        self.assertEqual(out, {"dragged": "0.6 1 0px", "after": "0.6 1 0px", "dragging": False, "kept": "0.600",
                               "errors": []})
        with open(STATIC / "css" / "app.css", encoding="utf-8") as f:
            rule = next(line for line in f if line.startswith(".split-handle {"))
        self.assertIn("touch-action: none", rule)


# the Combined view with its own module (combined.js), the plots stubbed
COMBINED = r"""
import { CARD, done, reply, sleep, byClass, byLabel } from "./browser.js";
const { combinedView } = await import("./js/combined.js");
const app = { state: { run: { active: true, cards: [CARD] }, config: { config: { boards: [CARD] } } } };
let seq = 3;
const trace = (ch) => ({ board: 1, ch, present: true, mode: "raw", x0_ns: 0, step_ns: 2, y: [0, 1, 2], dt_ns: 0 });
const VIEW = () => ({ source: "live", seq: ++seq, running: true, traces: [trace(0), trace(1)], range_ns: [0, 6],
                      window_ns: 1000, pre: 0, spread_ns: 0, align: "timestamp" });
localStorage.setItem("xiaolab.comb.traces", "[[1,0],[1,1]]");
"""


class MatchWindowTests(PageCase):
    def test_e17_match_within_stays_in_the_servers_range(self):
        """E17: "Match within" of the Combined view had no upper limit on the page, but the server takes at most 1e9 ns
        (1 s): a larger value was refused (400), the plot stopped without a word at every refresh, and the value was
        remembered, so it stayed stopped after a reload. Now the page keeps the value within 4 ns to 1 s, the one
        remembered too."""
        out = self.run_page(COMBINED + r"""
            localStorage.setItem("xiaolab.comb.window", "5000000000");     // remembered from before: 5 s
            const asked = [];
            globalThis.answer = (url) => { asked.push(new URLSearchParams(url.split("?")[1]).get("window")); return reply(200, VIEW()); };
            const combo = combinedView(app, { getSource: () => ({ source: "live", file: "" }) });
            combo.setActive(true);
            await sleep(100);
            const input = byLabel(combo.controls, "matching window (ns)");
            input.value = "3000000000";                                // 3 s typed
            input.fire("change");
            await sleep(100);
            done({ asked, input: input.value, max: input.getAttribute("max"), kept: localStorage.getItem("xiaolab.comb.window") });
        """, stubs={"plots.js": test_d7q8.STUBS["plots.js"]})
        self.assertEqual(out, {"asked": ["1000000000", "1000000000"], "input": "1000000000", "max": "1000000000",
                               "kept": "1000000000", "errors": []})


class SameButtonsTests(PageCase):
    def test_e5_channel_picker_keeps_its_buttons(self):
        """E5: with Channels… open, every live view (one a second) made the picker's buttons anew, so a click that
        began on a button and ended on its successor was lost, and so was the keyboard's place. Now the buttons stay
        while the channels and those read out are the same; only their state is set."""
        out = self.run_page(PANEL + r"""
            localStorage.setItem("xiaolab.wave.sel.1", "[0,1]");
            const app = { state: { run: RUN, config: { config: { boards: [CARD] } } } };
            let seq = 3, asked = 0;
            globalThis.answer = () => { asked += 1; return reply(200, { ...liveView([0, 1].map((ch) => ({ ch }))), seq: ++seq }); };
            const panel = wavePanel(app);
            findAll(panel.controls, (n) => n.getAttribute("title") === "Choose the channels to show")[0].fire("click");
            const buttons = () => [...byClass(panel.controls, "chan-grid")[0].children, ...byClass(panel.controls, "chan-presets")[0].children];
            const before = buttons(), was = asked;
            await sleep(2300);                                     // two views meanwhile, one a second
            const after = buttons();
            done({ views: asked - was >= 2, same: after.length === 11 && after.every((b, i) => b === before[i]),
                   on: after.slice(0, 8).map((b) => b.getAttribute("aria-pressed")) });
        """)
        self.assertEqual(out, {"views": True, "same": True, "on": ["true", "true"] + ["false"] * 6, "errors": []})

    def test_e5_combined_chips_stay(self):
        """E5: the Combined view made its chips (each channel in the plot, with its × button) anew at every refresh,
        twice a second, so a click on × could be lost. Now they are made again only when they change."""
        out = self.run_page(COMBINED + r"""
            globalThis.answer = () => reply(200, VIEW());
            const combo = combinedView(app, { getSource: () => ({ source: "live", file: "" }) });
            combo.setActive(true);
            await sleep(100);
            const chips = byClass(combo.controls, "comb-chips")[0];
            const before = [...chips.children];
            await combo.load(false);                                // two live refreshes (the wave panel's timer)
            await combo.load(false);
            done({ n: chips.children.length, same: chips.children.every((c, i) => c === before[i]) });
        """, stubs={"plots.js": test_d7q8.STUBS["plots.js"]})
        self.assertEqual(out, {"n": 2, "same": True, "errors": []})


class HistogramZoomTests(PageCase):
    def test_e4_zoom_stays_when_the_bin_width_changes(self):
        """E4: the live histogram's x axis says its bin width ("ADC (4 codes a bin)"), which changes nearly every
        second when pulses come; the plot took any change of its axis texts for another kind of plot, so it was made
        anew and its zoom was reset every second. Now only another kind of plot (FFT or histogram) does that; the x
        axis's text is taken anew at every drawing."""
        out = self.run_page(r"""
            import { done, made } from "./browser.js";
            const { XYPlot } = await import("./js/plots.js");
            const xy = new XYPlot(document.createElement("div"), {});
            const hist = (w) => ({ xLabel: w > 1 ? `ADC (${w} codes a bin)` : "ADC", yLabel: "entries", stepped: true });
            const label = () => { const l = made[made.length - 1].opts.axes[0].label; return typeof l === "function" ? l() : l; };
            xy.set([8000, 8004, 8008], [3, 5, 0], hist(4));
            xy.selected({ select: { left: 10, width: 40 }, posToVal: (px) => 8000 + px / 10, setSelect() {} });   // a drag
            const zoomed = xy.zoomed;
            xy.set([8000, 8008, 8016], [6, 2, 0], hist(8));         // the next second: pulses made the bins wider
            const next = { zoomed: xy.zoomed, plots: made.length, label: label(), scale: made[made.length - 1].scales.x };
            xy.set([0, 1, 2], [-60, -40, -50], { xLabel: "MHz", yLabel: "dBFS", stepped: false });     // FFT: another x axis
            done({ zoomed, next, fft: { zoomed: xy.zoomed, plots: made.length, label: label() } });
        """, stubs={})
        self.assertEqual(out, {"zoomed": [8001, 8005],
                               "next": {"zoomed": [8001, 8005], "plots": 1, "label": "ADC (8 codes a bin)",
                                        "scale": {"min": 8001, "max": 8005}},
                               "fft": {"zoomed": None, "plots": 2, "label": "MHz"}, "errors": []})


class HiddenTabTests(PageCase):
    def test_e6_hidden_tab_asks_for_nothing(self):
        """E6: a tab in the background (or a page forgotten in one) asked the server for the live plots every second,
        which adds to the page server's reading. Now a hidden tab asks for nothing, and asks at once when it is shown
        again."""
        out = self.run_page(PANEL + r"""
            document.hidden = true;                                 // the tab is in the background
            localStorage.setItem("xiaolab.wave.sel.1", "[0]");
            const app = { state: { run: RUN, config: { config: { boards: [CARD] } } } };
            let seq = 3, asked = 0;
            globalThis.answer = () => { asked += 1; return reply(200, { ...liveView([{ ch: 0 }]), seq: ++seq }); };
            wavePanel(app);
            await sleep(100);
            const start = asked;
            await sleep(2300);                                      // the panel's 1-s timer, twice
            const hidden = asked - start;
            document.hidden = false;
            document.fire("visibilitychange");                      // the tab is shown again
            await sleep(50);
            done({ hidden, shown: asked - start - hidden });
        """)
        self.assertEqual(out, {"hidden": 0, "shown": 1, "errors": []})


class AgeLineTests(PageCase):
    def test_e7_no_false_age_after_pause_or_a_view_switch(self):
        """E7: the line "Newest trigger shown: N s ago" counts on from the newest view shown. After a view switch
        (Combined and back) or Pause and on again, it went on from the view shown before, until the next answer came:
        "312 s ago, so the plots lag behind the run" after 5 minutes away, for as long as that answer took. Now the
        line waits for the next view."""
        out = self.run_page(PANEL + r"""
            let perf = 1_000_000;                                   // the page's performance.now(), moved by the test
            performance.now = () => perf;
            localStorage.setItem("xiaolab.wave.sel.1", "[0]");
            const app = { state: { run: RUN, config: { config: { boards: [CARD] } } } };
            let seq = 3, hold = false;
            const held = [];
            const fresh = () => reply(200, { ...liveView([record(0)]), seq: ++seq, data_age_s: 0.3 });
            globalThis.answer = () => (hold ? new Promise((ok) => held.push(ok)) : fresh());     // hold: a slow tunnel
            const panel = wavePanel(app);
            const line = panel.el.children[1];                      // how old the newest trigger shown is
            const text = () => (line.classList.contains("hidden") ? "" : line.textContent);
            const age = async () => { for (let i = 0; i < 100 && !text(); i++) await sleep(20); return text(); };
            const live = await age();
            byText(panel.controls, "BUTTON", "Combined").fire("click");      // the Combined view for 5 minutes
            perf += 312_000;
            hold = true;
            byText(panel.controls, "BUTTON", "Channels").fire("click");      // back: the plots are asked for
            const back = text();
            hold = false;
            held.splice(0).forEach((ok) => ok(fresh()));
            const again = await age();
            const pause = byText(panel.controls, "BUTTON", "Pause");
            pause.fire("click");                                    // Pause for 5 minutes
            await sleep(50);
            perf += 312_000;
            hold = true;
            pause.fire("click");                                    // on again: the plots are asked for
            await sleep(1200);                                      // the panel's 1-s timer shows the line
            done({ live, back, again, resumed: text() });
        """)
        now = "Newest trigger shown: 0.3 s ago"
        self.assertEqual(out, {"live": now, "back": "", "again": now, "resumed": "", "errors": []})


class RunEndTests(PageCase):
    def test_e8_age_marks_go_when_the_run_ends(self):
        """E8: a plot whose newest record is older than 5 s says so ("7 s ago") while a run goes. At the run's end the
        server's live view does not change, so the page's "anything new?" got "the same" every second and the marks
        stayed, frozen. Now the panel asks for the plots once more in full when the run has ended."""
        out = self.run_page(PANEL + r"""
            localStorage.setItem("xiaolab.wave.sel.1", "[0]");
            const app = { state: { run: RUN, config: { config: { boards: [CARD] } } } };
            const view = (running) => liveView([record(0, { age_s: running ? 7.2 : null })], { running });
            globalThis.answer = (url) => reply(200, url.includes("since=") ? { same: true, seq: 3 } : view(Boolean(app.state.run.active)));
            const panel = wavePanel(app);
            const marks = () => cardsOf(panel.el)[0].chips.map((c) => c.text);
            for (let i = 0; i < 100 && !marks().length; i++) await sleep(20);
            const running = marks();
            app.state.run = { active: false, last: { run_dir: RUN.run_dir, cards: [CARD] } };    // the run has ended
            panel.update("run");
            await sleep(1500);                                      // the panel's timer: nothing new since
            done({ running, ended: marks() });
        """)
        self.assertEqual(out, {"running": ["7 s ago"], "ended": [], "errors": []})


class PauseCopyTests(PageCase):
    def test_e9_pause_that_kept_nothing_says_so(self):
        """E9: Pause asks the server for every sample of the plots shown; when that failed, the page said "paused: the
        records kept at Pause" with nothing kept (zoom and Measure then had nothing to work on), and no message. Now it
        says why, and Pause is let go: the plots go on live, and Pause can be pressed again."""
        out = self.run_page(PANEL + r"""
            localStorage.setItem("xiaolab.wave.sel.1", "[0]");
            const app = { state: { run: RUN, config: { config: { boards: [CARD] } } } };
            globalThis.answer = (url) => (url.includes("full=1") ? reply(500, { error: "the records could not be read" })
                                                                : reply(200, liveView([record(0)])));
            const panel = wavePanel(app);
            await sleep(100);
            const pause = byText(panel.controls, "BUTTON", "Pause");
            pause.fire("click");
            await sleep(300);
            done({ toasts: toastTexts(), pressed: pause.getAttribute("aria-pressed"),
                   paused: panel.el.children[0].textContent.includes("paused") });
        """)
        self.assertEqual(out, {"toasts": ["Pause could not keep the records (the records could not be read): the plots go on live"],
                               "pressed": "false", "paused": False, "errors": []})


class EnlargedTests(PageCase):
    def test_e10_e18_enlarged_channel_follows_the_channels_shown(self):
        """E10: with one channel enlarged, choosing a board whose channels shown leave it out hid every plot (the plot
        area stayed empty). E18: closing the enlarged plot with its ×, or leaving its channel out with Channels…,
        showed the other plots again, but their icons and the "Show all channels" button stayed as for one channel.
        Now a channel that is no longer shown is no longer enlarged, with the right icons and without that button."""
        out = self.run_page(PANEL + r"""
            const { icon } = await import("./js/ui.js");
            const CARD2 = { ...CARD, brdID: 2, IP: "10.0.0.12" };
            localStorage.setItem("xiaolab.wave.sel.2", "[0,1]");               // board 2 shows channels 0 and 1
            const app = { state: { run: { ...RUN, cards: [CARD, CARD2] }, config: { config: { boards: [CARD, CARD2] } } } };
            globalThis.answer = () => reply(200, { same: true, seq: 3 });        // the plots' data do not matter here
            const panel = wavePanel(app);
            const cards = byClass(panel.el, "wave"), head = (k) => cards[k].children[0];
            const expandD = icon("expand").children[0].getAttribute("d");
            const allBtn = byText(panel.controls, "BUTTON", "Show all channels");
            const state = () => ({
              shown: cards.map((c, k) => (c.classList.contains("hidden") ? -1 : k)).filter((k) => k >= 0),
              icons: [...new Set(cards.map((c, k) => (head(k).children[4].children[0].children[0].getAttribute("d") === expandD ? "expand" : "shrink")))],
              all: !allBtn.classList.contains("hidden") });
            const board = byLabel(panel.controls, "Board");
            head(5).children[4].fire("click");                     // channel 5 alone
            const enlarged = state();
            board.value = "2";                                     // E10: board 2, which does not show channel 5
            board.fire("change");
            const otherBoard = state();
            board.value = "1";
            board.fire("change");
            head(5).children[4].fire("click");
            head(5).children[5].fire("click");                     // E18: its plot closed with ×
            const closed = state();
            head(3).children[4].fire("click");
            findAll(panel.controls, (n) => n.getAttribute("title") === "Choose the channels to show")[0].fire("click");
            byClass(panel.controls, "chan-grid")[0].children[3].fire("click");     // E18: channel 3 left out with Channels…
            done({ enlarged, otherBoard, closed, unpicked: state() });
        """)
        self.assertEqual(out, {"enlarged": {"shown": [5], "icons": ["shrink"], "all": True},
                               "otherBoard": {"shown": [0, 1], "icons": ["expand"], "all": False},
                               "closed": {"shown": [0, 1, 2, 3, 4, 6, 7], "icons": ["expand"], "all": False},
                               "unpicked": {"shown": [0, 1, 2, 4, 6, 7], "icons": ["expand"], "all": False},
                               "errors": []})


# the pages, for the tests of app.js: each notes that it was made and what it was told
RESYNC_STUBS = {f"pages/{p}.js": ('export function %sPage() { globalThis.seen.made.push("%s"); '
                                  'return { update(type) { globalThis.seen.updates.push(type); } }; }\n') % (p, p)
                for p in ("run", "config", "tools", "settings", "users")}


class ResyncTests(PageCase):
    def test_e3_page_kept_when_the_connection_comes_back(self):
        """E3: every "hello" after the first (the live connection made again after a stall, or a page that fell
        behind the server's messages) built the page anew: Pause, a zoom, the Measure range and a file's trigger (back
        to 0) were lost, after a 15 s stall of the ssh tunnel. Now the page stays and is told the whole state as its
        usual messages; another user or role still gets the page built anew."""
        out = self.run_page(r"""
            import { ME, STATE, bootApp, done, fastTimers, reply, seen, send, sleep, sockets } from "./browser.js";
            fastTimers(50);                                         // the page's waits (before connecting again), shortened
            seen.updates = [];
            const ws = await bootApp();                             // the first hello: the Run page is made
            const run = { active: true, phase: "running", t: 10, runtime: 1800, run_dir: "/runs/x", cards: [] };
            send(ws, { type: "hello", me: ME, state: { ...STATE, run } });       // the page fell behind: the whole state
            const fellBehind = { made: [...seen.made], updates: [...seen.updates] };
            ws.onclose();                                           // the connection is lost (a stalled tunnel), and made again
            for (let i = 0; i < 100 && sockets.length < 2; i++) await sleep(10);
            sockets[1].readyState = 1;
            send(sockets[1], { type: "hello", me: ME, state: { ...STATE, run } });
            const reconnected = [...seen.made];
            const OPER = { ...ME, user: "oper1", role: "operator", can: { view: true, control: true, admin: false } };
            send(sockets[1], { type: "hello", me: OPER, state: STATE });          // signed in as someone else meanwhile
            done({ fellBehind, reconnected, other: [...seen.made], app: window.xiaolab.state.run === null });
        """, browser=test_d7q6_page.FAKE_BROWSER, stubs=RESYNC_STUBS)
        self.assertEqual(out["fellBehind"]["made"], ["run"])
        self.assertEqual(sorted(set(out["fellBehind"]["updates"])),
                         sorted(["log_reset", "log", "run", "stats", "config", "settings", "links", "root", "root_done",
                                 "memory", "roots", "sequence", "job"]))
        self.assertEqual((out["reconnected"], out["other"], out["app"]), (["run"], ["run", "run"], True))


# the Configuration page of an operator, with the server's configuration and settings
CONFIG_PAGE = OPERATOR_APP + r"""
import { done, reply, sleep, byLabel, findAll } from "./browser.js";
const CONF = __CONF__, SETTINGS = __SETTINGS__;
const app = { ...OPERATOR, state: { config: CONF, settings: SETTINGS, sequence: null, run: null } };
const { configPage } = await import("./js/pages/config.js");
"""


def config_page(script):
    return (CONFIG_PAGE.replace("__CONF__", json.dumps(config_payload()))
            .replace("__SETTINGS__", json.dumps(settings_payload())) + script)


class ConfigPageTests(PageCase):
    def test_b12_note_typed_is_kept_while_it_goes(self):
        """B12: while the note was on its way to the server, a message of another change of the configuration put the
        server's note of before into the box (when the box did not have the focus), and when the server then refused
        the note because of that change (409), the page sent the note of before again: what was typed was lost. Now
        the box keeps what was typed while it goes, and the second try sends it."""
        out = self.run_page(config_page(r"""
            const other = { ...CONF, version: CONF.version + 1,                  // someone else's edit meanwhile
                            config: { ...CONF.config, global: { ...CONF.config.global, daqruntime: 120 } } };
            const notes = [];
            let answerFirst = null;
            globalThis.answer = (url, opts) => {
              if (!url.startsWith("/api/note")) return reply(404, { error: "not here" });
              notes.push(JSON.parse(opts.body).note);
              if (notes.length === 1) return new Promise((ok) => { answerFirst = ok; });       // on its way
              return reply(200, { ...other, version: other.version + 1, note: notes[notes.length - 1] });
            };
            const root = document.createElement("main");
            const page = configPage(root, app);
            const box = byLabel(root, "Note");
            box.value = "Cs-137 at 10 cm, HV 1450 V";
            box.fire("input");                                     // sent 600 ms after the last key
            for (let i = 0; i < 100 && !answerFirst; i++) await sleep(20);
            app.state.config = other;                              // the other edit's message, while the note goes
            page.update("config", { type: "config", config: other });
            const meanwhile = box.value;
            answerFirst(reply(409, { error: "the configuration was changed by someone else meanwhile", conflict: true, current: other }));
            for (let i = 0; i < 100 && notes.length < 2; i++) await sleep(20);
            await sleep(50);
            done({ meanwhile, notes, shown: box.value });
        """))
        typed = "Cs-137 at 10 cm, HV 1450 V"
        self.assertEqual(out, {"meanwhile": typed, "notes": [typed, typed], "shown": typed, "errors": []})

    def test_b18_raw_folder_hint_numbers_runs_as_they_are(self):
        """B18: the hint under the raw data folder said "A run's number is one more than that of the newest run*.dat
        in this folder", testDAQ's own numbering. Since the folder for every run (the default), the server gives each
        run a folder runNNNNN of its own, numbered one more than the highest run number in the folder. The hint now
        says so, and gives the old rule for when that setting is off."""
        out = self.run_page(config_page(r"""
            const root = document.createElement("main");
            configPage(root, app);
            const label = findAll(root, (n) => n.classList.contains("label") && n.textContent === "raw data folder")[0];
            const cells = label.parentNode.children;
            done({ hint: cells[cells.indexOf(label) + 2].textContent });
        """))
        self.assertEqual(out["hint"], "Must exist, or testDAQ stops (not needed while the .dat file is not written). "
                         "Each run gets a folder of its own in it, runNNNNN, numbered one more than the highest run "
                         "number in this folder. Without run folders (Settings: a folder for every run), a run's number "
                         "is one more than that of the newest run*.dat. Whether the .dat file is written is set on the "
                         "Run page (Write the .dat file).")


class SettingsPageTests(PageCase):
    def test_b17_settings_page_shows_what_was_saved(self):
        """B17: while the Settings page had changes not saved yet, it left out the messages of the settings that others
        saved meanwhile (so as not to overwrite the fields being edited), and its own Save did not draw it again: their
        changes stayed hidden until the next message. Now Save draws the page with the settings the server keeps."""
        out = self.run_page(OPERATOR_APP + r"""
            import { done, reply, sleep, byText, findAll } from "./browser.js";
            const SETTINGS = __SETTINGS__;
            const app = { ...OPERATOR, state: { settings: SETTINGS } };
            const { settingsPage } = await import("./js/pages/settings.js");
            globalThis.answer = (url, opts) => (url !== "/api/settings" ? reply(404, { error: "not here" })
              : reply(200, { ...app.state.settings, values: { ...app.state.settings.values, ...JSON.parse(opts.body).changes } }));
            const root = document.createElement("main");
            const page = settingsPage(root, app);
            const field = (label) => {
              const l = findAll(root, (n) => n.classList.contains("label") && n.textContent === label)[0];
              const cells = l.parentNode.children;
              return findAll(cells[cells.indexOf(l) + 1], (n) => n.tagName === "INPUT")[0];
            };
            const options = field("simulator options");
            options.value = "--short 0.1";                         // a change, not saved yet
            options.fire("input");
            app.state.settings = { ...SETTINGS, values: { ...SETTINGS.values, finish_read_s: 7 } };    // another operator's
            page.update("settings");
            byText(root, "BUTTON", "Save settings").fire("click");
            await sleep(100);
            done({ reading: field("reading after a run (s)").value, options: field("simulator options").value });
        """.replace("__SETTINGS__", json.dumps(settings_payload())))
        self.assertEqual(out, {"reading": "7", "options": "--short 0.1", "errors": []})


if __name__ == "__main__":
    unittest.main()
