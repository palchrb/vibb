#!/usr/bin/env python3
"""AM-185: the server's half of contracts/server/. The real server
(tests/server_harness.py) takes the box's bodies as the files have them and
answers with exactly the files' keys:

 1. pair_start.json: the request is taken, the answer has its keys;
 2. import_request.json: the box's first-link body is taken whole (its
    names and entries land in the shared library);
 3. library_answer.json: GET library for that box, with `retain`;
 4. state_report.json: POST state is taken and kept key for key (the
    server's REPORT_KEYS are the file's keys, `bookmarks` stored apart),
    its answer is {need} (+ bookmarks_ack when it had bookmarks);
 5. boxes_answer.json: GET /boxes, with a box that reported and a pending
    pairing, and the report's battery/disk/retained/sw passed through;
 6. ticks_answer.json: GET /ticks, a box id -> entry ids map."""
import copy
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from contract_server_files import load, same_shape  # noqa: E402
from server_harness import (  # noqa: E402
    STORE, box, box_id, done, link_box, new_secret, pwa, sha256)

import store as server_store  # noqa: E402  (server/, on the harness's path)

# 1 -------------------------------------------------------------------------
PAIR = load("pair_start.json")
req = dict(PAIR["request"], h=sha256(new_secret()))
st, _h, r = box("POST", "pair/start", req)
assert st == 200, (st, r)
same_shape(PAIR["answer"], r, "pair_start answer")
assert r["expires_in"] == PAIR["answer"]["expires_in"]
pending = r["pair_id"]
print("1. pair/start takes the request, answers the file's keys OK")

# 2 -------------------------------------------------------------------------
IMP = load("import_request.json")
tok = link_box("stua", "stua.local")
bid = box_id(tok)
logo = b"\xff\xd8\xff\xe0" + b"contract-logo" * 20
lsha = hashlib.sha256(logo).hexdigest()
st, _h, _r = box("PUT", f"covers/{lsha}", raw=logo, auth=tok,
                 headers={"Content-Type": "image/jpeg"})
assert st == 204, st
body = copy.deepcopy(IMP)
body["library"]["sections"][0]["image"] = f"cover:{lsha}"   # a cover it has
st, _h, r = box("POST", "import", body, auth=tok)
assert st == 200 and set(r) == {"version"}, (st, r)
doc = pwa("GET", "/library")[2]
names = {e["id"]: e["name"] for s in doc["sections"] for e in s["entries"]}
for s in IMP["library"]["sections"]:
    for e in s["entries"]:
        assert names.get(e["id"]) == e["name"], (e, names)
print("2. POST import takes the box's library as the file has it OK")

# 3 -------------------------------------------------------------------------
LIB = load("library_answer.json")
bok = IMP["library"]["sections"][1]["entries"][0]
st, _h, _r = pwa("POST", f"/boxes/{bid}/ticks", {"add": [], "remove": [bok["id"]]})
assert st == 200, st
st, h, r = box("GET", "library", auth=tok)
assert st == 200 and h.get("etag") == f'"{r["version"]}"', (st, h)
same_shape(LIB, r, "library answer")
assert r["library"]["retain"] == [bok["target"]], r["library"]
assert len(r["version"]) == len(LIB["version"])
print("3. GET library has the file's keys, `retain` included OK")

# 4 -------------------------------------------------------------------------
REP = load("state_report.json")
assert set(REP) == set(server_store.REPORT_KEYS), \
    ("the server keeps other keys than the box sends",
     set(REP) ^ set(server_store.REPORT_KEYS))
rep = dict(REP, covers={})
st, _h, r = box("POST", "state", rep, auth=tok)
# phase 5: a report with `bookmarks` is answered with `bookmarks_ack` too
assert st == 200 and set(r) == {"need", "bookmarks_ack"}, (st, r)
kept, _at = STORE.report(bid)
assert "bookmarks" not in kept, "bookmarks are stored apart"
same_shape({k: v for k, v in rep.items() if k != "bookmarks"}, kept,
           "kept report", maps={"status.entries", "covers", "newest"},
           opaque={"newest{}"})
# "Nytt": the box's newest item per entry is kept as sent (`unsure` only
# where the box says so)
assert kept["newest"] == REP["newest"], kept["newest"]
# the box's ledgers (AM-149/153): kept as sent; numbers only, junk dropped
assert kept["stats"] == REP["stats"], kept["stats"]
junk = server_store.stats_report({
    "bt": {"count": True, "bt_play_s": 5}, "extra": "x",
    "charge": {"current": {"on_s": 60, "start_pct": 300, "last_pct": "77",
                           "who": "x"},
               "last": {"on_s": 9, "by": {"bt": 61, "evil": 1, "local": None}}}})
assert junk == {"bt": None, "charge": {
    "current": {"on_s": 60, "start_pct": None, "last_pct": None},
    "last": {"on_s": 9, "by": {"bt": 61, "local": 0, "sonos": 0},
             "start_pct": None, "end_pct": None}}}, junk
assert server_store.stats_report("x") is None
st, _h, r = box("POST", "state", dict(rep, bookmarks=None), auth=tok)
assert st == 200 and set(r) == {"need"}, (st, r)
st, _h, r = pwa("GET", f"/library/status?box={bid}")
assert st == 200 and r["entries"] == REP["status"]["entries"], r
print("4. POST state: every key the file has is kept, `newest` as sent, the answer is {need} OK")

# 5 -------------------------------------------------------------------------
BOXES = load("boxes_answer.json")
link_box("hytta", "hytta.local")           # a box with no report yet
st, _h, r = pwa("GET", "/boxes")
assert st == 200, st
same_shape(BOXES, r, "GET /boxes")
mine = [b for b in r["boxes"] if b["id"] == bid][0]
for k in ("battery", "disk", "retained", "sw", "stats"):
    assert mine[k] == REP[k], (k, mine[k])
assert [p["pair_id"] for p in r["pending"]] == [pending], r["pending"]
print("5. GET /boxes has the file's keys; the report passes through OK")

# 6 -------------------------------------------------------------------------
TICKS = load("ticks_answer.json")
st, _h, r = pwa("GET", "/ticks")
assert st == 200, st
same_shape(TICKS, r, "GET /ticks", maps={""})
assert set(r) == {b["id"] for b in pwa("GET", "/boxes")[2]["boxes"]}
assert all(isinstance(i, str) for ids in r.values() for i in ids)
print("6. GET /ticks: box id -> entry ids OK")

done("contract_server_answers")
