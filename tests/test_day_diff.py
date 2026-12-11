"""Offline tests for T-002 item 3 (day-over-day diff)."""
import io, json, os, shutil, sys, tempfile, unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from waypoint import daily_snapshot as ds  # noqa: E402
from test_daily_snapshot import FIX, fixture_copy, run, setUpModule, tearDownModule  # noqa: E402,F401

HISTORY = os.path.join(FIX, "prev_snapshots")
PRICES = os.path.join(FIX, "prices", "us-111-2026-11-23.json")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.inp = fixture_copy("full", self.tmp)
        self.hist = os.path.join(self.tmp, "hist")
        shutil.copytree(HISTORY, self.hist, ignore=shutil.ignore_patterns("expected-*"))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def diff(self, *extra, history=None):
        code, out, err = run("--date", "2026-11-23", "--input", self.inp, "--history", history or self.hist,
                             "--stdout", *extra)
        return code, (json.loads(out) if code == 0 else None), err


class Diff(Base):
    def test_matches_expected(self):
        code, out, err = run("--date", "2026-11-23", "--input", self.inp, "--history", self.hist, "--stdout")
        self.assertEqual(code, 0, err)
        with open(os.path.join(HISTORY, "expected-full-2026-11-23.json"), encoding="utf-8") as fh:
            self.assertEqual(out, fh.read())

    def test_hand_checked_changes(self):
        d = self.diff()[1]["day_diff"]
        self.assertEqual((d["status"], d["previous_date"], d["skipped_previous"]), ("ok", "2026-11-21", ["2026-11-22"]))
        self.assertEqual((d["added"], d["removed"]), ([], []))  # added/removed: test_tracked_items.DayDiff
        rs = {c["slug"]: c for c in d["characters"]}["arcanet-runestorm"]
        self.assertEqual(rs["level"], {"from": 46, "to": 47})
        self.assertEqual(rs["gold"], {"from": 914737, "to": 268426, "delta": -646311, "swing_over_20g": True})
        self.assertEqual(rs["professions"], [{"name": "Leatherworking", "from": 195, "to": 197}])
        self.assertIn("supply_factions.2586", rs["not_compared"])  # v5 against a v4 day (2,400 -> 2,650 then)
        self.assertEqual([(g["slot_id"], (g["from"] or {}).get("item_id"), g["to"]["item_id"]) for g in rs["gear"]],
                         [(1, None, 275010), (6, 4999, 286429)])
        rw = {c["slug"]: c for c in d["characters"]}["arcanet-rootweaver"]
        self.assertFalse(rw["changed"])
        self.assertIn("gear", rw["not_compared"])

    def test_first_run(self):
        empty = os.path.join(self.tmp, "empty"); os.makedirs(empty)
        doc = self.diff(history=empty)[1]
        self.assertEqual((doc["sections"]["day_diff"], doc["day_diff"]["status"], doc["day_diff"]["previous_date"]),
                         ("first_run", "first_run", None))

    def test_missing_history_folder_fails(self):
        """Review #4: a mistyped --history (or a missing snapshots/) is an error, not a first run."""
        code, out, err = self.diff(history=os.path.join(self.tmp, "missing"))
        self.assertEqual((code, out), (2, None)); self.assertIn("history folder not found", err)
        out_dir = os.path.join(self.tmp, "no-snapshots-yet")
        code, _, err = run("--date", "2026-11-23", "--input", self.inp, "--out", out_dir)
        self.assertEqual(code, 2); self.assertFalse(os.path.exists(out_dir))

    def test_only_offline_history_is_first_run(self):
        os.remove(os.path.join(self.hist, "2026-11-21.json"))
        d = self.diff()[1]["day_diff"]
        self.assertEqual((d["status"], d["skipped_previous"]), ("first_run", ["2026-11-22"]))

    def test_same_and_later_dates_ignored(self):
        for name in ("2026-11-23.json", "2026-11-24.json", "notes.json", ".2026-11-20.json.tmp"):
            with open(os.path.join(self.hist, name), "w") as fh:
                fh.write("garbage")
        self.assertEqual(self.diff()[1]["day_diff"]["previous_date"], "2026-11-21")

    def test_no_current_data(self):
        empty_in = os.path.join(self.tmp, "acct"); os.makedirs(empty_in)
        code, out, _ = run("--date", "2026-11-23", "--input", empty_in, "--history", self.hist, "--stdout")
        self.assertEqual(json.loads(out)["day_diff"]["status"], "no_current_data")


