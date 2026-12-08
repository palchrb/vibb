#!/usr/bin/env python3
"""Phase 4a: the command channel, the server's half (server/remote.py,
docs/PLAN-server-phase4.md "4a - the command channel").

 1. a tap (POST /boxes/<id>/do) reaches a held `wait?c=1` at once
    (wait_answer_phase4.json); the box's POST live result answers the
    tap with the box's own code and body, its status and the timing
    (live_request.json, do_answers.json); the kept status loses a box
    file artwork and gains `entry_id`;
 2. at most once: a wait answer lost on the wire is not delivered again,
    the tap gets 504 no-answer with delivered: true;
 3. never delivered in time: 504 with delivered: false, and the command
    leaves the slot (a later wait does not carry it);
 4. no wait held and not seen in 10 s: 409 offline at once (< 50 ms);
    a box that never sent c=1: 409 no-remote; a phase-2 wait carries no
    cmds and no watch;
 5. a second player.volume replaces an undelivered one; both taps get
    the newer one's answer;
 6. the lease (GET /boxes/<id>/live, remote_views.json): a new lease
    wakes the held wait (`watch`), POST live answers the seconds left,
    it ends 20 s after the last poll and at the latest 30 min after the
    last command (fake clock); a command renews the cap;
 7. results for an id issued to another box are ignored; only the newest
    wait takes commands (an older one answers at once);
 8. Host, content type, cross-site, no OPTIONS/CORS on /do; caps (POST
    live 64 KB, args 16 KB); unknown op 400; the rate limit 429;
 9. GET /boxes says `remote`; GET timing (remote_views.json); removing a
    box forgets it; the hourly link line (the 24 h field log);
10. the log carries op names and codes, never args, bodies or statuses."""
import os
import sys
import threading
import time

os.environ["VIBB_REMOTE_TIMEOUT_S"] = "2"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from contract_server_files import load, same_shape  # noqa: E402
from server_harness import (  # noqa: E402
    APP, LOG, box, box_id, done, link_box, pwa)

import remote as remote_mod  # noqa: E402

WAIT4, LIVE = load("wait_answer_phase4.json"), load("live_request.json")
DO, VIEWS = load("do_answers.json"), load("remote_views.json")
RM = APP.remote
assert RM.timeout_s == 2.0

A, B = link_box("Stua", "stua.local"), link_box("Hytta", "hytta.local")
a, b = box_id(A), box_id(B)
VER = {t: box("GET", "library", auth=t)[2]["version"] for t in (A, B)}
LV = {t: box("GET", f"wait?v={VER[t]}&l=", auth=t)[2]["listings_version"]
      for t in (A, B)}


def wait_bg(tok, c=True, extra=""):
    """A held wait in a thread -> (thread, out dict: r, t)."""
    out = {}

    def go():
        t0 = time.monotonic()
        out["r"] = box("GET", f"wait?v={VER[tok]}&l={LV[tok]}"
                       f"{'&c=1' if c else ''}{extra}", auth=tok)
        out["t"] = time.monotonic() - t0
    th = threading.Thread(target=go)
    th.start()
    return th, out


def do_bg(bid, op, args=None):
    out = {}

    def go():
        t0 = time.monotonic()
        out["r"] = pwa("POST", f"/boxes/{bid}/do", {"op": op, "args": args or {}})
        out["t"] = time.monotonic() - t0
    th = threading.Thread(target=go)
    th.start()
    return th, out


def until(pred, s=3):
    t0 = time.monotonic()
    while not pred():
        assert time.monotonic() - t0 < s, "timed out"
        time.sleep(0.01)


def held(bid):
    return RM.boxes.get(bid) is not None and RM.boxes[bid].held > 0


# 1 -------------------------------------------------------------------------
th, w = wait_bg(A)
until(lambda: held(a))
dth, d = do_bg(a, "player.volume", {"volume": 40})
th.join(5)
st, _h, r = w["r"]
assert st == 200 and w["t"] < 1.0, (st, r, w)
same_shape({k: v for k, v in WAIT4.items() if k != "watch"}, r,
           "wait answer phase 4 (no lease)", maps={"listings"},
           opaque={"cmds[].args"})
cmd = r["cmds"][0]
assert cmd["op"] == "player.volume" and cmd["args"] == {"volume": 40}
assert len(cmd["id"]) >= 22 and 0 < cmd["ttl_ms"] <= 2000, cmd
assert "watch" not in r, "no lease yet"
status = dict(LIVE["request"]["status"])
req = dict(LIVE["request"], results=[dict(LIVE["request"]["results"][0],
                                          id=cmd["id"])], status=status)
