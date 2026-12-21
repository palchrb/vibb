#!/usr/bin/env python3
"""The phone app's "Nytt" on the server (server/news.py, the `news` table,
GET /news). Feeds and Spotify are stubbed: no outside network.

 1. migration: a schema-5 vibb.db opens as schema 6 with the `news` table,
    its rows kept.
 2. NRK/RSS: the lister's changed listing makes a row per new episode
    (none on the first listing, none for a relisting that shares nothing,
    at most 10 per check); every ticked box starts as "wait"; a streamed
    entry (cache 0) has no chips.
 3. per-box chips: a box whose newest is the item or a later one (the
    listing's order) is "have"; two new episodes with the same chips are
    one row ("2 new"), split when a box has one but not the other; the
    day the rows coalesce in is the phone's (`tz`).
 4. followed profiles: a new playlist is a row (with the user), the
    section's first fill is not; its chip is "have" when the box's status
    says done, "unknown" under go-librespot.
 5. what only boxes know: a Spotify show's newest episode / a Storytel
    book becomes a row only when a box that had all of the entry moves
    on to an item the server has not seen; a first report, a box catching
    up, a show walked bit by bit are only the baseline. The show's chip
    is "walked" (Soloist fetches as it plays: never "have"); a box that
    sends no `newest` (older) is "unknown"; a box reaching a known item
    makes no second row, and its chip turns "have".
 6. problems: parked (per entry, a chip per box), Storytel refused (a box's report, or the
    server's own login: the boxes with a Storytel entry) - and each goes
    away when fixed. A box away > 24 h is none, and nothing else about it
    is either.
 7. caps: 30 days, 200 rows; a row of an entry gone from the library goes.
 8. the route: the contract's shape (contracts/server/news_answer.json),
    no-store, the host check; no title and no secret in the log."""
import json
import os
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server_harness import (  # noqa: E402
    APP, LOG, STORE, box, box_id, done, link_box, pwa)

import lister as lister_mod  # noqa: E402
import news  # noqa: E402
import store as store_mod  # noqa: E402
from contract_server_files import load, same_shape  # noqa: E402
from vibb import content, storytel  # noqa: E402

LISTER = APP.lister
DAY = 86400

# 1 -------------------------------------------------------------------------
path = os.path.join(tempfile.mkdtemp(), "old.db")
db = sqlite3.connect(path, isolation_level=None)
for n in range(1, 6):
    for sql in store_mod._MIGRATIONS[n]:
        db.execute(sql)
db.execute("INSERT INTO meta VALUES ('schema', '5')")
db.execute("INSERT INTO boxes (id, name, host, key_hash, created_at) "
           "VALUES ('old1', 'Gammel', 'g.local', ?, 1)", ("0" * 64,))
db.close()
old = store_mod.Store(path)
assert old._meta("schema") == 6 == store_mod.SCHEMA
assert [r["name"] for r in old._q("SELECT name FROM boxes")] == ["Gammel"]
assert old._q("SELECT COUNT(*) AS n FROM news")[0]["n"] == 0
assert old.news_events() == [] and old.news_items() == {}
print("1. a schema-5 database migrates to 6 (news), its rows kept OK")

# --- the library: two boxes, every kind ----------------------------------------
FEEDS = {}
content._get = lambda url, timeout=8: FEEDS[url]


def rss(*items):
    return ("<?xml version='1.0'?><rss><channel><title>T</title>"
            + "".join(f"<item><title>{t}</title><enclosure url="
                      f"'https://cdn.test/{t.replace(' ', '_')}.mp3'/></item>"
                      for t in items)
            + "</channel></rss>").encode()


def fid(t):
    return content._feed_episode_id(f"https://cdn.test/{t.replace(' ', '_')}.mp3")


