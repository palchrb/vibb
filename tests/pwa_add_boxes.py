#!/usr/bin/env python3
"""The server app's add form picks its boxes (owner 2026-12-08: "legg inn
en bryter per boks i legg til arket"), and a box's card shows the space
its hidden copies take (unticked entries keep their downloads).

 1. index.html has the #add-boxes area inside #add-form;
 2. opening the add sheet draws one switch per box, the chosen box on,
    and nothing at all on the box's own page (not SERVER);
 3. on the server the form PUTs /library WITHOUT ?box= and ticks exactly
    the switched-on boxes by the new entry's id; on the box the save path
    is unchanged (saveLibrary's default);
 4. boxFacts shows "Hidden copies" only when the report has some.
(Driven end to end against the real server in headless Chromium,
2026-12-08: both boxes ticked, the card's row in Norwegian.)
"""
import os
import re

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
html = open(os.path.join(REPO, "pi", "web", "index.html")).read()
js = open(os.path.join(REPO, "pi", "web", "app.js")).read()

# 1
form = html[html.index('<form id="add-form">'):]
form = form[:form.index("</form>")]
assert '<div id="add-boxes" class="field" hidden></div>' in form

# 2
fn = js[js.index("function renderAddBoxes()"):]
fn = fn[:fn.index("\n}\n")]
assert "f.hidden = !SERVER || !BOXES.length;" in fn
assert "cb.checked = !!BOX && b.id === BOX.id;" in fn
opener = js[js.index('$("#btn-add-open").addEventListener'):]
opener = opener[:opener.index("});")]
assert "renderAddBoxes();" in opener

# 3
sub = js[js.index('$("#add-form").addEventListener("submit"'):]
sub = sub[:sub.index("\n});\n")]
assert "const boxes = SERVER ? addBoxesChosen() : null;" in sub
assert '}, boxes ? "/library" : null);' in sub, "no ?box= tick on the server"
assert re.search(r'"/boxes/" \+ encodeURIComponent\(b\) \+ "/ticks",\s*'
                 r'\{ method: "POST", body: \{ add: \[id\] \} \}', sub)
save = js[js.index("async function saveLibrary(mutate, path) {"):]
save = save[:save.index("\n}\n")]
assert 'api(path || libPutPath(), { method: "PUT", body: fresh })' in save

# 4
facts = js[js.index("function boxFacts(b, dl) {"):]
facts = facts[:facts.index("\n}\n")]
assert "kept && kept.count > 0" in facts and 'T("Hidden copies")' in facts

print("pwa_add_boxes: OK")
