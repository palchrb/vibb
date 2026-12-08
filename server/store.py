"""The server's state: one SQLite file (WAL), schema-versioned.

Tables
  meta          key/value: the schema version, the shared library document
                (normalize_library form, JSON), follow-sections waiting
                for their first fill
  boxes         linked boxes: name, host, SHA-256 of the key (never the
                key), imported flag, last request, last state report
  ticks         (box, entry id): which entries each box has
  entry_covers  entry id -> cover sha256, source 'box' (a box's report,
                wins) or 'lookup' (fetched when the link was added)
  pairs         pairing requests: name, host, sha256(S), state, wrong
                proofs; rows stay a day so the hourly start limit counts
  wifi          Wi-Fi networks waiting for a box (AM-188): name, hidden,
                open, state 'pending' | 'failed'. The password is NOT
                here: wifivault.py (secrets/wifi.json, 0600) until the
                box confirms, then gone

One connection, one lock: every read and write goes through Store.lock
(an RLock), so a load->mutate->save never interleaves with another. No
network I/O ever happens under it. Every change that can change a box's
library bumps `gen` and wakes every long-poll (Store.cond)."""

import contextlib
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import time

import srvconfig as cfg
import covers
import wifivault
from vibb import libdoc
from vibb.spotify import is_spotify

SCHEMA = 3
_MIGRATIONS = {
    1: [
        "CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)",
        """CREATE TABLE boxes (
             id TEXT PRIMARY KEY, name TEXT NOT NULL, host TEXT NOT NULL,
             key_hash TEXT NOT NULL, created_at REAL NOT NULL,
             imported INTEGER NOT NULL DEFAULT 0, last_seen REAL,
             report TEXT, report_at REAL)""",
        """CREATE TABLE ticks (
             box_id TEXT NOT NULL, entry_id TEXT NOT NULL,
             PRIMARY KEY (box_id, entry_id))""",
        """CREATE TABLE entry_covers (
             entry_id TEXT PRIMARY KEY, sha TEXT NOT NULL,
             source TEXT NOT NULL)""",
        """CREATE TABLE pairs (
             id TEXT PRIMARY KEY, name TEXT NOT NULL, host TEXT NOT NULL,
             h TEXT NOT NULL, asked_at REAL NOT NULL,
             expires_at REAL NOT NULL, state TEXT NOT NULL,
             wrong INTEGER NOT NULL DEFAULT 0)""",
    ],
    # 2: entries a box HAD and was unticked from: the box keeps their
    # offline copies (owner 2026-12-08) until the entry leaves the shared
    # document, or the box is ticked for it again.
    2: [
        """CREATE TABLE retained (
             box_id TEXT NOT NULL, entry_id TEXT NOT NULL,
             PRIMARY KEY (box_id, entry_id))""",
    ],
    # 3: Wi-Fi networks added in the server app for a box that may be off
    # (AM-188), one row per box. The password lives in wifivault.
    3: [
        """CREATE TABLE wifi (
             id TEXT PRIMARY KEY, box_id TEXT NOT NULL, ssid TEXT NOT NULL,
             hidden INTEGER NOT NULL, open INTEGER NOT NULL,
             state TEXT NOT NULL, added_at REAL NOT NULL)""",
    ],
}

# What a state report may carry; anything else is dropped on arrival.
REPORT_KEYS = ("library_version", "status", "covers", "media", "disk",
               "battery", "sw", "engine", "storytel", "soloist", "host",
               "name", "retained", "wifi")
WIFI_PENDING_MAX = 20      # waiting networks per box

EMPTY_DOC = {"version": 1, "sections": []}


class Conflict(Exception):
    pass


class RateLimited(Exception):
    pass


def ssid_ok(ssid):
    """1-32 bytes of UTF-8 (the 802.11 limit), no control characters."""
    return (isinstance(ssid, str) and 1 <= len(ssid.encode()) <= 32
            and ssid.isprintable())


