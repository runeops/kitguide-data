"""T-002 item 1: per-character state from SavedVariables (read-only).

Input is a WoW ``WTF/Account/<ACCOUNT>`` folder (or a box copy of one). Only
two files are opened, by exact name: ``SavedVariables/Mastercraft.lua``
(MastercraftDB) and ``SavedVariables/Polestar.lua`` (PolestarDB). Nothing
else in the folder is listed or read, so Config.wtf, config-cache.wtf and
other account files are never touched.

Formats come from the addon sources on the box
(research/shaman-addons/{mastercraft,polestar}):
  MastercraftDB.chars[GUID] = {name, surname, class, race, faction, level, xp, xpMax,
      rested, money, zone, guild, professions={{name,skill,max}}, played, updated,
      rep={t, f={{id, s, v, lo, hi, n, h, p}}}}            (Data.lua, Reputation.lua)
  MastercraftDB.gear[GUID] = {slots={[slot]=itemLink}, t}   (Inventory.lua ScanGear)
  PolestarDB.alts.chars["Name Surname[-Realm]"] = {name, class, race, faction, level, xp,
      xpMax, rested, zone, bind, money, profs={[skillLine]=rank}, seen}  (Alts/Snapshot.lua)

Merge: level/xp/rested/gold/zone come from whichever addon saved the character
most recently (Mastercraft ``updated`` vs Polestar ``seen``; a tie goes to
Mastercraft). Professions with max skill, gear, played time and reputation are
Mastercraft-only; Polestar professions (rank only) fill in when Mastercraft has
none. Any field no source has is null with a reason in ``missing``.
v5: supply_factions from Mastercraft's rep (or api_supply_faction, box); favor from EllesmereUIBags_Alts.lua.
v5: cooldowns from Mastercraft's chars[GUID].cooldowns, names from db-level cdKnown (waypoint.cooldowns.parse).
v6: durability_min (chars[GUID].durability, the lowest equipped slot cur/max, Data.lua ReadDurability) and bags
(bagsFree / bagsTotal, ReadBags); per-character Polestar fields come from waypoint.polestar_char.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

try:  # Linux box: system tz database. Windows has none without the tzdata package.
    from zoneinfo import ZoneInfo
    CT = ZoneInfo("America/Chicago")
except Exception:  # noqa: BLE001 - ZoneInfoNotFoundError or a missing module
    CT = None

# The characters to report come from config/tracked_characters.json (WAYPOINT.md
# roster; tracked_items.load_characters), not from a list in this file.

SUPPLY_FACTIONS = {2586: "Azeroth Commerce Authority", 2587: "Durotar Supply and Logistics"}  # Alliance, Horde
FAVOR_CURRENCY = 3402  # Merchant's Favor
FAVOR_TIME_NOTE = "EllesmereUI lastSeen: the character's last login time, not a currency scan time"
STANDINGS = {1: "Hated", 2: "Hostile", 3: "Unfriendly", 4: "Neutral",
             5: "Friendly", 6: "Honored", 7: "Revered", 8: "Exalted"}

# Polestar Core/Compat.lua SKILL_LINES (riding is excluded there too).
SKILL_LINES = {171: "Alchemy", 164: "Blacksmithing", 333: "Enchanting", 202: "Engineering",
               182: "Herbalism", 165: "Leatherworking", 186: "Mining", 393: "Skinning",
               197: "Tailoring", 185: "Cooking", 356: "Fishing", 129: "First Aid"}

SLOTS = {1: "Head", 2: "Neck", 3: "Shoulder", 4: "Shirt", 5: "Chest", 6: "Waist", 7: "Legs",
         8: "Feet", 9: "Wrist", 10: "Hands", 11: "Finger 1", 12: "Finger 2", 13: "Trinket 1",
         14: "Trinket 2", 15: "Back", 16: "Main Hand", 17: "Off Hand", 18: "Ranged", 19: "Tabard"}

# Accepts both colour prefixes: legacy `|cffRRGGBB` and the newer quality form
# `|cnIQ1:` (Waypoint saw cnIQ0/1/2 on the owner's PC, 23 Nov 2026).
ITEM_LINK = re.compile(r"(?:\|c(?:ff[0-9a-fA-F]{6}|nIQ\d+:))?\|Hitem:(\d+)[^|]*\|h\[([^\]]*)\]\|h")

ALWAYS_MISSING = {
    "ilvl": "SavedVariables keep gear links without item level; average item level comes from "
            "the Blizzard API pull (level 10+).",
    "lockouts": "No installed addon saves raid lockouts (Polestar reads GetSavedInstanceInfo live "
                "only). Forever raids open 9 Dec 2026.",
}

NULLABLE = ("display_name", "class", "race", "faction", "level", "xp", "xp_max", "rested_xp", "gold_copper",
            "ilvl", "gear", "professions", "lockouts", "favor", "writs", "zone",
            "guild", "last_seen_ct", "played_seconds", "tracked_items", "cooldowns", "durability_min", "bags")
NO_EUI = "No SavedVariables/EllesmereUIBags_Alts.lua read (only EllesmereUIBags_Alts saves Merchant's Favor)."


class DataError(ValueError):
    """SavedVariables parsed but hold a shape this module does not understand."""


def _nth_sunday_utc(year, month, nth, utc_hour):
    first = datetime(year, month, 1, tzinfo=timezone.utc)
    day = 1 + (6 - first.weekday()) % 7 + 7 * (nth - 1)
    return datetime(year, month, day, utc_hour, tzinfo=timezone.utc)


def ct_datetime(epoch) -> datetime:
    """Epoch -> America/Chicago time, stdlib-only (US rules since 2007).

    Used where the tz database is missing (Windows Python without tzdata);
    tests check it against zoneinfo. DST starts 2nd Sunday of March 02:00 CST
    (08:00 UTC) and ends 1st Sunday of November 02:00 CDT (07:00 UTC).
    """
    if CT is not None:
        return datetime.fromtimestamp(epoch, CT)
    utc = datetime.fromtimestamp(epoch, timezone.utc)
    dst = _nth_sunday_utc(utc.year, 3, 2, 8) <= utc < _nth_sunday_utc(utc.year, 11, 1, 7)
    return utc.astimezone(timezone(timedelta(hours=-5 if dst else -6)))


def ct_time(epoch) -> str | None:
    if not isinstance(epoch, (int, float)) or isinstance(epoch, bool) or epoch <= 0:
        return None
    return ct_datetime(epoch).strftime("%Y-%m-%d %H:%M CT")


def _as_map(value, where):
    """Lua tables come back as list (1..n) or dict; give {key: value} either way."""
    if value is None:
        return {}
    if isinstance(value, list):
        return {i: v for i, v in enumerate(value, 1)}
    if isinstance(value, dict):
        return value
    raise DataError(f"{where}: expected a table, got {type(value).__name__}")


def _int(value, where, minimum=None):
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, int) or isinstance(value, bool):
        raise DataError(f"{where}: expected an integer, got {type(value).__name__}")
    if minimum is not None and value < minimum:
        raise DataError(f"{where}: {value} is below {minimum}")
    return value


def _str(value, where):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise DataError(f"{where}: expected a string, got {type(value).__name__}")
    return value


def _full_name(name, surname):
    """Mastercraft saves name + surname (older saves: the full name in `name`)."""
    name = name.strip() if isinstance(name, str) else ""
    surname = surname.strip() if isinstance(surname, str) else ""
    if surname and not name.endswith(" " + surname):
        return f"{name} {surname}"
    return name


def mastercraft_chars(doc: dict, collisions: list | None = None) -> dict:
    db = doc.get("MastercraftDB")
    if db is None:
        return {}
    db = _as_map(db, "MastercraftDB")
    gear = _as_map(db.get("gear"), "MastercraftDB.gear")
    inv = _as_map(db.get("inv"), "MastercraftDB.inv")
    known = db.get("cdKnown")  # checked by cooldowns.parse: a bad one costs the cooldowns field only
    out = {}
    # Error text names the entry by its position, never its key: keys are character GUIDs.
    for n, (guid, c) in enumerate(_as_map(db.get("chars"), "MastercraftDB.chars").items(), 1):
        if not isinstance(c, dict):
            raise DataError(f"MastercraftDB.chars entry #{n}: expected a table")
        full = _full_name(c.get("name"), c.get("surname"))
        if not full:
            continue
        rec = {"c": c, "gear": gear.get(guid), "inv": inv.get(guid), "guid": guid, "full": full, "known": known}
        if full in out:
            # Two entries with one name (a deleted and recreated character): keep the newest
            # scan, report it, never merge the two.
            if collisions is not None:
                collisions.append(full)
            if _mc_seen(rec) <= _mc_seen(out[full]):
                continue
        out[full] = rec
    return out


def _mc_seen(rec) -> int:
    stamps = []
    for src, keys in ((rec.get("inv"), ("bagsScanned", "bankScanned", "mailScanned")), (rec.get("gear"), ("t",))):
        if isinstance(src, dict):
            stamps += [src.get(k) for k in keys if isinstance(src.get(k), (int, float))]
    return int(max(stamps)) if stamps else 0


def polestar_chars(doc: dict, collisions: list | None = None) -> dict:
    db = doc.get("PolestarDB")
    if db is None:
        return {}
    alts = _as_map(_as_map(db, "PolestarDB").get("alts"), "PolestarDB.alts")
    groups = {}
    for key, e in _as_map(alts.get("chars"), "PolestarDB.alts.chars").items():
        if not isinstance(e, dict):
            raise DataError(f"PolestarDB.alts.chars[{key!r}]: expected a table")
        # Keyed by the saved full name (`name`, "First Surname") when Polestar saved one:
        # older entries are keyed "Name-Realm" but carry the name. Otherwise the raw key,
        # for exact lookup only: never split into a name, never a display_name (that and
        # target matching read the `name` field only).
        name = e.get("name")
        full = name.strip() if isinstance(name, str) and " " in name.strip() else str(key)
        groups.setdefault(full, []).append((str(key), e))
    out = {}
    for full, entries in groups.items():
        # Two entries for one name (e.g. a "Name-Realm" leftover next to "Name"): keep the
        # newest `seen` (ties: the lowest key), report it, never merge.
        entries.sort(key=lambda ke: ke[0])
        keep = max(entries, key=lambda ke: _seen(ke[1]))  # max() keeps the first (lowest key) on ties
        out[full] = keep[1]
        if len(entries) > 1 and collisions is not None:
            collisions.append((full, keep[0], [k for k, _ in entries if k != keep[0]]))
    return out


def _seen(e):
    t = e.get("seen")
    return t if isinstance(t, (int, float)) and not isinstance(t, bool) else -1


def _mc_professions(c, where):
    if c.get("professions") is None:
        return None
    profs = []
    for i, p in _as_map(c["professions"], where).items():
        p = _as_map(p, f"{where}[{i}]")
        name = _str(p.get("name"), f"{where}[{i}].name")
        if not name:
            raise DataError(f"{where}[{i}]: profession without a name")
        profs.append({"name": name, "skill": _int(p.get("skill"), f"{where}[{i}].skill", 0) or 0,
                      "max": _int(p.get("max"), f"{where}[{i}].max", 0)})
    return sorted(profs, key=lambda p: p["name"])


def _ps_professions(e, where):
    if e.get("profs") is None:
        return None
    profs = []
    for line, rank in _as_map(e["profs"], where).items():
        line = _int(line, f"{where} key")
        profs.append({"name": SKILL_LINES.get(line, f"Unknown skill line {line}"),
                      "skill": _int(rank, f"{where}[{line}]", 0), "max": None})
    return sorted(profs, key=lambda p: p["name"])


def _gear(g, where):
    if not isinstance(g, dict) or g.get("slots") is None:
        return None
    items = []
    for slot, link in _as_map(g["slots"], f"{where}.slots").items():
        if link is None or link == "":
            continue  # empty slot
        slot = _int(slot, f"{where}.slots key", 1)
        if slot not in SLOTS:
            raise DataError(f"{where}.slots: unknown slot {slot}")
        m = ITEM_LINK.search(link) if isinstance(link, str) else None
        if not m:
            raise DataError(f"{where}.slots[{slot}]: not an item link")
        items.append({"slot": SLOTS[slot], "slot_id": slot, "item_id": int(m.group(1)),
                      "name": m.group(2) or None})
    return sorted(items, key=lambda i: i["slot_id"])


def _supply(c, where, sources):
    """-> {faction id: (entry or None, missing reason)} from Mastercraft's rep scan (header rows skipped)."""
    rep = c.get("rep") if c is not None else None
    if not isinstance(rep, dict):
        why = ("No reputation scan saved by Mastercraft for this character." if c is not None else
               "Not in Mastercraft SavedVariables (no reputation scan)." if sources else
               "Character not in Mastercraft or Polestar SavedVariables.")
        return {i: (None, why) for i in SUPPLY_FACTIONS}
    t = ct_time(_int(rep.get("t"), f"{where}.t", 0))
    out = {i: (None, f"Reputation scan saved, but {n} ({i}) is not in it (not discovered yet).")
           for i, n in SUPPLY_FACTIONS.items()}
    for i, f in _as_map(rep.get("f"), f"{where}.f").items():
        if not isinstance(f, dict) or type(f.get("id")) is not int or f["id"] not in SUPPLY_FACTIONS or f.get("h") or out[f["id"]][0]:
            continue
        fid, w = int(f["id"]), f"{where}.f[{i}]"
        s = _int(f.get("s"), f"{w}.s", 1)
        if s not in STANDINGS:
            raise DataError(f"{w}.s: standing {s} out of range")
        v, lo, hi = (_int(f.get(k), f"{w}.{k}") for k in ("v", "lo", "hi"))
        if None in (v, lo, hi):
            out[fid] = (None, f"Mastercraft saved {SUPPLY_FACTIONS[fid]} ({fid}) without v/lo/hi.")
            continue
        out[fid] = ({"faction_id": fid, "name": _str(f.get("n"), f"{w}.n") or SUPPLY_FACTIONS[fid],
                     "level_name": STANDINGS[s], "value": v, "lo": lo, "hi": hi, "source": "Mastercraft",
                     "scanned_at": t, "time_basis": "scan" if t else "unknown"}, None)
    return out


