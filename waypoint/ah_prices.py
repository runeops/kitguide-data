"""Fetch and load cached us-111 auction prices (T-002 item 2, T-004).

    python3 -m waypoint.ah_prices --out PATH [--db PATH | --no-db]
    python3 -m waypoint.ah_prices --load PATH [--db PATH]

--out fetches the writ ids plus Rugged Leather 8170 and Cured Rugged Hide 15407
(T-004), writes the cache file, then appends one ah_prices row per priced item
to waypoint.db (house us-111 only; rows with the same item / house / scanned_at
/ source are skipped, never updated). --load appends an existing cache file.
The database must already exist ($WAYPOINT_DB or /workspace/waypoint/waypoint.db);
it is never created here. A missing or broken database never blocks the fetch.

as_of is RFC 3339 UTC with a Z and an optional 1-9 digit fraction of a second:
"YYYY-MM-DDTHH:MM:SS[.fff]Z" (forever-ah sends microseconds since Dec 2026,
e.g. 2026-12-02T05:33:01.825922Z). The fraction is validated, then dropped:
the cache file keeps as_of exactly as sent, and load_prices hands callers the
whole second.

Rows: scanned_at is the house as_of converted to America/Chicago local time,
"YYYY-MM-DD HH:MM:SS" (the format of the legacy ah_prices rows; whole seconds). In the
November fall-back hour two as_of values share one CT string; the second is
skipped as a repeat. min_buyout = min_unit, market_value = median_unit,
quantity = listed quantity, source = 'forever-ah'. Each run is one
BEGIN IMMEDIATE transaction with INSERT ... WHERE NOT EXISTS, so concurrent
runs cannot duplicate a row.

Exit codes: 0 ok; 2 fetch or input failure (bad/wrong-house prices, bad as_of,
network), nothing written; 3 the cache file was written (or, with --load, the
file is valid) but the database append failed (missing, locked, read-only,
wrong table), nothing appended. Rerun with --load to append the cache later.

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
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from . import guarded_fs as gfs
from .schema_check import SchemaError, validate_or_raise

API = "https://forever-ah.com/v1"
HOUSE = "us-111"           # US Normal Alliance (WAYPOINT.md). us-110 is PvP Alliance: never.
REGION, HOUSE_ID = "us", 111
HOUSE_KEY = 3              # forever-ah's key for us-111 (23 Nov 2026); a change fails loudly
MAX_IDS = 100
PAUSE_S = 1.1
MAX_ATTEMPTS = 3           # per GET: one 429 retry, 502/503/504 retries, never more than this in total
GATEWAY_CODES = (502, 503, 504)
GATEWAY_BACKOFF_S = (2, 4)  # before attempt 2, before attempt 3 (unless Retry-After says otherwise)
RETRY_CAP_S = 30
USER_AGENT = "Waypoint/1 (personal WoW Forever tracker; ~1 req/s)"
SCHEMA = "v1/ah-prices.schema.json"
# T-004: verified on us-111 with the Forever AH connector, 23 Nov 2026 2:08 PM CT. Do not swap ids.
LEATHER = {8170: "Rugged Leather", 15407: "Cured Rugged Hide"}
DB_SOURCE = "forever-ah"
DEFAULT_DB = "/workspace/waypoint/waypoint.db"
DB_TIMEOUT_S = 10.0
EXIT_FETCH, EXIT_DB = 2, 3
AS_OF_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,9})?Z", re.ASCII)


class PricesError(ValueError):
    """Prices file missing, malformed, or for the wrong house."""


class DbError(PricesError):
    """The database is missing, locked, read-only, or lacks ah_prices."""


def parse_as_of(value) -> datetime:
    """'YYYY-MM-DDTHH:MM:SS[.fff]Z' (UTC, 0-9 fraction digits) -> aware UTC datetime, whole seconds.
    The fraction is checked, then dropped. Anything else (no Z, an offset, lowercase t/z, an empty
    or over-long fraction, month 13, second 60) raises PricesError."""
    m = AS_OF_RE.fullmatch(value) if isinstance(value, str) else None
    try:
        if m is None:
            raise ValueError
        return datetime(*map(int, m.groups()), tzinfo=timezone.utc)
    except ValueError:
        raise PricesError(f"as_of {value!r} is not a real UTC time (YYYY-MM-DDTHH:MM:SS[.fff]Z)") from None


def canonical_as_of(value) -> str:
    """A valid as_of -> 'YYYY-MM-DDTHH:MM:SSZ' (fraction dropped). Raises PricesError."""
    parse_as_of(value)
    return value[:19] + "Z"


def load_prices(path: str) -> tuple[dict, bytes]:
    """Read and validate a prices file. -> (doc, raw bytes). Raises PricesError.
    The returned doc's as_of is whole seconds ('YYYY-MM-DDTHH:MM:SSZ'): ah_writs.build (in the PC
    zip, not changed here) still parses that shape only, and daily_snapshot --prices, gear_upgrades,
    addon_integrations and bbb_crosscheck all get their doc from here. The file and the returned
    raw bytes (prices_sha256) stay exactly as forever-ah sent them."""
    try:
        with gfs.open(path, "rb", what="--load") as fh:
            raw = fh.read()
    except OSError as exc:
        raise PricesError(f"{os.path.basename(path)}: cannot read ({exc.strerror})") from exc
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise PricesError(f"{os.path.basename(path)}: not JSON ({exc})") from exc
    check_doc(doc, os.path.basename(path))
    doc["as_of"] = canonical_as_of(doc["as_of"])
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
    try:
        parse_as_of(doc["as_of"])
    except PricesError as exc:
        raise PricesError(f"{name}: {exc}") from None


def fetch_ids(loaded=None) -> list[int]:
    """Writ ids and their requested items (ah_writs) plus the T-004 leather ids, sorted."""
    from . import ah_writs
    return sorted(set(ah_writs.price_ids(loaded or ah_writs.load_writs())) | set(LEATHER))


def scanned_at_ct(as_of: str) -> str:
    """House as_of (UTC 'YYYY-MM-DDTHH:MM:SS[.fff]Z') -> CT local 'YYYY-MM-DD HH:MM:SS' (fraction dropped).
    Raises PricesError."""
    from . import sv_characters
    epoch = parse_as_of(as_of).timestamp()
    return sv_characters.ct_datetime(epoch).strftime("%Y-%m-%d %H:%M:%S")


def _db_uri(db_path: str) -> str:
    """file: URI with the path percent-escaped (?, #, % are path characters here)."""
    return "file:" + urllib.request.pathname2url(os.path.abspath(db_path)) + "?mode=rw"  # ///C:/... on Windows


def _open_db(db_path: str):
    """Open an existing database read-write; never create one. Raises DbError."""
    name = os.path.basename(db_path)
    if not gfs.isfile(db_path, what="--db"):
        raise DbError(f"database {name} not found (set --db or WAYPOINT_DB); not creating one")
    try:
        con = gfs.sqlite_connect(_db_uri(db_path), uri=True, what="--db", timeout=DB_TIMEOUT_S, isolation_level=None)
        cols = {r[1] for r in con.execute("PRAGMA table_info(ah_prices)")}
    except sqlite3.Error as exc:
        raise DbError(f"database {name}: {exc}") from None
    need = {"item_id", "house", "scanned_at", "min_buyout", "market_value", "quantity", "source"}
    if not need <= cols:
        con.close()
        raise DbError(f"database {name}: ah_prices table missing or lacks {sorted(need - cols)}")
    return con


INSERT_SQL = ("INSERT INTO ah_prices(item_id,house,scanned_at,min_buyout,market_value,quantity,source) "
              "SELECT ?,?,?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM ah_prices "
              "WHERE item_id=? AND house=? AND scanned_at=? AND source=?)")


def append_db(doc: dict, db_path: str) -> tuple[int, int]:
    """Append one ah_prices row per priced item (house us-111, scanned_at = as_of in CT local time).
    Insert-only: a row with the same item / house / scanned_at / source is skipped, never changed.
    One BEGIN IMMEDIATE transaction: all rows or none.
    -> (appended, already there). Raises PricesError (bad doc) or DbError, before writing anything."""
    check_doc(doc)
    scanned = scanned_at_ct(doc["as_of"])
    con = _open_db(db_path)
    added = skipped = 0
    try:
        con.execute("BEGIN IMMEDIATE")
        try:
            for key, p in sorted(doc["prices"].items(), key=lambda kv: int(kv[0])):
                ident = (int(key), HOUSE, scanned, DB_SOURCE)
                cur = con.execute(INSERT_SQL, (int(key), HOUSE, scanned, p["min_unit"], p.get("median_unit"),
                                               p.get("quantity"), DB_SOURCE, *ident))
                if cur.rowcount == 1:
                    added += 1
                else:
                    skipped += 1
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    except sqlite3.Error as exc:
        raise DbError(f"database {os.path.basename(db_path)}: {exc}; nothing appended") from None
    finally:
        con.close()
    return added, skipped


def _retry_wait(exc, default) -> int:
    """Gateway (502/503/504) wait: Retry-After as whole seconds (an integer >= 0), capped at RETRY_CAP_S;
    missing or anything else -> default. Not used for 429, which keeps its original expression in _get."""
    value = (exc.headers or {}).get("Retry-After")
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return default
    if seconds < 0:
        return default
    return min(seconds, RETRY_CAP_S)


def _get(url, opener=urllib.request.urlopen, sleep=time.sleep):
    """GET url as JSON. At most MAX_ATTEMPTS attempts: one HTTP 429 retry (int(Retry-After or 5), as before) and
    HTTP 502/503/504 retries (Retry-After, else 2 s then 4 s), all capped at 30 s and waited with sleep.
    Any other HTTP code, a network error or bad JSON fails at once. Raises PricesError."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    rate_limited = False
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with opener(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last = attempt == MAX_ATTEMPTS
            if exc.code == 429 and not rate_limited and not last:
                rate_limited = True
                wait = min(int(exc.headers.get("Retry-After", "5") or 5), 30)  # unchanged from before the gateway retry
                sleep(wait)
                continue
            if exc.code in GATEWAY_CODES and not last:
                sleep(_retry_wait(exc, GATEWAY_BACKOFF_S[attempt - 1]))
                continue
            raise PricesError(f"GET {url}: HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise PricesError(f"GET {url}: {exc}") from exc


def fetch(item_ids, opener=urllib.request.urlopen, sleep=time.sleep) -> dict:
    """Build a prices document for item_ids from the live API. Raises PricesError.
    sleep paces the market pages and waits out HTTP 429/502/503/504 retries."""
    houses = _get(f"{API}/houses", opener, sleep)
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
        page = _get(f"{API}/houses/{key}/market?ids={','.join(map(str, chunk))}&limit={MAX_IDS}", opener, sleep)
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
    check_doc(doc, "market answer")  # schema, us-111, and a real as_of before any cache is written
    return doc



def write_atomic(path: str, text: str, what: str) -> None:
    folder = os.path.dirname(os.path.abspath(path)) or "."
    gfs.isfile(path, what=what); gfs.makedirs(folder, exist_ok=True, what=what)  # denied output refused before any temp file
    fd, tmp = gfs.mkstemp(folder, suffix=".tmp", what=what)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        gfs.replace(tmp, path, what=what)
    except BaseException:
        try: gfs.unlink(tmp, what=what)
        except OSError: pass
        raise

@gfs.exits_2_on_denial("ah_prices: FAILED")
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
    if db_path is not None:
        gfs.isfile(db_path, what="--db")  # a denied --db is refused before the fetch and before the cache is written
    if args.load:
        try:
            doc, _ = load_prices(args.load)
        except PricesError as exc:
            print(f"ah_prices: FAILED, nothing appended: {exc}", file=sys.stderr)
            return EXIT_FETCH
        try:
            added, skipped = append_db(doc, db_path)
        except PricesError as exc:
            print(f"ah_prices: database append FAILED, nothing appended: {exc}", file=sys.stderr)
            return EXIT_DB
        print(f"ah_prices: {added} rows appended to ah_prices ({skipped} already there), house {HOUSE}, "
              f"scanned_at {scanned_at_ct(doc['as_of'])} CT")
        return 0
    try:
        doc = fetch(fetch_ids(ah_writs.load_writs()), opener=opener, sleep=sleep)
    except (PricesError, ah_writs.WritsDataError) as exc:
        print(f"ah_prices: FAILED, nothing written: {exc}", file=sys.stderr)
        return EXIT_FETCH
    write_atomic(args.out, json.dumps(doc, indent=2, sort_keys=True) + "\n", "--out")
    print(f"ah_prices: {args.out} ({len(doc['prices'])} items priced, house {HOUSE}, as of {doc['as_of']})")
    if db_path is None:
        print("ah_prices: --no-db, not written to the database")
        return 0
    try:
        added, skipped = append_db(doc, db_path)
    except PricesError as exc:
        print(f"ah_prices: cache written but database append FAILED, nothing appended "
              f"(exit {EXIT_DB}; later: --load {args.out}): {exc}", file=sys.stderr)
        return EXIT_DB
    print(f"ah_prices: {added} rows appended to ah_prices ({skipped} already there)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
