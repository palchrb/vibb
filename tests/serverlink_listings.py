#!/usr/bin/env python3
"""AM-183, the box's half: a linked box takes its NRK/RSS listings from
the server and stops asking the sources itself (pi/vibb/listings.py,
serverlink.Link.sync_listings, content._server_listed, the sweep's
library.wake_sync_for). No outside network: the feed is served on
127.0.0.1, NRK's psapi is stubbed.

 1. end to end against the REAL server (its lister on, private fetches
    allowed for the local feed): the listing reaches the box's CACHE_DIR
    byte for byte, the marker names it, the sweep is woken for it; an
    entry the box keeps no offline copies of is not fetched.
 2. the sweep's own sync (content.py sync-feed, the real subprocess)
    downloads the new episodes WITHOUT asking the feed; unlinked (the
    server forgot the box), the marker is gone and the box asks the feed
    itself again.
 3. NRK: a server listing counts as fresh for content._catalog/sync —
    however old its fetched_at — while confirmed within 24 h; older, the
    box asks psapi itself. A standalone box (no marker) is unchanged.
 4. the link checks every answer: only the file names the entry's own
    target has, JSON objects, the version matching the files; a big
    listing waits while the radio is busy, a small known one does not;
    an unchanged version is not fetched again, a pruned file is.
 5. the sweep: a listing woken entry is synced in a save round, nothing
    else is.
"""
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_DIR = os.path.join(REPO, "server")
for _k in list(os.environ):
    if _k.lower().endswith("_proxy"):
        os.environ.pop(_k)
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
os.environ.update({"VIBB_SYNC_RETRY_QUIET": "0.2", "VIBB_SYNC_RETRY_MAX": "0.5",
                   "VIBB_SYNC_RETRY_POLL": "0.05", "VIBB_SYNC_STAGGER": "0",
                   "VIBB_SYNC_BUSY_RECHECK": "1", "VIBB_SYNC_DELAY": "0",
                   "VIBB_SYNC_SETTLE": "0.1"})
sys.path.insert(0, os.path.join(REPO, "pi"))
CACHE = os.environ["VIBB_CACHE"]


# --- the feed, on 127.0.0.1 -------------------------------------------------------
HITS = []
ITEMS = {"/show.rss": ["ep2", "ep1"], "/zero.rss": ["z1"]}


