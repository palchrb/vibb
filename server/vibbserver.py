#!/usr/bin/env python3
"""vibb-server: the shared library and the phone app on an always-on host.

Two plain-HTTP listeners (TLS and exposure are the owner's proxy's job):

  VIBB_SYNC_BIND (0.0.0.0:3681)  the box API, /api/box/v1/... — public,
                                 behind the owner's proxy
  VIBB_PWA_BIND  (0.0.0.0:3680)  the phone app (pi/web, server mode) and
                                 its JSON routes — tailnet only

The contract is docs/PLAN-server.md (phase 1). State lives in
VIBB_SERVER_DATA (/data): vibb.db, covers/, secrets/, state/, cache/."""

import srvconfig as cfg  # noqa: I001  (first: points vibb.* at /data)

import base64
import hashlib
import json
import mimetypes
import os
import re
import signal
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import covers
import coverfill
import netguard
import remote as remote_mod
from lister import Lister
import news
import soloistkey
import storytel_token
from profiles import ProfileSync
from store import Conflict, RateLimited, Store, target_id

from vibb import content, spotify_web, storytel
from vibb.listings import map_version

log = cfg.log
BOX_PREFIX = "/api/box/v1/"
MODE_META = b'<meta name="vibb-mode" content="server">'
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_ID = r"[A-Za-z0-9_-]{1,64}"
_WIFI_ID = r"[0-9a-f]{16}"


def wifi_version(ids):
    """AM-188: the wait's `wifi_version` - "" when nothing waits, so a
    box with nothing to fetch sends w= and its wait is held."""
    return hashlib.sha256(",".join(ids).encode()).hexdigest()[:16] \
        if ids else ""


def _printable(s, n):
    """A short single-line string, or None."""
    if not isinstance(s, str):
        return None
    s = "".join(c for c in s if c.isprintable()).strip()
    return s[:n] if s else None


# GET hold?s=<n> (AM-187): a token-free request that just waits, so
# server/check.py can see a long-poll-length request survive the proxies.
# Capped, and limited globally (behind a proxy every caller has the
# proxy's address): a held request costs a thread.
# check.py tests the longest wait this server holds, plus a little
HOLD_MAX_S = max(60, int(cfg.WAIT_S) + 10)
HOLD_MAX_AT_ONCE = 2
HOLD_MAX_PER_HOUR = 30


class HoldGate:
    def __init__(self):
        self.lock = threading.Lock()
        self.held = 0
        self.starts = []

    def enter(self):
        """-> True when this hold may start (then leave() after it)."""
        with self.lock:
            now = time.monotonic()
            self.starts = [t for t in self.starts if now - t < 3600]
            if (self.held >= HOLD_MAX_AT_ONCE
                    or len(self.starts) >= HOLD_MAX_PER_HOUR):
                return False
            self.held += 1
            self.starts.append(now)
            return True

    def leave(self):
        with self.lock:
            self.held -= 1


HOLDS = HoldGate()


class App:
    """What the handlers share: the store and the profile syncer."""

    def __init__(self, store, profiles, lister=None):
        self.store = store
        self.profiles = profiles
        self.lister = lister or Lister(store)   # AM-183: NRK/RSS listings
        self.coverfill = coverfill.CoverFill(store)  # covers no box sent
        # phase 4a: commands, leases, pushed statuses (memory only)
        self.remote = remote_mod.Remote(store.bump)


