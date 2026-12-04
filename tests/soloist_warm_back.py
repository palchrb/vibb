#!/usr/bin/env python3
"""AM-157 — the warm pass walks BACK to the rows behind the row a context
landed on.

`play uri=<show>` does not start a show at its first row. The Zero's AM-148
line (2026-12-04): both shows landed on their LAST row, the listing was a
window (previous not empty), 2 and 1 rows behind unwarmed — and a pass that
only knows `skip_next` ended "partial", every time. Now, where the forward
walk met the context's end, the pass steps back: `seek 0` + `skip_prev` a
step, a dwell on every wanted row.

What is NOT known from the box: how far `skip_prev` reaches (Soloist shows
10 rows of history, AM-59). So the walk is backwards only, every step must
land on an earlier row of the remembered order, and where one does not the
pass says so in one line and ends "partial" as before. The fake's knobs for
that: FAKE.prev_floor (skip_prev goes no further back) and FAKE.mute_prev
(skip_prev is never answered).

  K1 the line's two forms, straight from soloistd.warm_back_line
  K2 Engine._warm_back against a scripted engine (no child, no socket):
     the commands it sends, the rows it dwells on, the look before the first
     remembered row, every way it stops, the caps, an abort between steps
  B1 the pass against the shared fake Soloist, `play` landing on the last
     row of a list the box has never seen: back to the list's real first
     row, every row warmed, "done" with the bookkeeping of a forward pass
  B2 a walk back that cannot move / moves one row and no further / is never
     answered: one line each, "partial", one skip_prev — and the same list
     ends "done" as soon as skip_prev works
  B3 the kid presses play during the walk back: aborted, child restored
  B4 a playlist that starts at its first row: the very commands it always
     sent, not a seek, not a skip_prev, not a line
"""
import json
import os
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tests"))
sys.path.insert(0, os.path.join(REPO, "pi"))
from soloist_fakes import (CTX, TRACKS, FAKE, PREV_CAP, start_sidecar, get, post,  # noqa: E402
                           wait_state, install_pw_dump)

os.environ["VIBB_STATE"] = tempfile.mkdtemp()     # importing soloistd reads its stores
import soloistd as s  # noqa: E402

SHOW = "spotify:show:x"

# ---- K1: the line -------------------------------------------------------------
order = [f"s:{i}" for i in range(9)]
assert s.warm_back_line(SHOW, order, "s:8", "s:0", 8, 2, 0, None) == \
    "warm: spotify:show:x: walked back 8 steps from row 9/9 to row 1/9, 2 rows warmed"
assert s.warm_back_line(SHOW, order, "s:8", "s:3", 5, 1, 2, "skip_prev did not move") == \
    ("warm: spotify:show:x: walk back stopped at s:3 (row 4/9) after 5 steps: "
     "skip_prev did not move — 2 rows behind unwarmed")
print("K1. the line: a walk that got there, a walk that had to stop OK")


# ---- K2: the walk itself, against a scripted engine -------------------------------
class Eng(s.Engine):
    """A context of rows c0..cN-1 behind a scripted `cmd`; the queue shows
    `cap` rows of history, skip_prev reaches down to `floor`."""
    def __init__(self, n=9, at=None, cap=10, floor=0):
        self.lock = threading.Lock()
        self.mirror_lock = threading.Lock()
        self._warm_abort = threading.Event()
        self.ctx = [f"c{i}" for i in range(n)]
        self.i = n - 1 if at is None else at
        self.cap, self.floor = cap, floor
        self.pb = {"item": {"uri": self.ctx[self.i]}}
        self.orders, self.meta, self.warm = {}, {}, {"n": 0, "idx": 0}
        self.sent, self.dwelled, self.verdicts = [], [], {}
        self.answer, self.jump, self.abort_after = True, None, None

    def mark(self):
        return 0

    def cmd(self, command, **kw):
        self.sent.append(command)
        if self.abort_after is not None and len(self.sent) >= self.abort_after:
            self._warm_abort.set()
        if command == "skip_prev":
            if not self.answer:
                return False, {"type": "error", "message": "timeout"}
            if self.jump is not None:
                self.i = self.jump
            elif self.i > self.floor:
                self.i -= 1
            self.pb["item"] = {"uri": self.ctx[self.i]}
        return True, {}

    def wait_event(self, etype, timeout, since=None, pred=None):
        return {"type": etype}

    def _check(self, gen):
        if self._warm_abort.is_set():
            raise s.WarmAborted("abort")

    def _cache_files(self):
        return {}

    def _dwell(self, gen, duration_ms, before):
        cur = self.pb["item"]["uri"]
        self.dwelled.append(cur)
        return self.verdicts.get(cur, "fetched")

    def _ledger_save(self):
        pass

    def _queue_rows(self):
        self.sent.append("get_queue")
        rows = self.ctx[max(0, self.i - self.cap):]
        return [{"uri": u, "track": {"uri": u, "name": u}} for u in rows], self.i == 0


