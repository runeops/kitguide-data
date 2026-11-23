"""Fetch and load cached us-111 auction prices (T-002 item 2, T-004).

    python3 -m waypoint.ah_prices --out PATH [--db PATH | --no-db]
    python3 -m waypoint.ah_prices --load PATH [--db PATH]

--out fetches the writ ids plus Rugged Leather 8170 and Cured Rugged Hide 15407
(T-004), writes the cache file, then appends one ah_prices row per priced item
to waypoint.db (house us-111 only; rows with the same item / house / scanned_at
/ source are skipped, never updated). --load appends an existing cache file.
The database must already exist ($WAYPOINT_DB or /workspace/waypoint/waypoint.db);
it is never created here.

Source: forever-ah.com's public JSON API (no key, read-only; it asks for about
one request a second, caching, and credit to "Forever AH" and Blizzard's
Battle.net API). Docs: https://forever-ah.com/api/ . The house is found by
region "us" + house_id 111 in /v1/houses, never by ruleset_id (every house is
tagged 2 there). Prices come from /v1/houses/{key}/market?ids=... (at most 100
ids per request). This is the only module that touches the network; the
daily snapshot reads the cached file offline.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.request

from .schema_check import SchemaError, validate_or_raise

API = "https://forever-ah.com/v1"
HOUSE = "us-111"           # US Normal Alliance (WAYPOINT.md). us-110 is PvP Alliance: never.
REGION, HOUSE_ID = "us", 111
HOUSE_KEY = 3              # forever-ah's key for us-111 (23 Nov 2026); a change fails loudly
MAX_IDS = 100
PAUSE_S = 1.1
USER_AGENT = "Waypoint/1 (personal WoW Forever tracker; ~1 req/s)"
SCHEMA = "v1/ah-prices.schema.json"
# T-004: verified on us-111 with the Forever AH connector, 23 Nov 2026 2:08 PM CT. Do not swap ids.
LEATHER = {8170: "Rugged Leather", 15407: "Cured Rugged Hide"}
DB_SOURCE = "forever-ah"
DEFAULT_DB = "/workspace/waypoint/waypoint.db"


class PricesError(ValueError):
    """Prices file missing, malformed, or for the wrong house."""


def load_prices(path: str) -> tuple[dict, bytes]:
    """Read and validate a prices file. -> (doc, raw bytes). Raises PricesError."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        raise PricesError(f"{os.path.basename(path)}: cannot read ({exc.strerror})") from exc
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise PricesError(f"{os.path.basename(path)}: not JSON ({exc})") from exc
    check_doc(doc, os.path.basename(path))
    return doc, raw


def check_doc(doc, name: str = "prices") -> None:
    """us-111 only, schema-valid, item-id keys, real as_of. Raises PricesError."""
    if not isinstance(doc, dict) or (doc.get("house"), doc.get("house_id"), doc.get("house_key")) != (HOUSE, HOUSE_ID, HOUSE_KEY):
        d = doc if isinstance(doc, dict) else {}
        raise PricesError(f"{name}: house {d.get('house')!r} (id {d.get('house_id')!r}, key {d.get('house_key')!r}) "
                          f"is not {HOUSE} (id {HOUSE_ID}, key {HOUSE_KEY}); only US Normal Alliance prices are used "
                          "(us-110 is PvP Alliance)")
    try:
        validate_or_raise(doc, SCHEMA)
    except SchemaError as exc:
        raise PricesError(f"{name}: {exc}") from exc
    for key in doc["prices"]:
        if not key.isdigit():
            raise PricesError(f"{name}: price key {key!r} is not an item id")
    from .ah_writs import PricesInvalid, parse_as_of
    try:
        parse_as_of(doc["as_of"])
    except PricesInvalid as exc:
        raise PricesError(f"{name}: {exc}") from None


