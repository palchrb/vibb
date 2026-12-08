#!/usr/bin/env python3
"""The Soloist API key, set once in the server app and delivered to the
boxes (owner 2026-12-08, the AM-188 desired-state pattern).

 1. GET /soloist/key before any key: set false, no box waits;
 2. POST /soloist/key validates with the box's own rule (a string, at
    most 512, printable, no whitespace); a 400 never echoes the key;
    JSON content type and the Host allowlist apply;
 3. a key set: the answer (soloist_key.json) says set/changed_at and per
    box whether it waits, never the key; the key sits in
    secrets/soloist.json (0600, 0700 dir), not in vibb.db;
 4. wait?k=: carries soloist_key_version, answers at once when it
    differs, holds when not, and wakes when the key changes;
 5. GET soloist/key (soloist_key_item.json): the key, no-store, for an
    authenticated box only; a box whose report names another engine
    gets 409 and no key;
 6. a box's report of how it took the key ({version, result}) ends its
    waiting; anything else in that field is dropped;
 7. the same key again changes nothing; "" removes it (a new version,
    api_key null); removing again changes nothing; a box linked later
    waits for a key set after;
 8. the key is in no log line, no PWA answer, no stored report."""
import json
import os
import stat
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from contract_server_files import load, same_shape  # noqa: E402
from server_harness import (  # noqa: E402
    DATA, STORE, assert_no_secrets_in_log, box, box_id, done, link_box, pwa)

ITEM, CARD = load("soloist_key_item.json"), load("soloist_key.json")
K1 = CARD["request"]["api_key"]
K2 = "FAKE-soloist-second-key-abcdef"
VAULT = os.path.join(DATA, "secrets", "soloist.json")
ANSWERS = []


def card(method="GET", body=None, **kw):
    st, h, r = pwa(method, "/soloist/key", body, **kw)
    ANSWERS.append(json.dumps(r))
    return st, h, r


A, B = link_box("Stua", "stua.local"), link_box("Hytta", "hytta.local")
a, b = box_id(A), box_id(B)
assert box("POST", "state", {"engine": "soloist", "soloist": "needs-key"},
           auth=A)[0] == 200
assert box("POST", "state", {"engine": "golibrespot"}, auth=B)[0] == 200

# 1 -------------------------------------------------------------------------
st, h, r = card()
assert st == 200 and r["set"] is False and r["changed_at"] is None, r
assert [x["waiting"] for x in r["boxes"]] == [False, False], r
assert h.get("cache-control") == "no-store"
print("1. no key: set false, nothing waits OK")

# 2 -------------------------------------------------------------------------
for bad in ({}, {"api_key": None}, {"api_key": 12345},
            {"api_key": "FAKE-" + "x" * 600}, {"api_key": "FAKE key"},
            {"api_key": "FAKE-\tkey"}, {"api_key": "FAKE-\x01key"}):
    st, _h, r = card("POST", bad)
    assert (st, r) == (400, {"error": "bad-key-shape"}), (bad, st, r)
st, _h, _r = pwa("POST", "/soloist/key", raw=json.dumps(CARD["request"]).encode(),
                 headers={"Content-Type": "text/plain"})
assert st == 415, st
assert pwa("POST", "/soloist/key", CARD["request"], host="evil.test")[0] == 403
assert pwa("GET", "/soloist/key", host="evil.test")[0] == 403
assert not os.path.exists(VAULT) and card()[2]["set"] is False
print("2. the box's shape rule, no echo; CSRF and host rules OK")

# 3 -------------------------------------------------------------------------
ver = box("GET", "library", auth=A)[2]["version"]
st, _h, r = box("GET", f"wait?v={ver}&k=", auth=A)
assert r["soloist_key_version"] == "", r
got = {}
hold = threading.Thread(target=lambda: got.update(r=box(
    "GET", f"wait?v={ver}&k=", auth=A)[2]))
t0 = time.monotonic()
hold.start()
time.sleep(0.3)
st, _h, r = card("POST", CARD["request"])
hold.join()
assert st == 200, (st, r)
same_shape(CARD["answer"], r, "POST /soloist/key")
assert r["set"] is True and isinstance(r["changed_at"], float), r
assert {x["id"]: x["waiting"] for x in r["boxes"]} == {a: True, b: True}, r
assert stat.S_IMODE(os.stat(VAULT).st_mode) == 0o600
assert stat.S_IMODE(os.stat(os.path.dirname(VAULT)).st_mode) == 0o700
assert json.load(open(VAULT))["key"] == K1
for name in os.listdir(DATA):
    p = os.path.join(DATA, name)
    if name.startswith("vibb.db") and os.path.isfile(p):
        assert K1.encode() not in open(p, "rb").read(), f"{name} has it"