def api_supply_faction(doc, fid, mtime):
    """A Blizzard API reputations.json -> the supply_factions entry for fid, or None (no usable row).
    standing.raw is absolute, value/max are within the level: lo = raw - value, hi = lo + max. level_name is
    standing.name; the API tier is NOT Mastercraft's s (Friendly = tier 4, s 5) and is never read."""
    reps = doc.get("reputations") if isinstance(doc, dict) else None
    for r in reps if isinstance(reps, list) else ():
        f, st = (r.get("faction"), r.get("standing")) if isinstance(r, dict) else (None, None)
        if not isinstance(f, dict) or f.get("id") != fid or type(f["id"]) is not int or not isinstance(st, dict):
            continue
        raw, value, top, name = (st.get(k) for k in ("raw", "value", "max", "name"))
        if not all(type(x) is int for x in (raw, value, top)) or name not in STANDINGS.values():
            return None
        return {"faction_id": fid, "name": SUPPLY_FACTIONS[fid], "level_name": name, "value": raw, "lo": raw - value,
                "hi": raw - value + top, "source": "Blizzard API", "scanned_at": ct_time(mtime), "time_basis": "file_mtime"}
    return None


def _favor(eui, full, mc):
    """Merchant's Favor from EllesmereUIBags_Alts -> (value, missing reason). eui: inventory.ellesmere_chars()
    of the tracked names, or the reason the file was not read. The balance is read as saved; unknown is None."""
    if isinstance(eui, str):
        return None, eui
    from .inventory import same_character
    e = eui.get(full)
    if e is None:
        return None, "Not in EllesmereUIBags_Alts.lua (no entry with this saved full name, or its entry is unreadable)."
    if not same_character(mc, e):
        return None, ("EllesmereUIBags_Alts and Mastercraft saved different characters with this name "
                      "(deleted and recreated?): not used.")
    cur = e.get("currency")
    bal = _as_map(cur, "currency").get(FAVOR_CURRENCY) if isinstance(cur, (dict, list)) else None
    if bal is None:  # no currency table, or no [3402] in it (Lead 23:24 CT: this exact text)
        return None, "not saved by EllesmereUI yet (log in on that character)"
    if type(bal) is not int or bal < 0:
        return None, "EllesmereUIBags_Alts saved Merchant's Favor (3402) as something other than a whole number >= 0."
    return {"currency_id": FAVOR_CURRENCY, "balance": bal, "source": "EllesmereUIBags_Alts",
            "scanned_at": ct_time(e.get("seen")), "time_basis": "last_login", "time_note": FAVOR_TIME_NOTE}, None


