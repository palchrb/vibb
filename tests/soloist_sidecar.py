#!/usr/bin/env python3
"""soloistd, driven for real: the REAL pi/soloistd.py process, a FAKE
Soloist (a stdlib RFC6455 server scripted from tests/soloist_contract.py's
WS side) and a fake `soloist` binary that behaves like the child (writes
ws.addr/ws.port, prints the expiry line, sleeps — or exits 10).

  1. no API key -> needs-key, no child, /status stopped with no username
  2. with a key: child up, WS mirrored, auth -> ok; /status carries every
     contract field; username is synthesized (Soloist has none);
     days_left parsed from the child's own line; the child got -d <node>
  3. /player/play {uri, skip_to_uri, position}: the resume walk under the
     shroud — set_volume 0, play, pause, skip_next until the item matches,
     seek, play, volume restored; lands on the target at the position;
     play_origin is the box's for that context, 'remote' for another
  4. controls map 1:1; pending_track_uri set by next and cleared by
     track_changed; /context/tracks lists the ACTIVE context from
     get_queue (context rows only, autoplay dropped) in the contract shape;
     another uri -> ready and empty; /cache/* -> 404
  5. exit 10 latches: state expired, latch file persisted, NO restart; a
     fresh sidecar with the latch present never spawns the child
  6. a plain crash -> offline, then a bounded-backoff restart
"""
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tests"))
sys.path.insert(0, os.path.join(REPO, "pi"))
from soloist_fakes import (C, TMP, CTX, TRACKS, FAKE, start_sidecar, get, post,  # noqa: E402
                           wait_state, graph, install_pw_dump, PWD_FILE)

# 1. needs-key
p, base, data = start_sidecar(key="")
h = wait_state(base, "needs-key")
assert h["child"] is None
st = get(base, "/status")[1]
assert st["stopped"] is True and st["username"] is None and st["spotify_state"] == "needs-key"
p.terminate(); p.wait(5)
print("1. no key -> needs-key, no child OK")

# 2. ok path
p, base, data = start_sidecar()
h = wait_state(base, "ok")
assert h["days_left"] == 42 and h["ws"] is True
# the banner minus the child's log stamp: stable across children (AM-84)
assert h["build"] == "soloist 1.3.8.13 build 1788609705 (20260905) (g5c3a2053ac) (linux/aarch64)", h["build"]
argv = eval(open(os.path.join(data, "argv.json")).read())
assert argv[argv.index("-d") + 1] == "vibb_bench_node" and argv[argv.index("-k") + 1] == "k" \
    and argv[argv.index("-n") + 1] == "Vibb (test)" and "-z" in argv, argv
st = get(base, "/status")[1]
assert C.STATUS_FIELDS <= set(st), set(st)
assert st["username"] == "FakeBox" and st["volume_steps"] == 100 and st["stopped"] is True
print("2. key -> child up, mirrored, ok; contract fields; username synthesized; -d node OK")

# 3. the resume walk
FAKE.received.clear()
code, r = post(base, "/player/play", {"uri": CTX, "skip_to_uri": TRACKS[3], "position": 45000})
assert code == 200, r
cmds = [(m["command"], m.get("volume"), m.get("position_ms")) for m in FAKE.received]
# the walk's CONTROL sequence: the get_queue snapshot at the start (AM-60) is
# a query riding along, not a control step
cmds = [c for c in cmds if c[0] != "get_queue"]
names = [c[0] for c in cmds]
assert names[0] == "set_volume" and cmds[0][1] == 0, cmds
assert names[1] == "play" and names[2] == "pause", names
assert names.count("skip_next") == 3, names
assert "seek" in names and cmds[names.index("seek")][2] == 45000
assert names[-2] == "play" and names[-1] == "set_volume" and cmds[-1][1] == 40, cmds
time.sleep(0.3)
st = get(base, "/status")[1]
assert st["track"]["uri"] == TRACKS[3] and 45000 <= st["track"]["position"] < 47000, st["track"]
assert st["paused"] is False and st["stopped"] is False and st["play_origin"] == "go-librespot"
assert st["track"]["name"] == "T3" and st["track"]["artist_names"] == ["A"] and st["track"]["duration"] == 180000
print("3. resume walk under the shroud lands on the target at the position; box origin OK")
# AM-60: the walk skipped past t0..t2 and the fake's history keeps only 2, yet
# the listing is the WHOLE list — remembered at the context's start
code, walked = get(base, "/context/tracks?uri=" + CTX)
assert [x["uri"] for x in walked["tracks"]] == TRACKS, [x["uri"] for x in walked["tracks"]]
print("3a. after a resume walk to track 4 the listing is still the whole list (remembered at start) OK")

