#!/usr/bin/env python3
"""content.py must load as a BARE SUBPROCESS, the way the sweep runs it
(library._sync_one: `python3 .../vibb/content.py sync <slug> <n> <kind>`).

There sys.path[0] is vibb/ itself, and vibb/token.py (since 2026-07-25)
shadowed stdlib `token`: concurrent.futures -> logging -> linecache ->
tokenize died on import, before any NRK/RSS download (found 2026-12-08,
the same failure storytel.py had in the field on 2026-08-15; that one is
tests/storytel_subprocess.py). content.py now drops its own dir from the
path first. This runs the real interpreter against the real file."""
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONTENT = os.path.join(REPO, "pi", "vibb", "content.py")

env = dict(os.environ, VIBB_CACHE=tempfile.mkdtemp(),
           VIBB_STATE=tempfile.mkdtemp())
env.pop("PYTHONPATH", None)
# no arguments: the module loads (every import at its top) and prints its
# usage — the line it can only reach after all of them
r = subprocess.run([sys.executable, CONTENT], capture_output=True, text=True,
                   env=env, timeout=60, cwd=tempfile.mkdtemp())
out = r.stdout + r.stderr
assert "EXACT_TOKEN_TYPES" not in out, "vibb/token.py shadowed stdlib token: " + out
assert "Traceback" not in out and out.startswith("usage:"), (r.returncode, out)
print("1. content.py loads as the sweep's bare subprocess OK")

# the fix is the first thing the file does: nothing above it imports
src = open(CONTENT, encoding="utf-8").read()
fix = src.index("del sys.path[0]")
first_other = min(src.index(f"\nimport {m}") for m in ("glob", "hashlib", "json"))
assert fix < first_other, "the path fix must run before the other imports"
print("2. the path fix comes before the other imports OK")
print("content_subprocess: OK")
