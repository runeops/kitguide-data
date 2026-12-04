"""Poll Blizzard's official WoW Forever news feed into news_seen (T-006).

    python3 -m waypoint.news_feed poll --db waypoint.db [--from-file PAGE.json]
    python3 -m waypoint.news_feed unreported --db waypoint.db
    python3 -m waypoint.news_feed mark-reported --db waypoint.db --ids 3,4,5
    python3 -m waypoint.news_feed seed --db waypoint.db [--from-file PAGE.json]

Source: news.blizzard.com's public JSON feed filtered to the Forever product
(no sign-in, no key; Blizzard API credentials are never used here). One
request per poll, page 1 only (the newest 24 items): the feed ignores
offset/feedOffset, so there is no paging; hasNextPage is reported only as
the has_next_page output field (it is true every day, so no warning).
The product filter is not enough on its own ("This Week in WoW" roundups mix
Midnight/retail in), so each item must also name the game ("WoW: Forever",
"WoW Forever", "World of Warcraft®: Forever", "WoW – Forever", ...) in its
title or summary.

news_seen is append-only. One row per (newsUrl, content_hash). An item's
identity is its numeric newsId ("news:24315281"), or "url:<newsUrl>" when the
feed has no usable id; there is no id column, so content_hash carries it:
"<identity>#<sha256>", the sha over url, title, summary (whitespace-collapsed)
and lastUpdated. A living page (the Forever hotfixes article grows in place,
and its dated slug may change) gets a new row for each new version, including
a lastUpdated-only bump; `unreported` marks it is_update when an earlier row
has the same identity (or url). published_at is that version's lastUpdated. New rows have reported_at NULL
(explicitly: the column's DEFAULT would mark them reported). The 5 PM digest
reads `unreported`, writes the digest, then `mark-reported` with those ids.
The only UPDATE anywhere is reported_at NULL -> CT timestamp; ids already
reported are left alone. `seed` polls, then marks every current feed item
reported without listing it (first run, to skip the backlog).

stdout is JSON only; `unreported` prints nothing when there is nothing new.
Errors go to stderr as `news_feed: ...` and exit 2. Nothing is written unless
the whole page parses. The --db file must already exist.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .path_deny import CredentialPathDenied, check_path

FEED_URL = "https://news.blizzard.com/en-us/api/news/blizzard?feedCxpProductIds[]=world-of-warcraft-forever"
OFFICIAL_HOSTS = {"news.blizzard.com", "worldofwarcraft.blizzard.com"}
KIND = "official"            # 'community' is reserved for the daily report's trend scan
TIMEOUT_S = 30
MAX_BYTES = 2_000_000        # page 1 is ~55 KB; anything near this is not the feed
MAX_IDS = 1000
USER_AGENT = "Waypoint/1 (personal WoW Forever tracker)"
CT = ZoneInfo("America/Chicago")
TS_FMT = "%Y-%m-%dT%H:%M:%SZ"
NOW_FMT = "%Y-%m-%d %H:%M:%S"
NOW_RE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
ID_RE = re.compile(r"[0-9]{1,18}")
COLUMNS = {"id", "url", "title", "kind", "published_at", "content_hash", "reported_at"}
# "WoW: Forever", "WoW Forever", "World of Warcraft - Forever" after normalize_name().
FOREVER = re.compile(r"\b(?:World\s+of\s+Warcraft|WoW)\s*(?:[:\-]\s*)?Forever\b", re.I)
MARKS = dict.fromkeys(map(ord, "®™©"), None)
DASHES = {ord(c): "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"}
UNSAFE_URL = re.compile(r"[\s\\]")


class FeedError(ValueError):
    """Feed unreachable or malformed, news_seen missing, or a refused update."""


class FeedPathDenied(FeedError, CredentialPathDenied):
    """path_deny refused --db or --from-file (code CREDENTIAL_PATH_DENIED); exit 2 like any FeedError."""


# ---------- fetch ----------

class OfficialRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to https on an official host (no userinfo/port)."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_official_url(newurl):
            raise FeedError(f"refused redirect ({code}) away from the official feed host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = urllib.request.build_opener(OfficialRedirects)


def read_capped(stream, limit: int) -> bytes:
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise FeedError(f"response larger than {limit} bytes; refusing it")
    return data


def http_get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with OPENER.open(req, timeout=TIMEOUT_S) as resp:
            return read_capped(resp, MAX_BYTES)
    except urllib.error.HTTPError as exc:
        raise FeedError(f"GET feed: HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
        raise FeedError(f"GET feed: {getattr(exc, 'reason', None) or type(exc).__name__}") from exc


def parse_page(raw: bytes, where: str = "feed") -> dict:
    if len(raw) > MAX_BYTES:
        raise FeedError(f"{where}: larger than {MAX_BYTES} bytes; refusing it")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise FeedError(f"{where}: not JSON ({exc})") from exc
    feed = doc.get("feed") if isinstance(doc, dict) else None
    if not isinstance(feed, dict) or not isinstance(feed.get("contentItems"), list) \
            or not isinstance(feed.get("pagination"), dict):
        raise FeedError(f"{where}: expected feed.contentItems[] and feed.pagination")
    return doc


def items_from_page(doc: dict) -> list[dict]:
    return list(doc["feed"]["contentItems"])


def has_next_page(doc: dict) -> bool:
    return doc["feed"]["pagination"].get("hasNextPage") is True


def fetch_feed(opener=http_get, url: str = FEED_URL) -> tuple[list[dict], bool]:
    """GET page 1 only (one request). -> (items, hasNextPage). The feed ignores
    offset/feedOffset (Waypoint live check 2026-11-23 2:16 PM CT), so there is
    no paging; 24 items is plenty for a daily poll."""
    doc = parse_page(opener(url), where="feed")
    return items_from_page(doc), has_next_page(doc)


# ---------- rules ----------

def props_of(entry) -> dict:
    p = entry.get("properties") if isinstance(entry, dict) else None
    if not isinstance(p, dict):
        raise FeedError("content item without properties")
    for key in ("title", "newsUrl", "lastUpdated"):
        if not isinstance(p.get(key), str) or not p[key].strip():
            raise FeedError(f"content item {p.get('newsId')!r}: missing {key}")
    try:
        datetime.strptime(p["lastUpdated"], TS_FMT)
    except ValueError as exc:
        raise FeedError(f"content item {p.get('newsId')!r}: lastUpdated is not {TS_FMT}") from exc
    if p.get("summary") is not None and not isinstance(p["summary"], str):
        raise FeedError(f"content item {p.get('newsId')!r}: summary is not text")
    return p


def normalize_name(text: str) -> str:
    return (text or "").translate(MARKS).translate(DASHES)


def is_forever(p: dict) -> bool:
    return any(FOREVER.search(normalize_name(p.get(k) or "")) for k in ("title", "summary"))


def is_official_url(url: str) -> bool:
    """https + exact official host. No userinfo, port, whitespace or backslash.
    Raises FeedError if the URL cannot be parsed at all."""
    if not isinstance(url, str) or UNSAFE_URL.search(url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise FeedError(f"unparsable url {url[:80]!r}") from exc
    return parts.scheme == "https" and parts.netloc.lower() in OFFICIAL_HOSTS


def _squash(text: str) -> str:
    return " ".join((text or "").split())


NEWS_ID_RE = re.compile(r"[0-9]{1,20}")
SHA_TAIL = 65  # "#" + 64 hex chars


def identity(p: dict) -> str:
    """'news:<newsId>' when the feed gives a numeric id, else 'url:<newsUrl>'."""
    nid = p.get("newsId")
    if isinstance(nid, int) and not isinstance(nid, bool) and nid >= 0:
        nid = str(nid)
    if isinstance(nid, str) and NEWS_ID_RE.fullmatch(nid):
        return f"news:{int(nid)}"
    return f"url:{p['newsUrl']}"


def identity_of_hash(h: str | None) -> str | None:
    """The identity prefix of a content_hash written by this module, else None."""
    if not isinstance(h, str) or len(h) <= SHA_TAIL or h[-SHA_TAIL] != "#":
        return None
    return h[:-SHA_TAIL]


def content_hash(p: dict) -> str:
    """'<identity>#<sha256>' over url, title, summary (whitespace-collapsed) and lastUpdated."""
    basis = [p["newsUrl"], _squash(p["title"]), _squash(p.get("summary") or ""), p["lastUpdated"]]
    digest = hashlib.sha256(json.dumps(basis, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
    return f"{identity(p)}#{digest}"


# ---------- db ----------

def connect(path: str) -> sqlite3.Connection:
    """Open an existing database read-write; never create one."""
    check_path(path, what="--db", error=FeedPathDenied)  # given and resolved, before the isfile / connect
    if not os.path.isfile(path):
        raise FeedError(f"database {os.path.basename(path)!r} does not exist (create it from db/schema.sql)")
    con = sqlite3.connect(f"file:{urllib.parse.quote(os.path.abspath(path))}?mode=rw", uri=True)
    cols = {r[1] for r in con.execute("PRAGMA table_info(news_seen)")}
    if not COLUMNS <= cols:
        con.close()
        raise FeedError(f"news_seen missing or lacks columns {sorted(COLUMNS - cols)} (create it from db/schema.sql)")
    uniques = []
    for _, name, unique, *_ in con.execute("PRAGMA index_list(news_seen)"):
        if unique:
            uniques.append([r[2] for r in con.execute(f"PRAGMA index_info({json.dumps(name)})")])
    if ["url", "content_hash"] not in uniques:
        con.close()
        raise FeedError("news_seen lacks UNIQUE(url, content_hash)")
    return con


def poll(con: sqlite3.Connection, entries: list) -> dict:
    """Validate every entry first, then append new rows in one transaction."""
    res = {"fetched": len(entries), "inserted": 0, "already_seen": 0,
           "skipped_not_forever": 0, "skipped_unofficial_url": 0, "new": [], "current_urls": [], "current_ids": []}
    rows, keys = [], set()
    for entry in entries:
        p = props_of(entry)
        if not is_official_url(p["newsUrl"]):
            res["skipped_unofficial_url"] += 1
            print(f"news_feed: skipped non-official url for {p.get('newsId')!r}", file=sys.stderr)
            continue
        if not is_forever(p):
            res["skipped_not_forever"] += 1
            print(f"news_feed: skipped (not Forever): {p['title']}", file=sys.stderr)
            continue
        key = (p["newsUrl"], content_hash(p))
        if key in keys:
            continue
        keys.add(key)
        rows.append((key[0], p["title"], KIND, p["lastUpdated"], key[1]))
    with con:
        for row in rows:
            cur = con.execute("INSERT OR IGNORE INTO news_seen(url, title, kind, published_at, content_hash, "
                              "reported_at) VALUES (?, ?, ?, ?, ?, NULL)", row)
            if cur.rowcount == 1:
                res["inserted"] += 1
                res["new"].append({"url": row[0], "title": row[1], "published_at": row[3]})
            else:
                res["already_seen"] += 1
    res["current_urls"] = sorted({r[0] for r in rows})
    res["current_ids"] = sorted({identity_of_hash(r[4]) for r in rows})
    return res


def to_ct(utc: str) -> str:
    try:
        dt = datetime.strptime(utc, TS_FMT).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return utc
    return dt.astimezone(CT).strftime("%Y-%m-%d %H:%M %Z")


def unreported(con: sqlite3.Connection) -> list[dict]:
    """Unreported official rows in publish order. is_update: an earlier row has the
    same identity (newsId, else url) or the same url (a living page changed)."""
    con.create_function("wp_identity", 1, identity_of_hash, deterministic=True)
    cur = con.execute("SELECT n.id, n.url, n.title, n.published_at, n.content_hash, "
                      "EXISTS(SELECT 1 FROM news_seen o WHERE o.id < n.id AND (o.url = n.url OR "
                      "wp_identity(o.content_hash) = wp_identity(n.content_hash))) "
                      "FROM news_seen n WHERE n.kind = ? AND n.reported_at IS NULL "
                      "ORDER BY n.published_at, n.id", (KIND,))
    return [{"id": i, "url": u, "title": t, "published_at": p, "published_ct": to_ct(p),
             "content_hash": h, "is_update": bool(upd)}
            for i, u, t, p, h, upd in cur.fetchall()]


def now_ct() -> str:
    return datetime.now(CT).strftime(NOW_FMT)


def check_now(now: str) -> str:
    if not isinstance(now, str) or not NOW_RE.fullmatch(now):
        raise FeedError("--now must look like YYYY-MM-DD HH:MM:SS (America/Chicago)")
    try:
        datetime.strptime(now, NOW_FMT)
    except ValueError as exc:
        raise FeedError("--now is not a real date/time") from exc
    return now


def parse_ids(text: str) -> list[int]:
    parts = text.split(",")
    if not text or len(parts) > MAX_IDS or not all(ID_RE.fullmatch(x) for x in parts):
        raise FeedError(f"--ids must be 1-{MAX_IDS} comma-separated positive integers, e.g. 3,4,5")
    return [int(x) for x in parts]


def mark_reported(con: sqlite3.Connection, ids, now: str | None = None) -> int:
    """reported_at NULL -> now on these official rows. Ids already reported are
    a no-op. Any unknown or non-official id: change nothing, raise."""
    ids = sorted({int(i) for i in ids})
    if not ids:
        return 0
    now = check_now(now) if now is not None else now_ct()
    marks = ",".join("?" * len(ids))
    with con:
        found = con.execute(f"SELECT COUNT(*) FROM news_seen WHERE id IN ({marks}) AND kind = ?",
                            [*ids, KIND]).fetchone()[0]
        if found != len(ids):
            raise FeedError(f"{len(ids) - found} of {len(ids)} ids are unknown or not '{KIND}'; nothing marked")
        cur = con.execute(f"UPDATE news_seen SET reported_at = ? WHERE id IN ({marks}) "
                          f"AND kind = ? AND reported_at IS NULL", [now, *ids, KIND])
    return cur.rowcount


def seed(con: sqlite3.Connection, urls, now: str | None = None, ids=()) -> int:
    """Mark unreported official rows of these current feed items (by url or identity) reported."""
    urls, ids = sorted(set(urls)), sorted(set(i for i in ids if i))
    if not urls and not ids:
        return 0
    now = check_now(now) if now is not None else now_ct()
    con.create_function("wp_identity", 1, identity_of_hash, deterministic=True)
    um, im = ",".join("?" * len(urls)) or "NULL", ",".join("?" * len(ids)) or "NULL"
    with con:
        cur = con.execute(f"UPDATE news_seen SET reported_at = ? WHERE kind = ? AND reported_at IS NULL "
                          f"AND (url IN ({um}) OR wp_identity(content_hash) IN ({im}))", [now, KIND, *urls, *ids])
    return cur.rowcount


# ---------- cli ----------

def _load(args) -> tuple[list[dict], bool]:
    if args.from_file:
        check_path(args.from_file, what="--from-file", error=FeedPathDenied)  # before the open
        with open(args.from_file, "rb") as fh:
            doc = parse_page(read_capped(fh, MAX_BYTES), os.path.basename(args.from_file))
        entries, more = items_from_page(doc), has_next_page(doc)
    else:
        entries, more = fetch_feed()
    if not entries:
        raise FeedError("feed returned 0 items (product filter broken?); nothing written")
    return entries, more


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.news_feed", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, text in (("poll", "fetch page 1 and append new Forever items"),
                       ("seed", "poll, then mark every current feed item reported without listing it")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--db", required=True)
        p.add_argument("--from-file", help="read one saved feed page instead of the network")
        if name == "seed":
            p.add_argument("--now", help="timestamp to store (default: now in America/Chicago)")
    u = sub.add_parser("unreported", help="print unreported official rows (JSON), or nothing")
    u.add_argument("--db", required=True)
    m = sub.add_parser("mark-reported", help="set reported_at on these ids after the digest is written")
    m.add_argument("--db", required=True)
    m.add_argument("--ids", required=True, help="comma-separated news_seen ids from `unreported`")
    m.add_argument("--now", help="timestamp to store (default: now in America/Chicago)")
    args = ap.parse_args(argv)
    try:
        if getattr(args, "now", None) is not None:
            check_now(args.now)
        ids = parse_ids(args.ids) if args.cmd == "mark-reported" else None
        con = connect(args.db)
        try:
            if args.cmd in ("poll", "seed"):
                entries, more = _load(args)
                res = poll(con, entries)
                urls, ids = res.pop("current_urls"), res.pop("current_ids")
                res["has_next_page"] = more
                if args.cmd == "seed":
                    res = {k: v for k, v in res.items() if k != "new"}
                    res["seeded"] = seed(con, urls, args.now, ids)
                print(json.dumps(res, ensure_ascii=False, indent=1))
            elif args.cmd == "unreported":
                rows = unreported(con)
                if rows:
                    print(json.dumps(rows, ensure_ascii=False, indent=1))
            else:
                print(json.dumps({"marked": mark_reported(con, ids, args.now)}))
        finally:
            con.close()
    except (FeedError, OSError, sqlite3.Error, ValueError, OverflowError) as exc:
        print(f"news_feed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