def _durability(c, when):
    """The saved lowest equipped-slot durability, a number 0..1; Mastercraft saves none when nothing wears out."""
    f = c.get("durability")
    if f is None:
        return None, "Mastercraft saved no durability for this character (it saves none when nothing equipped wears out)."
    if type(f) not in (int, float) or not 0 <= f <= 1:  # a bool, text, NaN, inf or out of range
        return None, "Mastercraft saved durability as something other than a number from 0 to 1."
    return {"fraction": f, "source": "Mastercraft", **when}, None


def _bags(c, when):
    free, total = c.get("bagsFree"), c.get("bagsTotal")
    if free is None or total is None:  # never half a block
        return None, "Mastercraft saved no bag slot counts (bagsFree and bagsTotal) for this character."
    if type(free) is not int or type(total) is not int or not 0 <= free <= total or total < 1:
        return None, "Mastercraft saved bag slot counts that are not whole numbers with 0 <= free <= total, total >= 1."
    return {"free": free, "total": total, "source": "Mastercraft", **when}, None


def _eui_favor(c, full):  # fix1: Favor's own read of an entry, lastSeen and currency only (bags never parsed)
    s = c.get("lastSeen")  # unusable or absent -> 0 -> scanned_at null
    return {"seen": s if type(s) is int and 0 < s < 2 ** 32 else 0, "currency": c.get("currency")}


