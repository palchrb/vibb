#!/usr/bin/env python3
"""vibb server phase 2 (AM-183): the server lists NRK/RSS for the boxes
(server/lister.py, docs/PLAN-server-phase2.md). NRK's psapi and the feeds
are stubbed: no outside network.

 1. every NRK podcast/series and RSS entry some box has ticked is listed
    at once when added (Spotify is not); the files are the box's own
    (content._catalog / write_feed_listing, json.dump's default form).
 2. wait with `l=` carries `listings` {entry id: version} for this box's
    ticked entries + `listings_version`; without `l` the phase-1 answer.
 3. GET listings/<id>: {version, files}, version = vibb.listings.version_of
    (files), the bytes on disk; ETag/304; unticked/unknown 404; 401.
 4. a new episode wakes a held wait (l= the old map); a check that finds
    nothing new keeps the bytes and the version.
 5. a failed check (an error, an empty feed) keeps the last good listing
    and backs off 15 min, 30 min, ...
 6. cadence: 6 h, a quiet entry (30 days unchanged) once a day; a listing
    older than twice its cadence leaves the map.
 7. the listing path never runs a process, never downloads (audio or
    images), never probes connectivity.
 8. an entry no box has any more: state and files go; a restarted lister
    serves the same snapshot.
"""
import hashlib
import json
import os
import subprocess
import sys
import threading
import time

os.environ["VIBB_LISTER"] = "1"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server_harness import (  # noqa: E402
    APP, STORE, box, box_id, done, link_box, pwa)

import lister  # noqa: E402
from vibb import content  # noqa: E402
from vibb.listings import map_version, version_of  # noqa: E402
from contract_server_files import load, same_shape  # noqa: E402

LISTER = APP.lister

# --- the stubs: psapi + feeds, and tripwires ----------------------------------
EPISODES = {"podcast/minpod": ["l_1", "l_2"], "series/minserie": ["s_1"]}
FEEDS = {}
CALLS = {"get_json": 0, "get": 0, "forbidden": []}


def fake_get_json(url):
    CALLS["get_json"] += 1
    assert url.startswith(content.PSAPI), url
    path = url[len(content.PSAPI):]
    if path.startswith("/playback/manifest/"):
        eid_ = path.rsplit("/", 1)[1]
        return {"playable": {"assets": [{"url": f"https://cdn.test/{eid_}.mp3"}]}}
    p, _, query = path.partition("?")
    parts = p.strip("/").split("/")       # radio catalog <kind> <slug> [episodes]
    key = f"{parts[2]}/{parts[3]}"
    if len(parts) == 4:
        return {"series": {"squareImage": [{"url": f"https://img.test/{parts[3]}.jpg",
                                            "width": 300}]}}
    ids = list(EPISODES[key])
    if "sort=desc" in query:
        ids.reverse()
    return {"_embedded": {"episodes": [
        {"_links": {"self": {"href": f"/x/{i}"}}, "titles": {"title": f"Ep {i}"},
         "squareImage": [{"url": f"https://img.test/{i}.jpg", "width": 300}]}
        for i in ids]}, "_links": {}}


def fake_get(url, timeout=8):
    CALLS["get"] += 1
    v = FEEDS[url]
    if isinstance(v, Exception):
        raise v
    return v


def rss(*items):
    return ("<?xml version='1.0'?><rss><channel><title>T</title>"
            "<image><url>https://img.test/chan.jpg</url></image>"
            + "".join(f"<item><title>{t}</title><enclosure url='https://cdn.test/{t}.mp3'/></item>"
                      for t in items)
            + "</channel></rss>").encode()


def forbid(name):
    def f(*a, **k):
        CALLS["forbidden"].append(name)
        raise AssertionError(f"the lister must not call {name}")
    return f


content._get_json = fake_get_json
content._get = fake_get
content._online = forbid("content._online")
content._download = forbid("content._download")
content._download_image = forbid("content._download_image")
subprocess.Popen = forbid("subprocess.Popen")
subprocess.run = forbid("subprocess.run")
content.subprocess = subprocess


