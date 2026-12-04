#!/usr/bin/env python3
"""Gate: /status only probes the BT transport for the icon when the speaker
is the ACTIVE output.

The bt_connected icon field forked bluealsa-aplay / dbus-enumerated on EVERY
/status (~1/s) whenever a speaker was configured — even while playing on the
built-in speaker, and worst of all it hammered a wedged controller's bluealsa
when the speaker was off/crashed. Now it only probes when output==bt, and
omits the field on local (the UI icon keeps its last value via /system). The
bt_lost/bt_waiting resume path (_bt_wait_state) is unchanged — it already
probes only when a wait intent is pending, so this doesn't starve drop-
recovery."""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["VIBB_STATE"] = tempfile.mkdtemp()
os.environ["VIBB_CACHE"] = tempfile.mkdtemp()
os.environ["VIBB_RUN"] = tempfile.mkdtemp()
os.environ["VIBB_LIBRARY"] = os.path.join(os.environ["VIBB_STATE"],
                                            "lib.json")
sys.path.insert(0, os.path.join(REPO, "pi"))

import daemon  # noqa: E402

daemon.go_status = lambda **_k: {}
orch = daemon.ORCH
orch._mpv_alive = lambda: False
orch.target, orch.source = None, None

# a speaker IS configured (so the icon path is in play at all)
daemon._bt.MAC_FILE = os.path.join(os.environ["VIBB_RUN"], "bt-mac")
with open(daemon._bt.MAC_FILE, "w") as f:
    f.write("2C:FD:B3:FA:DA:04")

probes = []
daemon._bt_transport_ready = lambda: (probes.append(1), True)[1]

# 1. output == local (nothing pending), where a look would be a FORK (the
#    cli backend): ZERO transport probes, and the bt_connected field is
#    OMITTED (not sent as False)
daemon.current_output = lambda **_k: {"output": "local"}
daemon.btbus.backend = lambda: "cli"
st = orch.status()
assert probes == [], f"no BT probe on the built-in output, got {probes}"
assert "bt_connected" not in st, \
    "bt_connected must be omitted on local (icon keeps last value via /system)"
print("1. output=local, cli backend: no BT transport probe, bt_connected omitted OK")

# 1b. AM-166: on the D-Bus backend a look is one read from bluetoothd —
#     the mark may follow, but never faster than one look per
#     BT_ICON_IDLE_S however often /status is asked
daemon.btbus.backend = lambda: "dbus"
assert daemon.BT_ICON_IDLE_S == 5.0, "the cheap cadence (owner: 'gjor det billig')"
daemon._BT_ICON.update(at=0.0, val=None)
clock = [1000.0]
daemon.time = __import__("types").SimpleNamespace(
    **{k: getattr(daemon.time, k) for k in dir(daemon.time) if not k.startswith("_")})
real_mono = daemon.time.monotonic
daemon.time.monotonic = lambda: clock[0]
for _ in range(20):                       # twenty /status inside one window
    st = orch.status()
assert probes == [1] and st.get("bt_connected") is True, (probes, st.get("bt_connected"))
clock[0] += 4.9
orch.status()
assert probes == [1], "still inside the window"
clock[0] += 0.2
daemon._bt_transport_ready = lambda: (probes.append(1), False)[1]
st = orch.status()
assert probes == [1, 1] and st.get("bt_connected") is False, (probes, st)
# a look that fails says nothing (the mark keeps /system's value)
clock[0] += 6
def boom():
    raise RuntimeError("bus gone")
daemon._bt_transport_ready = boom
assert "bt_connected" not in orch.status()
# switched off
clock[0] += 6
daemon.BT_ICON_IDLE_S = 0
daemon._bt_transport_ready = lambda: (probes.append(1), True)[1]
n = len(probes)
assert "bt_connected" not in orch.status() and len(probes) == n
daemon.BT_ICON_IDLE_S = 5.0
daemon.time.monotonic = real_mono
print("1b. output=local, dbus backend: one look per 5 s at most, off with 0 OK")

# 2. output == bt: the icon probes and the field is present
probes.clear()
daemon.current_output = lambda **_k: {"output": "bt"}
st = orch.status()
assert st.get("bt_connected") is True, "output=bt must report bt_connected"
assert len(probes) >= 1, "output=bt must probe the transport for the icon"
print("2. output=bt: BT transport probed, bt_connected present OK")

print("\nall status_bt_probe_local checks passed")
