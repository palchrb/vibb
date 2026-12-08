#!/usr/bin/env python3
"""Phase 4b: the player card over the server (docs/PLAN-server-phase4.md,
"4b - the player card over the server").

The real app.js under node, its fetch answered from
contracts/server/do_answers.json and remote_views.json:

 1. server mode: bapi() relays each player route as its op
    (POST /boxes/<chosen>/do {op, args}) and returns the box's body; a box
    refusal (code >= 400) throws its error as api() does; 409 offline,
    409 no-remote and 504 no-answer throw words naming the box; a path
    not in RELAY_OPS throws "Not available via the server" and asks
    nothing; the attached status feeds the card at once;
 2. GET /status + GET /volume = ONE GET /boxes/<id>/live per poll; a
    playing position moves on by the status's age_s (paused: not);
 3. the card when the box cannot be reached: greyed (.offline), "Not
    online · last seen ...", or "must be updated" for a box that is
    online but does not speak phase 4;
 4. artwork: an http(s) one as is; else the server's cover of the entry
    the status names (entry_id); else none;
 5. a tap on the bar seeks (player.seek {position}) - on the box's page
    too, as POST /seek; ↺ from afar plays the entry id, never a raw link;
 6. the entry sheet: "▶ Play on <box>" when the chosen box has the entry
    and can be reached (player.play {id}); Sonos: sonos.list, then
    player.output {device: "sonos", uid, name}; the answer time shows;
 7. the poll runs only while the Player tab is looked at with a box;
 8. box mode: bapi() is api() - the same paths as before;
 9. static: the call sites use bapi, the relayed ops are exactly the
    server's and the box's op names, the markup (card on both pages,
    #np-remote / #np-timing / #btn-sonos server-only)."""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from contract_server_files import load  # noqa: E402

DO, VIEWS = load("do_answers.json"), load("remote_views.json")
WEB = os.path.join(REPO, "pi", "web")
html = open(os.path.join(WEB, "index.html"), encoding="utf-8").read()
js = open(os.path.join(WEB, "app.js"), encoding="utf-8").read()

