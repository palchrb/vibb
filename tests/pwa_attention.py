#!/usr/bin/env python3
"""AM-185: quiet status lines in the server's phone app (vibb-launcher's
rule: say nothing when all is well; one short orange line when something
needs the parent), and a linked box's own Storytel card.

app (the real app.js under node, fed contracts/server/boxes_answer.json)
 1. all well = no line at all;
 2. a line each for: the server's Storytel login refused (`refused` on
    GET /storytel/status), a pending box, a box whose report says
    Storytel `refused`, a box under 1 GB free - the box named, the state in
    a few words; at most one line per box. A box not seen for over 7 days
    gets no line at all, not even for what its last report said (away is
    normal - the owner, 2026-12-21 - and that report is old news);
 3. the lines are drawn under the picker and tap through to Settings (the
    box's sheet, the Boxes card or the Storytel card);
 4. the box's own page, linked (`managed`): the Storytel card says the
    login is on the server and has no form; unlinked, the form is back;
    at boot GET /system's `server_linked` is enough to get there (the
    library tab need not have been opened).
markup
 5. #attention sits right under #box-picker, server-only, hidden at first;
    the lines are orange (--hilite).
the contract
 6. every box field the lines read is in GET /boxes (boxes_answer.json),
    except those the server does not send yet (listed here, and absent
    from the file, so adding one to the server and the file fails this
    until the list is updated)."""
import json
import os
import re
import subprocess
import time
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
WEB = os.path.join(REPO, "pi", "web")
APP = os.path.join(WEB, "app.js")
sys.path.insert(0, HERE)
from contract_server_files import load  # noqa: E402

BOXES = load("boxes_answer.json")
NOT_SENT_YET = set()   # every field the lines read is on GET /boxes

