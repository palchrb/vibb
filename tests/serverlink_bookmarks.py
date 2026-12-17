#!/usr/bin/env python3
"""Phase 5 (AM-191), the box's half: its bookmark files mirrored on the
vibb server, and restored on a box that REPLACED another
(docs/PLAN-server-phase5.md).

A. the link's requests faked (the contract files as the server's answers):
   1. bookmark_files() is backup's progress list under names (state/,
      soloist/) - the same paths, one list; nothing in _STATE_EXCLUDE
      (server-bookmarks.json, server-link.json, now-playing.json) is ever
      a name;
   2. the first report after a link carries every file and full: true, in
      state_report.json's shape; bookmarks_ack (state_answer_bookmarks.json)
      -> the ack map in STATE_DIR/server-bookmarks.json; the next report
      carries none; a changed file goes alone; an unchanged one is not
      read again (sha cached by mtime/size);
   3. a file removed (clear_state) goes as `gone`, then leaves the map;
   4. when: a pause/stop (no audio, the newest change 30 s old) is due,
      a fresher change is not yet; while audio plays at most one per
      BM_UPLOAD_S (600 s); while BUSY nothing (not due, not attached to a
      report that goes anyway);
   5. the 192 KB cap: oldest-changed first, the rest next report; full
      dropped (logged) when every file does not fit at once; a file over
      128 KB and one that is not JSON are skipped, logged by name once,
      not sent again until they change; a file the server did not take is
      not resent until it changes; a server without bookmarks_ack: none
      sent any more;
   6. the ack map lost (a reset) or another box id (a new link): full again;
   7. restore (bookmarks_answer.json): a missing file is written, one the
      box has is never overwritten, a bad name / a value that is not a
      JSON object is skipped and logged by name; the flag in server.json
      goes; the next report is full;
   8. no bookmark contents in the log;
   9. restic on a linked box: the scheduled backup is off by default
      (main() says so and runs nothing), the page can turn it on; a box
      on its own keeps it on.
B. end to end against the REAL server (its own process): a box reports its
   bookmarks; its SD card "dies" (state wiped, unlinked); the fresh box
   pairs, approved as "Erstatter Stua": the collect says replaced, the
   link writes the old box's files back (same JSON), the import answers
   409 (taken as done), the report after is full; the old card, booted
   after, gets 401 and goes standalone, and says so."""
import builtins
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TMP = tempfile.mkdtemp()
for k, v in {"VIBB_STATE": "state", "VIBB_CACHE": "cache", "VIBB_ART": "art",
             "VIBB_MEDIA": "media", "VIBB_RUN": "run",
             "VIBB_SOLOIST_DATA": "soloist"}.items():
    os.environ[k] = os.path.join(TMP, v)
    os.makedirs(os.environ[k], exist_ok=True)
ETC = os.path.join(TMP, "etc")
os.makedirs(ETC)
os.environ["VIBB_ETC"] = ETC
os.environ["VIBB_LIBRARY"] = os.path.join(ETC, "library.json")
os.environ["VIBB_SETTINGS"] = os.path.join(ETC, "settings.json")
os.environ["VIBB_SERVER_FILE"] = os.path.join(ETC, "server.json")
os.environ["VIBB_SPOTIFY_API"] = os.path.join(ETC, "spotify-api.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(ETC, "api-token")
os.environ["VIBB_PAIR_POLL_S"] = "0.1"
os.environ["VIBB_LINK_WAIT_S"] = "2"
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "pi"))

from contract_server_files import load, same_shape  # noqa: E402

REP = load("state_report.json")
ACK = load("state_answer_bookmarks.json")
GOT = load("bookmarks_answer.json")
LINK = load("link_replace.json")


class Tee(io.TextIOBase):
    def __init__(self, real):
        self.real, self.buf = real, []

    def write(self, s):
        self.buf.append(s)
        return self.real.write(s)

    def flush(self):
        self.real.flush()


LOG = Tee(sys.stdout)
sys.stdout = LOG
from vibb import backup, bookmarks, serverlink  # noqa: E402

STATE = os.environ["VIBB_STATE"]
STORE = os.path.join(os.environ["VIBB_SOLOIST_DATA"], "vibb")
MARK = "FAKE-bookmark-content-9c1e"


