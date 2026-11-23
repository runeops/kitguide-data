"""Fetch and load cached us-111 auction prices (T-002 item 2).

    python3 -m waypoint.ah_prices --out PATH [--ids-from-writs]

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
    name = os.path.basename(path)
    if isinstance(doc, dict) and (doc.get("house"), doc.get("house_id"), doc.get("house_key")) != (HOUSE, HOUSE_ID, HOUSE_KEY):
        raise PricesError(f"{name}: house {doc.get('house')!r} (id {doc.get('house_id')!r}, key {doc.get('house_key')!r}) "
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
    return doc, raw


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


def main(argv=None):
    from . import ah_writs
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.ah_prices", description="Fetch us-111 prices for the writs list.")
    ap.add_argument("--out", required=True, help="prices JSON to write (e.g. /workspace/waypoint/cache/ah/us-111-latest.json)")
    args = ap.parse_args(argv)
    try:
        doc = fetch(ah_writs.price_ids(ah_writs.load_writs()))
    except PricesError as exc:
        print(f"ah_prices: FAILED, nothing written: {exc}", file=sys.stderr)
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(args.out)), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, args.out)
    print(f"ah_prices: {args.out} ({len(doc['prices'])} items priced, house {HOUSE}, as of {doc['as_of']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
