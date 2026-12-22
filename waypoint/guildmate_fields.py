"""Guildmate public-data gate (hard rule 5): closed nested shapes, one per sink. project(obj, kind) keeps only
what the shape names at every depth (None stays None); check(obj, kind) raises GuildmateFieldError unless project(obj, kind) == obj. External or old stored data is projected, never raised on. No denylist, no file I/O."""
import json
SCALAR, _DROP = 'scalar', object()
class GuildmateFieldError(Exception): pass  # code-built guildmate data outside its closed shape
def _shape(x):  # JSON text: 0 = scalar leaf, {...} = exact keys, [...] = element shape
    x = json.loads(x) if isinstance(x, str) else x
    if isinstance(x, dict): return {k: _shape(v) for k, v in x.items()}
    return [_shape(x[0])] if isinstance(x, list) else SCALAR
_ATT = '{"chain":0,"steps_done":0,"total":0,"last_step":{"id":0,"name":0,"unverified":0}}'
_PROFS = '[{"name":0,"kind":0,"skill":0,"max":0,"reci' + 'pes":0}]'
_ST = '{"profile":0,"professions":0,"quests/completed":0}'
_SNAP = '{"id":0,"class":0,"last_login_ct":0,"attunement":' + _ATT + ',"statuses":' + _ST + '}'
_RAWP = ('[{"profession":{"name":0,"id":0},"skill_points":0,"max_skill_points":0,"known_recipes":[{"name":0,"id":0}],' '"tiers":[{"tier":{"name":0,"id":0},"skill_points":0,"max_skill_points":0,"known_recipes":[{"name":0,"id":0}]}]}]')
PRIVATE_COLUMNS = ('gold_copper', 'legacy_ids_json', 'legacy_count', 'last_level_up_at')
SHAPES = {k: _shape(v) for k, v in {
    'raw profile': '{"id":0,"name":0,"surname":0,"level":0,"last_login_timestamp":0,"equipped_item_level":0,"average_item_level":0,"character_class":{"name":0,"id":0}}',
    'raw professions': '{"primaries":' + _RAWP + ',"secondaries":' + _RAWP + '}', 'raw attunement': '{"quests":[{"name":0,"id":0}]}',
    'report entry': '{"id":0,"name":0,"surname":0,"level":0,"class":0,"ilvl":0,"last_login_ct":0,"owner":0,"professions":'
                    + _PROFS + ',"attunement":' + _ATT + ',"statuses":' + _ST + '}',
    'report failure': '{"status":0,"owner":0,"why":0}', 'snapshot extra': _SNAP, 'condensed extra': '{"condensed_from":0,"level":0,"ilvl":0}',
    'stored extra': _SNAP[:-1] + ',"condensed_from":0,"level":0,"ilvl":0}',
    'journey extra': '{"class":0,"first_seen":0,"last_login_ct":0,"last_snapshot_at":0,"attunement":' + _ATT + '}',
    'journey row': '{"character_id":0,"owner":0,"name":0,"surname":0,"class":0,"level":0,"ilvl":0,"gold_copper":0,"professions_json":0,'
                   '"legacy_ids_json":0,"legacy_count":0,"first_seen":0,"last_login_ct":0,"last_level_up_at":0,"last_snapshot_at":0,"attunement_json":0}',
    'journey file': '{"character_id":0,"owner":0,"name":0,"surname":0,"slug":0,"class":0,"level":0,"ilvl":0,"last_login_ct":0,"professions":'
                    + _PROFS + ',"attunement":' + _ATT + '}',
    'professions': _PROFS, 'attunement': _ATT}.items()}
def project(obj, kind):
    shape = SHAPES[kind] if isinstance(kind, str) else kind
    def walk(o, sh):
        if o is None: return None
        if sh == SCALAR: return o if isinstance(o, (str, int, float, bool)) else _DROP
        if isinstance(sh, list):
            return [p for p in (walk(x, sh[0]) for x in o) if p is not _DROP] if isinstance(o, list) else _DROP
        if not isinstance(o, dict): return _DROP
        return {k: p for k, p in ((k, walk(o[k], sub)) for k, sub in sh.items() if k in o) if p is not _DROP}
    p = walk(obj, shape); return ([] if isinstance(shape, list) else {}) if p is _DROP else p
def _loads(text):
    try: return json.loads(text)
    except (TypeError, ValueError): return _DROP
def project_json(text, kind):
    data = _loads(text) if text is not None else None
    return json.dumps(project(data, kind), sort_keys=True) if data is not None and data is not _DROP else None
def check(obj, kind):
    ok = project(obj, kind) == obj
    if kind == 'journey row':
        ok = ok and isinstance(obj, dict) and all(obj.get(c) is None for c in PRIVATE_COLUMNS)
        for col, sub in (('professions_json', 'professions'), ('attunement_json', 'attunement')):
            text = obj.get(col) if isinstance(obj, dict) else None
            data = _loads(text) if text is not None else None
            ok = ok and data is not _DROP and (data is None or project(data, sub) == data)
    if not ok: raise GuildmateFieldError(f'guildmate data outside the closed shape: {kind}')
    return obj
