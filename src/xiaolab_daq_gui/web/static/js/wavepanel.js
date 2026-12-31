// The waveform panel of the Run page: the channels of one board, live from the run or from a ROOT or .dat file.
// The plots are the panel (el); their controls (controls) go into the Run page's Plot tab: what to show (source,
// board, the channels shown with Channels…, trigger), then how (ADC range, the dashed trigger and threshold lines,
// what a drag does). The plots share the x window: a drag or the mouse wheel zooms all of them to the same samples,
// which the server sends in full detail; in Measure mode a drag marks the same range on every plot instead, and the
// table under the plots gives its numbers per channel (computed by the server from all the samples, not from the
// thinned curve). The x axes give each sample's time from the trigger too, and the cursor is one dashed line on
// every plot at once, labelled with its sample and time (each plot's readout gives its value there).
// × on a plot closes it: its channel leaves the channels shown and the server is no longer asked for it. Close file
// lets go of the file: the plots show nothing until Live or another file is chosen, and the server closes it.
// The scope tools (as in Vx27webDAQ, after WaveDump2): Plot Waveforms, FFT (the mean power of the newest N records)
// or Histogram (the sample values of the records), the mean of the newest 4/16/64 waveforms, the y axis in ADC or
// mV from the baseline. Live, the server makes them from the records of the newest second, anew every second
// (v1.0.39; a channel without a record in it: its own newest second, marked with its age, D7Q8); for a file it sends
// every sample and the page works them out over the triggers shown (dsp.js).
// Pause keeps what is shown, every sample: zoom, the wheel and Measure work on that copy. Live, the line under the
// subtitle says how old the newest trigger shown is.
import { get, post } from "./api.js";
import { T, t } from "./i18n.js";
import { ADC_MAX, MV_PER_ADC, SAMPLE_NS, WavePlot, XYPlot, fmtTime } from "./plots.js";
import { Ring, SampleHistogram, envelope, measure, powerSpectrum, scaledPower, spectrumDb } from "./dsp.js";
import { basename, chip, chooseFile, clear, fail, fmtInt, fmtNum, h, icon, runCards, segmented, setText, splitter, store, toast } from "./ui.js";
import { channelPicker, defaultChannels, rangesText } from "./chanpick.js";
import { combinedView } from "./combined.js";

const RANGES = [["auto", T("Auto")], ["full", T("Full scale")], ["custom", T("Custom")], ["baseline", T("Baseline ± N")]];
const CHANNELS = 8;
const PLOTS = [["wave", T("Waveforms")], ["fft", T("FFT")], ["hist", T("Histogram")]];
const AVERAGES = [1, 4, 16, 64];
const BASELINE_N = 20;          // a waveform's baseline: the mean of its first 20 samples (as the server's)
const LIVE_PLOT_MS = 1000;      // live, the plots show the newest second once a second, whatever the refresh setting
                                // (no eye follows faster): its newest record, or the means, FFT, histograms of its records
const AGE_WARN_S = 5;           // live: data shown older than this lag behind the run (testDAQ writes within ~1 s)
const SETUP_LONG_S = 60;        // a run's start: testDAQ sets up the boards in about 20 s; after this long the empty
                                // plots say that it takes longer than usual (D7Q8)

function loadJSON(key, fallback) {
  try { return { ...fallback, ...(JSON.parse(store(key) || "null") || {}) }; } catch (e) { return { ...fallback }; }
}

// the files the plots opened since the last Close file: Close file asks the server to close them all. Kept while
// the browser page is open, also when the Run page is left and opened again
const openedFiles = new Set();

