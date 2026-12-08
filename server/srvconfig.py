"""The server's configuration, from the environment, read once.

Imported FIRST by every server module: the box's modules (storytel,
spotify_web, content, paths) read their file locations from env vars at
import time, so those are pointed at the data dir here, before anything
imports `vibb`. Nothing of the box's own defaults (/etc/vibb,
/var/lib/vibb) is ever touched by the server."""

import os
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)

DATA = os.path.abspath(os.environ.get("VIBB_SERVER_DATA", "/data"))
SECRETS = os.path.join(DATA, "secrets")      # 0700: Storytel, Spotify API
STATE = os.path.join(DATA, "state")          # 0700: Storytel session (jwt)
CACHE = os.path.join(DATA, "cache")          # lookups' downloaded covers
COVERS = os.path.join(DATA, "covers")        # <sha256>.jpg, content-addressed
DB_FILE = os.path.join(DATA, "vibb.db")
SPOTIFY_API_FILE = os.path.join(SECRETS, "spotify-api.json")

# The box's modules, pointed at /data through their own env vars.
os.environ["VIBB_STATE"] = STATE
os.environ["VIBB_CACHE"] = CACHE
os.environ["VIBB_ART"] = os.path.join(DATA, "art")
os.environ["VIBB_MEDIA"] = os.path.join(DATA, "media")
os.environ["VIBB_SETTINGS"] = os.path.join(STATE, "settings.json")
os.environ["VIBB_STORYTEL_CREDS"] = os.path.join(SECRETS, "storytel.json")
os.environ["VIBB_SPOTIFY_API"] = SPOTIFY_API_FILE
# The server HOLDS the Storytel login: it must never take the box's
# linked branch (a jwt asked from a server). "" = no link file, ever.
os.environ["VIBB_SERVER_FILE"] = ""
os.environ.setdefault("VIBB_RUN", "/tmp")

# `vibb` comes from PYTHONPATH in the image; from a checkout, ../pi.
try:
    import vibb  # noqa: F401
except ImportError:
    sys.path.insert(0, os.path.join(REPO, "pi"))


def _bind(name, default):
    host, _, port = os.environ.get(name, default).rpartition(":")
    return (host.strip("[]") or "0.0.0.0", int(port))


SYNC_BIND = _bind("VIBB_SYNC_BIND", "0.0.0.0:3681")
PWA_BIND = _bind("VIBB_PWA_BIND", "0.0.0.0:3680")
PUBLIC_URL = os.environ.get("VIBB_PUBLIC_URL", "").rstrip("/")
PWA_URL = os.environ.get("VIBB_PWA_URL", "").rstrip("/")


def _hosts():
    """Allowed Host names on the PWA port (the port is not compared)."""
    raw = os.environ.get("VIBB_PWA_HOSTS", "")
    hosts = {h.strip().lower().strip("[]") for h in raw.split(",")
             if h.strip()}
    if not hosts:
        hosts = {"localhost", "127.0.0.1", "::1"}
        try:
            h = urllib.parse.urlsplit(PWA_URL).hostname
        except ValueError:
            h = None
        if h:
            hosts.add(h.lower())
    return frozenset(hosts)


PWA_HOSTS = _hosts()
# The longest a box's wait is held: as long as the owner's proxy chain
# lets a quiet response sit (Caddy's write_idle, the edge's idle timeout).
# A box asks for its own length (t=) and gets the shorter of the two.
WAIT_S = float(os.environ.get("VIBB_WAIT_S", "50"))
# A box that names no length was built for a 50 s hold (its socket gives
# up at 65 s): it never gets more than this.
LEGACY_WAIT_S = 50.0
ALLOW_PRIVATE_FETCH = os.environ.get("VIBB_ALLOW_PRIVATE_FETCH") == "1"
WEB_DIR = os.path.abspath(os.environ.get(
    "VIBB_WEB_DIR", os.path.join(REPO, "pi", "web")))
SPOTIFY_DEFAULT_CACHE = int(os.environ.get("VIBB_SPOTIFY_DEFAULT_CACHE", "1"))
PROFILE_SYNC_S = float(os.environ.get("VIBB_PROFILE_SYNC_S", str(6 * 3600)))

# Pairing
PAIR_TTL_S = int(os.environ.get("VIBB_PAIR_TTL_S", "600"))
PAIR_MAX_PENDING = 5
PAIR_MAX_PER_HOUR = 20
PAIR_MAX_WRONG = 5

# A box counts as online while a wait is held, or this long after its
# last request (a wait plus the box's socket slack).
ONLINE_GRACE_S = WAIT_S + 30

# Body caps (bytes)
CAP_STATE = 256 * 1024
CAP_IMPORT = 4 * 1024 * 1024
CAP_COVER = 512 * 1024
CAP_SMALL = 16 * 1024        # pair/start and the like
CAP_PWA = 5 * 1024 * 1024    # a section logo: 3 MB of image as base64
CAP_LIVE = 64 * 1024         # phase 4a: POST live (results + status)

# Phase 4a: a command lives this long from the tap (never queued past it)
REMOTE_TIMEOUT_S = float(os.environ.get("VIBB_REMOTE_TIMEOUT_S", "10"))


def log(msg):
    print(f"vibb-server: {msg}", flush=True)


def ensure_dirs():
    for d, mode in ((DATA, 0o755), (SECRETS, 0o700), (STATE, 0o700),
                    (CACHE, 0o755), (COVERS, 0o755)):
        os.makedirs(d, mode=mode, exist_ok=True)
        if mode == 0o700:
            try:
                os.chmod(d, mode)
            except OSError:
                pass
