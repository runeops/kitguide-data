#!/usr/bin/env python3
"""Export a deterministic companion read model from waypoint.db.

Usage:
  python3 scripts/export_companion.py
  python3 scripts/export_companion.py --db /path/to/waypoint.db --out /path/to/latest.json

The same database always produces the same JSON: keys are sorted, arrays
are ordered by stable ids, and the file contains no clock timestamps — only
timestamps that already live in the data (taken_at, first_seen, and so on).

Character data is written to companion/latest.json, which is gitignored.
The versioned schema is companion/schema/v3.json (v3 = v2 plus
weekly_items.lockouts, T-009).

This is the data layer only. There is no UI.
"""
import argparse, json, os, re, sqlite3, sys

SCHEMA_VERSION = 3
HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
DEFAULT_DB = os.path.join(BASE, 'waypoint.db')
DEFAULT_OUT = os.path.join(BASE, 'companion', 'latest.json')
if BASE not in sys.path:
    sys.path.insert(0, BASE)
from waypoint import daily_snapshot, guarded_fs, legacy_points, path_deny, tracked_items  # noqa: E402  (box only; legacy_count = Legacy points earned)
LEGACY_TABLE = None  # config/legacy_points.json, loaded on first use; tests inject a synthetic one

# Fields a guildmate record may carry in the export. No gear, achievements,
# statistics, quests, gold, ilvl, or other detail.
GUILDMATE_CHAR_KEYS = ('id', 'name', 'surname', 'region', 'owner', 'class')
GUILDMATE_SNAP_KEYS = ('character_id', 'name', 'surname', 'slug', 'owner', 'class',
                       'taken_at', 'source', 'level', 'ilvl', 'ilvl_as_of', 'ilvl_stale', 'last_login_ct',
                       'professions', 'attunement')
GUILDMATE_TREND_KEYS = ('taken_at', 'source', 'level', 'ilvl', 'snapshot_id')


def slug_of(name, surname):
    return f'{name}-{surname}'.lower().replace(' ', '-') if surname else (name or '').lower()


def _load_json(value):
    if value is None:
        return None
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _legacy(done):
    """(point-awarding ids, Legacy points) for a stored legacy_completed list; unknown -> (None, None) + stderr."""
    global LEGACY_TABLE
    try:
        LEGACY_TABLE = LEGACY_TABLE or legacy_points.load()
        return legacy_points.score_entries(done, LEGACY_TABLE)
    except legacy_points.LegacyPointsError as e:
        print(f'export_companion: Legacy unknown: {e}', file=sys.stderr)
        return None, None


_ONYXIA = []


def _attunement(value):
    """T-008: show stored attunement through onyxia_attunement.display(), so an
    unverified-id count (including the false zero "0 of 16") exports as unknown."""
    if not _ONYXIA:
        from scripts import onyxia_attunement  # normal import; scripts/ is a namespace package under BASE (on sys.path)
        _ONYXIA.append(onyxia_attunement)
    return _ONYXIA[0].display(value)


def _dump(obj):
    return json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + '\n'


def _connect(db):
    con = guarded_fs.sqlite_connect(db, what='--db')
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA foreign_keys=ON')
    return con


def _chars(con):
    rows = con.execute(
        "SELECT id, name, surname, region, owner, class, race, faction, nickname, first_seen "
        "FROM characters ORDER BY owner, name, surname, id").fetchall()
    out = []
    for r in rows:
        rec = {k: r[k] for k in r.keys()}
        rec['slug'] = slug_of(rec['name'], rec['surname'])
        if rec['owner'] == 'guildmate':
            rec = {k: rec[k] for k in (*GUILDMATE_CHAR_KEYS, 'slug')}
        out.append(rec)
    return out


def _ilvl_carry(con, r):
    """(ilvl, ilvl_as_of, ilvl_stale): newest real ilvl at or before row r; stale when it is an older row (by id)."""
    if r['ilvl'] is not None:
        return r['ilvl'], r['taken_at'], False
    c = con.execute(
        "SELECT id, taken_at, ilvl FROM snapshots WHERE character_id = ? AND ilvl IS NOT NULL "
        "AND source NOT IN ('journey-summary', 'pc-inventory') "
        "AND (taken_at < ? OR (taken_at = ? AND id <= ?)) ORDER BY taken_at DESC, id DESC LIMIT 1",
        (r['character_id'], r['taken_at'], r['taken_at'], r['id'])).fetchone()
    if c is None:
        return None, None, None
    return c['ilvl'], c['taken_at'], c['id'] != r['id']