def walk(eng, order, warmed, land=None, items=0, stalls=0):
    """Run _warm_back the way _warm_one does; returns (ledger row, order,
    result, the lines it logged)."""
    e = {"warmed": list(warmed), "unavailable": []}
    order = list(order)
    eng.orders[SHOW] = {"uri": SHOW, "tracks": list(order), "complete": False}
    lines, keep = [], s.log
    s.log = lines.append
    try:
        res = eng._warm_back(SHOW, e, 0, order, land or eng.ctx[eng.i], items, stalls)
    finally:
        s.log = keep
    return e, order, res, lines


C = [f"c{i}" for i in range(9)]

# a list that began at its first row and was walked to its end: nothing at all
eng = Eng()
e, order, res, lines = walk(eng, C, C[:3], land="c0")
assert res == (0, None) and eng.sent == [] and lines == [], (res, eng.sent, lines)
# ... and nothing either when every row behind the landing row is warm
eng = Eng()
e, order, res, lines = walk(eng, C, C)
assert res == (0, None) and eng.sent == [] and lines == [], (res, eng.sent, lines)

# the Zero's first show: landed on row 9/9, rows 3 and 4 behind it unwarmed.
# Six steps back, a dwell on those two only, and it stops on the earlier one.
eng = Eng()
e, order, res, lines = walk(eng, C, [u for u in C if u not in ("c2", "c3")])
assert eng.sent == ["seek", "skip_prev"] * 6, eng.sent
assert eng.dwelled == ["c3", "c2"] and res == (2, None), (eng.dwelled, res)
assert sorted(e["warmed"]) == C and order == C, e
assert lines[-1] == f"warm: {SHOW}: walked back 6 steps from row 9/9 to row 3/9, 2 rows warmed", lines
assert "skip_next" not in eng.sent and "play" not in eng.sent, "backwards only, no restart"

# the second show: 2 rows, landed on the second, the first unwarmed. One step;
# standing on the FIRST remembered row it asks what lies before: nothing.
eng = Eng(n=2)
e, order, res, lines = walk(eng, C[:2], ["c1"])
assert eng.sent == ["seek", "skip_prev", "get_queue"], eng.sent
assert e["warmed"] == ["c1", "c0"] and order == C[:2], (e, order)
assert lines == ["warm: c0: fetched",
                 f"warm: {SHOW}: walked back 1 steps from row 2/2 to row 1/2, 1 rows warmed"], lines

# the walk began mid-list (landed on row 5, the forward walk went on to row 9):
# back past the rows it already stood on without a dwell, then the rows behind
eng = Eng()
e, order, res, lines = walk(eng, C, C[4:], land="c4")
assert eng.dwelled == ["c3", "c2", "c1", "c0"], eng.dwelled
assert eng.sent == ["seek", "skip_prev"] * 8 + ["get_queue"], eng.sent
# a row AFTER the landing row that the forward walk left unwarmed is not this
# walk's business (it stood there, or Soloist would not play it)
eng = Eng()
e, order, res, lines = walk(eng, C, ["c4", "c5", "c7", "c8"], land="c4")
assert eng.dwelled == ["c3", "c2", "c1", "c0"] and "c6" not in e["warmed"], (eng.dwelled, e)

# a list longer than the window it was remembered from: 9 rows, 3 rows of
# history, landed on the last -> the order is c5..c8. On its first row the
# queue shows c2..c4 before it: they go in FRONT, the walk goes on, and
# again, down to the list's real first row — where the queue shows nothing
# before it, and the walk is over
eng = Eng(cap=3)
e, order, res, lines = walk(eng, C[5:], ["c8"])
assert order == C and eng.orders[SHOW]["tracks"] == C, order
assert eng.dwelled == C[-2::-1] and sorted(e["warmed"]) == C, eng.dwelled
assert eng.sent.count("skip_prev") == 8 and eng.sent.count("get_queue") == 3, eng.sent
assert e["complete"] is False and eng.orders[SHOW]["complete"] is False, "found rows: not complete until the caller says so"
assert [l for l in lines if "before the first" in l] == [
    f"warm: {SHOW}: 3 rows before the first remembered row",
    f"warm: {SHOW}: 2 rows before the first remembered row"], lines
