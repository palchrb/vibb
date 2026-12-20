#!/usr/bin/env python3
"""Phase 5 (AM-191), the server's half: each box's bookmarks mirrored on
the server, and a new box approved as the replacement of an old one
(docs/PLAN-server-phase5.md).

 1. schema 5: a vibb.db at schema 4 gains `bookmarks` and pairs.replaces;
 2. POST state with `bookmarks` (state_report.json): the files are stored
    apart from the report (never in what the PWA reads), the answer is
    {need, bookmarks_ack} (state_answer_bookmarks.json); GET /boxes shows
    {count, at}; `gone` removes; `full` drops every name not listed;
    a report without `bookmarks` leaves them and has no bookmarks_ack;
 3. the name check (state/ or soloist/, .json, no ".."), the sha, data
    that is not a JSON object/array, one file over 128 KB: not stored,
    not acknowledged; the whole value over 192 KB: nothing stored;
 4. GET bookmarks: this box's own files only (bookmarks_answer.json),
    no-store; 401 without a key;
 5. unlink drops a box's bookmarks at once;
 6. replace: POST /link with `replaces` (link_replace.json) -> the
    collect answers {box_id: the old id, key, replaced: true}; ticks,
    hidden copies, settings, waiting Wi-Fi and bookmarks stay; the name
    stays, the host is the new one, the last report is cleared; the old
    key is a 401 at once (a held wait too); the new box's import is a
    409; its GET bookmarks has the old box's files;
 7. the box to replace is gone by collect time: a new box, replaced
    false; `replaces` naming no box is a 404 (nothing approved), a bad
    one a 400;
 8. the log has counts and names only: no bookmark data, no key."""
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time

os.environ["VIBB_WAIT_S"] = "20"    # a held wait outlasts the replace
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from contract_server_files import load, same_shape  # noqa: E402
from server_harness import (  # noqa: E402
    LOG, SECRETS_SEEN, STORE, box, box_id, done, link_box, new_secret, pwa,
    sha256)

import store as server_store  # noqa: E402

REP = load("state_report.json")
BMS = REP["bookmarks"]
ACK = load("state_answer_bookmarks.json")
GOT = load("bookmarks_answer.json")
LINK = load("link_replace.json")
MARK = "FAKE-bookmark-data-marker-7f3a"   # must never reach the log


def rows(table, bid):
    col = "id" if table == "boxes" else "box_id"
    return STORE._q(f"SELECT COUNT(*) AS n FROM {table} WHERE {col}=?",
                    (bid,))[0]["n"]


def held(bid):
    return {r["name"]: r["sha"] for r in STORE._q(
        "SELECT name, sha FROM bookmarks WHERE box_id=?", (bid,))}


def state(tok, bookmarks, **extra):
    st, _h, r = box("POST", "state", dict(extra, bookmarks=bookmarks),
                    auth=tok)
    assert st == 200, (st, r)
    return r


def sha(c):
    return c * 64


# 1 -------------------------------------------------------------------------
old_db = os.path.join(tempfile.mkdtemp(), "vibb.db")
db = sqlite3.connect(old_db, isolation_level=None)
for n in range(1, 5):
    for sql in server_store._MIGRATIONS[n]:
        db.execute(sql)
db.execute("INSERT OR REPLACE INTO meta VALUES ('schema', '4')")
db.execute("INSERT INTO pairs (id, name, host, h, asked_at, expires_at, "
           "state) VALUES ('p', 'n', 'h', 'x', 0, 0, 'waiting')")
db.close()
s5 = server_store.Store(old_db)
assert s5._q("SELECT v FROM meta WHERE k='schema'")[0]["v"] \
    == str(server_store.SCHEMA)          # 5, and on to today's (6: news)
assert s5._q("SELECT replaces FROM pairs")[0]["replaces"] is None
assert s5._q("SELECT COUNT(*) AS n FROM bookmarks")[0]["n"] == 0
s5.db.close()
print("1. a schema 4 vibb.db migrates to 5 (bookmarks, pairs.replaces) OK")

