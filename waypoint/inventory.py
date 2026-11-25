"""Full per-character inventory and equipped gear from SavedVariables (read-only).

    PC (inside the zip):  python -B waypoint-pc.zip --inventory --input "<WOW>\\_forever_\\WTF\\Account\\<ACCOUNT>"
    Box:                  python3 -m waypoint.inventory --date YYYY-MM-DD (--pc-json FILE | --input DIR)
                                 [--out DIR] [--db PATH | --no-db] [--stdout]

Format ``waypoint-inventory`` schema_version 1 (contract/v1/inventory.schema.json).
A separate format from the daily snapshot (v3 stays unchanged, so an older PC
zip keeps working for the daily snapshot).

Only three files are opened from ``--input``, by exact name:
``SavedVariables/Mastercraft.lua`` (MastercraftDB), ``SavedVariables/Polestar.lua``
(names only, for characters Mastercraft has not saved) and
``SavedVariables/EllesmereUIBags_Alts.lua`` (EllesmereUIBagsAltsDB). Nothing
else in the folder is read, so Config.wtf and other account files are never
touched. Only the tracked characters (config/tracked_characters.json, Nathan's
roster) are output; guildmates never appear in SavedVariables and are never
stored. GUIDs are used to join the two addons and are never output.

Formats (addon sources on the box):
  MastercraftDB.inv[GUID] = {bags={[itemID]=n}, bagsScanned, bank={...}, bankScanned,
      mail={...}, mailScanned, bagLinks/bankLinks/mailLinks}   (Mastercraft Inventory.lua)
  MastercraftDB.gear[GUID] = {slots={[slot]=itemLink}, t}       (Mastercraft Inventory.lua ScanGear)
  EllesmereUIBagsAltsDB.chars[GUID] = {name ("First Last"), lastSeen, bags={[bagID]=Container},
      bank={[tab]=Container}, bankAt, equipped=Container, mail={items={{e=enc}}, scannedAt},
      mailIncoming={{e=enc}}, auctions={scannedAt, items={{e=enc}}}}
      Container.items = "slot:enc;slot:enc", enc = "itemID,count[,marker/link]"
      (research/euibags-alts/src, EllesmereUIBags_Alts 0.12.0 Core/DB.lua + Core/Keys.lua)

Merge: bags/bank/mail come from Mastercraft when it scanned that place, else
from EllesmereUIBags_Alts; auctions come from EllesmereUIBags_Alts only. When
both scanned a place, every item whose counts differ is listed in
``disagreements`` with both scan times (a difference usually means one addon
scanned later). Equipped gear: Mastercraft's gear scan, else
EllesmereUIBags_Alts' equipped container; differing slots are listed too. A
place no addon scanned is ``unscanned`` (unknown), never an empty list.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile

from . import sv_characters as svc
from .lua_sv import SavedVariablesError, parse_file
from .schema_check import SchemaError, validate_or_raise

FORMAT, VERSION, SCHEMA = "waypoint-inventory", 1, "v1/inventory.schema.json"
LIVE_ROOT = "/workspace/waypoint"
DEFAULT_OUT = os.path.join(LIVE_ROOT, "snapshots", "inventory")
DEFAULT_DB = os.path.join(LIVE_ROOT, "waypoint.db")
DB_SOURCE = "pc-inventory"
SV_FILES = (("Mastercraft", "Mastercraft.lua"), ("Polestar", "Polestar.lua"),
            ("EllesmereUIBags_Alts", "EllesmereUIBags_Alts.lua"))
PLACES = ("bags", "bank", "mail", "auctions")
MC_PLACES = (("bags", "bagsScanned"), ("bank", "bankScanned"), ("mail", "mailScanned"))
MAX_DISAGREEMENTS = 40
_ENC = re.compile(r"^(\d+),(\d+)(?:,.*)?$", re.DOTALL)
_EUI_SLOT_TO_SV = svc.SLOTS  # inventory slot ids 1..19 are the same in both addons


class InventoryError(ValueError):
    """Inputs parsed but hold a shape this module does not understand."""


# --------------------------------------------------------------------------- readers

def _counts_map(value, where):
    out = {}
    for item, n in svc._as_map(value, where).items():
        item = svc._int(item, f"{where} key", 1)
        n = svc._int(n, f"{where}[{item}]", 0)
        if n:
            out[item] = out.get(item, 0) + n
    return out


def mastercraft_places(inv, where):
    """-> {place: {"scanned": epoch|None, "counts": {id: n}|None}} for bags/bank/mail."""
    out = {}
    inv = inv if isinstance(inv, dict) else {}
    for place, stamp in MC_PLACES:
        t = svc._int(inv.get(stamp), f"{where}.{stamp}", 0) or None
        out[place] = {"scanned": t, "counts": _counts_map(inv.get(place), f"{where}.{place}") if t else None}
    return out


def decode_enc(enc, where):
    """EllesmereUIBags_Alts item string -> (item_id, count)."""
    m = _ENC.match(enc) if isinstance(enc, str) else None
    if not m:
        raise InventoryError(f"{where}: not an item string")
    return int(m.group(1)), int(m.group(2))


def _container_counts(container, where, counts, slots=None):
    if container is False or container is None:
        return
    if not isinstance(container, dict):
        raise InventoryError(f"{where}: expected a container table")
    packed = container.get("items") or ""
    if not isinstance(packed, str):
        raise InventoryError(f"{where}.items: expected a packed string")
    for part in packed.split(";"):
        if not part:
            continue
        slot, _, enc = part.partition(":")
        if not slot.isdigit() or not enc:
            raise InventoryError(f"{where}.items: bad entry")
        item, n = decode_enc(enc, f"{where}.items[{slot}]")
        if slots is not None:
            slots[int(slot)] = item
        else:
            counts[item] = counts.get(item, 0) + n


def _eui_list_counts(entries, where, counts):
    for i, e in svc._as_map(entries, where).items():
        if not isinstance(e, dict):
            raise InventoryError(f"{where}[{i}]: expected a table")
        item, n = decode_enc(e.get("e"), f"{where}[{i}].e")
        counts[item] = counts.get(item, 0) + n


def ellesmere_chars(doc):
    """-> {full name: {"places": {...}, "equipped": {...}|None, "guid": key}}."""
    db = doc.get("EllesmereUIBagsAltsDB")
    if db is None:
        return {}
    db = svc._as_map(db, "EllesmereUIBagsAltsDB")
    out = {}
    for key, c in svc._as_map(db.get("chars"), "EllesmereUIBagsAltsDB.chars").items():
        if not isinstance(c, dict):
            raise InventoryError(f"EllesmereUIBagsAltsDB.chars[{key!r}]: expected a table")
        name = c.get("name")
        if not isinstance(name, str) or " " not in name.strip():
            continue  # pre-0.10 entry or a non-Forever name: no full name to match on
        full = name.strip()
        where = f"EllesmereUIBagsAltsDB.chars[{full}]"
        seen = svc._int(c.get("lastSeen"), f"{where}.lastSeen", 0) or None
        places = {}
        bags = {}
        if c.get("bags") is not None:
            for bag, cont in svc._as_map(c["bags"], f"{where}.bags").items():
                _container_counts(cont, f"{where}.bags[{bag}]", bags)
            places["bags"] = {"scanned": seen, "counts": bags}
        else:
            places["bags"] = {"scanned": None, "counts": None}
        bank_at = svc._int(c.get("bankAt"), f"{where}.bankAt", 0) or None
        if c.get("bank") is not None and bank_at:
            bank = {}
            for tab, cont in svc._as_map(c["bank"], f"{where}.bank").items():
                _container_counts(cont, f"{where}.bank[{tab}]", bank)
            places["bank"] = {"scanned": bank_at, "counts": bank}
        else:
            places["bank"] = {"scanned": None, "counts": None}
        mail = c.get("mail") if isinstance(c.get("mail"), dict) else None
        mail_at = svc._int((mail or {}).get("scannedAt") or c.get("mailAt"), f"{where}.mail.scannedAt", 0) or None
        if mail is not None and mail_at:
            counts = {}
            _eui_list_counts(mail.get("items"), f"{where}.mail.items", counts)
            _eui_list_counts(c.get("mailIncoming"), f"{where}.mailIncoming", counts)
            places["mail"] = {"scanned": mail_at, "counts": counts}
        else:
            places["mail"] = {"scanned": None, "counts": None}
        auc = c.get("auctions") if isinstance(c.get("auctions"), dict) else None
        auc_at = svc._int((auc or {}).get("scannedAt"), f"{where}.auctions.scannedAt", 0) or None
        if auc is not None and auc_at:
            counts = {}
            _eui_list_counts(auc.get("items"), f"{where}.auctions.items", counts)
            places["auctions"] = {"scanned": auc_at, "counts": counts}
        else:
            places["auctions"] = {"scanned": None, "counts": None}
        equipped = None
        if isinstance(c.get("equipped"), dict):
            slots = {}
            _container_counts(c["equipped"], f"{where}.equipped", None, slots)
            equipped = {"scanned": seen, "slots": {s: i for s, i in slots.items() if s in _EUI_SLOT_TO_SV}}
        out[full] = {"places": places, "equipped": equipped, "guid": str(key)}
    return out


# --------------------------------------------------------------------------- merge

def _rows(counts):
    return [{"item_id": i, "count": n} for i, n in sorted(counts.items())]


def merge_character(name, surname, slug, mc, eui):
    """mc: sv_characters.mastercraft_chars() entry or None; eui: ellesmere_chars() entry or None."""
    full = f"{name} {surname}"
    missing, found = {}, []
    mc_places = None
    if mc is not None:
        found.append("Mastercraft")
        mc_places = mastercraft_places(mc.get("inv"), f"MastercraftDB.inv[{full}]")
    if eui is not None:
        found.append("EllesmereUIBags_Alts")
    eui_places = eui["places"] if eui else None
    places, disagreements = {}, []
    for place in PLACES:
        a = (mc_places or {}).get(place) if place != "auctions" else None
        b = (eui_places or {}).get(place)
        a_ok = bool(a and a["scanned"])
        b_ok = bool(b and b["scanned"])
        if a_ok:
            use, src = a, "Mastercraft"
        elif b_ok:
            use, src = b, "EllesmereUIBags_Alts"
        else:
            places[place] = {"status": "unscanned", "source": None, "scanned_ct": None, "items": None}
            continue
        places[place] = {"status": "ok", "source": src, "scanned_ct": svc.ct_time(use["scanned"]),
                         "items": _rows(use["counts"])}
        if a_ok and b_ok:
            for item in sorted(set(a["counts"]) | set(b["counts"])):
                x, y = a["counts"].get(item, 0), b["counts"].get(item, 0)
                if x != y:
                    disagreements.append({"place": place, "item_id": item, "mastercraft": x, "ellesmere": y,
                                          "mastercraft_scanned_ct": svc.ct_time(a["scanned"]),
                                          "ellesmere_scanned_ct": svc.ct_time(b["scanned"])})
    equipped = None
    mc_gear = None
    if mc is not None:
        try:
            mc_gear = svc._gear(mc.get("gear"), f"MastercraftDB.gear[{full}]")
        except svc.DataError as exc:
            missing["equipped.mastercraft"] = f"Mastercraft gear scan unreadable: {exc}"[:300]
    eui_eq = eui.get("equipped") if eui else None
    if mc_gear:
        t = (mc.get("gear") or {}).get("t")
        equipped = {"source": "Mastercraft", "scanned_ct": svc.ct_time(t) if isinstance(t, (int, float)) else None,
                    "items": [{"slot_id": g["slot_id"], "slot": g["slot"], "item_id": g["item_id"]} for g in mc_gear]}
        if eui_eq:
            mine = {g["slot_id"]: g["item_id"] for g in mc_gear}
            for slot in sorted(set(mine) | set(eui_eq["slots"])):
                if mine.get(slot) != eui_eq["slots"].get(slot):
                    disagreements.append({"place": "equipped", "item_id": mine.get(slot) or eui_eq["slots"].get(slot),
                                          "slot_id": slot, "mastercraft_item_id": mine.get(slot),
                                          "ellesmere_item_id": eui_eq["slots"].get(slot)})
    elif eui_eq:
        equipped = {"source": "EllesmereUIBags_Alts", "scanned_ct": svc.ct_time(eui_eq["scanned"]),
                    "items": [{"slot_id": s, "slot": svc.SLOTS[s], "item_id": i} for s, i in sorted(eui_eq["slots"].items())]}
    if equipped is None:
        missing["equipped"] = ("No gear scan saved by Mastercraft or EllesmereUIBags_Alts for this character."
                               if found else "Character not in Mastercraft or EllesmereUIBags_Alts SavedVariables.")
    if not found:
        missing["places"] = "Character not in Mastercraft or EllesmereUIBags_Alts SavedVariables."
    extra = len(disagreements) - MAX_DISAGREEMENTS
    return {"slug": slug, "name": name, "surname": surname, "found_in": found, "places": places,
            "equipped": equipped, "disagreements": disagreements[:MAX_DISAGREEMENTS],
            "disagreements_truncated": max(0, extra), "missing": dict(sorted(missing.items()))}


def item_total(row, item_id):
    """-> {"bags","bank","mail","auctions","total","status"} for one item; unscanned places are None.
    status: ok (bags+bank+mail all scanned), partial (bags+bank scanned, no mail), unknown."""
    out = {}
    for place in PLACES:
        p = row["places"].get(place) or {}
        out[place] = None if p.get("status") != "ok" else sum(r["count"] for r in p["items"] if r["item_id"] == item_id)
    if out["bags"] is None or out["bank"] is None:
        out["total"], out["status"] = None, "unknown"
    else:
        out["total"] = out["bags"] + out["bank"] + (out["mail"] or 0)
        out["status"] = "ok" if out["mail"] is not None else "partial"
    return out


# --------------------------------------------------------------------------- build

def read_input(input_dir):
    """-> (pc_status, pc_reason, sources, docs). Same refusal and status rules as daily_snapshot."""
    from .daily_snapshot import check_input_path
    check_input_path(input_dir)
    if not os.path.isdir(input_dir):
        return "offline", "Input folder not found (--input).", [], {}
    sv_dir = os.path.join(input_dir, "SavedVariables")
    try:
        os.listdir(sv_dir if os.path.isdir(sv_dir) else input_dir)  # readability probe only
    except OSError as exc:
        return "offline", f"Input folder unreadable (--input): {exc.strerror}.", [], {}
    sources, docs = [], {}
    for addon, fname in SV_FILES:
        path = os.path.join(sv_dir, fname)
        if not os.path.isfile(path):
            continue
        with open(path, "rb") as fh:
            raw = fh.read()
        docs[addon] = parse_file(path)
        sources.append({"addon": addon, "file": f"SavedVariables/{fname}",
                        "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
                        "modified_ct": svc.ct_time(int(os.path.getmtime(path)))})
    if "Mastercraft" not in docs and "EllesmereUIBags_Alts" not in docs:
        return "no_data", "No Mastercraft.lua or EllesmereUIBags_Alts.lua under SavedVariables/.", sources, docs
    return "ok", None, sources, docs


def build(report_date, input_dir, tracked_characters_path=None):
    from . import tracked_items
    characters = tracked_items.load_characters(tracked_characters_path)
    status, reason, sources, docs = read_input(input_dir)
    rows, warnings = [], []
    if status == "ok":
        mc = svc.mastercraft_chars(docs.get("Mastercraft") or {})
        eui = ellesmere_chars(docs.get("EllesmereUIBags_Alts") or {})
        for name, surname in characters:
            full = f"{name} {surname}"
            rows.append(merge_character(name, surname, _slug(name, surname), mc.get(full), eui.get(full)))
            if full not in mc and full not in eui:
                warnings.append({"code": "character_not_found",
                                 "text": f"{full} is tracked but neither Mastercraft nor EllesmereUIBags_Alts saved it."})
        if "EllesmereUIBags_Alts" not in docs:
            warnings.append({"code": "no_crosscheck", "text": "EllesmereUIBags_Alts.lua not found: no cross-check, "
                                                              "no auctions; Mastercraft only."})
    doc = {"format": FORMAT, "schema_version": VERSION, "date": report_date, "timezone": "America/Chicago",
           "pc_status": status, "pc_reason": reason,
           "sources": [{k: s[k] for k in ("addon", "file", "sha256", "bytes", "modified_ct")} for s in sources],
           "characters": rows, "warnings": warnings}
    validate_or_raise(doc, SCHEMA)
    return doc


def _slug(name, surname):
    from .daily_snapshot import _companion
    return _companion().slug_of(name, surname)


def load_doc(path, report_date=None):
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    if not isinstance(doc, dict) or (doc.get("format"), doc.get("schema_version")) != (FORMAT, VERSION):
        got = doc.get("schema_version") if isinstance(doc, dict) else None
        raise InventoryError(f"{os.path.basename(path)}: not {FORMAT} v{VERSION} (schema_version {got!r})")
    validate_or_raise(doc, SCHEMA)
    if report_date and doc["date"] != report_date:
        raise InventoryError(f"{os.path.basename(path)}: date {doc['date']} is not --date {report_date}")
    return doc


def dumps(doc):
    return json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def write(doc, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{doc['date']}.json")
    data = dumps(doc)
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            if fh.read() == data:
                return path, False
    fd, tmp = tempfile.mkstemp(dir=out_dir, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(data)
    os.replace(tmp, path)
    return path, True


def latest(out_dir, on_or_before):
    """Newest inventory file dated on or before the given date -> path or None (offline days)."""
    if not os.path.isdir(out_dir):
        return None
    names = sorted(n for n in os.listdir(out_dir) if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", n) and n[:10] <= on_or_before)
    return os.path.join(out_dir, names[-1]) if names else None


# --------------------------------------------------------------------------- DB import

def _taken_at(row):
    stamps = [p["scanned_ct"] for p in row["places"].values() if p.get("scanned_ct")]
    if row.get("equipped") and row["equipped"].get("scanned_ct"):
        stamps.append(row["equipped"]["scanned_ct"])
    return (max(stamps)[:16] + ":00") if stamps else None


def import_db(doc, db_path, file_sha):
    """Insert one snapshots row (source pc-inventory) per Nathan character with data. Insert-only and
    idempotent (character + taken_at + source). Never creates the DB; never writes guildmate rows."""
    if not os.path.isfile(db_path):
        raise InventoryError("database not found (it is never created here)")
    con = sqlite3.connect(db_path, timeout=10)
    written = skipped = 0
    try:
        con.execute("BEGIN IMMEDIATE")
        for row in doc["characters"]:
            if not row["found_in"]:
                continue
            taken = _taken_at(row)
            if taken is None:
                continue
            hit = con.execute("SELECT id, owner FROM characters WHERE name=? AND surname=?",
                              (row["name"], row["surname"])).fetchone()
            if hit is None or hit[1] != "Nathan":
                continue  # not in the roster, or a guildmate: never stored
            gear = json.dumps(row["equipped"]["items"]) if row.get("equipped") else None
            extra = json.dumps({"inventory": {k: row[k] for k in ("places", "disagreements", "disagreements_truncated",
                                                                   "found_in", "missing")},
                                "equipped_source": (row.get("equipped") or {}).get("source"),
                                "snapshot": {"date": doc["date"], "format": FORMAT, "schema_version": VERSION,
                                             "file_sha256": file_sha}}, sort_keys=True)
            cur = con.execute(
                "INSERT INTO snapshots (character_id, taken_at, source, gear_json, extra_json) "
                "SELECT ?, ?, ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM snapshots WHERE character_id=? AND taken_at=? AND source=?)",
                (hit[0], taken, DB_SOURCE, gear, extra, hit[0], taken, DB_SOURCE))
            written += cur.rowcount
            skipped += 1 - cur.rowcount
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return written, skipped


# --------------------------------------------------------------------------- entry points

def _errors():
    from .daily_snapshot import InputRefused
    from .tracked_items import TrackedConfigError
    return (InputRefused, SavedVariablesError, svc.DataError, SchemaError, InventoryError, TrackedConfigError,
            OSError, ValueError)


def pc_main(argv=None):
    """Read-only PC entry: JSON to stdout, writes nothing."""
    from .daily_snapshot import _emit, _iso_date, _today_ct
    ap = argparse.ArgumentParser(prog="waypoint-pc --inventory", description="Waypoint inventory, read-only, JSON to stdout.")
    ap.add_argument("--inventory", action="store_true", required=True)
    ap.add_argument("--date", type=_iso_date, default=_today_ct())
    ap.add_argument("--input", required=True)
    ap.add_argument("--tracked-characters", default=None)
    args = ap.parse_args(argv)
    try:
        if args.tracked_characters:
            from .daily_snapshot import check_input_path
            check_input_path(args.tracked_characters, "--tracked-characters")
        doc = build(args.date, args.input, args.tracked_characters)
    except _errors() as exc:
        print(f"waypoint-pc --inventory: FAILED: {exc}", file=sys.stderr)
        return 2
    _emit(doc)
    return 0


def main(argv=None):
    from .daily_snapshot import _emit, _iso_date, _today_ct, check_input_path
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.inventory", description=__doc__.split("\n\n")[0])
    ap.add_argument("--date", type=_iso_date, default=_today_ct())
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--pc-json", help="inventory JSON the PC bundle printed (--inventory)")
    src.add_argument("--input", help="WTF/Account/<ACCOUNT> folder or a copy of one")
    ap.add_argument("--out", default=os.environ.get("WAYPOINT_INVENTORY_DIR", DEFAULT_OUT))
    ap.add_argument("--db", default=os.environ.get("WAYPOINT_DB", DEFAULT_DB))
    ap.add_argument("--no-db", action="store_true")
    ap.add_argument("--tracked-characters", default=None, help="roster JSON (default: config/tracked_characters.json)")
    ap.add_argument("--stdout", action="store_true", help="print JSON; write no file and no DB row")
    args = ap.parse_args(argv)
    try:
        for flag, v in (("--pc-json", args.pc_json), ("--out", args.out), ("--db", args.db),
                        ("--tracked-characters", args.tracked_characters)):
            if v:
                check_input_path(v, flag)
        doc = (load_doc(args.pc_json, args.date) if args.pc_json
               else build(args.date, args.input, args.tracked_characters))
    except _errors() as exc:
        print(f"inventory: FAILED, nothing written: {exc}", file=sys.stderr)
        return 2
    if args.stdout:
        _emit(doc)
        return 0
    path, changed = write(doc, args.out)
    msg = f"inventory: {path} ({'written' if changed else 'unchanged'}; pc_status={doc['pc_status']}; {len(doc['characters'])} characters)"
    if not args.no_db and doc["pc_status"] == "ok":
        sha = hashlib.sha256(dumps(doc).encode("utf-8")).hexdigest()
        try:
            w, s = import_db(doc, args.db, sha)
            msg += f"; db rows written {w}, already there {s}"
        except (InventoryError, sqlite3.Error) as exc:
            print(msg)
            print(f"inventory: DB import failed, file kept: {exc}", file=sys.stderr)
            return 3
    print(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
