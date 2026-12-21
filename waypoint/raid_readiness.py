"""T-008: raid readiness and pace to 60 for the daily report (box only, read-only).

    python3 -m waypoint.raid_readiness [--date YYYY-MM-DD] [--history DIR]
        [--db PATH | --no-db] [--inventory-json FILE | --inventory-dir DIR | --no-inventory]
        [--addons-list FILE [--addons-list-date D]] [--collection FILE [--collection-date D]]
        [--window-days N] [--tracked-characters FILE] [--out DIR] [--stdout] [--print-lines]

Format ``waypoint-raid-readiness`` schema_version 1
(contract/v1/raid-readiness.schema.json), written to <out>/<date>.json
(default /workspace/waypoint/snapshots/raid-readiness/). A separate format, so the
daily snapshot schema and the PC zip are unchanged. Same inputs, same bytes.

Per tracked character:
  onyxia_attunement  always ``unknown`` while Forever quest ids are unverified
                     (scripts/onyxia_attunement.py); never a "0 of 16" count.
  drakefire_amulet   item 16309 (the Onyxia key): present (bags/bank/mail/equipped),
                     absent only when bags and bank were scanned and equipped gear is
                     known, else unknown. From the newest waypoint-inventory file.
  pace               dated level, days left to 2026-12-09 (CT), required levels/day,
                     observed N-day average (window ends on the report date; >= 24 h elapsed;
                     a reading older than the day before is stale), status on_track / behind /
                     insufficient_history / at_cap / past_deadline / no_level.
Level history: daily snapshots in --history (schema_version 3, 4, 5 or 6; dated by each
character's last_seen_ct) and waypoint.db level rows (opened read-only with
mode=ro, never created; the owner's characters, non-summary rows from
savedvariables / pc-snapshot / blizzard-api / armory, dated by taken_at).

dbm: Deadly Boss Mods, DBM Dungeons and DBM Forever & Vanilla, each present /
absent / unknown with an observation date and a named source: a read-only AddOns
folder listing saved on the box (--addons-list; exactly one folder name per
line, and Polestar, EllesmereUI or Questie must be listed) or an Addonwell
collection export (--collection; presence only, since
it lists only Addonwell-managed addons). The newest definite answer wins.
Raid-module coverage is always ``unknown``: presence is not coverage.

Malformed input (a bad snapshot, inventory, list or collection, a missing
--history folder or explicit --db) exits 2 and writes nothing. So does an --out
the report cannot be written to (not a folder, not writable, no usable temp file
name after TEMP_NAME_ATTEMPTS tries): exit 2, a FAILED line, no traceback.
"""
from __future__ import annotations

import argparse
import ast
import errno
import hashlib
import json
import os
import re
import sqlite3
import sys
from datetime import date as _date
from urllib.parse import quote, urlsplit

from . import guarded_fs, path_deny
from .daily_snapshot import InputRefused, check_input_path
from .schema_check import DAILY_FORMAT, SchemaError, validate_or_raise
from .tracked_items import TrackedConfigError, load_characters, load_owner

FORMAT, VERSION, SCHEMA = "waypoint-raid-readiness", 1, "v1/raid-readiness.schema.json"
LIVE_ROOT = "/workspace/waypoint"
DEFAULT_OUT = os.path.join(LIVE_ROOT, "snapshots", "raid-readiness")
DEFAULT_HISTORY = os.path.join(LIVE_ROOT, "snapshots")
DEFAULT_INVENTORY_DIR = os.path.join(LIVE_ROOT, "snapshots", "inventory")
DEFAULT_DB = os.path.join(LIVE_ROOT, "waypoint.db")

RAID_UNLOCK = "2026-12-09"
RAID_UNLOCK_SOURCE = "https://worldofwarcraft.blizzard.com/en-us/news/24303009"
PLANNING_RATE = {"levels_per_day": 0.81, "as_of": "2026-11-23", "source": "docs/roadmap.md"}
MAX_LEVEL = 60
DEFAULT_WINDOW_DAYS = 7
# Snapshot versions whose characters[] keep slug / level / last_seen_ct (v4 = T-007).
HISTORY_VERSIONS = (3, 4, 5, 6)
DB_LEVEL_SOURCES = ("savedvariables", "pc-snapshot", "blizzard-api", "armory")

# Warcraft Forever data, build 1.60.1.71139: neck, unique, bind on pickup, req. 50.
DRAKEFIRE_AMULET = 16309
DRAKEFIRE_URL = "https://warcraftforever.com/items/16309/drakefire-amulet"
_ATTUNEMENT_REASON_FALLBACK = (
    'Forever attunement quest ids are not verified from a cited source (Classic ids plus one co'
    'mmunity id), so a count of matched steps, including 0, is not progress. Practical check: D'
    'rakefire Amulet (item 16309) in bags/bank.')

STALE_DAYS = 1  # newest reading older than the day before the report date -> insufficient_history
MIN_SPAN_MINUTES = 24 * 60  # the >= 1 day rule is elapsed time, not calendar dates
IMPORT_DEDUPE_MINUTES = 48 * 60  # a pc-snapshot DB row this close to a snapshot reading at that level is its import
# One of these must be in an AddOns listing before any DBM package can be "absent"
# (The owner's core addons, WAYPOINT.md / addons.md), so a captured error is never a listing.
ANCHOR_FOLDERS = ("Polestar", "EllesmereUI", "Questie")