_INV_AREAS = (("bags", "bagsScanned"), ("bank", "bankScanned"), ("mail", "mailScanned"))


def _writs_held(inv, where, writs):
    """Craftsman's Writ items this character holds, from Mastercraft's saved
    MastercraftDB.inv[GUID] item counts (bags / bank / mailbox, each with its
    scan time; source: Mastercraft Inventory.lua). -> (value, missing reason)."""
    if not isinstance(inv, dict) or not inv.get("bagsScanned"):
        return None, "No Mastercraft bag scan saved for this character (log in once with Mastercraft on)."
    counts, scanned, unscanned = {}, {}, []
    for area, stamp in _INV_AREAS:
        t = _int(inv.get(stamp), f"{where}.{stamp}", 0)
        scanned[area] = ct_time(t) if t else None
        if not t:
            unscanned.append(area)
            continue
        counts[area] = {}
        for item, n in _as_map(inv.get(area), f"{where}.{area}").items():
            counts[area][_int(item, f"{where}.{area} key", 1)] = _int(n, f"{where}.{area}[{item}]", 0)
    held = []
    for w in sorted(writs, key=lambda w: w["writ"]):
        row = {"writ_id": w["writ"], "name": w["name"], "tier": w["tier"]}
        for area, _ in _INV_AREAS:
            row[area] = counts[area].get(w["writ"], 0) if area in counts else None
        row["total"] = sum(row[a] or 0 for a, _ in _INV_AREAS)
        if row["total"]:
            held.append(row)
    note = None
    if unscanned:
        note = (f"Never scanned by Mastercraft: {', '.join(unscanned)} (open it once); "
                f"those counts are null, not 0.")
    return {"held": held, "bags_scanned_ct": scanned["bags"], "bank_scanned_ct": scanned["bank"],
            "mail_scanned_ct": scanned["mail"], "note": note}, None


