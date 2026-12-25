"""Guildmate public-data gate (KGD-guildmate-public-gate-v1): every guildmate sink holds only its closed shape. Offline, synthetic names only (Goldfix + surname, owner fixture Arbrook Rosandale)."""
import datetime, gc, importlib.util, json, os, pathlib, re, shutil, sqlite3, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE); sys.path.insert(0, ROOT)
import test_tracked_characters_hygiene as hyg  # noqa: E402
from waypoint import guildmate_fields as gf  # noqa: E402

setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster
GM, GS, LST, OWNER_SLUG = 'goldfix-guildmate', 'Goldfix', 'goldfix-list', 'arbrook-rosandale'
DATE, OLD, ANCIENT = (str(datetime.date.today() - datetime.timedelta(days=n)) for n in (0, 11, 81))  # never ages past the 30-day rule
JUNK_KEYS = ('gear', 'achievements', 'gold_copper', 'statistics', 'talents', 'stat_bonus')  # mutation inputs only
JUNK = {k: {'nested': [1]} for k in JUNK_KEYS}
ATT = {'chain': 'alliance', 'steps_done': 2, 'total': 16, 'last_step': {'id': 4183, 'name': 'Step', 'unverified': True, **JUNK}, **JUNK}
PROFS = [{'name': 'Mining', 'kind': 'primaries', 'skill': 10, 'max': 75, 'recipes': 1, **JUNK}]
PROFS_OK = [{'name': 'Mining', 'kind': 'primaries', 'skill': 10, 'max': 75, 'recipes': 1}]
ATT_OK = {'chain': 'alliance', 'steps_done': 2, 'total': 16, 'last_step': {'id': 4183, 'name': 'Step', 'unverified': True}}
RAW_PROFS = {'character': {'id': 9}, 'primaries': [{'profession': {'name': 'Mining', 'id': 3, 'key': 1}, 'skill_points': 10,
              'max_skill_points': 75, 'known_recipes': [{'name': 'R1', 'id': 5, 'key': 2}], **JUNK}], **JUNK}
RAW_PROFS_OK = {'primaries': [{'profession': {'name': 'Mining', 'id': 3}, 'skill_points': 10, 'max_skill_points': 75,
                               'known_recipes': [{'name': 'R1', 'id': 5}]}]}
GM_IDS = "character_id IN (SELECT id FROM characters WHERE owner='guildmate')"

def load():
    spec = importlib.util.spec_from_file_location('bp_gf', os.path.join(ROOT, 'scripts', 'blizzard_pull.py'))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    m.LEGACY_TABLE = {'points': {61001: 1}, 'zero_point_ids': frozenset()}
    return m

def walk(d):  # (relative posix path, full path) of every file under d
    return [(os.path.relpath(os.path.join(b, n), d).replace(os.sep, '/'), os.path.join(b, n)) for b, _, ns in os.walk(d) for n in ns]

def profile(extra=True):
    p = {'id': 9, 'name': GS, 'surname': 'Guildmate', 'level': 47, 'equipped_item_level': 40,
         'average_item_level': 41, 'last_login_timestamp': 1763884800000, 'character_class': {'name': 'Warrior', 'id': 1}}
    if extra:
        p['character_class'].update({'key': {'href': 'x'}, 'talents': [1]})
        p.update({'race': {'name': 'R'}, 'faction': {'name': 'Alliance'}, 'experience': 5, 'guild': {'name': 'G'}, **JUNK})
    return p

def api(gm_status=200, gm_body='profile', quest_name='Q'):
    def g(path, ns, **params):
        if path.endswith('/roster'):
            return 200, {'members': [{'character': {'slug': GM, 'level': 47, 'id': 9}, 'rank': 0}]}, None
        if path.startswith('/data/wow/guild/'): return 200, {'member_count': 1}, None
        if path == '/data/wow/achievement-category/index': return 200, {'root_categories': []}, None
        pre = '/profile/wow/character/'
        if path == pre + OWNER_SLUG:
            return 200, {'id': 7, 'name': 'Arbrook', 'surname': 'Rosandale', 'level': 47, 'equipped_item_level': 40}, None
        if path == pre + GM:
            if gm_status != 200: return gm_status, None, None
            return 200, (None if gm_body is None else profile()), None
        if path == pre + GM + '/professions': return 200, json.loads(json.dumps(RAW_PROFS)), None
        if path == pre + GM + '/quests/completed': return 200, {'quests': [{'id': 4182, 'name': quest_name, 'talents': 1}, {'id': 99}]}, None
        if path.startswith(pre + GM + '/'): raise AssertionError('guildmate pull requested ' + path)
        return 404, None, None
    return g

