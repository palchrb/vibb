#!/usr/bin/env python3
"""Phase 4c, the box's half: settings as desired state on the server.

A. against the contract files (the link's own requests faked):
   the wait sends s=<rev seen> and reads settings_rev
   (wait_answer_settings.json); GET settings (settings_answer.json) ->
   only the keys that differ are applied; the applied rev is kept in
   server-link.json; the report carries {base_rev, values} with
   state_report.json's keys and never server_url; a value the box's
   table refuses (and server_url, an unknown key) is skipped and logged,
   the rest applied; an engine-restarting key is held while Spotify
   plays (the applied rev stays) and applied once it stops; a link
   without the settings hooks sends no s and reports settings null.
B. end to end against the REAL server (its own process) with the
   daemon's own load_settings / update_settings:
   1. the first contact seeds the server from the box's values;
   2. a change in the server app while the box is "off" (no turn) is
      applied at its next contact, and the app shows nothing waiting;
   3. a local edit (PUT /settings on the box) is adopted by the server;
   4. both: the box's edit first, the app's later: the later one wins;
   5. the bitrate waits while Spotify plays (no engine restart), the app
      shows it waiting; applied after, the restart made once;
   6. unlinking leaves the values; the link forgets the rev;
   7. no server_url in any report, none in any server answer.
Not covered: the real screen re-reading the settings (ui.py polls them)."""
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TMP = tempfile.mkdtemp()
for k, v in {"VIBB_STATE": "state", "VIBB_CACHE": "cache", "VIBB_ART": "art",
             "VIBB_MEDIA": "media", "VIBB_RUN": "run"}.items():
    os.environ[k] = os.path.join(TMP, v)
    os.makedirs(os.environ[k], exist_ok=True)
ETC = os.path.join(TMP, "etc")
os.makedirs(ETC)
os.environ["VIBB_LIBRARY"] = os.path.join(ETC, "library.json")
os.environ["VIBB_SETTINGS"] = os.path.join(ETC, "settings.json")
os.environ["VIBB_SERVER_FILE"] = os.path.join(ETC, "server.json")
os.environ["VIBB_SPOTIFY_API"] = os.path.join(ETC, "spotify-api.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(ETC, "api-token")
os.environ["VIBB_PAIR_POLL_S"] = "0.1"
os.environ["VIBB_LINK_WAIT_S"] = "2"
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "pi"))

from contract_server_files import load, same_shape  # noqa: E402

WAIT, ANS = load("wait_answer_settings.json"), load("settings_answer.json")
REP = load("state_report.json")


class Tee(io.TextIOBase):
    def __init__(self, real):
        self.real, self.buf = real, []

    def write(self, s):
        self.buf.append(s)
        return self.real.write(s)

    def flush(self):
        self.real.flush()


LOG = Tee(sys.stdout)
sys.stdout = LOG
import daemon  # noqa: E402
from vibb import output, serverlink, settingspec, sysinfo, token  # noqa: E402

RESTARTS = []
output.resize_spotify_cache = lambda gb: RESTARTS.append(("cache", gb))
output.set_spotify_bitrate = lambda kbps: RESTARTS.append(("bitrate", kbps))
SERVER_URL = "https://sync.example.com"
sysinfo.save_server_url(SERVER_URL)       # the box's own: never synced

# --- A: the contract files ---------------------------------------------------
sent = []
SERVED = {"settings": ANS}


def fake_req(method, path, body=None, headers=None, ok=(200,),
             ctype="application/json", timeout=None):
    sent.append((method, path, body))
    if path.startswith("wait"):
        return 200, {}, json.dumps(WAIT).encode()
    if method == "GET" and path == "settings":
        return 200, {}, json.dumps(SERVED["settings"]).encode()
    return 404, {}, b"{}"


BUSY = {"on": False}
la = serverlink.Link(lambda lib: lib, lambda: True, lambda: {},
                     busy=lambda: False, load_settings=sysinfo.load_settings,
                     apply_settings=sysinfo.update_settings,
                     engine_busy=lambda: BUSY["on"])
la._req = fake_req
la.wait()
assert sent[-1][1].endswith("&s=0"), sent[-1]
assert la._settings_seen == WAIT["settings_rev"] == ANS["rev"]
assert la.sync_settings() == ["screen_brightness", "volume_cap"]
s = sysinfo.load_settings()
assert s["screen_brightness"] == 50 and s["volume_cap"] == 80, s
assert s["server_url"] == SERVER_URL
assert serverlink._read_link_state()["settings_rev"] == ANS["rev"]
assert la._force_state and la.sync_settings() is None, "nothing more due"
la.wait()
assert sent[-1][1].endswith(f"&s={ANS['rev']}"), sent[-1]
rep = la.build_state()
same_shape(REP["settings"], rep["settings"], "the report's settings")
assert rep["settings"]["base_rev"] == ANS["rev"]
assert "server_url" not in rep["settings"]["values"]
assert rep["soloist_key"] is None
# a value the box refuses, server_url and an unknown key: skipped, logged
SERVED["settings"] = {"rev": 5, "values": dict(
    ANS["values"], volume_cap=101, screen_timeout_s=60,
    server_url="https://evil.example.com", nonsense=1)}
