"""KGD-vendor-recipes-report-v1 (LED-48, Ring 1 Coach, D-035, slice 2 of 2): scripts/vendor_recipes_report.py, the
read-only section CLI over slice 1's loaders and the core matcher. Synthetic names only; temp dirs; no network.

Run: cd tests && TMPDIR=/tmp python3 -B -m unittest -v test_vendor_recipes_report
"""
import ast, contextlib, importlib.util, io, json, os, shutil, subprocess, sys, tempfile, unittest, zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, ROOT, os.path.join(ROOT, "scripts")]
from waypoint import guarded_fs, questie_recipes, schema_check, tracked_items  # noqa: E402
import vendor_recipes_inputs as vri  # noqa: E402
try:
    import vendor_recipes_report as vrr  # noqa: E402
except ImportError:  # tests first
    vrr = None

SCRIPT = os.path.join(ROOT, "scripts", "vendor_recipes_report.py")
PREFIX = "vendor_recipes_report: FAILED: "
SLUG, DAY, PIN = "synth-crafter", "2026-12-27", questie_recipes.PIN
ZA, ZB, ZC = "Synthzone A", "Synthzone B", "Synthzone C"
NOW = "2026-12-27T08:00:00Z"
SRC = f"QuestieDB recipe-sources {PIN[:7]}"
TAIL = "; value: not ranked (endgame and AH value come later)"
ZONE_NOTE = "- zone unknown: the alt's current zone is unknown, so no vendor is near it"


def vendor(zone=ZA, faction="A", npc="Synthvendor", x=40.5, y=60.0):
    return {"npc_id": 9001, "npc": npc, "level": [30, 30], "zone": zone, "x": x, "y": y, "faction": faction}


def recipe(item_id, name, prof="Tailoring", *vendors):
    return {"item_id": item_id, "spell_id": None, "item": "Pattern: " + name, "recipe": name, "profession": prof,
            "vendors": list(vendors)}


def base():
    return [recipe(101, "Synth Robe", "Tailoring", vendor()), recipe(102, "Synth Gloves", "Tailoring", vendor(ZB, "AH")),
            recipe(103, "Synth Hood", "Tailoring", vendor(faction="H")), recipe(104, "Synth Cape", "Tailoring", vendor()),
            recipe(201, "Enchant Synth Bracer", "Enchanting", vendor(faction=None, x=None)),
            recipe(202, "Enchant Synth Boots", "Enchanting", vendor(faction="X")), recipe(203, "Enchant Synth Ring", "Enchanting")]


def prof(name, known=None, tiers=None):
    entry = {"profession": {"name": name, "id": 197}, "skill_points": 150}
    if known is not None:
        entry["known_recipes"] = [{"name": n, "id": i} for n, i in known]
    if tiers is not None:
        entry["tiers"] = tiers
    return entry


# Armory id 101 is Synth Robe's catalog item id: the join must follow the name (Synth Cape), not the id.
PROFS = {"primaries": [prof("Tailoring", tiers=[{"tier": {"name": "T"}, "known_recipes": [{"name": "Synth Cape", "id": 101}]}]),
                       prof("Enchanting", known=[])], "secondaries": None}


def summary(stamp="2026-12-27 01:00:00", **entry):
    doc = {"statuses": {"profile": 200, "professions": 200}, "professions": [], "owner": "owner", **entry}
    return {"pulled_at_ct": stamp, "guild": None, "characters": {SLUG: doc}}


def lf(raw):
    return raw.decode("utf-8").replace("\r\n", "\n")


