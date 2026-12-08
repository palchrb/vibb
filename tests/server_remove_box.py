#!/usr/bin/env python3
"""AM-187: a box the server app removes is gone for good, and removing
is idempotent.

A box unlinked on its own page (POST /server/unlink on the box) stays on
the server as "not seen". The server app's box sheet removes it with the
same route, POST /boxes/<id>/unlink:

 1. a box that reported, has ticks and hidden copies, and has not been
    seen for a day: removed -> its row (report, key), ticks and retained
    rows are gone; GET /boxes, /ticks, /library/status?box= know it no
    more; its key is a 401;
 2. removing it again, or an id never seen: {"ok": true} (no error for
    the parent to read);
 3. the sheet: a box that is not online says "Remove this box" /
    "Remove “{name}”" / "“{name}” is removed"; an online one keeps the
    unlink words; both POST the same route."""
import hashlib
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server_harness import (  # noqa: E402
    REPO, STORE, box, box_id, done, link_box, pwa)

POD = "https://radio.nrk.no/podkast/remove_pod"
SP = "https://open.spotify.com/playlist/REMOVE0"


def eid(t):
    return hashlib.sha1(t.encode()).hexdigest()[:8]


def rows(table, bid):
    col = "id" if table == "boxes" else "box_id"
    return STORE._q(f"SELECT COUNT(*) AS n FROM {table} WHERE {col}=?",
                    (bid,))[0]["n"]


# 1 -------------------------------------------------------------------------
OLD, KEEP = link_box("Gammel", "gammel.local"), link_box("Stua", "stua.local")
bid = box_id(OLD)
lib = {"sections": [{"id": "m", "name": "Musikk", "entries": [
    {"name": "Pod", "target": POD, "cache": 5},
    {"name": "Liste", "target": SP, "cache": 1}]}]}
assert box("POST", "import", {"library": lib}, auth=OLD)[0] == 200
assert pwa("POST", f"/boxes/{box_id(KEEP)}/ticks",
           {"add": [eid(POD), eid(SP)], "remove": []})[0] == 200
assert pwa("POST", f"/boxes/{bid}/ticks",
           {"add": [], "remove": [eid(POD)]})[0] == 200     # a hidden copy
assert box("POST", "state", {"name": "Gammel", "sw": "ee3d7be (server)",
                             "retained": {"count": 1, "bytes": 10}},
           auth=OLD)[0] == 200
assert rows("boxes", bid) and rows("ticks", bid) and rows("retained", bid)
with STORE.tx() as db:                       # last seen a day ago
    db.execute("UPDATE boxes SET last_seen=? WHERE id=?",
               (time.time() - 86400, bid))
mine = [b for b in pwa("GET", "/boxes")[2]["boxes"] if b["id"] == bid][0]
assert mine["online"] is False, mine

st, _h, r = pwa("POST", f"/boxes/{bid}/unlink")
assert (st, r) == (200, {"ok": True}), (st, r)
for table in ("boxes", "ticks", "retained"):
    assert rows(table, bid) == 0, f"{table} still has the removed box"
assert bid not in [b["id"] for b in pwa("GET", "/boxes")[2]["boxes"]]
assert bid not in pwa("GET", "/ticks")[2]
assert pwa("GET", f"/library/status?box={bid}")[0] == 404
assert pwa("GET", f"/media?box={bid}")[0] == 404
assert box("GET", "library", auth=OLD)[:3:2] == (401, {"error": "unlinked"})
# the other box and the shared library are untouched
assert sorted(pwa("GET", "/ticks")[2][box_id(KEEP)]) == sorted([eid(POD), eid(SP)])
assert box("GET", "library", auth=KEEP)[0] == 200
print("1. removed: row, report, ticks and hidden copies gone; key refused OK")

# 2 -------------------------------------------------------------------------
gen = STORE.gen
for gone in (bid, "nevertherebox"):
    st, _h, r = pwa("POST", f"/boxes/{gone}/unlink")
    assert (st, r) == (200, {"ok": True}), (gone, st, r)
assert STORE.gen == gen, "removing nothing wakes no box"
print("2. removing a box already gone, or never there: {\"ok\": true} OK")

# 3 -------------------------------------------------------------------------
js = open(os.path.join(REPO, "pi", "web", "app.js"), encoding="utf-8").read()
fn = js[js.index("function openBox(b)"):]
fn = fn[:fn.index("\n}\n")]
assert "const gone = !b.online;" in fn
for words in ('gone ? T("Remove this box") : T("Unlink this box")',
              'gone ? T("Remove “{name}”", { name: b.name })',
              'toast(gone ? T("“{name}” is removed", { name: b.name })'):
    assert words in fn, words
assert fn.count('"/unlink"') == 1, "one route for both"
print("3. the sheet says Remove for a box that is not online OK")

done("server_remove_box")