# 2 -------------------------------------------------------------------------
A = link_box("Stua", "stua.local")
a = box_id(A)
bms = json.loads(json.dumps(BMS).replace("ep12", MARK))
r = state(A, bms, name="Stua", status={"entries": {}})
same_shape(ACK, r, "state answer", maps={"bookmarks_ack"})
assert r["bookmarks_ack"] == ACK["bookmarks_ack"], r
assert held(a) == ACK["bookmarks_ack"]
kept, _at = STORE.report(a)
assert "bookmarks" not in kept and MARK not in json.dumps(kept), kept
for path in ("/boxes", f"/library/status?box={a}", f"/wifi?box={a}",
             f"/boxes/{a}/settings", f"/media?box={a}", "/library"):
    st, _h, body = pwa("GET", path)
    assert st == 200 and MARK not in json.dumps(body), (path, body)
mine = [b for b in pwa("GET", "/boxes")[2]["boxes"] if b["id"] == a][0]
assert mine["bookmarks"]["count"] == 2, mine
assert abs(mine["bookmarks"]["at"] - time.time()) < 60, mine
# a report without bookmarks: nothing changes, no bookmarks_ack
r = state(A, None, name="Stua")
assert set(r) == {"need"} and len(held(a)) == 2, r
# gone
r = state(A, {"files": {}, "gone": ["soloist/order-0123456789ab.json"],
              "full": False})
assert r["bookmarks_ack"] == {} and set(held(a)) == {
    "state/snipp-snapp-snute.json"}
# a changed file: the new sha; then full keeps only what is listed
state(A, {"files": {"state/b.json": {"sha": sha("b"), "data": {"pos": 1}},
                    "state/c.json": {"sha": sha("c"), "data": {"pos": 2}}},
          "gone": [], "full": False})
assert len(held(a)) == 3
r = state(A, {"files": {"state/c.json": {"sha": sha("d"), "data": [1]}},
              "gone": [], "full": True})
assert r["bookmarks_ack"] == {"state/c.json": sha("d")}, r
assert held(a) == {"state/c.json": sha("d")}, held(a)
print("2. stored apart, acknowledged by name/sha, gone, full, count shown OK")

# 3 -------------------------------------------------------------------------
before = held(a)
bad = {n: {"sha": sha("e"), "data": {"pos": 3}} for n in (
    "state/../../etc/passwd.json", "../state/x.json", "other/x.json",
    "state/x.txt", "state/with space.json", "state/" + "x" * 201 + ".json",
    "soloist/a/../../b.json", "state/ok.json\n")}
bad["state/badsha.json"] = {"sha": "nope", "data": {"pos": 1}}
bad["state/upper.json"] = {"sha": sha("E"), "data": {"pos": 1}}
bad["state/scalar.json"] = {"sha": sha("f"), "data": "a string"}
bad["state/nodata.json"] = {"sha": sha("f")}
bad["state/big.json"] = {"sha": sha("a"), "data": {"x": "y" * (128 * 1024)}}
good = {"soloist/deep/order-1.json": {"sha": sha("1"), "data": {"o": [1]}}}
r = state(A, {"files": dict(bad, **good), "gone": ["../x.json"],
              "full": False})
assert r["bookmarks_ack"] == {"soloist/deep/order-1.json": sha("1")}, r
assert held(a) == dict(before, **{"soloist/deep/order-1.json": sha("1")})
# just under one file's cap is taken
under = {"x": "y" * (128 * 1024 - 20)}
assert len(json.dumps(under, separators=(",", ":"))) <= 128 * 1024
r = state(A, {"files": {"state/under.json": {"sha": sha("2"), "data": under}},
              "gone": [], "full": False})
assert r["bookmarks_ack"] == {"state/under.json": sha("2")}, r
# the whole value over 192 KB (the body under the 256 KB cap): nothing
two = {f"state/half{i}.json": {"sha": sha("3"), "data": {
    "x": "y" * (100 * 1024)}} for i in range(2)}
