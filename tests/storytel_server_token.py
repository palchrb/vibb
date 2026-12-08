#!/usr/bin/env python3
"""AM-184, the box's side: a linked box holds no Storytel password.

A fake vibb server on 127.0.0.1 serves the rows of
contracts/server/storytel_token_answers.json; Storytel's login is faked at
storytel._request (the one HTTP seam), so nothing leaves the machine.

 1. the session file is READ BACK (it used to be write-only): a jwt
    another process wrote, with its expiry, is used without a login; an
    expired one is not; a pre-AM-184 file (jwt + at) still counts.
 2. linked: _bearer() asks the server (POST storytel/token, the box key
    as the bearer), never logs in itself even with a password on the box;
    the jwt lands in the shared session file; the box's own storytel.json
    is deleted after the first ok (one log line, never the content).
 3. a held jwt is reused (no second ask); a 401 from Storytel asks once
    more with the dead jwt's fingerprint, and the call is retried.
 4. off / refused / busy: no token, a reason code, and no new ask before
    retry_after_s (every process: the state file); unreachable (502, or
    nothing listening): ServerUnreachable, no wait.
 5. ensure_token (the proactive ask): a still-valid jwt is good enough
    when the server is unreachable; with none it returns the reason.
 6. outbox_flush asks once for the whole queue, and keeps it on failure.
 7. the bare sync subprocess reads the link file and the session itself.
 8. the daemon: the state report says "server"; /storytel/credentials and
    /storytel/logout answer 409 managed-by-server; /storytel/status
    carries managed + the server's last answer.
 9. Sonos: the jwt is made sure of BEFORE anything is stamped; without
    one the start is refused with a reason code and nothing changes, a
    downloaded book is offered on the box (local_ok), /status carries
    storytel_refused; a held jwt means no ask at all.
10. the way home can carry the book the notice offers (POST /output
    target), and the screen's notice: A plays here, B dismisses.
11. the sweep asks once per pass, and skips Storytel without a token.
12. no jwt, password or box key in any log line."""
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
for k, v in {"VIBB_STATE": "state", "VIBB_CACHE": "cache", "VIBB_ART": "art",
             "VIBB_MEDIA": "media", "VIBB_RUN": "run"}.items():
    os.environ[k] = os.path.join(TMP, v)
    os.makedirs(os.environ[k], exist_ok=True)
