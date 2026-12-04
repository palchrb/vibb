#!/usr/bin/env python3
"""AM-139: what is added in the phone app reaches the box quickly.

  1. a library save that lands WHILE a round runs is not lost (the round's
     own pauses used to clear the wake): the next round starts at once
  2. that round syncs the new entry FIRST, before the rest of the library
  3. what playback interrupted is kept past SYNC_RETRY_MAX_S and tried
     again when the box turns quiet — not parked for the 6 h interval
  4. a save while interrupted work is owed still starts a full round
"""
import json
import os
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["VIBB_STATE"] = tempfile.mkdtemp()
os.environ["VIBB_LIBRARY"] = os.path.join(os.environ["VIBB_STATE"], "lib.json")
os.environ.update({"VIBB_SYNC_RETRY_QUIET": "0.2", "VIBB_SYNC_RETRY_MAX": "0.5",
                   "VIBB_SYNC_RETRY_POLL": "0.05", "VIBB_SYNC_STAGGER": "0",
                   "VIBB_SYNC_BUSY_RECHECK": "1", "VIBB_SYNC_DELAY": "0",
                   "VIBB_SYNC_SETTLE": "0.1"})
sys.path.insert(0, os.path.join(REPO, "pi"))
from vibb import library as lib  # noqa: E402
lib.SYNC_BUSY_RECHECK_S = 0.1

BUSY = [False]
lib.BUSY_CHECK = lambda: BUSY[0]
lib._last_sweep = lambda: 0.0
lib.sync_profile_sections = lambda: None
lib.content.ensure_spotify_art = lambda targets: None
lib.content.shrink_covers = lambda: None
lib.content.newest_episode_id = lambda t: None
lib._mark_new_seen = lambda t, nid: None
CALLS = []          # feed urls, in the order they were synced
HOOK = [None]       # called inside a sync (to save mid-round)
YIELD = set()       # urls whose sync is "interrupted by playback"


def feed(x):
    return f"https://example.com/{x}.xml"


def fake_sync_one(argv, mod=None):
    CALLS.append(argv[1])
    if HOOK[0]:
        h, HOOK[0] = HOOK[0], None
        h()
    if argv[1] in YIELD:
        raise lib.SweepYield()
    return True     # "downloaded": the round breathes, and that pause clears the wake


lib._sync_one = fake_sync_one


def save(names):
    with open(os.environ["VIBB_LIBRARY"], "w") as f:
        json.dump({"sections": [{"name": "S", "entries": [
            {"name": n, "target": feed(n), "cache": 5} for n in names]}]}, f)


def wait_for(cond, what, t=6.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError(f"{what}: {CALLS}")


assert [e["target"] for s in lib.load_library()["sections"] for e in s["entries"]] == [], \
    "an empty library to start"
save(["a", "b", "c"])


def add_new():                      # the parent adds "new" while "a" downloads
    save(["a", "b", "c", "new"])
    lib.wake_sync()


HOOK[0] = add_new
threading.Thread(target=lib._cache_sweeper, daemon=True).start()
wait_for(lambda: len(CALLS) >= 7, "a second round must start by itself")
assert CALLS[:3] == [feed("a"), feed("b"), feed("c")], CALLS
print("1. a save during a running round starts the next round at once OK")
assert CALLS[3] == feed("new"), f"the new entry goes first: {CALLS[3:]}"
assert CALLS[4:7] == [feed("a"), feed("b"), feed("c")], CALLS
print("2. the new entry is synced before the rest of the library OK")

# 3. "late" is interrupted and the box stays busy past SYNC_RETRY_MAX_S
time.sleep(0.4)
CALLS.clear()
YIELD.add(feed("late"))
HOOK[0] = lambda: BUSY.__setitem__(0, True)     # playback starts mid-download
save(["a", "b", "c", "new", "late"])
lib.wake_sync()
wait_for(lambda: feed("late") in CALLS, "the round with 'late' must run")
assert CALLS[0] == feed("late"), CALLS
time.sleep(1.2)                                  # > SYNC_RETRY_MAX_S, still busy
n = CALLS.count(feed("late"))
assert n == 1, f"nothing runs while the box is busy ({n})"
YIELD.clear()
BUSY[0] = False
wait_for(lambda: CALLS.count(feed("late")) == 2, "the kept download must be retried once quiet")
assert lib._SAVES[0] == 2, "no save was needed to get it"
print("3. interrupted work is kept past the retry bound and done when quiet OK")

# 4. a save while work is owed -> a full round, the new one first
time.sleep(0.4)
CALLS.clear()
YIELD.add(feed("x"))
HOOK[0] = lambda: BUSY.__setitem__(0, True)
save(["a", "b", "c", "new", "late", "x"])
lib.wake_sync()
wait_for(lambda: feed("x") in CALLS, "round with x")
time.sleep(0.8)
YIELD.clear()
CALLS.clear()
save(["a", "b", "c", "new", "late", "x", "y"])
lib.wake_sync()
BUSY[0] = False
# the stalled round finishes (it loaded the library before "y"), then the
# next one starts by itself with "y" in front
wait_for(lambda: feed("y") in CALLS and CALLS.count(feed("c")) >= 2,
         "a full round after the save")
iy = CALLS.index(feed("y"))
assert CALLS[iy + 1:iy + 4] == [feed("a"), feed("b"), feed("c")], CALLS
assert feed("x") in CALLS, "the owed one is synced too"
print("4. a save while work is owed starts a full round OK")
print("\nall sweep_new_first checks passed")
