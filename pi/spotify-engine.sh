#!/bin/bash
# The Spotify ENGINE toggle for install.sh (PLAN-pipewire-soloist.md
# Phase 3, AM-53). Sourced, never run. The twin of audio-stack.sh.
#
#   spotify_engine_resolve   VIBB_SPOTIFY_ENGINE env > /etc/vibb/spotify-engine
#                            > golibrespot. Refuses soloist EARLY — before
#                            anything is touched — unless the audio stack
#                            resolves to pipewire (Soloist has no ALSA
#                            backend) and the sidecar exists in the tree.
#                            Writes NOTHING.
#   spotify_engine_unit_env  the Environment= lines every unit that talks
#                            to the engine gets: VIBB_GO_API + VIBB_GO_UNIT
#                            (paths.go_unit_cmd / spotify.API read them)
#   spotify_engine_go_config_env
#                            VIBB_GO_CONFIG for the daemon under golibrespot
#                            ONLY: under soloist the supervisor's zeroconf
#                            lock would otherwise rewrite go-librespot's
#                            config.yml and restart the soloist unit every
#                            tick (AM-53)
#   spotify_engine_apply     soloist: install the sidecar, write
#                            vibb-soloistd.service, MASK go-librespot (never
#                            remove), enable the sidecar; golibrespot: the
#                            rollback — disable the sidecar unit if it
#                            exists, re-enable go-librespot; config.yml is never
#                            touched either way. Records the choice LAST, so a
#                            failed apply never remembers an engine that is
#                            not serving.
#
# VIBB_FS_ROOT prefixes every path (tests). Needs write_if_changed and
# install_if_changed from install.sh, RUN_USER, SCRIPT_DIR, and
# audio_stack_peek / audio_stack_unit_env from audio-stack.sh.

SPOTIFY_ENGINE="${SPOTIFY_ENGINE:-}"
_SE_ROOT="${VIBB_FS_ROOT:-}"
_SE_ETC="$_SE_ROOT/etc"
_SE_FILE="$_SE_ETC/vibb/spotify-engine"
_SE_ENV="/etc/vibb/soloist.env"       # the API key: KEY=VALUE, 0600, PWA-written
SOLOISTD_PORT="${SOLOISTD_PORT:-3688}"  # the sidecar's go-librespot-dialect HTTP
# the updater exactly as its unit runs it; tests point VIBB_SOLOIST_UPDATER at a fake
read -r -a _SE_UPDATER <<< "${VIBB_SOLOIST_UPDATER:-env PYTHONPATH=/usr/local/lib/vibb-py VIBB_SOLOIST_BIN=/usr/local/bin/soloist VIBB_GO_API=http://127.0.0.1:$SOLOISTD_PORT /usr/bin/python3 -m vibb.soloist_update}"

_se_say() { echo "    spotify engine: $*"; }

spotify_engine_resolve() {
  local want="${VIBB_SPOTIFY_ENGINE:-}"
  if [[ -z $want && -r $_SE_FILE ]]; then
    want="$(tr -d '[:space:]' < "$_SE_FILE")"
  fi
  case "$want" in
    ""|golibrespot) SPOTIFY_ENGINE=golibrespot ;;
    soloist)
      if [[ $(audio_stack_peek) != pipewire ]]; then
        echo "install.sh: --soloist needs the PipeWire audio stack (Soloist has no ALSA" >&2
        echo "  backend). Re-run with --pipewire --soloist, or --pipewire first." >&2
        return 2
      fi
      if [[ ! -f $SCRIPT_DIR/soloistd.py ]]; then
        echo "install.sh: --soloist is not available yet: the soloistd sidecar" >&2
        echo "  (docs/PLAN-soloistd.md P1, docs/PLAN-pipewire-soloist.md step 4) is designed" >&2
        echo "  but not built — nothing would provision or supervise the engine." >&2
        return 2
      fi
      SPOTIFY_ENGINE=soloist ;;
    *) echo "install.sh: VIBB_SPOTIFY_ENGINE must be golibrespot or soloist (got '$want')" >&2
       return 2 ;;
  esac
  _se_say "$SPOTIFY_ENGINE"
}

spotify_engine_unit_env() {
  if [[ $SPOTIFY_ENGINE == soloist ]]; then
    cat <<EOF
Environment=VIBB_GO_API=http://127.0.0.1:$SOLOISTD_PORT
Environment=VIBB_GO_UNIT=vibb-soloistd
EOF
  else
    cat <<'EOF'
Environment=VIBB_GO_API=http://127.0.0.1:3678
Environment=VIBB_GO_UNIT=go-librespot
EOF
  fi
}

spotify_engine_go_config_env() {  # <config.yml path>
  [[ $SPOTIFY_ENGINE == soloist ]] || echo "Environment=VIBB_GO_CONFIG=$1"
}

