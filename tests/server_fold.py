#!/usr/bin/env python3
"""One spelling per thing on the vibb server (field 2026-12-15: Edith had
pasted "Sverre techno" with one ?si=, Sverre "Techno Sverre" with another,
and Edith's NRK podcasts read "Https://"; each box saw only its own half,
and the other showed as "Ikke på <box>").

 1. libdoc.canonical_target: Spotify loses query, fragment and /intl-xx/;
    NRK gets https + lower-case host, no query, no trailing slash; a plain
    feed and every non-URL target are left exactly as typed.
 2. A second box importing the same things spelled differently lands on
    the FIRST box's entries: no new entries, ticked for both.
 3. The PWA adding a duplicate (new id, same thing) folds into the entry
    already there, ticked for the box it was added for.
 4. A document stored before this rule: folded on the next start - ticks
    and kept copies move over, a missing cover comes along, the later
    entry's rows are gone.
 5. Two categories merged in the phone app (a rename to a name already
    taken: the entries move, one category goes): every box keeps its
    ticks and sees the entries under the category that stayed.
"""
import hashlib
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server_harness import (  # noqa: E402
    STORE, box, box_id, done, link_box, pwa)
from vibb.libdoc import canonical_target as canon  # noqa: E402
import store as store_mod  # noqa: E402

# 1 -------------------------------------------------------------------------
SP = "https://open.spotify.com/playlist/6BLoPpXQXX6xBNisPVMWIN"
assert canon(SP + "?si=0lSb&utm_source=copy-link&pi=g6") == SP
assert canon(" https://Open.Spotify.com/intl-no/playlist/"
             "6BLoPpXQXX6xBNisPVMWIN?si=x#y ") == SP
assert canon("https://open.spotify.com/intl-pt-br/album/A1?si=1") == \
    "https://open.spotify.com/album/A1"
NRK = "https://radio.nrk.no/podkast/hallo_bablo"
assert canon("Https://radio.nrk.no/podkast/hallo_bablo") == NRK
assert canon("HTTPS://RADIO.NRK.NO/podkast/hallo_bablo/?x=1") == NRK
for keep in ("Https://feeds.acast.com/public/shows/5fc2?token=A",
             "https://anchor.fm/s/10169e108/podcast/rss",
             "storytel:series:146410", "spotify:playlist:abc",
             "/media/usb/Album"):
    assert canon(keep) == keep, keep
print("1. canonical_target OK")


def eid(t):
    return hashlib.sha1(t.encode()).hexdigest()[:8]


def entries(lib):
    return [e for s in lib["sections"] for e in s["entries"]]


# 2 -------------------------------------------------------------------------
EDITH, SVERRE = link_box("Edith", "edith.local"), link_box("Sverre", "sverre.local")
lib_e = {"sections": [
    {"id": "musikk", "name": "Musikk", "entries": [
        {"name": "Sverre techno", "target": SP + "?si=AAA&pi=1"}]},
    {"id": "nrk", "name": "NRK", "entries": [
        {"name": "Hallo bablo", "target": "Https://radio.nrk.no/podkast/hallo_bablo"}]}]}
lib_s = {"sections": [
    {"id": "spotify", "name": "Spotify", "entries": [
        {"name": "Techno Sverre", "target": SP + "?si=BBB&pi=2"}]},
    {"id": "nrk", "name": "NRK", "entries": [
        {"name": "Hallo Bablo", "target": NRK},
        {"name": "Labyrint", "target": "https://radio.nrk.no/podkast/labyrint"}]}]}
assert box("POST", "import", {"library": lib_e}, auth=EDITH)[0] == 200
assert box("POST", "import", {"library": lib_s}, auth=SVERRE)[0] == 200
doc = pwa("GET", "/library")[2]
doc = doc.get("library", doc)
got = sorted((e["name"], e["target"]) for e in entries(doc))
assert got == [("Hallo bablo", NRK),
               ("Labyrint", "https://radio.nrk.no/podkast/labyrint"),
               ("Sverre techno", SP)], got
ticks = pwa("GET", "/ticks")[2]
mine = {k: set(v) for k, v in ticks.items()}
sp_id = next(e["id"] for e in entries(doc) if e["target"] == SP)
nrk_id = next(e["id"] for e in entries(doc) if e["target"] == NRK)
for b in (EDITH, SVERRE):
    assert {sp_id, nrk_id} <= mine[box_id(b)], (box_id(b), mine)
