"""The box's half of the vibb server link (AM-180, docs/PLAN-server.md).

A linked box mirrors the server's library and reports its status; the
server owns the library. Three parts:

- pairing: from the box's screen. The box makes a secret S, sends only
  sha256(S) with `pair/start`, shows S (QR + Crockford groups) and polls
  `pair/<id>?proof=S` every PAIR_POLL_S until the parent approves on the
  server's PWA. The answer is the box's key, written to SERVER_FILE (0600).
- the link thread: one kept-alive HTTP(S) connection, a long-poll on
  `wait`, `GET library` (If-None-Match) -> the daemon's apply path (the
  same helper as PUT /library), `POST state`, cover PUTs the server asks
  for. Backoff on failure; 401 -> SERVER_FILE renamed `.revoked`, the box
  is standalone again.
- first-link migration: the box's own library goes up once (`POST
  import`), its section logos first as covers.
- Wi-Fi in advance (AM-188): the wait names the networks the parent
  added in the server app for this box; each is fetched (`GET
  wifi/<id>`), saved as a profile through the daemon's `save_wifi` (the
  /wifi/add path: no scan, no switch) and confirmed (`POST wifi/<id>`),
  after which the server deletes the password. The password goes no
  further than that call: never logged, never sent back.
- remote control (phase 4a, docs/PLAN-server-phase4.md): with `ops` the
  wait says `c=1`; its answer may carry `cmds` (handed to vibb.remote's
  executor at once) and `watch` (the lease: someone has the player card
  open in the server app, so vibb.remote pushes the status on its own
  side connection).
- settings as desired state (phase 4c): the wait carries the server's
  `settings_rev` for this box; when it differs from the one the box
  applied, `GET settings` -> the keys that differ from load_settings()
  -> update_settings (each value checked with vibb.settingspec first; a
  bad one is skipped and logged). Engine-restarting keys wait while
  Spotify plays or the radio is busy; the applied rev then stays the old
  one. The report carries {base_rev, values}; the server adopts the
  box's own edits by that base_rev (last writer wins per key).
- the Soloist key (owner 2026-12-08): the wait carries the server's key
  version; a Soloist box fetches it (`GET soloist/key`) and applies it
  through the daemon's POST /soloist/configure code, a box with another
  engine records "skipped" and never fetches it. The key goes no further
  than that call: never logged, never in a report (only the version and
  how it was taken).
- bookmarks on the server (phase 5, docs/PLAN-server-phase5.md): the
  report carries the bookmark files (backup's progress list, one list)
  whose sha the server has not acknowledged, the names gone since, and
  `full` once after a link; the server is a mirror of this box's own,
  used when a new box REPLACES this one: after a link whose collect said
  `replaced`, `GET bookmarks` writes the files the new box lacks (never
  over one it has). A changed file counts as a status change (30 s
  debounce); while audio plays, uploads for them alone are at most one
  per BM_UPLOAD_S; while BUSY none at all. File contents are never logged.

The link's cost rules (PLAN-server.md) are this module's contract: it
runs only while the box is on a network and not in hotspot, never wakes
Wi-Fi or holds it, never touches the power-save governor, never counts
as activity for auto-off (nothing here touches paths.ACTIVITY_FILE or
the sweep's flags; only a remote player op the parent tapped does, in
vibb.remote), and sends nothing heavier than a small JSON body while
library.BUSY_CHECK says audio needs the radio. Phase 4a: that check no
longer HOLDS the loop (the wait must stay on the wire through a whole
Bluetooth session, or a command finds the box "offline" exactly while a
child listens): cover PUTs that meet it are owed and sent with a later
report, section pictures are fetched later and the library applied
without them meanwhile. Only the first-link import still waits.

The 24 h field log (PLAN-server-phase4, "Before 4a"): one line an hour
with the waits' count and durations, failures and new connections;
each failure's line says which request failed and how long it had run.

Never logged: the box key, the pairing secret, the Authorization header,
a Wi-Fi password, the Soloist key, a bookmark file's contents.
"""

import hashlib
import http.client
import io
import json
import os
import random
import re
import shutil
import ssl
import threading
import time
import urllib.parse

from vibb import backup as _backup
from vibb import library as _library
from vibb import listings as _listings
from vibb import remote as _remote
from vibb import settingspec
from vibb import spotify_web
from vibb import token as _token
from vibb.paths import ART_DIR, STATE_DIR

SERVER_FILE = os.environ.get("VIBB_SERVER_FILE", "/etc/vibb/server.json")
# what the link knows between restarts: the version it last applied (so a
# reboot costs one 304, not a re-apply) — never the key
LINK_STATE_FILE = os.path.join(STATE_DIR, "server-link.json")
API = "/api/box/v1/"

