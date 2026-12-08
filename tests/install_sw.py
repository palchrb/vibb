#!/usr/bin/env python3
"""AM-187: install.sh records the commit it installed from, and the box
reports it to the server as `sw`.

 1. record_sw (install.sh's own function, run in bash against a temp
    checkout): on a branch -> {"rev": <short hash>, "branch": <name>};
    detached -> branch "detached"; a re-run with nothing new leaves the
    file alone; a checkout without .git (a tarball) removes an old record
 2. install.sh calls it after the vibb package, with the checkout root
    (the parent of pi/) and the path the daemon reads (paths.SW_FILE)
 3. the daemon's label: "<hash> (<branch>)"; no file, a bad file or a
    rev that is not hex -> None (the report's null)"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = open(os.path.join(REPO, "pi", "install.sh"), encoding="utf-8").read()


def fn(name):
    m = re.search(rf"^{name}\(\) \{{.*?^\}}\n", SRC, re.M | re.S)
    assert m, f"install.sh has no {name}()"
    return m.group(0)


TMP = tempfile.mkdtemp()
CO = os.path.join(TMP, "checkout")
os.makedirs(os.path.join(CO, "pi"))
DEST = os.path.join(TMP, "lib", "sw.json")
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", CO]


def git(*args):
    return subprocess.run(GIT + list(args), check=True, capture_output=True,
                          text=True).stdout.strip()


def record():
    script = ("set -euo pipefail\n" + fn("write_if_changed") + fn("record_sw")
              + f'record_sw "{CO}" "{DEST}"\n')
    subprocess.run(["bash", "-c", script], check=True)


# 1 ------------------------------------------------------------------------
subprocess.run(["git", "init", "-q", "-b", "server", CO], check=True)
with open(os.path.join(CO, "pi", "x"), "w") as f:
    f.write("x")
git("add", ".")
git("commit", "-q", "-m", "x")
short = git("rev-parse", "--short", "HEAD")
record()
assert json.load(open(DEST)) == {"rev": short, "branch": "server"}, open(DEST).read()
assert oct(os.stat(DEST).st_mode & 0o777) == "0o644"
mtime = os.stat(DEST).st_mtime_ns
record()
assert os.stat(DEST).st_mtime_ns == mtime, "an unchanged record is not rewritten"
git("checkout", "-q", "--detach")
record()
assert json.load(open(DEST)) == {"rev": short, "branch": "detached"}
shutil.rmtree(os.path.join(CO, ".git"))
record()
assert not os.path.exists(DEST), "a tarball install leaves no stale record"
record()   # and twice is fine (nothing to remove)
print("1. record_sw: branch, detached, unchanged, tarball OK")

# 2 ------------------------------------------------------------------------
call = 'record_sw "$(dirname "$SCRIPT_DIR")" /usr/local/lib/vibb-py/sw.json'
assert call in SRC, "install.sh records the checkout root"
i_pkg = SRC.index('for f in "$SCRIPT_DIR"/vibb/*.py; do')
assert i_pkg < SRC.index(call), "after the package is installed"
assert "safe.directory" in fn("record_sw"), \
    "root reads the owner's checkout: git's ownership check must not refuse"
sys.path.insert(0, os.path.join(REPO, "pi"))
os.environ.pop("VIBB_SW_FILE", None)
from vibb import paths  # noqa: E402
assert paths.SW_FILE == "/usr/local/lib/vibb-py/sw.json", paths.SW_FILE
print("2. install.sh calls it after the package, at the daemon's path OK")

# 3 ------------------------------------------------------------------------
probe = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
import daemon
f = os.environ["VIBB_SW_FILE"]
out = [daemon._sw_label()]
for body in ('{"rev": "ee3d7be", "branch": "server"}',
             '{"rev": "ee3d7be", "branch": "detached"}',
             '{"rev": "ee3d7be", "branch": ""}',
             '{"rev": "../etc", "branch": "x"}', 'not json', '[1]'):
    open(f, "w").write(body)
    out.append(daemon._sw_label())
print(json.dumps(out))
"""
env = dict(os.environ, VIBB_SW_FILE=os.path.join(TMP, "none", "sw.json"))
for k, v in {"VIBB_STATE": "state", "VIBB_CACHE": "cache", "VIBB_ART": "art",
             "VIBB_MEDIA": "media", "VIBB_RUN": "run"}.items():
    env[k] = os.path.join(TMP, v)
    os.makedirs(env[k], exist_ok=True)
for k, v in {"VIBB_SETTINGS": "settings.json", "VIBB_LIBRARY": "library.json",
             "VIBB_SERVER_FILE": "server.json", "VIBB_TOKEN_FILE": "api-token"}.items():
    env[k] = os.path.join(TMP, "etc", v)
os.makedirs(os.path.join(TMP, "etc"), exist_ok=True)
os.makedirs(os.path.dirname(env["VIBB_SW_FILE"]))
out = subprocess.run([sys.executable, "-c", probe, os.path.join(REPO, "pi")],
                     env=env, capture_output=True, text=True, check=True)
got = json.loads(out.stdout.strip().splitlines()[-1])
assert got == [None, "ee3d7be (server)", "ee3d7be (detached)", "ee3d7be",
               None, None, None], got
print("3. the daemon's label: '<hash> (<branch>)', else null OK")
print("install_sw: OK")
