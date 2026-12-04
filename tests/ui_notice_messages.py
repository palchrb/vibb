#!/usr/bin/env python3
"""AM-144: the messages that own the whole screen come in the notice box.

"Fetching episodes ...", "Connected!", "Shutting down ... (A confirms, B
cancels)" were plain text in the middle of a blank screen — the one place
the box still spoke in sentences. Now: icon, short title, one line, and
for a question the two buttons as chips in the card ("A slå av  B avbryt").

Pins: the new texts exist in both languages and stay within 85 % of their
slot (the panel's DejaVu runs wider than the stand-in font); the power
icon; a message paints once, inside the box, in the box's language; a
NAME goes on the line untranslated and is cut, never the "?" of a title;
the shut-down question still powers off only on A; what does NOT fit one
line (hotspot name + password, the car steps, an error's own words) is
still plain text."""
import os
import re
import sys
import time
import types

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "pi"))
os.environ.setdefault("VIBB_UI_PNG", "/dev/null")

import ui  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402
from vibb import icons, strings  # noqa: E402

DEJAVU = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
if os.path.exists(DEJAVU):
    f_med, f_small = ImageFont.truetype(DEJAVU, 17), ImageFont.truetype(DEJAVU, 13)
else:
    nun = os.path.join(REPO, "pi", "art", "Nunito.ttf")
    f_med, f_small = ImageFont.truetype(nun, 20), ImageFont.truetype(nun, 16)
ui.F_MED, ui.F_SMALL = f_med, f_small
d = ImageDraw.Draw(Image.new("RGB", (ui.W, ui.H)))
src = open(ui.__file__, encoding="utf-8").read()
ROOM = 0.85

# 1. the new texts: both languages, a measured slot each, 85 % of it at most
new = [k for k in strings.STR if k.startswith("m_")]
assert len(new) >= 30, new
titles = [k for k in strings.TITLES if k.startswith("m_")]
lines = [k for k in strings.LINES if k.startswith("m_")]
rows = [r for r in strings.CHIP_ROWS if any(k.startswith("m_") for k in r)]
assert set(new) == set(titles) | set(lines) | {k for r in rows for k in r}
for lang in strings.LANGS:
    for key in titles:
        text = strings.t(key, lang)
        assert text and text[0].isupper(), f"title {key}/{lang}: {text!r}"
        w = d.textlength(text.replace("{name}", ""), font=f_med)
        cap = ui.NOTICE_TEXT_W * (0.5 if "{name}" in text else ROOM)
        assert w <= cap, f"title {key}/{lang} is {w:.0f}px > {cap:.0f}"
    for key in lines:
        w = d.textlength(strings.t(key, lang), font=f_small)
        assert w <= ui.NOTICE_TEXT_W * ROOM, f"line {key}/{lang} is {w:.0f}px"
    for row in rows:
        x = ui.NOTICE_CHIP_X
        for key in row:
            x = ui.notice_chip(d, x, 0, "A", strings.t(key, lang))
        assert x - 10 - ui.NOTICE_CHIP_X <= ui.NOTICE_CHIP_W * ROOM, \
            f"chips {row}/{lang} need {x - 10 - ui.NOTICE_CHIP_X}px"
used = set(re.findall(r'"(m_\w+)"', src))
assert used == set(new), f"m_ keys unused or unknown: {used ^ set(new)}"
print(f"1. {len(new)} new texts in both languages, each within 85 % of its slot OK")

# 2. the power icon, and the notice knows bt / plain Wi-Fi / power
assert "power" in icons.KINDS
m = icons.mask("power", 24)
assert m.getbbox() and any(0 < v < 255 for v in set(m.getdata()))
big = icons.mask("power", 96)
assert big.getpixel((48, 10)) > 200, "the stroke stands at the top"
assert big.getpixel((33, 14)) == 0 and big.getpixel((63, 14)) == 0, "the ring is open at the top"
assert big.getpixel((48, 87)) > 200 and big.getpixel((48, 60)) == 0, "a ring, not a disc"
assert ui.NOTICE_ICONS["bt"] == "bt" and ui.NOTICE_ICONS["power"] == "power"
assert ui.NOTICE_ICONS["net"] == "wifi" and ui.NOTICE_ICONS["wifi"] == "nowifi"
assert set(ui.NOTICE_ICONS.values()) <= set(icons.KINDS)
for kind, (tone, icon) in ui.MESSAGE_KINDS.items():
    assert tone in ui.NOTICE_TONES and icon in ui.NOTICE_ICONS, kind
