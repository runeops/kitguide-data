"""scripts/vendor_recipes_report.py (LED-48 wiring, D-035): synthetic fixtures in temporary folders only.

Run: cd tests && TMPDIR=/tmp python3 -B -m unittest -v test_vendor_recipes_report
"""
import ast
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(ROOT, "scripts", "vendor_recipes_report.py")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import vendor_recipes_report as vrr  # noqa: E402

PIN = "ab" * 20
DAY = "2026-12-27"
MTIME = 1798351200  # 2026-12-27T06:00:00Z
PREFIX = "vendor_recipes_report: FAILED"
ZA, ZB = "SynthZone A", "SynthZone B"


def lf_text(raw):  # real subprocess stderr is text mode: CRLF on Windows, LF elsewhere
    return raw.decode("utf-8").replace("\r\n", "\n")


def vendor(zone, faction="A", npc="Synthetic Vendor", x=40.5, y=60.0):
    return {"npc_id": 9001, "npc": npc, "level": [30, 30], "zone": zone, "x": x, "y": y, "faction": faction}


def recipe(item_id, name, prof, *vendors):
    return {"item_id": item_id, "spell_id": None, "item": "Pattern: " + name, "recipe": name, "profession": prof,
            "vendors": list(vendors)}


def base_recipes():
    return [recipe(101, "Synth Robe", "Tailoring", vendor(ZA)),
            recipe(102, "Synth Gloves", "Tailoring", vendor(ZB, "AH")),
            recipe(103, "Synth Hood", "Tailoring", vendor(ZA, "H")),
            recipe(104, "Synth Cape", "Tailoring", vendor(ZA)),
            recipe(201, "Enchant Synth Bracer", "Enchanting", vendor(ZA, None, x=None)),
            recipe(202, "Enchant Synth Boots", "Enchanting", vendor(ZA, "X")),
            recipe(203, "Enchant Synth Ring", "Enchanting")]  # no vendor: not a row, not malformed


def prof(name, known=None, tiers=None):
    entry = {"profession": {"name": name, "id": 197}, "skill_points": 150, "max_skill_points": 300}
    if known is not None:
        entry["known_recipes"] = known
    if tiers is not None:
        entry["tiers"] = tiers
    return entry


def ref(name, rid):
    return {"name": name, "id": rid}


# Armory id 101 is Synth Robe's catalog item id: the join must follow the name (Synth Cape), not the id.
BASE_PROFS = {"primaries": [prof("Tailoring", tiers=[{"tier": ref("Synth Tier", 1), "known_recipes": [ref("Synth Cape", 101)]}]),
                            prof("Enchanting", known=[])], "secondaries": []}


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vrr-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.pull = os.path.join(self.tmp, "raw", DAY)
        os.makedirs(os.path.join(self.pull, "synth-crafter"))
        self.roster = self.write("roster.json", {"format": "waypoint-tracked-characters", "schema_version": 1, "owner": "Placeholder",
                                                 "characters": [{"name": "Synth", "surname": "Crafter"},
                                                                {"name": "Synth", "surname": "Weaver"}]})
        self.write(os.path.join(self.pull, "summary.json"), {"pulled_at_ct": "2026-12-27 01:00:00"})
        self.catalog(base_recipes())
        self.profs(BASE_PROFS)

    def write(self, rel, doc, raw=None):
        path = os.path.join(self.tmp, rel)
        with open(path, "wb") as fh:
            fh.write(raw if raw is not None else json.dumps(doc).encode("utf-8"))
        return path

    def catalog(self, recipes, **over):
        doc = dict(format="questie-recipe-sources", schema_version=1, pin=PIN, recipes=recipes, **over)
        self.cat = self.write("recipe-sources.json", doc)
        os.utime(self.cat, (MTIME, MTIME))

    def profs(self, doc):
        self.write(os.path.join(self.pull, "synth-crafter", "professions.json"), doc)

    def run_cli(self, *extra, zone=ZA, alt="synth-crafter", faction="Alliance", now="2026-12-27T08:00:00Z"):
        argv = ["--pull-dir", self.pull, "--roster", self.roster, "--catalog", self.cat]
        argv += [a for a, v in (("--alt", alt), ("--faction", faction), ("--zone", zone), ("--now", now)) if v is not None
                 for a in (a, v)] + list(extra)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = vrr.main(argv)
        return code, out.getvalue(), err.getvalue()

    def ok(self, *extra, **kw):
        code, out, err = self.run_cli(*extra, **kw)
        self.assertEqual((code, err), (0, ""))
        self.assertLessEqual(len(out.encode("utf-8")), 16384)
        return out

    @staticmethod
    def entries(out):
        return [ln for ln in out.splitlines() if ln.startswith("- ") and ln.endswith(("current", "nearby", "]"))]


