# vibb-server phase 5: bookmarks on the server, and replacing a box (AM-191)

**Kort for eieren (norsk):**
1. Serveren tar vare på **hver boks sine bokmerker** (eieren 2026-12-15: per boks, ikke delt). Boksen er den
   eneste som skriver dem; serveren er et speil. Ingen konflikter å løse.
2. Speilet brukes til én ting: **å erstatte en boks**. Dør SD-kortet, installerer du på nytt, kobler til og
   velger «erstatter Vibb-1» når du godkjenner. Den nye boksen arver alt den gamle hadde: avkryssinger,
   innstillinger, Wi-Fi-nett som venter, og bokmerkene.
3. Bokmerker sendes med statusrapporten boksen allerede sender, bare de filene som har endret seg. Pause,
   stopp og sporbytte gir en rapport innen 30 s; under lang lytting høyst hvert 10. minutt.
4. Ingen ny forbindelse og ingen nye oppvåkninger: det rir på rapporter som går uansett.
5. For en tilkoblet boks erstatter dette restic. Restic blir værende for bokser som står alene. Serverens
   `/data` blir det ene som må tas backup av.
6. Paringer (Spotify/Soloist, BT-høyttaler, RFID-kort) følger ikke med; de gjøres på nytt for hånd.

Builds on `docs/PLAN-server.md` (phase 1; its "link's cost" rules are binding here) and phase 4c (settings as
desired state, the `box_settings` row a replacement inherits). Everything below is a design: nothing is built.
"Unverified" marks what I read but did not run or measure.

## Owner rules this design implements (2026-12-15)

- **Per box.** A box's bookmarks are its own. Two boxes playing the same book keep two places (siblings on
  separate boxes must not move each other). Sharing between boxes is not in this phase.
- **Restic out for linked boxes.** What a linked box would lose with its card is on the server after this phase,
  except pairings that are redone by hand anyway.
- **The link's cost rules** (phase 1): nothing Wi-Fi-heavy while audio plays over A2DP; no new periodic wakeups.

## Today's code, re-checked

- Bookmarks are files in `STATE_DIR` (`/var/lib/vibb/state`): `<state_key>.json` for mpv/Sonos/NRK/Storytel
  (`vibb/bookmarks.py`: `{url, pos, id, updated, episodes: {key: {pos, url, updated, done?}}}`) and
  `spotify-bm-<sha1[:12]>.json` per Spotify context (`vibb/spotify.py`). Written about every 30 s while playing
  (player poll, `_sonos_bookmark_now` throttle 25 s), atomically (`.tmp` + `os.replace`).
- `vibb/backup.py` `_progress_files()` already names exactly the set worth keeping: every `*.json` in
  `STATE_DIR` minus `_STATE_EXCLUDE` (flow state), plus Soloist's store under `/var/lib/vibb-soloist/vibb`.
  Phase 5 uses the same function (one list; a file new to `STATE_DIR` gets one decision, not two).
- The state report (`serverlink.build_state`, `POST state`) goes on a status change after a 30 s debounce
  (`STATE_DEBOUNCE_S`) and at least every 300 s (`STATE_FLOOR_S`), only when not `BUSY`. Body cap 256 KB.
- Pairing makes a NEW `boxes` row on collect; `POST import` is once per box (`409` after, which the box already
  takes as done: `serverlink` l. ~1115 `ok=(200, 409)`).
- `store.unlink()` deletes the row, ticks, retained, `box_settings` and waiting Wi-Fi at once.

## Wire contract

### Upload: `bookmarks` in the state report

```
"bookmarks": {"files": {"<name>": {"sha": "<sha256 hex>", "data": <the file's JSON>}, ...},
              "gone": ["<name>", ...], "full": false}
```

- `<name>` is the path relative to its root: `state/<file>.json` or `soloist/<rel path>.json`. Server-side
  name check: `^(state|soloist)/[A-Za-z0-9._/-]{1,200}\.json$`, no `..`; one file ≤ 128 KB; the whole
  `bookmarks` value ≤ 192 KB (the report's other fields stay well under the 256 KB cap). Over the cap: the box
  sends the oldest-changed files first and the rest next report.
- The box sends only files whose sha differs from what the server last **acknowledged**, and `gone` for
  files that were acknowledged and no longer exist (`clear_state` removes files).
- `full: true` once after link and after a box-side reset of its ack list: the server then drops any name it
  holds for this box that the report does not list.
- Answer: the existing `{need: [...]}` gains `"bookmarks_ack": {"<name>": "<sha>", ...}` for what was stored.
  The box keeps the ack map in `STATE_DIR/server-bookmarks.json` (added to `_STATE_EXCLUDE`: bookkeeping).

### When a report carries them

- A changed bookmark file sets the debounce like a status change does (30 s), so pause/stop/track change
  reach the server within ~30 s of the change.
- While playing, bookmarks change every ~30 s; uploads of them alone are capped at one per `BM_UPLOAD_S`
  (default 600 s). A dead battery loses at most 10 minutes of a book's place on the server (the box's own
  file still has it).
