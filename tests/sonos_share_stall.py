#!/usr/bin/env python3
"""AM-123: a Spotify track the Sonos accepted but never started.

Field 2026-11-30: a queue jump to "The Pikachu Song" answered in 0.2 s,
then nothing played for 19 s while the card's clock counted up; next +
prev unstuck it. What must hold:

1. same track, position frozen while PLAYING (or buffering, which is
   reported as the last real state) for SHARE_STALL_S -> ONE re-jump to
   that track; never a second for the same track.
2. a moving position or a track change resets it; a paused / not-ours
   session never re-jumps.
3. the snapshot carries the raw `buffering`, and vibbd holds the clock
   while it is set instead of extrapolating.
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k in ("VIBB_RUN", "VIBB_STATE", "VIBB_CACHE"):
    os.environ[k] = TMP
os.environ["VIBB_SONOS_SHARE_STALL"] = "0.3"
sys.path.insert(0, os.path.join(REPO, "pi"))

import sonosd  # noqa: E402

LOG = []
sonosd.log = LOG.append


class Spk:
    def __init__(self):
        self.jumps = []

    def play_from_queue(self, i):
        self.jumps.append(i)


spk = Spk()
s = sonosd.Session()
s.kind = "spotify_sharelink"
s._spk = lambda: spk


def tick(track=12, rel=0.0, transport="PLAYING", ours=True, buffering=True):
    s._stall_bookkeeping({"track_no": track, "rel_s": rel, "ours": ours,
                          "transport": transport, "buffering": buffering})


tick(); tick()
assert spk.jumps == [], "not before SHARE_STALL_S"
time.sleep(0.35)
tick()
assert spk.jumps == [11], f"one re-jump to the stuck track: {spk.jumps}"
assert any("track 12 stuck" in m for m in LOG), LOG
time.sleep(0.35)
tick(); tick()
assert spk.jumps == [11], "never a second re-jump for the same track"
print("1. a frozen start re-jumps once, then hands off OK")

spk.jumps.clear()
tick(track=13, rel=0.0)
time.sleep(0.2)
tick(track=13, rel=0.4)                    # it started: moving
time.sleep(0.2)
tick(track=13, rel=0.4)
time.sleep(0.2)
assert spk.jumps == [], "a moving position is not a stall"
tick(track=14, rel=0.0, transport="PAUSED_PLAYBACK")
time.sleep(0.35)
tick(track=14, rel=0.0, transport="PAUSED_PLAYBACK")
tick(track=14, rel=0.0, ours=False)
time.sleep(0.35)
tick(track=14, rel=0.0, ours=False)
assert spk.jumps == [], "paused / not ours never re-jumps"
print("2. moving, paused or foreign: no re-jump OK")

src = open(sonosd.__file__, encoding="utf-8").read()
assert '"buffering": self._transitioning' in src
sys.path.insert(0, os.path.join(REPO, "tests"))
os.environ["VIBB_SETTINGS"] = os.path.join(TMP, "settings.json")
import daemon  # noqa: E402

o = object.__new__(daemon.Orchestrator)
o.sonos_opt_pos = None
o.sonos_snap = {"transport": "PLAYING", "rel_s": 0.0, "stale_s": 0,
                "dur_s": 120.0, "buffering": True, "uri": "u"}
o.sonos_snap_at = time.monotonic() - 10
assert o._sonos_position() == 0.0, "buffering: the clock holds"
o.sonos_snap = dict(o.sonos_snap, buffering=False)
assert o._sonos_position() >= 9.9, "playing: it extrapolates as before"
print("3. vibbd holds the clock while the speaker buffers OK")
print("\nall sonos_share_stall checks passed")
