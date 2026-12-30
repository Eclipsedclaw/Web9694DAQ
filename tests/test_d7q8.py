"""The user's two answers to card D7Q8 (2026-12-30 22:45) for the live plot; each test fails on 795b2a4.

1. Run start: until testDAQ has opened the run's first data file, the empty plots say "Run started N s ago, testDAQ
   sets up the boards (about 20 s)", N counted from the run's start and anew every second; after 60 s they add that
   this takes longer than usual and where to look.
2. Slow TOF channels in Average N, FFT and Histogram: a channel without a record in the board's newest second shows
   its own newest second (its records within 1 s before its newest), marked with its age ("newest 1.8 s ago").

The page's own scripts run in node (Node.js), with a small stand-in for the browser (FAKE_BROWSER, the approach of
the D7Q6 page tests) and the plots stubbed (no canvas); without node those tests are skipped."""

import json
import os
import shutil
import subprocess
import time
import unittest
from unittest import mock

from xiaolab_daq_gui.core.rawstream import RawFollower, parse_records
from xiaolab_daq_gui.web import runs as runs_module
from xiaolab_daq_gui.web.station import default_config
from tests.test_web import STATIC, TMP, WebTestCase, write_records

TICK = 500_000_000                                      # trigger time ticks of a second

NODE = shutil.which("node") or shutil.which("nodejs")

# Just enough of a browser for wavepanel.js: elements (a <select> has options and the first one's value), a document,
# the storage, a fetch the test answers (globalThis.answer), and the page's clock (Date.now) moved by the test.
FAKE_BROWSER = r"""
const realSetTimeout = setTimeout;
export const seen = { errors: [] };
process.on("unhandledRejection", (err) => { seen.errors.push(String(err)); });
export const clock = { s: 1_000_000 };                  // Date.now() of the page, in seconds
Date.now = () => clock.s * 1000;

class FakeNode {
  constructor() { this.childNodes = []; this.parentNode = null; this.listeners = {}; }
  get children() { return this.childNodes.filter((c) => c instanceof FakeElement); }
  appendChild(c) { if (c.parentNode) c.parentNode.removeChild(c); c.parentNode = this; this.childNodes.push(c); return c; }
  append(...cs) { for (const c of cs) this.appendChild(c instanceof FakeNode ? c : new FakeText(String(c))); }
  removeChild(c) { const i = this.childNodes.indexOf(c); if (i >= 0) this.childNodes.splice(i, 1); c.parentNode = null; return c; }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  replaceChildren(...cs) { while (this.childNodes.length) this.removeChild(this.childNodes[0]); this.append(...cs); }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(v) { this.replaceChildren(String(v)); }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  removeEventListener(type, fn) { this.listeners[type] = (this.listeners[type] || []).filter((f) => f !== fn); }
}
class FakeText extends FakeNode {
  constructor(text) { super(); this.data = text; }
  get textContent() { return this.data; }
  set textContent(v) { this.data = String(v); }
}
class FakeElement extends FakeNode {
  constructor(tag) {
    super();
    this.tagName = String(tag).toUpperCase();
    this.attributes = {};
    this.dataset = {};
    this.style = { setProperty() {} };
    this.clientWidth = this.clientHeight = 0;
    const names = () => (this.attributes.class || "").split(" ").filter(Boolean);
    const put = (list) => { this.attributes.class = [...new Set(list)].join(" "); };
    this.classList = {
      contains: (c) => names().includes(c),
      add: (...cs) => put([...names(), ...cs]),
      remove: (...cs) => put(names().filter((c) => !cs.includes(c))),
      toggle: (c, on) => {
        const want = on === undefined ? !names().includes(c) : Boolean(on);
        put(want ? [...names(), c] : names().filter((x) => x !== c));
        return want;
      },
    };
  }
  get value() { return this._value ?? (this.tagName === "SELECT" ? (this.options[0] || {}).value ?? "" : ""); }
  set value(v) { this._value = String(v); }
  get options() { return this.children.filter((c) => c.tagName === "OPTION"); }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null; }
  removeAttribute(k) { delete this.attributes[k]; }
  focus() {}
}
class FakeDocument extends FakeNode {
  constructor() {
    super();
    this.documentElement = this.appendChild(new FakeElement("html"));
    this.body = this.documentElement.appendChild(new FakeElement("body"));
    this.toasts = this.body.appendChild(new FakeElement("div"));
  }
  createElementNS(ns, tag) { return new FakeElement(tag); }
  createElement(tag) { return new FakeElement(tag); }
  createTextNode(text) { return new FakeText(text); }
  getElementById(id) { return id === "toasts" ? this.toasts : null; }
}
class FakeStorage {
  constructor() { this.items = new Map(); }
  getItem(k) { return this.items.has(k) ? this.items.get(k) : null; }
  setItem(k, v) { this.items.set(k, String(v)); }
  removeItem(k) { this.items.delete(k); }
}
for (const [name, value] of Object.entries({
  window: globalThis, Node: FakeNode, document: new FakeDocument(), localStorage: new FakeStorage(),
  requestAnimationFrame: (fn) => realSetTimeout(() => fn(0), 0),
  ResizeObserver: class { observe() {} disconnect() {} },
  answer: () => reply(404, { error: "not here" }),
  fetch: (url, opts = {}) => Promise.resolve(globalThis.answer(String(url), opts)),
})) Object.defineProperty(globalThis, name, { value, writable: true, configurable: true });

export function reply(status, data) {
  const text = JSON.stringify(data);
  return { ok: status >= 200 && status < 300, status, statusText: "", text: async () => text, json: async () => JSON.parse(text) };
}
export function sleep(ms) { return new Promise((ok) => realSetTimeout(ok, ms)); }
export function done(result) { console.log("RESULT " + JSON.stringify({ ...result, errors: seen.errors })); process.exit(0); }

// the plots of the wave panel (div.wave): the text over an empty plot ("" when hidden) and the chips of its head
export function cardsOf(el) {
  const out = [];
  const walk = (n) => { if (n instanceof FakeElement && n.classList.contains("wave")) out.push(n); n.childNodes.forEach(walk); };
  walk(el);
  return out.map((card) => {
    const head = card.children[0], empty = card.children[1].children[2];
    return { empty: empty.classList.contains("hidden") ? "" : empty.textContent,
             chips: head.children[2].children.map((c) => ({ text: c.textContent, title: c.title || "" })) };
  });
}

// a live view as the server sends it: board 1, channels as given (present: false unless they have more)
export function liveView(channels, { running = true, agg = null } = {}) {
  return { source: "live", board: 1, seq: 3, running, server_time: clock.s, data_age_s: null,
           settings: { source: "live", run_dir: "/runs/20261231_001000", run: "20261231_001000", expected: 4194, trigmode: 1 },
           channels: channels.map((c) => ({ chid: 10010 + c.ch, enabled: true, present: false, trigger: null, age_s: null,
                                            trigger_at: null, ...(agg ? { agg: { kind: agg, count: 0, of: 512, window_s: 1 } } : {}),
                                            ...c })) };
}
export const CARD = { brdID: 1, IP: "10.0.0.11", channelenable: 0xff, pulsePolarity: 0, thresholds: Array(8).fill(100) };
"""

