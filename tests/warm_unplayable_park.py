#!/usr/bin/env python3
"""AM-172: a Spotify list that never arrives is not asked for at every round.

One tile on the Zero was an audiobook the account has no access to: the
warm pass answered `no track`, later `partial (0 warmed)`, the sweep said
"stays due" — and every round restarted the Spotify engine twice and
waited 15 s for it (2026-12-04 21:08 and 21:23).

1. the same failing result three rounds in a row parks the list; the
   journal says so once per strike past the limit.
2. a parked list is skipped by the sweep's due check — no pass at all.
3. after the park time: one try; failing again parks it again.
4. `done` forgets the strikes.
5. a pass playback aborted, or the item budget cut short, is not a strike;
   a DIFFERENT failing result starts the count over.
6. removing the entry (or its cache setting) forgets it — turning the
   cache back on asks at once.
"""
import json
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = tempfile.mkdtemp()
os.environ["VIBB_RUN"] = tempfile.mkdtemp()
os.environ["VIBB_STATE"] = STATE
os.environ["VIBB_CACHE"] = tempfile.mkdtemp()
os.environ["VIBB_LIBRARY"] = os.path.join(STATE, "lib.json")
os.environ["VIBB_GO_UNIT"] = "vibb-soloistd"
os.environ["VIBB_WARM_POLL_S"] = "0.02"
sys.path.insert(0, os.path.join(REPO, "pi"))

from vibb import library as lib  # noqa: E402

URI, OTHER = "spotify:show:nope", "spotify:playlist:fine"
LOGS, POSTS = [], []
RESULT = {URI: "no track", OTHER: "done"}
ABORT = [False]
lib.log = LOGS.append
lib.BUSY_CHECK = lambda: False
lib.WARM_START = None


def fake_go(path, timeout=5, body=None):
    POSTS.append((path, (body or {}).get("uri")))
    return json.dumps({"queued": True}).encode()


lib.spotify.go = fake_go
lib._warm_health = lambda: {"warming": None,
                            "warm_done": {u: ("aborted" if ABORT[0] else r)
                                          for u, r in RESULT.items()}}


def round_(uri=URI, name="Vitser"):
    del LOGS[:]
    return lib._warm_entries([(uri, name, "https://open.spotify.com/x")])


# 1. three rounds of `no track`
assert lib.WARM_STRIKES == 3
lib._radio.wait_paging_clear = lambda *a, **k: None
round_(); round_()
assert not lib._warm_parked(URI), "two rounds are not three"
assert not any("parked" in m for m in LOGS)
round_()
assert lib._warm_parked(URI)
assert sum("'no track' 3 rounds in a row — parked" in m for m in LOGS) == 1, LOGS
print("1. the same failing result three rounds in a row parks the list OK")

# 2. the sweep's due check skips it
src = open(lib.__file__, encoding="utf-8").read()
assert "if not uri or _warm_parked(uri) or not _precache_due(uri):" in src, \
    "the sweep must not even queue a parked list"
print("2. a parked list is not queued by the sweep OK")

# 3. the park time passes: one try, parked again on failure
d = lib._strikes()
d[URI]["at"] -= lib.WARM_PARK_S + 5
lib._strikes_save(d)
assert not lib._warm_parked(URI), "due for its one try"
round_()
assert lib._warm_parked(URI) and lib._strikes()[URI]["n"] == 4
print("3. after the park: one try, and parked again when it fails OK")

# 4. done forgets
RESULT[URI] = "done"
round_()
assert URI not in lib._strikes() and not lib._warm_parked(URI)
print("4. a pass that ends done forgets the strikes OK")

# 5. what is not a strike
RESULT[URI] = "no track"
round_(); round_()
ABORT[0] = True
round_()
ABORT[0] = False
assert lib._strikes()[URI]["n"] == 2, "an aborted pass says nothing about the list"
RESULT[URI] = "budget"
round_()
assert lib._strikes()[URI]["n"] == 2, "the item budget is progress, not failure"
RESULT[URI] = "partial"
round_()
assert lib._strikes()[URI] == {**lib._strikes()[URI], "n": 1, "what": "partial"}, \
    "another kind of failure starts over"
round_(OTHER, "Fine")
assert OTHER not in lib._strikes()
print("5. aborted and budget are no strikes; a different failure starts over OK")

# 6. the entry (or its cache) is removed: forgotten
round_(); round_()
assert lib._warm_parked(URI)
lib._precache_prune({OTHER})
assert URI not in lib._strikes() and not lib._warm_parked(URI)
print("6. cache off (or the tile removed) forgets it: on again asks at once OK")

print("\nall warm_unplayable_park checks passed")
