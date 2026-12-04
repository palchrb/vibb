#!/usr/bin/env python3
"""AM-148: one journal line that settled why two Spotify SHOWS ended every
warm pass as "partial".

The forward walk knows `skip_next` only. When the item it stands on is not
wanted and the context ends there (_queue_ends), it stops — and whatever
is still unwarmed behind it stayed unwarmed, pass after pass. The line
says where that was:

    warm: <uri>: ends at <cur> (row i/N), k rows behind unwarmed, m ahead

  k > 0 on the LAST row   `play uri=<show>` lands late in the list; the
                          rows before it are out of a forward walk's reach
  a row that is NOT last  _queue_ends misreads a show's upcoming entries

The Zero answered (2026-12-04): the first reading, both shows. AM-157
walks back to those rows now (tests/soloist_warm_back.py), so the line is
logged after that walk and only for rows it could NOT warm — here the
fake's skip_prev does not move (FAKE.prev_floor), which is as far as the
box's own skip_prev is known to reach until it is measured.

  E1 the line's numbers, straight from soloistd.warm_ends_line
  E2 the pass against the shared fake Soloist with `play` landing on the
     last row (FAKE.play_lands) and a skip_prev that goes nowhere: the
     line appears once per pass with the right numbers, the result stays
     "partial", nothing new is warmed
"""
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tests"))
sys.path.insert(0, os.path.join(REPO, "pi"))
from soloist_fakes import (CTX, TRACKS, FAKE, start_sidecar, get, post,  # noqa: E402
                           wait_state, install_pw_dump)

os.environ["VIBB_STATE"] = tempfile.mkdtemp()     # importing soloistd reads its stores
import soloistd  # noqa: E402

# ---- E1: the numbers -----------------------------------------------------------
order = [f"s:{i}" for i in range(6)]
line = soloistd.warm_ends_line
# the hypothesis: the walk stands on the LAST row, four rows behind it unwarmed
assert line("spotify:show:x", order, ["s:4", "s:5"], [], "s:5") == \
    "warm: spotify:show:x: ends at s:5 (row 6/6), 4 rows behind unwarmed, 0 ahead"
# the other reading: the "end" is not the last row — rows AHEAD are unwarmed too
assert line("spotify:show:x", order, ["s:2"], [], "s:2") == \
    "warm: spotify:show:x: ends at s:2 (row 3/6), 2 rows behind unwarmed, 3 ahead"
# an unavailable row is not an unwarmed one
assert line("spotify:show:x", order, ["s:4", "s:5"], ["s:0", "s:1"], "s:5") == \
    "warm: spotify:show:x: ends at s:5 (row 6/6), 2 rows behind unwarmed, 0 ahead"
# the current item is not in the remembered order at all
assert line("spotify:show:x", order, ["s:5"], [], "s:other") == \
    "warm: spotify:show:x: ends at s:other (row ?/6), ? rows behind unwarmed, ? ahead (5 unwarmed)"
# nothing left unwarmed (a verify walk that simply reached the end): no line
assert line("spotify:show:x", order, list(order), [], "s:5") is None
assert line("spotify:show:x", order, order[:4], order[4:], "s:5") is None
print("E1. the line: last row + rows behind, a row that is not last, unknown row, nothing left OK")


# ---- E2: the pass, `play` landing on the last row ----------------------------------
def health(base):
    return get(base, "/soloist/health")[1]


def wait_for(base, pred, timeout, what):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        h = health(base)
        if pred(h):
            return h
        time.sleep(0.1)
    raise AssertionError(f"{what}: {health(base)}")


FAKE.status, FAKE.context, FAKE.idx = "idle", None, 0
FAKE.fetch_mode = "fast"
FAKE.received.clear()
install_pw_dump("follow", null=True)
LAST = TRACKS[-1]
FAKE.play_lands = len(TRACKS) - 1         # `play uri=` starts on the LAST row
FAKE.prev_floor = len(TRACKS) - 1         # ... and skip_prev does not move from it (AM-157)
p, base, data = start_sidecar()
FAKE.cached_uris = {LAST}                 # (start_sidecar resets the fake's cache view)
wait_state(base, "ok")
try:
    # the first pass: the landing row itself is wanted — dwelled (already in
    # the cache), then the context ends. The fake's history is 2 deep, so the
    # remembered order is the two rows before it and the row itself.
    code, r = post(base, "/cache/download", {"uri": CTX})
    assert code == 202, (code, r)
    h = wait_for(base, lambda h: h["warming"] is None and h["warm_last"], 60, "first pass")
    assert h["warm_last"]["result"] == "partial", h["warm_last"]
    ledger = json.load(open(os.path.join(data, "vibb", "ledger.json")))
    assert ledger[CTX]["warmed"] == [LAST], ledger[CTX]
    code, lst = get(base, "/context/tracks?uri=" + CTX)
    assert [x["uri"] for x in lst["tracks"]] == TRACKS[-3:], lst
    first, log1 = h["warm_last"]["started"], open(p.logpath).read()

    # every pass after it: the landing row is warm, so it is not wanted; the
    # context ends there and the two rows behind it are not reached (the
    # walk back stops at its first step)
    for n in (2, 3):
        code, r = post(base, "/cache/download", {"uri": CTX})
        assert code == 202, (code, r)
        h = wait_for(base, lambda h: h["warming"] is None and h["warm_last"]
                     and h["warm_last"]["started"] != first, 60, f"pass {n}")
        log2 = open(p.logpath).read()[len(log1):]
        want = f"warm: {CTX}: ends at {LAST} (row 3/3), 2 rows behind unwarmed, 0 ahead"
        assert log2.count(want) == 1, log2[-2000:]
        assert log2.count(": ends at ") == 1, f"one line per uri per pass: {log2[-2000:]}"
        assert log2.count("walk back stopped at") == 1, log2[-2000:]
        assert h["warm_last"]["result"] == "partial", f"rows it cannot reach stay unwarmed: {h['warm_last']}"
        ledger = json.load(open(os.path.join(data, "vibb", "ledger.json")))
        assert ledger[CTX]["warmed"] == [LAST] and not ledger[CTX].get("complete"), ledger[CTX]
        first, log1 = h["warm_last"]["started"], open(p.logpath).read()
except AssertionError:
    print("--- sidecar log ---"); print(open(p.logpath).read()[-3000:]); raise
finally:
    FAKE.play_lands = FAKE.prev_floor = 0
    p.terminate(); p.wait(5)
print("E2. play lands on the last row: 'ends at … (row 3/3), 2 rows behind unwarmed, 0 ahead' "
      "once per pass, still partial OK")

print("\nall soloist_warm_ends checks passed")
