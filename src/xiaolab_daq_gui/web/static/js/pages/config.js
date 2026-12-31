// Configuration page: every setting of testdaq.conf with its range, for the global part and each board.
// Operators edit (the server keeps the configuration of the next run, and every page sees the edits);
// viewers see the same form, read-only. The check list stays in view below the divider.
import { get, post, put } from "../api.js";
import { T, t } from "../i18n.js";
import { CONF_FILES, basename, chip, choosePath, clear, confirmDialog, dialog, fail, fmtInt, fmtNum, h, icon, segmented, setText, splitter,
         store, toast, toggle } from "../ui.js";
import { viewerNotice } from "./run.js";

const NUMBERS = [["pulse_pre", "pulse_pre"], ["pulse_post", "pulse_post"], ["trig_pre", "trig_pre"], ["trig_post", "trig_post"],
                 ["daqruntime", T("run time")]];

// what each trigger mode and start mode does (testdaq.conf's comments, the README of ad9694daqtrigchain, testDAQ.cpp)
const MODE_TEXT = {
  0: T("Each channel records on its own when its signal crosses its threshold (see Boards below); a channel without pulses records nothing. A record keeps 2 × pulse_pre samples before the crossing and 2 × pulse_post after the pulse is back below the threshold, so a longer pulse gives a longer record."),
  1: T("A pulse on the master board's TRIG1 (upper LEMO) triggers every board: each board passes it on from its TRIG2 to the next board's TRIG1. Every channel read out records pulse_pre and pulse_post around it; trig_pre adds time before it (start with trig_pre = 1, then adjust pulse_pre and pulse_post). Thresholds are not used."),
  2: T("A pulse on the master board's TRIG1 (upper LEMO) opens a window from trig_pre before it to trig_post after it; in that window the pulses that cross each channel's threshold are read out (zero suppression)."),
  3: T("testDAQ triggers every board itself, about once a second; every channel read out records 2 × pulse_pre + 2 × pulse_post + 2 samples. For baseline and noise runs: no external pulse, and thresholds are not used."),
};
const CTRL_TEXT = {
  0: T("Each board starts when testDAQ starts it: no common start, so the trigger times of different boards do not line up. For one board, or tests."),
  3: T("All boards start together on the first trigger, so their trigger times match. testDAQ waits for it at most 10 s; if not every board has started by then, it stops and the run has no data."),
};

// ---- this page's edits onto someone else's (a 409 conflict): what changed here since `base`, field by field ----
function clone(x) { return JSON.parse(JSON.stringify(x)); }

function same(a, b) {                       // deep equality of JSON values, whatever the order of the keys
  if (a === b) return true;
  if (typeof a !== "object" || typeof b !== "object" || a === null || b === null || Array.isArray(a) !== Array.isArray(b)) return false;
  const ka = Object.keys(a);
  return ka.length === Object.keys(b).length && ka.every((k) => Object.prototype.hasOwnProperty.call(b, k) && same(a[k], b[k]));
}

const plain = (x) => x !== null && typeof x === "object" && !Array.isArray(x);

export const BOARDS_CLASH = T("Someone else added, removed or moved boards while you did too: your edit could not be applied. The configuration shown is theirs now: make your change again.");

export function mergeInto(target, base, mine) {    // the fields of `mine` that differ from `base`, onto `target`
  for (const k of Object.keys(mine)) {
    const a = mine[k], b = base ? base[k] : undefined;
    if (same(a, b)) continue;
    if ((k === "channelenable" || k === "pulsePolarity") && Number.isInteger(a) && Number.isInteger(b) && Number.isInteger(target[k])) {
      const changed = a ^ b;                  // the channels changed here, bit by bit (P9: the whole mask won)
      target[k] = (target[k] & ~changed) | (a & changed);
      continue;
    }
    if (plain(a) && plain(b) && plain(target[k])) mergeInto(target[k], b, a);
    else if (Array.isArray(a) && Array.isArray(b) && Array.isArray(target[k]) && a.length === b.length && a.length === target[k].length) {
      for (let c = 0; c < a.length; c++) if (!same(a[c], b[c])) target[k][c] = clone(a[c]);     // thresholds: each channel
    } else target[k] = clone(a);
  }
}

// boards by place when this page kept them in place (the same brdIDs in the same order); when boards were added,
// removed or moved here (or a brdID changed): this page's list, with every board it did not change as the server
// has it now (found by brdID); null when the server's list changed that way too: the two cannot be put together, and
// this page's list would drop the other's added, removed or moved boards (B7)
export function mergeBoards(target, base, mine) {
  if (mine.length === base.length && mine.every((mb, i) => mb.brdID === base[i].brdID)) {
    mine.forEach((mb, i) => {
      const bb = base[i];
      if (same(mb, bb)) return;
      const tb = target[i] && target[i].brdID === bb.brdID ? target[i] : target.find((x) => x.brdID === bb.brdID);
      if (tb) mergeInto(tb, bb, mb);
    });
    return target;
  }
  if (target.map((x) => x.brdID).join(",") !== base.map((x) => x.brdID).join(",")) return null;
  return mine.map((mb) => {
    const bb = base.find((x) => x.brdID === mb.brdID), tb = target.find((x) => x.brdID === mb.brdID);
    return bb && tb && same(mb, bb) ? tb : clone(mb);
  });
}

