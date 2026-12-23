#!/usr/bin/env python3
"""vibb server: linking a box (AM-179).

 1. pair/start -> {pair_id, pwa_url, expires_in: 600}; the request is
    pending in GET /boxes; collecting before approval is 202 waiting.
 2. a wrong proof is 403; a wrong code on approval is 403; five wrong
    ones drop the pairing (404 from then on).
 3. approved: the proof collects {box_id, key} exactly once (then 404);
    the DB holds only the key's SHA-256.
 4. expiry and denial: 404.
 5. limits: 5 pending at most, 20 starts an hour (429).
 6. auth: no header, garbage, a wrong key, an unknown box -> 401
    {"error": "unlinked"}; the right one works; unlink -> 401 (and again,
    or for an unknown id: still {"ok": true}, AM-187); rename.
 7. no key, proof or Authorization in the log.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server_harness import (  # noqa: E402
    STORE, SECRETS_SEEN, box, box_id, done, link_box, new_secret, pwa,
    sha256)


def start(name="Kjøkken", s=None):
    s = s or new_secret()
    SECRETS_SEEN.append(s)
    st, _h, r = box("POST", "pair/start",
                    {"name": name, "host": "k.local", "h": sha256(s)})
    assert st == 200, (st, r)
    return r["pair_id"], s, r


# 1 -------------------------------------------------------------------------
pid, s, r = start()
assert r["pwa_url"] == "https://phone.test" and r["expires_in"] == 600, r
st, _h, b = pwa("GET", "/boxes")
assert st == 200 and b["boxes"] == [], b
assert [p["pair_id"] for p in b["pending"]] == [pid], b
assert b["pending"][0]["name"] == "Kjøkken" and b["pending"][0]["asked_at"]
st, _h, r = box("GET", f"pair/{pid}?proof={s}")
assert (st, r) == (202, {"state": "waiting"}), (st, r)
# bad start bodies
st, _h, _r = box("POST", "pair/start", {"name": "x", "h": "nothex"})
assert st == 400
st, _h, _r = box("POST", "pair/start", {"h": sha256("x")})
assert st == 400

# 2 -------------------------------------------------------------------------
st, _h, _r = box("GET", f"pair/{pid}?proof=WRONGWRONGWRONG1")
assert st == 403, st
st, _h, _r = pwa("POST", "/link", {"pair_id": pid, "s": "WRONGWRONGWRONG2"})
assert st == 403, st
# grouped and lower-case is the same code (the screen shows groups)
grouped = "-".join(s[i:i + 4] for i in range(0, 16, 4)).lower()
st, _h, r = pwa("POST", "/link", {"pair_id": pid, "s": grouped})
assert st == 200, (st, r)
st, _h, b = pwa("GET", "/boxes")
assert b["pending"] == [], "an approved pairing is no longer pending"

# 3 -------------------------------------------------------------------------
st, _h, r = box("GET", f"pair/{pid}?proof={s}")
assert st == 200 and set(r) == {"box_id", "key"}, (st, r)
SECRETS_SEEN.append(r["key"])
token = f"{r['box_id']}.{r['key']}"
assert len(r["key"]) >= 43
st, _h, r2 = box("GET", f"pair/{pid}?proof={s}")
assert st == 404, "collected exactly once"
rows = STORE._q("SELECT * FROM boxes")
assert len(rows) == 1 and rows[0]["key_hash"] == sha256(r["key"])
dump = repr([dict(x) for x in rows])
assert r["key"] not in dump, "the key itself is never stored"
st, _h, b = pwa("GET", "/boxes")
assert [x["id"] for x in b["boxes"]] == [r["box_id"]]
one = b["boxes"][0]
assert set(one) == {"id", "name", "host", "online", "last_seen", "battery",
                    "disk", "sw", "retained", "storytel",
                    "remote",                  # phase 4a: remote control
                    "stats",                   # BT crashes, charges
                    "bookmarks"}, one          # phase 5: count, newest at
assert one["bookmarks"] is None, "no bookmarks sent yet"
assert one["remote"] is False, "no wait with c=1 yet"
assert one["name"] == "Kjøkken" and one["host"] == "k.local"

# five wrong proofs drop a pairing
pid2, s2, _r = start("Bad")
for i in range(5):
    st, _h, _r = box("GET", f"pair/{pid2}?proof=X{i}")
    assert st == 403, (i, st)
st, _h, _r = box("GET", f"pair/{pid2}?proof={s2}")
assert st == 404, "dropped after five wrong proofs"
st, _h, _r = pwa("POST", "/link", {"pair_id": pid2, "s": s2})
assert st == 404

# 4 -------------------------------------------------------------------------
pid3, s3, _r = start("Old")
with STORE.tx() as db:
    db.execute("UPDATE pairs SET expires_at=0 WHERE id=?", (pid3,))
st, _h, _r = box("GET", f"pair/{pid3}?proof={s3}")
assert st == 404, "expired"
st, _h, _r = pwa("POST", "/link", {"pair_id": pid3, "s": s3})
assert st == 404
pid4, s4, _r = start("Denied")
st, _h, r = pwa("POST", f"/pair/{pid4}/deny")
assert (st, r) == (200, {"ok": True}), (st, r)
st, _h, _r = box("GET", f"pair/{pid4}?proof={s4}")
assert st == 404, "denied"
st, _h, _r = pwa("POST", f"/pair/{pid4}/deny")
assert st == 404
st, _h, _r = box("GET", "pair/nosuchpair?proof=AAAA")
assert st == 404

# 5 -------------------------------------------------------------------------
pend = [start(f"P{i}")[0] for i in range(5)]
st, _h, r = box("POST", "pair/start", {"name": "six", "h": sha256("x")})
assert st == 429, (st, r)
for p in pend:
    assert pwa("POST", f"/pair/{p}/deny")[0] == 200
# starts so far this hour: 1 + 1 + 1 + 1 + 5 = 9; 11 more fit
extra = []
for i in range(11):
    p, _s, _r = start(f"H{i}")
    extra.append(p)
    if len(extra) == 4:          # stay under the pending cap
        for q in extra:
            pwa("POST", f"/pair/{q}/deny")
        extra = []
for q in extra:
    pwa("POST", f"/pair/{q}/deny")
st, _h, r = box("POST", "pair/start", {"name": "21st", "h": sha256("y")})
assert st == 429, (st, r)
with STORE.tx() as db:   # an hour later
    db.execute("UPDATE pairs SET asked_at = asked_at - 3700")
start("Next hour")

# 6 -------------------------------------------------------------------------
st, _h, r = box("GET", "library")
assert (st, r) == (401, {"error": "unlinked"}), (st, r)
for bad in ("garbage", "Bearer", f"Bearer {box_id(token)}",
            f"Bearer {box_id(token)}.wrongkey", "Bearer nobox.somekey",
            "Basic " + token):
    st, _h, r = box("GET", "library", headers={"Authorization": bad})
    assert (st, r) == (401, {"error": "unlinked"}), (bad, st, r)
st, _h, r = box("GET", "library", auth=token)
assert st == 200, (st, r)
st, _h, r = box("POST", "state", {"name": "x"}, auth=box_id(token) + ".nope")
assert st == 401
st, _h, r = pwa("POST", f"/boxes/{box_id(token)}/rename", {"name": "Hytta"})
assert st == 200, (st, r)
assert pwa("GET", "/boxes")[2]["boxes"][0]["name"] == "Hytta"
assert pwa("POST", f"/boxes/{box_id(token)}/rename", {"name": " "})[0] == 400
assert pwa("POST", "/boxes/nobox/rename", {"name": "x"})[0] == 404

tok2 = link_box("Second")
st, _h, r = pwa("POST", f"/boxes/{box_id(tok2)}/unlink")
assert (st, r) == (200, {"ok": True}), (st, r)
st, _h, r = box("GET", "library", auth=tok2)
assert (st, r) == (401, {"error": "unlinked"}), (st, r)
assert box_id(tok2) not in pwa("GET", "/ticks")[2]
# AM-187: removing is idempotent - a box already gone (removed twice, or
# never there) is {"ok": true}, not an error the parent has to read
for gone in (box_id(tok2), "nobox"):
    st, _h, r = pwa("POST", f"/boxes/{gone}/unlink")
    assert (st, r) == (200, {"ok": True}), (gone, st, r)

# 7 -------------------------------------------------------------------------
done("server_pairing")
