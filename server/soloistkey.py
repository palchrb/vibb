"""The Soloist API key, set once in the server app and delivered to every
Soloist box (owner 2026-12-08; the AM-188 desired-state pattern).

One 0600 JSON file in the 0700 secrets dir, the Wi-Fi vault's terms
(wifivault.py says why a file and not the database, and why not
encrypted): {"version", "changed_at", "key"?}. Unlike a Wi-Fi password
the key is KEPT: a box linked later gets it too.

- `version`: 16 random hex, new on every set and every removal; "" while
  no key was ever set (then there is nothing to deliver). The wait
  carries it; a box fetches the key when it differs from the one it
  handled, applies it (or the removal) and reports the version back.
- Never in a log, an error text, a report or an answer to the phone app:
  the app sees `set` and `changed_at` only. The one answer that carries
  the key is the box API's GET soloist/key."""

import json
import os
import secrets
import threading
import time

import srvconfig as cfg

FILE = os.path.join(cfg.SECRETS, "soloist.json")
MAX_LEN = 512
_LOCK = threading.Lock()


def shape_ok(key):
    """The box's own rule (POST /soloist/configure): a string of at most
    512 characters, printable, no whitespace; "" = remove."""
    return isinstance(key, str) and len(key) <= MAX_LEN and (
        not key or (key.isprintable() and not any(c.isspace() for c in key)))


def _load():
    try:
        with open(FILE) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(d, dict) or not isinstance(d.get("version"), str):
        return {}
    if "key" in d and not (isinstance(d["key"], str) and d["key"]
                           and shape_ok(d["key"])):
        d.pop("key")
    return d


def _save(d):
    """0600 from creation (no chmod window), then an atomic rename."""
    os.makedirs(cfg.SECRETS, mode=0o700, exist_ok=True)
    tmp = FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(d, f)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.replace(tmp, FILE)


def info():
    """{version, set, changed_at} - never the key."""
    with _LOCK:
        d = _load()
    return {"version": d.get("version", ""), "set": bool(d.get("key")),
            "changed_at": d.get("changed_at")}


def item():
    """The box API's answer: {version, api_key | None}."""
    with _LOCK:
        d = _load()
    return {"version": d.get("version", ""), "api_key": d.get("key")}


def put(key):
    """Set (a key) or remove ("" / None). ValueError: a bad shape (the
    text never holds the key). The same key again, or removing a key
    that is not there, changes nothing (no new version: the boxes would
    restart their engines for nothing). -> info()."""
    key = key or ""
    if not shape_ok(key):
        raise ValueError("bad-key-shape")
    with _LOCK:
        d = _load()
        if (d.get("key") or "") != key:
            d = {"version": secrets.token_hex(8), "changed_at": time.time()}
            if key:
                d["key"] = key
            _save(d)
            cfg.log(f"soloist key {'set' if key else 'removed'} on the "
                    f"server (version {d['version']})")
    return info()
