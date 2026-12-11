"""T-002 item 2: rank Craftsman's Writs by us-111 cost per Commerce Authority rep.

Method (research/writs-waylaid-crafting.md section 2):
    net copper = named writ min unit buyout + requested item min unit x count - average coin pouch
    copper per rep = net / rep
Writ -> requested item and count: research/writs-data-craftmanshelper-1.11.1.json
(Craftman's Helper 1.11.1 Data/Writs.lua). Rep per tier and pouch averages are
not in that file; they come from the research note and are labelled.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import date as _date, datetime, timezone

from . import guarded_fs as gfs
from . import sv_characters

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
# Flags from the research note; all unverified in game.
FLAGS = {
    264012: "horde_only_unverified", 264013: "horde_only_unverified",
    264016: "horde_only_unverified", 264041: "horde_only_unverified",
    264116: "reported_bugged_unverified",
}
SKIP_FOR_PLAN = {"horde_only_unverified", "reported_bugged_unverified"}
STALE_AFTER_DAYS = 1
HOUSE, HOUSE_ID, HOUSE_KEY = "us-111", 111, 3  # forever-ah /v1/houses: us-111 is house_key 3 (us-110 is 2)
SIDE = {"Alliance": "2586", "Horde": "2587"}  # writ rep: Azeroth Commerce Authority / Durotar Supply and Logistics


class WritsDataError(ValueError):
    """The writ mapping file is missing or malformed."""


class WritsDataDenied(WritsDataError, gfs.CredentialPathDenied):
    """A writs data path that names or resolves into a credential/token/config location."""


class PricesInvalid(ValueError):
    """A prices document build() must not use (wrong house, bad as_of)."""


def parse_as_of(value) -> datetime:
    """'YYYY-MM-DDTHH:MM:SSZ' -> aware UTC datetime; a real calendar time or PricesInvalid."""
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        raise PricesInvalid(f"as_of {value!r} is not a real UTC time (YYYY-MM-DDTHH:MM:SSZ)") from None


def check_house(doc) -> None:
    got = (doc.get("house"), doc.get("house_id"), doc.get("house_key"))
    if got != (HOUSE, HOUSE_ID, HOUSE_KEY):
        raise PricesInvalid(f"prices are for house {got[0]!r} (id {got[1]!r}, key {got[2]!r}), not {HOUSE} "
                            f"(id {HOUSE_ID}, key {HOUSE_KEY}); us-110 is PvP Alliance and never used")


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


def build(prices_doc: dict, prices_raw: bytes, report_date: str, characters: list, loaded=None) -> dict:
    """Raises PricesInvalid for a house other than us-111 or a bad as_of, whoever the caller is."""
    check_house(prices_doc)
    as_of = sv_characters.ct_datetime(parse_as_of(prices_doc["as_of"]).timestamp())
    as_of_ct = as_of.strftime("%Y-%m-%d %H:%M CT")
    age_days = (_date.fromisoformat(report_date) - as_of.date()).days  # both CT calendar days
    if age_days < 0:
        out = unavailable(f"Prices are from {as_of_ct}, after the report date {report_date}; "
                          "not used for an earlier day.")
        out.update(source=prices_doc["source"], as_of_ct=as_of_ct, prices_sha256=hashlib.sha256(prices_raw).hexdigest())
        return out
    writs, turnins = loaded or load_writs()
    prices = prices_doc["prices"]
    ranked, unpriced = [], []
    for w in writs:
        wp, ip = prices.get(str(w["writ"])), prices.get(str(w["item"]))
        if wp is None or ip is None:
            unpriced.append({"writ_id": w["writ"], "name": w["name"], "tier": w["tier"],
                             "not_listed": [k for k, v in (("writ", wp), ("item", ip)) if v is None]})
            continue
        rep = REP_BY_TIER[w["tier"]]
        item_copper = ip["min_unit"] * w["count"]
        net = wp["min_unit"] + item_copper - POUCH_AVG[w["tier"]]
        cust = turnins.get(str(w.get("turnIn"))) or {}
        flags = [FLAGS[w["writ"]]] if w["writ"] in FLAGS else []
        if w["count"] > 1:
            flags.append("multi_item_min_unit_estimate")
        ranked.append({
            "writ_id": w["writ"], "name": w["name"], "tier": w["tier"], "professions": sorted(w["profs"]),
            "rep": rep, "writ_copper": wp["min_unit"], "item_id": w["item"], "item_count": w["count"],
            "item_copper": item_copper, "pouch_avg_copper": POUCH_AVG[w["tier"]], "net_copper": net,
            "copper_per_rep": round(net / rep, 1),
            "customer": cust.get("name"), "zone": cust.get("zone"), "flags": flags,
        })
    ranked.sort(key=lambda r: (r["net_copper"] / r["rep"], r["writ_id"]))
    for i, r in enumerate(ranked, 1):
        r["rank"] = i

    plans = []
    for c in characters:
        rep = (c.get("supply_factions") or {}).get(SIDE.get(c.get("faction")))  # v5: the character's side
        if not rep or rep["level_name"] == "Exalted" or rep["hi"] < rep["value"]:
            continue
        need, got, cost, picked = rep["hi"] - rep["value"], 0, 0, 0
        for r in ranked:
            if got >= need:
                break
            if SKIP_FOR_PLAN & set(r["flags"]):
                continue
            got += r["rep"]; cost += r["net_copper"]; picked += 1
        plans.append({"slug": c["slug"], "display_name": c.get("display_name"), "standing": rep["level_name"],
                      "to_next": need, "writs": picked, "rep": got, "net_copper": cost,
                      "reachable_today": got >= need,
                      "note": "Cheapest priced writs, each order once; skips Horde-only/bugged flags; ignores travel."})

    stale = age_days > STALE_AFTER_DAYS
    return {
        "ah_status": "stale" if stale else "ok",
        "reason": (f"Prices are from {as_of_ct}, {age_days} days before {report_date} "
                   f"(more than {STALE_AFTER_DAYS} day, CT calendar days).") if stale else None,
        "house": HOUSE, "source": prices_doc["source"], "as_of_ct": as_of_ct,
        "prices_sha256": hashlib.sha256(prices_raw).hexdigest(),
        "rep_by_tier": REP_BY_TIER, "pouch_avg_copper": POUCH_AVG, "assumptions": ASSUMPTIONS,
        "ranked": ranked, "unpriced": unpriced, "to_next_standing": plans,
    }
