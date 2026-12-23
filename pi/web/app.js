/* Vibb parent PWA — a thin client of the vibbd API (same origin). */
"use strict";

const $ = (sel) => document.querySelector(sel);

/* AM-181: these files are also the phone app of the vibb server, which
   serves them with <meta name="vibb-mode" content="server"> in <head>.
   There the app looks after several boxes and their shared library; it
   never asks a box-only route (Wi-Fi, Bluetooth, settings) and sends no
   token. The player card is relayed through the server (phase 4b,
   bapi() below). Without the meta — the box's own page — SERVER is
   false and nothing below behaves any differently than before. */
function pageMode() {
  try {
    const m = document.querySelector('meta[name="vibb-mode"]');
    return m && typeof m.getAttribute === "function"
      && m.getAttribute("content") === "server" ? "server" : "box";
  } catch (e) { return "box"; }
}
const SERVER = pageMode() === "server";
if (SERVER) document.body.classList.add("server-mode");
let BOXES = [], PENDING = [];   // the server's: GET /boxes
let BOX = null;                 // the chosen box (remembered on this phone)
let TICKS = null;               // {box id: [entry ids]}; null = not known
let MANAGED = null;   // the box's page of a linked box: GET /library's `managed`
let LINK_OFFER = null;          // {pair_id, s} from the box's QR code (server)
let NEWS = null;                // the server's GET /news ("Nytt"), see openNews
let NEWS_AT = 0, NEWS_HEAD = null, NEWS_DOTS = new Set();

/* The box token. Privileged endpoints (settings, Wi-Fi, Bluetooth,
   shutdown) need it; playback and reads never do, so an unlinked phone
   still controls the music. Provisioned by scanning the QR on the box
   screen — see SECURITY.md. Stored per ORIGIN, so a box reached by a new
   IP (or via the setup hotspot) needs one more scan. */
const TOKEN_KEY = "vibb.token";

/* localStorage can be absent or throw (Safari private browsing, storage
   disabled). Degrade to a session-only token rather than breaking the
   whole app on load — playback must never depend on storage. */
function storeGet(k) {
  try { return localStorage.getItem(k) || ""; } catch (e) { return ""; }
}
function storeSet(k, v) {
  try {
    if (v) localStorage.setItem(k, v); else localStorage.removeItem(k);
  } catch (e) { /* session-only for this tab */ }
}

let TOKEN = storeGet(TOKEN_KEY);

/* Words. i18n.js (loaded before this file) holds the Norwegian for every
   English text here; T returns it in the phone's language and fills the
   {holes}. English is the key AND the fallback, so a page that came
   without i18n.js (an old cached index.html, a test shim) still works —
   in English. N only marks a text that is translated later, where it is
   shown. Names of music, books, speakers and networks are never passed
   through T. tests/pwa_i18n.py reads the keys out of this file, so the
   first argument is always ONE plain "double-quoted" literal. */
const I18N = typeof VIBB_I18N !== "undefined" ? VIBB_I18N : null;
function T(text, holes) {
  if (I18N) return I18N.T(text, holes);
  return holes ? text.replace(/\{(\w+)\}/g,
    (m, k) => (k in holes ? String(holes[k]) : m)) : text;
}
const N = (text) => text;

function normToken(raw) {
  return String(raw || "").toUpperCase().replace(/[^0-9A-Z]/g, "")
    .replace(/[IL]/g, "1").replace(/O/g, "0").replace(/U/g, "V");
}

function setToken(raw) {
  TOKEN = normToken(raw);
  storeSet(TOKEN_KEY, TOKEN);
  renderLinkState();
}

function renderLinkState() {
  const el = $("#link-state");
  if (el) {
    el.textContent = TOKEN ? T("✓ Linked to the box")
                           : T("Not linked — playback only");
  }
  const input = $("#set-token");
  if (input && !input.matches(":focus")) input.value = TOKEN;
}

/* A persistent banner, not a toast: "you must go to the box" is not a
   message to blink for two seconds. */
function linkBanner(show) {
  let el = $("#link-banner");
  if (!show) { if (el) el.remove(); return; }
  if (el) return;
  el = document.createElement("div");
  el.id = "link-banner";
  el.className = "banner";
  el.textContent = T("This phone isn't linked to the box — on the box: Settings → Link phone");
  document.body.prepend(el);
}

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json" };
  // Sent on every request: SAFE endpoints ignore it, and one branch
  // beats keeping a copy of the box's endpoint classification here
  // (which would drift the first time the box adds a route).
  if (TOKEN && !SERVER) headers["X-Vibb-Token"] = TOKEN;
  const r = await fetch(path, {
    ...opts,
    headers: { ...headers, ...(opts.headers || {}) },
    body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
  });
  if (!r.ok) {
    let msg = r.statusText, code = "", j = null;
    try {
      j = await r.json();
      msg = j.error || msg;
      code = j.code || "";
    } catch (e) { /* not json */ }
    if (r.status === 409 && j && j.error === "managed-by-server") {
      // a box linked to the server since this page loaded: its library
      // is the server's now — say so where the library is, and stop
      // offering what the box refuses
      showManaged({ by: "server", pwa: j.pwa });
      closeSheets();
      loadLibrary().catch(() => {});
      const err = new Error(T("The library is managed by the server"));
      err.code = "managed-by-server";
      throw err;
    }
    if (r.status === 401 && !SERVER) {
      // A rotated/stale token is worse than none: drop it so the UI says
      // "link" rather than silently failing every privileged action.
      if (code === "token_invalid") setToken("");
      linkBanner(true);
      const err = new Error(T("This phone isn't linked to the box"));
      err.code = code || "token_required";
      throw err;
    }
    throw new Error(msg);
  }
  linkBanner(false);
  return r.json();
}

/* Phase 4b: the player card, on the box's page and in the server app.
   On the box's page bapi() IS api(). In the server app a player route
   becomes one op for the chosen box (POST /boxes/<id>/do), answered with
   the box's own code and body; GET /status and GET /volume are one
   GET /boxes/<id>/live per poll (that poll holds the lease that makes
   the box push its status). Nothing else is relayed: a path missing here
   throws, there is no generic forwarding to fall back on. */
const RELAY_OPS = {
  "POST /play": "player.play", "POST /playpause": "player.playpause",
  "POST /next": "player.next", "POST /prev": "player.prev",
  "POST /pause": "player.pause", "POST /resume": "player.resume",
  "POST /stop": "player.stop", "POST /shuffle": "player.shuffle",
  "POST /volume": "player.volume", "POST /seek": "player.seek",
  "POST /output": "player.output", "GET /sonos?fresh=1": "sonos.list",
};
let LIVE = null;                   // GET /boxes/<id>/live for BOX
const LIVE_MEMO = { box: null, at: 0, p: null };

function liveFor(box) {   // one GET per poll: /status and /volume share it
  const now = Date.now();
  if (LIVE_MEMO.p && LIVE_MEMO.box === box.id && now - LIVE_MEMO.at < 500) {
    return LIVE_MEMO.p;
  }
  const p = api("/boxes/" + encodeURIComponent(box.id) + "/live").then((l) => {
    if (BOX && BOX.id === box.id) { LIVE = l; renderRemote(); }
    return l;
  });
  Object.assign(LIVE_MEMO, { box: box.id, at: now, p });
  p.catch(() => { if (LIVE_MEMO.p === p) LIVE_MEMO.p = null; });
  return p;
}

function msNow() {
  return typeof performance !== "undefined" ? performance.now() : Date.now();
}

async function bapi(path, opts = {}) {
  if (!SERVER) return api(path, opts);
  const box = BOX;
  if (!box) throw new Error(T("No box is linked yet"));
  const method = opts.method || "GET";
  if (method === "GET" && (path === "/status" || path === "/volume")) {
    const l = await liveFor(box);
    let st = l.status || {};
    // the box pushes on a change and every 15 s, so the status can be
    // seconds old: a playing position moves on by its age, or the bar
    // jumped back at every 2 s poll (field 2026-12-08)
    if (path === "/status" && st.playing && typeof st.position === "number"
        && typeof l.age_s === "number" && l.age_s > 0) {
      st = Object.assign({}, st, { position: st.position + l.age_s });
    }
    return path === "/status" ? st : { volume: st.volume == null ? null : st.volume };
  }
  const op = RELAY_OPS[method + " " + path];
  if (!op) throw new Error(T("Not available via the server"));
  const t0 = msNow();
  let r;
  try {
    r = await api("/boxes/" + encodeURIComponent(box.id) + "/do",
                  { method: "POST", body: { op, args: opts.body || {} } });
  } catch (e) {
    const name = box.name;
    if (e.message === "offline") throw new Error(T("{box} is not online", { box: name }));
    if (e.message === "no-remote") {
      throw new Error(T("{box} must be updated for remote control", { box: name }));
    }
    if (e.message === "no-answer") throw new Error(T("{box} did not answer", { box: name }));
    throw e;
  }
  showRelayTime(msNow() - t0);
  if (r.status && BOX && BOX.id === box.id) {
    // the box's status right after the tap: the card shows it at once
    LIVE = Object.assign({}, LIVE || {}, { status: r.status, online: true, remote: true });
    LIVE_MEMO.p = null;
    renderStatus(r.status);
    renderRemote();
  }
  if (r.code >= 400) {
    throw new Error((r.body && r.body.error) || T("The box said no ({code})", { code: r.code }));
  }
  return r.body;
}

/* the phone-measured answer time of a relayed tap (the field phase's
   number: docs/PLAN-server-phase4.md, "Field measurements") */
function showRelayTime(ms) {
  const el = $("#np-timing");
  if (!el) return;
  let s = (ms / 1000).toFixed(2);
  if (I18N && I18N.lang() === "no") s = s.replace(".", ",");
  el.textContent = T("answer {s} s", { s });
  el.hidden = false;
}

function toast(msg, ms = 2500) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(t._timer);
  t._timer = setTimeout(() => { t.hidden = true; }, ms);
}

/* --- language --------------------------------------------------------------
   Two buttons at the top of Settings. The choice is this PHONE's (it is
   in localStorage, like the token) — the box's own screen has its own
   setting. Static texts are re-translated in place by i18n.js; whatever
   this file has drawn is drawn again, so nothing needs a reload. */
function renderLang() {
  document.querySelectorAll("button[data-lang]").forEach((b) =>
    b.classList.toggle("on", !!I18N && b.dataset.lang === I18N.lang()));
}

function redrawTexts() {
  const quiet = () => {};
  if (SERVER) {
    renderBoxes();
    renderWifi();
    if (LIVE) { renderStatus(LIVE.status || {}); renderRemote(); }
    renderSrvSettings();
    renderSoloistKey();
  } else {
    renderLinkState();
    if ($("#link-banner")) { linkBanner(false); linkBanner(true); }
    pollStatus();
    if (queueTarget) loadQueue(queueTarget);
    loadSystem().catch(quiet);
    loadSoloistUpdate();
    loadBt();
  }
  loadStorytelStatus();
  if ($("#storytel-shelf") && $("#storytel-shelf").firstChild) renderStorytelShelf();
  loadLibrary().catch(quiet);
  loadMedia();
}

document.querySelectorAll("button[data-lang]").forEach((b) => {
  b.addEventListener("click", () => {
    if (!I18N) return;
    storeSet(I18N.LANG_KEY, I18N.setLang(b.dataset.lang));
    renderLang();
    redrawTexts();
  });
});
renderLang();

/* --- tabs ---------------------------------------------------------------- */

document.querySelectorAll("nav button").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("nav button").forEach((b) =>
      b.classList.toggle("active", b === btn));
    ["player", "library", "settings"].forEach((t) => {
      $(`#tab-${t}`).hidden = t !== btn.dataset.tab;
    });
    if (btn.dataset.tab === "library") { loadLibrary(); loadStorytelStatus(); }
    if (btn.dataset.tab === "player" && SERVER) pollStatus();   // holds the lease
    if (btn.dataset.tab === "settings" && SERVER) {
      loadBoxes().then(() => { loadWifi(); loadSettings(); loadSoloistKey(); });
      loadStorytelStatus();
    } else if (btn.dataset.tab === "settings") {
      loadSettings(); loadSystem(); loadBt(); loadStorytelStatus();
      loadSoloistUpdate(); loadServerLink();
    }
  });
});

/* --- player -------------------------------------------------------------- */

function fmtTime(s) {
  if (s == null) return "–";
  s = Math.floor(s);
  const m = Math.floor(s / 60) % 60, h = Math.floor(s / 3600);
  const mm = h ? String(m).padStart(2, "0") : m;
  return (h ? `${h}:` : "") + `${mm}:${String(s % 60).padStart(2, "0")}`;
}

let volTouched = 0;

// Last polled playback state; a local 500ms ticker interpolates the
// progress display between the 2s polls so seconds count up smoothly.
let np = { position: null, duration: null, playing: false, at: 0 };

function renderProgress() {
  let pos = np.position;
  if (pos != null && np.playing) pos += (Date.now() - np.at) / 1000;
  if (pos != null && np.duration != null) pos = Math.min(pos, np.duration);
  const frac = pos && np.duration ? Math.min(1, pos / np.duration) : 0;
  $("#np-bar").style.width = `${frac * 100}%`;
  $("#np-pos").textContent = fmtTime(pos);
  $("#np-dur").textContent =
    np.position != null && np.duration == null ? T("live") : fmtTime(np.duration);
}

let queueTarget;   // undefined = never loaded; null = no queue
let queueRetried = null;   // target already re-fetched once while pending
let currentTarget = null;  // what /status says is (or would be) playing

async function loadQueue(target) {
  queueTarget = target;
  const card = $("#queue-card");
  const wrap = $("#queue");
  wrap.textContent = "";
  if (!target) {
    card.hidden = true;
    return;
  }
  // Spotify contexts list their songs too (fork v0.1.1 metadata cache,
  // via /expand tracks=1) — same rows, same tap-to-play as podcasts.
  const spot = target.includes("spotify");
  try {
    // Prefer the library entry: /expand?id applies its play order,
    // which is the order the box actually queues in.
    let url = `/expand?target=${encodeURIComponent(target)}`;
    try {
      const lib = await api("/library");
      for (const s of lib.sections) for (const e of s.entries) {
        if (e.target === target) url = `/expand?id=${encodeURIComponent(e.id)}`;
      }
    } catch (e) { /* no library — fall back to target expand */ }
    if (spot) url += "&tracks=1";
    const r = await api(url);
    const eps = r.episodes || [];
    for (const ep of eps) {
      const row = document.createElement("div");
      row.className = "entry queue-ep";
      row.dataset.episode = ep.id || "";
      const info = document.createElement("div");
      info.className = "entry-info";
      const name = document.createElement("strong");
      name.textContent = ep.title || ep.id || "?";
      const sub = document.createElement("small");
      sub.textContent = ep.cached ? T("✓ offline") : "";
      info.append(name, sub);
      row.appendChild(info);
      row.addEventListener("click", async () => {
        try {
          await bapi("/play", { method: "POST",
            body: { target, episode: ep.id } });
          toast(T("Starting {name} …", { name: ep.title || T("episode") }));
        } catch (e) { toast(e.message); }
      });
      wrap.appendChild(row);
    }
    card.hidden = eps.length === 0;
    // The daemon's bounded settle can time out on a cold context and
    // hand back a partial/empty listing with pending=true. One delayed
    // re-fetch completes it; without this an empty first load pinned an
    // empty queue card until the target changed. Once per target, so a
    // context that never settles cannot loop.
    if (r.pending && queueRetried !== target) {
      queueRetried = target;
      setTimeout(() => (queueTarget === target ? loadQueue(target) : null),
                 4000);
    } else if (!r.pending) {
      queueRetried = null;
    }
  } catch (e) {
    card.hidden = true;
  }
}

function markQueuePlaying(episodeId) {
  for (const row of document.querySelectorAll(".queue-ep")) {
    row.classList.toggle("playing",
      !!episodeId && row.dataset.episode === episodeId);
  }
}

/* The picture for the card: an http(s) one as it is; on the box's page
   the box's own file; in the server app (where a box file means
   nothing) the server's cover of the library entry that plays. */
function statusArt(st) {
  if (!SERVER) {
    if (!st.artwork) return null;
    return st.artwork.startsWith("http")
      ? st.artwork : `/artwork?path=${encodeURIComponent(st.artwork)}`;
  }
  if (st.artwork && /^https?:\/\//i.test(st.artwork)) return st.artwork;
  const e = st.entry_id ? libEntry(LIB, st.entry_id) : null;
  return e ? artSrc(e.image, e.image_v) : null;
}

let currentEntry = null;   // the library id of what plays (server app)

function renderStatus(st) {
    $("#np-title").textContent = st.title || T("Nothing playing");
    const artists = (st.spotify && st.spotify.playing
      ? (st.spotify.artists || []).join(", ") : "");
    const offline = st.spotify_offline && st.source === "spotify";
    renderSoloistEngine(st.spotify_engine);
    renderSpotifyState(st.spotify_state);
    renderBitrateEngine(st.spotify_engine);
    $("#np-sub").textContent = offline
      ? T("No internet — Spotify reconnects when it's back")
      : artists || (st.source ? T("source: {source}", { source: st.source }) : "");
    const art = $("#np-art");
    const src = statusArt(st);
    if (src) {
      if (art.dataset.src !== src) {
        // decode off-screen and swap only when ready — no blank flash
        art.dataset.src = src;
        const pre = new Image();
        pre.onload = () => {
          if (art.dataset.src === src) { art.src = src; art.hidden = false; }
        };
        pre.src = src;
      } else {
        art.hidden = false;
      }
    } else if (!st.title || SERVER) {
      // drop the art only when there is genuinely nothing on; a null
      // artwork WITH a title is a transition blip — keep the last image
      // (in the server app no picture is the answer, not a blip)
      art.hidden = true;
      art.dataset.src = "";
    }
    np = { position: st.position, duration: st.duration,
           playing: !!st.playing, at: Date.now() };
    renderProgress();
    $("#btn-play").textContent = st.playing ? "⏸" : "▶";
    currentTarget = st.target || null;
    currentEntry = st.entry_id || null;
    // no queue card in the server app (4b): it would ask the box's /expand
    if (!SERVER && st.target !== queueTarget) loadQueue(st.target);
    markQueuePlaying(st.episode_id ||
      (st.spotify && st.spotify.track_uri));
    $("#btn-shuffle").classList.toggle("on", !!st.shuffle);
    $("#btn-shuffle").dataset.on = st.shuffle ? "1" : "";
    const out = document.querySelector(`input[name=output][value=${st.output}]`);
    if (out) out.checked = true;
}

async function pollStatus() {
  try {
    renderStatus(await bapi("/status"));
  } catch (e) { /* box offline — keep last view */ }
  try {
    if (Date.now() - volTouched > 3000) {
      const v = await bapi("/volume");
      if (v.volume != null) {
        $("#volume").value = v.volume;
        $("#vol-label").textContent = `${v.volume}%`;
      }
    }
  } catch (e) { /* ignore */ }
}

/* The server app: the card as the box can be reached. Offline, or a box
   that does not speak phase 4 yet: greyed, its last status kept, the
   controls off, one line why. */
function renderRemote() {
  if (!SERVER) return;
  const l = LIVE;
  const off = !BOX || !l || !l.online || !l.remote;
  const card = $("#np-card");
  if (card && card.classList) card.classList.toggle("offline", off);
  document.querySelectorAll(".nowplaying button, .nowplaying input").forEach((el) => {
    el.disabled = off;
  });
  const line = $("#np-remote");
  if (!line) return;
  line.hidden = !off || !BOX || !l;
  if (line.hidden) return;
  line.textContent = l.online && !l.remote
    ? T("{box} must be updated for remote control", { box: BOX.name })
    : T("Not online · {seen}", { seen: seenWords({ online: false, last_seen: l.last_seen }) });
}

$("#btn-play").addEventListener("click", () => bapi("/playpause", { method: "POST", body: {} }).then(pollStatus).catch((e) => toast(e.message)));
$("#btn-next").addEventListener("click", () => bapi("/next", { method: "POST", body: {} }).catch((e) => toast(e.message)));
$("#btn-prev").addEventListener("click", () => bapi("/prev", { method: "POST", body: {} }).catch((e) => toast(e.message)));
$("#btn-fresh").addEventListener("click", async () => {
  // from afar only a library entry restarts (the box plays no raw link
  // the server names): its id, as the server read it off the status
  if (SERVER ? !currentEntry : !currentTarget) { toast(T("Nothing to restart")); return; }
  if (!confirm(
    T("Play from the beginning? The saved position is cleared."))) return;
  try {
    await bapi("/play", { method: "POST",
      body: SERVER ? { id: currentEntry, fresh: true }
                   : { target: currentTarget, fresh: true } });
    toast(T("Starting from the beginning …"));
  } catch (e) { toast(e.message); }
});

$("#btn-stop").addEventListener("click", () => bapi("/stop", { method: "POST", body: {} }).then(pollStatus).catch((e) => toast(e.message)));
$("#btn-shuffle").addEventListener("click", async () => {
  const enable = !$("#btn-shuffle").dataset.on;
  try {
    const r = await bapi("/shuffle", { method: "POST", body: { enabled: enable } });
    if (r.routed == null) {
      toast(T("Nothing to shuffle"));
    } else {
      toast(enable ? T("Shuffle on") : T("Shuffle off"));
    }
    pollStatus();
  } catch (e) { toast(e.message); }
});

$("#volume").addEventListener("input", () => {
  volTouched = Date.now();
  const v = Number($("#volume").value);
  $("#vol-label").textContent = `${v}%`;
  clearTimeout(window._volTimer);
  window._volTimer = setTimeout(() => {
    bapi("/volume", { method: "POST", body: { volume: v } })
      .then((r) => { if (r.volume != null && r.volume !== v) {
        $("#volume").value = r.volume;           // clamped by the cap
        $("#vol-label").textContent = `${r.volume}%`;
        toast(T("Volume cap: {n}%", { n: r.volume }));
      } })
      .catch((e) => toast(e.message));
  }, 250);
});

document.querySelectorAll("input[name=output]").forEach((r) => {
  r.addEventListener("change", async () => {
    try {
      const res = await bapi("/output", { method: "POST", body: { device: r.value } });
      toast(res.warning || (res.spotify_restarted
        ? T("Switching output (Spotify restarts …)") : T("Audio output switched")),
        res.warning ? 9000 : 2500);
    } catch (e) { toast(e.message); }
  });
});

/* A tap on the progress bar seeks there (the box's POST /seek; from
   afar player.seek). Only where the length is known: a live stream has
   nowhere to seek to. */
function seekTo(frac) {
  if (!np.duration) return null;
  const position = Math.round(Math.min(1, Math.max(0, frac)) * np.duration);
  return bapi("/seek", { method: "POST", body: { position } }).then(() => {
    np = Object.assign({}, np, { position, at: Date.now() });
    renderProgress();
  }).catch((e) => toast(e.message));
}
$(".progress").addEventListener("click", (ev) => {
  const r = ev.currentTarget.getBoundingClientRect();
  if (r.width > 0 && Number.isFinite(ev.clientX)) seekTo((ev.clientX - r.left) / r.width);
});

/* The server app: a Sonos speaker in the house of the chosen box (the
   box's cached list; a rescan is the box's own page's). */
async function openSonos() {
  const body = $("#entry-sheet-body");
  body.textContent = "";
  const { head } = sheetHead("Sonos", BOX ? BOX.name : "", null);
  body.appendChild(head);
  const list = document.createElement("div");
  list.className = "sonos-list";
  const wait = document.createElement("p");
  wait.className = "dim small";
  wait.textContent = T("Asking the box …");
  list.appendChild(wait);
  body.appendChild(list);
  showSheet("#entry-sheet");
  let r;
  try {
    r = await bapi("/sonos?fresh=1");
  } catch (e) { wait.textContent = e.message; return; }
  list.textContent = "";
  const players = Array.isArray(r.players) ? r.players : [];
  if (!players.length) {
    const p = document.createElement("p");
    p.className = "dim small";
    p.textContent = T("The box knows no Sonos speaker");
    list.appendChild(p);
  }
  for (const pl of players) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "wide";
    b.textContent = pl.name || pl.uid;
    b.disabled = !!pl.offline;
    b.addEventListener("click", async () => {
      try {
        const res = await bapi("/output", { method: "POST",
          body: { device: "sonos", uid: pl.uid, name: pl.name } });
        closeSheets();
        toast(res.warning || T("Audio output switched"), res.warning ? 9000 : 2500);
      } catch (e) { toast(e.message); }
    });
    list.appendChild(b);
  }
}
$("#btn-sonos").addEventListener("click", () => { openSonos(); });

