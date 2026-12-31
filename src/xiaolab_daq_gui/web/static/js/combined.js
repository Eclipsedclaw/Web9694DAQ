// The combined view of the Run page (as Vx27webDAQ's): channels of several boards in one plot (up to 16 traces),
// from one moment. The first channel chosen is the reference: live, its newest record that the most other channels
// share (each has a record within the matching window of it); from a file, its record k (the Record stepper) and,
// of every other channel, the record nearest in time. The time axis is in µs from the trigger; "line up by
// timestamps" places each channel by its trigger time tag against the reference (the boards' clocks start
// together), so a pulse split into several boards lines up. The y axis: mV from each channel's baseline (about
// 0.11 mV a count), ADC counts from the baseline, or raw ADC counts. Colors: the 8 categorical hues in a fixed
// order; traces 9 to 16 take the same hues dashed.
import { get } from "./api.js";
import { T, t } from "./i18n.js";
import { channelPicker } from "./chanpick.js";
import { envelope } from "./dsp.js";
import { MV_PER_ADC, fmtTime } from "./plots.js";
import { clear, fail, fmtInt, fmtNum, h, icon, runCards, segmented, setText, store, toast } from "./ui.js";

export const MAX_TRACES = 16;
const CHANNELS = 8;
const PALETTE = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"];
const YUNITS = [["mv", T("mV from baseline")], ["adc", T("ADC from baseline")], ["raw", T("raw ADC")]];
const ALIGNS = [["trigger", T("each trigger")], ["timestamp", T("timestamps")]];
const Y_LABEL = { mv: "mV", adc: T("ADC counts"), raw: T("ADC counts") };
const WINDOW_MAX_NS = 1e9;      // "Match within" at most 1 s, as the server takes it (E17: more was refused, and the
                                // plot stopped without a word, also after a reload: the value was remembered)

function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }

// the decimals a tick step needs: 0.5 -> 1, 0.025 -> 3, 2 -> 0
function decimals(step) {
  let d = 0;
  while (d < 6 && Math.abs(Math.round(step * 10 ** d) - step * 10 ** d) > 1e-6) d++;
  return d;
}

function loadTraces() {
  try {
    const v = JSON.parse(store("comb.traces") || "null");
    if (Array.isArray(v)) {
      return v.filter((x) => Array.isArray(x) && Number.isInteger(x[0]) && Number.isInteger(x[1]) && x[1] >= 0 && x[1] < CHANNELS)
              .slice(0, MAX_TRACES);
    }
  } catch (e) { /* none kept */ }
  return null;
}

function colorOf(i) { return PALETTE[i % PALETTE.length]; }
function dashedOf(i) { return i >= PALETTE.length; }

