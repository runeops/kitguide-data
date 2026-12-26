#!/usr/bin/env python3
"""Waypoint: Blizzard API pull for WoW Forever (US).

Reads BLIZZARD_CLIENT_ID / BLIZZARD_CLIENT_SECRET from the environment.
Never prints, logs or stores the secret or the access token.

Forever API facts (verified 2026-11-23):
  - no realms: character path is /profile/wow/character/{first}-{surname} (lowercase)
  - namespaces: profile-forever-us, static-forever-us, dynamic-forever-us (rulesets, not realms)
  - characters below level 10 (or hidden by privacy) return 404
  - guild: /data/wow/guild/{slug}[/roster] on profile-forever-us
  - encounters/dungeons returns only _links (no dungeon progress) as of 2026-11-23;
    use achievements/statistics (dungeon entries, boss kills) for dungeon history
  - Legacy categories held 135 achievement ids >= 61000 on 2026-11-23 (more than the 65 challenges shown in game)

Guild slug: $WAYPOINT_GUILD_SLUG, else {"slug": "..."} in config/guild.local.json (gitignored;
see config/guild.local.json.example). Neither set: the guild and roster calls are skipped and
summary.json says guild "not configured". The slug is never printed.

Usage:
  python3 scripts/blizzard_pull.py              # all tracked chars + guild roster
  python3 scripts/blizzard_pull.py arbrook-rosandale guildmate-d   # just these
  --no-db  skip DB writes   --date YYYY-MM-DD  raw folder name (default today)
  --tracked-characters PATH  the owner's roster (default config/tracked_characters.json)
Guild roster auto-add (LED-41 S2): a default run also pulls guild roster members strictly above
config/guildmates.json roster_level_above (env WAYPOINT_GUILDMATE_LEVEL_ABOVE overrides) as new
guildmates, unless OWNER's or already a target; more than max_new_per_run new ones exits before any pull.
Default targets (T-005): the owner's roster from config/tracked_characters.json (the
same list the PC snapshot uses; names matched case-insensitively) plus every
owner='guildmate' row. A characters row in neither (deleted Quillmere) is history
only, not pulled; a roster name with no characters row is printed as a warning.
Without --no-db the run first seeds missing roster characters in `characters`
(waypoint.roster, INSERT only). A 404 (under level 10 or hidden) is recorded in
summary.json and is not a failure; no snapshot row is written for it.
Explicit slugs skip the roster's names (the roster file must still load and carry an owner): a slug with a characters row keeps that
row's owner (an off-roster the owner row such as Quillmere is pulled as the owner's),
an unknown slug is pulled as a guildmate (as before).
--no-db (T-005 change, scope 4): still never writes, but the default target set
is the roster-filtered one above and nothing is seeded, so a roster character
missing from the database is not pulled in --no-db until a DB run seeds it.
Output: raw/blizzard-api/<date>/<slug>/<doc>.json, snapshots rows source='blizzard-api',
        summary at raw/blizzard-api/<date>/summary.json
Guildmates (owner='guildmate') fetch profile, professions, and completed quests.
They store level, class, professions, last login, item level, Onyxia attunement
progress, and name/ids. The full completed-quest list is discarded after the
attunement ids are extracted. Cleanup prunes raw API folders older than 30 days,
strips leftover guildmate detail, and upserts journey summaries.
"""
import functools, io, os, sys, json, time, sqlite3, datetime, re
import requests
from zoneinfo import ZoneInfo
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from onyxia_attunement import attunement_from_docs, label as attune_label, slim_completed_quests
from waypoint import guarded_fs, legacy_points, path_deny, roster as roster_seed, tracked_items
from waypoint import guildmate_fields as gf
from waypoint import guildmate_select as gsel
from waypoint.daily_snapshot import InputRefused, check_input_path

CT = ZoneInfo('America/Chicago')

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(BASE, 'waypoint.db')
HOST = 'https://us.api.blizzard.com'
NS_PROFILE, NS_STATIC = 'profile-forever-us', 'static-forever-us'
PACE = 1.0
SUBDOCS = ['equipment', 'statistics', 'specializations', 'professions', 'achievements',
           'achievements/statistics', 'titles', 'reputations', 'quests', 'quests/completed',
           'collections', 'encounters', 'encounters/dungeons', 'encounters/raids',
           'pvp-summary', 'appearance', 'status', 'character-media']
# Guildmates: level, class, professions, last login, item level, and
# Onyxia attunement progress (from profile + a slim completed-quests fetch).
GUILDMATE_SUBDOCS = ['professions', 'quests/completed']
GUILDMATE_RAW_KEEP = frozenset({'profile.json', 'professions.json', 'attunement.json'})
RETENTION_DAYS = 30
DB_LOCK_TIMEOUT_S = 30  # wait this long for another writer (e.g. a second blizzard_pull) before giving up
JOURNEY_SOURCE = 'journey-summary'
# Legacy challenge achievements live under this category name in the static data
# Forever's achievement root categories ARE the 6 Legacy challenge categories (65 at launch)
LEGACY_CAT_HINT = re.compile(r'^(Classes|Tradeskills|Dungeons|Raids|Player vs\. Player|Adventure)$')

LEGACY_TABLE = None  # config/legacy_points.json, loaded once (waypoint.legacy_points); tests inject a synthetic one

def _legacy_table():
    global LEGACY_TABLE
    if LEGACY_TABLE is None: LEGACY_TABLE = legacy_points.load()
    return LEGACY_TABLE

S = requests.Session()
_last = [0.0]

def guild_slug():
    """WAYPOINT_GUILD_SLUG, else config/guild.local.json's "slug", else None (missing, null or blank
    is not configured). Errors never echo the value."""
    slug = os.environ.get('WAYPOINT_GUILD_SLUG', '').strip()
    if not slug:
        try:
            with guarded_fs.open(os.path.join(BASE, 'config', 'guild.local.json'), encoding='utf-8',
                                 what='guild slug') as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return None
        except guarded_fs.CredentialPathDenied: raise
        except ValueError:  # bad JSON or encoding
            data = None
        slug = data.get('slug') if isinstance(data, dict) else 0  # 0: not a dict, fails below
        if slug is None or (isinstance(slug, str) and not slug.strip()):
            return None
        slug = slug.strip() if isinstance(slug, str) else ''
    if not re.fullmatch(r'[\w-]+', slug):
        sys.exit('blizzard_pull: guild slug must be letters, digits, - or _ (set WAYPOINT_GUILD_SLUG or '
                 'config/guild.local.json {"slug": "..."}, or delete that file)')
    return slug

def _token():
    cid, sec = os.environ.get('BLIZZARD_CLIENT_ID'), os.environ.get('BLIZZARD_CLIENT_SECRET')
    if not cid or not sec:
        sys.exit('BLIZZARD_CLIENT_ID / BLIZZARD_CLIENT_SECRET not set')
    r = requests.post('https://oauth.battle.net/token', data={'grant_type': 'client_credentials'},
                      auth=(cid, sec), timeout=20)
    if r.status_code != 200:
        sys.exit(f'token request failed: HTTP {r.status_code}')
    S.headers['Authorization'] = 'Bearer ' + r.json()['access_token']