class FeedH(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        HITS.append(self.path)
        if self.path in ITEMS:
            body = ("<?xml version='1.0'?><rss><channel><title>T</title>"
                    + "".join(f"<item><title>{t}</title><enclosure url="
                              f"'{FEED_BASE}/{t}.mp3'/></item>"
                              for t in ITEMS[self.path])
                    + "</channel></rss>").encode()
        elif self.path.endswith(".mp3"):
            body = b"ID3" + b"\0" * 64
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


FS = ThreadingHTTPServer(("127.0.0.1", 0), FeedH)
threading.Thread(target=FS.serve_forever, daemon=True).start()
FEED_BASE = f"http://127.0.0.1:{FS.server_address[1]}"
FEED, ZERO = FEED_BASE + "/show.rss", FEED_BASE + "/zero.rss"


def feed_hits(path="/show.rss"):
    return HITS.count(path)


# --- the real server -----------------------------------------------------------
def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


SYNC_P, PWA_P = free_port(), free_port()
SRV_DATA = os.path.join(TMP, "server-data")
SRV_LOG = os.path.join(TMP, "server.log")
env = {k: v for k, v in os.environ.items() if not k.startswith("VIBB_")}
env.update(VIBB_SERVER_DATA=SRV_DATA,
           VIBB_SYNC_BIND=f"127.0.0.1:{SYNC_P}", VIBB_PWA_BIND=f"127.0.0.1:{PWA_P}",
           VIBB_WAIT_S="2", VIBB_PWA_URL="https://phone.test",
           VIBB_PWA_HOSTS="phone.test", VIBB_PUBLIC_URL=f"http://127.0.0.1:{SYNC_P}",
           VIBB_PROFILE_SYNC_S="3600", VIBB_LISTER="1", VIBB_COVERFILL="0",
           VIBB_ALLOW_PRIVATE_FETCH="1",       # the feed is on 127.0.0.1
           PYTHONPATH=os.path.join(REPO, "pi"))
proc = subprocess.Popen([sys.executable, os.path.join(SERVER_DIR, "vibbserver.py")],
                        env=env, stdout=open(SRV_LOG, "w"), stderr=subprocess.STDOUT)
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


def eid(t):
    return hashlib.sha1(t.encode()).hexdigest()[:8]


try:
    for _ in range(100):
        try:
            if http(SYNC_P, "GET", "/api/box/v1/healthz")[0] == 200:
                break
        except OSError:
            time.sleep(0.1)
    else:
        raise AssertionError("the server did not come up:\n" + open(SRV_LOG).read())

    import daemon  # noqa: E402
    from vibb import content, library, listings, serverlink, token  # noqa: E402

    # 1 ---------------------------------------------------------------------
    secret = token.generate()
    r = serverlink.start_pairing(URL, secret, "Stua", "stua.local")
    assert pwa("POST", "/link", {"pair_id": r["pair_id"], "s": secret})[0] == 200
    t0 = time.time()
    while not serverlink.linked() and time.time() - t0 < 10:
        time.sleep(0.05)
    assert serverlink.linked()
    library.save_library(library.normalize_library({"sections": [
        {"id": "pod", "name": "Pod", "entries": [
            {"name": "Show", "target": FEED, "cache": 2},
            {"name": "Zero", "target": ZERO, "cache": 0},
            {"name": "Liste", "target": "https://open.spotify.com/album/AAA",
             "cache": 1}]}]}))
    library.library_status = lambda: {"entries": {}}
    BUSY = [False]
    link = serverlink.Link(daemon.apply_library, lambda: True, lambda: {},
                           busy=lambda: BUSY[0])
    serverlink.LINK = link
    key = content.feed_key(FEED)
    box_file = os.path.join(CACHE, key, "feed.json")
    library._take_listed()
    for _ in range(10):
        assert link.cycle() == "ok", link.state
        if os.path.exists(box_file):
            break
    assert os.path.exists(box_file), "the listing reached the box"
    srv_file = os.path.join(SRV_DATA, "cache", key, "feed.json")
    assert open(box_file, "rb").read() == open(srv_file, "rb").read(), \
        "byte for byte the server's file"
    assert json.load(open(box_file))["items"][0][1] == "ep2"
    assert not os.path.exists(os.path.join(CACHE, content.feed_key(ZERO))), \
        "no offline copies wanted: not fetched"
    m = json.load(open(os.path.join(CACHE, content.LISTINGS_MARKER)))
    assert m["files"] == [f"{key}/feed.json"] and time.time() - m["confirmed_at"] < 30, m
    assert m["lv"] and m["entries"][eid(FEED)]["files"] == [f"{key}/feed.json"]
    assert library._take_listed() == {FEED}, "the sweep is woken for it"
    assert content._server_listed(f"{key}/feed.json")
    n_server = feed_hits()
    assert n_server == 1, f"the server asked the feed once ({HITS})"
    assert link.cycle() == "ok"
    assert library._take_listed() == set(), "nothing new: no wake"
    print("1. the server's listing reaches the box byte for byte, the sweep woken OK")

    # 2 ---------------------------------------------------------------------
    worked = library._sync_one(["sync-feed", FEED, "2"])
    assert worked, "the sweep's sync downloaded"
    assert feed_hits() == n_server, f"the box did not ask the feed ({HITS})"
    for t in ("ep2", "ep1"):
        assert f"/{t}.mp3" in HITS
        assert os.path.exists(os.path.join(CACHE, key, f"{content._feed_episode_id(FEED_BASE + '/' + t + '.mp3')}.mp3"))
    assert library.content.newest_episode_id(FEED) == \
        content._feed_episode_id(FEED_BASE + "/ep2.mp3")
    st, _ = pwa("POST", f"/boxes/{serverlink.read_config()['box_id']}/unlink")
    assert st == 200
    assert link.cycle() == "revoked"
    assert not os.path.exists(os.path.join(CACHE, content.LISTINGS_MARKER)), \
        "unlinked: the marker goes"
    ITEMS["/show.rss"].insert(0, "ep3")
    library._sync_one(["sync-feed", FEED, "2"])
    assert feed_hits() == n_server + 1, "standalone again: the box asks the feed"
    assert "/ep3.mp3" in HITS
    print("2. the sweep downloads without asking the feed; unlinked it asks again OK")
finally:
    if proc.poll() is None:
        proc.terminate()
        proc.wait(10)

# 3 -------------------------------------------------------------------------
PSAPI = []
DL = []


def fake_get_json(url):
    PSAPI.append(url)
    raise OSError("psapi asked")


content._get_json = fake_get_json
content._online = lambda: True
content._download = lambda url, dest, *a, **k: (DL.append(url), open(dest, "wb").close())
content._download_image = lambda *a, **k: None
cat = {"fetched_at": time.time() - 3 * 86400, "image": None, "episodes": [
    {"id": f"e{i}", "title": f"E{i}", "image": None,
     "url": f"https://cdn.test/e{i}.mp3"} for i in (1, 2, 3)]}
cat_text = json.dumps(cat)
NAME = "catalog-minpod.json"
POD = "https://radio.nrk.no/podkast/minpod"
served = {"files": {NAME: cat_text}}
GETS = []


def stub_get(path):
    GETS.append(path)
    if "files" not in served:
        return 404, b""
    files = served["files"]
    return 200, json.dumps({"version": served.get(
        "version", listings.version_of(files)), "files": files}).encode()


BOXLIB = {"sections": [{"id": "s", "entries": [
    {"id": eid(POD), "target": POD, "cache": 1},
    {"id": eid(FEED), "target": FEED, "cache": 0}]}]}
WOKE = []
bl = listings.BoxListings(get=stub_get, busy=lambda: BUSY[0],
                          wake=WOKE.extend, library=lambda: BOXLIB)
V1 = listings.version_of({NAME: cat_text})
assert bl.apply({eid(POD): V1, eid(FEED): "whatever"}) == [eid(POD)]
assert GETS == [f"listings/{eid(POD)}"], "cache 0: not fetched"
assert open(os.path.join(CACHE, NAME)).read() == cat_text and WOKE == [POD]
eps = content._catalog("minpod")
assert [e["id"] for e in eps] == ["e1", "e2", "e3"] and PSAPI == [], \
    "three days old, but from the server: no psapi call"
content.sync("minpod", 2, "podcast")
assert PSAPI == [] and DL == ["https://cdn.test/e3.mp3", "https://cdn.test/e2.mp3"], DL
mpath = os.path.join(CACHE, content.LISTINGS_MARKER)
m = json.load(open(mpath))
m["confirmed_at"] = time.time() - 25 * 3600
json.dump(m, open(mpath, "w"))
content._catalog("minpod")
assert len(PSAPI) == 1, "confirmed over 24 h ago: the box asks psapi itself"
os.remove(mpath)
PSAPI.clear()
content._catalog("minpod")
assert len(PSAPI) == 1, "a standalone box (no marker) lists as it always did"
print("3. NRK: fresh from the server, old falls back, standalone unchanged OK")

# 4 -------------------------------------------------------------------------
bl = listings.BoxListings(get=stub_get, busy=lambda: BUSY[0],
                          wake=WOKE.extend, library=lambda: BOXLIB)
assert bl.applied == {} and bl.lv is None, "the marker was gone: nothing known"
GETS.clear()
WOKE.clear()
before = open(os.path.join(CACHE, NAME)).read()
for bad in ({"../../etc/passwd": "{}"}, {"catalog-other.json": cat_text},
            {NAME: cat_text, "catalog-series-minpod.json": cat_text},
            {NAME: "[1, 2]"}, {NAME: "not json"}):
    served["files"] = bad
    assert bl.apply({eid(POD): "v"}) == [], bad
served["files"], served["version"] = {NAME: cat_text}, "0000000000000000"
assert bl.apply({eid(POD): "v"}) == [], "a version that does not match the files"
served.pop("version")
assert open(os.path.join(CACHE, NAME)).read() == before and WOKE == []
assert not os.path.exists(os.path.join(TMP, "etc", "passwd"))
GETS.clear()
BUSY[0] = True
assert bl.apply({eid(POD): V1}) == [] and GETS == [], "size unknown + busy: waits"
BUSY[0] = False
assert bl.apply({eid(POD): V1}) == [eid(POD)] and len(GETS) == 1
GETS.clear()
st0 = os.stat(mpath).st_mtime_ns
assert bl.apply({eid(POD): V1}) == [] and GETS == [], "same version: no request"
assert os.stat(mpath).st_mtime_ns == st0, "and the marker is not rewritten"
cat["episodes"].append({"id": "e4", "title": "E4", "image": None,
                        "url": "https://cdn.test/e4.mp3"})
served["files"] = {NAME: json.dumps(cat)}
V2 = listings.version_of(served["files"])
BUSY[0] = True
assert bl.apply({eid(POD): V2}) == [eid(POD)], "a small known listing: at once"
BUSY[0] = False
assert json.load(open(os.path.join(CACHE, NAME)))["episodes"][-1]["id"] == "e4"
bl.applied[eid(POD)]["n"] = listings.BIG_BYTES + 1
cat["episodes"].append({"id": "e5", "title": "E5", "image": None, "url": "u"})
served["files"] = {NAME: json.dumps(cat)}
BUSY[0] = True
GETS.clear()
assert bl.apply({eid(POD): "v3"}) == [] and GETS == [], "a big one waits"
BUSY[0] = False
os.remove(os.path.join(CACHE, NAME))       # pruned by the apply path
GETS.clear()
served["files"] = {NAME: json.dumps(cat)}
V3 = listings.version_of(served["files"])
bl.applied[eid(POD)]["v"] = V3
assert bl.apply({eid(POD): V3}) == [eid(POD)] and len(GETS) == 1, "missing file: fetched"
assert bl.apply({}) == [] and json.load(open(mpath))["files"] == [], \
    "gone from the map: no longer vouched for"
assert not content._server_listed(NAME)
print("4. names, JSON and version checked; busy, unchanged, pruned OK")

# 5 -------------------------------------------------------------------------
library.BUSY_CHECK = lambda: False
library._last_sweep = lambda: 0.0
library.sync_profile_sections = lambda: None
library.content.ensure_spotify_art = lambda targets: None
library.content.shrink_covers = lambda: None
library._mark_new_seen = lambda t, nid: None
library.SYNC_BUSY_RECHECK_S = 0.1
CALLS = []
library._sync_one = lambda argv, mod=None: CALLS.append(argv[1]) or True
A, B = "https://example.com/a.xml", "https://example.com/b.xml"
with open(os.environ["VIBB_LIBRARY"], "w") as f:
    json.dump({"sections": [{"name": "S", "entries": [
        {"name": "a", "target": A, "cache": 5},
        {"name": "b", "target": B, "cache": 5}]}]}, f)
library._SYNCED.clear()
threading.Thread(target=library._cache_sweeper, daemon=True).start()
end = time.monotonic() + 6
while len(CALLS) < 2 and time.monotonic() < end:
    time.sleep(0.02)
assert sorted(CALLS) == [A, B], CALLS
time.sleep(0.4)
CALLS.clear()
library.wake_sync_for([B])
end = time.monotonic() + 6
while not CALLS and time.monotonic() < end:
    time.sleep(0.02)
time.sleep(0.4)
assert CALLS == [B], f"the listed entry and nothing else: {CALLS}"
CALLS.clear()
library.wake_sync()
time.sleep(0.6)
assert CALLS == [], "a plain wake with nothing new: nothing"
print("5. a new listing syncs that entry in a save round OK")

text = open(SRV_LOG).read()
assert secret not in text and "Bearer" not in text
print("\nSERVERLINK LISTINGS OK")