function fmtDuration(ns) {              // at most 4 digits: 4 µs, 102.4 µs, 67.11 ms
  if (ns < 1000) return `${Math.round(ns)} ns`;
  const [v, u] = ns < 1e6 ? [ns / 1e3, "µs"] : ns < 1e9 ? [ns / 1e6, "ms"] : [ns / 1e9, "s"];
  return `${Number(v.toPrecision(4))} ${u}`;
}

function fmtSeconds(sec) {
  if (sec < 60) return `${sec} s`;
  if (sec < 3600) return `${Math.floor(sec / 60)} min ${sec % 60} s`;
  return `${Math.floor(sec / 3600)} h ${Math.floor((sec % 3600) / 60)} min`;
}

export function configPage(root, app) {
  const can = app.can("control");
  const page = h("div.page.fit");
  root.appendChild(page);
  const path = h("span.sub.mono.small.break"), dirty = h("span");
  page.appendChild(h("div.page-head", h("h1", t("Configuration")), path, dirty));
  const notice = viewerNotice(app, t("You are watching: the configuration is read-only. Operators edit it."));
  if (notice) page.appendChild(notice);
  // what needs a look in the configuration loaded (1.4, 2.1): notes under the title; no box (and no gap) when all is well
  const warnings = h("div", { style: "display:contents" });
  page.appendChild(warnings);
  page.appendChild(h("div.toolbar",
    h("button.btn.btn-sm", { type: "button", disabled: !can, onclick: openFile }, icon("folder"), t("Open…")),
    h("button.btn.btn-sm.btn-primary", { type: "button", disabled: !can, onclick: () => save(null) }, icon("download"), t("Save")),
    h("button.btn.btn-sm", { type: "button", disabled: !can, onclick: saveAs }, t("Save as…")),
    h("button.btn.btn-sm", { type: "button", disabled: !can, onclick: reload }, icon("reset"), t("Reload from file")),
    h("span.spacer"), h("span.hint", t("Changes are kept on the server for the next run; Save writes them into the file."))));
  // a run sequence going takes this note for each of its later runs, but not these settings (the user's choice in card
  // D7Q6: the note on this page, as before; finding 1.14): said here, under Open… and above the note, while one goes
  const seqNotice = h("div.notice.warn", icon("alert"), t("A run sequence is going: each of its later runs takes the note shown here as it starts, with the settings the sequence started with. Opening another configuration (Open…) or editing this note changes the note of those runs too."));
  const showSeq = () => seqNotice.classList.toggle("hidden", !(app.state.sequence && app.state.sequence.state === "running"));
  showSeq();
  page.appendChild(seqNotice);

  const form = h("div.stack", { style: "padding-right:4px" });
  const top = h("div", { style: "overflow:auto;flex:1 1 auto;min-height:0" }, form);
  const problemsBox = h("ul.problems");
  const checkCard = h("div.card.fill", h("div.card-head", h("h2.card-title", t("Check"))),
                      h("div.card-body.scroll", problemsBox));
  page.appendChild(splitter(top, checkCard, { key: "config.check", vertical: true, initial: 0.78 }));

  let model = clone(app.state.config.config);    // what the form shows and edits
  let base = clone(model);                        // the server's copy the edits started from
  let version = app.state.config.version;         // its version
  let timer = null;                               // an edit waiting to go (400 ms after the last)

  // ---- the note of the next runs: kept with the configuration (in its file) and with every run started from now on
  // (next to its data); the run going keeps its own, edited on the Run page (D1Q11) ----
  let noteTimer = null;
  const noteInput = h("textarea.input.note-input", { rows: "3", maxlength: "4000", disabled: !can, "aria-label": t("Note"),
                      placeholder: can ? t("What these runs are about: the source and where it is, high voltage, cables, what is being tested…") : "",
                      oninput: () => { clearTimeout(noteTimer); noteTimer = setTimeout(() => sendNote().catch(notify), 600); } });
  noteInput.value = app.state.config.note || "";
  top.insertBefore(h("div.card", { style: "margin-bottom:12px" },
    h("div.card-head", h("h2.card-title", t("Note")),
      h("span.card-sub", t("The note of the next runs: kept with the configuration (Save writes it into the file) and with every run started from now on, in its run folder and next to each of its data files as NAME.conf. A run going keeps its own note: edit that on the Run page."))),
    h("div.card-body", noteInput)), form);
  let inputs = {};                    // where (as in the check) -> input, for marking what testDAQ would refuse

  // ---- sending edits ----
  // One write at a time (the configuration, then the note), each with the version it started from. A 409 conflict
  // (someone else changed it meanwhile, or the server restarted): this page's changes since `base` onto the server's
  // copy, sent once more; a second conflict: the server's copy, and a message. A refused or lost write keeps the
  // edits and says so (a red chip): they go with the next edit, or again after 5 s when the server did not answer.
  let pumping = null, wanted = false, noteWanted = false;   // the writes going; another one to follow
  let unsent = null, notified = null, retryTimer = null;    // why the edits are not on the server; the last message
  let noteUnsent = false, gone = false;                     // the note did not go; the page was left
  let noteGoing = false;                                    // the note is on its way to the server
  let stale = false;                                        // a newer configuration came while edits were waiting
  let leaving = false;                                      // the page is being closed: the writes must outlive it

  function edited() {
    showInfo();
    clearTimeout(timer);
    timer = setTimeout(() => send().catch(notify), 400);
  }

  function notify(err) {                       // a write that failed by itself (not asked for by Save): told once
    const msg = err && err.message ? err.message : String(err);
    if (msg !== notified) { notified = msg; fail(err); }
  }

  function send() {                            // resolves when the edits made so far are on the server, else rejects
    clearTimeout(timer);
    timer = null;
    wanted = true;
    return pumpNow();
  }

  function sendNote() {
    clearTimeout(noteTimer);
    noteTimer = null;
    noteWanted = true;
    return pumpNow();
  }

  function pumpNow() {
    clearTimeout(retryTimer);
    if (!pumping) pumping = pump().finally(() => { pumping = null; });
    return pumping;
  }

  async function pump() {
    let failure = null;
    while (!failure && (wanted || noteWanted)) {
      if (wanted) { wanted = false; try { await putConfig(false); } catch (err) { failure = err; } }
      if (noteWanted) { noteWanted = false; try { await putNote(false); } catch (err) { failure = failure || err; } }
    }
    if (failure) throw failure;
  }

  function conflict(err) { return err && err.status === 409 && err.data && err.data.conflict && err.data.current; }

  async function putConfig(second) {
    const sent = clone(model);
    let P;
    try {
      P = await put("/api/config", { config: sent, base: version }, { keepalive: leaving });
    } catch (err) {
      if (conflict(err) && !second) {
        if (rebase(err.data.current)) return putConfig(true);
        adopt(err.data.current);                // both changed the list of boards: theirs is shown, said so (B7)
        setUnsent(null);
        toast(t(BOARDS_CLASH), "error");
        throw err;
      }
      if (conflict(err)) {
        adopt(err.data.current);
        setUnsent(null);
        toast(t("Someone else changed the configuration at the same time: your edit could not be applied"), "error");
        throw err;
      }
      failed(err);
      throw err;
    }
    setUnsent(null);
    took(P, sent);
    return undefined;
  }

  async function putNote(second) {
    let c;
    try {
      // while it goes, a message of another change does not put the server's note of before into the box (B12: a
      // 409 then sent that old note again, and what was typed was lost)
      noteGoing = true;
      c = await put("/api/note", { note: noteInput.value, base: version }, { keepalive: leaving }).finally(() => { noteGoing = false; });
    } catch (err) {
      if (conflict(err) && !second) {          // the configuration changed meanwhile: onto it, and the note again
        if (!rebase(err.data.current)) {       // (B7); the box keeps the note typed, which goes again (S1: adopt()
          const typed = noteInput.value;       // put the server's note of before into it, and that one was sent)
          adopt(err.data.current);
          noteInput.value = typed;
          toast(t(BOARDS_CLASH), "error");
        }
        if (!same(model, base)) wanted = true;
        return putNote(true);
      }
      if (conflict(err)) {
        adopt(err.data.current);
        toast(t("Someone else changed the configuration at the same time: your edit could not be applied"), "error");
      } else { noteUnsent = true; failed(err); }
      throw err;
    }
    noteUnsent = false;
    newest(c);
    base = clone(c.config);                    // a note changes only the note (no one else wrote, or it was a 409)
    version = c.version;
    if (app.state.config.version <= version) stale = false;
    showHeader();
    return undefined;
  }

  function failed(err) {                       // not on the server: kept here, and sent again when it may work
    setUnsent(err.message || String(err));
    // a page that was left tries no more (P23: it went on every 5 s, and could bring back an older edit)
    if (!gone && (!err.status || err.status >= 500)) retryTimer = setTimeout(() => { if (unsent && !gone) flush().catch(notify); }, 5000);
  }

  function setUnsent(why) {
    unsent = why;
    if (!why) notified = null;
    showHeader();
  }

  function newest(c) {                         // the server's copy c, unless a newer one came meanwhile
    if (!app.state.config || !(c.version < app.state.config.version)) app.state.config = c;
    return app.state.config;
  }

  // the server took `sent` and answered with its configuration P
  function took(P, sent) {
    newest(P);
    base = clone(P.config);
    version = P.version;
    if (app.state.config.version <= version) stale = false;
    if (timer !== null || wanted || !same(model, sent)) { showProblems(); showHeader(); return; }   // more edits go next
    if (stale && !typing()) { adopt(); return; }          // someone else's newer change came meanwhile
    if (!same(P.config, sent)) adopt(P); else { showProblems(); showHeader(); }     // the server put it its way
  }

  // someone else changed the configuration since `base`: this page's changes since then onto the server's copy now;
  // false (nothing changed here) when both changed the list of boards (B7)
  function rebase(current) {
    const theirs = newest(current);
    const merged = clone(theirs.config);
    const boards = mergeBoards(merged.boards, base.boards, model.boards);
    if (boards === null) return false;
    mergeInto(merged.global, base.global, model.global);
    merged.boards = boards;
    model = merged;
    base = clone(theirs.config);
    version = theirs.version;
    stale = false;
    redraw();
    return true;
  }

  // the edits and the note still waiting go now (Save, a reload, the page closing); rejects when the server did not
  // take them
  function flush(keepalive = false) {
    if (keepalive) leaving = true;
    if (timer) { clearTimeout(timer); timer = null; wanted = true; }
    if (noteTimer) { clearTimeout(noteTimer); noteTimer = null; noteWanted = true; }
    if (unsent) { wanted = wanted || !same(model, base); noteWanted = noteWanted || noteUnsent || noteInput.value !== (app.state.config.note || ""); }
    if (!wanted && !noteWanted && !pumping) {
      if (unsent) setUnsent(null);             // the edits that did not go were undone meanwhile: nothing waits
      return Promise.resolve();
    }
    return pumpNow();
  }

  function idle() { return !timer && !pumping && !noteTimer && !unsent && same(model, base); }

  function typing() {
    const el = document.activeElement;
    return (form.contains(el) || el === noteInput) && ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName);
  }

  // ---- the form ----
  function field(label, control, hint) {
    return [h("span.label", label), h("div.row.nowrap", control), hint ? h("span.hint.hint-cell", hint) : null].filter(Boolean);
  }

  // An empty or half-typed field ("-" and "1e" give the value "" too) is not sent: Number("") is 0, so a threshold
  // cleared to retype it reached the server as 0, and the channel triggered on noise (1.3, B4). It stays marked, as a
  // record limit out of range does, until it holds a number.
  function number(get, set, where, lo = 0, hi = 65535, width) {
    const el = h("input.input.num", { type: "number", min: String(lo), max: String(hi), value: String(get()), disabled: !can,
                                      oninput: () => {
                                        const raw = el.value.trim(), v = Number(raw);
                                        const ok = raw !== "" && !el.validity.badInput && Number.isFinite(v);
                                        el.dataset.bad = ok ? "" : "1";
                                        el.classList.toggle("invalid", !ok);
                                        if (ok) { set(Math.round(v)); edited(); }
                                      } });
    if (width) el.style.width = width;
    if (where) inputs[where] = el;
    return el;
  }

  function text(get, set, where, width) {
    const el = h("input.input", { value: get(), disabled: !can, oninput: () => { set(el.value.trim()); edited(); } });
    if (width) el.style.width = width;
    if (where) inputs[where] = el;
    return el;
  }

  function build() {
    inputs = {};
    const c = app.state.config, g = model.global;
    const modes = Object.entries(c.trig_modes).map(([k, v]) => [Number(k), `${k} · ${t(v)}`]);
    const modeSeg = segmented(modes, g.trigmode, (v) => { g.trigmode = v; edited(); showModeHint(); }, { disabled: !can, label: t("trigger mode") });
    const ctrl = h("select.input", { disabled: !can, onchange: () => { g.ctrlmode = Number(ctrl.value); edited(); showModeHint(); } },
                   Object.entries(c.ctrl_modes).map(([k, v]) => h("option", { value: k, selected: Number(k) === g.ctrlmode }, `${k} · ${t(v)}`)),
                   g.ctrlmode in c.ctrl_modes ? null : h("option", { value: String(g.ctrlmode), selected: true }, `${g.ctrlmode} · ${t("not documented")}`));
    inputs["global.ctrlmode"] = ctrl;
    inputs["global.trigmode"] = modeSeg;
    const grid = h("div.form-grid");
    grid.append(...field(t("trigger mode"), modeSeg), h("span"), h("span.hint.hint-cell.explain-line", { id: "mode-hint" }),
                ...field(t("start mode"), ctrl), h("span"), h("span.hint.hint-cell.explain-line", { id: "ctrl-hint" }));
    for (const [key, label] of NUMBERS) {
      const s = c.specs[key];
      grid.append(...field(t(label), number(() => g[key], (v) => { g[key] = v; }, `global.${key}`, s.lo, s.hi),
                           h("span.explain-line", h("span.live", { id: `live-${key}` }),
                             h("span", ` · ${s.unit ? t(s.unit) + ", " : ""}${s.lo}–${s.hi}`), h("span", { id: `unused-${key}` }),
                             h("br"), t(s.help))));
    }
    grid.append(h("span"), h("span.hint.explain-line", { id: "window-info" }));
    const threads = toggle(t("a reading thread per board"), g.multiThread !== 0, (on) => { g.multiThread = on ? 1 : 0; edited(); }, { disabled: !can });
    inputs["global.multiThread"] = threads;
    const rawDir = text(() => g.rawdataFileDir, (v) => { g.rawdataFileDir = v; }, "global.rawdataFileDir", "min(560px, 100%)");
    const rawPick = h("button.btn.btn-sm", { type: "button", disabled: !can, onclick: async () => {
      const p = await choosePath({ title: t("Raw data folder"), want: "folder", start: absolute(g.rawdataFileDir) });
      if (p) { model.global.rawdataFileDir = p; edited(); redraw(); }       // the model of now (P10)
    } }, icon("folder"), t("Choose…"));
    // how a run is numbered: by the server with run folders (the default), else by testDAQ (B18: only testDAQ's way
    // was said)
    grid.append(...field(t("raw data folder"), [rawDir, rawPick],
                         `${t("Must exist, or testDAQ stops (not needed while the .dat file is not written). Each run gets a folder of its own in it, runNNNNN, numbered one more than the highest run number in this folder. Without run folders (Settings: a folder for every run), a run's number is one more than that of the newest run*.dat.")} ${t("Whether the .dat file is written is set on the Run page (Write the .dat file).")}`),
                ...field(t("reading"), threads,
                         t("On: testDAQ receives every board's data in a thread of its own, while one more thread counts the waveforms and writes them, so a board with much data does not hold up the others. Off: the boards are read one after another, as before 2026-12-16. A testDAQ built before 2026-12-16 ignores this setting.")),
                ...field(t("firmware date"), text(() => g.fwDate, (v) => { g.fwDate = v; }, "global.fwDate", "140px"),
                         t("Must equal the firmware date of every board, or testDAQ stops: change it only after new firmware was programmed.")),
                ...field(t("debug level"), number(() => g.debugLevel, (v) => { g.debugLevel = v; }, "global.debugLevel"),
                         `0–65535 · ${t(c.specs.debugLevel.help)}`));
    const globalCard = h("div.card", h("div.card-head", h("h2.card-title", t("Global settings"))), h("div.card-body", grid));

    const boardsBox = h("div.cfg-boards");
    model.boards.forEach((b, i) => boardsBox.appendChild(boardEditor(b, i)));
    const boardsCard = h("div.card",
      h("div.card-head", h("h2.card-title", t("Boards")), h("span.card-sub", t("testDAQ configures the boards in this order. The first board is the trigger master: its TRIG2 output feeds the next board's TRIG1, and so on.")),
        h("span.spacer"),
        h("button.btn.btn-sm", { type: "button", disabled: !can, onclick: setAllThresholds,
                                 title: t("One threshold for every channel of every board") }, icon("sliders"), t("Set all thresholds…")),
        h("button.btn.btn-sm", { type: "button", disabled: !can || model.boards.length >= c.max_boards, onclick: addBoard }, icon("plus"), t("Add board")),
        h("button.btn.btn-sm", { type: "button", disabled: !can || model.boards.length < 2, onclick: copyFirst }, icon("copy"), t("Copy board 1's channel settings to all boards"))),
      h("div.card-body", thresholdHelp(), boardsBox));
    clear(form, globalCard, boardsCard);
    showModeHint();
    showInfo();
    showProblems();
    showHeader();
  }

  // how the thresholds work: what the comments of testdaq.conf leave out, checked with the data (README)
  function thresholdHelp() {
    const box = h("details.explain", { ontoggle: () => store("config.thresholdHelp", box.open ? null : "closed") },
      h("summary", icon("info"), t("How the thresholds work")),
      h("p", t("A threshold is a distance from the channel's own baseline in ADC counts (1 count ≈ 0.11 mV), not an ADC level. The baseline sits near the middle of the 14-bit range 0–16383 (about 8170–8670 on these boards), and every channel has its own.")),
      h("p", t("A positive pulse triggers at baseline + threshold, a negative one at baseline − threshold: \"positive pulse\" sets the direction. So 100 means 100 counts (11 mV) away from the baseline. A value meant as an ADC level, such as 8500, puts the level outside 0–16383, and that channel never triggers: the Check warns from 8192 up.")),
      h("p", t("Negative values are refused: testDAQ keeps thresholds as 16-bit numbers without a sign, so −100 would reach the board as 65436. The noise is about 2–3 counts (σ), so a threshold within a few σ triggers on noise. Only trigger modes 0 and 2 use thresholds.")));
    box.open = store("config.thresholdHelp") !== "closed";
    return box;
  }

  function boardEditor(b, i) {
    const n = model.boards.length;
    const move = (d) => { const j = i + d; [model.boards[i], model.boards[j]] = [model.boards[j], model.boards[i]]; edited(); build(); };
    const head = h("div.row.nowrap", h("span.board-name", t("Board {n}", { n: i + 1 })), i === 0 ? chip(t("trigger master"), "accent") : null,
      h("span.spacer"),
      h("button.btn.btn-sm.btn-icon", { type: "button", disabled: !can || i === 0, title: t("Move up (the first board is the trigger master)"),
                                        "aria-label": t("Move up (the first board is the trigger master)"), onclick: () => move(-1) }, icon("up")),
      h("button.btn.btn-sm.btn-icon", { type: "button", disabled: !can || i === n - 1, title: t("Move down"), "aria-label": t("Move down"),
                                        onclick: () => move(1) }, icon("down")),
      h("button.btn.btn-sm.btn-icon", { type: "button", disabled: !can || n < 2, title: t("Remove this board"), "aria-label": t("Remove this board"),
                                        onclick: () => { model.boards.splice(i, 1); edited(); build(); } }, icon("trash")));
    const ids = h("div.row",
      h("span.label", "brdID"), number(() => b.brdID, (v) => { b.brdID = v; }, `board ${i + 1}.brdID`, 1, 999, "84px"),
      h("span.label", { style: "margin-left:12px" }, t("card address")), h("span.mono.text2", app.state.config.ip_prefix),
      text(() => b.IP, (v) => { b.IP = v; }, `board ${i + 1}.IP`, "96px"));
    const table = h("table.ch-table");
    const headRow = h("tr", h("th.rowh"), [...Array(8).keys()].map((c) => h("th", `CH${c}`)));
    const bit = (key, c) => {
      const el = h("input", { type: "checkbox", checked: (b[key] >> c) & 1, disabled: !can,
                              "aria-label": `${key} CH${c}`, onchange: () => { b[key] = el.checked ? b[key] | (1 << c) : b[key] & ~(1 << c); edited(); } });
      return h("td", el);
    };
    table.append(h("thead", headRow), h("tbody",
      h("tr", h("th.rowh", t("read out")), [...Array(8).keys()].map((c) => bit("channelenable", c))),
      h("tr", h("th.rowh", t("positive pulse")), [...Array(8).keys()].map((c) => bit("pulsePolarity", c))),
      h("tr.thr-row", h("th.rowh", { title: t("ADC counts from the channel's baseline, in the direction of its pulses (1 count ≈ 0.11 mV)") }, t("threshold")), [...Array(8).keys()].map((c) => h("td",
        number(() => b.thresholds[c], (v) => { b.thresholds[c] = v; }, `board ${i + 1}.ch${c}_threshold`))))));
    const all = h("input.input.num", { type: "number", min: "0", max: "65535", value: String(b.thresholds[0]), disabled: !can, style: "width:90px" });
    const apply = h("button.btn.btn-sm", { type: "button", disabled: !can,
                                           onclick: () => {
                                             const spec = app.state.config.threshold_spec, v = Number(all.value);
                                             if (all.value.trim() === "" || !Number.isInteger(v) || v < spec.lo || v > spec.hi) {   // (P22)
                                               fail(new Error(t("The threshold must be a whole number from {lo} to {hi}", { lo: spec.lo, hi: spec.hi })));
                                               return;
                                             }
                                             b.thresholds = Array(8).fill(v); edited(); build();
                                           } }, t("Apply to this board"));
    return h("div.cfg-board", head, ids, h("div.table-wrap", table),
             h("div.row", h("span.label", t("threshold for all channels")), all, apply), recordLimit(b, i));
  }

  // the board's record limit (pulse_lim, card D5Q7); empty: not in the file, the board library's 32500. A value out of
  // range stays here, marked, and is not sent: the server refuses it. Under it and in its tooltip: the live analysis
  // skips runs whose limit it does not know (card D8Q4), so a change is agreed with data analysis first.
  function recordLimit(b, i) {
    const s = app.state.config.pulse_lim_spec, msg = h("span.board-msg");
    const note = t("The live analysis skips runs whose record limit it does not know: ask data analysis before you change it.");
    const tip = t("A record ends after this many pairs of samples: 2000 gives records of 3990 samples (8 µs). Empty: no pulse_lim in the .conf, so the board library's 32500. A testDAQ without this setting ignores it.") + " " + note;
    const el = h("input.input.num", { type: "number", min: String(s.lo), max: String(s.hi), disabled: !can, style: "width:90px", title: tip,
                                      "aria-label": t("Record limit (pulse_lim)"), value: b.pulse_lim === null || b.pulse_lim === undefined ? "" : String(b.pulse_lim),
                                      oninput: () => {
                                        const raw = el.value.trim(), v = Number(raw);
                                        const ok = !el.validity.badInput && (raw === "" || (Number.isInteger(v) && v >= s.lo && v <= s.hi));
                                        el.dataset.bad = ok ? "" : "1";
                                        el.classList.toggle("invalid", !ok);
                                        setText(msg, ok ? "" : t("The record limit must be a whole number from {lo} to {hi}, or empty", { lo: s.lo, hi: s.hi }));
                                        if (ok) { b.pulse_lim = raw === "" ? null : v; edited(); }
                                      } });
    inputs[`board ${i + 1}.pulse_lim`] = el;
    return [h("div.row", h("span.label", { title: tip }, t("Record limit (pulse_lim)")), el,
              h("span.hint", t("pairs of samples, {lo}–{hi}; empty: the board library's 32500", { lo: s.lo, hi: s.hi })), msg),
            h("div.hint", note)];
  }

  function addBoard() {
    const used = new Set(model.boards.map((b) => b.brdID));
    let id = 1;
    while (used.has(id)) id++;
    model.boards.push({ brdID: id, IP: "0.19", channelenable: 255, pulsePolarity: 0, thresholds: Array(8).fill(100) });
    edited();
    build();
  }

  // one threshold for all 8 channels of every board (the dialog starts from the value most channels have now)
  async function setAllThresholds() {
    const spec = app.state.config.threshold_spec, n = model.boards.length;
    const counts = new Map();
    for (const b of model.boards) for (const v of b.thresholds) counts.set(v, (counts.get(v) || 0) + 1);
    const common = [...counts.entries()].sort((a, b) => b[1] - a[1])[0];
    const input = h("input.input.num", { type: "number", min: String(spec.lo), max: String(spec.hi), value: String(common ? common[0] : 100) });
    let submit = null;
    input.addEventListener("keydown", (e) => { if (e.key === "Enter" && submit) submit.click(); });
    const value = await dialog({
      title: t("Threshold for every channel"),
      body: h("div.stack",
              h("p", { style: "margin:0" }, t("The same threshold for all 8 channels of all {n} boards ({c} channels); each board's own row can still be changed afterwards.", { n, c: 8 * n })),
              h("div.field", h("label", t("Threshold in ADC counts from each channel's own baseline (1 count ≈ 0.11 mV), not an ADC level: 100 means 100 counts above the baseline for positive pulses, below it for negative ones")), input)),
      actions: [{ label: t("Cancel"), value: null },
                { label: t("Apply to all boards"), kind: "primary", run: () => {
                  const v = Number(input.value);     // an empty or half-typed field is not 0 (1.3, B4)
                  if (input.value.trim() === "" || input.validity.badInput || !Number.isInteger(v) || v < spec.lo || v > spec.hi) throw new Error(t("The threshold must be a whole number from {lo} to {hi}", { lo: spec.lo, hi: spec.hi }));
                  return v;
                } }],
      onOpen: (m) => { submit = m.querySelector(".btn-primary"); input.select(); },
    });
    if (value === null || value === undefined) return;
    for (const b of model.boards) b.thresholds = Array(8).fill(value);
    edited();
    build();
    toast(t("Threshold {v} on all {c} channels", { v: value, c: 8 * n }), "ok");
  }

  function copyFirst() {
    const f = model.boards[0];
    for (const b of model.boards.slice(1)) { b.channelenable = f.channelenable; b.pulsePolarity = f.pulsePolarity; b.thresholds = [...f.thresholds]; }
    edited();
    build();
  }

  // ---- what the form says ----
  function showModeHint() {
    const c = app.state.config, g = model.global;
    const used = c.mode_uses[String(g.trigmode)] || [];
    const uses = used.map((u) => (u === "thresholds" ? t("thresholds") : u));
    let s = uses.length ? t("This mode uses: {items}.", { items: uses.join(", ") }) : t("This mode uses only the window (pulse_pre, pulse_post).");
    if (g.trigmode in MODE_TEXT) s += " " + t(MODE_TEXT[g.trigmode]);
    const el = document.getElementById("mode-hint");
    if (el) setText(el, s);
    const ctrlEl = document.getElementById("ctrl-hint");
    if (ctrlEl) setText(ctrlEl, g.ctrlmode in CTRL_TEXT ? t(CTRL_TEXT[g.ctrlmode]) : t("not documented"));
    for (const key of ["trig_pre", "trig_post"]) {            // the settings this trigger mode leaves alone
      const box = document.getElementById(`unused-${key}`);
      if (box) clear(box, used.includes(key) ? null : [" ", chip(t("not used in trigger mode {m}", { m: g.trigmode }))]);
    }
  }

  function showInfo() {
    const g = model.global;
    const w = 2 * g.pulse_pre + 2 * g.pulse_post + 2;
    const n = model.boards.reduce((acc, b) => acc + [...Array(8).keys()].filter((c) => (b.channelenable >> c) & 1).length, 0);
    const el = document.getElementById("window-info");
    if (el) setText(el, t("Full waveform: {w} samples = {time} (2 × pulse_pre + 2 × pulse_post + 2) · {n} channels read out · {mb} MB per trigger",
                          { w: w.toLocaleString("en-US"), time: fmtDuration(w * 2), n, mb: fmtNum((n * (24 + 2 * w)) / 1e6, 2) }));
    // each number in samples and time (1 sample = 2 ns)
    const self = g.trigmode === 0;
    const live = {
      pulse_pre: t(self ? T("= {n} samples = {time} before the threshold crossing") : T("= {n} samples = {time} before the trigger"),
                   { n: fmtInt(2 * g.pulse_pre), time: fmtDuration(4 * g.pulse_pre) }),
      pulse_post: t(self ? T("= {n} samples = {time} after the pulse is back below the threshold") : T("= {n} samples = {time} after the trigger"),
                    { n: fmtInt(2 * g.pulse_post), time: fmtDuration(4 * g.pulse_post) }),
      trig_pre: t("= {time} before the external trigger", { time: fmtDuration(16 * Math.max(1, g.trig_pre)) }),
      trig_post: t("= {time} after the external trigger", { time: fmtDuration(1024 * Math.max(1, g.trig_post)) }),
      daqruntime: t("= {time} of data taking", { time: fmtSeconds(g.daqruntime) }),
    };
    for (const [key, text] of Object.entries(live)) {
      const box = document.getElementById(`live-${key}`);
      if (box) setText(box, text);
    }
  }

  function showProblems() {
    const problems = app.state.config.problems;
    for (const el of Object.values(inputs)) if (el.classList) el.classList.toggle("invalid", Boolean(el.dataset && el.dataset.bad));   // a value not sent stays marked
    for (const p of problems) {
      const el = inputs[p.where];
      if (el && el.classList && p.level === "error") el.classList.add("invalid");
    }
    clear(problemsBox, problems.length ? problems.map((p) => h(`li.${p.level}`, icon(p.level === "error" ? "alert" : "info"),
                                                             h("span", `${p.level === "error" ? t("Error") : t("Warning")} · ${p.where}: ${p.message}`)))
                                       : h("li.ok", icon("check"), t("No problems: testDAQ will accept this configuration.")));
  }

  function showHeader() {
    const c = app.state.config;
    setText(path, c.path ? t("File: {path}", { path: c.path }) : t("(not saved)"));
    clear(dirty, unsent ? chip(t("not sent to the server: {why}", { why: unsent }), "critical", "alert") : null,
          c.dirty ? chip(t("changed, not saved"), "warning") : null);
    const moved = c.raw_moved;              // the file held a run's own folder as its raw data folder (1.4, B2)
    const failed = c.load_error;            // the file of the settings did not load at start (2.1, 1.7)
    clear(warnings, failed ? h("div.notice.warn", icon("alert"), h("span.grow",
      t("When the server started, {path} could not be loaded ({why}): these are the built-in defaults. Open… the configuration of the next runs before starting one.",
        { path: failed.path, why: failed.why }))) : null,
      moved ? h("div.notice.warn", icon("alert"), h("span.grow",
      t("The raw data folder in this file, {was}, is the folder of a run: new runs would have been made inside it. It is {now} now (not saved yet).",
        { was: moved.was, now: moved.now }))) : null);
  }

  // ---- files: chosen on the server (any folder it can read; operators only) ----
  function absolute(p) {                    // a relative raw data folder counts from the configuration's folder
    const conf = app.state.config.path;
    if (!p || p.startsWith("/") || p.startsWith("~") || !conf) return p || "";
    return conf.slice(0, conf.lastIndexOf("/") + 1) + p;
  }

  // Open and Reload replace the configuration: edits not saved to a file, or not even on the server, are discarded
  // only when the user says so
  async function discardOk() {
    const waiting = Boolean(timer || pumping || unsent || noteTimer);
    if (!app.state.config.dirty && !waiting) return true;
    if (!(await confirmDialog(t("Unsaved changes"), [t("The configuration has unsaved changes. Discard them?")], t("Discard")))) return false;
    clearTimeout(timer);
    clearTimeout(noteTimer);
    clearTimeout(retryTimer);
    timer = noteTimer = null;
    wanted = noteWanted = false;
    noteUnsent = false;                        // else the box no longer took the server's note until one was sent (S2)
    setUnsent(null);
    if (pumping) await pumping.catch(() => {});      // the write going ends first: the new configuration comes after it
    return true;
  }

  // the folder of the configuration files (Settings), without a "/" at its end; "" when it is not set
  const confDir = () => (app.state.settings.values.conf_dir || "").trim().replace(/(.)\/+$/, "$1");

  async function openFile() {
    if (!(await discardOk())) return;
    // in the folder of the configuration files (Settings), with the file loaded chosen when it is in there;
    // without that folder (not set, or not there), at / (v1.0.38)
    const c = app.state.config.path || "", dir = confDir();
    const start = !dir ? "/" : c.slice(0, c.lastIndexOf("/")) === dir ? c : dir;
    const p = await choosePath({ title: t("Open testDAQ configuration"), want: "file", filters: CONF_FILES, start, fallback: "/" });
    if (!p) return;
    try { adopt(await post("/api/config/open", { path: p })); } catch (err) { fail(err); }
  }

  async function save(p) {
    try { await flush(); } catch (err) { fail(err); return; }     // the edits and the note first: else not saved
    try {
      const r = await post("/api/config/save", p ? { path: p } : {});
      newest(r);
      if (same(r.config, base)) version = r.version;     // saving changed no setting: the edits still start from here
      toast(t("Saved {path}", { path: r.path }), "ok");
      showHeader();
    } catch (err) { fail(err); }
  }

  async function saveAs() {
    const c = app.state.config;
    // next to the file loaded when Save may write it (the server's own checks); else (a run's record, a NAME.conf
    // next to its data file, a file the server may not write) in the folder of the configuration files, or at /
    // (v1.0.38). A server that cannot say: next to the file loaded, as before.
    const ok = Boolean(c.path) && (await get("/api/config/target", { path: c.path }).then((r) => r.ok, () => true));
    const p = await choosePath({ title: t("Save testDAQ configuration"), want: "save", filters: CONF_FILES,
                                 start: ok ? c.path : confDir() || "/", fallback: "/",
                                 name: c.path ? basename(c.path) : "testdaq.conf" });
    if (p) await save(p);
  }

  async function reload() {
    if (!(await discardOk())) return;
    try { adopt(await post("/api/config/reload")); } catch (err) { fail(err); }
  }

  // the server's configuration c (or a newer one that came meanwhile) into the form
  function adopt(c = app.state.config) {
    const use = newest(c);
    model = clone(use.config);
    base = clone(use.config);
    version = use.version;
    stale = false;
    if (!noteTimer && !noteWanted && document.activeElement !== noteInput) noteInput.value = use.note || "";
    redraw();
  }

  function redraw() {                          // the form built again where it was: its scroll, and the field being typed in
    const el = document.activeElement, key = Object.keys(inputs).find((k) => inputs[k] === el);
    let caret = null;
    try { caret = el && typeof el.selectionStart === "number" ? [el.selectionStart, el.selectionEnd] : null; } catch (e) { caret = null; }
    const scroll = top.scrollTop;
    build();
    top.scrollTop = scroll;
    const now = key && inputs[key];
    if (now && now.focus) {
      now.focus();
      try { if (caret) now.setSelectionRange(caret[0], caret[1]); } catch (e) { /* a number field has no caret to set */ }
    }
  }

  // a newer configuration waited while a field had the focus: it comes when the field is left
  top.addEventListener("focusout", () => setTimeout(() => { if (stale && idle() && !typing()) adopt(); }, 0));   // form and note (P11)

  build();
  return {
    update(type, msg) {
      if (type === "sequence") showSeq();
      if (type !== "config" && type !== "settings") return;
      if (type === "config" && !noteTimer && !noteWanted && !noteUnsent && !noteGoing && document.activeElement !== noteInput) noteInput.value = msg.config.note || "";
      if (type === "config" && msg.config.version !== version) {
        if (idle() && !typing()) adopt();
        else { stale = true; showProblems(); showHeader(); }      // after the edits waiting, or when the field is left
      } else { showProblems(); showHeader(); }
    },
    // the edits held back go now (before a reload or signing out); rejects when the server did not take them
    flush: () => flush(),
    leave() { flush(true).catch(() => {}); },          // the tab is closed or loaded again: what waits goes (P7)
    pending: () => Boolean(unsent),                    // edits the server did not take: asked before leaving
    unmount() { gone = true; flush(true).catch(() => {}); clearTimeout(retryTimer); },
  };
}
