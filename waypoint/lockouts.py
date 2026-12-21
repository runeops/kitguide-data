"""Raid lockout source probe for weekly_items (T-009).

    python3 -m waypoint.lockouts --raw raw/blizzard-api/<date> [--db PATH]
        [--reset-start "YYYY-MM-DD HH:MM"] [--json]

Reads one daily Blizzard pull folder (summary.json plus each of the owner's
characters' encounters_raids.json, which scripts/blizzard_pull.py already
saves). It makes no network calls and handles no tokens or secrets.
Guildmates are never read.

Per character, the status is one of:
  unavailable  the source cannot say. Reasons: not_fetched, file_missing,
               character_not_found (profile 404: under level 10 or hidden),
               http_<code> (including a 404 on encounters/raids alone), unparseable,
               links_only (HTTP 200 with no `expansions`, which is what
               Forever returns for every character as of 2026-11-27, even
               ones with recorded dungeon kills), malformed (wrong types, an
               empty or partial expansions/instances/modes/encounters tree,
               a kill timestamp outside 2020-2100 or after the pull), and
               reset_schedule_unknown (kills exist but no --reset-start).
  no_lockout   a complete `expansions` tree (at least one encounter) with
               no kill, or no kill on or after --reset-start.
  locked       a kill on or after --reset-start (instance, mode, bosses,
               last kill in CT).
Fail-closed: anything the parser does not recognize is unavailable, never
no_lockout.

--reset-start must be a real, unambiguous CT time (not in the spring-forward
gap or the repeated fall-back hour), and the pull must fall inside that reset
week: reset_start <= pulled_at_ct < reset_start + 7 days, else exit 2.

With --db, one weekly_status row per character is appended (item
'raid_lockouts', reset_week = the --reset-start date or 'unknown',
recorded_at = the pull's pulled_at_ct, detail = sorted JSON). The write is
one BEGIN IMMEDIATE with INSERT ... WHERE NOT EXISTS (character_id, item,
recorded_at, reset_week): a plain re-run appends nothing, and re-running the
same pull with a corrected --reset-start appends the corrected row (the export
takes the newest row). Characters are matched only to owner='the owner', region
'us' rows; a slug with no such row, or more than one, is warned about and
not written (never seeded). The database is never created, and --db goes
through the same credential-path refusal as --raw before sqlite opens it.
Without --db nothing is written.

Exit codes: 0 ok; 2 input failure (folder, summary, slug, --reset-start, or
a credential-looking --raw/--db path); 3 database append failed, nothing
appended.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import urllib.request
import re
import sqlite3
import sys
from zoneinfo import ZoneInfo

from waypoint import guarded_fs as gfs, path_deny
from waypoint.daily_snapshot import InputRefused, check_input_path
from waypoint.tracked_items import TrackedConfigError, load_owner

CT = ZoneInfo("America/Chicago")
ITEM = "raid_lockouts"
WRITER = "waypoint.lockouts"
SOURCE = "blizzard-api encounters/raids"
RAW_DOC = "encounters_raids.json"
STATUSES = ("locked", "unavailable", "no_lockout")
SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")  # used with fullmatch
CT_SECONDS_RE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")  # used with fullmatch
RESET_RE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")
RESET_WEEK = datetime.timedelta(days=7)
MS_MIN = 1_577_836_800_000  # 2020-01-01 UTC
MS_MAX = 4_102_444_800_000  # 2100-01-01 UTC
MAX_FILE_BYTES = 2 * 1024 * 1024
DB_TIMEOUT_S = 10


class LockoutInputError(Exception):
    """Bad --raw folder, summary.json, slug, or --reset-start (exit 2)."""


class DbError(Exception):
    """The database append failed; nothing was appended (exit 3)."""


class _Malformed(Exception):
    pass


def _ct_wall(text, fmt, what):
    """A CT wall-clock string -> aware datetime; refuses times DST skips or repeats."""
    try:
        naive = datetime.datetime.strptime(text, fmt)
    except ValueError:
        raise LockoutInputError(f"{what} {text!r} is not a real date and time") from None
    dt = naive.replace(tzinfo=CT)
    if dt.astimezone(datetime.timezone.utc).astimezone(CT).replace(tzinfo=None) != naive:
        raise LockoutInputError(f"{what} {text!r} does not exist in America/Chicago (DST gap)")
    if dt.utcoffset() != dt.replace(fold=1).utcoffset():
        raise LockoutInputError(f"{what} {text!r} is ambiguous in America/Chicago (repeated DST hour)")
    return dt


def parse_reset_start(text: str) -> datetime.datetime:
    """'YYYY-MM-DD HH:MM' in America/Chicago -> aware datetime."""
    if not isinstance(text, str) or not RESET_RE.fullmatch(text):
        raise LockoutInputError('--reset-start must be "YYYY-MM-DD HH:MM" (America/Chicago)')
    return _ct_wall(text, "%Y-%m-%d %H:%M", "--reset-start")


def parse_observed(text) -> datetime.datetime:
    """summary.json pulled_at_ct 'YYYY-MM-DD HH:MM:SS' (CT) -> aware datetime."""
    if not isinstance(text, str) or not CT_SECONDS_RE.fullmatch(text):
        raise LockoutInputError('summary.json pulled_at_ct is not "YYYY-MM-DD HH:MM:SS"')
    try:
        naive = datetime.datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise LockoutInputError(f"summary.json pulled_at_ct {text!r} is not a real date and time") from None
    return naive.replace(tzinfo=CT)  # the pull's own clock; a repeated hour keeps the first (CDT) reading


def _result(status, reason, http_status, lockouts=None, kills_total=None):
    return {"status": status, "reason": reason, "http_status": http_status,
            "lockouts": lockouts or [], "kills_total": kills_total}


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _list(v, what):
    if not isinstance(v, list):
        raise _Malformed(what)
    return v


def _dict(v, what):
    if not isinstance(v, dict):
        raise _Malformed(what)
    return v


def _name(obj, what):
    obj = _dict(obj, what)
    name = obj.get("name")
    if not isinstance(name, str) or not name:
        raise _Malformed(what)
    return name


def _nonempty(v, what):
    if not _list(v, what):
        raise _Malformed(what)
    return v


def _kills(body, max_ms=MS_MAX - 1):
    """-> [(instance, mode, boss, kill_ms)] for every boss with completed_count > 0.
    Every level of the tree must be a present, non-empty list (an empty answer proves
    nothing on Forever), and a kill must fall in 2020..max_ms. Raises _Malformed."""
    out = []
    for exp in _nonempty(body["expansions"], "expansions"):
        for inst in _nonempty(_dict(exp, "expansion").get("instances"), "instances"):
            inst = _dict(inst, "instance")
            iname = _name(inst.get("instance"), "instance name")
            for mode in _nonempty(inst.get("modes"), "modes"):
                mode = _dict(mode, "mode")
                mname = _name(mode.get("difficulty"), "difficulty")
                prog = _dict(mode.get("progress"), "progress")
                for enc in _nonempty(prog.get("encounters"), "encounters"):
                    enc = _dict(enc, "encounter")
                    boss = _name(enc.get("encounter"), "encounter name")
                    count = enc.get("completed_count")
                    if not _int(count) or count < 0:
                        raise _Malformed("completed_count")
                    if count == 0:
                        continue
                    ts = enc.get("last_kill_timestamp")
                    if not _int(ts) or not MS_MIN <= ts <= max_ms:
                        raise _Malformed("last_kill_timestamp")
                    out.append((iname, mname, boss, ts))
    return out


def _ct(ms):
    return datetime.datetime.fromtimestamp(ms / 1000, tz=CT).strftime("%Y-%m-%d %H:%M")


def _group(kills):
    groups = {}
    for iname, mname, boss, ts in kills:
        groups.setdefault((iname, mname), []).append((ts, boss))
    return [{"instance": i, "mode": m,
             "encounters": [{"name": b, "last_kill_ct": _ct(t)} for t, b in sorted(v)]}
            for (i, m), v in sorted(groups.items())]


def classify(http_status, body, reset_start=None, observed_at=None) -> dict:
    """One character's encounters/raids response -> {status, reason, http_status, lockouts, kills_total}.
    observed_at (aware): a kill after it is malformed. A 404 here is the sub-document's
    (http_404); probe_raw labels a profile 404 character_not_found."""
    if http_status is None:
        return _result("unavailable", "not_fetched", None)
    if http_status != 200:
        return _result("unavailable", f"http_{http_status}", http_status)
    if not isinstance(body, dict):
        return _result("unavailable", "unparseable", 200)
    if "expansions" not in body:
        return _result("unavailable", "links_only", 200)
    max_ms = MS_MAX - 1 if observed_at is None else min(MS_MAX - 1, int(observed_at.timestamp() * 1000))
    try:
        kills = _kills(body, max_ms)
    except _Malformed:
        return _result("unavailable", "malformed", 200)
    if not kills:
        return _result("no_lockout", "no_kills_recorded", 200, kills_total=0)
    if reset_start is None:
        return _result("unavailable", "reset_schedule_unknown", 200, _group(kills), len(kills))
    cutoff = int(reset_start.timestamp() * 1000)
    since = [k for k in kills if k[3] >= cutoff]
    if not since:
        return _result("no_lockout", "no_kill_since_reset", 200, kills_total=len(kills))
    return _result("locked", "kill_since_reset", 200, _group(since), len(kills))


def _read_json(path):
    """-> parsed JSON, or raises ValueError/OSError. Reads at most MAX_FILE_BYTES."""
    with gfs.open(path, "rb", what="--raw") as f:
        data = f.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("file too large")
    return json.loads(data.decode("utf-8"))


def _http_status(entry):
    if "why" in entry:  # failed pull: summary 'status' is the HTTP code
        st = entry.get("status")
        return st if _int(st) else 0
    statuses = entry.get("statuses")
    st = statuses.get("encounters/raids") if isinstance(statuses, dict) else None
    return st if _int(st) else None


def probe_raw(raw_dir, reset_start=None) -> dict:
    """Classify every the owner character in one pull folder. Raises LockoutInputError,
    including when the pull is not inside the reset week that starts at reset_start."""
    path_deny.check_path(raw_dir, what="--raw")  # a denied --raw is refused before the roster (Lead ask-yo6sx6)
    owner = load_owner()  # then the roster: before any other input check
    try:
        check_input_path(raw_dir, "--raw")
    except InputRefused as exc:
        raise LockoutInputError(str(exc)) from None
    if not os.path.isdir(raw_dir):
        raise LockoutInputError("--raw folder not found")
    try:
        summary = _read_json(os.path.join(raw_dir, "summary.json"))
    except gfs.CredentialPathDenied:
        raise  # never read as "missing"
    except (OSError, ValueError, UnicodeDecodeError):
        raise LockoutInputError("summary.json missing or unreadable in --raw") from None
    if not isinstance(summary, dict):
        raise LockoutInputError("summary.json is not an object")
    observed = summary.get("pulled_at_ct")
    observed_at = parse_observed(observed)
    if reset_start is not None and not reset_start <= observed_at < reset_start + RESET_WEEK:
        raise LockoutInputError(f"the pull ({observed} CT) is not inside the reset week starting "
                                f"{reset_start.strftime('%Y-%m-%d %H:%M')} CT (start <= pull < start + 7 days)")
    chars = summary.get("characters")
    if not isinstance(chars, dict):
        raise LockoutInputError("summary.json characters is not an object")
    out = []
    for slug in sorted(chars):
        entry = chars[slug]
        if not isinstance(entry, dict):
            raise LockoutInputError("summary.json has a character entry that is not an object")
        if entry.get("owner") != owner:
            continue
        if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
            raise LockoutInputError("summary.json has a character slug that is not a-z0-9 with single hyphens")
        st = _http_status(entry)
        if "why" in entry and st == 404:
            out.append({"slug": slug, **_result("unavailable", "character_not_found", 404)})
            continue
        body = None
        if st == 200:
            path = os.path.join(raw_dir, slug, RAW_DOC)
            if not os.path.isfile(path):
                out.append({"slug": slug, **_result("unavailable", "file_missing", 200)})
                continue
            try:
                body = _read_json(path)
            except gfs.CredentialPathDenied:
                raise  # never read as unparseable
            except (OSError, ValueError, UnicodeDecodeError):
                body = None
        out.append({"slug": slug, **classify(st, body, reset_start, observed_at)})
    return {"observed_at_ct": observed, "source": SOURCE, "writer": WRITER,
            "reset_week": reset_start.strftime("%Y-%m-%d") if reset_start else "unknown",
            "characters": out}


def _db_uri(db_path):
    """Read-write SQLite file: URI of db_path; pathname2url gives ///C:/... on Windows, /... on Linux."""
    return "file:" + urllib.request.pathname2url(os.path.abspath(db_path)) + "?mode=rw"


