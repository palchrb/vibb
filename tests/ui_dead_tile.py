#!/usr/bin/env python3
"""AM-146: a Spotify tile that cannot play offline says so on the tile.

  1. dead = Spotify + box offline; nothing else
  2. the dead cover is grey, carries the reason, and is built once
  3. the tile paints it: no more red text in the corner; the A marker
     stays lit (A is what gets the net back)
  4. the shelf slide moves the same grey surface
  5. the reason has both languages and is fit-tested
"""
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["VIBB_STATE"] = tempfile.mkdtemp()
os.environ["VIBB_LIBRARY"] = os.path.join(os.environ["VIBB_STATE"], "lib.json")
sys.path.insert(0, os.path.join(REPO, "pi"))
import ui  # noqa: E402
from PIL import Image  # noqa: E402
from vibb import strings  # noqa: E402

a = object.__new__(ui.App)
a.settings = {"ui_lang": 0}
SP = {"name": "Liste", "target": "https://open.spotify.com/playlist/p"}
POD = {"name": "Podkast", "target": "https://radio.nrk.no/podkast/x"}

a.status = {"spotify_offline": True}
assert a._dead(SP) is True
assert a._dead(POD) is False
a.status = {}
assert a._dead(SP) is False, "online: nothing is dead"
print("1. dead = Spotify and offline OK")

art = Image.new("RGB", (176, 176), (240, 120, 40))
live = a._cover_surface(art, "Liste")
dead = a._cover_surface(art, "Liste", dead=True)
assert live is art and dead is not art and dead.size == (176, 176)
r, g, b = dead.getpixel((88, 60))
assert max(r, g, b) - min(r, g, b) < 25 and r < 120, f"greyed and dimmed: {(r, g, b)}"
assert dead.getpixel((20, 165)) == ui.NOTICE_TONES["bad"][0], "the reason strip at the foot"
assert art.getpixel((88, 60)) == (240, 120, 40), "the cached art itself is untouched"
assert a._cover_surface(art, "Liste", dead=True) is dead, "built once, not per frame"
a.settings = {"ui_lang": 1}
assert a._cover_surface(art, "Liste", dead=True) is not dead, "the other language is its own surface"
a.settings = {"ui_lang": 0}
assert a._cover_surface(None, "Liste", dead=True).size == (176, 176), "a tile without art too"
print("2. grey, with the reason, cached per cover and language OK")

src = open(os.path.join(REPO, "pi", "ui.py")).read()
body = src[src.index("    def _cover_tile("):src.index("    def _slide(")]
assert "dead=dead" in body and "DIM if dead else FG" in body
assert '_icons.put(d, "play", 13, 55, 20, HILITE)' in src[src.index("    def _tile_chrome("):src.index("    def _cover_tile(")]
assert "self._reconnect_for_spotify()  # try to GET the net" in src, "A on the tile reconnects"
car = src[src.index("        dead = self._dead(e)"):]
assert 'd.text((10, 4), self.t("no_internet")' not in src, "the corner text is gone"
assert "dead=dead)" in car[:600]
print("3. the tile paints the dead cover, name dimmed, A still lit OK")
flip = src[src.index("    def _flip("):src.index("    def _flip(") + 1600]
assert flip.count("dead=self._dead(") == 2
print("4. the slide uses the same surfaces OK")

for lang in strings.LANGS:
    assert strings.t("needs_net", lang) != "needs_net"
assert "needs_net" in strings.LINES
print("5. the reason text exists in both languages and is fit-tested OK")
print("\nall ui_dead_tile checks passed")
