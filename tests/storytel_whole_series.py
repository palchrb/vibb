#!/usr/bin/env python3
"""A Storytel series entry on "Hele serien" (owner 2026-12-15).

Per series entry the parent picks the hearted books (the default, today's
bookshelf listing) or the whole series from Storytel's catalog. Pins:

  1. a catalog page keeps only released abooks in the subscription, keyed
     by the ITEM's id (the consumable id), never the abook format's id;
     h/m/s become ms; the cover falls back to the item's;
  2. the jwt's store claim: the pages go with ?store= and NO
     Authorization; every page is read, joined, deduped and sorted;
  3. no claim: the bearer goes instead, one fresh token on a 401;
  4. anything less than a whole read raises (a failed page, a repeated
     or odd page token, fewer items than totalCount, nothing listable,
     the time budget) and sync then leaves the last listing alone; the
     caps keep what they read;
  5. a count on the whole series counts from the child's book onward
     (book 10 of 22 with 3 -> 10-12), the first N with no bookmark, the
     book after the last finished one when the queue ran out; all = all;
  6. back to the hearted books: the downloaded books that are not hearted
     go (mp3, .part, jpg), the hearted ones, the series face and the
     bookmark stay; later shelf syncs delete nothing (today's rule);
  7. libdoc keeps "storytel": "series" on a series entry only, and an
     entry without it normalizes to exactly today's keys;
  8. the sweep: the choice is part of what a round remembers (a switch
     is a change the next save round takes up), and the command line and
     the status row carry "series".

Own fixtures, built here; no network: storytel._request / login /
asset_url / _download are faked."""
import base64
import json
import os
import shutil
import sys
import tempfile
import urllib.parse

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "pi"))
CACHE = tempfile.mkdtemp()
STATE = tempfile.mkdtemp()
os.environ["VIBB_CACHE"] = CACHE
os.environ["VIBB_STATE"] = STATE
os.environ["VIBB_SERVER_FILE"] = ""          # never the linked branch here
os.environ["VIBB_STORYTEL_CREDS"] = os.path.join(STATE, "creds.json")

from vibb import storytel as st, library, libdoc  # noqa: E402

SID = "7001"
TARGET = st.series_target(SID)


def jwt_with(claims):
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    return "eyJhbGciOiJIUzI1NiJ9." + body.rstrip("=") + ".c2lnbmF0dXJl"


def item(n, order=None, fmt=None, avail="sub", released=True, dur=(0, 30, 5),
         cover=True, title=None):
    """One catalog item: consumable id 81xx, format id f-81xx (a
    different id space on purpose), bookId 9xxxx."""
    f = {"id": f"f-{8100 + n}", "type": fmt or "abook",
         "isReleased": released, "isLockedContent": n == 3,
         "isGeoRestricted": False}
    if cover:
        f["cover"] = {"url": f"http://img.example.invalid/{8100 + n}.jpg"}
    if avail == "sub":
        f["availabilityInfo"] = [{"type": "subscription", "isReleased": True},
                                 {"type": "purchase", "isReleased": True}]
    elif avail == "buy":
        f["availabilityInfo"] = [{"type": "purchase", "isReleased": True}]
    elif avail == "later":
        f["availabilityInfo"] = [{"type": "subscription", "isReleased": False}]
    # avail None: no availabilityInfo at all
    return {"resultType": "book", "id": str(8100 + n), "bookId": 90000 + n,
            "title": title or f"Bok {n:02d}",
            "deepLink": f"storytel://books/{90000 + n}",
            "formats": [f],
            "seriesInfo": {"id": SID, "name": "Tullserien",
                           "orderInSeries": n if order is None else order},
            "duration": {"hours": dur[0], "minutes": dur[1],
                         "seconds": dur[2]},
            "cover": {"url": f"http://img.example.invalid/item-{8100 + n}.jpg"},
            "kidsBook": True}


def page(items, total, nxt):
    p = {"id": SID, "title": "Tullserien", "totalCount": total,
         "items": items,
         "listMetadata": {"type": "series", "imageUrl": {
             "url": "http://img.example.invalid/series-7001.jpg"}}}
    if nxt is not None:
        p["nextPageToken"] = nxt
    return p


def series_pages(n_books, per=10):
    """A plain series of n_books listable books, `per` a page."""
    items = [item(i) for i in range(1, n_books + 1)]
    out = {}
    for start in range(0, n_books, per):
        nxt = str(start + per) if start + per < n_books else None
        out[str(start) if start else None] = page(items[start:start + per],
                                                  n_books, nxt)
    return out