# 4. controls, pending, listing, cache 404s
FAKE.received.clear()
post(base, "/player/pause"); post(base, "/player/resume"); post(base, "/player/seek", {"position": 1000})
post(base, "/player/volume", {"volume": 55}); post(base, "/player/shuffle_context", {"shuffle_context": True})
names = [m["command"] for m in FAKE.received]
assert names == ["pause", "play", "seek", "set_volume", "set_shuffle"], names
code, r = post(base, "/player/next"); time.sleep(0.2)
assert get(base, "/status")[1]["track"]["uri"] == TRACKS[4] and get(base, "/status")[1]["pending_track_uri"] is None
code, listing = get(base, "/context/tracks?uri=" + CTX)
assert C.LISTING_FIELDS <= set(listing) and listing["ready"]
assert listing["cached"] == len(listing["tracks"]) == listing["length"], "cached is a COUNT (AM-74)"
uris = [t["uri"] for t in listing["tracks"]]
assert uris == TRACKS, uris                       # previous + current + upcoming, autoplay dropped
assert C.LISTING_ITEM <= set(listing["tracks"][0]) and listing["tracks"][0]["track"]["name"] == "T0"
code, other = get(base, "/context/tracks?uri=spotify:playlist:other")
assert other["ready"] and other["tracks"] == [] and other["length"] == 0 and other["cached"] == 0
# 4b. a Soloist that does not answer get_queue (Zero 2026-09-05: the Sonos
#     hand-off's listing timed out at the daemon's 5 s): the ask is bounded
#     and the last good listing for the context is served — fast
FAKE.mute_queue = True
t0 = time.monotonic()
code, again = get(base, "/context/tracks?uri=" + CTX)
dt = time.monotonic() - t0
assert code == 200 and again["ready"] and again["cached"] and [x["uri"] for x in again["tracks"]] == TRACKS, again
assert dt < 4.8, f"the bounded ask must beat the daemon's 5 s: {dt:.1f}s"
#     a context never listed before, still no answer: not ready, still fast
FAKE.context = "spotify:playlist:fresh"; FAKE.send(FAKE.state()); time.sleep(0.2)
t0 = time.monotonic()
code, fresh = get(base, "/context/tracks?uri=spotify:playlist:fresh")
dt = time.monotonic() - t0
assert code == 200 and fresh["ready"] is False and fresh["tracks"] == [], fresh
assert dt < 4.8, f"{dt:.1f}s"
FAKE.mute_queue = False
FAKE.context = CTX; FAKE.send(FAKE.state()); time.sleep(0.2)
print("4b. a slow Soloist: the last good listing, bounded; unknown context: not-ready, bounded OK")
assert get(base, "/status")[1]["play_origin"] == "go-librespot"
FAKE.context = "spotify:album:phone"; FAKE.send(FAKE.state()); time.sleep(0.2)
assert get(base, "/status")[1]["play_origin"] == "remote", "a context the box did not start = the phone"
try:
    urllib.request.urlopen(base + "/cache/snapshot?uri=x", timeout=5); raise AssertionError("must 404")
except urllib.error.HTTPError as e:
    assert e.code == 404
# /cache/download is the warm (4d): queued at once; without a vibb_null sink in
# the graph (this fake pw-dump has none) the pass refuses BEFORE touching the
# child — same generation, same pid, no restart (AM-63)
gen0 = get(base, "/soloist/health")[1]["gen"]; pid0 = get(base, "/soloist/health")[1]["child"]
code, r = post(base, "/cache/download", {"uri": CTX})
assert code == 202 and r.get("queued") is True, (code, r)
for _ in range(50):
    h = get(base, "/soloist/health")[1]
    if h["warming"] is None and h["warm_last"]:
        break
    time.sleep(0.1)
assert h["warm_last"]["result"].startswith("aborted: no vibb_null"), h["warm_last"]
assert h["gen"] == gen0 and h["child"] == pid0, "no null sink: the child is never touched"
p.terminate(); p.wait(5)
print("4. controls 1:1, pending cleared, listing shape, remote origin, snapshot 404, download refused without vibb_null OK")

