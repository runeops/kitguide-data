"""KGD-vendor-recipes-core-v1 (LED-48, Ring 1 Coach, D-035): waypoint/vendor_recipes.py, the pure core that lists the
endgame vendor recipes an alt does not know yet, sold in its zone or a neighbouring one, for its faction. Synthetic
fixtures only (SynthCrafter, SynthAlt, Synthetic Vendor, SynthZone A, SynthZone B); no files, network or clock."""
import ast, dataclasses, os, random, sys, unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT]
try:
    from waypoint import vendor_recipes as vr
except ImportError:  # tests first: absent at the base commit
    vr = None

A, B, C = "SynthZone A", "SynthZone B", "SynthZone C"
T0, T1 = "2026-12-20T00:00:00Z", "2026-12-25T12:00:00+00:00"
NOW = datetime(2026, 12, 26, 0, 0, tzinfo=timezone.utc)
UNK = "known_recipes_unavailable"


def rec(rid, **kw):
    base = dict(recipe_id=rid, name=f"Pattern {rid}", profession="Tailoring", min_skill=250, vendor_name="Synthetic Vendor",
                zone=A, coords=(40.5, 60), faction="Neutral", limited_supply=False, endgame_relevant=True,
                source="synthetic-catalog", observed_at=T0)
    base.update(kw)
    return vr.VendorRecipe(**base)


def known(known_recipe_ids=frozenset(), character="SynthAlt", profession="Tailoring", source="synthetic-known", observed_at=T1):
    return vr.CharacterKnownRecipes(character=character, profession=profession, known_recipe_ids=known_recipe_ids, source=source,
                                    observed_at=observed_at)


def alt(zone=A, neighbors=(B,), faction="Alliance", character="SynthAlt"):
    return vr.AltContext(character=character, faction=faction, zone=zone, neighboring_zones=neighbors)


def ids(result):
    return [e.recipe_id for e in result.missing]