// getSource() -> {source: "live"|"file", file} (file "": after Close file, nothing to show); onFiles(paths): the
// files the server read, for Close file; isPaused(): the wave panel's Pause is on; release(): lets it go (E2)
export function combinedView(app, { getSource, onFiles, isPaused, release }) {
  let traces = loadTraces();                       // [[brdID, ch], ...]; null: not chosen yet
  let yunit = YUNITS.some(([k]) => k === store("comb.y")) ? store("comb.y") : "mv";
  let align = store("comb.align") === "trigger" ? "trigger" : "timestamp";
  let windowNs = Math.min(WINDOW_MAX_NS, Math.max(4, Number(store("comb.window")) || 1000));
  let zoom = null, eventNo = 0, events = 0, view = null, active = false;
  let yr = { mode: "auto", lo: -10, hi: 10, half: 10 };
  try { yr = { ...yr, ...(JSON.parse(store("comb.yrange") || "null") || {}) }; } catch (e) { /* the defaults */ }
  let adderBoard = Number(store("comb.adder")) || 0;

  const el = h("div.comb.hidden");                 // the plot (the main part of the page)
  const controls = h("div.comb-controls.hidden");  // its controls (the Run page's Plot tab)
  const chips = h("div.row.wrap.comb-chips");
  const addBtn = h("button.btn.btn-sm", { type: "button", onclick: () => toggleAdder(), "aria-expanded": "false",
                                          title: t("Choose the channels of each board to put in this plot (at most 16 in all)") },
                   icon("plus"), t("Channels…"));
  const ySeg = segmented(YUNITS.map(([k, v]) => [k, t(v)]), yunit, (v) => { yunit = v; store("comb.y", v); showYr(); load(true); }, { label: t("Y axis") });
  ySeg.title = t("mV: each channel minus its baseline (the mean of its first 20 samples), about 0.11 mV a count. ADC: the same in counts. Raw: the counts as recorded");
  const aSeg = segmented(ALIGNS.map(([k, v]) => [k, t(v)]), align, (v) => { align = v; store("comb.align", v); zoom = null; renew(); }, { label: t("Time 0") });
  aSeg.title = t("Each channel's trigger at time 0, or every channel placed by its trigger time tag against the first channel's: the same moment lines up (the boards' clocks start together)");
  const winInput = h("input.input.num", { type: "number", min: "4", max: String(WINDOW_MAX_NS), step: "1", value: String(windowNs), style: "width:110px", "aria-label": t("matching window (ns)"),
                                          title: t("A channel's record is shown when its trigger time tag is this close to the first channel's (ns)"),
                                          onchange: () => { windowNs = Math.min(WINDOW_MAX_NS, Math.max(4, Math.round(Number(winInput.value) || 1000))); winInput.value = String(windowNs); store("comb.window", windowNs); renew(); } });
  const evInput = h("input.input.num", { type: "number", min: "0", value: "0", "aria-label": t("Record"), onchange: () => setEvent(Number(evInput.value) || 0) });
  const evCount = h("span.text2.small.num");
  const evGroup = h("div.group", h("span.label", t("Record")),
                    h("div.stepper", h("button.btn.btn-sm.btn-icon", { type: "button", "aria-label": t("Previous record"), onclick: () => setEvent(eventNo - 1) }, icon("left")),
                      evInput, h("button.btn.btn-sm.btn-icon", { type: "button", "aria-label": t("Next record"), onclick: () => setEvent(eventNo + 1) }, icon("right"))),
                    evCount);
  // the y range: fitted, from–to, or ± N around the baselines (in the unit of the y axis)
  const yrSeg = segmented([["auto", t("Auto")], ["custom", t("from–to")], ["half", "± N"]], yr.mode, (v) => setYr({ mode: v }), { label: t("Y range") });
  yrSeg.title = t("The y axis: fitted to the traces, a range you type, or ± N around the baselines (not for raw ADC)");
  const yrLo = h("input.input.num", { type: "number", step: "any", value: String(yr.lo), style: "width:90px", "aria-label": t("from"), onchange: () => setYr({ lo: Number(yrLo.value) }) });
  const yrHi = h("input.input.num", { type: "number", step: "any", value: String(yr.hi), style: "width:90px", "aria-label": t("to"), onchange: () => setYr({ hi: Number(yrHi.value) }) });
  const yrHalf = h("input.input.num", { type: "number", step: "any", min: "0", value: String(yr.half), style: "width:80px", "aria-label": "± N", onchange: () => setYr({ half: Number(yrHalf.value) }) });
  const yrCustom = h("div.group", yrLo, h("span.text2", "–"), yrHi);
  const yrHalfBox = h("div.group", h("span.text2", "±"), yrHalf);
  const resetBtn = h("button.btn.btn-sm", { type: "button", onclick: () => { zoom = null; load(true); }, title: t("The whole time window of every channel again") },
                     icon("reset"), t("Reset zoom"));
  const adderSel = h("select.input", { "aria-label": t("Board"), onchange: () => { adderBoard = Number(adderSel.value); store("comb.adder", adderBoard); fillAdder(); } });
  const picker = channelPicker({ label: t("Channels of this board"), onChange: (list) => setBoardTraces(Number(adderSel.value), list) });
  const adder = h("div.chan-box.hidden", h("div.row.wrap", h("span.label", t("Board")), adderSel,
                                           h("span.text2.small", t("the channels chosen here join the plot; every board together: at most 16"))), picker.el);
  const info = h("div.wave-sub");
  const plotEl = h("div.plot.comb-plot");
  const empty = h("div.wave-empty.hidden");
  const readout = h("div.row.wrap.comb-read");
  controls.append(h("div.ctl-stack", h("div.group", h("span.label", t("In the plot")), addBtn), chips),
                  adder,
                  h("div.ctl-stack", h("div.group", h("span.label", t("Y axis")), ySeg),
                    h("div.group", h("span.label", t("Y range")), yrSeg, yrCustom, yrHalfBox),
                    h("div.group", h("span.label", t("Time 0")), aSeg),
                    h("div.group", h("span.label", t("Match within")), h("span.text2", "±"), winInput, h("span.text2.small", "ns")),
                    evGroup, h("div.row.wrap.ctl-buttons", resetBtn)));
  el.append(info, h("div.comb-body", h("div.wave-plot", plotEl, empty)), readout);

  // ---- the traces ----
  function boardsList() {        // the run's cards (P3), else the configuration's
    return runCards(app).map((b, i) => ({ id: b.brdID, text: t("Board {n} · {ip}", { n: i + 1, ip: b.IP }),
                                              enabled: Array.from({ length: CHANNELS }, (_, c) => Boolean((b.channelenable >> c) & 1)) }));
  }

  function boardName(id) {
    const i = app.state.config.config.boards.findIndex((b) => b.brdID === id);
    return i >= 0 ? t("Board {n}", { n: i + 1 }) : `brdID ${id}`;
  }

  function ensureTraces() {                      // the first time: the first read-out channel of every board
    if (traces) return;
    traces = [];
    for (const b of boardsList()) {
      const c = b.enabled.indexOf(true);
      if (c >= 0 && traces.length < MAX_TRACES) traces.push([b.id, c]);
    }
    saveTraces();
  }

  function saveTraces() { store("comb.traces", JSON.stringify(traces)); }

  function swatch(i) {
    return h("span.swatch", { style: dashedOf(i) ? `background:repeating-linear-gradient(90deg, ${colorOf(i)} 0 4px, transparent 4px 6px)`
                                                 : `background:${colorOf(i)}` });
  }

  let chipsShown = null;           // what the chips show: they are made again only when it changes
  function showChips() {
    const byKey = new Map(((view && view.traces) || []).map((x) => [`${x.board}:${x.ch}`, x]));
    const whys = traces.map(([b, c]) => { const v = byKey.get(`${b}:${c}`); return v && !v.present ? v.why : ""; });
    const key = JSON.stringify([traces, whys, traces.map(([b]) => boardName(b))]);
    if (key === chipsShown) return;      // the same chips (E5: made anew twice a second, a click on × could be lost)
    chipsShown = key;
    clear(chips, traces.length ? traces.map(([b, c], i) => {
      const why = whys[i];
      const name = `${boardName(b)} · ch${c}`;
      return h("span.comb-chip", { title: why ? `${name}: ${t(why)}` : `ch${10000 + 10 * b + c}${i === 0 ? ` · ${t("the reference")}` : ""}`, class: why ? "muted" : "" },
               swatch(i), name,
               h("button.btn-ghost.btn-icon.mini", { type: "button", "aria-label": t("Remove {name}", { name }),
                                                      onclick: () => { traces.splice(i, 1); saveTraces(); fillAdder(); renew(); } }, "×"));
    }) : h("span.text2.small", t("no channel yet: press Channels…")));
  }

  function toggleAdder(open) {
    const show = open ?? adder.classList.contains("hidden");
    adder.classList.toggle("hidden", !show);
    addBtn.setAttribute("aria-expanded", show ? "true" : "false");
    addBtn.classList.toggle("on", show);
    if (show) fillAdder();
  }

  function fillAdder() {
    const list = boardsList();
    const keep = Number(adderSel.value) || adderBoard;
    clear(adderSel, list.map((b) => h("option", { value: String(b.id) }, b.text)));
    if (list.some((b) => b.id === keep)) adderSel.value = String(keep);
    const b = list.find((x) => x.id === Number(adderSel.value));
    if (!b) return;
    picker.set({ channels: CHANNELS, enabledList: b.enabled, selected: traces.filter(([n]) => n === b.id).map(([, c]) => c) });
  }

  function setBoardTraces(id, list) {
    const others = traces.filter(([n]) => n !== id);
    const kept = traces.filter(([n, c]) => n === id && list.includes(c));
    const added = list.filter((c) => !kept.some(([, k]) => k === c)).map((c) => [id, c]);
    // a board's channels stay where they were in the order (the first one is the reference)
    const firstAt = traces.findIndex(([n]) => n === id);
    const mine = [...kept, ...added];
    const all = firstAt < 0 ? [...others, ...mine] : [...others.slice(0, firstAt), ...mine, ...others.slice(firstAt)];
    traces = all.slice(0, MAX_TRACES);
    saveTraces();
    if (all.length > MAX_TRACES) {                     // the picker shows what was kept
      toast(t("At most {n} channels in the plot: hide one first", { n: MAX_TRACES }), "info");
      fillAdder();
    }
    renew();
  }

  // ---- the plot ----
  let u = null, data = [[]], series = [], lines = [], builtSig = "", curLabel = null;
  function build() {
    if (u) u.destroy();
    const grid = css("--grid"), axis = css("--axis"), text2 = css("--text-2");
    const axisStyle = { stroke: text2, grid: { stroke: grid, width: 1 }, ticks: { stroke: axis, width: 1, size: 4 },
                        font: "11px system-ui, sans-serif", labelFont: "11px system-ui, sans-serif" };
    const ref = refLine();
    u = new uPlot({
      width: Math.max(200, plotEl.clientWidth), height: Math.max(160, plotEl.clientHeight),
      padding: [18, 12, 0, 0], legend: { show: false },
      scales: { x: { time: false, range: (_, min, max) => xRange(min, max) }, y: { range: (_, min, max) => yRange(min, max) } },
      axes: [{ ...axisStyle, size: 46, label: ref ? t("µs · sample of {name}", { name: ref.name }) : "µs",
               values: (_, vals) => {                    // the time, and under it the sample of the reference
                 const d = vals.length > 1 ? decimals(Math.abs(vals[1] - vals[0])) : 0;
                 return vals.map((v) => v.toFixed(d).replace(/^-/, "−") + (ref ? `\n${sampleOf(ref, v * 1000)}` : ""));
               } },
             { ...axisStyle, size: 60, label: t(Y_LABEL[yunit]) }],
      series: [{}, ...series.map((s) => ({ stroke: s.color, width: 1.25, dash: s.dashed ? [6, 4] : undefined, spanGaps: true, points: { show: false } }))],
      cursor: { drag: { x: true, y: false, setScale: false }, points: { show: false } },
      hooks: { draw: [drawLines], setSelect: [selected], setCursor: [moved] },
    }, data, plotEl);
    curLabel = h("div.cur-label.hidden");
    u.over.appendChild(curLabel);
    u.over.addEventListener("dblclick", () => { zoom = null; load(true); });
    u.over.addEventListener("mouseleave", () => showReadout(null));
  }

  function xRange(min, max) {
    if (zoom) return [zoom[0] / 1000, zoom[1] / 1000];
    const r = view && view.range_ns;
    return r && r[1] > r[0] ? [r[0] / 1000, r[1] / 1000] : [Number.isFinite(min) ? min : 0, Number.isFinite(max) ? max : 1];
  }

  // the trace whose sample numbers the time axis shows (the reference, else the first one shown)
  function refLine() { return lines.find((l) => l.index === 0) || lines[0] || null; }

  function sampleOf(l, ns) { return Math.round((ns - l.shift) / 2 + ((view && view.pre) || 0)); }

  function setYr(change) {
    yr = { ...yr, ...change };
    if (yr.hi <= yr.lo) yr.hi = yr.lo + 1;
    store("comb.yrange", JSON.stringify(yr));
    showYr();
    if (u) u.setData(data, true);
  }

  function showYr() {
    if (yunit === "raw" && yr.mode === "half") yr.mode = "auto";       // raw traces sit at different baselines
    yrSeg.set(yr.mode);
    yrCustom.classList.toggle("hidden", yr.mode !== "custom");
    yrHalfBox.classList.toggle("hidden", yr.mode !== "half");
    yrLo.value = String(yr.lo); yrHi.value = String(yr.hi); yrHalf.value = String(yr.half);
  }

  function yRange(min, max) {
    if (yr.mode === "custom") return [yr.lo, yr.hi];
    if (yr.mode === "half" && yunit !== "raw") return [-Math.abs(yr.half), Math.abs(yr.half)];
    if (!Number.isFinite(min) || !Number.isFinite(max)) return [-1, 1];
    const pad = Math.max((max - min) * 0.08, yunit === "mv" ? 0.05 : 2);
    return [min - pad, max + pad];
  }

  // time 0 (the reference's trigger) and, lined up by timestamps, the other channels' triggers
  function drawLines(uu) {
    if (!view) return;
    const { ctx, bbox } = uu, pr = uPlot.pxRatio || 1;
    ctx.save();
    ctx.setLineDash([5 * pr, 4 * pr]);
    ctx.lineWidth = pr;
    ctx.strokeStyle = css("--text-2");
    const marks = new Map();
    for (const l of lines) marks.set(l.shift, [...(marks.get(l.shift) || []), l.name]);
    let free = -Infinity;                               // where the last label ends: a label that would overlap it is left out
    for (const [ns, names] of [...marks].sort((a, b) => a[0] - b[0])) {
      const x = uu.valToPos(ns / 1000, "x", true);
      if (x < bbox.left || x > bbox.left + bbox.width) continue;
      ctx.beginPath(); ctx.moveTo(x, bbox.top); ctx.lineTo(x, bbox.top + bbox.height); ctx.stroke();
      ctx.setLineDash([]);
      ctx.font = `${Math.round(10.5 * pr)}px system-ui, sans-serif`;
      const text = marks.size > 1 ? t("trigger {b}", { b: names.join(", ") }) : t("trigger");
      const w = ctx.measureText(text).width;
      if (x + 3 * pr >= free) {
        ctx.fillStyle = css("--text-2");
        ctx.textAlign = "left";
        ctx.textBaseline = "bottom";
        ctx.fillText(text, x + 3 * pr, bbox.top - 2 * pr);
        free = x + 3 * pr + w + 8 * pr;
      }
      ctx.setLineDash([5 * pr, 4 * pr]);
    }
    ctx.restore();
  }

  function selected(uu) {
    const { left, width } = uu.select;          // read before clearing: setSelect changes the same object
    uu.setSelect({ left: 0, top: 0, width: 0, height: 0 }, false);
    if (width < 4) return;
    const a = uu.posToVal(left, "x") * 1000, b = uu.posToVal(left + width, "x") * 1000;
    if (b - a < 4) return;
    zoom = [a, b];
    load(true);
  }

  function nearest(xs, x) {
    let lo = 0, hi = xs.length - 1;
    if (hi < 0) return -1;
    while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (xs[mid] < x) lo = mid; else hi = mid; }
    return Math.abs(xs[lo] - x) <= Math.abs(xs[hi] - x) ? lo : hi;
  }

  function moved(uu) {
    const left = uu.cursor.left;
    if (left === null || left === undefined || left < 0) { showReadout(null); if (curLabel) curLabel.classList.add("hidden"); return; }
    const x = uu.posToVal(left, "x"), ref = refLine();
    showReadout(x);
    if (curLabel) {                                       // the dashed line's label: the time, and the sample of the reference
      setText(curLabel, fmtTime(x * 1000) + (ref ? ` · ${t("sample {n} of {name}", { n: sampleOf(ref, x * 1000), name: ref.name })}` : ""));
      curLabel.classList.remove("hidden");
      const w = curLabel.offsetWidth, room = uu.over.clientWidth;
      curLabel.style.left = `${Math.max(0, Math.min(room - w, left - w / 2))}px`;
    }
  }

  function showReadout(x) {
    if (x === null || !lines.length) {
      clear(readout, lines.length ? h("span.text2.small", t("point at the plot for the values; drag across it to zoom, double-click for all")) : null);
      return;
    }
    const unit = yunit === "mv" ? " mV" : "";
    clear(readout, h("span.num.small.comb-time", fmtTime(x * 1000)),
          ...lines.map((l) => {
            const k = nearest(l.xs, x);
            const v = k < 0 || Math.abs(l.xs[k] - x) > l.step * 1.5 ? null : l.ys[k];
            return h("span.comb-val", swatch(l.index), `${l.name} `,
                     h("b.num", v === null ? "—" : `${fmtNum(v, yunit === "mv" ? 2 : yunit === "adc" ? 1 : 0)}${unit}`),
                     h("span.text2.num", ` · s ${fmtInt(sampleOf(l, x * 1000))}`));
          }));
  }

  function show(v) {
    view = v;
    onScreen = true;
    events = v.events || 0;
    showChips();
    const by = new Map(v.traces.map((x) => [`${x.board}:${x.ch}`, x]));
    lines = [];
    series = [];
    traces.forEach(([b, c], i) => {
      const x = by.get(`${b}:${c}`);
      if (!x || !x.present) return;
      const n = x.y.length, xs = new Float64Array(n);
      if (x.mode === "raw") for (let k = 0; k < n; k++) xs[k] = (x.x0_ns + k * x.step_ns) / 1000;
      else for (let k = 0; k < n; k++) xs[k] = (x.x0_ns + (Math.floor(k / 2) + (k % 2 ? 0.75 : 0.25)) * x.step_ns) / 1000;
      const shift = v.align === "timestamp" && x.dt_ns !== null && x.dt_ns !== undefined ? x.dt_ns : 0;
      lines.push({ name: `${boardName(b)}·ch${c}`, index: i, color: colorOf(i), xs, ys: x.y, step: x.step_ns / 1000, shift });
      series.push({ color: colorOf(i), dashed: dashedOf(i) });
    });
    data = lines.length ? uPlot.join(lines.map((l) => [l.xs, l.ys])) : [[]];
    const sig = JSON.stringify([series, yunit, refLine() && refLine().name]);   // a new plot only for other traces or units:
    if (!u || sig !== builtSig) { builtSig = sig; build(); }                   // a live refresh must not end a drag
    else u.setData(data, true);
    const missing = traces.length && !lines.length;
    empty.classList.toggle("hidden", !missing && traces.length > 0);
    setText(empty, !traces.length ? t("no channel chosen: press Channels… (Plot tab)") : missing ? t("no waveform of these channels yet") : "");
    showInfo();
    showReadout(null);
    showControls();
  }

  // after Close file: no plot (it is taken down with its traces, made again for the next file or Live) and why
  function showNoFile() {
    view = null;
    events = 0;
    lines = [];
    series = [];
    data = [[]];
    if (u) { u.destroy(); u = null; }
    builtSig = "";
    empty.classList.remove("hidden");
    setText(empty, t("No file is open"));
    setText(info, t("No file is open: Open file… (Plot tab) shows one, Live the newest waveforms"));
    showReadout(null);
    showControls();
  }

  function showInfo() {
    const v = view;
    if (!v) { setText(info, ""); return; }
    const parts = [];
    const present = v.traces.filter((x) => x.present);
    const ref = traces.length ? `${boardName(traces[0][0])} ch${traces[0][1]}` : "";
    if (v.source === "file") {
      parts.push(t("File: record {k} of {n} of {ref}, and of every other channel its record nearest in time", { k: fmtInt(v.event), n: fmtInt(v.events), ref }));
    } else {
      parts.push(v.running ? t("Live: one moment of the run going, the newest record of {ref} that the most channels share", { ref })
                           : t("Live: one moment of the last run, the newest record of {ref} that the most channels share", { ref }));
    }
    parts.push(t("{k} of {n} channels within ±{w} ns", { k: present.length, n: v.traces.length, w: fmtInt(v.window_ns || 0) }));
    if (present.length > 1) parts.push(t("trigger time tags differ by {ns}", { ns: fmtTime(v.spread_ns || 0) }));
    if (v.pre) parts.push(t("time 0 = the trigger, sample {n}", { n: fmtInt(v.pre) }));
    else parts.push(t("time counted from the first sample (the trigger's place is not known)"));
    if (v.note) parts.push(t(v.note));                 // Pause: which event is kept (E2)
    setText(info, parts.join(" · "));
  }

  function showControls() {
    const src = getSource();
    evGroup.classList.toggle("hidden", src.source !== "file" || !src.file);
    evInput.max = String(Math.max(0, events - 1));
    setText(evCount, t("of {n}", { n: fmtInt(events) }));
    resetBtn.disabled = !zoom;
  }

  function setEvent(k) {
    eventNo = Math.max(0, Math.min(Math.max(0, events - 1), k));
    evInput.value = String(eventNo);
    load(true);
  }

  // ---- Pause (E2): the event shown is kept here with every sample, asked for once; zoom, Reset zoom and the y axis
  // then work on this copy and ask the server nothing (its live view moves on). Match within, Time 0 or other
  // channels need another event: the newest is kept then, and the info line says so. Pause again lets it go ----
  let held = null, holds = 0, holdBusy = false, onScreen = false;
  const pausedLive = () => Boolean(isPaused && isPaused()) && getSource().source === "live";
  function wantBins() { return Math.min(1500, Math.max(200, Math.round(plotEl.clientWidth * (window.devicePixelRatio || 1) / 2))); }

  // ref: the time tag of the reference record of the event to keep (none: the newest)
  async function hold(ref, note) {
    const my = ++holds;
    held = null;
    holdBusy = true;
    const q = { traces: traces.map(([b, c]) => `${b}:${c}`).join(","), y: "raw", align, window: windowNs, full: 1 };
    let v;
    try {
      v = await get("/api/live/combined", { ...q, ref: ref ?? undefined });
      if (v.gone && my === holds) {        // no longer in the server's memory (a busy run): the newest, and said so
        note = T("paused: the event shown is no longer in the server's memory; the newest one is kept");
        v = await get("/api/live/combined", q);
      }
    } catch (err) {
      if (my !== holds) return;
      holdBusy = false;
      // nothing kept: the page says why, and Pause is let go, as the waveforms' Pause does (E9)
      if (!gone && pausedLive()) {
        toast(t("Pause could not keep the event ({err}): the plot goes on live", { err: err && err.message ? err.message : String(err) }), "error");
        if (release) release();
      }
      return;
    }
    if (my !== holds) return;
    holdBusy = false;
    if (gone || !pausedLive()) return;
    held = { ...v, note };
    show(heldView());
  }

  // the event kept, as the server sends a view: each trace thinned to the zoom window (as files.py trace_view) and
  // in the unit of the y axis, from its baseline
  function heldView() {
    const bins = wantBins();
    const out = held.traces.map((x) => {
      if (!x.present) return x;
      const n = x.y.length, base = x.baseline;
      const i0 = zoom ? Math.max(0, Math.min(n, Math.floor((zoom[0] - x.x0_ns) / x.step_ns))) : 0;
      const i1 = zoom ? Math.max(i0, Math.min(n, Math.ceil((zoom[1] - x.x0_ns) / x.step_ns) + 1)) : n;
      const env = envelope(x.y, i0, i1, bins);
      const y = yunit === "raw" ? env.y : env.y.map((s) => (yunit === "mv" ? Math.round((s - base) * MV_PER_ADC * 1000) / 1000
                                                                          : Math.round((s - base) * 100) / 100));
      return { ...x, mode: env.mode, x0_ns: x.x0_ns + env.x0 * x.step_ns, step_ns: env.step * x.step_ns, y };
    });
    return { ...held, traces: out, yunit };
  }

  // Match within, Time 0 or the channels changed: another event; at Pause the newest, kept
  function renew() {
    if (active && pausedLive() && traces && traces.length) hold(null, T("paused: the newest event, taken again after the change"));
    else load(true);
  }

  // ---- data ----
  let seq = null, busy = false, again = false, gone = false;
  async function load(force) {
    if (gone) return;
    // Pause let go (or a file shown): the event kept goes, also while this view is hidden (E2: kept, it came back at
    // the next Pause as the event kept then)
    if (!pausedLive() && (held || holdBusy)) { held = null; holds += 1; holdBusy = false; seq = null; force = true; }
    if (!active) return;
    if (busy) { again = again || force; return; }
    ensureTraces();
    showChips();
    const now = getSource();
    if (now.source === "file" && !now.file) { showNoFile(); return; }
    if (!traces.length) { show({ traces: [], range_ns: [0, 1], source: now.source }); return; }
    if (pausedLive()) {                     // the event kept at Pause (E2); asked for once, when there is none yet
      if (held) show(heldView());
      else if (!holdBusy) {                 // the live event shown; else (this view opened at Pause) the newest, said so
        const shown = onScreen && view && view.source === "live";
        hold(shown ? view.ref_ttt : null, shown ? T("paused: the event kept at Pause, every sample")
                                                : T("paused: the newest event, taken when this view was opened"));
      }
      return;
    }
    busy = true;
    try {
      const src = getSource();
      const bins = wantBins();
      const q = { traces: traces.map(([b, c]) => `${b}:${c}`).join(","), bins, y: yunit, align, window: windowNs,
                  t0: zoom ? zoom[0] : undefined, t1: zoom ? zoom[1] : undefined };
      const asked = q.traces + "|" + src.source + "|" + src.file + "|" + eventNo;
      let v;
      if (src.source === "file" && src.file) {
        v = await get("/api/files/combined", { ...q, path: src.file, event: eventNo });
        if (onFiles && v.path) onFiles([v.path]);
      } else {
        v = await get("/api/live/combined", { ...q, since: force ? undefined : seq });
        if (v.same) return;
        seq = v.seq;
      }
      const after = getSource();
      if (traces.map(([b, c]) => `${b}:${c}`).join(",") + "|" + after.source + "|" + after.file + "|" + eventNo !== asked) { again = true; return; }
      if (pausedLive()) return;             // Pause meanwhile: the event shown is kept, not this newer one (E2)
      if (!gone) show(v);
    } catch (err) {
      if (getSource().source === "file" || force) fail(err);
    } finally {
      busy = false;
      if (again) { again = false; load(true); }
    }
  }

  showYr();
  const ro = new ResizeObserver(() => { if (u && plotEl.clientWidth > 20 && plotEl.clientHeight > 20) u.setSize({ width: plotEl.clientWidth, height: plotEl.clientHeight }); });
  ro.observe(plotEl);

  return {
    el,
    controls,
    setActive(on) {
      active = on;
      el.classList.toggle("hidden", !on);
      controls.classList.toggle("hidden", !on);
      if (on) { requestAnimationFrame(() => load(true)); } else onScreen = false;     // hidden: not what Pause keeps (E2)
    },
    sourceChanged() { eventNo = 0; evInput.value = "0"; zoom = null; seq = null; load(true); },
    load,
    update(type) {
      if (!active) return;
      if (type === "config" && !adder.classList.contains("hidden")) fillAdder();
    },
    restyle() { builtSig = ""; if (active && view) build(); },
    unmount() { gone = true; ro.disconnect(); if (u) u.destroy(); },
  };
}