def fetch_ids(loaded=None) -> list[int]:
    """Writ ids and their requested items (ah_writs) plus the T-004 leather ids, sorted."""
    from . import ah_writs
    return sorted(set(ah_writs.price_ids(loaded or ah_writs.load_writs())) | set(LEATHER))


def _open_db(db_path: str):
    """Open an existing database read-write; never create one. Raises PricesError."""
    name = os.path.basename(db_path)
    if not os.path.isfile(db_path):
        raise PricesError(f"database {name} not found (set --db or WAYPOINT_DB); not creating one")
    try:
        con = sqlite3.connect(f"file:{os.path.abspath(db_path)}?mode=rw", uri=True)
        cols = {r[1] for r in con.execute("PRAGMA table_info(ah_prices)")}
    except sqlite3.Error as exc:
        raise PricesError(f"database {name}: {exc}") from None
    need = {"item_id", "house", "scanned_at", "min_buyout", "market_value", "quantity", "source"}
    if not need <= cols:
        con.close()
        raise PricesError(f"database {name}: ah_prices table missing or lacks {sorted(need - cols)}")
    return con


def append_db(doc: dict, db_path: str) -> tuple[int, int]:
    """Append one ah_prices row per priced item (house us-111, scanned_at = the house as_of).
    Insert-only: a row with the same item / house / scanned_at / source is skipped, never changed.
    -> (appended, already there). Raises PricesError before writing anything."""
    check_doc(doc)
    con = _open_db(db_path)
    added = skipped = 0
    try:
        with con:  # one transaction: all rows or none
            for key, p in sorted(doc["prices"].items(), key=lambda kv: int(kv[0])):
                ident = (int(key), HOUSE, doc["as_of"], DB_SOURCE)
                if con.execute("SELECT 1 FROM ah_prices WHERE item_id=? AND house=? AND scanned_at=? AND source=?",
                               ident).fetchone():
                    skipped += 1
                    continue
                con.execute("INSERT INTO ah_prices(item_id,house,scanned_at,min_buyout,market_value,quantity,source) "
                            "VALUES (?,?,?,?,?,?,?)",
                            (int(key), HOUSE, doc["as_of"], p["min_unit"], p.get("median_unit"), p.get("quantity"),
                             DB_SOURCE))
                added += 1
    except sqlite3.Error as exc:
        raise PricesError(f"database {os.path.basename(db_path)}: {exc}; nothing appended") from None
    finally:
        con.close()
    return added, skipped


