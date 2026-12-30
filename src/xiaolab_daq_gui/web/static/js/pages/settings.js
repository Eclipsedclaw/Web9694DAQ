// Settings page: the server's settings (operators change them, everyone can read them), this browser's
// choices (theme, language, layout), and your account.
import { put } from "../api.js";
import { T, t } from "../i18n.js";
import { CONF_FILES, chip, choosePath, clear, clearLayout, confirmDialog, fail, h, icon, roleChip, segmented, store, toast, toggle } from "../ui.js";

const FIELDS = [
  ["config_file", T("testdaq.conf loaded at start"), "file"],
  ["conf_dir", T("folder of the configuration files (Open… starts there)"), "folder"], ["testdaq", T("testDAQ program"), "file"],
  ["raw2root", T("raw2root_new program"), "file"], ["scripts_dir", T("folder of analyze_baseline.py and plot_waveforms.py"), "folder"],
  ["analysis_python", T("Python with ROOT, for the analysis scripts"), "file"],
  ["root_setup", T("ROOT setup (thisroot.sh), loaded before the analysis scripts"), "file"],
  ["runs_dir", T("save folder (run records and users' outputs)"), "folder"],
  ["data_dirs", T("more data folders users may open (one per line)"), "folders"],
  ["use_simulator", T("simulator"), "bool"], ["simulator_options", T("simulator options"), "text"],
  ["convert_to_root", T("Convert to ROOT after the run"), "bool"],
  ["run_folders", T("a folder for every run"), "bool"],
  ["build_events", T("Build events after the run"), "bool"], ["event_window_ns", T("event window (ns)"), "int"],
  ["refresh_ms", T("counters refresh (ms); plots once a second"), "int"],
  ["finish_read_s", T("reading after a run (s)"), "int"],
];
// what the chooser of a file setting shows first (all files one click away)
const PROGRAMS = [[T("programs"), (e) => e.exec], ["all", () => true]];
const PICK = { config_file: CONF_FILES, testdaq: PROGRAMS, raw2root: PROGRAMS, analysis_python: PROGRAMS,
               root_setup: [[T(".sh files"), (e) => e.name.endsWith(".sh")], ["all", () => true]] };