def _saved_full_name(mc, ps):
    """The full name exactly as an addon saved it: Polestar's `name` (UnitFullName,
    "First Surname" on Forever), else Mastercraft's name + surname. Never built
    from the tracked list."""
    if ps is not None and isinstance(ps.get("name"), str) and " " in ps["name"].strip():
        return ps["name"].strip()
    if mc is not None and " " in mc["full"]:
        return mc["full"]
    return None


def build_character(name, surname, mc, ps, slug_of, writs=(), tracked=None, eui=NO_EUI):
    """tracked: (config, report_date, matched set, warnings list) for T-003 tracked items, or None.
    eui: inventory.ellesmere_chars() of the tracked names, or why EllesmereUIBags_Alts.lua was not read."""
    full = f"{name} {surname}"
    row = {"slug": slug_of(name, surname), "name": name, "surname": surname}
    row.update({k: None for k in NULLABLE})
    row["display_name"] = _saved_full_name(mc, ps)
    if tracked is not None:
        # Targets match only the full name an addon saved, or the Mastercraft GUID; never the tracked-characters config.
        from . import tracked_items as _ti
        _saved = {n for n in ((mc or {}).get("full"), (ps or {}).get("name"), row["display_name"])
                  if isinstance(n, str) and " " in n}
        _guid = (mc or {}).get("guid")

        def targets_for(item):
            hits = []
            for i, t in enumerate(item["targets"]):
                if _ti.match(t, _saved, _guid):
                    tracked[2].add((item["item_id"], i))
                    hits.append(t)
            return hits
        for item in tracked[0]["items"]:  # record matches even when this character has no inventory scan
            hits = targets_for(item)
            if len(hits) > 1:
                used = hits[0].get("character") or "a GUID target"  # never print a GUID
                tracked[3].append({"section": "characters", "code": "target_duplicate", "text": (
                    f"{item['name']} ({item['item_id']}): {len(hits)} targets match {full}; using the first "
                    f"({used}, goal {hits[0]['goal']}), ignoring "
                    + ", ".join(f"{h.get('character') or 'a GUID target'} goal {h['goal']}" for h in hits[1:]))[:300]})
    missing = dict(ALWAYS_MISSING)
    sources = []
    c = mc["c"] if mc else None
    where_c = f"MastercraftDB.chars[{full}]"
    where_p = f"PolestarDB.alts.chars[{full}]"
    if c is not None:
        sources.append("Mastercraft")
    if ps is not None:
        sources.append("Polestar")

    mc_t = c.get("updated") if c else None
    ps_t = ps.get("seen") if ps else None
    # Newest saved copy wins for fields that change every session; tie -> Mastercraft.
    if c is not None and (ps is None or (mc_t or 0) >= (ps_t or 0)):
        live, live_where = c, where_c
    else:
        live, live_where = ps, where_p
    other = ps if live is c else c

    def pick(field_c, field_p):
        key = field_c if live is c else field_p
        val = live.get(key) if live else None
        if val is None and other is not None:
            val = other.get(field_c if other is c else field_p)
        return val

    if live is not None:
        row["level"] = _int(pick("level", "level"), f"{live_where}.level", 1)
        row["xp"] = _int(pick("xp", "xp"), f"{live_where}.xp", 0)
        row["xp_max"] = _int(pick("xpMax", "xpMax"), f"{live_where}.xpMax", 0)
        rested = pick("rested", "rested")
        # Polestar leaves `rested` out when there is none; Mastercraft saves 0.
        row["rested_xp"] = _int(rested, f"{live_where}.rested", 0) if rested is not None else (0 if live is ps else None)
        row["gold_copper"] = _int(pick("money", "money"), f"{live_where}.money", 0)
        row["zone"] = _str(pick("zone", "zone"), f"{live_where}.zone")
        for key in ("class", "race", "faction"):
            val = (c or {}).get(key) if c else None
            if val is None and ps is not None:
                val = ps.get(key)
                if key == "class" and isinstance(val, str):
                    val = val.capitalize()  # Polestar saves the class file token (SHAMAN)
            row[key] = _str(val, f"{full}.{key}")
        row["last_seen_ct"] = ct_time(max(t for t in (mc_t, ps_t, 0) if isinstance(t, (int, float))))
    if c is not None:
        row["guild"] = _str(c.get("guild"), f"{where_c}.guild")
        row["played_seconds"] = _int(c.get("played"), f"{where_c}.played", 0)
        row["professions"] = _mc_professions(c, f"{where_c}.professions")
        try:
            row["gear"] = _gear(mc.get("gear"), f"MastercraftDB.gear[{full}]")
        except DataError as exc:  # a bad gear scan costs the gear field, not the snapshot
            row["gear"] = None
            missing["gear"] = f"Gear scan unreadable: {exc}"[:300]
        try:
            row["writs"], why = _writs_held(mc.get("inv"), f"MastercraftDB.inv[{full}]", writs)
        except DataError as exc:  # like gear: a bad inventory scan costs this field only
            row["writs"], why = None, f"Mastercraft inventory scan unreadable: {exc}"[:300]
        if why:
            missing["writs"] = why
        from . import cooldowns
        row["cooldowns"], why = cooldowns.parse(c.get("cooldowns"), mc.get("known"), c.get("updated"), f"{where_c}.cooldowns")
        if why:
            missing["cooldowns"] = why
        when = {"scanned_at": cooldowns._ct(c.get("updated")), "time_basis": "character_updated"}
        for key, read in (("durability_min", _durability), ("bags", _bags)):
            row[key], why = read(c, when)
            missing.update({key: why} if why else {})
        if tracked is not None:
            from . import tracked_items
            config, report_date = tracked[0], tracked[1]
            try:
                row["tracked_items"], why = tracked_items.for_character(
                    mc.get("inv"), f"MastercraftDB.inv[{full}]", config, report_date, targets_for)
            except DataError as exc:  # a bad inventory scan costs this field only
                row["tracked_items"], why = None, f"Mastercraft inventory scan unreadable: {exc}"[:300]
            if why:
                missing["tracked_items"] = why
    row["favor"], why = _favor(eui, full, mc)
    if why:
        missing["favor"] = why
    supply = _supply(c, f"{where_c}.rep", sources)
    row["supply_factions"] = {str(i): val for i, (val, _) in supply.items()}
    missing.update({f"supply_factions.{i}": why for i, (_, why) in supply.items() if why})
    if row["professions"] is None and ps is not None:
        row["professions"] = _ps_professions(ps, f"{where_p}.profs")
        if row["professions"] is not None:
            missing["professions.max"] = "Polestar saves skill rank only; max skill needs Mastercraft."

    unknown = {"durability_min": "lowest equipped-slot durability unknown", "bags": "bag slot counts unknown"}
    if not sources:
        why = "Character not in Mastercraft or Polestar SavedVariables."
        for key in NULLABLE:  # each v6 field keeps its own reason
            missing.setdefault(key, f"{why[:-1]}: {unknown[key]}." if key in unknown else why)
    else:
        mc_only = "Not in Mastercraft SavedVariables (only Mastercraft saves this)."
        defaults = {
            "gear": "No Mastercraft gear scan saved for this character." if c is not None else mc_only,
            "played_seconds": "Mastercraft has no /played answer saved yet." if c is not None else mc_only,
            "guild": "Mastercraft saved no guild (not in one, or not read yet)." if c is not None else mc_only,
            "writs": mc_only,
            **{k: f"Not in Mastercraft SavedVariables (only Mastercraft saves it): {v}." for k, v in unknown.items()},
            "cooldowns": "Not in Mastercraft SavedVariables (only Mastercraft saves profession cooldowns).",
            "tracked_items": mc_only if tracked is not None else "No tracked-items config given.",
            "professions": "No profession list saved by Mastercraft or Polestar.",
            "last_seen_ct": "No save time recorded.",
            "display_name": "No saved full name (Polestar name or Mastercraft surname) for this character.",
        }
        for key in NULLABLE:
            if row[key] is None and key not in missing:
                missing[key] = defaults.get(key, f"Not saved by {' or '.join(sources)}.")
    row["sources"] = sources
    row["missing"] = dict(sorted(missing.items()))
    return row


