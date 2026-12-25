"""LED-41 S1d (KITGUIDE section 3 hard rule 5): blizzard_pull hardens old stored guildmate snapshot rows and the journey
output: stored extra and professions projected, private columns nulled, level and ilvl typed, the guildmate journey row,
journey extra and journey file checked, and the cleanup order. A1-A11 of the slice packet. Synthetic names and temp
folders only; no network, no secrets."""
import contextlib, json, os, sqlite3, sys, unittest
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _guildmate_world as gw  # noqa: E402
import test_tracked_characters_hygiene as hyg  # noqa: E402
from waypoint import guildmate_fields as gf  # noqa: E402
setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # main loads the fixture roster's owner
PRIVATE = ('gear', 'achievements', 'gold_copper', 'statistics', 'talents', 'stat_bonus')
DEEP = '{"a":' * 5000 + '1' + '}' * 5000
ATT = {'chain': 'horde', 'steps_done': 2, 'total': 15, 'last_step': {'id': 4903, 'name': 'Q', 'unverified': True}}
JUNK_EXTRA = {'id': 9, 'class': 'Warrior', 'last_login_ct': '2025-11-23 02:00 CT', 'gear': [{'slot': 'Head'}], 'ilvl': None,
              'attunement': {**ATT, 'gold': 5, 'last_step': {**ATT['last_step'], 'talents': [1]}},
              'statuses': {'profile': 200, 'equipment': 200}, 'legacy_completed': [{'id': 61001}], 'name': 'Testg'}
JUNK_PROFS = [{'name': 'Mining', 'kind': 'primaries', 'skill': 10, 'max': 75, 'recipes': 1, 'junk': {'a': 1}}, None, 'x']
PROFS = [{'name': 'Mining', 'kind': 'primaries', 'skill': 10, 'max': 75, 'recipes': 1}]
OWN_PROFS = '[{"name": "Alchemy", "skill": 150}]'
OWN_EXTRA = {'id': 7, 'class': 'Mage', 'legacy_completed': [{'id': 61001}], 'gear': [{'slot': 'Head'}], 'attunement': ATT}
ORDER = ['strip_guildmate_raw', 'strip_guildmate_snapshots', 'upsert_journey_summaries', 'write_journey_files',
         'condense_old', 'strip_guildmate_snapshots', 'upsert_journey_summaries', 'write_journey_files',
         'prune_raw', 'prune_gear_reports']


def read(path):
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def ids(w):
    return [w.con.execute('SELECT id FROM characters WHERE owner=?', (o,)).fetchone()[0] for o in ('Testowner', 'guildmate')]


def put(w, cid, back, source, level=None, ilvl=None, gold=None, gear=None, talents=None, profs=None, extra=None):
    text = [v if v is None or isinstance(v, str) else json.dumps(v) for v in (profs, extra)]
    w.con.execute('INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,gold_copper,gear_json,talents_json,'
                  'professions_json,extra_json) VALUES(?,?,?,?,?,?,?,?,?,?)',
                  (cid, w.day(back) + ' 12:00:00', source, level, ilvl, gold, gear, talents, *text))


def seed(w, dirty=True):
    """OWNER rows (the same in both worlds), then dirty or clean stored guildmate rows; one row is older than 30 days."""
    own, gm = ids(w)
    w.con.execute("UPDATE characters SET class='Warrior' WHERE id=?", (gm,))
    w.con.execute('UPDATE characters SET first_seen=?', (w.day(60) + ' 08:00:00',))  # not the clock: two worlds compare equal
    put(w, own, 0, 'blizzard-api', 47, 40.0, 123, '[{"slot": "Head"}]', '[1]', OWN_PROFS, OWN_EXTRA)
    put(w, own, 40, 'blizzard-api', 40, 35.0, 100, '[1]', '[1]', OWN_PROFS, OWN_EXTRA)
    if dirty:
        put(w, gm, 0, 'blizzard-api', 50, 40.5, 5000, '[{"slot": "Head"}]', '[1]', JUNK_PROFS, JUNK_EXTRA)
        put(w, gm, 1, 'pc-snapshot', 49, None, 100, '[1]', None, '"Alchemy"', '[1, 2]')
        put(w, gm, 40, 'blizzard-api', 30, 25.0, 9, '[1]', '[1]', JUNK_PROFS, JUNK_EXTRA)
    else:
        put(w, gm, 0, 'blizzard-api', 50, 40.5, profs=PROFS, extra={'id': 9, 'class': 'Warrior'})
    w.con.commit()
    return own, gm


def journey_dir(w):
    return os.path.join(w.base, 'journey', 'summary')


