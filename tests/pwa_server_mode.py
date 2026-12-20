#!/usr/bin/env python3
"""AM-181: the phone app's server mode, and a linked box's read-only library.

The same pi/web files are the box's own page and the vibb server's phone
app; the server injects <meta name="vibb-mode" content="server"> into
index.html (docs/PLAN-server.md, "Server PWA"). Pins:

box mode (no meta) — exactly as before
 1. the box's page asks what it always asked at load (/status, /system,
    /volume), with the token, and nothing of the server's; the library
    is GET/PUT /library and GET /library/status, no ?box; covers are the
    box's files as before. No `managed` in GET /library = nothing changes.
 2. a linked box (`managed` in GET /library, or a 409 managed-by-server)
    is read-only: the banner, the server app's address (http(s) only),
    no add button but the upload one, and the refused write says the
    banner's words.
server mode (the meta)
 3. no box-only route is ever asked and no token is sent; GET /boxes
    picks the box (this phone's choice, else the first) and the library
    comes with GET /ticks and /library/status?box=; the player card is
    the chosen box's GET /boxes/<id>/live (phase 4b, the server's route).
 4. an entry the chosen box does not have says "Not on <box>"; covers
    named cover:<sha> are /artwork?path=cover:<sha>&v=1; a new entry is
    PUT /library?box=<id>; a box's switch is POST /boxes/<id>/ticks; the
    own-files pane lists /media?box=<id> (no delete there); the box's page is
    http://<host>:3679/ and nothing else.
 5. /#link=<pair_id>.<S>: the fragment is wiped at once, the approval
    sheet names the waiting box, Approve is POST /link {pair_id, s}; and
    the box that was not there before becomes the chosen one.
markup and style
 6. every box-only part is marked, the server's parts are hidden without
    the meta, the picker sits above every tab, the sheets are not
    <dialog>, and unlinking asks inside the page (no confirm()).
"""
import json
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(REPO, "pi", "web")
APP = os.path.join(WEB, "app.js")
read = lambda n: open(os.path.join(WEB, n), encoding="utf-8").read()  # noqa: E731

