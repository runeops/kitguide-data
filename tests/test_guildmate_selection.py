"""Guild roster members above level 25 become tracked guildmates, public fields only (KGD-guildmates-level-25-v1).
Synthetic names only (Goldfix + surnames), guild slug testg.
"""
import contextlib, importlib.util, json, os, shutil, sqlite3, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)
import test_tracked_characters_hygiene as hyg  # noqa: E402
from waypoint import guildmate_select as gs  # noqa: E402

setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster
DATE = '2026-12-21'
sl = lambda sn: 'goldfix-' + sn.lower()
SURNAMES = ['Alpha', 'Bravo', 'Charlie', 'Delta', 'Echo', 'Foxtrot', 'Golf', 'Hotel']

def member(sn, level, name='Goldfix'):
    ch = {'slug': sl(sn), 'level': level, 'id': 100, 'surname': sn, **({'name': name} if name is not None else {})}
    return {'character': ch, 'rank': 3}

def load():
    spec = importlib.util.spec_from_file_location('bp_gsel', os.path.join(ROOT, 'scripts', 'blizzard_pull.py'))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    m.LEGACY_TABLE = {'points': {61001: 1}, 'zero_point_ids': frozenset()}
    return m

def bloated_profile(sn):
    return {'id': 100, 'name': 'Goldfix', 'surname': sn, 'level': 40, 'character_class': {'name': 'Mage'},
            'last_login_timestamp': 1763884800000, 'equipped_item_level': 44, 'average_item_level': 45,
            'faction': {'name': 'Alliance'}, 'achievement_points': 900, 'experience': 5, 'guild': {'name': 'Testg'},
            'race': {'name': 'Human'}, 'gender': {'name': 'Female'}, '_links': {'self': {}},
            'gear': {'x': 1}, 'achievements': {}, 'gold': 12345, 'statistics': {}}
