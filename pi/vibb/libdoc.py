"""The library document: its shape and its rules, nothing else.

Pure (stdlib + storytel's link test), so the vibb server imports it
without the box's players. library.py re-exports every name here; the
box passes its own default for a new entry's offline choice (AM-45:
Spotify warms at once under soloist), the server passes its own."""

import hashlib
import re
import urllib.parse

from vibb import storytel

ORDERS = ("auto", "newest_first", "oldest_first")
# A Storytel series entry's books: "shelf" (the default, never stored) =
# the hearted books on the account's bookshelf; "series" = every released
# subscription audiobook of the series, from Storytel's catalog.
STORYTEL_BOOKS = ("shelf", "series")


def _no_cache(target):
    return 0


def state_key(target):
    """The resume-bookmark key for a target (same rule as player.py):
    the podcast slug for NRK links, else a hash of the target."""
    m = re.match(r"https?://radio\.nrk\.no/podkast/([a-z0-9_-]+)", target, re.I)
    if m:
        return m.group(1)
    return hashlib.sha1(target.encode()).hexdigest()[:12]


# --- library (parent-curated named links) --------------------------------------

def canonical_target(target):
    """One spelling per thing, so two boxes that pasted the same playlist
    are one entry on the vibb server (ids default to a hash of the
    target). Field 2026-12-15: Spotify's share links carry a fresh
    ?si=&utm_source=&pi= every time, and a phone wrote "Https://" for an
    NRK podcast — the same content became two entries, each on one box.

    Only Spotify and NRK are rewritten. Everything the box keys on them is
    already spelling-proof: Spotify bookmarks and warm state go by the
    spotify: URI, NRK caches and bookmarks by the slug. A plain feed's
    cache folder and bookmark are a hash of its exact address, so a feed
    is left exactly as typed (a rewrite would orphan its downloads)."""
    t = str(target or "").strip()
    try:
        u = urllib.parse.urlsplit(t)
        host = (u.hostname or "").lower()
    except ValueError:
        return t
    if u.scheme.lower() not in ("http", "https") or not host:
        return t
    if host == "open.spotify.com":
        # nothing in a Spotify link's query or fragment names the content;
        # /intl-no/ is a locale prefix the web player adds
        path = re.sub(r"^/intl-[a-z]{2}(?:-[a-z]{2})?(?=/)", "", u.path,
                      flags=re.I)
        return urllib.parse.urlunsplit(("https", host, path, "", ""))
    if host == "radio.nrk.no":
        path = u.path.rstrip("/") or "/"
        return urllib.parse.urlunsplit(("https", host, path, "", ""))
    return t


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "x"


def normalize_library(obj, default_cache=None):
    """Validate and normalize a library document; raises ValueError.
    Fills in missing ids (stable: sha1 of target) so clients can reference
    entries without carrying URLs around."""
    if not isinstance(obj, dict) or not isinstance(obj.get("sections"), list):
        raise ValueError("library must be an object with a 'sections' list")
    out = {"version": 1, "sections": []}
    seen = set()
    for s in obj["sections"]:
        if not isinstance(s, dict):
            raise ValueError("section must be an object")
        name = str(s.get("name") or "").strip()
        if not name:
            raise ValueError("section needs a name")
        sec = {"id": str(s.get("id") or _slug(name)), "name": name, "entries": []}
        image = s.get("image")  # optional section logo (uploaded via PWA)
        if image:
            if not isinstance(image, str) or len(image) > 500:
                raise ValueError("section image must be a short string")
            sec["image"] = image
        user = s.get("spotify_user")  # section follows a Spotify profile:
        if user:                      # its entries are sweeper-managed
            if not isinstance(user, str) or not 0 < len(user.strip()) <= 100:
                raise ValueError("spotify_user must be a short string")
            sec["spotify_user"] = user.strip()
        for e in s.get("entries") or []:
            if not isinstance(e, dict):
                raise ValueError("entry must be an object")
            target = canonical_target(e.get("target"))
            ename = str(e.get("name") or "").strip()
            if not target or not ename:
                raise ValueError("entry needs a name and a target")
            order = e.get("order") or "auto"
            if order not in ORDERS:
                raise ValueError(f"order must be one of {ORDERS}")
            cache = e.get("cache", (default_cache or _no_cache)(e.get("target") or ""))
            # -1 = keep all episodes offline; 0 = none; 1..100 = newest N
            if not isinstance(cache, int) or not (cache == -1 or 0 <= cache <= 100):
                raise ValueError("cache must be -1 (all) or 0-100 (episodes "
                                 "to keep offline)")
            if cache == 0 and storytel.is_storytel(target):
                cache = -1   # storytel is download-only: cache 0 would be an
                #              entry that plays nothing. 'in the library' means
                #              'downloaded'. The PWA still picks all vs first-N.
            resume = e.get("resume", True)  # False = always play from the start
            if not isinstance(resume, bool):
                raise ValueError("resume must be true or false")
            books = e.get("storytel")
            if books is None:
                books = "shelf"
            if books not in STORYTEL_BOOKS:
                raise ValueError(f"storytel must be one of {STORYTEL_BOOKS}")
            if books == "series" and not target.startswith("storytel:series:"):
                raise ValueError('storytel "series" is only for a Storytel '
                                 "series")
            eid = str(e.get("id") or hashlib.sha1(target.encode()).hexdigest()[:8])
            if eid in seen:
                raise ValueError(f"duplicate entry id {eid}")
            seen.add(eid)
            entry = {"id": eid, "name": ename, "target": target,
                     "order": order, "cache": cache, "resume": resume}
            if books == "series":
                # stored only when set: every other document (and its
                # version hash on the vibb server) stays byte-identical
                entry["storytel"] = "series"
            sec["entries"].append(entry)
        out["sections"].append(sec)
    return out
