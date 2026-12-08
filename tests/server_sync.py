#!/usr/bin/env python3
"""vibb server: the shared library and the box API (AM-179).

 1. import: two boxes with overlapping libraries merge (sections and
    entries by id, the server's fields win, new ones appended, a section
    picture filled only where the server has none); each box is ticked
    for what it brought; a second import is 409; spotify_api is stored
    0600 only when the server has none.
 2. GET library: this box's ticks only, empty sections dropped; version
    = sha256 of the canonical JSON [:16]; ETag / If-None-Match -> 304.
 3. wait: answers at once on a version mismatch, holds otherwise until
    VIBB_WAIT_S, and a PUT /library from the phone wakes a held wait;
    the box shows online while held.
 4. state -> need: the covers the server lacks; covers PUT is hash- and
    type-checked, GET is immutable; then the PWA's entries carry
    image "cover:<sha>", a box's cover winning over a lookup's.
 5. PWA: PUT /library?box= ticks new entries for that box; a removed
    entry leaves every box's ticks; POST /boxes/<id>/ticks; GET /ticks;
    /library/status and /media from the box's report.
 6. follow-profile: new entries go to every box with an entry of the
    section, a new section's first fill to the box it was made for;
    manual entries win; a failed fetch keeps the entries.
 7. body caps; no secret in the log.
"""
import hashlib
import json
import os
import stat
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server_harness import (  # noqa: E402
    APP, SECRETS_SEEN, STORE, box, box_id, done, link_box, pwa, srvconfig)

from vibb import spotify_web  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"cover-one" * 20
PNG = b"\x89PNG\r\n\x1a\n" + b"cover-two" * 20
SHA1 = hashlib.sha256(JPEG).hexdigest()
SHA2 = hashlib.sha256(PNG).hexdigest()


def eid(target):
    return hashlib.sha1(target.encode()).hexdigest()[:8]


A, B = link_box("Stue"), link_box("Hytta")
SP1 = "https://open.spotify.com/playlist/AAA"
SP2 = "https://open.spotify.com/playlist/BBB"
POD = "https://radio.nrk.no/podkast/abc"
FEED = "https://example.org/feed.rss"

# 1 -------------------------------------------------------------------------
lib_a = {"sections": [
    {"id": "musikk", "name": "Musikk", "image": f"cover:{SHA1}",
     "entries": [{"name": "Liste A", "target": SP1, "cache": 0},
                 {"name": "Liste B", "target": SP2}]},
    {"id": "pod", "name": "Podkast",
     "image": "/var/lib/vibb/art/section-pod.jpg",   # a box path: dropped
     "entries": [{"name": "Pod", "target": POD, "cache": 5}]},
]}
SPOTIFY_SECRET = "s3cr3t-spotify-client-secret-xyz"
SECRETS_SEEN.append(SPOTIFY_SECRET)
st, _h, r = box("POST", "import", {"library": lib_a, "spotify_api": {
    "client_id": "cid-1", "client_secret": SPOTIFY_SECRET}}, auth=A)
assert st == 200 and len(r["version"]) == 16, (st, r)
st, _h, r2 = box("POST", "import", {"library": lib_a}, auth=A)
assert st == 409, "import is once per box"
f = srvconfig.SPOTIFY_API_FILE
assert stat.S_IMODE(os.stat(f).st_mode) == 0o600
assert stat.S_IMODE(os.stat(srvconfig.SECRETS).st_mode) == 0o700
assert json.load(open(f))["client_secret"] == SPOTIFY_SECRET

lib_b = {"sections": [
    {"id": "musikk", "name": "Musikk (hytta)", "entries": [
        {"name": "Hyttas navn", "target": SP1, "cache": 1},
        {"name": "Hytteliste", "target": FEED}]},
    {"id": "eventyr", "name": "Eventyr", "image": f"cover:{SHA2}",
     "entries": []},
    {"id": "pod", "name": "Podkast", "image": f"cover:{SHA2}",
     "entries": [{"name": "Pod", "target": POD}]},
]}
st, _h, r = box("POST", "import", {"library": lib_b, "spotify_api": {
    "client_id": "other", "client_secret": "other-secret"}}, auth=B)
