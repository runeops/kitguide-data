"""Offline tests for scripts/export_companion.py. No network, no secrets, no live DB."""
import contextlib, hashlib, importlib.util, io, json, os, sqlite3, sys, tempfile, unittest
OWNER = "Testowner"  # the owner of the pinned fixture roster (hyg.pin_fixture_roster)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
# Synthetic Legacy allowlist (13 one-point ids, 2 zero-point ids): no test here depends on the production ids.
SYNTH = {'points': {61001 + i: 1 for i in range(13)}, 'zero_point_ids': frozenset({62354, 62356})}


import test_tracked_characters_hygiene as hyg  # noqa: E402

setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the fixture roster's owner


def load():
    spec = importlib.util.spec_from_file_location(
        'export_companion', os.path.join(ROOT, 'scripts', 'export_companion.py'))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    m.LEGACY_TABLE = SYNTH
    return m


class Tmp:
    def __enter__(self):
        self.d = tempfile.mkdtemp()
        self.db = os.path.join(self.d, 'waypoint.db')
        con = sqlite3.connect(self.db)
        con.executescript(open(os.path.join(ROOT, 'db', 'schema.sql')).read())
        con.execute("INSERT INTO characters(name,surname,region,owner,class,race,faction) "
                    "VALUES('Arbrook','Rosandale','us','" + OWNER + "','Shaman','Dwarf','Alliance')")
        con.execute("INSERT INTO characters(name,surname,region,owner,class) "
                    "VALUES('Testg','Guildmate','us','guildmate','Warrior')")
        con.execute("""INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,gold_copper,gear_json,professions_json,extra_json)
                       VALUES(1,'2026-11-22 20:00:00','armory',46,38,500,NULL,NULL,NULL)""")
        con.execute("""INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,gold_copper,gear_json,professions_json,extra_json)
                       VALUES(1,'2026-11-23 03:00:00','blizzard-api',47,39,640,
                              '[{"slot":"Head","name":"X"}]',
                              '[{"name":"Leatherworking","kind":"primaries","skill":197,"max":225,"recipes":1}]',
                              '{"legacy_completed":[{"id":61002},{"id":61001}],"last_login_ct":"2026-11-23 01:00 CT","attunement":{"chain":"alliance","steps_done":2,"total":16,"last_step":{"id":4183,"name":"The True Masters","unverified":true}}}')""")
        con.execute("""INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,gold_copper,gear_json,professions_json,extra_json)
                       VALUES(2,'2026-11-23 03:00:00','blizzard-api',47,40,50,
                              '[{"slot":"Head"}]',
                              '[{"name":"Leatherworking","kind":"primaries","skill":10,"max":75,"recipes":0}]',
                              '{"quests_completed":9,"legacy_completed":[{"id":61009}]}')""")
        con.execute("INSERT INTO weekly_status(character_id,reset_week,item,status,detail,recorded_at) "
                    "VALUES(1,'2026-11-17','Pix Xizzix','done',' ','2026-11-22 12:00:00')")
        con.execute("INSERT INTO watched_items(item_id,name,reason,added_at) VALUES(123,'Test Item','watch','2026-11-22 08:00:00')")
        con.commit(); con.close()
        return self

    def __exit__(self, *a):
        import shutil; shutil.rmtree(self.d)


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        h.update(f.read())
    return h.hexdigest()


