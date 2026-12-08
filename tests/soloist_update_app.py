#!/usr/bin/env python3
"""AM-163: the phone app shows which Soloist the box runs and the newer
version the box has fetched — GET /soloist/update, and the rows in the
Spotify card.

  1. the route is read-only and token-free (like /system); the installed
     version is the binary's OWN `--version` — also on a box whose state
     file knows nothing (install.sh) — asked once per binary; days_left
     is the running child's word
  2. available: the staged archive — "version" when one of the first
     three numbers differs, "build" when only the fourth; nothing when
     the file is gone; an older one is not "newer"
  3. asked, and the keys another part writes (rejected, trial), are
     passed on; rubbish in them is not
  4. days_left only when the running child IS the installed build; the
     sidecar down or the binary mute: still an honest answer
  5. under go-librespot the route answers 409 and asks nobody
  6. the page: the rows wait hidden in the Spotify card around the
     button; every text has its Norwegian
  7. the real app.js under node, English and Norwegian: installed,
     new version / newer build, the wish, a rejected build, an older
     daemon, a go-librespot box, and the button
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(REPO, "pi", "web")
TMP = tempfile.mkdtemp()
BIN = os.path.join(TMP, "soloist")
COUNT = os.path.join(TMP, "version-calls")
HEALTH = {}
SIDE_HITS = []


class Side(BaseHTTPRequestHandler):
    def do_GET(self):
        SIDE_HITS.append(self.path)
        if HEALTH.get("down"):
            self.send_response(500); self.end_headers(); return
        out = json.dumps(HEALTH).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(out)))
        self.end_headers(); self.wfile.write(out)

    def log_message(self, *a):
        pass


side = ThreadingHTTPServer(("127.0.0.1", 0), Side)
threading.Thread(target=side.serve_forever, daemon=True).start()

os.environ["VIBB_STATE"] = TMP
os.environ["VIBB_CACHE"] = tempfile.mkdtemp()
os.environ["VIBB_RUN"] = tempfile.mkdtemp()
os.environ["VIBB_SETTINGS"] = os.path.join(TMP, "se.json")
os.environ["VIBB_LIBRARY"] = os.path.join(TMP, "lib.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(TMP, "api-token")
os.environ["VIBB_GO_UNIT"] = "vibb-soloistd"
os.environ["VIBB_GO_API"] = f"http://127.0.0.1:{side.server_address[1]}"
os.environ["VIBB_SOLOIST_BIN"] = BIN
for k in ("VIBB_SOLOIST_UPDATE_STATE", "VIBB_SOLOIST_UPDATE_ASK"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.join(REPO, "pi"))

import daemon  # noqa: E402
from vibb import paths, token  # noqa: E402
from vibb import soloist_update as SU  # noqa: E402

token.ensure()
daemon.log = lambda m: None
assert SU.STATE_FILE.startswith(TMP) and SU.ASK_FILE.startswith(TMP) and SU.BIN == BIN

srv = ThreadingHTTPServer(("127.0.0.1", 0), daemon.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"


def get(path="/soloist/update"):
    try:
        with urllib.request.urlopen(BASE + path, timeout=10) as r:       # no token
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def line(version, build=1795802503, date="20261127"):
    return f"soloist {version} build {build} ({date}) (gcedbef4d51) (linux/aarch64)"


def put_binary(text, mtime=None):
    with open(BIN, "w") as f:
        f.write(f"#!/bin/sh\necho x >> '{COUNT}'\n" + (f"echo '{text}'\n" if text else ""))
    os.chmod(BIN, 0o755)
    if mtime:
        os.utime(BIN, (mtime, mtime))


def calls():
    try:
        return len(open(COUNT).read().split())
    except OSError:
        return 0


def stage(version, at=1796400000.5, length=1234):
    with open(BIN + ".staged.tar.gz", "wb") as f:
        f.write(b"\0" * length)
    return {"etag": '"s"', "length": 1234, "crc32c": "AAAAAA==", "version": line(version), "at": at}


# 1. installed: the binary's own word, token-free, asked once
INSTALLED_AT = 1796000000
put_binary(line("1.4.0.23"), INSTALLED_AT)
HEALTH.update(state="ok", days_left=82, build=line("1.4.0.23"))
assert not os.path.exists(SU.STATE_FILE), "a box install.sh set up: the updater has written nothing"
code, r = get()
assert code == 200, (code, r)
assert r == {"installed": {"version": "1.4.0.23", "build_date": "2026-11-27",
                           "days_left": 82, "installed_at": INSTALLED_AT},
             "available": None, "asked": False, "rejected": [], "trial": None}, r
for _ in range(3):
    assert get()[1] == r
assert calls() == 1, f"--version is asked once per binary, not per request: {calls()}"
put_binary(line("1.4.0.24", date="20261128"), INSTALLED_AT + 60)        # swapped by hand
HEALTH.update(build=line("1.4.0.24", date="20261128"))
r = get()[1]["installed"]
assert (r["version"], r["build_date"], r["installed_at"]) == ("1.4.0.24", "2026-11-28",
                                                              INSTALLED_AT + 60), r
assert calls() == 2
# the updater's own note of it (kept by mtime + size) spares even that one
SU._INSTALLED.clear()
SU._save({"installed": SU._stamp(BIN, line("1.4.0.24", date="20261128"))})
assert get()[1]["installed"]["version"] == "1.4.0.24" and calls() == 2
SU._save({"installed": {"line": line("9.9.9.9"), "mtime": 1, "size": 1}})    # another file's
assert get()[1]["installed"]["version"] == "1.4.0.24" and calls() == 3
src = open(daemon.__file__, encoding="utf-8").read()
i = src.index('elif url.path == "/soloist/update":')
assert src.index("def do_GET(") < i < src.index("def do_POST("), "a GET: read-only, no token"
print("1. GET /soloist/update: the binary's own version, days from the engine, "
      "no token, --version once per binary OK")

# 2. available
put_binary(line("1.4.0.23"), INSTALLED_AT)
HEALTH.update(build=line("1.4.0.23"))
SU._save({"etag": '"e1"', "staged": stage("2.0.0.4")})
code, r = get()
assert r["available"] == {"version": "2.0.0.4", "staged_at": 1796400000.5,
                          "newer": True, "kind": "version"}, r
EXAMPLE = r
SU._save({"etag": '"e1"', "staged": stage("1.4.0.33")})
assert get()[1]["available"] == {"version": "1.4.0.33", "staged_at": 1796400000.5,
                                 "newer": True, "kind": "build"}
SU._save({"etag": '"e1"', "staged": stage("1.4.0.20")})
assert get()[1]["available"]["newer"] is False, "an older build is not news"
SU._save({"etag": '"e1"', "staged": stage("2.0.0.4", length=99)})
assert get()[1]["available"] is None, "a cut-short file is not offered"
os.remove(BIN + ".staged.tar.gz")
assert get()[1]["available"] is None, "no file, nothing to offer"
SU._save({"etag": '"e1"', "staged": "rubbish"})
assert get()[0] == 200 and get()[1]["available"] is None
print("2. available = the staged archive: version / build told apart; gone "
      "or older is not offered OK")

# 3. asked, rejected, trial
SU._save({"etag": '"e1"'})
SU.ask()
assert get()[1]["asked"] is True
SU._ask_done()
assert get()[1]["asked"] is False
REJ = [{"version": "2.0.0.1", "etag": '"x"', "at": 1796100000, "why": "no audio"},
       {"version": "2.0.0.4", "etag": '"y"', "at": 1796300000, "why": "no audio"}]
TRIAL = {"version": "2.0.0.4", "prev_version": "1.4.0.23", "since": 1796290000}
SU._save({"etag": '"e1"', "rejected": REJ, "trial": TRIAL})
r = get()[1]
assert r["rejected"] == REJ and r["trial"] == TRIAL, r
SU._save({"etag": '"e1"', "rejected": "x", "trial": 3})
r = get()[1]
assert r["rejected"] == [] and r["trial"] is None, r
with open(SU.STATE_FILE, "w") as f:
    f.write("[1, 2]")                                    # not even a dict
code, r = get()
assert code == 200 and r["installed"]["version"] == "1.4.0.23" and r["rejected"] == [], r
os.remove(SU.STATE_FILE)
print("3. asked follows the wish; rejected and trial pass through, rubbish does not OK")

# 4. whose days are they
HEALTH.update(build=line("1.4.0.20", build=1795000000, date="20261118"), days_left=73)
r = get()[1]["installed"]
assert r["version"] == "1.4.0.23" and r["days_left"] is None, \
    f"the child still runs the OLD build — its days are not this binary's: {r}"
HEALTH.update(build=line("1.4.0.23"), days_left=None, state="expired")
assert get()[1]["installed"]["days_left"] == 0
HEALTH.update(state="ok", days_left=82, down=True)
r = get()[1]["installed"]
assert r["version"] == "1.4.0.23" and r["days_left"] is None, r
HEALTH.pop("down")
put_binary("", INSTALLED_AT)                              # it says nothing at all
r = get()[1]["installed"]
assert (r["version"], r["days_left"]) == ("1.4.0.23", 82), \
    f"then the running child's banner is the next best word: {r}"
HEALTH.update(build=None)
r = get()[1]["installed"]
assert r == {"version": None, "build_date": None, "days_left": None,
             "installed_at": INSTALLED_AT}, r
os.remove(BIN)
assert get()[1]["installed"] is None, "no binary, nothing installed"
put_binary(line("1.4.0.23"), INSTALLED_AT)
HEALTH.update(build=line("1.4.0.23"))
print("4. days_left only from a child that IS the installed build; sidecar "
      "down / mute binary / no binary answered honestly OK")

# 5. go-librespot
paths.GO_UNIT = "go-librespot"
SIDE_HITS.clear()
n = calls()
code, r = get()
assert code == 409 and r == {"error": "engine-not-soloist"}, (code, r)
assert SIDE_HITS == [] and calls() == n
paths.GO_UNIT = "vibb-soloistd"
print("5. under go-librespot: 409, nobody asked OK")
print("   GET /soloist/update -> " + json.dumps(EXAMPLE))


# 6. the page
def read(name):
    return open(os.path.join(WEB, name), encoding="utf-8").read()


index = read("index.html")
card = index[index.index("<h2>Spotify</h2>"):]
card = card[:card.index('<div class="card')]   # the next card, whatever its attributes
pos = {}
for pid in ("soloist-version", "soloist-available", "soloist-rejected", "soloist-asked"):
    m = re.search(rf'<p id="{pid}"([^>]*)>\s*</p>', card)
    assert m and re.search(r"\bhidden\b", m.group(1)) and "small" in m.group(1), pid
    pos[pid] = m.start()
btn = card.index('id="btn-soloist-update"')
assert pos["soloist-version"] < pos["soloist-available"] < pos["soloist-rejected"] < btn \
    < pos["soloist-asked"], "what is installed and what is new, then the button, then its wait"
r = subprocess.run(
    ["node", "-e", "console.log(JSON.stringify(require(process.env.I18N).NO))"],
    capture_output=True, text=True, timeout=60,
    env=dict(os.environ, I18N=os.path.join(WEB, "i18n.js")))
assert r.returncode == 0, r.stderr
NO = json.loads(r.stdout)
TEXTS = {
    "Soloist {version} · {days} days left": "Soloist {version} · {days} dager igjen",
    "Soloist {version} · 1 day left": "Soloist {version} · 1 dag igjen",
    "Soloist {version} · expired": "Soloist {version} · utløpt",
    "New version downloaded: {version}": "Ny versjon lastet ned: {version}",
    "Newer build of the same version: {version}": "Nyere utgave av samme versjon: {version}",
    "Installs when the box is not playing": "Installeres når boksen ikke spiller",
    "{bad} did not work on this box — went back to {good} ({date})":
        "{bad} fungerte ikke på denne boksen — gikk tilbake til {good} ({date})",
}
for en, no in TEXTS.items():
    assert NO.get(en) == no, (en, NO.get(en))
assert NO["Update Spotify now"] == "Oppdater Spotify nå"
print("6. four hidden rows around the button in the Spotify card; Norwegian "
      "for every text OK")

# 7. the real app.js
HARNESS = r"""
"use strict";
const fs = require("fs");
process.on("unhandledRejection", () => {});