def build_characters(docs: dict, slug_of, writs=None, characters=None) -> list[dict]:
    """Rows only (no tracked items); see build_characters_full."""
    return build_characters_full(docs, slug_of, writs, characters=characters)[0]


def build_characters_full(docs: dict, slug_of, writs=None, tracked_config=None, report_date=None,
                          characters=None) -> tuple[list[dict], list[dict]]:
    """docs: {"Mastercraft": parsed doc or None, "Polestar": parsed doc or None}.
    writs: the Craftsman's Writ list (default: ah_writs.load_writs()).
    tracked_config + report_date: T-003 tracked items.
    characters: (name, surname) pairs (default: config/tracked_characters.json). -> (rows, warnings)."""
    from . import tracked_items
    if characters is None:
        characters = tracked_items.load_characters()
    if writs is None:
        from .ah_writs import load_writs
        writs = load_writs()[0]
    mc = mastercraft_chars(docs.get("Mastercraft") or {})
    eui = docs.get("EllesmereUIBags_Alts", NO_EUI)
    if isinstance(eui, dict):
        from .inventory import InventoryError, ellesmere_chars
        try:  # _eui_favor never raises, so no entry is skipped with a warning; a duplicate name keeps the newest
            eui = ellesmere_chars(eui, {f"{n} {sn}" for n, sn in characters}, [], _eui_favor)
        except (InventoryError, DataError):
            eui = "EllesmereUIBags_Alts.lua holds a shape this build does not read."
    collisions = []
    ps = polestar_chars(docs.get("Polestar") or {}, collisions)
    matched = set()
    dup_warnings = []
    tracked = (tracked_config, report_date, matched, dup_warnings) if tracked_config is not None else None
    rows = []
    for name, surname in characters:
        full = f"{name} {surname}"
        rows.append(build_character(name, surname, mc.get(full), ps.get(full), slug_of, writs, tracked, eui))
    warnings = [{"section": "characters", "code": "tracked_character_not_found",
                 "text": f"{n} {sn} is in the tracked-characters config but neither Mastercraft nor Polestar "
                         "saved it (not logged in with the addons yet, or the name differs)."[:300]}
                for n, sn in characters if f"{n} {sn}" not in mc and f"{n} {sn}" not in ps]
    warnings += [{"section": "characters", "code": "polestar_name_collision", "text": (
        f"Polestar saved {len(drop) + 1} entries named {full}: using the newest, ignoring "
        f"{len(drop)} older (keys not printed: they can be GUIDs).")[:300]} for full, keep, drop in collisions]
    if tracked is not None:
        warnings += dup_warnings + tracked_items.target_warnings(tracked_config, matched, mc, ps)
    return rows, warnings


def check_missing_reasons(rows) -> list[str]:
    """Every null tracked field must say why."""
    errors = []
    for r in rows:
        for key in NULLABLE:
            if r.get(key) is None and key not in r["missing"]:
                errors.append(f"{r['slug']}.{key} is null without a reason")
            if r.get(key) is not None and key in r["missing"]:
                errors.append(f"{r['slug']}.{key} has data and a missing reason")
        for fid, val in r["supply_factions"].items():
            if (val is None) != (f"supply_factions.{fid}" in r["missing"]):
                errors.append(f"{r['slug']}.supply_factions.{fid}: a null needs a reason, data must have none")
    return errors
