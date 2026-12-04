#!/usr/bin/env python3
"""AM-163: the box KNOWS when a new Soloist version is out — it fetches
the newer build once a week, reads its version and keeps the archive
STAGED beside the binary. It installs nothing by that; the phone app's
button installs exactly the staged file.

There is no changelog and no "latest version" anywhere: `soloist
--version` after the download is the only source (checked 2026-12-04).

  1. version or build: the first three numbers are the version, the
     fourth moves with every (about daily) build
  2. a timer run with a newer build on the CDN and 82 days left: the
     archive is downloaded, CRC-checked, its `soloist --version` read,
     and recorded as staged — the binary is NOT touched, nobody notified
  3. once a week and not more: the next day's build is only checked (one
     1-byte round trip); after 7 days it replaces the staged one; the
     very build that is staged is never fetched twice
  4. the same gates as a real download: a playing Bluetooth speaker
     skips the run with no network; a run that hits its budget keeps the
     partial and the next one RESUMES with Range
  5. an archive that is no good (CRC, or a binary that will not run)
     stages nothing, keeps what was staged, and is not fetched again at
     every run
  6. the button (the wish, AM-156) installs the STAGED build: no CDN
     request at all, also under a playing Bluetooth speaker; .prev kept,
     the sidecar notified, the staged file and the wish gone
  7. a staged file that is corrupt or gone: the wish falls back to the
     download — behind the Bluetooth gate, like before
  8. the automatic install at <= 60 days left is what it was: the CDN's
     build, downloaded; it ends what was staged
  9. VIBB_SOLOIST_STAGE_DAYS=0 turns the staging off
"""
import io
import json
import os
import sys
import tarfile
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
os.environ["VIBB_STATE"] = TMP
os.environ["VIBB_RUN"] = TMP
os.environ["VIBB_SOLOIST_UPDATE_STATE"] = os.path.join(TMP, "update.json")
os.environ.pop("VIBB_SOLOIST_STAGE_DAYS", None)
sys.path.insert(0, os.path.join(REPO, "pi"))
from vibb import soloist_update as U  # noqa: E402

REAL = "soloist 1.4.0.23 build 1795802503 (20261127) (gcedbef4d51) (linux/aarch64)"

# 1. version or build
assert U.parse_version(REAL) == {"version": "1.4.0.23", "build": 1795802503,
                                 "build_date": "2026-11-27"}
assert U.parse_version("2026-09-06 07:00:23.796: " + REAL)["version"] == "1.4.0.23", \
    "the child's banner carries a log stamp in front"
assert U.parse_version("soloist 2.0.0.4")["build"] is None
assert U.parse_version("no such thing") is None and U.parse_version(None) is None
assert U.compare("1.4.0.23", "2.0.0.4") == (True, "version")
assert U.compare("1.4.0.23", "1.5.0.1") == (True, "version")
assert U.compare("1.4.0.23", "1.4.1.23") == (True, "version")
assert U.compare("1.4.0.23", "1.4.0.33") == (True, "build")
assert U.compare("1.4.0.33", "1.4.0.23") == (False, "build")
assert U.compare("1.4.0.23", "1.4.0.23") == (False, "build")
assert U.compare("2.0.0.4", "1.4.0.40") == (False, "version"), "a step back is not newer"
assert U.compare("1.4.0.9", "1.4.0.10") == (True, "build"), "numbers, not text"
assert U.compare(None, "2.0.0.4") == (True, None)
print("1. the first three numbers are the version, the fourth the build OK")


def line(version, build=1795802503, date="20261127"):
    return f"soloist {version} build {build} ({date}) (gcedbef4d51) (linux/aarch64)"


def make_archive(version, pad=0, rc=0):
    script = f"#!/bin/sh\necho '{line(version)}'\nexit {rc}\n".encode()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in (("CHANGELOG.md", os.urandom(pad) or b"- things\n"),
                           ("soloist", script)):
            ti = tarfile.TarInfo(name); ti.size = len(data); ti.mode = 0o755
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