# --- the HTTP seam ----------------------------------------------------------
CALLS = []
SEAM = {"pages": {}, "status": {}, "401_once": False}


def fake_request(url, method="GET", headers=None, data=None, timeout=15,
                 follow=True):
    CALLS.append({"url": url, "headers": dict(headers or {})})
    u = urllib.parse.urlsplit(url)
    assert u.path == f"/explore/lists/series/{SID}", url
    q = dict(urllib.parse.parse_qsl(u.query))
    if SEAM["401_once"] and (headers or {}).get("Authorization"):
        SEAM["401_once"] = False
        return 401, {}, b"expired"
    tok = q.get("nextPageToken")
    if tok in SEAM["status"]:
        return SEAM["status"][tok], {}, b"{}"
    p = SEAM["pages"].get(tok)
    if p is None:
        return 404, {}, b"{}"
    return 200, {}, json.dumps(p).encode()


LOGINS = []
JWTS = {"next": jwt_with({"store": "STHP-NO", "sub": "x"})}


def fake_login():
    jwt = JWTS["next"] if not LOGINS else JWTS["next"] + str(len(LOGINS))
    LOGINS.append(jwt)
    st._session_save(jwt, st.time.time() + 3600, "login")
    return jwt


def fresh_session(jwt):
    JWTS["next"] = jwt
    LOGINS.clear()
    st._jwt["value"] = None
    try:
        os.remove(st._SESSION_FILE)
    except OSError:
        pass


st._request = fake_request
st.login = fake_login

DOWNLOADS = []


def fake_download(url, dest, timeout=120, resume=False):
    DOWNLOADS.append(os.path.basename(dest))
    with open(dest, "wb") as f:
        f.write(b"\xff\xfb audio")


st._download = fake_download
st.asset_url = lambda cid, timeout=15: f"https://cdn.example.invalid/{cid}?t=SIG"
st._free_bytes = lambda p: 1 << 40

# 1 --------------------------------------------------------------------------
raw = page([item(1, dur=(1, 2, 3)),
            item(2, fmt="ebook"),                     # ebook only
            item(3, released=False),                  # not out yet
            item(4, avail="buy"),                     # purchase only
            item(5, avail="later"),                   # not yet in the sub
            item(6, avail=None, cover=False),         # nothing more known
            {"id": "../x", "formats": [{"type": "abook"}]},   # not a file name
            "junk"], 8, None)
books, facts = st.normalize_series_page(raw)
assert [b["consumable_id"] for b in books] == ["8101", "8106"], books
b1 = books[0]
assert b1["consumable_id"] == "8101" and "f-" not in b1["consumable_id"]
assert b1["duration_ms"] == (3600 + 120 + 3) * 1000, b1
assert b1["cover"] == "http://img.example.invalid/8101.jpg"
assert books[1]["cover"] == "http://img.example.invalid/item-8106.jpg", \
    "no format cover: the item's"
assert b1["order"] == 1 and b1["kids"] is True and b1["title"] == "Bok 01"
assert set(b1) == {"consumable_id", "title", "order", "duration_ms", "cover",
                   "kids", "locked", "geo"}, "the shelf's own book shape"
assert facts == {"name": "Tullserien",
                 "cover": "http://img.example.invalid/series-7001.jpg",
                 "total": 8, "items": 8, "next": None}, facts
for bad in ([], {"items": None}, {"title": "x"}):
    try:
        st.normalize_series_page(bad)
        raise AssertionError(f"accepted {bad!r}")
    except ValueError:
        pass
print("1. a catalog page: released subscription abooks, keyed by item id OK")

# 2 --------------------------------------------------------------------------
assert st._store_claim(jwt_with({"store": "STHP-NO"})) == "STHP-NO"
for j in (jwt_with({"sub": "x"}), jwt_with({"store": "a/b"}),
          jwt_with({"store": "x" * 33}), jwt_with(["store"]), "nojwt",
          "a.!!!.c", None):
    assert st._store_claim(j) is None, j
