"""Storytel client — the ONE place that talks to Storytel's API.

UPSTREAM: storytel-player, tag 1.3.0 (github.com/debba/storytel-player)
  server/storytelApi.ts, server/passwordCrypt.ts
Every function that mirrors one of theirs names it in its first docstring
line. When Storytel breaks something:
    git -C ../storytel-player fetch --tags
    git -C ../storytel-player diff 1.3.0..<new> -- server/storytelApi.ts \
                                                   server/passwordCrypt.ts
Read that diff; each hunk lands in the function below that names it, and
every URL / header / body-quirk it touches lives in the CONSTANTS block
at the top of this file, nowhere else. Bump the tag here. Nothing else
in vibb moves. What upstream does NOT have — seriesInfo, kidsBook,
isLockedContent — is ours, from probing the live API (2026-08-14), and
lives in normalize_shelf() below; expect to diagnose roughly half of
future breaks ourselves.

Credentials (email + password) live in a root-owned 0600 file. The
password is stored RECOVERABLE on purpose: login.action returns a jwt
with no refresh token, so an expired session is re-established by
AES-encrypting the plaintext afresh. Anyone who can read the file is
already root on the box. Without the file everything here degrades to
"not configured" and the rest of the box is untouched — same contract
as vibb/spotify_web.py.

Verified against a live account 2026-08-14:
  - login:   GET www.storytel.com/api/login.action?m=1&uid=<e>&pwd=<AES hex>
  - shelf:   POST api.storytel.net/libraries/bookshelf, body {"items":[]}
             but Content-Type x-www-form-urlencoded (a json CT returns 400)
  - audio:   GET api.storytel.net/assets/v2/consumables/<id>/abook, bearer,
             302 -> a signed fastly CDN mp3. The CDN URL needs NO bearer;
             attaching one would leak an account token to a third party.
             Path is stable per book; only the ?token= is per-request, so
             a resumed download re-mints rather than caches the URL.
  - bookmark:POST api.storytel.net/bookmarks/positional {consumableId,
             position (MILLISECONDS), deviceId}. Our local bookmark is in
             SECONDS — convert at the boundary or post 4ms / 80h positions.
No app impersonation: one honest User-Agent, so a pinned fake version
can never become a scheduled outage.

A box LINKED to a vibb server (AM-184, docs/PLAN-server-phase3.md) holds
no Storytel password: _bearer() asks the server for a short-lived jwt
(POST /api/box/v1/storytel/token, the box's own key as the bearer) and
the box's own storytel.json is deleted after the server's first `ok`.
The link file is read here, stdlib only, so the bare sync subprocess
does it too. The jwt — from a login or from the server — is shared by
every process through the 0600 session file, with its expiry.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

# Self-contained as a bare script, exactly like content.py — the sweep
# runs this as `python3 .../vibb/storytel.py sync ...`, where sys.path[0]
# is the vibb/ dir itself. That means NO `from vibb import <module>`
# anywhere reachable from sync(): it would need the package parent on the
# path AND would let vibb/token.py shadow stdlib `token` (via
# concurrent.futures), which is exactly how a whole series "synced" in
# six seconds and downloaded nothing — the ModuleNotFoundError died into
# _sync_one's discarded stderr (field 2026-08-15). Downloads are inlined
# below; only vibb.paths is imported, with the same fallback content uses.
try:
    from vibb.paths import CACHE_DIR, STATE_DIR
except ImportError:                     # bare subprocess: vibb not importable
    CACHE_DIR = os.environ.get("VIBB_CACHE", "/var/lib/vibb/cache")
    STATE_DIR = os.environ.get("VIBB_STATE", "/var/lib/vibb/state")

# --- CONSTANTS: everything upstream might move lives here --------------------
CREDS_FILE = os.environ.get("VIBB_STORYTEL_CREDS", "/etc/vibb/storytel.json")
LOGIN_URL = "https://www.storytel.com/api/login.action"
API = "https://api.storytel.net"
BOOKSHELF = API + "/libraries/bookshelf"
ASSET = API + "/assets/v2/consumables/{cid}/abook"      # /abook is required
BOOKMARK = API + "/bookmarks/positional"
# A whole series from Storytel's catalog (not upstream's: the explore API
# the Storytel app's series page reads; shape pinned by the v21 Accept).
# Field 2026-12-15: with ?store=<the jwt's store claim> it answers with NO
# Authorization; 10 items a page, nextPageToken until absent.
SERIES_LIST = API + "/explore/lists/series/{sid}"
SERIES_QUERY = (("includeListDetails", "true"), ("includeFormats", "abook"),
                ("kidsMode", "false"), ("orderBy", "seriesOrder"))
SERIES_ACCEPT = "application/vnd.storytel.explore-v21+json"
MAX_SERIES_PAGES = 40
MAX_SERIES_BOOKS = 300
MAX_PAGE_TOKEN = 256
SERIES_BUDGET_S = 120.0   # the whole read, every page
STORE_RE = re.compile(r"^[A-Za-z0-9-]{1,32}$")
CID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")   # it names files on the card
AES_KEY = b"VQZBJ6TD8M9WBUWT"
AES_IV = b"joiwef08u23j341a"
# One honest agent; if Storytel ever gates on it, this is the one line to
# change (never a pinned fake app version — that is a timed outage).
UA = "vibb/1 (+https://codeberg.org/palchrb/vibb)"
JWT_TTL_S = 3600.0        # login.action gives no expiry; re-login on 401 too
TARGET_RE = re.compile(r"^storytel:(series|book):([A-Za-z0-9_-]+)$")

_SESSION_FILE = os.path.join(STATE_DIR, "storytel-session.json")
# AM-184: the vibb server link (the file serverlink writes). The server
# process sets VIBB_SERVER_FILE to "" (srvconfig): it holds the login and
# must never take the linked branch itself.
SERVER_FILE = os.environ.get("VIBB_SERVER_FILE", "/etc/vibb/server.json")
SERVER_TOKEN_PATH = "/api/box/v1/storytel/token"
_SERVER_STATE_FILE = os.path.join(STATE_DIR, "storytel-server.json")
SESSION_MARGIN_S = 60.0   # a held jwt this close to its expiry is not used
SERVER_OFF_WAIT_S = 60.0  # "off": the owner may log in on the server any
#                           moment, so only a short pause between asks
_DEVICE_FILE = os.path.join(STATE_DIR, "storytel-device.json")
_OUTBOX_FILE = os.path.join(STATE_DIR, "storytel-outbox.json")
_OUTBOX_MAX = 200         # keep the newest N books; the queue is a MAP, not
#                           a log, so this only ever bites a huge library


def _log(msg):
    # stderr, because the sweep runs this as a subprocess whose STDOUT is
    # the sync protocol channel (same reason content.py logs to stderr).
    print(f"storytel: {msg}", file=sys.stderr, flush=True)


# --- target parsing (no I/O, safe to call at 1 Hz) --------------------------
def is_storytel(target):
    return isinstance(target, str) and target.startswith("storytel:")


def parse_target(target):
    """('series'|'book', id) or None."""
    m = TARGET_RE.match(target or "")
    return (m.group(1), m.group(2)) if m else None


def series_target(series_id):
    return f"storytel:series:{series_id}"


def book_target(consumable_id):
    return f"storytel:book:{consumable_id}"


def cache_dir(target):
    """CACHE_DIR/storytel-<12 hex> for a target — matches cache_key_for in
    content.py, which is what keeps prune_cache from deleting the books."""
    import hashlib
    return os.path.join(CACHE_DIR,
                        "storytel-" + hashlib.sha1(
                            target.encode()).hexdigest()[:12])


# --- credentials, session, device -------------------------------------------
def credentials():
    """(email, password) or None. Swallows everything — a missing or
    unreadable file just means 'not configured'."""
    try:
        with open(CREDS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        email, pw = d.get("email"), d.get("password")
        return (email, pw) if email and pw else None
    except (OSError, ValueError):
        return None


def configured():
    """Storytel can be used: the box's own login, or (linked) the
    server's."""
    return linked() or credentials() is not None


