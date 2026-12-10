// Tool: the ROOT conversions, the one going (with its progress) and the ones before it, newest first.
import { post } from "../api.js";
import { T, t } from "../i18n.js";
import { basename, clear, fail, fmtClock, fmtInt, h, icon } from "../ui.js";

// the conversion or building going, in words (also the Run page's)
export function busyText(R) {
  const what = { name: basename(R.current || ""), n: R.number, total: R.total, p: Math.round(R.percent) };
  return R.current_kind === "build" ? t("Events: building those of {name} ({n} of {total}) · {p} %", what)
    : t("ROOT: converting {name} ({n} of {total}) · {p} %", what);
}

export default {
  id: "rootconv",
  title: T("ROOT conversions"),
  icon: "refresh",
  summary: T("every .dat file of a run becomes a checked .root file next to it, and its events when asked"),
  open: false,
  badge(app) {
    const R = app.state.root;
    const p = { p: R ? Math.round(R.percent) : 0 };
    return !(R && R.busy) ? "" : R.current_kind === "build" ? t("building events · {p} %", p) : t("converting · {p} %", p);
  },
  make(body, ctx) {
    const app = ctx.app;
    const box = h("div.stack", { style: "gap:8px" });
    body.appendChild(box);

    function show() {
      const R = app.state.root;
      const rows = [];
      if (R && R.busy) {
        rows.push(h("div.row.nowrap", h("span.led.busy.pulse"),
                    h("span.grow.break", busyText(R)),
                    app.can("control") ? h("button.btn.btn-sm", { type: "button", onclick: () => post("/api/root/cancel").catch(fail) },
                                         R.current_kind === "build" ? t("Stop building") : t("Stop converting")) : null),
                  h("div.progress", h("span", { style: `width:${R.percent}%` })));
      }
      const hist = (R && R.history) || [];
      if (!hist.length && !(R && R.busy)) rows.push(h("div.empty-state", icon("refresh"), t("No conversions yet.")));
      for (const r of [...hist].reverse()) {
        rows.push(h("div.row.nowrap", h(`span.led.${r.status === "ok" ? "ok" : r.status === "cancelled" ? "" : "warn"}`),
                    h("span.grow.break.small", `${basename(r.root || r.dat)} · ${t(r.status)}${r.status !== "ok" ? ""
                      : r.kind === "build" ? ` · ${t("{e} events of {n} waveforms", { e: fmtInt(r.events), n: fmtInt(r.waveforms_dat) })}`
                      : ` · ${fmtInt(r.waveforms_root)} ${t("waveforms")}`}`),
                    h("span.hint.nowrap", `${r.by || "?"} · ${fmtClock(r.time).slice(11)}`)));
      }
      clear(box, rows);
    }

    show();
    return { update(type) { if (type === "root" || type === "root_done") show(); } };
  },
};
