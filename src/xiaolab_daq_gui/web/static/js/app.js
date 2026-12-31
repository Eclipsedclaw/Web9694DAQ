// The page: one connection to the server's live events, the state they keep up to date, the top bar,
// signing in and out, and the pages (#run, #config, ...).
import { get, post } from "./api.js";
import { loadLanguage, T, t } from "./i18n.js";
import { append, chip, clear, dialog, fail, fmtDuration, h, icon, roleChip, store, toast } from "./ui.js";
import { configPage } from "./pages/config.js";
import { runPage } from "./pages/run.js";
import { settingsPage } from "./pages/settings.js";
import { toolsPage } from "./pages/tools.js";
import { usersPage } from "./pages/users.js";

const PAGES = [
  { id: "run", title: T("Run"), icon: "run", make: runPage },
  { id: "config", title: T("Configuration"), icon: "sliders", make: configPage },
  { id: "tools", title: T("Tools"), icon: "tool", make: toolsPage },
  { id: "settings", title: T("Settings"), icon: "gear", make: settingsPage },
  { id: "users", title: T("Users"), icon: "users", make: usersPage, admin: true },
];
export const PHASES = { starting: T("Starting"), configuring: T("Configuring the boards"),
                        waiting: T("Waiting for the first trigger"), running: T("Running"), stopping: T("Stopping"),
                        ending: T("Reading the last data"),     // testDAQ has ended; the server reads its last data (C10)
                        finished: T("Finished"), failed: T("Failed") };

// ---- the shared state ----
export const app = {
  me: null, state: null, connected: false, page: null, pageId: null,
  can(what) { return Boolean(this.me && this.me.can && this.me.can[what]); },
  phaseText(run) {
    if (!run) return t("Idle");
    if (run.active) return t(PHASES[run.phase] || run.phase);
    return t("Idle");
  },
  // the edits a page still holds back (the Configuration page sends them 400 ms after the last key) go to the
  // server now
  flush() {
    try { return Promise.resolve(this.page && this.page.flush ? this.page.flush() : null); } catch (err) { return Promise.resolve(); }
  },
  // a reload (language, signing in or out, a new version of the server) after the page's edits have gone; waits
  // at most 5 s for them
  async reload() {
    await Promise.race([this.flush().catch(() => {}), new Promise((ok) => setTimeout(ok, 5000))]);
    location.reload();
  },
};

// ---- the page's own version ----
// The page's code is the version its HTML came with. A server updated while the page was open (sudo ./build.sh
// restarts it) is met again by the old code, which lacks what is new: the page loads again, its edits sent first.
// Once for each version, so that a cache in between cannot make it load again and again: the top bar then shows both.
const PAGE_VERSION = document.body.dataset.version || "";
const RELOADED = "xiaolab.reloadedFor";         // sessionStorage: the server's version the page was loaded again for

function reloadedFor(value) {                   // read it (no value), keep one (a version) or forget it (null)
  try {
    if (value === undefined) return sessionStorage.getItem(RELOADED);
    if (value === null) sessionStorage.removeItem(RELOADED); else sessionStorage.setItem(RELOADED, value);
    return value;
  } catch (e) { return undefined; }             // storage off: no reload, which could not be counted
}

function outdated(version) {                    // true: the page is being loaded again
  const tried = reloadedFor();
  if (!version || !PAGE_VERSION || version === PAGE_VERSION) {
    if (tried && tried === version) {
      reloadedFor(null);
      toast(t("The server was updated to v{v}: the page was loaded again with it", { v: version }), "ok");
    }
    return false;
  }
  if (tried === version || reloadedFor(version) !== version) {
    toast(t("This page is v{p}, the server v{v}: load the page again (Ctrl+Shift+R)", { p: PAGE_VERSION, v: version }), "error");
    return false;
  }
  toast(t("The server was updated to v{v}: loading the page again", { v: version }));
  app.reload();
  return true;
}

