#!/usr/bin/env python3
"""AM-164 — the witness: the REAL pi/soloistd.py with a Soloist build ON
TRIAL (the updater's state file says so), against the fake Soloist told to
misbehave the way a bad build does. The sidecar only gives the verdict; the
swap is root's (tests/soloist_trial_updater.py).

  T1  no trial in the state file: nothing is watched, nothing is said
  T2  a start that really plays (playing, the position running, the stream
      on our node) -> PASSED, in /soloist/health and /status; it survives a
      restart of the sidecar; gone when the updater has settled it (and no
      child restart for a pass)
  T3  playing with NO stream to be found: proves nothing — a pass needs the
      binding, and a stream we cannot see is not a failure either
  T4  one start that buffers forever is a slow evening, not a verdict; the
      next one plays -> PASSED
  T5  two silent starts in a row (one buffering, one "playing" at 0) ->
      FAILED — across a restart of the sidecar between them; the updater
      rolls back (the state file says so) -> the child is restarted AT
      ONCE; the build that came back is not on trial
  T6  the same two silent starts with the network down: nothing
  T7  the kid's own pause ends the watch; the box's own resume (the play
      button) is a start like any other; a child that dies right after a
      start counts as a silent start
  T8  the binary swapped under a RUNNING child: what that old child plays
      proves nothing; after its restart the trial is live
  T9  a warm pass (into the null sink) is not a start: no verdict
  T10 the build cannot be brought up — no session, restart after restart:
      with the network down nothing; on a box whose previous build had no
      session nothing; with both -> FAILED. A child that exits again and
      again -> FAILED.
"""
import json
import os
import shutil
import signal
import socket
import sys
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tests"))
sys.path.insert(0, os.path.join(REPO, "pi"))
from soloist_fakes import (TMP, CTX, TRACKS, FAKE, BIN, start_sidecar, get, post,  # noqa: E402
                           wait_state, graph, install_pw_dump, PWD_FILE)

ST = os.path.join(TMP, "soloist-update.json")
ROUTE = os.path.join(TMP, "route")
START_S, DOWN_S = 3.0, 3.0

# "the network": a route table the test owns and a port that answers
_probe = socket.socket(); _probe.bind(("127.0.0.1", 0)); _probe.listen(16)


def _answer():
    while True:
        try:
            c, _ = _probe.accept()
            c.close()
        except OSError:
            return


threading.Thread(target=_answer, daemon=True).start()
os.environ.update(
    VIBB_SOLOIST_UPDATE_STATE=ST, VIBB_NET_ROUTE=ROUTE,
    VIBB_SOLOIST_TRIAL_PROBE=f"127.0.0.1:{_probe.getsockname()[1]}",
    VIBB_SOLOIST_TRIAL_START_S=str(START_S), VIBB_SOLOIST_TRIAL_POLL_S="0.4",
    VIBB_SOLOIST_TRIAL_DOWN_S=str(DOWN_S), VIBB_SOLOIST_TRIAL_TICK_S="0.3",
    VIBB_SOLOIST_TRIAL_PROBE_EVERY_S="1", VIBB_SOLOIST_RELOGIN_S="0.5,0.5")


def net(up):
    rows = "Iface\tDestination\tGateway\tFlags\n"
    rows += "wlan0\t0001A8C0\t00000000\t0001\n"
    if up:
        rows += "wlan0\t00000000\t0101A8C0\t0003\n"
    open(ROUTE, "w").write(rows)


def on_trial(etag, session=True, rejected=None):
    """What the updater writes (pi/vibb/soloist_update.py): the frozen shapes."""
    st = {"etag": etag, "version": f"soloist 2.0 {etag}"}
    if etag:
        st["trial"] = {"etag": etag, "version": f"soloist 2.0 {etag}",
                       "prev_version": "soloist 1.4", "since": time.time()}
        st["prev"] = {"etag": "old", "version": "soloist 1.4", "session": session,
                      "expires_at": time.time() + 40 * 86400}
    if rejected:
        st["rejected"] = rejected
    tmp = ST + ".tmp"
    open(tmp, "w").write(json.dumps(st))
    os.replace(tmp, ST)


def view(base):
    return get(base, "/soloist/health")[1]["trial"]


def fresh_fake():
    FAKE.status, FAKE.context, FAKE.idx = "idle", None, 0
    FAKE.stuck, FAKE.logged_in, FAKE.clock = None, True, True
    FAKE.received.clear()


