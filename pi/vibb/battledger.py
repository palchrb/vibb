"""A per-charge battery ledger (AM-153).

The PiSugar 3 has no current sensor, so the only honest battery number is
how long a charge lasted and what the box was doing meanwhile. There was
exactly one such measurement (5 h 04 min of Bluetooth playback on the
1200 mAh cell), taken by hand. This keeps one for every charge, on disk:

    battery-ledger.json   {"current": {...} | null, "history": [...],
                           "boot": id}

    current   the charge period the box is in: from the runtime counter's
              reset (= charged, sysinfo._battery_runtime_tracker) until
              the next one; null on the charger
    history   the last MAX_HISTORY closed periods, oldest first

A period:

    start, start_pct   wall clock and percent at its first tick on battery
    on_s               powered-on seconds (off time is not usage)
    by                 the same seconds by what the box was doing:
                       bt / local / sonos = playing over a Bluetooth
                       speaker / on its own speaker / on Sonos (the box is
                       only the remote); idle = on, nothing playing
    last, last_pct     its newest tick (end, end_pct once closed)
    min_pct            the lowest percent seen
    boots              how many boots it spans
    partial            only when the ledger first saw the charge midway
                       (installed onto a box already off the charger)

The runtime tracker drives it: its 60 s tick is the clock, its reset
closes the period, and its flush is the only moment this reaches the disk
(plus once when a period closes) — the ledger adds no write of its own
between two of the counter's. A hard power cut loses what the counter
loses: the minutes since that flush.

The decisions (tick, close, derived) are pure; Ledger is the file and the
lock around them.
"""
import json
import os
import threading
import time

from vibb.paths import STATE_DIR

FILE = os.environ.get("VIBB_BATT_LEDGER_FILE",
                      os.path.join(STATE_DIR, "battery-ledger.json"))
MAX_HISTORY = 30
# a period with less powered-on time than this is noise (off the charger
# for a moment, a boot between two charges) — never written to history
MIN_PERIOD_S = float(os.environ.get("VIBB_BATT_LEDGER_MIN", "300"))
ACTIVITIES = ("bt", "local", "sonos", "idle")


def tick(data, delta, pct, activity, now, boot, counter_s=None,
         min_s=None):
    """`delta` more seconds on battery, spent on `activity` (pure).

    `counter_s` is the runtime counter BEFORE this tick. The counter is
    the truth about where a charge begins: starting from nothing while
    the ledger still holds a period means it was reset behind our back
    (a restored backup, the ledger switched off for a while) — that
    period is closed first. And a period that begins while the counter
    is already running is one we only saw the tail of: `partial`."""
    if data.get("current") and not counter_s:
        data, _ = close(data, min_s)
    cur = data.get("current")
    if cur:
        cur = dict(cur, by=dict(cur["by"]))
        if data.get("boot") != boot:
            cur["boots"] += 1
    else:
        cur = {"start": int(now), "start_pct": pct, "on_s": 0,
               "by": dict.fromkeys(ACTIVITIES, 0), "last": int(now),
               "last_pct": pct, "min_pct": pct, "boots": 1}
        if counter_s:
            cur["partial"] = True
    if activity not in ACTIVITIES:
        activity = "idle"
    cur["on_s"] = round(cur["on_s"] + delta, 1)
    cur["by"][activity] = round(cur["by"].get(activity, 0) + delta, 1)
    cur["last"] = int(now)
    if pct is not None:   # a missed read keeps the last known level
        if cur.get("start_pct") is None:
            cur["start_pct"] = pct
        cur["last_pct"] = pct
        cur["min_pct"] = (pct if cur.get("min_pct") is None
                          else min(cur["min_pct"], pct))
    return {"current": cur, "history": data.get("history") or [],
            "boot": boot}


def close(data, min_s=None):
    """The counter was reset: the box is charging, or was charged while
    off (pure). Returns (ledger, changed). The period ends where it was
    last seen on battery — not now, which is the charger's reading."""
    cur = data.get("current")
    if not cur:
        return data, False
    hist = list(data.get("history") or [])
    if cur["on_s"] >= (MIN_PERIOD_S if min_s is None else min_s):
        done = dict(cur)
        done["end"] = done.pop("last", None)
        done["end_pct"] = done.pop("last_pct", None)
        hist.append(done)
    return {"current": None, "history": hist[-MAX_HISTORY:],
            "boot": data.get("boot")}, True


