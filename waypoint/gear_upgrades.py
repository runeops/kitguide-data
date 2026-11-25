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
DPS and armor are not scored). Gain = candidate score - equipped score for that slot (rings
and trinkets: the weaker of the two; a two-hander: main + off hand). Only gains >= min_gain
are kept; top_n per character.

Outputs: <out>/<date>.json (default reports/gear/, gitignored) and, with --lines, one compact
line per character for the daily report. Exit 0 ok; 2 bad input. Never prints secrets.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys

from . import inventory as inv_mod
from .itemdb import STAT_NAMES, ItemDB, load_config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIVE_ROOT = "/workspace/waypoint"
DEFAULT_DB = os.path.join(LIVE_ROOT, "waypoint.db")
DEFAULT_RAW = os.path.join(LIVE_ROOT, "raw", "blizzard-api")
DEFAULT_OUT = os.path.join(LIVE_ROOT, "reports", "gear")
DEFAULT_AH = os.path.join(LIVE_ROOT, "cache", "ah", "us-111-gear.json")
REWARDS = os.path.join(ROOT, "data", "gear", "reward_candidates.json")
RUGGED = 8170
RUGGED_GOAL = 600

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
    """Can this class wear/wield it at this level? (proficiency table: Classic rules, assumed)."""
    if item is None or item["inv"] not in INV_SLOTS or item["inv"] in NOT_SCORED_INV:
        return False
    if item.get("req", 0) > level:
        return False
    mask = cfg["class_mask"].get(cls)
    allow = item.get("allow", -1)
    if mask and allow not in (-1, 0) and not (allow & mask):
        return False
    prof = cfg["proficiency"].get(cls)
    if prof is None:
        return False
    if item["cls"] == 4:  # armor
        if item["sub"] == 0:  # misc: neck, rings, trinkets, cloaks are cloth (1)
            return True
        if item["inv"] == 16:
            return True  # cloaks are all cloth for every class
        if item["sub"] in (7, 8, 9, 10, 11):
            return RELIC_FOR.get(cls) == item["sub"]
        allowed = set(prof["armor"]) | (set(prof["armor_at_40"]) if level >= 40 else set())
        return item["sub"] in allowed
    if item["cls"] == 2:  # weapon
        if item["inv"] == 22 and not prof["dual_wield"]:
            return False  # off-hand weapons need dual wield
        return item["sub"] in prof["weapons"]
    return False


def score(stats, weights):
    return round(sum(weights.get(str(s), 0.0) * v for s, v in stats), 2)


def stat_text(stats):
    return ", ".join(f"+{v} {STAT_NAMES.get(s, s)}" for s, v in stats)


# --------------------------------------------------------------------------- inputs

def db_characters(db_path):
    """Nathan's characters: {slug: {name, surname, class, level, api_gear, api_taken_at}} (read-only)."""
    from .daily_snapshot import _companion
    slug_of = _companion().slug_of
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        out = {}
        for cid, name, surname, cls in con.execute(
                "SELECT id, name, surname, class FROM characters WHERE owner='Nathan'"):
            lvl = con.execute("SELECT level FROM snapshots WHERE character_id=? AND level IS NOT NULL "
                              "ORDER BY taken_at DESC, id DESC LIMIT 1", (cid,)).fetchone()
            api = con.execute("SELECT gear_json, taken_at FROM snapshots WHERE character_id=? AND source='blizzard-api' "
                              "AND gear_json IS NOT NULL AND is_summary=0 ORDER BY taken_at DESC, id DESC LIMIT 1",
                              (cid,)).fetchone()
            out[slug_of(name, surname)] = {"name": name, "surname": surname, "class": cls,
                                           "level": lvl[0] if lvl else None,
                                           "api_gear": json.loads(api[0]) if api else None,
                                           "api_taken_at": api[1] if api else None}
        return out
    finally:
        con.close()


def api_suffix_stats(raw_dir, slug, taken_at):
    """{item_id: stats} from that day's raw equipment.json (exact, incl. random suffixes)."""
    if not taken_at:
        return {}
    path = os.path.join(raw_dir, taken_at[:10], slug, "equipment.json")
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    out = {}
    for it in doc.get("equipped_items") or []:
        stats = []
        for s in it.get("stats") or []:
            sid = API_STAT.get((s.get("type") or {}).get("type"))
            if sid:
                stats.append([sid, int(s.get("value") or 0)])
        out[(it.get("item") or {}).get("id")] = stats
    return out