def get(path, ns, **params):
    wait = PACE - (time.time() - _last[0])
    if wait > 0: time.sleep(wait)
    params.update(namespace=ns, locale='en_US')
    if path.startswith('http'):
        # Never send the bearer token anywhere but the Blizzard API host.
        if not path.startswith(HOST + '/'):
            return 0, {'error': 'refused non-API host'}, None
        url = path.split('?')[0]
    else:
        url = HOST + path
    for attempt in range(3):
        _last[0] = time.time()
        try:
            r = S.get(url, params=params, timeout=30)
        except requests.RequestException as e:
            time.sleep(2); continue
        if r.status_code == 429 or (r.status_code >= 500 and attempt < 2):
            time.sleep(3 * (attempt + 1)); continue
        try: body = r.json()
        except ValueError: body = None
        return r.status_code, body, r.headers.get('last-modified')
    return 0, {'error': 'request failed'}, None

def load_roster(path, need_roster=True):
    """-> (The owner's roster ((name, surname), ...), config class/race/faction for the seed) from
    config/tracked_characters.json or PATH; exits on a bad file."""
    if path is not None: path_deny.check_path(path, what='--tracked-characters')  # "" is the cwd; ahead of check_input_path
    try:
        if path is not None:
            check_input_path(path, '--tracked-characters')
        tracked_items.load_owner(path)  # first, one loader for the owner: a roster without one fails here, before login and before any --no-db branch
        if not need_roster:
            return None, None
        return roster_seed.load(path), roster_seed.load_details(path)
    except InputRefused:  # one generic line, exit 2, never the path part
        raise path_deny.CredentialPathDenied('--tracked-characters', GENERIC_RULE) from None
    except tracked_items.TrackedConfigDenied: raise  # a denied roster (e.g. the default local one) exits 2 via the decorator
    except tracked_items.TrackedConfigError as e:
        sys.exit(f'roster: {e}')

def default_targets(con, roster=None):
    """US rows that are in the owner's roster or owned by a guildmate. roster=None: every US row (old behavior)."""
    rows = con.execute("SELECT id,name,surname,owner FROM characters WHERE region='us'").fetchall()
    keep = None if roster is None else {(n.lower(), s.lower()) for n, s in roster}
    if keep is not None:
        have = {((n or '').lower(), (s or '').lower()) for _, n, s, _ in rows}
        for n, s in roster:
            if (n.lower(), s.lower()) not in have:
                print(f'roster: {n} {s} is not in characters; not pulled (a DB run seeds it)')
    return [(cid, f'{n}-{s}'.lower().replace(' ', '-'), owner) for cid, n, s, owner in rows
            if s and (keep is None or owner == 'guildmate' or (n.lower(), s.lower()) in keep)]

def ensure_char(con, first, surname, owner, cls=None, race=None, faction=None):
    row = con.execute("SELECT id FROM characters WHERE name=? AND surname=? AND region='us'", (first, surname)).fetchone()
    if row: return row[0]
    cur = con.execute("INSERT INTO characters(name,surname,region,owner,class,race,faction) VALUES(?,?,?,?,?,?,?)",
                      (first, surname, 'us', owner, cls, race, faction))
    return cur.lastrowid

GENERIC_RULE = 'a path component looks like a credential/config location'
def _entries(folder, what):
    path_deny.check_path(folder, what=what)
    names = sorted(guarded_fs.listdir(folder, what=what)) if guarded_fs.isdir(folder, what=what) else []
    for name in names: path_deny.check_path(os.path.join(folder, name), what=what)
    return names
def _tree(folder, what, remove=False):
    for name in _entries(folder, what):
        child = os.path.join(folder, name)
        if not guarded_fs.islink(child, what=what) and guarded_fs.isdir(child, what=what): _tree(child, what, remove)
        elif remove: guarded_fs.unlink(child, what=what)
    if remove: os.rmdir(folder)
def _write_json(path, doc, what, indent=1, sort_keys=False, newline=False):
    """The one JSON writer: a temp file in the same folder, then guarded_fs.replace, so a link or hard link at path is
    replaced by a new regular file and never written through. The temp file is removed on any error."""
    path_deny.check_path(path, what=what)  # refused before any temp file is made
    fd, tmp = guarded_fs.mkstemp(os.path.dirname(path), suffix='.tmp', what=what)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(doc, f, indent=indent, sort_keys=sort_keys)
            if newline:
                f.write('\n')
        os.chmod(tmp, 0o644)
        guarded_fs.replace(tmp, path, what=what)
    except BaseException:
        if os.path.exists(tmp):
            guarded_fs.unlink(tmp, what=what)
        raise
def save(outdir, slug, doc, body):
    d = os.path.join(outdir, slug)
    if guarded_fs.islink(d, what='raw output'):
        guarded_fs.unlink(d, what='raw output')  # a symlinked character folder: the link, never its target
    guarded_fs.makedirs(d, exist_ok=True, what='raw output')
    _write_json(os.path.join(d, doc.replace('/', '_') + '.json'), body, 'raw output')

_ach_cat_cache = {}
def legacy_ids(outdir):
    """Return {achievement_id: name} for achievements in a Legacy category (static data)."""
    if _ach_cat_cache: return _ach_cat_cache
    st, idx, _ = get('/data/wow/achievement-category/index', NS_STATIC)
    if st != 200 or not idx: return _ach_cat_cache
    save(outdir, '_static', 'achievement-category-index', idx)
    cats = idx.get('root_categories', [])
    seen = set()
    keep = lambda i, t=_legacy_table(): i >= 61000 or i in t['points'] or i in t['zero_point_ids']  # noqa: E731  (684)
    for c in cats:
        if c['id'] in seen or not LEGACY_CAT_HINT.search(c.get('name', '')): continue
        seen.add(c['id'])
        st, cat, _ = get(f"/data/wow/achievement-category/{c['id']}", NS_STATIC)
        if st != 200: continue
        save(outdir, '_static', f"achievement-category-{c['id']}", cat)
        for a in cat.get('achievements', []):
            if keep(a['id']): _ach_cat_cache[a['id']] = a['name']  # other <61000 = classic Explore-zone achievements
        for sub in cat.get('subcategories', []):
            st, sc, _ = get(f"/data/wow/achievement-category/{sub['id']}", NS_STATIC)
            if st == 200:
                save(outdir, '_static', f"achievement-category-{sub['id']}", sc)
                for a in sc.get('achievements', []):
                    if keep(a['id']): _ach_cat_cache[a['id']] = a['name']
    return _ach_cat_cache

def ms_to_ct(ms):
    if not ms: return None
    try:
        return datetime.datetime.fromtimestamp(ms / 1000, tz=CT).strftime('%Y-%m-%d %H:%M CT')
    except (TypeError, ValueError, OverflowError, OSError):  # not a usable timestamp (Windows: OSError when out of range)
        return None

