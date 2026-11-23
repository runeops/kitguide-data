"""T-003: tracked item counts (Rugged Leather 8170) per character. Synthetic fixtures only."""
import json, os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from waypoint import daily_snapshot as ds, tracked_items  # noqa: E402
from waypoint.schema_check import errors_for, load_schema  # noqa: E402
from test_daily_snapshot import fixture_copy, run  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "tracked_items")
CONFIG = os.path.join(FIX, "tracked_items.json")
CHARS = (("Testa", "Banker"), ("Testo", "Stale"), ("Testi", "Nobank"), ("Testu", "Noinv"))
MTIME = 1795330800


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.inp = os.path.join(self.tmp, "acct")
        shutil.copytree(os.path.join(FIX, "SavedVariables"), os.path.join(self.inp, "SavedVariables"))
        os.utime(self.lua, (MTIME, MTIME))
        self.hist = os.path.join(self.tmp, "hist"); os.makedirs(self.hist)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    @property
    def lua(self):
        return os.path.join(self.inp, "SavedVariables", "Mastercraft.lua")

    def build(self, date="2026-11-23", config=CONFIG):
        return ds.build(date, self.inp, history_dir=self.hist, tracked_items_path=config, characters=CHARS)

    def rows(self, **kw):
        doc = self.build(**kw)
        return doc, {c["slug"]: c for c in doc["characters"]}

    def item(self, rows, slug, item_id=8170):
        return {t["item_id"]: t for t in rows[slug]["tracked_items"]}[item_id]


class Counts(Base):
    def test_counts_and_scan_times(self):
        _, rows = self.rows()
        rl = self.item(rows, "testa-banker")
        self.assertEqual((rl["bags"], rl["bank"], rl["mail"], rl["total"], rl["total_status"], rl["unknown"]),
                         (40, 500, 20, 560, "ok", []))
        self.assertEqual((rl["bags_scanned_ct"], rl["bank_scanned_ct"], rl["mail_scanned_ct"], rl["bank_stale"]),
                         ("2026-11-22 20:00 CT", "2026-11-21 10:00 CT", "2026-11-22 19:00 CT", False))
        tl = self.item(rows, "testa-banker", 4304)  # second configured item; scanned places give real zeros
        self.assertEqual((tl["bags"], tl["bank"], tl["mail"], tl["total"], tl["target"]), (3, 0, 0, 3, None))

    def test_unknown_bank_is_never_zero(self):
        _, rows = self.rows()
        rl = self.item(rows, "testi-nobank")
        self.assertEqual((rl["bags"], rl["bank"], rl["mail"], rl["total"], rl["total_status"], rl["unknown"], rl["bank_stale"]),
                         (7, None, 0, None, "unknown", ["bank"], None))
        self.assertIn("Total unknown", rl["note"]); self.assertIn("bank", rl["note"])

    def test_unknown_mail_gives_partial_total(self):
        _, rows = self.rows()
        rl = self.item(rows, "testo-stale")
        self.assertEqual((rl["mail"], rl["total"], rl["total_status"], rl["unknown"]), (None, 65, "partial", ["mail"]))

    def test_no_inventory_scan_is_null_with_reason(self):
        _, rows = self.rows()
        self.assertIsNone(rows["testu-noinv"]["tracked_items"])
        self.assertIn("No Mastercraft inventory scan", rows["testu-noinv"]["missing"]["tracked_items"])


class StaleBank(Base):
    def test_bank_older_than_7_days_is_stale(self):
        _, rows = self.rows()  # bank 2026-11-15 09:00 CT, report 2026-11-23: 8 days
        rl = self.item(rows, "testo-stale")
        self.assertTrue(rl["bank_stale"]); self.assertIn("more than 7 days old", rl["note"])

    def test_exactly_7_days_is_not_stale(self):
        _, rows = self.rows(date="2026-11-22")
        self.assertFalse(self.item(rows, "testo-stale")["bank_stale"])


