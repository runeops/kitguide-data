"""Typed closed guildmate shapes and total attunement quest readers (LED-41 S1a). Offline, synthetic data only."""
import importlib.util
import inspect
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from waypoint import guildmate_fields as gf  # noqa: E402

_spec = importlib.util.spec_from_file_location('oa_shapes', os.path.join(ROOT, 'scripts', 'onyxia_attunement.py'))
oa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oa)

JUNK_KEYS = ('gear', 'achievements', 'gold_copper', 'statistics', 'talents', 'stat_bonus')  # mutation inputs only
REF = {'name': 'Mining', 'id': 3}
ATT = {'chain': 'alliance', 'steps_done': 2, 'total': 16, 'last_step': {'id': 4183, 'name': 'Step', 'unverified': True}}
PROF = {'name': 'Mining', 'kind': 'primaries', 'skill': 10, 'max': 75, 'recipes': 1}
ST = {'profile': 200, 'professions': 200, 'quests/completed': 404}
TIER = {'tier': REF, 'skill_points': 10, 'max_skill_points': 75, 'known_recipes': [REF]}
RAWP = {'profession': REF, 'skill_points': 10, 'max_skill_points': 75, 'known_recipes': [REF], 'tiers': [TIER]}
SNAP = {'id': 9, 'class': 'Warrior', 'last_login_ct': '2026-12-10 01:00 CT', 'attunement': ATT, 'statuses': ST}
COND = {'condensed_from': 'blizzard-api', 'level': 47, 'ilvl': 40.5}
WHO = {'name': 'Examplename', 'surname': 'Sample', 'class': 'Warrior', 'level': 47}


def canon(value):
    return json.dumps(value, separators=(',', ':'), sort_keys=True)


CLEAN = {
    'REF': REF, 'ATT': ATT, 'PROFS': [PROF], 'STATUSES': ST,
    'raw profile': {'id': 9, 'name': 'Examplename', 'surname': 'Sample', 'level': 47, 'last_login_timestamp': 1763884800000,
                    'equipped_item_level': 40, 'average_item_level': 41.5, 'character_class': {'name': 'Warrior', 'id': 1}},
    'raw professions': {'primaries': [RAWP], 'secondaries': [RAWP]},
    'raw attunement': {'quests': [{'name': 'Dragonkin Menace', 'id': 4182}]},
    'report entry': {'id': 9, **WHO, 'ilvl': 40, 'last_login_ct': 'b', 'owner': 'guildmate', 'professions': [PROF],
                     'attunement': ATT, 'statuses': ST},
    'report failure': {'status': 404, 'owner': 'guildmate', 'why': 'error'},
    'snapshot extra': SNAP, 'condensed extra': COND, 'stored extra': {**SNAP, **COND},
    'journey extra': {'class': 'Warrior', 'first_seen': 'a', 'last_login_ct': 'b', 'last_snapshot_at': 'c', 'attunement': ATT},
    'journey row': {'character_id': 2, 'owner': 'guildmate', **WHO, 'ilvl': 40.5, 'gold_copper': None,
                    'professions_json': canon([PROF]), 'legacy_ids_json': None, 'legacy_count': None, 'first_seen': 'a',
                    'last_login_ct': 'b', 'last_level_up_at': None, 'last_snapshot_at': 'c',
                    'attunement_json': canon(ATT)},
    'journey file': {'character_id': 2, 'owner': 'guildmate', **WHO, 'slug': 'examplename-sample', 'ilvl': 40,
                     'last_login_ct': 'b', 'professions': [PROF], 'attunement': ATT},
}
KINDS = tuple(CLEAN)  # the 15 kinds of the spec's closed_shapes
DEEP_LIST = []
DEEP_DICT = {}
for _ in range(100000):
    DEEP_LIST = [DEEP_LIST, None]
    DEEP_DICT = {'id': DEEP_DICT, 'name': DEEP_LIST}
HOSTILE = ('text', 7, 2 ** 70, float('nan'), float('inf'), True, None, '\ud800', [None, 'x', [1]], {'k': [1]},
           DEEP_LIST, DEEP_DICT)


def variants(v, edit):
    """Copies of v with one slot (v itself, or any value under it at any depth) replaced by each value edit gives."""
    yield from edit(v)
    items = v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, list) else ()
    for key, sub in items:
        for m in variants(sub, edit):
            copy = dict(v) if isinstance(v, dict) else list(v)
            copy[key] = m
            yield copy


def nest(path, value):
    for key in reversed(path):
        value = {key: value}
    return value


def has_null_element(v):
    if isinstance(v, list):
        return any(x is None or has_null_element(x) for x in v)
    return isinstance(v, dict) and any(has_null_element(x) for x in v.values())


