#!/usr/bin/env python3
"""AM-155, capture only: one journal line per started Spotify list saying
where the seconds between the press and the sound went (field 2026-12-04
19:27: an 11-row list took 16 s to sound; the journal could not say why).

1. the line names each candidate: context load, the walk (skips, the
   slowest, the unanswered ones, passed rows not in the cache), the
   target's row and whether it is warmed.
2. a plain start (no bookmark) and a start already on the row read right.
3. the walk still walks exactly as before, and now counts what it did.
4. play() logs the line once, and a failing line never breaks a play.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k in ("VIBB_RUN", "VIBB_STATE", "VIBB_CACHE"):
    os.environ[k] = TMP
sys.path.insert(0, os.path.join(REPO, "pi"))
import soloistd as s  # noqa: E402

URI = "spotify:playlist:p"
ORDER = ["t1", "t2", "t3", "t4", "t5"]

# 1. every candidate is on the line
walk = {"step": "skip_next", "steps": 3, "unanswered": 2, "slowest": 3.0,
        "passed": ["t1", "t2", "t3"], "restart": False, "gave_up": False,
        "s": 6.4}
line = s.play_timing_line(URI, "t4", ORDER, ["t1", "t4"], 0.8, walk, 15.9)
assert line == ("play: spotify:playlist:p: 15.9s, context 0.8s, "
                "walk 3 x skip_next in 6.4s (slowest 3.0s, 2 unanswered, "
                "2 passed rows not warmed), target row 4/5, warmed"), line
line = s.play_timing_line(URI, "t9", ORDER, [], 14.2,
                          dict(walk, restart=True, gave_up=True), 40.0)
assert "context 14.2s" in line and "from a restart at row 1" in line
assert "GAVE UP" in line and "target row ?/5, NOT warmed" in line, line
print("1. context, walk, unanswered skips, cold rows, target row + cache OK")

# 2. the short forms
assert s.play_timing_line(URI, None, ORDER, [], 1.2, None, 1.3) == \
    "play: spotify:playlist:p: 1.3s, context 1.2s"
line = s.play_timing_line(URI, "t2", ORDER, ["t2"], None, None, 0.2)
assert line == ("play: spotify:playlist:p: 0.2s, context kept, no walk "
                "(already on the row), target row 2/5, warmed"), line
line = s.play_timing_line(URI, "t1", ORDER, ["t1"], 0.9, None, 14.6, 12.1)
assert line == ("play: spotify:playlist:p: 14.6s, context 0.9s, no walk "
                "(already on the row), seek+play 12.1s, target row 1/5, "
                "warmed"), line
print("2. a plain start and a start already on its row OK")


# 2b. AM-167: did the OLD list's item play before the new list's first
#     track? (owner 2026-12-04: half a second of the paused list came out)
EV = [(5, {"type": "command_result", "command": "play"}),
      (6, {"type": "playback_changed", "status": "playing"}),
      (7, {"type": "position_sync"}),
      (8, {"type": "track_changed", "item": {"uri": "new"}}),
      (9, {"type": "playback_changed", "status": "playing"})]
T = {5: 100.0, 6: 100.05, 7: 100.2, 8: 100.5, 9: 100.6}
assert abs(s.old_item_played(EV, T, 4) - 0.45) < 1e-6, "playing 0.45 s before the change"
assert s.old_item_played(EV, T, 6) is None, "nothing before the change after this mark"
assert s.old_item_played(EV[3:], T, 4) is None, "the track changed first: the old item never played"
assert s.old_item_played(EV[:3], T, 4) is None, "no track change yet: no verdict"
assert s.old_item_played(EV, {}, 4) == 0.0, "no stamps: it played, for an unknown time"
paused = [(5, {"type": "playback_changed", "status": "paused"}), EV[3]]
assert s.old_item_played(paused, T, 4) is None, "only 'playing' counts"
line = s.play_timing_line(URI, None, ORDER, [], 0.6, None, 0.7, 0.0, 0.45, False)
assert line.endswith("the OLD item played 0.45s first (AUDIBLE: no shroud)"), line
line = s.play_timing_line(URI, "t4", ORDER, ["t4"], 0.6, None, 0.7, 0.0, 0.3, True)
assert "the OLD item played 0.30s first (silent: shrouded)" in line, line
assert "OLD item" not in s.play_timing_line(URI, None, ORDER, [], 0.6, None, 0.7, 0.0)
print("2b. the old item playing before the new list's first track is timed OK")

# 3. the walk itself: same commands as before, and the count
class Eng(s.Engine):
    def __init__(self):                    # no child, no socket
        import threading
        self.mirror_lock = threading.Lock()
        self.pb = {"item": {"uri": "t1"}}
        self.orders = {URI: {"tracks": list(ORDER)}}
        self.sent, self.answer = [], True

    def mark(self):
        return 0

    def cmd(self, command, **kw):
        self.sent.append(command)
        if command in ("skip_next", "skip_prev") and self.answer:
            i = ORDER.index(self.pb["item"]["uri"])
            i += 1 if command == "skip_next" else -1
            self.pb["item"] = {"uri": ORDER[i]}
        return True, {}

    def wait_event(self, etype, timeout, since=None, pred=None):
        return {"type": etype} if self.answer else None


e = Eng()
st = e._walk_to(URI, "t4")
assert e.sent == ["pause", "skip_next", "skip_next", "skip_next"], e.sent
assert st["steps"] == 3 and st["step"] == "skip_next", st
assert st["passed"] == ["t1", "t2", "t3"] and st["unanswered"] == 0, st
assert not st["restart"] and not st["gave_up"], st

e = Eng()
e.pb["item"] = {"uri": "t4"}
st = e._walk_to(URI, "t2")                 # a short way back
assert e.sent == ["pause", "seek", "skip_prev", "skip_prev"], e.sent
assert st["step"] == "skip_prev" and st["steps"] == 2, st

e = Eng()
assert e._walk_to(URI, "t1") is None and e.sent == [], "already there"

e = Eng()
e.answer = False                           # skips nobody answers
s.WALK_MAX_SKIPS, keep = 4, s.WALK_MAX_SKIPS
st = e._walk_to(URI, "t4")
s.WALK_MAX_SKIPS = keep
assert st["steps"] == 4 and st["unanswered"] == 4, st
print("3. the walk sends what it always sent, and counts it OK")

# 4. play() logs it, behind a guard
import inspect  # noqa: E402
src = inspect.getsource(s.Engine.play)
assert src.count("play_timing_line(") == 1, "one line per play"
i = src.index("play_timing_line(")
assert "try:" in src[i - 80:i] and "except Exception" in src[i:i + 500], \
    "a capture must never break a play"
assert "go_s" in src[i:i + 400], "the seek and the final play are timed too"
assert src.index("volume shroud lifted") < i, \
    "timed to the moment the sound is back"
print("4. play() logs the line once, guarded, after the shroud is lifted OK")

print("\nall soloist_play_timing checks passed")
