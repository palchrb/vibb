#!/usr/bin/env python3
"""The server's "Nytt": per entry, the newest item the box HAS, in its
state report (pi/vibb/library.py library_newest, daemon._server_report).
Counts alone cannot tell a new episode from an old one ("newest 3" keeps
`have` at 3), so the box names the item: {"id", "title"}, `unsure` where
library_status says unsure.

 1. podcast feed: the feed's first item whose file is here (newest
    first); a file still .part is not here; no listing -> nothing.
 2. NRK: the catalog's last episode whose file is here (oldest first),
    podcast and series alike.
 3. Storytel: the last book in reading order whose file is here.
 4. Spotify show under Soloist (the sidecar's own files, written by its
    own code): the last warmed row of the remembered order, its Spotify id
    and its name from meta.json, `unsure`; rows of another cache do not
    count; a playlist (music) gives nothing - new songs are not news.
 5. go-librespot: nothing about Spotify at all.
 6. nothing for the download off (streamed), own folders, a feed with no
    file yet.
 7. the report carries it as `newest`; GET /library/status (open to the
    LAN) never does, and nothing in it is an address; no connection
    opened."""
import json
import os
import socket
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP, CACHE, RUN = tempfile.mkdtemp(), tempfile.mkdtemp(), tempfile.mkdtemp()
SOLO_DATA, SOLO_CACHE, MEDIA = tempfile.mkdtemp(), tempfile.mkdtemp(), tempfile.mkdtemp()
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

soloistd.log = lambda *a: None
CONNECTS = []
_connect = socket.socket.connect


def _watched(self, addr):
    CONNECTS.append(addr)
    return _connect(self, addr)


socket.socket.connect = _watched

# --- feeds ---------------------------------------------------------------------
FEED, NOFILE, NOLIST, STREAM = (f"https://example.org/{n}.xml"
                                for n in ("feed", "nofile", "nolist", "stream"))


def feed(url, titles, have, listing=True, part=()):
    d = os.path.join(CACHE, content.feed_key(url))
    os.makedirs(d, exist_ok=True)
    items = [[f"{url}/ep{i}.mp3?token=SECRET", t, None] for i, t in enumerate(titles)]
    if listing:
        with open(os.path.join(d, "feed.json"), "w") as f:
            json.dump({"image": None, "items": items}, f)
    for i in have:
        open(os.path.join(d, content._feed_episode_id(items[i][0]) + ".mp3"), "wb").close()
    for i in part:
        open(os.path.join(d, content._feed_episode_id(items[i][0]) + ".mp3.part"), "wb").close()
    return items


items = feed(FEED, ["Ny", "Nesten", "Forrige", "Gammel"], [1, 2], part=[0])
feed(NOFILE, ["A", "B"], [])
feed(NOLIST, ["A"], [0], listing=False)
feed(STREAM, ["A"], [0])

# --- NRK ------------------------------------------------------------------------
POD, SERIES = "https://radio.nrk.no/podkast/barnetimen", "https://radio.nrk.no/serie/karsten"
with open(os.path.join(CACHE, "catalog-barnetimen.json"), "w") as f:      # oldest first
    json.dump({"fetched_at": time.time(), "image": None, "episodes": [
        {"id": f"l_{i}", "title": f"Episode {i}", "url": "https://cdn.test/x"}
        for i in range(1, 7)]}, f)
os.makedirs(os.path.join(CACHE, "barnetimen"))
for i in (1, 4, 5):
    open(os.path.join(CACHE, "barnetimen", f"l_{i}.mp3"), "wb").close()
with open(os.path.join(CACHE, "catalog-series-karsten.json"), "w") as f:
    json.dump({"fetched_at": time.time(), "image": None, "episodes": [
        {"id": f"MSUI{i}", "title": f"Karsten {i}", "url": "u"} for i in range(3)]}, f)
os.makedirs(os.path.join(CACHE, "karsten"))
open(os.path.join(CACHE, "karsten", "MSUI2.m4a"), "wb").close()

# --- Storytel ---------------------------------------------------------------------
BOOKS = "storytel:series:123"
storytel.write_shelf(BOOKS, "Bøkene", [{"consumable_id": f"c{i}", "title": f"Bok {i}"}
                                        for i in range(1, 6)])
for i in (1, 2, 3):
    open(storytel.book_path(BOOKS, f"c{i}"), "wb").close()

