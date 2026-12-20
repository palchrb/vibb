"""The phone app's "Nytt": what is new in the library, and what needs the
parent, over the last 30 days and every box (GET /news).

Two parts, both computed when the app asks (nothing here runs on a timer):

problems  live from the boxes' last reports, gone by themselves once fixed:
          an entry parked on a box (its status `parked`), a box not seen
          for more than 24 h, Storytel refused (a box's report says so, or
          the server's own login is refused: then every box with a
          Storytel entry). A box away that long says only that (what it
          last said is old news - the attention lines' rule).
rows      the store's news rows (store.py: written when the server learns
          something - a listing refreshed, profiles applied, a report
          saved), one per new thing, with a chip per box that has the
          entry ticked:
            have     the box's newest item of the entry is this one or a
                     later one (later: the server's own NRK/RSS listing
                     order; else by when the server first saw it); for a
                     playlist, its status is "done"
            walked   the same for a Spotify show under Soloist: the warm
                     pass has been through the episode, which Soloist may
                     fetch as it plays - not "downloaded" (library.py)
            wait     not there yet
            unknown  the box cannot say (Spotify under go-librespot, a box
                     too old to report its newest, no report yet)
          An entry with the download off (cache 0) is streamed: no chips.
          Several new items of one entry on one day with the same chips
          are one row ("2 nye episoder"); the day is the phone's (`tz`,
          minutes east of UTC, as the phone says)."""

import time

from vibb.spotify import is_spotify

AWAY_S = 24 * 3600
DAY_S = 86400
TITLES_MAX = 3


def _st(rep, eid):
    st = rep.get("status") if isinstance(rep.get("status"), dict) else {}
    es = st.get("entries") if isinstance(st.get("entries"), dict) else {}
    one = es.get(eid)
    return one if isinstance(one, dict) else {}


def _away(b, now):
    return (not b["online"] and isinstance(b["last_seen"], (int, float))
            and now - b["last_seen"] > AWAY_S)


def _who(b):
    return {"id": b["id"], "name": b["name"]}


def _problem(key, kind, boxes, e=None, since=None, server=False):
    return {"key": key, "kind": kind,
            "entry": e["id"] if e else None, "name": e["name"] if e else None,
            "image": e.get("image") if e else None,
            "image_v": e.get("image_v") if e else None,
            "since": since, "server": server, "boxes": boxes}


def problems(boxes, entries, ticks, now, server_storytel_refused=False):
    out, here = [], []
    for b in boxes:
        if _away(b, now):
            out.append(_problem("away:" + b["id"], "away", [_who(b)],
                                since=b["last_seen"]))
        else:
            here.append(b)
    parked = {}
    for b in here:
        for eid in sorted(ticks.get(b["id"], ())):
            if eid in entries and \
                    _st(b["report"], eid).get("state") == "parked":
                parked.setdefault(eid, []).append(_who(b))
    for eid, who in parked.items():
        out.append(_problem("parked:" + eid, "parked", who,
                            e=entries[eid][0]))
    books = {i for i, (e, _s) in entries.items()
             if e["target"].startswith("storytel:")}
    story = [b for b in here if b["report"].get("storytel") == "refused"
             or (server_storytel_refused and books & ticks.get(b["id"], set()))]
    if story or server_storytel_refused:
        out.append(_problem("storytel", "storytel", [_who(b) for b in story],
                            server=bool(server_storytel_refused)))
    return out


def _reaches(xid, ev, known, listing):
    """Is a box's newest item `xid` the event's item or a later one?"""
    if xid == ev["item"]:
        return True
    if listing:
        pos = {i: n for n, (i, _t) in enumerate(listing)}
        if xid in pos and ev["item"] in pos:
            return pos[xid] < pos[ev["item"]]
    a, b = known.get(xid), known.get(ev["item"])
    return bool(a and b and a[0]) and (a[1], a[2]) > (b[1], b[2])


def chip_state(b, e, ev, known, listing):
    rep = b["report"]
    if not rep:
        return "unknown"
    if is_spotify(e["target"]) and rep.get("engine") == "golibrespot":
        return "unknown"
    if ev["kind"] == "playlist":
        return "have" if _st(rep, e["id"]).get("state") == "done" else "wait"
    newest = rep.get("newest")
    if not isinstance(newest, dict):
        return "unknown"        # a box older than "Nytt": it does not say
    x = newest.get(e["id"])
    if isinstance(x, dict) and _reaches(x.get("id"), ev, known, listing):
        return "walked" if x.get("unsure") else "have"
    return "wait"


def rows(events, boxes, entries, ticks, known, listings, tz_min=0):
    out, index = [], {}
    for ev in events:
        if ev["entry"] not in entries:
            continue
        e, s = entries[ev["entry"]]
        streamed = not e.get("cache")
        chips = [] if streamed else [
            {"id": b["id"], "name": b["name"],
             "state": chip_state(b, e, ev, known.get(e["id"], {}),
                                 listings(e["id"]))}
            for b in boxes if e["id"] in ticks.get(b["id"], ())]
        day = int((ev["at"] + tz_min * 60) // DAY_S)
        sig = (day, e["id"], ev["kind"], streamed,
               tuple((c["id"], c["state"]) for c in chips))
        r = index.get(sig)
        if r is not None and ev["kind"] != "playlist":
            r["count"] += 1
            if len(r["titles"]) < TITLES_MAX:
                r["titles"].append(ev["title"])
            r["key"] = f"{e['id']}:{ev['item']}"    # its oldest item
            continue
        r = {"key": f"{e['id']}:{ev['item']}", "kind": ev["kind"],
             "entry": e["id"], "name": e["name"], "image": e.get("image"),
             "image_v": e.get("image_v"), "titles": [ev["title"]],
             "count": 1, "user": s.get("spotify_user")
             if ev["kind"] == "playlist" else None,
             "at": ev["at"], "streamed": streamed, "boxes": chips}
        index[sig] = r
        out.append(r)
    return out


def build(store, lister=None, now=None, tz_min=0,
          server_storytel_refused=False):
    now = time.time() if now is None else now
    doc = store.pwa_doc()
    entries = {e["id"]: (e, s) for s in doc["sections"] for e in s["entries"]}
    ticks = {b: set(ids) for b, ids in store.all_ticks().items()}
    boxes = store.news_boxes()
    seen = {}

    def listing(eid):
        if eid not in seen:
            seen[eid] = lister.items(eid) if lister is not None else None
        return seen[eid]

    return {"as_of": now,
            "problems": problems(boxes, entries, ticks, now,
                                 server_storytel_refused),
            "rows": rows(store.news_events(now), boxes, entries, ticks,
                         store.news_items(), listing, tz_min)}
