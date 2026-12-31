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
from collections import deque

import numpy as np

from tests import test_d7q8
from tests.test_d7q6_group3_page import COMBINED, PANEL, PageCase
from tests.test_web import PROJECT, STATIC, WebTestCase
from xiaolab_daq_gui.core.rawstream import Record
from xiaolab_daq_gui.web.files import MAX_FULL


def ring(chid, ttts, nsamps):
    """A channel's newest records as the live view keeps them (data file, header), their samples in memory."""
    y = (8192 + np.arange(nsamps) % 7).astype("<u2")
    return deque(("", Record(chid, t, 0, nsamps, 0, 0, y)) for t in ttts)


class CombinedFullTests(WebTestCase):
    def keep(self, ttts, nsamps=3000):
        """The last run's newest records: board 1 ch 0 (the reference) and board 2 ch 1, 4 ns later."""
        runs = self.station.runs
        runs.last_recent = {10010: ring(10010, ttts, nsamps), 10021: ring(10021, [t + 2 for t in ttts], nsamps)}
        runs.last_cfg = self.station.cfg

    async def test_e2_full_event_by_its_reference(self):
        """E2: full=1 gives the event asked for (ref: its reference record's time tag), every sample as recorded,
        also an older one than the plot's newest; none asked for: the newest. "since" does not answer "the same"."""
        self.keep([1000, 2000, 3000])
        q = {"traces": "1:0,2:1", "bins": "100", "y": "mv", "full": "1", "ref": "2000"}
        await self.login("view1")
        d = await (await self.client.get("/api/live/combined", params={**q, "since": str(self.station.runs.live_seq)})).json()
        self.assertEqual((d["ref_ttt"], d["full"], d["yunit"], d["matched"]), (2000, True, "raw", 2))
        self.assertEqual([(x["ttt"], x["mode"], x["step_ns"], x["cut"]) for x in d["traces"]],
                         [(2000, "raw", 2.0, False), (2002, "raw", 2.0, False)])
        y = d["traces"][0]["y"]
        self.assertEqual((len(y), y[:9], d["traces"][0]["baseline"]),
                         (3000, [8192 + k % 7 for k in range(9)], float(np.mean(8192 + np.arange(20) % 7))))
        thin = await (await self.client.get("/api/live/combined", params={"traces": "1:0,2:1", "bins": "100"})).json()
        self.assertEqual((thin["ref_ttt"], thin["traces"][0]["mode"], "full" in thin), (3000, "envelope", True))
        d = await (await self.client.get("/api/live/combined", params={**q, "ref": ""})).json()
        self.assertEqual((d["ref_ttt"], len(d["traces"][1]["y"])), (3000, 3000))      # the newest

    async def test_e2_event_no_longer_kept_says_so(self):
        """E2: an event that left the server's memory (each channel keeps its newest 512 records) gives a clear
        answer, "gone", and no other event; a time tag that is not a whole number from 0 to 2^64 - 1 is a 400."""
        self.keep([1000, 2000, 3000])
        await self.login("view1")
        r = await self.client.get("/api/live/combined", params={"traces": "1:0,2:1", "full": "1", "ref": "1500"})
        self.assertEqual(r.status, 200)
        self.assertEqual(await r.json(), {"gone": True, "source": "live", "seq": self.station.runs.live_seq,
                                          "running": False, "ref_ttt": 1500})
        for bad in ("-1", "x", str(1 << 64)):
            r = await self.client.get("/api/live/combined", params={"traces": "1:0", "full": "1", "ref": bad})
            self.assertEqual(r.status, 400, bad)
            self.assertIn("error", await r.json())

    async def test_e2_full_is_bounded_and_open_to_guests(self):
        """E2: the answer is bounded: at most MAX_FULL samples a trace ("cut" says so), and at most 16 traces
        (MAX_TRACES); a guest (when guests may look in, the default) gets the same full copy as a viewer, as with the
        other full=1 answers, so a guest's Pause keeps the event too."""
        self.keep([1000], nsamps=MAX_FULL + 10)
        q = {"traces": "1:0,2:1", "full": "1"}
        r = await self.client.get("/api/live/combined", params=q)                   # a guest
        self.assertEqual(r.status, 200)
        guest = await r.json()
        self.assertEqual([(len(x["y"]), x["cut"], x["nsamps"]) for x in guest["traces"]], [(MAX_FULL, True, MAX_FULL + 10)] * 2)
        await self.login("view1")
        self.assertEqual(await (await self.client.get("/api/live/combined", params=q)).json(), guest)
        many = ",".join(f"{b}:{c}" for b in range(1, 4) for c in range(6))       # 18 traces
        self.assertEqual((await self.client.get("/api/live/combined", params={**q, "traces": many})).status, 400)


