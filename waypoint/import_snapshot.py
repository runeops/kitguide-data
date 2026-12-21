"""T-005: import one day's PC snapshot (snapshots/<date>.json, daily-snapshot v6, or v5 / v4 / v3 for an earlier day) into waypoint.db.

    python3 -m waypoint.import_snapshot --date YYYY-MM-DD [--snapshots DIR] [--db PATH] [--tracked-characters PATH]

In one BEGIN IMMEDIATE transaction (all or nothing):
1. Seed: every roster character (config/tracked_characters.json) with no
   `characters` row is inserted (waypoint.roster; owner the owner, class / race /
   faction from the snapshot when it has them, else from the config's optional
   fields, else NULL; existing rows are never changed). This runs before the import,
   so a character seeded now gets its row on the same run.
2. Import: one `snapshots` row per character with saved data: source
   'pc-snapshot'; taken_at = the latest sources[].modified_ct in the file
   ("YYYY-MM-DD HH:MM CT" -> "YYYY-MM-DD HH:MM:00", CT wall time like the other
   sources), or "<date> 00:00:00" when the file lists no source times; level,
   ilvl, gold_copper, gear_json, professions_json, and every other character
   field (tracked_items, played_seconds, writs, ...) plus {"snapshot": {date,
   schema_version, pc_status, file_sha256}} in extra_json. schema_version is
   the file's own (3 or 4); each is validated against its own schema, and v3
   rows simply have no wayscribe field. Other versions are refused.

Insert-only and idempotent: a row with the same character + taken_at + source
is never written twice (checked in code and again in the INSERT itself) and
nothing is updated or deleted. If that existing row came from the same report
date but a different file sha256, a WARNING goes to stderr (the file changed
after it was imported; it is not re-imported). The same save files under a
later report date are reported as already imported, not a warning.
Not written: a character neither addon saved (sources []), a character with
no `characters` row (not in the roster), and a row owned by a guildmate
(WARNING on stderr). pc_status no_data/offline or an empty characters list
writes no snapshot rows; the seed still runs.
Exit 0 on success (including nothing to write), 2 on any error (bad file,
missing DB, DB locked) with nothing written. The database is never created.
Defaults: --snapshots /workspace/waypoint/snapshots, --db $WAYPOINT_DB or
/workspace/waypoint/waypoint.db. Reads box files only, never the PC.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from datetime import date as _date

from . import guarded_fs as gfs, path_deny, roster, tracked_items
from .daily_compat import READ_SCHEMAS, read_schema
from .schema_check import DAILY_FORMAT, SchemaError, validate_or_raise

LIVE_ROOT = "/workspace/waypoint"
DEFAULT_SNAPSHOTS = os.path.join(LIVE_ROOT, "snapshots")
DEFAULT_DB = os.path.join(LIVE_ROOT, "waypoint.db")
SOURCE = "pc-snapshot"
LOCK_TIMEOUT_S = 5.0
REGION = "us"
COLUMNS = {"level": "level", "ilvl": "ilvl", "gold_copper": "gold_copper", "gear": "gear_json",
           "professions": "professions_json"}


class SnapshotImportError(ValueError):
    """Snapshot file or database unusable; nothing written."""


def _j(v):
    return None if v is None else json.dumps(v, sort_keys=True, ensure_ascii=False)


def load_snapshot(snap_dir: str, day: str) -> tuple[dict, str]:
    name = f"{day}.json"
    try:
        with gfs.open(os.path.join(snap_dir, name), "rb", what="--snapshots") as fh:
            raw = fh.read()
    except OSError as exc:
        raise SnapshotImportError(f"{name}: cannot read ({exc.strerror})") from None
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise SnapshotImportError(f"{name}: not JSON ({exc})") from None
    schema = read_schema(doc)
    if schema is None:
        got = doc.get("schema_version") if isinstance(doc, dict) else None
        raise SnapshotImportError(f"{name}: schema_version {got!r} is not {DAILY_FORMAT} "
                                  f"{' or '.join(f'v{v}' for v in sorted(READ_SCHEMAS))}")
    try:
        validate_or_raise(doc, schema)
    except SchemaError as exc:
        raise SnapshotImportError(f"{name}: {exc}") from None
    if doc["date"] != day:
        raise SnapshotImportError(f"{name}: file says date {doc['date']}, not {day}")
    return doc, hashlib.sha256(raw).hexdigest()


def open_db(path: str):
    name = os.path.basename(path)
    if not gfs.isfile(path, what="--db"):
        raise SnapshotImportError(f"database {name} not found (set --db or WAYPOINT_DB); not creating one")
    try:
        con = gfs.sqlite_connect(f"file:{os.path.abspath(path)}?mode=rw", uri=True, what="--db", timeout=LOCK_TIMEOUT_S,
                              isolation_level=None)  # transactions are explicit (BEGIN IMMEDIATE in main)
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    except sqlite3.Error as exc:
        raise SnapshotImportError(f"database {name}: {exc}") from None
    if not {"characters", "snapshots"} <= tables:
        con.close()
        raise SnapshotImportError(f"database {name}: characters/snapshots tables missing")
    return con


def taken_at(doc: dict) -> str:
    """Latest sources[].modified_ct as 'YYYY-MM-DD HH:MM:00' (CT wall time), else '<date> 00:00:00'."""
    times = sorted(src["modified_ct"][:16] for src in doc["sources"] if src.get("modified_ct"))
    return f"{times[-1]}:00" if times else f"{doc['date']} 00:00:00"


def insert_row(con, values) -> bool:
    """values: (character_id, taken_at, source, level, ilvl, gold_copper, gear_json, professions_json, extra_json).
    The INSERT refuses an existing character + taken_at + source by itself. -> True if written."""
    cur = con.execute(
        "INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,gold_copper,gear_json,talents_json,"
        "professions_json,is_summary,extra_json) SELECT ?,?,?,?,?,?,?,NULL,?,0,? WHERE NOT EXISTS "
        "(SELECT 1 FROM snapshots WHERE character_id=? AND taken_at=? AND source=?)",
        (*values, values[0], values[1], values[2]))
    return cur.rowcount == 1


def _stored_snapshot(extra_json):
    try:
        meta = json.loads(extra_json or "{}").get("snapshot") or {}
    except (ValueError, AttributeError):
        meta = {}
    return meta.get("date"), meta.get("file_sha256")


def run(doc: dict, sha: str, con, names, defaults=None, roster_path=None) -> dict:
    """Seed, then write rows, inside the caller's transaction. -> what happened."""
    day, at = doc["date"], taken_at(doc)
    res = {"taken_at": at, "written": [], "already": [], "earlier": [], "changed": [], "no_data": [], "unknown": [],
           "guildmate": [], "seeded": []}
    details = {(c["name"].lower(), c["surname"].lower()): {k: c[k] for k in ("class", "race", "faction")}
               for c in doc["characters"]}
    res["seeded"] = roster.seed(con, names, details, defaults, roster_path=roster_path)
    if doc["pc_status"] != "ok":
        return res
    for c in doc["characters"]:
        if not c["sources"]:
            res["no_data"].append(c["slug"])
            continue
        row = roster.find(con, c["name"], c["surname"])
        if row is None:
            res["unknown"].append(c["slug"])
            continue
        cid, owner = row
        if owner == "guildmate":
            res["guildmate"].append(c["slug"])
            continue
        old = con.execute("SELECT extra_json FROM snapshots WHERE character_id=? AND taken_at=? AND source=?",
                          (cid, at, SOURCE)).fetchone()
        if old is not None:
            old_day, old_sha = _stored_snapshot(old[0])
            if old_day == day and old_sha != sha:
                res["changed"].append(c["slug"])
            elif old_day != day:
                res["earlier"].append((c["slug"], old_day))
            else:
                res["already"].append(c["slug"])
            continue
        extra = {k: v for k, v in c.items() if k not in COLUMNS}
        extra["snapshot"] = {"date": day, "schema_version": doc["schema_version"],
                             "pc_status": doc["pc_status"], "file_sha256": sha}
        if insert_row(con, (cid, at, SOURCE, c["level"], c["ilvl"], c["gold_copper"], _j(c["gear"]),
                            _j(c["professions"]), _j(extra))):
            res["written"].append(c["slug"])
        else:  # unreachable inside BEGIN IMMEDIATE; kept so a duplicate can never be written
            res["already"].append(c["slug"])
    return res


