#!/usr/bin/env python3
"""AM-139 + AM-171: what is added in the phone app reaches the box
quickly — and a save costs what the save can have changed, no more.

  1. a library save that lands WHILE a round runs is not lost (the round's
     own pauses used to clear the wake): the next round starts at once
  2. that round is a SAVE round: the new entry, and nothing else (AM-171 —
     it used to be the whole library again: two edits in the phone app
     were two full rounds, the Zero 2026-12-04 21:22)
  3. what playback interrupted is kept past SYNC_RETRY_MAX_S and tried
     again when the box turns quiet — not parked for the 6 h interval
  4. a save while interrupted work is owed: the new entry AND the owed
     one, still not the rest
  5. a save that changes nothing a sync cares about fetches nothing
  6. the full round still comes — asked for (a Storytel login) and by the
     clock — and what the last round saw survives a restart
  7. the first save after a daemon start gets the settle wait too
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
wait_for(lambda: len(CALLS) >= 4, "a second round must start by itself")
assert CALLS[:3] == [feed("a"), feed("b"), feed("c")], CALLS
assert CALLS[3] == feed("new"), f"the new entry: {CALLS[3:]}"
print("1. a save during a running round starts the next round at once OK")
time.sleep(0.6)
assert CALLS == [feed("a"), feed("b"), feed("c"), feed("new")], \
    f"a save round is the new entry and nothing else: {CALLS}"
print("2. the save round syncs the new entry only OK")

# 3. "late" is interrupted and the box stays busy past SYNC_RETRY_MAX_S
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
assert set(CALLS) == {feed("late")}, f"and nothing else was touched: {CALLS}"
print("3. interrupted work is kept past the retry bound and done when quiet OK")

# 4. a save while work is owed -> the new one and the owed one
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
# the stalled round ends (it loaded the library before "y"), then the next
# one starts by itself: "y" is new, "x" was never finished
wait_for(lambda: feed("y") in CALLS and feed("x") in CALLS,
         "the new entry and the owed one")
time.sleep(0.6)
assert set(CALLS) == {feed("x"), feed("y")}, \
    f"the rest of the library waits for the full round: {CALLS}"
print("4. a save while work is owed: the new and the owed entry, not the rest OK")

# 5. a save that changes nothing the sync cares about (a name, resume /
#    from start, the order) fetches nothing
time.sleep(0.4)
CALLS.clear()
save(["a", "b", "c", "new", "late", "x", "y"])
lib.wake_sync()
time.sleep(0.8)
assert CALLS == [], f"nothing new: nothing fetched ({CALLS})"
# ...but a changed cache setting is a change
with open(os.environ["VIBB_LIBRARY"]) as f:
    d = json.load(f)
d["sections"][0]["entries"][1]["cache"] = -1          # "b": keep all
with open(os.environ["VIBB_LIBRARY"], "w") as f:
    json.dump(d, f)
lib.wake_sync()
wait_for(lambda: CALLS == [feed("b")], "the re-configured entry")
time.sleep(0.5)
assert CALLS == [feed("b")], CALLS
print("5. nothing changed: nothing fetched; a new cache setting: that entry OK")

# 6. the full round: asked for, and by the clock; the record survives
ALL = [feed(n) for n in ("a", "b", "c", "new", "late", "x", "y")]
CALLS.clear()
lib.wake_sync(full=True)
wait_for(lambda: len(CALLS) >= 7, "a full round on request")
assert sorted(CALLS[:7]) == sorted(ALL), CALLS
with open(lib.SYNCED_FILE) as f:
    seen = json.load(f)
assert seen[feed("b")] == -1 and seen[feed("y")] == 5 and len(seen) == 7, seen
keep = dict(lib._SYNCED)
lib._SYNCED.clear()
lib._synced_load()
assert lib._SYNCED == keep, "what the last round saw is read back after a restart"
time.sleep(0.5)
CALLS.clear()
lib.SYNC_INTERVAL_S = 0.6            # the 6 hours, shortened
lib.wake_sync(full=True)             # (the deadline is set when a full round ends)
wait_for(lambda: len(CALLS) >= 14, "the clock brings the next full round by itself")
assert sorted(CALLS[7:14]) == sorted(ALL), CALLS
print("6. full rounds: on request and by the clock; the record survives a restart OK")

# 7. the first save after a daemon start waits for the edits to settle
src = open(lib.__file__, encoding="utf-8").read()
i = src.index("full = not _sync_wake.wait(due_in)")
head = src[i:src.index("while True:", i)]
assert "if not full:" in head and "_sync_wake.wait(SYNC_SETTLE_S)" in head, \
    "a save that wakes the first round must settle like every later one"
dsrc = open(os.path.join(REPO, "pi", "daemon.py"), encoding="utf-8").read()
assert "_library.wake_sync(full=True)" in dsrc, "a Storytel login asks for the whole shelf"
print("7. the first wake settles too; a Storytel login asks for a full round OK")
print("\nall sweep_new_first checks passed")
