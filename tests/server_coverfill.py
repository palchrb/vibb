#!/usr/bin/env python3
"""The server fills in the covers no box sent (owner 2026-12-15: Snipp
Snapp Snute, an acast feed, had no picture in the server app; the server
fetched pictures itself only for Spotify, at add time).

 1. wanted: Spotify, NRK and RSS entries with no cover; never Storytel or
    a box folder, never an entry that has one (a box's wins).
 2. a fetch that finds one stores it as a 'lookup' cover and wakes the
    waits; a later box report still replaces it.
 3. a failure is not asked again for RETRY_S, then is.
 4. fetch_cover keeps only a picture inside the server's cache, as a
    thumbnail in the cover store.
"""
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server_harness import STORE, box, done, link_box  # noqa: E402
import coverfill  # noqa: E402
import covers  # noqa: E402
import srvconfig as cfg  # noqa: E402
from PIL import Image  # noqa: E402
from vibb import content  # noqa: E402

FEED = "https://feeds.acast.com/public/shows/snipp"
NRK = "https://radio.nrk.no/podkast/hallo_bablo"
SP = "https://open.spotify.com/playlist/6BLoPpXQXX6xBNisPVMWIN"
ST = "storytel:series:146410"
DIR = "/media/usb/Album"
lib = {"sections": [{"id": "s", "name": "S", "entries": [
    {"name": n, "target": t} for n, t in (
        ("Snipp", FEED), ("Bablo", NRK), ("Techno", SP), ("Bok", ST),
        ("Mappe", DIR))]}]}
B = link_box("Sverre", "sverre.local")
assert box("POST", "import", {"library": lib}, auth=B)[0] == 200
ids = {e["target"]: e["id"] for s in STORE.doc()["sections"]
       for e in s["entries"]}
box_sha = "b" * 64
STORE.set_lookup_cover(ids[SP], "c" * 64)     # an older lookup ...
with STORE.tx() as db:                       # ... and a box's cover for NRK
    db.execute("INSERT INTO entry_covers VALUES (?, ?, 'box')",
               (ids[NRK], box_sha))

# 1 -------------------------------------------------------------------------
cf = coverfill.CoverFill(STORE, sleep=lambda s: None)
assert set(cf.wanted().values()) == {FEED}, cf.wanted()
print("1. only entries without a cover, of a kind the server can fetch OK")

# 2 -------------------------------------------------------------------------
ASKED = []
SHA = "d" * 64


def ok(target):
    ASKED.append(target)
    return {"image": None}, SHA


cf.fetch = ok
gen = STORE.gen
assert cf.run_once(now=1000.0) == 1 and ASKED == [FEED]
assert STORE.entry_covers()[ids[FEED]] == SHA
assert STORE.gen != gen, "the boxes' and the app's waits must answer"
assert cf.wanted() == {}
src = STORE.db.execute("SELECT source FROM entry_covers WHERE entry_id=?",
                       (ids[FEED],)).fetchone()[0]
assert src == "lookup"
with STORE.tx() as db:   # a box's report later wins (the existing rule)
    db.execute("INSERT INTO entry_covers VALUES (?, ?, 'box') ON CONFLICT"
               "(entry_id) DO UPDATE SET sha=excluded.sha, source='box'",
               (ids[FEED], box_sha))
STORE.set_lookup_cover(ids[FEED], SHA)
assert STORE.entry_covers()[ids[FEED]] == box_sha, "a lookup never beats a box"
print("2. a found cover is stored as a lookup, a box's still wins OK")

# 3 -------------------------------------------------------------------------
with STORE.tx() as db:
    db.execute("DELETE FROM entry_covers WHERE entry_id=?", (ids[FEED],))
ASKED.clear()


def boom(target):
    ASKED.append(target)
    raise content.LookupFailed("timed out")


cf.fetch = boom
assert cf.run_once(now=2000.0) == 0 and ASKED == [FEED]
assert cf.run_once(now=2000.0 + coverfill.RETRY_S - 1) == 0 and ASKED == [FEED]
cf.fetch = ok
assert cf.run_once(now=2000.0 + coverfill.RETRY_S + 1) == 1
print("3. a failure waits RETRY_S, then is asked again OK")

# 4 -------------------------------------------------------------------------
pic = os.path.join(cfg.CACHE, "feed-x", "cover.jpg")
os.makedirs(os.path.dirname(pic), exist_ok=True)
Image.new("RGB", (600, 600), (200, 10, 10)).save(pic, "JPEG")
outside = os.path.join(os.path.dirname(cfg.CACHE), "elsewhere.jpg")
Image.new("RGB", (60, 60)).save(outside, "JPEG")
real = content.lookup
try:
    content.lookup = lambda t: {"name": "x", "kind": "feed", "image": pic}
    found, sha = coverfill.fetch_cover(FEED)
    assert sha and covers.is_sha(sha), sha
    content.lookup = lambda t: {"name": "x", "kind": "feed", "image": outside}
    assert coverfill.fetch_cover(FEED)[1] is None, "only the server's cache"
    content.lookup = lambda t: {"name": "x", "kind": "feed", "image": None}
    assert coverfill.fetch_cover(FEED)[1] is None
finally:
    content.lookup = real
print("4. fetch_cover stores a thumbnail of a cached picture only OK")

done("server_coverfill")
