#!/usr/bin/env python3
"""Phase 4c: box settings as desired state on the server
(docs/PLAN-server-phase4.md, "4c - box settings as desired state").

 1. before a box has reported settings: the app's view has values null,
    a PUT is 409 (nothing to change them against), the box's GET
    settings is {rev 0, values {}} and a wait with s=0 is held;
 2. the first report with `settings` seeds the row from the box's values
    (rev 1, bad values and unknown keys such as server_url dropped); the
    wait answers at once with settings_rev 1;
 3. PUT /boxes/<id>/settings validates with the box's own table
    (settingspec): server_url, unknown keys, out of range, a bitrate not
    in BITRATES, a non-object and {} are 400; an unknown box 404; JSON
    content type and the Host allowlist apply;
 4. a valid PUT: rev + 1, the row marked waiting, the answer has
    box_settings.json's keys; the same value again moves nothing; a held
    wait (s=<rev>) wakes on the PUT, with wait_answer_settings.json's keys;
 5. the box's GET settings has settings_answer.json's keys and the value;
 6. the merge: a report from before the box applied the change (old
    base_rev, old value) leaves the server's newer value; a report after
    it, with a key changed on the box, is adopted (rev + 1), nothing waits;
 7. both at once: the phone's newer key stands, the box's other edit is
    adopted, applied_rev stays the box's base_rev and the phone's key waits;
 8. removing the box drops its settings;
 9. nothing of it in the log but key names and revs."""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from contract_server_files import load, same_shape  # noqa: E402
from server_harness import (  # noqa: E402
    LOG, STORE, box, box_id, done, link_box, pwa)

from vibb import settingspec  # noqa: E402

WAIT = load("wait_answer_settings.json")
ANS = load("settings_answer.json")
PUT = load("box_settings.json")
BOXVALS = {k: spec[0] for k, spec in settingspec.SETTING_SPECS.items()}

A = link_box("Stua", "stua.local")
a = box_id(A)
URL = f"/boxes/{a}/settings"


def report(base, values, auth=A):
    st, _h, r = box("POST", "state", {"name": "Stua", "settings": {
        "base_rev": base, "values": values}}, auth=auth)
    assert st == 200, (st, r)


# 1 -------------------------------------------------------------------------
st, _h, r = pwa("GET", URL)
assert st == 200 and r["values"] is None and r["rev"] == 0, r
st, _h, r = pwa("PUT", URL, {"screen_brightness": 50})
assert (st, r) == (409, {"error": "no-settings-yet"}), (st, r)
st, _h, r = box("GET", "settings", auth=A)
assert (st, r) == (200, {"rev": 0, "values": {}}), (st, r)
assert box("GET", "settings")[0] == 401
ver = box("GET", "library", auth=A)[2]["version"]
t0 = time.monotonic()
st, _h, r = box("GET", f"wait?v={ver}&s=0", auth=A)
assert time.monotonic() - t0 > 2 and r["settings_rev"] == 0, r
print("1. no settings yet: view null, PUT 409, GET {0, {}}, wait held OK")

# 2 -------------------------------------------------------------------------
report(0, dict(BOXVALS, screen_brightness=75, volume_cap=101,
               server_url="https://evil.example.com", nonsense=3))
st, _h, r = pwa("GET", URL)
want = dict(BOXVALS, screen_brightness=75)
del want["volume_cap"]                         # 101 is out of range: dropped
assert r["rev"] == 1 and r["values"] == want and r["applied_rev"] == 1, r
assert "server_url" not in r["values"] and r["waiting"] == [], r
t0 = time.monotonic()
st, _h, r = box("GET", f"wait?v={ver}&s=0", auth=A)
assert time.monotonic() - t0 < 1 and r["settings_rev"] == 1, r
report(1, dict(BOXVALS, screen_brightness=75))   # volume_cap valid again
assert pwa("GET", URL)[2]["values"]["volume_cap"] == 100, "adopted (rev 0)"
REV = pwa("GET", URL)[2]["rev"]
print("2. the first report seeds the row, bad keys dropped, wait answers OK")

# 3 -------------------------------------------------------------------------
for bad in ({"server_url": "https://evil.example.com"},
            {"server_url": "https://x.test", "volume_cap": 80},
            {"nonsense": 1}, {"volume_cap": 101}, {"volume_cap": "80"},
            {"spotify_bitrate": 200}, {}, [], "x"):
    st, _h, r = pwa("PUT", URL, bad)
    assert st == 400, (bad, st, r)