FEED, STREAM = "https://feeds.test/show.rss", "https://feeds.test/stream.rss"
SHOW = "https://open.spotify.com/show/SHOW0000000000000000aa"
BOOKS = "storytel:series:777"
PL1 = "https://open.spotify.com/playlist/PL1aaaaaaaaaaaaaaaaaaa"
PL2 = "https://open.spotify.com/playlist/PL2aaaaaaaaaaaaaaaaaaa"
A, B = link_box("Stua", "stua.local"), link_box("Sverre", "sverre.local")
IA, IB = box_id(A), box_id(B)
st, _h, lib = pwa("PUT", f"/library?box={IA}", {"sections": [
    {"id": "pod", "name": "Podkaster", "entries": [
        {"name": "Barnetimen", "target": FEED, "cache": 3},
        {"name": "Strømmes", "target": STREAM, "cache": 0},
        {"name": "Kokosbananas", "target": SHOW, "cache": -1}]},
    {"id": "bok", "name": "Bøker", "entries": [
        {"name": "Sabeltann", "target": BOOKS, "cache": 3}]},
    {"id": "pappa", "name": "Pappas lister", "spotify_user": "pappa",
     "entries": []}]})
assert st == 200, st
E = {e["name"]: e["id"] for s in lib["sections"] for e in s["entries"]}
pwa("POST", f"/boxes/{IB}/ticks", {"add": [E["Barnetimen"], E["Kokosbananas"],
                                           E["Sabeltann"]], "remove": []})


def report(tok, newest=None, status=None, engine="soloist", **more):
    body = dict({"status": {"entries": status or {}}, "engine": engine,
                 "storytel": "server"}, **more)
    if newest is not None:
        body["newest"] = newest
    st, _h, r = box("POST", "state", body, auth=tok)
    assert st == 200, (st, r)


def feed_news(tz=0):
    st, h, r = pwa("GET", f"/news?tz={tz}")
    assert st == 200, (st, r)
    assert h.get("cache-control") == "no-store", h
    return r


def rows_of(entry, r=None):
    return [x for x in (r or feed_news())["rows"] if x["entry"] == entry]


def chips(row):
    return {c["name"]: c["state"] for c in row["boxes"]}


# 2 -------------------------------------------------------------------------
FEEDS[FEED] = rss("ep 3", "ep 2", "ep 1")
FEEDS[STREAM] = rss("s 1")
assert LISTER.check(E["Barnetimen"], FEED) and LISTER.check(E["Strømmes"], STREAM)
assert rows_of(E["Barnetimen"]) == [], "a first listing is the entry, not news"
FEEDS[FEED] = rss("ep 5", "ep 4", "ep 3", "ep 2", "ep 1")
FEEDS[STREAM] = rss("s 2", "s 1")
assert LISTER.check(E["Barnetimen"], FEED) and LISTER.check(E["Strømmes"], STREAM)
(row,) = rows_of(E["Barnetimen"])
assert row["count"] == 2 and row["titles"] == ["ep 5", "ep 4"], row
assert row["kind"] == "episode" and row["user"] is None and not row["streamed"]
assert chips(row) == {"Stua": "unknown", "Sverre": "unknown"}, \
    "no report yet: the box cannot say"
report(A, {}, {})
report(B, {}, {})
assert chips(rows_of(E["Barnetimen"])[0]) == {"Stua": "wait", "Sverre": "wait"}
(srow,) = rows_of(E["Strømmes"])
assert srow["streamed"] and srow["boxes"] == [] and srow["titles"] == ["s 2"]
FEEDS[FEED] = rss("x 2", "x 1")               # every address changed
assert LISTER.check(E["Barnetimen"], FEED)
assert rows_of(E["Barnetimen"])[0]["count"] == 2, "a relisting is not news"
FEEDS[FEED] = rss(*[f"n {i}" for i in range(14, 0, -1)], "x 2", "x 1")
assert LISTER.check(E["Barnetimen"], FEED)
items = STORE.news_items()[E["Barnetimen"]]
assert len(items) == 12, items
assert fid("n 14") in items and fid("n 4") not in items, "at most 10 per check"
FEEDS[FEED] = rss("ep 5", "ep 4", "ep 3", "ep 2", "ep 1")   # back, for 3
LISTER.items(E["Barnetimen"])
assert lister_mod.new_items([("a", "A")], [("c", "C"), ("b", "B"), ("a", "A")]) \
    == [("c", "C"), ("b", "B")]
