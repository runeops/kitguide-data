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
name, etc.) exits 2. GUIDs are never output, not even in error text. All reads go through
waypoint.guarded_fs; a denied scanned folder or file is passed over unopened and reported
after the output on ONE stderr JSON line {"skipped": [...]} (no path or name in it).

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
from datetime import date, timedelta

from . import guarded_fs as gfs, path_deny, sv_characters as svc
from .daily_snapshot import _emit_skipped, _guard
from .lua_sv import SavedVariablesError, parse_bytes, read_capped
from .schema_check import SchemaError, validate_or_raise
from .tracked_items import TrackedConfigError, load_characters
from .wayscribe import skipped_entry

FORMAT, VERSION, SCHEMA = "waypoint-addon-integrations", 1, "v1/addon-integrations.schema.json"
LIVE_ROOT = "/workspace/waypoint"
DEFAULT_OUT = os.path.join(LIVE_ROOT, "snapshots", "addons")
# Auctionator.Constants.SCAN_DAY_0 = time({year=2020, month=1, day=1, hour=0}) on the client.
# Day 0 is 2020-01-01; labels are midnight CT, using calendar dates so missing
# tzdata (Windows Python without the zoneinfo database) cannot break import.
SCAN_DAY_0 = date(2020, 1, 1)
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

# Planned FLB settings (not a final spec lock). Rosandale: Elemental main + Resto off-spec.
# Overridden by config/addon_integrations.local.json (box-only, gitignored: the real retired list), else
# config/addon_integrations.json (placeholders), or by build(planned=..., retired=...).
DEFAULT_PLANNED = {
    "arbrook-rosandale": {
        "main": "elemental",
        "off_specs": ["restoration"],
        "label": "Elemental main + Restoration off-spec",
    },
}
DEFAULT_RETIRED = frozenset({("arbrook", "quillmere")})
PLANNED_FLB = dict(DEFAULT_PLANNED)
RETIRED = set(DEFAULT_RETIRED)
ADDON_CONFIG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "config", "addon_integrations.json")
ADDON_CONFIG_BUNDLED = "addon_integrations.json"
_SV = _guard("SavedVariables file")  # scan children: each passed the deny check (_denied) first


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
    doc, guard = None, _guard("addon config")
    for candidate in (path, ADDON_CONFIG[:-len(".json")] + ".local.json", ADDON_CONFIG):  # box-local first
        if candidate and gfs.isfile(candidate, **guard):
            try:
                with gfs.open(candidate, encoding="utf-8", **guard) as fh:
                    doc = json.load(fh)
                break
            except (OSError, ValueError):
                doc = None
    if doc is None:
        try:
            raw = gfs.bundled_data(__package__ or "waypoint", __file__, ADDON_CONFIG_BUNDLED, **guard)
            if raw:
                doc = json.loads(raw.decode("utf-8"))
        except gfs.CredentialPathDenied:  # never swallowed into the defaults
            raise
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
    """'Arbrook Rosandale-', 'Arbrook Rosandale', '-Arbrook Rosandale', 'Arbrook-Rosandale'.

    Exactly two name parts: 'Testa Other Shaman' is not a match for Testa Shaman.
    """
    if not isinstance(key, str):
        return None
    s = key.strip().strip("-")
    if s.count("-") == 1 and " " not in s:
        parts = s.split("-", 1)
    else:
        parts = [p for p in s.replace("-", " ").split() if p]
    if len(parts) != 2:
        return None
    return parts[0], parts[1]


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


def _note(warnings, code, text):
    warnings.append({"code": code, "text": scrub(text)[:300]})


def _under_input(path, input_dir) -> bool:
    root = gfs.resolved(input_dir, **_SV)
    real = gfs.resolved(path, **_SV)
    return real == root or real.startswith(root + os.sep)


def _is_link(path) -> bool:
    return gfs.islink(path, **_SV) or gfs.islink(os.path.normpath(path), **_SV)


def _denied(path, kind, skipped):
    """True if the deny rule refuses path (before any stat: never statted or opened); its entry goes to
    `skipped`. Only for a listed name, or a fixed name in an allowed folder (denied: it is there, a link)."""
    rule = path_deny.rule_for(path)
    if rule and skipped is not None:
        skipped.append(skipped_entry(rule, kind, scan="addon_integrations"))
    return rule is not None


