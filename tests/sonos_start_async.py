#!/usr/bin/env python3
"""AM-147: a Spotify list started on a Sonos speaker answers at once.

Field 2026-12-04 07:35: the screen logged "play failed: timed out" (it
gives /play five seconds), the daemon logged the play a second later,
and the second press nine seconds on restarted the list. The hand-off
is ~6 s of SOAP inside the sidecar and /play waited for all of it; the
fields named the new list only at the END, and nothing stopped a second
press from running a second full transfer.

What must hold, against a fake sidecar whose /play can be HELD open
("still transferring") and a LIVE poller reading the speaker's state:

a. the answer comes back while the sidecar is still transferring
b. /status names the tapped list meanwhile — and the poller, which
   still measures the PREVIOUS session, writes no bookmark and adopts
   no index out of that mismatch
c. the same pick again during the transfer posts no second transfer
   (nor does a play/pause press: it is a pause)
d. a different pick supersedes cleanly: the older worker's answer does
   not clobber the newer one's state, and a pick that was only waiting
   never reaches the speaker
e. a worker failure (the speaker refuses, the sidecar is down) is
   journalled and the state is put back; the cheap refusals still come
   back in the answer itself
f. an output switch voids a start in flight
g. a start nobody ever answers for is given up by the poller
h. the callers that wait (hand-off to a new room, drift re-sync) still
   get the whole answer
"""
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k in ("VIBB_RUN", "VIBB_STATE", "VIBB_CACHE"):
    os.environ[k] = TMP
os.environ["VIBB_SETTINGS"] = os.path.join(TMP, "settings.json")
os.environ["VIBB_BT_FILE"] = os.path.join(TMP, "bt-headset")
os.environ["VIBB_BT_LOCKFILE"] = os.path.join(TMP, "bt.lock")
os.environ["VIBB_BT_KICK"] = os.path.join(TMP, "kick")
os.environ["VIBB_BT_QUIET"] = os.path.join(TMP, "quiet")
os.environ["VIBB_SONOS_POLL"] = "0.1"     # a poller that ticks often

sys.path.insert(0, os.path.join(REPO, "tests"))
import sonos_contract  # noqa: E402

FAKE = {"log": [], "arrived": [], "done": [], "hold": False,
        "gate": threading.Semaphore(0), "fail": False, "seq": 1,
        "state_gets": 0,
        "state": dict(sonos_contract.STATE_IDLE)}


class FakeSidecar(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        out = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):
        if self.path.startswith("/state"):
            FAKE["state_gets"] += 1
            self._send(200, FAKE["state"])
        else:
            self._send(404, {})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        FAKE["log"].append((self.path, body))
        if self.path != "/play":
            self._send(200, {"ok": True})
            return
        err = sonos_contract.check_play(body)
        if err:
            self._send(400, {"error": err})
            return
        FAKE["arrived"].append(body["uri"])
        if FAKE["hold"]:
            FAKE["gate"].acquire(timeout=30)   # "still transferring"
        if FAKE["fail"]:
            self._send(502, {"error": "speaker",
                             "detail": "SoCoUPnPException: 800"})
            return
        FAKE["done"].append(body["uri"])
        FAKE["seq"] += 1
        # the speaker now plays what was asked for, and says so
        FAKE["state"] = dict(
            sonos_contract.STATE_SHARE, uid=body["uid"], seq=FAKE["seq"],
            stale_s=0.2, track_spotify_uri=body["track_uri"],
            rel_s=float(body.get("start_s") or 0), dur_s=200.0,
            queue_len=3)
        self._send(200, {"ok": True, "uid": body["uid"],
                         "uri": body["uri"], "sought": True, "base": 1,
                         "queue_len": 3, "play_mode": "NORMAL"})

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeSidecar)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["VIBB_SONOS_API"] = f"http://127.0.0.1:{srv.server_port}"
sys.path.insert(0, os.path.join(REPO, "pi"))
import daemon  # noqa: E402
from vibb import renderer  # noqa: E402

LOGS = []
daemon.log = LOGS.append


def listing(*ids):
    return {"ready": True, "length": len(ids), "cached": len(ids),
            "complete": True, "stale": False, "tracks": [
                {"uri": f"spotify:track:{i}", "track": {
                    "name": f"Song {i}", "artist_names": ["Band"],
                    "album_cover_url": f"https://i.scdn.co/{i}"}}
                for i in ids]}


PL_OLD = "https://open.spotify.com/playlist/OLD"
PL_A = "https://open.spotify.com/playlist/AAA"
PL_B = "https://open.spotify.com/playlist/BBB"
PL_EMPTY = "https://open.spotify.com/playlist/EMPTY"
CTX_A = "spotify:playlist:AAA"
LISTINGS = {"spotify:playlist:OLD": listing("o1", "o2", "o3"),
            CTX_A: listing("a", "b", "c"),
            "spotify:playlist:BBB": listing("d", "e", "f"),
            "spotify:playlist:EMPTY": listing()}
