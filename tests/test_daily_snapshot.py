"""Offline tests for waypoint.daily_snapshot (T-002 item 1). No PC, no network, no live DB."""
import io, json, os, shutil, sys, tempfile, unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from waypoint import daily_snapshot as ds  # noqa: E402
from waypoint import lua_sv, schema_check, sv_characters  # noqa: E402
import test_tracked_characters_hygiene as hyg  # noqa: E402

setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the fixture saves' roster

FIX = os.path.join(HERE, "fixtures", "daily_snapshot")
FIXED_MTIME = 1795424940  # 2026-11-23 03:09 CT


def fixture_copy(name, tmp):
    """Copy a fixture input to tmp and pin mtimes (git checkout changes them)."""
    dst = os.path.join(tmp, name)
    shutil.copytree(os.path.join(FIX, name), dst, ignore=shutil.ignore_patterns("expected.json"))
    for f in os.listdir(os.path.join(dst, "SavedVariables")):
        os.utime(os.path.join(dst, "SavedVariables", f), (FIXED_MTIME, FIXED_MTIME))
    return dst


ENV_KEYS = ("WAYPOINT_AH_PRICES", "WAYPOINT_SNAPSHOT_DIR", "WAYPOINT_SV_DIR")


def run(*args, env=None):
    """Run the CLI with the WAYPOINT_* variables cleared (plus `env`), so a
    developer's shell cannot change results. Without --out/--history, history is
    a fresh empty folder (removed afterwards), never the live snapshots/."""
    from unittest import mock
    with tempfile.TemporaryDirectory() as hist, mock.patch.dict(os.environ):
        for key in ENV_KEYS:
            os.environ.pop(key, None)
        os.environ.update(env or {})
        if "--out" not in args and "--history" not in args:
            args = args + ("--history", hist)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = ds.main(list(args))
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.out = os.path.join(self.tmp, "snapshots")
        os.makedirs(self.out)  # the history folder (default --out) must exist

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def snap(self, name):
        os.makedirs(self.out, exist_ok=True)
        code, _, err = run("--date", "2026-11-23", "--input", fixture_copy(name, self.tmp), "--out", self.out)
        self.assertEqual(code, 0, err)
        with open(os.path.join(self.out, "2026-11-23.json"), encoding="utf-8") as fh:
            return fh.read()