class Listing(Case):
    def test_c2_current_then_nearby_only_unknown_and_faction_ok(self):
        out = self.ok("--nearby", ZB)
        rows = self.entries(out)
        names = [r[2:].split(" (")[0] for r in rows]
        self.assertEqual(names, ["Enchant Synth Bracer", "Synth Robe", "Synth Gloves"])
        self.assertTrue(rows[0].endswith("current [faction unknown]") and rows[2].endswith("nearby"))
        self.assertIn("- Synth Robe (Tailoring), Synthetic Vendor, SynthZone A (40.5, 60.0), current", out)
        self.assertNotIn("Synth Hood", out)  # Horde vendor, Alliance alt
        self.assertNotIn("Synth Cape", out)  # known by name
        self.assertEqual(out.splitlines()[0], "**Missing vendor recipes: synth-crafter** (Alliance, zone SynthZone A)")

    def test_c2_without_nearby_lists_current_zone_only(self):
        self.assertNotIn("Synth Gloves", self.ok())

    def test_c3_join_follows_name_not_id_casefolded_trimmed(self):
        self.profs({"primaries": [prof("Tailoring", known=[ref("  synth CAPE ", 104)]), prof("Enchanting", known=[])]})
        out = self.ok()
        self.assertIn("Synth Robe", out)
        self.assertNotIn("Synth Cape", out)
        self.profs({"primaries": [prof("Tailoring", known=[ref("Some Other Name", 104)]), prof("Enchanting", known=[])]})
        self.assertIn("Synth Cape", self.ok())  # the id 104 alone never marks catalog item 104 known

    def test_empty_known_list_is_a_real_snapshot(self):
        self.profs({"primaries": [prof("Tailoring", known=[]), prof("Enchanting", known=[])]})
        out = self.ok()
        self.assertIn("Synth Cape", out)
        self.assertNotIn("unavailable", out)

    def test_c6_shared_name_never_known_and_labelled(self):
        recipes = base_recipes() + [recipe(105, "Synth Cape", "Tailoring", vendor(ZA, npc="Synthetic Vendor Two"))]
        self.catalog(recipes)
        rows = [r for r in self.entries(self.ok()) if "Synth Cape" in r]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r.endswith("[name shared (uncertain)]") for r in rows))

    def test_c6_shared_with_an_item_that_has_no_vendor_row(self):
        # Review 1 High: the second item id has no vendor row (empty, absent or malformed vendors), so it is
        # never a catalog row, yet the name stays ambiguous: Synth Cape must not be marked known and dropped.
        for twin in (recipe(105, "  synth CAPE ", "Tailoring"), {"item_id": 105, "recipe": "Synth Cape", "profession": "Tailoring"},
                     dict(recipe(105, "Synth Cape", "Tailoring"), vendors=None)):
            with self.subTest(twin=twin):
                self.catalog(base_recipes() + [twin])
                out = self.ok()
                self.assertIn("- Synth Cape (Tailoring), Synthetic Vendor, SynthZone A (40.5, 60.0), current "
                              "[name shared (uncertain)]", out)
                self.assertNotIn("none missing", out)
        self.catalog(base_recipes() + [recipe(105, "Synth Cape", "Enchanting")])  # other profession: not shared
        self.assertNotIn("Synth Cape", self.ok())

    def test_c7_faction_unknown_label_rides_on_the_row_not_a_lookup(self):
        # Review 2 High: a null row and a valid row for one recipe, vendor, zone and spot were both labelled.
        for code, alt_faction in (("A", "Alliance"), ("AH", "Alliance"), ("H", "Horde")):
            with self.subTest(code=code):
                self.catalog(base_recipes() + [recipe(107, "Synth Belt", "Tailoring", vendor(ZA, code), vendor(ZA, None))])
                rows = [r for r in self.entries(self.ok(faction=alt_faction)) if "Synth Belt" in r]
                self.assertEqual(rows, ["- Synth Belt (Tailoring), Synthetic Vendor, SynthZone A (40.5, 60.0), current",
                                        "- Synth Belt (Tailoring), Synthetic Vendor, SynthZone A (40.5, 60.0), current "
                                        "[faction unknown]"])

    def test_c7_faction_mapping(self):
        out = self.ok(faction="Horde")
        self.assertIn("Synth Hood", out)
        self.assertNotIn("Synth Robe", out)  # Alliance vendor
        self.assertIn("Enchant Synth Bracer (Enchanting), Synthetic Vendor, SynthZone A, current [faction unknown]", out)
        self.assertNotIn("Enchant Synth Boots", out)  # faction X dropped
        self.assertIn("- skipped 1 malformed catalog rows", out)
        self.assertIn("Synth Gloves", self.ok("--nearby", ZB, faction="Horde"))  # AH is Neutral

    def test_malformed_rows_skipped_and_counted(self):
        bad = [recipe(0, "Synth Zero", "Tailoring", vendor(ZA)), recipe(301, "", "Tailoring", vendor(ZA)),
               recipe(302, "Synth Mail", "Mining", vendor(ZA)), recipe(303, "Synth Odd", "Tailoring", "not a vendor"),
               {"item_id": 304, "recipe": "Synth Vest", "profession": "Tailoring", "vendors": {"x": 1}}, "junk",
               recipe(305, "Synth Coords", "Tailoring", vendor(ZA, x=True, y=500)),
               recipe(306, "Synth Faction", "Tailoring", vendor(ZA, faction=["A"]))]
        self.catalog(base_recipes() + bad)
        out = self.ok()
        self.assertIn("- skipped 8 malformed catalog rows", out)  # 7 bad rows + faction X
        self.assertIn("- Synth Coords (Tailoring), Synthetic Vendor, SynthZone A, current", out)  # bad coords -> none


