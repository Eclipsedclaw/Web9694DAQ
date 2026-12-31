"""One test for each item of the page group of the full check of 2026-12-30 (card D7Q6, report
/HDD/jiancheng/report/261230_web9694daq_check, section 2), each failing on the code before its fix. The names give
the report's item and the reviewer's finding (D4, D6, E1, E11, E12, E14).

The page's own scripts run in node (Node.js), with a small stand-in for the browser (FAKE_BROWSER below); without
node those tests are skipped."""

import json
import os
import shutil
import subprocess
import sys
import unittest

from tests.test_web import CHANGE, PASSWORD, STATIC, TMP, WebTestCase

NODE = shutil.which("node") or shutil.which("nodejs")

# Just enough of a browser for the page's modules (no layout, no style): elements, a document with #topbar, #main and
# #toasts, the address, the storage, a WebSocket the test drives and a fetch it answers (globalThis.answer). What the
# page did is kept in `seen`.
FAKE_BROWSER = r"""
const realSetTimeout = setTimeout;
export const seen = { requests: [], toasts: [], made: [], errors: [] };
globalThis.seen = seen;
process.on("unhandledRejection", (err) => { seen.errors.push(String(err)); });

class FakeNode {
  constructor() { this.childNodes = []; this.parentNode = null; this.listeners = {}; }
  get firstChild() { return this.childNodes[0] || null; }
  get children() { return this.childNodes.filter((c) => c instanceof FakeElement); }
  get childElementCount() { return this.children.length; }
  get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === globalThis.document; }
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
    this.scrollTop = this.scrollHeight = this.clientWidth = this.clientHeight = 0;
    this.offsetParent = null;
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
  get className() { return this.attributes.class || ""; }
  set className(v) { this.attributes.class = String(v); }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null; }
  removeAttribute(k) { delete this.attributes[k]; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  focus() {}
  scrollIntoView() {}
  getBoundingClientRect() { return { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 }; }
}
class FakeDocument extends FakeNode {
  constructor() {
    super();
    this.documentElement = this.appendChild(new FakeElement("html"));
    this.body = this.documentElement.appendChild(new FakeElement("body"));
    this.body.dataset.version = "9.9.9";
    this.title = "";
    this.activeElement = null;
    this.byId = {};
    for (const [tag, id] of [["header", "topbar"], ["main", "main"], ["div", "toasts"]]) {
      this.byId[id] = this.body.appendChild(new FakeElement(tag));
      this.byId[id].setAttribute("id", id);
    }
    const toasts = this.byId.toasts;
    toasts.appendChild = (c) => { seen.toasts.push(c.textContent); return FakeNode.prototype.appendChild.call(toasts, c); };
  }
  createElementNS(ns, tag) { return new FakeElement(tag); }
  createElement(tag) { return new FakeElement(tag); }
  createTextNode(text) { return new FakeText(text); }
  getElementById(id) { return this.byId[id] || null; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}
class FakeStorage {
  constructor() { this.items = new Map(); }
  getItem(k) { return this.items.has(k) ? this.items.get(k) : null; }
  setItem(k, v) { this.items.set(k, String(v)); }
  removeItem(k) { this.items.delete(k); }
}

export const sockets = [];
const windowListeners = {};
for (const [name, value] of Object.entries({                 // over node's own (fetch, maybe localStorage)
  window: globalThis, Node: FakeNode, document: new FakeDocument(), innerWidth: 1280, innerHeight: 800,
  addEventListener: (type, fn) => { (windowListeners[type] = windowListeners[type] || []).push(fn); },
  removeEventListener: (type, fn) => { windowListeners[type] = (windowListeners[type] || []).filter((f) => f !== fn); },
  dispatchEvent: (ev) => { for (const fn of windowListeners[ev.type] || []) fn(ev); return true; },
  location: { hash: "", protocol: "http:", host: "localhost:8765", reloads: 0, reload() { this.reloads += 1; } },
  history: { replaceState(state, title, url) { if (String(url).startsWith("#")) globalThis.location.hash = String(url); } },
  localStorage: new FakeStorage(), sessionStorage: new FakeStorage(),
  matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
  requestAnimationFrame: (fn) => realSetTimeout(() => fn(Date.now()), 0),
  ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
  WebSocket: class { constructor(url) { this.url = url; this.readyState = 0; sockets.push(this); } send() {} close() { this.readyState = 3; } },
  answer: () => reply(404, { error: "not here" }),
  fetch: (url, opts = {}) => { seen.requests.push(String(url)); return Promise.resolve(globalThis.answer(String(url), opts)); },
})) Object.defineProperty(globalThis, name, { value, writable: true, configurable: true });
globalThis.WebSocket.OPEN = 1;

export function fireWindow(type, ev = {}) { for (const fn of windowListeners[type] || []) fn({ type, preventDefault() {}, ...ev }); }
export function reply(status, data) {
  const text = JSON.stringify(data);
  return { ok: status >= 200 && status < 300, status, statusText: "", text: async () => text, json: async () => JSON.parse(text) };
}
// an answer that never comes (a stalled ssh tunnel), until the request is given up
export function stalled(opts) {
  return new Promise((ok, no) => {
    if (opts.signal) opts.signal.addEventListener("abort", () => no(new DOMException("The operation was aborted.", "AbortError")));
  });
}
export function sleep(ms) { return new Promise((ok) => realSetTimeout(ok, ms)); }
// the page's own waits, at most this long (the test's sleep() keeps the real time)
export function fastTimers(most) {
  globalThis.setTimeout = (fn, ms, ...args) => realSetTimeout(fn, Math.min(ms || 0, most), ...args);
}
export function done(result) { console.log("RESULT " + JSON.stringify(result)); process.exit(0); }
export function send(ws, message) { ws.onmessage({ data: JSON.stringify(message) }); }

export const ME = { user: null, role: "viewer", guests: true, version: "9.9.9", no_accounts: false,
                    can: { view: true, control: false, admin: false } };
export const STATE = { version: "9.9.9", run: null, sequence: null, memory: null, jobs: [], log: [] };
// app.js as the browser starts it: /api/me, the live connection, and its first message (hello)
export async function bootApp({ me = ME, state = STATE } = {}) {
  const other = globalThis.answer;
  globalThis.answer = (url, opts) => (url.startsWith("/api/me") ? reply(200, me) : other(url, opts));
  await import("./js/app.js");
  for (let i = 0; i < 200 && !sockets.length; i++) await sleep(10);
  const ws = sockets[0];
  ws.readyState = 1;
  send(ws, { type: "hello", me, state });
  return ws;
}
"""

