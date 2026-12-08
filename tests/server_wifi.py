#!/usr/bin/env python3
"""AM-188: Wi-Fi networks added in the server app, delivered to a box at
its next contact (docs/PLAN-server.md, "Phase 4 pre-step").

 1. POST /wifi {ssid, password?, hidden?, boxes}: one delivery per box;
    bad input is a 400 whose text never holds the password; an unknown
    box is a 404 with nothing saved; the answer is write-only (no
    password, contracts/server/wifi_add.json);
 2. the password is only in secrets/wifi.json (0600, in the 0700 dir):
    not in vibb.db (or its WAL), not in the log, not in any PWA answer;
 3. GET /wifi?box=: the names the box's last report gave (sanitized:
    names only, anything else in the report's `wifi` dropped) and what
    waits for it (contracts/server/wifi_answer.json);
 4. GET wait?w=: carries `wifi` + `wifi_version` (wait_answer_wifi.json),
    answers at once when they differ from `w`, holds when not, and wakes
    when a network is added; without `w` the answer has no `wifi`;
 5. GET wifi/<id>: the item with its password, no-store, only for its
    own box (wifi_item_answer.json);
 6. POST wifi/<id> {ok}: saved -> row and password gone; not saved ->
    password gone, the row shows "failed"; a second confirm is a 404
    (the box is done either way) (wifi_done.json);
 7. the same name again for a box replaces it (a mistyped password);
    POST /wifi/<id>/remove takes one back, idempotently;
 8. removing a box drops its waiting networks and their passwords;
 9. a password lost from the vault: the item is 404 and shows failed;
    a new Store drops vault entries no row waits for;
10. CSRF and host rules; at most 20 waiting per box."""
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

import store as server_store  # noqa: E402
import wifivault  # noqa: E402

PW1 = "FAKE-test-password-one"
PW2 = "FAKE-test-password-two"
PW3 = "FAKE-test-password-three"
ALL_PW = (PW1, PW2, PW3)
VAULT = os.path.join(DATA, "secrets", "wifi.json")
ADD, ANS = load("wifi_add.json"), load("wifi_answer.json")
WAIT, ITEM = load("wait_answer_wifi.json"), load("wifi_item_answer.json")
DONE = load("wifi_done.json")


def vault():
    try:
        return json.load(open(VAULT))
    except FileNotFoundError:
        return {}


def no_pw(obj, where):
    text = json.dumps(obj)
    for p in ALL_PW:
        assert p not in text, f"{where} carries a password"


A, B = link_box("Stua", "stua.local"), link_box("Hytta", "hytta.local")
a, b = box_id(A), box_id(B)

# 1 -------------------------------------------------------------------------
for bad in ({"ssid": "", "password": PW1, "boxes": [a]},
            {"ssid": "x" * 33, "password": PW1, "boxes": [a]},
            {"ssid": "æøå" * 6, "password": PW1, "boxes": [a]},   # 36 bytes
            {"ssid": "Bad\nname", "password": PW1, "boxes": [a]},
            {"ssid": "Hytta", "password": "FAKE-7c", "boxes": [a]},
            {"ssid": "Hytta", "password": PW1 + "x" * 50, "boxes": [a]},
            {"ssid": "Hytta", "password": "FAKE-pässword", "boxes": [a]},
            {"ssid": "Hytta", "password": 12345678, "boxes": [a]},
            {"ssid": "Hytta", "password": PW1, "boxes": []},
            {"ssid": "Hytta", "password": PW1, "boxes": [a, a]},
            {"ssid": "Hytta", "password": PW1, "boxes": a},
            {"ssid": "Hytta", "password": PW1, "boxes": [a], "hidden": "yes"}):
    st, _h, r = pwa("POST", "/wifi", bad)
    assert st == 400, (bad, st, r)
    no_pw(r, "a 400")
    assert "FAKE" not in json.dumps(r), r
st, _h, r = pwa("POST", "/wifi", {"ssid": "Hytta", "password": PW1,
                                  "boxes": [a, "nosuchbox"]})
assert st == 404 and not STORE.wifi_rows(a) and not vault(), (st, r)

req = dict(ADD["request"], password=PW1, boxes=[a, b])
same_shape(ADD["request"], req, "wifi_add request")
st, _h, r = pwa("POST", "/wifi", req)
assert st == 200, (st, r)
same_shape(ADD["answer"], r, "wifi_add answer")
assert r == {"ok": True, "boxes": sorted([a, b])}, r
no_pw(r, "POST /wifi")
print("1. POST /wifi: validated without echoing, one per box, write-only OK")