HARNESS = r"""
"use strict";
const fs = require("fs");
process.on("unhandledRejection", () => {});
const MODE = process.env.MODE;
function El(tag) {
  this.tagName = String(tag).toUpperCase(); this.children = []; this.attrs = {};
  this.listeners = {}; this.dataset = {}; this.style = {}; this.hidden = false;
  this.className = ""; this._text = ""; this.value = "";
  const self = this;
  this.classList = { add(c) { self.className = (self.className + " " + c).trim(); },
                     remove() {}, toggle() {}, contains: () => false };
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
Object.defineProperty(El.prototype, "innerHTML", { get() { return ""; }, set() { this.children = []; } });
Object.defineProperty(El.prototype, "firstChild", { get() { return this.children[0] || null; } });
const CLICKED = [], SCROLLED = [];
const byId = {};
const meta = new El("meta");
meta.attrs.content = MODE === "server" ? "server" : "";
global.document = {
  body: new El("body"), hidden: false,
  createElement: (t) => new El(t),
  querySelector(sel) {
    if (sel.startsWith("meta")) return MODE === "box" ? null : meta;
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
global.navigator = {};
global.location = { hash: "", pathname: "/", search: "" };
global.history = { replaceState() {} };
const store = {};
global.localStorage = {
  getItem: (k) => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); },
  removeItem: (k) => { delete store[k]; },
};
global.setTimeout = () => 0;
global.setInterval = () => 0;
global.clearTimeout = () => {};
global.clearInterval = () => {};
const IN = JSON.parse(process.env.IN);
global.fetch = async (path) => {
  const p = path.split("?")[0];
  const o = p === "/boxes" ? IN.boxes_answer
    : p === "/storytel/status" ? { configured: true, queued: 0, sync: true }
    : p === "/system" ? { server_linked: !!IN.linked }
    : p === "/library" ? Object.assign({ version: 1, sections: [] }, IN.linked
      ? { managed: { by: "server", pwa: "https://vibb.example.org/", last_ok: 1 } } : {})
    : {};
  return { ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(o)) };
};
let src = fs.readFileSync(process.env.APPJS, "utf8");
src += `
;globalThis.__t = { attentionLines, renderAttention, showManaged, loadStorytelStatus,
  set(b, p, s) { BOXES = b; PENDING = p; SERVER_STORYTEL = s; } };`;
(0, eval)(src);
const t = globalThis.__t;
const flush = async () => { for (let i = 0; i < 30; i++) await new Promise((r) => setImmediate(r)); };
const $ = (sel) => document.querySelector(sel);
(async () => {
  await flush();
  const out = {};
  if (MODE === "server") {
    out.cases = IN.cases.map((c) => t.attentionLines(c.boxes, c.pending, c.story, IN.now)
      .map((l) => l.text));
    const c = IN.cases[IN.draw];
    t.set(c.boxes, c.pending, c.story);
    t.renderAttention();
    const wrap = $("#attention");
    out.drawn = { hidden: wrap.hidden, lines: wrap.children.map((b) => [b.tagName, b.textContent]) };
    out.go = [];
    for (const b of wrap.children) {
      CLICKED.length = 0; SCROLLED.length = 0;
      const sheet = $("#entry-sheet-body"); sheet.textContent = "";
      for (const fn of b.listeners.click || []) fn({});
      out.go.push({ clicked: CLICKED.slice(), scrolled: SCROLLED.slice(),
                    sheet: sheet.textContent.slice(0, 40) });
    }
    t.set([], [], null); t.renderAttention();
    out.emptyHidden = $("#attention").hidden;
  } else if (IN.linked) {
    // nothing but the boot: GET /system says linked, GET /library says how
    out.boot = [$("#storytel-form").hidden, $("#storytel-current").textContent];
  } else {
    await t.loadStorytelStatus();
    out.before = [$("#storytel-form").hidden, $("#storytel-current").textContent];
    t.showManaged({ by: "server", pwa: "https://vibb.example.org/" });
    await t.loadStorytelStatus();
    out.managed = [$("#storytel-form").hidden, $("#storytel-more").hidden,
                   $("#btn-storytel-logout").hidden, $("#storytel-current").textContent];
    t.showManaged(null);
    await flush();
    out.after = [$("#storytel-form").hidden, $("#storytel-more").hidden,
                 $("#storytel-current").textContent];
  }
  console.log(JSON.stringify(out));
})();
"""


def run(mode, data):
    try:
        r = subprocess.run(["node", "-e", HARNESS], capture_output=True, text=True,
                           timeout=60, env=dict(os.environ, APPJS=APP, MODE=mode,
                                                IN=json.dumps(data)))
    except FileNotFoundError:
        return None
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


NOW = int(time.time())   # renderAttention reads the clock itself
DAY = 86400
GB = 10 ** 9


def box(**kw):
    """A box as GET /boxes gives it (the contract's), all well, changed by kw."""
    b = dict(BOXES["boxes"][0], online=True, last_seen=NOW - 30,
             disk={"free": 5 * GB, "total": 31 * GB})
    b.update(kw)
    return b


OK_STORY = {"configured": True, "queued": 0, "sync": True}
cases = [
    # 1. all well: nothing
    {"boxes": [box(name="stua"), box(id="b2", name="hytta", online=False,
                                     last_seen=NOW - 6 * DAY)],
     "pending": [], "story": OK_STORY},
    # 2. the contract's own answer, as it is: a pending box, under 1 GB free
    {"boxes": BOXES["boxes"], "pending": BOXES["pending"], "story": OK_STORY},
    # 3. everything at once, one line per box
    {"boxes": [box(name="stua", online=False, last_seen=NOW - 9 * DAY,
                   disk={"free": 1, "total": 2}),
               box(id="b2", name="hytta", storytel="refused",
                   disk={"free": 1, "total": 2}),
               box(id="b3", name="kjøkken", disk={"free": GB - 1, "total": 2 * GB}),
               box(id="b4", name="bil", disk=None, battery=None, last_seen=None,
                   online=False)],
     "pending": [{"pair_id": "p1", "name": "barnerommet", "host": "", "asked_at": NOW}],
     "story": dict(OK_STORY, refused=True)},
]
srv = run("server", {"cases": cases, "now": NOW, "draw": 2,
                     "boxes_answer": BOXES})