CDN = {"body": make_archive("1.4.0.23"), "etag": '"e1"', "corrupt": False, "hits": []}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = CDN["body"]
        crc = U.crc32c_b64(U.crc32c(body) ^ (1 if CDN["corrupt"] else 0))
        inm = self.headers.get("If-None-Match")
        rng = self.headers.get("Range")
        CDN["hits"].append((inm, rng))
        if inm and inm == CDN["etag"]:
            self.send_response(304); self.end_headers(); return
        start, end = 0, len(body) - 1
        code = 200
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start = int(a); end = int(b) if b else end; code = 206
        chunk = body[start:end + 1]
        self.send_response(code)
        self.send_header("ETag", CDN["etag"])
        self.send_header("Content-Length", str(len(chunk)))
        self.send_header("x-amz-checksum-crc32c", crc)
        self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(body)}")
        self.end_headers()
        self.wfile.write(chunk)

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}/soloist_release_arm64.tar.gz"
NOTIFIED = []
HEALTH = {"state": "ok", "days_left": 82, "build": REAL}


class Side(BaseHTTPRequestHandler):
    def do_POST(self):
        NOTIFIED.append(self.path); self.send_response(200); self.end_headers(); self.wfile.write(b"{}")

    def do_GET(self):
        out = json.dumps(HEALTH).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(out))); self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


side = ThreadingHTTPServer(("127.0.0.1", 0), Side)
threading.Thread(target=side.serve_forever, daemon=True).start()
U.SIDECAR = f"http://127.0.0.1:{side.server_address[1]}"
U.clock_trusted = lambda: True
U._busy = lambda: None
LOG = []
U.log = LOG.append
U.WAIT_BUSY_S, U.WAIT_POLL_S = 0.2, 0.05
BIN = os.path.join(TMP, "bin", "soloist"); os.makedirs(os.path.dirname(BIN))
STAGED = BIN + ".staged.tar.gz"
TMPF = BIN + ".download.tmp"


def put_binary(version):
    with open(BIN, "w") as f:
        f.write(f"#!/bin/sh\necho '{line(version)}'\n")
    os.chmod(BIN, 0o755)


def a_week_later():
    st = U.state()
    st["stage_at"] -= 7 * 86400 + 1
    U._save(st)


def full_gets():
    """CDN requests that carried a body: everything but the 1-byte check."""
    return [h for h in CDN["hits"] if h[1] != "bytes=0-0"]


def no_leftovers():
    left = sorted(f for f in os.listdir(os.path.dirname(BIN))
                  if f.endswith((".tmp", ".meta", ".new")))
    assert not left, left


put_binary("1.4.0.23")
U._save({"etag": '"e1"'})
assert U.STAGE_DAYS == 7, "once a week (owner, 2026-12-04)"
assert U.update(URL, BIN, budget_s=30)["result"] == "current"
assert not os.path.exists(STAGED)

# 2. a newer build, 82 days left: staged, not installed
CDN["body"], CDN["etag"] = make_archive("1.4.0.33"), '"e2"'
before = open(BIN).read()
CDN["hits"].clear(); NOTIFIED.clear()
r = U.update(URL, BIN, budget_s=30)
assert r == {"result": "staged", "etag": '"e2"', "version": line("1.4.0.33")}, r
assert open(BIN).read() == before and not os.path.exists(BIN + ".prev"), "nothing is installed"
assert NOTIFIED == [], "and the sidecar has nothing to restart for"
assert open(STAGED, "rb").read() == CDN["body"]
st = U.state()
sg = st["staged"]
assert set(sg) == {"etag", "length", "crc32c", "version", "at"}, sg
assert sg["etag"] == '"e2"' and sg["length"] == len(CDN["body"]) \
    and sg["crc32c"] == U.crc32c_b64(U.crc32c(CDN["body"])) and sg["version"] == line("1.4.0.33")
assert abs(sg["at"] - time.time()) < 30 and st["stage_at"] == sg["at"]
assert st["etag"] == '"e1"', "the INSTALLED build's etag is still the one to ask the CDN about"
assert st["installed"]["line"] == line("1.4.0.23"), "what is on disk, read from the binary itself"
assert len(full_gets()) == 1
no_leftovers()
s = U.summary(BIN, HEALTH)
assert s["installed"]["version"] == "1.4.0.23" and s["installed"]["days_left"] == 82
assert s["available"] == {"version": "1.4.0.33", "staged_at": sg["at"],
                          "newer": True, "kind": "build"}, s
print("2. a newer build with 82 days left is staged: verified, version read, "
      "nothing installed OK")

# 3. once a week
CDN["body"], CDN["etag"] = make_archive("2.0.0.1"), '"e3"'
CDN["hits"].clear()
r = U.update(URL, BIN, budget_s=30)
assert r["result"] == "not-yet" and "82 days" in r["why"], r
assert CDN["hits"] == [('"e1"', "bytes=0-0")], f"the day after: only the check: {CDN['hits']}"
assert U.state()["staged"]["etag"] == '"e2"' and U.state()["available"]["etag"] == '"e3"'
for _ in range(3):
    U.update(URL, BIN, budget_s=30)
