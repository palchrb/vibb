#!/usr/bin/env python3
"""AM-150: the box's own Wi-Fi screen — pick which network to be on, among
those that are saved (the password is known) AND in range. No typing.

Pins: Settings has a "Network" row right after the Wi-Fi switch, and the
switch still switches; the list is the scan's SAVED networks only, the one
the box is on first, then strongest first, with bars and the "●"; a name
is never translated and is sent to the daemon exactly as it came (emoji
and all); A connects through /wifi/connect without a password and says
how it went; "Look again" scans again; an empty place says so.

THE RADIO RULE: a scan or a network switch while music plays over a
Bluetooth speaker is the crash class of this chip's controller.
/wifi/scan pauses Bluetooth audio itself (pinned here, in the daemon's
source); /wifi/connect does not — so while Bluetooth audio plays the
screen issues NEITHER, shows the network the box is on and says why."""
import os
import sys
import tempfile
import time
import types

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
os.environ["VIBB_RUN"] = TMP
os.environ["VIBB_CACHE"] = tempfile.mkdtemp()
os.environ["VIBB_TOKEN_FILE"] = os.path.join(TMP, "api-token")
os.environ.setdefault("VIBB_UI_PNG", "/dev/null")
sys.path.insert(0, os.path.join(REPO, "pi"))

import ui  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402
from vibb import boxapi, netmgmt, strings  # noqa: E402

DEJAVU = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
if os.path.exists(DEJAVU):
    f_med, f_small = ImageFont.truetype(DEJAVU, 17), ImageFont.truetype(DEJAVU, 13)
else:
    nun = os.path.join(REPO, "pi", "art", "Nunito.ttf")
    f_med, f_small = ImageFont.truetype(nun, 20), ImageFont.truetype(nun, 16)
ui.F_MED, ui.F_SMALL = f_med, f_small
ui.emoji_active = lambda: False      # the scrub path: the harder one
ui.log = lambda *a, **k: None
src = open(ui.__file__, encoding="utf-8").read()

HOME = [  # what /wifi/scan answers: in use first, then by signal
    {"ssid": "Hjemme", "signal": 58, "secured": True, "in_use": True, "known": True},
    {"ssid": "Naboen", "signal": 90, "secured": True, "in_use": False, "known": False},
    {"ssid": "Mobilen til pappa", "signal": 77, "secured": True, "in_use": False, "known": True},
    {"ssid": "Hjemme-5G", "signal": 41, "secured": True, "in_use": False, "known": True},
    {"ssid": "Kafe", "signal": 30, "secured": False, "in_use": False, "known": False},
    {"ssid": "Shut down", "signal": 12, "secured": True, "in_use": False, "known": True},
]
EV = []                       # everything the screen did, in order
STATUS = {"playing": False, "output": "local"}
SCAN = {"ok": True, "networks": HOME}
CONNECT = {"ok": True, "output": "", "ssid": "Mobilen til pappa", "ip": "10.0.0.7"}
SLEEPS = []


def fake_get(path, timeout=10):
    EV.append(("get", path))
    if path == "/status":
        if isinstance(STATUS, Exception):
            raise STATUS
        return dict(STATUS)
    return {}


def fake_raw(path, body=None, timeout=15):
    EV.append(("post", path, body, timeout))
    r = SCAN if path == "/wifi/scan" else CONNECT
    if isinstance(r, Exception):
        raise r
    return {k: ([dict(n) for n in v] if k == "networks" else v) for k, v in r.items()}


def fake_post(path, body=None, timeout=15):
    EV.append(("post", path, body, timeout))
    return {"enabled": False, "ssid": None, "ip": None}


REAL_RAW, REAL_POST = ui.api_post_raw, ui.api_post
ui.api_get, ui.api_post, ui.api_post_raw = fake_get, fake_post, fake_raw
ui.api_put = lambda path, body, timeout=10: EV.append(("put", path, body)) or {}
ui.time = types.SimpleNamespace(monotonic=time.monotonic, time=time.time,
                                sleep=SLEEPS.append)
real_notice = ui.notice
ui.notice = lambda d, *a, **k: (EV.append(("notice",) + a[:4]), real_notice(d, *a, **k))[1]


class Disp:
    img = None

    def show(self, img):
        self.img = img.copy()

    def set_brightness(self, pct):
        pass


