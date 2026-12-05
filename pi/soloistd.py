#!/usr/bin/env python3
"""vibb-soloistd — the Spotify engine sidecar for Spotify's official
headless client "Soloist" (PLAN-soloistd.md P1, PLAN-pipewire-soloist.md
Phase 3). Runs as $RUN_USER, binds 127.0.0.1 only, stdlib only.

It SPEAKS THE GO-LIBRESPOT REST DIALECT (tests/soloist_contract.py):
same paths, same field names. The daemon, player.py and every other
caller run unmodified — the engine is an install-time toggle that
points VIBB_GO_API/VIBB_GO_UNIT here. Inside: one hand-rolled RFC6455
client on Soloist's local WebSocket (loopback JSON), an event-fed
status mirror (position interpolated from position_sync — push beats
polling), single-in-flight command correlation under one lock.

It SUPERVISES the soloist child (never a sibling unit): exit code 10 =
build expired LATCHES, persisted in the state dir, so neither this
process nor a systemd Restart= can brick-loop an expired binary; the
box shows a clear "Spotify trenger oppdatering" instead (the bedtime
rule). No API key -> the clear needs-key state, no child at all.

The states /soloist/health reports (AM-48): starting | ok | needs-key |
needs-pair | expired | offline | audio-unbound. /status carries them as
spotify_state for the daemon to fast-fail on.

The resume walk (kill criterion 1, bench-proven): /player/play with
skip_to_uri -> play context, pause, skip_next until item.uri matches,
seek, play — under the volume shroud (set_volume 0, restored after),
because the pause does not always win the race with the first frames.
"""

import base64
import hashlib
import json
import os
import secrets
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_here = os.path.dirname(os.path.abspath(__file__))
for _p in (_here, "/usr/local/lib/vibb-py"):
    if os.path.isdir(os.path.join(_p, "vibb")):
        if _p not in sys.path:
            sys.path.insert(0, _p)
        break

from vibb.paths import STATE_DIR, read_settings  # noqa: E402

PORT = int(os.environ.get("VIBB_SOLOISTD_PORT", "3688"))
SOLOIST = os.environ.get("VIBB_SOLOIST_BIN", "/usr/local/bin/soloist")
DATA_DIR = os.environ.get("STATE_DIRECTORY") or os.path.join(STATE_DIR, "soloist")
CACHE_DIR = os.environ.get("CACHE_DIRECTORY") or os.path.join(STATE_DIR, "soloist-cache")
DEVICE_NAME = os.environ.get("VIBB_DEVICE_NAME") or f"Vibb ({socket.gethostname()})"
LATCH_FILE = os.path.join(DATA_DIR, "build-expired.latch")
OUT_FILE = os.path.join(STATE_DIR, "output.json")
MAC_FILE = os.environ.get("VIBB_BT_FILE", "/etc/vibb/bt-headset")
BOX_ORIGIN = "go-librespot"          # the dialect's "box started this" value
# The daemon/idle markers (poweroff-imminent, PAGING) live under the ROOT
# run dir, /run. As $RUN_USER "/run is writable?" is false, so the old
# default fell to /tmp and _poweroff_imminent() never fired on a box
# (AM-69). Read-only use here; the unit sets VIBB_RUN=/run explicitly.
RUN_DIR = os.environ.get("VIBB_RUN", "/run")
IDLE_RESTART_S = float(os.environ.get("VIBB_SOLOIST_IDLE_RESTART_S", "600"))  # paused this long = idle
PAIR_MAX_S = float(os.environ.get("VIBB_SOLOIST_PAIR_MAX_S", "180"))
WALK_MAX_SKIPS = 300                 # a 500-item context is a Web-API job (P2)
WALK_MAX_S = 25.0
WALK_STEP_WAIT_S = 3.0               # per skip: the Zero answers in 0.15 s (AM-90)
# a target this many rows BEHIND the current one is walked back with skip_prev
# (after a seek to 0, so 'prev' means previous, not restart); farther back the
# context is restarted at row 0 and walked forward
WALK_BACK_MAX = int(os.environ.get("VIBB_WALK_BACK_MAX", "10"))
# AM-161: ask every build for what issue #9 asks Spotify for — `skip_to` on
# `play` — and see whether the list starts there. 0 switches the asking off.
SKIP_TO_PROBE = os.environ.get("VIBB_SOLOIST_SKIP_TO", "1") != "0"
# Below the daemon's 5 s per request (vibb.spotify.go): a command that Soloist
# does not ack in time must come back as an error, never as a socket
# timeout the daemon reads as "engine down" (Zero 2026-09-05: the Sonos
# hand-off timed out waiting for the listing)
CMD_TIMEOUT_S = 4.0
# a fresh child restores the stored session a beat after start (the Zero:
# "restoring session" -> "logged in as" ~1 s) and answers get_auth_state
# logged_in=false meanwhile; inside this grace that is "starting", not
# needs-pair — the daemon fast-fails a tap on needs-pair (AM-48)
RESTORE_GRACE_S = float(os.environ.get("VIBB_SOLOIST_RESTORE_GRACE_S", "8"))
# AM-111: a box that HAS been logged in and then lands on needs-pair did not
# lose its pairing — the child failed to restore the stored session (the
# Zero 2026-11-29: started 9 s before the Wi-Fi was up, logged_in=false,
# needs-pair for 7 min until an output switch happened to restart it; the
# restart logged in in 3 s). Soloist never retries by itself, so the sidecar
# restarts the child on this ladder, holding at its last step, until the
# session is back. A box never logged in keeps its honest needs-pair.
RELOGIN_BACKOFF_S = tuple(float(x) for x in os.environ.get(
    "VIBB_SOLOIST_RELOGIN_S", "15,30,60,120,300").split(","))
SESSION_SEEN_FILE = os.path.join(DATA_DIR, "vibb", "session-seen")
# AM-131: during the first retries such a box reads "starting", not
# needs-pair — field 2026-12-03: the child started 43 s before the Wi-Fi
# had an address, the daemon fast-failed the kid's Spotify pick on
# needs-pair, and the next play press resumed an old Storytel book. A box
# that HAS been logged in is coming, not unpaired; the player waits for
# it. After these retries it is honestly needs-pair again.
RELOGIN_STARTING_TRIES = int(os.environ.get("VIBB_SOLOIST_RELOGIN_STARTING", "3"))
# ... and a retry does not sit out its ladder step once the network is
# there: no default route when the wait began, one now -> retry at once
# (boot: route at 19:52:31, the old ladder retried at 19:52:43 and then
# only after another 30 s). A tap (POST /soloist/relogin) retries at once.
NET_ROUTE_FILE = os.environ.get("VIBB_NET_ROUTE", "/proc/net/route")
# AM-134: Soloist sets its OWN volume to 100 when a fresh process loads its
# first context — one second into the shroud's silence. Captured three times
# on the Zero (2026-12-03 19:53:26, 20:07:23, 22:59:52: "engine 0 -> 100",
# always the first play after a child start, never the second): the walk to
# the bookmark and the seek then played out loud at full level until the
# shroud lifted — "rar hakking" for 15 s (owner) — and a play without a
# shroud simply stayed at 100 (the "100 after coming back from Sonos" report,
# AM-126). While a play is in flight, and for this long after it, a volume
# the box did not ask for is put back at once.
VOL_HOLD_TAIL_S = float(os.environ.get("VIBB_SOLOIST_VOL_HOLD_S", "4"))
VOL_HOLD_MAX = 6      # re-asserts per hold: never a ping-pong with the engine
# AM-164: a build the updater just installed is ON TRIAL until the box has
# heard it play (vibb/soloist_update.py tells the whole story). This process
# is the witness: it cannot swap a binary, it can only say what it saw — in
# /soloist/health ("trial") and, while a verdict waits for root, in /status
# ("spotify_trial"). It only ever speaks on EVIDENCE; everything it cannot
# tell apart from a bad network, a missing speaker or a kid's own press is
# "proves nothing", and the build simply stays on trial.
UPDATE_STATE_FILE = os.environ.get("VIBB_SOLOIST_UPDATE_STATE",
                                   os.path.join(STATE_DIR, "soloist-update.json"))
TRIAL_FILE = os.path.join(DATA_DIR, "vibb", "trial.json")   # this witness's own notes
# A start "sounds" when the engine says playing, its position moves and its
# stream sits on the node it was given. On the Zero that is there within a
# second or two of play() coming back (the walk to a bookmark is INSIDE
# play(), up to 25 s, and not counted here); a cold fetch on the cabin
# hotspot is "seconds" (player.py), the screen's own loading cap is 25 s.
# 30 s after the start with the engine still buffering, or "playing" at 0,
# is a start that did not sound.
TRIAL_START_S = float(os.environ.get("VIBB_SOLOIST_TRIAL_START_S", "30"))
TRIAL_POLL_S = float(os.environ.get("VIBB_SOLOIST_TRIAL_POLL_S", "2"))
# ... and ONE of those is a bad evening on the Wi-Fi. Two in a row, each
# with the network proven up at its end and no start that sounded between
# them, is the build. (Any start that sounds ends the trial for good.)
TRIAL_SILENT_STARTS = 2
# "Cannot be brought up": no session for this long, across this many child
# restarts, every network probe in between answered — and the build it
# replaced HAD a session when it was replaced. A healthy child logs in 1-3 s
# after the network is there (field, AM-111); the relogin ladder restarts
# it at about 23 s, 61 s, 129 s and 257 s, a crashing child four times in
# the first 80 s. Five minutes and three restarts is past all of that.
TRIAL_DOWN_S = float(os.environ.get("VIBB_SOLOIST_TRIAL_DOWN_S", "300"))
TRIAL_DOWN_RESTARTS = int(os.environ.get("VIBB_SOLOIST_TRIAL_DOWN_RESTARTS", "3"))
TRIAL_TICK_S = float(os.environ.get("VIBB_SOLOIST_TRIAL_TICK_S", "5"))
TRIAL_PROBE_EVERY_S = float(os.environ.get("VIBB_SOLOIST_TRIAL_PROBE_EVERY_S", "30"))
# "the network is up" = a default route AND a TCP connect to a Spotify
# host by NAME (a Wi-Fi with a dead WAN or a dead resolver has a route too).
# If the name ever goes away the probe fails and nothing is ever condemned
# on it — the safe side.
TRIAL_PROBE = os.environ.get("VIBB_SOLOIST_TRIAL_PROBE", "apresolve.spotify.com:443")


def _has_default_route():
    """True/False from the kernel's route table; None if unreadable."""
    try:
        with open(NET_ROUTE_FILE) as f:
            rows = f.read().splitlines()[1:]
    except OSError:
        return None
    return any(len(r.split()) > 2 and r.split()[1] == "00000000" for r in rows)
def _trial_net_up():
    if _has_default_route() is not True:
        return False
    host, _, port = TRIAL_PROBE.rpartition(":")
    try:
        socket.create_connection((host, int(port)), timeout=3).close()
        return True
    except (OSError, ValueError):
        return False


def _bin_id(path):
    """Which FILE this is — a swap (os.replace) is a new inode. Tells a
    child started before the updater's swap from one started after it,
    without asking a clock (the box has no RTC)."""
    try:
        st = os.stat(path)
        return (st.st_ino, st.st_size, st.st_mtime_ns)
    except OSError:
        return None


LISTING_WAIT_S = 2.0   # for queue_changed after get_queue (Zero: 40 ms); below the daemon's 5 s
QUERY_COMMANDS = {"get_auth_state", "get_state", "get_queue"}   # answered by an event, never acked
RESTART_BACKOFF_S = tuple(float(x) for x in os.environ.get(
    "VIBB_SOLOIST_BACKOFF_S", "5,10,20,40,60").split(","))
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

# ----- 4d: the silent pass (AM-62..81) -----
WARM_NODE = os.environ.get("VIBB_WARM_NODE", "vibb_null")   # the null sink from 10-vibb.conf
STORE_DIR = os.path.join(DATA_DIR, "vibb")                   # ours, never Soloist's own -D files
CACHE_ID_FILE = os.path.join(CACHE_DIR, "vibb-cache-id")
WARM_TICK_S = float(os.environ.get("VIBB_WARM_TICK_S", "0.5"))
WARM_QUIET_S = float(os.environ.get("VIBB_WARM_QUIET_S", "2.0"))     # no growth this long = whole
WARM_STALL_S = float(os.environ.get("VIBB_WARM_STALL_S", "5.0"))     # no growth, below size = stall
WARM_SETTLE_S = float(os.environ.get("VIBB_WARM_SETTLE_S", "3.0"))   # nothing new by then = cached
WARM_MIN_KBPS = 96                     # floor until the received bitrate is benched (Zero: 160)
WARM_FILL = 0.85                       # of duration_s * kbps: below this it is a partial
WARM_CAP_MIN_S = float(os.environ.get("VIBB_WARM_CAP_MIN_S", "30"))
WARM_CAP_RATE = 50_000                 # B/s: the cap grows for long tracks on slow links
WARM_PASS_MAX_S = float(os.environ.get("VIBB_WARM_PASS_MAX_S", str(20 * 60)))
WARM_PASS_MAX_ITEMS = int(os.environ.get("VIBB_WARM_PASS_MAX_ITEMS", "100"))
# a done context is re-verified at most this often: below the daemon's 6 h
# sweep so every sweep re-checks the lists for added/removed rows (owner,
# 2026-09-06; AM-87 — was 24 h)
WARM_VERIFY_S = float(os.environ.get("VIBB_WARM_VERIFY_S", str(5 * 3600)))
# A remembered order is served WITHOUT `stale` (the daemon may trust its
# indices for Sonos positional jumps, AM-102) only while the pass has proved
# it complete AND verified it within this window: the sweep re-verifies every
# 6 h, so a day covers a missed sweep; older than that the order may have been
# edited unseen and stays stale (untrusted) until the next pass.
LISTING_TRUST_S = float(os.environ.get("VIBB_LISTING_TRUST_S", str(24 * 3600)))
WARM_LEDGER_TTL_S = 30 * 24 * 3600     # Soloist's own eviction is invisible: re-walk after this
WARM_MAX_STALLS = 3
LEDGER_V = 2                           # AM-85: v1 rows called a one-window order 'complete'
# AM-157: rows BEHIND the row a context landed on are walked back to, one
# `seek 0` + `skip_prev` a step. Bounded twice over, on top of the pass's own
# budget: so many steps, so many seconds of stepping (dwells not counted)
WARM_BACK_MAX_SKIPS = WALK_MAX_SKIPS
WARM_BACK_MAX_S = float(os.environ.get("VIBB_WARM_BACK_MAX_S", "60"))
PREFETCH_BLOCK_B = 131168              # one 128 KiB block + 96 B header: the next item's prefetch
TAIL_MAX_B = 64 * 1024                 # growth below this on an OLD file is a late tail, not a fetch (AM-81: 17 KB)


