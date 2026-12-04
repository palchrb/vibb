#!/usr/bin/env python3
"""v2: vibb owns the spotify queue — the Sonos merely holds it.
Pins the two 2026-08-09 field bugs: (a) transfer restarted the playlist
from the TOP (the sharelink /play never read the context bookmark);
(b) the card was fed from the speaker's DIDL instead of our list."""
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

sys.path.insert(0, os.path.join(REPO, "tests"))
import sonos_contract  # noqa: E402

FAKE = {"log": []}


class FakeSidecar(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        out = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):
        self._send(404, {})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        FAKE["log"].append((self.path, body))
        if self.path == "/play":
            err = sonos_contract.check_play(body)
            if err:
                self._send(400, {"error": err})
                return
            resp = {"ok": True, "uid": body["uid"],
                    "uri": body["uri"], "sought": True,
                    "base": 1, "queue_len": 3, "play_mode": "NORMAL"}
            q = FAKE.get("queue_uris")
            if q is not None:
                resp["queue_len"] = len(q)
                resp["queue_uris"] = q
                resp["index"] = (q.index(body["track_uri"])
                                 if body.get("track_uri") in q else 0)
                resp["queue_meta"] = [
                    {"title": "Unstoppable", "artist": "Sia",
                     "art": "http://10.0.0.7:1400/getaa?x", "dur_s": 217.0}
                    if u == "spotify:track:x" else {} for u in q]
            self._send(200, resp)
        elif self.path == "/queue_play":
            if not sonos_contract.QUEUE_PLAY_REQUIRED <= set(body):
                self._send(400, {"error": "missing index"})
                return
            self._send(200, {"ok": True, "sought": True})
        elif self.path in ("/pause", "/resume", "/stop", "/seek",
                           "/volume", "/adopt"):
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": "not-found"})  # typo'd verbs die loud

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeSidecar)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["VIBB_SONOS_API"] = f"http://127.0.0.1:{srv.server_port}"
sys.path.insert(0, os.path.join(REPO, "pi"))
import daemon  # noqa: E402
from vibb import renderer  # noqa: E402

PL = "https://open.spotify.com/playlist/PPP"
CTX = "spotify:playlist:PPP"
LISTING = {"ready": True, "length": 3, "cached": 3, "tracks": [
    {"uri": "spotify:track:a", "track": {
        "name": "Blue Monday", "artist_names": ["New Order"],
        "album_cover_url": "https://i.scdn.co/a"}},
    {"uri": "spotify:track:b", "track": {
        "name": "Enola Gay", "artist_names": ["OMD"],
        "album_cover_url": "https://i.scdn.co/b"}},
    {"uri": "spotify:track:c", "track": {
        "name": "Shout", "artist_names": ["Tears for Fears"],
        "album_cover_url": "https://i.scdn.co/c"}}]}
asked = []
daemon._spotify.context_tracks = lambda uri, timeout=5, settle_s=None: (
    asked.append(uri), LISTING)[1]
daemon.go = lambda *a, **k: b"{}"
daemon.go_status = lambda **k: {}
daemon.ORCH._mpv_alive = lambda: False
daemon._spotify.save_bookmark({
    "context_uri": CTX, "uri": "spotify:track:c", "position": 61000,
    "duration": 200000, "name": "Shout", "artists": ["Tears for Fears"],
    "artwork": "https://i.scdn.co/c"})
orch = daemon.ORCH
renderer.write("sonos", uid="RINCON_T", name="Stua")

# 1. transfer resumes the BOOKMARKED track at the bookmarked second —
#    one sharelink of the whole context (field bug a)
r = orch.sonos_start_target(PL)
plays = [b for p, b in FAKE["log"] if p == "/play"]
assert len(plays) == 1 and plays[0]["uri"] == PL, FAKE["log"]
assert plays[0]["track_index"] == 2, f"bookmark=track c=idx 2: {plays[0]}"
assert abs(plays[0]["start_s"] - 61.0) < 0.1, plays[0]
assert asked == [CTX], asked
assert [e["id"] for e in orch.sonos_queue] == [
    "spotify:track:a", "spotify:track:b", "spotify:track:c"]
