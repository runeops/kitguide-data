"""T-007: per-character Wayscribe journals in the daily snapshot (schema_version 4).

Synthetic fixtures only (tests/fixtures/wayscribe/, fake names Testa Shaman /
Testo Druid, GUIDs Player-0000-0000000A/F). No PC, no network, no live DB.
"""
import io, json, os, shutil, subprocess, sys, tempfile, unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from waypoint import daily_snapshot as ds  # noqa: E402
from waypoint import schema_check, sv_characters  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "wayscribe")
ROSTER = os.path.join(FIX, "tracked_characters.json")
FIXED_MTIME = 1795503600  # 2026-11-24 01:00 CT
# DST nights: 2026-10-31 23:00 CDT -> 2026-11-01 03:00 CST; 2027-03-13 23:30 CST -> 2027-03-14 03:30 CDT.
S_FALL, E_FALL, S_SPRING, E_SPRING = 1793505600, 1793523600, 1805002200, 1805013000
NOTE = ("Wayscribe does not record Legacy point spends. Legacy completions are listed as Wayscribe saved them; "
        "no spend is inferred from completions or journals. Spends stay whatever Nathan reports.")


def copy_input(name, tmp):
    """Copy a fixture account folder and pin every .lua mtime (git checkout changes them)."""
    dst = os.path.join(tmp, name)
    shutil.copytree(os.path.join(FIX, name), dst)
    for d, _, files in os.walk(dst):
        for f in files:
            os.utime(os.path.join(d, f), (FIXED_MTIME, FIXED_MTIME))
    return dst


def run(*args):
    with mock.patch.dict(os.environ):
        for key in ("WAYPOINT_AH_PRICES", "WAYPOINT_SNAPSHOT_DIR", "WAYPOINT_SV_DIR"):
            os.environ.pop(key, None)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = ds.main(list(args))
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.hist = os.path.join(self.tmp, "hist")
        os.makedirs(self.hist)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def snap(self, name="happy", date="2026-11-24", history=None):
        inp = copy_input(name, self.tmp) if not os.path.isdir(os.path.join(self.tmp, name)) else os.path.join(self.tmp, name)
        return run("--date", date, "--input", inp, "--tracked-characters", ROSTER,
                   "--history", history or self.hist, "--stdout")

    def doc(self, *a, **kw):
        code, out, err = self.snap(*a, **kw)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def rows(self, *a, **kw):
        return {c["slug"]: c for c in self.doc(*a, **kw)["characters"]}