p1 = page([item(i, order=11 - i) for i in range(1, 11)], 14, "10")  # reversed
p2 = page([item(i) for i in (11, 12, 13)] + [item(5, order=6)], 14, "")
SEAM["pages"] = {None: p1, "10": p2}
fresh_session(jwt_with({"store": "STHP-NO"}))
CALLS.clear()
got = st.series_list(SID)
assert len(CALLS) == 2, CALLS
for c in CALLS:
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(c["url"]).query))
    assert q["store"] == "STHP-NO" and q["includeFormats"] == "abook" \
        and q["orderBy"] == "seriesOrder" and q["kidsMode"] == "false" \
        and q["includeListDetails"] == "true", q
    assert c["headers"] == {"Accept": "application/vnd.storytel.explore-v21+json"}, \
        "the store claim's pages carry no Authorization"
assert "nextPageToken" not in CALLS[0]["url"]
assert "nextPageToken=10" in CALLS[1]["url"]
ids = [b["consumable_id"] for b in got["books"]]
assert len(ids) == 13 and len(set(ids)) == 13, "item 8105 twice: first sighting"
orders = [b["order"] for b in got["books"]]
assert orders == sorted(orders), orders
assert ids[:2] == ["8110", "8109"] and ids[-3:] == ["8111", "8112", "8113"], ids
assert got["name"] == "Tullserien"
assert got["cover"] == "http://img.example.invalid/series-7001.jpg"
print("2. the store claim: every page, no Authorization, joined and sorted OK")

# 3 --------------------------------------------------------------------------
SEAM["pages"] = series_pages(12)
fresh_session(jwt_with({"sub": "no-store-here"}))
CALLS.clear()
SEAM["401_once"] = True
got = st.series_list(SID)
assert len(got["books"]) == 12
assert all("store=" not in c["url"] for c in CALLS)
assert CALLS[0]["headers"]["Authorization"].startswith("Bearer ")
assert CALLS[1]["headers"]["Authorization"] != CALLS[0]["headers"]["Authorization"], \
    "a 401 asks for a fresh token once"
assert len(LOGINS) == 2 and len(CALLS) == 3, (LOGINS, len(CALLS))
assert CALLS[1]["headers"]["Accept"] == st.SERIES_ACCEPT
print("3. no store claim: the bearer, one fresh token on a 401 OK")

# 4 --------------------------------------------------------------------------
fresh_session(jwt_with({"store": "STHP-NO"}))


def raises(pages=None, status=None, **patch):
    SEAM["pages"], SEAM["status"] = pages or {}, status or {}
    old = {k: getattr(st, k) for k in patch}
    for k, v in patch.items():
        setattr(st, k, v)
    try:
        st.series_list(SID)
    except (OSError, ValueError, RuntimeError) as e:
        return str(e)
    finally:
        for k, v in old.items():
            setattr(st, k, v)
        SEAM["status"] = {}
    raise AssertionError("a partial read was accepted")


good = series_pages(14)
raises(dict(good, **{"10": None}))                          # page 2 gone (404)
raises(good, status={"10": 503})                            # page 2 fails
loop = dict(good)
loop["10"] = page([item(i) for i in range(11, 15)], 30, "10")
raises(loop)                                                # repeated token
odd = dict(good)
odd[None] = dict(good[None], nextPageToken="x" * 257)
raises(odd)                                                 # odd token
short = {None: page([item(i) for i in range(1, 11)], 14, None)}
assert "10 of 14" in raises(short)                          # short read
raises({None: page([item(1, fmt="ebook")], 1, None)})       # nothing listable
raises(good, SERIES_BUDGET_S=0.0)                           # out of time
# the caps keep what they read: no short-read refusal
SEAM["pages"] = series_pages(14)
st.MAX_SERIES_PAGES = 1
assert len(st.series_list(SID)["books"]) == 10
st.MAX_SERIES_PAGES = 40
st.MAX_SERIES_BOOKS = 12
assert [b["consumable_id"] for b in st.series_list(SID)["books"]] == \
    [str(8100 + i) for i in range(1, 13)]
st.MAX_SERIES_BOOKS = 300

# ...and sync keeps the last listing whole: nothing written, nothing fetched
SEAM["pages"] = series_pages(14)
st.sync(TARGET, 2, "series")
before = open(os.path.join(st.cache_dir(TARGET), "shelf.json")).read()
assert json.loads(before)["source"] == "series"
assert len(json.loads(before)["books"]) == 14
DOWNLOADS.clear()
SEAM["pages"] = short
try:
    st.sync(TARGET, 2, "series")
    raise AssertionError("a short read must fail the sync")
except ValueError:
    pass