assert orch.sonos_idx == 2 and orch.sonos_ctx == CTX
print("1. transfer resumes bookmarked track + second, one sharelink OK")

# 2. the card reads OUR list — the DIDL is never the primary (field bug b)
orch.sonos_snap = dict(sonos_contract.STATE_SHARE,
                       uid="RINCON_T", track_no=3,
                       track_title="Sh0ut (mangled DIDL)",
                       track_art="http://192.168.1.9:1400/getaa?x")
orch.sonos_snap_at = time.monotonic()
st = orch.status()
assert st["title"] == "Shout — Tears for Fears", st["title"]
assert st["artwork"] == "https://i.scdn.co/c", st["artwork"]
assert st["playing"] is True
print("2. card metadata from context_tracks, not the speaker's DIDL OK")

# 2b. guest playback (ours=False) is NOT playing for sharelink either
orch.sonos_snap = dict(orch.sonos_snap, ours=False,
                       foreign_uri="x-sonos-spotify:guest")
st = orch.status()
assert st["playing"] is False and st["renderer_state"] == "taken-over"
orch.sonos_snap = dict(orch.sonos_snap, ours=True, foreign_uri=None)
print("2b. a guest's spotify never reads as ours OK")

# 3. next/prev = /queue_play by index with wrap — never a new link
FAKE["log"].clear()
asked.clear()
orch.sonos_snap = dict(orch.sonos_snap, rel_s=2.0)  # prev<5s -> previous
r = orch.sonos_step(1)  # 2 -> wraps to 0; async worker posts it
assert r["index"] == 0, r
for _ in range(40):  # the coalescing worker runs off-thread now
    if FAKE["log"]:
        break
    time.sleep(0.05)
posts = [p for p, _ in FAKE["log"]]
assert posts == ["/queue_play"], FAKE["log"]
assert FAKE["log"][0][1]["index"] == 0, FAKE["log"]
assert asked == [], "next/prev must never re-fetch the listing"
assert orch.sonos_idx == 0
print("3. step wraps via /queue_play, no new sharelink OK")

# 4. bookmark hold: a refused seek must not let the poller overwrite the
#    good position (writes suppressed until playback passes it)
orch.sonos_bm_hold = ("spotify:track:a", 61.0)
orch.sonos_snap = dict(orch.sonos_snap, rel_s=3.0,
                       track_spotify_uri="spotify:track:a")
orch.sonos_snap_at = time.monotonic()
orch._sonos_bookmark_now(force=True)
bm = daemon._spotify.read_bookmark(CTX)
assert bm["uri"] == "spotify:track:c" and bm["position"] == 61000, \
    f"held bookmark was overwritten: {bm}"
orch.sonos_snap = dict(orch.sonos_snap, rel_s=90.0)
orch._sonos_bookmark_now(force=True)
bm = daemon._spotify.read_bookmark(CTX)
assert bm["uri"] == "spotify:track:a" and bm["position"] == 90000, bm
print("4. refused-seek hold protects the bookmark, then releases OK")

# 5. drift: untrusted map -> step re-transfers instead of index-jumping
FAKE["log"].clear()
orch.sonos_map_trusted = False
orch.sonos_step(1)
for _ in range(40):
    if FAKE["log"]:
        break
    time.sleep(0.05)
posts = [p for p, _ in FAKE["log"]]
assert posts == ["/play"], f"untrusted map must re-transfer: {posts}"
print("5. queue drift heals via fresh transfer on the next press OK")

# 6. unsupported spotify kinds refuse loudly — never a silent box-fallback
r = orch.sonos_start_target("spotify:user:kid:collection")
assert r.get("error") == "unsupported-on-sonos", r
print("6. Liked Songs/shows refuse with a named error OK")

print("\nSONOS SPOTIFY QUEUE OK — vibb owns the logic, the speaker "
      "holds the queue, and the bookmark survives every path.")

# 7. the step coalescer survives a raise — a mash storm queued verbs
#    past the sidecar timeout, _sonos_play_entry raised SidecarDown,
#    the worker thread died with _sonos_stepping still True, and every
#    later next/prev saw "a worker is running" and never spawned one:
#    next/prev DEAD until a daemon restart (field 2026-09-01, the son
#    mashing when the music did not start). The worker must drop the
#    failed step, keep consuming, and exit clean.
CALLS = []


