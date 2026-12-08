#!/usr/bin/env python3
"""The box's own app has a Server card (AM-186, owner 2026-12-08: keep
"with or without a server" alive): the box can get its sync address and
be unlinked without the server.

 1. index.html: #server-card is box-only, with the address form, the
    "link on the box" hint, the server-app link, and an unlink button
    that asks inside the page (no confirm());
 2. app.js: the settings tab loads GET /server on the box only; the form
    PUTs /settings {server_url}; unlinking POSTs /server/unlink, then
    drops the read-only library (showManaged(null)) and reloads it;
 3. a linked box hides the address form (changing it does not unlink);
    the server-app link only for an http(s) address;
 4. the routes it uses exist on the box (token-gated GET /server, POST
    /server/unlink, server_url in the settings schema).
(Rendered in headless Chromium 2026-12-08: linked, asking, unlinked.)
"""
import os
import re

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
html = open(os.path.join(REPO, "pi", "web", "index.html")).read()
js = open(os.path.join(REPO, "pi", "web", "app.js")).read()
daemon = open(os.path.join(REPO, "pi", "daemon.py")).read()
sysinfo = open(os.path.join(REPO, "pi", "vibb", "sysinfo.py")).read()

# 1
card = html[html.index('<div class="card" id="server-card" data-box-only>'):]
card = card[:card.index('<div class="card"', 10)]
for need in ('id="server-state"', '<form id="server-form">', 'id="server-url" type="url"',
             'id="server-how"', 'id="server-pwa"', 'id="btn-server-unlink"',
             'id="server-unlink-ask" hidden', 'id="btn-server-unlink-yes"',
             'id="btn-server-unlink-no"'):
    assert need in card, need
assert "confirm(" not in js[js.index("let SERVER_LINK"):js.index("function renderStorytelManaged")]

# 2
tab = js[js.index('} else if (btn.dataset.tab === "settings") {'):]
tab = tab[:tab.index("}", 1)]
assert "loadServerLink();" in tab
load = js[js.index("async function loadServerLink()"):]
load = load[:load.index("\n}\n")]
assert "if (SERVER) return;" in load and 'api("/server")' in load
sub = js[js.index('$("#server-form").addEventListener("submit"'):]
sub = sub[:sub.index("\n});\n")]
assert 'api("/settings", { method: "PUT", body: { server_url: v } })' in sub
yes = js[js.index('$("#btn-server-unlink-yes").addEventListener'):]
yes = yes[:yes.index("\n});\n")]
assert 'api("/server/unlink", { method: "POST", body: {} })' in yes
assert "showManaged(null);" in yes and "loadLibrary();" in yes

# 3
render = js[js.index("function renderServerLink()"):]
render = render[:render.index("\n}\n")]
assert '$("#server-form").hidden = !!r.linked;' in render
assert re.search(r"/\^https\?:\\/\\//i\.test\(r\.pwa\)", render)

# 4
assert 'elif url.path == "/server":' in daemon
g = daemon[daemon.index('elif url.path == "/server":'):]
assert "self._require_token()" in g[:400]
assert 'elif self.path == "/server/unlink":' in daemon
assert '"server_url"' in sysinfo
print("pwa_server_card: OK")