def _open_db(db_path):
    name = os.path.basename(db_path)
    if not gfs.isfile(db_path, what="--db"):
        raise DbError(f"database {name} not found; not creating one")
    uri = _db_uri(db_path)
    try:
        con = gfs.sqlite_connect(uri, uri=True, what="--db", timeout=DB_TIMEOUT_S, isolation_level=None)
    except sqlite3.Error as exc:
        raise DbError(f"database {name}: {exc}") from None
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(weekly_status)")}
        ccols = {r[1] for r in con.execute("PRAGMA table_info(characters)")}
    except sqlite3.Error as exc:
        con.close()
        raise DbError(f"database {name}: {exc}") from None
    need = {"character_id", "reset_week", "item", "status", "detail", "recorded_at"}
    if not need <= cols or not {"id", "name", "surname", "owner", "region"} <= ccols:
        con.close()
        raise DbError(f"database {name}: weekly_status or characters table missing or incomplete")
    return con


INSERT_SQL = ("INSERT INTO weekly_status(character_id,reset_week,item,status,detail,recorded_at) "
              "SELECT ?,?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM weekly_status "
              "WHERE character_id=? AND item=? AND recorded_at=? AND reset_week=?)")


def detail_json(probe, c) -> str:
    return json.dumps({"writer": WRITER, "source": probe["source"], "observed_at_ct": probe["observed_at_ct"],
                       "reason": c["reason"], "http_status": c["http_status"],
                       "kills_total": c["kills_total"], "lockouts": c["lockouts"]},
                      sort_keys=True, ensure_ascii=False)