def eid(t):
    return hashlib.sha1(t.encode()).hexdigest()[:8]


def wait_for(cond, s=10, what="condition"):
    end = time.monotonic() + s
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def recheck(e):
    """Make one entry due now and wait for the lister to try it."""
    with LISTER.lock:
        before = LISTER.state[e].get("tried_at")
        LISTER.state[e]["next_at"] = 0
    STORE.bump()
    wait_for(lambda: LISTER.state[e].get("tried_at") != before, what=f"check {e}")
    time.sleep(0.1)    # the bump after a change


POD = "https://radio.nrk.no/podkast/minpod"
SER = "https://radio.nrk.no/serie/minserie"
FEED = "https://feeds.test/show.rss"
BAD = "https://feeds.test/broken.rss"
SP = "https://open.spotify.com/playlist/LISTED0"
LIVE = "https://radio.nrk.no/direkte/p1"
FEEDS[FEED] = rss("a2", "a1")
FEEDS[BAD] = OSError("feed down")

A, B = link_box("Stua", "stua.local"), link_box("Hytta", "hytta.local")
lib = {"sections": [{"id": "m", "name": "Alt", "entries": [
    {"name": "Pod", "target": POD, "cache": 3},
    {"name": "Serie", "target": SER, "cache": -1},
    {"name": "Feed", "target": FEED, "cache": 2},
    {"name": "Brutt", "target": BAD, "cache": 1},
    {"name": "Liste", "target": SP, "cache": 1},
    {"name": "P1", "target": LIVE}]}]}

# 1 -------------------------------------------------------------------------
t0 = time.monotonic()
st, _h, _r = pwa("PUT", f"/library?box={box_id(A)}", lib)
assert st == 200, st
wait_for(lambda: all(LISTER.envelope(eid(t)) for t in (POD, SER, FEED)),
         what="the first listings")
assert time.monotonic() - t0 < 5, "listed at once when added"
wait_for(lambda: (LISTER.state.get(eid(BAD)) or {}).get("fails") == 1,
         what="the broken feed's first try")
assert LISTER.envelope(eid(SP)) is None and eid(SP) not in LISTER.state
assert LISTER.envelope(eid(LIVE)) is None, "live radio has no listing"
cache = content.CACHE_DIR
raw_pod = open(os.path.join(cache, "catalog-minpod.json"), "rb").read()
d = json.loads(raw_pod)
assert set(d) == {"fetched_at", "image", "episodes"}
assert [e["id"] for e in d["episodes"]] == ["l_1", "l_2"], "oldest first"
assert d["episodes"][0] == {"id": "l_1", "title": "Ep l_1",
                            "image": "https://img.test/l_1.jpg",
                            "url": "https://cdn.test/l_1.mp3"}
assert d["image"] == "https://img.test/minpod.jpg"
assert json.dumps(d).encode() == raw_pod, "json.dump's default form, as the box"
assert os.path.isfile(os.path.join(cache, "catalog-series-minserie.json"))
raw_feed = open(os.path.join(cache, content.feed_key(FEED), "feed.json"), "rb").read()
assert raw_feed == json.dumps({"image": "https://img.test/chan.jpg", "items": [
    ["https://cdn.test/a2.mp3", "a2", None],
    ["https://cdn.test/a1.mp3", "a1", None]]}).encode(), raw_feed
print("1. listed at once, the box's own files OK")

# 2 -------------------------------------------------------------------------
st, _h, r = box("GET", "wait?v=x&l=", auth=A)
assert st == 200 and set(r) == {"version", "listings", "listings_version"}, r
assert set(r["listings"]) == {eid(POD), eid(SER), eid(FEED)}, r["listings"]
assert r["listings_version"] == map_version(r["listings"])
MAP_A, LV_A, VA = r["listings"], r["listings_version"], r["version"]
same_shape(load("wait_answer_phase2.json"), r, "wait with l=",
           maps={"listings"})   # contracts/server/ (AM-185)