@unittest.skipIf(vrr is None, "scripts/vendor_recipes_report.py not written yet")
class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vrr-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.pull = os.path.join(self.tmp, "raw", DAY)
        self.roster = self.put("roster.json", {"format": "waypoint-tracked-characters", "schema_version": 1,
                                               "owner": "Placeholder", "characters": [{"name": "Synth", "surname": "Crafter"},
                                                                                      {"name": "Synth", "surname": "Weaver"}]})
        self.put(os.path.join(self.pull, "summary.json"), summary())
        self.profs(PROFS)
        self.catalog(base())

    def put(self, rel, doc, raw=None):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(raw if raw is not None else json.dumps(doc).encode("utf-8"))
        return path

    def catalog(self, recipes, **over):
        doc = dict(format="questie-recipe-sources", schema_version=1, pin=PIN, recipes=recipes)
        self.cat = self.put("recipe-sources.json", {**doc, **over})

    def profs(self, doc):
        self.put(os.path.join(self.pull, SLUG, "professions.json"), doc)

    def argv(self, *extra, zone=ZA, alt=SLUG, faction="Alliance", now=NOW):
        argv = ["--pull-dir", self.pull, "--roster", self.roster, "--catalog", self.cat]
        for flag, value in (("--alt", alt), ("--faction", faction), ("--zone", zone), ("--now", now)):
            argv += [flag, value] if value is not None else []
        return argv + list(extra)

    def run_cli(self, *extra, **kw):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = vrr.main(self.argv(*extra, **kw))
        return code, out.getvalue(), err.getvalue()

    def ok(self, *extra, **kw):
        code, out, err = self.run_cli(*extra, **kw)
        self.assertEqual((code, err), (0, ""), err)
        self.assertLessEqual(len(out.encode("utf-8")), 16384)
        self.assertTrue(out.endswith("\n") and "\r" not in out)
        return out

    def assert_failed(self, message, *extra, **kw):
        code, out, err = self.run_cli(*extra, **kw)
        self.assertEqual((code, out), (2, ""), err)
        self.assertEqual(err, PREFIX + message + "\n") if message else self.assertTrue(err.startswith(PREFIX), err)
        self.assertEqual(err.count("\n"), 1, err)
        for word in (self.tmp, "synth", "crafter", "weaver", "placeholder", "traceback", "synthzone"):
            self.assertNotIn(word, err.lower())
        return err

    @staticmethod
    def entries(out):
        return [ln for ln in out.splitlines() if ln.startswith("- ") and ln.endswith(("current", "nearby", "]"))]


class Listing(Case):
    def test_b2_unknown_recipes_of_the_alts_faction_current_first(self):
        out = self.ok("--nearby", ZB)
        self.assertEqual(out.splitlines()[0], f"**Missing vendor recipes: {SLUG}** (Alliance, zone {ZA})")
        self.assertEqual(self.entries(out), [
            "- Enchant Synth Bracer (Enchanting), Synthvendor, Synthzone A, current [faction unknown]",
            "- Synth Robe (Tailoring), Synthvendor, Synthzone A (40.5, 60.0), current",
            "- Synth Gloves (Tailoring), Synthvendor, Synthzone B (40.5, 60.0), nearby"])
        self.assertNotIn("Synth Hood", out)  # Horde vendor
        self.assertNotIn("Synth Cape", out)  # known by name
        self.assertNotIn("Synth Gloves", self.ok())  # no --nearby: current zone only
        horde = self.ok("--nearby", ZB, faction="Horde")
        self.assertIn("Synth Hood", horde)
        self.assertIn("Synth Gloves", horde)  # AH is Neutral
        self.assertNotIn("Synth Robe", horde)

    def test_b3_join_follows_the_name_not_the_armory_id(self):
        self.assertIn("Synth Robe", self.ok())  # Armory id 101 == Synth Robe's item id, yet Robe is still missing
        self.profs({"primaries": [prof("Tailoring", known=[("  synth ROBE ", 104)]), prof("Enchanting", known=[])]})
        out = self.ok()
        self.assertNotIn("Synth Robe", out)
        self.assertIn("Synth Cape", out)  # id 104 alone never marks catalog item 104 known

    def test_empty_known_list_is_a_real_snapshot(self):
        self.profs({"primaries": [prof("Tailoring", known=[]), prof("Enchanting", known=[])]})
        out = self.ok()
        self.assertIn("Synth Cape", out)
        self.assertNotIn("unavailable", out)

    def test_b7_shared_name_with_a_vendorless_twin_is_listed_and_labelled(self):
        self.catalog(base() + [recipe(105, "  synth CAPE ", "Tailoring")])
        out = self.ok()
        self.assertIn("- Synth Cape (Tailoring), Synthvendor, Synthzone A (40.5, 60.0), current [name shared (uncertain)]",
                      out)
        self.assertNotIn("none missing", out)
        self.catalog(base() + [recipe(105, "Synth Cape", "Enchanting")])  # another profession: not shared
        self.assertNotIn("Synth Cape", self.ok())

    def test_b8_faction_mapping_label_from_the_row_and_left_out_count(self):
        for code, side in (("A", "Alliance"), ("AH", "Alliance"), ("AH", "Horde"), ("H", "Horde")):
            with self.subTest(code=code, side=side):
                self.catalog(base() + [recipe(107, "Synth Belt", "Tailoring", vendor(faction=code), vendor(faction=None))])
                rows = [r for r in self.entries(self.ok(faction=side)) if "Synth Belt" in r]
                self.assertEqual(rows, ["- Synth Belt (Tailoring), Synthvendor, Synthzone A (40.5, 60.0), current",
                                        "- Synth Belt (Tailoring), Synthvendor, Synthzone A (40.5, 60.0), current "
                                        "[faction unknown]"])
        out = self.ok(faction="Horde")
        self.assertIn("- left out 1 vendor rows with an unrecognized faction code", out)
        self.assertNotIn("Enchant Synth Boots", out)
        self.assertIn("Enchant Synth Bracer (Enchanting), Synthvendor, Synthzone A, current [faction unknown]", out)
        self.catalog(base()[:4])
        self.assertNotIn("left out", self.ok())

    def test_both_labels_on_one_row(self):
        self.catalog([recipe(1, "Synth Sash", "Tailoring", vendor(faction=None)), recipe(2, "Synth Sash", "Tailoring")])
        self.assertIn("current [faction unknown; name shared (uncertain)]", self.ok())


