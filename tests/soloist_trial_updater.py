#!/usr/bin/env python3
"""AM-164 — root's side of a build on trial: pi/vibb/soloist_update.py
against the fake CDN of tests/soloist_updater.py and a fake sidecar that
gives the verdict the real one would (tests/soloist_trial.py pins that
side), and the daemon's kick.

  U1  a first install (no soloist.prev): no trial
  U2  an install over a previous build: trial {etag, version, prev_version,
      since} — exactly those keys; no verdict yet -> nothing happens
  U3  "passed": the trial is over, the build stays, nothing is swapped
  U4  "failed": soloist.prev is back (never a moment without a binary),
      the rejected build is kept aside, rejected [{etag, version, at, why}],
      the sidecar is told; the same etag is not installed again
  U5  after a rollback automatic installs are held 7 days; the button
      overrides the hold — but not a rejection by etag
  U6  an URGENT installed build (<= 7 days) lifts the hold, and gives a
      rejected etag ONE more try — never a loop; an EXPIRED one takes the
      CDN's build whatever its record, and then there is nothing to go back
      to: one line, the build stays, and the next build is fetched at once
  U7  no soloist.prev: no rollback, one line
  U8  a rollback is never rolled back; a verdict for a settled trial only
      makes the sidecar read the file again
  U9  rejected keeps the last 5, newest last; the hold ends after its days
  U10 every run of the unit settles first; a run that rolled back does not
      go on to download
  U11 the daemon: a verdict in the sidecar's /status starts the unit, once
      per cooldown, for as long as it stands; nothing to remember across a
      restart; never under go-librespot
"""
import io
import json
import os
import sys
import tarfile
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
os.environ["VIBB_STATE"] = TMP
os.environ["VIBB_RUN"] = TMP
os.environ["VIBB_CACHE"] = tempfile.mkdtemp()
os.environ["VIBB_SETTINGS"] = os.path.join(TMP, "se.json")
os.environ["VIBB_LIBRARY"] = os.path.join(TMP, "lib.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(TMP, "api-token")
os.environ["VIBB_SOLOIST_UPDATE_STATE"] = os.path.join(TMP, "update.json")
os.environ["VIBB_GO_UNIT"] = "vibb-soloistd"
os.environ.pop("VIBB_SOLOIST_ROLLBACK_HOLD_DAYS", None)
sys.path.insert(0, os.path.join(REPO, "pi"))
from vibb import soloist_update as U  # noqa: E402
U.STAGE_DAYS = 0     # the weekly staging (AM-163) has its own tests; U5 turns it on once

assert U.ROLLBACK_HOLD_DAYS == 7 and U.REJECTED_KEEP == 5


def make_archive(version):
    script = f"#!/bin/sh\necho 'soloist {version} build 1788264113 (20260904)'\n".encode()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        ti = tarfile.TarInfo("soloist"); ti.size = len(script); ti.mode = 0o755
        tf.addfile(ti, io.BytesIO(script))
    return buf.getvalue()


CDN = {"body": b"", "etag": "", "hits": []}


def cdn(version, etag):
    CDN["body"], CDN["etag"] = make_archive(version), etag
    CDN["hits"].clear()


class Cdn(BaseHTTPRequestHandler):
    def do_GET(self):
        body = CDN["body"]
        inm, rng = self.headers.get("If-None-Match"), self.headers.get("Range")
        CDN["hits"].append((inm, rng))
        if inm and inm == CDN["etag"]:
            self.send_response(304); self.end_headers(); return
        start, end, code = 0, len(body) - 1, 200
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start = int(a); end = int(b) if b else end; code = 206
        chunk = body[start:end + 1]
        self.send_response(code)
        self.send_header("ETag", CDN["etag"])
        self.send_header("Content-Length", str(len(chunk)))
        self.send_header("x-amz-checksum-crc32c", U.crc32c_b64(U.crc32c(body)))
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(body)}")
        self.end_headers()
        self.wfile.write(chunk)

    def log_message(self, *a):
        pass


