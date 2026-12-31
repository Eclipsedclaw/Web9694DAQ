// Tool: a data file and what to do with it: convert a .dat file to ROOT, build its events (every card per trigger:
// NAME_events.root), save events as a text file, or run the DAQ_YY analysis scripts on a ROOT file
// (analyze_baseline.py, plot_waveforms.py). A job opens the Jobs tool; its plots go to "Your outputs".
import { get, post } from "../api.js";
import { T, t } from "../i18n.js";
import { basename, chooseFile, fail, fmtBytes, fmtInt, h, icon, setText, store, toast } from "../ui.js";

export default {
  id: "datafile",
  title: T("Data file"),
  icon: "file",
  summary: T("convert a .dat file to ROOT, build its events, save events as text, or analyze a ROOT file with the DAQ_YY scripts"),
  open: true,
  make(body, ctx) {
    let file = store("tools.file") || "", info = null;
    const fileText = h("span.grow.mono.small.break");
    const infoLine = h("div.hint");
    const convertBtn = h("button.btn", { type: "button", onclick: convert }, icon("refresh"), t("Convert to ROOT"));
    const baselineBtn = h("button.btn", { type: "button", onclick: () => runTool("baseline") }, icon("chart"), t("Analyze baseline"));
    const board = h("input.input.num", { type: "number", min: "1", max: "999", value: store("tools.board") || "1", style: "width:80px" });
    const channel = h("input.input.num", { type: "number", min: "0", max: "7", value: store("tools.channel") || "0", style: "width:70px" });
    const triggers = h("input.input", { value: store("tools.triggers") || "short", style: "width:130px",
                                        title: t('"short", "all", or numbers such as 0,2,5-7') });
    const plotBtn = h("button.btn", { type: "button", onclick: () => runTool("waveforms") }, icon("wave"), t("Plot waveforms"));
    // events: the waveforms of every card grouped by trigger time tag, within a window
    const windowIn = h("input.input.num", { type: "number", min: "2", max: "1000000", step: "2", style: "width:100px",
                                            value: store("tools.window") || String(ctx.app.state.settings.values.event_window_ns || 1000),
                                            "aria-label": t("window (ns)") });
    const buildBtn = h("button.btn", { type: "button", onclick: buildEvents }, icon("grid"), t("Build events"));
    const exFirst = h("input.input.num", { type: "number", min: "0", value: store("tools.exFirst") || "0", style: "width:90px", "aria-label": t("from event") });
    const exCount = h("input.input.num", { type: "number", min: "1", max: "100000", value: store("tools.exCount") || "10", style: "width:80px", "aria-label": t("events") });
    const exCard = h("input.input.num", { type: "number", min: "0", max: "999", value: store("tools.exCard") || "", placeholder: t("all"), style: "width:80px",
                                          "aria-label": t("card (brdID)") });
    const exportBtn = h("button.btn", { type: "button", onclick: exportText }, icon("download"), t("Text file"));
    body.append(
      h("div.row.nowrap", icon("file"), fileText, h("button.btn.btn-sm", { type: "button", onclick: pick }, icon("folder"), t("Choose file…"))),
      infoLine,
      h("div.row", convertBtn, h("span.hint", t(".dat → .root next to it, checked; never over an existing .root"))),
      h("div.row", buildBtn, h("span.label", t("window (ns)")), windowIn,
        h("span.hint", t(".dat → NAME_events.root next to it: one entry per trigger with every card's waveforms (raw2root_new's names)"))),
      // each .dat part is built alone (A7): testDAQ starts a new part between two blocks of the cards, not between triggers
      h("div.hint", t("Built per 2 GiB part: a trigger split over two parts gives two incomplete events (up to about 0.5–1 % of events)")),
      h("div.row", exportBtn, h("span.label", t("from event")), exFirst, h("span.label", t("events")), exCount,
        h("span.label", t("card (brdID)")), exCard, h("span.hint", t("the same events, as text: a column per channel"))),
      h("div.row", baselineBtn, h("span.hint", t("analyze_baseline.py: pedestal and noise of every channel"))),
      h("div.row", plotBtn, h("span.label", t("Board")), board, h("span.label", t("Channel")), channel,
        h("span.label", t("Triggers")), triggers));

    async function pick() {
      const p = await chooseFile({ title: t("Choose a data file") });
      if (p) { file = p; store("tools.file", p); await loadInfo(); }
    }

    let asked = 0;          // the newest request: an older answer that comes later is dropped (P15)
    async function loadInfo() {
      const mine = ++asked, path = file;
      info = null;
      let got = null;
      if (path) {
        try { got = await get("/api/files/info", { path }); } catch (err) { got = { error: err.message }; }
      }
      if (mine !== asked) return;
      info = got;
      show();
    }

    function show() {
      setText(fileText, file || t("No file chosen yet."));
      const kind = info && !info.error ? info.kind : file.toLowerCase().endsWith(".root") ? "root" : "dat";
      setText(infoLine, info && info.error ? info.error : info ? t("{kind} file · {w} waveforms · {b} boards · {size}",
        { kind: kind === "root" ? "ROOT" : ".dat", w: fmtInt(info.waveforms), b: Object.keys(info.boards).length, size: fmtBytes(info.size) }) : "");
      convertBtn.disabled = buildBtn.disabled = !file || kind !== "dat" || Boolean(info && info.error);
      exportBtn.disabled = !file || Boolean(info && info.error);
      baselineBtn.disabled = plotBtn.disabled = !file || kind !== "root" || Boolean(info && info.error);
    }

    async function convert() {
      try {
        await post("/api/root/convert", { path: file });
        toast(t("Conversion queued: {name}", { name: basename(file) }), "ok");
        ctx.open("rootconv");
      } catch (err) { fail(err); }
    }

    function windowNs() {
      const w = Number(windowIn.value);
      if (!Number.isFinite(w) || w < 2 || w > 1e6) { toast(t("The window is from 2 to 1000000 ns"), "error"); return null; }
      store("tools.window", windowIn.value);
      return w;
    }

    async function buildEvents() {
      const w = windowNs();
      if (w === null) return;
      try {
        const r = await post("/api/root/build", { path: file, window_ns: w });
        toast(t("Events queued: {name}", { name: basename(r.out) }), "ok");
        ctx.open("rootconv");
      } catch (err) { fail(err); }
    }

    async function exportText() {
      const w = windowNs();
      if (w === null) return;
      store("tools.exFirst", exFirst.value);
      store("tools.exCount", exCount.value);
      store("tools.exCard", exCard.value);
      const q = { path: file, first: exFirst.value || "0", count: exCount.value || "10", window: String(w) };
      if (exCard.value !== "") q.board = exCard.value;
      // asked first, so that a refusal (too many samples, no such event) is a message, not a downloaded file
      let c;
      try { c = await get("/api/files/events_text", { ...q, check: "1" }); } catch (err) { fail(err); return; }
      toast(t("Saving {name}: {n} events of {total}", { name: c.name, n: fmtInt(c.events), total: fmtInt(c.total) }), "ok");
      const a = h("a", { href: `/api/files/events_text?${new URLSearchParams(q)}`, download: "" });
      document.body.appendChild(a);
      a.click();
      a.remove();
    }

    async function runTool(kind) {
      store("tools.board", board.value);
      store("tools.channel", channel.value);
      store("tools.triggers", triggers.value);
      try {
        const job = await post("/api/tools/run", { kind, path: file, board: Number(board.value), channel: Number(channel.value),
                                                   triggers: triggers.value });
        toast(t("Job queued: {title}", { title: job.title }), "ok");
        ctx.open("jobs");
        ctx.emit("job", job.id);
      } catch (err) { fail(err); }
    }

    loadInfo();
    return { update(type) { if (type === "root_done") loadInfo(); } };
  },
};
