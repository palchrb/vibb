#!/usr/bin/env python3
"""AM-143: only a PLAYING Bluetooth speaker (or a warm pass) holds the
Soloist download — and not even that when the build is about to expire.

  1. Sonos, the box's own speaker, a silent BT link: not busy
  2. audio on a BT speaker, a warm pass: busy
  3. busy -> waits; goes ahead the moment the BT session ends
  4. still busy after WAIT_BUSY_S -> this run is skipped
  5. few days left (or no binary): goes ahead at once, busy or not
"""
import io
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["VIBB_STATE"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(REPO, "pi"))
from vibb import soloist_update as U  # noqa: E402

ST = {}
DAYS = [80]


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_urlopen(req, *a, **k):
    url = req if isinstance(req, str) else req.full_url
    assert url.endswith("/status"), url
    return _Resp(json.dumps(ST).encode())


U.urllib.request.urlopen = fake_urlopen
U._installed_days_left = lambda: DAYS[0]
BIN = os.path.join(os.environ["VIBB_STATE"], "soloist")
open(BIN, "w").close()


def busy(**st):
    ST.clear()
    ST.update(st)
    return U._busy()


assert busy(playing=True, source="sonos", output="hat") is None
assert busy(playing=True, source="spotify", output="hat") is None
assert busy(playing=False, output="bt", bt_connected=True) is None
print("1. Sonos, the built-in speaker and a silent BT link do not hold the download OK")
assert busy(playing=True, source="spotify", output="bt") == "a2dp"
assert busy(playing=False, warming=True) == "warming"
print("2. audio on a BT speaker and a warm pass do OK")

U.WAIT_POLL_S = 0.05
U.WAIT_BUSY_S = 5
busy(playing=True, output="bt")
import threading  # noqa: E402
threading.Timer(0.3, lambda: ST.update(playing=False)).start()
t0 = time.monotonic()
assert U._wait_not_busy(BIN) is True
assert 0.25 <= time.monotonic() - t0 < 2
print("3. waits out the BT session, then goes ahead OK")

U.WAIT_BUSY_S = 0.3
busy(playing=True, output="bt")
t0 = time.monotonic()
assert U._wait_not_busy(BIN) is False
assert 0.3 <= time.monotonic() - t0 < 2
assert U.update("http://unused.invalid/x", BIN) == {"result": "skipped", "why": "busy"} \
    or not U.clock_trusted()
print("4. still playing after the wait: this run is skipped OK")

DAYS[0] = U.URGENT_DAYS_LEFT
t0 = time.monotonic()
assert U._wait_not_busy(BIN) is True and time.monotonic() - t0 < 0.2
DAYS[0] = 80
assert U._wait_not_busy(os.path.join(os.environ["VIBB_STATE"], "missing")) is True
print("5. about to expire, or nothing installed: nothing holds it OK")
print("\nall soloist_update_gate checks passed")
