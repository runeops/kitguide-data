"""skills/v1 App exchange file (contract/v1/profession-skills.schema.json), built from raw Mastercraft SavedVariables.

read(): the schema, then the rules a schema cannot say (professions and each day's skills sorted by name with
unique names; history days ascending on unique real calendar dates, at most MAX_DAYS; updated_ct is
ct_time(updated)). Every leaf is null, an int 0..2**53-1 (_int: never a bool or float) or text with no control
character. build(): pure parsed Mastercraft.lua + tracked roster -> skills/v1, characters in roster order. A value
the source does not hold is null, never [] and never 0; a malformed field is null for that character only. A
history skill is MastercraftDB.history[GUID][date].s[profession] = a positional pair {first, last} of two ints; a
keyed {skill, max} table, a key that is not the int 1 or 2 (true, 1.0), another length or a non-int nulls that
character's history, never partial data. Only display_name, updated, professions and history are read into the
output: never a GUID or the guild. A bad MastercraftDB or generated_at, or a roster name twice: SkillsError.
"""
from __future__ import annotations

import re
from datetime import date

from . import schema_check
from .cooldowns_exchange import CooldownsError, dumps, epoch, loads  # noqa: F401  (dumps: the shared writer)
from .sv_characters import _as_map, _full_name, ct_time

FORMAT, VERSION, SCHEMA = "profession-skills", 1, "v1/profession-skills.schema.json"
MAX_DAYS, SKILL_MAX, SAFE = 400, 65535, 2 ** 53 - 1  # Mastercraft keeps 35 days; SAFE: the largest JS-safe int
CONTROL = re.compile("[\x00-\x1f\x7f]")
SCANS = (("inv", ("bagsScanned", "bankScanned", "mailScanned")), ("gear", ("t",)))  # _mc_seen's newest scan


class SkillsError(CooldownsError):
    """Not a valid input or document (fixed text, no name)."""


def _epoch(stamp) -> int:
    try:
        return epoch(stamp)
    except CooldownsError as exc:
        raise SkillsError(str(exc)) from None


def _int(value, top, low=0) -> bool:  # exactly an int: never a bool, a float or an equal value (True == 1 == 1.0)
    return type(value) is int and low <= value <= top


def _plain(value) -> bool:
    """Every leaf is null, an int 0..2**53-1 (_int) or text with no control character: jsonschema takes 255.0 as an
    integer, a pattern's $ lets a trailing newline through, and neither validator can print a longer int."""
    if isinstance(value, (dict, list)):
        return all(map(_plain, value.values() if isinstance(value, dict) else value))
    return value is None or _int(value, SAFE) or isinstance(value, str) and not CONTROL.search(value)


def _named(rows) -> bool:
    return (names := [row["name"] for row in rows or ()]) == sorted(set(names))


def _real(day) -> bool:
    try:
        return date.fromisoformat(day).isoformat() == day
    except ValueError:
        return False


def _rules(field, rows, most=MAX_DAYS) -> bool:
    """The rules a schema cannot say, for a value that already fits the schema (most=None: any day count)."""
    if rows is None or field == "professions":
        return _named(rows)
    dates = [day["date"] for day in rows]
    return ((most is None or len(dates) <= most) and dates == sorted(set(dates)) and all(map(_real, dates))
            and all(_named(day["skills"]) for day in rows))


def validate(doc) -> None:
    if isinstance(doc, dict) and doc.get("format") == FORMAT and doc.get("schema_version") != VERSION:
        raise SkillsError(f"this reader reads {FORMAT} schema_version {VERSION} only")
    try:
        errors = schema_check.errors_for(doc, schema_check.load_schema(SCHEMA))
    except schema_check.SchemaError:  # a broken schema or validator is a bug, never bad input
        raise
    except (ValueError, RecursionError):  # a dict from the Python API: the JSON parser never yields one this long
        raise SkillsError(f"not a valid {FORMAT} file (a number too long or nesting too deep to check)") from None
    if errors:
        raise SkillsError(f"not a valid {FORMAT} file ({len(errors)} schema error(s))")
    _epoch(doc["generated_at"])
    if not _plain(doc) or not all(_rules("professions", p["professions"]) and _rules("history", p["history"])
                                  and ct_time(p["updated"]) == p["updated_ct"] for p in doc["characters"]):
        raise SkillsError(f"the file breaks the {FORMAT} order, date, uniqueness, number or text rules")


def read(source) -> list[dict]:
    """A document (bytes, text or dict) -> its characters, in roster order, after every check."""
    doc = loads(source) if isinstance(source, (bytes, str)) else source
    validate(doc)
    return doc["characters"]


