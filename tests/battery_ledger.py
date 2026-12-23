#!/usr/bin/env python3
"""AM-153: a per-charge battery ledger.

The box cannot measure current, so what a charge lasted — and what the box
did with it — is the only battery measurement there is. The ledger rides
on the runtime counter's tracker (tests/battery_runtime.py) and must never
cost what that counter was taught not to: a disk write every minute.

  1. on-battery seconds are split by what the box was doing
  2. a charge closes the period into the history, with derived numbers
  3. a period shorter than a few minutes is dropped, not recorded
  4. the history keeps the last 30
  5. the ledger follows the counter: a period that begins midway is marked,
     a counter reset behind its back closes the old period
  6. under the REAL tracker: one spurious 'plugged' read closes nothing, a
     confirmed charge does — and the ledger reaches the disk only when
     the counter does (plus once per closed period)
  7. the daemon restarts mid-period: only the unflushed minutes are gone,
     and it is a boot only when the box really booted
  8. charged while switched off: closed on the first tick, at the level it
     was last seen on battery
  9. a ledger that fails never reaches the counter; junk on disk is an
     empty ledger
 10. the daemon: what counts as which activity, GET /battery/ledger
 11. the System card shows it, in both languages
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import types
import urllib.request
from http.server import ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
os.environ["VIBB_STATE"] = TMP
os.environ["VIBB_CACHE"] = tempfile.mkdtemp()
os.environ["VIBB_RUN"] = TMP
os.environ["VIBB_LIBRARY"] = os.path.join(TMP, "lib.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(TMP, "api-token")
for k in ("VIBB_BATT_LEDGER", "VIBB_BATT_LEDGER_FILE", "VIBB_BATT_LEDGER_MIN",
          "VIBB_BATT_FLUSH", "VIBB_CHARGE_CONFIRM", "VIBB_CHARGE_RESET_PCT"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.join(REPO, "pi"))

from vibb import battledger as b  # noqa: E402
from vibb import sysinfo as s  # noqa: E402

EMPTY = {"current": None, "history": [], "boot": None}
T0 = 1_800_000_000

# --- 1. accumulation by activity (pure) ----------------------------------
d = EMPTY
plan = [("bt", 100.0), ("bt", 98.0), ("local", 97.0), ("sonos", None),
        ("idle", 95.5), ("bt", 96.0), ("nonsense", 96.0)]
for i, (what, pct) in enumerate(plan):
    before = json.dumps(d, sort_keys=True)
    new = b.tick(d, 60, pct, what, T0 + 60 * i, "boot-a",
                 counter_s=60 * i or None)
    assert json.dumps(d, sort_keys=True) == before, "tick() changed its input"
    d = new
cur = d["current"]
assert cur["by"] == {"bt": 180, "local": 60, "sonos": 60, "idle": 120}, cur
assert cur["on_s"] == 420 == sum(cur["by"].values())
assert cur["start"] == T0 and cur["start_pct"] == 100.0
assert cur["last"] == T0 + 360 and cur["last_pct"] == 96.0
assert cur["min_pct"] == 95.5, "the lowest level, not the last one"
assert cur["boots"] == 1 and "partial" not in cur
print("1. seconds are split by activity; start, last and lowest percent kept OK")

# --- 2. a charge closes the period ---------------------------------------
closed, changed = b.close(d)
assert changed and closed["current"] is None and len(closed["history"]) == 1
done = closed["history"][0]
assert done["end"] == T0 + 360 and done["end_pct"] == 96.0
assert "last" not in done and "last_pct" not in done
assert done["by"] == cur["by"] and done["start_pct"] == 100.0
assert d["current"] is not None, "close() changed its input"
assert b.close(closed) == (closed, False), "a second reset has nothing to close"
long = dict(done, on_s=18240, end_pct=8.0)       # 5 h 04 min, 100 -> 8 %
assert b.derived(long) == {"hours_on": 5.07, "pct_used": 92.0,
                           "pct_per_h": 18.2}, b.derived(long)
assert b.derived(dict(long, start_pct=None))["pct_per_h"] is None
assert b.derived(dict(long, on_s=120))["pct_per_h"] is None, \
    "two minutes is no rate"
print("2. a charge closes the period: end percent, hours, percent per hour OK")

# --- 3. short periods are noise ------------------------------------------
assert b.MIN_PERIOD_S == 300
short = b.tick(EMPTY, 240, 99.0, "idle", T0, "boot-a")
gone, changed = b.close(short)
assert changed and gone["current"] is None and gone["history"] == []
kept, _ = b.close(b.tick(short, 60, 99.0, "idle", T0 + 60, "boot-a", 240))
assert len(kept["history"]) == 1 and kept["history"][0]["on_s"] == 300
print("3. under five minutes on: dropped; five minutes: recorded OK")

# --- 4. the history keeps the last 30 ------------------------------------
d = EMPTY
for n in range(35):
    d = b.tick(d, 600, 100.0, "bt", T0 + n * 1000, "boot-a")
    d, _ = b.close(d)
assert b.MAX_HISTORY == 30 and len(d["history"]) == 30
assert [p["start"] for p in d["history"]] == \
    [T0 + n * 1000 for n in range(5, 35)], "the oldest go first"
print("4. history capped at 30, the oldest dropped OK")

# --- 5. the counter is the truth about where a charge begins --------------
mid = b.tick(EMPTY, 60, 55.0, "bt", T0, "boot-a", counter_s=7200)
assert mid["current"]["partial"] is True and mid["current"]["start_pct"] == 55.0
stale = b.tick(EMPTY, 3600, 80.0, "bt", T0, "boot-a")
fresh = b.tick(stale, 60, 100.0, "idle", T0 + 9000, "boot-b", counter_s=None)
assert len(fresh["history"]) == 1 and fresh["history"][0]["on_s"] == 3600
assert fresh["current"]["on_s"] == 60 and fresh["current"]["start_pct"] == 100.0
assert fresh["current"]["boots"] == 1 and "partial" not in fresh["current"]
print("5. begun midway = partial; a counter back at zero starts a new period OK")


# --- the real tracker, on a scripted PiSugar and a clock we own -----------
class Done(BaseException):
    """The script ran out: leave the tracker's endless loop."""


