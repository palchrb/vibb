"""A minimal RFC 6455 client: text frames, client-masked, optional TLS and
extra request headers. stdlib only (both the system python and the venv
import it).

The Sonos sidecar uses it for the speaker's local event socket (AM-108);
soloistd keeps its own loopback twin, which predates this module.
"""

import base64
import hashlib
import json
import secrets
import socket
import ssl
import struct
import threading

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WS:
    def __init__(self, host, port, path="/", headers=None, tls=False,
                 timeout=10.0, verify=True):
        raw = socket.create_connection((host, port), timeout=timeout)
        # an idle socket on a sleeping wifi must notice a dead peer
        raw.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        if tls:
            ctx = ssl.create_default_context()
            if not verify:
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            raw = ctx.wrap_socket(raw, server_hostname=host)
        self.sock = raw
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        extra = "".join(f"{k}: {v}\r\n" for k, v in (headers or {}).items())
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\n"
                           "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\n"
                           f"Sec-WebSocket-Version: 13\r\n{extra}\r\n").encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("handshake: connection closed")
            resp += chunk
            if len(resp) > 65536:
                raise ConnectionError("handshake: header too long")
        head, _, rest = resp.partition(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status + b" ":
            raise ConnectionError(f"handshake refused: {status[:80]!r}")
        want = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest())
        if want not in head:
            raise ConnectionError("handshake: bad Sec-WebSocket-Accept")
        self.buf = rest
        self.wlock = threading.Lock()

    def _send_frame(self, opcode, data):
        mask = secrets.token_bytes(4)
        n = len(data)
        if n < 126:
            hdr = struct.pack("!BB", 0x80 | opcode, 0x80 | n)
        elif n < 65536:
            hdr = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, n)
        else:
            hdr = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        with self.wlock:
            self.sock.sendall(hdr + mask + masked)

    def send_json(self, obj):
        self._send_frame(0x1, json.dumps(obj).encode())

    def _fill(self, n):
        """Grow the buffer to at least n bytes WITHOUT consuming any: a
        timeout mid-frame then leaves the stream intact for the next call."""
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("connection closed")
            self.buf += chunk

    def _next_frame(self):
        """(fin, opcode, payload) of the next WHOLE frame; consumes it
        only once all of it is here."""
        self._fill(2)
        b1, b2 = self.buf[0], self.buf[1]
        ln, off = b2 & 0x7F, 2
        if ln == 126:
            self._fill(4)
            (ln,) = struct.unpack("!H", self.buf[2:4])
            off = 4
        elif ln == 127:
            self._fill(10)
            (ln,) = struct.unpack("!Q", self.buf[2:10])
            off = 10
        mask = None
        if b2 & 0x80:   # a server must not mask; unmask anyway
            self._fill(off + 4)
            mask = self.buf[off:off + 4]
            off += 4
        self._fill(off + ln)
        payload, self.buf = self.buf[off:off + ln], self.buf[off + ln:]
        if mask:
            payload = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
        return b1 & 0x80, b1 & 0x0F, payload

    def recv_json(self, timeout=10.0):
        """Next TEXT message as JSON (fragments reassembled, pings
        answered, binary skipped). Raises socket.timeout / ConnectionError;
        a timeout never loses a partly received frame."""
        self.sock.settimeout(timeout)
        while True:
            fin, opcode, payload = self._next_frame()
            if opcode == 0x9:
                self._send_frame(0xA, payload)
                continue
            if opcode == 0x8:
                raise ConnectionError("server closed")
            if opcode in (0x1, 0x0):
                self._partial = getattr(self, "_partial", b"") + payload
                if fin:
                    message, self._partial = self._partial, b""
                    try:
                        return json.loads(message.decode())
                    except ValueError:
                        continue
            # binary / pong: skip

    def close(self):
        try:
            self._send_frame(0x8, b"")
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass
