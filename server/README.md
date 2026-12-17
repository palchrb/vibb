# vibb-server

The shared library and the phone app on an always-on host (phase 1 of
`docs/PLAN-server.md`, row AM-179). Python 3.11 stdlib (Pillow optional),
one SQLite file, two plain-HTTP ports. TLS and exposure are the owner's
proxy's job.

| Port | Bind (env) | What | Exposure |
|---|---|---|---|
| 3681 | `VIBB_SYNC_BIND` | box API, `/api/box/v1/...` | public, behind the owner's proxy (`VIBB_PUBLIC_URL`) |
| 3680 | `VIBB_PWA_BIND` | the phone app (`pi/web`, server mode) | tailnet only (`VIBB_PWA_URL`) |

The phone port has no login: whoever reaches it manages the library and
approves boxes. Keep it off the internet.

## Setup

```sh
cd server
cp .env.example .env            # edit the addresses and host names
mkdir -p data && sudo chown 10001:10001 data
docker compose up -d --build
docker compose logs -f          # "vibb-server: box API on 0.0.0.0:3681, ..."
```

Or use the image GitHub builds (`.github/workflows/server-image.yml`,
amd64 and arm64, on every push to `server` or `main` that touches
`server/`, `pi/vibb/` or `pi/web/`) instead of building on the host. Put
`VIBB_IMAGE=ghcr.io/<github-user>/vibb-server:server` in `.env`, then:

```sh
docker compose pull && docker compose up -d
```

Tags: `server` and `main` (the branch's newest build), `sha-<short>` (one
commit, for pinning or rolling back) and `1.2.3` / `1.2` for a `v1.2.3`
tag. A new GHCR package is private: make it public under the package's
settings on GitHub, or `docker login ghcr.io` on the host with a token
that has `read:packages`. The compose file and `.env` still come from the
checkout.

The image is built from the repo root (`context: ..`) and copies only
`pi/vibb`, `pi/web` and `server`. It runs as uid 10001 with a read-only
root filesystem, `/tmp` on tmpfs and `./data` as `/data`. The healthcheck
asks `GET /api/box/v1/healthz`.

Without docker (development):

```sh
VIBB_SERVER_DATA=/tmp/vibb-data VIBB_PWA_URL=http://localhost:3680 \
  python3 server/vibbserver.py
```

### Environment

