#!/usr/bin/env python3
"""The Soloist key from the server app, the box's half (owner 2026-12-08).

A. against the contract files (the link's own requests faked):
   the wait sends k=<version handled> and reads soloist_key_version; a
   Soloist box fetches soloist_key_item.json's key and hands it to the
   configure hook once; the version and the result are kept in
   server-link.json and reported ({version, result}, never the key); a
   box with another engine records "skipped" and never asks for the key;
   while Spotify plays nothing is fetched; a removal takes off a key that
   came from the server, but leaves the box's own ("own"); a key set on
   the box after a delivery makes it the box's own; a link without the
   hook sends no k.
B. end to end against the REAL server with the daemon's own
   POST /soloist/configure code (VIBB_GO_UNIT=vibb-soloistd, the engine
   restart faked):
   1. set in the app -> soloist.env 0600 with the key, the engine
      restarted (--no-block), the report says applied, the app shows the
      box done;
   2. a new key while Spotify plays waits, then goes in;
   3. removed in the app -> the file is gone, "removed";
   4. a key set on the box itself, then a removal in the app: the box
      keeps its own;
   5. the box's route answers as before (409/400 shapes unchanged);
   6. the key is in no log line (box or server), no report, no answer to
      the app."""
import io
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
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
os.environ["VIBB_SOLOIST_ENV"] = os.path.join(ETC, "soloist.env")
os.environ["VIBB_GO_UNIT"] = "vibb-soloistd"
os.environ["VIBB_PAIR_POLL_S"] = "0.1"
os.environ["VIBB_LINK_WAIT_S"] = "2"
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "pi"))

from contract_server_files import load, same_shape  # noqa: E402

ITEM, CARD = load("soloist_key_item.json"), load("soloist_key.json")
REP = load("state_report.json")
K1 = ITEM["api_key"]
K2, K3 = "FAKE-soloist-box-key-two", "FAKE-soloist-box-own-key"
ENV = os.environ["VIBB_SOLOIST_ENV"]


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
import daemon  # noqa: E402
from vibb import serverlink, token  # noqa: E402

RUNS = []
daemon.subprocess.run = lambda args, **k: (RUNS.append(list(args)) if args[:1] == ["systemctl"] else None)
daemon._engine_state = lambda: "ok"

# --- A: the contract files ---------------------------------------------------
sent, configured = [], []
ANSWER = {"wait": {"version": "v1", "soloist_key_version": ITEM["version"]},
          "item": ITEM}


def fake_req(method, path, body=None, headers=None, ok=(200,),
             ctype="application/json", timeout=None):
    sent.append((method, path))
    if path.startswith("wait"):
        return 200, {}, json.dumps(ANSWER["wait"]).encode()
    if method == "GET" and path == "soloist/key":
        return 200, {}, json.dumps(ANSWER["item"]).encode()
    return 404, {}, b"{}"


HOOK = {"engine": True, "busy": False, "has": False}


def configure(key):
    configured.append(key)
    HOOK["has"] = bool(key)
    return 202


def link_a(**kw):
    la = serverlink.Link(
        lambda lib: lib, lambda: True, lambda: {}, busy=lambda: False,
        engine_busy=lambda: HOOK["busy"],
        soloist_engine=lambda: HOOK["engine"], soloist_configure=configure,
        soloist_has_key=lambda: HOOK["has"], **kw)
    la._req = fake_req
    return la


