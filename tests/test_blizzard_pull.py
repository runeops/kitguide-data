"""Offline tests for scripts/blizzard_pull.py. No network, no secrets, no live DB.

Run: python3 -m unittest discover -s tests
"""
import contextlib, gc, importlib.util, io, json, os, sqlite3, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import test_no_guild_name  # noqa: E402
import test_tracked_characters_hygiene as hyg  # noqa: E402
OWNER = "Testowner"  # the owner of the pinned fixture roster (hyg.pin_fixture_roster)

setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the roster the tests seed from

# Synthetic Legacy allowlist (13 one-point ids, 2 zero-point ids): no test here depends on the production ids.
SYNTH = {'points': {61001 + i: 1 for i in range(13)}, 'zero_point_ids': frozenset({62354, 62356})}


def load():
    spec = importlib.util.spec_from_file_location('bp', os.path.join(ROOT, 'scripts', 'blizzard_pull.py'))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    m.LEGACY_TABLE = SYNTH
    return m


def fake_get(path, ns, **params):
    if path.endswith('/roster'):
        return 200, {'members': [{'character': {'slug': 'testg-guildmate', 'level': 50, 'id': 1}, 'rank': 0}]}, None
    if path.startswith('/data/wow/guild/'):
        return 200, {'member_count': 1}, None
    if path == '/data/wow/achievement-category/index':
        return 200, {'root_categories': []}, None
    if path == '/profile/wow/character/arbrook-rosandale':
        return 200, {'id': 7, 'name': 'Arbrook', 'surname': 'Rosandale', 'level': 47,
                     'equipped_item_level': 40, 'last_login_timestamp': 1763884800000}, None
    if path.startswith('/profile/wow/character/arbrook-rosandale/'):
        return 404, None, None
    return 404, None, None


class Tmp:
    def __enter__(self):
        self.d = tempfile.mkdtemp()
        self.db = os.path.join(self.d, 'waypoint.db')
        con = sqlite3.connect(self.db)
        con.executescript(open(os.path.join(ROOT, 'db', 'schema.sql')).read())
        con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Arbrook','Rosandale','us','" + OWNER + "')")
        con.commit(); con.close()
        return self

    def __exit__(self, *a):
        # A sqlite3 connection nobody closed (blizzard_pull.main leaves one when it exits on an
        # error) is freed only by the cycle collector (it and its statement cache refer to each
        # other), and until then the file stays open, which Windows cannot delete.
        gc.collect()
        import shutil; shutil.rmtree(self.d)


def run(m, tmp, argv):
    m.BASE, m.DB = tmp.d, tmp.db
    with mock.patch.object(m, '_token'), mock.patch.object(m, 'get', side_effect=fake_get), \
         mock.patch.object(sys, 'argv', ['blizzard_pull.py'] + argv), mock.patch('builtins.print'), \
         mock.patch.dict(os.environ, {'WAYPOINT_GUILD_SLUG': 'example-guild'}):  # keeps the guild pull exercised
        m.main()


def count(db):
    con = sqlite3.connect(db); n = con.execute('SELECT COUNT(*) FROM snapshots').fetchone()[0]; con.close(); return n


