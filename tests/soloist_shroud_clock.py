#!/usr/bin/env python3
"""AM-158: while a start is still silent, /status does not run a clock.

A resumed list is started at row 1 with the volume at 0 and walked to the
bookmarked row (0.3 s a row: 14 s for song 44, field 2026-12-04 19:27).
The engine plays all the while, so /status said "playing, position
moving" — the screen's sign that the pick sounds: its loading box left
after two seconds and the card sat there mute for twelve.

1. under the shroud the track's position reads 0, whatever the engine
   says; without it the clock runs as before.
2. play() raises the flag before its first command and drops it before
   the volume comes back — every /status in between reads 0.
3. a plain start (no bookmark: no shroud) never holds the clock.
4. the screen's rule this serves: the box stays while position is 0.
"""
import os
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k in ("VIBB_RUN", "VIBB_STATE", "VIBB_CACHE"):
    os.environ[k] = TMP
sys.path.insert(0, os.path.join(REPO, "pi"))
import soloistd as s  # noqa: E402

URI = "spotify:playlist:p"
ITEM = {"uri": "spotify:track:t1", "name": "First", "duration_ms": 200000,
        "artists": [{"name": "A"}]}
SEEN = []          # (command, position /status gave while it ran)


class Eng(s.Engine):
    def __init__(self):                    # no child, no socket
        self.mirror_lock = threading.Lock()
        self.pb = {"item": dict(ITEM), "status": "playing", "volume": 55,
                   "context": {"uri": URI},
                   "position": {"position_ms": 5000, "speed": 1.0,
                                "timestamp_ms": time.time() * 1000 - 3000}}
        self.auth = {"logged_in": True, "device_name": "box"}
        self.pending_uri = None
        self.meta, self.orders, self.ledger = {}, {}, {}
        self.box_context = URI
        self.state = "ok"
        self._frozen = None
        self._boot_blank = False
        self._shrouded = False
        self._skip_to = None

    def mark(self):
        return 0

    def cmd(self, command, **kw):
        st = self.status()
        SEEN.append((command, (st.get("track") or {}).get("position"),
                     self._shrouded))
        return True, {}

    def wait_event(self, *a, **k):
        return {"type": "track_changed"}

    def _hold_volume(self, *a, **k):
        pass

    def _snapshot_listing(self, uri, complete=None):
        return []


e = Eng()
assert s.entity_to_track(ITEM, 8000), "the fake item must read as a track"

# 1. the flag alone decides
assert e.status()["track"]["position"] >= 8000, e.status()
e._shrouded = True
st = e.status()
assert st["track"]["position"] == 0 and st["track"]["uri"] == ITEM["uri"], st
assert not st["paused"] and not st["stopped"], "only the clock is held"
e._shrouded = False
assert e.status()["track"]["position"] >= 8000
print("1. shrouded: position 0; not shrouded: the clock runs OK")

# 2. play() with a bookmark: silent from the first command to the lift
del SEEN[:]
ok, _r = e.play({"uri": URI, "skip_to_uri": ITEM["uri"], "position": 61000})
assert ok and not e._shrouded
cmds = [c for c, _p, _sh in SEEN]
assert cmds[0] == "set_volume" and cmds[-1] == "set_volume", cmds
inside = SEEN[:-1]                         # the last one is the lift itself
assert inside and all(p == 0 and sh for _c, p, sh in inside), SEEN
assert SEEN[-1][2] is False and SEEN[-1][1] >= 8000, \
    f"the volume comes back with the clock already true: {SEEN[-1]}"
print("2. every /status during a shrouded start reads 0; true at the lift OK")

# 2b. ...also when the start fails on the way: the flag never sticks
class Fails(Eng):
    def cmd(self, command, **kw):
        if command == "play":
            return False, {"message": "no"}
        return super().cmd(command, **kw)


f = Fails()
f.pb["context"] = {"uri": "spotify:playlist:other"}
ok, _r = f.play({"uri": URI, "skip_to_uri": "spotify:track:t9"})
assert not ok and f._shrouded is False, "a failed start must drop the flag"
assert f.status()["track"]["position"] >= 8000
print("2b. a start that fails drops the flag too OK")

# 3. a plain start takes no shroud and holds no clock
del SEEN[:]
e2 = Eng()
e2.pb["context"] = {"uri": "spotify:playlist:other"}
e2.play({"uri": URI})
assert SEEN and all(sh is False for _c, _p, sh in SEEN), SEEN
print("3. no bookmark, no shroud: the clock is never held OK")

# 4. the screen's side of the bargain
ui = open(os.path.join(REPO, "pi", "ui.py"), encoding="utf-8").read()
i = ui.index("def _loading_overlay")
rule = ui[i:i + 1800]
assert 'st.get("playing") and (st.get("position") or 0) > 0' in rule, \
    "the loading box must still wait for a clock past zero"
print("4. the loading box leaves on a clock past zero — which now means sound OK")

print("\nall soloist_shroud_clock checks passed")