assert full_gets() == [], "and so on for the rest of the week"
a_week_later()
CDN["body"], CDN["etag"] = make_archive("2.0.0.4"), '"e4"'
CDN["hits"].clear()
r = U.update(URL, BIN, budget_s=30)
assert r["result"] == "staged" and r["version"] == line("2.0.0.4"), r
assert open(STAGED, "rb").read() == CDN["body"], "ONE staged archive: the new one replaced the old"
assert [f for f in os.listdir(os.path.dirname(BIN)) if "staged" in f] == [os.path.basename(STAGED)]
assert U.state()["staged"]["etag"] == '"e4"' and open(BIN).read() == before
assert U.summary(BIN, HEALTH)["available"]["kind"] == "version"
a_week_later()
CDN["hits"].clear()
r = U.update(URL, BIN, budget_s=30)
assert r["result"] == "not-yet" and full_gets() == [], \
    f"the build that is staged is not fetched twice: {r} {CDN['hits']}"
print("3. staged once a week and not more; a new one replaces the old; "
      "never the same build twice OK")

# 4. the download's own gates
CDN["body"], CDN["etag"] = make_archive("2.0.0.5", pad=300000), '"e5"'
U._busy = lambda: "a2dp"
U._urgent = lambda dest: False
CDN["hits"].clear()
r = U.update(URL, BIN, budget_s=30)
assert r == {"result": "skipped", "why": "busy"} and CDN["hits"] == [], \
    f"a playing Bluetooth speaker holds the staging like any download: {r}"
U._busy = lambda: None
stage_at = U.state()["stage_at"]
r = U.update(URL, BIN, budget_s=0)                    # zero budget: the first block only
assert r["result"] == "deferred" and r.get("staging") is True, r
assert 0 < os.path.getsize(TMPF) < len(CDN["body"])
assert json.load(open(TMPF + ".meta"))["etag"] == '"e5"'
assert U.state()["staged"]["etag"] == '"e4"' and U.state()["stage_at"] == stage_at, \
    "half a download is not a staging: the old one stands, the week has not started"
assert open(BIN).read() == before
CDN["hits"].clear()
r = U.update(URL, BIN, budget_s=30)
assert r["result"] == "staged" and r["version"] == line("2.0.0.5"), r
assert any(h[1] and h[1] != "bytes=0-0" and h[1].startswith("bytes=") for h in CDN["hits"]), \
    f"the second run must RESUME with Range: {CDN['hits']}"
assert open(STAGED, "rb").read() == CDN["body"] and "pending" not in U.state()
no_leftovers()
print("4. the Bluetooth gate holds it; a budget stop keeps the partial and "
      "the next run resumes OK")

# 5. an archive that is no good
a_week_later()
good = open(STAGED, "rb").read()
CDN["body"], CDN["etag"], CDN["corrupt"] = make_archive("2.0.0.6"), '"e6"', True
r = U.update(URL, BIN, budget_s=30)
assert r["result"] == "not-yet" and "crc32c mismatch" in r["error"], r
assert open(STAGED, "rb").read() == good and U.state()["staged"]["etag"] == '"e5"'
assert open(BIN).read() == before
no_leftovers()
CDN["hits"].clear()
U.update(URL, BIN, budget_s=30)
assert full_gets() == [], "13 MB of a bad archive is not fetched again at every run"
CDN["corrupt"] = False
a_week_later()
CDN["body"], CDN["etag"] = make_archive("2.0.0.7", rc=1), '"e7"'    # will not run here
r = U.update(URL, BIN, budget_s=30)
assert r["result"] == "not-yet" and "--version" in r["error"], r
assert open(STAGED, "rb").read() == good and U.state()["staged"]["etag"] == '"e5"', \
    "a build that does not even start is never offered"
assert open(BIN).read() == before
no_leftovers()
print("5. a corrupt archive, or a binary that will not run: nothing staged, "
      "the old one kept, no refetch every run OK")