assert st == 200, (st, r)
assert json.load(open(f))["client_id"] == "cid-1", "kept: the server had one"
st, _h, doc = pwa("GET", "/library")
secs = {s["id"]: s for s in doc["sections"]}
assert list(secs) == ["musikk", "pod", "eventyr"], list(secs)
assert secs["musikk"]["name"] == "Musikk", "the server's name wins"
assert secs["musikk"]["image"] == f"cover:{SHA1}"
assert secs["pod"]["image"] == f"cover:{SHA2}", "filled where none was"
m = {e["id"]: e for e in secs["musikk"]["entries"]}
assert [e["target"] for e in secs["musikk"]["entries"]] == [SP1, SP2, FEED]
assert m[eid(SP1)]["name"] == "Liste A" and m[eid(SP1)]["cache"] == 0, \
    "the server's fields win"
assert m[eid(SP2)]["cache"] == 1, "already normalized by the box"
assert m[eid(FEED)]["cache"] == 0
ticks = pwa("GET", "/ticks")[2]
assert sorted(ticks[box_id(A)]) == sorted([eid(SP1), eid(SP2), eid(POD)])
assert sorted(ticks[box_id(B)]) == sorted([eid(SP1), eid(FEED), eid(POD)])

# 2 -------------------------------------------------------------------------
st, h, r = box("GET", "library", auth=B)
assert st == 200
lb = r["library"]
assert [s["id"] for s in lb["sections"]] == ["musikk", "pod"], \
    "eventyr is empty for B: dropped"
assert [e["target"] for e in lb["sections"][0]["entries"]] == [SP1, FEED]
want = hashlib.sha256(json.dumps(lb, sort_keys=True, separators=(",", ":"))
                      .encode()).hexdigest()[:16]
assert r["version"] == want and h["etag"] == f'"{want}"', (r["version"], h)
VB = want
st, h, r = box("GET", "library", auth=B, headers={"If-None-Match": f'"{VB}"'})
assert st == 304 and r == b"" and h["etag"] == f'"{VB}"', (st, r)
st, h, r = box("GET", "library", auth=B, headers={"If-None-Match": '"old"'})
assert st == 200
VA = box("GET", "library", auth=A)[2]["version"]
assert VA != VB

# 3 -------------------------------------------------------------------------
t0 = time.monotonic()
st, _h, r = box("GET", "wait?v=stale", auth=B)
assert st == 200 and r == {"version": VB} and time.monotonic() - t0 < 1
t0 = time.monotonic()
st, _h, r = box("GET", f"wait?v={VB}", auth=B)
took = time.monotonic() - t0
assert st == 200 and r == {"version": VB}, r
assert srvconfig.WAIT_S - 0.5 <= took < srvconfig.WAIT_S + 2, took

got = {}


def held():
    t = time.monotonic()
    got["r"] = box("GET", f"wait?v={VB}", auth=B)
    got["t"] = time.monotonic() - t


th = threading.Thread(target=held)
th.start()
time.sleep(0.5)
assert [x["online"] for x in pwa("GET", "/boxes")[2]["boxes"]
        if x["id"] == box_id(B)] == [True]
d = pwa("GET", "/library")[2]
d["sections"][0]["entries"].append(
    {"name": "Ny", "target": "https://open.spotify.com/album/NEW"})
st, _h, r = pwa("PUT", f"/library?box={box_id(B)}", d)
assert st == 200, (st, r)
th.join(10)
assert got["r"][0] == 200 and got["r"][2]["version"] != VB, got
assert got["t"] < 2, f"the PUT woke the wait ({got['t']:.2f}s)"
NEW = eid("https://open.spotify.com/album/NEW")
assert NEW in pwa("GET", "/ticks")[2][box_id(B)], "PUT ?box= ticks it"
assert NEW not in pwa("GET", "/ticks")[2][box_id(A)]
added = [e for e in r["sections"][0]["entries"] if e["id"] == NEW][0]
assert added["cache"] == 1, "a new Spotify entry warms by default"
assert box("GET", "library", auth=A)[2]["version"] == VA, "A did not change"