# the modules that draw (uPlot, a canvas) or show other boards, replaced
STUBS = {
    "plots.js": """
        export const ADC_MAX = 16383, SAMPLE_NS = 2, MV_PER_ADC = 0.11;
        export function fmtTime(ns) { return `${ns} ns`; }
        class Plot {
          constructor() { this.u = { setScale() {}, redraw() {} }; this.zoomed = null; }
          setRange() {} setShow() {} setMouse() {} setUnit() {} setSpan() {} setView() {} set() {}
          resetZoom() {} restyle() {} destroy() {}
        }
        export class WavePlot extends Plot {}
        export class XYPlot extends Plot {}
        export class LinePlot extends Plot {}
    """,
    "combined.js": """
        export const MAX_TRACES = 16;
        export function combinedView() {
          return { el: document.createElement("div"), controls: document.createElement("div"), setActive() {},
                   sourceChanged() {}, update() {}, restyle() {}, unmount() {}, load() {} };
        }
    """,
}


class PageScriptCase(unittest.TestCase):
    """Runs a script with the page's modules in node: a copy of static/js, plots.js and combined.js replaced."""

    def run_page(self, script):
        if not NODE:
            self.skipTest("needs node (Node.js) to run the page's scripts")
        work = os.path.abspath(os.path.join(TMP, "page_js_d7q8", self.id().rsplit(".", 1)[-1]))
        shutil.rmtree(work, ignore_errors=True)
        shutil.copytree(STATIC / "js", os.path.join(work, "js"))
        files = {"package.json": '{"type": "module"}\n', "browser.js": FAKE_BROWSER, "main.js": script,
                 **{os.path.join("js", name): text for name, text in STUBS.items()}}
        for name, text in files.items():
            with open(os.path.join(work, name), "w", encoding="utf-8") as f:
                f.write(text)
        p = subprocess.run([NODE, "main.js"], cwd=work, capture_output=True, text=True, timeout=60)
        found = [line[7:] for line in p.stdout.splitlines() if line.startswith("RESULT ")]
        self.assertTrue(found, f"no result (exit code {p.returncode}):\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}")
        return json.loads(found[-1])


