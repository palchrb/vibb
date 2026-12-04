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

# 7. AM-133: one icon set — every kind paints, smooth (grey edge pixels),
#    the same picture is drawn once; an unknown name is an error, not a blank
from vibb import icons  # noqa: E402
for kind in icons.KINDS:
    m = icons.mask(kind, 24)
    assert m.size == (24, 24) and m.getbbox(), f"icon {kind} is empty"
    vals = set(m.getdata())
    assert any(0 < v < 255 for v in vals), f"icon {kind} has hard edges"
    assert icons.mask(kind, 24) is m, "icons are cached"
assert icons.mask("rewind", 20) != icons.mask("seek", 20)
try:
    icons.mask("nope", 20)
    raise AssertionError("an unknown icon must raise")
except ValueError:
    pass
assert set(ui.NOTICE_ICONS.values()) <= set(icons.KINDS)
assert "def _notice_icon" not in src, "the notice draws from the icon set"
print("7. the icon set: every kind paints smooth, cached; unknown names raise OK")

# 8. AM-133: the volume / seek / shuffle card is the notice box's sibling:
#    same width, inside the cover — the title (y 156) and the bar stay clear
assert ui.CARD_BOX[0] == ui.NOTICE_BOX[0] and ui.CARD_BOX[2] == ui.NOTICE_BOX[2]
assert ui.CARD_BOX[3] <= 152 and ui.CARD_BOX_PLAIN[3] <= 152


def card(kind, view="now", lang=0, **attrs):
    app = object.__new__(ui.App)
    app.view, app.settings, app.status = view, {"ui_lang": lang}, {"shuffle": True}
    app.volume_flash = app.vol_mode_until = time.monotonic() + 9
    app.card_idx = ui.CARDS.index(kind)
    app.volume_shown, app.seek_shown = 45, None
    for k, v in attrs.items():
        setattr(app, k, v)
    return paint(app._volume_overlay)


seen = []
for kind in ui.CARDS:
    img = card(kind)
    assert img != BLANK and img not in seen, f"card {kind} is blank or a twin"
    seen.append(img)
    below = img.crop((0, ui.CARD_BOX[3] + 1, ui.W, ui.H))
    assert below == BLANK.crop((0, ui.CARD_BOX[3] + 1, ui.W, ui.H)), f"{kind} card paints over the title"
assert card("vol", volume_shown=100) != card("vol", volume_shown=45)
assert card("vol", volume_shown=None) != BLANK                 # unknown level: no crash
assert card("seek", seek_shown=45) != card("seek", seek_shown=-45) != card("seek")
assert card("shuf", lang=1) != card("shuf", lang=0), "the card ignores the language"
plain = card("seek", view="carousel")                          # browsing: always volume
assert plain == card("vol", view="carousel") and plain != card("vol")
assert plain.crop((0, 0, ui.W, ui.CARD_BOX_PLAIN[1])) == BLANK.crop((0, 0, ui.W, ui.CARD_BOX_PLAIN[1])), "no tab strip while browsing"
# the bar never runs into the number, even at 100
img = card("vol", volume_shown=100)
x1 = ui.CARD_BOX[2]
cy = ui.CARD_BOX[1] + 50
gap = [img.getpixel((x, cy)) for x in range(x1 - 53, x1 - 46)]
assert all(p == ui.CARD_FILL for p in gap), "the volume bar touches its number"
expired = object.__new__(ui.App)
expired.volume_flash = 0.0
assert paint(expired._volume_overlay) == BLANK
print("8. the card: three faces, clear of the title, a bar for the volume, both languages OK")

# 9. AM-135 (field 2026-12-03): the waiting dots have their own row — on the
#    panel they sat ON the chip row and ran into "A spill her"
app = object.__new__(ui.App)
app.settings = {}
app.wifi_connecting_until = 0.0
app.bt_connecting_until = time.monotonic() + 9
app.status = {"bt_waiting": True, "bt_local_ok": True}
busy = paint(app._bt_overlay)
y0, y1 = ui.NOTICE_BOX[1], ui.NOTICE_BOX[3]
tone = ui.NOTICE_TONES["bad"][0]
dot_rows = [y for y in range(y0, y1) if any(
    busy.getpixel((x, y)) != tone for x in range(ui.NOTICE_TEXT_X, ui.NOTICE_TEXT_X + 42))]
chip_top = y1 - 30
dots = [y for y in dot_rows if y0 + 58 <= y < chip_top]
assert dots and max(dots) < chip_top - 4, f"dots {dots} touch the chips at {chip_top}"
assert min(dots) > y0 + 54, "dots touch the line of text"
print("9. the waiting dots sit between the line and the chips OK")

# 10. AM-135: the loading box — three dots, no words — from a pick until the
#     daemon's own status plays with a moving clock; never over the card
app = object.__new__(ui.App)
app.settings, app.status = {}, {"playing": True, "position": 0}
app._expect_target, app.notice_anim = None, False
assert paint(app._loading_overlay) == BLANK, "no pick, no dots"
app.load_until = time.monotonic() + 20
img = paint(app._loading_overlay)
assert img != BLANK and app.notice_anim is True
x0, yb0, x1, yb1 = ui.LOADING_BOX
outside = [(0, 0, ui.W, yb0), (0, yb1 + 1, ui.W, ui.H)]
assert all(img.crop(b) == BLANK.crop(b) for b in outside), "the loading box is small"
a = paint(lambda dd: ui.loading_box(dd, now=0.01))
b = paint(lambda dd: ui.loading_box(dd, now=ui.NOTICE_DOT_S + 0.01))
assert a != b, "the loading dots stand still"
app._expect_target = "x"                       # still the optimistic card
app.status = {"playing": True, "position": 12}
assert paint(app._loading_overlay) != BLANK
app._expect_target = None                      # the daemon's status, sounding
assert paint(app._loading_overlay) == BLANK and app.load_until == 0.0
app.load_until = time.monotonic() + 20
app.status = {"playing": False}
app.volume_flash = time.monotonic() + 5
assert paint(app._loading_overlay) == BLANK, "never over the volume card"
app.volume_flash = 0.0
app._spot_verdict({"error": "spotify-needs-pair"})
assert app.load_until == 0.0, "a refusal ends the loading dots"
app.load_until = time.monotonic() - 1
assert paint(app._loading_overlay) == BLANK
assert "self.load_until = time.monotonic() + LOADING_MAX_S" in src
print("10. the loading dots: after a pick, until it sounds; small, wordless OK")