st, _h, r = box("GET", "wait?v=x", auth=A)
assert r == {"version": VA}, "no l=: the phase-1 answer"
st, _h, r = box("GET", "wait?v=x&l=", auth=B)
assert r["listings"] == {}, "B has nothing ticked"
pwa("POST", f"/boxes/{box_id(B)}/ticks", {"add": [eid(FEED)], "remove": []})
st, _h, r = box("GET", "wait?v=x&l=", auth=B)
assert r["listings"] == {eid(FEED): MAP_A[eid(FEED)]}, r
t0 = time.monotonic()
st, _h, r = box("GET", f"wait?v={VA}&l={LV_A}", auth=A)
assert time.monotonic() - t0 >= 2, "nothing changed: the wait is held"
assert r["listings"] == MAP_A
print("2. wait carries this box's listings OK")

# 3 -------------------------------------------------------------------------
st, h, r = box("GET", f"listings/{eid(POD)}", auth=A)
assert st == 200 and set(r) == {"version", "files"}, (st, r)
assert r["version"] == MAP_A[eid(POD)] == version_of(r["files"])
assert r["files"] == {"catalog-minpod.json": raw_pod.decode()}
same_shape(load("listing_answer.json"), r, "NRK listing", maps={"files"})
assert h["etag"] == f'"{r["version"]}"'
st, h, r2 = box("GET", f"listings/{eid(POD)}", auth=A,
                headers={"If-None-Match": h["etag"]})
assert st == 304 and r2 == b"", st
st, _h, r = box("GET", f"listings/{eid(FEED)}", auth=B)
assert st == 200 and r["files"] == {
    f"{content.feed_key(FEED)}/feed.json": raw_feed.decode()}
same_shape(load("listing_answer_feed.json"), r, "RSS listing", maps={"files"})
assert box("GET", f"listings/{eid(POD)}", auth=B)[0] == 404, "not ticked for B"
assert box("GET", f"listings/{eid(SP)}", auth=A)[0] == 404, "not listable"
assert box("GET", f"listings/{eid(BAD)}", auth=A)[0] == 404, "never listed"
assert box("GET", "listings/ffffffff", auth=A)[0] == 404
assert box("GET", "listings/../x", auth=A)[0] == 404
assert box("GET", f"listings/{eid(POD)}")[0] == 401
print("3. GET listings: envelope, ETag/304, 404s, auth OK")

# 4 -------------------------------------------------------------------------
got = {}


def held():
    t = time.monotonic()
    got["r"] = box("GET", f"wait?v={VA}&l={LV_A}", auth=A)
    got["t"] = time.monotonic() - t


th = threading.Thread(target=held)
th.start()
time.sleep(0.3)
EPISODES["podcast/minpod"].append("l_3")
recheck(eid(POD))
th.join(5)
assert got["t"] < 2.5, got
r = got["r"][2]
assert r["listings"][eid(POD)] != MAP_A[eid(POD)], "a new episode: a new version"
assert r["listings"][eid(FEED)] == MAP_A[eid(FEED)]
eps = json.load(open(os.path.join(cache, "catalog-minpod.json")))["episodes"]
assert [e["id"] for e in eps] == ["l_1", "l_2", "l_3"]
V_POD = r["listings"][eid(POD)]
before = open(os.path.join(cache, "catalog-minpod.json"), "rb").read()
checked = LISTER.state[eid(POD)]["checked_at"]
time.sleep(0.02)
recheck(eid(POD))
assert open(os.path.join(cache, "catalog-minpod.json"), "rb").read() == before, \
    "nothing new: the old bytes (fetched_at too) stay"
assert LISTER.envelope(eid(POD))[0] == V_POD
assert LISTER.state[eid(POD)]["checked_at"] > checked
print("4. a new episode wakes the wait; nothing new changes nothing OK")

