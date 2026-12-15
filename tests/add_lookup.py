#!/usr/bin/env python3
"""The Add sheet finds the name of a pasted link.

The parent used to type the name by hand. Now the box looks it up
(GET /lookup?target=) and the app fills the name field, so adding is
paste, category, Add.

The lookup makes the BOX fetch an address somebody hands it, so it is
privileged exactly like /expand?target= — and it is asked by a person
who is waiting, so it is one request on a budget.

box
 1. each kind: Spotify (oEmbed: name and cover from one answer, the
    cover where the library looks for it), NRK (psapi), a feed (the
    channel title from the top of the feed), a folder (its name, no
    network). A Spotify SHOW gets no name: its oEmbed title is an
    episode's.
 2. the token gate: no token or a wrong one -> 401, nothing fetched,
    and no word on whether a folder exists.
 3. a target the link form cannot add -> 400, nothing fetched.
 4. a failed fetch -> 502 at once; an offline box -> 502 without
    fetching; a source that never finishes -> 502 when the budget is
    spent; the server lives on.
app (the real app.js under node)
 5. a paste asks at once, typing asks once after a pause, and the name
    and the cover's address land in the form.
 6. a name the parent typed is never overwritten — not before the
    lookup, not while it runs; the box's own guess goes when its link
    goes, or when the sheet is closed or the form sent.
 7. nothing fails loudly: no toast, and an unlinked phone asks nothing.
markup
 8. the hint is inside the form, its ids are unique, its words are in
    the dictionary.

The internet is faked: content._get for Spotify and NRK, a server on
127.0.0.1 for the feed (a feed's own address IS what the box fetches).
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
CACHE = tempfile.mkdtemp()
os.environ["VIBB_STATE"] = TMP
os.environ["VIBB_CACHE"] = CACHE
os.environ["VIBB_RUN"] = TMP
os.environ["VIBB_LIBRARY"] = os.path.join(TMP, "lib.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(TMP, "api-token")
os.environ.pop("VIBB_OFFLINE", None)
sys.path.insert(0, os.path.join(REPO, "pi"))

import daemon  # noqa: E402
from vibb import content, library, token  # noqa: E402

TOKEN = token.ensure()

# --- the faked internet ---------------------------------------------------
OEMBED = "https://open.spotify.com/oembed?url="
THUMB = "https://i.scdn.co/image/mosaic123"
PSAPI = "https://psapi.nrk.no"
FETCHED = []          # every address content._get was asked for
ANSWERS = {}          # address -> bytes | Exception | callable
ONLINE = [True]


def fake_get(url, timeout=8):
    FETCHED.append(url)
    assert timeout <= content.LOOKUP_REQUEST_S, \
        f"a lookup request may wait {content.LOOKUP_REQUEST_S}s, not {timeout}"
    a = ANSWERS.get(url)
    if a is None:
        raise urllib.error.URLError(f"the test has no answer for {url}")
    if callable(a):
        a = a()
    if isinstance(a, Exception):
        raise a
    return a


def oembed(share, title, thumb=THUMB, **more):
    ANSWERS[OEMBED + urllib.parse.quote(share, safe="")] = json.dumps(
        dict({"title": title, "thumbnail_url": thumb}, **more)).encode()


REAL_ONLINE = content._online
content._get = fake_get
content._online = lambda: ONLINE[0]
ANSWERS[THUMB] = b"\xff\xd8\xff\xe0" + b"0" * 64   # not a real jpeg: kept as is

FEED_HITS = []
RELEASE = threading.Event()
FEED_XML = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n'
    b'<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">'
    b"<channel>\n<itunes:title>not this one</itunes:title>\n"
    b"<image><title>nor the picture's</title><url>https://x/i.jpg</url></image>\n"
    b"<title>  Eventyr\n     for de sm\xc3\xa5 </title>\n"
    + b"".join(b"<item><title>Episode %d</title><enclosure url=\"https://x/%d.mp3\"/>"
               b"<description>%s</description></item>\n" % (i, i, b"x" * 900)
               for i in range(600))
    + b"</channel></rss>\n")
assert len(FEED_XML) > 2 * content.LOOKUP_FEED_BYTES, "the feed must be cut off"


class FakeHost(BaseHTTPRequestHandler):
    """What a feed address can turn out to be."""

    def log_message(self, *a):
        pass

    def do_GET(self):
        FEED_HITS.append(self.path)
        self.send_response(200)
        self.end_headers()
        try:
            if self.path == "/feed.xml":
                self.wfile.write(FEED_XML)
            elif self.path == "/page":
                self.wfile.write(b"<!doctype html><html><head><title>A page"
                                 b"</title></head><body>hi</body></html>")
            elif self.path == "/stream":    # a radio stream: never ends
                self.wfile.write(b"\xff\xfb\x90\x00" * 1024)
                while not RELEASE.wait(0.05):
                    self.wfile.write(b"\xff\xfb\x90\x00" * 256)
            elif self.path == "/drip.xml":  # opens like a feed, never ends,
                # and never lets a socket timeout fire
                self.wfile.write(b'<?xml version="1.0"?><rss><channel><!--'
                                 + b"-" * 3000)
                while not RELEASE.wait(0.1):
                    self.wfile.write(b"-")
                    self.wfile.flush()
        except OSError:
            pass


host = ThreadingHTTPServer(("127.0.0.1", 0), FakeHost)
threading.Thread(target=host.serve_forever, daemon=True).start()
HOST = f"http://127.0.0.1:{host.server_address[1]}"

srv = ThreadingHTTPServer(("127.0.0.1", 0), daemon.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"


def lookup(target, tok=TOKEN):
    """(status, json, seconds)."""
    req = urllib.request.Request(
        BASE + "/lookup?target=" + urllib.parse.quote(target, safe=""))
    if tok:
        req.add_header("X-Vibb-Token", tok)
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read()), time.monotonic() - t0
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read()), time.monotonic() - t0


# 1. each kind ---------------------------------------------------------------
PL = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=abc"
oembed(PL, "Today’s Top Hits")
st, got, _ = lookup("  " + PL + " ")      # as pasted
cover = content.spotify_art_path(PL)
assert st == 200 and got["name"] == "Today’s Top Hits" \
    and got["kind"] == "spotify", got
assert got["image"] == cover and os.path.exists(cover), \
    "the cover is where the library looks for it, so the new row has it"
assert got["image_v"] == int(os.stat(cover).st_mtime), got
assert FETCHED == [OEMBED + urllib.parse.quote(PL, safe=""), THUMB], FETCHED
assert content.collection_image(PL) == cover
FETCHED.clear()
st, got, _ = lookup(PL)
assert got["image"] == cover and len(FETCHED) == 1, \
    f"a cover the box has is not fetched again: {FETCHED}"

FETCHED.clear()
URI = "spotify:album:4aawyAB9vmqN3uQ7FjRGTy"
oembed("https://open.spotify.com/album/4aawyAB9vmqN3uQ7FjRGTy", "Global  Warming\n")
st, got, _ = lookup(URI)
assert st == 200 and got["name"] == "Global Warming", got
assert got["image"] == content.spotify_art_path(URI), got

SHOW = "https://open.spotify.com/show/4rOoJ6Egrf8K2IrywzwOMk"
oembed(SHOW, "#2592 - Taylor McMahon",
       iframe_url="https://open.spotify.com/embed/show/4rOoJ6Egrf8K2IrywzwOMk/video")
st, got, _ = lookup(SHOW)
assert st == 200 and got["name"] is None and got["kind"] == "spotify", \
    f"a show's oEmbed title is an EPISODE's — no name beats a wrong one: {got}"
assert got["image"] == content.spotify_art_path(SHOW), "its cover still comes"

SHORT = "https://spotify.link/AbCdEf"     # what it is shows only in the answer
oembed(SHORT, "An episode", iframe_url="https://open.spotify.com/embed/show/x")
assert lookup(SHORT)[1]["name"] is None
oembed(SHORT, "A list", iframe_url="https://open.spotify.com/embed/playlist/x")
assert lookup(SHORT)[1]["name"] == "A list"

# the cover is best effort: without it the name still comes
NOCOVER = "https://open.spotify.com/album/nocover1"
oembed(NOCOVER, "Uten bilde", thumb="https://i.scdn.co/image/gone")
st, got, _ = lookup(NOCOVER)
assert st == 200 and got["name"] == "Uten bilde" and got["image"] is None, got
oembed("https://open.spotify.com/album/plainhttp", "X", thumb="http://10.0.0.1/a.jpg")
FETCHED.clear()
st, got, _ = lookup("https://open.spotify.com/album/plainhttp")
assert got["image"] is None and len(FETCHED) == 1, \
    f"only an https cover is fetched: {FETCHED}"
st, got, _ = lookup("spotify:user:pappa:collection")   # Liked Songs: no share link
assert st == 200 and got == {"name": None, "kind": "spotify", "image": None}, got
print("1a. Spotify: name and cover from one oEmbed answer; a show gets no "
      "name OK")

FETCHED.clear()
series = lambda title: json.dumps(  # noqa: E731
    {"series": {"titles": {"title": title, "subtitle": "long"}},
     "_embedded": {"episodes": []}}).encode()
preplay = lambda title: json.dumps(  # noqa: E731
    {"preplay": {"titles": {"title": title, "subtitle": "s"}}}).encode()
ANSWERS[PSAPI + "/radio/catalog/podcast/hele_historien"] = series("Hele historien")
ANSWERS[PSAPI + "/radio/catalog/series/radioresepsjonen"] = series("Radioresepsjonen")
ANSWERS[PSAPI + "/playback/metadata/podcast/l_dcb5e8e1"] = preplay("Drapet (1:3)")
ANSWERS[PSAPI + "/playback/metadata/program/MUHR62002720"] = preplay("Radioresepsjonen")
for target, name, asked in (
        ("https://radio.nrk.no/podkast/hele_historien", "Hele historien",
         "/radio/catalog/podcast/hele_historien"),
        ("https://radio.nrk.no/serie/radioresepsjonen/", "Radioresepsjonen",
         "/radio/catalog/series/radioresepsjonen"),
        ("https://radio.nrk.no/podkast/hele_historien/l_dcb5e8e1", "Drapet (1:3)",
         "/playback/metadata/podcast/l_dcb5e8e1"),
        ("https://radio.nrk.no/serie/radioresepsjonen/MUHR62002720",
         "Radioresepsjonen", "/playback/metadata/program/MUHR62002720")):
    FETCHED.clear()
    st, got, _ = lookup(target)
    assert st == 200 and got == {"name": name, "kind": "nrk", "image": None}, \
        (target, got)
    assert FETCHED == [PSAPI + asked], f"one psapi request: {FETCHED}"
FETCHED.clear()
st, got, _ = lookup("https://radio.nrk.no/direkte/p1")
assert got == {"name": "NRK P1", "kind": "nrk", "image": None} and not FETCHED, \
    f"live radio has the box's own name, and nothing to ask: {got} {FETCHED}"
# a cover the box already has for the show rides along; an address does not
os.makedirs(os.path.join(CACHE, "hele_historien"))
nrk_cover = os.path.join(CACHE, "hele_historien", "cover.jpg")
open(nrk_cover, "wb").write(b"\xff\xd8\xff\xe0")
assert lookup("https://radio.nrk.no/podkast/hele_historien")[1]["image"] == nrk_cover
with open(os.path.join(CACHE, "catalog-series-radioresepsjonen.json"), "w") as f:
    json.dump({"fetched_at": 0, "image": "https://gfx.nrk.no/3000px.jpg",
               "episodes": []}, f)
assert lookup("https://radio.nrk.no/serie/radioresepsjonen")[1]["image"] is None, \
    "a cover on the internet is not the phone's to fetch"
# a show with a picture: fetched to where _catalog_image looks, 300 px
# (owner 2026-12-15: the vibb server never syncs, so it had none)
import io as _io  # noqa: E402
from PIL import Image as _Image  # noqa: E402
_buf = _io.BytesIO()
_Image.new("RGB", (600, 600), (9, 9, 9)).save(_buf, "JPEG")
SQ = "https://gfx.nrk.no/med_bilde_sq.jpg"
ANSWERS[PSAPI + "/radio/catalog/podcast/med_bilde"] = json.dumps(
    {"series": {"titles": {"title": "Med bilde"},
                "squareImage": [{"url": SQ, "width": 300}]}}).encode()
ANSWERS[SQ] = _buf.getvalue()
FETCHED.clear()
st, got, _ = lookup("https://radio.nrk.no/podkast/med_bilde")
want = os.path.join(CACHE, "med_bilde", "cover.jpg")
assert got["image"] == want and FETCHED[-1] == SQ, (got, FETCHED)
assert _Image.open(want).size == (300, 300)
FETCHED.clear()
assert lookup("https://radio.nrk.no/podkast/med_bilde")[1]["image"] == want
assert SQ not in FETCHED, "a cover already there is not fetched again"
print("1b. NRK: podcast, series, one episode from one psapi request; live "
      "radio from none; a show's picture fetched once OK")

FETCHED.clear()
st, got, took = lookup(HOST + "/feed.xml")
assert st == 200 and got == {"name": "Eventyr for de små", "kind": "feed",
                             "image": None}, got
# the channel's picture is fetched once, best effort, to where the sync
# keeps it (owner 2026-12-15: the vibb server lists but never syncs, so
# an RSS show added there had no cover); this fake answers nothing
assert FEED_HITS == ["/feed.xml"] and FETCHED == ["https://x/i.jpg"], \
    (FEED_HITS, FETCHED)
assert content._feed_head_image(
    b'<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">'
    b'<channel><title>T</title><itunes:image href="https://c/ch.jpg"/>'
    b'<item><itunes:image href="https://c/ep.jpg"/></item>') == \
    "https://c/ch.jpg"
assert content._feed_head_image(
    b"<rss><channel><item><image><url>https://c/ep.jpg</url></image>"
    b"</item>") is None, "an episode's picture is not the show's"
assert content._feed_head_image(b"\x00 not xml") is None
head = content._feed_head(HOST + "/feed.xml", 5)
assert len(head) == content.LOOKUP_FEED_BYTES < len(FEED_XML), \
    "the top of the feed is enough — the rest is not read"
assert content._feed_title(b"<rss><channel><item><title>Ep</title></item>") is None
assert content._feed_title(b"\x00\x01 not xml") is None
st, got, took = lookup(HOST + "/stream")
assert st == 200 and got["name"] is None and got["kind"] == "feed" and took < 3, \
    f"a stream is not read until it ends (it never does): {got} after {took:.1f}s"
st, got, _ = lookup(HOST + "/page")
assert st == 200 and got["name"] is None, got
print("1c. a feed: the channel title from its first "
      f"{content.LOOKUP_FEED_BYTES >> 10} kB; a stream or a page: no name, "
      "at once OK")

folder = os.path.join(TMP, "media", "Ronja Røverdatter")
os.makedirs(folder)
open(os.path.join(folder, "cover.jpg"), "wb").write(b"\xff\xd8\xff\xe0")
FETCHED.clear()
FEED_HITS.clear()
ONLINE[0] = False                         # a folder needs no internet
st, got, _ = lookup(folder + "/")
assert st == 200 and got == {"name": "Ronja Røverdatter", "kind": "local",
                             "image": None}, got
assert not FETCHED and not FEED_HITS
library.save_library(library.normalize_library({"sections": [
    {"name": "Bøker", "entries": [{"name": "Ronja", "target": folder}]}]}))
st, got, _ = lookup(folder)
assert got["image"] == os.path.join(folder, "cover.jpg") and got["image_v"], \
    f"once /artwork may serve the folder's cover, it is named: {got}"
ONLINE[0] = True
print("1d. a folder: its name, no network; its cover only when /artwork "
      "would serve it OK")

# 2. the token gate ----------------------------------------------------------
FETCHED.clear()
FEED_HITS.clear()
for target in (PL, "https://radio.nrk.no/podkast/hele_historien",
               HOST + "/feed.xml", folder, "/no/such/folder", "storytel:series:1",
               "nonsense", ""):
    st, got, _ = lookup(target, tok=None)
    assert st == 401 and got["code"] == "token_required", (target, st, got)
    assert "name" not in got and "kind" not in got, got
    st, got, _ = lookup(target, tok="ZZZZZZZZZZZZZZZZ")
    assert st == 401 and got["code"] == "token_invalid", (target, st, got)
assert not FETCHED and not FEED_HITS, \
    f"an unlinked caller made the box fetch: {FETCHED} {FEED_HITS}"
st, got, _ = lookup(PL, tok=token.grouped(TOKEN).lower())
assert st == 200 and got["name"], "the token as a person types it works too"
print("2. no token / a wrong token: 401, nothing fetched, nothing said about "
      "folders OK")

# 3. targets the link form cannot add ----------------------------------------
FETCHED.clear()
FEED_HITS.clear()
for target in ("", "   ", "nonsense", "storytel:series:123",
               "ftp://example.org/feed.xml", "file:///etc/passwd",
               "javascript:alert(1)", "gopher://127.0.0.1:70/",
               "HTTP://example.org/feed.xml",
               "https://example.org/a b.xml",
               "https://example.org/feed.xml\nHost: evil",
               "https://open.spotify.com/user/pappa",
               "https://open.spotify.com/",
               "http://evil.example/?u=open.spotify.com/playlist/abc",
               "https://evil.example/spotify.link/x",
               "spotify:nonsense:abc", "spotify:playlist:abc:def",
               "/no/such/folder", os.path.join(folder, "cover.jpg"),
               HOST + "/feed.xml?" + "x" * 2100):
    st, got, _ = lookup(target)
    assert st == 400 and got.get("error"), (target, st, got)
assert not FETCHED and not FEED_HITS, (FETCHED, FEED_HITS)
assert content.lookup_kind(HOST + "/feed.xml") == "feed"
print("3. anything the box cannot play, Storytel, a missing folder: 400, "
      "nothing fetched OK")

# 4. failures ---------------------------------------------------------------
BAD = "https://open.spotify.com/playlist/0000000000000000000000"
bad_url = OEMBED + urllib.parse.quote(BAD, safe="")
for answer, says in (
        (urllib.error.HTTPError(bad_url, 404, "Not Found", {}, None), "HTTP 404"),
        (urllib.error.URLError(TimeoutError("timed out")), "timed out"),
        (urllib.error.URLError(OSError("unreachable")), "spotify"),
        (b"<html>not json</html>", "spotify"),
        (b"[1, 2]", "spotify")):
    ANSWERS[bad_url] = answer
    st, got, took = lookup(BAD)
    assert st == 502 and says in got["error"] and took < 2, (answer, st, got, took)
    assert len(got["error"]) < 60, got
ANSWERS[PSAPI + "/radio/catalog/podcast/finnes_ikke"] = urllib.error.HTTPError(
    "x", 404, "Not Found", {}, None)
st, got, took = lookup("https://radio.nrk.no/podkast/finnes_ikke")
assert st == 502 and took < 2, (st, got, took)
ANSWERS[PSAPI + "/radio/catalog/podcast/tom"] = b'{"series": null}'
st, got, _ = lookup("https://radio.nrk.no/podkast/tom")
assert st == 200 and got["name"] is None, got
st, got, took = lookup("http://127.0.0.1:9/feed.xml")   # nothing listens there
assert st == 502 and took < 2, (st, got, took)

FETCHED.clear()
FEED_HITS.clear()
ONLINE[0] = False
for target in (PL, "https://radio.nrk.no/podkast/hele_historien", HOST + "/feed.xml"):
    st, got, took = lookup(target)
    assert st == 502 and got["error"] == "no internet" and took < 2, (st, got, took)
assert not FETCHED and not FEED_HITS, "an offline box asks nobody"
ONLINE[0] = True
os.environ["VIBB_OFFLINE"] = "1"          # the box's own probe, travel switch on
content._online = REAL_ONLINE
st, got, took = lookup(PL)
assert st == 502 and got["error"] == "no internet" and took < 1 and not FETCHED, \
    (st, got, took, FETCHED)
content._online = lambda: ONLINE[0]
os.environ.pop("VIBB_OFFLINE", None)
print("4a. a failed fetch: 502 at once, with a short reason; an offline box: "
      "502, nothing asked OK")

content.LOOKUP_BUDGET_S = 1.0
HANG = "https://open.spotify.com/playlist/hangs"
ANSWERS[OEMBED + urllib.parse.quote(HANG, safe="")] = \
    lambda: (RELEASE.wait(30), b"{}")[1]
st, got, took = lookup(HANG)
assert st == 502 and got["error"] == "timed out" and 0.8 < took < 2.5, (st, got, took)
st, got, took = lookup(HOST + "/drip.xml")
assert st == 502 and got["error"] == "timed out" and 0.8 < took < 2.5, \
    f"a feed that drips for ever is left after the budget: {st} {got} {took:.1f}s"
content.LOOKUP_BUDGET_S = 8.0
assert content.LOOKUP_BUDGET_S <= 8 and content.LOOKUP_REQUEST_S <= 8
with urllib.request.urlopen(BASE + "/status", timeout=5) as r:
    assert r.status == 200, "the server must have lived through all of it"
st, got, _ = lookup(PL)
assert st == 200 and got["name"], got
RELEASE.set()
print("4b. a source that never finishes: 502 when the budget (1 s here, 8 s "
      "on the box) is spent; the server lives on OK")

# 5-7. the real app.js -------------------------------------------------------
HARNESS = r"""
"use strict";
const fs = require("fs");
process.on("unhandledRejection", () => {});
const anything = new Proxy(function () {}, {
  get(t, p) {
    if (typeof p === "symbol" || p === "toString") return () => "";
    return anything;
  },
  apply() { return anything; },
  construct() { return anything; },
  set() { return true; },
});
// the few elements this is about are real enough to hold a value
function el() {
  const base = {
    value: "", hidden: true, textContent: "", src: "", _l: {},
    addEventListener(type, fn) { (base._l[type] = base._l[type] || []).push(fn); },
    removeAttribute(a) { base[a] = ""; },
    fire(type, ev) {
      return Promise.all((base._l[type] || []).map((fn) => fn(ev || {})));
    },
  };
  return new Proxy(base, {
    get: (t, p) => (p in t ? t[p] : anything),
    set: (t, p, v) => { t[p] = v; return true; },
  });
}
const els = {};
for (const id of ["add-target", "add-name", "add-hint", "add-hint-img",
                  "add-hint-text", "add-section", "add-form", "btn-add-open",
                  "add-order", "add-cache", "add-resume", "toast"]) els["#" + id] = el();