class BlizzardPull(unittest.TestCase):
    def test_date_with_space_is_not_treated_as_a_slug(self):
        m = load()
        with Tmp() as t:
            run(m, t, ['--no-db', '--date', '2026-01-02'])
            with open(os.path.join(t.d, 'raw', 'blizzard-api', '2026-01-02', 'summary.json')) as f:
                summ = json.load(f)
            self.assertEqual(list(summ['characters']), ['arbrook-rosandale'])

    def test_date_with_equals(self):
        m = load()
        with Tmp() as t:
            run(m, t, ['--no-db', '--date=2026-01-03'])
            self.assertTrue(os.path.exists(os.path.join(t.d, 'raw', 'blizzard-api', '2026-01-03', 'summary.json')))

    def test_bad_date_exits(self):
        m = load()
        with Tmp() as t, self.assertRaises(SystemExit):
            run(m, t, ['--no-db', '--date', 'arbrook-rosandale'])

    def test_no_db_never_writes(self):
        m = load()
        with Tmp() as t:
            before = os.path.getmtime(t.db)
            run(m, t, ['--no-db', '--date=2026-01-04'])
            self.assertEqual(count(t.db), 0)
            self.assertEqual(os.path.getmtime(t.db), before)

    def test_no_db_without_database_does_not_create_one(self):
        m = load()
        with Tmp() as t:
            os.remove(t.db)
            run(m, t, ['--no-db', '--date=2026-01-05', 'arbrook-rosandale'])
            self.assertFalse(os.path.exists(t.db))

    def test_db_write_appends_snapshot(self):
        m = load()
        with Tmp() as t:
            run(m, t, ['--date=2026-01-06'])
            con = __import__('sqlite3').connect(t.db)
            sources = dict(con.execute("SELECT source, COUNT(*) FROM snapshots GROUP BY source"))
            con.close()
            self.assertEqual(sources.get('blizzard-api'), 1)
            # T-005: a DB run seeds the missing roster characters (config/tracked_characters.json: Selorbrook,
            # Rosanbrook, Garanley, Norordale here), so they get journey summaries too (no pulled data: 404).
            self.assertEqual(sources.get('journey-summary'), 5)

    def test_last_login_is_central_time_regardless_of_tz(self):
        m = load()
        # time.tzset is POSIX only: on Windows the process zone cannot be switched, and the same
        # assertion runs in the runner's own zone (ms_to_ct uses ZoneInfo, tzdata installed).
        tzset = getattr(__import__('time'), 'tzset', lambda: None)
        with mock.patch.dict(os.environ, {'TZ': 'UTC'}):
            tzset()
            # 2025-11-23 08:00 UTC == 02:00 CST
            self.assertEqual(m.ms_to_ct(1763884800000), '2025-11-23 02:00 CT')
        tzset()

    def test_condense_drops_detail_json_including_professions(self):
        m = load()
        with Tmp() as t:
            con = sqlite3.connect(t.db)
            con.execute("""INSERT INTO snapshots(character_id,taken_at,source,level,gear_json,talents_json,professions_json,extra_json)
                           VALUES(1,'2000-01-01 00:00:00','blizzard-api',10,'[]','{}','[]','{}')""")
            m.condense_old(con); con.commit()
            row = con.execute('SELECT gear_json,talents_json,professions_json,is_summary FROM snapshots').fetchone()
            con.close()
            self.assertEqual(row, (None, None, None, 1))

    def test_missing_subdocs_are_unknown_not_zero(self):
        m = load()
        out = m.summarize({'profile': {'name': 'A', 'level': 47}}, {61001: 'x'})
        for k in ('achievements_completed', 'legacy_completed', 'gear', 'professions', 'quests_completed', 'specializations'):
            self.assertIsNone(out[k], k)

    def test_empty_legacy_catalog_means_unknown(self):
        m = load()
        docs = {'profile': {}, 'achievements': {'achievements': [{'id': 61001, 'completed_timestamp': 1}]}}
        self.assertIsNone(m.summarize(docs, {})['legacy_completed'])
        self.assertEqual(len(m.summarize(docs, {61001: 'x'})['legacy_completed']), 1)

    def test_tierless_profession_counted_once(self):
        m = load()
        docs = {'profile': {}, 'professions': {'primaries': [
            {'profession': {'name': 'Leatherworking'}, 'skill_points': 197, 'max_skill_points': 225, 'known_recipes': [{}]}]}}
        self.assertEqual(m.summarize(docs, {})['professions'],
                         [{'name': 'Leatherworking', 'kind': 'primaries', 'skill': 197, 'max': 225, 'recipes': 1}])

    def test_dungeons_cover_every_expansion(self):
        m = load()
        inst = lambda n: {'instance': {'name': n}, 'modes': []}
        docs = {'profile': {}, 'encounters/dungeons': {'expansions': [{'instances': [inst('A')]}, {'instances': [inst('B')]}]}}
        self.assertEqual([d['name'] for d in m.summarize(docs, {})['dungeons']], ['A', 'B'])

    def test_token_never_sent_off_api_host(self):
        m = load()
        with mock.patch.object(m.S, 'get') as g:
            st, body, _ = m.get('https://example.com/x', 'ns')
            g.assert_not_called()
            self.assertEqual(st, 0)

    def test_failed_subdocs_store_null_columns(self):
        m = load()
        with Tmp() as t:
            run(m, t, ['--date=2026-01-07'])
            con = sqlite3.connect(t.db)
            row = con.execute('SELECT gear_json, professions_json, extra_json FROM snapshots').fetchone(); con.close()
            self.assertIsNone(row[0]); self.assertIsNone(row[1])
            self.assertEqual(json.loads(row[2])['statuses']['equipment'], 404)

    def test_exit_nonzero_when_every_pull_fails(self):
        m = load()
        with Tmp() as t, self.assertRaises(SystemExit):
            m.BASE, m.DB = t.d, t.db
            with mock.patch.object(m, '_token'), mock.patch.object(m, 'get', return_value=(0, {'error': 'x'}, None)), \
                 mock.patch.object(sys, 'argv', ['b', '--no-db', '--date=2026-01-08']), mock.patch('builtins.print'):
                m.main()

    def test_failed_login_leaves_no_dated_folder(self):
        m = load()
        with Tmp() as t:
            m.BASE, m.DB = t.d, t.db
            with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(sys, 'argv', ['b', '--date=2026-01-09']):
                with self.assertRaises(SystemExit):
                    m.main()
            self.assertFalse(os.path.exists(os.path.join(t.d, 'raw', 'blizzard-api', '2026-01-09')))

    def test_guildmate_fetches_only_profile_and_professions(self):
        m = load()
        called = []
        def g(path, ns, **params):
            called.append(path)
            if path.endswith('/roster'):
                return 200, {'members': []}, None
            if path.startswith('/data/wow/guild/'):
                return 200, {'member_count': 0}, None
            if path == '/data/wow/achievement-category/index':
                return 200, {'root_categories': []}, None
            if path == '/profile/wow/character/testg-guildmate':
                return 200, {'id': 9, 'name': 'Testg', 'surname': 'Guildmate', 'level': 47,
                             'equipped_item_level': 40, 'last_login_timestamp': 1763884800000,
                             'character_class': {'name': 'Warrior'},
                             'faction': {'name': 'Alliance'}}, None
            if path == '/profile/wow/character/testg-guildmate/professions':
                return 200, {'primaries': [{'profession': {'name': 'Mining'}, 'skill_points': 10,
                                            'max_skill_points': 75}]}, None
            if path == '/profile/wow/character/testg-guildmate/quests/completed':
                return 200, {'quests': [{'id': 4182}, {'id': 99}, {'id': 4183}]}, None
            if path.startswith('/profile/wow/character/testg-guildmate/'):
                self.fail(f'guildmate pull requested forbidden subdoc {path}')
            return 404, None, None
        with Tmp() as t:
            con = __import__('sqlite3').connect(t.db)
            con.execute("INSERT INTO characters(name,surname,region,owner,class) VALUES('Testg','Guildmate','us','guildmate','Warrior')")
            con.commit(); con.close()
            m.BASE, m.DB = t.d, t.db
            with mock.patch.object(m, '_token'), mock.patch.object(m, 'get', side_effect=g), \
                 mock.patch.object(__import__('sys'), 'argv', ['b', '--date=2026-01-10']), mock.patch('builtins.print') as pr:
                m.main()
            printed = ' '.join(str(a) for c in pr.call_args_list for a in c.args)
            self.assertIn('attune unknown', printed)  # T-008 (Sentinel M5): never "attune 2/16" or "0/16"
            self.assertNotIn('/16', printed)
            paths = [x for x in called if 'testg-guildmate' in x]
            self.assertEqual(paths, [
                '/profile/wow/character/testg-guildmate',
                '/profile/wow/character/testg-guildmate/professions',
                '/profile/wow/character/testg-guildmate/quests/completed',
            ])
            raw_dir = __import__('os').path.join(t.d, 'raw', 'blizzard-api', '2026-01-10', 'testg-guildmate')
            files = sorted(__import__('os').listdir(raw_dir))
            self.assertEqual(files, ['attunement.json', 'professions.json', 'profile.json'])
            with open(__import__('os').path.join(raw_dir, 'attunement.json')) as fh:
                att = __import__('json').load(fh)
            self.assertEqual([q['id'] for q in att['quests']], [4182, 4183])
            self.assertNotIn(99, [q['id'] for q in att['quests']])
            con = __import__('sqlite3').connect(t.db)
            row = con.execute("""SELECT s.level, s.ilvl, s.gear_json, s.talents_json, s.professions_json, s.extra_json
                                 FROM snapshots s JOIN characters c ON c.id=s.character_id
                                 WHERE c.owner='guildmate' AND s.source='blizzard-api'""").fetchone()
            con.close()
            self.assertEqual(row[0], 47)
            self.assertEqual(row[1], 40)
            self.assertIsNone(row[2]); self.assertIsNone(row[3])
            self.assertIsNotNone(row[4])
            extra = __import__('json').loads(row[5])
            self.assertEqual(set(extra) <= {'id', 'class', 'statuses', 'last_login_ct', 'attunement'}, True)
            self.assertNotIn('quests_completed', extra)
            self.assertNotIn('legacy_completed', extra)
            self.assertEqual(extra['attunement']['steps_done'], 2)
            self.assertEqual(extra['attunement']['total'], 16)
            self.assertIn('last_login_ct', extra)

    def test_owner_still_requests_equipment(self):
        m = load()
        called = []
        def g(path, ns, **params):
            called.append(path)
            return fake_get(path, ns, **params)
        with Tmp() as t:
            m.BASE, m.DB = t.d, t.db
            with mock.patch.object(m, '_token'), mock.patch.object(m, 'get', side_effect=g), \
                 mock.patch.object(__import__('sys'), 'argv', ['b', '--no-db', '--date=2026-01-11']), mock.patch('builtins.print'):
                m.main()
        self.assertIn('/profile/wow/character/arbrook-rosandale/equipment', called)

    def test_prune_raw_deletes_only_folders_older_than_30_days(self):
        m = load()
        with Tmp() as t:
            m.BASE = t.d
            raw = __import__('os').path.join(t.d, 'raw', 'blizzard-api')
            for name in ('2026-01-01', '2026-10-24', '2026-10-25'):
                __import__('os').makedirs(__import__('os').path.join(raw, name))
                open(__import__('os').path.join(raw, name, 'keep.txt'), 'w').write('x')
            # today = 2026-11-23; 30 days back is 2026-10-24 inclusive
            now = __import__('datetime').datetime(2026, 11, 23, tzinfo=m.CT)
            removed = m.prune_raw(days=30, now=now)
            self.assertEqual(removed, ['2026-01-01'])
            self.assertFalse(__import__('os').path.isdir(__import__('os').path.join(raw, '2026-01-01')))
            self.assertTrue(__import__('os').path.isdir(__import__('os').path.join(raw, '2026-10-24')))
            self.assertTrue(__import__('os').path.isdir(__import__('os').path.join(raw, '2026-10-25')))

    def test_prune_gear_reports_older_than_30_days(self):
        import os, datetime
        m = load()
        with Tmp() as t:
            m.BASE = t.d
            gear = os.path.join(t.d, 'reports', 'gear')
            os.makedirs(gear)
            for name in ('2026-10-23.json', '2026-10-24.json', '2026-11-23.json', 'notes.txt'):
                open(os.path.join(gear, name), 'w').write('{}')
            now = datetime.datetime(2026, 11, 23, tzinfo=m.CT)
            self.assertEqual(m.prune_gear_reports(days=30, now=now), ['2026-10-23.json'])
            self.assertEqual(sorted(os.listdir(gear)), ['2026-10-24.json', '2026-11-23.json', 'notes.txt'])

    def test_prune_gear_reports_by_data_age_and_skips_odd_entries(self):
        import os, datetime, json
        m = load()
        with Tmp() as t:
            m.BASE = t.d
            gear = os.path.join(t.d, 'reports', 'gear')
            os.makedirs(os.path.join(gear, '2026-01-01.json'))           # a folder named like a report
            open(os.path.join(gear, '2026-02-31.json'), 'w').write('{}')  # not a real date
            with open(os.path.join(gear, '2026-11-20.json'), 'w') as fh:  # recent file, 40-day-old gear
                json.dump({"characters": [{"equipped_source": "blizzard-api", "equipped_as_of": "2026-10-14 09:00 CT"}]}, fh)
            with open(os.path.join(gear, '2026-11-21.json'), 'w') as fh:
                json.dump({"characters": [{"equipped_source": "Mastercraft", "equipped_as_of": "2026-10-01 09:00 CT"},
                                          {"equipped_source": "blizzard-api", "equipped_as_of": "2026-11-20 09:00 CT"}]}, fh)
            with open(os.path.join(gear, '2026-11-19.json'), 'w') as fh:  # odd shape ahead of an expired one
                json.dump({"characters": 1}, fh)
            with open(os.path.join(gear, '2026-10-01.json'), 'w') as fh:
                fh.write('{broken')
            now = datetime.datetime(2026, 11, 23, tzinfo=m.CT)
            self.assertEqual(m.prune_gear_reports(days=30, now=now), ['2026-10-01.json', '2026-11-20.json'])
            self.assertEqual(sorted(os.listdir(gear)),
                             ['2026-01-01.json', '2026-02-31.json', '2026-11-19.json', '2026-11-21.json'])

    def test_cleanup_strips_guildmate_raw_and_writes_journey_summary(self):
        m = load()
        with Tmp() as t:
            m.BASE, m.DB = t.d, t.db
            con = __import__('sqlite3').connect(t.db)
            con.execute("INSERT INTO characters(name,surname,region,owner,class) VALUES('Testg','Guildmate','us','guildmate','Warrior')")
            con.execute("""INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,gold_copper,gear_json,talents_json,professions_json,extra_json)
                           VALUES(1,'2026-11-23 03:00:00','blizzard-api',47,39,100,'[]','{}',
                                  '[{"name":"Mining","kind":"primaries","skill":10,"max":75,"recipes":0}]',
                                  '{"legacy_completed":[{"id":61001}],"last_login_ct":"2026-11-23 01:00 CT","id":7}')""")
            con.execute("""INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,gold_copper,gear_json,talents_json,professions_json,extra_json)
                           VALUES(2,'2026-11-23 03:00:00','blizzard-api',47,40,50,'[{"slot":"Head"}]','{}',
                                  '[{"name":"Blacksmithing","kind":"primaries","skill":1,"max":75,"recipes":0}]',
                                  '{"id":9,"quests_completed":3,"legacy_completed":[{"id":61002}],"last_login_ct":"2026-11-23 02:00 CT"}')""")
            con.commit()
            raw = __import__('os').path.join(t.d, 'raw', 'blizzard-api', '2026-11-23', 'testg-guildmate')
            __import__('os').makedirs(raw)
            for fn in ('profile.json', 'professions.json', 'equipment.json', 'quests.json'):
                open(__import__('os').path.join(raw, fn), 'w').write('{}')
            # leftover old folder should be pruned
            old = __import__('os').path.join(t.d, 'raw', 'blizzard-api', '2020-01-01', 'testg-guildmate')
            __import__('os').makedirs(old)
            open(__import__('os').path.join(old, 'equipment.json'), 'w').write('{}')
            now = __import__('datetime').datetime(2026, 11, 23, 12, 0, tzinfo=m.CT)
            m.ensure_schema(con)
            removed = m.cleanup(con, days=30, now=now)
            con.commit()
            self.assertEqual(removed, ['2020-01-01'])
            self.assertEqual(sorted(__import__('os').listdir(raw)), ['professions.json', 'profile.json'])
            self.assertFalse(__import__('os').path.exists(__import__('os').path.join(t.d, 'raw', 'blizzard-api', '2020-01-01')))
            # The owner snapshot detail remains
            n = con.execute("SELECT gear_json, ilvl, gold_copper FROM snapshots WHERE character_id=1 AND source='blizzard-api'").fetchone()
            self.assertEqual(n[0], '[]'); self.assertEqual(n[1], 39); self.assertEqual(n[2], 100)
            # guildmate snapshot stripped of gear/gold but keeps ilvl and attunement/login extras
            g = con.execute("SELECT gear_json, talents_json, ilvl, gold_copper, professions_json, extra_json FROM snapshots WHERE character_id=2 AND source='blizzard-api'").fetchone()
            self.assertIsNone(g[0]); self.assertIsNone(g[1]); self.assertEqual(g[2], 40); self.assertIsNone(g[3])
            self.assertIsNotNone(g[4])
            extra = __import__('json').loads(g[5])
            self.assertNotIn('quests_completed', extra)
            self.assertNotIn('legacy_completed', extra)
            self.assertEqual(extra.get('last_login_ct'), '2026-11-23 02:00 CT')
            # journey summary
            js = con.execute("SELECT level, ilvl, gold_copper, professions_json, legacy_count FROM journey_summaries WHERE character_id=1").fetchone()
            self.assertEqual(js[0], 47)
            self.assertEqual(js[1], 39)
            self.assertEqual(js[2], 100)
            self.assertIsNotNone(js[3])
            self.assertEqual(js[4], 1)
            gjs = con.execute("SELECT level, ilvl, gold_copper, legacy_count, professions_json, last_login_ct FROM journey_summaries WHERE character_id=2").fetchone()
            self.assertEqual(gjs[0], 47)
            self.assertEqual(gjs[1], 40)
            self.assertIsNone(gjs[2]); self.assertIsNone(gjs[3])
            self.assertIsNotNone(gjs[4])
            self.assertEqual(gjs[5], '2026-11-23 02:00 CT')
            idx = __import__('os').path.join(t.d, 'journey', 'summary', 'index.json')
            self.assertTrue(__import__('os').path.isfile(idx))
            con.close()

    def test_cleanup_does_not_delete_today_when_nothing_is_older_than_30_days(self):
        m = load()
        with Tmp() as t:
            m.BASE, m.DB = t.d, t.db
            raw = __import__('os').path.join(t.d, 'raw', 'blizzard-api', '2026-11-23')
            __import__('os').makedirs(raw)
            open(__import__('os').path.join(raw, 'summary.json'), 'w').write('{}')
            con = __import__('sqlite3').connect(t.db)
            now = __import__('datetime').datetime(2026, 11, 23, tzinfo=m.CT)
            m.ensure_schema(con)
            removed = m.cleanup(con, days=30, now=now)
            self.assertEqual(removed, [])
            self.assertTrue(__import__('os').path.isfile(__import__('os').path.join(raw, 'summary.json')))
            con.close()