# The long-poll the box asks for (t=). The server holds the shorter of
# this and its own VIBB_WAIT_S (what the owner's proxies allow; 50 s
# unless raised), so a longer ask is safe against any server. Long holds
# are the battery's friend: each answer wakes the Wi-Fi radio from its
# power-save nap (field tcpdump 2026-12-08).
WAIT_S = float(os.environ.get("VIBB_LINK_WAIT_S", "240"))
SLACK_S = float(os.environ.get("VIBB_LINK_SLACK_S", "15"))  # wait socket = wait + this
REQ_TIMEOUT_S = float(os.environ.get("VIBB_LINK_REQ_TIMEOUT_S", "65"))  # every other request
BACKOFF_S = (5, 15, 60, 300, 900)   # then 900 (the cap) for good
JITTER = 0.2
PAIR_POLL_S = float(os.environ.get("VIBB_PAIR_POLL_S", "3"))
PAIR_MAX_S = float(os.environ.get("VIBB_PAIR_MAX_S", "600"))
STATE_DEBOUNCE_S = float(os.environ.get("VIBB_LINK_DEBOUNCE_S", "30"))
STATE_FLOOR_S = float(os.environ.get("VIBB_LINK_FLOOR_S", "300"))
NET_POLL_S = float(os.environ.get("VIBB_LINK_NET_POLL_S", "15"))
BUSY_POLL_S = float(os.environ.get("VIBB_LINK_BUSY_POLL_S", "30"))
HOUR_S = 3600.0                     # the link's hourly field-log line
COVER_MAX = 512 * 1024              # the server's cap on a cover PUT
# Phase 5: bookmarks. Uploads for them alone while audio plays: at most one
# per BM_UPLOAD_S. The caps are the server's (store.BM_*): one file's JSON,
# and a report's whole `bookmarks` value.
BM_UPLOAD_S = float(os.environ.get("VIBB_LINK_BM_UPLOAD_S", "600"))
BM_FILE = os.path.join(STATE_DIR, "server-bookmarks.json")   # the ack map
BM_FILE_MAX = 128 * 1024
BM_REPORT_MAX = 192 * 1024
BM_NAME_RE = re.compile(r"^(state|soloist)/[A-Za-z0-9._/-]{1,200}\.json$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
WIFI_ID_RE = re.compile(r"^[0-9a-f]{16}$")


def log(msg):
    print(f"vibbd: server link: {msg}", flush=True)


class Unlinked(Exception):
    """The server answered 401: the key is unknown or revoked."""


class LinkError(Exception):
    """The server answered something the link cannot use."""

    def __init__(self, status, what=""):
        super().__init__(f"HTTP {status}{' ' + what if what else ''}")
        self.status = status


# --- the backoff -------------------------------------------------------------

def backoff_delay(failures, rand=random.random):
    """Seconds to wait after the n-th failure in a row (n >= 1):
    5 s, 15 s, 60 s, 5 min, then 15 min for good, each +-20 %."""
    base = BACKOFF_S[min(max(1, failures), len(BACKOFF_S)) - 1]
    return base * (1 + JITTER * (2 * rand() - 1))


# --- server.json -------------------------------------------------------------

_CFG = {"key": None, "val": None}


def read_config():
    """{url, box_id, key, pwa_url, linked_at, ...} or None when the box is
    not linked (no file, unreadable, or missing a field)."""
    try:
        st = os.stat(SERVER_FILE)
    except OSError:
        _CFG["key"], _CFG["val"] = None, None
        return None
    key = (st.st_mtime_ns, st.st_ino, st.st_size)
    if _CFG["key"] != key:
        val = None
        try:
            with open(SERVER_FILE) as f:
                d = json.load(f)
            if isinstance(d, dict) and all(isinstance(d.get(k), str) and d[k]
                                           for k in ("url", "box_id", "key")):
                val = d
        except (OSError, ValueError):
            val = None
        _CFG["key"], _CFG["val"] = key, val
    return dict(_CFG["val"]) if _CFG["val"] else None


def linked():
    """Server mode: the server owns this box's library."""
    return read_config() is not None


def _write_private(path, obj):
    """0600 from creation, atomic rename (the token._write pattern)."""
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.replace(tmp, path)


def write_config(cfg):
    _write_private(SERVER_FILE, cfg)
    _CFG["key"] = None


def _load_link_state():
    """-> (version or None, retain list). retain: the targets this box
    no longer shows but keeps the offline copies of (unticked on the
    server, owner 2026-12-08) — the apply path must not prune them."""
    try:
        with open(LINK_STATE_FILE) as f:
            d = json.load(f)
        v = d.get("version")
        r = d.get("retain")
        return (v if isinstance(v, str) else None,
                _clean_retain(r))
    except (OSError, ValueError, AttributeError):
        return None, []


def _clean_retain(r):
    if not isinstance(r, list):
        return []
    return [t for t in r if isinstance(t, str) and 0 < len(t) <= 2000][:2000]


def _read_link_state():
    try:
        with open(LINK_STATE_FILE) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _write_link_state(**kw):
    """Merge `kw` into server-link.json (the other keys stay)."""
    d = _read_link_state()
    d.update(kw)
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(LINK_STATE_FILE + ".tmp", "w") as f:
            json.dump(d, f)
        os.replace(LINK_STATE_FILE + ".tmp", LINK_STATE_FILE)
    except OSError:
        pass


def _save_link_state(version, retain=()):
    _write_link_state(version=version, retain=list(retain))


KEY_RESULTS = ("applied", "removed", "own", "skipped", "failed")


def _load_sync_state():
    """4c + the Soloist key: (the settings rev the box applied, {version,
    result} of the server's key as the box took it)."""
    d = _read_link_state()
    rev = d.get("settings_rev")
    rev = rev if isinstance(rev, int) and not isinstance(rev, bool) \
        and rev >= 0 else 0
    k = d.get("soloist_key")
    if not (isinstance(k, dict) and isinstance(k.get("version"), str)
            and len(k["version"]) <= 64 and k.get("result") in KEY_RESULTS):
        k = {"version": "", "result": None}
    return rev, {"version": k["version"], "result": k["result"]}


# The targets whose offline copies the box keeps although the server's
# library no longer shows them on this box. Set from the same answer the
# library comes in, BEFORE the apply path prunes (daemon.apply_library
# reads retained()).
_RETAIN = {"targets": _load_link_state()[1]}


def retained():
    """Targets kept offline though not in this box's library (unticked)."""
    return list(_RETAIN["targets"])


def retained_usage():
    """{"count", "bytes"} of the kept copies on disk, for the state
    report (the server app shows the space). Walks only those dirs."""
    from vibb import content
    count = total = 0
    for t in retained():
        key = content.cache_key_for(t)
        if not key:
            continue
        d = os.path.join(content.CACHE_DIR, key)
        if not os.path.isdir(d):
            continue
        count += 1
        for root, _dirs, files in os.walk(d):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    pass
    return {"count": count, "bytes": total}


# --- one HTTP(S) connection ----------------------------------------------------

class Conn:
    """One kept-alive connection to the server (no handshake per poll).
    A request on a connection the server closed while idle is retried
    once on a fresh one; everything else is the caller's failure."""

    def __init__(self, url, timeout, auth=None):
        u = urllib.parse.urlsplit(url)
        self.https = u.scheme == "https"
        self.host = u.hostname
        self.port = u.port
        self.base = u.path.rstrip("/")
        self.timeout = timeout
        self.auth = auth        # "Bearer <box_id>.<key>" — never logged
        self.c = None
        self.opened = 0         # new connections (the hourly field log)

    def _open(self):
        self.opened += 1
        if self.https:
            return http.client.HTTPSConnection(
                self.host, self.port, timeout=self.timeout,
                context=ssl.create_default_context())
        return http.client.HTTPConnection(self.host, self.port,
                                          timeout=self.timeout)

    def close(self):
        if self.c is not None:
            try:
                self.c.close()
            except OSError:
                pass
        self.c = None

    def request(self, method, path, body=None, headers=None,
                ctype="application/json", timeout=None):
        """-> (status, headers dict lower-case, bytes). path is relative
        to the API prefix. timeout: this request's socket timeout (the
        long-poll's), else the connection's own."""
        h = {"Accept": "application/json"}
        if self.auth:
            h["Authorization"] = self.auth
        if body is not None:
            if not isinstance(body, (bytes, bytearray)):
                body = json.dumps(body, separators=(",", ":")).encode()
            h["Content-Type"] = ctype
        h.update(headers or {})
        full = self.base + API + path
        for attempt in (1, 2):
            reused = self.c is not None
            if self.c is None:
                self.c = self._open()
            t = self.timeout if timeout is None else timeout
            self.c.timeout = t              # used if it connects now
            if self.c.sock is not None:
                self.c.sock.settimeout(t)   # a reused connection
            try:
                self.c.request(method, full, body=body, headers=h)
                r = self.c.getresponse()
                data = r.read()
                hdrs = {k.lower(): v for k, v in r.getheaders()}
                if r.will_close:
                    self.close()
                return r.status, hdrs, data
            except (http.client.RemoteDisconnected, BrokenPipeError,
                    ConnectionResetError, http.client.CannotSendRequest):
                self.close()
                if attempt == 2 or not reused:
                    raise
            except BaseException:
                self.close()
                raise
        raise OSError("unreachable")  # pragma: no cover


def _json(data):
    try:
        return json.loads(data or b"{}")
    except ValueError:
        raise LinkError(200, "bad json")


def _image_type(data):
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return None


def _fit_cover(data):
    """A section logo for the server: JPEG/PNG under COVER_MAX, else a
    downscaled JPEG (Pillow, when the box has it), else None."""
    if _image_type(data) and len(data) <= COVER_MAX:
        return data
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data)).convert("RGB")
        im.thumbnail((300, 300))     # content._download_image's size
        out = io.BytesIO()
        im.save(out, "JPEG", quality=85)
        out = out.getvalue()
        return out if len(out) <= COVER_MAX else None
    except Exception:  # noqa: BLE001 — no Pillow, or not an image
        return None


# --- the covers the box has (state report) -------------------------------------

_SHA_CACHE = {}  # path -> ((mtime_ns, size), sha or None, fitted or None)
COVER_SRC_MAX = 16 * 1024 * 1024   # a bigger "cover" is not decoded at all


