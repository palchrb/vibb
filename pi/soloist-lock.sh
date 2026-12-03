#!/bin/sh
# vibb-soloist-lock on|off|status — the Soloist engine's Connect lock (AM-110).
#
# go-librespot locked itself: once logged in it stopped advertising
# (zeroconf off) and kept its stored login. Soloist has no such switch
# (`soloist --help`, 1.4.0.23): it always answers mDNS on udp 5353 and takes
# Connect logins on a random tcp port, so any Premium account on the Wi-Fi
# can pick the box — and the box cannot even tell whose account it then
# plays as. The paired account still sees the box through Spotify's own
# servers; only the LAN door needs closing.
#
# The rules match the vibb-soloistd SERVICE (its cgroup), never a port: the
# login port changes every start, and avahi's own mDNS (vibb.local, the PWA)
# must keep working. nft resolves the cgroup path to an id when the rules
# load, so the unit loads them in ExecStartPost (every start, fresh id) and
# drops them in ExecStopPost. The PWA's Pair button opens the door for the
# pairing only (vibbd: off before, on after).
#
#   out: the service's mDNS (dport and sport 5353) is dropped — the box is
#        invisible to every other phone. This is the lock.
#   in:  a NEW tcp connection from the LAN to the service's sockets is
#        dropped — belt and braces for a phone that already knows the
#        address. TCP only (AM-130): Soloist and avahi both listen on udp
#        5353, the socket lookup returns ONE of them, and when it returned
#        Soloist's the phone's "who is vibb.local?" was dropped before
#        avahi saw it (field 2026-12-03: vibb.local gone, back the moment
#        this chain was deleted). The Connect login is tcp anyway. A
#        kernel without socket lookup in the input hook refuses this one
#        rule; the lock above stands without it.
#
# Off for good: sudo touch /etc/vibb/soloist-unlocked && sudo vibb-soloist-lock off
set -u
NFT="${VIBB_NFT:-/usr/sbin/nft}"
CG="${VIBB_SOLOIST_CGROUP:-system.slice/vibb-soloistd.service}"
FLAG="${VIBB_SOLOIST_UNLOCKED:-/etc/vibb/soloist-unlocked}"
TABLE="inet vibb_soloist"

say() { echo "soloist lock: $*"; }

off() {
  "$NFT" delete table $TABLE 2>/dev/null || true
}

case "${1:-}" in
  on)
    if [ -e "$FLAG" ]; then
      off
      say "disabled by $FLAG — the box is open to every account on the Wi-Fi"
      exit 0
    fi
    if [ ! -x "$NFT" ]; then
      say "nft not found — NOT locked"
      exit 0
    fi
    off
    if ! "$NFT" -f - <<EOF
table $TABLE {
  chain out {
    type filter hook output priority 0; policy accept;
    oifname "lo" accept
    socket cgroupv2 level 2 "$CG" udp dport 5353 drop
    socket cgroupv2 level 2 "$CG" udp sport 5353 drop
  }
}
EOF
    then
      say "could not load the rules (is $CG running?) — NOT locked"
      exit 0
    fi
    "$NFT" -f - 2>/dev/null <<EOF || say "inbound rule unsupported here — mDNS lock only"
table $TABLE {
  chain in {
    type filter hook input priority 0; policy accept;
    iifname "lo" accept
    meta l4proto tcp ct state new socket cgroupv2 level 2 "$CG" drop
  }
}
EOF
    say "on — only the paired account sees the box"
    ;;
  off)
    off
    say "off"
    ;;
  status)
    if "$NFT" list table $TABLE >/dev/null 2>&1; then
      echo on
    else
      echo off
    fi
    ;;
  *)
    echo "usage: vibb-soloist-lock on|off|status" >&2
    exit 2
    ;;
esac
