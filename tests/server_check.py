#!/usr/bin/env python3
"""AM-187: server/check.py, the owner's one command for the setup, and the
token-free GET /api/box/v1/hold it uses.

The hold route (in-process server from server_harness):
 1. no key needed; waits s seconds and answers {"ok": true, "s"};
    a missing, negative, NaN or infinite s is 400;
 2. capped at HOLD_MAX_S (60), at most HOLD_MAX_AT_ONCE (2) held at once
    and HOLD_MAX_PER_HOUR (30) an hour, globally: 429 beyond.
check.py as the owner runs it (a subprocess, --allow-http, --hold 2):
 3. against the harness: every line ✓, exit 0; the addresses also come
    from an .env file; a plain-http sync address without --allow-http
    is ✗ (the boxes speak https only);
 4. a proxy that answers the held request with 502 names Caddy's
    read_timeout; one that resets it names the L4 edge's idle timeout;
 5. the phone app: a Host the server does not allow names VIBB_PWA_HOSTS;
    nothing listening names VIBB_PWA_PUBLISH / tailnet; a sync address
    that shows the phone app is ✗;
 6. --public-ip-check prints the curl line for a phone on mobile data;
 7. TLS (when openssl is here): a self-signed certificate is ✗ "not
    valid"; trusted (SSL_CERT_FILE) it is ✓ with its days left, and
    one that runs out within 14 days is ✗."""
import json
import os
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server_harness import PWA_PORT, REPO, SYNC_PORT, box, done  # noqa: E402

import vibbserver  # noqa: E402

CHECK = os.path.join(REPO, "server", "check.py")
TMP = tempfile.mkdtemp(prefix="vibb-check-")
NO_ENV = os.path.join(TMP, "no.env")
SYNC = f"http://127.0.0.1:{SYNC_PORT}"
APP = f"http://127.0.0.1:{PWA_PORT}"


def run(*args, env=None):
    t0 = time.monotonic()
    p = subprocess.run([sys.executable, CHECK, *args], capture_output=True,
                       text=True, timeout=120, env=env)
    return p.returncode, p.stdout, time.monotonic() - t0


# 1 -------------------------------------------------------------------------
t0 = time.monotonic()
st, h, r = box("GET", "hold?s=0.3")
assert (st, r) == (200, {"ok": True, "s": 0.3}), (st, r)
assert time.monotonic() - t0 >= 0.3
assert h.get("cache-control") == "no-store"
for bad in ("hold", "hold?s=", "hold?s=x", "hold?s=-1", "hold?s=nan",
            "hold?s=inf"):
    st, _h, r = box("GET", bad)
    assert st == 400, (bad, st, r)
assert box("POST", "hold?s=1")[0] == 404, "GET only"
print("1. hold: no key, waits s and answers {ok, s}; bad s is 400 OK")

# 2 -------------------------------------------------------------------------
vibbserver.HOLDS = vibbserver.HoldGate()
assert vibbserver.HOLD_MAX_S == 60
vibbserver.HOLD_MAX_S = 0.5
t0 = time.monotonic()
st, _h, r = box("GET", "hold?s=600")
assert (st, r) == (200, {"ok": True, "s": 0.5}), (st, r)
assert time.monotonic() - t0 < 5, "s is capped"
vibbserver.HOLD_MAX_S = 60

assert vibbserver.HOLD_MAX_AT_ONCE == 2
held = []
ths = [threading.Thread(target=lambda: held.append(box("GET", "hold?s=1.5")[0]))
       for _ in range(2)]
for t in ths:
    t.start()
time.sleep(0.4)
t0 = time.monotonic()
st, _h, r = box("GET", "hold?s=1")
assert (st, r) == (429, {"error": "too many holds"}), (st, r)
assert time.monotonic() - t0 < 1, "refused at once, not held"
for t in ths:
    t.join()
assert held == [200, 200], held
assert box("GET", "hold?s=0")[0] == 200, "free again once they answered"

assert vibbserver.HOLD_MAX_PER_HOUR == 30
vibbserver.HOLD_MAX_PER_HOUR = len(vibbserver.HOLDS.starts)
assert box("GET", "hold?s=0")[0] == 429, "the hour's starts are counted"
vibbserver.HOLD_MAX_PER_HOUR = 30
vibbserver.HOLDS = vibbserver.HoldGate()
print("2. hold: capped at 60 s, 2 at once, 30 an hour (429) OK")

# 3 -------------------------------------------------------------------------
code, out, took = run(SYNC, APP, "--allow-http", "--hold", "2", "--env", NO_ENV)
print(out, end="")
assert code == 0, out
for line in ("✓ Synk-adressen svarer: healthz", "✓ En forespørsel holdt i 2 s",
             "✓ Synk-adressen viser ikke telefon-appen",
             f"✓ Telefon-appen svarer på {APP} (servermodus)", "Alt ser bra ut."):
    assert line in out, line
assert "✗" not in out and took >= 2, (took, out)
env_file = os.path.join(TMP, ".env")
with open(env_file, "w") as f:
    f.write(f"# comment\nVIBB_PUBLIC_URL={SYNC}\nVIBB_PWA_URL=\"{APP}/\"\n")
