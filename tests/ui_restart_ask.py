#!/usr/bin/env python3
"""Hold A in now-playing: "Fra starten?" (owner 2026-12-15).

Over the dimmed now-playing card, with the episode's name, A ja / B nei
and a bar that runs out in RESTART_ASK_S. No is the default: nothing
pressed and it goes, the episode plays on. A says yes: one deliberate
/seek to 0 (the daemon writes the bookmark there). Any other button is
no, and is swallowed — B must not ALSO step to the previous episode.
Nothing to restart (live radio) or a popup that owns A: a held A is a
plain A, so it never does nothing."""
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "pi"))
os.environ["VIBB_RUN"] = tempfile.mkdtemp()
os.environ.setdefault("VIBB_UI_PNG", "/dev/null")
os.environ["VIBB_EMOJI"] = "0"

import ui  # noqa: E402
from PIL import Image  # noqa: E402

ui.SEEK_POST_MIN_S = 0.02
POSTS = []


def fake_post(p, b=None, timeout=None):
    POSTS.append((p, b))
    return {"routed": "mpv", "position": (b or {}).get("position")}


ui.api_post = fake_post
ui.api_get = lambda p, timeout=None: {}


class FakeDisplay:
    on = True

    def show(self, img):
        pass

    def set_backlight(self, on):
        pass

    def set_brightness(self, b):
        pass


class FakeInputs:
    gesture_mode = True
    b_hold = False
    down = {}

    def poll(self, timeout):
        return []


def app_now(**status):
    a = ui.App(FakeDisplay(), FakeInputs())
    a.view = "now"
    a.system = {"battery": 50}
    a._force_poll = lambda: None
    a.status = {"title": "Det store togrøveriet", "playing": True,
                "duration": 640.0, "position": 574.0, "target": "t1",
                "episode_id": "e13", **status}
    return a


def posts(path, wait=1.0):
    end = time.monotonic() + wait
    while time.monotonic() < end:
        hit = [b for p, b in POSTS if p == path]
        if hit:
            return hit
        time.sleep(0.02)
    return []


def asking(a):
    return time.monotonic() < a.restart_ask_until


# 1. hold A asks, and asks only: nothing is sent yet
POSTS.clear()
app = app_now()
app.handle("a_long")
assert asking(app), "hold A must put the question up"
assert ui.RESTART_ASK_S == 5.0
time.sleep(0.1)
assert POSTS == [], POSTS
print("1. hold A asks, sends nothing OK")

# 2. A = yes: one seek to 0, the question goes
app.handle("a")
assert not asking(app)
got = posts("/seek")
assert got and got[-1]["position"] == 0.0, POSTS
assert not posts("/playpause", wait=0.1), "yes is not also a pause"
assert app.status["position"] == 0.0, "the card shows 0:00 at once"
print("2. A: seek to 0:00 OK")

# 3. B = no, swallowed: no seek and NO prev
POSTS.clear()
app = app_now()
app.handle("a_long")
app.handle("b")
assert not asking(app)
time.sleep(0.15)
assert POSTS == [], POSTS
print("3. B: no, and no previous-episode on top OK")

# 4. any other button is no too (Y must not skip)
POSTS.clear()
app = app_now()
app.handle("a_long")
app.handle("y")
time.sleep(0.15)
assert not asking(app) and POSTS == [], POSTS
print("4. Y: no, swallowed OK")

# 5. nothing pressed: it runs out, and the next A is play/pause again
POSTS.clear()
app = app_now()
app.handle("a_long")
app.restart_ask_until = time.monotonic() - 0.01   # the 5 s went by
app.handle("a")
assert posts("/playpause"), POSTS
assert not posts("/seek", wait=0.1), "an expired question says no"
print("5. timeout = no; A is play/pause again OK")

# 6. live radio (no duration): a held A is a plain A
POSTS.clear()
app = app_now(duration=None)
app.handle("a_long")
assert not asking(app)
assert posts("/playpause"), POSTS
print("6. live: hold A = play/pause OK")

# 7. a popup that owns A keeps it (the speaker is off: A plays here)
POSTS.clear()
app = app_now(bt_waiting=True)
app.handle("a_long")
assert not asking(app), "the speaker popup outranks the question"
print("7. a popup keeps A OK")

# 8. the episode ran out under the question: yes restarts nothing
POSTS.clear()
app = app_now()
app.handle("a_long")
app.status = dict(app.status, episode_id="e14", title="Fengselsflukt")
app.handle("a")
time.sleep(0.15)
assert not posts("/seek", wait=0.1), "never restart a track nobody asked about"
print("8. track changed: yes does nothing OK")

# 9. outside now-playing a stray a_long is a plain A
app = app_now()
app.view = "home"
picked = []
app.select = lambda: picked.append(1)
app.handle("a_long")
assert picked == [1]
print("9. a_long outside now-playing = A OK")

# 10. drawn over the dimmed card; the bar runs and makes the loop repaint;
#     gone when the time is up
app = app_now()
app.handle("a_long")
img = Image.new("RGB", (ui.W, ui.H), ui.BG)
app.notice_anim = False
app.render_now(ui._draw(img), img)
fill = ui.NOTICE_TONES["wait"][0]
x0, y0, x1, y1 = ui.NOTICE_BOX
assert img.getpixel((x1 - 20, y0 + 70)) == fill, img.getpixel((x1 - 20, y0 + 70))
assert app.notice_anim, "the countdown must keep the screen repainting"
app.restart_ask_until = time.monotonic() - 0.01
img2 = Image.new("RGB", (ui.W, ui.H), ui.BG)
app.notice_anim = False
app.render_now(ui._draw(img2), img2)
assert img2.getpixel((x1 - 20, y0 + 70)) != fill, "it must be gone"
print("10. drawn with a running bar, gone after OK")

print("RESTART ASK OK")
