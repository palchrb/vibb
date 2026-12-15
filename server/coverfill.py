"""Covers the server fetches itself (owner 2026-12-15).

Until now the server got an entry's picture two ways: a box's report
(only a cover the box has as a FILE: a synced show, a downloaded book)
and the lookup when the entry was added in the server app (Spotify
only: NRK and RSS looked for a file the server never writes). So an NRK
or RSS entry no box keeps offline had no picture on the server, and an
entry a box brought along had one only if that box could send it.

Now content.lookup downloads the NRK show's and the feed's channel
picture as it already did Spotify's, and this thread fills in every
entry that has no cover: one at a time, SPACING_S apart, a failure
retried after RETRY_S. A box's cover still wins (store.set_lookup_cover
never overwrites one). Storytel covers come from the boxes (they need a
login), local folders are the box's own.
"""

import os
import threading
import time

import srvconfig as cfg
import covers
from vibb import content

ENABLED = os.environ.get("VIBB_COVERFILL", "1") not in ("0", "off", "no")
KINDS = ("spotify", "nrk", "feed")
RETRY_S = 24 * 3600
SPACING_S = 2.0
IDLE_S = 3600.0


def fetch_cover(target):
    """content.lookup(target) and its picture as a stored cover.
    -> (lookup's answer, sha or None). Raises what lookup raises."""
    found = content.lookup(target)
    img = found.get("image")
    real = os.path.realpath(img) if isinstance(img, str) else ""
    if not real.startswith(os.path.realpath(cfg.CACHE) + os.sep):
        return found, None
    try:
        with open(real, "rb") as f:
            thumb = covers.thumbnail(f.read())
    except OSError:
        return found, None
    return found, (covers.store(thumb) if thumb else None)


class CoverFill:
    def __init__(self, store, fetch=None, sleep=None):
        self.store = store
        self.fetch = fetch or fetch_cover
        self.failed = {}            # entry id -> (target, when it failed)
        self._stop = threading.Event()
        self._sleep = sleep or self._stop.wait
        self._thread = None

    def wanted(self):
        """{entry id: target} for entries with no cover a fetch can find."""
        have = self.store.entry_covers()
        out = {}
        for s in self.store.doc()["sections"]:
            for e in s["entries"]:
                if e["id"] not in have \
                        and content.lookup_kind(e["target"]) in KINDS:
                    out[e["id"]] = e["target"]
        return out

    def run_once(self, now=None):
        """One pass. -> how many covers were added."""
        now = time.time() if now is None else now
        added = 0
        for eid, target in self.wanted().items():
            if self._stop.is_set():
                break
            seen = self.failed.get(eid)
            if seen and seen[0] == target and now - seen[1] < RETRY_S:
                continue
            try:
                _found, sha = self.fetch(target)
            except Exception as e:  # noqa: BLE001 — retried tomorrow
                cfg.log(f"covers: {eid}: no cover ({type(e).__name__})")
                sha = None
            if sha:
                self.store.set_lookup_cover(eid, sha)
                self.failed.pop(eid, None)
                added += 1
                cfg.log(f"covers: {eid}: fetched")
            else:
                self.failed[eid] = (target, now)
            self._sleep(SPACING_S)
        if added:
            self.store.bump()          # the boxes' and the app's views
        return added

    # --- the thread -------------------------------------------------------------
    def start(self):
        if not ENABLED:
            cfg.log("covers: off (VIBB_COVERFILL=0) — boxes' covers only")
            return
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="coverfill")
        self._thread.start()

    def stop(self):
        self._stop.set()
        self.store.bump()

    def _run(self):
        while not self._stop.is_set():
            gen = self.store.gen
            try:
                self.run_once()
            except Exception as e:  # noqa: BLE001 — never let it die
                cfg.log(f"covers: pass failed ({type(e).__name__})")
            # an entry added or a library change wakes us; else hourly,
            # which is also when yesterday's failures come due
            self.store.wait_gen(gen, IDLE_S)
