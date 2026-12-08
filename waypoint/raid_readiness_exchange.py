"""raid-readiness/v1 App exchange file (contract/v1/raid-readiness-exchange.schema.json), built from a v6 daily snapshot.

read(): the reference reader: the schema, then the rules a schema cannot say (display_name values unique; bags free
<= total; attunement entries sorted by attunement with unique keys, at most 32 entries and 64 stops each; at most 64
runs; entered_ct and left_ct are entered and left in CT, both null together; scanned_at null or real CT text; no C0,
DEL or C1 character in any string; every int exactly an int 0..2**53-1, never a bool or a float; fraction 0..1, never
a bool). build(): pure v6 (schema_check.DAILY_VERSION) snapshot, valid against the whole v6 schema (DAILY_SCHEMA)
-> raid-readiness/v1, characters in snapshot order:
display_name (the v6 display_name, else the v6 name + " " + surname as saved, since characters can share a name; the
name alone when the name or the surname is empty, missing or not text) and the four v6 fields durability_min, bags,
attune_guide_steps_raw and instance_runs copied unchanged (null stays null, never 0 and never []). Never the guild, a
GUID, the slug, missing reasons or cooldowns, and never progress from the attunement steps. Nothing is repaired: a
block that breaks a rule refuses the whole file. Error messages are fixed text: never a character name or a path.
"""
from __future__ import annotations

import copy
import re
from datetime import datetime

from . import schema_check
from .cooldowns_exchange import CooldownsError, dumps, epoch, loads  # noqa: F401  (dumps: the shared writer)
from .polestar_char import MAX_ENTRIES, MAX_RUNS, MAX_STOPS  # the v6 producer's limits, so the two cannot drift
from .sv_characters import ct_time

FORMAT, VERSION, SCHEMA = "raid-readiness", 1, "v1/raid-readiness-exchange.schema.json"
FIELDS = ("durability_min", "bags", "attune_guide_steps_raw", "instance_runs")  # the v6 character fields, as saved
SAFE, CONTROL = 2 ** 53 - 1, re.compile("[\x00-\x1f\x7f-\x9f]")  # SAFE: the largest JS-safe int
CT_TEXT = re.compile("[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2} CT")  # ASCII digits only: re's \d takes any digit


def _plain(value) -> bool:
    """Every leaf but fraction is null, an int 0..2**53-1 (never a bool or a float: jsonschema takes 29.0 as an
    integer) or text with no C0, DEL or C1 character (a pattern's $ lets a trailing newline through)."""
    if isinstance(value, dict):
        return all(_plain(v) for k, v in value.items() if k != "fraction")
    if isinstance(value, list):
        return all(map(_plain, value))
    return value is None or type(value) is int and 0 <= value <= SAFE or type(value) is str and not CONTROL.search(value)


def _ct(text) -> bool:
    try:
        return text is None or bool(CT_TEXT.fullmatch(text) and datetime.strptime(text, "%Y-%m-%d %H:%M CT"))
    except ValueError:  # 2026-13-45 99:99 CT
        return False


def _rules(person) -> bool:
    """The rules a schema cannot say, for a character that already fits the schema."""
    durability, bags, steps, runs = (person[k] for k in FIELDS)
    entries, rows = steps["entries"] if steps else [], runs["runs"] if runs else []
    keys = [entry["attunement"] for entry in entries]
    return ((durability is None or type(durability["fraction"]) in (int, float) and 0 <= durability["fraction"] <= 1)
            and (bags is None or bags["free"] <= bags["total"])
            and len(keys) <= MAX_ENTRIES and keys == sorted(set(keys))
            and all(len(entry["stops"]) <= MAX_STOPS for entry in entries) and len(rows) <= MAX_RUNS
            and all(run["entered_ct"] == ct_time(run["entered"]) and run["left_ct"] == ct_time(run["left"])
                    for run in rows)  # ct_time(None) is None: left and left_ct are null together
            and all(_ct(block["scanned_at"]) for block in (durability, bags, steps, runs) if block))


def _schema(doc, name, what) -> None:
    try:  # both validators format a bad value into the error text: an int past the digit limit raises ValueError
        errors = schema_check.errors_for(doc, schema_check.load_schema(name))
    except schema_check.SchemaError:  # a broken schema or validator is a bug, never bad input
        raise
    except (ValueError, RecursionError):  # a dict from the Python API: the JSON parser never yields one this long
        raise CooldownsError(f"not a valid {what} file (a number too long or nesting too deep to check)") from None
    if errors:
        raise CooldownsError(f"not a valid {what} file ({len(errors)} schema error(s))")


def validate(doc) -> None:
    if isinstance(doc, dict) and doc.get("format") == FORMAT and doc.get("schema_version") != VERSION:
        raise CooldownsError(f"this reader reads {FORMAT} schema_version {VERSION} only")
    _schema(doc, SCHEMA, FORMAT)
    epoch(doc["generated_at"])
    if not _plain(doc) or not all(map(_rules, doc["characters"])):
        raise CooldownsError(f"the file breaks the {FORMAT} order, limit, CT time, number or text rules")
    if len({person["display_name"] for person in doc["characters"]}) != len(doc["characters"]):
        raise CooldownsError("two characters have the same display_name (the App joins on it): the file is refused")


def read(source) -> list[dict]:
    """A document (bytes, text or dict) -> its characters, in snapshot order, after every check."""
    doc = loads(source) if isinstance(source, (bytes, str)) else source
    validate(doc)
    return doc["characters"]


def _display_name(person) -> str:
    """The saved display_name, else name + " " + surname (both non-empty text), else the name alone."""
    name, surname = person["name"], person.get("surname")
    if person["display_name"]:
        return person["display_name"]
    return f"{name} {surname}" if name and isinstance(surname, str) and surname else name


def build(snapshot, generated_at) -> dict:
    """A v6 (DAILY_VERSION) daily snapshot dict -> a valid raid-readiness/v1 document, or CooldownsError."""
    epoch(generated_at)
    daily, want = schema_check.DAILY_FORMAT, schema_check.DAILY_VERSION
    if not (isinstance(snapshot, dict) and snapshot.get("format") == daily):
        raise CooldownsError(f"the input is not a {daily} file")
    got = snapshot.get("schema_version")
    if type(got) is not int or got != want:
        shown = f"v{got}" if type(got) is int and 0 <= got < 1000 else "of another schema_version"
        raise CooldownsError(f"the snapshot is {daily} {shown} and this export reads v{want} only")
    _schema(snapshot, schema_check.DAILY_SCHEMA, f"{daily} v{want}")  # the whole day, so a malformed day is refused
    people = snapshot["characters"]  # the v6 schema requires name, display_name and the four fields: never unknown
    doc = {"format": FORMAT, "schema_version": VERSION, "generated_by": "waypoint", "generated_at": generated_at,
           "characters": [{"display_name": _display_name(person)} |{k: person[k] for k in FIELDS}
                          for person in people]}
    validate(doc)
    return copy.deepcopy(doc)  # the output shares nothing with the snapshot