def _boom_then_ok(want, start):
    CALLS.append(want)
    if len(CALLS) == 1:
        raise daemon._renderer.SidecarDown("timed out")


orch._sonos_play_entry = _boom_then_ok
orch._sonos_step_want = 1
orch._sonos_stepping = True
orch._sonos_step_worker()          # first want raises...
assert orch._sonos_stepping is False, \
    "a raise must never strand the stepping flag — next/prev bricks"
orch._sonos_step_want = 2
orch._sonos_stepping = True
orch._sonos_step_worker()          # ...and the machinery still works
assert CALLS == [1, 2], f"the failed step is dropped, not fatal: {CALLS}"
print("7. step coalescer survives SidecarDown, buttons never brick OK")

# 8. AM-102: under soloist the hand-off listing is a REMEMBERED one; when
#    the sidecar says it is not stale (complete + verified) and the speaker's
#    queue_len matches, the map is trusted -> next/prev are /queue_play jumps
del orch._sonos_play_entry     # case 7's fake shadowed the real method
FAKE["log"].clear()
LISTING["stale"] = False
LISTING["complete"] = True
orch.sonos_start_target(PL)
assert orch.sonos_map_trusted is True, "a fresh remembered listing is trusted"
FAKE["log"].clear()
orch.sonos_snap = dict(orch.sonos_snap, rel_s=2.0)
orch.sonos_step(1)
for _ in range(40):
    if FAKE["log"]:
        break
    time.sleep(0.05)
assert [p for p, _ in FAKE["log"]] == ["/queue_play"], FAKE["log"]
print("8. remembered-but-fresh listing: trusted, step = /queue_play OK")

# 9. ...and a STALE remembered listing (a 10-row start window, an old ledger)
#    stays untrusted even when the lengths happen to match — the drift path
#    (case 5) is the steady state there, never a wrong positional jump
FAKE["log"].clear()
LISTING["stale"] = True
orch.sonos_start_target(PL)
assert orch.sonos_map_trusted is False, "a stale listing is never trusted"
LISTING["stale"] = False
print("9. stale remembered listing: untrusted, re-transfer per press OK")

# 10. the card paints from OUR row whenever the index is CONFIRMED, even on
#     an untrusted map: the poller matched the playing track's uri to it
orch.sonos_start_target(PL)
orch.sonos_map_trusted = False
orch.sonos_pending = None
orch.sonos_idx = 1
orch.sonos_snap = dict(sonos_contract.STATE_SHARE, uid="RINCON_T",
                       track_no=2, track_spotify_uri="spotify:track:b",
                       track_title="En0la (DIDL)", track_artist="0MD",
                       track_art="http://192.168.1.9:1400/getaa?b")
orch.sonos_snap_at = time.monotonic()
st = orch.status()
assert st["title"] == "Enola Gay — OMD" and st["artwork"] == "https://i.scdn.co/b", \
    (st["title"], st["artwork"])
assert st["spotify"]["next_artwork"] == "https://i.scdn.co/c", st.get("spotify")
print("10. untrusted map + uri-confirmed index: card from our row, next cover prewarmed OK")

# 10b. the press itself confirms: during the 8 s settle the speaker still
#      reports the OLD uri, and the card must show where the kid is GOING
orch.sonos_idx = 2
orch.sonos_pending = ("spotify:track:c", time.monotonic())
st = orch.status()
assert st["title"] == "Shout — Tears for Fears", st["title"]
orch.sonos_pending = None
print("10b. optimistic press: card flips to the pressed row at once OK")

# 11. a track BEYOND the rows we know (a prefix listing): the index cannot
#     be confirmed -> the speaker's DIDL, never a stale row
orch.sonos_idx = 2
orch.sonos_snap = dict(orch.sonos_snap, track_spotify_uri="spotify:track:zz",
                       track_title="Unknown Twelve", track_artist="Someone",
                       track_art="http://192.168.1.9:1400/getaa?zz")
st = orch.status()
assert st["title"] == "Unknown Twelve" and st["artists"] == ["Someone"], st
assert st["artwork"] == "http://192.168.1.9:1400/getaa?zz", st["artwork"]
print("11. uri outside the known rows: DIDL fallback, no stale row OK")