# the sidecar: its health (state, days_left, the witness's `trial`) and what
# it is told. Like the real one it reads the updater's state file when told.
HEALTH = {"state": "ok", "days_left": 12, "trial": None}
TOLD = []


def _reread():
    t = U.state().get("trial")
    cur = HEALTH["trial"]
    if not t:
        HEALTH["trial"] = None
    elif not cur or cur.get("etag") != t["etag"]:
        HEALTH["trial"] = {"etag": t["etag"], "verdict": None, "why": None}


class Side(BaseHTTPRequestHandler):
    def do_POST(self):
        TOLD.append(self.path)
        if SIDE["deaf"]:
            self.send_response(503); self.end_headers(); return
        _reread()
        self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers()
        self.wfile.write(b"{}")

    def do_GET(self):
        out = json.dumps(HEALTH).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(out))); self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


SIDE = {"deaf": False}
srv = ThreadingHTTPServer(("127.0.0.1", 0), Cdn)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}/soloist.tar.gz"
side = ThreadingHTTPServer(("127.0.0.1", 0), Side)
threading.Thread(target=side.serve_forever, daemon=True).start()
U.SIDECAR = f"http://127.0.0.1:{side.server_address[1]}"
U.clock_trusted = lambda: True
U._busy = lambda: None
LOGS = []
U.log = lambda m: LOGS.append(m)
BIN = os.path.join(TMP, "bin", "soloist"); os.makedirs(os.path.dirname(BIN))
PREV, ASIDE = BIN + ".prev", BIN + ".rejected"


def run():
    return U.update(URL, BIN, budget_s=30)


def installed():
    return open(BIN).read().split("'")[1].split()[1]       # the version in the script


def verdict(v, why="2 starts in a row did not sound, the network up — the last: still buffering at 0 ms"):
    HEALTH["trial"] = {"etag": U.state()["trial"]["etag"], "verdict": v, "why": why}


def fail_and_settle():
    verdict("failed")
    return U.settle_trial(BIN)


def logged(text):
    return [m for m in LOGS if text in m]


# ---- U1: a first install ------------------------------------------------------------
cdn("1.0", '"e1"')
r = run()
assert r["result"] == "updated" and installed() == "1.0" and not os.path.exists(PREV), r
st = U.state()
assert "trial" not in st and "prev" not in st, st
assert not logged("trial begins")
assert U.settle_trial(BIN) is None
print("U1. a first install has nothing to go back to: no trial OK")

# ---- U2: an install over a previous build -> on trial -------------------------------
cdn("2.0", '"e2"')
t0 = time.time()
r = run()
assert r["result"] == "updated" and installed() == "2.0" and "1.0" in open(PREV).read(), r
st = U.state()
assert set(st["trial"]) == {"etag", "version", "prev_version", "since"}, st["trial"]
assert st["trial"]["etag"] == '"e2"' and "soloist 2.0" in st["trial"]["version"] \
    and "soloist 1.0" in st["trial"]["prev_version"] and t0 <= st["trial"]["since"] <= time.time()
assert st["prev"]["etag"] == '"e1"' and st["prev"]["session"] is True \
    and abs(st["prev"]["expires_at"] - (time.time() + 12 * 86400)) < 60, st["prev"]
assert len(logged("trial begins: soloist 2.0")) == 1 and "soloist 1.0" in logged("trial begins")[0]
assert TOLD[-1] == "/soloist/updated" and HEALTH["trial"]["etag"] == '"e2"'
assert U.settle_trial(BIN) is None and U.state()["trial"]["etag"] == '"e2"', "no verdict: still on trial"
print("U2. an install over a previous build: trial {etag, version, prev_version, since} OK")

# ---- U3: passed ---------------------------------------------------------------------
verdict("passed", "spotify:playlist:p sounded 3 s after its start")
TOLD.clear()
assert U.settle_trial(BIN) == "passed"
st = U.state()
assert "trial" not in st and "prev" not in st and "rejected" not in st and st["etag"] == '"e2"', st
assert installed() == "2.0" and os.path.exists(PREV) and not os.path.exists(ASIDE)
assert TOLD == ["/soloist/trial"] and HEALTH["trial"] is None
assert U.settle_trial(BIN) is None
print("U3. passed: the trial is over, the build stays, nothing swapped OK")