# 4 -------------------------------------------------------------------------
report = {"library_version": VB, "status": {"entries": {
    eid(SP1): {"unit": "songs", "have": 3, "want": 5, "state": "partial"}}},
    "covers": {eid(SP1): SHA1, eid(FEED): SHA2, "nosuchid": SHA2,
               eid(POD): "not-a-sha"},
    "media": [{"collection": "Lydbok", "path": "/var/lib/vibb/media/Lydbok",
               "files": ["a.mp3"], "bytes": 1234}],
    "disk": {"free": 1000, "total": 5000},
    "battery": {"pct": 80, "charging": False}, "sw": "abc123",
    "engine": "soloist", "storytel": "none", "soloist": "ok",
    "host": "hytta.local", "name": "Hytta", "ssid": "DROP ME"}
st, _h, r = box("POST", "state", report, auth=B)
assert st == 200 and r == {"need": sorted([SHA1, SHA2])}, (st, r)
rep, at = STORE.report(box_id(B))
assert "ssid" not in rep and at
# covers PUT
st, _h, r = box("PUT", f"covers/{SHA1}", raw=PNG, auth=B,
                headers={"Content-Type": "image/jpeg"})
assert st == 400 and r["error"] == "hash mismatch", (st, r)
st, _h, r = box("PUT", f"covers/{SHA1}", raw=JPEG, auth=B,
                headers={"Content-Type": "text/plain"})
assert st == 415
st, _h, r = box("PUT", f"covers/{SHA1}", raw=JPEG,
                headers={"Content-Type": "image/jpeg"})
assert st == 401
st, _h, r = box("PUT", f"covers/{SHA1}", raw=JPEG, auth=B,
                headers={"Content-Type": "image/jpeg"})
assert st == 204 and r == b"", (st, r)
st, _h, r = box("PUT", f"covers/{SHA2}", raw=PNG, auth=B,
                headers={"Content-Type": "image/png"})
assert st == 204
big = b"\xff\xd8\xff" + b"x" * (512 * 1024)
st, _h, r = box("PUT", f"covers/{hashlib.sha256(big).hexdigest()}", raw=big,
                auth=B, headers={"Content-Type": "image/jpeg"})
assert st == 413, st
st, h, r = box("GET", f"covers/{SHA2}", auth=A)
assert st == 200 and r == PNG and h["content-type"] == "image/png"
assert h["cache-control"] == "max-age=31536000, immutable"
assert box("GET", f"covers/{'0' * 64}", auth=A)[0] == 404
assert box("GET", f"covers/{SHA2}")[0] == 401
st, _h, r = box("POST", "state", report, auth=B)
assert r == {"need": []}, r
# a lookup's cover never overrides the box's
STORE.set_lookup_cover(eid(SP1), SHA2)
STORE.set_lookup_cover(eid(SP2), SHA2)
d = pwa("GET", "/library")[2]
es = {e["id"]: e for s in d["sections"] for e in s["entries"]}
assert es[eid(SP1)]["image"] == f"cover:{SHA1}" and es[eid(SP1)]["image_v"] == 1
assert es[eid(SP2)]["image"] == f"cover:{SHA2}"
assert es[eid(FEED)]["image"] == f"cover:{SHA2}"
assert es[eid(POD)]["image"] is None and "image_v" not in es[eid(POD)]
assert d["sections"][0]["image_v"] == 1
# the box's own library carries no PWA decorations
lb = box("GET", "library", auth=B)[2]["library"]
assert all("image" not in e for s in lb["sections"] for e in s["entries"])
st, _h, r = pwa("GET", f"/artwork?path=cover:{SHA1}")
assert st == 200 and r == JPEG
st, _h, r = pwa("GET", f"/library/status?box={box_id(B)}")
assert st == 200 and r["entries"][eid(SP1)]["have"] == 3 and r["as_of"]
assert pwa("GET", "/library/status")[0] == 400
assert pwa("GET", "/library/status?box=nobox")[0] == 404
st, _h, r = pwa("GET", f"/library/status?box={box_id(A)}")
assert r == {"entries": {}, "as_of": None}, r
st, _h, r = pwa("GET", f"/media?box={box_id(B)}")
assert r == {"collections": [{"name": "Lydbok",
                              "path": "/var/lib/vibb/media/Lydbok",
                              "files": ["a.mp3"], "bytes": 1234}],
             "free": 1000, "floor": 0}, r
bx = [x for x in pwa("GET", "/boxes")[2]["boxes"] if x["id"] == box_id(B)][0]
assert bx["battery"] == {"pct": 80, "charging": False} and bx["sw"] == "abc123"
assert bx["host"] == "hytta.local" and bx["name"] == "Hytta"