r = state(A, {"files": two, "gone": ["state/c.json"], "full": True})
assert r["bookmarks_ack"] == {} and "state/c.json" in held(a), r
# not a dict, files not a dict: no harm
assert state(A, ["x"]).get("bookmarks_ack") is None
assert state(A, {"files": ["x"], "gone": "y"})["bookmarks_ack"] == {}
print("3. names, sha, data, the 128 KB file and 192 KB report caps OK")

# 4 -------------------------------------------------------------------------
B = link_box("Hytta", "hytta.local")
b = box_id(B)
state(B, {"files": {"state/hytta.json": {"sha": sha("9"), "data": {"h": 1}}},
          "gone": [], "full": False})
st, h, r = box("GET", "bookmarks", auth=B)
assert st == 200 and r == {"files": {"state/hytta.json": {"h": 1}}}, r
assert h.get("cache-control") == "no-store", h
st, _h, r = box("GET", "bookmarks", auth=A)
assert st == 200 and "state/hytta.json" not in r["files"], r
assert set(r["files"]) == set(held(a)), r
assert box("GET", "bookmarks")[0] == 401
assert box("GET", "bookmarks", auth=b + ".wrongkey")[0] == 401
# the answer as the file has it
state(A, dict(BMS, full=True))
st, _h, r = box("GET", "bookmarks", auth=A)
same_shape(GOT, r, "GET bookmarks", opaque={"files"})   # data: the files
assert r == GOT, r
print("4. GET bookmarks: this box's own only, as the file has it OK")

# 5 -------------------------------------------------------------------------
assert rows("bookmarks", b) == 1
assert pwa("POST", f"/boxes/{b}/unlink")[2] == {"ok": True}
assert rows("bookmarks", b) == 0 and rows("bookmarks", a) == 2
print("5. unlink drops the box's bookmarks at once OK")

# 6 -------------------------------------------------------------------------
lib = {"sections": [{"id": "m", "name": "Musikk", "entries": [
    {"name": "Pod", "target": "https://radio.nrk.no/podkast/replace_pod",
     "cache": 5},
    {"name": "Liste", "target": "https://open.spotify.com/playlist/REPL0",
     "cache": 1}]}]}
assert box("POST", "import", {"library": lib}, auth=A)[0] == 200
pod = server_store.target_id(lib["sections"][0]["entries"][0]["target"])
assert pwa("POST", f"/boxes/{a}/ticks", {"add": [], "remove": [pod]})[0] == 200
settings = dict(REP["settings"], base_rev=0)
state(A, None, settings=settings, host="stua.local", name="Stua")
assert pwa("PUT", f"/boxes/{a}/settings", {"volume_cap": 60})[0] == 200
assert pwa("POST", "/wifi", {"ssid": "Hytta", "password": "FAKE-pw-replace-1",
                             "boxes": [a]})[0] == 200
SECRETS_SEEN.append("FAKE-pw-replace-1")
ticks0 = sorted(pwa("GET", "/ticks")[2][a])
settings0 = pwa("GET", f"/boxes/{a}/settings")[2]["values"]
wifi0 = [w["ssid"] for w in pwa("GET", f"/wifi?box={a}")[2]["pending"]]
bm0 = box("GET", "bookmarks", auth=A)[2]
assert ticks0 and settings0["volume_cap"] == 60 and wifi0 == ["Hytta"]
assert rows("retained", a) == 1 and len(bm0["files"]) == 2

# the old box holds a wait while it is replaced
WAITED = {}
v = box("GET", "wait?v=&t=1", auth=A)[2]["version"]
th = threading.Thread(target=lambda: WAITED.update(
    st=box("GET", f"wait?v={v}&t=30", auth=A)[0], end=time.time()))
th.start()
time.sleep(0.5)

s = new_secret()
SECRETS_SEEN.append(s)
st, _h, r = box("POST", "pair/start", {"name": "Nytt kort", "host":
                                       "stua-2.local", "h": sha256(s)})