class ExpectedOutputs(Base):
    def test_full_matches_expected(self):
        with open(os.path.join(FIX, "full", "expected.json"), encoding="utf-8") as fh:
            self.assertEqual(self.snap("full"), fh.read())

    def test_polestar_only_matches_expected(self):
        with open(os.path.join(FIX, "polestar_only", "expected.json"), encoding="utf-8") as fh:
            self.assertEqual(self.snap("polestar_only"), fh.read())

    def test_full_hand_checked_values(self):
        doc = json.loads(self.snap("full"))
        by = {c["slug"]: c for c in doc["characters"]}
        # config/tracked_characters.json (WAYPOINT.md roster): Quillmere (deleted) and Tavrin are not tracked
        self.assertEqual(list(by), ["arbrook-rosandale", "arbrook-selorbrook", "arbrook-rosanbrook",
                                    "arbrook-garanley", "arbrook-norordale"])
        rs = by["arbrook-rosandale"]
        self.assertEqual((rs["level"], rs["gold_copper"], rs["xp"], rs["played_seconds"]), (47, 268426, 17898, 688707))
        self.assertEqual([rs["supply_factions"]["2586"][k] for k in ("level_name", "value", "lo", "hi")], ["Neutral", 2650, 0, 3000])
        self.assertEqual(len(rs["gear"]), 19)
        self.assertEqual(rs["gear"][0], {"slot": "Head", "slot_id": 1, "item_id": 275010, "name": "Strongly Scented Hood"})
        self.assertIn({"name": "Leatherworking", "skill": 197, "max": 225}, rs["professions"])
        self.assertEqual(rs["last_seen_ct"], "2026-11-22 20:45 CT")
        self.assertIsNone(rs["ilvl"]); self.assertIn("ilvl", rs["missing"])
        self.assertIsNone(rs["lockouts"]); self.assertIn("lockouts", rs["missing"])
        sm = by["arbrook-selorbrook"]  # Polestar's 23:42 save beats Mastercraft's 23:40 one
        self.assertEqual((sm["level"], sm["gold_copper"], sm["xp"], sm["xp_max"]), (9, 1165, 393, 6500))
        self.assertEqual(sm["played_seconds"], 6229)
        self.assertEqual(by["arbrook-rosanbrook"]["professions"], [])
        of = by["arbrook-norordale"]
        self.assertEqual((of["level"], of["gold_copper"], of["class"], of["sources"]), (2, 12, "Paladin", ["Mastercraft"]))
        gf = by["arbrook-garanley"]  # in the roster, saved by neither addon in this fixture
        self.assertEqual((gf["level"], gf["display_name"], gf["sources"]), (None, None, []))
        self.assertEqual(doc["warnings"], [{"section": "characters", "code": "tracked_character_not_found",
                                            "text": "Arbrook Garanley is in the tracked-characters config but neither "
                                                    "Mastercraft nor Polestar saved it (not logged in with the addons "
                                                    "yet, or the name differs)."}])
        self.assertEqual(doc["tracked_characters_config"]["characters"],
                         ["Arbrook Rosandale", "Arbrook Selorbrook", "Arbrook Rosanbrook", "Arbrook Garanley", "Arbrook Norordale"])
        self.assertNotIn("Quillmere", json.dumps(doc)); self.assertNotIn("Tavrin", json.dumps(doc))
        self.assertNotIn("Player-0000", json.dumps(doc))  # GUIDs never leave the parser

    def test_display_name_from_saves(self):
        by = {c["slug"]: c for c in json.loads(self.snap("full"))["characters"]}
        self.assertEqual([c["display_name"] for c in by.values()],
                         ["Arbrook Rosandale", "Arbrook Selorbrook", "Arbrook Rosanbrook", None, "Arbrook Norordale"])
        self.assertEqual(by["arbrook-rosandale"]["name"], "Arbrook")  # name stays the first name
        shutil.rmtree(self.tmp); os.makedirs(self.tmp)
        sm = json.loads(self.snap("polestar_only"))["characters"][1]
        self.assertIsNone(sm["display_name"]); self.assertIn("display_name", sm["missing"])

    def test_display_name_sources(self):
        """Behaviour through build_characters on saved-file text: Polestar's full
        name first, else Mastercraft's (name + surname, or an older full `name`)."""
        mc = lua_sv.parse_text('''MastercraftDB = { ["chars"] = {
            ["G-1"] = { ["name"] = "Arbrook Rosanbrook", ["updated"] = 5 },
            ["G-2"] = { ["name"] = "Arbrook", ["surname"] = "Rosandale", ["updated"] = 5 },
        } }''')
        ps = lua_sv.parse_text('''PolestarDB = { ["alts"] = { ["chars"] = {
            ["Arbrook Quillmere"] = { ["name"] = "Arbrook Quillmere", ["seen"] = 5 },
            ["Arbrook Rosandale"] = { ["name"] = "Arbrook", ["seen"] = 4 },
        } } }''')
        rows = sv_characters.build_characters({"Mastercraft": mc, "Polestar": ps}, ds._BundledCompanion.slug_of, writs=[],
                                              characters=(("Arbrook", "Rosandale"), ("Arbrook", "Selorbrook"),
                                                          ("Arbrook", "Rosanbrook"), ("Arbrook", "Quillmere")))
        self.assertEqual({r["slug"]: r["display_name"] for r in rows},
                         {"arbrook-rosandale": "Arbrook Rosandale", "arbrook-selorbrook": None,
                          "arbrook-rosanbrook": "Arbrook Rosanbrook", "arbrook-quillmere": "Arbrook Quillmere"})

    def test_writs_held_from_mastercraft_inventory(self):
        """Review #5: writ items held come from MastercraftDB.inv (bags/bank/mail counts)."""
        by = {c["slug"]: c for c in json.loads(self.snap("full"))["characters"]}
        rs = by["arbrook-rosandale"]["writs"]
        self.assertEqual([(h["writ_id"], h["bags"], h["bank"], h["mail"], h["total"]) for h in rs["held"]],
                         [(264038, 0, 2, 0, 2), (264039, 1, 0, 0, 1)])  # leather/iron in bags are not writs
        self.assertEqual((rs["bags_scanned_ct"], rs["bank_scanned_ct"], rs["mail_scanned_ct"], rs["note"]),
                         ("2026-11-22 20:40 CT", "2026-11-22 19:09 CT", "2026-11-22 19:02 CT", None))
        sm = by["arbrook-selorbrook"]["writs"]
        self.assertEqual((sm["held"], sm["bank_scanned_ct"]), ([], None))
        self.assertIn("bank", sm["note"])
        for slug, why in (("arbrook-rosanbrook", "No Mastercraft bag scan"), ("arbrook-garanley", "Character not in Mastercraft")):
            self.assertIsNone(by[slug]["writs"]); self.assertIn(why, by[slug]["missing"]["writs"])
        self.assertNotIn("T-002 item 2", json.dumps(by))  # the stale note is gone

    def test_bad_inventory_scan_is_a_field_warning(self):
        inp = fixture_copy("full", self.tmp)
        path = os.path.join(inp, "SavedVariables", "Mastercraft.lua")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text.replace("[264039] = 1,", '[264039] = "one",'))
        code, out, err = run("--date", "2026-11-23", "--input", inp, "--stdout")
        self.assertEqual(code, 0, err)
        rs = json.loads(out)["characters"][0]
        self.assertIsNone(rs["writs"]); self.assertIn("inventory scan unreadable", rs["missing"]["writs"])
        self.assertIsNotNone(rs["gear"])

    def test_every_null_has_a_reason(self):
        for name in ("full", "polestar_only"):
            doc = json.loads(self.snap(name))
            self.assertEqual(sv_characters.check_missing_reasons(doc["characters"]), [])
            shutil.rmtree(self.tmp); os.makedirs(self.tmp)

    def test_polestar_only_professions_have_no_max(self):
        rs = json.loads(self.snap("polestar_only"))["characters"][0]
        self.assertTrue(all(p["max"] is None for p in rs["professions"]))
        self.assertIn("professions.max", rs["missing"])


