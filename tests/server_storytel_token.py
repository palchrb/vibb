#!/usr/bin/env python3
"""vibb server phase 3: the Storytel token for linked boxes (AM-184).

 1. the server process never takes the box's linked branch: a link file
    named in VIBB_SERVER_FILE before the server starts is ignored
    (srvconfig blanks it), so its own login is what it uses.
 2. POST storytel/token needs the box's key (401 without), answers
    no-store, and is POST only.
 3. off: no login on the server -> 404 {"status": "off"}.
 4. ok: the server's jwt with expires_in_s; a second ask reuses it (no
    second login); a jwt close to its end is renewed first.
 5. stale: a box's 401 fingerprint of the held jwt forces ONE new login;
    any other fingerprint changes nothing.
 6. refused: the login is refused -> 409 with retry_after_s from the
    cooldown, and the next ask does not try Storytel again.
 7. unreachable: Storytel cannot be asked -> 502.
 8. at most 20 asks a rolling hour per box -> 429 busy retry_after_s;
    another box is not affected; an hour later it is admitted again.
    The server app's GET /storytel/status says `refused` while the
    server's login is in that cooldown (false otherwise).
 9. every answer matches its row in contracts/server/
    storytel_token_answers.json (status, http, keys).
10. no jwt, password or box key in the log.
"""
import hashlib
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 1: a link file a box would have, named BEFORE the server starts
_LINK_DIR = tempfile.mkdtemp()
_LINK = os.path.join(_LINK_DIR, "server.json")
with open(_LINK, "w") as f:
    json.dump({"url": "http://127.0.0.1:9", "box_id": "x", "key": "y"}, f)
os.environ["VIBB_SERVER_FILE"] = _LINK

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server_harness import (  # noqa: E402
    LOG, SECRETS_SEEN, box, done, link_box, pwa)

import storytel_token  # noqa: E402
from vibb import storytel  # noqa: E402

with open(os.path.join(REPO, "contracts", "server",
                       "storytel_token_answers.json")) as f:
    ROWS = {r["name"]: r for r in json.load(f)["answers"]}


def matches(name, st, body):
    row = ROWS[name]
    assert st == row["http"], (name, st, body)
    assert body.get("status") == row["body"]["status"], (name, body)
    assert set(body) == set(row["body"]), (name, sorted(body))


# 1 -------------------------------------------------------------------------
assert os.environ["VIBB_SERVER_FILE"] == "", "srvconfig must blank the link"
assert storytel.SERVER_FILE == "" and storytel._link() is None
assert not storytel.linked()
print("1. the server process never reads a box's link file OK")

# a scripted Storytel behind the server: nothing touches the network
CALLS = []
NET = {"mode": "ok", "n": 0}
PASSWORD = "hemmelig-passord-123"
SECRETS_SEEN.append(PASSWORD)


def fake_request(url, method="GET", headers=None, data=None, timeout=15,
                 follow=True):
    CALLS.append(url)
    if NET["mode"] == "down":
        raise OSError("no route")
    if "login.action" in url:
        if NET["mode"] == "refuse":
            return 403, {}, b"nope"
        NET["n"] += 1
        jwt = f"JWT-SERVER-{NET['n']}-abcdefgh"
        SECRETS_SEEN.append(jwt)
        return 200, {}, json.dumps({"accountInfo": {"jwt": jwt}}).encode()
    return 404, {}, b""


storytel._request = fake_request


def logins():
    return sum(1 for u in CALLS if "login.action" in u)


A = link_box("Stue")
B = link_box("Hytta")

# 2 -------------------------------------------------------------------------
st, _h, r = box("POST", "storytel/token", {})
assert st == 401 and r == {"error": "unlinked"}, (st, r)
st, _h, r = box("POST", "storytel/token", {}, auth="nope.nope")
assert st == 401, (st, r)
st, _h, r = box("GET", "storytel/token", auth=A)
assert st == 404, (st, r)
print("2. the box's key is required; POST only OK")

# 3 -------------------------------------------------------------------------
assert storytel.credentials() is None
st, h, r = box("POST", "storytel/token", {}, auth=A)
matches("off", st, r)
assert h.get("cache-control") == "no-store", h
assert not CALLS, "no login without credentials"
st, _h, r = pwa("GET", "/storytel/status")
assert st == 200 and r["configured"] is False and r["refused"] is False, r
print("3. no login on the server -> off, no-store OK")