/* --- library ------------------------------------------------------------- */

let LIB = { version: 1, sections: [] };

const ORDER_LABEL = {
  auto: N("auto"), newest_first: N("newest first"), oldest_first: N("oldest first"),
};
const CACHE_OPTIONS = [0, 5, 10, 25, 50, -1];  // -1 = keep all offline
const isSpotify = (t) => /open\.spotify\.com|spotify:|spotify\.link\//.test(t);
const isLocal = (t) => t.startsWith("/");
const isStorytel = (t) => t.startsWith("storytel:");

/* What an entry is, from its target alone: decides the glyph when there
   is no cover, the word on its row, and which choices its sheet offers. */
function entryKind(t) {
  if (isSpotify(t)) return "spotify";
  if (isStorytel(t)) return "storytel";
  if (isLocal(t)) return "local";
  return /radio\.nrk\.no/.test(t) ? "nrk" : "feed";
}
function kindLabel(k) {   // Spotify, Storytel and NRK are names
  return k === "spotify" ? "Spotify" : k === "storytel" ? "Storytel"
       : k === "nrk" ? "NRK" : k === "local" ? T("Own files") : T("Podcast");
}
const SVG = (d) => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"'
  + ' stroke-width="2" stroke-linecap="round" stroke-linejoin="round"'
  + ' aria-hidden="true">' + d + "</svg>";
const GLYPH = {
  music: SVG('<path d="M9 18V6l10-2v12"/><circle cx="6.5" cy="18" r="2.5"/>'
             + '<circle cx="16.5" cy="16" r="2.5"/>'),
  mic: SVG('<rect x="9" y="3" width="6" height="11" rx="3"/>'
           + '<path d="M6 11a6 6 0 0012 0M12 17v4"/>'),
  book: SVG('<path d="M5 4h10a3 3 0 013 3v13H8a3 3 0 01-3-3z"/>'
            + '<path d="M5 17a3 3 0 013-3h10"/>'),
  folder: SVG('<path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5'
              + 'a2 2 0 01-2-2z"/>'),
  chevron: SVG('<path d="M9 6l6 6-6 6"/>'),
};
function entryGlyph(e) {
  const k = entryKind(e.target);
  if (k === "spotify") {
    return /\/(show|episode)\/|spotify:(show|episode):/.test(e.target)
      ? GLYPH.mic : GLYPH.music;
  }
  return k === "storytel" ? GLYPH.book : k === "local" ? GLYPH.folder : GLYPH.mic;
}

/* A picture the BOX serves, or nothing. The covers are files the box
   already keeps for its own screen (<= 300 px), so showing them costs no
   internet at all — but the phone must not fetch them twice. `v` is the
   file's mtime: with it the box answers "immutable", so each cover is
   downloaded once and again only when the file itself changes. A cover
   the box only knows as an internet address (a feed it has not cached
   yet) is NOT shown: that would be the phone pulling a 3000 px original
   over mobile data for a 44 px thumbnail. */
function artSrc(path, v) {
  if (!path || /^https?:/i.test(path)) return null;
  // the server names a cover by its content (AM-181): it never changes
  if (/^cover:[0-9a-f]{8,64}$/i.test(path)) return "/artwork?path=" + path + "&v=" + (v || 1);
  return "/artwork?path=" + encodeURIComponent(path) + (v ? "&v=" + v : "");
}
function coverEl(e, big) {
  const box = document.createElement("span");
  box.className = big ? "cover big" : "cover";
  const src = artSrc(e.image, e.image_v);
  if (src) {
    const im = document.createElement("img");
    im.alt = "";
    im.loading = "lazy";   // a folded or far-down row fetches nothing
    im.addEventListener("error", () => { box.innerHTML = entryGlyph(e); });
    im.src = src;
    box.appendChild(im);
  } else {
    box.innerHTML = entryGlyph(e);
  }
  return box;
}

/* What the box says is really on it: GET /library/status, one record
   per entry id — {unit, have, want, state, active, ...}, all of it
   optional. Asked after the rows are drawn; {} until then, and for good
   on a box that cannot say. */
let LIB_STATUS = {};
const isNum = (v) => typeof v === "number";

function unitCount(unit, n) {
  if (unit === "episodes") return n === 1 ? T("1 episode") : T("{n} episodes", { n });
  if (unit === "books") return n === 1 ? T("1 book") : T("{n} books", { n });
  if (unit === "files") return n === 1 ? T("{n} file", { n }) : T("{n} files", { n });
  return n === 1 ? T("1 song") : T("{n} songs", { n });
}

/* An entry the box cannot get: the words for its row, shown in the
   danger colour — or "". Parked (AM-172) is the box's own word for a
   Spotify list it asked for three rounds running and never got whole;
   WHY it does not come, the box does not know. */
function entryTrouble(e, st) {
  if (!st) return "";
  if (st.state === "missing") return T("the folder is not on the box");
  if (st.state === "parked" && (e.cache || 0)) {
    return st.parked && st.parked.what === "no track"
      ? T("the box does not get it — download on hold")
      : T("the download does not finish — on hold");
  }
  return "";
}

/* The words a status adds to a row, or null when it says nothing this
   row can use (then the row keeps the line it had). Only what the box
   knows: a Spotify show is never "downloaded" (`unsure` — the box has
   been through its episodes, it cannot tell that long ones are whole). */
function onBoxBits(k, c, st) {
  if (!st) return null;
  const have = st.have, want = st.want;
  if (k === "local") return isNum(have) ? [unitCount("files", have)] : null;
  if (!c) return k === "spotify" && isNum(st.count) ? [unitCount(st.unit, st.count)] : null;
  if (!isNum(have)) return null;
  if (st.active) {
    return [isNum(want) ? T("downloading {have} of {want}", { have, want })
                        : T("downloading — {n} so far", { n: have })];
  }
  if (k === "spotify") {
    if (st.state === "done" && isNum(want)) return [unitCount(st.unit, want), T("downloaded")];
    if (!have) return [T("not downloaded yet")];
    if (st.unsure) {
      if (!isNum(want)) return null;
      return [unitCount(st.unit, want), st.state === "walked"
        ? T("downloads to the box") : T("not finished downloading")];
    }
    return [isNum(want)
      ? T("{have} of {count} on the box", { have, count: unitCount(st.unit, want) })
      : T("{count} on the box so far", { count: unitCount(st.unit, have) })];
  }
  // episodes and books: said after what was chosen for them
  if (!isNum(want)) return [have ? T("{n} on the box", { n: have }) : T("not downloaded yet")];
  if (st.state === "done") return [want === 1 ? T("on the box") : T("all {n} on the box", { n: want })];
  return [T("{have} of {want} on the box", { have, want })];
}

/* The same in a sentence, for the entry's sheet ("" = nothing to say). */
function onBoxSentence(e, st, locked) {
  if (!st) return "";
  const k = entryKind(e.target), have = st.have, want = st.want;
  if (st.state === "missing") return T("The box cannot find this folder.");
  if (k === "local") {
    return isNum(have) ? T("In the folder: {count}.", { count: unitCount("files", have) }) : "";
  }
  if (!(e.cache || 0)) return "";
  const out = [];
  if (st.state === "parked") {
    const p = st.parked || {};
    const days = Math.ceil((p.retry_s || 0) / 86400);
    out.push(p.what === "no track"
      ? T("The box has asked Spotify for this {n} times in a row and got nothing. Maybe the account has no access to it.", { n: p.rounds })
      : T("The download has stopped before the end {n} times in a row.", { n: p.rounds }));
    out.push(days > 1 ? T("The box tries again in {days} days.", { days })
                      : T("The box tries again within a day."));
    if (!locked) out.push(T("Turning the download off and on makes it ask sooner."));
  } else if (st.active) {
    out.push(T("Downloading now."));
  }
  // a list that never came has no count worth a line of its own
  if (!isNum(have) || (st.state === "parked" && !have)) return out.join(" ");
  if (!have && !isNum(want)) {
    out.push(T("Nothing of it is on the box yet."));
  } else if (st.unsure) {
    out.push(isNum(want)
      ? T("The box has been through {have} of {count}.", { have, count: unitCount(st.unit, want) })
      : T("The box has been through {count} so far.", { count: unitCount(st.unit, have) }));
    if (have) out.push(T("It cannot tell whether long episodes are whole on it."));
  } else {
    out.push(isNum(want)
      ? T("On the box: {have} of {count}.", { have, count: unitCount(st.unit, want) })
      : T("On the box so far: {count}.", { count: unitCount(st.unit, have) }));
  }
  return out.join(" ");
}
function onBoxLine(e, st, locked) {
  const text = onBoxSentence(e, st, locked);
  if (!text) return null;
  const p = document.createElement("p");
  p.className = entryTrouble(e, st) ? "on-box trouble" : "on-box";
  p.textContent = text;
  return p;
}

/* One line under the name: what it is and what was CHOSEN for it — and,
   with `st` (the entry's record from the box), how much of it is really
   there. Without `st` it is the chosen line alone: that is how every
   row is first drawn, and all an older box can ever give. */
function entryMeta(e, st) {
  const k = entryKind(e.target), c = e.cache || 0;
  const bad = entryTrouble(e, st);
  if (bad) return kindLabel(k) + " · " + bad;
  const on = onBoxBits(k, c, st) || [];
  const bits = [kindLabel(k)];
  if (k === "spotify") { if (c && !on.length) bits.push(T("downloads to the box")); }
  else if (k === "storytel") bits.push(c < 0 ? T("all books") : T("first {n} books", { n: c }));
  else if (k !== "local") {
    bits.push(c < 0 ? T("all episodes kept") : c ? T("newest {n} kept", { n: c })
                    : T("streamed"));
  } else if (on.length) bits.pop();   // "18 files" says whose they are
  bits.push(...on);
  if (k !== "spotify" && e.order && e.order !== "auto" && ORDER_LABEL[e.order]) {
    bits.push(T(ORDER_LABEL[e.order]));
  }
  if (e.resume === false) bits.push(T("from start"));
  return bits.join(" · ");
}

/* Which categories are folded is this phone's own business (like the
   language). A category that follows a Spotify profile starts folded:
   the box fills it, there is nothing to tend in it. */
const FOLD_KEY = "vibb.lib.folded";
function foldMap() {
  try { return JSON.parse(storeGet(FOLD_KEY) || "{}") || {}; }
  catch (e) { return {}; }
}
function isFolded(s) {
  const m = foldMap();
  return s.id in m ? !!m[s.id] : !!s.spotify_user;
}
function setFolded(s, v) {
  const m = foldMap();
  m[s.id] = !!v;
  storeSet(FOLD_KEY, JSON.stringify(m));
}

async function loadLibrary() {
  // on the server, which entries each box has comes with the document
  const [lib] = await Promise.all([api("/library"),
    SERVER ? loadTicks().catch(() => {}) : null]);
  LIB = lib;
  if (!SERVER) {
    showManaged(LIB.managed && LIB.managed.by === "server" ? LIB.managed : null);
  }
  const wrap = $("#sections");
  wrap.textContent = "";
  $("#section-names").textContent = "";
  for (const s of LIB.sections) {
    const opt = document.createElement("option");
    opt.value = s.name;
    $("#section-names").appendChild(opt);

    const card = document.createElement("div");
    card.className = "card lib-sec";
    const head = document.createElement("div");
    head.className = "sec-head";
    // the name (and logo) open the category's own sheet: picture, unfollow
    const title = document.createElement("button");
    title.type = "button";
    title.className = "sec-title";
    const logoSrc = artSrc(s.image, s.image_v);
    if (logoSrc) {  // uploaded logo — shown on the box's home screen too
      const im = document.createElement("img");
      im.className = "section-logo";
      im.alt = "";
      im.src = logoSrc;
      title.appendChild(im);
    }
    const nm = document.createElement("span");
    nm.className = "sec-name";
    const strong = document.createElement("strong");
    strong.textContent = s.name;
    nm.appendChild(strong);
    if (s.spotify_user) {  // subscription: entries are box-managed
      const tag = document.createElement("small");
      tag.textContent = T("follows @{user}", { user: s.spotify_user });
      nm.appendChild(tag);
    }
    title.appendChild(nm);
    // a managed library's names and pictures are changed on the server
    if (!MANAGED) title.addEventListener("click", () => openSection(s));
    const count = document.createElement("span");
    count.className = "sec-count";
    count.textContent = String(s.entries.length);
    const fold = document.createElement("button");
    fold.type = "button";
    fold.className = "round fold";
    fold.title = T("Show or hide");
    fold.innerHTML = GLYPH.chevron;
    const list = document.createElement("div");
    list.className = "sec-list";
    const apply = (folded) => {
      list.hidden = folded;
      fold.classList.toggle("open", !folded);
      fold.setAttribute("aria-expanded", String(!folded));
    };
    apply(isFolded(s));
    fold.addEventListener("click", () => {
      const folded = !list.hidden;
      setFolded(s, folded);
      apply(folded);
    });
    head.append(title, count, fold);
    card.appendChild(head);
    if (s.spotify_user && !s.entries.length) {
      const p = document.createElement("p");
      p.className = "dim small";
      p.textContent = T("No public playlists on the profile yet — the box checks again on every sync.");
      list.appendChild(p);
    }
    for (const e of s.entries) list.appendChild(entryRow(e, s));
    card.appendChild(list);
    wrap.appendChild(card);
  }
  if (!LIB.sections.length) {
    const card = document.createElement("div");
    card.className = "card";
    const p = document.createElement("p");
    p.textContent = MANAGED ? T("The library is empty — add things in the server app.")
      : T("The library is empty — tap Add to put the first thing on the box.");
    card.appendChild(p);
    wrap.appendChild(card);
  }
  loadLibraryStatus();   // not awaited: the rows are there already
}

/* How much of each entry is on the box — asked each time the rows are
   drawn (the tab is opened, something is saved), never on a timer. The
   rows do not wait for it. A box that does not answer, or an older one
   without the route, leaves every row with its chosen line. */
async function loadLibraryStatus() {
  let got = null;
  if (!SERVER) {
    try { got = await api("/library/status"); } catch (e) { /* the rows stay */ }
  } else if (BOX) {   // what the chosen box said in its last report (AM-181)
    try {
      got = await api("/library/status?box=" + encodeURIComponent(BOX.id));
    } catch (e) { /* the rows stay */ }
  }
  LIB_STATUS = (got && got.entries) || {};
  if (SERVER) renderAsOf(got && got.as_of);
  document.querySelectorAll("#sections small[data-entry]").forEach((meta) => {
    const e = libEntry(LIB, meta.dataset.entry);
    if (e) paintMeta(meta, e);
  });
}
function paintMeta(meta, e) {
  if (offBox(e)) {   // the server's library: not on the chosen box
    meta.textContent = T("Not on {box}", { box: BOX.name }) + " · "
      + kindLabel(entryKind(e.target));
    meta.classList.remove("trouble");
    return;
  }
  const st = LIB_STATUS[e.id];
  meta.textContent = entryMeta(e, st);
  meta.classList.toggle("trouble", !!entryTrouble(e, st));
  if (e.new) {   // the box's own "unheard episode" mark
    const dot = document.createElement("span");
    dot.className = "new";
    dot.textContent = " · " + T("new episode");
    meta.appendChild(dot);
  }
}

/* Category logo: pick an image from the phone, downscale it client-side
   (a camera photo is 5-10MB; the box screen shows 56px) and upload. */
function pickSectionLogo(s) {
  const input = document.createElement("input");
  input.type = "file";
  input.accept = "image/*";
  input.addEventListener("change", () => {
    const file = input.files && input.files[0];
    if (!file) return;
    const img = new Image();
    img.onload = async () => {
      URL.revokeObjectURL(img.src);
      const size = 300;  // square center-crop, plenty for 56px + PWA
      const c = document.createElement("canvas");
      c.width = c.height = size;
      const scale = size / Math.min(img.width, img.height);
      c.getContext("2d").drawImage(
        img,
        (size - img.width * scale) / 2, (size - img.height * scale) / 2,
        img.width * scale, img.height * scale);
      try {
        LIB = await api("/library/section-logo", {
          method: "POST",
          body: { id: s.id, data: c.toDataURL("image/jpeg", 0.85) },
        });
        toast(T("{name}: logo updated", { name: s.name }));
        loadLibrary();
      } catch (e) {
        toast(T("Logo failed: {e}", { e: e.message }));
      }
    };
    img.onerror = () => toast(T("Could not read that image"));
    img.src = URL.createObjectURL(file);
  });
  input.click();
}