la._settings_seen = 5
n = len(LOG.buf)
assert la.sync_settings() == ["screen_timeout_s"]
s = sysinfo.load_settings()
assert s["volume_cap"] == 80 and s["screen_timeout_s"] == 60
assert s["server_url"] == SERVER_URL, "a server never moves the box"
said = "".join(LOG.buf[n:])
assert "volume_cap from the server refused" in said, said
assert "'server_url' from the server refused" in said, said
assert "evil.example.com" not in said
# an engine-restarting key is held while Spotify plays
SERVED["settings"] = {"rev": 6, "values": dict(
    ANS["values"], screen_timeout_s=60, spotify_bitrate=320,
    screen_brightness=25)}
la._settings_seen = 6
BUSY["on"] = True
sent.clear()
assert la.sync_settings() == ["screen_brightness"]
assert sysinfo.load_settings()["spotify_bitrate"] == 160 and not RESTARTS
assert la._settings_applied == 5, "the old rev stays: not adopted back"
assert la.build_state()["settings"]["base_rev"] == 5
assert la.sync_settings() == [] and len(
    [x for x in sent if x[1] == "settings"]) == 1, "fetched once"
BUSY["on"] = False
assert la.sync_settings() == ["spotify_bitrate"]
assert RESTARTS == [("bitrate", 320)] and la._settings_applied == 6
lb = serverlink.Link(lambda lib: lib, lambda: True, lambda: {})
lb._req = fake_req
lb.wait()
assert "&s=" not in sent[-1][1] and lb.sync_settings() is None
assert lb.build_state()["settings"] is None
print("A. the files: s carried, diff applied, bad values skipped, "
      "bitrate held while playing OK")

# reset the box for B
os.remove(os.environ["VIBB_SETTINGS"])
sysinfo.save_server_url(SERVER_URL)
os.remove(serverlink.LINK_STATE_FILE)
RESTARTS.clear()


# --- B: the real server -------------------------------------------------------
def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


SYNC_P, PWA_P = free_port(), free_port()
SRV_LOG = os.path.join(TMP, "server.log")
SRV_DATA = os.path.join(TMP, "server-data")
env = {k: v for k, v in os.environ.items()
       if not k.lower().endswith("_proxy") and not k.startswith("VIBB_")}
env.update(VIBB_SERVER_DATA=SRV_DATA, VIBB_SYNC_BIND=f"127.0.0.1:{SYNC_P}",
           VIBB_PWA_BIND=f"127.0.0.1:{PWA_P}", VIBB_WAIT_S="2",
           VIBB_PWA_URL="https://phone.test", VIBB_PWA_HOSTS="phone.test",
           VIBB_PUBLIC_URL=f"http://127.0.0.1:{SYNC_P}",
           VIBB_PROFILE_SYNC_S="3600", VIBB_LISTER="0", VIBB_COVERFILL="0",
           PYTHONPATH=os.path.join(REPO, "pi"))
proc = subprocess.Popen([sys.executable, os.path.join(REPO, "server",
                                                      "vibbserver.py")],
                        env=env, stdout=open(SRV_LOG, "w"),
                        stderr=subprocess.STDOUT)
URL = f"http://127.0.0.1:{SYNC_P}"
ANSWERS = []


