#!/usr/bin/env python3
"""AM-188: the box's half of "Wi-Fi in advance" - networks the parent
added in the server app reach the box at its next contact.

A. against the contract files (the link's own requests faked):
   wait_answer_wifi.json's ids are fetched (wifi_item_answer.json),
   saved through save_wifi and confirmed with wifi_done.json's body;
   `w` carries the last wifi_version; a link without save_wifi asks for
   no networks; an item the box cannot use is confirmed not saved
   without calling save_wifi.
B. end to end against the REAL server (its own process) with the
   daemon's own save path (netmgmt.wifi_add) over a fake NetworkManager:
   1. a WPA, an open and a hidden network: one profile each, the right
      key and hidden flag, no scan and no switch (no `dev wifi`, no
      `connection up`), even with Bluetooth audio playing; the server
      deletes the passwords; the box's report names its networks;
   2. the same network again: the profile is updated, never doubled;
   3. another Wi-Fi operation running (busy): no confirm, saved on the
      next turn;
   4. a confirm lost on the way: the next contact saves it again into
      the same profile and confirms;
   5. NetworkManager refuses: confirmed not saved, the app shows it;
   6. no password in the box's log, the server's log, the report.
Not covered: a real NetworkManager (nmcli's own behaviour)."""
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

WAIT, ITEM = load("wait_answer_wifi.json"), load("wifi_item_answer.json")
DONE = load("wifi_done.json")
PW1, PW2, PW3 = ("FAKE-box-password-one", "FAKE-box-password-two",
                 "FAKE-box-password-three")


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
from vibb import netmgmt, serverlink, token  # noqa: E402

# --- a fake NetworkManager: profiles by name, every call kept ---------------
NM = {"Hjemme": {"ssid": "Hjemme", "psk": "FAKE-home-psk", "hidden": False},
      netmgmt.HOTSPOT_CON: {"ssid": "Vibb-x", "psk": "vibb1234", "hidden": False}}
CALLS = []
REFUSE = set()


def fake_nmcli(*args, timeout=60):
    CALLS.append(args)
    a = list(args)
    if a[:2] == ["-t", "-f"] and "show" in a:
        if "--active" in a:
            return 0, "Hjemme"
        # profiles by uuid (the netplan fix): "u-<name>" stands in
        return 0, "\n".join(f"u-{n}:802-11-wireless:{n}" for n in NM)
    if a[:2] == ["-g", "802-11-wireless.ssid"]:
        return 0, NM[a[-1][2:]]["ssid"]
    if a[:2] == ["connection", "add"]:
        name = a[a.index("con-name") + 1]
        if name in REFUSE:
            return 10, "Error: Failed to add 'x' connection: refused"
        NM[name] = {"ssid": a[a.index("ssid") + 1],
                    "psk": a[a.index("802-11-wireless-security.psk") + 1]
                    if "802-11-wireless-security.psk" in a else None,
                    "hidden": "802-11-wireless.hidden" in a}
        return 0, "Connection successfully added."
    if a[:3] == ["connection", "modify", "uuid"]:
        p = NM[a[3][2:]]
        if "802-11-wireless-security.psk" in a:
            p["psk"] = a[a.index("802-11-wireless-security.psk") + 1]
        if "802-11-wireless.hidden" in a:
            p["hidden"] = True
        return 0, ""
    raise AssertionError(f"unexpected nmcli call {a[:3]}")


netmgmt._nmcli = fake_nmcli
netmgmt.wifi_state = lambda: (True, "Hjemme", "10.0.0.9")
netmgmt.invalidate_snapshot()


def radio_calls():
    """Anything that scans, joins or switches: never from a delivery."""
    return [c for c in CALLS if "dev" in c or "up" in c or "down" in c]


# --- A: the contract files ---------------------------------------------------
saved, sent = [], []


def fake_req(method, path, body=None, headers=None, ok=(200,),
             ctype="application/json", timeout=None):
    sent.append((method, path, body))
    if path.startswith("wait"):
        return 200, {}, json.dumps(WAIT).encode()
    if method == "GET" and path == f"wifi/{ITEM['id']}":
        return 200, {}, json.dumps(ITEM).encode()
    if method == "GET" and path.startswith("wifi/"):
        return 200, {}, json.dumps(dict(ITEM, ssid="x" * 33)).encode()
    if method == "POST" and path.startswith("wifi/"):
        return 200, {}, json.dumps(DONE["answer"]).encode()
    return 404, {}, b"{}"


la = serverlink.Link(lambda lib: lib, lambda: True, lambda: {},
                     busy=lambda: False,
                     save_wifi=lambda s, p, h: saved.append((s, p, h))
                     or {"ok": True})
la._req = fake_req
la.version = WAIT["version"]
assert la.wait() == WAIT["version"]
assert sent[-1][1].endswith("&w="), sent[-1]
assert la.sync_wifi() == [ITEM["id"]]
assert saved == [(ITEM["ssid"], ITEM["password"], ITEM["hidden"])], saved
post = [s for s in sent if s[0] == "POST"]
assert post == [("POST", f"wifi/{ITEM['id']}", DONE["request"])], post
same_shape(DONE["request"], post[0][2], "wifi done request")
la.wait()
assert sent[-1][1].endswith("&w=" + WAIT["wifi_version"]), sent[-1]
assert la._force_state, "a saved network is reported at once"
# an item the box cannot use: confirmed not saved, save_wifi not asked
la._wifi = (["00000000000000aa"], "v")
saved.clear()
assert la.sync_wifi() == ["00000000000000aa"] and not saved
assert sent[-1] == ("POST", "wifi/00000000000000aa", {"ok": False}), sent[-1]
lb = serverlink.Link(lambda lib: lib, lambda: True, lambda: {})
lb._req = fake_req
lb.wait()
assert "&w=" not in sent[-1][1] and lb.sync_wifi() == []
print("A. the files: ids fetched, saved, confirmed; w carried; bad item refused OK")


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
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def pwa(method, path, body=None):
    return http(PWA_P, method, path, body if body is not None or method == "GET"
                else {}, host="phone.test")


