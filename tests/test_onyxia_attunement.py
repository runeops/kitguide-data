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

    # ---- T-008: display form, never a false "0 of 16"
    def test_display_is_unknown_while_ids_are_unverified(self):
        m = load()
        for raw in (m.progress(set(), 'Alliance'), m.progress({4182, 4183}, 'Alliance'),
                    m.progress({98325}, 'Horde'), m.progress(set(), None)):
            out = m.display(raw)
            self.assertEqual(out['status'], 'unknown')
            self.assertIn('not verified', out['reason'])
            self.assertNotIn('steps_done', out)
            self.assertNotIn('total', out)
        out = m.display(m.progress({4182, 4183}, 'Alliance'))
        self.assertEqual(out['chain'], 'alliance')
        self.assertEqual(out['unverified_match'], {'steps_matched': 2, 'chain_length': 16,
                                                   'last_step': {'id': 4183, 'name': 'The True Masters',
                                                                 'unverified': True}})

    def test_display_keeps_not_fetched_as_none_and_is_idempotent(self):
        m = load()
        self.assertIsNone(m.display(None))
        once = m.display(m.progress(set(), 'Alliance'))
        self.assertEqual(m.display(once), once)

    def test_display_of_a_fully_verified_chain_counts_steps(self):
        m = load()
        saved = m.CHAINS['alliance']
        try:
            m.CHAINS['alliance'] = [dict(s, verified=True) for s in saved]
            self.assertEqual(m.display(m.progress(set(), 'Alliance'))['status'], 'not_started')
            mid = m.display(m.progress({4182, 4183}, 'Alliance'))
            self.assertEqual((mid['status'], mid['steps_done'], mid['total']), ('in_progress', 2, 16))
            done = m.display(m.progress({s['id'] for s in saved}, 'Alliance'))
            self.assertEqual(done['status'], 'complete')
        finally:
            m.CHAINS['alliance'] = saved

    def test_raw_progress_is_unchanged_for_stored_evidence(self):
        m = load()
        self.assertEqual(m.progress(set(), 'Alliance'),
                         {'chain': 'alliance', 'steps_done': 0, 'total': 16, 'last_step': None})


    def test_display_does_not_trust_a_status_on_an_unverified_chain(self):
        """Sentinel Low 12."""
        m = load()
        out = m.display({'status': 'not_started', 'chain': 'alliance', 'steps_done': 0, 'total': 16})
        self.assertEqual(out['status'], 'unknown')
        self.assertNotIn('steps_done', out)

    def test_label_never_prints_a_count_while_unverified(self):
        """Sentinel M5: blizzard_pull prints this label."""
        m = load()
        self.assertEqual(m.label(None), 'attune ?')
        self.assertEqual(m.label(m.progress(set(), 'Alliance')), 'attune unknown')
        self.assertEqual(m.label(m.progress({4182, 4183}, 'Alliance')), 'attune unknown')

if __name__ == '__main__':
    unittest.main()
