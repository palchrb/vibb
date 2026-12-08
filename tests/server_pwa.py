#!/usr/bin/env python3
"""vibb server: the phone app's port (AM-179).

 1. pi/web is served with <meta name="vibb-mode" content="server"> in
    <head>; nothing outside pi/web is reachable.
 2. Host check on every method (DNS rebinding): only VIBB_PWA_HOSTS.
 3. CSRF: a non-GET without Content-Type: application/json is 415; no
    OPTIONS (501), no CORS header anywhere.
 4. section logo: upload -> a cover, the section's image "cover:<sha>",
    served by /artwork immutable; remove; bad input.
 5. /lookup with the network stubbed: the name, the cover stored and
    remembered for the target's entry id; folders refused; a file outside
    the cache is never read; failure 502; another site's page 403.
 6. Storytel: status shape; credentials stored 0600 under secrets/ and
    never echoed or logged; refused -> 401 and cleared; shelf; logout.
 7. unknown routes 404; no secret in the log.
"""
import base64
import hashlib
import io
import os
import stat
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server_harness import (  # noqa: E402
    SECRETS_SEEN, STORE, done, pwa, srvconfig)

from vibb import content, storytel  # noqa: E402

# 1 -------------------------------------------------------------------------
st, h, r = pwa("GET", "/")
assert st == 200 and h["content-type"].startswith("text/html")
html = r.decode()
head = html.split("</head>")[0]
assert '<meta name="vibb-mode" content="server">' in head, head[:300]
import re  # noqa: E402
assert re.sub(r"<!--.*?-->", "", html, flags=re.S).count('<meta name="vibb-mode"') == 1, \
    "the server injects the meta exactly once"
assert pwa("GET", "/index.html")[2] == r
st, h, r = pwa("GET", "/app.js")
assert st == 200 and len(r) > 1000
for bad in ("/../server/srvconfig.py", "/%2e%2e/server/srvconfig.py",
            "/..%2fserver%2fsrvconfig.py", "/nosuch.js", "/web/app.js"):
    st, _h, _r = pwa("GET", bad)
    assert st == 404, (bad, st)

# 2 -------------------------------------------------------------------------
assert pwa("GET", "/", host="phone.test:3680")[0] == 200
assert pwa("GET", "/library", host="127.0.0.1")[0] == 200
for host in ("evil.test", "phone.test.evil.test", "", "evil.test:3680"):
    st, _h, r = pwa("GET", "/library", host=host)
    assert st == 403 and r == {"error": "host not allowed"}, (host, st)
st, _h, r = pwa("POST", "/link", {"pair_id": "x", "s": "y"}, host="evil.test")
assert st == 403
st, _h, r = pwa("PUT", "/library", {"sections": []}, host="evil.test")
assert st == 403

# 3 -------------------------------------------------------------------------
for ct in ("text/plain", "application/x-www-form-urlencoded",
           "multipart/form-data; boundary=x", None):
    hdr = {"Content-Type": ct} if ct else {}
    st, _h, r = pwa("POST", "/storytel/logout", raw=b"{}", headers=hdr)
    assert st == 415, (ct, st)
    st, _h, r = pwa("PUT", "/library", raw=b'{"sections":[]}', headers=hdr)
    assert st == 415, (ct, st)
st, h, r = pwa("OPTIONS", "/library", raw=b"")
assert st == 501, st
for path in ("/library", "/boxes"):
    _st, h, _r = pwa("GET", path)
    assert not any(k.startswith("access-control") for k in h), h

# 4 -------------------------------------------------------------------------
st, _h, _r = pwa("PUT", "/library", {"sections": [
    {"id": "eventyr", "name": "Eventyr", "entries": []}]})
assert st == 200
LOGO = b"\xff\xd8\xff\xe0" + b"logo" * 100
uri = "data:image/jpeg;base64," + base64.b64encode(LOGO).decode()
st, _h, d = pwa("POST", "/library/section-logo", {"id": "eventyr",
                                                  "data": uri})
assert st == 200, (st, d)
sha = hashlib.sha256(LOGO).hexdigest()
assert d["sections"][0]["image"] == f"cover:{sha}", d
assert d["sections"][0]["image_v"] == 1
st, h, r = pwa("GET", f"/artwork?path=cover:{sha}&v=1")
assert st == 200 and r == LOGO and h["content-type"] == "image/jpeg"
assert h["cache-control"] == "max-age=31536000, immutable"
assert pwa("GET", "/artwork")[0] == 400
assert pwa("GET", "/artwork?path=/etc/passwd")[0] == 403
assert pwa("GET", "/artwork?path=cover:" + "0" * 64)[0] == 404
assert pwa("POST", "/library/section-logo",
           {"id": "nosuch", "data": uri})[0] == 404
assert pwa("POST", "/library/section-logo",
           {"id": "eventyr", "data": "!!notb64"})[0] == 400