def put(path, obj, age=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w") as f:
        json.dump(obj, f)
    os.replace(path + ".tmp", path)
    if age is not None:
        t = time.time() - age
        os.utime(path, (t, t))


def sp(name):
    return os.path.join(STATE, name)


# --- A ------------------------------------------------------------------------
serverlink.write_config({"url": "https://sync.example.com", "box_id":
                         LINK["collect"]["box_id"], "key": "fake-key-A",
                         "imported": True})
bookmarks.save_state("snipp-snapp-snute", "https://example.com/ep12.mp3",
                     612.4, episode_id=MARK)
put(sp("a1b2c3d4e5f6.json"), {"url": "u", "pos": 30, "id": "x"}, age=3600)
put(os.path.join(STORE, "order-0123456789ab.json"), {"order": [3, 1, 2]},
    age=7200)
for skip in ("now-playing.json", "server-link.json", "server-bookmarks.json",
             "output.json"):
    put(sp(skip), {"skip": True}, age=10)
os.utime(sp("snipp-snapp-snute.json"), (time.time() - 60,) * 2)

# 1 -------------------------------------------------------------------------
files = serverlink.bookmark_files()
assert sorted(files.values()) == sorted(backup._progress_files()), \
    "one list: backup's progress files"
assert set(files) == {"state/snipp-snapp-snute.json", "state/a1b2c3d4e5f6.json",
                      "soloist/order-0123456789ab.json"}, files
assert "server-bookmarks.json" in backup._STATE_EXCLUDE
print("1. bookmark_files() = backup's progress list, excluded never named OK")

# 2 -------------------------------------------------------------------------
SENT, ANSWER = [], {"mode": "ack"}


def fake_req(method, path, body=None, headers=None, ok=(200,),
             ctype="application/json", timeout=None):
    SENT.append((method, path, body))
    if method == "POST" and path == "state":
        bm = body.get("bookmarks")
        out = {"need": []}
        if ANSWER["mode"] == "old":
            pass                              # a server before phase 5
        elif isinstance(bm, dict):
            refuse = ANSWER.get("refuse", ())
            out["bookmarks_ack"] = {n: f["sha"] for n, f in bm["files"].items()
                                    if n not in refuse}
        return 200, {}, json.dumps(out).encode()
    if method == "GET" and path == "bookmarks":
        return 200, {}, json.dumps(ANSWER["bookmarks"]).encode()
    return 404, {}, b"{}"


BUSY, PLAYING = {"on": False}, {"on": False}
link = serverlink.Link(lambda lib: lib, lambda: True, lambda: {},
                       busy=lambda: BUSY["on"],
                       playing=lambda: PLAYING["on"])
link._req = fake_req


def report():
    """One report as cycle() sends it -> its bookmarks."""
    link.send_state()
    return SENT[-1][2]["bookmarks"]


bm = report()
assert bm["full"] is True and bm["gone"] == [], bm
assert set(bm["files"]) == set(files), bm["files"].keys()
same_shape(REP["bookmarks"], bm, "the report's bookmarks", maps={"files"},
           opaque={"files{}.data"})
for name, f in bm["files"].items():
    raw = open(files[name], "rb").read()
    assert f["data"] == json.loads(raw), name
    assert f["sha"] == serverlink.hashlib.sha256(raw).hexdigest(), name
same_shape(ACK, {"need": [], "bookmarks_ack": {
    n: f["sha"] for n, f in bm["files"].items()}}, "the ack", maps={
    "bookmarks_ack"})
saved = json.load(open(serverlink.BM_FILE))
assert saved["full"] is False and set(saved["ack"]) == set(files), saved
assert link._bm_pending() == ([], [])
assert report() is None, "nothing changed: no bookmarks"
# a changed file goes alone; an unchanged one is not read again
READS = []
real_open = builtins.open


def counting_open(path, *a, **kw):
    READS.append(str(path))
    return real_open(path, *a, **kw)


serverlink.open = counting_open
bookmarks.save_state("snipp-snapp-snute", "https://example.com/ep12.mp3",
                     700.0, episode_id=MARK)
link._bm_pending()
assert READS == [files["state/snipp-snapp-snute.json"]], READS
del READS[:]
link._bm_pending()
assert READS == [], "an unchanged file is not hashed again"
del serverlink.open
bm = report()
assert list(bm["files"]) == ["state/snipp-snapp-snute.json"], bm
assert bm["full"] is False and bm["gone"] == []
assert bm["files"]["state/snipp-snapp-snute.json"]["data"]["pos"] == 700.0
print("2. first report full, ack map kept, then only a changed file OK")

# 3 -------------------------------------------------------------------------
os.remove(sp("a1b2c3d4e5f6.json"))
bm = report()
assert bm["gone"] == ["state/a1b2c3d4e5f6.json"] and bm["files"] == {}, bm
assert "state/a1b2c3d4e5f6.json" not in json.load(open(serverlink.BM_FILE))["ack"]
assert report() is None
print("3. a removed file goes as gone, then leaves the ack map OK")

# 4 -------------------------------------------------------------------------
link._state_at = time.monotonic()           # the 5-min floor is not due
link._status_key = link._status_now()       # nor a status change
link._bm_at = time.monotonic()
assert link._state_due() is False
put(sp("pause.json"), {"pos": 1})            # just written: still settling
assert link._state_due() is False, "a fresh change waits for the debounce"
os.utime(sp("pause.json"), (time.time() - serverlink.STATE_DEBOUNCE_S - 1,) * 2)
assert link._state_due() is True, "a pause/stop: reported after 30 s"
BUSY["on"] = True
assert link._state_due() is False, "never for bookmarks while BUSY"
link._force_state = True                    # a report that goes anyway ...
link.send_state()
assert SENT[-1][2]["bookmarks"] is None, "... carries none while BUSY"
BUSY["on"] = False
PLAYING["on"] = True
link._bm_at = time.monotonic()
assert link._state_due() is False, "playing: not before BM_UPLOAD_S"
link._bm_at = time.monotonic() - serverlink.BM_UPLOAD_S + 5
assert link._state_due() is False
link._bm_at = time.monotonic() - serverlink.BM_UPLOAD_S - 1
assert serverlink.BM_UPLOAD_S == 600
assert link._state_due() is True, "playing: one upload per 600 s"
bm = report()
assert list(bm["files"]) == ["state/pause.json"], bm
put(sp("pause.json"), {"pos": 2}, age=120)
assert link._state_due() is False, "the next one waits 600 s again"
PLAYING["on"] = False
assert link._state_due() is True
report()
print("4. pause: within the debounce; playing: 600 s cap; BUSY: nothing OK")

# 5 -------------------------------------------------------------------------
os.remove(serverlink.BM_FILE)               # a reset: full owed
big = {f"blob{i}.json": {"x": chr(97 + i) * (60 * 1024)} for i in range(4)}
for i, (n, d) in enumerate(big.items()):
    put(sp(n), d, age=1000 - i)             # blob0 oldest
put(sp("huge.json"), {"x": "h" * (130 * 1024)}, age=500)
with open(sp("broken.json"), "w") as f:
    f.write('{"not json')
os.utime(sp("broken.json"), (time.time() - 500,) * 2)
link._bm = None
n0 = len(LOG.buf)
bm = report()
sent = list(bm["files"])
assert sent[0] == "soloist/order-0123456789ab.json", sent   # the oldest
assert [n for n in sent if "blob" in n] == [
    "state/blob0.json", "state/blob1.json", "state/blob2.json"], sent
assert "state/blob3.json" not in sent, "over 192 KB: the newest waits"
assert len(json.dumps(bm, separators=(",", ":"))) <= 192 * 1024
assert bm["full"] is False, "the files do not fit at once: no full sweep"
assert "no full sweep" in "".join(LOG.buf[n0:])
bm = report()
assert "state/blob3.json" in bm["files"], "the rest next report"
assert "state/huge.json" not in bm["files"] and "state/broken.json" not in bm["files"]
said = "".join(LOG.buf[n0:])
assert "state/huge.json not sent (over 131072 bytes)" in said, said
assert "state/broken.json not sent (not JSON)" in said, said
n0 = len(LOG.buf)
assert report() is None, "skipped files are not retried until they change"
assert "huge.json" not in "".join(LOG.buf[n0:]), "logged once"
for n in list(big) + ["huge.json", "broken.json"]:
    os.remove(sp(n))
report()
# the server refuses one: not resent until it changes
put(sp("refused.json"), {"r": 1}, age=100)
ANSWER["refuse"] = ("state/refused.json",)
n0 = len(LOG.buf)
assert "state/refused.json" in report()["files"]
assert "state/refused.json not sent (the server refused it)" in "".join(LOG.buf[n0:])
assert report() is None
ANSWER["refuse"] = ()
put(sp("refused.json"), {"r": 2}, age=100)
assert "state/refused.json" in report()["files"], "changed: sent again"
# a server before phase 5: no bookmarks_ack -> none sent any more
ANSWER["mode"] = "old"
put(sp("old.json"), {"o": 1}, age=100)
assert report() is not None
assert link._bm_server is False and report() is None
assert link._bm_due(time.monotonic()) is False
link._close()                               # a new connection asks again
assert link._bm_server is True
ANSWER["mode"] = "ack"
assert "state/old.json" in report()["files"]
print("5. 192 KB cap oldest first, skips logged once, refusals, old server OK")

# 6 -------------------------------------------------------------------------
with open(serverlink.BM_FILE, "w") as f:
    f.write("garbage")
link._bm = None
bm = report()
assert bm["full"] is True and set(bm["files"]) == set(
    serverlink.bookmark_files()), "a lost ack map: everything, full"
cfg = serverlink.read_config()
serverlink.write_config(dict(cfg, box_id="0123456789abcdef"))
bm = report()
assert bm["full"] is True, "another box id (a new link): full again"
serverlink.write_config(cfg)
link._bm = None
report()
print("6. a reset ack map or a new link: full again OK")

# 7 -------------------------------------------------------------------------
put(sp("snipp-snapp-snute.json"), {"pos": 999, "mine": True})   # the box's own
os.remove(os.path.join(STORE, "order-0123456789ab.json"))
before = open(sp("snipp-snapp-snute.json")).read()
ANSWER["bookmarks"] = {"files": dict(GOT["files"], **{
    "state/../evil.json": {"x": 1}, "state/now-playing.json": {"x": 1},
    "state/scalar.json": "not an object", "soloist/../../etc.json": {"x": 1}})}
serverlink.write_config(dict(cfg, restore_bookmarks=True))
n0 = len(LOG.buf)
link.restore_bookmarks(serverlink.read_config())
assert open(sp("snipp-snapp-snute.json")).read() == before, "never overwritten"
got = json.load(open(os.path.join(STORE, "order-0123456789ab.json")))
assert got == GOT["files"]["soloist/order-0123456789ab.json"], got
assert not os.path.exists(os.path.join(STATE, "..", "evil.json"))
assert json.load(open(sp("now-playing.json"))) == {"skip": True}
assert not os.path.exists(sp("scalar.json"))
said = "".join(LOG.buf[n0:])
for bad in ("state/../evil.json", "state/now-playing.json",
            "soloist/../../etc.json"):
    assert f"{bad!r} from the server skipped (bad name)" in said, (bad, said)
assert "'state/scalar.json' from the server skipped (not JSON)" in said, said
assert "1 written, 1 kept (already here), 4 skipped" in said, said
assert "restore_bookmarks" not in serverlink.read_config()
assert not [n for n in os.listdir(STORE) if n.endswith(".tmp")]
bm = report()
assert bm["full"] is True, "the report after a restore is full"
assert "soloist/order-0123456789ab.json" in bm["files"]
print("7. restore writes missing files only, skips bad ones by name OK")

# 8 -------------------------------------------------------------------------
text = "".join(LOG.buf)
assert MARK not in text and "fake-key-A" not in text
assert "example.com/ep12" not in text
print("8. no bookmark contents (nor the key) in the log OK")

# 9 -------------------------------------------------------------------------
# restic on a linked box: the scheduled backup is off unless turned on
with open(backup.BACKUP_CONF, "w") as f:
    json.dump({"repo": "rclone:r:vibb-backup"}, f)
with open(backup.RESTIC_PASS_FILE, "w") as f:
    f.write("FAKE-restic-pass")
RAN = []
real_now, backup.backup_now = backup.backup_now, lambda **k: RAN.append(k)
assert backup.configured() and backup.linked()
st = backup.status()
assert st["linked"] is True and st["scheduled"] is False, st
out = io.StringIO()
real_out, sys.stdout = sys.stdout, out
try:
    assert backup.main() == 0
finally:
    sys.stdout = real_out
assert RAN == [], "no scheduled backup on a linked box"
assert "the scheduled backup is off (linked to a vibb server" in out.getvalue()
backup.set_scheduled(True)                    # still possible to turn on
assert backup.scheduled() is True
backup.set_scheduled(False)
os.rename(serverlink.SERVER_FILE, serverlink.SERVER_FILE + ".x")
assert backup.scheduled() is False, "the owner's choice stands"
with open(backup.BACKUP_CONF, "w") as f:
    json.dump({"repo": "rclone:r:vibb-backup"}, f)
assert backup.scheduled() is True, "a box on its own: on by default"
os.rename(serverlink.SERVER_FILE + ".x", serverlink.SERVER_FILE)
backup.backup_now = real_now
os.remove(backup.BACKUP_CONF)
os.remove(backup.RESTIC_PASS_FILE)
print("9. restic on a linked box: scheduled backup off by default OK")


# --- B: the real server ---------------------------------------------------------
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
           VIBB_PWA_BIND=f"127.0.0.1:{PWA_P}", VIBB_WAIT_S="2",
           VIBB_PWA_URL="https://phone.test", VIBB_PWA_HOSTS="phone.test",
           VIBB_PUBLIC_URL=f"http://127.0.0.1:{SYNC_P}",
           VIBB_PROFILE_SYNC_S="3600", VIBB_LISTER="0", VIBB_COVERFILL="0",
           PYTHONPATH=os.path.join(REPO, "pi"))