def http(port, method, path, body=None, host=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data,
                                 method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if host:
        req.add_header("Host", host)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=10) as r:
            raw = r.read()
            ANSWERS.append(raw.decode())
            return r.status, json.loads(raw or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def pwa(method, path, body=None):
    return http(PWA_P, method, path, body, host="phone.test")


try:
    for _ in range(100):
        try:
            if http(SYNC_P, "GET", "/api/box/v1/healthz")[0] == 200:
                break
        except OSError:
            time.sleep(0.1)
    else:
        raise AssertionError("no server:\n" + open(SRV_LOG).read())

    secret = token.generate()
    r = serverlink.start_pairing(URL, secret, "Stua", "stua.local")
    assert pwa("POST", "/link", {"pair_id": r["pair_id"], "s": secret})[0] == 200
    t0 = time.time()
    while not serverlink.linked() and time.time() - t0 < 10:
        time.sleep(0.05)
    BOX = serverlink.read_config()["box_id"]
    SET = f"/boxes/{BOX}/settings"
    reports = []

    def report():
        rep = daemon._server_report()
        reports.append(rep)
        return rep

    sysinfo.update_settings({"screen_brightness": 75, "volume_cap": 90})
    BUSY["on"] = False
    link = serverlink.Link(daemon.apply_library, lambda: True, report,
                           busy=lambda: False,
                           load_settings=daemon.load_settings,
                           apply_settings=daemon.update_settings,
                           engine_busy=lambda: BUSY["on"])
    serverlink.LINK = link
    real_req, SENT_STATES = link._req, []

    def keep_req(method, path, body=None, *a, **kw):
        if path == "state":
            SENT_STATES.append(body)
        return real_req(method, path, body, *a, **kw)

    link._req = keep_req

    def settle(n=3):
        for _ in range(n):
            assert link.cycle() == "ok", link.state

    # 1 ----------------------------------------------------------------------
    settle()
    st, v = pwa("GET", SET)
    want = {k: daemon.load_settings()[k] for k in settingspec.SYNCED}
    assert v["values"] == want and v["values"]["screen_brightness"] == 75, v
    assert v["applied_rev"] == v["rev"] and v["waiting"] == [], v
    assert link._settings_applied == v["rev"]
    print("1. the first contact seeds the server from the box OK")

    # 2 ----------------------------------------------------------------------
    st, v = pwa("PUT", SET, {"screen_brightness": 25, "idle_shutdown_min": 30})
    assert st == 200 and v["waiting"] == ["idle_shutdown_min",
                                          "screen_brightness"], v
    assert daemon.load_settings()["screen_brightness"] == 75, "box is off"
    settle(2)
    s = daemon.load_settings()
    assert s["screen_brightness"] == 25 and s["idle_shutdown_min"] == 30, s
    v = pwa("GET", SET)[1]
    assert v["waiting"] == [] and v["applied_rev"] == v["rev"], v
    print("2. a change made while the box was off, applied at contact OK")

    # 3 ----------------------------------------------------------------------
    rev = v["rev"]
    daemon.update_settings({"volume_cap": 70})     # the box's own screen
    serverlink.note_settings()
    settle(2)
    v = pwa("GET", SET)[1]
    assert v["values"]["volume_cap"] == 70 and v["rev"] == rev + 1, v
    assert daemon.load_settings()["volume_cap"] == 70, "the edit stays"
    assert v["waiting"] == [] and v["applied_rev"] == v["rev"], v
    print("3. an edit on the box is adopted by the server OK")

    # 4 ----------------------------------------------------------------------
    daemon.update_settings({"volume_cap": 60})     # the box first ...
    serverlink.note_settings()
    assert pwa("PUT", SET, {"volume_cap": 80})[0] == 200   # ... the app later
    settle(3)
    assert daemon.load_settings()["volume_cap"] == 80
    v = pwa("GET", SET)[1]
    assert v["values"]["volume_cap"] == 80 and v["waiting"] == [], v
    print("4. the later edit (the app's) wins, per key OK")

    # 5 ----------------------------------------------------------------------
    BUSY["on"] = True                               # Spotify plays
    assert pwa("PUT", SET, {"spotify_bitrate": 320, "wifi_probe": 0})[0] == 200
    settle(2)
    s = daemon.load_settings()
    assert s["spotify_bitrate"] == 160 and s["wifi_probe"] == 0, s
    assert not RESTARTS, "no engine restart while Spotify plays"
    v = pwa("GET", SET)[1]
    assert v["waiting"] == ["spotify_bitrate"] and v["values"][
        "spotify_bitrate"] == 320, v
    BUSY["on"] = False
    settle(2)
    assert daemon.load_settings()["spotify_bitrate"] == 320
    assert RESTARTS == [("bitrate", 320)], RESTARTS
    assert pwa("GET", SET)[1]["waiting"] == []
    print("5. the bitrate waits for Spotify to stop, then one restart OK")

    # 6 ----------------------------------------------------------------------
    before = daemon.load_settings()
    serverlink.unlink()
    assert daemon.load_settings() == before, "unlinking leaves the values"
    assert serverlink._read_link_state()["settings_rev"] == 0
    assert link._settings_applied == 0
    print("6. unlink leaves the values, forgets the rev OK")

    # 7 ----------------------------------------------------------------------
    assert len(SENT_STATES) > 5
    for rep in SENT_STATES:
        same_shape(REP["settings"], rep["settings"], "the sent settings")
        assert "sync.example.com" not in json.dumps(rep)
    for text in ANSWERS:
        assert "sync.example.com" not in text, "server_url in an answer"
    print("7. no server_url in any report or server answer OK")
finally:
    sys.stdout = LOG.real
    if proc.poll() is None:
        proc.terminate()
        proc.wait(10)

print("\nSERVERLINK SETTINGS OK")
