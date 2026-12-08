#!/usr/bin/env python3
"""Phase 4a/4b: each remote op answers exactly what its HTTP route answers
(docs/PLAN-server-phase4.md, "Box side": the routes' bodies are functions
`(body) -> (code, obj)`, called by do_POST and daemon.REMOTE_OPS alike).

 1. for a table of good and bad bodies, POST <route> on the box's own
    HTTP server and the op in daemon.REMOTE_OPS give the same code and the
    same JSON - ORCH stubbed, so the answer is the validation plus what
    ORCH was asked; an ORCH exception is a 500 with its text on both;
 2. the deliberate differences: a raw `target` play is 401 over HTTP
    without the token and 403 target-not-allowed from afar (with the
    token too: remote never may); /output's `target` (the Storytel way
    home) likewise; sonos.list is GET /sonos?fresh=1, never a rescan;
 3. owner 2026-12-08: a tap on the box's own player routes counts as a
    button press for auto-off (paths.touch_activity) - a GET does not."""
import json
import os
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
os.environ["VIBB_LIBRARY"] = os.path.join(ETC, "library.json")
os.environ["VIBB_SETTINGS"] = os.path.join(ETC, "settings.json")
os.environ["VIBB_SERVER_FILE"] = os.path.join(ETC, "server.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(ETC, "api-token")
sys.path.insert(0, os.path.join(REPO, "pi"))

import daemon  # noqa: E402
from vibb import library, paths, token  # noqa: E402

TOKEN = token.ensure()
library.save_library(library.normalize_library({"version": 1, "sections": [
    {"id": "s1", "name": "Lyd", "entries": [
        {"name": "Hørespill", "target": "https://example.com/feed.xml",
         "order": "oldest_first"}]}]}))
EID = library.load_library()["sections"][0]["entries"][0]["id"]

CALLS = []


class StubOrch:
    """Answers with what it was asked: the answer IS the call."""
    lock = threading.Lock()

    def _ans(self, what, *a, **kw):
        CALLS.append(what)
        if kw.get("absolute") == 666 or kw.get("position") == 666.0:
            raise RuntimeError("engine wedged")
        return {"called": what, "args": list(a), "kw": kw}

    def play(self, *a):
        return self._ans("play", *a)

    def command(self, action):
        return self._ans("command", action)

    def pause(self):
        return self._ans("pause")

    def unpause(self):
        return self._ans("unpause")

    def stop(self, keep_bookmark=False):
        return self._ans("stop", keep_bookmark=keep_bookmark)

    def shuffle(self, enabled):
        return self._ans("shuffle", enabled)

    def volume(self, absolute=None, delta=None):
        return self._ans("volume", absolute=absolute, delta=delta)

    def seek(self, position=None, delta=None):
        return self._ans("seek", position=position, delta=delta)

    def status(self):
        return {"playing": False}

    def get_volume(self):
        return {"routed": None, "volume": None}

    def set_output(self, device, fallback=False, uid=None, name=None,
                   target=None):
        if device not in ("bt", "local", "sonos"):
            return None
        return self._ans("set_output", device, fallback=fallback, uid=uid,
                         name=name, target=target)


daemon.ORCH = StubOrch()
SONOS = []


def fake_renderer_get(path, timeout=3):
    SONOS.append((path, timeout))
    return {"players": [{"uid": "RINCON_1", "name": "Stua"}], "groups": [],
            "known": True}


daemon._renderer.get = fake_renderer_get

srv = ThreadingHTTPServer(("127.0.0.1", 0), daemon.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"


def http(method, path, body=None, tok=TOKEN):
    data = json.dumps(body).encode() if method != "GET" else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if tok:
        req.add_header("X-Vibb-Token", tok)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def op(name, args):
    handler, _kind, _act, _guard = daemon.REMOTE_OPS[name]
    try:
        return handler(args)
    except Exception as e:  # noqa: BLE001 — vibb.remote's executor does this
        return 500, {"error": str(e)}


# 1 -------------------------------------------------------------------------
TABLE = [
    ("/play", "player.play", [{"id": EID}, {"id": EID, "episode": "ep1",
                                            "fresh": True},
                              {"id": "nosuch"}, {}, {"id": ""}]),
    ("/playpause", "player.playpause", [{}, {"junk": 1}]),
    ("/next", "player.next", [{}]),
    ("/prev", "player.prev", [{}]),
    ("/pause", "player.pause", [{}]),
    ("/resume", "player.resume", [{}]),
    ("/stop", "player.stop", [{}, {"keep": True}, {"keep": 0}]),
    ("/shuffle", "player.shuffle", [{"enabled": True}, {"enabled": False},
                                    {"enabled": "yes"}, {}]),
    ("/volume", "player.volume", [{"volume": 40}, {"delta": -5}, {},
                                  {"volume": None, "delta": None},
                                  {"volume": 666}]),
    ("/seek", "player.seek", [{"position": 30}, {"delta": -10.5},
                              {"position": "abc"}, {"delta": [1]}, {},
                              {"position": 666}]),
    ("/output", "player.output", [{"device": "bt"}, {"device": "local"},
                                  {"device": "sonos", "uid": "RINCON_1",
                                   "name": "Stua"},
                                  {"device": "speaker"}, {}]),
]
n = 0
for route, name, bodies in TABLE:
    for body in bodies:
        CALLS.clear()
        want = http("POST", route, body)
        via_http = list(CALLS)
        CALLS.clear()
        got = op(name, dict(body))
        assert list(got) == list(want), (route, body, want, got)
        assert via_http == CALLS, (route, body, via_http, CALLS)
        n += 1
assert ("POST /volume 666", http("POST", "/volume", {"volume": 666})) == \
    ("POST /volume 666", (500, {"error": "engine wedged"}))
print(f"1. {n} bodies: every op answers what its route answers OK")

# 2 -------------------------------------------------------------------------
CALLS.clear()
assert http("POST", "/play", {"target": "https://evil.example/x"},
            tok="")[0] == 401
assert op("player.play", {"target": "https://evil.example/x"}) == \
    (403, {"error": "target-not-allowed"})
assert op("player.play", {"target": "https://evil.example/x", "id": EID}) == \
    (403, {"error": "target-not-allowed"}), "a target never rides along"
assert http("POST", "/play", {"target": "https://ok.example/feed"})[0] == 200, \
    "the box's own page with its token still plays a raw link"
assert CALLS == ["play"], CALLS
assert op("player.output", {"device": "local", "target": "storytel:book:1"}) \
    == (403, {"error": "target-not-allowed"})
assert http("POST", "/output", {"device": "local",
                                "target": "storytel:book:1"})[0] == 200
SONOS.clear()
assert op("sonos.list", {"rescan": True}) == (200, fake_renderer_get(
    "/players?fresh=1", timeout=6))
assert SONOS[0] == ("/players?fresh=1", 6), "never a rescan from afar"
assert http("GET", "/sonos?fresh=1") == op("sonos.list", {})
assert http("GET", "/sonos?rescan=1", tok="")[0] == 200
assert SONOS[-1] == ("/players?rescan=1", 20), "the box's own page may rescan"
print("2. raw target 401 here / 403 from afar, no way-home target, "
      "sonos.list = ?fresh=1 OK")

# 3 -------------------------------------------------------------------------


def touched_by(method, path, body=None):
    paths._ACT_TOUCHED[0] = 0.0          # past the 10 s throttle
    try:
        os.remove(paths.ACTIVITY_FILE)
    except FileNotFoundError:
        pass
    http(method, path, body)
    return os.path.exists(paths.ACTIVITY_FILE)


for route in sorted(daemon.PLAYER_ROUTES):
    assert touched_by("POST", route, {}), f"{route} must count as a press"
for path in ("/status", "/volume", "/library", "/sonos"):
    assert not touched_by("GET", path), f"GET {path} is no press"
assert not touched_by("POST", "/settings", {}), "only the player routes"
assert daemon.PLAYER_ROUTES == {
    "/play", "/playpause", "/next", "/prev", "/pause", "/resume", "/shuffle",
    "/volume", "/stop", "/seek", "/output"}
print("3. the box's own player taps count as a press for auto-off; reads "
      "and other routes do not OK")

print("\nREMOTE OPS PARITY OK")