def wait_verdict(base, want, timeout, what):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = view(base)
        if v and v["verdict"] == want:
            return v
        time.sleep(0.1)
    raise AssertionError(f"{what}: {view(base)}\n--- log ---\n{open(P.logpath).read()[-3000:]}")


def wait_log(text, timeout, n=1):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if open(P.logpath).read().count(text) >= n:
            return
        time.sleep(0.1)
    raise AssertionError(f"never logged {n} x {text!r}:\n{open(P.logpath).read()[-3000:]}")


def up(**kw):
    global P
    P, base, data = start_sidecar(**kw)
    return base, data


def down():
    P.terminate(); P.wait(5)
    return open(P.logpath).read()


net(True)
install_pw_dump(1)                 # the stream sits on the bench node: bound

# ---- T1: no trial -------------------------------------------------------------------
fresh_fake()
on_trial(None)
base, data = up()
wait_state(base, "ok")
assert view(base) is None
post(base, "/player/play", {"uri": CTX}); time.sleep(1.5)
assert view(base) is None and "spotify_trial" not in get(base, "/status")[1]
assert not any(m["command"] == "get_state" for m in FAKE.received[2:]), \
    "no trial: the engine is never asked anything extra"
log = down()
assert "trial:" not in log, log[-800:]
print("T1. no trial: nothing watched, nothing said OK")

# ---- T2: a start that really plays -> PASSED ----------------------------------------
fresh_fake()
on_trial("e-good")
base, data = up()
wait_state(base, "ok")
v = view(base)
assert v["etag"] == "e-good" and v["verdict"] is None and v["active"] is True and v["silent"] == 0, v
assert "spotify_trial" not in get(base, "/status")[1], "on trial is not a verdict"
gen0 = get(base, "/soloist/health")[1]["gen"]
post(base, "/player/play", {"uri": CTX})
v = wait_verdict(base, "passed", START_S + 3, "a real play passes")
assert "sounded" in v["why"] and "vibb_bench_node" in v["why"], v
assert get(base, "/status")[1]["spotify_trial"] == "passed"
log = down()
assert log.count("trial: PASSED") == 1 and "FAILED" not in log, log[-800:]
fresh_fake()
base, data = up(data=data)                     # the sidecar restarts before root settled it
wait_state(base, "ok")
assert view(base)["verdict"] == "passed" and get(base, "/status")[1]["spotify_trial"] == "passed", \
    "the verdict outlives the process"
gen0 = get(base, "/soloist/health")[1]["gen"]
on_trial(None)                                 # the updater: trial over, the build stays
code, r = post(base, "/soloist/trial")
assert code == 200 and r["trial"] is None, r
time.sleep(0.5)
h = get(base, "/soloist/health")[1]
assert h["trial"] is None and h["gen"] == gen0, "a pass restarts nothing"
assert "spotify_trial" not in get(base, "/status")[1]
assert not os.path.exists(os.path.join(data, "vibb", "trial.json"))
down()
print("T2. a real play: PASSED, said once, survives a sidecar restart, gone when settled OK")

# ---- T3: playing, but no stream to be found: proves nothing -------------------------
fresh_fake()
on_trial("e-nostream")
open(PWD_FILE, "w").write(json.dumps([o for o in graph(1) if o["id"] not in (9, 20)]))
base, data = up()
wait_state(base, "ok")
post(base, "/player/play", {"uri": CTX})
wait_log("proves nothing", START_S + 3)
v = view(base)
assert v["verdict"] is None and v["silent"] == 0, v
assert "stream bound: None" in open(P.logpath).read()
down()
install_pw_dump(1)
print("T3. playing with no stream in the graph: neither passed nor a silent start OK")

# ---- T4: one slow start is not a verdict --------------------------------------------
fresh_fake()
on_trial("e-slow")
base, data = up()
wait_state(base, "ok")
FAKE.stuck = "buffering"
t0 = time.monotonic()
post(base, "/player/play", {"uri": CTX})
wait_log("did not sound (still buffering at 0 ms", START_S + 3)
assert time.monotonic() - t0 >= START_S, "not before its 30 s (3 s here) are over"
v = view(base)
assert v["verdict"] is None and v["silent"] == 1, v
assert "1 of 2" in open(P.logpath).read()
FAKE.stuck = None
post(base, "/player/resume")                   # the play button: the box's own resume
v = wait_verdict(base, "passed", START_S + 3, "the next start plays")
assert "a resume sounded" in v["why"], v
log = down()
assert "FAILED" not in log
print("T4. one start that buffers forever: 1 of 2, the build stays; the next one plays -> PASSED OK")

