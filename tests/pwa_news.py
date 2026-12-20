#!/usr/bin/env python3
"""The phone app's "Nytt" (server mode): the bell, its badge and the sheet
(pi/web/app.js, the real file under node, in Norwegian), fed the server's
contract answer (contracts/server/news_answer.json).

 1. the badge counts the open problems and the rows this phone has not
    seen; opening the sheet marks the rows seen (localStorage, per phone),
    the problems stay counted until fixed; a row whose chips change counts
    again and gets the dot at the next open.
 2. the sheet: "Trenger deg" first, red, a "! <box>" chip per box; then by
    day (I dag, I går, the weekday, the date); one row per new thing:
    "Ny episode: «…»", "2 nye episoder", "Ny bok: «…»", "Ny spilleliste
    fra @…", "· strømmes" without chips; chips "✓ Stua" (green), "⋯
    Sverre" (orange), "↓ Stua" for a walked Spotify show (neutral, never
    the green ✓), a bare name when the box cannot say; the legend names
    the marks shown.
 3. a box away: "Har ikke vært på nett siden i går HH:MM".
 4. fetches: once at load (with the phone's tz), not again on a refresh
    within 10 s, at once when the sheet opens; never on a timer of its own.
 5. a tap on a row opens the entry's own sheet in the Library tab; a tap on
    a problem goes where it is fixed.
 6. localStorage that throws: the badge still counts, nothing breaks.
 7. markup: the bell is server-only, in the header next to the battery."""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
WEB = os.path.join(REPO, "pi", "web")
APP = os.path.join(WEB, "app.js")
I18N = os.path.join(WEB, "i18n.js")
sys.path.insert(0, HERE)
from contract_server_files import load  # noqa: E402

NEWS = load("news_answer.json")