| Variable | Default | |
|---|---|---|
| `VIBB_SERVER_DATA` | `/data` | `vibb.db`, `covers/`, `secrets/`, `state/`, `cache/` |
| `VIBB_SYNC_BIND` | `0.0.0.0:3681` | box API |
| `VIBB_PWA_BIND` | `0.0.0.0:3680` | phone app |
| `VIBB_PUBLIC_URL` | | the sync address boxes use (`https://sync.example.com`) |
| `VIBB_PWA_URL` | | the address phones open; goes into the box's pairing QR |
| `VIBB_PWA_HOSTS` | host of `VIBB_PWA_URL`, `localhost`, `127.0.0.1`, `::1` | allowed `Host` names on the phone port (comma-separated, no port) |
| `VIBB_WAIT_S` | `50` | the longest a box's long-poll is held: what your proxies allow. A box asks for its own length (`t=`, 240 s) and gets the shorter; a box without `t=` gets at most 50 s. Raise to `240` once the proxies pass it (below) |
| `VIBB_REMOTE_TIMEOUT_S` | `10` | phase 4a: how long a tap from the phone app lives (never queued past it) |
| `VIBB_SPOTIFY_DEFAULT_CACHE` | `1` | a new Spotify entry's offline choice (others: 0) |
| `VIBB_PROFILE_SYNC_S` | `21600` | follow-profile sections, every 6 h (and on change) |
| `VIBB_COVERFILL` | `1` | `0` turns off fetching covers no box sent (Spotify, NRK, RSS; one at a time, a failure retried after a day; a box's cover always wins) |
| `VIBB_ALLOW_PRIVATE_FETCH` | | `1` turns the SSRF guard off. Tests only |
| `VIBB_PROBE_ADDR` | `1.1.1.1:443` | the box modules' "is there internet" probe, which `/lookup` asks first |
| `VIBB_SYNC_PUBLISH`, `VIBB_PWA_PUBLISH` | `3681`, `127.0.0.1:3680` | compose port mappings on the host |

## The sync side behind a proxy

The box holds one keep-alive connection with a long-poll on it
(`GET /api/box/v1/wait?...&t=240`). The server holds it for the shorter
of the box's `t` and `VIBB_WAIT_S` (50 s by default). Every answer wakes
the box's Wi-Fi radio from its power-save nap, so a long hold saves
battery: with `VIBB_WAIT_S=240` a quiet box is woken by the link about
once in four minutes instead of every 50 s. Commands from the phone app
still answer the held wait at once.

Every proxy on the way must let a quiet response sit that long, or every
poll ends in a 502/504 or a cut connection. For 240 s: Caddy's
`read_timeout`/`write_timeout` and the server-wide `write_idle` (1 min by
default in Caddy 2.11+) at 5 min, and the L4 edge's idle timeout no
shorter. A TCP keepalive probe every 15 s from the edge
(caddy-l4's listener default) wakes the box's radio too: give it minutes.
Then set `VIBB_WAIT_S=240` and run `server/check.py`, which holds a
request `VIBB_WAIT_S` + 5 s.

Caddy (on the Proxmox host or a VM in front of the container; the OCI
node is a layer-4 edge that passes TLS through to it), for
`VIBB_WAIT_S=240`:

```caddyfile
{
	servers {
		timeouts {
			write_idle 5m
		}
	}
}
```

```caddyfile
sync.example.com {
	reverse_proxy 10.0.0.20:3681 {
		transport http {
			read_timeout 5m
			write_timeout 5m
			keepalive 6m
		}
		flush_interval -1
	}
}
```

Only `/api/box/v1/*` is served on that port; nothing else needs to pass.
The phone port stays on the tailnet: publish it on the host's tailnet IP
(`VIBB_PWA_PUBLISH=100.x.y.z:3680`) or put `tailscale serve` in front
for HTTPS, and list the names phones use in `VIBB_PWA_HOSTS`.

## Sjekk oppsettet

One command checks the chain from a machine on the tailnet (the docker
host will do; Python 3 stdlib, no repo setup):

```sh
python3 server/check.py https://sync.example.com http://vibb-server:3680
python3 server/check.py                      # both addresses from server/.env
python3 server/check.py --public-ip-check    # + the line for a phone on mobile data
```

It checks, one ✓/✗ line each, with what to fix under a ✗:

1. the sync address answers `GET /api/box/v1/healthz` with
   `{"ok": true}` over HTTPS, its TLS certificate is valid (and not
   within 14 days of running out), and it does not show the phone app;
2. a request held `VIBB_WAIT_S` + 5 s (55 s by default;
   `GET /api/box/v1/hold?s=`, `--hold` to choose) comes back through
   every proxy. A 502/504 is Caddy's `read_timeout`; a connection cut
   with no answer is usually the L4 edge's idle timeout or Caddy's
   `write_idle`;
3. the phone app answers on its address, in server mode (a `403 host not
   allowed` means its name is missing from `VIBB_PWA_HOSTS`);
4. `--public-ip-check`: the phone port must NOT answer from the internet.
   That cannot be seen from inside the tailnet, so it prints the `curl`
   line to run from a phone on mobile data (Wi-Fi and Tailscale off).

Exit 0 when all passed. `--hold <s>` (max 60) shortens the wait;
`--allow-http` takes a plain-http sync address (tests only).

## Data

Everything lives in `./data`:

- `vibb.db` (+ `-wal`, `-shm`): the library, the boxes (only SHA-256 of
  their keys), ticks, entry covers, pairings, each box's settings and,
  since phase 5, each box's bookmarks (where every child is in every
  book)
- `covers/<sha256>.jpg`: content-addressed pictures
- `secrets/` (0700): `storytel.json` (the Storytel login),
  `spotify-api.json` (the Spotify app credentials, from the first box),
  `wifi.json` (Wi-Fi passwords waiting for a box, AM-188; gone once
  each box has answered, absent when nothing waits), `soloist.json`
  (the Soloist API key set in the app, kept for boxes linked later)
- `state/` (0700): the Storytel session
- `cache/`: what lookups downloaded (can be deleted)

## Backup

`./data` (`vibb.db`, `secrets/`, `covers/`) is now the one copy of the
household's places: a linked box sends its bookmarks here (its own
scheduled restic backup is off by default, phase 5), and a box whose SD
card dies is replaced from here ("Erstatter <box>" when the new one is
approved). Back up `./data` whole. For a consistent copy while running,
take the database with SQLite's online backup, then any file backup of
the copy and the rest:

```sh
sqlite3 data/vibb.db ".backup data/vibb-backup.db"
# or, without sqlite3 on the host:
docker compose exec vibb-server python -c \
  "import sqlite3; s = sqlite3.connect('/data/vibb.db'); d = sqlite3.connect('/data/vibb-backup.db'); s.backup(d)"
tar czf vibb-server-$(date +%F).tgz -C data vibb-backup.db covers secrets
```

or stop the container (`docker compose stop`), copy `data/`, start it.
The backup holds the Storytel password and the Spotify secret, and the
password of any Wi-Fi network still waiting for a box: keep it where the
box backups are.

## Tests

```sh
python3 tests/server_pairing.py
python3 tests/server_sync.py
python3 tests/server_pwa.py
python3 tests/server_netguard.py
python3 tests/server_remove_box.py
python3 tests/server_check.py
python3 tests/server_wifi.py
python3 tests/server_bookmarks.py
```

Each starts the server in-process on ephemeral ports with a temp data dir
(`tests/server_harness.py`); no outside network.

## Contract notes

Where `docs/PLAN-server.md` left a choice, the simplest reading, here:

**Pairing**
- `h` = SHA-256 hex of S, where S is the 16 Crockford characters,
  upper case, no separators. The server takes `proof` (on
  `GET pair/<id>`) and `s` (on `POST /link`) with spaces and dashes
  removed and upper-cased before hashing (no I/L/O substitution).
- `POST pair/start`: `name` (1-64 printable chars) and a 64-hex `h` are
  required (400 otherwise); `host` may be empty. The limits are global,
  not per address (behind a proxy every box has the proxy's address):
  at most 5 pending (waiting or approved, not expired) and 20 starts in
  the last hour, else `429 {"error"}`.
- `POST /link` with a wrong code: `403`, and it counts toward the 5
  wrong proofs that drop the pairing. A pairing can be approved only
  while waiting; `404` otherwise (expired, denied, dropped, unknown).
- The box row and its key are made when the approved pairing is
  collected; the key is returned once and only its SHA-256 is stored.
- `GET /boxes` `pending` lists waiting pairings only (not approved,
  not yet collected ones).

**Box API**
- Unknown routes are `404` before auth; known ones are `401
  {"error": "unlinked"}` without a valid key.
- `GET hold?s=<seconds>` (AM-187, for `check.py`): no key; waits `s`
  (capped at `VIBB_WAIT_S` + 10, at least 60), then `{"ok": true, "s"}`; `400` without a number. At
  most 2 held at once and 30 an hour, globally (`429`): a held request
  costs a thread.
- `GET wait?t=<seconds>`: how long the box will wait (1-3600); held
  for the shorter of it and `VIBB_WAIT_S`. Without it, or a bad one: at
  most 50 s (boxes before `t=`).
- `GET wait` without `v` answers at once. A box unlinked while its wait
  is held gets `401`. A box counts as online while a wait is held or
  for `VIBB_WAIT_S` + 30 s after its last request.
- `POST state`: only the contract's keys are kept (anything else is
  dropped). `wifi` keeps only `{saved: [names], current}`: names that
  are 1-32 bytes and printable, sorted, at most 50; anything else in it
  is dropped (AM-188). `host` updates the box's host; `name` does not
  rename the box (the name from pairing or from `rename` wins). `need`
  = the report's cover hashes, for entries in the shared document, that
  the server does not have.