# ---- T5: two silent starts in a row -> FAILED -> rolled back -> restart -------------
fresh_fake()
on_trial("e-bad")
base, data = up()
wait_state(base, "ok")
FAKE.stuck = "buffering"
post(base, "/player/play", {"uri": CTX})
wait_log("1 of 2", START_S + 3)
down()
fresh_fake()
base, data = up(data=data)                     # mid-trial: the sidecar restarts
wait_state(base, "ok")
v = view(base)
assert v["etag"] == "e-bad" and v["silent"] == 1 and v["verdict"] is None and v["active"], \
    f"the first silent start is remembered: {v}"
FAKE.stuck = "zero"                            # says playing; the position never leaves 0
post(base, "/player/play", {"uri": CTX})
v = wait_verdict(base, "failed", START_S + 3, "the second silent start fails the build")
assert "2 starts in a row did not sound" in v["why"] and "position stands at" in v["why"], v
assert get(base, "/status")[1]["spotify_trial"] == "failed"
log = open(P.logpath).read()
assert log.count("trial: FAILED") == 1 and "asking for soloist 1.4 back" in log
# root's side, done by the updater: the previous binary is back, the build is in `rejected`
h0 = get(base, "/soloist/health")[1]
on_trial(None, rejected=[{"etag": "e-bad", "version": "soloist 2.0 e-bad",
                          "at": time.time(), "why": v["why"]}])
FAKE.stuck = None
code, r = post(base, "/soloist/trial")
assert code == 200 and r["trial"] is None, r
for _ in range(60):
    h = get(base, "/soloist/health")[1]
    if h["gen"] == h0["gen"] + 1 and h["child"] not in (None, h0["child"]):
        break
    time.sleep(0.1)
else:
    raise AssertionError(f"no restart after the rollback: {h}")
wait_log("was rolled back — restarting on soloist 1.4 now", 2)
wait_state(base, "ok")
assert "spotify_trial" not in get(base, "/status")[1]
# no trial for the build that came back: silent starts are just silent starts
FAKE.stuck = "buffering"; time.sleep(0.5); FAKE.received.clear()
post(base, "/player/play", {"uri": CTX}); time.sleep(START_S + 1)
assert view(base) is None and "spotify_trial" not in get(base, "/status")[1]
assert not any(m["command"] == "get_state" for m in FAKE.received), "nobody is watching"
log = down()
assert log.count("trial: FAILED") == 1, "a rollback is never rolled back"
print("T5. two silent starts across a sidecar restart: FAILED; rolled back -> child "
      "restarted at once; the old build is not on trial OK")

# ---- T6: the network is down: silent starts prove nothing ---------------------------
fresh_fake()
on_trial("e-offline")
base, data = up()
wait_state(base, "ok")
net(False)
FAKE.stuck = "buffering"
post(base, "/player/play", {"uri": CTX})
wait_log("the network is not up: proves nothing", START_S + 3, 1)
post(base, "/player/play", {"uri": CTX})
wait_log("the network is not up: proves nothing", START_S + 3, 2)
v = view(base)
assert v["verdict"] is None and v["silent"] == 0, v
net(True)

# ---- T7: the kid's pause ends the watch; a child that dies after a start counts -----
said = open(P.logpath).read().count("proves nothing")
post(base, "/player/play", {"uri": CTX})
time.sleep(1.0)
post(base, "/player/pause")
time.sleep(START_S + 1)
v = view(base)
assert v["verdict"] is None and v["silent"] == 0, f"a start the kid paused proves nothing: {v}"
assert open(P.logpath).read().count("proves nothing") == said, "the watch ENDED at the pause — it did not run on and look"
# a second tap on the same card sends the engine nothing (the daemon's
# "already loaded" shortcut) — the play button does: the box's own resume
post(base, "/player/playpause")               # not playing -> a bare `play`
wait_log("the start of a resume did not sound (still buffering", START_S + 3)
v = view(base)
assert v["verdict"] is None and v["silent"] == 1, v
FAKE.stuck = None
FAKE.clock = False                            # playing, but not provably moving yet
post(base, "/player/play", {"uri": CTX})
os.kill(get(base, "/soloist/health")[1]["child"], signal.SIGKILL)
v = wait_verdict(base, "failed", START_S + 3, "a child that dies after a start is the second")
assert "the child exited rc=-9" in v["why"], v
down()
print("T6. the network down: two silent starts, no verdict OK")
print("T7. a paused start proves nothing; the box's own resume is a start; "
      "a child that dies after a start is a silent one OK")

