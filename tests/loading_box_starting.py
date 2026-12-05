#!/usr/bin/env python3
"""AM-173: the loading box stays while a Spotify start is still silent.

A pick of a list with a bookmark showed the dots for about a second and
then a mute card for as long as Soloist skipped to the bookmarked row
(14 s for row 44, owner 2026-12-04 and again 12-05). AM-158 held the
engine's clock at 0 under the volume shroud, but the box was gone before
the engine was even asked: until the loaded track changes, the daemon's
/status presents the tapped list by INTENT — "playing, 1:30 in", the
bookmark — and the screen read that as sound.

/status now says `starting` (the word the Sonos start already used,
AM-147) for the intent card, for a spawned start that has nothing loaded
yet, and for the engine's shrouded walk. The screen keeps the box while
it is said, and puts one up for a start it did not make itself.

daemon
 1. the intent card of a fresh pick says starting.
 2. the engine's shroud says starting; a sounding track does not.
 3. the same list picked again while it sounds: no starting.
 4. play/pause that had to replay the list: starting while the spawn is
    young, not for ever.
 5. the held card never carries an old `starting`.
sidecar
 6. /status says starting exactly while shrouded.
screen
 7. a pick: the box stays through intent and shroud, leaves on sound.
 8. no pick (play/pause, phone app): the box comes with `starting`.
 9. a walk past LOADING_MAX_S keeps the box; STARTING_MAX_S ends it.
10. not over the volume card; not while the tapped card is still up.
"""
import os
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k in ("VIBB_STATE", "VIBB_CACHE", "VIBB_RUN"):
    os.environ[k] = TMP
os.environ["VIBB_LIBRARY"] = os.path.join(TMP, "lib.json")
os.environ.setdefault("VIBB_UI_PNG", "/dev/null")
sys.path.insert(0, os.path.join(REPO, "pi"))

import daemon  # noqa: E402

TARGET = "https://open.spotify.com/playlist/x"
OLD = {"uri": "spotify:track:old", "name": "Old song",
       "artist_names": ["A"], "album_name": "Al", "album_cover_url": "c",
       "duration": 200000, "position": 30000}
BM = {"uri": "spotify:track:t44", "name": "Unbreakable",
      "position": 90000, "duration": 200000, "artists": ["B"]}
NEW = dict(OLD, uri=BM["uri"], name=BM["name"], position=0)

orch = daemon.ORCH
ALIVE = [False]
orch._mpv_alive = lambda: ALIVE[0]
orch.source, orch.target = "spotify", TARGET
daemon.current_output = lambda **_k: {"output": "local"}
daemon._radio.busy = lambda: False
orch._spot_cmd_timeout_at = -1e9
daemon._spotify.read_bookmark = lambda uri: dict(BM)
daemon.content.collection_image = lambda t: "mosaic.png"


def status(go):
    daemon.go_status = lambda **_k: go
    return orch.status()


# 1. just tapped: the engine still holds the previous list's track
orch.spot_pending = {"pre_uri": OLD["uri"], "at": time.monotonic()}
st = status({"track": dict(OLD), "paused": True, "stopped": False})
assert st["title"] == "Unbreakable" and st["playing"] is True, st
assert st["position"] == 90.0, "the card still shows where it will resume"
assert st.get("starting") is True, f"the intent card must say so: {st}"
# ... also while the previous list is still sounding
st = status({"track": dict(OLD), "paused": False, "stopped": False})
assert st.get("starting") is True, st
print("1. the tapped list's intent card says starting OK")

# 2. the engine took the list: shrouded walk, then sound
st = status({"track": dict(NEW), "paused": False, "stopped": False,
             "starting": True})
assert orch.spot_pending is None, "the loaded track changed"
assert st.get("starting") is True and st["position"] == 0, st
st = status({"track": dict(NEW, position=90500), "paused": False,
             "stopped": False})
assert "starting" not in st and st["position"] == 90.5 and st["playing"], st
print("2. shrouded: starting; sounding: not OK")

# 3. the same list picked again while it plays the bookmarked track
orch.spot_pending = {"pre_uri": BM["uri"], "at": time.monotonic()}
st = status({"track": dict(NEW, position=91000), "paused": False,
             "stopped": False})
assert orch.spot_pending is not None and "starting" not in st, st
# ... but shrouded, or paused, it has not sounded yet
st = status({"track": dict(NEW, position=0), "paused": False,
             "stopped": False, "starting": True})
assert st.get("starting") is True, st
st = status({"track": dict(NEW), "paused": True, "stopped": False})
assert st.get("starting") is True, st
orch.spot_pending = None
print("3. the pick already sounds: no box for the 20 s the card is held OK")