class Shapes(unittest.TestCase):
    def test_one_closed_shape_per_spec_kind(self):
        self.assertEqual(set(gf.SHAPES), set(KINDS))
        self.assertEqual(set(gf.SHAPES['ATT']), {'chain', 'steps_done', 'total', 'last_step'})
        self.assertEqual(set(gf.SHAPES['ATT']['last_step']), {'id', 'name', 'unverified'})
        self.assertEqual(len(gf.SHAPES['journey row']), 16)
        self.assertEqual(len(gf.SHAPES['journey file']), 11)
        self.assertEqual(gf.SHAPES['stored extra'], {**gf.SHAPES['snapshot extra'], **gf.SHAPES['condensed extra']})
        for kind in KINDS:
            self.assertEqual(gf.check(CLEAN[kind], kind), CLEAN[kind], kind)

    def test_no_denylist_in_enforcement(self):
        src = inspect.getsource(gf)
        for name in JUNK_KEYS:
            self.assertEqual(src.count(name), 1 if name == 'gold_copper' else 0, name)
        self.assertNotRegex(src, r"""["']recipes["']""")  # waypoint/ rule of test_bundle_char_fields
        self.assertEqual(set(gf.PROFS[0]), set(PROF))

    def test_a1_unknown_key_at_any_depth_and_wrong_leaf(self):
        dirty = {'id': 1, 'level': {'x': 1}, 'zzz': 1, 'character_class': {'name': 'Mage', 'id': 8, 'key': {'href': 'x'}}}
        self.assertEqual(gf.project(dirty, 'raw profile'), {'id': 1, 'character_class': {'name': 'Mage', 'id': 8}})
        deep = {'primaries': [{'tiers': [{'known_recipes': [{'id': 5, 'href': 'x'}]}]}]}
        self.assertEqual(gf.project(deep, 'raw professions'), {'primaries': [{'tiers': [{'known_recipes': [{'id': 5}]}]}]})
        for obj, kind in ((dirty, 'raw profile'), (deep, 'raw professions'), ({'id': '9'}, 'REF'), ('text', 'ATT')):
            with self.assertRaises(gf.GuildmateFieldError):
                gf.check(obj, kind)
        self.assertIsNone(gf.check(None, 'ATT'))
        self.assertEqual(gf.check({'chain': None, 'last_step': None}, 'ATT'), {'chain': None, 'last_step': None})
        self.assertIsNone(gf.project('text', 'ATT'))
        self.assertIsNone(gf.project({'quests': []}, 'PROFS'))

    def test_a2_forbidden_names_top_level_and_nested_every_kind(self):
        for kind in KINDS:
            clean = CLEAN[kind]
            for key in JUNK_KEYS:
                bads = list(variants(clean, lambda sub: [{**sub, key: {'nested': [1]}}] if isinstance(sub, dict) else []))
                for bad in bads:
                    expect = {k: v for k, v in clean.items() if k != key} if key in clean else clean
                    self.assertEqual(gf.project(bad, kind), expect, (kind, key))
                    with self.assertRaises(gf.GuildmateFieldError, msg=(kind, key)):
                        gf.check(bad, kind)

    def test_a2_journey_row_private_columns_and_json_contents(self):
        row = CLEAN['journey row']
        bads = ({'legacy_count': 3}, {'gold_copper': 0}, {'legacy_ids_json': '[1]'}, {'last_level_up_at': 'x'},
                {'attunement_json': '{bad'}, {'attunement_json': '[]'}, {'professions_json': '{"id":1}'})
        for bad in bads:
            (col,) = bad
            self.assertNotIn(col, gf.project({**row, **bad}, 'journey row'), bad)
            with self.assertRaises(gf.GuildmateFieldError, msg=bad):
                gf.check({**row, **bad}, 'journey row')
        self.assertEqual(gf.check({**row, 'attunement_json': 'null'}, 'journey row')['attunement_json'], 'null')

    def test_json_columns_reserialized_canonically(self):
        row = CLEAN['journey row']
        dup = '{"chain":{"gold_copper":1},"chain":"alliance"}'  # Review 1 High: json.loads keeps only the last key
        cases = (({'attunement_json': dup}, 'attunement_json', '{"chain":"alliance"}'),
                 ({'attunement_json': '{"chain":"alliance","chain":{"gold_copper":1}}'}, 'attunement_json', '{}'),
                 ({'attunement_json': json.dumps({**ATT, 'last_step': {'id': 1, 'gear': 2}})}, 'attunement_json',
                  canon({**ATT, 'last_step': {'id': 1}})),
                 ({'professions_json': json.dumps([{**PROF, 'talents': [1]}, None])}, 'professions_json', canon([PROF])),
                 ({'professions_json': json.dumps([PROF], indent=2)}, 'professions_json', canon([PROF])),
                 ({'attunement_json': ' null '}, 'attunement_json', 'null'))
        for bad, col, want in cases:
            out = gf.project({**row, **bad}, 'journey row')
            self.assertEqual(out, {**row, col: want}, bad)
            self.assertNotIn('gold_copper', out[col])
            self.assertEqual(gf.project(out, 'journey row'), out)
            self.assertIs(gf.check(out, 'journey row'), out)
            with self.assertRaises(gf.GuildmateFieldError, msg=bad):
                gf.check({**row, **bad}, 'journey row')

    def test_a3_typed_leaves(self):
        table = (
            ('REF', ('id',), (0, -1, 2 ** 63 - 1, -2 ** 63), (True, False, 1.0, '1', 2 ** 70, 2 ** 63, -2 ** 63 - 1, [1])),
            ('condensed extra', ('ilvl',), (0, 40, 40.5, -1.5, 1e308),
             (float('nan'), float('inf'), float('-inf'), True, '40', 2 ** 70, {})),
            ('REF', ('name',), ('', 'Mining', 'Ünïcødé ✓'), (1, 1.5, True, b'x', ['x'], '\ud800', 'a\udfffb')),
            ('ATT', ('last_step', 'unverified'), (True, False), (1, 0, 'true', 'false', [True])),
            ('journey row', ('legacy_count',), (), (0, 3, '', [], False, {})),
        )
        for kind, path, good, bad in table:
            for value in good + (None,):
                self.assertEqual(gf.check(nest(path, value), kind), nest(path, value), (kind, path, value))
            for value in bad:
                self.assertEqual(gf.project(nest(path, value), kind), nest(path[:-1], {}), (kind, path, value))
                with self.assertRaises(gf.GuildmateFieldError, msg=(kind, path, value)):
                    gf.check(nest(path, value), kind)

    def test_a4_hostile_input_per_kind(self):
        def edit(sub):
            extra = [sub + [None], [None] + sub, [sub]] if isinstance(sub, list) else [[sub]] if isinstance(sub, dict) else []
            return list(HOSTILE) + extra
        self.assertEqual(gf.project({'quests': [None, REF, None, 'x', [REF]]}, 'raw attunement'), {'quests': [REF]})
        for kind in KINDS:
            for x in variants(CLEAN[kind], edit):
                out = gf.project(x, kind)
                self.assertIs(gf.check(out, kind), out)
                self.assertEqual(gf.project(out, kind), out, kind)
                self.assertFalse(has_null_element(out), kind)

    def test_a5_project_json(self):
        self.assertEqual(gf.project_json(json.dumps({**ATT, 'talents': [1]}), 'ATT'), ATT)
        self.assertEqual(gf.project_json(json.dumps([PROF, None, 'x']), 'PROFS'), [PROF])
        self.assertEqual(gf.project_json('{}\r\n', 'ATT'), {})
        deep = ('[' * 100000 + ']' * 100000, '{"a":' * 100000 + '1' + '}' * 100000, '[' * 100000)
        for bad in ('{bad', '', None, 7, b'{}', '[]', '"text"', 'null', '1' * 5000, 'NaN') + deep:
            self.assertIsNone(gf.project_json(bad, 'ATT'), repr(bad)[:40])