def equipped_for(slug, info, inv_row, db, raw_dir):
    """-> (source, as_of, {slot_id: {item_id, name, stats, score_src}}) or (None, None, {})."""
    if info and info.get("api_gear") and (info.get("level") or 0) >= 10:
        exact = api_suffix_stats(raw_dir, slug, info["api_taken_at"])
        slots = {}
        for g in info["api_gear"]:
            sid = API_SLOT.get(g.get("slot"))
            if not sid:
                continue
            rec = db.get(g["id"])
            stats = rec["stats"] if rec and rec["stats"] else exact.get(g["id"], [])
            src = (rec or {}).get("source", "blizzard-api") if rec and rec["stats"] else "blizzard-api"
            slots[sid] = {"item_id": g["id"], "name": g.get("name") or (rec or {}).get("name"), "stats": stats, "src": src}
        return "blizzard-api", info["api_taken_at"][:16] + " CT", slots
    if inv_row and inv_row.get("equipped"):
        slots = {}
        for g in inv_row["equipped"]["items"]:
            rec = db.get(g["item_id"])
            slots[g["slot_id"]] = {"item_id": g["item_id"], "name": (rec or {}).get("name"),
                                   "stats": (rec or {}).get("stats", []), "src": (rec or {}).get("source", "unknown")}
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
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return json.load(fh).get("items", [])


def load_ah(path):
    if not path or not os.path.isfile(path):
        return None, None
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    if doc.get("house") != "us-111":
        raise GearError(f"{os.path.basename(path)}: house {doc.get('house')!r} is not us-111")
    return {int(k): v for k, v in doc["prices"].items()}, doc.get("as_of")


# --------------------------------------------------------------------------- core

def slot_baseline(slots, weights):
    """{slot_id: score} for equipped slots 1..18 (missing slot = 0)."""
    return {s: score(slots[s]["stats"], weights) if s in slots else 0.0 for s in SLOT_NAMES}


def gain_for(item, base, weights, slots):
    """-> (gain, replaced slot_id) for the best slot this item can fill."""
    sc = score(item["stats"], weights)
    best = None
    for s in INV_SLOTS[item["inv"]]:
        if item["inv"] == 17:  # two-hander replaces main + off hand
            g = sc - base[16] - base.get(17, 0.0)
        else:
            g = sc - base[s]
        if any(slots.get(x, {}).get("item_id") == item["id"] for x in INV_SLOTS[item["inv"]]):
            return None, None  # already wearing it
        if best is None or g > best[0]:
            best = (g, s)
    return round(best[0], 2), best[1]


def ah_candidate_ids(db, cls, level, cfg, weights):
    """Per slot, the best ah_candidates_per_slot not-BoP usable items in the level window (by computed score)."""
    lo = max(1, level - cfg["ah_req_level_window"])
    per_slot = {}
    for item in db.candidates():
        if item["bop"] or item["quality"] < 2 or not (lo <= item["req"] <= level):
            continue
        if not usable(item, cls, level, cfg):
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