# 4 -------------------------------------------------------------------------
storytel.save_credentials("eier@example.org", PASSWORD)
st, h, r = box("POST", "storytel/token", {}, auth=A)
matches("ok", st, r)
assert h.get("cache-control") == "no-store", h
jwt1 = r["jwt"]
assert jwt1.startswith("JWT-SERVER-1"), r
assert 3000 < r["expires_in_s"] <= 3600, r
assert logins() == 1
st, _h, r = box("POST", "storytel/token", {}, auth=B)
assert st == 200 and r["jwt"] == jwt1, "a held jwt is handed out again"
assert logins() == 1, "no second login for a jwt with time to go"
# close to its end: renewed before it is handed out
storytel._jwt["exp"] = time.time() + 300
sess = json.load(open(storytel._SESSION_FILE))
sess["exp"] = time.time() + 300
storytel._write_private(storytel._SESSION_FILE, sess)
st, _h, r = box("POST", "storytel/token", {}, auth=A)
assert st == 200 and r["jwt"] != jwt1 and logins() == 2, r
jwt2 = r["jwt"]
print("4. ok hands out the server's jwt, reuses it, renews it near its "
      "end OK")

# 5 -------------------------------------------------------------------------
st, _h, r = box("POST", "storytel/token", {"stale": "0000000000000000"},
                auth=A)
assert st == 200 and r["jwt"] == jwt2 and logins() == 2, \
    "a fingerprint of some other jwt must not force a login"
fp = hashlib.sha256(jwt2.encode()).hexdigest()[:16]
st, _h, r = box("POST", "storytel/token", {"stale": fp}, auth=A)
assert st == 200 and r["jwt"] != jwt2 and logins() == 3, r
jwt3 = r["jwt"]
st, _h, r = box("POST", "storytel/token", {"stale": fp}, auth=B)
assert st == 200 and r["jwt"] == jwt3 and logins() == 3, \
    "a second box on the same dead jwt costs no second login"
print("5. a box's 401 fingerprint forces exactly one new login OK")

# 6 -------------------------------------------------------------------------
NET["mode"] = "refuse"
fp = hashlib.sha256(jwt3.encode()).hexdigest()[:16]
st, _h, r = box("POST", "storytel/token", {"stale": fp}, auth=A)
matches("refused", st, r)
assert 3500 < r["retry_after_s"] <= 3600, r
n = len(CALLS)
st, _h, r = box("POST", "storytel/token", {}, auth=A)
assert st == 409 and len(CALLS) == n, "inside the cooldown: no Storytel call"
st, _h, r = pwa("GET", "/storytel/status")
assert st == 200 and r["configured"] is True and r["refused"] is True, r
print("6. a refused login -> 409 with the cooldown, no hammering OK")

# 7 -------------------------------------------------------------------------
storytel._cooldown_clear()
st, _h, r = pwa("GET", "/storytel/status")
assert r["configured"] is True and r["refused"] is False, r
NET["mode"] = "down"
st, _h, r = box("POST", "storytel/token", {}, auth=A)
matches("unreachable", st, r)
NET["mode"] = "ok"
print("7. Storytel unreachable -> 502 unreachable OK")

# 8 -------------------------------------------------------------------------
C = link_box("Bad")
D = link_box("Kjøkken")
for i in range(storytel_token.PER_HOUR):
    st, _h, r = box("POST", "storytel/token", {}, auth=C)
    assert st == 200, (i, st, r)
st, h, r = box("POST", "storytel/token", {}, auth=C)
matches("busy", st, r)
assert h.get("cache-control") == "no-store", h
assert 0 < r["retry_after_s"] <= 3600, r
st, _h, r = box("POST", "storytel/token", {}, auth=D)
assert st == 200, "another box has its own hour"
real = storytel_token.DESK.clock
storytel_token.DESK.clock = lambda: real() + 3601
st, _h, r = box("POST", "storytel/token", {}, auth=C)
assert st == 200, "the window rolls"
storytel_token.DESK.clock = real
print("8. 20 asks a rolling hour per box, then 429 busy OK")

# 9: matches() ran on every row above
assert set(ROWS) == {"ok", "off", "refused", "busy", "unreachable"}
print("9. every answer matches the contract fixture OK")

# 10 ------------------------------------------------------------------------
text = LOG.getvalue()
assert "JWT-SERVER" not in text, "a jwt reached the log"
assert PASSWORD not in text
assert "storytel token -> box" in text
done("server_storytel_token")
