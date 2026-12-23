# vibb-server: the phone app and the library on an always-on server

Owner's decisions (2026-12-08) on the proposal in the design draft (phases 0-5):

1. **Several boxes, one shared library.** The server PWA has a box picker at the very top; the choice
   applies to all three tabs. In the library the parent chooses which entries the chosen box has
   ("ticks", per box).
2. **Old boxes migrate.** The first link of a box carries its library (sections, entries, section logos,
   covers, the Spotify API credentials for follow-profile) to the server. Storytel: the owner logs in again
   on the server (no password over the wire).
3. **The link is always up** while the box's Wi-Fi is up (long-poll), so it is responsive. Wi-Fi saving
   still wins: the link never turns Wi-Fi on and never holds auto-off.
4. **Hosting is the owner's**: the OCI node is a layer-4 edge, TLS and the server run at home (Proxmox).
   The server speaks plain HTTP on two ports; exposure is the owner's proxy setup.
5. **Sync address** (e.g. `https://sync.example.com`) is set in the box's install run (`VIBB_SERVER=`) and
   in docker compose (`.env`); the box's local PWA can also set it before linking.
6. **A linked box's local PWA shows the library read-only**, with a link to the server PWA.

Phases: **1** server owns the library, boxes mirror it and report status (this plan's rows); 2 the server
lists NRK/RSS; 3 Storytel token from the server (password off the box); 4 player/Wi-Fi/BT relayed over
the link; 5 uploads while the box is away.

## Phase 1 contract

Everything JSON unless said. Python 3.11 stdlib on both sides (Pillow optional for thumbnails).

### Server layout and config

- `server/vibbserver.py` (entry point, two `ThreadingHTTPServer`s), `server/store.py` (SQLite), more
  modules as needed; imports the box's `pi/vibb/*` (`content`, `storytel`, `spotify_web`, `libdoc`) via
  `PYTHONPATH`. `server/Dockerfile` (build context = repo root), `server/docker-compose.yml`,
  `server/.env.example`, `server/README.md` (setup, Caddy/L4 notes).
- Env: `VIBB_SERVER_DATA` (`/data`), `VIBB_SYNC_BIND` (`0.0.0.0:3681`), `VIBB_PWA_BIND` (`0.0.0.0:3680`),
  `VIBB_PUBLIC_URL` (the sync address boxes use), `VIBB_PWA_URL` (the address phones open, tailnet),
  `VIBB_PWA_HOSTS` (allowed `Host` values on the PWA port; default: `VIBB_PWA_URL`'s host + localhost),
  `VIBB_WAIT_S` (long-poll, default 50), `VIBB_ALLOW_PRIVATE_FETCH` (tests only).
- Data in `/data`: `vibb.db` (WAL), `covers/<sha256>.jpg`, `secrets/` (0700: Storytel login, Spotify API
  credentials), Storytel/state dirs pointed at `/data` through the modules' own env vars.
- Container: non-root, read-only root fs, `/data` volume, healthcheck on `GET /api/box/v1/healthz`.
- **SSRF guard**: every outbound fetch from the server process refuses loopback, private, link-local,
  CGNAT and metadata addresses, after redirects too (a guard at connect time, e.g. around
  `socket.create_connection`). Off only with `VIBB_ALLOW_PRIVATE_FETCH=1`.
- Never logged: box keys, pairing secrets, Storytel login/JWT, Spotify API secret, `Authorization`.

### The library on the server

- One shared document in `normalize_library` form (moved verbatim to `pi/vibb/libdoc.py`, re-exported by
  `library.py`). Entry ids are `sha1(target)[:8]`, so the same link has the same id on every box.
- A section picture on the server is `"image": "cover:<sha256>"`; the box downloads the cover and rewrites
  `image` to its own file. Entry covers are a separate map `entry id -> sha256` (from the box's report,
  which wins, or from a server lookup at add time, keyed by the target's id).
- Ticks: per box a set of entry ids. A box's library = the shared document filtered to its ticks, empty
  sections dropped. `version` = `sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")))[:16]` of
  that filtered document.
- Unticking an entry from a box that had it keeps the box's offline copies (`retained`, schema 2): the
  entry is hidden on that box until it is ticked again; removing the entry from the library removes it from
  every box's ticks and copies. The server app shows each box's hidden copies (count, size).
- Removing an entry removes it from every box's ticks. Follow-profile sections are synced by the server
  (`spotify_web`, every 6 h and on change); a new entry in such a section is ticked for every box that has
  any entry of that section.

### Box API (sync port), prefix `/api/box/v1/`

Auth `Authorization: Bearer <box_id>.<key>` (key 32 bytes urlsafe; server stores only its SHA-256,
compared with `hmac.compare_digest`). Unknown or revoked key: `401 {"error": "unlinked"}`.
Bodies are capped (state 256 KB, import 4 MB, cover 512 KB).

| Route | What |
|---|---|
| `POST pair/start` `{name, host, h}` | no auth. `h` = sha256 hex of the box's secret S (16 Crockford chars). -> `{pair_id, pwa_url, expires_in: 600}`. At most 5 pending, 20 starts an hour |
| `GET pair/<pair_id>?proof=<S>` | no auth. `202 {"state": "waiting"}` / `200 {box_id, key}` exactly once / `404` expired, denied or collected / `403` wrong proof (5 wrong = pairing dropped) |
| `GET healthz` | no auth, `{"ok": true}` |
| `GET hold?s=<n>` | no auth: waits n s (cap 60, 2 at once, 30 an hour, else `429`), `{"ok": true, "s"}`. For `server/check.py`: a long-poll-length request through the proxies (AM-187) |
| `POST import` `{library, spotify_api?}` | once per box (`409` after). The box's normalized library, section images already as `cover:<sha>` (covers PUT first). Merge: sections by id (the server's name/picture win), entries by id (the server's fields win), new ones appended; this box is ticked for all its imported entries. `spotify_api` stored only when the server has none. -> `{version}` |
| `GET library` | `{version, library}` for this box; `ETag: "<version>"`, `If-None-Match` -> 304. `library.retain` (only when non-empty): targets the box was unticked from and keeps the offline copies of (owner 2026-12-08); the box removes it before its apply path and does not prune those targets |
| `GET wait?v=<version>` | long-poll up to `VIBB_WAIT_S`; answers at once when this box's version != `v`. -> `{version}`. Marks the box online while held |
| `POST state` | the report below -> `{need: [sha256, ...]}` covers the server lacks |
| `PUT covers/<sha256>` | raw `image/jpeg` or `image/png`, hash checked -> 204 |
| `GET covers/<sha256>` | the bytes, `Cache-Control: max-age=31536000, immutable` |

State report (sent on connect, after a sweep pass, on a `library_status()` change debounced 30 s, else at
most every 5 min while linked):

```
{"library_version", "status": <library_status() unchanged>, "covers": {entry_id: sha256},
 "media": [{"collection", "path", "files", "bytes"}], "disk": {"free", "total"},
 "battery": {"pct", "charging"} | null, "sw": "<short hash> (<branch>)" | null, "engine": "soloist|golibrespot",
 "storytel": "ok|none|refused", "soloist": "<state>", "host": "<name>.local", "name": "<box name>",
 "retained": {"count", "bytes"}, "wifi": {"saved": [names], "current": name | null} | null,
 "stats": {"bt": {"count", "bt_play_s", "last_at"} | null,
           "charge": {"current": {"on_s", "start_pct", "last_pct"} | null,
                      "last": {"on_s", "by": {"bt", "local", "sonos"}, "start_pct", "end_pct"} | null} | null}}
```

`stats` (2026-12-23): the box's Bluetooth crash count (AM-149) and charge ledger (AM-153) in short,
from the daemon's in-memory summaries, so the box's facts in the server's phone app show the same
rows as the box's own card. Numbers only (store.stats_report); `/boxes` passes it through.

No secrets. The names of the box's saved Wi-Fi networks and the one it is on are reported (owner
2026-12-08, AM-188, reversing the earlier "no SSIDs"); never a password.

### The link's cost (assessed 2026-12-08, not measured)

The box is on only while used (idle shutdown, default 5 min) and draws ~240 mA playing over Bluetooth
(5 h 04 min on the 1200 mAh cell, `battledger.py`). At home Wi-Fi stays associated anyway (auto-off acts only
without a known network) with power save on (off only while streaming). A held long-poll adds ~2-4 small
packets a minute against ~10 beacon wakes a second the radio already does: estimated well under 1 mA, i.e.
below the ledger's 1 % resolution. The rules that keep it there:

- **One TLS connection, kept alive** (`http.client.HTTPSConnection`, reused): no handshake per poll.
- **Socket timeout = wait + 15 s**, so a silently dropped NAT/proxy path is noticed; no extra pings.
- **Never counts as activity** for idle shutdown (`idle.py`), never holds or wakes Wi-Fi, never touches the
  power-save governor; runs only while the link is up and not in hotspot.
- **Nothing heavy over A2DP**: cover uploads/downloads and the import wait on `library.BUSY_CHECK`; the
  library and state bodies are small and gzip-free on the box side.
- **State reports are change-driven** (debounced) with a 5-min floor, not a timer per second.
- Field check (AM-180): `wlan0` rx/tx packet counters over 10 idle minutes with the link on and off.

### Box side

- `/etc/vibb/server.json` (0600 root): `{url, box_id, key, pwa_url, linked_at}`; in `backup.py`'s secrets
  list. The address alone is the settings key `server_url` (https, or http to localhost for tests); install
  writes it from `VIBB_SERVER=`.
- `pi/vibb/serverlink.py`: one daemon thread when `server_url` is set. Runs only while Wi-Fi is up and not in
  hotspot; never wakes Wi-Fi, never counts as activity for auto-off. Long-poll `wait`; on a new version
  `GET library` -> fetch missing section covers to `ART_DIR` -> the same apply path as `PUT /library`
  (normalize, `LIB_LOCK`, save, prune, `wake_sync`; one helper shared with the route). Covers and other
  uploads wait on `library.BUSY_CHECK` (audio that needs the radio). Backoff 5 s, 15 s, 60 s, 5 min, cap
  15 min, +-20 % jitter; `401` -> `server.json` renamed `.revoked`, box standalone.
- Pairing from the box's screen: Settings -> "Link server" (shown when `server_url` is set and the box is
  not linked) -> `pair/start` -> a QR of `<pwa_url>/#link=<pair_id>.<S>` (fragment, like "Link phone"),
  S in Crockford groups under it, "Waiting for approval..." -> polls every 3 s for 10 min -> writes
  `server.json` -> first-link migration: PUT section covers, `POST import` (old `library.json` kept as
  `library.json.pre-server`), then the normal loop.
- **Server mode** (`server.json` present): `PUT /library`, `POST /library/section-logo` and the
  library-writing part of `/spotify/profile` answer `409 {"error": "managed-by-server", "pwa": <pwa_url>}`;
  the box's own profile sync is skipped. `GET /library` adds top-level `"managed": {"by": "server", "pwa":
  <pwa_url>, "last_ok": <epoch>}`. Everything else (player, Wi-Fi, hotspot, BT, Soloist, Storytel login,
  uploads, settings) is unchanged.

### Server PWA (PWA port)

- Serves `pi/web/` as is, with `<meta name="vibb-mode" content="server">` injected into `index.html`.
  No token. CSRF: every non-GET needs `Content-Type: application/json` and a `Host` in `VIBB_PWA_HOSTS`;
  no CORS, no `OPTIONS` (the box's rule).
- Routes the box also has, same shapes: `GET/PUT /library` (shared document; entries carry `image:
  "cover:<sha>"`, `image_v: 1`; `PUT /library?box=<id>` ticks new entry ids for that box), `GET /library/status?box=<id>`
  (the box's last report + `as_of`), `GET /lookup?target=` (image -> `cover:<sha>`), `POST /library/section-logo`,
  `GET /artwork?path=cover:<sha>` (immutable), `/storytel/status|credentials|logout|shelf` (the server's own
  login), `GET /media?box=<id>` (from the report).
- Server-only routes: `GET /boxes` -> `{boxes: [{id, name, host, online, last_seen, battery, disk, sw}],
  pending: [{pair_id, name, host, asked_at}]}`; `POST /link {pair_id, s}` (approve); `POST /pair/<id>/deny`;
  `POST /boxes/<id>/rename {name}`; `POST /boxes/<id>/unlink`; `GET /ticks` -> `{box_id: [entry ids]}`;
  `POST /boxes/<id>/ticks {add: [], remove: []}`.
- In server mode the PWA: box picker at the top of every tab (remembered per phone); library rows not on
  the chosen box dimmed with "Ikke på <boks>", a switch for it in the entry sheet; the add form has a switch
  per box (the chosen box on); status lines from the chosen box's report with "sist sett"; Player tab = the box's card
  (online / last seen, battery) and "Åpne boksen (samme Wi-Fi)" -> `http://<host>:3679/` (remote control
  is phase 4); Settings tab = Boxes (pending approvals, rename, unlink), the chosen box's Wi-Fi (AM-188) and the
  Storytel login. Opening
  `/#link=<pair_id>.<S>` shows the approval sheet.