REAL_TIME, REAL_REPLACE = s.time, os.replace
CLOCK = [1000.0]      # monotonic; well past BATT_FLUSH_S, like a box long up
READ = [None]
ACT = ["idle"]
WRITES = []
RT, LG = "on-battery-runtime.json", "battery-ledger.json"
LED = os.path.join(TMP, LG)
assert b.FILE == LED


def run(ledger, script):
    """One life of the daemon: the tracker thread from its start until the
    process dies. script: one (plugged, percent, activity) per 60 s tick,
    or a function to call between two ticks."""
    it = iter(script)

    def sleep(sec):
        while True:
            try:
                step = next(it)
            except StopIteration:
                raise Done from None
            if not callable(step):
                break
            step()
        plugged, pct, ACT[0] = step
        CLOCK[0] += sec
        READ[0] = {"battery_power_plugged": "true" if plugged else "false",
                   "battery_charging": "false", "battery": str(pct)}

    s.time = types.SimpleNamespace(sleep=sleep, monotonic=lambda: CLOCK[0],
                                   time=REAL_TIME.time)
    s._RUNTIME_MEM = None             # a new process remembers nothing
    try:
        s._battery_runtime_tracker(ledger)
    except Done:
        pass
    finally:
        s.time = REAL_TIME


def replace(src, dst):
    WRITES.append(os.path.basename(dst))
    return REAL_REPLACE(src, dst)


def counter():
    """The runtime counter as it stands on disk."""
    try:
        with open(s.BATT_RUNTIME_FILE) as f:
            return json.load(f)["accum"]
    except OSError:
        return None


def disk():
    with open(LED) as f:
        return json.load(f)


def new_ledger(boot):
    return b.Ledger(activity=lambda: ACT[0], log=LOG.append, boot=boot)


s.pisugar_get = lambda prop: READ[0][prop]
os.replace = replace
LOG = []
led = new_ledger("boot-1")


# --- 6. noise closes nothing, a charge does; no write of its own ----------
def after_noise():
    assert WRITES == [RT, LG, RT, LG], WRITES
    sm = led.summary()
    cur = sm["current"]
    assert sm["history"] == [], "a single 'plugged' read closed the period"
    assert cur["on_s"] == 420 and cur["boots"] == 1 and "partial" not in cur
    assert cur["by"] == {"bt": 180, "local": 60, "sonos": 60, "idle": 120}, cur
    assert cur["start_pct"] == 100.0 and cur["last_pct"] == 98.4
    assert s._RUNTIME_MEM[0] == 420, "ledger and counter count the same seconds"
    assert disk()["current"]["on_s"] == 240 == counter(), \
        "the file holds what the counter's file holds, no more"
    print("6a. one spurious 'plugged' read closes nothing; two flushes of "
          "the counter, two of the ledger OK")


