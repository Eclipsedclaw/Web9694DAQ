// A channel picker (as Vx27webDAQ's, for the 8 channels of an AD9694 card): one button per channel to show or hide
// its plot. Quick choices: every channel, the channels read out, none. Channels that are not read out are drawn
// faint (they can still be chosen: the plot then says so).
import { t } from "./i18n.js";
import { clear, h, setText } from "./ui.js";

// [0,1,2,3,7] -> "0–3, 7"
export function rangesText(list) {
  const s = [...list].sort((a, b) => a - b), out = [];
  for (let i = 0; i < s.length;) {
    let j = i;
    while (j + 1 < s.length && s[j + 1] === s[j] + 1) j++;
    out.push(j > i ? `${s[i]}–${s[j]}` : `${s[i]}`);
    i = j + 1;
  }
  return out.join(", ");
}

// the channels a board shows before anyone chose: all of them (8 plots fit)
export function defaultChannels(n) {
  return Array.from({ length: n }, (_, c) => c);
}

// onChange(list): called after every change, with the chosen channels in order
export function channelPicker({ onChange, label }) {
  let n = 0, enabled = null, chosen = new Set();
  const count = h("span.text2.small.num");
  const presets = h("div.row.wrap.chan-presets");
  const grid = h("div.chan-grid", { role: "group", "aria-label": label || t("Channels") });
  const el = h("div.chan-pick", h("div.row.wrap", count, h("span.spacer"), presets), grid);

  function emit() { show(); onChange([...chosen].sort((a, b) => a - b)); }

  function choose(list) {
    chosen = new Set(list.filter((c) => c >= 0 && c < n));
    emit();
  }

  function flip(c) {
    if (chosen.has(c)) chosen.delete(c); else chosen.add(c);
    emit();
  }

  function show() {
    setText(count, t("{k} of {n} shown · click a channel to show or hide it", { k: chosen.size, n }));
    for (const b of grid.children) {
      const on = chosen.has(Number(b.dataset.ch));
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    }
  }

  function build() {
    const btn = (text, title, list) => h("button.btn.btn-sm", { type: "button", title, onclick: () => choose(list()) }, text);
    clear(presets,
      btn(t("All"), t("Every channel of the board"), () => defaultChannels(n)),
      btn(t("Read out"), t("The channels that are read out"),
          () => defaultChannels(n).filter((c) => !enabled || enabled[c])),
      btn(t("None"), t("Hide every channel"), () => []));
    clear(grid, Array.from({ length: n }, (_, c) => {
      const off = enabled && !enabled[c];
      const b = h("button.chan", { type: "button", onclick: () => flip(c), title: off ? t("ch{c}: not read out", { c }) : `ch${c}` },
                  String(c));
      b.dataset.ch = String(c);
      if (off) b.classList.add("dim");
      return b;
    }));
    grid.style.setProperty("--cols", n);
    show();
  }

  return {
    el,
    // n channels; enabledList: per channel whether it is read out (or null); selected: the chosen ones
    set({ channels, enabledList = null, selected = [] }) {
      const same = channels === n && JSON.stringify(enabledList) === JSON.stringify(enabled);
      n = channels;
      enabled = enabledList;
      chosen = new Set(selected.filter((c) => c >= 0 && c < n));
      // the same channels, read out the same: the buttons stay, only their state is set (E5: the wave panel sets the
      // picker at every live view, and buttons made anew each second lost clicks and the keyboard's place)
      if (same && grid.children.length === n) show(); else build();
    },
    selected: () => [...chosen].sort((a, b) => a - b),
  };
}