def _pair(value) -> dict:
    """A positional list of exactly two ints 0..65535: the first and last skill of that day."""
    pair = dict(enumerate(value, 1)) if isinstance(value, list) else value if isinstance(value, dict) else {}
    if len(pair) != 2 or not all(_int(key, 2, 1) and _int(skill, SKILL_MAX) for key, skill in pair.items()):
        raise ValueError("not a {first, last} pair")
    return {"skill_first": pair[1], "skill_last": pair[2]}


def _professions(value):
    rows = [{k: p.get(k) for k in ("name", "skill", "max", "icon")} if isinstance(p, dict) else None
            for p in (_as_map(value, "professions") if isinstance(value, (dict, list)) else {}).values()]
    return None if not rows or None in rows or not _plain(rows) else sorted(rows, key=lambda row: str(row["name"]))


def _history(days):
    """history[GUID] -> every day sorted by date, or None: absent, empty, or any day malformed. build() checks
    all of them, then keeps the newest MAX_DAYS: a malformed old day nulls the history, never trimmed away."""
    out = []
    try:  # every day's date and s are checked, an empty day's too: never partial data
        for when, entry in (days if isinstance(days, dict) else {}).items():
            skills = entry.get("s") if isinstance(entry, dict) else 0
            if not (isinstance(when, str) and _real(when)) or skills is not None and not isinstance(skills, dict):
                return None
            skills = sorted(({"name": name} | _pair(pair) for name, pair in (skills or {}).items()),
                            key=lambda row: str(row["name"])) or None
            if entry.get("g") is not None or skills is not None:  # a day with nothing known is omitted
                out.append({"date": when, "gold_copper": entry.get("g"), "skills": skills})
    except ValueError:  # a bad pair, or a name that is an int too long to print
        return None
    return sorted(out, key=lambda day: str(day["date"])) or None


def _seen(db, guid) -> int:
    recs = [(db[t].get(guid), keys) for t, keys in SCANS if isinstance(db.get(t), dict)]
    return int(max([0] + [v for rec, keys in recs if isinstance(rec, dict) for v in map(rec.get, keys)
                          if type(v) in (int, float) and 0 < v < 2 ** 32]))  # 1e999 or nan: no stamp


def _fit(schema, field, value):
    sub, ok = {"$defs": schema["$defs"], "$ref": f"#/$defs/{field}"}, value is not None and _plain(value)
    return value if ok and not schema_check.errors_for(value, sub) and _rules(field, value, None) else None


def build(doc, roster, generated_at) -> dict:
    """A parsed Mastercraft.lua ({global: value}) and (name, surname) pairs -> a valid skills/v1 document."""
    _epoch(generated_at)
    db = doc.get("MastercraftDB") if isinstance(doc, dict) else None
    if not isinstance(db, dict) or not isinstance(db.get("chars", {}), (dict, list)):
        raise SkillsError("the input has no MastercraftDB table with a chars table")
    # GUID text -> table entries only. One name twice, case aside: the newest scan wins, ties the first by name, key.
    recs = [{"c": c, "guid": g, "full": _full_name(c.get("name"), c.get("surname")), "seen": _seen(db, g)}
            for g, c in _as_map(db.get("chars"), "chars").items() if type(g) is str and isinstance(c, dict)]
    recs.sort(key=lambda rec: (rec["full"], rec["guid"]), reverse=True)  # the dict keeps the last
    index = {rec["full"].casefold(): rec for rec in sorted(recs, key=lambda rec: rec["seen"]) if rec["full"]}
    if len({_full_name(*who).casefold() for who in roster}) < len(roster):  # one row each, never two for one save
        raise SkillsError("the tracked roster lists one character twice (names differing only in case)")
    history = db.get("history") if isinstance(db.get("history"), dict) else {}
    schema, people = schema_check.load_schema(SCHEMA), []
    for name, surname in roster:
        rec = index.get(_full_name(name, surname).casefold())
        c = rec["c"] if rec else {}
        updated = c.get("updated") if _int(c.get("updated"), 2 ** 32 - 1, 1) else None
        days = _fit(schema, "history", _history(history.get(rec["guid"])) if rec else None)
        people.append({"display_name": rec["full"] if rec else _full_name(name, surname), "updated": updated,
                       "updated_ct": ct_time(updated),
                       "professions": _fit(schema, "professions", _professions(c.get("professions"))),
                       "history": days and days[-MAX_DAYS:]})  # every day is checked before the trim
    out = {"format": FORMAT, "schema_version": VERSION, "generated_by": "waypoint", "generated_at": generated_at,
           "characters": people}
    validate(out)
    return out