def state(w, cid=None):
    """Snapshot rows (a journey-summary row is delete+insert, so its id is left out), journey_summaries, journey files."""
    where = '' if cid is None else f'WHERE character_id={int(cid)}'
    rows = w.con.execute('SELECT CASE WHEN source=? THEN NULL ELSE id END, character_id, taken_at, source, level, ilvl, '
                         'gold_copper, gear_json, talents_json, professions_json, is_summary, extra_json '
                         f'FROM snapshots {where} ORDER BY character_id, source, taken_at', (w.m.JOURNEY_SOURCE,)).fetchall()
    journey = w.con.execute(f'SELECT * FROM journey_summaries {where} ORDER BY character_id').fetchall()
    files = {}
    for fn in sorted(os.listdir(journey_dir(w))):
        with open(os.path.join(journey_dir(w), fn), 'rb') as fh:
            files[fn] = fh.read()
    return rows, journey, files


class StoredRows(unittest.TestCase):
    def setUp(self):
        self.w = gw.World(self)
        self.m = self.w.m

    def run_main(self):
        """main() with the fake API; -> exit code. self.cons: every DB connection main() opened."""
        self.cons = []
        real = self.m.guarded_fs.sqlite_connect
        def connect(*a, **k):
            self.cons.append(real(*a, **k))
            return self.cons[-1]
        with mock.patch.object(self.m.guarded_fs, 'sqlite_connect', side_effect=connect):
            return self.w.run_main(['--date', self.w.day(0)])

    def assertClosed(self):
        self.assertTrue(self.cons)
        for con in self.cons:
            with self.assertRaises(sqlite3.ProgrammingError):
                con.execute('SELECT 1')

    def assertScanPasses(self):
        """End-state scan (G8): guildmate snapshot rows of every source, journey rows, journey files and index entries."""
        con = self.w.con
        rows = con.execute('SELECT s.source, s.gold_copper, s.gear_json, s.talents_json, s.professions_json, s.extra_json, '
                           "s.is_summary FROM snapshots s JOIN characters c ON c.id=s.character_id WHERE c.owner='guildmate'"
                           ).fetchall()
        self.assertTrue(rows)
        for source, gold, gear, talents, profs, extra, summary in rows:
            self.assertEqual((gold, gear, talents), (None, None, None), source)
            data = None if extra is None else json.loads(extra)
            gf.check(data, 'journey extra' if source == self.m.JOURNEY_SOURCE else 'stored extra')
            if source != self.m.JOURNEY_SOURCE and summary:  # every condensed row, whatever its stored extra was
                self.assertEqual(gf.check(data, 'condensed extra'), data)
                self.assertEqual(sorted(data), sorted(gf.SHAPES['condensed extra']))
            if isinstance(data, dict) and 'condensed_from' in data:
                self.assertEqual(gf.check(data, 'condensed extra'), data)
            gf.check(None if profs is None else json.loads(profs), 'PROFS')
        cur = con.execute("SELECT * FROM journey_summaries WHERE owner='guildmate'")
        names = [d[0] for d in cur.description]
        journey = [dict(zip(names, r)) for r in cur.fetchall()]
        self.assertTrue(journey)
        for rec in journey:
            gf.check(rec, 'journey row')
        entries = [e for e in read(os.path.join(journey_dir(self.w), 'index.json'))['characters'] if e['owner'] == 'guildmate']
        self.assertEqual(len(entries), len(journey))
        for e in entries:
            self.assertEqual(gf.check(e, 'journey file'), read(os.path.join(journey_dir(self.w), e['slug'] + '.json')))

    def test_a1_a2_a3_a4_journey_checks_refuse_private_data_and_close_connections(self):
        for key in PRIVATE:  # the closed shapes refuse every private key, top level and nested
            for kind, nested in (('journey row', {'attunement_json': json.dumps({key: 1})}),
                                 ('journey extra', {'attunement': {key: 1}}), ('journey file', {'professions': [{key: 1}]})):
                for obj in ({key: 1}, nested):
                    with self.assertRaises(gf.GuildmateFieldError):
                        gf.check(obj, kind)
        for col, value in (('gold_copper', 5000), ('legacy_count', 3), ('legacy_ids_json', '[61001]'), ('last_level_up_at', 'x')):
            with self.assertRaises(gf.GuildmateFieldError):
                gf.check({'owner': 'guildmate', col: value}, 'journey row')
        real = gf.check
        cases = [('journey row', {'gear': 1}), ('journey row', {'attunement_json': '{"achievements": 1}'}),
                 ('journey row', {'gold_copper': 5000}), ('journey row', {'legacy_count': 3}),
                 ('journey row', {'legacy_ids_json': '[61001]'}), ('journey extra', {'statistics': 1}),
                 ('journey extra', {'attunement': {'talents': 1}}), ('journey file', {'stat_bonus': 1}),
                 ('journey file', {'professions': [{'name': 'Mining', 'gear': [1]}]})]
        for kind, add in cases:
            def spy(obj, k, kind=kind, add=add):
                return real({**obj, **add} if k == kind else obj, k)
            with self.subTest(kind=kind, add=add), mock.patch.object(self.m.gf, 'check', side_effect=spy):
                with self.assertRaises(gf.GuildmateFieldError):
                    self.run_main()
                self.assertClosed()
                self.assertEqual(self.w.con.execute('SELECT COUNT(*) FROM journey_summaries').fetchone()[0], 0)
                self.assertFalse(os.path.exists(os.path.join(journey_dir(self.w), 'index.json')))
                self.assertFalse(os.path.exists(os.path.join(journey_dir(self.w), gw.KNOWN_GM + '.json')))

    def test_a5_dirty_stored_rows_are_projected_and_condensed_row_keeps_three_keys(self):
        own, gm = seed(self.w)
        self.m.cleanup(self.w.con)
        rows = self.w.con.execute('SELECT source, level, gold_copper, gear_json, talents_json, professions_json, is_summary, '
                                  'extra_json FROM snapshots WHERE character_id=? AND source != ? ORDER BY taken_at DESC',
                                  (gm, self.m.JOURNEY_SOURCE)).fetchall()
        self.assertEqual([r[2:5] for r in rows], [(None, None, None)] * 3)
        today, second, old = rows
        want = {k: v for k, v in gf.project(JUNK_EXTRA, 'stored extra').items() if v is not None}
        self.assertEqual(want, {'id': 9, 'class': 'Warrior', 'last_login_ct': '2025-11-23 02:00 CT', 'attunement': ATT,
                                'statuses': {'profile': 200}})
        self.assertEqual((json.loads(today[7]), json.loads(today[5])), (want, PROFS))
        self.assertEqual(json.loads(today[5]), gf.project(JUNK_PROFS, 'PROFS'))
        self.assertEqual((second[0], second[5], json.loads(second[7])), ('pc-snapshot', None, {'class': 'Warrior'}))
        condensed = json.loads(old[7])
        self.assertEqual((old[5], old[6], condensed), (None, 1, {'condensed_from': 'blizzard-api', 'level': 30, 'ilvl': 25.0}))
        self.assertEqual(gf.check(condensed, 'condensed extra'), condensed)
        self.assertEqual(json.loads(self.w.con.execute('SELECT professions_json FROM journey_summaries WHERE character_id=?',
                                                       (gm,)).fetchone()[0]), PROFS)

    def test_a5_condensed_row_stored_before_the_gate_keeps_exactly_three_keys(self):
        own, gm = seed(self.w)
        olds = [{'condensed_from': 'blizzard-api', 'level': 'fifty', 'ilvl': 'high'},
                {'condensed_from': 'blizzard-api', 'level': 30.0, 'ilvl': None},
                {'condensed_from': 'blizzard-api', 'ilvl': 25.5, 'class': 'Warrior', 'gear': [1]},
                'not json', '[1, 2]', DEEP, None, {'class': 'Warrior', 'condensed_from': 5}]  # unreadable extra, still condensed
        for extra in olds:
            put(self.w, gm, 50, 'blizzard-api', 'fifty', 'high', extra=extra)
        self.w.con.execute('UPDATE snapshots SET is_summary=1 WHERE taken_at LIKE ?', (self.w.day(50) + '%',))
        self.w.con.commit()
        sql = "SELECT extra_json FROM snapshots WHERE character_id=? AND taken_at LIKE ? ORDER BY id"
        for _ in range(2):
            self.m.cleanup(self.w.con)
            got = [json.loads(r[0]) for r in self.w.con.execute(sql, (gm, self.w.day(50) + '%'))]
            self.assertEqual(got, [{'condensed_from': 'blizzard-api', 'level': None, 'ilvl': None}] * 2
                             + [{'condensed_from': 'blizzard-api', 'level': None, 'ilvl': 25.5}]
                             + [{'condensed_from': 'blizzard-api', 'level': None, 'ilvl': None}] * 5)
            for data in got:
                self.assertEqual(gf.check(data, 'condensed extra'), data)
            self.assertScanPasses()

    def test_a6_end_state_scan_passes_and_a_second_cleanup_changes_nothing(self):
        seed(self.w)
        gw.seed_dirty(self.w, 1)  # dirty old raw files in the same world: strip_guildmate_raw runs in the same cleanup
        self.m.cleanup(self.w.con)
        self.assertScanPasses()
        self.assertEqual(gw.scan_files(self.w.base, self.m.owner_slugs(self.w.con))[0], [])
        before = state(self.w)
        self.m.cleanup(self.w.con)
        self.assertEqual(state(self.w), before)
        self.assertScanPasses()

    def test_a7_owner_outputs_equal_with_dirty_or_clean_guildmate_rows(self):
        out = []
        for dirty in (False, True):
            w = gw.World(self)
            own, gm = seed(w, dirty)
            w.m.cleanup(w.con)
            rows, journey, files = state(w, own)
            index = [e for e in json.loads(files['index.json'])['characters'] if e['owner'] != 'guildmate']
            out.append((rows, journey, files[gw.OWNER_SLUG + '.json'], index))
        self.assertEqual(out[1], out[0])
        rows, journey, owner_file, index = out[0]
        self.assertEqual(len(rows), 3)  # two real rows and the journey-summary row
        self.assertEqual((rows[1][6], rows[1][9], json.loads(rows[1][11])), (123, OWN_PROFS, OWN_EXTRA))
        self.assertEqual((journey[0][7], journey[0][8], journey[0][10]), (123, OWN_PROFS, 1))  # OWNER keeps gold and Legacy
        self.assertEqual(len(index), 1)

    def test_a8_write_site_census_and_update_snapshots_count(self):
        with open(gw.SCRIPT, encoding='utf-8') as fh:
            src = fh.read()
        self.assertEqual(gw.census(src), gw.CENSUS)
        self.assertEqual(src.count('UPDATE snapshots'), 4)

    def test_a9_untyped_level_and_ilvl_become_null_before_the_journey_build_owner_untouched(self):
        own, gm = ids(self.w)
        bad = [('fifty', 'high'), (50.5, float('nan')), (sqlite3.Binary(b'5'), float('inf')), ('', float('-inf')),
               (None, sqlite3.Binary(b'x'))]
        for cid in (own, gm):
            for level, ilvl in bad:
                put(self.w, cid, 0, 'blizzard-api', level, ilvl)
            put(self.w, cid, 3, 'blizzard-api', 50, 40.5)
            put(self.w, cid, 4, 'pc-snapshot', 49, 41)
        typed = 'SELECT typeof(level), level, typeof(ilvl), ilvl FROM snapshots WHERE character_id=? ORDER BY id'
        owner_before = self.w.con.execute(typed, (own,)).fetchall()
        self.assertIn(('text', 'fifty', 'text', 'high'), owner_before)
        self.m.strip_guildmate_snapshots(self.w.con)
        self.assertEqual(self.w.con.execute(typed, (own,)).fetchall(), owner_before)
        self.assertEqual(self.w.con.execute(typed, (gm,)).fetchall(),
                         [('null', None, 'null', None)] * len(bad) + [('integer', 50, 'real', 40.5), ('integer', 49, 'real', 41.0)])
        rec = self.m.build_journey_row(self.w.con, gm, 'Testg', 'Guildmate', 'guildmate', None, None)
        self.assertEqual((rec['level'], rec['ilvl']), (50, 40.5))

    def test_a10_hostile_stored_rows_complete_cleanup_and_the_run(self):
        own, gm = seed(self.w)
        for level, profs, extra in (('fifty', None, DEEP), (None, '"Alchemy"', 'not json'), (None, '{"name": 1}', '[1]'),
                                    (None, 'x' * 3, '"text"')):
            put(self.w, gm, 0, 'pc-snapshot', level, 'high', profs=profs, extra=extra)
        self.w.con.commit()
        self.assertIsNone(self.run_main())
        self.assertClosed()
        self.assertScanPasses()
        self.assertEqual(self.w.con.execute("SELECT COUNT(*) FROM snapshots WHERE character_id=? AND source='pc-snapshot' "
                                            'AND level IS NULL AND ilvl IS NULL AND professions_json IS NULL '
                                            'AND extra_json=\'{"class": "Warrior"}\'', (gm,)).fetchone()[0], 4)

    def test_a11_cleanup_strips_before_the_journey_build_and_again_after_condense(self):
        seed(self.w)
        calls = []
        dirty_sql = ("SELECT COUNT(*) FROM snapshots s JOIN characters c ON c.id=s.character_id WHERE c.owner='guildmate' "
                     "AND s.source != ? AND (s.gold_copper IS NOT NULL OR s.gear_json IS NOT NULL OR s.extra_json LIKE '%gear%')")
        def spy(name, real):
            def run(*a, **k):
                calls.append((name, self.w.con.execute(dirty_sql, (self.m.JOURNEY_SOURCE,)).fetchone()[0]))
                return real(*a, **k)
            return run
        with contextlib.ExitStack() as stack:
            for name in sorted(set(ORDER)):
                stack.enter_context(mock.patch.object(self.m, name, new=spy(name, getattr(self.m, name))))
            self.m.cleanup(self.w.con)
        self.assertEqual([n for n, _ in calls], ORDER)
        self.assertEqual(calls[1][1], 3)  # all three stored guildmate rows were dirty before the first strip
        self.assertEqual([d for n, d in calls if n == 'upsert_journey_summaries'], [0, 0])  # both builds read stripped rows


if __name__ == '__main__':
    unittest.main()
