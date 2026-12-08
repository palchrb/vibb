# vibb-server phase 4: remote control over the link (AM-189)

**Kort for eieren (norsk):**
1. Kommandoer går i long-poll-svaret: telefon → server → boksens holdte `wait` → fast liste operasjoner, samme sjekk som boksens side.
2. Ingenting køes: en kommando lever 10 s og leveres høyst én gang; uten `wait` ute svarer serveren «ikke på nett» med en gang.
3. Status pushes bare mens noen ser på boksen (leie fornyet av telefonens poll), over en liten ekstra forbindelse som lukkes etterpå.
4. Funn: i dag kan lenken sove i `_quiet()` under A2DP uten `wait` ute; 4a gjør de ventene ikke-blokkerende.
5. Fjerntrykk på spill/pause/volum teller som knappetrykk for auto-av (2 min); leien, lenken og pushene teller aldri.
6. 4b gjenbruker spillerkortet: `bapi()` er `api()` på boksen og en sti → operasjon-tabell på serveren; mål p50 ≤ 0,7 s, p95 ≤ 1,5 s.
7. Svakere enn boksens side: litt tregere, episodebilde og kø mangler, ingen rå-lenke, ingenting når boksen er av.
8. 4c: innstillinger er ønsket tilstand på serveren, nyeste endring vinner per nøkkel; aldri `server_url`. Soloist-nøkkelen leveres fra serveren (eieren 2026-12-08, AM-190).
9. 4d/4e: skann og paring nektes mens lyd går over BT; «hotspot av» går ikke fjernt (lenken er nede i hotspot).
10. Kompromittert server: kan spille bibliotekinnhold høyt, endre innstillinger, glemme nett, slå av; ikke kode, filer eller token.

Builds on `docs/PLAN-server.md` (phase 1; its "link's cost" rules are binding here), phase 2 and phase 3.
Everything below is a design: nothing is built. "Unverified" marks what I read but did not run or measure.

## Owner rules this design implements (2026-12-08)

- **Desired state vs. action.** What should hold over time (settings, known Wi-Fi networks, the library) lives
  on the server and the box pulls it at its next contact, also after being off. An ACTION (play, pause, scan,
  connect now, pair, shutdown) runs only while the box is online and is **never queued**: 10 s from the tap,
  then it is gone.