class QuestReaders(unittest.TestCase):
    def test_a6_object_id_list_id_object_name_beside_good_quest(self):
        body = {'quests': [{'id': {'x': 1}}, {'id': [4182]}, {'id': 4183, 'name': {'en_US': 'S'}},
                           {'id': 4182, 'name': 'Dragonkin Menace'}]}
        self.assertEqual(oa.slim_completed_quests(body), {'quests': [{'id': 4182, 'name': 'Dragonkin Menace'}, {'id': 4183}]})
        self.assertEqual(oa.completed_quest_ids(body), {4182, 4183})

    def test_a7_total_readers(self):
        odd = ['4182', 4183.0, True, None, [4184], {'id': '4185'}, {'id': 4186.0}, {'id': False}, {'id': None},
               {'id': 6501, 'name': None}, {'name': 'x'}]
        mixed = {'quests': odd + [{'id': 6502}, 4182, {'id': 99}, 6502]}
        self.assertEqual(oa.slim_completed_quests(mixed), {'quests': [{'id': 4182}, {'id': 6501}, {'id': 6502}]})
        self.assertEqual(oa.completed_quest_ids(mixed), {6501, 6502, 4182, 99})
        self.assertEqual(oa.completed_quest_ids({'quests/completed': mixed}), {6501, 6502, 4182, 99})
        for body in (7, 'text', [], [{'id': 4182}], None, {'quests': 7}, {'quests': 'text'}, {'quests': {4182: 1}},
                     {'quests': None}, {'quests': [None, [4182], 'x']}, {'quests/completed': 'text'}):
            self.assertEqual(oa.slim_completed_quests(body), {'quests': []}, body)
            self.assertIn(oa.completed_quest_ids(body), (None, set()), body)
        for body, ids in ((None, None), ({'quests/completed': None}, None), ([], None), ({}, set()),
                          ({'quests': None}, set()), ({'quests': 7}, None), ({'quests': [None, 'x']}, set())):
            self.assertEqual(oa.completed_quest_ids(body), ids, body)

    def test_well_formed_output_matches_trunk(self):
        body = {'quests': [{'id': 6502, 'name': 'Drakefire Amulet', 'x': 1}, {'id': 99, 'name': 'Other'}, 4182,
                           {'name': 'The True Masters', 'id': 4183}, {'id': 6502, 'name': 'Again'}]}
        trunk = '{"quests": [{"id": 4182}, {"id": 4183, "name": "The True Masters"}, {"id": 6502, "name": "Drakefire Amulet"}]}'
        self.assertEqual(json.dumps(oa.slim_completed_quests(body)), trunk)
        self.assertEqual(oa.completed_quest_ids(body), {6502, 99, 4182, 4183})