class GuildmateSelection(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.db = os.path.join(self.d, 'waypoint.db')
        con = sqlite3.connect(self.db)
        with open(os.path.join(ROOT, 'db', 'schema.sql')) as f:
            con.executescript(f.read())
        con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Goldfix','Hotel','us','guildmate')")
        con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Goldfix','Golf','us','Otherowner')")
        con.commit(); con.close()
        self.cfg, self.cons = os.path.join(self.d, 'guildmates.json'), []
    def tearDown(self):  # every exit path closes the database, else Windows cannot delete it
        try:
            for c in self.cons:
                with self.assertRaises(sqlite3.ProgrammingError, msg='main left the database open'):
                    c.execute('SELECT 1')
        finally:
            for c in self.cons: c.close()
            shutil.rmtree(self.d)
    def put_cfg(self, cfg):
        with open(self.cfg, 'w') as f:
            f.write(cfg if isinstance(cfg, str) else json.dumps(cfg))
    def run_main(self, argv=(), members=None, roster_status=200, env=None, guild='testg', cfg=None, patch=None):
        m = load()
        m.BASE, m.DB = self.d, self.db
        self.called, real_connect = [], m.guarded_fs.sqlite_connect
        connect = lambda *a, **k: self.cons.append(real_connect(*a, **k)) or self.cons[-1]
        members = [member('Alpha', 26), member('Bravo', 25)] if members is None else members

        def g(path, ns, **params):
            self.called.append(path)
            if path.endswith('/roster'):
                return roster_status, ({'members': members} if roster_status == 200 else None), None
            if path.startswith('/data/wow/guild/'):
                return 200, {'member_count': len(members)}, None
            if path == '/data/wow/achievement-category/index':
                return 200, {'root_categories': []}, None
            if path.startswith('/profile/wow/character/goldfix-'):
                sn = path.split('/profile/wow/character/goldfix-')[1].split('/')[0].capitalize()
                rest = path.split('/profile/wow/character/goldfix-')[1]
                if '/' not in rest:
                    return 200, bloated_profile(sn), None
                if rest.endswith('/professions'):
                    return 200, {'primaries': []}, None
                if rest.endswith('/quests/completed'):
                    return 200, {'quests': [{'id': 4182}, {'id': 99}]}, None
                self.fail(f'guildmate pull requested forbidden subdoc {path}')
            return 404, None, None

        if cfg is not None:
            self.put_cfg(cfg)
        e = {'WAYPOINT_GUILD_SLUG': guild or '', 'WAYPOINT_GUILDMATE_LEVEL_ABOVE': ''}
        e.update(env or {})
        with contextlib.ExitStack() as st:
            for pt in (mock.patch.object(gs, 'CONFIG', self.cfg), mock.patch.object(m, '_token'),
                       mock.patch.object(m, 'get', side_effect=g), mock.patch('builtins.print'),
                       mock.patch.object(m.guarded_fs, 'sqlite_connect', side_effect=connect),
                       mock.patch.object(sys, 'argv', ['blizzard_pull.py', '--date', DATE] + list(argv)),
                       mock.patch.dict(os.environ, e)):
                st.enter_context(pt)
            if patch:
                st.enter_context(patch(m))
            try:
                m.main(); code = 0
            except SystemExit as ex:
                code = ex.code
        return code, '' if code in (0, None) else str(code)
    def summary(self):
        return self.js(os.path.join(self.d, 'raw', 'blizzard-api', DATE, 'summary.json'))
    def js(self, path):
        with open(path) as f:
            return json.load(f)
    def raw_dir(self, day, s):
        return os.path.join(self.d, 'raw', 'blizzard-api', day, s)
    def q(self, sql):
        con = sqlite3.connect(self.db)
        try:
            return con.execute(sql).fetchall()
        finally:
            con.close()
    def owners(self):
        return dict(self.q("SELECT lower(name || '-' || surname), owner FROM characters"))
    def pulled(self):
        return sorted({p.split('/')[4] for p in self.called if p.startswith('/profile/wow/character/')})
    def test_select_strictly_above_skips_bad_levels_dedups_and_sorts(self):
        ms = [member('Charlie', 26), member('Alpha', 25), member('Bravo', 60), member('Bravo', 61),
              member('Delta', None), member('Echo', True), member('Foxtrot', '40'), {'character': {'level': 50}},
              member('Golf', 50, name=None), member('Hotel', 50), 'junk']
        got = gs.select_roster_guildmates(ms, 25, {sl('Hotel')})
        self.assertEqual([(s, lv) for s, _, _, lv in got], [(sl('Bravo'), 60), (sl('Charlie'), 26)])
        self.assertEqual(gs.select_roster_guildmates(None, 25, set()), [])
    def test_forbidden_key_matching_is_exact(self):
        gs.assert_guildmate_fields({'statuses': {'profile': 200, 'quests/completed': 200}}, gs.GUILDMATE_REPORT_KEYS)
        for k in 'gear equipment achievements legacy_count gold stat stats statistics quests reputations pvp guild'.split():
            with self.subTest(k=k), self.assertRaises(gs.GuildmateFieldError):
                gs.assert_guildmate_fields({'professions': [{'nested': {k: 1}}]}, gs.GUILDMATE_REPORT_KEYS)
    def test_config_defaults_file_and_env(self):
        self.assertEqual(gs.load_guildmate_config(self.cfg), {'roster_level_above': 25, 'max_new_per_run': 40})
        self.put_cfg('{"roster_level_above": 30, "max_new_per_run": 5}')
        self.assertEqual(gs.load_guildmate_config(self.cfg), {'roster_level_above': 30, 'max_new_per_run': 5})
        with mock.patch.dict(os.environ, {'WAYPOINT_GUILDMATE_LEVEL_ABOVE': '10'}):
            self.assertEqual(gs.load_guildmate_config(self.cfg)['roster_level_above'], 10)
        code, _ = self.run_main(members=[member('Alpha', 26), member('Bravo', 25)],
                                env={'WAYPOINT_GUILDMATE_LEVEL_ABOVE': '24'})
        self.assertEqual(code, 0)
        self.assertEqual(self.summary()['guildmate_selection'], {'level_above': 24, 'added': 2, 'reason': 'ok'})
        for bad in ('{"roster_level_above": true}', '{"max_new_per_run": 0}', '{"roster_level_above": "25"}',
                    '{"max_new_per_run": 2.5}', '[]', '{bad'):
            self.put_cfg(bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                gs.load_guildmate_config(self.cfg)
    def test_bad_config_or_env_exits_nonzero_before_login(self):
        for cfg, env in (('{"roster_level_above": 0}', None), (None, {'WAYPOINT_GUILDMATE_LEVEL_ABOVE': 'x'}),
                         (None, {'WAYPOINT_GUILDMATE_LEVEL_ABOVE': '-3'})):
            with self.subTest(cfg=cfg, env=env):
                code, err = self.run_main(cfg=cfg, env=env)
                self.assertNotIn(code, (0, None))
                self.assertIn('guildmate config', err)
                self.assertEqual(self.called, [])
    def test_main_adds_above_25_keeps_existing_and_excludes_owner_rows(self):
        n, rsn = hyg.fixture_characters()[0]  # an owner roster character on the guild roster
        ms = [member('Alpha', 26), member('Bravo', 25), member('Golf', 55), member('Hotel', 12),
              {'character': {'slug': (n + '-' + rsn).lower(), 'name': n, 'surname': rsn, 'level': 50}, 'rank': 1}]
        code, _ = self.run_main(members=ms)
        self.assertEqual(code, 0)
        own = self.owners()
        self.assertEqual(own[sl('Alpha')], 'guildmate')
        self.assertNotIn(sl('Bravo'), own)
        self.assertEqual(own[sl('Golf')], 'Otherowner')  # off-roster non-guildmate row never becomes a guildmate
        self.assertNotEqual(own.get((n + '-' + rsn).lower()), 'guildmate')  # owner roster character never a guildmate
        self.assertEqual(own[sl('Hotel')], 'guildmate')  # existing guildmate at or below 25 stays tracked
        self.assertIn(sl('Hotel'), self.pulled())
        self.assertEqual(self.summary()['guildmate_selection'], {'level_above': 25, 'added': 1, 'reason': 'ok'})
    def test_max_new_per_run_exits_before_any_guildmate_pull(self):
        code, err = self.run_main(members=[member(s, 40) for s in SURNAMES[:3]], cfg={'max_new_per_run': 2})
        self.assertNotIn(code, (0, None))
        self.assertIn('max_new_per_run', err)
        self.assertEqual(self.pulled(), [])
    def test_roster_unavailable_or_unconfigured_adds_nothing_but_pulls_existing(self):
        for kw, guild in (({'roster_status': 404}, 'testg'), ({}, None)):
            with self.subTest(kw=kw, guild=guild):
                code, _ = self.run_main(guild=guild, **kw)
                self.assertEqual(code, 0)
                sel = self.summary()['guildmate_selection']
                self.assertEqual((sel['added'], sel['reason']), (0, 'roster unavailable'))
                self.assertIn(sl('Hotel'), self.pulled())
                self.assertNotIn(sl('Alpha'), self.pulled())
    def test_explicit_slugs_ignore_roster_and_no_db_writes_nothing(self):
        code, _ = self.run_main(argv=[sl('Bravo')])
        self.assertEqual(code, 0)
        self.assertEqual(self.summary()['guildmate_selection']['reason'], 'explicit slugs')
        self.assertNotIn(sl('Alpha'), self.pulled())
        before = self.q("SELECT COUNT(*) FROM snapshots")
        code, _ = self.run_main(argv=['--no-db'])
        self.assertEqual(code, 0)
        self.assertIn(sl('Alpha'), self.pulled())
        self.assertEqual(self.q("SELECT COUNT(*) FROM snapshots"), before)
        self.assertNotIn(sl('Alpha'), self.owners())
    def scan(self, obj, path='$'):
        if isinstance(obj, dict):
            for k, v in obj.items():
                self.assertFalse(gs._forbidden(k) and path != '$', f'{path}.{k}')
                self.scan(v, f'{path}.{k}')
        elif isinstance(obj, list):
            for v in obj:
                self.scan(v, path + '[]')
    def test_end_to_end_guildmate_outputs_are_public_only(self):
        raw = self.raw_dir('2026-12-20', sl('Hotel'))
        os.makedirs(raw)
        with open(os.path.join(raw, 'profile.json'), 'w') as f:
            json.dump(bloated_profile('Hotel'), f)
        code, _ = self.run_main(members=[member('Alpha', 26)])
        self.assertEqual(code, 0)
        rows = self.q("SELECT s.gear_json, s.talents_json, s.gold_copper, s.extra_json FROM snapshots s "
                      "JOIN characters c ON c.id=s.character_id WHERE c.owner='guildmate' AND s.source='blizzard-api'")
        self.assertEqual(len(rows), 2)
        for gear, tal, gold, extra in rows:
            self.assertEqual((gear, tal, gold), (None, None, None))
            ex = json.loads(extra)
            self.assertTrue(set(ex) <= gs.GUILDMATE_EXTRA_KEYS)
            self.scan(ex)
        for gold, lids, lc, llu in self.q("SELECT j.gold_copper, j.legacy_ids_json, j.legacy_count, j.last_level_up_at "
                                          "FROM journey_summaries j JOIN characters c ON c.id=j.character_id "
                                          "WHERE c.owner='guildmate'"):
            self.assertEqual((gold, lids, lc, llu), (None, None, None, None))
        summ = self.summary()
        for s in (sl('Alpha'), sl('Hotel')):
            self.assertTrue(set(summ['characters'][s]) <= gs.GUILDMATE_REPORT_KEYS)
            self.scan(summ['characters'][s])
            jf = self.js(os.path.join(self.d, 'journey', 'summary', s + '.json'))
            self.assertTrue(set(jf) <= gs.GUILDMATE_JOURNEY_FILE_KEYS)
            self.scan(jf)
            for day in ([DATE, '2026-12-20'] if s == sl('Hotel') else [DATE]):
                d = self.raw_dir(day, s)
                self.assertTrue(set(os.listdir(d)) <= {'profile.json', 'professions.json', 'attunement.json'})
                prof = self.js(os.path.join(d, 'profile.json'))
                self.assertTrue(set(prof) <= set(gs.GUILDMATE_PROFILE_KEEP), prof.keys())
    def test_mutations_raise_guildmate_field_error(self):
        def add_pub(key):
            def p(m):
                orig = m.guildmate_public
                def wrapped(summ, docs):
                    out = orig(summ, docs); out[key] = {'x': 1}; return out
                return mock.patch.object(m, 'guildmate_public', side_effect=wrapped)
            return p
        for key in ('gear', 'achievements', 'gold_copper', 'statistics'):
            with self.subTest(key=key), self.assertRaises(gs.GuildmateFieldError):
                self.run_main(members=[member('Alpha', 26)], patch=add_pub(key))

        def add_journey(m):
            orig = m.build_journey_row
            def wrapped(*a):
                rec = orig(*a)
                return dict(rec, legacy_count=3) if rec['owner'] == 'guildmate' else rec
            return mock.patch.object(m, 'build_journey_row', side_effect=wrapped)
        with self.assertRaises(gs.GuildmateFieldError):
            self.run_main(members=[member('Alpha', 26)], patch=add_journey)
    def test_review1_nested_private_keys_and_string_roster_level(self):
        with self.assertRaises(gs.GuildmateFieldError):
            gs.slim_guildmate_profile({'id': 1, 'name': 'Goldfix', 'character_class': {'gear': {'x': 1}}})
        with self.assertRaises(gs.GuildmateFieldError):
            gs.assert_guildmate_fields({'professions': [{'stat_bonus': 1}]}, gs.GUILDMATE_REPORT_KEYS)
        gs.assert_guildmate_fields({'statuses': {'profile': 200}}, gs.GUILDMATE_REPORT_KEYS)
        code, _ = self.run_main(members=[member('Alpha', 26), member('Bravo', '40')])
        self.assertEqual(code, 0)
        self.assertIn(sl('Alpha'), self.pulled())
        self.assertNotIn(sl('Bravo'), self.pulled())
        self.assertEqual(self.summary()['guildmate_selection'], {'level_above': 25, 'added': 1, 'reason': 'ok'})
    def test_review2_strip_nested_profile_key_and_condensed_extra(self):
        raw = self.raw_dir('2026-12-20', sl('Hotel'))
        os.makedirs(raw)
        with open(os.path.join(raw, 'profile.json'), 'w') as f:
            json.dump({'id': 1, 'name': 'Goldfix', 'character_class': {'gear': 1}}, f)
        with self.assertRaises(gs.GuildmateFieldError):
            self.run_main(members=[member('Alpha', 26)])
        with open(os.path.join(raw, 'profile.json'), 'w') as f:
            json.dump({'id': 1, 'name': 'Goldfix', 'character_class': {'name': 'Mage'}, 'guild': {'name': 'Testg'}}, f)
        self.assertEqual(self.run_main(members=[member('Alpha', 26)])[0], 0)
        self.assertEqual(self.js(os.path.join(raw, 'profile.json')), {'id': 1, 'name': 'Goldfix',
                                                                     'character_class': {'name': 'Mage'}})
        con = sqlite3.connect(self.db)
        con.execute("UPDATE snapshots SET taken_at='2026-01-01 00:00:00' WHERE source='blizzard-api'")
        m = load(); m.condense_old(con); con.commit()
        rows = con.execute("SELECT s.extra_json FROM snapshots s JOIN characters c ON c.id=s.character_id "
                           "WHERE c.owner='guildmate' AND s.is_summary=1 AND s.source='blizzard-api'").fetchall()
        con.close()
        self.assertTrue(rows)
        for (ex,) in rows:
            self.assertEqual(set(json.loads(ex)), {'condensed_from', 'level', 'ilvl'})
            gs.assert_guildmate_fields(json.loads(ex), gs.GUILDMATE_EXTRA_KEYS)
