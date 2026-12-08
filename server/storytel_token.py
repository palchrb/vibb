"""POST /api/box/v1/storytel/token (phase 3, AM-184).

A linked box holds no Storytel password: when it needs a jwt (new
download links, a book on Sonos, bookmark sync) it asks here, with its own
box key as the bearer. The server hands out the jwt of ITS login (the one
the owner entered in the server app), logging in again only when that one
is close to its end or a box saw it refused (`stale`, a sha256[:16] of
the jwt a box got a 401 on — so N boxes on one dead jwt cost one login).

Answers (contracts/server/storytel_token_answers.json):
  200 {"status": "ok", "jwt", "expires_in_s"}
  404 {"status": "off"}                       no login on the server
  409 {"status": "refused", "retry_after_s"}  the login cooldown
  429 {"status": "busy", "retry_after_s"}     over PER_HOUR asks this box
  502 {"status": "unreachable"}               Storytel did not answer
Always Cache-Control: no-store. The jwt is never logged."""

import collections
import math
import threading
import time

import srvconfig as cfg

from vibb import storytel

PER_HOUR = 20            # asks per box in a rolling hour
WINDOW_S = 3600.0
MIN_LEFT_S = 600.0       # a jwt with less than this to go is renewed first
REFUSED_DEFAULT_S = 300  # retry_after_s for a login that failed oddly


class TokenDesk:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._asks = {}                 # box id -> deque of ask times
        self._lock = threading.Lock()
        self._login = threading.Lock()  # one login at a time, all boxes

    def _admit(self, box):
        """0 when this ask is within the limit (and counted), else the
        seconds until the oldest counted ask leaves the window."""
        now = self.clock()
        with self._lock:
            q = self._asks.setdefault(box, collections.deque())
            while q and now - q[0] >= WINDOW_S:
                q.popleft()
            if len(q) >= PER_HOUR:
                return max(1, math.ceil(q[0] + WINDOW_S - now))
            q.append(now)
            return 0

    def forget(self, box):
        with self._lock:
            self._asks.pop(box, None)

    def answer(self, box, body):
        """-> (http status, body)."""
        wait = self._admit(box)
        if wait:
            cfg.log(f"storytel token -> box {box}: busy ({wait} s)")
            return 429, {"status": "busy", "retry_after_s": wait}
        if storytel.credentials() is None:
            return 404, {"status": "off"}
        stale = body.get("stale") if isinstance(body, dict) else None
        stale = stale if isinstance(stale, str) and len(stale) <= 64 else None
        with self._login:
            try:
                jwt, left = storytel.held_token(MIN_LEFT_S, stale)
            except RuntimeError:
                wait = math.ceil(storytel.cooldown_left()) or REFUSED_DEFAULT_S
                cfg.log(f"storytel token -> box {box}: refused "
                        f"(the server's login, {wait} s)")
                return 409, {"status": "refused", "retry_after_s": wait}
            except OSError as e:
                cfg.log(f"storytel token -> box {box}: unreachable "
                        f"({type(e).__name__})")
                return 502, {"status": "unreachable"}
        cfg.log(f"storytel token -> box {box}: ok")
        return 200, {"status": "ok", "jwt": jwt,
                     "expires_in_s": max(1, int(left))}


DESK = TokenDesk()