# The unit the engine runs as. RESTORE sets in extra.sh read the same
# file this writes, so they never name the wrong engine.
spotify_engine_unit() {
  [[ $SPOTIFY_ENGINE == soloist ]] && echo vibb-soloistd || echo go-librespot
}

_se_write_soloistd_unit() {
  # status = write_if_changed's: 0 when the unit text changed (the caller
  # restarts the sidecar — new limits/env apply only to a fresh service)
  write_if_changed "$_SE_ETC/systemd/system/vibb-soloistd.service" <<EOF
[Unit]
Description=Vibb Spotify engine: soloistd (Spotify Soloist behind the go-librespot dialect)
# The sidecar supervises the soloist child itself (exit 10 = build expired
# LATCHES, persisted — a unit Restart= would brick-loop it). Ordered after
# the audio server it must bind to and after the clock the CDN/TLS needs.
After=network-online.target wireplumber.service vibb-rtc.service
Wants=network-online.target
StartLimitIntervalSec=90
StartLimitBurst=6

[Service]
User=$RUN_USER
# PipeWire's module-rt in every client this unit spawns (the soloist child,
# every pw-dump) wants SCHED_FIFO 88 and nice -11; with these limits it sets
# them itself and never asks RTKit over a session bus this user has none of
# — the journal's "mod.rt: Failed to connect to session bus … \$DISPLAY"
# line per pw-dump (AM-86). The audio thread gets the priority it asked for.
LimitRTPRIO=95
LimitNICE=-11
# the API key (KEY=VALUE), written 0600 by the PWA — '-' so a box without
# one still starts, into the sidecar's clear needs-key state
EnvironmentFile=-$_SE_ENV
# Soloist honours \$STATE_DIRECTORY (session, ws.addr/ws.port) and
# \$CACHE_DIRECTORY (the playback cache, capped with -z) natively
StateDirectory=vibb-soloist
CacheDirectory=vibb-soloist
Environment=VIBB_SOLOISTD_PORT=$SOLOISTD_PORT
# the daemon/idle markers live under /run (root); the sidecar only reads them (AM-69)
Environment=VIBB_RUN=/run
Environment="VIBB_DEVICE_NAME=${DEVICE_NAME:-Vibb}"
$(audio_stack_unit_env)
ExecStart=/opt/vibb/venv/bin/python3 /usr/local/bin/vibb-soloistd
# The Connect lock (AM-110): only the paired account sees the box. '+' runs
# it as root (nft), '-' never fails the unit over it; loaded on EVERY start
# because nft pins the cgroup's id, which a restart replaces
ExecStartPost=-+/usr/local/bin/vibb-soloist-lock on
ExecStopPost=-+/usr/local/bin/vibb-soloist-lock off
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
}

_se_write_update_units() {
  write_if_changed "$_SE_ETC/systemd/system/vibb-soloist-update.service" <<EOF || true
[Unit]
Description=Vibb: fetch a newer Spotify Soloist build when the CDN has one (D1)

[Service]
Type=oneshot
Nice=19
IOSchedulingClass=idle
Environment=PYTHONPATH=/usr/local/lib/vibb-py
Environment=VIBB_SOLOIST_BIN=/usr/local/bin/soloist
Environment=VIBB_GO_API=http://127.0.0.1:$SOLOISTD_PORT
ExecStart=/usr/bin/python3 -m vibb.soloist_update
EOF
  write_if_changed "$_SE_ETC/systemd/system/vibb-soloist-update.timer" <<'EOF' || true
[Unit]
Description=Vibb: Soloist update check (the idle-shutdown hook is the real trigger)

[Timer]
# MONOTONIC, never OnCalendar: Persistent= would fire at boot on the
# RTC-less bogus clock, inside the radio storm, with TLS failing against
# 1970. The check is one 1-byte round trip, so every 6 h is cheap; the
# module's own gates (clock, busy) decide whether to do anything.
OnBootSec=20min
OnUnitActiveSec=6h
AccuracySec=5min

[Install]
WantedBy=timers.target
EOF
}