print("2. the power icon: a ring open at the top and a stroke; bt/net/power in the notice OK")


class Disp:
    img = None

    def show(self, img):
        self.img = img.copy()
        self.shown = getattr(self, "shown", 0) + 1


def mkapp(lang=0):
    a = object.__new__(ui.App)
    a.settings, a.system, a.display = {"ui_lang": lang}, {}, Disp()
    return a


BLANK = Image.new("RGB", (ui.W, ui.H), ui.BG)
x0, y0, x1, y1 = ui.NOTICE_BOX

# 3. a message: the notice box on a blank screen, once, in the box's language
seen = []
for kind in ui.MESSAGE_KINDS:
    a = mkapp()
    a.draw_notice_message(kind, "m_wait", "m_fetching")
    img = a.display.img
    assert a.display.shown == 1 and img.size == (ui.W, ui.H)
    assert img.getpixel((x0 + 60, y0 + 70)) == ui.NOTICE_TONES[ui.MESSAGE_KINDS[kind][0]][0]
    for box in ((0, 24, ui.W, y0), (0, y1 + 1, ui.W, ui.H), (0, y0, x0, y1), (x1 + 1, y0, ui.W, y1)):
        assert img.crop(box) == BLANK.crop(box), f"{kind}: paint outside the box at {box}"
    assert img not in seen, f"{kind} looks like another kind"
    seen.append(img)
no, en = mkapp(0), mkapp(1)
for a in (no, en):
    a.draw_notice_message("power", "m_off_q", "m_box_off",
                          chips=(("A", "m_chip_turn_off"), ("B", "m_chip_cancel")))
assert no.display.img != en.display.img, "the message ignores the language"
plain = mkapp()
plain.draw_notice_message("power", "m_off_q", "m_box_off")
chip_row = (x0, y1 - 32, x1, y1)
assert plain.display.img.crop(chip_row) != no.display.img.crop(chip_row), "no chips painted"
assert plain.display.img.crop((x0, y0, x1, y1 - 32)) == no.display.img.crop((x0, y0, x1, y1 - 32))
# static: the callers block in a request right after, nothing would repaint
real_mono = time.monotonic
frames = []
for now in (10.0, 10.0 + ui.NOTICE_DOT_S, 10.0 + 2 * ui.NOTICE_DOT_S):
    ui.time.monotonic = lambda now=now: now
    a = mkapp()
    a.draw_notice_message("wait", "m_wait", "m_fetching")
    frames.append(a.display.img)
ui.time.monotonic = real_mono
assert frames[0] == frames[1] == frames[2], "a blocking wait must not show dots that stand still"
body = src[src.index("    def draw_notice_message("):src.index("    def draw_message(")]
assert "dots" not in body.split('"""')[2]
print("3. every kind paints the box and nothing else, once, static, in both languages OK")

# 4. a NAME: on the line as it is (never translated), cut with an ellipsis;
#    in a title the name is cut and the "?" stays
CALLS = []
real_notice = ui.notice
ui.notice = lambda dd, *a, **k: (CALLS.append(a), real_notice(dd, *a, **k))[1]
a = mkapp()
a.draw_notice_message("bt", "m_connecting", line="Shut down")
assert CALLS[-1][:4] == ("wait", "bt", "Kobler til", "Shut down"), CALLS[-1]
a.draw_notice_message("wait", "m_start_q", "m_vibb_pause", name="Kodi",
                      chips=(("A", "m_chip_start"), ("B", "m_chip_cancel")))
assert CALLS[-1] == ("wait", "wait", "Starte Kodi?", "Vibb tar pause",
                     [("A", "start"), ("B", "avbryt")]), CALLS[-1]
a.draw_notice_message("wait", "m_start_q", name="Et veldig langt navn på en ekstra")
title = CALLS[-1][2]
assert title.startswith("Starte Et") and title.endswith("…?"), title
assert d.textlength(title, font=f_med) <= ui.NOTICE_TEXT_W, title
a.draw_notice_message("ok", "m_connected", line="Høyttaleren på det store kjøkkenet")
img = a.display.img
edge = set(img.crop((x1 - 9, y0 + 12, x1, y1 - 12)).getdata())
assert edge == {ui.NOTICE_TONES["good"][0]}, "a long name runs to the box edge"
print("4. names stay untranslated and are cut; a title keeps its question mark OK")