proc = subprocess.Popen([sys.executable, os.path.join(REPO, "server",
                                                      "vibbserver.py")],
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


def pair(name, host, replaces=None):
    from vibb import token
    secret = token.generate()
    r = serverlink.start_pairing(URL, secret, name, host)
    req = {"pair_id": r["pair_id"], "s": secret}
    if replaces:
        req["replaces"] = replaces
    assert pwa("POST", "/link", req)[0] == 200
    t0 = time.time()
    while not serverlink.linked() and time.time() - t0 < 10:
        time.sleep(0.05)
    return serverlink.read_config()


def new_link():
    lk = serverlink.Link(lambda lib: lib, lambda: True, lambda: {"name": "x"},
                         busy=lambda: False, playing=lambda: False)
    serverlink.LINK = lk
    return lk


try:
    for _ in range(100):
        try:
            if http(SYNC_P, "GET", "/api/box/v1/healthz")[0] == 200:
                break
        except OSError:
            time.sleep(0.1)
    else:
        raise AssertionError("no server:\n" + open(SRV_LOG).read())

    os.remove(serverlink.SERVER_FILE)
    serverlink.LINK = None
    old_cfg = pair("Stua", "stua.local")
    BOX = old_cfg["box_id"]
    assert "restore_bookmarks" not in old_cfg
    lk = new_link()
    for _ in range(2):
        assert lk.cycle() == "ok", lk.state
    want = {n: json.load(open(p))
            for n, p in serverlink.bookmark_files().items()}
    assert want and len(want) >= 3, want
    b = [x for x in pwa("GET", "/boxes")[1]["boxes"] if x["id"] == BOX][0]
    assert b["bookmarks"]["count"] == len(want), (b, want.keys())
    print("B1. a linked box's bookmark files reach the server OK")

    # the SD card dies: a fresh box with nothing on it
    shutil.rmtree(STATE)
    shutil.rmtree(os.environ["VIBB_SOLOIST_DATA"])
    os.makedirs(STATE)
    os.makedirs(os.environ["VIBB_SOLOIST_DATA"])
    os.remove(serverlink.SERVER_FILE)
    serverlink.LINK = None
    new_cfg = pair("vibb", "vibb.local", replaces=BOX)
    assert new_cfg["box_id"] == BOX and new_cfg["key"] != old_cfg["key"]
    assert new_cfg.get("restore_bookmarks") is True, new_cfg
    lk = new_link()
    SENT_B = []
    real_req = lk._req

    def keep(method, path, body=None, *a, **kw):
        SENT_B.append((method, path, body))
        return real_req(method, path, body, *a, **kw)

    lk._req = keep
    assert lk.cycle() == "ok", lk.state
    paths = [p for _m, p, _b in SENT_B]
    assert "import" in paths and "bookmarks" in paths, paths
    assert paths.index("bookmarks") < paths.index("state"), paths
    got = {n: json.load(open(p))
           for n, p in serverlink.bookmark_files().items()}
    assert got == want, "the same places on the new box"
    assert serverlink.read_config().get("imported") is True
    assert "restore_bookmarks" not in serverlink.read_config()
    first = [b for m, p, b in SENT_B if p == "state"][0]["bookmarks"]
    assert first["full"] is True, first
    b = [x for x in pwa("GET", "/boxes")[1]["boxes"] if x["id"] == BOX][0]
    assert b["name"] == "Stua" and b["host"] == "vibb.local", b
    assert b["bookmarks"]["count"] == len(want)
    print("B2. replace: the new box gets the old one's files, import 409 OK")

    # the old card, booted after: 401 -> standalone, and it says so
    serverlink.write_config(old_cfg)
    old = new_link()
    n0 = len(LOG.buf)
    assert old.cycle() == "revoked", old.state
    assert not serverlink.linked()
    assert os.path.exists(serverlink.SERVER_FILE + ".revoked")
    assert "the server does not know this box any more — standalone" in \
        "".join(LOG.buf[n0:])
    print("B3. the old card gets 401, goes standalone and says so OK")

    srv = open(SRV_LOG).read()
    text = "".join(LOG.buf) + srv
    for s in (old_cfg["key"], new_cfg["key"], MARK):
        assert s not in text, "a key or bookmark contents reached a log"
    assert "Bearer" not in text
finally:
    proc.terminate()
    proc.wait(10)

print("serverlink_bookmarks: OK")
