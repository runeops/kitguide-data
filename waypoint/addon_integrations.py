"""Read-only integrations with installed addons (FLB, Auctionator, Questie,
Wayscribe, Craftman's Helper, Polestar guide progress).

    PC (inside the zip):  python -B waypoint-pc.zip --addons --input "<WOW>\\_forever_\\WTF\\Account\\<ACCOUNT>"
    Box:                  python3 -m waypoint.addon_integrations --date YYYY-MM-DD (--pc-json FILE | --input DIR)
                                 [--out DIR] [--stdout] [--print-lines]
                                 [--prices FILE] [--inventory-json FILE]

Format ``waypoint-addon-integrations`` schema_version 1
(contract/v1/addon-integrations.schema.json). A separate format from the daily
snapshot (v3 stays unchanged).

Account-level files are opened from ``SavedVariables/`` by exact name only,
and only when each is a regular file directly in that folder (no symlink).
Per-character files (Wayscribe, Polestar) are opened the same way under
``<realm>/<Name>-<Surname>/SavedVariables/``, and only for tracked roster
folders. Config.wtf and credential files are never opened.

Every new source is optional: a missing or unreadable file becomes a note
(``warnings``) and never fails the report. Only a refused input path (credential
name, etc.) exits 2. GUIDs are never output, not even in error text.

ForeverLevelingBiS: spec, off-spec lines and wish-list item ids only. The
addon's weight tables and item data are never copied or parsed. Wish-list
items can be joined on the box with inventory counts and AH prices
(--inventory-json, --prices); Auctionator is a labeled fallback / cross-check
for the PvE Alliance realm only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import sv_characters as svc
from .lua_sv import SavedVariablesError, parse_bytes, read_capped
from .schema_check import SchemaError, validate_or_raise
from .tracked_items import TrackedConfigError, load_characters

FORMAT, VERSION, SCHEMA = "waypoint-addon-integrations", 1, "v1/addon-integrations.schema.json"
LIVE_ROOT = "/workspace/waypoint"
DEFAULT_OUT = os.path.join(LIVE_ROOT, "snapshots", "addons")
CT = ZoneInfo("America/Chicago")
# Auctionator.Constants.SCAN_DAY_0 = time({year=2020, month=1, day=1, hour=0}) on the client.
# Nathan's client is America/Chicago; day indexes are labeled in that zone.
SCAN_DAY_0 = datetime(2020, 1, 1, 0, 0, 0, tzinfo=CT)
AUCTIONATOR_REALM = "PvE Alliance"
DEFAULT_HISTORY_DAYS = 21
MAX_WISH_LINE = 6
_GUID = re.compile(r"Player-\d+-[0-9A-Fa-f]+", re.I)
FORBIDDEN_DIR = frozenset({"savedvariables"})

# Account-level SavedVariables (exact names).
ACCOUNT_FILES = (
    ("ForeverLevelingBiS", "ForeverLevelingBiS.lua"),
    ("Auctionator", "Auctionator.lua"),
    ("Questie", "Questie.lua"),
    ("CraftmansHelper", "CraftmansHelper.lua"),
)
# Per-character SavedVariables (exact names), only under tracked character folders.
CHAR_FILES = (
    ("Wayscribe", "Wayscribe.lua"),
    ("Polestar", "Polestar.lua"),
)

# Planned FLB settings (not a final spec lock). Runestorm: Elemental main + Resto off-spec.
# Overridden by config/addon_integrations.json, or by build(planned=..., retired=...).
DEFAULT_PLANNED = {
    "arcanet-runestorm": {
        "main": "elemental",
        "off_specs": ["restoration"],
        "label": "Elemental main + Restoration off-spec",
    },
}
DEFAULT_RETIRED = frozenset({("arcanet", "veilwind")})
PLANNED_FLB = dict(DEFAULT_PLANNED)
RETIRED = set(DEFAULT_RETIRED)
ADDON_CONFIG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "config", "addon_integrations.json")
ADDON_CONFIG_BUNDLED = "addon_integrations.json"


def load_addon_config(path=None, planned=None, retired=None):
    """Load planned FLB specs and the retired-character list. Test overrides win."""
    global PLANNED_FLB, RETIRED
    if planned is not None:
        PLANNED_FLB = {str(k): dict(v) for k, v in planned.items()}
    if retired is not None:
        RETIRED = {(n.lower(), s.lower()) for n, s in retired}
    if planned is not None or retired is not None:
        if planned is None:
            PLANNED_FLB = dict(DEFAULT_PLANNED)
        if retired is None:
            RETIRED = set(DEFAULT_RETIRED)
        return
    doc = None
    for candidate in (path, ADDON_CONFIG):
        if candidate and os.path.isfile(candidate):
            try:
                with open(candidate, encoding="utf-8") as fh:
                    doc = json.load(fh)
                break
            except (OSError, ValueError):
                doc = None
    if doc is None:
        try:
            import pkgutil
            raw = pkgutil.get_data(__package__ or "waypoint", ADDON_CONFIG_BUNDLED)
            if raw:
                doc = json.loads(raw.decode("utf-8"))
        except (ValueError, TypeError, OSError):
            doc = None
    if not isinstance(doc, dict):
        PLANNED_FLB, RETIRED = dict(DEFAULT_PLANNED), set(DEFAULT_RETIRED)
        return
    planned_doc = doc.get("planned_flb") or {}
    out = {}
    if isinstance(planned_doc, dict):
        for slug, row in planned_doc.items():
            if not isinstance(row, dict) or not isinstance(row.get("main"), str):
                continue
            offs = [s.lower() for s in (row.get("off_specs") or []) if isinstance(s, str)]
            out[str(slug).lower()] = {
                "main": row["main"].lower(),
                "off_specs": offs,
                "label": row["label"] if isinstance(row.get("label"), str) else None,
            }
    PLANNED_FLB = out or dict(DEFAULT_PLANNED)
    retired_doc = doc.get("retired") or []
    got = set()
    for row in retired_doc:
        if isinstance(row, (list, tuple)) and len(row) == 2:
            got.add((str(row[0]).lower(), str(row[1]).lower()))
    RETIRED = got or set(DEFAULT_RETIRED)


class AddonError(ValueError):
    """A shape this module does not understand (turned into a warning, never a hard fail)."""


# --------------------------------------------------------------------------- helpers

def scrub(text) -> str:
    """Strip GUIDs and cap length so warnings never leak an identifier."""
    return _GUID.sub("[id]", str(text))[:300]


def _safe_error(exc) -> str:
    if isinstance(exc, OSError):
        return scrub(exc.strerror or type(exc).__name__)
    return scrub(exc)


def slug_of(name, surname) -> str:
    return f"{name.lower()}-{surname.lower()}"


def display(surname: str) -> str:
    return surname


def parse_char_key(key) -> tuple[str, str] | None:
    """'Arcanet Runestorm-', 'Arcanet Runestorm', '-Arcanet Runestorm', 'Arcanet-Runestorm'."""
    if not isinstance(key, str):
        return None
    s = key.strip().strip("-").replace("-", " ")
    parts = [p for p in s.split() if p]
    if len(parts) < 2:
        return None
    return parts[0], parts[-1]


def is_retired(name, surname) -> bool:
    key = (name.lower(), surname.lower())
    return key in RETIRED or key in DEFAULT_RETIRED


def roster_index(pairs):
    out = {}
    for name, surname in pairs:
        if is_retired(name, surname):
            continue
        out[(name.lower(), surname.lower())] = (name, surname)
    return out


def match_key(key, index):
    parsed = parse_char_key(key)
    if not parsed:
        return None
    return index.get((parsed[0].lower(), parsed[1].lower()))


def _sv_file_ok(sv_dir, path) -> bool:
    """Only a regular file that really sits directly in the expected SavedVariables/ folder."""
    if os.path.islink(path) or not os.path.isfile(path):
        return False
    return os.path.dirname(os.path.realpath(path)) == os.path.realpath(sv_dir)


def _int(value, where, minimum=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        raise AddonError(f"{where}: expected a number")
    n = int(value)
    if n != value or (minimum is not None and n < minimum):
        raise AddonError(f"{where}: expected a whole number")
    return n


def _map(value, where):
    if not isinstance(value, dict):
        raise AddonError(f"{where}: expected a table")
    return value


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return list(value.values())
    return []


def money(copper):
    if copper is None:
        return "?"
    g, s, c = copper // 10000, copper // 100 % 100, copper % 100
    return " ".join(p for p in (f"{g}g" if g else "", f"{s}s" if s else "", f"{c}c" if c and not g else "") if p) or "0c"


# --------------------------------------------------------------------------- file reads

def _open_sv(path, addon, warnings):
    """-> (doc or None, source or None). Failures append a warning and return None."""
    try:
        raw = read_capped(path)
        doc = parse_bytes(raw, os.path.basename(path))
        src = {
            "addon": addon,
            "file": _source_label(path),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
            "modified_ct": svc.ct_time(int(os.path.getmtime(path))),
        }
        return doc, src
    except (SavedVariablesError, OSError, ValueError, OverflowError) as exc:
        warnings.append({"code": f"{_code(addon)}_unreadable",
                         "text": f"{addon} SavedVariables unreadable, skipped: {_safe_error(exc)}"})
        return None, None


def _code(addon: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", addon.lower()).strip("_")


def _source_label(path: str) -> str:
    """SavedVariables/Name.lua or SavedVariables/Name.lua (per-character). Never a full path."""
    base = os.path.basename(path)
    parent = os.path.basename(os.path.dirname(path))
    if parent == "SavedVariables":
        grand = os.path.basename(os.path.dirname(os.path.dirname(path)))
        if "-" in grand:  # Arcanet-Runestorm
            return f"SavedVariables/{base} (per-character)"
        return f"SavedVariables/{base}"
    return f"SavedVariables/{base}"


def _account_docs(input_dir, warnings):
    from .daily_snapshot import check_input_path
    check_input_path(input_dir)
    sources, docs = [], {}
    if not os.path.isdir(input_dir):
        return "offline", "Input folder not found (--input).", sources, docs
    sv_dir = os.path.join(input_dir, "SavedVariables")
    try:
        if os.path.isdir(sv_dir):
            os.listdir(sv_dir)
        else:
            os.listdir(input_dir)
    except OSError as exc:
        return "offline", f"Input folder unreadable (--input): {_safe_error(exc)}.", sources, docs
    if not os.path.isdir(sv_dir):
        return "ok", None, sources, docs
    for addon, fname in ACCOUNT_FILES:
        path = os.path.join(sv_dir, fname)
        if not _sv_file_ok(sv_dir, path):
            continue
        doc, src = _open_sv(path, addon, warnings)
        if src:
            sources.append(src)
            docs[addon] = doc
    return "ok", None, sources, docs


def _char_docs(input_dir, roster, warnings):
    """-> {slug: {addon: doc}} for tracked character folders only."""
    wanted = {f"{n}-{sn}": slug_of(n, sn) for n, sn in roster if not is_retired(n, sn)}
    found = {}  # (slug, addon) -> (mtime, doc, src)
    if not os.path.isdir(input_dir):
        return {}, []
    try:
        realms = os.listdir(input_dir)
    except OSError as exc:
        warnings.append({"code": "char_folders_unreadable",
                         "text": f"Character folders unreadable: {_safe_error(exc)}"})
        return {}, []
    extra_sources = []
    for realm in realms:
        if realm.lower() in FORBIDDEN_DIR or realm.lower().endswith(".wtf"):
            continue
        rpath = os.path.join(input_dir, realm)
        if os.path.islink(rpath) or not os.path.isdir(rpath):
            continue
        try:
            folders = os.listdir(rpath)
        except OSError:
            continue
        for folder in folders:
            slug = wanted.get(folder)
            if not slug:
                continue
            sv_dir = os.path.join(rpath, folder, "SavedVariables")
            for addon, fname in CHAR_FILES:
                path = os.path.join(sv_dir, fname)
                if not _sv_file_ok(sv_dir, path):
                    continue
                doc, src = _open_sv(path, addon, warnings)
                if not src:
                    continue
                try:
                    mtime = os.path.getmtime(path)
                except OSError:
                    mtime = 0
                key = (slug, addon)
                prev = found.get(key)
                if prev and prev[0] != mtime:
                    warnings.append({"code": "duplicate_character_folder",
                                     "text": f"{folder} had two {addon} saves; kept the newest, never merged."})
                    if mtime < prev[0]:
                        continue
                found[key] = (mtime, doc, src)
    by_slug = {}
    seen_src = []
    for (slug, addon), (_, doc, src) in found.items():
        by_slug.setdefault(slug, {})[addon] = doc
        seen_src.append(src)
    return by_slug, seen_src


# --------------------------------------------------------------------------- parsers

def parse_flb(doc, index, warnings):
    out = {}
    if not doc:
        return out
    try:
        db = doc.get("ForeverLevelingBiSDB")
        if db is None:
            raise AddonError("ForeverLevelingBiSDB missing")
        chars = _map(db, "ForeverLevelingBiSDB").get("chars") or {}
        chars = _map(chars, "ForeverLevelingBiSDB.chars")
    except AddonError as exc:
        warnings.append({"code": "flb_unreadable", "text": f"ForeverLevelingBiS skipped: {_safe_error(exc)}"})
        return out
    for key, row in chars.items():
        who = match_key(key, index)
        if not who:
            continue
        if not isinstance(row, dict):
            warnings.append({"code": "flb_entry_skipped",
                             "text": f"ForeverLevelingBiS entry for {who[0]} {who[1]} skipped (unexpected shape)."})
            continue
        wish = []
        for e in _as_list(row.get("wish")):
            if isinstance(e, dict) and e.get("id") is not None:
                try:
                    item = {"item_id": _int(e["id"], "wish.id", 1)}
                except AddonError:
                    continue
                suf = e.get("suffix")
                item["suffix"] = str(suf) if suf not in (None, False) else None
                wish.append(item)
            elif isinstance(e, (int, float)) and not isinstance(e, bool) and int(e) == e and int(e) >= 1:
                wish.append({"item_id": int(e), "suffix": None})
        offs = []
        for e in _as_list(row.get("offSpecs")):
            if not isinstance(e, dict) or not isinstance(e.get("spec"), str):
                continue
            offs.append({
                "spec": e["spec"].lower(),
                "setup": e["setup"] if isinstance(e.get("setup"), str) else None,
            })
        spec = row.get("spec")
        out[slug_of(*who)] = {
            "status": "ok",
            "spec": spec.lower() if isinstance(spec, str) and spec else None,
            "off_specs": offs,
            "wish": wish,
        }
    return out


def parse_questie(doc, index, warnings):
    out = {}
    if not doc:
        return out
    try:
        cfg = doc.get("QuestieConfig")
        if cfg is None:
            raise AddonError("QuestieConfig missing")
        chars = _map(_map(cfg, "QuestieConfig").get("char") or {}, "QuestieConfig.char")
    except AddonError as exc:
        warnings.append({"code": "questie_unreadable", "text": f"Questie skipped: {_safe_error(exc)}"})
        return out
    for key, row in chars.items():
        who = match_key(key, index)
        if not who or not isinstance(row, dict):
            continue
        complete = row.get("complete") or {}
        journey = row.get("journey") or []
        n_complete = 0
        if isinstance(complete, dict):
            n_complete = sum(1 for k, v in complete.items() if v and isinstance(k, (int, float)))
        n_journey = len(journey) if isinstance(journey, list) else 0
        out[slug_of(*who)] = {"status": "ok", "complete": n_complete, "journey": n_journey}
    return out


def parse_craftmans(doc, index, warnings):
    out = {}
    if not doc:
        return out
    try:
        db = doc.get("CraftmansHelperDB")
        if db is None:
            raise AddonError("CraftmansHelperDB missing")
        chars = _map(_map(db, "CraftmansHelperDB").get("char") or {}, "CraftmansHelperDB.char")
    except AddonError as exc:
        warnings.append({"code": "craftmans_unreadable", "text": f"Craftman's Helper skipped: {_safe_error(exc)}"})
        return out
    buckets = {}
    for key, row in chars.items():
        who = match_key(key, index)
        if not who or not isinstance(row, dict):
            continue
        buckets.setdefault(slug_of(*who), {}).update(row)
    for slug, row in buckets.items():
        writs = row.get("writs") or {}
        n = len(writs) if isinstance(writs, dict) else 0
        standing = None
        st = row.get("standing")
        if isinstance(st, dict) and isinstance(st.get("standing"), str):
            standing = {
                "name": st["standing"],
                "value": int(st["value"]) if isinstance(st.get("value"), (int, float)) else None,
                "max": int(st["max"]) if isinstance(st.get("max"), (int, float)) else None,
                "next": st["nextName"] if isinstance(st.get("nextName"), str) else None,
            }
        out[slug] = {"status": "ok", "writs": n, "standing": standing,
                     "diplomat": int(row["diplomat"]) if isinstance(row.get("diplomat"), (int, float)) else None}
    return out


def parse_wayscribe(doc, warnings, slug):
    if not doc:
        return None
    try:
        db = doc.get("WayscribeCharDB")
        if db is None:
            raise AddonError("WayscribeCharDB missing")
        state = _map(_map(db, "WayscribeCharDB").get("state") or {}, "WayscribeCharDB.state")
    except AddonError as exc:
        warnings.append({"code": "wayscribe_unreadable",
                         "text": f"Wayscribe for {slug} skipped: {_safe_error(exc)}"})
        return None
    legacy = state.get("legacy") if isinstance(state.get("legacy"), dict) else {}
    done = legacy.get("done") if isinstance(legacy, dict) else None
    n_legacy = len(done) if isinstance(done, dict) else 0
    coll = state.get("collections") if isinstance(state.get("collections"), dict) else {}
    mounts = coll.get("mounts") if isinstance(coll, dict) else {}
    n_mounts = sum(1 for k, v in mounts.items() if v) if isinstance(mounts, dict) else 0
    # gear / gold / guild are intentionally not read
    return {"status": "ok", "legacy_done": n_legacy, "mounts": n_mounts}


def parse_polestar_char(doc, warnings, slug):
    if not doc:
        return None
    try:
        db = doc.get("PolestarCharDB")
        if db is None:
            raise AddonError("PolestarCharDB missing")
        db = _map(db, "PolestarCharDB")
    except AddonError as exc:
        warnings.append({"code": "polestar_unreadable",
                         "text": f"Polestar guides for {slug} skipped: {_safe_error(exc)}"})
        return None
    recent = [g for g in _as_list(db.get("recentGuides")) if isinstance(g, str)]
    started = db.get("started") if isinstance(db.get("started"), dict) else {}
    return {
        "status": "ok",
        "recent_guides": recent[:8],
        "started": len(started),
        "last_guide": recent[0] if recent else None,
    }


def parse_auctionator(doc, warnings):
    empty = {"status": "missing", "realm": AUCTIONATOR_REALM, "items": 0, "last_seen_ct": None,
             "history_days": DEFAULT_HISTORY_DAYS, "prices": {}}
    if not doc:
        return empty
    try:
        db = doc.get("AUCTIONATOR_PRICE_DATABASE")
        if db is None:
            raise AddonError("AUCTIONATOR_PRICE_DATABASE missing")
        db = _map(db, "AUCTIONATOR_PRICE_DATABASE")
        version = db.get("__dbversion")
        if version not in (7, 8):
            raise AddonError(f"unsupported price DB version {version!r}")
        raw = db.get(AUCTIONATOR_REALM)
        if raw is None:
            warnings.append({"code": "auctionator_no_realm",
                             "text": f"Auctionator has no {AUCTIONATOR_REALM} price table; not used."})
            empty["status"] = "no_realm"
            return empty
        realm = _decode_realm(raw)
        cfg = doc.get("AUCTIONATOR_CONFIG") if isinstance(doc.get("AUCTIONATOR_CONFIG"), dict) else {}
        days = cfg.get("price_history_days")
        history_days = int(days) if isinstance(days, (int, float)) and int(days) == days and days > 0 else DEFAULT_HISTORY_DAYS
    except (AddonError, ValueError) as exc:
        warnings.append({"code": "auctionator_unreadable",
                         "text": f"Auctionator price DB skipped: {_safe_error(exc)}"})
        empty["status"] = "unreadable"
        return empty
    prices, last_day = {}, None
    for key, entry in realm.items():
        if key in ("version",) or not isinstance(key, str):
            continue
        item = _auctionator_entry(key, entry)
        if not item:
            continue
        item_id = item["item_id"]
        bucket = prices.setdefault(str(item_id), {"item_id": item_id, "last_min": None, "by_key": {}})
        bucket["by_key"][item["db_key"]] = item["last_min"]
        if item["db_key"] == str(item_id) or bucket["last_min"] is None:
            if item["db_key"] == str(item_id):
                bucket["last_min"] = item["last_min"]
            elif bucket["last_min"] is None:
                bucket["last_min"] = item["last_min"]
        if item.get("latest_day") is not None:
            last_day = item["latest_day"] if last_day is None else max(last_day, item["latest_day"])
    last_ct = _scan_day_ct(last_day) if last_day is not None else None
    # Drop by_key from the public document (keep last_min only) to stay small and schema-simple.
    slim = {k: {"item_id": v["item_id"], "last_min": v["last_min"]} for k, v in prices.items()
            if v["last_min"] is not None}
    return {"status": "ok", "realm": AUCTIONATOR_REALM, "items": len(slim),
            "last_seen_ct": last_ct, "history_days": history_days, "prices": slim,
            "_by_key": {k: v["by_key"] for k, v in prices.items()}}  # stripped before schema validate


def _decode_realm(raw):
    if isinstance(raw, dict):
        realm = raw
    elif isinstance(raw, str):
        from .cbor_lite import CborError, decode
        try:
            realm = decode(raw.encode("latin-1"))
        except (CborError, UnicodeEncodeError) as exc:
            raise AddonError(f"PvE Alliance table is not CBOR: {exc}") from exc
        if not isinstance(realm, dict):
            raise AddonError("decoded PvE Alliance table is not a map")
    elif isinstance(raw, (bytes, bytearray)):
        from .cbor_lite import CborError, decode
        try:
            realm = decode(raw)
        except CborError as exc:
            raise AddonError(f"PvE Alliance table is not CBOR: {exc}") from exc
        if not isinstance(realm, dict):
            raise AddonError("decoded PvE Alliance table is not a map")
    else:
        raise AddonError("PvE Alliance table has an unexpected type")
    # Per-item values may still be CBOR strings (older layout).
    out = {}
    from .cbor_lite import CborError, decode
    for key, item in realm.items():
        if key in ("version",):
            continue
        if isinstance(item, (bytes, bytearray, str)) and key != "version":
            blob = item.encode("latin-1") if isinstance(item, str) else item
            try:
                item = decode(blob)
            except (CborError, UnicodeEncodeError):
                continue
        out[key] = item
    return out


def _auctionator_entry(key, entry):
    if not isinstance(entry, dict):
        return None
    db_key = str(key)
    item_id = _item_id_from_dbkey(db_key)
    if item_id is None:
        return None
    last = entry.get("m")
    if not isinstance(last, (int, float)) or isinstance(last, bool) or last <= 0:
        return None
    latest = None
    hist = entry.get("h")
    if isinstance(hist, dict):
        days = [int(d) for d in hist if str(d).isdigit()]
        if days:
            latest = max(days)
    return {"db_key": db_key, "item_id": item_id, "last_min": int(last), "latest_day": latest}


def _item_id_from_dbkey(key: str):
    if key.isdigit():
        return int(key)
    m = re.match(r"^gr:(\d+):", key)
    if m:
        return int(m.group(1))
    return None  # pets (p:) and other keys are ignored for item-id lookups


def _scan_day_ct(day: int) -> str:
    return (SCAN_DAY_0 + timedelta(days=int(day))).strftime("%Y-%m-%d %H:%M CT")


# --------------------------------------------------------------------------- build

def _blank_char(name, surname, missing):
    return {
        "slug": slug_of(name, surname),
        "name": name,
        "surname": surname,
        "flb": {"status": "missing", "spec": None, "off_specs": [], "wish": [],
                "planned_main": None, "planned_off_specs": [], "mismatch": False},
        "questie": {"status": "missing", "complete": None, "journey": None},
        "wayscribe": {"status": "missing", "legacy_done": None, "mounts": None},
        "craftmans": {"status": "missing", "writs": None, "standing": None, "diplomat": None},
        "polestar": {"status": "missing", "recent_guides": [], "started": None, "last_guide": None},
        "missing": dict(missing),
    }


def _with_plan(flb, slug):
    plan = PLANNED_FLB.get(slug)
    if not flb:
        flb = {"status": "missing", "spec": None, "off_specs": [], "wish": []}
    flb = dict(flb)
    flb["planned_main"] = plan["main"] if plan else None
    flb["planned_off_specs"] = list(plan["off_specs"]) if plan else []
    if plan and flb.get("status") == "ok":
        got_main = (flb.get("spec") or "").lower()
        got_off = {e["spec"] for e in flb.get("off_specs") or []}
        flb["mismatch"] = (got_main != plan["main"]) or any(s not in got_off for s in plan["off_specs"])
    else:
        flb["mismatch"] = False
    return flb


def build(report_date, input_dir, tracked_characters_path=None, roster=None, planned=None, retired=None):
    warnings = []
    load_addon_config(planned=planned, retired=retired)
    if roster is None:
        roster = load_characters(tracked_characters_path)
    index = roster_index(roster)
    status, reason, sources, docs = _account_docs(input_dir, warnings)
    char_docs, char_sources = ({}, [])
    if status == "ok":
        char_docs, char_sources = _char_docs(input_dir, roster, warnings)
        sources = list(sources) + char_sources
        if not sources:
            status = "no_data"
            reason = "No addon SavedVariables found."
    flb = parse_flb(docs.get("ForeverLevelingBiS"), index, warnings)
    questie = parse_questie(docs.get("Questie"), index, warnings)
    craftmans = parse_craftmans(docs.get("CraftmansHelper"), index, warnings)
    auctionator = parse_auctionator(docs.get("Auctionator"), warnings)
    hidden = auctionator.pop("_by_key", None)
    characters = []
    for name, surname in roster:
        if is_retired(name, surname):
            continue
        slug = slug_of(name, surname)
        missing = {}
        row = _blank_char(name, surname, missing)
        if flb.get(slug):
            row["flb"] = _with_plan(flb[slug], slug)
        else:
            row["flb"] = _with_plan({"status": "missing", "spec": None, "off_specs": [], "wish": []}, slug)
            if "ForeverLevelingBiS" not in docs:
                row["missing"]["flb"] = "ForeverLevelingBiS.lua not found or unreadable."
            else:
                row["missing"]["flb"] = "No ForeverLevelingBiS row for this character."
        if questie.get(slug):
            row["questie"] = questie[slug]
        else:
            row["missing"]["questie"] = "No Questie row for this character." if "Questie" in docs else "Questie.lua not found or unreadable."
        if craftmans.get(slug):
            row["craftmans"] = craftmans[slug]
        else:
            row["missing"]["craftmans"] = ("No Craftman's Helper row for this character." if "CraftmansHelper" in docs
                                           else "CraftmansHelper.lua not found or unreadable.")
        ws = parse_wayscribe((char_docs.get(slug) or {}).get("Wayscribe"), warnings, display(surname))
        if ws:
            row["wayscribe"] = ws
        else:
            row["missing"]["wayscribe"] = "No Wayscribe character save."
        ps = parse_polestar_char((char_docs.get(slug) or {}).get("Polestar"), warnings, display(surname))
        if ps:
            row["polestar"] = ps
        else:
            row["missing"]["polestar"] = "No Polestar character save."
        characters.append(row)
    # Public auctionator block (no raw by_key)
    public_ah = {k: auctionator[k] for k in ("status", "realm", "items", "last_seen_ct", "history_days", "prices")
                 if k in auctionator}
    doc = {
        "format": FORMAT,
        "schema_version": VERSION,
        "date": report_date,
        "timezone": "America/Chicago",
        "pc_status": status,
        "pc_reason": reason,
        "sources": sources,
        "characters": characters,
        "auctionator": public_ah,
        "warnings": warnings,
    }
    if hidden is not None:
        doc["_auctionator_keys"] = hidden  # stripped in dumps()
    return doc


def dumps(doc) -> str:
    out = {k: v for k, v in doc.items() if not k.startswith("_")}
    validate_or_raise(out, SCHEMA)
    return json.dumps(out, indent=2, sort_keys=True) + "\n"


def write(doc, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{doc['date']}.json")
    text = dumps(doc)
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            if fh.read() == text:
                return path, False
    fd, tmp = tempfile.mkstemp(dir=out_dir, prefix=f".{doc['date']}.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
    return path, True


def load_doc(path, report_date):
    from .daily_snapshot import check_input_path
    check_input_path(path, "--pc-json")
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as exc:
        raise SchemaError(f"--pc-json unreadable: {_safe_error(exc)}") from exc
    if not isinstance(doc, dict) or (doc.get("format"), doc.get("schema_version")) != (FORMAT, VERSION):
        raise SchemaError(f"{os.path.basename(path)}: not {FORMAT} v{VERSION}")
    if doc.get("date") != report_date:
        raise SchemaError(f"--pc-json is for {doc.get('date')}, not {report_date}")
    validate_or_raise(doc, SCHEMA)
    return doc


# --------------------------------------------------------------------------- daily lines

def _short_guide(guide: str | None) -> str | None:
    if not guide:
        return None
    parts = guide.split("/")
    return parts[-1] if parts else guide


def _counts_from_inventory(inv_doc, slug, item_id):
    if not inv_doc:
        return None
    for row in inv_doc.get("characters") or []:
        if row.get("slug") == slug:
            out = {}
            for place in ("bags", "bank", "mail"):
                p = (row.get("places") or {}).get(place) or {}
                if p.get("status") != "ok" or p.get("items") is None:
                    out[place] = None
                else:
                    out[place] = sum(it["count"] for it in p["items"] if it.get("item_id") == item_id)
            return out
    return None


def _forever_ah_price(prices_doc, item_id):
    if not prices_doc:
        return None
    row = (prices_doc.get("prices") or {}).get(str(item_id))
    if not row:
        return None
    copper = row.get("min_unit")
    return int(copper) if isinstance(copper, (int, float)) else None


_ITEMDB = None
_ITEMDB_TRIED = False


def _item_name(item_id):
    global _ITEMDB, _ITEMDB_TRIED
    if not _ITEMDB_TRIED:
        _ITEMDB_TRIED = True
        try:
            from .itemdb import ItemDB
            _ITEMDB = ItemDB.load()
        except Exception:
            _ITEMDB = None
    rec = _ITEMDB.get(item_id) if _ITEMDB is not None else None
    name = rec.get("name") if isinstance(rec, dict) else None
    return name if name else f"item {item_id}"


def _wish_price_bit(item_id, auctionator, prices_doc):
    fa = _forever_ah_price(prices_doc, item_id)
    aa = None
    if auctionator and auctionator.get("status") == "ok":
        hit = (auctionator.get("prices") or {}).get(str(item_id))
        if hit and hit.get("last_min"):
            aa = int(hit["last_min"])
    ah_day = auctionator.get("last_seen_ct") if auctionator else None
    ah_day = (ah_day or "")[:10] or None
    fa_as_of = None
    if prices_doc and prices_doc.get("as_of"):
        try:
            from .ah_prices import scanned_at_ct
            fa_as_of = scanned_at_ct(prices_doc["as_of"])[:10]
        except Exception:
            fa_as_of = str(prices_doc.get("as_of"))[:10]
    if fa is not None and aa is not None:
        bit = f"AH {money(fa)} (forever-ah{', ' + fa_as_of if fa_as_of else ''})"
        if fa and abs(aa - fa) / fa >= 0.25:
            bit += f"; Auctionator {money(aa)}" + (f" on {ah_day}" if ah_day else "")
        return bit
    if fa is not None:
        return f"AH {money(fa)} (forever-ah{', ' + fa_as_of if fa_as_of else ''})"
    if aa is not None:
        return "Auctionator " + money(aa) + (f" on {ah_day}" if ah_day else "") + " (no forever-ah)"
    return "AH ?"


def lines(doc, inventory_doc=None, prices_doc=None):
    """Short, scannable daily-report lines. Waypoint's own gear weights stay an estimate."""
    out = []
    ah = doc.get("auctionator") or {}
    if ah.get("status") == "ok":
        when = (ah.get("last_seen_ct") or "")[:10] or "unknown day"
        out.append(f"Auctionator: {ah.get('realm')} {ah.get('history_days')}-day history, "
                   f"{ah.get('items')} items, last day {when} CT (cross-check / fallback to forever-ah).")
    elif ah.get("status") and ah["status"] != "missing":
        out.append(f"Auctionator: not used ({ah['status']}).")
    for r in doc.get("characters") or []:
        name = display(r["surname"])
        bits = []
        flb = r.get("flb") or {}
        if flb.get("status") == "ok":
            spec = (flb.get("spec") or "unset").capitalize()
            offs = ", ".join(s["spec"].capitalize() for s in flb.get("off_specs") or []) or "none"
            bit = f"FLB {spec}, off-spec {offs}"
            if flb.get("planned_main") and flb.get("mismatch"):
                bit += f" (planned {flb['planned_main'].capitalize()} main"
                if flb.get("planned_off_specs"):
                    bit += " + " + " + ".join(s.capitalize() for s in flb["planned_off_specs"]) + " off-spec"
                bit += "; FLB does not blend 30/0/21)"
            elif flb.get("planned_main"):
                bit += " (matches plan; FLB still uses full-spec weights, not a 30/0/21 blend)"
            bits.append(bit)
            wish = flb.get("wish") or []
            if wish:
                parts = []
                for item in wish[:MAX_WISH_LINE]:
                    iid = item["item_id"]
                    label = _item_name(iid)
                    counts = _counts_from_inventory(inventory_doc, r["slug"], iid)
                    if counts:
                        def fmt(place, n):
                            return f"{n} {place}" if n is not None else f"{place} ?"
                        have = ", ".join(fmt(p, counts[p]) for p in ("bags", "bank", "mail"))
                    else:
                        have = "counts unknown"
                    parts.append(f"{label} ({have}, {_wish_price_bit(iid, ah, prices_doc)})")
                extra = f" +{len(wish) - MAX_WISH_LINE} more" if len(wish) > MAX_WISH_LINE else ""
                bits.append("wish: " + "; ".join(parts) + extra)
            else:
                bits.append("wish list empty")
        q = r.get("questie") or {}
        if q.get("status") == "ok":
            bits.append(f"Questie {q.get('complete') or 0} complete")
        w = r.get("wayscribe") or {}
        if w.get("status") == "ok":
            n_leg = w.get("legacy_done") or 0
            n_mt = w.get("mounts") or 0
            bits.append(f"Wayscribe {n_leg} Legacy done, {n_mt} mount" + ("" if n_mt == 1 else "s"))
        c = r.get("craftmans") or {}
        if c.get("status") == "ok":
            st = c.get("standing") or {}
            favor = ""
            if st.get("name"):
                favor = f", Merchant's Favor {st['name']}"
                if st.get("value") is not None and st.get("max"):
                    favor += f" {st['value']}/{st['max']}"
                    if st.get("next"):
                        favor += f" to {st['next']}"
            bits.append(f"writs {c.get('writs') or 0} held{favor}")
        p = r.get("polestar") or {}
        if p.get("status") == "ok" and p.get("last_guide"):
            bits.append(f"guide {_short_guide(p['last_guide'])}")
        if bits:
            out.append(f"{name}: " + " · ".join(bits))
        elif r.get("missing"):
            out.append(f"{name}: no addon rows yet")
    if any((flb := (r.get("flb") or {})).get("status") == "ok" for r in doc.get("characters") or []):
        out.append("Gear scores: Waypoint hybrid weights are estimates. In-game arrows follow FLB's picked spec.")
    for w in doc.get("warnings") or []:
        out.append("Note: " + w["text"])
    return out