els["#add-order"].value = "auto";
els["#add-cache"].value = "0";
els["#add-resume"].value = "1";
global.document = new Proxy(function () {}, {
  get(t, p) {
    if (p === "querySelector") return (sel) => els[sel] || anything;
    return anything[p];
  },
});
global.window = global;
global.navigator = anything;
const store = { "vibb.token": "TESTTOKEN0000001" };
global.localStorage = {
  getItem: (k) => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); },
  removeItem: (k) => { delete store[k]; },
};
// time stands still until the test moves it
let timers = [], nextId = 1;
global.setTimeout = (fn, ms) => { timers.push({ id: nextId, fn, ms: ms || 0 }); return nextId++; };
global.clearTimeout = (id) => { timers = timers.filter((x) => x.id !== id); };
global.setInterval = () => 0;
global.clearInterval = () => {};
const pass = (ms) => {
  const due = timers.filter((x) => x.ms <= ms);
  timers = timers.filter((x) => x.ms > ms);
  due.forEach((x) => x.fn());
};
const settle = async () => { for (let i = 0; i < 20; i++) await new Promise(setImmediate); };

const calls = [];
let reply = null, held = [];
global.fetch = async (path, opts) => {
  opts = opts || {};
  calls.push({ path, method: opts.method || "GET", headers: opts.headers || {},
               body: opts.body });
  let r;
  if (path.startsWith("/lookup")) {
    r = reply || await new Promise((res) => held.push(res));
  } else if (path === "/library") {
    r = { status: 200, body: opts.body ? JSON.parse(opts.body)
                                       : { version: 1, sections: [] } };
  } else {
    r = { status: 200, body: {} };
  }
  return { ok: r.status < 400, status: r.status, statusText: "",
           json: async () => r.body };
};
const lookups = () => calls.filter((c) => c.path.startsWith("/lookup"));