r = box("GET", "library", auth=SVERRE)[2]["library"]
names = sorted(e["name"] for e in entries(r))
assert names == ["Hallo bablo", "Labyrint", "Sverre techno"], names
print("2. a second box's differently spelled entries land on the first's OK")

# 3 -------------------------------------------------------------------------
doc2 = json.loads(json.dumps(doc))
doc2["sections"].append({"id": "ny", "name": "Ny", "entries": [
    {"id": "dupe0001", "name": "Igjen", "target": NRK + "/?si=z"}]})
st, _h, out = pwa("PUT", f"/library?box={box_id(EDITH)}", doc2)
assert st == 200, (st, out)
doc3 = pwa("GET", "/library")[2]
doc3 = doc3.get("library", doc3)
assert [e["id"] for e in entries(doc3) if e["target"] == NRK] == [nrk_id]
assert "dupe0001" not in {i for v in pwa("GET", "/ticks")[2].values() for i in v}
print("3. a PWA duplicate folds into the entry already there OK")

# 5 -------------------------------------------------------------------------
before = {k: set(v) for k, v in pwa("GET", "/ticks")[2].items()}
doc5 = pwa("GET", "/library")[2]
doc5 = doc5.get("library", doc5)
into = next(x for x in doc5["sections"] if x["id"] == "musikk")
frm = next(x for x in doc5["sections"] if x["id"] == "nrk")
moved = [e["id"] for e in frm["entries"]]
into["entries"] += frm["entries"]                  # what mergeSections does
doc5["sections"] = [x for x in doc5["sections"] if x is not frm]
st, _h, out = pwa("PUT", f"/library?box={box_id(EDITH)}", doc5)
assert st == 200, (st, out)
after = {k: set(v) for k, v in pwa("GET", "/ticks")[2].items()}
assert after == before, (before, after)
r = box("GET", "library", auth=SVERRE)[2]["library"]
secs = {x["id"]: [e["id"] for e in x["entries"]] for x in r["sections"]}
assert "nrk" not in secs and set(moved) <= set(secs["musikk"]), secs
print("5. a merged category: ticks kept, entries under the one that stayed OK")

# 4 -------------------------------------------------------------------------
path = os.path.join(tempfile.mkdtemp(), "old.db")
s = store_mod.Store(path)
old = {"version": 1, "sections": [
    {"id": "musikk", "name": "Musikk", "entries": [
        {"id": "e1", "name": "Sverre techno", "target": SP + "?si=A",
         "order": "auto", "cache": 1, "resume": True}]},
    {"id": "spotify", "name": "Spotify", "entries": [
        {"id": "s1", "name": "Techno Sverre", "target": SP + "?si=B",
         "order": "auto", "cache": 1, "resume": True}]}]}
with s.tx() as db:
    s._set_meta("library", old)
    db.executemany("INSERT INTO ticks VALUES (?, ?)",
                   [("boxE", "e1"), ("boxS", "s1")])
    db.execute("INSERT INTO retained VALUES ('boxR', 's1')")
    db.execute("INSERT INTO entry_covers VALUES ('s1', ?, 'box')",
               ("a" * 64,))
s.db.close()
s = store_mod.Store(path)                      # the next start
d = s.doc()
assert [(e["id"], e["target"]) for e in entries(d)] == [("e1", SP)], d
t = {(r["box_id"], r["entry_id"]) for r in s.db.execute("SELECT * FROM ticks")}
assert t == {("boxE", "e1"), ("boxS", "e1")}, t
ret = {(r["box_id"], r["entry_id"]) for r in s.db.execute("SELECT * FROM retained")}
assert ret == {("boxR", "e1")}, ret
cov = {(r["entry_id"], r["sha"]) for r in s.db.execute("SELECT * FROM entry_covers")}
assert cov == {("e1", "a" * 64)}, cov
v = store_mod.version_of(d)
s.db.close()
s = store_mod.Store(path)                      # and again: nothing moves
assert store_mod.version_of(s.doc()) == v
s.db.close()
print("4. a stored document is folded once on start OK")

done("server_fold")
