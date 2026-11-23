"""T-005: import one day's PC snapshot (snapshots/<date>.json, daily-snapshot v3) into waypoint.db.

    python3 -m waypoint.import_snapshot --date YYYY-MM-DD [--snapshots DIR] [--db PATH]

Appends one `snapshots` row per character with saved data: source 'pc-snapshot',
taken_at '<date> 00:00:00' (the snapshot's America/Chicago report date; the
file has no capture time of its own), level, ilvl, gold_copper, gear_json,
professions_json, and every other character field (tracked_items,
played_seconds, writs, ...) plus {"snapshot": {date, schema_version, pc_status,
file_sha256}} in extra_json. Then seeds Arcanet Galefang and Arcanet Oathforge
in `characters` if missing (waypoint.roster), so the Blizzard pull includes them.

Insert-only and idempotent: a character that already has a row for this
taken_at + source is skipped; nothing is ever updated or deleted. Not written:
a character neither addon saved (sources []) and a character that is not in
`characters` (said on stdout). pc_status no_data/offline or an empty
characters list writes no snapshot rows (the seed still runs).
Exit 0 on success (including nothing to write), 2 on any error with nothing
written. The database must already exist; it is never created here.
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

from . import roster
from .schema_check import DAILY_FORMAT, DAILY_SCHEMA, DAILY_VERSION, SchemaError, validate_or_raise

LIVE_ROOT = "/workspace/waypoint"
DEFAULT_SNAPSHOTS = os.path.join(LIVE_ROOT, "snapshots")
DEFAULT_DB = os.path.join(LIVE_ROOT, "waypoint.db")
SOURCE = "pc-snapshot"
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
        with open(os.path.join(snap_dir, name), "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        raise SnapshotImportError(f"{name}: cannot read ({exc.strerror})") from None
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise SnapshotImportError(f"{name}: not JSON ({exc})") from None
    if not isinstance(doc, dict) or (doc.get("format"), doc.get("schema_version")) != (DAILY_FORMAT, DAILY_VERSION):
        got = doc.get("schema_version") if isinstance(doc, dict) else None
        raise SnapshotImportError(f"{name}: schema_version {got!r} is not {DAILY_FORMAT} v{DAILY_VERSION}")
    try:
        validate_or_raise(doc, DAILY_SCHEMA)
    except SchemaError as exc:
        raise SnapshotImportError(f"{name}: {exc}") from None
    if doc["date"] != day:
        raise SnapshotImportError(f"{name}: file says date {doc['date']}, not {day}")
    return doc, hashlib.sha256(raw).hexdigest()


def open_db(path: str):
    name = os.path.basename(path)
    if not os.path.isfile(path):
        raise SnapshotImportError(f"database {name} not found (set --db or WAYPOINT_DB); not creating one")
    try:
        con = sqlite3.connect(f"file:{os.path.abspath(path)}?mode=rw", uri=True)
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    except sqlite3.Error as exc:
        raise SnapshotImportError(f"database {name}: {exc}") from None
    if not {"characters", "snapshots"} <= tables:
        con.close()
        raise SnapshotImportError(f"database {name}: characters/snapshots tables missing")
    return con


def run(doc: dict, sha: str, con) -> dict:
    """Write rows inside the caller's transaction. -> counts and messages."""
    day = doc["date"]
    taken_at = f"{day} 00:00:00"
    res = {"written": [], "already": [], "no_data": [], "unknown": [], "seeded": []}
    if doc["pc_status"] == "ok":
        for c in doc["characters"]:
            if not c["sources"]:
                res["no_data"].append(c["slug"])
                continue
            row = con.execute("SELECT id FROM characters WHERE name=? AND surname=? AND region=?",
                              (c["name"], c["surname"], REGION)).fetchone()
            if row is None:
                res["unknown"].append(c["slug"])
                continue
            cid = row[0]
            if con.execute("SELECT 1 FROM snapshots WHERE character_id=? AND taken_at=? AND source=?",
                           (cid, taken_at, SOURCE)).fetchone():
                res["already"].append(c["slug"])
                continue
            extra = {k: v for k, v in c.items() if k not in COLUMNS}
            extra["snapshot"] = {"date": day, "schema_version": doc["schema_version"],
                                 "pc_status": doc["pc_status"], "file_sha256": sha}
            con.execute("INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,gold_copper,gear_json,"
                        "talents_json,professions_json,is_summary,extra_json) VALUES(?,?,?,?,?,?,?,?,?,0,?)",
                        (cid, taken_at, SOURCE, c["level"], c["ilvl"], c["gold_copper"], _j(c["gear"]), None,
                         _j(c["professions"]), _j(extra)))
            res["written"].append(c["slug"])
    res["seeded"] = roster.seed(con)
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.import_snapshot",
                                 description="Append snapshots/<date>.json (v3) to waypoint.db and seed new characters.")
    ap.add_argument("--date", required=True, help="report date YYYY-MM-DD (America/Chicago)")
    ap.add_argument("--snapshots", default=DEFAULT_SNAPSHOTS, help="folder with <date>.json")
    ap.add_argument("--db", default=None, help="existing waypoint.db (default $WAYPOINT_DB or /workspace/waypoint/waypoint.db)")
    args = ap.parse_args(argv)
    db = args.db or os.environ.get("WAYPOINT_DB") or DEFAULT_DB
    try:
        from .daily_snapshot import InputRefused, check_input_path
        for flag, path in (("--snapshots", args.snapshots), ("--db", db)):
            check_input_path(path, flag)
        try:
            if _date.fromisoformat(args.date).isoformat() != args.date:
                raise ValueError
        except ValueError:
            raise SnapshotImportError(f"--date must be a real YYYY-MM-DD, got {args.date!r}") from None
        doc, sha = load_snapshot(args.snapshots, args.date)
        con = open_db(db)
    except (SnapshotImportError, InputRefused) as exc:
        print(f"import_snapshot: FAILED, nothing written: {exc}", file=sys.stderr)
        return 2
    try:
        with con:  # one transaction: every row and seed, or none
            res = run(doc, sha, con)
    except sqlite3.Error as exc:
        print(f"import_snapshot: FAILED, nothing written: database {os.path.basename(db)}: {exc}", file=sys.stderr)
        return 2
    finally:
        con.close()
    if doc["pc_status"] != "ok":
        print(f"import_snapshot: {args.date} pc_status {doc['pc_status']}: no character rows written")
    elif not doc["characters"]:
        print(f"import_snapshot: {args.date} has no characters: no character rows written")
    print(f"import_snapshot: {args.date}: {len(res['written'])} rows written ({SOURCE} @ {args.date} 00:00:00), "
          f"{len(res['already'])} already imported")
    if res["no_data"]:
        print(f"import_snapshot: no saved data, not written: {', '.join(res['no_data'])}")
    if res["unknown"]:
        print(f"import_snapshot: not in characters, not written: {', '.join(res['unknown'])}")
    if res["seeded"]:
        print(f"import_snapshot: seeded characters: {', '.join(res['seeded'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
