// Tool: your own outputs (in <save folder>/users/<name>/): the plots of each analysis together, newest first,
// open on the page; every file can be downloaded.
import { get } from "../api.js";
import { T, t } from "../i18n.js";
import { basename, clear, dialog, fail, fmtBytes, h, icon, setText } from "../ui.js";

export default {
  id: "outputs",
  title: T("Your outputs"),
  icon: "folder",
  summary: T("the plots and files of your analyses"),
  open: false,
  make(body, ctx) {
    const folder = h("span.hint.mono.break.grow");
    const thumbs = h("div.thumbs"), others = h("ul.file-list");
    body.append(h("div.row.nowrap", folder, h("button.btn.btn-sm", { type: "button", onclick: load }, icon("refresh"), t("Refresh"))),
                thumbs, others);
    ctx.on("outputs", () => load());

    async function load() {
      let data;
      try { data = await get("/api/tools/outputs"); } catch (err) { fail(err); return; }
      setText(folder, data.folder);
      const images = data.files.filter((f) => f.path.toLowerCase().endsWith(".png"));
      const rest = data.files.filter((f) => !f.path.toLowerCase().endsWith(".png"));
      const url = (f, download) => `/api/tools/output?path=${encodeURIComponent(f.path)}${download ? "&download=1" : ""}`;
      const folderOf = (f) => (f.path.includes("/") ? f.path.slice(0, f.path.lastIndexOf("/")) : "");
      const groups = [];                  // the plots of one analysis together, under its folder, newest first
      for (const f of images.slice(0, 120)) {
        let g = groups.find((x) => x.folder === folderOf(f));
        if (!g) groups.push(g = { folder: folderOf(f), files: [] });
        g.files.push(f);
      }
      clear(thumbs, groups.map((g) => [
        h("div.row", { style: "grid-column:1/-1;margin-top:4px" }, icon("folder"), h("b.small.break", g.folder || "."),
          h("span.hint", t("{n} plots", { n: g.files.length }))),
        g.files.map((f) => h("figure.thumb", { style: "margin:0", tabindex: "0", onclick: () => view(f, url(f)) },
          h("img", { src: url(f), alt: f.path, loading: "lazy" }), h("figcaption.cap", { title: f.path }, basename(f.path))))]));
      clear(others, rest.slice(0, 200).map((f) => h("li", icon("file"), h("span.name", { title: f.path }, f.path), h("span.meta", fmtBytes(f.size)),
        h("a.btn.btn-sm.btn-ghost", { href: url(f, true), "aria-label": t("Download") }, icon("download")))));
      if (!data.files.length) thumbs.appendChild(h("div.empty-state", icon("chart"), t("No outputs yet: run an analysis above.")));
    }

    function view(f, src) {
      dialog({ title: f.path, wide: true, body: h("img", { src, alt: f.path, style: "width:100%;background:#fff;border-radius:8px" }),
               actions: [{ label: t("Close"), value: null }, { label: t("Download"), kind: "primary", icon: "download",
                                                                run: () => { window.location.href = `${src}&download=1`; return null; } }] });
    }

    load();
    return {};
  },
};
