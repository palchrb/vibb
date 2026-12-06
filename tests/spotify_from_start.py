#!/usr/bin/env python3
"""AM-159: the library's "resume / from start" choice works for Spotify
lists too. It was offered for podcasts and audiobooks only ("go-librespot
owns its own resume" — it has not since the box keeps the bookmark), and
--no-resume was simply dropped on the way into play_spotify. Under
Soloist a resume is a silent walk from row 1 to the bookmarked row
(0.3 s a row: 14 s for song 44 of 45, field 2026-12-04), so "from start"
is also the fast start.

1. a tap on a "from start" list sends no skip_to_uri and no position.
2. the bookmark is NOT cleared by it — an exact resume (the headset
   dropped out, an output switch) still goes on where the music was.
3. the default still resumes; --fresh still clears.
4. the flag travels: player main -> play_spotify, /play -> the Sonos
   start; the phone app offers the choice on Spotify rows.
"""
import os
import sys
import tempfile
import types

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["VIBB_STATE"] = tempfile.mkdtemp()
os.environ["VIBB_CACHE"] = tempfile.mkdtemp()
os.environ["VIBB_LIBRARY"] = os.path.join(os.environ["VIBB_STATE"], "lib.json")
os.environ["VIBB_RUN"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(REPO, "pi"))

import player  # noqa: E402

CTX = "spotify:playlist:P"
ROW1, ROW44 = "spotify:track:first", "spotify:track:unbreakable"
BODY, CLEARED, STATE = {}, [], {"uri": None}


def go(path, timeout=15, body=None):
    if path == "/player/play":
        BODY.clear()
        BODY.update(body or {})
        STATE["uri"] = (body or {}).get("skip_to_uri") or ROW1


def status(**_k):
    u = STATE["uri"]
    return {"username": "u", "buffering": False, "stopped": u is None,
            "track": {"uri": u, "position": 400} if u else None}


player.radio = types.SimpleNamespace(touch_busy=lambda: None,
                                     wait_paging_clear=lambda cap_s=6: None)
player.spotify = types.SimpleNamespace(
    to_uri=lambda t: CTX,
    clear_bookmark=CLEARED.append,
    read_bookmark=lambda uri: {"context_uri": CTX, "uri": ROW44,
                               "position": 95000},
    status=status, status_strict=status, go=go)
player._apply_box_volume = lambda: None
player.PLAY_LAND_S = player.PLAY_LAND_TIMEOUT_S = 0.5
player.PLAY_LAND_POLL_S = 0.02
player.time.sleep = lambda s: None
player.paths.GO_UNIT = "go-librespot"      # no soloistd listing to consult


def play(**kw):
    STATE["uri"] = None
    BODY.clear()
    player.play_spotify("https://open.spotify.com/playlist/P", **kw)
    return dict(BODY)


# 1. from start: the list, and nothing about where it was
b = play(no_resume=True)
assert b.get("uri") == CTX, b
assert not b.get("skip_to_uri") and not b.get("position"), \
    f"a 'from start' tap must not carry the bookmark: {b}"
print("1. from start: plays the list from row 1, no walk to the bookmark OK")

# 2. ...and the bookmark stays on disk, for the resumes that are not taps
assert CLEARED == [], "from start must not delete the bookmark"
b = play(no_resume=True, exact=True)
assert b.get("skip_to_uri") == ROW44 and b.get("position") == 95000, \
    f"an exact resume goes on where the music was: {b}"
print("2. the bookmark is kept; an exact resume still uses it OK")

# 3. the default resumes; fresh clears
b = play()
assert b.get("skip_to_uri") == ROW44 and b.get("position") == 95000, b
b = play(fresh=True)
assert CLEARED == [CTX] and not b.get("skip_to_uri"), (CLEARED, b)
print("3. default resumes at the bookmark; --fresh clears it as before OK")

# 4. the flag travels the whole way
src = open(os.path.join(REPO, "pi", "player.py"), encoding="utf-8").read()
i = src.index("play_spotify(target, fresh=fresh")
assert "no_resume=no_resume" in src[i:i + 160], "player main drops the flag"
dsrc = open(os.path.join(REPO, "pi", "daemon.py"), encoding="utf-8").read()
i = dsrc.index("resume=resume and not fresh)")
assert "sonos_start_target(target, episode=episode" in dsrc[i - 160:i]
assert "read_bookmark(uri) if resume else None" in dsrc
js = open(os.path.join(REPO, "pi", "web", "app.js"), encoding="utf-8").read()
# AM-174: the choice lives in the entry's sheet now. It must not sit inside
# a block that only some kinds of entry get (the order select before it
# is such a block, and is closed first).
i = js.index('segmented(T("When it starts")')
j = js.rindex("if (kind", 0, i)
assert "\n    }\n" in js[j:i] and "isSpotify(" not in js[j:i], \
    "the phone app must offer resume / from start on Spotify rows too"
print("4. player main, the Sonos start and the phone app all carry it OK")

print("\nall spotify_from_start checks passed")
