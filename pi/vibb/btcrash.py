"""A lasting record of Bluetooth controller crashes (AM-149).

The BCM43430's `hci0: hardware error` has been chased for months through
journals that rotate away within hours, on two boxes whose use differs —
"the daughter's never crashes" could not be told from "the daughter's is
used less". This keeps the two numbers that settle it, on disk, across
reboots and reinstalls:

    bt-crashes.json   {"events": [...], "bt_play_s": N, "since": ts}

    events      one per crash EPISODE: a death loop of 56 errors two
                seconds apart is one episode with n=56, not 56 crashes
    bt_play_s   seconds of audio actually played over a Bluetooth
                speaker — the denominator; each event carries the value
                at its moment, so "hours of Bluetooth between crashes"
                falls out directly

The source is the kernel log, followed live (`journalctl -k -b -f`): the
kernel has no counter for either signature, and the daemon's healer only
looks when someone presses play — a crash the chip recovers from by
itself never passed through it. Reading the whole boot first also catches
a crash from before the daemon was up; those get no context (it would
describe the box now, not then).

Nothing here touches the radio or the audio path.
"""
import json
import os
import re
import subprocess
import threading
import time

from vibb.paths import STATE_DIR

FILE = os.environ.get("VIBB_BT_CRASH_FILE",
                      os.path.join(STATE_DIR, "bt-crashes.json"))
MAX_EVENTS = 500
# lines this close together are one episode (the death loop runs at ~2 s;
# a healed controller that crashes again a few minutes later is a new one)
EPISODE_GAP_S = float(os.environ.get("VIBB_BT_CRASH_GAP", "60"))
# a line older than this when we read it came from the boot's backlog
LATE_S = 30.0
TICK_S = float(os.environ.get("VIBB_BT_CRASH_TICK", "60"))
FLUSH_S = float(os.environ.get("VIBB_BT_CRASH_FLUSH", "300"))

# "1733300000.123456 zero2 kernel: Bluetooth: hci0: hardware error 0x00"
_LINE = re.compile(r"^(\d+(?:\.\d+)?)\s+\S+\s+kernel:\s+(.*)$")
_KINDS = (
    ("hardware_error", re.compile(r"hci0: hardware error", re.I)),
    # the command path is dead while data still flows — the wedge only a
    # re-probe cures (three of these is the healer's own threshold)
    ("cmd_timeout", re.compile(r"hci0: command 0x[0-9a-f]+ tx timeout", re.I)),
)


def parse_line(line):
    """A `journalctl -k -o short-unix` line -> (ts, kind) or None."""
    m = _LINE.match(line.strip())
    if not m:
        return None
    for kind, rx in _KINDS:
        if rx.search(m.group(2)):
            return float(m.group(1)), kind
    return None