HARNESS = r"""
"use strict";
const fs = require("fs");
process.on("unhandledRejection", (e) => { console.error(e); process.exit(3); });
function El(tag) {
  this.tagName = String(tag).toUpperCase(); this.children = []; this.attrs = {};
  this.listeners = {}; this.dataset = {}; this.style = {}; this.hidden = false;
  this.className = ""; this._text = ""; this.value = ""; this._html = "";
  const self = this;
  this.classList = { add(c) { self.className = (self.className + " " + c).trim(); },
                     remove() {}, toggle() {}, contains: (c) => self.className.split(" ").includes(c) };
}
El.prototype.appendChild = function (c) { this.children.push(c); return c; };
El.prototype.append = function (...cs) { this.children.push(...cs); };
El.prototype.prepend = function (...cs) { this.children.unshift(...cs); };
El.prototype.addEventListener = function (ev, fn) {
  (this.listeners[ev] = this.listeners[ev] || []).push(fn);
};
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
El.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
El.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
El.prototype.querySelector = function () { return new El("x"); };
El.prototype.querySelectorAll = function () { return []; };
El.prototype.remove = function () {};
El.prototype.focus = function () {};
El.prototype.click = function () { CLICKED.push(this.attrs.tab || this.tagName); };
El.prototype.scrollIntoView = function () { SCROLLED.push(this.id); };
El.prototype.closest = function () { return null; };
El.prototype.matches = function () { return false; };
Object.defineProperty(El.prototype, "textContent", {
  get() { return this._text + this.children.map((c) => c.textContent || "").join(""); },
  set(v) { this._text = String(v); this.children = []; },
});
Object.defineProperty(El.prototype, "innerHTML", { get() { return this._html; },
  set(v) { this._html = String(v); this.children = []; } });
Object.defineProperty(El.prototype, "firstChild", { get() { return this.children[0] || null; } });
const CLICKED = [], SCROLLED = [];
const byId = {};
const meta = new El("meta");
meta.attrs.content = "server";
global.document = {
  body: new El("body"), hidden: false, documentElement: new El("html"),
  createElement: (t) => new El(t),
  querySelector(sel) {
    if (sel.startsWith("meta")) return meta;
    if (!byId[sel]) {
      byId[sel] = new El("div");
      byId[sel].id = sel.replace(/^#/, "");
      const m = sel.match(/data-tab="(\w+)"/);
      if (m) byId[sel].attrs.tab = m[1];
    }
    return byId[sel];
  },
  querySelectorAll: () => [],
  addEventListener() {},
};
global.window = global;
global.navigator = { language: "nb-NO" };
global.location = { hash: "", pathname: "/", search: "" };
global.history = { replaceState() {} };
const store = { "vibb.lang": "no" };
let THROW = false;
global.localStorage = {
  getItem: (k) => { if (THROW) throw new Error("denied"); return k in store ? store[k] : null; },
  setItem: (k, v) => { if (THROW) throw new Error("denied"); store[k] = String(v); },
  removeItem: (k) => { delete store[k]; },
};
let TIMERS = 0;
global.setTimeout = () => 0;
global.setInterval = () => { TIMERS++; return 0; };
global.clearTimeout = () => {};
global.clearInterval = () => {};
const IN = JSON.parse(process.env.IN);
// the rows' times: today, yesterday, three and ten days ago, local
const mid = new Date(); mid.setHours(0, 0, 0, 0);
const at = (days, h, m) => (mid.getTime() - days * 86400000) / 1000 + h * 3600 + m * 60;
const NEWS = IN.news;
const WHEN = [[0, 7, 12], [0, 6, 40], [1, 18, 2], [3, 12, 0], [10, 9, 30]];
NEWS.rows.forEach((r, i) => { r.at = at(...WHEN[i]); });
NEWS.problems.find((p) => p.kind === "away").since = at(1, 18, 2);
const LIBDOC = { version: 1, sections: [{ id: "s", name: "Alt", entries: NEWS.rows.map((r) => (
  { id: r.entry, name: r.name, target: "https://example.org/" + r.entry + ".xml",
    order: "auto", cache: 3, resume: true })) }] };
const FETCHED = [];
global.fetch = async (path) => {
  FETCHED.push(path);
  const p = path.split("?")[0];
  const o = p === "/boxes" ? { boxes: [{ id: "bx1", name: "Stua", online: true, last_seen: 1 }], pending: [] }
    : p === "/news" ? NEWS
    : p === "/library" ? LIBDOC
    : p === "/ticks" ? { bx1: NEWS.rows.map((r) => r.entry) }
    : {};
  return { ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(o)) };
};
(0, eval)(fs.readFileSync(process.env.I18N, "utf8"));
let src = fs.readFileSync(process.env.APPJS, "utf8");
src += `
;globalThis.__t = { loadNews, openNews, loadBoxes, newsDay, newsWhen, newsBadgeCount,
  get NEWS() { return NEWS; }, set NEWS_AT(v) { NEWS_AT = v; }, closeSheets };`;
(0, eval)(src);
const t = globalThis.__t;
const flush = async () => { for (let i = 0; i < 40; i++) await new Promise((r) => setImmediate(r)); };
const $ = (sel) => document.querySelector(sel);
function walk(el, fn) { fn(el); for (const c of el.children || []) walk(c, fn); }
function sheet() {
  const out = { days: [], rows: [] };
  walk($("#entry-sheet-body"), (el) => {
    if (el.className === "news-day") out.days.push(el.textContent);
    if (/\blib-row\b/.test(el.className)) {
      const row = { cls: el.className, chips: [], title: "", line: "", when: "" };
      walk(el, (c) => {
        if (/^chip\b/.test(c.className)) row.chips.push([c.className, c.textContent]);
        if (c.tagName === "STRONG") row.title = c.textContent;
        if (c.tagName === "SMALL") row.line = c.textContent;
        if (c.className === "when") row.when = c.textContent;
      });
      row.el = el;
      out.rows.push(row);
    }
    if (el.className === "news-foot") out.foot = el.textContent;
  });
  return out;
}
(async () => {
  await flush();
  const out = {};
  const badge = $("#news-badge");
  out.boot = FETCHED.filter((p) => p.startsWith("/news"));
  out.badge0 = [badge.hidden, badge.textContent];
  // 4. a refresh right after: no second fetch
  await t.loadBoxes(); await flush();
  out.afterRefresh = FETCHED.filter((p) => p.startsWith("/news")).length;
  // 1/2. open the sheet
  await t.openNews(); await flush();
  out.afterOpen = FETCHED.filter((p) => p.startsWith("/news")).length;
  out.open = sheet();
  out.open.rows = out.open.rows.map(({ el, ...r }) => r);
  out.badge1 = [badge.hidden, badge.textContent];
  out.seenStored = Object.keys(JSON.parse(store["vibb.news.seen"] || "{}")).length;
  // a chip changes: counted again, dotted at the next open
  $("#entry-sheet").hidden = true;   // closed (no .sheet-wrap in this fake page)
  NEWS.rows[0].boxes[1].state = "have";   // Sverre caught up
  t.NEWS_AT = 0; await t.loadNews(); await flush();
  out.badge2 = [badge.hidden, badge.textContent];
  await t.openNews(); await flush();
  out.dots = sheet().rows.filter((r) => /\bunseen\b/.test(r.cls)).map((r) => r.title);
  // 5. taps
  const rows = sheet().rows;
  CLICKED.length = 0;
  const ep = rows.find((r) => r.title === NEWS.rows[0].name);
  for (const fn of ep.el.listeners.click) await fn({});
  await flush();
  out.tapRow = { clicked: CLICKED.slice(), sheet: $("#entry-sheet-body").textContent.slice(0, 60) };
  await t.openNews(); await flush();
  CLICKED.length = 0; SCROLLED.length = 0;
  const st = sheet().rows.find((r) => r.title === "Storytel");
  for (const fn of st.el.listeners.click) await fn({});
  out.tapStory = { clicked: CLICKED.slice(), scrolled: SCROLLED.slice() };
  // labels
  out.days = [t.newsDay(at(0, 9, 0), new Date()), t.newsDay(at(1, 9, 0), new Date()),
              t.newsDay(at(10, 9, 0), new Date())];
  out.when = t.newsWhen(at(1, 18, 2), new Date());
  // 6. storage that throws
  THROW = true;
  t.NEWS_AT = 0; await t.loadNews(); await flush();
  out.throwing = [badge.hidden, badge.textContent];
  THROW = false;
  console.log(JSON.stringify(out));
})();
"""