HARNESS = r"""
"use strict";
const fs = require("fs");
process.on("unhandledRejection", () => {});
const MODE = process.env.MODE;

/* --- a small DOM: enough elements to build sheets and press buttons ---- */
function El(tag) {
  this.tagName = String(tag).toUpperCase(); this.children = []; this.attrs = {};
  this.listeners = {}; this.dataset = {}; this.style = {}; this.hidden = false;
  this.className = ""; this._text = ""; this._html = ""; this.value = "";
  this.disabled = false; this.checked = false;
  const self = this;
  this.classList = {
    add(c) { self.className = (self.className + " " + c).trim(); },
    remove() {}, toggle() {}, contains: () => false,
  };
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
El.prototype.click = function () {};
El.prototype.matches = function () { return false; };
El.prototype.closest = function () { return null; };
Object.defineProperty(El.prototype, "textContent", {
  get() { return this._text + this.children.map((c) => c.textContent || "").join(""); },
  set(v) { this._text = String(v); this.children = []; },
});
Object.defineProperty(El.prototype, "innerHTML", {
  get() { return this._html; }, set(v) { this._html = String(v); this.children = []; },
});
Object.defineProperty(El.prototype, "firstChild", { get() { return this.children[0] || null; } });
const byId = {};
byId['#add-sheet [data-pane="own"]'] = Object.assign(new El("div"), { hidden: true });
byId["#tab-settings"] = Object.assign(new El("section"), { hidden: true });   // as the page opens
const meta = new El("meta");
meta.attrs.content = MODE === "server" ? "server" : "";
global.document = {
  body: new El("body"), hidden: false,
  createElement: (t) => new El(t),
  querySelector(sel) {
    if (sel.startsWith("meta")) return MODE === "box" ? null : meta;
    return byId[sel] || (byId[sel] = new El("div"));
  },
  querySelectorAll: () => [],
  addEventListener() {},
};
global.window = global;
global.navigator = {};
const replaced = [];
global.location = { hash: process.env.HASH || "", pathname: "/", search: "" };
global.history = { replaceState(a, b, url) { replaced.push(url); location.hash = ""; } };
global.confirm = () => true;
global.prompt = () => null;
const store = { "vibb.token": "ABCD1234ABCD1234" };
if (process.env.CHOSEN) store["vibb.server.box"] = process.env.CHOSEN;
global.localStorage = {
  getItem: (k) => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); },
  removeItem: (k) => { delete store[k]; },
};
global.setTimeout = () => 0;
global.setInterval = () => 0;
global.clearTimeout = () => {};
global.clearInterval = () => {};

/* --- the server (or box) behind it ------------------------------------- */
const NOW = Date.now() / 1000;
let LIB = { version: 1, sections: [{ id: "musikk", name: "Musikk", entries: [
  { id: "a1", name: "Favoritter", target: "https://open.spotify.com/playlist/1",
    order: "auto", cache: -1, resume: true, image: "cover:" + "ab".repeat(32), image_v: 1 },
  { id: "c2", name: "Sabeltann", target: "storytel:series:9", order: "auto",
    cache: -1, resume: true }] }] };
if (process.env.MANAGED) LIB.managed = JSON.parse(process.env.MANAGED);
let BOXES = [
  { id: "bx1", name: "Stua", host: "stua.local", online: true, last_seen: NOW,
    battery: { pct: 84, charging: false } },
  { id: "bx2", name: "Hytta", host: "hytta.local", online: false, last_seen: NOW - 7200 }];
const PENDING = [{ pair_id: "p7k2", name: "Barnerommet", host: "barnerommet.local",
                   asked_at: NOW - 60 }];
const calls = [];
global.fetch = async (path, opts = {}) => {
  const method = opts.method || "GET";
  const body = opts.body ? JSON.parse(opts.body) : undefined;
  calls.push({ path, method, body, token: (opts.headers || {})["X-Vibb-Token"] || "" });
  const ok = (o) => ({ ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(o)) });
  const p = path.split("?")[0];
  if (method === "PUT" && p === "/library" && process.env.REFUSE) {
    return { ok: false, status: 409, statusText: "Conflict",
             json: async () => ({ error: "managed-by-server", pwa: "https://vibb.example.org/" }) };
  }
  if (p === "/library" && method === "PUT") { LIB = body; return ok(LIB); }
  if (p === "/library" && process.env.REFUSE) {   // linked since the page loaded
    return ok(Object.assign({}, LIB, { managed: { by: "server", pwa: "https://vibb.example.org/" } }));
  }
  if (p === "/library") return ok(LIB);
  if (p === "/boxes") return ok({ boxes: BOXES, pending: PENDING });
  if (p === "/ticks") return ok({ bx1: ["a1"], bx2: ["a1", "c2"] });
  if (p === "/library/status") return ok({ entries: { a1: { unit: "songs", have: 3, want: 3, state: "done" } }, as_of: NOW - 60 });
  if (p === "/link") {
    BOXES = BOXES.concat([{ id: "bx3", name: "Barnerommet", host: "barnerommet.local", online: true }]);
    return ok({ ok: true });
  }
  if (p === "/media") return ok({ collections: [{ collection: "Ronja", path: "/m/Ronja", files: 18, bytes: 4e8 }] });
  return ok({});
};

let src = fs.readFileSync(process.env.APPJS, "utf8");
src += `
;globalThis.__t = { SERVER, artSrc, linkFromHash, boxUrl, offBox, paintMeta,
  saveLibrary, setTick, loadMedia, loadLibrary, openApproval, api, showManaged,
  get BOX() { return BOX; }, get MANAGED() { return MANAGED; },
  get LINK_OFFER() { return LINK_OFFER; } };`;
(0, eval)(src);
const t = globalThis.__t;
const flush = async () => { for (let i = 0; i < 30; i++) await new Promise((r) => setImmediate(r)); };
function find(el, pred) {
  if (pred(el)) return el;
  for (const c of el.children || []) { const f = find(c, pred); if (f) return f; }
  return null;
}
const press = async (el) => { for (const fn of el.listeners.click || []) await fn({}); await flush(); };

(async () => {
  await flush();
  const out = { SERVER: t.SERVER, bodyClass: document.body.className, replaced };
  out.boot = calls.map((c) => c.method + " " + c.path);
  out.tokens = [...new Set(calls.map((c) => c.token))];
  out.cover = t.artSrc("cover:" + "ab".repeat(32), 1);
  out.coverNoV = t.artSrc("cover:" + "cd".repeat(32));
  out.file = t.artSrc("/var/cache/vibb/a.jpg", 5);
  out.url = t.artSrc("https://x.org/a.jpg", 5);
  out.BOX = t.BOX && t.BOX.id;
  out.chosenStored = store["vibb.server.box"] || null;
  await t.loadLibrary().catch(() => {});   // what opening the library tab does
  await flush();
  out.libCalls = calls.slice(out.boot.length).map((c) => c.method + " " + c.path);
  const meta = { textContent: "", classList: { remove() {}, toggle() {} }, appendChild() {} };
  const e1 = LIB.sections[0].entries[0], e2 = LIB.sections[0].entries[1];
  t.paintMeta(meta, e2); out.metaOff = meta.textContent;
  t.paintMeta(meta, e1); out.metaOn = meta.textContent;
  out.off = [t.offBox(e1), t.offBox(e2)];
  calls.length = 0;
  try {
    await t.saveLibrary((lib) => lib.sections[0].entries.push(
      { name: "Ny", target: "https://open.spotify.com/album/2" }));
    out.save = "ok";
  } catch (e) { out.save = e.message; out.saveCode = e.code; }
  await flush();
  out.saveCalls = calls.map((c) => c.method + " " + c.path);
  out.MANAGED = t.MANAGED;
  calls.length = 0;
  if (t.SERVER) {
    const cb = { checked: true, disabled: false };
    await t.setTick(BOXES[1], e1, cb);
    out.tick = calls.filter((c) => c.method === "POST").map((c) => [c.path, c.body]);
    calls.length = 0;
    await t.loadMedia();
    out.media = calls.map((c) => c.path);
    out.mediaRow = document.querySelector("#media-list").textContent;
    out.hosts = [t.boxUrl({ host: "stua.local" }), t.boxUrl({ host: "evil.org/x?" }),
                 t.boxUrl({ host: "" }), t.boxUrl(null)];
    out.hash = [t.linkFromHash("#link=p7k2.K7Q2M9XW"), t.linkFromHash("#link=p7k2"),
                t.linkFromHash("#t=ABCD"), t.linkFromHash("#link=a%2Eb.c-d")];
    out.offer = t.LINK_OFFER;
    const sheet = document.querySelector("#entry-sheet-body");
    out.sheetText = sheet.textContent;
    const yes = find(sheet, (el) => el.tagName === "BUTTON" && el._text === "Approve");
    out.hasApprove = !!yes;
    if (yes) {
      calls.length = 0;
      await press(yes);
      out.link = calls.filter((c) => c.method === "POST").map((c) => [c.path, c.body]);
      out.afterLink = t.BOX && t.BOX.id;
    }
  } else {
    out.managedHidden = [document.querySelector("#lib-managed").hidden, document.querySelector("#btn-add-open").hidden,
                         document.querySelector("#btn-own-open").hidden, document.querySelector("#lib-managed-link").hidden,
                         document.querySelector("#lib-managed-link").href || ""];
  }
  console.log(JSON.stringify(out));
})();
"""