# 5. the flows. Shut down / Restart: the question with A/B chips, the
#    power-off only on A, and never inverted
POSTS, PLAIN = [], []
ui.api_post = lambda path, body=None, timeout=15: POSTS.append((path, body)) or {"ok": True}
ui.api_get = lambda path, timeout=10: {"configured": None, "devices": []}
sleeps = []
ui.time = types.SimpleNamespace(monotonic=time.monotonic, time=time.time,
                                sleep=sleeps.append)


def settings_app():
    a = mkapp()
    a.view, a.stack, a.sel, a.dirty = "settings", [], 0, False
    a.settings.update({"screen_timeout_s": 30, "screen_brightness": 100,
                       "volume_cap": 100, "idle_shutdown_min": 30, "simple_nav": 0})
    a.system = {"wifi": {"enabled": True, "hotspot": False}}
    a.bt, a.status, a.last_system = {"devices": []}, {}, 1e18
    a.draw_message = PLAIN.append
    return a


a = settings_app()
labels = [r[0] for r in a.current_items()]
for label, restart, q, chip in (("Shut down", False, "Slå av?", "slå av"),
                                ("Restart", True, "Omstart?", "omstart")):
    a.sel = labels.index(label)
    CALLS.clear()
    a.confirm = lambda timeout=5: False
    a.select_setting()
    assert POSTS == [], f"{label}: B must not post"
    assert len(CALLS) == 1 and CALLS[0][1] == "power" and CALLS[0][2] == q, CALLS
    assert CALLS[0][4] == [("A", chip), ("B", "avbryt")], CALLS[0]
    a.confirm = lambda timeout=5: True
    a.select_setting()
    assert POSTS == [("/system/shutdown", {"restart": restart})], POSTS
    assert CALLS[-1][2] == ("Starter på nytt" if restart else "Slår av") and CALLS[-1][4] == []
    POSTS.clear()
assert PLAIN == [], PLAIN
print("5. Shut down / Restart ask in the box with A/B chips; only A posts, not inverted OK")

# 6. Bluetooth: waiting names the speaker, success is a tick, and a failure
#    in bluetoothctl's own words stays plain text
a = settings_app()
a.view = "bt"
CALLS.clear()
a.bt_connect("AA:BB", "JBL Go 3")
assert [c[:4] for c in CALLS] == [("wait", "bt", "Kobler til", "JBL Go 3"),
                                 ("good", "ok", "Tilkoblet!", "JBL Go 3")], CALLS
assert PLAIN == [] and sleeps[-1] == 2
ui.api_post = lambda path, body=None, timeout=15: {"ok": False, "output": "x\nFailed to connect: br-connection-refused"}
CALLS.clear()
a.bt_connect("AA:BB", "JBL Go 3")
assert len(CALLS) == 1 and PLAIN == ["Failed to connect: br-connection-refused"], (CALLS, PLAIN)


def boom(*k, **kw):
    raise OSError("timed out")


ui.api_post = boom
PLAIN.clear()
a.bt_connect("AA:BB", "JBL Go 3")
assert PLAIN == ["Feilet: timed out"], PLAIN
print("6. connect: 'Kobler til' + name, a tick on success, the error text as it came OK")

# 7. what does not fit one line is still plain text; nothing else is
for keep in ('password: {password}', "Start pairing from the car's",
             '"Could not start — see journalctl -u vibb-extra"'):
    i = src.index(keep)
    assert "self.draw_message(self.tr(" in src[i - 120:i], f"{keep!r} left the plain screen"
left = re.findall(r'self\.draw_message\(\s*self\.tr\(\s*(?:f?"([^"\n]*)")', src)
assert sorted(set(left)) == sorted({"Failed: {e}", "On your phone, join\\n“{ssid}”\\n",
                                    "Box is visible as a speaker for {n} min.\\n",
                                    "Could not start — see journalctl -u vibb-extra"}), left
assert src.count("self.draw_notice_message(") >= 27, src.count("self.draw_notice_message(")
for gone in ("A confirms, B cancels", "Fetching episodes ...", "Connected!"):
    assert gone not in src and not any(gone in k for k in strings.MENU), gone
print("7. hotspot, car pairing and raw errors stay plain text; the rest is in the box OK")

print("\nUI NOTICE MESSAGES OK — one box for the full-screen messages too.")
