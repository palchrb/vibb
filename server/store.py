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
  box_settings  a box's settings as desired state (4c, schema 4): the
                values, `rev`, per key the rev of its last change, and
                the rev the box last said it had applied (`applied_rev`)
  bookmarks     a box's bookmark files as it last sent them (phase 5,
                schema 5): name, the box's sha256 of the file, its JSON,
                the server's clock when stored. Per box, never shared; the
                box is the only writer (the server is a mirror for
                replacing a box)
  news          the phone app's "Nytt" (news.py, schema 6): per entry the
                items the server has learnt of - a new episode in its own
                NRK/RSS listing, a new playlist of a followed profile, a
                box's newest Spotify-show episode or Storytel book - with
                the server's clock when first seen. `event` 1 = a row in
                the feed; 0 = only known (a box's newest when nothing said
                it was new: the baseline, so it never turns into news)

One connection, one lock: every read and write goes through Store.lock
(an RLock), so a load->mutate->save never interleaves with another. No
network I/O ever happens under it. Every change that can change a box's
library bumps `gen` and wakes every long-poll (Store.cond)."""

import contextlib
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time

import srvconfig as cfg
import covers
import wifivault
from vibb import libdoc, settingspec
from vibb.spotify import is_spotify

SCHEMA = 6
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
    # 4: box settings as desired state (phase 4c). `vals` and `key_revs`
    # are JSON objects {key: int}; `as_of` is the last report that
    # carried settings. Last writer wins per key, by rev (no clocks).
    4: [
        """CREATE TABLE box_settings (
             box_id TEXT PRIMARY KEY, vals TEXT NOT NULL,
             rev INTEGER NOT NULL, key_revs TEXT NOT NULL,
             applied_rev INTEGER NOT NULL DEFAULT 0, as_of REAL)""",
    ],
    # 5: a box's bookmark files (phase 5, AM-191), and the box a waiting
    # pairing replaces (approved as "Erstatter <name>")
    5: [
        """CREATE TABLE bookmarks (
             box_id TEXT NOT NULL, name TEXT NOT NULL, sha TEXT NOT NULL,
             data TEXT NOT NULL, at REAL NOT NULL,
             PRIMARY KEY (box_id, name))""",
        "ALTER TABLE pairs ADD COLUMN replaces TEXT",
    ],
    # 6: the phone app's "Nytt" feed (news.py)
    6: [
        """CREATE TABLE news (
             entry_id TEXT NOT NULL, item TEXT NOT NULL,
             kind TEXT NOT NULL, title TEXT,
             first_at REAL NOT NULL, seen_at REAL NOT NULL,
             event INTEGER NOT NULL DEFAULT 0,
             PRIMARY KEY (entry_id, item))""",
        "CREATE INDEX news_event ON news (event, first_at)",
    ],
}

# What a state report may carry; anything else is dropped on arrival.
REPORT_KEYS = ("library_version", "status", "covers", "media", "disk",
               "battery", "sw", "engine", "storytel", "soloist", "host",
               "name", "retained", "wifi", "settings", "soloist_key",
               "bookmarks", "newest", "stats")
WIFI_PENDING_MAX = 20      # waiting networks per box
# What a box may say about the Soloist key the server delivered.
KEY_RESULTS = ("applied", "removed", "own", "skipped", "failed")
# Phase 5: a bookmark file's name (its path under the box's state dir or
# Soloist's store), one file's JSON, and a report's whole `bookmarks`
BM_NAME = re.compile(r"^(state|soloist)/[A-Za-z0-9._/-]{1,200}\.json$")
BM_FILE_MAX = 128 * 1024
BM_REPORT_MAX = 192 * 1024
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
# "Nytt": rows live 30 days, at most 200 in the feed; a report's `newest`
# is kept for at most NEWEST_MAX entries, titles cut at TITLE_MAX
NEWS_DAYS = 30
NEWS_MAX = 200
NEWEST_MAX = 500
TITLE_MAX = 200
_SHOW = re.compile(r"(/show/|^spotify:show:)")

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


def _n(v, lo=0, hi=1e10):
    """A number in [lo, hi], else None (a bool is no number)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) \
            or v != v or not lo <= v <= hi:
        return None
    return v