def derived(p):
    """Hours on, percent used and percent per hour for one period (pure).
    The rate is None until the period is long enough to mean anything."""
    end = p.get("end_pct", p.get("last_pct"))
    used = (round(p["start_pct"] - end, 1)
            if p.get("start_pct") is not None and end is not None else None)
    hours = p["on_s"] / 3600.0
    return {"hours_on": round(hours, 2), "pct_used": used,
            "pct_per_h": (round(used / hours, 1)
                          if used is not None and p["on_s"] >= MIN_PERIOD_S
                          and hours > 0 else None)}


def _view(p):
    out = dict(p, on_s=int(round(p["on_s"])),
               by={a: int(round(p["by"].get(a, 0))) for a in ACTIVITIES})
    out.update(derived(p))
    return out


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_period(p):
    return (isinstance(p, dict) and isinstance(p.get("by"), dict)
            and all(_num(p.get(k)) for k in ("start", "on_s", "boots"))
            and all(_num(v) for v in p["by"].values())
            and all(p.get(k) is None or _num(p.get(k))
                    for k in ("start_pct", "last_pct", "end_pct", "min_pct")))


def boot_id():
    """This boot, so that a restart of the daemon is not counted as one."""
    try:
        with open("/proc/sys/kernel/random/boot_id") as f:
            return f.read().strip() or None
    except OSError:
        return None


class Ledger:
    def __init__(self, path=FILE, activity=None, log=None, boot=None):
        self.path = path
        self.activity = activity or (lambda: "idle")
        self.log = log or (lambda s: None)
        # no kernel id to read: then every start of the daemon counts
        self.boot = boot or boot_id() or f"start-{time.time():.0f}"
        self.lock = threading.Lock()
        self.data = self._load()
        self._dirty = False

    def _load(self):
        try:
            with open(self.path) as f:
                d = json.load(f)
            cur, hist = d.get("current"), d.get("history")
            if (isinstance(hist, list) and all(map(_is_period, hist))
                    and (cur is None or _is_period(cur))):
                return {"current": cur, "history": hist[-MAX_HISTORY:],
                        "boot": d.get("boot")}
        except (OSError, ValueError, AttributeError):
            pass
        return {"current": None, "history": [], "boot": None}

    def _save(self, sync=False):
        tmp = self.path + ".tmp"
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            with open(tmp, "w") as f:
                json.dump(self.data, f, indent=1)
                if sync:              # a finished period is the whole
                    f.flush()         # point: once per charge, for sure
                    os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except OSError as e:
            self.log(f"battery ledger: cannot write {self.path}: {e!r}")
        self._dirty = False

    def tick(self, delta, pct, counter_s=None, now=None):
        """The tracker counted `delta` seconds on battery. Memory only."""
        try:
            what = self.activity()
        except Exception:
            what = "idle"
        now = time.time() if now is None else now
        with self.lock:
            self.data = tick(self.data, delta, pct, what, now, self.boot,
                             counter_s)
            self._dirty = True

    def charged(self):
        """The tracker reset its counter: close the period, once."""
        with self.lock:
            cur = self.data.get("current")
            self.data, changed = close(self.data)
            if not changed:
                return
            self._save(sync=True)
        self.log(f"battery ledger: a charge period closed after "
                 f"{cur['on_s'] / 3600:.2f} h on, {cur.get('start_pct')} -> "
                 f"{cur.get('last_pct')} %"
                 + ("" if cur["on_s"] >= MIN_PERIOD_S
                    else " — too short, not kept"))

    def flush(self):
        """The tracker just wrote its counter: ours goes with it."""
        with self.lock:
            if self._dirty:
                self._save()

    def summary(self):
        with self.lock:
            cur = self.data.get("current")
            hist = list(self.data.get("history") or [])
        return {"current": _view(cur) if cur else None,
                "history": [_view(p) for p in hist]}