# ---- U4: failed -> rolled back ------------------------------------------------------
cdn("3.0", '"e3"')
assert run()["result"] == "updated" and installed() == "3.0" and U.state()["trial"]["etag"] == '"e3"'
TOLD.clear(); LOGS.clear()
t0 = time.time()
assert fail_and_settle() == "rolled-back"
assert installed() == "2.0", "the previous build is the installed one again"
assert "3.0" in open(ASIDE).read() and not os.path.exists(PREV), "the rejected build is kept aside"
st = U.state()
assert "trial" not in st and "prev" not in st, st
assert st["etag"] == '"e2"' and "soloist 2.0" in st["version"], "the state names the build that runs"
assert len(st["rejected"]) == 1 and set(st["rejected"][0]) == {"etag", "version", "at", "why"}, st["rejected"]
rj = st["rejected"][0]
assert rj["etag"] == '"e3"' and "soloist 3.0" in rj["version"] and t0 <= rj["at"] <= time.time() \
    and "still buffering" in rj["why"], rj
assert TOLD == ["/soloist/trial"], "the sidecar is told (it restarts the child)"
assert len(LOGS) == 1 and LOGS[0].startswith("rolled back to soloist 2.0") \
    and "soloist 3.0" in LOGS[0] and "held until" in LOGS[0] and "soloist.rejected" in LOGS[0], LOGS
# the same etag is not installed again — with 12 days left the days rule wants it
CDN["hits"].clear()
r = run()
assert r["result"] == "not-yet" and "rejected on this box" in r["why"] and installed() == "2.0", r
assert all(h[1] == "bytes=0-0" for h in CDN["hits"]), f"only the 1-byte check: {CDN['hits']}"
assert "trial" not in U.state() and len(U.state()["rejected"]) == 1, "a skipped run keeps the record"
print("U4. failed: prev back, the rejected build aside, recorded, sidecar told; the etag stays out OK")

# ---- U5: the hold, and the button ---------------------------------------------------
cdn("4.0", '"e4"')
HEALTH.update(days_left=50)
r = run()
assert r["result"] == "not-yet" and "install held until" in r["why"] and "soloist 3.0" in r["why"], r
assert installed() == "2.0"
# with the weekly staging on, a held build is FETCHED for the app to show
# (AM-163) — and still not installed
U.STAGE_DAYS = 7
r = run()
assert r["result"] == "staged" and installed() == "2.0", r
assert U.state()["staged"]["etag"] == '"e4"' and "trial" not in U.state()
U.STAGE_DAYS = 0
U.ask()                                        # the owner's own press overrides the hold
r = run()
assert r["result"] == "updated" and installed() == "4.0" and U.state()["trial"]["etag"] == '"e4"', r
assert [x["etag"] for x in U.state()["rejected"]] == ['"e3"'], "an install keeps the record"
assert not U.asked()
assert fail_and_settle() == "rolled-back" and installed() == "2.0"
assert [x["etag"] for x in U.state()["rejected"]] == ['"e3"', '"e4"'], "newest last"
U.ask()                                        # ... but a build rejected by etag stays rejected
r = run()
assert r["result"] == "not-yet" and "rejected on this box" in r["why"] and installed() == "2.0", r
U._ask_done()
print("U5. a week's hold on automatic installs; the button overrides it, not a rejected etag OK")