- Reports already wait on `BUSY` (audio needs the radio). The payload is small (a book's file is ~0.5-5 KB),
  but the rule stays as it is: no exception.

### Restore: `GET bookmarks`

`{"files": {"<name>": <data>, ...}}` for this box. The box calls it once, right after a link that **replaced**
a box (the collect answer says `"replaced": true`). It writes each file **only when it does not exist
locally**, atomically, then sends `full: true` in its next report. A file whose JSON fails to parse is skipped
and logged by name.

### Replacing a box

- The server app's approval sheet for a waiting pairing gets a choice: "Ny boks" (default) or "Erstatter
  <name>" for each existing box.
- Replace: on collect the pairing takes over the old row's `box_id`: new `key_hash`, new `host`, name kept,
  `imported` kept as 1 (so the new box's import answers `409`, and its empty library is never merged), last
  report cleared. The old key stops working at once (`401` -> that box goes standalone if it still lives).
  Ticks, retained, `box_settings`, waiting Wi-Fi and bookmarks stay on the row, so the new box gets them through
  the paths that already exist (library, settings, Wi-Fi) plus `GET bookmarks`.
- The Soloist key is delivered again by 4c's existing path (`soloist_key_version` differs from the new box's).

## Server side

- Schema 5: `CREATE TABLE bookmarks (box_id TEXT NOT NULL, name TEXT NOT NULL, sha TEXT NOT NULL,
  data TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (box_id, name))`. `at` is the server's clock.
- `unlink()` also deletes the box's bookmarks (today's behaviour for everything else). The unlink confirm in
  the server app says so: "Bokmerkene til <name> slettes også. Skal den erstattes, godkjenn den nye boksen
  som erstatning først."
- `REPORT_KEYS` gains `bookmarks`; `_state` stores it apart from `report` (never echoed to the PWA).
- The PWA shows per box "Bokmerker: N, sist <ago>" (count and newest `at`), nothing more.
- Server backup: README gets a "Backup" section: `/data` (`vibb.db`, `secrets/`, `covers/`) is now the one
  copy of the household's places; `sqlite3 vibb.db ".backup ..."` while running, then any file backup.

## Box side

- `serverlink`: `bookmark_files()` = `backup._progress_files()` mapped to names; sha per file, cached by
  `(mtime_ns, size)` so an unchanged file is not re-hashed every report.
- `_state_due`: a bookmark sha change counts as a status change, rate-limited by `BM_UPLOAD_S` while playing.
- After a replace-link: `GET bookmarks`, write missing files, `full: true`.
- Restic on a linked box: the backup card in the box's own app says "Tilkoblet server: bokmerker og
  innstillinger ligger der" and the scheduled backup is off by default (still possible to turn on).

## Tests

- `tests/server_bookmarks.py`: store/ack/gone/full; name check; size caps; unlink drops them; `GET bookmarks`
  only for its own box; replace keeps ticks, settings, Wi-Fi, bookmarks and revokes the old key; the new box's
  import answers `409`.
- `tests/serverlink_bookmarks.py`: only changed files are sent; the ack map; `gone`; the 600 s cap while
  playing and the 30 s path on pause; nothing while `BUSY`; restore writes missing files only and never
  overwrites; a file in `_STATE_EXCLUDE` is never sent.
- `tests/backup_*`: the shared progress list is unchanged by this phase.

## Field checks

1. Link zero2, play a book 15 min, pause: the server's `at` for that book within 60 s of the pause.
2. tcpdump during 30 min of cached playback over BT: no request spacing shorter than without phase 5.
3. Replace drill: a second SD card, fresh install, link as "Erstatter zero2": same library, settings, and the
   book resumes at the same second. The old card, booted after, goes standalone (401) and says so.

## Order and rows

AM-191. The owner (2026-12-17) chose to build it now, before AM-180's owed field run. Restore-on-replace and the upload can ship together; the PWA count and
the restic default are small follow-ups in the same row.

## Open for the owner

1. ~~Unlink deletes the bookmarks at once (as everything else today). Alternative: keep an unlinked box's
   bookmarks 30 days so it can still be chosen as "Erstatter" after an unlink.~~ **Decided (owner
   2026-12-17): unlink deletes them at once**, said in the confirm.
2. The Storytel position backup (box -> Storytel, via the token from the server) could move to the server, so
   boxes never talk to Storytel for it. Not in this phase.