def append_db(probe, db_path) -> tuple[int, int, list]:
    """-> (appended, already there, slugs with no unique the owner/us characters row).
    Raises DbError, nothing appended."""
    con = _open_db(db_path)
    added = skipped = 0
    missing = []
    try:
        con.execute("BEGIN IMMEDIATE")
        try:
            ids = {}
            for cid, name, surname in con.execute(
                    "SELECT id, name, surname FROM characters "
                    "WHERE owner=? AND COALESCE(region,'us')='us' ORDER BY id", (load_owner(),)):
                if name and surname:
                    ids.setdefault(f"{name}-{surname}".lower().replace(" ", "-"), []).append(cid)
            for c in probe["characters"]:
                match = ids.get(c["slug"], [])
                if len(match) != 1:
                    missing.append(c["slug"])
                    continue
                cid = match[0]
                cur = con.execute(INSERT_SQL, (cid, probe["reset_week"], ITEM, c["status"], detail_json(probe, c),
                                               probe["observed_at_ct"], cid, ITEM, probe["observed_at_ct"],
                                               probe["reset_week"]))
                if cur.rowcount == 1:
                    added += 1
                else:
                    skipped += 1
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    except sqlite3.Error as exc:
        raise DbError(f"database {os.path.basename(db_path)}: {exc}; nothing appended") from None
    finally:
        con.close()
    return added, skipped, missing


