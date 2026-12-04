#!/usr/bin/env python3
"""AM-122: an unplugged speaker greys out in the picker (field 2026-11-30).

Sonos keeps a powered-off room in the household topology for a while, so
a discovery round stamped Kjøkken present with its plug pulled; selecting
it switched, failed, and the box said "no sound card?". What must hold:

1. _mark_reachable knocks every PRESENT speaker once (in parallel) and
   stores `reachable`; the payload flags the silent ones `offline`.
2. the box picker greys an offline row (the existing ghost style) and
   selecting it says "not answering" — no switch is attempted.
3. a Sonos hand-off that fails says so in Sonos words, never "no sound
   card?"; the box/BT switches keep their own line.
"""
import json
import os
import sys
import tempfile
import types

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k in ("VIBB_RUN", "VIBB_STATE", "VIBB_CACHE"):
    os.environ[k] = TMP
os.environ.setdefault("VIBB_UI_PNG", "/dev/null")
os.environ["VIBB_EMOJI"] = "0"
sys.path.insert(0, os.path.join(REPO, "pi"))

import sonosd  # noqa: E402

with open(sonosd.CACHE_FILE, "w") as f:
    json.dump({"players": {
        "RINCON_A": {"ip": "10.0.0.11", "name": "Stua", "seen_at": 100.0},
        "RINCON_B": {"ip": "10.0.0.12", "name": "Kjøkken", "seen_at": 100.0},
        "RINCON_Z": {"ip": "10.9.9.9", "name": "Hytta", "seen_at": 1.0}},
        "groups": [], "present_at": 100.0}, f)
knocked = []


def fake_reachable(ip, timeout=1.0):
    knocked.append(ip)
    return ip != "10.0.0.12"          # Kjøkken: plug pulled


sonosd._reachable = fake_reachable
cache = sonosd._mark_reachable()
assert sorted(knocked) == ["10.0.0.11", "10.0.0.12"], \
    f"only the PRESENT speakers are knocked, each once: {knocked}"
out = sonosd.players_payload(cache)
assert out["players"] == [{"uid": "RINCON_B", "name": "Kjøkken",
                           "offline": True},
                          {"uid": "RINCON_A", "name": "Stua"}], out
src = open(sonosd.__file__, encoding="utf-8").read()
h = src[src.index('u.path == "/players"'):]
h = h[:h.index("players_payload(cache")]
assert h.count("_mark_reachable()") == 2, "both rescan and fresh knock"
print("1. present speakers are knocked; the silent one is flagged offline OK")

import ui  # noqa: E402

app = object.__new__(ui.App)
app.sonos = out
app.settings = {"ui_lang": 1}   # the pins below read the English texts
app.status = {}
app.view = "sonos"
rows = app.current_items()
assert rows[0] == ("Look again", "")
kj = next(r for r in rows if r[0] == "Kjøkken")
st = next(r for r in rows if r[0] == "Stua")
assert kj[2] is True and st[2] is False, rows
msgs, posts = [], []
app.draw_message = msgs.append
app.draw_notice_message = lambda *a, **k: msgs.append((a, k))   # AM-144
ui.time.sleep = lambda s: None
ui.api_post = lambda *a, **k: posts.append(a) or {}
app.sel = 1 + [c[1] for c in app._sonos_choices()].index("RINCON_B")
app.select_sonos()
assert posts == [] and msgs == [(("silent", "m_no_answer"), {"line": "Kjøkken"})], (posts, msgs)
print("2. the offline row is grey, and selecting it switches nothing OK")

usrc = open(ui.__file__, encoding="utf-8").read()
sel = usrc[usrc.index("def select_sonos"):]
sel = sel[:sel.index("def _toggle_output")]
assert 'output_warn_text = "could not play there"' in sel
assert usrc.count("self.output_warn_text = None") == 2, \
    "box/BT switches reset to their own sound-card line"
ov = usrc[usrc.index("def _output_overlay"):]
ov = ov[:ov.index("\n    def ", 10)]
assert 'getattr(self, "output_warn_text", None)' in ov and 'self.t("no_sound_card")' in ov
print("3. a failed Sonos hand-off is not called a missing sound card OK")
print("\nall sonos_offline checks passed")