- On a linked box's local PWA (`managed` in `GET /library`): the library read-only with a banner and the
  link to the server PWA.

## Phase 4 pre-step: Wi-Fi in advance (AM-188)

Owner's decisions (2026-12-08): the parent adds a Wi-Fi network (name, password, optionally hidden) in
the server app for one or more boxes, while they may be off. Each box saves it at its next contact (as
`/wifi/add` does: a profile, no switch away from a working network) and confirms; the server then
deletes the password. The box reports the names of its saved networks (never passwords), and the one
it is on. Removing a network from a box is a live action (phase 4), not this.

**On the server**
- Table `wifi` (schema 3), one row per (box, network): `id` (16 hex), `box_id`, `ssid`, `hidden`,
  `open`, `state` (`pending` | `failed`), `added_at`. The password is NOT in `vibb.db`: it sits in
  `secrets/wifi.json` (`server/wifivault.py`: `{id: password}`, 0600 from creation in the 0700 dir,
  atomic rewrite) until the box answers. A file rather than a row: the database is what every route,
  report and backup recipe reads, and a deleted row lives on in the WAL and SQLite's free pages; a
  rewritten small file does not. Not encrypted: the key could only live on the same disk (the server
  keeps only the SHA-256 of a box's key, so it cannot encrypt to the box). The Storytel login lives
  in `secrets/` on the same terms.
- Deleted: on the box's confirm (saved -> row and password; not saved -> password, the row stays
  `failed`); when the app removes it; when the same name is added again for that box (replaced);
  when the box is removed (`POST /boxes/<id>/unlink`); at start, any vault entry no `pending` row
  names. A `pending` row whose password is missing turns `failed`.
