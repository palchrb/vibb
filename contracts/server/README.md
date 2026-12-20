# contracts/server/

Example JSON of the vibb server's wire shapes (`docs/PLAN-server.md`), kept once and read in place by both
sides' tests: the server's real answers and the box's real bodies must have the keys these files have.
Written by hand. A new file needs a row here and a test that reads it by name
(`tests/contract_server_files.py` fails on a file without either, and on a row without a file).

| File | What | Written by | Read by |
|---|---|---|---|
| `pair_start.json` | `POST pair/start`: the request and the answer | box `serverlink.start_pairing`; server `_pair_start` | `tests/contract_server_answers.py`, `tests/contract_server_box.py` |
| `import_request.json` | `POST import`: the box's library on first link, with `spotify_api` | box `Link.migrate` | `tests/contract_server_answers.py`, `tests/contract_server_box.py` |
| `state_report.json` | `POST state`: the box's report, incl. `retained`, `wifi` (names only, AM-188), `settings` (4c), `newest` ("Nytt": per entry the newest item the box has, `{id, title, unsure?}`, never an address), `soloist_key` (how it took the server's key; never the key) and `bookmarks` (phase 5: changed files, `gone`, `full`; stored apart, never in the kept report) | box `Link.build_state` + `daemon._server_report` | `tests/contract_server_answers.py`, `tests/contract_server_box.py`, `tests/server_bookmarks.py`, `tests/serverlink_bookmarks.py` |
| `library_answer.json` | `GET library`: one box's library, incl. `retain` | server `_library` (`store.box_doc`) | `tests/contract_server_answers.py`, `tests/contract_server_box.py` |
| `boxes_answer.json` | `GET /boxes` (phone app), incl. `remote` (phase 4a) and `bookmarks` `{count, at}` (phase 5, null: none) | server `store.boxes`, `store.pending` | `tests/contract_server_answers.py`, `tests/pwa_attention.py` |
| `ticks_answer.json` | `GET /ticks` (phone app) | server `store.all_ticks` | `tests/contract_server_answers.py` |
| `wait_answer_phase2.json` | `GET wait?v=&l=`: the version plus this box's listings map (phase 2) | server `_wait` | `tests/server_listings.py` |
| `listing_answer.json` | `GET listings/<id>` for an NRK entry: `{version, files}` (phase 2) | server `_listing` (`lister`) | `tests/server_listings.py` |
| `listing_answer_feed.json` | `GET listings/<id>` for an RSS entry (phase 2) | server `_listing` (`lister`) | `tests/server_listings.py` |
| `storytel_token_answers.json` | `POST storytel/token`: every answer by status (phase 3) | server `_storytel_token` | `tests/server_storytel_token.py`, `tests/storytel_server_token.py` |
| `wait_answer_wifi.json` | `GET wait?v=&l=&w=`: with `wifi` and `wifi_version` (AM-188) | server `_wait` | `tests/server_wifi.py`, `tests/serverlink_wifi.py` |
| `wifi_item_answer.json` | `GET wifi/<id>`: one waiting network with its (fake) password (AM-188) | server `_wifi_get` (`store.wifi_item`) | `tests/server_wifi.py`, `tests/serverlink_wifi.py` |
| `wifi_done.json` | `POST wifi/<id>`: the box's `{ok}` and the answer (AM-188) | box `Link.sync_wifi`; server `_wifi_done` | `tests/server_wifi.py`, `tests/serverlink_wifi.py` |
| `wifi_add.json` | `POST /wifi` (phone app): the request and the write-only answer (AM-188) | PWA `#srv-wifi-form`; server `_wifi_add` | `tests/server_wifi.py`, `tests/pwa_server_wifi.py` |
| `wifi_answer.json` | `GET /wifi?box=` (phone app): known names, waiting networks (AM-188) | server `_wifi_view` | `tests/server_wifi.py`, `tests/pwa_server_wifi.py` |
| `wait_answer_phase4.json` | `GET wait?v=&l=&c=1`: with `cmds` (taps from the phone app) and `watch` (the lease, seconds) (phase 4a) | server `_wait` (`remote.take`) | `tests/server_remote.py`, `tests/serverlink_remote.py` |
| `live_request.json` | `POST live`: the box's results and status, and the `{watch}` answer (phase 4a) | box `vibb.remote` (push loop); server `_live` | `tests/server_remote.py`, `tests/serverlink_remote.py` |
| `do_answers.json` | `POST /boxes/<id>/do` (phone app): `{op, args}` and every answer by status (phase 4a) | server `_do` (`remote.submit`); PWA `bapi` | `tests/server_remote.py`, `tests/pwa_server_player.py` |
| `remote_views.json` | `GET /boxes/<id>/live` (the player card's poll, holds the lease) and `GET /boxes/<id>/timing` (phase 4a) | server `_live_view`, `remote.timing`; PWA `pollStatus` (via `bapi`) | `tests/server_remote.py`, `tests/pwa_server_player.py` |
| `wait_answer_settings.json` | `GET wait?v=&l=&w=&s=&k=`: with `settings_rev` and `soloist_key_version` (4c, the Soloist key) | server `_wait` | `tests/server_settings.py`, `tests/serverlink_settings.py` |
| `settings_answer.json` | `GET settings`: this box's settings as the server wants them, `{rev, values}` (4c) | server `_settings_get` (`store.box_settings`) | `tests/server_settings.py`, `tests/serverlink_settings.py` |
| `box_settings.json` | `PUT /boxes/<id>/settings` (phone app): the request and the answer, also `GET`'s (4c) | PWA settings rows; server `store.settings_view` | `tests/server_settings.py`, `tests/pwa_server_settings.py` |
| `soloist_key_item.json` | `GET soloist/key`: the Soloist key (fake) and its version; `api_key` null = removed | server `_soloist_key_get` (`soloistkey.item`) | `tests/server_soloist_key.py`, `tests/serverlink_soloist_key.py` |
| `soloist_key.json` | `POST /soloist/key` (phone app): the key in, and the write-only answer, also `GET`'s | PWA `#srv-soloist-form`; server `_soloist_key_view` | `tests/server_soloist_key.py`, `tests/pwa_server_settings.py` |
| `state_answer_bookmarks.json` | `POST state` answered for a report with `bookmarks`: `{need, bookmarks_ack}`, the files stored by name and sha (phase 5) | server `_state` (`store.save_report`) | `tests/server_bookmarks.py`, `tests/serverlink_bookmarks.py` |
| `bookmarks_answer.json` | `GET bookmarks`: this box's own bookmark files, `{files: {name: data}}`, read once after a link that replaced a box (phase 5) | server `_bookmarks_get` (`store.box_bookmarks`) | `tests/server_bookmarks.py`, `tests/serverlink_bookmarks.py` |
| `link_replace.json` | `POST /link` (phone app) with `replaces` ("Erstatter <name>"), and the box's `GET pair/<id>` answer then: `{box_id, key, replaced: true}` (phase 5; fake key) | PWA `openApproval`; server `store.pair_approve`, `store.pair_collect` | `tests/server_bookmarks.py`, `tests/serverlink_bookmarks.py` |
| `news_answer.json` | `GET /news?tz=` (phone app, "Nytt"): `problems` (parked, a box away > 24 h, Storytel refused; a chip per box) and `rows` (one per new episode/book/playlist, several of one entry on one day coalesced; per box `have`/`wait`/`walked`/`unknown`; `streamed` without chips) | server `_news` (`news.build`) | `tests/server_news.py`, `tests/pwa_news.py` |