- `PUT covers/<sha>` also requires the bytes to start like a JPEG or
  PNG (`400` otherwise); the file is `<sha>.jpg` either way and served
  with the type its bytes have.
- Both ports speak HTTP/1.1 keep-alive.

**Wi-Fi in advance (AM-188)**
- The password is in `secrets/wifi.json` (`wifivault.py`), never in
  `vibb.db`; one copy per box it waits for, so each box's answer deletes
  its own. Why not the database or encryption: `docs/PLAN-server.md`.
- `POST /wifi`: the name is trimmed; `password: ""` is an open network.
  The same name already waiting (or failed) for a box is replaced, so a
  mistyped password is fixed by adding it again; replacing does not
  count toward the 20 per box.
- `GET wait` with `w`: `wifi` holds `pending` ids only (a failed one is
  the app's to show, not the box's to fetch again).
- `POST wifi/<id>` takes `{ok: bool}` and nothing else of the box's;
  `400` without a bool.

**Remote control (phase 4a, `server/remote.py`)**
- Commands, leases and pushed statuses live in memory only: a restart
  forgets them (a box is `remote` again at its next wait, seconds later).
- `POST /boxes/<id>/do` checks, in this order: the box exists (`404`),
  the op is one the server relays (`400`; `args` an object, at most
  16 KB as JSON, `413`), the rate (`429`), `no-remote`, `offline`. A tap
  sent with `Sec-Fetch-Site: cross-site` is `403`.
- Only the newest held wait of a box takes commands; an older one (a
  dead connection the box has already replaced) answers at once without
  them.
- A coalesced `player.volume`/`player.seek`: the phone request that sent
  the replaced value gets the newer one's answer.
- A lease that starts while no wait is held answers the box's next wait
  at once. `watch` = the lease's seconds left + 10, also in every
  `POST live` answer; `0` = stop.
- `POST live`: `results` at most 64, `status` an object or `null`; a
  result for an id this box was not given, or one already answered, is
  ignored. The kept status: `artwork` only when `http(s)://`, over 8 KB
  only its scalar values, plus `entry_id` (`target_id` of its `target`).
- `GET /boxes/<id>/timing`: `held_pct` is over the last hour, or since
  the box's first wait after a restart when that is shorter.
