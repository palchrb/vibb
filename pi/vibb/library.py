"""Library services: the parent-curated link collection, expansion into
playable episode lists, background episode caching, and the artwork-proxy
allowlist. Extracted verbatim from daemon.py."""

import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from vibb import content, spotify, spotify_web, storytel
from vibb import libdoc as _libdoc
from vibb.libdoc import ORDERS, _slug, state_key  # noqa: F401 (re-exported)
from vibb import paths as _paths
from vibb import radio as _radio
from vibb.paths import ART_DIR, CACHE_DIR, STATE_DIR
from vibb.spotify import is_spotify

LIB_FILE = os.environ.get("VIBB_LIBRARY", "/etc/vibb/library.json")


def log(msg):
    print(f"vibbd: {msg}", flush=True)


def normalize_library(obj):
    """Validate and normalize a library document; raises ValueError.
    The rules live in libdoc.py (shared with the server); the box's own
    default for a new entry's offline choice is _default_cache."""
    return _libdoc.normalize_library(obj, _default_cache)


# mtime-keyed parse cache: /status re-loads the library every second in
# the box's most common state (stopped-but-remembered), and the full
# json.load + normalize per poll is pure CPU on a battery box (review
# P5). Callers mutate the returned dict, so hand out a deepcopy — still
# ~10x cheaper than re-parsing, and mtime_ns catches every save.
_LIB_CACHE = {"key": None, "lib": None}


def load_library():
    try:
        st = os.stat(LIB_FILE)
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {"version": 1, "sections": []}
    if _LIB_CACHE["key"] != key:
        try:
            with open(LIB_FILE) as f:
                _LIB_CACHE["lib"] = normalize_library(json.load(f))
            _LIB_CACHE["key"] = key
        except (OSError, ValueError):
            return {"version": 1, "sections": []}
    return copy.deepcopy(_LIB_CACHE["lib"])


def _image_v(path):
    """A cover file's version for the phone app's cache: its mtime. None
    for no file (also a cover only known as an internet address)."""
    if not path or not isinstance(path, str) or not os.path.isabs(path):
        return None
    try:
        return int(os.stat(path).st_mtime)
    except OSError:
        return None


def library_with_covers():
    """load_library() + best-effort show artwork per entry (menu covers
    for the screen UI, and the phone app's rows since AM-174). Cheap by
    construction: collection_image only consults local files and
    in-process caches — never the network. Entries without a
    synced/remembered cover get None until their feed is first expanded
    or cached.

    `image_v` rides along for every cover that is a file (an entry's, a
    section's logo): GET /artwork?path=..&v=<image_v> is answered as
    immutable, so the phone fetches each picture once and again only when
    the file changes. Neither key is ever stored — normalize_library
    drops them from a PUT."""
    lib = load_library()
    fresh = new_targets()  # entries with an unacknowledged new episode
    for s in lib.get("sections", []):
        v = _image_v(s.get("image"))
        if v:
            s["image_v"] = v
        for e in s.get("entries", []):
            try:
                e["image"] = content.collection_image(e["target"])
            except Exception:
                e["image"] = None
            v = _image_v(e["image"])
            if v:
                e["image_v"] = v
            if e["target"] in fresh:
                e["new"] = True
    return lib


# Serializes every load->mutate->save of library.json: three writers
# exist (PUT /library, /library/section-logo, the sweeper's profile
# sync right after every save) and an unserialized pair silently
# reverts the loser's edit (review 2026-07-18 R4). Never hold this
# across network I/O — fetch first, then lock, re-load, apply, save.
LIB_LOCK = threading.Lock()


def save_library(lib):
    _EXPAND_CACHE.clear()  # order/cache settings may have changed
    os.makedirs(os.path.dirname(LIB_FILE), exist_ok=True)
    tmp = LIB_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(lib, f, indent=2, ensure_ascii=False)
    os.replace(tmp, LIB_FILE)


def find_entry(lib, entry_id):
    for s in lib["sections"]:
        for e in s["entries"]:
            if e["id"] == entry_id:
                return e
    return None


# --- profile-follow sections (spotify_user) --------------------------------------
# A section with a spotify_user is a subscription: its entries mirror that
# profile's PUBLIC playlists. The parent curates from their phone by making
# playlists public/private; the sweeper picks the change up here.

# AM-180: set by the daemon — True while the vibb server owns the library
# (server.json present). The server syncs follow-profile sections then;
# the box doing it too would write a library it no longer owns.
MANAGED = None


def _managed():
    try:
        return bool(MANAGED and MANAGED())
    except Exception:
        return False


def sync_profile_sections():
    """Refresh every profile-follow section from the Web API. Returns True
    when the library changed (and was saved). A profile that can't be
    fetched (offline, no credentials, deleted user) keeps the entries from
    the last successful sweep — the box never loses content over a blip.
    A box in server mode leaves it to the server (AM-180)."""
    if _managed():
        return False
    users = [s.get("spotify_user") for s in load_library()["sections"]
             if s.get("spotify_user")]
    if not users:
        return False
    # Network first, WITHOUT the lock — a slow Web API call must never
    # block a parent's PUT /library
    fetched = {}
    for user in users:
        try:
            fetched[user] = spotify_web.user_playlists(user)
        except Exception as exc:
            log(f"profile sync: {user}: {exc!r}")
    # Then re-load fresh under the lock and apply: edits that landed
    # while we were fetching are preserved instead of reverted
    with LIB_LOCK:
        lib = load_library()
        # Manually curated targets win: a playlist already in a normal
        # section is skipped here, or normalize_library would reject the
        # duplicate id.
        seen = {e["target"] for s in lib["sections"]
                if not s.get("spotify_user") for e in s["entries"]}
        changed = False
        for sec in lib["sections"]:
            user = sec.get("spotify_user")
            if not user:
                continue
            if user not in fetched:  # fetch failed — keep last sweep's list
                seen.update(e["target"] for e in sec["entries"])
                continue
            # Rebuild the list but PRESERVE per-entry settings the parent
            # set (cache/order/resume) for playlists that persist — the
            # old wholesale rebuild reset cache to 0 on every sync, which
            # silently disarmed spotify pre-caching on followed playlists.
            prev = {e["target"]: e for e in sec["entries"]}
            entries = [{"name": p["name"], "target": p["target"],
                        "order": prev.get(p["target"], {}).get("order",
                                                               "auto"),
                        "cache": prev.get(p["target"], {}).get("cache", 0),
                        "resume": prev.get(p["target"], {}).get("resume",
                                                                True)}
                       for p in fetched[user] if p["target"] not in seen]
            seen.update(e["target"] for e in entries)
            if [(e["name"], e["target"]) for e in entries] != \
               [(e["name"], e["target"]) for e in sec["entries"]]:
                sec["entries"] = entries
                changed = True
                log(f"profile sync: {user}: {len(entries)} public playlist(s)")
        if changed:
            save_library(normalize_library(lib))
        return changed


# --- background episode caching (the "offline: keep newest N" setting) ----------
# Entries with cache > 0 are synced by the daemon itself: right after the
# library is saved (add a podcast -> download starts immediately) and then
# every SYNC_INTERVAL so new episodes land without anyone pressing play.
# Syncs are incremental (existing files skipped, catalog cache TTL'd), run
# sequentially at nice 19, and failures are just retried next sweep.

SYNC_INTERVAL_S = int(os.environ.get("VIBB_SYNC_INTERVAL", 6 * 3600))
# 90s (not 30): the boot resume fires ~30s in, and the sweep's podcast
# downloads saturate the Zero's single 2.4GHz link — a track skip right
# after boot then waited on a starved go-librespot control call (field
# log 2026-07-17: /next timed out ~20s after resume, mid-sweep). Push the
# first sweep past the initial interaction window.
SYNC_DELAY_S = int(os.environ.get("VIBB_SYNC_DELAY", 90))
_sync_wake = threading.Event()
# AM-139: every library save bumps this. The sweep's own pauses wait on —
# and clear — _sync_wake, so a save that landed WHILE a round ran was
# swallowed and the new entry waited for the next round, up to 6 h. The
# round remembers the count it loaded the library at; a different count at
# its end means "go again now".
_SAVES = [0]
# target -> cache setting as the previous round saw it: what is new or
# changed since then is synced FIRST in the next round (AM-139)
_SYNCED = {}


# AM-171: a save asks for what the save could have changed — the entries
# that are new or re-configured. The whole library is the 6-hourly round's
# job; a caller that really needs it now (a Storytel login: the shelf's
# books are old entries that only now can be fetched) says full=True.
_FULL_ASKED = [False]
SYNCED_FILE = os.path.join(STATE_DIR, "sweep-synced.json")


def wake_sync(full=False):
    """The library was saved: sweep soon (and do not lose this)."""
    if full:
        _FULL_ASKED[0] = True
    _SAVES[0] += 1
    _sync_wake.set()


# AM-183: targets whose listing just came from the vibb server (new
# episodes, found by the server): the next save round takes them up too,
# though the library itself did not change.
_LISTED = set()
_LISTED_LOCK = threading.Lock()