- Never in a log, an error text or an answer to the phone app. Logged: "a network waits for N
  box(es)", "box X saved network <id>".
- At most 20 waiting per box (`429`).

**Phone app (PWA port)**

| Route | What |
|---|---|
| `GET /wifi?box=<id>` | `{saved: [names] \| null, current, as_of, pending: [{id, ssid, hidden, state, added_at}]}` - `saved`/`current` from the box's last report (`null` before one carries `wifi`); never a password |
| `POST /wifi` `{ssid, password, hidden, boxes}` | `ssid` 1-32 bytes UTF-8, printable; `password` 8-63 printable ASCII, or `""`/absent = open; `hidden` bool; `boxes` 1+ distinct box ids. -> `{ok, boxes}`. `400` bad input (the text never holds the password), `404` unknown box (nothing saved), `429` |
| `POST /wifi/<id>/remove` | takes one back (waiting or failed). Idempotent `{ok: true}` |

**Box API**, prefix `/api/box/v1/`:

| Route | What |
|---|---|
| `GET wait?v=&l=&w=<wifi_version>` | with `w` the answer adds `wifi: [ids]` (this box's `pending`, sorted) and `wifi_version` (`""` when none, else `sha256(",".join(ids))[:16]`); answers at once when that differs from `w`; adding a network wakes the wait. Without `w`, no `wifi` (an older box) |
| `GET wifi/<id>` | `{id, ssid, password \| null, hidden}`, `Cache-Control: no-store`; `404` unless `pending` for this box. The only answer that carries a Wi-Fi password |
| `POST wifi/<id>` `{ok: bool}` | the box saved it or could not. `{ok: true}`; `404` when nothing waits (a confirm sent twice: the box is done either way). The box never sends the password back, nor NetworkManager's text |

**On the box**
- `serverlink.Link(save_wifi=)`: after each wait, every id -> `GET wifi/<id>` -> `save_wifi(ssid,
  password, hidden)` -> `POST wifi/<id> {ok}`; a saved one forces a state report (the app sees the name
  at once). `save_wifi` = `daemon._server_save_wifi` = `netmgmt.wifi_add(ssid, password, hidden=)`.
- Idempotent: a saved name is updated in place (`connection modify`: password, hidden), never a second
  profile; an open network already saved counts as saved (`known`). So a confirm lost on the way only
  means the same profile is written again at the next contact.
- Busy (another Wi-Fi operation holds `WIFI_LOCK`): no confirm; `w` stays the same, the wait is held,
  the next turn tries again.
- The radio rule: `wifi_add` writes a profile and nothing else - no scan, no `connection up`; a
  connected device is not switched (NM autoconnects only a device without a connection, and the link
  runs only while the box is on a network). So it needs no Bluetooth quiesce and does not wait for
  `BUSY_CHECK`; `/wifi/add` has never had one either.
- Report: `wifi: {saved: netmgmt.saved_wifi(), current: the /system snapshot's network}` - profile
  NAMES (for profiles the box makes, the SSID; one made elsewhere may be named otherwise, e.g. Raspberry
  Pi Imager's `preconfigured`), the setup hotspot left out; one NetworkManager read, cached like the
  snapshot (2 min, dropped by every Wi-Fi operation of the box's own).
- The password is held only for the `nmcli` call (in its argv for that moment, as `/wifi/add` always
  was); never logged, never in a report.

Fixtures: `contracts/server/wait_answer_wifi.json`, `wifi_item_answer.json`, `wifi_done.json`,
`wifi_add.json`, `wifi_answer.json`; `state_report.json` has `wifi`. Fixture passwords are `FAKE-...`.

## "Nytt": what is new, and what needs the parent (AM-192)

Owner's design (2026-12-20): a bell in the server app's header with a badge; it opens "Nytt" (last 30
days, all boxes). Built:

- **Facts.** NRK/RSS: the server's own listings (`lister.check`: a changed listing's episodes above the
  previous listing's newest, at most 10 a check; none on an entry's first listing, none when the two share
  nothing - a relisting). Followed profiles: `apply_profiles`' new playlists (not a section's first fill).
  Spotify shows and Storytel: only the boxes know, so the state report gains `newest` (`{entry id: {id,
  title, unsure?}}`, `library.library_newest`: the newest item the box HAS; ids and titles, never an
  address; never in the LAN-open `GET /library/status`). A box's new newest is a row only when its previous
  report said it had all of the entry (`done`, `walked`) and named another newest: a first report, a box
  catching up, a show walked bit by bit are only known (the baseline). New songs in a playlist are not news.
- **Store** (schema 6): `news (entry_id, item, kind, title, first_at, seen_at, event)`, written when the
  server learns something (a report saved, a listing refreshed, profiles applied), no timer of its own;
  30 days / 200 rows in the feed; a row no box names for 30 days, or of an entry gone, is deleted.
- **`GET /news?tz=<minutes east of UTC>`** (PWA port, the host check like every PWA route) ->
  `{as_of, problems, rows}` (`contracts/server/news_answer.json`). Problems, live from the last reports and
  gone when fixed: an entry `parked` on a box, Storytel refused (a box's report, or the server's own
  login: then every box with a Storytel entry). A box away > 24 h raises nothing, not even what its last
  report said (owner 2026-12-21: away is normal - nobody has listened for a while); the same for the
  orange lines under the box picker (away > 7 days). "Last seen" in grey stays. Rows: one per
  new thing, several of one entry on one (phone's) day with the same chips coalesced; per box that has the
  entry ticked `have` (its newest is this item or later: the listing's order for NRK/RSS, else when the
  server first saw it; a playlist: status `done`), `walked` (a Spotify show under Soloist: walked, not known
  to be whole - shown "↓ <box>", neutral, never the green ✓), `wait`, `unknown` (go-librespot, a box
  without `newest`, no report); `streamed` (cache 0) has no chips.
- **App**: the bell (server only) and badge = open problems + rows this phone has not seen (localStorage
  `vibb.news.seen`: row key -> its chips when the sheet was last open); a dot on those rows. Fetched at
  load, on `loadBoxes` (the existing refresh round, at most once per 10 s), on open; no loop of its own.
  A tap opens the entry's sheet in the Library tab; a problem goes where it is fixed. The orange attention
  lines stay as they are.

## Rows

| Row | What | State |
|---|---|---|
| AM-179 | Server: store, box API, pairing, merge/import, ticks, PWA routes, SSRF guard, Docker | built 2026-12-08; Docker untested here |
| AM-180 | Box: `serverlink.py`, pairing screen, migration, server mode 409s, install `VIBB_SERVER=` | built 2026-12-08; FIELD 2026-12-08 on zero2 behind the owner's OCI L4 edge + home Caddy: `check.py` green (55 s hold), QR scanned off the LCD, link + import (15 entries) + listings + ticks work. Owed: wlan0 packet count, auto-off with the link up, 24 h log. Found: the L4 edge (caddy-l4, Go defaults) TCP-keepalive-probes every idle connection every 15 s - the link's real radio cost; caddy-l4 has no option for it (owner: no nginx) |
| AM-181 | PWA: server mode (box picker, ticks, approval, boxes, read-only local library) | built 2026-12-08; headless Chromium only |
| AM-182 | Unticked entries keep their copies on the box (`retain`, schema 2); the add form's switch per box; hidden copies on the box card | built 2026-12-08 |
| AM-183 | Phase 2: the server lists NRK/RSS (`server/lister.py`, `wait` listings, `GET listings/<id>`); a linked box stops asking the sources (`docs/PLAN-server-phase2.md`). Found on the way: `content.py` run as the sweep's subprocess died on import since 2026-07-25 (`vibb/token.py` shadowed stdlib `token`) - fixed; on the box look for `sync exited 1` | built 2026-12-08; real NRK/RSS untested |
| AM-184 | Phase 3: the Storytel password leaves linked boxes; `POST storytel/token`, proactive asks (sweep, Sonos), Sonos notice "Trenger server" with "A: spill her" (`docs/PLAN-server-phase3.md`) | built 2026-12-08; real Storytel untested |
| AM-185 | `contracts/server/` example JSON read by both sides' tests; quiet orange lines at the top of the server app; a linked box's Storytel card | built 2026-12-08 |
| AM-186 | The box's own app has a Server card: status, the sync address (settings `server_url`), the server app link, and unlink without the server (owner 2026-12-08: keep "with or without a server" alive). The work lives on branch `server` until a box has run it | built 2026-12-08 |
| AM-187 | The box reports the commit it was installed from (`sw` = `"<short hash> (<branch>)"`, install.sh -> `/usr/local/lib/vibb-py/sw.json`); the server app removes a box that is gone ("Fjern boksen", idempotent); `server/check.py` checks the owner's setup (healthz + TLS, a 55 s `hold` through the proxies, the phone app, `--public-ip-check`) | built 2026-12-08; owed: check.py against the real proxy chain, `sw` from a real install |
| AM-188 | Wi-Fi in advance: networks added in the server app (name, password, hidden; per box) wait on the server (password in `secrets/wifi.json` 0600, not the database) and are saved by each box at its next contact (wait `wifi` ids -> `GET wifi/<id>` -> `netmgmt.wifi_add` -> `POST wifi/<id>`), then the password is deleted; the box reports its saved networks' names; the server app's Wi-Fi card (known, "Venter på <boks>", Legg til nett) | built 2026-12-08; fake NetworkManager only, owed: a real box saving a network (hidden too) without leaving its own, the card on a phone |
| AM-189 | Phase 4a + 4b (`docs/PLAN-server-phase4.md`): the command channel (`POST /boxes/<id>/do`, `wait c=1`, the lease, `POST live`; `server/remote.py`, `pi/vibb/remote.py`, `daemon.REMOTE_OPS`), the player card in the server app, remote and box-page player taps count as activity, the hourly field-log lines | built 2026-12-08; owed: the go/no-go latency table, A2DP 30 min watched, packets watched vs. not, the card on a phone |
| AM-190 | Phase 4c: box settings as desired state (schema 4 `box_settings`, `pi/vibb/settingspec.py`), plus the Soloist API key set once in the server app and delivered to Soloist boxes (`secrets/soloist.json` 0600, kept for new boxes; owner 2026-12-08 - replaces phase 4's "never the Soloist key"; pairing stays a 4f action) | built 2026-12-08; owed: offline brightness change applied on link-up, conflict trials, a real key delivered |
| AM-191 | Phase 5 (`docs/PLAN-server-phase5.md`): each box's bookmarks mirrored on the server (per box, owner 2026-12-15) in the state report, and "Erstatter <box>" on approval so a new card inherits ticks, settings, Wi-Fi and bookmarks; restic stays for standalone boxes | built 2026-12-17 (`tests/server_bookmarks.py`, `tests/serverlink_bookmarks.py`); owed: the plan's three field checks (pause -> server within 60 s, tcpdump over BT, replace drill on zero2) |
| AM-192 | "Nytt" (above): the bell and sheet in the server app, `news` (schema 6, `server/news.py`, `GET /news`), the box's `newest` in its report (`tests/server_news.py`, `tests/library_newest.py`, `tests/pwa_news.py`) | built 2026-12-20; headless Chromium only. Owed: a real NRK/RSS new episode turning ⋯ -> ✓ as a box catches up, a Storytel book and a Spotify show on a real Soloist box, the badge on a phone |