def suggest(slug, info, inv_row, db, cfg, ah_prices, rewards, raw_dir):
    ccfg = cfg["characters"].get(slug)
    cls = (info or {}).get("class") or (ccfg or {}).get("class")
    level = (info or {}).get("level")
    out = {"slug": slug, "class": cls, "level": level, "spec": (ccfg or {}).get("spec"),
           "equipped_source": None, "equipped_as_of": None, "upgrades": [], "notes": []}
    if ccfg is None:
        out["notes"].append("No stat weights for this character in config/gear.json.")
        return out
    weights = ccfg["weights"]
    src, as_of, slots = equipped_for(slug, info, inv_row, db, raw_dir)
    out["equipped_source"], out["equipped_as_of"] = src, as_of
    if not slots:
        out["notes"].append("Equipped gear unknown (under 10 for the Blizzard API and no Mastercraft or "
                            "EllesmereUIBags_Alts gear scan on the box).")
    if level is None:
        out["notes"].append("Level unknown.")
        return out
    nostats = [v["name"] or str(v["item_id"]) for v in slots.values() if not v["stats"] and v["item_id"] not in (None,)]
    base = slot_baseline(slots, weights)
    cands = []
    for iid, place in owned_items(inv_row).items():
        item = db.get(iid)
        if usable(item, cls, level, cfg) and item["stats"]:
            cands.append((item, {"kind": "owned", "where": place}))
    if ah_prices is not None:
        for iid, p in ah_prices.items():
            item = db.get(iid)
            cap = cfg["ah_max_copper_per_level"] * level
            if item and usable(item, cls, level, cfg) and not item["bop"] and p.get("min_unit") and p["min_unit"] <= cap:
                cands.append((item, {"kind": "ah", "where": "us-111 AH", "price": p["min_unit"],
                                     "listed": p.get("quantity")}))
    for r in rewards:
        item = db.get(r["item_id"])
        if usable(item, cls, level, cfg) and item["stats"]:
            cands.append((item, {"kind": "reward", "where": r.get("source", "quest/dungeon reward")}))
    worn_sets = {}
    for v in slots.values():
        rec = db.get(v["item_id"]) if v.get("item_id") else None
        if rec and rec.get("set"):
            worn_sets[rec["set"]] = worn_sets.get(rec["set"], 0) + 1
    best = {}
    for item, how in cands:
        g, slot = gain_for(item, base, weights, slots)
        if g is None or g < cfg["min_gain"]:
            continue
        how = dict(how)
        cur_rec = db.get(slots[slot]["item_id"]) if slot in slots else None
        sid = (cur_rec or {}).get("set") or 0
        info_set = db.sets.get(sid) if sid else None
        if info_set and sid != item.get("set"):
            n = worn_sets.get(sid, 0)
            lost = [t for t in info_set["thresholds"] if n - 1 < t <= n]
            if lost:  # swapping this piece drops a set bonus the stat score cannot see
                how["breaks_set"] = {"name": info_set["name"], "worn": n, "lost_bonus_at": lost[0]}
        key = SLOT_NAMES[slot] if item["inv"] != 17 else "Main Hand"
        rank = (g, how["kind"] == "owned", -(how.get("price") or 0))
        if key not in best or rank > best[key][0]:
            cur = slots.get(slot) or {}
            best[key] = (rank, {"slot": key, "item_id": item["id"], "name": item["name"], "gain": g,
                                "stats": stat_text(item["stats"]), "stats_source": item["source"],
                                "req_level": item["req"], "replaces": cur.get("name"), **how})
    # Set-breaking swaps go last: the lost bonus is a spell the score cannot weigh.
    ups = sorted((v for _, v in best.values()), key=lambda u: ("breaks_set" in u, -u["gain"], u["slot"]))
    out["upgrades"] = ups[:cfg["top_n"]]
    if nostats:
        out["notes"].append(f"No Forever stats for equipped {', '.join(sorted(nostats)[:4])}; scored as 0.")
    if cls in ("Hunter", "Paladin", "Druid", "Shaman"):
        out["notes"].append("Weapon DPS is not scored.")
    out["notes"].append("Trinkets and relics are not scored (on-use effects).")
    if inv_row is None:
        out["notes"].append("No inventory scan on the box: bags/bank/mail not checked.")
    return out


def rugged(inv_row, inv_date):
    if inv_row is None:
        return {"status": "unknown", "text": f"Rugged Leather banked: unknown / {RUGGED_GOAL} (no inventory scan on the box)"}
    t = inv_mod.item_total(inv_row, RUGGED)
    if t["status"] == "unknown":
        miss = [p for p in ("bags", "bank") if t[p] is None]
        return {**t, "text": f"Rugged Leather banked: unknown / {RUGGED_GOAL} ({' and '.join(miss)} never scanned)"}
    parts = f"bags {t['bags']}, bank {t['bank']}" + (f", mail {t['mail']}" if t["mail"] is not None else ", mail not scanned")
    dis = [d for d in inv_row.get("disagreements", []) if d.get("item_id") == RUGGED and d["place"] != "equipped"]
    warn = ""
    if dis:
        warn = "; addons disagree: " + ", ".join(f"{d['place']} Mastercraft {d['mastercraft']} vs EllesmereUI {d['ellesmere']}" for d in dis)
    return {**t, "text": f"Rugged Leather banked: {t['total']} / {RUGGED_GOAL} ({parts}; inventory {inv_date}{warn})"}


