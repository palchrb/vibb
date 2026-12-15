#!/usr/bin/env python3
"""Shared by tests/server_*.py: the vibb server in-process, on ephemeral
ports, with a temp data dir and its log captured.

Importing this module starts the server. The SSRF guard is ON (as in
production), so the tests' own client dials the loopback server through
netguard.ORIGINAL, never through the guarded socket.create_connection.

Run standalone it checks itself (healthz on both ports) and exits 0."""

import http.client
import io
import json
import os
import secrets
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = tempfile.mkdtemp(prefix="vibb-server-test-")
os.environ["VIBB_SERVER_DATA"] = DATA
os.environ.setdefault("VIBB_WAIT_S", "3")
os.environ["VIBB_PWA_URL"] = "https://phone.test"
os.environ["VIBB_PWA_HOSTS"] = "phone.test,127.0.0.1"
os.environ["VIBB_PUBLIC_URL"] = "https://sync.test"
os.environ["VIBB_PROFILE_SYNC_S"] = "3600"
# AM-183: the NRK/RSS lister would ask the real sources about the tests'
# entries; tests/server_listings.py turns it on with its fetches stubbed
os.environ.setdefault("VIBB_LISTER", "0")
os.environ.setdefault("VIBB_COVERFILL", "0")   # no network in tests
os.environ.pop("VIBB_ALLOW_PRIVATE_FETCH", None)
os.environ.pop("VIBB_SPOTIFY_DEFAULT_CACHE", None)
for _k in list(os.environ):
    if _k.lower().endswith("_proxy"):      # no proxy in the way, ever
        os.environ.pop(_k)
sys.path.insert(0, os.path.join(REPO, "server"))


class _Tee(io.TextIOBase):
    """Everything the process prints, kept for the 'no secret' checks."""

    def __init__(self, real, buf):
        self.real, self.buf = real, buf

    def write(self, s):
        self.buf.write(s)
        return self.real.write(s)

    def flush(self):
        self.real.flush()


LOG = io.StringIO()
sys.stdout = _Tee(sys.stdout, LOG)
sys.stderr = _Tee(sys.stderr, LOG)

import srvconfig  # noqa: E402
import netguard  # noqa: E402
import vibbserver  # noqa: E402

APP, SYNC, PWA = vibbserver.build(("127.0.0.1", 0), ("127.0.0.1", 0))
vibbserver.serve(APP, SYNC, PWA)
STORE = APP.store
SYNC_PORT = SYNC.server_address[1]
PWA_PORT = PWA.server_address[1]
PFX = "/api/box/v1/"


def request(port, method, path, body=None, headers=None, raw=None,
            timeout=30):
    """-> (status, headers {lower: value}, json or bytes)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    conn._create_connection = netguard.ORIGINAL   # past the SSRF guard
    h = dict(headers or {})
    data = raw
    if body is not None and raw is None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    try:
        conn.request(method, path, body=data, headers=h)
        r = conn.getresponse()
        out = r.read()
        hdrs = {k.lower(): v for k, v in r.getheaders()}
    finally:
        conn.close()
    if hdrs.get("content-type", "").startswith("application/json"):
        out = json.loads(out)
    return r.status, hdrs, out


def box(method, path, body=None, auth=None, **kw):
    h = dict(kw.pop("headers", {}) or {})
    if auth:
        h["Authorization"] = "Bearer " + auth
    return request(SYNC_PORT, method, PFX + path, body, headers=h, **kw)


def pwa(method, path, body=None, host="phone.test", **kw):
    h = dict(kw.pop("headers", {}) or {})
    if host is not None:
        h["Host"] = host
    if method != "GET" and body is None and "raw" not in kw:
        body = {}
    return request(PWA_PORT, method, path, body, headers=h, **kw)


def new_secret():
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"   # Crockford
    return "".join(secrets.choice(alphabet) for _ in range(16))


def sha256(s):
    import hashlib
    return hashlib.sha256(s.encode()).hexdigest()


SECRETS_SEEN = []   # every secret a test handled: none may reach the log


def link_box(name="Stue", host="stue.local"):
    """Pair a box the whole way. -> 'box_id.key' (the bearer token)."""
    s = new_secret()
    SECRETS_SEEN.append(s)
    st, _h, r = box("POST", "pair/start",
                    {"name": name, "host": host, "h": sha256(s)})
    assert st == 200, (st, r)
    st, _h, r2 = pwa("POST", "/link", {"pair_id": r["pair_id"], "s": s})
    assert st == 200, (st, r2)
    st, _h, r3 = box("GET", f"pair/{r['pair_id']}?proof={s}")
    assert st == 200, (st, r3)
    SECRETS_SEEN.append(r3["key"])
    return f"{r3['box_id']}.{r3['key']}"


def box_id(token):
    return token.split(".", 1)[0]


def assert_no_secrets_in_log(extra=()):
    text = LOG.getvalue()
    for s in list(SECRETS_SEEN) + list(extra):
        assert s and s not in text, "a secret reached the log"
    assert "Authorization" not in text and "Bearer" not in text


def done(name):
    assert_no_secrets_in_log()
    print(f"{name}: OK")
    SYNC.shutdown()
    PWA.shutdown()


if __name__ == "__main__":
    st, _h, r = box("GET", "healthz")
    assert st == 200 and r == {"ok": True}, (st, r)
    st, _h, _r = pwa("GET", "/")
    assert st == 200
    done("server_harness")