class LegacyPoints(unittest.TestCase):
    """Legacy counts POINTS from the allowlist; zero-point ids are dropped; an unknown id is unknown, loudly."""
    FIFTEEN = [61001 + i for i in range(13)] + [62354, 62356]  # pre-fix shape: 13 point ids + 2 explore ids
    CAT = {i: 'Test' for i in FIFTEEN + [61999]}
    # Modeled on the real completed Legacy id set (real achievement ids, ids only): 13 point ids + 2 explore ids.
    REAL = [62006, 62007, 62008, 62012, 62013, 62014, 62018, 62024, 62025, 62026, 62028, 62031, 62032, 62354, 62356]

    def docs(self, ids):
        return {'profile': {}, 'achievements': {'achievements': [
            {'id': i, 'completed_timestamp': 1763884800000 + i} for i in ids]}}

    def test_summarize_thirteen_of_fifteen(self):
        out = load().summarize(self.docs(self.FIFTEEN + [500]), self.CAT)
        self.assertEqual(sorted(e['id'] for e in out['legacy_completed']), self.FIFTEEN[:13])
        self.assertTrue(all(set(e) == {'id', 'name', 'at'} for e in out['legacy_completed']))  # no 'points' stored
        self.assertNotIn('legacy_unknown', out)

    def test_real_ids_count_thirteen_through_summarize_and_the_journey_reader(self):
        m = load(); m.LEGACY_TABLE = m.legacy_points.load()  # the committed allowlist
        out = m.summarize(self.docs(self.REAL), {i: 'Test' for i in self.REAL})
        self.assertEqual(sorted(e['id'] for e in out['legacy_completed']), self.REAL[:13])
        stored = json.dumps({'legacy_completed': [{'id': i, 'name': 'Test'} for i in self.REAL]})  # pre-fix row
        self.assertEqual(m._legacy_from_extra(stored), (self.REAL[:13], 13))

    def test_onyxia_684_joins_the_catalog_136_and_counts(self):  # Lead 00:40 CT pin: legacy_catalog_size 136
        m = load(); m.LEGACY_TABLE = t = m.legacy_points.load()  # the committed allowlist
        base = sorted(i for i in list(t['points']) + list(t['zero_point_ids']) if i >= 61000)  # the 135 ids of the base
        cats = {1: base, 2: [684, 500]}  # Raids lists Onyxia and a classic id 500 that is on no allowlist

        def g(path, ns, **params):
            if path == '/data/wow/achievement-category/index':
                return 200, {'root_categories': [{'id': 1, 'name': 'Classes'}, {'id': 2, 'name': 'Raids'}]}, None
            return 200, {'achievements': [{'id': i, 'name': 'Test'} for i in cats[int(path.rsplit('/', 1)[1])]]}, None
        with tempfile.TemporaryDirectory() as d, mock.patch.object(m, 'get', side_effect=g):
            legacy = m.legacy_ids(d)
        self.assertEqual((len(base), len(legacy), 684 in legacy, 500 in legacy), (135, 136, True, False))
        out = m.summarize(self.docs([684, 62006, 500]), legacy)
        self.assertEqual(sorted(e['id'] for e in out['legacy_completed']), [684, 62006])
        self.assertEqual(m.legacy_points.score_entries(out['legacy_completed'], t), ([684, 62006], 2))

    def test_summarize_sums_points_from_the_given_table(self):
        table = {'points': {61001: 2, 61002: 1}, 'zero_point_ids': frozenset({62354})}
        m = load()
        out = m.summarize(self.docs([61001, 61002, 62354]), {61001: 'T', 61002: 'T', 62354: 'T'}, table)
        self.assertEqual(m.legacy_points.score_entries(out['legacy_completed'], table), ([61001, 61002], 3))

    def test_summarize_unknown_id_is_unknown(self):
        out = load().summarize(self.docs([61001, 61999, 62354]), self.CAT)
        self.assertIsNone(out['legacy_completed'])
        self.assertEqual(out['legacy_unknown'], [61999])

    def test_journey_reader_corrects_stored_rows(self):
        m = load()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            ids, pts = m._legacy_from_extra(json.dumps({'legacy_completed': [{'id': i} for i in self.FIFTEEN]}))
            self.assertEqual((ids, pts), (self.FIFTEEN[:13], 13))
            self.assertEqual(m._legacy_from_extra('{"legacy_completed": []}'), ([], 0))
        self.assertEqual(err.getvalue(), '')
        with contextlib.redirect_stderr(err):
            self.assertEqual(m._legacy_from_extra('{"legacy_completed": [{"id": 61001}, {"id": 61999}]}'), (None, None))
        lines = err.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn('61999', lines[0]); self.assertNotIn('61001', lines[0])

    def test_journey_row_counts_points_and_never_falls_back_past_an_unknown_row(self):
        m = load()
        with Tmp() as t:
            con = sqlite3.connect(t.db)
            old = json.dumps({'legacy_completed': [{'id': i} for i in self.FIFTEEN]})
            con.execute("INSERT INTO snapshots(character_id,taken_at,source,extra_json) VALUES(1,'2026-11-01 03:00:00','blizzard-api',?)", (old,))
            row = m.build_journey_row(con, 1, 'Goldfix', 'Test', 'Test', None, None)
            self.assertEqual((json.loads(row['legacy_ids_json']), row['legacy_count']), (self.FIFTEEN[:13], 13))
            con.execute("INSERT INTO snapshots(character_id,taken_at,source,extra_json) VALUES(1,'2026-11-02 03:00:00','blizzard-api',?)",
                        ('{"legacy_completed": [{"id": 61999}]}',))
            with contextlib.redirect_stderr(io.StringIO()):
                row = m.build_journey_row(con, 1, 'Goldfix', 'Test', 'Test', None, None)
            self.assertEqual((row['legacy_ids_json'], row['legacy_count']), (None, None))
            # A newer pull that stored legacy_completed null (unknown) is unknown too, never the older count;
            # a still newer row from another source without the key does not hide it.
            for at, ex in (('2026-11-03 03:00:00', old), ('2026-11-04 03:00:00', '{"legacy_completed": null}'),
                           ('2026-11-05 03:00:00', '{"last_login_ct": "x"}')):
                con.execute("INSERT INTO snapshots(character_id,taken_at,source,extra_json) VALUES(1,?,'blizzard-api',?)", (at, ex))
            row = m.build_journey_row(con, 1, 'Goldfix', 'Test', 'Test', None, None)
            self.assertEqual((row['legacy_ids_json'], row['legacy_count']), (None, None))
            con.close()

    def test_unknown_id_exits_nonzero_after_saving_everything_else(self):
        m = load(); m.LEGACY_TABLE = m.legacy_points.load()  # committed allowlist, as the in-process export uses
        ach = {'testchar-test': [62006, 64999], 'goldfix-test': self.REAL}  # 64999: on neither table
        cat = self.REAL + [64999]
        prof = {'testchar-test': {'id': 9, 'name': 'Testchar', 'surname': 'Test', 'level': 20},
                'goldfix-test': {'id': 8, 'name': 'Goldfix', 'surname': 'Test', 'level': 20}}

        def g(path, ns, **params):
            if path == '/data/wow/achievement-category/index':
                return 200, {'root_categories': [{'id': 1, 'name': 'Classes'}]}, None
            if path == '/data/wow/achievement-category/1':
                return 200, {'achievements': [{'id': i, 'name': 'Test'} for i in cat]}, None
            parts = path.split('/')
            slug = parts[4] if path.startswith('/profile/wow/character/') and len(parts) > 4 else None
            if slug in prof and len(parts) == 5:
                return 200, prof[slug], None
            if slug in ach and path.endswith('/achievements'):
                return 200, self.docs(ach[slug])['achievements'], None
            return fake_get(path, ns, **params)
        with Tmp() as t:
            con = sqlite3.connect(t.db)
            con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Goldfix','Test','us','Test')")
            con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Testchar','Test','us','Test')")
            # An older valid pull (1 point): the new pull's unknown must not fall back to it.
            con.execute("INSERT INTO snapshots(character_id,taken_at,source,extra_json) SELECT id,'2000-01-01 00:00:00',"
                        "'blizzard-api','{\"legacy_completed\": [{\"id\": 62006}]}' FROM characters WHERE name='Testchar'")
            con.commit(); con.close()
            m.BASE, m.DB = t.d, t.db
            with mock.patch.object(m, '_token'), mock.patch.object(m, 'get', side_effect=g), \
                 mock.patch.object(sys, 'argv', ['b', '--date=2026-01-13', 'testchar-test', 'goldfix-test']), \
                 mock.patch('builtins.print') as pr, mock.patch.dict(os.environ, {'WAYPOINT_GUILD_SLUG': 'example-guild'}):
                with self.assertRaises(SystemExit) as cm:
                    m.main()
            code = str(cm.exception.code)  # the reason and the ids are in the error list and log, not summary.json
            self.assertIn('1 character pull(s) failed', code); self.assertNotIn('see summary.json', code)
            self.assertIn('Legacy unknown: see the FAILED line above', code)
            # One clear error line in all output: the printed line plus the exit message (stderr on a CLI run).
            lines = [' '.join(str(a) for a in c.args) for c in pr.call_args_list] + [code]
            self.assertEqual(sum('FAILED: Legacy unknown' in x for x in lines), 1)
            bad = [x for x in lines if '64999' in x]
            self.assertEqual(len(bad), 1)
            self.assertIn('testchar-test', bad[0]); self.assertNotIn('62006', bad[0])
            with open(os.path.join(t.d, 'raw', 'blizzard-api', '2026-01-13', 'summary.json')) as fh:
                chars = json.load(fh)['characters']
            self.assertIsNone(chars['testchar-test']['legacy_completed'])
            self.assertEqual(sorted(e['id'] for e in chars['goldfix-test']['legacy_completed']), self.REAL[:13])
            con = sqlite3.connect(t.db)
            got = dict(con.execute("SELECT c.name, j.legacy_count FROM journey_summaries j "
                                   "JOIN characters c ON c.id=j.character_id WHERE c.name IN ('Testchar','Goldfix')"))
            extras = [json.loads(x) for (x,) in con.execute("SELECT extra_json FROM snapshots WHERE source='blizzard-api' "
                                                           "AND character_id IN (SELECT id FROM characters WHERE name IN ('Testchar','Goldfix'))")]
            gid = con.execute("SELECT id FROM characters WHERE name='Goldfix'").fetchone()[0]
            con.close()
            self.assertEqual((got, len(extras)), ({'Testchar': None, 'Goldfix': 13}, 3))
            stored = [e for x in extras if 'raw_dir' in x for e in (x['legacy_completed'] or [])]  # this pull's rows
            self.assertEqual(len(stored), 13)
            # Format unchanged: entries stay {id, name, at}; legacy_unknown is never written anywhere.
            for e in stored + chars['goldfix-test']['legacy_completed']:
                self.assertEqual(set(e), {'id', 'name', 'at'})
            with open(os.path.join(t.d, 'companion', 'latest.json')) as fh:
                rec = next(s for s in json.load(fh)['latest_snapshots'] if s['character_id'] == gid)
            self.assertEqual((rec['legacy_ids'], rec['legacy_count']), (self.REAL[:13], 13))
            for dirpath, _, files in os.walk(t.d):
                for f in files:
                    with open(os.path.join(dirpath, f), 'rb') as fh:
                        blob = fh.read()
                    self.assertNotIn(b'legacy_unknown', blob, f)


