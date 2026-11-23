"""Offline tests for scripts/blizzard_pull.py. No network, no secrets, no live DB.

Run: python3 -m unittest discover -s tests
"""
import importlib.util, json, os, sqlite3, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def load():
    spec = importlib.util.spec_from_file_location('bp', os.path.join(ROOT, 'scripts', 'blizzard_pull.py'))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def fake_get(path, ns, **params):
    if path.endswith('/roster'):
        return 200, {'members': [{'character': {'slug': 'chytis-chungus', 'level': 50, 'id': 1}, 'rank': 0}]}, None
    if path.startswith('/data/wow/guild/'):
        return 200, {'member_count': 1}, None
    if path == '/data/wow/achievement-category/index':
        return 200, {'root_categories': []}, None
    if path == '/profile/wow/character/arcanet-runestorm':
        return 200, {'id': 7, 'name': 'Arcanet', 'surname': 'Runestorm', 'level': 47,
                     'equipped_item_level': 40, 'last_login_timestamp': 1763884800000}, None
    if path.startswith('/profile/wow/character/arcanet-runestorm/'):
        return 404, None, None
    return 404, None, None


class Tmp:
    def __enter__(self):
        self.d = tempfile.mkdtemp()
        self.db = os.path.join(self.d, 'waypoint.db')
        con = sqlite3.connect(self.db)
        con.executescript(open(os.path.join(ROOT, 'db', 'schema.sql')).read())
        con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Arcanet','Runestorm','us','Nathan')")
        con.commit(); con.close()
        return self

    def __exit__(self, *a):
        import shutil; shutil.rmtree(self.d)


def run(m, tmp, argv):
    m.BASE, m.DB = tmp.d, tmp.db
    with mock.patch.object(m, '_token'), mock.patch.object(m, 'get', side_effect=fake_get), \
         mock.patch.object(sys, 'argv', ['blizzard_pull.py'] + argv), mock.patch('builtins.print'):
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
            self.assertEqual(list(summ['characters']), ['arcanet-runestorm'])

    def test_date_with_equals(self):
        m = load()
        with Tmp() as t:
            run(m, t, ['--no-db', '--date=2026-01-03'])
            self.assertTrue(os.path.exists(os.path.join(t.d, 'raw', 'blizzard-api', '2026-01-03', 'summary.json')))

    def test_bad_date_exits(self):
        m = load()
        with Tmp() as t, self.assertRaises(SystemExit):
            run(m, t, ['--no-db', '--date', 'arcanet-runestorm'])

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
            run(m, t, ['--no-db', '--date=2026-01-05', 'arcanet-runestorm'])
            self.assertFalse(os.path.exists(t.db))

    def test_db_write_appends_snapshot(self):
        m = load()
        with Tmp() as t:
            run(m, t, ['--date=2026-01-06'])
            self.assertEqual(count(t.db), 1)

    def test_last_login_is_central_time_regardless_of_tz(self):
        m = load()
        with mock.patch.dict(os.environ, {'TZ': 'UTC'}):
            if hasattr(__import__('time'), 'tzset'): __import__('time').tzset()
            # 2025-11-23 08:00 UTC == 02:00 CST
            self.assertEqual(m.ms_to_ct(1763884800000), '2025-11-23 02:00 CT')
        __import__('time').tzset()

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


if __name__ == '__main__':
    unittest.main()