class HappyPath(Base):
    """Two sessions plus part of a third on one CT day, skill-ups, a death, Legacy completions."""

    def test_schema_version_is_4(self):
        self.assertEqual(schema_check.DAILY_VERSION, 4)
        self.assertEqual(schema_check.DAILY_SCHEMA, "v4/daily-snapshot.schema.json")
        self.assertEqual(self.doc()["schema_version"], 4)

    def test_totals_through_report_date(self):
        ws = self.rows()["testa-shaman"]["wayscribe"]
        self.assertEqual((ws["addon_version"], ws["schema"]), ("0.1.1", 1))
        # Oct 30 (30m) + Nov 23 13:00-14:00, 20:00-21:30, 23:30-00:45; the 11-25 session is after the report date.
        self.assertEqual(ws["totals"], {"through": "2026-11-24", "sessions": 4, "played_seconds": 15300,
                                        "open_sessions": 1, "skill_ups": 12,
                                        "first_session_ct": "2026-10-30 10:00 CT"})

    def test_days_split_at_ct_midnight(self):
        days = {d["date"]: d for d in self.rows()["testa-shaman"]["wayscribe"]["days"]}
        self.assertEqual(list(days), ["2026-11-20", "2026-11-23", "2026-11-24"])  # 7-day window, oldest first
        d23 = days["2026-11-23"]
        self.assertEqual(d23["played_seconds"], 3600 + 5400 + 1800)
        self.assertEqual(d23["sessions"], [
            {"start_ct": "2026-11-23 13:00 CT", "end_ct": "2026-11-23 14:00 CT", "seconds": 3600, "seconds_this_day": 3600},
            {"start_ct": "2026-11-23 20:00 CT", "end_ct": "2026-11-23 21:30 CT", "seconds": 5400, "seconds_this_day": 5400},
            {"start_ct": "2026-11-23 23:30 CT", "end_ct": "2026-11-24 00:45 CT", "seconds": 4500, "seconds_this_day": 1800},
        ])
        self.assertEqual(d23["skill_ups"], [
            {"skill_line": 165, "name": "Leatherworking", "kind": "profession", "count": 2},
            {"skill_line": 393, "name": "Skinning", "kind": "profession", "count": 5},
            {"skill_line": 95, "name": "Defense", "kind": "weapon", "count": 3},
        ])
        self.assertEqual((d23["skill_ups_total"], d23["deaths"], d23["open_sessions"], d23["legacy_completions"]),
                         (10, 1, 0, []))
        d24 = days["2026-11-24"]
        self.assertEqual((d24["played_seconds"], d24["open_sessions"], d24["skill_ups_total"], d24["deaths"]),
                         (2700, 1, 1, 0))
        self.assertEqual(d24["legacy_completions"],
                         [{"challenge": 62025, "name": "Expert Leatherworker", "backfilled": False}])
        d20 = days["2026-11-20"]
        self.assertEqual((d20["played_seconds"], d20["sessions"], d20["skill_ups"]), (0, [], []))
        self.assertEqual(d20["legacy_completions"],
                         [{"challenge": 627, "name": "Explore Dun Morogh", "backfilled": True}])

    def test_earlier_report_date_ignores_later_data(self):
        ws = self.rows(date="2026-11-23")["testa-shaman"]["wayscribe"]
        self.assertEqual(ws["totals"], {"through": "2026-11-23", "sessions": 4, "played_seconds": 12600,
                                        "open_sessions": 0, "skill_ups": 11,
                                        "first_session_ct": "2026-10-30 10:00 CT"})
        self.assertEqual([d["date"] for d in ws["days"]], ["2026-11-20", "2026-11-23"])

    def test_skill_line_name_fallback(self):
        ws = self.rows(date="2026-10-30")["testa-shaman"]["wayscribe"]
        self.assertEqual(ws["days"][0]["skill_ups"],
                         [{"skill_line": 186, "name": "Mining", "kind": "profession", "count": 1}])

    def test_source_block(self):
        src = self.rows()["testa-shaman"]["wayscribe"]["source"]
        self.assertEqual(src["file"], "SavedVariables/Wayscribe.lua")
        self.assertEqual(src["modified_ct"], "2026-11-24 01:00 CT")
        self.assertRegex(src["sha256"], "^[a-f0-9]{64}$")
        # top-level sources stay Mastercraft/Polestar only (T-005 taken_at reads them)
        self.assertEqual([s["addon"] for s in self.doc()["sources"]], ["Polestar"])

    def test_no_guids_or_other_players(self):
        out = json.dumps(self.doc())
        for bad in ("Player-0000", "Notreal", "Groupmate", "WayscribeFootstepsDB", "AAAA"):
            self.assertNotIn(bad, out)

    def test_deterministic(self):
        self.assertEqual(self.snap()[1], self.snap()[1])

    def test_valid_against_v4(self):
        self.assertEqual(schema_check.errors_for(self.doc(), schema_check.load_schema("v4/daily-snapshot.schema.json")), [])


class MissingIsUnknown(Base):
    def test_missing_file_is_null_with_reason_not_zero(self):
        rows = self.rows()
        td = rows["testo-druid"]
        self.assertIsNone(td["wayscribe"])
        self.assertIn("wayscribe", td["missing"])
        self.assertIn("unknown, not 0", td["missing"]["wayscribe"])
        self.assertNotIn("wayscribe", rows["testa-shaman"]["missing"])

    def test_no_character_folder_is_null(self):
        inp = copy_input("happy", self.tmp)
        shutil.rmtree(os.path.join(inp, "91"))
        rows = self.rows()
        self.assertIsNone(rows["testa-shaman"]["wayscribe"])
        self.assertIn("unknown, not 0", rows["testa-shaman"]["missing"]["wayscribe"])

    def test_every_null_has_a_reason(self):
        for r in self.doc()["characters"]:
            self.assertEqual(r["wayscribe"] is None, "wayscribe" in r["missing"], r["slug"])