# 5. exit 10 latches
p, base, data = start_sidecar(mode="exit10")
wait_state(base, "expired", timeout=10)
assert os.path.exists(os.path.join(data, "build-expired.latch"))
time.sleep(1.5)
assert get(base, "/soloist/health")[1]["child"] is None, "an expired build is never restarted"
p.terminate(); p.wait(5)
p, base, _ = start_sidecar(mode="run", data=data)      # same data dir: the latch persists
h = wait_state(base, "expired", timeout=5)
assert h["child"] is None and not os.path.exists(os.path.join(data, "argv.json.new"))
p.terminate(); p.wait(5)
print("5. exit 10: latched, persisted, never respawned OK")

# 6. a crash restarts with backoff
p, base, data = start_sidecar(mode="crash")
wait_state(base, "offline", timeout=10)
out = ""
for _ in range(40):
    time.sleep(0.1)
    if get(base, "/soloist/health")[1]["child"] is not None:
        break
else:
    raise AssertionError("no restart after a crash")
p.terminate(); p.wait(5); out = open(p.logpath).read()   # the harness logs to a file now
assert "restarting in 0.5s" in out, out[-500:]
print("6. a crash -> offline -> bounded-backoff restart OK")

# 7. AM-16: the bind check. A fake pw-dump on PATH shows the soloist
#    stream linked (a) to the pinned node -> bound, state ok; (b) to
#    another sink -> on the first playing event the child is paused,
#    killed, and the state is audio-unbound (fail closed)
FAKE.status, FAKE.context = "idle", None          # the shared fake: a fresh session
install_pw_dump(1)
p, base, data = start_sidecar()
h = wait_state(base, "ok")
for _ in range(30):
    if get(base, "/soloist/health")[1]["bound"] is True:
        break
    time.sleep(0.1)
assert get(base, "/soloist/health")[1]["bound"] is True, "linked to the pinned node = bound"
post(base, "/player/play", {"uri": CTX}); time.sleep(2.6)
assert get(base, "/soloist/health")[1]["state"] == "ok"
p.terminate(); p.wait(5)
FAKE.status, FAKE.context = "idle", None
# the real shape: no stream node until the child plays (lazy) — the start
# check proves nothing, the first playing event's authoritative one decides
open(PWD_FILE, "w").write(json.dumps([o for o in graph(1) if o["id"] not in (9, 20)]))
p, base, data = start_sidecar()
wait_state(base, "ok")
assert get(base, "/soloist/health")[1]["bound"] is None, "nothing proven before the stream exists"
open(PWD_FILE, "w").write(json.dumps(graph(2)))            # the stream lands on the HDMI sink instead
FAKE.received.clear()
post(base, "/player/play", {"uri": CTX})
h = wait_state(base, "audio-unbound", timeout=8)
assert h["child"] is None and h["bound"] is False, h
assert any(m["command"] == "pause" for m in FAKE.received), "a mis-bound child is paused before it is killed"
p.terminate(); p.wait(5)
print("7. bind check: pinned node -> bound; another sink -> paused, killed, audio-unbound OK")

# 8. /soloist/updated (AM-52): a fresh build clears the exit-10 latch and
#    restarts the child — now when idle, deferred while playing, never on
#    the way down (poweroff-imminent marker)
FAKE.status, FAKE.context = "idle", None
open(PWD_FILE, "w").write(json.dumps(graph(1)))
p, base, data = start_sidecar()
wait_state(base, "ok")
open(os.path.join(data, "build-expired.latch"), "w").write("stale\n")
pid0 = get(base, "/soloist/health")[1]["child"]
code, r = post(base, "/soloist/updated")
assert r["result"] == "restarted", r
assert not os.path.exists(os.path.join(data, "build-expired.latch")), "a fresh build = a fresh 90 days"
wait_state(base, "ok")
assert get(base, "/soloist/health")[1]["child"] not in (None, pid0), "the child was restarted"
post(base, "/player/play", {"uri": CTX}); time.sleep(0.3)
code, r = post(base, "/soloist/updated")
assert r["result"] == "deferred" and r["pending_restart"] == "updated", r
run_dir = json.loads(open(os.path.join(data, "argv.json")).read().replace("'", '"'))  # noqa: just to touch data
p.terminate(); p.wait(5)
print("8. updated: latch cleared, restart when idle, deferred while playing OK")