def mkapp(lang=0, view="settings"):
    a = object.__new__(ui.App)
    a.display = Disp()
    a.settings = {"ui_lang": lang, "screen_timeout_s": 30, "screen_brightness": 100,
                  "volume_cap": 100, "idle_shutdown_min": 30, "simple_nav": 0}
    a.system = {"battery": 72, "wifi": {"enabled": True, "ssid": "Hjemme",
                                        "ip": "10.0.0.5", "hotspot": False}}
    a.status, a.bt = {}, {"devices": []}
    a.view, a.stack, a.sel, a.dirty, a.last_system = view, [], 0, False, 1e18
    return a


def opened(lang=0):
    """An app that walked Settings -> Network."""
    a = mkapp(lang)
    a.sel = [r[0] for r in a.current_items()].index("Network")
    a.select_setting()
    return a


def posts():
    return [e[1:3] for e in EV if e[0] == "post"]


def notices():
    return [e[1:] for e in EV if e[0] == "notice"]


# 1. Settings: the new row right after the Wi-Fi switch; the switch still
#    switches the radio and nothing else; the new row opens the screen
a = mkapp()
labels = [r[0] for r in a.current_items()]
i = labels.index("Wi-Fi")
assert labels[i:i + 3] == ["Wi-Fi", "Network", "Setup hotspot"], labels
assert a._tr_rows(a.current_items())[i + 1] == ("Nettverk", ""), "the row's Norwegian"
a.sel = i
a.select_setting()
assert posts() == [("/system/wifi", {"enabled": False})], posts()
assert a.view == "settings" and a.system["wifi"]["enabled"] is False
EV.clear()
a = opened()
assert a.view == "wifi" and a.stack == [("settings", i + 1)], (a.view, a.stack)
assert posts() == [("/wifi/scan", {})], posts()
kinds = [e[0] if e[0] != "get" else e[1] for e in EV]
assert kinds == ["/status", "notice", "post"], \
    f"ask if Bluetooth plays, say 'looking', THEN scan: {kinds}"
assert notices() == [("wait", "net", "Vent litt", "leter etter nett")], notices()
a.back()
assert a.view == "settings" and a.sel == i + 1, "B goes back to the row it came from"
print("1. Settings: 'Network' after the Wi-Fi switch opens the screen; the switch still switches OK")

# 2. the list: saved AND in range only, the box's own network first, then
#    strongest first; "●" on the connected one; bars by signal; Look again last
a = opened()
rows = a.current_items()
assert [r[0] for r in rows] == ["Hjemme", "Mobilen til pappa", "Hjemme-5G",
                               "Shut down", "Look again"], rows
assert [r[1] for r in rows] == ["●", "", "", "", ""], rows
assert [r[3] for r in rows[:4]] == [3, 4, 2, 1], "bars: 58 -> 3, 77 -> 4, 41 -> 2, 12 -> 1"
assert a.sel == 0
assert [ui.wifi_bars(s) for s in (100, 75, 74, 50, 49, 25, 24, 0, None, "x")] == \
    [4, 4, 3, 3, 2, 2, 1, 1, 1, 1]
# out of order from the daemon: the screen sorts for itself
SCAN = {"ok": True, "networks": list(reversed(HOME))}
assert [r[0] for r in opened().current_items()][:2] == ["Hjemme", "Mobilen til pappa"]
# the network the box is ON is saved by definition — also when its profile
# has another name than the network (the Imager's "preconfigured")
SCAN = {"ok": True, "networks": [dict(HOME[0], known=False)] + HOME[1:]}
assert [r[:2] for r in opened().current_items()][:2] == [("Hjemme", "●"), ("Mobilen til pappa", "")]
SCAN = {"ok": True, "networks": HOME}
print("2. the list: saved networks in range, connected first, then by strength, bars + ● OK")


# 3. painted: the title, a name is NEVER translated (a network called
#    "Shut down" stays that in Norwegian), our own row and hint are; the
#    bars are lit by signal and a too-long name ends under them
def painted(a):
    a._marquee_t0 = lambda *k: time.monotonic()
    a.render()
    return a.display.img


DRAWN = []
real_list = ui.draw_list
ui.draw_list = lambda d, title, items, sel, system, **k: (
    DRAWN.append((title, items, k.get("hint"))), real_list(d, title, items, sel, system, **k))[1]