pid = r["pair_id"]
req = {"pair_id": pid, "s": s, "replaces": a}
same_shape(LINK["approve"], req, "approve request")
assert pwa("POST", "/link", req)[:3:2] == (200, {"ok": True})
t_collect = time.time()
st, _h, r = box("GET", f"pair/{pid}?proof={s}")
assert st == 200, (st, r)
SECRETS_SEEN.append(r["key"])
same_shape(LINK["collect"], r, "collect answer")
assert r["box_id"] == a and r["replaced"] is True, r
NEW = f"{a}.{r['key']}"
th.join(10)
assert WAITED.get("st") == 401, WAITED
assert WAITED["end"] - t_collect < 2.5, "the held wait answered 401 at once"
for path in ("library", "bookmarks", "settings"):
    assert box("GET", path, auth=A)[0] == 401, path
assert box("POST", "state", {"name": "x"}, auth=A)[0] == 401
assert box("GET", "library", auth=NEW)[0] == 200
one = [x for x in pwa("GET", "/boxes")[2]["boxes"] if x["id"] == a]
assert len(one) == 1 and one[0]["name"] == "Stua", one
assert one[0]["host"] == "stua-2.local", one
assert one[0]["bookmarks"]["count"] == 2
assert STORE.report(a) == ({}, None), "the last report is cleared"
assert sorted(pwa("GET", "/ticks")[2][a]) == ticks0
assert rows("retained", a) == 1
assert pwa("GET", f"/boxes/{a}/settings")[2]["values"] == settings0
assert [w["ssid"] for w in pwa("GET", f"/wifi?box={a}")[2]["pending"]] == wifi0
assert box("GET", "bookmarks", auth=NEW)[2] == bm0
st, _h, r = box("POST", "import", {"library": {"sections": []}}, auth=NEW)
assert (st, r) == (409, {"error": "imported already"}), (st, r)
assert box("GET", "library", auth=NEW)[2]["library"]["sections"], \
    "the empty library was not merged"
# the new box's wait and settings: the same row
assert box("GET", "settings", auth=NEW)[2]["values"]["volume_cap"] == 60
print("6. replace: the row is taken over, the old key is dead at once, "
      "import 409 OK")

# 7 -------------------------------------------------------------------------
C = link_box("Gammel", "gammel.local")
c = box_id(C)
s = new_secret()
SECRETS_SEEN.append(s)
pid = box("POST", "pair/start", {"name": "Ny", "host": "ny.local",
                                 "h": sha256(s)})[2]["pair_id"]
assert pwa("POST", "/link", {"pair_id": pid, "s": s,
                             "replaces": "nosuchbox"})[:3:2] == (
    404, {"error": "no such box"})
assert pwa("POST", "/link", {"pair_id": pid, "s": s, "replaces": 7})[0] == 400
assert pwa("POST", "/link", {"pair_id": pid, "s": s,
                             "replaces": "../x"})[0] == 400
assert box("GET", f"pair/{pid}?proof={s}")[0] == 202, "still waiting"
assert pwa("POST", "/link", {"pair_id": pid, "s": s, "replaces": c})[0] == 200
assert pwa("POST", f"/boxes/{c}/unlink")[0] == 200     # gone meanwhile
st, _h, r = box("GET", f"pair/{pid}?proof={s}")
SECRETS_SEEN.append(r["key"])
assert st == 200 and r["box_id"] != c and r["replaced"] is False, r
assert [x["name"] for x in pwa("GET", "/boxes")[2]["boxes"]
        if x["id"] == r["box_id"]] == ["Ny"]
# a plain pairing's answer is as before: no `replaced`
s = new_secret()
SECRETS_SEEN.append(s)
pid = box("POST", "pair/start", {"name": "Kjøkken", "host": "k.local",
                                 "h": sha256(s)})[2]["pair_id"]
assert pwa("POST", "/link", {"pair_id": pid, "s": s})[0] == 200
st, _h, r = box("GET", f"pair/{pid}?proof={s}")
SECRETS_SEEN.append(r["key"])
assert st == 200 and set(r) == {"box_id", "key"}, r
print("7. the box to replace gone: a new box; a bad replaces refused OK")

# 8 -------------------------------------------------------------------------
text = LOG.getvalue()
assert MARK not in text and "snipp-snapp-snute/ep12" not in text
assert "bookmarks: box" in text and "box replaced:" in text
print("8. the log has counts and names, no bookmark data OK")

done("server_bookmarks")
