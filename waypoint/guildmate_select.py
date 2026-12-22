"""Guildmate selection from the guild roster and the guildmate field allowlists (KGD-guildmates-level-25-v1).

Roster members strictly above roster_level_above (config/guildmates.json, default 25; env
WAYPOINT_GUILDMATE_LEVEL_ABOVE overrides) become tracked guildmates. Guildmates keep public data
only: the allowlists and assert_guildmate_fields() below. File reads go through waypoint.guarded_fs.
"""
import json
import os
import re

from waypoint import guarded_fs

DEFAULTS = {'roster_level_above': 25, 'max_new_per_run': 40}
ENV_LEVEL_ABOVE = 'WAYPOINT_GUILDMATE_LEVEL_ABOVE'
CONFIG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config', 'guildmates.json')

GUILDMATE_PROFILE_KEEP = ('id', 'name', 'surname', 'level', 'character_class', 'last_login_timestamp',
                          'equipped_item_level', 'average_item_level')
GUILDMATE_REPORT_KEYS = frozenset({'id', 'name', 'surname', 'level', 'class', 'ilvl', 'last_login_ct',
                                   'professions', 'attunement', 'owner', 'statuses'})
GUILDMATE_EXTRA_KEYS = frozenset({'id', 'class', 'last_login_ct', 'attunement', 'statuses', 'condensed_from', 'level', 'ilvl'})
GUILDMATE_JOURNEY_KEYS = frozenset({
    'character_id', 'owner', 'name', 'surname', 'class', 'level', 'ilvl', 'gold_copper', 'professions_json',
    'legacy_ids_json', 'legacy_count', 'first_seen', 'last_login_ct', 'last_level_up_at', 'last_snapshot_at',
    'attunement_json'})
# journey/summary/<slug>.json drops the null private columns and names professions/attunement decoded.
GUILDMATE_PRIVATE_NULL = ('gold_copper', 'legacy_ids_json', 'legacy_count', 'legacy_ids', 'last_level_up_at')
GUILDMATE_JOURNEY_FILE_KEYS = (GUILDMATE_JOURNEY_KEYS - {'gold_copper', 'legacy_ids_json', 'legacy_count',
                                                        'professions_json', 'attunement_json'}) | {
    'slug', 'professions', 'attunement'}


class GuildmateFieldError(ValueError):
    """A guildmate output carries a key outside its allowlist or a private-data key."""


def _forbidden(k):
    k = str(k).lower()
    return (k in {'gear', 'equipment', 'quests', 'reputations', 'pvp', 'guild'} or (k.startswith('stat') and not k.startswith('status'))
            or k.startswith(('achievement', 'legacy', 'gold', 'gear_', 'equipment_')))


def assert_guildmate_fields(obj, allowed, *, context=''):
    if isinstance(obj, dict):
        extra = sorted(str(k) for k in obj if k not in allowed)
        if extra:
            raise GuildmateFieldError(f'guildmate {context}: keys outside the allowlist: {extra}')
    # Top-level keys are judged by the allowlist only (gold_copper, legacy_* are allowed there and null).
    if allowed in (GUILDMATE_JOURNEY_KEYS, GUILDMATE_JOURNEY_FILE_KEYS) and isinstance(obj, dict):
        filled = sorted(k for k in GUILDMATE_PRIVATE_NULL if obj.get(k) is not None)
        if filled:
            raise GuildmateFieldError(f'guildmate {context}: private fields must be null: {filled}')
    stack = list(obj.values()) if isinstance(obj, dict) else [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if _forbidden(k):
                    raise GuildmateFieldError(f'guildmate {context}: forbidden key {k!r}')
                stack.append(v)
        elif isinstance(cur, (list, tuple)):
            stack.extend(cur)


def slim_guildmate_profile(doc):
    """The public profile fields only (present keys copied)."""
    if not isinstance(doc, dict):
        return {}
    slim = {k: doc[k] for k in GUILDMATE_PROFILE_KEEP if k in doc}
    assert_guildmate_fields(slim, GUILDMATE_PROFILE_KEEP, context='raw profile')
    return slim


def _pos_int(v, key):
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        raise ValueError(f'{key} must be an integer >= 1')
    return v


def load_guildmate_config(path=None):
    """-> {'roster_level_above', 'max_new_per_run'}. Missing file: DEFAULTS. Raises ValueError on a bad value."""
    path = CONFIG if path is None else path
    cfg = dict(DEFAULTS)
    if guarded_fs.exists(path, what='guildmate config'):
        try:
            with guarded_fs.open(path, encoding='utf-8', what='guildmate config') as fh:
                data = json.load(fh)
        except guarded_fs.CredentialPathDenied:
            raise
        except (OSError, ValueError):
            raise ValueError('config/guildmates.json is not readable JSON') from None
        if not isinstance(data, dict):
            raise ValueError('config/guildmates.json must be a JSON object')
        for key in DEFAULTS:
            if key in data:
                cfg[key] = _pos_int(data[key], key)
    env = os.environ.get(ENV_LEVEL_ABOVE, '').strip()
    if env:
        if not re.fullmatch(r'[0-9]+', env):
            raise ValueError(f'{ENV_LEVEL_ABOVE} must be an integer >= 1')
        cfg['roster_level_above'] = _pos_int(int(env), ENV_LEVEL_ABOVE)
    return cfg


def select_roster_guildmates(members, level_above, exclude):
    """-> [(slug, name, surname, level)] sorted by slug, for roster members with an int level > level_above."""
    skip = {str(s).lower() for s in exclude}
    out = {}
    for m in members if isinstance(members, list) else []:
        ch = m.get('character') if isinstance(m, dict) else None
        if not isinstance(ch, dict):
            continue
        level, slug = ch.get('level'), ch.get('slug')
        if isinstance(level, bool) or not isinstance(level, int) or level <= level_above:
            continue
        if not isinstance(slug, str) or not slug.strip():
            continue
        if not isinstance(ch.get('name'), str) or not ch['name'].strip():
            continue  # no name: not a roster entry the API returned in full
        key = slug.lower()
        if key in skip or key in out:
            continue
        out[key] = (key, ch.get('name'), ch.get('surname'), level)
    return [out[k] for k in sorted(out)]
