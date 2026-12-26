#!/usr/bin/env python3
"""Cross-check Booty Bay Broker item-page prices against forever-ah us-111.

    python3 scripts/bbb_crosscheck.py --ids 4245,4305,4234,8170 --prices PATH
    python3 scripts/bbb_crosscheck.py --ids 4245,4305,4234,8170 --fetch-prices

Written permission (pasted by the owner, 23 Nov 2026, 5:50 PM CT) is in
permissions/bootybaybroker-2026-11-23.md. Terms: public item pages only
(there is no public API or data feed; /api/ stays off-limits), at most 120
requests a minute (this script waits about 2 seconds between BBB requests),
attribution on every output, and no redistribution of the raw data.

It only GETs public item pages

    https://bootybaybroker.com/forever/item/{id}

and follows redirects only to other /forever/item/{id}/... pages on that host.
It never requests /api/. Fetched HTML stays in the local cache (default
cache/bbb, gitignored) and is not committed.

House: US PvE Alliance only (BBB realm id 438096, auction house 2 / Alliance),
which is forever-ah us-111. Query parameters do not reliably pin that house, so
the parser checks the realm and selected house on the page and refuses to
report when they do not match.

Pace: about one BBB request every 2 seconds, at most MAX_IDS items per run.
The 25% flag applies to lowest buyout only. Market-value figures are printed
for context; BBB's market value is a current-listings estimate, and ah_prices
market_value is median_unit.

Every table and JSON report includes: Price data: Booty Bay Broker (bootybaybroker.com).
User-Agent names Waypoint.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from waypoint import ah_prices, guarded_fs as gfs  # noqa: E402
from waypoint.leather_prices import money  # noqa: E402

HOSTS = frozenset({"bootybaybroker.com", "www.bootybaybroker.com"})
ITEM_PATH = re.compile(r"^/forever/item/(\d+)(/[a-z0-9-]+)?/?$")
ITEM_URL = "https://bootybaybroker.com/forever/item/{id}"
# BBB US PvE Alliance == forever-ah us-111 (verified 23 Nov 2026: same scan time,
# lowest buyout and listing count on Small Silk Pack 4245).
BBB_REALM_ID = 438096
BBB_HOUSE_ID = 2
BBB_HOUSE = "alliance"          # data-house on the selected radio
BBB_MARKET_LABEL = "US PvE, Alliance"
FAH_HOUSE = ah_prices.HOUSE     # us-111
USER_AGENT = "Waypoint/1 (personal WoW Forever tracker; bootybaybroker.com item pages only; ~1 req/2s)"
PAUSE_S = 2.1
MAX_IDS = 25
DEFAULT_CACHE = os.path.join(ROOT, "cache", "bbb")
FLAG_PCT = 25.0
EXIT_FAIL = 2
PERMISSION = "permissions/bootybaybroker-2026-11-23.md"
ATTRIBUTION = "Price data: Booty Bay Broker (bootybaybroker.com)"

MV_DEFINITIONS = {
    "booty_bay_broker": (
        "Market value on the item page is BBB's current-listings estimate for "
        "the selected market. It is reported for context and is not the 25% flag."
    ),
    "forever_ah": (
        "ah_prices market_value is median_unit from the us-111 snapshot. "
        "The Forever AH connector's 14-day market value is a different figure "
        "and is not in the cache."
    ),
}


class CrosscheckError(ValueError):
    """Input, fetch, or parse failure."""


class HouseMismatch(CrosscheckError):
    """The page is readable but is not US PvE Alliance (realm 438096, house 2)."""


class ParseError(CrosscheckError):
    """The page is missing the markers this script knows how to read."""


def allowed_item_url(url: str) -> bool:
    """True if url is a public BBB Forever item page (never /api/)."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or parts.netloc.lower() not in HOSTS:
        return False
    if "/api/" in parts.path:
        return False
    return ITEM_PATH.match(parts.path) is not None


class ItemPageRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to other public item pages on bootybaybroker.com."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_item_url(newurl):
            raise CrosscheckError(f"refusing redirect to {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def default_opener():
    return urllib.request.build_opener(ItemPageRedirect)


def copper_text(copper) -> str | None:
    if copper is None:
        return None
    return money(int(copper))


def parse_aria_copper(label: str) -> int | None:
    """Parse aria-labels like '20 silver 40 copper', '1 gold', '45 copper'."""
    if not label:
        return None
    m = re.fullmatch(
        r"\s*(?:(\d+)\s*gold)?(?:\s*(\d+)\s*silver)?(?:\s*(\d+)\s*copper)?\s*",
        label, re.I)
    if not m or not any(m.groups()):
        return None
    g, s, c = (int(x) if x else 0 for x in m.groups())
    return g * 10000 + s * 100 + c


def _attr(tag: str, name: str) -> str | None:
    m = re.search(rf"""\b{re.escape(name)}\s*=\s*(['"])(.*?)\1""", tag, re.I | re.S)
    return m.group(2) if m else None


def _first(pattern: str, html: str, flags=0) -> re.Match | None:
    return re.search(pattern, html, flags)


def _count(raw: str | None) -> int | None:
    """Parse '32' or '1,234' as an int; anything else is unreadable (None)."""
    if raw is None:
        return None
    raw = raw.strip()
    if not re.fullmatch(r"[0-9]+(?:,[0-9]{3})*", raw):
        return None
    return int(raw.replace(",", ""))


def _listed_now(section: str) -> tuple[int | None, int | None]:
    """Read (lowest buyout, auction count) from BBB's current price-section markup.

    The visible "Listed now" number is units, not auctions. The auction count is
    data-listings, or the "in N listing(s)" text only when that attribute is
    absent. Anything unreadable is None (the caller raises ParseError).
    """
    lowest = None
    bm = _first(r"<dt\b[^>]*>\s*Lowest buyout\s*</dt>\s*<dd\b[^>]*>(.*?)</dd>",
                section, re.I | re.S)
    if bm:
        aria = _first(r'\baria-label="([^"]+)"', bm.group(1), re.I)
        if aria:
            lowest = parse_aria_copper(aria.group(1))
    lm = _first(r"<dt\b[^>]*>\s*Listed now\s*</dt>\s*<dd\b([^>]*)>(.*?)</dd>",
                section, re.I | re.S)
    if lm is None:
        return lowest, None
    attr = _attr(lm.group(1), "data-listings")
    if attr is not None:
        return lowest, _count(attr)
    text = re.sub(r"<[^>]+>", " ", lm.group(2)).replace("&nbsp;", " ")
    tm = re.search(r"\bin\s+([0-9][0-9,]*)\s+listings?\b", text, re.I)
    return lowest, _count(tm.group(1) if tm else None)


def parse_item_page(html: str, item_id: int) -> dict:
    """Read US PvE Alliance prices from a BBB Forever item-page HTML document.

    Raises HouseMismatch if the page is for another market, ParseError if the
    markers are missing or unreadable. Does not read /api/ payloads.
    """
    if not isinstance(html, str) or not html.strip():
        raise ParseError(f"item {item_id}: empty page")

    lead = _first(
        r'<p[^>]*\bdata-component="item-forever-lead"[^>]*>', html, re.I)
    realm_id = None
    if lead is not None:
        raw = _attr(lead.group(0), "data-market")
        if raw and raw.isdigit():
            realm_id = int(raw)

    selected = None
    for m in re.finditer(r"<button\b[^>]*>", html, re.I):
        tag = m.group(0)
        if _attr(tag, "role") != "radio":
            continue
        if (_attr(tag, "aria-checked") or "").lower() != "true":
            continue
        house = _attr(tag, "data-house")
        if house:
            selected = house.strip().lower()
            break

    fig = _first(r'<div[^>]*\bdata-component="price-figure"[^>]*>', html, re.I)
    label = None
    market_value = None
    if fig is not None:
        after = html[fig.start(): fig.start() + 8000]
        lm = _first(r'<p[^>]*\bdata-slot="label"[^>]*>(.*?)</p>', after, re.I | re.S)
        if lm:
            label = re.sub(r"<[^>]+>", "", lm.group(1))
            label = re.sub(r"\s+", " ", label).strip()
        am = _first(r'<span\b[^>]*\brole="img"[^>]*\baria-label="([^"]+)"', after, re.I)
        if am:
            market_value = parse_aria_copper(am.group(1))

    price_section = html
    sec = _first(r'<section\b[^>]*\bid="price"[^>]*>', html, re.I)
    if sec is not None:
        # Cut at the next top-level section if present, else a generous window.
        end = html.find("<section", sec.end())
        price_section = html[sec.start(): end if end != -1 else sec.start() + 40000]

    scanned_at = None
    tm = _first(r'<time\b[^>]*\bdateTime="([^"]+)"', price_section, re.I)
    if tm:
        scanned_at = tm.group(1)

    lowest = None
    listings = None
    dl = _first(
        r"<dl>\s*<div>\s*<dt>\s*Lowest buyout\s*</dt>\s*<dd>(.*?)</dd>.*?"
        r"<dt>\s*Listings\s*</dt>\s*<dd>\s*([0-9,]+)\s*</dd>",
        price_section, re.I | re.S)
    if dl:
        aria = _first(r'\baria-label="([^"]+)"', dl.group(1), re.I)
        if aria:
            lowest = parse_aria_copper(aria.group(1))
        listings = int(dl.group(2).replace(",", ""))
    else:
        # Current markup: data-slot wrappers, a price-note <dd>, <dt>Listed now</dt>.
        lowest, listings = _listed_now(price_section)

    name = None
    h1 = _first(r"<h1\b[^>]*>(.*?)</h1>", html, re.I | re.S)
    if h1:
        name = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", h1.group(1))).strip() or None
    if not name:
        title = _first(r"<title>(.*?)</title>", html, re.I | re.S)
        if title:
            t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", title.group(1))).strip()
            name = re.sub(r"\s+WoW Forever\b.*$", "", t, flags=re.I).strip() or t

    page_url = None
    can = _first(r'<link\b[^>]*\brel="canonical"[^>]*>', html, re.I)
    if can:
        href = _attr(can.group(0), "href")
        if href:
            page_url = href.replace("&amp;", "&")

    if realm_id is None or selected is None or not label:
        raise ParseError(
            f"item {item_id}: page is missing realm, selected house, or market label "
            f"(realm={realm_id!r}, house={selected!r}, label={label!r})"
        )
    if (realm_id != BBB_REALM_ID or selected != BBB_HOUSE
            or "US PvE" not in label or "Alliance" not in label):
        raise HouseMismatch(
            f"item {item_id}: page shows realm {realm_id}, house {selected}, "
            f"label {label!r}; need realm {BBB_REALM_ID}, US PvE Alliance "
            f"(house {BBB_HOUSE_ID})"
        )
    if lowest is None or listings is None:
        raise ParseError(
            f"item {item_id}: US PvE Alliance was selected but lowest buyout "
            f"or listings could not be read (buyout={lowest!r}, listings={listings!r})"
        )

    return {
        "item_id": item_id,
        "name": name,
        "bbb_url": page_url or ITEM_URL.format(id=item_id),
        "bbb_realm_id": realm_id,
        "bbb_house": selected,
        "bbb_auction_house_id": BBB_HOUSE_ID,
        "bbb_market_label": BBB_MARKET_LABEL,
        "bbb_scanned_at": scanned_at,
        "bbb_lowest_buyout": lowest,
        "bbb_listings": listings,
        "bbb_market_value": market_value,
    }


def gap_pct(bbb, fah):
    """Absolute relative gap of bbb vs fah, in percent. None if either is missing."""
    if bbb is None or fah is None:
        return None
    if fah == 0:
        return float("inf") if bbb != 0 else 0.0
    return abs(int(bbb) - int(fah)) / int(fah) * 100.0


def compare_item(parsed: dict, fah_row: dict | None, fah_as_of: str | None) -> dict:
    """Merge a parsed BBB page with one forever-ah price row. Flag buyout gaps > 25%."""
    row = {
        "item_id": parsed["item_id"],
        "name": parsed.get("name"),
        "bbb_url": parsed.get("bbb_url"),
        "bbb_scanned_at": parsed.get("bbb_scanned_at"),
        "bbb_scanned_at_ct": _to_ct(parsed.get("bbb_scanned_at")),
        "bbb_lowest_buyout": parsed["bbb_lowest_buyout"],
        "bbb_lowest_buyout_text": copper_text(parsed["bbb_lowest_buyout"]),
        "bbb_listings": parsed["bbb_listings"],
        "bbb_market_value": parsed.get("bbb_market_value"),
        "bbb_market_value_text": copper_text(parsed.get("bbb_market_value")),
        "fah_as_of": fah_as_of,
        "fah_lowest_buyout": None,
        "fah_lowest_buyout_text": None,
        "fah_quantity": None,
        "fah_median": None,
        "fah_median_text": None,
        "buyout_gap_pct": None,
        "flagged": False,
        "status": "ok",
        "reason": None,
    }
    if not fah_row:
        row["status"] = "missing_fah"
        row["reason"] = f"item {parsed['item_id']} is not in the us-111 prices file"
        return row
    row["fah_lowest_buyout"] = fah_row["min_unit"]
    row["fah_lowest_buyout_text"] = copper_text(fah_row["min_unit"])
    row["fah_quantity"] = fah_row.get("quantity")
    row["fah_median"] = fah_row.get("median_unit")
    row["fah_median_text"] = copper_text(fah_row.get("median_unit"))
    gap = gap_pct(parsed["bbb_lowest_buyout"], fah_row["min_unit"])
    row["buyout_gap_pct"] = None if gap is None or gap == float("inf") else round(gap, 1)
    if gap is not None and gap > FLAG_PCT:
        row["flagged"] = True
        row["status"] = "flagged"
        row["reason"] = (
            f"lowest buyout differs by {row['buyout_gap_pct']}% "
            f"(threshold {FLAG_PCT:g}%)"
        )
    return row


def refused_row(item_id: int, exc: Exception) -> dict:
    status = "refused" if isinstance(exc, HouseMismatch) else "error"
    return {
        "item_id": item_id,
        "name": None,
        "bbb_url": ITEM_URL.format(id=item_id),
        "status": status,
        "flagged": False,
        "reason": str(exc),
        "bbb_lowest_buyout": None,
        "bbb_listings": None,
        "bbb_market_value": None,
        "fah_lowest_buyout": None,
        "fah_quantity": None,
        "fah_median": None,
        "buyout_gap_pct": None,
    }


def _to_ct(value: str | None) -> str | None:
    """UTC timestamp from the page (or as_of Z) -> 'YYYY-MM-DD HH:MM:SS CT'."""
    if not value:
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    # BBB uses milliseconds: 2026-11-23T23:25:09.000Z
    from waypoint.ah_writs import PricesInvalid, parse_as_of
    from waypoint.sv_characters import ct_datetime
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value):
            epoch = parse_as_of(value).timestamp()
        else:
            import datetime
            epoch = datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        return ct_datetime(epoch).strftime("%Y-%m-%d %H:%M:%S CT")
    except (PricesInvalid, ValueError, TypeError):
        return None