# the pages, for tests of app.js: each notes that it was made
PAGE_STUBS = {f"pages/{p}.js": f'export function {p}Page() {{ globalThis.seen.made.push("{p}"); return {{}}; }}\n'
              for p in ("run", "config", "tools", "settings", "users")}


class PageScriptCase(unittest.TestCase):
    """Runs a script with the page's modules in node: a copy of static/js, some of them replaced by stubs."""

    def run_page(self, script, stubs=None):
        if not NODE:
            self.skipTest("needs node (Node.js) to run the page's scripts")
        work = os.path.abspath(os.path.join(TMP, "page_js", self.id().rsplit(".", 1)[-1]))
        shutil.rmtree(work, ignore_errors=True)
        shutil.copytree(STATIC / "js", os.path.join(work, "js"))
        files = {"package.json": '{"type": "module"}\n', "browser.js": FAKE_BROWSER, "main.js": script,
                 **{os.path.join("js", name): text for name, text in (stubs or {}).items()}}
        for name, text in files.items():
            with open(os.path.join(work, name), "w", encoding="utf-8") as f:
                f.write(text)
        p = subprocess.run([NODE, "main.js"], cwd=work, capture_output=True, text=True, timeout=60)
        found = [line[7:] for line in p.stdout.splitlines() if line.startswith("RESULT ")]
        self.assertTrue(found, f"no result (exit code {p.returncode}):\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}")
        return json.loads(found[-1])


