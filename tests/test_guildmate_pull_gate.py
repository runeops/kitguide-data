"""LED-41 S1c (KITGUIDE section 3 hard rule 5): blizzard_pull gates the pull-time guildmate sinks (raw profile,
professions and attunement, report entry and failure, snapshot extra, characters race/faction), isolates each guildmate,
fails the run at the end on an unusable guildmate response, keeps the faction in memory for the attunement chain only,
and guards identity. A1-A16 of the slice packet. Synthetic names and temp folders only; no network, no secrets."""
import contextlib, copy, io, json, os, sqlite3, sys, unittest
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _guildmate_world as gw  # noqa: E402
import test_tracked_characters_hygiene as hyg  # noqa: E402
from waypoint import guildmate_fields as gf  # noqa: E402
sys.path.insert(0, os.path.join(gw.ROOT, 'scripts'))
import onyxia_attunement as oa  # noqa: E402
setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster
GM, OWN = gw.KNOWN_GM, gw.OWNER_SLUG
LOGIN = 1763884800000
CLEAN_PROFILE = {'id': 21, 'name': 'Testg', 'surname': 'Guildmate', 'level': 40, 'last_login_timestamp': LOGIN,
                 'equipped_item_level': 33.5, 'average_item_level': 34, 'character_class': {'name': 'Mage', 'id': 8},
                 'faction': {'name': 'Horde', 'type': 'HORDE'}, 'race': {'name': 'Orc'}, '_links': {'self': {'href': 'x'}}}
CLEAN_PROFS = {'primaries': [{'profession': {'name': 'Tailoring', 'id': 197}, 'skill_points': 60, 'max_skill_points': 75,
                              'known_recipes': [{'name': 'Bolt', 'id': 1}]}], 'secondaries': []}
CLEAN_QUESTS = {'quests': [{'id': 4903, 'name': "Warlord's Command"}, {'id': 12}]}
CLEAN = {'': (200, CLEAN_PROFILE), 'professions': (200, CLEAN_PROFS), 'quests/completed': (200, CLEAN_QUESTS)}
PROFS_OUT = [{'name': 'Tailoring', 'kind': 'primaries', 'skill': 60, 'max': 75, 'recipes': 1}]
ATT_OUT = {'chain': 'horde', 'steps_done': 1, 'total': 15,
           'last_step': {'id': 4903, 'name': "Warlord's Command", 'unverified': True}}
STATUSES = {'profile': 200, 'professions': 200, 'quests/completed': 200}
ENTRY = {'id': 21, 'name': 'Testg', 'surname': 'Guildmate', 'level': 40, 'class': 'Mage', 'ilvl': 33.5,
         'last_login_ct': '2025-11-23 02:00 CT', 'professions': PROFS_OUT, 'attunement': ATT_OUT, 'owner': 'guildmate',
         'statuses': STATUSES}
PRIVATE = ('gear', 'achievements', 'gold_copper', 'statistics', 'talents', 'stat_bonus')


def with_(base, **docs):
    out = dict(base)
    out.update({k.replace('_', '/') if k == 'quests_completed' else k: v for k, v in docs.items()})
    return out


def api(bodies):
    """Fake API: {slug: {'' or subdoc: (status, body)}} for those slugs, gw.fake_get for everything else."""
    def get(path, ns, **params):
        slug, _, doc = path[len('/profile/wow/character/'):].partition('/')
        if path.startswith('/profile/wow/character/') and slug in bodies:
            st, body = bodies[slug].get(doc, (404, None))
            return st, copy.deepcopy(body), None
        return gw.fake_get(path, ns, **params)
    return get


def read(path):
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