// \u0000 as an ESCAPE, not a raw byte: a literal NUL in the source
// makes every search tool classify this file as binary and skip it
// silently. Same value at runtime, still uncollidable with a real
// category name.
const NEW_SECTION = "\u0000new";  // sentinel: "move to a new category…"

/* One row per entry: cover, name, one line. Everything that can be done
   to it is in the sheet a tap opens (AM-174) — the row used to carry
   the raw link, four selects and two buttons, three lines on a phone. */
function entryRow(e, s) {
  const row = document.createElement("button");
  row.type = "button";
  row.className = offBox(e) ? "lib-row off-box" : "lib-row";
  const info = document.createElement("span");
  info.className = "lib-info";
  const name = document.createElement("strong");
  name.textContent = e.name;
  const meta = document.createElement("small");
  meta.dataset.entry = e.id;   // loadLibraryStatus finds the line by it
  paintMeta(meta, e);
  info.append(name, meta);
  const go = document.createElement("span");
  go.className = "go";
  go.innerHTML = GLYPH.chevron;
  row.append(coverEl(e, false), info, go);
  row.addEventListener("click", () => openEntry(e, s));
  return row;
}

/* --- sheets -------------------------------------------------------------- */

function showSheet(sel) {
  $(sel).hidden = false;
  document.body.classList.add("sheet-open");   // the page behind stays put
}
function closeSheets() {
  document.querySelectorAll(".sheet-wrap").forEach((w) => { w.hidden = true; });
  document.body.classList.remove("sheet-open");
  addLookupReset();   // a name the box filled in does not outlive the sheet
}
document.querySelectorAll(".sheet-wrap").forEach((w) => {
  w.addEventListener("click", (ev) => {   // a tap on the dimmed page
    if (ev.target === w || (ev.target.closest
        && ev.target.closest("[data-sheet-close]"))) closeSheets();
  });
});
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") closeSheets();
});

function sheetHead(titleText, subText, cover) {
  const head = document.createElement("div");
  head.className = "sheet-head";
  if (cover) head.appendChild(cover);
  const txt = document.createElement("div");
  txt.className = "sheet-title";
  const h = document.createElement("h2");
  h.textContent = titleText;
  txt.appendChild(h);
  if (subText) {
    const sub = document.createElement("small");
    sub.textContent = subText;
    txt.appendChild(sub);
  }
  const x = document.createElement("button");
  x.type = "button";
  x.className = "round";
  x.title = T("Close");
  x.textContent = "✕";
  x.setAttribute("data-sheet-close", "");
  head.append(txt, x);
  return { head, h };
}

function field(labelText, control, hintText) {
  const f = document.createElement("label");
  f.className = "field";
  const l = document.createElement("span");
  l.className = "field-label";
  l.textContent = labelText;
  f.append(l, control);
  if (hintText) {
    const hint = document.createElement("small");
    hint.textContent = hintText;
    f.appendChild(hint);
  }
  return f;
}

/* Two choices side by side instead of a select: both are readable
   without opening anything, and the chosen one is the lit one. */
function segmented(labelText, options, current, onPick) {
  const f = document.createElement("div");
  f.className = "field";
  const l = document.createElement("span");
  l.className = "field-label";
  l.textContent = labelText;
  const box = document.createElement("div");
  box.className = "seg";
  box.setAttribute("role", "group");
  box.setAttribute("aria-label", labelText);
  const buttons = [];
  for (const [value, text] of options) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = text;
    b.setAttribute("aria-pressed", String(value === current));
    b.addEventListener("click", () => {
      for (const o of buttons) o.setAttribute("aria-pressed", String(o === b));
      onPick(value);
    });
    buttons.push(b);
    box.appendChild(b);
  }
  f.append(l, box);
  return f;
}

/* The entry's sheet. Each choice saves by itself, the moment it is
   made, through saveLibrary's read-modify-write — exactly as the row's
   selects did. Only what applies to this kind of entry is offered: no
   order for a Spotify list (it has its own), no offline for files that
   are on the box already. */
function openEntry(e, s) {
  // the sweeper owns these rows — and on a linked box, the server all of them
  const locked = !!s.spotify_user || !!MANAGED;
  const kind = entryKind(e.target);
  const body = $("#entry-sheet-body");
  body.textContent = "";
  const { head, h } = sheetHead(e.name, kindLabel(kind), coverEl(e, true));
  body.appendChild(head);

  if (SERVER) {
    // which boxes have it — the chosen one first (AM-181); and play it
    // there, when the chosen box has it and can be reached (phase 4b)
    if (BOX && BOX.online && BOX.remote && TICKS
        && (TICKS[BOX.id] || []).includes(e.id)) {
      const play = document.createElement("button");
      play.type = "button";
      play.className = "wide";
      play.textContent = "▶ " + T("Play on {box}", { box: BOX.name });
      play.addEventListener("click", async () => {
        try {
          await bapi("/play", { method: "POST", body: { id: e.id } });
          toast(T("Playing: {name}", { name: e.name }));
        } catch (err) { toast(err.message); }
      });
      body.appendChild(play);
    }
    const on = boxSwitches(e);
    if (on) body.appendChild(on);
  } else {
    const play = document.createElement("button");
    play.type = "button";
    play.className = "wide";
    play.textContent = "▶ " + T("Play now on the box");
    play.addEventListener("click", async () => {
      try {
        await bapi("/play", { method: "POST", body: { id: e.id } });
        toast(T("Playing: {name}", { name: e.name }));
      } catch (err) { toast(err.message); }
    });
    body.appendChild(play);
  }

  if (MANAGED) {
    body.appendChild(managedNote());
  } else if (locked) {
    const p = document.createElement("p");
    p.className = "dim small";
    p.textContent = SERVER
      ? T("This category follows @{user} — the server manages what is in it.",
          { user: s.spotify_user })
      : T("This category follows @{user} — the box manages what is in it.",
          { user: s.spotify_user });
    body.appendChild(p);
  } else {
    // what the kid sees on the box
    const name = document.createElement("input");
    name.value = e.name;
    name.addEventListener("change", async () => {
      const v = name.value.trim();
      if (!v) { name.value = e.name; toast(T("It needs a name")); return; }
      if (v === e.name) return;
      try {
        await saveLibrary((lib) => {
          const t = libEntry(lib, e.id); if (t) t.name = v;
        });
        e.name = v;
        h.textContent = v;
        toast(T("Renamed to “{name}”", { name: v }));
        loadLibrary();
      } catch (err) { name.value = e.name; toast(err.message); }
    });
    body.appendChild(field(T("Name (what the kid sees)"), name));

    // Move to another category (reorganise the library)
    const move = document.createElement("select");
    for (const x of LIB.sections) {
      if (x.spotify_user) continue;  // sweeper-managed — can't hold manual rows
      const o = document.createElement("option");
      o.value = x.name; o.textContent = x.name;
      if (x.name === s.name) o.selected = true;
      move.appendChild(o);
    }
    const newOpt = document.createElement("option");
    newOpt.value = NEW_SECTION; newOpt.textContent = T("New category…");
    move.appendChild(newOpt);
    move.addEventListener("change", async () => {
      let dest = move.value;
      if (dest === NEW_SECTION) {
        dest = (prompt(T("New category name:")) || "").trim();
        if (!dest) { move.value = s.name; return; }
      }
      if (dest === s.name) return;
      await saveLibrary((lib) => {
        let moved = null;
        for (const x of lib.sections) {
          const i = x.entries.findIndex((y) => y.id === e.id);
          if (i >= 0) moved = x.entries.splice(i, 1)[0];
        }
        if (!moved) return;
        let d = lib.sections.find(
          (x) => x.name.toLowerCase() === dest.toLowerCase());
        if (d && d.spotify_user) return;  // box-managed — refuse quietly
        if (!d) { d = { name: dest, entries: [] }; lib.sections.push(d); }
        d.entries.push(moved);
        lib.sections = lib.sections.filter(
          (x) => x.entries.length || x.spotify_user);
      });
      closeSheets();
      loadLibrary();
      toast(T("Moved “{name}” to {dest}", { name: e.name, dest }));
    });
    body.appendChild(field(T("Category"), move));

    if (kind !== "spotify") {   // a Spotify list plays in its own order
      const order = document.createElement("select");
      for (const [val, label] of Object.entries(ORDER_LABEL)) {
        const o = document.createElement("option");
        o.value = val; o.textContent = T(label);
        if (e.order === val) o.selected = true;
        order.appendChild(o);
      }
      order.addEventListener("change", async () => {
        e.order = order.value;
        await saveLibrary((lib) => {
          const t = libEntry(lib, e.id); if (t) t.order = e.order;
        });
        toast(`${e.name}: ${T(ORDER_LABEL[e.order])}`);
        loadLibrary();
      });
      body.appendChild(field(T("Order"), order));
    }

    // Resume where you left off, or always start from the beginning. For
    // Spotify lists too (AM-159): the box keeps the bookmark itself, and
    // "from start" is also the fast start — no skipping to song 44.
    body.appendChild(segmented(T("When it starts"),
      [[true, T("Resume where you left off")], [false, T("Always from the start")]],
      e.resume !== false, async (v) => {
        e.resume = v;
        await saveLibrary((lib) => {
          const t = libEntry(lib, e.id); if (t) t.resume = e.resume;
        });
        toast(e.resume ? T("{name}: resumes where you left off", { name: e.name })
                       : T("{name}: always starts from the beginning", { name: e.name }));
        loadLibrary();
      }));

    // Per-entry cache — podcasts: keep newest N episodes offline;
    // Spotify: pre-download the whole playlist/album so every skip is
    // instant (on/off — the N has no meaning there). Local folders:
    // already offline.
    const saveCache = async (n) => {
      e.cache = n;
      await saveLibrary((lib) => {
        const t = libEntry(lib, e.id); if (t) t.cache = e.cache;
      });
      const hole = { name: e.name, n: e.cache };
      toast(kind === "spotify"
            ? (e.cache ? T("{name}: pre-caching for instant playback", hole)
                       : T("{name}: no pre-cache", hole))
            : kind === "storytel"
            ? (e.cache < 0 ? T("{name}: downloading every book", hole)
               : e.storytel === "series"
               ? T("{name}: downloading {n} from where the child is", hole)
               : T("{name}: downloading the first {n}", hole))
            : e.cache < 0 ? T("{name}: keeps every episode offline", hole)
            : e.cache ? T("{name}: keeps the newest {n} offline", hole)
                      : T("{name}: no offline copies", hole));
      loadLibrary();
    };
    if (kind === "spotify") {
      // ANY non-zero value means pre-cache is on (the sweep treats
      // n !== 0 as enabled) — an entry holding e.g. 50 shows as on
      body.appendChild(segmented(T("Without internet"),
        [[-1, T("Download to the box")], [0, T("Don't download")]],
        (e.cache || 0) !== 0 ? -1 : 0, saveCache));
    } else if (kind !== "local") {
      const story = kind === "storytel";
      const countField = () => {
        // the whole series counts from where the child is (storytel.py)
        const whole = e.storytel === "series";
        const cache = document.createElement("select");
        // storytel is download-only, so there is no 'no offline' choice —
        // an entry that keeps nothing offline plays nothing
        const opts = !story ? CACHE_OPTIONS
          : whole || e.cache === 3 ? [-1, 3, 5, 10, 20] : [-1, 5, 10, 20];
        for (const n of opts) {
          const o = document.createElement("option");
          o.value = String(n);
          o.textContent = story
            ? (n < 0 ? T("download all")
               : whole ? T("{n} from where the child is", { n })
               : T("first {n}", { n }))
            : n === 0 ? T("no offline") : n < 0 ? T("keep all")
            : T("keep {n}", { n });
          if ((e.cache || 0) === n) o.selected = true;
          cache.appendChild(o);
        }
        cache.addEventListener("change", () => saveCache(Number(cache.value)));
        return field(story ? T("Books downloaded to the box")
                           : T("Episodes kept offline"), cache);
      };
      if (story && e.target.startsWith("storytel:series:")) {
        // a series: the books hearted in Storytel, or every book of it
        // (libdoc's "storytel": "series"). The whole series proposes 3
        // books from where the child is; the count below still says.
        let count = null;
        const books = segmented(T("Books"),
          [["shelf", T("Hearted only")], ["series", T("Whole series")]],
          e.storytel === "series" ? "series" : "shelf", async (v) => {
            const whole = v === "series";
            if (whole === (e.storytel === "series")) return;
            await saveLibrary((lib) => {
              const t = libEntry(lib, e.id);
              if (!t) return;
              if (whole) { t.storytel = "series"; t.cache = 3; }
              else delete t.storytel;
            });
            if (whole) { e.storytel = "series"; e.cache = 3; }
            else delete e.storytel;
            const next = countField();
            count.replaceWith(next);
            count = next;
            toast(whole
              ? T("{name}: the whole series, {n} books from where the child is",
                  { name: e.name, n: e.cache })
              : T("{name}: only the hearted books", { name: e.name }));
            loadLibrary();
          });
        const hint = document.createElement("small");
        hint.textContent = T("Whole series: every book of the series in Storytel, hearted or not.");
        books.appendChild(hint);
        body.appendChild(books);
        count = countField();
        body.appendChild(count);
      } else {
        body.appendChild(countField());
      }
    }
  }

  // how much is really there (on the server: on the chosen box)
  const onBox = offBox(e) ? null
    : onBoxLine(e, LIB_STATUS[e.id], locked);
  if (onBox) body.appendChild(onBox);

  const link = document.createElement("div");
  link.className = "link";
  link.textContent = e.target;
  body.appendChild(field(T("Link or folder"), link));

  if (!locked) {
    const del = document.createElement("button");
    del.type = "button";
    del.className = "danger wide quiet";
    del.textContent = T("Remove from the library");
    del.addEventListener("click", async () => {
      if (!confirm(SERVER
        ? T("Remove “{name}” from the library — from every box?", { name: e.name })
        : T("Remove “{name}” from the library?", { name: e.name }))) return;
      await saveLibrary((lib) => {
        for (const x of lib.sections) {
          x.entries = x.entries.filter((y) => y.id !== e.id);
        }
        lib.sections = lib.sections.filter(
          (x) => x.entries.length || x.spotify_user);
      });
      closeSheets();
      loadLibrary();
    });
    body.appendChild(del);
  }
  showSheet("#entry-sheet");
}

/* Merge category `fromId` into `intoId` (a rename to a name already
   taken): the entries move to the end of the other one, in their order,
   and keep their ids — so every box's ticks, offline copies and places
   stay as they were. The other one keeps its name and picture; it takes
   this one's picture only when it has none. -> false when either is gone
   (the library changed under the sheet). */
function mergeSections(lib, fromId, intoId) {
  const from = lib.sections.find((x) => x.id === fromId);
  const into = lib.sections.find((x) => x.id === intoId);
  if (!from || !into || from === into) return false;
  into.entries.push(...from.entries);
  if (!into.image && from.image) into.image = from.image;
  lib.sections = lib.sections.filter((x) => x !== from);
  return true;
}

/* The question under the name field when the name is taken. A category
   that follows a Spotify profile is rebuilt from the profile at every
   sweep, so nothing can move into or out of it: another name, then. */
function askMerge(s, other, name, ask) {
  if (s.spotify_user || other.spotify_user) {
    name.value = s.name;
    toast(T("“{name}” already exists, and a category that follows a Spotify profile can't be merged — pick another name",
            { name: other.name }));
    return;
  }
  ask.textContent = "";
  const p = document.createElement("p");
  p.className = "small";
  p.textContent = T("“{name}” already exists. Merge them? Everything in “{from}” moves there, and “{from}” goes away.",
                    { name: other.name, from: s.name });
  const row = document.createElement("div");
  row.className = "controls";
  const yes = document.createElement("button");
  yes.type = "button";
  yes.textContent = T("Merge");
  const no = document.createElement("button");
  no.type = "button";
  no.textContent = T("Pick another name");
  no.addEventListener("click", () => {
    ask.hidden = true;
    name.value = s.name;
    name.focus();
  });
  yes.addEventListener("click", async () => {
    yes.disabled = no.disabled = true;
    try {
      await saveLibrary((lib) => {
        if (!mergeSections(lib, s.id, other.id)) {
          throw new Error(T("The library changed — try again"));
        }
      });
      closeSheets();
      toast(T("Merged into “{name}”", { name: other.name }));
      loadLibrary();
    } catch (err) {
      yes.disabled = no.disabled = false;
      toast(err.message);
    }
  });
  row.append(yes, no);
  ask.append(p, row);
  ask.hidden = false;
}

/* The category's sheet: its picture for the box's home screen, and the
   way out of a followed profile. (Was three small text buttons in the
   category's heading.) */
function openSection(s) {
  const body = $("#entry-sheet-body");
  body.textContent = "";
  const { head, h } = sheetHead(s.name, s.spotify_user
    ? T("follows @{user}", { user: s.spotify_user }) : "", null);
  body.appendChild(head);
  // Any category can be renamed — one that follows a profile and the one
  // the Storytel books live in too. Its id (and with it the picture's
  // file and the box's memory of it) stays; only the word changes. Two
  // categories with one name cannot be (adding looks a category up by its
  // name): a name already taken asks to merge the two instead.
  const name = document.createElement("input");
  name.value = s.name;
  const ask = document.createElement("div");
  ask.hidden = true;
  name.addEventListener("change", async () => {
    ask.hidden = true;
    const v = name.value.trim();
    if (!v) { name.value = s.name; toast(T("It needs a name")); return; }
    if (v === s.name) return;
    const other = LIB.sections.find(
      (x) => x.id !== s.id && x.name.toLowerCase() === v.toLowerCase());
    if (other) { askMerge(s, other, name, ask); return; }
    try {
      await saveLibrary((lib) => {
        const t = lib.sections.find((x) => x.id === s.id);
        if (t) t.name = v;
      });
      s.name = v;
      h.textContent = v;
      toast(T("Renamed to “{name}”", { name: v }));
      loadLibrary();
    } catch (err) { name.value = s.name; toast(err.message); }
  });
  body.append(field(T("Category name"), name), ask);
  const logo = document.createElement("button");
  logo.type = "button";
  logo.className = "wide";
  logo.textContent = s.image ? T("Change the picture") : T("Choose a picture");
  logo.addEventListener("click", () => { closeSheets(); pickSectionLogo(s); });
  const hint = document.createElement("p");
  hint.className = "dim small";
  hint.textContent = T("Category picture for the box's home screen");
  body.append(hint, logo);
  if (s.image) {
    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "wide";
    rm.textContent = T("Remove the picture");
    rm.addEventListener("click", async () => {
      LIB = await api("/library/section-logo",
                      { method: "POST", body: { id: s.id, data: null } });
      closeSheets();
      loadLibrary();
    });
    body.appendChild(rm);
  }
  if (s.spotify_user) {
    const un = document.createElement("button");
    un.type = "button";
    un.className = "danger wide quiet";
    un.textContent = T("Stop following @{user}", { user: s.spotify_user });
    un.addEventListener("click", async () => {
      if (!confirm(T("Stop following @{user}? The section and its playlists leave the box.",
                     { user: s.spotify_user }))) return;
      await saveLibrary((lib) => {
        lib.sections = lib.sections.filter((x) => x.id !== s.id);
      });
      closeSheets();
      loadLibrary();
    });
    body.appendChild(un);
  }
  showSheet("#entry-sheet");
}

/* "Add": one sheet, the link form first (what is added nine times out of
   ten), the three other ways behind it. Their forms are the same ones as
   before, with the same ids — only where they live changed. */
const PANE_TITLE = {
  menu: N("Add"), own: N("Your own audio"),
  storytel: N("Storytel audiobooks"), follow: N("Follow a Spotify profile"),
};
function showPane(name) {
  document.querySelectorAll("#add-sheet .pane").forEach((p) => {
    p.hidden = p.dataset.pane !== name;
  });
  $("#add-back").hidden = name === "menu";
  const label = PANE_TITLE[name];
  $("#add-title").textContent = T(label);
  if (name === "own") loadMedia();
  if (name === "storytel") {
    loadStorytelStatus();
    // the books go where the books already are — whatever that category
    // is called now (a renamed "Audiobooks" must not grow a twin)
    const home = LIB.sections.find((x) => !x.spotify_user
      && x.entries.some((y) => isStorytel(y.target)));
    if (home && !$("#storytel-section").value.trim()) {
      $("#storytel-section").value = home.name;
    }
  }
}
$("#btn-add-open").addEventListener("click", () => {
  renderAddBoxes();
  showPane("menu");
  showSheet("#add-sheet");
});