def _write_private(path, obj):
    """0600 from creation (never chmod after — that leaves a window), then
    atomic rename. Same pattern as token._write."""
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


def forget_downloads():
    """Delete every downloaded book. Storytel's own app does this on
    logout ("nedlastingene vil forsvinne"), and matching that matters:
    an account we no longer hold must not leave a shelf of playable
    audiobooks behind on a box that can no longer justify having them.
    Returns how many files went. Best-effort — never raises."""
    import shutil
    gone = 0
    try:
        names = os.listdir(CACHE_DIR)
    except OSError:
        return 0
    for name in names:
        if not name.startswith("storytel-"):
            continue
        d = os.path.join(CACHE_DIR, name)
        try:
            gone += sum(1 for f in os.listdir(d) if f.endswith(".mp3"))
            shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass
    return gone


def save_credentials(email, password):
    """Store the account, or clear it when email is falsy. Never logged."""
    if not email:
        for p in (CREDS_FILE, _SESSION_FILE, _OUTBOX_FILE, _RAW_SHELF_FILE):
            try:
                os.remove(p)
            except OSError:
                pass
        _jwt["value"] = None
        _cooldown_clear()
        return
    _write_private(CREDS_FILE, {"email": email, "password": password})
    _jwt["value"] = None   # force a fresh login with the new account —
    try:                   # and not the old account's shared session
        os.remove(_SESSION_FILE)
    except OSError:
        pass
    _cooldown_clear()      # a new password deserves an immediate try


def device_id():
    """One stable id per box, generated once. The reference client mints a
    NEW random id on every bookmark write (fastify-common.ts) unless
    DEVICE_ID is set — which would look like hundreds of devices to an
    account with device limits. This is that fix."""
    try:
        with open(_DEVICE_FILE, encoding="utf-8") as f:
            did = json.load(f).get("device_id")
        if did:
            return did
    except (OSError, ValueError):
        pass
    did = str(uuid.uuid4()).upper()
    try:
        _write_private(_DEVICE_FILE, {"device_id": did})
    except OSError:
        pass
    return did


# --- AES for the login password (passwordCrypt.ts encryptPassword) ----------
def _encrypt_password(pw):
    """AES-128-CBC, PKCS#7, hex uppercase. Shelled to openssl: system
    python has no AES, and openssl is already on the box, on macOS and on
    every Pi image. The password goes in over stdin, never the arg list,
    so it never appears in the process table."""
    out = subprocess.run(
        ["openssl", "enc", "-aes-128-cbc", "-K", AES_KEY.hex(),
         "-iv", AES_IV.hex()],
        input=pw.encode(), capture_output=True, check=True).stdout
    return out.hex().upper()


