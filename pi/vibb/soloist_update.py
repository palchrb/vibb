"""The Soloist binary updater (PLAN-pipewire-soloist.md D1, AM-50..52).

Spotify's builds expire after 90 days (exit code 10). The CDN gives a
fixed URL per architecture and, verified 2026-09-04, answers with an
ETag, Content-Length, `accept-ranges: bytes` and a FULL-OBJECT
`x-amz-checksum-crc32c` — and honours If-None-Match. So:

  check   one round trip, no body: 304 = nothing new
  fetch   stream to a tmp next to the binary, RESUMABLE with Range (a
          poweroff mid-download just leaves a tmp the next run continues
          — never trusted without its stored ETag + length)
  verify  CRC-32C of the whole file == the header (not a signature, but
          it catches every truncated or corrupted download), then the
          tar member `soloist` runs `--version` on its own (exec-sanity
          + the build line) before anything is replaced
  swap    os.replace: the old inode stays mapped for a running child,
          the previous binary is kept as `soloist.prev` for one cycle
  stage   (AM-163) a newer build the days-left rule does not want yet is
          still fetched once a week, verified and its version read, and
          kept as `soloist.staged.tar.gz` — NOT installed. The phone app
          shows it; its button installs that very file

The gates are the backup's: a trusted clock (TLS against the RTC-less
boot clock fails), nothing audible, and a time budget — the run is
driven from the idle-shutdown hook's second slot and a monotonic timer
(never OnCalendar: Persistent= would fire at boot on a bogus clock).
The redistribution rule holds: the box downloads for itself from
Spotify's URL; the repo never ships the archive. Restarting the child
is the sidecar's decision (AM-52): this module only notifies it.

Stdlib only. crc32c is not in the stdlib (zlib.crc32 is CRC-32/ISO-HDLC):
the 15-line table below is the Castagnoli one, check value 0xE3069283.
"""

import base64
import json
import os
import re
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request

from vibb.paths import STATE_DIR, clock_trusted

ARCH_URL = {
    "aarch64": "https://soloist-builds.spotifycdn.com/soloist_release_arm64.tar.gz",
    "armv7l": "https://soloist-builds.spotifycdn.com/soloist_release_arm32.tar.gz",
    "x86_64": "https://soloist-builds.spotifycdn.com/soloist_release_x86_64.tar.gz",
}
URL = os.environ.get("VIBB_SOLOIST_URL") or ARCH_URL.get(os.uname().machine, ARCH_URL["aarch64"])
BIN = os.environ.get("VIBB_SOLOIST_BIN", "/usr/local/bin/soloist")
STATE_FILE = os.environ.get("VIBB_SOLOIST_UPDATE_STATE",
                            os.path.join(STATE_DIR, "soloist-update.json"))
SIDECAR = os.environ.get("VIBB_GO_API", "http://127.0.0.1:3688")
# AM-156: the owner pressed 'Update Spotify now' in the phone app. The
# wish stands until a run has carried it out (or found nothing newer).
ASK_FILE = os.environ.get("VIBB_SOLOIST_UPDATE_ASK",
                          os.path.join(STATE_DIR, "soloist-update.ask"))
DAEMON_URL = os.environ.get("VIBB_DAEMON", "http://127.0.0.1:3678")
BUDGET_S = float(os.environ.get("VIBB_SOLOIST_UPDATE_BUDGET_S", "120"))
# Spotify rebuilds roughly daily; every build is functionally the same one
# for this box, so "download whenever the ETag changed" would pull 12.8 MB
# most days for nothing (owner, 2026-09-04). The CHECK stays free and
# frequent; the DOWNLOAD happens only when the installed build is getting
# close to its 90-day expiry — or when there is nothing installed, the
# installed one is expired/latched, or its age is unknown.
# 60 days left = the installed build is ~30 days old: a fresh build about
# every 30 days (owner), which also keeps >= 60 days of margin on the box
# for a long offline stretch. ~12 x 12.8 MB a year.
DOWNLOAD_WHEN_DAYS_LEFT = int(os.environ.get("VIBB_SOLOIST_UPDATE_DAYS_LEFT", "60"))
# AM-163: the box should KNOW when a real new version is out, and the
# only way to learn a build's version is to download it and run its
# `--version` (no changelog, no "latest" anywhere; checked 2026-12-04).
# So a timer run that finds a newer build it will NOT install yet keeps
# the archive beside the binary — STAGED, verified, its version read —
# at most once per STAGE_DAYS. The phone app shows what is staged; its
# button installs exactly that file. Installing on its own stays with
# the days-left rule above. 0 turns the staging off.
STAGE_DAYS = float(os.environ.get("VIBB_SOLOIST_STAGE_DAYS", "7"))
UA = "vibb-soloist-update/1"


def log(msg):
    print(f"soloist-update: {msg}", flush=True)


# --- CRC-32C (Castagnoli), reflected polynomial 0x82F63B78 -------------------
_POLY = 0x82F63B78
_TABLE = []
for _i in range(256):
    _c = _i
    for _ in range(8):
        _c = (_c >> 1) ^ _POLY if _c & 1 else _c >> 1
    _TABLE.append(_c)