def _sv_file_ok(sv_dir, path, input_dir=None) -> bool:
    """Only a regular file that really sits directly in the expected SavedVariables/ folder.

    The folder itself, and every ancestor up to --input, must not be a symlink
    or junction we can detect, and the resolved path must stay under --input.
    """
    if _is_link(path) or _is_link(sv_dir) or not gfs.isfile(path, **_SV):
        return False
    if os.path.dirname(gfs.resolved(path, **_SV)) != gfs.resolved(sv_dir, **_SV):
        return False
    if input_dir is not None and (not _under_input(path, input_dir) or not _under_input(sv_dir, input_dir)):
        return False
    return True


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


def _pairs(value):
    """Lua table as (key, value) pairs. Lists use 1-based keys (lua_sv dense tables)."""
    if isinstance(value, list):
        return list(enumerate(value, start=1))
    if isinstance(value, dict):
        return list(value.items())
    return []


def money(copper):
    if copper is None:
        return "?"
    g, s, c = copper // 10000, copper // 100 % 100, copper % 100
    return " ".join(p for p in (f"{g}g" if g else "", f"{s}s" if s else "", f"{c}c" if c and not g else "") if p) or "0c"


# --------------------------------------------------------------------------- file reads

def _open_sv(path, addon, warnings, per_character=False):
    """-> (doc or None, source or None). Failures append a warning and return None."""
    try:
        raw = read_capped(path)
        doc = parse_bytes(raw, os.path.basename(path))
        modified = svc.ct_time(int(gfs.getmtime(path, **_SV)))
        if not modified:
            _note(warnings, f"{_code(addon)}_mtime",
                  f"{addon} SavedVariables has no usable modification time; the file was still read.")
            modified = "1970-01-01 00:00 CT"
        src = {
            "addon": addon,
            "file": _source_label(path, per_character=per_character),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
            "modified_ct": modified,
        }
        return doc, src
    except (SavedVariablesError, OSError, ValueError, OverflowError) as exc:
        _note(warnings, f"{_code(addon)}_unreadable",
              f"{addon} SavedVariables unreadable, skipped: {_safe_error(exc)}")
        return None, None


