#!/usr/bin/env python3
"""The box tells the phone app how much of each library entry is really on
it (GET /library/status), and the entry's row and sheet say so.

AM-174's row could only say what was CHOSEN ("Spotify · downloads to the
box"): the app was not told how much was there. Now it is — from local
state only, and only what the box knows.

box (pi/vibb/library.py: library_status)
 1. Spotify under soloistd, read from the sidecar's OWN files (written
    here by the sidecar's own code): done, partial, an order whose end is
    not known, nothing yet, the download off (a count, or nothing).
 2. a Spotify show is never "done": `walked` + `unsure`.
 3. a list the sweep has parked (AM-172) — and not one whose park ran out,
    nor one whose download is off.
 4. ledger rows that no longer count: another cache, a month old, a
    cache made smaller, a row from the older ledger.
 5. state files missing or corrupt: say less, never crash.
 6. go-librespot has no ledger: nothing about Spotify at all.
 7. podcasts and NRK: the wanted episodes whose file is there.
 8. Storytel: the first N books; own files: the audio in the folder.
 9. "downloading" is what the sweep is fetching this moment.
10. cheap: one answer kept a few seconds, a new one after a save, and not
    one connection opened anywhere — an unresolved short link included.
11. the route answers without a token, with counts and states only.
12. the sidecar's rules repeated in library.py are the sidecar's.
app (the real app.js under node, in English and in Norwegian)
13. the row's line for each of the above; without a status, as before.
14. the sentence in the entry's sheet.
15. the rows are drawn first, filled in when the box answers, and go back
    to the chosen line when it does not.
16. the danger colour is in the stylesheet; nothing asks on a timer.
"""
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
CACHE = tempfile.mkdtemp()
RUN = tempfile.mkdtemp()
SOLO_DATA = tempfile.mkdtemp()
SOLO_CACHE = tempfile.mkdtemp()
MEDIA = tempfile.mkdtemp()
os.environ["VIBB_STATE"] = TMP
os.environ["VIBB_CACHE"] = CACHE
os.environ["VIBB_RUN"] = RUN
os.environ["VIBB_LIBRARY"] = os.path.join(TMP, "lib.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(TMP, "api-token")
os.environ["VIBB_SETTINGS"] = os.path.join(TMP, "settings.json")
os.environ["VIBB_GO_UNIT"] = "vibb-soloistd"
os.environ["VIBB_GO_API"] = "http://127.0.0.1:9"          # nothing may ask it
os.environ["VIBB_SOLOIST_DATA"] = os.environ["STATE_DIRECTORY"] = SOLO_DATA
os.environ["VIBB_SOLOIST_CACHE_DIR"] = os.environ["CACHE_DIRECTORY"] = SOLO_CACHE
sys.path.insert(0, os.path.join(REPO, "pi"))

import daemon  # noqa: E402
import soloistd  # noqa: E402
from vibb import content, library, storytel  # noqa: E402

LOGS = []
library.log = LOGS.append
soloistd.log = lambda *a: None

# every connection anything opens from here on is written down (10.)
CONNECTS = []
_connect = socket.socket.connect


def _watched(self, addr):
    CONNECTS.append(addr)
    return _connect(self, addr)


socket.socket.connect = _watched

# --- the sidecar's own files, written by the sidecar's own code ------------
eng = soloistd.ENGINE
eng.cache_id = eng._ensure_cache_id()
eng.z_mb, eng.build = 20 * 1024, "soloist 2.0.0.5"
assert soloistd.STORE_DIR == library.SOLOIST_STORE
assert soloistd.CACHE_ID_FILE == library.SOLOIST_CACHE_ID


def remember(uri, n, complete, kind="track"):
    rows = [{"uri": f"spotify:{kind}:{uri.split(':')[2]}x{i}",
             "track": {"name": f"nr {i}"}} for i in range(n)]
    eng._remember(uri, rows, True, complete=complete)
    return [r["uri"] for r in rows]


def ledger(uri, warmed, result, complete=True, **more):
    e = eng._ledger_entry(uri)
    e.update(warmed=list(warmed), result=result, complete=complete,
             warmed_at=time.time(), verified_at=time.time())
    e.update(more)
    eng._ledger_save()


def link(uri):
    _s, kind, ident = uri.split(":")
    return f"https://open.spotify.com/{kind}/{ident}"


DONE, PART, OPEN, NEW = ("spotify:playlist:done45", "spotify:album:part32",
                         "spotify:playlist:open10", "spotify:playlist:new0")
OFF, OFFNONE = "spotify:playlist:off12", "spotify:playlist:offnone"
SHOW, SHOWPART, NOPE = "spotify:show:show5", "spotify:show:show2of5", "spotify:show:nope"
ledger(DONE, remember(DONE, 45, True), "done")
ledger(PART, remember(PART, 32, True)[:20], "partial")
ledger(OPEN, remember(OPEN, 10, False), "budget", complete=False)
ledger(OFF, remember(OFF, 12, True), "done")
ledger(SHOW, remember(SHOW, 5, True, "episode"), "done")
ledger(SHOWPART, remember(SHOWPART, 5, True, "episode")[:2], "partial")

# --- podcasts, NRK, Storytel, own files ------------------------------------
FEED, FEED3, NOLIST, NOTHING, STREAM = (
    f"https://example.org/{n}.xml" for n in ("feed", "three", "nolist", "nothing", "stream"))


def feed(url, n, have, listing=True):
    d = os.path.join(CACHE, content.feed_key(url))
    os.makedirs(d, exist_ok=True)
    items = [[f"{url}/ep{i}.mp3", f"Episode {i}", None] for i in range(n)]   # newest first
    if listing:
        with open(os.path.join(d, "feed.json"), "w") as f:
            json.dump({"image": None, "items": items}, f)
    for i in have:
        open(os.path.join(d, content._feed_episode_id(items[i][0]) + ".mp3"), "wb").close()
    return d, items


d, items = feed(FEED, 12, list(range(8)) + [11])     # 8 of the newest 10, and an old one
open(os.path.join(d, content._feed_episode_id(items[8][0]) + ".mp3.part"), "wb").close()
open(os.path.join(d, "cover.jpg"), "wb").close()
feed(FEED3, 3, [0, 1, 2])
feed(NOLIST, 2, [0, 1], listing=False)

NRK_POD, NRK_SERIES = "https://radio.nrk.no/podkast/barnetimen", "https://radio.nrk.no/serie/karsten"
with open(os.path.join(CACHE, "catalog-barnetimen.json"), "w") as f:      # oldest first
    json.dump({"fetched_at": time.time(), "image": None,
               "episodes": [{"id": f"l_{i}", "title": f"t{i}", "url": "u"} for i in range(1, 7)]}, f)
os.makedirs(os.path.join(CACHE, "barnetimen"))
for i in (1, 5, 6):                                   # newest 3 wanted: 4, 5, 6
    open(os.path.join(CACHE, "barnetimen", f"l_{i}.mp3"), "wb").close()
with open(os.path.join(CACHE, "catalog-series-karsten.json"), "w") as f:
    json.dump({"fetched_at": time.time(), "image": None,
               "episodes": [{"id": f"MSUI{i}", "title": f"t{i}", "url": "u"} for i in range(4)]}, f)
os.makedirs(os.path.join(CACHE, "karsten"))
for i in range(4):
    open(os.path.join(CACHE, "karsten", f"MSUI{i}.m4a"), "wb").close()

BOOKS = "storytel:series:123"
storytel.write_shelf(BOOKS, "Bøkene", [{"consumable_id": f"c{i}", "title": f"Bok {i}"}
                                        for i in range(1, 6)])
for i in (1, 2, 5):                                   # the first 3 wanted: 1, 2, 3
    open(storytel.book_path(BOOKS, f"c{i}"), "wb").close()
assert content.cache_key_for(BOOKS) == os.path.basename(storytel.cache_dir(BOOKS))

FOLDER, EMPTY, GONE = (os.path.join(MEDIA, n) for n in ("Ronja", "Tom", "Borte"))
os.makedirs(FOLDER)
os.makedirs(EMPTY)
for i in range(18):
    open(os.path.join(FOLDER, f"{i:02d}.MP3" if i % 2 else f"{i:02d}.m4b"), "wb").close()
for other in ("cover.jpg", ".vibb-meta.json", "notes.txt", "19.mp3.part"):
    open(os.path.join(FOLDER, other), "wb").close()

ENTRIES = [
    ("done", link(DONE), -1), ("part", link(PART), 1), ("open", OPEN, -1),
    ("new", link(NEW), -1), ("off", link(OFF), 0), ("offnone", link(OFFNONE), 0),
    ("show", link(SHOW), -1), ("showpart", link(SHOWPART), -1), ("nope", link(NOPE), -1),
    ("short", "https://spotify.link/AbCdEf", -1),
    ("feed", FEED, 10), ("feed3", FEED3, 5), ("nolist", NOLIST, 5),
    ("nothing", NOTHING, 5), ("stream", STREAM, 0),
    ("nrk", NRK_POD, 3), ("serie", NRK_SERIES, -1),
    ("books", BOOKS, 3), ("folder", FOLDER, 0), ("empty", EMPTY, 0), ("gone", GONE, 0)]


def save(entries=ENTRIES, **change):
    library.save_library(library.normalize_library({"sections": [{"name": "Alt", "entries": [
        {"id": i, "name": i.title(), "target": t, "cache": change.get(i, c)}
        for i, t, c in entries]}]}))


def status():
    library._STATUS["val"] = None            # each look is a fresh one
    return library.library_status()["entries"]


save()
S = status()

# 1. Spotify under soloistd
assert S["done"] == {"unit": "songs", "have": 45, "want": 45, "state": "done"}, S["done"]
assert S["part"] == {"unit": "songs", "have": 20, "want": 32, "state": "partial"}, S["part"]
assert S["open"] == {"unit": "songs", "have": 10, "state": "partial"}, \
    "an order whose end no pass has seen has no total"
assert S["new"] == {"unit": "songs", "have": 0, "state": "none"}, S["new"]
assert S["off"] == {"unit": "songs", "count": 12}, "the download off: the length, no more"
assert "offnone" not in S, "nothing known is nothing said"
print("1. Spotify: done, partial, an open-ended order, nothing yet, the download off OK")

# 2. a show
assert S["show"] == {"unit": "episodes", "have": 5, "want": 5, "state": "walked",
                     "unsure": True}, S["show"]
assert S["showpart"] == {"unit": "episodes", "have": 2, "want": 5, "state": "partial",
                         "unsure": True}, S["showpart"]
print("2. a Spotify show is walked and unsure, never done OK")

# 3. parked
for _ in range(library.WARM_STRIKES):
    library._warm_strike(NOPE, "Vitser", "no track")
assert library._warm_parked(NOPE)
S = status()
park = S["nope"].pop("parked")
assert S["nope"] == {"unit": "episodes", "state": "parked", "have": 0, "unsure": True}, S["nope"]
assert park["rounds"] == library.WARM_STRIKES and park["what"] == "no track"
assert library.WARM_PARK_S - 60 < park["retry_s"] <= library.WARM_PARK_S, park
for _ in range(library.WARM_STRIKES):
    library._warm_strike(PART, "Halv", "partial (20 warmed)")
p = status()["part"]
assert p["state"] == "parked" and (p["have"], p["want"]) == (20, 32), \
    "a parked list still says how far it got"
assert p["parked"]["what"] == "partial"
d = library._strikes()
d[PART]["at"] = time.time() - library.WARM_PARK_S - 5
d[OFF] = {"n": 9, "what": "stalled", "at": time.time()}
library._strikes_save(d)
S = status()
assert S["part"]["state"] == "partial" and "parked" not in S["part"], "the park ran out"
assert S["off"] == {"unit": "songs", "count": 12}, "the download is off: nothing is parked"
d = library._strikes()
del d[PART], d[OFF]
library._strikes_save(d)
print("3. a parked list: its rounds, when it is asked again, what it has; "
      "not after the park, not with the download off OK")

# 4. rows that no longer count
whole = status()["done"]


def with_row(uri, **change):
    """One look with the ledger row changed on disk, then put back."""
    path = os.path.join(library.SOLOIST_STORE, "ledger.json")
    was = open(path).read()
    d = json.loads(was)
    d[uri].update(change)
    with open(path, "w") as f:
        json.dump(d, f)
    try:
        return status()
    finally:
        with open(path, "w") as f:
            f.write(was + " ")          # another size: never the cached parse
        assert status()["done"] == whole


gone = {"unit": "songs", "have": 0, "want": 45, "state": "none"}
assert with_row(DONE, cache_id="another-cache")["done"] == gone
assert with_row(DONE, warmed_at=time.time() - library.LEDGER_TTL_S - 60)["done"] == gone
with open(os.environ["VIBB_SETTINGS"], "w") as f:
    json.dump({"spotify_cache_gb": 5}, f)          # the cache was made smaller
assert status()["done"] == gone
os.remove(os.environ["VIBB_SETTINGS"])
old = with_row(DONE, v=1)
assert old["done"] == {"unit": "songs", "have": 45, "state": "partial"}, \
    "an older ledger's 'complete' was one window: the rows stand, the total does not"
assert "off" not in with_row(OFF, v=1), "... nor does its count"
assert with_row(DONE, result="stalled")["done"]["state"] == "partial"
assert status()["done"] == whole
print("4. another cache, a month old, a smaller cache, an older ledger: said as less OK")

# 5. missing and corrupt state
LEDGER = os.path.join(library.SOLOIST_STORE, "ledger.json")
good = open(LEDGER).read()
for junk in ("{not json", "[1, 2]", ""):
    with open(LEDGER, "w") as f:
        f.write(junk)
    S = status()
    assert not {"done", "part", "open", "new", "show"} & set(S), (junk, sorted(S))
    assert S["feed"]["have"] == 8 and S["folder"]["have"] == 18, "the rest is untouched"
with open(LEDGER, "w") as f:
    f.write("{not json")
for _ in range(library.WARM_STRIKES):
    library._warm_strike(DONE, "Hel", "stalled")
assert status()["done"] == {"unit": "songs", "state": "parked", "parked": {
    "rounds": 3, "what": "stalled", "retry_s": status()["done"]["parked"]["retry_s"]}}, \
    "parked is the sweep's own state: known without the ledger"
library._warm_cleared(DONE)
os.remove(LEDGER)
S = status()
assert S["done"] == S["new"] == {"unit": "songs", "have": 0, "state": "none"}, \
    "no ledger at all: no pass has run, nothing is here — that IS known"
assert "off" not in S
with open(LEDGER, "w") as f:
    f.write(good)
order = soloistd._order_path(DONE)
was = open(order).read()
with open(order, "w") as f:
    f.write('{"uri": 1, "tracks": "x"')
assert status()["done"] == {"unit": "songs", "have": 45, "state": "partial"}, \
    "no readable order: what is warmed, no total"
with open(order, "w") as f:
    f.write(was)
os.rename(library.SOLOIST_CACHE_ID, library.SOLOIST_CACHE_ID + ".x")
S = status()
assert "done" not in S and S["new"]["state"] == "none", \
    "warmed rows that cannot be held against a cache are not counted either way"
os.rename(library.SOLOIST_CACHE_ID + ".x", library.SOLOIST_CACHE_ID)
with open(library.WARM_STRIKE_FILE, "w") as f:
    f.write("][")
with open(os.path.join(CACHE, content.feed_key(FEED), "feed.json"), "r+") as f:
    listing = f.read()
    f.seek(0)
    f.write("<html>")
S = status()
assert S["done"] == whole
assert S["feed"] == {"unit": "episodes", "have": 9, "state": "partial"}, \
    "no readable listing: the files that are there, no total"
with open(os.path.join(CACHE, content.feed_key(FEED), "feed.json"), "w") as f:
    f.write(listing)
os.remove(library.WARM_STRIKE_FILE)
os.remove(os.path.join(TMP, "lib.json"))
assert status() == {}, "no library: no entries"
save()
assert not [m for m in LOGS if "library status" in m], LOGS    # no entry tripped
print("5. a ledger, an order, a cache id, a listing, the strikes, the library — "
      "missing or corrupt: less is said, nothing breaks OK")

# 6. the other engine
library._paths.GO_UNIT = "go-librespot"
S = status()
assert not [i for i, t, _c in ENTRIES if library.is_spotify(t) and i in S], \
    "go-librespot keeps no ledger: its 'queued' never meant 'here' (AM-99)"
assert S["feed"]["have"] == 8 and S["books"]["have"] == 2
library._paths.GO_UNIT = "vibb-soloistd"
print("6. go-librespot: nothing is said about Spotify OK")

# 7. podcasts and NRK
S = status()
assert S["feed"] == {"unit": "episodes", "have": 8, "want": 10, "state": "partial"}, S["feed"]
assert S["feed3"] == {"unit": "episodes", "have": 3, "want": 3, "state": "done"}, \
    "newest 5 of a feed with 3: all three is all of it"
assert S["nolist"] == {"unit": "episodes", "have": 2, "state": "partial"}
assert S["nothing"] == {"unit": "episodes", "have": 0, "state": "none"}
assert "stream" not in S, "streamed: nothing of it is kept"
assert S["nrk"] == {"unit": "episodes", "have": 2, "want": 3, "state": "partial"}, \
    "NRK's catalog is oldest first: the newest 3 are its last 3"
assert S["serie"] == {"unit": "episodes", "have": 4, "want": 4, "state": "done"}, S["serie"]
save(feed=-1)
assert status()["feed"] == {"unit": "episodes", "have": 9, "want": 12, "state": "partial"}
save()
print("7. podcasts and NRK: the wanted episodes whose file is there; "
      "a .part is not a file OK")

# 8. Storytel and own files
assert S["books"] == {"unit": "books", "have": 2, "want": 3, "state": "partial"}, \
    "the FIRST 3 books: one further on does not count"
save(books=-1)
assert status()["books"] == {"unit": "books", "have": 3, "want": 5, "state": "partial"}
os.rename(os.path.join(storytel.cache_dir(BOOKS), "shelf.json"),
          os.path.join(storytel.cache_dir(BOOKS), "shelf.x"))
assert status()["books"] == {"unit": "books", "have": 3, "state": "partial"}
os.rename(os.path.join(storytel.cache_dir(BOOKS), "shelf.x"),
          os.path.join(storytel.cache_dir(BOOKS), "shelf.json"))
save()
assert S["folder"] == {"unit": "files", "have": 18, "state": "done"}, S["folder"]
assert S["empty"] == {"unit": "files", "have": 0, "state": "none"}
assert S["gone"] == {"unit": "files", "state": "missing"}
assert S["folder"]["have"] == len(content.expand_entries(FOLDER)), \
    "the count is the list the player makes of the folder"
print("8. Storytel: the first N books on disk; own files: the audio in the folder, "
      "or that it is missing OK")

# 9. downloading = what the sweep is fetching this very moment
SEEN = {}


def child(args, mod=None):
    SEEN["during"] = status()
    return True


library._sync_one = library._marks_now(child)
library._sync_one(["sync-feed", FEED, "10"])
assert SEEN["during"]["feed"].get("active") is True
assert not [i for i, st in SEEN["during"].items() if st.get("active") and i != "feed"]
library._sync_one(["sync", BOOKS, "3"], mod=storytel.__file__)
assert SEEN["during"]["books"].get("active") is True
library._sync_one(["sync-feed", FEED3, "5"])
assert "active" not in SEEN["during"]["feed3"], "all of it is here: nothing is downloading"
assert library._NOW["sync"] is None and not [1 for st in status().values() if st.get("active")]


def boom(args, mod=None):
    raise OSError("no")


try:
    library._marks_now(boom)(["sync-feed", FEED, "10"])
except OSError:
    pass
assert library._NOW["sync"] is None, "a child that dies leaves nothing 'downloading'"

library.BUSY_CHECK = lambda: False
library.WARM_START = None
library.WARM_POLL_S = 0.01
library.spotify.go = lambda path, timeout=5, body=None: json.dumps({"queued": True}).encode()
POLLS = []


def health():
    POLLS.append(status())
    return {"warming": {"uri": PART} if len(POLLS) < 2 else None,
            "warm_done": {PART: "aborted", OPEN: "aborted", DONE: "aborted"}}


library._warm_health = health
library._warm_entries([(PART, "Halv", link(PART)), (OPEN, "Åpen", OPEN), (DONE, "Hel", link(DONE))])
during = POLLS[0]
assert during["part"]["active"] is True and during["open"]["active"] is True
assert "active" not in during["done"], "asked for again, but it is all here"
assert "active" not in during["new"], "not in this pass"
assert library._NOW["warm"] == frozenset()
library._NOW["warm"] = frozenset([PART])         # a pass that died without a word
os.utime(library._radio.WARMING_FILE, (time.time() - 3600,) * 2)
assert "active" not in status()["part"], "... is not 'downloading' once the marker is stale"
library._NOW["warm"] = frozenset()
del LOGS[:]
print("9. 'downloading': the sync child's own entry, the lists of the running pass — "
      "and nothing once they end OK")

# 10. cheap and local
library._STATUS["val"] = None
first = library.library_status()
calls = []
real_listdir = os.listdir
os.listdir = lambda *a: calls.append(a) or real_listdir(*a)
assert library.library_status() is first and not calls, "inside the TTL: the same answer, no I/O"
save(new=0)
assert library.library_status() is not first, "a save is seen at once"
assert "new" not in library.library_status()["entries"]
save()
kept, library.STATUS_TTL_S = library.STATUS_TTL_S, 0.0
a = library.library_status()
assert library.library_status() is not a, "past the TTL: read again"
library.STATUS_TTL_S = kept
os.listdir = real_listdir
assert 1 <= kept <= 30
assert "short" not in status(), "a short link nobody has resolved: not resolved here"
library.spotify._SHORTLINKS["https://spotify.link/AbCdEf"] = link(DONE)
assert status()["short"] == whole, "... one already resolved in this process is used"
del library.spotify._SHORTLINKS["https://spotify.link/AbCdEf"]
assert CONNECTS == [], f"the status opened a connection: {CONNECTS}"
src = open(os.path.join(REPO, "pi", "vibb", "library.py"), encoding="utf-8").read()
body = src[src.index("# --- what is on the box, per entry"):src.index("# --- static files + artwork")]
for banned in ("urlopen", "spotify.go(", "to_uri(", "expand_entries", "_catalog(", "subprocess",
               "os.walk", "snapshot(", "_warm_health", "bookshelf"):
    assert banned not in body, f"library_status must stay local: {banned}"
print("10. one answer for a few seconds, a new one after a save, no connection anywhere, "
      "no short link resolved OK")

# 11. the route
srv = ThreadingHTTPServer(("127.0.0.1", 0), daemon.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"
assert daemon.REQUIRE_TOKEN, "the gate is on in this test"
daemon._log_denial = lambda *a: None
library._STATUS["val"] = None
with urllib.request.urlopen(BASE + "/library/status", timeout=5) as r:     # no token
    assert r.status == 200
    raw = r.read().decode()
got = json.loads(raw)
assert set(got) == {"entries"} and got["entries"] == status()
assert set(got["entries"]) == {i for i, _t, _c in ENTRIES} - {"offnone", "stream", "short"}
for secret in ([t for _i, t, _c in ENTRIES] + [TMP, CACHE, MEDIA, SOLO_DATA, SOLO_CACHE,
               "spotify:", "http", "/", eng.cache_id, "Episode", "nr 1", "Bok"]):
    assert secret not in raw, f"the answer names {secret!r}"
ALLOWED = {"unit", "have", "want", "count", "state", "active", "unsure", "parked"}
assert not [k for st in got["entries"].values() for k in st if k not in ALLOWED]
for method in ("POST", "PUT"):
    req = urllib.request.Request(BASE + "/library/status", data=b"{}", method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=5)
        raise AssertionError(f"{method} /library/status was let through")
    except urllib.error.HTTPError as exc:
        assert exc.code == 401, exc.code
head = open(os.path.join(REPO, "pi", "daemon.py"), encoding="utf-8").read()
assert "GET  /library/status" in head.split('"""')[1], "the route list names it"
print("11. GET /library/status: no token needed, counts and states only — no path, "
      "uri or title; POST and PUT are refused OK")

# 12. the sidecar's rules, repeated
assert library.LEDGER_V == soloistd.LEDGER_V
assert library.LEDGER_TTL_S == soloistd.WARM_LEDGER_TTL_S
assert os.path.basename(soloistd._order_path(DONE)) == \
    "order-" + hashlib.sha1(DONE.encode()).hexdigest()[:12] + ".json"
from vibb import backup, sysinfo  # noqa: E402
assert 'os.environ.get("VIBB_SOLOIST_DATA", "/var/lib/vibb-soloist")' in src
assert 'os.environ.get("VIBB_SOLOIST_CACHE_DIR", "/var/cache/vibb-soloist")' in src
assert backup.SOLOIST_DATA == SOLO_DATA and sysinfo.spotify_cache_dir() == SOLO_CACHE, \
    "the same two directories the backup and the disk figures read"
unit = open(os.path.join(REPO, "pi", "spotify-engine.sh"), encoding="utf-8").read()
assert "StateDirectory=vibb-soloist" in unit and "CacheDirectory=vibb-soloist" in unit
print("12. the ledger version, its age limit, the order file's name and the two "
      "directories are the sidecar's own OK")

# 13-15. the real app.js
for _ in range(library.WARM_STRIKES):
    library._warm_strike(NOPE, "Vitser", "no track")
for _ in range(library.WARM_STRIKES):
    library._warm_strike(OPEN, "Åpen", "stalled")
S = status()
assert S["nope"]["state"] == "parked" and S["open"]["state"] == "parked"
LIB = library.load_library()
BY_ID = {e["id"]: e for e in LIB["sections"][0]["entries"]}
ACTIVE = {"part": dict(status()["part"], active=True),
          "feed": dict(S["feed"], active=True)}
S2 = dict(S, open=dict(S["open"]))           # the open-ended list, were it not parked
del S2["open"]["parked"]
S2["open"]["state"] = "partial"
CASES = ([[BY_ID[i], S.get(i), False] for i, _t, _c in ENTRIES]
         + [[BY_ID[i], st, False] for i, st in ACTIVE.items()]
         + [[BY_ID["open"], S2["open"], False],
            [BY_ID["open"], dict(S2["open"], active=True), False],
            [dict(BY_ID["done"], resume=False), S["done"], False],
            [dict(BY_ID["nrk"], order="oldest_first"), S["nrk"], False],
            [BY_ID["nope"], S["nope"], True],                      # in a followed category
            [BY_ID["done"], {"unit": "songs", "have": 1, "want": 1, "state": "done"}, False],
            [BY_ID["feed3"], {"unit": "episodes", "have": 1, "want": 1, "state": "done"}, False],
            [BY_ID["nope"], dict(S["nope"], parked={"rounds": 3, "retry_s": 3600}), False],
            [BY_ID["done"], {"oddity": 1}, False],                 # a newer box's unknown keys
            [BY_ID["feed"], {"unit": "episodes"}, False]])
NAMES = ([i for i, _t, _c in ENTRIES] + ["part+", "feed+", "open/plain", "open+", "done/start",
         "nrk/oldest", "nope/locked", "one", "one-ep", "nope/soon", "odd", "odd-feed"])

HARNESS = r"""
"use strict";
const fs = require("fs");
process.on("unhandledRejection", () => {});
let ANSWER = { ok: true, json: async () => ({}) };
const ASKED = [];
global.fetch = async (path) => { ASKED.push(path); return ANSWER; };
const anything = new Proxy(function () {}, {
  get(t, p) {
    if (typeof p === "symbol" || p === "toString") return () => "";
    return anything;
  },
  apply() { return anything; },
  construct() { return anything; },
  set() { return true; },
});
// just enough of a page to hold a row: what is made, and what is in it
const MADE = [];
function make(tag) {
  const cls = new Set();
  const el = {
    tag, dataset: {}, kids: [], own: "",
    classList: { toggle: (c, on) => (on ? cls.add(c) : cls.delete(c)),
                 add: (c) => cls.add(c), contains: (c) => cls.has(c) },
    get textContent() { return this.own + this.kids.map((k) => k.textContent).join(""); },
    set textContent(v) { this.own = String(v); this.kids = []; },
    appendChild(k) { this.kids.push(k); return k; },
    append(...ks) { this.kids.push(...ks); },
    addEventListener() {}, setAttribute() {},
  };
  MADE.push(el);
  return el;
}
global.document = new Proxy(function () {}, {
  get(t, p) {
    if (p === "createElement") return make;
    if (p === "querySelectorAll") {
      return (sel) => (sel === "#sections small[data-entry]"
        ? MADE.filter((el) => el.tag === "small" && el.dataset.entry) : anything);
    }
    return anything[p];
  },
  set() { return true; },
});
global.window = global;
global.navigator = anything;
const store = process.env.LANG_PICK === "no" ? { "vibb.lang": "no" } : {};
global.localStorage = {
  getItem: (k) => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); },
  removeItem: (k) => { delete store[k]; },
};
const timers = [];
global.setTimeout = () => 0;
global.setInterval = (fn, ms) => { timers.push(String(fn)); return 0; };
global.clearTimeout = () => {};
global.clearInterval = () => {};
if (process.env.LANG_PICK === "no") global.VIBB_I18N = require(process.env.I18N);
let src = fs.readFileSync(process.env.APPJS, "utf8");
src += "\n;globalThis.__t = { entryMeta, entryTrouble, onBoxSentence, entryRow, "
     + "loadLibraryStatus, setLib: (l) => { LIB = l; }, status: () => LIB_STATUS };";
(0, eval)(src);
const t = globalThis.__t;
const cases = JSON.parse(process.env.CASES);
const lib = JSON.parse(process.env.LIB);
const answer = JSON.parse(process.env.STATUS);
(async () => {
  const out = {
    meta: cases.map(([e, st]) => t.entryMeta(e, st || undefined)),
    bare: cases.map(([e]) => t.entryMeta(e)),
    trouble: cases.map(([e, st]) => !!t.entryTrouble(e, st || undefined)),
    sheet: cases.map(([e, st, locked]) => t.onBoxSentence(e, st || undefined, locked)),
  };
  // the rows first, the box's answer after
  t.setLib(lib);
  const sec = lib.sections[0];
  sec.entries[0].new = true;
  MADE.length = 0;
  sec.entries.forEach((e) => t.entryRow(e, sec));
  const metas = () => MADE.filter((el) => el.tag === "small" && el.dataset.entry);
  const read = () => metas().map((m) => [m.dataset.entry, m.textContent,
                                         m.classList.contains("trouble")]);
  out.drawn = read();
  ASKED.length = 0;
  ANSWER = { ok: true, json: async () => answer };
  await t.loadLibraryStatus();
  out.asked = ASKED.slice();
  out.filled = read();
  ANSWER = { ok: false, status: 404, statusText: "Not Found",
             json: async () => ({ error: "not found" }) };
  await t.loadLibraryStatus();
  out.older = read();
  ANSWER = { ok: true, json: async () => answer };
  await t.loadLibraryStatus();
  global.fetch = async () => { throw new TypeError("Failed to fetch"); };
  await t.loadLibraryStatus();
  out.offline = read();
  out.left = Object.keys(t.status()).length;
  out.timers = timers.filter((f) => /loadLibrary|library\/status/.test(f)).length;
  console.log(JSON.stringify(out));
})();
"""
APP = os.path.join(REPO, "pi", "web", "app.js")


def run(lang):
    env = dict(os.environ, APPJS=APP, I18N=os.path.join(REPO, "pi", "web", "i18n.js"),
               LANG_PICK=lang, CASES=json.dumps(CASES), LIB=json.dumps(LIB),
               STATUS=json.dumps({"entries": S}))
    r = subprocess.run(["node", "-e", HARNESS], env=env, capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


try:
    EN, NO = run("en"), run("no")
except FileNotFoundError:
    EN = NO = None
    print("13-15. SKIPPED — node not installed on this box (the app runs on "
          "the parent's phone, not the Pi)")

WANT_ROW = {
    "done":    ("Spotify · 45 songs · downloaded", "Spotify · 45 sanger · lastet ned"),
    "part":    ("Spotify · 20 of 32 songs on the box", "Spotify · 20 av 32 sanger på boksen"),
    "part+":   ("Spotify · downloading 20 of 32", "Spotify · laster ned 20 av 32"),
    "open":    ("Spotify · the download does not finish — on hold",       # parked above
                "Spotify · nedlastingen blir ikke ferdig — satt på vent"),
    "open/plain": ("Spotify · 10 songs on the box so far",
                   "Spotify · 10 sanger på boksen så langt"),
    "open+":   ("Spotify · downloading — 10 so far", "Spotify · laster ned — 10 så langt"),
    "new":     ("Spotify · not downloaded yet", "Spotify · ikke lastet ned ennå"),
    "off":     ("Spotify · 12 songs", "Spotify · 12 sanger"),
    "offnone": ("Spotify", "Spotify"),
    "show":    ("Spotify · 5 episodes · downloads to the box", "Spotify · 5 episoder · lastes ned"),
    "showpart": ("Spotify · 5 episodes · not finished downloading",
                 "Spotify · 5 episoder · ikke ferdig lastet ned"),
    "nope":    ("Spotify · the box does not get it — download on hold",
                "Spotify · boksen får den ikke — nedlastingen er satt på vent"),
    "short":   ("Spotify · downloads to the box", "Spotify · lastes ned"),
    "feed":    ("Podcast · newest 10 kept · 8 of 10 on the box",
                "Podkast · nyeste 10 lagres · 8 av 10 på boksen"),
    "feed+":   ("Podcast · newest 10 kept · downloading 8 of 10",
                "Podkast · nyeste 10 lagres · laster ned 8 av 10"),
    "feed3":   ("Podcast · newest 5 kept · all 3 on the box",
                "Podkast · nyeste 5 lagres · alle 3 på boksen"),
    "nolist":  ("Podcast · newest 5 kept · 2 on the box", "Podkast · nyeste 5 lagres · 2 på boksen"),
    "nothing": ("Podcast · newest 5 kept · not downloaded yet",
                "Podkast · nyeste 5 lagres · ikke lastet ned ennå"),
    "stream":  ("Podcast · streamed", "Podkast · strømmes"),
    "nrk":     ("NRK · newest 3 kept · 2 of 3 on the box", "NRK · nyeste 3 lagres · 2 av 3 på boksen"),
    "nrk/oldest": ("NRK · newest 3 kept · 2 of 3 on the box · oldest first",
                   "NRK · nyeste 3 lagres · 2 av 3 på boksen · eldste først"),
    "serie":   ("NRK · all episodes kept · all 4 on the box",
                "NRK · alle episoder lagres · alle 4 på boksen"),
    "books":   ("Storytel · first 3 books · 2 of 3 on the box",
                "Storytel · de første 3 bøkene · 2 av 3 på boksen"),
    "folder":  ("18 files", "18 filer"),
    "empty":   ("0 files", "0 filer"),
    "gone":    ("Own files · the folder is not on the box", "Egne filer · mappa finnes ikke på boksen"),
    "done/start": ("Spotify · 45 songs · downloaded · from start",
                   "Spotify · 45 sanger · lastet ned · fra start"),
    "nope/locked": ("Spotify · the box does not get it — download on hold",
                    "Spotify · boksen får den ikke — nedlastingen er satt på vent"),
    "nope/soon": ("Spotify · the download does not finish — on hold",
                  "Spotify · nedlastingen blir ikke ferdig — satt på vent"),
    "one":     ("Spotify · 1 song · downloaded", "Spotify · 1 sang · lastet ned"),
    "one-ep":  ("Podcast · newest 5 kept · on the box", "Podkast · nyeste 5 lagres · på boksen"),
    "odd":     ("Spotify · downloads to the box", "Spotify · lastes ned"),
    "odd-feed": ("Podcast · newest 10 kept", "Podkast · nyeste 10 lagres"),
}
WANT_SHEET = {
    "done":    ("On the box: 45 of 45 songs.", "45 av 45 sanger ligger på boksen."),
    "part":    ("On the box: 20 of 32 songs.", "20 av 32 sanger ligger på boksen."),
    "part+":   ("Downloading now. On the box: 20 of 32 songs.",
                "Laster ned nå. 20 av 32 sanger ligger på boksen."),
    "open":    ("The download has stopped before the end 3 times in a row. The box tries "
                "again in 7 days. Turning the download off and on makes it ask sooner. "
                "On the box so far: 10 songs.",
                "Nedlastingen har stoppet før den var ferdig 3 ganger på rad. Boksen prøver "
                "igjen om 7 dager. Slår du nedlastingen av og på, spør den før. "
                "10 sanger ligger på boksen så langt."),
    "open/plain": ("On the box so far: 10 songs.", "10 sanger ligger på boksen så langt."),
    "new":     ("Nothing of it is on the box yet.", "Ingenting av den ligger på boksen ennå."),
    "off": ("", ""), "offnone": ("", ""), "short": ("", ""), "stream": ("", ""),
    "show":    ("The box has been through 5 of 5 episodes. It cannot tell whether long "
                "episodes are whole on it.",
                "Boksen har gått gjennom 5 av 5 episoder. Om lange episoder ligger hele på "
                "boksen, vet den ikke."),
    "showpart": ("The box has been through 2 of 5 episodes. It cannot tell whether long "
                 "episodes are whole on it.",
                 "Boksen har gått gjennom 2 av 5 episoder. Om lange episoder ligger hele på "
                 "boksen, vet den ikke."),
    "nope":    ("The box has asked Spotify for this 3 times in a row and got nothing. Maybe "
                "the account has no access to it. The box tries again in 7 days. Turning the "
                "download off and on makes it ask sooner.",
                "Boksen har bedt Spotify om denne 3 ganger på rad uten å få noe. Kanskje "
                "kontoen ikke har tilgang til den. Boksen prøver igjen om 7 dager. Slår du "
                "nedlastingen av og på, spør den før."),
    "nope/locked": ("The box has asked Spotify for this 3 times in a row and got nothing. "
                    "Maybe the account has no access to it. The box tries again in 7 days.",
                    "Boksen har bedt Spotify om denne 3 ganger på rad uten å få noe. Kanskje "
                    "kontoen ikke har tilgang til den. Boksen prøver igjen om 7 dager."),
    "nope/soon": ("The download has stopped before the end 3 times in a row. The box tries "
                  "again within a day. Turning the download off and on makes it ask sooner.",
                  "Nedlastingen har stoppet før den var ferdig 3 ganger på rad. Boksen prøver "
                  "igjen innen et døgn. Slår du nedlastingen av og på, spør den før."),
    "feed":    ("On the box: 8 of 10 episodes.", "8 av 10 episoder ligger på boksen."),
    "nolist":  ("On the box so far: 2 episodes.", "2 episoder ligger på boksen så langt."),
    "nothing": ("Nothing of it is on the box yet.", "Ingenting av den ligger på boksen ennå."),
    "serie":   ("On the box: 4 of 4 episodes.", "4 av 4 episoder ligger på boksen."),
    "books":   ("On the box: 2 of 3 books.", "2 av 3 bøker ligger på boksen."),
    "folder":  ("In the folder: 18 files.", "18 filer i mappa."),
    "gone":    ("The box cannot find this folder.", "Boksen finner ikke denne mappa."),
    "odd": ("", ""), "odd-feed": ("", ""),
}
if EN is not None:
    assert len(NAMES) == len(CASES) == len(set(NAMES))
    for which, (got, col) in {"en": (EN, 0), "no": (NO, 1)}.items():
        rows = dict(zip(NAMES, got["meta"]))
        for name, want in WANT_ROW.items():
            assert rows[name] == want[col], (which, name, rows[name])
        assert set(WANT_ROW) == set(NAMES), set(NAMES) ^ set(WANT_ROW)
    trouble = {n for n, bad in zip(NAMES, EN["trouble"]) if bad}
    assert trouble == {"nope", "nope/locked", "nope/soon", "gone", "open"}, trouble
    print("13. the row: what is on the box where the box knows, the chosen line where it "
          "does not — English and Norwegian OK")
    for which, (got, col) in {"en": (EN, 0), "no": (NO, 1)}.items():
        sheet = dict(zip(NAMES, got["sheet"]))
        for name, want in WANT_SHEET.items():
            assert sheet[name] == want[col], (which, name, sheet[name])
    assert "downloaded" not in " ".join(EN["meta"][NAMES.index(n)] + EN["sheet"][NAMES.index(n)]
                                        for n in ("show", "showpart")), \
        "a show is never called downloaded"
    print("14. the sheet's sentence, the parked one with when it is tried again OK")

    # without a status every row is what pwa_library_rows.py pins
    assert EN["bare"][NAMES.index("done")] == "Spotify · downloads to the box"
    assert EN["bare"][NAMES.index("folder")] == "Own files"
    drawn = {i: (text, bad) for i, text, bad in EN["drawn"]}
    assert drawn["done"] == ("Spotify · downloads to the box · new episode", False), drawn["done"]
    assert drawn["feed"] == ("Podcast · newest 10 kept", False)
    assert not [1 for _t, bad in drawn.values() if bad]
    assert [a for a in EN["asked"] if "library" in a] == ["/library/status"], \
        "one question, and not the library over again"
    filled = {i: (text, bad) for i, text, bad in EN["filled"]}
    assert filled["done"] == ("Spotify · 45 songs · downloaded · new episode", False), \
        "the new-episode mark stays on a line that is filled in"
    assert filled["feed"] == ("Podcast · newest 10 kept · 8 of 10 on the box", False)
    assert filled["nope"] == ("Spotify · the box does not get it — download on hold", True)
    assert filled["gone"][1] is True and filled["folder"] == ("18 files", False)
    for state in ("older", "offline"):
        assert {i: (text, bad) for i, text, bad in EN[state]} == drawn, \
            f"{state}: no answer leaves the chosen line, and no danger colour"
    assert EN["left"] == 0 and EN["timers"] == 0
    no_filled = {i: text for i, text, _bad in NO["filled"]}
    assert no_filled["done"] == "Spotify · 45 sanger · lastet ned · ny episode"
    print("15. rows first; filled in when the box answers; back to the chosen line when "
          "it does not (an older box, no network) OK")

# 16. style and wiring
css = open(os.path.join(REPO, "pi", "web", "style.css"), encoding="utf-8").read()
lib_css = css[css.index("/* library, AM-174"):css.index("\nform {")]
assert re.search(r"\.lib-info small\.trouble,\s*\.on-box\.trouble\s*\{\s*color:\s*var\(--danger\)",
                 lib_css), "the danger colour for a row and a sheet line"
assert ".on-box {" in lib_css
js = open(APP, encoding="utf-8").read()
load = js[js.index("async function loadLibrary()"):js.index("async function loadLibraryStatus")]
assert load.count("loadLibraryStatus()") == 1 and "await loadLibraryStatus" not in load, \
    "asked once per draw, and the rows do not wait for it"
assert js.count('api("/library/status")') == 1
assert not re.search(r"setInterval\([^;]*(loadLibrary|library/status)", js), "never on a timer"
sheet = js[js.index("function openEntry("):js.index("function openSection(")]
assert sheet.count("onBoxLine(e, LIB_STATUS[e.id], locked)") == 1
assert sheet.index("onBoxLine(") > sheet.index('T("Without internet")'), \
    "under the offline choice"
print("16. the danger colour is styled; the status is asked once per draw, never on a "
      "timer; the sheet's line sits under the offline choice OK")

print("\nall library_status checks passed")
