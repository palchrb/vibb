#!/usr/bin/env python3
"""AM-132: the screen's words live in vibb/strings.py in Norwegian and
English, and everything the box tells a child comes in ONE notice box.

Pins: every key exists in both languages; every notice title, line and
chip row FITS its slot in both (the panel holds ~16 title letters and
Norwegian runs long — an ellipsis in a fixed text is a bug); the box's
language follows the ui_lang setting; the waiting dots move with the
clock and ask for repaints; Spotify's two notices show when they should
and only then."""
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "pi"))
os.environ.setdefault("VIBB_UI_PNG", "/dev/null")

import ui  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402
from vibb import strings, sysinfo  # noqa: E402

# 1. both languages, every key
for key, row in strings.STR.items():
    for lang in strings.LANGS:
        assert row.get(lang), f"{key}: no {lang} text"
slots = set(strings.TITLES) | set(strings.LINES) | {k for r in strings.CHIP_ROWS for k in r}
assert slots == set(strings.STR), f"keys without a slot (untested width): {set(strings.STR) ^ slots}"
assert strings.t("nope") == "nope" and strings.t("no_internet", "en") == "No internet"
assert strings.lang_of({}) == "no" and strings.lang_of({"ui_lang": 1}) == "en"
assert strings.lang_of({"ui_lang": 7}) == "no" and strings.lang_of(None) == "no"
print("1. every key in both languages, every key in a measured slot OK")

# 2. everything fits. The box draws with DejaVu 17/13; a container without
#    it measures with the bundled Nunito sized up 20 % (DejaVu is wider)
DEJAVU = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
if os.path.exists(DEJAVU):
    f_med, f_small = ImageFont.truetype(DEJAVU, 17), ImageFont.truetype(DEJAVU, 13)
else:
    nun = os.path.join(REPO, "pi", "art", "Nunito.ttf")
    f_med, f_small = ImageFont.truetype(nun, 20), ImageFont.truetype(nun, 16)
ui.F_MED, ui.F_SMALL = f_med, f_small
d = ImageDraw.Draw(Image.new("RGB", (ui.W, ui.H)))
for lang in strings.LANGS:
    for key in strings.TITLES:
        w = d.textlength(strings.t(key, lang), font=f_med)
        assert w <= ui.NOTICE_TEXT_W, f"title {key}/{lang} is {w:.0f}px > {ui.NOTICE_TEXT_W}"
    for key in strings.LINES:
        w = d.textlength(strings.t(key, lang), font=f_small)
        assert w <= ui.NOTICE_TEXT_W, f"line {key}/{lang} is {w:.0f}px > {ui.NOTICE_TEXT_W}"
    for row in strings.CHIP_ROWS:
        x = ui.NOTICE_CHIP_X
        for key in row:
            x = ui.notice_chip(d, x, 0, "X", strings.t(key, lang))
        assert x - 10 <= ui.NOTICE_CHIP_X + ui.NOTICE_CHIP_W, f"chips {row}/{lang} run off the box ({x})"
assert ui.fit_text(d, "kort", f_med, 100) == "kort"
long = ui.fit_text(d, "Et veldig langt høyttalernavn i stua", f_med, ui.NOTICE_TEXT_W)
assert long.endswith("…") and d.textlength(long, font=f_med) <= ui.NOTICE_TEXT_W
print("2. every title, line and chip row fits its slot in both languages OK")

# 3. the language is a setting; the screen follows it
assert sysinfo.SETTING_SPECS["ui_lang"] == (0, 0, 1)
app = object.__new__(ui.App)
app.settings = {}
assert app.t("no_internet") == "Ingen internett"
app.settings = {"ui_lang": 1}
assert app.t("no_internet") == "No internet"
src = open(ui.__file__, encoding="utf-8").read()
assert '("Language", _strings.LANG_NAMES[' in src and '"Language": ("ui_lang", [0, 1])' in src
print("3. ui_lang picks the screen's language; the settings row cycles it OK")


def paint(fn):
    img = Image.new("RGB", (ui.W, ui.H), ui.BG)
    fn(ImageDraw.Draw(img))
    return img


BLANK = Image.new("RGB", (ui.W, ui.H), ui.BG)

# 4. the waiting dots: a different one lit each NOTICE_DOT_S, back after three
frames = [paint(lambda dd, n=n: ui.notice(dd, "wait", "wait", "T", "l", dots=True,
                                           now=n * ui.NOTICE_DOT_S + 0.01)) for n in range(4)]
assert frames[0] != frames[1] != frames[2] and frames[0] != frames[2], "the dots stand still"
assert frames[0] == frames[3], "the dots do not come round"
for tone in ui.NOTICE_TONES:
    for icon in ("wait", "speaker", "sound", "wifi", "ok", "oops"):
        assert paint(lambda dd: ui.notice(dd, tone, icon, "T", "l", [("A", "x")])) != BLANK
print("4. the dots run with the clock; every tone and icon paints OK")

# 5. Spotify's notices: blue only after someone asked AND the engine is
#    starting; red for a refusal, B clears it; nothing otherwise
app = object.__new__(ui.App)
app.settings, app.status = {}, {"spotify_state": "starting"}
app.notice_anim = False
assert paint(app._spotify_overlay) == BLANK, "an idle box must not say 'starting'"
app.spot_wait_until = time.monotonic() + 30
assert paint(app._spotify_overlay) != BLANK and app.notice_anim is True
app.status = {"spotify_state": "ok"}
assert paint(app._spotify_overlay) == BLANK
app.dirty = False
app._spot_verdict({"error": "spotify-needs-pair", "spotify_state": "needs-pair"})
assert app.spot_refused_until > time.monotonic() and app.spot_wait_until == 0.0 and app.dirty
red = paint(app._spotify_overlay)
assert red != BLANK
app._spot_verdict({"routed": "spotify"})
app._spot_verdict({"error": "no-internet"})        # that one has its own flow
assert app.spot_refused_until > time.monotonic()
app.status = {}
app.handle_now("b")
assert app.spot_refused_until == 0.0 and paint(app._spotify_overlay) == BLANK
assert "self._spot_verdict(api_post(path" in src and "self._spot_verdict(r)" in src
print("5. 'Spotify starter' after a tap while starting; a refusal shows and B clears it OK")

# 6. the old popups speak through the same box, in the box's language
app = object.__new__(ui.App)
app.settings = {}
app.bt_connecting_until = app.wifi_connecting_until = 0.0
app.status = {"bt_waiting": True, "bt_local_ok": True}
no = paint(app._bt_overlay)
app.settings = {"ui_lang": 1}
en = paint(app._bt_overlay)
assert no != BLANK and en != BLANK and no != en, "the popup ignores the language"
app.bt_connecting_until = time.monotonic() + 9
app.notice_anim = False
paint(app._bt_overlay)
assert app.notice_anim is True, "connecting shows running dots"
app.status = {"spotify_offline": True, "source": "spotify"}
assert paint(app._net_overlay) != BLANK
app.status = {"spotify_offline": True, "source": "mpv"}
assert paint(app._net_overlay) == BLANK
for name in ("_bt_overlay", "_net_overlay", "_output_overlay"):
    i = src.index(f"    def {name}(")
    body = src[i:src.index("\n    def ", i + 10)]
    assert "notice(d," in body and "rounded_rectangle" not in body, f"{name} draws its own box"
print("6. speaker, internet and output popups all use the notice box OK")

print("\nUI STRINGS OK — one box, two languages.")