# 5 -------------------------------------------------------------------------
d = pwa("GET", "/library")[2]
d["sections"][0]["entries"] = [e for e in d["sections"][0]["entries"]
                               if e["target"] != SP1]
st, _h, r = pwa("PUT", "/library", d)
assert st == 200
t = pwa("GET", "/ticks")[2]
assert eid(SP1) not in t[box_id(A)] and eid(SP1) not in t[box_id(B)], t
st, _h, r = pwa("POST", f"/boxes/{box_id(A)}/ticks",
                {"add": [eid(FEED), "notanentry"], "remove": [eid(SP2)]})
assert st == 200 and sorted(r[box_id(A)]) == sorted([eid(POD), eid(FEED)]), r
assert pwa("POST", "/boxes/nobox/ticks", {"add": []})[0] == 404
assert pwa("POST", f"/boxes/{box_id(A)}/ticks", {"add": "x"})[0] == 400
assert pwa("PUT", "/library?box=nobox", d)[0] == 404
assert pwa("PUT", "/library", {"sections": "no"})[0] == 400
lb = box("GET", "library", auth=A)[2]["library"]
assert [e["target"] for s in lb["sections"] for e in s["entries"]] == \
    [FEED, POD], lb

# 6 -------------------------------------------------------------------------
K1T = "https://open.spotify.com/playlist/K1"
PROFILE = {"kari": [{"name": "Kari 1", "target": K1T},
                    {"name": "In Musikk", "target": SP2},
                    {"name": "Kari 2", "target": "https://open.spotify.com/playlist/K2"},
                    {"name": "Manual", "target": FEED}]}
spotify_web.user_playlists = lambda user: list(PROFILE[user])
d = pwa("GET", "/library")[2]
d["sections"].append({"id": "kari", "name": "Kari", "spotify_user": "kari",
                      "entries": []})
st, _h, r = pwa("PUT", f"/library?box={box_id(B)}", d)
assert st == 200
assert APP.profiles.sync_once() in (True, False)   # the kick may have run
time.sleep(0.3)
d = pwa("GET", "/library")[2]
kari = [s for s in d["sections"] if s["id"] == "kari"][0]
assert [e["target"] for e in kari["entries"]] == \
    [K1T, "https://open.spotify.com/playlist/K2"], "manual entries win"
assert all(e["cache"] == 1 for e in kari["entries"])
t = pwa("GET", "/ticks")[2]
K2 = eid("https://open.spotify.com/playlist/K2")
assert K2 in t[box_id(B)] and eid(K1T) in t[box_id(B)], "first fill -> B"
assert K2 not in t[box_id(A)]
# A gets an entry of the section; the next new playlist goes to both
pwa("POST", f"/boxes/{box_id(A)}/ticks", {"add": [K2]})
PROFILE["kari"].append({"name": "Kari 3",
                        "target": "https://open.spotify.com/playlist/K3"})
assert APP.profiles.sync_once() is True
K3 = eid("https://open.spotify.com/playlist/K3")
t = pwa("GET", "/ticks")[2]
assert K3 in t[box_id(A)] and K3 in t[box_id(B)], t
# a playlist gone from the profile leaves the document and the ticks
PROFILE["kari"] = [p for p in PROFILE["kari"]
                   if not p["target"].endswith("K2")]
assert APP.profiles.sync_once() is True
t = pwa("GET", "/ticks")[2]
assert K2 not in t[box_id(A)] and K2 not in t[box_id(B)]


def boom(user):
    raise OSError("offline")


spotify_web.user_playlists = boom
assert APP.profiles.sync_once() is False, "a failed fetch keeps the entries"
d = pwa("GET", "/library")[2]
assert len([s for s in d["sections"] if s["id"] == "kari"][0]["entries"]) == 2

# 7 -------------------------------------------------------------------------
st, _h, r = box("POST", "state", raw=b"{" + b" " * (256 * 1024) + b"}",
                auth=A, headers={"Content-Type": "application/json"})
assert st == 413, st
st, _h, r = box("POST", "import", raw=b"[]", auth=A,
                headers={"Content-Type": "application/json"})
assert st == 400
done("server_sync")