assert lister_mod.new_items([], [("a", "A")]) == []
print("2. NRK/RSS: a row per new episode, none at first or for a relisting, "
      "10 per check, streamed without chips OK")

# 3 -------------------------------------------------------------------------
with STORE.tx() as db:   # start 3 clean: just ep 4 and ep 5, an hour apart
    db.execute("DELETE FROM news WHERE entry_id=?", (E["Barnetimen"],))
LISTER.check(E["Barnetimen"], FEED)
STORE.news_listed(E["Barnetimen"], [(fid("ep 5"), "ep 5"), (fid("ep 4"), "ep 4")])
(row,) = rows_of(E["Barnetimen"])
assert row["count"] == 2 and chips(row) == {"Stua": "wait", "Sverre": "wait"}
report(A, {E["Barnetimen"]: {"id": fid("ep 5"), "title": "ep 5"}})
(row,) = rows_of(E["Barnetimen"])
assert chips(row) == {"Stua": "have", "Sverre": "wait"}, \
    "the newest covers the older one: still one row"
report(B, {E["Barnetimen"]: {"id": fid("ep 4"), "title": "ep 4"}})
r5, r4 = rows_of(E["Barnetimen"])
assert (r5["titles"], chips(r5)) == (["ep 5"], {"Stua": "have", "Sverre": "wait"})
assert (r4["titles"], chips(r4)) == (["ep 4"], {"Stua": "have", "Sverre": "have"})
assert r4["key"] == f"{E['Barnetimen']}:{fid('ep 4')}"
# the order is the listing's, not the clock's: a box whose newest is listed
# above the item has it, whatever the server saw first
ev = {"item": "b", "kind": "episode"}
assert news._reaches("a", ev, {}, [("a", None), ("b", None)])
assert not news._reaches("c", ev, {}, [("a", None), ("b", None), ("c", None)])
assert news._reaches("a", ev, {"a": (True, 2, 9), "b": (True, 1, 8)}, None)
assert not news._reaches("a", ev, {"a": (False, 2, 9), "b": (True, 1, 8)}, None), \
    "a baseline item is not known to be later"
