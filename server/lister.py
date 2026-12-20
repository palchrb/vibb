"""NRK/RSS listings, made on the server for every box (AM-183, phase 2).

docs/PLAN-server-phase2.md is the contract. Every NRK podcast/series and
RSS entry that at least one box has ticked is listed here with the box's
own code (vibb.content: `_catalog(..., refresh=True)` for NRK,
`_parse_feed` + `write_feed_listing` for RSS), into /data/cache — the very
files the box's sweep reads (catalog-<slug>.json,
catalog-series-<slug>.json, <feed key>/feed.json). Boxes fetch them over
the link instead of asking NRK or the feed themselves.

Listing only: nothing here downloads audio or images or runs a process
(tests/server_listings.py pins it).

Cadence: every VIBB_LIST_HOURS (6) per entry; at once for an entry that
is new to the lister (added, or ticked for the first box); once a day for
a quiet entry (its listing unchanged for QUIET_DAYS, 30 — vibb-launcher's
rule). A failed check keeps the last good files and retries after 15 min,
30 min, 1 h, ... up to the entry's cadence. A listing is offered to boxes
(the `wait` map) while its last good check is younger than twice its
cadence; older, the boxes list that source themselves.

State: the files in /data/cache, plus /data/listings.json (per entry:
version, checked/changed/tried times, failures). The served snapshot is
held in memory, so a box never sees a file half-way through a check.

"Nytt" (news.py): a changed listing's episodes above the newest one the
previous listing had are new - written to the store as feed rows. Not on
an entry's first listing (that is the entry, not news), and not when the
two listings share no episode at all (a feed that re-addressed every
item: a relisting, not ten new episodes)."""

import json
import os
import threading
import time

import srvconfig as cfg
from vibb import content
from vibb.listings import version_of

LIST_S = float(os.environ.get("VIBB_LIST_HOURS", "6")) * 3600
QUIET_S = float(os.environ.get("VIBB_LIST_QUIET_DAYS", "30")) * 86400
QUIET_EVERY_S = 86400.0
RETRY_S = 900.0
STATE_FILE = os.path.join(cfg.DATA, "listings.json")
ENABLED = os.environ.get("VIBB_LISTER", "1") not in ("0", "off", "no")


def _read(name):
    try:
        with open(os.path.join(content.CACHE_DIR, name), "rb") as f:
            return f.read()
    except OSError:
        return None


def _write(name, data):
    path = os.path.join(content.CACHE_DIR, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "wb") as f:
        f.write(data)
    os.replace(path + ".tmp", path)


NEWS_PER_CHECK = 10


def listing_items(files):
    """[(id, title)] newest first of a listing {name: text}, ids as the
    box names them (vibb.library's `newest`): an NRK catalog's episode
    ids, a feed's sha1-of-enclosure ids. [] for one that does not read."""
    for name, text in sorted(files.items()):
        try:
            d = json.loads(text)
            if name.endswith("feed.json"):
                return [(content._feed_episode_id(it[0]),
                         it[1] if len(it) > 1 else None)
                        for it in d["items"]]
            return [(str(ep["id"]), ep.get("title"))
                    for ep in reversed(d["episodes"])]
        except (ValueError, KeyError, TypeError, IndexError):
            continue
    return []


def new_items(old, new):
    """The items of `new` above the newest one `old` had (both newest
    first), at most NEWS_PER_CHECK; none when they share nothing."""
    known = {i for i, _t in old}
    out = []
    for i, t in new:
        if i in known:
            return out[:NEWS_PER_CHECK]
        out.append((i, t))
    return []


def _same_catalog(a, b):
    """Two catalog files with the same image and episodes (fetched_at
    aside): a check that found nothing new."""
    try:
        da, db = json.loads(a), json.loads(b)
    except (TypeError, ValueError):
        return False
    return (da.get("image"), da.get("episodes")) == \
        (db.get("image"), db.get("episodes"))


