#!/usr/bin/env python3
"""AM-126 — the speaker's own volume wins once our set has landed.

Before: `_sonos_vol_opt` (the box's last SET) held for the whole session,
so after someone turned the speaker down a box press stepped from the box's
old level and the room jumped back up.

1. our set holds while the speaker still reports the old number (< hold)
2. the speaker confirming our number clears the hold
3. a different number after the hold: the speaker wins, the next press
   steps from it, and the journal names it
4. a change with no set of ours is logged and becomes the base
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k in ("VIBB_RUN", "VIBB_STATE", "VIBB_CACHE"):
    os.environ[k] = TMP
os.environ["VIBB_SETTINGS"] = os.path.join(TMP, "settings.json")
os.environ["VIBB_SONOS_VOL_HOLD"] = "0.3"
sys.path.insert(0, os.path.join(REPO, "pi"))

import daemon  # noqa: E402

LOG = []
daemon.log = lambda m: LOG.append(m)
daemon.go_status = lambda **k: {}
orch = daemon.ORCH
RD = {"renderer": "sonos", "uid": "RINCON_KID", "name": "Bad"}
POSTS = []
daemon._renderer.read = lambda: dict(RD)


def post(path, body=None, timeout=None):
    POSTS.append((path, body))
    return 200, {"ok": True}


daemon._renderer.post = post
orch.source = "sonos"
orch.sonos_snap = {"volume": 40}
orch._sonos_vol_opt = None
orch._sonos_vol_seen = None
orch._sonos_vol_follow(orch.sonos_snap)

# 1. a press: ours is 45; a snapshot still saying 40 does not undo it
r = orch.volume(delta=5)
assert r["volume"] == 45 and POSTS[-1][1]["v"] == 45, (r, POSTS)
orch._sonos_vol_follow({"volume": 40})
assert orch._sonos_vol_opt and orch._sonos_vol_opt[0] == 45
assert orch.volume(delta=5)["volume"] == 50, "a burst steps from our own set"
print("1. our set holds while the speaker is still landing OK")

# 2. the speaker confirms: the hold is gone, nothing logged
LOG.clear()
orch._sonos_vol_follow({"volume": 50})
assert orch._sonos_vol_opt is None and LOG == [], (orch._sonos_vol_opt, LOG)
print("2. the speaker confirming our number clears the hold OK")

# 3. set 55, then the speaker is turned to 20 on its own buttons
orch.volume(delta=5)
time.sleep(0.4)
orch.sonos_snap = {"volume": 20}
orch._sonos_vol_follow(orch.sonos_snap)
assert orch._sonos_vol_opt is None
assert any("speaker volume 20" in m and "outside" in m for m in LOG), LOG
assert orch.volume(delta=5)["volume"] == 25, "steps from the speaker, not 55"
assert orch.get_volume()["volume"] == 25
print("3. after the hold the speaker's number wins; the next press steps from it OK")

# 4. no set of ours: a change is logged and becomes the base
orch._sonos_vol_follow({"volume": 25})
LOG.clear()
orch.sonos_snap = {"volume": 12}
orch._sonos_vol_follow(orch.sonos_snap)
assert LOG == ["sonos: speaker volume 25 -> 12 (outside the box)"], LOG
assert orch.get_volume()["volume"] == 12
assert orch.volume(delta=-5)["volume"] == 7
print("4. an outside change with no set of ours is logged and followed OK")

print("\nall sonos_volume_follow checks passed")