# ---- 1. run start ----

RUN_START_PAGE = """
import { CARD, cardsOf, clock, done, liveView, reply, sleep } from "./browser.js";
localStorage.setItem("xiaolab.wave.plot", __PLOT__);        // Waveforms, or the Histogram of the newest second
const { wavePanel } = await import("./js/wavepanel.js");
const run = { active: true, run_dir: "/runs/20261231_001000", started: clock.s - 9, now: clock.s, _at: clock.s,
              has_data_file: false, cards: [CARD] };             // started 9 s ago, no data file yet
const app = { state: { run, config: { config: { boards: [CARD] } } } };
globalThis.answer = (url) => {
  const q = new URLSearchParams(url.split("?")[1]);
  return reply(200, q.has("since") ? { same: true, seq: 3 }        // nothing new since the first answer
                                   : liveView([...Array(8).keys()].map((ch) => ({ ch })), { agg: q.get("agg") }));
};
const panel = wavePanel(app);
const texts = () => [...new Set(cardsOf(panel.el).map((c) => c.empty))];
const change = async (from) => {                                  // the texts once they differ from `from`
  for (let i = 0; i < 100 && JSON.stringify(texts()) === JSON.stringify(from); i++) await sleep(50);
  return texts();
};
const start = await change([""]);
clock.s += 52;                                   // 52 s later, no new message of the run: the panel's 1-s timer
const late = await change(start);
app.state.run = { ...run, has_data_file: true, now: clock.s, _at: clock.s };      // testDAQ's first data file
panel.update("run");
const opened = texts();
app.state.run = { active: false, last: { run_dir: run.run_dir, cards: [CARD] } };   // the run has ended
panel.update("run");
done({ start, late, opened, ended: texts() });
"""


class RunStartPageTests(PageScriptCase):
    def test_empty_plots_say_why_at_a_run_start(self):
        """At every run start the plots stay empty for 17-19 s while testDAQ sets up the boards, and said only
        "waiting for data" (Waveforms) or "no record of this channel in the newest second" (Average N, FFT,
        Histogram). Now they say why and since when, counted on every second by the panel's timer (no new answer
        comes); after 60 s they add where to look. Once the data file is there, and without a run going, the text
        of before."""
        start = "Run started 9 s ago, testDAQ sets up the boards (about 20 s)"
        late = ("Run started 61 s ago, testDAQ sets up the boards (about 20 s). This takes longer than usual: "
                "the run's log on the Run page (testDAQ output) may say why")
        for plot, before in (("wave", "waiting for data"), ("hist", "no record of this channel in the newest second")):
            with self.subTest(plot):
                out = self.run_page(RUN_START_PAGE.replace("__PLOT__", json.dumps(plot)))
                self.assertEqual(out, {"start": [start], "late": [late], "opened": [before], "ended": [before],
                                       "errors": []})


class RunStartStateTests(WebTestCase):
    async def test_run_state_says_when_the_first_data_file_came(self):
        """The run's state for the page says whether testDAQ has opened the run's first data file: false while it
        sets up the boards, true from its line "data file ..." on; the same for a run without the .dat file (its
        first part). The page counts the seconds from "started" (the server's clock: "now")."""
        st = self.station
        await self.login("view1")
        for display in (False, True):
            with self.subTest(display_only=display):
                run_dir = os.path.join(self.root, "runs", f"20261231_00100{int(display)}")
                os.makedirs(run_dir)
                a = runs_module.Active(run_dir, st.cfg, [], time.time() - 9, "oper1", True, 0,
                                       runs_module.OutputParser(st.cfg), runs_module.LiveStats(st.cfg))
                if display:
                    a.display_dir = os.path.join(self.root, "display_only", "x")
                    os.makedirs(a.display_dir)
                open(a.path("testdaq.log"), "w").close()
                a.log_file = open(a.path("testdaq.log"), "rb")
                part = os.path.join(a.display_dir or run_dir, "run00001_file0000_20261231_001009.dat")
                with mock.patch.object(st.runs, "tick", mock.AsyncMock()):
                    st.runs.active = a
                    try:
                        before = await self.run_state()
                        with open(a.path("testdaq.log"), "a") as f:
                            f.write(f"data file {part}\n")
                        st.runs._read_log(a)
                        after = await self.run_state()
                    finally:
                        st.runs.active = None
                        a.log_file.close()
                self.assertEqual((before["active"], before["has_data_file"], after["has_data_file"]), (True, False, True))
                self.assertAlmostEqual(before["now"] - before["started"], 9, delta=5)