same_shape(LIVE["request"], req, "live request", opaque={"status"})
st, h, ans = box("POST", "live", req, auth=A)
assert st == 200 and h.get("cache-control") == "no-store", (st, ans)
same_shape(LIVE["answer"], ans, "live answer")
assert ans == {"watch": 0}
dth.join(5)
st, _h, got = d["r"]
assert st == 200, (st, got)
same_shape(DO["answers"]["200"], got, "do 200", opaque={"body", "status"})
assert got["code"] == 200 and got["body"] == {"routed": "mpv", "volume": 40}
assert got["status"]["artwork"] is None, "a box file means nothing here"
assert got["status"]["entry_id"] == remote_mod.target_id(status["target"])
assert got["status"]["title"] == "Hørespill"
tm = got["timing"]
assert tm["box_ms"] == 44 and tm["total_ms"] >= tm["deliver_ms"], tm
assert d["t"] < 1.5, d
# the box's own refusal comes through as its code and body
th, w = wait_bg(A)
until(lambda: held(a))
dth, d = do_bg(a, "player.play", {"target": "https://evil.example/x"})
th.join(5)
cmd = w["r"][2]["cmds"][0]
box("POST", "live", {"seq": 2, "results": [{"id": cmd["id"], "code": 403,
    "body": {"error": "target-not-allowed"}, "box_ms": {"queue": 0, "exec": 0}}],
    "status": None}, auth=A)
dth.join(5)
assert d["r"][0] == 200
same_shape(DO["answers"]["200 refused by the box"], d["r"][2], "do refused",
           opaque={"body", "status"})
assert d["r"][2]["code"] == 403 and d["r"][2]["body"]["error"] == "target-not-allowed"
print("1. a tap reaches the held wait at once; the box's answer, status and "
      "timing come back OK")

# 2 -------------------------------------------------------------------------
th, w = wait_bg(A)
until(lambda: held(a))
dth, d = do_bg(a, "player.next")
th.join(5)
assert [c["op"] for c in w["r"][2]["cmds"]] == ["player.next"]
# ... and that answer is "lost": the box never runs it
th, w = wait_bg(A)
th.join(5)
assert "cmds" not in w["r"][2], "delivered twice"
dth.join(5)
st, _h, got = d["r"]
assert st == 504 and got == {"error": "no-answer", "delivered": True}, (st, got)
same_shape(DO["answers"]["504"], got, "do 504")
assert 1.9 < d["t"] < 3, d["t"]
print("2. at most once: a lost answer is not sent again; 504 delivered OK")

# 3 -------------------------------------------------------------------------
assert box("GET", "library", auth=A)[0] == 200     # seen just now
dth, d = do_bg(a, "player.prev")
dth.join(5)
assert d["r"][0] == 504 and d["r"][2] == {"error": "no-answer",
                                          "delivered": False}, d["r"]
assert not RM.boxes[a].slot, "a command never sent left the slot"
th, w = wait_bg(A)
th.join(5)
assert "cmds" not in w["r"][2]
print("3. not delivered in 10 s: 504 delivered false, the slot emptied OK")

# 4 -------------------------------------------------------------------------
RM.boxes[a].seen -= 20
t0 = time.monotonic()
assert RM.submit(a, "player.pause", {})[0] == 409
assert time.monotonic() - t0 < 0.05, "offline must answer at once"
t0 = time.monotonic()
st, _h, got = pwa("POST", f"/boxes/{a}/do", {"op": "player.pause", "args": {}})
assert time.monotonic() - t0 < 0.5, "... over HTTP too (slack for a busy host)"
assert st == 409 and got["error"] == "offline", (st, got)
same_shape(DO["answers"]["409 offline"], got, "do offline")
assert isinstance(got["last_seen"], float)
st, _h, got = pwa("POST", f"/boxes/{b}/do", {"op": "player.pause"})
assert (st, got) == (409, {"error": "no-remote"}), (st, got)
same_shape(DO["answers"]["409 no-remote"], got, "do no-remote")
th, w = wait_bg(B, c=False)
until(lambda: held(b))
assert pwa("GET", f"/boxes/{b}/live")[0] == 200       # a lease: no wake
th.join(5)
assert set(w["r"][2]) == {"version", "listings", "listings_version"}, w["r"]
assert w["t"] > 2, "a phase-2 wait is not woken by a lease"
print("4. offline at once; no-remote; a phase-2 wait as before OK")