def vault():
    try:
        return json.load(open(os.path.join(SRV_DATA, "secrets", "wifi.json")))
    except FileNotFoundError:
        return {}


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
    reports = []

    def report():
        rep = daemon._server_report()
        reports.append(json.dumps(rep))
        return rep

    link = serverlink.Link(daemon.apply_library, lambda: True, report,
                           busy=lambda: False, save_wifi=daemon._server_save_wifi)
    serverlink.LINK = link
    assert link.cycle() == "ok", link.state
    link.busy = lambda: True          # from here on: Bluetooth audio playing

    # 1 ----------------------------------------------------------------------
    for body in ({"ssid": "Hytta", "password": PW1},
                 {"ssid": "Kafé", "password": ""},
                 {"ssid": "Skjult", "password": PW2, "hidden": True}):
        assert pwa("POST", "/wifi", dict(body, boxes=[BOX]))[0] == 200
    assert len(vault()) == 2
    CALLS.clear()
    assert link.cycle() == "ok"
    assert NM["Hytta"] == {"ssid": "Hytta", "psk": PW1, "hidden": False}, NM
    assert NM["Kafé"] == {"ssid": "Kafé", "psk": None, "hidden": False}
    assert NM["Skjult"] == {"ssid": "Skjult", "psk": PW2, "hidden": True}
    assert not radio_calls(), radio_calls()
    st, w = pwa("GET", f"/wifi?box={BOX}")
    assert w["pending"] == [] and not vault(), (w, vault())
    assert w["saved"] == ["Hjemme", "Hytta", "Kafé", "Skjult"], w
    assert w["current"] == "Hjemme" and netmgmt.HOTSPOT_CON not in w["saved"]
    print("1. three networks saved as profiles, no scan or switch, "
          "passwords deleted, names reported OK")

    # 2 ----------------------------------------------------------------------
    assert pwa("POST", "/wifi", {"ssid": "Hytta", "password": PW3,
                                 "boxes": [BOX]})[0] == 200
    n = len(NM)
    assert link.cycle() == "ok"
    assert len(NM) == n and NM["Hytta"]["psk"] == PW3, NM
    assert not pwa("GET", f"/wifi?box={BOX}")[1]["pending"]
    print("2. the same network again updates the profile, never doubles it OK")

    # 3 ----------------------------------------------------------------------
    assert pwa("POST", "/wifi", {"ssid": "Mormor", "password": PW1,
                                 "boxes": [BOX]})[0] == 200
    with netmgmt.WIFI_LOCK:           # a scan from the phone, say
        assert link.cycle() == "ok"
    assert "Mormor" not in NM
    pend = pwa("GET", f"/wifi?box={BOX}")[1]["pending"]
    assert [p["ssid"] for p in pend] == ["Mormor"] and pend[0]["state"] == "pending"
    assert link.cycle() == "ok"       # the wait answered at its end
    assert NM["Mormor"]["psk"] == PW1
    assert not pwa("GET", f"/wifi?box={BOX}")[1]["pending"]
    print("3. busy: no confirm, saved on the next turn OK")

    # 4 ----------------------------------------------------------------------
    assert pwa("POST", "/wifi", {"ssid": "Mormor", "password": PW2,
                                 "boxes": [BOX]})[0] == 200
    real_req = link._req
    lost = []

    def drop_confirm(method, path, *a, **kw):
        if method == "POST" and path.startswith("wifi/") and not lost:
            lost.append(path)
            raise ConnectionResetError("lost on the way")
        return real_req(method, path, *a, **kw)

    link._req = drop_confirm
    link.kick()                       # no backoff sleep in the test
    assert link.cycle() == "retry"
    assert NM["Mormor"]["psk"] == PW2 and lost
    assert pwa("GET", f"/wifi?box={BOX}")[1]["pending"], "not confirmed yet"
    n = len(NM)
    link.kick()
    assert link.cycle() == "ok"
    assert len(NM) == n and not pwa("GET", f"/wifi?box={BOX}")[1]["pending"]
    print("4. a lost confirm: saved again into the same profile, confirmed OK")

    # 5 ----------------------------------------------------------------------
    REFUSE.add("Feil")
    assert pwa("POST", "/wifi", {"ssid": "Feil", "password": PW1,
                                 "boxes": [BOX]})[0] == 200
    assert link.cycle() == "ok"
    pend = pwa("GET", f"/wifi?box={BOX}")[1]["pending"]
    assert [(p["ssid"], p["state"]) for p in pend] == [("Feil", "failed")], pend
    assert not vault()
    print("5. refused by NetworkManager: confirmed not saved, shown failed OK")

    # 6 ----------------------------------------------------------------------
    sys.stdout = LOG.real
    proc.terminate()
    proc.wait(10)
    for name, text in (("box log", "".join(LOG.buf)),
                       ("server log", open(SRV_LOG).read()),
                       ("reports", "".join(reports))):
        for p in (PW1, PW2, PW3):
            assert p not in text, f"a password in the {name}"
    assert all("FAKE" not in r for r in reports)
    print("6. no password in either log or in a report OK")
finally:
    if proc.poll() is None:
        proc.terminate()
        proc.wait(10)

print("\nSERVERLINK WIFI OK")
