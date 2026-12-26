"""LED-41 S2 (KITGUIDE Ring 1 Coach, section 3 hard rule 5): guild roster members strictly above level 25 become
tracked guildmates. A1-A12 of the slice packet. Synthetic names (Goldfix + surnames), guild slug testg, temp folders."""
import contextlib, io, json, os, sqlite3, sys, unittest
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _guildmate_world as gw  # noqa: E402
import test_tracked_characters_hygiene as hyg  # noqa: E402
from waypoint import guildmate_select as gs  # noqa: E402
setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster
G, GM, OWN = 'goldfix-', gw.KNOWN_GM, gw.OWNER_SLUG
OK = {'level_above': 25, 'added': 0, 'reason': 'ok'}


def mem(slug, level, name='Goldfix'):
    return {'character': {'slug': slug, 'level': level, 'id': 1, **({} if name is None else {'name': name})}, 'rank': 3}


def api(roster, bodies, calls):
    def get(path, ns, **params):
        calls.append(path)
        if path.endswith('/roster'):
            return roster
        if path.startswith('/data/wow/guild/'):
            return 200, {'member_count': 1}, None
        slug, _, doc = path[len('/profile/wow/character/'):].partition('/')
        if path.startswith('/profile/wow/character/' + G):
            prof = {'id': 5, 'name': 'Goldfix', 'surname': slug[len(G):].capitalize(), 'level': 30}
            return 200, bodies.get(slug, prof) if doc == '' else {}, None
        return gw.fake_get(path, ns, **params)
    return get


