"""Offline tests for waypoint/legacy_points.py and config/legacy_points.json. Synthetic ids only."""
import json, os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from waypoint import legacy_points as lp  # noqa: E402

EXPLORE = {62053, 62353, 62354, 62355, 62356, 63684}
SYNTH = {'points': {61001: 1, 61002: 1, 61003: 1}, 'zero_point_ids': frozenset({62354, 62356})}


def good():
    return {'format': 'kitguide-legacy-points', 'version': 1, 'source': 'synthetic',
            'points': {'61001': 1, '61002': 1}, 'zero_point_ids': [62354]}


class Score(unittest.TestCase):
    def test_points_ids_counted_and_explore_ids_excluded(self):
        self.assertEqual(lp.score([61001, 61002, 62354, 62356], SYNTH), ([61001, 61002], 2))

    def test_unknown_id_raises_naming_only_the_ids(self):
        with self.assertRaises(lp.LegacyPointsError) as cm:
            lp.score([61001, 61999, 62354], SYNTH)
        self.assertEqual(str(cm.exception), f'{lp.UNKNOWN_TEXT}: 61999')
        self.assertEqual(cm.exception.ids, [61999])
        with self.assertRaises(lp.LegacyPointsError) as cm:
            lp.score([61999, 61500, 61999], SYNTH)
        self.assertEqual(str(cm.exception), f'{lp.UNKNOWN_TEXT}: 61500, 61999')

    def test_points_are_summed_not_counted(self):
        table = {'points': {61001: 2, 61002: 1}, 'zero_point_ids': frozenset()}
        self.assertEqual(lp.score([61001, 61002], table), ([61001, 61002], 3))

    def test_empty_and_duplicates(self):
        self.assertEqual(lp.score([], SYNTH), ([], 0))
        self.assertEqual(lp.score([61002, 61001, 61002], SYNTH), ([61001, 61002], 2))
        self.assertEqual(lp.score([62354], SYNTH), ([], 0))

    def test_thirteen_of_fifteen(self):
        table = {'points': {61001 + i: 1 for i in range(13)}, 'zero_point_ids': frozenset({62354, 62356})}
        ids, pts = lp.score([61001 + i for i in range(13)] + [62354, 62356], table)
        self.assertEqual((len(ids), pts), (13, 13))

    def test_score_entries_reads_stored_rows(self):
        done = [{'id': 61002}, {'id': '61001'}, {'id': 62354}, {'id': None}, 'junk', {'name': 'Test'}]
        self.assertEqual(lp.score_entries(done, SYNTH), ([61001, 61002], 2))
        with self.assertRaises(lp.LegacyPointsError) as cm:
            lp.score_entries([{'id': 'Goldfix'}], SYNTH)
        self.assertEqual(str(cm.exception), lp.BAD_ID_TEXT)
        self.assertNotIn('Goldfix', str(cm.exception))
        with self.assertRaises(lp.LegacyPointsError):
            lp.score_entries([{'id': 61999}], SYNTH)


class CommittedFile(unittest.TestCase):
    def test_committed_allowlist_invariants(self):
        table = lp.load()
        with open(os.path.join(ROOT, 'config', 'legacy_points.json'), encoding='utf-8') as fh:
            raw = json.load(fh)
        self.assertEqual((raw['format'], raw['version']), ('kitguide-legacy-points', 1))
        self.assertEqual(set(raw), {'format', 'version', 'source', 'points', 'zero_point_ids'})
        self.assertEqual(len(table['points']), 129)
        self.assertEqual(set(table['points'].values()), {1})
        self.assertEqual(set(table['zero_point_ids']), EXPLORE)
        self.assertEqual(len(raw['zero_point_ids']), 6)
        self.assertFalse(set(table['points']) & set(table['zero_point_ids']))
        self.assertTrue(all(i >= 61000 for i in list(table['points']) + list(table['zero_point_ids'])))
        self.assertEqual(lp.load(os.path.join(ROOT, 'config', 'legacy_points.json')), table)
        self.assertIn('Blizzard static achievement data', raw['source'])  # traceable: source and date recorded
        self.assertIn('2026-12-10', raw['source'])

    def test_all_six_explore_ids_score_zero(self):
        table = lp.load()
        some = sorted(table['points'])[:3]
        self.assertEqual(lp.score(sorted(EXPLORE), table), ([], 0))
        self.assertEqual(lp.score(some + sorted(EXPLORE), table), (some, 3))


class Malformed(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.path = os.path.join(self.d, 'Goldfix-legacy.json')

    def tearDown(self):
        shutil.rmtree(self.d)

    def write(self, text):
        with open(self.path, 'w', encoding='utf-8') as fh:
            fh.write(text)

    def assert_refused(self, text, why):
        self.write(text)
        with self.assertRaises(lp.LegacyPointsError, msg=why) as cm:
            lp.load(self.path)
        msg = str(cm.exception)
        self.assertIn(msg, lp.FIXED_TEXTS, why)
        self.assertNotIn(self.d, msg); self.assertNotIn('Goldfix', msg)

    def test_good_synthetic_file_loads(self):
        self.write(json.dumps(good()))
        self.assertEqual(lp.load(self.path), {'points': {61001: 1, 61002: 1}, 'zero_point_ids': frozenset({62354})})

    def test_malformed_files_raise_fixed_text(self):
        def mut(**kw):
            d = good(); d.update(kw); return json.dumps(d)
        extra = good(); extra['names'] = ['Test']
        missing = good(); del missing['source']
        cases = {
            'bad format': mut(format='other'),
            'bad version': mut(version=2),
            'bool version': mut(version=True),
            'string zero id': mut(zero_point_ids=['62354']),
            'non-digit points key': mut(points={'abc': 1}),
            'padded points key': mut(points={'061001': 1}),
            'points 0': mut(points={'61001': 0}),
            'points bool': mut(points={'61001': True}),
            'points string': mut(points={'61001': '1'}),
            'id below 61000': mut(points={'1234': 1}),
            'zero id below 61000': mut(zero_point_ids=[1234]),
            'id on both lists': mut(zero_point_ids=[61001]),
            'duplicate zero id': mut(zero_point_ids=[62354, 62354]),
            'duplicate points key': mut(points={}).replace('"points": {}', '"points": {"61001": 1, "61001": 2}'),
            'extra key': json.dumps(extra),
            'missing key': json.dumps(missing),
            'source not text': mut(source=7),
            'points not a dict': mut(points=[61001]),
            'zero not a list': mut(zero_point_ids={'62354': 0}),
            'top level list': '[]',
            'bad json': '{"format": ',
        }
        for why, text in cases.items():
            self.assert_refused(text, why)

    def test_missing_file(self):
        with self.assertRaises(lp.LegacyPointsError) as cm:
            lp.load(os.path.join(self.d, 'absent.json'))
        self.assertEqual(str(cm.exception), lp.UNREADABLE_TEXT)


if __name__ == '__main__':
    unittest.main()