// onBoard(brdID): called whenever the board shown changes (the Run page marks its card)
export function wavePanel(app, { onBoard } = {}) {
  const panel = h("section.wave-panel", { "aria-label": t("Waveforms") });       // the plots (the main part of the page)
  const controls = h("div.plot-controls", { "aria-label": t("Plot controls") });  // their controls (the Plot tab)
  const sub = h("div.wave-sub");
  const ageLine = h("div.wave-sub.num.hidden", { title: t("How old the newest trigger on these plots is: the server puts the trigger times on the clock by the soonest it found a trigger in the data file (the few ms from the board to the file are not counted), and half the time this page waited for the answer is added") });

  // ---- what to show ----
  // "file" and no file: after Close file, no plot until Live or another file is chosen (also after a reload)
  let source = store("wave.source") === "file" ? "file" : "live";
  let file = store("wave.file") || "", fileInfo = null, trigger = 0, paused = false, zoom = null, enlarged = null;
  let compared = null;          // what the records are compared with (the server's "settings" of the view)
  let t0 = null;                // the trigger's sample in the records shown (time 0), null if not known
  let range = loadJSON("wave.range", { mode: "auto", lo: 8000, hi: 9000, half: 200 });
  let lines = loadJSON("wave.lines", { trigger: false, threshold: false });
  let mouse = store("wave.mouse") === "measure" ? "measure" : "zoom";
  let span = null;              // [m0, m1): the range measured on every plot
  let sel = [];                 // the channels shown, of the board shown
  const seenEnabled = new Map();  // brdID -> per channel read out or not, as the newest view said
  let opening = 0;              // counts the files opened: the answer for one opened before is dropped
  let plotMode = PLOTS.some(([k]) => k === store("wave.plot")) ? store("wave.plot") : "wave";
  let avgN = AVERAGES.includes(Number(store("wave.avg"))) ? Number(store("wave.avg")) : 1;
  let yUnit = store("wave.unit") === "mv" ? "mv" : "adc";
  let frozen = null, freezing = 0;  // Pause: the records kept (every sample of the channels shown); counts the asks
  let viewMode = store("wave.view") === "combined" ? "combined" : "channels";
  const sourceSeg = segmented([["live", t("Live")], ["file", t("File")]], source, (v) => setSource(v), { label: t("Source") });
  const fileName = h("span.chip", { title: "" });
  const openBtn = h("button.btn.btn-sm", { type: "button", onclick: pickFile }, icon("folder"), t("Open file…"));
  const closeFileBtn = h("button.btn.btn-sm", { type: "button", onclick: () => closeFile(),
                                               title: t("Close the file: the plots let go of it and show nothing until you choose Live or open a file, and the server closes it") },
                         icon("close"), t("Close file"));
  const boardSel = h("select.input", { "aria-label": t("Board"), onchange: () => boardChanged() });
  const pickText = h("span.num");
  const pickBtn = h("button.btn.btn-sm", { type: "button", "aria-expanded": "false", onclick: () => togglePicker(),
                                          title: t("Choose the channels to show") }, icon("grid"), pickText);
  const picker = channelPicker({ label: t("Channels shown"), onChange: (list) => setSel(list) });
  const pickBox = h("div.chan-box.hidden", picker.el);
  const trigInput = h("input.input.num", { type: "number", min: "0", value: "0", "aria-label": t("Trigger"),
                                           onchange: () => setTrigger(Number(trigInput.value) || 0) });
  const trigCount = h("span.text2.small.num");
  const trigGroup = h("div.group", h("span.label", t("Trigger")),
                      h("div.stepper", h("button.btn.btn-sm.btn-icon", { type: "button", "aria-label": t("Previous trigger"), onclick: () => setTrigger(trigger - 1) }, icon("left")),
                        trigInput, h("button.btn.btn-sm.btn-icon", { type: "button", "aria-label": t("Next trigger"), onclick: () => setTrigger(trigger + 1) }, icon("right"))),
                      trigCount);
  const pauseBtn = h("button.btn.btn-sm", { type: "button", "aria-pressed": "false", onclick: () => setPaused(!paused),
                                           title: t("Keep the newest record of each channel shown: zoom and Measure then work on that copy until Pause again") },
                     icon("pause"), t("Pause"));
  const allBtn = h("button.btn.btn-sm", { type: "button", onclick: () => enlarge(null) }, icon("shrink"), t("Show all channels"));

  // ---- how to show it ----
  const rangeSeg = segmented(RANGES.map(([k, v]) => [k, t(v)]), range.mode, (v) => setRange({ mode: v }), { label: t("ADC range") });
  rangeSeg.title = t("The y axis of all plots: fitted to each waveform, the whole 14-bit scale, a range you type, or each channel's baseline (the mean of its first 20 samples) ± N counts");
  const lo = h("input.input.num", { type: "number", min: "0", max: String(ADC_MAX), value: String(range.lo), "aria-label": t("from"),
                                    onchange: () => setRange({ lo: Number(lo.value) }) });
  const hi = h("input.input.num", { type: "number", min: "0", max: String(ADC_MAX), value: String(range.hi), "aria-label": t("to"),
                                    onchange: () => setRange({ hi: Number(hi.value) }) });
  const half = h("input.input.num", { type: "number", min: "1", max: String(ADC_MAX), value: String(range.half), "aria-label": "± N",
                                      title: t("Half the height of the y axis, in ADC counts, around each channel's baseline"),
                                      onchange: () => setRange({ half: Number(half.value) }) });
  const customBox = h("div.group", lo, h("span.text2", "–"), hi);
  const halfBox = h("div.group", h("span.text2", "±"), half, h("span.text2.small", t("counts")));
  const trigLineBtn = h("button.btn.btn-sm", { type: "button", "aria-pressed": "false", onclick: () => setLines({ trigger: !lines.trigger }),
                                               title: t("A dashed line at the trigger: sample 2 × pulse_pre of the settings the data were taken with") },
                        icon("vdash"), t("Trigger time"));
  const thrLineBtn = h("button.btn.btn-sm", { type: "button", "aria-pressed": "false", onclick: () => setLines({ threshold: !lines.threshold }),
                                              title: t("A dashed line at each channel's trigger threshold: its baseline − the threshold for negative pulses, + for positive ones (pulsePolarity); trigger modes 0 and 2 use it") },
                       icon("hdash"), t("Threshold"));
  const mouseSeg = segmented([["zoom", t("Zoom")], ["measure", t("Measure")]], mouse, (v) => setMouse(v), { label: t("Mouse") });
  mouseSeg.title = t("What a drag across a plot does: zoom all plots to that range, or measure that range on all plots. The mouse wheel over a plot zooms the time axis in either mode.");
  const resetBtn = h("button.btn.btn-sm", { type: "button", onclick: () => { resetZoom(); load(true); },
                                            title: t("Every plot back to the whole waveform and the ADC range chosen here") }, icon("reset"), t("Reset zoom"));
  const plotSeg = segmented(PLOTS.map(([k, v]) => [k, t(v)]), plotMode, (v) => setPlot(v), { label: t("Plot") });
  plotSeg.title = t("Waveforms; FFT: the spectrum of each waveform (its mean taken off, a Hann window) in dB of full scale; Histogram: how often each ADC value came, live in the newest second, for a file over the triggers shown so far");
  const avgSel = h("select.input", { "aria-label": t("Average"), title: t("Waveforms and FFT: each record, or the mean of the newest N records"),
                                    onchange: () => { avgN = Number(avgSel.value); store("wave.avg", avgN); restart(); } },
                   AVERAGES.map((n) => h("option", { value: String(n) }, n === 1 ? t("each record") : t("mean of {n}", { n }))));
  avgSel.value = String(avgN);
  const unitSeg = segmented([["adc", "ADC"], ["mv", "mV"]], yUnit, (v) => setUnit(v), { label: t("Y axis") });
  unitSeg.title = t("ADC counts, or mV from each channel's baseline (about 0.11 mV a count, as testdaq.conf says)");
  const restartBtn = h("button.btn.btn-sm", { type: "button", onclick: () => restart(), title: t("Start the means and the histograms again") },
                      icon("refresh"), t("Restart"));
  const avgGroup = h("div.group", h("span.label", t("Average")), avgSel);
  const unitGroup = h("div.group", h("span.label", t("Y axis")), unitSeg);
  const rangeGroup = h("div.group", h("span.label", t("ADC range")), rangeSeg, customBox, halfBox);
  const linesGroup = h("div.group", h("span.label", t("Lines")), trigLineBtn, thrLineBtn);
  const mouseGroup = h("div.group", h("span.label", t("Mouse")), mouseSeg);
  const viewSeg = segmented([["channels", t("Channels")], ["combined", t("Combined")]], viewMode, (v) => setView(v), { label: t("View") });
  viewSeg.title = t("Channels: the channels of one board, each in its own plot. Combined: channels of several boards in one plot, from the same moment");
  const boardGroup = h("div.group", h("span.label", t("Board")), boardSel);
  const chanGroup = h("div.group", h("span.label", t("Channels")), pickBtn);
  const howStack = h("div.ctl-stack",
    h("div.group", h("span.label", t("Plot")), plotSeg), avgGroup, unitGroup, rangeGroup, linesGroup, mouseGroup,
    h("div.row.wrap.ctl-buttons", restartBtn, resetBtn));
  const combo = combinedView(app, { getSource: () => ({ source, file }), onFiles: (paths) => paths.forEach((p) => openedFiles.add(p)),
                                    isPaused: () => paused, release: () => setPaused(false) });
  controls.append(
    h("div.ctl-stack",
      h("div.group", h("span.label", t("View")), viewSeg),
      h("div.group", h("span.label", t("Source")), sourceSeg, openBtn, closeFileBtn), fileName,
      boardGroup, chanGroup),
    pickBox,
    h("div.ctl-stack", trigGroup, h("div.row.wrap.ctl-buttons", pauseBtn, allBtn)),
    howStack, combo.controls);
  panel.append(sub, ageLine);

  // ---- the plots, and the measurement under them ----
  const wrap = h("div.wave-wrap");
  const grid = h("div.wave-grid");
  const noneText = h("span.grow");
  const noneBox = h("div.notice.info.hidden", icon("info"), noneText);     // no plot: why, and what to do
  wrap.append(noneBox, grid);
  const spanText = h("span.text2.small.num");
  const measureRows = h("tbody");
  const measureBox = h("div.card.fill.measure-box",
    h("div.card-head", h("h2.card-title", t("Measure")), spanText, h("span.spacer"),
      h("button.btn.btn-sm", { type: "button", onclick: () => setSpan(null) }, icon("reset"), t("Clear"))),
    h("div.card-body.flush.table-wrap",
      h("table.table.measure-table",
        h("thead", h("tr", h("th", t("Channel")),
                     h("th.n", { title: t("Lowest sample in the range (ADC)") }, t("min")),
                     h("th.n", { title: t("Highest sample in the range (ADC)") }, t("max")),
                     h("th.n", { title: t("Mean of the samples in the range (ADC)") }, t("mean")),
                     h("th.n", { title: t("Standard deviation of the samples in the range (ADC)") }, "σ"),
                     h("th.n", { title: t("The sample farthest from the baseline (the mean of the first 20 samples), minus the baseline (ADC)") }, t("peak")),
                     h("th.n", { title: t("Where the peak is: the sample, and its time from the trigger") }, t("at")),
                     h("th.n", { title: t("The samples at the two edges of the range, and their difference (like two cursors)") }, t("edges (Δ)")),
                     h("th.n", { title: t("Sum of (sample − baseline) over the range, times 2 ns (ADC·ns)") }, t("area (ADC·ns)")))),
        measureRows)));
  const body = splitter(wrap, measureBox, { key: "wave.measure", vertical: true, initial: 0.64, min: 110 });
  body.classList.add("wave-body");
  body.showSecond(false);
  panel.appendChild(body);
  panel.appendChild(combo.el);
  const cards = [];                  // card c shows channel c of the board shown, when it is one of those shown
  for (let c = 0; c < CHANNELS; c++) {
    const title = h("span.wave-title"), meta = h("span.wave-meta"), warn = h("span"), read = h("span.wave-read");
    const expand = h("button.btn.btn-ghost.btn-sm.btn-icon", { type: "button", "aria-label": t("This channel alone"),
                                                               title: t("This channel alone, or all channels again"),
                                                               onclick: () => enlarge(enlarged === c ? null : c) }, icon("expand"));
    const shut = h("button.btn.btn-ghost.btn-sm.btn-icon", { type: "button", "aria-label": t("Close this plot"),
                                                             title: t("Close this plot: its channel is not asked for any more. Channels… shows it again"),
                                                             onclick: () => closeCard(c) }, icon("close"));
    const plotEl = h("div.plot"), xyEl = h("div.plot.hidden"), empty = h("div.wave-empty.hidden");
    const card = h("div.wave", h("div.wave-head", title, meta, warn, read, expand, shut), h("div.wave-plot", plotEl, xyEl, empty));
    grid.appendChild(card);
    const plot = new WavePlot(plotEl, { readout: read, onZoom: (x0, x1) => zoomAll(x0, x1), onMeasure: (x0, x1) => setSpan([x0, x1]),
                                        onWheel: (x0, x1) => wheelZoom(x0, x1), onReset: () => { resetZoom(); load(true); },
                                        sync: "xiaolab-wave" });      // one dashed cursor line on every plot
    plot.setRange(range);
    plot.setShow(lines);
    plot.setMouse(mouse);
    plot.setUnit(yUnit, MV_PER_ADC);
    const cells = Array.from({ length: 9 }, (_, i) => h(i ? "td.n" : "td"));
    const row = h("tr", cells);
    measureRows.appendChild(row);
    cards.push({ card, title, meta, warn, read, plot, empty, expand, row, cells, plotEl, xyEl, xy: null,
                 ring: new Ring(avgN), hist: new SampleHistogram(), accKey: null, taken: new Set(), nEvents: 0,
                 waiting: "" });    // a live plot without a record: its text of before (showWaiting)
  }
  let lastBins = 0;
  const ro = new ResizeObserver(() => layout());
  ro.observe(wrap);

  // 4 plots a row when there is room, else 2 or 1; the rows share the height of the panel
  function layout() {
    const w = wrap.clientWidth, hh = wrap.clientHeight;
    if (!w) return;
    const shown = enlarged === null ? sel.length : 1;
    const cols = shown === 1 ? 1 : w >= 760 ? 4 : w >= 380 ? 2 : 1;
    const rows = Math.max(1, Math.ceil(shown / cols));
    grid.style.setProperty("--cols", cols);
    grid.style.gridAutoRows = `${Math.max(150, Math.floor((hh - 10 * (rows - 1)) / rows))}px`;
    if (lastBins && Math.abs(wantBins() - lastBins) / lastBins > 0.25) load(true);   // much wider or narrower now
  }

  function wantBins() {
    const card = cards.find((x) => !x.card.classList.contains("hidden")) || cards[0];
    return Math.min(2000, Math.max(200, Math.round(card.card.clientWidth * (window.devicePixelRatio || 1))));
  }

  function enlarge(c) {
    enlarged = c;
    allBtn.classList.toggle("hidden", c === null);
    cards.forEach((x) => x.expand.replaceChildren(icon(c === null ? "expand" : "shrink")));
    showCards();
  }

  // ---- the view: one board's channels, or several boards' channels in one plot (combined.js) ----
  function setView(v) {
    viewMode = v;
    store("wave.view", v);
    viewSeg.set(v);
    shownAge = null;              // the age line waits for the next view (E7)
    const comb = v === "combined";
    for (const x of [boardGroup, chanGroup, howStack, sub, body]) x.classList.toggle("hidden", comb);
    if (comb) togglePicker(false);
    combo.setActive(comb);
    showControls();
    if (!comb) { layout(); load(true); }
    showAge();
  }

  // ---- the channels shown (Channels…, ×): each board keeps its own choice in this browser ----
  function boardEnabled() {
    const id = Number(boardSel.value);
    if (seenEnabled.has(id)) return seenEnabled.get(id);
    if (source === "file") return null;
    const b = app.state.config.config.boards.find((x) => x.brdID === id);
    return b ? Array.from({ length: CHANNELS }, (_, c) => Boolean((b.channelenable >> c) & 1)) : null;
  }

  function loadSel() {
    let kept = null;
    try { kept = JSON.parse(store(`wave.sel.${boardSel.value}`) || "null"); } catch (e) { kept = null; }
    sel = Array.isArray(kept) ? kept.filter((c) => Number.isInteger(c) && c >= 0 && c < CHANNELS) : defaultChannels(CHANNELS);
    showPick();
  }

  function setSel(list) {
    sel = [...new Set(list)].filter((c) => c >= 0 && c < CHANNELS).sort((a, b) => a - b);
    store(`wave.sel.${boardSel.value}`, JSON.stringify(sel));
    setText(pickText, sel.length ? `${rangesText(sel)} (${sel.length})` : t("none"));
    showCards();
    load(true);
  }

  function showPick() {
    setText(pickText, sel.length ? `${rangesText(sel)} (${sel.length})` : t("none"));
    picker.set({ channels: CHANNELS, enabledList: boardEnabled(), selected: sel });
  }

  function togglePicker(open) {
    const showIt = open ?? pickBox.classList.contains("hidden");
    pickBox.classList.toggle("hidden", !showIt);
    pickBtn.classList.toggle("on", showIt);
    pickBtn.setAttribute("aria-expanded", showIt ? "true" : "false");
    if (showIt) showPick();
  }

  // the cards of the channels shown (in channel order), the others hidden; with none, a notice says what to do
  function showCards() {
    // a channel enlarged that is not shown any more (another board, its ×, Channels…) is not enlarged any more,
    // with the icons and buttons of all channels (E10: another board then hid every plot; E18: the icons and
    // "Show all channels" stayed as for one channel)
    if (enlarged !== null && !sel.includes(enlarged)) { enlarge(null); return; }
    // after Close file, or a file without any waveform (P14: the plots before stayed on screen): no plot
    const empty = source === "file" && file && fileInfo && !Object.keys(fileInfo.boards || {}).length;
    const noFile = (source === "file" && !file) || empty;
    cards.forEach((x, c) => {
      const on = sel.includes(c);
      if (!on || noFile) release(x);
      x.card.classList.toggle("hidden", noFile || !on || (enlarged !== null && enlarged !== c));
      x.row.classList.toggle("hidden", noFile || !on);
    });
    setText(noneText, empty ? t("This file has no waveforms")
                      : noFile ? t("No file is open: Open file… (Plot tab) shows one, Live the newest waveforms")
                      : t("No plot is open: choose the channels to show with Channels… (Plot tab)"));
    noneBox.classList.toggle("hidden", !noFile && sel.length > 0);
    layout();
  }

  // a plot closed: its channel leaves the channels shown, so the server is not asked for it any more
  function closeCard(c) {
    if (frozen) frozen = { ...frozen, channels: frozen.channels.filter((ch) => ch.ch !== c) };
    setSel(sel.filter((k) => k !== c));
    showPick();
  }

  // a card that shows no channel keeps nothing
  function release(x) {
    clearCard(x);
    x.accKey = null;
    if (x.xy) { x.xy.destroy(); x.xy = null; }
    x.plot.setView(null);
    setText(x.title, "");
    clear(x.meta);
    clear(x.warn);
    x.empty.classList.add("hidden");
    x.waiting = "";
    x.cells.forEach((cell, i) => setText(cell, i ? "—" : ""));
  }

  // ---- state of the controls ----
  // live: the cards of the run going (else of the last run), not of the configuration being edited (P3); a file:
  // the cards it holds
  function boards() {
    const list = runCards(app).map((b, i) => ({ id: b.brdID, text: t("Board {n} · {ip}", { n: i + 1, ip: b.IP }) }));
    if (source === "file" && fileInfo) {
      for (const id of Object.keys(fileInfo.boards).map(Number)) {
        if (!list.some((b) => b.id === id)) list.push({ id, text: `brdID ${id}` });
      }
      return list.filter((b) => b.id in fileInfo.boards || String(b.id) in fileInfo.boards);
    }
    return list;
  }

  let boardsShown = "";
  function fillBoards(onlyIfChanged = false) {
    const keep = Number(boardSel.value || store("wave.board") || 0);
    const list = boards();
    const key = list.map((b) => `${b.id}:${b.text}`).join(",");
    if (onlyIfChanged && key === boardsShown && boardSel.options.length) return;   // a run message: the same cards
    boardsShown = key;
    const was = boardSel.value;
    clear(boardSel, list.map((b) => h("option", { value: String(b.id) }, b.text)));
    if (list.some((b) => b.id === keep)) boardSel.value = String(keep);
    if (was && boardSel.value !== was) { boardChanged(); return; }   // another card: its plots (P3: the old card's
    loadSel();                                                        // stayed under the new name)
    if (onBoard) onBoard(Number(boardSel.value));
  }

  function boardChanged() {
    store("wave.board", boardSel.value);
    zoom = null;
    resetZoom();
    loadSel();
    showCards();
    retake();
    if (onBoard) onBoard(Number(boardSel.value));
  }

  // the data begin again (another board, file or source): the means and histograms start empty, and at Pause the
  // new board's newest records are kept
  function retake() {
    if (source === "live" && paused) { clearAcc(); freeze(); } else restart();
  }

  // show the waveforms of board brdID; false if the source shown (a file) has none of it
  function showBoard(id) {
    if (![...boardSel.options].some((o) => o.value === String(id))) return false;
    if (boardSel.value !== String(id)) { boardSel.value = String(id); boardChanged(); }
    return true;
  }

  function showControls() {
    sourceSeg.set(source);
    const isFile = source === "file", noFile = isFile && !file;
    trigGroup.classList.toggle("hidden", !isFile || noFile || viewMode === "combined");
    pauseBtn.classList.toggle("hidden", isFile);
    fileName.classList.toggle("hidden", !isFile || !file);
    closeFileBtn.classList.toggle("hidden", !isFile || !file);
    setText(fileName, basename(file));
    fileName.title = file;
    customBox.classList.toggle("hidden", range.mode !== "custom");
    halfBox.classList.toggle("hidden", range.mode !== "baseline");
    allBtn.classList.toggle("hidden", enlarged === null || viewMode === "combined");
    for (const [btn, on] of [[trigLineBtn, lines.trigger], [thrLineBtn, lines.threshold]]) {
      btn.classList.toggle("on", on);
      btn.setAttribute("aria-pressed", on ? "true" : "false");
    }
    mouseSeg.set(mouse);
    const wave = plotMode === "wave";
    for (const g of [rangeGroup, linesGroup, mouseGroup, unitGroup]) g.classList.toggle("hidden", !wave);
    avgGroup.classList.toggle("hidden", plotMode === "hist");
    restartBtn.classList.toggle("hidden", (wave && avgN === 1) || !isFile);   // live: nothing is kept to start again
    resetBtn.classList.toggle("hidden", !wave);
    const n = fileInfo ? (fileInfo.boards[boardSel.value] || 0) : 0;
    trigInput.max = String(Math.max(0, n - 1));
    setText(trigCount, isFile ? t("of {n}", { n: fmtInt(n) }) : "");
    let text;
    if (noFile) {
      setText(sub, t("No file is open: Open file… (Plot tab) shows one, Live the newest waveforms"));
      sub.title = "";
      sub.classList.remove("warn-text");
      return;
    }
    if (isFile && fileInfo) {
      text = t("File {path}: {r} waveforms, {n} triggers on this board", { path: file, r: fmtInt(fileInfo.waveforms), n: fmtInt(n) });
    } else {
      const running = app.state.run && app.state.run.active;
      text = running ? t("Live: the newest waveform of each channel of the running run") : t("Live: the newest waveforms of the last run (no run is going)");
    }
    const s = compared;
    if (s && (isFile ? s.source !== "live" : s.source === "live")) {
      text += " · " + comparedText(s);
      if (s.source === "data" && (lines.trigger || lines.threshold)) text += " · " + t("no trigger or threshold lines without the run's settings");
      if (s.note) text += " · " + t("note: {note}", { note: s.note.replace(/\s*\n\s*/g, " · ") });
    }
    sub.title = s && s.note ? s.note : "";
    text += " · " + (t0 !== null ? t("time 0 = the trigger, sample {n}", { n: fmtInt(t0) })
                                 : t("time counted from the first sample (the trigger's place is not known)"));
    if (mouse === "measure" && !span && plotMode === "wave") text += " · " + t("drag across a plot to measure a range");
    const live = Boolean(aggKind());                       // the server's, of the newest second
    if (plotMode === "fft") text += " · " + (avgN === 1 ? t("FFT: the power of each record, its mean taken off and a Hann window; 0 dBFS = a sine over the whole ADC range")
                                             : live ? t("FFT: the mean power of the newest {n} records within the newest second, each with its mean taken off and a Hann window; 0 dBFS = a sine over the whole ADC range", { n: avgN })
                                             : t("FFT: the mean power of the newest {n} records, each with its mean taken off and a Hann window; 0 dBFS = a sine over the whole ADC range", { n: avgN }));
    if (plotMode === "hist") text += " · " + (live ? t("Histogram: the sample values of the records of the newest second, new every second")
                                              : eventsTaken() === 1 ? t("Histogram: the sample values of the record taken so far")
                                              : t("Histogram: the sample values of the {n} records taken so far", { n: eventsTaken() }));
    if (plotMode === "wave" && avgN > 1) text += " · " + (live ? t("the mean of the newest {n} records within the newest second", { n: avgN })
                                                               : t("the mean of the newest {n} records", { n: avgN }));
    if (paused && source === "live") text += " · " + t("paused: the records kept at Pause");
    setText(sub, text);
    sub.classList.toggle("warn-text", Boolean(s && s.source === "run" && s.common && s.common < s.expected));
  }

  // what "short" means for the waveforms shown: the full record length of the settings they were taken with
  function comparedText(s) {
    const n = fmtInt(s.expected);
    if (s.source === "live") return t("full records have {n} samples (the run's configuration)", { n });
    if (s.source === "run") {
      const text = t("compared with the settings of run {run}: full records have {n} samples", { run: s.run, n });
      return s.common && s.common < s.expected ? text + " · " + t("but most records of the file have {c} samples", { c: fmtInt(s.common) }) : text;
    }
    if (s.source === "conf") return t("compared with {name}, the configuration kept next to the file: full records have {n} samples", { name: s.conf, n });
    if (s.source === "server") return t("no run record: the server's configuration gives this file's record length, {n} samples", { n });
    return t("no run record: compared with the file's most common record length, {n} samples", { n });
  }

  async function setSource(v) {
    if (v === "file" && !file) { await pickFile(); return; }
    opening += 1;                                     // a file still being read is not shown after all
    source = v;
    compared = null;
    shownAge = null;                                  // the age line waits for the next live view (E7)
    store("wave.source", v);
    resetZoom();
    if (v === "file") await openFile(file); else { fileInfo = null; fillBoards(); showCards(); showControls(); retake(); combo.sourceChanged(); }
  }

  // Close file: the plots let go of the file and show nothing until Live or another file is chosen, so nothing is
  // asked for meanwhile; the server closes the files opened here (unless a request is using one right now: then
  // when it is done)
  function closeFile() {
    const paths = [...openedFiles];
    openedFiles.clear();
    opening += 1;
    file = "";
    fileInfo = null;
    compared = null;
    trigger = 0;
    trigInput.value = "0";
    store("wave.file", null);
    store("wave.source", "file");
    source = "file";
    cards.forEach((x) => release(x));
    resetZoom();
    fillBoards();
    showCards();
    showControls();
    combo.sourceChanged();
    if (paths.length) post("/api/files/close", { paths: paths.slice(0, 64) }).catch(() => {});     // only memory
  }

  async function pickFile() {
    const path = await chooseFile({ title: t("Open a ROOT or .dat file") });
    if (path) await openFile(path);
    else showControls();
  }

  async function openFile(path) {
    const my = ++opening;
    let info;
    try {
      info = await get("/api/files/info", { path });
    } catch (err) {
      if (my !== opening || gone) return;             // something else was chosen meanwhile
      fail(err);
      source = "live";
      store("wave.source", "live");
      fileInfo = null;
      fillBoards();
      showCards();
      showControls();
      load(true);
      return;
    }
    if (my !== opening || gone) return;               // Live, or another file, was chosen while this one was read
    fileInfo = info;
    openedFiles.add(info.path || path);
    file = path;
    source = "file";
    compared = fileInfo.settings || null;
    store("wave.file", path);
    store("wave.source", "file");
    trigger = 0;
    trigInput.value = "0";
    seenEnabled.clear();
    fillBoards();
    showCards();
    showControls();
    retake();
    combo.sourceChanged();
  }

  function setTrigger(k) {
    const n = fileInfo ? fileInfo.boards[boardSel.value] || 0 : 0;
    trigger = Math.max(0, Math.min(n - 1, k));
    trigInput.value = String(trigger);
    load(true);
  }

  function setRange(change) {
    range = { ...range, ...change };
    if (range.lo >= range.hi) {                   // keep from below to
      if ("hi" in change) range.lo = Math.max(0, range.hi - 1); else range.hi = Math.min(ADC_MAX, range.lo + 1);
      if (range.lo >= range.hi) range.lo = range.hi - 1;
    }
    range.half = Math.max(1, Math.min(ADC_MAX, range.half || 1));
    lo.value = String(range.lo);
    hi.value = String(range.hi);
    half.value = String(range.half);
    rangeSeg.set(range.mode);
    store("wave.range", JSON.stringify(range));
    cards.forEach((c) => c.plot.setRange(range));
    showControls();
  }

  function setLines(change) {
    lines = { ...lines, ...change };
    store("wave.lines", JSON.stringify(lines));
    cards.forEach((c) => c.plot.setShow(lines));
    showControls();
  }

  function setMouse(v) {
    mouse = v;
    store("wave.mouse", v);
    cards.forEach((c) => c.plot.setMouse(v));
    showControls();
  }

  function setSpan(s) {
    span = s;
    cards.forEach((c) => c.plot.setSpan(s));
    body.showSecond(Boolean(s));
    showSpanText();
    showControls();
    load(true);
  }

  function showSpanText() {
    const s = span;
    if (!s) return;
    const at = (x) => fmtTime((x - (t0 ?? 0)) * SAMPLE_NS);
    setText(spanText, t("samples {a}–{b} · {ta} to {tb} · {n} samples · {ns} ns",
                        { a: fmtInt(s[0]), b: fmtInt(s[1] - 1), ta: at(s[0]), tb: at(s[1] - 1), n: fmtInt(s[1] - s[0]),
                          ns: fmtInt((s[1] - s[0]) * SAMPLE_NS) }));
  }

  function zoomAll(x0, x1) {
    zoom = [x0, x1];
    cards.forEach((c) => { c.plot.zoomed = [x0, x1]; c.plot.u.setScale("x", { min: x0, max: x1 }); });
    load(true);
  }

  // the wheel: the new window on every plot at once, the detailed samples once the wheel rests a moment
  let wheelTimer = null;
  function wheelZoom(x0, x1) {
    if (x0 === null) resetZoom();
    else {
      zoom = [x0, x1];
      cards.forEach((c) => { c.plot.zoomed = [x0, x1]; c.plot.u.setScale("x", { min: x0, max: x1 }); });
    }
    clearTimeout(wheelTimer);
    wheelTimer = setTimeout(() => load(true), 150);
  }

  function resetZoom() {
    zoom = null;
    cards.forEach((c) => c.plot.resetZoom(false));
  }

  // ---- data ----
  let seq = null, busy = false, again = false, gone = false;
  let runGoing = Boolean(app.state.run && app.state.run.active);    // a run went at the last "run" message (E8)
  let rtt = 0, shownAge = null;   // live: the newest request's round trip (ms); the age of the data shown, and when
  // live, the means, FFT and histograms are the server's, of the newest second (v1.0.39): which ("" the record)
  function aggKind() { return source !== "live" || (plotMode === "wave" && avgN === 1) ? "" : plotMode === "wave" ? "mean" : plotMode; }
  function wantFull() { return source === "file" && (plotMode !== "wave" || avgN > 1); }   // every sample: the page works them out

  // what a request asked for: an answer for anything else (another board, file, trigger or channels chosen while
  // it was on its way) is not shown, and the plots are asked again
  function asking() {
    return [source, boardSel.value, source === "file" ? `${file}|${trigger}` : "", sel.join(","), wantFull(), aggKind(), avgN, paused].join("|");
  }

  async function load(force) {
    if (gone || viewMode === "combined") return;
    if (source === "file" && !file) return;                    // after Close file: nothing to show
    if (!boardSel.value || !sel.length) return;                // no plot open: nothing is asked for
    if (source === "live" && paused) { if (frozen) show(frozenView()); return; }    // the records kept at Pause
    if (busy) { again = again || force; return; }
    busy = true;
    const asked = asking();
    try {
      const bins = wantBins();
      lastBins = bins;
      const full = wantFull(), kind = aggKind();
      const q = full ? { board: boardSel.value || 1, channels: sel.join(","), full: 1, m0: span ? span[0] : undefined, m1: span ? span[1] : undefined }
                     : { board: boardSel.value || 1, bins, x0: zoom ? zoom[0] : undefined, x1: zoom ? zoom[1] : undefined,
                         m0: span ? span[0] : undefined, m1: span ? span[1] : undefined, channels: sel.join(","),
                         agg: kind || undefined, n: kind ? avgN : undefined };
      let view;
      if (source === "file") view = await get("/api/files/waveforms", { ...q, path: file, trigger });
      else {
        const sent = performance.now();
        view = await get("/api/live/waveforms", { ...q, since: force ? undefined : seq });
        rtt = performance.now() - sent;
        if (view.same) return;
        seq = view.seq;
      }
      if (gone) return;
      if (asked !== asking()) { again = true; return; }
      show(view);
    } catch (err) {
      if (source === "file" && asked === asking()) fail(err);
    } finally {
      busy = false;
      if (again) { again = false; load(true); }
    }
  }

  // ---- Pause: what is shown kept here, every sample (the newest record of each channel shown, or the mean, FFT or
  // histogram of the newest second); zooming, the wheel and measuring work on it until Pause again (the server's
  // live view moves on). Another board, plot type or average at Pause takes the newest again ----
  function setPaused(on) {
    paused = on;
    // the age line waits for the next live view: it counted on from the view shown before (E7: after Pause and on
    // again, or a view switch, "312 s ago, so the plots lag behind the run" until the next answer came)
    shownAge = null;
    pauseBtn.classList.toggle("on", on);
    pauseBtn.setAttribute("aria-pressed", on ? "true" : "false");
    combo.load(true);             // the Combined view keeps the event it shows in full, or lets it go (E2)
    if (on) { if (source === "live") freeze(); showControls(); return; }
    freezing += 1;                                     // a copy still coming is not wanted any more
    frozen = null;
    showControls();
    load(true);
  }

  async function freeze() {
    const my = ++freezing;
    frozen = null;
    if (!boardSel.value || !sel.length) return;
    let view;
    try {
      const kind = aggKind();
      view = await get("/api/live/waveforms", { channels: sel.join(","), full: 1, board: boardSel.value, agg: kind || undefined, n: kind ? avgN : undefined });
    } catch (err) {
      // nothing kept: the page says why, and Pause is let go, so the plots go on live (E9: it said "paused: the
      // records kept at Pause" with nothing kept, zoom and Measure had nothing to work on, and no message came)
      if (my === freezing && !gone && paused && source === "live") {
        toast(t("Pause could not keep the records ({err}): the plots go on live", { err: err && err.message ? err.message : String(err) }), "error");
        setPaused(false);
      }
      return;
    }
    if (my !== freezing || gone || !paused || source !== "live") return;
    frozen = view;
    show(frozenView());
  }

  // the records kept, as the server would send them: each channel thinned to the zoom window and the range measured
  // (a spectrum or histogram as kept); a channel chosen after Pause is not in it
  function frozenView() {
    const v = frozen, bins = wantBins();
    lastBins = bins;
    const byCh = new Map(v.channels.map((c) => [c.ch, c]));
    const channels = sel.map((c) => {
      const ch = byCh.get(c);
      if (!ch) return { ch: c, chid: 10000 + 10 * Number(v.board) + c, enabled: true, present: false, notKept: true };
      if (!ch.present || !ch.data) return ch;
      const y = ch.data.y;
      return { ...ch, data: envelope(y, zoom ? zoom[0] : 0, zoom ? zoom[1] : null, bins),
               measure: span ? measure(y, span[0], span[1], ch.baseline, SAMPLE_NS) : undefined };
    });
    return { ...v, channels };
  }

  // ---- the scope tools ----
  // A card's means and histograms hold one channel of one board of one run (or one file) (accKey), and each record
  // once (taken), however often it comes back (stepping back in a file, a zoom, Pause). Returns the measurement of
  // the trace shown when the page makes the trace (the mean of N), else undefined (the server's)
  function showPlot(x, ch, from, recId) {
    if (ch.agg) return showAgg(x, ch);                   // live: the server's, of the newest second
    const wave = plotMode === "wave";
    x.plotEl.classList.toggle("hidden", !wave);
    x.xyEl.classList.toggle("hidden", wave);
    const key = `${from}|${ch.ch}`;
    if (x.accKey !== key) { clearCard(x); if (x.xy) x.xy.resetZoom(); x.accKey = key; }
    const y = ch.present && ch.data ? ch.data.y : null;
    let fresh = false;
    if (y && !x.taken.has(recId)) {                      // a record this card has not taken yet
      if (x.taken.size > 4096) x.taken.clear();          // live: only the newest ones come back
      x.taken.add(recId);
      x.nEvents += 1;
      fresh = true;
    }
    if (wave && avgN === 1) { x.plot.setView(ch.present ? ch : null); return undefined; }
    if (wave) {                                          // the mean of the newest N waveforms
      if (fresh) x.ring.add(Int32Array.from(y));
      if (!x.ring.count) { x.plot.setView(null); return null; }
      const mean = x.ring.mean(), nb = Math.min(BASELINE_N, mean.length);
      let base = 0;
      for (let i = 0; i < nb; i++) base += mean[i] / nb;
      x.plot.setView({ ...ch, present: true, data: envelope(mean, zoom ? zoom[0] : 0, zoom ? zoom[1] : null, wantBins()),
                       baseline: base, nsamps: mean.length });
      clear(x.meta, t("mean of {k}", { k: x.ring.count }));
      return span ? { ...measure(mean, span[0], span[1], base, SAMPLE_NS), float: true } : null;   // of the mean shown
    }
    if (!x.xy) x.xy = new XYPlot(x.xyEl, { readout: x.read });
    if (plotMode === "fft") {
      if (fresh && y.length > 8) { const ps = powerSpectrum(y); x.ring.add(scaledPower(ps)); x.fftN = ps.n; }
      if (!x.ring.count) { x.xy.set([], [], {}); return undefined; }
      const sp = spectrumDb(x.ring.sum, x.ring.count, x.fftN, 0, SAMPLE_NS, ADC_MAX);     // each scaled by its own length (P6)
      drawFft(x, sp.freq.slice(1), sp.db.slice(1), x.ring.count);
      return undefined;
    }
    if (fresh) x.hist.add(y);                            // the samples histogram
    drawHist(x, x.hist.stats());
    return undefined;
  }

  // live (v1.0.39): the server's mean, spectrum or histogram of the records of the newest second (agg: which, and of
  // how many records); returns the measurement of the mean shown, as showPlot
  function showAgg(x, ch) {
    const kind = ch.agg.kind;
    x.plotEl.classList.toggle("hidden", kind !== "mean");
    x.xyEl.classList.toggle("hidden", kind === "mean");
    if (kind === "mean") {
      x.plot.setView(ch.present ? ch : null);
      if (ch.present) clear(x.meta, t("mean of {k}", { k: ch.agg.count }));
      return ch.measure ? { ...ch.measure, float: true } : undefined;
    }
    if (!x.xy) x.xy = new XYPlot(x.xyEl, { readout: x.read });
    if (kind === "fft" && ch.fft) drawFft(x, ch.fft.freq.slice(1), ch.fft.db.slice(1), ch.fft.count);
    else if (kind === "hist" && ch.hist) { x.hist.setCounts(ch.hist.lo, ch.hist.width, ch.hist.counts); drawHist(x, ch.hist, ch.hist.records); }
    else x.xy.set([], [], {});
    return undefined;
  }

  function drawFft(x, f, db, k) {                       // a spectrum without its mean (0 Hz), of k records
    let j = 0;
    for (let i = 1; i < db.length; i++) if (db[i] > db[j]) j = i;
    x.xy.set(f, db, { xLabel: "MHz", yLabel: "dBFS", stepped: false, xFmt: (v) => `${fmtNum(v, 2)} MHz`, yFmt: (v) => `${fmtNum(v, 1)} dBFS` });
    clear(x.meta, t("peak {f} MHz, {db} dBFS · mean of {k}", { f: fmtNum(f[j] || 0, 2), db: fmtNum(db[j] || 0, 1), k }));
  }

  function drawHist(x, st, k) {                         // the card's histogram; st: n samples, mean, std; k: records
    const b = x.hist.bins(300);
    x.xy.set(b.xs, b.ys, { xLabel: b.width > 1 ? t("ADC ({w} codes a bin)", { w: b.width }) : "ADC", yLabel: t("entries"), stepped: true,
                         xFmt: (v) => `ADC ${fmtInt(v)}${b.width > 1 ? `–${fmtInt(v + b.width - 1)}` : ""}`, yFmt: (v) => fmtInt(v) });
    clear(x.meta, st.n ? `${k === undefined ? fmtInt(st.n) : t("{k} records", { k: fmtInt(k) })} · μ ${fmtNum(st.mean, 1)} · σ ${fmtNum(st.std, 2)}` : null);
  }

  function setPlot(v) {
    plotMode = v;
    store("wave.plot", v);
    plotSeg.set(v);
    if (v !== "wave" && span) setSpan(null);
    restart();
  }

  function setUnit(v) {
    yUnit = v;
    store("wave.unit", v);
    unitSeg.set(v);
    cards.forEach((c) => c.plot.setUnit(v, MV_PER_ADC));
  }

  // the means and histograms begin again (Restart, another plot type or average, board, file or source); at Pause
  // the newest are kept again, of the new plot type
  function restart() {
    clearAcc();
    showControls();
    if (source === "live" && paused) freeze(); else load(true);
  }

  function clearCard(x) {
    x.ring = new Ring(avgN);
    x.hist.clear();
    x.taken = new Set();
    x.nEvents = 0;
  }

  function clearAcc() { cards.forEach((x) => clearCard(x)); }

  function eventsTaken() {                             // the records in the histograms (of the first channel shown)
    const x = cards.find((c, k) => sel.includes(k));
    return x ? x.nEvents : 0;
  }

  function show(view) {
    const isFile = view.source === "file";
    // where the means and histograms come from (one board of one run, or one file), and which record each is
    const from = isFile ? `file|${view.path || file}|${view.board}` : `live|${view.board}|${(view.settings || {}).run_dir || ""}`;
    const ref = view.channels.find((ch) => ch.trigger_at !== null && ch.trigger_at !== undefined);
    const newT0 = ref ? ref.trigger_at : null;
    if (newT0 !== t0) { t0 = newT0; showSpanText(); showControls(); }
    if (view.settings && JSON.stringify(view.settings) !== JSON.stringify(compared)) { compared = view.settings; showControls(); }
    const id = Number(view.board);
    const known = seenEnabled.get(id) || Array(CHANNELS).fill(true);
    for (const ch of view.channels) known[ch.ch] = Boolean(ch.enabled);
    seenEnabled.set(id, known);
    if (!pickBox.classList.contains("hidden")) showPick();
    for (const ch of view.channels) {
      const x = cards[ch.ch];
      if (!x || !sel.includes(ch.ch)) continue;
      setText(x.title, `ch${ch.chid}`);
      x.card.classList.toggle("short", Boolean(ch.short));
      const shortChip = ch.short ? chip(t("short: {n} of {full}", { n: fmtInt(ch.nsamps), full: fmtInt(ch.full_length) }), "warning", "alert") : null;
      if (shortChip && compared) shortChip.title = comparedText(compared);
      const live = !isFile && !paused && view.running;
      const own = ch.present && ch.agg && ch.agg.own;    // no record in the board's newest second: its own (D7Q8)
      const ago = own ? chip(live && typeof ch.age_s === "number" ? t("newest {s} s ago", { s: fmtNum(ch.age_s, 1) })
                                                              : t("newest {s} s before the board's newest", { s: fmtNum(ch.agg.behind_s, 1) }), "", "clock")
                : live && ch.age_s > AGE_WARN_S ? chip(t("{s} s ago", { s: fmtInt(ch.age_s) }), "", "clock") : null;
      if (ago) ago.title = own ? t("No record of this channel in the board's newest second: its own newest second is shown, its records within 1 s before its newest")
                               : t("This channel's newest record came {s} s ago", { s: fmtNum(ch.age_s, 1) });
      clear(x.warn, shortChip, ago);
      let emptyText = "";
      if (!ch.enabled) emptyText = t("not read out");
      else if (!ch.present) emptyText = isFile ? t("no waveform for this trigger (missing)")
                                        : ch.agg ? t("no record of this channel in the newest second") : t("waiting for data");
      else if (ch.error) emptyText = t("cannot read a waveform: {err}", { err: ch.error });
      x.waiting = !isFile && ch.enabled && !ch.present && !ch.notKept ? emptyText : "";
      x.empty.classList.toggle("hidden", !emptyText);
      setText(x.empty, emptyText);
      const has = ch.trigger !== null && ch.trigger !== undefined;
      clear(x.meta, ch.present && ch.data ? [has ? `#${ch.trigger} · ` : "", h("span.wave-mu", `μ ${ch.mean.toFixed(0)} · `),
                                             `σ ${ch.std.toFixed(2)}`] : null);           // a narrow plot leaves μ out
      x.meta.title = ch.present ? `${has ? t("trigger {k} · ", { k: ch.trigger }) : ""}${fmtInt(ch.nsamps)} ${t("samples")} · μ ${fmtNum(ch.mean, 1)} · σ ${fmtNum(ch.std, 2)} · ${t("baseline")} ${fmtNum(ch.baseline, 1)} · ${t("min")} ${fmtInt(ch.minimum)} · ${t("max")} ${fmtInt(ch.maximum)}` : "";
      if (ch.notKept) { x.empty.classList.remove("hidden"); setText(x.empty, t("not in the records kept at Pause")); }
      const recId = isFile ? `trigger ${view.trigger}` : `${ch.ttt}|${ch.nsamps}`;
      const m = showPlot(x, ch, from, recId);
      showMeasure(x, ch, m === undefined ? ch.measure : m);
    }
    if (plotMode === "hist") showControls();             // the number of records in the histograms
    showWaiting();
    if (!isFile && !paused) shownAge = view.running && typeof view.data_age_s === "number" ? { s: view.data_age_s + rtt / 2000, at: performance.now() } : null;
    showAge();
  }

  // live: how old the newest trigger shown is (the server's data_age_s, half the request's round trip for its way
  // here, and the time since), until newer data come; not for a file, at Pause or without a run going (v1.0.39), nor
  // while the server reads a run's last data: testDAQ has ended, so nothing lags behind it (S5)
  function showAge() {
    const r = app.state.run;
    const on = Boolean(shownAge) && source === "live" && !paused && viewMode !== "combined" && Boolean(r && r.active) && r.phase !== "ending";
    ageLine.classList.toggle("hidden", !on);
    if (!on) return;
    const s = shownAge.s + (performance.now() - shownAge.at) / 1000, late = s > AGE_WARN_S;
    setText(ageLine, late ? t("Newest trigger shown: {s} s ago, so the plots lag behind the run", { s: fmtNum(s, 1) })
                          : t("Newest trigger shown: {s} s ago", { s: fmtNum(s, 1) }));
    ageLine.classList.toggle("warn-text", late);
  }

  // the live plots without a record at a run's start: until testDAQ has opened the run's first data file (or part,
  // without the .dat file) it sets up the boards, 17–19 s at every run start. The plots say so, and how long ago the
  // run started (the server's clock, anew every second); without a run going, or once the file is there, the text of
  // before (D7Q8)
  function showWaiting() {
    const r = app.state.run;
    let text = "";
    if (source === "live" && r && r.active && r.has_data_file === false) {
      const s = Math.max(0, Math.floor(r.now - r.started + Date.now() / 1000 - (r._at || Date.now() / 1000)));
      text = s > SETUP_LONG_S ? t("Run started {s} s ago, testDAQ sets up the boards (about 20 s). This takes longer than usual: the run's log on the Run page (testDAQ output) may say why", { s: fmtInt(s) })
                              : t("Run started {s} s ago, testDAQ sets up the boards (about 20 s)", { s: fmtInt(s) });
    }
    for (const x of cards) if (x.waiting) setText(x.empty, text || x.waiting);
  }

  // one row of the measurement table: the numbers of the range on this channel (m: of the trace shown, the server's,
  // or the page's for the mean of N: not whole counts), or why there are none
  function showMeasure(x, ch, m) {
    const adc = m && m.float ? (v) => fmtNum(v, 1) : fmtInt;
    const values = !m || !m.n ? [] : [adc(m.min), adc(m.max), fmtNum(m.mean, 1), fmtNum(m.std, 2),
                                      (m.peak > 0 ? "+" : "") + fmtNum(m.peak, 1),
                                      `${fmtInt(m.peak_at)} · ${fmtTime((m.peak_at - (t0 ?? 0)) * SAMPLE_NS)}`,
                                      m.first !== undefined ? `${adc(m.first)} → ${adc(m.last)} (${m.last - m.first >= 0 ? "+" : ""}${adc(m.last - m.first)})` : "—",
                                      fmtInt(m.area)];
    setText(x.cells[0], `ch${ch.chid}`);
    for (let i = 1; i < 9; i++) setText(x.cells[i], values[i - 1] ?? "—");
    x.row.classList.toggle("muted", !values.length);
    x.row.title = !ch.present ? t("no waveform") : m && !m.n ? t("the waveform ends before the range")
                : m ? t("{n} samples · baseline {b}", { n: fmtInt(m.n), b: fmtNum(m.baseline ?? ch.baseline, 1) }) : "";
  }

  fillBoards();
  showCards();
  showControls();
  enlarge(null);
  setView(viewMode);
  // live, the newest second once a second; a hidden tab asks for nothing, and asks at once when it is shown again
  // (E6: every tab left open in the background asked every second, adding to the page server's reading)
  const poll = () => { if (source === "live" && !paused && !document.hidden) { if (viewMode === "combined") combo.load(false); else load(false); } };
  const timer = setInterval(() => { poll(); showAge(); showWaiting(); }, LIVE_PLOT_MS);
  document.addEventListener("visibilitychange", poll);
  // the first data once the panel is on the page (the number of points follows the width of the plots)
  requestAnimationFrame(() => { layout(); if (source === "file") { if (file) openFile(file); } else load(true); });

  return {
    el: panel,
    controls,
    showBoard,
    board: () => Number(boardSel.value),
    update(type) {
      if (type === "config") { fillBoards(); showCards(); showControls(); }
      if (type === "run") {
        fillBoards(true); showControls(); showWaiting();
        // the run has ended: the plots are asked for once more in full. The server's live view does not change at a
        // run's end, so "anything new?" got "the same" every second, and the marks of a run going (a channel's "7 s
        // ago") stayed, frozen (E8)
        const going = Boolean(app.state.run && app.state.run.active);
        if (runGoing && !going && source === "live") load(true);
        runGoing = going;
      }
      combo.update(type);
    },
    restyle() { cards.forEach((c) => { c.plot.restyle(); c.plot.setRange(range); c.plot.setShow(lines); c.plot.setMouse(mouse); c.plot.setSpan(span); if (c.xy) c.xy.restyle(); }); load(true); combo.restyle(); },
    unmount() { gone = true; clearInterval(timer); document.removeEventListener("visibilitychange", poll); ro.disconnect(); cards.forEach((c) => { c.plot.destroy(); if (c.xy) c.xy.destroy(); }); combo.unmount(); },
  };
}
