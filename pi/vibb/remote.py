"""Phase 4a: the command channel, the box's half
(docs/PLAN-server-phase4.md, "4a - the command channel", "Box side").

The link's held `wait` (sent with `c=1`) brings commands a parent tapped
in the server app; this module runs them and answers on a small side
connection (`POST live`). Three parts:

- the allowlist: OPS, `op -> (handler, kind, activity, a2dp_guard)`,
  filled by the daemon (daemon.REMOTE_OPS). Each handler is the SAME
  function its HTTP route calls, with the same validation (`args ->
  (code, obj)`). Nothing maps a path or method the server chose, and the
  box never makes an HTTP request to itself.
- one executor thread runs commands in order. A command whose `ttl_ms`
  has run out by then answers `410 expired`; an id among the last 64 seen
  is ignored; an op with `a2dp_guard` is refused `409 busy-audio` while
  audio plays over Bluetooth; a `long` op runs in a job thread, one at a
  time (the next gets `409 busy`). An executed op with `activity` set
  (every `player.*`) counts as a button press for auto-off
  (paths.touch_activity) - owner 2026-12-08. Nothing else here ever does:
  not the link, not the lease, not the pushes.
- the push loop, only while a lease runs (someone has the player card
  open in the server app): the status is sampled every second (local
  reads: ORCH.status() and the volume) and pushed when something a
  parent sees changed, else every 15 s. The side connection opens when
  a lease starts or a result is due and closes 60 s after both are over.
  A failed push drops that push or result, logs at most once a minute and
  never touches the main link's backoff. Pushes and results are small
  JSON (< 2 KB): no BUSY wait.

Never logged: args, bodies, statuses, the Authorization header."""

import collections
import http.client
import json
import re
import threading
import time

from vibb import paths

SIDE_TIMEOUT_S = 10.0
CLOSE_AFTER_S = 60.0
SAMPLE_S = 1.0
HEARTBEAT_S = 15.0
POS_JUMP_S = 3.0
DEDUP = 64
FAIL_LOG_S = 60.0
# what a parent sees on the card: a change in one of these pushes at once
KEYS = ("title", "playing", "target", "episode_id", "output", "volume",
        "shuffle", "renderer_state")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
OP_RE = re.compile(r"^[a-z]+\.[a-z_]{1,32}$")


def log(msg):
    print(f"vibbd: remote: {msg}", flush=True)


