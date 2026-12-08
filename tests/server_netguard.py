#!/usr/bin/env python3
"""vibb server: the SSRF guard (AM-179).

The server fetches addresses people hand it. Every outbound connection of
the server process is checked at connect time, on the address dialled:

 1. blocked(): loopback, private, link-local (169.254.169.254), CGNAT,
    multicast, unspecified, reserved, IPv4 inside IPv6; public passes.
 2. with the guard installed (as the running server has it), urllib to
    127.0.0.1, 169.254.169.254, 10.0.0.1, [::1] is refused before any
    packet is sent; the box modules' own fetch (content._get) too.
 3. after redirects: a public host that redirects to a name resolving to
    127.0.0.1, or to the metadata address, is refused at the second hop
    (and the private target is never reached); a name with a public and a
    private answer is dialled on the public one only.
 4. VIBB_ALLOW_PRIVATE_FETCH turns it off (install() does nothing).

No outside network: DNS is faked, and the "public" host is a local server
the fake dialler maps it to.
"""
import os
import socket
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server_harness import SYNC_PORT, done, netguard  # noqa: E402

from vibb import content  # noqa: E402

# 1 -------------------------------------------------------------------------
for a in ("127.0.0.1", "127.8.8.8", "10.0.0.1", "172.16.5.5", "192.168.1.1",
          "169.254.169.254", "100.64.0.1", "100.127.255.254", "0.0.0.0",
          "224.0.0.251", "239.1.1.1", "255.255.255.255", "240.0.0.1",
          "198.18.0.1", "::1", "::", "fe80::1", "fd00::1", "fc00::1",
          "ff02::1", "::ffff:127.0.0.1", "::ffff:10.1.2.3",
          "64:ff9b::a9fe:a9fe", "2002:7f00:1::1", "2001:db8::1",
          "fe80::1%eth0", "not-an-ip"):
    assert netguard.blocked(a), a
for a in ("1.1.1.1", "93.184.216.34", "151.101.1.1", "2606:4700::1111",
          "2a00:1450:400f:80d::200e", "::ffff:8.8.8.8"):
    assert not netguard.blocked(a), a

# 2 -------------------------------------------------------------------------
assert socket.create_connection is netguard.guarded_create_connection, \
    "the running server installed the guard"
for url in (f"http://127.0.0.1:{SYNC_PORT}/api/box/v1/healthz",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.1/", f"http://[::1]:{SYNC_PORT}/",
            "http://0.0.0.0:80/", "http://100.100.100.100/"):
    try:
        urllib.request.urlopen(url, timeout=5)
        raise AssertionError(f"{url} was fetched")
    except urllib.error.URLError as e:
        assert isinstance(e.reason, netguard.Blocked), (url, e.reason)
try:
    content._get(f"http://127.0.0.1:{SYNC_PORT}/feed.rss", timeout=3)
    raise AssertionError("content._get reached loopback")
except urllib.error.URLError as e:
    assert isinstance(e.reason, netguard.Blocked)

# 3 -------------------------------------------------------------------------
HITS = []


class Site(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        HITS.append(self.path)
        to = {"/go-local": f"http://evil.example:{PORT}/secret",
              "/go-meta": "http://169.254.169.254/latest/meta-data/",
              "/go-ten": "http://10.0.0.5/admin"}.get(self.path)
        if to:
            self.send_response(302)
            self.send_header("Location", to)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = b"fine"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


site = ThreadingHTTPServer(("127.0.0.1", 0), Site)
PORT = site.server_address[1]
threading.Thread(target=site.serve_forever, daemon=True).start()
PUBLIC = "93.184.216.34"   # stands in for the internet: mapped to `site`
FAKE_DNS = {"pub.example": [PUBLIC], "evil.example": ["127.0.0.1"],
            "mixed.example": ["127.0.0.1", PUBLIC]}
real_gai = socket.getaddrinfo
DIALLED = []


def fake_gai(host, port, *a, **kw):
    if host in FAKE_DNS:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))
                for ip in FAKE_DNS[host]]
    if any(c.isalpha() for c in str(host).replace(":", "")) \
            and ":" not in str(host):
        raise socket.gaierror("no outside DNS in tests")
    return real_gai(host, port, *a, **kw)


real_dial = netguard.ORIGINAL


def fake_dial(addr, timeout=None, source=None):
    DIALLED.append(addr[0])
    assert addr[0] == PUBLIC, f"dialled a non-public address {addr}"
    return real_dial(("127.0.0.1", addr[1]), timeout, source)


socket.getaddrinfo = fake_gai
netguard.ORIGINAL = fake_dial
try:
    r = urllib.request.urlopen(f"http://pub.example:{PORT}/ok", timeout=5)
    assert r.read() == b"fine", "a public address passes"
    for path in ("/go-local", "/go-meta", "/go-ten"):
        try:
            urllib.request.urlopen(f"http://pub.example:{PORT}{path}",
                                   timeout=5)
            raise AssertionError(f"{path}: the redirect was followed")
        except urllib.error.URLError as e:
            assert isinstance(e.reason, netguard.Blocked), (path, e.reason)
    assert "/secret" not in HITS, "the private target was never reached"
    DIALLED.clear()
    r = urllib.request.urlopen(f"http://mixed.example:{PORT}/ok", timeout=5)
    assert r.read() == b"fine" and DIALLED == [PUBLIC], DIALLED
finally:
    socket.getaddrinfo = real_gai
    netguard.ORIGINAL = real_dial
    site.shutdown()

# 4 -------------------------------------------------------------------------
assert netguard.install(allow_private=True) is False
assert netguard.install() is False, "idempotent"
done("server_netguard")
