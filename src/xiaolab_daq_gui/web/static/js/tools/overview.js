// Tool: one number per channel for all boards, as a board x channel heat map, live or for a whole ROOT or .dat
// file. Magnitudes use the one-hue blue ramp; problem counts a warm heat ramp where zero stays uncolored. A scale
// legend says what the colors mean, every cell shows its value, and hovering a cell shows all its counters.
import { get } from "../api.js";
import { T, t } from "../i18n.js";
import { basename, chooseFile, clear, fail, fmtInt, fmtNum, h, hideTip, icon, runCards, segmented, setText, showTip, store } from "../ui.js";

const QUANTITIES = [["waveforms", T("waveforms"), false], ["rate", T("rate (Hz)"), false],
                    ["short", T("short waveforms"), true], ["missing", T("missing waveforms"), true],
                    ["tbusy_rises", T("tbusy rises"), true], ["mean", T("waveform mean (newest)"), false],
                    ["std", T("waveform σ (newest)"), false]];
const SEQUENTIAL = ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"];
const PROBLEM = ["#fde7b0", "#fab219", "#ec835a", "#d03b3b"];

function ramp(colors, f) {
  f = Math.min(Math.max(f, 0), 1) * (colors.length - 1);
  const i = Math.min(Math.floor(f), colors.length - 2), k = f - i;
  const a = parseInt(colors[i].slice(1), 16), b = parseInt(colors[i + 1].slice(1), 16);
  const mix = (s) => Math.round(((a >> s) & 255) + (((b >> s) & 255) - ((a >> s) & 255)) * k);
  return [mix(16), mix(8), mix(0)];
}