assert lines[-1] == f"warm: {SHOW}: walked back 8 steps from row 9/9 to row 1/9, 8 rows warmed", lines
assert eng.warm["n"] == 5, f"the five found rows are added to the pass's count: {eng.warm}"
assert set(eng.meta) == set(C[:5]), "the rows it found have their metadata"

# skip_prev does not move (the first row of what it can reach): ONE step
# tried, one line, the rows stay unwarmed for the caller's "partial"
eng = Eng(floor=8)
e, order, res, lines = walk(eng, C, [u for u in C if u not in ("c2", "c3")])
assert eng.sent == ["seek", "skip_prev"] and eng.dwelled == [] and res == (0, None), (eng.sent, res)
assert lines == [f"warm: {SHOW}: walk back stopped at c8 (row 9/9) after 0 steps: "
                 "skip_prev did not move — 2 rows behind unwarmed"], lines
# ... or reaches part of the way: what it reached is warmed, the rest counted
eng = Eng(floor=3)
e, order, res, lines = walk(eng, C, ["c8"])
assert eng.dwelled == ["c7", "c6", "c5", "c4", "c3"] and eng.sent.count("skip_prev") == 6, eng.sent
assert lines[-1] == (f"warm: {SHOW}: walk back stopped at c3 (row 4/9) after 5 steps: "
                     "skip_prev did not move — 3 rows behind unwarmed"), lines
# skip_prev is never answered
eng = Eng()
eng.answer = False
e, order, res, lines = walk(eng, C, ["c8"])
assert eng.sent == ["seek", "skip_prev"] and eng.dwelled == [], eng.sent
assert lines == [f"warm: {SHOW}: walk back stopped at c8 (row 9/9) after 0 steps: "
                 "skip_prev was not answered — 8 rows behind unwarmed"], lines
# skip_prev lands somewhere that is not an earlier row (a later one, or a row
# the order does not hold): never followed
for jump, name in ((8, "c8"), (9, "cX")):
    eng = Eng(at=6)
    eng.ctx.append("cX")
    eng.jump = jump
    e, order, res, lines = walk(eng, C, ["c6", "c7", "c8"])
    assert eng.sent == ["seek", "skip_prev"] and eng.dwelled == [], eng.sent
    assert lines == [f"warm: {SHOW}: walk back stopped at c6 (row 7/9) after 0 steps: "
                     f"skip_prev landed on {name}, not on an earlier row — 6 rows behind unwarmed"], lines

# the caps: steps, seconds of stepping, the pass's item budget
keep = s.WARM_BACK_MAX_SKIPS
s.WARM_BACK_MAX_SKIPS = 3
eng = Eng()
e, order, res, lines = walk(eng, C, C[4:])
s.WARM_BACK_MAX_SKIPS = keep
assert eng.sent.count("skip_prev") == 3 and eng.dwelled == [], eng.sent
assert lines == [f"warm: {SHOW}: walk back stopped at c5 (row 6/9) after 3 steps: "
                 "3 steps is the cap — 4 rows behind unwarmed"], lines
keep = s.WARM_BACK_MAX_S
s.WARM_BACK_MAX_S = 0.0
eng = Eng()
e, order, res, lines = walk(eng, C, ["c8"])
s.WARM_BACK_MAX_S = keep
assert eng.sent == [] and "0s of stepping is the cap — 8 rows behind unwarmed" in lines[0], (eng.sent, lines)
eng = Eng()
e, order, res, lines = walk(eng, C, ["c8"], items=s.WARM_PASS_MAX_ITEMS - 2)
assert eng.dwelled == ["c7", "c6"] and res == (s.WARM_PASS_MAX_ITEMS, None), (eng.dwelled, res)
assert lines[-1] == (f"warm: {SHOW}: walk back stopped at c6 (row 7/9) after 2 steps: "
                     "the pass's item budget is spent — 6 rows behind unwarmed"), lines

# three stalled dwells in a row end it as the forward walk does
eng = Eng()
eng.verdicts = {u: "stalled" for u in C}
e, order, res, lines = walk(eng, C, ["c8"])
assert res == (3, "stalled") and e["warmed"] == ["c8"] and eng.sent.count("skip_prev") == 3, (res, e, eng.sent)
# ... one stalled row is passed, never stood on twice
eng = Eng()
eng.verdicts = {"c5": "stalled"}
e, order, res, lines = walk(eng, C, ["c8"])
assert eng.dwelled == C[-2::-1] and "c5" not in e["warmed"] and len(e["warmed"]) == 8, (eng.dwelled, e)

