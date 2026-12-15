#!/usr/bin/env python3
"""An entry cover over the server's cap (COVER_MAX, 512 KB) goes as a
300 px JPEG, the section logos' rule (_fit_cover). It used to be skipped
without a word: a feed's cover.jpg from before the box downscaled is
~600 KB, and Snipp Snapp Snute had no picture in the server app (field
2026-12-15). A cover under the cap still goes byte for byte."""
import hashlib
import io
import json
import os
import random
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k in ("VIBB_RUN", "VIBB_STATE", "VIBB_CACHE"):
    os.environ[k] = TMP
os.environ["VIBB_SETTINGS"] = os.path.join(TMP, "settings.json")
sys.path.insert(0, os.path.join(REPO, "pi"))

from PIL import Image  # noqa: E402
from vibb import serverlink  # noqa: E402

rnd = random.Random(7)


def noise_jpeg(path, px, quality):
    im = Image.new("RGB", (px, px))
    im.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256))
                for _ in range(px * px)])
    im.save(path, "JPEG", quality=quality)
    return os.path.getsize(path)


big = os.path.join(TMP, "feed-big", "cover.jpg")
small = os.path.join(TMP, "feed-small", "cover.jpg")
junk = os.path.join(TMP, "feed-junk", "cover.jpg")
for p in (big, small, junk):
    os.makedirs(os.path.dirname(p))
assert noise_jpeg(big, 700, 95) > serverlink.COVER_MAX, "the fixture must be big"
assert noise_jpeg(small, 120, 80) <= serverlink.COVER_MAX
with open(junk, "wb") as f:
    f.write(b"not an image" * 100000)

lib = {"sections": [{"id": "s", "name": "S", "entries": [
    {"id": "big1", "target": "https://feeds.example.com/a", "image": big},
    {"id": "sml1", "target": "https://feeds.example.com/b", "image": small},
    {"id": "jnk1", "target": "https://feeds.example.com/c", "image": junk},
    {"id": "url1", "target": "https://feeds.example.com/d",
     "image": "https://img.example.com/x.jpg"}]}]}
covers, paths = serverlink.entry_covers(lib)

# 1. the big one is in the report now, as its downscale's sha
assert "big1" in covers, covers
data = serverlink._cover_bytes(big)
assert data and len(data) <= serverlink.COVER_MAX, len(data or b"")
assert hashlib.sha256(data).hexdigest() == covers["big1"]
w, h = Image.open(io.BytesIO(data)).size
assert max(w, h) == 300, (w, h)
assert paths[covers["big1"]] == big
print("1. an oversized cover goes as a 300 px JPEG OK")

# 2. a small one is untouched: its own sha, its own bytes
raw = open(small, "rb").read()
assert covers["sml1"] == hashlib.sha256(raw).hexdigest()
assert serverlink._cover_bytes(small) == raw
print("2. a cover under the cap goes byte for byte OK")

# 3. not an image, or not a file: no cover (as before)
assert "jnk1" not in covers and "url1" not in covers, covers
print("3. junk and remote addresses stay out OK")

# 4. the upload path PUTs the downscale under the reported sha
lk = object.__new__(serverlink.Link)
lk._state_at = 0.0
lk._status_key = None
lk._changed_at = None
lk._force_state = lk._sweep = lk._covers_owed = False
lk._busy_now = lambda: False
sent = []


def fake_req(method, path, body=None, ok=(200,), ctype=None, timeout=None):
    sent.append((method, path, body, ctype))
    if (method, path) == ("POST", "state"):
        return 200, {}, json.dumps({"need": [covers["big1"]]}).encode()
    return 204, {}, b""


lk._req = fake_req
lk.build_state = lambda: (setattr(lk, "_cover_paths", paths) or {"x": 1})
lk.send_state()
puts = [s for s in sent if s[0] == "PUT"]
assert len(puts) == 1, sent
assert puts[0][1] == f"covers/{covers['big1']}" and puts[0][2] == data
assert puts[0][3] == "image/jpeg"
print("4. the PUT carries the downscale under its sha OK")

# 5. cached: a second report does not re-encode an unchanged file
calls = []
real = serverlink._fit_cover
serverlink._fit_cover = lambda d: calls.append(1) or real(d)
serverlink.entry_covers(lib)
assert calls == [], "unchanged files must come from the cache"
serverlink._fit_cover = real
print("5. unchanged covers are not re-encoded OK")
print("COVER FIT OK")