def _latest(con, char_index):
    try:
        rows = con.execute(
            "SELECT id, character_id, taken_at, source, level, ilvl, gold_copper, "
            "professions_json, extra_json FROM v_companion_latest "
            "ORDER BY character_id").fetchall()
    except sqlite3.OperationalError:
        rows = con.execute(
            """SELECT id, character_id, taken_at, source, level, ilvl, gold_copper,
                      professions_json, extra_json FROM (
                   SELECT s.id, s.character_id, s.taken_at, s.source, s.level, s.ilvl, s.gold_copper,
                          s.professions_json, s.extra_json,
                          ROW_NUMBER() OVER (PARTITION BY s.character_id ORDER BY s.taken_at DESC, s.id DESC) AS rn
                   FROM snapshots s WHERE s.source NOT IN ('journey-summary', 'pc-inventory')
               ) x WHERE rn = 1 ORDER BY character_id""").fetchall()
    out = []
    for r in rows:
        info = char_index.get(r['character_id'], {})
        rec = {
            'character_id': r['character_id'],
            'name': info.get('name'),
            'surname': info.get('surname'),
            'slug': info.get('slug') or slug_of(info.get('name'), info.get('surname')),
            'owner': info.get('owner'),
            'class': info.get('class'),
            'taken_at': r['taken_at'],
            'source': r['source'],
            'level': r['level'],
            'ilvl': r['ilvl'],
            'gold_copper': r['gold_copper'],
            'professions': _load_json(r['professions_json']),
        }
        rec['ilvl'], rec['ilvl_as_of'], rec['ilvl_stale'] = _ilvl_carry(con, r)
        extra = _load_json(r['extra_json']) or {}
        rec['last_login_ct'] = extra.get('last_login_ct') if isinstance(extra, dict) else None
        rec['attunement'] = _attunement(extra.get('attunement')) if isinstance(extra, dict) else None
        if info.get('owner') != 'guildmate':
            rec['legacy_ids'] = None
            rec['legacy_count'] = None
            done = extra.get('legacy_completed') if isinstance(extra, dict) else None
            if done is not None:
                rec['legacy_ids'], rec['legacy_count'] = _legacy(done)
        else:
            rec['gold_copper'] = None
            rec = {k: rec[k] for k in GUILDMATE_SNAP_KEYS}
        out.append(rec)
    out.sort(key=lambda x: (x.get('owner') or '', x.get('slug') or '', x['character_id']))
    return out


def _trends(con, char_index):
    try:
        rows = con.execute(
            "SELECT character_id, taken_at, source, level, ilvl, gold_copper, snapshot_id "
            "FROM v_companion_trends ORDER BY character_id, taken_at, snapshot_id").fetchall()
    except sqlite3.OperationalError:
        rows = con.execute(
            """SELECT character_id, taken_at, source, level, ilvl, gold_copper, id AS snapshot_id
               FROM snapshots
               WHERE source != 'journey-summary'
                 AND (level IS NOT NULL OR ilvl IS NOT NULL OR gold_copper IS NOT NULL)
               ORDER BY character_id, taken_at, id""").fetchall()
    by = {}
    for r in rows:
        info = char_index.get(r['character_id'], {})
        owner = info.get('owner')
        pt = {
            'taken_at': r['taken_at'],
            'source': r['source'],
            'level': r['level'],
            'ilvl': r['ilvl'],
            'gold_copper': r['gold_copper'],
            'snapshot_id': r['snapshot_id'],
        }
        if owner == 'guildmate':
            pt = {k: pt[k] for k in GUILDMATE_TREND_KEYS}
        by.setdefault(r['character_id'], []).append(pt)
    out = []
    for cid, points in by.items():
        info = char_index.get(cid, {})
        out.append({
            'character_id': cid,
            'slug': info.get('slug') or slug_of(info.get('name'), info.get('surname')),
            'owner': info.get('owner'),
            'points': points,
        })
    out.sort(key=lambda x: (x.get('owner') or '', x.get('slug') or '', x['character_id']))
    return out