def summarize(docs, legacy, table=None):
    p = docs.get('profile') or {}
    out = {'id': p.get('id'), 'name': p.get('name'), 'surname': p.get('surname'),
           'level': p.get('level'), 'experience': p.get('experience'),
           'ilvl_avg': p.get('average_item_level'), 'ilvl_equipped': p.get('equipped_item_level'),
           'class': (p.get('character_class') or {}).get('name'), 'race': (p.get('race') or {}).get('name'),
           'faction': (p.get('faction') or {}).get('name'), 'guild': (p.get('guild') or {}).get('name'),
           'ruleset': (p.get('ruleset') or {}).get('name'),
           'active_spec': (p.get('active_spec') or {}).get('name'),
           'last_login_ct': ms_to_ct(p.get('last_login_timestamp')),
           'achievement_points': p.get('achievement_points')}
    # A sub-document that was not fetched is unknown (None), never zero/empty,
    # so a failed request cannot look like lost progress in a later comparison.
    a = docs.get('achievements')
    done = [x for x in (a or {}).get('achievements', []) if x.get('completed_timestamp')]
    out['achievements_completed'] = len(done) if a is not None else None
    # Legacy POINTS: point-awarding catalog ids only ({id, name, at}; points recomputed from the allowlist on read).
    # An id on neither allowlist table is unknown: legacy_completed None, legacy_unknown kept in memory (main pops it).
    out['legacy_completed'] = None
    if a is not None and legacy:
        table = table or _legacy_table()
        leg = [x for x in done if x['id'] in legacy]
        try:
            legacy_points.score([x['id'] for x in leg], table)
            out['legacy_completed'] = sorted(
                [{'id': x['id'], 'name': (x.get('achievement') or {}).get('name'), 'at': ms_to_ct(x['completed_timestamp'])}
                 for x in leg if x['id'] in table['points']], key=lambda r: r['at'] or '')
        except legacy_points.LegacyPointsError as e:
            out['legacy_unknown'] = e.ids
    out['recent_achievements'] = sorted(
        [{'id': x['id'], 'name': (x.get('achievement') or {}).get('name'), 'at': ms_to_ct(x['completed_timestamp'])}
         for x in done], key=lambda r: r['at'] or '', reverse=True)[:8]
    q = docs.get('quests/completed')
    out['quests_completed'] = len(q.get('quests', [])) if q is not None else None
    ql = docs.get('quests')
    out['quests_in_log'] = len(ql.get('in_progress', [])) if ql is not None else None
    pr = docs.get('professions')
    profs = []
    for kind in ('primaries', 'secondaries'):
        for e in (pr or {}).get(kind, []) or []:
            name = (e.get('profession') or {}).get('name')
            if e.get('tiers'):
                for t in e['tiers']:
                    profs.append({'name': name, 'kind': kind,
                                  'skill': t.get('skill_points', e.get('skill_points')),
                                  'max': t.get('max_skill_points', e.get('max_skill_points')),
                                  'recipes': len(t.get('known_recipes', []) or [])})
            else:
                profs.append({'name': name, 'kind': kind,
                              'skill': e.get('skill_points'), 'max': e.get('max_skill_points'),
                              'recipes': len(e.get('known_recipes', []) or [])})
    out['professions'] = profs if pr is not None else None
    eq = docs.get('equipment')
    out['gear'] = None if eq is None else [{'slot': (i.get('slot') or {}).get('name'), 'name': i.get('name'),
                    'ilvl': (i.get('level') or {}).get('value'), 'quality': (i.get('quality') or {}).get('name'),
                    'id': (i.get('item') or {}).get('id')} for i in eq.get('equipped_items', [])]
    out['specializations'] = docs.get('specializations')
    pv = docs.get('pvp-summary') or {}
    out['pvp'] = {k: pv.get(k) for k in ('honorable_kills', 'pvp_rank', 'honor_level') if k in pv}
    enc = docs.get('encounters/dungeons') or {}
    out['dungeons'] = [{'name': (e.get('instance') or {}).get('name'),
                        'modes': [{'mode': (m.get('difficulty') or {}).get('name'),
                                   'progress': m.get('progress', {}).get('completed_count'),
                                   'total': m.get('progress', {}).get('total_count'),
                                   'kills': sum(x.get('completed_count', 0) for x in m.get('progress', {}).get('encounters', []))}
                                  for m in e.get('modes', [])]}
                       for x in enc.get('expansions', []) for e in x.get('instances', [])]
    rep = docs.get('reputations') or {}
    # id and raw (absolute) are kept for daily_snapshot --blizzard-dir; value/max are within the level.
    out['reputations'] = [{'name': (r.get('faction') or {}).get('name'), 'id': (r.get('faction') or {}).get('id'),
                           'standing': (r.get('standing') or {}).get('name'), 'raw': (r.get('standing') or {}).get('raw'),
                           'value': (r.get('standing') or {}).get('value'), 'max': (r.get('standing') or {}).get('max')}
                          for r in rep.get('reputations', [])]
    ast = docs.get('achievements/statistics') or {}
    flat = {}
    def walk(c, path):
        for x in c.get('statistics', []):
            flat[path + ' | ' + x['name']] = x.get('quantity') if not x.get('description') else f"{x.get('quantity')} ({x['description']})"
        for sc in c.get('sub_categories', []): walk(sc, path + '/' + sc['name'])
    for c in ast.get('categories', []): walk(c, c['name'])
    out['stats'] = flat
    stt = docs.get('status') or {}
    out['status'] = {k: stt.get(k) for k in ('is_valid',) if k in stt}
    return out

def pull_char(slug, outdir, subdocs=None, slim_attunement_quests=False):
    if subdocs is None:
        subdocs = SUBDOCS
    st, prof, lm = get(f'/profile/wow/character/{slug}', NS_PROFILE)
    if st != 200:
        return st, None
    if slim_attunement_quests:  # a guildmate: external bodies are projected to their closed shapes, never raised on
        if not isinstance(prof, dict):
            return 200, None  # F11: a 200 profile that is not an object is a failed pull; nothing is written
        fac = prof.get('faction')
        faction = fac.get('name') if isinstance(fac, dict) and isinstance(fac.get('name'), str) else None  # memory only (assumption 5)
        prof = gf.project(prof, 'raw profile')
    docs = {'profile': prof}
    save(outdir, slug, 'profile', prof)
    statuses = {'profile': st}
    for d in subdocs:
        s2, body, _ = get(f'/profile/wow/character/{slug}/{d}', NS_PROFILE)
        statuses[d] = s2
        if s2 == 200 and body is not None:
            if slim_attunement_quests and not isinstance(body, dict):
                continue  # a non-object guildmate sub-document is not fetched: unknown, never empty; not saved
            if slim_attunement_quests and d == 'quests/completed':
                # Never write the full completed-quest list for a guildmate.
                body = gf.project(slim_completed_quests(body), 'raw attunement')
                docs[d] = body
                save(outdir, slug, 'attunement', body)
                continue
            if slim_attunement_quests and d == 'professions':
                body = gf.project(body, 'raw professions')
            docs[d] = body; save(outdir, slug, d, body)
    docs['_statuses'] = statuses; docs['_last_modified'] = lm
    if slim_attunement_quests:
        docs['_faction'] = faction
    return 200, docs

def _j(v):
    """JSON for a column, or SQL NULL when the value is unknown."""
    return None if v is None else json.dumps(v)

def slug_of(name, surname):
    return f'{name}-{surname}'.lower().replace(' ', '-') if surname else (name or '').lower()

def journey_schema_sql():
    return """
CREATE TABLE IF NOT EXISTS journey_summaries (
  character_id INTEGER PRIMARY KEY REFERENCES characters(id),
  owner TEXT,
  name TEXT,
  surname TEXT,
  class TEXT,
  level INTEGER,
  ilvl REAL,
  gold_copper INTEGER,
  professions_json TEXT,
  legacy_ids_json TEXT,
  legacy_count INTEGER,
  first_seen TEXT,
  last_login_ct TEXT,
  last_level_up_at TEXT,
  last_snapshot_at TEXT,
  attunement_json TEXT
);
"""

