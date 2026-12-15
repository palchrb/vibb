#!/usr/bin/env python3
"""Phase 4a: the command channel, the box's half (pi/vibb/remote.py and
pi/vibb/serverlink.py, docs/PLAN-server-phase4.md "Box side").

A. the executor (fake clock, no threads):
   an unknown op is 404, args that are not an object 400; a raw target is
   refused (daemon.REMOTE_OPS, 403 target-not-allowed); an id seen among
   the last 64 is ignored; a command whose ttl ran out is 410 expired;
   an `a2dp_guard` op is 409 busy-audio while audio plays over Bluetooth
   (its handler never runs); one `long` op at a time (the next 409 busy);
   a handler's exception is a 500 as the HTTP route's;
   touch_activity for `activity` ops only - every player.* in
   daemon.REMOTE_OPS, not sonos.list; never for the lease or a push.
B. the pushes (fake clock, fake side connection):
   nothing without a lease (no request, no timer); a lease pushes at once,
   then on a change a parent sees, on a position jump > 3 s, else every
   15 s; `watch: 0` stops it; results go out with a status even without a
   lease; a failed push drops it, logs once a minute and raises nothing;
   the side connection closes 60 s after both are over; reset() clears.
C. the link (its requests faked, live_request.json / wait_answer_phase4.json):
   the wait says c=1 only with ops; its cmds reach the executor and its
   watch the lease; no watch = the lease ends;
   a wait stays held while BUSY with covers owed: cover PUTs that meet
   BUSY are owed (no PUT, no stall), and sent with the next report once
   the radio is free; section pictures likewise (fetched later); the
   hourly field-log line.
D. end to end against the REAL server (its own process): a tap in the
   server app reaches the box's held wait, runs, and its answer comes
   back; GET /boxes/<id>/live starts the lease and the box's pushed
   status shows up; the args never reach either log.
Not covered: a real proxy, a real box (latency, packets, battery)."""
import hashlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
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
os.environ["VIBB_PAIR_POLL_S"] = "0.1"
os.environ["VIBB_LINK_WAIT_S"] = "3"
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "pi"))

from contract_server_files import load, same_shape  # noqa: E402

WAIT4, LIVE = load("wait_answer_phase4.json"), load("live_request.json")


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
from vibb import remote, serverlink, token  # noqa: E402

CLOCK = [1000.0]
TOUCHED = []
A2DP = [False]
CALLED = []


def fake(code=200, body=None):
    def h(args):
        CALLED.append(args)
        return code, body if body is not None else {"ok": True}
    return h


def boom(args):
    raise RuntimeError("kaput")


GATE = threading.Event()


def long_op(args):
    GATE.wait(5)
    return 200, {"done": True}


OPS = {"player.next": (fake(), "quick", True, False),
       "sonos.list": (fake(body={"players": []}), "quick", False, False),
       "bt.scan": (fake(), "quick", False, True),
       "x.long": (long_op, "long", False, False),
       "x.boom": (boom, "quick", True, False),
       "player.play": daemon.REMOTE_OPS["player.play"]}


class FakeConn:
    posts = []
    fail = [False]
    watch = [30]
    closed = [0]

    def __init__(self, url, timeout, auth=None):
        assert timeout == remote.SIDE_TIMEOUT_S
        self.auth = auth

    def request(self, method, path, body=None, headers=None):
        assert (method, path) == ("POST", "live")
        if FakeConn.fail[0]:
            raise ConnectionResetError()
        FakeConn.posts.append(json.loads(json.dumps(body)))
        return 200, {}, json.dumps({"watch": FakeConn.watch[0]}).encode()

    def close(self):
        FakeConn.closed[0] += 1


def mk(**kw):
    return remote.Remote(OPS, lambda: dict(STATUS), lambda: A2DP[0],
                         touch=lambda: TOUCHED.append(CLOCK[0]),
                         conn=FakeConn, clock=lambda: CLOCK[0],
                         threads=False, **kw)


