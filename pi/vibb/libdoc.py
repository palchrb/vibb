"""The library document: its shape and its rules, nothing else.

Pure (stdlib + storytel's link test), so the vibb server imports it
without the box's players. library.py re-exports every name here; the
box passes its own default for a new entry's offline choice (AM-45:
Spotify warms at once under soloist), the server passes its own."""

import hashlib
import re

from vibb import storytel

ORDERS = ("auto", "newest_first", "oldest_first")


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
            target = str(e.get("target") or "").strip()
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
            eid = str(e.get("id") or hashlib.sha1(target.encode()).hexdigest()[:8])
            if eid in seen:
                raise ValueError(f"duplicate entry id {eid}")
            seen.add(eid)
            sec["entries"].append(
                {"id": eid, "name": ename, "target": target, "order": order,
                 "cache": cache, "resume": resume})
        out["sections"].append(sec)
    return out