class HonestUnknown(Case):
    def test_c4_professions_missing_with_no_zone_match(self):
        os.remove(os.path.join(self.pull, "synth-crafter", "professions.json"))
        for zone in ("SynthZone C", ZA):
            out = self.ok(zone=zone)
            self.assertIn("- Tailoring: known recipes unavailable; not listed as missing", out)
            self.assertIn("- Enchanting: known recipes unavailable; not listed as missing", out)
            self.assertNotIn("none missing", out)
            self.assertEqual(self.entries(out), [])

    def test_c4_alt_folder_missing_is_unknown(self):
        shutil.rmtree(os.path.join(self.pull, "synth-crafter"))
        out = self.ok(zone="SynthZone C")
        self.assertIn("Tailoring: known recipes unavailable", out)
        self.assertNotIn("none missing", out)

    def test_c4_learned_profession_with_every_list_missing(self):
        self.profs({"primaries": [prof("Tailoring", known=None, tiers=[{"tier": ref("T", 1)}, {"known_recipes": None}]),
                                  prof("Enchanting", known=[])], "secondaries": None})
        out = self.ok(zone="SynthZone C")
        self.assertIn("- Tailoring: known recipes unavailable; not listed as missing", out)
        self.assertNotIn("Enchanting: known recipes unavailable", out)
        self.assertNotIn("none missing", out)
        self.assertNotIn("Synth Robe", self.ok())

    def test_none_missing_only_when_every_learned_snapshot_is_real(self):
        out = self.ok(zone="SynthZone C")
        self.assertIn("- none missing nearby", out)
        self.assertIn("possible zone-name mismatch", out)
        self.profs({"primaries": [], "secondaries": []})  # nothing learned: nothing to call none missing
        self.assertNotIn("none missing", self.ok(zone="SynthZone C"))

    def test_c5_absent_profession_is_not_learned(self):
        self.profs({"primaries": [], "secondaries": [prof("Enchanting", known=[])]})
        out = self.ok("--nearby", ZB)
        self.assertIn("- Tailoring: not learned", out)
        self.assertNotIn("(Tailoring)", out)
        self.assertIn("Enchant Synth Bracer", out)
        self.profs({"primaries": [prof("Tailoring", known=[])]})
        out = self.ok()
        self.assertIn("- Enchanting: not learned", out)
        self.assertNotIn("(Enchanting)", out)

    def test_c8_zone_missing_or_blank(self):
        for zone in (None, "   ", ""):
            out = self.ok("--nearby", ZB, zone=zone)
            self.assertIn("(Alliance, zone unknown)", out)
            self.assertIn("- zone unknown: the alt's current zone is unknown", out)
            self.assertEqual(self.entries(out), [])
            self.assertNotIn("Synth Gloves", out)
            self.assertNotIn("none missing", out)