def run(mode, **env):
    try:
        r = subprocess.run(["node", "-e", HARNESS], capture_output=True, text=True, timeout=60,
                           env=dict(os.environ, APPJS=APP, MODE=mode, **env))
    except FileNotFoundError:
        return None
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


box = run("box")
if box is None:
    print("1-5. SKIPPED — node not installed on this box (the app runs on the "
          "parent's phone, not the Pi)")
else:
    # 1. box mode: as before
    assert box["SERVER"] is False and "server-mode" not in box["bodyClass"], box
    assert box["boot"] == ["GET /status", "GET /system", "GET /volume"], box["boot"]
    assert box["tokens"] == ["ABCD1234ABCD1234"], "the box's page still sends its token"
    assert box["file"] == "/artwork?path=%2Fvar%2Fcache%2Fvibb%2Fa.jpg&v=5" and box["url"] is None
    assert box["off"] == [False, False] and not box["metaOff"].startswith("Not on"), box
    assert box["libCalls"] == ["GET /library", "GET /library/status"], box["libCalls"]
    assert box["saveCalls"] == ["GET /library", "PUT /library"], box["saveCalls"]
    assert box["MANAGED"] is None and box["managedHidden"][:3] == [True, False, True], \
        "no `managed`: banner hidden, Add shown, the upload-only button hidden"
    assert box["replaced"] == [], "no fragment, nothing rewritten"
    print("1. no meta: the box's page asks, sends and draws what it did before OK")

    # 2. a linked box: read-only
    m = run("box", MANAGED=json.dumps({"by": "server", "pwa": "https://vibb.example.org/",
                                        "last_ok": 1700000000}))
    assert m["MANAGED"]["pwa"] == "https://vibb.example.org/", m
    assert m["managedHidden"] == [False, True, False, False, "https://vibb.example.org/"], \
        m["managedHidden"]
    bad = run("box", MANAGED=json.dumps({"by": "server", "pwa": "javascript:alert(1)"}))
    assert bad["managedHidden"][3] is True and bad["managedHidden"][4] == "", \
        "only an http(s) address becomes the link"
    refused = run("box", REFUSE="1")
    assert refused["save"] == "The library is managed by the server", refused
    assert refused["saveCode"] == "managed-by-server"
    assert refused["MANAGED"] == {"by": "server", "pwa": "https://vibb.example.org/"}
    assert refused["managedHidden"][:3] == [False, True, False], refused["managedHidden"]
    print("2. a linked box: banner, link, no adding — and a 409 says the same OK")

    # 3. server mode: the server's routes only, no token
    srv = run("server")
    assert srv["SERVER"] is True and "server-mode" in srv["bodyClass"], srv
    assert srv["boot"][0] == "GET /boxes", srv["boot"]
    news = [c for c in srv["boot"] if c.startswith("GET /news?tz=")]
    assert len(news) == 1, "Nytt: asked once at load, with the phone's tz"
    assert set(srv["boot"]) - set(news) == {
        "GET /boxes", "GET /library", "GET /ticks",
        "GET /library/status?box=bx1",
        "GET /storytel/status",               # AM-185
        "GET /boxes/bx1/live"}, srv["boot"]   # phase 4b
    assert srv["boot"].count("GET /boxes/bx1/live") == 1, "one poll, memoized"
    assert srv["tokens"] == [""], "the server gets no box token"
    assert srv["BOX"] == "bx1" and srv["chosenStored"] is None, "the first box, nothing stored"
    srv2 = run("server", CHOSEN="bx2")
    assert srv2["BOX"] == "bx2" and "GET /library/status?box=bx2" in srv2["boot"], srv2
    gone = run("server", CHOSEN="bx9")
    assert gone["BOX"] == "bx1", "a remembered box that is gone falls back to the first"
    print("3. server mode: /boxes, /library, /ticks, /library/status?box=, /news — nothing else OK")

    # 4. rows, covers, writes
    assert srv["off"] == [False, True] and srv["metaOff"] == "Not on Stua · Storytel", srv
    assert srv["metaOn"].startswith("Spotify"), srv["metaOn"]
    assert srv2["off"] == [False, False], "Hytta has both"
    assert srv["cover"] == "/artwork?path=cover:" + "ab" * 32 + "&v=1", srv["cover"]
    assert srv["coverNoV"].endswith("&v=1"), "a content-named cover is immutable, always"
    assert srv["saveCalls"] == ["GET /library", "PUT /library?box=bx1"], srv["saveCalls"]
    assert srv["tick"] == [["/boxes/bx2/ticks", {"add": ["a1"]}]], srv["tick"]
    assert srv["media"] == ["/media?box=bx1"], srv["media"]
    assert "Add to library" in srv["mediaRow"] and "Delete" not in srv["mediaRow"], \
        "the box's report lists its collections; deleting is the box's own page's"
    assert srv["hosts"] == ["http://stua.local:3679/", "", "", ""], srv["hosts"]
    print("4. not-on-box rows, cover:<sha>, PUT ?box=, ticks, /media?box=, the box's page OK")

    # 5. the box's QR code
    assert srv["hash"] == [{"pair_id": "p7k2", "s": "K7Q2M9XW"}, None, None,
                           {"pair_id": "a", "s": "b.c-d"}], srv["hash"]
    q = run("server", HASH="#link=p7k2.K7Q2M9XWDTR1B8C4")
    assert q["replaced"] == ["/"], "the secret leaves the address bar at once"
    assert q["hasApprove"] and "Link “Barnerommet”?" in q["sheetText"], q["sheetText"]
    assert "barnerommet.local" in q["sheetText"]
    assert q["link"] == [["/link", {"pair_id": "p7k2", "s": "K7Q2M9XWDTR1B8C4"}]], q["link"]
    assert q["afterLink"] == "bx3", "the newly linked box becomes the chosen one"
    late = run("server", HASH="#link=zzzz.K7Q2M9XWDTR1B8C4")
    assert not late["hasApprove"] and "no longer waiting" in late["sheetText"], late["sheetText"]
    print("5. /#link=: wiped, the waiting box named, Approve posts {pair_id, s} OK")