class LockedDatabase(unittest.TestCase):
    """KG-WP-reportfix: a second pull while another writer holds waypoint.db waits DB_LOCK_TIMEOUT_S,
    then exits with a clear message (no traceback, non-zero), never touching the other writer's data."""

    def hold_lock(self, db):
        other = sqlite3.connect(db, timeout=0, isolation_level=None)
        other.execute('BEGIN IMMEDIATE')
        other.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Held','Bythefirst','us','Testowner')")
        return other

    def test_timeout_constant_is_used(self):
        m = load()
        self.assertEqual(m.DB_LOCK_TIMEOUT_S, 30)
        seen, busy = [], []
        real_connect = sqlite3.connect

        class Recording(sqlite3.Connection):
            def close(self):  # main() closes the connection at the end; read the setting first
                busy.append(self.execute('PRAGMA busy_timeout').fetchone()[0])
                super().close()

        def spy(*a, **kw):
            seen.append((a, kw))
            return real_connect(*a, factory=Recording, **kw)
        with Tmp() as t:
            m.DB_LOCK_TIMEOUT_S = 0.25
            with mock.patch.object(m.sqlite3, 'connect', side_effect=spy):
                run(m, t, ['--date=2026-01-07'])
            self.assertEqual([(a[0], kw.get('timeout')) for a, kw in seen], [(t.db, 0.25)])
            self.assertEqual(busy, [250])

    def test_locked_db_exits_cleanly(self):
        import time
        m = load()
        with Tmp() as t:
            other = self.hold_lock(t.db)
            try:
                m.DB_LOCK_TIMEOUT_S = 0.2
                start = time.monotonic()
                with self.assertRaises(SystemExit) as cm:
                    run(m, t, ['--date=2026-01-08'])
                waited = time.monotonic() - start
            finally:
                other.execute('ROLLBACK'); other.close()
            msg = cm.exception.code
            # The exception's context (sqlite3's "locked" error) holds main()'s frames and its
            # connection; drop it so Tmp's cleanup can close that connection.
            del cm
            self.assertIsInstance(msg, str)  # a message, not exit 0 and not an OperationalError traceback
            self.assertIn('waypoint.db is locked', msg)
            self.assertIn('another blizzard_pull', msg)
            self.assertIn('rerun after it finishes', msg)
            self.assertGreaterEqual(waited, 0.15)  # it did wait for the lock first
            self.assertLess(waited, 5)            # the patched constant, not sqlite's default
            self.assertEqual(count(t.db), 0)
            con = sqlite3.connect(t.db)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM characters").fetchone()[0], 1)
            con.close()

    def test_other_operational_errors_still_raise(self):
        m = load()
        with Tmp() as t:
            with mock.patch.object(m, 'ensure_schema', side_effect=sqlite3.OperationalError('no such table: x')):
                with self.assertRaises(sqlite3.OperationalError):
                    run(m, t, ['--date=2026-01-09'])