class Provenance(Case):
    def test_c10_source_line_and_ages(self):
        line = self.ok().splitlines()[1]
        self.assertEqual(line, "Sources: catalog QuestieDB recipe-sources cache abababa, observed 2026-12-27T06:00:00Z "
                               "(2.0 h old); known recipes Armory professions pull 2026-12-27, observed 2026-12-27T07:00:00Z "
                               "(1.0 h old); value: not ranked (endgame and AH value come later)")

    def test_c10_summary_missing_or_odd_is_unknown_time(self):
        os.remove(os.path.join(self.pull, "summary.json"))
        self.assertIn("pull 2026-12-27, observed unknown;", self.ok())
        self.write(os.path.join(self.pull, "summary.json"), {"pulled_at_ct": "yesterday"})
        self.assertIn("observed unknown;", self.ok())

    def test_c10_default_now_still_shows_ages(self):
        self.assertIn(" h old)", self.ok(now=None))

    def test_now_with_offset(self):
        self.assertIn("(3.0 h old)", self.ok(now="2026-12-27T03:00:00-06:00"))


class Bounds(Case):
    def test_c11_more_than_50_is_truncated_with_total(self):
        self.catalog([recipe(1000 + i, f"Synth Bolt {i:02d}", "Tailoring", vendor(ZA)) for i in range(60)])
        out = self.ok()
        self.assertEqual(len(self.entries(out)), 50)
        self.assertIn("- truncated: showing 50 of 60", out)

    def test_c11_section_never_exceeds_16_kb(self):
        wide = "\u8a9e" * 5000
        self.catalog([recipe(1000 + i, f"{wide}{i}\n", "Tailoring", vendor(wide, npc=wide)) for i in range(60)])
        out = self.ok(zone=wide)
        self.assertLessEqual(len(out.encode("utf-8")), 16384)
        self.assertIn("- cut at 16 KB: showing ", out)
        self.assertTrue(all(len(ln) < 400 for ln in out.splitlines()))

    def test_deterministic(self):
        self.assertEqual(self.ok("--nearby", ZB), self.ok("--nearby", ZB))


