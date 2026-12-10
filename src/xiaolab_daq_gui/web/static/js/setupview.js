// The Setup panel of the Run page: the cards and how they are chained, drawn from the configuration being edited,
// with the state of the run going (or of the last run) over it. The first card is the trigger master; its TRIG2
// feeds the next card's TRIG1, and so on down the chain (testdaq.conf). What each card triggers on follows the
// trigger mode: its own channels over their thresholds (0), an external pulse on the master's TRIG1 passed down the
// chain (1: LED, 2: physics with zero suppression), or testDAQ's software trigger (3). Start mode 3 starts every
// card with the first trigger (multi-board sync), start mode 0 by software. Per card: its channels read out, its
// window, what it triggers on and starts with, and in the run its state, triggers, rate, short and missing waveforms.
import { T, t } from "./i18n.js";
import { clear, fmtInt, fmtNum, h, setText } from "./ui.js";

const NS = "http://www.w3.org/2000/svg";
const W = 480, BOX_H = 124, GAP = 52, LEFT = 14, RIGHT = 12;
const ROLE = { master: T("trigger master"), middle: T("chain"), last: T("end of chain"), single: T("on its own") };
const STATE = { waiting: T("waiting"), configuring: T("configuring"), configured: T("configured"), running: T("running"),
                closed: T("closed"), error: T("error") };

function s(tag, attrs = {}, ...children) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== undefined && v !== null) el.setAttribute(k, String(v));
  for (const c of children.flat()) if (c !== null && c !== undefined) el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
  return el;
}

// a text of 12 px type in about px pixels: Chinese characters take about twice the room of Latin ones
function fit(text, px) {
  let room = px, i = 0;
  for (const ch of text) {
    room -= /[\u2e80-\u9fff\uff00-\uffef]/.test(ch) ? 12 : 6.4;
    if (room < 7) break;
    i += ch.length;
  }
  return i >= text.length ? text : `${text.slice(0, i)}…`;
}

// a line of the drawing; the whole text as its tooltip when it had to be shortened
function line(attrs, text, px) {
  const shown = fit(text, px);
  return s("text", attrs, shown, shown !== text ? s("title", {}, text) : null);
}

// the thresholds and pulse directions of the channels read out, in a few words
function thresholdsText(b, n) {
  const on = Array.from({ length: n }, (_, c) => c).filter((c) => (b.channelenable >> c) & 1);
  if (!on.length) return t("no channel read out");
  const thr = on.map((c) => b.thresholds[c]);
  const lo = Math.min(...thr), hi = Math.max(...thr);
  const pos = on.filter((c) => (b.pulsePolarity >> c) & 1).length;
  const dir = pos === on.length ? t("positive pulses") : pos === 0 ? t("negative pulses")
                                : t("{p} positive, {n} negative", { p: pos, n: on.length - pos });
  return `${lo === hi ? t("threshold {n}", { n: lo }) : t("thresholds {a}–{b}", { a: lo, b: hi })} · ${dir}`;
}

function triggerText(mode, k, b, n, g) {
  if (mode === 0) return t("trigger: its own channels ({what})", { what: thresholdsText(b, n) });
  if (mode === 1) return k === 0 ? t("trigger: the external pulse on TRIG1 (LED), {pre} ns before it kept", { pre: fmtInt(g.trig_pre * 16) })
                                 : t("trigger: from the card before, on TRIG1 (LED)");
  if (mode === 2) return k === 0 ? t("trigger: the external pulse on TRIG1; its channels over threshold read out ({what})", { what: thresholdsText(b, n) })
                                 : t("trigger: from the card before, on TRIG1; its channels over threshold read out ({what})", { what: thresholdsText(b, n) });
  if (mode === 3) return t("trigger: testDAQ's software trigger, about once a second");
  return t("trigger mode {m}", { m: mode });
}