def companion_views_sql():
    return """
CREATE VIEW IF NOT EXISTS v_companion_characters AS
SELECT id, name, surname, region, owner, class, race, faction, nickname, first_seen
FROM characters;

CREATE VIEW IF NOT EXISTS v_companion_latest AS
SELECT id, character_id, taken_at, source, level, ilvl, gold_copper, professions_json, is_summary, extra_json
FROM (
  SELECT s.id, s.character_id, s.taken_at, s.source, s.level, s.ilvl, s.gold_copper,
         s.professions_json, s.is_summary, s.extra_json,
         ROW_NUMBER() OVER (PARTITION BY s.character_id ORDER BY s.taken_at DESC, s.id DESC) AS rn
  FROM snapshots s
  WHERE s.source NOT IN ('journey-summary', 'pc-inventory')
) x WHERE rn = 1;

CREATE VIEW IF NOT EXISTS v_companion_trends AS
SELECT s.character_id, s.taken_at, s.source, s.level, s.ilvl, s.gold_copper, s.id AS snapshot_id
FROM snapshots s
WHERE s.source != 'journey-summary'
  AND (s.level IS NOT NULL OR s.ilvl IS NOT NULL OR s.gold_copper IS NOT NULL);

CREATE VIEW IF NOT EXISTS v_companion_weekly AS
SELECT w.id, w.character_id, w.reset_week, w.item, w.status, w.detail, w.recorded_at
FROM weekly_status w;

CREATE VIEW IF NOT EXISTS v_companion_watched AS
SELECT item_id, name, reason, added_at FROM watched_items;
"""

def _has_column(con, table, col):
    return any(r[1] == col for r in con.execute(f'PRAGMA table_info({table})'))

def ensure_schema(con):
    """Additive: journey summary table and companion read-model views. Never drops or rewrites data."""
    con.executescript(journey_schema_sql())
    if not _has_column(con, 'journey_summaries', 'attunement_json'):
        con.execute('ALTER TABLE journey_summaries ADD COLUMN attunement_json TEXT')
    # Views: recreate so a later schema tweak on a fresh box is not stuck on IF NOT EXISTS.
    for view in ('v_companion_characters', 'v_companion_latest', 'v_companion_trends',
                 'v_companion_weekly', 'v_companion_watched'):
        con.execute(f'DROP VIEW IF EXISTS {view}')
    con.executescript(companion_views_sql())

def _legacy_from_extra(extra):
    if not extra:
        return None, None
    try:
        data = json.loads(extra) if isinstance(extra, str) else extra
    except (TypeError, ValueError):
        return None, None
    done = data.get('legacy_completed') if isinstance(data, dict) else None
    if done is None:
        return None, None
    try:  # points from the allowlist, never len(ids): rows stored before it listed zero-point ids too
        return legacy_points.score_entries(done, _legacy_table())
    except legacy_points.LegacyPointsError as e:
        print(f'journey summary: Legacy unknown: {e}', file=sys.stderr)
        return None, None

def _latest_value(con, cid, column, extra_pred=''):
    # Real snapshots only: a journey-summary row is this rebuild's own earlier output (stale-gold fix).
    row = con.execute(
        f"SELECT {column} FROM snapshots WHERE character_id=? AND {column} IS NOT NULL AND source != ? {extra_pred} "
        "ORDER BY taken_at DESC, id DESC LIMIT 1", (cid, JOURNEY_SOURCE)).fetchone()
    return row[0] if row else None

def build_journey_row(con, cid, name, surname, owner, cls, first_seen):
    latest = con.execute(
        "SELECT taken_at, source, level, ilvl, gold_copper, professions_json, extra_json "
        "FROM snapshots WHERE character_id=? AND source != ? "
        "ORDER BY taken_at DESC, id DESC LIMIT 1", (cid, JOURNEY_SOURCE)).fetchone()
    taken_at = latest[0] if latest else None
    level = _latest_value(con, cid, 'level')
    levels = con.execute(
        "SELECT taken_at, level FROM snapshots WHERE character_id=? AND level IS NOT NULL "
        "AND source != ? ORDER BY taken_at ASC, id ASC", (cid, JOURNEY_SOURCE)).fetchall()
    last_level_up = None
    prev = None
    for at, lv in levels:
        if prev is not None and lv > prev:
            last_level_up = at
        prev = lv
    last_login = None
    legacy_ids, legacy_count, legacy_seen = None, None, False
    attune = None
    extras = con.execute(
        "SELECT extra_json FROM snapshots WHERE character_id=? AND extra_json IS NOT NULL "
        "AND source != ? ORDER BY taken_at DESC, id DESC", (cid, JOURNEY_SOURCE)).fetchall()
    for (ex,) in extras:
        try:
            data = json.loads(ex)
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        if last_login is None and data.get('last_login_ct'):
            last_login = data['last_login_ct']
        if not legacy_seen and 'legacy_completed' in data:  # newest pull decides; null there is unknown, no older count
            legacy_ids, legacy_count = _legacy_from_extra(ex); legacy_seen = True
        if attune is None and data.get('attunement') is not None:
            attune = data['attunement']
        if last_login is not None and legacy_seen and attune is not None:
            break
    attune_json = None if attune is None else json.dumps(attune, sort_keys=True)
    if owner == 'guildmate':
        # S1a's projection gives the compact canonical JSON text the journey row shape expects.
        texts = {'professions_json': _latest_value(con, cid, 'professions_json'), 'attunement_json': attune_json}
        canon = gf.project(texts, 'journey row')
        return gf.check({
            'character_id': cid, 'owner': owner, 'name': name, 'surname': surname,
            'class': cls, 'level': level,
            'ilvl': _latest_value(con, cid, 'ilvl'),
            'gold_copper': None,
            'professions_json': canon.get('professions_json'),
            'legacy_ids_json': None, 'legacy_count': None,
            'first_seen': first_seen, 'last_login_ct': last_login,
            'last_level_up_at': None, 'last_snapshot_at': taken_at,
            'attunement_json': canon.get('attunement_json'),
        }, 'journey row')
    return {
        'character_id': cid, 'owner': owner, 'name': name, 'surname': surname,
        'class': cls, 'level': level,
        'ilvl': _latest_value(con, cid, 'ilvl'),
        'gold_copper': _latest_value(con, cid, 'gold_copper'),
        'professions_json': _latest_value(con, cid, 'professions_json'),
        'legacy_ids_json': None if legacy_ids is None else json.dumps(legacy_ids),
        'legacy_count': legacy_count,
        'first_seen': first_seen, 'last_login_ct': last_login,
        'last_level_up_at': last_level_up, 'last_snapshot_at': taken_at,
        'attunement_json': attune_json,
    }