assert open(os.path.join(st.cache_dir(TARGET), "shelf.json")).read() == before
assert not DOWNLOADS
shutil.rmtree(st.cache_dir(TARGET))
print("4. a partial read raises and keeps the last list; caps keep theirs OK")

# 5 --------------------------------------------------------------------------
SEAM["pages"] = series_pages(22)
D = st.cache_dir(TARGET)
BM =os.path.join(STATE, libdoc.state_key(TARGET) + ".json")


def mp3s():
    return sorted(f[:-4] for f in os.listdir(D) if f.endswith(".mp3"))


def bookmark(doc):
    with open(BM, "w") as f:
        json.dump(doc, f)


st.sync(TARGET, 3, "series")                       # no bookmark: the first 3
assert mp3s() == ["8101", "8102", "8103"], mp3s()
shelf = st.read_shelf(TARGET)
assert shelf["source"] == "series" and len(shelf["books"]) == 22
shutil.rmtree(D)
bookmark({"url": os.path.join(D, "8110.mp3"), "pos": 300.0, "id": "8110",
          "episodes": {"8110": {"pos": 300.0, "url": os.path.join(D, "8110.mp3")}}})
st.sync(TARGET, 3, "series")
assert mp3s() == ["8110", "8111", "8112"], "book 10 of 22 with 3: 10-12"
bookmark({"url": os.path.join(D, "8121.mp3"), "pos": 3.0, "id": None})
st.sync(TARGET, 3, "series")                       # by the file, near the end
assert mp3s() == ["8110", "8111", "8112", "8121", "8122"], mp3s()
shutil.rmtree(D)
# the queue ran out after book 12: the player kept only the done records
bookmark({"updated": 5, "episodes": {
    "8111": {"pos": 1800, "url": "x", "updated": 100, "done": True},
    "8112": {"pos": 1800, "url": "y", "updated": 200, "done": True},
    "8101": {"pos": 1800, "url": "z", "updated": 50, "done": True}}})
st.sync(TARGET, 3, "series")
assert mp3s() == ["8113", "8114", "8115"], mp3s()
assert st.series_window(TARGET, [str(8100 + i) for i in range(1, 23)], -1) \
    == [str(8100 + i) for i in range(1, 23)]
os.remove(BM)
st.sync(TARGET, -1, "series")
assert len(mp3s()) == 22, "all is all"
# the hearted books' count is untouched: the first N, bookmark or not
bookmark({"url": "", "pos": 3.0, "id": "8110"})
assert st.series_window(TARGET, ["8109", "8110", "8111"], 1) == ["8110"]
print("5. a whole series downloads N from the child's book onward OK")

# 6 --------------------------------------------------------------------------
SHELF = {"items": {
    "a": {"model": {"id": "8102", "title": "Bok 02",
                    "seriesInfo": {"id": SID, "name": "Tullserien",
                                   "orderInSeries": 2},
                    "formats": [{"type": "abook", "id": "f-8102",
                                 "durationInMilliseconds": 1000}]}},
    "b": {"model": {"id": "8105", "title": "Bok 05",
                    "seriesInfo": {"id": SID, "name": "Tullserien",
                                   "orderInSeries": 5},
                    "formats": [{"type": "abook", "id": "f-8105",
                                 "durationInMilliseconds": 1000}]}},
    "c": {"model": {"id": "5", "title": "Annen bok", "seriesInfo": {},
                    "formats": [{"type": "abook", "id": "5"}]}}}}
SHELF_NOW = {"raw": SHELF}
st.bookshelf_cached = lambda ttl=0: SHELF_NOW["raw"]
for f in ("cover.jpg", "8103.jpg", "8104.mp3.part", "8102.jpg"):
    open(os.path.join(D, f), "wb").close()
bm_before = open(BM).read()
st.sync(TARGET, -1)                                 # back to the hearted books
assert mp3s() == ["8102", "8105"], mp3s()
left = sorted(os.listdir(D))
assert left == ["8102.jpg", "8102.mp3", "8105.jpg", "8105.mp3", "cover.jpg",
                "shelf.json"], left