if srv is None:
    print("1-4. SKIPPED - node not installed here (the app runs on the parent's phone)")
else:
    # 1
    assert srv["cases"][0] == [], srv["cases"][0]
    assert srv["emptyHidden"] is True
    print("1. all well: no line OK")
    # 2
    assert srv["cases"][1] == ["hytta: waiting for approval",
                               "stua: under 1 GB free"], srv["cases"][1]
    assert srv["cases"][2] == [
        "Server: Storytel login refused",
        "barnerommet: waiting for approval",
        "hytta: Storytel login refused",
        "kjøkken: under 1 GB free",
    ], srv["cases"][2]
    for line in srv["cases"][2]:
        assert len(line) <= 40, f"not a short line: {line!r}"
    print("2. a short line per thing to fix, the box named, one per box OK")
    # 3
    d = srv["drawn"]
    assert d["hidden"] is False and [x[0] for x in d["lines"]] == ["BUTTON"] * 4, d
    assert [x[1] for x in d["lines"]] == srv["cases"][2]
    go = srv["go"]
    assert all(g["clicked"] == ["settings"] for g in go), go
    assert go[0]["scrolled"] == ["storytel-card"] and go[1]["scrolled"] == ["boxes-card"], go
    assert go[2]["sheet"].startswith("hytta") \
        and go[3]["sheet"].startswith("kjøkken"), go
    print("3. drawn as buttons; a tap opens Settings at the box, Boxes or Storytel OK")

    # 4
    own = run("box", {"boxes_answer": BOXES})
    assert own["before"] == [False, "Connected"], own["before"]
    assert own["managed"] == [True, True, True, "The login is kept on the server"], own
    assert own["after"] == [False, False, "Connected"], own["after"]
    linked = run("box", {"boxes_answer": BOXES, "linked": True})
    assert linked["boot"] == [True, "The login is kept on the server"], linked
    print("4. a linked box's own page: the login is on the server, no form OK")

# 5
html = open(os.path.join(WEB, "index.html"), encoding="utf-8").read()
css = open(os.path.join(WEB, "style.css"), encoding="utf-8").read()
js = open(APP, encoding="utf-8").read()
pick = html.index('<div id="box-picker"')
att = html.index('<div id="attention" class="attention" data-server-only hidden></div>')
assert pick < att < html.index('<section id="tab-player">'), "under the picker, above the tabs"
assert '<div class="card" id="storytel-card">' in html
assert re.search(r"\.attention button \{[^}]*color: var\(--hilite\)", css)
fn = js[js.index("function renderBoxes() {"):]
assert "renderAttention();" in fn[:fn.index("\n}\n")]
print("5. under the picker, server-only, orange OK")

# 6
lines_fn = js[js.index("function attentionLines("):]
lines_fn = lines_fn[:lines_fn.index("\n}\n")]
read_b = set(re.findall(r"\bb\.(\w+)", lines_fn))
read_p = set(re.findall(r"\bp\.(\w+)", lines_fn))
fx_b, fx_p = set(BOXES["boxes"][0]), set(BOXES["pending"][0])
assert read_b - NOT_SENT_YET <= fx_b, read_b - fx_b
assert read_p <= fx_p, read_p - fx_p
assert NOT_SENT_YET <= read_b and not NOT_SENT_YET & fx_b, \
    "the server sends it now: drop it from NOT_SENT_YET"
print(f"6. the lines read GET /boxes' own fields (not sent yet: "
      f"{', '.join(sorted(NOT_SENT_YET))}) OK")
print("pwa_attention: OK")
