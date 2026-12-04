#!/usr/bin/env python3
"""AM-145: the phone app in Norwegian or English.

pi/web/i18n.js holds the words gettext-style, like the box's own screen:
the ENGLISH text is the key, a dictionary maps it to Norwegian, a
missing entry shows English. app.js and backup.html ask T("text",
{holes}); static HTML is marked with data-i18n* and translated in place.

Pins: every text the app can show has a Norwegian entry (a forgotten one
is silent — the parent just sees one English line); the {holes} in the
Norwegian are the English ones; nothing in the dictionary is unused; the
marks in the HTML are ones i18n.js can translate without eating a child
element; the language is the PHONE's (localStorage, else the phone's own
language); the picker sits first in Settings; and the new file really is
installed and served, with no cache list that could miss it."""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.request
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(REPO, "pi", "web")
I18N = os.path.join(WEB, "i18n.js")


def read(name):
    return open(os.path.join(WEB, name), encoding="utf-8").read()


def squash(s):
    return " ".join(s.split())


def node(script, **env):
    r = subprocess.run(["node", "-e", script], capture_output=True, text=True,
                       timeout=60, env=dict(os.environ, I18N=I18N, **env))
    assert r.returncode == 0, r.stderr
    return r.stdout


# --- what the dictionary holds -------------------------------------------
NO = json.loads(node(
    "console.log(JSON.stringify(require(process.env.I18N).NO))"))

# --- what app.js / backup.html ask for -----------------------------------
# T("...") shows a text now, N("...") marks one that is shown through
# T(variable) later. Only a single double-quoted literal can be checked,
# so anything else (a template string, "a" + "b") is refused.
CALL = re.compile(r'(?<![\w.$])[TN]\(\s*(.)')
LIT = re.compile(r'(?<![\w.$])[TN]\(\s*"((?:[^"\\]|\\.)*)"\s*([,)])')


def js_keys(src, where):
    keys = set()
    for m in CALL.finditer(src):
        line = src.count("\n", 0, m.start()) + 1
        ctx = src[m.start():m.start() + 60]
        lit = LIT.match(src, m.start())
        if m.group(1) != '"':
            # the definitions, and T(label) / T(ORDER_LABEL[...]): a
            # variable whose values are marked with N() where written
            assert re.match(r"[TN]\((text|label|ORDER_LABEL)\b", ctx), \
                f"{where}:{line}: {ctx!r}"
            continue
        assert lit, f"{where}:{line}: T() needs ONE plain string literal: {ctx!r}"
        keys.add(json.loads('"' + lit.group(1) + '"'))
    return keys


app = read("app.js")
backup = read("backup.html")
backup_js = backup[backup.index("<script>"):]
JS_KEYS = js_keys(app, "app.js") | js_keys(backup_js, "backup.html")
assert len(js_keys(app, "app.js")) > 150, "app.js lost its T() calls?"
assert "T(`" not in app and "T(`" not in backup_js


# --- what the HTML is marked with ----------------------------------------
INLINE = {"strong", "b", "code"}          # all data-i18n-html may contain