# 5 -------------------------------------------------------------------------
assert box("GET", "library", auth=A)[0] == 200
d1th, d1 = do_bg(a, "player.volume", {"volume": 20})
until(lambda: len(RM.boxes[a].slot) == 1)
d2th, d2 = do_bg(a, "player.volume", {"volume": 30})
until(lambda: len(RM.boxes[a].slot[0].waiters) == 2)
assert len(RM.boxes[a].slot) == 1
th, w = wait_bg(A)
th.join(5)
cmds = w["r"][2]["cmds"]
assert [(c["op"], c["args"]) for c in cmds] == [("player.volume",
                                                  {"volume": 30})], cmds
box("POST", "live", {"seq": 3, "results": [{"id": cmds[0]["id"], "code": 200,
    "body": {"volume": 30}, "box_ms": {"queue": 1, "exec": 5}}],
    "status": {"volume": 30}}, auth=A)
d1th.join(5)
d2th.join(5)
assert d1["r"][2]["body"] == d2["r"][2]["body"] == {"volume": 30}, (d1, d2)
print("5. volume coalesced; both taps get the newer answer OK")

# 6 -------------------------------------------------------------------------
th, w = wait_bg(A)
until(lambda: held(a))
st, _h, v = pwa("GET", f"/boxes/{a}/live")
th.join(5)
assert st == 200, (st, v)
same_shape(VIEWS["live"], v, "live view", opaque={"status"})
assert v["watching"] is True and v["remote"] is True and v["online"] is True
assert v["status"] == {"volume": 30, "artwork": None, "entry_id": None}
assert w["t"] < 1 and w["r"][2]["watch"] == 30, w
same_shape({k: v for k, v in WAIT4.items() if k != "cmds"}, w["r"][2],
           "wait answer phase 4 (a lease, no command)", maps={"listings"})
assert box("POST", "live", {"seq": 4, "results": [], "status": None},
           auth=A)[2]["watch"] == 30
# a poll that renews does not wake the wait again
th, w = wait_bg(A)
until(lambda: held(a))
pwa("GET", f"/boxes/{a}/live")
th.join(5)
assert w["t"] > 2 and w["r"][2]["watch"] > 0, w
# fake clock from here
clock = [time.monotonic()]
RM.clock = lambda: clock[0]
pwa("GET", f"/boxes/{a}/live")
clock[0] += 19
assert box("POST", "live", {"seq": 5, "results": [], "status": None},
           auth=A)[2]["watch"] == 1 + remote_mod.GRACE_S
clock[0] += 1.5
assert box("POST", "live", {"seq": 6, "results": [], "status": None},
           auth=A)[2]["watch"] == 0, "20 s after the last poll"
assert pwa("GET", f"/boxes/{a}/live")[2]["watching"] is True, "a new lease"
for _ in range(int(remote_mod.LEASE_CAP_S / 15)):   # a phone on a stand
    clock[0] += 15
    pwa("GET", f"/boxes/{a}/live")
assert pwa("GET", f"/boxes/{a}/live")[2]["watching"] is False, "30-min cap"
assert box("POST", "live", {"seq": 7, "results": [], "status": None},
           auth=A)[2]["watch"] == 0
RM.boxes[a].seen = clock[0]
dth, d = do_bg(a, "player.pause")          # a command renews the cap
until(lambda: RM.boxes[a].slot)
assert pwa("GET", f"/boxes/{a}/live")[2]["watching"] is True
dth.join(5)
RM.clock = time.monotonic
print("6. the lease: wakes the wait, 20 s after the last poll, 30-min cap, "
      "renewed by a command OK")

# 7 -------------------------------------------------------------------------
assert box("GET", f"wait?v={VER[B]}&c=1", auth=B)[0] == 200   # B speaks c=1
th, w = wait_bg(A)
th.join(5)
assert w["t"] < 1 and w["r"][2]["watch"] > 0, \
    "a lease that started with no wait held answers the next wait at once"
th, w = wait_bg(A)
until(lambda: held(a))
dth, d = do_bg(a, "player.playpause")
th.join(5)
cid = w["r"][2]["cmds"][0]["id"]
box("POST", "live", {"seq": 1, "results": [{"id": cid, "code": 200,
    "body": {"stolen": True}, "box_ms": {}}], "status": None}, auth=B)