class GuildmateSelection(unittest.TestCase):
    def setUp(self):
        self.w = gw.World(self)
        self.m = self.w.m
        self.cfg = os.path.join(self.w.tmp, 'guildmates.json')
        self.cons = []

    def tearDown(self):
        for con in self.cons:  # every exit path of main() closes the connections it opened
            with self.assertRaises(sqlite3.ProgrammingError, msg='main left a DB connection open'):
                con.execute('SELECT 1')

    def run_main(self, argv=(), members=(), roster=None, bodies=None, env=None, cfg=None, guild='testg'):
        self.calls, real = [], self.m.guarded_fs.sqlite_connect
        if cfg is not None:
            with open(self.cfg, 'w', encoding='utf-8') as fh:
                fh.write(cfg)
        def connect(*a, **k):
            self.cons.append(real(*a, **k))
            return self.cons[-1]
        get = api(roster or (200, {'members': list(members)}, None), bodies or {}, self.calls)
        with mock.patch.object(gs, 'CONFIG', self.cfg), mock.patch.object(self.m, 'get', side_effect=get), \
                mock.patch.object(self.m, '_token', side_effect=lambda: self.calls.append('login')), \
                mock.patch.object(self.m.guarded_fs, 'sqlite_connect', side_effect=connect), \
                mock.patch.object(sys, 'argv', ['blizzard_pull.py', '--date', self.w.day(0)] + list(argv)), \
                mock.patch.dict(os.environ, {'WAYPOINT_GUILD_SLUG': guild, gs.ENV_LEVEL_ABOVE: '', **(env or {})}), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            try:
                return self.m.main()
            except SystemExit as ex:
                return ex.code

    def summary(self):
        with open(self.w.raw(0, 'summary.json'), encoding='utf-8') as fh:
            return json.load(fh)

    def pulled(self):
        return sorted({p.split('/')[4] for p in self.calls if p.startswith('/profile/wow/character/')})

    def chars(self, name):
        return self.w.con.execute('SELECT name, surname, owner, race, faction, nickname FROM characters WHERE name=? ORDER BY id', (name,)).fetchall()

    def test_a1_a2_selector_strictly_above_skips_bad_entries_collapses_and_sorts(self):
        ms = [mem(G + 'charlie', 26), mem(G + 'alpha', 25), mem(G + 'bravo', 60), mem('GOLDFIX-Bravo', 61),
              mem(G + 'delta', None), mem(G + 'echo', True), mem(G + 'foxtrot', '40'), mem(G + 'golf', 50.0),
              mem(G + 'hotel', 50, name=None), mem(G + 'india', 50, name=' '), mem(G + 'juliet', 40),
              mem(None, 50), mem('', 50), mem('../x', 50), mem('_guild', 50), mem('a\\b', 50), mem('kilo', 26, name=5)]
        ms.append({'character': {'level': 50, 'name': 'Goldfix', 'slug': G + 'lima'}})  # no id or rank: still well-formed
        self.assertEqual(gs.select_roster_guildmates(ms, 25, {G + 'juliet'}), [G + 'bravo', G + 'charlie', G + 'lima'])
        self.assertEqual(gs.select_roster_guildmates([mem(G + 'echo', True)], 0, set()), [])  # a bool is never a level

    def test_a9_roster_members_keeps_well_formed_members_and_none_for_an_unusable_roster(self):
        good = mem(G + 'alpha', 30)
        self.assertEqual(gs.roster_members({'members': [good, {'rank': 1}, {'character': None}, 'x', None, [good]]}), [good])
        for bad in (None, [], 'x', 5, {}, {'members': None}, {'members': {'a': good}}, {'members': 'x'}):
            self.assertIsNone(gs.roster_members(bad), bad)

    def test_a3_a4_a11_auto_add_union_exclusions_end_state_and_second_run(self):
        self.w.con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Goldfix','Golf','us','Otherowner')")
        self.w.con.commit()
        ms = [mem(G + 'alpha', 26), mem(G + 'bravo', 25), mem(OWN, 50, 'Arbrook'), mem(G + 'golf', 55),
              mem(GM, 12, 'Testg'), {'character': None}, 'junk', mem(G + 'echo', True), {'rank': 1},
              mem(G + 'foxtrot', '40')]
        self.assertIsNone(self.run_main(members=ms))
        self.assertEqual(self.summary()['guildmate_selection'], {**OK, 'added': 1})
        pulled = self.pulled()  # A4: GM (level 12) still pulled; A3: Golf (an off-roster non-guildmate row) never is
        self.assertEqual([s in pulled for s in (G + 'alpha', GM, G + 'bravo', G + 'golf')], [True, True, False, False])
        self.assertEqual(self.chars('Goldfix'), [('Goldfix', 'Golf', 'Otherowner', None, None, None),
                                                 ('Goldfix', 'Alpha', 'guildmate', None, None, None)])  # A11: D7 nulls
        want = [G + 'golf', OWN, G + 'alpha', G + 'bravo', GM, G + 'echo', G + 'foxtrot']  # well-formed only; True, '40' as 0
        self.assertEqual([r['slug'] for r in self.summary()['guild']['members']], want)
        self.assertEqual(gw.scan_files(self.w.base, self.m.owner_slugs(self.w.con))[0], [])
        self.assertEqual(gw.stray_files(self.w.base, gw.GM_SLUGS + (G + 'alpha',)), [])
        self.assertIsNone(self.run_main(members=ms))  # second run: Alpha is an existing guildmate now
        self.assertEqual(self.summary()['guildmate_selection'], OK)
        self.assertEqual(len(self.chars('Goldfix')), 2)

    def test_a5_a9_roster_unavailable_adds_nothing_and_pulls_existing_guildmates(self):
        members = [mem(G + 'alpha', 40), 'x']
        for roster in ((404, None, None), (200, None, None), (200, members, None), (200, {'members': None}, None),
                       (200, {'members': 'x'}, None), (200, {'total': 1}, None), None):  # None: no guild slug configured
            with self.subTest(roster=roster):
                self.assertIsNone(self.run_main(members=members, roster=roster, guild='testg' if roster else ''))
                self.assertEqual(self.summary()['guildmate_selection'], {**OK, 'reason': 'roster unavailable'})
                self.assertIn(GM, self.pulled())
                self.assertNotIn(G + 'alpha', self.pulled())
        self.assertIsNone(self.run_main(members=[]))  # a usable empty roster is not unavailable
        self.assertEqual(self.summary()['guildmate_selection'], OK)

    def test_a6_explicit_slugs_pull_only_those_and_ignore_the_roster(self):
        self.assertIsNone(self.run_main([G + 'BRAVO'], members=[mem(G + 'alpha', 40)]))
        self.assertEqual(self.pulled(), [G + 'bravo'])  # neither the roster member nor the existing guildmate
        self.assertEqual(self.summary()['guildmate_selection'], {**OK, 'reason': 'explicit slugs'})

    def test_a7_max_new_per_run_exits_before_any_character_pull(self):
        code = self.run_main(members=[mem(G + s, 40) for s in ('alpha', 'bravo', 'charlie')], cfg='{"max_new_per_run": 2}')
        self.assertIn('max_new_per_run', code)
        self.assertEqual(self.pulled(), [])
        self.assertFalse(os.path.exists(self.w.raw(0, 'summary.json')))
        self.assertIsNone(self.run_main(members=[mem(G + s, 40) for s in ('alpha', 'bravo')]))  # exactly the max: allowed
        self.assertEqual(self.summary()['guildmate_selection'], {**OK, 'added': 2})

    def test_a8_config_file_env_and_bad_values(self):
        with mock.patch.dict(os.environ, {gs.ENV_LEVEL_ABOVE: ''}):
            self.assertEqual(gs.load_guildmate_config(), {'roster_level_above': 25, 'max_new_per_run': 40})  # tracked file
        with open(self.cfg, 'w', encoding='utf-8') as fh:
            fh.write('{"roster_level_above": 30, "max_new_per_run": 5}')
        for val, want in (('', 30), (' 26 ', 26), ('1', 1)):
            with mock.patch.dict(os.environ, {gs.ENV_LEVEL_ABOVE: val}):
                self.assertEqual(gs.load_guildmate_config(self.cfg), {'roster_level_above': want, 'max_new_per_run': 5})
        bad = [(c, '') for c in ('{"roster_level_above": true}', '{"max_new_per_run": 0}', '{"roster_level_above": "25"}',
                                 '{"max_new_per_run": 2.5}', '{"roster_level_above": null}', '[]', '{bad',
                                 '{"roster_level_abve": 30}', '[' * 100000)]
        for cfg, env in bad + [('{}', v) for v in ('x', '-3', '+5', '0', '2.5', 'true', '1' * 10, '\u0662\u0666')]:
            with open(self.cfg, 'w', encoding='utf-8') as fh:
                fh.write(cfg)
            with self.subTest(cfg=cfg[:30], env=env), mock.patch.dict(os.environ, {gs.ENV_LEVEL_ABOVE: env}):
                self.assertRaises(ValueError, gs.load_guildmate_config, self.cfg)
        for cfg, env in (('{"roster_level_above": 0}', ''), ('{}', 'x'), ('{}', 'true')):
            code = self.run_main(members=[mem(G + 'alpha', 40)], cfg=cfg, env={gs.ENV_LEVEL_ABOVE: env})
            self.assertIn('blizzard_pull: guildmate config: ', code)
            self.assertEqual(self.calls, [])  # before login and before any API call
        self.cfg = os.path.join(self.w.tmp, '.codex', 'guildmates.json')
        self.assertRaises(gs.guarded_fs.CredentialPathDenied, gs.load_guildmate_config, self.cfg)
        self.assertEqual(self.run_main(members=[mem(G + 'alpha', 40)]), 2)  # a denial is never swallowed
        self.assertEqual(self.calls, [])

    def test_a10_identity_guard_for_auto_added_members(self):
        bodies = {G + 'alpha': {'id': 5, 'name': 'Goldfix', 'level': 30}, G + 'bravo': {'name': 'Arbrook', 'surname': 'Rosandale'},
                  G + 'delta': {'name': 5, 'surname': 'Delta'}, G + 'charlie': {'name': 'Testg', 'surname': 'Guildmate'}}
        for _ in range(2):  # a second run adds no row
            code = self.run_main(members=[mem(G + s, 40) for s in ('alpha', 'bravo', 'charlie', 'delta')], bodies=bodies)
            self.assertIn('3 character pull(s) failed', code)
            chars = self.summary()['characters']
            for s in ('alpha', 'bravo', 'delta'):
                self.assertEqual((sorted(chars[G + s]), chars[G + s]['status']), (['owner', 'status', 'why'], 200))
            self.assertIn('level', chars[G + 'charlie'])  # names another guildmate: not an identity failure (option (d))
            self.assertEqual(self.summary()['guildmate_selection'], {**OK, 'added': 4})
            self.assertEqual(self.chars('Goldfix'), [])
            self.assertEqual({c[2] for c in self.chars('Arbrook')}, {'Testowner'})  # OWNER rows only, no guildmate copy

    def test_a12_no_db_writes_nothing_and_outputs_pass_their_shapes(self):
        n, s = hyg.fixture_characters()[1]  # on OWNER's roster, not yet in the DB (a --no-db run seeds nothing)
        roster_slug = self.m.slug_of(n, s)
        before = list(self.w.con.iterdump())
        self.assertIsNone(self.run_main(['--no-db'], members=[mem(G + 'alpha', 26), mem(roster_slug, 50, n)]))
        self.assertEqual(list(self.w.con.iterdump()), before)
        self.assertIn(G + 'alpha', self.pulled())
        self.assertNotIn(roster_slug, self.pulled())
        self.assertEqual(self.summary()['guildmate_selection'], {**OK, 'added': 1})
        self.assertEqual(gw.scan_files(self.w.base, self.m.owner_slugs(self.w.con))[0], [])
        self.assertEqual(gw.stray_files(self.w.base, gw.GM_SLUGS + (G + 'alpha',)), [])


if __name__ == '__main__':
    unittest.main()
