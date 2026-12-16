#!/usr/bin/env python3
"""AM-174: the phone app's library is one row per entry, with covers that
are fetched once.

The row used to carry the raw link, four selects and two buttons — three
lines per entry on a phone — and the four ways to add something sat below
the whole library. Now: cover, name, one line; the choices are in a sheet
behind a tap, the adding behind one button.

The covers are the files the box already keeps for its own screen, so
they cost no internet. What they must not do is travel twice:

box
 1. /library gives image_v (the file's mtime) for an entry's cover and a
    section's logo; nothing for a cover that is only an internet address.
 2. GET /artwork?path=..&v=.. is answered immutable; without v, an hour.
 3. image / image_v / new never reach library.json through a PUT.
app (the real app.js under node)
 4. artSrc: a file -> /artwork with its version; an internet address ->
    nothing (the phone must not pull a 3000 px original).
 5. the row's line says what the entry is and what was chosen for it.
 6. a followed category starts folded; a choice on this phone wins.
markup and style
 7. every id the old cards had is still there exactly once; the sheets
    are not <dialog>; the toast is above them; rows fetch covers lazily.
 8. AM-176: a category's sheet renames it — any category, also one that
    follows a profile or holds the Storytel books; its id (and picture)
    stay, and the Storytel picker proposes the category the books are in.
 9. a name already taken asks to merge the two: the entries move (ids
    kept, so ticks and places stay), the other keeps its name and
    picture, takes this one's only when it has none; a followed category
    is never merged.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
CACHE = tempfile.mkdtemp()
os.environ["VIBB_STATE"] = TMP
os.environ["VIBB_CACHE"] = CACHE
os.environ["VIBB_RUN"] = TMP
os.environ["VIBB_LIBRARY"] = os.path.join(TMP, "lib.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(TMP, "api-token")
sys.path.insert(0, os.path.join(REPO, "pi"))

import daemon  # noqa: E402
from vibb import content, library  # noqa: E402

SPOT = "https://open.spotify.com/playlist/abc"
FEED = "https://example.org/feed.xml"
cover = content.spotify_art_path(SPOT)
os.makedirs(os.path.dirname(cover), exist_ok=True)
with open(cover, "wb") as f:
    f.write(b"\xff\xd8\xff\xe0" + b"0" * 200)
os.utime(cover, (1700000000, 1700000000))
logo = os.path.join(os.path.dirname(cover), "section-musikk.jpg")
with open(logo, "wb") as f:
    f.write(b"\xff\xd8\xff\xe0" + b"1" * 200)
os.utime(logo, (1700000500, 1700000500))
content._FEED_IMAGES[FEED] = "https://example.org/huge-3000px.jpg"

library.save_library(library.normalize_library({"sections": [
    {"name": "Musikk", "image": logo, "entries": [
        {"name": "Favoritter", "target": SPOT, "cache": -1},
        {"name": "Podden", "target": FEED}]}]}))

# 1. the versions ride along
lib = library.library_with_covers()
sec = lib["sections"][0]
a, b = sec["entries"]
assert a["image"] == cover and a["image_v"] == 1700000000, a
assert sec["image_v"] == 1700000500, sec
assert b["image"].startswith("https://") and "image_v" not in b, b
os.remove(cover)
gone = library.library_with_covers()["sections"][0]["entries"][0]
assert gone["image"] is None and "image_v" not in gone, gone
with open(cover, "wb") as f:
    f.write(b"\xff\xd8\xff\xe0" + b"2" * 300)
os.utime(cover, (1700009999, 1700009999))
assert library.library_with_covers()["sections"][0]["entries"][0]["image_v"] \
    == 1700009999, "a changed file is a new version"
print("1. /library: image_v for file covers and logos, none for a URL OK")

# 2. the route
daemon.artwork_allowed = lambda p: True
srv = ThreadingHTTPServer(("127.0.0.1", 0), daemon.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"


def cc(query):
    with urllib.request.urlopen(BASE + "/artwork?" + query, timeout=5) as r:
        assert r.status == 200 and r.read()
        return r.headers["Cache-Control"]


q = "path=" + urllib.parse.quote(cover)
assert cc(q + "&v=1700009999") == "max-age=31536000, immutable"
assert cc(q) == "max-age=3600", "no version named: as before"
assert cc(q + "&v=") == "max-age=3600", "an empty version is none"
print("2. /artwork: immutable with a version, an hour without OK")

# 3. the extras are never stored
doc = library.library_with_covers()
doc["sections"][0]["entries"][0]["new"] = True
clean = library.normalize_library(doc)
e = clean["sections"][0]["entries"][0]
assert not {"image", "image_v", "new"} & set(e), e
assert "image_v" not in clean["sections"][0], clean["sections"][0]
assert clean["sections"][0]["image"] == logo, "the logo's path IS stored"
print("3. a PUT of what GET gave stores no cover, version or new mark OK")

# 4-6. the real app.js
HARNESS = r"""
"use strict";
const fs = require("fs");
process.on("unhandledRejection", () => {});
global.fetch = async () => ({ ok: true, json: async () => ({}) });
const anything = new Proxy(function () {}, {
  get(t, p) {
    if (typeof p === "symbol" || p === "toString") return () => "";
    return anything;
  },
  apply() { return anything; },
  construct() { return anything; },
  set() { return true; },
});
global.document = anything;
global.window = global;
global.navigator = anything;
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
let src = fs.readFileSync(process.env.APPJS, "utf8");
src += "\n;globalThis.__t = { artSrc, entryKind, entryMeta, isFolded, setFolded, mergeSections };";
(0, eval)(src);
const t = globalThis.__t;
const E = (target, extra) => Object.assign(
  { id: "x", name: "n", target, order: "auto", cache: 0, resume: true }, extra);