def cmd(cid, op, args=None, ttl=9000):
    return {"id": cid, "op": op, "args": args if args is not None else {},
            "ttl_ms": ttl}


# --- A: the executor -------------------------------------------------------------
STATUS = {"title": "Hørespill", "playing": True, "position": 10.0,
          "volume": 40, "target": "https://x.example/feed"}
r = mk()
assert r.submit([cmd("a1", "player.next"), cmd("a2", "nope"),
                 cmd("a3", "player.next", args=[1]),
                 cmd("a4", "player.play", {"target": "https://evil.example/x"}),
                 cmd("a1", "player.next"),            # seen: ignored
                 {"id": "bad id!", "op": "player.next"}, "junk"]) == 4
assert r.run_pending() == 4
res = {x["id"]: (x["code"], x["body"]) for x in r.results}
assert res == {"a1": (200, {"ok": True}), "a2": (404, {"error": "unknown op"}),
               "a3": (400, {"error": "args must be an object"}),
               "a4": (403, {"error": "target-not-allowed"})}, res
assert len(CALLED) == 1 and TOUCHED == [CLOCK[0]], (CALLED, TOUCHED)
assert all(set(x["box_ms"]) == {"queue", "exec"} for x in r.results)
same_shape(LIVE["request"]["results"][0], r.results[0], "a result",
           opaque={"body"})
r.results = []
for i in range(70):
    r.seen.append(f"z{i}")
r.submit([cmd("a1", "player.next")])          # fell out of the last 64
assert r.run_pending() == 1
# expired
r.submit([cmd("e1", "player.next", ttl=100)])
CLOCK[0] += 0.2
r.run_pending()
assert r.results[-1]["code"] == 410 and r.results[-1]["body"] == {"error": "expired"}
r.submit([cmd("e2", "player.next", ttl=0)])
r.run_pending()
assert r.results[-1]["code"] == 410
# the A2DP guard
A2DP[0] = True
n = len(CALLED)
r.submit([cmd("g1", "bt.scan")])
r.run_pending()
assert r.results[-1]["body"] == {"error": "busy-audio"} and len(CALLED) == n
A2DP[0] = False
r.submit([cmd("g2", "bt.scan")])
r.run_pending()
assert r.results[-1]["code"] == 200 and len(CALLED) == n + 1
# one long op at a time
r.submit([cmd("l1", "x.long"), cmd("l2", "x.long")])
r.run_pending()
assert r.results[-1]["id"] == "l2" and r.results[-1]["body"] == {"error": "busy"}
GATE.set()
r.job.join(5)
assert [x for x in r.results if x["id"] == "l1"][0]["body"] == {"done": True}
# an exception: 500 with its text, as the HTTP route; the log has no args
r.submit([cmd("b1", "x.boom", {"note": "ARG-SECRET-1"})])
r.run_pending()
assert r.results[-1]["code"] == 500 and r.results[-1]["body"] == {"error": "kaput"}
# activity: the touches were the player op and x.boom (activity set),
# never sonos.list / bt.scan / x.long
TOUCHED.clear()
r.submit([cmd("t1", "sonos.list"), cmd("t2", "bt.scan"), cmd("t3", "player.next")])
r.run_pending()
assert len(TOUCHED) == 1
for op, (_h, kind, act, guard) in daemon.REMOTE_OPS.items():
    assert act == op.startswith("player."), op
    assert kind == "quick" and guard is False, op
assert set(daemon.REMOTE_OPS) == {
    "player.play", "player.playpause", "player.next", "player.prev",
    "player.pause", "player.resume", "player.stop", "player.shuffle",
    "player.volume", "player.seek", "player.output", "sonos.list"}
# the server's op names, read from its source (importing it would point
# this process's vibb.* at the server's data dir)
SRV = open(os.path.join(REPO, "server", "remote.py"), encoding="utf-8").read()
SRV = SRV[SRV.index("OPS = frozenset"):SRV.index("})", SRV.index("OPS = frozenset"))]
assert set(daemon.REMOTE_OPS) == set(re.findall(r'"([a-z]+\.[a-z]+)"', SRV)), \
    "the server relays exactly the ops the box runs"