# ---- T8: the binary swapped under a running child -----------------------------------
fresh_fake()
on_trial(None)
base, data = up()
wait_state(base, "ok")
shutil.copy2(BIN, BIN + ".new")
os.replace(BIN + ".new", BIN)                  # the updater's swap: a new inode
on_trial("e-swapped")
post(base, "/soloist/trial")                   # (the updater's notify)
v = view(base)
assert v["etag"] == "e-swapped" and v["active"] is False, f"the OLD child is not the build on trial: {v}"
post(base, "/player/play", {"uri": CTX}); time.sleep(START_S)
assert view(base)["verdict"] is None, "what the old child plays proves nothing"
post(base, "/player/output", {"device": "vibb_bench_node"})   # any restart: the new file runs
wait_state(base, "ok")
assert view(base)["active"] is True
FAKE.status = "idle"
post(base, "/player/play", {"uri": CTX})
wait_verdict(base, "passed", START_S + 3, "the restarted child is the build on trial")
down()
print("T8. the old child under a swapped binary proves nothing; after its restart the trial is live OK")

# ---- T9: a warm pass is not a start -------------------------------------------------
fresh_fake()
on_trial("e-warm")
install_pw_dump("follow", null=True)
base, data = up()
FAKE.cached_uris = set(TRACKS)                 # the cache holds the list: a short pass
wait_state(base, "ok")
code, r = post(base, "/cache/download", {"uri": CTX})
assert code == 202, (code, r)
for _ in range(600):
    h = get(base, "/soloist/health")[1]
    if h["warming"] is None and h["warm_last"]:
        break
    time.sleep(0.1)
assert h["warm_last"]["result"] == "done", h["warm_last"]
time.sleep(START_S + 1)
v = view(base)
assert v["verdict"] is None and v["silent"] == 0, f"a pass proves nothing either way: {v}"
log = down()
assert "trial: PASSED" not in log and "did not sound" not in log
install_pw_dump(1)
print("T9. a warm pass into the null sink: no verdict, no silent start OK")

# ---- T10: the build cannot be brought up --------------------------------------------
fresh_fake()
on_trial(None)
base, data = up()                              # this box HAS been logged in (session-seen)
wait_state(base, "ok")
down()
fresh_fake()
FAKE.logged_in = False                         # the new build does not restore the session
net(False)
on_trial("e-nologin")
base, data = up(data=data)
time.sleep(DOWN_S + 4)
h = get(base, "/soloist/health")[1]
assert h["gen"] >= 4, f"the relogin ladder restarted the child: {h['gen']}"
assert h["trial"]["verdict"] is None, f"offline: no session proves nothing: {h['trial']}"
net(True)
on_trial("e-nologin", session=False)           # ... and neither on a box that had no session
post(base, "/soloist/trial")
time.sleep(DOWN_S + 4)
assert view(base)["verdict"] is None, f"the previous build had no session either: {view(base)}"
on_trial("e-nologin", session=True)
post(base, "/soloist/trial")
v = wait_verdict(base, "failed", DOWN_S + 12, "no session, the network up, the old build had one")
assert "no session in" in v["why"] and "restarts of the child" in v["why"] \
    and "soloist 1.4 had one" in v["why"], v
assert get(base, "/status")[1]["spotify_trial"] == "failed"
down()
fresh_fake()
FAKE.logged_in = False                         # (the fake's socket outlives its child: a dead
on_trial("e-crash")                            #  child must not seem to log in through it)
base, data = up(mode="crash", data=data)       # exits 0.3 s after every start
v = wait_verdict(base, "failed", DOWN_S + 12, "a child that exits again and again")
assert "no session in" in v["why"], v
log = down()
assert log.count("trial: FAILED") == 1
print("T10. no session: nothing while offline, nothing without a session before the swap; "
      "with both -> FAILED; a crash loop -> FAILED OK")

print("\nall soloist_trial checks passed")