def wake_sync_for(targets):
    """New listings for these entries arrived: sweep them soon."""
    with _LISTED_LOCK:
        _LISTED.update(t for t in targets if isinstance(t, str))
    wake_sync()


def _take_listed():
    with _LISTED_LOCK:
        out = set(_LISTED)
        _LISTED.clear()
    return out


def _synced_load():
    """What the last round saw, across a restart of the daemon (AM-171):
    without it the first save after every install.sh was a full round —
    nobody could say what had changed."""
    try:
        with open(SYNCED_FILE) as f:
            d = json.load(f)
        if isinstance(d, dict):
            _SYNCED.clear()
            _SYNCED.update({str(k): v if isinstance(v, str) else int(v)
                            for k, v in d.items()})
    except (OSError, ValueError, TypeError):
        pass


def _sync_key(e):
    """What a round remembers of an entry's choice: its cache setting, and
    for a Storytel series on the whole series "<cache>|series" — so the
    switch either way is a change the next save round takes up."""
    n = e.get("cache") or 0
    return f"{n}|series" if e.get("storytel") == "series" else n


def _storytel_args(e, n):
    """storytel.py's command line for an entry (the status row matches the
    running sync by it)."""
    return (["sync", e["target"], str(n)]
            + (["series"] if e.get("storytel") == "series" else []))


def _synced_save():
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(SYNCED_FILE + ".tmp", "w") as f:
            json.dump(_SYNCED, f)
        os.replace(SYNCED_FILE + ".tmp", SYNCED_FILE)
    except OSError:
        pass


def _changed(entries):
    """The entries a save round is about: new since the last round saw the
    library, or with another cache setting. (An entry whose sync playback
    cut short is not recorded as seen, so it counts until it is done.)"""
    return [e for e in entries
            if _SYNCED.get(e["target"]) != _sync_key(e)]


def _fresh_first(entries):
    """Reorder in place: entries added or re-configured since the last
    round come first. Returns how many. Nothing is 'fresh' in the first
    round after a start — the order is then the library's own."""
    if not _SYNCED:
        return 0
    def fresh(e):
        n = e.get("cache") or 0
        return n != 0 and _SYNCED.get(e["target"]) != _sync_key(e)
    head = [e for e in entries if fresh(e)]
    if head:
        entries[:] = head + [e for e in entries if not fresh(e)]
    return len(head)


def _sync_args_for(target, n):
    m = re.match(r"https?://radio\.nrk\.no/podkast/([a-z0-9_-]+)", target, re.I)
    if m:
        return ["sync", m.group(1), str(n), "podcast"]
    m = re.match(r"https?://radio\.nrk\.no/serie/([a-z0-9_-]+)/?$", target, re.I)
    if m:
        return ["sync", m.group(1), str(n), "series"]
    if target.startswith(("http://", "https://")) and not is_spotify(target):
        return ["sync-feed", target, str(n)]
    return None  # spotify (global cache) / local folders (already offline)


SWEEP_STAMP = os.path.join(STATE_DIR, "last-sweep.json")

# A sweep in progress holds the idle auto-off (owner 2026-09-21: a batch
# of new Storytel books must finish, on the charger or on battery above
# a floor, whatever engine is fetching). The daemon publishes
# sweeping() in /status; idle.py holds on it, bounded and battery-gated
# there. Three sources, one answer: this round (our own sync children,
# the soloist warm batch, the retry pass), and — go-librespot only —
# the download the fork runs in the background AFTER /cache/download
# returned, visible only as its cache dir being written.
_SWEEP = {"active": False, "since": 0.0}
GO_CACHE_QUIET_S = float(os.environ.get("VIBB_GO_CACHE_QUIET", 120))
_GO_CACHE = {"at": 0.0, "val": False}


def _go_cache_busy():
    """go-librespot is writing its audio cache: a `.tmp` file (one per
    track in flight, renamed into place when done) or a shard directory
    touched within GO_CACHE_QUIET_S (the fork paces tracks 1.5-2.5 s
    apart, so a poll can land between two files). Layout is
    <dir>/audio/<2 hex>/<file> — ~256 shard stats, cached 30 s; never
    walks the files. False under soloist (its pass is reported by the
    sidecar) and when the dir is missing."""
    if _soloist():
        return False
    now = time.monotonic()
    if now - _GO_CACHE["at"] < 30.0:
        return _GO_CACHE["val"]
    _GO_CACHE["at"] = now
    busy = False
    try:
        from vibb import sysinfo
        root = os.path.join(sysinfo.spotify_cache_dir(), "audio")
        with os.scandir(root) as shards:
            for shard in shards:
                if not shard.is_dir():
                    continue
                if time.time() - shard.stat().st_mtime > GO_CACHE_QUIET_S:
                    continue
                busy = True   # written moments ago
                break
    except OSError:
        busy = False
    _GO_CACHE["val"] = busy
    return busy


def sweeping():
    """A cache sweep is fetching right now, on any engine — see _SWEEP."""
    return bool(_SWEEP["active"]) or _go_cache_busy()
SYNC_STAGGER_S = int(os.environ.get("VIBB_SYNC_STAGGER", 4))
# The sweep must NEVER disturb active listening: its downloads share the
# single 2.4GHz radio with the Spotify stream AND the A2DP link, and a
# saturated radio starves control calls and fools the offline prober
# (field 2026-07-18: the sweep made pausing a song a two-minute fight).
# The daemon sets BUSY_CHECK to "is anything audible right now"; while it
# returns True the sweep holds off, and an in-flight download is
# ABANDONED (terminated, retried next sweep — syncs are incremental so
# little is lost) the moment playback starts.
BUSY_CHECK = None  # set by the daemon; None = never busy (CLI use)
# AM-180: set by the daemon — called when a sweep pass ends (the server
# link reports the box's state after one). Must be cheap and never raise.
SWEEP_DONE = None
SYNC_SETTLE_S = float(os.environ.get("VIBB_SYNC_SETTLE", "15"))
# AM-98: what playback interrupted gets ONE more try once the box has been
# quiet this long — within this bound; otherwise the next sweep (6 h)
SYNC_RETRY_QUIET_S = float(os.environ.get("VIBB_SYNC_RETRY_QUIET", "60"))
SYNC_RETRY_MAX_S = float(os.environ.get("VIBB_SYNC_RETRY_MAX", str(30 * 60)))
SYNC_RETRY_POLL_S = float(os.environ.get("VIBB_SYNC_RETRY_POLL", "5"))
SYNC_BUSY_RECHECK_S = int(os.environ.get("VIBB_SYNC_BUSY_RECHECK", 30))


def _busy():
    try:
        return bool(BUSY_CHECK and BUSY_CHECK())
    except Exception:
        return False  # a broken check must never stall the sweep forever


class SweepYield(Exception):
    """Raised when a running sync is abandoned because playback started."""


