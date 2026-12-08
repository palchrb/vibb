#!/usr/bin/env python3
"""AM-175: the settings tab has one kind of row.

Measured in a browser at 390 px (owner 2026-12-06, "dropdowns of
different sizes and boxes that overlap"): eleven selects, eleven widths
(70-306 px); "Continue after power-on" stuck 20 px out of its card and
made the page scroll sideways; the Soloist key form and the pair button
were meant to be hidden and were not (form and .controls are
display:flex, which beats the attribute), so one sat on top of the other.

1. every setting select sits in a label.set-row, grouped under a heading.
2. the row is a two-column grid: the label flexes, the select is one
   bounded width and fills it; long choices were shortened.
3. `hidden` is enforced in the settings tab.
4. the Soloist key is behind "Advanced": present on every Soloist box,
   opened by itself when the engine asks for a key; the pair button
   still shows for needs-pair only.
5. the long explanations fold away.
"""
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(REPO, "pi", "web")
read = lambda n: open(os.path.join(WEB, n), encoding="utf-8").read()  # noqa: E731
html, css, js = read("index.html"), read("style.css"), read("app.js")
tab = html[html.index('<section id="tab-settings"'):]
tab = tab[:tab.index("\n</section>")]

# 1. rows and groups
SELECTS = ["set-screen", "set-brightness", "set-kidnav", "set-cap", "set-idle",
           "set-resume", "set-wifioff", "set-wifiprobe", "set-psbt",
           "set-spotcache", "set-bitrate"]
rows = re.findall(r'<label class="set-row">(.*?)</label>', tab, re.S)
got = [re.search(r'<select id="([^"]+)"', r).group(1) for r in rows]
assert got == SELECTS, got
assert sorted(re.findall(r'<select id="(set-[^"]+)"', tab)) == sorted(SELECTS), \
    "a setting select outside a .set-row"
for r in rows:
    assert r.count("<select") == 1 and '<span class="set-label">' in r, r[:80]
heads = re.findall(r"<h2[^>]*>([^<]+)</h2>", tab)
for h in ("Screen", "Sound", "Power", "Wi-Fi saving", "Spotify"):
    assert h in heads, (h, heads)
assert "Settings" not in heads, "one card of eleven is what this replaced"
group = {}
for card in tab.split('<div class="card"')[1:]:
    sids = re.findall(r'<select id="(set-[^"]+)"', card)
    if not sids:
        continue      # 4c: the server app's title card has no rows (and no fixed h2)
    h = re.search(r"<h2[^>]*>([^<]+)</h2>", card).group(1)
    for sid in sids:
        group[sid] = h
assert group == {"set-screen": "Screen", "set-brightness": "Screen",
                 "set-kidnav": "Screen", "set-cap": "Sound",
                 "set-idle": "Power", "set-resume": "Power",
                 "set-wifioff": "Wi-Fi saving", "set-wifiprobe": "Wi-Fi saving",
                 "set-psbt": "Wi-Fi saving", "set-spotcache": "Spotify",
                 "set-bitrate": "Spotify"}, group
print("1. eleven selects, each in its own row, in five groups OK")

# 2. one width
rule = re.search(r"#tab-settings \.set-row\s*\{([^}]*)\}", css).group(1)
cols = re.search(r"grid-template-columns:\s*([^;]+);", rule).group(1)
assert "display: grid" in rule and cols.startswith("minmax(0, 1fr) "), cols
assert re.search(r"clamp\([\d.]+rem, \d+%, [\d.]+rem\)$", cols.strip()), \
    f"the select column is one bounded width for every row: {cols}"
sel = re.search(r"\.set-row select\s*\{([^}]*)\}", css).group(1)
assert "width: 100%" in sel and "min-width: 0" in sel and "ellipsis" in sel, sel
resume = re.search(r'<select id="set-resume">(.*?)</select>', tab, re.S).group(1)
assert re.findall(r'value="(-?\d+)"', resume) == ["-1", "24", "12", "8", "4", "2", "1", "0"], \
    "the same eight choices, by value"
longest = max(len(t) for t in re.findall(r">([^<>]+)</option>", tab))
assert longest <= 24, f"a choice of {longest} letters does not fit a row"
print("2. a flexing label and one select width; no choice over 24 letters OK")

# 3. hidden means hidden
assert re.search(r"#tab-settings \[hidden\]\s*\{\s*display:\s*none\s*!important", css)
flexed = [m for m in re.findall(r"([^{}]+)\{[^}]*display:\s*flex", css)]
assert any(".controls" in f for f in flexed) and any(re.search(r"(^|\s)form\b", f) for f in flexed), \
    "the reason the rule is needed: these two are display:flex"
for i in ("soloist-pair", "soloist-update", "soloist-advanced", "spotify-state"):
    assert re.search(rf'id="{i}"[^>]*\bhidden\b|\bhidden\b[^>]*id="{i}"', tab), i
print("3. hidden is enforced in the settings tab OK")

# 4. the key behind Advanced
adv = tab[tab.index('<details class="more" id="soloist-advanced" hidden data-box-only>'):]
adv = adv[:adv.index("</details>")]
for i in ("soloist-key-form", "soloist-key", "btn-soloist-key-forget", "soloist-key-help"):
    assert f'id="{i}"' in adv and not re.search(rf'id="{i}"[^>]*\bhidden\b', adv), i
assert 'id="soloist-pair"' not in adv, "pairing is asked for by the engine, not dug for"
fn = js[js.index("function renderSpotifyState(state)"):]
fn = fn[:fn.index("\n}\n")]
assert 'p.dataset.soloist === "1" || soloistBox' in fn
assert "adv.hidden = !show" in fn
assert 'state === "needs-key" || state === "bad-key"' in fn and "adv.open = true" in fn
assert 'state !== "needs-pair"' in fn
assert "soloist-key-form\").hidden" not in js, "the form no longer hides by itself"
print("4. the Soloist key: behind Advanced, there on every Soloist box, "
      "opened when asked for OK")

# 5. explanations fold
folds = re.findall(r'<details class="more"[^>]*>\s*<summary data-i18n>([^<]+)</summary>', tab)
assert folds.count("What does this mean?") == 4, folds
assert "About switching account" in folds and "Advanced: the Soloist key" in folds
loose = [p for p in re.findall(r'<p class="dim small" data-i18n>(.*?)</p>',
                               re.sub(r"<details.*?</details>", "", tab, flags=re.S), re.S)
         if len(" ".join(p.split())) > 200]
assert not loose, [" ".join(p.split())[:60] for p in loose]
print("5. the long explanations are behind a tap OK")

print("\nall pwa_settings_rows checks passed")