def crc32c(data, crc=0):
    """CRC-32C of `data`, continuing from `crc` (a previous return value)."""
    crc ^= 0xFFFFFFFF
    for b in data:
        crc = _TABLE[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


def crc32c_b64(value):
    """The header's form: base64 of the big-endian 4-byte CRC."""
    return base64.b64encode(value.to_bytes(4, "big")).decode()


def file_crc32c(path, chunk=1 << 20):
    crc = 0
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                return crc
            crc = crc32c(block, crc)


# --- state ---------------------------------------------------------------------

def state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def ask():
    """The phone app's button (AM-156): fetch the build on the CDN at the
    next run, whatever the installed one has left. The days-left rule is
    for the timer — Spotify rebuilds about daily, and 13 MB a day for
    nothing is what it spares the box. A person asking is not nothing: a
    new version may carry what they are waiting for, and the button did
    nothing at all with 82 days left (field 2026-12-04). The Bluetooth
    rule still stands for it: nothing is downloaded under a playing
    headset, the wish just waits for the next run."""
    os.makedirs(os.path.dirname(ASK_FILE), exist_ok=True)
    with open(ASK_FILE, "w") as f:
        f.write(str(int(time.time())))


def asked():
    return os.path.exists(ASK_FILE)


def _ask_done():
    try:
        os.remove(ASK_FILE)
    except OSError:
        pass


def _save(st):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = f"{STATE_FILE}.tmp.{os.getpid()}"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, STATE_FILE)


# --- the CDN --------------------------------------------------------------------

