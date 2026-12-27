"""Vendor-recipe inputs (LED-48, Ring 1 Coach, D-035; slice 1 of 2): the local QuestieDB recipe-sources catalog and one
alt's dated Armory pull, as typed values with a verified source and observed time, or InputError with one of six fixed
texts (MESSAGES: never a path, slug, name or input text). Tables P and K and the professions shape are the slice brief's.

No CLI, nothing printed, no writes, network or subprocess. Each file is read at most once, through waypoint.guarded_fs,
under a size cap (CAPS). A credential-path refusal (guarded_fs.CredentialPathDenied) passes through unchanged.

Times: a pull's observed_at is only a confirming summary.json's pulled_at_ct (America/Chicago; in a repeated hour the
earlier instant) as UTC "Z"; the catalog's as_of is only its pin's recorded day (PIN_DATES) at 00:00 UTC. Never a file
time, a folder name or the clock. Known recipes are returned only when summary.json confirms them: the alt's entry is
there, has no "why", its statuses.professions is the integer 200 and its professions digest is a list. Until then
professions.json is never opened, so a file left by an earlier run never shows under a later run's time.

Accepted limits (Lead ruling 2026-12-27 06:10 AM CT, 5a-5g): a run that stops before writing its summary, or runs
during a read, can leave newer data under the older time (older, never fresher); each run replaces summary.json, so a
later run that fails for the alt makes it unavailable while an older file remains; the digest is checked for being a
list, not compared with the file; pulled_at_ct is the run's start; a tier without a list adds no names; load_pull does
not decide whose alt a slug is (the report's roster gate does).

Lives in scripts/ because waypoint/*.py may not quote the catalog's list key (tests/test_bundle_char_fields.py).
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone
from types import MappingProxyType
from typing import Mapping, Optional, Tuple
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from waypoint import guarded_fs as gfs, questie_recipes  # noqa: E402
from waypoint.vendor_recipes import VendorRecipe  # noqa: E402

PROFESSIONS = ("Tailoring", "Enchanting")
FACTION_UNKNOWN = " (vendor faction unknown)"
FACTIONS = {"A": "Alliance", "H": "Horde", "AH": "Neutral", None: "Neutral"}
SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
# QuestieDB pin -> the commit's recorded day. A new pin needs a reviewed row here; a pin without one is refused (K2).
PIN_DATES = MappingProxyType({questie_recipes.PIN: "2026-12-10"})
CAPS = {"catalog": 8 << 20, "summary": 32 << 20, "professions": 4 << 20}  # bytes
FORMAT = "questie-recipe-sources"
CT = ZoneInfo("America/Chicago")

BAD_SLUG = "alt is not a lowercase slug"
BAD_FOLDER = "pull folder missing or not a dated folder"
BAD_SUMMARY = "pull summary unreadable or wrong shape"
BAD_PROFESSIONS = "professions unreadable or wrong shape"
BAD_CATALOG = "catalog unreadable or wrong format"
BAD_PIN = "catalog is not from a pinned QuestieDB commit with a recorded date"
MESSAGES = (BAD_SLUG, BAD_FOLDER, BAD_SUMMARY, BAD_PROFESSIONS, BAD_CATALOG, BAD_PIN)

NO_SUMMARY = "the pull has no summary"  # P3
NOT_IN_SUMMARY = "the alt is not in this pull's summary"  # P5
NOT_PULLED = "the alt's profile was not pulled"  # P6
FETCH_FAILED = "the professions fetch did not succeed in this pull"  # P7
NOT_USABLE = "the professions response was not usable"  # P8
FILE_MISSING = "the professions file is missing"  # P9
NO_LIST = "the pull has no known-recipe list for it"  # P11, per profession

_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}")
_MISSING = object()


class InputError(Exception):
    """One of MESSAGES, never a path, slug, name or input text."""


@dataclass(frozen=True)
class Catalog:
    rows: Tuple[VendorRecipe, ...]  # one per kept vendor row, in catalog order
    shared: frozenset  # {(profession, norm(name))} on two or more item ids: known_ids never returns these
    dropped: int  # vendor rows left out for a faction text other than A, H or AH (K5)
    source: str  # names the 7-character pin
    as_of: str  # the pin's recorded day at 00:00 UTC


@dataclass(frozen=True)
class Known:
    state: str  # "known", "not_learned" or "unavailable"
    names: Optional[frozenset]  # known: the listed names (may be empty); not_learned: empty; unavailable: None
    reason: Optional[str] = None  # unavailable only


@dataclass(frozen=True)
class Pull:
    day: str  # the dated folder's name: a label, never an observed time
    observed_at: Optional[str]  # UTC "Z" from a confirming summary, else None
    professions: Mapping[str, Known]  # one per PROFESSIONS


def norm(text):
    """The join key: trimmed and case-folded (as waypoint.vendor_recipes compares names)."""
    return text.strip().casefold()


def _day(text):
    """text when it is a real YYYY-MM-DD, else None."""
    if isinstance(text, str) and _DAY.fullmatch(text):
        try:
            date.fromisoformat(text)
            return text
        except ValueError:
            pass
    return None


def _utc(text):
    """pulled_at_ct ("YYYY-MM-DD HH:MM:SS", America/Chicago, fold 0) as UTC "Z", else None."""
    if not (isinstance(text, str) and _STAMP.fullmatch(text)):
        return None
    try:
        local = datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=CT, fold=0)
        return local.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (ValueError, OverflowError):
        return None


def _read(path, cap, what, message, missing=False):
    """The JSON value of one file, read once through guarded_fs and capped; _MISSING when absent and missing is set."""
    try:
        with gfs.open(path, "rb", what=what) as fh:
            raw = fh.read(cap + 1)
    except gfs.CredentialPathDenied:
        raise
    except FileNotFoundError:
        if missing:
            return _MISSING
        raise InputError(message) from None
    except OSError:
        raise InputError(message) from None
    if len(raw) > cap:
        raise InputError(message)
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):  # bad JSON, bad encoding, an over-long integer, too deep
        raise InputError(message) from None


def _int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _coord(value):  # range first: math.isfinite(10**400) raises OverflowError; NaN fails the range test
    return _number(value) and 0 <= value <= 100 and math.isfinite(value)


def _recipe_ok(r, seen):
    return (isinstance(r, dict) and _int(r.get("item_id")) and r["item_id"] > 0 and r["item_id"] not in seen
            and isinstance(r.get("recipe"), str) and bool(r["recipe"].strip()) and r.get("profession") in PROFESSIONS
            and isinstance(r.get("vendors"), list))


def _vendor_ok(v):
    return (isinstance(v, dict) and "faction" in v and (v["faction"] is None or isinstance(v["faction"], str))
            and "x" in v and "y" in v and all(v[k] is None or _number(v[k]) for k in ("x", "y"))
            and isinstance(v.get("npc"), str) and isinstance(v.get("zone"), str))


def load_catalog(path, pin_dates=PIN_DATES) -> Catalog:
    """Table K: recipe-sources.json as a closed shape. Any departure is BAD_CATALOG; a pin with no recorded day in
    pin_dates is BAD_PIN. The only counted drop is a vendor faction text other than A, H or AH. min_skill is None and
    limited_supply False (the catalog has neither); endgame_relevant is True (it has no endgame flag to filter by)."""
    doc = _read(path, CAPS["catalog"], "vendor-recipe catalog", BAD_CATALOG)
    if not (isinstance(doc, dict) and doc.get("format") == FORMAT and _int(doc.get("schema_version"))
            and doc["schema_version"] == 1 and isinstance(doc.get("pin"), str) and isinstance(doc.get("recipes"), list)):
        raise InputError(BAD_CATALOG)
    day = _day(pin_dates.get(doc["pin"]))
    if day is None:
        raise InputError(BAD_PIN)
    as_of, source = day + "T00:00:00Z", f"QuestieDB recipe-sources {doc['pin'][:7]}"
    rows, seen, ids, dropped = [], set(), {}, 0
    for r in doc["recipes"]:
        if not _recipe_ok(r, seen):
            raise InputError(BAD_CATALOG)
        seen.add(r["item_id"])
        ids.setdefault((r["profession"], norm(r["recipe"])), set()).add(r["item_id"])  # every recipe, vendors or not
        for v in r["vendors"]:
            if not _vendor_ok(v):
                raise InputError(BAD_CATALOG)
            if v["faction"] not in FACTIONS:
                dropped += 1
                continue
            coords = (v["x"], v["y"]) if _coord(v["x"]) and _coord(v["y"]) else None
            rows.append(VendorRecipe(r["item_id"], r["recipe"], r["profession"], None, v["npc"], v["zone"], coords,
                                     FACTIONS[v["faction"]], False, True,
                                     source + FACTION_UNKNOWN * (v["faction"] is None), as_of))
    return Catalog(tuple(rows), frozenset(k for k, s in ids.items() if len(s) > 1), dropped, source, as_of)


def _dicts(value):
    """Absent or null, or a list of objects."""
    return value is None or (isinstance(value, list) and all(isinstance(x, dict) for x in value))


def _names(value):
    """A known_recipes value: None when absent or null, else the frozenset of its non-blank names."""
    if value is None:
        return None
    if not (_dicts(value) and all(isinstance(k.get("name"), str) and k["name"].strip() for k in value)):
        raise InputError(BAD_PROFESSIONS)
    return frozenset(k["name"] for k in value)


def _professions(doc):
    """The professions shape: one Known per PROFESSIONS, or BAD_PROFESSIONS."""
    if not isinstance(doc, dict):
        raise InputError(BAD_PROFESSIONS)
    found = {}
    for kind in ("primaries", "secondaries"):
        if not _dicts(doc.get(kind)):
            raise InputError(BAD_PROFESSIONS)
        for entry in doc.get(kind) or ():
            prof, tiers = entry.get("profession"), entry.get("tiers")
            if not (isinstance(prof, dict) and isinstance(prof.get("name"), str) and _dicts(tiers)):
                raise InputError(BAD_PROFESSIONS)
            lists = [_names(entry.get("known_recipes"))] + [_names(t.get("known_recipes")) for t in tiers or ()]
            key = next((p for p in PROFESSIONS if norm(p) == norm(prof["name"])), None)
            if key in found:
                raise InputError(BAD_PROFESSIONS)  # Tailoring or Enchanting listed twice
            if key:
                found[key] = [names for names in lists if names is not None]
    return {p: Known("not_learned", frozenset()) if p not in found else
            Known("known", frozenset().union(*found[p])) if found[p] else Known("unavailable", None, NO_LIST)
            for p in PROFESSIONS}


def _unavailable(day, reason):
    return Pull(day, None, MappingProxyType({p: Known("unavailable", None, reason) for p in PROFESSIONS}))


def _unconfirmed(entry):
    """P5 to P8: the reason the summary does not confirm this alt's professions, or None when it does."""
    if entry is _MISSING:
        return NOT_IN_SUMMARY
    if "why" in entry:
        return NOT_PULLED
    statuses = entry.get("statuses")
    if not (isinstance(statuses, dict) and _int(statuses.get("professions")) and statuses["professions"] == 200):
        return FETCH_FAILED
    return None if isinstance(entry.get("professions"), list) else NOT_USABLE