function applyMessage(msg) {
  const s = app.state;
  switch (msg.type) {
    case "hello":
      app.me = msg.me;
      app.state = msg.state;
      if (app.state.run) app.state.run._at = Date.now() / 1000;
      if (app.state.sequence) app.state.sequence._at = Date.now() / 1000;
      return;
    case "run": {
      const old = s.run;
      const series = old && old.active && msg.run.active && old.run_dir === msg.run.run_dir ? old.bandwidth_series || [] : [];
      const p = msg.run.bandwidth_point;
      if (msg.run.active) {
        if (p && (!series.length || p[0] > series[series.length - 1][0])) series.push(p);
        msg.run.bandwidth_series = series;
      }
      s.run = msg.run;
      s.run._at = Date.now() / 1000;      // when it came: the server's "now" plus the time since (P12)
      return;
    }
    case "log":
      s.log.push(...msg.lines);
      if (s.log.length > 20000) s.log.splice(0, s.log.length - 20000);
      return;
    case "log_reset": s.log = []; return;
    case "stats": s.stats = msg.stats; return;
    case "config": s.config = msg.config; return;
    case "settings": s.settings = msg.settings; return;
    case "roots": s.roots = msg.roots; return;
    case "links": s.links = msg.links; return;
    case "root": s.root = msg.root; return;
    case "memory": s.memory = msg.memory; return;
    case "sequence": s.sequence = msg.sequence; if (s.sequence) s.sequence._at = Date.now() / 1000; return;
    case "job": {
      const i = s.jobs.findIndex((j) => j.id === msg.job.id);
      if (i >= 0) s.jobs[i] = msg.job; else s.jobs.unshift(msg.job);
      // as on the server: the newest 30 and every job not ended (2.2, D4: a page kept every job it was told of)
      for (let k = s.jobs.length - 1; k >= 0 && s.jobs.length > 30; k--) {
        if (!["queued", "running", "cancelling"].includes(s.jobs[k].status)) s.jobs.splice(k, 1);
      }
      return;
    }
    default:
  }
}

// ---- the live connection ----
// The server sends something at least every 5 s (the memory figures): a connection silent for QUIET_MS is dead (a
// laptop that slept, an ssh tunnel that hangs) and is closed, so that the page connects again (P4: it stayed "Live").
const QUIET_MS = 15000;
let socket = null, retry = 0, firstHello = true, lastMessage = Date.now();
setInterval(() => {
  if (socket && socket.readyState === WebSocket.OPEN && Date.now() - lastMessage > QUIET_MS) socket.close();
}, 5000);

