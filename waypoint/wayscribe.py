"""T-007: per-character Wayscribe journals (played time per session and per CT day, skill-ups).

Read-only. For each tracked character the daily snapshot opens exactly
``<realm>/<Name>-<Surname>/SavedVariables/Wayscribe.lua`` under the
``WTF/Account/<ACCOUNT>`` folder (the PC bundle reads it in place; nothing is
copied or written). The account-level ``SavedVariables/Wayscribe.lua`` (GUID
keyed) is never opened.

Format read: Wayscribe 0.1.1, ``WayscribeCharDB.schema`` 1 (inspected on the PC
2026-11-27; contract/v4/README.md). Any other schema number, or a structure
this module does not recognise, raises ``WayscribeError`` (a
``sv_characters.DataError``: the snapshot exits 2 and writes nothing). Unknown
extra keys and record types are ignored. A missing file is ``None`` (unknown,
never 0).

Read: ``months[YYYYMM].sessions`` ({s, e} epoch seconds),
``months[YYYYMM].days[YYYYMMDD]`` (CT calendar day) ``counters.skill`` /
``counters.weaponSkill`` (skill-ups per skill line, as Wayscribe counts them)
and ``records`` of type DEATH and LEGACY_CHALLENGE. Not read: ``players``
(other players met), ``WayscribeFootstepsDB`` (paths), gear, gold, quests.

Wayscribe does not record Legacy point spends; nothing here infers one.
"""
from __future__ import annotations

import hashlib
import os
from datetime import date as _date, datetime, timedelta, timezone

from . import guarded_fs as gfs, path_deny
from .lua_sv import parse_bytes, read_capped
from .sv_characters import SKILL_LINES, DataError, ct_datetime, ct_time

KNOWN_SCHEMA = 1
KNOWN_VERSION = "0.1.1"  # the version the format was documented from (others with schema 1 are read)
WINDOW_DAYS = 7  # days[] lists CT days report_date-6 .. report_date
FILE = "Wayscribe.lua"
NOTE = ("Wayscribe does not record Legacy point spends. Legacy completions are listed as Wayscribe saved them; "
        "no spend is inferred from completions or journals. Spends stay whatever Nathan reports.")
MISSING_REASON = ("No Wayscribe.lua for this character (addon not installed, or not logged in since): "
                  "played time and skill-ups are unknown, not 0.")
_SKIP_DIRS = {"savedvariables"}


class WayscribeError(DataError):
    """A Wayscribe journal this build does not recognise (schema or structure)."""


# path_deny's rule names the listed name or word it matched, which can be the whole component name.
_RULE_TEXT = (("a path component equals ", "a path component equals a denied name"),
              ("a path component contains ", "a path component contains a denied word"))


def safe_rule(rule: str) -> str:
    """The deny rule without the name or word it matched (for `skipped` and refusals)."""
    if rule == path_deny.UNRESOLVED:
        return rule
    return next((text for prefix, text in _RULE_TEXT if rule.startswith(prefix)), "a path component is denied")


class WayscribeDenied(WayscribeError, gfs.CredentialPathDenied):
    """A refused Wayscribe path (--input listed, or a journal path): the refusal text only."""

    def __init__(self, what, rule, resolved=False):
        super().__init__(what, safe_rule(rule), resolved)


def skipped_entry(rule: str, kind: str, scan: str = "wayscribe") -> dict:
    """One `skipped` entry (Lead ruling 3, 2026-12-05): never a path or a component name."""
    return {"reason": path_deny.CODE, "rule": safe_rule(rule), "kind": kind, "scan": scan}


# --------------------------------------------------------------------------- CT helpers

def _ct_midnight(day: _date) -> int:
    """Epoch of 00:00 CT on `day`, with zoneinfo or the stdlib fallback (CDT -5 / CST -6)."""
    for hours in (5, 6):
        epoch = int(datetime(day.year, day.month, day.day, tzinfo=timezone(timedelta(hours=-hours))).timestamp())
        local = ct_datetime(epoch)
        if (local.date(), local.hour, local.minute) == (day, 0, 0):
            return epoch
    raise WayscribeError(f"no CT midnight found for {day}")  # pragma: no cover - US rules never skip midnight


def _ct_date(epoch) -> _date:
    return ct_datetime(epoch).date()


# --------------------------------------------------------------------------- shape checks

def _map(value, where):
    if isinstance(value, list):
        return {i: v for i, v in enumerate(value, 1)}
    if isinstance(value, dict):
        return value
    raise WayscribeError(f"{where}: expected a table, got {type(value).__name__}")


