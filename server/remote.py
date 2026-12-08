"""Phase 4a: the command channel, the server's half
(docs/PLAN-server-phase4.md, "4a - the command channel").

A tap in the phone app (`POST /boxes/<id>/do {op, args}`, PWA port only)
becomes a command in this box's slot; the box's held `wait` (sent with
`c=1`) answers at once and carries it; the box runs it from its fixed
allowlist and posts the result on a small side connection (`POST live`),
which wakes the phone's request. Nothing is queued past 10 s: a command
leaves the slot when it is written into a wait answer (at most once), and
a phone that gets no result in 10 s gets `no-answer`.

The lease: every `GET /boxes/<id>/live` (the player card's poll) keeps
the box pushing its status for 20 s more, and at the latest 30 min after
the last command (a phone left open on a stand). The box learns it from
the wait answer's `watch` and from each `POST live` answer.

In memory only: a restart forgets commands, leases and statuses - all
short-lived by design. Never stored in SQLite, never logged: args,
bodies, statuses. The log carries op names and codes."""

import collections
import json
import math
import secrets
import threading
import time

import srvconfig as cfg
from store import target_id

# the op names the server knows (it relays them; it does not know their
# args - the box validates those, exactly as its own HTTP routes do)
OPS = frozenset({
    "player.play", "player.playpause", "player.next", "player.prev",
    "player.pause", "player.resume", "player.stop", "player.shuffle",
    "player.volume", "player.seek", "player.output", "sonos.list",
})
COALESCE = frozenset({"player.volume", "player.seek"})
SLOT_MAX = 8                 # commands waiting per box
SEEN_S = 10.0                # "not seen in 10 s" = offline at once
LEASE_S = 20.0               # a phone poll keeps the box pushing this long
LEASE_CAP_S = 30 * 60.0      # ... and at most this long after a command
GRACE_S = 10                 # added to `watch`, so a pushing box keeps on
RING = 200                   # the timing ring
RATES = ((1.0, 10), (60.0, 120))
STATUS_CAP = 8 * 1024
ARGS_CAP = 16 * 1024
ISSUED_KEEP_S = 60.0         # a late result for an id is matched this long
HOUR = 3600.0


def log(msg):
    cfg.log(msg)


def clean_status(st):
    """The box's status as kept: artwork only when it is an http(s)
    address (a box file means nothing here), at most STATUS_CAP as JSON
    (over it: the scalar values only), plus `entry_id` - the library id of
    what plays, so the phone can show the server's cover."""
    if not isinstance(st, dict):
        return None
    out = dict(st)
    art = out.get("artwork")
    if not (isinstance(art, str) and art.startswith(("http://", "https://"))
            and len(art) <= 2000):
        out["artwork"] = None
    if len(json.dumps(out)) > STATUS_CAP:
        out = {k: v for k, v in out.items() if isinstance(k, str)
               and (v is None or isinstance(v, (bool, int, float))
                    or (isinstance(v, str) and len(v) <= 300))}
    tgt = out.get("target")
    out["entry_id"] = target_id(tgt) if isinstance(tgt, str) and tgt else None
    return out


class _Cmd:
    __slots__ = ("id", "op", "args", "t_in", "t_out", "waiters", "done",
                 "dropped")

    def __init__(self, op, args, now):
        self.id = secrets.token_urlsafe(16)        # 128 bits
        self.op, self.args, self.t_in = op, args, now
        self.t_out = None        # the wait answer carrying it was written
        self.waiters = []
        self.done = False
        self.dropped = False


class _Waiter:
    __slots__ = ("event", "t_in", "result", "cmd")

    def __init__(self, now):
        self.event = threading.Event()
        self.t_in = now
        self.result = None
        self.cmd = None          # the command that answers it (coalescing
        # moves a waiter to the newer command)