# 6. the button installs what is staged — no network, also under Bluetooth
CDN["body"], CDN["etag"] = make_archive("2.0.0.9"), '"e9"'           # newer still on the CDN
U.ask()
U._busy = lambda: "a2dp"
CDN["hits"].clear(); NOTIFIED.clear()
REJECTED = [{"version": "1.3.9.1", "etag": '"r"', "at": 1790000000, "why": "?"}]
U._save({**U.state(), "rejected": REJECTED})
stage_at = U.state()["stage_at"]
t0 = time.monotonic()
r = U.update(URL, BIN, budget_s=30)
assert r == {"result": "updated", "etag": '"e5"', "version": line("2.0.0.5"),
             "from": "staged"}, r
assert CDN["hits"] == [], f"what the app showed is on disk — no request at all: {CDN['hits']}"
assert time.monotonic() - t0 < U.WAIT_BUSY_S + 5
assert line("2.0.0.5") in open(BIN).read() and open(BIN + ".prev").read() == before
assert not os.path.exists(STAGED), "an install removes the staged archive"
st = U.state()
assert st["etag"] == '"e5"' and st["version"] == line("2.0.0.5") and "staged" not in st
assert st["stage_at"] == stage_at, "the weekly clock outlives the install"
assert st["rejected"] == REJECTED, "and so does another part's list of builds given up on"
assert st["installed"]["line"] == line("2.0.0.5")
assert not U.asked(), "carried out: the wish is gone"
assert NOTIFIED == ["/soloist/updated"], NOTIFIED
no_leftovers()
s = U.summary(BIN, HEALTH)
assert s["installed"]["version"] == "2.0.0.5" and s["available"] is None and s["asked"] is False
assert s["installed"]["days_left"] is None, \
    "the child still runs the old build: its days are not this binary's"
U._busy = lambda: None
print("6. the wish installs the staged build: no CDN request, Bluetooth or "
      "not; .prev kept, sidecar notified OK")

# 7. a staged file that is corrupt or gone: the wish downloads instead
HEALTH.update(build=line("2.0.0.5"))
a_week_later()
CDN["body"], CDN["etag"] = make_archive("2.0.0.9", pad=4000), '"e9b"'
r = U.update(URL, BIN, budget_s=30)
assert r["result"] == "staged" and r["version"] == line("2.0.0.9"), r
# not just broken: ANOTHER archive that opens and runs, of the very same
# length — only the recorded CRC can tell it is not what the app showed
other = make_archive("6.6.6.6")
other += b"\0" * (os.path.getsize(STAGED) - len(other))
open(STAGED, "wb").write(other)
assert U.summary(BIN, HEALTH)["available"]["version"] == "2.0.0.9"
CDN["body"], CDN["etag"] = make_archive("2.0.0.10"), '"e10"'
U.ask()
U._busy = lambda: "a2dp"
CDN["hits"].clear()
r = U.update(URL, BIN, budget_s=30)
assert r == {"result": "skipped", "why": "busy"} and CDN["hits"] == [], \
    f"no good staged file means a download — and THAT waits for Bluetooth: {r}"
assert U.asked() and line("2.0.0.5") in open(BIN).read(), \
    "a staged file that fails its CRC is never installed"
assert not os.path.exists(STAGED) and "staged" not in U.state()
U._busy = lambda: None
r = U.update(URL, BIN, budget_s=30)
assert r["result"] == "updated" and r["version"] == line("2.0.0.10") and "from" not in r, r
assert len(full_gets()) == 1 and not U.asked()
# ... and gone from the disk altogether
HEALTH.update(build=line("2.0.0.10"))
a_week_later()
CDN["body"], CDN["etag"] = make_archive("2.0.0.11"), '"e11"'
assert U.update(URL, BIN, budget_s=30)["result"] == "staged"
os.remove(STAGED)
assert U.summary(BIN, HEALTH)["available"] is None, "no file, nothing to offer"
CDN["body"], CDN["etag"] = make_archive("2.0.0.12"), '"e12"'
U.ask()
CDN["hits"].clear()
r = U.update(URL, BIN, budget_s=30)
assert r["result"] == "updated" and r["version"] == line("2.0.0.12"), r
assert len(full_gets()) == 1 and not U.asked() and "staged" not in U.state()
no_leftovers()
print("7. a corrupt or missing staged file: the wish falls back to the "
      "download, behind the Bluetooth gate OK")