# --------------------------------------------------------------------------- CLI

def _errors():
    from .daily_snapshot import InputRefused
    return (InputRefused, SavedVariablesError, SchemaError, TrackedConfigError, OSError, ValueError, AddonError)


def pc_main(argv=None):
    """Read-only PC entry: JSON to stdout, writes nothing."""
    from .daily_snapshot import _emit, _iso_date, _today_ct
    ap = argparse.ArgumentParser(prog="waypoint-pc --addons",
                                 description="Waypoint addon integrations, read-only, JSON to stdout.")
    ap.add_argument("--addons", action="store_true", required=True)
    ap.add_argument("--date", type=_iso_date, default=_today_ct())
    ap.add_argument("--input", required=True)
    ap.add_argument("--tracked-characters", default=None)
    args = ap.parse_args(argv)
    try:
        if args.tracked_characters:
            from .daily_snapshot import check_pc_config_file
            check_pc_config_file(args.tracked_characters, "--tracked-characters", "tracked_characters.json")
        doc = build(args.date, args.input, args.tracked_characters)
        text = dumps(doc)
    except _errors() as exc:
        print(f"waypoint-pc --addons: FAILED: {_safe_error(exc)}", file=sys.stderr)
        return 2
    except Exception:
        print("waypoint-pc --addons: FAILED: unexpected error", file=sys.stderr)
        return 2
    data = text.encode("utf-8")
    buf = getattr(sys.stdout, "buffer", None)
    if buf is None:
        sys.stdout.write(text)
    else:
        sys.stdout.flush(); buf.write(data); buf.flush()
    return 0