# 12. the speaker's queue_len rides every snapshot: a session ADOPTED at
#     boot (no hand-off drift check) is untrusted the moment they disagree
orch.sonos_map_trusted = True
orch.sonos_snap = dict(orch.sonos_snap, track_spotify_uri="spotify:track:b",
                       queue_len=7, stale_s=0.5, ours=True)
daemon._sonos_follow_once = getattr(daemon, "_sonos_follow_once", None)
src = open(os.path.join(REPO, "pi", "daemon.py")).read()
body = src[src.index("def _sonos_poller"):]
assert 'qlen = snap.get("queue_len")' in body and "queue drift" in body, \
    "the poller must apply the queue_len drift check (adopt-at-boot parity)"
print("12. poller applies the queue_len drift check for adopted sessions (source pin) OK")


# 13. AM-116: the speaker's queue differs from our list (field 2026-11-30:
#     30 there, 29 listed). The sidecar starts the wanted track BY URI and
#     returns its queue; vibbd re-maps onto that order and TRUSTS it, so
#     next/prev are /queue_play jumps again — not a re-transfer per press,
#     played by position into a shifted queue (the wrong song, every time)
daemon._spotify.save_bookmark({
    "context_uri": CTX, "uri": "spotify:track:c", "position": 61000,
    "duration": 200000, "name": "Shout", "artists": ["Tears for Fears"],
    "artwork": "https://i.scdn.co/c"})
LISTING["stale"] = True               # even a stale listing heals
FAKE["queue_uris"] = ["spotify:track:a", "spotify:track:x",
                      "spotify:track:b", "spotify:track:c"]
FAKE["log"].clear()
r = orch.sonos_start_target(PL)
plays = [b for p, b in FAKE["log"] if p == "/play"]
assert plays[-1]["track_uri"] == "spotify:track:c", plays[-1]
assert [e["id"] for e in orch.sonos_queue] == FAKE["queue_uris"], \
    [e["id"] for e in orch.sonos_queue]
assert orch.sonos_idx == 3, orch.sonos_idx
assert orch.sonos_map_trusted is True, "the speaker's own order is trusted"
assert orch.sonos_queue[3]["title"] == "Shout — Tears for Fears"
# AM-117: the speaker-only row carries the speaker's own title/cover/length
assert orch.sonos_queue[1] == {
    "url": "spotify:track:x", "id": "spotify:track:x",
    "title": "Unstoppable — Sia", "image": "http://10.0.0.7:1400/getaa?x",
    "dur_s": 217.0}, orch.sonos_queue[1]
assert abs(orch.sonos_snap["rel_s"] - 61.0) < 0.1, "bookmark second kept"
FAKE["log"].clear()
orch.sonos_pending = None
orch.sonos_snap = dict(orch.sonos_snap, rel_s=2.0)
orch.sonos_step(-1)
for _ in range(40):
    if FAKE["log"]:
        break
    time.sleep(0.05)
qp = [b for p, b in FAKE["log"]]
assert [p for p, _ in FAKE["log"]] == ["/queue_play"] \
    and qp[0]["index"] == 2, FAKE["log"]
time.sleep(0.2)
assert orch.sonos_queue[orch.sonos_idx]["id"] == "spotify:track:b"
# the wanted track is not on the speaker at all: no bookmark second on
# whatever plays instead
FAKE["queue_uris"] = ["spotify:track:a", "spotify:track:b"]
orch.sonos_start_target(PL)
assert orch.sonos_idx == 0 and orch.sonos_snap["rel_s"] == 0.0, \
    (orch.sonos_idx, orch.sonos_snap["rel_s"])
FAKE.pop("queue_uris")
LISTING["stale"] = False
print("13. a differing speaker queue: start by uri, list re-mapped, "
      "jumps trusted OK")

# 14. the sidecar half: read the queue back, decode, start by uri
import types  # noqa: E402
import sonosd  # noqa: E402


def _item(u):
    return types.SimpleNamespace(
        resources=[types.SimpleNamespace(uri=u, duration="0:03:37")],
        title="Unstoppable", creator="Sia", album_art_uri="/getaa?s=1")


