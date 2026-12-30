// English and Chinese. Every visible text goes through t(english, values); the Chinese texts are
// in i18n/zh.json, keyed by the English text (the tests check that none is missing).

let lang = "en";
let zh = {};
const missing = new Set();
const ZH_WAIT_MS = 10000;       // zh.json (about 70 kB) not here after this long will not come (a stalled tunnel)

// false: Chinese was chosen but its texts did not come in time or came broken, so the page is in English (2.8, E12:
// without a time limit or error handling the start screen stayed, with no message)
export async function loadLanguage(choice) {
  lang = choice === "zh" ? "zh" : "en";
  if (lang === "zh" && !Object.keys(zh).length) {
    const v = document.body.dataset.version || "";
    const stop = new AbortController();
    const timer = setTimeout(() => stop.abort(), ZH_WAIT_MS);
    try {
      const res = await fetch(`/static/i18n/zh.json?v=${v}`, { credentials: "same-origin", signal: stop.signal });
      if (!res.ok) throw new Error(`${res.status}`);
      zh = await res.json();
    } catch (err) {
      zh = {};
      lang = "en";
    } finally {
      clearTimeout(timer);
    }
  }
  document.documentElement.setAttribute("lang", lang === "zh" ? "zh-CN" : "en");
  return choice !== "zh" || lang === "zh";
}

export function language() { return lang; }

// marks a text in a table, so that the tests find it; t() translates it where it is shown
export const T = (text) => text;

export function t(text, values) {
  let out = text;
  if (lang === "zh") {
    if (Object.prototype.hasOwnProperty.call(zh, text)) out = zh[text];
    else missing.add(text);
  }
  if (values) out = out.replace(/\{(\w+)\}/g, (m, k) => (k in values ? String(values[k]) : m));
  return out;
}

export function missingTexts() { return [...missing].sort(); }