no, en = opened(0), opened(1)
img_no, img_en = painted(no), painted(en)
(t_no, r_no, h_no), (t_en, r_en, h_en) = DRAWN[-2:]
assert t_no == t_en == "Wi-Fi"
assert [r[0] for r in r_no] == ["Hjemme", "Mobilen til pappa", "Hjemme-5G", "Shut down", "Let på nytt"], r_no
assert [r[0] for r in r_en][-2:] == ["Shut down", "Look again"]
assert (h_no, h_en) == ("A: koble til   B: tilbake", "A: connect   B: back")
assert img_no != img_en


def lit(img, row, sel_row):
    """how many of the row's four bars are painted in the lit colour"""
    y = 30 + row * 30 + 17
    on = ui.FG if row == sel_row else ui.DIM
    return sum(img.getpixel((ui.WIFI_BARS_X + i * 5 + 1, y)) == on for i in range(4))


assert [lit(img_no, r, 0) for r in range(4)] == [3, 4, 2, 1], [lit(img_no, r, 0) for r in range(4)]
assert lit(img_no, 4, 0) == 0, "Look again has no bars"
no.sel = 1
assert [lit(painted(no), r, 1) for r in range(4)] == [3, 4, 2, 1]
SCAN = {"ok": True, "networks": [
    {"ssid": "WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW", "signal": 60, "in_use": True, "known": True}]}
wide = opened()
for sel in (0, 1):                       # sliding (selected) and cut (not)
    wide.sel = sel
    img = painted(wide)
    back = (40, 40, 60) if sel == 0 else ui.BG
    cols = {img.getpixel((x, y)) for x in range(ui.WIFI_BARS_X - 4, ui.WIFI_BARS_X + 20)
            for y in range(30, 51)}
    assert cols <= {back, ui.WIFI_BAR_OFF, ui.FG, ui.DIM} and len(cols) == 3, \
        f"a wide name runs through the bars: {cols}"
SCAN = {"ok": True, "networks": HOME}
print("3. painted: names untouched, our rows in the box's language, bars lit by signal OK")

# 4. A on another network: 'Kobler til' + its name, THEN /wifi/connect with
#    that name and no password, then 'Tilkoblet!' — and the list is right
#    again without a second scan: the mark moved, the cursor is on it
a = opened()
a.sel = 1
EV.clear()
SLEEPS.clear()
a.handle("a")
kinds = [e[0] if e[0] != "get" else e[1] for e in EV]
assert kinds == ["/status", "notice", "post", "notice"], kinds
assert posts() == [("/wifi/connect", {"ssid": "Mobilen til pappa"})], posts()
assert notices() == [("wait", "net", "Kobler til", "Mobilen til pappa"),
                     ("good", "ok", "Tilkoblet!", "Mobilen til pappa")], notices()
assert SLEEPS == [2] and a.view == "wifi" and a.last_system == 0.0
rows = a.current_items()
assert [(r[0], r[1]) for r in rows[:3]] == [("Mobilen til pappa", "●"), ("Hjemme", ""),
                                           ("Hjemme-5G", "")], rows
assert a.sel == 0
conn_t = [e[3] for e in EV if e[0] == "post"][0]
assert 90 <= conn_t and conn_t + 10 < ui.UI_WATCHDOG_S, \
    f"nmcli gets 75 s; the screen's watchdog fires at {ui.UI_WATCHDOG_S}"
EV.clear()
opened()
scan_t = [e[3] for e in EV if e[0] == "post"][0]
assert 45 <= scan_t < ui.UI_WATCHDOG_S, "nmcli's scan gets 30 s, after the daemon's quiesce"
print("4. A connects: the name on the waiting box, the right SSID, no password, 'Tilkoblet!' OK")

# 5. it did not work: red, 'Det gikk ikke' + 'prøv igjen om litt'; the mark
#    is where the daemon says the box IS (the old network came back)
a = opened()
a.sel = 2
CONNECT = {"ok": False, "output": "Error: Connection activation failed", "ssid": "Hjemme", "ip": "10.0.0.5"}
EV.clear()
a.handle("a")
assert posts() == [("/wifi/connect", {"ssid": "Hjemme-5G"})]
assert notices()[-1] == ("bad", "oops", "Det gikk ikke", "prøv igjen om litt"), notices()
rows = a.current_items()
assert [(r[0], r[1]) for r in rows[:3]] == [("Hjemme", "●"), ("Mobilen til pappa", ""), ("Hjemme-5G", "")]
assert a.sel == 2 and a.view == "wifi", "the cursor stays on the one that failed"
CONNECT = {"ok": False, "output": "x", "ssid": None, "ip": None}      # and now on none
a.handle("a")
assert [r[1] for r in a.current_items()] == ["", "", "", "", ""]
CONNECT = OSError("timed out")        # the daemon did not answer (or 409: busy)
a = opened()
a.sel = 1
EV.clear()
a.handle("a")
assert notices()[-1] == ("bad", "oops", "Det gikk ikke", "prøv igjen om litt")
assert [(r[0], r[1]) for r in a.current_items()[:2]] == [("Hjemme", "●"), ("Mobilen til pappa", "")]
en = opened(1)
en.sel = 1
EV.clear()
en.handle("a")
assert notices() == [("wait", "net", "Connecting", "Mobilen til pappa"),
                     ("bad", "oops", "Didn't work", "try again soon")], notices()