# 2 -------------------------------------------------------------------------
v = vault()
assert sorted(v.values()) == [PW1, PW1], "one password per waiting box"
assert stat.S_IMODE(os.stat(VAULT).st_mode) == 0o600, oct(os.stat(VAULT).st_mode)
assert stat.S_IMODE(os.stat(os.path.dirname(VAULT)).st_mode) == 0o700
for name in os.listdir(DATA):
    p = os.path.join(DATA, name)
    if name.startswith("vibb.db") and os.path.isfile(p):
        assert PW1.encode() not in open(p, "rb").read(), f"{name} has it"
print("2. the password is in secrets/wifi.json (0600) only, not in vibb.db OK")

# 3 -------------------------------------------------------------------------
st, _h, r = pwa("GET", f"/wifi?box={a}")
assert st == 200 and r["saved"] is None and r["as_of"] is None, r
assert [p["ssid"] for p in r["pending"]] == ["Hytta"], r
no_pw(r, "GET /wifi")
rep = {"name": "Stua", "wifi": {"saved": ["Mormor", "Hjemme", "Hjemme", 7,
                                          "x" * 40, "Bad\nname"],
                                "current": "Hjemme", "password": PW2}}
assert box("POST", "state", rep, auth=A)[0] == 200
kept, _at = STORE.report(a)
assert kept["wifi"] == {"saved": ["Hjemme", "Mormor"], "current": "Hjemme"}, kept
st, _h, r = pwa("GET", f"/wifi?box={a}")
same_shape(ANS, r, "GET /wifi")
assert r["saved"] == ["Hjemme", "Mormor"] and r["current"] == "Hjemme"
assert isinstance(r["as_of"], float)
no_pw(r, "GET /wifi")
assert pwa("GET", "/wifi")[0] == 400 and pwa("GET", "/wifi?box=zz")[0] == 404
assert box("POST", "state", {"wifi": "Hjemme"}, auth=A)[0] == 200
assert STORE.report(a)[0]["wifi"] is None
assert pwa("GET", f"/wifi?box={a}")[2]["saved"] is None
print("3. GET /wifi: the report's names (sanitized) and what waits OK")

# 4 -------------------------------------------------------------------------
ver = box("GET", "library", auth=A)[2]["version"]
st, _h, r = box("GET", f"wait?v={ver}&l=&w=", auth=A)
assert st == 200, (st, r)
same_shape(WAIT, r, "wait answer", maps={"listings"})
wid = r["wifi"][0]
assert r["wifi"] == STORE.wifi_pending(a) and len(r["wifi_version"]) == 16
st, _h, r0 = box("GET", f"wait?v={ver}", auth=A)
assert "wifi" not in r0, "a box that sends no w gets no wifi"
t0 = time.monotonic()
st, _h, r1 = box("GET", f"wait?v={ver}&w={r['wifi_version']}", auth=A)
assert time.monotonic() - t0 > 2, "the same wifi_version must be held"
got = {}
hold = threading.Thread(target=lambda: got.update(r=box(
    "GET", f"wait?v={ver}&w={r['wifi_version']}", auth=A)[2]))
t0 = time.monotonic()
hold.start()
time.sleep(0.3)
assert pwa("POST", "/wifi", {"ssid": "Mormor", "password": PW2,
                             "boxes": [a]})[0] == 200
hold.join()
assert time.monotonic() - t0 < 2, "adding a network wakes the box's wait"
assert len(got["r"]["wifi"]) == 2 and got["r"]["wifi_version"] != r["wifi_version"]
print("4. wait?w=: wifi + wifi_version, held when the same, woken by an add OK")

# 5 -------------------------------------------------------------------------
st, h, r = box("GET", f"wifi/{wid}", auth=A)
assert st == 200 and h.get("cache-control") == "no-store", (st, h)
same_shape(ITEM, r, "wifi item")
assert r == {"id": wid, "ssid": "Hytta", "password": PW1, "hidden": False}, r
assert box("GET", f"wifi/{wid}", auth=B)[0] == 404, "another box's item"
assert box("GET", f"wifi/{wid}")[0] == 401
assert box("GET", "wifi/notanid")[0] == 404
print("5. GET wifi/<id>: the item for its own box only, never cached OK")

