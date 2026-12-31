// Run page, the front page: start and stop runs (operators); the waveforms of one board, live or from a file,
// in the big part; beside them three tabs: Plot (what the plots show), Progress (the run, every card's state and
// counters) and Setup (the cards and their chain, setupview.js); under those testDAQ's output. Everyone sees it
// live. The dividers can be dragged and the tab is kept (for this browser).
import { get, post, put } from "../api.js";
import { T, t } from "../i18n.js";
import { LinePlot } from "../plots.js";
import { basename, chip, clear, confirmDialog, dialog, fail, fmtBytes, fmtCompact, fmtDuration, fmtInt, fmtNum, h, icon, runCards,
         segmented, setText, splitter, store, toast, toggle } from "../ui.js";
import { setupView } from "../setupview.js";
import { busyText } from "../tools/rootconv.js";
import { wavePanel } from "../wavepanel.js";

const BOARD_STATES = { waiting: ["", T("waiting")], configuring: ["busy pulse", T("configuring")],
                       configured: ["busy", T("configured")], running: ["ok", T("running")], closed: ["", T("closed")],
                       error: ["error", T("error")] };
const QUIET_S = 5;
// what a scan can change (sequence.py's TARGETS)
const TARGETS = [["threshold", T("threshold of every read-out channel (ADC counts from the baseline)")],
                 ["pulse_pre", T("pulse_pre (×2 samples before the trigger)")], ["pulse_post", T("pulse_post (×2 samples after it)")],
                 ["trig_pre", T("trig_pre (×16 ns, trigger modes 1 and 2)")], ["trig_post", T("trig_post (×1024 ns, trigger mode 2)")]];          // a running card with no trigger for this long (or 3 of its trigger intervals) is "quiet"
// the ends of a sequence after a server restart, as sequence.py writes them (shown in the page's language)
const SEQ_ENDS = [T("interrupted: the server restarted"), T("interrupted: the computer restarted"),
                  T("interrupted: the server restarted, and it is not known whether the computer restarted")];
// "Write the .dat file" off: a run of the hardware keeps no data, it is only shown; asked before a start (K1)
const NO_DATA_RUN = T('"Write the .dat file" is off: this run keeps no data, it is only shown live.');
const NO_DATA_SEQ = T('"Write the .dat file" is off: the runs of this sequence keep no data, they are only shown live.');
// a start on settings that changed after its question showed them (another operator, meanwhile) is refused (1.15)
const changed = (err) => err.status === 409 && Boolean(err.data && err.data.conflict);

function fmtRate(v) {
  if (v === null || v === undefined) return "—";
  return v >= 1000 ? fmtCompact(v) : fmtNum(v, v >= 100 ? 0 : v >= 10 ? 1 : 2);
}

// the part of an ended run's data the live view read, in % rounded down (a part never shows as 100)
function share(r) { return r.bytes_in_files ? Math.floor((100 * r.bytes_read) / r.bytes_in_files) : 0; }

export function configSummary(app) {
  const c = app.state.config, g = c.config.global, sim = app.state.settings.values.use_simulator;
  const mode = c.trig_modes[String(g.trigmode)] || "?";
  const raw = !g.writeRawFile ? t("shown live, not kept") : sim ? t("in the run folder (simulator)") : g.rawdataFileDir;
  return t("{nb} boards · trigger mode {m} ({mode}) · window {w} samples · run time {rt} s · raw data: {raw}",
           { nb: c.config.boards.length, m: g.trigmode, mode: t(mode), w: fmtInt(c.window_samples), rt: g.daqruntime, raw });
}

export function viewerNotice(app, text) {
  if (app.can("control")) return null;
  return h("div.notice", icon("eye"), h("span.grow", text),
           app.me.user ? null : h("button.btn.btn-sm", { type: "button", onclick: () => window.xiaolabSignIn() }, t("Sign in")));
}

// What the build of the page starts (the live panel's 1-s timer, the plots) is stopped when a later part of it fails:
// the page shows the error, and a reconnect builds it again (2.10, E14: the timers of every failed build ran on).
export function runPage(root, app) {
  const started = [];
  try {
    return buildRunPage(root, app, started);
  } catch (err) {
    for (const stop of started.reverse()) { try { stop(); } catch (e) { /* the others still */ } }
    throw err;
  }
}

