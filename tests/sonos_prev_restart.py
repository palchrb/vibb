#!/usr/bin/env python3
"""prev on a Sonos, url kind (Storytel, podcasts, NRK): more than 5 s
into an episode it restarts THAT episode, also right after the episode
was picked. sonos_pending used to gate it, and only the sharelink poller
ever clears that, so on the url kind prev always went to the episode
before (field 2026-12-15: picked "Det store togrøveriet", pressed prev
to hear it from the top, landed on the one before). A jump still in
flight keeps stepping back: its snapshot is the previous track's. So
does long-form audio (over PREV_RESTART_MAX_S), the box's own rule:
a restart there would cost a book's bookmark."""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k in ("VIBB_RUN", "VIBB_STATE", "VIBB_CACHE"):
    os.environ[k] = TMP
os.environ["VIBB_SETTINGS"] = os.path.join(TMP, "settings.json")
os.environ["VIBB_BT_FILE"] = os.path.join(TMP, "bt-headset")
os.environ["VIBB_BT_LOCKFILE"] = os.path.join(TMP, "bt.lock")
os.environ["VIBB_BT_KICK"] = os.path.join(TMP, "kick")
os.environ["VIBB_BT_QUIET"] = os.path.join(TMP, "quiet")
os.environ["VIBB_SONOS_API"] = "http://127.0.0.1:9"   # never reached
sys.path.insert(0, os.path.join(REPO, "pi"))

import daemon  # noqa: E402

orch = daemon.ORCH
orch._sonos_step_worker = lambda: None   # no SOAP: only the decision
QUEUE = [{"id": str(i), "url": f"/books/{i}.mp3", "title": f"ep {i}"}
         for i in range(21)]


def landed(idx, rel, pending_age=1.0, dur=615.0):
    """The state right after _sonos_play_entry(idx, rel) landed: the
    snapshot seeded with the new track's position, sonos_pending set."""
    orch.sonos_queue, orch.sonos_idx, orch.sonos_kind = QUEUE, idx, "url"
    orch.sonos_pending = (QUEUE[idx]["id"], time.monotonic() - pending_age)
    orch.sonos_opt_pos = None
    orch.sonos_snap = {"armed": True, "transport": "PLAYING",
                       "rel_s": float(rel), "dur_s": dur, "ours": True,
                       "stale_s": 0.0}
    orch.sonos_snap_at = time.monotonic()
    orch._sonos_step_want = None
    orch._sonos_stepping = False
    orch._sonos_start = None
    orch._seek_at = -1e9


# 1. the field case: episode 13 (idx 12) picked at its bookmark (572 s),
#    prev 4 s later -> episode 13 again, from the top, and the bookmark
#    guard is told it was asked for
landed(12, 572.0, pending_age=4.0)
r = orch.sonos_step(-1)
assert r.get("index") == 12, r
assert orch._sonos_step_want == 12, orch._sonos_step_want
assert time.monotonic() - orch._seek_at < 2, "restart not marked as asked"

# 2. the same long after the start (pending is never cleared on url kind)
landed(12, 300.0, pending_age=3600.0)
assert orch.sonos_step(-1).get("index") == 12

# 3. under 5 s in -> the episode before
landed(12, 2.0)
assert orch.sonos_step(-1).get("index") == 11
assert orch._seek_at == -1e9, "a step back is not a restart"

# 4. a jump queued in the coalescer: the snapshot is the old track's,
#    so prev steps back from the WANTED index (the 2026-08-09 mash)
landed(12, 300.0)
orch._sonos_step_want = 13
assert orch.sonos_step(-1).get("index") == 12

# 5. the coalescer still busy with a jump -> step back too
landed(12, 300.0)
orch._sonos_stepping = True
assert orch.sonos_step(-1).get("index") == 11

# 6. a start still on its way to the speaker -> step back
landed(12, 300.0)
orch._sonos_start = {"key": ("t", None)}
assert orch.sonos_step(-1).get("index") == 11

# 7. long-form (a book chapter over 30 min) -> the episode before, as on
#    the box; measured by the speaker or, without that, the shelf's length
landed(12, 572.0, dur=daemon.PREV_RESTART_MAX_S + 1)
assert orch.sonos_step(-1).get("index") == 11
landed(12, 572.0, dur=None)
orch.sonos_queue = [dict(e, dur_s=4 * 3600) for e in QUEUE]
assert orch.sonos_step(-1).get("index") == 11
# unknown length counts as short (the box does the same)
landed(12, 572.0, dur=None)
assert orch.sonos_step(-1).get("index") == 12

# 8. next is untouched by all of this
landed(12, 300.0)
assert orch.sonos_step(1).get("index") == 13

print("ok")