class RealGearShape(Base):
    """Mastercraft gear as Waypoint saw it on the owner's PC (23 Nov 2026): GUID keys,
    positional nil slots then [10]/[15] keys, |cnIQn: links. A bad scan nulls gear only."""

    def test_matches_expected(self):
        with open(os.path.join(FIX, "gear_real_shape", "expected.json"), encoding="utf-8") as fh:
            self.assertEqual(self.snap("gear_real_shape"), fh.read())

    def test_values(self):
        by = {c["slug"]: c for c in json.loads(self.snap("gear_real_shape"))["characters"]}
        self.assertEqual(by["arbrook-selorbrook"]["gear"], [
            {"slot": "Shirt", "slot_id": 4, "item_id": 53, "name": "Neophyte's Shirt"},
            {"slot": "Hands", "slot_id": 10, "item_id": 2400, "name": "Test Gloves"},
            {"slot": "Back", "slot_id": 15, "item_id": 2401, "name": "Test Cloak"},
        ])
        rw = by["arbrook-rosanbrook"]
        self.assertIsNone(rw["gear"])
        self.assertTrue(rw["missing"]["gear"].startswith("Gear scan unreadable"))
        self.assertEqual(rw["level"], 1)  # the rest of the character survives

    def test_nil_positions_are_not_entries(self):
        self.assertEqual(lua_sv.parse_text('X = { nil, -- [1]\n nil, -- [2]\n "a", -- [3]\n [10] = "b", ["k"] = nil }'),
                         {"X": {3: "a", 10: "b"}})
        self.assertEqual(lua_sv.parse_text("X = { 1, nil, 3 }"), {"X": {1: 1, 3: 3}})


