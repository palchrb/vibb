#!/usr/bin/env python3
"""AM-161: every Soloist build is ASKED for `skip_to` on `play` (issue #9
at github.com/spotify/soloist — the documented `play` takes a uri only,
which is why resuming at song 44 is 43 silent skips).

1. a build that starts the list there: no walk at all, and the journal
   says so once.
2. a build that ignores the field: the walk, exactly as before.
3. a build that refuses the field: the same play again without it, then
   the walk — and that process is not asked again.
4. a timeout is not a refusal (a second `play` would start the list
   twice); a failing play is not blamed on the field.
5. a target that IS row 1 proves nothing; the question stays open.
6. a new Soloist process is asked afresh; VIBB_SOLOIST_SKIP_TO=0 never asks.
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
ORDER = [f"spotify:track:t{i}" for i in range(1, 6)]
LOGS = []
s.log = LOGS.append


class Eng(s.Engine):
    """mode: honours | ignores | refuses | timeout | dead"""

    def __init__(self, mode):
        self.mode = mode
        self.mirror_lock = threading.Lock()
        self.pb = {"item": None, "status": "idle", "volume": 55,
                   "context": {}, "position": {"position_ms": 0, "speed": 1.0,
                                               "timestamp_ms": time.time() * 1000}}
        self.auth = {"logged_in": True, "device_name": "box"}
        self.pending_uri = None
        self.meta, self.ledger = {}, {}
        self.orders = {URI: {"tracks": list(ORDER)}}
        self.box_context = None
        self.state = "ok"
        self._frozen = None
        self._boot_blank = False
        self._shrouded = False
        self._skip_to = None
        self.sent = []

    def mark(self):
        return 0

    def _at(self, uri):
        self.pb["item"] = {"uri": uri}

    def cmd(self, command, **kw):
        self.sent.append((command, kw))
        cur = (self.pb.get("item") or {}).get("uri")
        if command == "play" and kw.get("uri"):
            if "skip_to" in kw:
                if self.mode == "refuses":
                    return False, {"type": "error", "message": "unknown field skip_to"}
                if self.mode == "timeout":
                    return False, {"type": "error", "message": "timeout"}
            if self.mode == "dead":
                return False, {"type": "error", "message": "not active"}
            self._at(kw["skip_to"] if self.mode == "honours" and "skip_to" in kw
                     else ORDER[0])
        elif command == "skip_next":
            self._at(ORDER[ORDER.index(cur) + 1])
        return True, {}

    def wait_event(self, *a, **k):
        return {"type": "track_changed"}

    def _hold_volume(self, *a, **k):
        pass

    def _snapshot_listing(self, uri, complete=None):
        return []


def run(mode, target=ORDER[3], eng=None):
    e = eng or Eng(mode)
    del e.sent[:]
    del LOGS[:]
    e.pb["context"] = {}                 # a new context every time
    e.pb["item"] = None
    r = e.play({"uri": URI, "skip_to_uri": target})
    plays = [kw for c, kw in e.sent if c == "play" and kw.get("uri")]
    skips = sum(1 for c, _ in e.sent if c == "skip_next")
    return e, r, plays, skips


# 0. the verdict, pure
V = s.skip_to_verdict
assert V(ORDER[3], ORDER[3], ORDER) is True
assert V(ORDER[0], ORDER[3], ORDER) is False
assert V(ORDER[0], ORDER[0], ORDER) is None, "row 1 proves nothing"
assert V(None, ORDER[3], ORDER) is None and V(ORDER[3], ORDER[3], []) is None
print("0. verdict: there / not there / cannot tell OK")

# 1. honoured: one play, no skip, said once
e, r, plays, skips = run("honours")
assert r[0] and plays == [{"uri": URI, "skip_to": ORDER[3]}], plays
assert skips == 0 and e._current_uri() == ORDER[3], (skips, e.sent)
assert e._skip_to is True
assert sum("STARTS a list at skip_to" in m for m in LOGS) == 1, LOGS
assert any("no walk (already on the row)" in m for m in LOGS), LOGS
e, r, plays, skips = run("honours", eng=e)
assert skips == 0 and not any("STARTS a list" in m for m in LOGS), \
    "the verdict is journalled once per process"
print("1. a build that starts at skip_to: no walk, journalled once OK")

# 2. ignored: the walk as before, and the field is dropped afterwards
e, r, plays, skips = run("ignores")
assert r[0] and plays == [{"uri": URI, "skip_to": ORDER[3]}], plays
assert skips == 3 and e._current_uri() == ORDER[3], (skips, e.sent)
assert e._skip_to is False and any("ignores skip_to" in m for m in LOGS)
e, r, plays, skips = run("ignores", eng=e)
assert plays == [{"uri": URI}] and skips == 3, plays
print("2. a build that ignores it: the walk exactly as before OK")

# 3. refused: asked again without, walked, never asked again
e, r, plays, skips = run("refuses")
assert r[0] and plays == [{"uri": URI, "skip_to": ORDER[3]}, {"uri": URI}], plays
assert skips == 3 and e._skip_to is False
assert any("refuses skip_to (unknown field skip_to)" in m for m in LOGS), LOGS
e, r, plays, skips = run("refuses", eng=e)
assert plays == [{"uri": URI}], f"a refusing build is asked once: {plays}"
print("3. a build that refuses it: one retry without, then not asked again OK")

# 4. a timeout is not a refusal; a dead play is not the field's fault
e, r, plays, skips = run("timeout")
assert r[0] is False and len(plays) == 1, \
    f"no second play after a timeout — the first may still land: {plays}"
assert e._skip_to is None
e, r, plays, skips = run("dead")
assert r[0] is False and len(plays) == 2 and e._skip_to is None, \
    "the play fails without the field too: nothing learned about the field"
assert e._shrouded is False
print("4. timeout: no double start; a failing play teaches nothing OK")

# 5. row 1 as the target: cannot tell, keep asking
e, r, plays, skips = run("ignores", target=ORDER[0])
assert r[0] and skips == 0 and e._skip_to is None, e._skip_to
e, r, plays, skips = run("ignores", eng=e)
assert plays == [{"uri": URI, "skip_to": ORDER[3]}] and e._skip_to is False
print("5. a bookmark on row 1 leaves the question open OK")

# 6. a new process is asked afresh; the switch
src = open(s.__file__, encoding="utf-8").read()
i = src.index("self.child = subprocess.Popen(argv")
assert "self._skip_to = None" in src[i - 200:i], \
    "a restarted Soloist may be a new build: ask it again"
s.SKIP_TO_PROBE = False
e, r, plays, skips = run("honours")
assert plays == [{"uri": URI}] and skips == 3 and e._skip_to is None
s.SKIP_TO_PROBE = True
e, r, plays, skips = run("honours", target=None)   # a plain start: no field
assert plays == [{"uri": URI}], plays
print("6. asked again per process; VIBB_SOLOIST_SKIP_TO=0 and plain starts never ask OK")

print("\nall soloist_skip_to_probe checks passed")