def run(data, tz="Europe/Oslo"):
    try:
        r = subprocess.run(["node", "-e", HARNESS], capture_output=True, text=True,
                           timeout=60, env=dict(os.environ, APPJS=APP, I18N=I18N,
                                                IN=json.dumps(data), TZ=tz))
    except FileNotFoundError:
        return None
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


out = run({"news": NEWS})
if out is None:
    print("1-6. SKIPPED - node not installed here (the app runs on the parent's phone)")
else:
    rows = NEWS["rows"]
    n_prob, n_rows = len(NEWS["problems"]), len(rows)
    # 1
    assert out["badge0"] == [False, str(n_prob + n_rows)], out["badge0"]
    assert out["badge1"] == [False, str(n_prob)], \
        ("opened: the rows are seen, the problems count until fixed", out["badge1"])
    assert out["seenStored"] == n_rows
    assert out["badge2"] == [False, str(n_prob + 1)], out["badge2"]
    assert out["dots"] == [rows[0]["name"]], out["dots"]
    print("1. the badge: problems + rows not seen on this phone; the changed "
          "row counts again and is dotted OK")
    # 2
    o = out["open"]
    assert o["days"][:3] == ["Trenger deg", "I dag", "I går"], o["days"]
    assert len(o["days"]) == 5 and o["days"][3] not in ("I dag", "I går"), o["days"]
    assert re.fullmatch(r"\d{1,2}\. \w+", o["days"][4]), o["days"][4]
    trouble = [r for r in o["rows"] if "trouble" in r["cls"]]
    assert len(trouble) == n_prob
    assert trouble[0]["title"] == "Coco" and \
        trouble[0]["line"] == "Boksen får den ikke — nedlastingen er satt på vent"
    assert all(c[0] == "chip bad" and c[1].startswith("! ") for r in trouble
               for c in r["chips"]), trouble
    assert trouble[2]["line"] == "Serverens Storytel-innlogging ble avvist"
    news = [r for r in o["rows"] if "trouble" not in r["cls"]]
    lines = {r["title"]: r for r in news}
    ep, show, book, pl, stream = (lines[r["name"]] for r in rows)
    assert ep["line"] == "Ny episode: «Nissen som mistet skjegget»"
    assert ep["chips"] == [["chip ok", "✓ Stua"], ["chip wait", "⋯ Sverre"]], ep["chips"]
    assert re.fullmatch(r"\d\d:\d\d", ep["when"]), ep["when"]
    assert show["line"] == "2 nye episoder"
    assert show["chips"] == [["chip walked", "↓ Stua"], ["chip", "Sverre"]], \
        ("a walked show is never the green ✓", show["chips"])
    assert book["line"] == "Ny bok: «Kaptein Sabeltann og skatten i Kjuttaviga»"
    assert pl["line"] == "Ny spilleliste fra @pappa" and pl["chips"] == [["chip ok", "✓ Stua"]]
    assert stream["line"] == "Ny episode · strømmes" and stream["chips"] == []
    assert all("unseen" in r["cls"] for r in news), "first open: everything is new"
    foot = o["foot"]
    for bit in ("✓ lastet ned", "⋯ venter på boksen", "↓ boksen har gått gjennom den",
                "bare navnet", "! trenger deg", "Punktet"):
        assert bit in foot, (bit, foot)
    print("2. Trenger deg first, then by day; one row per thing, the chips, "
          "↓ never ✓, the legend OK")
    # 3
    away = trouble[1]
    assert away["title"] == "Hytta" and away["line"].startswith(
        "Har ikke vært på nett siden i går 18:02"), away
    assert out["days"][:2] == ["I dag", "I går"]
    assert out["when"] == "i går 18:02", out["when"]
    print("3. a box away: since when, in words OK")
    # 4
    assert len(out["boot"]) == 1 and out["boot"][0] in ("/news?tz=60", "/news?tz=120"), out["boot"]
    assert out["afterRefresh"] == 1, "a refresh within 10 s asks nothing more"
    assert out["afterOpen"] == 2, "opening the sheet asks at once"
    js = open(APP, encoding="utf-8").read()
    for m in re.finditer(r"setInterval\(([^;]*)", js):
        assert "News" not in m.group(1) and "news" not in m.group(1), m.group(0)
    print("4. fetched at load, on a refresh, on open; no timer of its own OK")
    # 5
    assert out["tapRow"]["clicked"] == ["library"], out["tapRow"]
    assert out["tapRow"]["sheet"].startswith(rows[0]["name"]), out["tapRow"]
    assert out["tapStory"] == {"clicked": ["settings"], "scrolled": ["storytel-card"]}, \
        out["tapStory"]
    print("5. a row opens the entry's sheet in the library; a problem goes to "
          "where it is fixed OK")
    # 6
    assert out["throwing"] == [False, str(n_prob + n_rows)], out["throwing"]
    print("6. localStorage that throws: everything counts as new, nothing breaks OK")

# 7
html = open(os.path.join(WEB, "index.html"), encoding="utf-8").read()
hdr = html[html.index("<header>"):html.index("</header>")]
bell = re.search(r'<button [^>]*id="btn-news"[^>]*>', hdr)
assert bell and "data-server-only" in bell.group(0) and 'title="News"' in bell.group(0)
assert hdr.index('id="battery"') < hdr.index('id="btn-news"')
assert '<span id="news-badge" class="badge" hidden></span>' in hdr
print("7. the bell: server-only, in the header after the battery OK")
print("pwa_news: OK")