class Remote:
    """`ops`: the allowlist. `live_status()`: the card's status (local
    reads). `a2dp_active()`: audio plays over Bluetooth now. `conn(url,
    timeout, auth)`: the side connection's class (serverlink.Conn)."""

    def __init__(self, ops, live_status, a2dp_active=None, touch=None,
                 conn=None, clock=time.monotonic, threads=True):
        self.ops = dict(ops or {})
        self.live_status = live_status
        self.a2dp_active = a2dp_active or (lambda: False)
        self.touch = touch or paths.touch_activity
        self.conn_cls = conn
        self.clock = clock
        self.threads = threads
        self.lock = threading.Lock()
        self.queue = collections.deque()     # (cmd, got_at, deadline)
        self.results = []                    # waiting for the side connection
        self.seen = collections.deque(maxlen=DEDUP)
        self.lease_until = 0.0
        self.job = None                      # the running long op's thread
        self.exec_wake = threading.Event()
        self.push_wake = threading.Event()
        self.url = self.auth = None          # bound by the link
        self.conn = None
        self.idle_since = None
        self.seq = 0
        self.last = None                     # the last pushed status
        self.last_at = None                  # ... and when (monotonic)
        self.fail_logged = None
        self._started = False

    # --- the link's side ---------------------------------------------------------
    def bind(self, url, auth):
        """The link's server and key (the side connection's); None when
        unlinked."""
        with self.lock:
            changed = (url, auth) != (self.url, self.auth)
            self.url, self.auth = url, auth
        if changed:
            self.push_wake.set()     # the pusher drops the old connection

    def reset(self):
        """Unlinked or revoked: no lease, nothing waiting, no connection."""
        with self.lock:
            self.queue.clear()
            self.results = []
            self.lease_until = 0.0
            self.url = self.auth = None
        self.push_wake.set()

    def submit(self, cmds):
        """The wait answer's `cmds`. -> how many were queued."""
        if not isinstance(cmds, list):
            return 0
        n = 0
        now = self.clock()
        with self.lock:
            for c in cmds[:16]:
                if not isinstance(c, dict) or not isinstance(c.get("id"), str) \
                        or not ID_RE.match(c["id"]) or c["id"] in self.seen:
                    continue
                self.seen.append(c["id"])
                ttl = c.get("ttl_ms")
                ttl = ttl if isinstance(ttl, (int, float)) and ttl > 0 else 0
                self.queue.append((c, now, now + min(ttl, 60000) / 1000.0))
                n += 1
        if n:
            self._start()
            self.exec_wake.set()
        return n

    def lease(self, watch):
        """The server's `watch`: seconds of lease left (0 / absent = no
        one watches)."""
        now = self.clock()
        w = watch if isinstance(watch, (int, float)) and watch > 0 else 0
        with self.lock:
            was = self.lease_until > now
            self.lease_until = now + min(w, 3600) if w else 0.0
            started = not was and self.lease_until > now
            if started:
                self.last = None          # a new look: push at once
        if started:
            self._start()
            self.push_wake.set()
        return started

    def watching(self):
        return self.lease_until > self.clock()

    # --- the executor ------------------------------------------------------------
    def _start(self):
        if self._started or not self.threads:
            return
        self._started = True
        threading.Thread(target=self._exec_loop, daemon=True,
                         name="vibb-remote-exec").start()
        threading.Thread(target=self._push_loop, daemon=True,
                         name="vibb-remote-push").start()

    def _exec_loop(self):
        while True:
            self.exec_wake.wait()
            self.exec_wake.clear()
            try:
                self.run_pending()
            except Exception as e:  # noqa: BLE001 — the thread must live
                log(f"executor: {e.__class__.__name__}")

    def run_pending(self):
        """Run every queued command, in order. -> how many ran."""
        n = 0
        while True:
            with self.lock:
                if not self.queue:
                    return n
                cmd, got, deadline = self.queue.popleft()
            self.execute(cmd, got, deadline)
            n += 1

    def _result(self, cid, code, body, queue_ms, exec_ms):
        with self.lock:
            self.results.append({"id": cid, "code": code, "body": body,
                                 "box_ms": {"queue": int(queue_ms),
                                            "exec": int(exec_ms)}})
        self.push_wake.set()

    def execute(self, cmd, got, deadline):
        now = self.clock()
        cid, op = cmd["id"], cmd.get("op")
        args = cmd.get("args", {})
        queue_ms = max(0.0, (now - got) * 1000)
        if now >= deadline:
            return self._result(cid, 410, {"error": "expired"}, queue_ms, 0)
        spec = self.ops.get(op) if isinstance(op, str) else None
        if spec is None:
            return self._result(cid, 404, {"error": "unknown op"}, queue_ms, 0)
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return self._result(cid, 400, {"error": "args must be an object"},
                                queue_ms, 0)
        handler, kind, activity, guard = spec
        if guard and self._a2dp():
            return self._result(cid, 409, {"error": "busy-audio"}, queue_ms, 0)
        if kind == "long":
            with self.lock:
                if self.job is not None and self.job.is_alive():
                    busy = True
                else:
                    busy = False
                    self.job = threading.Thread(
                        target=self._run, daemon=True, name="vibb-remote-job",
                        args=(cid, op, handler, activity, args, queue_ms))
            if busy:
                return self._result(cid, 409, {"error": "busy"}, queue_ms, 0)
            self.job.start()
            return None
        return self._run(cid, op, handler, activity, args, queue_ms)

    def _run(self, cid, op, handler, activity, args, queue_ms):
        t0 = self.clock()
        try:
            code, body = handler(args)
        except Exception as e:  # noqa: BLE001 — as the HTTP route's 500
            log(f"{op} failed: {e.__class__.__name__}")
            code, body = 500, {"error": str(e)}
        if activity and code < 400:
            self.touch()        # a parent pressing play from afar uses the box
        self._result(cid, code, body, queue_ms, (self.clock() - t0) * 1000)
        return code

    def _a2dp(self):
        try:
            return bool(self.a2dp_active())
        except Exception:  # noqa: BLE001
            return False

    # --- the pushes ----------------------------------------------------------------
    def _sample(self):
        try:
            st = self.live_status()
            return st if isinstance(st, dict) else None
        except Exception:  # noqa: BLE001 — a status read never kills this
            return None

    def _changed(self, st, now):
        last = self.last
        if last is None:
            return True
        if any(st.get(k) != last.get(k) for k in KEYS):
            return True
        pos, was = st.get("position"), last.get("position")
        if isinstance(pos, (int, float)) and isinstance(was, (int, float)):
            want = was + ((now - self.last_at) if last.get("playing") else 0)
            return abs(pos - want) > POS_JUMP_S
        return (pos is None) != (was is None)

    def _push_loop(self):
        while True:
            try:
                delay = self.push_step()
            except Exception as e:  # noqa: BLE001 — the thread must live
                log(f"push: {e.__class__.__name__}")
                delay = SAMPLE_S
            if delay is None:
                self.push_wake.wait()
            else:
                self.push_wake.wait(delay)
            self.push_wake.clear()

    def push_step(self):
        """One turn of the push loop. -> seconds until the next turn, or
        None: nothing to do until woken (no lease, no result, connection
        closed - not one timer runs while nobody watches)."""
        now = self.clock()
        with self.lock:
            results, self.results = self.results, []
            leased = self.lease_until > now
            url = self.url
        if url is None:
            self._close()
            return None
        status, send = None, bool(results)
        if results or leased:
            status = self._sample()
        if leased and not results:
            send = status is not None and (
                self._changed(status, now)
                or now - (self.last_at or -1e9) >= HEARTBEAT_S)
        if send:
            self._post(results, status, now)
        with self.lock:
            busy = self.lease_until > now or bool(self.results)
        if busy:
            self.idle_since = None
            return SAMPLE_S
        if self.conn is None:
            return None
        if self.idle_since is None:
            self.idle_since = now
        left = CLOSE_AFTER_S - (now - self.idle_since)
        if left <= 0:
            self._close()
            return None
        return left

    def _close(self):
        if self.conn is not None:
            self.conn.close()
        self.conn = None
        self.idle_since = None

    def _post(self, results, status, now):
        with self.lock:
            url, auth = self.url, self.auth
        if self.conn is None or (self.conn.url, self.conn.auth_key) != (url, auth):
            self._close()
            c = self.conn_cls(url, SIDE_TIMEOUT_S, auth=auth)
            c.url, c.auth_key = url, auth
            self.conn = c
        self.seq += 1
        body = {"seq": self.seq, "results": results, "status": status}
        try:
            st, _h, data = self.conn.request("POST", "live", body)
            if st != 200:
                raise http.client.HTTPException(f"HTTP {st}")
            watch = json.loads(data or b"{}").get("watch")
        except (OSError, http.client.HTTPException, ValueError,
                AttributeError) as e:
            self._close()
            if self.fail_logged is None or now - self.fail_logged >= FAIL_LOG_S:
                self.fail_logged = now
                log(f"push failed ({e.__class__.__name__}"
                    + (f" {e}" if isinstance(e, http.client.HTTPException)
                       else "") + f"), {len(results)} result(s) dropped")
            return False
        if status is not None:
            self.last, self.last_at = status, now
        with self.lock:
            w = watch if isinstance(watch, (int, float)) and watch > 0 else 0
            self.lease_until = now + min(w, 3600) if w else 0.0
        return True
