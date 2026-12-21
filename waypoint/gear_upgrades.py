"""Per-slot gear upgrade suggestions and the Rugged Leather count (box only).

    python3 -m waypoint.gear_upgrades --date YYYY-MM-DD [--inventory FILE] [--fetch-ah | --ah FILE]
                                      [--db PATH] [--raw DIR] [--out DIR] [--stdout] [--lines]

Inputs (all read-only except the outputs below):
- equipped gear: the Blizzard API pull (waypoint.db snapshots source 'blizzard-api', level 10+;
  random-suffix stats from raw/blizzard-api/<date>/<slug>/equipment.json), else the inventory
  file's equipped list (Mastercraft / EllesmereUIBags_Alts SavedVariables, any level);
- owned items: the newest inventory file (python3 -m waypoint.inventory) on or before --date;
- item stats: waypoint.itemdb (warcraft-forever connector export first, then Forever client
  data, computed); never Classic data;
- AH candidates: equippable, usable, not bind-on-pickup Forever items whose required level is
  within config/gear.json ah_req_level_window of the character's level, priced on us-111
  (forever-ah.com; --fetch-ah writes cache/ah/us-111-gear.json, a file separate from the main
  price pull) at or under ah_max_copper_per_level x level;
- quest/dungeon rewards: data/gear/reward_candidates.json (curated; may be empty).

Score = sum(weight x stat) with the per-spec weights in config/gear.json (ESTIMATES; weapon
DPS and armor are not scored, so weapons are labeled "stats only" and skipped entirely for
characters with score_weapons false). Gain = candidate score - the score of everything it
displaces (rings: the weaker of the two; a two-hander: main + off hand; an off-hand item is
never suggested beside a two-hander; a one-hander goes in the off hand only with dual wield).
A slot whose equipped item has unknown stats gets no suggestion (never compared against 0);
with no gear scan at all there are no suggestions. Per slot, a swap that keeps every worn set
bonus beats one that breaks one. Only gains >= min_gain are kept; top_n per character.
A character with an optional dual_spec block ({"spec", "label", "weights"[, "score_weapons"]}:
its 2nd talent spec) gets a second list from the same candidates scored with those weights,
gains measured against the gear worn now (the scan has no per-spec gear sets); its daily line
adds " · <label>: ..." after the main spec's upgrades. Characters without one are unchanged.
Goal lines (config/tracked_items.json, e.g. Rugged Leather banked N / 600) come from the same
inventory, with the bank scan date, a stale flag and any addon disagreement.

Only DB rows, inventory files and prices dated on or before --date are used, and Blizzard API
gear at most 7 days old. An AH refresh failure, an unusable price cache or missing item data is
a note, never a failed report (goal lines are always printed).

Outputs: <out>/<date>.json (default reports/gear/, gitignored; holds API-derived gear, so the
Blizzard pull's 30-day cleanup deletes files older than 30 days) and, with --lines, one
compact line per character for the daily report. Exit 0 ok; 2 bad input. Never prints secrets.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys

from . import guarded_fs, inventory as inv_mod, path_deny
from .itemdb import STAT_NAMES, ItemDB, load_config
from .tracked_items import load_owner

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIVE_ROOT = "/workspace/waypoint"
DEFAULT_DB = os.path.join(LIVE_ROOT, "waypoint.db")
DEFAULT_RAW = os.path.join(LIVE_ROOT, "raw", "blizzard-api")
DEFAULT_OUT = os.path.join(LIVE_ROOT, "reports", "gear")
DEFAULT_AH = os.path.join(LIVE_ROOT, "cache", "ah", "us-111-gear.json")
REWARDS = os.path.join(ROOT, "data", "gear", "reward_candidates.json")

# Character slot ids (sv_characters.SLOTS) <- Blizzard API slot names.
API_SLOT = {"Head": 1, "Neck": 2, "Shoulders": 3, "Shoulder": 3, "Shirt": 4, "Chest": 5, "Waist": 6, "Legs": 7,
            "Feet": 8, "Wrist": 9, "Hands": 10, "Ring 1": 11, "Ring 2": 12, "Finger 1": 11, "Finger 2": 12,
            "Trinket 1": 13, "Trinket 2": 14, "Back": 15, "Main Hand": 16, "Off Hand": 17, "Ranged": 18, "Tabard": 19}
API_STAT = {"STRENGTH": 4, "AGILITY": 3, "STAMINA": 7, "INTELLECT": 5, "SPIRIT": 6, "SPELL_POWER": 45,
            "SPELL_DAMAGE_DONE": 42, "SPELL_HEALING_DONE": 41, "MANA_REGENERATION": 43, "SPELL_PENETRATION": 47,
            "ATTACK_POWER": 38, "RANGED_ATTACK_POWER": 39, "CRIT_RATING": 32, "HIT_RATING": 31, "HASTE_RATING": 36,
            "DEFENSE_SKILL_RATING": 12, "DODGE_RATING": 13, "PARRY_RATING": 14, "BLOCK_RATING": 15,
            "FIRE_RESISTANCE": 51, "FROST_RESISTANCE": 52, "SHADOW_RESISTANCE": 54, "NATURE_RESISTANCE": 55,
            "ARCANE_RESISTANCE": 56}
SLOT_NAMES = {1: "Head", 2: "Neck", 3: "Shoulder", 5: "Chest", 6: "Waist", 7: "Legs", 8: "Feet", 9: "Wrist",
              10: "Hands", 11: "Ring", 12: "Ring", 13: "Trinket", 14: "Trinket", 15: "Back", 16: "Main Hand",
              17: "Off Hand", 18: "Ranged/Relic"}
# InventoryType -> the character slots it can fill.
INV_SLOTS = {1: (1,), 2: (2,), 3: (3,), 5: (5,), 20: (5,), 6: (6,), 7: (7,), 8: (8,), 9: (9,), 10: (10,),
             11: (11, 12), 12: (13, 14), 16: (15,), 13: (16,), 21: (16,), 17: (16,), 22: (17,), 14: (17,),
             23: (17,), 15: (18,), 25: (18,), 26: (18,), 28: (18,)}
RELIC_FOR = {"Shaman": 9, "Paladin": 7, "Druid": 8}
# Trinkets and relics are mostly "Use:"/"Equip:" effects that stat scores cannot see: never suggested.
NOT_SCORED_INV = {12, 28}


class GearError(ValueError):
    pass


def money(copper):
    if copper is None:
        return "?"
    g, s, c = copper // 10000, copper // 100 % 100, copper % 100
    return " ".join(p for p in (f"{g}g" if g else "", f"{s}s" if s else "", f"{c}c" if c and not g else "") if p) or "0c"


def usable(item, cls, level, cfg):
    """Can this class wear/wield it at this level? (proficiency: Forever client data, config/gear.json)."""
    if item is None or item.get("inv") not in INV_SLOTS or item["inv"] in NOT_SCORED_INV:
        return False
    if (item.get("req") or 0) > level:
        return False
    mask = cfg["class_mask"].get(cls)
    allow = item.get("allow", -1)
    if mask and allow not in (-1, 0, None) and not (allow & mask):
        return False
    prof = cfg["proficiency"].get(cls)
    if prof is None:
        return False
    if item["cls"] == 4:  # armor
        if item["sub"] == 0:  # misc: neck, rings, trinkets
            return True
        if item["inv"] == 16:
            return True  # cloaks are all cloth for every class
        if item["sub"] in (7, 8, 9, 10, 11):
            return RELIC_FOR.get(cls) == item["sub"]
        allowed = set(prof["armor"]) | (set(prof["armor_at_40"]) if level >= 40 else set())
        return item["sub"] in allowed
    if item["cls"] == 2:  # weapon
        if item["inv"] == 22 and not can_dual_wield(cls, level, cfg):
            return False  # off-hand weapons need dual wield
        opens = (prof.get("weapons_at") or {}).get(str(item["sub"]))
        if opens is not None and level < opens:
            return False
        return item["sub"] in prof["weapons"]
    return False


def can_dual_wield(cls, level, cfg):
    lvl = (cfg["proficiency"].get(cls) or {}).get("dual_wield_level")
    return lvl is not None and level >= lvl


def score(stats, weights):
    return round(sum(weights.get(str(s), 0.0) * v for s, v in stats), 2)


def stat_text(stats):
    return ", ".join(f"+{v} {STAT_NAMES.get(s, s)}" for s, v in stats)


# --------------------------------------------------------------------------- inputs

def db_characters(db_path, report_date=None):
    """The owner's US characters: {slug: {name, surname, class, level, api_gear, api_taken_at}} (read-only).
    Only rows taken on or before report_date (CT) are used, so a back-dated report never sees later data."""
    from .daily_snapshot import _companion
    slug_of = _companion().slug_of
    cutoff = f"{report_date} 23:59:59" if report_date else "9999-12-31 23:59:59"
    from urllib.parse import quote
    con = guarded_fs.sqlite_connect(f"file:{quote(os.path.abspath(db_path))}?mode=ro", uri=True, what="--db")
    try:
        out = {}
        for cid, name, surname, cls in con.execute(
                "SELECT id, name, surname, class FROM characters WHERE owner=? AND region='us'", (load_owner(),)):
            lvl = con.execute("SELECT level FROM snapshots WHERE character_id=? AND level IS NOT NULL "
                              "AND taken_at <= ? ORDER BY taken_at DESC, id DESC LIMIT 1", (cid, cutoff)).fetchone()
            api = con.execute("SELECT gear_json, taken_at FROM snapshots WHERE character_id=? AND source='blizzard-api' "
                              "AND gear_json IS NOT NULL AND is_summary=0 AND taken_at <= ? "
                              "ORDER BY taken_at DESC, id DESC LIMIT 1", (cid, cutoff)).fetchone()
            out[slug_of(name, surname)] = {"name": name, "surname": surname, "class": cls,
                                           "level": lvl[0] if lvl else None,
                                           "api_gear": json.loads(api[0]) if api else None,
                                           "api_taken_at": api[1] if api else None}
        return out
    finally:
        con.close()


def api_observed(raw_dir, slug, taken_at, notes):
    """{slot_id: (item_id, stats)} from that day's raw equipment.json (the observed instance, incl.
    random suffixes); keyed by slot so two copies of one ring keep their own stats."""
    if not taken_at:
        return {}
    path = os.path.join(raw_dir, taken_at[:10], slug, "equipment.json")
    if not guarded_fs.isfile(path, what="--raw"):  # a denied path is refused even when it does not exist
        return {}
    try:
        with guarded_fs.open(path, encoding="utf-8", what="--raw") as fh:
            doc = json.load(fh)
        items = doc.get("equipped_items") or []
        if not isinstance(items, list):
            raise ValueError("equipped_items is not a list")
    except guarded_fs.CredentialPathDenied:
        raise
    except (OSError, ValueError, AttributeError):
        notes.append("Raw equipment.json unreadable: item data stats used instead of observed ones.")
        return {}
    out, unknown = {}, set()
    for it in items:
        if not isinstance(it, dict):
            continue
        slot = API_SLOT.get(((it.get("slot") or {}).get("name")) or "")
        stats = []
        for s in it.get("stats") or []:
            t = (s.get("type") or {}).get("type")
            sid = API_STAT.get(t)
            if sid:
                stats.append([sid, int(s.get("value") or 0)])
            elif t:
                unknown.add(t)
        if slot:
            out[slot] = ((it.get("item") or {}).get("id"), stats)
    if unknown:
        notes.append(f"Unmapped Blizzard stat types ignored: {', '.join(sorted(unknown))}.")
    return out


def _stats_known(stats, rec):
    """No stats is only believable for a known white/grey item; a green+ item with no stats is
    usually a random-suffix item whose rolled stats we did not see."""
    return bool(stats) or (rec is not None and (rec.get("quality") or 0) <= 1)


API_GEAR_MAX_DAYS = 7  # older API gear is not used: stale, and it would outlive the 30-day limit in reports


def equipped_for(slug, info, inv_row, db, raw_dir, notes, report_date=None):
    """-> (source, as_of, {slot_id: {item_id, name, stats, inv, known}}) or (None, None, {}).
    known False = the item's stats are unknown: its slot gets no suggestions (never scored as 0).
    A slot missing from a gear scan is a confirmed empty slot (baseline 0)."""
    api_ok = bool(info and info.get("api_gear") and (info.get("level") or 0) >= 10)
    if api_ok and report_date and _days_between(info["api_taken_at"], report_date) > API_GEAR_MAX_DAYS:
        notes.append(f"Blizzard API gear from {info['api_taken_at'][:10]} is over {API_GEAR_MAX_DAYS} days old: "
                     "not used.")
        api_ok = False
    if api_ok:
        observed = api_observed(raw_dir, slug, info["api_taken_at"], notes)
        slots, bad = {}, set()
        for g in info["api_gear"]:
            sid = API_SLOT.get(g.get("slot"))
            if not sid:
                bad.add(str(g.get("slot")))
                continue
            rec = db.get(g["id"])
            obs = observed.get(sid)
            if obs and obs[0] == g["id"] and obs[1]:
                stats = obs[1]  # the observed instance first
            else:
                stats = (rec or {}).get("stats") or []
            known = _stats_known(stats, rec)
            slots[sid] = {"item_id": g["id"], "name": g.get("name") or (rec or {}).get("name"), "stats": stats,
                          "inv": (rec or {}).get("inv"), "known": known}
        if not bad:
            return "blizzard-api", info["api_taken_at"][:16] + " CT", slots
        # An occupied slot we cannot place: an empty-looking slot would be scored against 0.
        notes.append(f"Unknown Blizzard slot names ({', '.join(sorted(bad))}): API gear not used.")
    if inv_row and inv_row.get("equipped"):
        slots = {}
        for g in inv_row["equipped"]["items"]:
            rec = db.get(g["item_id"])
            slots[g["slot_id"]] = {"item_id": g["item_id"], "name": (rec or {}).get("name"),
                                   "stats": (rec or {}).get("stats") or [], "inv": (rec or {}).get("inv"),
                                   "known": _stats_known((rec or {}).get("stats"), rec)}
        return inv_row["equipped"]["source"], inv_row["equipped"]["scanned_ct"], slots
    return None, None, {}


def owned_items(inv_row):
    """{item_id: place} for items in bags/bank/mail (first place found)."""
    out = {}
    for place in ("bags", "bank", "mail"):
        p = (inv_row or {}).get("places", {}).get(place) or {}
        for r in p.get("items") or []:
            out.setdefault(r["item_id"], place)
    return out


def load_rewards(path=REWARDS):
    if not guarded_fs.isfile(path, what="rewards"):  # a denied path is refused even when it does not exist
        return []
    with guarded_fs.open(path, encoding="utf-8", what="rewards") as fh:
        return json.load(fh).get("items", [])


def load_ah(path):
    """-> (prices {id: row}, as_of) or (None, None) when there is no cache. Validated like the main
    price file (ah_prices.load_prices: us-111 house id and key, schema, as_of)."""
    from . import ah_prices
    if not path or not guarded_fs.isfile(path, what="--ah"):  # a denied path is refused even when it does not exist
        return None, None
    try:
        doc, _ = ah_prices.load_prices(path)
        return {int(k): v for k, v in doc["prices"].items()}, doc.get("as_of")
    except guarded_fs.CredentialPathDenied:
        raise
    except (ah_prices.PricesError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise GearError(f"gear price cache unusable: {exc}") from None


# --------------------------------------------------------------------------- core

TWO_HAND = 17
OFF_HAND_INV = (14, 22, 23)  # shield, off-hand weapon, held in off hand
WEAPON_SLOTS = (16, 17, 18)


def slot_baseline(slots, weights):
    """{slot_id: score} for slots 1..18 with known contents (a confirmed empty slot = 0)."""
    return {s: (score(slots[s]["stats"], weights) if s in slots else 0.0)
            for s in SLOT_NAMES if s not in slots or slots[s]["known"]}


def placements(item, base, weights, slots, cls=None, level=0, cfg=None):
    """-> [(gain, replaced slot_id, displaced slot ids)] for every legal slot (both rings, both
    hands with dual wield). A slot whose equipped item has unknown stats is never compared (no
    gain against a fake 0); with an occupied main hand of unknown type only a two-hander is tried."""
    if any(slots.get(x, {}).get("item_id") == item["id"] for x in INV_SLOTS[item["inv"]]):
        return []  # already wearing it
    sc = score(item["stats"], weights)
    main_inv = (slots.get(16) or {}).get("inv")
    main_unknown = 16 in slots and not main_inv  # None or 0 (no slot in the record): could be a two-hander
    options = []
    if item["inv"] == TWO_HAND:  # replaces main + off hand
        options.append((16, (16, 17)))
    elif item["inv"] in OFF_HAND_INV:
        if main_inv != TWO_HAND and not main_unknown:  # beside a two-hander it cannot be equipped
            options.append((17, (17,)))
    elif item["inv"] == 13:  # one-hand: main hand, or off hand with dual wield
        if not main_unknown:
            options.append((16, (16,) + ((17,) if main_inv == TWO_HAND else ())))
            if cfg and can_dual_wield(cls, level, cfg) and main_inv != TWO_HAND:
                options.append((17, (17,)))
    else:
        options += [(s, (s,)) for s in INV_SLOTS[item["inv"]]]
    out = []
    for slot, displaced in options:
        if any(d not in base for d in displaced):
            continue  # unknown stats in a displaced slot
        out.append((round(sc - sum(base[d] for d in displaced), 2), slot, displaced))
    return out


def gain_for(item, base, weights, slots, cls=None, level=0, cfg=None):
    """-> (gain, replaced slot_id, displaced slot ids) for the best legal slot, or (None, None, ())."""
    opts = placements(item, base, weights, slots, cls, level, cfg)
    if not opts:
        return None, None, ()
    return max(opts, key=lambda o: o[0])


def set_loss(item, displaced, slots, db, worn_sets):
    """-> {"name", "worn", "lost_bonus_at"} when taking off the displaced items drops a set bonus."""
    off = {}
    for d in displaced:  # pieces of one set taken off together count together (a two-hander)
        rec = db.get(slots[d]["item_id"]) if d in slots and slots[d].get("item_id") else None
        sid = (rec or {}).get("set") or 0
        if sid:
            off[sid] = off.get(sid, 0) + 1
    if item.get("set") in off:
        off[item["set"]] -= 1  # the new item is a piece of that set too
    for sid, k in off.items():
        if k <= 0:
            continue
        info_set = db.sets.get(sid)
        n = worn_sets.get(sid, 0)
        lost = [t for t in (info_set or {}).get("thresholds", []) if n - k < t <= n]
        if lost:
            return {"name": info_set["name"], "worn": n, "lost_bonus_at": lost[0]}
    return None


def in_ah_window(item, level, cfg):
    lo = max(1, level - cfg["ah_req_level_window"])
    return lo <= (item.get("req") or 0) <= level


def weapon_like(item):
    return item["cls"] == 2 or item["inv"] in (15, 25, 26, 28)


def ah_candidate_ids(db, cls, level, cfg, weights, score_weapons=True):
    """Per slot, the best ah_candidates_per_slot not-BoP usable items in the level window (by computed score)."""
    per_slot = {}
    for item in db.candidates():
        if item["bop"] or item["quality"] < 2 or not in_ah_window(item, level, cfg):
            continue
        if not usable(item, cls, level, cfg) or (not score_weapons and weapon_like(item)):
            continue
        sc = score(item["stats"], weights)
        if sc <= 0:
            continue
        key = INV_SLOTS[item["inv"]][0]
        per_slot.setdefault(key, []).append((sc, item["id"]))
    ids = set()
    for lst in per_slot.values():
        lst.sort(key=lambda t: (-t[0], t[1]))
        ids.update(i for _, i in lst[:cfg["ah_candidates_per_slot"]])
    return ids


def rank_upgrades(cands, weights, slots, cls, level, cfg, db, worn_sets, score_weapons=True):
    """The top_n upgrades for one set of weights: best per slot, set-keeping swaps first."""
    base = slot_baseline(slots, weights)
    best = {}
    for item, how in cands:
        if not score_weapons and weapon_like(item):
            continue
        opts = []
        for g, slot, displaced in placements(item, base, weights, slots, cls, level, cfg):
            if g < cfg["min_gain"]:
                continue
            br = set_loss(item, displaced, slots, db, worn_sets)
            opts.append(((br is None, g), g, slot, br))
        if not opts:
            continue
        _, g, slot, br = max(opts, key=lambda o: o[0])  # a placement that keeps every set bonus first
        how = dict(how)
        if br:
            how["breaks_set"] = br
        if weapon_like(item):
            how["stats_only"] = True  # weapon damage/DPS not scored
        key = "Main Hand" if item["inv"] == TWO_HAND else SLOT_NAMES[slot]
        # Per slot: a swap that keeps every set bonus always beats one that breaks one.
        rank = ("breaks_set" not in how, g, how["kind"] == "owned", -(how.get("price") or 0))
        if key not in best or rank > best[key][0]:
            cur = slots.get(slot) or {}
            best[key] = (rank, {"slot": key, "item_id": item["id"], "name": item["name"], "gain": g,
                                "stats": stat_text(item["stats"]), "stats_source": item["source"],
                                "req_level": item["req"], "replaces": cur.get("name"), **how})
    ups = sorted((v for _, v in best.values()), key=lambda u: ("breaks_set" in u, -u["gain"], u["slot"]))
    return ups[:cfg["top_n"]]


def suggest(slug, info, inv_row, db, cfg, ah_prices, rewards, raw_dir, report_date=None):
    ccfg = cfg["characters"].get(slug)
    cls = (info or {}).get("class") or (ccfg or {}).get("class")
    level = (info or {}).get("level")
    out = {"slug": slug, "class": cls, "level": level, "spec": (ccfg or {}).get("spec"),
           "equipped_source": None, "equipped_as_of": None, "unknown_slots": [], "checked": [],
           "upgrades": [], "notes": []}
    if ccfg is None:
        out["notes"].append("No stat weights for this character in config/gear.json.")
        return out
    weights = ccfg["weights"]
    score_weapons = ccfg.get("score_weapons", True)
    if not db.computed and not db.connector:
        out["no_item_data"] = True
        out["notes"].append("No Forever item data (connector export or client index): upgrades not checked.")
        return out
    src, as_of, slots = equipped_for(slug, info, inv_row, db, raw_dir, out["notes"], report_date)
    out["equipped_source"], out["equipped_as_of"] = src, as_of
    if not slots:
        out["notes"].append("Equipped gear unknown (no usable Blizzard API gear and no Mastercraft or "
                            "EllesmereUIBags_Alts gear scan on the box): no suggestions.")
        return out
    if level is None:
        out["notes"].append("Level unknown: no suggestions.")
        return out
    never = {13, 14} | ({18} if cls in RELIC_FOR else set())  # trinkets, relics: never suggested anyway
    out["unknown_slots"] = sorted({SLOT_NAMES[s] for s, v in slots.items()
                                   if not v["known"] and s in SLOT_NAMES and s not in never})
    cands = []
    scanned = [p for p in ("bags", "bank", "mail")
               if ((inv_row or {}).get("places", {}).get(p) or {}).get("status") == "ok"]
    if scanned:
        out["checked"].append("/".join(scanned))
    if inv_row is not None:
        for iid, place in owned_items(inv_row).items():
            item = db.get(iid)
            if usable(item, cls, level, cfg) and item["stats"]:
                cands.append((item, {"kind": "owned", "where": place}))
    if ah_prices is not None:
        out["checked"].append("us-111 AH")
        cap = cfg["ah_max_copper_per_level"] * level
        for iid, p in ah_prices.items():
            item = db.get(iid)
            if (item and usable(item, cls, level, cfg) and not item["bop"] and in_ah_window(item, level, cfg)
                    and p.get("min_unit") and p["min_unit"] <= cap):
                cands.append((item, {"kind": "ah", "where": "us-111 AH", "price": p["min_unit"],
                                     "listed": p.get("quantity")}))
    if rewards:
        out["checked"].append("rewards")
        for r in rewards:
            item = db.get(r["item_id"])
            if usable(item, cls, level, cfg) and item["stats"]:
                cands.append((item, {"kind": "reward", "where": r.get("source", "quest/dungeon reward")}))
    worn_sets = {}
    for v in slots.values():
        rec = db.get(v["item_id"]) if v.get("item_id") else None
        if rec and rec.get("set"):
            worn_sets[rec["set"]] = worn_sets.get(rec["set"], 0) + 1
    out["upgrades"] = rank_upgrades(cands, weights, slots, cls, level, cfg, db, worn_sets, score_weapons)
    dual = ccfg.get("dual_spec")
    if dual and dual.get("weights"):
        # The 2nd talent spec: same candidates, its own weights, gains against the gear worn now.
        out["dual_spec"] = {"spec": dual.get("spec"), "label": dual.get("label") or "2nd spec",
                            "upgrades": rank_upgrades(cands, dual["weights"], slots, cls, level, cfg, db, worn_sets,
                                                      dual.get("score_weapons", score_weapons))}
    if out["unknown_slots"]:
        out["notes"].append(f"No Forever stats for the item in {', '.join(out['unknown_slots'])}: "
                            "no suggestions for those slots.")
    if not score_weapons:
        out["notes"].append("Weapons not suggested (weapon DPS is not scored).")
    out["notes"].append("Trinkets and relics are not scored (on-use effects).")
    if inv_row is None:
        out["notes"].append("No inventory scan on the box: bags/bank/mail not checked.")
    return out


def _days_between(ct_text, report_date):
    from datetime import date
    return (date.fromisoformat(report_date) - date.fromisoformat(ct_text[:10])).days


def tracked_lines(inv_row, inv_date, full_name, report_date, tracked=None):
    """Goal lines (config/tracked_items.json targets for this character), e.g. Rugged Leather banked."""
    from . import tracked_items
    tracked = tracked if tracked is not None else tracked_items.load()
    out = []
    for item in tracked["items"]:
        for t in item["targets"]:
            if t.get("character") != full_name:
                continue
            out.append(goal_line(inv_row, inv_date, item["item_id"], item["name"], t["goal"], report_date))
    return out


def goal_line(inv_row, inv_date, item_id, name, goal, report_date):
    head = f"{name} banked:"
    if inv_row is None:
        return {"item_id": item_id, "status": "unknown", "total": None,
                "text": f"{head} unknown / {goal} (no inventory scan on the box)"}
    t = inv_mod.item_total(inv_row, item_id)
    t["item_id"] = item_id
    if t["status"] == "unknown":
        miss = [p for p in ("bags", "bank") if t[p] is None]
        return {**t, "text": f"{head} unknown / {goal} ({' and '.join(miss)} never scanned)"}
    bank_ct = inv_row["places"]["bank"]["scanned_ct"]
    quals = [f"bags {t['bags']}, bank {t['bank']}" + (f", mail {t['mail']}" if t["mail"] is not None else "")]
    if t["mail"] is None:
        quals.append("mail never scanned")
    quals.append(f"bank scan {bank_ct[:10]}")
    stale = _days_between(bank_ct, report_date) > inv_mod_bank_stale()
    if stale:
        quals.append(f"bank scan >{inv_mod_bank_stale()} days old")
    t["bank_stale"] = stale
    dis = [d for d in inv_row.get("disagreements", []) if d.get("item_id") == item_id and d["place"] != "equipped"]
    if dis:
        quals.append("addons disagree: " + ", ".join(
            f"{d['place']} Mastercraft {d['mastercraft']} vs EllesmereUI {d['ellesmere']}"
            + (f" (newer: {'EllesmereUI' if d['newer'] == 'EllesmereUIBags_Alts' else d['newer']})"
               if d.get("newer") and d["newer"] != "same" else "") for d in dis))
    have = f"at least {t['total']}" if t["mail"] is None else str(t["total"])
    return {**t, "text": f"{head} {have} / {goal} ({'; '.join(quals)}; inventory {inv_date})"}


def inv_mod_bank_stale():
    from .tracked_items import BANK_STALE_DAYS
    return BANK_STALE_DAYS


def build(report_date, db_path, raw_dir, inventory_path, ah_path, cfg=None, db=None, rewards=None,
          notes=None, tracked=None):
    cfg = cfg or load_config()
    db = db or ItemDB.load()
    notes = list(notes or []) + list(getattr(db, "notes", []) or [])
    if not db.computed and not db.connector:
        notes.append("No Forever item data (run python3 -m waypoint.itemdb --build-cache"
                     "): upgrades not checked; goal lines still reported.")
    elif not db.computed:
        notes.append("No Forever client index (run python3 -m waypoint.itemdb --build-cache"
                     "): no new AH candidates searched (cached prices still used), class masks and item sets unknown.")
    chars = db_characters(db_path, report_date)
    inv_doc = inv_mod.load_doc(inventory_path) if inventory_path else None
    if inv_doc and inv_doc["date"] > report_date:
        raise GearError(f"inventory {inv_doc['date']} is after --date {report_date}")
    if inv_doc and inv_doc["pc_status"] != "ok":
        notes.append(f"Inventory {inv_doc['date']} has pc_status {inv_doc['pc_status']}: no inventory used.")
        inv_doc = None
    inv_rows = {r["slug"]: r for r in (inv_doc or {}).get("characters", []) if r["found_in"]}
    try:
        ah_prices, ah_as_of = load_ah(ah_path)
    except GearError as exc:  # an unusable optional cache never blocks the report
        ah_prices, ah_as_of = None, None
        notes.append(f"AH not checked ({exc}).")
    ah_day = _ct_day(ah_as_of) if ah_as_of else None  # as_of is UTC; report dates are CT
    if ah_as_of and ah_day is None:
        notes.append("AH not checked (gear price cache has no usable as_of).")
        ah_prices, ah_as_of = None, None
    elif ah_day and ah_day > report_date:
        notes.append(f"AH not checked (gear prices are from {ah_day} CT, after --date {report_date}).")
        ah_prices, ah_as_of = None, None
    elif ah_day and _days_between(ah_day, report_date) > 1:
        notes.append(f"AH prices stale (from {ah_day} CT).")
    rewards = load_rewards() if rewards is None else rewards
    rows = []
    for slug in cfg["characters"]:
        info = chars.get(slug)
        row = suggest(slug, info, inv_rows.get(slug), db, cfg, ah_prices, rewards, raw_dir, report_date)
        full = f"{info['name']} {info['surname']}" if info else None
        if full is None:
            first, _, last = slug.partition("-")
            full = f"{first.capitalize()} {last.capitalize()}"
        row["goals"] = tracked_lines(inv_rows.get(slug), inv_doc["date"] if inv_doc else None, full,
                                     report_date, tracked)
        rows.append(row)
    return {"format": "waypoint-gear-upgrades", "schema_version": 1, "date": report_date,
            "inventory_date": inv_doc["date"] if inv_doc else None,
            "inventory_pc_status": inv_doc["pc_status"] if inv_doc else None,
            "ah_as_of": ah_as_of, "item_data": {"build": db.build, "connector_items": len(db.connector),
                                                "computed_items": len(db.computed)},
            "weights_note": cfg["weights_note"], "notes": notes, "characters": rows}


def _ct_day(as_of):
    """UTC as_of -> CT date 'YYYY-MM-DD', or None when unparseable."""
    from . import ah_prices
    try:
        return ah_prices.scanned_at_ct(as_of)[:10]
    except (ah_prices.PricesError, ValueError, TypeError, AttributeError):
        return None


def _upgrade_text(u):
    how = {"owned": f"in your {u['where']}", "ah": f"AH {money(u.get('price'))}", "reward": u["where"]}[u["kind"]]
    if u.get("stats_only"):
        how += ", stats only (DPS not scored)"
    if u.get("breaks_set"):
        b = u["breaks_set"]
        how += f", loses {b['name']} {b['lost_bonus_at']}-pc bonus"
    return f"{u['slot']}: {u['name']} (+{u['gain']:g} est., {how})"


def lines(doc):
    """One line per character. Gains are estimates (config/gear.json weights): marked 'est.'."""
    out = []
    for r in doc["characters"]:
        name = r["slug"].split("-", 1)[1].capitalize()
        bits = [_upgrade_text(u) for u in r["upgrades"]]
        if bits:
            text = "; ".join(bits)
        elif r.get("no_item_data"):
            text = "upgrades not checked (no Forever item data)"
        elif not r["equipped_source"]:
            text = "gear unknown"
        elif r["level"] is None:
            text = "level unknown"
        elif not r.get("checked"):
            text = "upgrades not checked (no inventory, AH or reward data)"
        else:
            text = f"no upgrades found (checked {', '.join(r['checked'])})"
        if r.get("unknown_slots"):
            text += f" [{', '.join(r['unknown_slots'])}: stats unknown]"
        day = doc.get("date") or ""
        if day and r.get("equipped_as_of") and r["equipped_as_of"][:10] < day:
            text += f" [gear as of {r['equipped_as_of'][:10]}]"
        ah_day = _ct_day(doc["ah_as_of"]) if doc.get("ah_as_of") else None
        if any(u["kind"] == "ah" for u in r["upgrades"]) and day and ah_day and ah_day < day:
            text += f" [AH prices from {ah_day}]"
        dual = r.get("dual_spec")
        if dual is not None:
            dual_bits = [_upgrade_text(u) for u in dual["upgrades"]]
            text += f" · {dual['label']}: " + ("; ".join(dual_bits) if dual_bits else "no upgrades found")
        line = f"{name}: {text}"
        for g in r.get("goals") or []:
            line += f" · {g['text']}"
        out.append(line)
    shown = ("AH not checked", "AH refresh failed", "AH prices stale", "No Forever", "Client index",
             "Connector export")
    if any(n.startswith(shown) for n in doc.get("notes", [])):
        out.append("Gear notes: " + " ".join(n for n in doc["notes"] if n.startswith(shown)))
    return out


def fetch_ah(report_date, db_path, cfg, db, path):
    """Price the candidate ids on us-111 into their own cache file (the main price pull is untouched).
    -> number of ids priced, or None when there was nothing to price."""
    from . import ah_prices
    chars = db_characters(db_path, report_date)
    ids = set()
    for slug, c in cfg["characters"].items():
        info = chars.get(slug) or {}
        if info.get("level"):
            cls = info.get("class") or c["class"]
            ids |= ah_candidate_ids(db, cls, info["level"], cfg, c["weights"], c.get("score_weapons", True))
            dual = c.get("dual_spec")
            if dual and dual.get("weights"):  # the 2nd spec's best AH candidates too
                ids |= ah_candidate_ids(db, cls, info["level"], cfg, dual["weights"],
                                        dual.get("score_weapons", c.get("score_weapons", True)))
    doc = ah_prices.fetch(sorted(ids)) if ids else None
    if doc is None:
        return None
    _write_json(path, doc)
    return len(ids)


def _write_json(path, doc):
    folder = os.path.dirname(os.path.abspath(path))
    guarded_fs.isfile(path, what="--out")  # a denied output is refused before any folder or temp file is made
    guarded_fs.makedirs(folder, exist_ok=True, what="--out")
    fd, tmp = guarded_fs.mkstemp(folder, suffix=".tmp", what="--out")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1, sort_keys=True)
        os.chmod(tmp, 0o644)
        guarded_fs.replace(tmp, path, what="--out")
    except BaseException:
        if os.path.exists(tmp):
            guarded_fs.unlink(tmp, what="--out")
        raise


@guarded_fs.exits_2_on_denial("gear_upgrades: FAILED")
def main(argv=None):
    load_owner()  # first: before any argument, AH refresh, read or output
    from . import ah_prices
    from .daily_snapshot import _emit, _iso_date, _today_ct, check_input_path
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.gear_upgrades", description=__doc__.split("\n\n")[0])
    ap.add_argument("--date", type=_iso_date, default=_today_ct())
    ap.add_argument("--inventory", default=None, help="inventory JSON (default: newest usable file in "
                                                      "$WAYPOINT_INVENTORY_DIR or snapshots/inventory/ on or before --date)")
    ap.add_argument("--db", default=os.environ.get("WAYPOINT_DB", DEFAULT_DB))
    ap.add_argument("--raw", default=DEFAULT_RAW)
    ap.add_argument("--ah", default=DEFAULT_AH, help="us-111 gear prices cache (default cache/ah/us-111-gear.json)")
    ap.add_argument("--fetch-ah", action="store_true", help="refresh --ah from forever-ah.com first (~1 req/s)")
    ap.add_argument("--out", default=DEFAULT_OUT)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--stdout", action="store_true", help="print the JSON (no file)")
    mode.add_argument("--lines", action="store_true", help="write the file and print the daily-report lines")
    args = ap.parse_args(argv)
    for flag, v in (("--inventory", args.inventory), ("--db", args.db), ("--raw", args.raw), ("--ah", args.ah), ("--out", args.out)):
        if v:
            path_deny.check_path(v, what=flag)  # ahead of check_input_path, whose refusal names the path part
    notes = []
    try:
        for flag, v in (("--inventory", args.inventory), ("--db", args.db), ("--raw", args.raw), ("--ah", args.ah), ("--out", args.out)):
            if v:
                check_input_path(v, flag)
        inv_dir = os.environ.get("WAYPOINT_INVENTORY_DIR", inv_mod.DEFAULT_OUT)
        inv_path = args.inventory or inv_mod.latest(inv_dir, args.date)
        cfg, db = load_config(), ItemDB.load()
        if args.fetch_ah:
            try:
                n = fetch_ah(args.date, args.db, cfg, db, args.ah)
                print(f"gear_upgrades: priced {n or 0} candidate ids on us-111 -> {args.ah}", file=sys.stderr)
            except guarded_fs.CredentialPathDenied:
                raise
            except Exception as exc:  # an unavailable or odd source never blocks the report
                notes.append(f"AH refresh failed ({type(exc).__name__}); using the previous gear price cache if any.")
                print(f"gear_upgrades: AH refresh failed, continuing: {type(exc).__name__}: {exc}", file=sys.stderr)
        doc = build(args.date, args.db, args.raw, inv_path, args.ah, cfg, db, notes=notes)
    except guarded_fs.CredentialPathDenied:
        raise  # exits_2_on_denial prints the one refusal line
    except (GearError, inv_mod.InventoryError, OSError, ValueError, KeyError, sqlite3.Error) as exc:
        print(f"gear_upgrades: FAILED: {exc}", file=sys.stderr)
        return 2
    if args.stdout:
        _emit(doc)
        return 0
    path = os.path.join(args.out, f"{args.date}.json")
    _write_json(path, doc)
    print(f"gear_upgrades: {path}", file=sys.stderr)
    if args.lines:
        print("\n".join(lines(doc)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
