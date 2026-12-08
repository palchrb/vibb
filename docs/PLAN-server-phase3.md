# vibb-server phase 3: the Storytel password leaves the boxes (AM-184)

Builds on `docs/PLAN-server.md` (phase 1). Owner decision: a linked box holds no Storytel password. The
owner logs in on the server (the server app's Storytel panel, phase 1's `/storytel/*` routes); a box asks the
server for a short-lived jwt when it needs one. No password goes over the wire.

When a box needs a jwt: every book is cached whole, so **playing a downloaded book needs none**. It needs one
(a) to mint download links (`storytel.sync` -> `asset_url`), (b) to play a book on a Sonos (the daemon mints a
signed CDN url right before the SOAP play) and (c) to sync bookmarks (`outbox_flush`, queued and retried).

## Box API: `POST /api/box/v1/storytel/token`

Auth: the box's bearer (`<box_id>.<key>`), like every box route (`401 {"error": "unlinked"}` without).
Body: `{}`, or `{"stale": "<sha256(jwt) hex[:16]>"}` after Storytel answered 401 to that jwt. Every answer has
`Cache-Control: no-store`. Fixtures: `contracts/server/storytel_token_answers.json` (modelled on vibb-launcher's
`contracts/music/storytel_token_answers.json`, without its `session`/`key` rows).

| HTTP | Body | When |
|---|---|---|
| 200 | `{"status": "ok", "jwt", "expires_in_s"}` | the server's own jwt (seconds it has left) |
| 404 | `{"status": "off"}` | no Storytel login on the server |
| 409 | `{"status": "refused", "retry_after_s"}` | the server's login was refused: its refused-login cooldown (1 h); 300 s for an odd failure |
| 429 | `{"status": "busy", "retry_after_s"}` | over 20 asks in a rolling hour from this box |
| 502 | `{"status": "unreachable"}` | Storytel did not answer the server |

Server rules (`server/storytel_token.py`):
- The server hands out the jwt of ITS login, shared with its own `/storytel/*` routes through its session file.
  It logs in again only when that jwt has < 10 min left, or when `stale` is the fingerprint of the jwt it holds
  (so N boxes on one dead jwt cost one login; any other fingerprint changes nothing). One login at a time.
- Every ask counts toward the box's 20 an hour (in memory; a restart forgets it).
- One log line per ask: `storytel token -> box <id>: ok|busy|refused|unreachable`. Never the jwt.
- The server process never takes the box's linked branch: `srvconfig` sets `VIBB_SERVER_FILE=""`.
- The server app's `GET /storytel/status` gains `"refused": bool` (configured and the server's login
  cooldown active), so the app can say the server's Storytel login was refused.

## Box side (`pi/vibb/storytel.py`, still stdlib and self-contained)

- **Linked** = the link file (`VIBB_SERVER_FILE`, default `/etc/vibb/server.json`, the one serverlink writes)
  has `url`, `box_id`, `key`; read by storytel itself, so the bare sync subprocess knows too.
- **The session file is read back** (`STATE_DIR/storytel-session.json`, 0600): `{jwt, at, exp, src}` with a
  wall-clock `exp`; a pre-AM-184 file (`jwt`, `at`) counts as `at + 3600`. A jwt within 60 s of `exp` is not used.
  The daemon and the sync subprocesses share one jwt instead of each logging in or asking. A new password
  (`save_credentials`) removes the file; a 401 removes the dead jwt from it.
- `_bearer()`: the held jwt, else — linked — `POST storytel/token`, else `login()`. **A linked box never logs in
  itself.** A 401 from Storytel asks once more with `stale` and retries the call once.