# --- Spotify under Soloist: the sidecar's own files ---------------------------------
eng = soloistd.ENGINE
eng.cache_id = eng._ensure_cache_id()
eng.z_mb, eng.build = 20 * 1024, "soloist 2.0.0.5"


def remember(uri, names, kind):
    rows = [{"uri": f"spotify:{kind}:{uri.split(':')[2]}x{i}", "track": {"name": n}}
            for i, n in enumerate(names)]
    eng._remember(uri, rows, True, complete=True)
    return [r["uri"] for r in rows]


def ledger(uri, warmed, result, **more):
    e = eng._ledger_entry(uri)
    e.update(warmed=list(warmed), result=result, complete=True,
             warmed_at=time.time(), verified_at=time.time())
    e.update(more)
    eng._ledger_save()


SHOW, SHOWOLD, LIST = ("spotify:show:kokos", "spotify:show:othercache",
                       "spotify:playlist:musikk")
eps = remember(SHOW, ["Episode 1", "Episode 2", "Episode 3", "Episode 4"], "episode")
ledger(SHOW, eps[:3], "partial")                       # the last appended not yet
old = remember(SHOWOLD, ["Gammel"], "episode")
ledger(SHOWOLD, old, "done", cache_id="another-cache")
ledger(LIST, remember(LIST, ["Sang 1", "Sang 2"], "track"), "done")
OFFSHOW = "spotify:show:streamed"
ledger(OFFSHOW, remember(OFFSHOW, ["Strømmet"], "episode"), "done")


def link(uri):
    _s, kind, ident = uri.split(":")
    return f"https://open.spotify.com/{kind}/{ident}"


FOLDER = os.path.join(MEDIA, "Ronja")
os.makedirs(FOLDER)
open(os.path.join(FOLDER, "01.mp3"), "wb").close()

ENTRIES = [("feed", FEED, 5), ("nofile", NOFILE, 5), ("nolist", NOLIST, 5),
           ("stream", STREAM, 0), ("nrk", POD, 3), ("serie", SERIES, -1),
           ("books", BOOKS, 3), ("show", link(SHOW), -1),
           ("showold", link(SHOWOLD), -1), ("list", link(LIST), -1),
           ("showoff", link(OFFSHOW), 0), ("folder", FOLDER, 0)]
library.save_library(library.normalize_library({"sections": [{"name": "Alt", "entries": [
    {"id": i, "name": i.title(), "target": t, "cache": c} for i, t, c in ENTRIES]}]}))

got = library.library_newest()

# 1
assert got["feed"] == {"id": content._feed_episode_id(items[1][0]), "title": "Nesten"}, got["feed"]
assert "nofile" not in got and "nolist" not in got
print("1. feed: the newest item whose file is here (.part is not) OK")
# 2
assert got["nrk"] == {"id": "l_5", "title": "Episode 5"}, got["nrk"]
assert got["serie"] == {"id": "MSUI2", "title": "Karsten 2"}, got["serie"]
print("2. NRK: the catalog's last episode on the box, podcast and series OK")
# 3
assert got["books"] == {"id": "c3", "title": "Bok 3"}, got["books"]
print("3. Storytel: the last book in reading order on the box OK")
# 4
assert got["show"] == {"id": "kokosx2", "title": "Episode 3", "unsure": True}, got["show"]
assert "showold" not in got, "rows of another cache do not count"
assert "list" not in got, "new songs are not news"
ledger(SHOW, eps, "done")
library._PICKED.clear()
assert library.library_newest()["show"]["id"] == "kokosx3"
print("4. Spotify show under Soloist: the last warmed row, unsure; music "
      "nothing OK")
# 5
real = library._soloist
library._soloist = lambda: False
g5 = library.library_newest()
assert not {"show", "showold", "list"} & set(g5), g5
assert g5["nrk"] == got["nrk"]
library._soloist = real
print("5. go-librespot: nothing about Spotify OK")
# 6
assert not {"stream", "folder", "showoff"} & set(got), got
print("6. nothing for streamed entries or own folders OK")
# 7
assert CONNECTS == [], CONNECTS
rep = daemon._server_report()
assert rep["newest"] == library.library_newest(), rep["newest"]
status = json.dumps(library.library_status())
for t in ("Nesten", "Episode 5", "Bok 3", "Episode 4"):
    assert t not in status, "titles never go into the LAN status"
blob = json.dumps(rep["newest"])
assert "http" not in blob and "SECRET" not in blob and "spotify:" not in blob, blob
print("7. the report carries `newest`, the LAN status never; no address, no "
      "connection OK")
print("library_newest: OK")