def stats_report(raw):
    """A report's `stats` as kept: {bt: {count, bt_play_s, last_at} |
    None, charge: {current: {on_s, start_pct, last_pct} | None, last:
    {on_s, by: {bt, local, sonos}, start_pct, end_pct} | None} | None} -
    numbers only, every other key dropped; else None (an older box)."""
    if not isinstance(raw, dict):
        return None
    out = {"bt": None, "charge": None}
    bt = raw.get("bt")
    if isinstance(bt, dict) and _n(bt.get("count"), 0, 1e6) is not None \
            and _n(bt.get("bt_play_s")) is not None:
        out["bt"] = {"count": int(bt["count"]),
                     "bt_play_s": int(bt["bt_play_s"]),
                     "last_at": _n(bt.get("last_at"))}
    ch = raw.get("charge")
    if isinstance(ch, dict):
        cur, last = ch.get("current"), ch.get("last")
        out["charge"] = {"current": None, "last": None}
        if isinstance(cur, dict) and _n(cur.get("on_s")) is not None:
            out["charge"]["current"] = {
                "on_s": _n(cur.get("on_s")),
                "start_pct": _n(cur.get("start_pct"), 0, 100),
                "last_pct": _n(cur.get("last_pct"), 0, 100)}
        if isinstance(last, dict) and _n(last.get("on_s")) is not None:
            by = last.get("by") if isinstance(last.get("by"), dict) else {}
            out["charge"]["last"] = {
                "on_s": _n(last.get("on_s")),
                "by": {a: _n(by.get(a)) or 0 for a in ("bt", "local", "sonos")},
                "start_pct": _n(last.get("start_pct"), 0, 100),
                "end_pct": _n(last.get("end_pct"), 0, 100)}
    return out


def settings_report(raw):
    """A report's `settings` as kept: {base_rev: int >= 0, values:
    {synced key: valid int}}, else None (a box without 4c)."""
    if not isinstance(raw, dict):
        return None
    base = raw.get("base_rev")
    if isinstance(base, bool) or not isinstance(base, int) or base < 0:
        base = 0
    return {"base_rev": base,
            "values": settingspec.valid_only(raw.get("values"))}


def bookmark_name_ok(name):
    return (isinstance(name, str) and bool(BM_NAME.fullmatch(name))
            and ".." not in name)


def _compact(v):
    """JSON as the box measures it (json.dumps' defaults, no spaces)."""
    return json.dumps(v, separators=(",", ":"))


def newest_report(raw):
    """A report's `newest` as kept: {entry id: {id, title, unsure?}} - ids
    and titles only (the box never sends an address), else None."""
    if not isinstance(raw, dict):
        return None
    out = {}
    for k, v in list(raw.items())[:NEWEST_MAX]:
        if not isinstance(k, str) or not 0 < len(k) <= 64 \
                or not isinstance(v, dict):
            continue
        i, t = v.get("id"), v.get("title")
        if not isinstance(i, str) or not 0 < len(i) <= 64:
            continue
        one = {"id": i, "title": t[:TITLE_MAX] if isinstance(t, str) and t
               else None}
        if v.get("unsure") is True:
            one["unsure"] = True
        out[k] = one
    return out


def box_news_kind(target):
    """What a box's newest item of an entry is, for the entries only the
    boxes know about: a Storytel book or a Spotify show's episode. None
    for the rest (NRK/RSS: the server's own listing says; music: new
    songs are not news)."""
    if not isinstance(target, str):
        return None
    if target.startswith("storytel:"):
        return "book"
    if is_spotify(target) and _SHOW.search(target):
        return "episode"
    return None


