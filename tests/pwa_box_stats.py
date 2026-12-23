#!/usr/bin/env python3
"""A box's facts in the server's phone app carry the box's own two
ledgers (owner 2026-12-23: "stats ... om vi kunne fått det inn på server
versjonen også"): the charge rows (AM-153) and the Bluetooth crash rows
(AM-149), in the same words as the box's own card - one helper each,
shared by both (pi/web/app.js, the real functions under node).

 1. boxFacts with the contract's `stats` (contracts/server/boxes_answer.json):
    Battery, This charge, Last charge (what it went to), SD card free,
    Bluetooth crashes, Last crash - in that order, before the rest;
 2. an older box (no `stats`), a ledger that is off (null) and a box with
    no crash: no rows for what it did not say, no "Last crash" at 0;
 3. the box's own card uses the same helpers (no second copy of the words).
"""
import json
import os
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(REPO, "pi", "web", "app.js")
js = open(APP, encoding="utf-8").read()


def piece(start, end_marker="\n}\n"):
    s = js[js.index(start):]
    return s[:s.index(end_marker) + len(end_marker)]


code = "".join(piece(f) for f in (
    "function fmtBytes(", "function ago(", "function boxBattery(",
    "function chargeDur(", "function chargeRows(", "function btCrashRows(",
    "function boxFacts("))
BOXES = json.load(open(os.path.join(REPO, "contracts", "server",
                                    "boxes_answer.json")))
b0 = BOXES["boxes"][0]
cases = [b0,
         {"id": "x", "name": "gammel", "battery": {"pct": 50}},
         dict(b0, stats={"bt": {"count": 0, "bt_play_s": 7200, "last_at": None},
                         "charge": None}),
         dict(b0, stats={"bt": None, "charge": {"current": None, "last": None}})]
harness = """
const T = (s, v) => s.replace(/\\{(\\w+)\\}/g, (_, k) => v[k]);
const document = { createElement: (t) => ({ tag: t, textContent: "" }) };
""" + code + """
const out = JSON.parse(process.env.CASES).map((b) => {
  const items = [];
  const dl = { set textContent(v) { items.length = 0; }, append: (...a) => items.push(...a) };
  boxFacts(b, dl);
  const rows = [];
  for (let i = 0; i < items.length; i += 2) rows.push([items[i].textContent, items[i + 1].textContent]);
  return rows;
});
console.log(JSON.stringify(out));
"""
if not shutil.which("node"):
    print("pwa_box_stats: SKIPPED - node not installed here")
    sys.exit(0)
r = subprocess.run(["node", "-e", harness], capture_output=True, text=True,
                   env=dict(os.environ, CASES=json.dumps(cases), TZ="UTC"))
assert r.returncode == 0, r.stderr
full, old, nocrash, off = json.loads(r.stdout)

# 1
keys = [k for k, _ in full]
want = ["Battery", "This charge", "Last charge", "SD card free",
        "Bluetooth crashes", "Last crash"]
assert keys[:6] == want, keys
v = dict(full)
assert v["This charge"] == "14 h 20 min on, 100 → 77 %", v
assert v["Last charge"] == "41 h 5 min (Bluetooth 6 h 10 min), 100 → 4 %", v
assert v["Bluetooth crashes"] == "2 in 63.4 h of Bluetooth", v
assert v["Last crash"], v
print("1. the charge and crash rows, in the box card's words and order OK")

# 2
assert [k for k, _ in old] == ["Battery"], old
assert dict(nocrash)["Bluetooth crashes"] == "0 in 2 h of Bluetooth"
assert "Last crash" not in dict(nocrash) and "This charge" not in dict(nocrash)
assert not {"Bluetooth crashes", "This charge", "Last charge"} & set(dict(off))
print("2. an older box, a ledger off, no crash: no rows for what it did not say OK")

# 3
card = js[js.index('const bl = await api("/battery/ledger");'):]
card = card[:card.index("$(\"#spotify-current\")")]
assert "chargeRows(bl.current, hist[hist.length - 1])" in card
assert "btCrashRows(bc.count, bc.bt_play_s, last && last.at)" in card
assert js.count('T("{n} in {h} h of Bluetooth"') == 1
assert js.count('T("Last charge")') == 1
print("3. the box's own card uses the same helpers OK")
print("pwa_box_stats: OK")
