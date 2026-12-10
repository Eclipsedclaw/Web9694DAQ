// Tool: the analysis jobs, one at a time in turn, and what the chosen one printed.
import { post } from "../api.js";
import { T, t } from "../i18n.js";
import { chip, clear, fail, fmtClock, h, icon } from "../ui.js";

const STATUS = { queued: "", running: "accent", cancelling: "warning", done: "good", failed: "critical", cancelled: "" };

export default {
  id: "jobs",
  title: T("Jobs"),
  icon: "chart",
  summary: T("one at a time, in turn; one thread each"),
  open: false,
  badge(app) {
    const jobs = app.state.jobs || [];
    const running = jobs.filter((j) => j.status === "running").length, queued = jobs.filter((j) => j.status === "queued").length;
    return running || queued ? t("{r} running · {q} waiting", { r: running, q: queued }) : "";
  },
  make(body, ctx) {
    const app = ctx.app;
    let selected = null;
    const list = h("ul.jobs");
    const out = h("div.log", { style: "min-height:220px;max-height:420px;border-top:0" });
    const head = h("div.row.nowrap", { style: "padding:10px 14px" });
    body.classList.add("flush");
    body.appendChild(h("div.jobs-grid",
      h("div.jobs-list", list),
      h("div", { style: "display:flex;flex-direction:column;min-width:0" }, head, out)));
    ctx.on("job", (id) => { selected = id; show(); });

    async function cancel(id) {
      try { await post("/api/tools/cancel", { id }); } catch (err) { fail(err); }
    }

    function show() {
      const jobs = app.state.jobs || [];
      if (selected === null && jobs.length) selected = jobs[0].id;
      clear(list, jobs.length ? jobs.map((j) => h(`li${j.id === selected ? ".on" : ""}`, { tabindex: "0", onclick: () => { selected = j.id; show(); } },
        h("div.grow", h("div.small.break", j.title), h("div.hint", `${j.user} · ${fmtClock(j.created).slice(11)}`)),
        chip(t(j.status), STATUS[j.status] || ""))) : h("li.muted", t("No jobs yet.")));
      const job = jobs.find((j) => j.id === selected);
      clear(head, job ? [h("span.grow.small.break", job.title), chip(t(job.status), STATUS[job.status] || ""),
                         ["queued", "running"].includes(job.status) && (job.user === (app.me.user || "guest") || app.can("control"))
                           ? h("button.btn.btn-sm", { type: "button", onclick: () => cancel(job.id) }, icon("stop"), t("Stop")) : null]
                      : h("span.hint", t("Choose a job to see what it printed.")));
      const atEnd = out.scrollHeight - out.scrollTop - out.clientHeight < 40;
      clear(out, job && job.output ? job.output.map((line, i) => h(`div.line${/error|traceback|exception/i.test(line) ? ".error" : ""}`,
                                                                   h("span.n", i + 1), h("span", line)))
                                   : h("div.empty", t("Nothing printed yet.")));
      if (atEnd) out.scrollTop = out.scrollHeight;
      for (const j of jobs) {                     // a job that just finished may have new outputs
        if (j.status === "done" && !j.seen) { j.seen = true; ctx.emit("outputs"); }
      }
    }

    show();
    return { update(type) { if (type === "job") show(); } };
  },
};