# 8b. never on the way down
FAKE.status, FAKE.context = "idle", None
p, base, data = start_sidecar()
wait_state(base, "ok")
run_env_dir = None
for line in open("/proc/%d/environ" % p.pid, "rb").read().split(b"\0"):
    if line.startswith(b"VIBB_RUN="):
        run_env_dir = line.split(b"=", 1)[1].decode()
open(os.path.join(run_env_dir, "poweroff-imminent"), "w").write(str(time.time()))
pid0 = get(base, "/soloist/health")[1]["child"]
code, r = post(base, "/soloist/updated")
assert r["result"] == "next-boot", r
time.sleep(0.5)
assert get(base, "/soloist/health")[1]["child"] == pid0, "no restart on the poweroff path"
p.terminate(); p.wait(5)
print("8b. updated on the way down: next boot, child untouched OK")

# 9. /soloist/pair: the normal child is stopped, `soloist -p` runs and
#    stores the session, the child comes back; no key -> 409
FAKE.status, FAKE.context = "idle", None
p, base, data = start_sidecar()
wait_state(base, "ok")
pid0 = get(base, "/soloist/health")[1]["child"]
code, r = post(base, "/soloist/pair")
assert code == 202 and r["result"] == "pairing", (code, r)
for _ in range(60):
    h = get(base, "/soloist/health")[1]
    if h["state"] == "ok" and h["child"] not in (None, pid0) and not h["pairing"]:
        break
    time.sleep(0.1)
else:
    raise AssertionError(f"pairing never completed: {h}")
assert os.path.exists(os.path.join(data, "paired")), "soloist -p ran against the same data dir"
p.terminate(); p.wait(5)
p, base, data = start_sidecar(key="")
wait_state(base, "needs-key")
assert post(base, "/soloist/pair")[0] == 409
p.terminate(); p.wait(5)
print("9. pair: child stopped, --pair stored the session, child back; no key -> 409 OK")

# 9b. the pair timeout must never be repr()'d into the journal: it carries
#     the argv, and the argv carries the API key (field 2026-11-29)
_src = open(os.path.join(REPO, "pi", "soloistd.py"), encoding="utf-8").read()
_i = _src.index("def _pair_run")
assert "{e!r}" not in _src[_i:_src.index("def _maybe_bind_check")], \
    "a subprocess exception in _pair_run would log the key"
print("9b. a pair timeout is logged without the argv OK")

# 10. the restore grace: a fresh child answers logged_in=false while it
#     restores the stored session (the Zero: ~1 s) — 'starting' inside the
#     grace (the daemon fast-fails a tap on needs-pair, AM-48); a child that
#     never logs in is needs-pair once the grace is over
FAKE.logged_in = False
try:
    p, base, data = start_sidecar()
    t0 = time.monotonic()
    seen = set()
    while time.monotonic() - t0 < 4.0:
        seen.add(get(base, "/soloist/health")[1]["state"])
        if "needs-pair" in seen:
            break
        time.sleep(0.05)
    dt = time.monotonic() - t0
    assert "needs-pair" in seen and dt >= 1.2, (seen, dt)          # not before the 1.5 s grace
    log = open(p.logpath).read()
    assert "state starting -> needs-pair" in log, log[-800:]        # straight from starting
    p.terminate(); p.wait(5)
finally:
    FAKE.logged_in = True
print(f"10. restore grace: 'starting' while the session restores, needs-pair after {dt:.1f}s OK")

# 11. AM-90: a play INSIDE the context Soloist already holds walks from where
#     it stands — no `play <uri>` restart, no wait for a track_changed that
#     cannot come; a short way back = seek 0 + skip_prev; farther back = a
#     restart at row 0; a retry for the current row is a no-op. And while the
#     walk passes rows, /status names the TARGET (the pending card).
FAKE.status, FAKE.context, FAKE.idx = "idle", None, 0
os.environ["VIBB_WALK_BACK_MAX"] = "2"
install_pw_dump(1)
p, base, data = start_sidecar()
del os.environ["VIBB_WALK_BACK_MAX"]
wait_state(base, "ok")
assert post(base, "/player/play", {"uri": CTX})[1]["ok"]          # row 0 plays; the list is remembered
time.sleep(0.5)
FAKE.received.clear(); FAKE.skip_delay_s = 0.4
t0 = time.monotonic()
th = threading.Thread(target=lambda: post(base, "/player/play", {"uri": CTX, "skip_to_uri": TRACKS[3]}))
th.start()
card = None
for _ in range(60):
    st = get(base, "/status")[1]
    if st.get("pending_track_uri") == TRACKS[3]:
        card = (st.get("track") or {}).get("uri")
        break
    time.sleep(0.05)