print("A. executor: 404/400/403 raw target, dedup, expired, busy-audio, "
      "one long op, 500, touch only for player.* OK")


# --- B: the pushes --------------------------------------------------------------
P = FakeConn.posts
r = mk()
r.bind("https://sync.test", "Bearer box.KEY")
assert r.push_step() is None and P == [], "no lease, no result: nothing, no timer"
assert r.lease(30) is True
assert r.push_step() == remote.SAMPLE_S and len(P) == 1, "pushed at once"
same_shape(LIVE["request"], P[0], "live request", opaque={"status"})
assert P[0]["status"]["title"] == "Hørespill" and P[0]["results"] == []
CLOCK[0] += 1
STATUS["position"] = 11.0                  # plays on: no push
r.push_step()
assert len(P) == 1
CLOCK[0] += 1
STATUS["position"] = 40.0                  # a seek: a jump
r.push_step()
assert len(P) == 2
CLOCK[0] += 1
STATUS["position"] = 41.0
STATUS["volume"] = 55                      # a change a parent sees
r.push_step()
assert len(P) == 3 and P[-1]["status"]["volume"] == 55
STATUS["playing"] = False
CLOCK[0] += 1
r.push_step()
assert len(P) == 4
for _ in range(14):
    CLOCK[0] += 1
    r.push_step()
assert len(P) == 4, "a paused, unchanged status waits for the heartbeat"
CLOCK[0] += 1.1
r.push_step()
assert len(P) == 5, "the 15 s heartbeat"
assert [p["seq"] for p in P] == [1, 2, 3, 4, 5]
FakeConn.watch[0] = 0                      # the lease ended on the server
CLOCK[0] += 15
assert r.push_step() == remote.CLOSE_AFTER_S
assert len(P) == 6 and not r.watching()
CLOCK[0] += 30
assert 29 < r.push_step() < 31
closed = FakeConn.closed[0]
CLOCK[0] += 31
assert r.push_step() is None and FakeConn.closed[0] == closed + 1, \
    "the side connection closes 60 s after"
# a result without a lease: posted with a status, then quiet again
r.submit([cmd("r1", "player.next")])
r.run_pending()
r.push_step()
assert len(P) == 7 and P[-1]["results"][0]["id"] == "r1" and P[-1]["status"]
# a failed push: dropped, one log line a minute, nothing raised
FakeConn.fail[0] = True
before = "".join(LOG.buf).count("push failed")
for i in range(3):
    r.submit([cmd(f"f{i}", "player.next")])
    r.run_pending()
    r.push_step()
    CLOCK[0] += 5
assert "".join(LOG.buf).count("push failed") == before + 1
assert r.results == [], "dropped, not kept"
FakeConn.fail[0] = False
# reset: nothing waits, no lease, the connection goes
FakeConn.watch[0] = 30
r.lease(30)
r.submit([cmd("q1", "player.next")])
r.reset()
assert not r.watching() and not r.queue and r.push_step() is None
print("B. pushes: only under a lease, on change / jump / 15 s heartbeat, "
      "watch 0 stops, results anyway, failures dropped, closes after 60 s OK")


# --- C: the link ----------------------------------------------------------------
sent = []
NEED = []
BUSY = [False]
ANSWER = [dict(WAIT4)]


def fake_req(method, path, body=None, headers=None, ok=(200,),
             ctype="application/json", timeout=None):
    sent.append((method, path.split("?")[0], path))
    if path.startswith("wait"):
        return 200, {}, json.dumps(ANSWER[0]).encode()
    if path == "library":
        return 304, {}, b""
    if path == "state":
        return 200, {}, json.dumps({"need": NEED}).encode()
    if method == "PUT" and path.startswith("covers/"):
        return 204, {}, b""
    return 404, {}, b"{}"


lk = serverlink.Link(lambda lib: lib, lambda: True, lambda: {},
                     busy=lambda: BUSY[0], ops=OPS,
                     live_status=lambda: dict(STATUS))