console.log(JSON.stringify({
  file: t.artSrc("/var/cache/vibb/a b.jpg", 1700000000),
  noV: t.artSrc("/var/cache/vibb/a.jpg"),
  url: t.artSrc("https://example.org/huge.jpg", 5),
  none: t.artSrc(null, 5),
  kinds: ["https://open.spotify.com/album/1", "spotify:playlist:2",
          "storytel:series:3", "/home/vibb/media/Ronja",
          "https://radio.nrk.no/podkast/x", "https://example.org/feed.xml"]
    .map(t.entryKind),
  meta: [
    t.entryMeta(E("https://open.spotify.com/album/1", { cache: -1 })),
    t.entryMeta(E("https://open.spotify.com/album/1", { cache: 50, resume: false,
                                                       order: "oldest_first" })),
    t.entryMeta(E("https://open.spotify.com/album/1")),
    t.entryMeta(E("https://radio.nrk.no/podkast/x", { cache: 25, order: "oldest_first" })),
    t.entryMeta(E("https://example.org/feed.xml")),
    t.entryMeta(E("https://example.org/feed.xml", { cache: -1 })),
    t.entryMeta(E("/home/vibb/media/Ronja")),
    t.entryMeta(E("storytel:series:3", { cache: -1 })),
    t.entryMeta(E("storytel:series:3", { cache: 5 })),
  ],
  fold: (() => {
    const own = { id: "a" }, followed = { id: "b", spotify_user: "pappa" };
    const first = [t.isFolded(own), t.isFolded(followed)];
    t.setFolded(own, true); t.setFolded(followed, false);
    return first.concat([t.isFolded(own), t.isFolded(followed)]);
  })(),
  merge: (() => {
    const lib = () => ({ version: 1, sections: [
      { id: "a", name: "Sverre techno", image: "cover:aa",
        entries: [E("t1", { id: "1" }), E("t2", { id: "2" })] },
      { id: "b", name: "Sverre Techno", entries: [E("t3", { id: "3" })] },
      { id: "c", name: "Bøker", entries: [] },
    ] });
    const one = lib();
    const ok = t.mergeSections(one, "a", "b");
    const two = lib();
    two.sections[1].image = "cover:bb";
    t.mergeSections(two, "a", "b");
    const gone = lib();
    return { ok, one, keepsOwn: two.sections[0].image,
             gone: t.mergeSections(gone, "a", "zz"),
             goneSame: JSON.stringify(gone) === JSON.stringify(lib()),
             self: t.mergeSections(lib(), "a", "a") };
  })(),
}));
"""
APP = os.path.join(REPO, "pi", "web", "app.js")
try:
    r = subprocess.run(["node", "-e", HARNESS], env=dict(os.environ, APPJS=APP),
                       capture_output=True, text=True, timeout=30)
except FileNotFoundError:
    r = None
    print("4-6. SKIPPED — node not installed on this box (the app runs on "
          "the parent's phone, not the Pi)")
if r is not None:
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout.strip().splitlines()[-1])
    assert got["file"] == "/artwork?path=%2Fvar%2Fcache%2Fvibb%2Fa%20b.jpg&v=1700000000", got
    assert got["noV"] == "/artwork?path=%2Fvar%2Fcache%2Fvibb%2Fa.jpg"
    assert got["url"] is None and got["none"] is None, \
        "a cover on the internet is not the phone's to fetch"
    print("4. artSrc: a versioned address for a file, nothing for a URL OK")
    m = got["merge"]
    assert m["ok"] is True
    assert [x["id"] for x in m["one"]["sections"]] == ["b", "c"], m["one"]
    b = m["one"]["sections"][0]
    assert b["name"] == "Sverre Techno", "the other one keeps its name"
    assert [e["id"] for e in b["entries"]] == ["3", "1", "2"], \
        "the entries move to its end, in order, ids kept"
    assert b["image"] == "cover:aa", "it takes the picture when it has none"
    assert m["keepsOwn"] == "cover:bb", "its own picture wins"
    assert m["gone"] is False and m["goneSame"], \
        "a category gone under the sheet: nothing changes"
    assert m["self"] is False
    print("9. merge: entries move with their ids, name/picture rules OK")
    assert got["kinds"] == ["spotify", "spotify", "storytel", "local", "nrk",
                            "feed"], got["kinds"]
    assert got["meta"] == [
        "Spotify · downloads to the box",
        "Spotify · downloads to the box · from start",   # no order on Spotify
        "Spotify",
        "NRK · newest 25 kept · oldest first",
        "Podcast · streamed",
        "Podcast · all episodes kept",
        "Own files",
        "Storytel · all books",
        "Storytel · first 5 books"], got["meta"]
    print("5. the row's line: kind, then what was chosen OK")
    assert got["fold"] == [False, True, True, False], got["fold"]
    print("6. a followed category starts folded; this phone's choice wins OK")

# 7. markup and style
html = open(os.path.join(REPO, "pi", "web", "index.html"), encoding="utf-8").read()
for i in ("add-form", "add-section", "add-name", "add-target", "add-order",
          "add-cache", "add-resume", "section-names", "follow-form",
          "follow-user", "follow-section", "up-collection", "up-files",
          "btn-upload", "media-list", "storytel-shelf", "storytel-section",
          "btn-storytel-load", "sections", "btn-add-open", "add-sheet",
          "entry-sheet", "entry-sheet-body", "add-back", "add-title", "toast"):
    assert html.count(f'id="{i}"') == 1, f'id="{i}" x{html.count(chr(34) + i + chr(34))}'
lib_tab = html[html.index('<section id="tab-library"'):]
lib_tab = lib_tab[:lib_tab.index("</section>")]
assert "<form" not in lib_tab and 'class="card"' not in lib_tab, \
    "the library tab is the add button and the list — the forms are in the sheet"
assert "<dialog" not in html, \
    "a modal <dialog> is in the top layer, above the toast every save answers with"
css = open(os.path.join(REPO, "pi", "web", "style.css"), encoding="utf-8").read()
import re  # noqa: E402
z = lambda sel: int(re.search(r"z-index:\s*(\d+)",  # noqa: E731
                              css[css.index(sel):][:css[css.index(sel):].index("}")]).group(1))
assert z("#toast {") > z(".sheet-wrap {"), "the toast must show over a sheet"
assert "#tab-library [hidden]" in css and ".sheet [hidden]" in css, \
    "display:flex beats the hidden attribute unless told otherwise"
js = open(APP, encoding="utf-8").read()
assert 'im.loading = "lazy"' in js
assert "Date.now()" not in js[js.index("async function loadLibrary"):
                              js.index("function pickSectionLogo")], \
    "a logo address with the time in it is fetched again at every look"
print("7. ids kept, sheets are not <dialog>, toast on top, covers lazy OK")

# 8. a category can be renamed — every category
doc = library.load_library()
sec = doc["sections"][0]
kept_id = sec["id"]
sec["name"] = "Sanger vi liker"
clean = library.normalize_library(doc)
assert clean["sections"][0]["id"] == kept_id == "musikk", clean["sections"][0]
assert clean["sections"][0]["image"] == logo, "the picture is the id's, not the name's"
fn = js[js.index("function openSection(s)"):]
fn = fn[:fn.index("\n}\n")]
assert 'field(T("Category name"), name)' in fn
assert "x.id === s.id" in fn and "t.name = v" in fn, "renamed by id, through saveLibrary"
assert "x.id !== s.id" in fn and "toLowerCase() === v.toLowerCase()" in fn, \
    "two categories with one name are refused: adding finds a category by name"
i = fn.index('field(T("Category name"), name)')
assert "spotify_user" not in fn[fn.index("const name"):i], \
    "a followed category is renamed like any other"
pane = js[js.index("function showPane(name)"):]
pane = pane[:pane.index("\n}\n")]
assert "isStorytel(y.target)" in pane and '$("#storytel-section").value = home.name' in pane, \
    "the Storytel picker proposes the category the books are in, whatever it is called"
ask = js[js.index("function askMerge("):]
ask = ask[:ask.index("\n}\n")]
i = ask.index("s.spotify_user || other.spotify_user")
assert i < ask.index("saveLibrary"), "a followed category is never merged"
assert "mergeSections(lib, s.id, other.id)" in ask, "merged by id, through saveLibrary"
assert "askMerge(s, other, name, ask)" in fn, "a taken name asks to merge"
print("8. any category renames (id and picture stay); Storytel follows it OK")

print("\nall pwa_library_rows checks passed")