th.join(20); dt = time.monotonic() - t0
cmds = [m["command"] for m in FAKE.received]
assert not any(m.get("uri") for m in FAKE.received if m["command"] == "play"), cmds   # no restart
assert cmds.count("skip_next") == 3 and "skip_prev" not in cmds, cmds
assert dt < 6, f"walked in {dt:.1f}s (a 15 s wait would show here)"
assert card == TRACKS[3], f"the card named {card} while the walk ran, not the target"
st = get(base, "/status")[1]
assert st["track"]["uri"] == TRACKS[3] and st["pending_track_uri"] is None and st["paused"] is False, st
FAKE.skip_delay_s = 0.0
# two rows back: seek 0, then skip_prev x2; the position asked for lands after
FAKE.received.clear()
assert post(base, "/player/play", {"uri": CTX, "skip_to_uri": TRACKS[1], "position": 30000})[1]["ok"]
cmds = [m["command"] for m in FAKE.received]
assert cmds.count("skip_prev") == 2 and "skip_next" not in cmds, cmds
assert not any(m.get("uri") for m in FAKE.received if m["command"] == "play"), cmds
seeks = [m["position_ms"] for m in FAKE.received if m["command"] == "seek"]
assert seeks == [0, 30000] and cmds.index("seek") < cmds.index("skip_prev"), (seeks, cmds)
assert get(base, "/status")[1]["track"]["uri"] == TRACKS[1]
# the player's retry for the row already current: nothing moves
FAKE.received.clear()
assert post(base, "/player/play", {"uri": CTX, "skip_to_uri": TRACKS[1]})[1]["ok"]
cmds = [m["command"] for m in FAKE.received]
assert "skip_next" not in cmds and "skip_prev" not in cmds and not any(m.get("uri") for m in FAKE.received if m["command"] == "play"), cmds
# far back (3 rows > WALK_BACK_MAX 2, from row 4): restart at row 0, then forward
assert post(base, "/player/play", {"uri": CTX, "skip_to_uri": TRACKS[4]})[1]["ok"]
FAKE.received.clear()
assert post(base, "/player/play", {"uri": CTX, "skip_to_uri": TRACKS[1]})[1]["ok"]
cmds = [m["command"] for m in FAKE.received]
assert any(m.get("uri") == CTX for m in FAKE.received if m["command"] == "play"), cmds   # the restart
assert cmds.count("skip_next") == 1 and "skip_prev" not in cmds, cmds
assert get(base, "/status")[1]["track"]["uri"] == TRACKS[1]
p.terminate(); p.wait(5)
print("11. same-context play: walk from here (no restart, no 15 s wait), prev for a short way back, retry no-op, the card names the target OK")

# 12. AM-111: a box that HAS been logged in and lands on needs-pair (the
#     child started before the Wi-Fi, 2026-11-29) restarts the child until the
#     session is back; a box never logged in keeps its honest needs-pair
assert os.path.exists(os.path.join(data, "vibb", "session-seen")), \
    "a logged-in child marks the data dir"