class Recorder:
    def __init__(self, path=FILE, context=None, log=None):
        self.path = path
        self.context = context or (lambda: {})
        self.log = log or (lambda s: None)
        self.lock = threading.Lock()
        self.data = self._load()
        self._dirty_play = 0.0     # bt seconds not yet on disk
        self._last_flush = time.monotonic()

    def _load(self):
        try:
            with open(self.path) as f:
                d = json.load(f)
            if isinstance(d, dict) and isinstance(d.get("events"), list):
                d.setdefault("bt_play_s", 0)
                d.setdefault("since", time.time())
                return d
        except (OSError, ValueError):
            pass
        return {"events": [], "bt_play_s": 0, "since": time.time()}

    def _save(self):
        tmp = self.path + ".tmp"
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            with open(tmp, "w") as f:
                json.dump(self.data, f, indent=1)
                f.flush()
                os.fsync(f.fileno())     # a crash log must survive the
            os.replace(tmp, self.path)   # hard power-off that often follows
        except OSError as e:
            self.log(f"bt crash log: cannot write {self.path}: {e!r}")
        self._dirty_play = 0.0
        self._last_flush = time.monotonic()

    def feed(self, ts, kind, now=None):
        """One kernel line. Returns "new" | "more" | "old"."""
        now = time.time() if now is None else now
        with self.lock:
            ev = self.data["events"]
            newest = max((e.get("last", 0) for e in ev), default=0)
            if ts <= newest:
                return "old"          # the boot backlog, read once already
            last = ev[-1] if ev else None
            if last and ts - last.get("last", 0) <= EPISODE_GAP_S:
                last["last"] = ts
                last["n"] = last.get("n", 1) + 1
                kinds = last.setdefault("kinds", {})
                kinds[kind] = kinds.get(kind, 0) + 1
                # a loop logs every 2 s: one write per 15 s is plenty
                if time.monotonic() - self._last_flush > 15:
                    self._save()
                return "more"
            late = now - ts > LATE_S
            ctx = None
            if not late:
                try:
                    ctx = self.context()
                except Exception as e:
                    ctx = {"error": repr(e)}
            ev.append({"at": ts, "last": ts, "n": 1, "kinds": {kind: 1},
                       "kind": kind, "bt_play_s": int(self.data["bt_play_s"]),
                       "late": late, "ctx": ctx})
            del ev[:-MAX_EVENTS]
            self._save()
            self.log(f"bt crash log: {kind} recorded "
                     f"(#{len(ev)}, {self.data['bt_play_s'] / 3600:.1f} h of "
                     f"Bluetooth playback so far)"
                     + (" — from the boot backlog" if late else ""))
            return "new"

    def played(self, seconds):
        """`seconds` more of audio went out over a Bluetooth speaker."""
        with self.lock:
            self.data["bt_play_s"] += seconds
            self._dirty_play += seconds
            if time.monotonic() - self._last_flush >= FLUSH_S:
                self._save()

    def flush(self):
        with self.lock:
            if self._dirty_play or self.data["events"]:
                self._save()

    def summary(self):
        with self.lock:
            ev = list(self.data["events"])
            hours = self.data["bt_play_s"] / 3600.0
            return {"events": ev[-50:], "count": len(ev),
                    "bt_play_s": int(self.data["bt_play_s"]),
                    "since": self.data["since"],
                    "per_100h": (round(len(ev) * 100.0 / hours, 1)
                                 if hours >= 1 else None)}


def follow(rec, stop=None, cmd=None):
    """Feed the recorder from the kernel log, forever. Restarts the reader
    when it dies; gives up for good only when there is no journalctl."""
    cmd = cmd or ["journalctl", "-k", "-b", "-f", "-o", "short-unix",
                  "--no-pager"]
    backoff = 5.0
    while not (stop and stop.is_set()):
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, text=True,
                                 errors="replace")
        except FileNotFoundError:
            rec.log("bt crash log: no journalctl here — not recording")
            return
        except OSError as e:
            rec.log(f"bt crash log: cannot read the kernel log: {e!r}")
            time.sleep(backoff)
            backoff = min(backoff * 2, 300.0)
            continue
        t0 = time.monotonic()
        try:
            for line in p.stdout:
                hit = parse_line(line)
                if hit:
                    rec.feed(*hit)
                if stop and stop.is_set():
                    break
        finally:
            try:
                p.kill()
                p.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
        if stop and stop.is_set():
            return
        if time.monotonic() - t0 > 60:
            backoff = 5.0
        time.sleep(backoff)
        backoff = min(backoff * 2, 300.0)


def count_playback(rec, on_bt, stop=None, tick=None):
    """Every tick: was audio going out over Bluetooth? Then it counts."""
    tick = TICK_S if tick is None else tick
    while not (stop and stop.is_set()):
        t0 = time.monotonic()
        if stop:
            stop.wait(tick)
        else:
            time.sleep(tick)
        try:
            if on_bt():
                rec.played(time.monotonic() - t0)
        except Exception:
            pass