def _cover_load(path):
    """-> (sha, fitted): the sha256 of what the server gets for this cover
    file, and those bytes when they are NOT the file's own (a downscale).
    A JPEG/PNG under COVER_MAX goes as it is; a bigger one as a 300 px
    JPEG (_fit_cover, the section logos' rule). Entry covers used to be
    skipped over the cap, silently: a feed's cover.jpg written before
    content._download_image downscaled is ~600 KB, and Snipp Snapp Snute
    sat without a picture in the server app (field 2026-12-15). Cached on
    (mtime, size): the report runs every few minutes, the files rarely
    change, and only a downscale's ~30 KB is kept in memory."""
    try:
        st = os.stat(path)
    except OSError:
        return None, None
    key = (st.st_mtime_ns, st.st_size)
    hit = _SHA_CACHE.get(path)
    if hit and hit[0] == key:
        return hit[1], hit[2]
    sha = fitted = None
    if st.st_size <= COVER_SRC_MAX:
        try:
            with open(path, "rb") as f:
                raw = f.read()
            data = _fit_cover(raw)
            if data:
                sha = hashlib.sha256(data).hexdigest()
                fitted = None if data is raw else data
        except OSError:
            pass
    _SHA_CACHE[path] = (key, sha, fitted)
    return sha, fitted


def _file_sha(path):
    """sha256 of what the server gets for a cover file, else None."""
    return _cover_load(path)[0]


def _cover_bytes(path):
    """The bytes a cover PUT sends for this file, else None."""
    sha, fitted = _cover_load(path)
    if not sha:
        return None
    if fitted is not None:
        return fitted
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def entry_covers(lib=None):
    """({entry id: sha256}, {sha256: path}) for every entry whose cover is
    a file on the box."""
    lib = lib if lib is not None else _library.library_with_covers()
    covers, paths = {}, {}
    for s in lib.get("sections", []):
        for e in s.get("entries", []):
            img = e.get("image")
            if not isinstance(img, str) or not os.path.isabs(img):
                continue
            sha = _file_sha(img)
            if sha:
                covers[e["id"]] = sha
                paths[sha] = img
    return covers, paths


# --- bookmarks (phase 5) ----------------------------------------------------------

def _compact(v):
    """JSON as the request carries it (Conn.request's separators)."""
    return json.dumps(v, separators=(",", ":"))


def _soloist_store():
    return os.path.join(_backup.SOLOIST_DATA, "vibb")


def bookmark_files():
    """{name: path} of the files a linked box keeps on the server: backup's
    progress list (_progress_files - one list, so a file new to STATE_DIR
    gets one decision, not two) under their names: `state/<file>` and
    `soloist/<path in Soloist's store>`."""
    out, store = {}, _soloist_store()
    for path in _backup._progress_files():
        if os.path.dirname(path) == STATE_DIR:
            out["state/" + os.path.basename(path)] = path
            continue
        rel = os.path.relpath(path, store)
        if not rel.startswith(".."):
            out["soloist/" + rel.replace(os.sep, "/")] = path
    return out


def bookmark_name_ok(name):
    return (isinstance(name, str) and bool(BM_NAME_RE.fullmatch(name))
            and ".." not in name)


def bookmark_path(name):
    """Where a name from the server is written, or None: a bad name, a
    state file backup leaves out, or a path outside its root."""
    if not bookmark_name_ok(name):
        return None
    kind, rel = name.split("/", 1)
    if kind == "state":
        if "/" in rel or rel in _backup._STATE_EXCLUDE:
            return None
        return os.path.join(STATE_DIR, rel)
    root = os.path.realpath(_soloist_store())
    path = os.path.realpath(os.path.join(root, rel))
    return path if path.startswith(root + os.sep) else None


_BM_SHA = {}   # path -> ((mtime_ns, size), sha256 of the file)