class PullGate(unittest.TestCase):
    def setUp(self):
        self.w = gw.World(self)
        self.m = self.w.m

    def run_main(self, argv, bodies=None, get=None):
        """main() with the fake API; -> exit code. self.cons: every DB connection main() opened."""
        self.cons = []
        real = self.m.guarded_fs.sqlite_connect
        def connect(*a, **k):
            self.cons.append(real(*a, **k))
            return self.cons[-1]
        with mock.patch.object(self.m, '_token'), mock.patch.object(self.m, 'get', side_effect=get or api(bodies or {})), \
                mock.patch.object(self.m.guarded_fs, 'sqlite_connect', side_effect=connect), \
                mock.patch.object(sys, 'argv', ['blizzard_pull.py', '--date', self.w.day(0)] + argv), \
                mock.patch.dict(os.environ, {'WAYPOINT_GUILD_SLUG': ''}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                return self.m.main()
            except SystemExit as e:
                return e.code

    def assertClosed(self):
        self.assertTrue(self.cons)
        for con in self.cons:
            with self.assertRaises(sqlite3.ProgrammingError):
                con.execute('SELECT 1')

    def summary(self):
        return read(self.w.raw(0, 'summary.json'))['characters']

    def rows(self, name, surname='Guildmate'):
        return self.w.con.execute(
            "SELECT s.level, s.ilvl, s.gold_copper, s.gear_json, s.talents_json, s.professions_json, s.extra_json "
            "FROM snapshots s JOIN characters c ON c.id=s.character_id "
            "WHERE c.name=? AND c.surname=? AND s.source='blizzard-api' ORDER BY s.id", (name, surname)).fetchall()

    def characters(self):
        return self.w.con.execute('SELECT name, surname, owner, class, race, faction FROM characters ORDER BY id').fetchall()

    def owner_outputs(self):
        folder = self.w.raw(0, OWN)
        files = {fn: read(os.path.join(folder, fn)) for fn in sorted(os.listdir(folder))}
        return files, self.rows('Arbrook', 'Rosandale'), self.summary()[OWN]

    def assertNoStray(self, slugs=gw.GM_SLUGS):
        self.assertEqual(gw.stray_files(self.w.base, slugs), [])

    def add_guildmate(self, name):
        self.w.con.execute("INSERT INTO characters(name,surname,region,owner) VALUES(?,'Guildmate','us','guildmate')", (name,))
        self.w.con.commit()

    def test_a16_clean_fixture_pinned_and_raw_files_projected(self):
        self.assertIsNone(self.run_main([], {GM: CLEAN}))
        self.assertEqual(self.summary()[GM], ENTRY)
        row = self.rows('Testg')
        self.assertEqual(len(row), 1)
        self.assertEqual(row[0][:5], (40, 33.5, None, None, None))
        self.assertEqual(json.loads(row[0][5]), PROFS_OUT)
        self.assertEqual(json.loads(row[0][6]), {'id': 21, 'class': 'Mage', 'last_login_ct': '2025-11-23 02:00 CT',
                                                 'attunement': ATT_OUT, 'statuses': STATUSES})
        folder = self.w.raw(0, GM)
        self.assertEqual(read(os.path.join(folder, 'profile.json')), gf.project(CLEAN_PROFILE, 'raw profile'))
        self.assertEqual(read(os.path.join(folder, 'professions.json')), gf.project(CLEAN_PROFS, 'raw professions'))
        self.assertEqual(read(os.path.join(folder, 'attunement.json')), {'quests': [{'id': 4903, 'name': "Warlord's Command"}]})
        self.assertNoStray()

    def test_a1_a2_a3_private_keys_in_code_built_data_raise_and_close_connections(self):
        for key in PRIVATE:  # the closed shapes refuse every private key, top level and nested
            for kind, obj in (('report entry', ENTRY), ('snapshot extra', {'statuses': STATUSES}),
                              ('report failure', {'status': 500, 'owner': 'guildmate', 'why': 'error'})):
                with self.assertRaises(gf.GuildmateFieldError):
                    gf.check({**obj, key: 1}, kind)
                with self.assertRaises(gf.GuildmateFieldError):
                    gf.check({**obj, 'statuses': {key: 1}} if 'why' not in obj else {**obj, 'why': {key: 1}}, kind)
        real = gf.check
        cases = [('report entry', CLEAN, False), ('snapshot extra', CLEAN, False), ('report failure', {'': (500, None)}, False),
                 ('report entry', CLEAN, True), ('snapshot extra', CLEAN, True), ('report failure', {'': (500, None)}, True)]
        for i, (kind, bodies, nested) in enumerate(cases):
            key = PRIVATE[i]
            def spy(obj, k, kind=kind, nested=nested, key=key):
                if k == kind:
                    obj = copy.deepcopy(obj)
                    if not nested:
                        obj[key] = [{'slot': 'Head'}]
                    elif 'why' in obj:
                        obj['why'] = {key: 1}
                    else:
                        obj['statuses'][key] = 1
                return real(obj, k)
            with self.subTest(kind=kind, nested=nested), mock.patch.object(self.m.gf, 'check', side_effect=spy):
                with self.assertRaises(gf.GuildmateFieldError):
                    self.run_main([], {GM: bodies})
                self.assertClosed()
                self.assertEqual(self.rows('Testg'), [])
                self.assertFalse(os.path.exists(self.w.raw(0, 'summary.json')))

    def test_a4_unusable_profile_is_a_failed_pull_and_exits_non_zero_at_the_end(self):
        for st, body in ((404, None), (500, None), (200, None), (200, [CLEAN_PROFILE]), (200, 'Testg')):
            with self.subTest(st=st, body=type(body).__name__):
                self.w = gw.World(self)
                self.m = self.w.m
                code = self.run_main([], {GM: {'': (st, body)}})
                entry = self.summary()[GM]
                self.assertEqual(sorted(entry), ['owner', 'status', 'why'])
                self.assertEqual((entry['status'], entry['owner']), (st, 'guildmate'))
                self.assertFalse(os.path.lexists(self.w.raw(0, GM)))
                self.assertEqual(self.rows('Testg'), [])
                self.assertEqual(len(self.rows('Arbrook', 'Rosandale')), 1)  # OWNER pulled and committed
                if st == 404:
                    self.assertIsNone(code)
                else:
                    self.assertIn('1 character pull(s) failed', code)
                self.assertClosed()
                self.assertNoStray()

    def test_a6_write_site_census_unchanged(self):
        with open(gw.SCRIPT, encoding='utf-8') as fh:
            self.assertEqual(gw.census(fh.read()), gw.CENSUS)

    def test_a7_a9_owner_outputs_equal_with_dirty_guildmates_and_bad_quest_id_is_dropped(self):
        self.assertIsNone(self.run_main([], {GM: CLEAN}))
        clean = self.owner_outputs()
        for name in ('Testb', 'Testd', 'Teste'):
            self.add_guildmate(name)
        bad_quests = {'quests': [{'id': {'x': 1}}, {'id': 4182, 'name': 'Dragonkin Menace'}, {'id': [4183]}]}
        dirty = {GM: with_(CLEAN, quests_completed=(200, bad_quests)), 'testb-guildmate': {'': (500, None)},
                 'testd-guildmate': {'': (200, [1])}, 'teste-guildmate': {'': (200, {'surname': 'Guildmate'})}}
        self.w = gw.World(self)
        self.m = self.w.m
        for name in ('Testb', 'Testd', 'Teste'):
            self.add_guildmate(name)
        self.assertIn('3 character pull(s) failed', self.run_main([], dirty))
        self.assertEqual(self.owner_outputs()[:2], clean[:2])
        self.assertEqual({k: v for k, v in self.owner_outputs()[2].items() if k != 'raw_dir'},
                         {k: v for k, v in clean[2].items() if k != 'raw_dir'})
        self.assertEqual(read(self.w.raw(0, GM, 'attunement.json')), {'quests': [{'id': 4182, 'name': 'Dragonkin Menace'}]})
        self.assertEqual(len(self.rows('Testg')), 1)  # A9: the pull completed for that guildmate
        self.assertEqual(self.summary()[GM]['attunement']['steps_done'], 0)  # horde chain from the in-memory faction
        self.assertNoStray(gw.GM_SLUGS + ('testb-guildmate', 'testd-guildmate', 'teste-guildmate'))

    def test_a8_guildmate_characters_rows_keep_race_and_faction_null(self):
        newcomer = with_(CLEAN, **{'': (200, {**CLEAN_PROFILE, 'name': 'Testn'})})
        self.assertIsNone(self.run_main([GM, 'testn-guildmate'], {GM: CLEAN, 'testn-guildmate': newcomer}))
        chars = self.characters()
        self.assertIn(('Testg', 'Guildmate', 'guildmate', 'Mage', None, None), chars)  # class-updated row
        self.assertIn(('Testn', 'Guildmate', 'guildmate', 'Mage', None, None), chars)  # inserted row
        self.assertEqual(len(self.rows('Testn')), 1)

    def test_a10_wrong_typed_leaves_become_unknown_and_a_second_run_completes(self):
        prof = {'id': 10 ** 70, 'name': 'Testg', 'surname': 'Guildmate', 'level': '40', 'equipped_item_level': 'high',
                'last_login_timestamp': 2 ** 62, 'character_class': {'name': 'Mage', 'id': '8'}}
        profs = {'primaries': [{'profession': {'name': 'Tailoring', 'id': '197'}, 'skill_points': '60',
                                'max_skill_points': 75, 'known_recipes': 'many'}], 'secondaries': 'x'}
        bodies = {GM: with_(CLEAN, **{'': (200, prof), 'professions': (200, profs)})}
        self.assertIsNone(self.run_main([], bodies))
        folder = self.w.raw(0, GM)
        self.assertEqual(read(os.path.join(folder, 'profile.json')),
                         {'name': 'Testg', 'surname': 'Guildmate', 'last_login_timestamp': 2 ** 62, 'character_class': {'name': 'Mage'}})
        self.assertEqual(read(os.path.join(folder, 'professions.json')),
                         {'primaries': [{'profession': {'name': 'Tailoring'}, 'max_skill_points': 75}]})
        entry = self.summary()[GM]
        want = [{'name': 'Tailoring', 'kind': 'primaries', 'skill': None, 'max': 75, 'recipes': 0}]
        self.assertEqual([entry[k] for k in ('id', 'level', 'ilvl', 'last_login_ct', 'professions')], [None, None, None, None, want])
        row = self.rows('Testg')[0]
        self.assertEqual((row[0], row[1], json.loads(row[5])), (None, None, want))
        self.assertNotIn('id', json.loads(row[6]))
        self.assertIsNone(self.run_main([], bodies))
        self.assertEqual(len(self.rows('Testg')), 2)
        for bad in ('x', float('nan'), float('inf'), 10 ** 30, -10 ** 20, 2 ** 62, [1]):
            self.assertIsNone(self.m.ms_to_ct(bad), bad)
        self.assertEqual(self.m.ms_to_ct(LOGIN), '2025-11-23 02:00 CT')
        self.assertNoStray()

    def test_a11_non_object_subdocuments_are_unknown_and_not_saved(self):
        for bad in ([CLEAN_PROFS], 'x', 5):
            with self.subTest(bad=bad):
                self.w = gw.World(self)
                self.m = self.w.m
                bodies = {GM: with_(CLEAN, professions=(200, bad), quests_completed=(200, bad))}
                self.assertIsNone(self.run_main([], bodies))
                self.assertEqual(sorted(os.listdir(self.w.raw(0, GM))), ['profile.json'])
                entry = self.summary()[GM]
                self.assertEqual((entry['professions'], entry['attunement'], entry['statuses']), (None, None, STATUSES))
                row = self.rows('Testg')[0]
                self.assertIsNone(row[5])
                self.assertNotIn('attunement', json.loads(row[6]))

    def test_a12_one_bad_guildmate_is_isolated(self):
        real = self.m.summarize
        for exc in (TypeError, ValueError, LookupError, AttributeError, ArithmeticError, RecursionError):
            with self.subTest(exc=exc.__name__):
                self.w = gw.World(self)
                self.m = self.w.m
                def summarize(docs, legacy, table=None, exc=exc):
                    if (docs.get('profile') or {}).get('name') == 'Testb':
                        raise exc('bad body')
                    return real(docs, legacy, table)
                bodies = {'testb-guildmate': with_(CLEAN, **{'': (200, {**CLEAN_PROFILE, 'name': 'Testb'})}), GM: CLEAN}
                with mock.patch.object(self.m, 'summarize', side_effect=summarize):
                    code = self.run_main(['testb-guildmate', GM, OWN], bodies)
                self.assertIn('1 character pull(s) failed', code)
                chars = self.summary()
                self.assertEqual(sorted(chars['testb-guildmate']), ['owner', 'status', 'why'])
                self.assertEqual(chars[GM], ENTRY)
                self.assertEqual(chars[OWN]['owner'], 'Testowner')
                self.assertEqual((self.rows('Testb'), len(self.rows('Testg')), len(self.rows('Arbrook', 'Rosandale'))), ([], 1, 1))
                self.assertNotIn('Testb', [c[0] for c in self.characters()])
                self.assertClosed()
                self.assertNoStray(gw.GM_SLUGS + ('testb-guildmate',))

    def test_a13_denial_assertion_and_field_errors_propagate_and_close_connections(self):
        real = self.m.pull_char
        def denied(slug, outdir, subdocs=None, slim_attunement_quests=False):
            if slim_attunement_quests:
                raise self.m.guarded_fs.CredentialPathDenied('raw output', self.m.GENERIC_RULE)
            return real(slug, outdir, subdocs=subdocs, slim_attunement_quests=slim_attunement_quests)
        for argv in ([], ['--no-db']):
            with self.subTest(argv=argv), mock.patch.object(self.m, 'pull_char', side_effect=denied):
                self.assertEqual(self.run_main(argv, {GM: CLEAN}), 2)
                self.assertClosed()
        self.assertEqual(self.rows('Testg'), [])
        for exc in (AssertionError, gf.GuildmateFieldError):
            with self.subTest(exc=exc.__name__), mock.patch.object(self.m, 'guildmate_public', side_effect=exc('x')):
                with self.assertRaises(exc):
                    self.run_main([], {GM: CLEAN})
                self.assertClosed()
        self.assertEqual(self.rows('Testg'), [])
        self.assertFalse(os.path.exists(self.w.raw(0, 'summary.json')))

    def test_a14_identity_guard(self):
        bad = [{k: v for k, v in CLEAN_PROFILE.items() if k != 'name'}, {k: v for k, v in CLEAN_PROFILE.items() if k != 'surname'},
               {**CLEAN_PROFILE, 'name': 5}, {**CLEAN_PROFILE, 'name': ''}, {**CLEAN_PROFILE, 'surname': None},
               {**CLEAN_PROFILE, 'name': '\ud800'}, {**CLEAN_PROFILE, 'name': 'Arbrook', 'surname': 'Rosandale'},
               {**CLEAN_PROFILE, 'name': 'ARBROOK', 'surname': 'rosandale'}]
        self.assertIsNone(self.run_main(['testz-guildmate']))  # a 404 run seeds the roster rows first
        before = self.characters()
        for i, prof in enumerate(bad):
            for slug in (GM, 'testx-guildmate'):
                with self.subTest(case=i, slug=slug):
                    code = self.run_main([slug], {slug: with_(CLEAN, **{'': (200, prof)})})
                    self.assertEqual(code, 'no character could be pulled')  # a status-200 failure is not a pull
                    self.assertEqual(sorted(self.summary()[slug]), ['owner', 'status', 'why'])
                    self.assertEqual(self.summary()[slug]['status'], 200)
                    self.assertEqual(self.characters(), before)  # no insert, no class update
                    self.assertEqual((self.rows('Testg'), self.rows('Arbrook', 'Rosandale')), ([], []))
        self.assertIsNone(self.run_main(['ARBROOK-ROSANDALE']))
        self.assertEqual(list(self.summary()), [OWN])
        self.assertEqual(self.summary()[OWN]['owner'], 'Testowner')
        self.assertIn('quests_completed', self.summary()[OWN])  # OWNER's summary, not the guildmate entry
        self.assertIsNone(self.run_main([gw.UNKNOWN_GMS[0]]))  # names another guildmate: not an identity failure
        self.assertIn('level', self.summary()[gw.UNKNOWN_GMS[0]])
        self.assertEqual(len(self.rows('Testg')), 1)
        self.assertNoStray(gw.GM_SLUGS + ('testx-guildmate',))

    def test_a15_faction_picks_the_chain_and_is_written_nowhere(self):
        for faction, chain in (('Horde', 'horde'), ('Alliance', 'alliance')):
            with self.subTest(faction=faction):
                self.w = gw.World(self)
                self.m = self.w.m
                prof = {**CLEAN_PROFILE, 'faction': {'name': faction, 'type': faction.upper()}}
                bodies = {GM: with_(CLEAN, **{'': (200, prof), 'quests_completed': (200, {'quests': [{'id': 12}]})})}
                self.assertIsNone(self.run_main(['--no-db'], bodies))  # pull time, before any cleanup projection
                self.assertNotIn('faction', read(self.w.raw(0, GM, 'profile.json')))
                self.assertIsNone(self.run_main([], bodies))
                want = oa.progress(set(), faction)
                self.assertEqual(want, {'chain': chain, 'steps_done': 0, 'total': len(oa.CHAINS[chain]), 'last_step': None})
                self.assertEqual(self.summary()[GM]['attunement'], want)
                self.assertEqual(json.loads(self.rows('Testg')[0][6])['attunement'], want)
                self.assertEqual(self.characters()[1][4:], (None, None))
                self.assertNotIn('faction', read(self.w.raw(0, GM, 'profile.json')))
                if faction == 'Horde':  # the fixture roster seeds OWNER rows as Alliance: scan every byte for Horde only
                    for dirpath, _, files in os.walk(self.w.base):
                        for fn in files:
                            with open(os.path.join(dirpath, fn), 'rb') as fh:
                                self.assertNotIn(b'Horde', fh.read(), fn)
                    self.assertNotIn('Horde', '\n'.join(self.w.con.iterdump()))


if __name__ == '__main__':
    unittest.main()