# 6. markup and style
html, css, js = read("index.html"), read("style.css"), read("app.js")
assert 'name="vibb-mode"' not in re.sub(r"<!--.*?-->", "", html, flags=re.S), \
    "the box serves the page without the meta"
assert html.count("<head>\n") == 1, "where the server injects the meta"
settings = html[html.index('<section id="tab-settings"'):]
settings = settings[:settings.index("\n</section>")]
cards = re.findall(r'<div class="card"([^>]*)>\s*<h2[^>]*>([^<]+)</h2>', settings)
shown = [h for attrs, h in cards if "data-box-only" not in attrs]
# AM-188: Wi-Fi; 4c: the chosen box's settings (shown once they have come)
# and the server's Soloist key
assert shown == ["Språk / Language", "Boxes", "Wi-Fi", "Screen", "Sound",
                 "Power", "Wi-Fi saving", "Spotify", "Spotify (Soloist)",
                 "Storytel"], shown
assert 'id="boxes-card" data-server-only' in settings
for i in ("box-picker", "srv-player", "up-box-link", "boxes-card",
          "srv-wifi-card"):
    assert re.search(rf'id="{i}"[^>]*data-server-only', html), i
assert re.search(r'class="card nowplaying" id="np-card">', html), \
    "phase 4b: the player card is on both pages"