# an abort (the kid presses play, AM-65) is seen before the next command
eng = Eng()
eng.abort_after = 4                        # set while the second skip_prev is sent
try:
    walk(eng, C, ["c8"])
    raise SystemExit("an abort must end the walk")
except s.WarmAborted:
    pass
assert eng.sent == ["seek", "skip_prev"] * 2, f"not one command after the abort: {eng.sent}"
eng = Eng()
eng._warm_abort.set()                      # ... or before the first
try:
    walk(eng, C, ["c8"])
    raise SystemExit("an abort must end the walk")
except s.WarmAborted:
    pass
assert eng.sent == [], eng.sent
print("K2. the walk: seek+skip_prev per step, dwell on wanted rows only, rows before the first "
      "remembered one, every stop is one line, caps, stalls, abort OK")


# ---- the pass against the fake Soloist ------------------------------------------------
def health(base):
    return get(base, "/soloist/health")[1]


def wait_for(base, pred, timeout, what):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        h = health(base)
        if pred(h):
            return h
        time.sleep(0.1)
    raise AssertionError(f"{what}: {health(base)}")


def fresh_fake(mode="fast", lands=0):
    FAKE.status, FAKE.context, FAKE.idx = "idle", None, 0
    FAKE.fetch_mode = mode
    FAKE.play_lands, FAKE.prev_floor, FAKE.mute_prev = lands, 0, False
    FAKE.received.clear()


def ledger_of(data):
    return json.load(open(os.path.join(data, "vibb", "ledger.json")))[CTX]


def names(msgs):
    return [m["command"] for m in msgs]


LAST = TRACKS[-1]
N = len(TRACKS)
assert PREV_CAP == 2 and N == 6, "the numbers below are for a 6-row list seen through 2 rows of history"

# ---- B1: a list never seen before, `play` lands on its last row ----------------------
fresh_fake(lands=N - 1)
install_pw_dump("follow", null=True)
p, base, data = start_sidecar()
wait_state(base, "ok")
gen0 = health(base)["gen"]
try:
    FAKE.received.clear()
    code, r = post(base, "/cache/download", {"uri": CTX})
    assert code == 202, (code, r)
    h = wait_for(base, lambda h: h["warming"] is None and h["warm_last"], 90, "the pass")
    logtxt = open(p.logpath).read()
    assert h["warm_last"]["result"] == "done", h["warm_last"]
    # the forward walk stood on the last row and met the end; then back, one
    # seek 0 + skip_prev per row, never forward again, never a second `play uri`
    cmds = names(FAKE.received)
    i = cmds.index("skip_prev")
    assert "skip_next" not in cmds, f"the landing row is the last: {cmds}"
    assert cmds.count("skip_prev") == N - 1, cmds
    assert all(cmds[j - 1] == "seek" for j, c in enumerate(cmds) if c == "skip_prev"), cmds
    assert [m["position_ms"] for m in FAKE.received if m["command"] == "seek"] == [0] * (N - 1)
    assert sum(1 for m in FAKE.received if m["command"] == "play" and m.get("uri")) == 1, cmds
    assert cmds.index("pause") > len(cmds) - 1 - cmds[::-1].index("skip_prev"), "paused when it is over, not before"
    # every row whole in the cache, last row first
    assert [u for u, _ in FAKE.fetch_log] == TRACKS[::-1], FAKE.fetch_log
    # the order was a 3-row window; the walk found the three rows before it
    assert f"listing: window of 3 rows for {CTX} (3 new)" in logtxt, logtxt[-2500:]
    assert logtxt.count("rows before the first remembered row") == 2, logtxt[-2500:]
    assert f"warm: {CTX}: walked back 5 steps from row 6/6 to row 1/6, 5 rows warmed" in logtxt, logtxt[-2500:]
    assert ": ends at " not in logtxt and "walk back stopped" not in logtxt, logtxt[-2500:]
    assert "trailing rows gone" not in logtxt, "the trim cut live rows"
    # the bookkeeping of a forward pass that reached the end
    led = ledger_of(data)
    assert sorted(led["warmed"]) == sorted(TRACKS) and led["result"] == "done", led
    assert led["complete"] is True and led["verified_at"], led
    assert h["warm_new"][CTX] == {"newest": LAST, "added": []}, h["warm_new"]   # a first discovery seeds
    wait_state(base, "ok")
    FAKE.status, FAKE.context = "idle", None
    FAKE.send(FAKE.state()); time.sleep(0.3)
    code, lst = get(base, "/context/tracks?uri=" + CTX)
    assert [x["uri"] for x in lst["tracks"]] == TRACKS, f"the list in ITS order, found rows in front: {lst}"
    assert lst["complete"] is True and lst["stale"] is False, lst
    assert lst["tracks"][0]["track"]["name"] == "T0", lst["tracks"][0]
    # done + complete + verified: the next ask costs nothing
    g = health(base)["gen"]
    code, r = post(base, "/cache/download", {"uri": CTX})
    assert code == 200 and r["done"] is True and r["warmed"] == N, (code, r)
    time.sleep(0.5)
    assert health(base)["gen"] == g == gen0 + 2, "one restart pair, no second pass"
