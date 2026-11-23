"""Poll Blizzard's official WoW Forever news feed into news_seen (T-006).

    python3 -m waypoint.news_feed poll --db waypoint.db [--from-file PAGE.json]
    python3 -m waypoint.news_feed unreported --db waypoint.db
    python3 -m waypoint.news_feed mark-reported --db waypoint.db --ids 3,4,5

Source: news.blizzard.com's public JSON feed filtered to the Forever product
(no sign-in, no key; Blizzard API credentials are never used here). Pages are
followed while feed.pagination.hasNextPage is true, asking for the next
`offset`. The product filter is not enough on its own ("This Week in WoW"
roundups mix Midnight/retail in), so each item must also name the game
("WoW: Forever" / "World of Warcraft: Forever") in its title or summary.

news_seen is append-only. One row per (newsUrl, content_hash); the hash covers
url, title, summary and lastUpdated, so a living page (the Forever hotfixes
article) gets a new row when it changes. New rows have reported_at NULL; the
5 PM digest reads `unreported`, writes the digest, then `mark-reported` with
exactly those ids (the only UPDATE: reported_at NULL -> CT timestamp).

stdout is JSON only; `unreported` prints nothing when there is nothing new.
Errors go to stderr and exit 2. Nothing is written unless the whole poll parses.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

FEED_URL = "https://news.blizzard.com/en-us/api/news/blizzard?feedCxpProductIds[]=world-of-warcraft-forever"
OFFICIAL_HOSTS = {"news.blizzard.com", "worldofwarcraft.blizzard.com"}
KIND = "official"            # 'community' is reserved for the daily report's trend scan
MAX_PAGES = 10
PAUSE_S = 1.1
TIMEOUT_S = 30
USER_AGENT = "Waypoint/1 (personal WoW Forever tracker)"
CT = ZoneInfo("America/Chicago")
FOREVER = re.compile(r"\b(?:World\s+of\s+Warcraft|WoW)\s*:\s*Forever\b", re.I)
TS_FMT = "%Y-%m-%dT%H:%M:%SZ"
COLUMNS = {"id", "url", "title", "kind", "published_at", "content_hash", "reported_at"}


class FeedError(ValueError):
    """Feed unreachable or malformed, news_seen missing, or a refused update."""


# ---------- fetch ----------

def http_get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        raise FeedError(f"GET {url}: HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise FeedError(f"GET {url}: {getattr(exc, 'reason', exc)}") from exc


def parse_page(raw: bytes, where: str = "feed") -> dict:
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


def next_page_url(base: str, pagination: dict) -> str:
    try:
        offset, limit = int(pagination.get("offset", 0)), int(pagination["limit"])
    except (KeyError, TypeError, ValueError) as exc:
        raise FeedError(f"feed.pagination has no usable offset/limit: {pagination!r}") from exc
    if limit <= 0:
        raise FeedError(f"feed.pagination.limit is {limit}")
    return f"{base}&offset={offset + limit}"


def fetch_feed(opener=http_get, url: str = FEED_URL, max_pages: int = MAX_PAGES,
               pause_s: float = PAUSE_S, sleep=time.sleep) -> tuple[list[dict], dict]:
    """GET every page while hasNextPage. -> (items, info). Stops (flagged) if a
    page repeats only ids already seen, so an ignored offset can't loop."""
    items, seen_ids, info = [], set(), {"pages": 0, "pagination_stalled": False}
    page_url = url
    while True:
        if info["pages"] >= max_pages:
            raise FeedError(f"more than {max_pages} pages; refusing to keep paging")
        if info["pages"]:
            sleep(pause_s)
        doc = parse_page(opener(page_url), where=f"page {info['pages'] + 1}")
        info["pages"] += 1
        page_items = items_from_page(doc)
        ids = {str((i.get("properties") or {}).get("newsId")) for i in page_items if isinstance(i, dict)}
        if info["pages"] > 1 and ids and ids <= seen_ids:
            info["pagination_stalled"] = True
            break
        items.extend(page_items)
        seen_ids |= ids
        pagination = doc["feed"]["pagination"]
        if pagination.get("hasNextPage") is not True or not page_items:
            break
        page_url = next_page_url(url, pagination)
    return items, info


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
        raise FeedError(f"content item {p.get('newsId')!r}: lastUpdated {p['lastUpdated']!r} "
                        f"is not {TS_FMT}") from exc
    if p.get("summary") is not None and not isinstance(p["summary"], str):
        raise FeedError(f"content item {p.get('newsId')!r}: summary is not text")
    return p