# 11. AM-136: menus, hints and the full-screen messages follow the language.
#     English is the key (the menus dispatch on their labels), so "en" is
#     the text itself and a missing key shows in English.
import re  # noqa: E402
assert strings.tr("Shut down") == "Slå av" and strings.tr("Shut down", "en") == "Shut down"
assert strings.tr("Not in the table") == "Not in the table"
assert strings.tr("Connecting to {name} ...", "no", name="JBL") == "Kobler til JBL ..."
assert strings.tr("Failed: {e}", "en", e="x") == "Failed: x"
for en, no in strings.MENU.items():
    assert no and set(re.findall(r"\{(\w+)\}", en)) == set(re.findall(r"\{(\w+)\}", no)), \
        f"{en!r}: the holes differ"
used = set(re.findall(r'self\.tr\(\s*"([^"\n]*)"\s*[,)]', src))
lost = {u for u in used if "\\n" not in u and u not in strings.MENU}
assert not lost, f"painted through tr() but not in MENU: {lost}"
for name in strings.MENU_TITLES + strings.MENU_HINTS + tuple(r[0] for r in strings.MENU_ROWS):
    assert name in strings.MENU or name == "Wi-Fi", name
# titles end before the status icons (shuffle on: they reach x=149)
for name in strings.MENU_TITLES:
    if name == "Link phone":      # the QR screen has no status icons
        continue
    w = d.textlength(strings.tr(name), font=f_med)
    assert 10 + w <= 149, f"title {name!r} runs under the status icons ({w:.0f}px)"
for lang in strings.LANGS:
    for name in strings.MENU_HINTS:
        w = d.textlength(strings.tr(name, lang), font=f_small)
        assert w <= ui.W - 20, f"hint {name!r}/{lang} is {w:.0f}px"
    for label, val in strings.MENU_ROWS:
        w = d.textlength(strings.tr(label, lang), font=f_med) \
            + d.textlength(strings.tr(val, lang), font=f_med)
        assert w <= ui.W - 28 - 8, f"row {label!r}/{lang} is {w:.0f}px"
    for en in strings.MENU:
        if en.endswith((".", "!", ")", "again", "later", "moment", "here")) or "\n" in en:
            text = strings.tr(en, lang).replace("{name}", "Kjøkkenet").replace("{n}", "2") \
                .replace("{ssid}", "vibb-setup").replace("{password}", "abcd-efgh").replace("{e}", "timed out")
            lines = ui.wrap_text(d, text, f_med, ui.W - 16)
            assert len(lines) <= 6, f"message {en!r}/{lang} needs {len(lines)} lines"
            for ln in lines:
                assert d.textlength(ln, font=f_med) <= ui.W - 8, f"{ln!r} runs off the panel"
# the painted rows: translated; a speaker's or a playlist's NAME never is
app = object.__new__(ui.App)
app.settings = {}
rows = app._tr_rows([("Shut down", ""), ("Wi-Fi", "on"), ("Storage", "●", True)], upto=2)
assert rows == [("Slå av", ""), ("Wi-Fi", "på"), ("Storage", "●", True)], rows
assert app._tr_rows(["▶ Play all", "Restart"], upto=1) == ["▶ Spill alt", "Restart"]
app.settings = {"ui_lang": 1}
assert app._tr_rows([("Shut down", "")]) == [("Shut down", "")]
# the dispatch still reads the English labels
sel = src[src.index("def select_setting"):src.index("def extras")]
assert 'label in ("Shut down", "Restart")' in sel and 'label == "Wi-Fi"' in sel
ren = src[src.index("    def render(self):"):src.index("    def render_link")]
assert ren.count("self._tr_rows(") >= 7 and 'hint="' not in ren, "a list paints untranslated"
print("11. menus, hints and messages in both languages; names untouched; all fit OK")

# 12. AM-138: the status bar and the corner markers come from the icon set
for kind in ("bt", "nobt", "play", "pause", "next", "prev"):
    assert kind in icons.KINDS and icons.mask(kind, 18).getbbox()
assert icons.mask("prev", 18).tobytes() == icons.mask("next", 18).transpose(Image.FLIP_LEFT_RIGHT).tobytes()
assert icons.mask("bt", 15).tobytes() != icons.mask("nobt", 15).tobytes()
bar = src[src.index("def _conn_icons"):src.index("def battery_corner")]
assert bar.count("_icons.put(") == 3 and "draw.line" not in bar and "draw.arc" not in bar
nowsrc = src[src.index("    def render_now"):src.index("    def _volume_overlay")]
assert nowsrc.count("_icons.put(") == 4 and "d.polygon" not in nowsrc, "a marker is still hand-drawn"
assert "_wifi_glyph" not in src and "_bt_glyph" not in src and "_shuffle_glyph" not in src
print("12. status bar and corner markers are drawn from the one icon set OK")

print("\nUI STRINGS OK — one box, two languages.")