# ---- U6: urgent, and expired --------------------------------------------------------
cdn("5.0", '"e5"')
HEALTH.update(days_left=8)
assert run()["result"] == "not-yet", "8 days left is not urgent: held"
HEALTH.update(days_left=7)
r = run()
assert r["result"] == "updated" and installed() == "5.0", f"an expiring build is worse than a new try: {r}"
assert logged("the hold after the rollback does not apply")
assert fail_and_settle() == "rolled-back" and installed() == "2.0"
r = run()                                      # e5, rejected once, the installed build still urgent
assert r["result"] == "updated" and installed() == "5.0" and logged("one more try"), r
assert fail_and_settle() == "rolled-back" and installed() == "2.0"
assert [x["etag"] for x in U.state()["rejected"]] == ['"e3"', '"e4"', '"e5"', '"e5"']
for _ in range(3):                             # ... and that was the one: no loop
    r = run()
    assert r["result"] == "not-yet" and "rejected on this box" in r["why"] and installed() == "2.0", r
HEALTH.update(state="expired", days_left=None)  # nothing left: a build that may not play beats none
r = run()
assert r["result"] == "updated" and installed() == "5.0" and logged("has nothing left"), r
assert U.state()["prev"]["expires_at"] <= time.time(), "the build it replaced had expired"
LOGS.clear(); TOLD.clear()
assert fail_and_settle() == "kept"
assert installed() == "5.0" and "2.0" in open(PREV).read(), "nothing to go back to: nothing is swapped"
st = U.state()
assert "trial" not in st and st["etag"] == '"e5"' and st["trial_failed"]["etag"] == '"e5"', st
assert len(LOGS) == 1 and LOGS[0].startswith("nothing to go back to (the previous build soloist 2.0") \
    and "has expired" in LOGS[0] and "stays installed" in LOGS[0], LOGS
assert TOLD == ["/soloist/trial"] and HEALTH["trial"] is None
assert U.settle_trial(BIN) is None and len(LOGS) == 1, "said once; the trial is over"
assert run()["result"] == "current"
HEALTH.update(state="ok", days_left=88)        # the build that stayed is fresh, and does not play
cdn("6.0", '"e6"')
r = run()
assert r["result"] == "updated" and installed() == "6.0", f"the next build is fetched at once: {r}"
assert logged("failed its trial and there was nothing to go back to")
assert "trial_failed" not in U.state() and U.state()["trial"]["etag"] == '"e6"'
print("U6. urgent lifts the hold and gives a rejected etag one more try, no loop; expired: "
      "installed anyway, nothing to go back to, said once, next build fetched OK")

# ---- U7: no soloist.prev ------------------------------------------------------------
os.remove(PREV)
LOGS.clear()
assert fail_and_settle() == "kept" and installed() == "6.0"
assert len(LOGS) == 1 and LOGS[0].startswith("nothing to go back to (no previous binary)"), LOGS
assert "trial" not in U.state() and [x["etag"] for x in U.state()["rejected"]][-1] == '"e5"', \
    "a build that stays is not in `rejected`"
print("U7. no soloist.prev: no rollback, one line OK")

# ---- U8: no rollback of a rollback --------------------------------------------------
cdn("7.0", '"e7"')
assert run()["result"] == "updated" and U.state()["trial"]["etag"] == '"e7"'   # (the stuck e6 is replaced)
SIDE["deaf"] = True                            # the sidecar misses the notify
assert fail_and_settle() == "rolled-back" and installed() == "6.0"
assert HEALTH["trial"]["verdict"] == "failed", "it still shows its verdict"
before = (installed(), open(ASIDE).read(), json.dumps(U.state(), sort_keys=True))
SIDE["deaf"] = False
TOLD.clear(); LOGS.clear()
assert U.settle_trial(BIN) is None, "the build that came back is not on trial"
assert (installed(), open(ASIDE).read(), json.dumps(U.state(), sort_keys=True)) == before
assert TOLD == ["/soloist/trial"] and HEALTH["trial"] is None and not LOGS, \
    "a verdict for a settled trial: the sidecar is told again, nothing else"
assert not os.path.exists(PREV), "nothing left to roll back to"
print("U8. a rollback is never rolled back; a stale verdict only re-syncs the sidecar OK")