print("3. set: write-only answer, kept in secrets/soloist.json (0600) OK")

# 4 -------------------------------------------------------------------------
assert time.monotonic() - t0 < 2, "setting the key wakes the wait"
V1 = got["r"]["soloist_key_version"]
assert len(V1) == 16, got
t0 = time.monotonic()
st, _h, r = box("GET", f"wait?v={ver}&k={V1}", auth=A)
assert time.monotonic() - t0 > 2 and r["soloist_key_version"] == V1
st, _h, r = box("GET", f"wait?v={ver}", auth=A)
assert "soloist_key_version" not in r, "a box that sends no k gets none"
print("4. wait?k=: the version, held when the same, woken by a change OK")

# 5 -------------------------------------------------------------------------
st, h, r = box("GET", "soloist/key", auth=A)
assert st == 200 and h.get("cache-control") == "no-store", (st, h)
same_shape(ITEM, r, "GET soloist/key")
assert r == {"version": V1, "api_key": K1}, "the box gets the key"
assert box("GET", "soloist/key")[0] == 401
st, h, r = box("GET", "soloist/key", auth=B)
assert (st, r) == (409, {"error": "engine-not-soloist"}), (st, r)
print("5. GET soloist/key: the key for a Soloist box only, never cached OK")

# 6 -------------------------------------------------------------------------
assert box("POST", "state", {"engine": "soloist", "soloist": "ok",
                             "soloist_key": {"version": V1,
                                             "result": "applied"}},
           auth=A)[0] == 200
assert box("POST", "state", {"engine": "golibrespot", "soloist_key": {
    "version": V1, "result": "skipped"}}, auth=B)[0] == 200
r = card()[2]
rows = {x["id"]: x for x in r["boxes"]}
assert rows[a]["waiting"] is False and rows[a]["soloist"] == "ok", rows
assert rows[a]["key"] == {"version": V1, "result": "applied"}
assert rows[b]["waiting"] is False and rows[b]["engine"] == "golibrespot"
assert box("POST", "state", {"engine": "soloist", "soloist_key": {
    "version": V1, "result": "applied", "api_key": K1}}, auth=A)[0] == 200
assert box("POST", "state", {"engine": "soloist", "soloist_key": {
    "version": V1, "result": "stolen"}}, auth=A)[0] == 200
assert STORE.report(a)[0]["soloist_key"] is None
assert {x["id"]: x["waiting"] for x in card()[2]["boxes"]}[a] is True
assert box("POST", "state", {"engine": "soloist", "soloist": "ok",
                             "soloist_key": {"version": V1,
                                             "result": "applied"}},
           auth=A)[0] == 200
print("6. the box's report ends its waiting; other fields dropped OK")

# 7 -------------------------------------------------------------------------
assert card("POST", CARD["request"])[2]["set"] is True
assert box("GET", "soloist/key", auth=A)[2]["version"] == V1, "same key"
r = card("POST", {"api_key": ""})[2]
assert r["set"] is False and r["changed_at"] is not None, r
item = box("GET", "soloist/key", auth=A)[2]
V2 = item["version"]
assert V2 != V1 and item["api_key"] is None, item
assert "key" not in json.load(open(VAULT))
assert {x["id"]: x["waiting"] for x in r["boxes"]}[a] is True, "removal waits"
card("POST", {"api_key": ""})
assert box("GET", "soloist/key", auth=A)[2]["version"] == V2, "nothing new"
r = card("POST", {"api_key": K2})[2]
C = box_id(link_box("Mormor", "mormor.local"))
rows = {x["id"]: x for x in card()[2]["boxes"]}
assert rows[C]["waiting"] is True and rows[C]["key"] is None, rows
assert r["set"] is True
print("7. same key: nothing; removal: new version, null; later boxes wait OK")

# 8 -------------------------------------------------------------------------
for text in ANSWERS:
    assert K1 not in text and K2 not in text, "a key in a PWA answer"
for bid in (a, b, C):
    assert K1 not in json.dumps(STORE.report(bid)[0])
assert_no_secrets_in_log(extra=(K1, K2))
print("8. no key in a log line, a PWA answer or a stored report OK")

done("server_soloist_key")