@unittest.skipIf(vr is None, "waypoint/vendor_recipes.py not written yet")
class Core(unittest.TestCase):
    def run_(self, catalog, knowns=None, a=None, **kw):
        return vr.missing_vendor_recipes(catalog, [known()] if knowns is None else knowns, a or alt(), **kw)

    # C2: None or no record is unknown, never "knows nothing"
    def test_none_snapshot_is_unknown(self):
        r = self.run_([rec(1), rec(2, profession="Enchanting")], [known(None), known(frozenset(), profession="Enchanting")])
        self.assertEqual(ids(r), [2])
        self.assertEqual(r.unknown_characters, (vr.UnknownKnownRecipes("SynthAlt", "Tailoring", UNK),))
        self.assertEqual(r.status, "ok")
        self.assertIn("Tailoring", r.note)

    def test_no_record_for_profession_is_unknown(self):
        r = self.run_([rec(1), rec(2, profession="Enchanting")], [known(frozenset({9}), profession="Enchanting"),
                                                                  known(frozenset(), character="SynthCrafter")])
        self.assertEqual(ids(r), [2])
        self.assertEqual(r.unknown_characters, (vr.UnknownKnownRecipes("SynthAlt", "Tailoring", UNK),))

    def test_all_unknown_status(self):
        r = self.run_([rec(1), rec(2)], [known(None)])
        self.assertEqual((r.missing, r.total_matches, r.status), ((), 0, UNK))
        self.assertTrue(r.note)

    def test_no_records_at_all(self):  # each candidate profession is named, never a profession-less (None) entry
        for knowns in ([], [known(frozenset(), character="SynthCrafter")]):
            r = self.run_([rec(1), rec(2, profession="Enchanting"), rec(3, profession="Alchemy", zone=C)], knowns)
            self.assertEqual(r.missing, ())
            self.assertEqual(r.unknown_characters, (vr.UnknownKnownRecipes("SynthAlt", "Enchanting", UNK),
                                                    vr.UnknownKnownRecipes("SynthAlt", "Tailoring", UNK)))
            self.assertEqual(r.status, UNK)
            self.assertIn("Enchanting, Tailoring", r.note)
            self.assertTrue(all(isinstance(u.profession, str) for u in r.unknown_characters))
        r = self.run_([], [])  # no candidate recipe: nothing could be missing, whatever the alt knows
        self.assertEqual((r.missing, r.unknown_characters, r.status, r.note), ((), (), "ok", None))

    def test_unknown_only_for_candidate_professions(self):
        r = self.run_([rec(1), rec(2, profession="Enchanting", zone=C)], [known()])
        self.assertEqual((ids(r), r.unknown_characters, r.status, r.note), ([1], (), "ok", None))

    def test_unknown_profession_spelling_and_order(self):
        r = self.run_([rec(1, profession=" tailoring"), rec(2, profession="Tailoring "), rec(3, profession="Alchemy")],
                      [known(frozenset(), profession="Enchanting")])
        self.assertEqual([u.profession for u in r.unknown_characters], ["Alchemy", "Tailoring"])

    # C3: empty set is a real snapshot
    def test_empty_set_reports_missing(self):
        r = self.run_([rec(2), rec(1)], [known(frozenset())])
        self.assertEqual((ids(r), r.unknown_characters, r.status, r.total_matches), ([1, 2], (), "ok", 2))

    # C4: blank or missing zone never dumps the catalog
    def test_zone_unknown(self):
        for zone in ("", "   ", "\t\n", None):
            r = self.run_([rec(1), rec(2, zone=B)], [known()], alt(zone=zone))
            self.assertEqual((r.missing, r.status, r.total_matches, r.truncated, r.unmatched_zone_count),
                             ((), "zone_unknown", 0, False, 0))
            self.assertIn("zone", r.note)
            self.assertEqual(r.unknown_characters, ())
        r = vr.missing_vendor_recipes([rec(1)], [], vr.AltContext(character="SynthAlt", faction="Horde"))
        self.assertEqual(r.status, "zone_unknown")

    def test_zone_unknown_still_validates(self):
        with self.assertRaises(ValueError):
            self.run_([rec(1), "not a recipe"], [known()], alt(zone=""))

    # C5: faction
    def test_faction(self):
        cat = [rec(1, faction="Alliance"), rec(2, faction="Horde"), rec(3, faction="Neutral")]
        self.assertEqual(ids(self.run_(cat)), [1, 3])
        self.assertEqual(ids(self.run_(cat, a=alt(faction="Horde"))), [2, 3])
        self.assertEqual(self.run_([rec(2, faction="Horde", zone=C)]).unmatched_zone_count, 0)

    # C6: endgame_only
    def test_endgame_only(self):
        cat = [rec(1), rec(2, endgame_relevant=False)]
        self.assertEqual(ids(self.run_(cat)), [1])
        self.assertEqual(ids(self.run_(cat, endgame_only=False)), [1, 2])
        self.assertEqual(self.run_([rec(2, endgame_relevant=False, zone=C)]).unmatched_zone_count, 0)
        with self.assertRaises(ValueError):
            self.run_(cat, endgame_only=1)

    # C7: zones, proximity, sort, unmatched count
    def test_zones(self):
        cat = [rec(1, zone="  synthzone a "), rec(2, zone="SYNTHZONE B"), rec(3, zone=C), rec(4, zone=""), rec(5, zone=B)]
        r = self.run_(cat, a=alt(zone=" SynthZone A", neighbors=(" synthzone b ",)))
        self.assertEqual([(e.recipe_id, e.proximity) for e in r.missing], [(1, "current"), (2, "nearby"), (5, "nearby")])
        self.assertEqual(r.unmatched_zone_count, 2)
        self.assertEqual(r.missing[0].zone, "  synthzone a ")

    def test_neighbor_equal_to_current_is_current(self):
        r = self.run_([rec(1)], a=alt(neighbors=("synthzone a", B)))
        self.assertEqual(r.missing[0].proximity, "current")

    def test_zone_mismatch_is_visible(self):
        r = self.run_([rec(1, zone="Synth Zone A"), rec(2, zone="Synth Zone A")])
        self.assertEqual((r.missing, r.unmatched_zone_count, r.status), ((), 2, "ok"))

    def test_sort_order(self):
        cat = [rec(10, zone=B, name="aaa"), rec(9, zone=A, profession="tailoring", name="Zeta"),
               rec(8, zone=A, profession="Alchemy", name="Beta"), rec(7, zone=A, name="alpha"),
               rec(6, zone=A, name="Alpha"), rec(5, zone=A, name="Alpha", vendor_name="Synthetic Vendor 2"),
               rec(5, zone=A, name="Alpha", vendor_name="Synthetic Vendor 1"), rec(4, zone=A, name=" Alpha")]
        knowns = [known(), known(profession="Alchemy")]
        r = self.run_(cat, knowns)
        self.assertEqual([(e.recipe_id, e.vendor_name[-1]) for e in r.missing],
                         [(8, "r"), (4, "r"), (5, "1"), (5, "2"), (6, "r"), (7, "r"), (9, "r"), (10, "r")])
        same = self.run_([rec(1, name="alpha"), rec(1, name="Alpha")]).missing
        self.assertEqual([e.name for e in same], ["Alpha", "alpha"])

    def test_shuffle_determinism(self):
        cat = [rec(i, zone=(A, B, C)[i % 3], profession=("Tailoring", "tailoring", "Enchanting", "Alchemy")[i % 4],
                   name=f"{'Ab'[i % 2]} pattern {i % 5}", vendor_name=f"Synthetic Vendor {i % 2}",
                   faction=("Alliance", "Horde", "Neutral")[i // 3 % 3], coords=None if i % 7 else (i % 101, 100 - i % 101),
                   endgame_relevant=bool(i % 5), observed_at=T0 if i % 2 else T1) for i in range(1, 300)]
        cat += cat[:10]
        knowns = [known(frozenset(range(1, 300, 4))), known(frozenset({2, 3}), profession="ENCHANTING"),
                  known(None, profession="Alchemy"), known(frozenset({5}), character="SynthCrafter")]
        first = self.run_(cat, knowns, now=NOW, endgame_only=False)
        rng = random.Random(4)
        for _ in range(25):
            rng.shuffle(cat)
            rng.shuffle(knowns)
            self.assertEqual(self.run_(iter(cat), iter(knowns), now=NOW, endgame_only=False), first)
        self.assertEqual((len(first.missing), first.truncated), (50, True))

    def test_duplicate_catalog_records_once(self):
        r = self.run_([rec(1), rec(1), rec(1, vendor_name="Synthetic Vendor 2", zone=B)])
        self.assertEqual([(e.recipe_id, e.proximity) for e in r.missing], [(1, "current"), (1, "nearby")])
        self.assertEqual(r.total_matches, 2)

    # C8: known exclusion per profession, case-insensitive
    def test_known_exclusion(self):
        cat = [rec(1), rec(2), rec(3, profession=" ENCHANTING "), rec(4, profession="Enchanting")]
        knowns = [known(frozenset({1}), profession="tailoring "), known([4, 2, 4], profession="enchanting",
                                                                         character=" synthalt ")]
        self.assertEqual([(e.recipe_id, e.profession) for e in self.run_(cat, knowns).missing],
                         [(3, " ENCHANTING "), (2, "Tailoring")])

    # C9: provenance and ages
    def test_provenance(self):
        r = self.run_([rec(1), rec(2, profession="Enchanting", source="synthetic-catalog-2", observed_at=T1)],
                      [known(), known(profession="Enchanting", source="synthetic-known-2", observed_at=None)], now=NOW)
        e2, e1 = r.missing
        self.assertEqual((e1.catalog_source, e1.catalog_observed_at, e1.known_source, e1.known_observed_at),
                         ("synthetic-catalog", T0, "synthetic-known", T1))
        self.assertEqual((e1.catalog_age_hours, e1.known_age_hours), (144.0, 12.0))
        self.assertEqual((e2.catalog_source, e2.catalog_age_hours, e2.known_source, e2.known_observed_at,
                          e2.known_age_hours), ("synthetic-catalog-2", 12.0, "synthetic-known-2", None, None))
        e = self.run_([rec(1)]).missing[0]
        self.assertEqual((e.catalog_observed_at, e.catalog_age_hours, e.known_age_hours), (T0, None, None))
        other = timezone(timedelta(hours=-6))
        e = self.run_([rec(1)], now=datetime(2026, 12, 25, 18, 0, tzinfo=other)).missing[0]
        self.assertEqual(e.catalog_age_hours, 144.0)
        e = self.run_([rec(1, observed_at="2026-12-26T06:30:00.500000Z")], now=NOW).missing[0]
        self.assertAlmostEqual(e.catalog_age_hours, -6.5 - 0.5 / 3600)

    def test_entry_fields(self):
        e = self.run_([rec(1, min_skill=None, coords=[0, 100], limited_supply=True)]).missing[0]
        self.assertEqual((e.name, e.profession, e.min_skill, e.vendor_name, e.zone, e.coords, e.faction,
                          e.limited_supply), ("Pattern 1", "Tailoring", None, "Synthetic Vendor", A, (0.0, 100.0),
                                              "Neutral", True))
        self.assertIsInstance(e.coords, tuple)
        self.assertEqual(rec(1, coords=(-0.0, 5)).coords, (0.0, 5.0))
        self.assertEqual(str(rec(1, coords=(-0.0, 5)).coords[0]), "0.0")
        with self.assertRaises(dataclasses.FrozenInstanceError):
            e.zone = B
        with self.assertRaises(dataclasses.FrozenInstanceError):
            rec(1).zone = B

    # C10: bound
    def test_bound(self):
        cat = [rec(i, name=f"Pattern {i:02d}") for i in range(1, 61)]
        r = self.run_(cat)
        self.assertEqual((len(r.missing), r.total_matches, r.truncated), (50, 60, True))
        self.assertEqual(ids(r), list(range(1, 51)))
        r = self.run_(cat, max_results=60)
        self.assertEqual((len(r.missing), r.total_matches, r.truncated), (60, 60, False))
        r = self.run_(cat, max_results=0)
        self.assertEqual((r.missing, r.total_matches, r.truncated, r.status), ((), 60, True, "ok"))
        r = self.run_([], [known()])
        self.assertEqual((r.missing, r.total_matches, r.truncated, r.status, r.note), ((), 0, False, "ok", None))

    # C11: validation
    def test_vendor_recipe_validation(self):
        bad = dict(recipe_id=(0, -1, True, 1.0, "1", None), name=("", "  ", None, 5), profession=("", " ", None),
                   min_skill=(-1, True, 1.5, "1"), vendor_name=(None, 3), zone=(None, 1),
                   coords=((1,), (1, 2, 3), (-0.1, 5), (5, 100.01), (float("nan"), 1), (1, float("inf")),
                           (True, 5), ("1", "2"), "12", {1: 2}, (None, 1), (10**400, 5), (5, -10**400), (101, 5),
                           (5, -1)),
                   faction=("alliance", "Both", "", None, "Neutral "), limited_supply=(0, 1, None, "yes"),
                   endgame_relevant=(1, None), source=("", " ", None),
                   observed_at=("", None, "2026-12-20", "2026-12-20T00:00:00", "2026-12-20T00:00:00-05:00",
                                "2026-12-20T00:00:00-00:00", "2026-02-30T00:00:00Z", "20261220T000000Z",
                                "2026-12-20 00:00:00Z", "２０２６-12-20T00:00:00Z", 1797000000))
        for field, values in bad.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                    rec(1, **{field: value})
        self.assertEqual(rec(1, vendor_name="", min_skill=0, coords=None).vendor_name, "")
        self.assertEqual(rec(1, observed_at="2026-12-20T00:00:00.123Z").observed_at, "2026-12-20T00:00:00.123Z")

    def test_known_validation(self):
        bad = dict(character=("", " ", None), profession=("", None), source=("", None),
                   known_recipe_ids=([0], [True], [1.0], ["1"], "12", {1: True}, 5, [1, -2]),
                   observed_at=("", "2026-12-20T00:00:00", "2026-12-20T00:00:00+01:00", 0))
        for field, values in bad.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                    known(**{field: value})
        for ids_ in ([3, 1], (1, 3), {1, 3}, frozenset({1, 3})):
            self.assertEqual(known(ids_).known_recipe_ids, frozenset({1, 3}))
        self.assertIsNone(known(None).known_recipe_ids)

    def test_alt_validation(self):
        bad = dict(character=("", None), faction=("Neutral", "horde", None), zone=(5,),
                   neighbors=([B], (B, ""), (B, "  "), (B, None), B))
        for field, values in bad.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    alt(**{field: value})

    def test_call_validation(self):
        for kw in (dict(max_results=-1), dict(max_results=True), dict(max_results=1.0), dict(max_results=None),
                   dict(now=datetime(2026, 12, 26)), dict(now="2026-12-26T00:00:00Z"),
                   dict(now=NOW.date())):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.run_([rec(1)], **kw)
        for args in (([rec(1), None], [known()], alt()), ([rec(1)], [known(), "x"], alt()), ([rec(1)], [known()], None),
                     (5, [known()], alt()), ([rec(1)], None, alt())):
            with self.subTest(args=args), self.assertRaises(ValueError):
                vr.missing_vendor_recipes(*args)

    def test_conflicting_duplicate_snapshots(self):
        self.assertEqual(ids(self.run_([rec(1), rec(2)], [known(frozenset({1})), known([1], profession=" tailoring")])),
                         [2])
        for other in (known(frozenset({2})), known(None), known(frozenset({1}), source="synthetic-other"),
                      known(frozenset({1}), observed_at=None), known(frozenset({2}), character="SYNTHALT ")):
            with self.subTest(other=other), self.assertRaisesRegex(ValueError, "conflict"):
                self.run_([rec(1)], [known(frozenset({1})), other])
        with self.assertRaisesRegex(ValueError, "conflict"):  # any character, not only the target alt
            self.run_([rec(1)], [known(character="SynthCrafter"), known(None, character="SynthCrafter"), known()])


@unittest.skipIf(vr is None, "waypoint/vendor_recipes.py not written yet")
class Purity(unittest.TestCase):
    """C12 (and the lasting half of C1): stdlib only, no waypoint import (so the PC bundle and the raw-fs baseline cannot
    change because of this module), no file, network, subprocess, environment or wall-clock use."""
    SRC = os.path.join(ROOT, "waypoint", "vendor_recipes.py")
    ALLOWED = {"__future__", "dataclasses", "datetime", "math", "re", "typing"}

    def setUp(self):
        with open(self.SRC, encoding="utf-8") as fh:
            self.text = fh.read()
        self.tree = ast.parse(self.text)

    def test_imports(self):
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                self.assertLessEqual({a.name.split(".")[0] for a in node.names}, self.ALLOWED)
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                self.assertIn(node.module.split(".")[0], self.ALLOWED)
                if node.module == "datetime":
                    self.assertLessEqual({a.name for a in node.names}, {"datetime", "timezone", "timedelta"})

    def test_no_io_or_clock(self):
        names = {"open", "eval", "exec", "compile", "__import__", "getattr", "input", "print", "globals", "vars",
                 "breakpoint", "exit", "quit"}
        attrs = {"open", "now", "utcnow", "today", "time", "time_ns", "monotonic", "perf_counter", "environ", "getenv",
                 "system", "popen", "socket", "urlopen", "Path", "read_text", "write_text", "fromtimestamp"}
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Name):
                self.assertNotIn(node.id, names, node.lineno)
            elif isinstance(node, ast.Attribute):
                self.assertNotIn(node.attr, attrs, node.lineno)
        for word in ("os", "sys", "io", "socket", "subprocess", "urllib", "pathlib", "glob", "shutil", "time",
                     "QuestieDB", "Mastercraft", "questie_recipes"):
            self.assertNotRegex(self.text, rf"\bimport\s+{word}\b")

    def test_no_quoted_word_guard(self):
        self.assertNotRegex(self.text, r"""["']recipes["']""")  # tests/test_bundle_char_fields.py guard

    def test_not_bundled(self):
        with open(os.path.join(ROOT, "scripts", "build_pc_bundle.py"), encoding="utf-8") as fh:
            self.assertNotIn("vendor_recipes", fh.read())


if __name__ == "__main__":
    unittest.main()