player = html[html.index('<section id="tab-player">'):]
assert player.index('id="srv-player"') < player.index('id="np-card"'), \
    "the box's header above the card"
assert re.search(r'id="queue-card" hidden data-box-only', html), "no queue in 4b"
assert re.search(r'id="storytel-sync"', html) and re.search(
    r'<label class="small" data-box-only><input type="checkbox" id="storytel-sync">', html)
main = html[html.index("<main>"):]
assert main.index('id="box-picker"') < main.index('<section id="tab-player"'), \
    "the picker is above every tab, not inside one"
assert "body.server-mode [data-box-only]" in css \
    and "body:not(.server-mode) [data-server-only]" in css
assert "<dialog" not in html
fn = js[js.index("function openBox(b)"):]
fn = fn[:fn.index("\n}\n")]
assert "confirm(" not in fn and "/unlink" in fn, "unlinking is asked inside the page"
assert 'if (TOKEN && !SERVER) headers["X-Vibb-Token"] = TOKEN;' in js
assert '"/storytel/shelf?box=" + encodeURIComponent(BOX.id)' in js, \
    "the server counts the chosen box's downloads on the Storytel shelf"
print("6. box-only parts marked, server parts hidden without the meta, picker on top OK")

print("\nall pwa_server_mode checks passed")