const CASES = JSON.parse(process.env.CASES);
const seen = { gets: 0, posts: 0 };
let cur = CASES[0];
global.fetch = async (path, opts = {}) => {
  const ok = (obj) => ({ ok: true, json: async () => JSON.parse(JSON.stringify(obj)) });
  if (path === "/status") {
    return ok(Object.assign({ spotify_state: cur.state || "ok", title: null },
                            cur.engine ? { spotify_engine: cur.engine } : {}));
  }
  if (path === "/soloist/update" && opts.method === "POST") {
    seen.posts += 1;
    return ok({ kicked: true, asked: true });
  }
  if (path === "/soloist/update") {
    seen.gets += 1;
    if (cur.update === null) {
      return { ok: false, status: 404, statusText: "Not Found",
               json: async () => ({ error: "not found" }) };
    }
    return ok(cur.update);
  }
  return ok({});
};

const anything = new Proxy(function () {}, {
  get(t, p) {
    if (typeof p === "symbol" || p === "toString") return () => "";
    return anything;
  },
  apply() { return anything; },
  construct() { return anything; },
  set() { return true; },
});
function el(start) {
  return Object.assign({ on: {}, value: "", textContent: "",
    addEventListener(type, fn) { this.on[type] = fn; } }, start);
}
const ROWS = ["#soloist-version", "#soloist-available", "#soloist-rejected", "#soloist-asked"];
const EL = {
  "#soloist-update": el({ hidden: true }),
  "#btn-soloist-update": el({}),
  "#toast": el({ hidden: true }),
  "#soloist-available": el({ hidden: true, className: "small" }),
};
for (const r of ROWS) if (!EL[r]) EL[r] = el({ hidden: true, className: "dim small" });
global.document = new Proxy(function () {}, {
  get(t, p) {
    if (p === "querySelector") return (s) => EL[s] || anything;
    return anything[p];
  },
});
global.window = global;
global.navigator = anything;
const later = [];
global.setTimeout = (fn) => { later.push(fn); return 0; };
global.setInterval = () => 0;
global.clearTimeout = () => {};
global.clearInterval = () => {};