def build(report_date, db_path, raw_dir, inventory_path, ah_path, cfg=None, db=None, rewards=None):
    cfg = cfg or load_config()
    db = db or ItemDB.load()
    if not db.computed and not db.connector:
        raise GearError("no Forever item data: run python3 -m waypoint.itemdb --build-cache")
    chars = db_characters(db_path)
    inv_doc = inv_mod.load_doc(inventory_path) if inventory_path else None
    inv_rows = {r["slug"]: r for r in (inv_doc or {}).get("characters", []) if r["found_in"]}
    ah_prices, ah_as_of = load_ah(ah_path)
    rewards = load_rewards() if rewards is None else rewards
    rows = []
    for slug in cfg["characters"]:
        info = chars.get(slug)
        row = suggest(slug, info, inv_rows.get(slug), db, cfg, ah_prices, rewards, raw_dir)
        if slug == "arcanet-runestorm":
            row["rugged_leather"] = rugged(inv_rows.get(slug), inv_doc["date"] if inv_doc else None)
        rows.append(row)
    return {"format": "waypoint-gear-upgrades", "schema_version": 1, "date": report_date,
            "inventory_date": inv_doc["date"] if inv_doc else None,
            "inventory_pc_status": inv_doc["pc_status"] if inv_doc else None,
            "ah_as_of": ah_as_of, "item_data": {"build": db.build, "connector_items": len(db.connector),
                                                "computed_items": len(db.computed)},
            "weights_note": cfg["weights_note"], "characters": rows}


def lines(doc):
    out = []
    for r in doc["characters"]:
        name = r["slug"].split("-", 1)[1].capitalize()
        bits = []
        for u in r["upgrades"]:
            how = {"owned": f"in your {u['where']}", "ah": f"AH {money(u.get('price'))}", "reward": u["where"]}[u["kind"]]
            if u.get("breaks_set"):
                b = u["breaks_set"]
                how += f", loses {b['name']} {b['lost_bonus_at']}-pc bonus"
            bits.append(f"{u['slot']}: {u['name']} (+{u['gain']:g}, {how})")
        text = "; ".join(bits) if bits else ("no upgrades found" if r["equipped_source"] else "gear unknown")
        line = f"{name}: {text}"
        if r.get("rugged_leather"):
            line += f" · {r['rugged_leather']['text']}"
        out.append(line)
    return out


def fetch_ah(report_date, db_path, cfg, db, path):
    """Price the candidate ids on us-111 into their own cache file (the main price pull is untouched)."""
    from . import ah_prices
    chars = db_characters(db_path)
    ids = set()
    for slug, c in cfg["characters"].items():
        info = chars.get(slug) or {}
        if info.get("level"):
            ids |= ah_candidate_ids(db, info.get("class") or c["class"], info["level"], cfg, c["weights"])
    doc = ah_prices.fetch(sorted(ids)) if ids else None
    if doc is None:
        return None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1, sort_keys=True)
    os.replace(path + ".tmp", path)
    return len(ids)


def main(argv=None):
    from .daily_snapshot import _emit, _iso_date, _today_ct, check_input_path
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.gear_upgrades", description=__doc__.split("\n\n")[0])
    ap.add_argument("--date", type=_iso_date, default=_today_ct())
    ap.add_argument("--inventory", default=None, help="inventory JSON (default: newest snapshots/inventory/<date>.json on or before --date)")
    ap.add_argument("--db", default=os.environ.get("WAYPOINT_DB", DEFAULT_DB))
    ap.add_argument("--raw", default=DEFAULT_RAW)
    ap.add_argument("--ah", default=DEFAULT_AH, help="us-111 gear prices cache (default cache/ah/us-111-gear.json)")
    ap.add_argument("--fetch-ah", action="store_true", help="refresh --ah from forever-ah.com first (~1 req/s)")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--stdout", action="store_true")
    ap.add_argument("--lines", action="store_true", help="print the daily-report lines")
    args = ap.parse_args(argv)
    try:
        for flag, v in (("--inventory", args.inventory), ("--db", args.db), ("--raw", args.raw), ("--ah", args.ah), ("--out", args.out)):
            if v:
                check_input_path(v, flag)
        inv_path = args.inventory or inv_mod.latest(inv_mod.DEFAULT_OUT, args.date)
        cfg, db = load_config(), ItemDB.load()
        if args.fetch_ah:
            n = fetch_ah(args.date, args.db, cfg, db, args.ah)
            print(f"gear_upgrades: priced {n} candidate ids on us-111 -> {args.ah}", file=sys.stderr)
        doc = build(args.date, args.db, args.raw, inv_path, args.ah, cfg, db)
    except (GearError, inv_mod.InventoryError, OSError, ValueError, KeyError, sqlite3.Error) as exc:
        print(f"gear_upgrades: FAILED: {exc}", file=sys.stderr)
        return 2
    if args.stdout:
        _emit(doc)
    else:
        os.makedirs(args.out, exist_ok=True)
        path = os.path.join(args.out, f"{args.date}.json")
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1, sort_keys=True)
        os.replace(path + ".tmp", path)
        print(f"gear_upgrades: {path}", file=sys.stderr)
    if args.lines:
        print("\n".join(lines(doc)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