def _professions(con, char_index):
    rows = con.execute(
        """SELECT character_id, professions_json FROM (
               SELECT s.character_id, s.professions_json,
                      ROW_NUMBER() OVER (PARTITION BY s.character_id ORDER BY s.taken_at DESC, s.id DESC) AS rn
               FROM snapshots s
               WHERE s.professions_json IS NOT NULL
           ) x WHERE rn = 1""").fetchall()
    out = []
    for r in rows:
        info = char_index.get(r['character_id'], {})
        profs = _load_json(r['professions_json']) or []
        if not isinstance(profs, list):
            continue
        for i, p in enumerate(profs):
            if not isinstance(p, dict):
                continue
            out.append({
                'character_id': r['character_id'],
                'slug': info.get('slug') or slug_of(info.get('name'), info.get('surname')),
                'owner': info.get('owner'),
                'name': p.get('name'),
                'kind': p.get('kind'),
                'skill': p.get('skill'),
                'max': p.get('max'),
                'recipes': p.get('recipes'),
                'ord': i,
            })
    out.sort(key=lambda x: (x.get('owner') or '', x.get('slug') or '', x['character_id'], x.get('kind') or '', x.get('name') or '', x['ord']))
    for rec in out:
        rec.pop('ord', None)
    return out


def _weekly(con, char_index, roster_path=None):
    try:
        rows = con.execute(
            "SELECT id, character_id, reset_week, item, status, detail, recorded_at "
            "FROM v_companion_weekly ORDER BY character_id, reset_week, item, id").fetchall()
    except sqlite3.OperationalError:
        rows = con.execute(
            "SELECT id, character_id, reset_week, item, status, detail, recorded_at "
            "FROM weekly_status ORDER BY character_id, reset_week, item, id").fetchall()
    entries = []
    for r in rows:
        info = char_index.get(r['character_id'], {})
        entries.append({
            'id': r['id'],
            'character_id': r['character_id'],
            'slug': info.get('slug') or slug_of(info.get('name'), info.get('surname')),
            'reset_week': r['reset_week'],
            'item': r['item'],
            'status': r['status'],
            'detail': r['detail'],
            'recorded_at': r['recorded_at'],
        })
    try:
        watched = con.execute(
            "SELECT item_id, name, reason, added_at FROM v_companion_watched ORDER BY item_id").fetchall()
    except sqlite3.OperationalError:
        watched = con.execute(
            "SELECT item_id, name, reason, added_at FROM watched_items ORDER BY item_id").fetchall()
    watched_out = [{'item_id': w['item_id'], 'name': w['name'], 'reason': w['reason'], 'added_at': w['added_at']} for w in watched]
    return {'entries': entries, 'watched': watched_out, 'lockouts': _lockouts(rows, char_index, roster_path)}


LOCKOUT_ITEM = 'raid_lockouts'          # written by waypoint.lockouts (T-009)
LOCKOUT_WRITER = 'waypoint.lockouts'
LOCKOUT_STATUSES = ('locked', 'unavailable', 'no_lockout')  # precedence order for the summary status
LOCKOUT_REASONS = {
    'locked': frozenset({'kill_since_reset'}),
    'no_lockout': frozenset({'no_kills_recorded', 'no_kill_since_reset'}),
    'unavailable': frozenset({'not_fetched', 'file_missing', 'character_not_found', 'unparseable',
                              'links_only', 'malformed', 'reset_schedule_unknown'}),
}
_HTTP_REASON = re.compile(r'http_\d{1,3}')


def _lockout_list_ok(items):
    if not isinstance(items, list):
        return False
    for it in items:
        if not (isinstance(it, dict) and set(it) == {'instance', 'mode', 'encounters'}
                and isinstance(it['instance'], str) and isinstance(it['mode'], str)
                and isinstance(it['encounters'], list) and it['encounters']):
            return False
        for enc in it['encounters']:
            if not (isinstance(enc, dict) and set(enc) == {'name', 'last_kill_ct'}
                    and isinstance(enc['name'], str) and isinstance(enc['last_kill_ct'], str)):
                return False
    return True


def _lockout_detail(status, detail):
    """-> (reason, lockouts, source) for a well-formed waypoint.lockouts detail, else None."""
    if not isinstance(detail, dict) or detail.get('writer') != LOCKOUT_WRITER:
        return None
    reason, items, source = detail.get('reason'), detail.get('lockouts'), detail.get('source')
    if not isinstance(source, str) or not isinstance(reason, str) or not _lockout_list_ok(items):
        return None
    if not (reason in LOCKOUT_REASONS[status] or (status == 'unavailable' and _HTTP_REASON.fullmatch(reason))):
        return None
    if status == 'locked' and not items:
        return None
    if status == 'no_lockout' and items:
        return None
    if status == 'unavailable' and items and reason != 'reset_schedule_unknown':
        return None
    return reason, items, source