dth.join(5)
assert d["r"][0] == 504, "another box's result must not answer it"
th1, w1 = wait_bg(A)
until(lambda: held(a))
th2, w2 = wait_bg(A)
th1.join(5)
assert w1["t"] < 1, "an older wait steps aside for the newer one"
dth, d = do_bg(a, "player.stop", {"keep": True})
th2.join(5)
assert [c["op"] for c in w2["r"][2]["cmds"]] == ["player.stop"]
dth.join(5)
print("7. another box's result ignored; the newest wait takes commands OK")

# 8 -------------------------------------------------------------------------
st, h, r = pwa("POST", f"/boxes/{a}/do", {"op": "player.pause"}, host="evil.example")
assert st == 403, (st, r)
st, h, r = pwa("POST", f"/boxes/{a}/do", raw=b'{"op": "player.pause"}',
               headers={"Content-Type": "text/plain"})
assert st == 415, (st, r)
st, h, r = pwa("POST", f"/boxes/{a}/do", {"op": "player.pause"},
               headers={"Sec-Fetch-Site": "cross-site"})
assert (st, r) == (403, {"error": "cross-site"}), (st, r)
st, h, _r = pwa("OPTIONS", f"/boxes/{a}/do", raw=b"")
assert st == 501 and not any(k.startswith("access-control") for k in h), h
assert pwa("GET", f"/boxes/{a}/do")[0] == 404
for bad in ({"op": "system.shutdown"}, {"op": "../play"}, {"op": 7},
            {"op": "player.play", "args": [1]}):
    st, _h, r = pwa("POST", f"/boxes/{a}/do", bad)
    assert st == 400, (bad, st, r)
same_shape(DO["answers"]["400"], pwa("POST", f"/boxes/{a}/do",
                                     {"op": "nope"})[2], "do 400")
assert pwa("POST", "/boxes/nosuchbox/do", {"op": "player.pause"})[0] == 404
st, _h, r = pwa("POST", f"/boxes/{a}/do",
                {"op": "player.play", "args": {"id": "x" * 20000}})
assert st == 413, (st, r)
st, _h, r = box("POST", "live", {"results": [], "status": {"x": "y" * 70000}},
                auth=A)
assert st == 413, (st, r)
assert box("POST", "live", {"results": "x"}, auth=A)[0] == 400
assert box("POST", "live", {"results": []})[0] == 401
RM.boxes[b].remote = False      # answered at once: no-remote
codes = [pwa("POST", f"/boxes/{b}/do", {"op": "player.pause"})[0]
         for _ in range(11)]
assert 429 in codes, codes
same_shape(DO["answers"]["429"], pwa("POST", f"/boxes/{b}/do",
                                     {"op": "player.pause"})[2], "do 429")
print("8. Host/CSRF/cross-site, no OPTIONS, caps, unknown op, rate limit OK")

# 9 -------------------------------------------------------------------------
bx = {x["id"]: x for x in pwa("GET", "/boxes")[2]["boxes"]}
assert bx[a]["remote"] is True and bx[b]["remote"] is False
st, _h, t = pwa("GET", f"/boxes/{a}/timing")
assert st == 200, (st, t)
same_shape(VIEWS["timing"], t, "timing")
assert t["n"] >= 5 and t["no_answer"] >= 3 and t["p50_ms"] is not None, t
assert 0 < t["held_pct"] <= 100, t
assert pwa("GET", "/boxes/nosuchbox/live")[0] == 404
# the hourly line: waits, held share, gaps
RM.boxes[a].hour_at -= 3601
th, w = wait_bg(A)
th.join(5)
until(lambda: f"link {a}: last hour" in LOG.getvalue())   # after the answer
assert "gaps over 5 s" in LOG.getvalue()
C = link_box("Borte", "borte.local")
c = box_id(C)
box("GET", f"wait?v={box('GET', 'library', auth=C)[2]['version']}&c=1", auth=C)
assert RM.is_remote(c)
assert pwa("POST", f"/boxes/{c}/unlink")[0] == 200
assert not RM.is_remote(c) and c not in RM.boxes
print("9. /boxes remote flag, timing, the hourly line, a removed box forgotten OK")

# 10 ------------------------------------------------------------------------
text = LOG.getvalue()
assert f"remote {a} player.volume -> 200 in " in text, text[-2000:]
assert "(deliver " in text and "wire " in text
assert f"remote {a} player.next -> no-answer (delivered)" in text
assert f"remote {a} player.pause -> offline" in text
for secret in ("evil.example/x", "Hørespill", "stolen", "\"volume\": 40",
               "target-not-allowed", "x" * 50):
    assert secret not in text, f"{secret!r} reached the log"
print("10. the log: op names and codes only OK")

done("server_remote")