# 6 -------------------------------------------------------------------------
assert box("POST", f"wifi/{wid}", {"ok": "yes"}, auth=A)[0] == 400
st, _h, r = box("POST", f"wifi/{wid}", DONE["request"], auth=A)
assert st == 200, (st, r)
same_shape(DONE["answer"], r, "wifi done answer")
assert wid not in vault() and wid not in STORE.wifi_pending(a)
assert "Hytta" not in [p["ssid"] for p in STORE.wifi_rows(a)]
assert box("POST", f"wifi/{wid}", {"ok": True}, auth=A)[0] == 404
assert box("GET", f"wifi/{wid}", auth=A)[0] == 404
mormor = [p["id"] for p in STORE.wifi_rows(a) if p["ssid"] == "Mormor"][0]
assert box("POST", f"wifi/{mormor}", {"ok": False}, auth=A)[0] == 200
rows = {p["ssid"]: p for p in pwa("GET", f"/wifi?box={a}")[2]["pending"]}
assert rows["Mormor"]["state"] == "failed" and mormor not in vault()
assert mormor not in STORE.wifi_pending(a)
print("6. POST wifi/<id>: saved -> gone; not saved -> failed, password gone OK")

# 7 -------------------------------------------------------------------------
old = STORE.wifi_pending(b)
assert pwa("POST", "/wifi", {"ssid": "Hytta", "password": PW3,
                             "boxes": [b], "hidden": True})[0] == 200
rows = pwa("GET", f"/wifi?box={b}")[2]["pending"]
assert len(rows) == 1 and rows[0]["hidden"] is True, rows
assert old[0] not in vault() and PW1 not in vault().values()
assert vault()[rows[0]["id"]] == PW3
st, _h, r = pwa("POST", f"/wifi/{rows[0]['id']}/remove")
assert (st, r) == (200, {"ok": True}) and not STORE.wifi_rows(b)
assert rows[0]["id"] not in vault()
assert pwa("POST", f"/wifi/{rows[0]['id']}/remove")[2] == {"ok": True}
assert pwa("POST", f"/wifi/{mormor}/remove")[0] == 200
assert not STORE.wifi_rows(a)
# an open network: no password stored, null in the item
assert pwa("POST", "/wifi", {"ssid": "Kafé", "password": "", "boxes": [b]})[0] == 200
kid = STORE.wifi_pending(b)[0]
assert kid not in vault()
assert box("GET", f"wifi/{kid}", auth=B)[2]["password"] is None
print("7. same name replaces; remove takes it back; open networks have none OK")

# 8 -------------------------------------------------------------------------
assert pwa("POST", "/wifi", {"ssid": "Hytta", "password": PW2,
                             "boxes": [a, b]})[0] == 200
bids = [p["id"] for p in STORE.wifi_rows(b)]
assert any(i in vault() for i in bids)
assert pwa("POST", f"/boxes/{b}/unlink")[2] == {"ok": True}
assert not STORE.wifi_rows(b) and not any(i in vault() for i in bids)
assert STORE.wifi_rows(a), "the other box keeps its own"
print("8. removing a box drops its waiting networks and passwords OK")

# 9 -------------------------------------------------------------------------
aid = STORE.wifi_pending(a)[0]
with STORE.lock:
    wifivault.drop([aid])
assert box("GET", f"wifi/{aid}", auth=A)[0] == 404
assert pwa("GET", f"/wifi?box={a}")[2]["pending"][0]["state"] == "failed"
with STORE.lock:
    wifivault.put({"0123456789abcdef": PW3})
server_store.Store(os.path.join(DATA, "vibb.db"))      # a restart
assert "0123456789abcdef" not in vault()
print("9. a lost password shows failed; a restart drops orphans OK")

# 10 ------------------------------------------------------------------------
st, _h, _r = pwa("POST", "/wifi", raw=json.dumps(ADD["request"]).encode(),
                 headers={"Content-Type": "text/plain"})
assert st == 415, st
assert pwa("POST", "/wifi", ADD["request"], host="evil.test")[0] == 403
for i in range(server_store.WIFI_PENDING_MAX):
    assert pwa("POST", "/wifi", {"ssid": f"Nett {i}", "boxes": [a]})[0] == 200
st, _h, r = pwa("POST", "/wifi", {"ssid": "En til", "boxes": [a]})
assert st == 429, (st, r)
assert pwa("POST", "/wifi", {"ssid": "Nett 3", "password": PW1,
                             "boxes": [a]})[0] == 200, "replacing is no new one"
print("10. JSON + host rules; at most 20 waiting per box OK")

assert_no_secrets_in_log(extra=ALL_PW)   # no Wi-Fi password in the log
done("server_wifi")