def check(url=URL, etag=None, timeout=15):
    """None when the stored ETag still matches (304); else the new build's
    {etag, length, crc32c} from a 1-byte ranged GET (S3 answers 206 with
    the full object's headers — HEAD works too, but a ranged GET is the
    one that also proves accept-ranges for the resume path)."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Range": "bytes=0-0",
                                               **({"If-None-Match": etag} if etag else {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            h = r.headers
            total = h.get("Content-Range", "").rpartition("/")[2] or h.get("Content-Length")
            return {"etag": (h.get("ETag") or "").strip(),
                    "length": int(total or 0),
                    "crc32c": (h.get("x-amz-checksum-crc32c") or "").strip() or None,
                    "modified": h.get("Last-Modified")}
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return None
        raise


def fetch(url, dest_tmp, expected, deadline, timeout=30):
    """Stream the archive to dest_tmp, resuming a partial tmp ONLY when it
    belongs to the same ETag+length (recorded beside it). Returns True when
    the file is complete and its CRC matches; False on a budget stop (the
    partial stays for the next run); raises on a checksum mismatch."""
    meta = dest_tmp + ".meta"
    have = 0
    try:
        with open(meta) as f:
            m = json.load(f)
        if m.get("etag") == expected["etag"] and m.get("length") == expected["length"]:
            have = os.path.getsize(dest_tmp)
    except (OSError, ValueError):
        have = 0
    if have >= expected["length"] and have:
        pass                                   # complete from a previous run
    else:
        if have == 0:
            for f in (dest_tmp, meta):
                try:
                    os.remove(f)
                except OSError:
                    pass
        with open(meta, "w") as f:
            json.dump({"etag": expected["etag"], "length": expected["length"]}, f)
        headers = {"User-Agent": UA}
        if have:
            headers["Range"] = f"bytes={have}-"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r, \
                open(dest_tmp, "ab" if have else "wb") as out:
            if have and r.status != 206:
                out.seek(0); out.truncate(); have = 0     # server ignored Range
            while True:
                block = r.read(1 << 16)
                if not block:
                    break
                out.write(block)
                # progress before the budget check: every run lands at least
                # one block, so a chain of short runs still converges
                if time.monotonic() > deadline:
                    out.flush()
                    log(f"budget reached at {out.tell()}/{expected['length']} bytes — resuming next run")
                    return False
    size = os.path.getsize(dest_tmp)
    if size != expected["length"]:
        raise RuntimeError(f"length mismatch: {size} != {expected['length']}")
    if expected.get("crc32c"):
        got = crc32c_b64(file_crc32c(dest_tmp))
        if got != expected["crc32c"]:
            for f in (dest_tmp, meta):
                try:
                    os.remove(f)
                except OSError:
                    pass
            raise RuntimeError(f"crc32c mismatch: {got} != {expected['crc32c']}")
    return True


def _extract_checked(archive, new):
    """The archive's `soloist` member written to `new`, and what it says
    to --version. Raises (and leaves no file) when it will not run."""
    with tarfile.open(archive) as tf:
        member = next((m for m in tf.getmembers() if os.path.basename(m.name) == "soloist"), None)
        if member is None:
            raise RuntimeError("archive has no 'soloist' member")
        with tf.extractfile(member) as src, open(new, "wb") as out:
            while True:
                block = src.read(1 << 20)
                if not block:
                    break
                out.write(block)
    os.chmod(new, 0o755)
    r = subprocess.run([new, "--version"], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        os.remove(new)
        raise RuntimeError(f"new binary failed --version (rc {r.returncode}): {r.stderr.strip()[:200]}")
    return (r.stdout.strip().splitlines() or ["?"])[0]


def install(archive, dest=BIN):
    """Extract `soloist`, exec-sanity it with --version, swap atomically,
    keep the previous binary as .prev. Returns the --version line."""
    new = dest + ".new"
    version = _extract_checked(archive, new)
    if os.path.exists(dest):
        os.replace(dest, dest + ".prev")
    os.replace(new, dest)
    return version


# --- AM-163: which version is this ---------------------------------------------
# `soloist 1.4.0.23 build 1795802503 (20261127) (gcedbef4d51) (linux/aarch64)`
# The first three numbers are the version; the fourth moves with every
# (about daily) build.
_VERSION_RE = re.compile(r"soloist\s+(\d+(?:\.\d+)*)(?:\s+build\s+(\d+))?(?:\s+\((\d{8})\))?",
                         re.I)


def parse_version(line):
    """{"version": "1.4.0.23", "build": 1795802503, "build_date":
    "2026-11-27"} from a --version line (or the child's banner); None for
    anything else."""
    m = _VERSION_RE.search(line) if isinstance(line, str) else None
    if not m:
        return None
    d = m.group(3)
    return {"version": m.group(1),
            "build": int(m.group(2)) if m.group(2) else None,
            "build_date": f"{d[:4]}-{d[4:6]}-{d[6:]}" if d else None}


def _numbers(version):
    return tuple(int(x) for x in version.split("."))


def compare(installed, other):
    """(newer, kind) of `other` against `installed`, both "1.4.0.23"
    strings. kind is "version" when one of the first three numbers
    differs and "build" when only what follows does. An unknown side:
    (True, None) — it is another build, and nobody can say more."""
    try:
        a, b = _numbers(installed), _numbers(other)
    except (AttributeError, ValueError):
        return True, None
    return b > a, ("version" if a[:3] != b[:3] else "build")


_INSTALLED = {}                 # (path, mtime_ns, size) -> --version line | None


def _stamp(dest, line):
    s = os.stat(dest)
    return {"line": line, "mtime": s.st_mtime_ns, "size": s.st_size}


def installed_build(dest=BIN, st=None):
    """The --version line of the binary ON DISK, or None. The state file's
    `version` only knows what the updater itself installed; the file is
    the truth (install.sh, a hand copy, a restored .prev). Asked once per
    binary: the answer is kept by mtime + size — in the state file by
    the updater's runs, in memory for the daemon."""
    try:
        s = os.stat(dest)
    except OSError:
        return None
    rec = (st or {}).get("installed")
    if isinstance(rec, dict) and rec.get("line") \
            and rec.get("mtime") == s.st_mtime_ns and rec.get("size") == s.st_size:
        return rec["line"]
    key = (dest, s.st_mtime_ns, s.st_size)
    if key not in _INSTALLED:
        line = None
        try:
            r = subprocess.run([dest, "--version"], capture_output=True, text=True, timeout=15)
            line = next((ln.strip() for ln in (r.stdout or "").splitlines()
                         if parse_version(ln)), None)
        except (OSError, subprocess.SubprocessError):
            pass
        _INSTALLED.clear()
        _INSTALLED[key] = line
    return _INSTALLED[key]


def summary(dest=BIN, health=None):
    """What the phone app shows (GET /soloist/update, AM-163). `health`
    is the sidecar's /soloist/health as the caller read it.

    installed   the binary on disk: its own --version; days_left is the
                running child's word (health) and only when that child
                IS this build — after a swap the child may still be the
                old one until the box is idle, and then nobody knows.
                installed_at is the file's mtime: the swap writes it, and
                a .prev put back by rename keeps its old one
    available   the staged archive, if its file is still there
    asked       the button was pressed and no run has carried it out yet
    rejected / trial   another part's keys in the same file, passed on"""
    st = state()
    if not isinstance(st, dict):
        st = {}
    h = health if isinstance(health, dict) else {}
    running = parse_version(h.get("build"))
    installed = None
    try:
        mtime = int(os.stat(dest).st_mtime)
    except OSError:
        mtime = None
    if mtime is not None:
        mine = parse_version(installed_build(dest, st))
        same = bool(mine and running and mine["version"] == running["version"]
                    and mine["build"] == running["build"])
        if mine is None and running:           # it would not say; the child did
            mine, same = running, True
        days = None
        if same:
            if h.get("state") == "expired":
                days = 0
            else:
                try:
                    days = int(h.get("days_left"))
                except (TypeError, ValueError):
                    days = None
        installed = {"version": mine["version"] if mine else None,
                     "build_date": mine["build_date"] if mine else None,
                     "days_left": days, "installed_at": mtime}
    available = None
    sg = st.get("staged")
    if isinstance(sg, dict) and _staged_on_disk(dest, sg):
        v = parse_version(sg.get("version"))
        newer, kind = compare(installed and installed["version"], v and v["version"])
        available = {"version": v["version"] if v else None, "staged_at": sg.get("at"),
                     "newer": newer, "kind": kind}
    rejected = st.get("rejected")
    trial = st.get("trial")
    return {"installed": installed, "available": available, "asked": asked(),
            "rejected": rejected if isinstance(rejected, list) else [],
            "trial": trial if isinstance(trial, dict) else None}


# --- AM-163: the staged archive ---------------------------------------------------

def _staged_path(dest):
    return dest + ".staged.tar.gz"


def _staged_on_disk(dest, sg):
    """Cheap: the file is there and as long as it was recorded."""
    try:
        return os.path.getsize(_staged_path(dest)) == sg.get("length")
    except (OSError, AttributeError):
        return False


def _drop_staged(dest):
    try:
        os.remove(_staged_path(dest))
    except OSError:
        pass


def _stage(url, dest, new, st, deadline):
    """A newer build is on the CDN and nothing says install it now: fetch
    it ONCE A WEEK into the staged file (the download's own tmp, budget,
    resume and CRC), read its version, install nothing. None when there
    is nothing to do this run; else the run's result. One staged archive
    at a time — a new one replaces the old."""
    if STAGE_DAYS <= 0:
        return None
    if any(r.get("etag") == new["etag"] for r in _rejected(st)):
        return None      # AM-164: this box gave up on that build — not worth 13 MB
    sg = st.get("staged")
    if isinstance(sg, dict) and sg.get("etag") == new["etag"] and _staged_on_disk(dest, sg):
        return None                                   # this very build is staged
    try:
        since = time.time() - float(st.get("stage_at") or 0)
    except (TypeError, ValueError):
        since = STAGE_DAYS * 86400
    if 0 <= since < STAGE_DAYS * 86400:
        return None
    log("staging it: downloaded and its version read, NOT installed "
        f"(at most every {STAGE_DAYS:g} days)")
    tmp = dest + ".download.tmp"
    seen = {"checked_at": time.time(), "available": new}

    def bad(e):
        # this archive is no good on this box: do not fetch 13 MB again
        # at every run — the weekly clock starts here too
        log(f"staging failed: {e!r}")
        for f in (tmp, tmp + ".meta"):
            try:
                os.remove(f)
            except OSError:
                pass
        _save({**st, **seen, "stage_at": time.time(), "last_error": repr(e)})
        return {"result": "not-yet", "why": "staging failed", "error": repr(e),
                "etag": new["etag"]}

    try:
        if not fetch(url, tmp, new, deadline):
            _save({**st, **seen, "pending": new})
            return {"result": "deferred", "etag": new["etag"], "staging": True}
    except OSError as e:
        # the network: the partial stays and the next run goes on with it
        log(f"staging: download failed: {e!r}")
        _save({**st, **seen, "last_error": repr(e)})
        return {"result": "not-yet", "why": "staging failed", "error": repr(e),
                "etag": new["etag"]}
    except RuntimeError as e:
        return bad(e)
    probe = dest + ".stagecheck.tmp"
    try:
        version = _extract_checked(tmp, probe)
        os.replace(tmp, _staged_path(dest))
    except (OSError, EOFError, RuntimeError, subprocess.TimeoutExpired, tarfile.TarError) as e:
        return bad(e)
    finally:
        for f in (probe, tmp + ".meta"):
            try:
                os.remove(f)
            except OSError:
                pass
    now = time.time()
    keep = {k: v for k, v in st.items() if k != "pending"}
    # the CDN has always sent its checksum; without one the file's own is
    # what the install can hold it against later
    crc = new["crc32c"] or crc32c_b64(file_crc32c(_staged_path(dest)))
    _save({**keep, **seen, "stage_at": now,
           "staged": {"etag": new["etag"], "length": new["length"],
                      "crc32c": crc, "version": version, "at": now}})
    log(f"staged {version} — the phone app's button installs it")
    return {"result": "staged", "etag": new["etag"], "version": version}


def _after_install(st, build, version, dest):
    """The state file after a swap: the new build's own record, and of
    the old one only what outlives a build (the weekly staging clock; the
    list of builds this box gave up on, which another part writes)."""
    now = time.time()
    out = {k: st[k] for k in ("stage_at", "checked_at", "rejected") if k in st}
    out.update({"etag": build["etag"], "length": build["length"],
                "crc32c": build.get("crc32c"), "version": version, "at": now})
    try:
        out["installed"] = _stamp(dest, version)
    except OSError:
        pass
    return out


def _install_staged(dest):
    """The owner asked (AM-156) and a staged archive is on disk: install
    THAT one — the version the app showed, not whatever the CDN has
    today. No network, so the Bluetooth gate has nothing to hold: the
    swap on disk was never the problem (AM-143), and the sidecar restarts
    the child when the box is idle (AM-52). None when there is nothing
    usable staged — the caller then downloads, behind the gate."""
    sg = state().get("staged")
    if not isinstance(sg, dict):
        return None
    import fcntl
    lock = open(dest + ".lock", "w")
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            log("another update run is in flight — the wish waits for the next one")
            return {"result": "skipped", "why": "locked"}
        st = state()
        sg = st.get("staged")
        if not isinstance(sg, dict):
            return None
        path = _staged_path(dest)
        rest = {k: v for k, v in st.items() if k != "staged"}
        if any(r.get("etag") == sg.get("etag") for r in _rejected(st)):
            # AM-164: a build this box rolled back stays rejected, also for
            # the button (the gate's rule) — the wish goes on to the CDN's
            # newest instead
            log(f"the staged build ({sg.get('version')}) was rejected on this box "
                "— not installing it")
            _drop_staged(dest)
            _save(rest)
            return None
        try:
            if not _staged_on_disk(dest, sg):
                raise RuntimeError("the staged archive is gone or cut short")
            if sg.get("crc32c") and crc32c_b64(file_crc32c(path)) != sg["crc32c"]:
                raise RuntimeError("the staged archive fails its crc32c")
            log("asked for in the phone app: installing the staged build "
                f"({sg.get('version')})")
            version = install(path, dest)
        except (OSError, EOFError, RuntimeError, subprocess.TimeoutExpired,
                tarfile.TarError) as e:
            log(f"staged build not usable: {e!r} — downloading instead")
            _drop_staged(dest)
            _save({**rest, "last_error": repr(e)})
            return None
        _drop_staged(dest)
        _save(_after_install(rest, sg, version, dest))
        log(f"installed {version}")
        _trial_begin(rest, sg, version, dest)     # AM-164: on trial like any install
    finally:
        lock.close()
    _ask_done()
    _notify_sidecar()
    return {"result": "updated", "etag": sg["etag"], "version": version, "from": "staged"}


# AM-143 (owner 2026-12-04): the DOWNLOAD only stays off the air while a
# Bluetooth speaker is actually playing (wifi load next to a live A2DP
# stream is the stutter/firmware-crash class) or a warm pass owns the
# engine. It borrowed the backup's wider predicate before — any playback,
# a silent BT link, a button press two minutes ago — and a box that is
# mostly in use when its timer fires skipped run after run. The SWAP was
# never the problem: the binary is replaced on disk under the running
# engine, and the sidecar restarts the child at its next idle moment or
# the next boot (AM-52).
WAIT_BUSY_S = float(os.environ.get("VIBB_SOLOIST_UPDATE_WAIT_S", "900"))
WAIT_POLL_S = float(os.environ.get("VIBB_SOLOIST_UPDATE_WAIT_POLL_S", "30"))
# this close to the expiry nothing holds the download: a minute of
# possible stutter beats a box with no Spotify at all
URGENT_DAYS_LEFT = int(os.environ.get("VIBB_SOLOIST_UPDATE_URGENT_DAYS", "7"))
DAEMON_URL = os.environ.get("VIBB_DAEMON_URL", "http://127.0.0.1:3679")


def _busy():
    """"a2dp" | "warming" | None. Fails open, like every busy check here."""
    try:
        with urllib.request.urlopen(DAEMON_URL + "/status", timeout=5) as r:
            st = json.loads(r.read() or b"{}")
    except Exception:
        return None
    if st.get("warming"):
        return "warming"
    if st.get("playing") and st.get("output") == "bt":
        return "a2dp"
    return None


def _urgent(dest):
    if not os.path.exists(dest):
        return True
    days = _installed_days_left()
    return days is not None and days <= URGENT_DAYS_LEFT


def _wait_not_busy(dest):
    """True when the download may go ahead. Waits out a Bluetooth session
    for up to WAIT_BUSY_S instead of giving the whole 6 h slot away."""
    t0 = time.monotonic()
    said = False
    while True:
        why = _busy()
        if not why:
            return True
        if _urgent(dest):
            log(f"box is busy ({why}) but the installed build is about to "
                "expire — going ahead")
            return True
        if time.monotonic() - t0 >= WAIT_BUSY_S:
            log(f"box is busy ({why}) — skipping this run")
            return False
        if not said:
            log(f"box is busy ({why}) — waiting up to {WAIT_BUSY_S:.0f}s for it to end")
            said = True
        time.sleep(WAIT_POLL_S)


def _installed_days_left():
    """How many days the INSTALLED build has left, from the sidecar's own
    reading of the child's startup line; None when nobody can tell."""
    try:
        with urllib.request.urlopen(SIDECAR + "/soloist/health", timeout=5) as r:
            h = json.loads(r.read() or b"{}")
        if h.get("state") == "expired":
            return 0
        d = h.get("days_left")
        return int(d) if d is not None else None
    except (OSError, ValueError, TypeError):
        return None


def _needs_download(new, st, dest):
    """A new build is on the CDN: is it worth 12.8 MB NOW?"""
    if not os.path.exists(dest):
        return True, "no binary installed"
    days = _installed_days_left()
    if days is None:
        return True, "installed build's expiry unknown"
    if days <= DOWNLOAD_WHEN_DAYS_LEFT:
        return True, f"installed build expires in {days} days"
    return False, f"installed build has {days} days left — not worth the download yet"


def _notify_sidecar():
    """AM-52: the sidecar decides when to restart the child (idle only,
    never on the poweroff path) and clears the exit-10 latch — a fresh
    build is a fresh 90 days."""
    try:
        req = urllib.request.Request(SIDECAR + "/soloist/updated", data=b"{}",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except OSError:
        return None


# --- AM-164: a new build is on trial, and one that fails goes back ------------
#
# The CRC and `--version` say the download is whole and the file runs. They
# do not say it PLAYS: 2.0.0.x logged in, said "playing" and sat in
# `buffering` at 0 (upstream issue, 2026-12-04; 1.4.0.33 put back fixed it).
# So an installed build is ON TRIAL until the box has heard it play once.
#
# Who does what — by privilege, not by taste:
#   the sidecar   (an ordinary user) is the only one who SEES the evidence:
#                 the child's exits, the session, a start that stays silent.
#                 It gives the verdict, in /soloist/health -> "trial". It
#                 cannot write /usr/local/bin.
#   the daemon    (root) sees the verdict in the sidecar's /status and starts
#                 this unit — the kick it already has for an expired build.
#   this module   (root, the unit) is the only one that SWAPS: it reads the
#                 verdict, puts `soloist.prev` back, records it here and
#                 tells the sidecar to restart the child. Every run settles
#                 a waiting verdict first — the 6 h timer and the shutdown
#                 hook carry it too, should the daemon's kick be lost.
# What the unprivileged side can make root do is exactly one thing: go back
# to the binary root itself installed before this one. Its `why` is text for
# the journal and the state file, cut and cleaned here.
#
# State (the phone app reads these two; shapes are frozen):
#   trial:    {etag, version, prev_version, since}
#   rejected: [{etag, version, at, why}]          newest last, the last 5
# and, for this module and the sidecar only:
#   prev:     {etag, version, length, crc32c, expires_at, session}
#             what a rollback restores, when the old build runs out, and
#             whether it had a session when it was replaced (without one a
#             new build that does not log in proves nothing)
#   trial_failed: {etag, version, at, why}   a build that failed with nothing
#             to go back to — it stays, and the next build is fetched at once
ROLLBACK_HOLD_DAYS = float(os.environ.get("VIBB_SOLOIST_ROLLBACK_HOLD_DAYS", "7"))
REJECTED_KEEP = 5


def _sidecar_health():
    try:
        with urllib.request.urlopen(SIDECAR + "/soloist/health", timeout=5) as r:
            h = json.loads(r.read() or b"{}")
        return h if isinstance(h, dict) else {}
    except (OSError, ValueError):
        return {}


def _notify_trial():
    """The state file changed under the sidecar: read it again (and, after
    a rollback, restart the child at once — the sidecar sees that in the
    file, not in this request)."""
    try:
        req = urllib.request.Request(SIDECAR + "/soloist/trial", data=b"{}",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except OSError:
        return None


def _version_of(path):
    try:
        r = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    return (r.stdout.strip().splitlines() or ["?"])[0]


def _day(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def _rejected(st):
    return [r for r in (st.get("rejected") or []) if isinstance(r, dict)]


def hold_until(st):
    """Automatic installs wait this long after the last rollback (epoch),
    or None. A week: Spotify rebuilds about daily, so a fix can be out the
    next morning — but each try costs the kids two silent starts before it
    is taken back, and once a week is what that is worth."""
    rej = _rejected(st)
    if not rej:
        return None
    try:
        return float(rej[-1].get("at") or 0) + ROLLBACK_HOLD_DAYS * 86400
    except (TypeError, ValueError):
        return None


def _trial_begin(st, new, version, dest):
    """Right after an install (`st` = the state BEFORE it): the build is on
    trial if there is a previous binary to go back to. A first install has
    none — nothing to compare with, nothing to restore, no trial."""
    cur = state()
    for k in ("trial", "prev", "trial_failed"):
        cur.pop(k, None)
    if _rejected(st):
        cur["rejected"] = _rejected(st)[-REJECTED_KEEP:]   # the install's save starts clean
    prev_bin = dest + ".prev"
    if not os.path.exists(prev_bin):
        _save(cur)
        return None
    h = _sidecar_health()            # still the OLD child: the sidecar restarts it after this
    days = _installed_days_left()
    prev_version = st.get("version") or _version_of(prev_bin) or "?"
    cur["prev"] = {"etag": st.get("etag"), "version": prev_version,
                   "length": st.get("length"), "crc32c": st.get("crc32c"),
                   "expires_at": (time.time() + days * 86400) if days is not None else None,
                   "session": h.get("state") in ("ok", "audio-unbound")}
    cur["trial"] = {"etag": new["etag"], "version": version,
                    "prev_version": prev_version, "since": time.time()}
    _save(cur)
    log(f"trial begins: {version} (etag {new['etag']}) is on trial until it has "
        f"played once — {prev_version} is kept to go back to")
    return cur["trial"]


def _rollback_gate(new, st, dest, want, why):
    """The download decision after a rollback: (want, why) again.

      the SAME etag  is not installed again. Two exceptions, both when the
                     installed build is running out, and neither can loop:
                     with <= URGENT_DAYS_LEFT days left it gets ONE more
                     try (the verdict may have been the network's); with
                     nothing left — expired, or no binary — it is installed
                     whatever its record, because a build that may not play
                     beats one that cannot start (and there is then nothing
                     to roll back to, so that is the end of it).
      ANOTHER etag   waits out the hold — unless the installed build is
                     urgent, or the owner pressed the button.
      a build that failed with nothing to go back to is replaced by the
      next one the CDN has, whatever it has left."""
    rej = _rejected(st)
    stuck = st.get("trial_failed") if isinstance(st.get("trial_failed"), dict) else None
    if stuck and stuck.get("etag") != st.get("etag"):
        stuck = None
    if not rej and not stuck:
        return want, why
    days = _installed_days_left()
    gone = not os.path.exists(dest) or days == 0
    urgent = gone or _urgent(dest)
    mine = [r for r in rej if r.get("etag") == new["etag"]]
    if mine:
        if gone:
            return True, ("this build was rejected here, but the installed one "
                          "has nothing left — trying it again")
        if urgent and len(mine) < 2:
            return True, (f"this build was rejected here once, but the installed "
                          f"one expires in {days} days — one more try")
        return False, (f"build {new['etag']} was rejected on this box "
                       f"({_day(mine[-1].get('at') or 0)}: {mine[-1].get('why')}) "
                       "— waiting for a newer one")
    until = hold_until(st)
    if until and time.time() < until:
        if urgent:
            return True, f"{why} — the hold after the rollback does not apply"
        if asked():
            return True, "asked for in the phone app (the hold after the rollback does not apply)"
        if want:
            return False, (f"install held until {_day(until)} after the rollback "
                           f"of {rej[-1].get('version')}")
    if stuck and not want:
        return True, "the installed build failed its trial and there was nothing to go back to"
    return want, why


def _rollback(st, dest, why):
    """Put soloist.prev back. Under the update lock. Returns "rolled-back"
    or "kept" (nothing to go back to — said once, and the trial is over
    either way: a build is rolled back at most once, and the build that
    comes back is not on trial, so a rollback is never rolled back)."""
    trial, prev = st["trial"], (st.get("prev") if isinstance(st.get("prev"), dict) else {})
    prev_bin = dest + ".prev"
    now = time.time()
    entry = {"etag": trial.get("etag"), "version": trial.get("version"),
             "at": now, "why": why}
    nothing = None
    if not os.path.exists(prev_bin):
        nothing = "no previous binary"
    elif prev.get("expires_at") is not None and prev["expires_at"] <= now:
        nothing = f"the previous build {trial.get('prev_version')} has expired"
    elif _version_of(prev_bin) is None:
        nothing = f"the previous binary {trial.get('prev_version')} does not run"
    out = {k: v for k, v in st.items() if k not in ("trial", "prev", "trial_failed")}
    if nothing:
        out["trial_failed"] = entry
        _save(out)
        log(f"nothing to go back to ({nothing}): {trial.get('version')} failed its "
            f"trial ({why}) and stays installed — the next build is fetched as "
            "soon as the CDN has one")
        return "kept"
    # The rejected binary is KEPT, as soloist.rejected (one file, replaced by
    # the next rejection): it is what a report to Spotify needs, and what
    # `soloist.rejected --version` answers on a box nobody can ask later.
    # A hard link first, then ONE rename over the installed name — there is
    # no moment without a binary, whatever the power does.
    aside = dest + ".rejected"
    try:
        if os.path.exists(aside):
            os.remove(aside)
        os.link(dest, aside)
    except OSError:
        pass                                   # no link: the swap matters more
    os.replace(prev_bin, dest)
    for k in ("etag", "version", "length", "crc32c"):
        if prev.get(k) is not None:
            out[k] = prev[k]
        else:
            out.pop(k, None)                   # unknown: never the rejected build's
    out["version"] = out.get("version") or trial.get("prev_version")
    out["rejected"] = (_rejected(st) + [entry])[-REJECTED_KEEP:]
    out["at"] = now
    _save(out)
    log(f"rolled back to {trial.get('prev_version')}: {trial.get('version')} "
        f"failed its trial ({why}) — kept as {os.path.basename(aside)}; "
        f"automatic installs held until {_day(hold_until(out))}")
    return "rolled-back"


def settle_trial(dest=BIN):
    """Carry out the sidecar's verdict on the build on trial: "passed" (the
    trial is over, the build stays), "rolled-back", "kept" (failed, nothing
    to go back to) or None (no trial, no verdict yet, sidecar not there).
    Local files only — no clock gate, no busy gate, no network: a box whose
    new build does not play is not busy, and must not wait for one."""
    st = state()
    trial = st.get("trial") if isinstance(st.get("trial"), dict) else None
    h = _sidecar_health()
    seen = h.get("trial") if isinstance(h.get("trial"), dict) else {}
    if trial is None:
        if seen.get("etag"):
            _notify_trial()          # it still holds a trial that is settled here
        return None
    if not h:
        return None
    if seen.get("etag") != trial.get("etag"):
        _notify_trial()              # it has not read this trial yet
        return None
    verdict = seen.get("verdict")
    if verdict not in ("passed", "failed"):
        return None
    why = "".join(c for c in str(seen.get("why") or "")[:200] if c.isprintable())
    import fcntl
    lock = open(dest + ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)       # a download in flight ends first
        st = state()
        if not isinstance(st.get("trial"), dict) or st["trial"].get("etag") != seen.get("etag"):
            return None                        # settled while this run waited
        if verdict == "passed":
            _save({k: v for k, v in st.items() if k not in ("trial", "prev", "trial_failed")})
            result = "passed"
        else:
            result = _rollback(st, dest, why or "no reason given")
    finally:
        lock.close()
    _notify_trial()
    return result


def _settle_first():
    """main()'s first step. A swap that cannot be made (a full disk, a
    read-only root) must not take the check for a newer build down with
    it: said, and tried again at the next run."""
    try:
        return settle_trial()
    except OSError as e:
        log(f"trial: the verdict could not be carried out ({e.__class__.__name__}: "
            f"{e.strerror or e}) — the next run tries again")
        return None


def update(url=URL, dest=BIN, budget_s=BUDGET_S, force=False):
    """The whole ladder. Returns a dict: {"result": current|updated|deferred|
    skipped|not-yet|staged|failed, ...}. Never raises for the timer's sake;
    errors land in the dict and the state file."""
    if not clock_trusted():
        log("clock not trusted yet (no RTC) — skipping this run")
        return {"result": "skipped", "why": "clock"}
    if not force and asked():
        # AM-163: what the app showed is already on disk — no download,
        # so nothing for the Bluetooth gate below to hold
        r = _install_staged(dest)
        if r is not None:
            return r
    if not force and not _wait_not_busy(dest):
        return {"result": "skipped", "why": "busy"}
    # ONE updater at a time. install.sh enables the timer (which fires at
    # once when the box has been up > OnBootSec) and then runs the forced
    # fetch: two runs shared soloist.download.tmp and soloist.new, and the
    # loser died on ETXTBSY — opening for write the file the other was
    # executing for --version (field, first cutover 2026-11-29).
    import fcntl
    lock = open(dest + ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | (0 if force else fcntl.LOCK_NB))
    except OSError:
        lock.close()
        log("another update run is in flight — skipping this one")
        return {"result": "skipped", "why": "locked"}
    try:
        return _update_locked(url, dest, budget_s, force, state())
    finally:
        lock.close()


def _update_locked(url, dest, budget_s, force, st):
    deadline = time.monotonic() + budget_s
    tmp = dest + ".download.tmp"
    for stale in os.listdir(os.path.dirname(dest) or "."):
        p = os.path.join(os.path.dirname(dest) or ".", stale)
        if stale.startswith(os.path.basename(dest) + ".") and stale.endswith(".tmp") \
                and p != tmp and time.time() - os.path.getmtime(p) > 86400:
            try:
                os.remove(p)
            except OSError:
                pass
    # AM-163: what is on disk, asked once per binary and kept by mtime+size
    # (every save below carries it; the daemon's route reads it from there)
    line = installed_build(dest, st)
    if line:
        try:
            stamp = _stamp(dest, line)
            if st.get("installed") != stamp:
                st = {**st, "installed": stamp}
        except OSError:
            pass
    try:
        new = check(url, st.get("etag"))
    except (OSError, ValueError) as e:
        log(f"check failed: {e!r}")
        _save({**st, "last_error": repr(e), "at": time.time()})
        return {"result": "skipped", "why": "check-failed", "error": repr(e)}
    if new is not None and not force and new.get("etag") \
            and new["etag"] == st.get("etag") and os.path.exists(dest):
        # AM-170: the same ETag IS the same build, whatever the status code
        # says. The Zero, 2026-12-04: 2.0.0.5 installed at 20:56 (etag
        # "ae7e..."), and the 21:12 run logged "new build: etag ae7e..." —
        # the CDN sent the object instead of a 304 (or this file had lost
        # the etag; the line below now names both). Harmless that night
        # (89 days left: skipped), but with staging it is 13 MB a week
        # for the build the box already runs.
        log("the CDN sent the build this box already has, not a 304 — current")
        new = None
    if new is None:
        log(f"current (etag {st.get('etag')})")
        _ask_done()                      # asked for, and there is nothing newer
        _save({**st, "checked_at": time.time()})
        return {"result": "current", "etag": st.get("etag")}
    log(f"new build: etag {new['etag']} {new['length']} bytes crc32c={new['crc32c']}"
        f" (installed: {st.get('etag') or 'unknown'})")
    if not force:
        want, why = ((True, "asked for in the phone app") if asked()
                     else _needs_download(new, st, dest))
        want, why = _rollback_gate(new, st, dest, want, why)    # AM-164
        if not want:
            log(f"skipping the download: {why}")
            staged = _stage(url, dest, new, st, deadline)       # AM-163
            if staged is not None:
                return staged
            _save({**st, "checked_at": time.time(), "available": new})
            return {"result": "not-yet", "why": why, "etag": new["etag"]}
        log(f"downloading: {why}")
    try:
        if not fetch(url, tmp, new, deadline):
            _save({**st, "pending": new, "at": time.time()})
            return {"result": "deferred", "etag": new["etag"]}
        version = install(tmp, dest)
    except (OSError, RuntimeError, subprocess.TimeoutExpired, tarfile.TarError) as e:
        log(f"update failed: {e!r}")
        _save({**st, "last_error": repr(e), "at": time.time()})
        return {"result": "failed", "error": repr(e)}
    for f in (tmp, tmp + ".meta"):
        try:
            os.remove(f)
        except OSError:
            pass
    _drop_staged(dest)                 # AM-163: an install ends what was staged
    _save({**_after_install(st, new, version, dest), "checked_at": time.time()})
    log(f"installed {version}")
    _trial_begin(st, new, version, dest)                        # AM-164
    _ask_done()
    _notify_sidecar()
    return {"result": "updated", "etag": new["etag"], "version": version}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if _settle_first() == "rolled-back":                        # AM-164
        return 0          # this run's work; the hold decides about the next
    r = update(force="--force" in argv)
    return 0 if r["result"] in ("current", "updated", "deferred", "skipped", "not-yet",
                                "staged") else 1


if __name__ == "__main__":
    sys.exit(main())