daemon._spotify.context_tracks = \
    lambda uri, timeout=5, settle_s=None: LISTINGS[uri]
daemon.go = lambda *a, **k: b"{}"
daemon.go_status = lambda **k: {}
orch = daemon.ORCH
orch._mpv_alive = lambda: False
BM_A = {"context_uri": CTX_A, "uri": "spotify:track:c", "position": 61000,
        "duration": 200000, "name": "Song c", "artists": ["Band"],
        "artwork": "https://i.scdn.co/c"}
daemon._spotify.save_bookmark(dict(BM_A))


def wait_for(cond, what, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for: {what}")


def plays():
    return [b["uri"] for p, b in FAKE["log"] if p == "/play"]


def last_play_file():
    with open(daemon.LAST_FILE) as f:
        return json.load(f)["target"]


def landed():
    return orch._sonos_start is None and not orch._sonos_start_working


def ticks(n=3):
    """Let the live poller read the speaker n more times."""
    daemon._sonos_wake.set()
    seen = FAKE["state_gets"]
    wait_for(lambda: FAKE["state_gets"] >= seen + n, f"{n} poller ticks")


# The poller starts while the renderer is still the box (its boot
# reconcile is another test's business), then the speaker is picked and
# a first list plays there the waiting way: the session BEFORE the tap.
threading.Thread(target=daemon._sonos_poller, daemon=True).start()
renderer.write("sonos", uid="RINCON_T", name="Stua")
r = orch.sonos_start_target(PL_OLD)
assert r == {"source": "sonos", "target": PL_OLD, "index": 0}, r
assert landed() and last_play_file() == PL_OLD
# ...and it has played on for a while: 500 s into its first track
FAKE["seq"] += 1
FAKE["state"] = dict(FAKE["state"], rel_s=500.0, seq=FAKE["seq"])
ticks()
wait_for(lambda: orch.sonos_pending is None, "the old session settled")

# a. the answer comes back while the sidecar is still transferring
FAKE["hold"] = True
LOGS.clear()
t0 = time.monotonic()
r = orch.play(PL_A)
took = time.monotonic() - t0
assert r == {"source": "sonos", "target": PL_A, "starting": True}, r
assert took < 1.0, f"/play must not wait for the hand-off: {took:.2f}s"
wait_for(lambda: FAKE["arrived"][-1:] == [PL_A], "the transfer to begin")
assert PL_A not in FAKE["done"], "the fake is still transferring"
assert any(m == f"play asked [sonos]: {PL_A}" for m in LOGS), LOGS
print(f"a. /play answered in {took * 1000:.0f} ms, the sidecar still "
      "transferring OK")

# b. /status talks about the tapped list at once: its bookmarked row,
#    playing by intent, no position yet (the dots wait for a real clock)
st = orch.status()
assert st["target"] == PL_A and st["source"] == "sonos", st
assert st["playing"] is True and st.get("starting") is True, st
assert st["title"] == "Song c — Band", st["title"]
assert st["artwork"] == "https://i.scdn.co/c", st["artwork"]
assert st["episode_id"] == "spotify:track:c", st
assert st["position"] is None, st["position"]
assert "renderer_state" not in st, st.get("renderer_state")
assert last_play_file() == PL_OLD, \
    "last-play.json changes when the speaker HAS the list, not before"
# the poller still measures the OLD session (o1 at 500 s, ours, PLAYING)
# while the fields name list A: nothing may be written or adopted
orch._sonos_bm_last = 0.0          # the 25 s throttle would not save us
ticks(4)
orch._sonos_bookmark_now()         # nor a forced one (pause, switch)
bm = daemon._spotify.read_bookmark(CTX_A)
assert bm["uri"] == "spotify:track:c" and bm["position"] == 61000, \
    f"the old track's second landed on the new list's bookmark: {bm}"
assert orch.sonos_idx == 2 and orch.target == PL_A
assert not any("not on our list" in m for m in LOGS), LOGS
# ...and a hand-off that outlasts the 8 s settle window (15 s is the
# sidecar's limit) keeps the tapped row on the card: the poller must
# not "expire" the press and hand the title back to the speaker
orch.sonos_pending = (orch.sonos_pending[0], time.monotonic() - 9)
ticks(4)
assert orch.sonos_pending is not None, \
    "the poller acted on a start still in flight"
assert orch.status()["title"] == "Song c — Band"
print("b. /status names the tapped list meanwhile; the poller writes "
      "no bookmark from the previous session OK")

# c. the same pick again: answered at once, NO second transfer
t0 = time.monotonic()
r = orch.play(PL_A)
assert r == {"source": "sonos", "target": PL_A, "starting": True}, r
assert time.monotonic() - t0 < 1.0
time.sleep(0.3)
assert plays().count(PL_A) == 1, f"a second transfer went out: {plays()}"
assert any(m == f"play asked [sonos]: {PL_A} — already starting, "
           "answered at once" for m in LOGS), LOGS
#    two requests that raced past play()'s own look: the stamp decides
r = orch.sonos_start_target(PL_A, wait=False)
assert r == {"source": "sonos", "target": PL_A, "starting": True}, r
time.sleep(0.3)
assert plays().count(PL_A) == 1, f"a second transfer went out: {plays()}"
#    and a play/pause press is a pause of the session on its way — the
#    restart branch would be exactly that second transfer
r = orch._sonos_command("playpause")
assert r == {"routed": "sonos", "ok": True}, r
assert [p for p, _ in FAKE["log"]][-1] == "/pause", FAKE["log"][-1]
assert plays().count(PL_A) == 1, plays()
#    released: ONE transfer, committed like the waiting start does
FAKE["gate"].release()
wait_for(landed, "the start to land")
assert plays().count(PL_A) == 1, plays()
play_a = [b for p, b in FAKE["log"] if p == "/play"][-1]
assert play_a["track_uri"] == "spotify:track:c" \
    and abs(play_a["start_s"] - 61.0) < 0.1, play_a
st = orch.status()
assert st["target"] == PL_A and "starting" not in st, st
assert orch.sonos_idx == 2 and orch.sonos_map_trusted is True
assert [e["id"] for e in orch.sonos_queue] == [
    "spotify:track:a", "spotify:track:b", "spotify:track:c"]
assert last_play_file() == PL_A
assert any(m.startswith(f"play [sonos] {PL_A} (track 3/3)") for m in LOGS)
print("c. a second press (and a play/pause) during the transfer: one "
      "transfer, resumed on the bookmark OK")

# d. a DIFFERENT pick supersedes. B is on the wire; OLD is tapped and
#    then A — OLD was only waiting and never reaches the speaker, B's
#    late answer must not clobber A's state.
LOGS.clear()
n0 = len(plays())
assert orch.play(PL_B).get("starting") is True
wait_for(lambda: FAKE["arrived"][-1:] == [PL_B], "B on the wire")
assert orch.play(PL_OLD).get("starting") is True
assert orch.status()["target"] == PL_OLD
assert orch.play(PL_A).get("starting") is True
st = orch.status()
assert st["target"] == PL_A and st.get("starting") is True, st
FAKE["gate"].release()                       # B's transfer completes
wait_for(lambda: len(plays()) == n0 + 2, "the worker to move on to A")
assert plays()[n0:] == [PL_B, PL_A], \
    f"the pick that only waited must never be sent: {plays()[n0:]}"
assert any("superseded" in m and PL_B in m for m in LOGS), LOGS
assert orch.target == PL_A and orch._sonos_start is not None, \
    "B's answer may not end A's flight"
assert [e["id"] for e in orch.sonos_queue] == [
    "spotify:track:a", "spotify:track:b", "spotify:track:c"], \
    "B's answer may not write its queue over A's"
assert orch.status().get("starting") is True
assert last_play_file() == PL_A and not any(
    m.startswith(f"play [sonos] {PL_B}") for m in LOGS)
FAKE["gate"].release()                       # A's transfer completes
wait_for(landed, "A to land")
assert orch.target == PL_A and orch.sonos_map_trusted is True
assert "starting" not in orch.status()
FAKE["hold"] = False
print("d. a different pick supersedes: the older answer is dropped, a "
      "waiting pick is never sent OK")

# an explicit episode pick is its own request: journalled, started there
LOGS.clear()
assert orch.play(PL_A, episode="spotify:track:b").get("starting") is True
wait_for(landed, "the episode pick to land")
assert any(m == f"play asked [sonos]: {PL_A} (episode spotify:track:b)"
           for m in LOGS), LOGS
assert orch.sonos_idx == 1 and orch.sonos_snap["rel_s"] == 0.0
print("   an episode pick is journalled with its episode and lands OK")


# e. a failure in the worker: journalled, and the state put back so
#    /status does not name a session that never started
def fields():
    return (orch.target, orch.source, orch.sonos_kind, orch.sonos_ctx,
            [e["id"] for e in orch.sonos_queue], orch.sonos_idx,
            orch.sonos_map_trusted)


before = fields()
LOGS.clear()
FAKE["fail"] = True
r = orch.play(PL_B)
assert r == {"source": "sonos", "target": PL_B, "starting": True}, r
wait_for(landed, "the refused start to be given up")
assert fields() == before, f"{fields()} != {before}"
st = orch.status()
assert st["target"] == PL_A and "starting" not in st, st
assert last_play_file() == PL_A
assert any(m.startswith("sonos: start FAILED (speaker)") and PL_B in m
           and "Stua" in m for m in LOGS), LOGS
FAKE["fail"] = False
#    the sidecar itself is down: the same, with its own name in the line
LOGS.clear()
api = daemon._renderer.SONOS_API
daemon._renderer.SONOS_API = "http://127.0.0.1:9"
r = orch.play(PL_B)
assert r.get("starting") is True, r
wait_for(landed, "the start against a dead sidecar to be given up")
daemon._renderer.SONOS_API = api
assert fields() == before, f"{fields()} != {before}"
assert any(m.startswith("sonos: start FAILED (SidecarDown") for m in LOGS)
#    the CHEAP refusals still come back in the answer, nothing stamped
n0 = len(plays())
r = orch.play("spotify:user:kid:collection")
assert r == {"error": "unsupported-on-sonos"}, r
r = orch.play(PL_EMPTY)
assert r == {"error": "nothing-to-play"}, r
assert fields() == before and orch._sonos_start is None
assert len(plays()) == n0
print("e. a refused start / a dead sidecar: journalled, state put back; "
      "the cheap refusals still answer inline OK")

# f. an output switch voids a start in flight: the one on the wire is
#    not committed, the one waiting is never sent
LOGS.clear()
FAKE["hold"] = True
n0 = len(plays())
orch.play(PL_B)
wait_for(lambda: FAKE["arrived"][-1:] == [PL_B], "B on the wire")
orch.play(PL_OLD)
orch._sonos_start_cancel()
assert orch._sonos_start is None and "starting" not in orch.status()
FAKE["gate"].release()
FAKE["gate"].release()
wait_for(landed, "the voided worker to finish")
time.sleep(0.2)
assert plays()[n0:] == [PL_B], plays()[n0:]
assert last_play_file() == PL_A, "a voided start commits nothing"
assert not any(m.startswith("play [sonos]") for m in LOGS), LOGS
FAKE["hold"] = False
while FAKE["gate"].acquire(blocking=False):
    pass
print("f. a voided start neither commits nor sends what was waiting OK")

# g. a start nobody ever answers for (a worker that died) is given up
#    by the poller — or /status would say "playing" for good
orch.sonos_start_target(PL_A)
before = fields()
LOGS.clear()
orch._sonos_start = {
    "key": (PL_B, None), "target": PL_B, "gen": orch._sonos_start_gen,
    "rd": {"uid": "RINCON_T", "name": "Stua"},
    "base": {"target": PL_A, "source": "sonos"},
    "at": time.monotonic()}
orch.target = PL_B
ticks()
assert orch.status().get("starting") is True, "young: left alone"
orch._sonos_start["at"] -= daemon.SONOS_START_MAX_S + 1
daemon._sonos_wake.set()
wait_for(lambda: orch._sonos_start is None, "the poller's watchdog")
assert fields() == before, fields()
assert any("start FAILED (no answer in" in m for m in LOGS), LOGS
print("g. a start nobody answers for is given up by the poller OK")

# h. the callers that WAIT keep the whole answer, and its failure
r = orch.sonos_start_target(PL_B)
assert r == {"source": "sonos", "target": PL_B, "index": 0}, r
assert landed() and last_play_file() == PL_B
before = fields()
FAKE["fail"] = True
r = orch.sonos_start_target(PL_A)
assert r == {"error": "speaker"}, r
assert fields() == before and orch._sonos_start is None
FAKE["fail"] = False
print("h. a waiting start still returns the index — or the error, with "
      "the state put back OK")

# i. AM-152: the same list again right after its start has landed is
#    the same tap twice — the transfer is not repeated (the settle rule
#    used to send it through a second time for 8 s after the landing)
r = orch.sonos_start_target(PL_B)
assert r.get("index") == 0 and landed(), r
n = len(plays())
r = orch.play(PL_B)
assert r == {"source": "sonos", "target": PL_B, "resumed": True}, r
ticks()
assert len(plays()) == n and orch._sonos_start is None, \
    f"a second tap on the list that just landed transferred again: {FAKE}"
assert any("just started on sonos" in m for m in LOGS), LOGS
print("i. the same list again right after it landed: no second "
      "transfer OK")

print("\nSONOS START ASYNC OK — the press is answered at once, /status "
      "follows it, one transfer per pick, and a failure leaves no "
      "phantom session.")
