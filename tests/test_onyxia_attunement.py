"""Offline tests for scripts/onyxia_attunement.py. No network, no live DB."""
import importlib.util, os, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def load():
    spec = importlib.util.spec_from_file_location(
        'onyxia_attunement', os.path.join(ROOT, 'scripts', 'onyxia_attunement.py'))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


class OnyxiaAttunement(unittest.TestCase):
    def test_alliance_progress(self):
        m = load()
        out = m.progress({4182, 4183, 4184, 7}, 'Alliance')
        self.assertEqual(out['chain'], 'alliance')
        self.assertEqual(out['steps_done'], 3)
        self.assertEqual(out['total'], 16)
        self.assertEqual(out['last_step']['id'], 4184)
        self.assertEqual(out['last_step']['name'], 'The True Masters')
        self.assertTrue(out['last_step']['unverified'])

    def test_horde_includes_blood_and_thunder(self):
        m = load()
        out = m.progress({98325, 4903}, 'Horde')
        self.assertEqual(out['chain'], 'horde')
        self.assertEqual(out['steps_done'], 2)
        self.assertEqual(out['total'], 15)
        self.assertEqual(out['last_step']['name'], "Warlord's Command")

    def test_unknown_when_quests_missing(self):
        m = load()
        self.assertIsNone(m.progress(None, 'Alliance'))
        self.assertIsNone(m.attunement_from_docs({'profile': {}}, 'Alliance'))
        self.assertIsNone(m.attunement_from_docs({'quests/completed': None}, 'Alliance'))

    def test_slim_keeps_only_attunement_ids(self):
        m = load()
        slim = m.slim_completed_quests({'quests': [{'id': 4182}, {'id': 99}, {'id': 6502}, {'id': 4182}]})
        self.assertEqual([q['id'] for q in slim['quests']], [4182, 6502])

    def test_every_id_is_marked_unverified(self):
        m = load()
        self.assertEqual(set(m.UNVERIFIED_IDS), set(m.ALL_ATTUNE_IDS))
        self.assertIn(98325, m.ALL_ATTUNE_IDS)
        self.assertIn(4182, m.ALL_ATTUNE_IDS)


if __name__ == '__main__':
    unittest.main()