def _opt_map(table, key, where):
    """A key schema 1 may leave out -> {}; present -> must be a real table (false, 0, a string... raise)."""
    if key not in table:
        return {}
    return _map(table[key], f"{where}.{key}")


# Epoch seconds: anything outside 1970-01-01 .. 2099-12-31 (e.g. milliseconds) is not schema 1.
EPOCH_MIN, EPOCH_MAX = 1, 4102444799


def _epoch(value, where):
    value = _int(value, where)
    if not EPOCH_MIN <= value <= EPOCH_MAX:
        raise WayscribeError(f"{where}: {value} is not an epoch-seconds time (allowed {EPOCH_MIN}..{EPOCH_MAX}; "
                             f"milliseconds?)")
    return value


def _int(value, where, minimum=None):
    if not isinstance(value, int) or isinstance(value, bool):
        raise WayscribeError(f"{where}: expected an integer, got {type(value).__name__}")
    if minimum is not None and value < minimum:
        raise WayscribeError(f"{where}: {value} is below {minimum}")
    return value


def _day_key(key, month, where):
    if not isinstance(key, int) or isinstance(key, bool) or not 10000101 <= key <= 99991231:
        raise WayscribeError(f"{where}: day key {key!r} is not YYYYMMDD")
    try:
        day = _date(key // 10000, key // 100 % 100, key % 100)
    except ValueError:
        raise WayscribeError(f"{where}: day key {key} is not a real date") from None
    if key // 100 != month:
        raise WayscribeError(f"{where}: day {key} is filed under month {month}")
    return day


def _names(state):
    """skill line -> name from state.professions / state.weaponSkills (else Polestar's SKILL_LINES)."""
    out = {}
    for key in ("professions", "weaponSkills"):
        for sid, entry in _opt_map(state, key, "state").items():
            if isinstance(sid, int) and isinstance(entry, dict) and isinstance(entry.get("name"), str):
                out[sid] = entry["name"]
    return out


# --------------------------------------------------------------------------- parse

def parse_journal(doc: dict, report_date: str, full_name: str) -> dict:
    """Parsed Wayscribe.lua -> the characters[].wayscribe block (without `source`).

    Only data dated on or before report_date (CT) is used, so a rerun for an
    earlier date gives the same answer. Raises WayscribeError on an unknown
    schema or structure."""
    who = f"Wayscribe.lua for {full_name}"
    db = doc.get("WayscribeCharDB") if isinstance(doc, dict) else None
    if not isinstance(db, dict):
        raise WayscribeError(f"{who}: no WayscribeCharDB table (not a Wayscribe {KNOWN_VERSION} / schema "
                             f"{KNOWN_SCHEMA} journal)")
    meta = db.get("meta")
    version = meta.get("addonVersion") if isinstance(meta, dict) else None
    schema = db.get("schema")
    if schema != KNOWN_SCHEMA or isinstance(schema, bool):
        raise WayscribeError(f"{who}: schema {schema!r} (addon {version!r}) is not recognised; this build reads "
                             f"Wayscribe schema {KNOWN_SCHEMA} (documented from {KNOWN_VERSION}). Update T-007's "
                             f"parser before trusting this journal.")
    if not isinstance(meta, dict) or not isinstance(version, str) or not version:
        raise WayscribeError(f"{who}: meta.addonVersion missing (schema {KNOWN_SCHEMA} always saves it)")
    if "months" not in db:
        raise WayscribeError(f"{who}: months missing (schema {KNOWN_SCHEMA} always saves it)")
    try:
        return _parse(db, version, report_date)
    except WayscribeError as exc:
        raise WayscribeError(f"{who}: {exc}") from None


def _parse(db, version, report_date):
    report = _date.fromisoformat(report_date)
    end_epoch = _ct_midnight(report + timedelta(days=1))  # sessions are clipped here
    first_day = report - timedelta(days=WINDOW_DAYS - 1)
    names = _names(_opt_map(db, "state", "WayscribeCharDB"))
    sessions, open_starts = [], []
    days = {}  # date -> {"skill": {(kind, id): n}, "deaths": n, "legacy": [...]}
    for month, mdata in sorted(_map(db["months"], "months").items(), key=lambda kv: str(kv[0])):
        where = f"months[{month}]"
        if not isinstance(month, int) or isinstance(month, bool) or not 100001 <= month <= 999912 \
                or not 1 <= month % 100 <= 12:
            raise WayscribeError(f"{where}: month key is not YYYYMM")
        mdata = _map(mdata, where)
        if "sessions" not in mdata and "days" not in mdata:
            raise WayscribeError(f"{where}: neither sessions nor days (keys renamed? schema 1 saves both)")
        for i, s in _opt_map(mdata, "sessions", where).items():
            sw = f"{where}.sessions[{i}]"
            if not isinstance(s, dict):
                raise WayscribeError(f"{sw}: expected a table, got {type(s).__name__}")
            start = _epoch(s.get("s"), f"{sw}.s")
            if s.get("e") is None:
                open_starts.append(start)
                continue
            end = _epoch(s.get("e"), f"{sw}.e")
            if end < start:
                raise WayscribeError(f"{sw}: ends before it starts")
            sessions.append((start, end))
        for key, ddata in _opt_map(mdata, "days", where).items():
            dw = f"{where}.days[{key}]"
            day = _day_key(key, month, dw)
            ddata = _map(ddata, dw)
            counters = _opt_map(ddata, "counters", dw)
            skill = {}
            for ckey, kind in (("skill", "profession"), ("weaponSkill", "weapon")):
                for sid, n in _opt_map(counters, ckey, f"{dw}.counters").items():
                    _int(sid, f"{dw}.counters.{ckey} key", 1)
                    skill[(kind, sid)] = _int(n, f"{dw}.counters.{ckey}[{sid}]", 0)
            deaths, legacy = 0, []
            for j, rec in _opt_map(ddata, "records", dw).items():
                rw = f"{dw}.records[{j}]"
                if not isinstance(rec, dict) or not isinstance(rec.get("type"), str):
                    raise WayscribeError(f"{rw}: expected a record table with a type")
                if rec["type"] == "DEATH":
                    deaths += 1
                elif rec["type"] == "LEGACY_CHALLENGE":
                    data = _map(rec.get("data"), f"{rw}.data")
                    name = data.get("name")
                    legacy.append({"challenge": _int(data.get("challenge"), f"{rw}.data.challenge", 1),
                                   "name": name if isinstance(name, str) and name else None,
                                   "backfilled": rec.get("bf") is True})
            if day in days:
                raise WayscribeError(f"{dw}: day saved twice")
            days[day] = {"skill": skill, "deaths": deaths, "legacy": legacy}

    sessions.sort()
    counted = [(s, e) for s, e in sessions if s < end_epoch]
    played = {}  # date -> seconds
    per_day_sessions = {}
    for s, e in counted:
        e_clip = min(e, end_epoch)
        cur = s
        while cur < e_clip or (cur == s and s == e_clip):
            d = _ct_date(cur)
            nxt = min(_ct_midnight(d + timedelta(days=1)), e_clip)
            played[d] = played.get(d, 0) + (nxt - cur)
            per_day_sessions.setdefault(d, []).append({  # clipped like the totals: nothing past the report date
                "start_ct": ct_time(s), "end_ct": ct_time(e_clip), "seconds": e_clip - s, "seconds_this_day": nxt - cur})
            if nxt == cur:
                break
            cur = nxt
    opens = [s for s in open_starts if s < end_epoch]
    open_by_day = {}
    for s in opens:
        open_by_day[_ct_date(s)] = open_by_day.get(_ct_date(s), 0) + 1

    def skill_rows(skill):
        rows = [{"skill_line": sid, "name": names.get(sid) or SKILL_LINES.get(sid), "kind": kind, "count": n}
                for (kind, sid), n in skill.items() if n > 0]
        return sorted(rows, key=lambda r: (r["kind"] != "profession", r["skill_line"]))

    out_days = []
    day_set = {d for d in set(days) | set(played) | set(open_by_day) if first_day <= d <= report}
    for d in sorted(day_set):
        info = days.get(d) or {"skill": {}, "deaths": 0, "legacy": []}
        rows = skill_rows(info["skill"])
        entry = {"date": d.isoformat(), "played_seconds": played.get(d, 0),
                 "sessions": per_day_sessions.get(d, []), "open_sessions": open_by_day.get(d, 0),
                 "skill_ups": rows, "skill_ups_total": sum(r["count"] for r in rows),
                 "deaths": info["deaths"], "legacy_completions": sorted(info["legacy"], key=lambda x: x["challenge"])}
        if entry["played_seconds"] or entry["sessions"] or entry["open_sessions"] or rows or entry["deaths"] \
                or entry["legacy_completions"]:
            out_days.append(entry)
    totals = {
        "through": report.isoformat(),
        "sessions": len(counted),
        "played_seconds": sum(min(e, end_epoch) - s for s, e in counted),
        "open_sessions": len(opens),
        "skill_ups": sum(n for d, info in days.items() if d <= report for n in info["skill"].values()),
        "first_session_ct": ct_time(min([s for s, _ in counted] + opens)) if (counted or opens) else None,
    }
    return {"addon_version": version, "schema": KNOWN_SCHEMA, "legacy_point_spends": None,
            "totals": totals, "days": out_days}


# --------------------------------------------------------------------------- read (in place)

_GUARD = {"what": "Wayscribe journal", "error": WayscribeDenied}


def _is_link(path):
    return gfs.islink(path, **_GUARD)


def _denied(path, kind, skipped):
    """True if the deny rule refuses path (its name, then its resolved full path; nothing is statted or
    opened); it is added to `skipped` with the kind the scan looks for there, and the scan carries on."""
    rule = path_deny.rule_for(path)
    if rule and skipped is not None:
        skipped.append(skipped_entry(rule, kind))
    return rule is not None


def _unseen(path):
    """True only if path's (allowed) parent lists without it: such a child is never checked or reported.
    A parent that cannot be listed cannot tell, so the child is checked by its known path."""
    try:
        names = gfs.listdir(os.path.dirname(path), **_GUARD)
    except OSError:
        return False
    return os.path.normcase(os.path.basename(path)) not in map(os.path.normcase, names)


def find_journals(input_dir, characters, skipped=None):
    """-> {"Name Surname": path or None}. Only <realm>/<Name>-<Surname>/SavedVariables/Wayscribe.lua
    for the given characters; symlinks are never followed. Two realms with one folder: the newest file wins
    (ties: the first realm folder by name). After the ignore-by-name rules, a realm folder, character folder,
    SavedVariables folder or journal the deny rule refuses is appended to `skipped` (a list) and passed over."""
    for n, sn in characters:
        for part in (n, sn):
            if not isinstance(part, str) or not part or "/" in part or "\\" in part or ".." in part:
                raise WayscribeError(f"roster name {part!r}: '/', '\\' and '..' are not allowed in a character "
                                     f"name (it becomes a folder name)")
    wanted = {f"{n}-{sn}": f"{n} {sn}" for n, sn in characters}
    found = {}
    try:
        realms = sorted(gfs.listdir(input_dir, what="--input", error=WayscribeDenied))
    except OSError:
        return {full: None for full in wanted.values()}
    for realm in realms:
        rpath = os.path.join(input_dir, realm)
        if realm.lower() in _SKIP_DIRS or realm.lower().endswith(".wtf") or _denied(rpath, "dir", skipped) \
                or _is_link(rpath) or not gfs.isdir(rpath, **_GUARD):
            continue
        for folder, full in wanted.items():
            cdir = os.path.join(rpath, folder)
            sv = os.path.join(cdir, "SavedVariables")
            path = os.path.join(sv, FILE)
            if any(_unseen(p) or _denied(p, kind, skipped) or _is_link(p) for p, kind in ((cdir, "dir"), (sv, "dir"), (path, "file"))) \
                    or not gfs.isfile(path, **_GUARD):
                continue
            mtime = gfs.getmtime(path, **_GUARD)
            if full not in found or mtime > found[full][0]:
                found[full] = (mtime, path)
    return {full: (found[full][1] if full in found else None) for full in wanted.values()}


def read_for_characters(input_dir, characters, report_date, skipped=None):
    """-> {"Name Surname": block or None}. Raises WayscribeError / SavedVariablesError (exit 2).
    Denied scan children are appended to `skipped` (find_journals)."""
    out = {}
    for full, path in find_journals(input_dir, characters, skipped).items():
        if path is None:
            out[full] = None
            continue
        raw = read_capped(path)  # one read, size-capped: the hash is of exactly the bytes parsed
        try:
            mtime = int(gfs.getmtime(path, **_GUARD))
        except OSError as exc:  # never the path: it holds the account folder name
            raise WayscribeError(f"Wayscribe.lua for {full}: unreadable ({exc.strerror})") from None
        block = parse_journal(parse_bytes(raw, FILE), report_date, full)
        block["source"] = {"file": f"SavedVariables/{FILE}", "sha256": hashlib.sha256(raw).hexdigest(),
                           "bytes": len(raw), "modified_ct": ct_time(mtime)}
        out[full] = block
    return out


def attach(rows, journals):
    """Set characters[].wayscribe (and its missing reason when null) on snapshot rows."""
    for row in rows:
        block = journals.get(f"{row['name']} {row['surname']}")
        row["wayscribe"] = block
        missing = dict(row["missing"])
        if block is None:
            missing["wayscribe"] = MISSING_REASON
        else:
            missing.pop("wayscribe", None)
        row["missing"] = dict(sorted(missing.items()))
    return rows