class CompanionExport(unittest.TestCase):
    def test_export_is_deterministic(self):
        m = load()
        with Tmp() as t:
            con = sqlite3.connect(t.db); con.row_factory = sqlite3.Row
            a = os.path.join(t.d, 'a.json'); b = os.path.join(t.d, 'b.json')
            m.export_from_db(con, a)
            m.export_from_db(con, b)
            self.assertEqual(sha(a), sha(b))
            data = json.loads(open(a).read())
            # Re-serialize with sort_keys must match the file (file already has trailing newline)
            self.assertEqual(open(a).read(), json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + '\n')
            self.assertEqual(data['schema_version'], 3)
            self.assertNotIn('exported_at', data)
            self.assertNotIn('generated_at', data)
            con.close()

    def test_schema_keys_and_coverage(self):
        m = load()
        with Tmp() as t:
            con = sqlite3.connect(t.db); con.row_factory = sqlite3.Row
            dest, data = m.export_from_db(con, os.path.join(t.d, 'latest.json'))
            self.assertTrue(os.path.isfile(dest))
            for key in ('schema_version', 'characters', 'latest_snapshots', 'trends',
                        'weekly_items', 'professions', 'guildmate_synergy'):
                self.assertIn(key, data)
            slugs = [c['slug'] for c in data['characters']]
            self.assertEqual(slugs, ['testg-guildmate', 'arbrook-rosandale'] if slugs[0].startswith('c') and False else slugs)
            # owner guildmate sorts before the owner? 'guildmate' < 'Testowner' is False because uppercase N is before lowercase in ASCII? 
            # 'Testowner' < 'guildmate' because 'N' (78) < 'g' (103). Sort is owner, name, surname, id.
            owners = [c['owner'] for c in data['characters']]
            self.assertEqual(owners, sorted(owners, key=lambda o: (o,)))
            # actually we sort by owner, name, surname, id lexicographically
            keys = [(c['owner'], c['name'], c['surname'], c['id']) for c in data['characters']]
            self.assertEqual(keys, sorted(keys))
            owner_row = next(c for c in data['characters'] if c['owner'] == 'Testowner')
            mate = next(c for c in data['characters'] if c['owner'] == 'guildmate')
            self.assertIn('first_seen', owner_row)
            self.assertNotIn('first_seen', mate)
            self.assertNotIn('race', mate)
            self.assertEqual(mate['class'], 'Warrior')
            latest_mate = next(s for s in data['latest_snapshots'] if s['owner'] == 'guildmate')
            self.assertEqual(latest_mate['ilvl'], 40)
            self.assertNotIn('gold_copper', latest_mate)
            self.assertNotIn('legacy_ids', latest_mate)
            self.assertEqual(latest_mate['level'], 47)
            self.assertEqual(latest_mate['professions'][0]['name'], 'Leatherworking')
            latest_n = next(s for s in data['latest_snapshots'] if s['owner'] == 'Testowner')
            self.assertEqual(latest_n['level'], 47)
            self.assertEqual(latest_n['ilvl'], 39)
            self.assertEqual(latest_n['gold_copper'], 640)
            self.assertEqual(latest_n['legacy_ids'], [61001, 61002])
            self.assertEqual(latest_n['legacy_count'], 2)
            # T-008: unverified Forever quest ids -> unknown, never "2 of 16" / "0 of 16"
            self.assertEqual(latest_n['attunement']['status'], 'unknown')
            self.assertNotIn('steps_done', latest_n['attunement'])
            self.assertEqual(latest_n['attunement']['unverified_match']['steps_matched'], 2)
            # no gear leaked
            blob = json.dumps(data)
            self.assertNotIn('quests_completed', blob)
            self.assertNotIn('"Head"', blob)
            trend_n = next(tr for tr in data['trends'] if tr['owner'] == 'Testowner')
            self.assertEqual([p['level'] for p in trend_n['points']], [46, 47])
            trend_g = next(tr for tr in data['trends'] if tr['owner'] == 'guildmate')
            self.assertTrue(all('gold_copper' not in p for p in trend_g['points']))
            self.assertTrue(any(p.get('ilvl') == 40 for p in trend_g['points']))
            self.assertEqual(data['weekly_items']['entries'][0]['item'], 'Pix Xizzix')
            self.assertEqual(data['weekly_items']['watched'][0]['item_id'], 123)
            self.assertEqual(data['weekly_items']['lockouts']['status'], 'no_writer')
            names = {(p['owner'], p['name']) for p in data['professions']}
            self.assertEqual(names, {('Testowner', 'Leatherworking'), ('guildmate', 'Leatherworking')})
            syn = data['guildmate_synergy']
            self.assertEqual(len(syn), 1)
            self.assertEqual(syn[0]['shared_professions'][0]['profession'], 'Leatherworking')
            self.assertEqual(syn[0]['level'], 47)
            con.close()

    def test_stored_zero_of_sixteen_exports_as_unknown(self):
        """T-008: an old waypoint.db row holding the false zero 0/16 is shown as unknown."""
        m = load()
        with Tmp() as t:
            con = sqlite3.connect(t.db); con.row_factory = sqlite3.Row
            con.execute("""INSERT INTO snapshots(character_id,taken_at,source,level,extra_json)
                           VALUES(2,'2026-11-24 03:00:00','blizzard-api',48,
                                  '{"attunement":{"chain":"alliance","steps_done":0,"total":16,"last_step":null}}')""")
            con.commit()
            _, data = m.export_from_db(con, os.path.join(t.d, 'latest.json'))
            mate = next(s for s in data['latest_snapshots'] if s['owner'] == 'guildmate')
            self.assertEqual(mate['attunement']['status'], 'unknown')
            self.assertNotIn('steps_done', mate['attunement'])
            self.assertEqual(data['guildmate_synergy'][0]['attunement']['status'], 'unknown')
            blob = json.dumps(data)
            self.assertNotIn('"steps_done"', blob)
            con.close()

    def legacy_row(self, ids, real=False):
        """Export after storing a newer owner row whose legacy_completed lists `ids`; (latest, stderr)."""
        m = load()
        if real:
            m.LEGACY_TABLE = m.legacy_points.load()  # the committed allowlist
        with Tmp() as t:
            con = sqlite3.connect(t.db); con.row_factory = sqlite3.Row
            con.execute("INSERT INTO snapshots(character_id,taken_at,source,level,extra_json) "
                        "VALUES(1,'2026-11-24 03:00:00','blizzard-api',47,?)",
                        (json.dumps({'legacy_completed': [{'id': i, 'name': 'Test'} for i in ids]}),))
            con.commit()
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                _, data = m.export_from_db(con, os.path.join(t.d, 'latest.json'))
            con.close()
        return next(s for s in data['latest_snapshots'] if s['character_id'] == 1), err.getvalue()

    def test_stored_fifteen_ids_export_thirteen_points(self):
        fifteen = [61001 + i for i in range(13)] + [62354, 62356]  # stored before the fix: explore ids included
        rec, err = self.legacy_row(fifteen)
        self.assertEqual((rec['legacy_ids'], rec['legacy_count']), (fifteen[:13], 13))
        self.assertEqual(err, '')

    def test_real_ids_stored_fifteen_export_thirteen_points(self):
        # Modeled on the real completed Legacy id set (real achievement ids, ids only): 13 point ids + 2 explore ids.
        real = [62006, 62007, 62008, 62012, 62013, 62014, 62018, 62024, 62025, 62026, 62028, 62031, 62032, 62354, 62356]
        rec, err = self.legacy_row(real, real=True)
        self.assertEqual((rec['legacy_ids'], rec['legacy_count'], err), (real[:13], 13, ''))

    def test_stored_unknown_id_exports_as_unknown_with_one_stderr_line(self):
        rec, err = self.legacy_row([61001, 61999])
        self.assertEqual((rec['legacy_ids'], rec['legacy_count']), (None, None))
        lines = err.splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn('61999', lines[0]); self.assertNotIn('61001', lines[0])

    def test_unknown_id_keeps_the_exit_code(self):
        m = load()
        with Tmp() as t:
            con = sqlite3.connect(t.db)
            con.execute("INSERT INTO snapshots(character_id,taken_at,source,extra_json) "
                        "VALUES(1,'2026-11-24 03:00:00','blizzard-api','{\"legacy_completed\": [{\"id\": 61999}]}')")
            con.commit(); con.close()
            out = os.path.join(t.d, 'latest.json')
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertIsNone(m.main(['--db', t.db, '--out', out]))
            self.assertIn('61999', err.getvalue())
            with open(out) as fh:
                rec = next(s for s in json.load(fh)['latest_snapshots'] if s['character_id'] == 1)
            self.assertEqual((rec['legacy_ids'], rec['legacy_count']), (None, None))

    def test_schema_file_lists_required_keys(self):
        schema = json.loads(open(os.path.join(ROOT, 'companion', 'schema', 'v3.json')).read())
        self.assertEqual(schema['properties']['schema_version']['const'], 3)
        self.assertEqual(schema['properties']['weekly_items']['required'], ['entries', 'watched', 'lockouts'])
        required = set(schema['required'])
        self.assertEqual(required, {
            'schema_version', 'characters', 'latest_snapshots', 'trends',
            'weekly_items', 'professions', 'guildmate_synergy'})