def after_charge():
    assert WRITES == [RT, LG, RT, LG, LG], WRITES   # one more: the close
    sm = led.summary()
    assert sm["current"] is None and len(sm["history"]) == 1
    p = sm["history"][0]
    assert p["on_s"] == 420 and p["start_pct"] == 100.0
    assert p["end_pct"] == 98.4, \
        "it ends at the last level seen ON BATTERY, not the charger's"
    assert p["pct_used"] == 1.6 and p["hours_on"] == 0.12
    assert p["pct_per_h"] == round(1.6 / (420 / 3600), 1)
    assert counter() is None and s._battery_runtime() is None
    assert disk()["history"][0]["on_s"] == 420 and disk()["current"] is None
    assert any("closed" in line for line in LOG), LOG
    print("6b. a confirmed charge closes it into the history, written once OK")


run(led, [(False, 100.0, "bt"),      # flush (the first step always does)
          (False, 99.6, "bt"),
          (False, 99.4, "bt"),
          (False, 98.9, "local"),    # flush: moved a whole percent
          (True, 98.9, "local"),     # ONE 'plugged' read: held, not counted
          (False, 98.7, "sonos"),
          (False, 98.5, "idle"),
          (False, 98.4, "idle"),
          after_noise,
          (True, 98.6, "idle"),      # on the charger: held ...
          (True, 99.5, "idle"),      # ... confirmed: the period closes
          (True, 100.0, "idle"),     # still charging: nothing more to close
          (True, 100.0, "idle"),
          after_charge,
          # --- 7. off the charger; then the daemon dies mid-period --------
          (False, 100.0, "bt"),      # a new period, flushed (5 min since)
          (False, 99.8, "bt"),
          (False, 99.7, "bt")])      # two minutes that never reach the disk
assert WRITES == [RT, LG, RT, LG, LG, RT, LG], WRITES
assert led.summary()["current"]["on_s"] == 180

led = new_ledger("boot-1")           # killed and started again, same boot
cur = led.summary()["current"]
assert cur["on_s"] == 60 == counter(), "exactly the flush window is lost"
assert cur["boots"] == 1 and len(led.summary()["history"]) == 1
run(led, [(False, 99.5, "bt"), (False, 99.4, "local"),
          (False, 98.4, "local")])   # the last one flushes
cur = led.summary()["current"]
assert cur["on_s"] == 240 and cur["by"]["bt"] == 120 and cur["by"]["local"] == 120
assert cur["boots"] == 1, "a restart of the daemon is not a boot"
assert "partial" not in cur and cur["start_pct"] == 100.0
assert disk()["current"]["on_s"] == 240 == counter()

led = new_ledger("boot-2")           # switched off and on again
assert led.summary()["current"]["boots"] == 1, "not before it is seen on battery"
run(led, [(False, 98.0, "idle"), (False, 97.9, "idle"), (False, 96.9, "bt")]
    # ... and played until nearly empty: two hours, half a percent a minute
    + [(False, round(96.5 - 0.5 * i, 1), "bt") for i in range(120)])
cur = led.summary()["current"]
assert cur["boots"] == 2 and cur["on_s"] == 240 + 123 * 60, cur
assert cur["by"] == {"bt": 120 + 121 * 60, "local": 120, "sonos": 0,
                     "idle": 120}, cur
flushed = disk()["current"]
assert flushed["boots"] == 2 and flushed["on_s"] == counter()
assert cur["on_s"] - flushed["on_s"] <= s.BATT_FLUSH_S
print("7. a restart loses only the unflushed minutes; boots are real boots OK")

# --- 8. charged while switched off ----------------------------------------
del WRITES[:]
led = new_ledger("boot-3")
run(led, [(False, 96.0, "idle"),     # ~37 -> 96 across the off time: charged
          (False, 95.8, "bt"),       # the new period begins here
          (False, 95.5, "bt")])
sm = led.summary()
assert len(sm["history"]) == 2, sm["history"]
p = sm["history"][-1]
assert p["on_s"] == flushed["on_s"] and p["boots"] == 2
assert p["end_pct"] == flushed["last_pct"] < 40, \
    "the level it was switched off at — not the 96 % it woke up with"
