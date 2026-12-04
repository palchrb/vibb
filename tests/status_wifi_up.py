#!/usr/bin/env python3
"""AM-165: the screen's Wi-Fi mark follows the network within a poll.

It read /system's wifi answer: a snapshot the daemon keeps for two minutes
and drops only on the box's OWN wifi operations, fetched by the screen
every 30 s. NetworkManager connects and loses networks by itself, and the
first snapshot after boot is taken just before the address arrives — the
mark said "no Wi-Fi" for up to two minutes on a box that was online
(owner 2026-12-04).

1. /status carries `wifi_up` from the route lookup, every time.
2. a change drops the wifi snapshot (the name and address in /system
   follow at the next read); no change, no drop.
3. /system carries it too, read BEFORE its snapshot.
4. the watchdog keeps it true while the screen is dark (no /status).
5. the screen: the mark follows `wifi_up` at once, over a stale snapshot;
   a change asks for a fresh /system; an old daemon (no key) reads the
   snapshot as before; a hotspot is still "not on a network".
"""
import json
import os
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k in ("VIBB_RUN", "VIBB_STATE", "VIBB_CACHE"):
    os.environ[k] = TMP
os.environ["VIBB_LIBRARY"] = os.path.join(TMP, "lib.json")
os.environ.setdefault("VIBB_UI_PNG", "/dev/null")
sys.path.insert(0, os.path.join(REPO, "pi"))

import daemon  # noqa: E402

IP = [None]
DROPS = []
daemon._wlan_ip = lambda: IP[0]
daemon._netmgmt.invalidate_snapshot = lambda: DROPS.append(IP[0])
daemon.go_status = lambda **_k: {}
orch = daemon.ORCH
orch._mpv_alive = lambda: False

# 1 + 2. /status, and the snapshot dropped on a change only
daemon._NET_UP["val"] = None
assert orch.status()["wifi_up"] is False
n = len(DROPS)
assert orch.status()["wifi_up"] is False and len(DROPS) == n, "no change, no drop"
IP[0] = "192.168.1.62"
assert orch.status()["wifi_up"] is True and len(DROPS) == n + 1, DROPS
assert orch.status()["wifi_up"] is True and len(DROPS) == n + 1
IP[0] = "192.168.1.80"                      # another address: still up
assert orch.status()["wifi_up"] is True and len(DROPS) == n + 1
IP[0] = None
assert orch.status()["wifi_up"] is False and len(DROPS) == n + 2
print("1+2. /status carries wifi_up; only a change drops the snapshot OK")

# 3. /system: the live answer, taken before the snapshot is read
ORDER = []
daemon._wifi_up_now, real = (lambda ip=...: (ORDER.append("up"), True)[1]), daemon._wifi_up_now
daemon.system_status = lambda: (ORDER.append("snapshot"),
                                {"wifi": {"ip": None}})[1]
srv = ThreadingHTTPServer(("127.0.0.1", 0), daemon.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
with urllib.request.urlopen(
        f"http://127.0.0.1:{srv.server_address[1]}/system", timeout=10) as r:
    st = json.loads(r.read())
assert st["wifi_up"] is True and ORDER[:2] == ["up", "snapshot"], (st, ORDER)
daemon._wifi_up_now = real
print("3. /system carries it, read before its snapshot OK")

# 4. the watchdog feeds it every tick
import inspect  # noqa: E402
src = inspect.getsource(daemon._ip_watchdog)
assert "_wifi_up_now(cur)" in src and src.index("_wifi_up_now(cur)") < \
    src.index("if cur is None"), "also when the address is gone"
print("4. the ip watchdog keeps the snapshot honest in the dark OK")

# 5. the screen
from PIL import Image, ImageDraw  # noqa: E402
import ui  # noqa: E402


def wifi_lit(system):
    img = Image.new("RGB", (ui.W, 28), ui.BG)
    ui.battery_corner(ImageDraw.Draw(img), system)
    cols = {img.getpixel((x, y)) for x in range(0, ui.W - 34)
            for y in range(28)}
    return ui.GOOD in cols


assert wifi_lit({"wifi": {"ip": None}, "wifi_up": True}), \
    "online, snapshot still says no: the mark must be lit"
assert not wifi_lit({"wifi": {"ip": "192.168.1.62"}, "wifi_up": False}), \
    "network gone, snapshot still says yes: the mark must go dim"
assert wifi_lit({"wifi": {"ip": "192.168.1.62"}}), "an old daemon: as before"
assert not wifi_lit({"wifi": {"ip": None}})
assert not wifi_lit({"wifi": {"ip": "10.42.0.1", "hotspot": True},
                     "wifi_up": True}), "a hotspot is not 'on a network'"


def stub(system):
    return type("S", (), {"status": {}, "system": system, "dirty": False,
                          "_pp_expect": None, "_pos_expect": None,
                          "vol_mode_until": 0.0, "volume_flash": 0.0,
                          "_expect_target": None, "last_system": 99.0})()


a = stub({"wifi": {"ip": None}, "bt_ready": True})
ui.App._set(a, "status", {"wifi_up": True, "playing": False})
assert a.system["wifi_up"] is True and a.system["bt_ready"] is True, a.system
assert a.last_system == 99.0, "the first sight is not a change"
ui.App._set(a, "status", {"wifi_up": False, "playing": False})
assert a.system["wifi_up"] is False and a.last_system == 0.0, \
    "a change asks for a fresh /system (name + address rows)"
assert "shuffle" not in a.system, "the shuffle fold still rides bt_connected"
b = stub({"wifi": {"ip": "x"}})
ui.App._set(b, "status", {"playing": True})          # an old daemon
assert "wifi_up" not in b.system
c = stub({})
ui.App._set(c, "status", {"wifi_up": True, "bt_connected": False,
                          "shuffle": True})
assert c.system == {"wifi_up": True, "bt_ready": False, "shuffle": True}, c.system
print("5. the mark follows wifi_up at once; a change refetches /system; "
      "old daemons and the hotspot read as before OK")

print("\nall status_wifi_up checks passed")