def cache_path(cache_dir: str, item_id: int) -> str:
    return os.path.join(cache_dir, f"{int(item_id)}.html")


def fetch_item_html(item_id: int, opener, sleep, cache_dir: str | None,
                    use_cache: bool) -> str:
    """GET the public item page, or read it from cache. Never calls /api/."""
    path = cache_path(cache_dir, item_id) if cache_dir else None
    if use_cache:
        if not path or not gfs.isfile(path, what="--cache-dir"):
            raise CrosscheckError(f"item {item_id}: no cached HTML at {path}")
        try:
            with gfs.open(path, encoding="utf-8", what="--cache-dir") as fh:
                return fh.read()
        except OSError as exc:
            raise CrosscheckError(f"item {item_id}: cannot read cache ({exc})") from exc

    url = ITEM_URL.format(id=int(item_id))
    if not allowed_item_url(url):
        raise CrosscheckError(f"refusing to fetch {url}")
    sleep(PAUSE_S)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    try:
        with opener(req, timeout=30) as resp:
            final = getattr(resp, "geturl", lambda: url)()
            if final and not allowed_item_url(final):
                raise CrosscheckError(f"refusing response URL {final}")
            body = resp.read()
    except CrosscheckError:
        raise
    except urllib.error.HTTPError as exc:
        raise CrosscheckError(f"GET {url}: HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise CrosscheckError(f"GET {url}: {exc}") from exc
    try:
        html = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CrosscheckError(f"item {item_id}: page is not UTF-8 ({exc})") from exc
    if path:
        ah_prices.write_atomic(path, html, "--cache-dir")
    return html


def load_fah(path: str) -> dict:
    doc, _ = ah_prices.load_prices(path)
    return doc


def report(item_ids, prices_doc: dict, opener, sleep, cache_dir: str | None,
           use_cache: bool) -> dict:
    """Fetch or parse each item and compare it with the us-111 prices document."""
    ah_prices.check_doc(prices_doc)
    as_of = prices_doc["as_of"]
    as_of_ct = _to_ct(as_of)
    items = []
    for item_id in item_ids:
        try:
            html = fetch_item_html(item_id, opener, sleep, cache_dir, use_cache)
            parsed = parse_item_page(html, item_id)
        except (CrosscheckError, HouseMismatch, ParseError) as exc:
            items.append(refused_row(item_id, exc))
            continue
        fah_row = prices_doc["prices"].get(str(item_id))
        items.append(compare_item(parsed, fah_row, as_of))
    return {
        "bbb_house": BBB_MARKET_LABEL,
        "bbb_realm_id": BBB_REALM_ID,
        "bbb_auction_house_id": BBB_HOUSE_ID,
        "forever_ah_house": FAH_HOUSE,
        "forever_ah_as_of": as_of,
        "forever_ah_as_of_ct": as_of_ct,
        "market_value_definitions": MV_DEFINITIONS,
        "flag_threshold_pct": FLAG_PCT,
        "flag_metric": "lowest_buyout",
        "fah_quantity_note": (
            "forever-ah quantity in ah_prices is units listed, not auction count. "
            "BBB listings is the auction count on the item page. They match for "
            "unstacked items and can differ for stacked materials."
        ),
        "attribution": ATTRIBUTION,
        "permission": PERMISSION,
        "items": items,
    }


def format_table(doc: dict) -> str:
    lines = [
        doc.get("attribution") or ATTRIBUTION,
        f"BBB {doc['bbb_house']} (realm {doc['bbb_realm_id']}, house {doc['bbb_auction_house_id']}) "
        f"vs forever-ah {doc['forever_ah_house']}",
        f"forever-ah as of {doc['forever_ah_as_of_ct'] or doc['forever_ah_as_of']}",
        f"Flag: lowest buyout gap > {doc['flag_threshold_pct']:g}%",
        f"Market value (not flagged): BBB = {doc['market_value_definitions']['booty_bay_broker']} "
        f"FAH = {doc['market_value_definitions']['forever_ah']}",
        doc["fah_quantity_note"],
        "",
        f"{'id':>6}  {'name':<22}  {'bbb min':>10}  {'fah min':>10}  {'gap':>7}  "
        f"{'bbb list':>8}  {'fah qty':>8}  {'bbb mv':>10}  {'fah med':>10}  status",
    ]
    for it in doc["items"]:
        gap = "—" if it.get("buyout_gap_pct") is None else f"{it['buyout_gap_pct']:g}%"
        flag = " FLAG" if it.get("flagged") else ""
        lines.append(
            f"{it['item_id']:>6}  {(it.get('name') or '—'):<22.22}  "
            f"{(it.get('bbb_lowest_buyout_text') or '—'):>10}  "
            f"{(it.get('fah_lowest_buyout_text') or '—'):>10}  {gap:>7}  "
            f"{it['bbb_listings'] if it.get('bbb_listings') is not None else '—':>8}  "
            f"{it['fah_quantity'] if it.get('fah_quantity') is not None else '—':>8}  "
            f"{(it.get('bbb_market_value_text') or '—'):>10}  "
            f"{(it.get('fah_median_text') or '—'):>10}  "
            f"{it['status']}{flag}"
        )
        if it.get("reason") and it["status"] != "ok":
            lines.append(f"        {it['reason']}")
    return "\n".join(lines) + "\n"


def parse_ids(text: str) -> list[int]:
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not parts:
        raise CrosscheckError("--ids needs at least one item id")
    ids = []
    for p in parts:
        if not p.isdigit():
            raise CrosscheckError(f"not an item id: {p!r}")
        ids.append(int(p))
    # preserve order, drop duplicates
    seen = set()
    out = []
    for i in ids:
        if i not in seen:
            seen.add(i)
            out.append(i)
    if len(out) > MAX_IDS:
        raise CrosscheckError(f"at most {MAX_IDS} ids per run (got {len(out)}); this is a small-batch tool")
    return out


@gfs.exits_2_on_denial("bbb_crosscheck: FAILED")
def main(argv=None, opener=None, sleep=time.sleep):
    ap = argparse.ArgumentParser(
        prog="python3 scripts/bbb_crosscheck.py",
        description="Compare Booty Bay Broker public item pages with forever-ah us-111 "
                    "(lowest buyout; flag gaps over 25%). Item pages only, never /api/.")
    ap.add_argument("--ids", required=True, help="comma-separated item ids (at most "
                    f"{MAX_IDS})")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--prices", help="us-111 prices JSON from python3 -m waypoint.ah_prices")
    src.add_argument("--fetch-prices", action="store_true",
                     help="fetch just these ids from forever-ah us-111 (public /v1 API)")
    ap.add_argument("--prices-out", help="with --fetch-prices, also write the snapshot JSON here")
    ap.add_argument("--cache-dir", default=DEFAULT_CACHE,
                    help="directory for cached item HTML (default cache/bbb)")
    ap.add_argument("--from-cache", action="store_true",
                    help="read cached HTML only; do not contact bootybaybroker.com")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    args = ap.parse_args(argv)

    try:
        item_ids = parse_ids(args.ids)
        if args.fetch_prices:
            prices_doc = ah_prices.fetch(item_ids, opener=ah_prices_opener(opener), sleep=sleep)
            if args.prices_out:
                ah_prices.write_atomic(args.prices_out, json.dumps(prices_doc, indent=2, sort_keys=True) + "\n", "--prices-out")
        else:
            prices_doc = load_fah(args.prices)
        bbb_opener = opener or default_opener().open
        doc = report(item_ids, prices_doc, bbb_opener, sleep, args.cache_dir, args.from_cache)
    except (CrosscheckError, ah_prices.PricesError) as exc:
        print(f"bbb_crosscheck: FAILED: {exc}", file=sys.stderr)
        print(ATTRIBUTION, file=sys.stderr)
        return EXIT_FAIL

    if args.json:
        print(json.dumps(doc, indent=2, sort_keys=True))
    else:
        print(format_table(doc), end="")

    if any(it["status"] in {"refused", "error"} for it in doc["items"]):
        return EXIT_FAIL
    return 0


def ah_prices_opener(injected):
    """forever-ah fetch uses the stdlib opener, not the BBB item-page opener."""
    if injected is None:
        return urllib.request.urlopen
    return injected


if __name__ == "__main__":
    sys.exit(main())