# --- the ONE HTTP seam (tests fake this) ------------------------------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Capture a 302 instead of chasing it: we need the Location, and an
    auto re-issue may or may not strip Authorization across hosts by
    python version — never leave a bearer leak to chance."""

    def redirect_request(self, *a, **k):
        return None


_OPENER_NOREDIR = urllib.request.build_opener(_NoRedirect)


def _request(url, method="GET", headers=None, data=None, timeout=15,
             follow=True):
    """(status, headers, body_bytes) for ANY http response, 3xx/4xx/5xx
    included — the caller reads the status. Raises OSError only on a real
    connection failure. This is the single point the tests monkeypatch."""
    req = urllib.request.Request(url, method=method, data=data,
                                 headers={"User-Agent": UA, **(headers or {})})
    opener = urllib.request.urlopen if follow else _OPENER_NOREDIR.open
    try:
        with opener(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:      # a response WITH a status
        return e.code, dict(e.headers), e.read()
    # URLError / socket timeout fall through as OSError — "unreachable"


# --- auth (login, getApiBearer) ---------------------------------------------
# The jwt this process holds: value + WALL-CLOCK expiry (epoch), because
# the same pair is shared with the other processes through _SESSION_FILE.
_jwt = {"value": None, "exp": 0.0}
# A REFUSED login (wrong/stale password) parks a cooldown on disk so the
# box does not hammer Storytel's login with a bad password from every
# sweep, bookmark flush and PWA open — hundreds of failures a day is the
# exact pattern that gets an account locked. On disk, not in-process:
# every sync subprocess starts fresh and would otherwise not know.
# Cleared by save_credentials (a new password deserves a fresh try).
_LOGIN_COOLDOWN_S = 3600.0
_COOLDOWN_FILE = os.path.join(STATE_DIR, "storytel-login-refused.json")


def cooldown_left():
    """Seconds left of the refused-login cooldown, 0 when none."""
    try:
        with open(_COOLDOWN_FILE, encoding="utf-8") as f:
            at = float(json.load(f).get("at", 0))
    except (OSError, ValueError, AttributeError, TypeError):
        return 0.0
    age = time.time() - at
    return _LOGIN_COOLDOWN_S - age if 0 < age < _LOGIN_COOLDOWN_S else 0.0


def _cooldown_active():
    return cooldown_left() > 0


def _cooldown_set():
    try:
        _write_private(_COOLDOWN_FILE, {"at": time.time()})
    except OSError:
        pass


def _cooldown_clear():
    try:
        os.remove(_COOLDOWN_FILE)
    except OSError:
        pass


# --- the shared session (AM-184: written AND read back) ----------------------
def _session_load():
    """(jwt, exp epoch) from the session file, or None. A file from before
    AM-184 has only `at`: its expiry is at + JWT_TTL_S."""
    try:
        with open(_SESSION_FILE, encoding="utf-8") as f:
            d = json.load(f)
        jwt = d.get("jwt")
        exp = d.get("exp")
        if exp is None:
            exp = float(d.get("at") or 0) + JWT_TTL_S
        if isinstance(jwt, str) and jwt:
            return jwt, float(exp)
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return None


def _session_save(jwt, exp, src):
    _jwt["value"], _jwt["exp"] = jwt, exp
    try:
        _write_private(_SESSION_FILE, {"jwt": jwt, "at": time.time(),
                                       "exp": exp, "src": src})
    except OSError:
        pass


def _session_drop(jwt):
    """Storytel refused this jwt (a 401): no process may use it again."""
    if _jwt["value"] == jwt:
        _jwt["value"], _jwt["exp"] = None, 0.0
    s = _session_load()
    if s and s[0] == jwt:
        try:
            os.remove(_SESSION_FILE)
        except OSError:
            pass


def _held(min_left=SESSION_MARGIN_S):
    """The jwt this box already holds with at least min_left seconds to
    go — this process's first, then the session file the daemon and the
    sync subprocesses share — or None. No network."""
    now = time.time()
    if _jwt["value"] and _jwt["exp"] - now > min_left:
        return _jwt["value"]
    s = _session_load()
    if s and s[1] - now > min_left:
        _jwt["value"], _jwt["exp"] = s
        return s[0]
    return None


def _fingerprint(jwt):
    import hashlib
    return hashlib.sha256(jwt.encode()).hexdigest()[:16]


def login():
    """login.action -> a fresh jwt. Raises OSError when unreachable,
    RuntimeError when unconfigured, refused, or inside the refused-login
    cooldown."""
    creds = credentials()
    if not creds:
        raise RuntimeError("storytel: not configured")
    if _cooldown_active():
        raise RuntimeError("storytel: login recently refused — waiting "
                           "before retrying (update the password in the "
                           "PWA to retry now)")
    email, pw = creds
    q = urllib.parse.urlencode({"m": 1, "uid": email,
                                "pwd": _encrypt_password(pw)})
    status, _h, body = _request(f"{LOGIN_URL}?{q}", timeout=20)
    if status != 200:
        _cooldown_set()      # a refusal, not an outage: back off
        raise RuntimeError(f"storytel: login refused ({status})")
    jwt = ((json.loads(body or b"{}").get("accountInfo") or {}).get("jwt"))
    if not jwt:
        raise RuntimeError("storytel: login returned no jwt")
    _session_save(jwt, time.time() + JWT_TTL_S, "login")
    return jwt


# --- the vibb server's token (AM-184) ----------------------------------------
class ServerUnreachable(OSError):
    """The vibb server (or Storytel behind it) could not be asked."""

    def __init__(self, reason="server-unreachable"):
        super().__init__(f"storytel: {reason}")
        self.reason = reason


class ServerRefused(RuntimeError):
    """The vibb server answered without a token: off (no login there),
    refused (its login cooldown), busy (the hourly limit), unlinked."""

    def __init__(self, reason, retry_after_s=0):
        super().__init__(f"storytel: {reason}")
        self.reason = reason
        self.retry_after_s = retry_after_s


def _link():
    """{url, box_id, key} from the link file, or None: not linked, or this
    is the server process (SERVER_FILE ""). Never logged."""
    if not SERVER_FILE:
        return None
    try:
        with open(SERVER_FILE, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    if isinstance(d, dict) and all(isinstance(d.get(k), str) and d[k]
                                   for k in ("url", "box_id", "key")):
        return d
    return None


def linked():
    """The box is linked to a vibb server: Storytel tokens come from it."""
    return _link() is not None


def _server_state():
    try:
        with open(_SERVER_STATE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _server_note(state, until=0.0):
    try:
        _write_private(_SERVER_STATE_FILE, {"state": state, "at": time.time(),
                                            "until": until})
    except OSError:
        pass


def server_status():
    """{"state", "at"} of the server's last token answer (ok | off |
    refused | busy | unreachable | unlinked; None before the first ask),
    for the box's own status. No secrets."""
    d = _server_state()
    return {"state": d.get("state"), "at": d.get("at")}


def _drop_local_credentials():
    """The server answered ok: the box's own password goes (owner
    decision, phase 3). One line in the log, never the content."""
    if not os.path.exists(CREDS_FILE):
        return
    try:
        os.remove(CREDS_FILE)
        _cooldown_clear()
        _log("the box's own Storytel login is removed — the vibb server "
             "holds it now")
    except OSError as e:
        _log(f"could not remove the box's own Storytel login "
             f"({type(e).__name__})")


def _server_token(timeout=15, stale=None):
    """POST storytel/token on the vibb server -> a jwt, written to the
    shared session. Raises ServerUnreachable / ServerRefused. A refusal
    with a retry_after_s is honoured by every process (the state file):
    no ask before it is over."""
    link = _link()
    if link is None:
        raise ServerRefused("server-unlinked")
    now = time.time()
    st = _server_state()
    until = float(st.get("until") or 0)
    if until > now and not stale:
        raise ServerRefused(f"server-{st.get('state') or 'busy'}",
                            int(until - now) + 1)
    url = link["url"].rstrip("/") + SERVER_TOKEN_PATH
    body = json.dumps({"stale": _fingerprint(stale)} if stale else {})
    try:
        status, _h, raw = _request(
            url, method="POST", data=body.encode(), follow=False,
            timeout=min(float(timeout), 15.0),
            headers={"Authorization": f"Bearer {link['box_id']}.{link['key']}",
                     "Content-Type": "application/json",
                     "Accept": "application/json"})
    except OSError:
        _server_note("unreachable")
        raise ServerUnreachable() from None
    try:
        d = json.loads(raw or b"{}")
        d = d if isinstance(d, dict) else {}
    except ValueError:
        d = {}
    state = d.get("status")
    if status == 200 and state == "ok":
        jwt, left = d.get("jwt"), d.get("expires_in_s")
        if isinstance(jwt, str) and jwt and isinstance(left, (int, float)) \
                and left > 0:
            _session_save(jwt, time.time() + min(float(left), JWT_TTL_S),
                          "server")
            _server_note("ok")
            _drop_local_credentials()
            return jwt
    if status == 401:
        _server_note("unlinked")
        raise ServerRefused("server-unlinked")
    if state in ("off", "refused", "busy"):
        try:
            wait = max(0, int(d.get("retry_after_s") or 0))
        except (TypeError, ValueError):
            wait = 0
        if state == "off":
            wait = wait or SERVER_OFF_WAIT_S
        _server_note(state, time.time() + wait if wait else 0.0)
        raise ServerRefused(f"server-{state}", wait)
    # "unreachable" (Storytel did not answer the server), a 5xx from the
    # proxy, an answer this box cannot read: all "try again later"
    _server_note("unreachable")
    raise ServerUnreachable()