CONNECT = {"ok": True, "output": "", "ssid": "Mobilen til pappa", "ip": "10.0.0.7"}
print("5. a failed connect: red box, try again soon; the mark follows the daemon's answer OK")

# 6. A on the network the box is already on: no request at all
a = opened()
EV.clear()
a.handle("a")
assert EV == [("notice", "good", "ok", "Tilkoblet!", "Hjemme")], EV
print("6. A on the connected network touches nothing OK")

# 7. Look again scans again and the list is the new scan's
a = opened()
a.sel = len(a.current_items()) - 1
SCAN = {"ok": True, "networks": [
    {"ssid": "Hytta", "signal": 66, "in_use": False, "known": True},
    {"ssid": "Mobilen til pappa", "signal": 80, "in_use": True, "known": True}]}
EV.clear()
a.handle("a")
assert posts() == [("/wifi/scan", {})], posts()
assert notices() == [("wait", "net", "Vent litt", "leter etter nett")]
assert [(r[0], r[1]) for r in a.current_items()] == [("Mobilen til pappa", "●"), ("Hytta", ""),
                                                    ("Look again", "")]
assert a.sel == 0
# the setup hotspot is up: the daemon serves the scan from before it, whose
# "in use" is no longer true — no mark, the names can still be picked
SCAN = dict(SCAN, cached=True, hotspot=True)
assert [r[1] for r in opened().current_items()] == ["", "", ""]
SCAN = dict(SCAN, networks=[dict(n, known=False) for n in SCAN["networks"]])
assert opened().current_items()[0][0] == "(nothing found)", "a stale 'in use' is not 'saved'"
print("7. 'Look again' scans again; a hotspot's cached scan carries no stale mark OK")

# 8. nothing saved is in range: a grey placeholder, the cursor on Look
#    again, the hint says why; A on the placeholder does nothing. A scan
#    that failed says so first.
SCAN = {"ok": True, "networks": [n for n in HOME if not n["known"]]}
a = opened()
assert a.current_items() == [("(nothing found)", "", True), ("Look again", "")]
assert a.sel == 1
painted(a)
assert DRAWN[-1][1] == [("(fant ingenting)", "", True), ("Let på nytt", "")], DRAWN[-1]
assert DRAWN[-1][2] == "Ingen kjente nett her"
a.settings["ui_lang"] = 1
painted(a)
assert DRAWN[-1][1][0][0] == "(nothing found)" and DRAWN[-1][2] == "No known networks here"
a.sel = 0
EV.clear()
a.handle("a")
assert EV == [], EV
for bad in ({"ok": False, "networks": [], "output": "scan failed"}, OSError("409")):
    SCAN = bad
    EV.clear()
    a = opened()
    assert notices()[-1] == ("bad", "oops", "Det gikk ikke", "prøv igjen om litt"), notices()
    assert a.view == "wifi" and a.current_items()[-1] == ("Look again", "")
SCAN = {"ok": True, "networks": HOME}
print("8. nothing in range: placeholder + Look again + the reason; a failed scan says so OK")