HARNESS = r"""
"use strict";
const fs = require("fs");
process.on("unhandledRejection", () => {});
const MODE = process.env.MODE;
const IN = JSON.parse(process.env.IN);
function El(tag) {
  this.tagName = String(tag).toUpperCase(); this.children = []; this.attrs = {};
  this.listeners = {}; this.dataset = {}; this.style = {}; this.hidden = false;
  this.className = ""; this._text = ""; this.value = ""; this.disabled = false;
  this.checked = false; this.src = "";
  const self = this;
  this.classList = {
    add(c) { if (!self.classList.contains(c)) self.className = (self.className + " " + c).trim(); },
    remove(c) { self.className = self.className.split(" ").filter((x) => x !== c).join(" "); },
    toggle(c, on) { if (on === undefined) on = !self.classList.contains(c);
      if (on) self.classList.add(c); else self.classList.remove(c); },
    contains: (c) => self.className.split(" ").includes(c),
  };
}
El.prototype.appendChild = function (c) { this.children.push(c); return c; };
El.prototype.append = function (...cs) { this.children.push(...cs); };
El.prototype.prepend = function (...cs) { this.children.unshift(...cs); };
El.prototype.addEventListener = function (ev, fn) { (this.listeners[ev] = this.listeners[ev] || []).push(fn); };
El.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
El.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
El.prototype.removeAttribute = function (k) { delete this.attrs[k]; };
El.prototype.querySelector = function () { return new El("x"); };
El.prototype.querySelectorAll = function () { return []; };
El.prototype.remove = function () {};
El.prototype.focus = function () {};
El.prototype.matches = function () { return false; };
El.prototype.closest = function () { return null; };
El.prototype.getBoundingClientRect = function () { return { left: 10, width: 200 }; };
Object.defineProperty(El.prototype, "textContent", {
  get() { return this._text + this.children.map((c) => c.textContent || "").join(""); },
  set(v) { this._text = String(v); this.children = []; },
});
Object.defineProperty(El.prototype, "innerHTML", {
  get() { return this._html || ""; }, set(v) { this._html = String(v); this.children = []; },
});
Object.defineProperty(El.prototype, "firstChild", { get() { return this.children[0] || null; } });
const byId = {};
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
byId["#tab-settings"] = Object.assign(new El("section"), { hidden: true });
byId['#add-sheet [data-pane="own"]'] = Object.assign(new El("div"), { hidden: true });
global.window = global;
global.navigator = {};
global.location = { hash: "", pathname: "/", search: "" };
global.history = { replaceState() {} };
global.confirm = () => true;
global.prompt = () => null;
const store = {};
global.localStorage = { getItem: (k) => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); }, removeItem: (k) => { delete store[k]; } };
global.setTimeout = () => 0; global.setInterval = () => 0;
global.clearTimeout = () => {}; global.clearInterval = () => {};
global.Image = function () { const self = this; setImmediate(() => self.onload && self.onload()); };

const NOW = Date.now() / 1000;
const COVER = "cover:" + "ab".repeat(32);
const LIB = { version: 1, sections: [{ id: "lyd", name: "Lyd", entries: [
  { id: "278781a8", name: "Hørespill", target: "https://radio.nrk.no/podkast/hoerspill",
    order: "auto", cache: 5, resume: true, image: COVER, image_v: 1 },
  { id: "c2", name: "Sabeltann", target: "storytel:series:9", order: "auto",
    cache: -1, resume: true }] }] };
let BOXES = [{ id: "bx1", name: "Stua", host: "stua.local", online: true, remote: true,
               last_seen: NOW }];
let LIVE = JSON.parse(JSON.stringify(IN.views.live));
let DO_KEY = "200";
const calls = [];
global.fetch = async (path, opts = {}) => {
  const method = opts.method || "GET";
  const body = opts.body ? JSON.parse(opts.body) : undefined;
  calls.push({ path, method, body });
  const p = path.split("?")[0];
  const ok = (o, status = 200) => ({ ok: status < 400, status, statusText: "x",
    json: async () => JSON.parse(JSON.stringify(o)) });
  if (p === "/boxes") return ok({ boxes: BOXES, pending: [] });
  if (p === "/library") return ok(LIB);
  if (p === "/ticks") return ok({ bx1: ["278781a8"] });
  if (p === "/boxes/bx1/live") return ok(LIVE);
  if (p === "/boxes/bx1/do") {
    if (body.op === "sonos.list") {
      return ok({ code: 200, body: { players: [{ uid: "RINCON_1", name: "Kjøkken" },
        { uid: "RINCON_2", name: "Bad", offline: true }], groups: [], known: true },
        status: null, timing: {} });
    }
    const a = IN.do.answers[DO_KEY];
    const st = DO_KEY.startsWith("200") ? 200 : Number(DO_KEY.split(" ")[0]);
    return ok(a, st);
  }
  if (MODE === "box") return ok({ ok: true, title: "Box", volume: 20 });
  return ok({});
};

let src = fs.readFileSync(process.env.APPJS, "utf8");
src += `
;globalThis.__t = { bapi, pollStatus, seekTo, openEntry, openSonos, renderRemote,
  renderStatus, playerWatched, statusArt, RELAY_OPS,
  get LIVE() { return LIVE; }, get BOX() { return BOX; } };`;
(0, eval)(src);
const t = globalThis.__t;
const flush = async () => { for (let i = 0; i < 30; i++) await new Promise((r) => setImmediate(r)); };
function find(el, pred) {
  if (pred(el)) return el;
  for (const c of el.children || []) { const f = find(c, pred); if (f) return f; }
  return null;
}
const press = async (el, ev) => { for (const fn of el.listeners.click || []) await fn(ev || {}); await flush(); };
const $ = (s) => document.querySelector(s);
const since = (n) => calls.slice(n).map((c) => c.method + " " + c.path
  + (c.body ? " " + JSON.stringify(c.body) : ""));

(async () => {
  await flush();
  const out = {};
  if (MODE === "box") {
    let n = calls.length;
    await t.bapi("/playpause", { method: "POST", body: {} });
    t.renderStatus({ title: "x", position: 10, duration: 1800, playing: true });
    await t.seekTo(0.5);
    await flush();
    out.box = since(n);
    console.log(JSON.stringify(out));
    return;
  }
  // 1
  out.ops = {};
  for (const [key, op] of Object.entries(t.RELAY_OPS)) {
    const [method, path] = key.split(" ");
    const n = calls.length;
    const r = await t.bapi(path, method === "GET" ? {} : { method, body: { a: 1 } });
    out.ops[key] = { calls: since(n), body: r };
  }
  out.title = $("#np-title").textContent;
  for (const k of ["200 refused by the box", "409 offline", "409 no-remote", "504"]) {
    DO_KEY = k;
    try { await t.bapi("/next", { method: "POST", body: {} }); out[k] = "no throw"; }
    catch (e) { out[k] = e.message; }
  }
  DO_KEY = "200";
  let n = calls.length;
  try { await t.bapi("/wifi/scan", { method: "POST", body: {} }); out.unknown = "no throw"; }
  catch (e) { out.unknown = e.message; }
  try { await t.bapi("/system/shutdown", { method: "POST", body: {} }); } catch (e) { /* */ }
  out.unknownCalls = since(n);
  out.timing = $("#np-timing").textContent;
  out.timingHidden = $("#np-timing").hidden;
  // 2
  n = calls.length;
  const realNow = Date.now; Date.now = () => realNow() + 10000;   // past the memo
  LIVE.status = Object.assign({}, LIVE.status, { title: "Fra boksen", volume: 35 });
  await t.pollStatus();
  out.poll = since(n);
  out.pollTitle = $("#np-title").textContent;
  out.pollVol = $("#volume").value;
  // a pushed status is seconds old: a playing position moves on by age_s
  Date.now = () => realNow() + 12000;
  LIVE.status = Object.assign({}, LIVE.status, { playing: true, position: 100,
                                                 duration: 1800 });
  LIVE.age_s = 12;
  await t.pollStatus();
  out.agedPlaying = $("#np-pos").textContent;
  Date.now = () => realNow() + 14000;
  LIVE.status = Object.assign({}, LIVE.status, { playing: false });
  await t.pollStatus();
  out.agedPaused = $("#np-pos").textContent;
  LIVE.age_s = 3.4;
  // 3
  Date.now = () => realNow() + 20000;
  LIVE.online = false; LIVE.last_seen = NOW - 600;
  await t.pollStatus();
  out.offClass = $("#np-card").className;
  out.offLine = [$("#np-remote").hidden, $("#np-remote").textContent];
  Date.now = () => realNow() + 30000;
  LIVE.online = true; LIVE.remote = false;
  await t.pollStatus();
  out.oldLine = $("#np-remote").textContent;
  Date.now = () => realNow() + 40000;
  LIVE.remote = true;
  await t.pollStatus();
  out.onClass = $("#np-card").className;
  out.onLineHidden = $("#np-remote").hidden;
  Date.now = realNow;
  // 4
  out.art = [t.statusArt({ artwork: "/var/cache/vibb/a.jpg", entry_id: "278781a8" }),
             t.statusArt({ artwork: "https://cdn.example/a.jpg", entry_id: "278781a8" }),
             t.statusArt({ artwork: "/var/cache/vibb/a.jpg", entry_id: "c2" }),
             t.statusArt({ artwork: null, entry_id: null })];
  // 5
  t.renderStatus({ title: "x", position: 10, duration: 1800, playing: true,
                   target: "https://radio.nrk.no/podkast/hoerspill", entry_id: "278781a8" });
  n = calls.length;
  await t.seekTo(0.5);
  await press($(".progress"), { currentTarget: $(".progress"), clientX: 60 });  // 25 %
  out.seek = since(n);
  n = calls.length;
  await press($("#btn-fresh"));
  out.fresh = since(n);
  // 6
  const sec = LIB.sections[0];
  n = calls.length;
  t.openEntry(sec.entries[0], sec);
  const body = $("#entry-sheet-body");
  const play = find(body, (el) => el.tagName === "BUTTON" && /^▶ /.test(el._text));
  out.playText = play ? play._text : null;
  if (play) await press(play);
  out.play = since(n);
  t.openEntry(sec.entries[1], sec);
  out.noPlay = !find(body, (el) => el.tagName === "BUTTON" && /^▶ /.test(el._text));
  t.BOX.online = false;
  t.openEntry(sec.entries[0], sec);
  out.offPlay = !find(body, (el) => el.tagName === "BUTTON" && /^▶ /.test(el._text));
  t.BOX.online = true;
  n = calls.length;
  await t.openSonos();
  await flush();
  const rows = [];
  const kj = find(body, (el) => el.tagName === "BUTTON" && el._text === "Kjøkken");
  const bad = find(body, (el) => el.tagName === "BUTTON" && el._text === "Bad");
  out.sonosRows = [!!kj, bad ? bad.disabled : null];
  if (kj) await press(kj);
  out.sonos = since(n);
  // 7
  $("#tab-player").hidden = true;
  out.watchedHidden = t.playerWatched();
  $("#tab-player").hidden = false;
  out.watched = t.playerWatched();
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e && e.stack || e); process.exit(3); });
"""