_se_migrate_from_golibrespot() {
  # A box coming from go-librespot (AM-95 (4)(7)(9)): its precache ledger
  # says 'queued' for albums/shows the sidecar never warmed; its audio cache
  # (up to 20 GB) is dead weight beside Soloist's; its Spotify entries carry
  # an explicit cache: 0 that the new default (1) never touches — flipped, so
  # the first sweep warms AND remembers every list (the Sonos hand-off and
  # the song picker read the remembered list).
  local st="$_SE_ROOT/var/lib/vibb/state" lib="$_SE_ETC/vibb/library.json"
  local cache="$_SE_ROOT/var/lib/vibb/spotify-cache"
  if [[ -e $st/spotify-precache.json ]]; then
    rm -f "$st/spotify-precache.json"
    _se_say "go-librespot precache ledger dropped (one full warm pass follows)"
  fi
  if [[ -d $cache ]]; then
    _se_say "go-librespot audio cache removed ($(du -sh "$cache" 2>/dev/null | cut -f1))"
    rm -rf "$cache"
  fi
  if [[ -f $lib ]]; then
    python3 - "$lib" <<'PYLIB' || _se_say "library.json: cache flip skipped (unreadable?)"
import json, os, sys
p = sys.argv[1]
d = json.load(open(p))
n = 0
for s in d.get("sections", []):
    for e in s.get("entries", []):
        t = str(e.get("target", ""))
        if ("open.spotify.com" in t or t.startswith("spotify:")) and e.get("cache") == 0:
            e["cache"] = 1
            n += 1
if n:
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=2)
    os.replace(tmp, p)
    print(f"    spotify engine: {n} Spotify entr{'y' if n == 1 else 'ies'} switched cache 0 -> 1 (warm + remember)")
PYLIB
  fi
}

spotify_engine_apply() {
  # audio_stack_unit_env reads AUDIO_STACK; install.sh resolved it long before
  # this runs, but never depend on it (soloist implies pipewire anyway)
  AUDIO_STACK="${AUDIO_STACK:-$(audio_stack_peek)}"
  if [[ $SPOTIFY_ENGINE == soloist ]]; then
    local _se_changed=0 _se_prev=""
    [[ -r $_SE_FILE ]] && _se_prev="$(tr -d '[:space:]' < "$_SE_FILE")"
    [[ $_se_prev == soloist ]] || _se_migrate_from_golibrespot
    # a new sidecar file must REPLACE the running one: 'enable --now' leaves
    # a running unit alone, and the first Zero (2026-09-05 23:00) ran the
    # old sidecar for an hour after install — /cache/download answered 404
    install_if_changed 755 "$SCRIPT_DIR/soloistd.py" "$_SE_ROOT/usr/local/bin/vibb-soloistd" && _se_changed=1
    install_if_changed 755 "$SCRIPT_DIR/soloist-lock.sh" "$_SE_ROOT/usr/local/bin/vibb-soloist-lock" && _se_changed=1
    _se_write_soloistd_unit && _se_changed=1      # a changed unit (AM-86's limits) needs a restart too
    _se_write_update_units
    systemctl daemon-reload
    # two Connect devices for one box is the plan's rejected coexistence:
    # disable go-librespot, never remove it (rollback = --librespot). NOT
    # mask: install.sh writes go-librespot.service INTO /etc/systemd/system,
    # and systemctl refuses to mask a unit whose file lives there ("already
    # exists") — the first Zero (2026-09-05) showed 'disabled', the mask had
    # failed silently. bluealsa's units live in /usr/lib, so THEY mask.
    systemctl disable --now go-librespot.service >/dev/null 2>&1 || true
    systemctl enable --now vibb-soloistd.service
    if [[ $_se_changed -eq 1 ]]; then
      systemctl try-restart vibb-soloistd.service
      _se_say "soloistd changed — restarted"
    fi
    systemctl enable --now vibb-soloist-update.timer
    if [[ ! -x $_SE_ROOT/usr/local/bin/soloist ]]; then
      # the unit's own busy gate skips the fetch while a headset is connected
      # (AM-95 (10)) — on a box in service that is always; force it once
      _se_say "no Soloist build installed — fetching now (12.8 MB, forced past the busy gate)"
      "${_SE_UPDATER[@]}" --force \
        || _se_say "fetch failed — with the headset OFF: sudo systemctl start vibb-soloist-update.service"
    fi
    _se_say "soloistd up; go-librespot disabled (rollback: ./install.sh --librespot)"
  else
    if [[ -e $_SE_ETC/systemd/system/vibb-soloistd.service ]]; then
      systemctl disable --now vibb-soloist-update.timer >/dev/null 2>&1 || true
      systemctl disable --now vibb-soloistd.service >/dev/null 2>&1 || true
      # the unit's ExecStopPost drops the lock; belt and braces for a unit
      # file from before it (go-librespot has its own lock)
      [[ -x $_SE_ROOT/usr/local/bin/vibb-soloist-lock ]] \
        && "$_SE_ROOT/usr/local/bin/vibb-soloist-lock" off >/dev/null 2>&1 || true
      _se_say "soloistd disabled (rollback)"   # same /etc unit: no mask possible
    fi
    systemctl unmask go-librespot.service >/dev/null 2>&1 || true
    # go-librespot's config.yml is never touched by this toggle
  fi
  mkdir -p "$(dirname "$_SE_FILE")"
  printf '%s\n' "$SPOTIFY_ENGINE" > "$_SE_FILE"
  _se_say "recorded $SPOTIFY_ENGINE ($_SE_FILE)"
}
