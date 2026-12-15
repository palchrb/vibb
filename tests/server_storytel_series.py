#!/usr/bin/env python3
"""The vibb server carries a Storytel series entry's "Hele serien" choice
("storytel": "series", owner 2026-12-15) with no code of its own: its
store normalizes through the box's libdoc. Pins: the phone app's PUT
keeps it, the phone and the box read it back, a bad value or a non-series
target is refused (400), and a document without it is stored exactly as
before (the version a box holds does not move)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server_harness import box, box_id, done, link_box, pwa  # noqa: E402


def entries(lib):
    return [e for s in lib["sections"] for e in s["entries"]]


STUE = link_box("Stue", "stue.local")
plain = {"sections": [{"id": "boker", "name": "Bøker", "entries": [
    {"id": "s1", "name": "Tullserien", "target": "storytel:series:7001",
     "cache": -1}]}]}
st, _h, _r = pwa("PUT", f"/library?box={box_id(STUE)}", plain)
assert st == 200, (st, _r)
v1 = box("GET", "library", auth=STUE)[2]["version"]
got = entries(box("GET", "library", auth=STUE)[2]["library"])[0]
assert "storytel" not in got, got

whole = {"sections": [{"id": "boker", "name": "Bøker", "entries": [
    dict(plain["sections"][0]["entries"][0], storytel="series", cache=3)]}]}
st, _h, _r = pwa("PUT", "/library", whole)
assert st == 200, (st, _r)
doc = pwa("GET", "/library")[2]
doc = doc.get("library", doc)
assert entries(doc)[0]["storytel"] == "series" and entries(doc)[0]["cache"] == 3
r = box("GET", "library", auth=STUE)[2]
assert entries(r["library"])[0]["storytel"] == "series", r
assert r["version"] != v1

for bad in ({"storytel": "every"},
            {"storytel": "series", "target": "storytel:book:9"},
            {"storytel": "series", "target": "https://radio.nrk.no/podkast/x"}):
    e = dict(plain["sections"][0]["entries"][0], **bad)
    st, _h, _r = pwa("PUT", "/library",
                     {"sections": [{"name": "Bøker", "entries": [e]}]})
    assert st == 400, (bad, st, _r)

st, _h, _r = pwa("PUT", "/library", plain)
assert st == 200
r = box("GET", "library", auth=STUE)[2]
assert "storytel" not in entries(r["library"])[0]
assert r["version"] == v1, "back to the plain document: the same version"
done("server_storytel_series")
