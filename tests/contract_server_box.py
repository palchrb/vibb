#!/usr/bin/env python3
"""AM-185: the box's half of contracts/server/. The box's real link code
(pi/vibb/serverlink.py, with the daemon's own report and apply path) talks
to a small fake server that answers with the files, and what the box sends
has exactly the files' keys:

 1. pair_start.json: the request body has its keys; the file's answer is
    read (pair_id, pwa_url);
 2. import_request.json: the first link's body (section logo as cover:,
    Spotify API credentials) has its keys, section by section;
 3. library_answer.json: the file's answer is applied, `retain` kept as
    the targets whose copies stay;
 4. state_report.json: the report (daemon._server_report + the link's
    version and covers) has its keys, `retained` included, and `sw` is
    what install.sh recorded (AM-187)."""
import copy
import hashlib
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TMP = tempfile.mkdtemp()
for k, v in {"VIBB_STATE": "state", "VIBB_CACHE": "cache", "VIBB_ART": "art",
             "VIBB_MEDIA": "media", "VIBB_RUN": "run"}.items():
    os.environ[k] = os.path.join(TMP, v)
    os.makedirs(os.environ[k], exist_ok=True)
os.environ["VIBB_LIBRARY"] = os.path.join(TMP, "etc", "library.json")
os.environ["VIBB_SETTINGS"] = os.path.join(TMP, "etc", "settings.json")
os.environ["VIBB_SERVER_FILE"] = os.path.join(TMP, "etc", "server.json")
os.environ["VIBB_SPOTIFY_API"] = os.path.join(TMP, "etc", "spotify-api.json")
os.environ["VIBB_TOKEN_FILE"] = os.path.join(TMP, "etc", "api-token")
os.environ["VIBB_SW_FILE"] = os.path.join(TMP, "etc", "sw.json")   # AM-187
os.environ["VIBB_PAIR_POLL_S"] = "0.05"
os.environ["VIBB_LINK_BUSY_POLL_S"] = "0.05"
os.environ["VIBB_LINK_WAIT_S"] = "2"
os.makedirs(os.path.join(TMP, "etc"))
with open(os.environ["VIBB_SW_FILE"], "w") as f:   # what install.sh records
    json.dump({"rev": "ee3d7be", "branch": "server"}, f)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "pi"))

from contract_server_files import load, same_shape  # noqa: E402
import daemon  # noqa: E402
from vibb import library, serverlink, token  # noqa: E402

PAIR = load("pair_start.json")
IMP = load("import_request.json")
LIB = load("library_answer.json")
REP = load("state_report.json")


def jpeg(tag):
    return b"\xff\xd8\xff\xe0" + tag.encode() * 40


COVER = jpeg("section")
CSHA = hashlib.sha256(COVER).hexdigest()
SERVED = copy.deepcopy(LIB)                # the file, with a cover it has
SERVED["library"]["sections"][0]["image"] = f"cover:{CSHA}"
SENT = {}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _reply(self, code, obj=None, raw=None, ctype="application/json"):
        body = raw if raw is not None else (
            json.dumps(obj).encode() if obj is not None else b"")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        p = self.path.split("?")[0][len("/api/box/v1/"):]
        if self.headers.get("Content-Type") == "application/json" and body:
            SENT[p] = json.loads(body)
        if p == "pair/start":
            return self._reply(200, PAIR["answer"])
        if p.startswith("pair/"):
            return self._reply(202, {"state": "waiting"})
        if p == "import":
            return self._reply(200, {"version": SERVED["version"]})
        if p == "library":
            return self._reply(200, SERVED)
        if p == "wait":
            return self._reply(200, {"version": SERVED["version"]})
        if p == "state":
            return self._reply(200, {"need": []})
        if p == f"covers/{CSHA}" and self.command == "GET":
            return self._reply(200, raw=COVER, ctype="image/jpeg")
        if p.startswith("covers/") and self.command == "PUT":
            return self._reply(204, raw=b"")
        return self._reply(404, {"error": "?"})

    do_GET = do_POST = do_PUT = _handle


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}"

# 1 -------------------------------------------------------------------------
p = serverlink.Pairing(URL, token.generate(), "stua", "stua.local")
r = p.start()
p.cancel()
same_shape(PAIR["request"], SENT["pair/start"], "pair/start request")
assert r["pair_id"] == PAIR["answer"]["pair_id"] \
    and r["pwa_url"] == PAIR["answer"]["pwa_url"], r
