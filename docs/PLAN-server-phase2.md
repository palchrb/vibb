# vibb-server phase 2: the server lists NRK/RSS

Row AM-183. Builds on `docs/PLAN-server.md` (phase 1). That document's "link's cost" rules still apply.

**Goal (owner-approved 2026-12-08):** the server finds new episodes. A linked box stops listing its NRK
and RSS sources itself. It still downloads them itself.

## What "listing" means

The box's cache sweep (`library._cache_sweeper` -> `_sync_one` -> the bare subprocess `content.py sync` /
`sync-feed`) does two things for each NRK/RSS entry that keeps offline copies (`cache != 0`):

1. **list**: ask the source what episodes exist. The answer goes into a file under `CACHE_DIR`:
   - an NRK podcast (`radio.nrk.no/podkast/<slug>[/...]`): `content._catalog(slug, "podcast")` writes
     `catalog-<slug>.json` = `{"fetched_at", "image", "episodes": [{id, title, image, url}]}`, oldest first
     (psapi catalog + playback manifests);
   - an NRK series (`radio.nrk.no/serie/<slug>`): the same with `kind="series"`, written to
     `catalog-series-<slug>.json`;
   - an RSS feed (any other http(s) link that `content.lookup_kind` calls `feed`, not on radio.nrk.no):
     `<feed key>/feed.json` = `{"image", "items": [[url, title, image]]}`, newest first. `feed key` =
     `feed-` + `sha1(url)[:12]`.
2. **download**: fetch the newest N episodes, their pictures and the show cover. This stays on the box.

`content.listing_spec(target)` gives `(kind, slug-or-url, [file names])` for a target, or `None` for
anything that is not listed: Spotify, Storytel, folders, live radio (`/direkte/`), and an NRK series opened
from one episode (`/serie/<x>/<programId>`).

## Server side (`server/lister.py`)

- **What is listed:** every entry in the shared document that at least one box has ticked and that
  `listing_spec` accepts, whatever its `cache` setting.
- **How:** with the box's own code, into `/data/cache` (`VIBB_CACHE`, set by `srvconfig`). The files are
  therefore byte-compatible with what a box would write:
  - NRK: `content._catalog(slug, kind, refresh=True)`. `refresh` ignores the cache's TTL and raises when a
    request fails instead of returning the stale cache. Without `refresh` the function behaves as before.
    When nothing changed (same `image` and `episodes`), the lister puts the old bytes back, so
    `fetched_at` stays where it was and the version does not move.
  - RSS: `content._parse_feed(content._get(url))`, then `content.write_feed_listing(key, image, items)`.
    `sync_feed` now uses the same writer.
- **Never** downloads audio or images, never runs a process (no ffmpeg), never probes connectivity.
  `tests/server_listings.py` 7 pins this.
- **Cadence:**
  - `VIBB_LIST_HOURS` (default 6) after a good check.
  - At once for an entry that is new to the lister: just added, or ticked for its first box. The lister
    wakes on the store's `gen`, i.e. on every library or ticks change.
  - **Quiet** entries are checked once a day. An entry is quiet when its listing has not changed for
    `VIBB_LIST_QUIET_DAYS` (30) days, measured from the last time the listing's content changed (vibb-launcher's rule).
- **Failure:** an error, an empty feed or catalog, or a feed that is not XML keeps the last good files and
  the last good snapshot. The next try comes after 15 min, then 30 min, 1 h, 2 h, and so on, capped at the
  entry's cadence. A good listing is never replaced with an empty one. The log names the entry id and the
  exception type only, never the address (it may carry a token).
- **On offer:** a listing is in a box's `wait` map while its last good check is younger than **twice its
  cadence** (12 h, or 48 h for a quiet entry). After that the boxes list that source themselves.
- **Forgetting:** an entry that no box has ticked any more loses its state and its listing files
  (`/data/cache/<name>`, plus the `feed-*` directory when it is empty).
- **State:** `/data/listings.json` holds, per entry id: target, file names, `checked_at`, `changed_at`,
  `tried_at`, `next_at`, `fails`. The snapshot that boxes are served is held in memory (version + file
  texts), so a box never sees a file in the middle of a check. It is rebuilt from the files at start.
- **`VIBB_LISTER=0`** turns the lister off, for tests and debugging; boxes then list themselves.
  `tests/server_harness.py` defaults to off, because the other server tests have real-looking NRK/RSS
  entries.

## Box API additions (`/api/box/v1/`)

**Versions** (`pi/vibb/listings.py`, shared by both sides):

- listing version = `sha256(name0 \0 text0 \0 name1 \0 text1 \0 ...)[:16]`, with the names sorted;
- `listings_version` = `sha256(json.dumps(listings, sort_keys=True, separators=(",", ":")))[:16]`.