def _bm_sha(path):
    """-> (sha256 of the file, its mtime) or None. Cached on (mtime_ns,
    size): an unchanged file is not read again every report."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (st.st_mtime_ns, st.st_size)
    hit = _BM_SHA.get(path)
    if hit and hit[0] == key:
        return hit[1], st.st_mtime
    try:
        with open(path, "rb") as f:
            sha = hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None
    _BM_SHA[path] = (key, sha)
    return sha, st.st_mtime


def _load_bm(box_id):
    """The ack map {box, ack: {name: sha}, full}: what the server said it
    stored. Another box id (a new link), or no readable file (a reset):
    empty, and `full` owed."""
    try:
        with open(BM_FILE) as f:
            d = json.load(f)
        ack = d.get("ack")
        if d.get("box") == box_id and isinstance(ack, dict) \
                and isinstance(d.get("full"), bool):
            return {"box": box_id, "full": d["full"],
                    "ack": {k: v for k, v in ack.items()
                            if isinstance(k, str) and isinstance(v, str)}}
    except (OSError, ValueError, AttributeError):
        pass
    return {"box": box_id, "ack": {}, "full": True}


def _save_bm(bm):
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(BM_FILE + ".tmp", "w") as f:
            json.dump(bm, f)
        os.replace(BM_FILE + ".tmp", BM_FILE)
    except OSError:
        pass


# --- the link -------------------------------------------------------------------

class Link:
    """The link thread's state and loop. `apply(lib)` is the daemon's
    apply path (the one PUT /library uses); `net_ok()` says the box is on
    a network and not in hotspot; `report()` gives the state report minus
    library_version and covers; `busy()` is library.BUSY_CHECK's answer;
    `save_wifi(ssid, password, hidden)` saves a network profile (the
    daemon's, AM-188: {"ok", "known"?}, None = busy) — without it the
    link asks for no networks.

    Phase 4c: `load_settings()` / `apply_settings(changes)` are sysinfo's
    load_settings / update_settings (without them the link asks for no
    settings); `engine_busy()` says Spotify plays or the radio is busy
    (engine restarts wait). The Soloist key: `soloist_engine()` says the
    engine is soloist, `soloist_configure(key)` is POST /soloist/configure's
    code ("" removes) and returns its HTTP status, `soloist_has_key()`
    says a key file is there (without soloist_configure the link asks for
    no key).

    Phase 5: `playing()` says audio plays (bookmarks change every ~30 s
    then, and their uploads are capped at one per BM_UPLOAD_S)."""

    def __init__(self, apply, net_ok, report, busy=None, server_url=None,
                 save_wifi=None, ops=None, live_status=None,
                 a2dp_active=None, load_settings=None, apply_settings=None,
                 engine_busy=None, soloist_engine=None,
                 soloist_configure=None, soloist_has_key=None,
                 playing=None):
        self.apply = apply
        self.net_ok = net_ok
        self.report = report
        self.busy = busy or _library._busy
        self.server_url = server_url or (lambda: "")
        self.save_wifi = save_wifi
        self._wifi = ([], "")       # AM-188: the last wait's (ids, version)
        self.load_settings = load_settings
        self.apply_settings = apply_settings
        self.engine_busy = engine_busy or (lambda: False)
        self.soloist_engine = soloist_engine or (lambda: False)
        self.soloist_configure = soloist_configure
        self.soloist_has_key = soloist_has_key or (lambda: False)
        # 4c: the rev applied (persisted), the one the last wait named,
        # the last GET settings (rev, values) not yet fully applied
        self._settings_applied, self._key = _load_sync_state()
        self._settings_seen = self._settings_applied
        self._settings_got = None
        self._settings_held = None  # the rev whose held keys were logged
        self._key_seen = self._key["version"]
        self.kicked = threading.Event()
        self.state = "standalone"
        self.last_ok = None
        self.version = _load_link_state()[0]
        self.failures = 0
        self.conn = None
        self._conn_key = None
        self._fresh = True          # a (re)connect: sync + report first
        self._force_state = False
        self._sweep = False
        self._status_key = None     # library_status() as last sent
        self._changed_at = None
        self._state_at = 0.0        # monotonic, last report sent
        self._cover_paths = {}
        self.pairing = None
        self.listings = None        # AM-183: vibb.listings.BoxListings
        self._listing_map = None    # the last wait's (listings, l)
        # phase 4a: remote control (None = the wait never says c=1)
        self.remote = (_remote.Remote(ops, live_status, a2dp_active,
                                      conn=Conn)
                       if ops else None)
        self._covers_owed = False   # cover PUTs that met BUSY: next report
        self._art_owed = False      # section pictures that met BUSY
        self._hour = {"at": time.monotonic(), "waits": [], "fail": 0,
                      "opened": 0}
        # phase 5: the ack map (loaded per box id), {name: sha} the box
        # will not send again until the file changes (too big, not JSON,
        # or not taken by the server), the last report that carried them,
        # what the report being sent carries, and whether this server
        # keeps bookmarks at all (an older one answers no bookmarks_ack)
        self.playing = playing or (lambda: False)
        self._bm = None
        self._bm_skip = {}
        self._bm_at = time.monotonic()
        self._bm_sent = None
        self._bm_server = True

    # -- helpers ---------------------------------------------------------------

    def kick(self):
        self.kicked.set()

    def _sleep(self, s):
        """Wait s seconds, or until kicked (unlink, pairing, settings)."""
        if self.kicked.wait(s):
            self.kicked.clear()

    def _close(self):
        if self.conn is not None:
            self.conn.close()
            self._hour["opened"] += self.conn.opened
        self.conn, self._conn_key, self._fresh = None, None, True
        self._bm_server = True      # a new connection asks again

    def _conn_for(self, cfg):
        key = (cfg["url"], cfg["box_id"], cfg["key"])
        if self._conn_key != key:
            self._close()
            self.conn = Conn(cfg["url"], REQ_TIMEOUT_S,
                             auth=f"Bearer {cfg['box_id']}.{cfg['key']}")
            self._conn_key = key
            if self.remote is not None:
                self.remote.bind(cfg["url"],
                                 f"Bearer {cfg['box_id']}.{cfg['key']}")
        return self.conn

    _req_at = None
    _req_what = None
    _bm_sent = None     # phase 5: the bookmarks the report being sent carries

    def _req(self, method, path, body=None, headers=None, ok=(200,),
             ctype="application/json", timeout=None):
        self._req_at, self._req_what = time.monotonic(), path.split("?")[0]
        st, hdrs, data = self.conn.request(method, path, body, headers,
                                           ctype=ctype, timeout=timeout)
        if st == 401:
            raise Unlinked()
        if st not in ok:
            raise LinkError(st, f"{method} {path.split('?')[0]}")
        return st, hdrs, data

    def _quiet(self):
        """Hold while audio needs the radio (library.BUSY_CHECK). Only the
        first-link import uses it now (it runs once); covers are owed
        instead (phase 4a). Returns False when the box got unlinked
        meanwhile."""
        while self._busy_now():
            self._sleep(BUSY_POLL_S)
            if not linked():
                return False
        return True

    def _busy_now(self):
        try:
            return bool(self.busy())
        except Exception:  # noqa: BLE001 — a broken check never stalls
            return False

    # -- the loop --------------------------------------------------------------

    def run(self):
        while True:
            try:
                self.cycle()
            except Exception as e:  # noqa: BLE001 — the thread must live
                log(f"unexpected {e.__class__.__name__}")
                self._close()
                self._sleep(60)

    def cycle(self):
        """One turn: idle when unlinked or off-network, else one long-poll
        and whatever it brings. Returns what it did, for the tests."""
        cfg = read_config()
        if cfg is None:
            self._close()
            self.state = "unlinked" if self.server_url() else "standalone"
            self.kicked.wait()      # until a pairing, a setting, an unlink
            self.kicked.clear()
            return "idle"
        if not self.net_ok():
            # never wakes Wi-Fi: wait for the network the box has anyway
            if self.conn is not None:
                self._close()
            if self.remote is not None:
                self.remote.lease(0)     # no pushes off-network / in hotspot
            self.state = "offline"
            self._sleep(NET_POLL_S)
            return "offline"
        self._conn_for(cfg)
        try:
            if self._fresh:
                if not cfg.get("imported"):
                    self.migrate(cfg)
                    if not linked():
                        return "idle"     # unlinked while it waited
                if cfg.get("restore_bookmarks"):
                    self.restore_bookmarks(cfg)     # phase 5: replaced a box
                    if not linked():
                        return "idle"
                self.sync_library()
                self.send_state()
                self._fresh = False
                self._ok()
            v = self.wait()
            if v != self.version:
                self.sync_library()
            elif self._art_owed and not self._busy_now():
                self.sync_library(force=True)   # the pictures left out
            self.sync_listings()
            self.sync_wifi()
            self.sync_settings()            # 4c
            self.sync_soloist_key()
            if self._state_due():
                self.send_state()
            self._ok()
            return "ok"
        except Unlinked:
            self.revoke()
            return "revoked"
        except (OSError, http.client.HTTPException, LinkError,
                ValueError) as e:
            ran = time.monotonic() - self._req_at if self._req_at else 0.0
            self._close()
            self.failures += 1
            self._hour["fail"] += 1
            delay = backoff_delay(self.failures)
            self.state = "retrying"
            log(f"{e.__class__.__name__}"
                + (f" ({e})" if isinstance(e, LinkError) else "")
                + f" in {self._req_what or 'a request'} after {ran:.1f} s"
                + f" — retry in {delay:.0f} s (failure {self.failures})")
            self._hour_line()
            self._sleep(delay)
            return "retry"

    def _hour_line(self, now=None):
        """The 24 h field log: one line an hour - the waits (count,
        median and shortest seconds), failures, new connections."""
        now = time.monotonic() if now is None else now
        h = self._hour
        if now - h["at"] < HOUR_S:
            return None
        live = self.conn.opened if self.conn is not None else 0
        d = sorted(h["waits"])
        line = (f"last hour {len(d)} waits"
                + (f" (median {d[len(d) // 2]:.1f} s, shortest {d[0]:.1f} s)"
                   if d else "")
                + f", {h['fail']} failures, "
                + f"{h['opened'] + live} new connections")
        # the open connection's count so far belongs to this hour
        self._hour = {"at": now, "waits": [], "fail": 0, "opened": -live}
        log(line)
        return line

    def _ok(self):
        if self.failures:
            log("back up")
        self.failures = 0
        self.last_ok = time.time()
        self.state = "linked"

    def wait(self):
        v = urllib.parse.quote(self.version or "", safe="")
        lv = self._box_listings().lv or ""
        # AM-188: w = the wifi_version of the last answer. A network that
        # could not be saved yet (another Wi-Fi operation ran) keeps it
        # the same, so the wait is held and the next turn tries again
        w = ("&w=" + urllib.parse.quote(self._wifi[1], safe="")
             if self.save_wifi else "")
        # 4c: s = the settings rev, k = the Soloist key version the last
        # answer named (the same while an apply is held back: the wait
        # is held, and the next turn tries again)
        if self._settings_on():
            w += f"&s={self._settings_seen}"
        if self.soloist_configure is not None:
            w += "&k=" + urllib.parse.quote(self._key_seen, safe="")
        c = "&c=1" if self.remote is not None else ""   # phase 4a
        t0 = time.monotonic()
        _st, _h, data = self._req(
            "GET", f"wait?v={v}&l={urllib.parse.quote(lv, safe='')}"
            f"&t={WAIT_S:g}{w}{c}", timeout=WAIT_S + SLACK_S)
        if len(self._hour["waits"]) < 2000:
            self._hour["waits"].append(time.monotonic() - t0)
        self._hour_line()
        d = _json(data)
        ver = d.get("version")
        if not isinstance(ver, str):
            raise LinkError(200, "wait: no version")
        if self.remote is not None:
            # first: the commands run while this thread goes on with the
            # library, listings and Wi-Fi this answer may also bring
            self.remote.submit(d.get("cmds"))
            self.remote.lease(d.get("watch"))
        # AM-183: a server without listings leaves the box listing itself
        self._listing_map = ((d["listings"], d.get("listings_version"))
                             if isinstance(d.get("listings"), dict) else None)
        ids, wv = d.get("wifi"), d.get("wifi_version")
        self._wifi = (
            [i for i in ids if isinstance(i, str) and WIFI_ID_RE.match(i)][:20]
            if isinstance(ids, list) else [],
            wv if isinstance(wv, str) and len(wv) <= 64 else "")
        sr, kv = d.get("settings_rev"), d.get("soloist_key_version")
        if isinstance(sr, int) and not isinstance(sr, bool) and sr >= 0:
            self._settings_seen = sr
        if isinstance(kv, str) and len(kv) <= 64:
            self._key_seen = kv
        return ver

    # -- settings as desired state (phase 4c) ------------------------------------

    def _settings_on(self):
        return self.load_settings is not None \
            and self.apply_settings is not None

    def _engine_busy_now(self):
        try:
            return bool(self.engine_busy()) or self._busy_now()
        except Exception:  # noqa: BLE001 — cannot tell: hold the restart
            return True

    def synced_settings(self):
        """The synced keys' values on the box (never server_url)."""
        try:
            s = self.load_settings() or {}
        except Exception:  # noqa: BLE001
            return {}
        return {k: s[k] for k in settingspec.SYNCED if k in s}

    def sync_settings(self):
        """The last wait named a settings rev the box has not applied:
        GET settings -> the keys that differ -> apply_settings. A value
        the box's own table refuses is skipped and logged. Engine-
        restarting keys wait while Spotify plays or the radio is busy;
        the applied rev then stays, so the server does not adopt the old
        value back. -> the keys applied, or None when nothing was due."""
        if not self._settings_on():
            return None
        rev = self._settings_seen
        if rev <= 0 or rev == self._settings_applied:
            return None
        if self._settings_got is None or self._settings_got[0] != rev:
            _st, _h, data = self._req("GET", "settings")
            d = _json(data)
            r, vals = d.get("rev"), d.get("values")
            if not isinstance(r, int) or isinstance(r, bool) or r < 0 \
                    or not isinstance(vals, dict):
                raise LinkError(200, "settings: bad shape")
            self._settings_got = (r, vals)
        r, vals = self._settings_got
        local = self.synced_settings()
        diff = {}
        for k, v in vals.items():
            if k not in settingspec.SYNCED:
                log(f"settings: {str(k)[:40]!r} from the server refused "
                    "(not a synced key)")
                continue
            try:
                v = settingspec.check(k, v)
            except ValueError:
                log(f"settings: {k} from the server refused (bad value)")
                continue
            if local.get(k) != v:
                diff[k] = v
        held = sorted(k for k in diff if k in settingspec.RESTARTS_ENGINE)
        if held and self._engine_busy_now():
            for k in held:
                diff.pop(k)
        else:
            held = []
        if diff:
            try:
                self.apply_settings(diff)
            except Exception as e:  # noqa: BLE001 — the next turn retries
                log(f"settings rev {r}: not applied ({e.__class__.__name__})")
                return None
        if not held:
            self._settings_applied = self._settings_seen = r
            self._settings_got = None
            _write_link_state(settings_rev=r)
        if diff or not held:
            self._force_state = True      # the server app sees it at once
        if diff or not held or self._settings_held != r:
            log(f"settings rev {r}: " + (", ".join(sorted(diff))
                                         or "nothing new")
                + (f" — {', '.join(held)} wait for Spotify to stop" if held
                   else " applied"))
        self._settings_held = r if held else None
        return sorted(diff)

    # -- the Soloist key (owner 2026-12-08) ----------------------------------

    def _set_key(self, version, result):
        self._key = {"version": version, "result": result}
        self._key_seen = version
        _write_link_state(soloist_key=dict(self._key))
        self._force_state = True

    def sync_soloist_key(self):
        """The last wait named a key version the box has not handled. A
        box with another engine records "skipped" and fetches nothing. A
        Soloist box waits while Spotify plays or the radio is busy (the
        engine restarts), then GET soloist/key -> soloist_configure: a
        key -> "applied"; a removal takes off only a key that came from
        the server ("removed"), a key set on the box stays ("own").
        -> the result, or None when nothing was due."""
        if self.soloist_configure is None:
            return None
        v = self._key_seen
        if v == self._key["version"]:
            return None
        if not v:                       # the server holds none at all
            self._key = {"version": "", "result": None}
            _write_link_state(soloist_key=None)
            return None
        if not self.soloist_engine():
            self._set_key(v, "skipped")
            log(f"soloist key {v}: skipped (not a Soloist box)")
            return "skipped"
        if self._engine_busy_now():
            return None                 # the next turn tries again
        st, _h, data = self._req("GET", "soloist/key", ok=(200, 409))
        if st == 409:
            self._set_key(v, "skipped")
            log(f"soloist key {v}: skipped (the server says not Soloist)")
            return "skipped"
        d = _json(data)
        ver, key = d.get("version"), d.get("api_key")
        data = d = None
        if not isinstance(ver, str) or not ver or len(ver) > 64 \
                or not (key is None or isinstance(key, str)):
            key = None
            raise LinkError(200, "soloist/key: bad shape")
        try:
            if key:
                result = ("applied" if self.soloist_configure(key) == 202
                          else "failed")
            elif not self.soloist_has_key():
                result = "removed"          # nothing there to take off
            elif self._key["result"] == "applied":
                result = ("removed" if self.soloist_configure("") == 202
                          else "failed")
            else:
                result = "own"              # the box's own key stays
        except Exception as e:  # noqa: BLE001 — its text is not logged
            result = "failed"
            log(f"soloist key {ver}: {e.__class__.__name__}")
        key = None
        # a failure is recorded too (no retry loop that fetches the key
        # every turn): the app shows it; setting the key again retries
        self._set_key(ver, result)
        log(f"soloist key {ver}: {result}")
        return result

    def note_soloist_key_local(self):
        """POST /soloist/configure on the box itself: from now on the key
        is the box's own (a removal on the server leaves it)."""
        if self._key["version"] and self._key["result"] != "skipped":
            self._set_key(self._key["version"], "own")

    def sync_wifi(self):
        """AM-188: each network the last wait named -> GET wifi/<id> ->
        save_wifi -> POST wifi/<id> {ok}. Saving twice (a confirm lost on
        the way) updates the same profile. Busy (None): no confirm, the
        next turn tries again. -> the ids confirmed."""
        if self.save_wifi is None:
            return []
        done = []
        for wid in self._wifi[0]:
            st, _h, data = self._req("GET", f"wifi/{wid}", ok=(200, 404))
            if st == 404:
                continue                  # taken back, or saved already
            item = _json(data)
            ssid, hidden = item.get("ssid"), item.get("hidden")
            pw = item.get("password")
            if isinstance(ssid, str) and 1 <= len(ssid.encode()) <= 32 \
                    and ssid.isprintable() and isinstance(hidden, bool) \
                    and (pw is None or isinstance(pw, str)):
                try:
                    r = self.save_wifi(ssid, pw or None, hidden)
                except Exception:  # noqa: BLE001 — its text may hold argv
                    r = {"ok": False}
                if r is None:
                    continue              # another Wi-Fi operation: later
                ok = bool(r.get("ok") or r.get("known"))
            else:
                ok = False
            item = pw = None
            self._req("POST", f"wifi/{wid}", {"ok": ok}, ok=(200, 404))
            log(f"wifi {wid}: {'saved' if ok else 'could not be saved'}")
            if ok:
                self._force_state = True  # the server app shows it at once
            done.append(wid)
        return done

    def _box_listings(self):
        if self.listings is None:
            self.listings = _listings.BoxListings(
                get=lambda p: (lambda r: (r[0], r[2]))(
                    self._req("GET", p, ok=(200, 404))),
                busy=self._busy_now, wake=_library.wake_sync_for,
                library=_library.load_library)
        return self.listings

    def sync_listings(self):
        """AM-183: the listings the last wait named -> CACHE_DIR."""
        if self._listing_map is None:
            return []
        listings, lv = self._listing_map
        return self._box_listings().apply(listings, lv)

    def sync_library(self, force=False):
        """GET library (If-None-Match) -> covers -> the apply path.
        force: once more although the version is the same - the section
        pictures left out while the radio was busy (phase 4a)."""
        hdrs = {"If-None-Match": f'"{self.version}"'} \
            if self.version and not force else {}
        st, _h, data = self._req("GET", "library", headers=hdrs, ok=(200, 304))
        if st == 304:
            return False
        doc = _json(data)
        ver, lib = doc.get("version"), doc.get("library")
        if not isinstance(ver, str) or not isinstance(lib, dict):
            raise LinkError(200, "library: bad shape")
        if ver == self.version and not force:
            return False
        self._art_owed = False
        lib = self.fetch_section_covers(lib)
        if lib is None:
            return False                       # unlinked while waiting
        retain = _clean_retain(lib.pop("retain", None))
        _RETAIN["targets"] = retain            # before the apply prunes
        applied = self.apply(lib)
        self.version = ver
        _save_link_state(ver, retain)
        self._prune_server_art(applied if isinstance(applied, dict) else lib)
        self._force_state = True               # tell the server we have it
        n = sum(len(s.get("entries") or []) for s in lib.get("sections", []))
        log(f"library {ver} applied ({n} entries)")
        return True

    def fetch_section_covers(self, lib):
        """`cover:<sha>` section images -> files in ART_DIR (downloaded
        once, hash checked), `image` rewritten to the file. While audio
        needs the radio a missing picture is left out (the section shows
        without it) and fetched later: `_art_owed` (phase 4a - the wait
        must not stall behind it)."""
        for sec in lib.get("sections", []):
            img = sec.get("image")
            if not isinstance(img, str) or not img.startswith("cover:"):
                continue
            sha = img[len("cover:"):]
            if not SHA_RE.match(sha):
                sec.pop("image", None)
                continue
            path = os.path.join(ART_DIR, f"server-{sha}.jpg")
            if not os.path.exists(path):
                if self._busy_now():
                    sec.pop("image", None)
                    self._art_owed = True
                    continue
                st, _h, data = self._req("GET", f"covers/{sha}",
                                         ok=(200, 404))
                if st == 404 or hashlib.sha256(data).hexdigest() != sha:
                    log(f"section {sec.get('id')}: cover {sha[:12]} "
                        + ("missing" if st == 404 else "hash mismatch"))
                    sec.pop("image", None)
                    continue
                os.makedirs(ART_DIR, exist_ok=True)
                with open(path + ".tmp", "wb") as f:
                    f.write(data)
                os.replace(path + ".tmp", path)
            sec["image"] = path
        return lib

    def _prune_server_art(self, lib):
        keep = {s.get("image") for s in lib.get("sections", [])}
        try:
            names = os.listdir(ART_DIR)
        except OSError:
            return
        for n in names:
            p = os.path.join(ART_DIR, n)
            if n.startswith("server-") and n.endswith(".jpg") and p not in keep:
                try:
                    os.remove(p)
                except OSError:
                    pass

    # -- the state report ------------------------------------------------------

    def note_sweep(self):
        self._sweep = True

    def _status_now(self):
        try:
            st = _library.library_status()
        except Exception:  # noqa: BLE001
            return None
        return json.dumps(st, sort_keys=True)

    def _state_due(self, now=None):
        now = time.monotonic() if now is None else now
        if self._force_state or self._sweep:
            return True
        if self._covers_owed and not self._busy_now():
            return True             # covers that met BUSY (phase 4a)
        if now - self._state_at >= STATE_FLOOR_S:
            return True
        if self._bm_due(now):
            return True             # phase 5: a bookmark file changed
        key = self._status_now()
        if key is not None and key != self._status_key:
            if self._changed_at is None:
                self._changed_at = now
            return now - self._changed_at >= STATE_DEBOUNCE_S
        self._changed_at = None
        return False

    def build_state(self):
        rep = dict(self.report() or {})
        rep["library_version"] = self.version
        covers, self._cover_paths = entry_covers()
        rep["covers"] = covers
        # 4c: the synced keys as they are on the box, and the server rev
        # they build on (the server adopts the box's own edits by it)
        rep["settings"] = ({"base_rev": self._settings_applied,
                            "values": self.synced_settings()}
                           if self._settings_on() else None)
        # the server's Soloist key: only its version and how it was taken
        rep["soloist_key"] = (dict(self._key) if self._key["version"]
                              and self._key["result"] else None)
        # phase 5: the bookmark files the server lacks (null: none, or BUSY)
        rep["bookmarks"] = self.build_bookmarks()
        return rep

    def send_state(self):
        rep = self.build_state()
        _st, _h, data = self._req("POST", "state", rep)
        self._state_at = time.monotonic()
        self._status_key = json.dumps(rep.get("status"), sort_keys=True)
        self._changed_at = None
        self._force_state = self._sweep = False
        ans = _json(data)
        self._bm_acked(ans)
        need = ans.get("need") or []
        self._covers_owed = False
        for sha in need[:50]:
            path = self._cover_paths.get(sha) if isinstance(sha, str) else None
            if not path:
                continue
            if self._busy_now():
                # never a cover over A2DP, and never a stalled wait: the
                # next report when the radio is free asks again
                self._covers_owed = True
                return
            raw = _cover_bytes(path)           # downscaled when too big
            if not raw or hashlib.sha256(raw).hexdigest() != sha:
                continue                       # changed since the report
            self._req("PUT", f"covers/{sha}", raw, ok=(200, 201, 204),
                      ctype=_image_type(raw) or "image/jpeg")

    # -- bookmarks (phase 5) -----------------------------------------------------

    def _bm_state(self):
        cfg = read_config()
        if cfg is None:
            return None
        if self._bm is None or self._bm["box"] != cfg["box_id"]:
            self._bm = _load_bm(cfg["box_id"])
            self._bm_skip = {}
        return self._bm

    def _bm_skipped(self, name, sha, why):
        if self._bm_skip.get(name) != sha:
            log(f"bookmarks: {name} not sent ({why})")
        self._bm_skip[name] = sha

    def _bm_pending(self):
        """-> ([(mtime, name, path, sha)] of the files the server has not
        acknowledged as they are now, [names] gone since they were), or
        None when there is no link."""
        bm = self._bm_state()
        if bm is None:
            return None
        files, changed = bookmark_files(), []
        for name, path in sorted(files.items()):
            if not bookmark_name_ok(name):
                self._bm_skipped(name, "", "a name the server refuses")
                continue
            got = _bm_sha(path)
            if got is None:
                continue
            sha, mtime = got
            if bm["ack"].get(name) == sha or self._bm_skip.get(name) == sha:
                continue
            changed.append((mtime, name, path, sha))
        gone = sorted(n for n in bm["ack"] if n not in files)
        return changed, gone

    def _bm_due(self, now):
        """A report for the bookmarks' sake: never while BUSY; while
        audio plays at most one per BM_UPLOAD_S; else once the newest
        change is STATE_DEBOUNCE_S old (a pause or a stop, settled)."""
        if not self._bm_server:
            return False
        got = self._bm_pending()
        if got is None:
            return False
        changed, gone = got
        if not changed and not gone and not self._bm["full"]:
            return False
        if self._busy_now():
            return False
        try:
            playing = bool(self.playing())
        except Exception:  # noqa: BLE001 — cannot tell: the cap holds
            playing = True
        if playing:
            return now - self._bm_at >= BM_UPLOAD_S
        age = time.time() - max([c[0] for c in changed] or [0])
        return age >= STATE_DEBOUNCE_S or age < 0

    def build_bookmarks(self):
        """The report's `bookmarks`: the files the server has not
        acknowledged, oldest change first, up to BM_REPORT_MAX (the rest
        go next report); `gone`; `full` once after a link or an ack reset,
        only when every file fits in this one report (else the sweep is
        dropped, logged). None: nothing to send, BUSY, or a server that
        keeps no bookmarks."""
        self._bm_sent = None
        if not self._bm_server:
            return None
        got = self._bm_pending()
        if got is None:
            return None
        changed, gone = got
        bm = self._bm
        if (not changed and not gone and not bm["full"]) or self._busy_now():
            return None
        out = {"files": {}, "gone": gone, "full": False}
        size, more = len(_compact(out)), False
        for _mtime, name, path, sha in sorted(changed):
            try:
                with open(path, "rb") as f:
                    raw = f.read()
                data = json.loads(raw)
            except (OSError, ValueError):
                self._bm_skipped(name, sha, "not JSON")
                continue
            if hashlib.sha256(raw).hexdigest() != sha:
                continue                    # changed since: the next report
            if not isinstance(data, (dict, list)):
                self._bm_skipped(name, sha, "not a JSON object")
                continue
            if len(_compact(data)) > BM_FILE_MAX:
                self._bm_skipped(name, sha, f"over {BM_FILE_MAX} bytes")
                continue
            item = {"sha": sha, "data": data}
            n = len(_compact(item)) + len(_compact(name)) + 2   # "name":..,
            if size + n > BM_REPORT_MAX:
                more = True
                break
            out["files"][name] = item
            size += n
        if bm["full"]:
            if more:
                bm["full"] = False
                _save_bm(bm)
                log("bookmarks: too many to send at once - sent in parts, "
                    "no full sweep")
            else:
                out["full"] = True
        if not out["files"] and not out["gone"] and not out["full"]:
            return None
        self._bm_sent = out
        return out

    def _bm_acked(self, ans):
        """The POST state answer's `bookmarks_ack` -> the ack map. A sent
        file the server did not take is not sent again until it changes;
        an answer without the key: this server keeps no bookmarks."""
        sent, self._bm_sent = self._bm_sent, None
        if sent is None:
            return
        self._bm_at = time.monotonic()
        ack = ans.get("bookmarks_ack")
        if not isinstance(ack, dict):
            self._bm_server = False
            log("bookmarks: this server keeps none (no bookmarks_ack)")
            return
        bm = self._bm
        for name, item in sent["files"].items():
            if ack.get(name) == item["sha"]:
                bm["ack"][name] = item["sha"]
            else:
                self._bm_skipped(name, item["sha"], "the server refused it")
        for name in sent["gone"]:
            bm["ack"].pop(name, None)
        if sent["full"]:
            bm["full"] = False
        _save_bm(bm)
        if sent["files"] or sent["gone"]:
            log(f"bookmarks: {len(ack)} stored on the server"
                + (f", {len(sent['gone'])} gone" if sent["gone"] else "")
                + (" (full)" if sent["full"] else ""))

    def restore_bookmarks(self, cfg):
        """After a link that REPLACED a box: GET bookmarks -> each file this
        box does not have, written atomically (never over one it has); a
        bad name or a value that is not a JSON object is skipped, logged
        by name. Then the ack map starts empty with `full` owed. Waits
        while BUSY (once, like the import)."""
        if not self._quiet():
            return
        _st, _h, data = self._req("GET", "bookmarks")
        files = _json(data).get("files")
        data = None
        if not isinstance(files, dict):
            raise LinkError(200, "bookmarks: bad shape")
        wrote = have = bad = 0
        for name, val in sorted(files.items()):
            path = bookmark_path(name)
            if path is None or not isinstance(val, (dict, list)):
                bad += 1
                log(f"bookmarks: {str(name)[:120]!r} from the server skipped "
                    + ("(bad name)" if path is None else "(not JSON)"))
                continue
            if os.path.lexists(path):
                have += 1
                continue
            try:
                owner = _backup._target_owner(path)
                _backup._makedirs_owned(os.path.dirname(path), owner)
                tmp = path + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(val, f)
                    f.flush()
                    os.fsync(f.fileno())
                if owner:
                    try:
                        os.chown(tmp, *owner)
                    except OSError:
                        pass
                os.replace(tmp, path)
                wrote += 1
            except OSError as e:
                bad += 1
                log(f"bookmarks: {name} not written ({e.__class__.__name__})")
        files = None
        new = read_config() or cfg
        new.pop("restore_bookmarks", None)
        write_config(new)
        self._bm = {"box": new["box_id"], "ack": {}, "full": True}
        self._bm_skip = {}
        _save_bm(self._bm)
        log(f"bookmarks from the replaced box: {wrote} written, {have} "
            "kept (already here)" + (f", {bad} skipped" if bad else ""))

    # -- first link ------------------------------------------------------------

    def migrate(self, cfg):
        """The box's own library goes to the server, once: section logos
        PUT as covers first, then `POST import` with the images as
        `cover:<sha>`, plus the Spotify API credentials when the box has
        them. library.json is kept as library.json.pre-server."""
        lib_file = _library.LIB_FILE
        pre = lib_file + ".pre-server"
        if os.path.exists(lib_file) and not os.path.exists(pre):
            shutil.copy2(lib_file, pre)
        lib = _library.load_library()
        for sec in lib.get("sections", []):
            img = sec.get("image")
            if not isinstance(img, str) or not os.path.isabs(img):
                continue
            try:
                with open(img, "rb") as f:
                    raw = _fit_cover(f.read())
            except OSError:
                raw = None
            if raw is None:
                log(f"section {sec['id']}: logo not sent (unreadable or too big)")
                sec.pop("image", None)
                continue
            sha = hashlib.sha256(raw).hexdigest()
            if not self._quiet():
                return
            self._req("PUT", f"covers/{sha}", raw, ok=(200, 201, 204),
                      ctype=_image_type(raw) or "image/jpeg")
            sec["image"] = f"cover:{sha}"
        body = {"library": lib}
        creds = spotify_web.credentials()
        if creds:
            body["spotify_api"] = {"client_id": creds[0],
                                   "client_secret": creds[1]}
        if not self._quiet():
            return
        st, _h, _d = self._req("POST", "import", body, ok=(200, 409))
        cfg = read_config() or cfg
        cfg["imported"] = True
        write_config(cfg)
        n = sum(len(s["entries"]) for s in lib["sections"])
        log(f"first link: library imported ({n} entries)"
            if st == 200 else "first link: the server already had this box")

    # -- unlinking -------------------------------------------------------------

    def _forget_sync(self):
        """Unlinked: the settings and the Soloist key stay as they are on
        the box; only what the link knew of a server's revs goes."""
        self._settings_applied = self._settings_seen = 0
        self._settings_got = None
        self._key = {"version": "", "result": None}
        self._key_seen = ""
        _write_link_state(settings_rev=0, soloist_key=None)
        self._bm, self._bm_skip, self._bm_sent = None, {}, None

    def revoke(self):
        """401: the server forgot this box. Keep the file for the record
        (`.revoked`), go standalone — the library stays as last mirrored."""
        try:
            os.replace(SERVER_FILE, SERVER_FILE + ".revoked")
        except OSError:
            pass
        _CFG["key"] = None
        _listings.forget()
        self.listings = self._listing_map = None
        self._wifi = ([], "")
        if self.remote is not None:
            self.remote.reset()
        self._forget_sync()
        self._close()
        self.failures = 0
        self.state = "revoked"
        log("the server does not know this box any more — standalone")

    def unlink(self):
        """The box's own unlink (POST /server/unlink). The server side is
        the PWA's business."""
        try:
            os.remove(SERVER_FILE)
        except FileNotFoundError:
            pass
        _CFG["key"] = None
        _listings.forget()
        self.listings = self._listing_map = None
        self._wifi = ([], "")
        if self.remote is not None:
            self.remote.reset()
        self._forget_sync()
        self.state = "unlinked"
        self.kick()          # the thread closes its connection and idles
        log("unlinked on the box — standalone")


# --- pairing ---------------------------------------------------------------------

def secret_hash(s):
    return hashlib.sha256(s.encode()).hexdigest()


class Pairing:
    """One pairing attempt: `pair/start`, then a poll every PAIR_POLL_S
    for PAIR_MAX_S. state: waiting | linked | expired | refused | failed
    | cancelled."""

    def __init__(self, url, secret, name, host, on_linked=None):
        self.url = url.rstrip("/")
        self.secret = secret      # never logged
        self.name, self.host = name, host
        self.on_linked = on_linked
        self.state = "starting"
        self.pair_id = None
        self.pwa_url = None
        self.cancelled = threading.Event()
        self.conn = Conn(self.url, 15)

    def start(self):
        """pair/start -> {pair_id, pwa_url, expires_in}. Raises LinkError
        (the server's answer) or OSError (unreachable)."""
        st, _h, data = self.conn.request(
            "POST", "pair/start",
            {"name": self.name, "host": self.host,
             "h": secret_hash(self.secret)})
        if st != 200:
            self.conn.close()
            self.state = "failed"
            raise LinkError(st, "pair/start")
        d = _json(data)
        if not isinstance(d.get("pair_id"), str) or \
                not re.match(r"^[A-Za-z0-9_-]{1,64}$", d["pair_id"]):
            self.conn.close()
            self.state = "failed"
            raise LinkError(st, "pair/start: bad pair_id")
        self.pair_id = d["pair_id"]
        self.pwa_url = str(d.get("pwa_url") or "").rstrip("/")
        self.state = "waiting"
        log(f"pairing {self.pair_id} started — waiting for approval")
        threading.Thread(target=self.poll, daemon=True).start()
        return {"pair_id": self.pair_id, "pwa_url": self.pwa_url,
                "expires_in": d.get("expires_in", int(PAIR_MAX_S))}

    def cancel(self):
        if self.state == "waiting":
            self.state = "cancelled"
        self.cancelled.set()

    def poll(self):
        deadline = time.monotonic() + PAIR_MAX_S
        q = urllib.parse.urlencode({"proof": self.secret})
        try:
            while time.monotonic() < deadline:
                if self.cancelled.wait(PAIR_POLL_S):
                    return
                try:
                    st, _h, data = self.conn.request(
                        "GET", f"pair/{self.pair_id}?{q}")
                except (OSError, http.client.HTTPException):
                    continue          # a blip: the next poll tries again
                if st == 202:
                    continue
                if st == 200:
                    d = _json(data)
                    if not (isinstance(d.get("box_id"), str)
                            and isinstance(d.get("key"), str)
                            and d["box_id"] and d["key"]):
                        self.state = "failed"
                        return
                    cfg = {"url": self.url, "box_id": d["box_id"],
                           "key": d["key"], "pwa_url": self.pwa_url,
                           "linked_at": int(time.time())}
                    if d.get("replaced") is True:
                        # phase 5: the link fetches the replaced box's
                        # bookmarks before its first report
                        cfg["restore_bookmarks"] = True
                    write_config(cfg)
                    self.state = "linked"
                    log(f"linked as box {d['box_id']}"
                        + (" (replacing a box)" if d.get("replaced") is True
                           else ""))
                    if self.on_linked:
                        self.on_linked()
                    return
                self.state = "refused" if st == 403 else "expired" \
                    if st == 404 else "failed"
                log(f"pairing {self.pair_id}: {self.state} ({st})")
                return
            self.state = "expired"
        except Exception as e:  # noqa: BLE001
            self.state = "failed"
            log(f"pairing failed: {e.__class__.__name__}")
        finally:
            self.conn.close()


# --- the module's one link ------------------------------------------------------

LINK = None


def start(apply, net_ok, report, busy=None, server_url=None, save_wifi=None,
          ops=None, live_status=None, a2dp_active=None, **hooks):
    """The daemon's one link thread (idles while unlinked). Phase 4a:
    `ops` (daemon.REMOTE_OPS), `live_status` and `a2dp_active` make it a
    remote-controllable box; `hooks`: the 4c settings and Soloist key
    callables, phase 5's `playing` (Link's keyword arguments)."""
    global LINK
    LINK = Link(apply, net_ok, report, busy=busy, server_url=server_url,
                save_wifi=save_wifi, ops=ops, live_status=live_status,
                a2dp_active=a2dp_active, **hooks)
    threading.Thread(target=LINK.run, daemon=True,
                     name="vibb-serverlink").start()
    return LINK


def kick():
    if LINK is not None:
        LINK.kick()


def note_sweep():
    """library.SWEEP_DONE: a sweep pass ended — report soon."""
    if LINK is not None:
        LINK.note_sweep()


def note_settings():
    """PUT /settings on the box (its screen or its own page): report at
    the next turn, so the server adopts the edit within one wait (4c)."""
    if LINK is not None:
        LINK._force_state = True


def note_soloist_key_local():
    """POST /soloist/configure on the box itself."""
    if LINK is not None:
        LINK.note_soloist_key_local()


def managed():
    """GET /library's `managed` key, or None when the box is standalone."""
    cfg = read_config()
    if cfg is None:
        return None
    return {"by": "server", "pwa": cfg.get("pwa_url") or None,
            "last_ok": int(LINK.last_ok) if LINK and LINK.last_ok else None}


def info(server_url=""):
    """GET /server: never the key."""
    cfg = read_config()
    out = {"url": (cfg or {}).get("url") or server_url or "",
           "linked": cfg is not None,
           "state": (LINK.state if LINK else
                     "linked" if cfg else
                     "unlinked" if server_url else "standalone")}
    if cfg:
        out["box_id"] = cfg["box_id"]
        out["pwa"] = cfg.get("pwa_url") or None
        out["last_ok"] = int(LINK.last_ok) if LINK and LINK.last_ok else None
    p = LINK.pairing if LINK else None
    out["pairing"] = ({"state": p.state, "pair_id": p.pair_id}
                      if p is not None else None)
    return out


def start_pairing(server_url, secret, name, host):
    """The screen's "Link server": a new pairing (any old one is
    cancelled). The secret comes from the screen (token.generate()), so
    it never leaves the box except as its hash and the final proof."""
    s = _token.normalize(secret)
    if len(s) != _token.LENGTH:
        raise ValueError("secret must be 16 Crockford characters")
    if not server_url:
        raise ValueError("no server address set")
    if LINK is not None and LINK.pairing is not None:
        LINK.pairing.cancel()
    p = Pairing(server_url, s, name, host,
                on_linked=kick)
    if LINK is not None:
        LINK.pairing = p
    return p.start()


def cancel_pairing():
    if LINK is not None and LINK.pairing is not None:
        LINK.pairing.cancel()
        return True
    return False


def unlink():
    if LINK is not None:
        LINK.unlink()
    else:
        try:
            os.remove(SERVER_FILE)
        except FileNotFoundError:
            pass
        _CFG["key"] = None
        _listings.forget()
        _write_link_state(settings_rev=0, soloist_key=None)