class AnalysisJobLimitTests(WebTestCase):
    """2.2 (D4): anyone, guests too, could queue analysis jobs without end (2000 in 4 s), and every page then got the
    whole list."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.root_file = os.path.join(self.root, "data", "run00001.root")
        open(self.root_file, "wb").close()          # a job needs a .root file in a data folder, not its content
        scripts = os.path.join(self.root, "scripts")
        os.makedirs(scripts)
        with open(os.path.join(scripts, "analyze_baseline.py"), "w") as f:
            f.write("import time\ntime.sleep(60)\n")     # the first job runs as long as the test: the others wait
        s = self.station.settings
        s.scripts_dir, s.analysis_python, s.root_setup = scripts, sys.executable, ""

    async def asyncTearDown(self):
        tools = self.station.tools
        tools.queue.clear()                                     # the waiting jobs never start, the running one ends
        tools.stop_all()

        async def ended():
            return tools._running is None
        await self.wait(ended, 10, "the end of the job")
        await super().asyncTearDown()

    async def ask(self):
        return await self.client.post("/api/tools/run", json={"kind": "baseline", "path": self.root_file}, headers=CHANGE)

    async def running(self):
        return any(j["status"] == "running" for j in self.station.tools.jobs.values())

    async def test_d4_waiting_jobs_per_user_and_in_all(self):
        """The same limits as the ROOT conversions: at most 16 jobs of one user wait, and 64 in all."""
        from xiaolab_daq_gui.web import converter
        from xiaolab_daq_gui.web.tools import ToolError
        tools = self.station.tools
        statuses, refused = [], ""
        for _ in range(100):                                    # a guest asks for 100 jobs
            r = await self.ask()
            statuses.append(r.status)
            if r.status != 200:
                refused = (await r.json())["error"]
        self.assertEqual(len(tools.queue), converter.MAX_WAITING_PER_USER)
        self.assertEqual(statuses.count(200) + statuses.count(400), 100)
        self.assertIn("jobs waiting already", refused)
        for k in range(10):                                     # ten more users, 16 each
            for _ in range(converter.MAX_WAITING_PER_USER):
                try:
                    tools.submit("baseline", self.root_file, f"user{k}")
                except ToolError:
                    pass
        self.assertEqual(len(tools.queue), converter.MAX_WAITING)
        jobs = (await (await self.client.get("/api/tools/jobs")).json())["jobs"]
        self.assertLessEqual(len(jobs), converter.MAX_WAITING + 1)      # the page's list: these and the one running

    async def test_d4_list_stays_short(self):
        """Jobs asked for and cancelled while another one runs stayed in the list, which grew without end."""
        await self.ask()
        await self.wait(self.running, 30, "the first job running")
        for _ in range(100):
            job = await (await self.ask()).json()
            r = await self.client.post("/api/tools/cancel", json={"id": job["id"]}, headers=CHANGE)
            self.assertEqual(r.status, 200, await r.text())
        jobs = (await (await self.client.get("/api/tools/jobs")).json())["jobs"]
        self.assertLessEqual(len(jobs), 30)
        self.assertEqual(jobs[-1]["status"], "running")                # the job that runs stays in the list


class SignInWaitTests(WebTestCase):
    async def test_d6_right_password_after_the_wait(self):
        """2.3 (D6): the tries of a name were held one after the other, each for its wait, and a try while 3 waited
        was refused (429), the right password too: anyone on the computer (every page comes through the ssh tunnel
        as 127.0.0.1) could keep a name locked out. Now a try before the name's next allowed time is refused at once,
        and the right password signs in at the first try after it; still one password check of a name at a time."""
        import asyncio
        import time

        async def login(password):
            return await self.client.post("/api/login", json={"name": "oper1", "password": password}, headers=CHANGE)
        self.assertEqual((await login("wrong 1")).status, 401)
        tries = [asyncio.ensure_future(login(f"wrong {k}")) for k in (2, 3, 4)]         # at once

        async def answered():                       # a wrong password's answer comes when the next try is allowed
            return any(t.done() and t.result().status == 401 for t in tries)
        await self.wait(answered, 10, "the answer to a wrong password")
        t0 = time.monotonic()
        r = await login(PASSWORD)
        self.assertEqual(r.status, 200, await r.text())
        self.assertLess(time.monotonic() - t0, 3)       # at once, not after the wrong tries still held (6 s): halfway (F20)
        answers = [await t for t in tries]
        self.assertEqual(sorted(a.status for a in answers), [401, 429, 429])
        self.assertIn("try again in", (await next(a for a in answers if a.status == 429).json())["error"])
        failed = [a for a in self.station.activity_log if a["action"] == "failed sign-in"]
        self.assertEqual(len(failed), 2)                # the tries refused at once were not checked: no parallel guesses


class SkipLinkTests(PageScriptCase):
    def test_e11_reload_after_the_skip_link(self):
        """2.7 (E11): after the "Skip to the page" link the address ends in #main, and a reload (also a language
        change or a sign-in) showed no page: the router stopped for "main". Now #main means no page chosen: the page
        of before comes back and the address names it. The link itself still changes no page (P18)."""
        out = self.run_page("""
            import { bootApp, done, fireWindow, seen } from "./browser.js";
            localStorage.setItem("xiaolab.page", "config");          // the page shown before the reload
            location.hash = "#main";
            await bootApp();
            const reloaded = { made: [...seen.made], hash: location.hash };
            location.hash = "#main";                                  // the link, clicked on that page
            fireWindow("hashchange");
            done({ reloaded, link: { made: seen.made, hash: location.hash } });
        """, PAGE_STUBS)
        self.assertEqual(out["reloaded"], {"made": ["config"], "hash": "#config"})
        self.assertEqual(out["link"], {"made": ["config"], "hash": "#config"})


class ChineseTextsTests(PageScriptCase):
    def test_e12_chinese_that_does_not_come(self):
        """2.8 (E12): with Chinese chosen, zh.json was fetched without a time limit and without error handling: over
        a stalled tunnel, or with a bad answer, the start screen stayed with no message. Now the page starts in English
        after the time limit, with a short note; Chinese that comes is used as before."""
        for case in ("stalled", "error", "broken", "comes"):
            with self.subTest(case):
                out = self.run_page("""
                    import { ME, done, fastTimers, reply, seen, sleep, sockets, stalled } from "./browser.js";
                    localStorage.setItem("xiaolab.lang", "zh");
                    fastTimers(50);                                    // the page's time limits, shortened
                    globalThis.answer = (url, opts) => {
                      if (url.startsWith("/api/me")) return reply(200, ME);
                      if (CASE === "stalled") return stalled(opts);
                      if (CASE === "error") return reply(502, { error: "bad gateway" });
                      if (CASE === "comes") return reply(200, { "Run": "运行" });
                      return { ok: true, status: 200, json: async () => { throw new SyntaxError("Unexpected token <"); } };
                    };
                    const { t } = await import("./js/i18n.js");
                    await import("./js/app.js");
                    await sleep(500);
                    done({ requests: seen.requests.map((u) => u.split("?")[0]), lang: document.documentElement.getAttribute("lang"),
                           toasts: seen.toasts, sockets: sockets.length, errors: seen.errors, run: t("Run") });
                """.replace("CASE", json.dumps(case)), PAGE_STUBS)
                self.assertEqual(out["requests"], ["/static/i18n/zh.json", "/api/me"])
                self.assertEqual((out["sockets"], out["errors"]), (1, []))         # the page went on
                if case == "comes":
                    self.assertEqual((out["lang"], out["run"], out["toasts"]), ("zh-CN", "运行", []))
                else:
                    self.assertEqual((out["lang"], out["run"]), ("en", "Run"))       # in English, and says so
                    self.assertEqual(len(out["toasts"]), 1)
                    self.assertIn("the page is in English", out["toasts"][0])


class FileDialogTests(PageScriptCase):
    def test_e1_remembered_folder_gone(self):
        """2.9 (E1): the file dialog (Open file on the Run page, Overview, Timestamps, Data file) starts in the folder
        of last time; when the server refused it (gone after a purge or a move), the dialog showed only the error,
        every time. Now that folder is forgotten and the data folders are shown."""
        out = self.run_page("""
            import { done, reply, seen, sleep } from "./browser.js";
            const { chooseFile } = await import("./js/ui.js");
            localStorage.setItem("xiaolab.files.folder", "/data/old/raw");             // purged since
            const listing = { roots: [{ label: "raw data", path: "/data/raw" }], folder: "/data/raw", parent: null,
                              entries: [{ name: "run00001.dat", kind: "dat", size: 10, mtime: 1 }] };
            globalThis.answer = (url) => (url.includes("dir=") ? reply(403, { error: "/data/old/raw is not in a data folder" })
                                                                : reply(200, listing));
            chooseFile({ title: "Open" });
            await sleep(300);
            done({ requests: seen.requests, folder: localStorage.getItem("xiaolab.files.folder"), toasts: seen.toasts,
                   shown: document.body.textContent.includes("run00001.dat") });
        """)
        self.assertEqual(out["requests"], ["/api/files/list?dir=%2Fdata%2Fold%2Fraw", "/api/files/list"])
        self.assertEqual((out["folder"], out["shown"], out["toasts"]), ("/data/raw", True, []))


class RunPageBuildTests(PageScriptCase):
    # the parts of the Run page that start something: each notes when it starts and when it is stopped
    STUBS = {
        "wavepanel.js": """
            export function wavePanel() {
              const timer = setInterval(() => {}, 1000);               // the live panel's 1-s timer
              globalThis.seen.made.push("live panel");
              return { el: document.createElement("div"), controls: document.createElement("div"), showBoard: () => true,
                       board: () => 1, update() {}, restyle() {},
                       unmount() { clearInterval(timer); globalThis.seen.made.push("live panel stopped"); } };
            }
        """,
        "plots.js": """
            export class LinePlot {
              constructor() { globalThis.seen.made.push("plot"); }
              setPoints() {}
              restyle() {}
              destroy() { globalThis.seen.made.push("plot stopped"); }
            }
        """,
        "setupview.js": """
            export function setupView() {
              if (globalThis.breakSetup) throw new Error("the setup drawing broke");
              return { el: document.createElement("div"), render() {} };
            }
        """,
        "tools/rootconv.js": "export function busyText() { return ''; }\n",
    }

    def test_e14_failed_build_stops_its_timers(self):
        """2.10 (E14): the live panel starts its 1-s timer before the rest of the Run page is built; when a later
        part failed, nothing stopped it, and every reconnect (which builds the page again) added one more. Now what
        the build started is stopped when it fails, and the error still reaches the page."""
        out = self.run_page("""
            import { done, seen } from "./browser.js";
            const { runPage } = await import("./js/pages/run.js");
            const app = { me: { user: null }, can: () => false,
                          state: { run: null, sequence: null, stats: null, links: null, root: null, log: [],
                                   settings: { values: { convert_to_root: false, build_events: false, use_simulator: true } },
                                   config: { config: { global: { writeRawFile: false, trigmode: 1, daqruntime: 10 } },
                                             trig_modes: {}, window_samples: 0 } } };       // no boards: the summary fails
            const build = () => { seen.made.length = 0;
                                  try { runPage(document.getElementById("main"), app); return ["built"]; }
                                  catch (err) { return [err.constructor.name, ...seen.made]; } };
            globalThis.breakSetup = true;
            const early = build();                       // fails after the live panel started
            globalThis.breakSetup = false;
            const late = build();                        // fails after the plot too
            done({ early, late });
        """, self.STUBS)
        self.assertEqual(out["early"], ["Error", "live panel", "live panel stopped"])
        self.assertEqual(out["late"], ["TypeError", "live panel", "plot", "plot stopped", "live panel stopped"])


class JobListPageTests(PageScriptCase):
    def test_d4_page_keeps_a_short_job_list(self):
        """2.2 (D4), on the page: it kept every job it was told of, so the list of a page left open grew without end
        (and the Jobs tool drew all of them at every message). Now it keeps what the server keeps."""
        out = self.run_page("""
            import { bootApp, done, send } from "./browser.js";
            const ws = await bootApp();
            const job = (id, status) => ({ type: "job", job: { id, status, title: "a job", user: "guest", created: 0 } });
            send(ws, job(1, "running"));
            for (let id = 2; id <= 101; id++) { send(ws, job(id, "queued")); send(ws, job(id, "cancelled")); }
            const jobs = window.xiaolab.state.jobs;
            done({ n: jobs.length, newest: jobs[0].id, running: jobs.filter((j) => j.status === "running").map((j) => j.id) });
        """, PAGE_STUBS)
        self.assertEqual(out["n"], 30)
        self.assertEqual((out["newest"], out["running"]), (101, [1]))


# ---- the senior's check of v1.0.156 (reader 3, finding 3), 2026-12-31: her case A ----
SIGNIN_HEAD = """
import { ME, STATE, done, fastTimers, reply, seen, send, sleep, sockets } from "./browser.js";
fastTimers(20);
const OPER = { ...ME, user: "oper1", role: "operator", can: { view: true, control: true, admin: false } };
let me = ME, why = null;
globalThis.answer = (url) => url.startsWith("/api/me") ? reply(200, { ...me, live_refused: why })
                                                       : reply(404, { error: "not here" });