os.environ["VIBB_SOLOIST_RELOGIN_S"] = "0.5,1"
FAKE.logged_in = False
try:
    # 12a. never logged in: needs-pair, and no restarts
    p, base, data = start_sidecar()
    wait_state(base, "needs-pair")
    gen0 = get(base, "/soloist/health")[1]["gen"]
    time.sleep(2.5)
    h = get(base, "/soloist/health")[1]
    assert h["state"] == "needs-pair" and h["gen"] == gen0, h
    assert "session not restored" not in open(p.logpath).read()
    p.terminate(); p.wait(5)
    # 12b. been logged in: retries on the ladder, back to ok once it can log in
    seen = tempfile.mkdtemp()
    os.makedirs(os.path.join(seen, "vibb"))
    open(os.path.join(seen, "vibb", "session-seen"), "w").write("x\n")
    p, base, data = start_sidecar(data=seen)
    wait_state(base, "starting")   # AM-131: a box that HAS been logged in is coming
    t0 = time.monotonic()
    while "retry 2" not in open(p.logpath).read() and time.monotonic() - t0 < 8:
        time.sleep(0.1)
    log = open(p.logpath).read()
    assert "restarting soloist (session not restored, retry 1)" in log, log[-1500:]
    assert "retry 2 in 1s" in log, log[-1500:]                    # the ladder climbs
    FAKE.logged_in = True
    wait_state(base, "ok", timeout=10)
    log = open(p.logpath).read()
    assert "restarting soloist (session not restored, retry 2)" in log, log[-1500:]
    # back on a session: the ladder resets and nothing restarts any more
    gen1 = get(base, "/soloist/health")[1]["gen"]
    time.sleep(1.5)
    h = get(base, "/soloist/health")[1]
    assert h["state"] == "ok" and h["gen"] == gen1, h
    p.terminate(); p.wait(5)
    # 12c. AM-131: "starting" only for the first VIBB_SOLOIST_RELOGIN_STARTING
    #      retries, then honestly needs-pair (the ladder goes on)
    os.environ["VIBB_SOLOIST_RELOGIN_STARTING"] = "2"
    FAKE.logged_in = False
    seen2 = tempfile.mkdtemp()
    os.makedirs(os.path.join(seen2, "vibb"))
    open(os.path.join(seen2, "vibb", "session-seen"), "w").write("x\n")
    p, base, data = start_sidecar(data=seen2)
    wait_state(base, "starting")
    wait_state(base, "needs-pair", timeout=15)
    log = open(p.logpath).read()
    assert "retry 2)" in log and "retry 3 in" in log, log[-1500:]
    p.terminate(); p.wait(5)
    os.environ.pop("VIBB_SOLOIST_RELOGIN_STARTING", None)
    # 12d. AM-131: a long ladder step is cut short by a tap
    #      (POST /soloist/relogin) and by the network coming up
    os.environ["VIBB_SOLOIST_RELOGIN_S"] = "60"
    route = os.path.join(tempfile.mkdtemp(), "route")
    HDR = "Iface\tDestination\tGateway\tFlags\n"
    open(route, "w").write(HDR)                       # no default route yet
    os.environ["VIBB_NET_ROUTE"] = route
    p, base, data = start_sidecar(data=seen2)
    t0 = time.monotonic()
    while "retry 1 in 60s" not in open(p.logpath).read() and time.monotonic() - t0 < 15:
        time.sleep(0.1)
    assert get(base, "/soloist/health")[1]["state"] == "starting"
    open(route, "w").write(HDR + "wlan0\t00000000\t0101A8C0\t0003\n")
    t0 = time.monotonic()
    while "retry 1 — network up" not in open(p.logpath).read() and time.monotonic() - t0 < 6:
        time.sleep(0.1)
    log = open(p.logpath).read()
    assert "restarting soloist (session not restored, retry 1 — network up)" in log, log[-1500:]
    t0 = time.monotonic()
    while "retry 2 in 60s" not in open(p.logpath).read() and time.monotonic() - t0 < 15:
        time.sleep(0.1)
    assert post(base, "/soloist/relogin", {})[1]["kicked"] is True
    t0 = time.monotonic()
    while "retry 2 — a tap" not in open(p.logpath).read() and time.monotonic() - t0 < 6:
        time.sleep(0.1)
    assert "restarting soloist (session not restored, retry 2 — a tap)" in open(p.logpath).read()
    FAKE.logged_in = True
    wait_state(base, "ok", timeout=15)
    assert post(base, "/soloist/relogin", {})[1]["kicked"] is False   # nothing pending
    p.terminate(); p.wait(5)
finally:
    FAKE.logged_in = True
    os.environ.pop("VIBB_SOLOIST_RELOGIN_S", None)
    os.environ.pop("VIBB_SOLOIST_RELOGIN_STARTING", None)
    os.environ.pop("VIBB_NET_ROUTE", None)
print("12. AM-111/131: needs-pair after a login restarts the child until the session is back; never-logged-in stays put OK")