shelf = st.read_shelf(TARGET)
assert "source" not in shelf, "a shelf listing is written as before"
assert [b["consumable_id"] for b in shelf["books"]] == ["8102", "8105"]
assert open(BM).read() == bm_before, "the bookmark stays"
# a later shelf sync is today's: an un-hearted book's mp3 is not touched
open(os.path.join(D, "8199.mp3"), "wb").close()
st.sync(TARGET, -1)
assert "8199" in mp3s()
os.remove(os.path.join(D, "8199.mp3"))
# back with none of the series hearted: the list empties, the books go —
# unless the shelf came back empty, which is not trusted
st.sync(TARGET, -1, "series")
assert len(mp3s()) == 22
SHELF_NOW["raw"] = {"items": {}}
st.sync(TARGET, -1)
assert len(mp3s()) == 22 and st.read_shelf(TARGET)["source"] == "series"
SHELF_NOW["raw"] = {"items": {"c": SHELF["items"]["c"]}}
st.sync(TARGET, -1)
assert mp3s() == [] and st.read_shelf(TARGET)["books"] == []
assert os.path.exists(os.path.join(D, "cover.jpg")) and os.path.exists(BM)
print("6. back to the hearted books deletes only the unhearted downloads OK")

# 7 --------------------------------------------------------------------------
def norm(entries):
    return libdoc.normalize_library(
        {"sections": [{"name": "Bøker", "entries": entries}]})["sections"][0]["entries"]


e_plain, e_shelf, e_whole = norm([
    {"name": "A", "target": "storytel:series:1"},
    {"name": "B", "target": "storytel:series:2", "storytel": "shelf"},
    {"name": "C", "target": "storytel:series:3", "storytel": "series"}])
assert list(e_plain) == ["id", "name", "target", "order", "cache", "resume"]
assert e_shelf.keys() == e_plain.keys(), "the default is never stored"
assert e_whole["storytel"] == "series"
assert norm([e_whole]) == [e_whole], "it survives a second normalize"
for bad in ({"name": "D", "target": "storytel:book:9", "storytel": "series"},
            {"name": "E", "target": "https://radio.nrk.no/podkast/x",
             "storytel": "series"},
            {"name": "F", "target": "storytel:series:4", "storytel": "all"},
            {"name": "G", "target": "storytel:series:4", "storytel": 1},
            {"name": "H", "target": "storytel:series:4", "storytel": ["series"]}):
    try:
        norm([bad])
        raise AssertionError(f"accepted {bad}")
    except ValueError:
        pass
print("7. libdoc keeps the whole series on series entries only OK")

# 8 --------------------------------------------------------------------------
shelf_e = {"target": "storytel:series:5", "cache": 3}
whole_e = dict(shelf_e, storytel="series")
assert library._sync_key(shelf_e) == 3
assert library._sync_key(whole_e) == "3|series"
assert library._sync_key({"target": "https://x/feed", "cache": 0}) == 0
assert library._storytel_args(shelf_e, 3) == ["sync", "storytel:series:5", "3"]
assert library._storytel_args(whole_e, 3) == \
    ["sync", "storytel:series:5", "3", "series"]
library._SYNCED.clear()
library._SYNCED.update({"storytel:series:5": 3})
assert library._changed([whole_e]) == [whole_e], "a switch is a change"
assert library._changed([shelf_e]) == []
lst = [{"target": "a", "cache": 1}, whole_e]
library._SYNCED["a"] = 1
assert library._fresh_first(lst) == 1 and lst[0] is whole_e
library._SYNCED["storytel:series:5"] = "3|series"
library._synced_save()
library._SYNCED.clear()
library._synced_load()
assert library._SYNCED == {"storytel:series:5": "3|series", "a": 1}, \
    library._SYNCED
assert library._changed([whole_e]) == [] and library._changed([shelf_e])
# the status row: the window from the child's book, and the running sync
library.load_library = lambda: {"sections": [{"entries": [
    {"id": "w", "name": "W", "target": TARGET, "cache": 3,
     "storytel": "series"}]}]}
st.sync(TARGET, 3, "series")              # bookmark at 8110, 22 listed
library._NOW["sync"] = ["sync", TARGET, "3", "series"]
row = library._entry_status(library.load_library()["sections"][0]["entries"][0], {})
assert row["want"] == 3 and row["have"] == 3 and row["state"] == "done", row
os.remove(os.path.join(D, "8112.mp3"))
row = library._entry_status(library.load_library()["sections"][0]["entries"][0], {})
assert row == {"unit": "books", "want": 3, "have": 2, "state": "partial",
               "active": True}, row
library._NOW["sync"] = None
print("8. the sweep remembers the choice; argv and status carry it OK")

print("\nSTORYTEL WHOLE SERIES OK")
