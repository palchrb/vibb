#!/usr/bin/env python3
"""A Spotify pick with the BT speaker off says "speaker off", not
"Spotify is not ready" (field 2026-12-08).

With the output on BT and no transport, the Soloist engine has no sink
(`audio-unbound`) and play() refuses. The screen used to paint the red
"Didn't work / Spotify is not ready / ask a grown-up" card at once and
only switched to the speaker card ("Speaker off / turn it on", X
connects, A plays here) at its next /status poll.

1. daemon: audio-unbound + BT output + no transport -> the answer
   carries bt_waiting (the error stays spotify-audio-unbound).
2. daemon: audio-unbound on the built-in output -> no bt_waiting (that
   is a real engine fault: the red card is right).
3. ui: an answer with bt_waiting arms no red card and paints the
   speaker card at once.
4. ui: an answer without it still paints the red card.
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = tempfile.mkdtemp()
os.environ["VIBB_STATE"] = STATE
os.environ["VIBB_CACHE"] = tempfile.mkdtemp()
os.environ["VIBB_LIBRARY"] = os.path.join(STATE, "lib.json")
os.environ["VIBB_RUN"] = tempfile.mkdtemp()
os.environ.setdefault("VIBB_UI_PNG", "/dev/null")
sys.path.insert(0, os.path.join(REPO, "pi"))

import daemon  # noqa: E402

TARGET = "https://open.spotify.com/playlist/5E6tmZySzQwe88grhIrpbY"
SPAWNED = []
daemon.Orchestrator._spawn = lambda self, t, *a, **k: SPAWNED.append(t)
daemon.Orchestrator._stop_child = lambda self: None
daemon.Orchestrator._ensure_spotify_backend = lambda self: True
daemon._kick_bt_connect = lambda: None
daemon._warm_abort_wait = lambda why: None
daemon._engine_state = lambda: "audio-unbound"
daemon._bt_transport_ready = lambda: False


def play_with(output):
    daemon.current_output = lambda: {"output": output}
    return daemon.ORCH.play(TARGET)


# 1. BT output, speaker off
r = play_with("bt")
assert r.get("error") == "spotify-audio-unbound", r
assert r.get("bt_waiting") is True, r
assert not SPAWNED, SPAWNED
print("1. speaker off on BT: refused with bt_waiting OK")

# 2. built-in output: a real engine fault
r = play_with("local")
assert r.get("error") == "spotify-audio-unbound", r
assert "bt_waiting" not in r, r
print("2. audio-unbound on the built-in output: no bt_waiting OK")

# --- the screen -----------------------------------------------------------

from PIL import Image, ImageDraw  # noqa: E402

import ui  # noqa: E402

DRAWN = []
ui.notice = lambda d, tone, icon, title, *a, **k: DRAWN.append((tone, title))


def app():
    a = type("A", (), {})()
    a.status = {"spotify_state": "audio-unbound", "playing": False}
    a.spot_refused_until = 0.0
    a.spot_wait_until = time.monotonic() + 30
    a.load_until = time.monotonic() + 20
    a.bt_connecting_until = 0.0
    a.volume_flash = 0.0
    a.notice_anim = False
    a.dirty = False
    a._expect_target = None
    a.t = lambda key: key
    return a


def frame(a):
    """The now view's order: speaker card, then the Spotify card."""
    del DRAWN[:]
    d = ImageDraw.Draw(Image.new("RGB", (ui.W, ui.H), ui.BG))
    if not ui.App._bt_overlay(a, d):
        ui.App._spotify_overlay(a, d)
    return list(DRAWN)


# 3. the answer says the speaker is off: the speaker card, at once
a = app()
ui.App._spot_verdict(a, {"error": "spotify-audio-unbound",
                         "spotify_state": "audio-unbound",
                         "bt_waiting": True})
assert a.spot_refused_until == 0.0, "no red card for a speaker that is off"
assert a.status.get("bt_waiting") is True and a.dirty
assert frame(a) == [("bad", "speaker_off")], DRAWN
print("3. screen: 'Speaker off' at once, no 'Spotify is not ready' OK")

# 4. a real engine refusal: the red card as before
a = app()
ui.App._spot_verdict(a, {"error": "spotify-audio-unbound",
                         "spotify_state": "audio-unbound"})
assert a.spot_refused_until > time.monotonic()
assert frame(a) == [("bad", "spotify_refused")], DRAWN
print("4. screen: an engine fault still says 'Spotify is not ready' OK")