- Answers: `ok` -> the jwt into the session file (`exp` = now + `min(expires_in_s, 3600)`); `off`/`refused`/`busy`
  -> `ServerRefused` (a `RuntimeError`) with reason `server-off|server-refused|server-busy`, and no new ask from
  any process before `retry_after_s` (60 s for `off` without one); `401` -> `server-unlinked` (serverlink
  revokes the link itself); 502, a 5xx, garbage, nothing listening -> `ServerUnreachable` (an `OSError`),
  reason `server-unreachable`, no wait. The last answer is in `STATE_DIR/storytel-server.json`
  (`{state, at, until}`, not backed up).
- **Local credentials**: after the server's first `ok` the box deletes `/etc/vibb/storytel.json` (one log line,
  never the content). Before that first `ok` they are kept but not used while linked, so a box linked to a server
  without a Storytel login keeps its password for a later unlink.
- `configured()` = linked or a local login.

### Proactive asks (no timers otherwise)

- **Sweep**: the first Storytel entry of a pass (after its busy wait) runs `ensure_token()` once — a jwt with
  15 min to go. No jwt: every Storytel entry of this pass is skipped (one log line, the reason) and the downloads
  wait for the next pass. Only on a linked box (a standalone box shares its login through the session file).
- **Sonos**: `sonos_start_target` with a Storytel target runs `ensure_token(min_left_s=120, timeout=4)` before
  anything is stamped, so the mint inside `_sonos_body` (timeout 6) is one hop to Storytel. A held jwt with time to
  go means no ask at all; a still-valid held jwt is used when the server is unreachable.
- `outbox_flush` asks once for the whole queue and keeps it when there is no jwt.

### When there is no jwt for a Sonos (the fallback)

The start is **refused before anything changes**: the speaker keeps what it had, the box keeps its card. The
answer is `{"error": "storytel-<reason>", "reason", "local_ok"}`, `local_ok` = the book (the row the start would
play) is downloaded. `/status` carries `storytel_refused: {reason, target, local_ok, at}` for 20 s (cleared by
the next Sonos start and by the way home). The same happens when a mint fails later (next/prev, the poller's
advance to the next book).

The screen (now playing) shows a red notice: **"Trenger server" / "Storytel på Sonos"** (`st_needs_server`,
`st_on_sonos`; "Det gikk ikke" when the reason is not the server's), chips **A: spill her** (only when
`local_ok`) and **B: ok**. A is the way home with that book: `POST /output {"device": <the box's output>,
"target": <book>}` — the renderer goes back to the box and the book resumes from its bookmark there. B dismisses.

Why an offer and not an automatic fallback: the child asked for the book in the living room; sound suddenly coming
out of the box would be the surprise, and switching the renderer is otherwise always a deliberate act (the bt
popup's "spill her" is the same shape). Refusing before stamping keeps a half-started session from writing the
previous track's position into the book's bookmark.

### Box routes

- `POST /storytel/credentials`, `POST /storytel/logout`: `409 {"error": "managed-by-server", "pwa"}` while linked.
- `GET /storytel/status`: linked adds `"managed": "server"` and `"server": {"state", "at"}` (the last token
  answer: `ok|off|refused|busy|unreachable|unlinked`, `null` before the first ask) — the reason code the local
  PWA can show. Never the jwt.
- `POST /output` takes an optional `"target"`: on the way home from a Sonos, resume that instead.
- The state report's `storytel`: `"server"` when linked (token from the server), else `ok|none|refused`.

## Not tested here

- Real Storytel: whether a jwt from one login works from several boxes at once, and how long it really lives
  (login.action gives no expiry; 3600 s is the old guess, the server renews at < 10 min left).
- A real box against a real server behind the proxy; the notice on the LCD (rendered in the container with its
  stand-in font only).
- The 4 s token budget is a socket timeout per operation, not a wall clock: DNS and a slow connect can stretch it.

## Rows

| Row | What | State |
|---|---|---|
| AM-184 | Storytel token from the server: route + rate limit, box `_bearer` via the server, shared session file, proactive asks (sweep, Sonos), Sonos notice with "spill her", local creds removed, 409s | built 2026-12-08; real Storytel untested |
