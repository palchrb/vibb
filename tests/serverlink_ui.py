#!/usr/bin/env python3
"""AM-180: the box screen's "Link server".

Pins: the settings row appears only with a server address and reads
"Server: linked" once the box is linked; A makes a fresh 16-character
Crockford secret on the box and starts the pairing through vibbd; the QR
screen stays lit like "Link phone", polls the pairing, paints every
state; B cancels the pairing."""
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
from PIL import Image, ImageDraw  # noqa: E402
from vibb import token  # noqa: E402


def make_app(server_url="", linked=False):
    app = ui.App.__new__(ui.App)
    app.view, app.sel, app.stack, app.dirty = "settings", 0, [], False
    app.settings = {"screen_timeout_s": 30, "screen_brightness": 100,
                    "volume_cap": 80, "idle_shutdown_min": 5, "simple_nav": 0,
                    "server_url": server_url}
    app.system = {"wifi": {"enabled": True}, "server_linked": linked}
    app._nav_mode = lambda: 0
    return app


# 1. the row: only with an address; "Server: linked" once linked
rows = lambda a: [r for r in a.current_items()]  # noqa: E731
assert not any(r[0] in ("Link server", "Server") for r in rows(make_app()))
r = rows(make_app("https://sync.example"))
assert ("Link server", "") in r and not any(x[0] == "Server" for x in r)
r = rows(make_app("https://sync.example", linked=True))
assert ("Server", "linked") in r and not any(x[0] == "Link server" for x in r)
labels = [x[0] for x in r]
assert labels.index("Link phone") < labels.index("Server") < labels.index("Shut down")
print("1. the settings row: Link server / Server: linked / nothing OK")

# 2. A on "Link server": a fresh secret, the pairing through vibbd, the QR
app = make_app("https://sync.example")
posted, pushed = [], []
ui.api_post = lambda p, b=None, **k: (posted.append((p, b)), {
    "pair_id": "P1", "pwa_url": "https://pwa.example/", "expires_in": 600})[1]
app.draw_notice_message = lambda *a, **k: None
app.push = lambda v: (pushed.append(v), setattr(app, "view", v))
app.sel = [x[0] for x in app.current_items()].index("Link server")
app.select_setting()
assert posted and posted[0][0] == "/server/pair", posted
s = posted[0][1]["s"]
assert len(s) == 16 and token.normalize(s) == s, s
assert pushed == ["srvlink"] and app.srv["s"] == s and app.srv["pair_id"] == "P1"
assert app.srv["pwa_url"] == "https://pwa.example"
assert app.srv_pair["state"] == "waiting"
# a second press makes a NEW secret (never reused)
app.view = "settings"
app.select_setting()
assert posted[-1][1]["s"] != s
print("2. A: a fresh 16-char Crockford secret per pairing, QR view pushed OK")

# 3. lit like 'Link phone' while someone scans; the source copies its rules
app.view = "srvlink"
app.last_input = time.monotonic() - 999
assert app.screen_should_sleep() is False
src = open(ui.__file__, encoding="utf-8").read()
rs = src[src.index("    def render_srvlink"):src.index("    def render_storage")]
assert "import qrcode" in rs and "_tok.grouped(secret)" in rs
assert '/#link={' in rs and "(255, 255, 255)" in rs
print("3. the QR screen stays lit; lazy qrcode, white, Crockford groups OK")

# 4. every state paints, and differently
app.settings["ui_lang"] = 0


def paint(state):
    app.srv_pair = {"state": state, "pair_id": "P1"}
    img = Image.new("RGB", (ui.W, ui.H), ui.BG)
    app.render_srvlink(ImageDraw.Draw(img), img)
    return img


shots = {st: paint(st) for st in ("waiting", "linked", "expired", "refused",
                                  "failed")}
assert len({im.tobytes() for im in shots.values()}) == 5
app.settings["ui_lang"] = 1
assert paint("waiting").tobytes() != shots["waiting"].tobytes()
# a server without an app address: no QR to nowhere, the secret and why
app.settings["ui_lang"] = 0
app.srv = dict(app.srv, pwa_url="")
assert paint("waiting").tobytes() != shots["waiting"].tobytes()
assert 'else "No app address on server"' in rs and "if not pwa:" in rs
print("4. waiting / linked / expired / refused / failed / no app address "
      "all paint OK")

# 5. the poller follows the pairing while the screen shows it
app.settings["ui_lang"] = 0
got = []
ui.api_get = lambda p, **k: (got.append(p), {
    "pairing": {"state": "linked", "pair_id": "P1"}})[1]
app.view, app.status, app.user_touched = "srvlink", {}, False
app.last_status = app.poll_burst_until = 0.0
app.last_system = time.monotonic()
app.load_library = lambda *a, **k: None
app._srv_at = 0.0
app.dirty = False
app._poll_once()
assert got == ["/server"] and app.srv_pair["state"] == "linked" and app.dirty
assert app.last_system == 0.0, "linked: the menu row must refresh"
got.clear()
app.display = types.SimpleNamespace(set_brightness=lambda pct: None)
app._poll_once()
assert "/server" not in got, "polled faster than SRV_POLL_S"
print("5. the poller asks /server every few seconds while shown OK")

# 6. B cancels the pairing and leaves
app = make_app("https://sync.example")
app.view, app.stack = "srvlink", [("settings", 12)]
app.srv = {"pair_id": "P1", "s": "X" * 16, "pwa_url": ""}
app.srv_pair = {"state": "waiting", "pair_id": "P1"}
posted.clear()
app.user_touched = False
app.handle("b")
assert ("/server/pair/cancel", {}) in posted and app.view == "settings"
assert app.srv is None
# once linked, B just leaves
app.view, app.stack = "srvlink", [("settings", 12)]
app.srv_pair = {"state": "linked"}
posted.clear()
app.handle("b")
assert posted == [] and app.view == "settings"
print("6. B cancels a waiting pairing; after linking it only goes back OK")

print("\nSERVERLINK UI OK")
