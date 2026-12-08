#!/usr/bin/env python3
"""AM-185: contracts/server/ - example JSON of the vibb server's wire shapes,
read in place by both sides' tests (a learning from vibb-launcher's
contracts/ folder).

Run standalone it checks the folder itself: every file parses, has a row
(or a mention) in its README, and is read by name by some other test; every
table row names a file that is there. Imported, it gives the other
contract tests `load()` and `same_shape()`."""
import glob
import json
import os
import re

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.path.join(REPO, "contracts", "server")


def load(name):
    with open(os.path.join(DIR, name), encoding="utf-8") as f:
        return json.load(f)


def _kind(v):
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "number"
    return type(v).__name__


def same_shape(fx, real, label="", maps=(), opaque=(), _at=""):
    """`real` has exactly the keys `fx` has, all the way down, and the
    same kinds of values (null matches anything: an optional value).
    Lists: each real element against the fixture's element with the same
    `id` (else its first). `maps`: paths (e.g. "status.entries", "" for
    the top) whose keys are ids, not names: each value against the
    fixture's first value. `opaque`: paths not looked into. `label`
    names the shape in a failure."""
    where = f"{label}: {_at or '.'}"
    if fx is None or real is None or _at in opaque:
        return
    assert _kind(fx) == _kind(real), \
        f"{where}: {_kind(real)} where the contract has {_kind(fx)}"
    if isinstance(fx, dict) and _at in maps:
        if fx:
            proto = next(iter(fx.values()))
            for v in real.values():
                same_shape(proto, v, label, maps, opaque, f"{_at}{{}}")
    elif isinstance(fx, dict):
        missing, extra = set(fx) - set(real), set(real) - set(fx)
        assert not missing and not extra, \
            f"{where}: missing {sorted(missing)}, extra {sorted(extra)}"
        for k in fx:
            same_shape(fx[k], real[k], label, maps, opaque,
                       f"{_at}.{k}" if _at else k)
    elif isinstance(fx, list) and fx:
        by_id = {x.get("id"): x for x in fx if isinstance(x, dict)}
        for x in real:
            proto = by_id.get(x.get("id"), fx[0]) if isinstance(x, dict) \
                else fx[0]
            same_shape(proto, x, label, maps, opaque, f"{_at}[]")


if __name__ == "__main__":
    # the checker itself: an extra key, a missing one, a wrong kind fail
    for fx, real in (({"a": 1}, {"a": 1, "b": 2}), ({"a": 1, "b": 2}, {"a": 1}),
                     ({"a": [{"x": 1}]}, {"a": [{"x": "1"}]}),
                     ({"a": True}, {"a": 1})):
        try:
            same_shape(fx, real, "self-check")
        except AssertionError:
            continue
        raise SystemExit(f"same_shape let {real} pass for {fx}")
    same_shape({"m": {"id1": [1]}}, {"m": {"other": [2, 3]}}, "", maps={"m"})

    readme = open(os.path.join(DIR, "README.md"), encoding="utf-8").read()
    files = sorted(os.path.basename(p) for p in glob.glob(os.path.join(DIR, "*"))
                   if not p.endswith("README.md"))
    rows = re.findall(r"^\| `([^`]+)` \|", readme, re.M)
    me = os.path.basename(__file__)
    tests = {os.path.basename(p): open(p, encoding="utf-8").read()
             for p in glob.glob(os.path.join(REPO, "tests", "*.py"))
             if os.path.basename(p) != me}
    for name in files:
        assert name.endswith(".json"), f"{name}: only JSON lives here"
        load(name)                                   # parses
        assert f"`{name}`" in readme, f"{name}: no row in the README"
        readers = [t for t, src in tests.items()
                   if f'"{name}"' in src or f"'{name}'" in src]
        assert readers, f"{name}: no test reads it"
    for name in rows:
        assert name in files, f"README row {name}: no such file"
    assert rows, "the README has no table"
    # the "Read by" column names tests that exist and do read the file
    for line in readme.splitlines():
        m = re.match(r"^\| `([^`]+)` \|.*\|([^|]*)\|\s*$", line)
        if not m:
            continue
        for t in re.findall(r"`tests/([\w.]+\.py)`", m.group(2)):
            assert t in tests, f"{m.group(1)}: reader {t} does not exist"
            assert f'"{m.group(1)}"' in tests[t], \
                f"{m.group(1)}: {t} does not read it"
    print(f"contract_server_files: {len(files)} files, all with a row and "
          f"a reader: OK")