class Unknown(Case):
    def unavailable(self, out, reason):
        for p in ("Tailoring", "Enchanting"):
            self.assertIn(f"- {p}: known recipes unavailable ({reason}); not listed as missing", out)
        self.assertEqual(self.entries(out), [])
        self.assertNotIn("none missing", out)

    def test_b4_same_day_retry_failure_leaves_an_older_file_unread(self):
        for entry, reason in (({"statuses": {"profile": 200, "professions": 500}, "professions": None}, vri.FETCH_FAILED),
                              ({"professions": None}, vri.NOT_USABLE)):
            for zone in (ZA, ZC):
                with self.subTest(reason=reason, zone=zone):
                    self.put(os.path.join(self.pull, "summary.json"), summary("2026-12-27 01:30:00", **entry))
                    out = self.ok(zone=zone)
                    self.unavailable(out, reason)
                    sources = out.splitlines()[1]
                    self.assertIn(f"known recipes Armory professions pull {DAY}, not confirmed by the pull summary{TAIL}", sources)
                    self.assertNotRegex(sources, "observed|h old")
        self.assertTrue(os.path.isfile(os.path.join(self.pull, SLUG, "professions.json")))  # the older file remains

    def test_b4_other_unconfirmed_pulls(self):
        os.remove(os.path.join(self.pull, "summary.json"))
        self.unavailable(self.ok(), vri.NO_SUMMARY)
        self.put(os.path.join(self.pull, "summary.json"), summary(why="error"))
        self.unavailable(self.ok(), vri.NOT_PULLED)
        os.remove(os.path.join(self.pull, SLUG, "professions.json"))
        self.put(os.path.join(self.pull, "summary.json"), summary())
        self.unavailable(self.ok(zone=ZC), vri.FILE_MISSING)

    def test_b5_learned_with_every_list_missing(self):
        self.profs({"primaries": [prof("Tailoring", tiers=[{"tier": {"name": "T"}}, {"known_recipes": None}]),
                                  prof("Enchanting", known=[])], "secondaries": None})
        for zone in (ZA, ZC):
            out = self.ok(zone=zone)
            self.assertIn(f"- Tailoring: known recipes unavailable ({vri.NO_LIST}); not listed as missing", out)
            self.assertNotRegex(out, r"Enchanting: known|\(Tailoring\)|none missing")
            self.assertIn("observed 2026-12-27T07:00:00Z (1.0 h old)", out)  # a confirmed pull keeps its time

    def test_b6_not_learned(self):
        self.profs({"primaries": [], "secondaries": [prof("Enchanting", known=[])]})
        out = self.ok("--nearby", ZB)
        self.assertIn("- Tailoring: not learned", out)
        self.assertNotIn("(Tailoring)", out)
        self.assertIn("Enchant Synth Bracer", out)
        self.profs({"primaries": [prof("Tailoring", known=[])]})
        out = self.ok()
        self.assertIn("- Enchanting: not learned", out)
        self.assertNotIn("(Enchanting)", out)

    def test_none_missing_rule(self):  # Table Z: one closing line at most; Z3 counts every kept row (5; "X" dropped)
        out = self.ok(zone=ZC)
        self.assertTrue(out.endswith("\n- no vendor in the given zones; 5 catalog rows are elsewhere "
                                     "(possible zone-name mismatch)\n"), out)
        self.assertNotIn("none missing", out)
        self.profs({"primaries": [], "secondaries": []})  # nothing learned: never "none missing"
        out = self.ok()
        self.assertNotRegex(out, "none missing|catalog rows are elsewhere")
        self.assertIn("- Tailoring: not learned\n- Enchanting: not learned", out)

    def test_b9_zone_missing_or_blank(self):
        for zone in (None, "", "   "):
            with self.subTest(zone=zone):
                out = self.ok("--nearby", ZB, zone=zone)
                self.assertIn("(Alliance, zone unknown)", out.splitlines()[0])
                self.assertIn(ZONE_NOTE, out)
                self.assertEqual(self.entries(out), [])
                self.assertNotRegex(out, "none missing|catalog rows are elsewhere")

    def test_blank_nearby_is_ignored(self):
        self.assertEqual(self.ok("--nearby", "  ", "--nearby", ZB), self.ok("--nearby", ZB))


