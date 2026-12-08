#!/usr/bin/env python3
"""AM-188: the server app's Wi-Fi card (Settings, for the chosen box).

 1. index.html: #srv-wifi-card is server-only and starts hidden; the form
    has the name, a password field (type=password, never filled from the
    server), a "Hidden network" switch and the per-box switches' area;
 2. app.js asks GET /wifi?box=<chosen> only where the card is shown (the
    Settings tab, or a box chosen while it is open), never at boot;
 3. the card draws the report's names (the current one "connected now"),
    then what waits: "Waiting for {box}", or "Not saved on {box}" for a
    failed one, each with a ✕ that POSTs /wifi/<id>/remove; it reads only
    keys contracts/server/wifi_answer.json has, and never a password;
 4. "Add network" POSTs /wifi with exactly wifi_add.json's request keys,
    the boxes from the same switches as the add form (chosen box on),
    checks 8-63 characters and at least one box first, and clears the
    password field after.
(Rendered at 390 px in headless Chromium against the real server,
2026-12-08: known networks, one waiting, one failed, the form.)"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from contract_server_files import load  # noqa: E402

html = open(os.path.join(REPO, "pi", "web", "index.html"), encoding="utf-8").read()
js = open(os.path.join(REPO, "pi", "web", "app.js"), encoding="utf-8").read()
ANS, ADD = load("wifi_answer.json"), load("wifi_add.json")


def fn(name):
    body = js[js.index(name):]
    return body[:body.index("\n}\n")]


# 1
card = html[html.index('<div class="card" id="srv-wifi-card" data-server-only hidden>'):]
card = card[:card.index("\n  </div>\n")]
for need in ('<form id="srv-wifi-form">', 'id="srv-wifi-ssid"', 'maxlength="32"',
             'id="srv-wifi-pass" type="password" autocomplete="new-password"',
             'placeholder="Password (blank = open network)" data-i18n-placeholder',
             '<input type="checkbox" role="switch" id="srv-wifi-hidden">',
             '<span class="set-label" data-i18n>Hidden network</span>',
             '<div id="srv-wifi-boxes" class="field" hidden></div>',
             '<button type="submit" class="primary" data-i18n>Add network</button>',
             'id="srv-wifi-list"', 'id="srv-wifi-known"'):
    assert need in card, need
assert html.index('id="boxes-card"') < html.index('id="srv-wifi-card"') \
    < html.index('id="storytel-card"'), "after Boxes, before Storytel"
print("1. the card: server-only, name, password, hidden, box switches OK")

# 2
load_fn = fn("async function loadWifi()")
assert "if (!SERVER) return;" in load_fn
assert re.findall(r'api\("([^"]+)"', load_fn) == ["/wifi?box="]
assert "if (box !== BOX) return;" in load_fn, "a late answer for another box"
tab = js[js.index('if (btn.dataset.tab === "settings" && SERVER) {'):]
tab = tab[:tab.index("\n    }")]
assert tab.count("loadBoxes().then(() => { loadWifi();") == 1   # 4c: + settings
refresh = fn("function refreshForBox()")
assert 'if (!$("#tab-settings").hidden) {' in refresh
assert refresh[refresh.index('if (!$("#tab-settings").hidden) {'):].split(
    "}")[0].count("loadWifi();") == 1
boot = js[js.index("if (SERVER) {   // opened from a box's QR code"):]
assert "loadWifi" not in boot, "not asked at boot"
print("2. GET /wifi?box= only where the card is shown OK")

# 3
render = fn("function renderWifi()")
assert "if (!SERVER) return;" in render and "card.hidden = !BOX;" in render
for words in ('T("Networks {box} knows", { box: BOX.name })',
              'T("{box} has not said yet which networks it knows", { box: BOX.name })',
              'T("connected now")', 'T("Not saved on {box}", { box: BOX.name })',
              'T("Waiting for {box}", { box: BOX.name })', 'x.title = T("Remove");',
              'renderAddBoxes($("#srv-wifi-boxes"));'):
    assert words in render, words
used = set(re.findall(r"\bw\.(\w+)", render)) | set(re.findall(r"\bp\.(\w+)", render))
have = set(ANS) | set(ANS["pending"][0])
assert used <= have, f"keys the contract does not have: {used - have}"
assert "password" not in render and "password" not in fn("async function loadWifi()")
rm = fn("async function removeWifi(p)")
assert '"/wifi/" + encodeURIComponent(p.id) + "/remove"' in rm and '"POST"' in rm
assert "textContent = name" in fn("function wifiRow(") and "innerHTML" not in render
print("3. names, the current one, waiting and failed rows with remove OK")

# 4
sub = js[js.index('$("#srv-wifi-form").addEventListener("submit"'):]
sub = sub[:sub.index("\n});\n")]
m = re.search(r'api\("/wifi", \{ method: "POST", body: \{ ([\w, ]+) \} \}\)', sub)
assert m, "POST /wifi"
assert set(m.group(1).split(", ")) == set(ADD["request"]), m.group(1)
assert 'addBoxesChosen("#srv-wifi-boxes")' in sub
assert 'toast(T("WPA password must be 8-63 characters")); return;' in sub
assert 'toast(T("Pick at least one box")); return;' in sub
assert sub.index("password.length < 8") < sub.index('api("/wifi"')
assert '$("#srv-wifi-pass").value = "";' in sub
assert "renderAddBoxes(f = $(\"#add-boxes\"))" in js
assert "cb.checked = !!BOX && b.id === BOX.id;" in fn("function renderAddBoxes(")
print("4. Add network: the contract's keys, the boxes' switches, checked first OK")

print("pwa_server_wifi: OK")
