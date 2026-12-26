"""Shared Craftsman's Writ data and us-111 price helpers.

The daily-snapshot ah_writs ranking is retired (OWNER approved 2026-12-25); the
snapshot keeps the schema-required ah_writs section as unavailable() only.
Still provided: load_writs and price_ids (sv_characters held writs, ah_prices
fetch ids); parse_as_of, PricesInvalid and STALE_AFTER_DAYS (leather_prices,
bbb_crosscheck); WritsDataError, WritsDataDenied, HOUSE/HOUSE_ID/HOUSE_KEY;
unavailable() with its REP_BY_TIER, POUCH_AVG and ASSUMPTIONS labels.
Writ data: research/writs-data-craftmanshelper-1.11.1.json (Craftman's Helper 1.11.1).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from . import guarded_fs as gfs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WRITS_PATH = os.path.join(ROOT, "research", "writs-data-craftmanshelper-1.11.1.json")

# Research note section 1 (Wowhead, conquestcapped; Craftman's Helper agrees). Not in the data file.
REP_BY_TIER = {"JOURNEYMAN": 75, "EXPERT": 125, "ARTISAN": 200}
# Wowhead average pouch contents as shipped in Craftman's Helper. Artisan is disputed (conquestcapped: ~75s).
POUCH_AVG = {"JOURNEYMAN": 3490, "EXPERT": 7507, "ARTISAN": 15179}
# Machine-readable: id (stable), text, disputed. Waypoint's decision (23 Nov): keep them, label them.
ASSUMPTIONS = [
    {"id": "one_of_each_order_per_day", "disputed": True,
     "text": "Each named order is taken at most once per daily reset; the one-writ-per-customer limit is disputed and not applied."},
    {"id": "wowhead_coin_pouch_average", "disputed": False,
     "text": "Coin pouch value is the Wowhead average shipped in Craftman's Helper: 34s 90c / 75s 7c / 1g 51s 79c by tier."},
    {"id": "artisan_pouch_average_disputed", "disputed": True,
     "text": "The Artisan pouch average (1g 51s 79c) is disputed; conquestcapped reports about 75s."},
    {"id": "rep_per_tier_from_research", "disputed": False,
     "text": "Rep per tier 75/125/200 comes from research/writs-waylaid-crafting.md (Wowhead, conquestcapped), not the writ data file."},
    {"id": "min_unit_times_count", "disputed": False,
     "text": "Item cost is the lowest unit buyout x count; a writ needing many items may cost more."},
    {"id": "no_diplomat_bonus", "disputed": False,
     "text": "No Diplomat reputation bonus (Rosandale has none)."},
]
STALE_AFTER_DAYS = 1
HOUSE, HOUSE_ID, HOUSE_KEY = "us-111", 111, 3  # forever-ah /v1/houses: us-111 is house_key 3 (us-110 is 2)


class WritsDataError(ValueError):
    """The writ mapping file is missing or malformed."""


class WritsDataDenied(WritsDataError, gfs.CredentialPathDenied):
    """A writs data path that names or resolves into a credential/token/config location."""


class PricesInvalid(ValueError):
    """A prices document that must not be used (wrong house, bad as_of)."""


def parse_as_of(value) -> datetime:
    """'YYYY-MM-DDTHH:MM:SSZ' -> aware UTC datetime; a real calendar time or PricesInvalid."""
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        raise PricesInvalid(f"as_of {value!r} is not a real UTC time (YYYY-MM-DDTHH:MM:SSZ)") from None


def load_writs(path=WRITS_PATH) -> tuple[list, dict]:
    guard = {"what": "writs data", "error": WritsDataDenied}
    try:
        if path == WRITS_PATH and not gfs.isfile(path, **guard):  # PC bundle: shipped inside the zip
            raw = gfs.bundled_data(__package__ or "waypoint", __file__, os.path.basename(path), **guard)
            if raw is None:
                raise OSError(f"{os.path.basename(path)} not bundled")
            data = json.loads(raw.decode("utf-8"))
        else:
            with gfs.open(path, encoding="utf-8", **guard) as fh:
                data = json.load(fh)
    except gfs.CredentialPathDenied:  # unchanged: never rewrapped with the file name
        raise
    except (OSError, ValueError) as exc:
        raise WritsDataError(f"{os.path.basename(path)}: {exc}") from exc
    writs, turnins = data.get("writs"), data.get("turnins")
    if not isinstance(writs, list) or not isinstance(turnins, dict) or not writs:
        raise WritsDataError(f"{os.path.basename(path)}: expected writs[] and turnins{{}}")
    seen = set()
    for w in writs:
        for key, typ in (("writ", int), ("item", int), ("count", int), ("tier", str), ("name", str), ("profs", list)):
            if not isinstance(w.get(key), typ):
                raise WritsDataError(f"{os.path.basename(path)}: writ {w.get('writ')!r} has bad {key!r}")
        if w["tier"] not in REP_BY_TIER or w["count"] < 1 or w["writ"] in seen:
            raise WritsDataError(f"{os.path.basename(path)}: writ {w['writ']} has bad tier/count or is duplicated")
        seen.add(w["writ"])
    return writs, turnins


def price_ids(loaded) -> list[int]:
    writs, _ = loaded
    return sorted({w["writ"] for w in writs} | {w["item"] for w in writs})


def unavailable(reason: str) -> dict:
    return {"ah_status": "unavailable", "reason": reason, "house": HOUSE, "source": None,
            "as_of_ct": None, "prices_sha256": None, "rep_by_tier": REP_BY_TIER,
            "pouch_avg_copper": POUCH_AVG, "assumptions": ASSUMPTIONS,
            "ranked": [], "unpriced": [], "to_next_standing": []}