except AssertionError:
    print("--- sidecar log ---"); print(open(p.logpath).read()[-3000:]); raise
finally:
    p.terminate(); p.wait(5)
print("B1. a list landed on at its last row: walked back to its real first row, every row "
      "warmed, done + complete + verified OK")

# ---- B2: skip_prev that does not move, moves one row, is never answered -------------
fresh_fake(lands=N - 1)
install_pw_dump("follow", null=True)
p, base, data = start_sidecar()
FAKE.cached_uris = {LAST}                 # (start_sidecar resets the fake's cache view)
wait_state(base, "ok")


def one_pass(what):
    """Ask once, wait for that pass; (health, its log, its commands)."""
    before = (health(base)["warm_last"] or {}).get("started")
    at = len(open(p.logpath).read())
    FAKE.received.clear()
    code, r = post(base, "/cache/download", {"uri": CTX})
    assert code == 202, (what, code, r)
    h = wait_for(base, lambda h: h["warming"] is None and h["warm_last"]
                 and h["warm_last"]["started"] != before, 60, what)
    return h, open(p.logpath).read()[at:], names(FAKE.received)


try:
    # (a) it cannot move at all — the first pass (the landing row itself is
    # wanted) and the one after it (it is not): one step tried, one line
    FAKE.prev_floor = N - 1
    for n in (1, 2):
        h, log_, cmds = one_pass(f"stuck pass {n}")
        assert h["warm_last"]["result"] == "partial", h["warm_last"]
        assert cmds.count("skip_prev") == 1 and "skip_next" not in cmds, f"no loop: {cmds}"
        want = (f"warm: {CTX}: walk back stopped at {LAST} (row 3/3) after 0 steps: "
                "skip_prev did not move — 2 rows behind unwarmed")
        assert log_.count(want) == 1 and log_.count("walk back") == 1, log_
        assert ledger_of(data)["warmed"] == [LAST] and not ledger_of(data).get("complete"), ledger_of(data)
    # AM-148's line still says where the forward walk ended, with what is left
    assert log_.count(f"warm: {CTX}: ends at {LAST} (row 3/3), 2 rows behind unwarmed, 0 ahead") == 1, log_
    assert log_.index("walk back stopped") < log_.index(": ends at "), log_

    # (b) one row back, then no further: that row is warmed and kept
    FAKE.prev_floor = N - 2
    h, log_, cmds = one_pass("one row back")
    assert h["warm_last"]["result"] == "partial", h["warm_last"]
    assert cmds.count("skip_prev") == 2, cmds
    assert log_.count(f"warm: {CTX}: walk back stopped at {TRACKS[-2]} (row 2/3) after 1 steps: "
                      "skip_prev did not move — 1 rows behind unwarmed") == 1, log_
    assert log_.count(f"warm: {CTX}: ends at {LAST} (row 3/3), 1 rows behind unwarmed, 0 ahead") == 1, log_
    assert ledger_of(data)["warmed"] == [LAST, TRACKS[-2]], ledger_of(data)

    # (c) never answered: the command's own timeout, then the line
    FAKE.prev_floor, FAKE.mute_prev = 0, True
    t0 = time.monotonic()
    h, log_, cmds = one_pass("unanswered")
    assert h["warm_last"]["result"] == "partial", h["warm_last"]
    assert cmds.count("skip_prev") == 1, cmds
    assert log_.count(f"warm: {CTX}: walk back stopped at {LAST} (row 3/3) after 0 steps: "
                      "skip_prev was not answered — 1 rows behind unwarmed") == 1, log_
    assert time.monotonic() - t0 < 30, "bounded"

    # (d) the box's capture, healed: the landing row is warm, the listing is a
    # window with nothing new, a row behind is unwarmed — and skip_prev works
    FAKE.mute_prev = False
    h, log_, cmds = one_pass("the walk back")
    assert h["warm_last"]["result"] == "done", (h["warm_last"], log_)
    assert f"listing: window of 3 rows for {CTX} (0 new)" in log_, log_
    assert cmds.count("skip_prev") == N - 1 and "skip_next" not in cmds, cmds
    assert f"warm: {CTX}: walked back 5 steps from row 6/6 to row 1/6, 4 rows warmed" in log_, log_
    assert ": ends at " not in log_ and "walk back stopped" not in log_, log_
    led = ledger_of(data)
    assert sorted(led["warmed"]) == sorted(TRACKS) and led["complete"] is True, led
    code, r = post(base, "/cache/download", {"uri": CTX})
    assert code == 200 and r["done"] is True, (code, r)