class Windows(Case):
    def test_crlf_bom_files_and_trailing_separator(self):
        raw = ("\ufeff" + json.dumps(BASE_PROFS, indent=1)).replace("\n", "\r\n").encode("utf-8")
        self.write(os.path.join(self.pull, "synth-crafter", "professions.json"), None, raw)
        self.pull += os.sep
        out = self.ok()
        self.assertIn("Armory professions pull 2026-12-27,", out)
        self.assertIn("Synth Robe", out)
        self.assertNotIn("\r", out)

    def test_real_stdout_is_utf8_lf(self):
        argv = [sys.executable, "-B", SCRIPT, "--pull-dir", self.pull, "--roster", self.roster, "--catalog", self.cat,
                "--alt", "synth-crafter", "--faction", "Alliance", "--zone", ZA, "--now", "2026-12-27T08:00:00Z"]
        self.catalog(base_recipes() + [recipe(400, "Synth Caf\u00e9 Robe", "Tailoring", vendor(ZA))])
        proc = subprocess.run(argv, capture_output=True, timeout=60)
        self.assertEqual((proc.returncode, proc.stderr), (0, b""))
        self.assertNotIn(b"\r", proc.stdout)
        self.assertIn("Synth Caf\u00e9 Robe", proc.stdout.decode("utf-8"))