class _Spk:
    def __init__(self, n):
        self.rows = [_item(f"x-sonos-spotify:spotify%3atrack%3at{i}"
                           f"?sid=12&flags=8224&sn=1") for i in range(n)]
        self.calls = []

    def get_queue(self, start=0, max_items=100):
        self.calls.append((start, max_items))
        return self.rows[start:start + max_items]


spk = _Spk(230)
got = sonosd._queue_uris(spk, 230)
assert got[0] == "spotify:track:t0" and got[229] == "spotify:track:t229"
assert spk.calls == [(0, 100), (100, 100), (200, 30)], spk.calls
spk.ip_address = "10.0.0.7"
meta = sonosd._queue_rows(spk, 3)
assert meta[0] == {"uri": "spotify:track:t0", "title": "Unstoppable",
                   "artist": "Sia", "art": "http://10.0.0.7:1400/getaa?s=1",
                   "dur_s": 217.0, "flags": 8224}, meta[0]
spk.rows[5] = _item("x-file-cifs://nas/song.mp3")
assert sonosd._queue_uris(spk, 230) is None, "an undecodable row: positional"
assert sonosd._queue_uris(_Spk(3), 5) is None, "a short read: positional"
ssrc = open(os.path.join(REPO, "pi", "sonosd.py")).read()
share = ssrc[ssrc.index('elif kind == "spotify_sharelink":'):]
share = share[:share.index("uri = body[\"uri\"]")]
assert "_queue_rows(spk, self.q_len)" in share \
    and 'body.get("track_uri")' in share and "start = 0.0" in share
print("14. sidecar reads the queue back (paged), decodes, starts by uri OK")

# 15. AM-118: a play press MID-MASH. Between queue jumps the speaker reports
#     STOPPED with an empty uri (ours=False) for a beat; that press used to
#     restart from a bookmark up to 25 s behind the card — the mash at 29
#     landed back on 23 (field 2026-11-30). (a) inside the settle window it
#     is a pause of OUR session; (b) outside it, a restart takes the CARD's
#     track when the bookmark lags it.
FAKE.pop("queue_uris", None)
orch.sonos_start_target(PL)                    # list a, b, c; bookmark c
orch.sonos_kind = "spotify_sharelink"
orch.sonos_idx = 0                             # card moved on to a ...
orch.sonos_pending = ("spotify:track:a", time.monotonic())
orch.sonos_opt_tr = ("PLAYING", time.monotonic())
orch.sonos_snap = dict(sonos_contract.STATE_SHARE, uid="RINCON_T",
                       transport="STOPPED", ours=False, uri="")
orch.sonos_snap_at = time.monotonic()
FAKE["log"].clear()
orch._sonos_command("playpause")
assert [p for p, _ in FAKE["log"]] == ["/pause"], FAKE["log"]
print("15a. play press while a jump settles = pause, never a restart OK")

orch.sonos_pending = None
orch.sonos_opt_tr = None
orch._sonos_stepping = False
orch.sonos_snap = dict(sonos_contract.STATE_SHARE, uid="RINCON_T",
                       transport="STOPPED", ours=False, uri="")
orch.sonos_snap_at = time.monotonic()
orch.sonos_idx = 0
bm = daemon._spotify.read_bookmark(CTX)
assert bm["uri"] != "spotify:track:a", bm     # the bookmark lags the card
FAKE["log"].clear()
orch._sonos_command("playpause")
plays = [b for p, b in FAKE["log"] if p == "/play"]
assert plays and plays[-1]["track_uri"] == "spotify:track:a", FAKE["log"]
print("15b. a real restart starts the card's track, not a lagging "
      "bookmark OK")

