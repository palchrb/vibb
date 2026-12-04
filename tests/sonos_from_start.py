#!/usr/bin/env python3
"""AM-160: "from start" reaches the Sonos speaker.

Two ways to say it — the library entry's own setting (resume=False) and
one press asking for it (fresh=True, the phone app's "start over") — and
both were dropped on the way to the speaker: the hand-off always read the
bookmark, so a from-start podcast simply went on where it was, on Sonos
only (the box's own speaker has honoured both all along).

1. a podcast with a bookmark, default: the bookmarked episode at its
   second (unchanged).
2. resume=False: the first episode, from 0:00 — and the bookmark file is
   still there.
3. fresh=True: the same, for an entry that otherwise resumes.
4. an explicit episode pick on a from-start entry: that episode, 0:00.
5. the callers that CONTINUE a session keep the bookmark (default arg).
"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k in ("VIBB_RUN", "VIBB_STATE", "VIBB_CACHE"):
    os.environ[k] = TMP
os.environ["VIBB_SETTINGS"] = os.path.join(TMP, "settings.json")
os.environ["VIBB_BT_FILE"] = os.path.join(TMP, "bt-headset")
os.environ["VIBB_BT_LOCKFILE"] = os.path.join(TMP, "bt.lock")
os.environ["VIBB_BT_KICK"] = os.path.join(TMP, "kick")
os.environ["VIBB_BT_QUIET"] = os.path.join(TMP, "quiet")

PLAYS = []


class FakeSidecar(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        out = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):
        if self.path.startswith("/state"):
            self._send(200, {"armed": True, "seq": 1, "stale_s": 1.0,
                             "uid": "RINCON_T", "kind": "url",
                             "transport": "PLAYING", "reachable": True})
        else:
            self._send(200, {"players": [{"uid": "RINCON_T", "name": "Stua"}]})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/play":
            PLAYS.append(body)
        self._send(200, {"ok": True, "uid": body.get("uid"),
                         "uri": body.get("uri"), "sought": True})

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeSidecar)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["VIBB_SONOS_API"] = f"http://127.0.0.1:{srv.server_port}"
sys.path.insert(0, os.path.join(REPO, "pi"))
import daemon  # noqa: E402
from vibb.bookmarks import load_state, save_state  # noqa: E402
from vibb.library import state_key  # noqa: E402

TARGET = "https://podkast.example/feed.xml"
EPS = [{"id": f"e{i}", "url": f"https://cdn.example/e{i}.mp3",
        "title": f"Episode {i}"} for i in (1, 2, 3)]
daemon.content.expand_entries = lambda target: [dict(e) for e in EPS]
daemon.go_status = lambda **k: {}
daemon.Orchestrator._spawn = lambda self, *a, **k: None
orch = daemon.ORCH
orch._mpv_alive = lambda: False
orch.set_output("sonos", uid="RINCON_T", name="Stua")


def bookmark():
    """The kid left off 95 s into the second episode."""
    save_state(state_key(TARGET), EPS[1]["url"], 95.0, episode_id="e2",
               duration=600.0)


def start(**kw):
    """One tap on the tile, long after anything else (no settle window,
    no 'just landed' shortcut in the way)."""
    bookmark()
    orch.sonos_pending = orch.sonos_opt_tr = orch._sonos_landed = None
    orch.target = None
    del PLAYS[:]
    r = orch.play(TARGET, **kw)
    assert len(PLAYS) == 1, (r, PLAYS)
    return PLAYS[0]


# 1. the default resumes
b = start()
assert b["uri"] == EPS[1]["url"] and abs(b["start_s"] - 95.0) < 0.5, b
print("1. default: the bookmarked episode at its second OK")

# 2. the entry's own "from start"
b = start(resume=False)
assert b["uri"] == EPS[0]["url"], f"from start = the first episode: {b}"
assert not b.get("start_s"), f"...from 0:00: {b}"
st = load_state(state_key(TARGET))
assert st and st.get("id") in ("e1", "e2"), \
    "the bookmark file is not deleted by a from-start tap"
print("2. resume=False: first episode from 0:00, on the speaker too OK")

# 3. one press asking for it
b = start(fresh=True)
assert b["uri"] == EPS[0]["url"] and not b.get("start_s"), \
    f"'start over' must start over on Sonos: {b}"
print("3. fresh=True ('start over'): first episode from 0:00 OK")

# 4. an explicit pick on a from-start entry
b = start(resume=False, episode="e3")
assert b["uri"] == EPS[2]["url"] and not b.get("start_s"), b
b = start(episode="e2")
assert b["uri"] == EPS[1]["url"] and abs(b["start_s"] - 95.0) < 0.5, \
    f"a pick on a resuming entry keeps that episode's own position: {b}"
print("4. an episode pick: from 0:00 on a from-start entry, its own "
      "position otherwise OK")

# 5. the continuing callers come with the default
bookmark()
del PLAYS[:]
orch.sonos_start_target(TARGET)
assert PLAYS and PLAYS[0]["uri"] == EPS[1]["url"], PLAYS
import inspect  # noqa: E402
sig = inspect.signature(orch.sonos_start_target)
assert sig.parameters["resume"].default is True
src = inspect.getsource(daemon.Orchestrator.play)
assert "resume=resume and not fresh" in src, "play() must pass both down"
print("5. play/pause and the output switch still continue where it was OK")

print("\nall sonos_from_start checks passed")