ETC = os.path.join(TMP, "etc")
os.makedirs(ETC)
os.environ["VIBB_ETC"] = ETC
os.environ["VIBB_LIBRARY"] = os.path.join(ETC, "library.json")
os.environ["VIBB_SETTINGS"] = os.path.join(ETC, "settings.json")
os.environ["VIBB_SERVER_FILE"] = SERVER_FILE = os.path.join(ETC, "server.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(ETC, "api-token")
os.environ["VIBB_STORYTEL_CREDS"] = CREDS = os.path.join(ETC, "storytel.json")
os.environ.setdefault("VIBB_UI_PNG", "/dev/null")
for _k in list(os.environ):
    if _k.lower().endswith("_proxy"):
        os.environ.pop(_k)
sys.path.insert(0, os.path.join(REPO, "pi"))


class _Tee(io.TextIOBase):
    def __init__(self, real, buf):
        self.real, self.buf = real, buf

    def write(self, s):
        self.buf.write(s)
        return self.real.write(s)

    def flush(self):
        self.real.flush()


LOG = io.StringIO()
sys.stdout = _Tee(sys.stdout, LOG)
sys.stderr = _Tee(sys.stderr, LOG)

from vibb import storytel  # noqa: E402

with open(os.path.join(REPO, "contracts", "server",
                       "storytel_token_answers.json")) as f:
    ROWS = {r["name"]: r for r in json.load(f)["answers"]}

KEY = "BOX-KEY-never-in-a-log-0123456789abcdef"
PASSWORD = "box-own-password-42"
SEEN = []          # (auth header, body) per ask
FAKE = {"row": "ok", "n": 0}


class FakeServer(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        SEEN.append((self.headers.get("Authorization"), body, self.path))
        if self.path != "/api/box/v1/storytel/token":
            code, out = 404, {"error": "not found"}
        elif self.headers.get("Authorization") != f"Bearer b1.{KEY}":
            code, out = 401, {"error": "unlinked"}
        else:
            row = ROWS[FAKE["row"]]
            code, out = row["http"], dict(row["body"])
            if FAKE["row"] == "ok":
                FAKE["n"] += 1
                out["jwt"] = f"FAKE-JWT-{FAKE['n']}"
        raw = json.dumps(out).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)


SRV = ThreadingHTTPServer(("127.0.0.1", 0), FakeServer)
threading.Thread(target=SRV.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{SRV.server_address[1]}"

# Storytel itself: only the login and the api are faked; the fake vibb
# server is real HTTP through the original seam
ORIG_REQUEST = storytel._request
ST = {"logins": 0, "api_401": 0, "api": []}


def seam(url, method="GET", headers=None, data=None, timeout=15,
         follow=True):
    if "login.action" in url:
        ST["logins"] += 1
        return 200, {}, json.dumps({"accountInfo": {
            "jwt": f"LOGIN-JWT-{ST['logins']}"}}).encode()
    if url.startswith(storytel.API):
        ST["api"].append((headers or {}).get("Authorization"))
        if ST["api_401"]:
            ST["api_401"] -= 1
            return 401, {}, b""
        return 200, {}, b'{"items": {}}'
    return ORIG_REQUEST(url, method, headers, data, timeout, follow)


storytel._request = seam


def reset_session():
    storytel._jwt["value"], storytel._jwt["exp"] = None, 0.0
    for p in (storytel._SESSION_FILE, storytel._SERVER_STATE_FILE):
        try:
            os.remove(p)
        except OSError:
            pass


def write_session(obj):
    storytel._write_private(storytel._SESSION_FILE, obj)


def link(url=None):
    with open(SERVER_FILE, "w") as f:
        json.dump({"url": url or URL, "box_id": "b1", "key": KEY,
                   "pwa_url": "https://pwa.example", "linked_at": 1}, f)


def unlink():
    try:
        os.remove(SERVER_FILE)
    except OSError:
        pass


# 1 -------------------------------------------------------------------------
storytel.save_credentials("barn@example.org", PASSWORD)
reset_session()
write_session({"jwt": "OTHER-PROC-JWT", "at": time.time(),
               "exp": time.time() + 1800, "src": "login"})
assert storytel._bearer() == "OTHER-PROC-JWT" and ST["logins"] == 0, \
    "a jwt another process wrote must be used, not a new login"
reset_session()
write_session({"jwt": "EXPIRED-JWT", "at": time.time() - 4000,
               "exp": time.time() - 400, "src": "login"})
assert storytel._bearer() == "LOGIN-JWT-1" and ST["logins"] == 1
reset_session()
write_session({"jwt": "OLD-FORMAT-JWT", "at": time.time() - 600})
assert storytel._bearer() == "OLD-FORMAT-JWT" and ST["logins"] == 1
assert oct(os.stat(storytel._SESSION_FILE).st_mode & 0o777) == "0o600"
# a new password must not reuse the old account's shared session
storytel.save_credentials("barn@example.org", PASSWORD)
assert storytel._bearer() == "LOGIN-JWT-2"
print("1. the session file is read back, with its expiry OK")

# 2 -------------------------------------------------------------------------
reset_session()
link()
assert storytel.linked() and storytel.configured()
assert os.path.exists(CREDS)
jwt = storytel._bearer()
assert jwt == "FAKE-JWT-1", jwt
assert ST["logins"] == 2, "a linked box never logs in itself"
auth, body, _p = SEEN[-1]
assert auth == f"Bearer b1.{KEY}" and body == {}, (auth, body)
sess = json.load(open(storytel._SESSION_FILE))
assert sess["jwt"] == "FAKE-JWT-1" and sess["src"] == "server"
assert 3400 < sess["exp"] - time.time() <= 3540, sess
assert not os.path.exists(CREDS), "the box's own login goes after an ok"
assert LOG.getvalue().count("Storytel login is removed") == 1
assert storytel.server_status()["state"] == "ok"
print("2. linked: the jwt comes from the server, the box's password goes OK")

# 3 -------------------------------------------------------------------------
n = len(SEEN)
assert storytel._bearer() == "FAKE-JWT-1" and len(SEEN) == n, "held: no ask"
ST["api_401"] = 1
storytel.bookshelf()
assert len(SEEN) == n + 1, "one more ask after the 401"
assert SEEN[-1][1] == {"stale": hashlib.sha256(b"FAKE-JWT-1").hexdigest()[:16]}
assert ST["api"][-2:] == ["Bearer FAKE-JWT-1", "Bearer FAKE-JWT-2"], ST["api"]
assert ST["logins"] == 2
print("3. a held jwt is reused; a 401 asks again with the stale fingerprint OK")

# 4 -------------------------------------------------------------------------
for row, reason, wait in (("off", "server-off", storytel.SERVER_OFF_WAIT_S),
                          ("refused", "server-refused", 2400),
                          ("busy", "server-busy", 30)):
    reset_session()
    FAKE["row"] = row
    n = len(SEEN)
    try:
        storytel._bearer()
        raise AssertionError(f"{row} must not give a token")
    except storytel.ServerRefused as e:
        assert e.reason == reason and isinstance(e, RuntimeError), e
        assert e.retry_after_s == wait, (row, e.retry_after_s)
    assert len(SEEN) == n + 1
    assert storytel.server_status()["state"] == row
    try:
        storytel._bearer()
        raise AssertionError("inside retry_after_s: no token")
    except storytel.ServerRefused as e:
        assert e.reason == reason
    assert len(SEEN) == n + 1, f"{row}: no new ask before retry_after_s"
FAKE["row"] = "unreachable"
reset_session()
for _ in range(2):
    try:
        storytel._bearer()
        raise AssertionError("unreachable must raise")
    except storytel.ServerUnreachable as e:
        assert e.reason == "server-unreachable" and isinstance(e, OSError)
assert storytel.server_status()["state"] == "unreachable"
DEAD = "http://127.0.0.1:9"
link(DEAD)
try:
    storytel._bearer(timeout=2)
    raise AssertionError("nothing listening must raise")
except storytel.ServerUnreachable:
    pass
link()
FAKE["row"] = "ok"
assert storytel._bearer().startswith("FAKE-JWT-")
print("4. off/refused/busy wait out retry_after_s; unreachable raises OSError OK")

# 5 -------------------------------------------------------------------------
link(DEAD)
reset_session()
write_session({"jwt": "STILL-VALID", "at": time.time(),
               "exp": time.time() + 300, "src": "server"})
assert storytel.ensure_token(min_left_s=900, timeout=2) is None, \
    "a still-valid jwt is good enough when the server is away"
reset_session()
assert storytel.ensure_token(timeout=2) == "server-unreachable"
link()
reset_session()
n = len(SEEN)
assert storytel.ensure_token() is None and len(SEEN) == n + 1
assert storytel.ensure_token() is None and len(SEEN) == n + 1, \
    "a jwt with time to go: no second ask"
print("5. ensure_token: held beats unreachable, else a reason code OK")

# 6 -------------------------------------------------------------------------
link(DEAD)
reset_session()
for cid in ("111", "222", "333"):
    storytel.outbox_note(cid, 12.0)
assert storytel.outbox_flush() == 3
assert storytel.server_status()["state"] == "unreachable"
link()
n = len(SEEN)
assert storytel.outbox_flush() == 0 and len(SEEN) == n + 1, \
    "one ask for the whole queue"
print("6. outbox_flush: one ask for the queue, kept when it fails OK")

# 7 -------------------------------------------------------------------------
reset_session()
VIBB_DIR = os.path.join(REPO, "pi", "vibb")
code = ("import sys; sys.path[:0] = [sys.argv[1]]; import storytel; "
        "j = storytel._bearer(); print('GOT', j[:9]); "
        "print('LINKED', storytel.linked())")
env = dict(os.environ)
out = subprocess.run([sys.executable, "-c", code, VIBB_DIR], env=env,
                     capture_output=True, text=True, timeout=60)
assert out.returncode == 0, out.stderr[-500:]
assert "GOT FAKE-JWT-" in out.stdout and "LINKED True" in out.stdout, out
n = len(SEEN)
out = subprocess.run([sys.executable, "-c", code, VIBB_DIR], env=env,
                     capture_output=True, text=True, timeout=60)
assert "GOT FAKE-JWT-" in out.stdout and len(SEEN) == n, \
    "the second process uses the first one's jwt (the session file)"
print("7. the bare sync subprocess asks the server and shares the jwt OK")

# 8 -------------------------------------------------------------------------
import daemon  # noqa: E402
from vibb import token  # noqa: E402

assert daemon._server_report()["storytel"] == "server"
TOKEN = token.ensure()
HTTPD = ThreadingHTTPServer(("127.0.0.1", 0), daemon.Handler)
threading.Thread(target=HTTPD.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{HTTPD.server_address[1]}"


def call(path, method="GET", body=None):
    data = json.dumps(body or {}).encode() if method != "GET" else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Vibb-Token", TOKEN)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


for path, body in (("/storytel/credentials",
                    {"email": "x@example.org", "password": "pw"}),
                   ("/storytel/logout", {})):
    st, out = call(path, "POST", body)
    assert st == 409 and out == {"error": "managed-by-server",
                                 "pwa": "https://pwa.example"}, (path, st, out)
assert not os.path.exists(CREDS), "a 409 wrote nothing"
st, out = call("/storytel/status")
assert st == 200 and out["managed"] == "server" and out["configured"], out
assert out["server"]["state"] == "ok", out
assert "jwt" not in json.dumps(out).lower().replace("managed", ""), out
unlink()
assert daemon._server_report()["storytel"] in ("ok", "none")
st, out = call("/storytel/status")
assert "managed" not in out, out
link()
print("8. daemon: report 'server', 409 on the local login, status says "
      "who holds it OK")

# 9 -------------------------------------------------------------------------
from vibb import content  # noqa: E402

TARGET = "storytel:series:26175"
storytel.write_shelf(TARGET, "Kokosbananas", [
    {"consumable_id": "111", "title": "En", "order": 1,
     "duration_ms": 721893, "cover": "https://covers.example/1.jpg"},
    {"consumable_id": "222", "title": "To", "order": 2,
     "duration_ms": 700000, "cover": "https://covers.example/2.jpg"}])
with open(storytel.book_path(TARGET, "111"), "wb") as f:
    f.write(b"\xff\xfb audio")
daemon._renderer.read = lambda: {"renderer": "sonos", "uid": "RINCON_1",
                                 "name": "Stue"}
orch = daemon.ORCH
orch.target, orch.source = "https://example.org/pod.rss", "sonos"
PLAYED = []
orch._sonos_play_entry = lambda idx, start_s=0.0: (
    PLAYED.append(idx), {"source": "sonos", "target": orch.target,
                         "index": idx})[1]
link(DEAD)
reset_session()
r = orch.sonos_start_target(TARGET)
assert r == {"error": "storytel-server-unreachable",
             "reason": "server-unreachable", "local_ok": True}, r
assert orch.target == "https://example.org/pod.rss" and not PLAYED, \
    "a refused start changes nothing"
sr = orch.storytel_refused
assert sr["reason"] == "server-unreachable" and sr["target"] == TARGET
assert sr["local_ok"] is True
# book two is not downloaded: nothing to offer on the box
r = orch.sonos_start_target(TARGET, episode="222")
assert r["local_ok"] is False, r
# a held jwt: no ask at all, the start goes on to the speaker
write_session({"jwt": "HELD", "at": time.time(),
               "exp": time.time() + 1800, "src": "server"})
n = len(SEEN)
r = orch.sonos_start_target(TARGET)
assert not r.get("error") and PLAYED == [0], r
assert len(SEEN) == n and orch.storytel_refused is None
# the step/poller path: a failed mint is never silent either
orch.target = TARGET


def boom(cid, timeout=15):
    raise storytel.ServerUnreachable()


real_asset = storytel.asset_url
storytel.asset_url = boom
body = orch._sonos_body({"url": storytel.book_path(TARGET, "111"),
                         "id": "111", "title": "En"}, "RINCON_1", 0.0)
storytel.asset_url = real_asset
assert body.get("error") and orch.storytel_refused["local_ok"] is True
src = open(daemon.__file__, encoding="utf-8").read()
i = src.index("def sonos_start_target")
j = src.index("def _storytel_sonos_refused", i)
seg = src[i:j]
assert seg.index("_storytel.ensure_token(") < seg.index(
    "self.target, self.source, self.refused = target"), \
    "the token comes BEFORE anything is stamped"
st_src = src[src.index("    def status(self):"):]
assert 'out["storytel_refused"]' in st_src[:st_src.index("\n    def ", 10)]
link()
print("9. Sonos: token first, a refusal changes nothing and says why OK")

# 10 ------------------------------------------------------------------------
RESUMED = []
orch._sonos_refresh_live = lambda: None
orch._sonos_bookmark_now = lambda *a, **k: None
daemon._renderer.post = lambda *a, **k: (200, {})
daemon._renderer.write = lambda *a, **k: None
orch._resume_home = lambda t: RESUMED.append(t)
orch.sonos_kind = "url"
orch.target = "https://example.org/pod.rss"
orch._renderer_to_box(TARGET)
time.sleep(0.3)
assert RESUMED == [TARGET], RESUMED
assert orch.storytel_refused is None
assert "target=tgt if isinstance(tgt, str)" in src

import ui  # noqa: E402

app = ui.App.__new__(ui.App)
app.status = {"storytel_refused": {"reason": "server-unreachable",
                                   "target": TARGET, "local_ok": True,
                                   "at": 1234.5}}
app.dirty = False
POSTED = []
ui.api_get = lambda p, **k: {"output": "bt"}
ui.api_post = lambda p, b=None, **k: POSTED.append((p, b)) or {}
app._force_poll = lambda: None
assert app._storytel_refused()["reason"] == "server-unreachable"
app.handle_now("a")
time.sleep(0.3)
assert POSTED == [("/output", {"device": "bt", "target": TARGET})], POSTED
assert app._storytel_refused() is None, "A also dismisses it"
app.status["storytel_refused"] = dict(app.status["storytel_refused"],
                                      at=99.0, local_ok=False)
app.handle_now("a")
assert len(POSTED) == 1, "not downloaded: A only dismisses"
app.status["storytel_refused"]["at"] = 100.0
app.handle_now("b")
assert app._storytel_refused() is None and len(POSTED) == 1
print("10. the way home carries the book; the notice's A plays here, B ok OK")

# 11 ------------------------------------------------------------------------
lsrc = open(os.path.join(REPO, "pi", "vibb", "library.py"),
            encoding="utf-8").read()
k = lsrc.index("if n != 0 and storytel.is_storytel(e[\"target\"]):")
seg = lsrc[k:k + 1600]
assert "st_token is None and storytel.linked()" in seg
assert seg.index("storytel.ensure_token()") < seg.index("_sync_one(")
assert "if st_token:\n                    continue" in seg
assert lsrc.count("st_token = None") == 1
print("11. the sweep asks once per pass and waits without a token OK")

# 12 ------------------------------------------------------------------------
text = LOG.getvalue()
for secret in (KEY, PASSWORD, "FAKE-JWT", "LOGIN-JWT", "STILL-VALID",
               "OTHER-PROC-JWT"):
    assert secret not in text, f"{secret[:6]}... reached the log"
print("12. no jwt, password or key in the log OK")
SRV.shutdown()
HTTPD.shutdown()
print("\nSTORYTEL SERVER TOKEN OK — the password stays on the server, the "
      "box asks for an hour at a time, and says so when it cannot.")
