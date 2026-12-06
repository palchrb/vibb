# PLAN: PipeWire audio platform + soloistd — implementation plan (2026-09-02)

Status: **DESIGNED, NOT BUILT.** Owner decision 2026-09-02: build it.
Two-agent round (architect + adversarial QA, two QA passes) on the
tree at `33af425`. This plan supersedes the audio half of
`docs/PLAN-soloistd.md` (the shim/PulseAudio path, §3/§3b/§3c) and the
NOT NOW verdict in `docs/NOTES-audio-stack.md`. Everything else in
PLAN-soloistd.md (the dialect-preserving sidecar, the install-time
engine toggle, the exit-10 latch, the updater, cache warming, the
spike results) stands and is Phase 3 here.

## The decision, and what it does NOT overrule

The 2026-09-01 round said "not now": end state simpler, trip not, and
the trip runs through the box's only field-hardened layer. The owner
overruled the **verdict**, not the **findings**. So this plan is built
the other way round from a normal design: the 2026-09-01 QA register
(BLOCKER-0..3, SEVERE-1..5, MODERATE-1..5) plus the 2026-09-02 round-1
findings (NEW-1..7) are the requirements list, and every item is
answered by a config fragment, a code change, a test pin, or an
explicitly signed residual (section N). Nothing is answered by "it
will probably be fine".

Design stance in one line (architect): **keep every field-hardened
vibb mechanism exactly where it is, and make PipeWire look like ALSA
to it.** The migration replaces the transport owner (bluealsa →
PipeWire/bluez5) and the pcm slave (`type bluealsa` / `hw:` → `type
pipewire` with a pinned node) — and nothing else until Phase 4. That
is why the test damage is "0 rewritten, 4 fixture-swapped, ~9 new"
instead of the earlier "5 rewritten + 17 swapped", and why
`reopen_go_output`, `_go_output_rebuild`, the deferred-switch
refusal and `set_output` survive verbatim.

## The invariant that decides everything

The owner's ban (`pi/daemon.py` ~4880, 2026-07-23): NO local
fail-over — the box speaker suddenly blasting next to a kid wearing
dead headphones is worse than a short gap in them. Today that is
enforced by the ABSENCE of a mechanism (an ALSA pcm name is the only
route). Under PipeWire a session manager exists whose default policy
does exactly the banned thing. The design answers with three
independent layers (a whitelist WirePlumber profile that never loads
the "find another sink" hooks; settings that turn moving/following
off; per-stream `node.dont-reconnect`/`node.dont-fallback`) AND a
boot-time self-test that asserts the BEHAVIOUR (a stream whose target
vanishes links nowhere) and refuses the local landing if it fails.
Section B. If the bench (B2/B8) cannot prove this, the migration is
dead regardless of everything else — that is the first kill criterion.

The second finding that reshaped the plan is **NEW-1**: Spotify on the
HAT is UNCAPPED TODAY (`local_fallback_cap` only ever reached mpv;
go-librespot sends `volume.json` straight to `/player/volume`). It has
never bitten because every such path has a human pressing something.
Soloist would be a third uncapped client. The fix (section F) ships in
Phase 0, on the current stack, before any PipeWire work.

## Phase gates (the short version — details in L)

| Phase | What | Where | KILL → back to |
|---|---|---|---|
| 0 | MediaTransport1 gate (shadow → flip), NEW-1 cap fix, NEW-2 pause-confirm, `pi/vibb/audio.py` resolver (unused in the field), 7-day baseline capture | the box, current stack | gate disagreement that maps to a field pattern → stay on PCM1 |
| 1 | bench protocol B0–B12 (QA §3) in the exact A/B topology | Trixie bench Pi, never the box | any HAT audio in B2/B3; drift that stays green in B8; a B10 tier needing a `pipewire.service` restart; AVDTP churn ≠ baseline |
| 2 | box cutover behind `VIBB_AUDIO_STACK=pipewire`, ≥14 days / ≥20 streaming h / ≥5 evening sessions soak | the box | any one of the eight abort criteria (QA §4) → `VIBB_AUDIO_STACK=bluealsa ./install.sh` |
| 3 | soloistd P1 (PLAN-soloistd.md) on the new stack | the box | soloist on a non-pinned sink; a node leaving `suspended` during warming |
| 4 | delete bluealsa paths, default toggle flips | repo | never starts if Phase 2 aborted |

Rollback drill (QA §4) is rehearsed and timed on the bench BEFORE
Phase 2, once offline: target < 15 min including reboot.

## How to read this document

- **Sections A–N** are the architect's design (2026-09-02), verbatim
  except where the QA round-2 amendments below changed a decision;
  each such place is marked `[QA-2: ...]`.
- **QA round 2** (right after this preface) is the adversarial pass
  over that design: per-section verdicts, the code claims verified,
  the go/no-go.
- **Appendix A** is QA round 1: the register re-verified against
  current code (with line numbers), NEW-1..7, the invariants I1–I13
  that must be pinned before cutover, the bench protocol B0–B12 with
  numeric PASS/KILL, the baseline/soak/abort/rollback plan, and the
  15 questions the design answers in section M.
- The 2026-09-01 register itself is summarised in
  `docs/NOTES-audio-stack.md`; its full text lived in the review
  session and is reproduced in Appendix B for the record.
- Every `(verify on bench)` tag is a PipeWire 1.4 / WirePlumber 0.5
  config key the architect could not confirm from the tree; each has
  a named bench step, and a wrong key fails loudly through the
  self-test rather than silently. Resolve them all in the Phase 1
  bench note before Phase 2. **`bench/pipewire_platform_rig.sh`** is
  the pre-code rig for exactly these tags: it writes the §A units (with
  AM-1/AM-2) and the §B fragments on a bench Pi and runs S1–S5 as
  PASS/KILL — no vibb code needed, Pi 5 is enough for everything but
  the RF/RSS numbers.

Standing rules that apply to this plan as to everything else: bench
first, never the box (`vibb-diagnose-before-fixing`); the go-librespot
fork is consumed, never changed from here (the design needs no fork
feature — `audio_backend: alsa` stays); nothing wifi-heavy during
active A2DP playback; kids-safety over convenience every time the two
collide.

---

## QA round-2 amendments — APPLIED to the design below

Every item is a NEEDS-CHANGE from QA round 2 (reproduced in full after
section N) that the plan adopts. Where the design text below still
shows the original decision, the `[QA-2: AM-n]` mark at the section
head wins. Two of these are judgment calls where QA's argument was
taken over the architect's — AM-7 and AM-17 — flagged for the owner.

| ID | Section | Amendment |
|---|---|---|
| AM-1 | A | `pipewire.service`: DROP `RuntimeDirectory=`/`RuntimeDirectoryMode=` — systemd removes a RuntimeDirectory on every service stop while `pipewire.socket` still holds the listener, so one PipeWire crash → `/run/pipewire/pipewire-0` ENOENT for every client until reboot (a silent dead box). `pipewire.socket` owns the directory (`DirectoryMode=0750`). |
| AM-2 | A | `wireplumber.service`: `[Install] WantedBy=pipewire.service` + `BindsTo=pipewire.service` (not `WantedBy=multi-user.target` + `Requires=`): a PipeWire crash must restart BOTH, or the core comes back with no session manager (no bluez endpoint, no HAT node). |
| AM-3 | A | DROP the `bluetooth.service.d/vibb-after-wp.conf` drop-in: `After=` on a `Type=simple` unit is satisfied at exec, not at endpoint registration, so it buys nothing and adds an edge. Keep `vibb-bt-reconnect` `After=bluetooth.service wireplumber.service`; B1 + btwatchd's existing nudge (`btwatchd.py:448-462`) is the mechanism. N5 restated: "a headset paging in between bluez-up and endpoint registration costs one nudge (~10 s)". |
| AM-4 | A | `Nice=0` on both daemons in Phase 2 (bluealsa runs at nice 0 today); `-11` is a one-line escalation exactly like RT, measured as a separate B6 run. |
| AM-5 | A/Q3 | `Environment=PIPEWIRE_PROPS={ node.dont-reconnect=true node.dont-fallback=true }` on `vibb-daemon`, `go-librespot` AND `vibb-soloistd` — makes the `client.conf.d stream.properties` verify tag non-fatal. |
| AM-6 | B | Profile: add `hooks.linking.find-default-target = disabled` and `hooks.linking.find-best-target = disabled` (verify names) — `policy.linking.standard` bundles the whole hook set, so without this a targetless stream still gets best-target linking to BT-then-HAT. B8 flips each. |
| AM-7 | B/Q11 | **Failure action REPLACED.** On `fail-safety`: CAP EVERY LANDING regardless of output — `local_volume`'s `pcm == local` test bypassed so mpv `--volume`, `_apply_box_volume`, and every retarget/reopen re-apply use `min(stored, cap)`; `Orchestrator.volume()` clamped to the same cap; screen line. Nothing refused. Reason: the drift the self-test detects is a stream moving to the HAT WITHOUT `set_output` — refusing `set_output(local)` does not touch that path, and "BT untouched" was exactly the BLOCKER-1 scenario; a local-only box would also have been dead at bedtime. `local_landing_allowed()` is dropped. |
| AM-8 | B | Self-test hygiene: probes are silence and bounded (`timeout 2 pw-cat --playback --raw --format=s16 --rate=44100 --channels=2 /dev/zero`); "no `default` metadata object" counts as PASS; re-runs rate-limited via `POLICY_FILE` mtime (vibb-daemon is `Restart=always RestartSec=5`); RE-RUN when the `pw-dump` core `info.cookie` changes (= PipeWire restarted). |
| AM-9 | B/D | The player's ≤5 s `sink_ready` wait before `Popen` FAILS CLOSED (exit nonzero, one log line), poll 0.5 s — never "spawn anyway". |
| AM-10 | C | `audio.ensure_bt_route(mac)`: tmp name `ASOUND + f".tmp.{os.getpid()}"` AND `acquire_process_lock()` around the rewrite (a second unlocked writer sharing `.tmp` can rename a truncated file into place — the exact catastrophe the fsync closed); writes the file ONLY (no go-librespot reopen — the announce path already reopens at `daemon.py:1749`; two reopens per reconnect is the 2026-07-17 storm class); hoisted to right after `pcm = OUTPUT_PCMS.get(device)` (`:1723`) under `device == "bt" and fallback` (the `:1732-1756` branch only runs when output is already bt). |
| AM-11 | D | The deferred apply at `daemon.py:1735-1740` (live mpv → `alsa/vibb_bt`) is ALSO gated on `sink_ready("bt", mac)` — one fork per announce, closes the ms window listed as residual N3. |
| AM-12 | D | Shadow mode: compare 1/10 s, not every call (the `/status` probe has a regression history, `daemon.py:2998-3001`); log direction AND duration. Flip criteria: (a) zero disagreements lasting ≥2 consecutive compares; (b) zero in the `transport=False/pcm=True` direction; (c) zero transport appearances that vanish within 3 s without PCM1 ever True (the flicker that would make `_await_pcm` commit on a refusing peer, `btwatchd.py:443-446`, `:239-248`). |
| AM-13 | F | The capped `/player/volume` POST goes BEFORE `/player/play` (after the session wait `player.py:243-249`), the post-play call at `:316` stays as belt (verify: `/player/volume` accepted with no track loaded). Without this every vibb-started Spotify landing on the HAT plays 0.5-2 s uncapped — the residual N2 wrongly attributed to phone-driven sessions only. The race with a concurrent volume press is benign (both orderings end ≤ cap). |
| AM-14 | G | `_confirm_spotify_paused`: `ConnectionRefusedError` → True (not running); TIMEOUTS → unknown, keep trying to the 2.5 s budget; on exhaustion with timeouts → `systemctl try-restart go-librespot` BEFORE spawning (the crash memory's deterministic medicine — an API that cannot answer a pause for 2.5 s IS the wedge signature; "OSError → True" would spawn mpv over a playing, wedged go-librespot = the exact double-audio NEW-2 exists for). Unit pin: a fake that times out `/player/pause` while `paused:false` must produce the restart, not a spawn. |
| AM-15 | H | `pcm.!default` in vibb's own `/etc/asound.conf` (loaded after `conf.d`, so it wins): `type plug, slave.pcm { @func getenv vars [VIBB_ALSA_DEFAULT] default "vibb_closed" }`, `pcm.vibb_closed` = a pipewire pcm with no node (fails closed); `extra.sh --run` exports `VIBB_ALSA_DEFAULT=hw:sndrpihifiberry` for the extra only (extras open ALSA `default`, `docs/extras.md:85`). In bluealsa mode the same line maps `default` → `hw:sndrpihifiberry`, which also neutralises an apt-recreated `99-pipewire-default.conf` after rollback (N9's second clause removed). Mask/stop order written down: wireplumber → pipewire.service → pipewire.socket. |
| AM-16 | I | Soloist bind check runs at child start (informational) AND within 2 s of the first `playback_state: playing` event (authoritative — the stream may be created lazily on first play): not linked to the intended sink → `pause` immediately, kill, closed shape. B9 records lazy vs eager. |
| AM-17 | J/Q8 | **`bluez5.enable-hw-volume = true`** (architect had `false`). Absolute-volume headsets (the JBL class) do not attenuate locally — they send `VolumeChanged` expecting the SOURCE to attenuate, which bluealsa does in software today; with hw-volume off the kid's headset buttons stop working (`vibb-buttons` only sees passthrough keys, `buttons.py:48-49`). With it on, PipeWire mirrors the headset's volume into the node and writes `MediaTransport1.Volume` only when the NODE volume changes — which vibb never does (I8) and restore is off — so RF-neutral except at most one sync PDU at acquire. B11 adds: press the headset's own volume button during playback → audible change; btmon shows only the headset-originated notification. |
| AM-18 | K | Four more pins before cutover: `player_sink_wait_fail_closed.py`, `spotify_volume_before_play.py` (HTTP-spy order), `asound_second_writer.py` (two concurrent writers never truncate — unique tmp + flock spy), the AM-14 wedge case in `spotify_pause_confirm.py`; `audio_client_props.py` asserts `PIPEWIRE_PROPS` on all three units. |
| AM-19 | E/B2 | B2 also records tracks advanced before the stop landed and the resume-position delta, against the bluealsa baseline (the bookmark is rewritten on every path change, `player.py:791-795`; a 3-track storm resumes 3 tracks late unless `survive_dead_audio`'s rollback wins the 3 s poll race — pre-existing, but the number the owner will notice). |
| AM-20 | N | Residuals restated: N2 is phone-only AFTER AM-13; N3 closed by AM-11; N5 per AM-3; N7 names Nice unless AM-4; N9 second clause removed. Added: N10 hw-volume decision (AM-17) — if the bench shows a sync PDU storm, flip and accept lost headset buttons; N11 the wedge case (AM-14) costs 2.5 s + one restart per play during a wedge; N12 a second `asound.conf` writer exists now, locked (AM-10); N13 extras' `default` semantics change (AM-15); N14 pre-existing: an AO-failure storm that finishes a SHORT queue exits 0 and wipes the bookmark (`player.py:826-827`) if it beats the 3 s poll — unchanged by the migration, closed for the "server not up" case by AM-9. |

**Phase 0 go/no-go (QA):** GO, provided NEW-2 ships with AM-14, NEW-1
ships with AM-13, and the shadow gate ships with AM-12. **Top three
before Phase 1 bench work:** AM-7, AM-1/AM-2 (+AM-8's cookie re-run),
AM-10/AM-11.

**Owner decisions embedded here (overridable):** AM-7 (cap everything
instead of refusing the local landing) and AM-17 (hw-volume on).

---

## Bench findings 2026-09-03 — container run, PipeWire 1.4.2 / WirePlumber 0.5.8

`bench/pipewire_platform_rig.sh` in a Trixie nspawn container on the
Bookworm Pi 5 (host cards, udev and BlueZ bound in; daemons as plain
processes, so S3c is a systemd fact still owed to a flash). Two runs:
without and with the linking-hook disables. Verdicts:

| Check | Result | Plan consequence |
|---|---|---|
| s3b client props | PASS | `client.conf.d stream.properties` DO reach pipewire-alsa streams (`node.dont-reconnect`/`dont-fallback` visible on the aplay node). Q3 verify tag resolved; AM-5's `PIPEWIRE_PROPS` stays belt. |
| s2a named pcm | PASS | `type pipewire` + `server` + `playback_node` → `target.object` set, linked to the pinned node. §C's template is real. |
| s1c no rescue | PASS | Target destroyed mid-stream → no link to any other sink. BLOCKER-1's mechanism is closable. |
| s2c errno | ERROR (rc=1, `xrun: prepare error: No such file or directory`) | The plugin surfaces a vanished target as a write-path ERROR, not a blocked write → §E's "advance storm" shape = today's contract; the 8 s SIGKILL path stays as belt only. |
| s1d pinned vs default | PASS | A pinned stream ignores `default.audio.sink`. |
| s1d targetless | **KILL without AM-6, PASS with it** | A targetless stream links to the default sink unless `hooks.linking.target.find-default` AND `hooks.linking.target.find-best` are `disabled`. Both names are real, and WirePlumber starts with them off (they are not hard-required). **AM-6 is REQUIRED, with these names.** |
| s1a settings | names exist | All eight `wireplumber.settings` keys in §B are real (`wpctl settings`). |
| s5 names | recorded | Resolver prop keys confirmed: `alsa.card_name` and `api.alsa.card.name` both present on ALSA sinks; node name shape `alsa_output.platform-<addr>.<card>.<profile>`. `monitor.alsa.rules update-props` works (suspend=5 landed). |
| s3a bus | PASS | The `pipewire` user can call `org.bluez` on the system bus. |
| s2d absent target | PASS (run 3) | A pcm whose `playback_node` does not exist fails at `snd_pcm_hw_params` ("Unable to install hw params") — closed at OPEN, before any link. mpv's AO init fails the same way a bluealsa pcm without a transport does today, so §C's deferred-switch refusal keeps its exact error shape. |
| S4 (BT), S3c (units) | not yet run | owed: BT speaker via the host's bluetoothctl; S3c on a Trixie flash |

**Amendments from the bench (applied to §A/§B):**

| ID | Amendment |
|---|---|
| AM-21 | **No `PIPEWIRE_CONFIG_DIR` anywhere.** It REPLACES the config search path, so `/usr/share/pipewire/pipewire.conf` is never read and the daemon fails to start ("can't load config pipewire.conf"). The §A unit drops that line; `/etc/pipewire/pipewire.conf.d/` is picked up by the default search. |
| AM-22 | **WirePlumber runs `-p main-embedded`.** 0.5.8 ships it: `main` + `mixin.systemwide-session` (no logind, no seat monitoring, no reserve-device, no portal) + `mixin.stateless` (`hooks.device.profile.state`, `hooks.device.routes.state`, `hooks.default-nodes.state`, `hooks.stream.state` all disabled). That IS §B's profile — the names §B guessed (`policy.linking.standard`, `policy.default-nodes`, `node.stream.restore`, `device.restore`) do not exist. The fragment only extends `main-embedded` with `hardware.video-capture`, `monitor.alsa-midi`, `monitor.bluez-midi` disabled, and the AM-23 hooks. `check` prints the full `provides` inventory so no name is guessed again. |
| AM-23 | **AM-6 with real names, mandatory:** `hooks.linking.target.find-default = disabled` and `hooks.linking.target.find-best = disabled` in the profile. Proven required (targetless stream lands on the default sink otherwise) and proven safe (WirePlumber starts and links pinned streams with them off). The self-test's targetless probe (B.6 assertion 1) is the boot-time guard for exactly this. |
| Note | WirePlumber logs `Failed to connect to session bus` (spa.dbus) and `telephony: failed to get session dbus connection` at every start in system mode — harmless (telephony = HFP, which roles exclude), but two journal lines per start; the install can set `DBUS_SESSION_BUS_ADDRESS=disabled:` on the unit to silence it (verify). |

---

## Consistency pass + build log — branch `pipewire`, 2026-09-03

Before code, the architect re-read the amended design as a whole (the
20 QA amendments had never had an architect rebuttal) and the bench
findings; the full pass is Appendix C. Its decisions, applied:

| ID | Decision |
|---|---|
| AM-24 | AM-7 mechanism: `audio.cap_everywhere()` = the tmpfs verdict says `fail-safety`; `local_volume(..., everywhere=)` at every cap site + the live knob clamped; `local_landing_allowed()` and the "refuse local landing" plumbing are gone. `/status.audio_policy` key-guarded like `bt_connected`. |
| AM-25 | `main-embedded` keeps default-node *election* (harmless with AM-23); probe 3 sets `default.configured.audio.sink`, never the apply hook's key; "no `default` object" is PASS. |
| AM-26 | AM-3 stands; boot readiness rests on btwatchd's nudge. The `NotAvailable`/endpoint-grace guard on `boot_fails` is OWED (not in the branch yet — bench B1 decides whether it is needed). |
| AM-27 | AM-14: the player's restart is `--no-block try-restart`, marks `note_go_restart()` for the daemon's dedup, and uses a STRICT status read (`spotify.status_strict`) — `status()` folds every OSError into {} and would have read a wedge as "no track". |
| AM-28 | AM-10 walk: `ensure_bt_route` hoisted above `daemon.py`'s `:1732` branch, file-only, non-blocking lock, one pw-dump per announce; the announce path's single reopen stays the one reopen. |
| AM-29 | AM-9: exit 75 (EX_TEMPFAIL) is never charged to the crash budget; the wait is in both spawn paths. |
| AM-30 | AM-15: `vibb_closed` pins a node that cannot exist (client-side `dont-fallback`, hook-independent), never a targetless pcm; `pcm.!default` only under pipewire, and under bluealsa only when pipewire-alsa's override file exists. |
| AM-31 | AM-17 consistent with I8; the self-test asserts the HAT gain only, never the bluez node's (it mirrors the headset). `WP_HW_VOLUME`/`WP_ROLES` are variables so bench S4 flips one place. |
| AM-32 | install.sh is written from the RIG's units/fragments (§A/§B's 20-name profile block is dead text). |
| AM-33 | The transport gate follows the stack in CODE (`audio.stack()`), not only the unit env — play.sh/ssh `bt.py` runs carry no env. Shadow cadence 1 s on bt-reconnect, 10 s on the daemon. |
| AM-34 | The post-reopen cap re-apply (set_output onto local, `_go_output_rebuild` on local) is Phase 0 too. |
| AM-35 | **S4's two open config questions are settled from the PipeWire 1.4.2 source, not the bench.** (a) `bluez5.roles` names the REMOTE device's role: `bluez5-device.c` `emit_nodes()` answers `SPA_BT_PROFILE_A2DP_SINK` with `emit_node(..., DEVICE_ID_SINK, SPA_NAME_API_BLUEZ5_A2DP_SINK, false)` — a PLAYBACK node, i.e. `bluez_output.*` — and `bluez5-dbus.c`'s `media_endpoint_to_profile()` maps our locally registered `A2DP_SOURCE_ENDPOINT` (UUID `0000110a`) to that same profile, which is the exact UUID btbus's transport gate matches. So `roles = [ a2dp_sink ]` is right (the rig's default all along; §B's `a2dp_source` was the guess), and listing only it means the `0000110b` sink endpoint is never registered — a phone cannot stream INTO the box by construction (MODERATE-3), which is what the rig's `s4_no_sink_role` checks. (b) **`bluez5.enable-hw-volume` must not be set at all** — it is a quirk-list OVERRIDE ("enable hardware volume for devices for which it is disabled"), so `true` would force absolute volume onto headsets blacklisted for mishandling it and `false` would merely decline to override. Neither the architect's `false` nor AM-17's `true` was right. 1.4.2's `DEFAULT_HW_VOLUME_PROFILES` already contains `SPA_BT_PROFILE_A2DP_SINK`, so the kid's headset keeps its own volume buttons by default, quirky devices stay protected, and I8 still holds (vibb never writes a node volume). `WP_HW_VOLUME` is gone; `WP_ROLES` stays as a knob. |
| AM-57 | **AM-35(a) was WRONG — field 2026-09-05, first headset on the Zero.** bluetoothd: `a2dp-sink profile connect failed for 2C:FD:...: Protocol not available` = no local A2DP *Source* endpoint registered. `bluez5-dbus.c` (1.4.2) registers endpoints through `endpoint_should_be_registered()`, gated on `get_codec_profile(codec, direction) & enabled_profiles`; for direction `SPA_BT_MEDIA_SOURCE` (we feed the headphone) that is `SPA_BT_PROFILE_A2DP_SOURCE`, the bit set by the role name **`a2dp_source`**. `media_endpoint_to_profile()` — the function AM-35 read — names the *transport* after the remote role and plays no part in registration. So `bluez5.roles = [ a2dp_source ]` (§B's original guess) is right; the rig default, AM-35's prose and the test pins are corrected. Listing only it still registers no `0000110b` sink endpoint (MODERATE-3 holds). btbus's transport gate keeps matching UUID `0000110a`: that is our source endpoint's UUID on the transport. AM-35(b) (hw-volume) stands. Also: a changed 50-vibb.conf now `try-restart`s wireplumber in apply — the fragment is read at start only. |
| AM-58 | **One volume cap (owner 2026-09-05, first Zero).** `local_fallback_cap` (the built-in-only landing cap, §F/NEW-1/AM-7) is removed from settings, PWA and screen; `volume_cap` — the child-safety ceiling the knob already obeyed — is applied at every landing on every output (`output.local_volume(stored, cap)`; `_apply_box_volume`, mpv start, live retarget, `_go_volume_cap`). AM-7's "cap everywhere on fail-safety" collapses into this: the cap is everywhere by construction, the self-test verdict stays informational in `/status.audio_policy`. Trigger: with `local_fallback_cap = 0` ("no limit") under a fail-safety verdict, `volume()` computed `min(volume_cap, 0)` and drove the knob to 0 ("no limit behaves as 0"). |
| AM-59 | **Soloist query commands are not acked — and the Zero's numbers (2026-09-05, `bench/soloist_probe.py`).** `get_auth_state`/`get_state`/`get_queue` answer with their event only, no `command_result` (docs; probe: `queue_changed` in 0.04 s, twice). The sidecar's `cmd()` waited `CMD_TIMEOUT_S` for an ack that never comes, so every listing took the full timeout and the Sonos hand-off's `/context/tracks` overran the daemon's 5 s (`TimeoutError`) while the same ask over curl 'worked' (curl has no timeout). `cmd()` now returns at once for queries; `listing()` waits `LISTING_WAIT_S` for `queue_changed`, serves the last good listing when it does not come, else `ready=false`. Also from the probe: Soloist accepts a second WebSocket client; `previous` is capped at 10 even with `limit=0` (a 22-track playlist listed as 10 played + current + 6 upcoming = 17), so the picker for a long-played list shows the last ten played, not the whole list — a Soloist limit, recorded, not worked around. |
| AM-60 | **The list remembered at a context's start (owner 2026-09-05: 'jeg liker din nr 2').** Soloist's `previous` is 10 deep, so a window taken mid-list has lost the first tracks. At the moment a context starts — a plain play or the resume walk's `play uri`, BEFORE its skips — `previous` is empty and `upcoming` is the rest, so the sidecar snapshots it there (`_snapshot_listing`, one bounded `get_queue`) and `listing()` serves the remembered list, merging in tracks a later window shows that were not seen yet (lists longer than the window grow as they play). A fresh start (empty `previous`) re-seeds; shuffle does NOT touch it — the remembered list is the playlist in its own order, which is what a picker should show whatever the play order (the Spotify app does the same); removals are not tracked (Soloist's broadcast `queue_changed` is 10 entries — additions are merged at the next ask, e.g. the hold on Y). Repeat-context as a trick to see the whole list was considered and rejected: the list would never end, and the idle auto-off with it. |
| AM-61 | **The Soloist entity shape, verbatim from the Zero (2026-09-05, `bench/soloist_probe.py --raw`).** Context: `{uri, entity_type: "playlist", decorations.identity.name}` — **no revision/snapshot anywhere**, so the library's playlist snapshot gate (fork `/cache/snapshot`) cannot be rebuilt on Soloist without the Web API; it stays fail-open. Item: `{uri, entity_type: "track", decorations: {identity.name, visual_identity.cover[ONE entry, size "small", url `ab67616d00004851<hash>` = 64 px], parent.entity{uri, entity_type album, decorations.identity.name}, creators[].entity{uri, entity_type artist, decorations.identity.name}, playback{duration_ms, content_ratings[]}}}`. Queue entry: `{uid (16 hex), source "context", item}`. `playback_state` also carries `position{position_ms, timestamp_ms, speed (0 when paused)}`, `volume`, `is_active`, `options{shuffle, repeat, playback_speed, modes.context_enhancement}`, `available_actions.seek_backward/forward.step_ms = 15000`. Cover: the CDN id's size prefix is swapped to `b273` (640 px) in `entity_to_track` — the same hash at 640 px answered 200 / 85 KB. `previous` capped at 10 confirmed twice more. |

**Commits on `pipewire` (after `96673e1`), each with the suite green and
the production box (stack unset = bluealsa) behaviourally unchanged:**

| # | Commit | Phase 0 / cherry-pick to main |
|---|---|---|
| 1 | btbus: MediaTransport1 gate in shadow mode (+ fake_bluezd transports) | yes |
| 2 | audio.py: the resolver (stack, pw_dump, sinks by address/card, asound text) | yes (inert) |
| 3 | player: NEW-1 cap before /player/play | yes |
| 4 | daemon: cap re-applied after a reopen onto local | yes |
| 5 | player: NEW-2 confirm-paused + wedge restart; `status_strict` | yes |
| 6 | btbus: the gate follows the stack; shadow cadence | yes (inert) |
| 7 | output/btwatchd: readiness = transport AND node under pipewire | pipewire-only branch |
| 8 | bt: route from the graph, per-pid tmp, `route` verb, recover units | pipewire-only branch |
| 9 | daemon/audio: `ensure_bt_route` on the announce; node-gated switches | pipewire-only branch |
| 10 | player/daemon: sink wait exit 75, healer never charges it | pipewire-only branch |
| 11 | install: `pi/audio-stack.sh` — the toggle, both directions | inert until `VIBB_AUDIO_STACK=pipewire` |
| 12 | install/extra: wiring; ALSA default fails closed | inert |
| 13 | audio: the policy self-test | inert |
| 14 | daemon: self-test at boot / after recovery / on request; `/status.audio_policy` | inert |
| 15 | cap everywhere on `fail-safety` (AM-7) | inert |
| 16 | tests: I2, I4, I7, I8 pins + docstrings | tests |

Pins in the tree: I1 `local_volume_all_paths`, I2 `audio_client_props`,
I3 `bt_lost_pause_recover` (unchanged), I4 `output_file_single_writer`,
I5 `install_unit_order`, I6 `bt_transport_gate`, I7
`wp_policy_fragment`, I8 `no_volume_writer`, I9 `spotify_pause_confirm`,
I10 `audio_policy_selftest` + `audio_policy_daemon`, I11
`stop_child_group_kill` (unchanged), I12 `audio_route_discovery`, I13
`audio_stack_toggle`; AM-18's four: `player_sink_wait_fail_closed`,
`spotify_volume_before_play`, `asound_second_writer`,
`spotify_pause_confirm` (wedge case). The live half of
`bt_transport_gate` (fake_bluezd over a private bus) runs on the rig.

**Owed before the spare-Zero field test (Phase 2 entry):**
- bench S4 with the headset — now a CONFIRMATION, not a decision
  (AM-35 settled roles and hw-volume from the source): codec sbc,
  suspend 120, no `0000110b` transport, headset buttons audible; S3c on the flash
  itself (AM-1/AM-2 are systemd facts); the HAT node's real name
  (informational — the resolver reads it); s6 go-librespot live reopen
  through pipewire-alsa; `/player/volume` with no track loaded.
- AM-26's boot-fail grace in btwatchd if B1 shows `NotAvailable`
  failures during WirePlumber's init.
- the screen line for `fail-safety` (ui.py; mockup first per the UI
  rule) — the PWA can read `/status.audio_policy` today.
- the 7-day baseline on the production box (QA §4) before any cutover
  there; the spare Zero needs no baseline.

## Toward `--soloist` (Phase 3) — the sequence, 2026-09-04

The engine toggle has the same shape as the audio-stack toggle, and the
plan's premise (PLAN-soloistd.md decision 1) was that the daemon is
already engine-blind. Half true: the REST half was (`VIBB_GO_API`, the
dialect-preserving sidecar), the UNIT-NAME half was not — `go-librespot`
sat hardcoded in 14 systemctl calls across five files, so a swap would
have restarted the wrong process. Done now, in this order:

| Step | State | What it is |
|---|---|---|
| 1 | **done** | `paths.go_unit_cmd()` / `VIBB_GO_UNIT`: every systemctl call on the engine goes through one builder. `spotify_engine_seam.py` pins that no literal is left and that the play_origin VALUE `"go-librespot"` (the phone-clobber guard, not a unit) survived. |
| 2 | **done** | `install.sh --librespot|--soloist` (and `--bluealsa|--pipewire`, `--help`); the choice is remembered in `/etc/vibb/spotify-engine`. `--soloist` refuses EARLY, before anything is touched, and says what is missing. |
| 3 | **done** | `pi/spotify-engine.sh`, the twin of `audio-stack.sh` (AM-53 shape): `spotify_engine_resolve` refuses soloist EARLY unless `audio_stack_peek` says pipewire AND `pi/soloistd.py` exists, writing nothing; `spotify_engine_apply` installs the sidecar, writes `vibb-soloistd.service` as `$RUN_USER` (`EnvironmentFile=-/etc/vibb/soloist.env`, `StateDirectory`/`CacheDirectory` — Soloist honours both natively, `Restart=on-failure` never always, the pipewire client props), MASKS go-librespot, enables the sidecar, and records the engine LAST; `--librespot` disables+masks the sidecar, unmasks go-librespot, never touches `config.yml`. Env (`VIBB_GO_API=http://127.0.0.1:3688`, `VIBB_GO_UNIT`) on daemon, bt-reconnect, idle, buttons, rfid; `VIBB_GO_CONFIG` only under golibrespot; `extra.sh` derives the engine unit from `/etc/vibb/spotify-engine`. The soloist BINARY download is the updater's job (D1), not install.sh's. Pinned by `spotify_engine_toggle.py` (both directions, refusals write nothing, failed apply records nothing), `spotify_engine_seam.py`, `install_unit_order.py` 7, `extras_wrapper.py` 8. |
| 4 | **4a+4b+4c done**, 4d owed | `pi/soloistd.py` (650 lines): supervises the child (`-n -k -D -C -z -w 127.0.0.1:0 -d <node>`; exit 10 LATCHES in a persisted file, never respawned; other exits restart with bounded backoff), the hand-rolled RFC6455 client, an event-fed mirror with a SEQUENCED event log (a single last-event slot lost every `command_result` to the state event that follows it), the dialect (`/status` with `username` synthesized from `auth_state.device_name`, `spotify_state`, box/remote `play_origin` from the box-started context; `/player/*` 1:1; `/context/tracks` from `get_queue` for the ACTIVE context, autoplay rows dropped; `/cache/*` 404), the resume walk under the volume shroud, `/soloist/health` with days_left from the child's own expiry line. Driven for real by `tests/soloist_sidecar.py`: a stdlib fake Soloist (RFC6455 server scripted from the contract) + a fake child binary; six cases incl. exit-10 latch persistence and crash backoff. 4c: the AM-16 bind check — informational at start, AUTHORITATIVE whenever audio is playing and the binding is unproven (the stream may be lazy); a stream linked anywhere but the pinned node is paused, killed, `audio-unbound` (case 7, fake pw-dump on PATH). Owed: 4d warming (after the bench's skip-cancels-fetch fact); the warm-time null sink is just `/player/output {device: vibb_null}` by construction. |
| 5 | **5a+5b+5c done** | 5a: `POST /soloist/configure` (token + JSON gates; `soloist.env` KEY=VALUE 0600; unit restarted `--no-block`; empty key removes; 409 under go-librespot; never logged), `/status.spotify_state`, `play()` fast-fails `spotify-<state>` on needs-key/needs-pair/expired/bad-key/audio-unbound, the PWA key form with the local confirm, soloistd's bad-key net (exact line bench-owed). 5b: `POST /soloist/pair` (daemon proxy, token-gated) → the sidecar stops its child, runs `soloist --pair` on the same data dir, starts it again; the PWA's button shows on `needs-pair`. 5c: `vibb/soloist_update.py` (zero-byte ETag check, resumable Range fetch, FULL-OBJECT crc32c verified, `--version` exec-sanity, atomic swap, `.prev`), `vibb-soloist-update.service` + a MONOTONIC timer (AM-50), the idle hook's second slot after the backup (180 + 120 < 600), and the sidecar's `/soloist/updated`: latch dropped, restart when idle, deferred while playing, never on the way down (AM-52). Owed: the SCREEN popup for the engine states (ui.py, mockup first). |

Steps 3-5 have two hard prerequisites outside the repo: the box on the
pipewire stack (Soloist has no ALSA backend), and a personal Soloist
API key from a Premium account (the son's family-member account
qualifies). Step 4 needs the owner's green light and the bench with a
paired Soloist before it starts — it is the one piece that cannot be
unit-tested into existence.

### Phase 3 decisions (owner, 2026-09-04) — three things the plan had, moved

**D1. The updater rides the idle-shutdown hook, like the backup — and
the CDN gives us a free, zero-byte check.** Verified against
`https://soloist-builds.spotifycdn.com/soloist_release_arm64.tar.gz`
on 2026-09-04: a fixed URL (no versioned/"latest" variants, no
manifest, no signature — the docs say so), but the CDN answers `HEAD`
with `etag`, `last-modified`, `content-length` (12.8 MB),
`accept-ranges: bytes` and an `x-amz-checksum-crc32c`, and honours
`If-None-Match` (a wrong ETag + a 1-byte range returned 206; the stored
ETag returns 304). So the check is one round trip with no body:
`GET If-None-Match: <stored etag>` → 304 = nothing new. The build was
dated the same morning it was probed: Spotify rebuilds often, so
"latest" is always fresh and the 90-day fuse is a non-event for a box
that updates. Design:
- **Trigger:** the idle-shutdown hook (`idle.py`, the backup's slot:
  nothing plays, the radio is free, the run is bounded by
  `BACKUP_MAX_S`-style patience) PLUS the weekly timer as the safety
  net for boxes that are never shut down cleanly. Both call one
  `soloistd.update()`; both skip whenever `_audible_now`, and on ANY
  wifi otherwise — hotspot included (owner, 2026-09-04: the box does not
  ration the owner's data; 12.8 MB once per build change).
- **When:** the CHECK whenever the hook/timer fires (free); the DOWNLOAD
  only when the installed build nears expiry (AM-55 — superseding the
  "whenever the ETag changed" first draft). Expiry is read from
  the child's own startup line ("client expires in N days", FIELD
  FINDING #3), surfaced as `/soloist/health.days_left`; below 21 days
  with no successful update the screen warns, below 7 it is red, and
  an exit-10 child becomes the clear "Spotify trenger oppdatering"
  state — never a silent box.
- **How:** download to a tmp under the binary's dir, verify the
  `x-amz-checksum-crc32c` against the file (not a signature, but it
  catches every truncated or corrupted download, which "TLS +
  exec-sanity" did not), run `--version` on the new file (exec-sanity
  + the build timestamp), `os.replace`, store the ETag, restart the
  child only if it is idle (the plan's "defer swap while playing").
  Never `apt`-style pinning, never a rollback copy beyond the previous
  binary kept as `soloist.prev` for one cycle.
- **Redistribution:** the box downloads for itself from Spotify's URL;
  the repo never ships the archive (the docs forbid it).

**D2. The API key is entered in the PWA, not at install time.**
`--soloist` provisions units and config with NO key; soloistd starts
and sits in a clear `needs-key` state (screen + `/status`, the bedtime
rule) until `POST /soloist/configure {api_key}` — the backup page's
pattern: token-gated, local confirm in the PWA before submit, written
`0600` under `/etc/vibb/soloist.json`, SECRET tier of the backup
whitelist next to `storytel.json`/`spotify-api.json`. The child is
then started with `-k` from that file; the key never appears in a unit
file, an argv visible to `ps`, or a log line (the docs: "treat as
secret" — so it goes in via an env file the unit reads, `EnvironmentFile=`,
and the child gets `-k "$SOLOIST_API_KEY"` from a wrapper, not from
the daemon's argv). Rotating it = the same POST; removing it = the
`needs-key` state again. Pairing (`--pair`) stays a separate PWA step
after the key.

**D3. Cache warming fires on library ADD, gated on the radio, not on
the charger.** The plan gated warming on charger + idle + home wifi.
The owner's call: the moment a Spotify entry is saved in the PWA, warm
it — the bench proved whole-file caching from ~2 s of play (91 MB from
30 s of a 157-min episode), so a playlist warms in minutes, and the
kid's next tap is then radio-free. Gates that STAY, because they are
the same invariants the rest of the box lives by:
- **never during active A2DP playback** — the shared-radio rule every
  guard in `radio.py`/`_audible_now`/the sweep's `BUSY_CHECK` enforces;
  a warm that starts while the box is idle ABORTS the instant a play
  starts (any button/tap/card), exactly like the sweep yields;
- **any wifi counts, the hotspot included** (owner, 2026-09-04: "er den
  på wifi, så skal den jobbe med cachen, uansett"). The earlier
  home-wifi-only gate is dropped: a car trip on the phone's hotspot is
  exactly when the next tap should already be cached, and the owner
  owns that data budget, not the box. The updater follows the same
  rule (D1).
- **silent by construction** — the child is retargeted to `vibb_null`
  for the warm (§I), volume-0 as belt; the HAT and BT nodes stay
  `suspended` (bench B9 asserts it);
- **one engine, one session** — warming cannot overlap the kid's
  Spotify playback (same child), and while the kid plays a podcast on
  the HAT (no A2DP) warming may proceed: PipeWire mixes, the null sink
  is a separate node, and wifi is free.
Dropped from the gate: charger, idle, and the wifi kind. The trigger is the library
write (`/library` save → the sweeper's existing wake, a new branch for
soloist-routed entries with `cache: N`), plus the sweep's normal pass
for anything missed (offline at add time, aborted by a play).
Play-history pollution stays accepted (it is the kid's content on the
kid's account). The mechanism per item: `play uri` → wait for the first
`track_changed` and ~2 s → `skip_next` … until the listing is
exhausted, with the resume-walk's volume shroud; the cache canary's
ledger records what was warmed so a swap (D1) can re-warm the same
list if the cache turns out to be voided by a build change.

### QA pass on D1–D3 (2026-09-04) — amendments applied

The full pass is Appendix D. What it changed, by ID:

| ID | Amendment |
|---|---|
| AM-36 | **The warm is INVISIBLE in the dialect.** While warming, soloistd's `/status` returns the frozen pre-warm snapshot (track, paused/stopped, position, `play_origin` unchanged); the warm shows only on `/soloist/health.warming`. Otherwise `_spotify_bookmarker` writes the warm's track under the KID's context (bookmark poison: the next tap walks for a uri that is not in that context) and — with any non-box origin value — `_arbiter` reads the warm as a phone takeover and stops the podcast. A warm origin cannot be a `play_origin` value; both consumers treat non-box as phone. |
| AM-37 | **The daemon's sweeper drives the warm, not the sidecar.** `/run/vibb-radio-busy`/paging markers are root-owned and soloistd runs as `$RUN_USER`, so a sidecar "yielding like the sweep" silently no-ops. The sweeper already wakes on `/library` save (`_sync_wake`), coalesces bursts, re-checks `_busy()` per entry and POSTs `/cache/download {uri}` — under soloist that POST IS the warm, and the sweeper touches BUSY every ≤10 s while it runs and POSTs an abort when audible flips. `wait_paging_clear()` before the first play. |
| AM-38 | **Gate = `not (_audible_now() and _streaming_now())`**, not "no A2DP". A CACHED podcast on the HAT may run under a warm; a STREAMED one may not (the warm fetches at ~250× realtime; that is the "pausing a song a two-minute fight" load). Connected-but-idle headset with no audio is allowed (the crash memory ties no crash to idle-ACL + wifi). |
| AM-39 | **Paging under a warm.** With the speaker absent btwatchd's 120 s starvation belt pages through any warm — "BT paging + wifi", the thrice-observed flap. A `vibb-warming` marker suspends the belt (a page during a warm has nothing to gain); the marker is bounded like the warm. |
| AM-40 | **Paused ≥ 10 min before a session is warm-eligible.** A warm over a loaded-but-paused kid session turns the next unpause into a resume walk (seconds, shroud race) instead of a 60 ms resume — the backup's own "resumes any second" rule. |
| AM-41 | **Stop condition = autoplay.** After each `track_changed`, `get_queue limit=1`; stop when the item's `source == "autoplay"` or `upcoming` is empty — otherwise a 30-track playlist warms Spotify's radio forever. Not in the plan before; the field is in the docs. |
| AM-42 | **Bounds.** `cache: N` keeps its podcast meaning ("newest N") for soloist entries — a show is 50–150 MB per episode and would LRU-evict the kid's own warm; a byte budget per pass from `spotify_cache_gb`; pacing ≥ 3 s/item, ≤ 100 items per pass, the rest at the next sweep; ≤ 20 min per pass, smaller on battery (`plugged_cached()`). |
| AM-43 | **Idempotence from a LEDGER, not `/cache/snapshot`.** `_precache_due` fails OPEN when `GET /cache/snapshot` is absent → every sweep and every PWA save would re-walk every playlist. soloistd answers `/cache/download` idempotently from its own ledger (warmed uris + count + build id + "aborted at index k"); `/cache/snapshot` stays 404. The ledger also drives the re-warm after a binary swap (D1). |
| AM-44 | **idle.py hold is BOUNDED.** An invisible warm reads as idle → poweroff kills it mid-walk; a visible one holds the box awake forever. `/status.warming: true` while it runs, and idle.py treats it like `ssh_active`: a hold with a hard release at the pass budget. |
| AM-45 | **`cache` default under soloist.** Today `cache` defaults to 0 (opt-in per entry). Owner's stated intent ("warm the moment I add something") → `normalize_library` defaults Spotify entries to `cache: 1` when the engine file says soloist; the PWA toggle still turns it off per entry. |
| AM-46 | **D2 wording corrected.** Soloist takes the key ONLY as `-k` (no env var, no file: the CLI reference), so it IS visible in the CHILD's `/proc/<pid>/cmdline` to any local login for the process's lifetime — the same class as go-librespot's `credentials.json` being readable by `$RUN_USER`. Honest statement: never in a unit file, the journal, or the daemon's argv. Mitigation on the box: `hidepid=invisible` on `/proc` (a mount drop-in). The file is `soloist.env` (`KEY=VALUE`, for `EnvironmentFile=`), not `.json`. |
| AM-47 | **Key validation is asynchronous** (the unit reads `EnvironmentFile` at start): write prev, write new, restart the unit, answer 202; the PWA polls `/soloist/health`, which must tell three "no"s apart from the child's own output — exit 10 → `expired`; the auth-failure line → `bad-key` (restore prev, restart again); no network → `offline` (keep the key). Which log line means bad-key is NOT in the docs: bench it once with a mangled key. |
| AM-48 | **`spotify_state` string in `/status`** (`ok|offline|needs-key|needs-pair|expired|audio-unbound`), the bool kept for the PWA; `play()` fast-fails on any non-ok state (`{"error": "spotify-needs-key"}` — the UI already routes that class) instead of spawning a player that waits 30 s for `username` and exits; the popup renders when the TAPPED source is spotify, not only the current one. And the sidecar's `/status` synthesizes `username` (Soloist's `auth_state` has none) or `play_spotify` dies at its session wait every time. |
| AM-49 | **Backup:** `VIBB_SOLOIST_ENV` (the key) and `VIBB_SOLOIST_DATA` (the `--data-dir`: session, ws files) into the SECRET tier via env paths like the rest; the `-C` cache dir excluded. A restored session is "probably valid"; `needs-pair` is the graceful failure on a new box. |
| AM-50 | **Updater shares the shutdown slot in order:** backup first (irreplaceable), then the updater, each with its own unit and budget, sum < the 600 s marker window; download resumable with `Range:` (the CDN advertises `accept-ranges`); stale `*.tmp` deleted first; a tmp is trusted only with its stored ETag+length. Timer: MONOTONIC (`OnBootSec=15min` + `OnUnitActiveSec=6h`) like the backup — a persisted calendar timer fires at boot on the RTC-less bogus clock, inside the radio storm, with TLS failing against 1970; gated on `clock_trusted()` and `_audible_now`. |
| AM-51 | **crc32c settled — full-object, and the code is 15 lines.** Downloaded the 12.8 MB archive once (2026-09-04): a table-driven CRC-32C (reflected 0x82F63B78, check value 0xE3069283) over the whole file equals `x-amz-checksum-crc32c` exactly (`IrqQuw==`), so it is NOT a composite multipart checksum; 1.6 s on the dev box, ~15 s on a Zero, run nice-19. Archive members: `soloist`, `CHANGELOG.md`, `THIRD_PARTY_LICENSES.txt`. |
| AM-52 | **"Idle" for the post-update restart** = no track OR paused ≥ 10 min, AND not audible, AND no hands on the box; a paused session may be restarted because the bookmarker flushed on pause and `play()`'s resume falls through to the bookmark; mark with `note_go_restart()`; never on the poweroff path; if the new child fails N starts, swap `soloist.prev` back automatically. |
| AM-53 | **Engine toggle wiring:** a read-only `audio_stack_peek` (env > file > bluealsa, no write) for the refuse; the engine file written AFTER `audio_stack_apply` succeeds; `VIBB_GO_CONFIG` UNSET on the daemon under soloist (else the supervisor's zeroconf lock rewrites go-librespot's config and restarts the soloist unit every tick); `VIBB_GO_API`/`VIBB_GO_UNIT` on daemon, bt-reconnect, idle, buttons, rfid; `extra.sh` derives the engine unit from `/etc/vibb/spotify-engine`; the sidecar PERSISTS the exit-10 latch (the supervisor's park/unpark starts and stops the unit); the seam pin's allowlist becomes `{install.sh, spotify-engine.sh}`. |
| AM-55 | **Download only near expiry (owner, 2026-09-04).** D1 said "whenever the ETag changed"; Spotify rebuilds roughly daily (bygg `20260901` on the bench, the CDN archive dated 4 Sep 06:09 the same morning it was probed), so that pulled 12.8 MB most days for functionally identical builds. Now: the CHECK stays free and frequent (idle-shutdown + every 6 h), the DOWNLOAD happens only when the installed build has ≤ `VIBB_SOLOIST_UPDATE_DAYS_LEFT` (30) days left per the sidecar's `/soloist/health.days_left`, or is expired/latched, or its expiry is unknown, or `--force`. Otherwise the run records what is available (`state.available`) and answers `not-yet`. Net: one download per ~60 days, whatever Spotify's cadence. |
| AM-56 | **Cadence ~30 days, and an expired build kicks the download NOW (owner, 2026-09-04).** The threshold is 60 days left, i.e. the installed build is ~30 days old: a fresh build about monthly, which also keeps ≥ 60 days of margin for a long offline stretch (~12 × 12.8 MB a year). And an EXPIRED build no longer waits for the next shutdown or the 6 h timer: the daemon's `_kick_soloist_update()` starts the updater unit `--no-block` the moment anyone notices — a tap on a Spotify card (`play()`'s `spotify-expired` branch), the supervisor's tick after a boot onto an expired build, or the PWA's "Update Spotify now" (`POST /soloist/update`) — once per 10-minute cooldown; the unit's own gates still apply, and the sidecar drops the latch and restarts the child (idle, since nothing plays). |
| AM-54 | **Volume shroud recovery:** a sidecar dying mid-walk leaves Connect volume at 0; `_apply_box_volume` heals on the next tap, and the sidecar restores on its own start. |

### Branch state, 2026-09-04 evening (36 commits over `main`, suite 176 files green)

> **2026-09-05 (first Zero install, AM-57):** `--pipewire --soloist` on a fresh Trixie Lite died twice in install.sh: `BA_UNIT: unbound variable` (bluealsa-only block read outside its guard under `set -u`), and the final `enable --now` named the masked go-librespot. Both fixed and pinned. Same run showed Debian enabling `bluealsa-aplay` (phone→box player) and PipeWire's *user-session* units; `_as_mask_idle_units` now masks bluealsa-aplay on both stacks and `--global` masks the session PipeWire/WirePlumber whenever the packages exist, so an ssh login never starts a second WirePlumber against BlueZ.

Everything in steps 3–5 except 4d (warming) and the screen popup is in
the tree and pinned. What is left, by who can answer it:

| Owed | Who |
|---|---|
| 4d warming (AM-36..45, decided in §4d.6 as AM-62..81) | **step 2 BUILT 2026-09-05 night: the sidecar core** — `warm_start`/`_warm_run`/`_warm_one`/`_dwell` on `vibb_null` with a generation-checked child, ONE `_restart_for`, frozen-as-stopped `/status`, ledger + order + meta stores (tmp+fsync+replace), size-based dwell with the baseline taken before the fetch, abort-first `/player/*`, `/cache/abort`; pinned in `tests/soloist_warm.py` W1–W9 against the shared fake in `tests/soloist_fakes.py` (a scripted cache writer: fast/slow/stall/already-cached, one-block prefetch that the real file grows from). **Step 3 BUILT 2026-09-06 00:xx:** the sweeper's soloist branch stays with the pass (`library._warm_entry`: POST, 5 s poll touching BUSY + `vibb-warming`, `_busy()` → `/cache/abort`, `_precache_done` only on `done`; AM-45 default `cache: 1`), `radio.touch_warming/warming` + btwatchd's yield holds on it before the belt, `daemon._warming()` (5 s cached health, expired deadline = none) → `/status.warming`, `ORCH.play` aborts the pass and waits BEFORE `_kick_bt_connect`, `_PS_KICK` at pass start, Sonos `sonos_map_trusted=False` on a stale listing, idle.py `warming_hold()` with the 25 min hard release, `backup._box_busy` counts warming, `accept_spot_bookmark` rejects a track no longer in the remembered list. Pinned: `sweep_warm_gate.py`, `warm_status.py`, `bt_radio_yield` 5, `idle_shutdown` 10. **Step 4 owed: the Zero** — add a list, watch the pass, wifi off, play. |
| the SCREEN popup for `spotify_state` (ui.py) | mockup first, per the UI rule |
| `hidepid=invisible` on `/proc` (AM-46's mitigation for the `-k` argv) | install.sh, one mount drop-in; decide with the owner |
| AM-26 boot-fail grace in btwatchd | only if bench B1 shows `NotAvailable` during WirePlumber's init |
| bench: does `skip_next` cancel the in-flight fetch; is a truncated file served partial or re-fetched | the Pi 5 with a paired Soloist (two lines in `soloist_spike.py`) |
| bench: which child log line means bad-key (AM-47); the order of `get_queue.previous` (assumed most-recent-first) | same session |
| bench S4 (codec/suspend/no-110b/headset buttons), S3c on a flash, go-librespot's live reopen through pipewire-alsa (s6) | the spare Zero on Trixie Lite |
| ~~the HAT node's name~~ — SETTLED from the kernel source 2026-09-04: Pimoroni's README says only `dtoverlay=hifiberry-dac` (nothing on card names or PipeWire); the overlay's `hifiberry,hifiberry-dac` binds `rpi-simple-soundcard.c`, whose table sets `.card_name = "snd_rpi_hifiberry_dac"` (driver_name `RPi-simple`, DAI `HifiBerry DAC`). ALSA's id `sndrpihifiberry` is that name stripped; PipeWire's `alsa.card_name` is that name verbatim, so `find_local_sink`'s `hifiberry` match is guaranteed. The full node name is **confirmed on the Zero 2026-09-05: `alsa_output.platform-soc_sound.stereo-fallback`**, card `snd_rpi_hifiberry_dac` (`sndrpihifiberry`). | closed |

**Owed to the bench before warming is coded (QA item 5):** does a
`skip_next`/`pause` CANCEL the in-flight fetch (then "2 s per item" is
too short and the ledger marks an item warm only when its cache file
stops growing), and is a truncated file served partial on replay or
re-fetched? Two additions to `bench/soloist_spike.py`.

**Go/no-go (QA):** GO for step 3 now; the sidecar's core (supervision,
persisted latch, health states, WS client, dialect `/status` and
`/player/*`, the walk, the binding) may be written against the fake WS
server now; warming waits for the bench fact above.

---

# PART 1 — Architect design (2026-09-02), with QA-2 marks

Grounded in tree `33af425`. Every PipeWire/WirePlumber key I am not certain of on Trixie (PipeWire 1.4.x, WirePlumber 0.5.x) is tagged **(verify on bench)**; the bench step that verifies it is named. Nothing in this document modifies the repo.

Design stance in one line: **keep every field-hardened vibb mechanism exactly where it is, and make PipeWire look like ALSA to it.** The migration replaces the *transport owner* (bluealsa → PipeWire/bluez5) and the *pcm slave* (`type bluealsa`/`hw:` → `type pipewire` with a pinned node), and nothing else. The previous architect's ~415 deleted lines came from going native (dropping `reopen_go_output`, `_go_output_rebuild`, half of `set_output`); this design deletes none of that until Phase 4 and even then only bluealsa-specific lines, which is why the test damage shrinks from "5 rewritten + 17 swapped" to "0 rewritten, 4 fixture-swapped, ~9 new".

---

## 4d — the Soloist sweep (warming), implementation-ready draft — 2026-09-05 night

Written after the first evening on the Zero, from facts, not the bench of 09-03.
It supersedes the "after the bench fact" placeholders in AM-36..45 where they
conflict; the amendment numbers below say which. Everything here is CONSUMED
from Soloist as documented and probed; nothing asks Soloist for what it has no
command for.

### 4d.0 Facts this design rests on (all measured on the Zero, 2026-09-05)

| # | Fact | Where it came from |
|---|---|---|
| F1 | Soloist has NO "fetch without playing". Commands: play/pause/skip_*/seek/set_*/add_to_queue/activate/deactivate + the queries get_auth_state/get_state/get_queue. | docs, `bench/soloist_probe.py` |
| F2 | `get_queue limit=0` answers in 0.04 s with the ACTIVE queue: `previous` (≤ 10, newest first) + `upcoming` (≤ ~80). Queries are not acked. A second WebSocket client is accepted. | probe, AM-59 |
| F3 | The whole list is visible only at a context's START (`previous` empty). The sidecar snapshots it there and merges later windows (AM-60). | AM-60 |
| F4 | Entities carry name, ONE 64 px cover (upgraded to 640 by prefix, AM-61), album, artists, duration_ms. No revision / snapshot id anywhere. | probe `--raw`, AM-61 |
| F5 | Soloist's audio cache is `$CACHE_DIRECTORY/cache/<2 hex>/<40 hex>.file`, content-addressed, opaque to us — it cannot say "is track X here". 24 files / 58 MB after an evening. | `ls`/`find` on the Zero |
| F6 | A track that plays on is fetched WHOLE within seconds (2.6–5.4 MB at 160 kbps). A `skip_next` before that leaves a STUB — seven files of exactly 131 168 B (one 128 KiB block + 96 B header), plus 182 KB / 595 KB / 1.4 MB partials from the resume walk's fast skips. So "skip cancels the fetch" = YES, and the stub is not a cached track. | the cache listing |
| F7 | `spotify_cache_gb` (PWA) reaches Soloist as `-z <MB>` at CHILD START only; `resize_spotify_cache` returns early under soloist (no `GO_CONFIG`), so a PWA change applies at the next child restart, not live. | `pi/soloistd.py:323`, `pi/vibb/output.py`, `pi/vibb/sysinfo.py:112` |

### 4d.1 The rule

A sweep is a SILENT PLAY. There is no other way to warm a Soloist cache. The
silence is by construction, not by volume: the child is restarted with
`-d vibb_null` (the null sink from `10-vibb.conf`) for the whole pass, so no
sample can reach the HAT or a headset whatever the volume, the shroud, or a
bug does. The AM-38 gate holds on top (never while the box is audible AND
streaming), and AM-39/40 stay as written.

### 4d.2 One pass, per library entry with `cache` set (AM-45), in library order

1. **Start silent.** Sidecar: child on `vibb_null`, `play uri`, `pause` on the first `track_changed` (the resume walk's own first two steps). `/status` keeps the frozen pre-warm snapshot (AM-36); `/soloist/health.warming` shows the pass.
2. **Snapshot.** `get_queue limit=0` — order, and every entity → the persistent METADATA store (`meta.json` in `$STATE_DIRECTORY`: uri → {name, artists, cover (640), album, duration}) and the persistent ORDER store per context (uri → [track uris] as last seen at a start). Fingerprint = sha1 of the ordered uris (the first-window truth; lists > ~80 extend as the pass walks).
3. **Decide.** Ledger entry for the context: {fingerprint, warmed: [uris], build, aborted_at}. Same fingerprint + every uri warmed + same build → done, next entry (this is the owner's "length/fingerprint as a proxy for unchanged", and AM-43's idempotence: the ledger, not `/cache/snapshot`, which stays 404 — the LIBRARY's gate keeps failing open and costs nothing because the sidecar answers "done" from the ledger). Changed fingerprint → diff; only uris not in `warmed` are walked. A new build (D1 swap) empties `warmed` (AM-43).
4. **Walk.** For each uri to warm: it must be the CURRENT item (skip_next until it is; the resume walk's loop). `play`. Dwell until the cache directory stops growing: poll `os.scandir` of the newest-mtime dir every 250 ms; "fetched" = total bytes unchanged for 1.0 s after having grown; cap 30 s per track (a stall = wifi gone, abort the pass). Then `pause`, mark warmed, persist the ledger, `skip_next`. F6 says a skip BEFORE the growth stops leaves a stub — the dwell is the whole point.
5. **Stop.** AM-41 as written: after each `track_changed`, `get_queue limit=1`; `source == "autoplay"` or empty `upcoming` ends the context. Pass bounds AM-42 (≤ 100 items, ≤ 20 min, smaller on battery, pacing ≥ 3 s — the dwell IS the pacing).
6. **Abort.** A play request, `_audible_now() and _streaming_now()` flipping true (AM-38), a headset transport becoming active, low battery, or the idle hold's hard release (AM-44) → `pause`, persist `aborted_at`, restore the child to the real output node, then `/status` unfreezes. The next pass resumes at `aborted_at`.
7. **End of pass.** Child restarted onto the real output node; the frozen `/status` snapshot lifted; `warming: false`.

### 4d.3 What the daemon drives (AM-37 stands)

The sweeper POSTs `/cache/download {uri}` per entry; under soloist that POST is
"warm this context now, from the ledger" and returns 202 at once (the pass is
the sidecar's thread). The sweeper keeps touching BUSY every ≤ 10 s while
`/soloist/health.warming` is true and POSTs `/cache/abort` when its gate
flips. `/status.warming: true` for idle.py (AM-44). Nothing else in the daemon
changes: the metadata store makes `/context/tracks?uri=<any known context>`
answer from disk when the context is NOT active (today: ready+empty), which
is what the PWA's picker and the hold on Y need for a list that is not
playing — the same endpoint, the same shape, no new route.

### 4d.4 Costs and numbers

- One 40 ms query per start; the dwell is bandwidth-bound: 3–5 s per track on
  home wifi (2.6–5.4 MB), a 22-track list ≈ 1.5 min, RF at the streaming
  level for that long. On the hotspot the pass runs (owner: hotspot allowed)
  but the per-track cap catches a stall.
- Disk: `meta.json` ≈ 400 B per track; 1000 tracks = 0.4 MB. `order.json`
  ≈ 30 B per track per context. Ledger ≈ 100 B per context.
- The Soloist cache itself is bounded by `-z` (F7); its eviction is invisible
  to us, so a warmed uri can be gone. Mitigation: ledger entries older than
  30 days are re-walked; the owner's "playing offline" is the acceptance test.

### 4d.5 Open items for the QA/architect pass (asked explicitly)

- Q1 Is the cache-growth dwell robust when Soloist prefetches the NEXT track
  while the current one plays (growth would not stop)? If so the dwell needs
  "no growth for 1 s OR the growth belongs to a second file".
- Q2 The child restart onto `vibb_null` and back: two restarts per pass, each
  a WebSocket reconnect and a `get_auth_state`; is a session state (Connect
  active device) lost across them? `is_active: false` was observed at rest.
- Q3 Frozen `/status` (AM-36) versus the bookmarker's 3 s heartbeat and the
  screen's 1/s poll: any consumer that reads position and expects it to move?
- Q4 F7 parity: should `spotify_cache_gb` restart the engine unit live under
  soloist (one `go_unit_cmd("restart")` in `resize_spotify_cache`'s soloist
  branch), given a restart mid-play is a resume walk?
- Q5 The order store makes `/context/tracks` answer for a non-active
  context from disk. `cached: true, ready: true` there means "from the last
  start" — is any daemon path going to treat that as live and, e.g., hand a
  stale index to Sonos?

### 4d.6 QA + architect pass, 2026-09-05 night — decisions (AM-62..AM-80)

Two independent read-only passes over 4d.0–4d.5 against the code (architect
A1–A13, QA Q1–Q28). Verdict of both: **not implementation-ready as drafted**;
the silence premise was false in code, the kid's play button during a pass
was dead, and the library's own state machine would mark albums done on the
202. Everything below is DECIDED and supersedes the draft where it conflicts.
The draft's numbered questions Q1–Q5 are answered inline.

| # | Decision (what the code will do) | From |
|---|---|---|
| AM-62 | **The child is started on `vibb_null` through an explicit override, and every restart path goes through ONE `_restart_for(reason)`.** `start_child` today derives the node from output.json unconditionally (`soloistd.py` `self.node = self._node_for(self.current_pcm())`), so "warm on vibb_null by construction" was false, and three paths — the crash restart in `_wait_child`, `POST /player/output`, `POST /soloist/pair` — would hand the child back to the REAL sink under a running pass, after which the pass's next `play` is audible at session volume. Fix: `warm_node` override honoured by `start_child`; a child **generation counter**; the pass checks generation before EVERY command and aborts on change; `_restart_for` sets abort, joins the pass thread, then restarts onto the real node. | A1, Q1 (BLOCKER) |
| AM-63 | **Silence belts on top of the node:** before a pass, `vibb_null` must be present in `pw_dump()` else the pass is skipped; `set_volume 0` before the pass's first `play` (the resume walk's own shroud); the authoritative bind check runs 0.5 s after the first playing event and requires `sinks == {"vibb_null"}` — anything else aborts the pass and sets `audio-unbound`. A restore that fails leaves `node == vibb_null` → `_derive_state` reports `audio-unbound`, never `ok`. A `warm-active` marker in the state dir is deleted (and logged) by every sidecar start, so a sidecar crash mid-pass cannot leave a silent box that claims `bound`. `health.warming` carries a deadline; an expired flag reads as false. | Q2, Q3, A12 |
| AM-64 | **The frozen `/status` is honest: `stopped: true`, last track kept, `paused: false`, `play_origin` unchanged, `spotify_state` LIVE.** The restart onto `vibb_null` ends the kid's session anyway; a frozen `paused` made the daemon's in-place `resume` shortcut un-pause the WARM child on the null sink — a dead button. With `stopped` the daemon takes the bookmark walk (the proven post-reboot path). The freeze is installed BEFORE the null restart and lifted only after the restored child reports `idle` — otherwise the arbiter sees the warm's context as a phone takeover for a beat and kills the kid's podcast. `bookmark_step` returns None on stopped, so no bookmark poison (AM-36's intent, corrected wording). | A3, Q5, Q7, Q9 |
| AM-65 | **Every play-class `/player/*` during a pass = abort → join → restore → execute.** `play/resume/playpause/next/prev/seek` set the abort event, wait for the pass to yield (bounded), restart on the real node, wait for the WebSocket (≤10 s else 503), then run under `ENGINE.lock`. `pause` → 200 no-op; `volume`/`shuffle_context` → stored only. The pass child is terminated with kill after 1 s (not the 5 s grace). Target to beat: the daemon's 8 s play timeout with its "did it land" recheck. Under soloist `ORCH.play` POSTs `/cache/abort` and waits for `warming == false` BEFORE `_kick_bt_connect()` — a BT page under a fetching pass is the thrice-observed flap. | A2, Q5, Q6, Q25 |
| AM-66 | **Locking:** the pass thread takes `ENGINE.lock` per step (one `cmd` + its wait), never across a dwell; re-checks abort + generation under it. `cmd()`'s ack correlation by verb is otherwise crossed by a daemon POST of the same verb. `/context/tracks` for the warm context is serialized under the same lock. | A2, Q25, Q26 |
| AM-67 | **The gate stays `_busy()` = audible (today's `BUSY_CHECK`); AM-38's "audible AND streaming" relaxation is DROPPED.** Two reasons from the code: the sweeper's own BUSY touch makes `_streaming_now()` true, collapsing the relaxed gate anyway; and relaxing it would run the podcast/storytel downloads under audible cached A2DP — the coex leg. The sweeper's soloist branch polls every 5 s (touch BUSY + `vibb-warming`, `_busy()` → `/cache/abort`, battery). `_PS_KICK.set()` at pass start so wifi power save is off under the CDN burst. AM-38 is amended, not the code. | A4, Q20 |
| AM-68 | **AM-39's `vibb-warming` marker is BUILT, not assumed:** `radio.touch_warming()/warming()` (TTL 30 s, touched by the sweeper's 5 s poll); `btwatchd._radio_yield` holds on it BEFORE the 120 s starvation override, bounded by the TTL; the sidecar `wait_paging_clear()`s before EVERY `play`, not only the first (it reads the PAGING marker fine as `$RUN_USER`). | A11, Q21, Q6 |
| AM-69 | **idle.py, backup and the updater see the pass.** `daemon.status()` gains `warming` (from a cached `/soloist/health`); idle.py holds on it like `ssh_active` with a hard release at 25 min; `backup._box_busy` counts `warming`; the sidecar refuses to start and aborts a pass on a fresh `poweroff-imminent`. Live bug found on the way: the sidecar's `RUN_DIR` resolves to `/tmp` as `$RUN_USER` (`/run` not writable), so `_poweroff_imminent()` has NEVER fired on the box — fixed now: `Environment=VIBB_RUN=/run` in the unit, `RUN_DIR` from `vibb.paths`. | A5, Q19 |
| AM-70 | **The library stamps `_precache_done` only on `result: done`.** Today it stamps on the 202 and, for album/track/show kinds, `_precache_due` returns `prev is None` → an aborted album pass would never be re-POSTed. The sidecar keeps a FIFO of contexts (duplicates coalesced); POST answers `{queued|done}`; the sweeper waits for `warming == false` before the next POST and stamps from the ledger's result. Health shape: `warming: {uri, idx, n, started, until, result}`, `result` retained after the flag drops. | A6, Q24 |
| AM-71 | **The dwell is size-based, per-file, over the whole cache tree.** Directory mtime does not move on writes to an existing file, and the current track's bucket is unrelated to a prefetch's. So: snapshot the file set of `cache/*/` before `play`; watch the DELTA files with per-file sizes at 500 ms (≤256 scandirs, ms on a Zero). "Fetched" = a delta file ≥ 0.85 × duration_s × kbps × 125 B (96 kbps floor until the received bitrate is benched; a 131 168 B stub never passes) AND no growth for 2 s. Silence alone is not a signal: on a ~100 KB/s hotspot a 128 KiB block lands every 1.3 s. Already-cached = threshold met at t=0 → warmed at once, dwell 0 (this is also what makes a resume walk through warmed items cheap). A second delta file is the prefetch — ignored, it completes under the next item. Stall = no growth for 5 s below threshold → `radio.internet_up()` decides skip-track vs abort-pass; cap = max(30 s, expected_bytes / 50 KB/s). A track Soloist auto-skips (unavailable) → ledger state `unavailable`, not re-walked. | A9, Q10–Q13, draft Q1 |
| AM-72 | **Ledger keys.** Fingerprint = sha1 of the SORTED uris of the first window (ordered = never "done" under shuffle, which persists as a Soloist option) plus `complete = len(upcoming) < window`; `done` requires `complete`; an incomplete list re-queries `get_queue limit=0` when the walk reaches the window's end (lists > 80 finish over passes — AM-42 kept). `aborted_at` is DROPPED: the `warmed` set is the resume point. `self.build` is reset at every `start_child` (today it is set once per sidecar process, so AM-43's re-warm after a D1 swap never fired); ledger entries also carry a random `cache-id` written into `CACHE_DIRECTORY` at first child start (a restore, a cache wipe, a `-z` shrink change it → `warmed` emptied — the ledger rides in the backup's secret tier, the cache does not) and `z_mb`. A context verified `done` is re-verified at most once per 24 h; if every cached context is done-and-verified there is NO restart at all — a "done costs nothing" pass otherwise costs two restarts and the kid's paused session. | A7, Q14–Q18, draft Q2 |
| AM-73 | **Stores:** `$STATE_DIRECTORY/vibb/` — `meta.json` (uri → `entity_to_track` shape), `order-<sha1[:12]>.json` per context, `ledger.json` — written tmp + fsync + `os.replace` (the `content.py` pattern; `library.py`'s tmp+replace lacks the fsync), loaders tolerate truncation (`{}`), never next to Soloist's own `-D` files. `_listing_cache` becomes the in-memory mirror of the order store, keyed per uri (today: one context). | A8, Q28 |
| AM-74 | **`/context/tracks` from disk for a NON-active context** answers `ready: true` with `stale: true, remembered_at`; **`cached` becomes a COUNT** (the fork's dialect; the sidecar's bool made the PWA picker compute `True < 22` = "still filling" on every list — a live bug, fixed now). The Sonos hand-off sets `sonos_map_trusted = False` for any remembered listing (a same-length reorder would otherwise send the wrong `track_index`; the existing drift resync heals it); the picker uses it freely; adopt is harmless. | A-Q5, Q27, draft Q5 |
| AM-75 | **A bookmark for a track no longer in the list is rejected** (`accept_spot_bookmark` checks the uri against the remembered order) → clean start instead of a 300-skip walk landing at random. | Q8 |
| AM-76 | **Phone takeover during a pass aborts it:** `auth.is_active` flipping or a `context_changed` for a uri the pass did not request. | Q4 |
| AM-77 | **AM-42's `cache: N`, stated:** playlist/album/artist with N > 0 = the whole list under the ≤ 100/pass bound; show N = the newest N episodes (Soloist's `play show` order vs "newest" — bench line). The byte budget from `spotify_cache_gb` and a hotspot byte cap (~4 MB × items) go into the numbers. The POST carries `{uri, budget_s, max_items, max_bytes}`. **No battery threshold — owner 2026-09-05: the warm follows the same rule as every other sweep**, which today has none (`_cache_sweeper`: "Sweeps run on battery too: a box that mostly lives off the charger otherwise never syncs at all"); the only gates are `_busy()` and the pass budget. AM-42's "smaller on battery" is kept only as the budget `plugged_cached()` already picks. | C2, Q22, Q23 |
| AM-78 | **`spotify_cache_gb` does NOT restart anything live (draft Q4: no).** `go_unit_cmd("restart")` would restart the sidecar unit mid-play and mid-pass; `-z` is read at every child start, so the pass's own restarts and AM-52's idle restart already apply a PWA change. F7 stands; `resize_spotify_cache`'s early return is correct. | A-Q4, Q17 |
| AM-79 | **Bench lines before the walk is trusted** (one evening on the Zero, `bench/soloist_probe.py` + the cache listing): (a) does Soloist prefetch the next track while one plays; (b) does it keep fetching into a stream on `vibb_null` (`node.passive = true`) — file size after 10 s of `play` there; (c) the bitrate actually received (`spotify_bitrate` is go-librespot-only); (d) a fast skip through an already-whole file leaves no stub; (e) `play show`'s queue order; (f) whether the content-addressed cache survives a D1 build swap. | A13, Q2, Q12 |
| AM-80 | **Tests:** new `tests/soloist_warm.py` on the existing fakes, which grow: a scripted cache writer (128 KiB blocks at scenario rates: fast, slow-bursts 1.3 s/block, stall at 131 168 B, prefetch in another bucket, tiny track, already-cached, a second file created mid-fetch), `get_queue` honouring `limit`, a 10-entry broadcast on every skip, `TRACKS` longer than the window, trailing autoplay, an auto-skipping unavailable track, `context_changed` from "the phone" and `is_active` flips, fake-child modes `crash-after-play` and per-start numbered `argv.json` (asserting `-d vibb_null` then the real node, and `-z`), pw-dump graphs with/without `vibb_null`. Cases W1–W9: 202 + health shape + child on `vibb_null` + frozen-stopped `/status` with live `spotify_state`; ledger done/diff; play mid-pass = pause → restart real node → walk, and `/output` + `/pair` mid-pass abort first; `/cache/abort` idempotent; stop on autoplay/empty; stub never warmed, prefetch ignored, stall → result; crash mid-pass restarts on `vibb_null`; non-active listing from disk with `stale` + numeric `cached`; poweroff-imminent refused. New `tests/sweep_warm_gate.py` (sweeper vs a fake sidecar): 5 s poll, abort on gate flip, `_precache_done` only on done (an aborted album stays due). Extend `idle_shutdown` (hold + hard release), the precache gate (AM-45 default under `VIBB_GO_UNIT=vibb-soloistd`), the btwatchd yield test (warming marker), and the contract's TRANSLATE line for `/cache/download`. | A §4, Q §tests |
| AM-81 | **AM-79 (a)(b)(c) answered on the Zero, 2026-09-05 21:08, `soloist_probe.py --play`.** (b) **Soloist fetches the WHOLE track into `vibb_null`**: a manual child on `-d vibb_null` pulled 4 609 824 B for a 261 s track in 2.3 s (a 17 KB tail at 5.3 s), 141 kbps implied — the silent pass on the null sink stands. (a) Prefetch of the next item is exactly ONE block: a 131 168 B file appears alongside the main fetch and never grows — so F6's 'seven stubs from skips' were prefetched first blocks, not cut fetches; the dwell's size threshold already ignores them, and 'a second new file' must not be read as a parallel full fetch. (c) 160 kbps received (161 kbps on the real sink, 3 671 464 B / 183 s). Also seen: a 0-byte temp file that lives ~3 s — the watcher must tolerate files vanishing. The manual start used the unit's exact argv with only `-d` changed, which is what AM-62's override does. Remaining bench lines: (d) fast skip through a whole file, (e) `play show` order, (f) cache across a build swap — none gates the build. | probe A + B |
| AM-82 | **The first real pass on the Zero, 2026-09-05 23:04: `play failed: command requires authentication`.** The pass's first `play` went out a beat after the child on `vibb_null` accepted the socket, while the child was still "restoring session" (→ "logged in as …" ~1 s later). Two fixes in `soloistd.py`: (1) `_wait_ready(timeout, gen, abortable)` — the socket for THIS gen **and** `auth.logged_in` — before the pass's first command and before the Handler's abort-first play; (2) **the restore grace**: a fresh child answers `get_auth_state` `logged_in=false` while restoring, which derived to `needs-pair` for that second — and the daemon fast-fails a Spotify tap on `needs-pair` (AM-48), so a tap during ANY restart (pass start, pass end, output switch) would have said "not paired". Inside `RESTORE_GRACE_S` (8 s, env `VIBB_SOLOIST_RESTORE_GRACE_S`) a not-logged-in young child is `starting`; one re-derive at the grace's end makes a never-logged-in child honestly `needs-pair`. The fake now logs in 0.6 s after connect (`login_delay_s`), resets playback per child (a fresh process is idle), and its `pw-dump` can **follow** the newest child's `-d` node (`install_pw_dump("follow")`) — the static graph installed ahead of a pass had hidden both bugs. Pinned: warm W1 (no `needs-pair` across three children), sidecar 10 (grace → needs-pair at 1.5 s), sidecar 7b (lazy stream, wrong sink at play). | field + tests |
| AM-83 | **Second real pass on the Zero, 2026-09-05 23:26 — the pass runs end to end** (Edith 11 rows: 9 cached + 2 fetched in 40 s; Sverre 11 rows). Two findings. (1) **A cached track right after a fetched one read `stalled`** (twice, 6 s each): the previous file's late tail (AM-81: ~17 KB at ~5 s) lands during the next dwell, `seen_any` flips, nothing else grows, `STALL_S` expires. Dwell now ignores growth below `TAIL_MAX_B` (64 KB, under a block) on a file that existed at the baseline, and judges a file that DID grow by its whole size (a partial from an earlier play completes with a small delta). New files keep the exact one-block exclusion — a first block that never grows must still read as a stall (W6). Pinned: W10 (fetched, cached ×3 with a 17 KB tail, never `stalled`). (2) **`ledger: … forgetting 11 warmed rows (cache/size/build changed …)` at the END of both passes → `done (0 warmed)`.** The reset fires in `_warm_run`'s post-pass `_ledger_entry` because a stamp differs between the kid's child and the pass's child: `cache_id` (re-read per start from `$CACHE_DIRECTORY/vibb-cache-id` — gone if Soloist cleans unknown files in its cache dir, or never written) or `build` (per-child banner). Owner to read `ls -la /var/cache/vibb-soloist/`, the id file, and `/var/lib/vibb-soloist/vibb/ledger.json` before the fix. Until then a pass repeats its cached walk (~3 s/track) — no data loss. Also asked: the `mod.rt: Failed to connect to session bus … $DISPLAY` lines are PipeWire's `module-rt` in every client (`pw-dump`, the soloist child) falling back to RTKit over a session bus the unit user has none of; `LimitRTPRIO=95` on `vibb-soloistd.service` lets the client set its own priority and never asks RTKit — a real gain for the audio thread and the end of the noise (offered, not built). | field + tests |
| AM-84 | **AM-83 (2) answered by the box (2026-09-06 07:01): the `build` stamp, not the cache id.** `vibb-cache-id` is stable (`d2a3e639283c10eb`, written 23:04, Soloist leaves it alone); the ledger's `build` read `2026-09-06 07:00:23.796: soloist 1.3.8.13 build 1788609705 (20260905) (g5c3a2053ac) (linux/aarch64)` — the child's own log stamp is part of the banner line, so every child was a "new build" and `_ledger_entry` forgot the warmed rows at the end of every pass (the kid's child stamped at the start, the pass's child compared at the end). `_read_child` keeps the line from `soloist` on. The fake's banner now carries a live stamp in the Zero's shape, and the old parse fails W1 on the "second ask costs nothing" check (202 queued instead of 200 done) — proven before the fix. Sidecar case 1 pins the cleaned string. After the deploy the two lists walk once more (their ledger rows are empty, ~35 s each, zero bytes) and every later ask is an instant `done` with no restart. | box data + tests |
| AM-85 | **The queue window at a start is 10 upcoming on the Zero, not 80 (2026-09-06 07:19: `remembered 11 rows` for two lists the owner knows are longer; the spike's 80 was seen mid-list).** Three consequences fixed. (1) The walk **re-queries at the end of the remembered order** (`get_queue limit=0` from where it stands, `_remember` appends the unseen rows, `list grew to N rows`) and goes on to the context's real end — §4d.6's 'incomplete list re-queries at the window's end' was designed but never built. (2) `complete` is no longer `len(rows) < 80` at the start; it is set at the walk's END when every row is warm and the queue ended (autoplay/empty); a remembered order never proven complete makes the walk continue past its last row. (3) A **fresh start no longer reseeds** the remembered order to one window when the new window is a prefix of a longer known order (the kid pressing play after a pass kept the 11-row list, not the 22-row one) — a list edited at its head still reseeds, and the fingerprint then drops removed rows as before. `LEDGER_V = 2`: a row from an older sidecar keeps its warmed uris but owes ONE verify walk (`complete=False`, `verified_at=None`) — the two lists on the Zero finish over the next sweep instead of answering 'already done' for 24 h. Fake: `FAKE.window` caps upcoming per query. Pinned: W11 (3-row window: remembered 4, grew to 6, done, instant done, a fresh start keeps 6), W12 (pre-v2 row: 202 + walk with no fetch, then 200). **How 'already done' is decided (owner's question):** `warm_start` answers 200 from the ledger alone when result=done, complete, every remembered uri ∈ warmed ∪ unavailable, and `verified_at` < 24 h (`WARM_VERIFY_S`, AM-72). Nothing on the box can see a list change in Spotify without playing it: a verify = two child restarts + a silent play + a skip walk over warmed rows (~0.3 s each) — ~10–15 s per list. A library edit on the box wakes the sweep but does not force a verify. Owner to decide the verify cadence (24 h now; the 6 h sweep, or on every library edit of that entry, are the cheap alternatives). | field + tests |
| AM-86 | **The `mod.rt: Failed to connect to session bus: Unable to autolaunch a dbus-daemon without a $DISPLAY for X11` line (owner, 2026-09-06: every pw-dump, twice per soloist child).** It is libpipewire's `module-rt` inside every client: it wants SCHED_FIFO 88 / nice -11 for its data thread, tries `pthread_setschedparam` first and falls back to RTKit over the *session* bus only when that fails — an unprivileged systemd service has no session bus, so libdbus tries to autolaunch one and needs `$DISPLAY`. `vibb-soloistd.service` now carries `LimitRTPRIO=95` and `LimitNICE=-11`: the direct call succeeds, RTKit is never asked, the line is gone, and the soloist child's audio thread runs at the priority PipeWire wanted for it (the same thing RTKit would have granted). Root processes (vibbd's own pw-dump) never showed it. Pinned in `spotify_engine_toggle` (rendered unit). | field |
| AM-87 | **Sweep cadence and cost (owner, 2026-09-06).** (1) `WARM_VERIFY_S` 24 h → **5 h** (env `VIBB_WARM_VERIFY_S`): every 6 h sweep re-checks the lists for added/removed rows. (2) **One ownership per sweep**: the sweeper collects every due Spotify entry while it walks the library and POSTs them all before waiting (`_warm_entries`), the sidecar runs the queue under one ownership — one restart pair for all the lists, not one per list; results per uri come back in `health.warm_done` (reset when a pass thread starts) and the precache state is stamped per uri. (3) **A verify does not walk a list the start window shows whole**: with no targets, the walk to the last known row happens only when the order was never proven complete or the window does not reach that row (the Zero: 10 upcoming at a start — but 11 upcoming mid-list at 08:11, so the window is not a constant; the rule is window-agnostic). A skip over a warm row costs ~0.35 s (no dwell); a 25-row list verifies in ~9 s + the restart pair. Soloist cannot jump (play takes a uri only, PLAN-soloistd), so "skip every 80th" does not exist. (4) **Rows removed at the tail** are invisible to the start-window fingerprint: when the queue ends before the remembered order does, `_trim_after` cuts the order there and drops those rows from `warmed` (log `N trailing rows gone`). Pinned: gate 5 (two lists queued first, one poll loop, stamped per uri), W11 (a row appended behind the window is found by the verify, only that row fetched), W12 (the trim), W13 (two lists back to back = one restart pair). | owner + tests |
| AM-88 | **After a pass the PWA showed the pass's LAST track (owner, 2026-09-06 07:5x).** AM-64 froze `/status` while the pass owned the child and lifted the freeze at the restore — but the restored Soloist process *remembers its own last playback state*, i.e. the last track the pass played, so the live mirror said that. The fake had been made to start idle per child (2026-09-06 early), which hid it. Now: the pre-pass snapshot **outlives the restore** and stands until the box acts — any `/player/*` command, or a `playback_state` with `status: playing` while no pass owns the child (a phone transfer) — while `listing` and the Handler's warming test use `_warm_owned` instead of the snapshot. `is_active` is NOT a trigger (every fresh child re-announces it; that false trigger failed W1 once). The fake keeps playback across children (playing → paused at the restart) like the box. Pinned: W14 (kid plays, pauses; pass; `/status` = the kid's track, stopped; the listing live; a play makes it live), W1 (stopped after the pass). | field + tests |
| AM-89 | **Bench answer (Zero, 2026-09-06 ~09:00, `soloist_probe.py --queue-test`, Edith row 3 'Ferrari'): a track play + add_to_queue is a real substitute for the resume walk.** (a) `play <track uri>` → `track_changed` in **0.32 s**, status buffering; Soloist's context becomes the track uri itself. (b) The queue right after is empty (no radio yet). (c) `seek 45000` landed (45 019 ms) in 0.65 s. (d) **5 × `add_to_queue` in 0.28 s total** (~0.05 s each), `queue_changed` pushed for every one; the queue then reads the five as `[queue]` followed by the anchor track as `[context]`. (e) `skip_prev` from the first queued item goes **back to the anchor track** (position 0); rows BEFORE the anchor are not reachable by prev (previous stays empty). (f) When the queue drains Soloist returns to the anchor and **pauses** (end of the single-track context); one more skip_next starts autoplay radio. Consequences for a design: instant start on the right song and second, no lock held for N × 0.7 s, no passed tracks on the card; the rows after the anchor must all be queued (≤ 80 rows ≈ 4 s, after audio has started) or the kid hears a pause mid-list; the end of the list shows as 'anchor, paused' and must be presented as stopped; prev at the anchor restarts it (going further back means a new anchor play + requeue); shuffle must be ours (shuffle_context would shuffle a one-track context); origin/listing must key on OUR context (the playlist), not Soloist's; a list whose remembered order is not complete, or a target not in it, falls back to the context play + walk. The warm pass keeps the context play (it needs the context to discover rows). Owner to decide: build it ("hybrid start") or the async walk with a pending card. | probe |
| AM-90 | **Bench (Zero, 2026-09-06, `--burst-test`, 6+6 skips on Edith): a skip costs 0.15 s awaited AND 0.16 s in a burst** (6 sent in 2 ms, 6 `track_changed` at 0.15/0.33/0.50/0.65/0.81/0.95 s, every row in the history in order, landed on the expected row). Soloist serializes skips at its own pace; bursting gains nothing, and the walk over 21 rows is ~3.3 s, not 15–18 s. **The 18 s at 08:11:23 was not the walk**: the same context was already playing at row 0, so `play <context>` produced NO `track_changed` and `play()` waited its full 15 s for one before the snapshot (logged 08:11:39) and the 3 s walk; the player's retry then queued on the lock and, once through, sent `play <context>` again — which restarted the context from row 0 and walked again ('now playing: Golden', row 9, was that second walk's transient). Two small fixes, BUILT the same morning (owner's go), no rewrite: (1) `play()` with the context already active does not re-send `play <uri>` (a restart) and does not wait for a `track_changed` that cannot come — it walks from the current row to the target (forward with skip_next, or a short way back with skip_prev), and a retry that finds the target already current is a no-op; (2) the pending card (AM-88's sibling): while `pending_uri` is set, `/status` names the target from the metadata store, so the card never shows a passed row. With those, picking any row in a 22-row list is ≤ 3.5 s with the right art from the first second; an 80-row list ≤ 12 s. The hybrid start (AM-89) remains the only way to make it instant. Built shape: `_walk_to(uri, target)` — forward with skip_next; ≤ `WALK_BACK_MAX` (10) rows back = `seek 0` + skip_prev; farther back = restart at row 0 + forward; per-skip wait `WALK_STEP_WAIT_S` 3 s; a same-context `play` without a target still restarts (that is what a re-tap without a bookmark means) but waits only 3 s for the track_changed. `status()` names the pending target from the metadata store. Pinned: sidecar 11 (no `play <uri>` on a same-context walk, 3 skips in < 6 s with a 0.4 s fake skip, the card = target while walking, seek 0 + 2 × skip_prev for two rows back, a retry moves nothing, 3 rows back over a WALK_BACK_MAX of 2 restarts and walks 1 forward). | probe + log |
| AM-91 | **Boot log review (owner, 2026-09-06 10:12 boot).** BT connect itself is 1 s from the kick. What is around it: (1) NM starts 19 s late — netplan's hook regenerates three times during NM's own startup, each with a 3–4 s `daemon-reload`; wifi settles at boot+35 s and btwatchd's boot-window hold (WIFI_GATE / wifi_settled, the 2026-07-18 deauth incident) follows it. NM's plugins are plain `keyfile`; the netplan coupling comes from `/run/NetworkManager/conf.d/netplan.conf`, no config switch — PARKED (removing netplan is a platform change). The hand-written `50-vibb-wifi.yaml` is GONE: NM migrated it into `90-NM-<uuid>.yaml`, rewritten at every boot — the 0-byte failure mode stands; owner leaning to a vibb-owned wifi copy + boot self-heal (design pending). Owner rejected 'wifi waits for BT' (often no BT at all, Sonos). (2) **Both PipeWire daemons ran at normal priority** (`RTKit does not give us MaxRealtimePriority`): `LimitRTPRIO=95` + `LimitNICE=-11` on `pipewire.service` and `wireplumber.service` — the AM-4 escalation, taken. (3) `mpris-proxy.service` (Debian's session bridge) started in the owner's ssh session and registered a second AVRCP player next to vibb-mpris: masked globally with the other session units. (4) The boot self-test read FAIL-SAFETY (`probe-missing`, `pinned-not-linked`, `followed-default`): the pw-cat probes need > 1 s to appear under the boot storm. On this branch the verdict feeds only `/status.audio_policy` and a log line (AM-58's one-cap change left `cap_everywhere()` with no caller) — no volume effect; the owner questions the test's value; decision pending (fix the 1 s waits and run it off the boot storm, or drop it). Pinned: audio_stack_toggle (limits in both units, mpris-proxy in the global masks). | log + owner |
| AM-92 | **The policy self-test runs on request only (owner, 2026-09-07: "nr 2").** Gone: the boot run, the once-a-minute cookie watch (re-run on a PipeWire restart), and the run after a bt.py recovery (AM-8). Kept: `policy_selftest()` itself, `POST /audio/selftest` (202, off the request thread, single-flight) and `/status.audio_policy` (`pending` until someone runs it). Why: under the boot storm the 1 s probe waits read FAIL-SAFETY falsely, the verdict feeds nothing but that status field (AM-58 left `cap_everywhere()` without a caller), it cost ~6 s of CPU while vibb-ui came up, and after a recovery it competed with the reconnect + resume. It stays a guard to run by hand after a WirePlumber/PipeWire upgrade: `cd ~/vibb/pi && sudo python3 -c 'from vibb import audio; print(audio.policy_selftest())'`. A PWA button is a later ask. Pinned: audio_policy_daemon 2 (no run after a recovery), 4 (no watcher thread). | owner |
| AM-93 | **btwatchd's boot hold protects wifi, not BT — so it holds only while wlan0 is actually being set up (owner, 2026-09-07).** The two radio incidents are different things: the BT firmware crashes (hardware error 0x00) came from A2DP streaming under wifi load (scan/unblock mid-stream, the Peripheral-role Skoda case) and are handled by the A2DP quiesce before an NM scan and by `recover()`; the 2026-07-18 boot incident was blind BT pages in a 5 s loop landing in wifi's association/DHCP window and deauthing WIFI (reason=6) — wifi was the victim, BT was fine, and the page loop is already capped by BOOT_FAIL_LIMIT. The old rule ('hold inside the 45 s gate until wifi has a route') made BT wait for NetworkManager, which on Trixie starts ~20 s late (AM-91's netplan rounds): headset at boot+36 s. New rule: `radio.wifi_assoc_in_flight()` — wlan0 up/dormant/unknown WITHOUT a default route = the fragile window, hold; wlan0 down (nobody has touched the radio) or routed = page now. Kicks still bypass; the offline cabin boot (wlan0 scanning forever) still waits ≤ 45 s. Expected: headset at ~boot+18 s (btwatchd up) instead of +36 s. Residual: a single 1–3 s page overlapping NM's first association attempt → NM retries by itself, btwatchd (now connected) does not page again. Field check owed: the next boot's timestamps for `btwatchd: connecting` vs `wpa_supplicant: Trying to associate`. Pinned: radio_markers 10, bt_radio_yield 1b. | owner + tests |
| AM-94 | **Soloist feature requests — the go-librespot parity register (owner asked 2026-09-07).** Channels per the Soloist page: client issues → `github.com/spotify/soloist/issues`; questions → the Spotify Developer Community thread. Ranked by what each would remove on the box. (1) **`play` with a start offset** (`skip_to` uid/uri/index + `position_ms`, or a `jump_to` command): today a resume or a song pick is a skip walk at 0.15 s/row under the shroud (AM-90) and 'instant' needs the hybrid track-play + queue (AM-89) with its prev/shuffle/listing costs. (2) **The whole context tracklist on demand** (`get_context` or `get_queue` without the 10-row start window and the 10-deep `previous` cap): today lists are remembered across sessions and completed by the warm pass's walk (AM-60/85). (3) **A playlist revision/snapshot id in the context entity**: today a list change is detected only by playing it (fingerprint of the start window, tail trim on the walk, AM-85/87). (4) **A prefetch/cache command** (`prefetch {uri}` for a track or a context, plus a `get_cache` query of what is whole on disk): today warming is a silent play on a null sink with per-track size dwell (§4d) and cache knowledge is inferred from file growth (AM-71/81/83). (5) **Runtime output switch** (`set_output {node}`): today `-d` is a start argument, so every output switch and every warm pass restarts the child (AM-62/64/88 and the restore grace of AM-82). (6) **`set_autoplay {enabled}`**: today the walk stops at the autoplay boundary and a drained queue lands on the anchor (AM-41/89). (7) **A bitrate/quality setting**: today quality follows the account's download setting (PLAN-soloistd) — a hotspot-friendly low rate is not selectable. (8) **`auth_state.username`** and a documented bad-key line: today synthesized / the widest net (AM-47/48). (9) **Offline playback from the cache** documented (keys/licences): today unknown — the wifi-off test is owed. Nice-to-have: a `pending`/`loading` status while a command is in flight, and `queue_changed` on context load without a query. Not needed: bursts of skips (AM-90), a second WS client (already accepted), verbose logging (exists). | owner |
| AM-95 | **Migration QA for the son's production box (main: bluealsa + go-librespot + PiSugar, months of state) → `pipewire --soloist` (owner asked 2026-09-07; two review agents + verification).** Verdict: NOT yet — six code fixes and one rehearsal first, then cut over on the charger with the headset off. **Blockers (verified in code):** (1) **Rollback leaves `/etc/asound.conf` in PipeWire format** — `bt.py` `_route_alsa()` returns early when the MAC is already in the file, and the PipeWire text carries `# bt speaker <MAC>`; install's placeholder guards grep for `vibb_bt`/`pcm.vibb_local`, present in both formats → both pcms point at a masked server, silent box on both outputs. Fix: the bluealsa branch of `route()` rewrites unconditionally. (2) **A live flip quiesces nothing** — `mask --now bluealsa` runs in step 4, the daemon/btwatchd restart in step 6: a playing mpv hits the advance storm and rewrites bookmarks, go-librespot's ALSA handle dies, the OLD btwatchd may open the HAT directly against WirePlumber. Fix: install stops vibb-daemon + vibb-bt-reconnect before the flip (or the owner does, headset off). (3) **`local_fallback_cap` (main default 35, HAT-only) is gone**: dead-headphones fallback onto the HAT now lands at `volume_cap` (default 100) — the loudest event the box can produce, in the dark. Owner decision AM-58 was taken on a fresh box; on the old box the 35 was doing work. **Owner 2026-09-07: the HAT cap is removed on purpose and stays removed for the production box too — not a blocker, `volume_cap` is the one ceiling.** (4) **Sonos hand-off and the song picker are empty for every Spotify card never played under soloist**: `listing()` serves the remembered store, empty after install → `nothing-to-play`; existing entries carry an explicit `cache: 0` (the new default 1 applies only to absent keys) so no pass ever remembers them. Fix: at cutover flip Spotify entries to `cache: 1` and let the first sweep run on the charger, or a live fallback in `listing()`. **Must-fix-before:** (5) `/etc/vibb/audio-stack` is written in `audio_stack_resolve` BEFORE apt/apply — an aborted flip leaves a lying file (readers: `audio.stack()`, route, extra.sh) and, on the verification-failure path, Debian's user-session PipeWire unmasked; the engine file is written last, asymmetric. Fix: write after a successful apply. (6) **The bookmark rejection rule (AM-75) fires on a PARTIAL remembered list**: after the first play the store holds one ~21-row window; a bookmark at row 40 reads 'no longer in the list' → clean start from row 0. Fix: apply only when the order is `complete` (expose it from `listing()`). (7) The go-librespot-era `spotify-precache.json` says `queued` for albums/shows → never warmed under soloist; delete it at cutover (one full pass follows). (8) The first sweep after cutover runs every due list (empty ledger): 20 min/list budget, idle held ≤ 25 min, wifi PS off, no battery guard (same rule as the podcast sweep, AM-77) — cut over on the charger. (9) Two 20 GB caches on one card: go-librespot's `/var/lib/vibb/spotify-cache` is neither pruned nor reported under soloist; no free-space guard anywhere. Fix: remove it at cutover (or prune under `--soloist`), consider `spotify_cache_gb`. (10) The first Soloist build fetch is silently SKIPPED while the headset is connected (`_box_busy` includes `bt_connected`; no `--force` on the unit) and the sidecar then reads `offline`, not 'no binary'. Fix: the install path fetches with force when no binary exists. (11) Backup misses `/etc/vibb/soloist.env` and the sidecar store → a restore lands in needs-key. Fix: add to `_secret_files()`. (12) No OS/glibc check: WirePlumber 0.5 config + Soloist glibc ≥ 2.38 = Trixie only; the production box is Trixie per the rig memory — confirm with `os-release`. **Worth knowing:** offline rollback needs apt-free prerequisites (swig/liblgpio-dev, go-librespot version file, venv imports) — pre-install them while online; a headset connected through the flip recovers via the nudge (~15 s silent); go-librespot is disabled not masked (two Connect devices between steps 5 and 6); step 7 polls go-librespot's port for 20 s under soloist; `--librespot` on PipeWire (s6) is unverified — roll back both toggles together; `sonos_map_trusted=False` on a stale listing also disables the same-card shortcut and shows the speaker's DIDL title. **Main's path is not untouched by the branch** (the owner's rule): NEW-2 pause-confirm + try-restart in player.py, the BT gate shadow compare, AM-93's boot hold, bluealsa-aplay/mpris-proxy masks, `_go_volume_cap` after a live reopen, the hotspot PSK, swig in PKGS, the Speaker-limit menu removed — all intended, listed here so they are not surprises. **The plan's own gate (QA §4)** is unmet: no 7-day baseline, rollback drill never run (it would fail on (1)), soak 2 days on the daughter's box, B10 not run, the wifi self-heal (AM-91) not built. Recommended order: fix 1–2, 5–7, 10–11 → rehearse the rollback on the daughter's box offline → pre-flight the production box → cut over on the charger, headset off, first sweep to completion → kid tests (Sonos hand-off of an unplayed card, deep-bookmark resume, dead-headphones fallback level). | review |
| AM-96 | **AM-95's fix set, BUILT (owner's go, 2026-09-07).** (1) `bt._route_alsa` is idempotent per FORMAT (`type pipewire` / `type bluealsa` marker beside the MAC): a rollback rewrites the file — `asound_rollback_rewrite`. (2) `install.sh` stops vibb-daemon + vibb-bt-reconnect before `audio_stack_apply` when the recorded stack differs from the one asked for (they come back at step 6) — `install_unit_order`. (3) `/etc/vibb/audio-stack` is written by `_as_record_stack` at the END of a successful apply (both branches); `audio_stack_resolve` no longer writes, `audio_stack_peek` honours the in-process resolution, `audio_stack_recorded` reads the file only — `audio_stack_toggle` 13. (4) `listing()` exposes `complete`; `accept_spot_bookmark` rejects only against a complete list — `spot_bookmark_complete_list`. (5) `_se_migrate_from_golibrespot` runs once when the recorded engine is not soloist: drops `spotify-precache.json`, removes `/var/lib/vibb/spotify-cache` (size logged), flips Spotify entries `cache: 0 → 1` in library.json (others untouched) so the first sweep warms and remembers every list. (6) With no `/usr/local/bin/soloist` the soloist apply runs the updater with `--force` once (`VIBB_SOLOIST_UPDATER` overrides it in tests) — `spotify_engine_toggle` 6. (7) Backup: `soloist.env` and Soloist's own data-dir files are SECRET (ws.* excluded), the sidecar store under `/var/lib/vibb-soloist/vibb` is PROGRESS — `backup_soloist_files`. Not built (owner's calls): the HAT cap stays removed (AM-58); the wifi self-heal (AM-91) still awaits the storage yes. Next: the rollback drill on the daughter's box, offline (`sudo ./pi/install.sh --bluealsa --librespot`, then `grep -c 'type bluealsa' /etc/asound.conf` = 1, `bluealsa-aplay -L` lists the headset, back with `--pipewire --soloist`). | built |
| AM-97 | **The carousel's 'new' dot for Spotify lists (owner, 2026-09-08).** The badge state (`_mark_new_seen` / `is_new` / `acknowledge_new`, `library.py`) was fed only by the podcast and Storytel sync branches — a new song or episode on Spotify was downloaded by the verify walk (AM-85/87) but never badged, under either engine. Now: the pass records what the box knew of the list BEFORE it ran (`known_before`, `was_complete`); on `done` it reports `warm_new[uri] = {newest, added}` in health — beyond a COMPLETE order the rows found are `added` and `newest` is the last of them; a first or continued discovery seeds `newest` with the last row and `added = []`; a removal leaves `newest` None. The sweeper passes the entry's target through the batch and calls `_mark_new_seen(target, newest)` on done: first sight is acknowledged (nothing lights up at migration), an appended row badges, playing clears (the existing `acknowledge_new` on play). Not a badge: a row removed. Known edge: a list that was reseeded at a fresh start (window longer than the known order) reads as discovery, so its newly appended row seeds instead of badging once. Pinned: W11 (seed after the first pass, `added: [t6]` after the verify), sweep_warm_gate 6 (seed silent, appended row badges, play clears, removal silent). | owner + tests |
| AM-98 | **What playback interrupts in a sweep round gets ONE more try once the box is quiet (owner, 2026-09-09).** Before: a podcast/Storytel sync cut by playback raised `SweepYield` ('retried next sweep'), and a warm batch aborted for busy left every list 'due' — both waited for the next sweep, up to 6 h, even when the kid pressed pause two minutes later (the busy gate itself re-checks every 30 s, so OTHER entries continued; only the interrupted ones were lost). Now the round collects `(argv, mod, entry, badge)` from every `SweepYield` branch and the lists `_warm_entries(..., aborted=)` reports, and after the batch `_retry_interrupted` waits for `SYNC_RETRY_QUIET_S` (60 s) of continuous quiet within `SYNC_RETRY_MAX_S` (30 min), then runs each once (badge noted as in the loop) and one more `_warm_entries` for the lists; a second interruption goes to the next sweep; still busy past the bound → next sweep. Env: `VIBB_SYNC_RETRY_QUIET/MAX/POLL`. Pinned: sweep_retry_after_yield 1–4, sweep_warm_gate 2 (`aborted` reported). | owner + tests |
| AM-99 | **The precache stamp meant 'queued', not 'done', under go-librespot (another agent's finding, verified 2026-09-20).** On the fork path the sweep called `_precache_done(uri)` the moment `POST /cache/download` returned — the fork downloads in the background — and `_precache_due` then never asked again for album/track/episode/show (`prev is None` = once EVER) and for a playlist only on a snapshot change: a download cut by a restart or a power cut stayed half-cached, silently, until the kid skipped past the cut. Identical on `main`. Under Soloist the stamp is honest (only on the sidecar's verified `done`, AM-70), so the gap closes with the migration; it remains on `main` until then and on the `--librespot` rollback path. Fix (engine-agnostic, cheap on both): stamps carry a time (`{"v", "at"}`; a legacy bare `"queued"`/snapshot value reads as unknown age = due); immutable kinds are re-asked once the stamp is older than `PRECACHE_RECHECK_S` (24 h, env `VIBB_PRECACHE_RECHECK`); an unchanged playlist likewise; **shows are always due** (new episodes arrive; they were wrongly in the immutable set on both engines — under Soloist a show never got a verify walk). Cost: one `/cache/download` per entry per day — the fork skips cached tracks, soloistd answers from its ledger. Cherry-pick candidate for `main` (owner's call). Pinned: spot_precache_gate 8–10. | verified + tests |
| AM-100 | **go-librespot v0.2.2 → v0.2.4 (2026-09-21), reviewed for parity by architect + QA.** v0.2.3 is the fork's upstream realignment (37 commits): the player loop is rebuilt around a loader lane (loads, prefetch, context resolves, connect-state pushes all OFF the loop, bounded, coalesced — expect fewer 429s). Three surfaces vibb consumed moved; the fix keeps the box behaving as on v0.2.2. (1) **The metadata cache is opt-in** (`metadata.enabled`, default false): `next_track` and `GET /context/tracks` (the hold-Y picker) 404 without it — `config.yml` template + append-only migration now write `metadata: {enabled: true, context_sweep: true}`; `context_sweep` is the v0.1.0 whole-list sweep at context start (off, the picker opens on `cached=0` and polls, and the first skip's cover lags ~1 s). `max_tracks` (800) not pinned — the fork's default is the knob, like `skip_debounce_ms` (now 600 ms). (2) **`pending_track_uri` is gone**: every load — the debounce hold, a cold fetch, a context resolve, a PHONE skip no BUSY marker covers — reads `track:null, buffering:true, stopped:false`. New `spotify.loading(st)` = not stopped ∧ (buffering ∨ pending_track ∨ pending_track_uri) feeds routing rule 3 (`daemon.py` ~2655/2683: a loading session is LIVE, never empty-replay — the 2026-07-23 22:16 restart) and the card hold (~2915). Safe to trust only because **v0.2.4 reports a FAILED load as `stopped`** (`loader.go: loadFailed`) instead of buffering forever — so playpause trusts it too (v0.2.2 could not: a dead session read buffering). v0.2.4 also returns **`pending_track`** (the load's target with metadata, `uri` inside) — the mid-burst card names the target again exactly as on v0.1.0; `pending_track_uri` is derived from it. (3) **`POST /player/play` answers once the context is RESOLVED**; the load, the bookmark seek and the resume land behind the reply (v0.2.2 blocked until all had). `player.py` now ends every attempt in `_play_landed`: a track with `buffering` off (the bookmark's uri when resuming; on a same-uri replay a fresh position or a loading read seen in between), `stopped` twice = failed attempt → retry (a re-POST drops the superseded load cleanly on the fork side, so the old double-CDN-fetch worry is gone), budget `PLAY_LAND_S` 8 s / `PLAY_LAND_TIMEOUT_S` 6 s after a client timeout (the old 3 × 2 s), 409 = a newer command owns playback → left alone. Unchanged and verified: `/player/output` live reopen, `skip_to_uri`, `/cache/download` (now refuses only with the audio cache OFF; cap 800), `/cache/snapshot`, all 15 config keys, `play_origin` null-safety at all three readers, the prev rewind rule (`!loadInFlight` ≡ the old `!settlePending`). Removed with no vibb caller: `/connect/devices`, `/connect/transfer`, episode `release_date` (now empty). Pinned: spot_status_pending_hold 1c–1e, spotify_controls 2b-vi, spot_play_retry 5–8 (rewritten for the landing contract). Field plan (Zero first): picker 200 with `ready`; tap → `now playing` ≤ 3 s; bookmark after a power cut → ~0:58 not 0:00; 8× next mash → `holding load for 600ms`, ≤ 2 `loading track`, never `session is empty — replaying`; playpause mid-burst → no restart; wifi off + cold card → retry/exit 1, not "playing"; phone takeover; BT swap → reopen; 24 h 429 count vs baseline. Owner's call: the GitHub release notes link `v0.2.4...v0.2.4`. | built + tests |
| AM-101 | **A cache sweep holds the idle auto-off (owner 2026-09-21: "also on battery, above 20 %, whatever is sweeping").** Before: `idle.py` held only for the soloist pass (`/status.warming`, 25 min cap); a Storytel/podcast batch or a go-librespot pre-cache was invisible, so `vibb-idle` powered the box off mid-book and the sweep dribbled in over the next sessions (the stamp is written only at a round's END, so every boot restarted it — correct, just slow). Now `library.sweeping()` = this round in progress (`_SWEEP` flag raised before the first sync, dropped after `_stamp_sweep()` — covers the storytel/mpv children, the soloist warm batch and the AM-98 retry) **or** go-librespot's background download, which the daemon cannot see after `POST /cache/download` returned: probed off the fork's cache layout `<dir>/audio/<2 hex>/` — a shard dir written within `GO_CACHE_QUIET_S` (120 s; ~256 stats, cached 30 s, never walks files; off under soloist; `VIBB_GO_CACHE_DIR` overrides the path). The daemon publishes `/status.sweeping` (= `sweeping()` ∨ `warming`, `warming` kept for the backup). `idle.sweep_hold()` replaces `warming_hold()`: holds while `sweeping` (falls back to `warming` on an older daemon) **and** `battery_allows_hold()` — plugged, or PiSugar `battery` ≥ `SWEEP_HOLD_MIN_PCT` (20, env `VIBB_SWEEP_HOLD_MIN_PCT`); no PiSugar / server down = mains = hold — with a hard release at `SWEEP_HOLD_MAX_S` (2 h, env `VIBB_SWEEP_HOLD_MAX_S`; was `VIBB_WARM_HOLD_MAX_S` 25 min). Below the floor on battery the box powers off exactly as before and the incremental sync resumes next boot. Pinned: idle_shutdown 10–11, sweep_hold 1–4. Field: add three Storytel books, leave the box alone with `idle_shutdown_min` short → journal shows no `vibb-idle: idle Nmin, powering off` until `cache sweep` logs its last book; then off. | built + tests |
| AM-102 | **Sonos + Spotify playlist under soloist: card lagged, art fetched from the speaker, fast skip = a full re-transfer per press (owner, the daughter's box 2026-09-22; architect + QA review).** The daemon's Sonos code is byte-identical to `main`; the one divergence is `_sonos_start_spotify`'s trust rule `… and not listing.get("stale")`, and soloistd's `listing()` marks every context the child is not playing `stale` — a Sonos hand-off never plays locally, so the remembered order (complete, with name/artists/cover/duration from the warm pass) was served stale → `sonos_map_trusted=False` forever. Downstream: (1) the card took the "demoted" DIDL branch (title/artist per Sonos poll — 15 s cruise, 5 s only in the last 45 s of a track — and `http://<spk>:1400/getaa?…` art fetched per track, empty `TrackMetaData` for a beat after each transition); (2) `_sonos_play_entry` untrusted → `_sonos_start_spotify(episode=…)` per press: pause, listing (settle ≤ 10 s), clear_queue + add_share_link + play_from_queue — seconds of silence, and the new listing is stale again; (3) the optimistic press index was ignored by the card. The pre-cache HAD made everything local; it was not used. Fix (parity with main, minimal): **(a)** `soloistd.listing_stale(rec, ledger_entry)` — a remembered order is fresh when the pass proved it `complete` and `verified_at` is within `LISTING_TRUST_S` (24 h, env `VIBB_LISTING_TRUST_S`; the sweep re-verifies every 6 h, a day covers a missed one; QA wanted `WARM_VERIFY_S` 5 h but that flips between sweeps); a start window, a never-walked list or an old ledger stays stale. The daemon's trust rule is unchanged in form → `/queue_play` jumps as on main; a genuinely stale list keeps the re-transfer path (test 5). **(b)** `status()`: the card paints from OUR row whenever the index is CONFIRMED — trusted, or `row.id == snap.track_spotify_uri` (the poller's uri follow), or the row is `sonos_pending` (the press, during the 8 s settle in which the speaker still reports the old track — QA R3) — independent of trust; DIDL only when nothing confirms, incl. a track beyond the known rows (a prefix listing — QA R8). **(c)** `spotify.next_artwork` in the Sonos branch → ui.py prewarms the next row's cover (main lacks even this; first pass through a list paints skips instantly). **(d)** the poller applies the speaker's `queue_len` drift check to any trusted session (adopt-at-boot never had it). Not changed: the 15 s cruise cadence bounds the card on BOTH boxes when the speaker advances a track itself — an optimistic advance on `rel_s > dur_s` is a separate item. Pinned: sonos_spotify_queue 8–12, soloist_listing_stale 1–5, soloist_warm W8 (now fresh). Field: after hand-off no `queue drift` line; `/status.artwork` = `https://i.scdn.co/…`; every press logs `sonos: playing [k/N]` with no `/play` on the sidecar; card flips within a second of a press. | built + tests |
| AM-103 | **The cache sweep: breathe only after a download, log the outcome, and yield only to audio that NEEDS the radio (owner 2026-10-20, from the Zero's journal).** (1) An all-quiet sweep took 3.5 min for ~30 entries at 5–7 s each: a Python child (nice-19, core 1) ~1–1.5 s, ONE request (psapi `_new_episodes` stops at the first known id; RSS GET; Storytel's shelf is a 5-min shared cache → zero), then an unconditional `SYNC_STAGGER_S` = 4 s — ~60 % of the time was sleeping. `_sync_one` now returns whether the child did WORK (its own output: `cached …`/`failed …` from content.py, `downloading …` from storytel.py, cached episode images; stdout joins stderr in the temp file), `_breathe(worked)` pauses only then, and `_log_outcome` writes one journal line per entry — `cache sweep: X — nothing new (1.3s)` / `— downloaded (44s)` — the child's own "nothing new" went to stderr and surfaced only on failure. Retries (AM-98) still breathe. (2) `_audible_now` gated the sweep: every kind of sound paused it and KILLED an in-flight download (`SweepYield`, `.part` resumed later). New `_sweep_busy_now()` = `_streaming_now()` True/None (Spotify, mpv on a remote url, a start/skip in flight via the BUSY marker, or an api too blocked to tell) **or** audible with the output on a BT speaker (A2DP under wifi load — the BT firmware-crash class, `vibb-bt-crash`). A synced podcast or Storytel book on the HAT, and a Sonos session (the speaker streams, the box only polls SOAP), no longer pause it — the soloist warm pass had the narrower `not(audible and streaming)` rule all along; this aligns the sync sweep with it, on both engines (`--librespot` fire-and-forget POST, `--soloist` sidecar pass + `_warm_entry` abort all go through `_busy()`). Owner dropped the Sonos-on-hotspot exception as fictional. Spotify from cache cannot be told from a stream on go-librespot → stays "streaming". Pinned: sweep_busy_gate 1–9, sweep_stagger 1–4, warm_status pin updated. Field: on the next sweep the journal shows `— nothing new (…s)` per entry and the whole round in ~1.5 min; a Storytel book playing from the cache on the HAT no longer yields a running download. | built + tests |
| AM-104 | **The Sonos picker lists only the rooms the last discovery round found (owner 2026-11-21: a box carried between houses showed every room it had ever seen).** The sidecar's cache in `sonos.json` merges and never deletes — by design, uid → ip is what makes the next visit's topology call instant — but `players_payload` served the whole cache, so home's rooms rode along to the cabin and back. Now every round that closes (`refresh_topology` succeeding; `rescan` with SSDP hits, or with none when no cached ip answers either) stamps `present_at`, each zone it saw gets `seen_at` ≥ it, and the payload lists only those; groups lose absent members. `rescan` follows its SSDP hits with ONE topology call through a found speaker, so a multicast drop never hides a room that is here; found nothing → the cached ips are asked directly before the round closes empty. `refresh_topology` asks the most-recently-seen ip first after a 1 s TCP knock on :1400 (`_reachable`) — a dead LAN address cost an ARP timeout per absent speaker. New `known` in the payload (the cache has rooms at all) keeps the hold-X menu in a house where none were found — the toggle must not fire under a hand expecting the speaker menu — and the submenu hints `No speakers found here`; `stale` (nobody answered the probe, a round is running) still ghosts the last round's rows. A cache no round has closed yet lists everything (first run after the upgrade; the hold's own call stamps it). Pinned: sonos_hold_scan 5–7, sonos_groups 2b + 3b, ui_output_hold_scan 4. Field: hold X at the other house → only that house's rooms (first hold may need Look again once); back home → home's rooms only. | built + tests |
| AM-105 | **`/status` raised IndexError for the whole Sonos hand-off of a url-kind play (Zero journal 2026-11-21 20:55).** `_sonos_play_url` wrote the new queue (19 episodes) under the lock but left `sonos_idx` at the PREVIOUS list's index (a long playlist); `_sonos_play_entry` sets the index only after the sidecar's /play returns, which takes seconds over SOAP — every screen poll in that window hit `self.sonos_queue[self.sonos_idx]` out of range and the UI's play timed out. Fix: queue and index are written in one statement before the hand-off, and `status()` bounds-checks the index (`0 <= idx < len`) instead of only testing presence — the poller rebuilds the queue under a live index too, and status() reads without the lock. Pinned: sonos_renderer 2 (index at hand-off) + 3c. | built + tests |
| AM-106 | **An NRK series on Sonos keeps its place, advances, and survives a daemon restart (owner 2026-11-30, from the music app's deviation list).** Three gates let only the `url` kind through: `_sonos_bookmark_now`, the poller's bookmark/ends-near tick, and the episode-end advance — an NRK series rides `nrk_program`, so a series played in another room came back to the box at the top of the episode and stopped at its end. The restart adopt set `url` for every non-Spotify target and matched the speaker's uri against episode urls; the NRK service uri (`x-sonos-http:series:<s>:1:<program>.unknown`) never matched, so the index was None and bookmarks stopped for the session; it also filtered the queue differently from `_sonos_play_url`. Now all three gates take `nrk_program`, the adopt sets it and finds the index from the program id, with the play's filter. Pinned: sonos_nrk_bookmark 1–3. Field: play an NRK series on Sonos, switch back mid-episode → the box resumes there; let an episode end → the next plays. | built + tests |
| AM-107 | **The sidecar polls fast after a verb in every state, and while the speaker is TRANSITIONING (owner 2026-11-30, from the music app's deviation list, its qa-26a-step1-code M1).** `_cadence` honoured the 30 s settle window (`_fast_at`, set by every verb, play and adopt) only for PLAYING: a resume whose first read was still PAUSED slept `POLL_PAUSED_S` (15 s), and a buffering start after an episode end read as STOPPED slept `POLL_STOPPED_S` (60 s) — both far past the daemon's 8 s optimistic hold, so the card flipped back and sat wrong. `_classify` maps TRANSITIONING to the last real state for the daemon; it now also records the raw state, and `_cadence` returns `POLL_S` while transitioning or inside the window, whatever the state. An unreachable speaker keeps its backoff (each failed SOAP holds the session lock). Pinned: sonos_migrate_probe 6. Field: pause and resume from the box on Sonos → the card follows within ~5 s, not 15. | built + tests |
| AM-108 | **The Sonos sidecar listens to the speaker's own event socket; an event wakes the poll at once (owner 2026-11-30, from the music app's design 53).** The poll cruises at 15 s mid-track (RF audit), so a pause, skip or takeover from the Sonos app reached the card up to 15 s late. The speaker pushes `playbackStatus` on every change 0.0–0.4 s after it (measured on the owner's speakers 2026-10-21): `wss://<ip>:1443/websocket/api`, `X-Sonos-Api-Key` = the RFC 4122 example UUID (public), subprotocol `v1.api.smartspeaker.audio`; `[{},{}]` names the household, `groups:1 getGroups` our group (the one whose `coordinatorId` is our uid), `playback:1 subscribe`. New `EventSocket` thread in sonosd, stdlib client `vibb/wsock.py` (TLS, extra headers, a mid-frame timeout never loses a frame). **Events only**: an event sets the poll's wake and opens the verb settle window (so AM-107's 5 s cadence follows an outside change), at most once a second with the last change of a burst always read at the window's end; UPnP stays the only truth, ours-check and bookmark — so the event's content is never trusted and its TLS is not verified (a forged event costs one extra poll). Not a coordinator (grouped into another room), a refused subscribe, no port 1443 (S1, old firmware), `groupCoordinatorChanged`, 120 s of silence after a status ask → closed, polling as before; reconnect 1/2/5/15/60/300 s; open only while armed, play/adopt kick it, a new uid reconnects. `VIBB_SONOS_EVENTS=0` turns it off. Not ported: the app's liveness ledger and event-as-measurement (design 53 §2.3) — a wake needs neither. Pinned: sonos_events 1–7. Field: journal `sonosd: events: subscribed to RINCON_…'s playback` after a hand-off; pause from the Sonos app → the box's card follows within ~1–2 s. | built + tests |
| AM-109 | **After a warm pass only a PLAY lifts the frozen /status; a bare resume or skip is refused (field 2026-11-29 18:13, owner: the wrong song over BT).** AM-88 keeps a snapshot of the kid's pre-pass state (`stopped: true`) because the restored child remembers the PASS's last track. The daemon reads stopped and replays the context, which is right — but any `/player/*` command lifted the snapshot, and player.py sets the volume before its play: the live status then showed the pass's track as loaded, and `play (already loaded) -> resume` played "Bette Davis Eyes" from the warmed 80s list on the headset. Now only `/player/play` lifts it (a phone's own playing still does, via the mirror); `/player/resume`, `playpause`, `next`, `prev`, `seek` answer 409 `no-session` while it stands; volume and pause run without lifting it. Applies only after a pass that took the child (a list done and verified < 5 h is skipped without a restart). Pinned: soloist_warm W15. Field: after a sweep that warmed or verified a list, the first play starts the kid's list at its bookmark. | built + tests |
| AM-110 | **The Soloist Connect lock (owner 2026-11-30: "vi kan ikke låse den på samme måte?").** go-librespot locked itself (zeroconf off once logged in). Soloist has no such switch (`soloist --help`, 1.4.0.23) and on the son's box listens on udp 5353 (its own mDNS) and a random tcp port (Connect login) on 0.0.0.0, so any Premium account on the Wi-Fi could pick the box — and the box cannot tell whose account it then plays as (`auth_state` has no username; whether such a takeover outlives a restart is still untested). The paired account sees the box through Spotify's servers, so only the LAN door needs closing. New `pi/soloist-lock.sh` → `/usr/local/bin/vibb-soloist-lock on|off|status`: an nftables table `inet vibb_soloist` matching the SERVICE by cgroup (`socket cgroupv2 level 2 "system.slice/vibb-soloistd.service"`), never a port (the login port moves; avahi's `vibb.local` must keep answering): output drops the service's udp 5353 both ways (the lock), input drops NEW connections to its sockets from off-box (belt and braces; a kernel without input-hook socket lookup refuses only that rule). nft pins the cgroup id at load, so the unit runs it in `ExecStartPost=-+` (root, never fatal) on every start and `ExecStopPost=-+… off`; a missing nft or a refused rule logs `NOT locked` and starts anyway. The PWA's Pair: vibbd opens it before `/soloist/pair` and a watcher closes it when `/soloist/health.pairing` clears (≤ 240 s, then closed regardless); a refused pair closes it at once. Opt-out: `/etc/vibb/soloist-unlocked`. Rollback to go-librespot drops the table. Pinned: soloist_lock 1–6 (fake nft; the real syntax is a field check). Field: `sudo nft list table inet vibb_soloist` shows both chains; another account's phone no longer lists the box, the son's does; Pair from the PWA works and the table is back afterwards. | built + tests |
| AM-111 | **A session that did not restore is retried, not called needs-pair (field 2026-11-29).** The Zero booted, soloistd started the child at 20:41:05, Wi-Fi came up at 20:41:14 — the child never restored its stored session, the 8 s grace ended in `needs-pair`, and Soloist never retries by itself: Spotify was dead for 7 min (a tap fast-fails on needs-pair, AM-48; the hand-back from Sonos failed on it too) until an output switch happened to restart the child, which logged in in 3 s. `After=network-online.target` (NetworkManager-wait-online enabled) did not hold it back far enough, and ordering would cover boot only. Now soloistd marks the data dir (`vibb/session-seen`) the first time a child is logged in; a needs-pair with that mark restarts the child on `RELOGIN_BACKOFF_S` (15, 30, 60, 120, then every 300 s; `VIBB_SOLOIST_RELOGIN_S`) until the session is back, once per child, never while pairing, via `_restart_for` (aborts a pass). A box never logged in keeps its honest needs-pair and is never restarted. Pinned: soloist_sidecar 12. Field: after a boot with slow Wi-Fi the journal shows `session not restored … retry 1 in 15s` and then `state … -> ok`. | built + tests |
| AM-112 | **A refused resume on the way home is handed to the next speaker (field 2026-11-29).** A Spotify playlist on Sonos, switched to the box: `_renderer_to_box` clears `self.target` (the wrong-context trap, field 2026-08-09) and resumes in a thread — that play was refused (`spotify engine needs-pair — can't start`, AM-111's cause), so `target` stayed None; switching back to the TV then wrote the renderer and handed over nothing (`renderer -> sonos: TV`, no `play [sonos]`), and play kept toggling the local engine until the album was started again by hand. The resume now runs in `_resume_home`: a refused play (or a raise) keeps its target in `home_resume_failed`, `_renderer_to_sonos` hands over `self.target or home_resume_failed` (from the bookmark just written) and forgets it; any play that takes a target clears it. `self.target` itself is never restored — the shortcut's wrong-context trap stays closed. Pinned: sonos_renderer 6. | built + tests |
| AM-113 | **A speaker off at boot gets the patient ladder, and the log names the real wait (field 2026-11-29).** The Zero booted with the JBL off: after the 4 boot pages btwatchd logged "next blind attempt in 40s … 80s … 160s … 300s" but paged every ~20 s for 2.5 min — the first failed page stamped `disconnected_since`, and the fresh-drop window (`RECENT_DROP_S` 150 s at `RECENT_RETRY_S` 15 s, meant for a speaker someone is power-cycling) read that stamp as a drop. Those pages shared the radio with the Sonos hand-off's Wi-Fi. Now a stamp from a failed page sets `never_dropped` (the absent clock still runs from it; the radio-yield give-up too): no fresh window. A real `Connected: False` or a play-press kick clears it (a kick gets only what is left of the window — the anti-mash stamp rule is unchanged). The failure log prints the wait actually scheduled, `(fresh drop)` when the window shortened it, and the park path keeps its `connect failed (…)` line. Pinned: bt_absent_park 6. | built + tests |
| AM-114 | **The Sonos length vanishing is journalled (owner 2026-11-29: "kan vi ikke bare legge det i loggingen").** The duration sporadically went missing after a long pause; cause unknown, so this only observes. `_sonos_dur_note` writes one `sonos dur:` line when the length appears or vanishes or its source changes (speaker / shelf / carried / none) — never per poll, never on a normal start. It names the path (`[poll]`, or `[live]` for `_sonos_refresh_live`, which replaces the snapshot raw), what the speaker itself reported, transport, ours, stale_s, the uri scheme and consumableId — never the signed url. Replaces the hand-run `durwatch.py`. Pinned: storytel_sonos 21. | built + tests |
| AM-115 | **The event socket's speed reaches the card, and a moved speaker redials at once (owner 2026-11-29: "Do it").** (a) The socket made the sidecar hear a pause from the Sonos app within a second, but vibbd read `/state` on a fixed 5 s sleep, so the card still lagged up to 5 s. vibbd now asks `/state?wait=<seq>&max=SONOS_POLL_S` and the sidecar (`Session.wait_newer`, a Condition notified by `publish`, capped at `STATE_WAIT_MAX_S` 30 s) answers the moment a different snapshot exists — `!=`, so a restarted sidecar counting from 0 answers at once. A wake of vibbd's own (a verb, a switch) still reads at once; a refused connection waits `SONOS_POLL_S` (never a hot loop); a sidecar that ignores `?wait=` (old build mid-install, the test fakes) falls back to the fixed cadence. Snapshots still arrive at least every 5 s, so nothing that ran per tick runs less often. (b) The socket dials the CACHED ip; a speaker with a new DHCP lease failed every dial and backed off to 300 s. `_save_cache` now kicks the socket when its uid's ip changed. Not done (deliberately): reading position/metadata from the events — they only wake the poll. Pinned: sonos_events 8-10. | built + tests |
| AM-116 | **A Spotify hand-off starts the wanted track BY URI, and the list follows the speaker's queue (field 2026-11-30).** Sonos built 30 rows from a playlist link the engine listed as 29 (47 vs 45 on another). The drift made every next/prev a full re-transfer, and the re-transfer still played `track_index` BY POSITION into the shifted queue: the wrong song, and ~8 s later the card snapped to it — next from 28 asked for 29 again, so it see-sawed 28/29 and the UI timed out. Now `/play` carries `track_uri`; after the sharelink the sidecar reads the queue back (`_queue_uris`, one Browse per 100 rows, cap 1000, decoded like `track_spotify_uri`) and starts the track by uri, returning `queue_uris` + `index`. vibbd re-maps its rows onto that order (known rows keep title/art/duration; unknown ones are bare and the card shows the speaker's DIDL) and TRUSTS the map, so next/prev are `/queue_play` jumps again. A track not on the speaker starts the list at 0 with no bookmark second. Any read failure or undecodable row returns no list and the old positional path runs. Pinned: sonos_spotify_queue 13-14. | built + tests |
| AM-117 | **A track only the speaker has gets its own title, cover and length (field 2026-11-30).** After AM-116 the 30-vs-29 list re-mapped correctly (`30 there, 29 listed, 1 unknown`); the unknown row (`spotify:track:6cOQaNa4pcL7mLRK2vIJBA`, played as Sia right before the listed "Unstoppable — Sia") was bare, so through the 8 s settle the card kept the previous track's title/cover and the duration read GONE. The sidecar's queue read-back (`_queue_rows`) now also returns title, creator, absolutized `/getaa` art and `res.duration` from the same Browse (`queue_meta`), and vibbd fills bare rows from it. (The extra row turned out to be a track Spotify can no longer play — see AM-119; an earlier guess here, Soloist de-duplication, was wrong.) Pinned: sonos_spotify_queue 13-14. | built + tests |
| AM-118 | **A play press mid-mash is a pause, and a restart starts the card's track (field 2026-11-30).** Mashing next to 29 then pressing play landed on 23, twice: between queue jumps the speaker reports STOPPED with an empty uri (ours=False) for a beat, so playpause took "not a live paused session — starting from the bookmark", and the sharelink bookmark is throttled to 25 s so it lagged the card by six songs. Now inside the settle window (a step in flight, `sonos_pending` or `sonos_opt_tr` < 8 s) the press is judged by the optimistic state the card shows (= pause). A genuine restart outside it starts the card's row (`episode=`) when the bookmark names another track. Pinned: sonos_spotify_queue 15. | built + tests |
| AM-119 | **A track Spotify can no longer play is dropped from the speaker's queue (field 2026-11-30).** Playlist 6BLo has 29 songs in the Spotify app; Sonos expanded the link into 30 — the extra row greyed out in the Sonos app ("TRALALERO TRALALA — Gazzarino", `spotify:track:6cOQaNa4pcL7mLRK2vIJBA`). Landing on it played nothing ("nothing playing" after Golden), Sonos then skipped to Unstoppable on its own while the card still showed the dead row, and the next press restarted Unstoppable: "Sia twice". vibbd now sends `listed_uris` with /play when its list is complete and not stale; the sidecar (`_drop_unlisted`) removes speaker rows not on it before playback, as many as there are — but only when EVERY listed track is on the speaker (a listed track missing means the two sides name tracks differently, e.g. relinked ids, and nothing is touched). A first cap of 3 was dropped on owner review ("an old list can easily have more"). A same-title duplicate rule written first on the wrong premise was replaced before commit. Pinned: sonos_spotify_queue 16. | superseded by AM-127 (the speaker's own dead flag) |
| AM-120 | **A completed older jump never pulls the card back mid-mash (field 2026-11-30).** Mashing next logged `playing [4/29]`, `[4/29]`, `[6/29]`, `[5/29]`, `[6/29]`: the step worker, finishing an OLDER coalesced jump while a newer press was queued, still stamped `sonos_pending` with that older row; the poller then read the speaker's report of the older track as "landed", set `sonos_idx` to it, and the next press counted from there. Now `_sonos_play_entry` stamps pending only when no newer press is queued (as it already did for `sonos_idx`), and the poller never adopts the speaker's track while `_sonos_stepping` or `_sonos_step_want` is set. Pinned: sonos_spotify_queue 17. | built + tests |
| AM-121 | **A mash reaches the speaker once, where the presses stopped (field 2026-11-30, owner: "debounce").** After AM-120 the coalesced jumps ran in order (2, 3, 4, 7, 9 … 25) but each one went to the speaker as soon as the previous finished, so the Sonos fetched and dropped a track from Spotify per jump and the landing track started seconds late. `_sonos_step_worker` now waits for `SONOS_STEP_QUIET_S` (0.45 s, env `VIBB_SONOS_STEP_QUIET`) without a press before sending the latest index; the card still flips on every press. Also: the jump log carries its SOAP time (`playing [n/N] … (0.8s)`), and the poller's distrust when the speaker plays a uri not on our list — silent until now, the likely cause of a full re-transfer on next at 20:01:49 — logs `sonos: speaker plays …, not on our list`. Pinned: sonos_spotify_queue 18. | built + tests |
| AM-122 | **An unplugged speaker greys out in the picker, and a failed Sonos hand-off is not called a missing sound card (field 2026-11-30).** Kjøkken with its plug pulled was still offered after "Look again": Sonos keeps a powered-off room in the household topology for a while, so the round stamped it present. Selecting it switched, failed, and the overlay said "no sound card?". Now `/players?rescan=1` and `?fresh=1` close with `_mark_reachable` (one 1 s TCP knock per present speaker, in parallel); the payload flags silent ones `offline`; the box picker greys them with the existing ghost style (`_sonos_offline`) and selecting one says "<room> is not answering (off or unplugged?)" without switching. A Sonos hand-off warning reads "could not play there"; box/BT switches keep "no sound card?". No PWA picker exists. Pinned: sonos_offline (new). | built + tests |
| AM-123 | **A Spotify track the Sonos accepted but never started gets one re-jump, and the clock holds while it buffers (field 2026-11-30).** A queue jump to "The Pikachu Song" answered in 0.2 s, then nothing played for 19 s while the card counted up; next+prev unstuck it. The sidecar's stall retry skipped sharelink sessions entirely, and TRANSITIONING is reported as the last real state (PLAYING), so vibbd extrapolated. Now `_share_stall`: same `track_no`, position frozen while PLAYING/buffering for `SHARE_STALL_S` (8 s, env `VIBB_SONOS_SHARE_STALL`) -> `play_from_queue(track-1)` once per track, logged `sharelink: track N stuck …`. The snapshot carries raw `buffering`; `_sonos_position` does not extrapolate while it is set. Context: the owner then saw the Sonos app itself report it could not play "Bad"/"Smooth Criminal" after mashing — the failures are on the Sonos/Spotify side; this only makes the box recover and tell the truth. Also logged: what a playpause restart picks (`sonos: restart picks — card …, bookmark …`), since one at 20:26:16 landed on track 1. Pinned: sonos_share_stall (new). | built + tests |
| AM-124 | **The speaker's own playbackError is journalled (owner 2026-11-30: "Ja takk").** After mashing, the Sonos app itself reported it could not play "Bad" and "Smooth Criminal" (the last two rows); the speaker skipped them, the queue wrapped to 1 and stopped, and the box only saw the consequence. The event socket already receives `playbackError` on our `playback:1` subscription; `_on_message` now logs it for our group — `events: speaker could not play — errorCode=…, reason=…, httpStatus=…, itemId=…` (named fields only, each ≤60 chars, never a url) — and wakes the poll. Diagnosis only: what to do (tell the child, skip ourselves, slow a mash) waits for the codes. Pinned: sonos_events 11. | built + tests |
| AM-125 | **After every reboot the card showed — and play resumed — a track the box never picked (owner 2026-11-30: "Just Can't Get Enough" every restart; earlier "Praise You after every update").** Soloist restores its OWN last item across process restarts. The kid's last session was on Sonos, which streams from Spotify itself and never touches Soloist, so the restored item was whatever Soloist last played on the box. Measured on the Zero after a reboot: `/status` paused, not stopped, `play_origin remote`, "Just Can't Get Enough". The daemon's rule 3 (session loaded → bare resume) then played it instead of the remembered list (6BLo, whose bookmark Sonos had kept correct). go-librespot always came up empty, so rule 4 replayed the target. Now soloistd starts with `_boot_blank`: `/status` reports stopped with no track, and resume/playpause/next/prev/seek get the AM-109 409 until the box's `/player/play` or a real `playing` (a phone resuming it). The daemon then takes rule 4 and replays the remembered target from its bookmark. Pinned: soloist_warm W16. | built + tests |
| AM-126 | **The box follows the Sonos speaker's own volume (owner 2026-11-30: "Lag den volum suben").** The box learned of a turn of the speaker's buttons, or a change in the Sonos app, only through GetVolume on the slow aux cadence (every 12th poll). Worse, `_sonos_vol_opt` (the box's last SET) never expired, so the next box press stepped from the box's OLD level and the room jumped back up. Now: the event socket also subscribes to `playerVolume:1` for our player. A refusal is logged and harmless: playback events go on and volume follows the poll. A `playerVolume` event writes the speaker's number into the aux and wakes the poll. Our own `/volume` verb wakes the poll too, so vibbd sees its set confirmed at once. In vibbd, `_sonos_vol_follow` keeps our set until the speaker reports it, or for up to `SONOS_VOL_HOLD_S` (3 s). After that the speaker's number is the base for the next press. An outside change is journalled (`sonos: speaker volume A -> B (outside the box)`). Also a capture for "back from Sonos the box played at 100": soloistd journals every engine volume change (`volume: engine A -> B`) and the play shroud's restore (`play: volume shroud lifted — back to N`). Diagnosis only; the fix waits for the lines. Pinned: sonos_events 12, sonos_volume_follow 1–4. | built + tests |
| AM-127 | **Dead queue rows are the ones Sonos marks, not the ones missing from our list (design review 2026-12-01).** AM-119 dropped every speaker row absent from vibb's list; a review (the launcher project's, then an independent agent) showed that also drops a song added to the playlist since the box last read it (the active hand-off never age-checked the list), and anything the box's account may not play but the house's may. Measured on the speaker (owner, SoCo Browse of Q:0): every playable row `flags=8232`, every greyed row `flags=8240` — 1 of 30 (TRALALERO x Sigma Boy) and 15 of 289 (7Lsk…, greyed rows confirmed in the Sonos app); the explicit "The Next Episode" is 8232. A show's episodes (Kokosbananas, 9 of 9) carry 4104 — known playable. Playing the dead row: the speaker reported the NEXT row at 0.0 s and never the dead uri. `_drop_dead` removes exactly 8240 rows, keeps and journals any unknown flag, and reads the queue back afterwards (a Sonos-app edit mid-prune: the read-back is the truth; a failed read-back → positional start, map distrusted). `listed_uris` is gone from vibbd and the contract. Pinned: sonos_spotify_queue 14, 16. | built + tests |
| AM-128 | **The box drives and follows the GROUP's volume (owner 2026-12-01: the child groups and ungroups rooms by long-pressing play on a speaker).** Measured from the owner's Pi (Edith + Sverre): in a group the box drove only the coordinator's player volume (`spk.volume`), so its buttons turned one room; the AM-126 `playerVolume` subscription saw only the coordinator, and subscribing another member's player volume on our socket is refused. `groupVolume:1` (by groupId) moves on every change, one member alone included (Edith 5 + Sverre 3 -> 4). The /volume verb and the aux read now use GroupRenderingControl (Snapshot + Set/GetGroupVolume, as SoCo's ZoneGroup.volume), falling back to the player volume; the socket subscribes `groupVolume:1` first, `playerVolume:1` as fallback. A member joining or leaving our group sends `groupCoordinatorChanged GROUP_STATUS_UPDATED` with the SAME group id: it now only wakes the poll instead of restarting the socket; any other status still reconnects. Also measured: playback events in a group match a single room's; a natural track end sends `playbackStatus PLAYING pos=0` ~0.2 s before `metadataStatus` (podcast and song), so `playback:1` alone sees every track change. Topology run (SoCo join/unjoin from the owner's Pi, 2026-12-01): a room joining/leaving = `GROUP_STATUS_UPDATED`, same id, music uninterrupted; the COORDINATOR leaving = `GROUP_STATUS_MOVED` after 2.6 s, playback continues on the remaining member with the same queue, and the group id travels WITH the group (`…:399` became Sverre's, Edith got a new one) — so only UPDATED may keep the socket; our room joining another group = its track uri becomes `x-rincon:<coordinator>` (grouped-away). The box's own stream-moved adopt on the MOVED case is still owed as a field check. Pinned: sonos_events 12-14. | built + tests |
| AM-129 | **The resume hush silences the whole group.** `_hush` muted only the coordinator, so grouped rooms played the ~1 s from 0:00 out loud before the seek. Now GroupRenderingControl Get/SetGroupMute on the coordinator (player mute for a room on its own; falls back to `spk.mute` if refused); the old group mute state is restored. Known edge: one member muted on its own inside an unmuted group is unmuted by the restore (group mute is all-or-nothing). Test: tests/sonos_hush.py 6. Field check owed: resume grouped, no blip on the member. | built + tests |
| AM-130 | **vibb.local vanished under the Soloist lock (field 2026-12-03).** The AM-110 inbound chain (`ct state new socket cgroupv2 … vibb-soloistd … drop`) also matched udp 5353: Soloist and avahi both listen there, the socket lookup returns one of them, and when it was Soloist's the LAN's mDNS query for vibb.local was dropped before avahi got it. Owner deleted the `in` chain on the box → vibb.local back at once. Fix: the inbound drop is `meta l4proto tcp` only (the Connect login is tcp); the outbound mDNS drop — the actual lock — is unchanged. Pinned: tests/soloist_lock.py 1. Field check owed: after install, vibb.local resolves with the lock on, and a foreign phone still does not see the box. | built + tests |
| AM-131 | **A Spotify pick at boot was refused, and play then resumed an old Storytel book (field 2026-12-03 19:52).** soloistd started 43 s before the Wi-Fi had an address, the session did not restore, the AM-111 ladder said needs-pair and waited 15 s + 30 s; vibbd fast-failed the pick (`spotify engine needs-pair`, no message on the screen) and the next play press resumed `storytel:book:435676`. Fix: (1) a box that HAS been logged in reads `starting` during the first `VIBB_SOLOIST_RELOGIN_STARTING`=3 retries (then needs-pair as before), so a tap spawns the player, which waits for the session; (2) a pending retry fires at once when a default route appears (`/proc/net/route`) or on a tap (`POST /soloist/relogin`, vibbd kicks it on a tap in `starting`); (3) a refused pick owns the play button: play says why again, or plays THAT pick once the engine is back, never an older item. Also: a phone dropping its connection no longer prints a traceback (`_QuietServer`). Screen message for starting/refused: mockup sent, not built. Pinned: soloist_sidecar 12c/12d, soloist_configure 9/10. Field check owed: cold boot, tap a Spotify card at once → it plays within seconds of the Wi-Fi. | built + tests |
| AM-132 | **One notice box and two languages on the screen (owner 2026-12-03: kids 9 and 5, "mer enhetlig", norsk/english selectable, box and app independently).** `pi/vibb/strings.py` holds every converted text in `no` and `en`; setting `ui_lang` (0 norsk default, 1 english), row "Language" in the box settings. `ui.notice()`: icon + title + one line + button chips, three tones (wait blue / bad red / good green), running dots while waiting (repaint every 0.4 s only then). On it now: speaker lost/off/ready, no internet, output switched, and the AM-131 Spotify notices ("Spotify starter" after a tap while the engine is `starting`; a refused pick for 6 s, B clears). Step 1 of the UI unification — still to do: the 38 full-screen `draw_message` texts, menus/hints/settings labels, the status-bar Spotify dot and greyed-out tiles, the phone app (own language, per phone). Pinned: tests/ui_strings.py (key parity, every text fits its slot in both languages). Field check owed: the notices on the real panel with DejaVu. | built + tests |
| AM-133 | **One icon set, and the volume/seek/shuffle card in the notice box's shape (owner 2026-12-03: "penere logo sett", the card "er et annet kort igjen").** `pi/vibb/icons.py`: every icon drawn once on a 24-unit grid at 4x and scaled down (smooth edges, one stroke weight), cached as a mask; `icons.put(draw, kind, cx, cy, size, colour)`. The notice box and the card use it. The card: same width and corners as the notice, the lit tab on a pill, a volume BAR with the number (no word "Volume"), round B/Y chips with −/+, rewind/forward, av/på; texts from strings.py. It sits inside the cover (y 56–150) so the title and the progress bar stay visible; while browsing it is the volume face without tabs. Still on the old drawings: the status bar (Wi-Fi/BT/shuffle), the corner markers on now-playing, the lists. Pinned: tests/ui_strings.py 7–8. Field check owed: the card on the real panel. | built + tests |
| AM-134 | **The first Spotify play after a Soloist start stuttered loudly ("rar hakking", owner 2026-12-03, "ikke første gang").** The AM-126 capture answered it: three journals the same day (19:53:26, 20:07:23, 22:59:52) show `volume: engine 0 -> 100` about a second after the first `play <context>` of a fresh child — never on the second play. Soloist sets its own volume to 100 when a new process loads its first context. Under the resume shroud (volume 0 while it walks to the bookmark and seeks) the walk was then audible at full level for ~15 s until the shroud lifted; a play without a shroud just stayed at 100 until player.py's later volume set — the "volume 100 after coming back from Sonos" report (an output switch restarts the child). Fix: soloistd holds the volume while a play is in flight and `VIBB_SOLOIST_VOL_HOLD_S`=4 s after it: an engine volume the box did not ask for is put back at once (0 under the shroud, the box's level otherwise), at most 6 times per hold; the box's own volume press moves the hold, and after the tail a phone's volume is left alone. Pinned: soloist_sidecar 13. Field check owed: restart the box, start a playlist with a bookmark — silence until the song starts at the right place; journal shows `the engine went to 100 by itself — put back to 0`. | built + tests |
| AM-135 | **First look at the notice box on the real panel (owner photos 2026-12-03).** (1) The waiting dots sat on the chip row and ran into "A spill her" — they now have their own row between the line and the chips. (2) The red "Høyttaler av" box stayed up over the BUILT-IN speaker and came back after choosing "Box speaker": `_BT_WAIT["since"]` is only cleared by playback or after BT_WAIT_S (3 min), so paused it outlived the output it was about. `set_output("local")` by choice (not btwatchd's fallback) now clears the speaker wait. NOT explained: "A gjør ingenting" on that box — the A handler is unchanged from the old layout; no journal of those presses yet. (3) A wordless loading box (three running dots, dark, mid-screen) from a pick until the daemon's status plays with a moving clock, max 25 s — a Spotify list took 11 s to start (23:00:29 → :40). Pinned: ui_strings 9–10, bt_play_kick 22. Field check owed: all three on the panel; journal of an A press on the popup if it still does nothing. | built + tests |
| AM-136 | **Menus, hints and full-screen messages in Norwegian or English (owner 2026-12-04: "Denne skjermen er jo på engelsk?").** `strings.MENU` is keyed by the ENGLISH text and `tr()` translates at paint time only, so the menus keep dispatching on their English row labels (`select_setting`, `select_bt`, `select_sonos` untouched). `App._tr_rows(rows, upto)` translates our rows and never a speaker, device or playlist name. Every `draw_message` goes through `self.tr(...)`; the splash reads `ui_lang` from the settings file because it speaks before vibbd answers. Two Norwegian titles shortened to stay clear of the status icons ("Bluetooth", "I nærheten"). Pinned: ui_strings 11 (holes match, every tr() literal is in MENU, titles/hints/rows/messages fit in both languages, names untouched). Not built: status-bar icons and corner markers from the icon set (mockup sent, awaiting the owner's pick), the phone app. Field check owed: read the menus on the panel in DejaVu. | built + tests |
| AM-137 | **A quick tap could leave a button "held" for good (field 2026-12-03 "A gjør ingenting" on the speaker popup; 2026-12-04 "prev dead in the carousel, next works").** `LgpioInput._sample` swallowed an edge inside the 50 ms bounce window AND remembered its level. The window opens when the press is first SAMPLED — a tap that began during a repaint (nobody samples then) can be released <50 ms later; that release vanished, the button stayed in `down`, and every later A or B release was swallowed as a failed A+B combo (a stuck A kills B, a stuck B kills A; X/Y pair the same way). Now the level is not learnt inside the window, so a real edge is taken on the next sample and a bounce reads equal again. Journals `buttons: <n> release taken late` when it happens. NOT measured on the box: the journals carry no button presses, so this is the code path that fits both reports, not a capture of them; more repaints since AM-132/135 (dots) widen the window, which fits "it was fine with the old layout". Pinned: ui_button_debounce 1–3 (fails on the old code). Field check owed: both symptoms gone; look for the journal line. | built + tests |
| AM-138 | **Status bar and corner markers from the one icon set (owner picked variant A from the mockup, 2026-12-04: gone = grey with a slash, as before).** New kinds `bt`, `nobt`, `play`, `pause`, `next`, `prev` in `vibb/icons.py`. `_conn_icons` paints Wi-Fi, Bluetooth and shuffle with `_icons.put` (15–16 px); now-playing's four markers (A play/pause, X volume, B prev, Y next) and the carousel's A marker likewise. The hand-drawn `_wifi_glyph`, `_bt_glyph`, `_shuffle_glyph` are removed. Colours and meaning unchanged (ui_conn_icons, ui_card_cycle 11 pass untouched). Pinned: ui_strings 12. Not built: the carousel's chevrons stay as drawn; full-screen messages into the notice box; greyed unplayable tiles; the phone app. Field check owed: read the 15 px icons on the real panel. | built + tests |
| AM-139 | **What is added in the phone app reaches the box sooner (owner 2026-12-04).** Three faults in the cache sweep: (1) a library save that landed WHILE a round ran was swallowed — the round's own pauses wait on and clear `_sync_wake` — so the new entry waited for the next round, up to 6 h; saves now bump `_SAVES` (`library.wake_sync()`) and a round that ends on a different count goes again at once. (2) the round walked the library in its own order; entries new or re-configured since the previous round (`_SYNCED`) now go FIRST, new Spotify lists get their warm pass right after them. (3) what playback interrupted got one retry inside 30 min and was then parked for the 6 h interval; `_wait_next_round` keeps it and retries each time the box has been quiet 60 s. Storytel already resumes a half file (`.part` + Range); podcast episodes restart per episode. `tests/sweep_new_first.py` | built + tests |
| AM-140 | **A Sonos session no longer holds the backup or the Soloist updater.** `backup._box_busy` (borrowed by `soloist_update`) counted any `playing`; with `source == sonos` the speaker streams and the box's radio is idle — the sweep has had that rule since AM-103. The box's own playback, a live BT speaker, a warm pass and hands on the buttons still hold them. `tests/box_busy_sonos.py` | built + tests |
| AM-141 | **The Sonos event socket says when events flow.** A healthy socket was silent after `subscribed`; now `events: first event (<type>) Ns after subscribing`, `events: closed — the session is over (N events in Ms)`, and the count on `events: off`. Capture only — settles the 2026-12-04 07:28 `UNREACHABLE` question next time. | built |
| AM-142 | **PiSugar button actions repointed after the rename.** `/etc/pisugar-server/config.json` still called `/usr/local/bin/tapbox-buttons` (field: `can't open file` on every tap); install.sh rewrites the path and restarts pisugar-server. | built |
| AM-143 | **The Soloist download is held only by a PLAYING Bluetooth speaker (owner 2026-12-04).** The updater borrowed the backup's wide predicate (any playback, a silent BT link, a button press 2 min ago) and skipped the whole 6 h slot. Its own `_busy()` now: audio on the BT output, or a warm pass. Busy -> waits up to 15 min (`VIBB_SOLOIST_UPDATE_WAIT_S`) for it to end instead of skipping at once; with <= 7 days left (or no binary) nothing holds it. The swap stays as it was: replaced on disk under the running engine, child restarted at the next idle moment or boot (AM-52). `tests/soloist_update_gate.py` | built + tests |
| AM-144 | **The full-screen messages come in the notice box (owner pick 2026-12-04).** "Fetching episodes ...", "Connected!", "Shutting down ... (A confirms, B cancels)" were the last sentences in the middle of a blank screen. `App.draw_notice_message(kind, title_key, line_key=None, line=None, chips=(), name=None)` paints today's `notice()` card on a blank screen — the owner's plain variant: no side tabs, no dimmed menu behind, no new box size. `MESSAGE_KINDS` maps a kind to tone + icon: waits blue (hourglass / Bluetooth / Wi-Fi / speaker), successes green with the tick, failures with a fixed text red, questions blue with the buttons as chips in the card (`A slå av  B avbryt`, `A start  B avbryt`, `A omstart`, `A ny kode`). 29 calls converted; the texts are 39 `m_` keys in `strings.STR` in both languages, in the TITLES / LINES / CHIP_ROWS fit groups and held to 85 % of their slot (DejaVu runs wider than the container's stand-in font); the 28 `MENU` sentences they replace are gone. A speaker's or an extra's NAME goes on the line (or in the title's `{name}` hole) untranslated and cut with an ellipsis — the title keeps its `?`. Painted once, no running dots: nearly every caller goes straight into a blocking `api_post`, and dots that stand still would lie. New icon `power` (ring open at the top + stroke); the notice icon map gains `bt`, `power` and `net` (plain Wi-Fi; `wifi` stays the struck one). Still plain `draw_message` text, because one line cannot hold it: the hotspot's name + password, the pair-from-car steps, `Failed: {e}` / bluetoothctl's last line, the `journalctl -u vibb-extra` hint, and an extra's own return message. Menu dispatch still reads the English labels. | built + tests (`ui_notice_messages.py`; `ui_strings`, `ui_episode_pending`, `ui_extras`, `ui_hotspot`, `ui_bt_menu`, `ui_link_phone`, `sonos_offline` updated) |
| AM-145 | **The phone app in Norwegian or English (owner 2026-12-04; it was English only).** New `pi/web/i18n.js`, gettext-style like the box's `strings.MENU`: the ENGLISH text is the key, `NO` maps it to Norwegian (363 texts), a missing entry shows English; `T("… {hole} …", {hole})` fills holes. Static HTML is marked, not rewritten — `data-i18n` (text), `data-i18n-html` (text with bare `<strong>/<b>/<code>`), `data-i18n-placeholder`, `data-i18n-title` — and `apply()` remembers the English key in the attribute, so the page changes language in place, no reload; label words that shared a `<label>` with their `<select>` are now in a `<span>` (setting the label's text would have deleted the control). `app.js` and `backup.html`'s script send every toast/confirm/prompt/label through `T()` (`N()` marks the two constant tables translated at use); after a switch `redrawTexts()` draws again what the script had drawn. **The language is the PHONE's**: a card first in Settings, heading "Språk / Language" (found in either language), [Norsk] [English] with `button.on`; stored in localStorage `vibb.lang` via `storeSet`; default Norwegian when `navigator.language` is nb/nn/no, else English; `<html lang>` = `nb`/`en`. Wording follows the box where the concept is the same (Skjerm av etter, Maks volum, Slå av selv, Visning, Blanding på, kode for token). Never translated: titles, speaker names, SSIDs, and error text that arrives from the box's API (`e.message`, `r.output`, `res.warning`). Without i18n.js (an old cached page, the node shims) `app.js` falls back to English. No daemon/installer change: `install.sh` copies `web/*`, `_static()` serves any flat file there, and there is no service worker/cache list. `tests/pwa_i18n.py`: every `T("literal")` and every marked HTML text has an entry, holes and inline markup match, no unused entry, a text mark never holds a child element, node runs `T()`/default/stored/`apply()`, 16 texts shared with `strings.MENU` read the same, the daemon serves `/i18n.js`. Not seen on a real phone. | built + tests |
| AM-146 | **A Spotify tile that cannot play without internet says so on the tile (owner picked variant C, 2026-12-04).** Was: red `Ingen internett` in the corner, the tile itself looking playable. Now, while `spotify_offline`: cover desaturated and dimmed, a strip across its foot with the nowifi icon and `trenger nett`, name dimmed. The A marker stays lit — A on the tile is what gets the net back (`_reconnect_for_spotify`). The grey surface is built once per cover (`_dead_cache`) and is what the shelf slide moves. OPEN: downloaded lists are greyed too; whether Soloist plays its cache with no session is unverified, and the carousel's A runs the reconnect for every Spotify tile regardless. `tests/ui_dead_tile.py` | built + tests |
| AM-149 | **A lasting record of Bluetooth controller crashes (owner 2026-12-04: "not just a journal line, it rotates").** `vibb/btcrash.py` follows the kernel log (`journalctl -k -b -f`, the whole boot first) for `hci0: hardware error` and `command … tx timeout` and keeps `state/bt-crashes.json` (fsynced, atomic, 500 episodes): one EPISODE per crash — a death loop is one with `n` lines — stamped with the context at that moment (audio stack, engine, output, speaker MAC, source, audible, wifi state + power save, battery/plugged, uptime, sweeping) and with `bt_play_s`, the seconds of audio played over a Bluetooth speaker so far (counted per minute, flushed every 5 min and on SIGTERM). Crashes per 100 Bluetooth hours is the number that compares the two boxes. `GET /bt/crashes` serves it and the phone app shows the count against the Bluetooth hours in its System card; a crash from before the daemon started is recorded without context. Independent of the healer, which only looks on play intent. Touches neither radio nor audio. `tests/bt_crash_log.py` | built + tests |
| AM-147 | **A Spotify list started on a Sonos speaker answers at once (field 2026-12-04 07:35: the screen logged "play failed: timed out", vibbd logged the play a second later, the second press nine seconds on restarted the list).** `/play` ran the whole hand-off inline — listing, pause, and ~6 s of SOAP inside the sidecar — against the screen's 5 s; the fields named the new list only at the end, and nothing stopped a second press from a second full transfer. Now `play()` passes `wait=False`: `_sonos_start_spotify` keeps the cheap checks inline (`unsupported-on-sonos`, `spotify-listing-unavailable`, `nothing-to-play` still come back in the answer), then `_sonos_start_begin` STAMPS target/source/queue/index/ctx with the tapped list (map untrusted, `sonos_pending` = the bookmarked row) and answers `{"source": "sonos", "target": …, "starting": true}`; one coalescing worker (`_sonos_start_worker`, sonos_step's shape, latest pick wins) does pause + the sidecar `/play` + the commit. `ORCH._sonos_start` is the start in flight: `/status` then says `starting`, playing by intent, the tapped row's title/cover, no position (the loading dots wait for a real clock); `_sonos_bookmark_now` and the poller's acting half stand still (the snapshot still measures the PREVIOUS session — its second must not land on the new list's bookmark); play/pause is a pause. **Single flight:** the same (target, episode) again while it is in flight is answered at once with no second transfer; a different pick supersedes — a generation counter lets only the newest start commit or restore, a pick that was only waiting behind a transfer is never sent. **Failure** (sidecar down, the speaker refuses): `sonos: start FAILED (…) — <target> is not playing on <name>; state put back`, and the fields return to what was there before the first start in flight (`last-play.json` is written at the commit only, so it never named the failed one). An output switch or a podcast start voids a start in flight (`_sonos_start_cancel`); the poller gives up one nobody answers for after `VIBB_SONOS_START_MAX` (45 s). New journal line on arrival: `play asked [sonos]: <target> (episode …) — already starting, answered at once`. The callers that wait (hand-off to a new room, drift re-sync, play/pause restart) go through the same stamp/commit/restore and keep their full answer. **What the child sees on a failure is unchanged in kind:** the screen never read these errors from the answer (only `no-internet` and `spotify-*`), it falls back to what `/status` says — now when the start fails instead of after its 6 s card protection; the PWA no longer gets a 500 toast for a dead sidecar. Not changed: a press on the same tile in the 8 s settle window AFTER a start has landed still re-transfers (the AM same-tile rule). Pinned: sonos_start_async a–h (held fake sidecar + a live poller). Field check owed: tap a list on Sonos and watch the journal for `play asked` → `play [sonos]` with no "timed out" from vibb-ui. | built + tests |
| AM-148 | **Capture only: one journal line that settles why two Spotify SHOWS end every warm pass as "partial".** `_warm_one` walks forward only; when the item it stands on is not wanted and `_queue_ends()` is true it stops, and whatever is still unwarmed stays so, pass after pass. At that break — only when unwarmed rows remain, and before `_trim_after` rewrites the order — soloistd now logs `warm: <uri>: ends at <cur> (row i/N), k rows behind unwarmed, m ahead` (`warm_ends_line`; i is 1-based in the remembered order, `?` when the item is not in it, then with the unwarmed total). **Reading it:** k > 0 on the last row (i = N) = `play uri=<show>` lands late in the list and the rows before it are out of a forward walk's reach; a row that is NOT the last = `_queue_ends` misreads a show's upcoming entries (and the trim that follows is cutting live rows). One line per uri per pass (the break ends the walk); the other `_queue_ends` break, after a dwell, is not instrumented — a show in the steady state reaches this one on every pass. Nothing is fixed: the result is still "partial". The fake Soloist gained `FAKE.play_lands` (a `play uri=` starts at that row; it always started at row 0). Pinned: soloist_warm_ends E1 (the numbers) and E2 (a pass landing on the last row: the line once per pass, still partial). Field read owed: the two shows' lines after the next sweep. | built + tests |
| AM-150 | **A Wi-Fi screen on the box: pick which saved network to be on (owner approved mock variant B, 2026-12-04).** Settings gets a `Network` / `Nettverk` row right after the Wi-Fi switch (the switch is unchanged). It opens a `Wi-Fi` list of the networks that are BOTH saved and in range — the one the box is on first, then strongest first — with four signal bars (`draw_list` rows take an optional 4th element) and the `●` of the Bluetooth list on the connected one; `Look again` last; saved networks out of range are not listed, and a place with none shows `(fant ingenting)` + `Ingen kjente nett her`. No typing: A on a network posts `/wifi/connect` with the name only (the saved profile), `Kobler til` + name, then `Tilkoblet!` or `Det gikk ikke` / `prøv igjen om litt`, and the mark moves from the daemon's answer without a second scan. No new endpoint: `/wifi/scan` already answers `known`, `signal`, `in_use`. A name is an identity, so these two calls skip the screen's emoji scrub (`api_post_raw`); only the painted row is scrubbed. **Radio rule:** `/wifi/scan` pauses Bluetooth audio around its sweep, `/wifi/connect` has no such guard — so while music PLAYS over a Bluetooth speaker (`/status` asked fresh: `playing`, `output` bt, not a Sonos renderer) the screen issues neither: it shows the network the box is on (from `/system`) with `Bluetooth spiller: leter ikke`, and `Look again` / A answers `Ikke nå` / `pause musikken`. Wi-Fi switched off: no scan, `Wi-Fi er av`. Also: `wifi_connect` drops the `/system` snapshot again when the switch is over (a poll in the middle cached the in-between state for 120 s). Open: the daemon-side guard for `/wifi/connect` (the phone app's join has the same gap) is the owner's call. `tests/ui_wifi_screen.py` | built + tests |
| AM-151 | **`/wifi/connect` takes the scan's Bluetooth rule.** Found while building AM-150: `/wifi/scan` and `/wifi/reconnect` quiesce A2DP around the radio work, `/wifi/connect` did not — the phone app could move the box to another network under a playing headset (a join scans for the network and retunes the radio; the owner's radio rule is exactly this). Same shape as the scan: only on the bt output, `_bt_quiesce()` before `wifi_connect`, `_bt_resume` after, so playback picks up where it was. `/wifi/add` and `/wifi/forget` are untouched (saving a profile is no radio work). | `tests/wifi_reconnect.py` 5d–5f. **Not tried on the box.** |
| AM-152 | **The same tile again right after its Sonos start has landed is the same tap twice.** AM-147 made a second press DURING the hand-off a no-op; the second it landed, the press fell into the 8 s settle rule of the same-tile shortcut (`sonos_pending` / `sonos_opt_tr` are set by the start itself) and the whole list was transferred again. The start now leaves `_sonos_landed = (target, at, pending, opt_tr)`; for `SONOS_LANDED_S` (8 s, `VIBB_SONOS_LANDED`) the same pick is answered `resumed` without a transfer, as long as nothing has been asked of the speaker since (the settle marks are still the start's own objects, or already confirmed away by the poller). The snapshot is deliberately not consulted in that window — the speaker reports a blank beat right after a start. A jump, a pause, `fresh`, an episode pick or another tile put the press back under the old rules; after the window the ordinary rule decides, so `tests/sonos_same_tile.py` case 4 stands unchanged. Cost: a press in the 8 s after a start that the speaker took but did not actually play does nothing; the next one works. | `tests/sonos_same_tile.py` 8–8d, `tests/sonos_start_async.py` i. **Not tried on the box.** |
| AM-153 | **A per-charge battery ledger — the measurement every battery measure will be judged against.** The PiSugar 3 has no current sensor and there was exactly one runtime number, taken by hand (5 h 04 min of Bluetooth playback, 2026-07-05). `vibb/battledger.py` rides on the runtime tracker (no thread, no timer of its own): per charge period the powered-on seconds split by `bt` / `local` / `sonos` / `idle` (sampled once per 60 s tick from `_audible_now()`, `ORCH.source` and the output), start / last / lowest percent, and boots (kernel `boot_id`, so an install-restart is not a boot). A reset of the counter closes the period into a history of 30; under five minutes on is dropped; a period first seen midway is marked `partial`. It is written only when the counter is (every `BATT_FLUSH_S` or a whole percent), plus once per closed period, and a failing ledger is logged and never reaches the counter. `GET /battery/ledger` adds hours, percent used and percent per hour; the System card shows `This charge` / `Last charge`. `VIBB_BATT_LEDGER=0` switches it off. **Also:** SIGTERM now writes the counter's and the ledger's minutes since the last flush (`sysinfo.flush_runtime`) — a box switched off several times per charge lost up to five minutes each time, and a session shorter than the window was never counted (the counter's `_flushed_at = 0.0` only means "flush at once" when the box has been up five minutes). Known limits: Sonos minutes count as idle if the snapshot is older than `SONOS_STALE_S`; a small top-up while off (under `CHARGE_RESET_PCT`) does not close a period; `start`/`end` are wall clock. | `tests/battery_ledger.py` 1–12 (the real tracker with a scripted PiSugar; the System card block under node). **No real charge cycle has been recorded yet.** |
| AM-154 | **The phone app's "Spotify sound quality" no longer looks live on a Soloist box.** `spotify_bitrate` only reaches go-librespot's config; under Soloist the quality is the Spotify account's download quality, chosen in the Spotify app, and the select did nothing (the owner asked where lossless is set). `/status` now names the engine (`spotify_engine`: `soloist` / `golibrespot`, from `paths.GO_UNIT`) — `spotify_state` could not tell them apart, a healthy Soloist says `ok` too. The select is `disabled` in the HTML and opened by the status poll only when the engine is not soloist (a daemon that names none reads as go-librespot); on Soloist the restart paragraph gives way to one line saying where the quality is set, in both languages. A disabled select saves nothing, so the stored value is untouched. Noted, not changed: `style.css` has no `[hidden]` rule while `form` and `.controls` set `display: flex`, so the hidden Soloist key form / pair / update blocks are probably always visible — owner's call. | `tests/pwa_bitrate_engine.py` (the real `app.js` under node for both engines). **Not opened in a browser, not tried on the box**; the Spotify app's menu names are not checked against the app. |
| AM-155 | **Capture only: where the seconds between the press and the sound go when a Spotify list starts.** Field 2026-12-04 19:27 (Zero, Bluetooth, soloistd restarted 90 s earlier by install.sh): `play [spotify]` at :08, shroud down at :09, `play uri` answered and the 11-row listing snapshotted at :10, stream bound at :12, `volume shroud lifted` at :24 — 16 s to sound, of which ~14 s lie between the listing and the lift, i.e. in the resume walk (`_walk_to`: one `skip_next` per row from row 1 to the bookmarked row, each waiting up to `WALK_STEP_WAIT_S` = 3 s for `track_changed`), the seek and the final `play`. AM-90 measured a skip at 0.15 s, so 14 s is not the walk's normal cost; the journal cannot tell the candidates apart (the walk logs nothing). `player.py` printed `play attempt 1 timed out but landed` at :17 only because `/status` names the pending target from the first second (AM-90) — it says nothing about sound. Same shape at 19:22:30→:38 (8 s). soloistd now logs one line per started list, after the shroud is lifted: `play: <uri>: 15.9s, context 0.8s, walk 7 x skip_next in 13.1s (slowest 3.0s, 4 unanswered, 5 passed rows not warmed), seek+play 0.4s, target row 8/11, warmed` — context load, number and direction of skips, the slowest, how many were never answered, how many passed rows are not in the warm ledger, the target's row and whether it is warmed. `_walk_to` sends exactly what it sent and returns the count. The seek and the final `play` are timed as `seek+play`. **Owner, same evening: the list has 45 rows (the `11 rows` is the start WINDOW: current + 10 upcoming) and the bookmarked track is row 1** — so no walk was needed unless the context began elsewhere (shuffle unknown); the ~14 s then lie in an unneeded walk or in commands Soloist did not answer (`CMD_TIMEOUT_S` 4 s each; the player's own volume + status calls took 5 s at :17→:22). No behaviour change. The screen showing the card as started while the shroud is still down is the second half of the report; it waits for the same line. | `tests/soloist_play_timing.py`. **Waiting for the line from the box** (`journalctl -b \| grep 'soloistd: play: '`). |
| AM-156 | **The phone app's `Update Spotify now` is a wish, and the updater carries it out.** Field 2026-12-04 19:35: the owner pressed it to get a newer Soloist; the unit ran, found a new build on the CDN and logged `skipping the download: installed build has 82 days left` — the button was only ever the kick for an EXPIRED build, through the same days-left rule as the timer. Now `POST /soloist/update` writes `soloist-update.ask` in the state dir (`soloist_update.ask()`) and starts the unit without the automatic kicks' 10-minute cooldown; a run that finds the wish downloads what the CDN has whatever the installed build has left (`downloading: asked for in the phone app`), and removes the wish when it has installed the build or found nothing newer. The Bluetooth rule outranks it: under a playing headset the run still waits and skips, and the wish stays for the next run (timer, idle-shutdown hook, or another press). The timer's own rule is unchanged (Spotify rebuilds about daily — a new etag is not a new version; the version is only known after the download). The button is always visible in the app because `style.css` has no `[hidden]` rule (AM-154's note) — the owner used it that way; left as it is. | `tests/soloist_updater.py` 7b, `tests/soloist_configure.py` 8. **Not tried on the box.** |
| AM-157 | **The warm pass walks back to the rows behind where a show landed (AM-148's answer).** The Zero, 2026-12-04 19:31: `…033EAAb…: ends at … (row 9/9), 2 rows behind unwarmed, 0 ahead` and `…5VDiAI…: ends at … (row 2/2), 1 rows behind unwarmed` — `play uri=<show>` lands on the LAST row (the listing is a window, `previous` not empty) and a forward-only walk never reaches what lies before: `partial`, every pass. Where the forward walk met the context's end (after `_trim_after`), `_warm_back` now steps back to the unwarmed rows before the LANDING row: `seek 0` + `skip_prev` a step (the seek so prev means previous; before every step, the pass plays while it walks), a dwell on each wanted row, none on a warm one. Backwards only — never `skip_next` again, never a second `play uri`. A step must land on an earlier row of the remembered order, or the walk ends with one line saying why (did not move / not answered / landed elsewhere / 300 steps / `WARM_BACK_MAX_S` 60 s of stepping / item budget). On the first remembered row it asks the queue once what lies before; rows shown there go in FRONT of the order, unwarmed. `done` after a walk back goes through the same tail as a forward pass. Lines: `warm: <uri>: walked back K steps from row a/N to row b/N, M rows warmed`, `… walk back stopped at <cur> (row b/N) after K steps: <why> — M rows behind unwarmed`, `… N rows before the first remembered row`; AM-148's `ends at` line now comes after the walk back, only when rows are still unwarmed. A list that starts at row 1 sends exactly the commands it sent (pinned). **Not known from the box:** how far `skip_prev` reaches past Soloist's 10 rows of history, whether `seek 0` + `skip_prev` while PLAYING means previous, and where the show lands on the next pass now that this one ends on an earlier row. Noted by the agent, not changed: `tests/soloist_sidecar.py` section 13 failed 1 run in 4 on main (`vols == [0, 0, 0]`). | `tests/soloist_warm_back.py`, `soloist_warm_ends.py` E2. **Field check: after the next sweep the two shows should log `walked back …` and `done (9 warmed)` / `done (2 warmed)`.** |
| AM-158 | **The loading box stays until the pick actually sounds.** Owner, 2026-12-04: the 16 s start of AM-155 was song 44 of 45 — 43 silent skips at ~0.3 s; the screen showed `loading` for two seconds and then a mute card. `_loading_overlay` (AM-135) leaves when `/status` plays with a clock past zero, and soloistd reported exactly that during a shrouded start: row 1 plays at volume 0 before the walk pauses it, and the target plays again between the final `play` and the lift. `Engine._shrouded` is raised when `play()` takes the shroud and dropped just before the volume comes back; while it is up `status()` reports the track's position as 0 — nothing has sounded. No `buffering` flag: `player._play_landed` waits for that with an 8 s / 6 s budget, shorter than a long walk, and its retry would start a second walk on top of the first. The box's own cap (`LOADING_MAX_S` 25 s) is unchanged. | `tests/soloist_shroud_clock.py` (every `/status` taken during a shrouded `play()` reads 0, true again at the lift, also when the start fails). **Not tried on the box.** |
| AM-159 | **`resume` / `from start` for Spotify lists.** Owner expected to choose it in the phone app; the row's select was hidden for Spotify (`go-librespot owns its own resume` — not since the box keeps the bookmark) and `--no-resume` was dropped before `play_spotify`. Now the select shows on Spotify rows; a tap on a `from start` list plays the context with no `skip_to_uri` / position — row 1, and under Soloist no silent walk, so it is also the fast start. The bookmark is NOT cleared and still written: an `--exact` resume (headset dropped out, output switch) goes on where the music was, and play/pause on a loaded list is unchanged. On Sonos `sonos_start_target(..., resume=False)` starts the sharelink at index 0 the same way (the callers that continue a session keep the default). (A `from start` PODCAST on Sonos: AM-160.) A deep bookmark with `resume` still costs ~0.3 s a row; a Soloist that can start a context at a row would be the real fix (to check against the next build). | `tests/spotify_from_start.py`, `tests/sonos_spotify_queue.py` (last section). **Not tried on the box; the app not opened in a browser.** |
| AM-160 | **`from start` reaches the Sonos speaker — the entry's setting and the phone app's `start over` alike.** Found while building AM-159, fixed on the owner's word. `play()` handed a pick to `sonos_start_target` without `resume` and without `fresh`, and the url branch always read the bookmark: a from-start podcast went on where it was, and `start over` (`fresh: true`) did nothing but re-transfer — on Sonos only; the box's own speaker has honoured both all along. `play()` now passes `resume=resume and not fresh`; with it False the url branch starts at the first episode from 0:00 (an explicit episode pick: that episode from 0:00), and the Spotify branch at row 1 (AM-159). The bookmark file is not cleared — the poller keeps writing it, and the callers that continue a session (play/pause after a stop, the output switch) come with the default and go on where the music was. | `tests/sonos_from_start.py`. **Not tried on the box.** |
| AM-161 | **Every Soloist build is asked for `skip_to` on `play`.** Checked 2026-12-04: the documented `play` still takes `uri` only, issue #9 (the owner's request, 2026-09-08) is open and unanswered, there is no changelog and no machine-readable version (the CDN serves one fixed archive name; `--version` after the download is the only source). 2.0.0.1 appeared on 12-03, 2.0.0.4 on 12-04; issue #45 reports no audio with PulseAudio + `--single-track` on 2.0.0.x, fixed by going back to 1.4.0.33 (the box uses PipeWire and never `--single-track`). So nothing says 2.0.0 can start a context at a row — and nothing can say it but a try. When a start has a bookmark, `play()` now sends `{uri, skip_to: <track>}`: a build that starts there leaves the walk with nothing to do (`skip_to_verdict` True, journalled once per Soloist process: `this Soloist build STARTS a list at skip_to`); one that ignores it is walked exactly as before (`ignores skip_to`, and the field is dropped for that process); one that refuses it gets the same `play` again without the field (`refuses skip_to (<message>)`) and is not asked again. A timeout is never treated as a refusal (a second `play` would start the list twice), a play that fails either way teaches nothing, a bookmark on row 1 cannot tell and leaves the question open, and a restarted Soloist is asked afresh. `VIBB_SOLOIST_SKIP_TO=0` switches the asking off. The field name is the issue's proposal — a build that implements it under another name reads as `ignores`. | `tests/soloist_skip_to_probe.py`. **The answer for 2.0.0 is one journal line after the first resumed list on that build.** |
| AM-162 | **A Spotify start right behind a volume command gave back the OLD level.** Found through a flaky test: `tests/soloist_sidecar.py` section 13 failed one run in four (`vols == [0, 0, 0]`, the restore to 65 never sent), on main before any of this day's changes. Cause: Soloist answers `set_volume` with `command_result` first and `volume_changed` after; `Engine.set_volume` returned on the first, and a `play()` arriving before the second read the mirror (`pb['volume']`, "what the box last set") while it still held the previous level — shrouded from it, restored it, and held it for `VOL_HOLD_TAIL_S`. `player.py` sets the box level and posts the play in the same breath, so every Spotify start runs this race; in the field journals the event won it each time seen (`engine 40 -> 55` before `55 -> 0`), but a lost one plays the list at the engine's previous level — after a Soloist restart that is its start level. Possibly the unexplained "back from Sonos the box played at 100" (AM-126's capture, owner 2026-11-30); not proven. Fix: when the engine has accepted the box's `set_volume`, the mirror carries that level at once (AM-126's `volume: engine X -> Y` line is written there; the event then confirms it). | `tests/soloist_sidecar.py` 14 forces the race with the fake's new `volume_event_delay_s` (old code: `[65, 0, 20]`, three runs of three; fixed: `[65, 0, …, 65]`); section 13 stable in three runs. |
| AM-163 | **The box knows which Soloist version exists, and the phone app shows it (owner: option A).** No changelog, no machine-readable version: `--version` after the 13.5 MB download is the only source, and the fourth number moves with every (about daily) build while the first three are the version. **Staging:** in an ordinary timer run, when the CDN has a newer build, the days-left rule says `not yet` and nothing was staged for `VIBB_SOLOIST_STAGE_DAYS` (7; 0 = off), the archive is fetched to `<BIN>.staged.tar.gz` with the same machinery as a real download (resumable, budget, CRC, the Bluetooth/warming gate, the single-updater lock), its `soloist` runs `--version`, and `staged: {etag, length, crc32c, version, at}` is recorded. Nothing is installed. **The button installs what the app showed:** a wish (`asked()`) with a staged archive that still verifies installs THAT one — no network, so no Bluetooth gate; without one, AM-156's download. The automatic install at ≤ 60 days is unchanged (it downloads the CDN's build and removes the staged file). **Installed version:** the binary's own `--version`, cached by mtime + size (so an `install.sh` box shows too); `days_left` from the sidecar only when the running child is that binary. **`GET /soloist/update`** (token-free; 409 under go-librespot): `{installed: {version, build_date, days_left, installed_at}, available: {version, staged_at, newer, kind: version|build}, asked, rejected, trial}` — the last two are AM-164's, passed through. **App, Spotify card:** `Soloist 1.4.0.23 · 82 dager igjen`, `Ny versjon lastet ned: 2.0.0.4` (kind version) or the dimmed `Nyere utgave av samme versjon: …` (kind build), `Installeres når boksen ikke spiller` after a press, and `… fungerte ikke på denne boksen — gikk tilbake til …` from `rejected`. The update button is now always visible on a Soloist box (it was meant for `expired` only; `style.css` showed it anyway). | `tests/soloist_staging.py`, `tests/soloist_update_app.py` (the real `app.js` under node), `soloist_updater.py` 7 with staging off. **Not tried against the real CDN, in a browser or on the box**; the CRC of 13.5 MB in pure Python on the Zero is untimed. |
| AM-164 | **A new Soloist build is on trial until it has played; one that does not goes back (owner 2026-12-04).** 2.0.0 came out with a reported no-audio regression, the only checks on a new binary were the CRC and `--version`, and around 12-27 the boxes fetch whatever is newest by themselves. **Who does what:** the sidecar (ordinary user, the only one that sees the evidence) judges and says so in `/soloist/health` (`trial`) and `/status` (`spotify_trial`); the daemon (root) only kicks the updater unit, at most once a minute while a verdict stands; the updater (root) swaps — every run first settles a waiting verdict, from local files, before the clock and busy gates. The unprivileged side can only make root go back to the binary root itself installed before. **Trial** begins at an install over an existing binary (`trial: {etag, version, prev_version, since}`; also for a staged install, AM-163). **Passed:** a box-initiated start or resume where two looks 2 s apart both say `playing`, the position moved, and the stream is bound on the expected node — never the warm pass's child, never a child that still runs the old file. **Failed:** (a) a start that stays `buffering` / under 1 s of position / the child dies or is killed mis-bound, 30 s after `play()` returned, TWICE in a row, with the network probed up each time; (b) cannot be brought up: not `ok` for 300 s with ≥ 3 child restarts, every probe answering, and the old build had a session. Offline, no key, never paired, paused, a pick superseded: proves nothing. **Rollback:** `.prev` back by one rename, the rejected binary kept as `soloist.rejected`, `rejected: [{etag, version, at, why}]` (last 5), the child restarted at once. The same etag is not installed again (one more try when ≤ 7 days are left, always when nothing is left); other builds wait `VIBB_SOLOIST_ROLLBACK_HOLD_DAYS` (7) unless the installed one is urgent or the owner presses the button. A rejected build is neither staged nor installed from the staged file. Nothing to go back to (no / expired / broken `.prev`): one line, the build stays, the next CDN build is fetched at once. No loops: the build that comes back is not on trial. | `tests/soloist_trial.py` T1–T10 (the sidecar against a fake Soloist that buffers forever, exits at start, loses its session), `tests/soloist_trial_updater.py` U1–U11, `tests/soloist_staging.py` 10. **No real bad build has been seen**: whether a broken build looks like `buffering at 0` under PipeWire, and whether a lost session reads as `needs-pair`, are assumptions; a build that says `playing` with a bound stream and outputs silence would pass. |
| AM-165 | **The Wi-Fi mark in the status bar follows the network within a poll.** Owner 2026-12-04: the Wi-Fi and Bluetooth marks take long to catch up. The Wi-Fi mark read `/system`'s `wifi.ip` — a snapshot the daemon keeps for `SNAP_TTL_S` (120 s) and drops only on the box's own wifi operations (power audit 2026-08-10: no nmcli forks for a value that rarely moves), fetched by the screen every `SYSTEM_POLL_S` (30 s). NetworkManager connects and loses networks by itself, and the first snapshot after boot is taken at boot+20 s, a second or two before the address arrives: `no Wi-Fi` for up to two minutes on a box that was online. Now `/status` and `/system` carry `wifi_up` from `_wlan_ip()` (a kernel route lookup, no packet, microseconds); a change drops the snapshot (`_wifi_up_now`), the ip watchdog feeds it every 15 s while the screen is dark, the screen folds it into the icon row like `bt_connected` and asks for a fresh `/system` when it changes. An older daemon (no key) reads the snapshot as before; a hotspot is still not `on a network`. **Bluetooth mark — not changed:** it is live (1–2 s) while the speaker is the active output; on the built-in speaker `/status` deliberately does not probe the transport (`tests/status_bt_probe_local.py`: it hammered a wedged controller) and the mark follows `/system`'s 30 s poll — owner's call whether a slower probe (say every 5 s) is wanted there. | `tests/status_wifi_up.py`. **Not tried on the box.** |
| AM-166 | **The Bluetooth mark follows the speaker on the built-in output too — cheaply (owner: `gjør det billig`).** There `/status` sent no `bt_connected` at all (the 1/s probe forked bluealsa-aplay against a controller that might be wedged) and the mark waited for `/system`'s 30 s poll: headphones switched on while the box played on its own speaker showed as gone for half a minute. `_bt_icon_idle()` now takes ONE look per `BT_ICON_IDLE_S` (5 s; `VIBB_BT_ICON_IDLE_S`, 0 = off), only while somebody polls `/status` (a lit screen), and only on the D-Bus backend, where a look is one read from bluetoothd — no fork, nothing on the air. On the cli backend the field is still omitted. The active-output case (1/s) is unchanged. | `tests/status_bt_probe_local.py` 1 / 1b (twenty polls = one look). **Not tried on the box.** |
| AM-167 | **Capture only: does the OLD list play before the new one?** Owner 2026-12-04: paused one Spotify list, started another, and half a second of the first came out. Two things could do it and the journal cannot tell them apart: Soloist resuming the item it still holds before it switches context, or audio left in the output buffer below Soloist. A start with a bookmark is shrouded (silent either way); a start from the top is not. The timing line (AM-155) gains `the OLD item played 0.45s first (AUDIBLE: no shroud)` when, between `play uri=<new>` and the new list's first `track_changed`, Soloist reported `playing` while it still held another list's item (event arrival times are now kept, `evtimes`). No such text on a start that sounded wrong = the buffer below Soloist. Seen in the same journal, not what the owner described: a start from the top on a fresh Soloist goes to volume 100 for an instant before the hold puts it back (20:57:30, `engine 55 -> 100 … put back to 55`). The fix waits for the line. | `tests/soloist_play_timing.py` 2b. **Waiting for the line from the box.** |
| AM-168 | **Capture only: what a `stalled` dwell saw.** The Zero 2026-12-04 20:57, after AM-157: the walk back reached all 8 rows of `…033EAAb…` and both missing episodes ended `stalled` (9–13 s each) — and the owner confirms both play at once when picked. So the episodes are fine and the dwell's verdict is not: it waits for the WHOLE file (`WARM_FILL` × duration × `WARM_MIN_KBPS`) and gives up after `WARM_STALL_S` (5 s) without growth. Suspicion: Soloist fetches a three-minute track whole in two seconds but only the first stretch of a half-hour episode, the rest as it is played; the seven `warmed` episodes are the ones already heard. One line per stall now says it: `warm: <uri>: stall: 6.2 of 18.4 MB needed (30 min item), grew for 4s, waited 9s — no growth for 5s`. Then the choice: count `the start is here` as enough for long items (starts at once, the rest streams; the show stops reading `partial`), or step through the item to fetch it whole (only worth it if Spotify plays offline at all — untested). | `tests/soloist_dwell_stall.py`. **Waiting for the line from the box.** |
| AM-169 | **One wait for a pick.** A pick arms the loading box (AM-135) and the blue `Spotify starter / vent litt` card (AM-131), and the card was drawn INSTEAD of the dots while the engine reported `starting` — right after a warm pass or an output switch the engine restarts, so a pick showed the card for a second or two and then the dots: two boxes in a row for one wait (owner 2026-12-04). While the loading box is up (`load_until`), `_spotify_overlay` now draws no `starting` card. The card remains what a play/pause press gets (no loading box there) and what is left when the dots have given up (`LOADING_MAX_S` 25 s < `SPOT_WAIT_S` 35 s); the red refusal still outranks both. | `tests/ui_one_wait_box.py`; real-code renders sent to the owner. **Not tried on the box.** |
| AM-170 | **The box's own ETag is `current`, 304 or not.** The Zero, 2026-12-04: the button installed 2.0.0.5 at 20:56:19 (etag `"ae7ea61c…"`, 13534821 bytes); the timer run at 21:12:02 logged `new build: etag "ae7ea61c…" 13534821 bytes` and skipped it only because 89 days were left. `check()` trusts the CDN to answer `If-None-Match` with a 304; here it sent the object (or the state file no longer held the etag — the journal could not say). Now a build whose ETag equals the stored one is treated as current when the binary is there (`the CDN sent the build this box already has, not a 304 — current`; `--force` still fetches), and the `new build` line names the installed etag, so the next occurrence says which of the two it was. Without this AM-163 would stage 13 MB a week of the build the box already runs. **Same journal, for the record:** (1) after the build change every ledger was reset by design and each list re-verified row by row (45 rows in 2.5 min, all `cached`); (2) the two Kokosbananas episodes that `stalled` at 20:57 read `cached` at 21:08 after the owner had played them — consistent with AM-168's suspicion (the start of a long item is there, so nothing new is fetched in `WARM_SETTLE_S`; `cached` is then not proof of a whole file); (3) `spotify:show:5VDiAI…` — `done (2 warmed)` on 1.4.0.23 at 20:57 — answered `no track` at 21:08:59 and `start of 1 rows`, current item empty, `partial (0 warmed)` at 21:23 on 2.0.0.5: open, the owner is asked whether the tile still plays. | `tests/soloist_updater.py` 7c. |
| AM-171 | **A library save costs what the save can have changed.** The Zero, 2026-12-04 21:22: two edits in the phone app three seconds apart (one of them `resume` → `from start`) ran two FULL rounds back to back — 47 feed checks and a Soloist restart for the warm pass, twice. Two causes. (1) Every save is followed by a `SYNC_SETTLE_S` quiet wait before the round starts — except the first wake after a daemon start (install.sh had just restarted it): the round began in the same second, and the second edit bought another. The first wake now settles like the others. (2) A save always meant the whole library. Now a round reached by a save is a SAVE ROUND: only the entries that are new or have another cache setting than the last round saw (`_changed`), plus what playback left unfinished (not recorded as seen until it is done); none → `library saved — nothing new to fetch`. The profile sync, the Spotify art check and the pruning still run (cheap, and a save can add or remove entries). The FULL round keeps its own clock: `_wait_next_round` takes the deadline and says whether the time came or a save ended it; a save round neither stamps `last-sweep` nor pushes the deadline out. What the last round saw is kept in `sweep-synced.json`, so the first save after a restart is not a full round either (unknown history = full). `wake_sync(full=True)` asks for the whole library — the Storytel login uses it (the shelf's books are old entries that only now can be fetched). New episodes of existing podcasts arrive with the 6-hourly round, as before. | `tests/sweep_new_first.py` 1–7 (rewritten: a save round is the new entry only). **Not tried on the box.** |
| AM-172 | **A Spotify list that never arrives is parked, not asked for at every round.** AM-170's open point (3) is answered: `spotify:show:5VDiAI…` is an audiobook the account has no access to (owner) — `no track`, then `partial (0 warmed)`, is Spotify's honest answer, not a 2.0.0.5 regression. But the sweep said `stays due` every time, and each round restarted the Spotify engine twice and waited 15 s for it (taking a paused session along, AM-64) for something that can never come. The same failing result (`no track` / `partial` / `stalled`) `WARM_STRIKES` (3) rounds in a row now parks the list for `WARM_PARK_S` (7 days): the sweep's due check skips it; then one try, and another park if it fails again. `done` forgets the strikes; a pass playback aborted, or one the item budget cut short, is not a strike; another kind of failure starts the count over; removing the entry or turning its cache off forgets it, so turning the cache back on asks at once. State in `warm-strikes.json`. The tile itself is untouched — it still looks playable on the box. | `tests/warm_unplayable_park.py`. **Not tried on the box.** |
| AM-173 | **The loading box stays while a Spotify start is still silent.** Owner 2026-12-05: nothing on the screen while Soloist skips to the bookmarked row. AM-158 held the engine's clock at 0 under the shroud, but the box had left before the engine was asked: until the loaded track changes, the daemon's `/status` presents the tapped list by INTENT (`spot_pending`: `playing`, position = the bookmark), and the screen's rule "playing and position > 0 = it sounds" ended the box on the first poll — for exactly the lists that walk (a bookmark past 0:00). `/status` now says `starting` (the word the Sonos start uses, AM-147) for (a) that intent card — not when the engine already plays the pick's bookmarked track un-shrouded, the same list picked again; (b) a spawned start with nothing loaded yet, for `SPOT_START_FLAG_S` (30 s): play/pause that had to replay a list the engine lost to a warm pass; (c) soloistd's shroud, which `/status` of the sidecar now carries as `starting` (read from the fresh answer, never the held card). `ui.py` `_loading_overlay`: while the daemon's own status says `starting` the dots are up — also past `LOADING_MAX_S`, also with no pick made on this screen (play/pause, the phone app, a Sonos start from the app) — bounded by `STARTING_MAX_S` (60 s). No new graphics: the AM-135 box. | `tests/loading_box_starting.py`; `soloist_shroud_clock.py` 4 widened. **Not tried on the box.** |
| AM-174 | **The phone app's library is one row per entry, with covers fetched once.** Owner 2026-12-06: the library tab is messy; mockup A of three chosen (https://claude.ai/artifact/WwFy6HDHtzURFJEUs1634T). A row was the raw link, four selects and two buttons (three lines on a phone), and the four ways to add sat below the whole library. Now: cover, name, one line (`entryMeta`: the kind and what was chosen — not how much is on the box, the app is not told that); a tap opens the entry's sheet (`openEntry`) with play, **rename** (new), category, order (not for Spotify), resume / from start and offline as two-way buttons or a select, the link, remove — each choice still saves at once through `saveLibrary`. Categories fold (per phone, `vibb.lib.folded`; a followed one starts folded); the category's name opens its sheet (picture, unfollow). One `Add` button opens a sheet: the link form first, then own audio / Storytel / follow as panes — the same forms and ids, moved. An uploaded collection gets `Add to library`, which fills the link form. Sheets are plain overlays, not `<dialog>` (top layer would cover the toast). **Covers:** `/library` already carried `image` (the box's own <= 300 px files); the app ignored it. `library_with_covers` now adds `image_v` (mtime) for entry covers and section logos, and `GET /artwork?..&v=` answers `max-age=31536000, immutable` (was one hour, no ETag, so everything came again whole; the logos had `Date.now()` in the address and came again at every look). `artSrc` shows only files the box serves — a cover known only as an internet address gets the glyph, never a 3000 px original over mobile data; `loading=lazy`. `[hidden]` is enforced only inside the library tab and the sheets. Not built: download status per row, name from a pasted link. | `tests/pwa_library_rows.py`; `spotify_from_start.py` 4 moved to the sheet; `pwa_i18n.py` green (11 dead keys dropped). Seen in headless Chromium at 390 px against a stand-in box (7 cover fetches on the first visit, 0 on the second, no console errors). **Not tried on a phone or the box.** |

**Fixed tonight, ahead of 4d, because they are live bugs:** AM-69's `RUN_DIR`/`VIBB_RUN` (the sidecar never saw `poweroff-imminent`), AM-72's `self.build` reset (D1 re-warm key), AM-74's `cached` count (the PWA picker's "still filling").

## A. Topology: system-wide PipeWire + WirePlumber

> **[QA-2: AM-1, AM-2, AM-3, AM-4, AM-5]** — see the amendments table above; where this section's text conflicts, the amendment wins.

**Decision: system-wide, three hand-written units, one socket, no user session.** Justification against SEVERE-4 / QA Q1:

- vibbd is root with no `User=` (`pi/install.sh:1154-1158`) and spawns `player.py` → mpv with inherited env (`pi/daemon.py:789`, `pi/player.py:545`); go-librespot is `User=$RUN_USER` (`pi/install.sh:542`); soloistd will be `$RUN_USER`. A lingering `user@<uid>` session starts after logind, i.e. ~10-20 s later than `bluetooth.service`, which is exactly the SEVERE-5 regression; and a system unit cannot `After=` a user unit, so `vibb-bt-reconnect.service` (`pi/install.sh:626-641`) could never be ordered behind the endpoint owner. System-wide gives one socket, root ordering control, and the "unsupported configuration" cost is three unit files — install.sh already owns eight.
- No `restore-*` state problem in system mode because restore is disabled (B.3) and WirePlumber gets an explicit `XDG_STATE_HOME`.

### Units (written by install.sh under `VIBB_AUDIO_STACK=pipewire`)

`/etc/systemd/system/pipewire.socket`
```ini
[Unit]
Description=Vibb PipeWire (system) socket
[Socket]
Priority=6
ListenStream=/run/pipewire/pipewire-0
SocketUser=pipewire
SocketGroup=audio
SocketMode=0660
[Install]
WantedBy=sockets.target
```

`/etc/systemd/system/pipewire.service`
```ini
[Unit]
Description=Vibb PipeWire (system-wide, owns the I2S HAT + BT A2DP)
Requires=pipewire.socket
After=pipewire.socket
[Service]
Type=simple
User=pipewire
Group=audio
SupplementaryGroups=bluetooth
RuntimeDirectory=pipewire
RuntimeDirectoryMode=0750
Environment=PIPEWIRE_RUNTIME_DIR=/run/pipewire
Environment=PIPEWIRE_CONFIG_DIR=/etc/pipewire
Environment=HOME=/var/lib/vibb/pipewire
StateDirectory=vibb/pipewire
ExecStart=/usr/bin/pipewire
Nice=-11
# RT: deliberately NOT granted (Q13). Escalation = add LimitRTPRIO=95 here.
LimitMEMLOCK=64M
Restart=on-failure
RestartSec=2
[Install]
WantedBy=multi-user.target
Also=pipewire.socket
```

`/etc/systemd/system/wireplumber.service`
```ini
[Unit]
Description=Vibb WirePlumber (system-wide session manager, bluez5 + alsa only)
Requires=pipewire.service dbus.service
After=pipewire.service dbus.service
[Service]
Type=simple
User=pipewire
Group=audio
SupplementaryGroups=bluetooth
Environment=PIPEWIRE_RUNTIME_DIR=/run/pipewire
Environment=XDG_STATE_HOME=/var/lib/vibb/wireplumber
Environment=XDG_CONFIG_HOME=/etc/vibb/wp-empty-config
Environment=HOME=/var/lib/vibb/wireplumber
StateDirectory=vibb/wireplumber
ExecStart=/usr/bin/wireplumber
Nice=-11
Restart=on-failure
RestartSec=2
[Install]
WantedBy=multi-user.target
```

User: `useradd -r -M -d /var/lib/vibb/pipewire -s /usr/sbin/nologin -g audio -G bluetooth pipewire`. Group `bluetooth` is the same reason install.sh gives `$RUN_USER` that group (`pi/install.sh:437`): BlueZ's D-Bus policy. **(verify on bench: `busctl --system --user pipewire call org.bluez / org.freedesktop.DBus.ObjectManager GetManagedObjects` succeeds; on Debian the default-context policy already allows `send_destination=org.bluez`, so this is belt.)**

### Env plumbing (who reaches the socket, and how)

Three layers so that no client class can be "the one that was missed" (prior §3.5):

1. **The pcm carries the socket** — pipewire-alsa's `type pipewire` pcm takes a `server` key **(verify on bench: key name `server` in `pcm_pipewire.c`)**. `vibb_bt`/`vibb_local` in `/etc/asound.conf` name `/run/pipewire/pipewire-0` explicitly. This covers root mpv, `$RUN_USER` go-librespot (`audio_backend: alsa`, `pi/install.sh:268`), `aplay -D vibb_bt` in `pi/play.sh:99`, and any extra — with **zero** env.
2. **Native clients** (soloist, `pw-dump`, `pw-cat`, `wpctl`): `/etc/pipewire/client.conf.d/10-vibb.conf` with `context.properties = { remote.name = "/run/pipewire/pipewire-0" }` **(verify on bench: absolute path accepted as `remote.name`; fallback is `PIPEWIRE_REMOTE=/run/pipewire/pipewire-0`)**.
3. **Belt:** `Environment=PIPEWIRE_RUNTIME_DIR=/run/pipewire` added to `vibb-daemon.service` (inherited by player.py → mpv → pw-dump forks), `go-librespot.service`, `vibb-soloistd.service`. The self-test (B.6) asserts `pw-dump` works from vibbd's own environment.

Permissions: root bypasses; `$RUN_USER` is already in `audio` (`pi/install.sh:437`); the socket is `audio:0660`, `/run/pipewire` is `pipewire:audio 0750`.

### RT (Q13)

**No realtime in Phase 2.** The `pipewire.service` unit grants no `LimitRTPRIO`, there is no rtkit on the box, so the distro's `libpipewire-module-rt` (loaded `ifexists nofail`) degrades to a warning; `Nice=-11` on the unit gives the same scheduling class bluealsa has today (SCHED_OTHER). This holds the open scheduling variable (C13) as still as possible. B6's xrun count under the 25 s scan barrage is the decision input: if xruns > 2× the bluealsa baseline, the escalation is one line (`LimitRTPRIO=95` + `LimitRTTIME=200000`), re-measured as B6-RT. Both numbers go in the bench note.

### pipewire-pulse (Q12)

**Deliberately absent.** Packages installed: `pipewire pipewire-bin pipewire-alsa wireplumber libspa-0.2-bluetooth` with `--no-install-recommends` (`pi/install.sh:130`), never the `pipewire-audio`/`pipewire-pulse` metapackages. Consequence: Soloist's documented "falls back to PulseAudio" path has no server to fall back to, so a broken PipeWire target fails closed (B9). `pactl`/`paplay` are not on the box; `bench/pipewire_shim_rig.sh pulse` stays bench-only.

### Boot ordering (SEVERE-5, I5)

The endpoint owner is WirePlumber. To keep the A2DP endpoint as early as bluealsa's (which was `After=bluetooth.service` and up ~1 s after bluetoothd), the design orders **bluetoothd after WirePlumber**, not the reverse:

`/etc/systemd/system/bluetooth.service.d/vibb-after-wp.conf`
```ini
[Unit]
After=wireplumber.service
```
Ordering only (no `Requires=`): a failed WirePlumber never blocks bluetoothd. The rfkill drop-in (`pi/install.sh:446-453`) is untouched and still runs as bluetoothd's `ExecStartPre`. Cost: bluetoothd starts ~2-4 s later than today (WirePlumber's init on a Zero 2 W) — still an order of magnitude inside the 25-40 s deafness the rfkill fix removed. Benefit: I5 holds *by construction* — the radio never listens without an endpoint, so `boot_fails` (`pi/btwatchd.py:121-123`, `:707-724`) cannot burn on "endpoint not yet registered". `vibb-bt-reconnect.service` `After=` becomes `bluetooth.service wireplumber.service` (replacing `bluealsa.service bluealsad.service`, `pi/install.sh:629`). `pipewire.socket` is at `sockets.target`, so any client that connects before `pipewire.service` is up simply queues. vibbd stays unordered at basic.target (`pi/install.sh:1146-1152`); vibb-ui keeps `DefaultDependencies=no`. B1 measures the time-to-transport delta; PASS is baseline + 5 s.

---

## B. WirePlumber policy as code

> **[QA-2: AM-6, AM-7 (failure action replaced), AM-8, AM-9]** — see the amendments table above; where this section's text conflicts, the amendment wins.

**Decision (Q7): a custom whitelist profile PLUS explicit settings PLUS per-stream properties.** Three independent layers because the safety property is enforced by config in someone else's package (BLOCKER-1): a profile that never loads the "find another sink" hooks; settings that turn moving/following off even if a future package re-enables the hooks; and stream properties that tell the linking policy "never fall back, never reconnect" even if both of the above drift. The self-test (B.6) asserts the *behaviour*, not the file.

One fragment, `/etc/wireplumber/wireplumber.conf.d/50-vibb.conf` (WirePlumber 0.5 SPA-JSON):

```
# --- 1. profile: load only what a two-sink appliance needs ------------------
wireplumber.profiles = {
  main = {
    hardware.audio                 = required
    hardware.bluetooth             = required
    monitor.alsa                   = required
    monitor.bluez                  = required
    policy.linking.standard        = required   # find-defined-target + link
    policy.device.profile          = required   # picks the a2dp-sink profile
    support.settings               = required
    support.dbus                   = required
    # never in system mode / never on this box
    monitor.alsa.reserve-device    = disabled   # session-bus ReserveDevice1
    monitor.bluez.seat-monitoring  = disabled   # logind seats
    monitor.alsa-midi              = disabled
    monitor.bluez-midi             = disabled
    monitor.libcamera              = disabled
    monitor.v4l2                   = disabled
    hardware.video-capture         = disabled
    # the opinions (verify component names on bench: `wireplumber --list-components`
    # or /usr/share/wireplumber/wireplumber.conf 'wireplumber.components')
    policy.default-nodes           = disabled   # no default-sink election
    node.stream.restore            = disabled   # restore-stream
    device.restore                 = disabled   # restore-device (profiles/routes)
    policy.linking.role-based      = disabled
  }
}

# --- 2. settings belt (verify names: `wpctl settings`) ----------------------
wireplumber.settings = {
  linking.allow-moving-streams            = false
  linking.follow-default-target           = false
  node.stream.restore-props               = false
  node.stream.restore-target              = false
  device.restore-profile                  = false
  device.restore-routes                   = false
  bluetooth.autoswitch-to-headset-profile = false
  bluetooth.use-persistent-storage        = false
}

# --- 3. bluez monitor pins (NEW-4, I8) --------------------------------------
monitor.bluez.properties = {
  bluez5.roles              = [ a2dp_source ]   # host = A2DP SOURCE (feeds a headset)
                                                # (verify host-centric naming: B11 must show
                                                # bluez_output.* nodes and NO 0000110b endpoint)
  bluez5.codecs             = [ sbc ]
  bluez5.enable-sbc-xq      = false
  bluez5.enable-msbc        = false
  bluez5.enable-hw-volume   = false             # 0.5 form may be `bluez5.hw-volume = []` (verify)
  bluez5.dummy-avrcp-player = false             # vibb-mpris is the ONLY MediaPlayer1 (J)
  bluez5.default.rate       = 44100             # same SBC rate as bluealsa today (verify key)
  # bluez5.auto-connect deliberately ABSENT: btwatchd owns every page (verify default = off)
}
monitor.bluez.rules = [
  { matches = [ { node.name = "~bluez_output.*" } ]
    actions = { update-props = {
      session.suspend-timeout-seconds = 120   # replaces --keep-alive=120 (SEVERE-1, I7)
      node.pause-on-idle              = true
    } } }
  { matches = [ { device.name = "~bluez_card.*" } ]
    actions = { update-props = {
      bluez5.autoswitch-profile = false
    } } }
]

# --- 4. HAT ---------------------------------------------------------------
monitor.alsa.rules = [
  { matches = [ { node.name = "~alsa_output.*" } ]
    actions = { update-props = {
      session.suspend-timeout-seconds = 5     # default; fast release for extras' raw hw: (Q9)
      api.alsa.soft-mixer             = true  # MAX98357A has no mixer; gain stays a 1.0 constant
      node.pause-on-idle              = true
    } } }
]
```

`/etc/pipewire/pipewire.conf.d/10-vibb.conf` (server side; the distro `pipewire.conf` stays the base):
```
context.properties = {
  default.clock.rate          = 44100    # mpv pins 44100 (player.py:134); go-librespot is 44100;
  default.clock.allowed-rates = [ 44100 48000 ]  # SBC at 44100 = zero graph resamplers
  default.clock.quantum       = 2048     # ~46 ms: fewer wakeups; no low-latency need on this box
  default.clock.min-quantum   = 1024
  default.clock.max-quantum   = 4096
  mem.allow-mlock             = false
  log.level                   = 2
}
context.objects = [
  # the warming sink for soloistd (PLAN-soloistd "Silence done properly") — always present,
  # costs nothing suspended, and is the null target the self-test uses (B.6)
  { factory = adapter
    args = { factory.name = support.null-audio-sink  node.name = "vibb_null"
             media.class = "Audio/Sink"  audio.position = [ FL FR ]
             monitor.channel-volumes = false  node.passive = true } }
]
```

`/etc/pipewire/client.conf.d/10-vibb.conf` (every libpipewire client on the box, including pipewire-alsa's plugin and soloist) — **this is how Q3 is answered**:
```
context.properties = { remote.name = "/run/pipewire/pipewire-0"  mem.allow-mlock = false  log.level = 1 }
stream.properties = {
  node.dont-reconnect = true    # target vanished -> stream destroyed, client gets an ERROR (E)
  node.dont-fallback  = true    # target absent at open -> error, never "some other sink"
  node.autoconnect    = true
}
```
**(verify on bench: `pw_stream_new_full` applies `stream.properties` from the client config to pipewire-alsa streams — B2 asserts it via `pw-dump` showing both props on the mpv stream.)** Belt for soloist only: `Environment=PIPEWIRE_PROPS={ node.dont-reconnect=true node.dont-fallback=true }` in `vibb-soloistd.service`.

Per-client target (`target.object`): comes from the pcm's `playback_node` for mpv and go-librespot (C), from `--pipewire-device` for soloist (I). Nothing in vibb ever sets a default sink; `wpctl status`'s "default" is meaningless on this box and the self-test asserts that changing it moves nothing.

### Suspend semantics (SEVERE-1, I7, Q9)

120 s on `bluez_output.*` only. Mechanism parity: bluealsa's `--keep-alive` (`pi/install.sh:475-522`) delays the transport Release after the last PCM close; PipeWire's node suspend triggers the same `MediaTransport1.Release` → AVDTP Suspend. B4 counts the PDUs. The HAT stays at 5 s: there is no transport to renegotiate, a running-but-silent I2S node keeps the MAX98357A's SD_MODE awake (battery), and `pi/extra.sh:72` frees the ALSA device by stopping go-librespot — under PipeWire the holder is `pipewire.service`, so `extra.sh --run` additionally stops `wireplumber pipewire.service pipewire.socket` in pipewire mode and the restore set gains them (H). One divergence accepted: a mpv **paused** > 120 s suspends the node today's bluealsa would hold (open PCM = held transport); the resume costs one AVDTP Start, no chime on the JBL class. Listed in N.

### The policy self-test (I10, Q11)

`pi/vibb/audio.py: policy_selftest() -> {"safety": [..], "rf": [..], "down": bool}`, stdlib, forks `pw-dump`, `wpctl settings`, `pw-cli`, `pw-cat`. Runs (a) in a daemon thread at vibbd start, after `/run/pipewire/pipewire-0` accepts a connection (≤60 s wait), (b) after every `bt.py recover()` run, (c) on `POST /audio/selftest`. Verdict is written to `/run/vibb-audio-policy` (JSON, mtime) and surfaced as `/status.audio_policy` (`ok` | `fail-safety` | `fail-rf` | `down`) plus a screen line and a journal line per failed assertion. What it asserts, **behaviourally** (I2):

SAFETY class (any failure → `fail-safety`):
1. `pw-cat --playback --target vibb_selftest_missing /dev/zero`-style probe with a target that does not exist ends with the stream **not linked to any sink** and gone within 2 s (`pw-dump` shows no `PipeWire:Interface:Link` whose output is that client node).
2. `pw-cli create-node adapter { factory.name=support.null-audio-sink node.name=vibb_selftest_sink media.class=Audio/Sink }`, start a 4 s silent `pw-cat --target vibb_selftest_sink`, `pw-cli destroy <sink id>` at 1 s: the stream is destroyed (dont-reconnect) and **no link appears to `bluez_output.*`, `alsa_output.*` or `vibb_null`**.
3. `pw-metadata 0 default.audio.sink` set to `vibb_null` then restored: the live stream from (2)'s sibling (a second probe pinned to `vibb_null`) did not move (`linking.follow-default-target`).
4. `wpctl settings`: `linking.allow-moving-streams=false`, `linking.follow-default-target=false`, `node.stream.restore-target=false`, `node.stream.restore-props=false`.
5. The HAT sink node (if present) reports channel volumes 1.0 and `mute=false` (I8); no `restore-stream` metadata object exists.
6. `pw-dump` from vibbd's own env works (the env plumbing itself).

RF class (`fail-rf`, warn only): `api.bluez5.codec == "sbc"` and no `sbc_xq` on any present bluez node; no `bluez_input.*`/HFP nodes and no MediaPlayer1 other than `/org/vibb/mpris` under org.bluez (`busctl`); `session.suspend-timeout-seconds == 120` on bluez nodes; `bluez5.roles` visible on the monitor object **(verify where 0.5 exposes monitor props; fallback: hash the conf fragment against the installed one)**.

**Failure action (Q11): refuse the LOCAL landing only, keep BT working, be loud.** Reasoning: every safety-class drift is a *HAT* hazard (uncontrolled landing, uncontrolled gain); BT playback into the chosen speaker under a drifted policy is at worst silence, which is the failure the owner already chose (`pi/daemon.py:4880-4885`, `pi/btwatchd.py:729-739`). Refusing all playback would make the box dead at bedtime (the bedtime rule, `docs/PLAN-soloistd.md` "never a silent dead box"); warn-only leaves the blast path open. So `set_output("local", ...)` and `ORCH.play()` with `current_output()=="local"` return the closed refusal shape `{"error": "audio-policy-failed"}` while `fail-safety` stands; the popup text says so in one Norwegian line; BT is untouched. A local-only box (no `MAC_FILE`) has no BT to fall back to — it gets the same refusal, because the alternative is exactly the uncapped-HAT hazard the test detected; the fix is one `install.sh` re-run, and B8 proves each drift is caught at the next boot. `fail-rf` refuses nothing. `down` (no socket) makes `audio_ready()` false for both outputs — today's "device absent" semantics, popup, no heal budget burnt (NEW-3, see D).

---

## C. Node naming + the `OUTPUT_PCMS` seam (Q2, Q5, NEW-5, SEVERE-3)

> **[QA-2: AM-10]** — see the amendments table above; where this section's text conflicts, the amendment wins.

**Decision (Q2), per client:**
- **mpv: pipewire-alsa pcm.** `--ao=alsa --audio-device=alsa/vibb_bt|vibb_local` unchanged (`pi/player.py:130,144`); the live retarget `mpv_ipc(["set_property","audio-device", f"alsa/{pcm}"])` unchanged (`pi/daemon.py:1739, :1791`); deferred-switch refusal unchanged (`:1780-1787`); `tests/mpv_launch_flags.py:29,36` keep passing *and keep meaning something* (the pcm IS the route).
- **go-librespot: pipewire-alsa pcm.** `audio_backend: alsa`, `audio_device: vibb_bt` (`pi/install.sh:268-269`) unchanged; `reopen_go_output` (`pi/vibb/output.py:139-155`) and `_go_output_rebuild` (`pi/daemon.py:4945-5013`) unchanged; the fork's v0.1.5 `snd_config_update_free_global` on every PCM open (`pi/install.sh:153-157`) is exactly what makes a rewritten `playback_node` take effect on the live reopen. Whether the fork has a pulse/pipewire backend is **OPEN and irrelevant** to this design — nothing consumes it.
- **soloist: native** `--pipewire-device <node.name>` (only option; no ALSA). soloistd resolves the name through the same resolver as `_route_alsa` (I).

`OUTPUT_PCMS` (`pi/vibb/output.py:14-15`), `output.json`'s `pcm` field (`pi/daemon.py:1759-1761`), `output_pcm()` (`pi/player.py:82-89`) and `local_volume`'s `pcm == OUTPUT_PCMS["local"]` test (`pi/vibb/output.py:39`) all survive literally.

### The pcm template under pipewire (written by `bt.py:_route_alsa`)

```
# Managed by vibb (bt.py) — stack: pipewire
# bt speaker 2C:FD:B3:FA:DA:04  (colon MAC kept for the idempotence check)
pcm.vibb_bt {
    type pipewire
    server "/run/pipewire/pipewire-0"
    playback_node "bluez_output.2C_FD_B3_FA_DA_04.1"     # DISCOVERED from the graph, never composed
    hint.description "vibb: BT speaker"
}
pcm.vibb_local {
    type pipewire
    server "/run/pipewire/pipewire-0"
    playback_node "alsa_output.platform-soc_sound.stereo-fallback"   # DISCOVERED (hifiberry card)
    hint.description "vibb: built-in speaker"
}
```
**(verify on bench: `playback_node` populates `target.object` in 1.4's plugin; whether `server` is honoured; the exact HAT node name.)**

### `_route_alsa` replacement (Q5, NEW-5, I12)

`pi/vibb/bt.py:430-483` keeps its shape; the body branches on `audio.stack()`:

```python
def _route_alsa(mac):
    from vibb import audio
    if audio.stack() == "pipewire":
        bt_node, local_node = audio.resolve_route(mac, tries=10, delay=1.0)  # forks pw-dump ≤10×
        text = audio.asound_text(mac, bt_node, local_node)
        if bt_node is None:
            log("no bluez sink node for %s yet — route not rewritten" % mac); return
    else:
        text = _bluealsa_asound_text(mac)                    # today's template, verbatim
    try:
        with open(ASOUND) as f:
            cur = f.read()
        if mac in cur and (audio.stack() != "pipewire" or bt_node in cur):
            return                                            # idempotent: MAC AND node unchanged
    except OSError:
        pass
    ... tmp + fsync + os.replace exactly as today (:442-463) ...
    ... reopen/restart go-librespot exactly as today (:465-482) ...
```

Discovery (`pi/vibb/audio.py`): `find_bt_sink(mac, dump)` = the `PipeWire:Interface:Node` whose `info.props["media.class"] == "Audio/Sink"` and `props["api.bluez5.address"].upper() == mac.upper()` → returns `props["node.name"]`. `find_local_sink(dump)` = the `Audio/Sink` node whose `alsa.card_name`/`api.alsa.card.name` contains `hifiberry` **(verify prop key on bench; `/proc/asound/cards` says `sndrpihifiberry`)**. Both shapes QA named (`.1` vs `.a2dp-sink`) and any future suffix are handled because the name is *read*, not built. The colon MAC stays in the file as a comment so `:433-436` and `tests/bt_state_fsync.py:44,47-48` keep their semantics; a node-name change (package upgrade) rewrites once, which is correct — that is a real route change.

When `_route_alsa` runs: (1) `bt.py connect()` after the transport wait (`pi/vibb/bt.py:396-398`), as today; (2) **new**: on btwatchd's announce, `set_output("bt", fallback=True)` calls `audio.ensure_bt_route(mac)` before the deferred apply (`pi/daemon.py:1732-1756`) — cheap because it reads the file first and forks `pw-dump` only when the MAC or node is missing (once per connect, never per second).

### What a pcm does when its node is absent, and the re-established invariant

With `node.dont-fallback=true` an open against an absent `playback_node` **fails** (stream error at connect → `snd_pcm_open`/first write returns an error in the plugin **(verify errno on B2)**). That is today's semantics for a bluealsa pcm with no transport (open fails) — so `set_output`'s "NEVER point a live mpv at a device with no transport" guard (`pi/daemon.py:1780-1787`, `:1823-1830`) keeps working unchanged, gated by `_bt_transport_ready()` (D). The ms-scale gap between MediaTransport1 appearing and the node appearing is closed by gating the *announce* (btwatchd) and the *spawn* paths on node presence (D), not the 1/s readers.

---

## D. Gate replacement (BLOCKER-3, Q4, I6)

> **[QA-2: AM-9, AM-11, AM-12]** — see the amendments table above; where this section's text conflicts, the amendment wins.

### `a2dp_pcm_present(mac)` → `org.bluez.MediaTransport1` (Phase 0, stack-neutral)

Same signature, same call sites, same fallback ladder (`pi/vibb/btbus.py:372-379`). New D-Bus body replacing `:593-603`:

```python
_A2DP_SOURCE_UUID = "0000110a-0000-1000-8000-00805f9b34fb"   # the HOST's endpoint role

def _dbus_a2dp_pcm_present(mac):
    """A MediaTransport1 for dev_<MAC> whose local endpoint is A2DP Source
    (state idle|pending|active all count) = the peer accepted our
    SetConfiguration. Backend-neutral: BlueZ creates it whoever owns the
    endpoint (bluealsa today, PipeWire tomorrow). A 0000110b transport
    (a phone streaming INTO the box) must never count."""
    frag = "/dev_" + mac.upper().replace(":", "_") + "/"
    for path, ifaces in _managed(_BLUEZ, "/").items():
        tr = ifaces.get("org.bluez.MediaTransport1")
        if tr is None or frag not in str(path):
            continue
        if str(tr.get("UUID", "")).lower() == _A2DP_SOURCE_UUID:
            return True
    return False
```
`_managed(_BLUEZ, "/")` is the existing ObjectManager read at the BlueZ root (the fake exports it at `/`, `tests/fake_bluezd.py:517`). CLI fallback (`:382-384`): under `stack()=="bluealsa"` keep `bluealsa-aplay -L`; under pipewire use `busctl --system --json=short call org.bluez / org.freedesktop.DBus.ObjectManager GetManagedObjects` and apply the same filter with `json` (busctl is systemd, always present). Phase 0 ships it in **shadow mode** first: return the bluealsa answer, log `bt gate: transport=%s pcm=%s` on disagreement (rate-limited 1/min), one week on the box; then flip. The prior architect's timing caveat (bluealsa PCM ≈ hundreds of ms after the transport) is measured, not assumed.

`fake_bluezd.py` extension (additive, `:46-47` frozen contract): `TRANSPORTS = {}`; `BluezRoot.GetManagedObjects` also exports `/org/bluez/hci0/dev_<MAC>/sep1/fd0` → `{"org.bluez.MediaTransport1": {"Device": path, "UUID": uuid, "State": state, "Codec": 0}}`; new Mock methods `SetTransport(mac, uuid, state)` and `DropTransport(mac)`; **`SetPcm(mac, True)` also creates an `0000110a` transport** so `bt_parity.py`, `bt_avdtp_refusal.py`, `bt_play_kick.py`, `status_bt_probe_local.py`, `bt_output_policy.py` run unchanged. New case in `tests/bt_transport_gate.py`: only a `0000110b` transport → `False`.

### The second predicate: `sink_ready(output, mac=None)` (node presence)

**Needed, fork-per-call, only at spawn/retarget points.** Reasoning: the long-lived `pw-dump -m` watcher is a child + reader thread + supervision inside vibbd for a predicate polled ≤0.2/s; a fork of `pw-dump` on a two-sink graph is ~30-60 ms on a Zero 2 W and sits on paths that already wait seconds for the radio (`pi/player.py:536-538`). 1/s readers never call it.

Implementation (`pi/vibb/audio.py`):
```python
def pw_dump(timeout=3.0) -> list          # subprocess ["pw-dump"], json.loads; [] on any failure
def server_up() -> bool                    # socket exists and pw_dump() != []
def sink_ready(output, mac=None) -> bool   # "bt": find_bt_sink(mac) is not None
                                           # "local": find_local_sink() is not None
```

Call-site map (the 8 + 3):

| Site | Predicate under pipewire |
|---|---|
| `/status` icon `pi/daemon.py:3006` (1/s) | `_bt_transport_ready()` = D-Bus only |
| `_bt_wait_state` `:5104`, `_bt_wait_advance` `:5056`, `_kick_bt_connect` `:5128` | D-Bus only |
| `set_output` deferred/live retarget `:1735, :1780, :1823` | D-Bus only (node presence guaranteed by the announce gate below) |
| btwatchd `_await_pcm` `pi/btwatchd.py:428-465` (commit gate, ≤10 × 1 s) | D-Bus **and** `sink_ready("bt", mac)` |
| `bt.py connect()` transport wait `pi/vibb/bt.py:382-394` | D-Bus; the node wait lives inside `_route_alsa`'s resolver |
| `audio_ready()` `pi/vibb/output.py:174-186` → watchdog respawn `pi/daemon.py:591`, crash heal `:655`, blip `:4839`, player watchdog `pi/player.py:653, :745` | bt: D-Bus **and** `sink_ready`; local: `_i2s_card_present()` **and** `sink_ready("local")` |
| new: `play_mpv` before `Popen` (`pi/player.py:545`) | wait ≤5 s for `sink_ready(output)` in pipewire mode (covers the first tap after reboot before WirePlumber has created the HAT node, NEW-3) |

NEW-3's budget burn: `_heal_crashed_child` increments `_crash_respawns` only after `_audio_ready()` passed (`pi/daemon.py:655-660`); with `audio_ready()` now including `sink_ready`, "server not up yet" returns `dead_since` without spending the 2/boot budget.

---

## E. Loss contract (SEVERE-2, I3, I4, prior §3.4)

> **[QA-2: AM-19]** — see the amendments table above; where this section's text conflicts, the amendment wins.

Headphone battery pulled mid-track, output=bt, policy as in B:

1. **BlueZ**: ACL drops → `Device1.Connected=false` PropertiesChanged; BlueZ removes the `MediaTransport1` object.
2. **WirePlumber** (same signal, own clock): bluez5 monitor removes `bluez_output.<MAC>.1`. The linking policy re-scans the stream whose `target.object` was that node: `node.dont-reconnect=true` → the stream node is **destroyed**, the client gets a stream error; `node.dont-fallback=true` and no default/best-target hooks loaded → no other sink is considered. Nothing links to the HAT. The HAT node stays `suspended` (B2's 4 Hz sampler proves it).
3. **btwatchd** (same signal): `_props_changed` → `_notify_lost` → `POST /bt/lost` (`pi/btwatchd.py:546-559`).
4. **vibbd** `_bt_transport_lost` (`pi/daemon.py:4868-4933`): guard `current_output()=="bt"` (`:4901`), heal probe thread (`:4903`), then per client:
   - **mpv**: between (2) and (4) mpv's `ao_alsa` sees the write error → "audio device failed" → AO reload → reopen fails (node absent, dont-fallback) → the audio-only file ends → next file → same: the advance storm at ~100-300 ms/track. That is **today's contract verbatim** (`pi/btwatchd.py:547-551`, `pi/daemon.py:4869-4872`: "errors each episode and auto-advances"). It ends when `_stop_child()` lands (`:4914-4917`, sub-second after the BlueZ signal since btwatchd is signal-driven) and the player-side belt is unchanged: a track change with `not audio_ready()` → `survive_dead_audio(stable)` rollback (`pi/player.py:744-749`). If B2 instead shows pipewire-alsa surfacing the destroy as a *blocked write*, the existing 8 s `proc.kill` (`pi/player.py:559`) and `killpg` (`pi/daemon.py:699`) handle it — both shapes are already covered; B2 records which one it is.
   - **go-librespot**: write error → its "output device failed" path, track burns silently — today's contract (`pi/daemon.py:4875-4877`) → `go("/player/pause")` (`:4926`), `_BT_WAIT["lost_spotify"]` (`:4929`).
   - **soloist**: native `pw_stream` error; soloistd receives the daemon's `/player/pause` in the dialect and pauses; its own state after a destroyed stream is a B2/B9 measurement — soloistd treats "stream gone" as `stopped` for `/status` purposes and does not touch the transport.
5. `_BT_WAIT["lost"]` armed (`:4921`); heal probe self-discriminates; `_bt_wait_watcher` → `_bt_wait_advance` → `_bt_transport_ready()` (MediaTransport1 back) → `_speaker_back` → ≤150 s: `_bt_blip_resume` (`:4839-4865`): mpv respawn (a fresh pcm open against the re-created node — `ensure_bt_route` ran on btwatchd's announce, so the name is current), spotify `_go_output_rebuild` → `reopen_go_output` (a fresh stream to the re-created node) → replay from the bookmark.

**output.json cannot be silently wrong**: the only writer stays `set_output` (`:1759-1761`; grep pin), no policy hook exists that moves or relinks, and a stream that loses its target is destroyed rather than re-homed. The bench belt is the I4 4 Hz sampler comparing every vibb stream's link target with `output.json` for the whole of B2/B3/B7.

**Prior §3.4 ("streams stop failing")**: false under this policy by construction — `dont-reconnect` makes them fail, which is what keeps every existing detector meaningful. The frozen-position branch (`pi/daemon.py:540-578`) still fires for the case it was built for, the dead-but-connected zombie (BlueZ still lists the transport, `hci_tx_bytes` flat) — that is HCI-level and unchanged. The one *new* silent shape would be "linked and running into a node that emits nothing"; there is no such node on this box (HAT = hardware, `vibb_null` is soloistd-only and B9 asserts vibb's own streams never target it).

---

## F. Cap semantics (NEW-1, Q6, I1)

> **[QA-2: AM-13]** — see the amendments table above; where this section's text conflicts, the amendment wins.

**Decision: per-engine clamp, applied by vibb, for all three engines; never a graph gain; HAT sink gain pinned 1.0; never a write to a bluez node.** A HAT-sink multiplier would change what "35" means on the screen (`pi/ui.py` exposes `local_fallback_cap`), would be subject to the restore machinery this design disables, and would silently multiply the softvol. `local_volume` (`pi/vibb/output.py:22-41`) stays the single rule.

Every HAT landing path and where the cap is applied:

| Path | Engine | Cap today | Cap after |
|---|---|---|---|
| fresh mpv spawn `pi/player.py:542-546` | mpv | yes | unchanged |
| live retarget `pi/daemon.py:1799-1802` | mpv | yes | unchanged |
| `_apply_box_volume` on every spotify spawn `pi/player.py:162-176, :316` | go-librespot **and soloist** (dialect) | **no (NEW-1)** | `v = local_volume(v, output_pcm(), read_settings().get("local_fallback_cap", 35))` before the `/player/volume` POST |
| `set_output(local)` live reopen `pi/daemon.py:1831` | go-librespot/soloist | no | after a successful `reopen_go_output(pcm)` with `device=="local"`: POST `/player/volume` with `_local_volume(self._volume_setting(), pcm)` scaled by `volume_steps` (outside `ORCH.lock`, same place the reopen runs) |
| `set_output(local)` restart path `:1853-1873` | go-librespot | no | the respawn goes through `_apply_box_volume` (fixed above) |
| `_go_output_rebuild` with output=local `:4979-4990` | go-librespot/soloist | no | same post-reopen re-apply as `set_output` |
| `_bt_blip_resume` spotify `:4858-4865` | go-librespot/soloist | no | via `_spawn` → `_apply_box_volume` |
| `_heal_crashed_child` respawn `:664`, watchdog respawn `:612`, first tap `ORCH.play` | both | mpv yes / spotify no | both via the spawn paths above |
| Phone-driven Spotify session landing on the HAT (Connect from the phone) | go-librespot | no | **accepted residual** (a person is holding the phone; `_apply_box_volume` cannot run for a session vibb did not start) — listed in N |

`Orchestrator.volume()` (`pi/daemon.py:988-1055`) keeps clamping to `volume_cap` only: it is the user's live knob with a person present; the landing cap is about *arrival*, not ceiling. The HAT node's channel volume is pinned 1.0 (B.4 `api.alsa.soft-mixer` + no restore) and the self-test asserts it (I8). Grep pin: no `wpctl set-volume`, `pw-metadata`, or `set-mute` writer anywhere in `pi/`.

---

## G. Mixing consequences (NEW-2, NEW-7, Q14, I9, I11)

> **[QA-2: AM-14]** — see the amendments table above; where this section's text conflicts, the amendment wins.

**NEW-2 fix (Q14): in `player.py`, before the mpv `Popen`, not under `ORCH.lock`.** Today the best-effort pause lives at `pi/player.py:432-438` (1 s timeout) and EBUSY was the real exclusion. Replace with:

```python
def _confirm_spotify_paused(budget_s=2.5):
    """Mixing (PipeWire) removed the EBUSY that used to stop Spotify
    playing UNDER a fresh mpv. Pause and CONFIRM (status.paused) within a
    bounded budget; an unreachable go-librespot means nothing is playing."""
    deadline = time.monotonic() + budget_s
    while True:
        try:
            spotify.go("/player/pause", timeout=1)
            st = spotify.status(timeout=1)
        except OSError:
            return True                          # not running = not playing
        if not st.get("track") or st.get("paused") or st.get("stopped"):
            return True
        if time.monotonic() >= deadline:
            log("spotify pause unconfirmed after %.1fs — spawning anyway" % budget_s)
            return False
        time.sleep(0.3)
```
Why here and not in `ORCH.play`: `play()` holds `ORCH.lock` across `_stop_child` + `_spawn` (`pi/daemon.py:873`, `:946-947`); a 2.5 s confirm under it would freeze every `/status` reader (the R2 rule, `:1818-1820`). The player child already owns the mpv launch and already runs this exact call, so the fix is a confirmation loop where the fire-and-forget was. The reverse direction (spotify after mpv) is already exclusive: `_stop_child` waits for the whole group to be gone before `_spawn` (`:706-714`). Engine alternation mpv → spotify → mpv → soloist therefore never double-plays; the dialect means soloistd's `/player/pause` + `/status.paused` satisfy the same confirm. Unit pin (I9): a fake go-librespot answering `/player/pause` slowly must see `paused` before the `mpv_command` Popen (spy on `subprocess.Popen`).

**Orphans (NEW-7, I11):** `tests/stop_child_group_kill.py`, `_stop_child`'s `killpg` + group-gone wait (`pi/daemon.py:680-715`), `start_new_session=True` (`:789`), and player's 8 s `proc.kill` (`pi/player.py:559`) stay exactly as they are; the docstring of the test gains the NEW-7 sentence ("under PipeWire an orphan on a live sink keeps *playing* and holds the node out of suspend"). B5's orphan case (`kill -STOP` the player, `_stop_child`, respawn, assert one stream and node suspend after stop) is the bench proof.

---

## H. bluealsa removal + rollback toggle (MODERATE-5, NEW-6, Q10, Q15, I13)

> **[QA-2: AM-15]** — see the amendments table above; where this section's text conflicts, the amendment wins.

`VIBB_AUDIO_STACK=bluealsa|pipewire` (default `bluealsa` through Phase 2's soak; flips to `pipewire` in Phase 4). install.sh writes it to `/etc/vibb/audio-stack` and as `Environment=VIBB_AUDIO_STACK=` on `vibb-daemon`, `vibb-bt-reconnect`, `go-librespot`, `vibb-soloistd`; `pi/vibb/audio.py:stack()` reads env, then the file, default `bluealsa` (same precedent as `VIBB_BT_BACKEND`, `pi/vibb/btbus.py:64-81`).

`install.sh` under **pipewire**: apt-install the five packages (missing-only, `:123-133` logic); create the `pipewire` user; write the three units, the four conf fragments, the `bluetooth.service.d/vibb-after-wp.conf` drop-in; `systemctl mask --now bluealsa.service bluealsad.service` (mask, never `apt remove`: `bluez-alsa-utils libasound2-plugin-bluez` stay installed so an offline rollback works, NEW-6/`:127-130`); `systemctl enable --now pipewire.socket pipewire.service wireplumber.service`; re-point `vibb-bt-reconnect.service` `After=`; rewrite `/etc/asound.conf` via `python3 pi/vibb/bt.py route` (a new verb that calls `_route_alsa(mac)` with the MAC from `MAC_FILE`, or writes both pcms with `playback_node "vibb-unresolved"` when no speaker is configured — a name that cannot link, i.e. fail-closed like today's `plug -> null` placeholder is *not*; `:231-246`). The bluealsa keep-alive block (`:475-522`) is skipped, not deleted.

`install.sh` under **bluealsa** (the rollback): `systemctl disable --now` and `mask` **all three** `pipewire.socket pipewire.service wireplumber.service` (the socket too, or it revives the service on the first client, NEW-6); `rm -f /etc/systemd/system/bluetooth.service.d/vibb-after-wp.conf`; remove Debian's `default`→pipewire ALSA override (`rm -f /etc/alsa/conf.d/99-pipewire-default.conf`; an apt upgrade of `pipewire-alsa` may recreate it — the rollback state is temporary by definition and `tests/audio_stack_toggle.py`'s rollback assertion plus the post-rollback self-check catch it); unmask + `enable --now` bluealsa; the keep-alive block runs as today; `/etc/asound.conf` back to the `type bluealsa` template with the MAC (`bt.py route`); `After=` back to `bluealsa.service bluealsad.service`. Under pipewire the `default` override stays: `default` then maps to a pipewire pcm with no `playback_node`, which fails closed under `dont-fallback` rather than landing on the HAT — I2-consistent, and nothing in vibb uses `default` (`pi/play.sh:99` names `vibb_bt`).

`pi/extra.sh`: `RESTORE` (`:41-42`) and the start loop (`:112-113`) gain `pipewire.socket pipewire wireplumber` when `/etc/vibb/audio-stack` says pipewire (and keep `bluealsa` — a masked unit's start is a harmless no-op, so one list works for both stacks); `--run` (`:72`) additionally `stop`s `wireplumber pipewire pipewire.socket` in pipewire mode so an extra gets raw `hw:`. `tests/extras_wrapper.py:132-135` gains the three names in a pipewire-mode run (env `VIBB_AUDIO_STACK=pipewire`).

`bt.py recover()` (`pi/vibb/bt.py:244-245`, Q15): the `try-restart bluealsa|bluealsad` line becomes `for unit in audio.recover_units(): _run(["systemctl", "try-restart", unit])` where `recover_units()` = `("bluealsa","bluealsad")` under bluealsa and `()` under pipewire. WirePlumber re-registers its endpoints on `NameOwnerChanged org.bluez` by itself (the same mechanism `pi/mpris.py:272-281` relies on); B10 verifies across all three tiers. If B10 finds a tier that needs it, the escalation is `("wireplumber",)` — never `pipewire.service` (restarting the core kills every client stream; a WirePlumber restart at recover() time costs nothing because the lost path has already stopped playback). The env knob `VIBB_BT_HEAL_RESTART_WP=1` exists from day one so the bench can flip it without a code change.

`btbus` keeps both gate backends: D-Bus MediaTransport1 is stack-neutral; only the CLI fallback branches (D).

Every dying reference (Phase 4 deletes; until then they live behind the toggle):
- `pi/install.sh:105` (`bluez-alsa-utils libasound2-plugin-bluez` in PKGS), `:231-258` (bluealsa asound template + `vibb_local` migration), `:436` (echo), `:471-473` (enable bluealsa), `:475-522` (keep-alive/loglevel block), `:589` (poll-loop comment), `:629` (`After=`).
- `pi/vibb/bt.py:244-245` (try-restart), `:442-458` (bluealsa template), `:393-394` (the `bluealsa-aplay -L` debug hint), `:472-482` (comment text only).
- `pi/vibb/btbus.py:1-5` docstring, `:382-384` (`bluealsa-aplay -L` cli path), `:395` (`_BLUEALSA`), `:593-603` (PCM1 body — replaced in Phase 0).
- `pi/btwatchd.py:429-434` docstring wording ("A2DP PCM"), `pi/daemon.py:466-479, :583-589, :2998-3001, :4683, :4875-4877, :4946-4950` comments; `pi/player.py:555, :787` comments.
- `pi/extra.sh:38, :41, :113`; `pi/play.sh:233` comment; `tests/fake_bluezd.py:26, :341-353` (`org.bluealsa` root + PCM1 — kept for `bt_parity.py` until Phase 4).

---

## I. Client binding (MODERATE-1)

> **[QA-2: AM-16]** — see the amendments table above; where this section's text conflicts, the amendment wins.

**mpv** (`pi/player.py:122-146`): every flag stays. `--audio-samplerate=44100 --audio-channels=stereo` are pre-AO filters and with `default.clock.rate=44100` they also mean the graph never resamples mpv. `--audio-buffer=0.5`: its *client-side* job survives literally — pipewire-alsa honours the requested buffer size in the plugin ring **(verify on bench: 0.5 s × 44100 × 2 ch × 2 B ≈ 88 kB is inside the plugin's max)**, so the decoder still runs half a second ahead of the sink, which is what protected against mpv's own scheduling starvation. What it no longer governs is the graph→radio hop: that is the bluez5 sink's own packet timing plus the quantum. The replacement knob is `default.clock.quantum` (2048 = ~46 ms, B) and, if B6's barrage shows clicks, the bluez node's `node.latency` **(verify exact bluez5 latency property on bench)**. The `tests/mpv_launch_flags.py:46` comment gets one sentence recording this split so the pin stops being decorative. `--ao=alsa` stays (skips autoprobe; now one hop through the plugin).

**go-librespot**: config unchanged (`audio_backend: alsa`, `audio_device: vibb_bt`, `pi/install.sh:268-269`); `/player/output` live reopen unchanged. Bench verifies (B7) that the reopen through pipewire-alsa keeps the session and lands on the new node. A pulse/pipewire backend in the fork: **OPEN, unused, not a dependency.** Runs as `$RUN_USER` (group `audio` → socket access).

**soloist** (P1, `docs/PLAN-soloistd.md` binding): `soloist ... --pipewire-device <node.name>` where soloistd computes the name as `audio.find_bt_sink(mac)` / `audio.find_local_sink()` from `output.json`'s `output`, with `PIPEWIRE_RUNTIME_DIR=/run/pipewire` + `PIPEWIRE_PROPS` (B) in the child's env. Warming: restart the child with `--pipewire-device vibb_null` (the static null sink from `pipewire.conf.d/10-vibb.conf`), volume-0 as belt; B9 asserts both real nodes stay `suspended` and btmon TX is flat for 10 min. Fail-closed: after the child starts, soloistd polls `pw-dump` (≤5 s) until it finds a node with `application.name ~ soloist`; if that node is not linked to the intended sink it kills the child and answers the closed shape `{"error": "soloist-audio-unbound"}` on every play. Output switch = restart the child (the plan's "falls back to restart+bookmark-resume" line); the `/player/output` dialect call maps to that restart. Users: `vibb-soloistd.service` and its child run as `$RUN_USER`.

**pw-* tools** (self-test, resolver) run as root from vibbd with the env belt and `client.conf.d` remote name.

---

## J. Resource + RF budget (MODERATE-4, NEW-4)

> **[QA-2: AM-17 (hw-volume = true)]** — see the amendments table above; where this section's text conflicts, the amendment wins.

Expected standing cost on arm64 Trixie, two sinks, no pipewire-pulse: `pipewire` 8-14 MB RSS, `wireplumber` 12-20 MB with the whitelist profile (fewer Lua scripts loaded) → **+20-34 MB against bluealsa's 3-5 MB**, i.e. ≈5-8 % of the ~430 MB (`pi/install.sh:906`). B6 PASS ≤ +40 MB, KILL > +60 MB. Wakeups: idle-suspended ≈ 0 (no graph timer with no running node; WirePlumber idles on D-Bus/epoll); streaming ≈ 21.5 graph wakeups/s at 2048/44100 plus the bluez5 socket writes, comparable to bluealsa's own I/O thread. CPU: one SBC encode either way; no graph resampler for 44100 sources.

Coex variable, itemised (what B11 must show identical to baseline): codec SBC only, no XQ (bitpool and rate as baseline: `bluez5.default.rate=44100`), no HFP/HSP RFCOMM SLC at connect (roles = `a2dp_source` only), no phone-as-source transport (`0000110b` never registered), no AVRCP `SetAbsoluteVolume` from vibb (hw-volume off, no node volume writer), no second MediaPlayer1 (`bluez5.dummy-avrcp-player=false`), no WirePlumber-initiated pages (`bluez5.auto-connect` absent). What genuinely changes: a nice -11 graph process wakes ~21/s during playback instead of bluealsa's writer thread; that is the C13 delta and B6 (with the scan barrage) is the only honest measurement.

`pi/mpris.py` vs WirePlumber on `org.bluez.Media1` (prior architect's finding): PipeWire's bluez5 plugin registers a *dummy* `MediaPlayer1` by default so that headsets emit volume events; two players would make the Skoda's addressed-player polling ambiguous — the known channel-ops-while-streaming crasher (`pi/install.sh:607-610`). Pin `bluez5.dummy-avrcp-player=false` **(verify key on bench)**; the RF-class self-test asserts exactly one `MediaPlayer1` under `/org/bluez/hci0` and it is `/org/vibb/mpris`. `vibb-mpris.service` ordering unchanged (`:615`); its re-register-on-`NameOwnerChanged` (`pi/mpris.py:272-281`) is exercised by B10.

---

## K. File-by-file change list, tests, new module

> **[QA-2: AM-18]** — see the amendments table above; where this section's text conflicts, the amendment wins.

| File | Change | LOC (+/−) |
|---|---|---|
| **new** `pi/vibb/audio.py` | stack(), pw_dump(), server_up(), find_bt_sink(), find_local_sink(), sink_ready(), resolve_route(), ensure_bt_route(), asound_text(), recover_units(), policy_selftest(), selftest_state(), local_landing_allowed() | +240 |
| `pi/vibb/btbus.py` | `_dbus_a2dp_pcm_present` → MediaTransport1 (Phase 0, shadow then flip); cli fallback branch (busctl); docstring | +45/−12 |
| `pi/vibb/bt.py` | `_route_alsa` stack branch + node-aware idempotence; `route` CLI verb; `recover()` units; connect() debug hint | +50/−8 |
| `pi/vibb/output.py` | `audio_ready()` adds `sink_ready` per output under pipewire | +10/−2 |
| `pi/player.py` | `_apply_box_volume` cap (NEW-1); `_confirm_spotify_paused` (NEW-2); ≤5 s `sink_ready` wait before Popen; comment on `--audio-buffer` | +40/−7 |
| `pi/daemon.py` | cap re-apply after go-librespot reopen on local (set_output + `_go_output_rebuild`); `ensure_bt_route` on announce; `audio_policy` in `/status`; local-landing refusal in `set_output`/`play`; self-test thread + `POST /audio/selftest`; comments | +75/−0 |
| `pi/btwatchd.py` | `_await_pcm` also waits for `sink_ready` under pipewire; docstring | +12/−2 |
| `pi/install.sh` | packages branch, pipewire user, 3 units, 4 conf fragments, bluetooth drop-in, masks both ways, `default` override handling, env lines on 3 units, `After=` re-point, `/etc/vibb/audio-stack`, `bt.py route` call, rollback branch | +210/−0 (Phase 4: −60) |
| `pi/extra.sh`
| `pi/extra.sh` | RESTORE set + start loop + `--run` stop of the pipewire trio under pipewire mode | +8/−0 |
| `pi/play.sh` | none (`aplay -D vibb_bt` works through the pcm's `server`) | 0 |
| `pi/soloistd.py` (P1, own plan) | audio binding: name resolution, `--pipewire-device`, null-sink warming, fail-closed bind check | ~+60 inside P1's budget |
| `tests/fake_bluezd.py` | MediaTransport1 objects, `SetTransport`/`DropTransport`, `SetPcm` also creates a `110a` transport | +40/−0 |

Total ≈ **+790 / −30** through Phase 3, then **−~150** in Phase 4 (bluealsa template, keep-alive block, `bluealsa-aplay` cli path, PKGS entries, extra.sh names, PCM1 in the fake). Genuinely new logic ≈ 350 lines (audio.py + the confirm + the self-test).

### Test plan

Existing coupled tests, disposition:
- **Unchanged** (the fake grows additively): `bt_parity.py`, `bt_avdtp_refusal.py`, `bt_play_kick.py`, `status_bt_probe_local.py`, `bt_output_policy.py`, `bt_lost_pause_recover.py`, `bt_stall.py`, `orch_lock_io.py`, `output_reopen.py`, `go_output_rebuild.py`, `go_restart_dedup.py`, `output_switch_resume.py`, `stop_child_group_kill.py` (docstring only), `boot_resume_guard.py`, `player_crash_heal.py`, `sonos_*`, `ui_poller.py`, `wifi_reconnect.py`.
- **Fixture-swapped** (4): `bt_state_fsync.py` (run twice: `VIBB_AUDIO_STACK=bluealsa` as today; `=pipewire` with `audio.resolve_route` stubbed to fixed names — asserts colon MAC in body, one fsync, no rewrite on repeat, ONE rewrite when the node name changes); `extras_wrapper.py` (pipewire-mode run asserts the three extra units); `mpv_launch_flags.py` (extended, not rewritten: still asserts `alsa/vibb_bt`; adds `--audio-buffer` comment pin); `local_volume_cap.py` (premise lines 11-14 extended; adds the `_apply_box_volume` grep + a behavioural fake-API case).
- **Deleted**: none before Phase 4; Phase 4 deletes only the `org.bluealsa` half of `fake_bluezd.py` and `bt_parity.py`'s cli-vs-dbus comparison (the cli path becomes busctl-only).

New pins that must exist and be green **before cutover** (Phase 2 entry gate), one file each, `tests/run_all.py` style:

| Invariant | Test | Mechanism |
|---|---|---|
| I1 | `local_volume_all_paths.py` | fake mpv IPC + fake go-librespot HTTP; drive `set_output(local)` mpv-alive / spotify-live / spotify-resuming, `_go_output_rebuild`, `_bt_blip_resume`, `_heal_crashed_child`, `ORCH.play`; assert observed volume == `min(stored, cap)`, `volume.json` untouched |
| I2 | `audio_client_props.py` | grep the install.sh client.conf fragment for `node.dont-reconnect`/`node.dont-fallback`; every spawn argv (`mpv_command`, config.yml template, soloist argv builder) carries a pinned target |
| I3 | existing `bt_lost_pause_recover.py:48-62` | unchanged |
| I4 | `output_file_single_writer.py` | grep: exactly one `OUT_FILE + ".tmp"` writer in `pi/` |
| I5 | `install_unit_order.py` | grep install.sh: `vibb-bt-reconnect` `After=` names `wireplumber.service` in pipewire mode; `bluetooth.service.d/vibb-after-wp.conf` written |
| I6 | `bt_transport_gate.py` | fake_bluezd: `110a` idle/pending/active → True; `110b` only → False; none → False; cli busctl path against canned JSON |
| I7 | `wp_policy_fragment.py` | parse the fragment install.sh writes: suspend 120 on `~bluez_output.*` only, 5 on alsa; codec/roles/xq/msbc/hw-volume/dummy-player values |
| I8 | `no_volume_writer.py` | grep pin: no `wpctl set-volume`/`set-mute`/`pw-metadata` writer in `pi/` |
| I9 | `spotify_pause_confirm.py` | fake go-librespot answers pause slowly; `Popen` spy sees `paused` before `mpv_command` |
| I10 | `audio_policy_selftest.py` | `policy_selftest()` against canned `pw-dump`/`wpctl settings` outputs: good, and each single drift → the right class; `local_landing_allowed()` false only on `fail-safety` |
| I11 | existing `stop_child_group_kill.py` | unchanged |
| I12 | `audio_route_discovery.py` | canned `pw-dump` with `.1` and `.a2dp-sink` shapes, two bluez sinks, one hifiberry: `find_bt_sink(mac)` picks by `api.bluez5.address`, never composes; `find_local_sink` by card name |
| I13 | `audio_stack_toggle.py` | run install.sh's stack section with a fake `systemctl` (the `extras_wrapper.py:24-31` pattern): pipewire → masks bluealsa; bluealsa → masks socket+service+wireplumber, removes the drop-in and the `default` override, rewrites asound to `type bluealsa` |

### `pi/vibb/audio.py` signatures

```python
STACK_FILE = os.environ.get("VIBB_AUDIO_STACK_FILE", "/etc/vibb/audio-stack")
POLICY_FILE = os.path.join(_RUN, "vibb-audio-policy")
SOCKET = "/run/pipewire/pipewire-0"

def stack() -> str                                   # "bluealsa" | "pipewire"
def server_up() -> bool
def pw_dump(timeout=3.0) -> list                     # [] on failure; never raises
def find_bt_sink(mac, dump=None) -> str | None       # node.name by api.bluez5.address
def find_local_sink(dump=None) -> str | None         # node.name by hifiberry card name
def sink_ready(output, mac=None) -> bool
def resolve_route(mac, tries=10, delay=1.0) -> tuple # (bt_node|None, local_node|None)
def asound_text(mac, bt_node, local_node) -> str
def ensure_bt_route(mac) -> bool                     # True when the file was rewritten
def recover_units() -> tuple
def policy_selftest() -> dict                        # {"safety": [...], "rf": [...], "down": bool}
def selftest_state() -> dict                         # last verdict from POLICY_FILE
def local_landing_allowed() -> bool                  # False only on fail-safety
```

---

## L. Phases with kill criteria

> **[QA-2: Phase 0 ships with AM-12/13/14]** — see the amendments table above; where this section's text conflicts, the amendment wins.

**Phase 0 — on the current stack, shippable now.** (a) MediaTransport1 gate in shadow mode → flip after one week of no disagreement lines; (b) NEW-1 cap fix in `_apply_box_volume` + post-reopen re-apply; (c) NEW-2 `_confirm_spotify_paused`; (d) `pi/vibb/audio.py` with `stack()` returning `bluealsa` and the pure resolver functions (unit-tested against canned dumps, unused in the field); (e) the 7-day baseline capture from QA §4. KILL: any disagreement between the transport and PCM predicates that maps to a field pattern (`bt_avdtp_refusal`'s 1-3 s loop, `_nudge_a2dp`'s connected-without-A2DP) — then the gate stays on PCM1 and the design needs a bench answer before Phase 2.

**Phase 1 — bench (Trixie Zero 2 W, BT speaker + HAT, never the box).** Run QA's B0-B12 in the exact topology of A/B. **Must PASS before Phase 2:** B1, B2, B3, B4, B7, B8, B10, B11; plus the verify tags in this document resolved (each becomes a line in the bench note). B5 and B6 must be measured; B6 may pass with the RT escalation as a documented alternative. B9 gates Phase 3, not Phase 2. B12 is recorded. KILL for the whole migration: any HAT audio in B2/B3, any drift that stays green in B8, any tier in B10 needing a `pipewire.service` restart, AVDTP churn in B4 not matching baseline.
*Optional Phase 1b — "PipeWire owns only the HAT" field trial:* a third toggle value `pipewire-hat` (no `libspa-0.2-bluetooth`, bluealsa unmasked, `vibb_bt` stays `type bluealsa`, `vibb_local` becomes `type pipewire`), ~40 lines in install.sh. It yields real-box RSS/idle-wakeup/xrun numbers at zero BT risk. Recommended **only if the bench is not a Zero 2 W**; otherwise B6 answers the same question. KILL for 1b: idle-suspended wakeups > 50/s or RSS > +60 MB on the box.

**Phase 2 — box cutover behind the toggle.** Rollback drill rehearsed and timed on the bench first (QA §4, < 15 min incl. reboot, once offline). `VIBB_AUDIO_STACK=pipewire ./install.sh`; verify the self-test green, `/status.audio_policy == ok`, one card on BT, one on local, the popup path. Soak per QA §4 (≥14 days, ≥20 streaming hours, ≥5 evening sessions, car if in scope). KILL/abort: any one of QA §4's eight abort criteria → `VIBB_AUDIO_STACK=bluealsa ./install.sh`.

**Phase 3 — soloistd P1 on the new stack** (`docs/PLAN-soloistd.md` P1, with the binding in I). Entry: B9 PASS. KILL: soloist landing on any non-pinned sink, a node leaving `suspended` during warming, or the fail-closed bind check not killing a mis-bound child.

**Phase 4 — delete bluealsa paths.** Entry: Phase 2 soak complete with zero aborts; default toggle flips to `pipewire`; the H "dying references" list is deleted; `fake_bluezd.py` drops `org.bluealsa`; PKGS drops the two bluealsa packages for *new* installs (existing boxes keep them installed but masked; no `apt remove`). KILL: none — this phase is bookkeeping; if the soak aborted, Phase 4 never starts.

---

## M. Answers to QA Q1-Q15

> **[QA-2: Q1, Q3, Q7, Q8, Q11, Q14 as amended]** — see the amendments table above; where this section's text conflicts, the amendment wins.

**Q1.** System-wide (A): three units in `/etc/systemd/system`, user `pipewire` in `audio`+`bluetooth`, socket `/run/pipewire/pipewire-0` at `audio:0660`, `PIPEWIRE_RUNTIME_DIR=/run/pipewire` in the two daemons and as a belt on `vibb-daemon`/`go-librespot`/`vibb-soloistd`; `bluetooth.service` gets `After=wireplumber.service` (ordering only) so the endpoint exists before the radio listens; `vibb-bt-reconnect` `After=bluetooth.service wireplumber.service`. Restore state does not exist because restore is disabled, and WirePlumber still gets `XDG_STATE_HOME=/var/lib/vibb/wireplumber` so it never writes into a nonexistent home.

**Q2.** Mixed, stated per client (C): mpv and go-librespot via pipewire-alsa pcms `vibb_bt`/`vibb_local` with `playback_node` — `OUTPUT_PCMS`, `set_output`, the deferred-switch refusal and `reopen_go_output` survive unchanged and `mpv_launch_flags.py` is extended, not rewritten; soloist native via `--pipewire-device` because it has no ALSA.

**Q3.** `stream.properties { node.dont-reconnect = true, node.dont-fallback = true }` in `/etc/pipewire/client.conf.d/10-vibb.conf`, which every libpipewire client on the box loads (pipewire-alsa's plugin, soloist, pw-cat); `PIPEWIRE_PROPS` on the soloistd unit as a belt; the target itself comes from the pcm (`playback_node`) or `--pipewire-device`. The I2 unit test greps the fragment install.sh writes and the spawn argvs; the self-test asserts the behaviour at boot.

**Q4.** Two predicates (D). `a2dp_pcm_present(mac)` = MediaTransport1 with the host's `0000110a` UUID, any state, D-Bus with a busctl fallback — for every 1/s reader, `set_output`'s gates, `_bt_wait_*`, `_kick_bt_connect`. `sink_ready(output, mac)` = node present in a fork-per-call `pw-dump` — for btwatchd's commit gate, `audio_ready()` (watchdog respawn, crash heal, blip, player watchdog), and a ≤5 s wait before the mpv Popen. No long-lived watcher: it would add a supervised child to vibbd for a predicate polled ≤0.2/s.

**Q5.** `_route_alsa` calls `audio.resolve_route(mac)` which reads `pw-dump` and picks the `Audio/Sink` node whose `api.bluez5.address` equals the MAC (both `.1` and `.a2dp-sink` shapes handled by reading, never building) and the sink whose card name says hifiberry; the file keeps the colon MAC as a comment, and the idempotence check becomes "MAC present AND node name present", so a package upgrade that renames the node rewrites exactly once (C, I12).

**Q6.** Per-engine `min()` clamp applied by vibb for mpv, go-librespot and soloist (via the dialect), fixing NEW-1 in `_apply_box_volume` and after every go-librespot reopen onto local; the HAT sink's graph gain is a pinned 1.0 asserted by the self-test; nothing ever writes a bluez node's volume (F). A HAT-level gain was rejected because it changes what "35" means, stacks with the softvol, and depends on the restore machinery this design disables. The phone-driven Connect session on the HAT stays uncapped and is signed off in N.

**Q7.** Custom whitelist profile PLUS the settings belt PLUS per-stream properties (B); the self-test asserts behaviour (a stream whose target vanishes is destroyed and links nowhere; a targetless stream never links; a default-sink change moves nothing), so a format drift in any one layer is caught at the next boot (B8).

**Q8.** `bluez5.roles = [ a2dp_source ]` (host-centric: the host is the source — B11 must show `bluez_output.*` nodes and no `0000110b` endpoint; if the bench shows the naming is peer-centric, the value flips to `a2dp_sink` and the test stays), `bluez5.codecs = [ sbc ]`, `bluez5.enable-sbc-xq = false`, `bluez5.enable-msbc = false`, `bluez5.enable-hw-volume = false` (or `bluez5.hw-volume = []` in the 0.5 form), plus `bluez5.dummy-avrcp-player = false`, `bluez5.default.rate = 44100`, `bluez5.autoswitch-profile = false`, and `bluez5.auto-connect` deliberately absent.

**Q9.** 120 s on `bluez_output.*` only; the HAT keeps the 5 s default. No transport to renegotiate on I2S, a running silent node keeps the amp awake, and extras need raw `hw:` — `extra.sh --run` stops the pipewire trio in pipewire mode so that path stays deterministic rather than waiting on a suspend timer.

**Q10.** `VIBB_AUDIO_STACK=bluealsa|pipewire` (H): mask never remove, both directions; the rollback masks `pipewire.socket` as well as the two services; removes the `bluetooth.service` drop-in and Debian's `default`→pipewire override; rewrites `/etc/asound.conf` to the bluealsa template via `bt.py route`; `extra.sh`'s restore set carries both stacks' units (masked starts are no-ops); `btbus` keeps one stack-neutral D-Bus gate and a per-stack CLI fallback. I13 is a fake-`systemctl` test plus the rehearsed drill.

**Q11.** Refuse the local landing only (B): safety-class drift → `set_output(local)` and local-output `play()` answer `{"error": "audio-policy-failed"}`, screen line, journal, BT untouched; RF-class drift → warn only; server down → both outputs read not-ready (today's "device absent" popup), no heal budget burnt. This is the only action that satisfies both rules at once: the box is never dead at bedtime (BT works, the state is clear on screen) and the HAT can never be reached through a drifted policy.

**Q12.** Absent, deliberately: five explicit packages with `--no-install-recommends`, no `pipewire-pulse`, no `pulseaudio-utils` on the box. Soloist's Pulse fallback has nothing to fall back to (B9 fail-closed).

**Q13.** No RT in Phase 2 (`pipewire.service` grants no `LimitRTPRIO`, no rtkit; `Nice=-11` = bluealsa's scheduling class). B6 measures xruns under the scan barrage; the escalation is the one-line `LimitRTPRIO=95` with a second B6 run, and the bench note carries both numbers.

**Q14.** `player.py`, `_confirm_spotify_paused()` where the fire-and-forget pause is today (`:432-438`), before the mpv `Popen`, bounded 2.5 s, not under `ORCH.lock` (the R2 rule); the reverse direction is already exclusive via `_stop_child`'s group-gone wait (G, I9).

**Q15.** Nothing, by default: WirePlumber re-registers on `NameOwnerChanged org.bluez` like `vibb-mpris` does, and B10 proves it for all three tiers. `recover_units()` returns `()` under pipewire; if B10 finds a tier that needs it, the escalation is `try-restart wireplumber` behind `VIBB_BT_HEAL_RESTART_WP=1` — never `pipewire.service`, which would kill every client stream.

---

## N. Residual risks accepted (one line each, for the owner to sign)

> **[QA-2: AM-20 (N2, N3, N5, N7, N9 restated; N10-N14 added)]** — see the amendments table above; where this section's text conflicts, the amendment wins.

1. The no-fail-over ban and the cap are now enforced by config in another package plus a boot self-test, not by the absence of a mechanism; B8 and Phase 2's abort criterion 4 are the compensating controls.
2. A Phone-driven Spotify Connect session (not started by vibb) landing on the HAT is not capped — a person is holding the phone.
3. A ~ms window exists where a user-initiated `set_output(bt)` can beat node creation; it self-heals through the player watchdog's `not audio_ready()` rollback, at the cost of one audible hiccup.
4. A mpv **paused** longer than 120 s now releases the transport (bluealsa held it); resume costs one AVDTP Start, no chime on the JBL class, battery-positive.
5. bluetoothd starts ~2-4 s later than today (behind WirePlumber) so the radio never listens without an endpoint; B1's baseline + 5 s bound is the check.
6. +20-34 MB standing RSS (two daemons) on a 430 MB box; B6 bounds it at +40, abort criterion 6 watches growth.
7. The C13 scheduling variable changes shape (a nice -11 graph wakes ~21/s during playback); the open crash model stays open, and abort criterion 5 (≥2× hardware-error rate and ≥3 events per streaming hour) is the field guard.
8. Every `(verify on bench)` key in this document is a config name I could not confirm against 1.4/0.5 from the tree; each has a named bench step, and a wrong name fails loudly through the self-test rather than silently.
9. Rollback correctness depends on the two bluealsa packages staying installed-but-masked and on the `default` override being re-removed; the drill is rehearsed offline before cutover and re-run once after the first `apt full-upgrade`.
10. The go-librespot fork's pulse/pipewire backend is unverified and unused; if a future need arises it is a fork feature, not a vibb one.

---

Design read in full (619 lines; N has 9 items, not 10). Verification of the code claims is done from the tree; findings below.

# PART 2 — QA round 2 (verbatim): attack on the design

Ground rules kept: tree `33af425`, read-only, every code claim cited. Where I assert a PipeWire/WirePlumber fact from knowledge rather than the tree I say so; the design's own **(verify on bench)** tags stay in force.

---

## 1. Per-section verdicts

### A. Topology — NEEDS-CHANGE (four unit-file bugs, one of them a dead-box class)

1. **`RuntimeDirectory=pipewire` on a socket-activated service deletes the socket on every service stop.** systemd removes a `RuntimeDirectory` when the service stops (crash → `Restart=on-failure` → stop → directory unlinked) while `pipewire.socket` still holds the listening fd: every later client connecting by path (`/run/pipewire/pipewire-0`, which the design hard-codes in the pcm `server` key and `remote.name`) gets ENOENT until someone restarts the socket unit. One PipeWire crash = every output dead until reboot. Minimal fix: remove `RuntimeDirectory=`/`RuntimeDirectoryMode=` from `pipewire.service` and let the socket unit own the directory (`DirectoryMode=0750` on `pipewire.socket`), or add `RuntimeDirectoryPreserve=yes`.
2. **`wireplumber.service` is `WantedBy=multi-user.target` with `Requires=pipewire.service`.** A PipeWire crash stops WirePlumber through `Requires=` (a dependency stop is a *clean* stop, so WirePlumber's `Restart=on-failure` does not fire), PipeWire restarts alone, and there is no session manager — no bluez endpoint, no HAT node — until reboot. Upstream avoids this with `WantedBy=pipewire.service`. Minimal fix: `[Install] WantedBy=pipewire.service` + `BindsTo=pipewire.service` on `wireplumber.service`.
3. **The `bluetooth.service` `After=wireplumber.service` drop-in does not deliver its stated guarantee.** `After=` on a `Type=simple` unit is satisfied the moment WirePlumber is *exec'd*, not when its bluez monitor has registered endpoints (which happens only after it sees `org.bluez` on the bus). So "the radio never listens without an endpoint" (A, "Boot ordering") is false; the true statement is "bluetoothd starts a few hundred ms later". The rfkill `ExecStartPre` (`install.sh:446-449`) runs after that wait, so the deafness delta is the spawn latency only — not 25-40 s — but the drop-in buys nothing and adds a dependency edge. Minimal fix: drop the drop-in, keep `vibb-bt-reconnect` `After=bluetooth.service wireplumber.service`, and let B1 + btwatchd's existing nudge (`btwatchd.py:448-462`) be the mechanism; restate N5 accordingly.
4. **`Nice=-11` on both daemons is a scheduling change, not parity.** bluealsa runs at nice 0 today (stock unit, `install.sh:490-522` only edits `ExecStart`). WirePlumber is control-plane and should be nice 0; PipeWire at −11 is defensible but is then part of the C13 delta N7 must name. Minimal: `Nice=0` on both for Phase 2, −11 as the same one-line escalation as RT.
5. Missing belt: `Environment=PIPEWIRE_PROPS={ node.dont-reconnect=true node.dont-fallback=true }` is only on `vibb-soloistd`. Put it on `vibb-daemon` and `go-librespot` too (see 3b) — zero cost, and it makes the `client.conf.d` verify tag non-fatal.

### B. Policy — NEEDS-CHANGE (profile leaks the hooks it claims to omit; failure action does not address the drift it detects)

1. **`policy.linking.standard = required` almost certainly bundles `find-default-target` and `find-best-target`** (in 0.5 the "standard" linking feature is the whole hook set). E step 2's "no default/best-target hooks loaded" is then false: with `policy.default-nodes` disabled a targetless stream still gets *best-target* linking to the highest-priority sink — BT, then HAT. The self-test would catch it on the bench, but the fragment should not ship wrong. Minimal: add `hooks.linking.find-default-target = disabled` and `hooks.linking.find-best-target = disabled` **(verify names)** and make B8 flip each one.
2. **Failure action (Q11) refuses the wrong thing.** Safety assertions 1-3 detect *rescue / fallback / follow-default* — i.e. a stream moving to the HAT **without** `set_output`. Refusing `set_output("local")` and local `play()` does nothing against that: BT playback under a drifted policy is exactly the BLOCKER-1 scenario (headset drops → stream re-homed to the HAT at headphone softvol). "BT untouched" is the unsafe half. Minimal alternative that satisfies both rules: on `fail-safety`, **apply `local_fallback_cap` to every landing regardless of output** (mpv `--volume`, `_apply_box_volume`, the retarget/reopen re-applies all use `min(stored, cap)` with the pcm test at `output.py:39` bypassed) and clamp `Orchestrator.volume()` (`daemon.py:1035, :1047`) to the same cap, plus the screen line. Nothing is refused, so the bedtime rule holds; any landing anywhere is at ≤35 (×1.5 worst-case restored gain = 52 equivalent, still below headphone levels), so the blast rule holds. This also answers 3d: a local-only box keeps playing.
3. Self-test hygiene: the probe must be *silence* and *bounded* (`timeout 2 pw-cat --playback --raw --format=s16 --rate=44100 --channels=2 /dev/zero`; `/dev/zero` never EOFs); assertion 3 must treat "no `default` metadata object exists" as PASS (with `policy.default-nodes` disabled it may not); rate-limit re-runs via `POLICY_FILE` mtime because `vibb-daemon` is `Restart=always RestartSec=5` (`install.sh:1157-1158`) and a crash-looping daemon would fork probes every 5 s. The self-test must also **re-run after a PipeWire/WirePlumber restart** (see A.2): cheapest trigger is the core object's `info.cookie` in the `pw-dump` that `sink_ready` already parses — cookie changed since the last verdict → re-run. No new HTTP surface, no token problem (the `pipewire` user cannot read `/etc/vibb/api-token`).
4. `local_landing_allowed()` is consulted only in `set_output`/`play` (K row for daemon.py). It is not consulted by the watchdog respawn (`daemon.py:609-614`), the crash respawn (`:657-665`), or `_go_output_rebuild` on local (`:4979-4990`). If the cap-everything alternative is adopted this becomes moot; if refusal is kept, hook it into `audio_ready()`'s local branch (`output.py:177-178`) so all respawn paths see it, and make the player's ≤5 s `sink_ready` wait **fail closed** (exit nonzero, log) rather than "spawn anyway" — the design does not say what happens at 5 s.
5. `bluez5.enable-hw-volume = false` — see J; I think this is the wrong value.

### C. Node naming / `_route_alsa` — NEEDS-CHANGE (a new second writer of `asound.conf` with no lock)

- **Race:** today `_route_alsa` has exactly one writer, `bt.py` under the process flock (`bt.py:684`, `_RADIO_CMDS`). The design adds `audio.ensure_bt_route(mac)` from the daemon's announce thread with no lock. Two concurrent writers share `ASOUND + ".tmp"` (`bt.py:442`): B's `open("w")` truncates A's tmp between A's fsync and A's `os.replace` → A renames a truncated file into place → the "both pcms gone, every output silent, nothing heals it" catastrophe the fsync was added for (`bt.py:459-463`); B's `os.replace` then raises unhandled. Minimal: tmp name `ASOUND + f".tmp.{os.getpid()}"` **and** `acquire_process_lock()` around the rewrite in `ensure_bt_route`.
- **Double reopen:** `_route_alsa`'s tail reopens go-librespot when output is bt (`bt.py:472-479`); the announce path it is inserted into also reopens at `daemon.py:1749`. Two live reopens per reconnect is the 2026-07-17 "storm" class (`daemon.py:4812-4816`). Minimal: `ensure_bt_route` writes the file only (a lower-level writer) and leaves the reopen to the caller.
- **Placement:** the design inserts it "before the deferred apply (`:1732-1756`)", but that branch runs only when output is *already* bt (`:1732`). When output is local and btwatchd announces bt, the full path (`:1757+`) retargets mpv at `alsa/vibb_bt` (`:1789-1792`) with a possibly stale node. Hoist to right after `pcm = OUTPUT_PCMS.get(device)` (`:1723`) under `if device == "bt" and fallback`.
- Confirmed: the fork's v0.1.5 `snd_config_update_free_global` before every PCM open (`install.sh:153-157`) is what makes a rewritten `playback_node` take effect on `reopen_go_output` — the claim holds.

### D. Gate — CONFIRMED with three fixes

- Confirmed: `_heal_crashed_child` increments `_crash_respawns` only after `_audio_ready()` passed (`daemon.py:655` returns before the `+= 1` at `:660`), so "server not up" burns no budget. Also confirmed: `_stop_child` waits for the group to be gone, bounded at 2 s (`:709-714`).
- **Fix 1:** the deferred apply at `daemon.py:1735-1740` is gated on `_bt_transport_ready()` (D-Bus) and points a *live* mpv at `alsa/vibb_bt`; the design says node presence is "guaranteed by the announce gate" — but the announce and this call are the same HTTP request, and btwatchd's `_await_pcm` commit is one process removed from mpv's open. That is N3's window. It is on the announce path (not 1/s), so use `sink_ready("bt", mac)` there too. Cost: one fork per announce.
- **Fix 2:** shadow mode needs numbers. Expected disagreement: only `transport=True/pcm=False`, only inside a connect, never persisting. Criteria: (a) zero disagreements lasting ≥ 2 consecutive polls; (b) zero in the `transport=False/pcm=True` direction; (c) zero transport appearances that vanish within 3 s without PCM1 ever True (the flicker that would make `_await_pcm` commit on a refusing peer — `btwatchd.py:443-446` commits on the first True, and a committed drop is treated as a blip that resets the ladder, `:239-248`). Log direction and duration, not just "disagree". Rate-limit the shadow read itself (it doubles bluez `GetManagedObjects` traffic at 1/s while output=bt — the `/status` probe already has a regression history, `daemon.py:2998-3001`): compare 1/10 s, not every call.
- **Fix 3 (3f):** the ≤5 s wait is in the player child (design row "before `Popen`", `player.py:545`), so it holds no daemon lock; next/prev are IPC to the live mpv, no respawn, no wait. Latency lands only on spawns (tap, blip/watchdog/crash respawn) and only when the node is absent. Worst-case forks: a kid mashing tiles → one child per tap → ≤ (5 s / poll interval) forks per child; the python start-up (~300 ms on a Zero 2 W) dominates. Specify the poll interval (0.5 s) and the fail-closed exit at 5 s.

### E. Loss contract — CONFIRMED, with the nuance stated honestly

- Sub-second stop: btwatchd's `_notify_lost` is a 3 s-timeout POST fired from the BlueZ signal handler (`btwatchd.py:546-559`); the daemon stops under `ORCH.lock` (`daemon.py:4913-4918`) with `terminate()` + `wait(10)`. Sub-second holds when the player exits promptly on SIGTERM — true for an advancing mpv, not for a write-blocked one (then 8 s `player.py:559`). Both shapes are covered; the design says so.
- Storm shape: whether pipewire-alsa surfaces the destroyed stream as EIO (AO reload → reopen fails → advance) or EPIPE (mpv `snd_pcm_recover` loop → reload) is the errno the design already flags; either way the end state is "advance storm or frozen position", both already detected (`player.py:744-746`; `daemon.py:465-479`). What the design should *also* record in B2: **tracks advanced before stop and the resume-position delta**, against the bluealsa baseline — the bookmark is rewritten on every path change (`player.py:791-795`) so a 3-track storm resumes 3 tracks late unless `survive_dead_audio`'s rollback (`:635-647`) wins the 3 s poll race. Pre-existing, not new, but it is the number the owner will notice.
- 3g: `audio_ready()` in the player's track-change branch (`player.py:744-745`) now forks `pw-dump` once per track change on the 3 s poll thread, not on the button path. A kid mashing next → one fork per change (30-60 ms). Acceptable; note it in the docstring.

### F. Cap — NEEDS-CHANGE (the fix is in the right function but at the wrong moment)

- Scaling verified: `/player/volume` takes `round(v * steps / 100)` with `steps = volume_steps` (`player.py:172-173`, `daemon.py:1044-1049`). Inserting `v = local_volume(v, output_pcm(), cap)` before that line clamps the 0-100 value once — no double scale. The post-reopen re-apply in `set_output` uses the same scaling — consistent.
- **Ordering bug:** `_apply_box_volume()` is called at `player.py:316`, *after* `/player/play` at `:290`. Audio starts on play; the (now capped) volume lands 0.5-2 s later. That is a burst of uncapped HAT audio on every vibb-started Spotify landing — the residual N2 attributes to phone-driven sessions only. Minimal: call the capped apply **before** the play POST (after the session wait at `:243-249`), keeping the post-play call as belt **(verify `/player/volume` is accepted with no track loaded)**.
- Race with a concurrent volume press (3h): `Orchestrator.volume()` POSTs under `self.lock` (`daemon.py:1029-1052`); the re-apply runs outside it. Both orderings end ≤ cap (the re-apply writes `min(saved, cap)`, the press writes `≤ volume_cap` from a fresh base at `:1043-1046`), so the race is benign — the worst case is one lost press. Acceptable; say so.
- Phone-driven residual: correctly does not cover vibb's own paths — the one-tap and blip resume go through `_spawn` → `play_spotify` → `_apply_box_volume` (fixed), `_go_output_rebuild` gets the re-apply. With the ordering fix above, N2 is genuinely phone-only.

### G. Mixing — NEEDS-CHANGE (the wedge case is the field case)

`_confirm_spotify_paused` returns **True on any `OSError`** ("not running = not playing"). The crash memory's self-heal gap is precisely a go-librespot that is *playing* while its API is in a timeout storm for minutes; `spotify.go("/player/pause", timeout=1)` then raises on timeout → True → mpv spawns → double audio, which is the case NEW-2 exists for. Minimal: distinguish `ConnectionRefusedError` (not running → True) from timeouts (unknown → keep trying to the 2.5 s budget); on budget exhaustion with timeouts, `systemctl try-restart go-librespot` before spawning — the memory's own "deterministic medicine", and the API being unresponsive to a pause for 2.5 s *is* the wedge signature. Cost: 2.5 s + a restart once per play during a wedge (vs double audio). Boot warm-up (`player.py:433-435`) is handled by `status()` answering "no track" quickly. Unit pin: fake go-librespot that times out `/player/pause` while reporting `paused: false` must produce the restart, not a spawn.

### H. Toggle — NEEDS-CHANGE (one functional regression for extras)

- **Extras lose `default`.** `docs/extras.md:85` says extras play out the I2S DAC; SDL/pygame extras open ALSA `default`. Under pipewire mode the design keeps the override so `default` fails closed; `extra.sh --run` stops the trio, after which `default` → pipewire pcm → ECONNREFUSED. Today `default` is the HAT card. Minimal: in the vibb-written `/etc/asound.conf` (loaded after `conf.d`, so it wins) define `pcm.!default { type plug slave.pcm { @func getenv vars [ VIBB_ALSA_DEFAULT ] default "vibb_closed" } }` with `pcm.vibb_closed` a pipewire pcm with no node; `extra.sh --run` exports `VIBB_ALSA_DEFAULT=hw:sndrpihifiberry` for the extra only. Everything else stays fail-closed.
- `play.sh test` (`play.sh:96-100`) runs `bt_py ensure` first, so the tone follows a resolved route; with no speaker the fail-closed `vibb-unresolved` **errors** where today's `plug->null` **silently succeeds** — that is the false-pass trap the rig documents (`pipewire_shim_rig.sh:58-73`); the loud error is better. CONFIRMED.
- `systemctl mask --now` on the socket: stop order must be wireplumber → pipewire.service → pipewire.socket; `mask --now` on the socket closes the listener, existing client fds survive until the service stops. Fine as long as the order is written down.
- Apt-recreated `99-pipewire-default.conf` after rollback is neutralised by the same `pcm.!default` in `/etc/asound.conf` (bluealsa mode: `default` → `hw:sndrpihifiberry`). That removes N9's second clause.

### I. Client binding — NEEDS-CHANGE (soloist lazy-stream case)

3j: the fail-closed check "polls `pw-dump` ≤5 s after the child starts". Soloist is a closed binary; nothing in `PLAN-soloistd.md` says whether its `pw_stream` exists before the first play. If lazy, "no node within 5 s" must be *unknown*, not pass; and a mis-bound stream created on first play is never checked. Minimal: run the bind check at start (informational) **and** within 2 s of the first `playback_state: playing` event (authoritative): not linked to the intended sink → `pause` immediately, kill, closed shape. B9 records which case soloist is.

### J. Resource/RF — NEEDS-CHANGE on one key, CONFIRMED otherwise

- `bluez5.dummy-avrcp-player` is a real property (PipeWire ≥ 0.3.5x; "some devices require an AVRCP player to send volume events"), and with `vibb-mpris` registered (`mpris.py:256-270`) the headset has a player anyway. CONFIRMED (keep the verify tag).
- **`bluez5.enable-hw-volume = false` is likely the wrong value.** With hw-volume off PipeWire ignores the transport's `Volume` entirely; an absolute-volume headset (JBL class) does not attenuate locally — it sends `VolumeChanged` expecting the *source* to attenuate — and bluealsa does exactly that today in software. Result: the kid's headset volume buttons stop working (vibb-buttons only sees *passthrough* keys, `buttons.py:48-49`, which an absolute-volume headset does not send). With hw-volume **on**, PipeWire mirrors the headset's volume into the node without attenuating and writes `MediaTransport1.Volume` only when the *node* volume changes — which vibb never does and restore is disabled — so it is RF-neutral except possibly one sync PDU at acquire. Minimal: set `true`, add to B11: press the headset's own volume button during playback → audible change; btmon shows only the headset-originated notification and at most one `SetAbsoluteVolume` at connect.

### K. Change list / tests — NEEDS-CHANGE (four missing pins)

Coverage of I1-I13 is complete by name. Missing: (1) `player_sink_wait_fail_closed.py` — the 5 s wait exits nonzero, never spawns; (2) `spotify_volume_before_play.py` — the capped `/player/volume` POST precedes `/player/play` (Popen/HTTP spy order); (3) `asound_second_writer.py` — two concurrent `ensure_bt_route`/`_route_alsa` calls never truncate (unique tmp + flock spy, the `bt_state_fsync.py` style); (4) the G wedge case above. Also `audio_client_props.py` should assert `PIPEWIRE_PROPS` on all three units, not one.

### L. Phases — CONFIRMED with Phase-0 caveats

Phase 0 items (a) shadow gate: not zero-risk at 1/s — rate-limit the shadow compare (D fix 2). (b) NEW-1: user-visible (the phone shows 35 % when the box is on local); fine, but ship with the F ordering fix or it is half a fix. (c) NEW-2: **not** zero-risk as written — the wedge shortcut (G); with the fix it is safe. (d) `audio.py` pure resolver: zero-risk. Phase 1b (`pipewire-hat`) is a good idea only if the bench is not a Zero 2 W — agreed.

### M. Answers — as modified above

Q1 (A.1-A.4), Q3 (add `PIPEWIRE_PROPS` everywhere; the `client.conf.d` `stream.properties` claim is ~80 % from my knowledge — `pw_stream_new` merges the context's `stream.properties`, and the ALSA plugin creates a normal context — but the env belt costs nothing), Q7 (B.1 hook names), Q8 (hw-volume), Q11 (cap-everything), Q14 (G). Q2, Q4-Q6, Q9, Q10, Q12, Q13, Q15: CONFIRMED.

---

## 2. Code-claim verification summary

| Claim | Verdict |
|---|---|
| `_apply_box_volume` scales by `volume_steps`; cap before scaling = no double scale | True (`player.py:171-173`); but applied **after** play (`:290` vs `:316`) — fix F |
| `_heal_crashed_child` spends budget only after `_audio_ready()` | True (`daemon.py:655` before `:660`) |
| `_stop_child` waits for the group to be gone | True, bounded 2 s (`:709-714`) |
| fork v0.1.5 `snd_config_update_free_global` makes a rewritten pcm take effect on live reopen | True (`install.sh:153-157`) |
| `mpris.py` re-registers on `NameOwnerChanged` | True (`mpris.py:272-281`, 2 s delay) — WirePlumber's equivalent is a bench claim (B10) |
| `ensure_bt_route` insertion at `:1732-1756` | Wrong branch (only when output already bt) and it double-reopens — fix C |

---

## 3. Specific attacks — resolved above by letter

a → A.3 (ordering is exec-time, not endpoint-time; rfkill unaffected; no 25-40 s regression; `DefaultDependencies` default is fine for both units; `boot_bind_first.py` is untouched — vibbd stays unordered). b → B.1/E (destroy-on-`dont-reconnect` matches my knowledge of `policy-node`'s `request_destroy` path; errno is the open item; `PIPEWIRE_PROPS` is the fallback and should be default). c → B.3/B.4 (`pw-cat`/`pw-cli`/`pw-dump`/`pw-metadata` are in `pipewire-bin`, `wpctl` in `wireplumber`; probe = zeros, bounded; `local_landing_allowed()` misses the respawn paths). d → B.2. e → D fix 2 (`_await_pcm` commits on the first True and a committed drop resets the ladder, `btwatchd.py:239-248, :443-446` — hence the flicker criterion). f → D fix 3. g → E. h → F. i → H. j → I. k → J. l → K/L.

---

## 4. Residual risks (N)

1. AGREE, but the compensating control is incomplete until (i) the failure action caps everything (B.2) and (ii) the self-test re-runs after a PipeWire/WirePlumber restart (B.3).
2. LARGER than stated: vibb-started sessions are also uncapped for the first 0.5-2 s (`player.py:290` → `:316`). Fixable; should not be a residual.
3. LARGER than stated: "one audible hiccup" is up to several advanced tracks plus rollback (E); and it is cheap to close (D fix 1).
4. AGREE; add the chime check for the son's headset to B4 (pause 130 s, resume, listen).
5. RESTATE: the ordering does not make the endpoint precede the radio (A.3); the honest residual is "a headset paging in the seconds between bluez up and endpoint registration costs one nudge (~10 s)".
6. AGREE.
7. AGREE; add that `Nice=-11` is itself part of the delta unless A.4 is taken.
8. AGREE.
9. AGREE; `pcm.!default` in vibb's own `asound.conf` removes the apt-recreation clause (H).

Forgotten residuals: (10) absolute-volume headsets lose their buttons under hw-volume=false (J); (11) `_confirm_spotify_paused` vs a wedged go-librespot (G); (12) a second `asound.conf` writer (C); (13) extras' `default` (H); (14) pre-existing, worth one line: an AO-failure storm that finishes a *short* queue exits 0 and wipes the bookmark (`player.py:826-827`) if it beats the 3 s poll — unchanged by the migration, but now also reachable via "server not up" on a two-file queue unless the player's 5 s wait fails closed.

---

## 5. Go / no-go

**Go for Phase 0 now**, provided two of its four items ship in corrected form: the NEW-2 confirm loop must treat timeouts as *unknown* and restart a wedged go-librespot rather than spawning over it (G), and the NEW-1 cap must land before `/player/play`, not after (F); the shadow gate needs the rate limit and the three numeric disagreement criteria (D). The design's stance — keep every vibb mechanism and make PipeWire look like ALSA — is the right one and survives this round; what does not survive is the failure action and the unit lifecycle. **Top three to fix before Phase 1 bench work:** (1) B.2 — replace "refuse local, BT untouched" with "cap every landing on `fail-safety`", because the refusal does not address the drift the self-test detects and the refusal leaves a local-only box dead at bedtime; (2) A.1/A.2 — drop `RuntimeDirectory=` from the socket-activated `pipewire.service` and make `wireplumber.service` `WantedBy=pipewire.service`/`BindsTo=`, then add the cookie-triggered self-test re-run — without these a single PipeWire crash is a silent dead box, which is the one outcome every rule in this codebase forbids; (3) C — a locked, uniquely-named, reopen-free `ensure_bt_route` hoisted above `daemon.py:1732`, plus `sink_ready` on the deferred apply at `:1735`, so the migration does not introduce the truncated-`asound.conf` failure the fsync work closed and does not reintroduce the reconnect double-bounce.

---

# APPENDIX A — QA round 1 (verbatim): register re-verified, NEW-1..7, invariants I1-I13, bench protocol B0-B12, soak/rollback, the 15 questions

Scope note: everything below is grounded in the tree at `33af425` (2026-09-01). Where I state a PipeWire/WirePlumber default I mark it **(verify on bench)** unless I am confident of it; the design is not in hand, so anything that depends on it is phrased as the question the design must answer.

---

## 1. Register re-verification against current code

### BLOCKER-1 — WirePlumber stream-rescue defeats the no-fail-over ban and the cap

**Still true under default policy, and the two cited anchors are intact:** the ban is `pi/daemon.py:4880-4885`; the cap is `pi/vibb/output.py:22-41` (a `min()` clamp, applied at use, keyed on `pcm == OUTPUT_PCMS["local"]` at `:39`), applied at mpv spawn `pi/player.py:542-546` and at the live retarget `pi/daemon.py:1799-1802`. A WirePlumber-initiated move goes through neither.

**What it understated:** the cap is not "on every path" even today. See NEW-1 — Spotify on the HAT is uncapped on every path. The migration is where that has to be fixed, because Soloist adds a third uncapped client.

**What it overstated:** "configurable off" is the whole mechanism, and it is more than one config line: PipeWire stream properties `node.dont-reconnect` and `node.dont-fallback` (per client), plus the WirePlumber 0.5 settings `linking.follow-default-target` / `linking.allow-moving-streams` / `node.stream.restore-target` **(verify names on bench, `wpctl settings`)**. The honest residual is exactly the register's point: a safety property enforced by absence becomes one enforced by config in another package. That is what I2/I10 below convert into a behavioral boot self-test, so a wrong config fails loudly rather than blasting.

### BLOCKER-2 — WirePlumber is mandatory, so "scoped" containment is unavailable

**Mandatory: true** (PipeWire's bluez5 monitor is loaded and driven by the session manager). **"Unavailable": overstated.** WirePlumber 0.5 (Trixie) has a profile system; a custom profile can load the bluez and alsa monitors and the defined-target linking hook while *omitting* `find-default-target`, `restore-stream`, `default-nodes` and friends **(verify component names on bench)**. That is a whitelist, not a blacklist — the same containment posture the shim rig took (`bench/pipewire_shim_rig.sh:124-128`). The self-test must then assert behavior, not just settings (I2).

### BLOCKER-3 — `audio_ready()` has no cheap replacement; vibbd is stdlib-only

**Call-site map is still accurate.** `output.py:174-186` → `btbus.a2dp_pcm_present` (`btbus.py:372-384`, D-Bus backend `:593-603` filtering on `/dev_<MAC>/` `:596` and `Mode == "sink"` `:601`). Consumers: watchdog respawn loop `daemon.py:583-601`, crash heal `:655`, `_bt_transport_ready` `:4682-4689` used by `set_output` `:1735/:1780/:1823`, `/status` icon `:2997-3006`, `/system` `:3214`, `_bt_wait_advance` `:5056`, `_bt_wait_state` `:5104`, `_kick_bt_connect` `:5128`; btwatchd `_await_pcm` `btwatchd.py:428-465`; `bt.py connect()` `:382-394`; player watchdog `player.py:653, :745`.

**Two corrections.** (a) "stdlib-only" is already "apt-only": `btbus.py:75` imports `dbus` (python3-dbus, installed by `install.sh:122`). (b) "fork per poll or a venv sidecar" is a false dichotomy: one long-lived `pw-dump -m` (or `pw-mon`) child with a reader thread maintaining a node-name set is stdlib-compatible, one process, no per-poll fork. Combined with the register's own MediaTransport1 suggestion (which I endorse — it is the backend-neutral "AVDTP configured" signal for btwatchd's commit gate and the icon), this is a design item, not a blocker. The gate then has two levels, see I6.

### SEVERE-1 — keep-alive becomes node-suspend with different semantics, default 5 s

**The default trap is real** (WirePlumber `session.suspend-timeout-seconds` default 5 s). **"Not transferable" is overstated:** at the radio the mechanism is the same — bluealsa's `--keep-alive` (`install.sh:475-522`) delays the transport release, i.e. the AVDTP Suspend; PipeWire's node suspend triggers the same transport Release/Suspend. 120 s transfers as the starting value; B4 verifies the PDU count is equal. What genuinely differs: the suspend timer is per *node*, so an orphan stream that keeps the node running defeats it entirely (NEW-7).

### SEVERE-2 — a second, faster, invisible loss detector

**Conditional, not standalone.** If I2 holds (no rescue, no fallback), WirePlumber's reaction to the BlueZ event is "unlink the stream" — silence — and vibbd's stop (`daemon.py:4913-4918`, spotify pause `:4924-4930`) arrives milliseconds later to an already-silent box. The ordering hazard exists only when rescue is on. What survives from SEVERE-2 is the *output.json truth* point (I4): nothing may change routing without `set_output` writing `daemon.py:1759-1761`. The one open measurement is what the *client* does when its stream is unlinked — blocked write (today's zombie shape, handled by the 8 s SIGKILL `player.py:559` and killpg `daemon.py:699`) or an AO error that makes mpv advance tracks (the "jumps like crazy" class). B2 measures it for both `--ao=alsa`-via-pipewire and `--ao=pipewire`.

### SEVERE-3 — the deferred-switch protocol and the v0.0.7 live reopen are at risk

**Mitigated if the design keeps the ALSA-name indirection.** `vibb_bt`/`vibb_local` as pipewire-alsa pcms with `playback_node` preserve `OUTPUT_PCMS` (`output.py:14-15`), the deferred-switch refusal (`daemon.py:1780-1787`, `:1823-1830`), and `reopen_go_output` unchanged (`output.py:139-155`; go-librespot keeps `audio_backend: alsa`, `install.sh:268-269`). The risk moves to node-name discovery in `_route_alsa` (NEW-5) and to what a pcm does when its node is absent (B2/B7). Native `--ao=pipewire` is the higher-churn path (`tests/mpv_launch_flags.py:29,36` pin `--ao=alsa` and `alsa/vibb_bt` literally — they fail loudly, which is fine, but the reopen endpoint semantics for a native go-librespot backend are unknown).

### SEVERE-4 — two sessions or an unsupported system-wide instance

**Still true.** vibbd has no `User=` (`install.sh:1154-1158`) so every mpv is root; go-librespot is `User=$RUN_USER` (`:542`); soloistd will be the service user. System-mode needs the socket dir/env in all three units, socket group perms, and the `pipewire` user in `bluetooth` (bluez's D-Bus policy) and `audio`. Additional item the register missed: system-mode WirePlumber has no sane state dir for `restore-*` modules — either disable them (preferred, I2) or set `XDG_STATE_HOME` explicitly, or restores silently no-op on one box and work on another.

### SEVERE-5 — boot-time BT readiness regresses

**True for a user session; a measurement for system mode.** The rfkill drop-in (`install.sh:446-453`) is unaffected. The register missed that btwatchd already self-heals a late endpoint: `_await_pcm` (10 tries, `btwatchd.py:428-465`) → one `Device1.Connect` nudge (`:471-512`) → commit-anyway (`:462`). So the failure mode is a 10-20 s penalty plus a burnt boot-fail (`:707-724`), not deafness. `vibb-bt-reconnect.service` is ordered `After=bluealsa.service bluealsad.service` (`install.sh:629`) and must be re-pointed. B1 measures.

### MODERATE-1 — mpv flags

**Accurate.** `--audio-samplerate/--audio-channels` (`player.py:134`) are mpv filters and survive; `--audio-buffer=0.5` (`:142`) "becomes decorative" is a *hypothesis* — B2/B6 test it with the 25 s-cadence scan barrage from the crash memory and count xruns.

### MODERATE-2 — a third volume authority

**Overstated by one:** the headset's AVRCP volume is already a second authority under bluealsa (its software volume scaler follows the peer's absolute-volume notifications). What PipeWire genuinely adds: (a) a gain stage on the **HAT** path, which is single-gain today (`plug -> hw:sndrpihifiberry`, `bt.py:454-457`, no softvol between mpv and the amp); (b) persistence via restore-stream/restore-device. And one new hazard the register did not name: if vibb ever implements the cap by writing the *BT sink node's* volume, `bluez5.enable-hw-volume` (default true, I am confident) turns that into AVRCP SetAbsoluteVolume over the air mid-stream — the channel-ops-while-streaming class the crash memory now ranks as the mechanism "entirely inside our control" (2026-08-13 snoop section). See I8. `pi/mpris.py` registers no `Volume` property (`mpris.py:109-115`), so it is not a writer.

### MODERATE-3 — a2dp-sink role and default-sink theft

**Overstated.** bluealsa registers the A2DP sink profile by default too (`install.sh:105` installs stock `bluez-alsa-utils`, no `-p` override in `:490-522`), so a bonded phone can already stream into the box today and produce silence. `Pairable=true` is permanent and pre-existing (`btwatchd.py:784-786`, `bt.py:106`); Discoverable is only up in `visible` windows with a dead-man timeout (`btbus.py:816-819`). WirePlumber does not auto-loopback an A2DP source by default **(verify B3)** — PulseAudio did. Pinning `bluez5.roles` to the source role only makes the surface *smaller* than today. The intersection with `vibb-security-gate` is nil: that gate is HTTP-token (memory), the BT surface is BlueZ bonding, unchanged. "Default-sink theft" is real only for a stream that is not pinned — I2.

### MODERATE-4 — resources

**Correctly marked unmeasured.** B6 measures with the same method on both stacks. Note: `pipewire-pulse` is optional — not installing it means Soloist cannot silently fall back to Pulse and land on the default sink (B9). The memory ceiling context is `install.sh:906-925` (backup capped, zram present).

### MODERATE-5 — cannot coexist; cutover is atomic

**Reason wrong, conclusion right.** BlueZ accepts multiple endpoint applications; two registered A2DP-source endpoints do not error — the peer's SetConfiguration lands on whichever endpoint BlueZ tries first, so coexistence is *undefined ownership*, which is worse. Mask bluealsa. **"Not field-reversible" is overstated** if the design ships an install toggle with both backends kept, the `VIBB_BT_BACKEND=cli|dbus` precedent (`btbus.py:64-81`). NEW-6 lists what a real rollback must cover.

### Register housekeeping
- `NOTES-soloist.md:518-524` does not exist (the file is 72 lines); the 90-day fuse is `docs/NOTES-soloist.md:23-24`.
- "boot resume" as a HAT-landing path is gone: boot starts no audio (`daemon.py:874-892`, `tests/boot_resume_guard.py:1-16`). The one-tap-after-reboot (`daemon.py:5429-5435`) is the path that remains.
- The `fallback=True` local path is now only "speaker forgotten" (`btwatchd.py:349-350`); the drop path stopped calling it on 2026-08-13 (`btwatchd.py:729-741`). In `set_output` that path caps mpv (`daemon.py:1799-1802`) and does not cap go-librespot (`:1831`).

### NEW findings

**NEW-1 — Spotify on the HAT is uncapped, today.** `player.py:162-176 _apply_box_volume` sends `volume.json` straight to `/player/volume` (called at `:316` on every spotify spawn); `daemon.py:1043-1052` clamps to `volume_cap` only (`:992`), never `local_fallback_cap`; the live reopen onto `vibb_local` (`daemon.py:1831`), the restart retarget (`:1853`) and `_go_output_rebuild` (`:4980`) carry whatever volume the session had. The cap test's own premise enumerates only "a fresh mpv, and the live retarget" (`tests/local_volume_cap.py:11-14`). Today every such path has a person pressing something (PWA/screen output switch, the popup's A at `ui.py:3620`, or the phone as Spotify remote), which is why it never bit. Under PipeWire the cap's implementation point is being re-decided anyway, and Soloist is a third client — decide once, for all three (I1, architect Q6).

**NEW-2 — EBUSY was the accidental mutual exclusion; mixing removes it.** Switching from a spotify target to an mpv target pauses go-librespot only best-effort with a 1 s timeout (`player.py:432-438`); `ORCH.play` stops only the mpv child (`daemon.py:946`), and for spotify that child has long exited. Today a failed pause meets bluealsa's exclusive PCM. Under PipeWire both play. Unit-testable (I9).

**NEW-3 — the local readiness gate is a kernel check, not a server check.** `output.py:97-102 _i2s_card_present` reads `/proc/asound/cards`; `audio_ready()` returns it for local (`:177-178`); `set_output` uses it at `daemon.py:1726, :1882`, the popup at `:3011`. Under PipeWire "HAT present" is not "HAT playable": the first tap after a reboot (`daemon.py:5429-5435`, vibbd deliberately unordered at basic.target `install.sh:1146-1152`) and the crash respawn (`daemon.py:655`) can spawn before the socket exists; `_heal_crashed_child`'s 2-per-boot budget (`:645, :660`) is then burnt by "server not up yet" and the box goes silent until a tap.

**NEW-4 — the default codec/profile set changes the RF variable under investigation.** Today: SBC only, bitpool default (~328-345 kbps), A2DP-only profiles, no HFP (bluealsa defaults). WirePlumber defaults enable `bluez5.enable-sbc-xq = true` (512-552 kbps, ~50% more airtime — the inverse of mitigation ladder item (3) in the crash memory), `bluez5.enable-msbc`, `bluez5.enable-hw-volume`, and roles including HFP/HSP AG — a second profile the headset will bring up at connect (RFCOMM SLC, AT exchange) exactly in the fragile window. Additional codecs (AAC/aptX/LDAC if built) change which codec the JBL negotiates. Every one of these is a change to the coex/scheduling variable the memory calls open. Must be pinned and verified with btmon (B11).

**NEW-5 — `_route_alsa`'s idempotence and its test depend on the colon-MAC literal.** `bt.py:433-436` returns early when `mac` is in the file; `tests/bt_state_fsync.py:44,47-48` asserts the MAC in the body and no rewrite on repeat. PipeWire node names use underscores and a version-dependent suffix (`bluez_output.AA_BB_..._FF.1` vs `.a2dp-sink`) — a template without the colon MAC rewrites on every connect (SD wear, and a live go-librespot reopen every time, `bt.py:472-479`). The node name must be *discovered* from the graph, never composed, and the file must still carry the colon MAC (a comment is enough).

**NEW-6 — rollback has more moving parts than "re-run install.sh".** `install.sh:127-130` only apt-installs *missing* packages, so a cutover that removes `bluez-alsa-utils`/`libasound2-plugin-bluez` (`:105`) makes an offline rollback impossible — mask, never remove. `pipewire.socket` revives a masked service on first client connect; pipewire-alsa's `conf.d` file rewrites ALSA `default` (vibb never uses `default`, but `play.sh:99` and extras might). `pi/extra.sh:41,72,113` restore/stop `bluealsa` by name and `tests/extras_wrapper.py` pins that set. All must be in the drill (section 4).

**NEW-7 — orphan semantics invert.** Today an orphan mpv blocks (EBUSY, silent); under PipeWire an orphan on a live sink keeps *playing* under the next spawn and keeps the node running — no suspend, no transport release, so I7 and battery die silently. `tests/stop_child_group_kill.py` (real processes, `:50-71`), `daemon.py:680-715` (`killpg` `:699`, group-gone wait `:706-714`) and `player.py:559` protect *more* under PipeWire, not less — keep them exactly as they are, and add the orphan check to B5.

---

## 2. INVARIANTS — must be pinned by an automated test before cutover

Test style: plain python scripts under `tests/`, run by `tests/run_all.py:2-15` one process each, stdlib + optional python3-dbus, fakes like `tests/fake_bluezd.py` (Mock signatures frozen, grow additively, `:46-47`). "Source-grep" tests (the `local_volume_cap.py:58-79` style) are acceptable only as belts on top of a behavioral pin.

**I1 — no-blast: the cap is applied on every HAT landing, for every engine.**
Property: any stream that lands on the HAT plays at `min(stored, local_fallback_cap)`; never written back.
Today: mpv spawn `player.py:542-546`; mpv live retarget `daemon.py:1799-1802`; **go-librespot: nowhere** (NEW-1).
PipeWire break: a rescued/moved stream bypasses both; a graph gain (HAT sink volume, restored stream volume) multiplies the softvol; Soloist is a third client.
Test: (a) enumerate landing paths by *behavior*: fake mpv IPC + fake go-librespot API; drive `set_output(local)` for mpv-alive, spotify-live, spotify-resuming (`daemon.py:1814-1817`), `_go_output_rebuild` with output=local, `_bt_blip_resume`, `_heal_crashed_child` respawn, `ORCH.play` first-tap — assert the volume observed by the fake sink equals `min(stored, cap)` on each, and `volume.json` unchanged. (b) Extend `tests/local_volume_cap.py` premise line 11-14 to list all paths. (c) Bench: B7.

**I2 — no landing path exists that vibb did not choose.**
Property: a stream with no explicit target does not link anywhere; a stream whose target disappears is not relinked; default-sink changes move nothing; restore-* modules restore nothing.
Today: enforced by absence (ALSA pcm names are the only routes, `output.py:14-15`, `bt.py:443-457`).
PipeWire break: default policy does all four.
Test: this is the policy self-test (I10) — *behavioral*: at boot, after WirePlumber is up, spawn a 1 s silent stream (`pw-cat`/`aplay` of zeros to a pcm with no `playback_node`) and assert via `pw-dump` it has no link; spawn a pinned stream, remove its target (`pw-cli destroy` of a null sink used as the target), assert no link appears to any other sink. Unit-level: assert every spawn argv (`player.mpv_command`, go-librespot config, soloist argv) carries a pinned target and `dont-reconnect`/`dont-fallback` (extend `tests/mpv_launch_flags.py`).

**I3 — single-writer loss ordering: vibb pauses; nothing re-routes.**
Property: on transport loss with output=bt, mpv is stopped / spotify paused, `_BT_WAIT["lost"]` armed, no retarget to local, heal probe spawned.
Today: `daemon.py:4868-4933`; pinned by `tests/bt_lost_pause_recover.py:48-62` and `bt_output_policy.py` rules 1-4.
PipeWire break: rescue (I2) — and the client's own reaction to an unlinked stream (track advance).
Test: existing pins stay; add a bench-only assertion (B2) and a unit pin that `_bt_transport_lost` never issues `audio-device` (already `bt_lost_pause_recover.py:61-62`).

**I4 — output.json is the truth of where sound goes.**
Property: the pcm any live stream is linked to equals `current_output()["pcm"]` (`output.py:105-112`) at all times; only `set_output` writes it (`daemon.py:1759-1761`).
Today: trivially true (routing = pcm name). Consumers that read it: `_bt_transport_lost` guard `:4901`, `_bt_playback_active`/probe_hold `:3018-3037`, `_ps_want_off` `:5569`, `/status` `:2997`, `_kick_bt_connect` `:5128`, player `output_pcm()` `player.py:82-89`.
PipeWire break: any routing change outside vibb (I2 failure).
Test: bench: a 4 Hz sampler over `pw-dump` comparing each vibb stream's linked sink to output.json for the whole B2/B3/B7 runs; unit: no new writer of `OUT_FILE` (grep pin).

**I5 — boot A2DP readiness window.**
Property: a headset that pages in during btwatchd's BOOT window gets an A2DP transport without the nudge; `boot_fails` never increments for "endpoint not yet registered".
Today: bluealsa ordered right behind bluetoothd (`install.sh:470-473`), btwatchd `After=bluealsa` (`:629`), window 120 s / 5 s (`btwatchd.py:85-86`), fail limit 4 (`:121-123`).
PipeWire break: endpoint registered by WirePlumber, later; wrong unit ordering.
Test: bench B1; unit: assert the btwatchd unit orders after whatever owns the endpoint (grep pin in an install test, style of `tests/extras_wrapper.py`).

**I6 — transport-ready gate semantics.**
Property: `a2dp_pcm_present(mac)` keeps its signature and means "the peer accepted our A2DP SetConfiguration" (org.bluez.MediaTransport1 for `dev_<MAC>` with the local A2DP-Source UUID `0000110a`, state idle|pending|active all count; absent = refused/not yet). A second predicate `sink_ready(mac)` means "the sink node exists" and gates spawn/retarget.
Today: `btbus.py:593-603` (PCM1, `Mode == "sink"`); the refusal ladder depends on absence meaning refusal (`btwatchd.py:414-426`, `tests/bt_avdtp_refusal.py`); the zombie case is deliberately *not* detectable here (`daemon.py:473-479`, `bt.py:125-133` TX counter).
PipeWire break: no org.bluealsa; the phone-as-source transport (UUID `0000110b`) must not count.
Test: extend `fake_bluezd.py` additively with MediaTransport1 objects (SetTransport(mac, uuid, state)); re-run `bt_parity.py`, `bt_avdtp_refusal.py`, `bt_play_kick.py`, `status_bt_probe_local.py` unchanged; add a case where only a `0000110b` transport exists → False.

**I7 — keep-alive/suspend semantics.**
Property: after the last stream stops, the transport stays acquired ≥ 120 s (`install.sh:485`), then exactly one AVDTP Suspend; a play within the window produces zero AVDTP Start/Suspend PDUs; a track change never suspends.
Today: bluealsa `--keep-alive=120` (`install.sh:475-522`).
PipeWire break: default 5 s; an orphan keeps the node running (NEW-7); a paused client whose stream goes inactive suspends on the node timer.
Test: bench B4 (btmon PDU count); install-level pin that the WirePlumber rule sets `session.suspend-timeout-seconds = 120` on bluez nodes only.

**I8 — volume single-authority.**
Property: vibb's `/volume` writes exactly one gain (mpv softvol or engine volume, `daemon.py:1029-1055`); vibb never writes a bluez node's volume; the HAT sink's graph gain is pinned to a constant (1.0) and not restored from state; no AVRCP volume PDUs are caused by a vibb action.
Today: single softvol; headset AVRCP volume is the peer's business.
PipeWire break: restore-stream/device; hw-volume turns node-volume writes into AVRCP traffic.
Test: bench B7 with btmon (count `SetAbsoluteVolume`); boot self-test asserts HAT sink volume == 1.0 and restore settings off; grep pin: no `wpctl set-volume`/`pw-metadata` volume writer in `pi/`.

**I9 — engine alternation without EBUSY and without double audio.**
Property: at most one vibb stream is linked to the active sink 2 s after any switch; mpv → spotify → mpv → soloist cycles never fail to open.
Today: EBUSY (accidental), `player.py:432-438`, `daemon.py:946`.
PipeWire break: mixing.
Test: unit — with a fake go-librespot that answers `/player/pause` slowly (>1 s), `ORCH.play(mpv target)` must confirm paused (or refuse/delay the spawn) before `_spawn`; bench B5 with `pw-dump` link count.

**I10 — policy self-test: config drift fails loudly at boot.**
Property: on every boot, before the box will land audio on the HAT, a self-test asserts (behaviorally, I2) no-fallback/no-reconnect/no-follow-default, the HAT sink gain, roles/codec pins (`pw-dump` node props `api.bluez5.codec`), suspend timeout, and the loaded profile; failure is surfaced in `/status` + screen + journal, and the daemon refuses the *local* landing (or whatever the architect decides, Q11).
Today: `install.sh` re-derives the bluealsa `ExecStart` on each run (`:490-522`) — install-time only, no boot-time check.
PipeWire break: package upgrades changing the config *format* (0.4 Lua → 0.5 conf happened once already) silently drop overrides.
Test: unit — the self-test module against canned `pw-dump`/`wpctl settings` outputs (good, and each single drift); bench B8 after `apt full-upgrade`.

**I11 — orphan/group kill (existing, keep).** `tests/stop_child_group_kill.py` as-is; add to its docstring why it matters more now (NEW-7). Bench B5 orphan case.

**I12 — route file idempotence.** `_route_alsa` with the same MAC twice writes once (`tests/bt_state_fsync.py:47-48` already pins; keep it passing with the new template, NEW-5), and the node name comes from discovery by MAC, not string composition (unit: fake graph dump with both `.1` and `.a2dp-sink` shapes).

**I13 — rollback round-trip.** Install with `VIBB_AUDIO_STACK=pipewire`, then `=bluealsa`: assert masked units include socket units, `/etc/asound.conf` back to `type bluealsa`, pipewire-alsa's `default` override neutralised, bluealsa packages still installed, `a2dp_pcm_present` backend flips (I6). Unit-level with a fake `systemctl` (the `extras_wrapper.py:14-20` pattern); bench: section 4 drill.

---

## 3. BENCH PROTOCOL (Trixie bench Pi, BT speaker + I2S HAT; never the box)

**B0 — prerequisites, or every number below is meaningless.**
1. Run the whole protocol on **bluealsa first** on the same bench (same headset, same AP, same distance) — the baseline numbers are the PASS thresholds.
2. Capture tooling: `vibb-power btsnoop-on` / `pi/btsnoop.sh` + `pi/snoopdigest.py` for AVDTP/AVRCP counts; a `pw-dump` sampler (4 Hz to a file: node states, links, `api.bluez5.codec`, stream `target.object`); `journalctl -f -k -u bluetooth -u wireplumber -u pipewire -u vibb-*`.
3. Ears are an instrument: every "no audio on the HAT" verdict is ear + `pw-dump` HAT node state (`suspended` throughout) + optionally a phone mic recording.
4. The false-pass traps the shim rig already found apply: a `null` slave passes everything (`pipewire_shim_rig.sh:58-73`), and a bench with a session PipeWire measures the wrong instance (`:83-89`, `:251-264`) — bench in the exact unit topology the design specifies (system vs user).

**B1 — A2DP endpoint timing at boot.** 5 cold boots, headset already on and paging. Observe: timestamp of `bluetooth.service` active; first MediaEndpoint registration (bluetoothd at `-d`, or first MediaTransport1 object via `busctl monitor org.bluez`); btwatchd `steady:` and `output -> bt` lines; whether the nudge (`connected but no A2DP transport — nudging`) fired. PASS: transport within (bluealsa baseline + 5 s) of bluetoothd, `output -> bt` without nudge in ≥ 4/5 boots, `boot_fails` never > baseline. KILL: any boot reaching `_await_pcm`'s announce-anyway (`btwatchd.py:462`), or median time-to-`output -> bt` > baseline + 15 s.

**B2 — dropout, no rescue.** Mid-track (mpv cached file, then Spotify), pull the headset battery. 5 trials each, both client modes (pipewire-alsa pcm; native `--ao=pipewire`). Observe: HAT node state 4 Hz for 60 s; ear; mpv log for `audio device failed`/track change; daemon `bt transport lost mid-play — stopping` vs btwatchd `Connected=false` timestamps; bookmark position before/after; then power the headset on within 150 s → blip resume. PASS: HAT node `suspended` throughout, zero audible HAT output, zero track advances, stop within ≤ 5 s of the BlueZ event, bookmark within ±5 s, blip resume plays on the headset at the same position 5/5. KILL: any HAT audio (one is enough), any track advance, any stream link to a non-pinned sink in the sampler.

**B3 — pinned target vs default-sink theft; phone as source.** (a) Pair a second speaker; let it self-connect while the target is alive (btwatchd kicks it after 3 s, `btwatchd.py:586-599`) — inside those 3 s start playback 10×. (b) Bond a phone and stream music from it into the box. (c) Move a vibb stream by hand with `wpctl` mid-play, then spawn again. PASS: 10/10 spawns link to the pinned node regardless of `wpctl status` default; phone streaming produces zero audio on HAT and headset and (with roles pinned to source-only) no transport at all; a hand-moved stream is not re-targeted next spawn. KILL: any spawn on a non-pinned sink; phone audio audible anywhere.

**B4 — suspend/release vs keep-alive=120.** Play 10 s, pause, wait 130 s; then play, pause, play within 60 s; then a track change while playing. btmon: count AVDTP Suspend/Start/Close/Abort, the headset chime (ear). Run identically on bluealsa. PASS: exactly one Suspend at 120 ± 5 s after pause; zero AVDTP PDUs and no chime for the in-window resume; zero Suspend on track change; counts equal to bluealsa. KILL: Suspend before 60 s, any Close/Abort, chime inside the window.

**B5 — engine alternation, double audio, orphan.** 20 cycles mpv → spotify → mpv (later → soloist). At each switch sample links after 2 s. Then `kill -STOP` the player parent (simulated wedge) and let the daemon's `_stop_child` run (`daemon.py:680-715`), then spawn. PASS: never > 1 running vibb stream linked to the sink; no EBUSY (expected trivially); the orphan case ends with the group gone and one stream. KILL: two audible sources at once, or a node that never suspends after stop (orphan holding it).

**B6 — RSS / CPU / wakeups, both stacks, same method.** Three states × 10 min: idle-suspended (no stream, transport released), idle-held (inside the 120 s window), streaming. Measure per process (`pipewire`, `wireplumber`, `pipewire-pulse` if present; `bluealsa`; `mpv`; `go-librespot`): RSS (`/proc/<pid>/status` VmRSS), CPU (`pidstat -u 60`), wakeups (`voluntary_ctxt_switches` delta / 60 s), plus system `vmstat 5` cs/in. Include the scan-barrage variant from the crash memory (one scan per 25 s, associated, on battery) and count xruns (`pw-top` / mpv log) — this is the `--audio-buffer=0.5` decorative-or-not test. PASS: standing RSS ≤ bluealsa + 40 MB; idle-suspended wakeups ≤ 10/s combined; streaming CPU ≤ baseline + 25 %; xruns under barrage ≤ baseline. KILL: idle-suspended > 50 wakeups/s (the idle campaign, `ui.py:4098`, `mpris.py:291-297`), RSS > +60 MB, or xruns > 2× baseline.

**B7 — live output switch with the cap.** bt → local → bt, 10× mpv, 10× go-librespot (session must survive: same track, position ±2 s). Observe mpv `volume` via IPC after landing on local; go-librespot volume via `/status`; btmon AVRCP `SetAbsoluteVolume`/VolumeChanged counts; audio follows within 2 s. PASS: mpv volume == `min(stored, cap)` 10/10; go-librespot capped 10/10 **once the design fixes NEW-1** (record the current uncapped value as evidence); zero vibb-caused AVRCP volume PDUs; session kept 10/10. KILL: any uncapped HAT landing, any AVRCP volume traffic from the switch, a session drop.

**B8 — policy self-test survives `apt full-upgrade`.** Run the self-test (I10) green; then in turn: remove the override fragment; flip `linking.follow-default-target`; restore default roles; re-enable sbc-xq; then a real `apt full-upgrade` (or `apt reinstall pipewire wireplumber`). PASS: each single drift is caught at the next boot with the screen/journal/`/status` signal, and the box's local landing is refused (per Q11); after the real upgrade the test is either green or loud. KILL: any drift that stays green.

**B9 — Soloist on the pinned sink; null sink for warming.** Start soloist with `--pipewire-device <pinned>`; play; `pw-dump`: its stream's target/link. Warming: retarget to the null sink; run 10 min. Then start soloist with a *non-existent* device name. PASS: linked to the pinned sink only; during warming both HAT and BT nodes stay `suspended` and btmon TX is flat for the whole run; with a bad target soloist plays nowhere (or soloistd kills it) — fail-closed. KILL: soloist landing on the default sink in any case; any node leaving `suspended` during warming.

**B10 — crash-heal path with PipeWire in the loop.** `sudo python3 pi/vibb/bt.py recover` (tier 1: `systemctl stop/start bluetooth`, `bt.py:241-243`); then simulate tier 2 (`rfkill block`, 2 s, `unblock`, `:255-263`); then tier 3 (`modprobe -r/hci_uart`, `:273-283`) and the serdev unbind/bind (`:187-223`). 5× each. Observe: hci0 re-added; headset reconnects; MediaTransport1 + `bluez_output` node appear; `wireplumber` never restarted; `vibb-mpris` re-registers (`mpris.py:272-281`). PASS: node back within 30 s of `bluetooth.service` active, 5/5 per tier, no WirePlumber restart. KILL: any tier needing a WirePlumber restart → `recover()` must gain that tier before cutover, and the failure is a finding against the design.

**B11 — codec/profile pin (NEW-4).** btmon SetConfiguration on every connect: codec SBC, bitpool == bluealsa baseline, no XQ; no HFP/HSP RFCOMM SLC; `api.bluez5.codec` in `pw-dump` matches. PASS: identical airtime profile to baseline in all 10 connects. KILL: any AAC/aptX/XQ negotiation or HFP connection.

**B12 — headset-initiated reconnect role (bonus, from the crash memory's open item).** While at it: headset off, start playback (box waits), headset on, `hcitool con` → CENTRAL or SLAVE. Not a PASS/KILL item; it settles a live question on the box's variable at zero extra cost.

---

## 4. Field cutover + soak plan

**Baseline on the CURRENT box first (7 days minimum, before any change):**
- Crash rate: `journalctl -k -g 'hardware error' --since <start>` count, `command 0x.* tx timeout` clusters (`bt.py:164`), `bt heal:` lines (`daemon.py:4757`), per **streaming hour** — derive streaming minutes from a 1-minute cron sampling `hciconfig hci0` TX bytes (`bt.py:125-133`; > 1 MB/min = streaming). Split home vs car.
- BT reconnect time: btwatchd `target dropped` → `steady:` → `output -> bt`; speaker off/on → first `steady`; blip-resume latency (`speaker back within the blip window`). Median and p90.
- RSS: `bluealsa`, `mpv` streaming, `go-librespot`; free memory at idle; zram usage.
- Boot-to-ready: `systemd-analyze`, first `/status` 200, first `steady:` with the headset pre-on.
- `/status` latency: 200 samples with `curl -w %{time_total}`, p50/p95, idle and streaming (the screen polls 1/s; `GO_STATUS_TIMEOUT` 1.5 s `daemon.py:4825`).
- AVDTP Suspend/Start per hour (btsnoop digest) — the keep-alive baseline.
- Battery: hours of BT playback per charge (memory: 5h04 on the old cell) — the wakeup budget in real units.

**Soak:** ≥ 14 days AND ≥ 20 streaming hours AND ≥ 5 evening sessions on the son's headset; include ≥ 3 car sessions only if the car is in scope for this generation (it is the worst peer). Keep the toggle rollback rehearsed (below) so the soak is cheap to abort.

**Abort criteria — any ONE sends the box back to bluealsa via the install toggle:**
1. Audible audio from the HAT without a person having chosen local (one event).
2. Two audio sources at once (one event).
3. A reconnect or heal that needed a WirePlumber/PipeWire restart (one event).
4. Policy self-test red at boot (one event).
5. `hardware error` per streaming hour ≥ 2× baseline **and** ≥ 3 events (small counts are noise; state this explicitly).
6. `/status` p95 > 2× baseline over a session; or RSS of pipewire+wireplumber growing > 20 MB across the soak.
7. Blip-resume failing (headset back inside 150 s, no resume) twice.
8. Any AVDTP Suspend/Start rate > 1.5× baseline (the keep-alive semantic drifting).

**Rollback drill — rehearsed on the bench BEFORE cutover, timed, and repeated once from a no-network state:**
1. `VIBB_AUDIO_STACK=bluealsa ./install.sh` offline (no `apt-get`, `install.sh:127-130`) → must complete.
2. Verify: `pipewire.service`, `pipewire.socket`, `wireplumber.service` masked (both service and socket); pipewire-alsa's `default` override gone; `/etc/asound.conf` back to `type bluealsa` with the MAC; `bluealsa` active with `--keep-alive=120`; `bluealsa-aplay -L` lists the headset; `a2dp_pcm_present` true via org.bluealsa; `tests/bt_parity.py` PARITY OK on the rig; `aplay -D vibb_bt` tone (`play.sh:99` pattern) audible; `pi/extra.sh --restore` set correct.
3. Reboot; headset auto-reconnects; play a card; `/status` icon correct.
4. Target: < 15 min including reboot. Record the exact command sequence in the docs before cutover day.

---

## 5. Questions the architect must answer (each changes the test plan)

1. **System-wide PipeWire+WirePlumber or a lingering user session?** Decides B1's unit ordering (`After=` for `vibb-bt-reconnect`, `install.sh:629`), the env/socket plumbing for root vibbd (`install.sh:1154-1158`), `$RUN_USER` go-librespot (`:542`) and soloistd, group memberships, and whether `restore-*` state exists at all.
2. **pipewire-alsa pcm names (`playback_node`) or native AOs (`--ao=pipewire`, go-librespot `audio_backend: pipewire`, soloist `--pipewire-device`)?** Decides whether `OUTPUT_PCMS`/`set_output`/`reopen_go_output` survive unchanged (SEVERE-3) and which `mpv_launch_flags.py` assertions are rewritten. Mixed is allowed but must be stated per client.
3. **How are `node.dont-reconnect` / `node.dont-fallback` delivered to every client** — pcm definition keys, `PIPEWIRE_PROPS` in each unit's environment, or per-client flags? The I2 unit test greps whatever you choose.
4. **Gate: MediaTransport1 presence (UUID `0000110a`, any state) for btwatchd/icon, plus node presence (long-lived `pw-dump -m` watcher) for spawn/retarget — or one predicate?** Decides the `fake_bluezd.py` extension and which of the 8 call sites use which.
5. **Node-name discovery:** how does `_route_alsa` (`bt.py:430-483`) learn `bluez_output.<...>` and the HAT node name (both version-dependent), and does the file keep the colon MAC for `:433-436` (NEW-5)?
6. **Cap semantics under a graph:** stay a per-engine clamp (`min()`, `output.py:22-41`) applied by vibb for mpv, go-librespot *and* soloist (fixing NEW-1), or a HAT-sink-level gain (a multiplier, changes what "35" means, but covers every client incl. a phone-driven Spotify session)? Never on the BT node (I8).
7. **WirePlumber profile:** defaults plus overrides, or a custom whitelist profile? Decides what the self-test asserts and how format-drift-proof it is.
8. **Pins for `bluez5.roles`, `bluez5.codecs`, `enable-sbc-xq`, `enable-msbc`, `enable-hw-volume`** — exact values, and the host-centric role naming verified on the bench (NEW-4, B11).
9. **Suspend timeout:** 120 s on bluez nodes only, or also the HAT (battery vs the extras' raw-`hw:` access, `extra.sh:72`)?
10. **Rollback toggle design:** env name, mask-not-remove, socket units, the ALSA `default` override, `extra.sh` restore set — and does `btbus` keep both gate backends behind it (I13)?
11. **Self-test failure action:** refuse the local landing only, refuse all playback, or warn only? The bedtime rule ("never a silent dead box", `PLAN-soloistd.md:222-225`) pulls one way, the no-blast rule the other.
12. **`pipewire-pulse`: installed or deliberately absent** (fail-closed Soloist fallback, B9)?
13. **Realtime:** `module-rt` with `LimitRTPRIO` in system mode, or no RT at all? It is the scheduling variable in the open crash model (C13) — the design should state which and B6 measures both if undecided.
14. **Who fixes NEW-2 (spotify pause confirmed before an mpv spawn)** — in `ORCH.play` under the lock, or in soloistd/player? It must exist before mixing is live.
15. **What runs `bt.py recover()`'s bluealsa `try-restart` (`bt.py:244-245`) under PipeWire** — nothing, or a WirePlumber tier if B10 finds one is needed?

---

# APPENDIX B — The 2026-09-01 QA register (verbatim, for the record)

The adversarial review that produced the NOT NOW verdict recorded in
`docs/NOTES-audio-stack.md`. Kept in full because its findings are this
plan's requirements list and its text otherwise lived only in a chat
session.

## VERDICT UP FRONT

**Do not migrate.** The proposal rests on a premise error, overturns a decision the plan already made twice (`docs/PLAN-soloistd.md:86-87`, `:481`), and pays a platform-migration cost through the box's single most field-hardened layer — to enable an engine that is *itself* still disqualified by an unresolved 90-day brick fuse (`docs/NOTES-soloist.md:518-524`).

---

## BLOCKER-0 — THE PREMISE IS FALSE

> "a bench spike proved PipeWire's ALSA sink CANNOT open bluealsa's plugin pcm — so any 'shim' approach is dead or unproven"

Half of that sentence is true and the other half is a rhetorical merge. What the bench proved (`docs/PLAN-soloistd.md:127-144`) is that **PipeWire's `api.alsa.pcm.sink` cannot open a plugin pcm** — it resolves a card index and `plug -> bluealsa` has none. The plan's own text then says the design **flips to PulseAudio**, which "passes device= to snd_pcm_open with no card lookup."

The PulseAudio shim is not dead. It is **untested, and untested only because the bench was the wrong machine** (`:146-155`: `pactl` there talked to pipewire-pulse, which deliberately omits `module-alsa-sink`). The rig even *detects and refuses* this exact false measurement (`bench/pipewire_shim_rig.sh:251-264`).

The test costs one command on a bare Trixie image or the box at a quiet moment — `bench/pipewire_shim_rig.sh pulse` (`:243-285`) — and it already includes the S3 device-release check. **Rejecting the shim as "dead or unproven" and adopting a platform migration instead is rejecting on absence of evidence, when the evidence is two hours away and the script is written.**

There is also a third option the plan already named and the proposal ignores (`:156-162`): the box speaker's pcm is `plug -> hw:sndrpihifiberry`, a **real card** — PipeWire can serve it directly. Asymmetric output (Soloist restricted to local/Sonos, bluealsa keeps BT) is strictly cheaper than full migration and needs zero BT changes.

---

## RANKED FINDINGS

### BLOCKER-1 — WirePlumber's stream-rescue re-instates the local fail-over the owner explicitly banned, at uncapped volume

Two independent safety decisions collide here, and PipeWire's default policy defeats both.

1. `pi/daemon.py:4880-4885` — *"NO local fail-over (e81a53b's keep-playing branch reverted, owner decision 2026-07-23) ... the box speaker suddenly blasting next to a kid wearing dead headphones is worse than a short gap in them."*
2. `pi/vibb/output.py:22-45` (`local_volume`) — the headphone level a parent set is capped to `local_fallback_cap` (default 35, `pi/player.py:543-545`) the moment audio lands on the HAT amplifier, because *"the loudest event this box can produce was, until now, the one action it offers in exactly that moment."*

Under full PipeWire, when the BT device disconnects the sink node is **removed**, and WirePlumber's default policy moves orphaned streams to the next default sink — the HAT. Nobody re-applies the cap: the cap is applied by vibb at spawn (`player.py:543-545`) and at live retarget (`daemon.py:1795-1801`), and a WirePlumber-initiated move goes through neither path. Net behavior: a headphone dropout produces **automatic full-volume playback from the box speaker next to a child's head**, which is precisely the two things the codebase forbids.

It is configurable off. That is not the point — the point is that a kids-safety invariant currently enforced by *the absence of a mechanism* becomes enforced by *a correctly-written config file in someone else's package*, subject to upgrades. That is a materially worse safety posture.

### BLOCKER-2 — WirePlumber is mandatory for BT, so the "scoped, no session manager" containment strategy is unavailable

PipeWire's `bluez5` monitor is loaded and driven by the session manager; `pipewire.conf` does not create BT nodes on its own. The plan's entire containment idea — "monitors and bluez5 OFF, one static sink, no session manager" (`docs/PLAN-soloistd.md:81-84`) — exists specifically to avoid adopting policy. **PipeWire owning Bluetooth means adopting WirePlumber's full policy engine**, i.e. the opposite of the scoping that made the shim palatable.

So the proposal is not "PipeWire instead of a shim." It is "a policy engine that makes autonomous routing decisions, inside a daemon whose entire BT design is an explicit, auditable state machine." Every one of vibb's ~12 hand-tuned BT behaviors becomes a negotiation with a second decision-maker that has no knowledge of `output.json`, `_BT_WAIT`, the radio lock, or the blip window.

### BLOCKER-3 — `audio_ready()` has no cheap, in-process replacement, and vibbd is stdlib-only

`audio_ready()` (`pi/vibb/output.py:174-186`) → `btbus.a2dp_pcm_present()` (`pi/vibb/btbus.py:372-388`) is the box's universal playback gate. It is called from:

- the stall watchdog's respawn loop (`daemon.py:585-600`)
- the crashed-child heal (`daemon.py:655`)
- `_bt_transport_ready()` (`daemon.py:4682-4689`), which gates `set_output`'s mpv retarget (`daemon.py:1781`), the go-librespot retarget (`daemon.py:1828`), `_kick_bt_connect` (`daemon.py:5124`), `_bt_wait_advance` (`daemon.py:5057`), and the `/status` BT icon at ~1/s (`daemon.py:2998-3006`)
- btwatchd's `_await_pcm` commit gate (`pi/btwatchd.py:428-450`)
- `bt.py`'s connect verification (`pi/vibb/bt.py:382-394`)

Today this has a **D-Bus** implementation (`btbus.py:593-618`) — the payoff of the whole PLAN-bt-dbus investment. PipeWire has **no D-Bus interface**; it is a custom protocol over a unix socket, with no stdlib binding. vibbd is stdlib-only on system python (`pi/sonosd.py:6-8` states the constraint explicitly; the venv exists precisely to keep it that way). So the replacement is either:

- fork `pw-dump`/`pactl` at ~1/s from `/status` — a full graph dump + JSON parse per poll, on the box where `daemon.py:2998-3006` already records a regression from forking `bluealsa-aplay` too often against a wedged controller; or
- a new venv sidecar with a PipeWire client, adding a process, an IPC hop, and a supervision problem to the box's most latency-sensitive gate.

**The one good mitigation, worth doing regardless of this decision:** gate on **`org.bluez.MediaTransport1`** instead. It exists on the system bus whoever owns A2DP — bluealsa *or* PipeWire — is arguably a truer "transport ready" signal than "a PCM is listed", and would make `a2dp_pcm_present` backend-neutral. That is a small, additive change to `btbus.py` that de-risks any future audio-stack move and costs nothing today.

### SEVERE-1 — The keep-alive tuning becomes a node-suspend setting with different semantics, and its *default* re-creates the crash trigger

`pi/install.sh:475-518` is a field-derived value with an explicit RF rationale: stock bluealsa tears the transport down the instant the last PCM client closes, so *every pause/play and episode change* forced a full AVDTP renegotiation — "signalling load on the SHARED wifi/bt radio (the Zero 2 W firmware-crash trigger), plus the headset's reconnect chime each time." 120s, deliberately not maxed, because a live-but-silent transport costs battery.

PipeWire's analogue is `session.suspend-timeout-seconds`, **default 5 seconds**. Out of the box, full PipeWire re-creates the exact failure this tuning fixed, on the box whose BT firmware crashes under coexistence load (`pi/vibb/bt.py:225-232`, `pi/daemon.py:5578-5584`). It is settable to 120, but:

- it is a different mechanism (node suspend vs. transport hold), so the 120s value is **not transferable** — it must be re-derived in the field;
- it interacts with WirePlumber's device/profile handling in ways the 120s was never validated against;
- the install-time detection logic (`install.sh:487-518`, which carefully re-reads the distro's own `ExecStart` and only rewrites on value change) is replaced by dropping a config fragment into a package-managed directory.

### SEVERE-2 — The transport-loss contract gets a second, faster, invisible detector

Today the contract is single-writer and ordered: BlueZ signal → btwatchd `_notify_lost` (`btwatchd.py:546-560`) → `POST /bt/lost` → `daemon._bt_transport_lost` (`daemon.py:4868-4905`) → guard on `current_output()=="bt"` → stop mpv / pause spotify → arm `_BT_WAIT` under a documented lock order → heal probe → `_bt_wait_watcher` (`daemon.py:5080`) → `_speaker_back` (`daemon.py:5016`) → `_bt_blip_resume` (`daemon.py:4839`).

Under PipeWire, **WirePlumber reacts to the same BlueZ event first**, on its own clock, and it acts on the audio graph directly. vibbd's pause arrives *after* WirePlumber has already moved or killed the stream. The observable result of a headphone drop becomes: brief blast on the HAT (BLOCKER-1), *then* vibbd's pause, *then* a blip-resume that resumes onto whatever WirePlumber currently considers default. Worse, `output.json` — the box's persisted "where sound goes" truth, read by `current_output()` (`output.py:105-112`) and by every guard above — can now be **silently wrong**, because a routing change happened without going through `set_output` (`daemon.py:1710-1875`).

Every UI affordance downstream inherits the lie: the BT icon (`daemon.py:3006`), the "disconnected — X: reconnect, A: play on the box speaker" popup (`daemon.py:4816-4824`), and the `bt_waiting`/`bt_lost`/`bt_ready` triple (`daemon.py:5093-5115`).

### SEVERE-3 — `set_output`'s deferred-switch protocol has no PipeWire equivalent, and the v0.0.7 live-reopen win is at risk

`daemon.py:1781-1790` is a load-bearing refusal: *"NEVER point a live mpv at a bluealsa device with no A2DP transport: it errors the track and skips to the next, over and over (field: 'jumps between episodes like crazy')."* Same rule for go-librespot at `daemon.py:1825-1830`, with the added RF reason: "the restart's wifi burst lands exactly during AVDTP setup on the SHARED radio (the coexistence load that crashes the Zero's BT firmware)."

This protocol works because vibb *names an ALSA pcm* and can therefore decline to name it yet. Under PipeWire both clients open one endpoint and routing is WirePlumber's decision. Recoverable by naming pipewire-alsa pcms with `playback_node` (so `output.py`'s `OUTPUT_PCMS` structure survives) — but the node name for a BT sink is `bluez_output.<MAC>.<n>`, which is MAC- and profile-dependent, so `bt.py:_route_alsa` (`pi/vibb/bt.py:430-465`) must be rewritten to discover and write it, and the "wait for the transport before naming it" invariant now has to be re-established against node-appearance timing rather than PCM presence.

Also at risk: `reopen_go_output` (`output.py:139-158`) — the v0.0.7 live output reopen that keeps the Spotify session across an output switch, which `NEXT-STEPS.md:100-135` recommended *deferring* the whole PipeWire idea in favour of. If the pcm→node binding cannot be re-pointed live, output switching regresses to restart + bookmark-resume, i.e. the migration **undoes** a shipped improvement while claiming to enable one.

### SEVERE-4 — Two PipeWire sessions, or one unsupported system-wide instance

`vibb-daemon.service` runs as **root** (`install.sh:1143-1162`, no `User=`), so `player.py` and every `mpv` it spawns are root. `go-librespot.service` runs as `$RUN_USER` (`install.sh:541-542`). PipeWire is a per-user session daemon.

So the migration needs either:
- a **system-wide PipeWire + WirePlumber**, which upstream explicitly discourages and Debian does not package as a supported configuration (custom D-Bus policy, custom units, and you own every future breakage); or
- a lingering user session (`loginctl enable-linger`) plus `XDG_RUNTIME_DIR`/`PIPEWIRE_RUNTIME_DIR` plumbed into a root daemon's child processes.

Neither is a config line. Both are new boot-order dependencies on a box with an explicit boot-shave culture (`install.sh:1009-1015` `DefaultDependencies=no` for the UI; `install.sh:1146-1152` deliberately *not* ordering the daemon behind the network; `tests/boot_bind_first.py`).

### SEVERE-5 — Boot-time BT readiness regresses

`install.sh:437-444` documents a fixed field bug: *"the box was DEAF to the headset's inbound reconnect for the first 25-40s of every boot."* The fix moved `rfkill unblock` into a `bluetooth.service` `ExecStartPre` so the radio listens from boot, and btwatchd's BOOT window (`btwatchd.py:11-14`, `:85-86`, 120s at 5s cadence) plus the poll fallback's boot branch (`install.sh:589-594`) assume the A2DP endpoint is up early — bluealsa is a plain system service ordered right behind bluetoothd (`install.sh:471-473`, `vibb-bt-reconnect.service` `After=bluealsa.service`).

Under PipeWire, the A2DP endpoint is registered by **WirePlumber**, which under the user-session model starts after `user@.service` — much later in boot. `_await_pcm` (`btwatchd.py:428-450`) will time out on early reconnects and fall through to the nudge/announce-anyway path, and the boot-window fail counter (`BOOT_FAIL_LIMIT=4`, `btwatchd.py:121-123`) will burn on "too early" failures it was designed to distinguish from "speaker away."

### MODERATE-1 — mpv's tuned flags: two survive, one changes meaning

Honest breakdown of `player.py:130-145`:

- `--audio-samplerate=44100 --audio-channels=stereo` (`:134`) — these are **mpv-side filters**, applied before the AO. They survive a PipeWire sink unchanged, and `tests/mpv_launch_flags.py` still passes. The silent-A2DP-audiobook bug does not return. (PipeWire would also resample independently, making them redundant-but-harmless — do **not** let that reasoning delete them; the comment at `:113-118` exists for a reason.)
- `--audio-buffer=0.5` (`:142`) — survives syntactically, **loses its purpose**. Its documented job is riding out RF gaps because "over A2DP the device buffer was ~100ms ... any coex hiccup on the shared radio clicked immediately." Under PipeWire, mpv's ring feeds the *graph*, and what actually reaches the radio is governed by PipeWire's quantum and the bluez5 headroom settings. The 0.5s no longer buys what the comment says it buys; the equivalent must be re-tuned in PipeWire's own knobs, in the field, on the shared-radio box. **This is a field-fix that silently becomes decorative** — the worst failure mode for a codebase this heavily commented.
- `--ao=alsa` (`:130`) — a startup trim ("skip the AO autoprobe"). Fine either way, but now points at pipewire-alsa, adding a hop.

### MODERATE-2 — WirePlumber becomes a third volume authority

The box's design is one volume number (`output.py:22-45`, `player.py:_apply_box_volume`, `daemon.py:1795-1801`, `pi/ui.py:2886` exposes the cap). WirePlumber persists and restores per-device and per-stream volumes from its own state directory. A restored device volume, or a restored stream volume for mpv, will fight `--volume` and can defeat `local_fallback_cap`. Add PipeWire-bluez5's AVRCP absolute-volume sync and the speaker's own hardware buttons become a fourth writer — on a box that already has an AVRCP bridge of its own (`pi/mpris.py`, `install.sh:604-610`) written specifically because the Skoda head unit's player polling *during live A2DP* is "the known channel-ops-while-streaming crasher on this chip."

### MODERATE-3 — A2DP-sink role and default-sink theft

WirePlumber enables both `a2dp_source` and `a2dp_sink` roles by default. Today a phone that pairs and streams into the box produces nothing, because vibb never opens a bluealsa sink PCM. Under PipeWire it produces a node, and depending on the policy scripts shipped by the distro (PulseAudio's `module-bluetooth-policy` auto-looped A2DP source to the default sink; WirePlumber's behavior is version- and config-dependent — **verify, do not assume**), it can produce audio. On a kids box with no pairing gate this is a new nuisance-and-security surface that intersects `vibb-security-gate` work.

Related and more mundane: WirePlumber picks the default sink by priority. BT sinks rank high. So "phone connects → becomes default → next mpv spawn lands somewhere vibb didn't choose" is a real class, mitigated only by pinning per-stream targets everywhere — which is exactly what today's ALSA pcm names already do, for free.

### MODERATE-4 — Resource honesty

The plan's own budget line is "~15MB, worst case ~25MB with wireplumber" (`docs/PLAN-soloistd.md:84`) — that was for the *scoped, session-manager-less* shim. Full PipeWire is a different number.

Realistic aarch64 headless RSS: `pipewire` ~10-15 MB, `wireplumber` ~15-25 MB (Lua scripting engine, many scripts loaded), `pipewire-pulse` ~8-12 MB. **~35-50 MB standing**, against bluealsa's ~3-5 MB — a net **+30-45 MB, roughly 7-10% of the ~430 MB usable** (`install.sh:906`). That headroom is already contested: the backup runs under `MemoryHigh=160M` (`install.sh:906-920`) and `vibb-ui` has been seen with a 31 MB swap peak (`install.sh:913-915`).

CPU: the honest answer is *unmeasured*, and that is itself the finding. bluealsa is app→SBC→socket. PipeWire is app→graph→resampler→SBC→socket, waking at the quantum (default ~21 ms) for the whole duration of playback, with extra context switches per period. On a box where the governing hypothesis for BT firmware crashes is **coexistence and scheduling load** (`bt.py:225-232`; `daemon.py:5578-5584` records latency spikes under BT coexistence starving go-librespot's control plane; `btwatchd.py:100`, `:328` and the whole `pi/vibb/radio.py` BUSY/PAGING protocol exist to shave RF and timing load), adding a real-time-scheduled graph process into the audio path is a change to the exact variable under investigation — while `vibb-bt-crash.md` still records the crash model as an **open question**.

Idle power: broadly acceptable. PipeWire suspends idle nodes and does not run the graph with no streams, so the steady-state cost is mostly the resident memory of two extra processes plus D-Bus/BlueZ monitoring. But note that the box's idle discipline is not "mostly acceptable" — `pi/idle.py`, the wifi-PS governor (`daemon.py:5576-5600`), the mpris tick fix (`mpris.py:291`), the sonosd cadence work (`sonosd.py:67`, `:79`, `:106`, `:696`) and `ui.py:4098` ("8x fewer wakeups") are a documented, itemized campaign. Two new always-on daemons with unaudited timer behavior is a regression *against the culture*, even if the milliamps are small.

### MODERATE-5 — bluealsa cannot coexist; the cutover is all-or-nothing

Both bluealsa and PipeWire register A2DP endpoints with BlueZ. The migration must remove/mask bluealsa, which invalidates `type bluealsa` in `/etc/asound.conf` — written by `bt.py:_route_alsa` (`pi/vibb/bt.py:430-465`) on **every speaker pair/swap**, with an explicit brown-out-safety `fsync` because *"an empty asound.conf is WORSE: both pcms gone, every output silent, and nothing heals it"* (`:459-463`). There is no partial rollout and no A/B on one box: the moment bluealsa goes, `a2dp_pcm_present`, `bluealsa-aplay -L`, the `/org/bluealsa` D-Bus tree, `_route_alsa`'s generated config, and every install.sh migration path (`install.sh:231-258`) go with it, simultaneously. `bt.py:recover()` also `try-restart`s bluealsa as part of the firmware-crash cure (`bt.py:244-246`) — the recovery sequence needs re-deriving too.

### FINE — What full PipeWire would genuinely buy

Stated fairly, because a review that only lists costs is not a review:

1. **Mixing eliminates a real bug class.** bluealsa's PCM is exclusive-open, which produced the "orphan mpv holds the PCM → 'Device or resource busy' for every later spawn" cascade (`player.py:551-558`, `daemon.py:686-697`) and forced the `killpg` escalation and the 8s SIGKILL timer. PipeWire makes that impossible. This is the single best argument for the migration.
2. **Live output moves without reopening a device** — the `NEXT-STEPS.md:100-135` "seamless BT↔built-in" item. But that item's own recommendation is *"Utsett"* (defer), and its motivation was substantially retired by go-librespot v0.0.7's live reopen (`output.py:139-158`).
3. Soloist works on both outputs, not just local.
4. bluez-alsa is a niche project; PipeWire is the maintained mainstream.

None of these is a *problem the box currently has*. (1) is already mitigated with working code and a test (`tests/stop_child_group_kill.py`).

---

## COLLISION POINTS (WirePlumber policy vs. vibb machinery)

| # | WirePlumber behavior | vibb machinery it fights | Consequence |
|---|---|---|---|
| C1 | Rescue/move streams when their sink node disappears | `_bt_transport_lost` no-fail-over rule, `daemon.py:4880-4885` | HAT plays automatically on headphone drop |
| C2 | Moved stream bypasses the volume-cap call sites | `local_volume`, `output.py:22-45`; `player.py:543-545`; `daemon.py:1795-1801` | Uncapped HAT volume next to a child |
| C3 | Node suspend after `session.suspend-timeout-seconds` (default 5s) | `--keep-alive=120`, `install.sh:475-518` | AVDTP renegotiation per pause = the documented Zero 2 W crash trigger |
| C4 | Default-sink election on node appearance | `set_output` deferred-switch refusal, `daemon.py:1781-1790`, `:1825-1830` | Routing changes mid-AVDTP-setup; the "skips 15 episodes in 3s" class |
| C5 | Routing decided outside vibb | `output.json` / `current_output()`, `output.py:105-112` | Persisted output truth silently diverges from reality; every guard downstream reads a lie |
| C6 | WirePlumber sees the BlueZ disconnect first | btwatchd `_notify_lost` → `_bt_transport_lost` ordering, `btwatchd.py:546-560` | vibbd's pause arrives after the graph already acted |
| C7 | No D-Bus surface | `a2dp_pcm_present` D-Bus backend, `btbus.py:593-618`; stdlib-only vibbd | The ~1/s playback gate becomes a fork+JSON-parse or a new sidecar |
| C8 | Per-device/per-stream volume restore | one-volume-number design, `output.py:22-45` | Third volume writer; cap defeatable |
| C9 | AVRCP absolute-volume sync in bluez5 | `pi/mpris.py` AVRCP bridge; `install.sh:604-610` | Channel-ops-during-A2DP on the crash-prone chip |
| C10 | `a2dp_sink` role enabled by default | no pairing gate on the box | Any phone in the house can become an audio source |
| C11 | User-session lifecycle | root vibbd + `$RUN_USER` go-librespot, `install.sh:541`, `:1154` | Two sessions or an unsupported system-wide instance |
| C12 | WirePlumber starts at `user@.service` | btwatchd BOOT window, `btwatchd.py:11-14`, `:85-86`, `:121-123`; `install.sh:437-444` | Boot-deafness regression; boot-fail counter burns on "too early" |
| C13 | Graph wakes at the quantum during playback | RF/scheduling audit culture, `radio.py`, `daemon.py:5576-5600`, `btwatchd.py:100`, `:328` | Adds load to the exact variable in the open crash model |

---

## TEST DAMAGE

156 test files in `tests/`. 87 mention bt/output/mpv/pcm at all; **26 are structurally coupled** to bluealsa/ALSA-pcm semantics and would need rewriting or would silently become meaningless:

`bt_lost_pause_recover.py`, `bt_output_policy.py`, `bt_avdtp_refusal.py`, `bt_stall.py`, `bt_play_kick.py`, `bt_state_fsync.py`, `bt_parity.py`, `fake_bluezd.py`, `output_reopen.py`, `output_switch_resume.py`, `output_bt_quiet_marker.py`, `go_output_rebuild.py`, `go_restart_dedup.py`, `mpv_launch_flags.py`, `mpv_mash_rollback.py`, `local_volume_cap.py`, `player_crash_heal.py`, `status_bt_probe_local.py`, `stop_child_group_kill.py`, `orch_lock_io.py`, `boot_resume_guard.py`, `sonos_renderer.py`, `spotify_bitrate.py`, `extras_wrapper.py`, `ui_poller.py`, `wifi_reconnect.py`.

Three categories, with the third being the dangerous one:

1. **Break loudly (fine).** `fake_bluezd.py` exports `org.bluealsa` and its `PCM1` objects; `bt_parity.py` compares `a2dp_pcm_present` across backends. These fail immediately and honestly.
2. **Need mechanical rewrite.** `output_reopen.py`, `go_output_rebuild.py`, `output_switch_resume.py`, `bt_output_policy.py` — all assert on pcm-name strings and the reopen/retarget contract.
3. **Keep passing and stop meaning anything — the real hazard.** `mpv_launch_flags.py` pins `--audio-samplerate/--audio-channels` and will keep passing while `--audio-buffer=0.5` quietly stops doing its documented job (MODERATE-1). `local_volume_cap.py` pins `local_volume()` and will keep passing while WirePlumber moves streams around it entirely (BLOCKER-1/C2). `bt_lost_pause_recover.py` pins vibbd's pause-and-arm behavior and will keep passing while WirePlumber wins the race to the audio graph (SEVERE-2/C6). **A green suite after this migration would be actively misleading**, which for this codebase — where the tests *are* the memory of the field bugs — is the worst outcome available.

**New rig required.** Nothing in `tests/` can validate a PipeWire BT path, because none of the collisions above are observable in-process. You would need a bench Pi with a real BT speaker and a scripted physical-event harness: power the speaker off mid-track and assert the HAT stays silent (C1/C2); pause for 130s and assert no AVDTP renegotiation in the BlueZ log (C3); connect a phone and assert nothing plays and the default sink does not move (C4/C10); cold-boot with the speaker already on and measure time-to-first-audio against today's baseline (C12); and a long-run soak measuring `hci0: hardware error 0x00` frequency against the pre-migration rate (C13) — which, given the open crash model in `vibb-bt-crash.md`, needs weeks of field data, not an afternoon.

---

## RISK/REWARD VERDICT

**Not justified.** The chain of contingency is:

> full-PipeWire platform migration → so Soloist can run → which is a contingency → for one account → whose need is already met on Sonos today → and Soloist is *itself* still disqualified by a 90-day brick fuse on a bedtime appliance (`NOTES-soloist.md:518-524`, unresolved).

Four conditionals deep, and the migration is the most expensive and least reversible link. Every other link has a documented rollback (`PLAN-soloistd.md:110-112`: "Rollback = re-run install.sh"). This one does not: bluealsa cannot coexist (MODERATE-5), so the cutover is atomic across `asound.conf`, `btbus`, `bt.py`, `btwatchd`, `install.sh` and the recovery path, on the box's most field-hardened layer, with roughly 20 documented field fixes (each carrying a dated field-log citation) either dead, re-derived, or silently decorative.

This also violates two stated project norms: **`vibb-diagnose-before-fixing`** — the BT crash model is explicitly an open question, and the correct move is to measure, not to replace the layer under investigation; and **`vibb-scope-discipline`** — a platform migration is the maximal answer to a request whose minimal answer is one untested config line.

The one honest counter-argument is BLOCKER-2's inverse: if you *ever* migrate, you must adopt WirePlumber, so a scoped-PipeWire "toe in the water" is not available. That is an argument for the migration being a **hardware-refresh-generation decision** — a box with real RAM headroom, a controller without a firmware-crash history, and a deliberate re-derivation of every field fix — not for doing it now on a Zero 2 W to unblock a contingency.

---

## THE CHEAPEST PATH TO THE ACTUAL GOAL

The goal is *the son's Spotify account playing on the box*. Ranked by cost:

**0. Today, zero code — Sonos.** `pi/sonosd.py:35` and `:490-535`: the `spotify_sharelink` kind hands the URI to the Sonos speaker via SoCo ShareLink, and **Sonos owns the queue** using the account linked in the Sonos app. `daemon.py:1419-1480` (`_sonos_start_spotify`) already routes box targets there, and `renderer` is orthogonal to `output` (`daemon.py:1075-1082`). Link the son's account in the Sonos app and his content plays from the box's cards, today, with no code and no risk. The only gap is that it requires a Sonos in range.

**1. Two hours — run the PulseAudio test that was never run.** `bench/pipewire_shim_rig.sh pulse` (`:243-285`) on a bare Trixie image or the box at a quiet moment. If `module-alsa-sink device=vibb_bt` opens (the expected answer — PA passes the string to `snd_pcm_open` with no card lookup) and S3 shows the device is released when idle, then the Soloist audio question is **closed with a ~10-line additive config**: bluealsa untouched, zero field fixes at risk, PA running only while Soloist runs, and instant rollback. **This test is the only thing standing between the current design and a settled answer. Do not decide anything else until it has run.**

**2. If PA fails — asymmetric, as the plan already sketched** (`PLAN-soloistd.md:156-162`). The HAT's pcm is `plug -> hw:sndrpihifiberry`, a real card, so PipeWire *can* serve it (proven by the same bench that killed the plugin-pcm path). Soloist becomes available on local/Sonos output only; BT stays bluealsa; `set_output` refuses Soloist entries when `output=="bt"` with the existing closed refusal shape. Bounded, reversible, no BT layer touched.

**3. Regardless of the above — make the gate backend-neutral now.** Replace `a2dp_pcm_present`'s implementation with an `org.bluez.MediaTransport1` presence check (`btbus.py:372-388`, `:593-618`), keeping the function signature and both existing tests. Small, testable against `fake_bluezd.py`, useful today, and it removes BLOCKER-3 from any future audio-stack decision.

**4. Full PipeWire — defer to a hardware generation.** Revisit only when the box is not a Zero 2 W, the crash model is closed, and the migration can be budgeted as a project with its own bench rig — not as a side effect of an engine swap that is itself parked.

---

# APPENDIX C — Architect consistency pass (verbatim, 2026-09-03, tree at `57e07f8`)

Three Phase 0 commits landed while this pass ran (`42893ea` transport gate/shadow, `cd5b106` `pi/vibb/audio.py` resolver, `57e07f8` NEW-1 cap before play). Findings are against that tree; the commit order starts after them. Line numbers: `daemon.py` unchanged; `player.py` +16 below `:263`; `btbus.py` per `42893ea`.

## 1. Findings and decisions

**a. AM-7 mechanism (what survives of the self-test plumbing).** Decision: one boolean, `audio.cap_everywhere()` = `selftest_state().get("verdict") == "fail-safety"`, read from `POLICY_FILE` (`/run/vibb-audio-policy`, JSON, tmpfs) with an mtime-cached read so the 1/s readers never parse; `/status.audio_policy` is the verdict string, key-guarded like `bt_connected` (`daemon.py:2997-3006`) so bluealsa boxes emit nothing. The cap bypass is one kwarg on the pure rule: `output.local_volume(stored, pcm, cap, everywhere=False)` — `if not cap or (pcm != OUTPUT_PCMS["local"] and not everywhere): return stored` — keeping `tests/local_volume_cap.py:36-40` green. Call sites pass `everywhere=audio.cap_everywhere()`: mpv spawn `player.py:557-559`, `_apply_box_volume` `player.py:162-185` (now capped, landed in `57e07f8`), `daemon._local_volume` `:163-166` (which feeds the live retarget `:1799-1802` and the post-reopen re-apply below), and `Orchestrator.volume()`: `cap = load_settings()["volume_cap"]` at `:992` becomes `min(volume_cap, local_fallback_cap)` only when `cap_everywhere()`, both clamps `:1035` and `:1047` unchanged otherwise. Delete from the plan: the K-table row "local-landing refusal in `set_output`/`play`" (`PLAN:699`), `local_landing_allowed()` in the signature block (`:694, :754`), the I10 test row clause (`:730`), and mark B.6's failure-action paragraph (`:433`) and Q11 (`:800`) superseded by AM-7. Nothing in `set_output`/`play` reads the verdict; the only daemon-side consumers are the cap sites and `/status`.

**b. AM-22 vs probe 3 / default nodes.** `main-embedded` disables `hooks.default-nodes.state` (persistence) only; the find/apply hooks stay on, which is why the bench saw a `*` default (HDMI). With AM-23 (`find-default`/`find-best` disabled) that election is inert for linking, so it is harmless — nothing in vibb reads or sets a default, and no assertion may depend on the `default` metadata being absent. Probe 3 (`PLAN:77`) survives as written under AM-8 ("no `default` object = PASS"), but its set is racy: WirePlumber's apply hook owns `default.audio.sink` and may overwrite it immediately. Decision: probe 3 sets `default.configured.audio.sink` (the client-facing key) to the sibling null sink, asserts the pinned stream did not move, then deletes it; the targetless probe (assertion 1) stays the real hook guard. Assertion 5 keeps "no restore-stream metadata" (`hooks.stream.state` off) but must not mention `default`. `wpctl status`'s election is harmless with AM-23; add one RF-class line asserting `hooks.linking.target.find-default`/`find-best` are absent from `wpctl status`'s hook list if 0.5.8 exposes it, else hash the fragment (already the plan's fallback).

**c. AM-3 vs boot_fails.** `_attempt_failed` (`btwatchd.py:707-724`) only exempts `NotReady`. With no A2DP endpoint yet, BlueZ's `Connect()` on a paired headset takes two shapes: `NotAvailable` (no connectable profile — counts as a boot fail) or an ACL-only AVRCP connect that drops (`:239-271`: `_committed` False → `refusals += 1`, ladder climbs, five in a row parks). The nudge (`:428-465`, `:471-512`) covers the second shape within 10 s; the first burns `BOOT_FAIL_LIMIT` at 5 s cadence (`:121-123`). One-line guard, stack-neutral: in `_attempt_failed`, `if "NotReady" not in detail and "NotAvailable" not in detail and now - self.boot_started >= BOOT_ENDPOINT_GRACE_S:` with `boot_started` stamped in `enter_boot` (`:357-364`) and `VIBB_RECON_ENDPOINT_GRACE=15` (bounded by B1's measured WirePlumber init). Under bluealsa the endpoint is up within ~1 s, so the grace never changes a verdict there; pin in `bt_output_policy.py` style.

**d. AM-14 vs restart dedup / blip rebuild.** Yes, the player-child restart must mark itself: `paths.note_go_restart()` (`paths.py:65-71`, already importable in player.py via `vibb.paths`) right after the `try-restart`, because `_go_output_rebuild`'s `fresh` test honours the cross-process marker (`daemon.py:4976-4977`) and would otherwise issue a second restart on a coincident blip resume (`:4996-5006`) — the 2026-07-17 storm class. `_net_changed` (`:3051-3055`) only reads the in-process stamp, so a player-initiated restart does not dedup a net-change restart; that race is bounded by the 60 s cooldown and acceptable. The supervisor (`:5163-5254`) never fights it: `try-restart` on a parked unit is a no-op, which is the desired behaviour offline. Two spec corrections the plan's pseudo-code misses: (1) `spotify.status()` swallows every `OSError` and returns `{}` (`spotify.py:195-199`), so a timed-out status reads as "no track" → True → spawn, the exact wedge; the loop needs a raising probe (`spotify.status_strict(timeout)` = the same `urlopen` without the except, cache untouched) and must classify via `getattr(e, "reason", e)` since `urlopen` wraps `ConnectionRefusedError` in `URLError` and surfaces read timeouts as bare `TimeoutError`; (2) the restart must be `systemctl --no-block try-restart go-librespot` — `go-librespot.service`'s `ExecStartPre` waits up to 60 s for DNS (`install.sh:553`), and a blocking call sits on the tap→audio path in the player child. After the restart, one more ≤1 s probe: refused/no-track → spawn.

**e. AM-10 walk (btwatchd announce → `set_output(bt, fallback=True)`).** btwatchd commits once per transition (`_output` dedups on `self.announced`, `btwatchd.py:520-522`) → `POST /output` (`daemon.py:3619-3620`) → `set_output` → sonos guard `:1713-1722` → `pcm` at `:1723` → **[new, outside `ORCH.lock`]** `if device == "bt" and fallback and audio.stack() == "pipewire": audio.ensure_bt_route(mac)`: read the file; if MAC and a non-`UNRESOLVED` node are present, one `pw-dump` (≤1 per announce, ~30-60 ms) confirms the pinned name still exists; rewrite only when it differs, under `acquire_process_lock(blocking=False)` — `None` means `bt.py` owns the radio and will write the route itself (`bt.py:396-398`), so skip, never block the HTTP thread; unique tmp `ASOUND + f".tmp.{os.getpid()}"`, fsync, `os.replace` → ≤1 rewrite. Then the existing `:1732` branch (output already bt): deferred mpv apply gated on transport AND `sink_ready` (AM-11), then exactly the one live reopen at `:1749`. If output was local, the full path `:1757+` runs with the route already current. Count per reconnect: 0-1 asound rewrites, 1 reopen on the announce path — identical to today; the second reopen from `_bt_blip_resume` → `_go_output_rebuild` (`:4858-4859`, `:4980`) is pre-existing and unchanged, and `bt.py connect()`'s own `_route_alsa` reopen (`:472-479`) only runs on a user-initiated `use`, also as today. AM-10 adds no reopen.

**f. AM-9 fail-closed exit vs the crash budget.** `_heal_crashed_child` treats any nonzero rc as a crash (`daemon.py:641`) and charges the budget at `:660` only after `_audio_ready()` passed (`:655`); with `sink_ready` folded into `audio_ready()` the "node absent" case waits inside `BT_RESUME_S` without charging, but the respawn that follows the node's appearance is charged, and two flaps silence the box. Decision: `player.SINK_WAIT_EXIT = 75` (EX_TEMPFAIL), one log line, no now-playing rewrite; in `_heal_crashed_child` `if child.poll() != SINK_WAIT_EXIT: self._crash_respawns += 1` — everything else (window, published intent `:648-656`, `_audio_ready` gate) unchanged, so a rc-75 child is respawned exactly when the node exists and never burns the 2/boot budget; the stall-watchdog respawn (`:609-614`) already gates on `_audio_ready()` and touches no budget. The player publishes `now-playing.json` with `paused: False` before the wait (`player.py:509-523`), which is what lets the healer see intent; keep that order. `play_spotify` gets the same ≤5 s wait before `/player/play` for symmetry (exit 75; no healer for spotify, `:646`).

**g. AM-15 `vibb_closed`.** A targetless pipewire pcm is closed only by the WirePlumber hooks (bench s1d: KILL without AM-23) — one layer, the one most exposed to package drift. A pinned non-existent node fails at `snd_pcm_hw_params` (s2d) through the client-side `dont-fallback` property, delivered twice (client.conf.d + `PIPEWIRE_PROPS`), independent of the hooks. Decision: `pcm.vibb_closed { type pipewire server "/run/pipewire/pipewire-0" playback_node "vibb-closed-never" }` — same mechanism as `audio.UNRESOLVED` (`audio.py:24`), distinct name so a log line says which it was. The self-test's targetless probe stays as the hook guard. Extras: `extra.sh --run` exports `VIBB_ALSA_DEFAULT=hw:sndrpihifiberry` after stopping the trio; nothing in `pi/` opens ALSA `default` (grep clean), so `pcm.!default` is written in pipewire mode only, and in bluealsa mode only when `/etc/alsa/conf.d/99-pipewire-default.conf` exists (a box that has been through the migration) — the production box's `asound.conf` stays byte-identical.

**h. AM-17 hw-volume=true vs I8.** Consistent: I8 forbids vibb writing a bluez node's volume; hw-volume only governs how PipeWire mirrors the headset's AVRCP level and writes `MediaTransport1.Volume` on node-volume changes, which no vibb path makes (mpv softvol `player.py:143`; go-librespot software volume, no `mixer_device` in `install.sh:264-286`). The self-test's gain assertion applies to the HAT node only; it must never assert the bluez node's volume (it will mirror the headset). One new pin worth adding to I8: pipewire-alsa's ctl plugin maps `Playback` to the default sink, so `no_volume_writer.py` also greps `pi/` for `amixer`/`snd_mixer`. Code does nothing with the value: install.sh carries it as `WP_HW_VOLUME=true`, `wp_policy_fragment.py` asserts the fragment matches the variable, and if S4 flips it the change is one variable plus N10's line ("headset buttons lost").

**i. Rig vs §A/§B — install.sh is written from the rig (`pipewire_platform_rig.sh:172-353`).** Differences: `pipewire.socket` adds `DirectoryMode=0750` (rig `:199`); `pipewire.service` drops `RuntimeDirectory=`/`RuntimeDirectoryMode=` (AM-1), `PIPEWIRE_CONFIG_DIR` (AM-21, `PLAN:225`) and `StateDirectory=` (rig makes the dirs at `:184-185`), `Nice=0` not `-11` (AM-4, `PLAN:229,256,277,804`); `wireplumber.service` is `BindsTo=pipewire.service` + `After=pipewire.service dbus.service` + `WantedBy=pipewire.service` (no `Requires=`), `ExecStart=/usr/bin/wireplumber -p main-embedded` (AM-22), `Nice=0`; no `bluetooth.service.d/vibb-after-wp.conf` (AM-3; delete `PLAN:287-291, :643, :645, :725`); `10-vibb.conf` and `client.conf.d` identical to §B; `50-vibb.conf` extends `main-embedded` with only `hardware.video-capture`, `monitor.alsa-midi`, `monitor.bluez-midi` and the four `hooks.*.state` disables (`rig:283-293`) — §B's 20-name profile block (`PLAN:305-331`) is dead text; settings block identical; `bluez5.roles = [ a2dp_sink ]` (rig default, peer-centric; §B `:347` says `a2dp_source`), `bluez5.enable-hw-volume = true` (§B `:353` false); `51-vibb-hooks.conf` adds `hooks.linking.target.find-default/find-best = disabled` (AM-23; merge into one file); rules identical. Neither rig unit carries `PIPEWIRE_PROPS` (AM-5 belongs on vibb-daemon/go-librespot/soloistd, not the audio units). Enable order `socket → service → wireplumber` (`rig:373`); stop/mask order the reverse. Verify tags resolved by S1-S3/S5: `stream.properties` reach pipewire-alsa (s3b); `server`+`playback_node` honoured, `target.object` set (s2a); no rescue (s1c); errno shape = write error (s2c); pinned ignores default (s1d); targetless needs AM-23 (s1d); all eight settings names (s1a); prop keys `alsa.card_name`/`api.alsa.card.name` and node-name shape (s5); `monitor.alsa.rules update-props` works; `pipewire` user reaches org.bluez (s3a); absent target fails at hw_params (s2d); AM-21/22/23 names. Still open: S4 (roles naming → `bluez_output.*`, codec sbc, suspend 120 on the bluez node, no 110b/`bluez_input`, dummy-avrcp-player, hw-volume buttons, `bluez5.default.rate` key), S3c crash survival of AM-1/AM-2 on a real flash, the HAT node's exact name on the Zero (resolver reads it, so informational), go-librespot live reopen through pipewire-alsa (s6) and `/player/volume` with no track (AM-13 belt — already tolerated by `player.py:186-188`'s `except OSError`), soloist binding (s7, Phase 3), `--audio-buffer=0.5` plugin ring size, `remote.name` without env (s3a's "without env" line was not recorded — keep AM-5's env belt mandatory), `DBUS_SESSION_BUS_ADDRESS=disabled:` journal-noise line, B10 re-registration tiers, all RF/RSS numbers.

**j. New: the landed gate ignores the stack.** `GATE_MODE` is env-only, default `shadow` (`btbus.py:389`); under pipewire, shadow answers with PCM1 → `_managed("org.bluealsa")` raises (no such name) → cli `bluealsa-aplay -L` against a masked daemon → False forever, so every gate site reads "no transport". Decision: `a2dp_pcm_present` returns `a2dp_transport_present(mac)` when `GATE_MODE == "transport" or audio.stack() == "pipewire"` (lazy import; one line at `:395-397`), plus `Environment=VIBB_BT_GATE=transport` on the units as belt — the code coupling is required because `play.sh`/ssh invocations of `bt.py` carry no unit env. Also AM-12 criterion (c) (a <3 s transport flicker) is unobservable at `SHADOW_S=10`; make it `VIBB_BT_GATE_SHADOW_S` and set 1 on `vibb-bt-reconnect` only (its `_await_pcm` polls 1/s for ≤10 s per connect — bounded), 10 on vibb-daemon.

**k. New: F-table rows still owed after `57e07f8`.** The post-reopen re-apply on local in `set_output` (`daemon.py:1831`) and `_go_output_rebuild` (`:4980`) is not in the tree; it is stack-neutral and belongs in Phase 0 (commit 1 below). `local_volume_cap.py:72-80` and `spotify_volume_before_play.py` cover only the player side.

## 2. Commit order for `pipewire` (after `57e07f8`)

Invariant stated per commit as **P:** suite green + production box (stack unset/bluealsa) unchanged, with the reason. CP = safe to cherry-pick to `main` now.

1. **daemon: re-apply the cap after a go-librespot reopen onto local.** `daemon.py`: helper `_go_volume_cap(pcm)` (POST `/player/volume` with `_local_volume(self._volume_setting(), pcm)` scaled by `volume_steps`, outside `ORCH.lock`), called after a successful `reopen_go_output` at `:1831` when `device == "local"` and in `_go_output_rebuild` after `:4980` when `current_output()["output"] == "local"`. Test: `tests/local_volume_all_paths.py` v1 (fake go HTTP: reopen onto local → capped POST, onto bt → none). ~60 lines. **P:** adds one POST on a path that already reopens; bt path untouched. CP.
2. **player: confirm Spotify paused before an mpv spawn; restart a wedged API (NEW-2, AM-14).** `player.py:448-454` → `_confirm_spotify_paused(budget_s=2.5)` per finding d (strict status probe, `.reason` classification, `--no-block try-restart`, `paths.note_go_restart()`). `spotify.py`: `status_strict()`. Test: `tests/spotify_pause_confirm.py` (slow pause → `paused` seen before `Popen`; timeout wedge → restart + marker, spawn after; refused → immediate; "no track" → immediate; never a restart on refused). ~90 lines. **P:** the common case (pause answers <1 s) is today's call plus one status read; the wedge case replaces double audio with 2.5 s + a restart. CP.
3. **btbus: the gate follows the stack; shadow cadence tunable (finding j).** `btbus.py:389-397`, `tests/bt_transport_gate.py` case 6 (stack pipewire → transport answers even in shadow). ~20 lines. **P:** `audio.stack()` is bluealsa on main → no branch taken. CP.
4. **output/btwatchd: readiness under pipewire = transport AND sink node.** `output.audio_ready()` `:174-186` (bt: `a2dp_pcm_present` AND `audio.sink_ready("bt", mac)`; local: `_i2s_card_present()` AND `sink_ready("local")`, pipewire only); `btwatchd._await_pcm` `:438-442` ANDs `sink_ready` under pipewire, docstring. Test: `tests/audio_ready_pipewire.py` (stubbed `pw_dump`, both stacks). ~40 lines. **P:** every new branch is behind `audio.stack() == "pipewire"`; `bt_output_policy.py`, `player_crash_heal.py` unchanged.
5. **bt: `_route_alsa` resolves nodes under pipewire; `route` verb; recover units.** `bt.py:430-483` stack branch (`audio.resolve_route(mac, tries=10, delay=1.0)`, node-aware idempotence, colon MAC kept), unique tmp name `ASOUND + f".tmp.{os.getpid()}"` (both stacks), `route` verb in `main()` `:672-730` (MAC from `MAC_FILE` or `asound_text(None, None, None)`), `recover()` `:244-245` → `audio.recover_units()` (+ `VIBB_BT_HEAL_RESTART_WP`), debug hint `:393-394`. Tests: `bt_state_fsync.py` run twice (bluealsa as today; pipewire with `resolve_route` stubbed: colon MAC, one fsync, no rewrite on repeat, one rewrite on a node rename), `go_restart_dedup.py` unchanged. ~90 lines. **P:** bluealsa branch is today's template verbatim; the tmp rename is invisible.
6. **audio/daemon: `ensure_bt_route` on the announce, file-only and locked; `sink_ready` gates the deferred apply (AM-10/11).** `audio.ensure_bt_route(mac)` per finding e; hoist after `daemon.py:1723`; AM-11 at `:1735`. Tests: `tests/asound_second_writer.py` (two concurrent writers, flock spy, never a truncated file), `tests/output_announce_route.py` (announce → ≤1 `pw-dump`, ≤1 rewrite, reopen count equals today's). ~70 lines. **P:** guarded by `fallback and device == "bt" and stack() == "pipewire"`; `output_bt_quiet_marker.py`, `orch_lock_io.py`, `output_switch_resume.py` unchanged.
7. **player/daemon: the ≤5 s sink wait fails closed with exit 75; the healer never charges it (AM-9).** `player.py` before `:559` (and before `/player/play`), poll 0.5 s; `daemon.py:660` skip for rc 75. Tests: `tests/player_sink_wait_fail_closed.py`, `player_crash_heal.py` case 13. ~45 lines. **P:** wait runs only under pipewire; rc 75 never occurs on main.
8. **install: `VIBB_AUDIO_STACK` toggle, pipewire user, the rig's units and fragments.** Parse the env, write `/etc/vibb/audio-stack`; pipewire branch: packages (missing-only), `groupadd`/`useradd` + dirs (`rig:182-186`), three units and four fragments verbatim from `rig:190-338` (51-hooks merged into 50; `WP_ROLES=a2dp_sink`, `WP_HW_VOLUME=true` as variables), `systemctl mask --now bluealsa.service bluealsad.service`, enable socket → service → wireplumber, keep-alive block skipped. ~180 lines (heredocs). **P:** with the stack unset/bluealsa the whole block is skipped; the only new artefact is the `audio-stack` file containing `bluealsa`.
9. **install: unit env lines, `After=` re-point, asound via `bt.py route`, `pcm.!default` + `vibb_closed`, extra.sh.** `Environment=VIBB_AUDIO_STACK= PIPEWIRE_RUNTIME_DIR=/run/pipewire PIPEWIRE_PROPS={...} VIBB_BT_GATE=transport` on vibb-daemon `:1154-1158`, vibb-bt-reconnect `:626-641`, go-librespot `:541-556` (pipewire mode only); `After=bluetooth.service wireplumber.service`; `bt.py route`; `pcm.!default`/`vibb_closed` per finding g; `extra.sh:41-42, :72, :112-113` gain the trio + `export VIBB_ALSA_DEFAULT` under pipewire. Tests: `extras_wrapper.py` pipewire-mode run, `tests/install_unit_order.py` (I5), `audio_client_props.py` half (PIPEWIRE_PROPS on three units). ~110 lines. **P:** every write is inside the pipewire branch; `extras_wrapper.py` default run asserts today's set.
10. **install: the rollback branch.** bluealsa mode when the pipewire units exist: `disable --now` + `mask` wireplumber → pipewire.service → pipewire.socket, `rm` `99-pipewire-default.conf`, unmask + enable bluealsa, keep-alive block as today, `bt.py route` back to `type bluealsa`, `After=` back, `bt-quiet` untouched. Test: `tests/audio_stack_toggle.py` (I13, fake `systemctl` both directions, order asserted). ~80 lines. **P:** the branch triggers only when a pipewire unit file exists.
11. **audio: the policy self-test (I10).** `policy_selftest()`, `selftest_state()`, `cap_everywhere()`, `POLICY_FILE`, cookie tracking (AM-8), probes per B.6 with finding b's probe-3 key; daemon: thread at `main()` `:5754+` (pipewire only, ≤60 s socket wait, mtime rate limit), re-run after `_bt_recover` `:4663-4679`, `POST /audio/selftest`, `/status.audio_policy`. Test: `tests/audio_policy_selftest.py` (canned `pw-dump`/`wpctl settings`; good + each single drift → class; cookie re-run; rate limit). Split 11a (audio.py + test, ~150) / 11b (daemon wiring, ~50). **P:** thread not started under bluealsa; `/status` key absent.
12. **cap everything on `fail-safety` (AM-7).** `output.local_volume(..., everywhere=)`, the five call sites and the `volume()` clamp per finding a, ui.py screen line. Tests: `local_volume_all_paths.py` v2 (I1 full enumeration + `everywhere` on every path, `volume.json` untouched), `local_volume_cap.py` premise. ~80 lines. **P:** `cap_everywhere()` is False without `POLICY_FILE`.
13. **pins: I2 `audio_client_props.py` (spawn argv targets + fragment greps), I4 `output_file_single_writer.py`, I7 `wp_policy_fragment.py` (reads `WP_HW_VOLUME`/`WP_ROLES` variables), I8 `no_volume_writer.py` (+ `amixer`/`snd_mixer`), docstrings (`stop_child_group_kill.py` NEW-7, `mpv_launch_flags.py:41-47` `--audio-buffer` split).** ~150 lines of tests. **P:** tests only.
14. **docs: PLAN amendments AM-24..AM-31 from this pass** (a-k above), the K-table and `audio.py` signature block corrected, §A/§B marked "rig is the source", the verify-tag status table from finding i. **P:** docs only.

Field test on the spare Zero starts after commit 10 (platform complete, self-test still absent); commits 11-13 land before the ≥14-day soak begins. soloistd (Phase 3) follows and is out of scope here.

---

# APPENDIX D — QA pass on the Phase 3 decisions D1–D3 (verbatim, 2026-09-04, tree at d0ce095)

Scope respected: the soloistd design (dialect sidecar, exit-10 latch, walk, 80-window, whole-file cache) is taken as settled. Everything below is about how D1–D3 sit on the real code.

---

## D3 — warming on library ADD

### 1. Preemption / bookmark poison / play_origin — **NEEDS-CHANGE**

**Evidence.**
- The abort itself is free: every kid action reaches the engine through the dialect (`daemon.py:2304-2325 _spot_control` → `spotify_command`; `player.py:220-330 play_spotify` → `/player/play {uri, skip_to_uri, position}`). The sidecar can abort the walk on *any* inbound dialect command with no daemon change — as long as it serializes "abort walk → restore → execute the command" under its single lock. That is the "lands at the right track" guarantee; nothing in the daemon has to know a warm existed.
- **Bookmark poison is real** if the warm is visible in `/status`. `_spotify_bookmarker` (`daemon.py:4649-4714`) computes `context = to_uri(ORCH.target)` whenever `ORCH.source == "spotify"` (`:4690-4692`) — i.e. the *last thing the kid tapped*, still true while the box sits idle/paused — and `spotify.bookmark_step` (`spotify.py:236-260`) writes `{context_uri: <kid's X>, uri: <warm's track from Y>}` whenever the status shows a playing track with origin in `("go-librespot","",None)`. Result: X's bookmark points at a track not in X; the next tap does `skip_to_uri` for a uri the walk can never find → worst case a full-context walk. It is also the `_SPOT_LAST_PLAYING`/shutdown snapshot (`:4672-4677`).
- **The opposite choice (a non-box origin for warm tracks) kills the podcast D3 explicitly allows.** `_arbiter` (`daemon.py:447-486`): `source == "mpv" and mpv alive and spotify_playing(st) and origin not in ("go-librespot","",None)` → `"spotify took over (phone) — yielding mpv"` → `_stop_child()`. A warm during a HAT podcast with any third origin value is a phone takeover to the arbiter. Same test at `:1893` (output-switch resume) and `spotify.py:249`.
- So a "warm origin" marker cannot be a play_origin *value*: both consumers interpret non-box as phone.

**Minimal fix.** The warm must be **invisible to the dialect**: while warming, the sidecar's `/status` returns a frozen pre-warm snapshot (track/paused/stopped/position as they were, `play_origin` unchanged) and exposes the warm only on `/soloist/health {warming: {uri, idx, n}}`. Then `bookmark_step` sees the paused/stopped pre-warm state → writes nothing (`spotify.py:247`), the arbiter sees no playing session, `_audible_now` reads False (the warm *is* the sweeper's job, see #3). Add the origin question to the contract test: `soloist_contract.py` must pin "status during warm == status before warm".

Also: D3 says warming may run while the kid is **paused**. On resume the daemon's shortcut (`daemon.py:909-921`) calls `/player/resume` expecting an unpause; the sidecar then has to run the *resume walk* back to the kid's track (N skips + shroud, seconds) instead of a 60 ms unpause, and if the walk's `pause` loses the race (PLAN-soloistd "0.38 s WAS faintly audible") the kid hears a stranger's track. **Recommend:** a loaded-but-paused session is *not* warm-eligible until paused ≥ 10 min (the backup's own "resumes any second" rule, `backup.py:736-770`).

### 2. "No active A2DP" as the only gate vs the crash memory — **NEEDS-CHANGE**

**Evidence.**
- The sweep's gate is `_audible_now` (`daemon.py:5840-5873`, installed at `:5876`): it is **not** an A2DP gate — it holds for mpv unpaused on *any* output, for sonos, and for a busy engine API. Its stated reason (`library.py:262-270`) is the Spotify **stream** and the offline prober, not only the A2DP link. D3's "podcast on the HAT while warm runs, wifi is free" drops that rule: a HAT podcast streamed from a URL plus a warm fetching at "~250× realtime" (PLAN-soloistd cache verdict) is exactly the "pausing a song a two-minute fight" load (`library.py:266`). A *cached* podcast on the HAT is fine; a *streamed* one is not. Gate: `not (_audible_now() and _streaming_now())` — i.e. allow the warm only when what plays is local/cached (`_streaming_now`, `daemon.py:5636-5669`, already distinguishes URL mpv from file mpv).
- **Connected-but-idle headset:** `bt_connected` = `_bt_transport_ready()` = `btbus.a2dp_transport_present` which counts *any* transport state, idle included (`btbus.py:406-430`; `daemon.py:3048`). The backup treats that as busy (`backup.py:772-773`) unless poweroff-imminent. For the warm it is "not active A2DP" and the crash memory does **not** tie idle-ACL+wifi to a crash — the three observed patterns are disconnected scan loops during A2DP, paging + wifi, and the AVRCP storm (`vibb-bt-crash.md` 2026-08-13 entries). So heavy wifi on an idle link is defensible. Under pipewire the transport also releases after 120 s paused (`audio-stack.sh` bluez rule `session.suspend-timeout-seconds = 120`).
- **The pattern D3 re-creates is paging, not streaming:** headset OFF (car trip on the phone's hotspot — D3's own motivating case) → btwatchd blind-pages on its backoff. It defers while `radio.busy()` is fresh (`btwatchd.py:391`, `radio.py:BUSY_TTL_S=20`), but the starvation belt `YIELD_GIVEUP_S=120` (`btwatchd.py:114,386-389`) pages anyway after 2 min. A 25-minute warm therefore guarantees "BT paging + wifi" — the thrice-observed flap pattern — every backoff cycle. And the sidecar **cannot** even keep BUSY fresh: `/run/vibb-radio-busy` is created by root vibbd (`radio.py:44-50`, no chmod; `/run` root 755) and soloistd runs as `$RUN_USER` (§I) — its `_touch` fails silently by design.

**Minimal fix.** (i) The warm is driven from the daemon's sweeper thread (it already fires on library save, `daemon.py:3582`), which touches BUSY every 10 s while polling the warm and POSTs an abort when `_busy()` flips — the markers stay where root can write them. (ii) Add "speaker configured and absent" to the gate, or teach btwatchd a `vibb-warming` marker that suspends the starvation belt (a page during a warm has nothing to gain: nobody asked for sound). (iii) `wait_paging_clear()` before the first `play`, like `player.py:230`.

### 3. The trigger and "which entries are new" — **CONFIRMED-OK with two corrections**

**Evidence.** The hook already exists and needs no new code: `/library` POST (`daemon.py:3565-3583`) saves under `LIB_LOCK` then `_sync_wake.set()` outside it; the sweeper (`library.py:511-660`) coalesces bursts (`SYNC_SETTLE_S`), re-checks `_busy()` per entry, and the spotify branch (`:544-570`) posts `/cache/download {uri}` for every entry with `cache != 0` whose `_precache_due(uri)` is True. Under soloist the sidecar implements `/cache/download` as the walk. Offline-at-add: `_precache_done` is only stamped on success (`:566`), so the next 6 h sweep (`SYNC_INTERVAL_S`) retries — "entries added while offline" is covered by construction.

Two corrections:
- **`_precache_due` fails open** (`library.py:403-418`): playlists gate on `spotify.snapshot(uri)` = `GET /cache/snapshot` (`spotify.py:51-60`), a fork endpoint. If the sidecar does not implement it, `snap` is None → `return True` → **every sweep and every library save re-walks every playlist** (a 500-track walk 4×/day plus each PWA edit). The sidecar must either serve `/cache/snapshot` (needs the Web API or a stable hash of the first-80 queue) or make `/cache/download` idempotent from its own ledger (warmed uris + item count + build id — the canary's ledger, `bench/soloist_cache_canary.py`). The ledger is the better answer: it also records "aborted at index k" for the retry.
- **`cache` defaults to 0** (`library.py:79`, PWA `app.js:524` "no pre-cache"/"pre-cache"). "The moment an entry is saved, warm it" is only true if the parent toggles pre-cache on. OWNER QUESTION: should `normalize_library` default spotify entries to `cache: 1` when the engine file says soloist (a one-line install-time-engine read), or is opt-in the intent?

### 4. Scale, end-of-context, battery, idle.py — **NEEDS-CHANGE**

- **Reaching the end:** the 80-window does not limit *skipping* (kill 2: "resume walk UNAFFECTED — sliding window"). What stops the walk at the end is unaddressed: Spotify continues into autoplay, and the docs give the field for it — `get_queue` entries carry `source: context | queue | autoplay` (websocket-api reference, fetched today). Rule: after each `track_changed`, `get_queue{limit:1}`; stop when the current/upcoming item's `source == "autoplay"` or `upcoming` is empty. Without this a warm of a 30-track playlist caches Spotify's radio forever. P2's Web API listing gives an exact count but is not required for stopping.
- **Bound the walk by `cache: N` and bytes.** For a **show**, `play show` + skip walks every episode at 50–150 MB each (91 MB from one episode on the bench); a 200-episode show is 10–20 GB into a `-z` cap — LRU eviction of the kid's just-warmed content. `cache: N` already means "newest N" for podcasts (`library.py:80`, `:546`); apply the same meaning to soloist entries, and cap a single warm pass at a byte budget read from `spotify_cache_gb` (`app.js:929`).
- **idle.py:** if the warm is invisible in `/status` (fix #1), `daemon_playing()` (`idle.py:70-75`) reads False and `_cycle` (`:160-180`) counts idle → a 25-min warm on a 5-min timeout is **killed by poweroff** mid-walk. If visible, it holds the box awake indefinitely. The plan's "warming-marker so idle.py does not read it as kid-activity" has the sign wrong: the warm *needs* a bounded hold. Minimal: the warm has its own budget (e.g. ≤ 20 min per pass), and while it runs the daemon's `/status` exposes `warming: true`; idle.py treats it like ssh (`ssh_active`, `:96-150`): a hold with a hard release, never an unbounded one. Battery: BUSY forces wifi PS off (`_streaming_now`, `daemon.py:5649`) for the whole walk — that is the +30–50 mA the governor exists to avoid; on battery with no charger gate this is the owner's call, but the per-pass budget should be smaller on battery (`plugged_cached()` is already there, `:5802`).

### 5. Abort semantics and the half-fetched file — **OPEN-QUESTION-FOR-OWNER (bench)**

Nothing in the plan or spike measured what a `skip_next`/`pause` does to an in-flight fetch. Two unknowns that decide the ledger design: (a) does Soloist *cancel* the previous track's fetch on skip (then "2 s per item" is too short for whole-file — the walk must wait until the cache file stops growing, not until `track_changed`+2 s); (b) is a truncated file served partial later (stall at the truncation point) or re-fetched? Bench items to add to `soloist_spike.py`: fetch-completes-after-skip (watch the cache dir per item), and abort-mid-fetch → net down → replay. Until then the ledger marks an item warm only when its file size is stable for 2 s and roughly `duration × ~20 kB/s`.

### 6. History pollution / skip storms / pacing — **OPEN-QUESTION (accepted risk, needs a cap)**

A warm is the mash shape (kill 4: 60 skips/min, zero errors, one minute) stretched to 25 min at ~20/min. The documented API says nothing about limits (websocket-api fetched today: no rate-limit text); the residual is the "delayed account cooldown" the spike could not observe. Minimal pacing: ≥ 3 s/item (a third of the tested rate), ≤ 100 items per pass, continue at the next sweep; the ledger makes the resumption free. Play-history: accepted by the owner; note the Connect side effect — the phone app shows the box "playing" at volume 0 for the whole walk.

---

## D2 — API key via PWA

### 7. `/soloist/configure` vs the backup pattern; the `-k` argv claim — **NEEDS-CHANGE (the statement is false as written)**

**Pattern that carries over** (`daemon.py:3785-3795`, `backup.py:434-489`): default-deny (not in `SAFE`, `:4045`), JSON content-type gate (`:3523-3548`, pinned by `api_csrf_content_type.py`), `_write_secret` 0600 tmp+fsync+`os.replace` (`backup.py:606-623`), previous bytes restored on failure (`:463-487`).

**What is different:** backup validates *before* committing by running rclone/restic against the written files. The key can only be validated by the child, which needs a restart (the unit's `EnvironmentFile=` is read by PID 1 at start — the running sidecar cannot see a rewritten file). So the POST cannot be synchronous-validated. Shape: write `prev`, write new, `systemctl restart vibb-soloistd`, return 202; the PWA polls `/soloist/health`, which must distinguish **three "no"s** the sidecar can tell apart only by the child's own output: exit 10 / "expired" line → `expired`; auth failure line → `bad-key` (restore `prev`, restart again); no network → `offline` (keep the key, `_SPOT_OFFLINE` semantics). Which exact log line means "bad key" is **not in the docs** — bench it once with a mangled key.

**The argv claim.** The CLI reference lists only `-k, --api-key KEY` — no env var, no file (fetched today). The auth page's `--api-key "$SOLOIST_API_KEY"` is shell expansion, not env support; the same page warns "treat shell history, **process-manager configuration**, screenshots, and logs containing the command as sensitive". A wrapper doing `exec soloist -k "$KEY"` puts the key in the **child's** `/proc/<pid>/cmdline`, world-readable by default. Honest statement for the doc: *"never in a unit file, the journal, or the daemon's argv; it IS visible in the child's cmdline to any local login for the process's lifetime (same class as go-librespot's credentials.json being readable by $RUN_USER)."* Mitigation available without Soloist's help: `hidepid=invisible` on `/proc` (a `/proc` remount in a `.mount` drop-in, or `ProtectProc=invisible` only protects other units' views — not a shell). Note also EnvironmentFile needs `KEY=VALUE`, so the file is `soloist.env`, not `soloist.json` — D2 names the wrong shape.

### 8. `needs-key` vs the offline popup / bedtime rule — **NEEDS-CHANGE**

`_SPOT_OFFLINE` is a bool (`daemon.py:203`), surfaced as `spotify_offline` (`:2638`); the screen slot exists (`ui.py:3560-3580`, the rounded popup with an X action at `:2032-2035`) **but only when `source == "spotify"`**. A never-paired/never-keyed box has source None/mpv → nothing shows. And a tap on a Spotify tile goes `_ensure_spotify_backend` (`:745-768`, unit active → True) → spawns `player.py` → waits 30 s for `username` (`player.py:262-267`) → `exit 1` → 30 s of dead box: exactly the bedtime failure. Minimal: (i) `/status` grows a string `spotify_state: ok|offline|needs-key|needs-pair|expired|audio-unbound`, keep the bool for the PWA; (ii) `play()` fast-fails on any non-`ok` state the way it does for `no-internet` (`:930-936`), returning `{"error": "spotify-needs-key"}` — the UI already routes that class (`ui.py:2837`); (iii) the popup renders when the *tapped* source is spotify or the state is non-ok, not only when the current source is. Also the sidecar's dialect `/status` must synthesize `username` (the plan says auth_state has no username, PLAN-soloistd:244) or `play_spotify` dies at `:262-267` every time — pin it.

### 9. Backup SECRET tier — **NEEDS-CHANGE / OPEN**

`backup.py:36-70` reads paths from env, never literal names ("a literal … here would silently back up nothing"); go-librespot's `credentials.json`+`state.json` come from `VIBB_GO_CONFIG`'s dir. Add `VIBB_SOLOIST_ENV` (the key) and `VIBB_SOLOIST_DATA` (the `--data-dir`: the stored session, `ws.addr/ws.port`, `cache/Users/<id>-user`) — **exclude** anything under the cache dir (`-C`, GBs). Portability: the docs say "keep the same data directory if you want the device to stay paired" and say nothing about machine binding — treat a restored session as *probably* valid, and make `needs-pair` (item 8) the graceful failure, so a restore onto a new box degrades to one PWA pairing step, never a silent box. The restore path reboots (`daemon.py:3838-3860`), so the sidecar re-reads everything.

---

## D1 — updater

### 10. Sharing the idle-shutdown slot; poweroff mid-download; the timer — **NEEDS-CHANGE**

- `_backup_before_off` (`idle.py:186-220`) stamps `poweroff-imminent` and runs `systemctl start --wait vibb-backup.service` with `timeout=BACKUP_MAX_S=180`; the marker's freshness window is 600 s (`backup.py:720-733`). Two jobs: run **backup first** (irreplaceable), updater second, each with its own budget, sum < 600 s so the marker still holds for the second; give the updater its own unit for the same cgroup reason the backup has one (`idle.py:189-196`, `install.sh:980-1010`). 12.8 MB on a bad hotspot can exceed 120 s — cap and let the *timer* path finish it (resume with `Range:` — the CDN advertises `accept-ranges: bytes`).
- Poweroff mid-file: tmp under the binary's dir + crc32c + `--version` + `os.replace` is safe *provided* the next run deletes stale `*.tmp` first and never trusts a tmp without a stored ETag/length pair. Replacing a running binary by rename is fine (old inode stays mapped; crashpad's `/proc/self/exe` re-exec resolves to the old inode).
- **Timer:** `Persistent=` applies only to `OnCalendar=` (correct), and on an RTC-less Zero a persisted calendar timer fires **at boot on a bogus clock** — mid-boot, inside the radio storm the supervisor's 180 s `park_grace` exists for (`daemon.py:5334-5342`), and TLS to the CDN fails against a 1970 clock (the very reason go-librespot orders after `vibb-rtc`, `install.sh:596-598`). Do what the backup does: monotonic `OnBootSec=15min` + `OnUnitActiveSec=6h`, cadence in code, gated on `clock_trusted()` and `_audible_now` (`backup.py:790-805`). Since the check is one 1-byte round trip, 6 h is cheap and the "weekly" net becomes "within 6 h of the next clean-clock idle moment".

### 11. crc32c — **CONFIRMED (not stdlib) + one blocker question**

`zlib.crc32(b"123456789") == 0xCBF43926` (ISO-HDLC); CRC-32C's check value is `0xE3069283`. Verified today: a 256-entry table over reflected polynomial `0x82F63B78`, init/xorout `0xFFFFFFFF`, `crc = T[(crc ^ b) & 0xFF] ^ (crc >> 8)` per byte, yields `0xE3069283`; the header compares as `base64(crc.to_bytes(4, "big"))` (= `4waSgw==` for the check string). Pure-Python over 12.8 MB is ~10 s on a Zero 2 W — acceptable once per build, run nice-19.

**Blocker to verify on the bench:** S3 `x-amz-checksum-crc32c` on a **multipart** upload is a *composite* checksum with a `-N` suffix (checksum-of-part-checksums), and a 12.8 MB object is above the usual 8 MB multipart threshold. The owner verified the header *exists*, not that it *matches* a full-object CRC. Look at `x-amz-checksum-type` (FULL_OBJECT vs COMPOSITE) and the value's suffix. If composite: verify `content-length` + gzip/tar integrity + `--version` instead, or reconstruct the composite (part size is not advertised — do not).

### 12. "Restart the child only if idle" — **NEEDS-CHANGE (define it)**

Idle = sidecar `/status` shows no track **or** paused for ≥ 10 min, AND `_audible_now()` False, AND `_hands_on_box()` False (`backup.py:707-717`). Restarting a *paused* session is acceptable **because** the bookmarker flushes on pause (`daemon.py:4700-4712`) and `play()`'s resume shortcut falls through to a bookmark respawn when the session is empty (`:909-921` → `_spawn`); mark it with `note_go_restart()` so the ip watchdog does not double-restart (`:3105-3110`). On the poweroff path skip the restart entirely — the box is going down. After an update, if the new child fails to start N times, swap `soloist.prev` back automatically; that is the only rollback that matters.

### 13. Terms — **CONFIRMED-OK**

Fetched today: downloads-and-updates says "Do not redistribute Spotify Soloist archives or binaries directly. Link users to this page instead." and describes updating as "download the archive for the same architecture, replace the installed `soloist` executable, and restart the daemon." No text on automated/scripted downloads; the box fetching its own copy from the documented URL is the documented procedure. The API-key page prohibits *sharing keys*, not automation.

---

## Engine toggle (step 3)

### 14. `spotify-engine.sh` vs `audio-stack.sh` — **NEEDS-CHANGE (four concrete points)**

- **Resolution order:** the engine resolves at `install.sh:64-82`, *before* `audio_stack_resolve` at `:180` — and `audio_stack_resolve` **writes** `/etc/vibb/audio-stack` (`audio-stack.sh:52-53`), so "refuse soloist before anything is touched" cannot reuse it. Add a read-only `audio_stack_peek` (env > file > bluealsa, no write) to `audio-stack.sh` and call it from the engine refuse. Rollback `--librespot` must not touch `config.yml` — but note the daemon still reads it under soloist (`VIBB_GO_CONFIG` on the daemon unit, `install.sh:1233`): the supervisor's `_spotify.lock()` (`daemon.py:5313`, `spotify.py:145-153`) would read go-librespot's `zeroconf_enabled` and, if the sidecar's status reports a username, **rewrite go-librespot's config.yml and restart the soloist unit** every tick. Under soloist `VIBB_GO_CONFIG` must be unset (then `_conf_dir()` is "" and `lock()`/`logout()`/`logged_in_user()` all no-op cleanly, `spotify.py:78-96,156-163`).
- **Which units get `VIBB_GO_API`/`VIBB_GO_UNIT`:** everything that imports `vibb.spotify` or calls `go_unit_cmd` — daemon (player inherits via `Popen`, `daemon.py:817`), bt-reconnect (`vibb/bt.py`), **idle** (`idle.py:161` daemon-down fallback; its unit has no env, `install.sh:1183-1195`), **buttons** (`buttons.py:72-76` volume via `spotify.go`), **rfid** (`rfid.py:103`), mpris only if it reads status. Today `audio_stack_unit_env` is injected into daemon/go-librespot/bt-reconnect only (`install_unit_order.py` item 4); the engine env must reach the extra three or a soloist box has dead volume buttons and a blind idle fallback. Also `extra.sh` RESTORE/HANDOFF names `go-librespot` literally (`extra.sh:41,80,132`); read `/etc/vibb/spotify-engine` there like it reads `audio-stack` (`:47-50`), or `--run` will leave the soloist child alive with a destroyed stream (dont-reconnect) and never restart it.
- **Masking go-librespot** breaks `spot_supervisor.py` only if the fake's default changes — it pins argv with `VIBB_GO_UNIT` unset (`tests/spot_supervisor.py:87,111,144`), fine. But the daemon's `_ensure_spotify_backend` `systemctl start` (`:762`) and the supervisor's park/unpark (`:5307,5364`) now start/stop **the sidecar unit**, killing the sidecar's child supervision and its exit-10 latch state; the sidecar must persist the latch (a file) so a supervisor `start` after "internet is back" does not brick-loop an expired child.
- **The seam pin will break:** `spotify_engine_seam.py:56-65` asserts `hits == ["pi/install.sh"]`; `spotify-engine.sh` will contain `systemctl mask go-librespot`. Amend the pin to `{"pi/install.sh", "pi/spotify-engine.sh"}` with the same justification (they own the unit files) — nothing else.

---

## (a) NEW findings D1–D3 missed

1. **`/cache/snapshot` fail-open → perpetual re-warm** (item 3). Highest practical risk: turns D3 into a 500-track walk several times a day.
2. **Root-owned radio markers**: soloistd (`$RUN_USER`) cannot touch BUSY/PAGING; every "the sidecar yields like the sweep" sentence silently no-ops (`radio.py:44-50`, `/run` 755 root). Drive the warm from the daemon.
3. **btwatchd's 120 s starvation belt** pages through any warm longer than 2 min with the speaker absent — D3's car-trip case.
4. **`username` in the dialect**: `player.py:262-267` exits after 30 s without it; the plan records that Soloist's `auth_state` has none.
5. **Autoplay at context end** is the only thing that stops a warm; the API's `source: autoplay` field is the stop condition and appears nowhere in the plan.
6. **`VIBB_GO_CONFIG` under soloist** makes the supervisor's zeroconf lock rewrite go-librespot's config and restart the wrong unit (item 14).
7. **Supervisor park/stop of the sidecar unit** loses the exit-10 latch unless persisted.
8. **Volume shroud crash**: a sidecar dying mid-walk leaves Connect volume at 0; `_apply_box_volume` (`player.py:163-176,266`) re-applies on the next tap, so it heals — but the sidecar must also restore on its own start.
9. **The `-k` secret and `hidepid`**: no `/proc` hardening on the box today; without it D2's wording is wrong (item 7).
10. **Updater needs `clock_trusted()`**: TLS to the CDN against the RTC-less boot clock fails exactly like the go-librespot AP case (`install.sh:596`).
11. **Warm eligibility while paused** costs the kid a resume walk instead of an unpause (item 1).
12. **`spotify-engine` file is written before the audio stack is known** (`install.sh:181`) — a `--soloist` run that later fails in `audio_stack_apply` leaves `spotify-engine=soloist` remembered with go-librespot still serving.

## (b) Pins before each step lands (`tests/run_all.py` style, one file each)

**Step 3 (`spotify-engine.sh`)**
- `spotify_engine_toggle.py` — against a fake systemctl + `VIBB_FS_ROOT`: soloist refused when `audio-stack` ≠ pipewire *without writing any file*; `vibb-soloistd.service` written as `$RUN_USER` with `EnvironmentFile=-/etc/vibb/soloist.env`, `Restart=on-failure` never `always`; go-librespot masked never removed; `--librespot` unmasks, removes the engine env, leaves `config.yml` byte-identical; `VIBB_GO_CONFIG` absent from every unit under soloist.
- `install_unit_order.py` (extend) — `VIBB_GO_API`/`VIBB_GO_UNIT` present on daemon, bt-reconnect, idle, buttons, rfid; the engine file is written *after* `audio_stack_apply` succeeds.
- `spotify_engine_seam.py` (amend) — the literal-unit allowlist is exactly `{install.sh, spotify-engine.sh}`; `extra.sh` derives the engine unit from `/etc/vibb/spotify-engine`.

**Step 4 (`soloistd.py`)**
- `soloist_contract.py` — dialect parity: `/status` carries `username`, `track`, `paused`, `stopped`, `play_origin == "go-librespot"` for box plays; `/player/play {uri, skip_to_uri, position}` lands at the exact item/position via the walk; `/cache/download` idempotent from the ledger; `/cache/snapshot` answers or the ledger gates.
- `soloist_warm_invisible.py` — during a warm `/status` equals the pre-warm snapshot; `bookmark_step` returns None for the whole walk; the arbiter never yields mpv.
- `soloist_warm_abort.py` — any dialect command mid-walk aborts, restores volume, then executes; ledger records the index; walk stops on `source: autoplay`/empty upcoming; ≤ N items per `cache: N`; ≥ 3 s pacing.
- `soloist_exit10_latch.py` — exit 10 persists across a unit stop/start; `/soloist/health` reports `expired`, `needs-key`, `needs-pair`, `offline`, `audio-unbound` distinctly; `play()` fast-fails on each.
- `sweep_warm_gate.py` — the sweeper holds the warm on `_audible_now() and _streaming_now()`, touches BUSY every ≤ 10 s while it runs, and posts abort when audible flips.

**Step 5 (pairing / updater / key)**
- `soloist_configure.py` — token + JSON-CT gate, 0600 `soloist.env`, previous file restored on `bad-key`, `needs-key` on removal, key never in the daemon log.
- `soloist_updater.py` — fake CDN: 304 → no-op; 200 with bad crc32c → tmp removed, binary untouched; good → `--version` runs, `os.replace`, `.prev` kept, ETag stored; stale `*.tmp` cleaned; refuses when `clock_trusted()` False or `_audible_now()`; composite `-N` checksum detected and refused/fallback.
- `crc32c.py` — check value `0xE3069283`, base64 form, and a 1 MB timing sanity.
- `idle_shutdown.py` (extend) — backup then updater, each bounded, poweroff regardless; the warm hold releases at its budget.

## (c) Go/no-go and slice order

**Go for step 3 now; hold step 4's warm and step 5's updater until two bench facts land.** `spotify-engine.sh` is mechanical, fully testable against the fake systemctl, and its four defects above are all install-time wiring the owner can fix from this review. `soloistd.py`'s core (child supervision with the persisted exit-10 latch, WS client, dialect `/status`+`/player/*`, the resume walk with shroud, the §I binding and AM-16 bind check) can be written now against the fake WS server — but **do not code warming until the bench answers** (i) does a skip cancel the in-flight fetch and what a truncated file does on replay (item 5), and (ii) is the CDN's `x-amz-checksum-crc32c` full-object or composite (item 11). Order: **3a** `audio_stack_peek` + engine refuse + engine-file-after-apply → **3b** `spotify-engine.sh` + `vibb-soloistd.service` + env on all five units + `extra.sh` → **3c** seam/order pins → **4a** sidecar skeleton: supervisor, latch, health states, `username` in `/status` → **4b** dialect play/controls + walk → **4c** binding + bind check (B9) → **4d** warm as an idempotent `/cache/download` driven by the daemon's sweeper, invisible in `/status`, autoplay stop, `cache: N` bound → **5a** `/soloist/configure` + `needs-key` in `/status`/UI + play fast-fail → **5b** `--pair` oneshot → **5c** updater unit + monotonic timer + the idle hook's second slot.