# 9. THE RADIO RULE. Music over Bluetooth: NO scan — the screen opens with
#    the network the box is on (from /system, no radio) and the reason
STATUS = {"playing": True, "output": "bt", "source": "mpv"}
EV.clear()
a = opened()
assert posts() == [] and notices() == [], f"a scan under Bluetooth audio: {EV}"
assert ("get", "/status") in EV, "the question is asked FRESH: menus do not poll /status"
assert a.view == "wifi" and a.last_system == 0.0
assert a.current_items() == [("Hjemme", "●", False, None), ("Look again", "")]
painted(a)
assert DRAWN[-1][2] == "Bluetooth spiller: leter ikke", DRAWN[-1]
a.settings["ui_lang"] = 1
painted(a)
assert DRAWN[-1][2] == "Bluetooth is playing: no scan"
a.settings["ui_lang"] = 0
a.handle("a")                                   # the connected row: harmless
assert posts() == []
a.sel = 1                                       # Look again, still playing
EV.clear()
a.handle("a")
assert posts() == [], f"Look again scanned under Bluetooth audio: {EV}"
assert notices() == [("wait", "bt", "Ikke nå", "pause musikken")], notices()
assert a.current_items() == [("Hjemme", "●", False, None), ("Look again", "")]
a.system["wifi"] = {"enabled": True, "ssid": None, "ip": None, "hotspot": False}
assert a.current_items() == [("Look again", "")], "not on any network: only Look again"
a.system["wifi"] = {"enabled": True, "ssid": "Vibb-x", "ip": "10.42.0.1", "hotspot": True}
assert a.current_items() == [("Look again", "")]
STATUS = {"playing": False, "output": "bt", "source": "mpv"}   # paused: the
a.sel = 0                                                      # daemon's own
EV.clear()                                                     # quiesce covers it
a.handle("a")
assert posts() == [("/wifi/scan", {})] and a.wifi_why is None
assert len(a.current_items()) == 5
# the music starts AFTER the scan: A on another network must not switch
STATUS = {"playing": True, "output": "bt", "source": "spotify"}
a.sel = 1
EV.clear()
a.handle("a")
assert posts() == [], f"a network switch under Bluetooth audio: {EV}"
assert notices() == [("wait", "bt", "Ikke nå", "pause musikken")]
assert [(r[0], r[1]) for r in a.current_items()[:2]] == [("Hjemme", "●"), ("Mobilen til pappa", "")]
# NOT Bluetooth audio: the box's own speaker, or a Sonos room doing the playing
for st in ({"playing": True, "output": "local"},
           {"playing": True, "output": "bt", "renderer": "sonos"}):
    STATUS = st
    EV.clear()
    a = opened()
    assert posts() == [("/wifi/scan", {})], (st, EV)
    a.sel = 1
    a.handle("a")
    assert posts()[-1] == ("/wifi/connect", {"ssid": "Mobilen til pappa"})
# /status does not answer: the last one the screen has decides
STATUS = OSError("down")
a = mkapp()
a.status = {"playing": True, "output": "bt"}
a.sel = [r[0] for r in a.current_items()].index("Network")
EV.clear()
a.select_setting()
assert posts() == [] and a.wifi_why == "bt"
STATUS = {"playing": False, "output": "local"}
# and the daemon's half of the rule still stands: /wifi/scan pauses
# Bluetooth audio around the sweep; the probe holds while it plays
dsrc = open(os.path.join(REPO, "pi", "daemon.py"), encoding="utf-8").read()
i = dsrc.index('elif self.path == "/wifi/scan":')
scan_branch = dsrc[i:dsrc.index("elif self.path", i + 10)]
assert "_bt_quiesce()" in scan_branch and "_bt_resume(resume)" in scan_branch
assert scan_branch.index("_bt_quiesce()") < scan_branch.index("wifi_scan()") \
    < scan_branch.index("_bt_resume(resume)")
assert "_netmgmt.probe_hold[0] = _bt_playback_active" in dsrc
print("9. Bluetooth audio playing: no scan, no switch — the connected network and the reason OK")

# 10. Wi-Fi switched off: nothing to look with — no scan, and it says so
a = mkapp()
a.system["wifi"] = {"enabled": False, "ssid": None, "ip": None, "hotspot": False}
a.sel = [r[0] for r in a.current_items()].index("Network")
EV.clear()
a.select_setting()
assert EV == [] and a.view == "wifi", EV
assert a.current_items() == [("Look again", "")]
painted(a)
assert DRAWN[-1][2] == "Wi-Fi er av"
a.handle("a")
assert posts() == []
print("10. Wi-Fi off: no scan, 'Wi-Fi er av' OK")

# 11. a name is an IDENTITY: painted without what the font cannot draw,
#     sent to the daemon exactly as the scan spelled it
SCAN = {"ok": True, "networks": [
    {"ssid": "Hjemme", "signal": 70, "in_use": True, "known": True},
    {"ssid": "Pappa \U0001F4F1", "signal": 60, "in_use": False, "known": True},
    {"ssid": "\U0001F4F1", "signal": 20, "in_use": False, "known": True}]}