class Errors(Case):
    def assert_failed(self, *extra, **kw):
        code, out, err = self.run_cli(*extra, **kw)
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(len(err.splitlines()), 1, err)
        self.assertTrue(err.startswith(PREFIX), err)
        for word in (self.tmp, "synth", "crafter", "weaver", "Placeholder"):
            self.assertNotIn(word.lower(), err.lower())

    def test_c9_bad_alt_slugs_and_off_roster(self):
        for alt in ("synth-stranger", "synth/crafter", "synth\\crafter", "synth.crafter", "..", "Synth-crafter",
                    "synth--crafter", "-synth", "synth-crafter-", "", "synth crafter"):
            with self.subTest(alt=alt):
                self.assert_failed(alt=alt)

    def test_c9_bad_arguments(self):
        for kw, extra in (({"faction": "Neutral"}, ()), ({"faction": None}, ()), ({"alt": None}, ()), ({"now": "soon"}, ()),
                          ({"now": "2026-12-27T08:00:00"}, ()), ({}, ("--bogus",))):
            with self.subTest(kw=kw, extra=extra):
                self.assert_failed(*extra, **kw)

    def test_c9_missing_pull_folder(self):
        shutil.rmtree(self.pull)
        self.assert_failed()

    def test_c9_bad_catalog(self):
        for over in ({"format": "other"}, {"schema_version": 2}, {"schema_version": True}, {"pin": "nothex"},
                     {"recipes": {"a": 1}}):
            with self.subTest(over=over):
                doc = dict(format="questie-recipe-sources", schema_version=1, pin=PIN, recipes=[])
                doc.update(over)
                self.cat = self.write("recipe-sources.json", doc)
                self.assert_failed()
        for raw in (b"{not json", b"[]", b"\xff\xfe\x00"):
            self.cat = self.write("recipe-sources.json", None, raw)
            self.assert_failed()
        self.cat = os.path.join(self.tmp, "absent.json")
        self.assert_failed()

    def test_c9_unreadable_professions_or_summary(self):
        target = os.path.join(self.pull, "synth-crafter", "professions.json")
        for raw in (b"{oops", b"[1]", b'{"primaries": "abc"}', b'{"primaries": [{"profession": "Tailoring"}]}',
                    b'{"primaries": [{"profession": {"name": "Tailoring"}, "known_recipes": {"a": 1}}]}'):
            with self.subTest(raw=raw):
                self.write(target, None, raw)
                self.assert_failed()
        self.profs(BASE_PROFS)
        self.write(os.path.join(self.pull, "summary.json"), None, b"{oops")
        self.assert_failed()

    def test_c9_vendor_row_without_faction_key(self):
        # Review 1/2 High + Lead ruling: no "faction" key (the cache always writes null) exits 2, no traceback or path.
        row = vendor(ZA)
        del row["faction"]
        self.catalog(base_recipes() + [recipe(106, "Synth Sash", "Tailoring", row)])
        self.assert_failed(faction="Horde")
        code, _, err = self.run_cli()
        self.assertEqual(code, 2)
        self.assertEqual(err, PREFIX + ": catalog unreadable or wrong format\n")
        self.assertNotIn("Traceback", err)

    def test_c9_bad_roster(self):
        self.roster = self.write("roster.json", None, b'{"format": "x"}')
        self.assert_failed()

    def test_unexpected_error_is_one_fixed_line(self):
        # Malformed input the checks miss still exits 2 with one fixed line: no traceback, no path, no name.
        def boom(*_a, **_k):
            raise KeyError(os.path.join(self.tmp, "synth-crafter", "professions.json"))
        orig, vrr.render = vrr.render, boom
        self.addCleanup(setattr, vrr, "render", orig)
        self.assert_failed()

    def test_lone_surrogate_in_catalog_exits_2_without_traceback(self):
        raw = json.dumps(dict(format="questie-recipe-sources", schema_version=1, pin=PIN,
                              recipes=base_recipes() + [recipe(107, "Synth \ud800 Wrap", "Tailoring", vendor(ZA))]))
        self.cat = self.write("recipe-sources.json", None, raw.encode("ascii"))
        self.assert_failed()
        proc = subprocess.run([sys.executable, "-B", SCRIPT, "--pull-dir", self.pull, "--roster", self.roster, "--catalog",
                               self.cat, "--alt", "synth-crafter", "--faction", "Alliance", "--zone", ZA],
                              capture_output=True, timeout=60)
        self.assertEqual((proc.returncode, proc.stdout), (2, b""))
        self.assertEqual(lf_text(proc.stderr), PREFIX + ": unexpected malformed input\n")

    def test_real_stderr_check_accepts_windows_crlf(self):
        # Windows text-mode stderr writes CRLF; the one-line check must hold there too (CI unittest-windows).
        self.assertEqual(lf_text(b"vendor_recipes_report: FAILED: x\r\n"), "vendor_recipes_report: FAILED: x\n")
        self.assertEqual(lf_text(b"a\nb\n").count("\n"), 2)

    def test_c12_guarded_denial_is_one_line(self):
        folder = os.path.join(self.tmp, "secret-cache")
        os.makedirs(folder)
        self.cat = os.path.join(folder, "recipe-sources.json")
        shutil.copy(os.path.join(self.tmp, "recipe-sources.json"), self.cat)
        self.assert_failed()


class Scope(unittest.TestCase):
    def test_c1_c12_not_bundled_no_writes_no_network(self):
        with open(os.path.join(ROOT, "scripts", "build_pc_bundle.py"), encoding="utf-8") as fh:
            self.assertNotIn("vendor_recipes", fh.read())
        with open(SCRIPT, encoding="utf-8") as fh:
            source = fh.read()
        mods = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                mods |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                mods.add((node.module or "").split(".")[0])
            elif isinstance(node, ast.Constant):  # no write or append mode anywhere
                self.assertNotIn(node.value, ("w", "wb", "a", "ab", "w+", "r+", "rb+", "r+b"))
        self.assertEqual(mods - {"argparse", "json", "os", "re", "sys", "datetime", "zoneinfo", "waypoint"}, set())
        for word in ("gfs.replace", "mkstemp", "unlink", "makedirs", "os_open", "sqlite", "subprocess", "urllib", "socket"):
            self.assertNotIn(word, source)
        self.assertIn("@gfs.exits_2_on_denial(PREFIX)", source)


if __name__ == "__main__":
    unittest.main()
