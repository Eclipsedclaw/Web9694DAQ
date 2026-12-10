// Tool: the timestamps in a data file. Every waveform carries the trigger time tag of its card (ttt: the card's
// clock in 2 ns ticks; the clocks of the cards start together with the run), so the waveforms of a .dat or ROOT
// file can be listed in time order: card, channel, ttt and the time it means, the interval to the previous
// waveform of the same channel, the record length, and the channel's busy counter (tbusy, 4 ns ticks). The
// server sends one page at a time (GET /api/files/timestamps), for one card or channel number if chosen.
import { get } from "../api.js";
import { T, t } from "../i18n.js";
import { basename, chooseFile, clear, fail, fmtInt, h, icon, setText, store } from "../ui.js";

const TICK_S = 2e-9;                    // ttt ticks
const SIZES = [50, 100, 200, 500];

export default {
  id: "timestamps",
  title: T("Timestamps"),
  icon: "clock",
  summary: T("every waveform of a file in time order, from the trigger time tags it carries"),
  open: true,
  make(body) {
    let file = store("timestamps.file") || "";
    let board = store("timestamps.board") || "", channel = store("timestamps.channel") || "";
    let size = SIZES.includes(Number(store("timestamps.size"))) ? Number(store("timestamps.size")) : 100;
    let page = 0, data = null, busy = false;

    const fileName = h("span.chip.hidden");
    const openBtn = h("button.btn.btn-sm", { type: "button", onclick: pickFile }, icon("folder"), t("Open file…"));
    const boardSel = h("select.input", { "aria-label": t("Card"), onchange: () => { board = boardSel.value; store("timestamps.board", board); load(0); } });
    const chanSel = h("select.input", { "aria-label": t("Channel"), onchange: () => { channel = chanSel.value; store("timestamps.channel", channel); load(0); } },
                      h("option", { value: "" }, t("all channels")),
                      [0, 1, 2, 3, 4, 5, 6, 7].map((c) => h("option", { value: String(c), selected: String(c) === channel }, `CH${c}`)));
    const sizeSel = h("select.input", { "aria-label": t("Rows per page"),
                                        onchange: () => { const top = page * size; size = Number(sizeSel.value); store("timestamps.size", size); load(Math.floor(top / size)); } },
                      SIZES.map((n) => h("option", { value: String(n), selected: n === size }, String(n))));
    const info = h("div.hint");
    const rows = h("tbody");
    const table = h("table.table.ts-table",
      h("thead", h("tr",
        h("th.n", { title: t("place in time order (of the card and channel chosen)") }, "#"),
        h("th.n", { title: t("brdID of the card: chid = 10000 + 10 × brdID + channel") }, t("Card")),
        h("th.n", t("Channel")),
        h("th.n", { title: t("trigger time tag in the data: the card's clock in 2 ns ticks") }, "ttt"),
        h("th.n", { title: t("ttt × 2 ns: the time on the cards' clock, which starts with the run") }, t("time (s)")),
        h("th.n", { title: t("time since the previous waveform of the same channel; — for its first") }, t("Δt to previous (ms)")),
        h("th.n", { title: t("number of samples of the waveform (record length)") }, t("Samples")),
        h("th.n", { title: t("busy counter of the channel: its total busy time, in 4 ns ticks") }, "tbusy"))),
      rows);
    const firstBtn = h("button.btn.btn-sm", { type: "button", onclick: () => load(0) }, t("First"));
    const prevBtn = h("button.btn.btn-sm.btn-icon", { type: "button", title: t("Previous page"), "aria-label": t("Previous page"), onclick: () => load(page - 1) }, icon("left"));
    const nextBtn = h("button.btn.btn-sm.btn-icon", { type: "button", title: t("Next page"), "aria-label": t("Next page"), onclick: () => load(page + 1) }, icon("right"));
    const lastBtn = h("button.btn.btn-sm", { type: "button", onclick: () => load((data && data.pages ? data.pages : 1) - 1) }, t("Last"));
    const pageInput = h("input.input.num", { type: "number", min: "1", value: "1", style: "width:84px", "aria-label": t("Page"),
                                             onchange: () => load(Math.max(0, Math.round(Number(pageInput.value) || 1) - 1)) });
    const pagesText = h("span.text2.small");
    const atInput = h("input.input.num", { type: "number", min: "0", step: "any", style: "width:120px", "aria-label": t("Go to time (s)"),
                                           onkeydown: (e) => { if (e.key === "Enter") goTime(); } });
    const goBtn = h("button.btn.btn-sm", { type: "button", onclick: goTime }, t("Go"));
    const wrap = h("div.table-wrap.ts-wrap", table);
    const pager = h("div.row.ts-pager", firstBtn, prevBtn, h("span.label", t("Page")), pageInput, pagesText, nextBtn, lastBtn,
                    h("span.spacer"), h("span.label", t("Go to time (s)")), atInput, goBtn);
    body.append(
      h("div.row", h("span.label", t("File")), fileName, openBtn, h("span.sep"),
        h("span.label", t("Card")), boardSel, h("span.label", t("Channel")), chanSel, h("span.sep"),
        h("span.label", t("Rows per page")), sizeSel),
      info,
      wrap, pager);

    let asked = 0;          // the newest request: an older answer that comes later is dropped (P15)
    async function load(p, at) {
      if (!file) { render(); return; }
      const mine = ++asked;
      busy = true;
      setText(info, t("Reading the file…"));
      try {
        const got = await get("/api/files/timestamps", { path: file, board, channel, page: p, size, at });
        if (mine !== asked) return;
        data = got;
        page = data.page;
        if (board && !data.boards.includes(Number(board))) {       // a card the file does not have: all cards
          board = "";
          store("timestamps.board", "");
          return load(0, at);
        }
      } catch (err) {
        if (mine !== asked) return;
        data = { error: err.message };
      }
      busy = false;
      render();
      const marked = rows.querySelector("tr.mark");
      if (marked) marked.scrollIntoView({ block: "nearest" });
    }

    function render() {
      fileName.classList.toggle("hidden", !file);
      setText(fileName, basename(file));
      fileName.title = file;
      const ok = data && !data.error;
      const boards = ok ? data.boards : [];
      clear(boardSel, h("option", { value: "" }, t("all cards")),
            boards.map((b) => h("option", { value: String(b), selected: String(b) === board }, t("card {n}", { n: b }))));
      chanSel.value = channel;
      if (!file) setText(info, t("Open a .dat or ROOT file: its waveforms are listed in the order of their trigger time tags."));
      else if (!ok) setText(info, data ? data.error : "");
      else {
        const what = board || channel ? t("{n} of its {w} waveforms", { n: fmtInt(data.rows_total), w: fmtInt(data.waveforms) })
                                      : t("{w} waveforms", { w: fmtInt(data.waveforms) });
        const when = data.first === null ? "" : " · " + t("first at {a} s, last at {b} s on the cards' clock: {s} s apart",
          { a: (data.first * TICK_S).toFixed(6), b: (data.last * TICK_S).toFixed(6), s: ((data.last - data.first) * TICK_S).toFixed(6) });
        setText(info, what + when);
      }
      const list = ok ? data.rows : [];
      clear(rows, list.map(([n, b, c, ttt, dt, nsamps, tbusy]) =>
        h(`tr${data.mark !== null && n - 1 === data.mark ? ".mark" : ""}`,
          h("td.n.dim", fmtInt(n)), h("td.n", String(b)), h("td.n", String(c)), h("td.n.mono", String(ttt)),
          h("td.n", (ttt * TICK_S).toFixed(9)), h(`td.n${dt < 0 ? ".dim" : ""}`, dt < 0 ? "—" : (dt * TICK_S * 1e3).toFixed(6)),
          h("td.n", fmtInt(nsamps)), h("td.n.mono", String(tbusy)))));
      if (ok && !list.length) rows.appendChild(h("tr", h("td.empty", { colspan: "8" }, t("No waveforms."))));
      const pages = ok ? data.pages : 1;
      pageInput.max = String(pages);
      pageInput.value = String(page + 1);
      setText(pagesText, pages === 1 ? t("of 1 page") : t("of {n} pages", { n: fmtInt(pages) }));
      wrap.classList.toggle("hidden", !ok);         // the table and its pages once a file is open
      pager.classList.toggle("hidden", !ok);
      firstBtn.disabled = prevBtn.disabled = !ok || busy || page <= 0;
      nextBtn.disabled = lastBtn.disabled = !ok || busy || page >= pages - 1;
      pageInput.disabled = atInput.disabled = goBtn.disabled = boardSel.disabled = chanSel.disabled = sizeSel.disabled = !ok;
    }

    function goTime() {
      const v = Number(atInput.value);
      if (atInput.value === "" || !Number.isFinite(v) || v < 0) { fail(new Error(t("Give a time in seconds, 0 or more"))); return; }
      load(0, v);
    }

    async function pickFile() {
      const path = await chooseFile({ title: t("Open a ROOT or .dat file") });
      if (!path) return;
      file = path;
      board = channel = "";
      store("timestamps.file", file);
      store("timestamps.board", "");
      store("timestamps.channel", "");
      await load(0);
    }

    load(0);
    return {};
  },
};