class Shapes(unittest.TestCase):
    def test_g1_project_and_check(self):
        dirty = {'id': 1, 'level': {'x': 1}, 'gear': 1, 'character_class': {'name': 'Mage', 'id': 8, 'talents': []}}
        self.assertEqual(gf.project(dirty, 'raw profile'), {'id': 1, 'character_class': {'name': 'Mage', 'id': 8}})
        nested = {'chain': 'a', 'last_step': {'id': 1, 'stat_bonus': 2}}
        self.assertEqual(gf.project(nested, 'attunement'), {'chain': 'a', 'last_step': {'id': 1}})
        for obj, kind in ((dirty, 'raw profile'), (nested, 'attunement')):
            with self.assertRaises(gf.GuildmateFieldError): gf.check(obj, kind)
        self.assertEqual(gf.project(PROFS, 'professions'), PROFS_OK)
        self.assertEqual(gf.project('text', 'report entry'), {})
        self.assertEqual(gf.project({'chain': None, 'last_step': None}, 'attunement'), {'chain': None, 'last_step': None})
        gf.check({'status': 404, 'owner': 'guildmate', 'why': 'error'}, 'report failure'); gf.check(None, 'attunement')

    def test_g2_mutations_raise(self):
        clean = {'report entry': {'id': 9, 'owner': 'guildmate', 'professions': PROFS_OK, 'attunement': ATT_OK},
                 'snapshot extra': {'id': 9, 'class': 'Warrior', 'attunement': ATT_OK},
                 'journey extra': {'class': 'Warrior', 'attunement': ATT_OK},
                 'journey file': {'character_id': 2, 'owner': 'guildmate', 'professions': PROFS_OK, 'attunement': ATT_OK}}
        for kind, obj in clean.items():
            gf.check(obj, kind)
            for key in JUNK_KEYS:
                for bad in ({**obj, key: {'nested': 1}}, {**obj, 'attunement': {**ATT_OK, key: 1}}):
                    with self.assertRaises(gf.GuildmateFieldError, msg=(kind, key)): gf.check(bad, kind)

    def test_g3_journey_row_private_columns(self):
        row = dict.fromkeys(gf.SHAPES['journey row'], None)
        row.update({'character_id': 2, 'owner': 'guildmate', 'professions_json': json.dumps(PROFS_OK)})
        gf.check(row, 'journey row')
        for bad in ({'legacy_count': 3}, {'professions_json': json.dumps(PROFS)}, {'attunement_json': '{bad'}):
            with self.assertRaises(gf.GuildmateFieldError): gf.check({**row, **bad}, 'journey row')
        self.assertEqual(set(gf.SHAPES['journey file']), {'character_id', 'owner', 'name', 'surname', 'slug', 'class',
                                                          'level', 'ilvl', 'last_login_ct', 'professions', 'attunement'})
        self.assertEqual(set(gf.SHAPES['stored extra']), {'id', 'class', 'last_login_ct', 'attunement', 'statuses',
                                                          'condensed_from', 'level', 'ilvl'})