function buildRunPage(root, app, started) {
  const page = h("div.page.fit.run-page");
  root.appendChild(page);
  const summary = h("span.sub");
  page.appendChild(h("div.page-head", h("h1", t("Run")), summary));
  const notice = viewerNotice(app, t("You are watching. Operators start and stop runs; sign in as one to do so."));
  if (notice) page.appendChild(notice);

  // ---- the run bar: controls, phase, progress ----
  const linksBtn = h("button.btn", { type: "button", onclick: checkLinks }, icon("link"), t("Check links"));
  const startBtn = h("button.btn.btn-primary", { type: "button", onclick: startRun }, icon("run"), t("Start run"));
  const stopBtn = h("button.btn", { type: "button", onclick: stopRun, title: t("End the run cleanly: testDAQ closes the data file and the boards") },
                    icon("stop"), t("Stop"));
  const seqBtn = h("button.btn", { type: "button", onclick: sequenceDialog,
                                   title: t("Runs one after the other: N repeats, or a scan of the thresholds or a record length setting") },
                  icon("list"), t("Sequence…"));
  const seqLine = h("div.row.nowrap.seq-line.hidden", { role: "status" });
  const killBtn = h("button.btn.btn-danger", { type: "button", onclick: killRun,
                                               title: t("Only if Stop does not work: the end of the data file can be lost and the boards stay running") },
                    icon("kill"), t("Kill"));
  const convert = toggle(t("Convert to ROOT after the run"), app.state.settings.values.convert_to_root, async (on) => {
    try { await put("/api/settings", { changes: { convert_to_root: on } }); } catch (err) { fail(err); convert.input.checked = !on; }
  }, { disabled: !app.can("control") });
  convert.title = t("When the run ends, each of its .dat files is converted to a .root file next to it (raw2root_new), checked against the .dat file, and kept with it");
  const build = toggle(t("Build events"), app.state.settings.values.build_events, async (on) => {
    try { await put("/api/settings", { changes: { build_events: on } }); } catch (err) { fail(err); build.input.checked = !on; }
  }, { disabled: !app.can("control") });
  build.title = t("When the run ends, also NAME_events.root next to each .root file: the waveforms of every card grouped by trigger time tag, one entry per trigger (window: Settings)")
    + ". " + t("Built per 2 GiB part: a trigger split over two parts gives two incomplete events (up to about 0.5–1 % of events)");  // (A7)
  // the .dat file on or off: writeRawFile of the configuration of the next run, as on the Configuration page before
  // (Save there writes it into the file); a run or sequence going keeps its own. The changes go in click order.
  const rawOn = () => Boolean(app.state.config.config.global.writeRawFile);
  let rawGoing = Promise.resolve();
  const raw = toggle(t("Write the .dat file"), rawOn(), (on) => { rawGoing = rawGoing.then(() => setRaw(on)); },
                     { disabled: !app.can("control") });
  raw.title = `${t("On: the waveforms go to run#####_file####_DATE_TIME.dat in the raw data folder, a new file every 2 GiB. Off: nothing is kept, but the Run page still shows the waveforms live: testDAQ writes them into a folder of the web server's own, which deletes each file once read and the rest when the run ends.")} ${t("Part of the configuration of the next run (Save on the Configuration page writes it into the file; the raw data folder is set there too); a run or sequence going keeps its own.")}`;
  const phase = h("span.run-phase");
  const who = h("span.text2.small");
  const timeText = h("span.num.text2");
  const bar = h("div.progress", h("span", { style: "width:0%" }));
  const result = h("div");
  // the note of the run going (edit: that run only, D1Q11), else the next run's (edit: on the Configuration page)
  const noteText = h("span.run-note-text"), noteLabel = h("b.small"), noteEdited = h("span.small.text2.hidden");
  const noteToConfig = h("a.small", { href: "#config", title: t("The note is on the Configuration page") }, t("edit"));
  const noteEditRun = h("a.small.hidden", { href: "#", title: t("Edit the note of this run (the next runs keep the Configuration page's note)"),
                                            onclick: (e) => { e.preventDefault(); editRunNote(); } }, t("edit"));
  const noteLine = h("div.row.nowrap.run-note", icon("file"), noteLabel, noteText, noteEdited,
                     app.can("control") ? [noteToConfig, noteEditRun] : null);
  page.appendChild(h("div.card.run-bar",
    h("div.card-body.stack",
      h("div.row", linksBtn, h("span.sep"), startBtn, seqBtn, stopBtn, killBtn, h("span.sep"), phase, who, h("span.spacer"), timeText,
            h("span.row", { style: "margin-left:auto" }, raw, convert, build)),     // the switches wrap together, on the right
      bar, noteLine, seqLine, result)));

  // ---- waveforms | progress and output ----
  let boardEls = [];          // the rows of the card table (before the panel: it reports its board at once)
  const waves = wavePanel(app, { onBoard: (id) => markBoard(id) });
  started.push(() => waves.unmount());
  const tiles = h("div.stats.compact");
  const countNote = h("div.hint.hidden");     // the counters of a run that ended before the live view read all of it
  const cardRows = h("tbody");
  const cardTable = h("table.table.cards-table",
                      h("thead", h("tr", h("th", { title: t("Click a card to see its waveforms. The dot before the address is the card's link: grey not checked, green replies, red no reply") }, t("Card")),
                                   h("th", t("State")),
                                   h("th.n", { title: t("Triggers of the card in this run (distinct trigger time tags)") }, t("Triggers")),
                                   h("th.n", { title: t("Triggers per second over the newest 10 s") }, "Hz"),
                                   h("th.n", { title: t("Short waveforms: fewer samples than a full record") }, t("Short")),
                                   h("th.n", { title: t("Missing waveforms: an enabled channel without a record for a trigger of its card") }, t("Missing")),
                                   h("th.n", { title: t("How often the card's busy time (tbusy) went up: it could not take triggers for a while") }, t("Busy")))),
                      cardRows);
  const plotBox = h("div.bw-plot");
  const rootBox = h("div.stack", { style: "gap:6px" });
  const setup = setupView(app);
  const panels = {
    plot: h("div.tab-panel", waves.controls),
    progress: h("div.tab-panel.stack", h("div.hint", { id: "links-when" }), tiles, countNote, h("div.table-wrap", cardTable), plotBox, rootBox),
    setup: h("div.tab-panel", setup.el),
  };
  let tab = ["plot", "progress", "setup"].includes(store("run.tab")) ? store("run.tab") : "progress";
  const tabSeg = segmented([["plot", t("Plot")], ["progress", t("Progress")], ["setup", t("Setup")]], tab, (v) => setTab(v), { label: t("Panel") });
  tabSeg.title = t("Plot: what the plots show · Progress: the run and every card's counters · Setup: the cards and their chain, from the configuration");
  const tabsCard = h("div.card.fill.side-tabs", h("div.card-head", tabSeg),
                     h("div.card-body.side-body", panels.plot, panels.progress, panels.setup));
  function setTab(v) {
    tab = v;
    store("run.tab", v);
    tabSeg.set(v);
    for (const [k, p] of Object.entries(panels)) p.classList.toggle("hidden", k !== v);
    if (v === "setup") setup.render();
  }
  const log = h("div.log", { role: "log", "aria-live": "off" });
  const follow = toggle(t("Follow"), true, (on) => { if (on) log.scrollTop = log.scrollHeight; });
  const logCard = h("div.card.fill", h("div.card-head", h("h2.card-title", t("testDAQ output")), h("span.spacer"), follow),
                    h("div.card-body.flush", { style: "flex:1 1 auto;display:flex;flex-direction:column" }, log));
  const side = splitter(tabsCard, logCard, { key: "run.side", vertical: true, initial: 0.66 });
  page.appendChild(splitter(waves.el, side, { key: "run.main", vertical: false, initial: 0.7, min: 300 }));
  setTab(tab);

  const plot = new LinePlot(plotBox, { xLabel: t("run time (s)"), yLabel: "MB/s" });
  started.push(() => plot.destroy());

  // one row per card: its number (the first is the trigger master), address, link and state
  function boardsKey() { return runCards(app).map((b) => `${b.brdID}@${b.IP}`).join(","); }
  let shownKey = "";

  function buildBoards() {
    const list = runCards(app);         // the run's own cards (P1): the configuration being edited may differ
    shownKey = boardsKey();
    boardEls = list.map((b, i) => {
      const linkLed = h("span.led.small"), stateLed = h("span.led"), stateText = h("span"), quiet = h("span");
      const trig = h("td.n"), rate = h("td.n"), short = h("td.n"), missing = h("td.n"), busy = h("td.n");
      const msg = h("td.board-msg", { colspan: "7" });
      const where = `${t("Board {n}", { n: i + 1 })} · ${app.state.config.ip_prefix}${b.IP} · brdID ${b.brdID} · ${t("click: its waveforms")}`;
      const pick = () => showCard(b.brdID, i);
      const row = h("tr.pick", { title: where, tabindex: "0", "aria-label": t("Board {n}: show its waveforms", { n: i + 1 }),
                                 onclick: pick, onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } } },
                    h("td", h("div.row.nowrap", { style: "gap:6px" }, h("b", String(i + 1)), linkLed, h("span.hint.mono", b.IP),
                                i === 0 ? h("span.chip.accent", { title: t("trigger master") }, t("M")) : null)),
                    h("td", h("span.row.nowrap", { style: "gap:6px" }, stateLed, stateText, quiet)), trig, rate, short, missing, busy);
      const msgRow = h("tr.msg-row.hidden", msg);
      return { row, msgRow, linkLed, stateLed, stateText, quiet, trig, rate, short, missing, busy, msg, where, brdID: b.brdID,
               address: `${app.state.config.ip_prefix}${b.IP}` };
    });
    clear(cardRows, boardEls.map((b) => [b.row, b.msgRow]));
    markBoard(waves.board());
    showLinks();
    showRun();
  }

  // a click on a card shows its waveforms (and brings them into view when the page is stacked)
  function showCard(brdID, i) {
    if (!waves.showBoard(brdID)) { toast(t("The file shown has no data of board {n}", { n: i + 1 }), "error"); return; }
    const r = waves.el.getBoundingClientRect();
    if (r.top < 0 || r.top > window.innerHeight - 120) waves.el.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function markBoard(id) {
    for (const b of boardEls) {
      b.row.classList.toggle("on", b.brdID === id);
      b.row.setAttribute("aria-current", b.brdID === id ? "true" : "false");
    }
  }

  function showLinks() {
    const L = app.state.links;
    const res = (L && L.results) || [];
    boardEls.forEach((b) => {
      const r = res.find((x) => x.address === b.address);       // by address: the check pings the configuration's cards
      const state = !r || r.ok === null ? (L && L.running && r ? "busy pulse" : "") : r.ok ? "ok" : "error";
      b.linkLed.className = `led small ${state}`;
      b.linkLed.title = t("link: {t}", { t: !r || (r.ok === null && !L.running) ? t("not checked") : r.ok === null ? t("checking…")
                                            : r.ok ? r.text : t("no reply") });
    });
    const when = document.getElementById("links-when");
    if (when) setText(when, L && L.checked_at ? t("links checked {time} by {who}", { time: new Date(L.checked_at * 1000).toLocaleTimeString(), who: L.by }) : "");
    linksBtn.disabled = Boolean(L && L.running);
  }

  function showRun() {
    const r = app.state.run;
    const active = Boolean(r && r.active);
    const last = r && !r.active ? r.last : null;
    const shown = active ? r : last;
    // buttons
    const control = app.can("control"), seq = app.state.sequence, seqOn = Boolean(seq && seq.state === "running");
    startBtn.disabled = seqBtn.disabled = !control || active || seqOn;
    startBtn.title = seqOn ? t("A run sequence is going: it starts its runs itself") : "";
    // Stop also ends a sequence that waits between two runs, or whose run reads its last data; a run alone that does
    // has ended already: nothing to stop or kill (C10)
    const ending = active && r.phase === "ending";
    stopBtn.disabled = !control || !(active || seqOn) || Boolean(active && r.stop_sent_at) || (ending && !seqOn);
    // the server's clock: its time at the message, and the time since then here (P12: the browser's clock decided)
    const killOk = active && !ending && r.stop_sent_at && (r.now - r.stop_sent_at + (Date.now() / 1000 - (r._at || Date.now() / 1000))) > r.kill_after_s;
    killBtn.disabled = !control || !killOk;
    // phase and progress
    setText(phase, active ? app.phaseText(r) : last ? (last.phase === "finished" ? t("Finished") : t("Failed")) : t("Idle"));
    phase.style.color = active ? "" : last && last.phase === "failed" ? "var(--critical-text)" : "";
    setText(who, shown ? t("started by {name} · {time}", { name: shown.started_by || "?", time: new Date(shown.started * 1000).toLocaleString() })
                       + (shown.simulator ? " · " + t("SIMULATOR: no hardware is used") : "") : "");
    const tt = shown ? shown.t : 0, rt = shown ? shown.runtime : app.state.config.config.global.daqruntime;
    bar.firstChild.style.width = `${Math.min(100, rt ? (100 * tt) / rt : 0)}%`;
    bar.className = `progress ${last && last.phase === "failed" ? "critical" : last ? "good" : ""}`;
    setText(timeText, `${fmtDuration(tt)} / ${fmtDuration(rt)}`);
    // result of the last run
    clear(result);
    if (last) {
      const how = last.stop_requested ? t("stopped by request") : t("full run time");
      if (last.phase === "finished" && last.live_stats_complete === false) {    // the live view read only a part
        const part = { how, p: share(last), n: fmtInt(last.waveforms_read), c: fmtInt(last.events) };
        result.appendChild(h("div.notice.info", icon("info"), last.display_only
          ? t("Run finished ({how}): the live view read {p} % of the data before the next run ({n} waveforms so far, none kept; testDAQ's last count: {c}).", part)
          : t("Run finished ({how}): the live view read {p} % of the data file before the next run ({n} waveforms so far; testDAQ's last count: {c}).", part)));
      } else if (last.phase === "finished") {
        const counts = { how, n: fmtInt(last.waveforms_in_files), c: fmtInt(last.events) };
        result.appendChild(h("div.notice", icon("check"), last.display_only
          ? t("Run finished ({how}): {n} waveforms shown live, none kept (testDAQ's last count: {c}).", counts)
          : t("Run finished ({how}): {n} waveforms in the data file (testDAQ's last count: {c}).", counts)));
      } else {
        result.appendChild(h("div.notice.error", icon("alert"),
                             t("Run failed (exit code {c}): {err}", { c: last.exit_code ?? "?", err: (last.errors || []).slice(0, 3).join("; ") })));
      }
    } else if (active && r.stop_sent_at) {
      result.appendChild(h("div.notice.info", icon("info"), t("Stop sent (SIGTERM) by {name}: testDAQ ends the run at its next check.",
                                                              { name: r.stopped_by || "?" })));
    }
    if (!active && r && r.unfollowed) {       // a testDAQ of the server before that this one cannot follow (2.4)
      const u = r.unfollowed;
      result.appendChild(h("div.notice.warn", icon("alert"), t("The run {run} of the server before the restart cannot be followed ({why}). Its testDAQ (pid {pid}) goes on without this page, which cannot stop it; it ends at its run time.",
                                                               { run: basename(u.run_dir), why: u.why, pid: u.pid ?? "?" })));
    }
    result.classList.toggle("hidden", !result.childElementCount);
    // the note: of the run going, else the one the next run gets
    const note = active ? r.note || "" : app.state.config.note || "";
    setText(noteLabel, active ? t("Note:") : t("Note for the next run:"));
    setText(noteText, note.replace(/\s*\n\s*/g, " · "));
    noteText.title = note;
    const edits = active ? r.note_edits || 0 : 0;
    setText(noteEdited, edits ? t("(edited {n}×)", { n: edits }) : "");
    noteEdited.title = edits ? t("The note at the start: {note}", { note: r.note_at_start || "—" }) : "";
    noteEdited.classList.toggle("hidden", !edits);
    noteToConfig.classList.toggle("hidden", Boolean(active));
    noteEditRun.classList.toggle("hidden", !active);
    noteLine.classList.toggle("hidden", !note && !(active && app.can("control")));
    showSequence(seq);
    // cards
    const states = shown ? shown.boards || [] : [];
    boardEls.forEach((b) => {
      const s = states.find((x) => x.brdID === b.brdID);       // by brdID, never by place (P1)
      const [led, text] = BOARD_STATES[s ? s.state : "waiting"] || ["", s ? s.state : "waiting"];
      b.stateLed.className = `led ${led}`;
      setText(b.stateText, t(text));
      setText(b.msg, s && s.message ? s.message : "");
      b.msgRow.classList.toggle("hidden", !(s && s.message));
      b.row.classList.toggle("error", Boolean(s && s.state === "error"));
    });
    // tiles: the run, then the counters read from its data file
    const file = shown && shown.data_files && shown.data_files.length ? shown.data_files[shown.data_files.length - 1] : null;
    const rate = shown && shown.t ? shown.events / shown.t : null;
    const st = stats(shown), tot = st ? st.totals : null;
    clear(tiles,
          tile(t("Run time"), shown ? fmtDuration(tt) : "—", shown ? t("of {r}", { r: fmtDuration(rt) }) : ""),
          tile(t("Triggers"), tot ? fmtInt(tot.triggers) : "—", t("of the master card")),
          tile(t("Trigger rate"), tot ? fmtRate(tot.trigger_rate) : "—", t("Hz · newest 10 s")),
          tile(t("Bandwidth"), shown && shown.bandwidth !== null && shown.bandwidth !== undefined ? fmtNum(shown.bandwidth, 2) : "—", "MB/s"),
          tile(t("Waveforms"), shown ? fmtInt(shown.events) : "—", rate !== null ? t("{r} per s", { r: fmtNum(rate, 1) }) : ""),
          tile(t("Data file"), file ? fmtBytes(file.size) : "—", file ? basename(file.path)
               : shown && shown.display_only ? t("not kept") : shown && !shown.write_raw ? t("not written") : ""));
    plot.setPoints((shown && shown.bandwidth_series) || []);
    showCounters(shown, active, st);
  }

  // the counters of the run shown, from its data file (none after a server restart until the next run)
  function stats(shown) {
    const st = app.state.stats;
    return st && shown && st.run_dir === shown.run_dir ? st : null;
  }

  function showCounters(shown, active, st) {
    const lag = st && shown && shown.now ? Math.max(0, shown.now - st.time) : 0;    // both are server times
    const part = Boolean(st) && typeof st.read_percent === "number";
    setText(countNote, part ? t("counters incomplete: {p} % of the data read", { p: st.read_percent }) : "");
    countNote.classList.toggle("hidden", !part);
    boardEls.forEach((b) => {
      const c = st && st.boards ? st.boards[String(b.brdID)] : null;
      setText(b.trig, c ? fmtInt(c.triggers) : "—");
      setText(b.rate, c ? fmtRate(c.recent_rate) : "—");
      for (const [el, n, kind] of [[b.short, c && c.short, "warn"], [b.missing, c && c.missing, "bad"], [b.busy, c && c.tbusy_rises, ""]]) {
        setText(el, c ? fmtInt(n) : "—");
        el.className = `n ${!c || !n ? "zero" : kind}`;
      }
      const age = c && c.age !== null && c.age !== undefined ? c.age + lag : null;
      const limit = Math.max(QUIET_S, c && c.recent_rate ? 3 / c.recent_rate : 0);
      const quiet = active && shown.phase === "running" && age !== null && age > limit;
      clear(b.quiet, quiet ? chip(t("quiet {s} s", { s: Math.round(age) }), "warning", "alert") : null);
      if (quiet) b.quiet.title = t("No trigger from this card for {s} s", { s: Math.round(age) });
      b.row.title = c ? `${b.where} · ${t("{w} waveforms · {r} Hz over the whole run", { w: fmtInt(c.waveforms), r: fmtRate(c.rate) })}` : b.where;
    });
  }

  function tile(label, value, note) {
    return h("div.stat", { title: note || "" }, h("span.label", label), h("div.value", value),
             note ? h("div.note", note) : null);
  }

  function showRoot() {
    const R = app.state.root;
    clear(rootBox);
    if (!R) return;
    const last = R.history && R.history.length ? R.history[R.history.length - 1] : null;
    if (R.busy) {
      rootBox.append(h("div.row.nowrap", h("span.led.busy.pulse"), h("span.grow.break.small", busyText(R))),
                     h("div.row.nowrap", h("div.progress.grow", h("span", { style: `width:${R.percent}%` })),
                       app.can("control") ? h("button.btn.btn-sm", { type: "button", onclick: stopConverting }, R.current_kind === "build" ? t("Stop building") : t("Stop converting")) : null));
    } else if (last) {
      const ok = last.status === "ok";
      const built = last.kind === "build";
      rootBox.append(h("div.row.nowrap", h(`span.led.${ok ? "ok" : "warn"}`),
                       h("span.grow.break.small", ok && built ? t("Events: {name} · {e} events, every waveform of the .dat file in one of them", { name: basename(last.root), e: fmtInt(last.events) })
                                                  : ok ? t("ROOT: {name} · {n} waveforms, the same as in the .dat file", { name: basename(last.root), n: fmtInt(last.waveforms_root) })
                                                  : built ? t("Events: {name}: {status} ({message})", { name: basename(last.root || last.dat), status: t(last.status), message: last.message })
                                                  : t("ROOT: {name}: {status} ({message})", { name: basename(last.root || last.dat), status: t(last.status), message: last.message }))));
    }
  }

  // ---- the log ----
  function addLines(lines, reset) {
    const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
    if (reset) log.replaceChildren();
    const frag = document.createDocumentFragment();
    for (const [n, text, err] of lines) frag.appendChild(h(`div.line${err ? ".error" : ""}`, h("span.n", n), h("span", text)));
    log.appendChild(frag);
    while (log.childElementCount > 5000) log.firstChild.remove();
    if (!log.childElementCount) log.appendChild(h("div.empty", t("testDAQ has printed nothing yet.")));
    else if (log.firstChild.classList.contains("empty") && log.childElementCount > 1) log.firstChild.remove();
    if (follow.input.checked && (atEnd || reset)) log.scrollTop = log.scrollHeight;
  }

  // ---- actions ----
  async function checkLinks() {
    try { await post("/api/links/check"); } catch (err) { fail(err); }
  }

  // a start that keeps no data is refused unless the request says it was asked (display_only_ok): the page asks
  // here when the server's configuration has writing off and the page did not ask (K1); undefined: not started
  async function startPost(path, data, what) {
    try { return await post(path, data); } catch (err) {
      if (data.display_only_ok || err.status !== 409 || !err.data || err.data.ask !== "display_only") throw err;
    }
    if (!(await confirmDialog(t("Start without keeping data?"), [what], t("Start without keeping data"), "danger"))) return undefined;
    return post(path, { ...data, display_only_ok: true });
  }

  async function startRun() {
    let p;
    try { p = await get("/api/run/preview"); } catch (err) { fail(err); return; }
    if (p.errors.length || p.others.length || p.busy) {
      await dialog({ title: t("Cannot start"), body: h("ul.problems",
        p.busy ? h("li.error", icon("alert"), t("A run is going already.")) : null,
        p.others.map((o) => h("li.error", icon("alert"), t("testDAQ is already running: pid {pid}", { pid: o.pid }))),
        p.errors.map((e) => h("li.error", icon("alert"), `${e.where}: ${e.message}`))) });
      return;
    }
    const facts = h("dl.facts",
      h("dt", t("Boards")), h("dd", String(p.boards)),
      h("dt", t("Run time")), h("dd", `${p.runtime} s (${fmtDuration(p.runtime)})`),
      h("dt", t("Run record")), h("dd.mono.small", p.runs_folder),
      h("dt", t("Raw data")), h("dd.mono.small", p.display_only ? t("shown live, not kept") : p.simulator
        ? t("in the run folder (simulator)") : p.raw_folder || t("not written")),
      p.free_bytes !== null ? [h("dt", t("Free there")), h("dd", fmtBytes(p.free_bytes))] : null);
    const noData = p.display_only && !p.simulator;
    const noteBox = h("textarea.input.note-input", { rows: "3", maxlength: "4000", "aria-label": t("Note for this run") });
    noteBox.value = app.state.config.note || "";
    const lines = [facts,
      h("div.field", h("label", t("Note for this run: kept with its configuration, in the run folder and next to its data files")), noteBox),
      p.simulator ? h("div.notice.info", icon("info"), t("SIMULATOR: no hardware is used")) : null,
      noData ? h("div.notice.warn", icon("alert"), t(NO_DATA_RUN)) : null,
      p.need_bytes && p.free_bytes !== null && p.free_bytes < p.need_bytes
        ? h("div.notice.warn", icon("alert"), t("WARNING: about {gb} GB are needed at 1.3 triggers per second", { gb: (p.need_bytes / 1e9).toFixed(1) })) : null,
      p.converting ? h("div.notice", icon("info"), t("The ROOT conversion of the last run goes on during this run ({n} file(s) left).", { n: p.converting })) : null,
      ...p.warnings.map((w) => h("div.notice.warn", icon("alert"), `${w.where}: ${w.message}`))];
    if (!(await confirmDialog(t("Start a run of {t} s on {n} boards?", { t: p.runtime, n: p.boards }), lines,
                              noData ? t("Start without keeping data") : t("Start run"), noData ? "danger" : "primary"))) return;
    try {
      const r = await startPost("/api/run/start", { note: noteBox.value, display_only_ok: noData, base: p.config_version }, t(NO_DATA_RUN));
      if (r !== undefined) toast(t("Run started"), "ok");
    } catch (err) {
      if (changed(err)) toast(t("The settings changed after the Start question opened: press Start run again to see them."), "error");
      else fail(err);
    }
  }

  // the note of the run going: that run only (its NAME.conf files follow, run.json keeps every edit); the next runs
  // keep the Configuration page's note (D1Q11). The edit names its run and the note it started from (1.10, C2: one saved
  // after the next run of a sequence began went into that run, and two operators overwrote each other); typed: the
  // text of an edit refused because someone else changed the note meanwhile, shown again with theirs
  async function editRunNote(typed = null) {
    const r = app.state.run;
    if (!r || !r.active) return;
    const start = r.note_editable ?? r.note ?? "";
    const box = h("textarea.input.note-input", { rows: "4", maxlength: "4000", "aria-label": t("Note of this run") });
    box.value = typed ?? start;
    const lines = [typed !== null ? h("div.notice.warn", icon("alert"), t("Someone else changed the note of this run meanwhile: it is now “{note}”. Your text is below; Save puts it in place of theirs.",
                                                                          { note: start.replace(/\s*\n\s*/g, " · ") || "—" })) : null,
      h("div.field", h("label", t("The note of the run going: its NAME.conf files take the new note, and run.json keeps the note at the start and every edit. The next runs keep the note of the Configuration page.")), box),
      r.note !== start ? h("p.hint", { style: "margin:0" }, t("The sequence's line stays after it.")) : null];
    if (!(await confirmDialog(t("Edit the note of this run"), lines, t("Save")))) return;
    try {
      await put("/api/run/note", { note: box.value, run_dir: r.run_dir, base: start });
      toast(t("Note of this run saved"), "ok");
    } catch (err) {
      const changed = err.status === 409 && err.data ? err.data.changed : null;
      if (changed === "note") editRunNote(box.value);
      else if (changed === "run") toast(t("Not saved: the run whose note you edited has ended (a run started since keeps its own note)"), "error");
      else fail(err);
    }
  }

  async function stopRun() {
    try { await post("/api/run/stop"); } catch (err) { fail(err); }
  }

  // the whole configuration with only writeRawFile changed, sent with the version it started from; one made on an
  // older version (someone else's edit meanwhile, a 409) goes once more onto the server's copy of now
  async function setRaw(on) {
    let c = app.state.config;
    for (let k = 0; k < 2 && Boolean(c.config.global.writeRawFile) !== on; k++) {
      const config = { ...c.config, global: { ...c.config.global, writeRawFile: on ? 1 : 0 } };
      try {
        const P = await put("/api/config", { config, base: c.version });
        if (!(P.version < app.state.config.version)) app.state.config = P;       // unless a newer one came meanwhile
        const r = app.state.run, seq = app.state.sequence;
        if ((r && r.active) || (seq && seq.state === "running")) toast(t("Changed for the next run: a run or sequence going keeps its own setting"), "ok");
        break;
      } catch (err) {
        if (k === 0 && err.status === 409 && err.data && err.data.conflict && err.data.current) {
          c = err.data.current;
          if (!(c.version < app.state.config.version)) app.state.config = c;
          continue;
        }
        fail(err);
        break;
      }
    }
    raw.input.checked = rawOn();
    setText(summary, configSummary(app));
  }

  // ---- run sequences ----
  // the line under the run bar: the sequence going (or the last one, for an hour after it ended); one that ended by
  // itself (interrupted, or stopped: a failed run, ...) stays, in warning colour, until the next one starts (1.1: an
  // interrupted sequence was never shown)
  function showSequence(seq) {
    const on = Boolean(seq && seq.state === "running");
    const nowServer = (seq && seq.now ? seq.now : 0) + (seq && seq._at ? Date.now() / 1000 - seq._at : 0);   // (P13)
    const problem = Boolean(seq) && !on && /^(interrupted|stopped):/.test(seq.state || "");
    const noRoom = on && /^no room: /.test(seq.message || "");     // its next run waits for room (1.6): shown as a warning
    const recent = seq && (on || problem || nowServer - (seq.ended || 0) < 3600);
    seqLine.classList.toggle("hidden", !recent);
    if (!recent) return;
    const k = Math.min(seq.index, seq.count - 1);
    const done = (seq.runs || []).filter((x) => x.phase === "finished").length;
    const step = stepText((seq.steps || [])[k], seq.labels[k]);
    const resumed = on && Array.isArray(seq.resumed) && seq.resumed.length ? resumedText(seq.resumed[seq.resumed.length - 1]) : "";
    const what = (!on ? (seq.state === "finished" && done === seq.count ? t("all {n} runs finished", { n: seq.count })
                         : `${seqState(seq.state)} · ${t("{d} of {n} runs finished", { d: done, n: seq.count })}`)
      : seq.message ? `${t("run {k} of {n} · {step}", { k: k + 1, n: seq.count, step })} · ${seqMessage(seq.message)}`
      : seq.next_at ? t("run {k} of {n} starts in a moment · {step}", { k: k + 1, n: seq.count, step })
      : t("run {k} of {n} · {step}", { k: k + 1, n: seq.count, step })) + (resumed ? ` · ${resumed}` : "");
    const key = JSON.stringify([on, problem, what, app.can("control")]);
    if (seqLine.dataset.key === key) return;            // redrawn every second: only when it changed
    seqLine.dataset.key = key;
    clear(seqLine, icon(problem || noRoom ? "alert" : "list"), h("b.small", t("Sequence {id}:", { id: seq.id })), h("span.small.grow.break", what),
          on && app.can("control") ? h("button.btn.btn-sm", { type: "button", onclick: () => post("/api/sequence/stop", { now: false }).catch(fail),
                                                          title: t("The run going finishes; no further runs start (Stop ends the run too)") }, t("Stop after this run")) : null);
    seqLine.classList.toggle("ended", !on && !problem);
    seqLine.classList.toggle("warn", problem || noRoom);
  }

  // why the next run of a sequence waits, as sequence.py writes it, in the page's language
  function seqMessage(text) {
    const room = /^no room: ([\d.]+) GB free in (.+), ([\d.]+) GB needed; looking again every ([\d.]+) s$/.exec(text);    // (1.6)
    if (room) return t("waiting for room: {free} GB free in {folder}, {need} GB needed; looking again every {s} s", { free: room[1], folder: room[2], need: room[3], s: room[4] });
    if (/^waiting/.test(text)) return t("waiting: testDAQ is still running");
    const m = /^retrying (\d+) of (\d+) in (\d+) s: ([\s\S]*)$/.exec(text);         // a file-system error (1.11)
    return m ? t("could not start, trying again in {s} s ({k} of {n}): {why}", { s: m[3], k: m[1], n: m[2], why: m[4] }) : text;
  }

  // the server's "resumed after a server restart at TIME" in the page's language
  function resumedText(text) {
    const m = /^resumed after a server restart at (.+)$/.exec(String(text));
    return m ? t("resumed after a server restart at {time}", { time: m[1] }) : String(text);
  }

  // a step of a sequence in the page's language (label: the server's English one, if the step is not known)
  function stepText(step, label) {
    if (!step || typeof step !== "object") return label;
    if (step.repeat) return t("repeat {k} of {n}", { k: step.repeat, n: step.of });
    const v = step.target !== "threshold" ? `${step.target} = ${step.value}`
      : step.board === null || step.board === undefined ? t("threshold = {v} on every board", { v: step.value })
      : t("threshold = {v} on brdID {b}", { v: step.value, b: step.board });
    return step.per ? t("{v} ({r} of {n})", { v, r: step.r, n: step.per }) : v;
  }

  // the state of a sequence in the page's language: the fixed words, with the server's reason kept as it is
  function seqState(state) {
    if (state === "finished") return t("finished");
    if (SEQ_ENDS.includes(state)) return t(state);
    const by = /^stopped by (.*)$/.exec(state || "");          // (P16: never matched, so it stayed English)
    if (by) return t("stopped by {who}", { who: by[1] });
    const m = /^(stopped|interrupted): (.*)$/.exec(state || "");
    if (!m) return state;
    const failed = /^run (\d+) failed$/.exec(m[2]);
    if (failed) return t("stopped: run {k} failed", { k: failed[1] });
    const room = /^run (\d+) not started: ([\d.]+) GB free in (.+), ([\d.]+) GB needed$/.exec(m[2]);     // (1.6)
    if (room) return t("stopped: run {k} not started: {free} GB free in {folder}, {need} GB needed", { k: room[1], free: room[2], folder: room[3], need: room[4] });
    return `${m[1] === "interrupted" ? t("interrupted") : t("stopped")}: ${m[2]}`;
  }

  async function sequenceDialog() {
    const cfg = app.state.config.config, g = cfg.global, version = app.state.config.version;     // sent with the start (1.15)
    let kept = null;            // the last sequence's settings (this browser); none when storage is off or spoilt
    try { kept = JSON.parse(store("seq.last") || "null"); } catch (e) { kept = null; }
    const st = { kind: "repeat", count: 5, duration_s: g.daqruntime || 10, target: "threshold", board: "", values: "50, 100, 150, 200",
                 runs_per_value: 1, stop_on_failure: true, ...(kept && typeof kept === "object" && !Array.isArray(kept) ? kept : {}) };
    if (!["repeat", "scan"].includes(st.kind)) st.kind = "repeat";
    if (!TARGETS.some(([v]) => v === st.target)) st.target = "threshold";
    if (typeof st.values !== "string") st.values = "";
    const num = (key, lo, hi, label, width = "110px") => h("input.input.num", { type: "number", min: String(lo), max: String(hi), step: "1", value: String(st[key]),
                                                                              style: `width:${width}`, "aria-label": label, "data-key": key,
                                                                       oninput: (e) => { st[key] = e.target.value === "" ? "" : Number(e.target.value); clear(listBox); } });
    const repeatBox = h("div.form-grid", ...field2(t("number of runs"), num("count", 1, 1000, t("number of runs"))));
    const targetSel = h("select.input", { onchange: () => { st.target = targetSel.value; showKind(); } },
                        TARGETS.map(([v, l]) => h("option", { value: v }, t(l))));
    targetSel.value = st.target;
    const boardSel = h("select.input", { onchange: () => { st.board = boardSel.value; clear(listBox); } },
                       [h("option", { value: "" }, t("every board")),
                        ...cfg.boards.map((b, i) => h("option", { value: String(b.brdID) }, `${t("Board {n}", { n: i + 1 })} · brdID ${b.brdID}`))]);
    boardSel.value = String(st.board);
    if (boardSel.value !== String(st.board)) { st.board = ""; boardSel.value = ""; }   // removed since: every board
    const valuesIn = h("input.input", { value: st.values, style: "width:min(360px,100%)", "aria-label": t("values"),
                                        oninput: () => { st.values = valuesIn.value; clear(listBox); } });
    const from = h("input.input.num", { type: "number", style: "width:90px", placeholder: t("from"), "aria-label": t("from") });
    const to = h("input.input.num", { type: "number", style: "width:90px", placeholder: t("to"), "aria-label": t("to") });
    const step = h("input.input.num", { type: "number", style: "width:90px", placeholder: t("step"), "aria-label": t("step") });
    const fill = h("button.btn.btn-sm", { type: "button", onclick: () => {
      const a = Math.round(Number(from.value)), b = Math.round(Number(to.value)), d = Math.max(1, Math.round(Math.abs(Number(step.value)) || 1));
      if (!Number.isFinite(a) || !Number.isFinite(b) || from.value === "" || to.value === "") { toast(t("Give from and to"), "error"); return; }
      const out = [];
      for (let v = a; a <= b ? v <= b : v >= b; v += a <= b ? d : -d) { out.push(v); if (out.length >= 200) break; }
      valuesIn.value = st.values = out.join(", ");
      clear(listBox);
    } }, t("Fill in"));
    const boardRow = field2(t("on"), boardSel, t("the threshold of every channel that is read out; the others keep theirs"));
    const scanBox = h("div.form-grid",
      ...field2(t("change"), targetSel), ...boardRow,
      ...field2(t("values"), valuesIn, t("whole numbers, separated by commas")),
      ...field2("", [from, to, step, fill], t("or from … to … in steps of …")),
      ...field2(t("runs per value"), num("runs_per_value", 1, 100, t("runs per value"), "90px")));
    const listBox = h("div.small.seq-list", { "aria-live": "polite" });
    const kindSeg = segmented([["repeat", t("repeat")], ["scan", t("scan")]], st.kind, (v) => { st.kind = v; showKind(); }, { label: t("kind") });
    const stopFail = h("input", { type: "checkbox", checked: st.stop_on_failure !== false, onchange: () => { st.stop_on_failure = stopFail.checked; } });
    function showKind() {
      repeatBox.classList.toggle("hidden", st.kind !== "repeat");
      scanBox.classList.toggle("hidden", st.kind !== "scan");
      for (const el of boardRow) el.classList.toggle("hidden", st.target !== "threshold");
      clear(listBox);
    }
    function spec() {
      const out = { kind: st.kind, duration_s: st.duration_s, stop_on_failure: st.stop_on_failure !== false };
      if (st.kind === "repeat") out.count = st.count;
      else Object.assign(out, { target: st.target, board: st.target === "threshold" ? st.board : "", values: st.values, runs_per_value: st.runs_per_value });
      return out;
    }
    const body = h("div.stack",
      app.state.settings.values.use_simulator ? h("div.notice.info", icon("info"), t("SIMULATOR: no hardware is used"))
        : !g.writeRawFile ? h("div.notice.warn", icon("alert"), t(NO_DATA_SEQ)) : null,
      h("p.hint", { style: "margin:0" }, t("Runs of the configuration one after the other, each stopping at its run time; every run gets its own folder and data files, and a line after its note that names the step. The configuration being edited is not changed.")),
      h("div.row", kindSeg, h("span.label", t("each run")), num("duration_s", 1, 65535, t("each run")), h("span.text2", t("s"))),
      repeatBox, scanBox,
      h("label.row.nowrap", stopFail, t("stop the sequence when a run fails")),
      h("div.row", h("button.btn.btn-sm", { type: "button", onclick: async () => {
        try {
          const r = await post("/api/sequence/plan", spec());
          clear(listBox, h("b", t("{n} runs, {d} in all:", { n: r.count, d: fmtDuration(r.total_s) })),
                h("ol", r.runs.slice(0, 50).map((l, i) => h("li", stepText((r.steps || [])[i], l)))),
                r.runs.length > 50 ? h("div.hint", t("… and {n} more", { n: r.runs.length - 50 })) : null,
                r.need_bytes && r.free_bytes !== null && r.free_bytes < r.need_bytes
                  ? h("div.notice.warn", icon("alert"), t("WARNING: about {gb} GB are needed at 1.3 triggers per second", { gb: (r.need_bytes / 1e9).toFixed(1) })) : null,
                ...r.others.map((o) => h("div.notice.warn", icon("alert"), t("testDAQ is already running: pid {pid}", { pid: o.pid }))),
                ...r.warnings.map((w) => h("div.notice.warn", icon("alert"), `${w.where}: ${w.message}`)));
        } catch (err) { clear(listBox, h("span.warn-text", err.message)); }
      } }, icon("list"), t("Show the runs"))),
      listBox);
    async function start() {        // true: started; undefined: the window stays; false: closed, the settings changed
      try {
        return (await startPost("/api/sequence/start", { ...spec(), base: version }, t(NO_DATA_SEQ))) === undefined ? undefined : true;
      } catch (err) {
        if (!changed(err)) throw err;
        toast(t("The settings changed after this window opened: open Sequence… again to see them."), "error");
        return false;
      }
    }
    showKind();
    const go = await dialog({ title: t("Run sequence"), body, wide: true,
                              actions: [{ label: t("Cancel"), value: false }, { label: t("Start the sequence"), kind: "primary", icon: "run", run: start }] });
    store("seq.last", JSON.stringify(st));
    if (go) toast(t("The sequence started"), "ok");
  }

  function field2(label, control, hint) {           // a row of the sequence form: label | control, hint
    const cell = h("div.seq-field", Array.isArray(control) ? h("div.row", control) : control, hint ? h("div.hint", hint) : null);
    return [h("span.label", label), cell];
  }

  async function killRun() {
    if (!(await confirmDialog(t("Kill testDAQ"), [t("End testDAQ at once? The end of the data file can be lost and the boards stay running until the next run.")],
                              t("Kill"), "danger"))) return;
    try { await post("/api/run/kill"); } catch (err) { fail(err); }
  }

  async function stopConverting() {
    try { await post("/api/root/cancel"); } catch (err) { fail(err); }
  }

  // ---- first draw, then updates ----
  setText(summary, configSummary(app));
  buildBoards();
  addLines(app.state.log.slice(-3000), true);
  showRoot();
  const timer = setInterval(showRun, 1000);

  return {
    update(type, msg) {
      if ((type === "run" || type === "config") && boardsKey() !== shownKey) buildBoards();   // any brdID or address
      if (type === "run" || type === "stats") showRun();
      else if (type === "log") addLines(msg.lines, false);
      else if (type === "log_reset") addLines([], true);
      else if (type === "links") showLinks();
      if (tab === "setup" && (type === "run" || type === "config" || type === "stats")) setup.render();
      if (type === "sequence") showRun();
      else if (type === "root" || type === "root_done") showRoot();
      else if (type === "config" || type === "settings") {
        setText(summary, configSummary(app));
        raw.input.checked = rawOn();
        convert.input.checked = app.state.settings.values.convert_to_root;
        build.input.checked = app.state.settings.values.build_events;
      }
      waves.update(type, msg);
    },
    restyle() { plot.restyle({ xLabel: t("run time (s)"), yLabel: "MB/s" }); waves.restyle(); showRun(); },
    unmount() { clearInterval(timer); plot.destroy(); waves.unmount(); },
  };
}