lk.remote.threads = False
lk.remote.clock = lambda: CLOCK[0]
lk.remote.touch = lambda: TOUCHED.append(CLOCK[0])
lk._req = fake_req
lk.version = WAIT4["version"]
ANSWER[0] = dict(WAIT4)
lk.wait()
assert sent[-1][2].endswith("&c=1"), sent[-1]
assert [c[0]["id"] for c in lk.remote.queue] == [WAIT4["cmds"][0]["id"]]
assert lk.remote.watching()
ANSWER[0] = {k: v for k, v in WAIT4.items() if k not in ("cmds", "watch")}
lk.wait()
assert not lk.remote.watching(), "no watch in the answer: nobody watches"
plain = serverlink.Link(lambda lib: lib, lambda: True, lambda: {})
plain._req = fake_req
plain.wait()
assert "c=1" not in sent[-1][2] and plain.remote is None
# off-network or in hotspot: the lease ends (no push into nowhere)
os.makedirs(os.path.dirname(serverlink.SERVER_FILE), exist_ok=True)
serverlink.write_config({"url": "http://127.0.0.1:9", "box_id": "bx",
                         "key": "KEY-SECRET-1", "imported": True})
lk.remote.lease(30)
lk.net_ok = lambda: False
lk.kick()                                  # no 15 s sleep in the test
assert lk.cycle() == "offline" and not lk.remote.watching()
lk.net_ok = lambda: True
# covers owed while BUSY: no PUT, no stall; sent once the radio is free
ANSWER[0] = {"version": WAIT4["version"]}
cov = os.path.join(TMP, "cover.jpg")
with open(cov, "wb") as f:
    f.write(b"\xff\xd8\xff" + b"x" * 100)
sha = hashlib.sha256(open(cov, "rb").read()).hexdigest()
NEED[:] = [sha]
lk.build_state = lambda: (setattr(lk, "_cover_paths", {sha: cov}) or {"x": 1})
BUSY[0] = True
sent.clear()
lk._fresh = False
lk._force_state = True
os.makedirs(os.path.dirname(serverlink.SERVER_FILE), exist_ok=True)
serverlink.write_config({"url": "http://127.0.0.1:9", "box_id": "bx",
                         "key": "KEY-SECRET-1", "imported": True})
lk._conn_for = lambda cfg: None
t0 = time.monotonic()
assert lk.cycle() == "ok"
assert time.monotonic() - t0 < 1, "the loop waited for the radio"
assert ("POST", "state") in [s[:2] for s in sent]
assert not any(s[0] == "PUT" for s in sent) and lk._covers_owed
sent.clear()
assert lk.cycle() == "ok" and [s[1] for s in sent] == ["wait"], \
    "still busy: the next turn is the wait again, no report, no PUT"
BUSY[0] = False
sent.clear()
assert lk.cycle() == "ok"
assert [s[:2] for s in sent] == [("GET", "wait"), ("POST", "state"),
                                 ("PUT", f"covers/{sha}")], sent
assert not lk._covers_owed
# the hourly line
lk._hour["at"] -= serverlink.HOUR_S + 1
lk.wait()
assert "server link: last hour " in "".join(LOG.buf)
assert "failures" in "".join(LOG.buf) and "new connections" in "".join(LOG.buf)
os.remove(serverlink.SERVER_FILE)
print("C. the link: c=1 with ops, cmds and watch handed over; covers owed "
      "while BUSY without a stall, sent when free; the hourly line OK")