class Targets(Base):
    def test_progress_by_saved_name(self):
        _, rows = self.rows()
        t = self.item(rows, "testa-banker")["target"]
        self.assertEqual((t["goal"], t["have"], t["remaining"], t["met"], t["text"]),
                         (800, 560, 240, False, "Rugged Leather banked: 560 / 800"))

    def test_progress_by_guid(self):
        _, rows = self.rows()
        t = self.item(rows, "testo-stale")["target"]
        self.assertEqual((t["goal"], t["have"], t["met"], t["remaining"]), (50, 65, True, 0))

    def test_unknown_total_keeps_target_unknown(self):
        cfg = os.path.join(self.tmp, "cfg.json")
        with open(CONFIG, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["items"][0]["targets"] = [{"character": "Testi Nobank", "goal": 100}]
        with open(cfg, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        _, rows = self.rows(config=cfg)
        t = self.item(rows, "testi-nobank")["target"]
        self.assertEqual((t["have"], t["remaining"], t["met"], t["text"]),
                         (None, None, None, "Rugged Leather banked: unknown / 100"))

    def test_missing_target_character_warns(self):
        doc, rows = self.rows()
        codes = {(w["code"], w["text"].split(" for ")[1].split(":")[0]) for w in doc["warnings"]}
        self.assertEqual(codes, {("target_character_not_found", "Missing Person"),
                                 ("target_character_not_tracked", "Testy Extra")})
        # never attached to anyone by guessing
        self.assertTrue(all(t["target"] is None for r in rows.values() for t in (r["tracked_items"] or [])
                            if t["item_id"] == 8170 and r["slug"] in ("testi-nobank",)))


ROSTER = os.path.join(FIX, "tracked_characters.json")


class Roster(Base):
    """config/tracked_characters.json replaces the hardcoded list (WAYPOINT.md roster)."""

    def test_default_roster_is_waypoint_md(self):
        self.assertEqual(tracked_items.load_characters(),
                         (("Arcanet", "Runestorm"), ("Arcanet", "Soulmender"), ("Arcanet", "Rootweaver"),
                          ("Arcanet", "Galefang"), ("Arcanet", "Oathforge")))

    def test_cli_roster_override_and_not_found_warning(self):
        code, out, err = run("--date", "2026-11-23", "--input", self.inp, "--tracked-items", CONFIG,
                             "--tracked-characters", ROSTER, "--stdout")
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertEqual([c["slug"] for c in doc["characters"]],
                         ["testa-banker", "testo-stale", "testi-nobank", "testu-noinv", "testn-ever"])
        self.assertEqual(doc["tracked_characters_config"]["file"], "tracked_characters.json")
        self.assertEqual(doc["tracked_characters_config"]["characters"][-1], "Testn Ever")
        nf = [w["text"] for w in doc["warnings"] if w["code"] == "tracked_character_not_found"]
        self.assertEqual(len(nf), 1); self.assertTrue(nf[0].startswith("Testn Ever is in the tracked-characters config"))
        never = doc["characters"][-1]
        self.assertEqual((never["sources"], never["tracked_items"]), ([], None))

    def test_bad_roster_fails(self):
        bad = os.path.join(self.tmp, "roster.json")
        for chars in ([], [{"name": "Testa", "surname": "Banker"}] * 2, [{"name": "Testa Banker", "surname": "X"}]):
            with open(bad, "w") as fh:
                json.dump({"format": "waypoint-tracked-characters", "schema_version": 1, "characters": chars}, fh)
            code, _, err = run("--date", "2026-11-23", "--input", self.inp, "--tracked-characters", bad, "--stdout")
            self.assertEqual(code, 2, chars); self.assertIn("tracked characters config roster.json", err)
        code, _, err = run("--date", "2026-11-23", "--input", self.inp, "--tracked-characters", "/x/secret/r.json", "--stdout")
        self.assertEqual(code, 2); self.assertIn("refusing --tracked-characters", err)

    def test_roster_not_with_pc_json(self):
        path = os.path.join(self.tmp, "pc.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(ds.dumps(self.build()))
        code, _, err = run("--date", "2026-11-23", "--pc-json", path, "--tracked-characters", ROSTER,
                           "--history", self.hist, "--stdout")
        self.assertEqual(code, 2); self.assertIn("--tracked-characters applies where", err)


class Config(Base):
    def test_default_config_is_rugged_leather_for_runestorm(self):
        cfg = tracked_items.load()
        self.assertEqual([(i["item_id"], i["name"]) for i in cfg["items"]], [(8170, "Rugged Leather")])
        self.assertEqual([(t.get("character"), t["goal"]) for t in cfg["items"][0]["targets"]], [("Arcanet Runestorm", 800)])

    def test_cli_override(self):
        inp = fixture_copy("full", self.tmp)
        code, out, err = run("--date", "2026-11-23", "--input", inp, "--tracked-items", CONFIG, "--stdout")
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertEqual((doc["tracked_items_config"]["file"], doc["tracked_items_config"]["item_ids"]),
                         ("tracked_items.json", [8170, 4304]))
        self.assertEqual({w["code"] for w in doc["warnings"]},  # synthetic targets; Galefang not in this fixture
                         {"target_character_not_found", "tracked_character_not_found"})
        code, out, _ = run("--date", "2026-11-23", "--input", inp, "--stdout")
        self.assertEqual(json.loads(out)["tracked_items_config"]["file"], "tracked_items.json (default)")

    def test_bad_config_fails(self):
        bad = os.path.join(self.tmp, "bad.json")
        for text in ("{", json.dumps({"format": "waypoint-tracked-items", "schema_version": 1,
                                      "items": [{"item_id": 8170, "name": "X", "targets": [{"goal": 5}]}]})):
            with open(bad, "w") as fh:
                fh.write(text)
            code, _, err = run("--date", "2026-11-23", "--input", self.inp, "--tracked-items", bad, "--stdout")
            self.assertEqual(code, 2); self.assertIn("tracked items config bad.json", err)
        code, _, err = run("--date", "2026-11-23", "--input", self.inp, "--tracked-items", "/x/.codex/t.json", "--stdout")
        self.assertEqual(code, 2); self.assertIn("refusing --tracked-items", err)

    def test_not_with_pc_json(self):
        doc = self.build()
        path = os.path.join(self.tmp, "pc.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(ds.dumps(doc))
        code, _, err = run("--date", "2026-11-23", "--pc-json", path, "--tracked-items", CONFIG,
                           "--history", self.hist, "--stdout")
        self.assertEqual(code, 2); self.assertIn("pass it to the PC run", err)
        code, out, err = run("--date", "2026-11-23", "--pc-json", path, "--history", self.hist, "--stdout")
        self.assertEqual(code, 0, err)
        got = json.loads(out)
        self.assertEqual((got["characters"], got["warnings"], got["tracked_items_config"]),
                         (doc["characters"], doc["warnings"], doc["tracked_items_config"]))


class DayDiff(Base):
    def test_tracked_counts_are_diffed(self):
        with open(self.lua, encoding="utf-8") as fh:
            text = fh.read()
        with open(self.lua, "w", encoding="utf-8") as fh:
            fh.write(text.replace("[8170] = 500,", "[8170] = 450,", 1))
        os.utime(self.lua, (MTIME, MTIME))
        ds.write(self.build(date="2026-11-22"), self.hist)
        with open(self.lua, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.utime(self.lua, (MTIME, MTIME))
        d = self.build()["day_diff"]
        self.assertEqual(d["previous_date"], "2026-11-22")
        rows = {c["slug"]: c for c in d["characters"]}
        self.assertEqual(rows["testa-banker"]["tracked_items"],
                         [{"item_id": 8170, "name": "Rugged Leather", "bags": {"from": 40, "to": 40},
                           "bank": {"from": 450, "to": 500}, "mail": {"from": 20, "to": 20},
                           "total": {"from": 510, "to": 560, "delta": 50}}])
        self.assertTrue(rows["testa-banker"]["changed"])
        self.assertEqual(rows["testi-nobank"]["tracked_items"], [])
        self.assertIn("tracked_items", rows["testu-noinv"]["not_compared"])

    def test_added_and_removed_characters(self):
        """'Present' = an addon saved the character that day; a roster row alone is not presence."""
        ds.write(ds.build("2026-11-22", self.inp, history_dir=self.hist, tracked_items_path=CONFIG,
                          characters=(("Testa", "Banker"), ("Testo", "Stale"), ("Testy", "Gone"))), self.hist)
        d = ds.build("2026-11-23", self.inp, history_dir=self.hist, tracked_items_path=CONFIG,
                     characters=(("Testa", "Banker"), ("Testi", "Nobank"), ("Testy", "Gone")))["day_diff"]
        self.assertEqual((d["added"], d["removed"]), (["testi-nobank"], ["testo-stale"]))

    def test_v2_baseline_is_rejected(self):
        """A real v2 snapshot (T-002 code at 03c1494, synthetic input) is never diffed by v3."""
        v2 = os.path.join(FIX, "v2_baseline")
        with open(os.path.join(v2, "2026-11-22.json"), encoding="utf-8") as fh:
            doc = json.load(fh)
        self.assertEqual(errors_for(doc, load_schema("v2/daily-snapshot.schema.json")), [])
        code, _, err = run("--date", "2026-11-23", "--input", self.inp, "--history", v2, "--stdout")
        self.assertEqual(code, 2)
        self.assertIn("2026-11-22.json is schema_version 2; this build reads and writes schema_version 3", err)


class PcZip(Base):
    def test_zip_carries_config_and_honours_override(self):
        import subprocess
        z = os.path.join(ROOT, "dist-pc", "waypoint-pc.zip")
        for extra, want in (([], [8170]), (["--tracked-items", CONFIG, "--tracked-characters", ROSTER], [8170, 4304])):
            r = subprocess.run([sys.executable, "-B", z, "--input", self.inp, "--date", "2026-11-23", *extra],
                               cwd=self.tmp, capture_output=True, env={"PATH": os.environ.get("PATH", "")})
            self.assertEqual(r.returncode, 0, r.stderr)
            doc = json.loads(r.stdout)
            self.assertEqual(doc["tracked_items_config"]["item_ids"], want)
            self.assertEqual(doc["schema_version"], 3)
            self.assertEqual(len(doc["tracked_characters_config"]["characters"]), 5)
            self.assertEqual(doc["tracked_characters_config"]["file"],
                             "tracked_characters.json" if extra else "tracked_characters.json (default)")


class SyntheticOnly(unittest.TestCase):
    def test_new_fixtures_have_no_real_names(self):
        for d, _, files in os.walk(FIX):
            for f in files:
                with open(os.path.join(d, f), encoding="utf-8") as fh:
                    text = fh.read()
                if f.endswith(".json") and '"ah_writs"' in text:
                    doc = json.loads(text); doc.pop("ah_writs")  # generated assumption text, not fixture data
                    text = json.dumps(doc)
                for real in ("Arcanet", "Runestorm", "Chungus", "Player-6931"):
                    self.assertNotIn(real, text, f)


if __name__ == "__main__":
    unittest.main()
