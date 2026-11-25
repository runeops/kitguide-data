"""Forever item data for gear scoring (box only; not in the PC zip).

    python3 -m waypoint.itemdb --build-cache          # download client tables once per build, build the index
    python3 -m waypoint.itemdb --missing IDS           # ids with no warcraft-forever record (for the connector step)
    python3 -m waypoint.itemdb --merge-connector FILE  # add get_records output to data/gear/items-forever.json

Two Forever sources, in this order (WAYPOINT.md: Forever game data first; Classic never):

1. ``data/gear/items-forever.json`` - records from the warcraft-forever connector
   (get_records, resource "items"): exact stat values, required level, slot,
   armor class. Filled by the agent with ``--missing`` + get_records +
   ``--merge-connector``; committed (public game data, no character data).
2. The Forever client tables the connector itself is built from (its records
   name ``https://wago.tools/db2/<Table>/csv?build=<build>&useHotfixes=1``):
   ItemSparse, Item and RandPropPoints for the build pinned in config/gear.json.
   Downloaded once per build into cache/gear/ (gitignored). Stat values are
   computed as round(StatPercentEditor / 10000 x RandPropPoints[ilvl][quality][slot group]),
   which matched the connector exactly on 46 of 50 random equippable items
   (25 Nov 2026); the 4 misses were spell-effect stats the client rows do not
   carry (school damage "Equip:" spells) and one off-by-one on a bow. Records
   from this source are labeled ``computed`` and used for candidate discovery
   and for items the connector export lacks.

Item record (both sources): {id, name, quality, ilvl, req, inv (InventoryType),
cls (ItemClass), sub (subclass), allow (AllowableClass mask, -1/0 = all), bop
(binds on pickup), set (ItemSet id, 0 = none), stats [[statId, value]], source}.
Item sets (ItemSet + ItemSetSpell): {set id: {name, items, thresholds}}; the
thresholds are the piece counts that give a bonus (the bonus itself is a spell
and is not scored).
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(ROOT, "config", "gear.json")
CONNECTOR_FILE = os.path.join(ROOT, "data", "gear", "items-forever.json")
CACHE_DIR = os.path.join(ROOT, "cache", "gear")
WAGO = "https://wago.tools/db2/{table}/csv?build={build}&useHotfixes=1"
USER_AGENT = "Waypoint/1 (personal WoW Forever tracker; one download per client build)"
TABLES = ("ItemSparse", "Item", "RandPropPoints", "ItemSet", "ItemSetSpell")

# warcraft-forever get_references statLabels (non-inferred ids only; 25 Nov 2026).
STAT_NAMES = {3: "Agility", 4: "Strength", 5: "Intellect", 6: "Spirit", 7: "Stamina", 12: "Defense",
              13: "Dodge", 14: "Parry", 15: "Block", 31: "Hit", 32: "Critical Strike", 36: "Haste",
              37: "Expertise", 38: "Attack Power", 39: "Ranged Attack Power", 41: "Spell Healing",
              42: "Spell Damage", 43: "Mana per 5", 45: "Spell Power", 47: "Spell Penetration",
              48: "Block Value", 50: "Bonus Armor", 51: "Fire Resistance", 52: "Frost Resistance",
              54: "Shadow Resistance", 55: "Nature Resistance", 56: "Arcane Resistance"}
# InventoryType -> RandPropPoints slot group (0..4). Weapons: one-hand 3, ranged/relic 4 (fitted to the connector).
SLOT_GROUP = {1: 0, 5: 0, 20: 0, 7: 0, 17: 0, 3: 1, 6: 1, 8: 1, 10: 1, 12: 1,
              2: 2, 9: 2, 16: 2, 11: 2, 14: 2, 23: 2, 13: 3, 21: 3, 22: 3, 15: 4, 25: 4, 26: 4, 28: 4}
QUALITY_COLUMN = {2: "Good", 3: "Superior", 4: "Epic"}
EQUIPPABLE = set(SLOT_GROUP) | {4, 19}  # + shirt, tabard (no stats)


class ItemDataError(ValueError):
    pass


def load_config(path=CONFIG):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _index_path(build):
    return os.path.join(CACHE_DIR, f"itemdb-{build}.json")


def download(build, cache_dir=CACHE_DIR, opener=urllib.request.urlopen):
    """Fetch the three tables for one build (skips ones already cached)."""
    out = os.path.join(cache_dir, f"wago-{build}")
    os.makedirs(out, exist_ok=True)
    for table in TABLES:
        path = os.path.join(out, f"{table}.csv")
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            continue
        req = urllib.request.Request(WAGO.format(table=table, build=build), headers={"User-Agent": USER_AGENT})
        with opener(req, timeout=120) as resp:
            data = resp.read()
        if not data.startswith(b"ID,"):
            raise ItemDataError(f"{table}: unexpected download (not a CSV)")
        with open(path + ".tmp", "wb") as fh:
            fh.write(data)
        os.replace(path + ".tmp", path)
        time.sleep(1)
    return out


def compute_index(table_dir):
    """Client tables -> {id: record} for equippable items with quality >= 1."""
    with open(os.path.join(table_dir, "RandPropPoints.csv"), encoding="utf-8") as fh:
        rpp = {int(r["ID"]): r for r in csv.DictReader(fh)}
    with open(os.path.join(table_dir, "Item.csv"), encoding="utf-8") as fh:
        items = {int(r["ID"]): r for r in csv.DictReader(fh)}
    out = {}
    with open(os.path.join(table_dir, "ItemSparse.csv"), encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            inv = int(r["InventoryType"])
            if inv not in EQUIPPABLE:
                continue
            iid, q, ilvl = int(r["ID"]), int(r["OverallQualityID"]), int(r["ItemLevel"])
            base = items.get(iid)
            if base is None:
                continue
            stats = []
            col = QUALITY_COLUMN.get(q)
            group = SLOT_GROUP.get(inv)
            pts_row = rpp.get(ilvl)
            for k in range(10):
                sid = int(r[f"StatModifier_bonusStat_{k}"])
                pct = int(r[f"StatPercentEditor_{k}"])
                if sid in STAT_NAMES and pct and col and group is not None and pts_row:
                    val = round(pct * int(pts_row[f"{col}_{group}"]) / 10000)
                    if val:
                        stats.append([sid, val])
            out[iid] = {"id": iid, "name": r["Display_lang"], "quality": q, "ilvl": ilvl,
                        "req": int(r["RequiredLevel"]), "inv": inv, "cls": int(base["ClassID"]),
                        "sub": int(base["SubclassID"]), "allow": int(r["AllowableClass"]),
                        "bop": int(r["Bonding"]) == 1, "set": int(r.get("ItemSet") or 0), "stats": stats,
                        "source": "computed"}
    return out


def compute_sets(table_dir):
    """ItemSet + ItemSetSpell -> {set id: {"name", "items", "thresholds"}} (bonus piece counts)."""
    sets = {}
    path = os.path.join(table_dir, "ItemSet.csv")
    if not os.path.isfile(path):
        return sets
    with open(path, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            items = sorted(int(v) for k, v in r.items() if k.startswith("ItemID_") and v not in ("", "0"))
            sets[int(r["ID"])] = {"name": r["Name_lang"], "items": items, "thresholds": []}
    spell_path = os.path.join(table_dir, "ItemSetSpell.csv")
    if os.path.isfile(spell_path):
        with open(spell_path, encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                s = sets.get(int(r["ItemSetID"]))
                if s is not None and int(r["Threshold"]) not in s["thresholds"]:
                    s["thresholds"] = sorted(s["thresholds"] + [int(r["Threshold"])])
    return sets


def build_cache(build, cache_dir=CACHE_DIR):
    table_dir = download(build, cache_dir)
    idx = compute_index(table_dir)
    path = os.path.join(cache_dir, f"itemdb-{build}.json")
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump({"build": build, "items": idx, "sets": compute_sets(table_dir)}, fh, separators=(",", ":"))
    os.replace(path + ".tmp", path)
    return path, len(idx)


def _from_connector(rec):
    return {"id": rec["id"], "name": rec.get("name"), "quality": rec.get("quality"), "ilvl": rec.get("level"),
            "req": rec.get("reqLevel") or 0, "inv": rec.get("slot") or 0, "cls": rec.get("class"),
            "sub": rec.get("subclass"), "allow": rec.get("allowableClass", -1), "bop": rec.get("bonding") == 1,
            "stats": [[int(s), int(v)] for s, v in (rec.get("stats") or []) if int(s) in STAT_NAMES],
            "source": "warcraft-forever"}


class ItemDB:
    """Lookup: connector record first, then the computed client-data index."""

    def __init__(self, computed=None, connector=None, build=None, sets=None):
        self.computed = computed or {}
        self.connector = connector or {}
        self.build = build
        self.sets = sets or {}

    @classmethod
    def load(cls, config_path=CONFIG, connector_path=CONNECTOR_FILE, cache_dir=CACHE_DIR):
        cfg = load_config(config_path)
        build = cfg["client_build"]
        computed, sets = {}, {}
        idx = os.path.join(cache_dir, f"itemdb-{build}.json")
        if os.path.isfile(idx):
            with open(idx, encoding="utf-8") as fh:
                doc = json.load(fh)
            computed = {int(k): v for k, v in doc["items"].items()}
            sets = {int(k): v for k, v in doc.get("sets", {}).items()}
        connector = {}
        if os.path.isfile(connector_path):
            with open(connector_path, encoding="utf-8") as fh:
                doc = json.load(fh)
            connector = {int(k): v for k, v in doc.get("items", {}).items()}
        return cls(computed, connector, build, sets)

    def get(self, item_id):
        item_id = int(item_id)
        rec = self.connector.get(item_id)
        if rec is not None:
            out = _from_connector(rec)
            comp = self.computed.get(item_id)
            if comp is not None:  # the connector record has no AllowableClass or item set; the client row does
                out["allow"] = comp["allow"]
                out["set"] = comp.get("set", 0)
            return out
        return self.computed.get(item_id)

    def candidates(self):
        return self.computed.values()


def merge_connector(path, connector_path=CONNECTOR_FILE):
    """Add a get_records answer (JSON, possibly wrapped in other text) to the committed export."""
    with open(path, encoding="utf-8") as fh:
        raw = fh.read()
    ans = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
    if ans.get("resource") != "items" or not isinstance(ans.get("data"), list):
        raise ItemDataError("not a warcraft-forever get_records items answer")
    doc = {"format": "waypoint-forever-items", "schema_version": 1, "items": {}}
    if os.path.isfile(connector_path):
        with open(connector_path, encoding="utf-8") as fh:
            doc = json.load(fh)
    keep = ("id", "name", "quality", "class", "subclass", "slot", "level", "reqLevel", "bonding", "stats", "armor", "url")
    for rec in ans["data"]:
        doc["items"][str(rec["id"])] = {k: rec.get(k) for k in keep if k in rec}
    doc["dataset"] = ans.get("dataset")
    doc["build"] = (ans.get("source") or {}).get("build")
    doc["observed_at"] = (ans.get("source") or {}).get("observedAt")
    doc["items"] = dict(sorted(doc["items"].items(), key=lambda kv: int(kv[0])))
    os.makedirs(os.path.dirname(connector_path), exist_ok=True)
    with open(connector_path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1, sort_keys=True)
        fh.write("\n")
    return len(ans["data"])


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.itemdb")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--build-cache", action="store_true")
    g.add_argument("--missing", help="comma-separated item ids")
    g.add_argument("--merge-connector", metavar="FILE")
    args = ap.parse_args(argv)
    try:
        if args.build_cache:
            path, n = build_cache(load_config()["client_build"])
            print(f"itemdb: {path} ({n} equippable items)")
        elif args.missing:
            db = ItemDB.load()
            ids = sorted({int(x) for x in args.missing.split(",") if x.strip()})
            print(",".join(str(i) for i in ids if i not in db.connector))
        else:
            print(f"itemdb: merged {merge_connector(args.merge_connector)} connector records into {CONNECTOR_FILE}")
    except (OSError, ValueError, KeyError) as exc:
        print(f"itemdb: FAILED: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