# the Combined view with the wave panel's Pause stood in for: paused, released
PAUSED = COMBINED + r"""
import { byText, findAll, made, toastTexts } from "./browser.js";
let paused = false, released = 0;
const asked = [];
const opts = { getSource: () => ({ source: "live", file: "" }), isPaused: () => paused,
               release: () => { paused = false; released += 1; } };
const SHOWN = () => ({ ...VIEW(), ref_ttt: 5000 });
// the full answer: 3000 samples of each channel as recorded, baseline 8192
const FULL = (ref) => ({ source: "live", seq: ++seq, running: true, full: true, yunit: "raw", ref_ttt: ref, range_ns: [0, 6000],
                         window_ns: 1000, pre: 0, spread_ns: 0, align: "timestamp",
                         traces: [0, 1].map((ch) => ({ board: 1, ch, present: true, mode: "raw", x0_ns: 0, step_ns: 2, dt_ns: 0,
                                                       baseline: 8192, y: Array.from({ length: 3000 }, (_, k) => 8192 + (k % 7)) })) });
const query = (url) => Object.fromEntries(new URLSearchParams(url.split("?")[1] || ""));
const info = (combo) => findAll(combo.el, (n) => n.classList.contains("wave-sub"))[0].textContent;
const shown = () => made[made.length - 1].data;
"""