def run_guild(m, tmp, env, local=None):
    """--no-db pull of one character; returns (guild GETs, summary['guild'], stdout+stderr+exit text)."""
    m.BASE, m.DB = tmp.d, tmp.db
    if local is not None:
        os.makedirs(os.path.join(tmp.d, 'config'))
        with open(os.path.join(tmp.d, 'config', 'guild.local.json'), 'w') as fh:
            fh.write(local)
    called, out = [], io.StringIO()
    with mock.patch.dict(os.environ, env), mock.patch.object(m, '_token'), \
         mock.patch.object(m, 'get', side_effect=lambda p, ns, **kw: called.append(p) or fake_get(p, ns, **kw)), \
         mock.patch.object(sys, 'argv', ['b', '--no-db', '--date=2026-01-12', 'arbrook-rosandale']), \
         contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        if 'WAYPOINT_GUILD_SLUG' not in env:
            os.environ.pop('WAYPOINT_GUILD_SLUG', None)
        try:
            m.main()
        except SystemExit as e:
            out.write(f'exit: {e.code}')
    summary = os.path.join(tmp.d, 'raw', 'blizzard-api', '2026-01-12', 'summary.json')
    guild = json.load(open(summary))['guild'] if os.path.exists(summary) else 'no summary'
    return [p for p in called if p.startswith('/data/wow/guild/')], guild, out.getvalue()


