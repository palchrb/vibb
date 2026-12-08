#!/usr/bin/env python3
"""A Wi-Fi profile's name is not the network's (field 2026-12-08).

The network typed into Raspberry Pi Imager arrives through netplan as a
profile named 'netplan-wlan0-<SSID>'. netmgmt took profile names for
SSIDs: the saved home network showed under that name, a scan called it
unknown, connecting without a password and forgetting it failed, and
saving it again made a second profile. Now the SSID is read from each
profile, and profiles are addressed by uuid.
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["VIBB_RUN"] = tempfile.mkdtemp()
os.environ["VIBB_STATE"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(REPO, "pi"))

from vibb import netmgmt  # noqa: E402

PROFILES = {  # uuid: (name, ssid, type)
    "u-1": ("netplan-wlan0-Hjemme", "Hjemme", "802-11-wireless"),
    "u-2": ("Hytta", "Hytta", "802-11-wireless"),
    "u-3": ("netplan-wlan0-A\\:B", "A:B", "802-11-wireless"),
    "u-4": ("vibb-hotspot", "Vibb-zero2", "802-11-wireless"),
    "u-5": ("Wired", "", "802-3-ethernet"),
}
CALLS = []


def fake_nmcli(*args, timeout=60):
    CALLS.append(args)
    if args[:5] == ("-t", "-f", "UUID,TYPE,NAME", "connection", "show"):
        return 0, "\n".join(f"{u}:{t}:{n}" for u, (n, _s, t)
                            in PROFILES.items())
    if args[:2] == ("-g", "802-11-wireless.ssid"):
        ssid = PROFILES[args[-1]][1]
        return 0, ssid.replace(":", "\\:")
    if args[:3] == ("-t", "-f", "IN-USE,SIGNAL,SECURITY,SSID"):
        return 0, " :70:WPA2:Hjemme\n :40:WPA2:Naboen"
    return 0, ""


netmgmt._nmcli = fake_nmcli
netmgmt.hotspot_active = lambda: False
netmgmt.wifi_state = lambda: (True, "Hjemme", "10.0.0.9")
netmgmt.net_changed[0] = lambda: None
netmgmt.log = lambda msg: None


def acts(verb):
    return [c for c in CALLS if c[:2] == ("connection", verb)]


# 1. the saved networks by SSID, hotspot and non-Wi-Fi left out
assert netmgmt._known_wifi_names() == {"Hjemme", "Hytta", "A:B"}, \
    netmgmt._known_wifi_names()
print("1. saved networks are named by their SSID, not their profile OK")

# 2. a scan knows the netplan network
nets = {n["ssid"]: n for n in netmgmt.wifi_scan()["networks"]}
assert nets["Hjemme"]["known"] and not nets["Naboen"]["known"], nets
print("2. a scan marks the netplan network as saved OK")

# 3. connecting without a password brings up its profile by uuid
CALLS.clear()
r = netmgmt.wifi_connect("Hjemme")
assert r["ok"], r
assert acts("up") == [("connection", "up", "uuid", "u-1")], acts("up")
assert ("connection", "modify", "uuid", "u-1", "802-11-wireless.bgscan",
        "", "ipv6.method", "disabled") in CALLS, CALLS
print("3. connect: 'up uuid' of the netplan profile, then tuned OK")

# 4. saving it again with a password updates it, no second profile
CALLS.clear()
r = netmgmt.wifi_add("Hjemme", "nytt-passord")
assert r["ok"], r
assert not acts("add"), acts("add")
assert acts("modify")[0][:4] == ("connection", "modify", "uuid", "u-1")
print("4. add: the password goes into the existing profile OK")

# 5. forgetting it deletes the netplan profile
CALLS.clear()
netmgmt.wifi_forget("Hjemme")
assert acts("delete") == [("connection", "delete", "uuid", "u-1")], \
    acts("delete")
print("5. forget: the netplan profile is the one deleted OK")

# 6. a box profile named after its network is preferred over netplan's
PROFILES["u-6"] = ("Hjemme", "Hjemme", "802-11-wireless")
assert netmgmt._uuids_for("Hjemme") == ["u-6", "u-1"]
CALLS.clear()
netmgmt.wifi_forget("Hjemme")
assert acts("delete") == [("connection", "delete", "uuid", "u-6",
                           "uuid", "u-1")], acts("delete")
print("6. two profiles for one network: both forgotten, the box's first OK")

# 7. an escaped ':' survives in both the name and the SSID
assert netmgmt._uuids_for("A:B") == ["u-3"]
print("7. ':' in a name or an SSID OK")