class FailsLoudly(Base):
    def assert_fails(self, name, *needles):
        out_dir = os.path.join(self.tmp, "out")
        os.makedirs(out_dir)
        code, out, err = run("--date", "2026-11-24", "--input", copy_input(name, self.tmp),
                             "--tracked-characters", ROSTER, "--out", out_dir)
        self.assertEqual(code, 2, err)
        self.assertEqual(os.listdir(out_dir), [], "a snapshot was written")
        for n in needles:
            self.assertIn(n, err)
        return err

    def test_unknown_schema_exit_2_names_versions(self):
        err = self.assert_fails("schema2", "Testa Shaman", "schema 2", "0.2.0", "schema 1")
        self.assertNotIn("Player-0000", err)

    def test_not_a_wayscribe_journal(self):
        self.assert_fails("not_wayscribe", "Testa Shaman", "WayscribeCharDB")

    def test_stdout_mode_prints_nothing(self):
        code, out, err = self.snap("schema2")
        self.assertEqual((code, out), (2, ""))

    def test_malformed_lua_exit_2(self):
        inp = copy_input("happy", self.tmp)
        path = os.path.join(inp, "91", "Testa-Shaman", "SavedVariables", "Wayscribe.lua")
        with open(path, "rb") as fh:
            raw = fh.read()
        with open(path, "wb") as fh:
            fh.write(raw[:900])  # truncated save
        code, out, _ = self.snap()
        self.assertEqual((code, out), (2, ""))


class ParserShapes(unittest.TestCase):
    """Unrecognised structure inside schema 1 is an error, never a partial journal."""

    def setUp(self):
        from waypoint import lua_sv
        from waypoint import wayscribe
        self.ws = wayscribe
        path = os.path.join(FIX, "happy", "91", "Testa-Shaman", "SavedVariables", "Wayscribe.lua")
        self.base = lua_sv.parse_file(path)

    def parse(self, mutate):
        doc = _deepcopy(self.base)
        mutate(doc["WayscribeCharDB"])
        return self.ws.parse_journal(doc, "2026-11-24", "Testa Shaman")

    def test_base_parses(self):
        self.assertEqual(self.parse(lambda db: None)["totals"]["played_seconds"], 15300)

    def test_bad_shapes_raise(self):
        cases = {
            "schema missing": lambda db: db.pop("schema"),
            "schema string": lambda db: db.__setitem__("schema", "1"),
            "meta missing": lambda db: db.pop("meta"),
            "months missing": lambda db: db.pop("months"),
            "months not a table": lambda db: db.__setitem__("months", 5),
            "bad month key": lambda db: db["months"].__setitem__(2026111, db["months"].pop(202611)),
            "session start string": lambda db: db["months"][202611]["sessions"][0].__setitem__("s", "x"),
            "session end before start": lambda db: db["months"][202611]["sessions"][0].__setitem__("e", 1),
            "session not a table": lambda db: db["months"][202611]["sessions"].append(7),
            "day outside its month": lambda db: db["months"][202611]["days"].__setitem__(20261201, {"records": {}, "counters": {}}),
            "impossible day": lambda db: db["months"][202611]["days"].__setitem__(20261131, {"records": {}, "counters": {}}),
            "negative skill count": lambda db: db["months"][202611]["days"][20261123]["counters"]["skill"].__setitem__(393, -1),
            "skill count float": lambda db: db["months"][202611]["days"][20261123]["counters"]["skill"].__setitem__(393, 1.5),
            "record without type": lambda db: db["months"][202611]["days"][20261123]["records"][0].pop("type"),
            "legacy without challenge": lambda db: db["months"][202611]["days"][20261124]["records"][0]["data"].pop("challenge"),
        }
        for what, mutate in cases.items():
            with self.assertRaises(sv_characters.DataError, msg=what):
                self.parse(mutate)

    def test_unknown_extra_keys_and_record_types_are_ignored(self):
        def mutate(db):
            db["months"][202611]["days"][20261123]["counters"]["newCounter"] = {"x": 1}
            db["months"][202611]["days"][20261123]["records"].append({"ts": 1795461000, "type": "NEW_THING", "v": 1})
            db["newTopLevel"] = {}
        self.assertEqual(self.parse(mutate)["totals"]["skill_ups"], 12)

    def test_empty_journal(self):
        def mutate(db):
            db["months"] = {}
        ws = self.parse(mutate)
        self.assertEqual(ws["totals"], {"through": "2026-11-24", "sessions": 0, "played_seconds": 0,
                                        "open_sessions": 0, "skill_ups": 0, "first_session_ct": None})
        self.assertEqual(ws["days"], [])

    def test_stdlib_ct_fallback_matches_zoneinfo(self):
        """Windows Python without tzdata: same day split, including the DST change nights."""
        if sv_characters.CT is None:
            self.skipTest("no tz database here")

        def mutate(db):
            # 2026-10-31 23:00 CDT -> 2026-11-01 03:00 CST (fall back), 2027-03-13 23:30 CST -> 03-14 03:30 CDT
            db["months"][202610]["sessions"].append({"s": S_FALL, "e": E_FALL})
            db["months"][202703] = {"sessions": [{"s": S_SPRING, "e": E_SPRING}], "days": {}}
        for date in ("2026-11-01", "2027-03-14"):
            want = self._parse_date(mutate, date)
            saved = sv_characters.CT
            try:
                sv_characters.CT = None
                got = self._parse_date(mutate, date)
            finally:
                sv_characters.CT = saved
            self.assertEqual(got, want, date)
        d = {x["date"]: x for x in self._parse_date(mutate, "2026-11-01")["days"]}
        self.assertEqual((d["2026-10-31"]["played_seconds"], d["2026-11-01"]["played_seconds"]), (3600, 14400))
        d = {x["date"]: x for x in self._parse_date(mutate, "2027-03-14")["days"]}
        self.assertEqual((d["2027-03-13"]["played_seconds"], d["2027-03-14"]["played_seconds"]), (1800, 9000))

    def _parse_date(self, mutate, date):
        doc = _deepcopy(self.base)
        mutate(doc["WayscribeCharDB"])
        return self.ws.parse_journal(doc, date, "Testa Shaman")


