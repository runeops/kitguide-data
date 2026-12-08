"""KGD-display-name-helper-v1: one shared display_name fallback (waypoint/display_name.py) that the cooldowns and
raid-readiness App exchange builders both call, so the rule cannot drift. Placeholder names only (Goldfix, Test);
the synthetic v6 day comes from test_raid_readiness_exchange (built in a temp dir). Pure: no clock, no network."""
import ast, inspect, os, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, ROOT]

from waypoint import cooldowns_exchange as cx, raid_readiness_exchange as rx  # noqa: E402
import test_raid_readiness_exchange as rr  # noqa: E402  (v6_day, changed, DROP, T, STAMP)
try:
    from waypoint import display_name as dn  # noqa: E402
except ImportError:  # tests first: absent at the base
    dn = None

DROP = rr.DROP
CASES = (  # (display_name, name, surname, expected); surname DROP: no surname key
    ("Test Case", "Goldfix", "Alpha", "Test Case"),  # a saved non-empty display_name wins
    (None, "Goldfix", "Alpha", "Goldfix Alpha"),
    (None, "", "Alpha", "Alpha"),  # never a leading space
    (None, "Goldfix", "", "Goldfix"),  # never a trailing space
    ("", "Goldfix", "Alpha", "Goldfix Alpha"),  # an empty display_name falls through to the join
    ("", "Test", "", "Test"),
    (None, "Goldfix", DROP, "Goldfix"),  # a missing surname key is the same as an empty one
    (None, "Goldfix", None, "Goldfix"),
    (None, "", "", ""),  # both empty: "" (the schema's minLength refuses it), never None
)


def person(display, name, surname):
    return {"display_name": display, "name": name} | ({} if surname is DROP else {"surname": surname})


def day(display, name, surname):
    """The synthetic v6 day with its first character set to these values (the second stays Testo Druid)."""
    return rr.changed(rr.v6_day(), ((*rr.T, "display_name"), display), ((*rr.T, "name"), name),
                      ((*rr.T, "surname"), surname))


class Case(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(dn, "waypoint.display_name is missing")  # tests first: fails at the base


class Helper(Case):
    def test_rule_table(self):
        for display, name, surname, want in CASES:
            with self.subTest(display=display, name=name, surname=surname):
                got = dn.display_name(person(display, name, surname))
                self.assertEqual((type(got), got), (str, want))

    def test_missing_keys_and_wrong_types_are_skipped(self):
        for p, want in (({"name": "Goldfix"}, "Goldfix"), ({}, ""), ({"name": "Goldfix", "surname": 7}, "Goldfix"),
                        ({"name": None, "surname": "Alpha", "display_name": None}, "Alpha"),
                        ({"name": "Goldfix", "surname": "Alpha", "display_name": 7}, "Goldfix Alpha")):
            with self.subTest(person=p):
                self.assertEqual(dn.display_name(p), want)

    def test_no_strip_no_case_change(self):
        for p, want in (({"name": "göldfix", "surname": " alpha ", "display_name": None}, "göldfix  alpha "),
                        ({"name": "Goldfix", "surname": "Alpha", "display_name": " Test Case "}, " Test Case ")):
            with self.subTest(person=p):
                self.assertEqual(dn.display_name(p), want)


class Builders(Case):
    def test_both_builders_agree(self):
        for display, name, surname, want in CASES:
            with self.subTest(display=display, name=name, surname=surname):
                if not want:
                    continue  # refused: test_empty_is_refused_by_both
                snap = day(display, name, surname if isinstance(surname, str) else "")
                if surname is DROP or surname is None:  # not a v6 day: only cooldowns reads it (no input schema)
                    snap = rr.changed(snap, ((*rr.T, "surname"), surname))
                got = cx.build(snap, rr.STAMP)["characters"][0]["display_name"]
                self.assertEqual(got, want)
                self.assertEqual(got, dn.display_name(snap["characters"][0]))
                if isinstance(surname, str) and display != "":  # else not a valid v6 day: raid-readiness refuses it
                    self.assertEqual(rx.build(snap, rr.STAMP)["characters"][0]["display_name"], got)

    def test_empty_is_refused_by_both(self):
        snap = day(None, "", "")
        for builder in (cx.build, rx.build):
            with self.subTest(builder=builder.__module__), self.assertRaises(cx.CooldownsError):
                builder(snap, rr.STAMP)

    def test_raid_readiness_duplicate_still_refused(self):
        snap = rr.changed(day(None, "Goldfix", ""), (("characters", 1, "name"), "Goldfix"),
                          (("characters", 1, "surname"), ""), (("characters", 1, "display_name"), None))
        self.assertEqual([p["display_name"] for p in cx.build(snap, rr.STAMP)["characters"]], ["Goldfix"] * 2)
        with self.assertRaises(rx.CooldownsError) as caught:
            rx.build(snap, rr.STAMP)
        self.assertEqual(str(caught.exception),
                         "two characters have the same display_name (the App joins on it): the file is refused")


class Structure(Case):
    def test_one_rule_both_builders_call_it(self):
        self.assertFalse(hasattr(rx, "_display_name"))
        for module in (cx, rx):
            with self.subTest(module=module.__name__):
                self.assertIs(module.display_name, dn.display_name)
                tree = ast.parse(inspect.getsource(module))
                calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                         and isinstance(n.func, ast.Name) and n.func.id == "display_name"]
                self.assertEqual(len(calls), 1)
                self.assertNotIn('"surname"', inspect.getsource(module))  # the rule is not repeated

    def test_helper_imports_nothing_from_waypoint(self):
        tree = ast.parse(inspect.getsource(dn))
        imports = [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
        self.assertTrue(all(isinstance(n, ast.ImportFrom) and n.module == "__future__" for n in imports), imports)


if __name__ == "__main__":
    unittest.main()