async function nth(n) { for (let i = 0; i < 100 && sockets.length < n; i++) await sleep(10); return sockets[n - 1]; }
"""


class SignInBeforeFirstHelloTests(PageScriptCase):
    def test_guest_page_waiting_then_signed_in_elsewhere(self):
        """A guest page never let in (guests full); the person signs in in another tab of the same browser. v1.0.156
        drew the top bar in reconnect() before the first hello, when there is no state yet: renderTop() threw,
        connect() was never reached, and the page stayed refused until it was loaded again. Now the top bar waits for
        the first hello (start() draws it): the page connects again and is made."""
        out = self.run_page(SIGNIN_HEAD + """
            why = { kind: "guests", most: 16 };
            await import("./js/app.js");
            (await nth(1)).onclose();                 // refused: guests are full
            (await nth(2)).onclose();                 // refused again
            me = OPER; why = null;                    // signed in, in another tab: an operator is never refused
            const third = await nth(3);
            if (third) {
              third.readyState = 1;
              send(third, { type: "hello", me: OPER, state: STATE });
              await sleep(50);
            }
            done({ sockets: sockets.length, errors: seen.errors, made: seen.made });
        """, PAGE_STUBS)
        self.assertEqual(out["errors"], [])
        self.assertGreaterEqual(out["sockets"], 3, "the page has stopped connecting")
        self.assertEqual(out["made"], ["run"])