/* On the server the link form picks its boxes as it adds (owner
   2026-12-08): a switch per box, the chosen box on. The Wi-Fi card's
   form has the same switches (AM-188). */
function renderAddBoxes(f = $("#add-boxes")) {
  f.textContent = "";
  f.hidden = !SERVER || !BOXES.length;
  if (f.hidden) return;
  const l = document.createElement("span");
  l.className = "field-label";
  l.textContent = T("Boxes");
  f.appendChild(l);
  const order = BOX ? [BOX, ...BOXES.filter((b) => b.id !== BOX.id)] : BOXES;
  for (const b of order) {
    const row = document.createElement("label");
    row.className = "switch-row";
    const txt = document.createElement("span");
    txt.className = "set-label";
    txt.textContent = T("On {box}", { box: b.name });
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.setAttribute("role", "switch");
    cb.dataset.box = b.id;
    cb.checked = !!BOX && b.id === BOX.id;
    const sw = document.createElement("span");
    sw.className = "switch";
    sw.setAttribute("aria-hidden", "true");
    row.append(txt, cb, sw);
    f.appendChild(row);
  }
}
function addBoxesChosen(wrap = "#add-boxes") {
  return Array.from(document.querySelectorAll(wrap + " input"))
    .filter((cb) => cb.checked).map((cb) => cb.dataset.box);
}
/* a managed box's page: the library is the server's, but the box's own
   audio is still uploaded here — the one pane, without the way back to
   the adding menu */
$("#btn-own-open").addEventListener("click", () => {
  showPane("own");
  $("#add-back").hidden = true;
  showSheet("#add-sheet");
});
$("#add-back").addEventListener("click", () => showPane("menu"));
document.querySelectorAll("[data-open-pane]").forEach((b) => {
  b.addEventListener("click", () => showPane(b.dataset.openPane));
});

async function saveLibrary(mutate, path) {
  // Read-modify-write: EVERY save re-fetches the server's current
  // document and applies only THIS change (keyed by stable ids),
  // instead of PUTting this tab's whole in-memory copy. A client with
  // a stale copy (old cached app.js, a second device, a suspended
  // phone PWA) otherwise wiped every edit made elsewhere since it
  // loaded — the field case was a pre-cache flag that never stuck no
  // matter how many times it was toggled (2026-07-19).
  const fresh = await api("/library");
  if (mutate) mutate(fresh);
  LIB = await api(path || libPutPath(), { method: "PUT", body: fresh });
}
/* On the server a new entry goes to the chosen box: ?box= ticks the
   entry ids the document did not have yet for it (AM-181). */
function libPutPath() {
  return SERVER && BOX ? "/library?box=" + encodeURIComponent(BOX.id) : "/library";
}

function libEntry(lib, id) {
  for (const s of lib.sections) for (const en of s.entries)
    if (en.id === id) return en;
  return null;
}

/* The name of a pasted link. The box looks it up (GET /lookup: Spotify,
   NRK, a feed, a folder) and the name field fills itself, so adding is
   paste, category, Add. Three rules:
   - a name the parent typed is never touched. Only an empty field is
     filled, or one still holding exactly what was filled in here — and
     that one is emptied again when its link goes, so a link never keeps
     the name of the one before it;
   - nothing here can fail loudly: no toast, at most one quiet line, and
     the name can always be typed;
   - a phone that is not linked asks nothing (the lookup is the box
     fetching an address for whoever asks, so it needs the token). */
const ADD_LOOKUP_WAIT_MS = 400;       // typing; a paste is asked at once
const ADD_LOOKUP_GIVE_UP_MS = 10000;  // the box gives up after 8 s itself
const ADD_LOOKS_LIKE = /^(https?:\/\/\S+|spotify:\S+|\/\S.*)$/;
const addLookup = { timer: 0, seq: 0, asked: "", filled: "", ctl: null };

function addLookupHint(text, image, v) {
  const img = $("#add-hint-img");
  const src = text ? artSrc(image, v) : null;
  img.hidden = !src;
  if (src) img.src = src; else img.removeAttribute("src");
  $("#add-hint-text").textContent = text;
  $("#add-hint").hidden = !text;
}

/* the box's guess goes when its link goes: it was never the parent's */
function addLookupForget() {
  const name = $("#add-name");
  if (addLookup.filled && name.value === addLookup.filled) name.value = "";
  addLookup.filled = "";
}

function addLookupReset() {
  clearTimeout(addLookup.timer);
  addLookup.seq += 1;                 // an answer still on its way is dropped
  if (addLookup.ctl) addLookup.ctl.abort();
  addLookup.ctl = null;
  addLookupForget();
  addLookup.asked = "";
  addLookupHint("");
}

async function addLookupRun() {
  clearTimeout(addLookup.timer);
  const target = String($("#add-target").value || "").trim();
  // one paste is a paste, an input and (on leaving the field) a change
  if (target === addLookup.asked) return;
  addLookup.asked = target;
  const seq = addLookup.seq += 1;
  if (addLookup.ctl) addLookup.ctl.abort();
  addLookup.ctl = null;
  addLookupForget();
  addLookupHint("");
  const name = $("#add-name");
  // (the server needs no token: it looks the name up itself)
  if ((!TOKEN && !SERVER) || !ADD_LOOKS_LIKE.test(target)
      || String(name.value).trim()) return;
  addLookupHint(T("Looking up the name …"));
  const ctl = typeof AbortController === "undefined" ? null : new AbortController();
  addLookup.ctl = ctl;
  const giveUp = setTimeout(() => { if (ctl) ctl.abort(); }, ADD_LOOKUP_GIVE_UP_MS);
  let found = null, unlinked = false;
  try {
    found = await api("/lookup?target=" + encodeURIComponent(target),
                      ctl ? { signal: ctl.signal } : {});
  } catch (e) {
    // quiet. A 401 already raised the "not linked" banner in api().
    unlinked = e.code === "token_required" || e.code === "token_invalid";
  }
  clearTimeout(giveUp);
  if (seq !== addLookup.seq) return;  // another link by now, or the sheet closed
  addLookup.ctl = null;
  const got = found && typeof found.name === "string" ? found.name.trim() : "";
  if (!got) {
    addLookupHint(unlinked ? "" : T("No name found — type one yourself"));
    return;
  }
  if (!String(name.value).trim()) {   // typed while the box was asking: theirs
    name.value = got;
    addLookup.filled = got;
  }
  addLookupHint(T("Found: {name}", { name: got }), found.image, found.image_v);
}

$("#add-target").addEventListener("input", () => {
  clearTimeout(addLookup.timer);
  addLookup.timer = setTimeout(addLookupRun, ADD_LOOKUP_WAIT_MS);
});
$("#add-target").addEventListener("change", () => { addLookupRun(); });
$("#add-target").addEventListener("paste", () => {
  // The field has the pasted text only after this event. Not the typing
  // timer: the input event that follows a paste would push it back.
  setTimeout(addLookupRun, 0);
});
// a link left in the form without a name is asked about again
$("#btn-add-open").addEventListener("click", () => { addLookupRun(); });

$("#add-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const sectionName = $("#add-section").value.trim();
  const entry = {
    name: $("#add-name").value.trim(),
    target: $("#add-target").value.trim(),
    order: $("#add-order").value,
    cache: Number($("#add-cache").value),
    resume: $("#add-resume").value === "1",
  };
  let sec = LIB.sections.find(
    (s) => s.name.toLowerCase() === sectionName.toLowerCase());
  if (sec && sec.spotify_user) {
    toast(T("“{name}” follows @{user} — the box manages its contents. Pick another section.",
            { name: sec.name, user: sec.spotify_user }));
    return;
  }
  // on the server: the boxes ticked in the form (the PUT ticks none)
  const boxes = SERVER ? addBoxesChosen() : null;
  try {
    await saveLibrary((lib) => {
      let s2 = lib.sections.find(
        (s) => s.name.toLowerCase() === sectionName.toLowerCase());
      if (s2 && s2.spotify_user) return;  // warned above
      if (!s2) { s2 = { name: sectionName, entries: [] }; lib.sections.push(s2); }
      s2.entries.push(entry);
    }, boxes ? "/library" : null);
    if (boxes && boxes.length) {
      let id = null;
      for (const s2 of LIB.sections) for (const en of s2.entries)
        if (en.target === entry.target) id = en.id;
      if (id) {
        for (const b of boxes) {
          await api("/boxes/" + encodeURIComponent(b) + "/ticks",
                    { method: "POST", body: { add: [id] } });
        }
      }
    }
    $("#add-name").value = $("#add-target").value = "";
    addLookupReset();
    toast(T("Added “{name}”", { name: entry.name }));
    closeSheets();
    loadLibrary();
  } catch (e) {
    toast(e.message);
    loadLibrary(); // reload clean state
  }
});

/* Follow a Spotify profile: validate against the box (which owns the API
   credentials), then save a section the sweeper keeps in sync. */
$("#follow-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const raw = $("#follow-user").value.trim();
  const sectionName = $("#follow-section").value.trim();
  const m = raw.match(/user\/([^/?#]+)/);
  const user = m ? decodeURIComponent(m[1]) : raw.replace(/^spotify:user:/, "");
  let preview;
  try {
    preview = await api(`/spotify/profile?user=${encodeURIComponent(user)}`);
  } catch (e) {
    toast(e.message, 8000);
    return;
  }
  let sec = LIB.sections.find(
    (s) => s.name.toLowerCase() === sectionName.toLowerCase());
  if (sec && !sec.spotify_user) {
    toast(T("“{name}” already exists with its own content — pick a new section name for the follow.",
            { name: sec.name }));
    return;
  }
  if (!sec) {
    sec = { name: sectionName, entries: [] };
    LIB.sections.push(sec);
  }
  try {
    await saveLibrary((lib) => {
      let s2 = lib.sections.find(
        (s) => s.name.toLowerCase() === sec.name.toLowerCase());
      if (!s2) { s2 = { name: sec.name, entries: [] }; lib.sections.push(s2); }
      s2.spotify_user = preview.user;
      s2.entries = [];  // the box's sweeper fills these in seconds
    });
    $("#follow-user").value = "";
    toast(T("Following @{user} — {n} public playlist(s) on the way to the box",
            { user: preview.user, n: preview.playlists.length }));
    closeSheets();
    loadLibrary();
    setTimeout(loadLibrary, 4000);  // show the sweeper's fill-in
  } catch (e) {
    toast(e.message, 6000);
    loadLibrary();
  }
});

/* --- Storytel: an account on the box, and a shelf picker -------------------
   The account lives on the box (download-only), the phone just curates.
   The picker reads the shelf, groups it into series, and each checked
   series becomes a normal library entry the sweeper downloads. */
let STORYTEL_SHELF = [];

async function loadStorytelStatus() {
  if (!SERVER && MANAGED) { renderStorytelManaged(); return; }
  let s;
  try { s = await api("/storytel/status"); } catch (e) { return; }
  if (SERVER) { SERVER_STORYTEL = s; renderAttention(); }
  const cur = $("#storytel-current");
  if (cur) {
    cur.textContent = s.configured
      ? (s.queued ? T("Connected — {n} position(s) waiting to sync", { n: s.queued })
                  : T("Connected"))
      : T("No account yet");
  }
  const sync = $("#storytel-sync");
  if (sync) sync.checked = !!s.sync;
  const logout = $("#btn-storytel-logout");
  if (logout) logout.hidden = !s.configured;
  const libStatus = $("#storytel-lib-status");
  if (libStatus && s.configured) {
    libStatus.textContent = T("Tap “Show my audiobooks” to pick what goes on the box.");
  }
  renderStorytelManaged();
}

/* The box's own page: with or without a vibb server (AM-186). GET /server
   is the link's state (never its key); the address is the settings key
   server_url; unlinking needs no server. */
let SERVER_LINK = null;
async function loadServerLink() {
  if (SERVER) return;
  let r;
  try { r = await api("/server"); } catch (e) { return; }
  SERVER_LINK = r;
  renderServerLink();
}
function renderServerLink() {
  const r = SERVER_LINK;
  if (!r) return;
  const st = $("#server-state");
  if (r.linked) {
    st.textContent = r.last_ok
      ? T("Linked · last contact {ago}", { ago: ago(r.last_ok) })
      : T("Linked · no contact yet");
  } else {
    st.textContent = r.url ? T("Not linked") : T("Not in use: the box runs on its own");
  }
  const url = $("#server-url");
  if (document.activeElement !== url) url.value = r.url || "";
  url.disabled = !!r.linked;
  $("#server-form").hidden = !!r.linked;
  $("#server-how").hidden = !!r.linked || !r.url;
  const pwa = typeof r.pwa === "string" && /^https?:\/\//i.test(r.pwa) ? r.pwa : "";
  const a = $("#server-pwa");
  a.hidden = !r.linked || !pwa;
  if (pwa) a.href = pwa;
  $("#btn-server-unlink").hidden = !r.linked;
  if (!r.linked) $("#server-unlink-ask").hidden = true;
}
$("#server-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const v = $("#server-url").value.trim();
  try {
    await api("/settings", { method: "PUT", body: { server_url: v } });
    toast(v ? T("Server address saved") : T("Server address removed"));
    loadServerLink();
  } catch (e) { toast(e.message, 6000); }
});
$("#btn-server-unlink").addEventListener("click", () => {
  $("#server-unlink-ask").hidden = false;
  $("#btn-server-unlink").hidden = true;
});
$("#btn-server-unlink-no").addEventListener("click", () => {
  $("#server-unlink-ask").hidden = true;
  $("#btn-server-unlink").hidden = false;
});
$("#btn-server-unlink-yes").addEventListener("click", async () => {
  try {
    SERVER_LINK = await api("/server/unlink", { method: "POST", body: {} });
    toast(T("Unlinked: the box runs on its own"));
    renderServerLink();
    showManaged(null);
    loadLibrary();
  } catch (e) { toast(e.message, 6000); }
});

/* a linked box's own page: its Storytel login is the server's (the box's
   Storytel routes answer 409 managed-by-server), so no form here */
function renderStorytelManaged() {
  if (SERVER) return;
  const managed = !!MANAGED;
  $("#storytel-form").hidden = managed;
  $("#storytel-more").hidden = managed;
  if (managed) {
    $("#btn-storytel-logout").hidden = true;
    $("#storytel-current").textContent = T("The login is kept on the server");
  }
}

// The Spotify engine's own state (soloistd: needs-key | needs-pair |
// expired | bad-key | audio-unbound | offline | ok). The key form only
// exists for the soloist engine — go-librespot boxes never show it.
const SPOTIFY_STATE_TEXT = {
  "needs-key": N("Needs a Soloist API key — paste it below."),
  "bad-key": N("Spotify rejected the API key — paste a new one."),
  "needs-pair": N("Key saved. Pick the box under Devices in the Spotify app to pair."),
  "expired": N("Spotify's build has expired — the box is fetching a new one."),
  "audio-unbound": N("Spotify could not bind its audio output — check the audio stack."),
  "offline": N("No internet — Spotify reconnects when it's back."),
};
function renderSpotifyState(state) {
  const p = $("#spotify-state");
  if (!p) return;
  const text = SPOTIFY_STATE_TEXT[state];
  p.hidden = !text;
  p.textContent = text ? T(text) : "";
  // The key form shows for the soloist engine only: it is the one that
  // reports the key states. Remembered, so a green 'ok' keeps it reachable.
  if (state && state !== "ok" && state !== "offline") p.dataset.soloist = "1";
  // AM-175: the form lives behind "Advanced" — there on every Soloist
  // box (the engine's name from /status says so too, not only a key
  // state seen since the page loaded), and opened by itself when the
  // engine is asking for a key.
  const show = p.dataset.soloist === "1" || soloistBox;
  const adv = $("#soloist-advanced");
  if (adv) {
    adv.hidden = !show;
    if (state === "needs-key" || state === "bad-key") adv.open = true;
  }
  if ($("#soloist-pair")) $("#soloist-pair").hidden = state !== "needs-pair";
  // AM-163: on a Soloist box the button is always there — it installs
  // the newer version the rows above it show (or fetches the newest)
  if ($("#soloist-update")) {
    $("#soloist-update").hidden = state !== "expired" && !soloistBox;
  }
}

/* AM-163: which Soloist the box runs, how long that build lasts, and the
   newer one the box has fetched and is keeping ready (GET /soloist/update).
   The box never installs that one by itself before the old build is
   getting old — the button does. Plain rows in the Spotify card, on a
   Soloist box only. */
let soloistBox = false;
const soloistVer = (s) => {
  const m = /\d+(?:\.\d+)+/.exec(String(s || ""));
  return m ? m[0] : "";
};

function renderSoloistEngine(engine) {
  const now = engine === "soloist";
  if (now === soloistBox) return;
  soloistBox = now;
  loadSoloistUpdate();
}

async function loadSoloistUpdate() {
  const put = (sel, text, dim) => {
    const p = $(sel);
    if (!p) return;
    p.hidden = !text;
    p.textContent = text || "";
    if (dim !== undefined) p.className = dim ? "dim small" : "small";
  };
  let u = null;
  if (soloistBox) {
    try {
      u = await api("/soloist/update");
    } catch (e) { /* an older daemon has no such endpoint */ }
  }
  if (!u) {
    ["#soloist-version", "#soloist-available", "#soloist-rejected", "#soloist-asked"]
      .forEach((sel) => put(sel, ""));
    return;
  }
  const inst = u.installed || {}, av = u.available;
  const v = soloistVer(inst.version), d = inst.days_left;
  put("#soloist-version", !v ? ""
    : d == null ? `Soloist ${v}`
    : d <= 0 ? T("Soloist {version} · expired", { version: v })
    : d === 1 ? T("Soloist {version} · 1 day left", { version: v })
    : T("Soloist {version} · {days} days left", { version: v, days: d }));
  /* a new VERSION is news; a rebuild of the same one (Spotify makes one
     about daily) is said quietly */
  const nv = av && av.newer ? soloistVer(av.version) : "";
  const build = !!av && av.kind === "build";
  put("#soloist-available", !nv ? ""
    : build ? T("Newer build of the same version: {version}", { version: nv })
    : T("New version downloaded: {version}", { version: nv }), build);
  put("#soloist-asked", u.asked ? T("Installs when the box is not playing") : "");
  /* a build the box tried and gave up on, since the one it runs now went in */
  const rej = Array.isArray(u.rejected) ? u.rejected : [];
  const last = rej.length ? rej[rej.length - 1] : null;
  const bad = last && typeof last === "object" ? soloistVer(last.version) : "";
  put("#soloist-rejected",
    bad && v && bad !== v && last.at >= (inst.installed_at || 0)
      ? T("{bad} did not work on this box — went back to {good} ({date})",
          { bad, good: v, date: new Date(last.at * 1000).toLocaleDateString() })
      : "");
}

// "Spotify sound quality" steers go-librespot only. Under Soloist the
// quality is the Spotify ACCOUNT's download quality, set in the Spotify
// app — so there the select is greyed and a note says where the real
// choice is (AM-154). The select is disabled in the HTML and opened here
// only once /status has answered for an engine that is not soloist, so
// no tap gets through before the engine is known. A daemon too old to
// name its engine is go-librespot-era: the control works as it always did.
function renderBitrateEngine(engine) {
  const sel = $("#set-bitrate");
  if (!sel) return;
  const soloist = engine === "soloist";
  sel.disabled = soloist;
  if ($("#bitrate-note")) $("#bitrate-note").hidden = soloist;
  if ($("#bitrate-note-soloist")) $("#bitrate-note-soloist").hidden = !soloist;
}

if ($("#btn-soloist-update")) {
  $("#btn-soloist-update").addEventListener("click", async () => {
    try {
      const r = await api("/soloist/update", { method: "POST" });
      toast(r.kicked ? T("Fetching the new Spotify build…") : T("Already fetching — give it a minute"), 6000);
      loadSoloistUpdate();
      setTimeout(loadSoloistUpdate, 8000);
    } catch (e) { toast(e.message, 8000); }
  });
}

if ($("#btn-soloist-pair")) {
  $("#btn-soloist-pair").addEventListener("click", async () => {
    try {
      await api("/soloist/pair", { method: "POST" });
      toast(T("Open the Spotify app on this Wi-Fi and pick the box under Devices"), 10000);
    } catch (e) { toast(e.message, 8000); }
  });
}

if ($("#soloist-key-form")) {
  $("#soloist-key-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const key = $("#soloist-key").value.trim();
    if (!key) { toast(T("Paste the API key first")); return; }
    /* Shown ONCE, locally, before it leaves the phone: the box stores it
       0600 and never sends it back over the LAN (the backup page's rule). */
    if (!confirm(T("Save this key in your password manager now:") + "\n\n  " + key
                 + "\n\n" + T("The box keeps it but never shows it again. Use this key?"))) return;
    try {
      await api("/soloist/configure", { method: "POST", body: { api_key: key } });
      $("#soloist-key").value = "";
      toast(T("Key saved — Spotify engine restarting"));
    } catch (e) { toast(e.message, 8000); }
  });
  $("#btn-soloist-key-forget").addEventListener("click", async () => {
    if (!confirm(T("Forget the Soloist API key? Spotify stops until a new one is saved."))) return;
    try {
      await api("/soloist/configure", { method: "POST", body: { api_key: "" } });
      toast(T("Key forgotten"));
    } catch (e) { toast(e.message, 8000); }
  });
}

