#!/usr/bin/env python3
"""The Soloist Connect lock (AM-110).

Soloist has no switch to stop advertising (soloist --help, 1.4.0.23): it
answers mDNS on udp 5353 and takes Connect logins on a random tcp port, so
any Premium account on the Wi-Fi could pick the box. vibb-soloist-lock
drops the SERVICE's mDNS (by cgroup, never by port: avahi's vibb.local
must keep working) and new inbound connections to it; the unit loads it on
every start; the PWA's Pair opens it for the pairing only.
"""
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
SCRIPT = os.path.join(REPO, "pi", "soloist-lock.sh")
LOG = os.path.join(TMP, "nft.log")
NFT = os.path.join(TMP, "nft")
with open(NFT, "w") as f:
    f.write(f"""#!/bin/sh
echo "ARGS $*" >> {LOG}
if [ "$1" = "-f" ]; then cat >> {LOG}; fi
[ -e {TMP}/nft-fail ] && exit 1
[ -e {TMP}/nft-fail-input ] && grep -q "hook input" {LOG} && [ "$1" = "-f" ] && tail -3 {LOG} | grep -q "hook input" && exit 1
exit 0
""")
os.chmod(NFT, os.stat(NFT).st_mode | stat.S_IEXEC)
FLAG = os.path.join(TMP, "soloist-unlocked")
ENV = dict(os.environ, VIBB_NFT=NFT, VIBB_SOLOIST_UNLOCKED=FLAG)


def run(*args, env=ENV):
    open(LOG, "w").close()
    r = subprocess.run(["sh", SCRIPT, *args], capture_output=True, text=True, env=env)
    return r.returncode, r.stdout + r.stderr, open(LOG).read()


# 1. on: the old table goes, the service's mDNS is dropped by cgroup, both
#    directions of 5353, loopback spared; then the inbound rule
rc, out, nft = run("on")
assert rc == 0 and "on —" in out, out
assert "ARGS delete table inet vibb_soloist" in nft, nft
assert 'socket cgroupv2 level 2 "system.slice/vibb-soloistd.service" udp dport 5353 drop' in nft
assert 'socket cgroupv2 level 2 "system.slice/vibb-soloistd.service" udp sport 5353 drop' in nft
assert 'oifname "lo" accept' in nft and "hook output" in nft
assert "ct state new socket cgroupv2" in nft and "hook input" in nft
assert "dport 5353 drop" not in nft.split("hook input")[1], "the inbound chain matches the service, not avahi's port"
# AM-130: the inbound drop is tcp only — a udp 5353 socket lookup can
# return Soloist's socket and drop the query meant for avahi (vibb.local)
inbound = nft.split("hook input")[1]
assert "meta l4proto tcp ct state new socket cgroupv2" in inbound, inbound
assert "udp" not in inbound, inbound
print("1. on: the service's mDNS dropped by cgroup, inbound logins refused OK")

# 2. off removes the whole table; status reads it
rc, out, nft = run("off")
assert rc == 0 and nft.strip() == "ARGS delete table inet vibb_soloist", nft
print("2. off removes the table OK")

# 3. the opt-out flag: on stays off, and says so
open(FLAG, "w").close()
rc, out, nft = run("on")
assert rc == 0 and "disabled by" in out and "hook output" not in nft, (out, nft)
os.remove(FLAG)
print("3. /etc/vibb/soloist-unlocked keeps it off OK")

# 4. never fails the unit: no nft, or rules that will not load
rc, out, _ = run("on", env=dict(ENV, VIBB_NFT=os.path.join(TMP, "missing")))
assert rc == 0 and "NOT locked" in out, out
open(os.path.join(TMP, "nft-fail"), "w").close()
rc, out, _ = run("on")
assert rc == 0 and "NOT locked" in out, out
os.remove(os.path.join(TMP, "nft-fail"))
print("4. a missing nft or a refused rule never fails the unit OK")

# 5. the unit loads it on every start (as root, never fatal) and drops it
src = open(os.path.join(REPO, "pi", "spotify-engine.sh"), encoding="utf-8").read()
assert "ExecStartPost=-+/usr/local/bin/vibb-soloist-lock on" in src
assert "ExecStopPost=-+/usr/local/bin/vibb-soloist-lock off" in src
assert 'soloist-lock.sh" "$_SE_ROOT/usr/local/bin/vibb-soloist-lock" && _se_changed=1' in src
print("5. the unit locks on start and unlocks on stop; install ships it OK")

# 6. Pair: off before the sidecar's pairing, on again when it is over
for k in ("VIBB_RUN", "VIBB_STATE", "VIBB_CACHE"):
    os.environ[k] = TMP
os.environ["VIBB_SETTINGS"] = os.path.join(TMP, "settings.json")
HEALTH = {"pairing": True}


class Fake(BaseHTTPRequestHandler):
    def do_GET(self):
        out = json.dumps(HEALTH).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
sys.path.insert(0, os.path.join(REPO, "pi"))
import daemon  # noqa: E402

daemon._spotify.API = f"http://127.0.0.1:{srv.server_port}"
CALLS = []
daemon._soloist_lock = lambda st: CALLS.append(st)
daemon._soloist_relock_after_pair()
time.sleep(3)
assert CALLS == [], "still pairing: the lock stays open"
HEALTH["pairing"] = False
end = time.monotonic() + 6
while time.monotonic() < end and not CALLS:
    time.sleep(0.1)
assert CALLS == ["on"], CALLS
dsrc = open(os.path.join(REPO, "pi", "daemon.py"), encoding="utf-8").read()
k = dsrc.index('self.path == "/soloist/pair"')
w = dsrc[k:k + 1600]
assert w.index('_soloist_lock("off")') < w.index('_sidecar_post("/soloist/pair")'), \
    "the door opens BEFORE the pairing starts"
assert w.count('_soloist_lock("on")') >= 2, "a refused or failed pair closes it at once"
print("6. Pair opens the lock, the watcher closes it when pairing ends OK")

print("\nall soloist_lock checks passed")
