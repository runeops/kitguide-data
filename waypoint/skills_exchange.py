"""skills/v1 App exchange file (contract/v1/profession-skills.schema.json), built from raw Mastercraft SavedVariables.

read(): the reference reader: the schema, then the rules a schema cannot say (professions and each day's skills
sorted by name with unique names; history days ascending on unique real calendar dates, at most MAX_DAYS;
updated_ct is ct_time(updated); no float and no control character anywhere). build(): pure parsed Mastercraft.lua
+ tracked roster -> skills/v1, characters in roster order. A value the source does not hold is null, never [] and
never 0; a malformed field is null for that character only. A history skill is MastercraftDB.history[GUID][date]
.s[profession] = a positional pair {first, last} of two ints (Data.lua RecordHistory, Lead 2026-12-07); a keyed
{skill, max} table, another length or a non-int nulls that character's history, never partial data. Only
display_name, updated, professions and history are read into the output: never a GUID, the guild or another key.
A missing or malformed MastercraftDB or a bad generated_at raises SkillsError. Error text is fixed: no name.
"""
from __future__ import annotations

import re
from datetime import date

from . import schema_check
from .cooldowns_exchange import CooldownsError, dumps, epoch, loads  # noqa: F401  (dumps: the shared writer)
from .sv_characters import _as_map, _full_name, ct_time, mastercraft_chars

FORMAT, VERSION, SCHEMA = "profession-skills", 1, "v1/profession-skills.schema.json"
MAX_DAYS, SKILL_MAX = 400, 65535  # Mastercraft keeps 35 days; the builder keeps the newest MAX_DAYS
CONTROL = re.compile("[\x00-\x1f\x7f]")


class SkillsError(CooldownsError):
    """Not a valid input or document (fixed text, no name)."""


def _epoch(stamp) -> int:
    try:
        return epoch(stamp)
    except CooldownsError as exc:
        raise SkillsError(str(exc)) from None


def _plain(value) -> bool:
    """No float or bool and no control character: jsonschema takes 255.0 as an integer, and a pattern's $ lets
    a trailing newline through."""
    if isinstance(value, (dict, list)):
        return all(map(_plain, value.values() if isinstance(value, dict) else value))
    return not isinstance(value, (float, bool)) and not (isinstance(value, str) and CONTROL.search(value))


def _named(rows) -> bool:
    names = [row["name"] for row in rows or ()]
    return names == sorted(set(names))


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
    for p in doc["characters"]:
        if not (_plain(p) and _rules("professions", p["professions"]) and _rules("history", p["history"])
                and ct_time(p["updated"]) == p["updated_ct"]):
            raise SkillsError(f"a character breaks the {FORMAT} order, date, uniqueness or text rules")


def read(source) -> list[dict]:
    """A document (bytes, text or dict) -> its characters, in roster order, after every check."""
    doc = loads(source) if isinstance(source, (bytes, str)) else source
    validate(doc)
    return doc["characters"]


def _pair(value) -> dict:
    """A positional list of exactly two ints 0..65535: the first and last skill of that day."""
    pair = dict(enumerate(value, 1)) if isinstance(value, list) else value if isinstance(value, dict) else {}
    if set(pair) != {1, 2} or not all(type(v) is int and 0 <= v <= SKILL_MAX for v in pair.values()):
        raise ValueError("not a {first, last} pair")
    return {"skill_first": pair[1], "skill_last": pair[2]}


def _professions(value):
    if not isinstance(value, (dict, list)):
        return None
    rows = [{k: p.get(k) for k in ("name", "skill", "max", "icon")} if isinstance(p, dict) else None
            for p in _as_map(value, "professions").values()]
    return None if not rows or None in rows else sorted(rows, key=lambda row: str(row["name"]))


def _history(days):
    """history[GUID] -> every day sorted by date, or None: absent, empty, or any day malformed. build() checks
    all of them, then keeps the newest MAX_DAYS: a malformed old day nulls the history, never trimmed away."""
    if not isinstance(days, dict):
        return None
    out = []
    try:
        for when, entry in days.items():
            skills = entry.get("s") if isinstance(entry, dict) else 0
            if skills is not None and not isinstance(skills, dict):  # a day or its s that is not a keyed table
                return None
            skills = sorted(({"name": name} | _pair(pair) for name, pair in (skills or {}).items()),
                            key=lambda row: str(row["name"])) or None
            if entry.get("g") is not None or skills is not None:  # a day with nothing known is omitted
                out.append({"date": when, "gold_copper": entry.get("g"), "skills": skills})
    except ValueError:
        return None
    return sorted(out, key=lambda day: str(day["date"])) or None


def _fits(schema, field, value) -> bool:
    sub = {"$defs": schema["$defs"], "$ref": f"#/$defs/{field}"}
    return value is None or (_plain(value) and not schema_check.errors_for(value, sub) and _rules(field, value, None))


def build(doc, roster, generated_at) -> dict:
    """A parsed Mastercraft.lua ({global: value}) and (name, surname) pairs -> a valid skills/v1 document."""
    _epoch(generated_at)
    db = doc.get("MastercraftDB") if isinstance(doc, dict) else None
    if not isinstance(db, dict) or not isinstance(db.get("chars", {}), (dict, list)):
        raise SkillsError("the input has no MastercraftDB table with a chars table")
    chars = {guid: c for guid, c in _as_map(db.get("chars"), "chars").items() if isinstance(c, dict)}
    found = mastercraft_chars({"MastercraftDB": {"chars": chars} | {k: db[k] for k in ("gear", "inv")
                                                                   if isinstance(db.get(k), dict)}})
    index = {}
    for full in sorted(found):  # a name saved twice in different case: the first in sort order
        index.setdefault(full.casefold(), found[full])
    history = db.get("history") if isinstance(db.get("history"), dict) else {}
    schema, people = schema_check.load_schema(SCHEMA), []
    for name, surname in roster:
        rec = index.get(_full_name(name, surname).casefold())
        c = rec["c"] if rec else {}
        updated = c.get("updated") if type(c.get("updated")) is int and 0 < c["updated"] < 2 ** 32 else None
        person = {"display_name": rec["full"] if rec else _full_name(name, surname), "updated": updated,
                  "updated_ct": ct_time(updated), "professions": _professions(c.get("professions")),
                  "history": _history(history.get(rec["guid"])) if rec else None}
        for field in ("professions", "history"):
            if not _fits(schema, field, person[field]):
                person[field] = None
        person["history"] = person["history"] and person["history"][-MAX_DAYS:]  # every day checked first
        people.append(person)
    out = {"format": FORMAT, "schema_version": VERSION, "generated_by": "waypoint", "generated_at": generated_at,
           "characters": people}
    validate(out)
    return out