if ($("#storytel-form")) {
  $("#storytel-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const email = $("#storytel-email").value.trim();
    const password = $("#storytel-password").value;
    if (!email || !password) { toast(T("E-mail and password, please")); return; }
    try {
      const r = await api("/storytel/credentials",
                          { method: "POST", body: { email, password } });
      $("#storytel-password").value = "";
      toast(T("Storytel connected — {n} series on your shelf", { n: r.series }));
      loadStorytelStatus();
    } catch (e) { toast(e.message, 8000); }
  });
}

if ($("#btn-storytel-logout")) {
  $("#btn-storytel-logout").addEventListener("click", async () => {
    if (!confirm(T("Forget the Storytel account? Downloaded books stay on the box until you remove their tiles."))) return;
    try {
      await api("/storytel/logout", { method: "POST" });
      toast(T("Storytel account forgotten"));
      loadStorytelStatus();
    } catch (e) { toast(e.message); }
  });
}

if ($("#storytel-sync")) {
  $("#storytel-sync").addEventListener("change", async (ev) => {
    try {
      await api("/settings",
                { method: "PUT", body: { storytel_sync: ev.target.checked ? 1 : 0 } });
      toast(ev.target.checked ? T("Positions will back up to Storytel")
                              : T("Positions stay on the box"));
    } catch (e) { toast(e.message); loadStorytelStatus(); }
  });
}

if ($("#btn-storytel-load")) {
  $("#btn-storytel-load").addEventListener("click", async () => {
    $("#btn-storytel-load").disabled = true;
    try {
      // on the server: the chosen box's downloads make the counts (AM-181)
      const r = await api(SERVER && BOX ? "/storytel/shelf?box=" + encodeURIComponent(BOX.id)
                                        : "/storytel/shelf", { method: "POST" });
      STORYTEL_SHELF = r.series || [];
      renderStorytelShelf();
    } catch (e) { toast(e.message, 8000); }
    finally { $("#btn-storytel-load").disabled = false; }
  });
}

if ($("#storytel-kids")) {
  $("#storytel-kids").addEventListener("change", renderStorytelShelf);
}

function renderStorytelShelf() {
  const box = $("#storytel-shelf");
  if (!box) return;
  box.textContent = "";
  const kidsOnly = $("#storytel-kids").checked;
  const shown = STORYTEL_SHELF.filter((g) => !kidsOnly || g.kids);
  if (!shown.length) {
    const p = document.createElement("p");
    p.className = "dim small";
    p.textContent = STORYTEL_SHELF.length
      ? T("No kids' books on the shelf — untick the filter to see all.")
      : T("Nothing on your Storytel shelf yet.");
    box.append(p);
    return;
  }
  for (const g of shown) {
    // 'in_library' = the parent picked it; 'downloaded' = books actually
    // on disk. A series can be added but not yet (or never) downloaded,
    // so the two are shown separately — checked+disabled only once it is
    // fully on the box, so a stalled download stays re-checkable.
    // Count ALL books, not just unlocked ones: isLockedContent does not
    // reliably mean inaccessible (a Premium account plays them), so the
    // download attempts every book and the server decides.
    const total = g.books.length;
    const done = g.downloaded || 0;
    const complete = g.in_library && done >= total && total > 0;
    const row = document.createElement("label");
    row.className = "entry";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.dataset.target = g.target;
    cb.checked = g.in_library;
    cb.disabled = complete;
    const info = document.createElement("div");
    info.className = "entry-info";
    const name = document.createElement("strong");
    name.textContent = g.name;
    const sub = document.createElement("small");
    let state = "";
    if (complete) state = " · " + T("on the box");
    else if (g.in_library) state = " · " + T("downloading {done}/{total}", { done, total });
    sub.textContent = T("{n} book(s)", { n: g.books.length }) + state;
    info.append(name, sub);
    row.append(cb, info);
    box.append(row);
  }
  const add = document.createElement("button");
  add.type = "button";
  add.textContent = T("Add checked to the box");
  add.addEventListener("click", addCheckedStorytel);
  box.append(add);
}

async function addCheckedStorytel() {
  const section = $("#storytel-section").value.trim() || T("Audiobooks");
  const picks = [...document.querySelectorAll("#storytel-shelf input:checked")]
    .filter((cb) => !cb.disabled)
    .map((cb) => STORYTEL_SHELF.find((g) => g.target === cb.dataset.target))
    .filter(Boolean);
  if (!picks.length) { toast(T("Check a series first")); return; }
  let added = 0;
  try {
    await saveLibrary((lib) => {
      // Dedup against the WHOLE library, not just the chosen section:
      // the server derives entry ids from the target, globally unique —
      // and a still-downloading series renders checked+enabled (so a
      // stalled download stays kickable), so it rides along in every
      // save. Section-scoped dedup let it into a second section, and
      // the server 400'd the whole save, new series included (field
      // 2026-08-16: "duplicate entry id" until Kokosbananas finished
      // downloading and its row went disabled).
      const have = new Set();
      for (const s of lib.sections)
        for (const e of s.entries) have.add(e.target);
      let sec = lib.sections.find(
        (s) => s.name.toLowerCase() === section.toLowerCase());
      if (sec && sec.spotify_user) { sec = null; }  // don't touch a follow
      if (!sec) { sec = { name: section, entries: [] }; lib.sections.push(sec); }
      added = 0;  // saveLibrary may retry the mutate on a fresh copy
      for (const g of picks) {
        if (have.has(g.target)) continue;
        sec.entries.push({ name: g.name, target: g.target,
                           order: "oldest_first", cache: -1, resume: true });
        added += 1;
      }
    });
    toast(added
      ? T("Added {n} series — downloading to the box", { n: added })
      : T("Already on the box — download nudged"));
    await loadLibrary();
    renderStorytelShelf();
  } catch (e) { toast(e.message, 6000); }
}

/* --- settings + system ---------------------------------------------------- */

/* 4c: in the server app the same rows are the chosen box's settings, kept
   on the server (GET/PUT /boxes/<id>/settings) and taken by the box the
   next time it is on; a row the box has not taken yet says "Waiting for
   <box>". The sync address (server_url) stays on the box's own page. */
const SET_ROWS = [["#set-screen", "screen_timeout_s"],
                  ["#set-brightness", "screen_brightness"],
                  ["#set-cap", "volume_cap"],
                  ["#set-idle", "idle_shutdown_min"],
                  ["#set-spotcache", "spotify_cache_gb"],
                  ["#set-bitrate", "spotify_bitrate"],
                  ["#set-resume", "resume_window_h"],
                  ["#set-kidnav", "simple_nav"],
                  ["#set-wifioff", "wifi_auto_off_min"],
                  ["#set-wifiprobe", "wifi_probe"],
                  ["#set-psbt", "wifi_ps_bt_off"]];
let SRV_SETTINGS = null;   // GET /boxes/<id>/settings for BOX

function settingsPath() {
  return SERVER ? "/boxes/" + encodeURIComponent(BOX.id) + "/settings" : "/settings";
}

async function loadSettings() {
  if (SERVER) {
    const box = BOX;
    let v = null;
    if (box) {
      try { v = await api(settingsPath()); } catch (e) { v = null; }
    }
    if (box !== BOX) return;          // another box was chosen meanwhile
    SRV_SETTINGS = v;
    renderSrvSettings();
    return;
  }
  fillSettings(await api("/settings"));
}

function renderSrvSettings() {
  if (!SERVER) return;
  const v = SRV_SETTINGS;
  const have = !!(BOX && v && v.values);
  $("#srv-settings-card").hidden = !BOX;
  document.querySelectorAll("[data-box-settings]").forEach((c) => { c.hidden = !have; });
  if (!BOX) return;
  $("#srv-settings-title").textContent = T("Settings for {box}", { box: BOX.name });
  $("#srv-settings-note").textContent = !have
    ? T("{box} has not sent its settings yet", { box: BOX.name })
    : T("{box} takes a change the next time it is on.", { box: BOX.name });
  if (!have) return;
  fillSettings(v.values);
  renderBitrateEngine(v.engine);
  const waiting = Array.isArray(v.waiting) ? v.waiting : [];
  for (const [id, key] of SET_ROWS) markWaiting(id, waiting.includes(key));
}

// until the chosen box's settings have come, the server app shows none
if (SERVER) document.querySelectorAll("[data-box-settings]").forEach((c) => { c.hidden = true; });

function markWaiting(id, on) {
  const label = $(id).closest(".set-row").querySelector(".set-label");
  let s = label.querySelector(".srv-wait");
  if (!on) { if (s) s.remove(); return; }
  if (!s) {
    s = document.createElement("small");
    s.className = "srv-wait hint";
    label.appendChild(s);
  }
  s.textContent = T("Waiting for {box}", { box: BOX.name });
}

function fillSettings(s) {
  $("#set-screen").value = String(s.screen_timeout_s);
  $("#set-brightness").value = String(s.screen_brightness);
  $("#set-cap").value = String(s.volume_cap);
  $("#set-idle").value = String(s.idle_shutdown_min);
  $("#set-spotcache").value = String(s.spotify_cache_gb);
  $("#set-bitrate").value = String(s.spotify_bitrate || 160);
  $("#set-resume").value = String(s.resume_window_h);
  $("#set-kidnav").value = String(s.simple_nav || 0);
  $("#set-wifioff").value = String(s.wifi_auto_off_min);
  $("#set-wifiprobe").value = String(s.wifi_probe);
  $("#set-psbt").value = String(s.wifi_ps_bt_off || 0);
}

for (const [id, key] of SET_ROWS) {
  $(id).addEventListener("change", async () => {
    // a greyed control saves nothing: its stored value stays as it was
    if ($(id).disabled) return;
    if (SERVER && !BOX) return;
    const box = BOX;
    try {
      const r = await api(settingsPath(), { method: "PUT",
        body: { [key]: Number($(id).value) } });
      if (SERVER) {
        if (box !== BOX) return;
        SRV_SETTINGS = r;
        renderSrvSettings();
        toast((r.waiting || []).includes(key)
          ? T("Saved — {box} takes it the next time it is on", { box: box.name })
          : T("Saved"));
      } else {
        toast(T("Saved"));
      }
    } catch (e) { toast(e.message); }
  });
}

function fmtBytes(n) {
  if (n == null) return "–";
  for (const u of ["B", "kB", "MB", "GB"]) {
    if (n < 1024) return `${n.toFixed(0)} ${u}`;
    n /= 1024;
  }
  return `${n.toFixed(1)} TB`;
}

async function loadSystem() {
  const sys = await api("/system");
  noteLinked(sys);
  // keep the header pill in sync — otherwise it shows a reading up to
  // 60s older than the settings row and the two disagree
  renderBatteryPill(sys);
  const rows = [];
  rows.push([T("Battery"), sys.battery == null ? T("unknown")
    : `${Math.round(sys.battery)}%${sys.plugged ? ` (${T("charging")})` : ""}`]);
  if (sys.battery_v != null) {
    rows.push([T("Battery voltage"), `${sys.battery_v.toFixed(2)} V`]);
  }
  if (sys.battery_i != null) {
    /* PiSugar signs the current by direction; the plugged flag names it
       so the row reads as a rate, not a mystery sign */
    rows.push([sys.plugged ? T("Charge current") : T("Power draw"),
      `${Math.abs(sys.battery_i).toFixed(2)} A`]);
  }
  if (sys.on_battery_s != null) {
    const h = Math.floor(sys.on_battery_s / 3600);
    const m = Math.floor((sys.on_battery_s % 3600) / 60);
    rows.push([T("On battery"), h ? T("{h} h {m} min", { h, m }) : `${m} min`]);
  }
  try {
    /* AM-153: the box's own ledger of what each charge lasted — the only
       battery measurement there is (the PiSugar has no current sensor) */
    const bl = await api("/battery/ledger");
    const hist = bl.history || [];
    rows.push(...chargeRows(bl.current, hist[hist.length - 1]));
  } catch (e) { /* an older daemon has no such endpoint */ }
  if (sys.disk) {
    rows.push([T("SD card free"), T("{free} of {total}",
      { free: fmtBytes(sys.disk.free), total: fmtBytes(sys.disk.total) })]);
  }
  for (const [k, v] of Object.entries(sys.caches || {})) {
    rows.push([k === "podcasts" ? T("Podcast cache") : T("Spotify cache"), fmtBytes(v)]);
  }
  rows.push(["Wi-Fi", sys.wifi.enabled ? (sys.wifi.ssid || T("on (not connected)")) : T("off")]);
  rows.push(["IP", sys.wifi.ip || "–"]);
  if (sys.cpu_temp != null) rows.push([T("CPU temp"), `${sys.cpu_temp}°C`]);
  try {
    /* AM-149: the box's own count of Bluetooth controller crashes, against
       the hours of audio it has played over Bluetooth */
    const bc = await api("/bt/crashes");
    if (!bc.disabled) {
      const last = bc.events[bc.events.length - 1];
      rows.push(...btCrashRows(bc.count, bc.bt_play_s, last && last.at));
    }
  } catch (e) { /* an older daemon has no such endpoint */ }
  $("#spotify-current").textContent = sys.spotify_open
    ? (sys.spotify_user
        ? T("Open for login as {user} — locking shortly…", { user: sys.spotify_user })
        : T("Open — pick the box under Devices in the Spotify app"))
    : (sys.spotify_user
        ? T("Locked to {user} — no one else can take the box", { user: sys.spotify_user })
        : T("Not logged in — tap Switch account to open for login"));
  rows.push([T("Box"), sys.hostname]);
  const dl = $("#sysinfo");
  dl.textContent = "";
  for (const [k, v] of rows) {
    const dt = document.createElement("dt"); dt.textContent = k;
    const dd = document.createElement("dd"); dd.textContent = v;
    dl.append(dt, dd);
  }
  $("#btn-wifi").textContent = sys.wifi.enabled ? T("Turn Wi-Fi off") : T("Turn Wi-Fi on");
  $("#btn-wifi").dataset.enabled = sys.wifi.enabled ? "1" : "";
  $("#wifi-current").textContent = sys.wifi.hotspot
    ? T("Setup hotspot active: {ssid}", { ssid: sys.wifi.hotspot_ssid })
    : sys.wifi.enabled
      ? (sys.wifi.ssid ? T("Connected to {ssid} ({ip})",
                           { ssid: sys.wifi.ssid, ip: sys.wifi.ip || T("no IP") })
                       : T("On — not connected to any network"))
      : T("Wi-Fi is off");
  $("#btn-hotspot").textContent = sys.wifi.hotspot
    ? T("Stop hotspot") : T("Setup hotspot");
  $("#btn-hotspot").dataset.on = sys.wifi.hotspot ? "1" : "";
}

$("#btn-hotspot").addEventListener("click", async () => {
  const enable = !$("#btn-hotspot").dataset.on;
  if (enable && !confirm(
    T("Start the setup hotspot? The box LEAVES the current network — connect your phone to the hotspot (see the name/password in the next toast) to reach this page again."))) return;
  try {
    const r = await api("/wifi/hotspot", { method: "POST", body: { enabled: enable } });
    toast(enable && r.ok
      ? T("Hotspot: {ssid} — password: {password}", { ssid: r.ssid, password: r.password }) : enable
        ? (r.output || T("Hotspot failed")) : T("Hotspot stopped"), 15000);
    loadSystem();
  } catch (e) {
    toast(enable
      ? T("Lost contact — the box is now the hotspot; join it and reload.")
      : e.message, 10000);
  }
});

$("#btn-wifi").addEventListener("click", async () => {
  const enable = !$("#btn-wifi").dataset.enabled;
  if (!enable && !confirm(
    T("Turn Wi-Fi off? This page loses contact with the box until Wi-Fi is back on (via the screen or a reboot)."))) return;
  try {
    await api("/system/wifi", { method: "POST", body: { enabled: enable } });
    toast(enable ? T("Wi-Fi on") : T("Wi-Fi off"));
    loadSystem();
  } catch (e) { toast(e.message); }
});

$("#wifi-add-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const ssid = $("#wifi-add-ssid").value.trim();
  const pass = $("#wifi-add-pass").value;
  if (pass && (pass.length < 8 || pass.length > 63)) {
    toast(T("WPA password must be 8-63 characters")); return;
  }
  try {
    const r = await api("/wifi/add",
      { method: "POST", body: { ssid, password: pass || undefined } });
    toast(r.output || (r.ok ? T("Saved") : T("Failed")), 6000);
    if (r.ok) { $("#wifi-add-ssid").value = ""; $("#wifi-add-pass").value = ""; }
  } catch (e) { toast(e.message); }
});

$("#btn-wifi-reconnect").addEventListener("click", async () => {
  try {
    await api("/system/wifi", { method: "POST", body: { enabled: true } });
    toast(T("Wi-Fi on — reconnecting…"));
    setTimeout(loadSystem, 4000);
  } catch (e) { toast(e.message); }
});

$("#btn-spotify-logout").addEventListener("click", async () => {
  if (!confirm(
    T("Log the box out of Spotify? Afterwards, pick the box under Devices in the Spotify app with the account you want."))) return;
  try {
    await api("/spotify/logout", { method: "POST", body: {} });
    toast(T("Logged out — pick the box in the Spotify app"), 6000);
    setTimeout(loadSystem, 4000);
  } catch (e) { toast(e.message); }
});

$("#btn-shutdown").addEventListener("click", async () => {
  if (!confirm(T("Shut down the box?"))) return;
  await api("/system/shutdown", { method: "POST", body: {} }).catch(() => {});
  toast(T("Shutting down …"), 10000);
});
$("#btn-restart").addEventListener("click", async () => {
  if (!confirm(T("Restart the box?"))) return;
  await api("/system/shutdown", { method: "POST", body: { restart: true } }).catch(() => {});
  toast(T("Restarting …"), 10000);
});

/* --- bluetooth ------------------------------------------------------------- */

