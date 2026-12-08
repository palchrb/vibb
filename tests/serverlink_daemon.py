#!/usr/bin/env python3
"""AM-180: the daemon's side of the vibb server link.

Pins: the server_url setting (https, or http only to localhost; empty =
standalone) through sysinfo and PUT /settings; server mode — with
server.json present PUT /library and POST /library/section-logo answer
409 managed-by-server, GET /library carries `managed`, the sweeper's own
profile sync stands down; GET /server is token-gated and never shows the
key; POST /server/unlink makes the box standalone again; install.sh's
VIBB_SERVER= merges into settings.json and refuses a bad address;
server.json is in the backup's secrets; the link never counts as
activity for auto-off."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k, v in {"VIBB_STATE": "state", "VIBB_CACHE": "cache", "VIBB_ART": "art",
             "VIBB_MEDIA": "media", "VIBB_RUN": "run"}.items():
    os.environ[k] = os.path.join(TMP, v)
    os.makedirs(os.environ[k], exist_ok=True)
ETC = os.path.join(TMP, "etc")
os.makedirs(ETC)
os.environ["VIBB_ETC"] = ETC
os.environ["VIBB_LIBRARY"] = os.path.join(ETC, "library.json")
os.environ["VIBB_SETTINGS"] = os.path.join(ETC, "settings.json")
os.environ["VIBB_SERVER_FILE"] = SERVER_FILE = os.path.join(ETC, "server.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(ETC, "api-token")
sys.path.insert(0, os.path.join(REPO, "pi"))

import daemon  # noqa: E402
from vibb import backup, library, serverlink, sysinfo, token  # noqa: E402

TOKEN = token.ensure()
srv = ThreadingHTTPServer(("127.0.0.1", 0), daemon.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"


def call(path, method="GET", body=None, tok=TOKEN):
    data = json.dumps(body if body is not None else {}).encode() \
        if method != "GET" else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if tok:
        req.add_header("X-Vibb-Token", tok)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


# 1. the setting: https, or http only to localhost; empty = standalone
v = sysinfo.validate_server_url
assert v("https://sync.example.com/") == "https://sync.example.com"
assert v("  https://Sync.Example:8443/base/ ") == "https://sync.example:8443/base"
assert v("http://localhost:3681") == "http://localhost:3681"
assert v("http://127.0.0.1:3681") == "http://127.0.0.1:3681"
assert v("") == "" and v(None) == ""
for bad in ("http://sync.example", "http://10.0.0.5:3681", "ftp://x",
            "https://user:pw@x.example", "https://x.example/?a=1",
            "https://x.example/#f", "https://", "sync.example", "https://a b",
            "https://x.example/a\nb", 42, "https://" + "a" * 300):
    try:
        v(bad)
        raise AssertionError(f"accepted {bad!r}")
    except ValueError:
        pass
assert sysinfo.load_settings()["server_url"] == ""
st, out = call("/settings", "PUT", {"server_url": "http://evil.example"})
assert st == 400, (st, out)
st, out = call("/settings", "PUT", {"server_url": "https://sync.example/"})
assert st == 200 and out["server_url"] == "https://sync.example", out
assert call("/settings")[1]["server_url"] == "https://sync.example"
assert sysinfo.load_settings()["volume_cap"] == 100   # the rest untouched
# a bad value on disk (hand-edited) reads as "no server"
s = json.load(open(os.environ["VIBB_SETTINGS"]))
s["server_url"] = "http://evil.example"
json.dump(s, open(os.environ["VIBB_SETTINGS"], "w"))
assert sysinfo.load_settings()["server_url"] == ""
sysinfo.update_settings({"server_url": "https://sync.example"})
print("1. server_url: https or http-to-localhost, validated on PUT and read OK")

# 2. standalone: PUT /library works (through apply_library), no `managed`
LIB = {"sections": [{"id": "musikk", "name": "Musikk", "entries": [
    {"name": "A", "target": "https://example.com/a.rss", "cache": 0}]}]}
st, out = call("/library", "PUT", LIB)
assert st == 200 and out["sections"][0]["entries"][0]["name"] == "A", (st, out)
st, out = call("/library")
assert st == 200 and "managed" not in out
st, out = call("/server", tok=None)
assert st == 401, "GET /server must be token-gated"
st, out = call("/server")
assert st == 200 and out["linked"] is False and out["url"] == "https://sync.example", out
assert out["state"] in ("unlinked", "standalone"), out
print("2. standalone: PUT /library 200, no managed key, GET /server gated OK")

# 3. server mode: the library writes answer 409, GET /library says who owns it
KEY = "THE-BOX-KEY-never-shown-0123456789"
serverlink.write_config({"url": "https://sync.example", "box_id": "b1",
                         "key": KEY, "pwa_url": "https://pwa.example",
                         "linked_at": 1})
before = open(os.environ["VIBB_LIBRARY"]).read()
st, out = call("/library", "PUT", {"sections": []})
assert st == 409 and out == {"error": "managed-by-server",
                             "pwa": "https://pwa.example"}, (st, out)
st, out = call("/library/section-logo", "POST", {"id": "musikk", "data": None})
assert st == 409 and out["error"] == "managed-by-server", (st, out)
assert open(os.environ["VIBB_LIBRARY"]).read() == before, "a 409 wrote the library"
st, out = call("/library")
assert out["managed"]["by"] == "server" and out["managed"]["pwa"] == "https://pwa.example"
assert "last_ok" in out["managed"]
assert out["sections"][0]["id"] == "musikk"
st, out = call("/server")
assert out["linked"] is True and out["box_id"] == "b1" and out["pwa"] == "https://pwa.example"
assert "key" not in out and KEY not in json.dumps(out), out
st, out = call("/server/pair", "POST", {"s": token.generate()})
assert st == 409 and out["error"] == "linked", (st, out)
print("3. server mode: 409 managed-by-server, `managed` in GET /library, "
      "GET /server never shows the key OK")

# 4. the sweeper's own profile sync stands down in server mode
library.MANAGED = serverlink.linked
asked = []
library.spotify_web.user_playlists = lambda u: asked.append(u) or []
lib = json.load(open(os.environ["VIBB_LIBRARY"]))
lib["sections"].append({"id": "p", "name": "P", "spotify_user": "someone",
                        "entries": []})
library.save_library(library.normalize_library(lib))
assert library.sync_profile_sections() is False and asked == [], asked
dsrc = open(os.path.join(REPO, "pi", "daemon.py")).read()
main = dsrc[dsrc.index("def main():"):]
assert "_library.MANAGED = _serverlink.linked" in main
assert "_library.SWEEP_DONE = _serverlink.note_sweep" in main
assert "_serverlink.start(apply_library, _link_net_ok, _server_report" in main
lsrc = open(os.path.join(REPO, "pi", "vibb", "library.py")).read()
sweeper = lsrc[lsrc.index("def _cache_sweeper"):lsrc.index("def _natural_order")]
assert "SWEEP_DONE()" in sweeper
sys_route = dsrc[dsrc.index('elif url.path == "/system":'):dsrc.index('elif url.path == "/bt":')]
assert 'st["server_linked"] = _serverlink.linked()' in sys_route
print("4. server mode: the box's own profile sync is skipped; hooks wired OK")

# 5. pairing through the daemon: the screen's secret passes through, once
serverlink.unlink()
got = []
serverlink.start_pairing = lambda url, s, name, host: (
    got.append((url, s, name, host)) or
    {"pair_id": "P9", "pwa_url": "https://pwa.example", "expires_in": 600})
secret = token.generate()
st, out = call("/server/pair", "POST", {"s": secret}, tok=None)
assert st == 401 and not got, "pairing must be token-gated"
st, out = call("/server/pair", "POST", {"s": secret})
assert st == 200 and out["pair_id"] == "P9" and secret not in json.dumps(out)
assert got[0][0] == "https://sync.example" and got[0][1] == secret \
    and got[0][3].endswith(".local"), got
print("5. POST /server/pair: gated, the screen's secret to serverlink only OK")

# 6. unlink: server.json gone, the library writable again
serverlink.write_config({"url": "https://sync.example", "box_id": "b1",
                         "key": KEY, "pwa_url": "https://pwa.example"})
st, out = call("/server/unlink", "POST", {}, tok=None)
assert st == 401 and os.path.exists(SERVER_FILE)
st, out = call("/server/unlink", "POST", {})
assert st == 200 and out["linked"] is False and not os.path.exists(SERVER_FILE)
assert call("/library", "PUT", LIB)[0] == 200
print("6. POST /server/unlink: gated, standalone again OK")

# 7. install.sh VIBB_SERVER=: merged into settings.json, validated
sh = open(os.path.join(REPO, "pi", "install.sh")).read()
i = sh.index("if [[ -n ${VIBB_SERVER:-} ]]; then")
block = sh[i:sh.index("\nfi\n", i)]
code = block[block.index("python3 -c '") + len("python3 -c '"):]
code = code[:code.index("'")]
assert "save_server_url" in code
sfile = os.path.join(TMP, "install-settings.json")
json.dump({"volume_cap": 70, "resume_on_boot": True}, open(sfile, "w"))
env = dict(os.environ, VIBB_SETTINGS=sfile, PYTHONPATH=os.path.join(REPO, "pi"),
           VIBB_SERVER="https://sync.example.com/")
r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
assert r.returncode == 0, r.stderr
assert json.load(open(sfile)) == {"volume_cap": 70, "resume_on_boot": True,
                                  "server_url": "https://sync.example.com"}
env["VIBB_SERVER"] = "http://sync.example.com"
r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
assert r.returncode != 0
assert json.load(open(sfile))["server_url"] == "https://sync.example.com"
assert "WARNING: VIBB_SERVER not saved" in block
i_tok = sh.index("from vibb import token; token.ensure()")
assert i_tok < i < sh.index('echo "==> [6/8] Enabling services')
print("7. install.sh VIBB_SERVER=: merged, validated, bad address refused OK")

# 8. backups: server.json is a secret; the link's bookkeeping is not kept
serverlink.write_config({"url": "https://sync.example", "box_id": "b1", "key": KEY})
assert backup.SERVER_FILE == SERVER_FILE
assert SERVER_FILE in backup._secret_files()
assert SERVER_FILE not in backup._config_files()
assert "server-link.json" in backup._STATE_EXCLUDE
serverlink.unlink()
print("8. backup: server.json in the secret tier, server-link.json excluded OK")

# 9. never activity for auto-off; never Wi-Fi or the power-save governor
lsrc = open(os.path.join(REPO, "pi", "vibb", "serverlink.py")).read()
code_only = "\n".join(ln for ln in lsrc.splitlines()
                      if not ln.strip().startswith("#"))
body = code_only[code_only.index('"""', code_only.index('"""') + 3) + 3:]
for bad in ("touch_activity", "ACTIVITY_FILE", "_SWEEP", "WARM_START",
            "set_wifi", "wifi_reconnect", "rfkill", "_PS_KICK", "power_save",
            "nmcli"):
    assert bad not in body, f"serverlink.py must not use {bad}"
assert "serverlink" not in open(os.path.join(REPO, "pi", "idle.py")).read()
print("9. the link never counts as activity, never touches Wi-Fi OK")

print("\nSERVERLINK DAEMON OK")