except AssertionError:
    print("--- sidecar log ---"); print(open(p.logpath).read()[-3000:]); raise
finally:
    p.terminate(); p.wait(5)
print("B2. skip_prev stuck / one row / unanswered: one line and 'partial' each, no loop; "
      "then it works and the same list ends done OK")

# ---- B3: the kid presses play during the walk back --------------------------------------
fresh_fake("slow", lands=N - 1)
install_pw_dump("follow", null=True)
p, base, data = start_sidecar()
FAKE.cached_uris = {LAST}
wait_state(base, "ok")
try:
    post(base, "/cache/download", {"uri": CTX})
    end = time.monotonic() + 30
    while "skip_prev" not in names(FAKE.received):
        assert time.monotonic() < end, f"the walk back never began: {names(FAKE.received)}"
        time.sleep(0.05)
    time.sleep(0.5)                       # on the row behind, its slow fetch under way
    assert health(base)["warming"], "still the pass's"
    FAKE.received.clear()
    t0 = time.monotonic()
    code, r = post(base, "/player/play", {"uri": CTX})
    dt = time.monotonic() - t0
    assert code == 200 and r["ok"], (code, r)
    h = health(base)
    assert h["warming"] is None and h["node"] == "vibb_bench_node", h
    assert h["warm_last"]["result"].startswith("aborted"), h["warm_last"]
    cmds = names(FAKE.received)
    assert "skip_prev" not in cmds and "play" in cmds and FAKE.status == "playing", cmds
    assert dt < 15, f"the kid waited {dt:.1f}s"
    assert TRACKS[-2] not in ledger_of(data)["warmed"], "a half-fetched row is never marked warmed"
except AssertionError:
    print("--- sidecar log ---"); print(open(p.logpath).read()[-3000:]); raise
finally:
    p.terminate(); p.wait(5)
print(f"B3. play during the walk back: aborted, restored, the play landed in {dt:.1f}s OK")

# ---- B4: a playlist that starts at its first row is walked as it always was -----------
fresh_fake()
install_pw_dump("follow", null=True)
p, base, data = start_sidecar()
FAKE.cached_uris = set(TRACKS)
wait_state(base, "ok")
try:
    FAKE.received.clear()
    code, r = post(base, "/cache/download", {"uri": CTX})
    assert code == 202, (code, r)
    h = wait_for(base, lambda h: h["warming"] is None and h["warm_last"], 60, "the pass")
    assert h["warm_last"]["result"] == "done", h["warm_last"]
    got = [(m["command"], m.get("limit")) if m["command"] == "get_queue" else m["command"]
           for m in FAKE.received]
    a, b = got.index("set_volume"), got.index("pause")
    Q0, Q1 = ("get_queue", 0), ("get_queue", 1)
    # recorded from the pass as it was before AM-157 (4214272), to the command
    assert got[a:b + 1] == (["set_volume", "play", Q0] + [Q1, "skip_next"] * 5 + [Q0, Q1, "pause"]), got
    logtxt = open(p.logpath).read()
    assert "walk" not in logtxt and "before the first" not in logtxt and ": ends at " not in logtxt, logtxt[-2000:]
    assert ledger_of(data)["complete"] is True and sorted(ledger_of(data)["warmed"]) == sorted(TRACKS)
except AssertionError:
    print("--- sidecar log ---"); print(open(p.logpath).read()[-3000:]); raise
finally:
    p.terminate(); p.wait(5)
print("B4. a playlist from its first row: the same commands as ever, no seek, no skip_prev, no line OK")

print("\nall soloist_warm_back checks passed")