def wifi_report(raw):
    """A report's `wifi` as kept: {saved: [names], current: name|None}
    (names only - a box never sends a password), else None."""
    if not isinstance(raw, dict):
        return None
    saved = raw.get("saved") if isinstance(raw.get("saved"), list) else []
    cur = raw.get("current")
    return {"saved": sorted({n for n in saved if ssid_ok(n)})[:50],
            "current": cur if ssid_ok(cur) else None}


def default_cache(target):
    """A new entry's offline choice on the server: Spotify warms at once
    (VIBB_SPOTIFY_DEFAULT_CACHE, default 1), the rest is opt-in."""
    return cfg.SPOTIFY_DEFAULT_CACHE if is_spotify(target) else 0


def normalize(doc):
    """libdoc's rules with the server's default, and one more: a section
    picture on the server is 'cover:<sha256>' or nothing (a box path such
    as /var/lib/vibb/art/... means nothing to another box)."""
    lib = libdoc.normalize_library(doc, default_cache)
    for s in lib["sections"]:
        if s.get("image") and not covers.ref_sha(s["image"]):
            s.pop("image")
    return lib


def canonical(doc):
    return json.dumps(doc, sort_keys=True, separators=(",", ":"))


def version_of(doc):
    return hashlib.sha256(canonical(doc).encode()).hexdigest()[:16]


def entry_ids(doc):
    return {e["id"] for s in doc["sections"] for e in s["entries"]}


def target_id(target):
    """An entry's id for a target: the same rule as libdoc."""
    return hashlib.sha1(target.encode()).hexdigest()[:8]


def key_hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


def norm_secret(s):
    """The pairing secret as hashed: separators out, upper case."""
    return "".join(c for c in str(s or "") if c not in " -").upper()


def secret_hash(s):
    return hashlib.sha256(norm_secret(s).encode()).hexdigest()