# --- the handler basics -------------------------------------------------------
class Base(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"     # the box keeps one connection alive
    server_version = "vibb-server"
    sys_version = ""
    timeout = max(120, cfg.WAIT_S + 60)

    def log_message(self, *args):
        # The request line can carry a pairing proof (?proof=) — and the
        # journal is no place for paths anyway. Events are logged by name.
        pass

    @property
    def app(self):
        return self.server.app

    def parse_request(self):
        self._consumed = False
        return super().parse_request()

    def _drain(self):
        """Read an unread small body before answering (else the close is
        an RST and the client loses the answer); a big one closes."""
        if self._consumed:
            return
        self._consumed = True
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if self.headers.get("Transfer-Encoding") or n < 0 or n > 65536:
            self.close_connection = True
        elif n:
            try:
                self.rfile.read(n)
            except OSError:
                self.close_connection = True

    def send_bytes(self, code, body, ctype, headers=()):
        self._drain()
        try:
            self.send_response(code)
            for k, v in headers:
                self.send_header(k, v)
            if code not in (204, 304):
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            if code not in (204, 304) and self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def send_json(self, code, obj, headers=()):
        self.send_bytes(code, json.dumps(obj).encode(), "application/json",
                        headers)

    def body(self, cap):
        """The raw body, or None after answering 411/413."""
        if self.headers.get("Transfer-Encoding"):
            self.send_json(411, {"error": "Content-Length required"})
            return None
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0:
            self.send_json(400, {"error": "bad Content-Length"})
            return None
        if n > cap:
            self.send_json(413, {"error": f"body over {cap} bytes"})
            return None
        self._consumed = True
        return self.rfile.read(n) if n else b""

    def json_body(self, cap, empty_ok=True):
        """A JSON object body, or None after answering."""
        raw = self.body(cap)
        if raw is None:
            return None
        if not raw and empty_ok:
            return {}
        try:
            obj = json.loads(raw)
        except ValueError:
            self.send_json(400, {"error": "invalid json"})
            return None
        if not isinstance(obj, dict):
            self.send_json(400, {"error": "a JSON object is required"})
            return None
        return obj

    def query(self):
        url = urllib.parse.urlsplit(self.path)
        return url.path, urllib.parse.parse_qs(url.query)

    @staticmethod
    def q1(q, name):
        return (q.get(name) or [""])[0]

    def send_cover(self, sha):
        data = covers.read(sha)
        if data is None:
            self.send_json(404, {"error": "not found"})
            return
        self.send_bytes(200, data, covers.sniff(data) or
                        "application/octet-stream",
                        [("Cache-Control", "max-age=31536000, immutable")])


# --- the box API (sync port) ----------------------------------------------------
class SyncHandler(Base):
    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PUT(self):
        self._route("PUT")

    def _route(self, method):
        path, q = self.query()
        if not path.startswith(BOX_PREFIX):
            return self.send_json(404, {"error": "not found"})
        p = path[len(BOX_PREFIX):]
        if method == "GET" and p == "healthz":
            return self.send_json(200, {"ok": True})
        if method == "GET" and p == "hold":
            return self._hold(q)
        if method == "POST" and p == "pair/start":
            return self._pair_start()
        m = re.fullmatch(f"pair/({_ID})", p)
        if method == "GET" and m:
            code, obj = self.app.store.pair_collect(
                m.group(1), self.q1(q, "proof"))
            if obj.get("replaced"):
                # phase 5: the old box's commands and lease are not the
                # new one's
                self.app.remote.forget(obj["box_id"])
            return self.send_json(code, obj)
        m = re.fullmatch(r"covers/([0-9a-f]{64})", p)
        handler = {("POST", "import"): self._import,
                   ("GET", "library"): self._library,
                   ("GET", "wait"): self._wait,
                   ("POST", "state"): self._state,
                   ("POST", "storytel/token"): self._storytel_token,  # AM-184
                   ("POST", "live"): self._live,          # phase 4a
                   ("GET", "settings"): self._settings_get,           # 4c
                   ("GET", "soloist/key"): self._soloist_key_get,
                   ("GET", "bookmarks"): self._bookmarks_get,   # phase 5
                   }.get((method, p))
        if handler is None and m and method in ("GET", "PUT"):
            handler = self._cover_get if method == "GET" else self._cover_put
        if handler is None and method == "GET":
            m = re.fullmatch(r"listings/([0-9a-f]{8})", p)   # AM-183
            handler = self._listing if m else None
        if handler is None and method in ("GET", "POST"):
            m = re.fullmatch(f"wifi/({_WIFI_ID})", p)        # AM-188
            handler = (self._wifi_get if method == "GET"
                       else self._wifi_done) if m else None
        if handler is None:
            return self.send_json(404, {"error": "not found"})
        box = self.app.store.auth(self.headers.get("Authorization"))
        if box is None:
            return self.send_json(401, {"error": "unlinked"})
        self.app.store.touch(box)
        self.app.remote.touch(box)
        if m:
            return handler(box, m.group(1))
        return handler(box, q)

    def _hold(self, q):
        """Wait s seconds (cap HOLD_MAX_S), then {"ok": true, "s"}: no
        auth, no body, nothing touched. For server/check.py."""
        try:
            secs = float(self.q1(q, "s"))
        except ValueError:
            secs = -1.0
        if not 0 <= secs < float("inf"):
            return self.send_json(400, {"error": "s (seconds) required"})
        secs = min(secs, HOLD_MAX_S)
        gate = HOLDS
        if not gate.enter():
            return self.send_json(429, {"error": "too many holds"})
        try:
            time.sleep(secs)
        finally:
            gate.leave()
        self.send_json(200, {"ok": True, "s": secs},
                       [("Cache-Control", "no-store")])

    def _pair_start(self):
        body = self.json_body(cfg.CAP_SMALL)
        if body is None:
            return
        name = _printable(body.get("name"), 64)
        host = _printable(body.get("host") or "", 253) or ""
        h = str(body.get("h") or "").lower()
        if not name or not _HEX64.match(h):
            return self.send_json(400, {"error": "name and h (sha256 hex) "
                                        "required"})
        try:
            pair_id = self.app.store.pair_start(name, host, h)
        except RateLimited as e:
            return self.send_json(429, {"error": str(e)})
        self.send_json(200, {"pair_id": pair_id, "pwa_url": cfg.PWA_URL,
                             "expires_in": cfg.PAIR_TTL_S})

    def _import(self, box, q):
        body = self.json_body(cfg.CAP_IMPORT, empty_ok=False)
        if body is None:
            return
        try:
            version = self.app.store.import_box(box, body.get("library"))
        except Conflict:
            return self.send_json(409, {"error": "imported already"})
        except ValueError as e:
            return self.send_json(400, {"error": str(e)})
        except KeyError:
            return self.send_json(401, {"error": "unlinked"})
        api = body.get("spotify_api")
        if isinstance(api, dict) and not spotify_web.configured():
            cid = _printable(api.get("client_id"), 200)
            secret = _printable(api.get("client_secret"), 200)
            if cid and secret:
                storytel._write_private(cfg.SPOTIFY_API_FILE, {
                    "client_id": cid, "client_secret": secret})
                log(f"spotify API credentials stored (from box {box})")
        self.app.profiles.kick()
        self.send_json(200, {"version": version})

    def _library(self, box, q):
        version, doc = self.app.store.box_doc(box)
        etag = f'"{version}"'
        inm = self.headers.get("If-None-Match") or ""
        tags = {t.strip().removeprefix("W/") for t in inm.split(",")}
        if etag in tags or "*" in tags:
            return self.send_bytes(304, b"", "", [("ETag", etag)])
        self.send_json(200, {"version": version, "library": doc},
                       [("ETag", etag), ("Cache-Control", "no-cache")])

    def _hold_s(self, q):
        """How long this wait is held: the box's own t= (how long its
        socket waits), never past VIBB_WAIT_S (what the proxies allow).
        No t, or a bad one: LEGACY_WAIT_S, what boxes before t= expect."""
        try:
            t = float(self.q1(q, "t"))
        except ValueError:
            t = 0.0
        if not 1 <= t <= 3600:          # also rules out nan
            t = cfg.LEGACY_WAIT_S
        return min(cfg.WAIT_S, t)

    def _wait(self, box, q):
        st = self.app.store
        given = self.q1(q, "v")
        # AM-183: `l` = the listings map version the box has (may be
        # empty). Only then does the answer carry `listings`; a box that
        # sends no `l` (phase 1) gets the phase-1 answer, never woken by
        # a listing
        blank = urllib.parse.parse_qs(urllib.parse.urlsplit(
            self.path).query, keep_blank_values=True)
        given_l = blank.get("l", [None])[0]
        # AM-188: `w` = the wifi_version the box has (may be empty); only
        # then does the answer carry `wifi`, the networks waiting for it
        given_w = blank.get("w", [None])[0]
        # phase 4a: c=1 = the box speaks phase 4. Only then may the
        # answer carry `cmds` and `watch`, and only then does a command
        # or a starting lease answer it at once
        c = self.q1(q, "c") == "1"
        rm = self.app.remote
        # 4c: `s` = the settings_rev the box last saw; `k` = the Soloist
        # key version it last handled (may be empty). Only with them does
        # the answer carry `settings_rev` / `soloist_key_version`
        given_s = blank.get("s", [None])[0]
        given_k = blank.get("k", [None])[0]
        deadline = time.monotonic() + self._hold_s(q)
        began = rm.clock()
        token = rm.wait_begin(box, c)
        early = False
        st.hold(box, +1)
        try:
            while True:
                gen = st.gen
                # unlinked, or replaced (phase 5: a new key on the row):
                # this held wait answers 401 at once
                if st.auth(self.headers.get("Authorization")) != box:
                    return self.send_json(401, {"error": "unlinked"})
                version = st.box_doc(box)[0]
                out = {"version": version}
                if given_l is not None:
                    out["listings"] = self.app.lister.box_map(
                        st.all_ticks().get(box) or [])
                    out["listings_version"] = map_version(out["listings"])
                if given_w is not None:
                    out["wifi"] = st.wifi_pending(box)
                    out["wifi_version"] = wifi_version(out["wifi"])
                if given_s is not None:
                    out["settings_rev"] = st.settings_rev(box)
                if given_k is not None:
                    out["soloist_key_version"] = soloistkey.info()["version"]
                left = deadline - time.monotonic()
                if version != given or left <= 0 or (
                        given_l is not None
                        and out["listings_version"] != given_l) or (
                        given_w is not None
                        and out["wifi_version"] != given_w) or (
                        given_s is not None
                        and str(out["settings_rev"]) != given_s) or (
                        given_k is not None
                        and out["soloist_key_version"] != given_k) or (
                        c and (rm.due(box, token)
                               or rm.superseded(box, token))):
                    early = left > 0
                    cmds = []
                    if c:
                        cmds, watch = rm.take(box, token)
                        if cmds:
                            out["cmds"] = cmds
                        if watch:
                            out["watch"] = watch
                    self.send_json(200, out)
                    if cmds:
                        rm.written(box, cmds)
                    return
                st.wait_gen(gen, left)
        finally:
            st.hold(box, -1)
            rm.wait_end(box, token, began, early)
            if st.auth(self.headers.get("Authorization")) == box:
                st.touch(box)

    def _state(self, box, q):
        body = self.json_body(cfg.CAP_STATE, empty_ok=False)
        if body is None:
            return
        need, ack = self.app.store.save_report(box, body)
        out = {"need": need}
        if ack is not None:            # phase 5: the report had bookmarks
            out["bookmarks_ack"] = ack
        self.send_json(200, out)

    def _bookmarks_get(self, box, q):
        """Phase 5: this box's own bookmark files, {files: {name: data}},
        for a box that just replaced another. Never cached, never logged."""
        self.send_json(200, self.app.store.box_bookmarks(box),
                       [("Cache-Control", "no-store")])

    def _live(self, box, q):
        """Phase 4a: {seq, results, status} from the box's side
        connection -> {watch}: the lease's seconds left, 0 = stop. Results
        count only for ids issued to this box. Never logged, never stored
        in SQLite."""
        body = self.json_body(cfg.CAP_LIVE, empty_ok=False)
        if body is None:
            return
        results, status = body.get("results", []), body.get("status")
        if not isinstance(results, list) or len(results) > 64 or not (
                status is None or isinstance(status, dict)):
            return self.send_json(400, {"error": "results (list) and "
                                        "status (object or null) required"})
        watch = self.app.remote.results(box, results, status)
        self.send_json(200, {"watch": watch}, [("Cache-Control", "no-store")])

    def _storytel_token(self, box, q):
        """Phase 3: a short-lived Storytel jwt for a linked box
        (server/storytel_token.py). Never cached, never logged."""
        body = self.json_body(cfg.CAP_SMALL)
        if body is None:
            return
        code, obj = storytel_token.DESK.answer(box, body)
        self.send_json(code, obj, [("Cache-Control", "no-store")])

    def _settings_get(self, box, q):
        """4c: this box's settings as the server wants them, {rev,
        values} ({0, {}} before its first report seeded them)."""
        self.send_json(200, self.app.store.box_settings(box),
                       [("Cache-Control", "no-store")])

    def _soloist_key_get(self, box, q):
        """The Soloist key for a Soloist box: {version, api_key | null}
        (null: removed, or none set). The only answer that carries the
        key: never cached, never logged. A box whose last report names
        another engine is refused - it has nowhere to put a key."""
        try:
            rep, _at = self.app.store.report(box)
        except KeyError:
            return self.send_json(401, {"error": "unlinked"})
        if rep.get("engine") not in (None, "soloist"):
            return self.send_json(409, {"error": "engine-not-soloist"},
                                  [("Cache-Control", "no-store")])
        self.send_json(200, soloistkey.item(),
                       [("Cache-Control", "no-store")])

    def _wifi_get(self, box, wid):
        """AM-188: one network waiting for this box, password included.
        The only answer that carries a Wi-Fi password: never cached,
        never logged."""
        item = self.app.store.wifi_item(box, wid)
        if item is None:
            return self.send_json(404, {"error": "not waiting"},
                                  [("Cache-Control", "no-store")])
        self.send_json(200, item, [("Cache-Control", "no-store")])

    def _wifi_done(self, box, wid):
        """AM-188: the box saved it ({"ok": true}) or could not
        ({"ok": false}); the password is deleted either way. 404: nothing
        was waiting (a confirm sent twice) - the box is done either way."""
        body = self.json_body(cfg.CAP_SMALL, empty_ok=False)
        if body is None:
            return
        if not isinstance(body.get("ok"), bool):
            return self.send_json(400, {"error": "ok (bool) required"})
        if not self.app.store.wifi_done(box, wid, body["ok"]):
            return self.send_json(404, {"error": "not waiting"})
        self.send_json(200, {"ok": True})

    def _cover_put(self, box, sha):
        ct = (self.headers.get("Content-Type") or "").split(";")[0]
        if ct.strip().lower() not in ("image/jpeg", "image/png"):
            return self.send_json(415, {"error": "image/jpeg or image/png"})
        data = self.body(cfg.CAP_COVER)
        if data is None:
            return
        if hashlib.sha256(data).hexdigest() != sha:
            return self.send_json(400, {"error": "hash mismatch"})
        if not covers.sniff(data):
            return self.send_json(400, {"error": "not an image"})
        covers.store(data)
        self.send_bytes(204, b"", "")

    def _cover_get(self, box, sha):
        self.send_cover(sha)

    def _listing(self, box, eid):
        """AM-183: one entry's listing files, for a box ticked for it."""
        if eid not in (self.app.store.all_ticks().get(box) or []):
            return self.send_json(404, {"error": "not found"})
        env = self.app.lister.envelope(eid)
        if env is None:
            return self.send_json(404, {"error": "not listed"})
        version, files = env
        etag = f'"{version}"'
        inm = self.headers.get("If-None-Match") or ""
        tags = {t.strip().removeprefix("W/") for t in inm.split(",")}
        if etag in tags or "*" in tags:
            return self.send_bytes(304, b"", "", [("ETag", etag)])
        self.send_json(200, {"version": version, "files": files},
                       [("ETag", etag), ("Cache-Control", "no-cache")])


# --- the phone app (PWA port) ---------------------------------------------------
class PwaHandler(Base):
    def _host_ok(self):
        """DNS rebinding: only the names this app is served under."""
        host = (self.headers.get("Host") or "").strip().lower()
        if host.startswith("["):
            host = host[1:].split("]", 1)[0]
        elif host.count(":") == 1:
            host = host.split(":", 1)[0]
        if host in cfg.PWA_HOSTS:
            return True
        self.send_json(403, {"error": "host not allowed"})
        return False

    def _json_ct(self):
        """The box's CSRF rule: a state-changing request must say JSON,
        which no cross-site form can, and the preflight that would allow
        it is never granted (no OPTIONS, no CORS headers)."""
        ct = (self.headers.get("Content-Type") or "").split(";")[0]
        if ct.strip().lower() == "application/json":
            return True
        self.send_json(415, {"error": "Content-Type: application/json "
                                      "required"})
        return False

    def _box_param(self, q):
        """?box=<id> naming a linked box, or None after answering."""
        box = self.q1(q, "box")
        if not box:
            self.send_json(400, {"error": "box required"})
            return None
        if not self.app.store.box_exists(box):
            self.send_json(404, {"error": f"no box {box!r}"})
            return None
        return box

    # GET ----------------------------------------------------------------------
    def do_GET(self):
        if not self._host_ok():
            return
        path, q = self.query()
        st = self.app.store
        if path == "/library":
            self.send_json(200, st.pwa_doc())
        elif path == "/library/status":
            box = self._box_param(q)
            if box:
                rep, at = st.report(box)
                status = rep.get("status") if isinstance(
                    rep.get("status"), dict) else {}
                self.send_json(200, dict(status, entries=status.get(
                    "entries") or {}, as_of=at))
        elif path == "/lookup":
            self._lookup(q)
        elif path == "/artwork":
            ref = self.q1(q, "path")
            if not ref:
                self.send_json(400, {"error": "path required"})
            elif not covers.ref_sha(ref):
                self.send_json(403, {"error": "path not allowed"})
            else:
                self.send_cover(covers.ref_sha(ref))
        elif path == "/storytel/status":
            conf = storytel.configured()
            self.send_json(200, {"configured": conf,
                                 "queued": storytel.outbox_pending(),
                                 "sync": True,
                                 # AM-184: the server's login was refused
                                 # (its cooldown) — the app says so
                                 "refused": conf
                                 and storytel.cooldown_left() > 0})
        elif path == "/media":
            box = self._box_param(q)
            if box:
                rep, _at = st.report(box)
                media = rep.get("media") if isinstance(
                    rep.get("media"), list) else []
                disk = rep.get("disk") if isinstance(
                    rep.get("disk"), dict) else {}
                self.send_json(200, {
                    "collections": [
                        {"name": m.get("collection"), "path": m.get("path"),
                         "files": m.get("files"), "bytes": m.get("bytes")}
                        for m in media if isinstance(m, dict)],
                    "free": disk.get("free"), "floor": 0})
        elif path == "/wifi":
            box = self._box_param(q)
            if box:
                self._wifi_view(box)
        elif path == "/soloist/key":
            self._soloist_key_view()
        elif re.fullmatch(f"/boxes/({_ID})/settings", path):
            try:
                self.send_json(200, st.settings_view(path.split("/")[2]))
            except KeyError:
                self.send_json(404, {"error": "no such box"})
        elif path == "/boxes":
            rm = self.app.remote
            self.send_json(200, {"boxes": [dict(b, remote=rm.is_remote(b["id"]))
                                           for b in st.boxes()],
                                 "pending": st.pending()})
        elif re.fullmatch(f"/boxes/({_ID})/(live|timing)", path):
            box, what = re.fullmatch(f"/boxes/({_ID})/(live|timing)",
                                     path).groups()
            if not st.box_exists(box):
                return self.send_json(404, {"error": f"no box {box!r}"})
            if what == "timing":
                return self.send_json(200, self.app.remote.timing(box))
            self._live_view(box)
        elif path == "/ticks":
            self.send_json(200, st.all_ticks())
        elif path == "/news":
            self._news(q)
        elif path == "/spotify/profile":
            self._spotify_profile(q)
        elif path == "/":
            self._index()
        elif "/" not in path[1:] and self._static(path[1:]):
            pass
        else:
            self.send_json(404, {"error": "not found"})

    def _live_view(self, box):
        """Phase 4a: the player card's poll. Starts or renews this box's
        lease; answered from memory (costs the box nothing)."""
        status, status_at, watching, remote = self.app.remote.poll(box)
        last_seen = None
        for b in self.app.store.boxes():
            if b["id"] == box:
                last_seen, online = b["last_seen"], b["online"]
                break
        else:
            return self.send_json(404, {"error": f"no box {box!r}"})
        # age_s: how old the pushed status is, by the server's own clock
        # (a phone's clock may be off). The box pushes on a change and
        # every 15 s; the card moves a playing position on by this much
        age_s = (round(max(0.0, self.app.remote.wall() - status_at), 2)
                 if status_at else None)
        self.send_json(200, {"online": online, "last_seen": last_seen,
                             "remote": remote, "status": status,
                             "status_at": status_at, "age_s": age_s,
                             "watching": watching},
                       [("Cache-Control", "no-store")])

    def _news(self, q):
        """The "Nytt" sheet (news.py): problems and new things over the
        last 30 days, all boxes. `tz`: the phone's minutes east of UTC,
        for its days. Computed from what is stored; costs no box anything."""
        try:
            tz = max(-900, min(900, int(self.q1(q, "tz") or 0)))
        except ValueError:
            tz = 0
        refused = storytel.configured() and storytel.cooldown_left() > 0
        self.send_json(200, news.build(self.app.store, self.app.lister,
                                       tz_min=tz,
                                       server_storytel_refused=refused),
                       [("Cache-Control", "no-store")])

    def _wifi_view(self, box):
        """AM-188: the chosen box's networks: the names its last report
        gave, and what waits for it here. Never a password."""
        rep, at = self.app.store.report(box)
        w = rep.get("wifi") if isinstance(rep.get("wifi"), dict) else None
        self.send_json(200, {
            "saved": w["saved"] if w else None,
            "current": w["current"] if w else None,
            "as_of": at if w else None,
            "pending": self.app.store.wifi_rows(box)})

    def _soloist_key_view(self):
        """The Spotify (Soloist) card: whether the server holds a key and
        when it changed - never the key - and per box how it took it."""
        k = soloistkey.info()
        self.send_json(200, {"set": k["set"], "changed_at": k["changed_at"],
                             "boxes": self.app.store.key_boxes(k["version"])},
                       [("Cache-Control", "no-store")])

    def _index(self):
        try:
            with open(os.path.join(cfg.WEB_DIR, "index.html"), "rb") as f:
                html = f.read()
        except OSError:
            return self.send_json(404, {"error": "PWA files not installed"})
        m = re.search(rb"<head[^>]*>", html, re.I)
        at = m.end() if m else 0
        html = html[:at] + b"\n" + MODE_META + html[at:]
        self.send_bytes(200, html, "text/html; charset=utf-8",
                        [("Cache-Control", "no-cache")])

    def _static(self, name):
        if not name or name == "index.html":
            if name == "index.html":
                self._index()
                return True
            return False
        root = os.path.realpath(cfg.WEB_DIR)
        path = os.path.realpath(os.path.join(root, name))
        if not path.startswith(root + os.sep) or not os.path.isfile(path):
            return False
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            return False
        mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
        self.send_bytes(200, data, mime, [("Cache-Control", "no-cache")])
        return True

    def _lookup(self, q):
        # It makes the server fetch an address somebody names: never for
        # another site's page (an <img> pointing here), and only public
        # addresses (netguard). Folders are the box's, not the server's.
        if (self.headers.get("Sec-Fetch-Site") or "") == "cross-site":
            return self.send_json(403, {"error": "cross-site"})
        target = self.q1(q, "target").strip()
        if content.lookup_kind(target) == "local":
            return self.send_json(400, {"error": "a folder is added on the "
                                        "box itself"})
        try:
            found, sha = coverfill.fetch_cover(target)
        except content.LookupRefused as e:
            return self.send_json(400, {"error": str(e)})
        except Exception as e:
            log(f"lookup failed for {target[:120]!r}: {type(e).__name__}")
            return self.send_json(502, {"error": (str(e) if isinstance(
                e, content.LookupFailed) else "") or "lookup failed"})
        out = {"name": found.get("name"), "kind": found.get("kind"),
               "image": None}
        if sha:
            self.app.store.set_lookup_cover(target_id(target), sha)
            out["image"], out["image_v"] = "cover:" + sha, 1
        self.send_json(200, out)

    def _spotify_profile(self, q):
        """Not in the contract's list: the box's own route, so the app can
        check a username before it saves a follow-section on the server."""
        user = spotify_web.parse_user(self.q1(q, "user") or None)
        if not user:
            return self.send_json(400, {"error": "user required"})
        if not spotify_web.configured():
            return self.send_json(503, {"error": (
                "Spotify API credentials are not set up on the server — "
                "they come with the first box that links")})
        try:
            self.send_json(200, {"user": user, "playlists":
                                 spotify_web.user_playlists(user)})
        except urllib.error.HTTPError as e:
            self.send_json(502, {"error": f"no Spotify profile named {user!r}"
                                 if e.code == 404
                                 else f"Spotify API error {e.code}"})
        except Exception as e:
            log(f"profile preview failed for {user}: {type(e).__name__}")
            self.send_json(502, {"error": "Spotify could not be asked"})

    # POST / PUT ---------------------------------------------------------------
    def do_PUT(self):
        if not self._host_ok() or not self._json_ct():
            return
        path, q = self.query()
        m = re.fullmatch(f"/boxes/({_ID})/settings", path)
        if m:
            return self._settings_put(m.group(1))
        if path != "/library":
            return self.send_json(404, {"error": "not found"})
        body = self.json_body(cfg.CAP_PWA, empty_ok=False)
        if body is None:
            return
        box = self.q1(q, "box") or None
        try:
            lib, follows = self.app.store.put_library(body, box)
        except ValueError as e:
            return self.send_json(400, {"error": str(e)})
        except KeyError:
            return self.send_json(404, {"error": f"no box {box!r}"})
        if follows:
            self.app.profiles.kick()
        log(f"library updated ({sum(len(s['entries']) for s in lib['sections'])}"
            " entries)")
        self.send_json(200, self.app.store.pwa_doc())

    def _settings_put(self, box):
        """4c: {key: value} for one box, kept as desired state and taken
        by the box at its next contact (also when it is off now)."""
        body = self.json_body(cfg.CAP_SMALL, empty_ok=False)
        if body is None:
            return
        try:
            view = self.app.store.put_settings(box, body)
        except ValueError as e:
            return self.send_json(400, {"error": str(e)})
        except KeyError:
            return self.send_json(404, {"error": "no such box"})
        except Conflict:
            return self.send_json(409, {"error": "no-settings-yet"})
        self.send_json(200, view)

    def _soloist_key_put(self, body):
        """The Soloist key, write-only: {api_key} sets or replaces it, ""
        removes it. The answer is the card's view (never the key), and a
        400 never echoes it."""
        try:
            if not isinstance(body.get("api_key"), str):
                raise ValueError("api_key (a string) required")
            before = soloistkey.info()["version"]
            k = soloistkey.put(body["api_key"])
        except ValueError:
            return self.send_json(400, {"error": "bad-key-shape"})
        if k["version"] != before:
            self.app.store.bump()        # every box's wait answers now
        self._soloist_key_view()

    def do_POST(self):
        if not self._host_ok() or not self._json_ct():
            return
        path, q = self.query()
        body = self.json_body(cfg.CAP_PWA)
        if body is None:
            return
        st = self.app.store
        if path == "/library/section-logo":
            return self._section_logo(body)
        if path == "/storytel/credentials":
            return self._storytel_credentials(body)
        if path == "/storytel/logout":
            storytel.save_credentials(None, None)
            log("storytel: logged out")
            return self.send_json(200, {"configured": False, "removed": 0})
        if path == "/storytel/shelf":
            return self._storytel_shelf(body, q)
        if path == "/link":
            pair_id = str(body.get("pair_id") or "")
            if not re.fullmatch(_ID, pair_id) or not body.get("s"):
                return self.send_json(400, {"error": "pair_id and s required"})
            # phase 5: "Erstatter <name>" - the box the new one replaces
            rep = body.get("replaces")
            if rep is not None and not (isinstance(rep, str)
                                        and re.fullmatch(_ID, rep)):
                return self.send_json(400, {"error": "replaces: a box id"})
            code, obj = st.pair_approve(pair_id, str(body["s"]), rep)
            return self.send_json(code, obj)
        if path == "/wifi":
            return self._wifi_add(body)
        if path == "/soloist/key":
            return self._soloist_key_put(body)
        m = re.fullmatch(f"/wifi/({_WIFI_ID})/remove", path)
        if m:
            st.wifi_remove(m.group(1))
            return self.send_json(200, {"ok": True})
        m = re.fullmatch(f"/pair/({_ID})/deny", path)
        if m:
            if st.pair_deny(m.group(1)):
                return self.send_json(200, {"ok": True})
            return self.send_json(404, {"error": "no such pairing"})
        m = re.fullmatch(f"/boxes/({_ID})/do", path)
        if m:
            return self._do(m.group(1), body)
        m = re.fullmatch(f"/boxes/({_ID})/(rename|unlink|ticks)", path)
        if m:
            box, what = m.groups()
            try:
                if what == "rename":
                    name = _printable(body.get("name"), 64)
                    if not name:
                        return self.send_json(400, {"error": "name required"})
                    st.rename(box, name)
                    log(f"box {box} renamed")
                    return self.send_json(200, {"ok": True, "name": name})
                if what == "unlink":
                    if st.unlink(box):
                        log(f"box {box} removed")
                    self.app.remote.forget(box)
                    return self.send_json(200, {"ok": True})
                add, rem = body.get("add") or [], body.get("remove") or []
                if not (isinstance(add, list) and isinstance(rem, list)
                        and all(isinstance(i, str) for i in add + rem)):
                    return self.send_json(400, {"error": "add/remove must be "
                                                "lists of entry ids"})
                st.set_ticks(box, add, rem)
                return self.send_json(200, st.all_ticks())
            except KeyError:
                return self.send_json(404, {"error": f"no box {box!r}"})
        self.send_json(404, {"error": "not found"})

    def _do(self, box, body):
        """Phase 4a: one tap for a box -> its own answer. Born here only
        (Host allowlist + JSON content type, checked by do_POST; no CORS;
        never from another site). Holds up to REMOTE_TIMEOUT_S. Op names
        only: the box validates the args, as its own routes do."""
        if (self.headers.get("Sec-Fetch-Site") or "") == "cross-site":
            return self.send_json(403, {"error": "cross-site"})
        st = self.app.store
        if not st.box_exists(box):
            return self.send_json(404, {"error": f"no box {box!r}"})
        op, args = body.get("op"), body.get("args", {})
        if not isinstance(op, str) or op not in remote_mod.OPS:
            return self.send_json(400, {"error": "unknown op"})
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return self.send_json(400, {"error": "args must be an object"})
        if len(json.dumps(args)) > remote_mod.ARGS_CAP:
            return self.send_json(413, {"error": "args too big"})
        last_seen = next((b["last_seen"] for b in st.boxes()
                          if b["id"] == box), None)
        code, obj = self.app.remote.submit(box, op, args, last_seen)
        self.send_json(code, obj, [("Cache-Control", "no-store")])

    def _wifi_add(self, body):
        """AM-188: {ssid, password?, hidden?, boxes: [ids]} -> waits for
        each box's next contact. Write-only: the answer never carries the
        password, and no error text does either."""
        ssid, pw = body.get("ssid"), body.get("password")
        hidden, boxes = body.get("hidden", False), body.get("boxes")
        if isinstance(ssid, str):
            ssid = ssid.strip()
        if pw == "":
            pw = None
        if not isinstance(hidden, bool) or not isinstance(boxes, list) \
                or not all(isinstance(b, str) for b in boxes):
            return self.send_json(400, {"error": "hidden (bool) and boxes "
                                        "(a list of box ids) required"})
        try:
            ids = self.app.store.wifi_add(ssid, pw, hidden, boxes)
        except ValueError as e:
            return self.send_json(400, {"error": str(e)})
        except KeyError as e:
            return self.send_json(404, {"error": f"no box {e.args[0]!r}"})
        except RateLimited as e:
            return self.send_json(429, {"error": str(e)})
        self.send_json(200, {"ok": True, "boxes": sorted(ids)})

    def _section_logo(self, body):
        sid = str(body.get("id") or "")
        if not any(s["id"] == sid for s in self.app.store.doc()["sections"]):
            return self.send_json(404, {"error": f"no section {sid!r}"})
        data = body.get("data")
        image = None
        if data:
            try:
                b64 = data.split(",", 1)[1] if data.startswith("data:") \
                    else data
                raw = base64.b64decode(b64, validate=True)
            except (ValueError, AttributeError, IndexError):
                return self.send_json(400, {"error": "invalid image data"})
            if not 100 <= len(raw) <= 3_000_000:
                return self.send_json(400, {"error": "image must be 100B-3MB"})
            if not covers.sniff(raw):
                return self.send_json(400, {"error": "invalid image data"})
            image = "cover:" + covers.store(raw)
        try:
            self.app.store.set_section_image(sid, image)
        except KeyError:
            return self.send_json(404, {"error": f"no section {sid!r}"})
        log(f"section logo {'set' if image else 'removed'}: {sid}")
        self.send_json(200, self.app.store.pwa_doc())

    def _storytel_credentials(self, body):
        # never echoed, never logged
        email = body.get("email")
        if email and not isinstance(body.get("password"), str):
            return self.send_json(400, {"error": "password (string) required"})
        if email and not isinstance(email, str):
            return self.send_json(400, {"error": "email must be a string"})
        storytel.save_credentials(email, body.get("password") or "")
        if not email:
            return self.send_json(200, {"configured": False})
        try:
            n = len(storytel.normalize_shelf(storytel.bookshelf()))
            log("storytel: account saved")
            self.send_json(200, {"configured": True, "series": n})
        except RuntimeError:
            storytel.save_credentials(None, None)
            self.send_json(401, {"error": "Storytel refused that "
                                 "email/password"})
        except OSError as e:
            self.send_json(502, {"error": "could not reach Storytel: "
                                 f"{type(e).__name__}"})

    def _storytel_shelf(self, body, q):
        """The box's picker shape. in_library: in the shared document;
        downloaded: from the chosen box's last report (?box= or "box" in
        the body), 0 without one — the server downloads nothing."""
        if not storytel.configured():
            return self.send_json(503, {"error": (
                "No Storytel account on the server yet — add one in the "
                "Storytel panel first.")})
        box = self.q1(q, "box") or str(body.get("box") or "")
        have = {}
        if box and self.app.store.box_exists(box):
            rep, _at = self.app.store.report(box)
            ents = ((rep.get("status") or {}).get("entries") or {}) \
                if isinstance(rep.get("status"), dict) else {}
            have = {k: v.get("have", 0) for k, v in ents.items()
                    if isinstance(v, dict)}
        try:
            series = storytel.normalize_shelf(storytel.bookshelf())
        except RuntimeError:
            return self.send_json(401, {"error": "Storytel login failed — "
                                        "the saved password may be stale"})
        except OSError as e:
            return self.send_json(502, {"error": "could not reach Storytel: "
                                        f"{type(e).__name__}"})
        in_lib = {e["target"] for s in self.app.store.doc()["sections"]
                  for e in s["entries"] if storytel.is_storytel(e["target"])}
        for g in series:
            g["in_library"] = g["target"] in in_lib
            n = have.get(target_id(g["target"]), 0)
            g["downloaded"] = n if isinstance(n, int) else 0
        self.send_json(200, {"series": series})


# --- the servers ------------------------------------------------------------------
class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, app):
        if ":" in addr[0]:
            self.address_family = socket.AF_INET6
        self.app = app
        super().__init__(addr, handler)

    def handle_error(self, request, client_address):
        # one line, no traceback locals, no request data
        exc = sys.exc_info()[1]
        if not isinstance(exc, (ConnectionError, TimeoutError)):
            log(f"request failed: {type(exc).__name__}: {exc}"[:300])