class _Box:
    def __init__(self, now):
        self.slot = collections.deque()
        self.issued = {}             # id -> _Cmd, until answered or stale
        self.remote = False          # a wait with c=1 was seen
        self.seen = None             # monotonic, the box's last request
        self.last_poll = None        # monotonic, the last phone poll
        self.anchor = None           # lease cap counts from here
        self.lease_news = False      # a lease started: answer the wait
        self.status = None
        self.status_at = None        # epoch
        self.ring = collections.deque(maxlen=RING)
        self.taps = collections.deque()
        self.wait_seq = 0
        self.held = 0
        self.held_since = None
        self.segments = collections.deque()   # (start, end) waits held
        self.first_wait = None
        # the hourly link line (PLAN-server-phase4 "Before 4a")
        self.hour_at = now
        self.durations = []
        self.early = 0
        self.gap_max = 0.0
        self.gaps_over_5 = 0
        self.wait_ended = None


class Remote:
    def __init__(self, wake, timeout_s=None, clock=time.monotonic,
                 wall=time.time):
        self.wake = wake                 # Store.bump: every held wait re-checks
        self.timeout_s = float(timeout_s if timeout_s is not None
                               else cfg.REMOTE_TIMEOUT_S)
        self.clock, self.wall = clock, wall
        self.lock = threading.Lock()
        self.boxes = {}

    def _b(self, box):
        b = self.boxes.get(box)
        if b is None:
            b = self.boxes[box] = _Box(self.clock())
        return b

    # --- the sync port -------------------------------------------------------
    def touch(self, box):
        """Any authenticated request from the box."""
        with self.lock:
            self._b(box).seen = self.clock()

    def wait_begin(self, box, c):
        """A wait starts. -> its token (the newest wait takes commands)."""
        with self.lock:
            now = self.clock()
            b = self._b(box)
            b.seen = now
            if c:
                b.remote = True
            b.wait_seq += 1
            if b.held == 0:
                b.held_since = now
                if b.wait_ended is not None:
                    gap = now - b.wait_ended
                    b.gap_max = max(b.gap_max, gap)
                    b.gaps_over_5 += gap > 5
            if b.first_wait is None:
                b.first_wait = now
            older = c and b.held > 0
            b.held += 1
            token = b.wait_seq
        if older:
            self.wake()       # an older wait steps aside (superseded)
        return token

    def wait_end(self, box, token, began, early):
        with self.lock:
            now = self.clock()
            b = self.boxes.get(box)
            if b is None:
                return
            b.seen = now
            b.held = max(0, b.held - 1)
            if b.held == 0 and b.held_since is not None:
                b.segments.append((b.held_since, now))
                b.held_since = None
                b.wait_ended = now
            if len(b.durations) < 2000:
                b.durations.append(now - began)
            b.early += bool(early)
            line = self._hour_line(box, b, now)
        if line:
            log(line)

    def _hour_line(self, box, b, now):
        if now - b.hour_at < HOUR:
            return None
        d = sorted(b.durations)
        n = len(d)
        line = (f"link {box}: last hour {n} waits"
                + (f" (median {d[n // 2]:.1f} s, shortest {d[0]:.1f} s)"
                   if n else "")
                + f", {b.early} answered early, held "
                + f"{self._held_pct(b, now)}%, longest gap "
                + f"{b.gap_max:.0f} s, {b.gaps_over_5} gaps over 5 s")
        b.hour_at, b.durations, b.early = now, [], 0
        b.gap_max, b.gaps_over_5 = 0.0, 0
        return line

    def superseded(self, box, token):
        with self.lock:
            b = self.boxes.get(box)
            return b is not None and b.wait_seq != token

    def due(self, box, token):
        """The held wait must answer now: a command waits, or a lease
        started."""
        with self.lock:
            b = self.boxes.get(box)
            if b is None or b.wait_seq != token:
                return False
            return bool(b.slot) or b.lease_news

    def take(self, box, token):
        """-> (cmds for the wait answer, watch). The commands leave the
        slot here: at most once."""
        with self.lock:
            now = self.clock()
            b = self.boxes.get(box)
            if b is None:
                return [], 0
            cmds = []
            if b.wait_seq == token:
                while b.slot:
                    c = b.slot.popleft()
                    ttl = int((c.t_in + self.timeout_s - now) * 1000)
                    if ttl <= 0 or not c.waiters:
                        self._drop(b, c)
                        continue
                    c.t_out = now
                    cmds.append({"id": c.id, "op": c.op, "args": c.args,
                                 "ttl_ms": ttl})
                b.lease_news = False
            return cmds, self._watch(b, now)

    def written(self, box, cmds):
        """The wait answer carrying `cmds` is on the wire."""
        with self.lock:
            now = self.clock()
            b = self.boxes.get(box)
            for d in cmds:
                c = b.issued.get(d["id"]) if b else None
                if c is not None:
                    c.t_out = now

    def results(self, box, results, status):
        """POST live: results for ids issued to this box (others are
        ignored) and the box's status. -> watch seconds (0 = stop)."""
        lines = []
        with self.lock:
            now = self.clock()
            b = self._b(box)
            b.seen = now
            if status is not None:
                st = clean_status(status)
                if st is not None:
                    b.status, b.status_at = st, self.wall()
            for r in results:
                if not isinstance(r, dict) or not isinstance(r.get("id"), str):
                    continue
                c = b.issued.pop(r["id"], None)
                if c is None or c.done or c.t_out is None:
                    continue          # not ours, answered, or never sent
                c.done = True
                if c.dropped:         # its phone has had no-answer
                    lines.append(f"remote {box} {c.op} -> late result "
                                 f"after {(now - c.t_in) * 1000:.0f} ms")
                    continue
                code = r.get("code")
                code = code if isinstance(code, int) and 100 <= code <= 599 \
                    else 502
                bms = r.get("box_ms") if isinstance(r.get("box_ms"), dict) \
                    else {}
                box_ms = sum(int(v) for v in (bms.get("queue"), bms.get("exec"))
                             if isinstance(v, (int, float)) and v >= 0)
                deliver = (c.t_out - c.t_in) * 1000
                total = (now - c.t_in) * 1000
                wire = max(0.0, (now - c.t_out) * 1000 - box_ms)
                b.ring.append((total, deliver, wire, box_ms))
                lines.append(f"remote {box} {c.op} -> {code} in {total:.0f} ms "
                             f"(deliver {deliver:.0f}, wire {wire:.0f}, "
                             f"box {box_ms})")
                for w in c.waiters:
                    w.result = {
                        "code": code, "body": r.get("body"),
                        "status": b.status,
                        "timing": {"deliver_ms": round(
                            (c.t_out - w.t_in) * 1000),
                            "wire_ms": round(wire), "box_ms": box_ms,
                            "total_ms": round((now - w.t_in) * 1000)}}
                    w.event.set()
            watch = self._watch(b, now)
        for line in lines:
            log(line)
        return watch

    # --- the PWA port ----------------------------------------------------------
    def is_remote(self, box):
        with self.lock:
            b = self.boxes.get(box)
            return bool(b and b.remote)

    def _rate_ok(self, b, now):
        while b.taps and now - b.taps[0] > RATES[-1][0]:
            b.taps.popleft()
        for span, most in RATES:
            if sum(1 for t in b.taps if now - t <= span) >= most:
                return False
        b.taps.append(now)
        return True

    def submit(self, box, op, args, last_seen=None):
        """One tap. Blocks up to timeout_s. -> (http code, answer)."""
        with self.lock:
            now = self.clock()
            b = self._b(box)
            if not self._rate_ok(b, now):
                return 429, {"error": "too many commands"}
            if not b.remote:
                log(f"remote {box} {op} -> no-remote")
                return 409, {"error": "no-remote"}
            if not b.held and (b.seen is None or now - b.seen > SEEN_S):
                log(f"remote {box} {op} -> offline")
                return 409, {"error": "offline", "last_seen": last_seen}
            self._prune(b, now)
            w = _Waiter(now)
            old = None
            if op in COALESCE:
                old = next((c for c in b.slot if c.op == op), None)
            if old is None and len(b.slot) >= SLOT_MAX:
                return 429, {"error": "too many commands waiting"}
            c = _Cmd(op, args, now)
            c.waiters.append(w)
            w.cmd = c
            if old is not None:
                # the newer value replaces the undelivered one; the phone
                # request that sent the old one gets the new one's answer
                for ow in old.waiters:
                    ow.cmd = c
                c.waiters.extend(old.waiters)
                old.waiters = []
                b.slot[b.slot.index(old)] = c
                b.issued.pop(old.id, None)
            else:
                b.slot.append(c)
            b.issued[c.id] = c
            b.anchor = now            # a command renews the lease's cap
        self.wake()
        w.event.wait(max(0.0, w.t_in + self.timeout_s - self.clock()))
        with self.lock:
            if w.result is not None:
                return 200, w.result
            c = w.cmd
            delivered = c.t_out is not None
            if w in c.waiters:
                c.waiters.remove(w)
            if not c.waiters:       # nobody waits for it any more
                if not delivered and c in b.slot:
                    b.slot.remove(c)
                    b.issued.pop(c.id, None)
                if not c.dropped:
                    c.dropped = True
                    b.ring.append(None)
        log(f"remote {box} {op} -> no-answer"
            + (" (delivered)" if delivered else "") + " after "
            + f"{(self.clock() - w.t_in) * 1000:.0f} ms")
        return 504, {"error": "no-answer", "delivered": delivered}

    def _drop(self, b, c):
        b.issued.pop(c.id, None)

    def _prune(self, b, now):
        for cid in [k for k, c in b.issued.items()
                    if now - c.t_in > ISSUED_KEEP_S]:
            del b.issued[cid]

    def _left(self, b, now):
        if b.last_poll is None:
            return 0.0
        end = min(b.last_poll + LEASE_S, b.anchor + LEASE_CAP_S)
        return max(0.0, end - now)

    def _watch(self, b, now):
        left = self._left(b, now)
        return int(math.ceil(left)) + GRACE_S if left > 0 else 0

    def poll(self, box):
        """GET /boxes/<id>/live: start or renew the lease. -> (status,
        status_at, watching, remote)."""
        with self.lock:
            now = self.clock()
            b = self._b(box)
            running = self._left(b, now) > 0
            if b.last_poll is None or now - b.last_poll > LEASE_S:
                b.anchor = now            # a new look at the box
            b.last_poll = now
            started = not running and self._left(b, now) > 0
            if started:
                b.lease_news = True
            out = (b.status, b.status_at, self._left(b, now) > 0, b.remote)
        if started:
            self.wake()
        return out

    def _held_pct(self, b, now):
        if b.first_wait is None:
            return None
        start = now - HOUR
        while b.segments and b.segments[0][1] < start:
            b.segments.popleft()
        covered = sum(min(e, now) - max(s, start) for s, e in b.segments
                      if e > start)
        if b.held_since is not None:
            covered += now - max(b.held_since, start)
        window = min(HOUR, now - b.first_wait)
        if window <= 0:
            return 100.0 if b.held else 0.0
        return round(min(100.0, 100.0 * covered / window), 1)

    def timing(self, box):
        """GET /boxes/<id>/timing: over the last RING commands."""
        with self.lock:
            now = self.clock()
            b = self._b(box)
            got = [r for r in b.ring if r is not None]
            held = self._held_pct(b, now)

        def pct(xs, p):
            if not xs:
                return None
            xs = sorted(xs)
            return round(xs[min(len(xs) - 1, int(p * len(xs)))])
        return {"n": len(b.ring),
                "p50_ms": pct([r[0] for r in got], 0.5),
                "p95_ms": pct([r[0] for r in got], 0.95),
                "deliver_p50": pct([r[1] for r in got], 0.5),
                "wire_p50": pct([r[2] for r in got], 0.5),
                "box_p50": pct([r[3] for r in got], 0.5),
                "no_answer": sum(1 for r in b.ring if r is None),
                "held_pct": held}

    def forget(self, box):
        """The box was removed: its commands answer no-answer at their
        time, its lease and status go."""
        with self.lock:
            self.boxes.pop(box, None)