def _get(url, opener=urllib.request.urlopen):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    for attempt in (1, 2):
        try:
            with opener(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt == 1:
                wait = min(int(exc.headers.get("Retry-After", "5") or 5), 30)
                time.sleep(wait)
                continue
            raise PricesError(f"GET {url}: HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise PricesError(f"GET {url}: {exc}") from exc
    raise PricesError(f"GET {url}: rate limited twice")


def fetch(item_ids, opener=urllib.request.urlopen, sleep=time.sleep) -> dict:
    """Build a prices document for item_ids from the live API. Raises PricesError."""
    houses = _get(f"{API}/houses", opener)
    match = [h for h in houses if h.get("region") == REGION and h.get("house_id") == HOUSE_ID
             and h.get("house_type") == "real"]
    if len(match) != 1:
        raise PricesError(f"/v1/houses: expected one real {HOUSE}, found {len(match)}")
    key = match[0]["house_key"]
    if key != HOUSE_KEY:
        raise PricesError(f"/v1/houses: {HOUSE} is now house_key {key!r}, not {HOUSE_KEY}; "
                          "check forever-ah.com/api and update HOUSE_KEY (and ah_writs.HOUSE_KEY)")
    ids = sorted(set(int(i) for i in item_ids))
    prices, as_of = {}, set()
    for start in range(0, len(ids), MAX_IDS):
        chunk = ids[start:start + MAX_IDS]
        sleep(PAUSE_S)
        page = _get(f"{API}/houses/{key}/market?ids={','.join(map(str, chunk))}&limit={MAX_IDS}", opener)
        house = page.get("house") or {}
        if house.get("house_id") != HOUSE_ID or house.get("region") != REGION:
            raise PricesError(f"market answer is for house {house.get('region')}-{house.get('house_id')}, not {HOUSE}")
        rows = page.get("rows") or []
        if page.get("total") != len(rows):
            raise PricesError(f"market page has {len(rows)} of {page.get('total')} rows; paging not handled")
        as_of.add(page.get("as_of"))
        for row in rows:
            cur = row.get("current") or {}
            item_id = (row.get("item") or {}).get("item_id")
            if item_id not in chunk:
                raise PricesError(f"market returned item {item_id} that was not asked for")
            if cur.get("min_unit"):
                prices[str(item_id)] = {"min_unit": int(cur["min_unit"]),
                                        "median_unit": int(cur["median_unit"]) if cur.get("median_unit") else None,
                                        "quantity": int(cur["quantity"]) if cur.get("quantity") is not None else None}
    if len(as_of) != 1 or None in as_of:
        raise PricesError(f"market pages disagree on snapshot time: {sorted(map(str, as_of))}")
    doc = {"format": "waypoint-ah-prices", "schema_version": 1,
           "source": "forever-ah.com /v1 market (credit: Forever AH, Blizzard Battle.net API)",
           "house": HOUSE, "region": REGION, "house_id": HOUSE_ID, "house_key": key,
           "as_of": as_of.pop(), "prices": dict(sorted(prices.items(), key=lambda kv: int(kv[0])))}
    try:
        validate_or_raise(doc, SCHEMA)
    except SchemaError as exc:
        raise PricesError(str(exc)) from exc
    return doc


def main(argv=None, opener=urllib.request.urlopen, sleep=time.sleep):
    from . import ah_writs
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.ah_prices",
                                 description="Fetch us-111 prices (writs + Rugged Leather + Cured Rugged Hide) "
                                             "and append them to ah_prices.")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", help="prices JSON to write (e.g. /workspace/waypoint/cache/ah/us-111-latest.json)")
    mode.add_argument("--load", help="append an existing us-111 prices file to the database (no fetch)")
    db = ap.add_mutually_exclusive_group()
    db.add_argument("--db", help="existing waypoint.db (default $WAYPOINT_DB or /workspace/waypoint/waypoint.db)")
    db.add_argument("--no-db", action="store_true", help="only write the cache file")
    args = ap.parse_args(argv)
    if args.load and args.no_db:
        ap.error("--load needs the database")
    db_path = None if args.no_db else (args.db or os.environ.get("WAYPOINT_DB") or DEFAULT_DB)
    if args.load:
        try:
            doc, _ = load_prices(args.load)
            added, skipped = append_db(doc, db_path)
        except PricesError as exc:
            print(f"ah_prices: FAILED, nothing appended: {exc}", file=sys.stderr)
            return 2
        print(f"ah_prices: {added} rows appended to ah_prices ({skipped} already there), house {HOUSE}, as of {doc['as_of']}")
        return 0
    try:
        if db_path is not None:
            _open_db(db_path).close()  # fail before any network call
        doc = fetch(fetch_ids(ah_writs.load_writs()), opener=opener, sleep=sleep)
    except (PricesError, ah_writs.WritsDataError) as exc:
        print(f"ah_prices: FAILED, nothing written: {exc}", file=sys.stderr)
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(args.out)), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, args.out)
    print(f"ah_prices: {args.out} ({len(doc['prices'])} items priced, house {HOUSE}, as of {doc['as_of']})")
    if db_path is None:
        print("ah_prices: --no-db, not written to the database")
        return 0
    try:
        added, skipped = append_db(doc, db_path)
    except PricesError as exc:
        print(f"ah_prices: cache written but database append FAILED, nothing appended: {exc}", file=sys.stderr)
        return 2
    print(f"ah_prices: {added} rows appended to ah_prices ({skipped} already there)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
