"""Full per-character inventory and equipped gear from SavedVariables (read-only).

    PC (inside the zip):  python -B waypoint-pc.zip --inventory --input "<WOW>\\_forever_\\WTF\\Account\\<ACCOUNT>"
    Box:                  python3 -m waypoint.inventory --date YYYY-MM-DD (--pc-json FILE | --input DIR)
                                 [--out DIR] [--db PATH | --no-db] [--stdout]

Format ``waypoint-inventory`` schema_version 1 (contract/v1/inventory.schema.json).
A separate format from the daily snapshot (v3 stays unchanged, so an older PC
zip keeps working for the daily snapshot).

Only two files are opened from ``--input``, by exact name, and only when each is a
regular file directly inside ``SavedVariables/`` (no symlink or other alias):
``SavedVariables/Mastercraft.lua`` (MastercraftDB) and
``SavedVariables/EllesmereUIBags_Alts.lua`` (EllesmereUIBagsAltsDB). Each is read
once (byte cap enforced) and the same bytes are hashed and parsed. Nothing else in
the folder is read, so Config.wtf and other account files are never touched.

Only the tracked characters (config/tracked_characters.json, the owner's roster) are
parsed and output; guildmates never appear in SavedVariables, and the box side
drops any row whose waypoint.db owner is not the owner before anything is written.
The two addons are joined by the saved full name ("First Last"). When one addon
saved two entries with that name (a deleted and recreated character), the newest
is kept and a ``duplicate_name`` warning is written; the two are never merged.
GUIDs are never output, not even in error text (entries are named by position).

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
from EllesmereUIBags_Alts; auctions come from EllesmereUIBags_Alts only (the owner's
choice: Mastercraft first). When both scanned a place, every item whose counts
differ is listed in ``disagreements`` with both scan times and which scan is
``newer`` (a difference usually means one addon scanned later). Tracked items
(config/tracked_items.json, e.g. Rugged Leather) are listed first and never cut by
the MAX_DISAGREEMENTS cap. Equipped gear: Mastercraft's gear scan, else
EllesmereUIBags_Alts' equipped container; differing slots are listed too, with
both scan times. A place no addon scanned is ``unscanned`` (unknown), never an
empty list. EllesmereUIBags_Alts resets ``bags`` to {} on every load, so its bags
count as scanned only when the backpack (bag 0) is saved. Its ``mailIncoming``
(mail an own character sent, not yet read) is added to mail, as the addon's own
totals do (Collect/Mail.lua clears it when the inbox is read).

EllesmereUIBags_Alts is the cross-check: an entry it saved in a shape this module
does not know becomes a ``crosscheck_entry_skipped`` warning (that character then
uses Mastercraft only), and an unreadable file a ``crosscheck_unreadable`` warning;
neither stops the scan.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys

from . import guarded_fs as gfs, path_deny, sv_characters as svc
from .daily_snapshot import _emit_skipped, _guard
from .lua_sv import SavedVariablesError, parse_bytes, read_capped
from .schema_check import SchemaError, validate_or_raise
from .wayscribe import skipped_entry

FORMAT, VERSION, SCHEMA = "waypoint-inventory", 1, "v1/inventory.schema.json"
LIVE_ROOT = "/workspace/waypoint"
DEFAULT_OUT = os.path.join(LIVE_ROOT, "snapshots", "inventory")
DEFAULT_DB = os.path.join(LIVE_ROOT, "waypoint.db")
DB_SOURCE = "pc-inventory"
SV_FILES = (("Mastercraft", "Mastercraft.lua"), ("EllesmereUIBags_Alts", "EllesmereUIBags_Alts.lua"))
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
        # A scan time with no saved container proves nothing: unknown, never "scanned, 0".
        if t and inv.get(place) is not None:
            out[place] = {"scanned": t, "counts": _counts_map(inv.get(place), f"{where}.{place}")}
        else:
            out[place] = {"scanned": None, "counts": None}
    return out


def decode_enc(enc, where):
    """EllesmereUIBags_Alts item string -> (item_id, count)."""
    m = _ENC.match(enc) if isinstance(enc, str) else None
    if not m or int(m.group(1)) < 1:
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
        elif n:
            counts[item] = counts.get(item, 0) + n


def _eui_list_counts(entries, where, counts):
    # Entries are named by position, never by key (a key could be any saved text, even a GUID).
    for i, e in enumerate(svc._as_map(entries, where).values(), 1):
        if not isinstance(e, dict):
            raise InventoryError(f"{where} entry #{i}: expected a table")
        item, n = decode_enc(e.get("e"), f"{where} entry #{i}.e")
        if n:
            counts[item] = counts.get(item, 0) + n


def _stamp(value, where):
    """An optional epoch that must also convert to a CT time (checked here, inside the entry)."""
    t = svc._int(value, where, 0) or None
    if t is not None:
        try:
            svc.ct_time(t)
        except (ValueError, OverflowError, OSError):
            raise InventoryError(f"{where}: not a usable time") from None
    return t


def _eui_char(c, full):
    """One EllesmereUIBagsAltsDB.chars entry -> {"places", "equipped", "seen"}. Raises InventoryError."""
    where = f"EllesmereUIBagsAltsDB.chars[{full}]"
    seen = _stamp(c.get("lastSeen"), f"{where}.lastSeen")
    places = {}
    bag_map = svc._as_map(c.get("bags"), f"{where}.bags") if c.get("bags") is not None else {}
    # The addon resets bags to {} on load (Core/DB.lua SanitizeChar): only a saved backpack
    # (bag 0) proves a bag scan.
    if seen and any(str(k) == "0" and isinstance(v, dict) for k, v in bag_map.items()):
        bags = {}
        for bag, cont in bag_map.items():
            _container_counts(cont, f"{where}.bags[{bag}]", bags)
        places["bags"] = {"scanned": seen, "counts": bags}
    else:
        places["bags"] = {"scanned": None, "counts": None}
    bank_at = _stamp(c.get("bankAt"), f"{where}.bankAt")
    if c.get("bank") is not None and bank_at:
        bank = {}
        for tab, cont in svc._as_map(c["bank"], f"{where}.bank").items():
            _container_counts(cont, f"{where}.bank[{tab}]", bank)
        places["bank"] = {"scanned": bank_at, "counts": bank}
    else:
        places["bank"] = {"scanned": None, "counts": None}
    mail = c.get("mail") if isinstance(c.get("mail"), dict) else None
    mail_at = _stamp((mail or {}).get("scannedAt") or c.get("mailAt"), f"{where}.mailAt")
    if mail is not None and mail_at:
        counts = {}
        _eui_list_counts(mail.get("items"), f"{where}.mail.items", counts)
        _eui_list_counts(c.get("mailIncoming"), f"{where}.mailIncoming", counts)
        places["mail"] = {"scanned": mail_at, "counts": counts}
    else:
        places["mail"] = {"scanned": None, "counts": None}
    auc = c.get("auctions") if isinstance(c.get("auctions"), dict) else None
    auc_at = _stamp((auc or {}).get("scannedAt"), f"{where}.auctions.scannedAt")
    if auc is not None and auc_at:
        counts = {}
        _eui_list_counts(auc.get("items"), f"{where}.auctions.items", counts)
        places["auctions"] = {"scanned": auc_at, "counts": counts}
    else:
        places["auctions"] = {"scanned": None, "counts": None}
    equipped = None
    if isinstance(c.get("equipped"), dict) and c["equipped"].get("items"):
        slots = {}
        _container_counts(c["equipped"], f"{where}.equipped", None, slots)
        equipped = {"scanned": seen, "slots": {s: i for s, i in slots.items() if s in _EUI_SLOT_TO_SV}}
    return {"places": places, "equipped": equipped, "seen": seen or 0}


def ellesmere_chars(doc, wanted=None, warnings=None, parse=None):  # parse: per-entry read (default _eui_char)
    """-> {full name: {"places", "equipped", "seen"}} for the names in `wanted` (all when None).
    With a `warnings` list, an entry in an unknown shape is skipped with a warning; without
    one it raises InventoryError. Entries are named by name or position, never by key (a GUID)."""
    db = doc.get("EllesmereUIBagsAltsDB")
    if db is None:
        return {}
    db = svc._as_map(db, "EllesmereUIBagsAltsDB")
    out = {}
    for n, (key, c) in enumerate(svc._as_map(db.get("chars"), "EllesmereUIBagsAltsDB.chars").items(), 1):
        if not isinstance(c, dict):
            if warnings is None:
                raise InventoryError(f"EllesmereUIBagsAltsDB.chars entry #{n}: expected a table")
            continue  # cannot tell whose entry it is: not one we would read anyway
        name = c.get("name")
        if not isinstance(name, str) or " " not in name.strip():
            continue  # pre-0.10 entry or a non-Forever name: no full name to match on
        full = name.strip()
        if wanted is not None and full not in wanted:
            continue  # not a tracked character: never parsed
        try:
            rec = (parse or _eui_char)(c, full)
        except (InventoryError, svc.DataError) as exc:
            if warnings is None:
                raise
            warnings.append({"code": "crosscheck_entry_skipped",
                             "text": f"EllesmereUIBags_Alts entry for {full} skipped (Mastercraft only): {exc}"[:300]})
            continue
        if full in out:
            if warnings is not None:
                warnings.append({"code": "duplicate_name",
                                 "text": f"EllesmereUIBags_Alts saved two entries named {full}; kept the newest "
                                         "(lastSeen), never merged."})
            if rec["seen"] <= out[full]["seen"]:
                continue
        rec["key"] = key  # in memory only (identity check against Mastercraft); never written
        out[full] = rec
    return out


def same_character(mc, eui):
    """False only when both addons saved a character GUID for the name and they differ
    (a deleted and recreated character): then the two are never merged."""
    a, b = (mc or {}).get("guid"), (eui or {}).get("key")
    if not (isinstance(a, str) and isinstance(b, str) and a.startswith("Player-") and b.startswith("Player-")):
        return True
    return a == b


# --------------------------------------------------------------------------- merge

def _rows(counts):
    return [{"item_id": i, "count": n} for i, n in sorted(counts.items())]


def merge_character(name, surname, slug, mc, eui, priority=()):
    """mc: sv_characters.mastercraft_chars() entry or None; eui: ellesmere_chars() entry or None.
    priority: item ids (tracked items) whose disagreements are listed first and never truncated."""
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
                    newer = ("same" if a["scanned"] == b["scanned"] else
                             "Mastercraft" if a["scanned"] > b["scanned"] else "EllesmereUIBags_Alts")
                    disagreements.append({"place": place, "item_id": item, "mastercraft": x, "ellesmere": y,
                                          "mastercraft_scanned_ct": svc.ct_time(a["scanned"]),
                                          "ellesmere_scanned_ct": svc.ct_time(b["scanned"]), "newer": newer})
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
                                          "ellesmere_item_id": eui_eq["slots"].get(slot),
                                          "mastercraft_scanned_ct": equipped["scanned_ct"],
                                          "ellesmere_scanned_ct": svc.ct_time(eui_eq["scanned"])})
    elif eui_eq:
        equipped = {"source": "EllesmereUIBags_Alts", "scanned_ct": svc.ct_time(eui_eq["scanned"]),
                    "items": [{"slot_id": s, "slot": svc.SLOTS[s], "item_id": i} for s, i in sorted(eui_eq["slots"].items())]}
    if equipped is None:
        missing["equipped"] = ("No gear scan saved by Mastercraft or EllesmereUIBags_Alts for this character."
                               if found else "Character not in Mastercraft or EllesmereUIBags_Alts SavedVariables.")
    if not found:
        missing["places"] = "Character not in Mastercraft or EllesmereUIBags_Alts SavedVariables."
    pri = [d for d in disagreements if d["item_id"] in priority and d["place"] != "equipped"]
    rest = [d for d in disagreements if d not in pri]
    keep = pri + rest[:max(0, MAX_DISAGREEMENTS - len(pri))]
    return {"slug": slug, "name": name, "surname": surname, "found_in": found, "places": places,
            "equipped": equipped, "disagreements": keep,
            "disagreements_truncated": len(disagreements) - len(keep), "missing": dict(sorted(missing.items()))}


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

def _sv_file_ok(sv_dir, path):
    """Only a regular file that really sits directly in SavedVariables/ (no symlink or alias)."""
    g = _guard("SavedVariables file")
    if gfs.islink(path, **g) or not gfs.isfile(path, **g):
        return False
    return os.path.dirname(gfs.resolved(path, **g)) == gfs.resolved(sv_dir, **g)


def _denied(path, kind, skipped):
    """True if the deny rule refuses path, a fixed name in an allowed folder (so it is there, as a link): it
    is never statted or opened, and its entry goes to `skipped` (the stderr line)."""
    rule = path_deny.rule_for(path)
    if rule and skipped is not None:
        skipped.append(skipped_entry(rule, kind, scan="inventory"))
    return rule is not None


def read_input(input_dir, skipped=None):
    """-> (pc_status, pc_reason, sources, docs, warnings). Same refusal and status rules as daily_snapshot.
    A denied SavedVariables folder or file is passed over and reported in `skipped`."""
    from .daily_snapshot import check_input_path
    g = _guard("--input")
    path_deny.check_path(input_dir, **g)
    check_input_path(input_dir)
    if not gfs.isdir(input_dir, **g):
        return "offline", "Input folder not found (--input).", [], {}, []
    sv_dir = os.path.join(input_dir, "SavedVariables")
    sv_ok = not _denied(sv_dir, "dir", skipped)
    try:
        gfs.listdir(sv_dir if sv_ok and gfs.isdir(sv_dir, **g) else input_dir, **g)  # readability probe only
    except OSError as exc:
        return "offline", f"Input folder unreadable (--input): {exc.strerror}.", [], {}, []
    sources, docs, warnings = [], {}, []
    for addon, fname in SV_FILES:
        path = os.path.join(sv_dir, fname)
        if not sv_ok or _denied(path, "file", skipped) or not gfs.lexists(path, **_guard("SavedVariables file")):
            continue
        try:
            if not _sv_file_ok(sv_dir, path):
                raise InventoryError(f"SavedVariables/{fname} is not a regular file in SavedVariables/ "
                                     "(symlink or alias): not read")
            raw = read_capped(path)  # once: the hash and the parse use the same bytes
            mtime = int(gfs.getmtime(path, **_guard("SavedVariables file")))
            docs[addon] = parse_bytes(raw, fname)
        except (SavedVariablesError, InventoryError, OSError) as exc:
            if addon == "Mastercraft":
                raise
            warnings.append({"code": "crosscheck_unreadable",
                             "text": f"{fname} unreadable, Mastercraft only: {_safe_error(exc)}"[:300]})
            continue
        sources.append({"addon": addon, "file": f"SavedVariables/{fname}",
                        "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
                        "modified_ct": svc.ct_time(mtime)})
    if "Mastercraft" not in docs and "EllesmereUIBags_Alts" not in docs:
        return "no_data", "No readable Mastercraft.lua or EllesmereUIBags_Alts.lua under SavedVariables/.", sources, docs, warnings
    return "ok", None, sources, docs, warnings


def tracked_item_ids():
    """Item ids of config/tracked_items.json (bundled on the PC): disagreements never truncated."""
    from . import tracked_items
    try:
        return frozenset(i["item_id"] for i in tracked_items.load()["items"])
    except tracked_items.TrackedConfigError:
        return frozenset()


def build(report_date, input_dir, tracked_characters_path=None, skipped=None):
    from . import tracked_items
    characters = tracked_items.load_characters(tracked_characters_path)
    status, reason, sources, docs, warnings = read_input(input_dir, skipped)
    rows = []
    if status == "ok":
        wanted = {f"{n} {s}" for n, s in characters}
        collisions = []
        mc = svc.mastercraft_chars(docs.get("Mastercraft") or {}, collisions)
        for full in sorted(set(collisions) & wanted):
            warnings.append({"code": "duplicate_name",
                             "text": f"Mastercraft saved two entries named {full}; kept the newest scan, never merged."})
        try:
            eui = ellesmere_chars(docs.get("EllesmereUIBags_Alts") or {}, wanted, warnings)
        except (InventoryError, svc.DataError) as exc:
            eui = {}
            warnings.append({"code": "crosscheck_unreadable",
                             "text": f"EllesmereUIBags_Alts data unreadable, Mastercraft only: {exc}"[:300]})
        priority = tracked_item_ids()
        for name, surname in characters:
            full = f"{name} {surname}"
            e = eui.get(full)
            if e is not None and full in mc and not same_character(mc[full], e):
                warnings.append({"code": "different_characters",
                                 "text": f"Mastercraft and EllesmereUIBags_Alts saved different characters named "
                                         f"{full} (deleted and recreated?): Mastercraft only, never merged."})
                e = None
            rows.append(merge_character(name, surname, _slug(name, surname), mc.get(full), e, priority))
            if full not in mc and full not in eui:
                warnings.append({"code": "character_not_found",
                                 "text": f"{full} is tracked but neither Mastercraft nor EllesmereUIBags_Alts saved it."})
        if "EllesmereUIBags_Alts" not in docs:
            warnings.append({"code": "no_crosscheck", "text": "EllesmereUIBags_Alts.lua not found or unreadable: no "
                                                              "cross-check, no auctions; Mastercraft only."})
    doc = {"format": FORMAT, "schema_version": VERSION, "date": report_date, "timezone": "America/Chicago",
           "pc_status": status, "pc_reason": reason,
           "sources": [{k: s[k] for k in ("addon", "file", "sha256", "bytes", "modified_ct")} for s in sources],
           "characters": rows, "warnings": warnings}
    validate_or_raise(doc, SCHEMA)
    return doc


def _slug(name, surname):
    from .daily_snapshot import _companion
    return _companion().slug_of(name, surname)


def load_doc(path, report_date=None, pc_json=False):
    """pc_json: the --pc-json file the PC printed; a `skipped` key there is dropped unread."""
    with gfs.open(path, encoding="utf-8", **_guard("--pc-json" if pc_json else "inventory file")) as fh:
        doc = json.load(fh)
    if not isinstance(doc, dict) or (doc.get("format"), doc.get("schema_version")) != (FORMAT, VERSION):
        got = doc.get("schema_version") if isinstance(doc, dict) else None
        raise InventoryError(f"{os.path.basename(path)}: not {FORMAT} v{VERSION} (schema_version {got!r})")
    if pc_json:
        doc.pop("skipped", None)  # the PC's stderr line is not a v1 field: never carried, re-emitted or quoted
    validate_or_raise(doc, SCHEMA)
    if report_date and doc["date"] != report_date:
        raise InventoryError(f"{os.path.basename(path)}: date {doc['date']} is not --date {report_date}")
    return doc


def dumps(doc):
    return json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def write(doc, out_dir):
    """Every path is checked first (guarded_fs): a denied --out raises InputDenied before anything is written."""
    out = _guard("--out")
    gfs.makedirs(out_dir, exist_ok=True, **out)
    path = os.path.join(out_dir, f"{doc['date']}.json")
    data = dumps(doc)
    if gfs.isfile(path, **out):
        with gfs.open(path, encoding="utf-8", **out) as fh:
            old = fh.read()
        if old == data:
            return path, False
        if doc["pc_status"] != "ok":
            try:
                if json.loads(old).get("pc_status") == "ok":
                    return path, False  # a later offline rerun never replaces that day's good scan
            except (ValueError, AttributeError):
                pass
    fd, tmp = gfs.mkstemp(out_dir, None, ".tmp", **out)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
        os.chmod(tmp, 0o644)
        gfs.replace(tmp, path, **out)
    except BaseException:
        try:
            gfs.unlink(tmp, **out)  # created above (checked); no stat first
        except OSError:
            pass
        raise
    return path, True


def latest(out_dir, on_or_before, skipped=None):
    """Newest usable inventory file (pc_status ok) dated on or before the given date -> path or None.
    Offline / no_data days are skipped, so they never hide the last good scan. A denied dated file it
    comes to is passed over, never opened, and reported in `skipped` when given."""
    g = _guard("inventory folder")
    if not gfs.isdir(out_dir, **g):
        return None
    names = sorted((n for n in gfs.listdir(out_dir, **g)
                    if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", n) and n[:10] <= on_or_before), reverse=True)
    for n in names:
        path = os.path.join(out_dir, n)
        if _denied(path, "file", skipped):
            continue
        try:
            if load_doc(path, n[:10])["pc_status"] == "ok":  # also skips invalid or misdated files
                return path
        except (OSError, ValueError, AttributeError, SchemaError):
            continue
    return None


# --------------------------------------------------------------------------- DB import

def _taken_at(row):
    stamps = [p["scanned_ct"] for p in row["places"].values() if p.get("scanned_ct")]
    if row.get("equipped") and row["equipped"].get("scanned_ct"):
        stamps.append(row["equipped"]["scanned_ct"])
    return (max(stamps)[:16] + ":00") if stamps else None


def _row_extra(row, doc, file_sha):
    return json.dumps({"inventory": {k: row[k] for k in ("places", "disagreements", "disagreements_truncated",
                                                         "found_in", "missing")},
                       "equipped_source": (row.get("equipped") or {}).get("source"),
                       "snapshot": {"date": doc["date"], "format": FORMAT, "schema_version": VERSION,
                                    "file_sha256": file_sha}}, sort_keys=True)


def _content_key(gear_json, extra_json):
    """The part of a stored row that describes the scan itself (not which file carried it)."""
    d = json.loads(extra_json) if extra_json else {}
    d.pop("snapshot", None)
    return json.dumps([json.loads(gear_json) if gear_json else None, d], sort_keys=True)


def import_db(doc, db_path, file_sha, tracked_characters_path=None):
    """-> (written, already_there, changed_names). Insert-only: a row whose (character, taken_at,
    source) exists is never updated; when its content differs it is reported in changed_names."""
    from . import roster, tracked_items
    owner = tracked_items.load_owner(tracked_characters_path)
    if not gfs.isfile(db_path, **_guard("--db")):
        raise InventoryError("database not found (it is never created here)")
    con = gfs.sqlite_connect(db_path, timeout=10, **_guard("--db"))
    written = skipped = 0
    changed = []
    try:
        con.execute("BEGIN IMMEDIATE")
        for row in doc["characters"]:
            if not row["found_in"]:
                continue
            taken = _taken_at(row)
            if taken is None:
                continue
            hit = roster.find(con, row["name"], row["surname"])
            if hit is None or hit[1] != owner:
                continue  # not in the roster, or a guildmate: never stored
            gear = json.dumps(row["equipped"]["items"]) if row.get("equipped") else None
            extra = _row_extra(row, doc, file_sha)
            old = con.execute("SELECT gear_json, extra_json FROM snapshots WHERE character_id=? AND taken_at=? "
                              "AND source=?", (hit[0], taken, DB_SOURCE)).fetchone()
            if old is not None:
                skipped += 1
                if _content_key(*old) != _content_key(gear, extra):
                    changed.append(f"{row['name']} {row['surname']}")
                continue
            con.execute("INSERT INTO snapshots (character_id, taken_at, source, gear_json, extra_json) "
                        "VALUES (?, ?, ?, ?, ?)", (hit[0], taken, DB_SOURCE, gear, extra))
            written += 1
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return written, skipped, changed


def owned_rows(doc, tracked_characters_path=None, db_path=None):
    """Drop any row that is not a tracked character or (when the DB exists) whose owner is not
    The owner, before anything is written. -> list of dropped full names (guildmates never stored)."""
    from . import roster, tracked_items
    owner = tracked_items.load_owner(tracked_characters_path)  # first, before any --no-db or DB branch
    keep = {f"{n} {s}" for n, s in tracked_items.load_characters(tracked_characters_path)}
    owners = {}
    if db_path and gfs.isfile(db_path, **_guard("--db")):
        con = gfs.sqlite_connect(f"file:{_quote_path(db_path)}?mode=ro", uri=True, **_guard("--db"))
        try:
            for r in doc["characters"]:
                hit = roster.find(con, r["name"], r["surname"])
                owners[(r["name"], r["surname"])] = hit[1] if hit else None
        finally:
            con.close()
    dropped, rows = [], []
    for r in doc["characters"]:
        full = f"{r['name']} {r['surname']}"
        # Not in the DB yet (a new character) is fine; a known guildmate row never is.
        if full in keep and owners.get((r["name"], r["surname"])) in (None, owner):
            rows.append(r)
        else:
            dropped.append(full)
    doc["characters"] = rows
    # Warnings naming a dropped character go too: nothing about them is kept.
    doc["warnings"] = [w for w in doc["warnings"] if not any(d in w.get("text", "") for d in dropped)]
    return dropped


def _quote_path(path):
    from urllib.parse import quote
    return quote(os.path.abspath(path))


# --------------------------------------------------------------------------- entry points

def _errors():
    from .daily_snapshot import InputRefused
    from .tracked_items import TrackedConfigError
    return (InputRefused, SavedVariablesError, svc.DataError, SchemaError, InventoryError, TrackedConfigError,
            OSError, ValueError)


def _safe_error(exc):
    """OSError text carries the full path (a Windows user name on the PC): strerror only."""
    if isinstance(exc, OSError):
        return exc.strerror or type(exc).__name__
    return str(exc)


@gfs.exits_2_on_denial("waypoint-pc --inventory: FAILED")
def pc_main(argv=None):
    """Read-only PC entry: JSON to stdout, writes nothing (a denied scan child: one stderr line after it)."""
    from .daily_snapshot import _emit, _iso_date, _today_ct
    ap = argparse.ArgumentParser(prog="waypoint-pc --inventory", description="Waypoint inventory, read-only, JSON to stdout.")
    ap.add_argument("--inventory", action="store_true", required=True)
    ap.add_argument("--date", type=_iso_date, default=_today_ct())
    ap.add_argument("--input", required=True)
    ap.add_argument("--tracked-characters", default=None)
    args = ap.parse_args(argv)
    try:
        if args.tracked_characters:  # only a roster file is ever opened on the PC
            from .daily_snapshot import check_pc_config_file
            check_pc_config_file(args.tracked_characters, "--tracked-characters", "tracked_characters.json")
        doc = build(args.date, args.input, args.tracked_characters, skipped=(skipped := []))
    except _errors() as exc:
        print(f"waypoint-pc --inventory: FAILED: {_safe_error(exc)}", file=sys.stderr)
        return 2
    except Exception as exc:  # never a traceback (paths carry the Windows user name)
        print(f"waypoint-pc --inventory: FAILED: unexpected {type(exc).__name__}", file=sys.stderr)
        return 2
    _emit(doc)
    _emit_skipped(skipped)
    return 0


@gfs.exits_2_on_denial("inventory: FAILED, nothing written")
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
    skipped = []  # denied scan children: one stderr line after a successful run's output
    try:
        for flag, v in (("--pc-json", args.pc_json), ("--out", args.out), ("--db", args.db),
                        ("--tracked-characters", args.tracked_characters)):
            if v:
                path_deny.check_path(v, **_guard(flag))  # first: the refusal never names the component
                check_input_path(v, flag)
        from . import tracked_items
        tracked_items.load_owner(args.tracked_characters)  # first: a roster without an owner stops every path
        doc = (load_doc(args.pc_json, args.date, pc_json=True) if args.pc_json
               else build(args.date, args.input, args.tracked_characters, skipped))
    except _errors() as exc:
        print(f"inventory: FAILED, nothing written: {_safe_error(exc)}", file=sys.stderr)
        return 2
    try:
        dropped = owned_rows(doc, args.tracked_characters, None if args.no_db else args.db)
    except (InventoryError, sqlite3.Error) + _errors() as exc:
        print(f"inventory: FAILED, nothing written: {_safe_error(exc)}", file=sys.stderr)
        return 2
    if dropped:
        doc["warnings"].append({"code": "rows_dropped",
                                "text": f"Dropped {len(dropped)} row(s) that are not the owner's tracked characters "
                                        "(never stored)."})
    if args.stdout:
        _emit(doc)
        _emit_skipped(skipped)
        return 0
    path, changed = write(doc, args.out)
    msg = f"inventory: {path} ({'written' if changed else 'unchanged'}; pc_status={doc['pc_status']}; {len(doc['characters'])} characters)"
    if not args.no_db and doc["pc_status"] == "ok":
        sha = hashlib.sha256(dumps(doc).encode("utf-8")).hexdigest()
        try:
            w, s_, changed_names = import_db(doc, args.db, sha, args.tracked_characters)
            msg += f"; db rows written {w}, already there {s_}"
            if changed_names:
                print(f"inventory: WARNING: different content at an existing scan time, not updated (insert-only): "
                      f"{', '.join(changed_names)}", file=sys.stderr)
        except (InventoryError, sqlite3.Error) + _errors() as exc:
            print(msg)
            print(f"inventory: DB import failed, file kept: {exc}", file=sys.stderr)
            return 3
    print(msg)
    _emit_skipped(skipped)
    return 0


if __name__ == "__main__":
    sys.exit(main())
