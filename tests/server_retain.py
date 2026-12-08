#!/usr/bin/env python3
"""Unticked entries keep their offline copies on the box (owner
2026-12-08: "server kan beholde sine kopier" — the box hides the entry,
the download stays until the entry leaves the whole library).

Server side (server/store.py, schema 2 `retained`):
 1. an entry unticked for a box that HAD it comes back in that box's
    library answer as `retain: [target]` (cache != 0 only), and the
    entry is gone from the box's sections;
 2. ticking it again removes it from `retain`;
 3. removing the entry from the shared document removes it everywhere;
 4. an entry another box never had is never in its `retain`, so adding
    something for box B leaves box A's version alone;
 5. the report's `retained` {count, bytes} shows on GET /boxes.
Box side (pi/vibb/serverlink.py + daemon.apply_library):
 6. the link takes `retain` out of the library before the apply path,
    keeps it across restarts, and apply_library's prune keeps those
    targets' cache dirs while linked (source pins: the daemon is not
    importable here).
"""
import hashlib
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server_harness import (  # noqa: E402
    REPO, box, box_id, done, link_box, pwa)

POD = "https://radio.nrk.no/podkast/retain_pod"
SP = "https://open.spotify.com/playlist/RETAIN0"
OFF = "https://example.org/never-offline.rss"


def eid(t):
    return hashlib.sha1(t.encode()).hexdigest()[:8]


A, B = link_box("Stua", "stua.local"), link_box("Hytta", "hytta.local")
lib = {"sections": [{"id": "m", "name": "Musikk", "entries": [
    {"name": "Pod", "target": POD, "cache": 5},
    {"name": "Liste", "target": SP, "cache": 1},
    {"name": "Av", "target": OFF, "cache": 0}]}]}
assert box("POST", "import", {"library": lib}, auth=A)[0] == 200

# 1 -------------------------------------------------------------------------
r = box("GET", "library", auth=A)[2]
assert "retain" not in r["library"], "nothing unticked yet: plain document"
V0 = r["version"]
st, _h, _r = pwa("POST", f"/boxes/{box_id(A)}/ticks",
                 {"add": [], "remove": [eid(POD), eid(OFF)]})
assert st == 200, st
r = box("GET", "library", auth=A)[2]
ids = [e["id"] for s in r["library"]["sections"] for e in s["entries"]]
assert ids == [eid(SP)], ids
assert r["library"]["retain"] == [POD], \
    "the box keeps the podcast's copies; an entry with no offline copies isn't listed"
assert r["version"] != V0

# 2 -------------------------------------------------------------------------
pwa("POST", f"/boxes/{box_id(A)}/ticks", {"add": [eid(POD)], "remove": []})
r = box("GET", "library", auth=A)[2]
assert "retain" not in r["library"], r["library"]
pwa("POST", f"/boxes/{box_id(A)}/ticks", {"add": [], "remove": [eid(POD)]})
assert box("GET", "library", auth=A)[2]["library"]["retain"] == [POD]

# 3 -------------------------------------------------------------------------
doc = pwa("GET", "/library")[2]
doc["sections"][0]["entries"] = [e for e in doc["sections"][0]["entries"]
                                 if e["target"] != POD]
assert pwa("PUT", "/library", doc)[0] == 200
assert "retain" not in box("GET", "library", auth=A)[2]["library"], \
    "gone from the library: nobody keeps it"

# 4 -------------------------------------------------------------------------
VA = box("GET", "library", auth=A)[2]["version"]
doc = pwa("GET", "/library")[2]
doc["sections"][0]["entries"].append(
    {"name": "Ny", "target": "https://radio.nrk.no/podkast/bare_hytta",
     "cache": 3})
assert pwa("PUT", f"/library?box={box_id(B)}", doc)[0] == 200
assert box("GET", "library", auth=A)[2]["version"] == VA, \
    "an entry box A never had is not A's to keep"
assert "retain" not in box("GET", "library", auth=B)[2]["library"]

# 5 -------------------------------------------------------------------------
st, _h, r = box("POST", "state", {"library_version": VA,
                                  "retained": {"count": 1, "bytes": 12345}},
                auth=A)
assert st == 200, (st, r)
row = [b for b in pwa("GET", "/boxes")[2]["boxes"] if b["id"] == box_id(A)][0]
assert row["retained"] == {"count": 1, "bytes": 12345}, row

# 6 -------------------------------------------------------------------------
link_src = open(os.path.join(REPO, "pi", "vibb", "serverlink.py")).read()
i = link_src.index('retain = _clean_retain(lib.pop("retain", None))')
assert i < link_src.index("applied = self.apply(lib)", i), \
    "retain is set before the apply path prunes"
d_src = open(os.path.join(REPO, "pi", "daemon.py")).read()
body = d_src[d_src.index("def apply_library(body):"):]
body = body[:body.index("\ndef ")]
assert body.index("_serverlink.retained()") < body.index("content.prune_cache(keep)")
assert "if _serverlink.linked()" in body, "only a linked box keeps them"

# the module keeps retain across a restart, and counts the bytes
tmp = tempfile.mkdtemp(prefix="vibb-retain-")
os.environ["VIBB_STATE"] = os.path.join(tmp, "state")
os.environ["VIBB_CACHE"] = os.path.join(tmp, "cache")
sys.path.insert(0, os.path.join(REPO, "pi"))
for m in [m for m in sys.modules if m == "vibb" or m.startswith("vibb.")]:
    del sys.modules[m]
from vibb import content, serverlink  # noqa: E402
assert serverlink.retained() == []
serverlink._save_link_state("abcdef0123456789", [POD])
key = content.cache_key_for(POD)
os.makedirs(os.path.join(content.CACHE_DIR, key))
with open(os.path.join(content.CACHE_DIR, key, "ep1.mp3"), "wb") as f:
    f.write(b"x" * 1000)
v, kept = serverlink._load_link_state()
assert v == "abcdef0123456789" and kept == [POD], (v, kept)
serverlink._RETAIN["targets"] = kept
assert serverlink.retained_usage() == {"count": 1, "bytes": 1000}
assert serverlink._clean_retain(["ok", 5, "", None]) == ["ok"]
json.dumps(serverlink.retained())

done("server_retain")
