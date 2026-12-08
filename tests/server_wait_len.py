#!/usr/bin/env python3
"""The wait's length (field tcpdump 2026-12-08: every answer wakes the
box's Wi-Fi radio, so the box may ask for a long hold):

 1. a box that names no length (t=) is held min(VIBB_WAIT_S,
    LEGACY_WAIT_S), what boxes before t= expect from their 65 s socket;
 2. t= above the legacy length is honored up to VIBB_WAIT_S, and never
    past it (the owner's proxies decide the ceiling);
 3. a shorter t= is honored;
 4. a bad t= (not a number, 0, nan, over an hour) is the legacy length;
 5. hold?s= (check.py) is capped at VIBB_WAIT_S + 10, at least 60."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["VIBB_WAIT_S"] = "2"
from server_harness import box, done, link_box, srvconfig, vibbserver  # noqa: E402

A = link_box("Stua", "stua.local")
VER = box("GET", "library", auth=A)[2]["version"]


def held(extra=""):
    t0 = time.monotonic()
    st, _h, r = box("GET", f"wait?v={VER}{extra}", auth=A)
    assert st == 200 and r["version"] == VER, (st, r)
    return time.monotonic() - t0


assert srvconfig.WAIT_S == 2.0 and srvconfig.LEGACY_WAIT_S == 50.0

# 1 ---------------------------------------------------------------------------
srvconfig.LEGACY_WAIT_S = 0.8          # so the legacy cap shows below WAIT_S
took = held()
assert 0.6 <= took < 1.5, took
print("1. no t=: held the legacy length OK")

# 2 ---------------------------------------------------------------------------
took = held("&t=1.6")
assert 1.4 <= took < 2.0, took
took = held("&t=240")
assert 1.8 <= took < 2.8, took
print("2. t= above the legacy length is honored, capped at VIBB_WAIT_S OK")

# 3 ---------------------------------------------------------------------------
took = held("&t=1")
assert 0.8 <= took < 1.5, took
print("3. a shorter t= is honored OK")

# 4 ---------------------------------------------------------------------------
for bad in ("x", "0", "0.5", "nan", "inf", "-5", "99999", ""):
    took = held(f"&t={bad}")
    assert 0.6 <= took < 1.5, (bad, took)
print("4. a bad t= is the legacy length OK")
srvconfig.LEGACY_WAIT_S = 50.0

# 5 ---------------------------------------------------------------------------
assert vibbserver.HOLD_MAX_S == max(60, int(srvconfig.WAIT_S) + 10) == 60
print("5. hold?s= cap follows VIBB_WAIT_S, at least 60 OK")

done("server_wait_len")