def _bearer(force=False, timeout=15, stale=None):
    """A valid jwt: the one held (this process or the shared session
    file), else a fresh one — from the vibb server when the box is linked,
    else a login. force (a 401 on `stale`) skips the held one. A linked
    box never logs in itself."""
    if force and stale:
        _session_drop(stale)
    if not force:
        jwt = _held()
        if jwt:
            return jwt
    if linked():
        return _server_token(timeout, stale=stale if force else None)
    return login()


def reason_of(exc):
    """A short reason code for a failed token: server-<state> when it came
    from the vibb server, else unreachable | refused."""
    r = getattr(exc, "reason", None)
    if r:
        return r
    return "unreachable" if isinstance(exc, OSError) else "refused"


def ensure_token(min_left_s=900.0, timeout=15):
    """Proactive (AM-184): make sure a jwt with min_left_s to go is held
    — at the start of a sweep pass with Storytel books (one ask, reused
    by the pass's subprocesses through the session file), and when a
    Storytel book starts on Sonos (so its short budget is not spent on
    two hops). None when one is held (a fresh one, or — the server
    unreachable — one still valid), else the reason code."""
    if _held(min_left_s):
        return None
    try:
        if linked():
            _server_token(timeout)
        else:
            login()
        return None
    except (OSError, RuntimeError, ValueError) as e:
        if _held():
            return None        # still valid: good enough for now
        return reason_of(e)


def held_token(min_left_s=600.0, stale=None):
    """The login holder's side (the vibb server's token route): (jwt,
    seconds left) of its own login, logging in again when the held jwt has
    less than min_left_s to go, or is the one a box saw refused (`stale`
    = its sha256[:16]). Raises like login(). Never on a linked box."""
    if linked():
        raise RuntimeError("storytel: a linked box hands out no tokens")
    jwt = _held(min_left_s)
    if jwt and stale and _fingerprint(jwt) == stale:
        _session_drop(jwt)
        jwt = None
    if not jwt:
        jwt = login()
    return jwt, _jwt["exp"] - time.time()


def _api(path_or_url, method="GET", headers=None, data=None, timeout=15,
         follow=True):
    """An authenticated call with ONE automatic re-login on a 401. Returns
    (status, headers, body). Raises like _request/login."""
    url = path_or_url if path_or_url.startswith("http") else API + path_or_url
    used = None
    for attempt in (0, 1):
        used = _bearer(force=bool(attempt), timeout=timeout, stale=used)
        h = {"Authorization": "Bearer " + used,
             "Accept": "*/*", **(headers or {})}
        status, rh, body = _request(url, method, h, data, timeout, follow)
        if status != 401 or attempt:
            return status, rh, body
    return status, rh, body

