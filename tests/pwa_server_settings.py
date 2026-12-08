#!/usr/bin/env python3
"""4c and the Soloist key in the server app's Settings tab.

 1. index.html: the five settings cards are no longer box-only (the
    chosen box's settings in the server app), but everything else in the
    Spotify card is (account, pairing, updates, the box's own key form);
    the server-address field stays box-only; a server-only title card
    names the box; the Soloist card is server-only, between the Spotify
    card and Storytel, with a password field, Save key and Remove key;
 2. app.js: in server mode the rows are GET/PUT /boxes/<id>/settings,
    asked only where they are shown (the Settings tab, or a box chosen
    while it is open), never at boot; a late answer for another box is
    dropped; the rows are the synced keys (never server_url); the view
    is read only by keys box_settings.json has; a row the box has not
    taken yet says "Waiting for <box>";
 3. the Soloist card: GET /soloist/key, POST with exactly
    soloist_key.json's request keys, "" to remove (after a confirm), the
    field cleared after; it reads only keys the contract's answer has and
    never an api_key.
(Not rendered in a browser here: static checks, like pwa_server_wifi.)"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "pi"))
from contract_server_files import load  # noqa: E402
from vibb import settingspec  # noqa: E402

html = open(os.path.join(REPO, "pi", "web", "index.html"), encoding="utf-8").read()
js = open(os.path.join(REPO, "pi", "web", "app.js"), encoding="utf-8").read()
SET, KEY = load("box_settings.json"), load("soloist_key.json")


def fn(name):
    body = js[js.index(name):]
    return body[:body.index("\n}\n")]


def card(marker):
    c = html[html.index(marker):]
    return c[:c.index("\n  </div>\n")]


# 1
tab = html[html.index('<section id="tab-settings"'):]
tab = tab[:tab.index("\n</section>")]
cards = re.findall(r'<div class="card"([^>]*)>\s*<h2[^>]*>([^<]+)</h2>', tab)
by = {h: attrs for attrs, h in cards}
for h in ("Screen", "Sound", "Power", "Wi-Fi saving", "Spotify"):
    assert "data-box-settings" in by[h] and "data-box-only" not in by[h], h
spot = card('<div class="card" id="spotify-card" data-box-settings>')
for i in ("spotify-current", "spotify-state", "soloist-pair", "soloist-version",
          "soloist-available", "soloist-rejected", "soloist-update",
          "soloist-asked", "soloist-advanced"):
    assert re.search(rf'id="{i}"[^>]*data-box-only', spot), i
assert re.search(r'<div class="controls" data-box-only>\s*<button id="btn-spotify-logout"', spot)
assert '<details class="more" data-box-only>' in spot
assert 'id="server-card" data-box-only' in html, "the sync address stays on the box"
head = card('<div class="card" id="srv-settings-card" data-server-only hidden>')
assert 'id="srv-settings-title"' in head and 'id="srv-settings-note"' in head
assert html.index('id="srv-settings-card"') < html.index('id="set-screen"')
solo = card('<div class="card" id="srv-soloist-card" data-server-only>')
for need in ("<h2>Spotify (Soloist)</h2>", '<form id="srv-soloist-form">',
             'id="srv-soloist-key" type="password"', 'autocomplete="off"',
             '<button type="submit" class="primary" data-i18n>Save key</button>',
             'id="btn-srv-soloist-remove" class="danger" data-i18n>Remove key</button>',
             'id="srv-soloist-state"', 'id="srv-soloist-boxes"'):
    assert need in solo, need
assert html.index('id="spotify-card"') < html.index('id="srv-soloist-card"') \
    < html.index('id="storytel-card"')
print("1. the settings cards in both apps, the box-only parts marked, the "
      "Soloist card OK")

# 2
rows = re.findall(r'\["(#set-[\w-]+)", "(\w+)"\]', js[js.index("const SET_ROWS"):
                                                    js.index("let SRV_SETTINGS")])
keys = [k for _i, k in rows]
assert len(rows) == 11 and set(keys) <= set(settingspec.SYNCED), keys
assert "server_url" not in keys
assert 'return SERVER ? "/boxes/" + encodeURIComponent(BOX.id) + "/settings" : "/settings";' \
    in fn("function settingsPath()")
load_fn = fn("async function loadSettings()")
assert "try { v = await api(settingsPath()); }" in load_fn
assert "if (box !== BOX) return;" in load_fn, "a late answer for another box"
render = fn("function renderSrvSettings()")
used = set(re.findall(r"\bv\.(\w+)", render))
assert used <= set(SET["answer"]), f"keys the contract has not: {used - set(SET['answer'])}"
assert 'c.hidden = !have;' in render and "renderBitrateEngine(v.engine);" in render
assert 'markWaiting(id, waiting.includes(key))' in render
assert 'T("Waiting for {box}", { box: BOX.name })' in fn("function markWaiting(")
change = js[js.index("for (const [id, key] of SET_ROWS) {"):]
change = change[:change.index("\n}\n")]
assert 'await api(settingsPath(), { method: "PUT",' in change
assert "body: { [key]: Number($(id).value) } });" in change
assert "if (box !== BOX) return;" in change and "SRV_SETTINGS = r;" in change
tab_js = js[js.index('if (btn.dataset.tab === "settings" && SERVER) {'):]
tab_js = tab_js[:tab_js.index("\n    }")]
assert "loadSettings(); loadSoloistKey();" in tab_js
refresh = fn("function refreshForBox()")
assert "loadSettings();" in refresh[refresh.index('if (!$("#tab-settings").hidden) {'):]
boot = js[js.index("if (SERVER) {   // opened from a box's QR code"):]
assert "loadSettings" not in boot and "loadSoloistKey" not in boot, "not at boot"
print("2. the rows go through /boxes/<id>/settings, waiting rows marked OK")

# 3
assert re.findall(r'api\("([^"]+)"', fn("async function loadSoloistKey()")) == ["/soloist/key"]
view = fn("function renderSoloistKey()") + fn("function keyLine(b)")
used = set(re.findall(r"\bk\.(\w+)", view))
assert used <= set(KEY["answer"]), used
row = set(re.findall(r"\bb\.(\w+)", view)) | set(re.findall(r"\bb\.key\.(\w+)", view))
assert row <= set(KEY["answer"]["boxes"][0]) | {"version", "result"}, row
assert "api_key" not in view
sub = js[js.index('$("#srv-soloist-form").addEventListener("submit"'):]
sub = sub[:sub.index("\n});\n")]
m = re.search(r'api\("/soloist/key", \{ method: "POST", body: \{ (\w+): key \} \}\)', sub)
assert m and {m.group(1)} == set(KEY["request"]), "POST /soloist/key"
assert 'toast(T("Paste the API key first")); return;' in sub
assert sub.index("confirm(") < sub.index('api("/soloist/key"')
assert '$("#srv-soloist-key").value = "";' in sub
rm = js[js.index('$("#btn-srv-soloist-remove").addEventListener("click"'):]
rm = rm[:rm.index("\n});\n")]
assert 'body: { api_key: "" }' in rm and rm.index("confirm(") < rm.index("api(")
print("3. the Soloist card: write-only, the contract's keys, remove asks first OK")

print("pwa_server_settings: OK")