# 16. AM-119/127: a track Spotify can no longer play stays in the
#     playlist; Sonos expands it into the queue greyed out. Landing on it
#     played nothing, Sonos skipped on by itself, and the next press
#     replayed Sia (field 2026-11-30). The sidecar drops the rows SONOS
#     marks dead (flags=8240, measured 2026-12-01 on 30- and 289-row
#     lists) — never a row merely missing from vibb's own list (a song
#     added since the box last read the playlist is real music).
class _QSpk:
    """A speaker queue that really shrinks, read back like the real one."""
    def __init__(self, spec, base=1):
        self.rows = [_item(f"x-sonos-spotify:spotify%3atrack%3a{u}"
                           f"?sid=9&flags={f}&sn=6") for u, f in spec]
        for it, (u, _) in zip(self.rows, spec):
            it.title = u
        self.removed, self.edit = [], None
        self.base = base

    @property
    def queue_size(self):
        return len(self.rows)

    def get_queue(self, start=0, max_items=100):
        return self.rows[start:start + max_items]

    def remove_from_queue(self, i):
        self.removed.append(i)
        del self.rows[i]
        if self.edit:
            self.edit(self)
            self.edit = None


def _uris(rows):
    return None if rows is None else [r["uri"].split(":")[-1] for r in rows]


spec = [("g", 8232), ("dead", 8240), ("u", 8232), ("t", 8232)]
spk = _QSpk(spec)
out = sonosd._drop_dead(spk, sonosd._queue_rows(spk, 4), 1)
assert _uris(out) == ["g", "u", "t"], out
assert spk.removed == [1], "0-based index of the speaker's row 2"
# many dead rows across a long list: every one goes, back to front
spec = [(f"s{i}", 8240 if i in (31, 54, 58, 59, 288) else 8232)
        for i in range(289)]
spk = _QSpk(spec)
out = sonosd._drop_dead(spk, sonosd._queue_rows(spk, 289), 1)
assert len(out) == 284 and spk.removed == [288, 59, 58, 54, 31], \
    spk.removed
# a song NOT on vibb's list but playable (added since the box read the
# playlist): never touched — the speaker's flag decides, not our list
spk = _QSpk([("g", 8232), ("new-song", 8232), ("u", 8232)])
out = sonosd._drop_dead(spk, sonosd._queue_rows(spk, 3), 1)
assert _uris(out) == ["g", "new-song", "u"] and not spk.removed
# an unknown flag is kept and journalled
LOGS = []
_log = sonosd.log
sonosd.log = LOGS.append
spk = _QSpk([("g", 8232), ("odd", 8248), ("u", 8232)])
out = sonosd._drop_dead(spk, sonosd._queue_rows(spk, 3), 1)
assert _uris(out) == ["g", "odd", "u"] and not spk.removed
assert any("unknown queue flags [8248]" in m for m in LOGS), LOGS
# a show's episodes (4104, measured 2026-12-01): kept, and not "unknown"
LOGS.clear()
spk = _QSpk([("e1", 4104), ("e2", 4104)])
out = sonosd._drop_dead(spk, sonosd._queue_rows(spk, 2), 1)
assert _uris(out) == ["e1", "e2"] and not spk.removed and not LOGS, LOGS
# the queue edited from the Sonos app mid-prune: the read-back is the truth
spk = _QSpk([("g", 8232), ("dead", 8240), ("u", 8232)])
spk.edit = lambda q: q.rows.insert(0, _item(
    "x-sonos-spotify:spotify%3atrack%3aother?sid=9&flags=8232&sn=6"))
out = sonosd._drop_dead(spk, sonosd._queue_rows(spk, 3), 1)
assert _uris(out) == ["other", "g", "u"], out
# the read-back fails: None (positional start, vibbd distrusts the map)
spk = _QSpk([("g", 8232), ("dead", 8240), ("u", 8232)])
spk.edit = lambda q: q.rows.append(_item("x-file-cifs://nas/x.mp3"))
assert sonosd._drop_dead(spk, sonosd._queue_rows(spk, 3), 1) is None
sonosd.log = _log
# a queue not starting at row 1 (FirstTrackNumberEnqueued): indexes shift
spk = _QSpk([("old", 8232), ("g", 8232), ("dead", 8240), ("u", 8232)])
rows = sonosd._queue_rows(spk, 4)
out = sonosd._drop_dead(spk, rows[1:], 2)
assert spk.removed == [2] and _uris(out) == ["g", "u"], (spk.removed, out)
# vibbd no longer sends its list for pruning
FAKE["log"].clear()
LISTING["complete"], LISTING["stale"] = True, False
orch.sonos_start_target(PL)
assert "listed_uris" not in [b for p, b in FAKE["log"] if p == "/play"][-1]
assert "_drop_dead(spk, qrows[self.q_base - 1:]" in share, "the play path prunes"
print("16. rows Sonos marks dead (8240) are dropped before playback; a "
      "playable row off our list stays; the queue is read back OK")

