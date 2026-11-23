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
            summ = json.load(open(os.path.join(t.d, 'raw', 'blizzard-api', '2026-01-02', 'summary.json')))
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


if __name__ == '__main__':
    unittest.main()