- The log: one line per tap (`remote <box> <op> -> <code> in <ms> ms
  (deliver, wire, box)`, `-> offline`, `-> no-remote`, `-> no-answer`),
  and the 24 h field log's line once an hour per box (`link <box>: last
  hour N waits (median, shortest), N answered early, held %, longest
  gap, gaps over 5 s`). Never args, bodies or statuses.

**Box settings (phase 4c)**
- Table `box_settings` (schema 4): per box the values of the synced keys
  (`pi/vibb/settingspec.py`, the box's own table; never `server_url`),
  `rev`, per key the rev of its last change, `applied_rev`.
- The first report carrying `settings` seeds the row from the box. After
  that a reported value that differs is the box's own edit, and adopted,
  when that key's rev <= the report's `base_rev`; otherwise the server's
  newer value stands. `PUT /boxes/<id>/settings` is `409
  no-settings-yet` until the box has reported once.
- `GET wait` with `s` adds `settings_rev`; with `k`, `soloist_key_version`.

**The Soloist key**
- `POST /soloist/key {api_key}` sets or replaces it (the box's shape rule:
  at most 512 printable characters, no whitespace), `""` removes it; the
  same key again, or a removal with none set, changes nothing. Kept in
  `secrets/soloist.json` with a version that changes on each set and
  removal. `GET /soloist/key` (app) says `set`, `changed_at` and per box
  how it took it, never the key. `GET soloist/key` (box) is the one answer
  with the key; `409` for a box whose last report names another engine.

**Import / merge**
- For a section the server has: its name, picture and `spotify_user`
  are kept; the box's picture fills one the server lacks. Section
  pictures that are not `cover:<sha256>` are dropped (on import and on
  every `PUT /library`): a box path means nothing to another box.
- The importing box is ticked for every entry it brought, also those the
  server already had.
- `spotify_api` = `{client_id, client_secret}`; written to
  `secrets/spotify-api.json` (0600) only when none is there.

**Phone app routes**
- `GET /library`: every entry has `image` (`"cover:<sha>"` or `null`),
  `image_v: 1` with a cover; sections with a `cover:` picture also get
  `image_v: 1`. `PUT /library` and `POST /library/section-logo` answer
  with this same shape (the box answers its plain document).
- `PUT /library?box=<id>` with an unknown box: `404`, nothing saved.
  Without `?box=`, new entries are ticked for no box.
- `POST /boxes/<id>/ticks {add, remove}` answers with the full
  `GET /ticks` map; ids not in the document are ignored on `add`.
- `POST /link`, `POST /pair/<id>/deny`, `POST /boxes/<id>/unlink`:
  `{"ok": true}`; `POST /boxes/<id>/rename`: `{"ok": true, "name"}`.
- `POST /boxes/<id>/unlink` removes the box: its row (key, last report),
  ticks and retained rows. Idempotent (AM-187): a box already gone, or an
  unknown id, is `{"ok": true}` too. The app words it "Remove this box"
  for a box that is not online (e.g. unlinked on its own page).
- `GET /library/status?box=` and `GET /media?box=`: `400` without
  `box`, `404` for an unknown one. Status = the report's `status`
  object + `as_of` (epoch seconds; `{"entries": {}, "as_of": null}`
  before the first report). Media: the report's `media` with
  `collection` renamed `name`, `free` = the report's `disk.free`,
  `floor` = 0.
- `GET /lookup`: a folder target is refused (`400`: folders are the
  box's); a request with `Sec-Fetch-Site: cross-site` is `403` (it makes
  the server fetch something). The found cover is thumbnailed to 300 px
  (Pillow) and stored under the target's entry id; the answer's `image`
  is `"cover:<sha>"` with `image_v: 1`, or `null`.
- Section logos are stored as uploaded (JPEG/PNG, 100 B-3 MB), not
  thumbnailed; only lookups' covers are.
- Storytel: `GET /storytel/status` has `sync: true` always;
  `POST /storytel/logout` answers `removed: 0` (the server downloads
  nothing); `POST /storytel/shelf` sets `downloaded` from the chosen
  box's last report (`?box=` or `"box"` in the body; that series'
  entry's `have`), else 0.
- Extra, not in the contract's list: `GET /spotify/profile?user=`, the
  box's own route and shape, so the app can check a username before it
  saves a follow-section on the server.
- Host check on every method, port ignored: `403 {"error": "host not
  allowed"}`. CSRF: `415` without `Content-Type: application/json`;
  `OPTIONS` is `501`.

**Follow-profile**
- The box's rule, with two changes: a new entry's `cache` is the server
  default (Spotify 1) instead of 0, and an entry keeps its id.
- A follow-section that is new (or follows someone else now) and empty
  when saved with `PUT /library?box=<id>`: its first fill is ticked for
  that box. (The contract's rule alone, "every box that has any entry of
  the section", would give a new section's entries to no box.)
