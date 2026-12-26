"""Guild roster auto-add for scripts/blizzard_pull.py (LED-41 S2; KITGUIDE Ring 1 Coach, section 3 hard rule 5).

Roster members strictly above roster_level_above (config/guildmates.json, default 25; env WAYPOINT_GUILDMATE_LEVEL_ABOVE
overrides) become tracked guildmates, at most max_new_per_run new ones a run. Reads go through waypoint.guarded_fs.
No network, no DB.
"""
import json
import os
import re

from waypoint import guarded_fs

DEFAULTS = {'roster_level_above': 25, 'max_new_per_run': 40}
ENV_LEVEL_ABOVE = 'WAYPOINT_GUILDMATE_LEVEL_ABOVE'
CONFIG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config', 'guildmates.json')


def _pos_int(v, key):
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        raise ValueError(f'{key} must be an integer >= 1')
    return v


def load_guildmate_config(path=None):
    """-> {'roster_level_above', 'max_new_per_run'}. Missing file: DEFAULTS. A bad file or value raises ValueError
    (never echoing the value); a credential denial propagates."""
    try:
        with guarded_fs.open(CONFIG if path is None else path, encoding='utf-8', what='guildmate config') as fh:
            data = json.load(fh)
    except FileNotFoundError:
        data = {}
    except guarded_fs.CredentialPathDenied:
        raise
    except (OSError, ValueError, RecursionError):
        raise ValueError('config/guildmates.json is not readable JSON') from None
    if not isinstance(data, dict):
        raise ValueError('config/guildmates.json must be a JSON object')
    if set(data) - set(DEFAULTS):
        raise ValueError(f'config/guildmates.json: unknown key (allowed: {", ".join(DEFAULTS)})')
    cfg = {key: _pos_int(data.get(key, DEFAULTS[key]), key) for key in DEFAULTS}
    env = os.environ.get(ENV_LEVEL_ABOVE, '').strip()
    if env:
        if not re.fullmatch(r'[0-9]{1,9}', env):
            raise ValueError(f'{ENV_LEVEL_ABOVE} must be an integer >= 1')
        cfg['roster_level_above'] = _pos_int(int(env), ENV_LEVEL_ABOVE)
    return cfg


def roster_members(roster):
    """The roster's well-formed members (objects whose 'character' is an object), or None when the roster is unusable
    (a body that is not an object, or members that is not a list). [] is a usable, empty roster."""
    members = roster.get('members') if isinstance(roster, dict) else None
    if not isinstance(members, list):
        return None
    return [m for m in members if isinstance(m, dict) and isinstance(m.get('character'), dict)]


def select_roster_guildmates(members, level_above, exclude):
    """-> sorted lower-case slugs of members with an int (not bool) level > level_above, a string name and a safe slug
    (a letter or digit first, then letters, digits, - or _), not in exclude. Duplicates collapse."""
    skip = {str(s).lower() for s in exclude}
    out = set()
    for m in roster_members({'members': members}) or []:
        ch = m['character']
        level, slug, name = ch.get('level'), ch.get('slug'), ch.get('name')
        if isinstance(level, bool) or not isinstance(level, int) or level <= level_above:
            continue
        if not isinstance(name, str) or not name.strip() or not isinstance(slug, str):
            continue
        if re.fullmatch(r'[^\W_][\w-]*', slug.lower()) and slug.lower() not in skip:
            out.add(slug.lower())
    return sorted(out)