class Marks(HTMLParser):
    """Collect the key of every marked element the way i18n.js reads it:
    data-i18n = the text, data-i18n-html = the inner HTML, the two
    attribute marks = that attribute. An explicit value is the key."""

    def __init__(self, where):
        super().__init__(convert_charrefs=True)
        self.where, self.keys, self.open = where, set(), None
        self.attr_marks = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.open:
            mode, otag, buf = self.open
            assert mode == "html", (
                f"{self.where}: <{otag} data-i18n> contains <{tag}> — setting "
                "its text would delete that child; wrap the words in a <span>")
            assert tag in INLINE and not attrs, (
                f"{self.where}: data-i18n-html may only hold bare "
                f"{sorted(INLINE)}, found {self.get_starttag_text()}")
            buf.append(f"<{tag}>")
        for which in ("placeholder", "title"):
            if f"data-i18n-{which}" in a:
                key = a[f"data-i18n-{which}"] or a.get(which)
                assert key, f"{self.where}: <{tag}> data-i18n-{which} without a {which}"
                self.keys.add(squash(key))
                self.attr_marks += 1
        for attr, mode in (("data-i18n", "text"), ("data-i18n-html", "html")):
            if attr in a:
                assert not self.open, f"{self.where}: nested marks in <{tag}>"
                if a[attr]:
                    self.keys.add(a[attr])
                else:
                    self.open = (mode, tag, [])

    def handle_endtag(self, tag):
        if not self.open:
            return
        mode, otag, buf = self.open
        if tag == otag and not (mode == "html" and tag in INLINE):
            key = squash("".join(buf))
            assert key, f"{self.where}: an empty <{tag}> is marked"
            if mode == "html":
                # the browser's innerHTML must equal the source text, so
                # nothing that it would re-escape may be in there
                assert not re.search(r"[&]|<(?!/?(?:strong|b|code)>)", key), \
                    f"{self.where}: data-i18n-html with an entity: {key!r}"
            self.keys.add(key)
            self.open = None
        else:
            buf.append(f"</{tag}>")

    def handle_data(self, data):
        if self.open:
            self.open[2].append(data)


def html_keys(name):
    src = read(name)
    p = Marks(name)
    p.feed(src.split("<script>")[0])
    assert not p.open, f"{name}: unclosed marked element"
    return p


index = read("index.html")
m_index, m_backup = html_keys("index.html"), html_keys("backup.html")
HTML_KEYS = m_index.keys | m_backup.keys
assert len(m_index.keys) > 100 and len(m_backup.keys) > 15
assert m_index.attr_marks >= 15, "placeholders/titles lost their marks"

# 1. every text has a Norwegian entry
USED = JS_KEYS | HTML_KEYS
missing = sorted(USED - set(NO))
assert not missing, "no Norwegian for:\n  " + "\n  ".join(json.dumps(k, ensure_ascii=False) for k in missing)
for k, v in NO.items():
    assert isinstance(v, str) and v.strip(), f"empty Norwegian for {k!r}"
print(f"1. all {len(USED)} texts ({len(JS_KEYS)} from the scripts, "
      f"{len(HTML_KEYS)} from the HTML) have a Norwegian entry OK")

# 2. the holes are the same in both languages
HOLE = re.compile(r"\{(\w+)\}")
for k, v in NO.items():
    assert sorted(HOLE.findall(k)) == sorted(HOLE.findall(v)), \
        f"holes differ: {k!r} -> {v!r}"
    if "<" in k and k in m_index.keys | m_backup.keys:
        tags = re.compile(r"</?\w+>")
        assert sorted(tags.findall(k)) == sorted(tags.findall(v)), \
            f"markup differs: {k!r} -> {v!r}"
        assert "&" not in v
print("2. holes and inline markup match between English and Norwegian OK")

# 3. nothing in the dictionary is unused
unused = sorted(set(NO) - USED)
assert not unused, "dictionary entries nothing asks for:\n  " + "\n  ".join(unused)
print("3. no unused dictionary entry OK")