class Gate(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.db = os.path.join(self.d, 'waypoint.db')
        con = sqlite3.connect(self.db)
        with open(os.path.join(ROOT, 'db', 'schema.sql')) as f: con.executescript(f.read())
        con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Arbrook','Rosandale','us','Testowner')")
        con.execute("INSERT INTO characters(name,surname,region,owner,class) VALUES(?,?,'us','guildmate','Warrior')", (GS, 'Guildmate'))
        con.execute("INSERT INTO characters(name,surname,region,owner,class) VALUES(?,'List','us','guildmate','Mage')", (GS,))
        con.commit(); con.close()
        self.m = load(); self.m.BASE, self.m.DB = self.d, self.db
    def tearDown(self): gc.collect(); shutil.rmtree(self.d)  # fails on Windows if main() left a DB connection open
    def sql(self, q, args=()):
        con = sqlite3.connect(self.db)
        try: rows = con.execute(q, args).fetchall(); con.commit(); return rows
        finally: con.close()
    def run_main(self, get=None, connections=None):
        real, connections = self.m.guarded_fs.sqlite_connect, [] if connections is None else connections
        def spy(*a, **k): connections.append(c := real(*a, **k)); return c
        with mock.patch.object(self.m, '_token'), mock.patch.object(self.m, 'get', side_effect=get or api()), \
             mock.patch.object(self.m.guarded_fs, 'sqlite_connect', side_effect=spy), mock.patch('builtins.print'), \
             mock.patch.object(sys, 'argv', ['blizzard_pull.py', '--date=' + DATE, OWNER_SLUG, GM]), \
             mock.patch.dict(os.environ, {'WAYPOINT_GUILD_SLUG': 'example-guild'}):
            return self.m.main()
    def rp(self, date, *parts): return os.path.join(self.d, 'raw', 'blizzard-api', date, *parts)
    def rd(self, path):
        with open(path, encoding='utf-8') as f: return json.load(f)
    def wr(self, path, obj):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f: f.write(obj if isinstance(obj, str) else json.dumps(obj))

    def dirty_world(self):
        gid = self.sql("SELECT id FROM characters WHERE surname='Guildmate'")[0][0]
        snap = ("INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,gold_copper,gear_json,talents_json,"
                "professions_json,extra_json,is_summary) VALUES(?,?,?,?,?,?,?,?,?,?,?)")
        dirty = json.dumps({'id': {'gear': 1}, 'class': 'Warrior', 'last_login_ct': '2026-12-10 01:00 CT',
                            'attunement': ATT, 'statuses': {'profile': 200, 'equipment': 200}, **JUNK})
        self.sql(snap, (gid, OLD + ' 03:00:00', 'blizzard-api', 47, 40, 100, '[]', '{}', json.dumps(PROFS), dirty, 0))
        self.sql(snap, (gid, OLD + ' 04:00:00', 'pc-inventory', 47, 40, 5, '[]', '{}', json.dumps(PROFS),
                        json.dumps({'talents': [1], 'last_login_ct': 'x'}), 0))
        self.sql(snap, (gid, ANCIENT + ' 03:00:00', 'blizzard-api', 45, 30, 9, '[]', '{}', json.dumps(PROFS), dirty, 0))
        for date in (OLD, DATE):
            d = self.rp(date, GM)
            self.wr(os.path.join(d, 'profile.json'), profile())
            self.wr(os.path.join(d, 'professions.json'), RAW_PROFS)
            self.wr(os.path.join(d, 'attunement.json'), {'quests': [{'id': 4182, 'name': 'Q', **JUNK}, {'id': 4183, 'name': {'en_US': 'S'}}], **JUNK})
            self.wr(os.path.join(d, 'equipment.json'), {'equipped_items': []})
        self.wr(os.path.join(self.rp(OLD, GM), 'profile.json'), '{broken')
        self.wr(self.rp(OLD, 'summary.json'), {'characters': {
            GM: {'id': 9, 'owner': 'guildmate', 'level': 47, 'ilvl_avg': 3, 'ilvl_equipped': 3, 'status': 'x',
                 'professions': PROFS, 'attunement': ATT, 'statuses': {'profile': 200, 'equipment': 200}, **JUNK},
            'goldfix-other': {'owner': 'guildmate', 'status': 404, 'why': 'error', 'gold_copper': 1},
            LST: ['guildmate'], OWNER_SLUG: {'level': 47, 'gold_copper': 3}}})
        return gid

    def scan(self):
        """G8 end-state scan: every guildmate snapshot row of every source, journey row, raw, summary and journey file."""
        for sid, src, gold, gear, tal, profs, extra in self.sql(
                "SELECT id, source, gold_copper, gear_json, talents_json, professions_json, extra_json FROM snapshots WHERE " + GM_IDS):
            if src == 'journey-summary': gf.check(json.loads(extra or '{}'), 'journey extra')
            else:
                self.assertEqual((gold, gear, tal), (None, None, None), src)
                gf.check(json.loads(extra) if extra else {}, 'stored extra')
            if profs is not None: self.assertEqual(gf.project(json.loads(profs), 'professions'), json.loads(profs), src)
        cols = list(gf.SHAPES['journey row'])  # every journey_summaries column
        for row in self.sql('SELECT ' + ', '.join(cols) + ' FROM journey_summaries WHERE ' + GM_IDS):
            gf.check(dict(zip(cols, row)), 'journey row')
        con = sqlite3.connect(self.db); slugs = self.m.guildmate_slugs(con); con.close()
        for rel, path in walk(self.d):
            parts = rel.split('/')
            if parts[:2] == ['raw', 'blizzard-api'] and len(parts) == 5 and parts[3] in slugs:
                self.assertIn(parts[4], ('profile.json', 'professions.json', 'attunement.json'))
                gf.check(self.rd(path), 'raw ' + parts[4][:-5])
            elif parts[:2] == ['raw', 'blizzard-api'] and parts[3:] == ['summary.json']:
                for slug, e in self.rd(path).get('characters', {}).items():
                    if slug in slugs or (isinstance(e, dict) and e.get('owner') == 'guildmate'):
                        self.assertIsInstance(e, dict, slug); gf.check(e, 'report failure' if 'why' in e else 'report entry')
            elif parts[:2] == ['journey', 'summary']:
                doc = self.rd(path)
                for rec in doc['characters'] if parts[2] == 'index.json' else [doc]:
                    if rec.get('owner') == 'guildmate': gf.check(rec, 'journey file')

    def state(self):
        files = {rel: self.rd(path) for rel, path in walk(self.d) if rel.endswith('.json')}
        snaps = self.sql('SELECT * FROM snapshots ORDER BY character_id, taken_at, source, id')
        return files, [r[1:] for r in snaps], self.sql('SELECT * FROM journey_summaries ORDER BY 1')

    def test_fresh_pull_writes_closed_guildmate_sinks(self):
        self.run_main()
        d = self.rp(DATE, GM)
        self.assertEqual(sorted(os.listdir(d)), ['attunement.json', 'professions.json', 'profile.json'])
        self.assertEqual(self.rd(os.path.join(d, 'professions.json')), RAW_PROFS_OK)
        self.assertEqual(self.rd(os.path.join(d, 'profile.json')), profile(extra=False))
        self.assertEqual(self.rd(os.path.join(d, 'attunement.json')), {'quests': [{'id': 4182, 'name': 'Q'}]})
        gf.check(self.rd(self.rp(DATE, 'summary.json'))['characters'][GM], 'report entry')
        row = self.sql("SELECT s.extra_json, c.race, c.faction FROM snapshots s JOIN characters c ON c.id=s.character_id "
                       "WHERE c.owner='guildmate' AND s.source='blizzard-api'")[0]
        gf.check(json.loads(row[0]), 'snapshot extra'); self.assertEqual(row[1:], (None, None))  # D7
        self.scan()

    def test_g4_failed_guildmate_pulls(self):
        for st, body in ((404, 'profile'), (500, 'profile'), (200, None)):
            with self.subTest(st=st, body=body):
                try: self.run_main(get=api(st, body))
                except SystemExit: self.assertEqual(st, 500)
                entry = self.rd(self.rp(DATE, 'summary.json'))['characters'][GM]
                self.assertEqual((set(entry), entry['status']), ({'status', 'owner', 'why'}, st))
                self.assertFalse(os.path.exists(self.rp(DATE, GM)))
                self.assertEqual(self.sql("SELECT COUNT(*) FROM snapshots WHERE source='blizzard-api' AND " + GM_IDS)[0][0], 0)

    def test_g5_g6_g7_g8_dirty_world_is_projected_and_idempotent(self):
        gid = self.dirty_world()
        self.run_main()
        for fn in ('profile.json', 'equipment.json'): self.assertFalse(os.path.exists(os.path.join(self.rp(OLD, GM), fn)))  # unreadable, extra
        self.assertEqual(self.rd(os.path.join(self.rp(OLD, GM), 'professions.json')), RAW_PROFS_OK)
        self.assertEqual(self.rd(os.path.join(self.rp(OLD, GM), 'attunement.json')), {'quests': [{'id': 4182, 'name': 'Q'}, {'id': 4183}]})
        self.assertEqual(self.rd(os.path.join(self.rp(DATE, GM), 'profile.json')), profile(extra=False))
        old = self.rd(self.rp(OLD, 'summary.json'))['characters']
        self.assertNotIn(LST, old)  # non-object guildmate entry removed
        self.assertEqual(old['goldfix-other'], {'owner': 'guildmate', 'status': 404, 'why': 'error'})
        self.assertEqual(old[OWNER_SLUG], {'level': 47, 'gold_copper': 3})
        rows = self.sql("SELECT source, taken_at, extra_json FROM snapshots WHERE character_id=? AND source != 'journey-summary'", (gid,))
        cond = [json.loads(r[2]) for r in rows if r[0] == 'blizzard-api' and r[1].startswith(ANCIENT)]
        self.assertEqual(cond, [{'condensed_from': 'blizzard-api', 'level': 45, 'ilvl': 30}])  # condensed keeps its keys
        self.scan()
        before = self.state()
        con = sqlite3.connect(self.db); self.m.cleanup(con, keep_raw=DATE); con.commit(); con.close()
        self.assertEqual(self.state(), before)  # second cleanup changes nothing
        self.run_main(); self.scan()  # second pull: end state still closed

    def test_g9_no_unknown_sink_holds_the_guildmate(self):
        self.dirty_world(); self.run_main()
        con = sqlite3.connect(self.db); slugs = self.m.guildmate_slugs(con); con.close()
        gm = '|'.join(map(re.escape, sorted(slugs)))  # only the listed sink paths are exempt (Review 1 Low)
        listed = re.compile(r'^(raw/blizzard-api/[^/]+/(_guild/(roster|guild)\.json|summary\.json|(' + gm + r')/(profile|professions|attunement)'
                            r'\.json)|journey/summary/(index|' + gm + r')\.json|companion/latest\.json|waypoint\.db(-journal|-wal|-shm)?)$')
        def leaks(): return sorted(r for r, p in walk(self.d) if not listed.match(r)
                                   and any(s.encode() in pathlib.Path(p).read_bytes() for s in slugs))
        self.assertEqual(leaks(), [])
        strays = sorted(['journey/summary/stray.json'] + [f'raw/blizzard-api/{DATE}/{p}/stray.json' for p in ('_guild', '_static', GM)])
        for rel in strays: self.wr(os.path.join(self.d, *rel.split('/')), {'slug': GM})
        self.assertEqual(leaks(), strays)  # the detector itself catches an unlisted file in every exempted folder

    def test_g10_write_site_census(self):
        with open(os.path.join(ROOT, 'scripts', 'blizzard_pull.py'), encoding='utf-8') as f: src = f.read()
        counts = {t: src.count(t) for t in ('INSERT INTO snapshots', 'UPDATE snapshots', 'DELETE FROM snapshots',
                                             'INSERT INTO journey_summaries', 'INSERT INTO characters', 'UPDATE characters',
                                             'json.dump(', 'guarded_fs.unlink')}
        counts['save('] = len(re.findall(r'(?<![\w.])save\(', src)) - 1  # minus the def
        self.assertEqual(counts, {'INSERT INTO snapshots': 3, 'UPDATE snapshots': 2, 'DELETE FROM snapshots': 1,
                                  'INSERT INTO journey_summaries': 1, 'INSERT INTO characters': 1, 'UPDATE characters': 1,
                                  'json.dump(': 6, 'guarded_fs.unlink': 4, 'save(': 8})

    def test_g11_owner_character_unchanged_by_guildmate_strip(self):
        self.run_main()
        oid = self.sql("SELECT id FROM characters WHERE name='Arbrook' AND surname='Rosandale'")[0][0]
        owner = lambda: ([r[1:] for r in self.sql("SELECT * FROM snapshots WHERE character_id=? ORDER BY source", (oid,))],
                         self.sql('SELECT * FROM journey_summaries WHERE character_id=?', (oid,)),
                         self.rd(os.path.join(self.rp(DATE, OWNER_SLUG), 'profile.json')))
        before = owner()
        self.dirty_world()
        con = sqlite3.connect(self.db); self.m.cleanup(con, keep_raw=DATE); con.commit(); con.close()
        self.assertEqual(owner(), before)

    def test_g2_raise_closes_the_db_connection(self):  # every gf.check site, not only the report entry (Review 1 Low)
        real_check = gf.check
        for kind in ('report failure', 'report entry', 'snapshot extra', 'journey row', 'journey extra', 'journey file'):
            opened, bad = [], (lambda obj, k, kind=kind: real_check({**obj, 'gear': 1} if k == kind else obj, k))
            with self.subTest(kind=kind), mock.patch.object(gf, 'check', side_effect=bad):
                with self.assertRaisesRegex(gf.GuildmateFieldError, kind):
                    self.run_main(get=api(404) if kind == 'report failure' else None, connections=opened)
                self.assertTrue(opened)
                for c in opened: self.assertRaises(sqlite3.ProgrammingError, c.execute, 'SELECT 1')

    def test_denial_closes_the_db_connection(self):  # Review 1 High: CredentialPathDenied after the DB opens; exit 2 kept
        opened = []
        with mock.patch.object(self.m, 'pull_char', side_effect=self.m.guarded_fs.CredentialPathDenied('x', 'rule')):
            self.assertEqual(self.run_main(connections=opened), 2)  # exits_2_on_denial path
        self.assertTrue(opened)
        for c in opened: self.assertRaises(sqlite3.ProgrammingError, c.execute, 'SELECT 1')

    def test_object_quest_name_is_projected_not_raised(self):  # Review 1 High: external API data never aborts the pull
        self.run_main(get=api(quest_name={'en_US': 'Q'}))
        self.assertEqual(self.rd(os.path.join(self.rp(DATE, GM), 'attunement.json')), {'quests': [{'id': 4182}]})
        self.assertEqual(self.sql("SELECT COUNT(*) FROM snapshots WHERE source='blizzard-api' AND " + GM_IDS)[0][0], 1)
        self.scan()
