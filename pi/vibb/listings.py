"""NRK/RSS listings from the vibb server (AM-183, docs/PLAN-server-phase2.md).

A linked box stops listing its NRK/RSS sources itself: the server checks
them for every box and sends the listing files (catalog-<slug>.json,
catalog-series-<slug>.json, <feed key>/feed.json — the files content.py's
sync reads), byte for byte. Two halves live here:

- version_of(files): the listing's version, the same on both sides.
- BoxListings: the link's part on the box. On every `wait` answer it
  fetches the listings that changed (`GET listings/<entry id>`), writes
  them into CACHE_DIR atomically, wakes the sweep for those entries, and
  keeps the marker content._server_listed reads (which files the server
  vouches for, and when the link last confirmed them).

The server never sends a file name the box does not expect: every name is
checked against content.listing_spec of the entry's own target."""

import hashlib
import json
import os
import time

from vibb import content

# A listing larger than this waits for a quiet radio (library.BUSY_CHECK),
# like covers; a small one is fetched at once.
BIG_BYTES = 16 * 1024
# The marker's confirmation is re-written at most this often when nothing
# else changed (the marker lives on the SD card).
STAMP_S = float(os.environ.get("VIBB_LISTING_STAMP_S", "3600"))
MARKER = content.LISTINGS_MARKER


def version_of(files):
    """{name: text} -> 16 hex chars: sha256 over the names and contents in
    name order. The server's `listings` map and the envelope carry it."""
    h = hashlib.sha256()
    for name in sorted(files):
        h.update(name.encode())
        h.update(b"\0")
        h.update(files[name].encode())
        h.update(b"\0")
    return h.hexdigest()[:16]


def map_version(listings):
    """The `listings` map's own version (the wait's `l=`)."""
    return hashlib.sha256(json.dumps(
        listings, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:16]


def _marker_path():
    return os.path.join(content.CACHE_DIR, MARKER)


def load_marker():
    try:
        with open(_marker_path()) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def forget():
    """Unlinked: the box lists its sources itself again, at once."""
    try:
        os.remove(_marker_path())
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _write_atomic(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


class BadListing(ValueError):
    pass


def check_envelope(doc, names):
    """The server's answer for one entry -> (version, {name: text}).
    BadListing when a name is not one the entry's target has, a file is
    not a JSON object, or the version does not match the files."""
    if not isinstance(doc, dict):
        raise BadListing("not an object")
    ver, files = doc.get("version"), doc.get("files")
    if not isinstance(ver, str) or not isinstance(files, dict):
        raise BadListing("no version/files")
    if sorted(files) != sorted(names):
        raise BadListing("unexpected file names")
    for text in files.values():
        if not isinstance(text, str):
            raise BadListing("file not text")
        try:
            obj = json.loads(text)
        except ValueError:
            raise BadListing("file not JSON")
        if not isinstance(obj, dict):
            raise BadListing("file not a JSON object")
    if version_of(files) != ver:
        raise BadListing("version mismatch")
    return ver, files


class BoxListings:
    """The link's listings state. `get(path, headers)` is the link's
    request (-> (status, data); raises on 401/transport like the rest of
    the link); `busy()` is library.BUSY_CHECK; `wake(targets)` wakes the
    sweep for those entries; `library()` the box's library."""

    def __init__(self, get, busy, wake, library):
        self.get, self.busy, self.wake, self.library = get, busy, wake, library
        m = load_marker()
        ents = m.get("entries") if isinstance(m.get("entries"), dict) else {}
        # entry id -> {"v": version, "n": bytes, "files": [names]}
        self.applied = {k: v for k, v in ents.items()
                        if isinstance(v, dict) and isinstance(v.get("v"), str)}
        self.lv = m.get("lv") if isinstance(m.get("lv"), str) else None
        self._stamped = float(m.get("confirmed_at") or 0)
        self._files = sorted(m.get("files") or []) if isinstance(
            m.get("files"), list) else []

    def _wanted(self, listings):
        """{entry id: (target, [names])}: the server's map, filtered to the
        entries this box keeps offline (the ones the sweep lists)."""
        out = {}
        try:
            lib = self.library()
        except Exception:  # noqa: BLE001
            return out
        for s in lib.get("sections", []):
            for e in s.get("entries", []):
                if e.get("id") not in listings or not e.get("cache"):
                    continue
                spec = content.listing_spec(e.get("target"))
                if spec:
                    out[e["id"]] = (e["target"], spec[2])
        return out

    @staticmethod
    def _have(names):
        return all(os.path.isfile(os.path.join(content.CACHE_DIR, n))
                   for n in names)

    def apply(self, listings, lv=None):
        """One `wait` answer's map: fetch what changed, confirm the rest.
        Returns the entry ids written. Transport errors propagate (the
        link backs off); a bad answer for one entry skips that entry."""
        if not isinstance(listings, dict):
            return []
        listings = {k: v for k, v in listings.items()
                    if isinstance(k, str) and isinstance(v, str)}
        wanted = self._wanted(listings)
        written, woke = [], []
        for eid, (target, names) in wanted.items():
            want = listings[eid]
            have = self.applied.get(eid) or {}
            if have.get("v") == want and have.get("files") == names \
                    and self._have(names):
                continue
            size = have.get("n")
            if (size is None or size > BIG_BYTES) and self._busy():
                continue        # a big one waits for a quiet radio
            st, data = self.get(f"listings/{eid}")
            if st == 404:
                continue        # gone since the wait answered
            try:
                ver, files = check_envelope(json.loads(data or b"{}"), names)
            except (ValueError, BadListing) as e:
                print(f"vibbd: server link: listing {eid}: "
                      f"{e.__class__.__name__} ({e})"[:200], flush=True)
                continue
            for name, text in files.items():
                _write_atomic(os.path.join(content.CACHE_DIR, name),
                              text.encode())
            self.applied[eid] = {"v": ver, "n": len(data or b""),
                                 "files": names}
            written.append(eid)
            woke.append(target)
        for eid in [k for k in self.applied if k not in wanted]:
            del self.applied[eid]
        confirmed = sorted(n for eid, (_t, names) in wanted.items()
                           if (self.applied.get(eid) or {}).get("v")
                           == listings[eid]
                           for n in names)
        self.lv = lv if isinstance(lv, str) else map_version(listings)
        self._stamp(confirmed, force=bool(written))
        if woke:
            print(f"vibbd: server link: {len(woke)} listing(s) from the "
                  "server", flush=True)
            self.wake(woke)
        return written

    def _busy(self):
        try:
            return bool(self.busy())
        except Exception:  # noqa: BLE001
            return False

    def _stamp(self, files, force=False):
        now = time.time()
        if not force and files == self._files and \
                0 <= now - self._stamped < STAMP_S:
            return
        d = {"confirmed_at": now, "files": files, "lv": self.lv,
             "entries": self.applied}
        try:
            _write_atomic(_marker_path(), json.dumps(d).encode())
        except OSError:
            return
        self._stamped, self._files = now, files