# ---- U9: the last 5, newest last; the hold runs out ---------------------------------
st = U.state()
assert [x["etag"] for x in st["rejected"]] == ['"e3"', '"e4"', '"e5"', '"e5"', '"e7"'], st["rejected"]
cdn("8.0", '"e8"')
HEALTH.update(days_left=3)
assert run()["result"] == "updated" and fail_and_settle() == "rolled-back"
etags = [x["etag"] for x in U.state()["rejected"]]
assert etags == ['"e4"', '"e5"', '"e5"', '"e7"', '"e8"'], etags
cdn("9.0", '"e9"')
HEALTH.update(days_left=40)
assert "install held until" in run()["why"]
st = U.state()
st["rejected"][-1]["at"] = time.time() - 7 * 86400 - 60
U._save(st)
r = run()
assert r["result"] == "updated" and installed() == "9.0", f"the hold is over after 7 days: {r}"
print("U9. rejected keeps the last 5, newest last; after 7 days automatic installs go on OK")

# ---- U10: the unit settles first ----------------------------------------------------
CALLS = []
real_update = U.update
U.update = lambda **k: CALLS.append(k) or {"result": "current"}
U.BIN = BIN
U.settle_trial.__defaults__ = (BIN,)
verdict("failed")
assert U.main([]) == 0 and installed() == "6.0" and CALLS == [], \
    "a run that rolled back does not go on to download"
assert U.main([]) == 0 and CALLS == [{"force": False}], "any other run goes on as before"
# a swap that cannot be made (a full disk) is said, and the check still runs
CALLS.clear(); LOGS.clear()
real_settle = U.settle_trial


def _full_disk():
    raise OSError(28, "No space left on device")


U.settle_trial = _full_disk
assert U.main([]) == 0 and CALLS == [{"force": False}]
assert len(LOGS) == 1 and "could not be carried out" in LOGS[0] and "No space left" in LOGS[0], LOGS
U.settle_trial = real_settle
U.update = real_update
print("U10. every run settles a waiting verdict first; a rollback ends the run OK")

# ---- U11: the daemon's kick ---------------------------------------------------------
import daemon  # noqa: E402
from vibb import paths  # noqa: E402

DLOG, RUNS = [], []
daemon.log = lambda m: DLOG.append(m)
daemon.subprocess.run = lambda args, **k: RUNS.append(list(args)) or None
ENGINE = {"st": {"spotify_state": "ok"}}
daemon.go_status = lambda **_k: dict(ENGINE["st"])


def kicked(n, what):
    for _ in range(50):
        if len(RUNS) >= n:
            break
        time.sleep(0.02)
    time.sleep(0.1)
    assert RUNS == [["systemctl", "start", "--no-block", "vibb-soloist-update.service"]] * n, (what, RUNS)


assert daemon._engine_state() == "ok"
kicked(0, "no verdict: no kick")
ENGINE["st"] = {"spotify_state": "ok", "spotify_trial": "failed"}
assert daemon._engine_state() == "ok"
kicked(1, "a verdict starts the unit")
assert any("failed" in m and "previous build back" in m for m in DLOG), DLOG
for _ in range(5):
    daemon._engine_state()                     # /status asks every second
kicked(1, "once per cooldown")
daemon._TRIAL_KICK["at"] = float("-inf")       # = a daemon that just restarted: nothing remembered,
daemon._engine_state()                         #   and nothing needed — the verdict still stands
kicked(2, "the verdict stands: kicked again")
daemon._TRIAL_KICK["at"] = float("-inf")
ENGINE["st"] = {"spotify_state": "ok", "spotify_trial": "passed"}
daemon._engine_state()
kicked(3, "a pass is carried out too")
daemon._TRIAL_KICK["at"] = float("-inf")
ENGINE["st"] = {"spotify_state": "ok"}
daemon._engine_state()
kicked(3, "settled: no more kicks")
paths.GO_UNIT = "go-librespot"
ENGINE["st"] = {"spotify_state": "ok", "spotify_trial": "failed"}
daemon._engine_state()
kicked(3, "never under go-librespot")
print("U11. the daemon starts the unit on a verdict, once per cooldown, as long as it stands OK")

print("\nall soloist_trial_updater checks passed")
