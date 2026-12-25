"""KGD-stale-gold-summary-v1: journey summary fields come from real snapshots, never from the
summary's own earlier journey-summary row. Offline: temp SQLite db from db/schema.sql, placeholder names."""
import gc, importlib.util, os, shutil, sqlite3, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location('bp_stale', os.path.join(ROOT, 'scripts', 'blizzard_pull.py'))
bp = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(bp)
PROF_PC, PROF_SUM = '[{"name": "Alchemy", "skill": 150}]', '[{"name": "Alchemy", "skill": 75}]'


class StaleGoldSummary(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.con = sqlite3.connect(os.path.join(self.d, 'test.db'))
        with open(os.path.join(ROOT, 'db', 'schema.sql')) as f:
            self.con.executescript(f.read())

    def tearDown(self):
        self.con.close(); gc.collect(); shutil.rmtree(self.d)

    def char(self, name, owner=None):
        cols, vals = (['name', 'surname'], [name, 'Placeholder']) if owner is None else \
            (['name', 'surname', 'owner'], [name, 'Placeholder', owner])
        cid = self.con.execute(f"INSERT INTO characters({','.join(cols)}) VALUES({','.join('?' * len(vals))})", vals).lastrowid
        owner, = self.con.execute("SELECT owner FROM characters WHERE id=?", (cid,)).fetchone()
        return lambda: bp.build_journey_row(self.con, cid, name, 'Placeholder', owner, 'Mage', None), cid

    def snap(self, cid, at, source, level=None, ilvl=None, gold=None, prof=None):
        self.con.execute("INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,gold_copper,professions_json,is_summary) "
                         "VALUES(?,?,?,?,?,?,?,?)", (cid, at, source, level, ilvl, gold, prof, int(source == bp.JOURNEY_SOURCE)))

    def test_gold_pc_beats_newer_summary(self):
        build, cid = self.char('Goldfix')
        self.snap(cid, '2026-12-08 20:00:00', 'pc-snapshot', gold=123456)
        self.snap(cid, '2026-12-10 06:00:00', bp.JOURNEY_SOURCE, gold=999)
        self.assertEqual(build()['gold_copper'], 123456)

    def test_level_ilvl_professions_ignore_summary(self):
        build, cid = self.char('Goldfix')
        self.snap(cid, '2026-12-08 20:00:00', 'pc-snapshot', level=40, ilvl=40.0, prof=PROF_PC)
        self.snap(cid, '2026-12-10 06:00:00', bp.JOURNEY_SOURCE, level=30, ilvl=30.0, prof=PROF_SUM)
        rec = build()
        self.assertEqual((rec['level'], rec['ilvl'], rec['professions_json']), (40, 40.0, PROF_PC))

    def test_newer_real_wins_over_older_real(self):
        build, cid = self.char('Goldfix')
        self.snap(cid, '2026-12-01 20:00:00', 'pc-snapshot', level=39, gold=100)
        self.snap(cid, '2026-12-08 20:00:00', 'pc-snapshot', level=40, gold=200)
        self.snap(cid, '2026-12-09 20:00:00', 'blizzard-api', level=41)  # null gold: falls back to the PC row
        self.snap(cid, '2026-12-10 06:00:00', bp.JOURNEY_SOURCE, level=30, gold=999)
        rec = build()
        self.assertEqual((rec['level'], rec['gold_copper']), (41, 200))

    def test_only_summary_value_is_none(self):
        build, cid = self.char('Testchar')
        self.snap(cid, '2026-12-08 20:00:00', 'blizzard-api', level=20)
        self.snap(cid, '2026-12-10 06:00:00', bp.JOURNEY_SOURCE, level=20, ilvl=25.0, gold=999, prof=PROF_SUM)
        rec = build()
        self.assertEqual((rec['level'], rec['ilvl'], rec['gold_copper'], rec['professions_json']), (20, None, None, None))

    def test_guildmate_gold_none_fields_real(self):
        build, cid = self.char('Testchar', owner='guildmate')
        self.snap(cid, '2026-12-08 20:00:00', 'blizzard-api', level=55, ilvl=55.0, gold=5000, prof=PROF_PC)
        self.snap(cid, '2026-12-10 06:00:00', bp.JOURNEY_SOURCE, level=50, ilvl=50.0, prof=PROF_SUM)
        rec = build()
        self.assertEqual((rec['level'], rec['ilvl'], rec['gold_copper'], rec['professions_json']), (55, 55.0, None, '[{"name":"Alchemy","skill":150}]'))


if __name__ == '__main__':
    unittest.main()