# 8. the automatic install at <= 60 days is what it was
HEALTH.update(build=line("2.0.0.12"), days_left=61)
a_week_later()
CDN["body"], CDN["etag"] = make_archive("2.0.0.13"), '"e13"'
assert U.update(URL, BIN, budget_s=30)["result"] == "staged"
assert line("2.0.0.12") in open(BIN).read()
assert U.DOWNLOAD_WHEN_DAYS_LEFT == 60 and U.URGENT_DAYS_LEFT == 7
CDN["body"], CDN["etag"] = make_archive("2.0.0.14"), '"e14"'
CDN["hits"].clear()
r = U.update(URL, BIN, budget_s=30)
assert r["result"] == "not-yet" and full_gets() == [], "61 days: still only the button installs"
HEALTH.update(days_left=60)
NOTIFIED.clear()
r = U.update(URL, BIN, budget_s=30)
assert r == {"result": "updated", "etag": '"e14"', "version": line("2.0.0.14")}, r
assert len(full_gets()) == 1, "the CDN's build, downloaded — not the staged one"
assert line("2.0.0.14") in open(BIN).read() and NOTIFIED == ["/soloist/updated"]
assert not os.path.exists(STAGED) and "staged" not in U.state(), "an install ends what was staged"
assert U.state()["rejected"] == REJECTED and "stage_at" in U.state()
U._busy = lambda: "a2dp"                              # and the gate is what it was
CDN["body"], CDN["etag"] = make_archive("2.0.0.15"), '"e15"'
CDN["hits"].clear()
assert U.update(URL, BIN, budget_s=30) == {"result": "skipped", "why": "busy"} and CDN["hits"] == []
U._busy = lambda: None
no_leftovers()
print("8. at 60 days left the box installs the CDN's build by itself, as "
      "before; the staged one goes OK")

# 9. the switch
HEALTH.update(build=line("2.0.0.14"), days_left=82)
U._save({k: v for k, v in U.state().items() if k != "stage_at"})
U.STAGE_DAYS = 0
CDN["hits"].clear()
r = U.update(URL, BIN, budget_s=30)
assert r["result"] == "not-yet" and full_gets() == [] and not os.path.exists(STAGED), r
U.STAGE_DAYS = 7
assert U.update(URL, BIN, budget_s=30)["result"] == "staged"
# and the unit does not end "failed" for a run that staged something
_update = U.update
U.update = lambda force=False: {"result": "staged"}
assert U.main([]) == 0
U.update = _update
print("9. VIBB_SOLOIST_STAGE_DAYS=0 turns the staging off OK")

# 10. AM-164 meets AM-163: a staged build is an install like any other —
#     on trial when it goes in, never if this box has rejected it
st = U.state()
assert st.get("staged") and os.path.exists(STAGED), "section 9 left a build staged"
sg = dict(st["staged"])
for k in ("trial", "prev", "trial_failed"):
    st.pop(k, None)
U._save(st)
U.ask()
r = U.update(URL, BIN, budget_s=30)
assert r.get("from") == "staged" and r["result"] == "updated", r
st = U.state()
assert st.get("trial") and st["trial"]["etag"] == sg["etag"], \
    f"the button's install begins a trial too: {st.get('trial')}"
assert st["trial"]["prev_version"] and st.get("prev"), st
# ...a rejected build is not staged again, and one staged before it was
# rejected is dropped, not installed — the wish goes on to the CDN
HEALTH.update(build=sg["version"], days_left=82)
CDN["body"], CDN["etag"] = make_archive("2.0.1.1"), '"bad"'
U._save({k: v for k, v in U.state().items() if k not in ("stage_at", "trial", "prev")})
assert U.update(URL, BIN, budget_s=30)["result"] == "staged"
assert U.state()["staged"]["etag"] == '"bad"'
U._save({**U.state(), "rejected": [{"etag": '"bad"', "version": line("2.0.1.1"),
                                    "at": time.time(), "why": "no sound"}]})
U.ask()
CDN["hits"].clear()
before_bin = open(BIN).read()
r = U.update(URL, BIN, budget_s=30)
assert r.get("from") != "staged" and open(BIN).read() == before_bin, \
    f"a build this box rolled back must not come in through the button: {r}"
assert not os.path.exists(STAGED) and "staged" not in U.state()
assert U.asked(), "the wish is kept for the next build"
U._save({k: v for k, v in U.state().items() if k != "stage_at"})
U._ask_done()
CDN["hits"].clear()
r = U.update(URL, BIN, budget_s=30)
assert r["result"] == "not-yet" and full_gets() == [], \
    f"a rejected build is not fetched again just to read its version: {r}"
print("10. a staged install is on trial; a rejected build is neither staged "
      "nor installed by the button OK")

print("\nall soloist_staging checks passed")
