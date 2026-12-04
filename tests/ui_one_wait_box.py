#!/usr/bin/env python3
"""AM-169: one wait for a pick.

A pick arms two things: the loading box (three dots, AM-135) and the blue
"Spotify starting / one moment" card (AM-131), which is drawn INSTEAD of
the dots while the engine reports `starting`. Right after a warm pass or
an output switch the engine restarts, so a pick showed the blue card for
a second or two and then the dots — two boxes in a row for one wait
(owner 2026-12-04).

1. while the loading box is up, the engine's "starting" draws no card.
2. a play/pause press (no loading box) still gets the card.
3. when the dots have given up, the card is what is left.
4. a refusal outranks everything, as before.
"""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "pi"))
os.environ["VIBB_RUN"] = tempfile.mkdtemp()
os.environ.setdefault("VIBB_UI_PNG", "/dev/null")

from PIL import Image, ImageDraw  # noqa: E402

import ui  # noqa: E402

DRAWN = []
ui.notice = lambda d, tone, icon, title, *a, **k: DRAWN.append((tone, title))
BOX = []
ui.loading_box = lambda d, now=None: BOX.append(1)


def app(**kw):
    now = time.monotonic()
    a = type("A", (), {})()
    a.status = {"spotify_state": "starting", "playing": False}
    a.spot_refused_until = 0.0
    a.spot_wait_until = now + 30
    a.load_until = now + 20
    a.volume_flash = 0.0
    a.notice_anim = False
    a._expect_target = None
    a.t = lambda key: key
    for k, v in kw.items():
        setattr(a, k, v)
    return a


def frame(a):
    """The now view's chain for these two: the card, else the dots."""
    del DRAWN[:], BOX[:]
    d = ImageDraw.Draw(Image.new("RGB", (ui.W, ui.H), ui.BG))
    if not ui.App._spotify_overlay(a, d):
        ui.App._loading_overlay(a, d)
    return list(DRAWN), len(BOX)


# 1. a pick while the engine starts: the dots, and only the dots
cards, dots = frame(app())
assert cards == [] and dots == 1, (cards, dots)
print("1. a pick while Spotify starts: the loading box alone OK")

# 2. play/pause has no loading box: the card
cards, dots = frame(app(load_until=0.0))
assert cards == [("wait", "spotify_starting")] and dots == 0, (cards, dots)
print("2. a play/pause press while Spotify starts: the blue card OK")

# 3. the dots gave up (LOADING_MAX_S) and the engine is still starting
cards, dots = frame(app(load_until=time.monotonic() - 1))
assert cards == [("wait", "spotify_starting")] and dots == 0, (cards, dots)
assert ui.LOADING_MAX_S < ui.SPOT_WAIT_S, "the card must outlast the dots"
print("3. after the loading box has given up: the card says why OK")

# 4. a refusal is shown at once, loading or not
cards, dots = frame(app(spot_refused_until=time.monotonic() + 5))
assert cards and cards[0][0] == "bad" and dots == 0, (cards, dots)
print("4. 'Spotify is not ready' still outranks both OK")

# and with the engine up, nothing changes: the dots until it sounds
cards, dots = frame(app(status={"spotify_state": "ok", "playing": False}))
assert cards == [] and dots == 1
print("5. engine up: the dots, as before OK")

print("\nall ui_one_wait_box checks passed")