function connect() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/events`);
  socket = ws;
  lastMessage = Date.now();
  ws.onmessage = (ev) => {
    lastMessage = Date.now();
    const msg = JSON.parse(ev.data);
    const who = madeFor ?? (app.me && `${app.me.user}|${app.me.role}`);     // signed in as, before this message
    applyMessage(msg);
    if (msg.type === "hello") {
      retry = 0;
      madeFor = null;
      setConnected(true);
      if (outdated(msg.state.version)) return;
      if (firstHello) { firstHello = false; start(); }
      else if (app.page && who === `${app.me.user}|${app.me.role}`) { renderTop(); resync(); }
      else { renderTop(); route(true); }         // another user or role: the page is made for it
      return;
    }
    if (msg.type === "root_done") notifyRoot(msg.result);
    updateTop(msg.type);
    if (app.page && app.page.update) app.page.update(msg.type, msg);
  };
  ws.onclose = () => {
    if (socket !== ws) return;
    setConnected(false);
    const wait = Math.min(15000, 500 * 2 ** retry++);
    setTimeout(reconnect, wait);
  };
}

// The whole state again (a connection made again after a stall, or a page that fell behind the server's messages):
// the page shown is told all of it as the messages it follows, so that it keeps what it holds, such as Pause, a zoom,
// the Measure range or a file's trigger (E3: it was made anew, and all of these were lost). The log: its newest 3000
// lines, as a page made anew shows; "root_done": a conversion may have ended meanwhile (no toast for it here).
function resync() {
  const s = app.state;
  for (const msg of [{ type: "log_reset" }, { type: "log", lines: (s.log || []).slice(-3000) }, { type: "run", run: s.run },
                     { type: "stats", stats: s.stats }, { type: "config", config: s.config },
                     { type: "settings", settings: s.settings }, { type: "links", links: s.links }, { type: "root", root: s.root },
                     { type: "root_done" }, { type: "memory", memory: s.memory }, { type: "roots", roots: s.roots },
                     { type: "sequence", sequence: s.sequence }, { type: "job" }]) {
    updateTop(msg.type);
    if (app.page && app.page.update) app.page.update(msg.type, msg);
  }
}

// Before connecting again: may this browser still look in? (P5: with guests off, a page whose sign-in ended tried
// for ever and never offered the sign-in.) A server that does not answer: try again later.
let madeFor = null;     // the sign-in the page was made for, once reconnect() shows another one (reader 3, finding 3)
async function reconnect() {
  let me;
  try { me = await get("/api/me"); } catch (err) { connect(); return; }
  if (!me.role) { location.reload(); return; }      // the page loads again and shows the sign-in
  if (app.me && (me.user !== app.me.user || me.role !== app.me.role)) {
    // the sign-in ended (or changed) while the page could not connect, e.g. refused as one guest page too many: the
    // top bar showed the old name and no Sign in. It shows the new one now; the page is made for it at the next hello.
    madeFor = madeFor ?? `${app.me.user}|${app.me.role}`;
    app.me = me;
    // before the first hello there is no state and no top bar yet (start() draws it): renderTop() threw there, and the
    // page never connected again (the senior's check of v1.0.156)
    if (app.state) renderTop();
  }
  liveRefused(me.live_refused, !me.user);
  connect();
}

// The server refuses a live connection when too many pages of viewers or guests are open (D8; never an operator's or
// an admin's); the browser then says only that the connection closed, so the reason comes with /api/me. A page not
// started yet showed its start picture for ever (D8-1): the reason is shown there, and once as a toast; the page
// goes on trying, and starts when it gets in.
const REFUSED = {
  name: T("This page cannot connect: this name already has {n} pages open, the most allowed. Close one of them and this page connects by itself."),
  guests: T("This page cannot connect: guests already have {n} pages open, the most allowed. Close one of them or sign in, and this page connects by itself."),
  all: T("This page cannot connect: {n} pages are open on this server, the most allowed. When one is closed, this page connects by itself."),
};
let refusedShown = "";
function liveRefused(why, guest) {
  if (!why || !REFUSED[why.kind]) { refusedShown = ""; return; }
  const text = t(REFUSED[why.kind], { n: why.most });
  if (firstHello) {
    clear(document.getElementById("main"),
          h("div.notice.error", icon("alert"), h("div", text),
            guest ? h("button.btn", { type: "button", onclick: () => signIn() }, icon("user"), t("Sign in")) : null));
  }
  if (refusedShown !== text) { refusedShown = text; toast(text, "error"); }
}

function setConnected(on) {
  app.connected = on;
  const dot = document.querySelector(".conn");
  if (dot) {
    dot.classList.toggle("live", on);
    dot.classList.toggle("lost", !on);
    dot.title = on ? t("Live: connected to the server") : t("Connection lost: trying again");
  }
}

function notifyRoot(r) {
  if (!r) return;
  const name = (r.root || r.dat).split("/").pop();
  if (r.kind === "build") {
    if (r.status === "ok") toast(t("Events ready: {name}", { name }), "ok");
    else if (r.status !== "cancelled") toast(t("Building the events of {name}: {status}", { name, status: t(r.status) }), "error");
  } else if (r.status === "ok") toast(t("ROOT file ready: {name}", { name }), "ok");
  else if (r.status !== "cancelled") toast(t("ROOT conversion of {name}: {status}", { name, status: t(r.status) }), "error");
}

// ---- the top bar ----
function renderTop() {
  const top = document.getElementById("topbar");
  const version = PAGE_VERSION || app.state.version, server = app.state.version;     // the code running here
  const other = Boolean(server) && server !== version;
  const nav = h("nav.nav", { "aria-label": t("Pages") });
  for (const p of PAGES) {
    if (p.admin && !app.can("admin")) continue;
    nav.appendChild(h("a", { href: `#${p.id}`, dataset: { page: p.id }, class: app.pageId === p.id ? "active" : "",
                             title: t(p.title), "aria-label": t(p.title) }, icon(p.icon), h("span.lbl", t(p.title))));
  }
  const lang = h("select.input.lang-select", { "aria-label": t("Language"), style: "width:auto;height:30px",
                                    onchange: () => { store("lang", lang.value); app.reload(); } },
                 h("option", { value: "en", selected: (store("lang") || "en") === "en" }, "English"),
                 h("option", { value: "zh", selected: store("lang") === "zh" }, "中文"));
  const dark = document.documentElement.getAttribute("data-theme") === "dark" ||
               (!document.documentElement.getAttribute("data-theme") && matchMedia("(prefers-color-scheme: dark)").matches);
  const themeBtn = h("button.btn.btn-ghost.btn-icon", { type: "button", title: dark ? t("Light theme") : t("Dark theme"),
                                                         "aria-label": dark ? t("Light theme") : t("Dark theme"),
                                                         onclick: () => setTheme(dark ? "light" : "dark") },
                     icon(dark ? "sun" : "moon"));
  clear(top,
        h("a.brand", { href: "#run" }, h("span.brand-mark", icon("logo")), h("span.brand-name", "XIAOLAB DAQ"),
          h("span.brand-version", other ? { title: t("This page is v{p}, the server v{v}: load the page again (Ctrl+Shift+R)", { p: version, v: server }) } : {},
            other ? `v${version} → v${server}` : `v${version}`)),
        nav,
        h("div.topbar-right",
          h("a.status-pill", { href: "#run", id: "status-pill" }, h("span.conn"), h("span.txt", "")),
          h("span.mem", { id: "mem" }), lang, themeBtn, accountButton()));
  setConnected(app.connected);
  updateTop("run");
  updateTop("memory");
}