CONNECT = {"ok": True, "output": "", "ssid": "Pappa \U0001F4F1", "ip": "1"}
a = opened()
assert [r[0] for r in a.current_items()] == ["Hjemme", "Pappa", "?", "Look again"]
a.sel = 1
EV.clear()
a.handle("a")
assert posts() == [("/wifi/connect", {"ssid": "Pappa \U0001F4F1"})], posts()
assert notices()[0] == ("wait", "net", "Kobler til", "Pappa")
assert a.current_items()[0][:2] == ("Pappa", "●")
boxapi.post = lambda path, body=None, timeout=15: {"ssid": "x \U0001F4F1"}
assert REAL_POST("/wifi/scan", {}) == {"ssid": "x"}, "the scrub this test stands on"
assert REAL_RAW("/wifi/scan", {}) == {"ssid": "x \U0001F4F1"}, "the raw call scrubs"
body = src[src.index("    def _wifi_scan("):src.index("    def confirm(")]
assert body.count("api_post_raw(") == 2 and "api_post(" not in body
SCAN = {"ok": True, "networks": HOME}
CONNECT = {"ok": True, "output": "", "ssid": "Mobilen til pappa", "ip": "10.0.0.7"}
print("11. a name with an emoji: scrubbed on the screen, whole in the request OK")

# 12. the words: in both languages, each in a measured slot, and they fit
d = ImageDraw.Draw(Image.new("RGB", (ui.W, ui.H)))
hints = ("A: connect   B: back", "No known networks here", "Wi-Fi is off",
         "Bluetooth is playing: no scan")
for h in hints:
    assert h in strings.MENU and h in strings.MENU_HINTS, f"{h!r} is not measured"
    for lang in strings.LANGS:
        w = d.textlength(strings.tr(h, lang), font=f_small)
        assert w <= ui.W - 20, f"hint {h!r}/{lang} is {w:.0f}px"
assert ("Network", "") in strings.MENU_ROWS and strings.MENU["Network"] == "Nettverk"
assert "m_not_now" in strings.TITLES
assert {"m_looking_wifi", "m_pause_music"} <= set(strings.LINES)
assert strings.MENU["A: connect   B: back"] == strings.MENU["A: pair and connect   B: back"]
# a 32-letter name in the notice box is cut, never run off the card
a = mkapp(view="wifi")
a.wifi_nets, a.wifi_why = [], None
a.draw_notice_message("net", "m_connecting", line="Et veldig langt nettverksnavn AB")
x0, y0, x1, y1 = ui.NOTICE_BOX
edge = {c for _n, c in a.display.img.crop((x1 - 9, y0 + 12, x1, y1 - 12)).getcolors()}
assert edge == {ui.NOTICE_TONES["wait"][0]}, "a long name runs to the box edge"
# the dispatch: label-keyed in Settings, and the Wi-Fi switch is untouched
sel = src[src.index("def select_setting"):src.index("def extras")]
assert 'label == "Network"' in sel and 'label == "Wi-Fi"' in sel
assert 'api_post("/system/wifi", {"enabled": not enabled})' in sel
print("12. the new words exist in both languages and fit; long names are cut OK")

# 13. netmgmt: when a switch is over, /system must not keep serving what
#     it cached in the middle of it (the screen's mark, the status bar)
netmgmt.hotspot_active = lambda: False
netmgmt._known_wifi_names = lambda: {"Hytta"}
netmgmt.wifi_state = lambda: (True, "Hytta", "10.0.0.9")
netmgmt.net_changed[0] = lambda: None
netmgmt.log = lambda msg: None


def nmcli_with_a_poll_in_the_middle(*args, timeout=60):
    netmgmt._snap.update(val=(True, None, None, False), at=time.monotonic())
    return 0, "Connection successfully activated"


netmgmt._nmcli = nmcli_with_a_poll_in_the_middle
r = netmgmt.wifi_connect("Hytta")
assert r["ok"] and r["ssid"] == "Hytta", r
assert netmgmt._snap["val"] is None, "a mid-switch snapshot outlives the switch"
assert netmgmt.wifi_snapshot()[1] == "Hytta"
assert not netmgmt.WIFI_LOCK.locked()
print("13. wifi_connect drops the mid-switch snapshot: /system is true again at once OK")

print("\nUI WIFI SCREEN OK — saved networks in range, and never under Bluetooth audio.")