# 4. play/pause replayed the list: nothing loaded, a child on its way
orch._go_st_cache = (0.0, None)
ALIVE[0] = True
orch.child_started = time.monotonic() - 1
st = status({"stopped": True})
assert st["title"] == "Unbreakable" and st["playing"] is True, st
assert st.get("starting") is True, st
orch.child_started = time.monotonic() - daemon.SPOT_START_FLAG_S - 1
st = status({"stopped": True})
assert "starting" not in st, "a start that never loads is not a slow one"
ALIVE[0] = False
orch.child_started = time.monotonic() - 1
st = status({"stopped": True})
assert st["playing"] is False and "starting" not in st, st
print("4. a replayed list says starting while its spawn is young OK")

# 5. the hold cache: a fresh trackless answer mid-load keeps the card,
#    never an old flag
status({"track": dict(NEW, position=5000), "paused": False,
        "stopped": False, "starting": True})
st = status({"buffering": True, "stopped": False, "paused": False})
assert st["title"] == "Unbreakable" and "starting" not in st, st
print("5. the held card does not repeat an old starting OK")

# 6. the sidecar says it while shrouded
import soloistd as s  # noqa: E402


class Eng(s.Engine):
    def __init__(self):
        self.mirror_lock = threading.Lock()
        self.pb = {"item": {"uri": "spotify:track:t1", "name": "First",
                            "duration_ms": 200000,
                            "artists": [{"name": "A"}]},
                   "status": "playing", "volume": 55,
                   "context": {"uri": "spotify:playlist:p"},
                   "position": {"position_ms": 5000, "speed": 1.0,
                                "timestamp_ms": time.time() * 1000}}
        self.auth = {"logged_in": True, "device_name": "box"}
        self.pending_uri = None
        self.meta, self.orders, self.ledger = {}, {}, {}
        self.box_context = "spotify:playlist:p"
        self.state = "ok"
        self._frozen = None
        self._boot_blank = False
        self._shrouded = False
        self._skip_to = None


e = Eng()
assert "starting" not in e.status()
e._shrouded = True
assert e.status().get("starting") is True
e._shrouded = False
assert "starting" not in e.status()
print("6. soloistd /status: starting exactly while shrouded OK")

# --- the screen
from PIL import Image, ImageDraw  # noqa: E402

import ui  # noqa: E402

BOX = []
ui.loading_box = lambda d, now=None: BOX.append(1)


def app(status_, **kw):
    a = type("A", (), {})()
    a.status = status_
    a.load_until = 0.0
    a.volume_flash = 0.0
    a.notice_anim = False
    a._expect_target = None
    for k, v in kw.items():
        setattr(a, k, v)
    return a


def frame(a, status_=None):
    if status_ is not None:
        a.status = status_
    del BOX[:]
    d = ImageDraw.Draw(Image.new("RGB", (ui.W, ui.H), ui.BG))
    return bool(ui.App._loading_overlay(a, d)), len(BOX)


INTENT = {"playing": True, "position": 90.0, "starting": True}
SHROUD = {"playing": True, "position": 0, "starting": True}
SOUND = {"playing": True, "position": 90.4}

# 7. a pick
a = app(INTENT, load_until=time.monotonic() + ui.LOADING_MAX_S)
assert frame(a) == (True, 1), "the intent card must not end the box"
assert a.load_until > 0
assert frame(a, SHROUD) == (True, 1)
assert frame(a, SOUND) == (False, 0) and a.load_until == 0.0
assert frame(a) == (False, 0)
# the old reading of the same intent card, for the record
old = app(dict(INTENT, starting=False),
          load_until=time.monotonic() + ui.LOADING_MAX_S)
assert frame(old) == (False, 0), "without the word, position > 0 is sound"
print("7. a pick: dots through intent and shroud, gone on sound OK")

# 8. nobody tapped a tile on this screen
a = app({"playing": True, "position": 90.0})
assert frame(a) == (False, 0)
assert frame(a, SHROUD) == (True, 1) and a.notice_anim
assert frame(a, SOUND) == (False, 0) and a.start_seen == 0.0
print("8. play/pause or the phone app: the box comes with `starting` OK")

# 9. longer than the pick's own limit, shorter than the daemon's leash
a = app(SHROUD, load_until=time.monotonic() - 5)
assert frame(a) == (True, 1), "a 40 s walk is still a start"
a.start_seen = time.monotonic() - ui.STARTING_MAX_S - 1
assert frame(a) == (False, 0), "a daemon stuck on starting must not hold it"
assert ui.STARTING_MAX_S > ui.LOADING_MAX_S
print("9. the box outlives LOADING_MAX_S while told; STARTING_MAX_S ends it OK")

# 10. the volume card wins; the tapped (optimistic) card is not /status
a = app(SHROUD, volume_flash=time.monotonic() + 2)
assert frame(a) == (False, 0)
a = app(SHROUD, _expect_target="t")
assert frame(a) == (False, 0), "an optimistic card carries no daemon word"
a = app({"playing": True, "position": 90.0}, _expect_target="t",
        load_until=time.monotonic() + 20)
assert frame(a) == (True, 1), "the tap's own box, as before"
print("10. never over the volume card; the tapped card is not the daemon OK")

print("\nall loading_box_starting checks passed")