Z3 = "- no vendor in the given zones; {} catalog rows are elsewhere (possible zone-name mismatch)"
NONE = "- none missing nearby"
KNOWS_CAPE = {"primaries": [prof("Tailoring", known=[("Synth Cape", 1)]), prof("Enchanting", known=[])]}


class TableZ(Case):  # B17: first matching row wins, at most one closing line prints
    def closing(self, *extra, **kw):
        out = self.ok(*extra, **kw)
        return [ln for ln in out.splitlines() if ln == NONE or "catalog rows are elsewhere" in ln]

    def test_b17_a_b_c_no_kept_row_in_the_given_zones(self):
        self.assertEqual(self.closing("--nearby", ZC, zone=ZC), [Z3.format(5)])  # (a): every kept row, any faction
        self.profs({"primaries": [prof("Tailoring", tiers=[{"known_recipes": None}]), prof("Enchanting", known=[])]})
        self.assertEqual(self.closing(zone=ZC), [Z3.format(5)])  # (c) with a profession unavailable
        self.profs({"primaries": []})
        self.assertEqual(self.closing(zone=ZC), [Z3.format(5)])  # (c) with nothing learned
        self.catalog([])
        self.assertEqual(self.closing(), [Z3.format(0)])  # (b)

    def test_b17_d_e_f_i_in_zone_row_not_listed_prints_none_missing(self):
        elsewhere = recipe(2, "Enchant Synth Boots", "Enchanting", vendor(ZC))  # a learned profession's row
        self.profs(KNOWS_CAPE)
        for case, row, extra in (("d known", recipe(1, "Synth Cape", "Tailoring", vendor()), ()),
                                 ("e other faction", recipe(3, "Synth Hood", "Tailoring", vendor(faction="H")), ()),
                                 ("i nearby known", recipe(1, "Synth Cape", "Tailoring", vendor(ZB)), ("--nearby", ZB))):
            with self.subTest(case):
                self.catalog([row, elsewhere])
                self.assertEqual(self.closing(*extra), [NONE])
        self.profs({"primaries": [prof("Enchanting", known=[])]})  # (f): the in-zone row is Tailoring, not learned
        self.catalog([recipe(1, "Synth Cape", "Tailoring", vendor()), elsewhere])
        self.assertEqual(self.closing(), [NONE])

    def test_b17_g_j_neither(self):
        self.profs({"primaries": [prof("Tailoring", tiers=[{"known_recipes": None}]), prof("Enchanting", known=[])]})
        self.catalog([recipe(1, "Synth Cape", "Tailoring", vendor()), recipe(2, "Synth Robe", "Tailoring", vendor(ZC))])
        self.assertEqual(self.closing(), [])  # (g) unavailable profession
        self.profs(PROFS)
        self.catalog(base())
        self.assertEqual(self.closing("--nearby", ZB), [])  # (j) entries listed
        self.catalog([recipe(1000 + i, f"Synth Bolt {i:02d}", "Tailoring", vendor()) for i in range(60)])
        self.assertEqual(self.closing(), [])  # (j) with the truncated line

    def test_b17_h_zone_case_and_outer_spaces(self):
        for rows, profs in ((base(), PROFS), ([recipe(1, "Synth Cape", "Tailoring", vendor()),
                                              recipe(2, "Synth Robe", "Tailoring", vendor(ZC))], KNOWS_CAPE)):
            self.catalog(rows)
            self.profs(profs)
            typed = self.ok("--nearby", "  SYNTHZONE b ", zone="  sYnThZoNe a  ").splitlines()
            self.assertEqual(typed[1:], self.ok("--nearby", ZB).splitlines()[1:])  # the head echoes --zone as typed