class GuildSlugConfig(unittest.TestCase):
    """The guild slug comes from WAYPOINT_GUILD_SLUG, then config/guild.local.json; synthetic slugs only."""
    PATHS = ['/data/wow/guild/example-guild', '/data/wow/guild/example-guild/roster']

    def assert_quiet(self, out, *secrets):
        for s in secrets:
            self.assertNotIn(s, out)
        self.assertEqual(test_no_guild_name.hits(out), set())  # no real guild name either

    def test_env_wins_over_local_file(self):
        with Tmp() as t:
            paths, guild, out = run_guild(load(), t, {'WAYPOINT_GUILD_SLUG': ' example-guild '},
                                          local='{"slug": "other-guild"}')
        self.assertEqual(paths, self.PATHS)
        self.assertEqual(guild['member_count'], 1)
        self.assert_quiet(out, 'example-guild', 'other-guild')

    def test_local_file_when_env_is_unset_or_blank(self):
        for env in ({}, {'WAYPOINT_GUILD_SLUG': '  '}):
            with Tmp() as t:
                paths, guild, out = run_guild(load(), t, env, local='{"slug": "example-guild"}')
            self.assertEqual(paths, self.PATHS, env)
            self.assertEqual([m['slug'] for m in guild['members']], ['testg-guildmate'])
            self.assert_quiet(out, 'example-guild')

    def test_missing_config_or_blank_slug_skips_the_guild_calls(self):
        for local in (None, '{"slug": ""}', '{"slug": "   "}', '{"slug": null, "x": "example-guild-s3cret"}', '{}'):
            with Tmp() as t:
                paths, guild, out = run_guild(load(), t, {}, local=local)
            self.assertEqual((paths, guild), ([], {'status': None, 'reason': 'not configured'}), local)
            self.assertNotIn('exit:', out)
            self.assert_quiet(out, 's3cret')

    def test_bad_local_file_or_slug_exits_without_echoing_it(self):
        for env, local in (({}, '{"slug": 7, "x": "example-guild-s3cret"}'), ({}, 'example-guild-s3cret'),
                           ({}, '{"slug": "example/guild-s3cret"}'), ({'WAYPOINT_GUILD_SLUG': 'a?guild-s3cret'}, None)):
            with Tmp() as t:
                paths, guild, out = run_guild(load(), t, env, local=local)
            self.assertEqual((paths, guild), ([], 'no summary'), local)
            self.assertIn('exit: blizzard_pull: guild slug', out)
            self.assert_quiet(out, 's3cret')


if __name__ == '__main__':
    unittest.main()