function inkOn([r, g, b]) {           // white or near-black, whichever contrasts more (WCAG luminance)
  const lin = [r, g, b].map((v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
  const L = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
  return 1.05 / (L + 0.05) > (L + 0.05) / 0.0534 ? "#ffffff" : "#0b0b0b";
}

export default {
  id: "overview",
  title: T("Overview of all channels"),
  icon: "grid",
  summary: T("one number per channel for all boards, as a heat map: live or for a whole file"),
  open: true,
  make(body, ctx) {
    const app = ctx.app;
    const sub = h("div.hint");
    let source = store("overview.source") === "file" && store("overview.file") ? "file" : "live";
    let file = store("overview.file") || "", fileStats = null;
    let quantity = store("overview.quantity") || "waveforms";
    const sourceSeg = segmented([["live", t("Live")], ["file", t("File")]], source, (v) => setSource(v), { label: t("Source") });
    const fileName = h("span.chip");
    const openBtn = h("button.btn.btn-sm", { type: "button", onclick: pickFile }, icon("folder"), t("Open file…"));
    const qSel = h("select.input", { "aria-label": t("Show"), onchange: () => { quantity = qSel.value; store("overview.quantity", quantity); render(); } },
                   QUANTITIES.map(([k, title]) => h("option", { value: k, selected: k === quantity }, t(title))));
    const totals = h("span.text2");
    const scale = h("div.scale");
    const table = h("table.heat");
    body.append(h("div.row", h("span.label", t("Source")), sourceSeg, fileName, openBtn, h("span.sep"),
                  h("span.label", t("Show")), qSel, h("span.spacer"), totals),
                sub, h("div.row", h("b.small", t("Boards and channels")), h("span.spacer"), scale), h("div.table-wrap", table));

    function stats() { return source === "file" ? fileStats : app.state.stats; }

    // one row per card of the data (P2: the rows were the cards of the configuration being edited, so a file of
    // other cards showed only "—"): live in the order of the run's cards, then any other card that sent data; a file
    // in brdID order; with no data yet, the run's (or the configuration's) cards
    function rowsOf(st) {
      const cards = source === "live" || !st ? runCards(app) : [];
      const ids = cards.map((b) => b.brdID);
      for (const k of Object.keys((st && st.boards) || {})) if (!ids.includes(Number(k))) ids.push(Number(k));
      if (source === "file" && st) ids.sort((a, b) => a - b);
      return ids.map((id) => {
        const i = cards.findIndex((b) => b.brdID === id);
        return i >= 0 ? { ...cards[i], n: i + 1 } : { brdID: id, IP: "", channelenable: 0 };
      });
    }

    function render() {
      const cfg = app.state.config;
      const st = stats();
      const [, , problem] = QUANTITIES.find((q) => q[0] === quantity) || QUANTITIES[0];
      const cells = [];
      const values = [];
      const rowsList = rowsOf(st);
      rowsList.forEach((b, r) => {
        for (let c = 0; c < 8; c++) {
          const chid = 10000 + 10 * b.brdID + c;
          const s = st && st.channels ? st.channels[String(chid)] : null;
          const enabled = s ? s.expected || s.waveforms > 0 : (b.channelenable >> c) & 1;     // as the data say (P2)
          const v = s ? s[quantity] : null;
          cells.push({ r, c, chid, enabled, s, v });
          if (enabled && v !== null && v !== undefined) values.push(v);
        }
      });
      const lo = values.length ? Math.min(...values) : 0, hi = values.length ? Math.max(...values) : 0;
      const head = h("tr", h("th.row-head", ""), [0, 1, 2, 3, 4, 5, 6, 7].map((c) => h("th", `CH${c}`)));
      const rows = rowsList.map((b, r) => h("tr", h("th.row-head", { title: b.IP ? `${cfg.ip_prefix}${b.IP}` : "" },
                                                     b.IP ? t("Board {n} · {ip}", { n: b.n, ip: b.IP }) : `brdID ${b.brdID}`),
        cells.filter((x) => x.r === r).map((x) => cell(x, problem, lo, hi))));
      clear(table, h("thead", head), h("tbody", rows));
      // legend: what the colors mean
      const stops = problem ? PROBLEM : SEQUENTIAL;
      const bar = h("span.scale-bar");
      bar.style.background = `linear-gradient(90deg, ${stops.join(", ")})`;
      clear(scale, problem ? h("span", t("0: no color")) : null, h("span.num", fmt(problem ? (values.some((v) => v > 0) ? Math.min(...values.filter((v) => v > 0)) : 0) : lo)),
            bar, h("span.num", fmt(hi)));
      const tt = st && st.totals;
      setText(totals, tt ? t("{w} waveforms · {s} short · {m} missing · {p} channels with problems", { w: fmtInt(tt.waveforms), s: fmtInt(tt.short),
                                                                                                     m: fmtInt(tt.missing), p: fmtInt(tt.channels_with_problems) })
                           + (typeof st.read_percent === "number"      // a run that ended before the live view read all of it
                             ? " · " + t("counters incomplete: {p} % of the data read", { p: st.read_percent }) : "")
                         : t("No data yet."));
      sourceSeg.set(source);
      fileName.classList.toggle("hidden", source !== "file" || !file);
      setText(fileName, basename(file));
      fileName.title = file;
      let text = source === "file" ? t("File {path} (whole file; the waveforms on the Run page show mean and σ)", { path: file })
                                   : t("Live: counts of the running run, from its .dat file (missing counts settle a few triggers after they happen)");
      const s = source === "file" && fileStats ? fileStats.settings : null;
      if (s) {
        const n = fmtInt(s.expected);
        text += " · " + (s.source === "run" ? t("short: fewer than {n} samples, from the settings of run {run}", { n, run: s.run })
                       : s.source === "conf" ? t("short: fewer than {n} samples, from {name} next to the file", { n, name: s.conf })
                       : s.source === "server" ? t("short: fewer than {n} samples (no run record; the server's configuration fits the file)", { n })
                       : t("short: fewer than {n} samples, the file's most common record length (no run record)", { n }));
      }
      setText(sub, text);
    }

    function fmt(v) {
      if (v === null || v === undefined) return "—";
      return ["rate", "mean", "std"].includes(quantity) ? fmtNum(v, quantity === "rate" ? 3 : 2) : fmtInt(v);
    }

    function cell(x, problem, lo, hi) {
      const td = h("td");
      if (!x.enabled) {
        td.className = "off";
        td.textContent = t("off");
        return td;
      }
      if (x.v === null || x.v === undefined) {
        td.textContent = "—";
      } else {
        td.textContent = fmt(x.v);
        if (!problem || x.v > 0) {
          const rgb = problem ? ramp(PROBLEM, hi ? x.v / hi : 1) : ramp(SEQUENTIAL, hi > lo ? (x.v - lo) / (hi - lo) : 0.5);
          td.style.background = `rgb(${rgb.join(",")})`;
          td.style.color = inkOn(rgb);
        }
      }
      td.tabIndex = 0;
      const tip = () => tooltip(x);
      td.addEventListener("pointermove", (e) => showTip(e, tip()));
      td.addEventListener("pointerleave", hideTip);
      td.addEventListener("focus", () => { const r = td.getBoundingClientRect(); showTip({ clientX: r.right, clientY: r.top }, tip()); });
      td.addEventListener("blur", hideTip);
      td.setAttribute("aria-label", `ch${x.chid}: ${td.textContent}`);
      return td;
    }

    function tooltip(x) {
      const s = x.s;
      const row = (label, value) => h("div.tr", h("span", label), h("b", value));
      return h("div", h("div.tv", `ch${x.chid}`),
               s ? [row(t("waveforms"), fmtInt(s.waveforms)), row(t("rate (Hz)"), s.rate === null ? "—" : fmtNum(s.rate, 3)),
                    row(t("short waveforms"), fmtInt(s.short)), row(t("missing waveforms"), fmtInt(s.missing)),
                    row(t("tbusy rises"), fmtInt(s.tbusy_rises)),
                    row(t("waveform mean (newest)"), s.mean === null ? "—" : fmtNum(s.mean, 1)),
                    row(t("waveform σ (newest)"), s.std === null ? "—" : fmtNum(s.std, 2))]
                 : h("div.text2", t("No data yet.")));
    }

    let asked = 0;          // the newest choice: a count that comes after another choice is dropped (P15)
    async function setSource(v) {
      if (v === "file" && !file) { await pickFile(); return; }
      asked++;
      source = v;
      store("overview.source", v);
      if (v === "file") await openFile(file); else render();
    }

    async function pickFile() {
      const path = await chooseFile({ title: t("Open a ROOT or .dat file") });
      if (path) await openFile(path); else render();
    }

    async function openFile(path) {
      const mine = ++asked;
      setText(totals, t("Counting…"));
      try {
        const got = await get("/api/files/overview", { path });
        if (mine !== asked) return;
        fileStats = got;
        file = path;
        source = "file";
        store("overview.file", path);
        store("overview.source", "file");
      } catch (err) {
        if (mine !== asked) return;
        fail(err);
        source = "live";
        store("overview.source", "live");
      }
      render();
    }

    if (source === "file") openFile(file); else render();
    return {
      update(type) { if ((type === "stats" && source === "live") || type === "config") render(); },
      unmount() { hideTip(); },
    };
  },
};