def key_report(raw):
    """A report's `soloist_key`: {version, result}, how the box took the
    server's Soloist key, else None. Only these two fields: never a key."""
    if not isinstance(raw, dict):
        return None
    v, r = raw.get("version"), raw.get("result")
    if not isinstance(v, str) or len(v) > 64 or r not in KEY_RESULTS:
        return None
    return {"version": v, "result": r}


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
    return hashlib.sha1(libdoc.canonical_target(target).encode()) \
        .hexdigest()[:8]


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
        self._fold_stored()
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
        """Store the shared document, duplicates folded. -> it as saved."""
        doc = self._fold_duplicates(doc)
        self._set_meta("library", doc)
        return doc

    def _fold_duplicates(self, doc):
        """Entries naming the same target (libdoc.canonical_target has run
        in normalize) become ONE: the first in document order keeps its
        id, name, section and settings; every box ticked for, or keeping
        copies of, a later one now has the first; a cover the first lacks
        comes from the later one. Field 2026-12-15: two boxes had pasted
        the same Spotify playlist (different ?si=) and the same NRK podcast
        ("Https://" on one), and each saw only its own half. Runs inside
        the caller's transaction."""
        first, fold = {}, {}
        for s in doc["sections"]:
            keep = []
            for e in s["entries"]:
                k = e["target"]
                if k in first:
                    fold[e["id"]] = first[k]
                    continue
                first[k] = e["id"]
                keep.append(e)
            s["entries"] = keep
        db = self.db
        for old, new in fold.items():
            db.execute("INSERT OR IGNORE INTO ticks SELECT box_id, ? "
                       "FROM ticks WHERE entry_id=?", (new, old))
            db.execute("INSERT OR IGNORE INTO retained SELECT box_id, ? "
                       "FROM retained WHERE entry_id=?", (new, old))
            db.execute("DELETE FROM retained WHERE entry_id=? AND box_id IN "
                       "(SELECT box_id FROM ticks WHERE entry_id=?)",
                       (new, new))     # ticked now: not a kept copy
            db.execute("INSERT OR IGNORE INTO entry_covers SELECT ?, sha, "
                       "source FROM entry_covers WHERE entry_id=?", (new, old))
            for t in ("ticks", "retained", "entry_covers"):
                db.execute(f"DELETE FROM {t} WHERE entry_id=?", (old,))
            cfg.log(f"library: entry {old} folded into {new} (same target)")
        return doc

    def _fold_stored(self):
        """Once per start: the stored document under today's rules
        (canonical targets, duplicates folded). A document saved before
        canonical_target existed gets its two-entry pairs merged here."""
        with self.tx():
            doc = self._meta("library", None)
            if not doc:
                return
            try:
                new = normalize(doc)
            except ValueError as e:
                cfg.log(f"library: stored document not re-normalized ({e})")
                return
            if self._save_doc(new) != doc:   # unchanged: the same bytes
                cfg.log("library: stored document brought to today's rules")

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
            lib = self._save_doc(lib)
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
            self._tick(box_id, mine)   # before the save: it folds ticks
            self._save_doc(doc)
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
            changed, to_tick, news = False, [], []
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
                if before:     # a first fill is the profile, not news
                    news += [(i, e["name"]) for i, e in zip(fresh, entries)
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
            now = time.time()
            for i, name in news:
                self._news_add(self.db, i, "playlist", [(i, name)], now)
            if news:
                self._news_prune(self.db, now)
                cfg.log(f"news: {len(news)} new playlist(s) of followed "
                        "profiles")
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
        bms = {r["box_id"]: {"count": r["n"], "at": r["at"]} for r in self._q(
            "SELECT box_id, COUNT(*) AS n, MAX(at) AS at FROM bookmarks "
            "GROUP BY box_id")}
        for r in self._q("SELECT * FROM boxes ORDER BY created_at"):
            rep = json.loads(r["report"]) if r["report"] else {}
            out.append({"id": r["id"], "name": r["name"], "host": r["host"],
                        "online": self.online(r["id"], r["last_seen"]),
                        "last_seen": r["last_seen"],
                        "battery": rep.get("battery"),
                        "disk": rep.get("disk"), "sw": rep.get("sw"),
                        "retained": rep.get("retained"),
                        "storytel": rep.get("storytel"),
                        # Bluetooth crashes and the charges, as the box's
                        # own page shows them (null: an older box)
                        "stats": rep.get("stats"),
                        # phase 5: how many of its bookmark files are here,
                        # and when the newest came (null: none)
                        "bookmarks": bms.get(r["id"])})
        return out

    def rename(self, box_id, name):
        with self.tx() as db:
            if not db.execute("UPDATE boxes SET name=? WHERE id=?",
                              (name, box_id)).rowcount:
                raise KeyError(box_id)

    def unlink(self, box_id):
        """Remove a box: its row (key, last report), its ticks, its
        retained copies, its settings, its waiting Wi-Fi and its
        bookmarks (phase 5, owner 2026-12-17: at once). Idempotent (AM-187): a box already gone - e.g.
        unlinked on its own page, then removed here - is no error.
        -> True when there was a box to remove."""
        with self.tx() as db:
            gone = db.execute("DELETE FROM boxes WHERE id=?",
                              (box_id,)).rowcount > 0
            db.execute("DELETE FROM ticks WHERE box_id=?", (box_id,))
            db.execute("DELETE FROM retained WHERE box_id=?", (box_id,))
            db.execute("DELETE FROM box_settings WHERE box_id=?", (box_id,))
            db.execute("DELETE FROM bookmarks WHERE box_id=?", (box_id,))
            wids =[r["id"] for r in db.execute(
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
        entry covers (a box's wins). `bookmarks` (phase 5) is stored apart
        (the bookmarks table), never in `report`: the PWA never sees it.
        -> (the cover hashes the server lacks, for entries in the shared
        document; {name: sha} of the bookmark files stored, or None when
        the report carried no `bookmarks`)."""
        rep = {k: report[k] for k in REPORT_KEYS if k in report}
        bm = rep.pop("bookmarks", None)
        if "wifi" in rep:
            rep["wifi"] = wifi_report(rep["wifi"])
        if "settings" in rep:
            rep["settings"] = settings_report(rep["settings"])
        if "soloist_key" in rep:
            rep["soloist_key"] = key_report(rep["soloist_key"])
        if "newest" in rep:
            rep["newest"] = newest_report(rep["newest"])
        if "stats" in rep:
            rep["stats"] = stats_report(rep["stats"])
        cmap = rep.get("covers") if isinstance(rep.get("covers"), dict) else {}
        cmap = {str(k)[:64]: v for k, v in cmap.items() if covers.is_sha(v)}
        rep["covers"] = cmap
        host = rep.get("host")
        with self.tx() as db:
            prev = db.execute("SELECT report FROM boxes WHERE id=?",
                              (box_id,)).fetchone()
            prev = json.loads(prev["report"]) if prev and prev["report"] \
                else {}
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
            moved = (self._merge_settings(db, box_id, rep["settings"])
                     if rep.get("settings") else False)
            ack = (self._save_bookmarks(db, box_id, bm)
                   if isinstance(bm, dict) else None)
            if isinstance(rep.get("newest"), dict):
                self._news_from_report(db, box_id, prev, rep["newest"])
        if moved:
            self.bump()       # the box's wait carries the new settings_rev
        return sorted({v for k, v in cmap.items()
                       if k in known and not covers.have(v)}), ack

    # --- "Nytt" (news.py) ---------------------------------------------------------
    def _news_from_report(self, db, box_id, prev, newest):
        """A report's `newest`, inside save_report's tx, for the entries
        only boxes know about (box_news_kind). An item the server knows
        already is only marked seen. An unknown one is NEWS when this box
        said before that it had all of the entry ("done", or "walked" for
        a show) and named another newest then: the box moved on to
        something new. Otherwise it is only known (a first report, a box
        catching up, a show being walked bit by bit): the baseline, never
        a row. Counted in the log, never titled."""
        now = time.time()
        targets = {e["id"]: e["target"] for s in self.doc()["sections"]
                   for e in s["entries"]}
        pnew = prev.get("newest") if isinstance(prev.get("newest"), dict) \
            else {}
        pst = prev.get("status") if isinstance(prev.get("status"), dict) \
            else {}
        pst = pst.get("entries") if isinstance(pst.get("entries"), dict) \
            else {}
        made = 0
        for eid, x in newest.items():
            kind = box_news_kind(targets.get(eid))
            if not kind:
                continue
            if db.execute("SELECT 1 FROM news WHERE entry_id=? AND item=?",
                          (eid, x["id"])).fetchone():
                db.execute("UPDATE news SET seen_at=?, title=COALESCE("
                           "title, ?) WHERE entry_id=? AND item=?",
                           (now, x["title"], eid, x["id"]))
                continue
            was = pnew.get(eid) if isinstance(pnew.get(eid), dict) else {}
            st = pst.get(eid) if isinstance(pst.get(eid), dict) else {}
            event = bool(was.get("id")) and was["id"] != x["id"] \
                and st.get("state") in ("done", "walked")
            db.execute("INSERT INTO news VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (eid, x["id"], kind, x["title"], now, now, int(event)))
            made += event
        if made:
            cfg.log(f"news: box {box_id}: {made} new item(s)")
            self._news_prune(db, now)

    def _news_add(self, db, entry_id, kind, items, now):
        """Rows in the feed: items [(id, title)] newest first (the newest
        gets the highest rowid: the order within one moment)."""
        n = 0
        for item, title in reversed(items):
            t = title[:TITLE_MAX] if isinstance(title, str) and title \
                else None
            n += db.execute(
                "INSERT INTO news VALUES (?, ?, ?, ?, ?, ?, 1) ON CONFLICT"
                "(entry_id, item) DO NOTHING",
                (entry_id, str(item)[:64], kind, t, now, now)).rowcount
        return n

    def news_listed(self, entry_id, items):
        """The lister found new episodes of an NRK/RSS entry: [(id,
        title)], newest first. -> how many were new here."""
        now = time.time()
        with self.tx() as db:
            if entry_id not in entry_ids(self.doc()):
                return 0
            n = self._news_add(db, entry_id, "episode", items, now)
            self._news_prune(db, now)
        if n:
            cfg.log(f"news: {entry_id}: {n} new episode(s) listed")
        return n

    def _news_prune(self, db, now):
        """30 days, 200 rows: an older or surplus row leaves the feed (it
        stays known while a box still names it as its newest); a row no
        box has named for 30 days, or of an entry no longer in the
        library, goes."""
        cut = now - NEWS_DAYS * 86400
        db.execute("UPDATE news SET event=0 WHERE event=1 AND first_at<?",
                   (cut,))
        db.execute("UPDATE news SET event=0 WHERE event=1 AND rowid NOT IN "
                   "(SELECT rowid FROM news WHERE event=1 ORDER BY "
                   "first_at DESC, rowid DESC LIMIT ?)", (NEWS_MAX,))
        db.execute("DELETE FROM news WHERE seen_at<? AND event=0", (cut,))
        known = entry_ids(self.doc())
        gone = [r["entry_id"] for r in db.execute(
            "SELECT DISTINCT entry_id FROM news")
            if r["entry_id"] not in known]
        db.executemany("DELETE FROM news WHERE entry_id=?",
                       [(i,) for i in gone])

    def news_events(self, now=None):
        """The feed's rows, newest first: [{entry, item, kind, title, at,
        seq}] of the last NEWS_DAYS days, at most NEWS_MAX."""
        now = time.time() if now is None else now
        return [{"entry": r["entry_id"], "item": r["item"],
                 "kind": r["kind"], "title": r["title"], "at": r["first_at"],
                 "seq": r["rowid"]} for r in self._q(
            "SELECT rowid, * FROM news WHERE event=1 AND first_at>=? "
            "ORDER BY first_at DESC, rowid DESC LIMIT ?",
            (now - NEWS_DAYS * 86400, NEWS_MAX))]

    def news_items(self):
        """{entry id: {item: (event, first_at, rowid)}} - every item known,
        for 'is a box's newest this one or a later one'."""
        out = {}
        for r in self._q("SELECT rowid, entry_id, item, event, first_at "
                         "FROM news"):
            out.setdefault(r["entry_id"], {})[r["item"]] = (
                bool(r["event"]), r["first_at"], r["rowid"])
        return out

    def news_boxes(self):
        """[{id, name, online, last_seen, report}] in the boxes' order."""
        return [{"id": r["id"], "name": r["name"],
                 "online": self.online(r["id"], r["last_seen"]),
                 "last_seen": r["last_seen"],
                 "report": json.loads(r["report"]) if r["report"] else {}}
                for r in self._q("SELECT id, name, last_seen, report FROM "
                                 "boxes ORDER BY created_at")]

    # --- bookmarks (phase 5) ----------------------------------------------------
    def _save_bookmarks(self, db, box_id, bm):
        """A report's `bookmarks` {files: {name: {sha, data}}, gone: [names],
        full}, inside save_report's tx. A file with a bad name, a bad sha,
        data that is not a JSON object/array or over BM_FILE_MAX is not
        stored (and not acknowledged); the whole value over BM_REPORT_MAX
        stores nothing. `full`: every name held for this box that the
        report does not list goes. Logged by counts only, never data.
        -> {name: sha} of what was stored."""
        if len(_compact(bm)) > BM_REPORT_MAX:
            cfg.log(f"bookmarks: box {box_id} sent over {BM_REPORT_MAX} "
                    "bytes - nothing stored")
            return {}
        files = bm.get("files") if isinstance(bm.get("files"), dict) else {}
        gone = bm.get("gone") if isinstance(bm.get("gone"), list) else []
        now, ack, bad = time.time(), {}, 0
        for name, f in files.items():
            sha = f.get("sha") if isinstance(f, dict) else None
            data = f.get("data") if isinstance(f, dict) else None
            if not bookmark_name_ok(name) or not isinstance(sha, str) \
                    or not _HEX64.match(sha) \
                    or not isinstance(data, (dict, list)):
                bad += 1
                continue
            text = _compact(data)
            if len(text) > BM_FILE_MAX:
                bad += 1
                continue
            db.execute("INSERT INTO bookmarks VALUES (?, ?, ?, ?, ?) "
                       "ON CONFLICT(box_id, name) DO UPDATE SET "
                       "sha=excluded.sha, data=excluded.data, at=excluded.at",
                       (box_id, name, sha, text, now))
            ack[name] = sha
        gone = [n for n in gone if bookmark_name_ok(n) and n not in ack]
        db.executemany("DELETE FROM bookmarks WHERE box_id=? AND name=?",
                       [(box_id, n) for n in gone])
        dropped = 0
        if bm.get("full") is True:
            held = [r["name"] for r in db.execute(
                "SELECT name FROM bookmarks WHERE box_id=?", (box_id,))]
            drop = [n for n in held if n not in ack]
            db.executemany("DELETE FROM bookmarks WHERE box_id=? AND name=?",
                           [(box_id, n) for n in drop])
            dropped = len(drop)
        if ack or gone or dropped or bad:
            cfg.log(f"bookmarks: box {box_id} {len(ack)} stored, "
                    f"{len(gone)} gone"
                    + (f", {dropped} dropped (full)" if dropped else "")
                    + (f", {bad} refused" if bad else ""))
        return ack

    def box_bookmarks(self, box_id):
        """The box API's GET bookmarks: {files: {name: data}} - this box's
        own only. A stored text that does not parse is left out, logged
        by name."""
        out = {}
        for r in self._q("SELECT name, data FROM bookmarks WHERE box_id=? "
                         "ORDER BY name", (box_id,)):
            try:
                out[r["name"]] = json.loads(r["data"])
            except ValueError:
                cfg.log(f"bookmarks: box {box_id} {r['name']} unreadable, "
                        "left out")
        return {"files": out}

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

    # --- box settings as desired state (phase 4c) ------------------------------
    def _settings_row(self, box_id):
        r = self.db.execute("SELECT * FROM box_settings WHERE box_id=?",
                            (box_id,)).fetchone()
        if r is None:
            return None
        return {"vals": json.loads(r["vals"]), "rev": r["rev"],
                "key_revs": json.loads(r["key_revs"]),
                "applied_rev": r["applied_rev"], "as_of": r["as_of"]}

    def _merge_settings(self, db, box_id, s):
        """A report's settings, inside save_report's tx. The first one
        seeds the row (rev 1, the box's values). After that, per key: a value that differs
        from the server's is the box's own edit when that key's rev <=
        base_rev (the box changed it after the last server state it
        applied) and is adopted (rev + 1); otherwise the server's newer
        value stands and the box applies it at its next contact.
        applied_rev = the base_rev reported, or rev when every value the
        box reported is the server's. -> True when rev moved."""
        vals, base = s["values"], s["base_rev"]
        row, now = self._settings_row(box_id), time.time()
        if row is None:
            if not vals:
                return False
            # the box's own values: key rev 0, so a later edit on the box
            # is adopted whatever rev the box has applied by then
            db.execute("INSERT INTO box_settings VALUES (?, ?, 1, ?, 1, ?)",
                       (box_id, json.dumps(vals),
                        json.dumps({k: 0 for k in vals}), now))
            cfg.log(f"settings: box {box_id} sent its settings (rev 1)")
            return True
        have, krevs, rev = row["vals"], row["key_revs"], row["rev"]
        adopt = sorted(k for k, v in vals.items()
                       if have.get(k) != v and krevs.get(k, 0) <= base)
        if adopt:
            rev += 1
            for k in adopt:
                have[k], krevs[k] = vals[k], rev
            cfg.log(f"settings: box {box_id} changed {', '.join(adopt)} "
                    f"on the box (rev {rev})")
        same = all(vals.get(k) == v for k, v in have.items())
        db.execute("UPDATE box_settings SET vals=?, rev=?, key_revs=?, "
                   "applied_rev=?, as_of=? WHERE box_id=?",
                   (json.dumps(have), rev, json.dumps(krevs),
                    rev if same else min(base, rev), now, box_id))
        return bool(adopt)

    def settings_rev(self, box_id):
        """The wait's `settings_rev`: 0 while the server has none."""
        rows = self._q("SELECT rev FROM box_settings WHERE box_id=?",
                       (box_id,))
        return rows[0]["rev"] if rows else 0

    def box_settings(self, box_id):
        """The box API's GET settings: {rev, values} ({0, {}}: none)."""
        with self.lock:
            row = self._settings_row(box_id)
        return ({"rev": row["rev"], "values": row["vals"]} if row
                else {"rev": 0, "values": {}})

    def settings_view(self, box_id):
        """The PWA's view of one box's settings. `waiting`: the keys whose
        value the box has not reported back yet (the app marks those rows
        "venter på boksen"); `engine` from its last report (the app greys
        the bitrate under Soloist). KeyError: no such box."""
        with self.lock:
            rows = self.db.execute("SELECT report FROM boxes WHERE id=?",
                                   (box_id,)).fetchall()
            if not rows:
                raise KeyError(box_id)
            row = self._settings_row(box_id)
        rep = json.loads(rows[0]["report"]) if rows[0]["report"] else {}
        engine = rep.get("engine") if rep.get("engine") in (
            "soloist", "golibrespot") else None
        if row is None:
            return {"rev": 0, "values": None, "applied_rev": 0,
                    "as_of": None, "waiting": [], "engine": engine}
        told = rep.get("settings") if isinstance(rep.get("settings"),
                                                 dict) else {}
        told = told.get("values") or {}
        return {"rev": row["rev"], "values": row["vals"],
                "applied_rev": row["applied_rev"], "as_of": row["as_of"],
                "waiting": sorted(k for k, v in row["vals"].items()
                                  if told.get(k) != v),
                "engine": engine}

    def key_boxes(self, version):
        """The server app's Soloist card, per box: its engine and engine
        state from its last report, how it took the server's key, and
        whether the current `version` still waits for it."""
        out = []
        for r in self._q("SELECT id, name, report, report_at FROM boxes "
                         "ORDER BY created_at"):
            rep = json.loads(r["report"]) if r["report"] else {}
            engine = rep.get("engine") if rep.get("engine") in (
                "soloist", "golibrespot") else None
            state = rep.get("soloist")
            got = key_report(rep.get("soloist_key"))
            out.append({"id": r["id"], "name": r["name"], "engine": engine,
                        "soloist": state if isinstance(state, str)
                        and len(state) <= 32 else None,
                        "key": got,
                        "waiting": bool(version) and (
                            got is None or got["version"] != version),
                        "as_of": r["report_at"]})
        return out

    def put_settings(self, box_id, changes):
        """The PWA's PUT /boxes/<id>/settings {key: value}: validated with
        the box's own table (settingspec); each changed key gets the new
        rev and the box's wait answers. Works while the box is off.
        ValueError: bad input; KeyError: no box; Conflict: the box has not
        reported its settings yet (nothing to change them against)."""
        if not isinstance(changes, dict) or not changes:
            raise ValueError("settings: an object of {key: value}")
        if "server_url" in changes:
            raise ValueError("server_url is set on the box itself")
        changes = settingspec.validate(changes)
        with self.tx() as db:
            if not db.execute("SELECT 1 FROM boxes WHERE id=?",
                              (box_id,)).fetchone():
                raise KeyError(box_id)
            row = self._settings_row(box_id)
            if row is None:
                raise Conflict("no settings from that box yet")
            have, krevs, rev = row["vals"], row["key_revs"], row["rev"]
            moved = sorted(k for k, v in changes.items() if have.get(k) != v)
            if moved:
                rev += 1
                for k in moved:
                    have[k], krevs[k] = changes[k], rev
                db.execute("UPDATE box_settings SET vals=?, rev=?, "
                           "key_revs=? WHERE box_id=?",
                           (json.dumps(have), rev, json.dumps(krevs), box_id))
        if moved:
            self.bump()                   # the box's wait answers now
            cfg.log(f"settings: {', '.join(moved)} for box {box_id} "
                    f"(rev {rev})")
        return self.settings_view(box_id)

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
        """-> (status, body). 200 hands out {box_id, key} exactly once.
        Phase 5: a pairing approved as the replacement of a box takes over
        that box's row - its id, name, ticks, hidden copies, settings,
        waiting Wi-Fi and bookmarks - with the new key and host, its last
        report cleared and `imported` kept (the new box's import answers
        409: its empty library is never merged). The old key is dead at
        once. -> {box_id, key, replaced: true}; when that box is gone by
        now, a new box as usual, with replaced: false."""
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
            key = secrets.token_urlsafe(32)
            old = row["replaces"]
            replaced = bool(old) and db.execute(
                "UPDATE boxes SET key_hash=?, host=?, report=NULL, "
                "report_at=NULL, last_seen=?, imported=1 WHERE id=?",
                (key_hash(key), row["host"], now, old)).rowcount > 0
            if replaced:
                box_id = old
            else:
                box_id = secrets.token_hex(8)
                db.execute("INSERT INTO boxes (id, name, host, key_hash, "
                           "created_at, last_seen) VALUES (?, ?, ?, ?, ?, ?)",
                           (box_id, row["name"], row["host"], key_hash(key),
                            now, now))
            db.execute("UPDATE pairs SET state='collected' WHERE id=?",
                       (pair_id,))
        out = {"box_id": box_id, "key": key}
        if replaced:
            cfg.log(f"box replaced: {box_id} taken over by {row['name']!r} "
                    f"({row['host']}); the old key is refused")
            out["replaced"] = True
            self.bump()       # the old box's held wait answers 401 now
        else:
            cfg.log(f"box linked: {box_id} ({row['name']!r})"
                    + (" - the box it was to replace is gone" if old else ""))
            if old:
                out["replaced"] = False
        return 200, out

    def pair_approve(self, pair_id, s, replaces=None):
        """The parent's yes. `replaces`: the id of a linked box the new
        one takes over at collect (phase 5); 404 when there is no such
        box (nothing approved)."""
        now = time.time()
        with self.tx() as db:
            row = self._pair(pair_id)
            if row is None or row["state"] != "waiting" \
                    or row["expires_at"] <= now:
                return 404, {"error": "no such pairing"}
            if not hmac.compare_digest(secret_hash(s), row["h"]):
                self._wrong(db, row)
                return 403, {"error": "wrong code"}
            if replaces is not None and not db.execute(
                    "SELECT 1 FROM boxes WHERE id=?", (replaces,)).fetchone():
                return 404, {"error": "no such box"}
            db.execute("UPDATE pairs SET state='approved', replaces=? "
                       "WHERE id=?", (replaces, pair_id))
        cfg.log(f"pairing approved for {row['name']!r}"
                + (f" as the replacement of box {replaces}" if replaces
                   else ""))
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
