#!/usr/bin/env python3
"""AM-140: a Sonos session does not hold the backup or the Soloist updater.

The speaker streams; the box's radio is idle. Everything else that made
the box "busy" still does: its own playback, a live BT speaker, a warm
pass, hands on the buttons.
"""
import io
import json
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["VIBB_STATE"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(REPO, "pi"))
from vibb import backup, soloist_update  # noqa: E402

ST = {}


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


backup.urllib.request.urlopen = lambda *a, **k: _Resp(json.dumps(ST).encode())
backup._hands_on_box = lambda: False
backup._poweroff_imminent = lambda: False


def busy(**st):
    ST.clear()
    ST.update(st)
    return backup._box_busy()


assert busy(playing=True, source="sonos", output="hat") is False
assert soloist_update._busy() is False, "the updater borrows the same predicate"
print("1. playing on Sonos: not busy (backup and updater may run) OK")
assert busy(playing=True, source="spotify", output="hat") is True
assert busy(playing=True, source="mpv", output="hat") is True
print("2. the box's own playback still holds them OK")
assert busy(playing=False, source="sonos", bt_connected=True) is True
assert busy(playing=True, source="sonos", warming=True) is True
backup._hands_on_box = lambda: True
assert busy(playing=True, source="sonos") is True
print("3. a live BT speaker, a warm pass and hands on the box still hold them OK")
print("\nall box_busy_sonos checks passed")
