#!/usr/bin/env python3
"""AM-180: the box's half of the vibb server link (pi/vibb/serverlink.py),
against a small fake server on 127.0.0.1 that speaks the PLAN-server.md
box API.

Pins: pairing sends only the secret's hash, polls with the proof, writes
server.json 0600; the first link PUTs section logos before `POST import`
and rewrites them to cover:<sha>, carries the Spotify API credentials and
keeps library.json.pre-server; a server library goes through the daemon's
own apply helper (the one PUT /library uses) with its section covers
downloaded and rewritten to files; If-None-Match -> 304 applies nothing;
the state report carries the version, status and covers, and the covers
the server needs are PUT; 401 -> server.json.revoked and standalone; the
backoff schedule; nothing reaches the server while the box is off-network
or in hotspot; no cover transfer while the radio is busy, and no
stalled loop either (phase 4a); one kept-alive
connection; the key and the secret never reach the log."""
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k, v in {"VIBB_STATE": "state", "VIBB_CACHE": "cache", "VIBB_ART": "art",
             "VIBB_MEDIA": "media", "VIBB_RUN": "run"}.items():
    os.environ[k] = os.path.join(TMP, v)
    os.makedirs(os.environ[k], exist_ok=True)
os.environ["VIBB_LIBRARY"] = os.path.join(TMP, "etc", "library.json")
os.environ["VIBB_SETTINGS"] = os.path.join(TMP, "etc", "settings.json")
os.environ["VIBB_SERVER_FILE"] = os.path.join(TMP, "etc", "server.json")
os.environ["VIBB_SPOTIFY_API"] = os.path.join(TMP, "etc", "spotify-api.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(TMP, "etc", "api-token")
os.environ["VIBB_PAIR_POLL_S"] = "0.05"
os.environ["VIBB_LINK_BUSY_POLL_S"] = "0.05"
os.environ["VIBB_LINK_NET_POLL_S"] = "0.01"
os.environ["VIBB_LINK_WAIT_S"] = "2"
os.makedirs(os.path.join(TMP, "etc"))
sys.path.insert(0, os.path.join(REPO, "pi"))


class Tee(io.TextIOBase):
    """Everything printed (the journal) is kept for the no-secrets check."""
    def __init__(self, real):
        self.real, self.buf = real, []

    def write(self, s):
        self.buf.append(s)
        return self.real.write(s)

    def flush(self):
        self.real.flush()


LOG = Tee(sys.stdout)
sys.stdout = LOG

import daemon  # noqa: E402
from vibb import library, serverlink, token  # noqa: E402

KEY = "k" * 20 + "SECRETKEY-abcdefghijkl"
BOX = "box1"


def jpeg(tag):
    return b"\xff\xd8\xff\xe0" + tag.encode() * 40


# --- the fake server ------------------------------------------------------------
class Fake:
    def __init__(self):
        self.reset()

    def reset(self):
        self.reqs = []          # (method, path, headers, body)
        self.peers = set()      # client ports: one kept-alive connection
        self.covers = {}
        self.lib = {"version": 1, "sections": []}
        self.pair_polls = 0
        self.pair_answer = None  # set -> 200 once polled this often
        self.h = None
        self.auth_ok = True
        self.need = []
        self.imported = None


F = Fake()


def version_of(lib):
    return hashlib.sha256(json.dumps(lib, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()[:16]


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _reply(self, code, obj=None, raw=None, ctype="application/json",
               headers=()):
        body = raw if raw is not None else (
            json.dumps(obj).encode() if obj is not None else b"")
        self.send_response(code)
        for k, v in headers:
            self.send_header(k, v)
        if code not in (204, 304):
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if code not in (204, 304):
            self.wfile.write(body)

    def _handle(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        path = self.path
        F.reqs.append((self.command, path, dict(self.headers), body))
        F.peers.add(self.client_address[1])
        p = path.split("?")[0]
        assert p.startswith("/api/box/v1/"), path
        p = p[len("/api/box/v1/"):]
        if p == "pair/start":
            d = json.loads(body)
            F.h = d["h"]
            return self._reply(200, {"pair_id": "P1", "pwa_url": "https://pwa.example",
                                     "expires_in": 600})
        if p.startswith("pair/"):
            F.pair_polls += 1
            if F.pair_answer and F.pair_polls >= F.pair_answer:
                return self._reply(200, {"box_id": BOX, "key": KEY})
            return self._reply(202, {"state": "waiting"})
        if self.headers.get("Authorization") != f"Bearer {BOX}.{KEY}" \
                or not F.auth_ok:
            return self._reply(401, {"error": "unlinked"})
        ver = version_of(F.lib)
        if p == "import":
            F.imported = json.loads(body)
            return self._reply(200, {"version": ver})
        if p == "library":
            if self.headers.get("If-None-Match") == f'"{ver}"':
                return self._reply(304)
            return self._reply(200, {"version": ver, "library": F.lib},
                               headers=[("ETag", f'"{ver}"')])
        if p == "wait":
            return self._reply(200, {"version": ver})
        if p == "state":
            return self._reply(200, {"need": F.need})
        if p.startswith("covers/"):
            sha = p[len("covers/"):]
            if self.command == "PUT":
                assert hashlib.sha256(body).hexdigest() == sha
                F.covers[sha] = body
                return self._reply(204)
            if sha in F.covers:
                return self._reply(200, raw=F.covers[sha], ctype="image/jpeg")
            return self._reply(404, {"error": "no cover"})
        return self._reply(404, {"error": "?"})

    do_GET = do_POST = do_PUT = _handle


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}"


def write_lib(lib):
    library.save_library(library.normalize_library(lib))


# 0. the backoff: 5 s, 15 s, 60 s, 5 min, then 15 min for good, +-20 %
for n, base in ((1, 5), (2, 15), (3, 60), (4, 300), (5, 900), (9, 900)):
    lo = serverlink.backoff_delay(n, rand=lambda: 0.0)
    mid = serverlink.backoff_delay(n, rand=lambda: 0.5)
    hi = serverlink.backoff_delay(n, rand=lambda: 1.0)
    assert abs(lo - base * 0.8) < 1e-9 and abs(mid - base) < 1e-9 \
        and abs(hi - base * 1.2) < 1e-9, (n, lo, mid, hi)
print("0. backoff 5 s / 15 s / 60 s / 5 min / cap 15 min, +-20 % jitter OK")

# 1. pairing: only the hash goes to pair/start; the proof polls; 200 ->
#    server.json, 0600, with everything the link needs
secret = token.generate()
assert len(secret) == 16
linked_calls = []
F.pair_answer = 3
r = serverlink.start_pairing(URL, secret, "stua", "stua.local")
assert r["pair_id"] == "P1" and r["pwa_url"] == "https://pwa.example", r
assert F.h == hashlib.sha256(secret.encode()).hexdigest()
start_body = [b for m, p, h, b in F.reqs if p.endswith("pair/start")][0]
assert secret.encode() not in start_body, "the secret itself went to pair/start"
t0 = time.time()
while not serverlink.linked() and time.time() - t0 < 5:
    time.sleep(0.02)
assert serverlink.linked(), "pairing never wrote server.json"
st = os.stat(os.environ["VIBB_SERVER_FILE"])
assert st.st_mode & 0o777 == 0o600, oct(st.st_mode)
cfg = serverlink.read_config()
assert cfg["url"] == URL and cfg["box_id"] == BOX and cfg["key"] == KEY \
    and cfg["pwa_url"] == "https://pwa.example" and cfg["linked_at"] > 0, cfg
polls = [p for m, p, h, b in F.reqs if p.startswith("/api/box/v1/pair/P1")]
assert len(polls) == 3 and all(f"proof={secret}" in p for p in polls), polls
print("1. pairing: hash to pair/start, proof polls, server.json 0600 OK")

# a cancelled pairing stops polling
F.reset()
p2 = serverlink.Pairing(URL, token.generate(), "stua", "stua.local")
p2.start()
time.sleep(0.12)
p2.cancel()
time.sleep(0.15)
n = F.pair_polls
time.sleep(0.2)
assert F.pair_polls == n and p2.state == "cancelled", (F.pair_polls, n, p2.state)
print("1b. B on the screen cancels: the polling stops OK")

# 2. first link: section logos PUT first, the import body rewritten to
#    cover:<sha>, Spotify API credentials along, library.json kept
F.reset()
logo = os.path.join(os.environ["VIBB_ART"], "section-musikk.jpg")
with open(logo, "wb") as f:
    f.write(jpeg("logo"))
logo_sha = hashlib.sha256(jpeg("logo")).hexdigest()
write_lib({"sections": [
    {"id": "musikk", "name": "Musikk", "image": logo,
     "entries": [{"name": "A", "target": "https://example.com/a.rss", "cache": 0}]},
    {"id": "bok", "name": "Bok", "entries": [
        {"name": "B", "target": "https://example.com/b.rss", "cache": 0}]}]})
before = open(os.environ["VIBB_LIBRARY"]).read()
with open(os.environ["VIBB_SPOTIFY_API"], "w") as f:
    json.dump({"client_id": "cid", "client_secret": "csecret"}, f)

APPLIED = []
NET = [True]
BUSY = [False]
saves0 = library._SAVES[0]


def apply(lib):
    APPLIED.append(lib)
    return daemon.apply_library(lib)     # the SAME helper PUT /library uses


REPORT = {"status": {"x": 1}, "media": [], "disk": {"free": 1, "total": 2},
          "battery": None, "sw": None, "engine": "soloist", "storytel": "none",
          "soloist": "ok", "host": "stua.local", "name": "stua"}
link = serverlink.Link(apply, lambda: NET[0], lambda: dict(REPORT),
                       busy=lambda: BUSY[0], server_url=lambda: URL)
serverlink.LINK = link
library.library_status = lambda: {"x": 1}
F.lib = {"version": 1, "sections": []}
assert link.cycle() == "ok"
kinds = [(m, p.split("?")[0][len("/api/box/v1/"):]) for m, p, h, b in F.reqs]
i_put = kinds.index(("PUT", f"covers/{logo_sha}"))
i_imp = kinds.index(("POST", "import"))
assert i_put < i_imp, kinds
imp = F.imported
secs = {s["id"]: s for s in imp["library"]["sections"]}
assert secs["musikk"]["image"] == f"cover:{logo_sha}", secs["musikk"]
assert "image" not in secs["bok"]
assert imp["spotify_api"] == {"client_id": "cid", "client_secret": "csecret"}
assert open(os.environ["VIBB_LIBRARY"] + ".pre-server").read() == before
assert serverlink.read_config().get("imported") is True
print("2. first link: logo PUT before import, cover:<sha>, spotify_api, "
      ".pre-server kept OK")

# 2b. a logo over the server's 512 KB (the box takes up to 3 MB): a 300 px
#     JPEG goes up instead; something that is no image goes nowhere
from PIL import Image  # noqa: E402
big = io.BytesIO()
Image.effect_noise((1400, 1400), 90).convert("RGB").save(big, "PNG")
big = big.getvalue()
assert len(big) > serverlink.COVER_MAX
small = serverlink._fit_cover(big)
assert small[:3] == b"\xff\xd8\xff" and len(small) <= serverlink.COVER_MAX
assert max(Image.open(io.BytesIO(small)).size) <= 300
assert serverlink._fit_cover(jpeg("ok")) == jpeg("ok")
assert serverlink._fit_cover(b"not an image" * 10) is None
print("2b. an oversized logo shrinks to a 300 px JPEG; junk is dropped OK")

# 3. a server library: its section cover downloaded once, the image
#    rewritten to the file, applied through daemon.apply_library
cov = jpeg("server-cover")
csha = hashlib.sha256(cov).hexdigest()
F.covers[csha] = cov
F.lib = {"version": 1, "sections": [
    {"id": "musikk", "name": "Musikk", "image": f"cover:{csha}",
     "entries": [{"id": "e1", "name": "A", "target": "https://example.com/a.rss",
                  "order": "auto", "cache": 0, "resume": True}]}]}
APPLIED.clear()
assert link.cycle() == "ok"
assert len(APPLIED) == 1, APPLIED
art = os.path.join(os.environ["VIBB_ART"], f"server-{csha}.jpg")
assert open(art, "rb").read() == cov
saved = json.load(open(os.environ["VIBB_LIBRARY"]))
assert saved["sections"][0]["image"] == art, saved
assert library._SAVES[0] > saves0, "apply did not wake the sweep"
assert link.version == version_of(F.lib)
assert json.load(open(os.path.join(os.environ["VIBB_STATE"],
                                   "server-link.json")))["version"] == link.version
src = open(os.path.join(REPO, "pi", "daemon.py")).read()
put = src[src.index("    def do_PUT(self):"):src.index("    def do_POST(self):")]
assert "apply_library(body)" in put and "save_library" not in put, \
    "PUT /library must use the shared apply helper"
print("3. a server library: cover downloaded + rewritten, applied via "
      "apply_library (same as PUT) OK")

# 4. If-None-Match -> 304: nothing applied again
F.reqs.clear()
APPLIED.clear()
link.sync_library()
libreq = [h for m, p, h, b in F.reqs if p.endswith("/library")]
assert libreq and libreq[0].get("If-None-Match") == f'"{link.version}"', libreq
assert APPLIED == [], "a 304 applied a library"
# ...and a restart knows the version too (one 304, no re-apply)
link2 = serverlink.Link(apply, lambda: True, lambda: dict(REPORT))
assert link2.version == link.version
print("4. If-None-Match/304: no re-apply, the version survives a restart OK")

# 5. the state report: version, status, covers; needed covers PUT
ecov = os.path.join(os.environ["VIBB_CACHE"], "cover-e1.jpg")
with open(ecov, "wb") as f:
    f.write(jpeg("entry-cover"))
esha = hashlib.sha256(jpeg("entry-cover")).hexdigest()
library.library_with_covers = lambda: {"sections": [{"entries": [
    {"id": "e1", "image": ecov}, {"id": "e2", "image": "https://x/y.jpg"}]}]}
F.reqs.clear()
F.need = [esha, "0" * 64]
link.send_state()
st_body = [json.loads(b) for m, p, h, b in F.reqs if p.endswith("/state")][0]
assert st_body["library_version"] == link.version
assert st_body["covers"] == {"e1": esha}, st_body["covers"]
assert st_body["status"] == {"x": 1} and st_body["host"] == "stua.local"
assert F.covers.get(esha) == jpeg("entry-cover"), "needed cover not PUT"
puts = [p for m, p, h, b in F.reqs if m == "PUT"]
assert puts == [f"/api/box/v1/covers/{esha}"], puts
print("5. state report: version, status, covers; the needed cover PUT OK")

# 5b. when it is sent: after a sweep pass, on a status change (debounced),
#     at the 5-minute floor — not otherwise
now = time.monotonic()
assert not link._state_due(now + 1)
link.note_sweep()
assert link._state_due(now + 1)
link._sweep = False
library.library_status = lambda: {"x": 2}
assert not link._state_due(now + 2), "a change must be debounced"
assert link._state_due(now + 2 + serverlink.STATE_DEBOUNCE_S)
library.library_status = lambda: {"x": 1}
link._changed_at = None
assert link._state_due(link._state_at + serverlink.STATE_FLOOR_S + 1)
print("5b. reports: after a sweep, a debounced change, the 5-min floor OK")

# 6. no cover transfer while audio needs the radio (library.BUSY_CHECK),
#    and (phase 4a) no stalled loop either: the library is applied
#    without the picture at once, the picture comes on a later turn
cov2 = jpeg("busy-cover")
sha2 = hashlib.sha256(cov2).hexdigest()
F.covers[sha2] = cov2
F.lib["sections"][0]["image"] = f"cover:{sha2}"
BUSY[0] = True
F.reqs.clear()
t0 = time.monotonic()
assert link.cycle() == "ok"
assert time.monotonic() - t0 < 2, "the loop waited for the radio"
assert not any(p.endswith(sha2) for m, p, h, b in F.reqs), \
    "a cover was fetched while audio needed the radio"
assert link._art_owed and link.version == version_of(F.lib)
assert not library.load_library()["sections"][0].get("image"), \
    "applied without the picture meanwhile"
assert link.cycle() == "ok" and not any(
    p.endswith(sha2) for m, p, h, b in F.reqs), "still busy: still owed"
BUSY[0] = False
assert link.cycle() == "ok"
assert any(p.endswith(sha2) for m, p, h, b in F.reqs)
assert not link._art_owed
assert library.load_library()["sections"][0]["image"].endswith(
    f"server-{sha2}.jpg")
print("6. no cover download while the radio is busy, and no stall: "
      "applied without it, fetched later OK")

# 7. off-network / hotspot: nothing reaches the server
F.reqs.clear()
NET[0] = False
assert link.cycle() == "offline" and link.state == "offline"
assert F.reqs == [], F.reqs
NET[0] = True
dsrc = src[src.index("def _link_net_ok"):src.index("class Handler")]
assert "_wlan_ip() is None" in dsrc and "hotspot_on()" in dsrc
for bad in ("set_wifi", "wifi_reconnect", "rfkill", "_PS_KICK", "_ps_mark"):
    assert bad not in dsrc, bad
print("7. no Wi-Fi / hotspot: the link sleeps, no request OK")

# 8. one kept-alive connection for the whole loop
F.peers.clear()
for _ in range(3):
    assert link.cycle() == "ok"
assert len(F.peers) == 1, F.peers
print("8. one kept-alive connection across polls OK")

# 9. a dead server: backoff, then 401 -> .revoked, standalone
link._sleep = lambda s: SLEPT.append(s)
SLEPT = []
srv_port = URL
F.auth_ok = True
bad = serverlink.Link(apply, lambda: True, lambda: dict(REPORT))
bad._sleep = lambda s: SLEPT.append(s)
cfg = serverlink.read_config()
cfg_dead = dict(cfg, url="http://127.0.0.1:1")
serverlink.write_config(cfg_dead)
assert bad.cycle() == "retry" and bad.state == "retrying"
assert bad.cycle() == "retry"
assert 4 <= SLEPT[0] <= 6 and 12 <= SLEPT[1] <= 18, SLEPT
serverlink.write_config(cfg)
F.auth_ok = False
assert link.cycle() == "revoked"
assert not serverlink.linked() and link.state == "revoked"
assert os.path.exists(os.environ["VIBB_SERVER_FILE"] + ".revoked")
print("9. backoff on failure; 401 -> server.json.revoked, standalone OK")

# 10. the key and the pairing secret never reached the log
text = "".join(LOG.buf)
assert KEY not in text and secret not in text and "Bearer" not in text, \
    "a secret reached the log"
assert "csecret" not in text
print("10. no key, secret or Authorization in the log OK")

sys.stdout = LOG.real
print("\nSERVERLINK LINK OK")