def run(mode):
    env = dict(os.environ, APPJS=os.path.join(WEB, "app.js"), MODE=mode,
               IN=json.dumps({"do": DO, "views": VIEWS}))
    try:
        r = subprocess.run(["node", "-e", HARNESS], capture_output=True,
                           text=True, timeout=60, env=env)
    except FileNotFoundError:
        return None
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


srv = run("server")
if srv is None:
    print("1-8. SKIPPED — node not installed (the app runs on the phone)")
else:
    # 1
    for key, op in [("POST /play", "player.play"), ("POST /next", "player.next"),
                    ("POST /volume", "player.volume"), ("POST /seek", "player.seek"),
                    ("POST /output", "player.output")]:
        got = srv["ops"][key]
        assert got["calls"] == ["POST /boxes/bx1/do " + json.dumps(
            {"op": op, "args": {"a": 1}}, separators=(",", ":"))], got
        assert got["body"] == DO["answers"]["200"]["body"], got
    sl = srv["ops"]["GET /sonos?fresh=1"]
    assert sl["calls"] == ['POST /boxes/bx1/do {"op":"sonos.list","args":{}}'], sl
    assert srv["title"] == DO["answers"]["200"]["status"]["title"], \
        "the status that came with the answer is on the card at once"
    assert srv["200 refused by the box"] == "target-not-allowed"
    assert srv["409 offline"] == "Stua is not online", srv["409 offline"]
    assert srv["409 no-remote"] == "Stua must be updated for remote control"
    assert srv["504"] == "Stua did not answer"
    assert srv["unknown"] == "Not available via the server" and srv["unknownCalls"] == []
    assert re.fullmatch(r"answer \d+\.\d\d s", srv["timing"]) and not srv["timingHidden"]
    print("1. bapi relays each player route as its op; refusals, offline, "
          "no-remote, no-answer, no generic forwarding OK")
    # 2
    assert srv["poll"] == ["GET /boxes/bx1/live"], srv["poll"]
    assert srv["pollTitle"] == "Fra boksen" and srv["pollVol"] == 35, srv
    assert srv["agedPlaying"] == "1:52", srv["agedPlaying"]   # 100 + 12 s
    assert srv["agedPaused"] == "1:40", srv["agedPaused"]     # paused: as is
    print("2. /status + /volume = one GET /boxes/<id>/live OK")
    # 3
    assert "offline" in srv["offClass"].split(), srv["offClass"]
    assert srv["offLine"][0] is False and srv["offLine"][1].startswith(
        "Not online · last seen"), srv["offLine"]
    assert srv["oldLine"] == "Stua must be updated for remote control"
    assert "offline" not in srv["onClass"].split() and srv["onLineHidden"]
    print("3. offline / not updated: greyed with one line why OK")
    # 4
    assert srv["art"] == ["/artwork?path=" + "cover:" + "ab" * 32 + "&v=1",
                          "https://cdn.example/a.jpg", None, None], srv["art"]
    print("4. artwork: http(s), else the entry's server cover, else none OK")
    # 5
    assert srv["seek"] == ['POST /boxes/bx1/do {"op":"player.seek","args":{"position":900}}',
                           'POST /boxes/bx1/do {"op":"player.seek","args":{"position":450}}'], \
        srv["seek"]
    assert srv["fresh"] == ['POST /boxes/bx1/do {"op":"player.play","args":'
                            '{"id":"278781a8","fresh":true}}'], srv["fresh"]
    print("5. a tap on the bar seeks; ↺ plays the entry id, never a raw link OK")
    # 6
    assert srv["playText"] == "▶ Play on Stua", srv["playText"]
    assert srv["play"] == ['POST /boxes/bx1/do {"op":"player.play","args":{"id":"278781a8"}}'], \
        srv["play"]
    assert srv["noPlay"] and srv["offPlay"], "not ticked / not online: no play button"
    assert srv["sonosRows"] == [True, True], srv["sonosRows"]
    assert srv["sonos"] == [
        'POST /boxes/bx1/do {"op":"sonos.list","args":{}}',
        'POST /boxes/bx1/do {"op":"player.output","args":{"device":"sonos",'
        '"uid":"RINCON_1","name":"Kjøkken"}}'], srv["sonos"]
    print("6. ▶ Play on <box>, the Sonos sheet, the answer time OK")
    # 7
    assert srv["watchedHidden"] is False and srv["watched"] is True
    print("7. the poll (the lease) only while the Player tab is looked at OK")
    # 8
    box = run("box")
    assert box["box"] == ['POST /playpause {}',
                          'POST /seek {"position":900}'], box["box"]
    print("8. box mode: bapi is api, seek is POST /seek OK")