async function loadBt() {
  let bt;
  try { bt = await api("/bt"); } catch (e) { return; }
  const active = bt.devices.find((d) => d.mac === bt.configured);
  $("#bt-current").textContent = bt.configured
    ? (active && active.connected
        ? T("Active: {name} (connected)", { name: active.name })
        : T("Active: {name} (not connected now)",
            { name: active ? active.name : bt.configured }))
    : T("No speaker selected yet.");
  const wrap = $("#bt-devices");
  wrap.textContent = "";
  for (const d of bt.devices) {
    const row = document.createElement("div");
    row.className = "entry";
    const info = document.createElement("div");
    info.className = "entry-info";
    const name = document.createElement("strong");
    name.textContent = d.name + (d.connected ? " ●" : "");
    // audio === false is a gamepad/phone/keyboard, not a speaker. It
    // still belongs in the list (you must be able to unpair it), but
    // offering "Connect" would route audio into a controller — the
    // configured-output file and asound.conf would both point at it
    // (field 2026-08-04: a paired Pro Controller showed up here as a
    // connectable speaker).
    const isSpeaker = d.audio !== false;
    const mac = document.createElement("small");
    mac.textContent = d.mac + (d.paired ? " · " + T("paired") : "")
      + (isSpeaker ? "" : " · " + T("not a speaker"));
    info.append(name, mac);
    row.append(info);

    if (isSpeaker) {
      const isActive = d.connected && d.mac === bt.configured;
      const use = document.createElement("button");
      use.textContent = isActive ? T("Active") : T("Connect");
      use.disabled = isActive;
      use.addEventListener("click", () => btAction("/bt/connect",
        { mac: d.mac }, T("Connecting to {name} …", { name: d.name })));
      row.append(use);
    }
    if (d.connected && d.mac !== bt.configured) {
      // a device that connected on its own — hang up without forgetting
      const disc = document.createElement("button");
      disc.textContent = T("Disconnect");
      disc.addEventListener("click", () =>
        btAction("/bt/disconnect", { mac: d.mac }, T("Disconnecting …")));
      row.append(disc);
    }
    const rename = document.createElement("button");
    rename.textContent = T("Rename");
    rename.addEventListener("click", () => {
      const next = prompt(
        isSpeaker ? T("Name for this speaker (blank resets to the factory name):")
                  : T("Name for this device (blank resets to the factory name):"),
        d.name);
      if (next === null) return;             // cancelled
      btAction("/bt/rename", { mac: d.mac, name: next.trim() },
        T("Renaming …"));
    });
    row.append(rename);

    const forget = document.createElement("button");
    forget.textContent = T("Forget");
    forget.className = "danger";
    forget.addEventListener("click", () => {
      if (confirm(T("Forget “{name}”? This removes the pairing.", { name: d.name }))) {
        btAction("/bt/forget", { mac: d.mac }, T("Forgetting …"));
      }
    });
    row.append(forget);
    wrap.appendChild(row);
  }
  $("#btn-pair").disabled = bt.pairing;
  $("#btn-visible").disabled = bt.pairing;
}

async function btAction(path, body, busyMsg, busyMs = 60000) {
  toast(busyMsg, busyMs);
  try {
    const r = await api(path, { method: "POST", body });
    toast(r.ok ? "OK" : (r.output || T("Failed")).split("\n").pop(), r.ok ? 2500 : 8000);
  } catch (e) {
    toast(e.message, 6000);
  }
  loadBt();
}

$("#btn-pair").addEventListener("click", async () => {
  const btn = $("#btn-pair");
  btn.disabled = true;
  btn.textContent = T("Pairing …");
  await btAction("/bt/pair", {}, T("Scanning and pairing the nearest speaker …"));
  btn.disabled = false;
  btn.textContent = T("Pair nearest");
});

$("#btn-visible").addEventListener("click", async () => {
  const btn = $("#btn-visible");
  btn.disabled = true;
  btn.textContent = T("Visible … (~2 min)");
  const tick = setInterval(loadBt, 5000); // a new bond shows up live
  await btAction("/bt/visible", { secs: 120 },
    T("Box is visible — start the pairing from the car’s Bluetooth menu …"),
    150000);
  clearInterval(tick);
  btn.disabled = false;
  btn.textContent = T("Pair from car");
});

$("#btn-scan").addEventListener("click", async () => {
  const btn = $("#btn-scan");
  btn.disabled = true;
  btn.textContent = T("Scanning … (~25 s)");
  const wrap = $("#bt-found");
  wrap.textContent = "";
  try {
    const r = await api("/bt/scan", { method: "POST", body: {} });
    if (!r.found.length) {
      wrap.innerHTML = "<p class='dim'>" + T("No new devices found — is the speaker in pairing mode and nearby?") + "</p>";
    }
    for (const d of r.found) {
      const row = document.createElement("div");
      row.className = "entry";
      const info = document.createElement("div");
      info.className = "entry-info";
      const name = document.createElement("strong");
      name.textContent = d.name + (d.audio ? " 🔊" : "");
      const mac = document.createElement("small");
      mac.textContent = d.mac;
      info.append(name, mac);
      const pick = document.createElement("button");
      pick.textContent = T("Pair and connect");
      pick.addEventListener("click", async () => {
        wrap.textContent = "";
        await btAction("/bt/connect", { mac: d.mac },
          T("Pairing and connecting to {name} …", { name: d.name }));
      });
      row.append(info, pick);
      wrap.appendChild(row);
    }
  } catch (e) { toast(e.message, 6000); }
  btn.disabled = false;
  btn.textContent = T("Scan for new");
});

/* --- wifi join ---------------------------------------------------------------- */

function signalBars(pct) {
  return pct > 75 ? "▂▄▆█" : pct > 50 ? "▂▄▆" : pct > 25 ? "▂▄" : "▂";
}

$("#btn-wifi-scan").addEventListener("click", async () => {
  const btn = $("#btn-wifi-scan");
  btn.disabled = true;
  btn.textContent = T("Scanning …");
  const wrap = $("#wifi-list");
  wrap.textContent = "";
  try {
    const r = await api("/wifi/scan", { method: "POST", body: {} });
    if (!r.ok) {
      toast(r.output || T("Scan failed"), 6000);
    } else if (!r.networks.length) {
      wrap.innerHTML = "<p class='dim'>" + T("No networks found.") + "</p>";
    }
    for (const n of r.networks) {
      const row = document.createElement("div");
      row.className = "entry";
      const info = document.createElement("div");
      info.className = "entry-info";
      const name = document.createElement("strong");
      name.textContent = (n.in_use ? "✓ " : "") + n.ssid + (n.secured ? " 🔒" : "");
      const sub = document.createElement("small");
      sub.textContent = `${signalBars(n.signal)} ${n.signal}%` +
        (n.known ? " · " + T("saved") : "");
      info.append(name, sub);
      row.appendChild(info);
      if (!n.in_use) {
        const join = document.createElement("button");
        join.textContent = n.known ? T("Connect") : T("Join");
        join.addEventListener("click", () => wifiJoin(n));
        row.appendChild(join);
        if (n.known) {
          const forget = document.createElement("button");
          forget.textContent = T("Forget");
          forget.className = "danger";
          forget.addEventListener("click", async () => {
            if (!confirm(T("Forget the saved network “{ssid}”?", { ssid: n.ssid }))) return;
            await api("/wifi/forget", { method: "POST", body: { ssid: n.ssid } })
              .then((res) => toast(res.ok ? T("Forgotten") : res.output, 4000))
              .catch((e) => toast(e.message));
          });
          row.appendChild(forget);
        }
      }
      wrap.appendChild(row);
    }
  } catch (e) { toast(e.message, 6000); }
  btn.disabled = false;
  btn.textContent = T("Scan for networks");
});

async function wifiJoin(n) {
  let password;
  if (n.secured && !n.known) {
    password = prompt(T("Password for “{ssid}”:", { ssid: n.ssid }));
    if (!password) return;
  }
  toast(T("Joining {ssid} … the box may move networks (reconnect your phone if this page stops responding)",
          { ssid: n.ssid }), 60000);
  try {
    const r = await api("/wifi/connect",
      { method: "POST", body: { ssid: n.ssid, password } });
    toast(r.ok ? T("Connected to {ssid} ({ip})", { ssid: r.ssid, ip: r.ip || T("getting IP …") })
               : (r.output || T("Failed")).split("\n").pop(), r.ok ? 4000 : 8000);
    loadSystem();
  } catch (e) {
    toast(T("Lost contact — if the box joined the new network, reconnect your phone to it and reload."), 10000);
  }
}

/* --- header battery pill ---------------------------------------------------- */

function renderBatteryPill(sys) {
  const b = $("#battery");
  if (sys.battery == null) {
    b.textContent = "–";
    b.classList.remove("low");
  } else {
    b.textContent = `${Math.round(sys.battery)}%${sys.plugged ? " ⚡" : ""}`;
    b.classList.toggle("low", !sys.plugged && sys.battery <= 15);
  }
}

async function pollBattery() {
  try {
    const sys = await api("/system");
    renderBatteryPill(sys);
    noteLinked(sys);
  } catch (e) { /* box offline */ }
}
/* the box's page: linked or not decides what the library and the Storytel
   card offer; GET /library says how (`managed`), so ask it when GET
   /system's `server_linked` and what this page knows disagree (AM-185) */
function noteLinked(sys) {
  if (!SERVER && typeof sys.server_linked === "boolean"
      && sys.server_linked !== !!MANAGED) loadLibrary().catch(() => {});
}

/* --- the server's phone app (AM-181) -----------------------------------------
   Several boxes, one shared library. GET /boxes lists the linked boxes
   and the ones waiting to be; the picker above every tab chooses which
   one the tabs are about, and the choice stays on this phone. Ticks say
   which entries of the shared library each box has. */
const BOX_KEY = "vibb.server.box";
let CHOOSE_NEW = null;    // ids known before an approval: the new one gets chosen

const cap = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);
function ago(t) {
  if (typeof t !== "number" || !t) return "";
  const s = Math.max(0, Date.now() / 1000 - t);
  if (s < 90) return T("just now");
  if (s < 3600) return T("{n} min ago", { n: Math.round(s / 60) });
  if (s < 36 * 3600) return T("{n} h ago", { n: Math.round(s / 3600) });
  if (s < 14 * 86400) return T("{n} days ago", { n: Math.round(s / 86400) });
  return new Date(t * 1000).toLocaleDateString();
}
function seenWords(b) {
  if (b.online) return T("online");
  return b.last_seen ? T("last seen {ago}", { ago: ago(b.last_seen) }) : T("not seen yet");
}
function boxBattery(b) {   // {pct, charging} as the box reports it (or a bare number)
  const v = b.battery;
  const pct = v == null ? null : typeof v === "number" ? v : v.pct;
  if (typeof pct !== "number") return null;
  return { battery: pct, plugged: !!(v && v.charging) };
}
/* The box's own page, at the name its report gives (<name>.local). Only
   reachable on the same Wi-Fi — which is what the buttons say. */
function boxUrl(b) {
  const h = b ? String(b.host || "") : "";
  return /^[A-Za-z0-9][A-Za-z0-9.-]*$/.test(h) ? `http://${h}:3679/` : "";
}
/* an entry of the shared library the chosen box does not have */
function offBox(e) {
  return !!(SERVER && BOX && TICKS && !(TICKS[BOX.id] || []).includes(e.id));
}

async function loadTicks() {
  try { TICKS = await api("/ticks"); } catch (e) { TICKS = null; throw e; }
}

async function loadBoxes() {
  let r;
  try { r = await api("/boxes"); } catch (e) { return; }
  BOXES = Array.isArray(r.boxes) ? r.boxes : [];
  PENDING = Array.isArray(r.pending) ? r.pending : [];
  const before = BOX ? BOX.id : null;
  if (CHOOSE_NEW) {   // just approved: the box that was not there before
    const fresh = BOXES.find((b) => !CHOOSE_NEW.has(b.id));
    if (fresh) { storeSet(BOX_KEY, fresh.id); CHOOSE_NEW = null; }
  }
  const want = storeGet(BOX_KEY);
  BOX = BOXES.find((b) => b.id === want) || BOXES[0] || null;
  renderBoxes();
  if ((BOX ? BOX.id : null) !== before) refreshForBox();
  loadNews();   // "Nytt" rides on this refresh: no loop of its own
}

function chooseBox(id) {
  storeSet(BOX_KEY, id);
  const b = BOXES.find((x) => x.id === id);
  if (!b || (BOX && BOX.id === id)) return;
  BOX = b;
  renderBoxes();
  refreshForBox();
}

function refreshForBox() {
  LIVE = null;                 // the card starts over for this box
  LIVE_MEMO.p = null;
  renderStatus({});
  renderRemote();
  if (playerWatched()) pollStatus();
  loadLibrary().catch(() => {});
  if (!$("#tab-settings").hidden) {             // asked where it is shown
    loadWifi();
    loadSettings();
  }
  const own = document.querySelector('#add-sheet [data-pane="own"]');
  if (own && !own.hidden) loadMedia();
}

function renderBoxes() {
  if (!SERVER) return;
  renderPicker();
  renderServerPlayer();
  renderBoxesCard();
  renderAttention();
  renderUploadLink();
  const bat = BOX && boxBattery(BOX);
  renderBatteryPill(bat || { battery: null });
}

function renderPicker() {
  const wrap = $("#box-picker");
  wrap.textContent = "";
  if (!BOXES.length) {
    // nothing linked yet: how to link one, wherever the parent looks
    const card = document.createElement("div");
    card.className = "card box-empty";
    const h = document.createElement("p");
    const strong = document.createElement("strong");
    strong.textContent = T("No box is linked yet");
    h.appendChild(strong);
    const how = document.createElement("p");
    how.className = "dim small";
    how.textContent = T("On the box: Settings → Link server. Scan the QR code it shows with this phone and approve.");
    card.append(h, how);
    if (PENDING.length) {
      const wait = document.createElement("p");
      wait.className = "small";
      wait.textContent = PENDING.length === 1
        ? T("One box is waiting to be approved — scan the QR code on its screen.")
        : T("{n} boxes are waiting to be approved — scan the QR code on each screen.",
            { n: PENDING.length });
      card.appendChild(wait);
    }
    wrap.appendChild(card);
    return;
  }
  const chips = document.createElement("div");
  chips.className = "box-chips";
  chips.setAttribute("role", "group");
  chips.setAttribute("aria-label", T("Box"));
  for (const b of BOXES) {
    const c = document.createElement("button");
    c.type = "button";
    c.className = "box-chip";
    c.setAttribute("aria-pressed", String(!!BOX && b.id === BOX.id));
    const dot = document.createElement("span");
    dot.className = b.online ? "dot on" : "dot";
    const nm = document.createElement("span");
    nm.textContent = b.name;
    c.append(dot, nm);
    c.addEventListener("click", () => chooseBox(b.id));
    chips.appendChild(c);
  }
  const seen = document.createElement("p");
  seen.className = "box-seen";
  const bat = boxBattery(BOX);
  seen.textContent = cap(seenWords(BOX))
    + (bat ? ` · ${Math.round(bat.battery)}%${bat.plugged ? " ⚡" : ""}` : "");
  wrap.append(chips, seen);
}

/* name: value rows about a box (its card on the player tab, its sheet) */
/* AM-153 and AM-149 in rows: what this charge and the last one lasted,
   and the Bluetooth crashes against the hours of Bluetooth audio. The
   box's own card (from /battery/ledger and /bt/crashes) and a box's facts
   in server mode (its report's `stats`) say them the same way. */
function chargeDur(s) {
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? T("{h} h {m} min", { h, m }) : `${m} min`;
}
function chargeRows(cur, last) {
  const span = (a, b) => (a == null || b == null) ? ""
    : `, ${Math.round(a)} → ${Math.round(b)} %`;
  const rows = [];
  if (cur && typeof cur.on_s === "number") {
    rows.push([T("This charge"),
      T("{t} on", { t: chargeDur(cur.on_s) }) + span(cur.start_pct, cur.last_pct)]);
  }
  if (last && typeof last.on_s === "number") {
    /* what it went to: the playing kinds that got a minute or more */
    const lby = last.by || {};
    const by = [["bt", "Bluetooth"], ["local", T("Built-in")], ["sonos", "Sonos"]]
      .filter(([k]) => lby[k] >= 60)
      .map(([k, name]) => `${name} ${chargeDur(lby[k])}`);
    rows.push([T("Last charge"), chargeDur(last.on_s)
      + (by.length ? ` (${by.join(", ")})` : "")
      + span(last.start_pct, last.end_pct)]);
  }
  return rows;
}
function btCrashRows(count, playS, lastAt) {
  if (typeof count !== "number" || typeof playS !== "number") return [];
  const h = Math.round(playS / 360) / 10;
  const rows = [[T("Bluetooth crashes"), T("{n} in {h} h of Bluetooth", { n: count, h })]];
  if (count && typeof lastAt === "number") {
    rows.push([T("Last crash"), new Date(lastAt * 1000).toLocaleString()]);
  }
  return rows;
}

function boxFacts(b, dl) {
  dl.textContent = "";
  const rows = [];
  const st = b.stats || {};
  const bat = boxBattery(b);
  if (bat) {
    rows.push([T("Battery"), `${Math.round(bat.battery)}%`
      + (bat.plugged ? ` (${T("charging")})` : "")]);
  }
  if (st.charge) rows.push(...chargeRows(st.charge.current, st.charge.last));
  if (b.disk && typeof b.disk.free === "number") {
    rows.push([T("SD card free"), T("{free} of {total}",
      { free: fmtBytes(b.disk.free), total: fmtBytes(b.disk.total) })]);
  }
  if (st.bt) rows.push(...btCrashRows(st.bt.count, st.bt.bt_play_s, st.bt.last_at));
  // copies kept for entries taken off this box (hidden, still on its card)
  const kept = b.retained;
  if (kept && kept.count > 0 && typeof kept.bytes === "number") {
    const size = fmtBytes(kept.bytes);
    rows.push([T("Hidden copies"), kept.count === 1
      ? T("1 entry · {size}", { size })
      : T("{n} entries · {size}", { n: kept.count, size })]);
  }
  // phase 5: its bookmark files kept here, and when the newest came
  const bm = b.bookmarks;
  if (bm && bm.count > 0) {
    rows.push([T("Bookmarks"), T("{n}, last saved {ago}", { n: bm.count, ago: ago(bm.at) })]);
  }
  if (b.host) rows.push([T("Address"), b.host]);
  // "<hash> (<branch>)" as install.sh recorded it (AM-187)
  if (b.sw) rows.push([T("Version"), String(b.sw).slice(0, 72)]);
  for (const [k, v] of rows) {
    const dt = document.createElement("dt"); dt.textContent = k;
    const dd = document.createElement("dd"); dd.textContent = v;
    dl.append(dt, dd);
  }
}

/* Player tab: the chosen box's header above the player card (which is
   steered through the server, phase 4b); the button opens the box's own
   page on the same Wi-Fi, at full quality. */
function renderServerPlayer() {
  const card = $("#srv-player");
  card.hidden = !BOX;
  if (!BOX) return;
  $("#srv-dot").className = BOX.online ? "dot on" : "dot";
  $("#srv-name").textContent = BOX.name;
  $("#srv-seen").textContent = cap(seenWords(BOX));
  boxFacts(BOX, $("#srv-facts"));
  const url = boxUrl(BOX);
  $("#srv-open").hidden = !url;
  if (url) $("#srv-open").href = url;
}

function renderUploadLink() {
  const a = $("#up-box-link");
  const url = boxUrl(BOX);
  a.hidden = !url;
  if (url) a.href = url;
}

function renderAsOf(t) {
  const p = $("#lib-asof");
  p.hidden = !BOX;
  if (!BOX) return;
  p.textContent = typeof t === "number" && t
    ? T("Status from {box} · last seen {ago}", { box: BOX.name, ago: ago(t) })
    : T("{box} has not said yet what is on it", { box: BOX.name });
}

/* Settings: the boxes waiting to be linked, then the linked ones. A
   waiting box is approved with the secret only its QR code carries, so
   from this list it can only be turned away — unless this page was
   opened from that very QR code. */
function renderBoxesCard() {
  const pend = $("#boxes-pending"), list = $("#boxes-list");
  pend.textContent = "";
  list.textContent = "";
  $("#boxes-card").hidden = !BOXES.length && !PENDING.length;
  for (const p of PENDING) {
    const row = document.createElement("div");
    row.className = "box-row pending-row";
    const info = document.createElement("span");
    info.className = "lib-info";
    const name = document.createElement("strong");
    name.textContent = p.name || "?";
    const sub = document.createElement("small");
    sub.textContent = [p.host, T("asked {ago}", { ago: ago(p.asked_at) })]
      .filter(Boolean).join(" · ");
    info.append(name, sub);
    const scanned = LINK_OFFER && LINK_OFFER.pair_id === p.pair_id;
    if (!scanned) {
      const hint = document.createElement("small");
      hint.className = "hint";
      hint.textContent = T("Scan the QR code on the box to approve");
      info.appendChild(hint);
    }
    row.appendChild(info);
    if (scanned) {
      const ok = document.createElement("button");
      ok.type = "button";
      ok.className = "primary";
      ok.textContent = T("Approve");
      ok.addEventListener("click", () => openApproval(LINK_OFFER));
      row.appendChild(ok);
    }
    const no = document.createElement("button");
    no.type = "button";
    no.className = "danger";
    no.textContent = T("Deny");
    no.addEventListener("click", () => denyPair(p));
    row.appendChild(no);
    pend.appendChild(row);
  }
  for (const b of BOXES) {
    const row = document.createElement("button");
    row.type = "button";
    row.className = "box-row";
    const dot = document.createElement("span");
    dot.className = b.online ? "dot on" : "dot";
    const info = document.createElement("span");
    info.className = "lib-info";
    const name = document.createElement("strong");
    name.textContent = b.name;
    const sub = document.createElement("small");
    const bat = boxBattery(b);
    sub.textContent = [cap(seenWords(b)), bat ? `${Math.round(bat.battery)}%` : ""]
      .filter(Boolean).join(" · ");
    info.append(name, sub);
    const go = document.createElement("span");
    go.className = "go";
    go.innerHTML = GLYPH.chevron;
    row.append(dot, info, go);
    row.addEventListener("click", () => openBox(b));
    list.appendChild(row);
  }
}