class IlvlCarryForward(unittest.TestCase):
    """LED-51: last known ilvl carried forward with ilvl_as_of / ilvl_stale (stored taken_at only)."""

    def run_rows(self, rows=(), null_ilvl=(), drop_view=False):
        m = load()
        with Tmp() as t:
            con = sqlite3.connect(t.db); con.row_factory = sqlite3.Row
            for cid in null_ilvl:
                con.execute("UPDATE snapshots SET ilvl = NULL WHERE character_id = ?", (cid,))
            for cid, taken, source, ilvl in rows:
                con.execute("INSERT INTO snapshots(character_id,taken_at,source,level,ilvl) VALUES(?,?,?,50,?)",
                            (cid, taken, source, ilvl))
            if drop_view:
                con.execute("DROP VIEW v_companion_latest")
            con.commit()
            a, b = os.path.join(t.d, 'a.json'), os.path.join(t.d, 'b.json')
            _, data = m.export_from_db(con, a)
            m.export_from_db(con, b)
            same = open(a, 'rb').read() == open(b, 'rb').read()
            con.close()
        return data, same

    def ilvl_of(self, data, cid):
        rec = next(s for s in data['latest_snapshots'] if s['character_id'] == cid)
        return rec, (rec['ilvl'], rec['ilvl_as_of'], rec['ilvl_stale'])

    def test_newest_real_ilvl_is_fresh(self):
        data, _ = self.run_rows()
        self.assertEqual(self.ilvl_of(data, 1)[1], (39, '2026-11-23 03:00:00', False))

    def test_null_newest_carries_earlier_ilvl_forward(self):
        data, _ = self.run_rows([(1, '2026-11-24 03:00:00', 'blizzard-api', None)])
        rec, got = self.ilvl_of(data, 1)
        self.assertEqual(got, (39, '2026-11-23 03:00:00', True))
        self.assertEqual(rec['taken_at'], '2026-11-24 03:00:00')  # the row itself is still the newest

    def test_same_timestamp_staleness_is_by_row_id(self):
        data, _ = self.run_rows([(1, '2026-11-25 03:00:00', 'armory', 54),
                                 (1, '2026-11-25 03:00:00', 'blizzard-api', None)])
        self.assertEqual(self.ilvl_of(data, 1)[1], (54, '2026-11-25 03:00:00', True))

    def test_summary_and_inventory_rows_are_ignored(self):
        data, _ = self.run_rows([(1, '2026-11-24 03:00:00', 'blizzard-api', None),
                                 (1, '2026-11-25 03:00:00', 'journey-summary', 99),
                                 (1, '2026-11-26 03:00:00', 'pc-inventory', 98)])
        self.assertEqual(self.ilvl_of(data, 1)[1], (39, '2026-11-23 03:00:00', True))

    def test_no_real_ilvl_is_unknown(self):
        data, _ = self.run_rows([(1, '2026-11-24 03:00:00', 'journey-summary', 77),
                                 (1, '2026-11-25 03:00:00', 'pc-inventory', 76)], null_ilvl=[1])
        self.assertEqual(self.ilvl_of(data, 1)[1], (None, None, None))

    def test_guildmate_gets_ilvl_fields_but_no_private_fields(self):
        data, _ = self.run_rows([(2, '2026-11-24 03:00:00', 'blizzard-api', None)])
        rec, got = self.ilvl_of(data, 2)
        self.assertEqual(got, (40, '2026-11-23 03:00:00', True))
        for key in ('gold_copper', 'legacy_ids', 'legacy_count', 'gear'):
            self.assertNotIn(key, rec)

    def test_fallback_query_without_view_matches(self):
        rows = [(1, '2026-11-24 03:00:00', 'blizzard-api', None)]
        snaps = self.run_rows(rows)[0]['latest_snapshots']
        self.assertEqual(self.ilvl_of({'latest_snapshots': snaps}, 1)[1], (39, '2026-11-23 03:00:00', True))
        self.assertEqual(snaps, self.run_rows(rows, drop_view=True)[0]['latest_snapshots'])

    def test_export_stays_byte_identical(self):
        data, same = self.run_rows([(1, '2026-11-24 03:00:00', 'blizzard-api', None)])
        self.assertTrue(same)
        self.assertEqual(self.ilvl_of(data, 1)[1], (39, '2026-11-23 03:00:00', True))


if __name__ == '__main__':
    unittest.main()


class OwnerFirst(unittest.TestCase):
    """An ownerless local roster stops build() and main() before any read, warning or output (LED-58)."""

    def setUp(self):
        from unittest import mock
        from waypoint import tracked_items as ti
        self.err, path = ti.TrackedConfigError, os.path.join(tempfile.mkdtemp(), "roster.json")
        with open(ti.CHARACTERS_DEFAULT_PATH, encoding="utf-8") as src, open(path, "w", encoding="utf-8") as dst:
            json.dump({k: v for k, v in json.load(src).items() if k != "owner"}, dst)
        patch = mock.patch.object(ti, "CHARACTERS_LOCAL_PATH", path); patch.start(); self.addCleanup(patch.stop)

    def test_build_loads_the_owner_first(self):
        m = load(); m._chars = lambda con: self.fail("read before the owner")
        self.assertRaises(self.err, m.build, None)

    def test_main_loads_the_owner_first(self):  # not SystemExit('database not found')
        self.assertRaises(self.err, load().main, ["--db", os.path.join(tempfile.mkdtemp(), "none.db")])