la = link_a()
la.wait()
assert sent[-1][1].endswith("&k="), sent[-1]
HOOK["busy"] = True
assert la.sync_soloist_key() is None and ("GET", "soloist/key") not in sent
HOOK["busy"] = False
assert la.sync_soloist_key() == "applied" and configured == [K1]
assert la.sync_soloist_key() is None and configured == [K1], "once"
st = serverlink._read_link_state()["soloist_key"]
assert st == {"version": ITEM["version"], "result": "applied"}, st
rep = la.build_state()
same_shape(REP["soloist_key"], rep["soloist_key"], "the report's soloist_key")
assert K1 not in json.dumps(rep)
la.wait()
assert sent[-1][1].endswith("&k=" + ITEM["version"]), sent[-1]
# a removal takes off the server's key
ANSWER["wait"]["soloist_key_version"] = "00000000000000r1"
ANSWER["item"] = {"version": "00000000000000r1", "api_key": None}
la.wait()
assert la.sync_soloist_key() == "removed" and configured == [K1, ""]
# the box's own key: a removal leaves it
ANSWER["wait"]["soloist_key_version"] = "00000000000000s2"
ANSWER["item"] = {"version": "00000000000000s2", "api_key": K2}
la.wait()
assert la.sync_soloist_key() == "applied" and configured[-1] == K2
configure(K3)                                # on the box's own page
la.note_soloist_key_local()
assert la.build_state()["soloist_key"]["result"] == "own"
ANSWER["wait"]["soloist_key_version"] = "00000000000000r3"
ANSWER["item"] = {"version": "00000000000000r3", "api_key": None}
la.wait()
n = len(configured)
assert la.sync_soloist_key() == "own" and len(configured) == n
assert HOOK["has"], "the box's own key stays"
# another engine: skipped, never fetched
HOOK["engine"] = False
ANSWER["wait"]["soloist_key_version"] = "00000000000000g4"
sent.clear()
la.wait()
assert la.sync_soloist_key() == "skipped"
assert ("GET", "soloist/key") not in sent and len(configured) == n
assert la.build_state()["soloist_key"] == {"version": "00000000000000g4",
                                           "result": "skipped"}
HOOK["engine"] = True
lb = serverlink.Link(lambda lib: lib, lambda: True, lambda: {})
lb._req = fake_req
lb.wait()
assert "&k=" not in sent[-1][1] and lb.sync_soloist_key() is None
said = "".join(LOG.buf)
for k in (K1, K2, K3):
    assert k not in said, "a key in the box's log"
print("A. the files: k carried, fetched once, applied/removed/own/skipped, "
      "held while playing OK")

os.remove(serverlink.LINK_STATE_FILE)


# --- B: the real server -------------------------------------------------------
def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


SYNC_P, PWA_P = free_port(), free_port()
SRV_LOG = os.path.join(TMP, "server.log")
SRV_DATA = os.path.join(TMP, "server-data")
env = {k: v for k, v in os.environ.items()
       if not k.lower().endswith("_proxy") and not k.startswith("VIBB_")}
