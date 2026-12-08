"""Wi-Fi passwords waiting for a box (AM-188): one 0600 JSON file in the
0700 secrets dir, {delivery id: password}, and nothing else.

Why a file and not the database, and not encrypted:
- vibb.db is the file the PWA routes, the reports and the backup recipe
  all read; a password in a row would also live on in the WAL and in
  SQLite's free pages after the row is deleted. Here a delete is a
  rewrite of a small file (atomic rename) and the password is gone from
  everything the server reads.
- Encryption would need a key, and the only place for it is this same
  disk (the server keeps only the SHA-256 of a box's key, so it cannot
  encrypt to the box). It would add code and no protection.
- secrets/ already holds the Storytel login on the same terms: 0700 dir,
  0600 files written 0600 from creation, never logged.

Every call is made under Store.lock; the file is read and written whole
(a handful of entries at most)."""

import json
import os

import srvconfig as cfg

FILE = os.path.join(cfg.SECRETS, "wifi.json")


def _load():
    try:
        with open(FILE) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in d.items() if isinstance(k, str)
            and isinstance(v, str)} if isinstance(d, dict) else {}


def _save(d):
    """0600 from creation (no chmod window), then an atomic rename; an
    empty vault is no file at all."""
    if not d:
        try:
            os.remove(FILE)
        except FileNotFoundError:
            pass
        return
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


def put(items):
    """{id: password} added (open networks have no entry)."""
    d = _load()
    d.update(items)
    _save(d)


def get(wid):
    return _load().get(wid)


def drop(ids):
    d = _load()
    if any(i in d for i in ids):
        _save({k: v for k, v in d.items() if k not in set(ids)})


def keep_only(ids):
    """Drop every password whose delivery is not waiting any more (a
    crash between the row and the file leaves one behind)."""
    d = _load()
    keep = {k: v for k, v in d.items() if k in set(ids)}
    if keep != d:
        _save(keep)