def _deepcopy(obj):
    if isinstance(obj, dict):
        return {k: _deepcopy(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_deepcopy(v) for v in obj]
    return obj


class LegacySpends(Base):
    def test_snapshot_states_no_spends(self):
        doc = self.doc()
        self.assertEqual(doc["wayscribe_note"], NOTE)
        for r in doc["characters"]:
            if r["wayscribe"] is not None:
                self.assertIsNone(r["wayscribe"]["legacy_point_spends"])

    def test_no_spend_inferred(self):
        out = json.dumps(self.doc()["characters"]).lower()
        self.assertNotIn("points_spent", out)
        self.assertNotIn("spend\":", out.replace("legacy_point_spends\": null", ""))

    def test_docs_state_it(self):
        for rel in ("contract/v4/README.md", "dist-pc/README.md"):
            with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                self.assertIn("Wayscribe does not record Legacy point spends", fh.read(), rel)


class DayOverDay(Base):
    def test_diff_covers_played_and_skill_up_totals(self):
        code, out, err = run("--date", "2026-11-23", "--input", copy_input("happy", self.tmp),
                             "--tracked-characters", ROSTER, "--out", self.hist)
        self.assertEqual(code, 0, err)
        d = self.doc(date="2026-11-24")["day_diff"]
        self.assertEqual((d["status"], d["previous_date"]), ("ok", "2026-11-23"))
        by = {c["slug"]: c for c in d["characters"]}
        ts = by["testa-shaman"]
        self.assertEqual(ts["wayscribe"], {"played_seconds": {"from": 12600, "to": 15300, "delta": 2700},
                                           "sessions": {"from": 4, "to": 4, "delta": 0},
                                           "skill_ups": {"from": 11, "to": 12, "delta": 1}})
        self.assertTrue(ts["changed"])
        self.assertIn("wayscribe", by["testo-druid"]["not_compared"])
        self.assertIsNone(by["testo-druid"]["wayscribe"])

    def test_unchanged_journal_is_null(self):
        code, _, err = run("--date", "2026-11-23", "--input", copy_input("happy", self.tmp),
                           "--tracked-characters", ROSTER, "--out", self.hist)
        self.assertEqual(code, 0, err)
        os.rename(os.path.join(self.hist, "2026-11-23.json"), os.path.join(self.hist, "2026-11-22.json"))
        with open(os.path.join(self.hist, "2026-11-22.json"), encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["date"] = "2026-11-22"
        with open(os.path.join(self.hist, "2026-11-22.json"), "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        ts = {c["slug"]: c for c in self.doc(date="2026-11-23")["day_diff"]["characters"]}["testa-shaman"]
        self.assertIsNone(ts["wayscribe"])
        self.assertNotIn("wayscribe", ts["not_compared"])


class Baseline(Base):
    """T-003 pattern: a v3 snapshot is never diffed against or read as PC output."""

    def v3_doc(self):
        with open(os.path.join(HERE, "fixtures", "daily_snapshot", "v3_baseline", "2026-11-23.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def test_v3_baseline_still_valid_v3(self):
        self.assertEqual(schema_check.errors_for(self.v3_doc(), schema_check.load_schema("v3/daily-snapshot.schema.json")), [])

    def test_v3_history_exit_2_naming_both(self):
        code, out, err = self.snap(history=os.path.join(HERE, "fixtures", "daily_snapshot", "v3_baseline"))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("2026-11-23.json is schema_version 3; this build reads and writes schema_version 4", err)

    def test_v3_pc_json_rejected(self):
        path = os.path.join(HERE, "fixtures", "daily_snapshot", "v3_baseline", "2026-11-23.json")
        code, _, err = run("--date", "2026-11-23", "--pc-json", path, "--history", self.hist, "--stdout")
        self.assertEqual(code, 2)
        self.assertIn("schema_version 3; this build reads schema_version 4", err)

    def test_pc_json_round_trip_keeps_journal(self):
        code, out, err = self.snap()
        self.assertEqual(code, 0, err)
        pc = os.path.join(self.tmp, "pc.json")
        with open(pc, "w", encoding="utf-8") as fh:
            fh.write(out)
        code, out2, err = run("--date", "2026-11-24", "--pc-json", pc, "--history", self.hist, "--stdout")
        self.assertEqual(code, 0, err)
        a, b = json.loads(out), json.loads(out2)
        self.assertEqual(a["characters"], b["characters"])
        self.assertEqual(b["wayscribe_note"], NOTE)


class PcBundle(unittest.TestCase):
    """The zip reads the journals in place, writes nothing, and matches the box run (also without tzdata)."""

    def test_zip_reads_wayscribe_read_only(self):
        zip_path = os.path.join(ROOT, "dist-pc", "waypoint-pc.zip")
        import zipfile
        with zipfile.ZipFile(zip_path) as zf:
            names = set(zf.namelist())
        self.assertIn("waypoint/wayscribe.py", names)
        pythons = [sys.executable] + [p for p in (shutil.which("python3.12"),) if p]
        tmp = tempfile.mkdtemp()
        try:
            inp = copy_input("happy", tmp)
            bad = copy_input("schema2", tmp)
            roster = os.path.join(tmp, "tracked_characters.json")
            shutil.copy(ROSTER, roster)
            with redirect_stdout(io.StringIO()):
                want = ds.build("2026-11-24", inp, tracked_characters_path=roster)
            before = sorted(os.walk(tmp))
            for py in pythons:
                r = subprocess.run([py, "-B", zip_path, "--input", inp, "--date", "2026-11-24",
                                    "--tracked-characters", roster], cwd=tmp, capture_output=True,
                                   env={"PATH": os.environ.get("PATH", ""), "PYTHONTZPATH": "/nonexistent"})
                self.assertEqual(r.returncode, 0, r.stderr)
                got = json.loads(r.stdout)
                self.assertEqual(got["characters"], want["characters"], py)
                r = subprocess.run([py, "-B", zip_path, "--input", bad, "--date", "2026-11-24",
                                    "--tracked-characters", roster], cwd=tmp, capture_output=True)
                self.assertEqual((r.returncode, r.stdout), (2, b""))
                self.assertIn(b"schema 2", r.stderr)
            self.assertEqual(sorted(os.walk(tmp)), before, "bundle wrote files")
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()


class ReviewFixes(unittest.TestCase):
    """Sentinel review 2026-11-27 (PR #19) items 1-5."""

    def setUp(self):
        from waypoint import lua_sv, wayscribe
        self.ws, self.lua = wayscribe, lua_sv
        self.path = os.path.join(FIX, "happy", "91", "Testa-Shaman", "SavedVariables", "Wayscribe.lua")
        self.base = lua_sv.parse_file(self.path)

    def parse(self, mutate, date="2026-11-24"):
        doc = _deepcopy(self.base)
        mutate(doc["WayscribeCharDB"])
        return self.ws.parse_journal(doc, date, "Testa Shaman")

    # 1. fail closed on wrong-typed tables (never silent zeros)
    def test_wrong_typed_tables_raise(self):
        m = lambda db: db["months"][202611]  # noqa: E731
        d = lambda db: db["months"][202611]["days"][20261123]  # noqa: E731
        cases = {
            "sessions = false": lambda db: m(db).__setitem__("sessions", False),
            "sessions = 0": lambda db: m(db).__setitem__("sessions", 0),
            "sessions = string": lambda db: m(db).__setitem__("sessions", "x"),
            "days = false": lambda db: m(db).__setitem__("days", False),
            "days = 5": lambda db: m(db).__setitem__("days", 5),
            "counters = false": lambda db: d(db).__setitem__("counters", False),
            "counters.skill = false": lambda db: d(db)["counters"].__setitem__("skill", False),
            "counters.weaponSkill = string": lambda db: d(db)["counters"].__setitem__("weaponSkill", "3"),
            "records = false": lambda db: d(db).__setitem__("records", False),
            "state = false": lambda db: db.__setitem__("state", False),
            "state.professions = false": lambda db: db["state"].__setitem__("professions", False),
            "renamed sessions and days": lambda db: db["months"].__setitem__(
                202611, {"sess": m(db)["sessions"], "dayz": m(db)["days"]}),
            "month with neither": lambda db: db["months"].__setitem__(202612, {"rollup": {}}),
        }
        for what, mutate in cases.items():
            with self.assertRaises(sv_characters.DataError, msg=what):
                self.parse(mutate)

    def test_legal_absent_keys_still_parse(self):
        def mutate(db):
            db["months"][202611]["days"][20261124].pop("records")
            db["months"][202611]["days"][20261120].pop("counters")
            db["months"][202610].pop("days")  # sessions only
            db["months"][202612] = {"days": {}}  # days only
            db.pop("state")
        ws = self.parse(mutate)
        self.assertEqual(ws["totals"]["played_seconds"], 15300)
        self.assertEqual(ws["totals"]["skill_ups"], 11)  # Oct 30's skill-up went with its days table

    def test_wrong_typed_table_exits_2(self):
        tmp = tempfile.mkdtemp()
        try:
            inp = copy_input("happy", tmp)
            p = os.path.join(inp, "91", "Testa-Shaman", "SavedVariables", "Wayscribe.lua")
            with open(p, encoding="utf-8") as fh:
                text = fh.read()
            needle = '\t\t[202611] = {\n\t\t\t["sessions"] = {'
            self.assertIn(needle, text)
            text = text.replace(needle, '\t\t[202611] = {\n\t\t\t["sessionsOld"] = {', 1)
            text = text.replace('\t\t[202611] = {\n', '\t\t[202611] = {\n\t\t\t["sessions"] = false,\n', 1)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(text)
            out_dir = os.path.join(tmp, "out"); os.makedirs(out_dir)
            code, out, err = run("--date", "2026-11-24", "--input", inp, "--tracked-characters", ROSTER, "--out", out_dir)
            self.assertEqual(code, 2, err)
            self.assertIn("sessions", err)
            self.assertEqual(os.listdir(out_dir), [])
        finally:
            shutil.rmtree(tmp)

    # 2. epoch bounds
    def test_out_of_range_epochs_raise(self):
        s = lambda db: db["months"][202611]["sessions"][0]  # noqa: E731
        for what, mutate in {
            "ms start": lambda db: s(db).__setitem__("s", 1795460400000),
            "ms end": lambda db: s(db).__setitem__("e", 1795464000000),
            "open ms start": lambda db: db["months"][202611]["sessions"][3].__setitem__("s", 1795532400000),
            "huge": lambda db: s(db).__setitem__("e", 10 ** 30),
            "zero": lambda db: s(db).__setitem__("s", 0),
        }.items():
            with self.assertRaises(sv_characters.DataError, msg=what):
                self.parse(mutate)

    def test_ms_epoch_exits_2_not_traceback(self):
        tmp = tempfile.mkdtemp()
        try:
            inp = copy_input("happy", tmp)
            p = os.path.join(inp, "91", "Testa-Shaman", "SavedVariables", "Wayscribe.lua")
            with open(p, encoding="utf-8") as fh:
                text = fh.read()
            text = text.replace('["e"] = 1795464000,', '["e"] = 1795464000000,', 1)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(text)
            code, out, err = run("--date", "2026-11-24", "--input", inp, "--tracked-characters", ROSTER, "--stdout")
            self.assertEqual((code, out), (2, ""))
            self.assertNotIn("Traceback", err)
            self.assertIn("epoch", err)
        finally:
            shutil.rmtree(tmp)

    # 3. one capped read: the hash is of exactly the bytes parsed
    def test_single_capped_read(self):
        tmp = tempfile.mkdtemp()
        try:
            inp = copy_input("happy", tmp)
            calls = []
            real = self.lua.read_capped

            def spy(path):
                calls.append(os.path.basename(path))
                return real(path)
            with mock.patch.object(self.ws, "read_capped", spy), \
                    mock.patch.object(self.ws, "parse_file", side_effect=AssertionError("second read"), create=True):
                out = self.ws.read_for_characters(inp, (("Testa", "Shaman"), ("Testo", "Druid")), "2026-11-24")
            self.assertEqual(calls, ["Wayscribe.lua"])
            with open(os.path.join(inp, "91", "Testa-Shaman", "SavedVariables", "Wayscribe.lua"), "rb") as fh:
                raw = fh.read()
            import hashlib
            self.assertEqual(out["Testa Shaman"]["source"]["sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(out["Testa Shaman"]["source"]["bytes"], len(raw))
            with mock.patch.object(self.lua, "MAX_FILE_BYTES", 100):
                with self.assertRaises(self.lua.SavedVariablesError) as ctx:
                    self.ws.read_for_characters(inp, (("Testa", "Shaman"),), "2026-11-24")
            self.assertIn("cap", str(ctx.exception))
        finally:
            shutil.rmtree(tmp)

    # 4. session rows clipped at the report date, like the totals
    def test_session_rows_clipped_to_report_date(self):
        ws = self.parse(lambda db: None, date="2026-11-23")
        d23 = {d["date"]: d for d in ws["days"]}["2026-11-23"]
        self.assertEqual(d23["sessions"][-1], {"start_ct": "2026-11-23 23:30 CT", "end_ct": "2026-11-24 00:00 CT",
                                               "seconds": 1800, "seconds_this_day": 1800})
        self.assertEqual(sum(s["seconds"] for d in ws["days"] for s in d["sessions"]
                             if s["seconds"] == s["seconds_this_day"]) + 1800, ws["totals"]["played_seconds"])
        out = json.dumps(ws)
        self.assertNotIn("2026-11-24 00:45", out)
        self.assertNotIn("2026-11-25", out)

    # 5. roster names cannot steer the path
    def test_roster_names_with_separators_rejected(self):
        tmp = tempfile.mkdtemp()
        try:
            inp = copy_input("happy", tmp)
            for name, surname in (("../../x", "Shaman"), ("Testa", "a/b"), ("a\\b", "Shaman"), ("..", "Shaman"),
                                  ("Te..sta", "Shaman")):
                with self.assertRaises(sv_characters.DataError, msg=(name, surname)):
                    self.ws.find_journals(inp, ((name, surname),))
        finally:
            shutil.rmtree(tmp)

    def test_roster_schema_rejects_separators(self):
        schema = schema_check.load_schema("v1/tracked-characters.schema.json")
        ok = {"format": "waypoint-tracked-characters", "schema_version": 1,
              "characters": [{"name": "Testa", "surname": "Shaman"}]}
        self.assertEqual(schema_check.errors_for(ok, schema), [])
        for name, surname in (("../../x", "Shaman"), ("Testa", "a/b"), ("a\\b", "Shaman"), ("..", "Shaman")):
            bad = json.loads(json.dumps(ok)); bad["characters"][0].update(name=name, surname=surname)
            self.assertNotEqual(schema_check.errors_for(bad, schema), [], (name, surname))
        with open(os.path.join(ROOT, "config", "tracked_characters.json"), encoding="utf-8") as fh:
            self.assertEqual(schema_check.errors_for(json.load(fh), schema), [])  # the real roster still passes