# 9 -------------------------------------------------------------------------
for call in ('api("/playpause"', 'api("/next"', 'api("/prev"', 'api("/stop"',
             'api("/shuffle"', 'api("/volume"', 'api("/output"', 'api("/seek"',
             'api("/status"', 'api("/play", { method: "POST", body: { id: e.id'):
    assert re.search(r"(?<![b\w])" + re.escape(call), js) is None, \
        f"{call} must go through bapi"
relay = dict(re.findall(r'"(POST /[a-z]+|GET /sonos\?fresh=1)": "([a-z]+\.[a-z]+)"',
                        js[js.index("const RELAY_OPS"):js.index("};", js.index("const RELAY_OPS"))]))
src = open(os.path.join(REPO, "server", "remote.py"), encoding="utf-8").read()
server_ops = set(re.findall(r'"((?:player|sonos)\.[a-z]+)"',
                            src[src.index("OPS = frozenset"):src.index("})", src.index("OPS = frozenset"))]))
assert set(relay.values()) == server_ops, (sorted(relay.values()), sorted(server_ops))
daemon = open(os.path.join(REPO, "pi", "daemon.py"), encoding="utf-8").read()
box_ops = set(re.findall(r'^    "((?:player|sonos)\.[a-z]+)": \(', daemon, re.M))
assert box_ops == server_ops, (sorted(box_ops), sorted(server_ops))
for k, v in relay.items():
    if k.startswith("POST "):
        assert f'elif self.path == "{k[5:]}"' in daemon or f'if self.path == "{k[5:]}"' in daemon \
            or k[5:] in ("/playpause", "/next", "/prev"), k
card = html[html.index('<div class="card nowplaying" id="np-card">'):]
card = card[:card.index('<div class="card" id="queue-card"')]
assert "data-box-only" not in card.split(">", 1)[0], "the card is on both pages"
for need in ('<p id="np-remote" class="np-remote" data-server-only hidden></p>',
             '<p id="np-timing" class="dim small" data-server-only hidden></p>',
             '<button id="btn-sonos" type="button" data-server-only>Sonos …</button>'):
    assert need in card, need
assert "Steering it from here comes later" not in html
print("9. call sites use bapi; the relayed ops = the server's = the box's; "
      "the markup OK")
print("\npwa_server_player: OK")
