#!/usr/bin/env python3
"""An NRK series on Sonos keeps its place like a podcast does (AM-106).

The url kind was the only one let through three gates: the bookmark,
the poller's bookmark/ends-near tick, and the episode-end advance. An NRK
series rides `nrk_program` (the NRK Radio Sonos service), so a series
played in another room came back to the box at the top of the episode
and stopped at its end instead of playing the next one. A daemon restart
mid-session adopted it as `url` and matched nothing (the speaker holds
the SERVICE uri, never the episode url), so bookmarks stopped entirely.
The music app's port had them all (2026-11-30)."""
import os
import re
import sys
import tempfile
import time
import urllib.parse

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k in ("VIBB_RUN", "VIBB_STATE", "VIBB_CACHE"):
    os.environ[k] = TMP
os.environ["VIBB_SETTINGS"] = os.path.join(TMP, "settings.json")
os.environ["VIBB_SONOS_API"] = "http://127.0.0.1:9"   # never reached here
sys.path.insert(0, os.path.join(REPO, "pi"))

import daemon  # noqa: E402
from vibb.bookmarks import load_state  # noqa: E402
from vibb.library import state_key  # noqa: E402

TARGET = "https://radio.nrk.no/serie/ninas-hemmelige-reise"
orch = daemon.ORCH
orch.target, orch.source = TARGET, "sonos"
orch.sonos_kind = "nrk_program"
orch.sonos_queue = [
    {"url": "https://radio.nrk.no/serie/ninas-hemmelige-reise/s1/e1",
     "id": "MSUB19000119", "title": "Episode 1"},
    {"url": "https://radio.nrk.no/serie/ninas-hemmelige-reise/s1/e2",
     "id": "MSUB19000219", "title": "Episode 2"}]
orch.sonos_idx = 1
orch.sonos_bm_hold = None
orch._seek_at = 0.0
orch.sonos_snap = {"armed": True, "ours": True, "transport": "PLAYING",
                   "rel_s": 612.0, "dur_s": 1500.0, "stale_s": 0.0}
orch.sonos_snap_at = time.monotonic()

# 1. the bookmark is written for the series, keyed by the episode id
orch._sonos_bookmark_now()
st = load_state(state_key(TARGET))
assert st and abs(st["pos"] - 612.0) < 2 and st.get("id") == "MSUB19000219", st
print("1. an NRK series on Sonos writes its bookmark by episode id OK")

# 2. the poller's tick and the episode-end advance let nrk_program in
src = open(os.path.join(REPO, "pi", "daemon.py"), encoding="utf-8").read()
body = src[src.index("def _sonos_poller"):]
assert re.search(r'sonos_kind in \("url", "nrk_program",\s*"spotify_sharelink"\)', body), \
    "the poller's bookmark tick must include nrk_program"
assert re.search(r'sonos_kind in \("url", "nrk_program"\)\s*and ORCH\.sonos_idx is not None'
                 r'\s*and snap\.get\("transport"\) == "STOPPED" and ends_near', body), \
    "the episode-end advance must include nrk_program"
print("2. the poller bookmarks and advances an NRK series OK")

# 3. adopt after a daemon restart: kind nrk_program, the index from the
#    program id inside the service uri, the queue filtered as the play did
assert 'ORCH.sonos_kind = "nrk_program" if _nrk else "url"' in body
assert "if _story or _nrk or str(e[\"url\"])" in body, \
    "the adopted queue must be filtered like _sonos_play_url's"
pat = re.search(r're\.search\(r"(.+?)",\s*\n?\s*urllib', body).group(1).replace("\\\\", "\\")
speaker = ("x-sonos-http:series%3aninas-hemmelige-reise%3a1%3aMSUB19000219"
           ".unknown?sid=277&flags=0&sn=14")
m = re.search(pat, urllib.parse.unquote(speaker))
assert m and m.group(1) == "MSUB19000219", (pat, m)
print("3. a restart re-adopts the series and finds its episode OK")

print("\nall sonos_nrk_bookmark checks passed")