def _code(addon: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", addon.lower()).strip("_")


def _source_label(path: str, per_character=False) -> str:
    """SavedVariables/Name.lua or SavedVariables/Name.lua (per-character). Never a full path."""
    base = os.path.basename(path)
    if not base.endswith(".lua"):
        base = "Unknown.lua"
    suffix = " (per-character)" if per_character else ""
    return f"SavedVariables/{base}{suffix}"


def _account_docs(input_dir, warnings, skipped=None):
    from .daily_snapshot import check_input_path
    g = _guard("--input")
    path_deny.check_path(input_dir, **g)  # first: the refusal never names the component
    check_input_path(input_dir)
    sources, docs = [], {}
    if not gfs.isdir(input_dir, **g) or _is_link(input_dir):
        return "offline", "Input folder not found (--input).", sources, docs
    try:
        gfs.listdir(input_dir, **g)
    except OSError as exc:
        return "offline", f"Input folder unreadable (--input): {_safe_error(exc)}.", sources, docs
    sv_dir = os.path.join(input_dir, "SavedVariables")
    if _denied(sv_dir, "dir", skipped) or not gfs.isdir(sv_dir, **_SV) or _is_link(sv_dir):
        return "ok", None, sources, docs
    try:
        gfs.listdir(sv_dir, **_SV)  # readability probe only (as at base): unlistable, no file is read
    except OSError as exc:
        _note(warnings, "account_sv_unreadable",
              f"Account SavedVariables folder unreadable: {_safe_error(exc)}")
        return "ok", None, sources, docs
    for addon, fname in ACCOUNT_FILES:
        path = os.path.join(sv_dir, fname)
        if _denied(path, "file", skipped) or not _sv_file_ok(sv_dir, path, input_dir):
            continue
        doc, src = _open_sv(path, addon, warnings)
        if src:
            sources.append(src)
            docs[addon] = doc
    return "ok", None, sources, docs


def _char_docs(input_dir, roster, warnings, skipped=None):
    """-> {slug: {addon: doc}} for tracked character folders only. A denied realm folder (after the
    ignore-by-name rules), tracked character folder or file in it is passed over and goes to `skipped`."""
    wanted = {f"{n}-{sn}": slug_of(n, sn) for n, sn in roster if not is_retired(n, sn)}
    found = {}  # (slug, addon) -> (mtime, doc, src)
    if not gfs.isdir(input_dir, **_SV):
        return {}, []
    try:
        realms = sorted(gfs.listdir(input_dir, **_SV))  # name order: `sources` the same on every filesystem
    except OSError as exc:
        _note(warnings, "char_folders_unreadable",
              f"Character folders unreadable: {_safe_error(exc)}")
        return {}, []
    extra_sources = []
    for realm in realms:
        if realm.lower() in FORBIDDEN_DIR or realm.lower().endswith(".wtf"):
            continue
        rpath = os.path.join(input_dir, realm)
        if _denied(rpath, "dir", skipped) or gfs.islink(rpath, **_SV) or not gfs.isdir(rpath, **_SV):
            continue
        try:
            folders = sorted(gfs.listdir(rpath, **_SV))
        except OSError:
            continue
        for folder in folders:
            slug = wanted.get(folder)
            if not slug:
                continue
            cpath = os.path.join(rpath, folder)
            if _denied(cpath, "dir", skipped) or _is_link(cpath) or not gfs.isdir(cpath, **_SV):
                continue
            sv_dir = os.path.join(cpath, "SavedVariables")
            if _denied(sv_dir, "dir", skipped) or _is_link(sv_dir):
                continue
            for addon, fname in CHAR_FILES:
                path = os.path.join(sv_dir, fname)
                if _denied(path, "file", skipped) or not _sv_file_ok(sv_dir, path, input_dir):
                    continue
                doc, src = _open_sv(path, addon, warnings, per_character=True)
                if not src:
                    continue
                try:
                    mtime = gfs.getmtime(path, **_SV)
                except OSError:
                    mtime = 0
                key = (slug, addon)
                prev = found.get(key)
                if prev:
                    _note(warnings, "duplicate_character_folder",
                          f"{folder} had two {addon} saves; kept the newest, never merged.")
                    if mtime <= prev[0]:  # equal mtime: keep the first seen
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
        _note(warnings, "flb_unreadable", f"ForeverLevelingBiS skipped: {_safe_error(exc)}")
        return out
    for key, row in chars.items():
        who = match_key(key, index)
        if not who:
            continue
        if not isinstance(row, dict):
            _note(warnings, "flb_entry_skipped",
                  f"ForeverLevelingBiS entry for {who[0]} {who[1]} skipped (unexpected shape).")
            continue
        wish = []
        for e in _as_list(row.get("wish")):
            if isinstance(e, dict) and e.get("id") is not None:
                try:
                    item = {"item_id": _int(e["id"], "wish.id", 1)}
                except AddonError:
                    continue
                suf = e.get("suffix")
                item["suffix"] = suf if isinstance(suf, str) and 0 < len(suf) <= 80 else None
                wish.append(item)
            elif isinstance(e, (int, float)) and not isinstance(e, bool) and int(e) == e and int(e) >= 1:
                wish.append({"item_id": int(e), "suffix": None})
        offs = []
        for e in _as_list(row.get("offSpecs")):
            if not isinstance(e, dict) or not isinstance(e.get("spec"), str):
                continue
            setup = e.get("setup")
            offs.append({
                "spec": e["spec"].lower()[:40],
                "setup": setup if isinstance(setup, str) and len(setup) <= 80 else None,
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
        _note(warnings, "questie_unreadable", f"Questie skipped: {_safe_error(exc)}")
        return out
    for key, row in chars.items():
        who = match_key(key, index)
        if not who or not isinstance(row, dict):
            continue
        n_complete = sum(1 for k, v in _pairs(row.get("complete"))
                         if v and isinstance(k, (int, float)) and not isinstance(k, bool))
        n_journey = sum(1 for _k, v in _pairs(row.get("journey")) if v)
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
        _note(warnings, "craftmans_unreadable", f"Craftman's Helper skipped: {_safe_error(exc)}")
        return out
    buckets = {}
    for key, row in chars.items():
        who = match_key(key, index)
        if not who or not isinstance(row, dict):
            continue
        buckets.setdefault(slug_of(*who), {}).update(row)
    for slug, row in buckets.items():
        n = sum(1 for _k, v in _pairs(row.get("writs")) if v)
        standing = None
        st = row.get("standing")
        if isinstance(st, dict) and isinstance(st.get("standing"), str):
            name = st["standing"][:40]
            nxt = st["nextName"] if isinstance(st.get("nextName"), str) else None
            standing = {
                "name": name,
                "value": int(st["value"]) if isinstance(st.get("value"), int) and not isinstance(st["value"], bool) else None,
                "max": int(st["max"]) if isinstance(st.get("max"), int) and not isinstance(st["max"], bool) else None,
                "next": nxt[:40] if nxt else None,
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
        _note(warnings, "wayscribe_unreadable",
              f"Wayscribe for {slug} skipped: {_safe_error(exc)}")
        return None
    legacy = state.get("legacy") if isinstance(state.get("legacy"), dict) else {}
    n_legacy = sum(1 for _k, v in _pairs(legacy.get("done") if isinstance(legacy, dict) else None) if v)
    coll = state.get("collections") if isinstance(state.get("collections"), dict) else {}
    n_mounts = sum(1 for k, v in _pairs(coll.get("mounts") if isinstance(coll, dict) else None)
                   if v and not (isinstance(k, str) and k.lower() == "hadmount"))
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
        _note(warnings, "polestar_unreadable",
              f"Polestar guides for {slug} skipped: {_safe_error(exc)}")
        return None
    recent = []
    for g in _as_list(db.get("recentGuides")):
        if isinstance(g, str) and g and len(g) <= 200:
            recent.append(scrub(g))
    started = _pairs(db.get("started"))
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
            raise AddonError("unsupported Auctionator price DB version")
        raw = db.get(AUCTIONATOR_REALM)
        if raw is None:
            _note(warnings, "auctionator_no_realm",
                  f"Auctionator has no {AUCTIONATOR_REALM} price table; not used.")
            empty["status"] = "no_realm"
            return empty
        realm = _decode_realm(raw)
        cfg = doc.get("AUCTIONATOR_CONFIG") if isinstance(doc.get("AUCTIONATOR_CONFIG"), dict) else {}
        days = cfg.get("price_history_days")
        history_days = int(days) if isinstance(days, int) and not isinstance(days, bool) and days > 0 else DEFAULT_HISTORY_DAYS
    except (AddonError, ValueError, TypeError, RecursionError, MemoryError, OverflowError) as exc:
        _note(warnings, "auctionator_unreadable",
              f"Auctionator price DB skipped: {_safe_error(exc)}")
        empty["status"] = "unreadable"
        return empty
    prices, last_day = {}, None
    for key, entry in realm.items():
        if key in ("version",):
            continue
        if isinstance(key, int) and not isinstance(key, bool):
            key = str(key)
        if not isinstance(key, str):
            continue
        item = _auctionator_entry(key, entry)
        if not item:
            continue
        item_id = item["item_id"]
        bucket = prices.setdefault(str(item_id), {"item_id": item_id, "last_min": None, "last_day": None})
        if item["db_key"] == str(item_id):
            bucket["last_min"] = item["last_min"]
            bucket["last_day"] = item.get("latest_day")
        if item.get("latest_day") is not None:
            last_day = item["latest_day"] if last_day is None else max(last_day, item["latest_day"])
    # Keep prices whose last min comes from the plain item-id key (not a suffix variant).
    # Drop quotes older than the configured history window, relative to the newest day.
    slim = {}
    for k, v in prices.items():
        if v["last_min"] is None:
            continue
        if last_day is not None and v["last_day"] is not None and v["last_day"] < last_day - history_days:
            continue
        slim[k] = {"item_id": v["item_id"], "last_min": v["last_min"],
                   "last_seen_ct": _scan_day_ct(v["last_day"]) if v["last_day"] is not None else None}
    last_ct = _scan_day_ct(last_day) if last_day is not None else None
    return {"status": "ok", "realm": AUCTIONATOR_REALM, "items": len(slim),
            "last_seen_ct": last_ct, "history_days": history_days, "prices": slim}


def _decode_realm(raw):
    from .cbor_lite import CborError, decode
    fail = (CborError, UnicodeEncodeError, TypeError, RecursionError, MemoryError, OverflowError, ValueError)
    if isinstance(raw, dict):
        realm = raw
    elif isinstance(raw, str):
        try:
            realm = decode(raw.encode("latin-1"))
        except fail as exc:
            raise AddonError("PvE Alliance table is not CBOR") from exc
        if not isinstance(realm, dict):
            raise AddonError("decoded PvE Alliance table is not a map")
    elif isinstance(raw, (bytes, bytearray)):
        try:
            realm = decode(raw)
        except fail as exc:
            raise AddonError("PvE Alliance table is not CBOR") from exc
        if not isinstance(realm, dict):
            raise AddonError("decoded PvE Alliance table is not a map")
    else:
        raise AddonError("PvE Alliance table has an unexpected type")
    out = {}
    for key, item in realm.items():
        if key in ("version",):
            continue
        if isinstance(item, (bytes, bytearray, str)):
            blob = item.encode("latin-1") if isinstance(item, str) else item
            try:
                item = decode(blob)
            except fail:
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
    if isinstance(last, bool) or not isinstance(last, int) or last <= 0:
        return None
    latest = None
    hist = entry.get("h")
    days = []
    for d, _v in _pairs(hist):
        if isinstance(d, bool):
            continue
        if isinstance(d, int) and d >= 0:
            days.append(d)
        elif isinstance(d, str) and d.isdigit():
            days.append(int(d))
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


def _scan_day_ct(day: int) -> str | None:
    if not isinstance(day, int) or isinstance(day, bool) or day < 0 or day > 40000:
        return None
    return f"{(SCAN_DAY_0 + timedelta(days=day)).isoformat()} 00:00 CT"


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


def build(report_date, input_dir, tracked_characters_path=None, roster=None, planned=None, retired=None, skipped=None):
    warnings = []
    load_addon_config(planned=planned, retired=retired)
    if roster is None:
        roster = load_characters(tracked_characters_path)
    index = roster_index(roster)
    status, reason, sources, docs = _account_docs(input_dir, warnings, skipped)
    char_docs, char_sources = ({}, [])
    if status != "offline":
        char_docs, char_sources = _char_docs(input_dir, roster, warnings, skipped)
        sources = list(sources) + char_sources
        if not sources and status == "ok":
            status = "no_data"
            reason = "No addon SavedVariables found."
        elif sources and status == "ok":
            reason = None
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


def _scrub_tree(value):
    if isinstance(value, str):
        return scrub(value) if _GUID.search(value) else value
    if isinstance(value, list):
        return [_scrub_tree(v) for v in value]
    if isinstance(value, dict):
        return {k: _scrub_tree(v) for k, v in value.items()}
    return value


def dumps(doc) -> str:
    out = {k: v for k, v in doc.items() if not k.startswith("_")}
    out = _scrub_tree(out)
    validate_or_raise(out, SCHEMA)
    text = json.dumps(out, indent=2, sort_keys=True) + "\n"
    if _GUID.search(text):
        text = _GUID.sub("[id]", text)
    return text



def write(doc, out_dir):
    out = _guard("--out")  # every path checked first: a denied --out raises InputDenied, nothing written
    gfs.makedirs(out_dir, exist_ok=True, **out)
    path = os.path.join(out_dir, f"{doc['date']}.json")
    text = dumps(doc)
    if gfs.isfile(path, **out):
        with gfs.open(path, encoding="utf-8", **out) as fh:
            old = fh.read()
        if old == text:
            return path, False
        if doc.get("pc_status") != "ok":
            try:
                if json.loads(old).get("pc_status") == "ok":
                    return path, False  # a later offline rerun never replaces that day's good scan
            except (ValueError, AttributeError):
                pass
    fd, tmp = gfs.mkstemp(out_dir, f".{doc['date']}.", ".tmp", **out)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, 0o644)
        gfs.replace(tmp, path, **out)
    except BaseException:
        try:
            gfs.unlink(tmp, **out)  # created above (checked); no stat first
        except OSError:
            pass
        raise
    return path, True


def load_doc(path, report_date, pc_json=False):
    """pc_json: the --pc-json file the PC printed; a `skipped` key there is dropped unread."""
    from .daily_snapshot import check_input_path
    g = _guard("--pc-json")
    path_deny.check_path(path, **g)  # first: the refusal never names the component
    check_input_path(path, "--pc-json")
    try:
        with gfs.open(path, encoding="utf-8", **g) as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as exc:
        raise SchemaError(f"--pc-json unreadable: {_safe_error(exc)}") from exc
    if not isinstance(doc, dict) or (doc.get("format"), doc.get("schema_version")) != (FORMAT, VERSION):
        raise SchemaError(f"{os.path.basename(path)}: not {FORMAT} v{VERSION}")
    if pc_json:
        doc.pop("skipped", None)  # the PC's stderr line is not a v1 field: never carried, re-emitted or quoted
    if doc.get("date") != report_date:
        raise SchemaError(f"--pc-json is for {doc.get('date')}, not {report_date}")
    validate_or_raise(doc, SCHEMA)
    load_addon_config()
    kept = []
    for c in doc.get("characters") or []:
        if not isinstance(c, dict) or not isinstance(c.get("name"), str) or not isinstance(c.get("surname"), str):
            continue
        if is_retired(c["name"], c["surname"]):
            continue
        kept.append(c)
    doc["characters"] = kept
    ah = doc.get("auctionator") or {}
    if ah.get("status") == "ok" and ah.get("realm") != AUCTIONATOR_REALM:
        ah["status"] = "no_realm"
        ah["prices"] = {}
        ah["items"] = 0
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
    ah_day = None
    if auctionator and auctionator.get("status") == "ok":
        hit = (auctionator.get("prices") or {}).get(str(item_id)) or {}
        ah_day = (hit.get("last_seen_ct") or auctionator.get("last_seen_ct") or "")[:10] or None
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
    if doc.get("pc_status") in ("offline", "no_data") and doc.get("pc_reason"):
        out.append(doc["pc_reason"])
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
            bits.append(f"Questie {q.get('complete') or 0} complete, {q.get('journey') or 0} journey")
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
                favor = f", supply rep {st['name']}"  # the writ faction's standing, not Merchant's Favor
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
    out.append("Gear scores: Waypoint hybrid weights are estimates. In-game arrows follow FLB's picked spec.")
    for w in doc.get("warnings") or []:
        out.append("Note: " + w["text"])
    return out


# --------------------------------------------------------------------------- CLI

def _errors():
    from .daily_snapshot import InputRefused
    return (InputRefused, SavedVariablesError, SchemaError, TrackedConfigError, OSError, ValueError, AddonError)


@gfs.exits_2_on_denial("waypoint-pc --addons: FAILED")
def pc_main(argv=None):
    """Read-only PC entry: JSON to stdout, writes nothing (a denied scan child: one stderr line after it)."""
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
        doc = build(args.date, args.input, args.tracked_characters, skipped=(skipped := []))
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
    _emit_skipped(skipped)
    return 0


@gfs.exits_2_on_denial("addon_integrations: FAILED, nothing written")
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
    skipped = []  # denied scan children: one stderr line after a successful run's output
    try:
        for flag, v in (("--pc-json", args.pc_json), ("--out", args.out),
                        ("--tracked-characters", args.tracked_characters),
                        ("--prices", args.prices), ("--inventory-json", args.inventory_json)):
            if v:
                path_deny.check_path(v, **_guard(flag))  # first: the refusal never names the component
                check_input_path(v, flag)
        doc = (load_doc(args.pc_json, args.date, pc_json=True) if args.pc_json
               else build(args.date, args.input, args.tracked_characters, skipped=skipped))
        prices_doc = inventory_doc = None
        enrich_notes = []
        if args.prices:
            try:
                from .ah_prices import load_prices
                prices_doc, _ = load_prices(args.prices)
            except Exception as exc:
                enrich_notes.append(f"forever-ah prices not used: {_safe_error(exc)}")
                prices_doc = None
        if args.inventory_json:
            try:
                from . import inventory as inv_mod
                inventory_doc = inv_mod.load_doc(args.inventory_json, args.date)
            except Exception as exc:
                enrich_notes.append(f"inventory counts not used: {_safe_error(exc)}")
                inventory_doc = None
    except _errors() as exc:
        print(f"addon_integrations: FAILED, nothing written: {_safe_error(exc)}", file=sys.stderr)
        return 2
    printed = [f"Note: {n}" for n in enrich_notes] + lines(doc, inventory_doc, prices_doc)
    if args.print_lines:
        sys.stdout.write("\n".join(printed) + "\n")
    if args.stdout and not args.print_lines:
        _emit({k: v for k, v in json.loads(dumps(doc)).items()})
    if not args.stdout:
        path, changed = write(doc, args.out)
        print(f"addon_integrations: {path} ({'written' if changed else 'unchanged'}; "
              f"pc_status={doc['pc_status']}; {len(doc['characters'])} characters)",
              file=(sys.stderr if args.print_lines else sys.stdout))
    _emit_skipped(skipped)  # the run's last write
    return 0


if __name__ == "__main__":
    sys.exit(main())