# --- D: the real server ------------------------------------------------------------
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
           VIBB_PWA_BIND=f"127.0.0.1:{PWA_P}", VIBB_WAIT_S="3",
           VIBB_PWA_URL="https://phone.test", VIBB_PWA_HOSTS="phone.test",
           VIBB_PUBLIC_URL=f"http://127.0.0.1:{SYNC_P}",
           VIBB_PROFILE_SYNC_S="3600", VIBB_LISTER="0", VIBB_COVERFILL="0",
           VIBB_REMOTE_TIMEOUT_S="5", PYTHONPATH=os.path.join(REPO, "pi"))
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
        with opener.open(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def pwa(method, path, body=None):
    return http(PWA_P, method, path, body if body is not None or method == "GET"
                else {}, host="phone.test")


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
    rr = serverlink.start_pairing(URL, secret, "Stua", "stua.local")
    assert pwa("POST", "/link", {"pair_id": rr["pair_id"], "s": secret})[0] == 200
    t0 = time.time()
    while not serverlink.linked() and time.time() - t0 < 10:
        time.sleep(0.05)
    BOX = serverlink.read_config()["box_id"]
    ran = []

    def vol(args):
        ran.append(args)
        return 200, {"routed": "mpv", "volume": args.get("volume")}

    E2E_OPS = {"player.volume": (vol, "quick", True, False),
               "player.next": (fake(), "quick", True, False)}
    STATUS.update(title="Hørespill", playing=True, volume=40, position=5.0)
    TOUCHED.clear()
    BUSY_D = [False]          # the first link's import waits for a quiet radio
    link = serverlink.Link(daemon.apply_library, lambda: True, lambda: {},
                           busy=lambda: BUSY_D[0], ops=E2E_OPS,
                           live_status=lambda: dict(STATUS))
    link.remote.touch = lambda: TOUCHED.append(1)
    serverlink.LINK = link
    threading.Thread(target=link.run, daemon=True).start()
    for _ in range(100):
        if pwa("GET", "/boxes")[1]["boxes"][0]["remote"]:
            break
        time.sleep(0.05)
    else:
        raise AssertionError("the box never said c=1")
    BUSY_D[0] = True              # from here: audio over Bluetooth
    time.sleep(0.3)               # its wait is held now
    t0 = time.monotonic()
    st, got = pwa("POST", f"/boxes/{BOX}/do",
                  {"op": "player.volume", "args": {"volume": 37}})
    took = time.monotonic() - t0
    assert st == 200, (st, got)
    assert got["code"] == 200 and got["body"] == {"routed": "mpv", "volume": 37}
    assert got["status"]["title"] == "Hørespill" and took < 1.5, (got, took)
    assert ran == [{"volume": 37}] and TOUCHED == [1]
    st, got = pwa("POST", f"/boxes/{BOX}/do", {"op": "player.play",
                                               "args": {"id": "x"}})
    assert got["code"] == 404 and got["body"] == {"error": "unknown op"}, got
    # the lease: the box pushes, the card sees it
    st, v = pwa("GET", f"/boxes/{BOX}/live")
    assert v["watching"] is True and v["online"] is True and v["remote"] is True
    STATUS["title"] = "Neste kapittel"
    for _ in range(60):
        v = pwa("GET", f"/boxes/{BOX}/live")[1]
        if (v["status"] or {}).get("title") == "Neste kapittel":
            break
        time.sleep(0.1)
    else:
        raise AssertionError(f"the push never came: {v}")
    assert v["status"]["entry_id"] == hashlib.sha1(
        b"https://x.example/feed").hexdigest()[:8]
    assert link.remote.watching()
    st, t = pwa("GET", f"/boxes/{BOX}/timing")
    assert t["n"] == 2 and t["p50_ms"] is not None, t
    print(f"D. end to end: a tap answered in {took * 1000:.0f} ms, the lease's "
          "pushes reach the card OK")
    sys.stdout = LOG.real
    proc.terminate()
    proc.wait(10)
    for name, text in (("box log", "".join(LOG.buf)),
                       ("server log", open(SRV_LOG).read())):
        for s in ("ARG-SECRET-1", "Neste kapittel", "Hørespill", "KEY-SECRET-1",
                  secret, "Bearer"):
            assert s not in text, f"{s!r} in the {name}"
    assert f"remote {BOX} player.volume -> 200 in " in open(SRV_LOG).read()
    print("E. no args, status, key or secret in either log OK")
finally:
    if proc.poll() is None:
        proc.terminate()
        proc.wait(10)

print("\nSERVERLINK REMOTE OK")
