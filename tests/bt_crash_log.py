#!/usr/bin/env python3
"""AM-149: Bluetooth controller crashes are recorded for good.

  1. the two kernel signatures are recognised, nothing else is
  2. a death loop is ONE episode (n counts its lines); a crash a few
     minutes later is a new one
  3. each episode carries the context and the Bluetooth hours at its moment
  4. the file survives a restart; the boot backlog read again adds nothing
  5. a backlog crash (older than the daemon) is recorded without context
  6. playback seconds are counted only while audio goes out over Bluetooth,
     and reach the disk
  7. follow() feeds from a reader process and stops without journalctl
  8. the daemon wires it: started in main(), flushed on SIGTERM, /bt/crashes
"""
import json
import os
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["VIBB_STATE"] = tempfile.mkdtemp()
os.environ["VIBB_BT_CRASH_GAP"] = "60"
sys.path.insert(0, os.path.join(REPO, "pi"))
from vibb import btcrash  # noqa: E402

HW = "{t} zero2 kernel: Bluetooth: hci0: hardware error 0x00"
TO = "{t} zero2 kernel: Bluetooth: hci0: command 0x0c03 tx timeout"

assert btcrash.parse_line(HW.format(t="1733300000.5")) == (1733300000.5, "hardware_error")
assert btcrash.parse_line(TO.format(t="1733300001")) == (1733300001.0, "cmd_timeout")
assert btcrash.parse_line("1733300000.5 zero2 kernel: brcmfmac: power save enabled") is None
assert btcrash.parse_line("1733300000.5 zero2 python3[1]: hci0: hardware error") is None, \
    "only the kernel's own line counts"
assert btcrash.parse_line("garbage") is None
print("1. hardware error and command timeout are recognised, nothing else OK")

path = os.path.join(os.environ["VIBB_STATE"], "bt-crashes.json")
CTX = {"output": "bt", "speaker": "AA:BB:CC:DD:EE:FF", "wifi": "connected"}
LOG = []
rec = btcrash.Recorder(path, context=lambda: dict(CTX), log=LOG.append)
T = time.time()
rec.played(2 * 3600)
assert rec.feed(T, "hardware_error", now=T) == "new"
for i in range(1, 30):
    assert rec.feed(T + 2 * i, "hardware_error", now=T + 2 * i) == "more"
assert rec.feed(T + 59, "cmd_timeout", now=T + 59) == "more"
s = rec.summary()
assert s["count"] == 1 and s["events"][0]["n"] == 31, s
assert s["events"][0]["kinds"] == {"hardware_error": 30, "cmd_timeout": 1}
rec.played(3600)
assert rec.feed(T + 59 + 400, "hardware_error", now=T + 459) == "new"
assert rec.summary()["count"] == 2
print("2. a death loop is one episode; a later crash is a new one OK")

e0, e1 = rec.summary()["events"]
assert e0["ctx"] == CTX and e0["late"] is False and e0["kind"] == "hardware_error"
assert e0["bt_play_s"] == 7200 and e1["bt_play_s"] == 10800, (e0, e1)
assert rec.summary()["per_100h"] == round(2 * 100 / 3.0, 1)
assert any("hardware_error recorded" in line for line in LOG)
print("3. context and Bluetooth hours are stamped on each episode OK")

rec.flush()
on_disk = json.load(open(path))
assert len(on_disk["events"]) == 2 and on_disk["bt_play_s"] == 10800
rec2 = btcrash.Recorder(path, context=lambda: {"x": 1})
assert rec2.summary()["count"] == 2 and rec2.summary()["bt_play_s"] == 10800
assert rec2.feed(T, "hardware_error") == "old"
assert rec2.feed(T + 30, "hardware_error") == "old"
assert rec2.summary()["count"] == 2
print("4. survives a restart; the backlog read again adds nothing OK")

assert rec2.feed(T + 5000, "hardware_error", now=T + 9000) == "new"
late = rec2.summary()["events"][-1]
assert late["late"] is True and late["ctx"] is None, late
print("5. a crash from before the daemon started: recorded, no made-up context OK")

p3 = os.path.join(os.environ["VIBB_STATE"], "c3.json")
rec3 = btcrash.Recorder(p3)
ON = [False]
stop = threading.Event()
th = threading.Thread(target=btcrash.count_playback,
                      args=(rec3, lambda: ON[0], stop, 0.05), daemon=True)
th.start()
time.sleep(0.3)
assert rec3.summary()["bt_play_s"] == 0 and rec3.data["bt_play_s"] == 0
ON[0] = True
time.sleep(0.5)
ON[0] = False
got = rec3.data["bt_play_s"]
assert 0.3 <= got <= 0.8, got
time.sleep(0.2)
assert rec3.data["bt_play_s"] == got, "silence does not count"
stop.set()
th.join(2)
rec3.flush()
assert abs(json.load(open(p3))["bt_play_s"] - got) < 1e-6
print("6. only Bluetooth playback counts, and it reaches the disk OK")

p4 = os.path.join(os.environ["VIBB_STATE"], "c4.json")
rec4 = btcrash.Recorder(p4, context=lambda: {"k": 1})
now = time.time()
script = (f"print('{now - 1:.3f} zero2 kernel: Bluetooth: hci0: hardware error 0x00', flush=True);"
          f"print('{now - 1:.3f} zero2 kernel: usb 1-1: new device', flush=True);"
          "import time; time.sleep(30)")
stop = threading.Event()
th = threading.Thread(target=btcrash.follow,
                      args=(rec4, stop, [sys.executable, "-c", script]), daemon=True)
th.start()
end = time.monotonic() + 5
while time.monotonic() < end and rec4.summary()["count"] == 0:
    time.sleep(0.05)
assert rec4.summary()["count"] == 1 and rec4.summary()["events"][0]["ctx"] == {"k": 1}
stop.set()
MSG = []
rec5 = btcrash.Recorder(os.path.join(os.environ["VIBB_STATE"], "c5.json"), log=MSG.append)
t0 = time.monotonic()
btcrash.follow(rec5, cmd=["/nonexistent/journalctl"])
assert time.monotonic() - t0 < 2 and any("no journalctl" in m for m in MSG), MSG
print("7. follow() feeds from the reader; no journalctl = it stops, quietly OK")

src = open(os.path.join(REPO, "pi", "daemon.py")).read()
main = src[src.index("\ndef main():"):]
assert "_btcrash_start()" in main[:900]
term = src[src.index("def _on_term("):src.index("def _on_term(") + 900]
assert "_BTCRASH[0].flush()" in term
assert 'url.path == "/bt/crashes"' in src
ctx = src[src.index("def _btcrash_context("):src.index("def _btcrash_on_bt(")]
for key in ('"stack"', '"output"', '"speaker"', '"wifi"', '"wifi_ps"', '"battery"', '"uptime_s"'):
    assert key in ctx, key
print("8. the daemon starts it, flushes it on the way down and serves /bt/crashes OK")
print("\nall bt_crash_log checks passed")