assert p["min_pct"] == flushed["min_pct"] and p["start_pct"] == 100.0
assert p["by"]["bt"] > 7000 and p["pct_used"] == round(100 - p["end_pct"], 1)
assert sm["current"]["on_s"] == 120 and sm["current"]["start_pct"] == 95.8
assert sm["current"]["boots"] == 1 and "partial" not in sm["current"]
assert WRITES == [LG, RT, LG], WRITES
print("8. a charge across the off time closes the period at its last level OK")


# --- 9. a broken ledger never reaches the counter --------------------------
class Broken:
    def tick(self, *a):
        raise RuntimeError("tick")

    def flush(self):
        raise RuntimeError("flush")

    def charged(self):
        raise RuntimeError("charged")


SAID = []
REAL_LOG, s.log = s.log, SAID.append
before = counter()
run(Broken(), [(False, 95.0, "bt"), (False, 93.9, "bt")])
assert counter() == before + 120, (before, counter())
run(Broken(), [(True, 95.0, "bt"), (True, 95.0, "bt")])
assert counter() is None, "the reset still happened"
assert sum("battery ledger error" in m for m in SAID) == 5, SAID
assert not any("runtime tracker error" in m for m in SAID), SAID
run(None, [(False, 95.0, "bt")])
assert counter() == 60, "and with no ledger at all the tracker is as it was"
s.log, os.replace = REAL_LOG, REAL_REPLACE

for junk in ("", "[]", '{"history": 3}',
             '{"history": [], "current": {"by": 1}}',
             '{"history": [{"start": 1, "on_s": "x", "boots": 1, "by": {}}]}'):
    path = os.path.join(TMP, "junk.json")
    with open(path, "w") as f:
        f.write(junk)
    assert b.Ledger(path).summary() == {"current": None, "history": []}, junk
print("9. a failing ledger is logged and the counter carries on; junk on "
      "disk is an empty ledger OK")

# --- 10. the daemon -------------------------------------------------------
import daemon  # noqa: E402

AUD = [False]
OUT = ["bt"]
daemon._audible_now = lambda: AUD[0]
daemon.current_output = lambda: {"output": OUT[0], "pcm": "x"}
daemon.ORCH.source = "spotify"
assert daemon._battery_activity() == "idle"
AUD[0] = True
assert daemon._battery_activity() == "bt"
OUT[0] = "local"
assert daemon._battery_activity() == "local"
daemon.ORCH.source = "sonos"
assert daemon._battery_activity() == "sonos", "the box is only the remote"
AUD[0] = False
assert daemon._battery_activity() == "idle", "a paused Sonos is the box idling"