global.VIBB_I18N = require(process.env.I18N);
global.VIBB_I18N.setLang(process.env.LANG_);

let src = fs.readFileSync(process.env.APPJS, "utf8");
src += "\n;globalThis.__t = { pollStatus, loadSoloistUpdate };";
(0, eval)(src);

(async () => {
  const out = [];
  for (const c of CASES) {
    cur = c;
    const before = seen.gets;
    await globalThis.__t.pollStatus();
    await globalThis.__t.loadSoloistUpdate();
    const snap = { name: c.name, asked_box: seen.gets > before,
                   button: !EL["#soloist-update"].hidden };
    for (const r of ROWS) {
      snap[r] = EL[r].hidden ? null : EL[r].textContent;
    }
    snap.quiet = /\bdim\b/.test(EL["#soloist-available"].className);
    if (c.date_of) snap.date = new Date(c.date_of * 1000).toLocaleDateString();
    if (c.press) {
      const gets = seen.gets;
      later.length = 0;
      await EL["#btn-soloist-update"].on.click();
      await new Promise((r) => setImmediate(r));
      snap.press = { posts: seen.posts, toast: EL["#toast"].textContent,
                     reloaded: seen.gets > gets, again: later.length > 0 };
    }
    out.push(snap);
  }
  console.log(JSON.stringify(out));
})().catch((e) => { console.error("FAIL: " + (e.stack || e.message)); process.exit(1); });
"""


def upd(**over):
    u = {"installed": {"version": "1.4.0.23", "build_date": "2026-11-27", "days_left": 82,
                       "installed_at": INSTALLED_AT},
         "available": None, "asked": False, "rejected": [], "trial": None}
    u.update(over)
    return u


def inst(**over):
    return dict(upd()["installed"], **over)


CASES = [
    {"name": "plain", "engine": "soloist", "update": upd()},
    {"name": "example", "engine": "soloist", "update": EXAMPLE},
    {"name": "build", "engine": "soloist", "update": upd(
        available={"version": "1.4.0.33", "staged_at": 1796400000, "newer": True, "kind": "build"})},
    {"name": "older", "engine": "soloist", "update": upd(
        available={"version": "1.4.0.20", "staged_at": 1796400000, "newer": False, "kind": "build"})},
    {"name": "asked", "engine": "soloist", "press": True, "update": upd(
        asked=True,
        available={"version": "2.0.0.4", "staged_at": 1796400000, "newer": True, "kind": "version"})},
    # another part's entries: a full --version line and a bare number both read
    {"name": "rejected", "engine": "soloist", "date_of": 1796300000, "update": upd(
        rejected=[{"version": "2.0.0.1", "etag": "x", "at": 1796100000, "why": "no audio"},
                  {"version": line("2.0.0.4"), "etag": "y", "at": 1796300000, "why": "no audio"}],
        trial={"version": "2.0.0.4", "prev_version": "1.4.0.23", "since": 1796290000})},
    {"name": "rejected-before-this-install", "engine": "soloist", "update": upd(
        rejected=[{"version": "1.3.9.1", "etag": "x", "at": INSTALLED_AT - 86400, "why": "?"}])},
    {"name": "rejected-rubbish", "engine": "soloist", "update": upd(rejected=["x", None, 3])},
    {"name": "one-day", "engine": "soloist", "update": upd(installed=inst(days_left=1))},
    {"name": "expired", "engine": "soloist", "state": "expired",
     "update": upd(installed=inst(days_left=0))},
    {"name": "days-unknown", "engine": "soloist", "update": upd(installed=inst(days_left=None))},
    {"name": "nothing-installed", "engine": "soloist", "update": upd(installed=None)},
    {"name": "old-daemon", "engine": "soloist", "update": None},
    {"name": "golibrespot", "engine": "golibrespot", "update": upd()},
    {"name": "golibrespot-expired-word", "engine": "", "state": "expired", "update": upd()},
]


def page(lang):
    r = subprocess.run(
        ["node", "-e", HARNESS], capture_output=True, text=True, timeout=60,
        env=dict(os.environ, APPJS=os.path.join(WEB, "app.js"),
                 I18N=os.path.join(WEB, "i18n.js"), LANG_=lang, CASES=json.dumps(CASES)))
    assert r.returncode == 0, f"{lang}: {r.stdout}{r.stderr}"
    return {c["name"]: c for c in json.loads(r.stdout)}


V, A, R, W = "#soloist-version", "#soloist-available", "#soloist-rejected", "#soloist-asked"
SAID = {}
for lang, t in (("en", lambda en: en), ("no", lambda en: NO[en])):
    got = page(lang)

    def fill(en, **holes):
        return re.sub(r"\{(\w+)\}", lambda m: str(holes[m.group(1)]), t(en))

    left = fill("Soloist {version} · {days} days left", version="1.4.0.23", days=82)
    c = got["plain"]
    assert c["button"] and c["asked_box"], c
    assert (c[V], c[A], c[R], c[W]) == (left, None, None, None), c
    c = got["example"]
    new = fill("New version downloaded: {version}", version="2.0.0.4")
    assert (c[V], c[A], c[R], c[W]) == (left, new, None, None) and not c["quiet"], c
    c = got["build"]
    quiet = fill("Newer build of the same version: {version}", version="1.4.0.33")
    assert (c[V], c[A]) == (left, quiet) and c["quiet"], c
    assert got["older"][A] is None, "an older build is not shown as news"
    c = got["asked"]
    wait = fill("Installs when the box is not playing")
    assert (c[A], c[W]) == (new, wait), c
    assert c["press"]["posts"] == 1 and c["press"]["reloaded"] and c["press"]["again"], c
    assert c["press"]["toast"] == t("Fetching the new Spotify build…"), c
    c = got["rejected"]
    gone = fill("{bad} did not work on this box — went back to {good} ({date})",
                bad="2.0.0.4", good="1.4.0.23", date=c["date"])
    assert c[R] == gone and c["date"], c
    assert got["rejected-before-this-install"][R] is None, \
        "a build rejected before the one that runs now went in is old news"
    assert got["rejected-rubbish"][R] is None and got["rejected-rubbish"][V] == left
    assert got["one-day"][V] == fill("Soloist {version} · 1 day left", version="1.4.0.23")
    assert got["expired"][V] == fill("Soloist {version} · expired", version="1.4.0.23")
    assert got["days-unknown"][V] == "Soloist 1.4.0.23"
    c = got["nothing-installed"]
    assert (c[V], c[A], c[R], c[W]) == (None, None, None, None) and c["button"], c
    c = got["old-daemon"]
    assert (c[V], c[A], c[R], c[W]) == (None, None, None, None) and c["button"], \
        f"a daemon without the route: no rows, the button still works: {c}"
    c = got["golibrespot"]
    assert (c[V], c[A], c[R], c[W]) == (None, None, None, None), c
    assert not c["button"] and not c["asked_box"], \
        f"a go-librespot box: no rows, no button, the route is not even asked: {c}"
    assert got["golibrespot-expired-word"]["button"], \
        "the state 'expired' alone still shows the button, as before"
    SAID[lang] = [left, new, quiet, wait, gone]
print("7. app.js under node: installed / new version / newer build / the wish / "
      "a rejected build, in English and Norwegian; go-librespot and an older "
      "daemon show none OK")
for lang in ("en", "no"):
    for s in SAID[lang]:
        print(f"   {lang}: {s}")

app = read("app.js")
assert app.index("renderSoloistEngine(st.spotify_engine);") < \
    app.index("renderSpotifyState(st.spotify_state);"), \
    "the engine is known before the button's row is drawn"
print("\nall soloist_update_app checks passed")