/* --- Wi-Fi in advance (AM-188) ---------------------------------------------
   The chosen box's networks as its last report named them, and what waits
   for it here. A network added here waits on the server until each box
   saves it at its next contact; its password never comes back to this
   page. Taking one off a box is a live action (phase 4), not here. */
let SRV_WIFI = null;   // GET /wifi?box= for BOX

async function loadWifi() {
  if (!SERVER) return;
  const box = BOX;
  let w = null;
  if (box) {
    try { w = await api("/wifi?box=" + encodeURIComponent(box.id)); }
    catch (e) { w = null; }
  }
  if (box !== BOX) return;            // another box was chosen meanwhile
  SRV_WIFI = w;
  renderWifi();
}

function wifiRow(name, note, cls) {
  const row = document.createElement("div");
  row.className = "box-row net-row";
  const info = document.createElement("span");
  info.className = "lib-info";
  const n = document.createElement("strong");
  n.textContent = name;
  info.appendChild(n);
  if (note) {
    const s = document.createElement("small");
    s.textContent = note;
    if (cls) s.className = cls;
    info.appendChild(s);
  }
  row.appendChild(info);
  return row;
}

function renderWifi() {
  if (!SERVER) return;
  const card = $("#srv-wifi-card");
  card.hidden = !BOX;
  if (!BOX) return;
  const w = SRV_WIFI || {};
  const known = Array.isArray(w.saved) ? w.saved : null;
  $("#srv-wifi-known").textContent = known
    ? T("Networks {box} knows", { box: BOX.name })
    : T("{box} has not said yet which networks it knows", { box: BOX.name });
  const list = $("#srv-wifi-list");
  list.textContent = "";
  for (const name of known || []) {
    list.appendChild(wifiRow(name, name === w.current ? T("connected now") : "", ""));
  }
  for (const p of Array.isArray(w.pending) ? w.pending : []) {
    const failed = p.state === "failed";
    const row = wifiRow(p.ssid, failed
      ? T("Not saved on {box}", { box: BOX.name })
      : T("Waiting for {box}", { box: BOX.name }), failed ? "trouble" : "hint");
    const x = document.createElement("button");
    x.type = "button";
    x.className = "round quiet";
    x.textContent = "✕";
    x.title = T("Remove");
    x.addEventListener("click", () => removeWifi(p));
    row.appendChild(x);
    list.appendChild(row);
  }
  renderAddBoxes($("#srv-wifi-boxes"));
}

async function removeWifi(p) {
  try {
    await api("/wifi/" + encodeURIComponent(p.id) + "/remove",
              { method: "POST", body: {} });
  } catch (e) { toast(e.message); }
  loadWifi();
}

$("#srv-wifi-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const ssid = $("#srv-wifi-ssid").value.trim();
  const password = $("#srv-wifi-pass").value;
  const hidden = $("#srv-wifi-hidden").checked;
  const boxes = addBoxesChosen("#srv-wifi-boxes");
  if (password && (password.length < 8 || password.length > 63)) {
    toast(T("WPA password must be 8-63 characters")); return;
  }
  if (!boxes.length) { toast(T("Pick at least one box")); return; }
  try {
    await api("/wifi", { method: "POST", body: { ssid, password, hidden, boxes } });
    $("#srv-wifi-ssid").value = "";
    $("#srv-wifi-pass").value = "";
    $("#srv-wifi-hidden").checked = false;
    toast(T("“{name}” is saved on the server", { name: ssid }));
  } catch (e) { toast(e.message); }
  loadWifi();
});

/* --- the Soloist key, from the server (owner 2026-12-08) --------------------
   Set once here; the server keeps it and gives it to every Soloist box at
   its next contact, also boxes linked later. Write-only: GET /soloist/key
   says only whether one is set and when it changed, and per box what its
   engine said and how it took the key. Pairing stays on the box's page. */
let SRV_KEY = null;   // GET /soloist/key

async function loadSoloistKey() {
  if (!SERVER) return;
  try { SRV_KEY = await api("/soloist/key"); } catch (e) { SRV_KEY = null; }
  renderSoloistKey();
}

function keyLine(b) {
  if (b.engine && b.engine !== "soloist") return [T("Not a Soloist box — it does not need the key"), ""];
  if (b.waiting) return [T("Waiting for {box}", { box: b.name }), "hint"];
  const r = b.key ? b.key.result : "";
  if (r === "failed") return [T("Could not save the key on {box}", { box: b.name }), "trouble"];
  if (r === "own") return [T("Uses a key set on the box itself"), ""];
  const text = SPOTIFY_STATE_TEXT[b.soloist];
  if (text) return [T(text), b.soloist === "offline" ? "" : "trouble"];
  if (r === "applied") return [T("Has the key"), ""];
  return ["", ""];
}

function renderSoloistKey() {
  if (!SERVER) return;
  const k = SRV_KEY || {};
  $("#srv-soloist-state").textContent = k.set
    ? T("A key is saved on the server (changed {date})",
        { date: new Date(k.changed_at * 1000).toLocaleDateString() })
    : T("No key on the server");
  $("#btn-srv-soloist-remove").hidden = !k.set;
  const list = $("#srv-soloist-boxes");
  list.textContent = "";
  for (const b of Array.isArray(k.boxes) ? k.boxes : []) {
    const [note, cls] = keyLine(b);
    list.appendChild(wifiRow(b.name, note, cls));
  }
}

$("#srv-soloist-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const key = $("#srv-soloist-key").value.trim();
  if (!key) { toast(T("Paste the API key first")); return; }
  /* Shown ONCE, locally, before it leaves the phone: the server keeps it
     and never sends it back to this app (the box's own rule). */
  if (!confirm(T("Save this key in your password manager now:") + "\n\n  " + key
               + "\n\n" + T("The server keeps it but never shows it again. Use this key?"))) return;
  try {
    SRV_KEY = await api("/soloist/key", { method: "POST", body: { api_key: key } });
    $("#srv-soloist-key").value = "";
    toast(T("Key saved — the Soloist boxes take it the next time they are on"));
  } catch (e) { toast(e.message, 8000); }
  renderSoloistKey();
});

$("#btn-srv-soloist-remove").addEventListener("click", async () => {
  if (!confirm(T("Remove the key from the server and from the boxes that got it from here? Spotify stops on them until a new one is saved."))) return;
  try {
    SRV_KEY = await api("/soloist/key", { method: "POST", body: { api_key: "" } });
    toast(T("Key removed"));
  } catch (e) { toast(e.message, 8000); }
  renderSoloistKey();
});

/* --- what needs the parent (AM-185) ----------------------------------------
   Say nothing when all is well; one short orange line for each thing a
   parent must fix, naming the box, and a tap goes where it is fixed. One
   line per box at most. A box not seen for a week says nothing at all: away
   is normal (nobody has listened for a while - the owner, 2026-12-21), and
   what it last said is old news. `storytel` on a box is its own report's login
   state; `refused` on the server's GET /storytel/status is the server's. */
const ATTN_AWAY_S = 7 * 86400;
const ATTN_LOW_DISK = 1e9;
let SERVER_STORYTEL = null;   // the server's GET /storytel/status

function attentionLines(boxes, pending, story, now) {
  const out = [];
  if (story && story.refused) out.push({ text: T("Server: Storytel login refused"), go: "storytel" });
  for (const p of pending) {
    out.push({ text: T("{box}: waiting for approval", { box: p.name || "?" }), go: "boxes" });
  }
  for (const b of boxes) {
    const away = !b.online && typeof b.last_seen === "number" ? now - b.last_seen : 0;
    const free = b.disk && typeof b.disk.free === "number" ? b.disk.free : null;
    let text = "";
    if (away > ATTN_AWAY_S) continue;
    if (b.storytel === "refused") {
      text = T("{box}: Storytel login refused", { box: b.name });
    } else if (free !== null && free < ATTN_LOW_DISK) {
      text = T("{box}: under 1 GB free", { box: b.name });
    }
    if (text) out.push({ text, go: "box", id: b.id });
  }
  return out;
}

function renderAttention() {
  const wrap = $("#attention");
  if (!wrap) return;
  const lines = attentionLines(BOXES, PENDING, SERVER_STORYTEL, Date.now() / 1000);
  wrap.textContent = "";
  wrap.hidden = !lines.length;
  for (const l of lines) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = l.text;
    btn.addEventListener("click", () => attentionGo(l));
    wrap.appendChild(btn);
  }
}

/* to the Settings tab: the box's own sheet, the Boxes card, or Storytel */
function attentionGo(l) {
  const tab = document.querySelector('nav button[data-tab="settings"]');
  if (tab) tab.click();
  const b = l.go === "box" && BOXES.find((x) => x.id === l.id);
  if (b) { openBox(b); return; }
  const card = $(l.go === "storytel" ? "#storytel-card" : "#boxes-card");
  if (card && card.scrollIntoView) card.scrollIntoView({ block: "center" });
}

/* --- "Nytt": what is new on the boxes, and what needs the parent -----------
   GET /news (server/news.py): `problems` (live from the boxes' reports,
   gone by themselves when fixed) and `rows` (one per new episode, book or
   playlist, a chip per box that has the entry). Asked when the app loads,
   comes back into view or refreshes the boxes (loadBoxes - already on its
   round while the page is looked at) and when the sheet opens: no loop of
   its own. "Seen" belongs to this phone: {row key: what its chips said}
   when the sheet was last open. A row new or changed since gets the dot;
   the bell's badge counts those and the open problems. */
const NEWS_SEEN_KEY = "vibb.news.seen";
const NEWS_GAP_MS = 10000;      // loadBoxes may be called several times at once
const WEEKDAYS = [N("Sunday"), N("Monday"), N("Tuesday"), N("Wednesday"),
                  N("Thursday"), N("Friday"), N("Saturday")];
// chip per box state: the class and the mark. `walked` is a Spotify show
// under Soloist: the pass has been through the episode, which Soloist may
// fetch as it plays - never "downloaded" (the library line's honesty).
const NEWS_CHIP = { have: ["ok", "✓ "], wait: ["wait", "⋯ "],
                    walked: ["walked", "↓ "], unknown: ["", ""] };

function newsSig(r) {
  return [r.count, r.streamed ? "s" : ""]
    .concat((r.boxes || []).map((b) => b.id + ":" + b.state)).join("|");
}
function newsSeen() {
  try {
    const m = JSON.parse(storeGet(NEWS_SEEN_KEY) || "{}");
    return m && typeof m === "object" ? m : {};
  } catch (e) { return {}; }
}
function markNewsSeen(rows) {
  const m = {};
  for (const r of rows) m[r.key] = newsSig(r);
  storeSet(NEWS_SEEN_KEY, JSON.stringify(m));
}
function newsUnseen(rows, seen) {
  return new Set(rows.filter((r) => seen[r.key] !== newsSig(r)).map((r) => r.key));
}
function newsBadgeCount(news, seen) {
  if (!news) return 0;
  return news.problems.length + newsUnseen(news.rows, seen).size;
}
function newsIsOpen() {
  return !!NEWS_HEAD && !$("#entry-sheet").hidden
    && $("#entry-sheet-body").firstChild === NEWS_HEAD;
}

async function loadNews(force) {
  if (!SERVER) return;
  if (!force && Date.now() - NEWS_AT < NEWS_GAP_MS) return;
  NEWS_AT = Date.now();
  let r;
  try { r = await api("/news?tz=" + -new Date().getTimezoneOffset()); } catch (e) { return; }
  NEWS = { problems: Array.isArray(r.problems) ? r.problems : [],
           rows: Array.isArray(r.rows) ? r.rows : [] };
  if (newsIsOpen()) {   // looked at right now: what changed is seen, dotted
    for (const k of newsUnseen(NEWS.rows, newsSeen())) NEWS_DOTS.add(k);
    markNewsSeen(NEWS.rows);
    renderNews();
  }
  renderNewsBadge();
}

function renderNewsBadge() {
  const badge = $("#news-badge");
  if (!badge) return;
  const n = newsBadgeCount(NEWS, newsSeen());
  badge.hidden = !n;
  badge.textContent = n > 9 ? "9+" : String(n);
}

function openNews() {
  NEWS_DOTS = NEWS ? newsUnseen(NEWS.rows, newsSeen()) : new Set();
  if (NEWS) markNewsSeen(NEWS.rows);
  renderNews();
  $("#entry-sheet-body").scrollTop = 0;
  showSheet("#entry-sheet");
  renderNewsBadge();
  return loadNews(true);
}

const hhmm = (d) => String(d.getHours()).padStart(2, "0") + ":"
  + String(d.getMinutes()).padStart(2, "0");
function newsDaysAgo(ts, now) {
  const d = new Date(ts * 1000);
  const day0 = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  return Math.round((day0(now) - day0(d)) / 86400000);
}
/* the heading of a day: I dag, I går, the weekday, else the date */
function newsDay(ts, now) {
  const ago = newsDaysAgo(ts, now), d = new Date(ts * 1000);
  if (ago <= 0) return T("Today");
  if (ago === 1) return T("Yesterday");
  const label = WEEKDAYS[d.getDay()];   // marked where written
  if (ago < 7) return T(label);
  return d.toLocaleDateString(I18N && I18N.lang() === "no" ? "nb-NO" : "en-GB",
                              { day: "numeric", month: "long" });
}

function newsLine(r) {
  const n = r.count || 1, t = (r.titles || [])[0];
  let s;
  if (r.kind === "playlist") {
    s = r.user ? T("New playlist from @{user}", { user: r.user }) : T("New playlist");
  } else if (r.kind === "book") {
    s = n > 1 ? T("{n} new books", { n }) : t ? T("New book: «{title}»", { title: t })
      : T("New book");
  } else {
    s = n > 1 ? T("{n} new episodes", { n }) : t ? T("New episode: «{title}»", { title: t })
      : T("New episode");
  }
  return r.streamed ? s + " · " + T("streamed") : s;
}

function newsChips(list) {
  const wrap = document.createElement("span");
  wrap.className = "chips";
  for (const [cls, text] of list) {
    const c = document.createElement("span");
    c.className = cls ? "chip " + cls : "chip";
    c.textContent = text;
    wrap.appendChild(c);
  }
  return wrap;
}

function newsRow(o) {
  const row = document.createElement("button");
  row.type = "button";
  row.className = "lib-row" + (o.dot ? " unseen" : "") + (o.trouble ? " trouble" : "");
  const info = document.createElement("span");
  info.className = "lib-info";
  const name = document.createElement("strong");
  name.textContent = o.title;
  const line = document.createElement("small");
  line.textContent = o.line;
  info.append(name, line);
  if (o.chips.length) info.appendChild(newsChips(o.chips));
  const when = document.createElement("span");
  when.className = "when";
  when.textContent = o.when || "";
  row.append(o.cover, info, when);
  row.addEventListener("click", o.go);
  return row;
}

function newsCover(e, glyph) {
  if (e && (e.image || e.target)) return coverEl(e, false);
  const box = document.createElement("span");
  box.className = "cover";
  box.innerHTML = glyph;
  return box;
}

/* the entry's own sheet, in the library (the row's tap) */
async function newsOpenEntry(id) {
  const tab = document.querySelector('nav button[data-tab="library"]');
  if (tab) tab.click();
  const find = () => {
    for (const s of LIB.sections) for (const e of s.entries) if (e.id === id) return [e, s];
    return null;
  };
  let hit = find();
  if (!hit) {
    try { await loadLibrary(); } catch (e) { /* not reachable */ }
    hit = find();
  }
  if (!hit) { closeSheets(); return; }
  openEntry(hit[0], hit[1]);
  $("#entry-sheet-body").scrollTop = 0;   // the news list may have been scrolled
}

function problemRow(p) {
  const chips = (p.boxes || []).map((b) => ["bad", "! " + b.name]);
  if (p.kind === "storytel") {
    return newsRow({ trouble: true, chips, title: "Storytel",
      line: p.server ? T("The server's Storytel login was refused")
        : T("The Storytel login was refused"),
      cover: newsCover(null, GLYPH.book), go: () => attentionGo({ go: "storytel" }) });
  }
  const e = libEntry(LIB, p.entry) || { image: p.image, image_v: p.image_v, target: "" };
  return newsRow({ trouble: true, chips, title: p.name || "?",
    line: T("The box can't get it — the download is on hold"),
    cover: newsCover(Object.assign({}, e, { image: p.image || e.image,
                                            image_v: p.image_v || e.image_v }), GLYPH.music),
    go: () => newsOpenEntry(p.entry) });
}

function newsEntryRow(r, now) {
  const chips = r.streamed ? [] : (r.boxes || []).map((b) => {
    const [cls, mark] = NEWS_CHIP[b.state] || NEWS_CHIP.unknown;
    return [cls, mark + b.name];
  });
  const e = libEntry(LIB, r.entry) || { target: "" };
  const ago = newsDaysAgo(r.at, now);
  return newsRow({ dot: NEWS_DOTS.has(r.key), chips, title: r.name, line: newsLine(r),
    when: ago <= 1 ? hhmm(new Date(r.at * 1000)) : "",
    cover: newsCover(Object.assign({}, e, { image: r.image, image_v: r.image_v }),
                     r.kind === "book" ? GLYPH.book : r.kind === "playlist"
                       ? GLYPH.music : GLYPH.mic),
    go: () => newsOpenEntry(r.entry) });
}

/* the legend: only the marks the sheet shows */
function newsLegend(news) {
  const states = new Set();
  for (const r of news.rows) for (const b of r.boxes || []) states.add(b.state);
  const bits = [T("✓ downloaded"), T("⋯ waiting for the box (it fetches when it is on)")];
  if (states.has("walked")) bits.push(T("↓ the box has been through it, Spotify fetches it as it plays"));
  if (states.has("unknown")) bits.push(T("a name alone: the box cannot say"));
  if (news.problems.length) bits.push(T("! needs you"));
  return bits.join(" · ") + ". " + T("The dot: new since you last looked here.");
}

function renderNews() {
  const body = $("#entry-sheet-body");
  body.textContent = "";
  const { head } = sheetHead(T("News"), T("Last 30 days · all boxes"), null);
  NEWS_HEAD = head;
  body.appendChild(head);
  const wrap = document.createElement("div");
  wrap.className = "news";
  body.appendChild(wrap);
  const say = (text, cls) => {
    const p = document.createElement("p");
    p.className = cls;
    p.textContent = text;
    wrap.appendChild(p);
  };
  if (!NEWS) { say(T("Loading…"), "news-foot"); return; }
  const group = (label, rows) => {
    const h = document.createElement("div");
    h.className = "news-day";
    h.textContent = label;
    const list = document.createElement("div");
    for (const r of rows) list.appendChild(r);
    wrap.append(h, list);
  };
  if (NEWS.problems.length) group(T("Needs you"), NEWS.problems.map(problemRow));
  const now = new Date();
  let label = null, rows = [];
  for (const r of NEWS.rows) {
    const l = newsDay(r.at, now);
    if (l !== label && rows.length) { group(label, rows); rows = []; }
    label = l;
    rows.push(newsEntryRow(r, now));
  }
  if (rows.length) group(label, rows);
  if (!NEWS.rows.length && !NEWS.problems.length) {
    say(T("Nothing new in the last 30 days."), "news-foot");
  } else {
    say(newsLegend(NEWS), "news-foot");
  }
}

{
  const bell = $("#btn-news");
  if (bell && bell.addEventListener) bell.addEventListener("click", () => { openNews(); });
}

async function denyPair(p) {
  try {
    await api("/pair/" + encodeURIComponent(p.pair_id) + "/deny",
              { method: "POST", body: {} });
    if (LINK_OFFER && LINK_OFFER.pair_id === p.pair_id) LINK_OFFER = null;
    toast(T("“{name}” was turned away", { name: p.name || "?" }));
    closeSheets();
  } catch (e) { toast(e.message); }
  loadBoxes();
}