def build(sync_bind=None, pwa_bind=None, store=None):
    """-> (app, sync server, pwa server), bound, not yet serving."""
    cfg.ensure_dirs()
    netguard.install(cfg.ALLOW_PRIVATE_FETCH)
    store = store or Store()
    app = App(store, ProfileSync(store))
    sync = _Server(sync_bind or cfg.SYNC_BIND, SyncHandler, app)
    pwa = _Server(pwa_bind or cfg.PWA_BIND, PwaHandler, app)
    return app, sync, pwa


def serve(app, sync, pwa):
    """Start both listeners and the profile syncer in daemon threads."""
    for srv in (sync, pwa):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    app.profiles.start()
    app.lister.start()
    app.coverfill.start()


def main():
    app, sync, pwa = build()
    serve(app, sync, pwa)
    log(f"box API on {sync.server_address[0]}:{sync.server_address[1]}, "
        f"phone app on {pwa.server_address[0]}:{pwa.server_address[1]}"
        f" (hosts: {', '.join(sorted(cfg.PWA_HOSTS))})"
        + ("" if not cfg.ALLOW_PRIVATE_FETCH
           else " — SSRF guard OFF (VIBB_ALLOW_PRIVATE_FETCH=1)"))
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_a: stop.set())
    while not stop.wait(1):
        pass
    log("stopping")
    sync.shutdown()
    pwa.shutdown()


if __name__ == "__main__":
    main()
