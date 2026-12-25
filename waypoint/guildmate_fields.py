"""Guildmate public-data gate (KITGUIDE section 3 hard rule 5): one closed nested shape per guildmate sink.

Typed leaves, None always allowed: int (exact int, not bool, signed 64-bit), number (such an int or a finite float),
string (UTF-8 encodable str), bool, null (None only), and ('json', shape): JSON text, which project re-serializes
canonically (sorted keys, no spaces) from its parsed projection, so duplicate or unknown keys never survive in the text.
project drops unknown keys, wrong-typed leaves and null or wrong-typed list elements at every depth (a value that is
not the expected container gives None, unknown); check raises GuildmateFieldError unless project(obj, kind) == obj.
Nothing raises on input of any shape. No denylist: a field is public only if a shape names it. No file I/O.
"""
import json
import math
import re

INT = 'int'
NUMBER = 'number'
STRING = 'string'
BOOL = 'bool'
NULL = 'null'
_SURROGATE = re.compile('[\ud800-\udfff]')
_DROP = object()


class GuildmateFieldError(Exception):
    """Code-built guildmate data outside its closed shape."""


def _is_int(value):
    return type(value) is int and -2 ** 63 <= value < 2 ** 63


def _is_number(value):
    return _is_int(value) or (type(value) is float and math.isfinite(value))


def _is_string(value):
    return type(value) is str and _SURROGATE.search(value) is None


_LEAF_OK = {INT: _is_int, NUMBER: _is_number, STRING: _is_string,
            BOOL: lambda value: type(value) is bool, NULL: lambda value: value is None}

REF = {'name': STRING, 'id': INT}
ATT = {'chain': STRING, 'steps_done': INT, 'total': INT, 'last_step': {'id': INT, 'name': STRING, 'unverified': BOOL}}
# Keyword form: waypoint/ must not hold a quoted recipes literal (MastercraftDB.recipes is never read there);
# this key is blizzard_pull's own recipe count per profession.
PROFS = [dict(name=STRING, kind=STRING, skill=INT, max=INT, recipes=INT)]
STATUSES = {'profile': INT, 'professions': INT, 'quests/completed': INT}
_TIER = {'tier': REF, 'skill_points': INT, 'max_skill_points': INT, 'known_recipes': [REF]}
_RAW_PROF = {'profession': REF, 'skill_points': INT, 'max_skill_points': INT, 'known_recipes': [REF], 'tiers': [_TIER]}
_SNAPSHOT = {'id': INT, 'class': STRING, 'last_login_ct': STRING, 'attunement': ATT, 'statuses': STATUSES}
_CONDENSED = {'condensed_from': STRING, 'level': INT, 'ilvl': NUMBER}

SHAPES = {
    'REF': REF, 'ATT': ATT, 'PROFS': PROFS, 'STATUSES': STATUSES,
    'raw profile': {'id': INT, 'name': STRING, 'surname': STRING, 'level': INT, 'last_login_timestamp': INT,
                    'equipped_item_level': NUMBER, 'average_item_level': NUMBER, 'character_class': REF},
    'raw professions': {'primaries': [_RAW_PROF], 'secondaries': [_RAW_PROF]},
    'raw attunement': {'quests': [REF]},
    'report entry': {'id': INT, 'name': STRING, 'surname': STRING, 'level': INT, 'class': STRING, 'ilvl': NUMBER,
                     'last_login_ct': STRING, 'owner': STRING, 'professions': PROFS, 'attunement': ATT,
                     'statuses': STATUSES},
    'report failure': {'status': INT, 'owner': STRING, 'why': STRING},
    'snapshot extra': _SNAPSHOT,
    'condensed extra': _CONDENSED,
    'stored extra': {**_SNAPSHOT, **_CONDENSED},
    'journey extra': {'class': STRING, 'first_seen': STRING, 'last_login_ct': STRING, 'last_snapshot_at': STRING,
                      'attunement': ATT},
    # The four private columns are NULL leaves: they must be null for a guildmate.
    'journey row': {'character_id': INT, 'owner': STRING, 'name': STRING, 'surname': STRING, 'class': STRING,
                    'level': INT, 'ilvl': NUMBER, 'gold_copper': NULL, 'professions_json': ('json', PROFS),
                    'legacy_ids_json': NULL, 'legacy_count': NULL, 'first_seen': STRING, 'last_login_ct': STRING,
                    'last_level_up_at': NULL, 'last_snapshot_at': STRING, 'attunement_json': ('json', ATT)},
    'journey file': {'character_id': INT, 'owner': STRING, 'name': STRING, 'surname': STRING, 'slug': STRING,
                     'class': STRING, 'level': INT, 'ilvl': NUMBER, 'last_login_ct': STRING, 'professions': PROFS,
                     'attunement': ATT},
}


def _loads(text):
    if not _is_string(text):
        return _DROP
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return _DROP


def _walk(obj, shape):
    """Closed copy of obj under shape, or _DROP when obj is not what shape names. Recurses only as deep as shape."""
    if obj is None:
        return None
    if isinstance(shape, str):
        return obj if _LEAF_OK[shape](obj) else _DROP
    if isinstance(shape, tuple):
        data = _loads(obj)
        kept = _DROP if data is _DROP else _walk(data, shape[1])
        return _DROP if kept is _DROP else json.dumps(kept, separators=(',', ':'), sort_keys=True)
    if isinstance(shape, list):
        if not isinstance(obj, list):
            return _DROP
        items = [_walk(item, shape[0]) for item in obj]
        return [item for item in items if item is not None and item is not _DROP]
    if not isinstance(obj, dict):
        return _DROP
    kept = {key: _walk(value, shape[key]) for key, value in obj.items() if key in shape}
    return {key: value for key, value in kept.items() if value is not _DROP}


def project(obj, kind):
    """Closed copy of obj for kind (a key of SHAPES); None when obj is not the expected container."""
    out = _walk(obj, SHAPES[kind])
    return None if out is _DROP else out


def project_json(text, kind):
    """Projection of JSON text for kind; None for non-text, invalid JSON or JSON too deep to parse."""
    data = _loads(text)
    return None if data is _DROP else project(data, kind)


def check(obj, kind):
    """Return obj when it is exactly its closed shape for kind; otherwise raise GuildmateFieldError."""
    if project(obj, kind) != obj:
        raise GuildmateFieldError(f'guildmate data outside the closed {kind} shape')
    return obj