export function setupView(app) {
  const el = h("div.setup-view");
  const note = h("div.hint");
  const host = h("div.setup-svg");
  const foot = h("div.small.setup-foot");
  el.append(note, host, foot);

  function render() {
    const c = app.state.config, cfg = c.config, g = cfg.global, boards = cfg.boards;
    const n = c.channels || 8;
    const run = app.state.run, shown = run && (run.active ? run : run.last);
    const live = (shown && shown.boards) || [];                // the run's cards' states (with their brdID)
    const stats = app.state.stats && shown && app.state.stats.run_dir === shown.run_dir ? app.state.stats : null;
    const ext = g.trigmode === 1 || g.trigmode === 2, sync = g.ctrlmode === 3;
    setText(note, run && run.active ? t("From the configuration being edited, with the state of the run going.")
                                    : t("From the configuration being edited, with the state of the last run."));
    const extTop = ext && boards.length ? 54 : 0;
    const height = extTop + boards.length * BOX_H + Math.max(0, boards.length - 1) * GAP + 12;
    const svg = s("svg", { viewBox: `0 0 ${W} ${height}`, width: "100%", role: "img", "aria-label": t("The cards and how they are chained") },
      s("defs", {},
        s("marker", { id: "sv-arrow-trg", viewBox: "0 0 10 10", refX: "9", refY: "5", markerWidth: "7", markerHeight: "7", orient: "auto-start-reverse" },
          s("path", { d: "M0,0 L10,5 L0,10 z", class: "sv-head-trg" }))));
    const boxX = LEFT, boxW = W - LEFT - RIGHT, xTrg = boxX + boxW - 40;
    const y0 = (k) => extTop + k * (BOX_H + GAP);
    if (ext && boards.length) {                                // the pulser of an external trigger, into the master
      svg.append(s("rect", { x: xTrg - 110, y: 6, width: 150, height: 26, rx: 6, class: "sv-ext" }),
                 s("text", { x: xTrg - 35, y: 23, "text-anchor": "middle", class: "sv-t" }, t("pulser / external trigger")),
                 s("line", { x1: xTrg, y1: 32, x2: xTrg, y2: extTop - 2, class: "sv-trg", "marker-end": "url(#sv-arrow-trg)" }),
                 s("text", { x: xTrg - 8, y: extTop - 8, "text-anchor": "end", class: "sv-t sv-small" }, "→ TRIG1"));
    }
    const pre = 2 * g.pulse_pre, win = c.window_samples;
    boards.forEach((b, k) => {
      // the run's state of this card, by brdID (P1: by place, a card moved or removed shifted every state)
      const y = y0(k), L = live.find((x) => x.brdID === b.brdID), S = stats && stats.boards ? stats.boards[String(b.brdID)] : null;
      const role = boards.length === 1 ? "single" : k === 0 ? "master" : k === boards.length - 1 ? "last" : "middle";
      const on = Array.from({ length: n }, (_, ch) => ch).filter((ch) => (b.channelenable >> ch) & 1).length;
      const gEl = s("g", {});
      gEl.append(s("rect", { x: boxX, y, width: boxW, height: BOX_H, rx: 10,
                             class: `sv-box${k === 0 && boards.length > 1 ? " sv-master" : ""}${L && L.state === "error" ? " sv-bad" : ""}` }));
      gEl.append(line({ x: boxX + 12, y: y + 20, class: "sv-t sv-name" },
                      `${t("Board {n}", { n: k + 1 })} · ${c.ip_prefix}${b.IP} · brdID ${b.brdID}`, boxW - 130),
                 s("text", { x: boxX + boxW - 12, y: y + 20, "text-anchor": "end", class: `sv-t sv-role${role === "master" ? " sv-accent" : ""}` }, t(ROLE[role])));
      const window = g.trigmode === 0
        ? t("window {w} samples + those over the threshold, {p} before it", { w: fmtInt(win), p: fmtInt(pre) })
        : t("window {w} samples ({us} µs), {p} before the trigger", { w: fmtInt(win), us: fmtNum((win * 2) / 1000, 3), p: fmtInt(pre) });
      gEl.append(line({ x: boxX + 12, y: y + 38, class: "sv-t sv-dim" }, `${t("{k} of {n} channels read out", { k: on, n })} · 500 MS/s`, boxW - 24),
                 line({ x: boxX + 12, y: y + 55, class: "sv-t sv-dim" }, window, boxW - 24),
                 line({ x: boxX + 12, y: y + 73, class: "sv-t" }, triggerText(g.trigmode, k, b, n, g), boxW - 24),
                 line({ x: boxX + 12, y: y + 90, class: "sv-t" }, sync ? t("start: the first trigger (start mode 3)") : t("start: by software (start mode 0)"), boxW - 24));
      let state = t("no run yet");
      if (L) {
        state = [t(STATE[L.state] || L.state),
                 S ? t("{n} triggers", { n: fmtInt(S.triggers) }) : null,
                 S && S.recent_rate ? `${fmtNum(S.recent_rate, S.recent_rate >= 100 ? 0 : 1)} Hz` : null,
                 S && S.short ? t("{n} short", { n: fmtInt(S.short) }) : null,
                 S && S.missing ? t("{n} missing", { n: fmtInt(S.missing) }) : null,
                 L.message || null].filter(Boolean).join(" · ");
      }
      gEl.append(s("circle", { cx: boxX + 16, cy: y + 106, r: 4, class: `sv-led sv-led-${L ? L.state || "closed" : "none"}` }),
                 line({ x: boxX + 26, y: y + 110, class: "sv-t sv-dim" }, state, boxW - 40));
      svg.append(gEl);
      if (k < boards.length - 1) {                             // the chain cable to the next card
        const yA = y + BOX_H, yB = y0(k + 1), mid = (yA + yB) / 2;
        const carries = ext && sync ? t("TRIG2 → TRIG1: the start and the trigger") : ext ? t("TRIG2 → TRIG1: the trigger")
                      : sync ? t("TRIG2 → TRIG1: the start") : t("TRIG2 → TRIG1 (not used in this setup)");
        svg.append(s("line", { x1: xTrg, y1: yA, x2: xTrg, y2: yB - 1, class: `sv-trg${ext || sync ? "" : " sv-unused"}`, "marker-end": "url(#sv-arrow-trg)" }),
                   s("text", { x: xTrg - 8, y: mid + 4, "text-anchor": "end", class: "sv-t sv-small" }, carries));
      }
    });
    clear(host, svg);
    const lines = [];
    if (sync) lines.push(t("Start mode 3: every card waits for the first trigger, which the chain passes from the master; testDAQ waits at most 10 s for it."));
    else lines.push(t("Start mode 0: testDAQ starts every card by software (no sync), so their time tags do not start together."));
    if (g.trigmode === 0) lines.push(t("Trigger mode 0: every channel triggers on its own, when its pulse crosses its threshold; only that channel records."));
    clear(foot, lines.map((x) => h("div", x)));
  }

  return { el, render };
}