- **Order:** field run of phase 1 (AM-180's owed checks give real wait/proxy numbers) → 4a+4b → 4c → 4d, 4e, 4f.
- **Battery/radio:** extra traffic only while someone watches (lease), small; nothing Wi-Fi-heavy while
  audio plays over A2DP; the link and the lease never count as activity.
- **Security:** commands are born on the PWA port only; the sync port only hands them to the authenticated box
  they are for; the box applies a fixed allowlist and its own validation.

## Today's code, re-checked (design draft §9)

- `app.js` `pollStatus()` (l. 310): `GET /status` then `GET /volume` (skipped 3 s after the slider moved),
  every 2 s while playing / 5 s otherwise, only while the tab is visible (`schedStatus`, l. ~3005).
  `renderProgress()` interpolates every 500 ms. Taps are not optimistic: play/pause and stop `.then(pollStatus)`;
  next/prev wait for the next poll; volume debounces 250 ms and corrects to the cap from the answer. Still true.
- The box's card has **no seek UI and no Sonos choice** (output radios: `bt`, `local`); `POST /seek` and
  `POST /output {device: "sonos", uid}` exist on the box (`daemon.py` l. 4739, 4751). 4b adds both as new UI.
- The entry sheet's "▶ Play now on the box" (l. ~957) is box-page only; server mode shows the box switches.
- §9's CORS conclusion holds: the box has no `do_OPTIONS`, no `Access-Control-*`, and `_json_ct` makes every
  POST/PUT need a preflight it never grants; a page served by the server cannot call `http://<box>:3679`.
  "Open the box (same Wi-Fi)" (a navigation) stays the LAN way, at full quality.
- **New finding:** `serverlink.Link` is one thread. `send_state()` (cover PUTs), `fetch_section_covers()` and
  `migrate()` call `_quiet()`, which sleeps in 30 s steps while `library.BUSY_CHECK` says audio needs the radio.
  During that time no `wait` is held, so a command would find the box "offline" exactly while a child listens
  over BT. 4a fixes this (below).
- `idle.py` counts playback, `paths.touch_activity()` (only `ui.py` button presses), ssh and sweeps. The box's
  own PWA taps do not touch the marker today; playback they start holds the box anyway.

## 4a — the command channel

### Wire contract

**Box API** (`/api/box/v1/`, sync port):

| Route | Change |
|---|---|
| `GET wait?v=&l=&c=1` | `c=1` = the box speaks phase 4. Only then may the answer carry `cmds` (non-empty list) and `watch` (seconds of lease left, > 0). The wait answers **at once** when a command is waiting for this box or a lease starts. Without `c` the answer is exactly phase 2's. |
| `POST live` (new) | `{"seq", "results": [...], "status": {...} | null}` → `{"watch": <s left, 0 = stop>}`. Cap 64 KB. Results only for command ids issued to this box (others ignored). `401` as every box route. |

```json
// wait answer (contracts/server/wait_answer_phase4.json)
{"version": "3f2a9c41d07b5e12", "listings": {}, "listings_version": "…", "watch": 30,
 "cmds": [{"id": "q3V…22 chars", "op": "player.volume", "args": {"volume": 40}, "ttl_ms": 9400}]}
// live request (contracts/server/live_request.json)
{"seq": 17, "results": [{"id": "q3V…", "code": 200, "body": {"volume": 40},
  "box_ms": {"queue": 3, "exec": 41}}], "status": {"playing": true, "title": "…", "volume": 40, "…": "…"}}
```

**PWA port** (Host check + `Content-Type: application/json` as every non-GET):

| Route | What |
|---|---|
| `POST /boxes/<id>/do` `{op, args}` | Holds up to 10 s. `200 {"code", "body", "status", "timing"}` = the box's own answer (`code`/`body` exactly what its HTTP route would have said), its status right after, and the timing. `409 {"error": "offline", "last_seen"}` at once when no wait is held and the box was not seen in 10 s; `409 {"error": "no-remote"}` for a box that never sent `c=1`; `504 {"error": "no-answer", "delivered": bool}` after 10 s; `400` unknown op (the server knows the op names, not their args); `429` over 10 a second / 120 a minute per box. |
| `GET /boxes/<id>/live` | `{"online", "last_seen", "remote", "status", "status_at", "watching"}`. Starts or renews this box's lease (20 s from now). Costs the box nothing: the server answers from memory. |
| `GET /boxes/<id>/timing` | `{"n", "p50_ms", "p95_ms", "deliver_p50", "wire_p50", "box_p50", "no_answer", "held_pct"}` over the last 200 commands; `held_pct` = share of the last hour a wait was held. |
| `GET /boxes` | each box gains `"remote": bool`. |

`timing` per command (server monotonic clock): `deliver_ms` = tap in → wait answer written; `box_ms` = the
box's queue + exec; `wire_ms` = (result in − answer written) − box; `total_ms`. One log line per command:
`remote <box> player.next -> 200 in 412 ms (deliver 2, wire 181, box 229)` — op and code only, never args or bodies.

**Delivery rules.** Command ids are 128-bit random. At most 8 waiting per box; a new `player.volume` or
`player.seek` replaces an undelivered one of the same op. A command leaves the server's slot when it is written
into a wait answer (at most once: a lost answer is a lost command, the phone sees `no-answer`). `ttl_ms` = what is
left of the 10 s. The box drops a command whose `ttl_ms` has run out by the time its executor gets to it,
answering `410 {"error": "expired"}`, and ignores an id it has seen among its last 64.

**Lease.** Every `GET /boxes/<id>/live` sets `watch_until = now + 20 s`. When a lease starts, the server wakes
the box's held wait (`watch: 30`); every `POST live` answer carries the seconds left (+10 s grace), so a box that
keeps pushing keeps learning. A lease ends 20 s after the last phone poll, and at the latest 30 min after the last
command (a phone left open on a stand). `watch: 0` → the box stops at once.

### Box side

- `pi/vibb/serverlink.py`
  - `wait()` sends `c=1`, passes `cmds` to `remote.submit()` and `watch` to `remote.lease()`.
  - **`_quiet()` stops blocking the loop.** Cover PUTs that meet BUSY set `_covers_owed` and are retried at the
    next report when not busy. `fetch_section_covers` applies the library with the missing section pictures
    left out and fetches them later. So the wait stays on the wire through a whole BT session. `migrate()` keeps
    its wait: it runs once.
  - Phase-1's `Conn` is reused for a second, **side connection** (timeout 10 s), owned by the remote thread.
- `pi/vibb/remote.py` (new):
  - `OPS`: `op → (handler, kind quick|long, activity bool, a2dp_guard bool)`, filled by the daemon at start
    (`serverlink.start(..., ops=REMOTE_OPS, live_status=...)`, the same injection as `apply`/`report`).
  - One executor thread runs commands in order. `long` commands are handed to a job thread; only one runs at a
    time, the next gets `409 busy`. Results queue for the side connection.
  - The push loop, only while the lease runs: `ORCH.status()` (local, cheap; the screen reads it every second)
    + `get_volume()` are sampled every 1 s. It pushes at once when one of these changes: `title`, `playing`,
    `target`, `episode_id`, `output`, `volume`, `shuffle`, `renderer_state`, or `position` jumps more than 3 s.
    Otherwise a heartbeat every 15 s.
  - The side connection opens when the lease starts or a result is due, and closes 60 s after both are over.
    A failed `POST live` drops that push/result, logs once a minute, and never touches the main link's backoff.
- `pi/daemon.py`: the allowlisted routes' `elif` bodies move into functions `(body) -> (code, obj)`. `do_POST` and
  `REMOTE_OPS` call the same function, so the validation is one piece of code. `/play` takes a flag for whether
  a raw `target` is allowed: the HTTP route passes `self._require_token`; remote is never allowed it
  (`403 {"error": "target-not-allowed"}`).
- **Activity (decision):** an executed op with `activity` set (all `player.*`) calls `paths.touch_activity()`,
  exactly like a button press: the box stays awake at least `ACTIVITY_FRESH_S` (2 min). A parent who presses
  play or turns the volume from afar is using the box. The link, the lease, status pushes, settings syncs,
  reads and Wi-Fi/BT/system ops never touch it. A remote pause therefore lets the box sleep after its normal
  idle time, as a pause on the box does.
- **A2DP guard:** an op with `a2dp_guard` is refused with `409 {"error": "busy-audio"}` while audio plays
  over Bluetooth (`_bt_playback_active()`). The box's own page instead stops playback for these (`_bt_quiesce`);
  from afar, stopping a child's audio for a scan is the wrong trade. The parent can pause first.
- Pushes and results are small JSON (< 2 KB) and need no BUSY wait.

### Server side

- `server/remote.py` (new), in memory only (a restart forgets commands, leases, status — all short-lived by
  design):
  - per box: the command slot (deque 8), the waiters (`id → Event, result`), `watch_until`, the last pushed
    status + time, the timing ring (200), `remote` (seen `c=1`);
  - it wakes held waits through the store's condition (`Store.bump()` semantics without a version change; every
    box's wait wakes and re-checks — fine for a handful of boxes).
- `vibbserver.py`:
  - `SyncHandler._wait`: also returns when `remote.pending(box)` or `remote.lease_started(box)`; adds `cmds`/`watch`.
  - `SyncHandler._live` (new).
  - `PwaHandler`: `/boxes/<id>/do|live|timing` (the `/boxes/` regex grows).
  - `srvconfig.CAP_LIVE = 64 KB`.
- The status from `POST live` is kept as sent, minus `artwork` values that are not `http(s)://` (box file paths
  mean nothing elsewhere), capped at 8 KB. Never stored in SQLite, never logged.

### Tests (4a)

- `tests/server_remote.py`:
  - a command reaches a held wait at once;
  - at most once: an answer dropped on the wire is not delivered again;
  - 10 s → `504 no-answer` with `delivered`;
  - no wait and not seen → `409 offline` in < 50 ms;
  - volume coalescing; `no-remote` for a phase-2 box; the lease wakes the wait and ends on time, also at the
    30-min cap;
  - results for another box's id are ignored;
  - Host/CSRF on `/do`; caps and rate limit;
  - the log carries no args.
- `tests/serverlink_remote.py`:
  - unknown op → 404; raw `target` refused; dedup; `expired`;
  - pushes only under a lease (fake clock); the side connection closes 60 s after;
  - **a wait stays held while BUSY with covers owed**;
  - `touch_activity` only for `player.*`; `busy-audio` guard.
- `tests/remote_ops_parity.py`: for a table of good and bad bodies, each op answers exactly what its HTTP
  route answers (stubbed ORCH).
- Contracts: `wait_answer_phase4.json`, `live_request.json`, `do_answers.json`, read by both sides' tests.

## 4b — the player card over the server

### Ops (box allowlist, all `quick`, `activity`)

| Op | Box function (today's route) | Args |
|---|---|---|
| `player.play` | `/play`, id form only | `{id, episode?, fresh?}` |
| `player.playpause` / `.next` / `.prev` / `.pause` / `.resume` | `ORCH.command` / `pause` / `unpause` | `{}` |
| `player.stop` | `/stop` | `{keep?}` |
| `player.shuffle` | `/shuffle` | `{enabled}` |
| `player.volume` | `/volume` | `{volume}` or `{delta}` (cap applies) |
| `player.seek` | `/seek` | `{position}` or `{delta}` |
| `player.output` | `/output` | `{device: bt|local|sonos, uid?, name?}`. **No `target`** (the Storytel way home stays on the box's screen). |
| `sonos.list` (read, not activity) | `GET /sonos?fresh=1` | `{}` (no `rescan`: SSDP takes 3 s+, so the cached list) |

### PWA (`pi/web/app.js`, `index.html`)

- **Routing.** A new `bapi(path, opts)`:
  - On the box's page it is `api(path, opts)`, so that page is unchanged.
  - In server mode it looks up `RELAY_OPS["POST /playpause"] = "player.playpause"` (…), posts
    `/boxes/<BOX.id>/do {op, args: opts.body}`, and unwraps: `code >= 400` → `throw new Error(body.error)`
    (what `api()` does); else it returns `body`, and the attached `status` feeds the card at once.
  - `GET /status` and `GET /volume` map to one `GET /boxes/<id>/live` per poll (memoized 500 ms), so
    `pollStatus()` runs unchanged.
  - A path missing from `RELAY_OPS` throws "Ikke tilgjengelig via serveren"; no generic forwarding exists to fall
    back on.
  - The player card's call sites (l. 368–420, the queue's and the sheet's `/play`) switch from `api` to `bapi`.
- **Card.**
  - The `.nowplaying` card loses `data-box-only`; `#srv-player` stays above it as the header (dot, name,
    "online / sist sett", battery).
  - `schedStatus()` also runs in server mode, only while the Player tab is visible and a box is chosen. That
    poll is what holds the lease; another tab or a hidden page lets it lapse in 20 s.
  - Offline or `remote: false`: the card gets `.offline` (controls disabled, last status greyed) and the line
    "Ikke på nett · sist sett 14:02" (`seenWords`) or "Boksen må oppdateres for fjernstyring".
  - "Åpne boksen (samme Wi-Fi)" stays.
- **New UI:**
  - Seek: a tap on `.progress` → `player.seek {position}`, on both pages (the box route exists).
  - The output row gets "Sonos …" in server mode → a sheet from `sonos.list` → `player.output {device: "sonos",
    uid, name}`.
  - The entry sheet in server mode gets "▶ Spill på <boks>" next to the box switches, when the entry is ticked
    for that box and the box is online.
- **Artwork:** an `http(s)` artwork is shown as on the box's page. Otherwise the card shows the server's cover
  of the entry the server names in the stored status (`entry_id` = `store.target_id(target)`, added by the server:
  `crypto.subtle` is missing on a plain-http tailnet page) via `/artwork?path=cover:<sha>`, else nothing.
- **Timing shown:** after each relayed tap, a dim line under the controls "svar 0,42 s" (phone-measured,
  `performance.now()`). It stays during the field phase; keeping it is decided after.

### Field measurements and go/no-go (4a+4b)

Measured on one box at home, playing from cache over BT, power save on, from a phone on home Wi-Fi via tailnet
**and** on 4G. The baseline is the same phone on the box's own page.

| What | Go |
|---|---|
| tap → ack (phone-measured), ≥ 100 player taps | p50 ≤ 700 ms, p95 ≤ 1.5 s; relay overhead over the LAN baseline p50 ≤ +400 ms |
| `no-answer` while the box shows online | ≤ 1 % |
| `held_pct` while the box is on and linked (incl. 30 min BT playback with covers owed) | ≥ 98 % |
| button press on the box → seen on the phone | p95 ≤ 2.5 s (push + 2 s poll) |
| `wlan0` packets, 10 min watched vs. unwatched (AM-180's method) | ≤ +60 packets/min watched; 0 extra unwatched |
| `battledger`, 1 h BT playback with the card open vs. closed | no difference beyond the ledger's 1 % |
| A2DP, 30 min watched playback | no audible dropout, no new `/bt/crashes` entry |
| idle: lease held, nothing playing, no taps | the box powers off at `idle_shutdown_min` |

If p95 fails on power-save wake-ups (a DTIM delay on the box's side, visible as `wire_ms`), the knob to try is
power save off **only while a lease runs**. It touches the governor, so it ships only with a battery number
and the owner's yes. Not in this design.

### Degraded vs. the box's own page

- Slower taps.
- Spontaneous changes arrive in ≤ 2.5 s instead of ≤ 2 s.
- An episode's or track's own artwork is replaced by the entry cover when it is a box file.
- No queue card (episode list) in 4b.
- No raw-link play, no "↺ from the beginning" for a target that is not a library entry.
- No Storytel "way home" target.
- Sonos list without rescan.
- Nothing at all while the box is offline.

## 4c — box settings as desired state

### Wire contract

- `wait` (with `c=1`) gains `settings_rev` (int, 0 = the server has none for this box).
- `GET settings` (box API) → `{"rev", "values": {key: int}}`.
- State report gains `"settings": {"base_rev", "values": {every synced key: its value on the box}}`.
- PWA: `GET /boxes/<id>/settings` → `{rev, values, applied_rev, as_of}`; `PUT /boxes/<id>/settings {key: value}`
  → `{rev, values, applied_rev}`; works while the box is off.
- Synced keys = `SETTING_SPECS` (`sysinfo.py`): screen (`screen_timeout_s`, `screen_brightness`, `simple_nav`,
  `ui_lang`), sound (`volume_cap`, `resume_window_h`), power (`idle_shutdown_min`, `wifi_auto_off_min`,
  `wifi_probe`, `wifi_ps_bt_off`), Spotify (`spotify_cache_gb`, `spotify_bitrate`), `storytel_sync`.
  **Never:** `server_url` (it would let a server move the box elsewhere), the Soloist key and pairing
  (`/soloist/configure`, `/soloist/pair`), the box token, Storytel credentials.
  **Changed by the owner (2026-12-08, AM-190):** the Soloist API KEY is set once in the server app and
  delivered like AM-188's Wi-Fi passwords (write-only, `secrets/soloist.json`, kept for new boxes); pairing
  stays out of settings (a 4f action).

**Merge (per key, no clocks).** The server stores `values`, `rev`, and per key the `rev` of its last change.
- First report with no server row: the box's values seed it (rev 1).
- A report whose value differs from the server's is adopted when that key's server rev ≤ `base_rev` (the box
  changed it locally after the last server state it applied), and `rev` goes up. Otherwise the server's newer
  value stands and the box applies it.
- `applied_rev` = the last `base_rev` reported.
- The PWA marks a row "venter på boksen" while `applied_rev < rev`.

### Box side

- `pi/vibb/settingspec.py` (new, pure): `SETTING_SPECS`, `BITRATES`, `validate(changes)`, moved out of
  `sysinfo.update_settings`, which keeps calling it. The server imports the same module.
- `serverlink`: after `wait`, if `settings_rev` differs from the applied one → `GET settings` → diff against
  `load_settings()` → `update_settings(diff)`. A rejected value is skipped and logged. Then it saves `applied_rev`
  in `server-link.json` and forces a state report.
- **Deferred keys:** `spotify_cache_gb` and `spotify_bitrate` restart go-librespot (`output.py`), so they wait
  while Spotify plays or BUSY. The box then reports the old `base_rev`, so its old value is not adopted.
- A local edit on a linked box (`PUT /settings` from the screen `ui.py` l. 3187 or the box's page) still works
  and forces a state report. It reaches the server within one wait (≤ 50 s).
- Not activity, no A2DP concern (two small GETs).

### Server, PWA, tests, field

- Server: `store` schema +1, a `box_settings` table (`box_id`, `values`, `rev`, `key_revs`, `applied_rev`); the
  wait wakes on a settings change for that box.
- PWA: in server mode the box settings card (today `data-box-only`) is shown for the chosen box. `loadSettings()`
  and the `#set-*` handlers go through `bapi`: `GET /settings` → `GET /boxes/<id>/settings`, `PUT /settings` →
  `PUT /boxes/<id>/settings`. The server-address field stays box-only.
- Tests:
  - `tests/server_settings.py`: validation with the shared specs, the rev merge, `server_url` refused;
  - `tests/serverlink_settings.py`: apply on contact, a local edit adopted, a server-newer value wins, bitrate
    deferred while playing, a bad value from the server rejected by the box, unlink leaves the values.
- Field: change brightness with the box off, switch it on → applied ≤ 5 s after the link is up, 10/10. Ten
  conflict trials (screen edit vs. phone edit), no lost edit.
- Degraded: nothing, apart from up to one wait (≤ 50 s) before a local edit shows in the server app.

## 4d — Wi-Fi live actions

AM-188 (being built now) owns "known networks as desired state" (add in advance). 4d does not redesign it;
it adds only the actions.

| Op | Kind | Rules |
|---|---|---|
| `wifi.status` | quick read | `wifi_snapshot()` + `_known_wifi_names()`: current name, signal, known list |
| `wifi.scan` | long, `a2dp_guard` | `netmgmt.wifi_scan()`; `409 busy-audio` while BT audio plays; result ≤ 35 s |
| `wifi.connect {ssid}` | long, `a2dp_guard` | **known networks only, no password field** (passwords go through AM-188's desired list). The box answers `202 {"switching": true}` first; then `wifi_connect()` cuts the link it is using. The real result is posted when the link is back. |
| `wifi.forget {ssid}` | quick | `409 {"error": "current-network"}` for the network the link is on; else `wifi_forget()`. If AM-188's list holds the network, the PWA removes it there too, or it would come back. |

- **Late results:** the server keeps a result for an id it issued for 5 min after the 10 s window (a "job"), and
  `GET /boxes/<id>/live` lists them as `jobs`. The phone shows "Boksen bytter nett …" until it gets one, or 2 min
  pass ("Kom ikke tilbake — se boksen").
- **Not offered remotely:**
  - "hotspot off": the link is down while the hotspot is up (`_link_net_ok`), so no command can arrive;
  - hotspot on, Wi-Fi off, reconnect: each would cut or needs the link down.
- **Privacy:** scan and status results carry SSIDs. They pass through the server's memory to the asking phone
  only, are never stored or logged, and are not added to the state report (which stays SSID-free).
- **Risks:** a connect to a known but out-of-range network: whether NetworkManager falls back to the previous
  network on its own is **unverified**; worst case the box needs someone at it (the hotspot watchdog's normal
  path). Field check: connect-now to a second known network and back, 5/5; scan refused while BT plays.
- **Degraded:** no joining a brand-new network with a password from afar (AM-188 does that in advance); no hotspot.

## 4e — Bluetooth

| Op | Kind | Rules |
|---|---|---|
| `bt.list` | quick read | `bt_status()` |
| `bt.connect {mac}` / `bt.disconnect {mac}` | long | the route's own `_bt_quiesce`/`_bt_resume` (playback pauses and picks up on the new speaker); `MAC_RE` |
| `bt.forget {mac}` | long (≤ 30 s) | `MAC_RE` |
| `bt.scan` | long, `a2dp_guard` | discovery makes A2DP stutter |
| `bt.pair {name?}` | long (≤ 120 s), `a2dp_guard` | pairs the nearest speaker in pairing mode. **Needs someone at the box**: the PWA sheet says so ("Noen må sette høyttaleren i paringsmodus ved boksen nå") before sending. |

- All results go through jobs, as in 4d.
- `bt.visible` and `bt.rename` stay box-only.
- Field: pair 5/5 with a helper at the box, no new `/bt/crashes` entry, `busy-audio` seen while playing.
- Degraded: no live 5 s refresh of the device list (`loadBt`'s timer); the list refreshes after each op.

## 4f — system

| Op | Kind | Rules |
|---|---|---|
| `system.shutdown {restart?}` | quick | the box posts the result on the side connection **first**, then calls `sysinfo.shutdown()`. PWA confirm: "Slå av <boks>? Den kan bare slås på med knappen." |
| `soloist.status` | quick read | `GET /soloist/update`'s answer |
| `soloist.update` | quick | `/soloist/update`'s `ask()` + kick; `409 engine-not-soloist`. The updater's own gates apply (its docstring: the sidecar restarts the child only when idle — read, not run). |

Field: shutdown answered before power-off 5/5; restart comes back linked.

## Security

- **Where commands come from:** only `POST /boxes/<id>/do` on the PWA port (Host allowlist, JSON content type,
  no CORS, `/lookup`'s cross-site rule applied too). The sync port has no route that creates a command. A wait
  delivers only the authenticated box's own slot. `POST live` results count only for ids issued to that box.
- **What the box accepts:** the fixed `OPS` table. Every op runs the same function as its HTTP route, with the
  same validation, minus the raw-target play, Wi-Fi passwords and the Storytel way home. The box never does an
  HTTP request to itself, and nothing maps a path or method chosen by the server.
- **Stolen server DB:** the box keys are stored as SHA-256 only, there are no command credentials, and no box
  can be reached from the DB alone. (`secrets/` holds Storytel and Spotify: phase 1's existing exposure.)
- **Compromised server, or anyone on the tailnet** (the PWA port has no login, phase 1's decision), bounded by
  the allowlist. It can:
  - play any library entry at any hour, at up to `volume_cap`, and raise the cap to 100 (4c). Phase 1 already
    lets it put any link into the library, so "what" was already its; phase 4 adds "when";
  - set settings to drain the battery (`idle_shutdown_min` 0, `wifi_ps_bt_off` 1);
  - see nearby SSIDs; forget non-current networks and the speakers;
  - pair the nearest speaker that is in pairing mode;
  - shut the box down repeatedly; ask for a Soloist update from the updater's own source.

  It **cannot**:
  - run code, read or write files, upload or delete media;
  - read the box token, Storytel or Spotify secrets;
  - change `server_url`, unlink the box silently, start the hotspot or turn Wi-Fi off;
  - reach the box's LAN or any other box route.
- **Replay and floods:** random ids, a 64-id dedup and a 10 s TTL; 8 commands waiting per box; the server's
  rate limit. Logs carry op names and codes only.

## Order and rows

1. **Before 4a:** AM-180's owed field run (real box, real proxy, `check.py`), adding a 24 h log of wait
   durations and reconnects. That gives the real `deliver`/`wire` numbers behind the go/no-go table.
2. 4a + 4b together (one row each), field-measured against the table above.
3. 4c (after AM-188 lands, so both desired-state kinds share the `wait` field pattern).
4. 4d, 4e, 4f (they share the job mechanism from 4d).

## Owner answers (2026-12-08)

1. **Activity: yes.** A remote player tap counts as a button press, and so do taps on the box's own page
   (today they do not; 4b adds `touch_activity` to those routes too). The lease, the link and the pushes never count.
2. **Settings: last-writer-wins per key**, box-screen edits adopted by the server (4c as designed).
3. **Wi-Fi "connect now" stays in the server app.** 4d keeps `wifi.connect` (known networks only) and adds a
   **box-side way back**, so the box can not strand itself: before switching, the box remembers the active
   connection; after the switch it waits up to 45 s for a default route AND a successful link request to the
   server (`GET healthz` on the sync address); if either fails it re-activates the previous connection itself
   (not relying on NetworkManager's own fallback, which is unverified) and posts the result as
   `{"ok": false, "reason": "no-internet"|"not-found"|"auth", "back": true}`. Only when the way back fails too does
   the box fall through to its normal no-network path (auto-off/probe, the hotspot button). The PWA shows
   "Boksen bytter nett …", then "Koblet til <nett>" or "Kom ikke på <nett> – tilbake på <forrige>".
   Field check: connect to a reachable known network and back 5/5; to a known but absent network 5/5 back on
   the previous one within 90 s.
4. **Bluetooth works as on the box's own page today**: list with the live refresh while the sheet is open
   (lease-bound, the 5 s `loadBt` cadence), scan, pair, connect, disconnect, forget, rename and visible
   (`bt.rename {mac, name}`, `bt.visible {on}` join the allowlist). Pairing still needs the speaker in pairing
   mode near the box; the sheet says so. `a2dp_guard` stays on scan/pair/visible (discovery stutters A2DP) —
   the same refusal the box's page gives today, worded the same.
5. **No login on the PWA port** (the tailnet is the owner's), with an in-page confirm before shutdown/restart.

Also changed since this design was written: AM-188 put the saved networks' **names** in the state report
(`wifi: {saved, current}`), so `wifi.status` only adds signal and scan results; scan results still pass through
the server's memory only.