@gfs.exits_2_on_denial("import_snapshot: FAILED")
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.import_snapshot",
                                 description="Append snapshots/<date>.json (daily-snapshot v6, or v5 / v4 / v3 for an "
                                             "earlier day) to waypoint.db and seed roster characters.")
    ap.add_argument("--date", required=True, help="report date YYYY-MM-DD (America/Chicago)")
    ap.add_argument("--snapshots", default=DEFAULT_SNAPSHOTS, help="folder with <date>.json")
    ap.add_argument("--db", default=None, help="existing waypoint.db (default $WAYPOINT_DB or /workspace/waypoint/waypoint.db)")
    ap.add_argument("--tracked-characters", default=None, help="roster (default config/tracked_characters.json)")
    args = ap.parse_args(argv)
    db = args.db or os.environ.get("WAYPOINT_DB") or DEFAULT_DB
    try:
        from .daily_snapshot import InputRefused, check_input_path
        for flag, path in (("--snapshots", args.snapshots), ("--db", db), ("--tracked-characters", args.tracked_characters)):
            if path is not None:
                path_deny.check_path(path, what=flag)  # ahead of check_input_path, whose refusal names the path part
                check_input_path(path, flag)
        try:
            if _date.fromisoformat(args.date).isoformat() != args.date:
                raise ValueError
        except ValueError:
            raise SnapshotImportError(f"--date must be a real YYYY-MM-DD, got {args.date!r}") from None
        gfs.isdir(args.snapshots, what="--snapshots")
        gfs.isfile(db, what="--db")
        tracked_items.load_owner(args.tracked_characters)  # first: a roster without an owner stops the import before anything else
        names = roster.load(args.tracked_characters)
        defaults = roster.load_details(args.tracked_characters)
        doc, sha = load_snapshot(args.snapshots, args.date)
        con = open_db(db)
    except (SnapshotImportError, InputRefused, tracked_items.TrackedConfigError) as exc:
        print(f"import_snapshot: FAILED, nothing written: {exc}", file=sys.stderr)
        return 2
    try:
        con.execute("BEGIN IMMEDIATE")  # write lock before the duplicate checks
        try:
            res = run(doc, sha, con, names, defaults, args.tracked_characters)
            con.execute("COMMIT")
        except BaseException:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
    except sqlite3.Error as exc:
        print(f"import_snapshot: FAILED, nothing written: database {os.path.basename(db)}: {exc}", file=sys.stderr)
        return 2
    finally:
        con.close()
    if doc["pc_status"] != "ok":
        print(f"import_snapshot: {args.date} pc_status {doc['pc_status']}: no character rows written")
    elif not doc["characters"]:
        print(f"import_snapshot: {args.date} has no characters: no character rows written")
    print(f"import_snapshot: {args.date}: {len(res['written'])} rows written ({SOURCE} @ {res['taken_at']}), "
          f"{len(res['already'])} already imported")
    for slug, old_day in res["earlier"]:
        print(f"import_snapshot: {slug}: same save files already imported from {old_day} ({res['taken_at']}); not written")
    if res["no_data"]:
        print(f"import_snapshot: no saved data, not written: {', '.join(res['no_data'])}")
    if res["unknown"]:
        print(f"import_snapshot: not in characters (not in the roster), not written: {', '.join(res['unknown'])}")
    if res["seeded"]:
        print(f"import_snapshot: seeded characters: {', '.join(res['seeded'])}")
    for slug in res["changed"]:
        print(f"import_snapshot: WARNING: {slug}: {args.date}.json changed since it was imported (sha256 differs); "
              "the stored row was kept, not re-imported", file=sys.stderr)
    for slug in res["guildmate"]:
        print(f"import_snapshot: WARNING: {slug}: that characters row is owned by a guildmate; PC data not written",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