class Provenance(Case):
    def sources(self, **kw):
        return self.ok(**kw).splitlines()[1]

    def test_b10_sources_line_exact(self):
        self.assertEqual(self.sources(), f"Sources: catalog {SRC}, pinned 2026-12-10 (17.3 d old); known recipes Armory "
                                         f"professions pull {DAY}, observed 2026-12-27T07:00:00Z (1.0 h old){TAIL}")

    def test_b10_now_with_an_offset(self):
        self.assertEqual(self.sources(now="2026-12-27T03:00:00-06:00"),
                         f"Sources: catalog {SRC}, pinned 2026-12-10 (17.4 d old); known recipes Armory professions pull "
                         f"{DAY}, observed 2026-12-27T07:00:00Z (2.0 h old){TAIL}")

    def test_b10_stamp_later_than_now_has_no_negative_age(self):
        line = self.sources(now="2026-12-27T06:30:00+00:00")
        self.assertIn("pinned 2026-12-10 (17.3 d old)", line)
        self.assertIn("observed 2026-12-27T07:00:00Z (age unknown: after --now);", line)
        line = self.sources(now="2026-12-01T00:00:00Z")
        self.assertIn("pinned 2026-12-10 (age unknown: after --now);", line)
        self.assertNotRegex(line, r"\(-|d old|h old")
        self.assertIn("(0.0 h old)", self.sources(now="2026-12-27T07:00:00Z"))

    def test_b10_file_time_changes_nothing(self):
        first = self.ok()
        for path in (self.cat, os.path.join(self.pull, "summary.json"), os.path.join(self.pull, SLUG, "professions.json")):
            os.utime(path, (978307200, 978307200))  # 2001
        self.assertEqual(self.ok(), first)

    def test_default_now_is_the_clock(self):
        self.assertRegex(self.sources(now=None), r"pinned 2026-12-10 \(([0-9]+\.[0-9] d old|age unknown: after --now)\);")


class Bounds(Case):
    def test_b11_more_than_50_is_truncated_with_the_total(self):
        self.catalog([recipe(1000 + i, f"Synth Bolt {i:02d}", "Tailoring", vendor()) for i in range(60)])
        out = self.ok()
        self.assertEqual(len(self.entries(out)), 50)
        self.assertIn("- truncated: showing 50 of 60", out)

    def test_b11_long_names_stay_under_16_kb_with_the_cut_line(self):
        wide = "\u8a9e" * 5000
        self.catalog([recipe(1000 + i, f"{wide}{i}\n\x1b\ud800", "Tailoring", vendor(wide, npc=wide)) for i in range(60)])
        out = self.ok(zone=wide)
        self.assertLessEqual(len(out.encode("utf-8")), 16384)
        self.assertRegex(out, r"\n- cut at 16 KB: showing [0-9]+ of 50 listed\n- truncated: showing 50 of 60\n$")
        self.assertTrue(all(len(ln) < 400 and ln.isprintable() for ln in out.splitlines()))

    def test_deterministic(self):
        self.assertEqual(self.ok("--nearby", ZB), self.ok("--nearby", ZB))