def upsert_journey_summaries(con):
    rows = con.execute(
        "SELECT id, name, surname, owner, class, first_seen FROM characters ORDER BY id").fetchall()
    built = []
    for cid, name, surname, owner, cls, first_seen in rows:
        rec = build_journey_row(con, cid, name, surname, owner, cls, first_seen)
        built.append(rec)
        con.execute(
            """INSERT INTO journey_summaries(
                   character_id, owner, name, surname, class, level, ilvl, gold_copper,
                   professions_json, legacy_ids_json, legacy_count, first_seen,
                   last_login_ct, last_level_up_at, last_snapshot_at, attunement_json)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(character_id) DO UPDATE SET
                   owner=excluded.owner, name=excluded.name, surname=excluded.surname,
                   class=excluded.class, level=excluded.level, ilvl=excluded.ilvl,
                   gold_copper=excluded.gold_copper, professions_json=excluded.professions_json,
                   legacy_ids_json=excluded.legacy_ids_json, legacy_count=excluded.legacy_count,
                   first_seen=excluded.first_seen, last_login_ct=excluded.last_login_ct,
                   last_level_up_at=excluded.last_level_up_at, last_snapshot_at=excluded.last_snapshot_at,
                   attunement_json=excluded.attunement_json""",
            (rec['character_id'], rec['owner'], rec['name'], rec['surname'], rec['class'],
             rec['level'], rec['ilvl'], rec['gold_copper'], rec['professions_json'],
             rec['legacy_ids_json'], rec['legacy_count'], rec['first_seen'],
             rec['last_login_ct'], rec['last_level_up_at'], rec['last_snapshot_at'],
             rec.get('attunement_json')))
        extra = {k: rec[k] for k in ('class', 'legacy_ids_json', 'legacy_count', 'first_seen',
                                     'last_login_ct', 'last_level_up_at', 'last_snapshot_at')
                 if rec.get(k) is not None}
        if rec.get('attunement_json'):
            extra['attunement'] = json.loads(rec['attunement_json'])
        if rec['owner'] == 'guildmate':
            gf.check(extra, 'journey extra')
        if rec['legacy_ids_json'] is not None:
            extra['legacy_ids'] = json.loads(rec['legacy_ids_json'])
            extra.pop('legacy_ids_json', None)
        con.execute("DELETE FROM snapshots WHERE character_id=? AND source=?", (cid, JOURNEY_SOURCE))
        con.execute(
            """INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,gold_copper,
                   professions_json,is_summary,extra_json)
               VALUES(?,?,?,?,?,?,?,1,?)""",
            (cid, rec['last_snapshot_at'] or rec['first_seen'] or '1970-01-01 00:00:00',
             JOURNEY_SOURCE, rec['level'], rec['ilvl'], rec['gold_copper'],
             rec['professions_json'], json.dumps(extra, sort_keys=True)))
    return built

def write_journey_files(con):
    outdir = os.path.join(BASE, 'journey', 'summary')
    guarded_fs.makedirs(outdir, exist_ok=True, what='journey summary')
    rows = con.execute(
        """SELECT character_id, owner, name, surname, class, level, ilvl, gold_copper,
                  professions_json, legacy_ids_json, legacy_count, first_seen,
                  last_login_ct, last_level_up_at, last_snapshot_at, attunement_json
           FROM journey_summaries ORDER BY owner, name, surname, character_id""").fetchall()
    records = []
    for row in rows:
        rec = dict(zip(
            ['character_id', 'owner', 'name', 'surname', 'class', 'level', 'ilvl', 'gold_copper',
             'professions_json', 'legacy_ids_json', 'legacy_count', 'first_seen',
             'last_login_ct', 'last_level_up_at', 'last_snapshot_at', 'attunement_json'], row))
        slug = slug_of(rec['name'], rec['surname']) or str(rec['character_id'])
        out = {
            'character_id': rec['character_id'], 'owner': rec['owner'],
            'name': rec['name'], 'surname': rec['surname'], 'slug': slug,
            'class': rec['class'], 'level': rec['level'],
            'ilvl': rec['ilvl'], 'gold_copper': rec['gold_copper'],
            'professions': None if rec['professions_json'] is None else json.loads(rec['professions_json']),
            'legacy_ids': None if rec['legacy_ids_json'] is None else json.loads(rec['legacy_ids_json']),
            'legacy_count': rec['legacy_count'],
            'first_seen': rec['first_seen'], 'last_login_ct': rec['last_login_ct'],
            'last_level_up_at': rec['last_level_up_at'], 'last_snapshot_at': rec['last_snapshot_at'],
            'attunement': None if rec['attunement_json'] is None else json.loads(rec['attunement_json']),
        }
        if rec['owner'] == 'guildmate':
            out = gf.check({k: out[k] for k in (
                'character_id', 'owner', 'name', 'surname', 'slug', 'class', 'level', 'ilvl',
                'professions', 'last_login_ct', 'attunement')}, 'journey file')
        records.append(out)
        _write_json(os.path.join(outdir, slug + '.json'), out, 'journey summary', indent=2, sort_keys=True, newline=True)
    index = {'characters': records}
    _write_json(os.path.join(outdir, 'index.json'), index, 'journey summary', indent=2, sort_keys=True, newline=True)
    return outdir

def owner_slugs(con):
    """Slugs the pull treats as not a guildmate: same rows and slug rule as default_targets."""
    return {slug for _, slug, owner in default_targets(con, None) if owner != 'guildmate'}

def _iso_date_dir(name):
    return bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}', name))

def prune_raw(days=RETENTION_DAYS, now=None, keep=None):
    """Delete raw/blizzard-api/<YYYY-MM-DD>/ folders older than `days`. Returns removed names."""
    root = os.path.join(BASE, 'raw', 'blizzard-api')
    removed = []
    today = (now or datetime.datetime.now(CT)).date()
    cutoff = today - datetime.timedelta(days=days)
    for name in _entries(root, 'raw folder'):
        if not _iso_date_dir(name):
            continue
        if keep and name == keep:
            continue
        if datetime.date.fromisoformat(name) >= cutoff:
            continue
        path = os.path.join(root, name)
        if not guarded_fs.islink(path, what='raw folder') and guarded_fs.isdir(path, what='raw folder'):
            _tree(path, 'raw folder'); _tree(path, 'raw folder', remove=True); removed.append(name)
    return removed

def prune_gear_reports(days=RETENTION_DAYS, now=None):
    """30-day rule: reports/gear/<YYYY-MM-DD>.json (waypoint.gear_upgrades) holds equipped gear from
    the Blizzard API. A file goes once its date, or the oldest Blizzard API gear it used
    (equipped_as_of where equipped_source is blizzard-api), is more than `days` ago. Other entries in the folder are left alone."""
    root = os.path.join(BASE, 'reports', 'gear')
    removed = []
    cutoff = (now or datetime.datetime.now(CT)).date() - datetime.timedelta(days=days)
    for name in _entries(root, 'gear report'):
        path = os.path.join(root, name)
        m = re.fullmatch(r'(\d{4}-\d{2}-\d{2})\.json', name)
        if not m or guarded_fs.islink(path, what='gear report') or not guarded_fs.isfile(path, what='gear report'):
            continue
        try:
            oldest = datetime.date.fromisoformat(m.group(1))
        except ValueError:
            continue  # not a real date: not one of ours
        try:
            with guarded_fs.open(path, encoding='utf-8', what='gear report') as fh:
                doc = json.load(fh)
        except guarded_fs.CredentialPathDenied: raise
        except (OSError, ValueError):
            doc = None  # unreadable: the file date decides
        rows = doc.get('characters') if isinstance(doc, dict) else None
        for r in rows if isinstance(rows, list) else []:
            # Only Blizzard API gear is API-derived; an old addon gear scan never shortens the file's life.
            if not isinstance(r, dict) or r.get('equipped_source') != 'blizzard-api':
                continue
            as_of = r.get('equipped_as_of')
            if isinstance(as_of, str) and re.match(r'\d{4}-\d{2}-\d{2}', as_of):
                try:
                    oldest = min(oldest, datetime.date.fromisoformat(as_of[:10]))
                except ValueError:
                    pass
        if oldest < cutoff:
            guarded_fs.unlink(path, what='gear report')
            removed.append(name)
    return removed

def _slim_guildmate_summary_entry(entry):
    """A guildmate summary entry as its closed shape (report failure when it has 'why'); None when not an object."""
    kind = 'report failure' if isinstance(entry, dict) and 'why' in entry else 'report entry'
    return gf.project(entry, kind)