| Route | What |
|---|---|
| `GET wait?v=<version>&l=<listings_version>` | As in phase 1, plus: when `l` is present (it may be empty), the answer is `{version, listings: {entry_id: version}, listings_version}`. `listings` holds this box's ticked entries whose listing is on offer. The wait also answers at once when `listings_version != l`, i.e. when a listing changed, appeared or went stale. Without `l` the answer is phase 1's exact `{version}` and listings never wake it, so phase-1 boxes are unchanged. |
| `GET listings/<entry_id>` | `{version, files: {name: text}}`. `name` is relative to `CACHE_DIR`; `text` is the file's exact content. `ETag: "<version>"`, `If-None-Match` -> 304, `Cache-Control: no-cache`. `404` for an entry this box is not ticked for, an unknown id, or an entry with no listing (never listed, not listable). An id that is not 8 hex chars is `404` before auth; otherwise auth as for every box route (`401`). |

Examples: `contracts/server/wait_answer_phase2.json`, `contracts/server/listing_answer.json` (NRK),
`contracts/server/listing_answer_feed.json` (RSS).

## Box side

- **The link** (`serverlink.Link`): `wait` sends `l=` (the last `listings_version` it got) and keeps the
  answer's map. After `sync_library`, `sync_listings()` hands the map to `listings.BoxListings.apply`:
  - It considers only entries in the box's library with `cache != 0` (the ones the sweep lists). Other
    entries are ignored.
  - It fetches an entry when the version differs from the one it applied, or when one of the files is
    missing (for example pruned by the apply path).
  - A listing whose last size was over **16 KB**, or whose size is unknown (the first fetch), is skipped
    while `library.BUSY_CHECK` says the radio is busy, and is tried again on the next wait answer (at most
    `WAIT_S` later). A small known one is fetched at once. Unlike covers, this never blocks the link
    thread.
  - Every answer is checked before anything is written:
    - the file names are exactly `listing_spec(target)[2]` for the entry's own target, so the server
      cannot name another path;
    - every file is a JSON object;
    - `version_of(files) == version`.

    A bad answer skips that entry (and is logged); it is not a link failure.
  - The files are written into `CACHE_DIR` atomically (tmp + rename). Then
    `library.wake_sync_for(targets)` runs for the entries just written.
  - Transport errors and 401s go through the link's normal backoff and revoke path.
- **The marker** `CACHE_DIR/server-listings.json`:
  `{"confirmed_at", "files": [names], "lv", "entries": {id: {"v", "n", "files"}}}`.
  - `files` = the listing files whose applied version equals the server's current one.
  - It is re-written when something changed, and otherwise at most hourly (`VIBB_LISTING_STAMP_S`), to
    spare the SD card.
  - It is removed on unlink and on revoke (401).
- **content.py honours the marker** (`content._server_listed(name)`): a file counts when it is in `files`,
  exists, and `confirmed_at` is younger than `VIBB_LISTING_FRESH_H` (24 h).
  - `_catalog` treats such a catalog as fresh, whatever its `fetched_at`, so no psapi call. This covers
    both the sweep and the menu's NRK browsing.
  - `sync_feed` reads `feed.json` instead of fetching the feed.
  - Downloads, pictures and the new-episode badge (`newest_episode_id`) work exactly as before.
  - The marker is read from a file because the sweep runs content.py as a separate process.
- **The sweep:** `library.wake_sync_for(targets)` adds the targets to a set that the next round takes up.
  A save round syncs those entries even though the library did not change; a full round syncs everything
  anyway.
- **Fallbacks:**
  - Server unreachable for 24 h: the confirmation ages out and the box lists itself.
  - The server stops offering a listing (its checks failing for 2× cadence): the next wait answer drops it,
    and the box lists that entry itself.
  - Phase-1 server (no `listings` in the answer): nothing changes.
  - **A standalone box** has no marker, so its behaviour is unchanged (`tests/serverlink_listings.py` 3).
- **Not changed:** the RSS branch of `expand_entries` (the menu opening a feed while online) still fetches
  the feed itself. That is user-initiated and outside the sweep. It may overwrite `feed.json` with its own
  copy, which is harmless: the link tracks the version it applied, not the bytes on disk.

## Also fixed here

`content.py` run as the sweep's bare subprocess (`python3 .../vibb/content.py sync ...`) died on import:
`sys.path[0]` is `vibb/`, and `vibb/token.py` shadows stdlib `token` (concurrent.futures -> logging ->
linecache -> tokenize). It is the same failure storytel.py had in the field on 2026-08-15, and it has been
there since token.py arrived (2026-07-25). The script now drops its own directory from `sys.path` before
importing anything else. `tests/serverlink_listings.py` 2 runs the real subprocess. **Field check:** look
in the box's journal for `sync exited 1 (sync ...)`. If NRK/RSS downloads have been failing since July,
this is why.

## Untested here

- Real NRK psapi and real feeds: both tests stub them; the RSS end-to-end uses a feed on 127.0.0.1.
- Docker image: the new module ships with `COPY pi/vibb` / `COPY server`.
- A real box: wlan0 cost of the extra fetches (one small GET per changed listing, at most 4 a day per
  entry), and the 16 KB busy gate during A2DP.

## Rows

| Row | What | State |
|---|---|---|
| AM-183 | Server lists NRK/RSS for every ticked entry (6 h, quiet daily, at once on add/tick, backoff); `wait` carries `listings`, `GET listings/<id>`; the box fetches them, checks them, writes them atomically, wakes the sweep; the sweep uses them while fresh (24 h), else lists itself | built 2026-12-08; real NRK/RSS and a real box untested |