class PreviousMustMatch(Base):
    def rewrite_prev(self, change):
        path = os.path.join(self.hist, "2026-11-21.json")
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        change(doc)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)

    def test_version_mismatch_fails(self):
        for v in (1, 2, 7):
            self.rewrite_prev(lambda d: d.__setitem__("schema_version", v))
            code, _, err = self.diff()
            self.assertEqual(code, 2)
            self.assertIn(f"is schema_version {v}; this build reads and writes schema_version 6 and reads 5, 4 and 3 as history", err)

    def test_v3_previous_must_match_the_v3_schema(self):
        """KG-WP-reportfix: v3 is read as history, but validated against v3: a v4-shaped file labelled 3 is refused."""
        self.rewrite_prev(lambda d: d.__setitem__("schema_version", 3))
        code, _, err = self.diff()
        self.assertEqual(code, 2)
        self.assertIn("2026-11-21.json does not match the current schema for schema_version 3", err)

    def test_v3_previous_is_diffed(self):
        from test_import_snapshot import v3_of
        path = os.path.join(self.hist, "2026-11-21.json")
        with open(path, encoding="utf-8") as fh:
            v3 = v3_of(json.load(fh))
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(v3, fh)
        code, doc, err = self.diff()
        self.assertEqual(code, 0, err)
        d = doc["day_diff"]
        self.assertEqual((d["status"], d["previous_date"]), ("ok", "2026-11-21"))
        rs = {c["slug"]: c for c in d["characters"]}["arcanet-runestorm"]
        self.assertEqual(rs["level"], {"from": 46, "to": 47})  # the rest is diffed as before
        for c in d["characters"]:
            self.assertIn("wayscribe", c["not_compared"]); self.assertIsNone(c["wayscribe"])
        from waypoint import schema_check
        schema_check.validate_or_raise(doc, ds.SCHEMA)

    def test_real_v1_snapshot_fails_with_both_versions(self):
        """The shape the first live PC run produced (177c40f): valid v1, never diffed by v2."""
        v1 = os.path.join(FIX, "v1_baseline")
        with open(os.path.join(v1, "2026-11-23.json"), encoding="utf-8") as fh:
            doc = json.load(fh)
        from waypoint import schema_check
        self.assertEqual(schema_check.errors_for(doc, schema_check.load_schema("v1/daily-snapshot.schema.json")), [])
        code, _, err = run("--date", "2026-11-24", "--input", self.inp, "--history", v1, "--stdout")
        self.assertEqual(code, 2)
        self.assertIn("2026-11-23.json is schema_version 1; this build reads and writes schema_version 6", err)

    def test_real_v3_baseline_is_diffed_and_left_unchanged(self):
        """KG-WP-reportfix: a v4 run on a history folder of v3 days (the live 2026-11-23 .. 12-01) diffs,
        validates, and never rewrites the v3 file."""
        import hashlib
        hist = os.path.join(self.tmp, "v3hist")
        shutil.copytree(os.path.join(FIX, "v3_baseline"), hist)
        path = os.path.join(hist, "2026-11-23.json")
        with open(path, "rb") as fh:
            before = fh.read()
        code, out, err = run("--date", "2026-11-24", "--input", self.inp, "--history", hist, "--stdout")
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        from waypoint import schema_check
        schema_check.validate_or_raise(doc, ds.SCHEMA)
        d = doc["day_diff"]
        self.assertEqual((doc["schema_version"], d["status"], d["previous_date"], d["previous_sha256"]),
                         (6, "ok", "2026-11-23", hashlib.sha256(before).hexdigest()))
        self.assertTrue(d["characters"])
        for c in d["characters"]:
            self.assertIn("wayscribe", c["not_compared"]); self.assertIsNone(c["wayscribe"])
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(), before)
        self.assertEqual(os.listdir(hist), ["2026-11-23.json"])

    def test_pc_json_other_version_fails(self):
        doc = self.diff()[1]; doc["schema_version"] = 1
        path = os.path.join(self.tmp, "pc.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        code, _, err = run("--date", "2026-11-23", "--pc-json", path, "--history", self.hist, "--stdout")
        self.assertEqual(code, 2); self.assertIn("schema_version 1; this build reads schema_version 6", err)

    def test_v2_pc_json_is_rejected(self):
        """Review T-003 #11: the real deploy case, output of the old (v2) PC zip."""
        v2 = os.path.join(HERE, "fixtures", "tracked_items", "v2_baseline", "2026-11-22.json")
        code, _, err = run("--date", "2026-11-22", "--pc-json", v2, "--history", self.hist, "--stdout")
        self.assertEqual(code, 2)
        self.assertIn("2026-11-22.json is schema_version 2; this build reads schema_version 6. "
                      "Rebuild the PC bundle output with the current zip.", err)

    def test_old_shape_same_version_fails(self):
        self.rewrite_prev(lambda d: d.__setitem__("ah_writs", None))  # pre-item-2 shape
        code, _, err = self.diff()
        self.assertEqual(code, 2); self.assertIn("current schema", err)

    def test_date_must_match_file_name(self):
        """Review #3: a doc dated 2026-12-25 saved as 2026-11-21.json is refused."""
        self.rewrite_prev(lambda d: d.__setitem__("date", "2026-12-25"))
        code, _, err = self.diff()
        self.assertEqual(code, 2)
        self.assertIn("2026-11-21.json says date '2026-12-25'; the file name says 2026-11-21", err)

    def test_impossible_date_file_fails(self):
        for name in ("2026-11-00.json", "2026-02-30.json", "2026-13-01.json"):
            path = os.path.join(self.hist, name)
            shutil.copy(os.path.join(self.hist, "2026-11-21.json"), path)
            code, _, err = self.diff()
            self.assertEqual(code, 2, name); self.assertIn(f"{name}: {name[:-5]} is not a real date", err)
            os.remove(path)

    def test_unreadable_fails(self):
        with open(os.path.join(self.hist, "2026-11-21.json"), "w") as fh:
            fh.write("{")
        self.assertEqual(self.diff()[0], 2)


class Flow(Base):
    """PC prints characters; the box adds ah_writs + day_diff from --pc-json."""

    def pc_json(self, date="2026-11-23"):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ds.pc_main(["--input", self.inp, "--date", date]), 0)
        path = os.path.join(self.tmp, "pc.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(buf.getvalue())
        return path

    def test_pc_json_equals_direct_run(self):
        direct = self.diff("--prices", PRICES)[1]
        code, out, err = run("--date", "2026-11-23", "--input", "/nonexistent", "--pc-json", self.pc_json(),
                             "--history", self.hist, "--prices", PRICES, "--stdout")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), direct)

    def test_pc_json_wrong_date_fails(self):
        path = self.pc_json(date="2026-11-22")
        code, _, err = run("--date", "2026-11-23", "--pc-json", path, "--history", self.hist, "--stdout")
        self.assertEqual(code, 2); self.assertIn("2026-11-22", err)

    def test_daily_rerun_is_idempotent(self):
        out = os.path.join(self.tmp, "snapshots")
        shutil.copytree(self.hist, out)
        args = ("--date", "2026-11-23", "--input", self.inp, "--out", out)
        self.assertIn("written", run(*args)[1])
        self.assertIn("unchanged", run(*args)[1])  # today's own file is never its own baseline
        nxt = run("--date", "2026-11-24", "--input", self.inp, "--out", out)
        self.assertEqual(nxt[0], 0, nxt[2])
        with open(os.path.join(out, "2026-11-24.json"), encoding="utf-8") as fh:
            d = json.load(fh)["day_diff"]
        self.assertEqual((d["previous_date"], [c["changed"] for c in d["characters"]]),
                         ("2026-11-23", [False, False, False, False]))


if __name__ == "__main__":
    unittest.main()