code, out, _t = run("--allow-http", "--hold", "1", "--env", env_file)
assert code == 0 and f"synk-adresse: {SYNC}\n" in out, out
code, out, _t = run(SYNC, APP, "--hold", "1", "--env", NO_ENV)
assert code == 1 and "✗ Synk-adressen må være https://" in out, out
assert "✓ Telefon-appen svarer" in out, "the other checks still run"
code, out, _t = run("--env", NO_ENV)
assert code == 1 and "✗ Ingen synk-adresse" in out and "✗ Ingen app-adresse" in out
print("3. check.py against the harness: all ✓; .env; https required OK")


# 4 -------------------------------------------------------------------------
class Fake(BaseHTTPRequestHandler):
    """A proxy in front of the box API that gives up on held requests."""
    mode = "502"

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.endswith("/healthz"):
            body = b'{"ok": true}'
            self.send_response(200)
        elif "/hold" in self.path and self.mode == "reset":
            time.sleep(1)
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                                       struct.pack("ii", 1, 0))
            self.connection.close()
            self.close_connection = True
            return
        elif "/hold" in self.path:
            time.sleep(1)
            body = b"<html>502 Bad Gateway</html>"
            self.send_response(502)
        else:
            body = b""
            self.send_response(404)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class FakeServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, *a):
        pass


def fake(mode, tls=None):
    cls = type("F", (Fake,), {"mode": mode})
    srv = FakeServer(("127.0.0.1", 0), cls)
    if tls:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(*tls)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


srv = fake("502")
code, out, _t = run(f"http://127.0.0.1:{srv.server_address[1]}", APP,
                    "--allow-http", "--hold", "5", "--env", NO_ENV)
assert code == 1 and "✗ En proxy svarte 502 etter 1 s" in out, out
assert "read_timeout" in out, out
srv.shutdown()
srv = fake("reset")
code, out, _t = run(f"http://127.0.0.1:{srv.server_address[1]}", APP,
                    "--allow-http", "--hold", "5", "--env", NO_ENV)
assert code == 1 and "✗ Den lange forespørselen ble brutt etter 1 s" in out, out
assert "idle-timeout" in out, out
srv.shutdown()
print("4. a 502 names Caddy's read_timeout, a reset the L4 edge OK")

# 5 -------------------------------------------------------------------------
code, out, _t = run(SYNC, f"http://localhost:{PWA_PORT}", "--allow-http",
                    "--hold", "0.1", "--env", NO_ENV)
assert code == 1 and "✗ Telefon-appen avviser navnet localhost" in out, out
assert "VIBB_PWA_HOSTS" in out
s = socket.socket()
s.bind(("127.0.0.1", 0))
closed = s.getsockname()[1]
s.close()
code, out, _t = run(SYNC, f"http://127.0.0.1:{closed}", "--allow-http",
                    "--hold", "0.1", "--env", NO_ENV)
assert code == 1 and "✗ Telefon-appen svarer ikke: ingen svarer på" in out, out
assert "VIBB_PWA_PUBLISH" in out and "tailnet" in out
code, out, _t = run(APP, APP, "--allow-http", "--hold", "0.1", "--env", NO_ENV)
assert "✗ Synk-adressen viser telefon-appen" in out and "3681" in out, out
print("5. phone app: host not allowed, nothing listening, app on the sync address OK")

# 6 -------------------------------------------------------------------------
code, out, _t = run("https://sync.example.com", "http://vibb-server:3680",
                    "--public-ip-check", "--timeout", "0.5", "--hold", "0.1",
                    "--env", NO_ENV)
assert ("curl -m 10 -sS -o /dev/null -w '%{http_code}\\n' "
        "http://sync.example.com:3680/") in out, out
assert "mobildata" in out
print("6. --public-ip-check prints the line for a phone on mobile data OK")

# 7 -------------------------------------------------------------------------
if not shutil.which("openssl"):
    print("7. (no openssl here: TLS not checked)")
else:
    def cert(days):
        c, k = os.path.join(TMP, f"c{days}.pem"), os.path.join(TMP, f"k{days}.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048",
                        "-nodes", "-keyout", k, "-out", c, "-days", str(days),
                        "-subj", "/CN=localhost",
                        "-addext", "subjectAltName=DNS:localhost"],
                       check=True, capture_output=True)
        return c, k

    for days, want in ((400, "✓ TLS-sertifikatet for localhost er gyldig"),
                       (5, "✗ TLS-sertifikatet for localhost går ut om")):
        tls = cert(days)
        srv = fake("502", tls)
        url = f"https://localhost:{srv.server_address[1]}"
        code, out, _t = run(url, APP, "--hold", "0.1", "--env", NO_ENV)
        assert code == 1 and "✗ Synk-adressen svarer ikke: TLS-sertifikatet " \
            "er ikke gyldig" in out, out
        trusted = dict(os.environ, SSL_CERT_FILE=tls[0])
        code, out, _t = run(url, APP, "--hold", "0.1", "--env", NO_ENV,
                            env=trusted)
        assert "✓ Synk-adressen svarer: healthz" in out and want in out, out
        srv.shutdown()
    print("7. TLS: self-signed ✗; trusted ✓ with days left; <14 days ✗ OK")

json.dumps({})
done("server_check")