function updateTop(type) {
  if (type === "run" || type === "hello") {
    const pill = document.getElementById("status-pill");
    if (!pill) return;
    const r = app.state.run;
    let text = t("Idle"), cls = "";
    if (r && r.active) {
      text = `${app.phaseText(r)} · ${fmtDuration(r.t)} / ${fmtDuration(r.runtime)}`;
      cls = r.phase === "running" ? "running" : "busy";
    } else if (r && r.last && r.last.phase === "failed") {
      text = t("Last run failed");
      cls = "failed";
    }
    pill.className = `status-pill ${cls}`;
    pill.querySelector(".txt").textContent = text;
    pill.title = text;
  }
  if (type === "memory" || type === "hello") {
    const el = document.getElementById("mem");
    const m = app.state.memory;
    if (el && m) {
      el.textContent = t("Memory {p}%", { p: Math.round(m.used_percent) });
      el.title = t("Memory of the server in use · {g} GiB free", { g: m.available_gib.toFixed(1) });
      el.classList.toggle("high", m.used_percent >= 85);
    }
  }
}

function setTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  store("theme", theme);
  renderTop();
  if (app.page && app.page.restyle) app.page.restyle();
}

function accountButton() {
  const me = app.me;
  if (!me.user) {
    return h("button.btn.btn-sm", { type: "button", onclick: () => signIn() }, icon("user"), t("Sign in"));
  }
  const wrap = h("div.relative");
  const btn = h("button.btn.btn-sm", { type: "button", "aria-haspopup": "menu", onclick: (e) => { e.stopPropagation(); toggle(); } },
                icon("user"), h("span.acct-name", me.user), roleChip(me.role));
  let menu = null;
  function toggle() {
    if (menu) { menu.remove(); menu = null; return; }
    menu = h("div.menu", { role: "menu" },
             h("div.who", h("div", t("Signed in as {name}", { name: me.user })), h("div.row", { style: "margin-top:6px" }, roleChip(me.role))),
             h("button", { type: "button", role: "menuitem", onclick: () => { toggle(); changePassword(); } }, icon("key"), t("Change password")),
             h("button", { type: "button", role: "menuitem", onclick: () => signOut() }, icon("logout"), t("Sign out")));
    wrap.appendChild(menu);
    setTimeout(() => document.addEventListener("click", function off(e) {
      if (menu && menu.contains(e.target)) return;      // a click in the menu: it stays, and so does this (P17)
      if (menu) { menu.remove(); menu = null; }
      document.removeEventListener("click", off);
    }), 0);
  }
  append(wrap, [btn]);
  return wrap;
}

export async function signIn(required = false) {
  const name = h("input.input", { autocomplete: "username", name: "username", "aria-label": t("User name") });
  const password = h("input.input", { type: "password", autocomplete: "current-password", name: "password", "aria-label": t("Password") });
  const body = h("form.stack", { onsubmit: (e) => e.preventDefault() },
                 h("div.field", h("label", t("User name")), name), h("div.field", h("label", t("Password")), password),
                 app.me && app.me.no_accounts ? h("div.notice.info", icon("info"),
                   t("No accounts yet: an admin makes the first one on the server with  xiaolab-daq-web user add NAME --role admin")) : null);
  password.addEventListener("keydown", (e) => { if (e.key === "Enter") submit.click(); });
  let submit;
  const done = dialog({
    title: t("Sign in to XIAOLAB DAQ"), body,
    actions: [...(required ? [] : [{ label: t("Cancel"), value: null }]),
              { label: t("Sign in"), kind: "primary", icon: "user",
                run: async () => { await post("/api/login", { name: name.value, password: password.value }); return true; } }],
    onOpen: (m) => { submit = m.querySelector(".btn-primary"); },
  });
  if (await done) app.reload();
}