def _last_sweep():
    """Wall-clock time of the last completed sweep, or 0. Wall-clock (not
    monotonic) so it survives reboots — the whole point is to NOT sweep
    again on every restart when the last one was within the interval."""
    try:
        with open(SWEEP_STAMP) as f:
            return float(json.load(f)["at"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0.0


def _stamp_sweep():
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(SWEEP_STAMP + ".tmp", "w") as f:
            json.dump({"at": time.time()}, f)
        os.replace(SWEEP_STAMP + ".tmp", SWEEP_STAMP)
    except OSError:
        pass


def _did_work(f):
    """Did the sync child download anything? Its own output says so — a
    'cached …'/'failed …' line (content.py), 'downloading …' (storytel.py)
    or cached episode images. A no-change check leaves none of these."""
    try:
        f.seek(0)
        text = f.read().decode("utf-8", "replace")
    except (OSError, ValueError):
        return True   # unreadable: assume work, keep the old pacing
    return bool(re.search(r"^(cached|failed) |: downloading |cached \d+ episode image",
                          text, re.M))


def _log_outcome(name, worked, t0):
    """One journal line per entry with what the sync DID — the child's own
    'nothing new' went to stderr, surfaced only on failure, so a sweep that
    found nothing looked identical to one that downloaded (field 2026-10-20)."""
    log(f"cache sweep: {name} — {'downloaded' if worked else 'nothing new'} "
        f"({time.monotonic() - t0:.1f}s)")


def _breathe(worked):
    """The pause between entries exists for the radio and the SD card
    after a DOWNLOAD; a child that only re-checked a catalog (one request,
    nothing written) earned none. With ~30 entries and a 4 s pause, an
    all-quiet sweep spent ~2 of its 3.5 min breathing (field 2026-10-20);
    now it moves straight on."""
    if worked:
        _sync_wake.wait(SYNC_STAGGER_S)
        _sync_wake.clear()


# What the sweep is fetching THIS moment, for library_status(): the argv of
# the running sync child, and the Spotify lists the running pass was asked
# for. In-process facts — the sweeper is a thread of the daemon — so the
# phone app's "downloading" is not a guess from file times.
_NOW = {"sync": None, "warm": frozenset()}


def _marks_now(fn):
    def run(args, mod=None):
        _NOW["sync"] = list(args)
        try:
            return fn(args, mod=mod)
        finally:
            _NOW["sync"] = None
    return run


@_marks_now
def _sync_one(args, mod=None):
    """Run one content.py sync, kept off the audio's back: nice-19, and
    pinned to a single core (taskset) so the ffmpeg transcode can't take
    both cores from playback. Downloads are sequential (one at a time).
    Watched: if playback starts MID-download the child is terminated and
    SweepYield raised — the radio belongs to the music, and the next
    sweep re-runs the (incremental) sync for pennies."""
    cmd = [sys.executable, mod or content.__file__, *args]
    if _TASKSET:
        cmd = [_TASKSET, "-c", "1"] + cmd
    # stderr to a temp file, not DEVNULL: a subprocess that dies (a bad
    # import, an auth failure) used to vanish without a trace — a whole
    # storytel series "synced" in six seconds and downloaded nothing,
    # invisibly (field 2026-08-15). A real file can't deadlock a pipe,
    # and we surface its tail on a non-zero exit.
    errf = tempfile.TemporaryFile()

    def tail():
        """The last of the subprocess's stderr, for the journal. A large
        storytel download narrates its progress there, so this is how a
        yielded-mid-book download shows how far it got — otherwise a
        big book looks stuck when it is actually filling in."""
        try:
            errf.seek(0)
            return errf.read()[-600:].decode("utf-8", "replace").strip()
        except OSError:
            return ""

    # stdout too (content.py prints 'cached <slug>/<id>' per download,
    # storytel.py logs 'downloading <id>'): the caller learns whether the
    # child did any WORK, and breathes only then (AM-103)
    proc = subprocess.Popen(cmd, stdout=errf,
                            stderr=errf,
                            preexec_fn=lambda: os.nice(19))
    deadline = time.monotonic() + 3600
    while True:
        try:
            proc.wait(timeout=2)
            if proc.returncode:
                t = tail()
                log(f"sync exited {proc.returncode} ({' '.join(args[:2])})"
                    + (f": {t}" if t else ""))
            worked = _did_work(errf)
            errf.close()
            return worked
        except subprocess.TimeoutExpired:
            pass
        if _busy() or time.monotonic() > deadline:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            t = tail()               # surface progress-so-far on a yield too,
            errf.close()             # or a big book looks stuck when it isn't
            if t:
                log(f"sync yielded ({' '.join(args[:2])}): {t}")
            if time.monotonic() > deadline:
                raise subprocess.TimeoutExpired(cmd, 3600)
            raise SweepYield()


_TASKSET = shutil.which("taskset")


# --- spotify pre-cache politeness (snapshot gating) --------------------------
# Re-POSTing /cache/download every 6h sweep is cheap for go-librespot
# (cached tracks are skipped) but still re-enumerates every context
# against Spotify's API four times a day. Gate it: playlists re-queue
# only when their snapshot_id changed (Spotify stamps a new one on ANY
# edit — one light GET /cache/snapshot against go-librespot's own
# session decides, fork v0.0.4, no Web API credentials needed),
# albums/tracks/episodes are immutable and queue exactly ONCE.
# Everything fails open — go-librespot down, offline, malformed state:
# behave like before the gate.

PRECACHE_STATE = os.path.join(STATE_DIR, "spotify-precache.json")


def _soloist():
    """The Spotify engine is soloistd (the install-time toggle)."""
    return _paths.GO_UNIT == "vibb-soloistd"


def _default_cache(target):
    """AM-45: under soloist a Spotify entry warms the moment it is added
    (owner: "warm the moment I add something"); the PWA toggle still turns
    it off per entry. Everything else keeps today's opt-in 0."""
    return 1 if (_soloist() and is_spotify(target)) else 0


# --- 4d: the soloist pass, driven from here (AM-37, AM-67, AM-70) ---------
WARM_POLL_S = float(os.environ.get("VIBB_WARM_POLL_S", "5"))
WARM_MAX_S = float(os.environ.get("VIBB_WARM_MAX_S", str(25 * 60)))
WARM_START = None   # set by the daemon: called when a pass starts (wifi ps off)


def _warm_health():
    try:
        with urllib.request.urlopen(spotify.API + "/soloist/health", timeout=3) as r:
            return json.loads(r.read() or b"{}")
    except (OSError, ValueError):
        return {}


def _warm_entry(uri, name, target=None):
    """One entry — see _warm_entries."""
    return _warm_entries([(uri, name, target)]).get(uri, False)


def _warm_entries(items, aborted=None):
    """POST /cache/download for EVERY due Spotify entry first, then STAY with
    the pass: one queue = one ownership of the child = one restart pair for
    all the lists of a sweep (AM-87), not one per list. While it runs: touch
    BUSY and the warming marker every WARM_POLL_S, abort the moment the box
    turns audible (AM-67). The library's precache state is stamped ONLY for
    the uris the sidecar reports done (health.warm_done, per uri; AM-70) —
    an aborted, stalled or partial pass stays due for the next sweep.
    Returns {uri: stamped}. `aborted` (a list) receives the (uri, name, target)
    of every list the box's own playback interrupted (AM-98)."""
    out = {}
    try:
        _radio.wait_paging_clear()
    except Exception:
        pass
    pending = []
    items = [(it[0], it[1], it[2] if len(it) > 2 else None) for it in items]
    for uri, name, _target in items:
        try:
            r = json.loads(spotify.go("/cache/download", timeout=10, body={"uri": uri}) or b"{}")
        except (OSError, ValueError) as exc:
            log(f"warm {name}: {exc!r}")
            out[uri] = False
            continue
        if r.get("done"):
            log(f"warm {name}: already done ({r.get('warmed')} warmed)")
            _precache_done(uri)
            out[uri] = True
            continue
        log(f"warm {name}: queued")
        pending.append((uri, name, _target))
    if not pending:
        return out
    if WARM_START:
        try:
            WARM_START()
        except Exception:
            pass
    t0 = time.monotonic()
    budget = WARM_MAX_S * len(pending)
    aborted_by_us = False
    # for library_status(); it also wants the warming marker fresh, so a
    # pass that dies in here does not read "downloading" for ever
    _NOW["warm"] = frozenset(u for u, _n, _t in pending)
    while True:
        _radio.touch_busy()
        _radio.touch_warming()
        h = _warm_health()
        if not h.get("warming"):
            break
        if not aborted_by_us and (_busy() or time.monotonic() - t0 > budget):
            log("warm: box busy — aborting the pass")
            try:
                spotify.go("/cache/abort", timeout=25)
            except OSError:
                pass
            aborted_by_us = True
        _sync_wake.wait(WARM_POLL_S)
        _sync_wake.clear()
    _NOW["warm"] = frozenset()
    done = h.get("warm_done") or {}
    newrows = h.get("warm_new") or {}
    last = h.get("warm_last") or {}
    for uri, name, target in pending:
        result = done.get(uri)
        if result is None and last.get("uri") == uri:
            result = last.get("result")          # an older sidecar: the last pass only
        if result == "done":
            log(f"warm {name}: done")
            _precache_done(uri)
            _warm_cleared(uri)
            out[uri] = True
            # AM-97: the carousel's 'new' dot for Spotify lists — the same
            # state the podcast sync feeds; first sight is acknowledged
            nw = newrows.get(uri) or {}
            if target and nw.get("newest"):
                try:
                    _mark_new_seen(target, nw["newest"])
                    if nw.get("added"):
                        log(f"warm {name}: {len(nw['added'])} new row(s) — badged")
                except Exception as exc:
                    log(f"warm {name}: new-badge state: {exc!r}")
        else:
            log(f"warm {name}: {result or 'no result'} — stays due")
            out[uri] = False
            if aborted_by_us or (result or "").startswith("aborted"):
                if aborted is not None:
                    aborted.append((uri, name, target))
            else:
                _warm_strike(uri, name, result)       # AM-172
    return out


_PENDING_SNAP = {}  # uri -> snapshot observed by the due-check

# AM-172: a list that cannot be fetched is not asked for at every round. One
# entry on the Zero was an audiobook the account has no access to: `no track`,
# then `partial (0 warmed)`, "stays due" — and every round restarted the
# Spotify engine twice and waited 15 s for it (taking a paused session with
# it, AM-64), for something that can never come. The same failing result
# WARM_STRIKES rounds in a row parks the list for WARM_PARK_S; then one try,
# and another park if it fails again. A pass that ends "done" forgets it, a
# pass playback aborted or the item budget cut short does not count, and
# turning the entry's cache off and on in the phone app asks again at once.
WARM_STRIKES = int(os.environ.get("VIBB_WARM_STRIKES", "3"))
WARM_PARK_S = float(os.environ.get("VIBB_WARM_PARK_S", str(7 * 86400)))
WARM_STRIKE_RESULTS = ("no track", "partial", "stalled")
WARM_STRIKE_FILE = os.path.join(STATE_DIR, "warm-strikes.json")


def _strikes():
    try:
        with open(WARM_STRIKE_FILE) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _strikes_save(d):
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(WARM_STRIKE_FILE + ".tmp", "w") as f:
            json.dump(d, f)
        os.replace(WARM_STRIKE_FILE + ".tmp", WARM_STRIKE_FILE)
    except OSError:
        pass


def _warm_strike(uri, name, result):
    """A pass ended without the list (and not because of us). Returns the
    count; says so once when the list gets parked."""
    what = next((w for w in WARM_STRIKE_RESULTS if (result or "").startswith(w)), None)
    if what is None:
        return 0
    d = _strikes()
    rec = d.get(uri) if isinstance(d.get(uri), dict) else {}
    n = (rec.get("n") or 0) + 1 if rec.get("what") == what else 1
    d[uri] = {"n": n, "what": what, "at": time.time()}
    _strikes_save(d)
    if n >= WARM_STRIKES:
        log(f"warm {name}: {what!r} {n} rounds in a row — parked, asked again "
            f"in {WARM_PARK_S / 86400:.0f} days (not available to this account? "
            "turning its cache off and on in the app asks at once)")
    return n


def _warm_cleared(uri):
    d = _strikes()
    if d.pop(uri, None) is not None:
        _strikes_save(d)


def _warm_parked(uri):
    rec = _strikes().get(uri)
    return (isinstance(rec, dict) and (rec.get("n") or 0) >= WARM_STRIKES
            and 0 <= time.time() - (rec.get("at") or 0) < WARM_PARK_S)


def _precache_state():
    try:
        with open(PRECACHE_STATE) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _precache_save(state):
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(PRECACHE_STATE + ".tmp", "w") as f:
            json.dump(state, f, indent=2)
        os.replace(PRECACHE_STATE + ".tmp", PRECACHE_STATE)
    except OSError:
        pass  # advisory politeness state — never break the sweep


# AM-99: a stamp is re-asked after this long. Under go-librespot the POST is
# fire-and-forget, so 'done' only ever meant 'queued' — a download cut by a
# restart or a power cut never came back for immutable content, and never
# for a playlist until it was edited. A re-ask is cheap on both engines
# (cached tracks are skipped; soloistd answers 'done' from its ledger).
PRECACHE_RECHECK_S = float(os.environ.get("VIBB_PRECACHE_RECHECK", str(24 * 3600)))


def _precache_stamp(prev):
    """(value, stamped_at) from a state entry: the new {"v","at"} shape, or
    a legacy bare value (snapshot id / "queued") with no known age."""
    if isinstance(prev, dict):
        return prev.get("v"), prev.get("at")
    return prev, None


def _precache_fresh(prev_at):
    return prev_at is not None and time.time() - prev_at <= PRECACHE_RECHECK_S


def _precache_due(uri):
    state = _precache_state()
    prev = state.get(uri)
    prev_v, prev_at = _precache_stamp(prev)
    kind = uri.split(":")[1] if uri.count(":") >= 2 else ""
    if kind == "show":
        return True  # new episodes arrive: like a playlist, always ask (AM-99)
    if kind in ("album", "track", "episode"):
        # immutable content: once, then a daily re-ask (AM-99) — an unknown
        # age (a legacy "queued" stamp) counts as due
        return prev is None or not _precache_fresh(prev_at)
    if kind == "playlist":
        try:
            snap = spotify.snapshot(uri)
        except Exception:
            return True  # fail open — behave like before the gate
        if snap and prev_v == snap and _precache_fresh(prev_at):
            return False
        _PENDING_SNAP[uri] = snap
        return True
    return True  # artist/unknown: always (they change invisibly)


def _precache_done(uri):
    state = _precache_state()
    state[uri] = {"v": _PENDING_SNAP.pop(uri, None) or "queued", "at": time.time()}
    _precache_save(state)


def _precache_prune(active_uris):
    """Forget targets whose cache setting was turned OFF — so turning it
    back on re-queues once (the parent's 'download again' lever)."""
    state = _precache_state()
    kept = {u: s for u, s in state.items() if u in active_uris}
    if kept != state:
        _precache_save(kept)
    d = _strikes()                                    # AM-172: and its strikes
    left = {u: r for u, r in d.items() if u in active_uris}
    if left != d:
        _strikes_save(left)


# --- 'new episode' badge state ----------------------------------------------
# A podcast/series entry is 'new' when a sweep has downloaded an episode
# newer than the one the listener last engaged with — surfaced as a dot
# on its carousel tile, cleared when they play it. We never auto-jump to
# the new episode (resume stays predictable, no surprise audio); the dot
# just says 'there's fresh content here'. State: {target: {newest, ack}}
# — newest != ack means unacknowledged new content.
NEW_STATE = os.path.join(STATE_DIR, "podcast-new.json")


def _new_state():
    try:
        with open(NEW_STATE) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _new_save(state):
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(NEW_STATE + ".tmp", "w") as f:
            json.dump(state, f, indent=2)
        os.replace(NEW_STATE + ".tmp", NEW_STATE)
    except OSError:
        pass  # advisory badge state — never break the sweep


def _mark_new_seen(target, newest_id):
    """Record the newest cached episode after a sync. The FIRST time we
    see a show we acknowledge it (existing content must not all light up
    as 'new' the moment this feature ships); after that, a changed newest
    id leaves 'ack' behind so the entry reads as new until it's played."""
    if not newest_id:
        return
    state = _new_state()
    cur = state.get(target)
    if cur is None:
        state[target] = {"newest": newest_id, "ack": newest_id}
    elif cur.get("newest") != newest_id:
        state[target] = {"newest": newest_id, "ack": cur.get("ack")}
    else:
        return
    _new_save(state)


def is_new(target):
    """Does this entry have unacknowledged new content?"""
    s = _new_state().get(target) or {}
    return bool(s.get("newest")) and s.get("newest") != s.get("ack")


def acknowledge_new(target):
    """The listener engaged with the show (played it) — clear its badge."""
    state = _new_state()
    s = state.get(target)
    if s and s.get("ack") != s.get("newest"):
        s["ack"] = s.get("newest")
        _new_save(state)


def new_targets():
    """Every target with an unacknowledged new episode (for /library)."""
    return {t for t, s in _new_state().items()
            if s.get("newest") and s.get("newest") != s.get("ack")}


def _new_prune(active_targets):
    state = _new_state()
    kept = {t: s for t, s in state.items() if t in active_targets}
    if kept != state:
        _new_save(kept)


def _quiet_for(quiet_s, max_s):
    """True once the box has been NOT busy for quiet_s in a row; False when
    max_s pass without such a stretch (the sweep then leaves it to its next
    round). Polls with the wake event so a library save is not missed."""
    t0 = time.monotonic()
    quiet_since = None
    while True:
        if _busy():
            quiet_since = None
        else:
            quiet_since = quiet_since or time.monotonic()
            if time.monotonic() - quiet_since >= quiet_s:
                return True
        if time.monotonic() - t0 > max_s:
            return False
        _sync_wake.wait(SYNC_RETRY_POLL_S)
        _sync_wake.clear()


def _retry_interrupted(interrupted, warm_retry):
    """AM-98: one more try, once the box has been quiet SYNC_RETRY_QUIET_S,
    for what playback interrupted in this round — a half-downloaded episode
    or an aborted warm pass used to wait for the next sweep, up to 6 h,
    even when the kid pressed pause two minutes later. Bounded by
    SYNC_RETRY_MAX_S. Returns (interrupted, warm_retry) STILL owed — the
    wait for the next round keeps trying them (AM-139)."""
    if not interrupted and not warm_retry:
        return [], []
    if not _quiet_for(SYNC_RETRY_QUIET_S, SYNC_RETRY_MAX_S):
        log("cache sweep: box stayed busy — what playback interrupted is "
            "kept and tried again when it turns quiet")
        return list(interrupted), list(warm_retry)
    return _retry_run(interrupted, warm_retry)


def _retry_run(interrupted, warm_retry):
    """Run what is owed now. Returns what is owed still."""
    log(f"cache sweep: box quiet — retrying {len(interrupted)} sync(s) and "
        f"{len(warm_retry)} Spotify list(s) playback interrupted")
    left, left_warm = [], []
    for item in interrupted:
        argv, mod, e, badge = item
        while _busy():
            _sync_wake.wait(SYNC_BUSY_RECHECK_S)
            _sync_wake.clear()
        log(f"cache sweep: {e['name']} ({' '.join(argv)}) — retry")
        try:
            _sync_one(argv, mod=mod)
        except SweepYield:
            log(f"cache sweep yields to playback again ({e['name']} — kept)")
            left.append(item)
        except (OSError, subprocess.TimeoutExpired) as exc:
            log(f"cache sweep failed for {e['name']}: {exc!r}")
        if badge:
            try:
                _mark_new_seen(e["target"], content.newest_episode_id(e["target"]))
            except Exception:
                pass
        _sync_wake.wait(SYNC_STAGGER_S)
        _sync_wake.clear()
    if warm_retry:
        while _busy():
            _sync_wake.wait(SYNC_BUSY_RECHECK_S)
            _sync_wake.clear()
        _warm_entries(warm_retry, aborted=left_warm)
    return left, left_warm


def _wait_next_round(left, left_warm, saves_at, end=None, owed=None):
    """Sleep until the next round is due: SYNC_INTERVAL_S, or a library
    save. What playback interrupted is not parked for that long (AM-139):
    each time the box has been quiet SYNC_RETRY_QUIET_S it is tried again,
    until it is done — a kid who listens for an hour no longer costs the
    new book six."""
    # AM-171: `end` is when the next FULL round is due (a save round in
    # between does not push it out). Returns True when that time has come,
    # False when a library save ended the wait.
    if end is None:
        end = time.monotonic() + SYNC_INTERVAL_S
    quiet_since = None
    while _SAVES[0] == saves_at:
        rem = end - time.monotonic()
        if rem <= 0:
            return True
        if not left and not left_warm:
            _sync_wake.wait(rem)
            continue                      # a save changed _SAVES; else due
        busy = _busy()
        _sync_wake.wait(min(rem, SYNC_BUSY_RECHECK_S if busy
                            else SYNC_RETRY_POLL_S))
        if busy:
            quiet_since = None
            continue
        quiet_since = quiet_since or time.monotonic()
        if time.monotonic() - quiet_since < SYNC_RETRY_QUIET_S:
            continue
        _SWEEP["active"], _SWEEP["since"] = True, time.monotonic()
        try:
            left, left_warm = _retry_run(left, left_warm)
        finally:
            _SWEEP["active"] = False
        quiet_since = None
        if owed:
            # what the retry finished is seen now (AM-171): a later save
            # round must not take it for unfinished business again
            still = {it[2]["target"] for it in left} | {w[2] for w in left_warm}
            done = [t for t in owed if t not in still]
            for t in done:
                _SYNCED[t] = owed.pop(t)
            if done:
                _synced_save()
    return False


def _cache_sweeper():
    # Sweeps run on battery too: a box that mostly lives off the charger
    # otherwise never syncs at all — no fresh episodes, no covers. The
    # downloads run nice-19 + one-core so playback always wins.
    # TTL across reboots: if the last sweep was within SYNC_INTERVAL_S,
    # wait out the remainder instead of re-sweeping seconds after every
    # boot (redundant network+CPU that stole a track skip — field log
    # 2026-07-17). Fresh boxes / long-off boxes still sweep at SYNC_DELAY.
    _synced_load()
    due_in = max(SYNC_DELAY_S,
                 _last_sweep() + SYNC_INTERVAL_S - time.time())
    next_full = time.monotonic() + due_in
    full = not _sync_wake.wait(due_in)   # False: a library save woke us
    _sync_wake.clear()
    if not full:
        # AM-171: the settle wait that every later save gets. Without it
        # the first save after a daemon start began a round at once, and
        # the second edit three seconds later bought another whole one
        # (the Zero, 2026-12-04 21:22: two rounds for two edits).
        while _sync_wake.wait(SYNC_SETTLE_S):
            _sync_wake.clear()
    while True:
        while _busy():  # active listening owns the radio — hold the sweep
            _sync_wake.wait(SYNC_BUSY_RECHECK_S)
            _sync_wake.clear()
        _SWEEP["active"], _SWEEP["since"] = True, time.monotonic()
        try:
            # First, so new playlists get covers in this very sweep.
            sync_profile_sections()
        except Exception as exc:
            log(f"profile sync failed: {exc!r}")
        saves_at = _SAVES[0]
        # AM-171: full = the 6-hourly round (or one asked for, or a box
        # that does not know what it last saw). Otherwise a save round:
        # only what the save can have changed.
        full = full or _FULL_ASKED[0] or not _SYNCED
        _FULL_ASKED[0] = False
        listed = _take_listed()   # a full round takes them up anyway
        lib = load_library()
        try:
            # Spotify covers (oEmbed): fetch what's missing, drop orphans.
            # Cheap once cached — one network round-trip per NEW entry.
            content.ensure_spotify_art(
                [e["target"] for s in lib["sections"] for e in s["entries"]])
        except Exception as exc:
            log(f"spotify art fetch failed: {exc!r}")
        try:
            content.shrink_covers()  # one-time downscale of old full-size art
        except Exception as exc:
            log(f"cover shrink failed: {exc!r}")
        warm_batch = []   # (uri, name) of every due Spotify list under soloist (AM-87)
        interrupted = []  # (argv, mod, entry, badge) playback cut short this round (AM-98)
        warm_retry = []
        st_token = None   # AM-184: this pass's one Storytel token ask
        entries = [e for s in lib["sections"] for e in s["entries"]]
        all_entries = list(entries)
        n_fresh = _fresh_first(entries)
        if not full:
            keep = {id(e) for e in _changed(entries)}
            keep |= {id(e) for e in entries if e["target"] in listed}
            entries = [e for e in entries if id(e) in keep]
            n_fresh = 0
            log("cache sweep: "
                + ("new listings from the server" if listed and not
                   _changed(all_entries) else "library saved") + " — "
                + (f"{len(entries)} new or changed entr"
                   f"{'y' if len(entries) == 1 else 'ies'}" if entries
                   else "nothing new to fetch")
                + "; the rest waits for the full round")
        elif n_fresh:
            log(f"cache sweep: {n_fresh} new or changed entr"
                f"{'y' if n_fresh == 1 else 'ies'} first")
        for i, e in enumerate(entries):
            if n_fresh and i == n_fresh and warm_batch:
                # the new Spotify lists now, not after the whole library
                while _busy():
                    _sync_wake.wait(SYNC_BUSY_RECHECK_S)
                    _sync_wake.clear()
                _warm_entries(warm_batch, aborted=warm_retry)
                warm_batch = []
            n = e.get("cache") or 0
            # n>0 keep newest N, n==-1 keep all, n==0 no offline copies
            if n != 0 and is_spotify(e["target"]):
                uri = spotify.to_uri(e["target"])
                if not uri or _warm_parked(uri) or not _precache_due(uri):
                    continue  # unchanged playlist / done album: free
                # Spotify pre-cache (fork v0.0.3): POST /cache/download
                # pulls the whole context into go-librespot's disk
                # cache without playing — every later skip is a cache
                # hit instead of a cold CDN load. Async + internally
                # rate-limited (concurrency/delay/jitter + circuit
                # breaker), skips already-cached tracks, so a repeat
                # request per sweep is cheap. Same discipline as the
                # podcast syncs: only fires when nothing is audible.
                if _soloist():
                    # 4d: every due list into ONE pass after the walk
                    # over the library (AM-87) — one restart pair
                    warm_batch.append((uri, e["name"], e["target"]))
                    continue
                while _busy():
                    _sync_wake.wait(SYNC_BUSY_RECHECK_S)
                    _sync_wake.clear()
                try:
                    spotify.go("/cache/download", timeout=10,
                               body={"uri": uri})
                    log(f"cache sweep: {e['name']} (spotify "
                        "pre-cache queued)")
                    _precache_done(uri)
                except OSError as exc:
                    log(f"spotify pre-cache {e['name']}: {exc!r}")
                continue
            if os.path.isdir(e["target"]):
                # Local collection: heal per-track art for files that
                # never went through the uploader (hand-copied) —
                # runs regardless of the cache setting (the files ARE
                # the cache). folder_art_pending is pure stats, so a
                # healed folder costs no subprocess; the .none
                # markers keep art-less files from re-probing forever
                # (QA 2026-08-13).
                if not content.folder_art_pending(e["target"]):
                    continue
                while _busy():
                    _sync_wake.wait(SYNC_BUSY_RECHECK_S)
                    _sync_wake.clear()
                log(f"cache sweep: {e['name']} (art-heal)")
                worked = True
                try:
                    worked = _sync_one(["art-heal", e["target"]])
                except SweepYield:
                    log(f"cache sweep yields to playback ({e['name']} "
                        "abandoned — retried once the box is quiet)")
                    interrupted.append((["art-heal", e["target"]], None, e, False))
                except (OSError, subprocess.TimeoutExpired) as exc:
                    log(f"cache sweep failed for {e['name']}: {exc!r}")
                _breathe(worked)
                continue
            if n != 0 and storytel.is_storytel(e["target"]):
                # storytel downloads run storytel.py, not content.py:
                # bearer auth, a 302 to a signed url, one big file per
                # book. Otherwise IDENTICAL to the path below — the
                # busy-yield, SweepYield and new-badge all apply.
                while _busy():
                    _sync_wake.wait(SYNC_BUSY_RECHECK_S)
                    _sync_wake.clear()
                if st_token is None and storytel.linked():
                    # AM-184: ONE ask to the vibb server for the pass; the
                    # sync subprocesses read the jwt from the shared
                    # session file. No jwt: the downloads wait for the
                    # next pass (each entry would only fail its own ask)
                    st_token = storytel.ensure_token() or ""
                    if st_token:
                        log("cache sweep: Storytel waits for the next "
                            f"pass (no token: {st_token})")
                if st_token:
                    continue
                st_args = _storytel_args(e, n)
                log(f"cache sweep: {e['name']} (storytel {n}"
                    + (", whole series)" if len(st_args) > 3 else ")"))
                worked, t0 = True, time.monotonic()
                try:
                    worked = _sync_one(st_args, mod=storytel.__file__)
                    _log_outcome(e["name"], worked, t0)
                except SweepYield:
                    log(f"cache sweep yields to playback ({e['name']} "
                        "abandoned — retried once the box is quiet)")
                    interrupted.append((st_args, storytel.__file__, e, True))
                except (OSError, subprocess.TimeoutExpired) as exc:
                    log(f"cache sweep failed for {e['name']}: {exc!r}")
                try:
                    _mark_new_seen(e["target"],
                                   content.newest_episode_id(e["target"]))
                except Exception:
                    pass
                _breathe(worked)
                continue
            args = _sync_args_for(e["target"], n) if n != 0 else None
            if not args:
                continue
            while _busy():  # re-checked before EVERY entry
                _sync_wake.wait(SYNC_BUSY_RECHECK_S)
                _sync_wake.clear()
            log(f"cache sweep: {e['name']} ({' '.join(args)})")
            worked, t0 = True, time.monotonic()
            try:
                worked = _sync_one(args)
                _log_outcome(e["name"], worked, t0)
            except SweepYield:
                log(f"cache sweep yields to playback ({e['name']} "
                    "abandoned — retried once the box is quiet)")
                interrupted.append((args, None, e, True))
            except (OSError, subprocess.TimeoutExpired) as exc:
                log(f"cache sweep failed for {e['name']}: {exc!r}")
            # the sync wrote the fresh listing (feed.json / catalog);
            # note its newest episode so a genuinely new one badges
            try:
                _mark_new_seen(e["target"],
                               content.newest_episode_id(e["target"]))
            except Exception:
                pass
            _breathe(worked)  # between entries, after a download only
        if warm_batch:
            while _busy():
                _sync_wake.wait(SYNC_BUSY_RECHECK_S)
                _sync_wake.clear()
            _warm_entries(warm_batch, aborted=warm_retry)
        left, left_warm = _retry_interrupted(interrupted, warm_retry)
        if full:
            _stamp_sweep()
            next_full = time.monotonic() + SYNC_INTERVAL_S
        _SWEEP["active"] = False
        try:
            if SWEEP_DONE:
                SWEEP_DONE()
        except Exception:
            pass
        try:
            _precache_prune({spotify.to_uri(e["target"])
                             for s in lib["sections"] for e in s["entries"]
                             if e.get("cache") and is_spotify(e["target"])})
            _new_prune({e["target"] for s in lib["sections"]
                        for e in s["entries"]})
        except Exception:
            pass
        # what is still owed is NOT recorded as seen: a save round must
        # take it up again (AM-171), like the full round always did
        owed = {it[2]["target"] for it in left} | {w[2] for w in left_warm}
        _SYNCED.clear()
        _SYNCED.update({e["target"]: _sync_key(e)
                        for e in all_entries if e["target"] not in owed})
        _synced_save()
        owed = {e["target"]: _sync_key(e)
                for e in all_entries if e["target"] in owed}
        # a library save ends it (False); so does the full round's hour
        full = _wait_next_round(left, left_warm, saves_at, next_full, owed)
        _sync_wake.clear()
        # Coalesce edit bursts: EVERY save wakes us, and a parent
        # toggling eight settings in the PWA fired eight full sweep
        # passes back to back (field 2026-07-19 22:44). Wait until the
        # edits have been quiet for SYNC_SETTLE_S before starting.
        while _sync_wake.wait(SYNC_SETTLE_S):
            _sync_wake.clear()


# --- expansion (entry -> playable, titled episode list) -------------------------

def _natural_order(target):
    """The order content.expand_entries returns for this kind of target.
    Heuristic — used to decide whether an explicit order needs a reverse."""
    if re.match(r"https?://radio\.nrk\.no/podkast/", target, re.I):
        return "newest_first"
    if re.match(r"https?://radio\.nrk\.no/serie/", target, re.I):
        return "oldest_first"   # serial stories play from the beginning
    if target.startswith("storytel:"):
        return "oldest_first"   # a book series is read book 1 first
    if os.path.isdir(target):
        return "oldest_first"   # sorted filenames, part 1 first
    return "newest_first"       # RSS convention


def _cached_stems():
    """Basenames (sans extension) of every downloaded episode in the cache."""
    stems = set()
    for _root, _dirs, files in os.walk(CACHE_DIR):
        for f in files:
            stems.add(os.path.splitext(f)[0])
    return stems


_EXPAND_CACHE = {}  # (target, order, name) -> (monotonic, result)
EXPAND_TTL_S = 300  # menus re-open constantly; feeds change hourly at most


def expand_target(target, order="auto", name=None, tracks=False):
    if is_spotify(target):
        # The cover (oEmbed, fetched by the sweeper) still shows.
        try:
            image = content.collection_image(target)
        except Exception:
            image = None
        episodes = []
        pending = False
        if tracks:
            # Fork v0.1.2: playlists AND albums are expandable —
            # go-librespot lists the tracks (no Web API). Opt-in via
            # tracks=True: only the now-view song picker asks for it;
            # the browse flows keep treating spotify entries as leaf
            # "play all" cards (a menu tap must PLAY, not open a list).
            # Row shape matches the episode picker: id doubles as the
            # /play episode param, which player.py routes to
            # skip_to_uri.
            try:
                uri = spotify.to_uri(target)
                listing = spotify.context_tracks(uri) if uri else {}
                # The settle-poll is bounded (4s): a cold 800-track
                # context can time out still enumerating (ready=false)
                # or still sweeping metadata (cached < length). Say so —
                # without the flag the screen read an empty listing as
                # "no list exists" and the PWA pinned an empty queue
                # card until the target changed (architect review
                # 2026-08-03). A retry completes it; a FAILURE below
                # stays pending=False: retrying a 400 forever is wrong.
                pending = (not listing.get("ready", True)
                           or (listing.get("cached") or 0)
                           < (listing.get("length") or 0))
                for t in listing.get("tracks") or []:
                    meta = t.get("track")
                    if not meta:
                        continue  # sweep still filling — next open has it
                    artists = ", ".join(meta.get("artist_names") or [])
                    title = meta.get("name") or t.get("uri")
                    episodes.append(
                        {"id": t.get("uri"),
                         "title": f"{title} — {artists}" if artists
                                  else title,
                         "url": t.get("uri"),
                         "image": meta.get("album_cover_url"),
                         "cached": False})
            except (OSError, ValueError):
                # OSError: not listable (400), pre-v0.1.2 fork, api down.
                # ValueError: a session drop mid-listing answers 204/empty
                # body and json.loads(b"") raises it — same degradation
                # as down, not a crash bubbling to the /expand route
                # (QA audit 2026-08-03).
                episodes, pending = [], False
        return {"kind": "spotify", "name": name, "target": target,
                "order": "auto", "image": image, "episodes": episodes,
                "pending": pending}
    key = (target, order, name)
    hit = _EXPAND_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < EXPAND_TTL_S:
        return hit[1]
    result = _expand_target_uncached(target, order, name)
    _EXPAND_CACHE[key] = (time.monotonic(), result)
    return result


def _expand_target_uncached(target, order, name):
    entries = content.expand_entries(target)
    if order != "auto" and order != _natural_order(target):
        entries = list(reversed(entries))
    stems = _cached_stems()
    episodes = []
    for e in entries:
        url = e["url"]
        eid = e.get("id")
        cached = (not url.startswith("http") and os.path.exists(url)) or \
                 (eid is not None and os.path.splitext(str(eid))[0] in stems)
        episodes.append({"id": eid, "title": e.get("title"), "url": url,
                         "image": e.get("image"), "cached": bool(cached)})
    try:  # show-level artwork (local cover file when synced -> works offline)
        image = content.collection_image(target)
    except Exception:
        image = None
    return {"kind": "list", "name": name, "target": target, "order": order,
            "image": image, "episodes": episodes}



# --- what is on the box, per entry (GET /library/status) ------------------------
# The phone app's rows say what was CHOSEN for an entry ("downloads to the
# box", "newest 10 kept"). This says how much of it is really here.
#
# LOCAL by construction — it answers on an HTTP thread of a battery box:
# state files and directory listings only. Never the network, never a feed,
# never the Spotify engine (the sidecar's ledger is read from its file; it
# is written after every track of a pass, so it is as fresh as asking), and
# nothing here waits on anything. One answer is kept STATUS_TTL_S.
#
# Counts and states only — a plain GET is open to the whole LAN: no paths,
# no uris, no titles.
#
# What each number MEANS, because none of them is "every byte is here":
#   podcasts / NRK / Storytel   the wanted episode's file exists under its
#       final name. Downloads go to <name>.part and are renamed when the
#       transfer ends, so a file that is there was fetched to its end.
#   own files                   audio files in the folder, as the player
#       lists them.
#   Spotify (soloistd only)     the rows of the remembered order that the
#       sidecar's ledger has as `warmed`. The pass marks a row when its
#       cache file reached most of the size its length implies ("fetched")
#       OR when nothing new arrived within a few seconds of starting it
#       ("cached"). The second cannot tell a whole file from one that was
#       only begun earlier — it is how a track that is already here looks,
#       and also how an episode Soloist fetches as it plays looks. For
#       music that is the box's own "done" (Soloist takes a whole track in
#       a couple of seconds, AM-81), so it is reported as done. For a show
#       or an episode it is reported as `walked` and `unsure`: the pass has
#       been through the rows, nothing more is claimed.
#   Spotify under go-librespot  nothing: that engine keeps no ledger, and
#       its "queued" stamp only ever meant "asked for" (AM-99).

SOLOIST_STORE = os.path.join(
    os.environ.get("VIBB_SOLOIST_DATA", "/var/lib/vibb-soloist"), "vibb")
SOLOIST_CACHE_ID = os.path.join(
    os.environ.get("VIBB_SOLOIST_CACHE_DIR", "/var/cache/vibb-soloist"),
    "vibb-cache-id")
# soloistd's own rules for when a ledger row still counts (_ledger_entry).
# Repeated here because the sidecar is a program, not a module to import;
# tests/library_status.py holds the two together.
LEDGER_V = 2
LEDGER_TTL_S = 30 * 24 * 3600
STATUS_TTL_S = float(os.environ.get("VIBB_STATUS_TTL", "5"))
_STATUS = {"key": None, "at": 0.0, "val": None}
_STATUS_LOCK = threading.Lock()
_PICKED = {}   # path -> ((mtime_ns, size), what `pick` kept of the file)
_ABSENT = object()


def _picked(path, pick):
    """`pick(parsed json)` of a state file, parsed once per version of the
    file — only what pick keeps stays in memory. _ABSENT for no file, None
    for one that cannot be read or is not what pick expects."""
    try:
        st = os.stat(path)
    except FileNotFoundError:
        _PICKED.pop(path, None)
        return _ABSENT
    except OSError:
        return None
    key = (st.st_mtime_ns, st.st_size)
    hit = _PICKED.get(path)
    if hit and hit[0] == key:
        return hit[1]
    try:
        with open(path, encoding="utf-8") as f:
            val = pick(json.load(f))
    except Exception:   # torn, not json, not the shape pick reads
        val = None
    _PICKED[path] = (key, val)
    return val


def _names(d):
    """The file names in a directory, or an empty set."""
    try:
        return set(os.listdir(d))
    except OSError:
        return set()


def _spotify_uri_local(target):
    """spotify.to_uri without its network leg: a spotify.link short link is
    only known once something else has resolved it in this process."""
    if spotify.URI_RE.match(target):
        return target
    if "spotify.link/" in target:
        target = spotify._SHORTLINKS.get(target) or ""
    m = spotify.LINK_RE.search(target)
    return f"spotify:{m.group(1)}:{m.group(2)}" if m else None


def _pick_order(d):
    return {"tracks": [u for u in d["tracks"] if isinstance(u, str)],
            "complete": bool(d.get("complete"))}


# The listings, as (id, title) in the file's own order. One pick per file
# (_picked keeps one value per path): the status uses the ids, the
# report's `newest` (library_newest) the titles too.
def _pick_nrk(c):          # NRK catalog-*.json, oldest first
    return [(str(ep["id"]), ep.get("title")) for ep in c["episodes"]]


def _pick_feed(c):             # <feed key>/feed.json, newest first
    return [(content._feed_episode_id(it[0]), it[1] if len(it) > 1 else None)
            for it in c["items"]]


def _pick_shelf(s):            # Storytel shelf.json, reading order
    return [(str(b["consumable_id"]), b.get("title"))
            for b in s.get("books") or [] if b.get("consumable_id")]


def _pick_episode_names(d):    # soloistd's meta.json: episode names only
    return {u: t.get("name") for u, t in d.items()
            if u.startswith("spotify:episode:") and isinstance(t, dict)}


def _pick_ledger(d):
    out = {}
    for uri, e in d.items():
        if isinstance(e, dict):
            out[uri] = {k: e.get(k) for k in (
                "warmed", "unavailable", "result", "complete", "v",
                "cache_id", "z_mb", "warmed_at")}
    return out


def _spotify_facts():
    """What every Spotify entry is judged against, read once per answer."""
    try:
        with open(SOLOIST_CACHE_ID) as f:
            cache_id = f.read().strip() or None
    except OSError:
        cache_id = None
    try:
        z_mb = max(100, int(_paths.read_settings().get("spotify_cache_gb", 20)) * 1024)
    except (TypeError, ValueError, AttributeError):
        z_mb = None
    return {"ledger": _picked(os.path.join(SOLOIST_STORE, "ledger.json"), _pick_ledger),
            "cache_id": cache_id, "z_mb": z_mb, "strikes": _strikes(),
            "warming": _radio.warming(), "now": time.time()}


def _warmed_now(row, facts):
    """A ledger row's `warmed` uris that still count, or None when they
    cannot be held against the cache they were made in."""
    warmed = row.get("warmed") if isinstance(row.get("warmed"), list) else []
    if warmed:
        if not facts["cache_id"] or facts["z_mb"] is None:
            return None
        at = row.get("warmed_at") or 0
        if (row.get("cache_id") != facts["cache_id"]
                or (row.get("z_mb") or 0) > facts["z_mb"]
                or (at and facts["now"] - at > LEDGER_TTL_S)):
            return []       # another cache, a smaller one, or a month old:
            #                 the sidecar forgets these rows at its next pass
    return warmed


def _spotify_status(e, n, facts):
    if not _soloist():
        return None     # go-librespot: no ledger — nothing is known
    uri = _spotify_uri_local(e["target"])
    if not uri:
        return None
    shows = uri.split(":")[1] in ("show", "episode")
    out = {"unit": "episodes" if shows else "songs"}
    rec = _picked(os.path.join(
        SOLOIST_STORE, "order-" + hashlib.sha1(uri.encode()).hexdigest()[:12] + ".json"),
        _pick_order)
    if rec is _ABSENT or rec is None:
        rec = {"tracks": [], "complete": False}
    tracks = rec["tracks"]
    ledger = facts["ledger"]
    if ledger is _ABSENT:
        ledger = {}     # no pass has ever run: nothing is here, and that IS known
    row = (ledger.get(uri) if isinstance(ledger, dict) else None) or {}
    # 'complete' is the pass's word that the order reaches the list's end;
    # a row from before LEDGER_V judged that from one window (AM-85)
    complete = bool(rec["complete"] and tracks and row.get("v") == LEDGER_V)
    if n == 0:
        if not complete:
            return None
        out["count"] = len(tracks)
        return out
    now = facts["now"]
    park = facts["strikes"].get(uri)
    if (isinstance(park, dict) and (park.get("n") or 0) >= WARM_STRIKES
            and 0 <= now - (park.get("at") or 0) < WARM_PARK_S):
        out["state"] = "parked"
        out["parked"] = {"rounds": int(park["n"]),
                         "retry_s": int((park.get("at") or 0) + WARM_PARK_S - now)}
        if park.get("what") in WARM_STRIKE_RESULTS:
            out["parked"]["what"] = park["what"]
    if ledger is None:
        # a ledger that cannot be read: how much is here is not known
        return out if "state" in out else None
    warmed = _warmed_now(row, facts)
    if warmed is None:
        # the rows cannot be held against the cache they were made in
        return out if "state" in out else None
    got = set(warmed)
    skip = set(row.get("unavailable") or [])
    out["have"] = sum(1 for u in tracks if u in got) if tracks else len(got)
    if complete:
        out["want"] = len(tracks)
    whole = bool(complete and warmed and row.get("result") == "done"
                 and set(tracks) <= got | skip)
    if "state" not in out:
        out["state"] = (("walked" if shows else "done") if whole
                        else "partial" if out["have"] else "none")
        if not whole and uri in _NOW["warm"] and facts["warming"]:
            out["active"] = True
    if shows:
        out["unsure"] = True
    return out


def _wanted(ids, n, newest_first):
    """The ids the entry's choice asks for: all, or the newest n."""
    if n < 0:
        return ids
    return ids[:n] if newest_first else ids[len(ids) - min(n, len(ids)):]


def _files_status(unit, ids, n, newest_first, names, exts, argv):
    """Episodes or books: `ids` is the listing the box last saw (None: it
    has none), `names` the files in the entry's directory."""
    out = {"unit": unit}
    if ids is None:
        # no listing on the box: only what lies in the directory is known
        out["have"] = sum(1 for f in names if f.endswith(exts))
        out["state"] = "partial" if out["have"] else "none"
    else:
        want = _wanted(ids, n, newest_first)
        out["want"] = len(want)
        out["have"] = sum(1 for i in want
                          if any(f"{i}{x}" in names for x in exts))
        out["state"] = ("done" if want and out["have"] == len(want)
                        else "partial" if out["have"] else "none")
    if out["state"] != "done" and _NOW["sync"] == argv:
        out["active"] = True
    return out


def _entry_status(e, facts):
    target, n = e["target"], e.get("cache") or 0
    if is_spotify(target):
        if "spotify" not in facts:
            facts["spotify"] = _spotify_facts() if _soloist() else {}
        return _spotify_status(e, n, facts["spotify"])
    if target.startswith("/"):
        if os.path.isdir(target):
            have = sum(1 for f in _names(target)
                       if f.lower().endswith(content.AUDIO_EXTS))
            return {"unit": "files", "have": have,
                    "state": "done" if have else "none"}
        if os.path.isfile(target):
            return {"unit": "files", "have": 1, "state": "done"}
        return {"unit": "files", "state": "missing"}
    if n == 0:
        return None     # streamed: nothing of it is kept here
    if storytel.is_storytel(target):
        # the shelf is in reading order and a count is the FIRST n books
        d = storytel.cache_dir(target)
        ids = _ids(_picked(os.path.join(d, "shelf.json"), _pick_shelf))
        if ids is not None and e.get("storytel") == "series":
            # the whole series: n books from where the child is
            ids, n = storytel.series_window(target, ids, n), -1
        return _files_status("books", ids, n, True, _names(d), (".mp3",),
                             _storytel_args(e, e.get("cache") or 0))
    argv = _sync_args_for(target, n)
    if not argv:
        return None
    if argv[0] == "sync":                       # NRK: its catalog, oldest first
        slug, kind = argv[1], argv[3]
        prefix = "catalog" if kind == "podcast" else f"catalog-{kind}"
        ids = _ids(_picked(os.path.join(CACHE_DIR, f"{prefix}-{slug}.json"),
                           _pick_nrk))
        d, newest_first = os.path.join(CACHE_DIR, slug), False
        exts = (".mp3",) if kind == "podcast" else (".m4a",)
    else:                                       # a feed: feed.json, newest first
        d = os.path.join(CACHE_DIR, content.feed_key(target))
        ids = _ids(_picked(os.path.join(d, "feed.json"), _pick_feed))
        newest_first, exts = True, (".mp3",)
    return _files_status("episodes", ids, n, newest_first, _names(d), exts, argv)


def _ids(rows):
    """The ids of a picked listing, or None when there is none."""
    return None if rows in (_ABSENT, None) else [i for i, _t in rows]


def library_status():
    """{"entries": {<entry id>: {...}}} — how much of each library entry is
    on the box. An entry the box knows nothing more about than the library
    already says is left out. Per entry (every key but `unit` only when
    known):
      unit    "songs" | "episodes" | "books" | "files"
      have    how many of the wanted ones are on the box
      want    how many the entry's choice asks for (absent: the box has
              no listing, or has not seen the list's end)
      count   Spotify with the download off: the list's length as last seen
      state   "done"     everything asked for is here
              "walked"   a Spotify show: the pass has been through every
                         episode (see the note above — not "whole")
              "partial"  some of it      "none"  nothing yet
              "parked"   a Spotify list the sweep has stopped asking for
                         (AM-172); `parked` = {rounds, retry_s, what}
              "missing"  an own folder that is not there
      active  true while the sweep is fetching this very entry
      unsure  true for Spotify shows: `have` counts rows the pass has been
              through, not files known to be whole"""
    try:
        st = os.stat(LIB_FILE)
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        key = None
    with _STATUS_LOCK:
        if (_STATUS["val"] is not None and _STATUS["key"] == key
                and 0 <= time.monotonic() - _STATUS["at"] < STATUS_TTL_S):
            return _STATUS["val"]
        entries, facts = {}, {}
        for s in load_library()["sections"]:
            for e in s["entries"]:
                try:
                    one = _entry_status(e, facts)
                except Exception as exc:   # one odd entry never takes the rest
                    log(f"library status: {e.get('name')}: {exc!r}")
                    one = None
                if one:
                    entries[e["id"]] = one
        val = {"entries": entries}
        _STATUS.update(key=key, at=time.monotonic(), val=val)
        return val


# --- the newest item the box HAS, per entry (the server's "Nytt") ----------------
# For the link's state report ONLY: it carries titles, so it never goes into
# library_status (GET /library/status is open to the LAN). The same local
# reads and files as the status; asked once per report, nothing on a timer.
#
# Per entry {"id": <stable id>, "title": <title or null>}, plus "unsure":
# true where library_status says unsure (a Spotify show: the pass walked
# the row, nothing more is claimed). "Newest" is the listing's own order:
#   NRK            the catalog's last episode whose file is here (oldest first)
#   podcast feed   the feed's first item whose file is here (newest first)
#   Storytel       the last book in reading order whose file is here
#   Spotify show   (soloistd only) the last row of the remembered order the
#                  ledger has as warmed (rows a pass finds are appended: the
#                  last is the newest, AM-97); the id is the episode's Spotify
#                  id, the title from the sidecar's meta.json
# Nothing for music (new songs are not news), own folders, an entry with the
# download off, or Spotify under go-librespot (no ledger). Ids and titles
# only: never an address.
NEWEST_TITLE_MAX = 200


def _title(t):
    return t[:NEWEST_TITLE_MAX] if isinstance(t, str) and t else None


def _newest_files(rows, names, exts, newest_first):
    """{id, title} of the newest listed item whose file is here, or None."""
    if rows in (_ABSENT, None):
        return None
    for i, t in (rows if newest_first else reversed(rows)):
        if any(f"{i}{x}" in names for x in exts):
            return {"id": i, "title": _title(t)}
    return None


def _newest_spotify(e, facts):
    uri = _spotify_uri_local(e["target"])
    if not uri or uri.split(":")[1] != "show":
        return None
    rec = _picked(os.path.join(
        SOLOIST_STORE, "order-" + hashlib.sha1(uri.encode()).hexdigest()[:12] + ".json"),
        _pick_order)
    ledger = facts["ledger"]
    if rec in (_ABSENT, None) or not isinstance(ledger, dict):
        return None
    got = set(_warmed_now(ledger.get(uri) or {}, facts) or ())
    newest = next((u for u in reversed(rec["tracks"]) if u in got), None)
    if not newest:
        return None
    names = _picked(os.path.join(SOLOIST_STORE, "meta.json"), _pick_episode_names)
    title = names.get(newest) if isinstance(names, dict) else None
    return {"id": newest.rsplit(":", 1)[1], "title": _title(title), "unsure": True}


def _entry_newest(e, facts):
    target, n = e["target"], e.get("cache") or 0
    if n == 0 or target.startswith("/"):
        return None
    if is_spotify(target):
        if not _soloist():
            return None
        if "spotify" not in facts:
            facts["spotify"] = _spotify_facts()
        return _newest_spotify(e, facts["spotify"])
    if storytel.is_storytel(target):
        d = storytel.cache_dir(target)
        return _newest_files(_picked(os.path.join(d, "shelf.json"), _pick_shelf),
                             _names(d), (".mp3",), False)
    argv = _sync_args_for(target, n)
    if not argv:
        return None
    if argv[0] == "sync":
        slug, kind = argv[1], argv[3]
        prefix = "catalog" if kind == "podcast" else f"catalog-{kind}"
        rows = _picked(os.path.join(CACHE_DIR, f"{prefix}-{slug}.json"), _pick_nrk)
        exts = (".mp3",) if kind == "podcast" else (".m4a",)
        return _newest_files(rows, _names(os.path.join(CACHE_DIR, slug)), exts, False)
    d = os.path.join(CACHE_DIR, content.feed_key(target))
    return _newest_files(_picked(os.path.join(d, "feed.json"), _pick_feed),
                         _names(d), (".mp3",), True)


def library_newest():
    """{entry id: {"id", "title", "unsure"?}} - see the note above."""
    out, facts = {}, {}
    for s in load_library()["sections"]:
        for e in s["entries"]:
            try:
                one = _entry_newest(e, facts)
            except Exception as exc:   # one odd entry never takes the rest
                log(f"library newest: {e.get('id')}: {type(exc).__name__}")
                one = None
            if one:
                out[e["id"]] = one
    return out


# --- static files + artwork proxy (the PWA) --------------------------------------

def artwork_roots():
    """Directories the artwork proxy may serve from: the episode cache,
    uploaded section logos, and any local folder that is a library target
    (their cover.jpg files)."""
    roots = [os.path.realpath(CACHE_DIR), os.path.realpath(ART_DIR)]
    for s in load_library()["sections"]:
        for e in s["entries"]:
            if os.path.isdir(e["target"]):
                roots.append(os.path.realpath(e["target"]))
    return roots


def artwork_allowed(path):
    real = os.path.realpath(path)
    return any(real == r or real.startswith(r + os.sep)
               for r in artwork_roots())