print("1. pair/start: the body has the file's keys; its answer is read OK")

# 2 -------------------------------------------------------------------------
logo = os.path.join(os.environ["VIBB_ART"], "section-musikk.jpg")
with open(logo, "wb") as f:
    f.write(jpeg("logo"))
mine = copy.deepcopy(IMP["library"])       # the box's own library, the
mine["sections"][0]["image"] = logo        # logo still a file on the box
library.save_library(library.normalize_library(mine))
with open(os.environ["VIBB_SPOTIFY_API"], "w") as f:
    json.dump(IMP["spotify_api"], f)
serverlink.write_config({"url": URL, "box_id": "b1", "key": "k" * 32,
                         "pwa_url": PAIR["answer"]["pwa_url"],
                         "linked_at": 1})
# a battery and an uploaded folder, so their insides are compared too
daemon._sysinfo.pisugar_get = lambda k: {
    "battery": "64", "battery_power_plugged": "false"}.get(k)
daemon.plugged_cached = lambda: False
os.makedirs(os.path.join(os.environ["VIBB_MEDIA"], "Sanger"))
with open(os.path.join(os.environ["VIBB_MEDIA"], "Sanger", "a.mp3"), "wb") as f:
    f.write(b"\0" * 100)

link = serverlink.Link(daemon.apply_library, lambda: True,
                       daemon._server_report, busy=lambda: False,
                       server_url=lambda: URL)
serverlink.LINK = link
assert link.cycle() == "ok", link.state
same_shape(IMP, SENT["import"], "import request")
assert SENT["import"]["library"]["sections"][0]["image"].startswith("cover:")
print("2. POST import: the body has the file's keys, section by section OK")

# 3 -------------------------------------------------------------------------
lib = library.load_library()
ids = [e["id"] for s in lib["sections"] for e in s["entries"]]
assert ids == [e["id"] for s in LIB["library"]["sections"]
               for e in s["entries"]], ids
assert serverlink.retained() == LIB["library"]["retain"], serverlink.retained()
assert link.version == LIB["version"]
print("3. GET library: the file's answer applied, `retain` kept OK")

# 4 -------------------------------------------------------------------------
SENT.pop("state", None)
link.send_state()
same_shape(REP, SENT["state"], "state report",
           maps={"status.entries", "covers", "newest"},
           opaque={"status.entries{}", "newest{}"})
assert isinstance(SENT["state"]["newest"], dict)     # "Nytt": library_newest
assert SENT["state"]["battery"] == {"pct": 64, "charging": False}
assert [m["collection"] for m in SENT["state"]["media"]] == ["Sanger"]
assert SENT["state"]["sw"] == REP["sw"], SENT["state"]["sw"]   # AM-187
# the ledgers' short form: both keys always there (null: a ledger off)
assert set(SENT["state"]["stats"]) == {"bt", "charge"}, SENT["state"]["stats"]


class _Rec:            # btcrash.Recorder.summary's shape
    def summary(self):
        return {"events": [{"at": 1.0}, {"at": 1796096460.0}], "count": 2,
                "bt_play_s": 228240, "since": 0, "per_100h": 0.9}


class _Led:            # battledger.Ledger.summary's shape (_view)
    def summary(self):
        p = {"start": 0, "boots": 1, "min_pct": 3, "end_pct": None}
        return {"current": dict(p, on_s=51600, start_pct=100, last_pct=77,
                                by={"bt": 0, "local": 0, "sonos": 0, "idle": 1}),
                "history": [dict(p, on_s=1, by={}),
                            dict(p, on_s=147900, start_pct=100, end_pct=4,
                                 by={"bt": 22200, "local": 0, "sonos": 0,
                                     "idle": 9})]}


was = daemon._BTCRASH[0], daemon._BATTLEDGER[0]
daemon._BTCRASH[0], daemon._BATTLEDGER[0] = _Rec(), _Led()
try:
    assert daemon._server_stats() == REP["stats"], daemon._server_stats()
finally:
    daemon._BTCRASH[0], daemon._BATTLEDGER[0] = was
print("4. POST state: the report has the file's keys, `retained` and `sw` too OK")

srv.shutdown()
print("contract_server_box: OK")
