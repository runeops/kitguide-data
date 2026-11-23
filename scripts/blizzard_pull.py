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

Usage:
  python3 scripts/blizzard_pull.py              # all tracked chars + guild roster
  python3 scripts/blizzard_pull.py arcanet-runestorm shock-dog   # just these
  --no-db  skip DB writes   --date YYYY-MM-DD  raw folder name (default today)
Output: raw/blizzard-api/<date>/<slug>/<doc>.json, snapshots rows source='blizzard-api',
        summary at raw/blizzard-api/<date>/summary.json
"""
import os, sys, json, time, sqlite3, datetime, re
import requests
from zoneinfo import ZoneInfo

CT = ZoneInfo('America/Chicago')

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(BASE, 'waypoint.db')
HOST = 'https://us.api.blizzard.com'
NS_PROFILE, NS_STATIC = 'profile-forever-us', 'static-forever-us'
GUILD_SLUG = 'the-immortal-chungus'
PACE = 1.0
SUBDOCS = ['equipment', 'statistics', 'specializations', 'professions', 'achievements',
           'achievements/statistics', 'titles', 'reputations', 'quests', 'quests/completed',
           'collections', 'encounters', 'encounters/dungeons', 'encounters/raids',
           'pvp-summary', 'appearance', 'status', 'character-media']
# Legacy challenge achievements live under this category name in the static data
# Forever's achievement root categories ARE the 6 Legacy challenge categories (65 at launch)
LEGACY_CAT_HINT = re.compile(r'^(Classes|Tradeskills|Dungeons|Raids|Player vs\. Player|Adventure)$')

S = requests.Session()
_last = [0.0]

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

def default_targets(con):
    rows = con.execute("SELECT id,name,surname,owner FROM characters WHERE region='us'").fetchall()
    return [(cid, f'{n}-{s}'.lower().replace(' ', '-'), owner) for cid, n, s, owner in rows if s]

def ensure_char(con, first, surname, owner, cls=None, race=None, faction=None):
    row = con.execute("SELECT id FROM characters WHERE name=? AND surname=? AND region='us'", (first, surname)).fetchone()
    if row: return row[0]
    cur = con.execute("INSERT INTO characters(name,surname,region,owner,class,race,faction) VALUES(?,?,?,?,?,?,?)",
                      (first, surname, 'us', owner, cls, race, faction))
    return cur.lastrowid

def save(outdir, slug, doc, body):
    d = os.path.join(outdir, slug); os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, doc.replace('/', '_') + '.json'), 'w') as f:
        json.dump(body, f, indent=1)

_ach_cat_cache = {}
def legacy_ids(outdir):
    """Return {achievement_id: name} for achievements in a Legacy category (static data)."""
    if _ach_cat_cache: return _ach_cat_cache
    st, idx, _ = get('/data/wow/achievement-category/index', NS_STATIC)
    if st != 200 or not idx: return _ach_cat_cache
    save(outdir, '_static', 'achievement-category-index', idx)
    cats = idx.get('root_categories', [])
    seen = set()
    for c in cats:
        if c['id'] in seen or not LEGACY_CAT_HINT.search(c.get('name', '')): continue
        seen.add(c['id'])
        st, cat, _ = get(f"/data/wow/achievement-category/{c['id']}", NS_STATIC)
        if st != 200: continue
        save(outdir, '_static', f"achievement-category-{c['id']}", cat)
        for a in cat.get('achievements', []):
            if a['id'] >= 61000: _ach_cat_cache[a['id']] = a['name']  # <61000 = classic Explore-zone achievements, not Legacy
        for sub in cat.get('subcategories', []):
            st, sc, _ = get(f"/data/wow/achievement-category/{sub['id']}", NS_STATIC)
            if st == 200:
                save(outdir, '_static', f"achievement-category-{sub['id']}", sc)
                for a in sc.get('achievements', []):
                    if a['id'] >= 61000: _ach_cat_cache[a['id']] = a['name']
    return _ach_cat_cache

def ms_to_ct(ms):
    if not ms: return None
    return datetime.datetime.fromtimestamp(ms / 1000, tz=CT).strftime('%Y-%m-%d %H:%M CT')

def summarize(docs, legacy):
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
    out['legacy_completed'] = sorted(
        [{'id': x['id'], 'name': (x.get('achievement') or {}).get('name'), 'at': ms_to_ct(x['completed_timestamp'])}
         for x in done if x['id'] in legacy], key=lambda r: r['at'] or '') if (a is not None and legacy) else None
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
    out['reputations'] = [{'name': (r.get('faction') or {}).get('name'), 'standing': (r.get('standing') or {}).get('name'),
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

def pull_char(slug, outdir):
    st, prof, lm = get(f'/profile/wow/character/{slug}', NS_PROFILE)
    if st != 200:
        return st, None
    docs = {'profile': prof}
    save(outdir, slug, 'profile', prof)
    statuses = {'profile': st}
    for d in SUBDOCS:
        s2, body, _ = get(f'/profile/wow/character/{slug}/{d}', NS_PROFILE)
        statuses[d] = s2
        if s2 == 200 and body is not None:
            docs[d] = body; save(outdir, slug, d, body)
    docs['_statuses'] = statuses; docs['_last_modified'] = lm
    return 200, docs

def _j(v):
    """JSON for a column, or SQL NULL when the value is unknown."""
    return None if v is None else json.dumps(v)

def condense_old(con, days=30):
    """30-day rule: blizzard-api detail rows older than `days` are condensed (raw JSON dropped, is_summary=1)."""
    cutoff = (datetime.datetime.now(CT) - datetime.timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')
    con.execute("""UPDATE snapshots SET gear_json=NULL, talents_json=NULL, professions_json=NULL,
                   extra_json=json_object('condensed_from','blizzard-api','level',level,'ilvl',ilvl), is_summary=1
                   WHERE source='blizzard-api' AND is_summary=0 AND taken_at < ?""", (cutoff,))

def main():
    argv = sys.argv[1:]
    no_db = '--no-db' in argv
    date, args, i = datetime.datetime.now(CT).date().isoformat(), [], 0
    while i < len(argv):
        a = argv[i]
        if a.startswith('--date='):
            date = a.split('=', 1)[1]
        elif a == '--date':
            if i + 1 >= len(argv): sys.exit('--date needs YYYY-MM-DD')
            date = argv[i + 1]; i += 1
        elif not a.startswith('--'):
            args.append(a)
        i += 1
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date):
        sys.exit(f'--date must be YYYY-MM-DD, got {date!r}')
    _token()  # before creating the dated folder, so a failed login leaves no folder that looks like a pull
    outdir = os.path.join(BASE, 'raw', 'blizzard-api', date); os.makedirs(outdir, exist_ok=True)
    # --no-db opens the database read-only (or not at all if it is missing), so it can never write.
    if no_db:
        con = sqlite3.connect(f'file:{DB}?mode=ro', uri=True) if os.path.exists(DB) else None
    else:
        con = sqlite3.connect(DB)
        con.execute('PRAGMA foreign_keys=ON')
    now = datetime.datetime.now(CT).strftime('%Y-%m-%d %H:%M:%S')
    report = {'pulled_at_ct': now, 'guild': None, 'characters': {}}

    # guild + roster
    st, g, _ = get(f'/data/wow/guild/{GUILD_SLUG}', NS_PROFILE)
    if st == 200: save(outdir, '_guild', 'guild', g)
    st2, roster, _ = get(f'/data/wow/guild/{GUILD_SLUG}/roster', NS_PROFILE)
    if st2 == 200:
        save(outdir, '_guild', 'roster', roster)
        report['guild'] = {'status': st, 'member_count': (g or {}).get('member_count'),
                           'members': sorted([{'slug': m['character'].get('slug'), 'level': m['character'].get('level'),
                                               'rank': m.get('rank'), 'id': m['character'].get('id')}
                                              for m in roster.get('members', [])], key=lambda r: -(r['level'] or 0))}
    else:
        report['guild'] = {'status': st, 'roster_status': st2}

    legacy = legacy_ids(outdir)
    report['legacy_achievement_ids_found'] = len(legacy)

    targets = default_targets(con) if con else []
    if args:
        targets = [t for t in targets if t[1] in args] + [(None, a, 'guildmate') for a in args if a not in [t[1] for t in targets]]
    for cid, slug, owner in targets:
        st, docs = pull_char(slug, outdir)
        if st != 200:
            report['characters'][slug] = {'status': st, 'owner': owner,
                                          'why': 'not found: under level 10, renamed/deleted, or hidden by privacy' if st == 404 else 'error'}
            print(f'{slug}: HTTP {st}')
            continue
        summ = summarize(docs, legacy)
        summ['statuses'] = docs['_statuses']; summ['owner'] = owner
        report['characters'][slug] = summ
        print(f"{slug}: L{summ['level']} ilvl {summ['ilvl_equipped']} quests {summ['quests_completed']} legacy {'?' if summ['legacy_completed'] is None else len(summ['legacy_completed'])}")
        if not no_db:
            if cid is None:
                cid = ensure_char(con, summ['name'], summ['surname'], owner, summ['class'], summ['race'], summ['faction'])
            extra = {k: summ[k] for k in ('id', 'experience', 'ilvl_avg', 'active_spec', 'last_login_ct', 'achievement_points',
                                          'achievements_completed', 'legacy_completed', 'recent_achievements',
                                          'quests_completed', 'quests_in_log', 'stats', 'pvp', 'dungeons', 'reputations', 'guild', 'ruleset')}
            extra['statuses'] = docs['_statuses']
            extra['legacy_catalog_size'] = len(legacy)
            extra['raw_dir'] = os.path.relpath(os.path.join(outdir, slug), BASE)
            con.execute("""INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,gear_json,talents_json,professions_json,is_summary,extra_json)
                           VALUES(?,?,?,?,?,?,?,?,0,?)""",
                        (cid, now, 'blizzard-api', summ['level'], summ['ilvl_equipped'], _j(summ['gear']),
                         _j(summ['specializations']), _j(summ['professions']), json.dumps(extra)))
    if not no_db:
        condense_old(con); con.commit()
    if con: con.close()
    with open(os.path.join(outdir, 'summary.json'), 'w') as f: json.dump(report, f, indent=1)
    print('summary:', os.path.relpath(os.path.join(outdir, 'summary.json'), BASE))
    # Non-zero exit when nothing usable came back, so a caller cannot mistake it for a quiet day.
    # 404s are expected (sub-10 characters); any other failure counts.
    # Failed entries carry 'why'; successful summaries do not.
    statuses = [c['status'] if 'why' in c else 200 for c in report['characters'].values()]
    errors = [x for x in statuses if x not in (200, 404)]
    if targets and not any(x in (200, 404) for x in statuses):
        sys.exit('no character could be pulled')
    if errors:
        sys.exit(f'{len(errors)} character pull(s) failed (not 404); see summary.json')

if __name__ == '__main__':
    main()