def _load_json(path, default):
    try:
        with open(path) as f:
            v = json.load(f)
        return v if isinstance(v, type(default)) else default
    except (OSError, ValueError):
        return default            # absent, truncated or torn: start clean


def _save_json(path, obj):
    """tmp + fsync + os.replace — the content.py pattern; a poweroff between
    the rename and the flush left an EMPTY file in the field once."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _order_path(uri):
    import hashlib
    return os.path.join(STORE_DIR, "order-" + hashlib.sha1(uri.encode()).hexdigest()[:12] + ".json")


def _fingerprint(uris):
    import hashlib
    return hashlib.sha1("\n".join(sorted(uris)).encode()).hexdigest()


class WarmAborted(Exception):
    pass


def log(msg):
    print(f"soloistd: {msg}", file=sys.stderr, flush=True)


# --- minimal RFC6455 client (text frames, client-masked, loopback) ----------

class WS:
    def __init__(self, host, port, timeout=10.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        self.sock.sendall((f"GET / HTTP/1.1\r\nHost: {host}:{port}\r\n"
                           "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\n"
                           "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("handshake: connection closed")
            resp += chunk
        head, _, rest = resp.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError(f"handshake refused: {head[:120]!r}")
        want = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest())
        if want not in head:
            raise ConnectionError("handshake: bad Sec-WebSocket-Accept")
        self.buf = rest
        self.wlock = threading.Lock()

    def send_json(self, obj):
        data = json.dumps(obj).encode()
        mask = secrets.token_bytes(4)
        n = len(data)
        if n < 126:
            hdr = struct.pack("!BB", 0x81, 0x80 | n)
        elif n < 65536:
            hdr = struct.pack("!BBH", 0x81, 0x80 | 126, n)
        else:
            hdr = struct.pack("!BBQ", 0x81, 0x80 | 127, n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        with self.wlock:
            self.sock.sendall(hdr + mask + masked)

    def _read_exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("connection closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv_json(self, timeout=10.0):
        """Next TEXT message as JSON (fragments reassembled, pings
        answered, binary skipped). Raises socket.timeout / ConnectionError."""
        self.sock.settimeout(timeout)
        message = b""
        while True:
            b1, b2 = self._read_exact(2)
            fin, opcode = b1 & 0x80, b1 & 0x0F
            ln = b2 & 0x7F
            if ln == 126:
                (ln,) = struct.unpack("!H", self._read_exact(2))
            elif ln == 127:
                (ln,) = struct.unpack("!Q", self._read_exact(8))
            payload = self._read_exact(ln)
            if opcode == 0x9:
                mask = secrets.token_bytes(4)
                pong = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
                with self.wlock:
                    self.sock.sendall(struct.pack("!BB", 0x8A, 0x80 | len(payload)) + mask + pong)
                continue
            if opcode == 0x8:
                raise ConnectionError("server closed")
            if opcode in (0x1, 0x0):
                message += payload
                if fin:
                    try:
                        out = json.loads(message.decode())
                    except ValueError:
                        message = b""
                        continue
                    return out
            # binary / pong: skip

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


# --- entity helpers (the docs' decorations shape) -------------------------------

def _deco(ent):
    return (ent or {}).get("decorations") or {}


_COVER_RANK = {"xlarge": 4, "large": 3, "medium": 2, "small": 1, "xsmall": 0}


# Spotify's image CDN encodes the size in the id's prefix; the hash after it
# is the same image (Zero 2026-09-05: the 64 px url with the prefix swapped to
# b273 answered 200, 85 KB). Soloist hands out ONE cover, size "small" = 64 px.
_COVER_SIZE_PREFIX = {"ab67616d00004851": "ab67616d0000b273",   # 64  -> 640
                      "ab67616d00001e02": "ab67616d0000b273"}   # 300 -> 640


def _full_size(url):
    for small, big in _COVER_SIZE_PREFIX.items():
        if small in url:
            return url.replace(small, big, 1)
    return url


def _largest_cover(cover):
    """Soloist's cover[] lists several sizes; cover[0] gave the PWA a thumbnail
    where go-librespot's art was full size (owner 2026-09-05). Prefer the
    entry with the largest pixel width, then the best 'size' label, then
    the last entry (the list reads small -> large in the samples seen)."""
    best, best_key = None, None
    for i, c in enumerate(cover):
        url = c.get("url")
        if not url:
            continue
        w = c.get("width") or c.get("height") or 0
        try:
            w = int(w)
        except (TypeError, ValueError):
            w = 0
        key = (w, _COVER_RANK.get(str(c.get("size") or "").lower(), -1), i)
        if best_key is None or key > best_key:
            best, best_key = url, key
    return _full_size(best) if best else best


def entity_to_track(ent, position_ms=0):
    """A Soloist Entity -> the dialect's track dict (contract TRACK_FIELDS)."""
    if not ent or not ent.get("uri"):
        return None
    d = _deco(ent)
    cover = [c for c in ((d.get("visual_identity") or {}).get("cover") or []) if isinstance(c, dict)]
    cover_url = _largest_cover(cover)
    parent = ((d.get("parent") or {}).get("entity") or {})
    return {"uri": ent["uri"],
            "name": (d.get("identity") or {}).get("name"),
            # strings only: a creator without an identity name gave the screen
            # UI a None in the list and ", ".join() crashed vibb-ui in a loop
            # (Zero 2026-09-05)
            "artist_names": [n for n in (((c.get("entity") or {}).get("decorations") or {})
                                         .get("identity", {}).get("name")
                                         for c in (d.get("creators") or []))
                             if isinstance(n, str) and n],
            "album_cover_url": cover_url,
            "album_name": (_deco(parent).get("identity") or {}).get("name"),
            "position": int(position_ms),
            "duration": int((d.get("playback") or {}).get("duration_ms") or 0)}


# --- the engine: child supervision + WS mirror + the dialect --------------------