# 4. the layer itself, run under node: English is key and fallback, holes
#    fill, the phone's language picks the default, a stored choice wins,
#    and a broken localStorage is survived
BEHAVIOUR = r"""
const assert = require("assert");
function load(navLang, stored, broken) {
  delete require.cache[require.resolve(process.env.I18N)];
  globalThis.navigator = { language: navLang };
  globalThis.localStorage = broken
    ? { getItem() { throw new Error("denied"); } }
    : { getItem: (k) => (k === "vibb.lang" ? stored : null) };
  delete globalThis.document;
  return require(process.env.I18N);
}
for (const l of ["nb-NO", "nb", "nn-NO", "no", "NO-no"])
  assert.strictEqual(load(l, null).lang(), "no", l);
for (const l of ["en-US", "sv-SE", "da", "de-DE", "", undefined, "nob"])
  assert.strictEqual(load(l, null).lang(), "en", String(l));
assert.strictEqual(load("nb-NO", "en").lang(), "en");
assert.strictEqual(load("en-GB", "no").lang(), "no");
assert.strictEqual(load("en-GB", "klingon").lang(), "en");
assert.strictEqual(load("nb-NO", null, true).lang(), "no");

let i = load("nb-NO", null);
assert.strictEqual(i.T("Settings"), "Innstillinger");
assert.strictEqual(i.T("Screen off after"), "Skjerm av etter");
assert.strictEqual(i.T("Playing: {name}", { name: "Ronja {x}" }), "Spiller: Ronja {x}");
assert.strictEqual(i.T("not in the dictionary {n}", { n: 3 }), "not in the dictionary 3");
assert.strictEqual(i.T("toString"), "toString");
assert.strictEqual(i.setLang("en"), "en");
assert.strictEqual(i.T("Settings"), "Settings");
assert.strictEqual(i.T("Playing: {name}", { name: "Ronja" }), "Playing: Ronja");
assert.strictEqual(i.setLang("xx"), "en");
assert.strictEqual(i.LANG_KEY, "vibb.lang");

/* apply(): a page of marked elements goes Norwegian, back to English,
   and Norwegian again without a reload */
function el(attrs, text, html) {
  return { attrs, textContent: text, innerHTML: html,
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
    setAttribute(k, v) { this.attrs[k] = String(v); } };
}
const text = el({ "data-i18n": "" }, "\n   Screen off\n  after ");
const rich = el({ "data-i18n-html": "" }, "", JSON.parse(process.env.RICH));
const ph = el({ "data-i18n-placeholder": "", placeholder: "Password" });
const ti = el({ "data-i18n-title": "", title: "Shuffle" });
const plain = el({}, "Kokosbananas");
globalThis.navigator = { language: "nb-NO" };
globalThis.localStorage = { getItem: () => null };
globalThis.document = { documentElement: { lang: "en" },
  querySelectorAll(sel) {
    const a = sel.slice(1, -1);
    return [text, rich, ph, ti, plain].filter((e) => a in e.attrs);
  } };
delete require.cache[require.resolve(process.env.I18N)];
i = require(process.env.I18N);          // translates on load
assert.strictEqual(document.documentElement.lang, "nb");
assert.strictEqual(text.textContent, "Skjerm av etter");
assert.strictEqual(text.attrs["data-i18n"], "Screen off after");
assert.strictEqual(rich.innerHTML, i.NO[JSON.parse(process.env.RICH)]);
assert.strictEqual(ph.attrs.placeholder, "Passord");
assert.strictEqual(ti.attrs.title, i.NO["Shuffle"]);
i.setLang("en");
assert.strictEqual(document.documentElement.lang, "en");
assert.strictEqual(text.textContent, "Screen off after");
assert.strictEqual(rich.innerHTML, JSON.parse(process.env.RICH));
assert.strictEqual(ph.attrs.placeholder, "Password");
assert.strictEqual(ti.attrs.title, "Shuffle");
i.setLang("no");
assert.strictEqual(text.textContent, "Skjerm av etter");
assert.strictEqual(plain.textContent, "Kokosbananas");
console.log("ok");
"""
rich_key = next(k for k in sorted(m_index.keys) if "<strong>" in k)
assert node(BEHAVIOUR, RICH=json.dumps(rich_key)).strip() == "ok"
print("4. T(), the phone-language default, the stored choice and "
      "in-place re-translation behave (node) OK")

# 5. the box's own words for the same thing (pi/vibb/strings.py MENU)
sys.path.insert(0, os.path.join(REPO, "pi"))
from vibb import strings  # noqa: E402

# (the box's 16-letter title row says just "Bluetooth"; the phone has room)
same = [k for k in NO if k in strings.MENU and k != "Bluetooth speaker"]
assert len(same) >= 12, same
for k in same:
    assert NO[k] == strings.MENU[k], \
        f"{k!r}: phone says {NO[k]!r}, the box says {strings.MENU[k]!r}"
for en, no in (("Screen off after", "Skjerm av etter"), ("Library", "Bibliotek"),
               ("Settings", "Innstillinger"), ("Shuffle on", "Blanding på")):
    assert NO[en] == no, (en, NO[en])