class Store:
    def __init__(self, path=None):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path or cfg.DB_FILE,
                                  check_same_thread=False,
                                  isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self._migrate()
        self.cond = threading.Condition()
        self.gen = 0
        self._held = {}     # box id -> long-polls being held right now
        with self.lock:     # AM-188: no password outlives its delivery
            wifivault.keep_only(self._wifi_pending_all())

    # --- plumbing ---------------------------------------------------------
    @contextlib.contextmanager
    def tx(self):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.db
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            self.db.execute("COMMIT")

    def _q(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def _migrate(self):
        with self.lock:
            have = self.db.execute(
                "SELECT name FROM sqlite_master WHERE name='meta'").fetchone()
            v = 0
            if have:
                row = self.db.execute(
                    "SELECT v FROM meta WHERE k='schema'").fetchone()
                v = int(row["v"]) if row else 0
            if v > SCHEMA:
                raise RuntimeError(f"vibb.db schema {v} is newer than this "
                                   f"server ({SCHEMA})")
            for n in range(v + 1, SCHEMA + 1):
                with self.tx() as db:
                    for sql in _MIGRATIONS[n]:
                        db.execute(sql)
                    db.execute("INSERT OR REPLACE INTO meta VALUES "
                               "('schema', ?)", (str(n),))

    def _meta(self, k, default=None):
        row = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return json.loads(row["v"]) if row else default

    def _set_meta(self, k, v):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)",
                        (k, json.dumps(v, ensure_ascii=False)))

    def bump(self):
        """Something a box's library depends on changed: wake the waits."""
        with self.cond:
            self.gen += 1
            self.cond.notify_all()

    def wait_gen(self, gen, timeout):
        with self.cond:
            if self.gen == gen and timeout > 0:
                self.cond.wait(timeout)

    # --- the shared document ------------------------------------------------
    def doc(self):
        """The shared document (a fresh copy, the caller may mutate it)."""
        with self.lock:
            return self._meta("library", None) or json.loads(
                json.dumps(EMPTY_DOC))

    def _save_doc(self, doc):
        self._set_meta("library", doc)

    def _ticks(self, box_id):
        return {r["entry_id"] for r in self.db.execute(
            "SELECT entry_id FROM ticks WHERE box_id=?", (box_id,))}

    def _tick(self, box_id, ids):
        self.db.executemany("INSERT OR IGNORE INTO ticks VALUES (?, ?)",
                            [(box_id, i) for i in ids])
        self.db.executemany("DELETE FROM retained WHERE box_id=? AND "
                            "entry_id=?", [(box_id, i) for i in ids])

    def _drop_ticks(self, ids):
        """Entries gone from the shared document: off every box, and no
        box keeps their copies any more."""
        self.db.executemany("DELETE FROM ticks WHERE entry_id=?",
                            [(i,) for i in ids])
        self.db.executemany("DELETE FROM retained WHERE entry_id=?",
                            [(i,) for i in ids])

    def _retained(self, box_id):
        return {r["entry_id"] for r in self.db.execute(
            "SELECT entry_id FROM retained WHERE box_id=?", (box_id,))}

    def all_ticks(self):
        """{box id: [entry ids]} for every linked box."""
        with self.lock:
            out = {r["id"]: [] for r in self.db.execute(
                "SELECT id FROM boxes ORDER BY created_at")}
            for r in self.db.execute(
                    "SELECT box_id, entry_id FROM ticks ORDER BY entry_id"):
                if r["box_id"] in out:
                    out[r["box_id"]].append(r["entry_id"])
            return out

    def box_doc(self, box_id):
        """The shared document filtered to this box's ticks, sections left
        empty dropped. -> (version, doc)."""
        with self.lock:
            doc, ticks = self.doc(), self._ticks(box_id)
            kept = self._retained(box_id) - ticks
        out = {"version": doc.get("version", 1), "sections": []}
        retain = []
        for s in doc["sections"]:
            es = [e for e in s["entries"] if e["id"] in ticks]
            if es:
                out["sections"].append(dict(s, entries=es))
            retain += [e["target"] for e in s["entries"]
                       if e["id"] in kept and e.get("cache")]
        if retain:
            # targets whose offline copies the box keeps although it no
            # longer shows them (unticked); absent when none, so a box
            # that never had one keeps the plain document's version
            out["retain"] = sorted(retain)
        return version_of(out), out

    def pwa_doc(self):
        """The shared document for the PWA: entries carry their cover as
        'cover:<sha>' (image_v 1: the address never changes), sections'
        pictures as they are."""
        with self.lock:
            doc = self.doc()
            cmap = {r["entry_id"]: r["sha"] for r in self.db.execute(
                "SELECT entry_id, sha FROM entry_covers")}
        for s in doc["sections"]:
            if covers.ref_sha(s.get("image")):
                s["image_v"] = 1
            for e in s["entries"]:
                sha = cmap.get(e["id"])
                if sha and covers.have(sha):
                    e["image"], e["image_v"] = "cover:" + sha, 1
                else:
                    e["image"] = None
        return doc

    @staticmethod
    def _follows(doc):
        return {s["id"]: s["spotify_user"] for s in doc["sections"]
                if s.get("spotify_user")}

    def put_library(self, raw, box_id=None):
        """The PWA's PUT /library. ValueError: invalid; KeyError: no such
        box. Entries no longer in the document leave every box's ticks;
        entries new to it are ticked for `box_id`. -> (doc, follows
        changed)."""
        lib = normalize(raw)
        with self.tx() as db:
            if box_id is not None and not db.execute(
                    "SELECT 1 FROM boxes WHERE id=?", (box_id,)).fetchone():
                raise KeyError(box_id)
            old = self.doc()
            old_ids, new_ids = entry_ids(old), entry_ids(lib)
            self._drop_ticks(old_ids - new_ids)
            if box_id is not None:
                self._tick(box_id, new_ids - old_ids)
                # a follow-section new to the document (or following someone
                # else now) and still empty: its first fill goes to this box
                pend = self._meta("follow_first", {})
                was = self._follows(old)
                for s in lib["sections"]:
                    u = s.get("spotify_user")
                    if u and was.get(s["id"]) != u and not s["entries"]:
                        pend[s["id"]] = sorted(set(pend.get(s["id"], []))
                                               | {box_id})
                self._set_meta("follow_first", pend)
            self._save_doc(lib)
        self.bump()
        return lib, self._follows(old) != self._follows(lib)

    def set_section_image(self, sid, image):
        """image = 'cover:<sha>' or None (remove). KeyError: no section."""
        with self.tx():
            doc = self.doc()
            sec = next((s for s in doc["sections"] if s["id"] == sid), None)
            if sec is None:
                raise KeyError(sid)
            if image:
                sec["image"] = image
            else:
                sec.pop("image", None)
            self._save_doc(normalize(doc))
        self.bump()

    def import_box(self, box_id, raw):
        """A box's first link: merge its library into the shared one.
        Sections by id (the server's name and picture win; the box's
        picture fills one the server lacks), entries by id (the server's
        fields win), new ones appended. The box is ticked for every entry
        it brought. Conflict: imported already. -> version."""
        lib = normalize(raw)
        with self.tx() as db:
            row = db.execute("SELECT imported FROM boxes WHERE id=?",
                             (box_id,)).fetchone()
            if row is None:
                raise KeyError(box_id)
            if row["imported"]:
                raise Conflict("imported already")
            doc = self.doc()
            secs = {s["id"]: s for s in doc["sections"]}
            have = entry_ids(doc)
            mine, added = [], 0
            for s in lib["sections"]:
                sec = secs.get(s["id"])
                if sec is None:
                    sec = {k: v for k, v in s.items() if k != "entries"}
                    sec["entries"] = []
                    doc["sections"].append(sec)
                    secs[s["id"]] = sec
                elif not sec.get("image") and s.get("image"):
                    sec["image"] = s["image"]
                for e in s["entries"]:
                    mine.append(e["id"])
                    if e["id"] not in have:
                        sec["entries"].append(e)
                        have.add(e["id"])
                        added += 1
            doc = normalize(doc)
            self._save_doc(doc)
            self._tick(box_id, mine)
            db.execute("UPDATE boxes SET imported=1 WHERE id=?", (box_id,))
        self.bump()
        cfg.log(f"import from box {box_id}: {len(mine)} entries, "
                f"{added} new to the library")
        return self.box_doc(box_id)[0]

    def apply_profiles(self, fetched):
        """Follow-sections from fetched {user: [{name, target}]} (the box's
        sync_profile_sections rule): a user that could not be fetched keeps
        its entries; a playlist already in a manual section is skipped;
        per-entry choices survive. New entries are ticked for every box
        that has any entry of the section (or, for a section's first fill,
        the box it was created for). -> True when the document changed."""
        with self.tx():
            doc = self.doc()
            old_ids = entry_ids(doc)
            seen = {e["target"] for s in doc["sections"]
                    if not s.get("spotify_user") for e in s["entries"]}
            pend = self._meta("follow_first", {})
            changed, to_tick = False, []
            for sec in doc["sections"]:
                user = sec.get("spotify_user")
                if not user:
                    continue
                if user not in fetched:
                    seen.update(e["target"] for e in sec["entries"])
                    continue
                prev = {e["target"]: e for e in sec["entries"]}
                entries = []
                for p in fetched[user]:
                    t = p["target"]
                    if t in seen:
                        continue
                    seen.add(t)
                    old = prev.get(t, {})
                    e = {"name": p["name"], "target": t,
                         "order": old.get("order", "auto"),
                         "cache": old.get("cache", default_cache(t)),
                         "resume": old.get("resume", True)}
                    if old.get("id"):
                        e["id"] = old["id"]
                    entries.append(e)
                if [(e["name"], e["target"]) for e in entries] == \
                        [(e["name"], e["target"]) for e in sec["entries"]]:
                    continue
                before = {e["id"] for e in sec["entries"]}
                holders = {r["box_id"] for r in self.db.execute(
                    "SELECT DISTINCT box_id FROM ticks WHERE entry_id IN "
                    f"({','.join('?' * len(before))})", tuple(before))} \
                    if before else set()
                holders |= set(pend.pop(sec["id"], []))
                holders &= {r["id"] for r in self.db.execute(
                    "SELECT id FROM boxes")}
                fresh = [e.get("id") or target_id(e["target"])
                         for e in entries]
                to_tick += [(b, i) for b in holders for i in fresh
                            if i not in before]
                sec["entries"] = entries
                changed = True
                cfg.log(f"profile sync: section {sec['id']}: "
                        f"{len(entries)} public playlist(s)")
            if not changed:
                return False
            doc = normalize(doc)
            self._drop_ticks(old_ids - entry_ids(doc))
            self.db.executemany("INSERT OR IGNORE INTO ticks VALUES (?, ?)",
                                to_tick)
            self._set_meta("follow_first", pend)
            self._save_doc(doc)
        self.bump()
        return True

    def follow_users(self):
        return sorted(set(self._follows(self.doc()).values()))

    # --- covers -------------------------------------------------------------
    def set_lookup_cover(self, entry_id, sha):
        """A lookup's cover; a box's report for the entry wins over it."""
        with self.tx() as db:
            db.execute("INSERT INTO entry_covers VALUES (?, ?, 'lookup') "
                       "ON CONFLICT(entry_id) DO UPDATE SET sha=excluded.sha "
                       "WHERE source='lookup'", (entry_id, sha))

    def entry_covers(self):
        return {r["entry_id"]: r["sha"] for r in self._q(
            "SELECT entry_id, sha FROM entry_covers")}

    # --- boxes ----------------------------------------------------------------
    def auth(self, header):
        """'Bearer <box_id>.<key>' -> box id, or None."""
        if not isinstance(header, str) or not header.startswith("Bearer "):
            return None
        box_id, dot, key = header[7:].strip().partition(".")
        if not dot or not box_id or not key or len(header) > 512:
            return None
        rows = self._q("SELECT key_hash FROM boxes WHERE id=?", (box_id,))
        want = rows[0]["key_hash"] if rows else "0" * 64
        ok = hmac.compare_digest(key_hash(key), want)
        return box_id if ok and rows else None

    def box_exists(self, box_id):
        return bool(self._q("SELECT 1 FROM boxes WHERE id=?", (box_id,)))

    def touch(self, box_id):
        with self.tx() as db:
            db.execute("UPDATE boxes SET last_seen=? WHERE id=?",
                       (time.time(), box_id))

    def hold(self, box_id, d):
        with self.lock:
            n = self._held.get(box_id, 0) + d
            if n > 0:
                self._held[box_id] = n
            else:
                self._held.pop(box_id, None)

    def online(self, box_id, last_seen):
        with self.lock:
            if self._held.get(box_id):
                return True
        return bool(last_seen) and time.time() - last_seen < cfg.ONLINE_GRACE_S

    def boxes(self):
        out = []
        for r in self._q("SELECT * FROM boxes ORDER BY created_at"):
            rep = json.loads(r["report"]) if r["report"] else {}
            out.append({"id": r["id"], "name": r["name"], "host": r["host"],
                        "online": self.online(r["id"], r["last_seen"]),
                        "last_seen": r["last_seen"],
                        "battery": rep.get("battery"),
                        "disk": rep.get("disk"), "sw": rep.get("sw"),
                        "retained": rep.get("retained"),
                        "storytel": rep.get("storytel")})
        return out

    def rename(self, box_id, name):
        with self.tx() as db:
            if not db.execute("UPDATE boxes SET name=? WHERE id=?",
                              (name, box_id)).rowcount:
                raise KeyError(box_id)

    def unlink(self, box_id):
        """Remove a box: its row (key, last report), its ticks and its
        retained copies. Idempotent (AM-187): a box already gone - e.g.
        unlinked on its own page, then removed here - is no error.
        -> True when there was a box to remove."""
        with self.tx() as db:
            gone = db.execute("DELETE FROM boxes WHERE id=?",
                              (box_id,)).rowcount > 0
            db.execute("DELETE FROM ticks WHERE box_id=?", (box_id,))
            db.execute("DELETE FROM retained WHERE box_id=?", (box_id,))
            wids = [r["id"] for r in db.execute(
                "SELECT id FROM wifi WHERE box_id=?", (box_id,))]
            db.execute("DELETE FROM wifi WHERE box_id=?", (box_id,))
            wifivault.drop(wids)      # its waiting passwords go with it
        if gone:
            self.bump()   # its wait answers, and its next call is a 401
        return gone

    def set_ticks(self, box_id, add, remove):
        """KeyError: no such box. Ids not in the document are ignored."""
        with self.tx() as db:
            if not db.execute("SELECT 1 FROM boxes WHERE id=?",
                              (box_id,)).fetchone():
                raise KeyError(box_id)
            known = entry_ids(self.doc())
            self._tick(box_id, [i for i in add if i in known])
            had = self._ticks(box_id)
            gone = [i for i in remove if i in had]
            db.executemany("DELETE FROM ticks WHERE box_id=? AND entry_id=?",
                           [(box_id, i) for i in gone])
            db.executemany("INSERT OR IGNORE INTO retained VALUES (?, ?)",
                           [(box_id, i) for i in gone])
        self.bump()

    def save_report(self, box_id, report):
        """Keep a state report (known keys only); the box's covers become
        entry covers (a box's wins). -> the cover hashes the server lacks,
        for entries in the shared document."""
        rep = {k: report[k] for k in REPORT_KEYS if k in report}
        if "wifi" in rep:
            rep["wifi"] = wifi_report(rep["wifi"])
        cmap = rep.get("covers") if isinstance(rep.get("covers"), dict) else {}
        cmap = {str(k)[:64]: v for k, v in cmap.items() if covers.is_sha(v)}
        rep["covers"] = cmap
        host = rep.get("host")
        with self.tx() as db:
            db.execute("UPDATE boxes SET report=?, report_at=?, last_seen=? "
                       "WHERE id=?", (json.dumps(rep), time.time(),
                                      time.time(), box_id))
            if isinstance(host, str) and 0 < len(host) <= 253:
                db.execute("UPDATE boxes SET host=? WHERE id=?",
                           (host, box_id))
            known = entry_ids(self.doc())
            db.executemany(
                "INSERT INTO entry_covers VALUES (?, ?, 'box') ON CONFLICT"
                "(entry_id) DO UPDATE SET sha=excluded.sha, source='box'",
                [(k, v) for k, v in cmap.items() if k in known])
        return sorted({v for k, v in cmap.items()
                       if k in known and not covers.have(v)})

    def report(self, box_id):
        """(report, at) — ({}, None) before the first one. KeyError: no
        such box."""
        rows = self._q("SELECT report, report_at FROM boxes WHERE id=?",
                       (box_id,))
        if not rows:
            raise KeyError(box_id)
        r = rows[0]
        return (json.loads(r["report"]) if r["report"] else {}), r["report_at"]

    # --- Wi-Fi in advance (AM-188) ---------------------------------------------
    def _wifi_pending_all(self):
        return [r["id"] for r in self.db.execute(
            "SELECT id FROM wifi WHERE state='pending'")]

    def wifi_add(self, ssid, password, hidden, box_ids):
        """A network for each of `box_ids`, waiting for the box's next
        contact. The same name already waiting (or failed) for a box is
        replaced: a mistyped password is fixed by adding it again.
        ValueError: bad input (the text never holds the password);
        KeyError: no such box. -> {box id: delivery id}."""
        if not ssid_ok(ssid):
            raise ValueError("ssid: 1-32 bytes, printable")
        if password is not None and not (
                isinstance(password, str) and 8 <= len(password) <= 63
                and all(" " <= c <= "~" for c in password)):
            raise ValueError("password: 8-63 printable ASCII characters "
                             "(WPA), or none for an open network")
        if not box_ids or len(set(box_ids)) != len(box_ids):
            raise ValueError("boxes: one or more box ids")
        now, out = time.time(), {}
        with self.tx() as db:
            for b in box_ids:      # every check before anything changes
                if not db.execute("SELECT 1 FROM boxes WHERE id=?",
                                  (b,)).fetchone():
                    raise KeyError(b)
                n = db.execute("SELECT COUNT(*) FROM wifi WHERE box_id=? "
                               "AND state='pending' AND ssid!=?",
                               (b, ssid)).fetchone()[0]
                if n >= WIFI_PENDING_MAX:
                    raise RateLimited(f"{WIFI_PENDING_MAX} networks are "
                                      "waiting for that box already")
            for b in box_ids:
                old = [r["id"] for r in db.execute(
                    "SELECT id FROM wifi WHERE box_id=? AND ssid=?", (b, ssid))]
                db.execute("DELETE FROM wifi WHERE box_id=? AND ssid=?",
                           (b, ssid))
                wifivault.drop(old)
                wid = secrets.token_hex(8)
                db.execute("INSERT INTO wifi VALUES (?, ?, ?, ?, ?, "
                           "'pending', ?)",
                           (wid, b, ssid, int(bool(hidden)),
                            int(password is None), now))
                out[b] = wid
            if password is not None:
                wifivault.put({wid: password for wid in out.values()})
        self.bump()                     # the boxes' waits answer now
        cfg.log(f"wifi: a network waits for {len(out)} box(es)")
        return out

    def wifi_rows(self, box_id):
        """The PWA's view of one box's deliveries: never a password."""
        return [{"id": r["id"], "ssid": r["ssid"], "hidden": bool(r["hidden"]),
                 "state": r["state"], "added_at": r["added_at"]}
                for r in self._q("SELECT * FROM wifi WHERE box_id=? "
                                 "ORDER BY added_at, ssid", (box_id,))]

    def wifi_pending(self, box_id):
        """The delivery ids waiting for this box, sorted (the wait's)."""
        return sorted(r["id"] for r in self._q(
            "SELECT id FROM wifi WHERE box_id=? AND state='pending'",
            (box_id,)))

    def wifi_item(self, box_id, wid):
        """One waiting network for its own box, with the password (None
        for an open network) - for the box's GET wifi/<id> only. None:
        not waiting for this box."""
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM wifi WHERE id=? AND box_id=? AND "
                "state='pending'", (wid, box_id)).fetchall()
            if not rows:
                return None
            r = rows[0]
            pw = None if r["open"] else wifivault.get(wid)
            if pw is None and not r["open"]:
                # its password was lost (a crash between the row and the
                # file): it cannot be delivered - the app shows it failed
                self.db.execute("UPDATE wifi SET state='failed' WHERE id=?",
                                (wid,))
                lost = True
            else:
                lost = False
        if lost:
            self.bump()
            return None
        return {"id": wid, "ssid": r["ssid"], "password": pw,
                "hidden": bool(r["hidden"])}

    def wifi_done(self, box_id, wid, ok):
        """The box's answer: saved -> the row and the password go; not
        saved -> the password goes, the row stays 'failed' for the app.
        -> False when nothing was waiting (a confirm sent twice)."""
        with self.tx() as db:
            if not db.execute("SELECT 1 FROM wifi WHERE id=? AND box_id=? "
                              "AND state='pending'", (wid, box_id)).fetchone():
                return False
            if ok:
                db.execute("DELETE FROM wifi WHERE id=?", (wid,))
            else:
                db.execute("UPDATE wifi SET state='failed' WHERE id=?",
                           (wid,))
            wifivault.drop([wid])
        self.bump()
        cfg.log(f"wifi: box {box_id} {'saved' if ok else 'could not save'}"
                f" network {wid}")
        return True

    def wifi_remove(self, wid):
        """The app takes a waiting (or failed) network back. Idempotent."""
        with self.tx() as db:
            gone = db.execute("DELETE FROM wifi WHERE id=?",
                              (wid,)).rowcount > 0
            wifivault.drop([wid])
        if gone:
            self.bump()
        return gone

    # --- pairing --------------------------------------------------------------
    def _pair(self, pair_id):
        return self.db.execute("SELECT * FROM pairs WHERE id=?",
                               (pair_id,)).fetchone()

    def pair_start(self, name, host, h):
        now = time.time()
        with self.tx() as db:
            db.execute("DELETE FROM pairs WHERE asked_at < ?", (now - 86400,))
            pending = db.execute(
                "SELECT COUNT(*) FROM pairs WHERE state IN "
                "('waiting', 'approved') AND expires_at > ?",
                (now,)).fetchone()[0]
            if pending >= cfg.PAIR_MAX_PENDING:
                raise RateLimited("too many pairings waiting")
            hour = db.execute("SELECT COUNT(*) FROM pairs WHERE asked_at > ?",
                              (now - 3600,)).fetchone()[0]
            if hour >= cfg.PAIR_MAX_PER_HOUR:
                raise RateLimited("too many pairings this hour")
            pair_id = secrets.token_urlsafe(12)
            db.execute("INSERT INTO pairs (id, name, host, h, asked_at, "
                       "expires_at, state) VALUES (?, ?, ?, ?, ?, ?, "
                       "'waiting')", (pair_id, name, host, h, now,
                                      now + cfg.PAIR_TTL_S))
        cfg.log(f"pairing asked by {name!r} ({host})")
        return pair_id

    def _wrong(self, db, row):
        n = row["wrong"] + 1
        db.execute("UPDATE pairs SET wrong=?, state=? WHERE id=?",
                   (n, "dropped" if n >= cfg.PAIR_MAX_WRONG else row["state"],
                    row["id"]))
        if n >= cfg.PAIR_MAX_WRONG:
            cfg.log(f"pairing for {row['name']!r} dropped: "
                    f"{n} wrong codes")

    def pair_collect(self, pair_id, proof):
        """-> (status, body). 200 hands out {box_id, key} exactly once."""
        now = time.time()
        with self.tx() as db:
            row = self._pair(pair_id)
            if row is None or row["state"] not in ("waiting", "approved") \
                    or row["expires_at"] <= now:
                return 404, {"error": "no such pairing"}
            if not hmac.compare_digest(secret_hash(proof), row["h"]):
                self._wrong(db, row)
                return 403, {"error": "wrong proof"}
            if row["state"] == "waiting":
                return 202, {"state": "waiting"}
            box_id = secrets.token_hex(8)
            key = secrets.token_urlsafe(32)
            db.execute("INSERT INTO boxes (id, name, host, key_hash, "
                       "created_at, last_seen) VALUES (?, ?, ?, ?, ?, ?)",
                       (box_id, row["name"], row["host"], key_hash(key),
                        now, now))
            db.execute("UPDATE pairs SET state='collected' WHERE id=?",
                       (pair_id,))
        cfg.log(f"box linked: {box_id} ({row['name']!r})")
        return 200, {"box_id": box_id, "key": key}

    def pair_approve(self, pair_id, s):
        now = time.time()
        with self.tx() as db:
            row = self._pair(pair_id)
            if row is None or row["state"] != "waiting" \
                    or row["expires_at"] <= now:
                return 404, {"error": "no such pairing"}
            if not hmac.compare_digest(secret_hash(s), row["h"]):
                self._wrong(db, row)
                return 403, {"error": "wrong code"}
            db.execute("UPDATE pairs SET state='approved' WHERE id=?",
                       (pair_id,))
        cfg.log(f"pairing approved for {row['name']!r}")
        return 200, {"ok": True}

    def pair_deny(self, pair_id):
        with self.tx() as db:
            if not db.execute(
                    "UPDATE pairs SET state='denied' WHERE id=? AND state IN "
                    "('waiting', 'approved')", (pair_id,)).rowcount:
                return False
        cfg.log("pairing denied")
        return True

    def pending(self):
        return [{"pair_id": r["id"], "name": r["name"], "host": r["host"],
                 "asked_at": r["asked_at"]} for r in self._q(
            "SELECT * FROM pairs WHERE state='waiting' AND expires_at > ? "
            "ORDER BY asked_at", (time.time(),))]