def _lockouts(rows, char_index, roster_path=None):
    """Summarize raid_lockouts rows for the owner's characters.

    Each character's newest row counts (recorded_at, then id). A character whose
    newest row is older than the newest observation (a partial pull left it out)
    is unavailable/stale, so it cannot be hidden. A row whose status or detail is
    not a well-formed waypoint.lockouts record is unavailable (bad_status /
    bad_detail). status: no_writer (no raid_lockouts rows), else locked >
    unavailable > no_lockout. writer/source come only from well-formed rows."""
    owner = tracked_items.load_owner(roster_path)
    mine = [r for r in rows if r['item'] == LOCKOUT_ITEM
            and char_index.get(r['character_id'], {}).get('owner') == owner]
    if not mine:
        return {'status': 'no_writer', 'writer': None, 'source': None,
                'observed_at_ct': None, 'reset_week': None, 'characters': []}
    latest = {}
    for r in mine:
        prev = latest.get(r['character_id'])
        if prev is None or ((r['recorded_at'] or ''), r['id']) > ((prev['recorded_at'] or ''), prev['id']):
            latest[r['character_id']] = r
    newest = max(r['recorded_at'] or '' for r in latest.values())
    chars, writer, source = [], None, None
    for cid in sorted(latest):
        r = latest[cid]
        try:
            detail = json.loads(r['detail'])
        except (TypeError, ValueError):
            detail = None
        status, reason, items = r['status'], None, []
        checked = _lockout_detail(status, detail) if status in LOCKOUT_STATUSES else None
        if not isinstance(detail, dict):
            status, reason = 'unavailable', 'bad_detail'
        elif status not in LOCKOUT_STATUSES:
            status, reason = 'unavailable', 'bad_status'
        elif checked is None:
            status, reason = 'unavailable', 'bad_detail'
        else:
            reason, items, src = checked
            writer, source = LOCKOUT_WRITER, source or src
            if (r['recorded_at'] or '') < newest:
                status, reason, items = 'unavailable', 'stale', []
        info = char_index.get(cid, {})
        chars.append({'character_id': cid,
                      'slug': info.get('slug') or slug_of(info.get('name'), info.get('surname')),
                      'status': status, 'reason': reason, 'reset_week': r['reset_week'],
                      'observed_at_ct': r['recorded_at'], 'lockouts': items})
    seen = {c['status'] for c in chars}
    summary = next(s for s in LOCKOUT_STATUSES if s in seen)
    weeks = {c['reset_week'] for c in chars}
    return {'status': summary, 'writer': writer, 'source': source, 'observed_at_ct': newest,
            'reset_week': weeks.pop() if len(weeks) == 1 else None, 'characters': chars}


def _synergy(chars, professions, roster_path=None):
    owner = tracked_items.load_owner(roster_path)
    owner_profs = {}
    for p in professions:
        if p.get('owner') != owner or not p.get('name'):
            continue
        owner_profs.setdefault(p['name'], []).append(p['slug'])
    owner_classes = sorted({c.get('class') for c in chars if c.get('owner') == owner and c.get('class')})
    out = []
    for c in chars:
        if c.get('owner') != 'guildmate':
            continue
        theirs = [p for p in professions if p['character_id'] == c['id']]
        shared = []
        for p in theirs:
            if p.get('name') in owner_profs:
                shared.append({
                    'profession': p['name'],
                    'guildmate_skill': p.get('skill'),
                    'owner_slugs': sorted(set(owner_profs[p['name']])),
                })
        shared.sort(key=lambda x: x['profession'] or '')
        out.append({
            'character_id': c['id'],
            'slug': c.get('slug'),
            'name': c.get('name'),
            'surname': c.get('surname'),
            'class': c.get('class'),
            'level': None,  # filled from latest below if present
            'ilvl': None,
            'last_login_ct': None,
            'attunement': None,
            'same_class_as_owner': bool(c.get('class') and c.get('class') in owner_classes),
            'professions': [{'name': p.get('name'), 'kind': p.get('kind'),
                             'skill': p.get('skill'), 'max': p.get('max')} for p in theirs],
            'shared_professions': shared,
        })
    return out


def _checked_roster(roster_path):  # same path check as blizzard_pull --tracked-characters (InputRefused)
    if roster_path is not None:
        path_deny.check_path(roster_path, what='--tracked-characters', error=daily_snapshot.InputDenied)  # ahead of check_input_path, whose refusal names the path part
        daily_snapshot.check_input_path(roster_path, '--tracked-characters')
    return roster_path


def _roster_arg(argv):  # the --tracked-characters value in argv (blizzard_pull's two forms), else None
    argv, path = sys.argv[1:] if argv is None else list(argv), None
    for i, a in enumerate(argv):
        if a.startswith('--tracked-characters='):
            path = a.split('=', 1)[1]
        elif a == '--tracked-characters' and i + 1 < len(argv):
            path = argv[i + 1]
    return path