assert NO["Volume cap (child safety, every output)"].startswith("Maks volum")
assert NO["Auto-off when idle"].startswith("Slå av selv")
assert NO["Browsing style (on the box screen)"].startswith("Visning")
print(f"5. {len(same)} texts shared with the box's menus read the same OK")

# 6. the picker: first card in Settings, a bilingual heading, two
#    buttons, and app.js stores the choice through its safe wrapper
settings = index[index.index('<section id="tab-settings"'):]
first_card = settings[settings.index('<div class="card"'):]
first_card = first_card[:first_card.index("</div>\n  <div class=\"card\"")]
assert 'id="lang-card"' in first_card.split(">")[0] + ">"
assert "<h2>Språk / Language</h2>" in first_card, "found in either language"
assert re.search(r'<button type="button" data-lang="no">Norsk</button>\s*'
                 r'<button type="button" data-lang="en">English</button>', first_card)
assert "data-i18n>Remembered on this phone only." in first_card
assert "storeSet(I18N.LANG_KEY, I18N.setLang(b.dataset.lang));" in app
assert 'b.classList.toggle("on", !!I18N && b.dataset.lang === I18N.lang())' in app
assert "redrawTexts();" in app, "what app.js drew is drawn again in the new language"
# without i18n.js (an old cached page, the node shims) app.js still runs
assert 'const I18N = typeof VIBB_I18N !== "undefined" ? VIBB_I18N : null;' in app
assert 'const I18N = typeof VIBB_I18N !== "undefined" ? VIBB_I18N : null;' in backup_js
print("6. the language card leads Settings; the choice is stored per phone OK")

# 7. names are never translated: nothing that comes from the library, a
#    speaker or a network is the first argument of T()
for bad in (r"T\(\s*e\.name", r"T\(\s*s\.name", r"T\(\s*d\.name", r"T\(\s*n\.ssid",
            r"T\(\s*g\.name", r"T\(\s*ep\.title", r"T\(\s*st\.title", r"T\(\s*c\.name",
            r"T\(\s*e\.message", r"T\(\s*r\.output"):
    assert not re.search(bad, app), bad
print("7. content names and the box's own error text bypass T() OK")

# 8. installed and served. install.sh copies the whole folder; the daemon
#    serves any flat file in it; both pages load i18n.js BEFORE their own
#    script; and there is no service worker / cache list to fall out of.
inst = open(os.path.join(REPO, "pi", "install.sh"), encoding="utf-8").read()
assert 'for f in "$SCRIPT_DIR"/web/*; do' in inst
assert 'install_if_changed 644 "$f" "/usr/share/vibb/web/$(basename "$f")"' in inst
assert index.index('<script src="i18n.js"></script>') < index.index('<script src="app.js"></script>')
assert backup.index('<script src="i18n.js"></script>') < backup.index("<script>")
for name in sorted(os.listdir(WEB)):
    if name.endswith((".js", ".html", ".json")):
        assert "serviceWorker" not in read(name), f"{name}: a cache list to keep?"

TMP = tempfile.mkdtemp()
os.environ["VIBB_STATE"] = TMP
os.environ["VIBB_CACHE"] = tempfile.mkdtemp()
os.environ["VIBB_RUN"] = TMP
os.environ["VIBB_LIBRARY"] = os.path.join(TMP, "lib.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(TMP, "api-token")
os.environ["VIBB_WEB"] = WEB
import daemon  # noqa: E402

srv = ThreadingHTTPServer(("127.0.0.1", 0), daemon.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
with urllib.request.urlopen(
        f"http://127.0.0.1:{srv.server_address[1]}/i18n.js", timeout=5) as r:
    body = r.read().decode("utf-8")
    assert r.status == 200 and "javascript" in r.headers["Content-Type"], r.headers
    assert r.headers["Cache-Control"] == "no-cache", "a new dictionary must not wait an hour"
assert body == open(I18N, encoding="utf-8").read()
srv.shutdown()
print("8. i18n.js is installed with the folder and served without a token, "
      "loaded before the page scripts OK")

print("ALL OK")