# --- reads: RAISE (the "do the thing" contract) -----------------------------
def bookshelf():
    """getBookshelf (fetch only). The raw shelf. Raises when unreachable or
    refused. NOTE the content-type quirk: a JSON body under a FORM
    content-type. A json content-type returns 400 — field-verified, not a
    typo."""
    status, _h, body = _api(
        BOOKSHELF, method="POST", data=b'{"items":[]}',
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    if status != 200:
        raise OSError(f"storytel: bookshelf {status}")
    return json.loads(body or b"{}")


_RAW_SHELF_FILE = os.path.join(STATE_DIR, "storytel-shelf-raw.json")
RAW_SHELF_TTL_S = 300.0


def bookshelf_cached(ttl=RAW_SHELF_TTL_S):
    """The shelf, via a short-lived disk cache shared across processes.

    The sweep runs one sync SUBPROCESS per storytel entry (the per-entry
    model it inherits from podcasts, where every feed is a different
    URL) — but the shelf is the same account-wide document for all of
    them, so two series meant two identical logins + fetches seconds
    apart. The first sync in a sweep fetches and writes; the rest read
    the file and touch the network not at all. Five minutes of staleness
    is irrelevant against a six-hour sweep cadence. A fetch failure
    falls back to the cached copy whatever its age — a stale listing
    beats a dead sweep."""
    try:
        st = os.stat(_RAW_SHELF_FILE)
        if time.time() - st.st_mtime < ttl:
            with open(_RAW_SHELF_FILE, encoding="utf-8") as f:
                return json.load(f)
    except (OSError, ValueError):
        pass
    try:
        raw = bookshelf()
    except (OSError, RuntimeError) as fetch_err:
        try:                          # offline/refused: stale beats dead
            with open(_RAW_SHELF_FILE, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            raise fetch_err           # no cache either — report the fetch
    try:
        _write_private(_RAW_SHELF_FILE, raw)
    except OSError:
        pass
    return raw


def asset_url(consumable_id, timeout=15):
    """getAudioStreamUrl. The signed CDN mp3 for one book, from the 302
    Location — NOT followed, so the bearer never rides to the CDN.

    Raises OSError on a locked/geo/absent title (no redirect) or when
    unreachable, and RuntimeError from login() when unconfigured or
    refused. `timeout` matters on the sonos play path, which mints this
    inline before a SOAP call: the default would let a login retry stack
    up to ~70s while the renderer card goes 'unreachable' at 15s."""
    status, headers, _b = _api(ASSET.format(cid=consumable_id), follow=False,
                               timeout=timeout)
    loc = headers.get("Location") or headers.get("location")
    if not loc:
        raise OSError(f"storytel: no audio url for {consumable_id} ({status})")
    return loc


# --- grouping: OURS, upstream has none of this ------------------------------
def _cover(model, fmt):
    c = (fmt.get("cover") or {}).get("url")
    return c or (model.get("cover") or {}).get("url")


def normalize_shelf(raw):
    """Raw bookshelf -> series, each with its books in reading order.

    Pure, no I/O. Groups audiobooks by seriesInfo.id (a standalone book is
    its own one-book 'series' with series_id None). Carries kidsBook and
    the locked/geo flags as DATA — the picker decides what to filter, the
    downloader decides what to skip; neither is dropped silently here."""
    groups = {}     # series_id -> dict; None-keyed handled per-book
    order = []       # preserve first-seen order of series
    for item in (raw.get("items") or {}).values():
        model = item.get("model") or item
        book = None
        for fmt in model.get("formats") or []:
            if fmt.get("type") == "abook":
                book = fmt
                break
        if not book:
            continue                      # ebook-only shelf entry
        si = model.get("seriesInfo") or {}
        sid = si.get("id")
        entry = {
            # THE AUDIO KEY IS model.id, NOT the abook format's id. The
            # reference client maps consumableId = String(model.id) and
            # feeds that to the asset endpoint; the format id is a
            # separate id-space that, for a multi-edition title like
            # Harry Potter, resolves to a COMPLETELY DIFFERENT book — a
            # kid's HP tile played a Swedish adult book (field
            # 2026-08-15). They happen to coincide for single-edition
            # books like Kokosbananas, which is why it looked fine there.
            "consumable_id": str(model.get("id")),
            "title": model.get("title"),
            "order": si.get("orderInSeries") or 0,
            "duration_ms": book.get("durationInMilliseconds") or 0,
            "cover": _cover(model, book),
            "kids": bool(model.get("kidsBook")),
            "locked": bool(book.get("isLockedContent")),
            "geo": bool(book.get("isGeoRestricted")),
        }
        key = ("series", sid) if sid else ("book", entry["consumable_id"])
        if key not in groups:
            groups[key] = {
                "kind": key[0],
                "series_id": sid,
                "target": (series_target(sid) if sid
                           else book_target(entry["consumable_id"])),
                "name": si.get("name") or model.get("title"),
                "kids": entry["kids"],
                "cover": entry["cover"],
                "books": [],
            }
            order.append(key)
        groups[key]["books"].append(entry)
    out = [groups[k] for k in order]
    for g in out:
        g["books"].sort(key=lambda b: (b["order"], b["title"] or ""))
        g["kids"] = any(b["kids"] for b in g["books"])
    return out


# --- a whole series from the catalog: OURS too (owner 2026-12-15) -----------
def _store_claim(jwt):
    """The `store` claim of a Storytel jwt ("STHP-NO"), or None. Only the
    payload is decoded, nothing is verified: the claim only says which
    catalog to read. Neither the jwt nor the claim is ever logged."""
    import base64
    try:
        part = jwt.split(".")[1]
        part += "=" * (-len(part) % 4)
        claims = json.loads(base64.urlsafe_b64decode(part.encode()))
    except (AttributeError, IndexError, ValueError, TypeError):
        return None
    store = claims.get("store") if isinstance(claims, dict) else None
    return store if isinstance(store, str) and STORE_RE.match(store) else None


def _duration_ms(d):
    """The catalog's {hours, minutes, seconds} -> ms (the shelf carries
    durationInMilliseconds; without this the progress bar's 96-98 % bug
    from shelf_durations would be back)."""
    if not isinstance(d, dict):
        return 0
    try:
        return int((float(d.get("hours") or 0) * 3600
                    + float(d.get("minutes") or 0) * 60
                    + float(d.get("seconds") or 0)) * 1000)
    except (TypeError, ValueError):
        return 0


def _in_subscription(fmt):
    """A released abook format a subscription may play. availabilityInfo
    absent: nothing more is known, the book stays (the server is the
    authority at download time); present: it needs a released
    subscription row (a purchase-only or not-yet-released book is out)."""
    if fmt.get("isReleased") is False:
        return False
    avail = fmt.get("availabilityInfo")
    if avail is None:
        return True
    return isinstance(avail, list) and any(
        isinstance(a, dict) and a.get("type") == "subscription"
        and a.get("isReleased") is not False for a in avail)


def normalize_series_page(raw):
    """One page of the catalog's series list -> (books, facts). Pure.

    books: the same dicts as normalize_shelf's, for the items with a
    released abook in the subscription. THE KEY IS THE ITEM's OWN `id`
    (the consumable id, what asset_url takes) — never the abook format's
    id or bookId, which differ for many books (field 2026-12-15).
    facts: {"name", "cover", "total", "items", "next"} of the page."""
    if not isinstance(raw, dict):
        raise ValueError("storytel: series page is not an object")
    items = raw.get("items")
    if not isinstance(items, list):
        raise ValueError("storytel: series page has no items")
    books = []
    for item in items:
        if not isinstance(item, dict):
            continue
        fmt = next((f for f in item.get("formats") or []
                    if isinstance(f, dict) and f.get("type") == "abook"), None)
        if not fmt or not _in_subscription(fmt):
            continue                      # ebook-only, unreleased, purchase
        cid = str(item.get("id") or "")
        if not CID_RE.match(cid):
            continue
        si = item.get("seriesInfo") or {}
        books.append({
            "consumable_id": cid,
            "title": item.get("title"),
            "order": si.get("orderInSeries") or 0,
            "duration_ms": _duration_ms(item.get("duration")),
            "cover": _cover(item, fmt),
            "kids": bool(item.get("kidsBook")),
            "locked": bool(fmt.get("isLockedContent")),
            "geo": bool(fmt.get("isGeoRestricted")),
        })
    meta = raw.get("listMetadata") or {}
    total = raw.get("totalCount")
    return books, {
        "name": raw.get("title"),
        "cover": ((meta.get("imageUrl") or {}).get("url")
                  if isinstance(meta, dict) else None),
        "total": total if isinstance(total, int) and total >= 0 else None,
        "items": len(items),
        "next": raw.get("nextPageToken"),
    }


def series_list(series_id, timeout=15):
    """Every listable book of a series from the catalog, all pages ->
    {"name", "cover", "books"} with books in reading order (as the shelf).

    RAISES (OSError / RuntimeError / ValueError) on anything less than a
    whole read — a failed page, a repeated or odd page token, the time
    budget, fewer items than the list's totalCount, nothing listable —
    so the caller keeps the last good listing: a partial list must never
    prune anything. Capped at MAX_SERIES_PAGES / MAX_SERIES_BOOKS (a cap
    is a whole read of what it keeps, logged).

    With the jwt's store claim the pages go WITHOUT Authorization (field-
    verified 2026-12-15). Without one the bearer goes instead, with one
    fresh token on a 401 (_api) — that path is UNVERIFIED in the field.
    A linked box's jwt comes from the vibb server (_bearer)."""
    if not CID_RE.match(str(series_id)):
        raise ValueError("storytel: bad series id")
    store = _store_claim(_bearer(timeout=timeout))
    end = time.monotonic() + SERIES_BUDGET_S
    base = SERIES_LIST.format(sid=series_id)
    books, seen, tokens = [], set(), set()
    name = cover = total = None
    raw_items, capped, token = 0, False, None
    for page in range(MAX_SERIES_PAGES):
        left = end - time.monotonic()
        if left <= 0:
            raise OSError(f"storytel: series {series_id} took too long")
        q = list(SERIES_QUERY)
        if store:
            q.append(("store", store))
        if token:
            q.append(("nextPageToken", token))
        url = base + "?" + urllib.parse.urlencode(q)
        hdrs = {"Accept": SERIES_ACCEPT}
        t = min(float(timeout), left)
        if store:
            status, _h, body = _request(url, headers=hdrs, timeout=t)
        else:
            status, _h, body = _api(url, headers=hdrs, timeout=t)
        if status != 200:
            raise OSError(f"storytel: series {series_id} page {page + 1}: "
                          f"{status}")
        got, facts = normalize_series_page(json.loads(body or b"{}"))
        if page == 0:
            name, cover, total = facts["name"], facts["cover"], facts["total"]
        raw_items += facts["items"]
        for b in got:
            if b["consumable_id"] not in seen:   # first sighting wins
                seen.add(b["consumable_id"])
                books.append(b)
        if len(books) >= MAX_SERIES_BOOKS:
            capped = True
            break
        nxt = facts["next"]
        if nxt is None or nxt == "":
            break
        if not isinstance(nxt, (str, int)) or len(str(nxt)) > MAX_PAGE_TOKEN:
            raise ValueError(f"storytel: series {series_id}: odd page token")
        nxt = str(nxt)
        if nxt in tokens:
            raise ValueError(f"storytel: series {series_id}: page token "
                             "repeated")
        tokens.add(nxt)
        token = nxt
    else:
        capped = True                     # pages left unread
    if capped:
        _log(f"series {series_id}: capped at {len(books[:MAX_SERIES_BOOKS])} "
             f"book(s) ({MAX_SERIES_PAGES} pages / {MAX_SERIES_BOOKS} books)")
    elif total is not None and raw_items < total:
        raise ValueError(f"storytel: series {series_id}: {raw_items} of "
                         f"{total} items read")
    if not books:
        raise ValueError(f"storytel: series {series_id}: nothing listable")
    books = books[:MAX_SERIES_BOOKS]
    books.sort(key=lambda b: (b["order"], b["title"] or ""))
    return {"name": name, "cover": cover, "books": books}


# --- on-disk layout: storytel owns its own cache format ---------------------
# CACHE_DIR/storytel-<hash>/ holds, for one target:
#   shelf.json                 the book list (title/order/duration), written
#                              at sync time so expand needs no network
#   <consumableId>.mp3         a downloaded book (absent until downloaded)
#   <consumableId>.jpg         per-book cover;  cover.jpg = the series face
_SHELF_JSON = "shelf.json"


def write_shelf(target, name, books, source=None):
    """Persist the book list for a target so expand_entries reads it with
    NO network — the same discipline as the RSS feed.json cache. `books`
    is the normalize_shelf 'books' list. source "series": the list came
    from the catalog's whole series (absent for the bookshelf, so a shelf
    listing is written exactly as before). Best-effort."""
    d = cache_dir(target)
    doc = {"target": target, "name": name, "books": books}
    if source:
        doc["source"] = source
    try:
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, _SHELF_JSON + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f)
        os.replace(tmp, os.path.join(d, _SHELF_JSON))
    except OSError as e:
        _log(f"write_shelf {target}: {e}")


def read_shelf(target):
    """The persisted book list, or None. Local read, never raises."""
    try:
        with open(os.path.join(cache_dir(target), _SHELF_JSON),
                  encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def shelf_durations(target):
    """{consumableId: seconds} from the persisted shelf — STORYTEL'S OWN
    duration for each book, not our measurement of the downloaded file.

    It matters for one thing: the percentage the app shows is computed
    against this number, so a completion reported with mpv's duration
    lands a hair short and the book sits at 96-98% forever. Local read,
    never raises, {} when unknown."""
    shelf = read_shelf(target) or {}
    out = {}
    for b in shelf.get("books") or []:
        ms = b.get("duration_ms") or 0
        if ms:
            out[str(b.get("consumable_id"))] = ms / 1000.0
    return out


def book_path(target, consumable_id):
    return os.path.join(cache_dir(target), f"{consumable_id}.mp3")


def local_cover(target):
    """The series' cover file if downloaded, else None. Local only — for
    collection_image, which must never touch the network."""
    p = os.path.join(cache_dir(target), "cover.jpg")
    return p if os.path.exists(p) else None


def entries_for(target, remote=False):
    """target -> [{'url','title','id','image'}] in reading order.

    Locally (remote=False) this is DOWNLOAD-ONLY: a book without its mp3
    on disk is OMITTED, because a signed CDN url expires and cannot be
    cached in a catalog. Reads shelf.json and the local files — ZERO
    network, so it is safe on the playback path (STALE_OK) and offline,
    exactly like a cached feed.

    remote=True (a sonos renderer) returns EVERY book instead: the
    speaker fetches from the CDN, so a book need not be downloaded at all
    to play in another room. `url` stays the LOCAL PATH either way — it
    is the bookmark and reconcile key, and inventing an http placeholder
    would leak a short-lived signed token into the state file. The real
    uri is minted at the last moment in the daemon's _sonos_body.
    `art_url` rides along because Sonos cannot fetch a local cover."""
    shelf = read_shelf(target)
    if not shelf:
        return []
    d = cache_dir(target)
    rows = []
    for b in shelf.get("books") or []:
        cid = b.get("consumable_id")
        if not cid:
            continue
        mp3 = os.path.join(d, f"{cid}.mp3")
        if not remote and not os.path.exists(mp3):
            continue                       # not downloaded yet -> omit
        jpg = os.path.join(d, f"{cid}.jpg")
        cover = jpg if os.path.exists(jpg) else local_cover(target)
        rows.append({"url": mp3, "title": b.get("title"), "id": str(cid),
                     "image": cover, "art_url": b.get("cover"),
                     # the shelf knows the length; the speaker would
                     # otherwise have to derive it from a signed url
                     "dur_s": (b.get("duration_ms") or 0) / 1000.0 or None})
    return rows


def newest_book_id(target):
    """The last book (highest orderInSeries) in the persisted shelf, for
    the 'new content' badge. Local read, or None."""
    shelf = read_shelf(target)
    books = (shelf or {}).get("books") or []
    return str(books[-1].get("consumable_id")) if books else None


def downloaded_count(target):
    """How many of a target's books are actually on disk (mp3 present).
    Local read — for the picker, so 'on the box' means downloaded, not
    merely added to the library."""
    d = cache_dir(target)
    try:
        return sum(1 for f in os.listdir(d) if f.endswith(".mp3"))
    except OSError:
        return 0


# --- a whole series' download window: from where the child is --------------
def _bookmark(target):
    """The entry's playback bookmark (bookmarks.py's file), or {}. Read
    here, stdlib only, because sync runs as a bare subprocess; the file is
    STATE_DIR/<state_key>.json and a Storytel target's state_key is the
    sha1 rule of libdoc.state_key — the same 12 hex as cache_dir."""
    import hashlib
    key = hashlib.sha1(target.encode()).hexdigest()[:12]
    try:
        with open(os.path.join(STATE_DIR, f"{key}.json"),
                  encoding="utf-8") as f:
            st = json.load(f)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def _book_of(ids, eid, url):
    """The index in `ids` of a bookmark record (its id, else its file's
    name), or None."""
    if eid is not None and str(eid) in ids:
        return ids.index(str(eid))
    if isinstance(url, str) and url.endswith(".mp3"):
        stem = os.path.basename(url)[:-4]
        if stem in ids:
            return ids.index(stem)
    return None


def bookmark_index(target, ids):
    """Where the child is in a series listed as `ids` (reading order).

    The top-level bookmark is the book playing or last played (the player
    rolls it onto the next book when one ends). When a queue ran out, the
    player drops it and keeps only the `done` records — then the book
    after the latest finished one. 0 when nothing is known."""
    st = _bookmark(target)
    i = _book_of(ids, st.get("id"), st.get("url"))
    if i is not None:
        return i
    eps = st.get("episodes")
    best = None
    if isinstance(eps, dict):
        for k, rec in eps.items():
            if not isinstance(rec, dict):
                continue
            j = _book_of(ids, k, rec.get("url"))
            if j is None:
                continue
            at = rec.get("updated") or 0
            if best is None or at > best[0]:
                best = (at, j + 1 if rec.get("done") else j)
    if best is None or not ids:
        return 0
    return min(best[1], len(ids) - 1)   # never past the series' end


def series_window(target, ids, count):
    """The ids a whole-series entry downloads: all (count < 0), else
    `count` books from where the child is onward, in reading order — a
    child at book 10 of 22 with 3 gets 10-12, not 1-3. The first `count`
    when there is no bookmark."""
    if count < 0:
        return list(ids)
    start = bookmark_index(target, ids)
    return list(ids[start:start + max(count, 0)])


def _drop_unlisted(target, books):
    """Delete the downloaded books (mp3, its .part, its jpg) that are not
    in `books` — when an entry goes back from the whole series to the
    hearted books (owner 2026-12-15). The series face and every bookmark
    stay. Returns how many books went."""
    keep = {str(b.get("consumable_id")) for b in books}
    d = cache_dir(target)
    gone = set()
    try:
        names = os.listdir(d)
    except OSError:
        return 0
    for f in names:
        for ext in (".mp3.part", ".mp3", ".jpg"):
            if f.endswith(ext):
                stem = f[:-len(ext)]
                break
        else:
            continue
        if f == "cover.jpg" or stem in keep:
            continue
        try:
            os.remove(os.path.join(d, f))
            if ext != ".jpg":
                gone.add(stem)
        except OSError:
            pass
    if gone:
        _log(f"{target}: removed {len(gone)} book(s) that are not hearted")
    return len(gone)


# --- the sync-out outbox: a MAP keyed per book, never a log -----------------
def _outbox_load():
    try:
        with open(_OUTBOX_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _outbox_save(box):
    if len(box) > _OUTBOX_MAX:            # keep the newest N by update time
        newest = sorted(box.items(), key=lambda kv: kv[1].get("at", 0.0),
                        reverse=True)[:_OUTBOX_MAX]
        box = dict(newest)
    try:
        _write_private(_OUTBOX_FILE, box)
    except OSError:
        pass


def outbox_note(consumable_id, position_s):
    """Queue a position to mirror out. Last-value-wins per book — a child
    re-hearing one book for a month adds ONE entry, overwritten, never a
    stream of ticks. The local bookmark is already the source of truth;
    this only ever leaves the box when online."""
    box = _outbox_load()
    box[str(consumable_id)] = {"pos_ms": int(position_s * 1000),
                               "at": time.time()}
    _outbox_save(box)


def outbox_pending():
    """How many books are waiting to sync (for GET /storytel/status)."""
    return len(_outbox_load())


def push_bookmark(consumable_id, position_s):
    """updateBookmarkPositional. Fire-and-forget: returns True on a 2xx,
    False on anything else, and NEVER raises — a permanently-failing
    account must be invisible to the listener.

    The body must carry the FULL shape the app sends, not just the
    position: the server accepts a bare {consumableId, position} with a
    200 but does not record a bookmark the app will read — the fields
    that make it stick are `action` and `type: abook` (field 2026-08-15:
    a few hours of listening never appeared in the iOS app). Position is
    MILLISECONDS; our local bookmark is in seconds.

    `player_playback_paused` is what the OFFICIAL Android app sends,
    captured 2026-08-17. We had `player_paused`, inherited from the
    reference client — a value that appears nowhere in the app's own
    vocabulary. The whole captured enum is just two events, both
    position-recording: `audiobook_changed_or_cold_start` when a book is
    opened or switched, and this one when playback pauses. There is no
    periodic "still playing" report and no explicit "finished" event.

    Why this may matter beyond tidiness: a bookmark written with an
    action the server does not recognise still STORES (our positions do
    show up in the app), but plausibly never counts as listening — which
    would explain why hours consumed never moved for playback from the
    box. Unverified; the test is to play an episode out and watch
    `timeUsedSeconds` in subscriptions/limited-time/info."""
    try:
        body = json.dumps({
            "deviceId": device_id(),
            "action": "player_playback_paused",
            "secondsSinceCreated": 0,
            "position": int(position_s * 1000),
            "type": "abook",
            "kidsMode": False,
            "consumableId": str(consumable_id),
        }).encode()
        status, _h, _b = _api(BOOKMARK, method="POST", data=body,
                              headers={"Content-Type": "application/json"})
        return 200 <= status < 300
    except (OSError, RuntimeError, ValueError):
        return False


def outbox_flush():
    """Drain the queue: one POST per pending book, drop those that succeed,
    leave the rest for next time. Best-effort start to finish — swallows
    everything, returns the number still pending. Runs off the play path,
    so a dead account never touches a listening child."""
    box = _outbox_load()
    if not box:
        return 0
    try:
        # one token for the whole queue, asked once: without it every
        # pending book paid its own failed ask (a server or Storytel
        # that is down) — the queue simply waits for the next flush
        _bearer()
    except (OSError, RuntimeError, ValueError):
        return len(box)
    remaining = {}
    for cid, rec in box.items():
        pos_s = (rec.get("pos_ms") or 0) / 1000.0
        if not push_bookmark(cid, pos_s):
            remaining[cid] = rec
    if len(remaining) != len(box):
        _outbox_save(remaining)
    return len(remaining)


# --- downloads: runs as a nice-19 subprocess off the sweeper ----------------
DISK_FLOOR = int(os.environ.get("VIBB_STORYTEL_FLOOR", str(1_500_000_000)))


def _free_bytes(path):
    try:
        import shutil
        return shutil.disk_usage(path).free
    except OSError:
        return 1 << 62      # unknown -> don't block on a phantom full disk


def _download(url, dest, timeout=120, resume=False):
    """Stream url -> dest via a .part temp then atomic rename. Inlined
    rather than borrowed from content.py so this module stays a
    self-contained bare script (see the import note at the top).

    resume continues an existing .part with a Range request; the caller
    re-mints the single-use signed url first, and a server that ignores
    the Range (answers 200) restarts cleanly instead of corrupting."""
    tmp = dest + ".part"
    have = os.path.getsize(tmp) if resume and os.path.exists(tmp) else 0
    req = urllib.request.Request(
        url, headers={"Range": f"bytes={have}-"} if have else {})
    name = os.path.basename(dest)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        code = getattr(r, "status", 200)
        clen = r.headers.get("Content-Length")
        total = (have + int(clen)) if (have and code == 206 and clen) \
            else (int(clen) if clen else None)
        _log(f"{name}: HTTP {code}"
             + (f", resume from {have // 1_000_000}MB" if have else "")
             + (f", {int(total) // 1_000_000}MB total" if total else ""))
        append = have and code == 206
        got = have
        last = have
        with open(tmp, "ab" if append else "wb") as f:
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                if got - last >= 20_000_000:   # a heartbeat every ~20MB so a
                    last = got                 # long book shows live progress
                    _log(f"{name}: {got // 1_000_000}MB"
                         + (f"/{int(total) // 1_000_000}" if total else ""))
    os.replace(tmp, dest)


def sync(target, count, mode="shelf"):
    """Download a target's books. `count` books in reading order, or all
    when count < 0. Writes shelf.json (the FULL listing, so the picker
    shows every book) but downloads only the requested prefix.

    mode "series" (a series entry set to the whole series): the listing
    is every book of the series from the catalog (series_list), and
    `count` books are taken from where the child is (series_window). A
    listing that cannot be read whole raises before anything is written:
    the last good list stays. Back on the shelf after a whole series, the
    downloaded books that are not hearted are deleted (_drop_unlisted).

    Raises on an auth/network failure so the supervising _sync_one sees a
    non-zero exit; a killed mid-download leaves a .part that the next run
    resumes. Skips locked/geo books (they 403) and stops on a low disk
    rather than filling the card. One book at a time — the radio budget is
    the sweeper's, not ours to widen."""
    parsed = parse_target(target)
    if not parsed:
        return
    whole = mode == "series" and parsed[0] == "series"
    prev = read_shelf(target) or {}
    was_series = prev.get("source") == "series"
    if whole:
        grp = series_list(parsed[1])
        grp["name"] = grp["name"] or prev.get("name")
    else:
        raw = bookshelf_cached()
        grp = next((g for g in normalize_shelf(raw)
                    if g["target"] == target), None)
        if not grp and was_series and (raw.get("items") or {}):
            # back from the whole series with none of it hearted: the
            # hearted list is empty (an empty shelf answer is not trusted)
            grp = {"name": prev.get("name"), "cover": None, "books": []}
        if not grp:
            _log(f"{target} is not on the shelf")
            return
    write_shelf(target, grp["name"], grp["books"],
                source="series" if whole else None)
    if was_series and not whole:
        _drop_unlisted(target, grp["books"])
    d = cache_dir(target)
    os.makedirs(d, exist_ok=True)
    cover_url = grp.get("cover")
    cover = os.path.join(d, "cover.jpg")
    if cover_url and not os.path.exists(cover):
        try:
            _download(cover_url, cover)
        except OSError as e:
            _log(f"cover {target}: {e}")
    if whole:
        want = set(series_window(
            target, [str(b.get("consumable_id")) for b in grp["books"]],
            count))
        books = [b for b in grp["books"] if str(b.get("consumable_id")) in want]
    else:
        books = grp["books"] if count < 0 else grp["books"][:max(count, 0)]
    _log(f"{grp['name']}: {len(books)} book(s) to check "
         f"({sum(1 for b in books if os.path.exists(book_path(target, b.get('consumable_id'))))} "
         "already on disk)")
    for b in books:
        cid = b.get("consumable_id")
        if not cid:
            continue
        dest = book_path(target, cid)
        if os.path.exists(dest):
            continue                # already downloaded — incremental
        if _free_bytes(d) < DISK_FLOOR:
            _log(f"disk below floor, stopping before {cid}")
            return
        _log(f"downloading {cid} ({b.get('title')})...")   # visible BEFORE
        #   the download, so a book that yields mid-way is not invisible
        # Attempt EVERY book. isLockedContent on the shelf does NOT
        # reliably mean 'you cannot access this' — a Premium/unlimited
        # account plays locked-flagged books fine (field 2026-08-15). Let
        # the server be the authority: a book that is genuinely out of
        # reach fails asset_url here and is skipped, the rest download.
        # Re-mint the signed url every attempt (single-use, short-lived;
        # the CDN path is stable, so a resumed .part sends its Range
        # against a fresh token).
        try:
            url = asset_url(cid)
            _download(url, dest, timeout=600, resume=True)
        except OSError as e:
            _log(f"skip {cid} ({b.get('title')}): {e}")
            continue
        jpg = b.get("cover")
        if jpg:
            try:
                _download(jpg, os.path.join(d, f"{cid}.jpg"))
            except OSError:
                pass
        mb = os.path.getsize(dest) // 1_000_000
        _log(f"downloaded {cid} ({b.get('title')}) — {mb}MB")


if __name__ == "__main__":
    # The sweep runs this as: python3 storytel.py sync <target> <count>
    # [series] — "series": the entry wants the whole series (libdoc)
    if len(sys.argv) in (4, 5) and sys.argv[1] == "sync" \
            and sys.argv[4:] in ([], ["series"]):
        try:
            sync(sys.argv[2], int(sys.argv[3]),
                 "series" if sys.argv[4:] else "shelf")
        except (OSError, RuntimeError, ValueError) as exc:
            _log(f"sync failed: {exc}")
            sys.exit(1)
    else:
        _log("usage: storytel.py sync <target> <count> [series]")
        sys.exit(2)