def is_forever(p: dict) -> bool:
    return bool(FOREVER.search(p.get("title") or "") or FOREVER.search(p.get("summary") or ""))


def is_official_url(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and (parts.hostname or "").lower() in OFFICIAL_HOSTS


def content_hash(p: dict) -> str:
    basis = [p["newsUrl"], p["title"], p.get("summary") or "", p["lastUpdated"]]
    return hashlib.sha256(json.dumps(basis, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


# ---------- db ----------

def connect(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path)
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
           "skipped_not_forever": 0, "skipped_unofficial_url": 0, "new": []}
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
    return res


def to_ct(utc: str) -> str:
    try:
        dt = datetime.strptime(utc, TS_FMT).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return utc
    return dt.astimezone(CT).strftime("%Y-%m-%d %H:%M %Z")


def unreported(con: sqlite3.Connection) -> list[dict]:
    cur = con.execute("SELECT id, url, title, published_at, content_hash FROM news_seen "
                      "WHERE kind = ? AND reported_at IS NULL ORDER BY published_at, id", (KIND,))
    return [{"id": i, "url": u, "title": t, "published_at": p, "published_ct": to_ct(p), "content_hash": h}
            for i, u, t, p, h in cur.fetchall()]


def now_ct() -> str:
    return datetime.now(CT).strftime("%Y-%m-%d %H:%M:%S")


def mark_reported(con: sqlite3.Connection, ids, now: str | None = None) -> int:
    """Set reported_at on exactly these unreported official rows, or change nothing."""
    ids = sorted({int(i) for i in ids})
    if not ids:
        return 0
    now = now or now_ct()
    marks = ",".join("?" * len(ids))
    with con:
        cur = con.execute(f"UPDATE news_seen SET reported_at = ? WHERE id IN ({marks}) "
                          f"AND kind = ? AND reported_at IS NULL", [now, *ids, KIND])
        if cur.rowcount != len(ids):
            raise FeedError(f"{len(ids) - cur.rowcount} of {len(ids)} ids are unknown, not '{KIND}', "
                            "or already reported; nothing marked")
    return cur.rowcount


# ---------- cli ----------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.news_feed", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("poll", help="fetch the feed and append new Forever items")
    p.add_argument("--db", required=True)
    p.add_argument("--from-file", help="read one saved feed page instead of the network")
    u = sub.add_parser("unreported", help="print unreported official rows (JSON), or nothing")
    u.add_argument("--db", required=True)
    m = sub.add_parser("mark-reported", help="set reported_at on these ids after the digest is written")
    m.add_argument("--db", required=True)
    m.add_argument("--ids", required=True, help="comma-separated news_seen ids from `unreported`")
    m.add_argument("--now", help="timestamp to store (default: now in America/Chicago)")
    args = ap.parse_args(argv)
    try:
        con = connect(args.db)
        try:
            if args.cmd == "poll":
                if args.from_file:
                    with open(args.from_file, "rb") as fh:
                        entries, info = items_from_page(parse_page(fh.read(), args.from_file)), {"pages": 1}
                else:
                    entries, info = fetch_feed()
                if info.get("pagination_stalled"):
                    print("news_feed: warning: next page repeated page 1; stopped paging", file=sys.stderr)
                res = poll(con, entries)
                res.update(info)
                print(json.dumps(res, ensure_ascii=False, indent=1))
            elif args.cmd == "unreported":
                rows = unreported(con)
                if rows:
                    print(json.dumps(rows, ensure_ascii=False, indent=1))
            else:
                try:
                    ids = [int(x) for x in args.ids.split(",") if x.strip()]
                except ValueError as exc:
                    raise FeedError(f"--ids must be comma-separated integers ({exc})") from exc
                print(json.dumps({"marked": mark_reported(con, ids, args.now)}))
        finally:
            con.close()
    except (FeedError, OSError, sqlite3.Error) as exc:
        print(f"news_feed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
