"""cooldowns/v1 App exchange file (contract/v1/profession-cooldowns.schema.json), built from a v6 daily snapshot.

read(): the reference reader: the schema, then the rule a schema cannot say (a non-zero ready_at is after
generated_at); rows sorted by (ready_at, name). build(): pure v5 snapshot -> cooldowns/v1; a ready_at at or
before generated_at becomes 0 (ready now, ready_at_ct null); null cooldowns stay null, never [] and never 0, and
a character missing a v5-required field it reads (name, display_name, cooldowns) is refused, never made unknown.
generated_at is bounded like ready_at, [0, 2**32), so its CT date always exists.
dumps() gives the same bytes for the same input. Error messages are fixed text: never a character name.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from . import schema_check
from .display_name import display_name  # the shared fallback, also raid_readiness_exchange's

FORMAT, VERSION, SCHEMA = "profession-cooldowns", 1, "v1/profession-cooldowns.schema.json"
FIELDS = ("spell_id", "item_id", "name", "shared_group", "ready_at", "ready_at_ct", "dur", "source", "scanned_at",
          "time_basis")  # the v5 #67 entry, in this order


class CooldownsError(ValueError):
    """Not a valid input or document (fixed text, no name)."""


def _strict(pairs):
    if pairs is None or len({key for key, _ in pairs}) != len(pairs):
        raise CooldownsError("the JSON repeats a key or has NaN or Infinity")
    return dict(pairs)


def loads(raw):
    try:
        text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
        return json.loads(text, object_pairs_hook=_strict, parse_constant=lambda _: _strict(None))
    except CooldownsError:
        raise
    except (ValueError, RecursionError):  # bad UTF-8 or JSON, an int past Python's digit limit, nested too deep
        raise CooldownsError("the file is not valid UTF-8 JSON, or nests or a number is too long") from None


def dumps(doc) -> bytes:
    try:
        return (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")  # LF only, on every OS
    except (ValueError, RecursionError):  # a lone surrogate (\ud800), an int past the digit limit, too deep
        raise CooldownsError("the document has text or a number that cannot be written as UTF-8 JSON") from None


def epoch(stamp) -> int:
    try:
        value = int(datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())
    except (TypeError, ValueError):
        value = -1
    if not 0 <= value < 2 ** 32:  # the ready_at range: year 1 or 9999 has no CT date (OverflowError)
        raise CooldownsError("generated_at must be UTC like 2026-12-07T15:00:00Z, 1970 to 2106")
    return value


def validate(doc) -> None:
    if isinstance(doc, dict) and doc.get("format") == FORMAT and doc.get("schema_version") != VERSION:
        try:
            got = str(doc.get("schema_version"))[:20]
        except (ValueError, RecursionError):  # an int past the digit limit, or nested too deep to print
            got = "a value too long to print"
        raise CooldownsError(f"this reader reads {FORMAT} schema_version {VERSION}, not {got}")
    schema = schema_check.load_schema(SCHEMA)
    try:  # both validators format a bad value into the error text: an int past the digit limit raises ValueError
        errors = schema_check.errors_for(doc, schema)
    except schema_check.SchemaError:  # a broken schema or validator is a bug, never bad input
        raise
    except (ValueError, RecursionError):  # a dict from the Python API: the JSON parser never yields one this long
        raise CooldownsError(f"not a valid {FORMAT} file (a number too long or nesting too deep to check)") from None
    if errors:
        raise CooldownsError(f"not a valid {FORMAT} file ({len(errors)} schema error(s))")
    now = epoch(doc["generated_at"])
    if any(0 < row["ready_at"] <= now for person in doc["characters"] for row in person["cooldowns"] or ()):
        raise CooldownsError("a cooldown ready at generated_at must have ready_at 0")


def _order(row):
    return row["ready_at"], row["name"], row["spell_id"] or 0, row["item_id"] or 0


def read(source) -> list[dict]:
    """A document (bytes, text or dict) -> one row {display_name, <entry>} per cooldown, soonest first."""
    doc = loads(source) if isinstance(source, (bytes, str)) else source
    validate(doc)
    rows = [{"display_name": p["display_name"]} | row for p in doc["characters"] for row in p["cooldowns"] or ()]
    return sorted(rows, key=lambda row: (*_order(row), row["display_name"]))


def _entry(item, now):
    if not isinstance(item, dict) or set(item) != set(FIELDS):
        raise CooldownsError("a cooldown entry does not have the v5 entry fields")
    row = {key: item[key] for key in FIELDS}
    if type(row["ready_at"]) is int and 0 < row["ready_at"] <= now:
        row["ready_at"], row["ready_at_ct"] = 0, None
    return row


def build(snapshot, generated_at) -> dict:
    """A v6 (DAILY_VERSION) daily snapshot dict -> a valid cooldowns/v1 document, or CooldownsError."""
    now = epoch(generated_at)
    if not (isinstance(snapshot, dict) and snapshot.get("format") == schema_check.DAILY_FORMAT
            and type(snapshot.get("schema_version")) is int and snapshot["schema_version"] == schema_check.DAILY_VERSION
            and isinstance(snapshot.get("characters"), list)
            and all(isinstance(person, dict) and {"name", "display_name", "cooldowns"} <= person.keys()
                    for person in snapshot["characters"])):  # v5 requires them: missing is invalid, not unknown
        raise CooldownsError(f"the input is not a {schema_check.DAILY_FORMAT} v{schema_check.DAILY_VERSION} file")
    people = [{"display_name": display_name(p), "cooldowns": p["cooldowns"]}
              for p in snapshot["characters"]]
    for person in people:
        if isinstance(person["cooldowns"], list):
            person["cooldowns"] = [_entry(item, now) for item in person["cooldowns"]]
    doc = {"format": FORMAT, "schema_version": VERSION, "generated_by": "waypoint", "generated_at": generated_at,
           "characters": people}
    validate(doc)  # before sorting, so a wrong type is a schema error, never a TypeError
    for person in people:
        if person["cooldowns"]:
            person["cooldowns"].sort(key=_order)
    return doc