assert pwa("POST", "/library/section-logo",
           {"id": "eventyr", "data": base64.b64encode(b"tiny").decode()})[0] \
    == 400
assert pwa("POST", "/library/section-logo", {"id": "eventyr", "data":
           base64.b64encode(b"<svg>" + b"x" * 200).decode()})[0] == 400
st, _h, d = pwa("POST", "/library/section-logo", {"id": "eventyr",
                                                  "data": None})
assert st == 200 and "image" not in d["sections"][0], d

# 5 -------------------------------------------------------------------------
try:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (640, 640), (200, 30, 30)).save(buf, "JPEG")
    BIG = buf.getvalue()
except ImportError:
    Image, BIG = None, b"\xff\xd8\xff\xe0" + b"big" * 400
LOOK = "https://open.spotify.com/playlist/LOOKUP1"
ASKED = []


def fake_network(target, kind, deadline):
    ASKED.append(target)
    if "FAIL" in target:
        raise OSError("down")
    if "OUTSIDE" in target:
        return "Outside", "/etc/hostname"
    p = os.path.join(srvconfig.CACHE, "spotify-art", "x.jpg")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(BIG)
    return "Godnattlista", p


content._lookup_network = fake_network
st, _h, r = pwa("GET", "/lookup?target=" + LOOK)
assert st == 200, (st, r)
assert r["name"] == "Godnattlista" and r["kind"] == "spotify", r
csha = r["image"].removeprefix("cover:")
assert len(csha) == 64 and r["image_v"] == 1
assert STORE.entry_covers()[hashlib.sha1(LOOK.encode()).hexdigest()[:8]] \
    == csha
st, _h, img = pwa("GET", "/artwork?path=" + r["image"])
assert st == 200
if Image is not None:
    assert max(Image.open(io.BytesIO(img)).size) <= 300, "thumbnailed"
st, _h, d = pwa("PUT", "/library", {"sections": [
    {"id": "eventyr", "name": "Eventyr",
     "entries": [{"name": "Godnattlista", "target": LOOK}]}]})
assert d["sections"][0]["entries"][0]["image"] == r["image"]
n = len(ASKED)
for target, code in (("/etc", 400), ("/data", 400), ("not a link", 400),
                     ("storytel:series:1", 400), ("", 400)):
    st, _h, r = pwa("GET", "/lookup?target=" + urllib.parse.quote(target))
    assert st == code, (target, st, r)
assert len(ASKED) == n, "nothing fetched for a refused target"
st, _h, r = pwa("GET", "/lookup?target=https://open.spotify.com/playlist/FAIL")
assert st == 502, (st, r)
st, _h, r = pwa("GET", "/lookup?target=https://open.spotify.com/playlist/"
                "OUTSIDE")
assert st == 200 and r["image"] is None, r
st, _h, r = pwa("GET", "/lookup?target=" + LOOK,
                headers={"Sec-Fetch-Site": "cross-site"})
assert st == 403

# 6 -------------------------------------------------------------------------
st, _h, r = pwa("GET", "/storytel/status")
assert r == {"configured": False, "queued": 0, "sync": True,
            "refused": False}, r
assert pwa("POST", "/storytel/shelf")[0] == 503
PASSWORD = "hunter2-storytel-pw"
EMAIL = "parent@example.org"
SECRETS_SEEN.extend([PASSWORD, EMAIL])
storytel.bookshelf = lambda: (_ for _ in ()).throw(RuntimeError("refused"))
st, _h, r = pwa("POST", "/storytel/credentials",
                {"email": EMAIL, "password": PASSWORD})
assert st == 401 and not storytel.configured(), (st, r)
storytel.bookshelf = lambda: {"items": {}}
st, _h, r = pwa("POST", "/storytel/credentials",
                {"email": EMAIL, "password": PASSWORD})
assert (st, r) == (200, {"configured": True, "series": 0}), (st, r)
assert PASSWORD not in repr(r)
creds = os.environ["VIBB_STORYTEL_CREDS"]
assert creds.startswith(srvconfig.SECRETS + os.sep)
assert stat.S_IMODE(os.stat(creds).st_mode) == 0o600
assert pwa("GET", "/storytel/status")[2]["configured"] is True
st, _h, r = pwa("POST", "/storytel/shelf", {})
assert (st, r) == (200, {"series": []}), (st, r)
assert pwa("POST", "/storytel/credentials", {"email": EMAIL})[0] == 400
st, _h, r = pwa("POST", "/storytel/logout")
assert (st, r) == (200, {"configured": False, "removed": 0}), (st, r)
assert not os.path.exists(creds)

# 7 -------------------------------------------------------------------------
for path in ("/status", "/system", "/settings", "/api/box/v1/healthz"):
    assert pwa("GET", path)[0] == 404, path
assert pwa("POST", "/play", {"target": "x"})[0] == 404
assert pwa("GET", "/spotify/profile")[0] == 400
done("server_pwa")