# 5 -------------------------------------------------------------------------
good = LISTER.envelope(eid(FEED))
FEEDS[FEED] = OSError("down")
recheck(eid(FEED))
st_ = LISTER.state[eid(FEED)]
assert LISTER.envelope(eid(FEED)) == good and st_["fails"] == 1
assert 890 < st_["next_at"] - st_["tried_at"] <= 900, st_
FEEDS[FEED] = rss()            # an empty feed is no listing
recheck(eid(FEED))
st_ = LISTER.state[eid(FEED)]
assert LISTER.envelope(eid(FEED)) == good and st_["fails"] == 2
assert 1790 < st_["next_at"] - st_["tried_at"] <= 1800, st_
assert open(os.path.join(cache, content.feed_key(FEED), "feed.json"),
            "rb").read() == raw_feed, "the good file stays on disk"
FEEDS[FEED] = b"<html>not a feed"
recheck(eid(FEED))
assert LISTER.envelope(eid(FEED)) == good and LISTER.state[eid(FEED)]["fails"] == 3
assert box("GET", "wait?v=x&l=", auth=A)[2]["listings"][eid(FEED)] == good[0], \
    "still on offer: the last good check is recent"
FEEDS[FEED] = rss("a3", "a2", "a1")
recheck(eid(FEED))
assert LISTER.state[eid(FEED)]["fails"] == 0
assert LISTER.envelope(eid(FEED))[0] != good[0]
print("5. failures keep the last good listing and back off OK")

# 6 -------------------------------------------------------------------------
st_ = LISTER.state[eid(FEED)]
assert abs(st_["next_at"] - st_["checked_at"] - 6 * 3600) < 1, st_
with LISTER.lock:
    LISTER.state[eid(FEED)]["changed_at"] = time.time() - 31 * 86400
recheck(eid(FEED))
st_ = LISTER.state[eid(FEED)]
assert abs(st_["next_at"] - st_["checked_at"] - 86400) < 1, "quiet: daily"
now = time.time()
assert LISTER.offered({"checked_at": now - 11 * 3600, "changed_at": now})
assert not LISTER.offered({"checked_at": now - 13 * 3600, "changed_at": now})
assert LISTER.offered({"checked_at": now - 40 * 3600,
                       "changed_at": now - 40 * 86400}), "quiet: 48 h"
with LISTER.lock:
    LISTER.state[eid(POD)]["checked_at"] = now - 13 * 3600
    LISTER.state[eid(POD)]["next_at"] = now + 3600
r = box("GET", "wait?v=x&l=", auth=A)[2]
assert eid(POD) not in r["listings"], "stale: the box lists it itself"
with LISTER.lock:
    LISTER.state[eid(POD)]["checked_at"] = now
print("6. cadence 6 h / quiet daily / stale leaves the map OK")

# 7 -------------------------------------------------------------------------
assert CALLS["forbidden"] == [], CALLS["forbidden"]
assert CALLS["get_json"] > 0 and CALLS["get"] > 0
src = open(lister.__file__).read()
for banned in ("subprocess", "_download", "sync(", "sync_feed", "ffmpeg",
               "urlopen"):
    assert banned not in src.split('"""', 2)[2], banned
print("7. no process, no download, no probe OK")

# 8 -------------------------------------------------------------------------
with LISTER.lock:
    LISTER._save()                 # 6 changed the state by hand
again = lister.Lister(STORE)
for t in (POD, FEED):
    assert again.envelope(eid(t)) == LISTER.envelope(eid(t)), t
    assert again.state[eid(t)]["next_at"] == LISTER.state[eid(t)]["next_at"]
pwa("POST", f"/boxes/{box_id(A)}/ticks", {"add": [], "remove": [eid(FEED)]})
time.sleep(0.3)
assert LISTER.envelope(eid(FEED)) is not None, "B still has it"
pwa("POST", f"/boxes/{box_id(B)}/ticks", {"add": [], "remove": [eid(FEED)]})
wait_for(lambda: LISTER.envelope(eid(FEED)) is None, what="forget")
assert not os.path.exists(os.path.join(cache, content.feed_key(FEED), "feed.json"))
assert eid(FEED) not in json.load(open(lister.STATE_FILE))
print("8. forgotten when no box has it; a restart serves the same OK")

LISTER.stop()
done("server_listings")
