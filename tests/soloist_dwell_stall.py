#!/usr/bin/env python3
"""AM-168, capture only: a "stalled" dwell says what it saw.

Two episodes of a show stall in every warm pass and play at once when
picked (the Zero, 2026-12-04). The dwell waits for the WHOLE file; the
suspicion is that Soloist fetches only the first stretch of a long
episode ahead of the playhead. One line per stall settles it:

  warm: <uri>: stall: 6.2 of 18.4 MB needed (30 min item), grew for 4s,
  waited 9s — no growth for 5s

1. the line.
2. a file that grows and then stops short: "stalled", with the megabytes
   it reached, how long it grew and why the dwell gave up.
3. the verdicts themselves are untouched: whole = fetched, nothing new =
   cached — and neither prints a stall line.
"""
import os
import sys
import tempfile
import threading

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k in ("VIBB_RUN", "VIBB_STATE", "VIBB_CACHE"):
    os.environ[k] = TMP
sys.path.insert(0, os.path.join(REPO, "pi"))
import soloistd as s  # noqa: E402

LOGS = []
s.log = LOGS.append
s.WARM_TICK_S, s.WARM_STALL_S, s.WARM_SETTLE_S, s.WARM_QUIET_S = 0.01, 0.08, 0.05, 0.03

# 1. the line
line = s.dwell_stall_line("spotify:episode:e", 6_200_000, 18_360_000, 1800.0,
                          4.2, 9.4, "no growth for 5s")
assert line == ("warm: spotify:episode:e: stall: 6.2 of 18.4 MB needed (30 min item), "
                "grew for 4s, waited 9s — no growth for 5s"), line
print("1. megabytes got / needed, the item's length, growth, wait, why OK")


class Eng(s.Engine):
    def __init__(self, sizes):
        self.mirror_lock = threading.Lock()
        self.pb = {"item": {"uri": "spotify:episode:e"}}
        self.sizes, self.n = sizes, 0

    def _check(self, gen):
        pass

    def _cache_files(self):
        size = self.sizes[min(self.n, len(self.sizes) - 1)]
        self.n += 1
        return {"/c/f": size} if size else {}


DUR_MS = 1_800_000                      # half an hour
NEED = int(s.WARM_FILL * 1800 * s.WARM_MIN_KBPS * 125)

# 2. grows to 6 MB, then nothing more
del LOGS[:]
e = Eng([1_000_000, 3_000_000, 6_000_000])
assert e._dwell(0, DUR_MS, {}) == "stalled"
stall = [m for m in LOGS if ": stall: " in m]
assert len(stall) == 1, LOGS
assert f"6.0 of {NEED / 1e6:.1f} MB needed (30 min item)" in stall[0], stall[0]
assert "no growth for" in stall[0] and "spotify:episode:e" in stall[0], stall[0]
print("2. a file that stops short: stalled, and the line says where OK")

# 3. the other verdicts, and no stall line for them
del LOGS[:]
e = Eng([NEED // 2, NEED + 1])
assert e._dwell(0, DUR_MS, {}) == "fetched"
e = Eng([0])
assert e._dwell(0, DUR_MS, {}) == "cached"
assert not [m for m in LOGS if ": stall: " in m], LOGS
print("3. fetched and cached are judged as before, silently OK")

print("\nall soloist_dwell_stall checks passed")