export function settingsPage(root, app) {
  const can = app.can("control");
  const page = h("div.page");
  root.appendChild(page);
  page.appendChild(h("div.page-head", h("h1", t("Settings"))));
  const values = { ...app.state.settings.values };
  const changes = {};
  const saveBtn = h("button.btn.btn-primary", { type: "button", disabled: true, onclick: save }, icon("check"), t("Save settings"));
  const grid = h("div.form-grid");

  // the programs the service account runs are the admins' to choose (A15); the rest the operators'
  const locked = (key) => !can || ((app.state.settings.admin_only || []).includes(key) && !app.can("admin"));

  function control(key, kind) {
    const can = !locked(key);
    const v = values[key];
    const mark = (val) => { changes[key] = val; saveBtn.disabled = false; };
    if (kind === "bool") {
      const label = key === "use_simulator" ? t("use the simulator instead of testDAQ (no hardware)")
        : key === "build_events" ? t("after every run, also NAME_events.root next to each .root file: every card's waveforms per trigger")
        : key === "run_folders" ? t("runNNNNN/dat (.dat, .conf) and runNNNNN/root (.root) in the raw data folder; off: all side by side")
        : t("after every run, its .dat files become .root files");
      return toggle(label, Boolean(v), (on) => mark(on), { disabled: !can });
    }
    if (kind === "folders") {
      const el = h("textarea.input", { rows: "3", disabled: !can, style: "width:min(640px,100%)", oninput: () => mark(el.value) });
      el.value = (v || []).join("\n");
      const add = h("button.btn.btn-sm", { type: "button", disabled: !can, onclick: async () => {
        const lines = el.value.split("\n").map((x) => x.trim()).filter(Boolean);
        const p = await choosePath({ title: t("Add a data folder"), want: "folder", start: lines[lines.length - 1] || "" });
        if (p && !lines.includes(p)) { el.value = [...lines, p].join("\n"); mark(el.value); }
      } }, icon("plus"), t("Add folder…"));
      return [el, add];
    }
    const el = h("input.input", { value: String(v ?? ""), disabled: !can, type: kind === "int" ? "number" : "text",
                                  style: kind === "int" ? "width:120px" : "width:min(640px,100%)",
                                  oninput: () => {
                                    if (kind !== "int") { mark(el.value); return; }
                                    // an empty or half-typed number is not saved: Number("") is 0, and an emptied
                                    // "reading after a run" was saved as 0 (1.3, B4); the field stays marked
                                    const raw = el.value.trim(), ok = raw !== "" && !el.validity.badInput && Number.isFinite(Number(raw));
                                    el.classList.toggle("invalid", !ok);
                                    if (ok) mark(Number(raw));
                                    else { delete changes[key]; saveBtn.disabled = !Object.keys(changes).length; }
                                  },
                                  placeholder: key === "runs_dir" ? t("empty = {path}", { path: app.state.settings.runs_folder })
                                    : key === "conf_dir" ? t("empty = {path}", { path: "/" }) : "" });
    if (kind !== "int" && kind !== "text") el.classList.add("mono");
    if (kind !== "file" && kind !== "folder") return el;
    const pick = h("button.btn.btn-sm", { type: "button", disabled: !can, onclick: async () => {
      const start = el.value.trim() || (key === "runs_dir" ? app.state.settings.runs_folder : "");
      const p = await choosePath({ title: t(FIELDS.find((f) => f[0] === key)[1]), want: kind, filters: PICK[key] || null, start });
      if (p) { el.value = p; mark(p); }
    } }, icon("folder"), t("Choose…"));
    return [el, pick];
  }

  // the grid, with its explanations, drawn the same way each time (P21: two explanations went after a save)
  function drawGrid() {
    clear(grid);
    for (const [key, label, kind] of FIELDS) {
      grid.append(h("span.label", t(label)), h("div.row.nowrap", control(key, kind)));
      if (can && locked(key)) grid.append(h("span.hint.hint-cell", t("admins only: the service account runs this program")));
      if (key === "runs_dir") grid.append(h("span.hint.hint-cell", t("Every run gets a folder here (configuration, testDAQ log, run.json); users' analysis outputs go to users/<name>/.")));
      if (key === "finish_read_s") grid.append(h("span.hint.hint-cell", t("When a run ends, the live view reads the data it has not read yet for at most this long (0: one more read), then the next run may start. A run's counters it could not finish are marked incomplete; the data files are always complete.")));
      if (key === "simulator_options") grid.append(h("span.hint.hint-cell", t("--short and --missing: share of short and missing waveforms; --fail link:N, fw:N or trigger imitates a failure")));
    }
  }
  drawGrid();
  page.appendChild(h("div.card",
    h("div.card-head", h("h2.card-title", t("Server settings")), h("span.card-sub", t("for everyone who uses this server")), h("span.spacer"),
      can ? saveBtn : chip(t("read-only: operators change these"), "", "lock")),
    h("div.card-body", grid)));

  async function save() {
    try {
      app.state.settings = await put("/api/settings", { changes });
      for (const k of Object.keys(changes)) delete changes[k];
      saveBtn.disabled = true;
      // the page as the server keeps the settings now: its own as taken, and what others saved meanwhile (B17: their
      // messages are left out while this page has changes, and Save did not draw the page again)
      Object.assign(values, app.state.settings.values);
      drawGrid();
      toast(t("Settings saved"), "ok");
    } catch (err) { fail(err); }
  }

  // the page loads again for a theme or a language: unsaved settings are asked about first (P21)
  async function reloadAsked() {
    if (Object.keys(changes).length && !(await confirmDialog(t("Unsaved settings"),
        [t("The server settings changed here have not been saved. Discard them?")], t("Discard")))) return;
    app.reload();
  }

  // ---- this browser ----
  const theme = segmented([["system", t("System")], ["light", t("light")], ["dark", t("dark")]],
                          store("theme") || "system", (v) => {
                            if (v === "system") { document.documentElement.removeAttribute("data-theme"); store("theme", null); }
                            else { document.documentElement.setAttribute("data-theme", v); store("theme", v); }
                            reloadAsked();
                          }, { label: t("theme") });
  const lang = segmented([["en", "English"], ["zh", "中文"]], store("lang") || "en", (v) => { store("lang", v); reloadAsked(); },
                         { label: t("language") });
  page.appendChild(h("div.card",
    h("div.card-head", h("h2.card-title", t("This browser")), h("span.card-sub", t("kept in this browser only"))),
    h("div.card-body", h("div.form-grid",
      h("span.label", t("theme")), h("div", theme),
      h("span.label", t("language")), h("div", lang),
      h("span.label", t("layout")), h("div.row", h("button.btn.btn-sm", { type: "button", onclick: () => { clearLayout(); toast(t("Divider positions back to the defaults"), "ok"); } },
                                                     icon("reset"), t("Reset layout")),
                                      h("span.hint", t("Divider positions back to the defaults")))))));

  // ---- your account ----
  const me = app.me;
  page.appendChild(h("div.card",
    h("div.card-head", h("h2.card-title", t("Your account"))),
    h("div.card-body.row", me.user ? [h("span", t("Signed in as {name}", { name: me.user })), roleChip(me.role)]
                                   : [h("span.text2", t("Not signed in: you can view and use the tools.")),
                                      h("button.btn.btn-sm", { type: "button", onclick: () => window.xiaolabSignIn() }, icon("user"), t("Sign in"))])));
  return {
    update(type) {
      if (type === "settings" && !Object.keys(changes).length) {
        Object.assign(values, app.state.settings.values);
        drawGrid();
      }
    },
    pending: () => Object.keys(changes).length > 0,     // asked about before the tab closes (P21)
  };
}