env.update(VIBB_SERVER_DATA=SRV_DATA, VIBB_SYNC_BIND=f"127.0.0.1:{SYNC_P}",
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
ANSWERS = []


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
            raw = r.read()
            ANSWERS.append(raw.decode())
            return r.status, json.loads(raw or b"null")
    except urllib.error.HTTPError as e:
        raw = e.read()
        ANSWERS.append(raw.decode())
        return e.code, json.loads(raw or b"null")


def pwa(method, path, body=None):
    return http(PWA_P, method, path, body, host="phone.test")


def env_key():
    try:
        return open(ENV).read()
    except FileNotFoundError:
        return None


try:
    for _ in range(100):
        try:
            if http(SYNC_P, "GET", "/api/box/v1/healthz")[0] == 200:
                break
        except OSError:
            time.sleep(0.1)
    else:
        raise AssertionError("no server:\n" + open(SRV_LOG).read())

    secret = token.generate()
    r = serverlink.start_pairing(URL, secret, "Stua", "stua.local")
    assert pwa("POST", "/link", {"pair_id": r["pair_id"], "s": secret})[0] == 200
    t0 = time.time()
    while not serverlink.linked() and time.time() - t0 < 10:
        time.sleep(0.05)
    BOX = serverlink.read_config()["box_id"]
    BUSY = {"on": False}
    link = serverlink.Link(
        daemon.apply_library, lambda: True, daemon._server_report,
        busy=lambda: False, engine_busy=lambda: BUSY["on"],
        soloist_engine=lambda: daemon.paths.GO_UNIT == "vibb-soloistd",
        soloist_configure=daemon._server_soloist_configure,
        soloist_has_key=daemon._soloist_has_key)
    serverlink.LINK = link
    real_req, SENT = link._req, []

    def keep_req(method, path, body=None, *a, **kw):
        SENT.append(json.dumps(body))
        return real_req(method, path, body, *a, **kw)

    link._req = keep_req

    def settle(n=3):
        for _ in range(n):
            assert link.cycle() == "ok", link.state

    def row():
        return {b["id"]: b for b in pwa("GET", "/soloist/key")[1]["boxes"]}[BOX]

    settle(2)
    assert row()["waiting"] is False and row()["key"] is None

    # 1 ----------------------------------------------------------------------
    st, c = pwa("POST", "/soloist/key", CARD["request"])
    assert st == 200 and c["set"] is True, (st, c)
    assert row()["waiting"] is True
    RUNS.clear()
    settle(2)
    assert env_key() == f"SOLOIST_API_KEY={K1}\n" or \
        env_key().strip() == f"SOLOIST_API_KEY={K1}", env_key()
    assert stat.S_IMODE(os.stat(ENV).st_mode) == 0o600
    assert RUNS == [["systemctl", "--no-block", "restart", "vibb-soloistd"]], RUNS
    r = row()
    assert r["waiting"] is False and r["key"]["result"] == "applied", r
    assert r["engine"] == "soloist" and r["soloist"] == "ok"
    print("1. set in the app: soloist.env 0600, engine restarted, applied OK")

    # 2 ----------------------------------------------------------------------
    BUSY["on"] = True
    assert pwa("POST", "/soloist/key", {"api_key": K2})[0] == 200
    RUNS.clear()
    settle(2)
    assert K1 in env_key() and not RUNS, "no restart while Spotify plays"
    assert row()["waiting"] is True
    BUSY["on"] = False
    settle(2)
    assert K2 in env_key() and len(RUNS) == 1 and row()["waiting"] is False
    print("2. a new key waits while Spotify plays, then goes in OK")

    # 3 ----------------------------------------------------------------------
    assert pwa("POST", "/soloist/key", {"api_key": ""})[1]["set"] is False
    settle(2)
    assert env_key() is None and row()["key"]["result"] == "removed"
    print("3. removed in the app: the key file is gone OK")

    # 4 ----------------------------------------------------------------------
    assert pwa("POST", "/soloist/key", {"api_key": K1})[0] == 200
    settle(2)
    assert K1 in env_key()
    code, _ = daemon._soloist_configure(K3)       # the box's own page
    serverlink.LINK = link
    serverlink.note_soloist_key_local()
    assert code == 202 and K3 in env_key()
    settle(1)
    assert row()["key"]["result"] == "own"
    assert pwa("POST", "/soloist/key", {"api_key": ""})[0] == 200
    settle(2)
    assert K3 in env_key(), "a removal in the app leaves the box's own key"
    assert row()["key"]["result"] == "own" and row()["waiting"] is False
    print("4. the box's own key stays when the app removes its key OK")

    # 5 ----------------------------------------------------------------------
    assert daemon._soloist_configure("FAKE bad") == (400, {"error": "bad-key-shape"})
    assert daemon._soloist_configure(None)[0] == 400
    daemon.paths.GO_UNIT = "go-librespot"
    assert daemon._soloist_configure(K1)[0] == 409
    daemon.paths.GO_UNIT = "vibb-soloistd"
    print("5. the shared configure code answers as the route did OK")

    # 6 ----------------------------------------------------------------------
    sys.stdout = LOG.real
    proc.terminate()
    proc.wait(10)
    for name, text in (("box log", "".join(LOG.buf)),
                       ("server log", open(SRV_LOG).read()),
                       ("what the box sent", "".join(SENT)),
                       ("the app's answers", "".join(ANSWERS))):
        for k in (K1, K2, K3):
            assert k not in text, f"a key in {name}"
    print("6. no key in either log, a report or an answer to the app OK")
finally:
    sys.stdout = LOG.real
    if proc.poll() is None:
        proc.terminate()
        proc.wait(10)

print("\nSERVERLINK SOLOIST KEY OK")