let src = fs.readFileSync(process.env.APPJS, "utf8");
src += "\n;globalThis.__t = { closeSheets, setToken, setLIB: (v) => { LIB = v; } };";
(0, eval)(src);
const t = globalThis.__t;
timers = [];
calls.length = 0;

const target = els["#add-target"], name = els["#add-name"], toast = els["#toast"];
const hint = els["#add-hint"], htext = els["#add-hint-text"], himg = els["#add-hint-img"];
const ok = (name, image, image_v) =>
  ({ status: 200, body: { name, kind: "spotify", image: image || null, image_v } });
const SPOT = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=a&b=c";
const NRK = "https://radio.nrk.no/podkast/hele_historien";
const out = {};

(async () => {
  // 5. a paste: at once. The browser sends paste, then input, later change.
  reply = ok("Today’s Top Hits", "/var/cache/vibb/spotify-art/a b.jpg", 1700000000);
  target.fire("paste"); target.value = "  " + SPOT + " "; target.fire("input");
  out.pasteBefore = lookups().length;
  pass(0); await settle();
  out.paste = { n: lookups().length, path: lookups()[0].path,
                token: lookups()[0].headers["X-Vibb-Token"], name: name.value,
                hint: htext.textContent, hintHidden: hint.hidden,
                img: himg.src, imgHidden: himg.hidden };
  pass(400); await settle(); target.fire("change"); await settle();
  out.pasteOnce = lookups().length;

  // typing: one question, after the pause — and the old link's name goes
  reply = { status: 502, body: { error: "no internet" } };
  target.value = NRK.slice(0, -3); target.fire("input");
  target.value = NRK; target.fire("input");
  out.typing = { before: lookups().length, pending: timers.map((x) => x.ms) };
  pass(399); await settle();
  out.typing.early = lookups().length;
  pass(400); await settle();
  out.typing.after = lookups().length;
  out.failed = { name: name.value, hint: htext.textContent, hintHidden: hint.hidden,
                 imgHidden: himg.hidden, toast: toast.textContent, toastHidden: toast.hidden };

  // 6. a typed name: not even asked about
  name.value = "Mammas liste"; reply = ok("The box's name");
  target.value = SPOT; target.fire("change"); await settle();
  out.typed = { asked: lookups().length - out.typing.after, name: name.value,
                hintHidden: hint.hidden };

  // typed while the box was asking
  name.value = ""; reply = null;
  target.value = SPOT + "1"; target.fire("change"); await settle();
  out.asking = { hint: htext.textContent, hintHidden: hint.hidden };
  name.value = "Typed meanwhile";
  held.shift()(ok("The box's name")); await settle();
  out.meanwhile = { name: name.value, hint: htext.textContent };

  // closing the sheet: the guess goes, the link stays, and opening asks again
  name.value = ""; reply = ok("Guess");
  target.value = SPOT + "2"; target.fire("change"); await settle();
  out.guess = name.value;
  t.closeSheets();
  out.closed = { name: name.value, target: target.value, hintHidden: hint.hidden };
  const n0 = lookups().length;
  els["#btn-add-open"].fire("click"); await settle();
  out.reopened = { asked: lookups().length - n0, name: name.value };
  // an answer that arrives after the sheet closed is dropped
  reply = null;
  target.value = SPOT + "3"; target.fire("change"); await settle();
  out.cleared = name.value;
  t.closeSheets();
  held.shift()(ok("Too late")); await settle();
  out.late = { name: name.value, hintHidden: hint.hidden };

  // the own-audio button fills both fields itself: not ours to touch
  reply = ok("A"); target.value = SPOT + "4"; target.fire("change"); await settle();
  target.value = "/home/vibb/media/Ronja"; name.value = "Ronja";
  const n1 = lookups().length;
  target.fire("change"); await settle();
  out.own = { asked: lookups().length - n1, name: name.value };
  out.quiet = { toast: toast.textContent, toastHidden: toast.hidden };

  // sending the form: added under the found name, then nothing is remembered
  t.setLIB({ version: 1, sections: [] });
  name.value = ""; reply = ok("Found name");
  target.value = SPOT + "5"; target.fire("change"); await settle();
  els["#add-section"].value = "Musikk";
  await els["#add-form"].fire("submit", { preventDefault() {} }); await settle();
  const put = calls.filter((c) => c.method === "PUT" && c.path === "/library").pop();
  out.sent = { entry: put && JSON.parse(put.body).sections[0].entries[0],
               name: name.value, target: target.value, toast: toast.textContent,
               hintHidden: hint.hidden };
  name.value = "Found name";            // typed by hand this time
  reply = ok("Another"); target.value = NRK; target.fire("change"); await settle();
  out.afterSend = name.value;

  // 7. a token the box no longer knows: quiet, and from then on unlinked
  toast.textContent = ""; toast.hidden = true;
  name.value = ""; target.value = "";
  target.fire("change"); await settle();
  reply = { status: 401, body: { error: "not linked", code: "token_invalid" } };
  target.value = SPOT + "6"; target.fire("change"); await settle();
  out.stale = { name: name.value, hintHidden: hint.hidden, toast: toast.textContent,
                token: store["vibb.token"] || "" };
  const n2 = lookups().length;
  reply = ok("Never asked");
  target.fire("paste"); target.value = SPOT + "7"; target.fire("input");
  pass(0); await settle(); pass(400); await settle();
  target.fire("change"); await settle();
  out.unlinked = { asked: lookups().length - n2, name: name.value,
                   hintHidden: hint.hidden, toast: toast.textContent,
                   toastHidden: toast.hidden };
  // not a link: nothing to ask
  t.setToken("TESTTOKEN0000001");
  const n3 = lookups().length;
  for (const v of ["Barnesanger", "htt", "https://", "spotify:", "storytel:series:1", ""]) {
    target.value = v; target.fire("change"); await settle();
  }
  out.notLinks = lookups().length - n3;
  target.value = "/home/vibb/media/Min bok"; reply = { status: 200,
    body: { name: "Min bok", kind: "local", image: null } };
  target.fire("change"); await settle();
  out.folder = { name: name.value, path: lookups().pop().path };
  console.log(JSON.stringify(out));
})();
"""
APP = os.path.join(REPO, "pi", "web", "app.js")
try:
    r = subprocess.run(["node", "-e", HARNESS], env=dict(os.environ, APPJS=APP),
                       capture_output=True, text=True, timeout=60)
except FileNotFoundError:
    r = None
    print("5-7. SKIPPED — node not installed on this box (the app runs on "
          "the parent's phone, not the Pi)")
if r is not None:
    assert r.returncode == 0 and r.stdout.strip(), r.stderr
    got = json.loads(r.stdout.strip().splitlines()[-1])
    SPOT = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=a&b=c"
    assert got["pasteBefore"] == 0, "the field has the text only after the event"
    p = got["paste"]
    assert p["n"] == 1 and p["path"] == "/lookup?target=" + urllib.parse.quote(
        SPOT, safe="~()*!'"), f"the whole link, trimmed, as ONE parameter: {p}"
    assert p["token"] == "TESTTOKEN0000001", "the lookup carries the token"
    assert p["name"] == "Today’s Top Hits" and not p["hintHidden"] \
        and p["hint"] == "Found: Today’s Top Hits", p
    assert p["img"] == ("/artwork?path=%2Fvar%2Fcache%2Fvibb%2Fspotify-art"
                        "%2Fa%20b.jpg&v=1700000000") and not p["imgHidden"], p
    assert got["pasteOnce"] == 1, \
        "a paste is also an input and a change — it is still one question"
    print("5a. a paste asks at once, once; the name and the cover land in "
          "the form OK")
    ty = got["typing"]
    assert ty["before"] == 1 and ty["pending"] == [400] and ty["early"] == 1 \
        and ty["after"] == 2, f"typing: one question, 400 ms after the last key: {ty}"
    f = got["failed"]
    assert f["name"] == "", \
        "the first link's name must not stay on the second link"
    assert f["hint"] == "No name found — type one yourself" and not f["hintHidden"] \
        and f["imgHidden"], f
    assert f["toast"] == "" and f["toastHidden"], f"a failed lookup is no toast: {f}"
    print("5b. typing asks once after a pause; a failed lookup is one quiet "
          "line, and the old name is gone OK")
    assert got["typed"] == {"asked": 0, "name": "Mammas liste", "hintHidden": True}, \
        f"a typed name is not even asked about: {got['typed']}"
    assert got["asking"] == {"hint": "Looking up the name …", "hintHidden": False}
    assert got["meanwhile"] == {"name": "Typed meanwhile",
                                "hint": "Found: The box's name"}, \
        f"typed while the box was asking — it stays: {got['meanwhile']}"
    print("6a. a typed name is never overwritten, before or during a lookup OK")
    assert got["guess"] == "Guess"
    assert got["closed"] == {"name": "", "target": SPOT + "2", "hintHidden": True}, \
        got["closed"]
    assert got["reopened"] == {"asked": 1, "name": "Guess"}, got["reopened"]
    assert got["cleared"] == "" and got["late"] == {"name": "", "hintHidden": True}, \
        f"an answer for a closed sheet is dropped: {got['late']}"
    assert got["own"] == {"asked": 0, "name": "Ronja"}, \
        f"the own-audio button's name is the parent's choice: {got['own']}"
    s = got["sent"]
    assert s["entry"]["name"] == "Found name" and s["entry"]["target"] == SPOT + "5", s
    assert s["name"] == "" and s["target"] == "" and s["hintHidden"], s
    assert got["afterSend"] == "Found name", \
        "after sending, the same words typed by hand are the parent's"
    print("6b. closing the sheet or sending the form forgets the box's guess; "
          "the own-audio flow is left alone OK")
    assert got["quiet"] == {"toast": "", "toastHidden": True}, got["quiet"]
    assert got["stale"] == {"name": "", "hintHidden": True, "toast": "", "token": ""}, \
        got["stale"]
    assert got["unlinked"] == {"asked": 0, "name": "", "hintHidden": True,
                               "toast": "", "toastHidden": True}, \
        f"an unlinked phone asks nothing and is told nothing: {got['unlinked']}"
    assert got["notLinks"] == 0, "only a link or a path is looked up"
    assert got["folder"] == {
        "name": "Min bok",
        "path": "/lookup?target=%2Fhome%2Fvibb%2Fmedia%2FMin%20bok"}, got["folder"]
    print("7. no toast from any of it; an unlinked phone asks nothing OK")

# 8. markup ------------------------------------------------------------------
html = open(os.path.join(REPO, "pi", "web", "index.html"), encoding="utf-8").read()
form = html[html.index('<form id="add-form">'):]
form = form[:form.index("</form>")]
for i in ("add-hint", "add-hint-img", "add-hint-text"):
    assert html.count(f'id="{i}"') == 1 and f'id="{i}"' in form, i
assert form.index('id="add-target"') < form.index('id="add-name"') \
    < form.index('id="add-hint"') < form.index('id="add-section"'), \
    "link, name, the quiet line, category"
assert 'id="add-hint" class="add-hint" hidden' in form, "nothing shows until asked"
css = open(os.path.join(REPO, "pi", "web", "style.css"), encoding="utf-8").read()
assert ".add-hint {" in css and ".sheet [hidden]" in css
i18n = open(os.path.join(REPO, "pi", "web", "i18n.js"), encoding="utf-8").read()
js = open(APP, encoding="utf-8").read()
for key in ("Looking up the name …", "Found: {name}",
            "No name found — type one yourself"):
    assert f'T("{key}"' in js and f'"{key}":' in i18n, key
block = js[js.index("async function addLookupRun"):js.index('$("#add-form").addEventListener')]
assert "toast(" not in block, "the lookup never toasts"
print("8. the hint is in the form, hidden, between name and category; its "
      "words are translated OK")

print("\nall add_lookup checks passed")