srv = ThreadingHTTPServer(("127.0.0.1", 0), daemon.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()


def get(path):
    url = f"http://127.0.0.1:{srv.server_address[1]}{path}"
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.loads(r.read().decode())


assert daemon._BATTLEDGER == [None]
assert get("/battery/ledger") == {"current": None, "history": [],
                                  "disabled": True}
daemon._BATTLEDGER[0] = led
got = get("/battery/ledger")
assert got == led.summary() and sorted(got) == ["current", "history"]
PERIOD = ["start", "start_pct", "on_s", "by", "min_pct", "boots",
          "hours_on", "pct_used", "pct_per_h"]
assert sorted(got["current"]) == sorted(PERIOD + ["last", "last_pct"]), \
    sorted(got["current"])
assert sorted(got["history"][-1]) == sorted(PERIOD + ["end", "end_pct"]), \
    sorted(got["history"][-1])
assert sorted(got["current"]["by"]) == ["bt", "idle", "local", "sonos"]
assert all(isinstance(v, int) for v in got["history"][-1]["by"].values())
daemon._BATTLEDGER[0] = None
srv.shutdown()

src = open(os.path.join(REPO, "pi", "daemon.py")).read()
main = src[src.index("\ndef main():"):]
assert "target=_battery_runtime_tracker," in main and \
    "args=(_battledger_start(),)" in main, "the tracker carries the ledger"
os.environ["VIBB_BATT_LEDGER"] = "0"
assert daemon._battledger_start() is None and daemon._BATTLEDGER == [None]
del os.environ["VIBB_BATT_LEDGER"]
print("10. bt / local / sonos / idle are told apart; GET /battery/ledger OK")

# --- 11. the System card --------------------------------------------------
# the block of loadSystem() that turns the ledger into rows, run under node
app = open(os.path.join(REPO, "pi", "web", "app.js"), encoding="utf-8").read()
start = app.index('const bl = await api("/battery/ledger");')
block = app[start:app.index("} catch (e)", start)]
# the rows' words live in helpers shared with the server's box facts
# (2026-12-23): take them along
for fn in ("function chargeDur(", "function chargeRows("):
    _f = app[app.index(fn):]
    block = _f[:_f.index("\n}\n") + 3] + block
HIST = [{"on_s": 600, "start_pct": 100.0, "end_pct": 97.0,
         "by": {"bt": 0, "local": 0, "sonos": 0, "idle": 600}},
        {"on_s": 18240, "start_pct": 100.0, "end_pct": 8.2,
         "by": {"bt": 15000, "local": 1200, "sonos": 59, "idle": 1981}}]
CASES = {
    "full": {"current": {"on_s": 11400, "start_pct": 100.0, "last_pct": 62.3,
                         "by": {"bt": 9000, "local": 0, "sonos": 0,
                                "idle": 2400}}, "history": HIST},
    "charging": {"current": None, "history": HIST[:1]},
    "new": {"current": {"on_s": 59, "start_pct": None, "last_pct": None,
                        "by": {}}, "history": []},
    "off": {"current": None, "history": [], "disabled": True},
}
JS = r"""
globalThis.navigator = { language: "en" };
const i18n = require(process.env.I18N);
i18n.setLang(process.env.VIBB_LANG);
const T = i18n.T;
(async () => {
  const out = {};
  for (const [name, ledger] of Object.entries(JSON.parse(process.env.CASES))) {
    const rows = [];
    const api = async () => ledger;
    """ + block + r"""
    out[name] = rows;
  }
  console.log(JSON.stringify(out));
})();
"""


def card(lang):
    r = subprocess.run(
        ["node", "-e", JS], capture_output=True, text=True, timeout=60,
        env=dict(os.environ, VIBB_LANG=lang, CASES=json.dumps(CASES),
                 I18N=os.path.join(REPO, "pi", "web", "i18n.js")))
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


en, no = card("en"), card("no")
assert en["full"] == [
    ["This charge", "3 h 10 min on, 100 → 62 %"],
    ["Last charge",
     "5 h 4 min (Bluetooth 4 h 10 min, Built-in 20 min), 100 → 8 %"],
], en["full"]
assert no["full"] == [
    ["Denne ladingen", "3 t 10 min på, 100 → 62 %"],
    ["Forrige lading",
     "5 t 4 min (Bluetooth 4 t 10 min, Boksen 20 min), 100 → 8 %"],
], no["full"]
assert en["charging"] == [["Last charge", "10 min, 100 → 97 %"]], en["charging"]
assert en["new"] == [["This charge", "0 min on"]], en["new"]
assert en["off"] == [] and no["off"] == []
print("11. the System card: this charge and the last one, in both languages OK")

# --- 12. switched off properly: the unflushed minutes are written ---------
os.replace = replace
s.pisugar_get = lambda prop: READ[0][prop]
led = new_ledger("boot-9")
run(led, [(True, 100.0, "idle"), (True, 100.0, "idle"),   # a clean slate
          (False, 100.0, "bt"),      # flushed
          (False, 99.8, "bt"),
          (False, 99.7, "bt")])      # two minutes still only in memory
assert counter() == 60 and disk()["current"]["on_s"] == 60
del WRITES[:]
s.flush_runtime(led)                 # what SIGTERM does
assert WRITES == [RT, LG], WRITES
assert counter() == 180 == disk()["current"]["on_s"], (counter(), disk())
assert disk()["current"]["last_pct"] == 99.7
del WRITES[:]
s.flush_runtime(led)
assert WRITES == [RT], "nothing new: the ledger is not written twice"
# on the charger there is no counter to write, and none is made
run(led, [(True, 99.9, "idle"), (True, 100.0, "idle")])
assert counter() is None
del WRITES[:]
s.flush_runtime(led)
assert RT not in WRITES and counter() is None, WRITES
# a ledger that fails does not stop the counter's own write, and nothing
# escapes into the signal handler
run(led, [(False, 100.0, "bt"), (False, 99.9, "bt")])


class Broken:
    def flush(self):
        raise RuntimeError("no")


s.flush_runtime(Broken())
assert counter() == 120, counter()
s.flush_runtime(None)                # switched off: only the counter
import inspect  # noqa: E402
term = inspect.getsource(daemon._on_term)
assert "flush_runtime(_BATTLEDGER[0])" in term, "SIGTERM must flush both"
print("12. a clean shutdown writes the minutes since the last flush OK")

print("\nall battery_ledger checks passed")