class Failures(Base):
    def test_malformed_fails_loudly_and_writes_nothing(self):
        code, _, err = run("--date", "2026-11-23", "--input", fixture_copy("malformed", self.tmp), "--out", self.out)
        self.assertEqual(code, 2)
        self.assertIn("FAILED", err)
        self.assertFalse(os.path.exists(os.path.join(self.out, "2026-11-23.json")))

    def test_missing_input_is_offline(self):
        code, out, _ = run("--date", "2026-11-23", "--input", os.path.join(self.tmp, "nope"), "--stdout")
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertEqual((doc["pc_status"], doc["sections"]["characters"], doc["characters"]), ("offline", "offline", []))

    def test_empty_input_is_no_data(self):
        empty = os.path.join(self.tmp, "acct"); os.makedirs(empty)
        doc = json.loads(run("--date", "2026-11-23", "--input", empty, "--stdout")[1])
        self.assertEqual(doc["pc_status"], "no_data")

    def test_bad_shape_fails(self):
        d = fixture_copy("polestar_only", self.tmp)
        p = os.path.join(d, "SavedVariables", "Polestar.lua")
        with open(p, encoding="utf-8") as fh:
            text = fh.read().replace('["level"] = 47', '["level"] = "forty-seven"')
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        code, _, err = run("--date", "2026-11-23", "--input", d, "--out", self.out)
        self.assertEqual(code, 2); self.assertIn("level", err)

    def test_bad_date_rejected(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            ds.main(["--date", "23/11/2026", "--stdout"])


class Idempotent(Base):
    def test_second_run_unchanged(self):
        inp = fixture_copy("full", self.tmp)
        args = ("--date", "2026-11-23", "--input", inp, "--out", self.out)
        self.assertIn("written", run(*args)[1])
        path = os.path.join(self.out, "2026-11-23.json")
        with open(path, "rb") as fh:
            first = fh.read()
        self.assertIn("unchanged", run(*args)[1])
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(), first)
        self.assertEqual(os.listdir(self.out), ["2026-11-23.json"])  # no temp files left


class Schema(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(FIX, "full", "expected.json"), encoding="utf-8") as fh:
            self.doc = json.load(fh)

    def test_expected_is_valid(self):
        schema_check.validate_or_raise(self.doc, ds.SCHEMA)

    def test_rejects_bad_values(self):
        for mutate in (
            lambda d: d.__setitem__("schema_version", 1),
            lambda d: d.__setitem__("schema_version", 2),
            lambda d: d.__setitem__("schema_version", 3),
            lambda d: d.__setitem__("schema_version", 4),
            lambda d: d["characters"][0].__setitem__("level", 0),
            lambda d: d["characters"][0].__setitem__("invented", 1),
            lambda d: d.__setitem__("pc_status", "maybe"),
            lambda d: d["characters"][0].__delitem__("missing"),
        ):
            doc = json.loads(json.dumps(self.doc)); mutate(doc)
            with self.assertRaises(schema_check.SchemaError):
                schema_check.validate_or_raise(doc, ds.SCHEMA)


class Environment(Base):
    def test_waypoint_env_does_not_leak_into_tests(self):
        """Review #14: a developer's WAYPOINT_AH_PRICES must not change test results."""
        inp = fixture_copy("full", self.tmp)
        prices = os.path.join(FIX, "prices", "us-111-2026-11-23.json")
        code, out, _ = run("--date", "2026-11-23", "--input", inp, "--stdout")
        self.assertEqual(json.loads(out)["ah_writs"]["ah_status"], "unavailable")
        os.environ["WAYPOINT_AH_PRICES"] = prices
        try:
            code, out, _ = run("--date", "2026-11-23", "--input", inp, "--stdout")
            self.assertEqual(json.loads(out)["ah_writs"]["ah_status"], "unavailable")
        finally:
            del os.environ["WAYPOINT_AH_PRICES"]
        code, out, _ = run("--date", "2026-11-23", "--input", inp, "--stdout", env={"WAYPOINT_AH_PRICES": prices})
        ah = json.loads(out)["ah_writs"]  # the variable itself still works; the ranking is retired, so it is not read
        self.assertEqual((code, ah["ah_status"], ah["reason"], ah["ranked"]), (0, "unavailable", ds.RETIRED_REASON, []))

    def test_run_leaves_no_temp_folders(self):
        before = set(os.listdir(tempfile.gettempdir()))
        run("--date", "2026-11-23", "--input", fixture_copy("full", self.tmp), "--stdout")
        self.assertEqual(set(os.listdir(tempfile.gettempdir())) - before, set())