def _attunement_reason():
    """The reason text from scripts/onyxia_attunement.py (one source of truth), else a copy."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts",
                        "onyxia_attunement.py")
    path_deny.check_path(path, what="attunement script")  # ahead of the isfile probe (a symlink into a denied folder)
    if guarded_fs.isfile(path, what="attunement script"):  # read, never imported: the module-level UNKNOWN_REASON literal only
        with guarded_fs.open(path, encoding="utf-8", what="attunement script") as fh:
            for node in ast.parse(fh.read()).body:
                if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "UNKNOWN_REASON" for t in node.targets):
                    return ast.literal_eval(node.value)
    return _ATTUNEMENT_REASON_FALLBACK


# Folder names from each package's .pkgmeta / .toc (github.com/DeadlyBossMods, 2026-11-27).
DBM_PACKAGES = (
    {"key": "deadly-boss-mods", "name": "Deadly Boss Mods", "folders": ["DBM-Core"],
     "curseforge": "https://www.curseforge.com/wow/addons/deadly-boss-mods", "curseforge_project_id": 3358},
    {"key": "dbm-dungeons", "name": "DBM Dungeons", "folders": ["DBM-Party-Vanilla", "DBM-Party-Forever"],
     "curseforge": "https://www.curseforge.com/wow/addons/deadly-boss-mods-dbm-dungeons",
     "curseforge_project_id": 314994},
    {"key": "dbm-raids-vanilla", "name": "DBM Forever & Vanilla", "folders": ["DBM-Raids-Vanilla"],
     "curseforge": "https://www.curseforge.com/wow/addons/dbm-vanilla", "curseforge_project_id": 16442},
)
COVERAGE_NOTE = ("Presence is not raid-module coverage. On Dec 8-9 open DBM and check that the "
                 "Forever raids are listed; until then coverage is unknown.")
SOURCE_LABEL = {"pc_addons_folder_list": "PC AddOns folder list", "addonwell_collection": "Addonwell collection"}

MAX_INPUT_BYTES = 4 * 1024 * 1024
ATTUNEMENT_REASON = _attunement_reason()
DATE_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.json$")
DATE_IN_NAME = re.compile(r"(\d{4}-\d{2}-\d{2})")
CT_MINUTE = re.compile(r"^(\d{4}-\d{2}-\d{2}) ([01]\d|2[0-3]):[0-5]\d CT$")
DB_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2}) ([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?$")
FOLDER_TOKEN = re.compile(r"^[!A-Za-z0-9_.\-]+$")


class RaidReadinessError(ValueError):
    """Input that cannot be read exactly: exit 2, nothing written."""


ERRORS = (RaidReadinessError, InputRefused, SchemaError, TrackedConfigError, guarded_fs.CredentialPathDenied)
PATH_FLAGS = (("history", "--history"), ("db", "--db"), ("inventory_json", "--inventory-json"),
              ("inventory_dir", "--inventory-dir"), ("addons_list", "--addons-list"), ("collection", "--collection"),
              ("tracked_characters", "--tracked-characters"), ("out", "--out"))


def _day(value, what):
    try:
        return _date.fromisoformat(value)
    except (TypeError, ValueError):
        raise RaidReadinessError(f"{what}: {value!r} is not a YYYY-MM-DD date") from None


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def slug_of(name, surname):
    """Same rule as daily_snapshot / export_companion slug_of."""
    return f"{name}-{surname}".lower().replace(" ", "-") if surname else (name or "").lower()


def _read_capped(path, what):
    path_deny.check_path(path, what=what)  # ahead of the open, even when the path does not exist
    try:
        with guarded_fs.open(path, "rb", what=what) as fh:
            raw = fh.read(MAX_INPUT_BYTES + 1)
    except OSError as exc:
        raise RaidReadinessError(f"{what} {os.path.basename(path)}: unreadable ({exc.strerror})") from None
    if len(raw) > MAX_INPUT_BYTES:
        raise RaidReadinessError(f"{what} {os.path.basename(path)}: larger than {MAX_INPUT_BYTES} bytes")
    return raw


# --------------------------------------------------------------------------- level history

def _obs(slug, ct, level, source):
    return {"slug": slug, "ct": ct, "date": ct[:10], "level": level, "source": source}


def history_observations(history_dir, report_date, warnings):
    """Dated levels from daily snapshots dated on or before the report date."""
    path_deny.check_path(history_dir, what="--history")  # ahead of check_input_path, whose refusal names the path part
    check_input_path(history_dir, "--history")
    if not guarded_fs.isdir(history_dir, what="--history"):
        raise RaidReadinessError("--history folder not found (a typo must not look like 'no history')")
    obs, read, skipped = [], [], []
    try:
        listed = guarded_fs.listdir(history_dir, what="--history")
    except OSError as exc:
        raise RaidReadinessError(f"--history folder unreadable ({exc.strerror})") from None
    for name in listed:  # every listed path, ahead of the dated-name filter and each file read
        path_deny.check_path(os.path.join(history_dir, name), what="--history")
    for name in sorted(listed):
        m = DATE_FILE.match(name)
        if not m:
            continue
        _day(m.group(1), f"snapshot file name {name}")
        if m.group(1) > report_date:
            continue
        raw = _read_capped(os.path.join(history_dir, name), "snapshot")
        try:
            doc = json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise RaidReadinessError(f"snapshot {name}: not JSON ({exc})") from None
        if not isinstance(doc, dict) or doc.get("format") != DAILY_FORMAT:
            raise RaidReadinessError(f"snapshot {name}: format is not {DAILY_FORMAT}")
        if doc.get("date") != m.group(1):
            raise RaidReadinessError(f"snapshot {name} says date {doc.get('date')!r} (misnamed file)")
        if doc.get("schema_version") not in HISTORY_VERSIONS:
            skipped.append(f"{name} (v{doc.get('schema_version')!r})")
            continue
        if doc.get("pc_status") not in ("ok", "offline", "no_data"):
            raise RaidReadinessError(f"snapshot {name}: pc_status {doc.get('pc_status')!r} is not ok/offline/no_data")
        if doc.get("pc_status") != "ok":
            continue
        chars = doc.get("characters")
        if not isinstance(chars, list):
            raise RaidReadinessError(f"snapshot {name}: characters is not a list")
        for i, c in enumerate(chars):
            where = f"snapshot {name} characters[{i}]"
            if not isinstance(c, dict) or not isinstance(c.get("slug"), str):
                raise RaidReadinessError(f"{where}: no slug")
            level, seen = c.get("level"), c.get("last_seen_ct")
            if level is not None and (not _is_int(level) or not 1 <= level <= MAX_LEVEL):
                raise RaidReadinessError(f"{where}: level {level!r} is not 1..{MAX_LEVEL}")
            if seen is not None:
                sm = CT_MINUTE.match(seen) if isinstance(seen, str) else None
                if not sm:
                    raise RaidReadinessError(f"{where}: last_seen_ct {seen!r} is not 'YYYY-MM-DD HH:MM CT'")
                _day(sm.group(1), f"{where} last_seen_ct")
            if level is None or seen is None or seen[:10] > report_date:
                continue
            obs.append(_obs(c["slug"], seen[:16], level, "daily-snapshot"))
        read.append(name)
    if skipped:
        warnings.append({"code": "history_version_skipped", "text": (
            f"Pace ignores {len(skipped)} snapshot(s) that are not schema_version 3, 4, 5 or 6: "
            + ", ".join(skipped[:6]))[:300]})
    return obs, read


def db_observations(db_path, report_date, warnings, explicit, tracked_characters_path=None):
    """Dated levels from waypoint.db (read-only; the file is never created)."""
    path_deny.check_path(db_path, what="--db")  # ahead of load_owner (placeholder warning) and the existence check
    if tracked_characters_path is not None:  # "" is the working directory, which may be denied
        path_deny.check_path(tracked_characters_path, what="--tracked-characters")
    owner = load_owner(tracked_characters_path)  # from the roster file the call uses
    check_input_path(db_path, "--db")
    if not guarded_fs.isfile(db_path, what="--db"):
        if explicit:
            raise RaidReadinessError(f"--db {os.path.basename(db_path)} not found")
        return [], None
    absolute = os.path.abspath(db_path).replace("\\", "/")
    uri = "file://" + quote(absolute if absolute.startswith("/") else "/" + absolute) + "?mode=ro"  # as Path.as_uri()
    marks = ",".join("?" * len(DB_LEVEL_SOURCES))
    try:
        con = guarded_fs.sqlite_connect(uri, uri=True, what="--db")
        try:
            rows = con.execute(
                "SELECT c.name, c.surname, s.taken_at, s.source, s.level FROM snapshots s "
                "JOIN characters c ON c.id = s.character_id "
                "WHERE c.owner = ? AND COALESCE(c.region, 'us') = 'us' AND s.level IS NOT NULL AND COALESCE(s.is_summary, 0) = 0 "
                f"AND s.source IN ({marks}) ORDER BY s.taken_at, s.id", (owner, *DB_LEVEL_SOURCES)).fetchall()
        finally:
            con.close()
    except sqlite3.Error as exc:
        raise RaidReadinessError(f"--db {os.path.basename(db_path)}: unreadable ({exc})") from None
    obs, bad = [], 0
    for name, surname, taken_at, source, level in rows:
        tm = DB_TIME.match(taken_at) if isinstance(taken_at, str) else None
        if not tm or not _is_int(level) or not 1 <= level <= MAX_LEVEL or not isinstance(name, str):
            bad += 1
            continue
        try:
            _date.fromisoformat(tm.group(1))
        except ValueError:
            bad += 1
            continue
        if taken_at[:10] > report_date:
            continue
        obs.append(_obs(slug_of(name, surname or ""), taken_at[:16], level, f"waypoint.db:{source}"))
    if bad:
        warnings.append({"code": "db_rows_skipped",
                         "text": f"{bad} waypoint.db level row(s) with a bad taken_at or level were not used."})
    return obs, {"file": os.path.basename(db_path), "rows_used": len(obs), "sources": list(DB_LEVEL_SOURCES)}


def _minutes(ct):
    """'YYYY-MM-DD HH:MM' (CT wall clock) -> minutes since 1970-01-01 (naive; a DST hour is ignored)."""
    d = _date.fromisoformat(ct[:10])
    return (d - _date(1970, 1, 1)).days * 1440 + int(ct[11:13]) * 60 + int(ct[14:16])


def dedupe_imports(observations):
    """Drop waypoint.db pc-snapshot rows that are a daily snapshot's own import
    (import_snapshot dates them at the SavedVariables mtime, so they sit near the
    snapshot reading with the same level). A lone import row is kept."""
    snaps = [o for o in observations if o["source"] == "daily-snapshot"]
    out = []
    for o in observations:
        if o["source"] == "waypoint.db:pc-snapshot" and any(
                s["slug"] == o["slug"] and s["level"] == o["level"]
                and abs(_minutes(s["ct"]) - _minutes(o["ct"])) <= IMPORT_DEDUPE_MINUTES for s in snaps):
            continue
        out.append(o)
    return out


def pace(observations, report_date, window_days):
    """Window: [report date - window_days, report date]. Rate: from the earliest reading in
    the window (its day's highest level, so a lagging same-day reading cannot inflate it) to
    the newest reading at the top level, over elapsed time; < 24 h elapsed, or a newest
    reading older than the day before the report date (stale), is insufficient_history."""
    rd = _date.fromisoformat(report_date)
    days_left = max(0, (_date.fromisoformat(RAID_UNLOCK) - rd).days)
    out = {"status": "no_level", "level": None, "level_observed_ct": None, "level_source": None,
           "levels_needed": None, "days_left": days_left, "required_levels_per_day": None,
           "observed": None, "reason": "No dated level in the daily snapshots or waypoint.db."}
    if not observations:
        return out
    level = max(o["level"] for o in observations)  # levels never go down: a lower later reading is stale
    latest = max((o for o in observations if o["level"] == level), key=lambda o: (o["ct"], o["source"]))
    out.update(level=level, level_observed_ct=latest["ct"] + " CT", level_source=latest["source"],
               levels_needed=MAX_LEVEL - level, reason=None)
    start = (rd.toordinal() - window_days)
    in_window = [o for o in observations if _date.fromisoformat(o["date"]).toordinal() >= start]
    stale = (rd - _date.fromisoformat(latest["date"])).days > STALE_DAYS
    rate = None
    if in_window and not stale:
        first = min(in_window, key=lambda o: o["ct"])
        from_level = max(o["level"] for o in in_window if o["date"] == first["date"] and o["ct"] <= latest["ct"])
        span = _minutes(latest["ct"]) - _minutes(first["ct"])
        if span >= MIN_SPAN_MINUTES:
            rate = (level - from_level) * 1440 / span
        out["observed"] = {"window_days": window_days, "from_date": first["date"], "from_level": from_level,
                           "to_date": latest["date"], "to_level": level, "observations": len(in_window),
                           "levels_per_day": None if rate is None else round(rate, 2)}
    else:
        out["observed"] = {"window_days": window_days, "from_date": latest["date"], "from_level": level,
                           "to_date": latest["date"], "to_level": level, "observations": len(in_window) or 1,
                           "levels_per_day": None}
    if level >= MAX_LEVEL:
        out["status"] = "at_cap"
        return out
    if days_left <= 0:
        out["status"] = "past_deadline"
        out["reason"] = f"Raids opened {RAID_UNLOCK}; {MAX_LEVEL - level} level(s) still needed."
        return out
    required = (MAX_LEVEL - level) / days_left
    out["required_levels_per_day"] = round(required, 2)
    if rate is None:
        out["status"] = "insufficient_history"
        out["reason"] = (f"insufficient history: newest dated level is from {latest['date']} (stale)" if stale else
                         f"insufficient history: need two dated levels at least 24 h apart within "
                         f"{window_days} days of {report_date}")
    else:
        out["status"] = "on_track" if rate >= required else "behind"
    return out


# --------------------------------------------------------------------------- Drakefire Amulet

def load_inventory(inventory_path, inventory_dir, report_date, warnings=None):
    """-> (doc or None, file name or None). Explicit file: must load and be dated <= the report.
    Folder: newest usable file; newer dated files it passed over are noted in warnings."""
    from . import inventory as inv_mod
    path = inventory_path
    if path:
        path_deny.check_path(path, what="--inventory-json")
        check_input_path(path, "--inventory-json")
    elif inventory_dir:
        path_deny.check_path(inventory_dir, what="--inventory-dir")
        check_input_path(inventory_dir, "--inventory-dir")
        try:  # every listed path, ahead of latest() and the dated-name filter
            listed = guarded_fs.listdir(inventory_dir, what="--inventory-dir")
        except OSError:
            listed = []
        for name in listed:
            path_deny.check_path(os.path.join(inventory_dir, name), what="--inventory-dir")
        path = inv_mod.latest(inventory_dir, report_date)
        chosen = os.path.basename(path)[:10] if path else ""
        passed = sorted(n for n in listed if DATE_FILE.match(n) and chosen < n[:10] <= report_date)
        if passed and warnings is not None:
            warnings.append({"code": "inventory_newer_skipped", "text": (
                f"Newer inventory file(s) not usable (offline, no_data or invalid), so an older scan is used: "
                + ", ".join(passed[:5]))[:300]})
    if not path:
        return None, None
    try:
        doc = inv_mod.load_doc(path)
    except guarded_fs.CredentialPathDenied:
        raise
    except (OSError, ValueError, SchemaError) as exc:
        raise RaidReadinessError(f"inventory {os.path.basename(path)}: not usable ({str(exc)[:200]})") from None
    if doc["date"] > report_date:
        raise RaidReadinessError(f"inventory {os.path.basename(path)} is dated {doc['date']}, after {report_date}")
    return doc, os.path.basename(path)


def drakefire(row, inv_doc):
    """present / absent / unknown. Absent needs bags + bank scanned, equipped gear known, no
    16309 count disagreement between the two addons and no truncated disagreement list
    (inventory keeps Mastercraft's count even when the other scan is newer)."""
    out = {"item_id": DRAKEFIRE_AMULET, "status": "unknown", "where": None,
           "inventory_date": inv_doc["date"] if inv_doc else None, "scanned_ct": None, "reason": None}
    if inv_doc is None:
        out["reason"] = "No inventory scan (python3 -m waypoint.inventory)."
        return out
    if row is None:
        out["reason"] = f"Character not in the {inv_doc['date']} inventory scan."
        return out
    places = row["places"]
    eq = row.get("equipped")
    out["scanned_ct"] = {p: places[p]["scanned_ct"] if places[p]["status"] == "ok" else None for p in ("bags", "bank")}
    out["scanned_ct"]["equipped"] = eq["scanned_ct"] if eq else None
    where = [p for p in ("bags", "bank", "mail") if places[p]["status"] == "ok"
             and any(i["item_id"] == DRAKEFIRE_AMULET and i["count"] > 0 for i in places[p]["items"])]
    if eq and any(i["item_id"] == DRAKEFIRE_AMULET for i in eq["items"]):
        where.append("equipped")
    doubt = []
    for d in row.get("disagreements") or []:
        if d.get("place") == "equipped":
            if DRAKEFIRE_AMULET in (d.get("mastercraft_item_id"), d.get("ellesmere_item_id")):
                doubt.append("equipped")
            continue
        if d.get("item_id") != DRAKEFIRE_AMULET:
            continue
        newer = {"Mastercraft": d.get("mastercraft"), "EllesmereUIBags_Alts": d.get("ellesmere")}.get(d.get("newer"))
        if newer and d["place"] not in where:
            where.append(d["place"])  # the newer scan has it
        elif not newer:
            doubt.append(d["place"])
    if where:
        order = ("bags", "bank", "mail", "auctions", "equipped")
        out.update(status="present", where=sorted(set(where), key=order.index))
        return out
    missing = [p for p in ("bags", "bank") if places[p]["status"] != "ok"] + ([] if eq else ["equipped gear"])
    if missing:
        out["reason"] = "Not found, but not scanned: " + ", ".join(missing) + "."
    elif doubt:
        out["reason"] = ("Not found, but the two addon scans disagree about it in: "
                         + ", ".join(sorted(set(doubt))) + ".")
    elif row.get("disagreements_truncated"):
        out["reason"] = (f"Not found, but {row['disagreements_truncated']} scan disagreement(s) were truncated "
                         "from the inventory file.")
    else:
        out["status"] = "absent"
    return out


# --------------------------------------------------------------------------- DBM presence

def _observed_date(path, explicit, report_date, flag):
    if explicit:
        d = _day(explicit, f"{flag}-date").isoformat()
    else:
        m = DATE_IN_NAME.search(os.path.basename(path))
        if not m:
            raise RaidReadinessError(f"{flag} {os.path.basename(path)}: no YYYY-MM-DD in the file name; "
                                     f"pass {flag}-date")
        d = _day(m.group(1), f"{flag} file name").isoformat()
    if d > report_date:
        raise RaidReadinessError(f"{flag} {os.path.basename(path)} is dated {d}, after {report_date}")
    return d


def read_addons_list(path, explicit_date, report_date):
    path_deny.check_path(path, what="--addons-list")
    check_input_path(path, "--addons-list")
    observed = _observed_date(path, explicit_date, report_date, "--addons-list")
    raw = _read_capped(path, "--addons-list")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = raw.decode("utf-16")  # PowerShell 5 `>` writes UTF-16
        except UnicodeDecodeError:
            raise RaidReadinessError(f"--addons-list {os.path.basename(path)}: truncated UTF-16 text") from None
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise RaidReadinessError(f"--addons-list {os.path.basename(path)}: not UTF-8 or UTF-16 text") from None
    folders = set()
    for n, line in enumerate(text.splitlines(), 1):
        name = line.strip()
        if not name:
            continue
        if not FOLDER_TOKEN.match(name):
            raise RaidReadinessError(f"--addons-list {os.path.basename(path)} line {n}: not one folder name "
                                     "(save `Get-ChildItem -Directory -Name` output, one name per line)")
        folders.add(name)
    if not folders:
        raise RaidReadinessError(f"--addons-list {os.path.basename(path)}: no folder names")
    if not folders & set(ANCHOR_FOLDERS):
        raise RaidReadinessError(f"--addons-list {os.path.basename(path)}: none of {', '.join(ANCHOR_FOLDERS)} "
                                 "is listed, so this is not a full Forever AddOns listing")
    return {"source": "pc_addons_folder_list", "date": observed, "file": os.path.basename(path),
            "sha256": hashlib.sha256(raw).hexdigest(), "folders": folders}


def read_collection(path, explicit_date, report_date):
    path_deny.check_path(path, what="--collection")
    check_input_path(path, "--collection")
    observed = _observed_date(path, explicit_date, report_date, "--collection")
    raw = _read_capped(path, "--collection")
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except ValueError as exc:
        raise RaidReadinessError(f"--collection {os.path.basename(path)}: not JSON ({exc})") from None
    if (not isinstance(doc, dict) or doc.get("format") != "addonwell-collection"
            or doc.get("schema_version") != 1 or doc.get("game") != "wow-forever"
            or not isinstance(doc.get("addons"), list)):
        raise RaidReadinessError(f"--collection {os.path.basename(path)}: not an addonwell-collection v1 export for wow-forever")
    slugs = set()
    for i, a in enumerate(doc["addons"]):
        if not isinstance(a, dict) or not isinstance(a.get("url", ""), str):
            raise RaidReadinessError(f"--collection {os.path.basename(path)}: addons[{i}] is not an object")
        u = urlsplit(a.get("url") or "")
        m = re.fullmatch(r"/wow/addons/([a-z0-9-]+)/?", u.path)
        if u.scheme == "https" and u.hostname in ("www.curseforge.com", "curseforge.com") and m:
            slugs.add(m.group(1))
    return {"source": "addonwell_collection", "date": observed, "file": os.path.basename(path),
            "sha256": hashlib.sha256(raw).hexdigest(), "slugs": slugs}


def dbm_packages(report_date, folder_list, collection):
    rd = _date.fromisoformat(report_date)
    out = []
    for pkg in DBM_PACKAGES:
        row = dict(pkg, folders=list(pkg["folders"]), status="unknown", observed_date=None, age_days=None,
                   source=None, source_file=None, folders_found=None,
                   detail="No AddOns folder list or Addonwell collection given.")
        answers = []  # (date, rank, fields); rank 0 = folder list (disk truth) wins a same-day tie
        if folder_list:
            found = [f for f in pkg["folders"] if f in folder_list["folders"]]
            answers.append((folder_list["date"], 0, {
                "status": "present" if found else "absent", "source": folder_list["source"],
                "source_file": folder_list["file"], "observed_date": folder_list["date"], "folders_found": found,
                "detail": None if found else f"None of {', '.join(pkg['folders'])} in the AddOns folder."}))
        if collection and pkg["curseforge"].rsplit("/", 1)[1] in collection["slugs"]:
            answers.append((collection["date"], 1, {
                "status": "present", "source": collection["source"], "source_file": collection["file"],
                "observed_date": collection["date"], "folders_found": None,
                "detail": "Listed in the Addonwell collection by CurseForge URL."}))
        if answers:
            answers.sort(key=lambda a: (a[0], -a[1]))
            row.update(answers[-1][2])
        elif collection:
            row.update(source=collection["source"], source_file=collection["file"],
                       observed_date=collection["date"],
                       detail="Not in the Addonwell collection; it lists only Addonwell-managed addons, "
                              "so this is not absence.")
        if row["observed_date"]:
            row["age_days"] = (rd - _date.fromisoformat(row["observed_date"])).days
        out.append(row)
    return out


# --------------------------------------------------------------------------- build / output

def _check_listed(directory, flag):
    """path_deny.check_path on every entry of a folder (a missing or unreadable folder is left to its reader)."""
    try:
        listed = guarded_fs.listdir(directory, what=flag)
    except OSError:
        return
    for name in listed:
        path_deny.check_path(os.path.join(directory, name), what=flag)


def build(report_date, *, characters=None, tracked_characters_path=None, history_dir=DEFAULT_HISTORY,
          db_path=None, db_explicit=True, inventory_path=None, inventory_dir=None, addons_list=None,
          addons_list_date=None, collection=None, collection_date=None, window_days=DEFAULT_WINDOW_DAYS):
    for value, flag in ((history_dir, "--history"), (db_path, "--db"), (inventory_path, "--inventory-json"),
                        (inventory_dir, "--inventory-dir"), (addons_list, "--addons-list"), (collection, "--collection"),
                        (tracked_characters_path, "--tracked-characters")):
        if value is not None:  # ahead of load_owner, so a denial is the only stderr line
            path_deny.check_path(value, what=flag)
    _check_listed(history_dir, "--history")  # listed entries too, ahead of load_owner's placeholder warning
    if inventory_dir and not inventory_path:
        _check_listed(inventory_dir, "--inventory-dir")
    owner = load_owner(tracked_characters_path)  # before any --no-db, DB or inventory branch
    report_date = _day(report_date, "--date").isoformat()
    if not _is_int(window_days) or not 1 <= window_days <= 60:
        raise RaidReadinessError(f"--window-days {window_days!r} is not 1..60")
    if characters is None:
        if tracked_characters_path:
            path_deny.check_path(tracked_characters_path, what="--tracked-characters")
            check_input_path(tracked_characters_path, "--tracked-characters")
        characters = load_characters(tracked_characters_path)
    warnings = []
    obs, history_read = history_observations(history_dir, report_date, warnings)
    db_info = None
    if db_path:
        db_obs, db_info = db_observations(db_path, report_date, warnings, db_explicit, tracked_characters_path)
        obs = dedupe_imports(obs + db_obs)
    inv_doc, inv_file = load_inventory(inventory_path, inventory_dir, report_date, warnings)
    inv_rows = {r["slug"]: r for r in (inv_doc or {}).get("characters", [])}
    folder_list = read_addons_list(addons_list, addons_list_date, report_date) if addons_list else None
    coll = read_collection(collection, collection_date, report_date) if collection else None

    rows = []
    for name, surname in characters:
        slug = slug_of(name, surname)
        rows.append({
            "slug": slug,
            "display_name": f"{name} {surname}",
            "pace": pace([o for o in obs if o["slug"] == slug], report_date, window_days),
            "onyxia_attunement": {"status": "unknown", "reason": ATTUNEMENT_REASON},
            "drakefire_amulet": drakefire(inv_rows.get(slug), inv_doc),
        })
    days_left = max(0, (_date.fromisoformat(RAID_UNLOCK) - _date.fromisoformat(report_date)).days)
    doc = {
        "format": FORMAT,
        "schema_version": VERSION,
        "date": report_date,
        "timezone": "America/Chicago",
        "raid_unlock": {"date": RAID_UNLOCK, "days_left": days_left, "source": RAID_UNLOCK_SOURCE},
        "planning_rate": dict(PLANNING_RATE),
        "drakefire_amulet_source": DRAKEFIRE_URL,
        "characters": rows,
        "dbm": {"raid_module_coverage": "unknown", "coverage_note": COVERAGE_NOTE,
                "packages": dbm_packages(report_date, folder_list, coll)},
        "inputs": {
            "history_files": history_read,
            "db": db_info,
            "inventory_file": inv_file,
            "addons_list": None if not folder_list else {k: folder_list[k] for k in ("file", "date", "sha256")},
            "collection": None if not coll else {k: coll[k] for k in ("file", "date", "sha256")},
        },
        "warnings": warnings,
    }
    validate_or_raise(doc, SCHEMA)
    return doc


def _fmt_rate(v):
    return f"{v:.2f}/day"


def lines(doc):
    ru = doc["raid_unlock"]
    pr = doc["planning_rate"]
    out = [f"Pace to 60 (raids open {ru['date']}, {ru['days_left']} days left; planning rate "
           f"{_fmt_rate(pr['levels_per_day'])} as of {pr['as_of']}):"]
    no_level = []
    for c in doc["characters"]:
        p = c["pace"]
        if p["status"] == "no_level":
            no_level.append(c["display_name"])
            continue
        head = f"- {c['display_name']}: level {p['level']} (seen {p['level_observed_ct']}, {p['level_source']})"
        obs = p["observed"]
        seen = ""
        if obs and obs["levels_per_day"] is not None:
            seen = (f"; observed {_fmt_rate(obs['levels_per_day'])} over {obs['window_days']}-day window "
                    f"({obs['from_level']} on {obs['from_date']} -> {obs['to_level']} on {obs['to_date']})")
        if p["status"] == "at_cap":
            out.append(head + ": at cap.")
        elif p["status"] == "past_deadline":
            out.append(head + f": {p['reason']}")
        elif p["status"] == "insufficient_history":
            out.append(head + f"; {p['levels_needed']} levels in {p['days_left']} days needs "
                       f"{_fmt_rate(p['required_levels_per_day'])}; observed: insufficient history.")
        else:
            out.append(head + f"; {p['levels_needed']} levels in {p['days_left']} days needs "
                       f"{_fmt_rate(p['required_levels_per_day'])}{seen}: {p['status'].replace('_', ' ')}.")
    if no_level:
        out.append("- No dated level (unknown): " + ", ".join(no_level) + ".")
    out.append("Onyxia attunement: unknown for every character (Forever quest ids not verified; "
               "not 'not started').")
    parts = []
    for c in doc["characters"]:
        d = c["drakefire_amulet"]
        scans = ", ".join(f"{k} {v}" for k, v in (d["scanned_ct"] or {}).items() if v)
        scans = f"; scanned {scans}" if scans else ""
        if d["status"] == "present":
            parts.append(f"{c['display_name']} present ({', '.join(d['where'])}{scans})")
        elif d["status"] == "absent":
            parts.append(f"{c['display_name']} absent ({scans[2:]})")
        else:
            parts.append(f"{c['display_name']} unknown ({d['reason'].rstrip('.')}{scans})")
    inv = doc["characters"][0]["drakefire_amulet"]["inventory_date"] if doc["characters"] else None
    out.append(f"Drakefire Amulet ({DRAKEFIRE_AMULET}, Onyxia key; inventory {inv or 'none'}): " + "; ".join(parts) + ".")
    out.append("DBM (presence only; raid-module coverage unknown until DBM is opened on Dec 8-9):")
    for p in doc["dbm"]["packages"]:
        age = {0: "today", 1: "1 day old"}.get(p["age_days"], f"{p['age_days']} days old")
        where = f"{SOURCE_LABEL[p['source']]}, {p['observed_date']} ({age})" if p["source"] else "no source"
        if p["status"] == "unknown" and p["source"]:
            where += " - not in it; it lists only Addonwell-managed addons"
        out.append(f"- {p['name']} ({' / '.join(p['folders'])}): {p['status']} - {where}")
    for w in doc["warnings"]:
        out.append(f"Note: {w['text']}")
    return out


def dumps(doc):
    return json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


TEMP_NAME_ATTEMPTS = 16  # tempfile.mkstemp would try tempfile.TMP_MAX (>= 10000) names; see make_temp_file
TEMP_OPEN_FLAGS = (os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NOINHERIT", 0)
                   | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0))


def make_temp_file(directory: str, prefix: str = "", suffix: str = "") -> tuple[int, str]:
    """(fd, absolute path) of a new empty file in `directory`, as tempfile.mkstemp gives
    (mode 0600 on POSIX, not inherited, binary; prefix and suffix kept), but trying at most
    TEMP_NAME_ATTEMPTS random names. As in mkstemp, a name that exists is retried, and so is
    a PermissionError on Windows while the directory exists and os.access calls it writable
    (the name may be a directory or a file being deleted). os.access ignores ACLs, so in a
    directory whose ACL denies creating files mkstemp tries tempfile.TMP_MAX names; here the
    bound ends it with FileExistsError naming the directory. Every other error is raised at
    once. The same function is in scripts/contract_digest.py, scripts/slice_guard.py and
    waypoint/raid_readiness.py (self-contained files); tests/test_bounded_temp.py keeps the
    three copies identical."""
    for _ in range(TEMP_NAME_ATTEMPTS):
        path = os.path.abspath(os.path.join(directory, f"{prefix}{os.urandom(6).hex()}{suffix}"))
        try:
            return os.open(path, TEMP_OPEN_FLAGS, 0o600), path
        except FileExistsError:
            continue
        except PermissionError:
            if os.name == "nt" and os.path.isdir(directory) and os.access(directory, os.W_OK):
                continue
            raise
    raise FileExistsError(errno.EEXIST, f"no usable temporary file name after {TEMP_NAME_ATTEMPTS} attempts: "
                                        f"{directory} may not be writable")


def write(doc, out_dir):
    path_deny.check_path(out_dir, what="--out")  # a denied output is refused before any folder or temp file is made
    guarded_fs.makedirs(out_dir, exist_ok=True, what="--out")
    path = os.path.join(out_dir, f"{doc['date']}.json")
    data = dumps(doc)
    path_deny.check_path(path, what="--out")  # ahead of the isfile probe (an existing report may be a symlink into a denied place)
    if guarded_fs.isfile(path, what="--out"):
        with guarded_fs.open(path, encoding="utf-8", what="--out") as fh:
            if fh.read() == data:
                return path, False
    fd, tmp = guarded_fs.mkstemp(out_dir, prefix=f".{doc['date']}.", suffix=".tmp", what="--out")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
        os.chmod(tmp, 0o644)
        guarded_fs.replace(tmp, path, what="--out")
    except BaseException:
        if guarded_fs.lexists(tmp, what="--out"):
            guarded_fs.unlink(tmp, what="--out")
        raise
    return path, True


@guarded_fs.exits_2_on_denial("raid_readiness: FAILED")
def main(argv=None):
    from .daily_snapshot import _iso_date, _today_ct
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.raid_readiness", description=__doc__.split("\n\n")[0])
    ap.add_argument("--date", type=_iso_date, default=_today_ct(), help="report date (default: today, CT)")
    ap.add_argument("--history", default=os.environ.get("WAYPOINT_SNAPSHOT_DIR", DEFAULT_HISTORY),
                    help="daily snapshots folder (must exist)")
    db = ap.add_mutually_exclusive_group()
    db.add_argument("--db", default=os.environ.get("WAYPOINT_DB"), help=f"waypoint.db, opened read-only (default: {DEFAULT_DB} if present)")
    db.add_argument("--no-db", action="store_true")
    inv = ap.add_mutually_exclusive_group()
    inv.add_argument("--inventory-json", default=None, help="one waypoint-inventory file")
    inv.add_argument("--inventory-dir", default=os.environ.get("WAYPOINT_INVENTORY_DIR"),
                     help=f"newest ok inventory file on or before --date (default: {DEFAULT_INVENTORY_DIR})")
    inv.add_argument("--no-inventory", action="store_true")
    ap.add_argument("--addons-list", default=None, help="AddOns folder names saved from a read-only PC listing")
    ap.add_argument("--addons-list-date", default=None, help="observation date if the file name has none")
    ap.add_argument("--collection", default=None, help="Addonwell collection export (addonwell-collection v1)")
    ap.add_argument("--collection-date", default=None, help="observation date if the file name has none")
    ap.add_argument("--window-days", type=int, default=DEFAULT_WINDOW_DAYS)
    ap.add_argument("--tracked-characters", default=None)
    ap.add_argument("--out", default=os.environ.get("WAYPOINT_RAID_READINESS_DIR", DEFAULT_OUT))
    ap.add_argument("--stdout", action="store_true", help="print, write no file")
    ap.add_argument("--print-lines", action="store_true", help="print the daily-report lines")
    args = ap.parse_args(argv)
    for attr, flag in PATH_FLAGS:  # is not None: "" is the working directory, which may be denied
        if getattr(args, attr) is not None:
            path_deny.check_path(getattr(args, attr), what=flag)
    try:
        path_deny.check_path(args.out, what="--out")
        check_input_path(args.out, "--out")
        if os.path.realpath(args.out) == os.path.realpath(args.history):
            raise RaidReadinessError("--out is the --history folder; it would overwrite daily snapshots")
        if not args.stdout and isinstance(args.date, str):  # the report file write() checks, ahead of load_owner
            path_deny.check_path(os.path.join(args.out, f"{args.date}.json"), what="--out")
        doc = build(
            args.date, tracked_characters_path=args.tracked_characters, history_dir=args.history,
            db_path=None if args.no_db else (args.db or DEFAULT_DB), db_explicit=bool(args.db),
            inventory_path=args.inventory_json,
            inventory_dir=None if (args.no_inventory or args.inventory_json) else (args.inventory_dir
                                                                                 or DEFAULT_INVENTORY_DIR),
            addons_list=args.addons_list, addons_list_date=args.addons_list_date,
            collection=args.collection, collection_date=args.collection_date, window_days=args.window_days)
    except guarded_fs.CredentialPathDenied:
        raise  # exits_2_on_denial prints the one refusal line
    except ERRORS as exc:
        print(f"raid_readiness: FAILED, nothing written: {str(exc)[:400]}", file=sys.stderr)
        return 2
    if args.print_lines:
        sys.stdout.write("\n".join(lines(doc)) + "\n")
    elif args.stdout:
        sys.stdout.write(dumps(doc))
    if not args.stdout:
        try:
            path, changed = write(doc, args.out)
        except OSError as exc:  # --out unwritable, not a folder, no usable temp name, a failed write
            print(f"raid_readiness: FAILED, nothing written: cannot write the report to --out: {str(exc)[:400]}",
                  file=sys.stderr)
            return 2
        print(f"raid_readiness: {path} ({'written' if changed else 'unchanged'}; {len(doc['characters'])} characters)",
              file=sys.stderr if args.print_lines else sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
