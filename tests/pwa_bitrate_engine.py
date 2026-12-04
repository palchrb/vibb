#!/usr/bin/env python3
"""AM-154: "Spotify sound quality" does not lie on a Soloist box.

The select (#set-bitrate -> spotify_bitrate -> go-librespot's config)
steers go-librespot only. Under Soloist the quality is the Spotify
ACCOUNT's download quality, chosen in the Spotify app — the select did
nothing there and the owner could not tell why.

  1. the daemon names its engine on /status (spotify_engine: soloist |
     golibrespot). The state next to it cannot: a healthy soloist says
     "ok" exactly like go-librespot does
  2. the page: the select starts DISABLED in the HTML (no tap gets in
     before the engine is known), the old paragraph is unchanged, the
     Soloist note waits hidden right under it, and a disabled select
     looks greyed
  3. the note has a Norwegian entry that names the same place
  4. the real app.js under node, a Soloist box: the select stays greyed,
     the note replaces the paragraph, the stored value is shown but a
     change saves nothing
  5. ... a go-librespot box: the select opens, the old paragraph stays,
     the note stays hidden, a change saves spotify_bitrate as before
  6. ... a daemon too old to name its engine reads as go-librespot
"""
import json
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(REPO, "pi", "web")

EN = ("The sound quality on this box follows the download quality you have "
      "chosen in the Spotify app (Settings → Audio quality → Download).")
OLD = "Changing quality restarts Spotify on the box"


def read(name):
    return open(os.path.join(WEB, name), encoding="utf-8").read()


def squash(s):
    return " ".join(s.split())


# 1. the daemon's /status, once per engine (the engine is read at import)
PROBE = r"""
import os, sys, tempfile
tmp = tempfile.mkdtemp()
os.environ["VIBB_STATE"] = tmp
os.environ["VIBB_CACHE"] = tempfile.mkdtemp()
os.environ["VIBB_RUN"] = tempfile.mkdtemp()
os.environ["VIBB_SETTINGS"] = os.path.join(tmp, "se.json")
os.environ["VIBB_LIBRARY"] = os.path.join(tmp, "lib.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(tmp, "api-token")
sys.path.insert(0, os.path.join(sys.argv[1], "pi"))
import daemon
daemon.log = lambda m: None
daemon.go_status = lambda **_k: {}
daemon.current_output = lambda **_k: {"output": "local", "pcm": "vibb_local"}
orch = daemon.ORCH
orch._mpv_alive = lambda: False
orch.target, orch.source = None, None
st = orch.status()
print(st["spotify_engine"], st["spotify_state"])
"""