/* A box's sheet: its name, what it last said, its own page, and the way
   to unlink it — asked here, in the sheet, not in a browser dialog. */
function openBox(b) {
  const body = $("#entry-sheet-body");
  body.textContent = "";
  const { head, h } = sheetHead(b.name, cap(seenWords(b)), null);
  body.appendChild(head);

  const name = document.createElement("input");
  name.value = b.name;
  name.maxLength = 32;
  name.addEventListener("change", async () => {
    const v = name.value.trim();
    if (!v) { name.value = b.name; toast(T("It needs a name")); return; }
    if (v === b.name) return;
    try {
      await api("/boxes/" + encodeURIComponent(b.id) + "/rename",
                { method: "POST", body: { name: v } });
      b.name = v;
      h.textContent = v;
      toast(T("Renamed to “{name}”", { name: v }));
      loadBoxes();
    } catch (err) { name.value = b.name; toast(err.message); }
  });
  body.appendChild(field(T("Name"), name));

  const dl = document.createElement("dl");
  boxFacts(b, dl);
  if (dl.firstChild) body.appendChild(dl);

  const url = boxUrl(b);
  if (url) {
    const a = document.createElement("a");
    a.className = "button wide";
    a.href = url;
    a.textContent = T("Open the box (same Wi-Fi)");
    body.appendChild(a);
  }

  /* AM-187: a box that is not online (unlinked on its own page, sold,
     broken) is REMOVED here: the same route, worded for a box that may
     never call again. The server forgets it either way (its ticks,
     hidden copies and last report); a box still linked runs on its own
     from its next call. */
  const gone = !b.online;
  const ask = document.createElement("div");
  ask.className = "field";
  const unlink = document.createElement("button");
  unlink.type = "button";
  unlink.className = "danger wide quiet";
  unlink.textContent = gone ? T("Remove this box") : T("Unlink this box");
  unlink.addEventListener("click", () => {
    unlink.hidden = true;
    const p = document.createElement("p");
    p.className = "dim small";
    // phase 5 (owner 2026-12-17): unlinking deletes its bookmarks at once
    const bmNote = document.createElement("p");
    bmNote.className = "small";
    bmNote.textContent = T("The bookmarks of “{name}” are deleted too. If it is to be replaced, approve the new box as its replacement first.",
      { name: b.name });
    p.textContent = gone
      ? T("“{name}” leaves this list, with what it last reported and the choice of what it has. If it is still linked, it runs on its own the next time it is on, with the library it has. It can be linked again from the box's screen.",
          { name: b.name })
      : T("“{name}” stops getting its library from here and keeps the one it has, on its own. It can be linked again from the box's screen.",
          { name: b.name });
    const yes = document.createElement("button");
    yes.type = "button";
    yes.className = "danger wide";
    yes.textContent = gone ? T("Remove “{name}”", { name: b.name })
      : T("Unlink “{name}”", { name: b.name });
    yes.addEventListener("click", async () => {
      yes.disabled = true;
      try {
        await api("/boxes/" + encodeURIComponent(b.id) + "/unlink",
                  { method: "POST", body: {} });
        toast(gone ? T("“{name}” is removed", { name: b.name })
          : T("“{name}” is unlinked", { name: b.name }));
        closeSheets();
        loadBoxes();
      } catch (err) { yes.disabled = false; toast(err.message); }
    });
    const no = document.createElement("button");
    no.type = "button";
    no.className = "wide";
    no.textContent = T("Cancel");
    no.addEventListener("click", () => {
      ask.textContent = "";
      ask.appendChild(unlink);
      unlink.hidden = false;
    });
    ask.textContent = "";
    ask.append(p, bmNote, yes, no);
  });
  ask.appendChild(unlink);
  body.appendChild(ask);
  showSheet("#entry-sheet");
}

/* The entry's sheet on the server: a switch per box, the chosen first. */
function boxSwitches(e) {
  if (!BOXES.length || !TICKS) return null;
  const f = document.createElement("div");
  f.className = "field";
  const l = document.createElement("span");
  l.className = "field-label";
  l.textContent = T("Boxes");
  f.appendChild(l);
  const order = BOX ? [BOX, ...BOXES.filter((b) => b.id !== BOX.id)] : BOXES;
  for (const b of order) {
    const row = document.createElement("label");
    row.className = "switch-row";
    const txt = document.createElement("span");
    txt.className = "set-label";
    const on = document.createElement("span");
    on.textContent = T("On {box}", { box: b.name });
    const seen = document.createElement("small");
    seen.textContent = cap(seenWords(b));
    txt.append(on, seen);
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.setAttribute("role", "switch");
    cb.checked = (TICKS[b.id] || []).includes(e.id);
    const sw = document.createElement("span");
    sw.className = "switch";
    sw.setAttribute("aria-hidden", "true");
    row.append(txt, cb, sw);
    cb.addEventListener("change", () => setTick(b, e, cb));
    f.appendChild(row);
  }
  return f;
}

async function setTick(b, e, cb) {
  const on = cb.checked;
  cb.disabled = true;
  try {
    await api("/boxes/" + encodeURIComponent(b.id) + "/ticks",
              { method: "POST", body: on ? { add: [e.id] } : { remove: [e.id] } });
    toast(on ? T("“{name}” goes to {box}", { name: e.name, box: b.name })
             : T("“{name}” is taken off {box}", { name: e.name, box: b.name }));
    loadLibrary().catch(() => {});
  } catch (err) {
    cb.checked = !on;
    toast(err.message);
  } finally { cb.disabled = false; }
}

/* The box's QR code opens <server>/#link=<pair id>.<secret>. Like the
   token, the secret rides in the fragment (never sent, never logged) and
   is wiped from the address bar at once; this page keeps it in memory
   until the parent says yes or no. */
function linkFromHash(hash) {
  const m = String(hash || "").match(/[#&]link=([^&]+)/);
  if (!m) return null;
  let raw = m[1];
  try { raw = decodeURIComponent(raw); } catch (e) { /* as it came */ }
  const i = raw.indexOf(".");
  if (i <= 0 || i === raw.length - 1) return null;
  return { pair_id: raw.slice(0, i), s: raw.slice(i + 1) };
}
function claimLinkFromUrl() {
  let link = null;
  try { link = linkFromHash(location.hash); } catch (e) { /* no location */ }
  if (!link) return null;
  try {
    history.replaceState(null, "", location.pathname + location.search);
  } catch (e) { /* best effort */ }
  return link;
}

function openApproval(link) {
  LINK_OFFER = link;
  const p = PENDING.find((x) => x.pair_id === link.pair_id);
  const body = $("#entry-sheet-body");
  body.textContent = "";
  if (!p) {
    LINK_OFFER = null;
    body.appendChild(sheetHead(T("Link a box"), "", null).head);
    const gone = document.createElement("p");
    gone.className = "dim";
    gone.textContent = T("This box is no longer waiting: it was answered already, or the code is more than 10 minutes old. Start again on the box: Settings → Link server.");
    body.appendChild(gone);
    showSheet("#entry-sheet");
    return;
  }
  const sub = [p.host, T("asked {ago}", { ago: ago(p.asked_at) })]
    .filter(Boolean).join(" · ");
  body.appendChild(sheetHead(T("Link “{name}”?", { name: p.name || "?" }), sub, null).head);
  const what = document.createElement("p");
  what.className = "dim small";
  what.textContent = T("The box gets its library from here, and this app shows what is on it. Only approve a box you have in front of you.");
  body.appendChild(what);
  /* phase 5: a new box, or the replacement of a linked one (a dead SD
     card): it takes over that box's library, settings, Wi-Fi networks
     and bookmarks, and the old one is unlinked */
  let replaces = null;
  if (BOXES.length) {
    const f = document.createElement("div");
    f.className = "field";
    const hint = document.createElement("p");
    hint.className = "dim small";
    hint.hidden = true;
    const choice = (label, id) => {
      const row = document.createElement("label");
      row.className = "switch-row";
      const txt = document.createElement("span");
      txt.className = "set-label";
      txt.textContent = label;
      const rb = document.createElement("input");
      rb.type = "radio";
      rb.name = "link-as";
      rb.checked = id === null;
      const sw = document.createElement("span");
      sw.className = "switch";
      sw.setAttribute("aria-hidden", "true");
      rb.addEventListener("change", () => {
        replaces = id;
        const old = BOXES.find((x) => x.id === id);
        hint.hidden = !old;
        if (old) {
          hint.textContent = T("“{name}” takes over the library, settings, Wi-Fi networks and bookmarks of “{old}”, which is unlinked.",
            { name: p.name || "?", old: old.name });
        }
      });
      row.append(txt, rb, sw);
      f.appendChild(row);
    };
    choice(T("New box"), null);
    for (const b of BOXES) choice(T("Replaces {name}", { name: b.name }), b.id);
    f.appendChild(hint);
    body.appendChild(f);
  }
  const yes = document.createElement("button");
  yes.type = "button";
  yes.className = "primary wide";
  yes.textContent = T("Approve");
  yes.addEventListener("click", async () => {
    yes.disabled = true;
    const known = new Set(BOXES.map((b) => b.id));
    try {
      const req = { pair_id: link.pair_id, s: link.s };
      if (replaces) req.replaces = replaces;
      const r = await api("/link", { method: "POST", body: req });
      LINK_OFFER = null;
      const id = (r && (r.box_id || r.id)) || replaces;
      if (id) storeSet(BOX_KEY, id); else CHOOSE_NEW = known;
      toast(T("“{name}” is linked", { name: p.name || "?" }));
      closeSheets();
      await loadBoxes();
      // the box fetches its key every few seconds; then it shows up
      setTimeout(loadBoxes, 4000);
      setTimeout(loadBoxes, 12000);
    } catch (err) { yes.disabled = false; toast(err.message, 6000); }
  });
  const no = document.createElement("button");
  no.type = "button";
  no.className = "danger wide quiet";
  no.textContent = T("Deny");
  no.addEventListener("click", () => denyPair(p));
  body.append(yes, no);
  showSheet("#entry-sheet");
}

/* --- a linked box's own page: the library is the server's ------------------
   GET /library carries `managed` ({by: "server", pwa, last_ok}); a write
   the box refuses (409 managed-by-server) says the same. The rows still
   show, with what is on the box; nothing in them changes from here. */
function showManaged(m) {
  const was = MANAGED;
  MANAGED = m || null;
  const banner = $("#lib-managed");
  if (!banner) return;
  banner.hidden = !MANAGED;
  $("#backup-linked").hidden = !MANAGED;   // phase 5: restic is not needed
  $("#btn-add-open").hidden = !!MANAGED;
  $("#btn-own-open").hidden = !MANAGED;
  if (MANAGED) renderStorytelManaged();
  else if (was) loadStorytelStatus();   // unlinked: the box's own login again
  if (!MANAGED) return;
  const pwa = typeof MANAGED.pwa === "string" && /^https?:\/\//i.test(MANAGED.pwa)
    ? MANAGED.pwa : "";
  const a = $("#lib-managed-link");
  a.hidden = !pwa;
  if (pwa) a.href = pwa;
  $("#lib-managed-when").textContent = typeof MANAGED.last_ok === "number" && MANAGED.last_ok
    ? T("Last fetched from the server {ago}", { ago: ago(MANAGED.last_ok) }) : "";
}
function managedNote() {
  const p = document.createElement("p");
  p.className = "dim small";
  p.textContent = T("The library is managed by the server — change it in the server app.");
  return p;
}

/* --- boot ------------------------------------------------------------------ */
/* Poll only while the tab is actually visible: a PWA left open on a
   docked phone otherwise wakes the box's wifi radio out of its power-
   save nap every 2s around the clock (review P2). While nothing plays,
   /status slows to 5s — the page has nothing moving to show. */

let statusTimer = null, battTimer = null;

function statusPeriod() {
  // the server app asks the server, never the box: 2 s always, so a
  // press on the box shows within the push + one poll (phase 4b)
  return SERVER || np.playing ? 2000 : 5000;
}

/* The server app polls the card only while it is looked at: the Player
   tab, a box chosen. That poll holds the lease; another tab or a hidden
   page lets it lapse within 20 s and the box stops pushing. */
function playerWatched() {
  return !SERVER || (!!BOX && !$("#tab-player").hidden);
}

function schedStatus() {
  clearTimeout(statusTimer);
  statusTimer = setTimeout(async () => {
    if (!document.hidden && playerWatched()) await pollStatus();
    schedStatus();
  }, statusPeriod());
}

function startPolling() {
  if (SERVER) {
    // no player to follow: the boxes (online, battery) every 30 s while
    // the page is looked at — the server is always on, the boxes not asked
    const first = loadBoxes();
    loadStorytelStatus();
    clearInterval(battTimer);
    battTimer = setInterval(() => { if (!document.hidden) loadBoxes(); }, 30000);
    first.then(() => { if (playerWatched()) pollStatus(); });
    schedStatus();
    return first;
  }
  pollStatus();
  pollBattery();
  schedStatus();
  clearInterval(battTimer);
  battTimer = setInterval(() => { if (!document.hidden) pollBattery(); },
                          60000);
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden) return;
  startPolling();  // fresh data the moment we're back
  // Re-load the library too, so a resumed tab shows edits made from
  // other devices while it slept. (Saves are safe regardless — each
  // one re-fetches the document and applies only its own keyed change
  // in saveLibrary — but the view would still LOOK stale.)
  const active = document.querySelector("nav button.active");
  if (active && active.dataset.tab === "library") { loadLibrary(); loadMedia(); }
});

/* QR landing: the box screen shows http://<box>/#t=<TOKEN>. The token
   rides in the FRAGMENT, which browsers never send to the server, so it
   can't land in a request line, a log or a Referer. Strip it from the
   URL bar afterwards so it isn't left in history or a screenshot. */
(function claimTokenFromUrl() {
  let m = null;
  try { m = (location.hash || "").match(/[#&]t=([0-9A-Za-z-]+)/); }
  catch (e) { /* no location (non-browser host) */ }
  if (!m) { renderLinkState(); return; }
  setToken(m[1]);
  try {
    history.replaceState(null, "", location.pathname + location.search);
  } catch (e) { /* best effort — the token is already stored */ }
  toast(T("This phone is now linked to the box"));
})();

$("#btn-token-save")?.addEventListener("click", () => {
  const v = normToken($("#set-token").value);
  if (!v) { toast(T("Enter the token shown on the box screen")); return; }
  setToken(v);
  linkBanner(false);
  toast(T("This phone is now linked to the box"));
});

$("#btn-token-forget")?.addEventListener("click", () => {
  setToken("");
  toast(T("Token removed from this phone"));
});

/* ---- Your own audio: upload + manage ------------------------------- */
/* XHR, not fetch: only XHR reports UPLOAD progress, and an audiobook is
   minutes over wifi to a Zero 2 W — without a bar it looks hung. */
function uploadOne(collection, file, onProgress) {
  return new Promise((resolve, reject) => {
    const url = "/media/upload?collection=" + encodeURIComponent(collection) +
                "&name=" + encodeURIComponent(file.name);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    // octet-stream (not multipart) is what keeps the CSRF guard intact —
    // a form can send multipart, but not this.
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    if (TOKEN) xhr.setRequestHeader("X-Vibb-Token", TOKEN);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded / e.total);
    };
    xhr.onload = () => {
      let body = {};
      try { body = JSON.parse(xhr.responseText); } catch (e) { /* ignore */ }
      if (xhr.status >= 200 && xhr.status < 300) return resolve(body);
      if (xhr.status === 401) { linkBanner(true); }
      reject(new Error(body.error || ("HTTP " + xhr.status)));
    };
    xhr.onerror = () => reject(new Error(T("network error")));
    xhr.send(file);
  });
}

async function loadMedia() {
  const box = $("#media-list");
  if (!box) return;
  // on the server: the chosen box's collections, from its last report
  const path = !SERVER ? "/media"
    : BOX ? "/media?box=" + encodeURIComponent(BOX.id) : "";
  if (SERVER) renderUploadLink();
  let r;
  try {
    if (!path) throw new Error("no box");
    r = await api(path);
  } catch (e) { box.textContent = ""; return; }
  const gb = (n) => (n / 1e9).toFixed(1) + " GB";
  box.innerHTML = "";
  // the server may pass the box's report on as it is: {collection, files: <count>}
  const colls = (r.collections || r.media || []).map((c) => ({
    name: c.name || c.collection || "", path: c.path || "", bytes: c.bytes || 0,
    n: Array.isArray(c.files) ? c.files.length : Number(c.files) || 0,
  }));
  /* Existing collections as datalist suggestions: adding more files to
     "Ronja" means picking it, not retyping it — a typo ("Ronja ")
     silently created a NEW collection. */
  const dl = $("#collection-names");
  if (dl) {
    dl.innerHTML = "";
    for (const c of colls) {
      const o = document.createElement("option");
      o.value = c.name;
      dl.appendChild(o);
    }
  }
  for (const c of colls) {
    const el = document.createElement("div");
    el.className = "entry";
    const n = c.n;
    el.innerHTML = `<div class="entry-info"><b></b><small></small></div>`;
    el.querySelector("b").textContent = c.name;
    el.querySelector("small").textContent =
      `${n === 1 ? T("{n} file", { n }) : T("{n} files", { n })} · ${(c.bytes / 1e6).toFixed(0)} MB · ${c.path}`;
    const del = document.createElement("button");
    del.textContent = T("Delete");
    del.className = "danger";
    del.onclick = async () => {
      if (!confirm(T("Delete the whole “{name}” collection from the box?", { name: c.name }))) return;
      try {
        await api("/media/delete", { method: "POST", body: { collection: c.name } });
        toast(T("Deleted"));
        loadMedia();
      } catch (e) { toast(e.message); }
    };
    const acts = document.createElement("div");
    acts.className = "entry-actions";
    if (!MANAGED && !LIB.sections.some((x) => x.entries.some((y) => y.target === c.path))) {
      // not in the library yet: hand its folder and name to the link form
      const add = document.createElement("button");
      add.textContent = T("Add to library");
      add.onclick = () => {
        $("#add-target").value = c.path;
        $("#add-name").value = c.name;
        showPane("menu");
        $("#add-section").focus();
      };
      acts.appendChild(add);
    }
    // the files are the box's: deleted on its own page
    if (!SERVER) acts.appendChild(del);
    el.appendChild(acts);
    box.appendChild(el);
  }
  if (typeof r.free === "number") {
    const p = document.createElement("p");
    p.className = "dim small";
    p.textContent = T("{free} free on the box", { free: gb(r.free) });
    box.appendChild(p);
  }
}

$("#btn-upload")?.addEventListener("click", async () => {
  const coll = ($("#up-collection").value || "").trim();
  const files = Array.from($("#up-files").files || []);
  if (!coll) { toast(T("Give the collection a name first")); return; }
  if (!files.length) { toast(T("Pick one or more files")); return; }
  const wrap = $("#up-progress"), bar = $("#up-bar"), status = $("#up-status");
  const btn = $("#btn-upload");
  btn.disabled = true;
  wrap.hidden = false;
  const total = files.reduce((a, f) => a + f.size, 0);
  let done = 0;
  try {
    for (const [i, f] of files.entries()) {
      status.textContent = T("Uploading {i}/{n}: {name}", { i: i + 1, n: files.length, name: f.name });
      await uploadOne(coll, f, (frac) => {
        bar.style.width = (100 * (done + f.size * frac) / total).toFixed(1) + "%";
      });
      done += f.size;
      bar.style.width = (100 * done / total).toFixed(1) + "%";
    }
    status.textContent = T("Done — tap “Add to library” on the collection.");
    $("#up-files").value = "";
    toast(files.length === 1 ? T("Uploaded {n} file", { n: 1 })
                            : T("Uploaded {n} files", { n: files.length }));
    loadMedia();
  } catch (e) {
    status.textContent = T("Failed: {e}", { e: e.message });
    toast(e.message);
  } finally {
    btn.disabled = false;
    setTimeout(() => { wrap.hidden = true; bar.style.width = "0%"; }, 4000);
  }
});

startPolling();
setInterval(renderProgress, 500);
if (SERVER) {   // opened from a box's QR code: ask whether to link it
  const link = claimLinkFromUrl();
  if (link) loadBoxes().then(() => openApproval(link));
}