# 13. AM-134: a fresh Soloist goes to volume 100 by itself on its first
#     context (the Zero, three captures 2026-12-03). Under the shroud that
#     played the walk out loud; without one the level simply stayed at 100
p, base, data = start_sidecar()
wait_state(base, "ok")
assert post(base, "/player/volume", {"volume": 65})[1]["ok"]
FAKE.jump_volume = 100
FAKE.received.clear()
# (a context the fake does not already hold: a NEW one is what a fresh child loads)
assert post(base, "/player/play", {"uri": CTX + "q", "skip_to_uri": TRACKS[2], "position": 30000})[1]["ok"]
vols = [m["volume"] for m in FAKE.received if m["command"] == "set_volume"]
assert vols[0] == 0 and vols[-1] == 65, vols
assert vols.count(0) == 2, f"the jump under the shroud must be put back to 0 once: {vols}"
names = [m["command"] for m in FAKE.received]
assert names.index("set_volume", 1) < names.index("skip_next"), "silenced again before the walk is heard"
time.sleep(0.3)
assert FAKE.volume == 65 and get(base, "/status")[1]["volume"] == 65
log = open(p.logpath).read()
assert "volume: the engine went to 100 by itself — put back to 0" in log, log[-1200:]
# no shroud (a plain play of a context): the level is the box's, not 100
FAKE.jump_volume = 100
FAKE.received.clear()
assert post(base, "/player/play", {"uri": CTX + "x"})[1]["ok"]
time.sleep(0.5)
assert FAKE.volume == 65, f"a plain first play stayed at {FAKE.volume}"
assert "put back to 65" in open(p.logpath).read()
# the box's own volume press inside the hold's tail is obeyed, not reverted
assert post(base, "/player/volume", {"volume": 50})[1]["ok"]
time.sleep(0.3)
assert FAKE.volume == 50
n = open(p.logpath).read().count("by itself")
# ... and after the tail the engine's volume is its own again (a phone)
os.environ["VIBB_SOLOIST_VOL_HOLD_S"] = "0.3"
p.terminate(); p.wait(5)
p, base, data = start_sidecar()
wait_state(base, "ok")
assert post(base, "/player/play", {"uri": CTX + "z"})[1]["ok"]
time.sleep(0.6)
FAKE.volume = 80
FAKE.send({"type": "volume_changed", "volume": 80})
time.sleep(0.4)
assert FAKE.volume == 80 and get(base, "/status")[1]["volume"] == 80, "a phone's volume is fought after the hold"
p.terminate(); p.wait(5)
os.environ.pop("VIBB_SOLOIST_VOL_HOLD_S", None)
print("13. AM-134: Soloist's own jump to 100 is put back, shrouded or not; the box's press and a phone are obeyed OK")

# 14. AM-162: the level the shroud gives back is the one the box just SET,
#     not the one the engine last REPORTED. Soloist answers set_volume with
#     command_result first and volume_changed after; a start that follows
#     a volume press at once read the mirror before the event had arrived,
#     shrouded from the old level and "restored" it (section 13 above
#     failed one run in four on exactly this: [0, 0, 0], the 65 never sent)
p, base, data = start_sidecar()
wait_state(base, "ok")
assert post(base, "/player/volume", {"volume": 20})[1]["ok"]
time.sleep(0.3)
FAKE.volume_event_delay_s = 0.4       # the event trails its command_result
FAKE.received.clear()
assert post(base, "/player/volume", {"volume": 65})[1]["ok"]
assert post(base, "/player/play", {"uri": CTX + "v", "skip_to_uri": TRACKS[2], "position": 30000})[1]["ok"]
FAKE.volume_event_delay_s = 0.0
vols = [m["volume"] for m in FAKE.received if m["command"] == "set_volume"]
assert vols[0] == 65 and vols[1] == 0 and vols[-1] == 65, \
    f"the shroud must give back the level the box set, not the stale 20: {vols}"
time.sleep(0.6)
assert FAKE.volume == 65 and get(base, "/status")[1]["volume"] == 65, FAKE.volume
log = open(p.logpath).read()
assert "volume shroud lifted — back to 65" in log, log[-800:]
assert log.count("-> 65") >= 1, "the level change is still journalled (AM-126)"
p.terminate(); p.wait(5)
print("14. AM-162: a start right after a volume press gives back the NEW level OK")

print("\nall soloist_sidecar checks passed")