@gfs.exits_2_on_denial("lockouts: FAILED")
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.lockouts", description="Raid lockout source probe (T-009).")
    ap.add_argument("--raw", required=True, help="raw/blizzard-api/<date> folder from the daily pull")
    ap.add_argument("--db", help="append weekly_status rows to this existing database")
    ap.add_argument("--reset-start", help='current weekly reset start, "YYYY-MM-DD HH:MM" America/Chicago')
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    gfs.isdir(args.raw, what="--raw")  # a --raw link into a credential location: refused before the roster
    if args.db is not None:
        path_deny.check_path(args.db, what="--db")  # ahead of check_input_path, whose refusal names the path part
        try:
            check_input_path(args.db, "--db")
        except InputRefused as exc:
            print(f"lockouts: {exc}", file=sys.stderr)
            return 2
        gfs.isfile(args.db, what="--db")  # a --db link into a credential location: refused before the probe
    try:
        reset = parse_reset_start(args.reset_start) if args.reset_start is not None else None
        probe = probe_raw(args.raw, reset)
    except (LockoutInputError, TrackedConfigError) as exc:
        print(f"lockouts: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(probe, indent=1, sort_keys=True, ensure_ascii=False))
    else:
        print(f"lockouts observed {probe['observed_at_ct']} CT, reset week {probe['reset_week']}, source {SOURCE}")
        for c in probe["characters"]:
            print(f"  {c['slug']}: {c['status']} ({c['reason']})")
    if not args.db:
        if not args.json:
            print("not written (no --db)")
        return 0
    try:
        added, skipped, missing = append_db(probe, args.db)
    except DbError as exc:
        print(f"lockouts: {exc}", file=sys.stderr)
        return 3
    for slug in missing:
        print(f"lockouts: {slug} has no single owner us characters row; not written "
              "(a DB pull seeds a missing one)", file=sys.stderr)
    if not args.json:
        print(f"appended {added}, already there {skipped}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