async function signOut() {
  await Promise.race([app.flush().catch(() => {}), new Promise((ok) => setTimeout(ok, 5000))]);   // pending edits first
  try { await post("/api/logout"); } catch (err) { /* signed out anyway */ }
  location.reload();
}

async function changePassword() {
  const old = h("input.input", { type: "password", autocomplete: "current-password" });
  const neu = h("input.input", { type: "password", autocomplete: "new-password" });
  const again = h("input.input", { type: "password", autocomplete: "new-password" });
  const ok = await dialog({
    title: t("Change password"),
    body: h("form.stack", { onsubmit: (e) => e.preventDefault() }, h("div.field", h("label", t("Present password")), old),
            h("div.field", h("label", t("New password (at least 8 characters)")), neu),
            h("div.field", h("label", t("New password again")), again)),
    actions: [{ label: t("Cancel"), value: null },
              { label: t("Change password"), kind: "primary", run: async () => {
                if (neu.value !== again.value) throw new Error(t("The two new passwords differ"));
                await post("/api/password", { old: old.value, new: neu.value });
                return true;
              } }],
  });
  if (ok) toast(t("Password changed; other browsers were signed out"), "ok");
}

// ---- pages ----
const MOVED = { waveforms: "run", overview: "tools" };     // pages that became parts of others (v1.0.2, v1.0.5)

function route(force = false) {
  // "#main" is the "Skip to the page" link's: no page chosen, so the page shown stays (P18), and after a reload the
  // page of before comes back (2.7, E11: the router stopped for it, and no page was shown)
  const asked = (location.hash || "").slice(1);
  let id = (asked === "main" ? app.pageId : asked) || store("page") || "run";
  if (id === "overview") store("tools.open.overview", "1");    // the Overview is the first tool now
  id = MOVED[id] || id;
  const def = PAGES.find((p) => p.id === id && (!p.admin || app.can("admin"))) || PAGES[0];
  id = def.id;
  if (location.hash && location.hash.slice(1) !== id) history.replaceState(null, "", `#${id}`);   // e.g. the old #waveforms
  if (!force && app.pageId === id) return;
  if (app.page && app.page.unmount) app.page.unmount();
  app.pageId = id;
  store("page", id);
  document.querySelectorAll(".nav a").forEach((a) => a.classList.toggle("active", a.dataset.page === id));
  const main = document.getElementById("main");
  main.replaceChildren();
  document.title = `${t(def.title)} · XIAOLAB DAQ`;
  try {
    app.page = def.make(main, app);
  } catch (err) {
    console.error(err);
    app.page = null;
    main.appendChild(h("div.notice.error", icon("alert"), String(err)));
  }
}

function start() {
  renderTop();
  route(true);
  window.addEventListener("hashchange", () => route());
}

async function boot() {
  if (!(await loadLanguage(store("lang") || "en"))) {         // Chinese chosen, but its texts did not come (2.8, E12)
    toast(t("Chinese (中文) could not be loaded: the page is in English for now. Load the page again to retry."), "error");
  }
  let me;
  try {
    me = await get("/api/me");
  } catch (err) {
    clear(document.getElementById("main"), h("div.notice.error", icon("alert"), err.message));
    return;
  }
  app.me = me;
  if (!me.role) {                 // no guests on this server: signing in comes first
    document.getElementById("topbar").appendChild(h("a.brand", h("span.brand-mark", icon("logo")),
                                                    h("span.brand-name", "XIAOLAB DAQ")));
    clear(document.getElementById("main"),
          h("div.signin-page.card", h("div.card-head", h("h1.card-title", t("Sign in to XIAOLAB DAQ"))),
            h("div.card-body.stack", h("p.text2", { style: "margin:0" }, t("This server lets only signed-in users in.")),
              h("button.btn.btn-primary", { type: "button", onclick: () => signIn(true) }, icon("user"), t("Sign in")))));
    signIn(true);
    return;
  }
  connect();
}

// the tab is closed or loaded again: the edits that wait go (keepalive), and unsent ones are asked about (P7)
window.addEventListener("pagehide", () => { if (app.page && app.page.leave) app.page.leave(); });
window.addEventListener("beforeunload", (e) => {
  if (app.page && app.page.pending && app.page.pending()) { e.preventDefault(); e.returnValue = ""; }
});

window.xiaolab = app;     // for the console and the tests
window.xiaolabSignIn = () => signIn();
boot();