def main(argv=None):
    from .daily_snapshot import _emit, _iso_date, _today_ct, check_input_path
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.addon_integrations",
                                 description=__doc__.split("\n\n")[0])
    ap.add_argument("--date", type=_iso_date, default=_today_ct())
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--pc-json", help="addon-integrations JSON the PC bundle printed (--addons)")
    src.add_argument("--input", help="WTF/Account/<ACCOUNT> folder or a copy of one")
    ap.add_argument("--out", default=os.environ.get("WAYPOINT_ADDONS_DIR", DEFAULT_OUT))
    ap.add_argument("--tracked-characters", default=None)
    ap.add_argument("--prices", default=os.environ.get("WAYPOINT_AH_PRICES"),
                    help="cached us-111 prices JSON from python3 -m waypoint.ah_prices")
    ap.add_argument("--inventory-json", default=None, help="inventory JSON for wish-list bag/bank/mail counts")
    ap.add_argument("--stdout", action="store_true", help="print JSON, write no file")
    ap.add_argument("--print-lines", action="store_true", help="print the daily-report lines")
    args = ap.parse_args(argv)
    try:
        for flag, v in (("--pc-json", args.pc_json), ("--out", args.out),
                        ("--tracked-characters", args.tracked_characters),
                        ("--prices", args.prices), ("--inventory-json", args.inventory_json)):
            if v:
                check_input_path(v, flag)
        doc = (load_doc(args.pc_json, args.date) if args.pc_json
               else build(args.date, args.input, args.tracked_characters))
        prices_doc = inventory_doc = None
        if args.prices:
            from .ah_prices import load_prices
            prices_doc, _ = load_prices(args.prices)
        if args.inventory_json:
            with open(args.inventory_json, encoding="utf-8") as fh:
                inventory_doc = json.load(fh)
    except _errors() as exc:
        print(f"addon_integrations: FAILED, nothing written: {_safe_error(exc)}", file=sys.stderr)
        return 2
    if args.print_lines:
        sys.stdout.write("\n".join(lines(doc, inventory_doc, prices_doc)) + "\n")
        if args.stdout:
            return 0
    if args.stdout and not args.print_lines:
        _emit({k: v for k, v in json.loads(dumps(doc)).items()})
        return 0
    if not args.stdout:
        path, changed = write(doc, args.out)
        print(f"addon_integrations: {path} ({'written' if changed else 'unchanged'}; "
              f"pc_status={doc['pc_status']}; {len(doc['characters'])} characters)")
    if args.print_lines and not args.stdout:
        pass  # already printed
    return 0


if __name__ == "__main__":
    sys.exit(main())