def _strip_guildmate_file(path, fn):
    """One entry of a guildmate raw folder: a kept regular file becomes its closed projection; anything else goes.
    A link is removed, never followed; a FIFO or other special file is removed, never opened."""
    what = 'guildmate raw'
    if guarded_fs.islink(path, what=what):
        guarded_fs.unlink(path, what=what)
        return
    if guarded_fs.isdir(path, what=what):
        _tree(path, what)
        _tree(path, what, remove=True)
        return
    if fn not in GUILDMATE_RAW_KEEP or not guarded_fs.isfile(path, what=what):
        guarded_fs.unlink(path, what=what)
        return
    try:
        with guarded_fs.open(path, encoding='utf-8', what=what) as f:
            body = json.load(f)
    except guarded_fs.CredentialPathDenied:
        raise
    except (OSError, ValueError, RecursionError):
        guarded_fs.unlink(path, what=what)  # cannot be read or parsed
        return
    slim = gf.project(body, 'raw ' + fn[:-5])
    if slim is None:
        guarded_fs.unlink(path, what=what)  # top level is not an object
    elif slim != body:
        _write_json(path, slim, what)

def strip_guildmate_raw(con):
    """Closed folder rule: in a dated folder every sub-folder but _guild, _static and OWNER slugs is guildmate data.
    Its kept files become their closed projection, everything else in it goes; links are removed, never followed.
    Guildmate summary entries become their closed projection; OWNER entries are left as they are."""
    owners = owner_slugs(con)
    root = os.path.join(BASE, 'raw', 'blizzard-api')
    for name in _entries(root, 'raw folder'):
        if not _iso_date_dir(name):
            continue
        date_dir = os.path.join(root, name)
        if not guarded_fs.isdir(date_dir, what='raw folder'):
            continue
        names = _entries(date_dir, 'raw folder')
        if guarded_fs.islink(date_dir, what='raw folder'):
            continue  # a symlinked dated folder: listed once for the credential check, never cleaned
        folders = []  # every candidate listed before the first change in this dated folder
        for sub in names:
            d = os.path.join(date_dir, sub)
            if sub in ('_guild', '_static') or sub.lower() in owners or not guarded_fs.isdir(d, what='guildmate raw'):
                continue
            folders.append((d, None if guarded_fs.islink(d, what='guildmate raw') else _entries(d, 'guildmate raw')))
        for d, files in folders:
            if files is None:
                guarded_fs.unlink(d, what='guildmate raw')  # a symlinked guildmate folder: the link, never its target
                continue
            for fn in files:
                _strip_guildmate_file(os.path.join(d, fn), fn)
        summary_path = os.path.join(date_dir, 'summary.json')
        if not guarded_fs.islink(summary_path, what='summary') and guarded_fs.isfile(summary_path, what='summary'):
            try:
                with guarded_fs.open(summary_path, what='summary') as f:
                    report = json.load(f)
            except guarded_fs.CredentialPathDenied: raise
            except OSError:
                continue  # cannot be read: left as it is
            except (ValueError, RecursionError):
                guarded_fs.unlink(summary_path, what='summary')  # cannot be parsed or too deep: fail closed, no dirty entry stays
                continue
            chars = report.get('characters') if isinstance(report, dict) else None
            if isinstance(chars, dict):
                changed = False
                for slug, entry in list(chars.items()):
                    if slug.lower() not in owners or (isinstance(entry, dict) and entry.get('owner') == 'guildmate'):
                        slim = _slim_guildmate_summary_entry(entry)
                        changed = changed or slim is None or slim != entry
                        if slim is None:
                            del chars[slug]
                        else:
                            chars[slug] = slim
                if changed:
                    try:
                        _write_json(summary_path, report, 'summary', newline=True)
                    except RecursionError:
                        guarded_fs.unlink(summary_path, what='summary')  # too deep to write back: fail closed, no dirty entry stays

def strip_guildmate_snapshots(con):
    """Old stored guildmate rows: extra and professions projected to their closed shapes (stored data, never raised on),
    gold, gear and talents NULL; then a level that is not an integer or an ilvl that is not finite becomes NULL."""
    ids = [r[0] for r in con.execute("SELECT id FROM characters WHERE owner='guildmate'")]
    if not ids:
        return
    qmarks = ','.join('?' * len(ids))
    rows = con.execute(
        f"SELECT s.id, s.source, s.is_summary, s.extra_json, s.professions_json, c.class FROM snapshots s "
        f"JOIN characters c ON c.id=s.character_id WHERE c.id IN ({qmarks}) AND s.source != ?",
        (*ids, JOURNEY_SOURCE)).fetchall()
    for sid, source, summary, extra, profs, cls in rows:
        slim = gf.project_json(extra, 'stored extra') or {}
        condensed = bool(summary) or 'condensed_from' in slim  # is_summary too: an unreadable extra on a condensed row
        if condensed:  # exactly its three keys; a dropped (wrong-typed) level or ilvl stays as null
            slim = {k: slim.get(k) for k in gf.SHAPES['condensed extra']}
            slim['condensed_from'] = slim['condensed_from'] or source
        else:
            slim = {k: v for k, v in slim.items() if v is not None}
        if cls and not slim.get('class') and not condensed:
            slim['class'] = cls
        con.execute(
            """UPDATE snapshots SET gold_copper=NULL, gear_json=NULL, talents_json=NULL,
               professions_json=?, extra_json=? WHERE id=?""",
            (_j(gf.project_json(profs, 'PROFS')), _j(slim) if slim else None, sid))
    # Typed columns, before any journey build: level an exact integer, ilvl a finite number (9e999 is SQLite's Inf).
    con.execute(
        f"UPDATE snapshots SET level=NULL WHERE character_id IN ({qmarks}) "
        "AND typeof(level) NOT IN ('integer', 'null')", ids)
    con.execute(
        f"UPDATE snapshots SET ilvl=NULL WHERE character_id IN ({qmarks}) "
        "AND (typeof(ilvl) NOT IN ('integer', 'real', 'null') OR ilvl IN (9e999, -9e999))", ids)

def condense_old(con, days=RETENTION_DAYS, now=None):
    """30-day rule: blizzard-api detail rows older than `days` are condensed (raw JSON dropped, is_summary=1)."""
    cutoff = ((now or datetime.datetime.now(CT)) - datetime.timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')
    con.execute("""UPDATE snapshots SET gear_json=NULL, talents_json=NULL, professions_json=NULL,
                   extra_json=json_object('condensed_from','blizzard-api','level',level,'ilvl',ilvl), is_summary=1
                   WHERE source='blizzard-api' AND is_summary=0 AND taken_at < ?""", (cutoff,))

def cleanup(con, days=RETENTION_DAYS, now=None, keep_raw=None):
    """Journey summary, 30-day condense + raw prune, and guildmate field stripping."""
    ensure_schema(con)
    strip_guildmate_raw(con)
    strip_guildmate_snapshots(con)
    upsert_journey_summaries(con)
    write_journey_files(con)
    condense_old(con, days=days, now=now)
    strip_guildmate_snapshots(con)
    # Re-upsert so a condensed row cannot wipe professions out of the durable summary
    # (summaries read the latest *non-null* professions/level, then we rewrite the files).
    upsert_journey_summaries(con)
    write_journey_files(con)
    removed = prune_raw(days=days, now=now, keep=keep_raw)
    prune_gear_reports(days=days, now=now)
    return removed

def _export_companion(con, roster_path=None):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'export_companion.py')
    path_deny.check_path(path, what='companion export script')
    if not guarded_fs.isfile(path, what='companion export script'):
        return
    import export_companion as mod; dest = os.path.join(BASE, 'companion', 'latest.json')
    mod.export_from_db(con, dest, roster_path=roster_path)
    print('companion:', os.path.relpath(dest, BASE))