def build(con, roster_path=None):
    tracked_items.load_owner(_checked_roster(roster_path))  # first: before any read, warning or output
    chars = _chars(con)
    # include first_seen only for the owner already handled
    char_index = {}
    # Re-read full identity for joins even when the exported character record is slimmer.
    raw = con.execute(
        "SELECT id, name, surname, owner, class FROM characters").fetchall()
    for r in raw:
        char_index[r['id']] = {
            'name': r['name'], 'surname': r['surname'], 'owner': r['owner'],
            'class': r['class'], 'slug': slug_of(r['name'], r['surname']),
        }
    latest = _latest(con, char_index)
    latest_by_id = {r['character_id']: r for r in latest}
    professions = _professions(con, char_index)
    synergy = _synergy(chars, professions, roster_path)
    for g in synergy:
        snap = latest_by_id.get(g['character_id']) or {}
        g['level'] = snap.get('level')
        g['ilvl'] = snap.get('ilvl')
        g['last_login_ct'] = snap.get('last_login_ct')
        g['attunement'] = snap.get('attunement')
    synergy.sort(key=lambda x: (x.get('slug') or '', x['character_id']))
    return {
        'schema_version': SCHEMA_VERSION,
        'characters': chars,
        'latest_snapshots': latest,
        'trends': _trends(con, char_index),
        'weekly_items': _weekly(con, char_index, roster_path),
        'professions': professions,
        'guildmate_synergy': synergy,
    }


def export_from_db(con, out_path=None, roster_path=None):
    dest = out_path or DEFAULT_OUT
    guarded_fs.isfile(dest, what='--out')  # a denied output is refused before any read, folder, temp file or write
    prev = con.row_factory
    con.row_factory = sqlite3.Row
    try:
        data = build(con, roster_path)
    finally:
        con.row_factory = prev
    guarded_fs.makedirs(os.path.dirname(os.path.abspath(dest)) or '.', exist_ok=True, what='--out')
    text = _dump(data)
    tmp = dest + '.tmp'
    with guarded_fs.open(tmp, 'w', what='--out') as f:
        f.write(text)
    guarded_fs.replace(tmp, dest, what='--out')
    return dest, data


def _precheck_cli_paths(argv):  # Lead ask-2r5jn4: denied --db/--out/--tracked-characters refused before load_owner() can warn
    args = sys.argv[1:] if argv is None else list(argv)
    for i, a in enumerate(args):
        for flag in ('--tracked-characters', '--db', '--out'):
            v = a.split('=', 1)[1] if a.startswith(flag + '=') else (args[i + 1] if a == flag and i + 1 < len(args) else None)
            if v is not None:
                path_deny.check_path(v, what=flag)
                try:
                    daily_snapshot.check_input_path(v, flag)
                except daily_snapshot.InputRefused:  # its message names the path part
                    raise path_deny.CredentialPathDenied(flag, 'a path component looks like a credential/config location') from None


@guarded_fs.exits_2_on_denial('export_companion: FAILED')
def main(argv=None):
    _precheck_cli_paths(argv)  # the only guard ahead of load_owner (FirstStatementPin, Lead ask-2r5jn4)
    tracked_items.load_owner(_checked_roster(_roster_arg(argv)))  # then the roster: before any argument check, database check or output
    roster_path = _roster_arg(argv)
    ap = argparse.ArgumentParser(description='Export the Waypoint companion read model.', allow_abbrev=False)
    ap.add_argument('--db', default=DEFAULT_DB)
    ap.add_argument('--out', default=DEFAULT_OUT)
    ap.add_argument('--tracked-characters', default=None, help="roster JSON (default config/tracked_characters.json)")
    args = ap.parse_args(argv)
    path_deny.check_path(args.out, what='--out')
    if not guarded_fs.isfile(args.db, what='--db'):  # a denied --db is refused even when it does not exist
        sys.exit(f'database not found: {args.db}')
    con = _connect(args.db)
    try:
        dest, _ = export_from_db(con, args.out, roster_path=roster_path)
    except guarded_fs.CredentialPathDenied:
        raise
    except daily_snapshot.InputRefused:  # Lead ask-2r5jn4: one generic line, exit 2, never the path part
        print('export_companion: FAILED: refusing path: a path component looks like a credential/config location', file=sys.stderr)
        return 2
    finally:
        con.close()
    print(dest)


if __name__ == '__main__':
    sys.exit(main())