def load_pull(pull_dir, slug) -> Pull:
    """Table P for one alt in one dated pull folder (raw/blizzard-api/<YYYY-MM-DD>/)."""
    if not (isinstance(slug, str) and SLUG_RE.fullmatch(slug)):
        raise InputError(BAD_SLUG)  # P1, before any path is built
    folder = os.fsdecode(os.fspath(pull_dir))
    day = _day(os.path.basename(os.path.normpath(folder)))
    if day is None or not gfs.isdir(folder, what="pull folder"):
        raise InputError(BAD_FOLDER)  # P2
    summary = _read(os.path.join(folder, "summary.json"), CAPS["summary"], "pull summary", BAD_SUMMARY, missing=True)
    if summary is _MISSING:
        return _unavailable(day, NO_SUMMARY)  # P3
    observed = _utc(summary.get("pulled_at_ct")) if isinstance(summary, dict) else None
    chars = summary.get("characters") if isinstance(summary, dict) else None
    entry = chars.get(slug, _MISSING) if isinstance(chars, dict) else None
    if observed is None or not (entry is _MISSING or isinstance(entry, dict)):
        raise InputError(BAD_SUMMARY)  # P4
    reason = _unconfirmed(entry)
    if reason:
        return _unavailable(day, reason)  # P5 to P8: professions.json is never opened
    doc = _read(os.path.join(folder, slug, "professions.json"), CAPS["professions"], "professions file", BAD_PROFESSIONS,
                missing=True)
    if doc is _MISSING:
        return _unavailable(day, FILE_MISSING)  # P9
    return Pull(day, observed, MappingProxyType(_professions(doc)))  # P10 raises inside; P11


def known_ids(catalog, profession, names) -> frozenset:
    """Item ids of profession's catalog rows whose normalized name is one of names (the pull's listed names). By name
    only, never by an Armory id; a name in catalog.shared is never returned. names None (unknown) is refused, so
    unknown can never read as "knows none"."""
    if names is None or isinstance(names, str):
        raise TypeError("names must be an iterable of names, never None or a single string")
    want = {norm(n) for n in names}
    return frozenset(r.recipe_id for r in catalog.rows if r.profession == profession and norm(r.name) in want
                     and (profession, norm(r.name)) not in catalog.shared)