def guildmate_public(summ, docs):
    statuses = (docs or {}).get('_statuses') or {}
    return {
        'id': summ.get('id'), 'name': summ.get('name'), 'surname': summ.get('surname'),
        'level': summ.get('level'), 'class': summ.get('class'),
        'ilvl': summ.get('ilvl_equipped'),
        'last_login_ct': summ.get('last_login_ct'),
        'professions': summ.get('professions'),
        'attunement': attunement_from_docs(docs, (docs or {}).get('_faction')),  # the in-memory faction (assumption 5)
        'owner': 'guildmate',
        'statuses': {k: statuses[k] for k in ('profile', 'professions', 'quests/completed') if k in statuses},
    }

def _guildmate_failure(st, why):
    return gf.check({'status': st, 'owner': 'guildmate', 'why': why}, 'report failure')

_BAD_RESPONSE = (TypeError, ValueError, LookupError, AttributeError, ArithmeticError, RecursionError)
def pull_guildmate(slug, outdir, legacy):
    """One guildmate, isolated: (status, checked report entry) or (status, checked failure entry). A bad API body is a
    failed pull for this guildmate only; a credential denial, an AssertionError or a GuildmateFieldError propagates."""
    st, pub = 200, None
    try:
        st, docs = pull_char(slug, outdir, subdocs=GUILDMATE_SUBDOCS, slim_attunement_quests=True)
        if st == 200 and docs is not None:
            pub = guildmate_public(summarize(docs, legacy), docs)
    except guarded_fs.CredentialPathDenied:
        raise
    except _BAD_RESPONSE:
        pub = None  # a response that came back but cannot be used: a failed pull for this guildmate only
    if st != 200:
        return st, _guildmate_failure(st, 'not found: under level 10, renamed/deleted, or hidden by privacy' if st == 404 else 'error')
    if pub is None:
        return st, _guildmate_failure(st, 'unusable response')
    pub = gf.check(pub, 'report entry')  # code-built from projected data: outside the try, so a code bug still raises
    if not all(isinstance(pub[k], str) and pub[k].strip() for k in ('name', 'surname')):
        return st, _guildmate_failure(st, 'identity: no name and surname')
    return st, pub

_OPEN_CONS = []  # DB connections main() opened (main is not reentrant)
def _stderr_held(fn):
    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        buf, prev = io.StringIO(), sys.stderr
        sys.stderr = buf
        try: return fn(*args, **kwargs)
        except guarded_fs.CredentialPathDenied:
            buf = None; raise
        finally:
            while _OPEN_CONS:
                _OPEN_CONS.pop().close()  # main's DB connections: closed on return and on any error, exit or denial
            sys.stderr = prev
            if buf is not None and (text := buf.getvalue()):
                prev.write(text); prev.flush()
    return wrapped