class Engine:
    def __init__(self):
        self.lock = threading.Lock()          # one command in flight
        self.mirror_lock = threading.Lock()
        self.child = None
        self.ws = None
        self.state = "starting"
        self.auth = {"logged_in": False, "is_active": False, "device_name": None}
        # the remembered lists (AM-60/73): order per context + metadata per
        # track, persisted under STORE_DIR; loaded once, mirrored in memory
        self.meta = _load_json(os.path.join(STORE_DIR, "meta.json"), {})
        self.orders = {}
        try:
            for name in os.listdir(STORE_DIR):
                if name.startswith("order-") and name.endswith(".json"):
                    rec = _load_json(os.path.join(STORE_DIR, name), {})
                    if rec.get("uri") and isinstance(rec.get("tracks"), list):
                        self.orders[rec["uri"]] = rec
        except OSError:
            pass
        self.ledger = _load_json(os.path.join(STORE_DIR, "ledger.json"), {})
        # the pass (4d): one thread, one queue, one abort flag, one freeze
        self.gen = 0                           # child generation: every start bumps it
        self.child_at = 0.0                    # monotonic start of the current child
        self._grace_gen = -1                   # the gen whose grace re-derive is scheduled
        self.ws_gen = -1                       # the generation the live socket belongs to
        self.node_override = None              # WARM_NODE while a pass owns the child
        self.warm = None                       # the running pass, or None
        self.warm_last = None                  # the last pass's summary
        self.warm_done = {}                    # uri -> result for every pass of the running thread (AM-87)
        self.warm_new = {}                     # uri -> {newest, added}: rows the pass found appended (AM-97)
        self._warm_queue = []
        self.lock_warm = threading.Lock()
        self.z_mb = None
        self._warm_thread = None
        self._warm_abort = threading.Event()
        self._frozen = None                    # /status snapshot while the pass owns the child
        # AM-125: a fresh process holds nothing the box started. Soloist keeps
        # its own last item across restarts — whatever IT played last, not the
        # kid's list (a session on Sonos never touches it) — and a bare resume
        # played that after every reboot. Blank until the box plays or a phone
        # session really plays, exactly like the AM-88/109 snapshot.
        self._boot_blank = True
        self._warm_owned = False               # the pass holds the child (restore in finally)
        self.cache_id = None
        self.pb = {"status": "idle", "item": None, "context": None,
                   "position": {"position_ms": 0, "timestamp_ms": 0.0, "speed": 1.0},
                   "volume": None, "options": {"shuffle": False}}
        self.pending_uri = None
        self._shrouded = False                 # AM-158: a start is still silent
        self._skip_to = None                   # AM-161: None unknown / True / False, per child
        self.box_context = None                # last context the BOX started
        self.days_left = None
        self.build = None
        self.node = None
        self.last_lines = []
        self.restarts = 0
        self.bad_key = False                   # the child said the key is no good
        self.pending_restart = None            # why a restart waits for idle (AM-52)
        self.paused_since = None
        self.pairing = False
        self.relogin_tries = 0                 # AM-111: restarts since the session was last seen
        self._relogin_gen = None               # the child a retry is already scheduled for
        self._relogin_soft = False             # AM-131: that retry still reads "starting"
        self._vol_hold = None                  # AM-134: [value, until, re-asserts left]
        self._relogin_kick = threading.Event() # AM-131: retry NOW (a tap)
        self.bound = None                      # AM-16: None unknown, True/False
        self.trial = None                      # AM-164: the build on trial + what was seen
        self._trial_lock = threading.Lock()
        self._trial_seq = 0                    # the start being watched (a newer one supersedes)
        self._trial_touch = 0.0                # the last skip/seek: the watch starts over
        self._child_bin = None                 # the file the running child was started from
        self._died = None                      # (gen, rc): the child that exited by itself
        self._down = None                      # no session since / from which gen / last probe
        self._binding = False                  # one authoritative check in flight
        self.stop = threading.Event()
        # every WS event lands in a bounded log with a sequence number;
        # waiters scan entries NEWER than the point they started waiting.
        # (A single last-event slot lost the command_result whenever the
        # state-change event that follows it arrived first — always.)
        self.events = threading.Condition()
        self.evseq = 0
        self.evlog = []
        self.evtimes = {}                      # AM-167: seq -> monotonic arrival

    # ----- state -----
    def set_state(self, s):
        if s != self.state:
            log(f"state {self.state} -> {s}")
            self.state = s

    def health(self):
        return {"state": self.state, "days_left": self.days_left, "build": self.build,
                "child": self.child.pid if self.child and self.child.poll() is None else None,
                "ws": self.ws is not None, "node": self.node, "bound": self.bound,
                "pending_restart": self.pending_restart, "pairing": self.pairing,
                "device_name": DEVICE_NAME, "warming": dict(self.warm) if self.warm else None,
                "warm_done": dict(self.warm_done),
                "warm_new": dict(self.warm_new),
                "warm_last": self.warm_last, "gen": self.gen,
                "trial": self.trial_view()}

    # ----- the child -----
    def _node_for(self, pcm):
        from vibb import audio
        if pcm == "vibb_local":
            return audio.find_local_sink()
        if pcm == "vibb_bt":
            try:
                mac = open(MAC_FILE).read().strip()
            except OSError:
                return None
            return audio.find_bt_sink(mac) if mac else None
        return pcm or None

    def current_pcm(self):
        try:
            with open(OUT_FILE) as f:
                return json.load(f).get("pcm") or "vibb_bt"
        except (OSError, ValueError):
            return "vibb_bt"

    def start_child(self, node_override=None, pin=None):
        """node_override = the pass's WARM_NODE (marks the child as the
        pass's); pin = a node the daemon asked for explicitly (/player/output);
        else the node output.json resolves to."""
        key = os.environ.get("SOLOIST_API_KEY", "")
        if not key:
            self.set_state("needs-key")
            return False
        if os.path.exists(LATCH_FILE):
            self.set_state("expired")
            return False
        os.makedirs(DATA_DIR, exist_ok=True)
        os.makedirs(CACHE_DIR, exist_ok=True)
        self.build = None   # re-read from THIS child's banner (a D1 swap changes it, AM-72)
        for f in ("ws.addr", "ws.port"):
            try:
                os.remove(os.path.join(DATA_DIR, f))
            except OSError:
                pass
        self.node_override = node_override
        # AM-62: the pass pins the child to WARM_NODE explicitly — output.json
        # says where the KID's sound goes, and every other start follows it
        self.node = node_override or pin or self._node_for(self.current_pcm())
        self.gen += 1
        self.child_at = time.monotonic()
        self.cache_id = self._ensure_cache_id()
        mb = int(read_settings().get("spotify_cache_gb", 20)) * 1024
        self.z_mb = max(100, mb)
        argv = [SOLOIST, "-n", DEVICE_NAME, "-k", key, "-D", DATA_DIR, "-C", CACHE_DIR,
                "-z", str(self.z_mb), "-w", "127.0.0.1:0"]
        if self.node:
            argv += ["-d", self.node]
        else:
            log("no sink node for the current output yet — starting unbound (audio-unbound)")
        self._child_bin = _bin_id(SOLOIST)     # AM-164: which file this child runs
        self._trial_load()
        self._skip_to = None                   # a new process may be a new build
        try:
            self.child = subprocess.Popen(argv, stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT, text=True,
                                          start_new_session=True)
        except OSError as e:
            log(f"cannot start {SOLOIST}: {e!r}")
            self.set_state("offline")
            return False
        threading.Thread(target=self._read_child, args=(self.child,), daemon=True).start()
        threading.Thread(target=self._wait_child, args=(self.child,), daemon=True).start()
        threading.Thread(target=self._ws_loop, args=(self.child,), daemon=True).start()
        threading.Thread(target=self._bind_check, args=(False,), daemon=True).start()
        self.set_state("starting")
        return True

    def _read_child(self, child):
        for line in child.stdout:
            line = line.rstrip("\n")
            self.last_lines = (self.last_lines + [line])[-20:]
            low = line.lower()
            if "expires in" in low:
                for tok in low.replace("(", " ").split():
                    if tok.isdigit():
                        self.days_left = int(tok)
                        break
            if "build" in low and self.build is None and "soloist" in low:
                # the line carries the child's own log stamp ("2026-09-06
                # 07:00:23.796: soloist 1.3.8.13 build 1788609705 (20260905) …"):
                # keep it from 'soloist' on, or every child is a "new build" and
                # the ledger forgets its warmed rows at the end of every pass (AM-84)
                self.build = line.strip()[low.index("soloist"):].strip()
            # Which line means 'bad key' is NOT documented (AM-47: bench it
            # once with a mangled key); until then the widest honest net.
            if "api key" in low or "api-key" in low or "apikey" in low:
                if any(w in low for w in ("invalid", "unauthori", "forbidden",
                                          "rejected", "denied")):
                    self.bad_key = True

    def _wait_child(self, child):
        rc = child.wait()
        if child is not self.child or self.stop.is_set():
            return
        if rc == 10:
            # PLAN-soloistd: the build expired. LATCH, persisted — a restart
            # loop here or in systemd would brick the box; the screen says
            # "Spotify trenger oppdatering" and the updater (D1) clears it.
            try:
                with open(LATCH_FILE, "w") as f:
                    f.write(f"exit 10 at {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            except OSError:
                pass
            self.set_state("expired")
            log("soloist exit 10: build expired — latched, not restarting")
            return
        if self.bad_key:
            # not a restart case: a new key arrives as a UNIT restart from
            # /soloist/configure, which starts a fresh sidecar
            self.set_state("bad-key")
            log("soloist rejected the API key — waiting for a new one")
            return
        self._died = (self.gen, rc)            # AM-164: by itself, not stopped by us
        self.set_state("offline")
        delay = RESTART_BACKOFF_S[min(self.restarts, len(RESTART_BACKOFF_S) - 1)]
        self.restarts += 1
        log(f"soloist exited rc={rc} — restarting in {delay}s "
            f"(last: {self.last_lines[-1] if self.last_lines else '-'})")
        time.sleep(delay)
        if not self.stop.is_set():
            # a pass that owned the dead child must not send its next play to
            # this one, which starts on the KID's node (AM-62 generation); the
            # pass's own finally may already have restored a child — never
            # start a second one beside it
            self.warm_abort_join("child died")
            if self.child is not None and self.child.poll() is None:
                return
            self.start_child()

    def stop_child(self, grace_s=5.0):
        child, self.child = self.child, None
        self.ws = None                        # never let a caller talk to the dead child's socket
        if child and child.poll() is None:
            try:
                child.terminate()
                child.wait(timeout=grace_s)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    child.kill()
                except OSError:
                    pass

    def restart_child(self, why):
        self._restart_for(why)

    def _restart_for(self, why, node_override=None, from_pass=False, pin=None):
        """The ONE way to restart the child (AM-62). Any restart that is not
        the pass's own first aborts the pass and waits for it to yield, so a
        pass can never send its next play to a child on the kid's node."""
        if not from_pass:
            self.warm_abort_join(why)
        log(f"restarting soloist ({why})" + (f" on {node_override}" if node_override else ""))
        self.stop_child(grace_s=1.0 if (from_pass or self.node_override) else 5.0)
        self.bound = None
        if self.state == "audio-unbound":
            self.state = "starting"
        self.start_child(node_override, pin=pin)

    # ----- the WebSocket mirror -----
    def _ws_loop(self, child):
        gen = self.gen                      # the child this socket belongs to
        addr = port = None
        for _ in range(300):                      # ws.addr/ws.port appear after start
            if child is not self.child or child.poll() is not None:
                return
            try:
                addr = open(os.path.join(DATA_DIR, "ws.addr")).read().strip()
                port = int(open(os.path.join(DATA_DIR, "ws.port")).read().strip())
                break
            except (OSError, ValueError):
                time.sleep(0.2)
        if not addr:
            return
        while child is self.child and child.poll() is None and not self.stop.is_set():
            try:
                ws = WS(addr, port, timeout=10)
            except OSError as e:
                log(f"ws connect failed: {e!r}")
                time.sleep(1)
                continue
            self.ws = ws
            self.ws_gen = gen
            try:
                ws.send_json({"type": "command", "command": "get_auth_state"})
                ws.send_json({"type": "command", "command": "get_state"})
                while child is self.child and not self.stop.is_set():
                    try:
                        msg = ws.recv_json(timeout=30)
                    except socket.timeout:
                        continue
                    self._on_event(msg)
            except (OSError, ConnectionError) as e:
                log(f"ws dropped: {e!r}")
            finally:
                self.ws = None
                ws.close()
            time.sleep(0.5)

    def _on_event(self, msg):
        t = msg.get("type")
        with self.mirror_lock:
            if t == "auth_state":
                self.auth = {"logged_in": bool(msg.get("logged_in")),
                             "is_active": bool(msg.get("is_active")),
                             "device_name": msg.get("device_name")}
                # (is_active is NOT a trigger for lifting the AM-88 snapshot:
                # every fresh child re-announces it; a phone transfer shows
                # up as a playing playback_state anyway)
                self._derive_state()
            elif t == "playback_state":
                if "volume" in msg and msg.get("volume") != self.pb.get("volume") \
                        and not self._warm_owned:
                    log(f"volume: engine {self.pb.get('volume')} -> {msg.get('volume')} (state)")
                for k in ("status", "item", "context", "position", "volume", "options"):
                    if k in msg:
                        self.pb[k] = msg[k]
                if "volume" in msg:
                    self._volume_seen(msg.get("volume"))
                if msg.get("status") == "playing" and not self._warm_owned:
                    self._frozen = None        # something real plays: live again (AM-88)
                    self._boot_blank = False   # ... and so is a phone's session (AM-125)
                if msg.get("item") and self.pending_uri == (msg["item"] or {}).get("uri"):
                    self.pending_uri = None
                self._derive_state()
                self._maybe_bind_check()
            elif t == "track_changed":
                self.pb["item"] = msg.get("item")
                self.pb["position"] = {"position_ms": 0, "timestamp_ms": time.time() * 1000,
                                       "speed": self.pb["position"].get("speed", 1.0)}
                if self.pending_uri == (msg.get("item") or {}).get("uri"):
                    self.pending_uri = None
            elif t == "playback_changed":
                self.pb["status"] = msg.get("status") or self.pb["status"]
                if self.pb["status"] == "playing" and not self._warm_owned:
                    self._boot_blank = False   # a phone resumed it: real now (AM-125)
                self.paused_since = time.monotonic() if self.pb["status"] == "paused" \
                    else (None if self.pb["status"] == "playing" else self.paused_since)
                self._maybe_bind_check()
            elif t == "position_sync":
                self.pb["position"] = msg.get("position") or self.pb["position"]
            elif t == "volume_changed":
                if msg.get("volume") != self.pb.get("volume") and not self._warm_owned:
                    # AM-126 capture: "back from Sonos the box played at 100"
                    # (owner 2026-11-30) — every change the engine reports,
                    # with the shroud's own 0 and restore in between
                    log(f"volume: engine {self.pb.get('volume')} -> {msg.get('volume')}")
                self.pb["volume"] = msg.get("volume")
                self._volume_seen(msg.get("volume"))
            elif t == "context_changed":
                self.pb["context"] = msg.get("context")
            elif t == "options_changed":
                self.pb["options"] = msg.get("options") or self.pb["options"]
        with self.events:
            self.evseq += 1
            self.evlog.append((self.evseq, msg))
            self.evtimes[self.evseq] = time.monotonic()   # AM-167: when it came
            if len(self.evtimes) > 400:
                for k in sorted(self.evtimes)[:-200]:
                    del self.evtimes[k]
            del self.evlog[:-200]
            self.events.notify_all()

    def mark(self):
        with self.events:
            return self.evseq

    # ----- AM-52: the post-update restart, only when idle -----
    def is_idle(self):
        """No track loaded, or paused for IDLE_RESTART_S: the bookmarker has
        flushed and play()'s resume falls through to the bookmark."""
        with self.mirror_lock:
            st, item, since = self.pb.get("status"), self.pb.get("item"), self.paused_since
        if st in (None, "idle") or not item:
            return True
        return st == "paused" and since is not None and time.monotonic() - since >= IDLE_RESTART_S

    def _poweroff_imminent(self):
        try:
            return 0 <= time.time() - os.path.getmtime(os.path.join(RUN_DIR, "poweroff-imminent")) < 600
        except OSError:
            return False

    def updated(self):
        """The updater swapped the binary. A fresh build is a fresh 90 days:
        drop the exit-10 latch. Restart the child now if idle, at the next
        idle moment otherwise — and never on the way down."""
        try:
            os.remove(LATCH_FILE)
        except OSError:
            pass
        if self._poweroff_imminent():
            self.pending_restart = "updated (poweroff imminent — next boot)"
            return "next-boot"
        if self.is_idle():
            self.pending_restart = None
            self.restart_child("updated")
            return "restarted"
        self.pending_restart = "updated"
        return "deferred"

    def _idle_restart_watch(self):
        while not self.stop.is_set():
            time.sleep(30)
            if self.pending_restart and self.pending_restart == "updated" and self.is_idle() \
                    and not self._poweroff_imminent():
                self.pending_restart = None
                self.restart_child("updated, box idle")

    # ----- AM-164: the build on trial -----
    def _trial_load(self):
        """The trial root recorded (the updater's state file, read-only
        here) joined with this witness's own notes on it (TRIAL_FILE: the
        verdict, the silent starts — they outlive this process). Returns
        the updater's state."""
        st = _load_json(UPDATE_STATE_FILE, {})
        t = st.get("trial")
        with self._trial_lock:
            if not isinstance(t, dict) or not t.get("etag"):
                self.trial = None
                try:
                    os.remove(TRIAL_FILE)
                except OSError:
                    pass
                return st
            cur = self.trial
            if cur is None or cur.get("etag") != t["etag"]:
                note = _load_json(TRIAL_FILE, {})
                if note.get("etag") != t["etag"]:
                    note = {}
                cur = {"etag": t["etag"], "version": t.get("version"),
                       "prev_version": t.get("prev_version"), "since": t.get("since"),
                       "verdict": note.get("verdict"), "why": note.get("why"),
                       "at": note.get("at"), "silent": int(note.get("silent") or 0)}
                log(f"trial: {cur['version']} is on trial (previous: {cur['prev_version']})"
                    + (f" — verdict so far: {cur['verdict']}" if cur["verdict"] else
                       f" — {cur['silent']} silent start(s) so far" if cur["silent"] else
                       " — it has to play once"))
            prev = st.get("prev") if isinstance(st.get("prev"), dict) else {}
            cur["session"] = bool(prev.get("session"))
            self.trial = cur
        return st

    def _trial_save(self):
        t = self.trial
        if t is not None:
            try:
                _save_json(TRIAL_FILE, {k: t.get(k) for k in ("etag", "verdict", "why", "at", "silent")})
            except OSError as e:
                log(f"trial: could not write {TRIAL_FILE}: {e.strerror or e}")

    def _trial_on(self):
        """A trial without a verdict, AND the running child is the build on
        trial: the updater swaps the file under a playing child (AM-52), and
        what THAT child does says nothing about the new build. Never the
        pass's child either — it plays into the null sink."""
        t = self.trial
        return (t is not None and not t.get("verdict")
                and self._child_bin is not None and self._child_bin == _bin_id(SOLOIST)
                and not self._warm_owned and self.node_override is None)

    def trial_view(self):
        t = self.trial
        if t is None:
            return None
        out = {k: t.get(k) for k in ("etag", "version", "prev_version", "since",
                                     "verdict", "why", "at", "silent")}
        out["active"] = self._trial_on()
        return out

    def trial_pending(self):
        """ "passed" | "failed" while root has not carried it out, else None."""
        t = self.trial
        return (t or {}).get("verdict") or None

    def _trial_verdict(self, verdict, why):
        with self._trial_lock:
            t = self.trial
            if t is None or t.get("verdict"):
                return False
            t.update(verdict=verdict, why=why, at=time.time())
            self._trial_save()
        if verdict == "passed":
            log(f"trial: PASSED — {t['version']} plays ({why}); the build stays")
        else:
            log(f"trial: FAILED — {t['version']}: {why}; asking for {t['prev_version']} back")
        return True

    def trial_settled(self):
        """The updater changed its state file (POST /soloist/trial): read it
        again. A build this witness failed that is now in `rejected` has been
        swapped away under the running child — restart on the previous build
        AT ONCE (it does not play; there is no idle moment to wait for)."""
        old = self.trial
        st = self._trial_load()
        new = self.trial
        gone = old is not None and (new is None or new.get("etag") != old.get("etag"))
        if gone and old.get("verdict") == "failed" and any(
                isinstance(r, dict) and r.get("etag") == old.get("etag")
                for r in (st.get("rejected") or [])):
            if self._poweroff_imminent() or self.pairing:
                log(f"trial: {old['version']} was rolled back — the next child "
                    f"start runs {old['prev_version']}")
            else:
                log(f"trial: {old['version']} was rolled back — restarting on "
                    f"{old['prev_version']} now")
                threading.Thread(target=self._restart_for,
                                 args=(f"rolled back to {old['prev_version']}",),
                                 daemon=True).start()
        return self.trial_view()

    def trial_saw(self, path, body):
        """Every /player/* command, BEFORE it runs. A new start, a pause or a
        resume ends the watch on the start before it — what sounds from here
        on is no longer that start's doing. A skip or a seek starts its 30 s
        over: the engine may honestly buffer again."""
        if self.trial is None:
            return
        if path in ("/player/next", "/player/prev", "/player/seek"):
            self._trial_touch = time.monotonic()
        elif path in ("/player/play", "/player/pause", "/player/resume", "/player/playpause"):
            self._trial_seq += 1

    def trial_start(self, what):
        """The box asked the engine to play — a list (play() came back) or
        its own resume: watch whether it sounds. The resume counts because
        a second tap on a card that is "loaded" sends no new play at all
        (the daemon's already-loaded shortcut): what a kid in front of a
        silent box presses next is the play button. (The pass never comes
        this way — it talks to the child directly, into the null sink, and
        proves nothing either way.)"""
        if not self._trial_on():
            return
        self._trial_seq += 1
        self._trial_touch = time.monotonic()
        threading.Thread(target=self._trial_observe,
                         args=(self._trial_seq, self.gen, what or "a resume"),
                         daemon=True).start()

    def _trial_sample(self):
        """Ask the engine where it is (get_state is answered by a fresh
        playback_state) and read it: status, the position NOW, the binding."""
        ws = self.ws
        if ws is not None:
            since = self.mark()
            try:
                ws.send_json({"type": "command", "command": "get_state"})
                self.wait_event("playback_state", 1.0, since)
            except OSError:
                pass
        with self.mirror_lock:
            status = self.pb.get("status")
            pos = dict(self.pb.get("position") or {})
        ms = pos.get("position_ms") or 0
        if status == "playing" and pos.get("timestamp_ms"):
            ms += (time.time() * 1000 - pos["timestamp_ms"]) * (pos.get("speed") or 1.0)
        return {"status": status, "pos": ms, "at": time.monotonic(), "bound": self.bound}

    def _trial_sounds(self, a, b):
        """Two looks in a row: playing both times, the position moved at
        least half as fast as the clock, the stream proven on our node."""
        return (a["status"] == "playing" and b["status"] == "playing"
                and b["pos"] - a["pos"] >= 500 * (b["at"] - a["at"])
                and self.bound is True and bool(self.node)
                and not self._warm_owned and self.node_override is None)

    def _trial_sink_there(self):
        from vibb import audio
        return any(obj.get("type") == "PipeWire:Interface:Node"
                   and ((obj.get("info") or {}).get("props") or {}).get("node.name") == self.node
                   for obj in audio.pw_dump()) if self.node else False

    def _trial_observe(self, seq, gen, uri):
        t0 = time.monotonic()
        last, what, nothing = None, None, None
        while True:
            if self.stop.wait(TRIAL_POLL_S):
                return
            t = self.trial
            if seq != self._trial_seq or t is None or t.get("verdict"):
                return                         # superseded: this start proves nothing
            if self._poweroff_imminent():
                return
            after = time.monotonic() - t0
            died = self._died
            if died is not None and died[0] == gen:
                what = f"the child exited rc={died[1]} {after:.0f} s after the start"
                break
            if self.gen != gen or self.child is None:
                if self.gen == gen and self.bound is False and self.state == "audio-unbound":
                    # AM-16 found the stream somewhere else and stopped the
                    # child. The build's doing only if the sink was THERE.
                    if self._trial_sink_there():
                        what = f"its stream was not on {self.node}, which is there"
                    else:
                        nothing = f"the sink {self.node} is gone"
                else:
                    nothing = "the child was restarted"
                break
            cur = self._trial_sample()
            if last is not None and self._trial_sounds(last, cur):
                self._trial_verdict("passed", f"{uri} sounded {after:.0f} s after its "
                                              f"start, stream on {self.node}")
                return
            last = cur
            if time.monotonic() >= max(t0, self._trial_touch) + TRIAL_START_S:
                if cur["status"] == "buffering":
                    what = (f"still buffering at {int(cur['pos'])} ms "
                            f"{after:.0f} s after the start")
                elif cur["status"] == "playing" and cur["pos"] < 1000:
                    what = (f"says playing, but the position stands at {int(cur['pos'])} ms "
                            f"{after:.0f} s after the start")
                else:
                    nothing = (f"status {cur['status']}, position {int(cur['pos'])} ms, "
                               f"stream bound: {cur['bound']}")
                break
        if what is None:
            log(f"trial: the start of {uri} proves nothing ({nothing})")
            return
        if not _trial_net_up():
            log(f"trial: the start of {uri} did not sound ({what}) — but the network "
                "is not up: proves nothing")
            return
        with self._trial_lock:
            t = self.trial
            if t is None or t.get("verdict") or seq != self._trial_seq:
                return
            t["silent"] = n = int(t.get("silent") or 0) + 1
            self._trial_save()
        if n >= TRIAL_SILENT_STARTS:
            self._trial_verdict("failed", f"{n} starts in a row did not sound, the "
                                          f"network up — the last: {what}")
        else:
            log(f"trial: the start of {uri} did not sound ({what}) — {n} of "
                f"{TRIAL_SILENT_STARTS}, {t['version']} stays for now")

    def _trial_watch(self):
        """The other way to fail: the build cannot be brought up at all.
        Counted only while every piece of the evidence holds — see
        TRIAL_DOWN_S; anything else starts the count over."""
        hold = float("-inf")
        while not self.stop.wait(TRIAL_TICK_S):
            t = self.trial
            if t is None:
                continue
            state = self.state
            if (not self._trial_on() or not t.get("session") or self.pairing
                    or state not in ("offline", "starting", "needs-pair")
                    or self._poweroff_imminent()):
                # ok / audio-unbound: there IS a session. needs-key, bad-key,
                # expired, pairing: not this build's doing. No session before
                # the swap: a box that was not logged in proves nothing.
                self._down = None
                continue
            now = time.monotonic()
            if now < hold:
                continue
            d = self._down
            if d is None:
                d = self._down = {"since": now, "gen": self.gen, "probe": float("-inf")}
            if now - d["probe"] >= TRIAL_PROBE_EVERY_S:
                if not _trial_net_up():
                    self._down = None          # offline proves nothing: start over
                    hold = now + TRIAL_PROBE_EVERY_S
                    continue
                d["probe"] = now
            restarts = self.gen - d["gen"]
            if now - d["since"] >= TRIAL_DOWN_S and restarts >= TRIAL_DOWN_RESTARTS:
                self._down = None
                self._trial_verdict(
                    "failed", f"no session in {now - d['since']:.0f} s and {restarts} "
                              f"restarts of the child, the network up all the while "
                              f"(state {state}) — {t['prev_version']} had one")

    # ----- 5b: pairing -----
    def pair(self):
        """`soloist --pair`: the phone's Spotify app picks the box under
        Devices; the child stores the session in the data dir and exits.
        One owner of the data dir at a time: the normal child is stopped
        for the duration, then started again."""
        key = os.environ.get("SOLOIST_API_KEY", "")
        if not key:
            return "needs-key"
        if self.pairing:
            return "already"
        self.pairing = True
        threading.Thread(target=self._pair_run, args=(key,), daemon=True).start()
        return "pairing"

    def _pair_run(self, key):
        try:
            self.warm_abort_join("pair")
            self.stop_child()
            self.set_state("pairing")
            r = subprocess.run([SOLOIST, "-n", DEVICE_NAME, "-k", key, "-D", DATA_DIR, "-p"],
                               capture_output=True, text=True, timeout=PAIR_MAX_S)
            log(f"pair exited rc={r.returncode}: {(r.stdout or r.stderr).strip()[-120:]}")
        except subprocess.TimeoutExpired:
            # never repr() this one: it carries the argv, and the argv
            # carries the API key — it landed in the journal on the first
            # cutover (2026-11-29)
            log(f"pair timed out after {PAIR_MAX_S:.0f}s — nobody picked "
                f"\"{DEVICE_NAME}\" in the Spotify app; tap Pair again")
        except OSError as e:
            log(f"pair failed: {e.__class__.__name__}: {e.strerror or e}")
        finally:
            self.pairing = False
            self.state = "starting"
            self.start_child()

    def _maybe_bind_check(self):
        """AM-16: Soloist may create its stream lazily on the first play, so
        the AUTHORITATIVE check runs whenever audio is playing and the
        binding is not yet proven — one at a time. (Under mirror_lock.)"""
        if self.pb.get("status") == "playing" and self.bound is not True and not self._binding:
            self._binding = True
            threading.Thread(target=self._bind_check, args=(True,), daemon=True).start()

    def _derive_after_grace(self, gen):
        """One re-derive per child at the end of RESTORE_GRACE_S: a child that
        never logged in is then honestly needs-pair. (Under mirror_lock.)"""
        if self._grace_gen == gen:
            return
        self._grace_gen = gen
        def run():
            time.sleep(max(0.0, self.child_at + RESTORE_GRACE_S - time.monotonic()) + 0.05)
            if self.gen != gen:
                return
            with self.mirror_lock:
                self._derive_state()
        threading.Thread(target=run, daemon=True).start()

    def _session_seen(self):
        """AM-111: remember, across restarts, that this data dir once held a
        working session. (Under mirror_lock.)"""
        self.relogin_tries = 0
        if os.path.exists(SESSION_SEEN_FILE):
            return
        try:
            os.makedirs(os.path.dirname(SESSION_SEEN_FILE), exist_ok=True)
            with open(SESSION_SEEN_FILE, "w") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S\n"))
        except OSError:
            pass

    def _maybe_relogin(self):
        """AM-111: needs-pair on a box that has been logged in = a session
        that did not restore (no network yet, a DNS or Spotify blip).
        Restart the child on RELOGIN_BACKOFF_S until it logs in. Never while
        pairing (the pair owns the data dir) and once per child. (Under
        mirror_lock.)"""
        gen = self.gen
        if self.pairing or self._relogin_gen == gen \
                or not os.path.exists(SESSION_SEEN_FILE):
            return
        self._relogin_gen = gen
        self._relogin_soft = self.relogin_tries < RELOGIN_STARTING_TRIES
        self._relogin_kick.clear()
        delay = RELOGIN_BACKOFF_S[min(self.relogin_tries, len(RELOGIN_BACKOFF_S) - 1)]
        self.relogin_tries += 1
        n = self.relogin_tries
        log(f"session not restored (this box has been logged in) — "
            f"retry {n} in {delay:g}s")

        def run():
            route0 = _has_default_route()
            end = time.monotonic() + delay
            why = None
            while True:
                left = end - time.monotonic()
                if left <= 0:
                    break
                if self.stop.wait(min(1.0, left)):
                    return
                if self._relogin_kick.is_set():
                    why = "a tap"
                    break
                if route0 is False and _has_default_route():
                    why = "network up"
                    break
            with self.mirror_lock:
                still = (self.gen == gen and self.state in ("needs-pair", "starting")
                         and not self.pairing and not self.auth["logged_in"])
            if still:
                self._restart_for(f"session not restored, retry {n}"
                                  + (f" — {why}" if why else ""))
        threading.Thread(target=run, daemon=True).start()

    def _hold_volume(self, v, for_s=None):
        """AM-134: from now (for for_s seconds, or until told otherwise) the
        engine's volume is v; a change it makes by itself is put back."""
        if v is None:
            self._vol_hold = None
            return
        until = float("inf") if for_s is None else time.monotonic() + for_s
        self._vol_hold = [int(v), until, VOL_HOLD_MAX]

    def _volume_seen(self, v):
        """An engine volume event. (Under mirror_lock, on the WebSocket
        reader: send only, never wait for the answer here.)"""
        h = self._vol_hold
        if h is None or v is None or self._warm_owned:
            return
        if time.monotonic() > h[1]:
            self._vol_hold = None
            return
        if int(v) == h[0] or h[2] <= 0:
            return
        h[2] -= 1
        log(f"volume: the engine went to {v} by itself — put back to {h[0]}")
        ws = self.ws
        if ws is not None:
            try:
                ws.send_json({"type": "command", "command": "set_volume", "volume": h[0]})
            except OSError:
                pass

    def set_volume(self, v):
        """The box's own volume command: a running hold follows it."""
        h = self._vol_hold
        if h is not None:
            h[0], h[2] = int(v), VOL_HOLD_MAX
        ok, r = self.cmd("set_volume", volume=int(v))
        if ok:
            # AM-162: the engine TOOK the level (command_result); its
            # volume_changed comes after. play() reads the mirror for "what
            # the box last set" — a start right behind a volume press read
            # the old level, shrouded from it and gave THAT back (the
            # player sets the box level and plays in the same breath; the
            # fake lost this race one run in four). The mirror carries the
            # box's own level from the moment the engine accepted it; the
            # event then confirms it, and AM-126's line is written here.
            with self.mirror_lock:
                old = self.pb.get("volume")
                if old != int(v):
                    if not self._warm_owned:
                        log(f"volume: engine {old} -> {int(v)}")
                    self.pb["volume"] = int(v)
        return ok, r

    def relogin_kick(self):
        """AM-131: a Spotify tap while a session restore is pending retries
        at once instead of waiting out the ladder step."""
        with self.mirror_lock:
            pending = (self._relogin_gen == self.gen and not self.auth["logged_in"]
                       and not self.pairing)
        if pending:
            self._relogin_kick.set()
        return pending

    def _derive_state(self):
        if self.state in ("expired", "needs-key", "bad-key"):
            return
        if self.auth["logged_in"]:
            self._session_seen()
        if not self.auth["logged_in"]:
            if (self.child is not None and self.child.poll() is None
                    and time.monotonic() - self.child_at < RESTORE_GRACE_S):
                self.set_state("starting")     # the session is still being restored
                self._derive_after_grace(self.gen)
            else:
                self._maybe_relogin()
                soft = (self._relogin_soft and self._relogin_gen == self.gen
                        and not self.pairing)
                self.set_state("starting" if soft else "needs-pair")
        elif self.node is None or self.bound is False:
            self.set_state("audio-unbound")
        else:
            self.set_state("ok")

    def _bind_check(self, authoritative):
        """AM-16 / bench B9: is the soloist stream linked to the sink we
        pinned, and nothing else? Informational at start (the stream may
        not exist yet); AUTHORITATIVE within 2 s of the first playing
        event — a mis-bound child is paused and killed, and the state is
        audio-unbound (fail closed, never 'some other sink')."""
        from vibb import audio
        try:
            self._bind_check_body(audio, authoritative)
        finally:
            if authoritative:
                self._binding = False

    def _is_our_stream(self, props):
        """The child's output stream. Field 2026-09-05: it is node.name
        "spotify" / application.name "Spotify" — nothing says "soloist", so
        the old substring match never found it. The child's pid is the
        authoritative key; the names are the fallback for a dump without
        application.process.id."""
        if props.get("media.class") != "Stream/Output/Audio":
            return False
        pid = props.get("application.process.id")
        child = self.child.pid if self.child and self.child.poll() is None else None
        if pid is not None and child is not None:
            try:
                return int(pid) == child
            except (TypeError, ValueError):
                pass
        names = " ".join(str(props.get(k) or "") for k in ("node.name", "application.name", "media.name")).lower()
        return "spotify" in names or "soloist" in names

    def _bind_check_body(self, audio, authoritative, delay=None):
        time.sleep((2.0 if authoritative else 0.5) if delay is None else delay)
        dump = audio.pw_dump()
        if not dump:
            return                                  # no graph to ask: unknown
        streams = [obj for obj in dump
                   if obj.get("type") == "PipeWire:Interface:Node"
                   and self._is_our_stream((obj.get("info") or {}).get("props") or {})]
        if not streams:
            self.bound = None if not authoritative else self.bound
            log("bind check: no soloist stream node yet" + ("" if authoritative else " (lazy?)"))
            return
        sinks = set()
        for s in streams:
            sinks |= audio._linked_sinks(dump, s["id"])
        ok = bool(self.node) and sinks == {self.node}
        self.bound = ok
        if ok:
            log(f"bind check: soloist stream on {self.node} OK")
            with self.mirror_lock:
                self._derive_state()
            return
        log(f"bind check FAILED: stream linked to {sorted(sinks) or 'nothing'}, wanted {self.node}")
        if authoritative:
            try:
                self.cmd("pause")
            except OSError:
                pass
            self.stop_child()
            self.set_state("audio-unbound")

    def wait_event(self, etype, timeout, since=None, pred=None):
        """The first event of type `etype` logged AFTER `since` (a mark()),
        or None at the timeout."""
        end = time.monotonic() + timeout
        with self.events:
            seen = self.evseq if since is None else since
            while True:
                for seq, m in self.evlog:
                    if seq > seen and m.get("type") == etype and (pred is None or pred(m)):
                        return m
                rem = end - time.monotonic()
                if rem <= 0:
                    return None
                self.events.wait(rem)

    # ----- commands -----
    def cmd(self, command, timeout=None, **fields):
        """Send one command; the reply is the command_result/error frame
        (async: state changes arrive as events). Raises OSError when there
        is no live WebSocket — the dialect's 'unreachable'.

        QUERY commands (get_auth_state, get_state, get_queue) get NO
        command_result — their answer IS the event (Soloist docs, and the
        Zero 2026-09-05: queue_changed in 40 ms while this waited the full
        timeout for an ack that never comes — the whole reason the Sonos
        hand-off's listing overran the daemon's 5 s)."""
        ws = self.ws
        if ws is None:
            raise OSError("soloist websocket not connected")
        since = self.mark()
        ws.send_json({"type": "command", "command": command, **fields})
        if command in QUERY_COMMANDS:
            return True, {"type": "command_result", "command": command, "query": True}
        end = time.monotonic() + (CMD_TIMEOUT_S if timeout is None else timeout)
        while True:
            m = self.wait_event("command_result", 0.2, since,
                                lambda x: x.get("command") in (command, None))
            if m:
                return True, m
            e = self.wait_event("error", 0.0, since)
            if e:
                return False, e
            if time.monotonic() >= end:
                return False, {"type": "error", "message": "timeout"}

    # ----- the dialect -----
    # ----- 4d: the silent pass (AM-62..81) -----
    def _ensure_cache_id(self):
        """A random id written into CACHE_DIR at first child start: a restore,
        a cache wipe or a -z shrink gives a different one, and the ledger's
        `warmed` for the old id is worthless (AM-72)."""
        try:
            with open(CACHE_ID_FILE) as f:
                v = f.read().strip()
            if v:
                return v
        except OSError:
            pass
        v = secrets.token_hex(8)
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(CACHE_ID_FILE, "w") as f:
                f.write(v)
        except OSError:
            pass
        return v

    def _ledger_save(self):
        try:
            _save_json(os.path.join(STORE_DIR, "ledger.json"), self.ledger)
        except OSError as e:
            log(f"ledger: {e!r}")

    def _ledger_entry(self, uri):
        """The ledger row for uri, with `warmed` emptied when the cache it was
        warmed into is not this one (cache id, a smaller -z, a new build)."""
        e = self.ledger.get(uri) or {}
        stamp = {"cache_id": self.cache_id, "z_mb": self.z_mb, "build": self.build}
        reset = (e.get("cache_id") != stamp["cache_id"]
                 or (e.get("z_mb") or 0) > (stamp["z_mb"] or 0)
                 or (self.build and e.get("build") and e.get("build") != self.build)
                 or (e.get("warmed_at") and time.time() - e["warmed_at"] > WARM_LEDGER_TTL_S))
        if reset and e.get("warmed"):
            log(f"ledger: {uri}: forgetting {len(e['warmed'])} warmed rows "
                f"(cache/size/build changed or {WARM_LEDGER_TTL_S // 86400} days old)")
            e["warmed"] = []
            e["verified_at"] = None
        if e.get("v") != LEDGER_V:
            # a row written by an older sidecar: its 'complete' cannot be
            # trusted (v1 judged it from one window) — the warmed rows stand,
            # one verify walk to the context's real end is owed
            if e.get("warmed"):
                log(f"ledger: {uri}: v{e.get('v') or 1} -> v{LEDGER_V}: one verify walk owed")
            e["complete"] = False
            e["verified_at"] = None
            e["v"] = LEDGER_V
            rec = self.orders.get(uri)
            if rec:
                rec["complete"] = False
        e.update(stamp)
        e.setdefault("warmed", [])
        e.setdefault("unavailable", [])
        self.ledger[uri] = e
        return e

    def warm_start(self, uri, budget=None):
        """POST /cache/download: queue a context for the pass (duplicates
        coalesced) and start the pass thread if none runs. Answers at once:
        {done: true} when the ledger says so and it was verified within
        WARM_VERIFY_S (no restart at all, AM-72), else {queued: true}."""
        if not uri or not uri.startswith("spotify:"):
            return 400, {"error": "bad-uri"}
        e = self._ledger_entry(uri)
        rec = self.orders.get(uri) or {}
        if (e.get("result") == "done" and e.get("complete") and rec.get("tracks")
                and set(rec["tracks"]) <= set(e["warmed"]) | set(e["unavailable"])
                and e.get("verified_at") and time.time() - e["verified_at"] < WARM_VERIFY_S):
            return 200, {"done": True, "uri": uri, "warmed": len(e["warmed"])}
        with self.lock_warm:
            if uri not in self._warm_queue and not (self.warm and self.warm.get("uri") == uri):
                self._warm_queue.append({"uri": uri, "budget": budget or {}})
            if self._warm_thread is None or not self._warm_thread.is_alive():
                self._warm_abort.clear()
                self.warm_done = {}
                self.warm_new = {}
                self._warm_thread = threading.Thread(target=self._warm_run, daemon=True)
                self._warm_thread.start()
        return 202, {"queued": True, "uri": uri, "queue": len(self._warm_queue)}

    def warm_abort_join(self, why, timeout=20.0):
        """Abort a running pass and wait for it to yield the child (restored
        onto the kid's node by the pass's own finally). No-op without a pass,
        and never from the pass thread itself."""
        t = self._warm_thread
        if not t or not t.is_alive() or t is threading.current_thread():
            return False
        log(f"warm: abort ({why})")
        self._warm_abort.set()
        with self.lock_warm:
            self._warm_queue.clear()
        t.join(timeout)
        return True

    def _step(self, fn, *a, **kw):
        """One command under ENGINE.lock — taken with a bounded wait so an
        abort (set by a Handler that HOLDS the lock while it joins us) is
        seen instead of deadlocking (AM-66)."""
        while True:
            if self._warm_abort.is_set():
                raise WarmAborted("abort")
            if self.lock.acquire(timeout=0.2):
                try:
                    return fn(*a, **kw)
                finally:
                    self.lock.release()

    def _check(self, gen):
        if self._warm_abort.is_set():
            raise WarmAborted("abort")
        if self.gen != gen or self.child is None or self.child.poll() is not None:
            raise WarmAborted("child changed")
        if self._poweroff_imminent():
            raise WarmAborted("poweroff imminent")
        if self.warm and time.monotonic() > self.warm["_until_mono"]:
            raise WarmAborted("budget")

    def _wait_ready(self, timeout, gen=None, abortable=False):
        """A live socket to the current child AND a restored session: the
        Zero's child says 'restoring session' and logs in ~1 s after it is
        up, and a play sent in that window answers 'command requires
        authentication' (first pass on the Zero, 2026-09-05 23:05)."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self._wait_ws(0.1, gen, abortable) and self.auth.get("logged_in"):
                return True
        return False

    def _wait_ws(self, timeout, gen=None, abortable=False):
        """A live socket to the CURRENT child (gen None = whatever is current).
        Only the pass itself treats the abort flag as a reason to stop
        waiting — a Handler that just aborted the pass must keep waiting for
        the restored child."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.ws is not None and self.ws_gen == (self.gen if gen is None else gen):
                return True
            if abortable and self._warm_abort.is_set():
                raise WarmAborted("abort")
            time.sleep(0.1)
        return False

    def _cache_files(self):
        root = os.path.join(CACHE_DIR, "cache")
        out = {}
        try:
            buckets = list(os.scandir(root))
        except OSError:
            return out
        for b in buckets:
            if not b.is_dir():
                continue
            try:
                for f in os.scandir(b.path):
                    if f.is_file():
                        out[f.path] = f.stat().st_size
            except OSError:
                pass
        return out

    def _dwell(self, gen, duration_ms, before):
        """Wait until the track Soloist is playing (silently) is WHOLE in the
        cache (AM-71): per-file deltas over the whole tree; the largest new
        file must reach WARM_FILL of duration x WARM_MIN_KBPS and then stop
        growing for WARM_QUIET_S. The next item's one-block prefetch
        (PREFETCH_BLOCK_B) and temp files never count. Returns 'fetched',
        'cached' (nothing new needed) or 'stalled'."""
        dur_s = max(1.0, (duration_ms or 0) / 1000.0)
        need = int(WARM_FILL * dur_s * WARM_MIN_KBPS * 125)
        cap = max(WARM_CAP_MIN_S, dur_s * 160 * 125 / WARM_CAP_RATE)
        # `before` was taken BEFORE the play/skip that started this fetch: the
        # Zero fetches a whole track in ~2 s, so a baseline taken here would
        # already contain it and read as 'cached'
        t0 = time.monotonic()
        last_size, last_growth, seen_any = 0, t0, False
        first_growth = t0
        while True:
            time.sleep(WARM_TICK_S)
            self._check(gen)
            now = self._cache_files()
            best = 0
            for path, size in now.items():
                was = before.get(path)
                if was is None:
                    if size == PREFETCH_BLOCK_B:
                        continue                  # the next item's first block
                elif size - was < TAIL_MAX_B:
                    # the PREVIOUS fetch's late tail (AM-81: 17 KB at 5 s) landing
                    # during this dwell — first Zero pass: every cached track
                    # right after a fetched one read as 'stalled' on it
                    continue
                elif size <= was:
                    continue
                # a file that grew is judged WHOLE (a partial from an earlier
                # play completes with a small delta; the file, not the delta,
                # must reach `need`)
                best = max(best, size)
            t = time.monotonic()
            if best > last_size:
                if not seen_any:
                    first_growth = t
                last_size, last_growth, seen_any = best, t, True
            if seen_any and best >= need and t - last_growth >= WARM_QUIET_S:
                return "fetched"
            if not seen_any and t - t0 >= WARM_SETTLE_S:
                return "cached"                   # nothing new: it was already here
            why = None
            if seen_any and t - last_growth >= WARM_STALL_S:
                why = f"no growth for {WARM_STALL_S:.0f}s"
            elif t - t0 > cap:
                why = f"the {cap:.0f}s cap"
            if why:
                log(dwell_stall_line(self._current_uri(), last_size, need, dur_s,
                                     (last_growth - first_growth) if seen_any else 0.0,
                                     t - t0, why))
                return "stalled"

    def _current_uri(self):
        with self.mirror_lock:
            return ((self.pb.get("item") or {}).get("uri"))

    def _current_duration(self):
        with self.mirror_lock:
            item = self.pb.get("item") or {}
        return ((item.get("decorations") or {}).get("playback") or {}).get("duration_ms")

    def _queue_ends(self):
        """AM-41: after a track_changed, is the context done? True when the
        next entry is autoplay or nothing is upcoming."""
        since = self.mark()
        self.cmd("get_queue", limit=1)
        q = self.wait_event("queue_changed", LISTING_WAIT_S, since) or {}
        upc = q.get("upcoming") or []
        return not upc or upc[0].get("source") != "context"

    def _warm_run(self):
        """The pass thread: every queued context in turn on ONE child pinned
        to WARM_NODE, then the child restored onto the kid's node. Whatever
        happens, the finally restores and lifts the freeze. An ask that lands
        while the restore is in flight is not lost: one more round."""
        while True:
            self._warm_round()
            with self.lock_warm:
                if not self._warm_queue or self._warm_abort.is_set() or self.stop.is_set():
                    return

    def _warm_round(self):
        self._warm_owned = False
        try:
            while not self.stop.is_set():
                with self.lock_warm:
                    if not self._warm_queue:
                        break
                    job = self._warm_queue.pop(0)
                uri = job["uri"]
                started = time.time()
                self.warm = {"uri": uri, "idx": 0, "n": None, "started": started,
                             "until": started + WARM_PASS_MAX_S, "result": None,
                             "_until_mono": time.monotonic() + WARM_PASS_MAX_S}
                result = "error"
                try:
                    result = self._warm_one(uri)
                except WarmAborted as e:
                    result = f"aborted: {e}"
                except Exception as e:
                    log(f"warm: {uri}: {e!r}")
                    result = f"error: {e.__class__.__name__}"
                e = self._ledger_entry(uri)
                e["result"] = result
                e["warmed_at"] = time.time()
                self._ledger_save()
                self.warm["result"] = result
                self.warm_last = {k: v for k, v in self.warm.items() if not k.startswith("_")}
                self.warm_done[uri] = result
                log(f"warm: {uri}: {result} ({len(e['warmed'])} warmed)")
                if result.startswith(("aborted", "error", "engine")):
                    break
        finally:
            # ownership lives on self, not in a return value: an abort raised
            # mid-track must still hand the child back (the W3 hole)
            if self._warm_owned:
                self._warm_restore()
            # `warming` stays up until the child is back on the kid's node:
            # the daemon, idle and the tests read "pass over" as "child handed
            # back" (W1 raced the restore under suite load). The /status
            # snapshot is NOT dropped here: the restored Soloist remembers its
            # own last item — the last track the pass warmed — and the PWA
            # showed that instead of the kid's track (owner, 2026-09-06,
            # AM-88). It stands until the kid or the phone acts.
            self.warm = None
            self._warm_abort.clear()

    def _warm_own(self):
        """Take the child: freeze /status, restart on WARM_NODE, shroud."""
        from vibb import audio
        dump = audio.pw_dump() or []
        if audio._node_named(dump, WARM_NODE) is None:
            raise WarmAborted(f"no {WARM_NODE} sink")
        self._frozen = self.status()
        self._frozen.update({"stopped": True, "paused": False})
        self._warm_owned = True                # from here on the finally restores
        self._restart_for("warm", node_override=WARM_NODE, from_pass=True)
        gen = self.gen
        if not self._wait_ready(15, gen, abortable=True):
            raise WarmAborted("engine not ready")
        self._step(self.cmd, "set_volume", volume=0)
        return gen

    def _warm_restore(self):
        """Give the child back on the kid's node; lift the freeze only once
        the new child is up (AM-64's edge) — a still-frozen status meanwhile."""
        try:
            self._restart_for("warm end", from_pass=True)
            self._wait_ws(15)
        except WarmAborted:
            pass
        except Exception as e:
            log(f"warm: restore failed ({e!r}) — audio-unbound until the next restart")
        self._warm_owned = False
        if self.node == WARM_NODE:
            self.set_state("audio-unbound")

    def _trim_after(self, uri, e, order, cur):
        """The context ended at `cur`: rows remembered AFTER it are gone from
        the list — removed at the tail, which the start-window fingerprint
        cannot see (AM-87). The order is cut there and those rows leave
        `warmed`, so the listing and the bookmark rule stop naming them."""
        if not cur or cur not in order or order.index(cur) >= len(order) - 1:
            return
        keep = order.index(cur) + 1
        gone = order[keep:]
        del order[keep:]
        rec = self.orders.get(uri)
        if rec:
            rec["tracks"] = list(order)
            try:
                _save_json(_order_path(uri), rec)
            except OSError:
                pass
        e["warmed"] = [u for u in e["warmed"] if u not in gone]
        log(f"warm: {uri}: {len(gone)} trailing rows gone from the list")

    def _rows_before(self, uri, e, order):
        """AM-157: standing on the FIRST remembered row — does the list begin
        earlier? A context that lands late is remembered from a window, and
        `previous` shows 10 rows at most (AM-59). Rows the queue shows before
        the first remembered one go in FRONT of the order (never appended:
        _remember's window rule would put them after the last row), and the
        order is not 'complete' until a pass has warmed them. Returns how
        many; 0 when nothing lies before it — or Soloist did not answer."""
        try:
            tracks, _fresh = self._step(self._queue_rows)
        except OSError:
            return 0
        seen = [t["uri"] for t in (tracks or [])]
        if not order or order[0] not in seen:
            return 0
        add = []
        for u in seen[:seen.index(order[0])]:
            if u not in order and u not in add:
                add.append(u)
        if not add:
            return 0
        for t in tracks:
            if t["uri"] in add:
                self.meta[t["uri"]] = t["track"]
        order[:0] = add
        e["complete"] = False
        rec = self.orders.get(uri)
        if rec:
            rec["tracks"] = list(order)
            rec["remembered_at"] = time.time()
            rec["complete"] = False
            try:
                _save_json(_order_path(uri), rec)
                _save_json(os.path.join(STORE_DIR, "meta.json"), self.meta)
            except OSError as ex:
                log(f"store: {ex!r}")
        log(f"warm: {uri}: {len(add)} rows before the first remembered row")
        return len(add)

    def _warm_back(self, uri, e, gen, order, land, items, stalls):
        """AM-157: the rows BEHIND the row the context landed on. `play
        uri=<show>` does not start a show at its first row (the Zero,
        2026-12-04: both shows landed on their LAST row, 2 and 1 rows behind
        unwarmed, every pass "partial"), and the forward walk cannot reach
        what lies before. Called where that walk met the context's end:
        from the row it stands on, one `seek 0` + `skip_prev` a step (the
        seek so that prev means "previous", not "restart this one" —
        _walk_to's rule, sent before EVERY step here because the pass plays
        while it walks), a dwell on every wanted row, on to the earliest
        one. Backwards only: a step that does not land on an earlier row of
        the remembered order ends it (the first row, a skip nobody answers,
        or the end of what `skip_prev` can reach — Soloist shows 10 rows of
        history, how far it can step back is not measured). No restart of
        the context either: for a show that lands on the same late row.
        One journal line says how it went. Returns (items, verdict):
        "stalled" after WARM_MAX_STALLS as in the forward walk, else None —
        the caller's `left` decides between "done" and "partial"."""
        def wanted(i):
            return [u for u in order[:i] if u not in e["warmed"] and u not in e["unavailable"]]
        cur = self._current_uri()
        if cur not in order or land not in order or not wanted(order.index(land)):
            return items, None               # a list that began at its first row: nothing new
        start, steps, got, spent, looked, why = cur, 0, 0, 0.0, None, None
        while True:
            self._check(gen)
            i = order.index(cur)
            want = wanted(min(i, order.index(land)))
            if not want and i == 0 and looked != cur:
                looked = cur
                n = self._rows_before(uri, e, order)
                if n:
                    self.warm["n"] = (self.warm.get("n") or 0) + n
                    continue
            if not want:
                break
            if items >= WARM_PASS_MAX_ITEMS:
                why = "the pass's item budget is spent"
            elif steps >= WARM_BACK_MAX_SKIPS:
                why = f"{WARM_BACK_MAX_SKIPS} steps is the cap"
            elif spent >= WARM_BACK_MAX_S:
                why = f"{WARM_BACK_MAX_S:.0f}s of stepping is the cap"
            if why:
                break
            t0 = time.monotonic()
            since = self.mark()
            before = self._cache_files()
            self._step(self.cmd, "seek", position_ms=0)
            ok, _r = self._step(self.cmd, "skip_prev")
            if not ok:
                why = "skip_prev was not answered"
                break
            self.wait_event("track_changed", WALK_STEP_WAIT_S, since)
            spent += time.monotonic() - t0
            now = self._current_uri()
            if now == cur:
                why = "skip_prev did not move"
                break
            if now not in order or order.index(now) >= i:
                why = f"skip_prev landed on {now}, not on an earlier row"
                break
            cur = now
            steps += 1
            if cur not in want:
                continue                      # a warm row on the way: no dwell
            verdict = self._dwell(gen, self._current_duration(), before)
            items += 1
            self.warm["idx"] = items
            log(f"warm: {cur}: {verdict}")
            if verdict in ("fetched", "cached"):
                if cur not in e["warmed"]:
                    e["warmed"].append(cur)
                stalls = 0
                got += 1
            else:
                stalls += 1
                log(f"warm: {cur} stalled ({stalls}/{WARM_MAX_STALLS})")
                if stalls >= WARM_MAX_STALLS:
                    self._ledger_save()
                    return items, "stalled"
            self._ledger_save()
        log(warm_back_line(uri, order, start, cur, steps, got,
                           len(wanted(order.index(cur))), why))
        return items, None

    def _warm_one(self, uri):
        """One context: decide from the ledger, own the child if needed, play
        it on the null sink and dwell per track (AM-71). Returns the result."""
        if self.state in ("needs-key", "bad-key", "expired"):
            return f"engine-{self.state}"
        if self._poweroff_imminent():
            return "poweroff"
        e = self._ledger_entry(uri)
        # what the box knew of this list BEFORE the pass (AM-97): rows the
        # walk finds beyond a COMPLETE order are new content — the daemon's
        # 'new' badge; beyond an incomplete one they are mere discovery
        prev_rec = self.orders.get(uri) or {}
        known_before = set(prev_rec.get("tracks") or [])
        was_complete = bool(prev_rec.get("complete"))
        if not self._warm_owned:
            self._warm_own()
        gen = self.gen
        self._check(gen)
        try:
            from vibb import radio as _radio
            _radio.wait_paging_clear()
        except Exception:
            pass
        since = self.mark()
        before = self._cache_files()          # baseline for the first track's dwell
        ok, r = self._step(self.cmd, "play", uri=uri)
        if not ok:
            return f"play failed: {r.get('message')}"
        if not self.wait_event("track_changed", 15, since):
            return "no track"
        self._check(gen)
        # the whole list at its start (AM-60) — order + meta + fingerprint
        rows = self._snapshot_listing(uri)
        # AM-157: the row the context LANDED on. A playlist starts at its
        # first row; a show starts wherever Spotify resumes it, and what lies
        # before that row is out of the forward walk's reach
        land = self._current_uri()
        rec = self.orders.get(uri) or {}
        order = list(rec.get("tracks") or [])
        if rows is not None:
            # 'complete' is decided at the walk's END (AM-85): the window at a
            # start is 10 upcoming on the Zero (80 on the bench) — the length
            # of one window says nothing about the length of the list
            fp = _fingerprint(order)
            if e.get("fingerprint") and e["fingerprint"] != fp:
                gone = [u for u in e["warmed"] if u not in order]
                log(f"warm: {uri}: list changed ({len(gone)} removed rows dropped)")
                e["warmed"] = [u for u in e["warmed"] if u in order]
            e["fingerprint"] = fp
            self._ledger_save()
        # the AM-63 belt: the stream must sit on WARM_NODE, proven early
        try:
            from vibb import audio
            self._bind_check_body(audio, True, delay=0.5)
        except Exception:
            pass
        self._check(gen)
        if self.bound is False:
            raise WarmAborted("mis-bound")
        targets = [u for u in order if u not in e["warmed"] and u not in e["unavailable"]]
        self.warm["n"] = len(targets)
        shown = {t["uri"] for t in (rows or [])}
        if not targets and order and (not rec.get("complete") or order[-1] not in shown):
            # everything remembered is warm, but either the order was never
            # proven complete (AM-85) or the start window does not reach its
            # last row (the Zero: 10 upcoming) — rows added beyond the window
            # are invisible from here, so walk to the last known row (0.35 s
            # a skip, no dwell) and let the end-of-order re-query find them.
            # A list the window covers whole is verified with no skip (AM-87).
            targets = order[-1:]
        if not targets:
            e["verified_at"] = time.time()
            self._step(self.cmd, "pause")
            return "done"
        items = 0
        stalls = 0
        at_end = False                        # the forward walk met the context's end
        ends = None                           # ... on a row it did not want (AM-148)
        while targets and items < WARM_PASS_MAX_ITEMS:
            self._check(gen)
            cur = self._current_uri()
            if cur not in targets:
                # walk to the next wanted item; a whole file is skipped through
                # in a beat, and a skip lands the prefetch block only
                if self._queue_ends():
                    # AM-148: where the walk met the end, as the order and
                    # the ledger stood BEFORE the trim rewrites them. The
                    # line is logged after the walk back (AM-157), and only
                    # for what is still unwarmed then (this break only)
                    tail = order[order.index(cur) + 1:] if cur in order else []
                    ends = (cur, tail, [u for u in tail if u in e["warmed"]])
                    self._trim_after(uri, e, order, cur)
                    at_end = True
                    break
                since = self.mark()
                before = self._cache_files()
                ok, _r = self._step(self.cmd, "skip_next")
                if not ok:
                    break
                self.wait_event("track_changed", 10, since)
                continue
            dur = self._current_duration()
            verdict = self._dwell(gen, dur, before)
            items += 1
            self.warm["idx"] = items
            log(f"warm: {cur}: {verdict}")
            if verdict in ("fetched", "cached"):
                if cur not in e["warmed"]:
                    e["warmed"].append(cur)
                stalls = 0
            else:
                stalls += 1
                log(f"warm: {cur} stalled ({stalls}/{WARM_MAX_STALLS})")
                if stalls >= WARM_MAX_STALLS:
                    self._ledger_save()
                    return "stalled"
            targets = [u for u in targets if u != cur]
            self._ledger_save()
            if not targets:
                # the remembered order is used up — the CONTEXT may go on
                # (AM-85: the Zero's window is 10 upcoming): one more
                # get_queue from here appends what lies beyond, the walk
                # continues; nothing new = the end is in sight
                self._snapshot_listing(uri)
                order = list((self.orders.get(uri) or {}).get("tracks") or order)
                targets = [u for u in order if u not in e["warmed"] and u not in e["unavailable"]]
                if targets:
                    log(f"warm: {uri}: list grew to {len(order)} rows")
            if self._queue_ends():
                self._trim_after(uri, e, order, cur)
                at_end = True
                break
            since = self.mark()
            before = self._cache_files()
            ok, _r = self._step(self.cmd, "skip_next")
            if not ok:
                break
            self.wait_event("track_changed", 10, since)
        if at_end:
            # AM-157: the end is behind us — now the rows before the landing
            # row, backwards. After the trim, and never forward again: the
            # trim only ever sees the row the FORWARD walk ended on
            items, verdict = self._warm_back(uri, e, gen, order, land, items, stalls)
            if verdict:
                return verdict
        if ends:
            line = warm_ends_line(uri, order + ends[1], e["warmed"] + ends[2],
                                  e["unavailable"], ends[0])
            if line:
                log(line)
        self._step(self.cmd, "pause")
        left = [u for u in order if u not in e["warmed"] and u not in e["unavailable"]]
        if not left:
            # the walk reached the context's end with every row warmed: the
            # remembered order IS the list. (After a walk back too: the end
            # was met before it began, and where it stood on the first
            # remembered row it asked what lies before — rows found there
            # are in the order now, unwarmed ones keep the pass off "done".)
            e["complete"] = True
            rec = self.orders.get(uri)
            if rec:
                rec["complete"] = True
                _save_json(_order_path(uri), rec)
            e["verified_at"] = time.time()
            # AM-97: the 'new' signal. A list known complete before: the rows
            # beyond it are new, the last of them is the id the badge keys on.
            # A first (or continued) discovery seeds with the last row, which
            # the daemon acknowledges on first sight — nothing lights up at
            # migration. A removal never changes `newest`.
            added = [u for u in order if u not in known_before] if was_complete else []
            if was_complete:
                newest = added[-1] if added else None
            else:
                newest = order[-1] if order else None
            self.warm_new[uri] = {"newest": newest, "added": added}
            return "done"
        return "budget" if items >= WARM_PASS_MAX_ITEMS else "partial"

    def status(self):
        frozen = self._frozen
        if frozen is not None:
            # AM-64: the pass owns the child; the kid's session is gone with it.
            # Honest: stopped, last track kept, origin unchanged, state LIVE.
            st = dict(frozen)
            st["spotify_state"] = self.state
            return st
        with self.mirror_lock:
            pb = dict(self.pb)
            auth = dict(self.auth)
            pending = self.pending_uri
        pos = pb.get("position") or {}
        position_ms = pos.get("position_ms") or 0
        if pb.get("status") == "playing" and pos.get("timestamp_ms"):
            position_ms += (time.time() * 1000 - pos["timestamp_ms"]) * (pos.get("speed") or 1.0)
        track = entity_to_track(pb.get("item"), position_ms)
        if pending and pending != (track or {}).get("uri") and self.meta.get(pending):
            # AM-90: the walk passes other rows on its way to `pending` —
            # the card names the TARGET (from the metadata store), from the
            # first second, never a row it merely passes
            track = dict(self.meta[pending])
            track["position"] = 0
        if self._shrouded and track:
            # AM-158: nothing has SOUNDED yet. The start plays row 1 with the
            # volume at 0 and skips to the bookmarked row (0.3 s a row: 14 s
            # for row 44, field 2026-12-04 19:27) — and reported "playing,
            # clock running" all the while, which is the screen's sign that
            # the pick sounds: the loading box left after two seconds and
            # the card sat there mute. A clock that stands at 0 until the
            # shroud is lifted keeps the box up exactly as long as it is true.
            track = dict(track)
            track["position"] = 0
        ctx = (pb.get("context") or {}).get("uri")
        origin = BOX_ORIGIN if (ctx and ctx == self.box_context) or not track else "remote"
        st = {"username": auth["device_name"] or DEVICE_NAME if auth["logged_in"] else None,
              "paused": pb.get("status") == "paused",
              "stopped": pb.get("status") == "idle" or track is None,
              "volume": pb.get("volume") if pb.get("volume") is not None else 0,
              "volume_steps": 100,
              "play_origin": origin,
              "shuffle_context": bool((pb.get("options") or {}).get("shuffle")),
              "pending_track_uri": pending,
              "track": track,
              "spotify_state": self.state}
        if self._shrouded:
            # AM-173: say it outright too. The clock at 0 only keeps a box
            # that is already up; `starting` lets the screen put one up for
            # a start it did not make itself (play/pause, the phone app)
            st["starting"] = True
        if not auth["logged_in"]:
            st["username"] = None
        if self._boot_blank:
            # AM-125: the item is Soloist's own leftover, not the box's
            st.update(track=None, stopped=True, paused=False,
                      pending_track_uri=None, play_origin=BOX_ORIGIN)
        return st

    def play(self, body):
        uri = body.get("uri")
        target = body.get("skip_to_uri")
        position = int(body.get("position") or 0)
        if not uri:                                  # bare resume
            return self.cmd("play")
        self.box_context = uri
        with self.mirror_lock:
            active = (self.pb.get("context") or {}).get("uri")
            cur = (self.pb.get("item") or {}).get("uri")
            self.pb["context"] = {"uri": uri}        # optimistic: context_changed confirms it
        # AM-90: a context Soloist already holds is walked from where it stands.
        # A second `play <uri>` would restart it at row 0 — and Soloist sends
        # no track_changed when that changes nothing, which play() then waited
        # 15 s for (the Zero, 2026-09-06 08:11); the player's retry restarted
        # the list a second time on top of it.
        same = bool(target) and active == uri and cur is not None
        t0 = time.monotonic()                        # AM-155: where the wait goes
        ctx_s, walk, go_s, old_s = None, None, None, None
        shroud = None
        with self.mirror_lock:
            level = self.pb.get("volume")            # what the box last set
        if target or position:
            shroud = level
            self._shrouded = True                    # AM-158: /status says so
            self.cmd("set_volume", volume=0)
            self._hold_volume(0)                     # AM-134: silent means silent
        else:
            self._hold_volume(level)                 # ... and the level stays the box's
        try:
            self.pending_uri = target or None
            if not same:
                # AM-161: the documented `play` takes a uri and nothing else
                # (2026-12-04), which is why a resume is a walk. The field
                # issue #9 proposes is sent along anyway: a build that
                # starts the list there saves the whole walk, one that
                # ignores it costs nothing, and one that refuses it is
                # asked again without — once per Soloist process.
                probe = bool(target) and SKIP_TO_PROBE and self._skip_to is not False
                since = self.mark()
                if probe:
                    ok, r = self.cmd("play", uri=uri, skip_to=target)
                    if not ok and r.get("message") != "timeout":
                        refused = r.get("message")
                        since = self.mark()
                        ok, r = self.cmd("play", uri=uri)
                        if ok:               # it was the field, not the play
                            self._skip_to = False
                            log(f"play: this Soloist build refuses skip_to ({refused}) "
                                "— walking, and not asking again")
                        probe = False
                else:
                    ok, r = self.cmd("play", uri=uri)
                if not ok:
                    return ok, r
                # a restart of the active context at its first row may change
                # nothing: a short wait then, the full one for a new context
                self.wait_event("track_changed", 15 if active != uri else 3, since)
                ctx_s = time.monotonic() - t0
                if cur and active and active != uri:
                    try:                         # a capture never breaks a play
                        with self.events:
                            old_s = old_item_played(list(self.evlog),
                                                    dict(self.evtimes), since)
                    except Exception:
                        old_s = None
                if probe and self._skip_to is None:
                    verdict = skip_to_verdict(
                        self._current_uri(), target,
                        list((self.orders.get(uri) or {}).get("tracks") or []))
                    if verdict is not None:
                        self._skip_to = verdict
                        log("play: this Soloist build STARTS a list at skip_to — "
                            "no walk needed" if verdict else
                            "play: this Soloist build ignores skip_to — walking as before")
                # the whole list is visible NOW (previous empty, upcoming = the
                # rest): remember it before the walk's skips push the first
                # tracks out of Soloist's 10-deep history (AM-60)
                self._snapshot_listing(uri)
            if target:
                walk = self._walk_to(uri, target)
            t_go = time.monotonic()
            if position:
                self.cmd("seek", position_ms=position)
            if target:
                ok, r = self.cmd("play")
            go_s = time.monotonic() - t_go
            return ok, r
        finally:
            # the hold moves to the level BEFORE the restore is sent — its
            # own volume event must not read as the engine acting up
            self._hold_volume(shroud if shroud is not None else level,
                              VOL_HOLD_TAIL_S)
            self._shrouded = False
            if shroud is not None:
                log(f"play: volume shroud lifted — back to {int(shroud)}")
                self.cmd("set_volume", volume=int(shroud))
            try:
                log(play_timing_line(
                    uri, target,
                    list((self.orders.get(uri) or {}).get("tracks") or []),
                    (self.ledger.get(uri) or {}).get("warmed") or [],
                    ctx_s, walk, time.monotonic() - t0, go_s,
                    old_s, shroud is not None))
            except Exception as e:                   # a capture never breaks a play
                log(f"play: timing line failed: {e!r}")

    def _walk_to(self, uri, target):
        """Skip to `target` inside the loaded context: forward with skip_next,
        a short way back with skip_prev (after a seek to 0 so prev means
        previous, not restart), farther back by restarting the context at
        row 0 and walking forward. A target already current is a no-op (the
        player's retry). Paused while it walks; the caller plays."""
        with self.mirror_lock:
            cur = (self.pb.get("item") or {}).get("uri")
        if cur == target:
            return None
        order = list((self.orders.get(uri) or {}).get("tracks") or [])
        w0 = time.monotonic()
        stat = {"step": "skip_next", "steps": 0, "unanswered": 0, "slowest": 0.0,
                "passed": [], "restart": False, "gave_up": False, "s": 0.0}
        back = 0
        if cur in order and target in order and order.index(target) < order.index(cur):
            back = order.index(cur) - order.index(target)
        self.cmd("pause")
        if back > WALK_BACK_MAX:
            since = self.mark()
            ok, _r = self.cmd("play", uri=uri)
            if ok:
                self.wait_event("track_changed", 15, since)
                self.cmd("pause")
            back = 0
            stat["restart"] = True
        elif back:
            self.cmd("seek", position_ms=0)
        step = stat["step"] = "skip_prev" if back else "skip_next"
        t0 = time.monotonic()
        for _ in range(WALK_MAX_SKIPS):
            with self.mirror_lock:
                cur = (self.pb.get("item") or {}).get("uri")
            if cur == target:
                break
            if time.monotonic() - t0 > WALK_MAX_S:
                log(f"resume walk gave up after {WALK_MAX_S:.0f}s (at {cur})")
                stat["gave_up"] = True
                break
            since = self.mark()
            s0 = time.monotonic()
            ok, _r = self.cmd(step)
            if not ok:
                break
            ev = self.wait_event("track_changed", WALK_STEP_WAIT_S, since)
            stat["steps"] += 1
            stat["passed"].append(cur)
            stat["slowest"] = max(stat["slowest"], time.monotonic() - s0)
            if ev is None:
                stat["unanswered"] += 1
        stat["s"] = time.monotonic() - w0
        return stat

    def _queue_rows(self):
        """One get_queue: (tracks in play order, fresh_start) or (None, False)
        when queue_changed did not come within LISTING_WAIT_S. `previous` is
        a history stack, most recent first — reversed it is chronological;
        it is capped at 10 on the box (AM-59), which is why the caller
        REMEMBERS lists instead of trusting one window."""
        with self.mirror_lock:
            cur = self.pb.get("item")
        since = self.mark()
        self.cmd("get_queue", limit=0)
        q = self.wait_event("queue_changed", LISTING_WAIT_S, since)
        if not q:
            return None, False
        prev = [e.get("item") for e in reversed(q.get("previous") or [])
                if e.get("source") == "context"]
        rows = list(prev)
        if cur:
            rows.append(cur)
        rows += [e.get("item") for e in (q.get("upcoming") or []) if e.get("source") == "context"]
        tracks = []
        for ent in rows:
            tr = entity_to_track(ent)
            if tr:
                tracks.append({"uri": tr["uri"], "track": tr})
        return tracks, not prev

    def _remember(self, uri, tracks, fresh_start, complete=None):
        """AM-60/73: the list seen at a context's START is the whole list (up
        to Soloist's window); later windows lose the first tracks to the
        10-deep history. A fresh start (no previous) SEEDS the order for that
        uri; any later window only appends tracks not seen yet. Every entity
        seen lands in the metadata store. Both persist (tmp+fsync+replace)."""
        for t in tracks:
            self.meta[t["uri"]] = t["track"]
        rec = self.orders.get(uri)
        seen = [t["uri"] for t in tracks]
        known = list((rec or {}).get("tracks") or [])
        if fresh_start and rec and len(known) > len(seen) and known[:len(seen)] == seen:
            # the same list from its start, seen through a window shorter
            # than what a walk already found (AM-85): keep the longer order
            rec["remembered_at"] = time.time()
            new = 0
        elif fresh_start or not rec:
            rec = {"uri": uri, "tracks": seen,
                   "remembered_at": time.time(), "complete": bool(complete)}
            new = len(seen)
        else:
            add = [u for u in seen if u not in set(known)]
            rec["tracks"] = known + add
            rec["remembered_at"] = time.time()
            if complete is not None:
                rec["complete"] = bool(complete)
            new = len(add)
        self.orders[uri] = rec
        try:
            _save_json(_order_path(uri), rec)
            _save_json(os.path.join(STORE_DIR, "meta.json"), self.meta)
        except OSError as e:
            log(f"store: {e!r}")
        return new

    def _remembered(self, uri):
        """The remembered list for uri as dialect rows, or []."""
        rec = self.orders.get(uri)
        if not rec:
            return []
        return [{"uri": u, "track": self.meta.get(u) or {"uri": u, "name": None, "artist_names": [],
                                                          "album_cover_url": None, "album_name": None,
                                                          "position": 0, "duration": None}}
                for u in rec["tracks"]]

    def _snapshot_listing(self, uri, complete=None):
        try:
            tracks, fresh = self._queue_rows()
        except OSError:
            return None
        if tracks is not None:
            new = self._remember(uri, tracks, fresh, complete)
            log(f"listing: {'start' if fresh else 'window'} of {len(tracks)} rows for {uri}"
                f" ({new} new)")
        return tracks

    def listing(self, uri):
        """/context/tracks for the ACTIVE context: the list REMEMBERED from
        its start (AM-60), refreshed by one bounded get_queue (AM-59) so a
        list longer than the window keeps growing. Another context: ready
        but empty — the daemon's 'spotify-listing-unavailable' path."""
        with self.mirror_lock:
            active = (self.pb.get("context") or {}).get("uri")
        if self._warm_owned or not active or uri != active:
            # not the live context (or the pass owns the child): from disk,
            # marked stale (AM-74) — the picker may use it, the Sonos hand-off
            # must not trust its indices
            rows = self._remembered(uri)
            rec = self.orders.get(uri) or {}
            # stale = the daemon must not trust the indices (AM-74); a complete,
            # recently verified order is NOT stale (AM-102: the Sonos hand-off
            # then jumps by index and paints the card from these rows, as on
            # go-librespot) — the ledger row is the proof, read without the
            # cache-stamp reset so a pass in another cache still counts
            return {"ready": True, "cached": len(rows), "length": len(rows), "tracks": rows,
                    "stale": listing_stale(rec, self.ledger.get(uri)),
                    "remembered_at": rec.get("remembered_at"),
                    "complete": bool(rec.get("complete"))}
        tracks, fresh = self._queue_rows()
        if tracks is None:
            cached = self._remembered(uri)
            if cached:
                log(f"listing: soloist slow — serving the remembered list ({len(cached)} rows)")
                return {"ready": True, "cached": len(cached), "length": len(cached), "tracks": cached,
                        "complete": bool((self.orders.get(uri) or {}).get("complete"))}
            log("listing: soloist slow and nothing remembered — not ready yet")
            return {"ready": False, "cached": 0, "length": 0, "tracks": []}
        self._remember(uri, tracks, fresh)
        out = self._remembered(uri) or tracks
        # cached = a COUNT (the fork dialect): the picker computes pending =
        # cached < length, and a bool made every list "still filling" (AM-74).
        # complete = the order reached the context's end (a walk proved it):
        # only then may a bookmark be judged against it (AM-95 (6))
        return {"ready": True, "cached": len(out), "length": len(out), "tracks": out,
                "complete": bool((self.orders.get(uri) or {}).get("complete"))}

def skip_to_verdict(cur, target, order):
    """AM-161: did the context start at `skip_to`? True/False, or None when
    this start cannot tell: the target IS the list's first row (it starts
    there with or without the field), or nothing is current yet. A list
    whose order is not remembered counts as "cannot tell" when it happens
    to stand on the target. (Under shuffle a True may be luck — harmless:
    the walk still runs whenever the current row is not the target.)"""
    if not cur or not target:
        return None
    if cur != target:
        return False
    if not order or order[0] == target:
        return None
    return True


def dwell_stall_line(uri, got_b, need_b, dur_s, grew_s, waited_s, why):
    """AM-168, CAPTURE ONLY — what a "stalled" dwell actually saw. Two
    episodes of a show stall every pass (the Zero, 2026-12-04 20:57) and
    play at once when the kid picks them. The dwell waits for the WHOLE
    file (WARM_FILL of duration x WARM_MIN_KBPS); the suspicion is that
    Soloist fetches a three-minute track whole in two seconds but only
    the first stretch of a half-hour episode, the rest as it is played —
    which this line shows as megabytes that stop well short of the need
    after a few seconds of growth. (0.0 MB after a long wait is the other
    story: nothing came at all.)"""
    return (f"warm: {uri}: stall: {got_b / 1e6:.1f} of {need_b / 1e6:.1f} MB needed "
            f"({dur_s / 60:.0f} min item), grew for {grew_s:.0f}s, waited {waited_s:.0f}s — {why}")


def old_item_played(evlog, evtimes, since):
    """AM-167, CAPTURE ONLY: the kid paused one list and started another,
    and half a second of the OLD one came out first (owner 2026-12-04).
    Between our `play uri=<new>` (the mark `since`) and the new list's
    first track_changed: did Soloist report the item it still held as
    PLAYING? Returns the seconds between that report and the track
    change (0.0 or more) — or None when it never did, i.e. the old sound,
    if any, came from somewhere this log cannot see (a buffer played out
    below Soloist). Only `playback_changed`/`playback_state` with status
    "playing" count; events without a stamp count as 0.0."""
    started = None
    for seq, m in evlog:
        if seq <= since:
            continue
        t = m.get("type")
        if t == "track_changed":
            if started is None:
                return None
            return max(0.0, evtimes.get(seq, started) - started)
        if started is None and t in ("playback_changed", "playback_state") \
                and m.get("status") == "playing":
            started = evtimes.get(seq)
            if started is None:
                return 0.0
    return None


def play_timing_line(uri, target, order, warmed, ctx_s, walk, total_s, go_s=None,
                     old_s=None, shrouded=None):
    """AM-155, CAPTURE ONLY — one journal line per started list: where the
    seconds between the press and the sound went. A list resumed at its
    bookmark is started at row 0 and walked to the bookmarked row one skip
    at a time, silent (Soloist has no "start at this row"); the Zero
    answers a skip in 0.15 s, and still a start took 16 s in the field
    (2026-12-04 19:27, an 11-row list). The line tells the candidates
    apart: a slow context load, many skips, skips that were never answered
    (each waits WALK_STEP_WAIT_S), or rows on the way — or the target —
    that are not in the cache and are fetched as the walk lands on them.
    (That start turned out to be ROW 1 of a 45-row list, shuffle unknown:
    no walk was needed if the context began where it should — so the seek
    and the final `play` are timed too, and the walk says how far it went.)"""
    out = [f"play: {uri}: {total_s:.1f}s"]
    out.append("context kept" if ctx_s is None else f"context {ctx_s:.1f}s")
    if walk:
        cold = sum(1 for u in walk["passed"] if u not in warmed)
        out.append(f"walk {walk['steps']} x {walk['step']} in {walk['s']:.1f}s "
                   f"(slowest {walk['slowest']:.1f}s, {walk['unanswered']} unanswered, "
                   f"{cold} passed rows not warmed"
                   + (", from a restart at row 1" if walk["restart"] else "")
                   + (", GAVE UP" if walk["gave_up"] else "") + ")")
    elif target:
        out.append("no walk (already on the row)")
    if go_s is not None:
        # the seek and the final `play`: a command Soloist never answers
        # costs CMD_TIMEOUT_S each
        out.append(f"seek+play {go_s:.1f}s")
    if old_s is not None:
        # AM-167: another list's item was loaded, and Soloist said it was
        # PLAYING before the new list's first track arrived
        out.append(f"the OLD item played {old_s:.2f}s first"
                   + ("" if shrouded is None else
                      " (silent: shrouded)" if shrouded else " (AUDIBLE: no shroud)"))
    if target:
        row = (f"row {order.index(target) + 1}/{len(order)}" if target in order
               else f"row ?/{len(order)}")
        out.append(f"target {row}, " + ("warmed" if target in warmed else "NOT warmed"))
    return ", ".join(out)


def warm_back_line(uri, order, start, cur, steps, got, behind, why):
    """AM-157 — the one journal line of a walk back (Engine._warm_back):
    from which row to which, in how many steps, how many rows it warmed;
    or, when it had to stop with wanted rows still behind it, where it
    stopped, why, and how many those are. Rows are counted in the
    remembered order as it stands when the walk ends."""
    def row(u):
        return f"row {order.index(u) + 1}/{len(order)}" if u in order else f"row ?/{len(order)}"
    if why is None:
        return (f"warm: {uri}: walked back {steps} steps from {row(start)} to {row(cur)}, "
                f"{got} rows warmed")
    return (f"warm: {uri}: walk back stopped at {cur} ({row(cur)}) after {steps} steps: "
            f"{why} — {behind} rows behind unwarmed")


def warm_ends_line(uri, order, warmed, unavailable, cur):
    """AM-148 — the one journal line for a pass whose forward walk met the
    context's end on a row it did not want, with rows STILL unwarmed when
    the pass ends. It settled why two Spotify shows ended every pass as
    "partial":
      - the last row with rows BEHIND it unwarmed: `play uri=<show>`
        lands late in the list and a forward walk can never reach what
        lies before it (the Zero, 2026-12-04 — AM-157 walks back to
        them now, so the line is logged AFTER that walk and counts only
        what it could not warm);
      - a row that is NOT the last: _queue_ends misreads a show's
        upcoming entries (and the trim that follows cuts live rows).
    None when nothing is left unwarmed (a verify walk that simply ended,
    or a walk back that reached every row).
    Rows are counted in the remembered order as it stood BEFORE the
    trim; "?" when the current item is not in it at all."""
    left = [u for u in order if u not in warmed and u not in unavailable]
    if not left:
        return None
    if cur not in order:
        return (f"warm: {uri}: ends at {cur} (row ?/{len(order)}), ? rows behind "
                f"unwarmed, ? ahead ({len(left)} unwarmed)")
    i = order.index(cur)
    pos = {u: n for n, u in enumerate(order)}
    behind = sum(1 for u in left if pos[u] < i)
    ahead = sum(1 for u in left if pos[u] > i)
    return (f"warm: {uri}: ends at {cur} (row {i + 1}/{len(order)}), {behind} rows "
            f"behind unwarmed, {ahead} ahead")


def listing_stale(rec, entry, now=None):
    """AM-102: is a remembered order too uncertain to index into? Fresh =
    the order reached the context's end (complete) and the warm pass verified
    it within LISTING_TRUST_S — the same proof warm_start accepts as 'done'.
    Anything less (a 10-row start window, a never-walked list, a week-old
    ledger) is stale: the picker still shows it, the Sonos hand-off falls
    back to a re-transfer per press instead of a wrong positional jump."""
    now = time.time() if now is None else now
    verified = (entry or {}).get("verified_at") or 0
    return not ((rec or {}).get("complete") and (entry or {}).get("result") == "done"
                and verified and now - verified < LISTING_TRUST_S)


ENGINE = Engine()


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        out = json.dumps(obj).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
        except OSError:
            pass

    def log_message(self, *a):
        pass

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/status":
            st = ENGINE.status()
            verdict = ENGINE.trial_pending()
            if verdict:
                # AM-164: a verdict waits for root — the daemon reads this
                # and starts the updater unit, which carries it out
                st["spotify_trial"] = verdict
            self._send(200, st)
        elif path == "/soloist/health":
            self._send(200, ENGINE.health())
        elif path == "/context/tracks":
            import urllib.parse
            q = urllib.parse.parse_qs(self.path.partition("?")[2])
            uri = (q.get("uri") or [""])[0]
            try:
                self._send(200, ENGINE.listing(uri))
            except OSError as e:
                self._send(503, {"error": "engine-unreachable", "detail": str(e)})
        elif path == "/cache/snapshot":
            self._send(404, {"error": "not-supported"})   # library.py fails open
        else:
            self._send(404, {"error": "not-found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        except ValueError:
            self._send(400, {"error": "bad-json"})
            return
        path = self.path
        if path == "/cache/download":
            code, r = ENGINE.warm_start(body.get("uri"), body)
            self._send(code, r)
            return
        if path == "/cache/abort":
            self._send(200, {"aborted": ENGINE.warm_abort_join("api")})
            return
        if path == "/soloist/relogin":
            self._send(200, {"kicked": ENGINE.relogin_kick()})
            return
        if path == "/soloist/trial":
            self._send(200, {"trial": ENGINE.trial_settled()})
            return
        try:
            with ENGINE.lock:
                ENGINE.trial_saw(path, body)       # AM-164
                warming = ENGINE.warm is not None or ENGINE._warm_owned
                if warming and path in ("/player/play", "/player/resume", "/player/playpause",
                                        "/player/next", "/player/prev", "/player/seek"):
                    # AM-65: the kid comes first — abort, wait for the pass to
                    # hand the child back on the kid's node, then do the thing
                    ENGINE.warm_abort_join(path)
                    if not ENGINE._wait_ready(10):
                        self._send(503, {"error": "engine-unreachable", "detail": "restoring",
                                         "spotify_state": ENGINE.state})
                        return
                elif warming and path in ("/player/pause", "/player/volume", "/player/shuffle_context"):
                    self._send(200, {"ok": True, "result": {"type": "command_result", "warming": True}})
                    return
                if (ENGINE._frozen is not None or ENGINE._boot_blank) and path in (
                        "/player/resume", "/player/playpause", "/player/next",
                        "/player/prev", "/player/seek"):
                    # AM-109: after a pass the restored child holds the PASS's
                    # last track, not the kid's. A bare resume/skip here played
                    # a song from the warmed list (field 2026-11-29 18:13,
                    # "Bette Davis Eyes" from 80s stemning). The snapshot says
                    # stopped, so the daemon replays the context; refuse the
                    # rest rather than play the wrong item.
                    self._send(409, {"error": "no-session",
                                     "detail": "the engine holds a warm pass's track — play the context"})
                    return
                if path == "/player/play":
                    # ONLY a play lifts the snapshot (AM-88/109): it loads the
                    # kid's context. A volume or pause before it — player.py
                    # sets the volume first — lifted it too, and the live
                    # status then showed the pass's track as loaded
                    ENGINE._frozen = None
                    ENGINE._boot_blank = False     # AM-125: the box's own play
                if path == "/player/play":
                    ok, r = ENGINE.play(body)
                    ENGINE.trial_start(body.get("uri"))    # AM-164: does it sound?
                elif path == "/player/pause":
                    ok, r = ENGINE.cmd("pause")
                elif path == "/player/resume":
                    ok, r = ENGINE.cmd("play")
                    ENGINE.trial_start(None)               # AM-164
                elif path == "/player/playpause":
                    with ENGINE.mirror_lock:
                        playing = ENGINE.pb.get("status") == "playing"
                    ok, r = ENGINE.cmd("pause" if playing else "play")
                    if not playing:
                        ENGINE.trial_start(None)           # AM-164
                elif path in ("/player/next", "/player/prev"):
                    with ENGINE.mirror_lock:
                        ENGINE.pending_uri = None
                    ok, r = ENGINE.cmd("skip_next" if path.endswith("next") else "skip_prev")
                elif path == "/player/seek":
                    ok, r = ENGINE.cmd("seek", position_ms=int(body.get("position") or 0))
                elif path == "/player/volume":
                    ok, r = ENGINE.set_volume(max(0, min(100, int(body.get("volume") or 0))))
                elif path == "/player/shuffle_context":
                    ok, r = ENGINE.cmd("set_shuffle", enabled=bool(body.get("shuffle_context")))
                elif path == "/player/output":
                    # no live reopen in Soloist: rebind by restarting the child
                    # on the node the pcm name resolves to (plan §I)
                    node = ENGINE._node_for(body.get("device") or ENGINE.current_pcm())
                    ENGINE._restart_for(f"output -> {body.get('device')}", pin=node)
                    self._send(200, {"ok": True, "node": ENGINE.node})
                    return
                elif path == "/soloist/updated":
                    self._send(200, {"result": ENGINE.updated(),
                                     "pending_restart": ENGINE.pending_restart})
                    return
                elif path == "/soloist/pair":
                    r = ENGINE.pair()
                    self._send(409 if r == "needs-key" else 202, {"result": r})
                    return
                else:
                    self._send(404, {"error": "not-found"})
                    return
        except OSError as e:
            self._send(503, {"error": "engine-unreachable", "detail": str(e),
                             "spotify_state": ENGINE.state})
            return
        self._send(200 if ok else 500, {"ok": ok, "result": r})


def _on_term(*_a):
    ENGINE.stop.set()
    ENGINE.stop_child()
    os._exit(0)


def main():
    signal.signal(signal.SIGTERM, _on_term)
    ENGINE.start_child()
    threading.Thread(target=ENGINE._idle_restart_watch, daemon=True).start()
    threading.Thread(target=ENGINE._trial_watch, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    assert srv.server_address[0] == "127.0.0.1"
    log(f"up on 127.0.0.1:{PORT} state={ENGINE.state} node={ENGINE.node}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