class Lister:
    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()
        self.state = {}      # entry id -> dict (see _save)
        self.snap = {}       # entry id -> (version, {name: text})
        self._items = {}     # entry id -> (version, listing_items)
        self._thread = None
        self._stop = threading.Event()
        self._load()

    # --- state ----------------------------------------------------------------
    def _load(self):
        try:
            with open(STATE_FILE) as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        for eid, st in (d.items() if isinstance(d, dict) else ()):
            if not isinstance(st, dict) or not isinstance(
                    st.get("names"), list):
                continue
            files = {}
            for n in st["names"]:
                raw = _read(n)
                if raw is None:
                    break
                files[n] = raw.decode("utf-8", "replace")
            else:
                if files:
                    self.snap[eid] = (version_of(files), files)
            self.state[eid] = st

    def _save(self):
        try:
            with open(STATE_FILE + ".tmp", "w") as f:
                json.dump(self.state, f)
            os.replace(STATE_FILE + ".tmp", STATE_FILE)
        except OSError as e:
            cfg.log(f"listings: state not saved ({type(e).__name__})")

    # --- what is wanted -------------------------------------------------------
    def wanted(self):
        """{entry id: target} for every listable entry some box has."""
        ticked = set()
        for ids in self.store.all_ticks().values():
            ticked.update(ids)
        out = {}
        for s in self.store.doc()["sections"]:
            for e in s["entries"]:
                if e["id"] in ticked and content.listing_spec(e["target"]):
                    out[e["id"]] = e["target"]
        return out

    @staticmethod
    def cadence(st, now=None):
        now = time.time() if now is None else now
        quiet = now - (st.get("changed_at") or now) >= QUIET_S
        return QUIET_EVERY_S if quiet else LIST_S

    def offered(self, st, now=None):
        """A listing goes to boxes while its last good check is younger
        than twice its cadence."""
        now = time.time() if now is None else now
        at = st.get("checked_at")
        return bool(at) and now - at < 2 * self.cadence(st, now)

    def box_map(self, ticks):
        """The `wait` map for a box ticked for `ticks`: {entry id:
        version} of the listings on offer."""
        now = time.time()
        with self.lock:
            return {eid: self.snap[eid][0] for eid in sorted(ticks)
                    if eid in self.snap and eid in self.state
                    and self.offered(self.state[eid], now)}

    def envelope(self, eid):
        """(version, {name: text}) of an entry's listing, or None."""
        with self.lock:
            return self.snap.get(eid)

    def items(self, eid):
        """[(id, title)] newest first of the listing on offer, or None;
        parsed once per version (news.py asks on every GET /news)."""
        with self.lock:
            snap = self.snap.get(eid)
            hit = self._items.get(eid)
        if not snap:
            return None
        if hit and hit[0] == snap[0]:
            return hit[1]
        rows = listing_items(snap[1])
        with self.lock:
            self._items[eid] = (snap[0], rows)
        return rows

    # --- checking -------------------------------------------------------------
    def check(self, eid, target):
        """List one entry now. -> True when its listing changed."""
        spec = content.listing_spec(target)
        if not spec:
            return False
        kind, arg, names = spec
        now = time.time()
        with self.lock:
            st = dict(self.state.get(eid) or {})
        old = {n: _read(n) for n in names}
        st.update(target=target, names=names, tried_at=now)
        try:
            if kind == "feed":
                chan_img, items = content._parse_feed(content._get(arg))
                if not items:
                    raise ValueError("feed has no episodes")
                content.write_feed_listing(content.feed_key(arg), chan_img,
                                           items)
            else:
                if not content._catalog(arg, kind, refresh=True):
                    raise ValueError("catalog has no episodes")
                n = names[0]
                if old[n] is not None and _same_catalog(old[n], _read(n)):
                    _write(n, old[n])     # nothing new: the old bytes stay
            new = {n: _read(n) for n in names}
            if any(v is None for v in new.values()):
                raise OSError("listing file missing after the check")
        except Exception as e:  # noqa: BLE001 — keep the last good listing
            st["fails"] = st.get("fails", 0) + 1
            delay = min(self.cadence(st, now),
                        RETRY_S * 2 ** (st["fails"] - 1))
            st["next_at"] = now + delay
            # only the kind of failure: an address can carry a token
            cfg.log(f"listings: {eid}: check failed ({type(e).__name__}), "
                    f"retry in {delay / 60:.0f} min")
            with self.lock:
                self.state[eid] = st
                self._save()
            return False
        files = {n: new[n].decode("utf-8", "replace") for n in names}
        version = version_of(files)
        with self.lock:
            prev = self.snap.get(eid)
            changed = prev is None or prev[0] != version
            if changed or not st.get("changed_at"):
                st["changed_at"] = now
            st.update(checked_at=now, fails=0)
            st["next_at"] = now + self.cadence(st, now)
            self.state[eid] = st
            self.snap[eid] = (version, files)
            self._save()
        if changed:
            cfg.log(f"listings: {eid}: new listing {version}")
            if prev is not None:
                fresh = new_items(listing_items(prev[1]),
                                  listing_items(files))
                if fresh:
                    self.store.news_listed(eid, fresh)
        return changed

    def forget(self, eids):
        """Entries no box has any more: their state and files go."""
        with self.lock:
            for eid in eids:
                st = self.state.pop(eid, None) or {}
                self.snap.pop(eid, None)
                self._items.pop(eid, None)
                for n in st.get("names") or []:
                    try:
                        os.remove(os.path.join(content.CACHE_DIR, n))
                    except OSError:
                        pass
                    d = os.path.dirname(n)
                    if d:
                        try:
                            os.rmdir(os.path.join(content.CACHE_DIR, d))
                        except OSError:
                            pass   # not empty (a lookup's cover) or gone
            self._save()

    def run_once(self, now=None):
        """Check what is due. -> seconds until the next one is due (None:
        nothing wanted)."""
        wanted = self.wanted()
        with self.lock:
            gone = [eid for eid in self.state if eid not in wanted]
        if gone:
            self.forget(gone)
        changed = False
        for eid, target in wanted.items():
            if self._stop.is_set():
                break
            with self.lock:
                st = self.state.get(eid) or {}
            now = time.time()
            if st.get("target") == target and st.get("next_at", 0) > now:
                continue
            changed |= self.check(eid, target)
        if changed:
            self.store.bump()          # the boxes' waits answer
        with self.lock:
            nexts = [self.state[e].get("next_at", 0) for e in wanted
                     if e in self.state]
        if not nexts:
            return None
        return max(1.0, min(nexts) - time.time())

    # --- the thread -------------------------------------------------------------
    def start(self):
        if not ENABLED:
            cfg.log("listings: off (VIBB_LISTER=0) — boxes list themselves")
            return
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="lister")
        self._thread.start()

    def stop(self):
        self._stop.set()
        self.store.bump()

    def _run(self):
        while not self._stop.is_set():
            gen = self.store.gen
            try:
                left = self.run_once()
            except Exception as e:  # noqa: BLE001 — never let it die
                cfg.log(f"listings: pass failed ({type(e).__name__})")
                left = RETRY_S
            # a library or ticks change wakes us (an entry added/ticked)
            self.store.wait_gen(gen, min(left or 3600.0, 3600.0))