class Errors(Case):
    def test_b12_bad_or_blank_arguments(self):
        bad = "bad or missing argument value"
        for kw, extra in (({"alt": None}, ()), ({"faction": None}, ()), ({"faction": "Neutral"}, ()), ({}, ("--bogus",)),
                          ({}, ("--zon", ZA)), ({"alt": ""}, ()), ({"alt": "  "}, ()), ({"now": ""}, ()), ({"now": " "}, ()),
                          ({}, ("--pull-dir", "")), ({}, ("--catalog", " ")), ({}, ("--roster", ""))):
            with self.subTest(kw=kw, extra=extra):
                self.assert_failed(bad, *extra, **kw)
        for extra in (("--all-recipes",), ("--all-rec",), ("--near", ZB), ("--fac", "Alliance"), ("--pull", self.pull)):
            with self.subTest(b18=extra):  # B18: no --all-recipes (D2); no abbreviated flag
                self.assert_failed(bad, *extra)
        for now in ("soon", "2026-12-27T08:00:00", "2026-12-27", "0001-01-01T00:00:00+05:00"):
            with self.subTest(now=now):
                self.assert_failed("--now is not a timezone-aware ISO-8601 time", now=now)

    def test_b12_slug_and_roster_refused_before_reads(self):
        cases = [(alt, vri.BAD_SLUG) for alt in ("synth/crafter", "synth\\crafter", "synth.crafter", "..", "Synth-crafter",
                                                  "synth--crafter", "synth-crafter-", "synth crafter")]
        cases += [("synth-stranger", "--alt is not one of the owner's alts on the roster")]
        with mock.patch.object(vri, "load_pull", side_effect=AssertionError("pull read")), \
                mock.patch.object(vri, "load_catalog", side_effect=AssertionError("catalog read")):
            for alt, message in cases:
                with self.subTest(alt=alt):
                    self.assert_failed(message, alt=alt)
            for raw in (b'{"format": "x"}', b"{oops", json.dumps({"format": "waypoint-tracked-characters", "schema_version": 1,
                        "characters": [{"name": "Synth", "surname": "Crafter"}] * 2}).encode()):
                self.roster = self.put("roster.json", None, raw)
                self.assert_failed("roster unreadable or invalid")
            self.roster = os.path.join(self.tmp, "absent.json")
            self.assert_failed("roster unreadable or invalid")

    def test_b12_each_slice_1_input_error(self):
        self.catalog(base(), pin="0" * 40)
        self.assert_failed(vri.BAD_PIN)
        self.cat = self.put("recipe-sources.json", None, b"{not json")
        self.assert_failed(vri.BAD_CATALOG)
        self.catalog(base())
        self.put(os.path.join(self.pull, SLUG, "professions.json"), None, b'{"primaries": "x"}')
        self.assert_failed(vri.BAD_PROFESSIONS)
        self.put(os.path.join(self.pull, "summary.json"), None, b"[1]")
        self.assert_failed(vri.BAD_SUMMARY)
        shutil.rmtree(self.pull)
        self.assert_failed(vri.BAD_FOLDER)

    def test_b12_unexpected_exception_is_one_fixed_line(self):
        with mock.patch.object(vrr, "render", side_effect=KeyError(os.path.join(self.tmp, SLUG, "Synth Crafter"))):
            self.assert_failed("unexpected error")
        with mock.patch.object(vrr.vr, "missing_vendor_recipes", side_effect=ValueError("synthzone a")):
            self.assert_failed("unexpected error")

    def test_help_exits_0(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            vrr.main(["--help"])
        self.assertEqual(cm.exception.code, 0)


class Fake:
    def __init__(self, fail, buffered, take=lambda n: n):  # take: the count write() returns for n units offered
        self.fail, self.closed, self.data, self.take = None if buffered else fail, False, [], take
        if buffered:
            self.buffer = Fake(fail, False, take)

    def write(self, data):
        if self.fail == "write":
            raise BrokenPipeError(32, "Broken pipe")
        n = self.take(len(data))
        self.data.append(data[:n if type(n) is int else 0])  # a float count reaches emit's check, not a TypeError here
        return n

    def flush(self):
        if self.fail == "flush":
            raise OSError(28, "No space left on device")

    def close(self):
        self.closed = True


class Write(Case):
    def test_b13_in_process_write_or_flush_raises_or_write_takes_zero_none_or_too_many(self):
        for fail, take in (("write", int), ("flush", int), ("zero", lambda n: 0), ("none", lambda n: None), ("over", lambda n: n + 1),
                           ("float", float), ("bool", bool)):
            for buffered in (False, True):
                with self.subTest(fail=fail, buffered=buffered):
                    out, err = Fake(fail, buffered, take), io.StringIO()
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = vrr.main(self.argv())
                    self.assertEqual(code, 2)
                    self.assertEqual(err.getvalue(), PREFIX + "could not write the section\n")
                    self.assertTrue(out.closed)

    def test_b13_closed_or_absent_stdout(self):
        closed, err = io.StringIO(), io.StringIO()
        closed.close()
        for out in (closed, None):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(vrr.main(self.argv()), 2)
        self.assertEqual(err.getvalue(), (PREFIX + "could not write the section\n") * 2)

    def test_closed_broken_or_absent_stderr_still_exits_2(self):
        closed, codex = io.StringIO(), self.put(os.path.join(".codex", "recipe-sources.json"), {})
        closed.close()
        for err in (closed, Fake("write", False), Fake("flush", False), None):  # a refusal, an unwritable section, a denial
            for out, extra in ((io.StringIO(), ("--alt", "Bad")), (Fake("write", False), ()),
                               (io.StringIO(), ("--catalog", codex))):
                with self.subTest(err=err, extra=extra), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(vrr.main(self.argv(*extra)), 2)
                    self.assertIsNone(sys.stderr)  # dropped, so the interpreter's exit flush skips it (else exit 120)
                    self.assertEqual(getattr(out, "getvalue", str)(), "")  # never falls back to stdout

    def test_partial_writes_are_retried_until_the_whole_section_is_written(self):
        for buffered, want in ((False, self.ok()), (True, self.ok().encode("utf-8"))):
            out = Fake(None, buffered, lambda n: min(n, 7))
            with contextlib.redirect_stdout(out):
                self.assertEqual(vrr.main(self.argv()), 0)
            self.assertEqual((b"" if buffered else "").join(out.buffer.data if buffered else out.data), want)

    def test_buffered_stdout_gets_utf8_bytes(self):
        out = Fake(None, True)
        with contextlib.redirect_stdout(out):
            self.assertEqual(vrr.main(self.argv()), 0)
        self.assertEqual(out.data, [])
        self.assertEqual(b"".join(out.buffer.data).decode("utf-8"), self.ok())

    def spawn(self, stdout, stderr=subprocess.PIPE, *extra):
        return subprocess.run([sys.executable, "-B", SCRIPT] + self.argv(*extra), stdout=stdout, stderr=stderr, timeout=60)

    @unittest.skipIf(os.name != "posix", "POSIX pipe semantics")
    def test_b13_subprocess_stdout_or_stderr_pipe_with_closed_reader(self):
        # small: the bytes sit in stdout's buffer and fail at flush (an unclosed stdout would then exit 120 at the
        # interpreter's exit flush); large: more than the buffer, so they fail in write
        for rows in (base(), [recipe(1000 + i, f"Synth Bolt {i:02d} " + "x" * 70, "Tailoring", vendor()) for i in range(60)]):
            self.catalog(rows)
            r, w = os.pipe()
            os.close(r)  # closed before the child starts: its first write gets EPIPE
            try:
                proc, both, refused = self.spawn(w), self.spawn(w, w), self.spawn(subprocess.PIPE, w, "--alt", "Bad")
            finally:
                os.close(w)
            with self.subTest(rows=len(rows)):  # both, refused: the failure line cannot be written, still exit 2
                self.assertEqual([proc.returncode, both.returncode, refused.returncode, refused.stdout], [2, 2, 2, b""])
                self.assertEqual(lf(proc.stderr), PREFIX + "could not write the section\n")

    def test_real_stdout_is_utf8_lf(self):
        self.catalog(base() + [recipe(400, "Synth Caf\u00e9 Robe", "Tailoring", vendor())])
        proc = self.spawn(subprocess.PIPE)
        self.assertEqual((proc.returncode, proc.stderr), (0, b""))  # equal to ok() below: so no CR either
        self.assertIn("Synth Caf\u00e9 Robe", proc.stdout.decode("utf-8"))
        self.assertEqual(proc.stdout.decode("utf-8"), self.ok())

    def test_trailing_separator_on_pull_dir(self):
        self.pull += os.sep
        self.assertIn(f"Armory professions pull {DAY},", self.ok())


class Guards(Case):
    def test_b14_slug_rule_matches_blizzard_pull(self):
        spec = importlib.util.spec_from_file_location("bp_vrr", os.path.join(ROOT, "scripts", "blizzard_pull.py"))
        bp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bp)
        for name, surname in (("Synth", "Crafter"), ("SYNTH", "weaver"), ("Sy'nth", "Al-t"), ("Zy", "Q2"), ("\u00c9va", "Synth")):
            self.assertEqual(vrr.slug(name, surname), bp.slug_of(name, surname))

    def test_b15_no_file_opened_here_main_decorated_not_bundled(self):
        with open(SCRIPT, encoding="utf-8") as fh:
            text = fh.read()
        tree = ast.parse(text)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertFalse({"open", "exec", "eval", "compile", "__import__"} & names)
        self.assertFalse({"open", "os_open", "makedirs", "mkstemp", "replace", "unlink", "load", "loads"} & attrs)
        self.assertNotIn("unmatched_zone_count", attrs)  # Table Z3 never reads the core's filtered count (D1)
        self.assertLessEqual(mods, {"__future__", "argparse", "os", "sys", "datetime", "waypoint", "vendor_recipes_inputs"})
        main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
        self.assertEqual([ast.unparse(d) for d in main.decorator_list], ["gfs.exits_2_on_denial(PREFIX)"])
        self.assertTrue(hasattr(vrr.main, "__wrapped__"))
        from test_no_raw_fs import lint_source
        self.assertEqual(dict(lint_source(text, "scripts/vendor_recipes_report.py")), {})
        with open(os.path.join(ROOT, "scripts", "build_pc_bundle.py"), encoding="utf-8") as fh:
            self.assertNotIn("vendor_recipes", fh.read())
        with zipfile.ZipFile(os.path.join(ROOT, "dist-pc", "waypoint-pc.zip")) as zf:
            self.assertFalse([n for n in zf.namelist() if "vendor_recipes" in n])

    def test_b15_reads_only_through_the_loaders(self):
        seen, real = [], guarded_fs.open
        with mock.patch.object(guarded_fs, "open", lambda p, *a, **k: seen.append(os.fspath(p)) or real(p, *a, **k)):
            self.ok()
        norm = lambda p: os.path.normcase(os.path.normpath(p))  # noqa: E731 - Windows joins "contract\v1/x.json"
        schema = norm(os.path.join(schema_check.CONTRACT_DIR, tracked_items.CHARACTERS_SCHEMA))  # load_characters' check
        seen = [norm(p) for p in seen]
        self.assertEqual(seen.count(schema), 1)  # the filter below really matched the schema read
        self.assertEqual(sorted(p for p in seen if p != schema), sorted(map(norm, [self.roster, self.cat, os.path.join(
            self.pull, "summary.json"), os.path.join(self.pull, SLUG, "professions.json")])))

    def test_b15_credential_path_denial_is_one_line(self):
        self.cat = self.put(os.path.join(".codex", "recipe-sources.json"), {})
        err = self.assert_failed(None)
        self.assertIn("CREDENTIAL_PATH_DENIED", err)  # the landed refusal: rule named, path never printed