class JsonSchemaAgreement(unittest.TestCase):
    """With jsonschema installed (box test venv): the schemas are valid 2020-12
    schemas and the stdlib validator the PC uses agrees with jsonschema."""

    def setUp(self):
        try:
            from jsonschema import Draft202012Validator
        except ImportError:
            self.skipTest("jsonschema is not installed (the PC bundle uses the stdlib validator)")
        self.V = Draft202012Validator

    def test_schemas_valid_and_validators_agree(self):
        for name in ("v1/daily-snapshot.schema.json", "v2/daily-snapshot.schema.json", "v3/daily-snapshot.schema.json",
                     "v4/daily-snapshot.schema.json", "v5/daily-snapshot.schema.json", "v6/daily-snapshot.schema.json", "v1/ah-prices.schema.json", "v1/tracked-items.schema.json", "v1/tracked-characters.schema.json"):
            self.V.check_schema(schema_check.load_schema(name))
        v2 = schema_check.load_schema(ds.SCHEMA)
        docs = []
        for rel in ("full/expected.json", "polestar_only/expected.json", "gear_real_shape/expected.json",
                    "prices/expected-full-us111.json", "prev_snapshots/expected-full-2026-11-23.json"):
            with open(os.path.join(FIX, rel), encoding="utf-8") as fh:
                docs.append(json.load(fh))
        base = docs[-1]
        for mutate in (lambda d: d["characters"][0].__setitem__("level", 0),
                       lambda d: d["characters"][0]["writs"]["held"][0].__setitem__("total", 0),
                       lambda d: d["ah_writs"]["assumptions"].append("free text"),
                       lambda d: d["day_diff"].__setitem__("status", "maybe"),
                       lambda d: d.__setitem__("schema_version", 1),
                       lambda d: d["characters"][0].pop("tracked_items"),  # review T-003 #1: required in v3
                       lambda d: d["characters"][0]["tracked_items"][0].__setitem__("target", {  # no default target (v6)
                           "goal": 600, "have": 0, "met": False, "note": "n", "remaining": 600, "text": "x" * 161}),
                       lambda d: d["characters"][0]["durability_min"].__setitem__("fraction", 1.5),  # v6: 0..1
                       lambda d: d.pop("wayscribe_note"),  # T-007: required in v4
                       lambda d: d["characters"][0].pop("wayscribe"),
                       lambda d: d["characters"][0].__setitem__("cooldowns", [])):  # v5: null or non-empty
            d = json.loads(json.dumps(base)); mutate(d); docs.append(d)
        for i, d in enumerate(docs):
            stdlib = []
            schema_check._check(v2, v2, d, "$", stdlib)
            self.assertEqual(bool(stdlib), bool(list(self.V(v2).iter_errors(d))), f"doc {i}: {stdlib}")
            self.assertEqual(bool(stdlib), i >= 5, f"doc {i}")


class LuaReader(unittest.TestCase):
    def test_shapes_and_escapes(self):
        doc = lua_sv.parse_text('X = {\n\t["a"] = {\n\t\t1, -- [1]\n\t\t"t\\"w\\\\o\\n", -- [2]\n\t},\n'
                                '\t[3] = true,\n\t[10] = -1.5,\n\t["e"] = {\n\t},\n}\nY = nil\n')
        self.assertEqual(doc, {"X": {"a": [1, 't"w\\o\n'], 3: True, 10: -1.5, "e": {}}, "Y": None})

    def test_sparse_int_keys_stay_dict(self):
        self.assertEqual(lua_sv.parse_text("X = {[1]=1,[3]=3}"), {"X": {1: 1, 3: 3}})

    def test_rejects_code(self):
        for bad in ("X = os.exit()", "X = {1 + 2}", "X = {", 'X = "open', "X = {} Y"):
            with self.assertRaises(lua_sv.SavedVariablesError, msg=bad):
                lua_sv.parse_text(bad)

    def test_refuses_config_files(self):
        with self.assertRaises(lua_sv.SavedVariablesError):
            lua_sv.parse_file("/nonexistent/Config.wtf")


