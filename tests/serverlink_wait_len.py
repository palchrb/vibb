#!/usr/bin/env python3
"""The box asks for its long-poll's length (field tcpdump 2026-12-08:
each answer wakes the Wi-Fi radio, so ask for a long hold):

 1. the default ask is 240 s, the wait's socket waits that + SLACK_S,
    every other request keeps REQ_TIMEOUT_S (65 s, as before);
 2. Conn.request(timeout=) applies to that request only, on a fresh and
    on a reused connection: a hold longer than it times out, the next
    request without one is back on the connection's own timeout;
 3. Link.wait() sends t=<WAIT_S> and passes WAIT_S + SLACK_S."""
import http.server
import os
import socket
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k in ("VIBB_STATE", "VIBB_CACHE", "VIBB_ART", "VIBB_MEDIA", "VIBB_RUN"):
    os.environ[k] = os.path.join(TMP, k.lower())
    os.makedirs(os.environ[k], exist_ok=True)
os.environ["VIBB_SERVER_FILE"] = os.path.join(TMP, "server.json")
for k in ("VIBB_LINK_WAIT_S", "VIBB_LINK_SLACK_S", "VIBB_LINK_REQ_TIMEOUT_S"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.join(REPO, "pi"))
from vibb import serverlink  # noqa: E402

# 1 ---------------------------------------------------------------------------
assert serverlink.WAIT_S == 240.0, serverlink.WAIT_S
assert serverlink.SLACK_S == 15.0 and serverlink.REQ_TIMEOUT_S == 65.0
print("1. defaults: ask 240 s, wait socket 255 s, other requests 65 s OK")


# 2 ---------------------------------------------------------------------------
class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        if "slow" in self.path:
            time.sleep(1.0)
        b = b'{"ok": true}'
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        except OSError:
            pass        # the client timed out on purpose (step 2)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
srv.daemon_threads = True
threading.Thread(target=srv.serve_forever, daemon=True).start()
c = serverlink.Conn(f"http://127.0.0.1:{srv.server_address[1]}", 5)

try:                                   # fresh connection, short timeout
    c.request("GET", "slow", timeout=0.3)
    raise AssertionError("a 1 s hold must time out at 0.3 s")
except (socket.timeout, TimeoutError):
    pass
st, _h, _d = c.request("GET", "fast")
assert st == 200 and c.c.sock.gettimeout() == 5, c.c.sock.gettimeout()
try:                                   # reused connection, short timeout
    c.request("GET", "slow", timeout=0.3)
    raise AssertionError("a 1 s hold must time out at 0.3 s (reused)")
except (socket.timeout, TimeoutError):
    pass
st, _h, _d = c.request("GET", "slow")  # its own 5 s: the 1 s hold is fine
assert st == 200
st, _h, _d = c.request("GET", "slow", timeout=3)
assert st == 200 and c.c.sock.gettimeout() == 3
st, _h, _d = c.request("GET", "fast")
assert c.c.sock.gettimeout() == 5, "back on the connection's own timeout"
c.close()
srv.shutdown()
print("2. a per-request timeout holds for that request only OK")

# 3 ---------------------------------------------------------------------------
seen = {}


class FakeConn:
    def request(self, method, path, body=None, headers=None,
                ctype="application/json", timeout=None):
        seen.update(method=method, path=path, timeout=timeout)
        return 200, {}, b'{"version": "v1"}'


link = serverlink.Link.__new__(serverlink.Link)
link.__dict__.update(conn=FakeConn(), version="v0", save_wifi=False,
                     remote=None, soloist_configure=None,
                     _hour={"at": time.monotonic(), "waits": [], "fail": 0,
                            "opened": 0})
link._settings_on = lambda: False
link._box_listings = lambda: type("L", (), {"lv": ""})()
try:
    link.wait()
except Exception:
    pass        # what follows the request needs a whole link; not tested
assert seen["method"] == "GET" and seen["path"].startswith("wait?"), seen
assert "&t=240" in seen["path"] and seen["path"].startswith("wait?v=v0&l=&t=240"), seen["path"]
assert seen["timeout"] == 255.0, seen
print("3. the wait asks t=240 on a 255 s socket OK")
print("serverlink_wait_len: OK")