# 17. AM-120: MASH ORDER. A jump completing while a newer press is queued
#     must not stamp itself "pending": the poller then read the speaker's
#     report of that OLDER track as "landed", adopted it as the index, and
#     the next press counted from there — 4, 4, 6, 5, 6 (field 2026-11-30)
LISTING["complete"], LISTING["stale"] = True, False
orch.sonos_start_target(PL)
assert orch.sonos_map_trusted
orch.sonos_idx = 2                           # the card: the newest press
orch.sonos_pending = ("spotify:track:c", time.monotonic())
orch._sonos_step_want = 2                    # ...still queued
orch._sonos_play_entry(1, 0.0)               # the OLDER jump completes
assert orch.sonos_pending[0] == "spotify:track:c", orch.sonos_pending
assert orch.sonos_idx == 2, orch.sonos_idx
orch._sonos_step_want = None
orch._sonos_play_entry(1, 0.0)               # no newer press: confirms
assert orch.sonos_pending[0] == "spotify:track:b" and orch.sonos_idx == 1
body = src[src.index("def _sonos_poller"):]
k = body.index("if turi:\n")
assert "ORCH._sonos_stepping" in body[k - 400:k] \
    and "ORCH._sonos_step_want is not None" in body[k - 400:k], \
    "the poller never adopts the speaker's track while jumps are queued"
print("17. a completed older jump never pulls the card back mid-mash OK")

# 18. AM-121: a mash reaches the speaker ONCE, where the presses stopped —
#     every intermediate jump made the Sonos fetch (and drop) a track from
#     Spotify, and the one the child landed on started seconds late. The
#     card still follows every press at once.
FAKE.pop("queue_uris", None)
LISTING["complete"], LISTING["stale"] = True, False
orch.sonos_start_target(PL)
orch.sonos_idx = 0
orch.sonos_pending = None
orch._sonos_step_want = None
orch.sonos_snap = dict(orch.sonos_snap, rel_s=1.0)
FAKE["log"].clear()
cards = []
for _ in range(5):                 # 0 -> 1 -> 2 -> 0 -> 1 -> 2
    orch.sonos_step(1)
    cards.append(orch.sonos_idx)
    time.sleep(0.1)
assert cards == [1, 2, 0, 1, 2], cards
assert FAKE["log"] == [], "nothing reaches the speaker mid-mash"
for _ in range(60):
    if FAKE["log"] and not orch._sonos_stepping:
        break
    time.sleep(0.05)
jumps = [b["index"] for p, b in FAKE["log"] if p == "/queue_play"]
assert jumps == [2], f"one jump, to where the presses stopped: {jumps}"
assert orch.sonos_idx == 2
print("18. a mash sends the speaker one jump, after the presses stop OK")

# AM-159: a "from start" list handed to the speaker starts at row 1 — the
# bookmark is left on disk for the callers that continue a session
daemon._spotify.save_bookmark({
    "context_uri": CTX, "uri": "spotify:track:c", "position": 61000,
    "duration": 200000, "name": "Shout", "artists": ["Tears for Fears"],
    "artwork": "https://i.scdn.co/c"})
FAKE["log"].clear()
r = orch.sonos_start_target(PL, resume=False)
plays = [b for p, b in FAKE["log"] if p == "/play"]
assert len(plays) == 1 and plays[0]["track_index"] == 0, plays
assert plays[0]["start_s"] == 0, plays[0]
assert daemon._spotify.read_bookmark(CTX)["uri"] == "spotify:track:c", \
    "from start must not delete the bookmark"
FAKE["log"].clear()
r = orch.sonos_start_target(PL)
plays = [b for p, b in FAKE["log"] if p == "/play"]
assert plays and plays[0]["track_index"] == 2, f"the default resumes: {plays}"
print("AM-159: from start on Sonos = row 1, bookmark kept; default resumes OK")
