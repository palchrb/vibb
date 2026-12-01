#!/usr/bin/env python3
"""The speaker's event socket wakes the poll (AM-108).

The poll cruises at 15 s mid-track; the speaker pushes playbackStatus on
every change. An event only WAKES the UPnP poll — never trusted as state.
Driven against a fake speaker socket (plain TCP; the real one is TLS on
1443, the protocol is the same):

1. handshake -> household -> getGroups -> our group -> subscribe
2. a playbackStatus for our group wakes the poll and opens the settle window
3. a burst inside 1 s is one poll now and ONE more at the window's end
4. another group's event wakes nothing
5. a group we do not coordinate: no subscribe, polling unchanged
6. disarmed: the socket closes
"""
import base64
import hashlib
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k in ("VIBB_RUN", "VIBB_STATE", "VIBB_CACHE"):
    os.environ[k] = TMP
os.environ["VIBB_SONOS_WS_TLS"] = "0"
srv = socket.socket()
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", 0))
srv.listen(4)
os.environ["VIBB_SONOS_WS_PORT"] = str(srv.getsockname()[1])
sys.path.insert(0, os.path.join(REPO, "pi"))

import sonosd  # noqa: E402

sonosd.log = lambda m: LOG.append(m)
LOG = []
UID = "RINCON_KID000000001400"
GID = UID + ":100"
with open(sonosd.CACHE_FILE, "w") as f:
    json.dump({"players": {UID: {"ip": "127.0.0.1", "name": "Stua"}}}, f)

FAKE = {"coordinator": UID, "got": [], "conns": 0}
CONN = {}


def frame(obj):
    data = json.dumps(obj).encode()
    n = len(data)
    hdr = struct.pack("!BB", 0x81, n) if n < 126 else struct.pack("!BBH", 0x81, 126, n)
    return hdr + data


def read_frame(c):
    b1, b2 = c.recv(2, socket.MSG_WAITALL)
    ln = b2 & 0x7F
    if ln == 126:
        (ln,) = struct.unpack("!H", c.recv(2, socket.MSG_WAITALL))
    mask = c.recv(4, socket.MSG_WAITALL)
    data = c.recv(ln, socket.MSG_WAITALL) if ln else b""
    return b1 & 0x0F, bytes(x ^ mask[i % 4] for i, x in enumerate(data))