# the phone's day: 23:30 and 00:30 UTC are two days in UTC, one at UTC+1
with STORE.tx() as db:
    mid = (time.time() // DAY) * DAY
    db.execute("UPDATE news SET first_at=? WHERE item=?", (mid - 1800, fid("ep 4")))
    db.execute("UPDATE news SET first_at=? WHERE item=?", (mid + 1800, fid("ep 5")))
report(B, {E["Barnetimen"]: {"id": fid("ep 5"), "title": "ep 5"}})
assert len(rows_of(E["Barnetimen"], feed_news(0))) == 2
(one,) = rows_of(E["Barnetimen"], feed_news(60))
assert one["count"] == 2 and one["titles"] == ["ep 5", "ep 4"]
assert chips(one) == {"Stua": "have", "Sverre": "have"}
print("3. chips by the listing's order, one row per day and state, the "
      "phone's day OK")

# 4 -------------------------------------------------------------------------
assert STORE.apply_profiles({"pappa": [{"name": "Juleturen", "target": PL1}]})
assert not [x for x in feed_news()["rows"] if x["kind"] == "playlist"], \
    "a followed section's first fill is not news"
assert STORE.apply_profiles({"pappa": [{"name": "Juleturen", "target": PL1},
                                       {"name": "Sommer", "target": PL2}]})
(pl,) = [x for x in feed_news()["rows"] if x["kind"] == "playlist"]
assert (pl["name"], pl["user"], pl["titles"]) == ("Sommer", "pappa", ["Sommer"])
assert chips(pl) == {"Stua": "wait"}, "ticked where the section is"
report(A, {}, {pl["entry"]: {"unit": "songs", "have": 9, "want": 9,
                             "state": "done"}})
assert chips(rows_of(pl["entry"])[0]) == {"Stua": "have"}
report(A, {}, {pl["entry"]: {"state": "done"}}, engine="golibrespot")
assert chips(rows_of(pl["entry"])[0]) == {"Stua": "unknown"}
report(A, {}, {pl["entry"]: {"state": "done"}})
print("4. a new playlist of a followed profile is a row, the first fill is "
      "not; done = have, go-librespot unknown OK")

# 5 -------------------------------------------------------------------------
SH, BK = E["Kokosbananas"], E["Sabeltann"]
walked = {SH: {"unit": "episodes", "have": 3, "want": 3, "state": "walked",
               "unsure": True}}
partial = {SH: {"unit": "episodes", "have": 3, "want": 4, "state": "partial",
                "unsure": True}}


def show(tok, ep, status, engine="soloist"):
    report(tok, {SH: {"id": ep, "title": ep.title(), "unsure": True}}, status,
           engine=engine)


show(A, "ep1", walked)
assert rows_of(SH) == [], "a first report is the baseline"
show(A, "ep2", partial)
(sh,) = rows_of(SH)
assert sh["titles"] == ["Ep2"] and sh["kind"] == "episode", \
    "walked before, a new newest now: news"
assert chips(sh) == {"Stua": "walked", "Sverre": "wait"}, \
    "a show is never 'have': Soloist may fetch it as it plays"
show(A, "ep3", partial)
show(A, "ep4", walked)
assert len(rows_of(SH)) == 1 and rows_of(SH)[0]["count"] == 1, \
    "a box catching up (partial before) is not news"
show(A, "ep5", walked)
(sh,) = rows_of(SH)
assert sh["count"] == 2 and sh["titles"] == ["Ep5", "Ep2"], sh
report(B, {}, {}, engine="golibrespot")
assert chips(rows_of(SH)[0]) == {"Stua": "walked", "Sverre": "unknown"}, \
    "go-librespot cannot say"
# Storytel: done -> a new book is news; a box reaching it later makes no row
report(A, {BK: {"id": "b1", "title": "Bok 1"}}, {BK: {"state": "partial"}})
report(A, {BK: {"id": "b2", "title": "Bok 2"}}, {BK: {"state": "done"}})
assert rows_of(BK) == [], "partial before: catching up"
report(A, {BK: {"id": "b3", "title": "Bok 3"}}, {BK: {"state": "done"}})
(bk,) = rows_of(BK)
assert (bk["kind"], bk["titles"]) == ("book", ["Bok 3"])
report(B, {BK: {"id": "b2", "title": "Bok 2"}}, {BK: {"state": "done"}},
       engine="soloist")
assert chips(rows_of(BK)[0]) == {"Stua": "have", "Sverre": "wait"}
report(B, {BK: {"id": "b3", "title": "Bok 3"}}, {BK: {"state": "done"}})
(bk,) = rows_of(BK)
assert chips(bk) == {"Stua": "have", "Sverre": "have"}, "the row updates"
assert len(STORE.news_events()) == len({(x["entry"], x["item"])
                                       for x in STORE.news_events()})
st, _h, _r = box("POST", "state", {"status": {"entries": {}}, "engine": "soloist"},
                 auth=B)                 # an older box: no `newest` at all
assert chips(rows_of(BK)[0])["Sverre"] == "unknown"
report(B, {BK: {"id": "b3", "title": "Bok 3"}}, {BK: {"state": "done"}})
print("5. Spotify show / Storytel rows only when a box that had it all moves "
      "on; walked, never have; older boxes unknown OK")

# 6 -------------------------------------------------------------------------
def probs():
    return {p["key"]: p for p in feed_news()["problems"]}


assert probs() == {}, "all well: no problem"
report(A, {}, {SH: {"state": "parked", "parked": {"rounds": 3, "retry_s": 9}}})
report(B, {}, {SH: {"state": "parked", "parked": {"rounds": 3, "retry_s": 9}}},
       engine="golibrespot")
p = probs()[f"parked:{SH}"]
assert (p["kind"], p["name"], [b["name"] for b in p["boxes"]]) == \
    ("parked", "Kokosbananas", ["Stua", "Sverre"]), p
report(A, {}, {SH: {"state": "walked"}})
assert [b["name"] for b in probs()[f"parked:{SH}"]["boxes"]] == ["Sverre"]
report(A, {}, {}, storytel="refused")
assert [b["name"] for b in probs()["storytel"]["boxes"]] == ["Stua"]
assert probs()["storytel"]["server"] is False
with STORE.tx() as db:
    db.execute("UPDATE boxes SET last_seen=? WHERE id=?",
               (time.time() - 25 * 3600, IB))
STORE._held.pop(IB, None)
p = probs()
assert f"away:{IB}" not in p and not any(k.startswith("away") for k in p), \
    "a box away is no problem (the owner, 2026-12-21)"
assert f"parked:{SH}" not in p, "a box away says nothing, not even old news"
conf, left = storytel.configured, storytel.cooldown_left
storytel.configured, storytel.cooldown_left = (lambda: True), (lambda: 3600)
p = probs()["storytel"]
assert p["server"] is True and [b["name"] for b in p["boxes"]] == ["Stua"]
storytel.configured, storytel.cooldown_left = conf, left
report(A, {}, {})
report(B, {}, {})                         # back: the report touches last_seen
assert probs() == {}, "fixed: gone by themselves"
print("6. problems: parked, Storytel refused - a box away > 24 h says "
      "nothing - and gone when fixed OK")

# 7 -------------------------------------------------------------------------
n = STORE.news_listed(E["Barnetimen"], [(f"many{i}", None) for i in range(205)])
assert n == 205
ev = STORE.news_events()
assert len(ev) == store_mod.NEWS_MAX == 200 and ev[0]["item"] == "many0", ev[0]
with STORE.tx() as db:
    db.execute("UPDATE news SET first_at=first_at-?, seen_at=seen_at-? "
               "WHERE entry_id=?", (31 * DAY, 31 * DAY, E["Strømmes"]))
assert not rows_of(E["Strømmes"]), "older than 30 days: out of the feed"
STORE.news_listed(E["Barnetimen"], [("one more", None)])     # prunes
assert E["Strømmes"] not in STORE.news_items(), "and gone from the table"
assert STORE._q("SELECT COUNT(*) AS n FROM news WHERE event=1")[0]["n"] == 200
pwa("POST", f"/boxes/{IA}/ticks", {"add": [], "remove": []})
doc = STORE.doc()
doc["sections"] = [s for s in doc["sections"] if s["id"] != "bok"]
assert pwa("PUT", "/library", doc)[0] == 200
STORE.news_listed(E["Barnetimen"], [("and one", None)])
assert BK not in STORE.news_items() and not rows_of(BK), \
    "an entry gone from the library takes its rows"
print("7. 30 days, 200 rows, an entry's rows go with it OK")

# 8 -------------------------------------------------------------------------
with STORE.tx() as db:
    db.execute("DELETE FROM news WHERE item LIKE 'many%' OR item IN "
               "('one more', 'and one')")
report(A, {}, {SH: {"state": "parked", "parked": {"rounds": 3, "retry_s": 9}}})
# the cap pushed the earlier rows out of the feed (event 0): new ones
STORE.news_listed(E["Barnetimen"], [(fid("ep 6"), "ep 6")])
STORE.news_listed(E["Strømmes"], [(fid("s 3"), "s 3")])
r = feed_news()
assert {x["entry"] for x in r["rows"]} == {E["Barnetimen"], E["Strømmes"]}, \
    r["rows"]
FX = load("news_answer.json")
same_shape(FX, r, "GET /news")
assert {p["kind"] for p in FX["problems"]} == {"parked", "storytel"}
assert {x["kind"] for x in FX["rows"]} == {"episode", "book", "playlist"}
assert {c["state"] for x in FX["rows"] for c in x["boxes"]} == \
    {"have", "wait", "walked", "unknown"}
st, _h, _r = pwa("GET", "/news", host="evil.test")
assert st == 403
st, _h, r2 = pwa("GET", "/news?tz=nonsense")
assert st == 200 and r2["rows"], (st, r2)
for t in ("ep 5", "ep 4", "Bok 3", "Ep 3", "Sommer"):
    assert t not in LOG.getvalue(), f"a title reached the log: {t}"
assert "news: " in LOG.getvalue(), "counts are logged"
print("8. GET /news: the contract's shape, no-store, host check; counts in "
      "the log, never titles OK")

done("server_news")