assert "box itself" in pwa("PUT", URL, {"server_url": ""})[2]["error"]
assert pwa("PUT", "/boxes/nosuchbox/settings", {"volume_cap": 80})[0] == 404
assert pwa("GET", "/boxes/nosuchbox/settings")[0] == 404
st, _h, _r = pwa("PUT", URL, raw=b'{"volume_cap": 80}',
                 headers={"Content-Type": "text/plain"})
assert st == 415, st
assert pwa("PUT", URL, {"volume_cap": 80}, host="evil.test")[0] == 403
assert pwa("GET", URL, host="evil.test")[0] == 403
assert pwa("GET", URL)[2]["rev"] == REV, "nothing moved"
print("3. PUT validates with the box's table; server_url refused; CSRF OK")

# 4 -------------------------------------------------------------------------
lv = box("GET", f"wait?v={ver}&l=", auth=A)[2]["listings_version"]
got = {}
hold = threading.Thread(target=lambda: got.update(r=box(
    "GET", f"wait?v={ver}&l={lv}&w=&s={REV}&k=", auth=A)[2]))
t0 = time.monotonic()
hold.start()
time.sleep(0.3)
st, _h, r = pwa("PUT", URL, PUT["request"])
hold.join()
assert time.monotonic() - t0 < 2, "a PUT wakes the box's wait"
same_shape(WAIT, got["r"], "wait answer", maps={"listings"})
assert got["r"]["settings_rev"] == REV + 1, got
assert st == 200, (st, r)
same_shape(PUT["answer"], r, "PUT answer")
assert r["rev"] == REV + 1 and r["values"]["screen_brightness"] == 50
assert r["waiting"] == ["screen_brightness"] and r["engine"] is None, r
st, _h, r2 = pwa("PUT", URL, {"screen_brightness": 50})
assert r2["rev"] == REV + 1, "the same value again moves nothing"
same_shape(PUT["answer"], pwa("GET", URL)[2], "GET answer")
st, _h, r0 = box("GET", f"wait?v={ver}", auth=A)
assert "settings_rev" not in r0, "a box that sends no s gets none"
print("4. PUT: rev + 1, waiting marked, the wait wakes; same value moves "
      "nothing OK")

# 5 -------------------------------------------------------------------------
st, h, r = box("GET", "settings", auth=A)
assert st == 200 and h.get("cache-control") == "no-store"
same_shape(ANS, r, "GET settings")
assert r["rev"] == REV + 1 and r["values"]["screen_brightness"] == 50, r
print("5. GET settings: {rev, values}, the new value OK")

# 6 -------------------------------------------------------------------------
old = dict(BOXVALS, screen_brightness=75)
report(REV, old)                       # sent before it applied rev REV+1
r = pwa("GET", URL)[2]
assert r["rev"] == REV + 1 and r["values"]["screen_brightness"] == 50, r
assert r["waiting"] == ["screen_brightness"] and r["applied_rev"] == REV
mine = dict(BOXVALS, screen_brightness=50, volume_cap=70)
report(REV + 1, mine)                  # applied, then the cap on the screen
r = pwa("GET", URL)[2]
assert r["rev"] == REV + 2 and r["values"] == mine, r
assert r["waiting"] == [] and r["applied_rev"] == REV + 2, r
assert box("GET", "settings", auth=A)[2]["rev"] == REV + 2
print("6. an old report leaves the newer value; a box edit is adopted OK")

# 7 -------------------------------------------------------------------------
R = REV + 2
assert pwa("PUT", URL, {"volume_cap": 90})[2]["rev"] == R + 1
report(R, dict(mine, idle_shutdown_min=30))    # the box: cap 70, idle 30
r = pwa("GET", URL)[2]
assert r["values"]["volume_cap"] == 90, "the phone's newer value stands"
assert r["values"]["idle_shutdown_min"] == 30, "the box's own edit adopted"
assert r["rev"] == R + 2 and r["applied_rev"] == R, r
assert r["waiting"] == ["volume_cap"], r
report(R + 2, dict(mine, idle_shutdown_min=30, volume_cap=90))
r = pwa("GET", URL)[2]
assert r["rev"] == R + 2 and r["applied_rev"] == R + 2 and not r["waiting"]
print("7. both at once: per key, the newer change wins, none is lost OK")

# 8 -------------------------------------------------------------------------
assert pwa("POST", f"/boxes/{a}/unlink")[2] == {"ok": True}
with STORE.lock:
    assert STORE._settings_row(a) is None
assert pwa("GET", URL)[0] == 404
print("8. removing the box drops its settings OK")

# 9 -------------------------------------------------------------------------
text = LOG.getvalue()
assert "settings: box" in text and "evil.example.com" not in text
print("9. the log names keys and revs only OK")

done("server_settings")