class StdlibFallbacks(unittest.TestCase):
    def test_manual_ct_matches_zoneinfo(self):
        if sv_characters.CT is None:
            self.skipTest("no tz database here")
        saved = sv_characters.CT
        # every 3 hours across 2026-2027 plus the exact DST edges
        epochs = list(range(1767225600, 1830297600, 10800)) + [1772956799, 1772956800, 1793516399, 1793516400]
        try:
            want = [sv_characters.ct_time(e) for e in epochs]
            sv_characters.CT = None
            self.assertEqual([sv_characters.ct_time(e) for e in epochs], want)
        finally:
            sv_characters.CT = saved

    def test_bundled_companion_matches_export_companion(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("ec", os.path.join(ROOT, "scripts", "export_companion.py"))
        ec = importlib.util.module_from_spec(spec); spec.loader.exec_module(ec)
        for n, s in (("Arbrook", "Rosandale"), ("Testp", "Guildmate"), ("Test Dog", None)):
            self.assertEqual(ds._BundledCompanion.slug_of(n, s), ec.slug_of(n, s))
        doc = {"b": [1, {"é": None}], "a": "ü"}
        self.assertEqual(ds._BundledCompanion._dump(doc), ec._dump(doc))

    def test_input_path_guard(self):
        for bad in ("X:\\WoW\\WTF\\Config.wtf", "/x/.codex/y", "/x/auth.json", "X:\\a\\access_token"):
            with self.assertRaises(ds.InputRefused, msg=bad):
                ds.check_input_path(bad)
        ds.check_input_path("X:\\WoW\\_forever_\\WTF\\Account\\ACCT")

    def test_output_never_carries_the_input_path(self):
        tmp = tempfile.mkdtemp()
        try:
            for inp in (os.path.join(tmp, "PrivateUserX", "ACCOUNTX"), fixture_copy("full", tmp)):
                out = json.dumps(ds.build("2026-11-23", inp, history_dir=None))
                self.assertNotIn(tmp, out)
                self.assertNotIn("PrivateUserX", out)
        finally:
            shutil.rmtree(tmp)


class NoPrivatePaths(unittest.TestCase):
    """No Windows user, account folder or drive path in what this branch ships."""
    # Allowed: the placeholder C:\Users\<user> and the made-up X:\WoW / X:\a test paths.
    PRIVATE = __import__("re").compile(r"\b[A-Za-z]:\\{1,2}+(?!WoW\\|a\\|Users\\{1,2}<user>)|Users\\{1,2}+(?!<user>)")

    def test_shipped_files_are_clean(self):
        paths = [os.path.join(ROOT, "dist-pc", "README.md"), os.path.join(ROOT, "scripts", "build_pc_bundle.py")]
        for top in (os.path.join(ROOT, "waypoint"), FIX, os.path.join(ROOT, "contract", "v2"),
                    os.path.join(ROOT, "contract", "v3"), os.path.join(ROOT, "contract", "v4"),
                    os.path.join(ROOT, "config"), os.path.join(HERE, "fixtures", "wayscribe"),
                    os.path.join(HERE, "fixtures", "tracked_items")):
            for d, _, files in os.walk(top):
                paths += [os.path.join(d, f) for f in files if not f.endswith(".pyc")]
        import zipfile
        with zipfile.ZipFile(os.path.join(ROOT, "dist-pc", "waypoint-pc.zip")) as zf:
            blobs = [(f"zip:{n}", zf.read(n)) for n in zf.namelist()]
        for p in paths:
            with open(p, "rb") as fh:
                blobs.append((p, fh.read()))
        for name, data in blobs:
            hit = self.PRIVATE.search(data.decode("utf-8", "replace"))
            self.assertIsNone(hit, f"{name}: {hit and hit.group(0)!r}")


class PcBundle(unittest.TestCase):
    """dist-pc/waypoint-pc.zip: current, reproducible, read-only, matches the fixtures."""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location("bpb", os.path.join(ROOT, "scripts", "build_pc_bundle.py"))
        cls.bpb = importlib.util.module_from_spec(spec); spec.loader.exec_module(cls.bpb)
        cls.zip = os.path.join(ROOT, "dist-pc", "waypoint-pc.zip")
        pythons = [sys.executable]
        py312 = shutil.which("python3.12") or os.path.expanduser(
            "~/.local/share/uv/python/cpython-3.12-linux-x86_64-gnu/bin/python3.12")
        if os.path.isfile(py312):
            pythons.append(py312)
        cls.pythons = pythons

    def test_committed_bundle_is_current(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.bpb.main(["--check"]), 0, "rerun python3 scripts/build_pc_bundle.py")

    def test_build_is_reproducible(self):
        self.assertEqual(self.bpb.build_bytes(), self.bpb.build_bytes())

    def test_zip_is_stored_and_lf(self):
        import zipfile
        with zipfile.ZipFile(self.zip) as zf:
            infos = zf.infolist()
            self.assertEqual({i.compress_type for i in infos}, {zipfile.ZIP_STORED})  # no zlib in the hash
            for i in infos:
                if i.filename.endswith((".py", ".json")):
                    self.assertNotIn(b"\r\n", zf.read(i), i.filename)

    def test_import_check(self):
        ok = [("waypoint/a.py", b"from . import b\ndef f():\n    from .day_diff import x\n"), ("waypoint/b.py", b"")]
        self.bpb.check_imports(ok)
        for bad in (b"from .day_diff import x\n", b"from . import ah_prices\n", b"def f():\n    from .nope import y\n"):
            with self.assertRaises(self.bpb.BundleError, msg=bad):
                self.bpb.check_imports([("waypoint/a.py", bad)])

    def test_pc_entry_never_loads_box_only_modules(self):
        import subprocess
        tmp = tempfile.mkdtemp()
        try:
            inp = fixture_copy("full", tmp)
            code = ("import sys, io, contextlib; sys.path.insert(0, sys.argv[1]);"
                    "from waypoint.daily_snapshot import pc_main;"
                    "contextlib.redirect_stdout(io.StringIO()).__enter__();"
                    "rc = pc_main(['--input', sys.argv[2], '--date', '2026-11-23']);"
                    "sys.stderr.write(' '.join(sorted(m for m in sys.modules if m.startswith('waypoint'))));"
                    "sys.exit(rc)")
            r = subprocess.run([sys.executable, "-B", "-c", code, self.zip, inp], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            loaded = set(r.stderr.split())
            self.assertFalse({"waypoint." + m for m in self.bpb.BOX_ONLY} & loaded, loaded)
        finally:
            shutil.rmtree(tmp)

    def test_zip_runs_read_only_and_matches_expected(self):
        import subprocess
        tmp = tempfile.mkdtemp()
        try:
            inputs = {n: fixture_copy(n, tmp) for n in ("full", "polestar_only", "gear_real_shape", "malformed")}
            roster = hyg.fixture_roster_path(tmp)  # the zip carries the synthetic example
            before = sorted(os.walk(tmp))
            for py in self.pythons:
                for name in ("full", "polestar_only", "gear_real_shape"):
                    r = subprocess.run([py, "-B", self.zip, "--input", inputs[name], "--date", "2026-11-23",
                                        "--tracked-characters", roster],
                                       cwd=tmp, capture_output=True, env={"PATH": os.environ.get("PATH", ""),
                                                                          "PYTHONTZPATH": "/nonexistent"})
                    self.assertEqual(r.returncode, 0, r.stderr)
                    with open(os.path.join(FIX, name, "expected.json"), "rb") as fh:
                        want = json.loads(fh.read())
                    want["tracked_characters_config"]["file"] = "tracked_characters.json"  # by flag, not "(default)"
                    got = json.loads(r.stdout)
                    # The PC has no snapshot history: day_diff is "skipped" there, the box adds it.
                    self.assertEqual((got["sections"]["day_diff"], got["day_diff"]["status"]), ("skipped", "skipped"))
                    for d in (got, want):
                        d.pop("day_diff"); d["sections"].pop("day_diff")
                    self.assertEqual(got, want, f"{py} {name}")
                r = subprocess.run([py, "-B", self.zip, "--input", inputs["malformed"]], cwd=tmp, capture_output=True)
                self.assertEqual((r.returncode, r.stdout), (2, b""))
                r = subprocess.run([py, "-B", self.zip, "--input", os.path.join(tmp, "Config.wtf")], cwd=tmp, capture_output=True)
                self.assertEqual(r.returncode, 2); self.assertIn(b"refusing", r.stderr)
            self.assertEqual(sorted(os.walk(tmp)), before, "bundle wrote files")
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