class CombinedPauseTests(PageCase):
    def test_e2_pause_keeps_the_event_shown(self):
        """E2: at Pause the Combined view asks once for the event it shows, in full (its reference's time tag), and
        keeps it: the y axis, a zoom and Reset zoom then work on that copy and ask the server nothing; Match within
        takes the newest event again (asked once, kept) and says so; Pause off: live again."""
        out = self.run_page(PAUSED + r"""
            globalThis.answer = (url) => { const q = query(url); asked.push(q); return reply(200, q.full ? FULL(q.ref ? Number(q.ref) : 9000) : SHOWN()); };
            const combo = combinedView(app, opts);
            combo.setActive(true);
            await sleep(100);
            const before = asked.length;
            paused = true;
            combo.load(true);                                       // what the wave panel's Pause does
            await sleep(100);
            const atPause = asked.slice(before).map((q) => [q.full, q.ref, q.y]);
            const pausedInfo = info(combo).includes("paused: the event kept at Pause, every sample");
            byText(combo.controls, "BUTTON", "ADC from baseline").fire("click");
            await sleep(50);
            const adc = shown()[1].slice(0, 2);
            const u = made[made.length - 1];
            u.opts.hooks.setSelect[0]({ select: { left: 10, width: 40 }, posToVal: (px) => px / 1000, setSelect() {} });  // 10 to 50 ns
            await sleep(50);
            const zoomed = shown()[1].length;
            byText(combo.controls, "BUTTON", "Reset zoom").fire("click");
            await sleep(50);
            const reset = shown()[1].length;
            const quiet = asked.length - before;                   // still the one request of Pause
            const win = findAll(combo.controls, (n) => n.getAttribute("aria-label") === "matching window (ns)")[0];
            win.value = "500";
            win.fire("change");
            await sleep(100);
            const renewed = asked.slice(before + quiet).map((q) => [q.full, q.ref, q.window]);
            const renewedInfo = info(combo).includes("paused: the newest event, taken again after the change");
            paused = false;
            combo.load(true);                                       // Pause off
            await sleep(100);
            const live = asked.slice(before + quiet + renewed.length).map((q) => [q.full, q.ref, q.y]);
            done({ atPause, pausedInfo, adc, zoomed, reset, quiet, renewed, renewedInfo, live, still: info(combo).includes("paused") });
        """, stubs={"plots.js": test_d7q8.STUBS["plots.js"]})
        self.assertEqual(out, {"atPause": [["1", "5000", "raw"]], "pausedInfo": True, "adc": [0, 6],
                               "zoomed": 21, "reset": 400, "quiet": 1,
                               "renewed": [["1", None, "500"]], "renewedInfo": True,
                               "live": [[None, None, "adc"]], "still": False, "errors": []})

    def test_e2_event_gone_takes_the_newest_and_says_so(self):
        """E2: when the event shown is no longer in the server's memory (a busy run), the server says so; the page
        keeps the newest event instead, and its info line says that."""
        out = self.run_page(PAUSED + r"""
            globalThis.answer = (url) => { const q = query(url); asked.push(q);
                                           return reply(200, !q.full ? SHOWN() : q.ref ? { gone: true, source: "live", ref_ttt: Number(q.ref) } : FULL(9000)); };
            const combo = combinedView(app, opts);
            combo.setActive(true);
            await sleep(100);
            const before = asked.length;
            paused = true;
            combo.load(true);
            await sleep(100);
            done({ asked: asked.slice(before).map((q) => [q.full, q.ref]), points: shown()[1].length,
                   said: info(combo).includes("paused: the event shown is no longer in the server's memory; the newest one is kept") });
        """, stubs={"plots.js": test_d7q8.STUBS["plots.js"]})
        self.assertEqual(out, {"asked": [["1", "5000"], ["1", None]], "points": 400, "said": True, "errors": []})

    def test_e2_pause_that_kept_nothing_says_so(self):
        """E2: when the server cannot give the event (here an error of its own), the page says why and lets Pause go
        (as E9), so the plot goes on live, and Pause can be pressed again."""
        out = self.run_page(PAUSED + r"""
            globalThis.answer = (url) => { const q = query(url); asked.push(q);
                                           return q.full ? reply(500, { error: "the records could not be read" })
                                                         : reply(200, SHOWN()); };
            const combo = combinedView(app, opts);
            combo.setActive(true);
            await sleep(100);
            paused = true;
            combo.load(true);
            await sleep(100);
            done({ toasts: toastTexts(), released, paused });
        """, stubs={"plots.js": test_d7q8.STUBS["plots.js"]})
        self.assertEqual(out, {"toasts": ["Pause could not keep the event (the records could not be read): the plot goes on live"],
                               "released": 1, "paused": False, "errors": []})


# the wave panel with a Combined view that notes what the panel tells it
COMBINED_STUB = r"""
export const MAX_TRACES = 16;
export function combinedView(app, opts) {
  globalThis.comb = { opts, loads: [] };
  return { el: document.createElement("div"), controls: document.createElement("div"), setActive() {}, sourceChanged() {},
           update() {}, restyle() {}, unmount() {}, load(force) { globalThis.comb.loads.push([force, opts.isPaused()]); } };
}
"""