def serve():
    while True:
        c, _ = srv.accept()
        FAKE["conns"] += 1
        req = b""
        while b"\r\n\r\n" not in req:
            req += c.recv(4096)
        head = req.decode()
        assert "X-Sonos-Api-Key: 123e4567" in head and "v1.api.smartspeaker.audio" in head, head
        key = [ln.split(": ", 1)[1] for ln in head.split("\r\n")
               if ln.lower().startswith("sec-websocket-key")][0]
        acc = base64.b64encode(hashlib.sha1(
            (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        c.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                   f"Connection: Upgrade\r\nSec-WebSocket-Accept: {acc}\r\n\r\n").encode())
        CONN["c"] = c
        try:
            while True:
                op, data = read_frame(c)
                if op == 0x8:
                    break
                m = json.loads(data)
                h = m[0]
                FAKE["got"].append(h.get("command"))
                if not h:
                    c.sendall(frame([{"namespace": "global", "householdId": "Sonos_HH",
                                      "type": "globalError", "success": False}, {}]))
                elif h.get("command") == "getGroups":
                    c.sendall(frame([{"namespace": "groups:1", "response": "getGroups",
                                      "success": True, "cmdId": h["cmdId"]},
                                     {"groups": [{"id": GID, "coordinatorId": FAKE["coordinator"],
                                                  "playerIds": [UID]}]}]))
                elif h.get("command") == "subscribe":
                    ns = h.get("namespace")
                    ok = not ((ns in ("playerVolume:1", "groupVolume:1")
                               and FAKE.get("refuse_volume"))
                              or ns in FAKE.get("refuse", ()))
                    FAKE.setdefault("subs", []).append((ns, h.get("playerId") or h.get("groupId")))
                    c.sendall(frame([{"namespace": ns, "response": "subscribe",
                                      "success": ok, "cmdId": h["cmdId"]}, {}]))
        except (OSError, ValueError):
            pass
        c.close()


threading.Thread(target=serve, daemon=True).start()

sess = sonosd.Session()
sess.uid, sess.armed = UID, True
ev = sonosd.EventSocket(sess)
threading.Thread(target=ev.run, daemon=True).start()
ev.kick()


def wait(pred, t=5.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def push(gid=GID, state="PLAYBACK_STATE_PAUSED"):
    CONN["c"].sendall(frame([{"namespace": "playback:1", "groupId": gid,
                              "type": "playbackStatus"},
                             {"playbackState": state, "positionMillis": 1000}]))


# 1. the handshake ladder ends in a subscribe to OUR group
assert wait(lambda: ev.healthy), (LOG, FAKE)
assert FAKE["got"][:3] == [None, "getGroups", "subscribe"], FAKE["got"]
print("1. handshake -> household -> our group -> subscribe OK")

# 2. an event wakes the poll and opens the settle window
time.sleep(1.1)
sess._wake.clear(); sess._fast_at = 0.0
push()
assert wait(lambda: sess._wake.is_set(), 2), "an event must wake the poll"
assert time.monotonic() - sess._fast_at < 2, "and open the settle window"
print("2. a playbackStatus wakes the poll at once OK")

# 3. a burst: one poll now, and ONE more at the end of the 1 s window
time.sleep(1.1)
sess._wake.clear()
push("" and GID); push(state="PLAYBACK_STATE_BUFFERING")
assert wait(lambda: sess._wake.is_set(), 1)
sess._wake.clear()
push(state="PLAYBACK_STATE_PLAYING")       # inside the window
time.sleep(0.3)
assert not sess._wake.is_set(), "no flood inside the 1 s window"
assert wait(lambda: sess._wake.is_set(), 1.5), "the last change is read at the window's end"
print("3. a burst coalesces, the last change is never dropped OK")

# 4. another group's event wakes nothing
time.sleep(1.1)
sess._wake.clear()
push(gid="RINCON_OTHER:7")
time.sleep(0.4)
assert not sess._wake.is_set(), "another room's playback is not ours"
print("4. another group's event is ignored OK")

# 5. we coordinate nothing (grouped into another room): no subscribe
FAKE["coordinator"] = "RINCON_SOMEONE_ELSE"
FAKE["got"].clear()
CONN["c"].sendall(bytes([0x88, 0]))         # the speaker closes; we reconnect
assert wait(lambda: "getGroups" in FAKE["got"], 5), FAKE
time.sleep(0.3)
assert "subscribe" not in FAKE["got"] and not ev.healthy, FAKE["got"]
print("5. a group we do not coordinate is not followed OK")

# 6. disarmed: the socket closes
FAKE["coordinator"] = UID
ev.kick()
assert wait(lambda: ev.healthy, 8), LOG
sess.armed = False
assert wait(lambda: ev.ws is None and not ev.healthy, 8)
print("6. a disarmed session closes the socket OK")

# 7. the sidecar starts the thread, and play/adopt kick it
src = open(os.path.join(REPO, "pi", "sonosd.py"), encoding="utf-8").read()
assert "threading.Thread(target=EVENTS_SOCKET.run" in src
assert src.count("_events_kick()") >= 2
print("7. wired into main(), play and adopt OK")

# 8. AM-115: /state?wait=<seq> holds until a NEWER snapshot exists — the
#    socket heard a pause within a second, vibbd read us every 5 s.
s8 = sonosd.Session()
s8.publish(transport="PLAYING")
have = s8.state()["seq"]
t0 = time.monotonic()
threading.Timer(0.3, lambda: s8.publish(transport="PAUSED_PLAYBACK")).start()
s8.wait_newer(have, 5)
took = time.monotonic() - t0
assert 0.2 < took < 2 and s8.state()["transport"] == "PAUSED_PLAYBACK", took
t0 = time.monotonic()
s8.wait_newer(s8.state()["seq"], 0.4)       # nothing new: the max holds
assert 0.3 < time.monotonic() - t0 < 2
t0 = time.monotonic()
s8.wait_newer(999, 5)                       # a restarted sidecar's seq is
assert time.monotonic() - t0 < 0.2          # LOWER: answer at once
src = open(os.path.join(REPO, "pi", "sonosd.py"), encoding="utf-8").read()
assert "SESSION.wait_newer(" in src and "STATE_WAIT_MAX_S" in src
print("8. /state?wait= answers on the next snapshot, at most max, "
      "at once after a restart OK")

# 9. AM-115: a speaker's new DHCP address reconnects the socket at once —
#    it dials the CACHED ip and had backed off to 300 s
ev9 = sonosd.EventSocket(sess)
ev9.uid, ev9.ip = UID, "10.0.0.5"
old_sock = sonosd.EVENTS_SOCKET
sonosd.EVENTS_SOCKET = ev9
try:
    sonosd._save_cache({"players": {UID: {"ip": "10.0.0.5"}}})
    assert not ev9._kick.is_set(), "same address: nothing to do"
    sonosd._save_cache({"players": {UID: {"ip": "10.0.0.9"}}})
    assert ev9._kick.is_set(), "a moved speaker must redial now"
finally:
    sonosd.EVENTS_SOCKET = old_sock
    with open(sonosd.CACHE_FILE, "w") as f:
        json.dump({"players": {UID: {"ip": "127.0.0.1", "name": "Stua"}}}, f)
print("9. a changed speaker ip redials the event socket at once OK")

# 10. vibbd long-polls the sidecar: a wake of its own reads at once, a
#     dead sidecar never spins the loop, an old sidecar that ignores
#     ?wait= falls back to the fixed cadence
dsrc = open(os.path.join(REPO, "pi", "daemon.py"), encoding="utf-8").read()
body = dsrc[dsrc.index("    ends_near = 0\n    seq = None"):]
body = body[:body.index("raw_dur = snap.get")]
assert '"/state?wait={seq}&max=' in body
assert "_sonos_wake.is_set() or seq is None" in body, "own wakes read at once"
dead = body[body.index("except _renderer.SidecarDown"):]
assert dead.index("_sonos_wake.wait(") < dead.index("continue"), \
    "a refused connection must wait, not spin"
assert "time.monotonic() - t0 < 0.5" in body, "old sidecar: no spin"
print("10. vibbd asks for the next snapshot, never spins OK")

# 11. AM-124: the speaker's own playbackError is logged with its code —
#     named fields only (the body may carry a signed url) — and wakes the
#     poll; another group's error is not ours
LOG.clear()
time.sleep(1.1)
sess._wake.clear()
ev11 = sonosd.EventSocket(sess)
ev11.gid = GID
ev11._on_message([{"namespace": "playback:1", "groupId": GID,
                   "type": "playbackError"},
                  {"errorCode": "ERROR_PLAYBACK_FAILED", "reason": "x",
                   "httpStatus": 403,
                   "url": "https://cdn.example/a?token=SECRET"}])
assert any("could not play" in m and "ERROR_PLAYBACK_FAILED" in m
           and "httpStatus=403" in m for m in LOG), LOG
assert not any("SECRET" in m for m in LOG), "no url in the journal"
assert sess._wake.is_set() or ev11._timer is not None
LOG.clear()
ev11._on_message([{"namespace": "playback:1", "groupId": "OTHER:1",
                   "type": "playbackError"}, {"errorCode": "E"}])
assert LOG == [], "another room's error is not ours"
ev11._on_message([{"namespace": "playback:1", "groupId": GID,
                   "type": "playbackError"}, {}])
assert LOG == ["events: speaker could not play — no detail"], LOG
print("11. the speaker's playbackError is logged with its code, url-free OK")

# 12. AM-126/128: the socket also follows OUR GROUP's volume — a turn of
#     any member, the Sonos app's slider, our own set — it lands in the
#     aux and wakes the poll; another group's volume is not ours. A
#     refused group subscription falls back to the player's volume; both
#     refused keeps the playback events running.
assert ("groupVolume:1", GID) in FAKE["subs"], FAKE["subs"]
assert not any(ns == "playerVolume:1" for ns, _ in FAKE["subs"]), \
    "the group volume answered: no player subscription on top"
sess.armed = True                            # test 6 disarmed it
ev.kick()
assert wait(lambda: ev.healthy and ev.ws is not None, 8), LOG
assert ev.vol_events is True
time.sleep(1.1)
sess._wake.clear()
CONN["c"].sendall(frame([{"namespace": "groupVolume:1", "groupId": GID,
                          "type": "groupVolume"},
                         {"volume": 17, "muted": False, "fixed": False}]))
assert wait(lambda: sess._aux.get("volume") == 17), sess._aux
assert wait(lambda: sess._wake.is_set()), "the poll publishes it now"
CONN["c"].sendall(frame([{"namespace": "groupVolume:1", "groupId": "OTHER:9",
                          "type": "groupVolume"}, {"volume": 90}]))
time.sleep(0.3)
assert sess._aux.get("volume") == 17, "another group's volume is not ours"
# the group subscription refused: the player's own volume instead
FAKE["refuse"] = ("groupVolume:1",)
FAKE["subs"].clear()
n0 = FAKE["conns"]
CONN["c"].sendall(bytes([0x88, 0]))         # the speaker closes; we reconnect
assert wait(lambda: FAKE["conns"] > n0 and ev.healthy and ev.vol_events, 15), \
    (LOG, FAKE["subs"])
assert ("playerVolume:1", UID) in FAKE["subs"], FAKE["subs"]
time.sleep(1.1)
CONN["c"].sendall(frame([{"namespace": "playerVolume:1", "playerId": UID,
                          "type": "playerVolume"}, {"volume": 23}]))
assert wait(lambda: sess._aux.get("volume") == 23), sess._aux
CONN["c"].sendall(frame([{"namespace": "playerVolume:1", "playerId": "RINCON_OTHER",
                          "type": "playerVolume"}, {"volume": 90}]))
time.sleep(0.3)
assert sess._aux.get("volume") == 23, "another player's volume is not ours"
FAKE["refuse"] = ()
LOG.clear()
FAKE["refuse_volume"] = True
n0 = FAKE["conns"]
CONN["c"].sendall(bytes([0x88, 0]))
assert wait(lambda: FAKE["conns"] > n0 and ev.healthy, 15), (LOG, FAKE["conns"])
assert wait(lambda: any("volume subscribe refused" in m for m in LOG)), LOG
assert ev.healthy and ev.vol_events is False
FAKE["refuse_volume"] = False
print("12. the group's volume reaches the snapshot at once; player volume "
      "is the fallback; a refusal is harmless OK")

# 13. AM-128: a child long-presses play on another speaker and it joins
#     OUR group (measured: GROUP_STATUS_UPDATED, same group id). The poll
#     wakes, the socket stays. A group that moved or dissolved still
#     starts the socket over.
n0 = FAKE["conns"]
time.sleep(1.1)
sess._wake.clear()
CONN["c"].sendall(frame([{"namespace": "playback:1", "groupId": GID,
                          "type": "groupCoordinatorChanged"},
                         {"groupStatus": "GROUP_STATUS_UPDATED",
                          "groupName": "Edith + 1"}]))
assert wait(lambda: sess._wake.is_set()), "the poll reads the new shape"
time.sleep(1.5)
assert FAKE["conns"] == n0 and ev.healthy, "a member joining keeps the socket"
CONN["c"].sendall(frame([{"namespace": "playback:1", "groupId": GID,
                          "type": "groupCoordinatorChanged"},
                         {"groupStatus": "GROUP_STATUS_GONE"}]))
assert wait(lambda: FAKE["conns"] > n0 and ev.healthy, 15), \
    "a dissolved group starts the socket over"
print("13. a room joining our group wakes the poll, keeps the socket; a "
      "dissolved group reconnects OK")

# 14. AM-128: the /volume verb and the aux read use the GROUP volume; a
#     member or a speaker without it falls back to the player volume
class _GRC:
    def __init__(self, fail=False):
        self.calls, self.fail, self.v = [], fail, 40

    def _go(self, name, args):
        self.calls.append(name)
        if self.fail:
            raise RuntimeError("UPnP Error 701")

    def SnapshotGroupVolume(self, a):
        self._go("snap", a)

    def GetGroupVolume(self, a):
        self._go("get", a)
        return {"CurrentVolume": str(self.v)}

    def SetGroupVolume(self, a):
        self._go("set", a)
        self.v = dict(a)["DesiredVolume"]


class _VSpk:
    def __init__(self, fail=False):
        self.groupRenderingControl = _GRC(fail)
        self.volume = 11


spk = _VSpk()
sonosd._vol_set(spk, 25)
assert spk.groupRenderingControl.calls == ["snap", "set"] and spk.volume == 11
assert sonosd._vol_get(spk) == 25
spk = _VSpk(fail=True)
sonosd._vol_set(spk, 25)
assert spk.volume == 25, "a refused group volume sets the player volume"
assert sonosd._vol_get(spk) == 25
src = open(os.path.join(REPO, "pi", "sonosd.py")).read()
verb = src[src.index('elif name == "volume":'):src.index('elif name == "queue_play":')]
assert "_vol_set(spk, v)" in verb and "spk.volume" not in verb
assert "_vol_get(spk)" in src
print("14. the volume verb and the aux read drive the group, player volume "
      "as fallback OK")

print("\nall sonos_events checks passed")
