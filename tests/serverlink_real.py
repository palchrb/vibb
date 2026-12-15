#!/usr/bin/env python3
"""AM-180 end to end: the box's serverlink against the REAL vibb server
(server/vibbserver.py, AM-179), started as its own process on 127.0.0.1
— a separate process, so its SSRF guard and its environment stay its own.

Pins the whole first-link story with nothing faked on the server side:
pair from the box, approve on the server's PWA port, first link (logo
PUT, import), the server's merged library back on the box through the
daemon's apply helper, a PWA edit reaching the box through the long-poll,
304 on no change, the state report landing as /library/status, and a
server-side unlink turning the box standalone (.revoked). Neither log
holds the key or the secret.

Skips (exit 0) when the server is not in this checkout; set
VIBB_TEST_SERVER_DIR to point at one elsewhere."""
import hashlib
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_DIR = os.environ.get("VIBB_TEST_SERVER_DIR") or os.path.join(REPO, "server")
if not os.path.isfile(os.path.join(SERVER_DIR, "vibbserver.py")):
    print("serverlink_real: SKIP (no server/vibbserver.py here)")
    sys.exit(0)

TMP = tempfile.mkdtemp()
for k, v in {"VIBB_STATE": "state", "VIBB_CACHE": "cache", "VIBB_ART": "art",
             "VIBB_MEDIA": "media", "VIBB_RUN": "run"}.items():
    os.environ[k] = os.path.join(TMP, v)
    os.makedirs(os.environ[k], exist_ok=True)
