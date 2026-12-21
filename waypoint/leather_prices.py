"""T-004: the daily report's leather block, from the day's daily snapshot (v6, or a v5 / v4 / v3 day) and the us-111 prices file.

    python3 -m waypoint.leather_prices --snapshot snapshots/D.json [--prices cache/ah/us-111-latest.json]
                                       [--tracked-items PATH] [--json]

Prints, for example:
    Testa Banker: Rugged Leather banked: 137 / 600 · us-111 min buyout 1s 20c each (840 listed)
    Cured Rugged Hide (15407): us-111 min buyout 27g 10s 50c each (12 listed). Re-price before Leatherworking 270.
    us-111 prices as of 2026-11-23 14:08 CT (Forever AH, Blizzard Battle.net API).

The banked text is the snapshot's own characters[].tracked_items[].target.text
(T-003), so an unknown count stays "unknown", never 0. Every goal line starts
with the character's name. Each configured 8170 target gets a line: when the
snapshot has no row for it (pc_status no_data, or the character was not saved)
the goal comes from the config and the count is "unknown". A GUID target is
labelled "tracked character (by GUID)"; a raw GUID is never printed. An item
with no us-111 listing is "no listing", never 0c. Prices from after the report
date are not used; prices more than ah_writs.STALE_AFTER_DAYS CT days old are
marked STALE. Reads files only; no network, no database. Box-only (not in the PC zip).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date as _date

from . import ah_prices, ah_writs, guarded_fs as gfs, sv_characters, tracked_items
from .daily_compat import READ_SCHEMAS, read_schema
from .schema_check import DAILY_FORMAT, SchemaError, validate_or_raise

LEATHER_ID, HIDE_ID = 8170, 15407
HIDE_NOTE = "Re-price before Leatherworking 270."
CREDIT = "Forever AH, Blizzard Battle.net API"
GUID_LABEL = "tracked character (by GUID)"


class ReportError(ValueError):
    """The snapshot is not a valid daily-snapshot document of a schema_version this build reads (3 or 4)."""


def money(copper: int) -> str:
    g, rest = divmod(int(copper), 10000)
    s, c = divmod(rest, 100)
    parts = [f"{v}{u}" for v, u in ((g, "g"), (s, "s"), (c, "c")) if v]
    return " ".join(parts) or "0c"


def _price_status(prices_doc, report_date):
    """-> (status, usable prices dict or None, footer line, as_of_ct)."""
    if prices_doc is None:
        return "unavailable", None, "us-111 prices unavailable: no prices file.", None
    ah_prices.check_doc(prices_doc)
    as_of = sv_characters.ct_datetime(ah_prices.parse_as_of(prices_doc["as_of"]).timestamp())
    as_of_ct = as_of.strftime("%Y-%m-%d %H:%M CT")
    age = (_date.fromisoformat(report_date) - as_of.date()).days
    if age < 0:
        return ("unavailable", None, f"us-111 prices unavailable: prices are from {as_of_ct}, after the report date "
                f"{report_date}.", as_of_ct)
    if age > ah_writs.STALE_AFTER_DAYS:
        return ("stale", prices_doc["prices"],
                f"us-111 prices as of {as_of_ct}, STALE ({age} days before {report_date}) ({CREDIT}).", as_of_ct)
    return "ok", prices_doc["prices"], f"us-111 prices as of {as_of_ct} ({CREDIT}).", as_of_ct


def _price_bits(prices, item_id):
    """-> (text after 'us-111 ', item dict fields)."""
    if prices is None:
        return "price unavailable", {"listed": None, "min_unit": None, "median_unit": None, "quantity": None}
    p = prices.get(str(item_id))
    if p is None:
        return "no listing", {"listed": False, "min_unit": None, "median_unit": None, "quantity": None}
    listed = f" ({p['quantity']} listed)" if p.get("quantity") is not None else ""
    return (f"min buyout {money(p['min_unit'])} each{listed}",
            {"listed": True, "min_unit": p["min_unit"], "median_unit": p.get("median_unit"), "quantity": p.get("quantity")})


def build(snapshot: dict, prices_doc: dict | None, tracked: dict) -> dict:
    """snapshot: daily-snapshot v3 or v4 (validated against its own version's schema); prices_doc: us-111
    prices (or None); tracked: tracked-items config.
    Raises ReportError (snapshot) or ah_prices.PricesError (prices: wrong house, bad file)."""
    schema = read_schema(snapshot)
    if schema is None:
        raise ReportError(f"snapshot is not {DAILY_FORMAT} schema_version "
                          f"{' or '.join(map(str, sorted(READ_SCHEMAS)))}")
    try:
        validate_or_raise(snapshot, schema)
    except SchemaError as exc:
        raise ReportError(f"snapshot: {exc}") from None
    status, prices, footer, as_of_ct = _price_status(prices_doc, snapshot["date"])
    lines, items = [], []

    ptext, pfields = _price_bits(prices, LEATHER_ID)
    rows = [(c.get("display_name") or f"{c['name']} {c['surname']}", t)
            for c in snapshot["characters"] for t in (c.get("tracked_items") or [])
            if t["item_id"] == LEATHER_ID and t.get("target")]
    used = set()

    def emit_row(i):
        who, t = rows[i]
        used.add(i)
        lines.append(f"{who}: {t['target']['text']} · us-111 {ptext}")
        items.append(dict(item_id=LEATHER_ID, name=t["name"], character=who, have=t["target"]["have"],
                          goal=t["target"]["goal"], **pfields))

    # One line per configured target, in config order: its snapshot row, or "unknown" if absent.
    for item in tracked["items"]:
        if item["item_id"] != LEATHER_ID:
            continue
        for tg in item["targets"]:
            if tg.get("character") is not None:
                want = tg["character"].strip().casefold()
                hit = next((i for i, (who, _) in enumerate(rows) if i not in used and who.strip().casefold() == want), None)
            else:  # GUID target: the snapshot has no GUIDs; take the unclaimed row with the same goal
                hit = next((i for i, (_, t) in enumerate(rows) if i not in used and t["target"]["goal"] == tg["goal"]), None)
            if hit is not None:
                emit_row(hit)
                continue
            who = tg.get("character") or GUID_LABEL  # never print a raw GUID
            lines.append(f"{who}: {item['name']} banked: unknown / {tg['goal']} (no PC data today) · us-111 {ptext}")
            items.append(dict(item_id=LEATHER_ID, name=item["name"], character=who, have=None,
                              goal=tg["goal"], **pfields))
    for i in range(len(rows)):  # snapshot targets the config no longer lists: still shown, named
        if i not in used:
            emit_row(i)
    if not items:  # nothing tracked for 8170: still show the price
        lines.append(f"{ah_prices.LEATHER[LEATHER_ID]} ({LEATHER_ID}): us-111 {ptext}.")
        items.append(dict(item_id=LEATHER_ID, name=ah_prices.LEATHER[LEATHER_ID], character=None, have=None,
                          goal=None, **pfields))

    htext, hfields = _price_bits(prices, HIDE_ID)
    lines.append(f"{ah_prices.LEATHER[HIDE_ID]} ({HIDE_ID}): us-111 {htext}. {HIDE_NOTE}")
    items.append(dict(item_id=HIDE_ID, name=ah_prices.LEATHER[HIDE_ID], character=None, have=None, goal=None, **hfields))
    lines.append(footer)
    return {"date": snapshot["date"], "house": ah_prices.HOUSE, "prices_status": status, "as_of_ct": as_of_ct,
            "lines": lines, "items": items}


@gfs.exits_2_on_denial("leather_prices: FAILED")
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.leather_prices",
                                 description="Rugged Leather banked count + us-111 prices for the daily report.")
    ap.add_argument("--snapshot", required=True, help="snapshots/<date>.json (daily-snapshot v3, v4, v5 or v6)")
    ap.add_argument("--prices", help="us-111 prices file (cache/ah/us-111-latest.json); omitted = price unavailable")
    ap.add_argument("--tracked-items", help="tracked-items config (default config/tracked_items.json)")
    ap.add_argument("--json", action="store_true", help="print the full result as JSON")
    args = ap.parse_args(argv)
    try:
        with gfs.open(args.snapshot, encoding="utf-8", what="--snapshot") as fh:
            snap = json.load(fh)
    except gfs.CredentialPathDenied:
        raise  # the decorator: one stderr line without the path, exit 2
    except (OSError, ValueError) as exc:
        print(f"leather_prices: FAILED: snapshot {os.path.basename(args.snapshot)}: {exc}", file=sys.stderr)
        return 2
    try:
        prices = ah_prices.load_prices(args.prices)[0] if args.prices else None
        tracked = tracked_items.load(args.tracked_items)
        out = build(snap, prices, tracked)
    except (ah_prices.PricesError, ReportError, tracked_items.TrackedConfigError, ah_writs.PricesInvalid) as exc:
        print(f"leather_prices: FAILED: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        print("\n".join(out["lines"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