class PanelPauseTests(PageCase):
    def test_e2_wave_panel_tells_the_combined_view(self):
        """E2: the wave panel's Pause tells the Combined view (it asks for its event at once), and the Combined view
        can let Pause go when it could keep nothing."""
        out = self.run_page(PANEL + r"""
            localStorage.setItem("xiaolab.wave.sel.1", "[0]");
            const app = { state: { run: RUN, config: { config: { boards: [CARD] } } } };
            globalThis.answer = () => reply(200, liveView([record(0)]));
            const panel = wavePanel(app);
            await sleep(100);
            const pause = byText(panel.controls, "BUTTON", "Pause");
            globalThis.comb.loads = [];
            pause.fire("click");
            const on = globalThis.comb.loads.splice(0);
            globalThis.comb.opts.release();
            done({ on, off: globalThis.comb.loads, pressed: pause.getAttribute("aria-pressed") });
        """, stubs={**test_d7q8.STUBS, "combined.js": COMBINED_STUB})
        self.assertEqual(out, {"on": [[True, True]], "off": [[True, False]], "pressed": "false", "errors": []})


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


class PauseAcrossViewsTests(PageCase):
    """The senior's reading of v1.0.146 (2126165): the Combined view's Pause across a switch to the Channels view."""

    def test_e2_old_event_not_kept_at_the_next_pause(self):
        """E2: Pause in Combined kept event A; while the Combined view was hidden (Channels shown), Pause off and on
        again did not reach it, so back in Combined it showed A as "the event kept at Pause" and asked nothing. Now
        Pause let go drops A also while the view is hidden; back in Combined the newest event is taken and said so.
        Pause kept all along keeps A over the switch."""
        out = self.run_page(PAUSED + r"""
            let newest = 5000;
            globalThis.answer = (url) => { const q = query(url); asked.push(q);
                return reply(200, q.full ? FULL(q.ref ? Number(q.ref) : newest) : { ...SHOWN(), ref_ttt: newest }); };
            const combo = combinedView(app, opts);
            combo.setActive(true);
            await sleep(100);
            paused = true; combo.load(true);          // Pause in Combined: keeps 5000
            await sleep(100);
            const kept = asked.slice(-1).map((q) => [q.full, q.ref]), n1 = asked.length;
            combo.setActive(false);                   // to Channels and back, Pause on all along: still 5000
            combo.setActive(true);
            await sleep(100);
            const stay = { asked: asked.length, info: info(combo) };
            combo.setActive(false);                   // to Channels
            paused = false; combo.load(true);         // Pause off there: goes on live
            await sleep(50);
            newest = 777000;                          // minutes later
            paused = true; combo.load(true);          // Pause again, still in Channels
            await sleep(50);
            const before = asked.length;
            combo.setActive(true);                    // back to Combined
            await sleep(100);
            done({ kept, stayAsked: stay.asked - n1, stayInfo: stay.info.includes("paused: the event kept at Pause, every sample"),
                   asked: asked.slice(before).map((q) => [q.full, q.ref]), info: info(combo) });
        """, stubs={"plots.js": test_d7q8.STUBS["plots.js"]})
        self.assertEqual((out["kept"], out["stayAsked"], out["stayInfo"], out["asked"]), ([["1", "5000"]], 0, True, [["1", None]]))
        self.assertIn("paused: the newest event, taken when this view was opened", out["info"])
        self.assertNotIn("the event kept at Pause", out["info"])
        self.assertEqual(out["errors"], [])

    def test_e2_combined_opened_at_pause_says_newest(self):
        """E2: the Combined view opened while Pause is on takes the newest event at that moment; its info line said
        "the event kept at Pause". Now it says what it is."""
        out = self.run_page(PAUSED + r"""
            globalThis.answer = (url) => { const q = query(url); asked.push(q); return reply(200, q.full ? FULL(q.ref ? Number(q.ref) : 9000) : SHOWN()); };
            const combo = combinedView(app, opts);
            paused = true; combo.load(true);          // Pause in Channels
            await sleep(50);
            combo.setActive(true);                    // Combined opened a minute later
            await sleep(100);
            done({ asked: asked.map((q) => [q.full, q.ref]), info: info(combo) });
        """, stubs={"plots.js": test_d7q8.STUBS["plots.js"]})
        self.assertEqual((out["asked"], out["errors"]), ([["1", None]], []))
        self.assertIn("paused: the newest event, taken when this view was opened", out["info"])
        self.assertNotIn("the event kept at Pause", out["info"])