ETC = os.path.join(TMP, "etc")
os.makedirs(ETC)
os.environ["VIBB_LIBRARY"] = os.path.join(ETC, "library.json")
os.environ["VIBB_SETTINGS"] = os.path.join(ETC, "settings.json")
os.environ["VIBB_SERVER_FILE"] = os.path.join(ETC, "server.json")
os.environ["VIBB_SPOTIFY_API"] = os.path.join(ETC, "spotify-api.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(ETC, "api-token")
os.environ["VIBB_PAIR_POLL_S"] = "0.1"
os.environ["VIBB_LINK_WAIT_S"] = "2"
sys.path.insert(0, os.path.join(REPO, "pi"))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


SYNC_P, PWA_P = free_port(), free_port()
SRV_LOG = os.path.join(TMP, "server.log")
env = {k: v for k, v in os.environ.items()
       if not k.lower().endswith("_proxy") and not k.startswith("VIBB_")}
env.update(VIBB_SERVER_DATA=os.path.join(TMP, "server-data"),
           VIBB_SYNC_BIND=f"127.0.0.1:{SYNC_P}",
           VIBB_PWA_BIND=f"127.0.0.1:{PWA_P}",
           VIBB_WAIT_S="2", VIBB_PWA_URL="https://phone.test",
           VIBB_PWA_HOSTS="phone.test", VIBB_PUBLIC_URL=f"http://127.0.0.1:{SYNC_P}",
           VIBB_PROFILE_SYNC_S="3600",
           VIBB_LISTER="0", VIBB_COVERFILL="0",   # AM-183: no real NRK/RSS requests
           PYTHONPATH=os.path.join(REPO, "pi"))   # THIS checkout's vibb
proc = subprocess.Popen([sys.executable, os.path.join(SERVER_DIR, "vibbserver.py")],
                        env=env, stdout=open(SRV_LOG, "w"),
                        stderr=subprocess.STDOUT)
URL = f"http://127.0.0.1:{SYNC_P}"


def http(port, method, path, body=None, host=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data,
                                 method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if host:
        req.add_header("Host", host)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def pwa(method, path, body=None):
    if method != "GET" and body is None:
        body = {}
    return http(PWA_P, method, path, body, host="phone.test")


class Tee(io.TextIOBase):
    def __init__(self, real):
        self.real, self.buf = real, []

    def write(self, s):
        self.buf.append(s)
        return self.real.write(s)

    def flush(self):
        self.real.flush()


try:
    for _ in range(100):
        try:
            if http(SYNC_P, "GET", "/api/box/v1/healthz")[0] == 200:
                break
        except OSError:
            time.sleep(0.1)
    else:
        raise AssertionError("the server did not come up:\n" + open(SRV_LOG).read())

    LOG = Tee(sys.stdout)
    sys.stdout = LOG
    import daemon  # noqa: E402
    from vibb import library, serverlink, token  # noqa: E402

    # 1. pair from the box, approve on the server's PWA port
    secret = token.generate()
    r = serverlink.start_pairing(URL, secret, "Stua", "stua.local")
    assert r["pwa_url"] == "https://phone.test", r
    st, b = pwa("GET", "/boxes")
    assert [p["pair_id"] for p in b["pending"]] == [r["pair_id"]], b
    st, b = pwa("POST", "/link", {"pair_id": r["pair_id"], "s": secret})
    assert st == 200, (st, b)
    t0 = time.time()
    while not serverlink.linked() and time.time() - t0 < 10:
        time.sleep(0.05)
    cfg = serverlink.read_config()
    assert cfg and cfg["url"] == URL, cfg
    BOX = cfg["box_id"]
    print("1. paired from the box, approved on the server PWA OK")

    # 2. first link: logo + library + spotify_api up; the merged library down
    logo = os.path.join(os.environ["VIBB_ART"], "section-musikk.jpg")
    LOGO = b"\xff\xd8\xff\xe0" + b"logo" * 64
    with open(logo, "wb") as f:
        f.write(LOGO)
    library.save_library(library.normalize_library({"sections": [
        {"id": "musikk", "name": "Musikk", "image": logo, "entries": [
            {"name": "A", "target": "https://open.spotify.com/album/AAA", "cache": 0},
            {"name": "B", "target": "https://example.com/b.rss", "cache": 0}]}]}))
    with open(os.environ["VIBB_SPOTIFY_API"], "w") as f:
        json.dump({"client_id": "cid", "client_secret": "csecret"}, f)
    library.library_status = lambda: {"entries": {"x": {"have": 1}}}
    REPORT = {"status": {"entries": {"x": {"have": 1}}},
              "media": [{"collection": "Lydbok", "path": "/m/Lydbok",
                         "files": ["a.mp3"], "bytes": 9}],
              "disk": {"free": 1, "total": 2}, "battery": {"pct": 80, "charging": False},
              "sw": None, "engine": "soloist", "storytel": "none", "soloist": "ok",
              "host": "stua.local", "name": "Stua"}
    link = serverlink.Link(daemon.apply_library, lambda: True, lambda: dict(REPORT),
                           busy=lambda: False)
    serverlink.LINK = link
    assert link.cycle() == "ok", link.state
    lsha = hashlib.sha256(LOGO).hexdigest()
    st, shared = pwa("GET", "/library")
    sec = shared["sections"][0]
    assert sec["image"] == f"cover:{lsha}", sec
    assert {e["name"] for e in sec["entries"]} == {"A", "B"}
    ticks = pwa("GET", "/ticks")[1]
    assert set(ticks[BOX]) == {e["id"] for e in sec["entries"]}, ticks
    box_lib = json.load(open(os.environ["VIBB_LIBRARY"]))
    art = os.path.join(os.environ["VIBB_ART"], f"server-{lsha}.jpg")
    assert box_lib["sections"][0]["image"] == art and open(art, "rb").read() == LOGO
    assert {e["name"] for e in box_lib["sections"][0]["entries"]} == {"A", "B"}
    assert os.path.exists(os.environ["VIBB_LIBRARY"] + ".pre-server")
    print("2. first link: logo + import up, the merged library down OK")

    # 3. the state report reached the server
    st, rs = pwa("GET", f"/library/status?box={BOX}")
    assert st == 200 and rs["entries"] == {"x": {"have": 1}} and rs["as_of"], rs
    st, md = pwa("GET", f"/media?box={BOX}")
    assert md["collections"][0]["files"] == ["a.mp3"], md
    print("3. the state report is the server's /library/status and /media OK")

    # 4. an edit on the server PWA reaches the box through the long-poll
    shared["sections"][0]["entries"].append(
        {"name": "C", "target": "https://example.com/c.rss"})
    st, _ = pwa("PUT", f"/library?box={BOX}", shared)
    assert st == 200
    assert link.cycle() == "ok"
    box_lib = json.load(open(os.environ["VIBB_LIBRARY"]))
    assert {e["name"] for e in box_lib["sections"][0]["entries"]} == {"A", "B", "C"}
    assert link.sync_library() is False, "no change must be a 304"
    print("4. a PWA edit reaches the box; no change is a 304 OK")

    # 5. a server-side unlink: 401 -> .revoked, standalone
    st, _ = pwa("POST", f"/boxes/{BOX}/unlink")
    assert st == 200
    assert link.cycle() == "revoked"
    assert not serverlink.linked()
    assert os.path.exists(os.environ["VIBB_SERVER_FILE"] + ".revoked")
    print("5. unlinked on the server: the box goes standalone OK")

    # 6. no secret in either log
    key = cfg["key"]
    sys.stdout = LOG.real
    proc.terminate()
    proc.wait(10)
    for text in ("".join(LOG.buf), open(SRV_LOG).read()):
        assert key not in text and secret not in text and "csecret" not in text
        assert "Bearer" not in text
    print("6. neither log holds the key, the secret or the Spotify secret OK")
finally:
    if proc.poll() is None:
        proc.terminate()
        proc.wait(10)

print("\nSERVERLINK REAL SERVER OK")