def engine_of(unit):
    env = dict(os.environ)
    env.pop("VIBB_GO_UNIT", None)
    if unit:
        env["VIBB_GO_UNIT"] = unit
    r = subprocess.run([sys.executable, "-c", PROBE, REPO], env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


assert engine_of("vibb-soloistd") == ["soloist", "ok"]
assert engine_of("go-librespot") == ["golibrespot", "ok"]
assert engine_of(None) == ["golibrespot", "ok"], "the default unit is go-librespot"
print("1. /status names the engine; a healthy box says ok under both OK")

# 2. the page
index = read("index.html")
card = index[index.index('<span data-i18n>Spotify sound quality</span>'):]
card = card[:card.index("</div>")]
sel = re.search(r'<select id="set-bitrate"([^>]*)>', card)
assert sel and re.search(r"\bdisabled\b", sel.group(1)), \
    "the select must start disabled: the engine is not known yet"
assert [v for v in re.findall(r'<option value="(\d+)"', card)] == ["96", "160", "320"]
old = re.search(r'<p id="bitrate-note"([^>]*)>(.*?)</p>', card, re.S)
new = re.search(r'<p id="bitrate-note-soloist"([^>]*)>(.*?)</p>', card, re.S)
assert old and new, "both paragraphs sit under the select"
assert card.index("</select>") < old.start() < new.start()
assert squash(old.group(2)).startswith(OLD)
assert "data-i18n" in old.group(1) and "hidden" not in old.group(1)
assert squash(new.group(2)) == EN, squash(new.group(2))
assert "data-i18n" in new.group(1) and re.search(r"\bhidden\b", new.group(1))
css = read("style.css")
assert re.search(r"select:disabled\s*\{[^}]*(opacity|color)", css), \
    "the page gives selects their own colour — a disabled one must still look greyed"
# hidden is only as good as the stylesheet lets it be: no display rule on
# these paragraphs (an author display: beats the browser's [hidden])
for rule in re.findall(r"([^{}]+)\{[^}]*display\s*:", css):
    for one in rule.split(","):
        last = one.split()[-1] if one.split() else ""
        assert not re.fullmatch(r"p|\.dim|\.small|#bitrate-note(-soloist)?", last), one
print("2. the select starts disabled, the Soloist note waits hidden under "
      "the old paragraph OK")

# 3. Norwegian
r = subprocess.run(
    ["node", "-e", "console.log(JSON.stringify(require(process.env.I18N).NO))"],
    capture_output=True, text=True, timeout=60,
    env=dict(os.environ, I18N=os.path.join(WEB, "i18n.js")))
assert r.returncode == 0, r.stderr
NO = json.loads(r.stdout)
assert EN in NO, "no Norwegian for the Soloist note"
no = NO[EN]
assert no.startswith("Lydkvaliteten på denne boksen følger")
assert "Spotify-appen" in no and "nedlastingskvaliteten" in no
assert "(Innstillinger → Lydkvalitet → Last ned)" in no
assert len(re.findall(r"[.!?](?:\s|$)", no)) <= 2, "one or two sentences"
assert any(k.startswith(OLD) for k in NO), "the old paragraph keeps its entry"
print(f"3. the note in Norwegian: {no!r} OK")

# 4-6. the real app.js, with the three elements as the HTML starts them
HARNESS = r"""
"use strict";
const fs = require("fs");
process.on("unhandledRejection", () => {});   // the shim's background noise

const START = JSON.parse(process.env.START);
const ENGINE = process.env.ENGINE;             // "" = a daemon that names none
const puts = [];
global.fetch = async (path, opts = {}) => {
  const ok = (obj) => ({ ok: true, json: async () => JSON.parse(JSON.stringify(obj)) });
  if (path === "/settings" && opts.method === "PUT") {
    puts.push(JSON.parse(opts.body));
    return ok({});
  }
  if (path === "/settings") return ok({ spotify_bitrate: 320, spotify_cache_gb: 20 });
  if (path === "/status") {
    return ok(Object.assign({ spotify_state: "ok", title: null },
                            ENGINE ? { spotify_engine: ENGINE } : {}));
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
  return Object.assign({ on: {}, value: "",
    addEventListener(type, fn) { this.on[type] = fn; } }, start);
}
const EL = {
  "#set-bitrate": el({ disabled: START.disabled }),
  "#bitrate-note": el({ hidden: START.oldHidden }),
  "#bitrate-note-soloist": el({ hidden: START.newHidden }),
};
global.document = new Proxy(function () {}, {
  get(t, p) {
    if (p === "querySelector") return (s) => EL[s] || anything;
    return anything[p];
  },
});
global.window = global;
global.navigator = anything;
global.setTimeout = () => 0;
global.setInterval = () => 0;
global.clearTimeout = () => {};
global.clearInterval = () => {};

let src = fs.readFileSync(process.env.APPJS, "utf8");
src += "\n;globalThis.__t = { pollStatus, loadSettings };";
(0, eval)(src);

const assert = require("assert");
(async () => {
  const sel = EL["#set-bitrate"], oldP = EL["#bitrate-note"],
        newP = EL["#bitrate-note-soloist"];
  // the page as it loads: nothing has answered yet, no tap can land
  assert.strictEqual(sel.disabled, true, "enabled before the engine is known");
  assert.strictEqual(typeof sel.on.change, "function", "the save handler is attached");

  await globalThis.__t.pollStatus();
  await globalThis.__t.loadSettings();
  assert.strictEqual(sel.value, "320", "the stored value is shown either way");

  const soloist = ENGINE === "soloist";
  assert.strictEqual(sel.disabled, soloist);
  assert.strictEqual(oldP.hidden, soloist);
  assert.strictEqual(newP.hidden, !soloist);

  // a change event on the select: saved under go-librespot, and under
  // Soloist nothing leaves the phone (the stored value stays untouched)
  sel.value = "96";
  await sel.on.change();
  assert.deepStrictEqual(puts, soloist ? [] : [{ spotify_bitrate: 96 }]);

  // it holds over the next polls
  await globalThis.__t.pollStatus();
  await globalThis.__t.pollStatus();
  assert.strictEqual(sel.disabled, soloist);
  assert.strictEqual(newP.hidden, !soloist);
  console.log("ok");
})().catch((e) => { console.error("FAIL: " + e.message); process.exit(1); });
"""
START = json.dumps({
    "disabled": bool(re.search(r"\bdisabled\b", sel.group(1))),
    "oldHidden": bool(re.search(r"\bhidden\b", old.group(1))),
    "newHidden": bool(re.search(r"\bhidden\b", new.group(1))),
})


def page(engine):
    r = subprocess.run(
        ["node", "-e", HARNESS], capture_output=True, text=True, timeout=60,
        env=dict(os.environ, APPJS=os.path.join(WEB, "app.js"),
                 START=START, ENGINE=engine))
    assert r.returncode == 0 and r.stdout.strip() == "ok", \
        f"engine {engine!r}: {r.stdout}{r.stderr}"


page("soloist")
print("4. Soloist: the select stays greyed, the note replaces the "
      "paragraph, a change saves nothing OK")
page("golibrespot")
print("5. go-librespot: the select opens, the old paragraph stays, a "
      "change saves spotify_bitrate OK")
page("")
print("6. a daemon that names no engine reads as go-librespot OK")

# the two halves are wired where the status poll already reads the engine
app = read("app.js")
assert "renderBitrateEngine(st.spotify_engine);" in app
assert app.index("renderSpotifyState(st.spotify_state);") < \
    app.index("renderBitrateEngine(st.spotify_engine);") < app.index('$("#np-sub")')

print("ALL OK")