# ---- 2. slow channels: their own newest second ----

class OwnSecondTests(unittest.TestCase):
    def test_slow_channel_shows_its_own_newest_second(self):
        """A channel without a record in the board's newest second (a slow TOF channel) was empty in Average N, FFT
        and Histogram. Now it shows its own newest second: its records held within 1 s before its newest, with the
        same caps (HIST_RECORDS, n), its age by data_age and run_clock as the plain view, and how much older it is
        than the board's newest. A channel with records in the board's newest second is as before; one with nothing
        held stays empty."""
        folder = os.path.abspath(os.path.join(TMP, "d7q8_own_second"))
        shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "run00001_file0000_20261231_001000.dat")
        t_end = 100 * TICK
        recs = [(10010, t_end - TICK // 2, [8200] * 16), (10010, t_end, [8210] * 16),       # ch 0: the board's second
                (10011, t_end - 5 * TICK, [7000] * 16),                                      # ch 1: before its own second,
                (10011, t_end - 36 * TICK // 10, [8300] * 16), (10011, t_end - 3 * TICK, [8310] * 16)]    # its second
        recs += [(10013, t_end - 2 * TICK - k * TICK // 1000, [8000 + k % 7] * 16) for k in range(600)]  # ch 3: 600
        write_records(path, sorted(recs, key=lambda r: r[1]))
        recent = {}
        with open(path, "rb") as f:
            for r in parse_records(f.read(), 0, False)[0]:
                recent.setdefault(r.chid - 10010, []).append((path, r))
        cfg = default_config()
        now = 1_800_000_000.0
        a = runs_module.Active("/x", cfg, [], now - 200, "t", True, 0, runs_module.OutputParser(cfg),
                               runs_module.LiveStats(cfg))
        runs_module.note_clock(a, now - 0.2, t_end, "tail")         # the board's newest was in the file 0.2 s ago
        snap = {"recent": recent, "newest": t_end, "cfg": cfg, "clock": runs_module.run_clock(a), "seq": 3,
                "running": True, "run_dir": "/x"}
        agg = runs_module.RunManager.live_aggregate
        with mock.patch.object(runs_module.time, "time", return_value=now):
            mean = agg(snap, 1, [0, 1, 2, 3], "mean", 4, 0, None, 800)["channels"]
            hist = agg(snap, 1, [1, 3], "hist", 1, 0, None, 800)["channels"]
            fft = agg(snap, 1, [1], "fft", 64, 0, None, 800)["channels"][0]
        got = [(c["present"], c["agg"]["count"], c["agg"].get("own"), c["agg"].get("behind_s"), c["age_s"]) for c in mean]
        self.assertEqual(got, [(True, 2, False, None, 0.2), (True, 2, True, 3.0, 3.2), (False, 0, False, None, None),
                               (True, 4, True, 2.0, 2.2)])
        self.assertEqual((mean[0]["ttt"], mean[0]["data"]["y"]), (t_end, [8205.0] * 16))     # as before
        self.assertEqual((mean[1]["ttt"], mean[1]["data"]["y"]), (t_end - 3 * TICK, [8305.0] * 16))   # 8300, 8310
        self.assertEqual([(c["agg"]["count"], c["hist"]["records"], c["agg"]["own"]) for c in hist],
                         [(2, 2, True), (runs_module.HIST_RECORDS, runs_module.HIST_RECORDS, True)])
        self.assertEqual((fft["agg"]["count"], fft["fft"]["count"], fft["agg"]["own"], fft["age_s"]), (2, 2, True, 3.2))


class OwnSecondApiTests(WebTestCase):
    async def test_busy_board_keeps_a_slow_channel(self):
        """The records the views take are held per channel (RECENT_PER_CHANNEL headers each): on a busy board a slow
        channel keeps its own, so its own newest second is there. Through the run's reader (RawFollower, _poll_data)
        and the page's request: 3 channels with 1000 records each in the newest 2 s fill their 512, the slow one
        keeps its 4 (one 7 s old, three in its own second, the newest 3 s before the board's)."""
        st = self.station
        cfg = st.cfg
        b = next(b for b in cfg.boards if len(b.enabled_channels()) >= 4)
        busy, slow = [b.channel_id(c) for c in b.enabled_channels()[:3]], b.channel_id(b.enabled_channels()[3])
        recs = [(busy[k % 3], 98 * TICK + k * (2 * TICK) // 3000, [8000 + k % 5] * 16) for k in range(3000)]
        recs += [(slow, s * TICK // 10, [8100 + s % 3] * 16) for s in (930, 965, 968, 970)]   # 93, 96.5, 96.8, 97 s
        path = os.path.join(self.root, "raw", "run00001_file0000_20261231_001000.dat")
        write_records(path, sorted(recs, key=lambda r: r[1]))
        a = runs_module.Active(self.root, cfg, [], time.time() - 120, "t", True, 0, runs_module.OutputParser(cfg),
                               runs_module.LiveStats(cfg))
        a.followers = [RawFollower(path, with_samples="newest")]
        with mock.patch.object(st.runs, "tick", mock.AsyncMock()):
            st.runs.active = a
            try:
                await st.runs._poll_data(a, rounds=3)
                await self.login("view1")
                params = {"board": b.brdID, "channels": f"{slow % 10},{busy[0] % 10}", "agg": "mean", "n": 4}
                view = await (await self.client.get("/api/live/waveforms", params=params)).json()
            finally:
                st.runs.active = None
                a.followers[0].close()
        self.assertEqual([len(a.recent[c]) for c in busy + [slow]], [512, 512, 512, 4])
        own, fast = view["channels"]
        self.assertEqual((own["present"], own["agg"]["count"], own["agg"].get("own"), own["agg"].get("behind_s")),
                         (True, 3, True, 3.0))
        self.assertGreaterEqual(own["age_s"], 3.0)
        self.assertEqual((fast["agg"]["count"], fast["agg"]["own"]), (4, False))


OWN_MARK_PAGE = """
import { CARD, cardsOf, done, liveView, reply, sleep } from "./browser.js";
localStorage.setItem("xiaolab.wave.plot", "fft");               // FFT, the mean of the newest 4 of the newest second
localStorage.setItem("xiaolab.wave.avg", "4");
localStorage.setItem("xiaolab.wave.sel.1", "[0,1,2]");
const { wavePanel } = await import("./js/wavepanel.js");
const app = { state: { run: { active: true, run_dir: "/runs/20261231_001000", has_data_file: true, cards: [CARD] },
                       config: { config: { boards: [CARD] } } } };
const fft = { freq: [0, 1, 2], db: [-60, -40, -50], count: 2 };
const agg = (own) => ({ kind: "fft", count: 2, of: 4, window_s: 1, own, ...(own ? { behind_s: 1.3 } : {}) });
const view = (running) => liveView([{ ch: 0, present: true, age_s: 0.4, fft, agg: agg(false) },    // the board's second
                                    { ch: 1, present: true, age_s: 1.8, fft, agg: agg(true) },     // its own second
                                    { ch: 2, present: true, age_s: 7.2, fft, agg: agg(false) }],   // the board's, late
                                   { running });
globalThis.answer = (url) => reply(200, url.includes("since=") ? { same: true, seq: 3 } : view(true));
const panel = wavePanel(app);
const chips = () => cardsOf(panel.el).slice(0, 3).map((c) => c.chips);
const change = async (from) => {
  for (let i = 0; i < 100 && JSON.stringify(chips()) === JSON.stringify(from); i++) await sleep(50);
  return chips();
};
const running = await change([[], [], []]);
globalThis.answer = () => reply(200, { ...view(false), seq: 4 });      // the run has ended: no clock for the age
app.state.run = { active: false, last: app.state.run };
done({ running, ended: await change(running) });
"""


class OwnSecondPageTests(PageScriptCase):
    def test_own_second_is_marked_with_its_age(self):
        """The plot of a channel that shows its own newest second says how old its newest record is, "newest 1.8 s
        ago" (the server's age_s), whatever the age; without a run going (no clock) how much older it is than the
        board's newest. The other channels keep their marks: none, or "7 s ago" when older than 5 s."""
        out = self.run_page(OWN_MARK_PAGE)
        why = ("No record of this channel in the board's newest second: its own newest second is shown, its records "
               "within 1 s before its newest")
        self.assertEqual(out, {"running": [[], [{"text": "newest 1.8 s ago", "title": why}],
                                           [{"text": "7 s ago", "title": "This channel's newest record came 7.2 s ago"}]],
                               "ended": [[], [{"text": "newest 1.3 s before the board's newest", "title": why}], []],
                               "errors": []})


if __name__ == "__main__":
    unittest.main()