@guarded_fs.exits_2_on_denial('blizzard_pull: FAILED')
@_stderr_held
def main():
    argv = sys.argv[1:]
    no_db = '--no-db' in argv
    date, args, i = datetime.datetime.now(CT).date().isoformat(), [], 0
    roster_path = None
    while i < len(argv):
        a = argv[i]
        if a.startswith('--date='):
            date = a.split('=', 1)[1]
        elif a == '--date':
            if i + 1 >= len(argv): sys.exit('--date needs YYYY-MM-DD')
            date = argv[i + 1]; i += 1
        elif a.startswith('--tracked-characters='):
            roster_path = a.split('=', 1)[1]
        elif a == '--tracked-characters':
            if i + 1 >= len(argv): sys.exit('--tracked-characters needs a path')
            roster_path = argv[i + 1]; i += 1
        elif not a.startswith('--'):
            args.append(a)
        i += 1
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date):
        sys.exit(f'--date must be YYYY-MM-DD, got {date!r}')
    # Before login, so a bad roster leaves nothing behind. The owner must load even for --no-db with explicit slugs (its names are not used there).
    owner_roster, roster_defaults = load_roster(roster_path, need_roster=not (no_db and args))
    try:
        _legacy_table()
    except legacy_points.LegacyPointsError as e:
        sys.exit(f'blizzard_pull: {e}')
    try:
        gcfg = gsel.load_guildmate_config()
    except guarded_fs.CredentialPathDenied:
        raise
    except ValueError as e:
        sys.exit(f'blizzard_pull: guildmate config: {e}')
    guild = guild_slug()
    _token()  # before creating the dated folder, so a failed login leaves no folder that looks like a pull
    outdir = os.path.join(BASE, 'raw', 'blizzard-api', date); guarded_fs.makedirs(outdir, exist_ok=True, what='raw output')
    # --no-db opens the database read-only (or not at all if it is missing), so it can never write.
    if no_db:
        con = guarded_fs.sqlite_connect(f'file:{DB}?mode=ro', uri=True, what='database') if guarded_fs.exists(DB, what='database') else None
        if con:
            _OPEN_CONS.append(con)
    else:
        try:
            con = guarded_fs.sqlite_connect(DB, timeout=DB_LOCK_TIMEOUT_S, what='database')
            _OPEN_CONS.append(con)
            con.execute(f'PRAGMA busy_timeout={int(DB_LOCK_TIMEOUT_S * 1000)}')
            con.execute('PRAGMA foreign_keys=ON')
            ensure_schema(con)
            seeded = roster_seed.seed(con, owner_roster, None, roster_defaults, roster_path=roster_path)
        except sqlite3.OperationalError as e:
            if 'locked' not in str(e).lower():
                raise
            sys.exit(f'blizzard_pull: FAILED: {os.path.basename(DB)} is locked ({e}) after waiting '
                     f'{DB_LOCK_TIMEOUT_S}s: another blizzard_pull (or another writer) holds it. '
                     'Nothing pulled; rerun after it finishes.')
        if seeded:
            con.commit()
            print('seeded characters:', ', '.join(seeded))
    now = datetime.datetime.now(CT).strftime('%Y-%m-%d %H:%M:%S')
    report = {'pulled_at_ct': now, 'guild': None, 'characters': {}}

    # guild + roster (both skipped, naming no guild, when no slug is configured)
    st, g, _ = get(f'/data/wow/guild/{guild}', NS_PROFILE) if guild else (None, None, None)
    if st == 200: save(outdir, '_guild', 'guild', g)
    st2, roster, _ = get(f'/data/wow/guild/{guild}/roster', NS_PROFILE) if guild else (None, None, None)
    members = gsel.roster_members(roster) if st2 == 200 else None  # None: no usable roster (selection reason below)
    if st2 == 200:
        save(outdir, '_guild', 'roster', roster)
        report['guild'] = {'status': st, 'member_count': (g or {}).get('member_count'),
                           'members': sorted([{'slug': m['character'].get('slug'), 'level': m['character'].get('level'),
                                               'rank': m.get('rank'), 'id': m['character'].get('id')}
                                              for m in members or []], key=lambda r: -(r['level'] if type(r['level']) is int else 0))}
    elif guild is None:
        report['guild'] = {'status': None, 'reason': 'not configured'}
        print('guild: not configured (WAYPOINT_GUILD_SLUG or config/guild.local.json); roster skipped')
    else:
        report['guild'] = {'status': st, 'roster_status': st2}

    legacy = legacy_ids(outdir)
    report['legacy_achievement_ids_found'] = len(legacy)
    legacy_errors = []

    if args:
        # Explicit slugs, lower-cased first: every us row keeps its own owner (roster not used); unknown slugs are guildmates.
        known = {t[1]: t for t in (default_targets(con, None) if con else [])}
        targets = [known.get(a.lower(), (None, a.lower(), 'guildmate')) for a in args]
    else:
        targets = default_targets(con, owner_roster) if con else []
    owners = owner_slugs(con) if con else set()
    level_above, new = gcfg['roster_level_above'], []
    if args:
        reason = 'explicit slugs'
    elif members is None:
        reason = 'roster unavailable'
    else:  # never OWNER's: a non-guildmate row, OWNER's roster or a current target (existing guildmates stay at any level)
        reason = 'ok'
        exclude = owners | {slug_of(n, s) for n, s in owner_roster or ()} | {t[1] for t in targets}
        new = gsel.select_roster_guildmates(members, level_above, exclude)
        if len(new) > gcfg['max_new_per_run']:
            sys.exit(f"blizzard_pull: {len(new)} new guildmates above level {level_above} exceed max_new_per_run "
                     f"{gcfg['max_new_per_run']}; nothing pulled (raise it in config/guildmates.json)")
        targets += [(None, slug, 'guildmate') for slug in new]
    report['guildmate_selection'] = {'level_above': level_above, 'added': len(new), 'reason': reason}
    for cid, slug, owner in targets:
        if owner == 'guildmate':
            st, pub = pull_guildmate(slug, outdir, legacy)
            if 'why' not in pub and slug_of(pub['name'], pub['surname']) in owners:
                pub = _guildmate_failure(st, 'identity: names a character that is not a guildmate')  # writes nothing to the DB
        else:
            st, docs = pull_char(slug, outdir, subdocs=SUBDOCS, slim_attunement_quests=False)
        if st != 200 or (owner == 'guildmate' and 'why' in pub):
            report['characters'][slug] = pub if owner == 'guildmate' else {'status': st, 'owner': owner,
                                          'why': 'not found: under level 10, renamed/deleted, or hidden by privacy' if st == 404 else 'error'}
            print(f'{slug}: HTTP {st}' + (' (expected: under level 10 or hidden; skipped)' if st == 404 else f" ({pub['why']})" if st == 200 else ''))
            continue
        if owner == 'guildmate':
            summ = pub  # the checked public entry: the guildmate DB writes below read only its values
            report['characters'][slug] = pub
            nprof = '?' if pub['professions'] is None else len(pub['professions'])
            att = pub.get('attunement')
            att_s = attune_label(att)  # T-008: never a raw count while quest ids are unverified
            print(f"{slug}: L{pub['level']} ilvl {pub.get('ilvl')} {pub.get('class') or '?'} professions {nprof} {att_s}")
        else:
            summ = summarize(docs, legacy)
            unknown = summ.pop('legacy_unknown', None)  # memory only: never written to summary.json or extra_json
            attune = attunement_from_docs(docs, summ.get('faction'))
            summ['statuses'] = docs['_statuses']; summ['owner'] = owner
            summ['attunement'] = attune
            report['characters'][slug] = summ
            att_s = attune_label(attune)
            print(f"{slug}: L{summ['level']} ilvl {summ['ilvl_equipped']} quests {summ['quests_completed']} legacy {'?' if summ['legacy_completed'] is None else legacy_points.score_entries(summ['legacy_completed'], _legacy_table())[1]} {att_s}")
            if unknown:  # reason and ids go to the error list and the log only, never to summary.json
                legacy_errors.append(f"{slug}: FAILED: Legacy unknown: {legacy_points.UNKNOWN_TEXT}: {', '.join(map(str, unknown))}")
                print(legacy_errors[-1], file=sys.stderr)
        if not no_db:
            if cid is None:
                cid = ensure_char(con, summ['name'], summ['surname'], owner, summ['class'], summ['race'] if owner != 'guildmate' else None, summ['faction'] if owner != 'guildmate' else None)
            elif summ.get('class'):
                con.execute("UPDATE characters SET class=? WHERE id=? AND (class IS NULL OR class != ?)",
                            (summ['class'], cid, summ['class']))
            if owner == 'guildmate':
                extra = gf.check({k: pub[k] for k in ('id', 'class', 'last_login_ct', 'attunement', 'statuses')}, 'snapshot extra')
                con.execute("""INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,gear_json,talents_json,professions_json,is_summary,extra_json)
                               VALUES(?,?,?,?,?,?,?,?,0,?)""",
                            (cid, now, 'blizzard-api', pub['level'], pub['ilvl'], None, None,
                             _j(pub['professions']), json.dumps(extra, sort_keys=True)))
            else:
                extra = {k: summ[k] for k in ('id', 'experience', 'ilvl_avg', 'active_spec', 'last_login_ct', 'achievement_points',
                                              'achievements_completed', 'legacy_completed', 'recent_achievements',
                                              'quests_completed', 'quests_in_log', 'stats', 'pvp', 'dungeons', 'reputations', 'guild', 'ruleset')}
                extra['attunement'] = attune
                extra['statuses'] = docs['_statuses']
                extra['legacy_catalog_size'] = len(legacy)
                extra['raw_dir'] = os.path.relpath(os.path.join(outdir, slug), BASE)
                con.execute("""INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,gear_json,talents_json,professions_json,is_summary,extra_json)
                               VALUES(?,?,?,?,?,?,?,?,0,?)""",
                            (cid, now, 'blizzard-api', summ['level'], summ['ilvl_equipped'], _j(summ['gear']),
                             _j(summ['specializations']), _j(summ['professions']), json.dumps(extra)))
    if not no_db:
        try: cleanup(con, keep_raw=date)
        except BaseException: con.close(); raise
        try:
            _export_companion(con, roster_path)
        except guarded_fs.CredentialPathDenied: con.close(); raise  # denial (also TrackedConfigDenied): rows stay uncommitted
        except (tracked_items.TrackedConfigError, InputRefused):
            # A roster error is never swallowed: the pull is committed, the companion file is untouched.
            con.commit(); con.close()
            sys.exit('companion export failed: roster config error')
        except Exception as e:
            print(f'companion export skipped: {type(e).__name__}')
        con.commit()
    _write_json(os.path.join(outdir, 'summary.json'), report, 'raw output')
    print('summary:', os.path.relpath(os.path.join(outdir, 'summary.json'), BASE))
    # Non-zero exit when nothing usable came back, so a caller cannot mistake it for a quiet day.
    # 404s are expected (sub-10 characters); any other failure counts.
    # Failed entries carry 'why'; successful summaries do not.
    failed = [c['status'] for c in report['characters'].values() if 'why' in c and c['status'] != 404]
    errors = failed + legacy_errors  # an unknown Legacy id fails the pull
    if targets and len(failed) == len(report['characters']):
        sys.exit('no character could be pulled')
    if errors:
        sys.exit(f'{len(errors)} character pull(s) failed (not 404)'  # Legacy ids were already printed once above
                 + ('; see summary.json' if len(errors) > len(legacy_errors) else '')
                 + ('; Legacy unknown: see the FAILED line above' if legacy_errors else ''))

if __name__ == '__main__':
    sys.exit(main())
