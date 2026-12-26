"""T-003: tracked item counts (Rugged Leather 8170) per character. Synthetic fixtures only."""
import builtins, json, os, shutil, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from waypoint import daily_snapshot as ds, tracked_items  # noqa: E402
from waypoint.schema_check import errors_for, load_schema  # noqa: E402
from _symlinks import can_symlink, require_symlinks  # noqa: E402  (D-010: skip only where symlinks cannot be made)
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

    def test_no_inventory_scan_is_all_unknown_rows(self):
        """Review T-003 #7: no inventory entry -> rows stay (all unknown) so a goal never vanishes."""
        _, rows = self.rows()
        rl = self.item(rows, "testu-noinv")
        self.assertEqual((rl["bags"], rl["bank"], rl["mail"], rl["total"], rl["total_status"], rl["unknown"],
                          rl["bank_stale"], rl["bags_scanned_ct"]),
                         (None, None, None, None, "unknown", ["bags", "bank", "mail"], None, None))
        self.assertIn("No Mastercraft inventory scan", rl["note"])
        self.assertNotIn("tracked_items", rows["testu-noinv"]["missing"])

    def test_not_in_mastercraft_is_null_with_reason(self):
        doc = ds.build("2026-11-23", self.inp, history_dir=self.hist, tracked_items_path=CONFIG,
                       characters=(("Testn", "Ever"),))
        c = doc["characters"][0]
        self.assertIsNone(c["tracked_items"]); self.assertIn("not in Mastercraft", c["missing"]["tracked_items"])


class StaleBank(Base):
    def test_bank_older_than_7_days_is_stale(self):
        _, rows = self.rows()  # bank 2026-11-15 09:00 CT, report 2026-11-23: 8 days
        rl = self.item(rows, "testo-stale")
        self.assertTrue(rl["bank_stale"]); self.assertIn("more than 7 days old", rl["note"])

    def test_exactly_7_days_is_not_stale(self):
        _, rows = self.rows(date="2026-11-22")
        self.assertFalse(self.item(rows, "testo-stale")["bank_stale"])


class StaleBoundaries(unittest.TestCase):
    """Review #11: stale = report date minus the bank scan's CT calendar date > 7,
    checked next to CT midnight and across the 1 Nov 2026 DST change."""

    def stale(self, scan_ct, report):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        t = int(datetime.fromisoformat(scan_ct).replace(tzinfo=ZoneInfo("America/Chicago")).timestamp())
        inv = {"bags": {}, "bagsScanned": t, "bank": {8170: 1}, "bankScanned": t}
        cfg = {"items": [{"item_id": 8170, "name": "Rugged Leather", "targets": []}]}
        return tracked_items.for_character(inv, "inv", cfg, report, lambda item: [])[0][0]["bank_stale"]

    def test_midnight(self):
        self.assertFalse(self.stale("2026-11-16 00:00", "2026-11-23"))
        self.assertFalse(self.stale("2026-11-16 23:59", "2026-11-23"))
        self.assertTrue(self.stale("2026-11-15 23:59", "2026-11-23"))
        self.assertTrue(self.stale("2026-11-15 00:01", "2026-11-23"))

    def test_across_dst_end(self):  # CDT -> CST on 2026-11-01
        self.assertFalse(self.stale("2026-10-31 23:30", "2026-11-07"))
        self.assertTrue(self.stale("2026-10-31 23:30", "2026-11-08"))
        self.assertFalse(self.stale("2026-11-01 00:30", "2026-11-08"))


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
        # review #7: the text says the total is partial and the bank scan stale
        self.assertEqual(t["text"], "Rugged Leather banked: 65 / 50 (partial: no mail scan; bank scan >7 days old)")

    def cfg(self, targets, name=None):
        with open(CONFIG, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["items"][0]["targets"] = targets
        if name:
            doc["items"][0]["name"] = name
        path = os.path.join(self.tmp, "cfg.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        return path

    def test_unknown_total_keeps_target_unknown(self):
        _, rows = self.rows(config=self.cfg([{"character": "Testi Nobank", "goal": 100}]))
        t = self.item(rows, "testi-nobank")["target"]
        self.assertEqual((t["have"], t["remaining"], t["met"], t["text"]),
                         (None, None, None, "Rugged Leather banked: unknown / 100"))

    def test_no_scan_keeps_the_goal(self):
        _, rows = self.rows(config=self.cfg([{"character": "Testu Noinv", "goal": 600}]))
        t = self.item(rows, "testu-noinv")["target"]
        self.assertEqual((t["goal"], t["have"], t["text"]), (600, None, "Rugged Leather banked: unknown / 600"))

    def test_second_matching_target_warns(self):
        """Review #6: name + GUID both match one character -> first wins, warning names the rest."""
        doc, rows = self.rows(config=self.cfg([{"character": "Testa Banker", "goal": 800},
                                               {"guid": "Player-0000-0000F001", "goal": 300}]))
        self.assertEqual(self.item(rows, "testa-banker")["target"]["goal"], 800)
        dup = [w["text"] for w in doc["warnings"] if w["code"] == "target_duplicate"]
        self.assertEqual(dup, ["Rugged Leather (8170): 2 targets match Testa Banker; using the first "
                               "(Testa Banker, goal 800), ignoring a GUID target goal 300"])
        self.assertNotIn("Player-", json.dumps(doc))

    def test_same_target_twice_is_a_config_error(self):
        code, _, err = run("--date", "2026-11-23", "--input", self.inp, "--stdout", "--tracked-items",
                           self.cfg([{"character": "Testa Banker", "goal": 8}, {"character": "Testa Banker", "goal": 9}]))
        self.assertEqual(code, 2); self.assertIn("tracked items config: an item has two targets for one character", err)
        self.assertNotIn("Testa", err)

    def test_caps_line_up(self):
        """Review #8: the longest allowed name and goal with both qualifiers still validates."""
        _, rows = self.rows(config=self.cfg([{"guid": "Player-0000-0000F002", "goal": 1000000}], name="N" * 60))
        t = self.item(rows, "testo-stale")["target"]
        self.assertTrue(t["text"].endswith("/ 1000000 (partial: no mail scan; bank scan >7 days old)"))
        self.assertLessEqual(len(t["text"]), 160)
        for bad in ({"name": "N" * 61}, {"goal": 1000001}):
            with open(CONFIG, encoding="utf-8") as fh:
                doc = json.load(fh)
            doc["items"][0].update({k: v for k, v in bad.items() if k == "name"})
            if "goal" in bad:
                doc["items"][0]["targets"] = [{"character": "X Y", "goal": bad["goal"]}]
            self.assertTrue(errors_for(doc, load_schema(tracked_items.SCHEMA)), bad)
        both = {"format": "waypoint-tracked-items", "schema_version": 1, "items": [
            {"item_id": 1, "name": "X", "targets": [{"character": "X Y", "guid": "Player-0000-1", "goal": 1}]}]}
        self.assertTrue(errors_for(both, load_schema(tracked_items.SCHEMA)))  # one of character/guid, in the schema

    def test_polestar_key_is_never_a_name(self):
        """Review #10: a Polestar entry without a saved name stays unnamed and matches no target."""
        from waypoint import lua_sv, sv_characters
        ps = lua_sv.parse_text('''PolestarDB = { ["alts"] = { ["chars"] = {
            ["Testp Keyonly-Somewhere"] = { ["level"] = 5, ["seen"] = 5 },
            ["Testq Named"] = { ["name"] = "Testq Named", ["level"] = 6, ["seen"] = 5 },
        } } }''')
        cfg = tracked_items.load(self.cfg([{"character": "Testp Keyonly", "goal": 5}]))
        rows, warnings = sv_characters.build_characters_full(
            {"Polestar": ps}, ds._BundledCompanion.slug_of, writs=[], tracked_config=cfg, report_date="2026-11-23",
            characters=(("Testp", "Keyonly"), ("Testq", "Named")))
        self.assertEqual([(r["sources"], r["display_name"]) for r in rows], [([], None), (["Polestar"], "Testq Named")])
        self.assertEqual({w["code"] for w in warnings}, {"tracked_character_not_found", "target_character_not_found"})

    def ps_build(self, lua, targets, characters):
        from waypoint import lua_sv, sv_characters
        ps = lua_sv.parse_text(lua)
        cfg = tracked_items.load(self.cfg(targets))
        return sv_characters.build_characters_full(
            {"Polestar": ps}, ds._BundledCompanion.slug_of, writs=[], tracked_config=cfg, report_date="2026-11-23",
            characters=characters)

    def test_polestar_name_realm_key_with_name(self):
        """Re-check #10: an older "Name-Realm" key that saved `name` is found by that name,
        matches targets and gives display_name (none of it from the key)."""
        rows, warnings = self.ps_build('''PolestarDB = { ["alts"] = { ["chars"] = {
            ["Testr Realmed-Oldrealm"] = { ["name"] = "Testr Realmed", ["level"] = 7, ["seen"] = 5 },
        } } }''', [{"character": "Testr Realmed", "goal": 5}], (("Testr", "Realmed"),))
        r = rows[0]
        self.assertEqual((r["sources"], r["display_name"], r["level"]), (["Polestar"], "Testr Realmed", 7))
        self.assertEqual(warnings, [])  # target matched, character found
        self.assertIsNone(r["tracked_items"])  # Polestar has no inventory; Mastercraft-only field
        self.assertNotIn("Oldrealm", json.dumps(rows))

    def test_polestar_key_without_name_is_lookup_only(self):
        rows, warnings = self.ps_build('''PolestarDB = { ["alts"] = { ["chars"] = {
            ["Tests Keyonly"] = { ["level"] = 4, ["seen"] = 5 },
            ["Testt Short"] = { ["name"] = "Testt", ["level"] = 3, ["seen"] = 5 },
        } } }''', [{"character": "Tests Keyonly", "goal": 5}], (("Tests", "Keyonly"), ("Testt", "Short")))
        # found by exact key, but unnamed: no display_name, and the key never matches a target
        self.assertEqual([(r["sources"], r["display_name"], r["level"]) for r in rows],
                         [(["Polestar"], None, 4), (["Polestar"], None, 3)])  # a first-name-only `name` is not a full name
        self.assertEqual([w["code"] for w in warnings], ["target_character_not_found"])

    def test_guid_targets_never_printed(self):
        doc, _ = self.rows(config=self.cfg([{"character": "Testa Banker", "goal": 8},
                                            {"guid": "Player-0000-0000FFFF", "goal": 3}]))
        self.assertTrue(any("a GUID target" in w["text"] for w in doc["warnings"]))
        self.assertNotIn("Player-", json.dumps(doc["warnings"]))
        with self.assertRaises(tracked_items.TrackedConfigError) as cm:
            tracked_items.load(self.cfg([{"guid": "Player-0000-0000FFFF", "goal": 3},
                                         {"guid": "Player-0000-0000FFFF", "goal": 4}]))
        self.assertNotIn("Player-", str(cm.exception))

    def test_scan_time_without_container_is_unknown_not_zero(self):
        with open(self.lua, encoding="utf-8") as fh:
            text = fh.read()
        old = '\t\t\t["bank"] = {\n\t\t\t\t[8170] = 500,\n\t\t\t},\n'
        self.assertIn(old, text)
        with open(self.lua, "w", encoding="utf-8") as fh:
            fh.write(text.replace(old, ""))
        os.utime(self.lua, (MTIME, MTIME))
        _, rows = self.rows()
        self.assertIsNone(self.item(rows, "testa-banker")["bank"])

    def test_polestar_name_collision_is_pinned(self):
        """Two entries saving one name: newest `seen` wins (ties: lowest key), with a warning."""
        lua = '''PolestarDB = { ["alts"] = { ["chars"] = {
            ["Testc Twice-Oldrealm"] = { ["name"] = "Testc Twice", ["level"] = 2, ["seen"] = %s },
            ["Testc Twice"] = { ["name"] = "Testc Twice", ["level"] = 9, ["seen"] = 5 },
        } } }'''
        for old_seen, level, kept, dropped in ((1, 9, "Testc Twice", "Testc Twice-Oldrealm"),
                                               (8, 2, "Testc Twice-Oldrealm", "Testc Twice"),
                                               (5, 9, "Testc Twice", "Testc Twice-Oldrealm")):  # tie: lowest key
            rows, warnings = self.ps_build(lua % old_seen, [], (("Testc", "Twice"),))
            self.assertEqual(rows[0]["level"], level, old_seen)
            self.assertEqual(warnings, [{"section": "characters", "code": "polestar_name_collision",
                                         "text": "Polestar saved 2 entries named Testc Twice: using the newest, "
                                                 "ignoring 1 older (keys not printed: they can be GUIDs)."}])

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

    def test_default_roster_is_the_synthetic_example_without_a_local_file(self):
        from unittest import mock
        with mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", os.path.join(self.tmp, "absent.json")):
            self.assertEqual(tracked_items.load_characters(),
                             (("Testa", "Banker"), ("Testo", "Stale"), ("Testi", "Nobank"), ("Testu", "Noinv"),
                              ("Testn", "Ever")))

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
            self.assertEqual(code, 2, chars); self.assertIn("tracked characters config: ", err)
            self.assertNotIn("roster.json", err); self.assertNotIn("Testa", err)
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
    def test_default_config_is_rugged_leather_without_a_target(self):  # the 600 target is retired (Lead 2026-12-07)
        cfg = tracked_items.load()
        self.assertEqual([(i["item_id"], i["name"]) for i in cfg["items"]], [(8170, "Rugged Leather")])
        self.assertEqual(cfg["items"][0]["targets"], [])

    def test_cli_override(self):
        inp = fixture_copy("full", self.tmp)
        code, out, err = run("--date", "2026-11-23", "--input", inp, "--tracked-items", CONFIG, "--stdout")
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertEqual((doc["tracked_items_config"]["file"], doc["tracked_items_config"]["item_ids"]),
                         ("tracked_items.json", [8170, 4304]))
        self.assertEqual({w["code"] for w in doc["warnings"]},  # synthetic targets; Garanley not in this fixture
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
            self.assertEqual(code, 2); self.assertIn("tracked items config: invalid", err)
            self.assertNotIn("bad.json", err)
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
        self.assertEqual((got["characters"], got["warnings"][:len(doc["warnings"])], got["tracked_items_config"]),
                         (doc["characters"], doc["warnings"], doc["tracked_items_config"]))
        # review #5: this PC output used other configs than the box -> loud warnings, one per config
        extra = got["warnings"][len(doc["warnings"]):]
        self.assertEqual([w["code"] for w in extra], ["pc_config_mismatch"] * 2)
        self.assertTrue(all(w["text"].startswith("PC/BOX CONFIG MISMATCH") for w in extra))
        self.assertIn("tracked-items", extra[0]["text"]); self.assertIn("tracked-characters", extra[1]["text"])

    def test_pc_json_with_box_configs_has_no_mismatch(self):
        inp = fixture_copy("full", self.tmp)
        code, out, err = run("--date", "2026-11-23", "--input", inp, "--stdout")
        self.assertEqual(code, 0, err)
        path = os.path.join(self.tmp, "pc.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(out)
        code, out, err = run("--date", "2026-11-23", "--pc-json", path, "--history", self.hist, "--stdout")
        self.assertEqual(code, 0, err)
        self.assertNotIn("pc_config_mismatch", out)

    def test_config_errors_name_the_file_only(self):
        """Review #9: an OSError message carries the full path; LED-59: no path, file name or strerror is printed."""
        absent = os.path.join(self.tmp, "somedir", "absent.json")
        code, _, err = run("--date", "2026-11-23", "--input", self.inp, "--tracked-items", absent, "--stdout")
        self.assertEqual(code, 2)
        self.assertIn("tracked items config: unreadable", err)
        self.assertNotIn(self.tmp, err); self.assertNotIn("somedir", err); self.assertNotIn("absent.json", err)
        self.assertNotIn("No such file", err)
        code, _, err = run("--date", "2026-11-23", "--input", self.inp, "--tracked-characters", absent, "--stdout")
        self.assertEqual(code, 2); self.assertNotIn("somedir", err); self.assertNotIn("absent.json", err)
        self.assertIn("tracked characters config: unreadable", err)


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
                           "total": {"from": 510, "to": 560, "delta": 50},
                           "total_status": {"from": "ok", "to": "ok"}}])
        self.assertTrue(rows["testa-banker"]["changed"])
        self.assertEqual(rows["testi-nobank"]["tracked_items"], [])
        self.assertEqual(rows["testu-noinv"]["tracked_items"], [])  # unknown on both days

    def _swap(self, old, new, date):
        with open(self.lua, encoding="utf-8") as fh:
            text = fh.read()
        with open(self.lua, "w", encoding="utf-8") as fh:
            fh.write(text.replace(old, new, 1))
        os.utime(self.lua, (MTIME, MTIME))
        ds.write(self.build(date=date), self.hist)
        with open(self.lua, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.utime(self.lua, (MTIME, MTIME))

    def test_partial_vs_complete_is_not_comparable(self):
        """Review #3: a first mail scan is not a gain. Testo had no mail scan; give it one 'today'."""
        with open(self.lua, encoding="utf-8") as fh:
            text = fh.read()
        ds.write(self.build(date="2026-11-22"), self.hist)
        marker = '["bankScanned"] = 1794754800,'
        self.assertIn(marker, text)
        with open(self.lua, "w", encoding="utf-8") as fh:
            fh.write(text.replace(marker, marker + ' ["mail"] = { [8170] = 9 }, ["mailScanned"] = 1795395600,', 1))
        os.utime(self.lua, (MTIME, MTIME))
        d = self.build()["day_diff"]
        row = {c["slug"]: c for c in d["characters"]}["testo-stale"]
        self.assertEqual(row["tracked_items"][0]["total"], {"from": 65, "to": 74, "delta": None})
        self.assertEqual(row["tracked_items"][0]["total_status"], {"from": "partial", "to": "ok"})
        self.assertEqual(row["tracked_items"][0]["mail"], {"from": None, "to": 9})
        self.assertFalse(row["changed"])  # nothing known on both days moved

    def test_items_on_one_day_are_listed(self):
        """Review #4: an item only in one day's config is listed, not silently dropped."""
        one = os.path.join(self.tmp, "one.json")
        with open(CONFIG, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["items"] = doc["items"][:1]
        with open(one, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        ds.write(self.build(date="2026-11-22"), self.hist)  # 8170 + 4304
        d = self.build(config=one)["day_diff"]  # 8170 only
        row = {c["slug"]: c for c in d["characters"]}["testa-banker"]
        self.assertEqual(row["tracked_items_one_day"], [{"item_id": 4304, "name": "Thick Leather", "present_on": "previous"}])
        self.assertEqual(row["tracked_items"], [])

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
        self.assertIn("2026-11-22.json is schema_version 2; this build reads and writes schema_version 6", err)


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
            self.assertEqual(doc["schema_version"], 6)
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
                for real in ("Arbrook", "Rosandale"):
                    self.assertNotIn(real, text, f)
                # GUIDs use the synthetic realm id 0000 only (the real one is never spelled here)
                import re
                self.assertEqual(set(re.findall(r"Player-(\d+)-", text)) - {"0000"}, set(), f)


if __name__ == "__main__":
    unittest.main()


class PcOverrides(unittest.TestCase):
    def test_pc_overrides_must_be_the_named_config_files(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        tmp = tempfile.mkdtemp()
        try:
            inp = os.path.join(tmp, "acct")
            shutil.copytree(os.path.join(FIX, "SavedVariables"), os.path.join(inp, "SavedVariables"))
            readme = os.path.join(tmp, "README.md")
            with open(readme, "w", encoding="utf-8") as fh:
                fh.write("not a config")
            link = os.path.join(tmp, "tracked_items.json")
            if can_symlink():  # else only the link case is skipped (D-010)
                os.symlink(CONFIG, link)
            for flag, path in (("--tracked-items", readme), ("--tracked-characters", readme), ("--tracked-items", link)):
                with self.subTest(flag=flag, path=os.path.basename(path)):
                    if path == link:
                        require_symlinks(self)
                    out, err = io.StringIO(), io.StringIO()
                    with redirect_stdout(out), redirect_stderr(err):
                        code = ds.pc_main(["--input", inp, "--date", "2026-11-23", flag, path])
                    self.assertEqual((code, out.getvalue()), (2, ""), (flag, path))
                    self.assertIn("must be a regular file named", err.getvalue())
        finally:
            shutil.rmtree(tmp)


GUID_A = "Player-0000-0000F0A1"


class ConstantConfigErrors(unittest.TestCase):
    """LED-59: every TrackedConfigError is purely constant text: no path, file name, character name, GUID,
    item_id or raw strerror / JSON / schema message. TrackedConfigDenied passes through unchanged."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def write(self, name, data):
        path = os.path.join(self.tmp, "Zzyzxdir", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data if isinstance(data, bytes) else json.dumps(data).encode())
        return path

    def fails(self, call, path, want, *leaks):
        with self.assertRaises(tracked_items.TrackedConfigError) as cm:
            call(path)
        text = str(cm.exception)
        self.assertNotIsInstance(cm.exception, tracked_items.TrackedConfigDenied)
        self.assertEqual(text, want)
        self.assertIsNone(cm.exception.__cause__)
        for leak in (self.tmp, "Zzyzxdir", os.path.basename(path), *leaks):
            self.assertNotIn(leak, text)

    @staticmethod
    def items(*items):
        return {"format": "waypoint-tracked-items", "schema_version": 1, "items": list(items)}

    @staticmethod
    def roster(*chars):
        return {"format": "waypoint-tracked-characters", "schema_version": 1,
                "characters": [{"name": n, "surname": s} for n, s in chars]}

    def test_items_unreadable_or_invalid(self):
        absent = os.path.join(self.tmp, "Zzyzxdir", "Zzyzxabsent.json")
        folder = os.path.join(self.tmp, "Zzyzxdir"); os.makedirs(folder, exist_ok=True)
        for case, path in (("missing", absent), ("directory", folder),
                           ("not json", self.write("Zzyzxbad.json", b"{")),
                           ("not utf-8", self.write("Zzyzxutf.json", bytes([255, 254]) + b"{}")),
                           ("schema", self.write("Zzyzxschema.json", self.items({"item_id": "Zzyzxid", "name": "Alpha"})))):
            with self.subTest(case=case):
                want = "tracked items config: unreadable" if case in ("missing", "directory") else "tracked items config: invalid"
                self.fails(tracked_items.load, path, want, "Zzyzxid", "No such file", "Expecting", "directory")

    def test_items_duplicate_item_id(self):
        doc = self.items({"item_id": 61999, "name": "Alpha", "targets": []},
                         {"item_id": 61999, "name": "Beta", "targets": []})
        self.fails(tracked_items.load, self.write("Zzyzxdup.json", doc), "tracked items config: an item is listed twice",
                   "61999", "Alpha", "Beta")

    def test_items_target_missing_or_both_character_and_guid(self):
        for case, target in (("missing", {"goal": 5}), ("both", {"character": "Alpha Beta", "guid": GUID_A, "goal": 5})):
            with self.subTest(case=case):  # the schema oneOf rejects these first: constant "invalid"
                doc = self.items({"item_id": 61999, "name": "Alpha", "targets": [target]})
                self.fails(tracked_items.load, self.write("Zzyzxtarget.json", doc),
                           "tracked items config: invalid",
                           "61999", "Alpha", GUID_A, "F0A1")

    def test_items_duplicate_target_character_or_guid(self):
        for case, t in (("character", {"character": "Alpha Beta"}), ("guid", {"guid": GUID_A})):
            with self.subTest(case=case):
                doc = self.items({"item_id": 61999, "name": "Alpha",
                                  "targets": [dict(t, goal=5), dict(t, goal=6)]})
                self.fails(tracked_items.load, self.write("Zzyzxtwice.json", doc),
                           "tracked items config: an item has two targets for one character",
                           "61999", "Alpha", "Beta", GUID_A, "F0A1")

    def test_characters_unreadable_invalid_empty_or_duplicate(self):
        absent = os.path.join(self.tmp, "Zzyzxdir", "Zzyzxabsent.json")
        cases = (("missing", absent, "tracked characters config: unreadable"),
                 ("not json", self.write("Zzyzxbad.json", b"{"), "tracked characters config: invalid"),
                 ("schema", self.write("Zzyzxschema.json", {"format": "Zzyzxfmt"}), "tracked characters config: invalid"),
                 ("empty", self.write("Zzyzxempty.json", self.roster()), "tracked characters config: no characters listed"),
                 ("duplicate", self.write("Zzyzxdup.json", self.roster(("Alpha", "Beta"), ("Alpha", "Beta"))),
                  "tracked characters config: a character is listed twice"))
        for case, path, want in cases:
            with self.subTest(case=case):
                self.assertTrue(want.startswith("tracked characters config"))
                self.fails(tracked_items.load_characters, path, want, "Alpha", "Beta", "Zzyzxfmt", "No such file")

    def unreadable(self, path):
        """Yield once per way to deny reading path: chmod 0 only where it really denies (not root, not Windows), and
        always an open of exactly path raising PermissionError. Each is undone before the next."""
        if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() != 0:
            os.chmod(path, 0)
            try:
                try:
                    open(path, "rb").close()
                except PermissionError:
                    yield "chmod"
            finally:
                os.chmod(path, 0o600)
        real = builtins.open
        def deny(file, *a, **kw):
            if file == path:
                raise PermissionError(13, "Permission denied", path)
            return real(file, *a, **kw)
        with mock.patch.object(builtins, "open", deny):  # guarded_fs.open looks builtins.open up at call time
            yield "mock"

    def test_unreadable_regular_file_and_non_utf8_characters(self):
        self.fails(tracked_items.load_characters, self.write("Zzyzxutf.json", bytes([255, 254]) + b"{}"),
                   "tracked characters config: invalid", "codec", "0xff", "utf")
        for call, label, doc in ((tracked_items.load, "tracked items", self.items({"item_id": 61999, "name": "Alpha", "targets": []})),
                                 (tracked_items.load_characters, "tracked characters", self.roster(("Alpha", "Beta")))):
            path = self.write("Zzyzxlocked.json", doc)
            call(path)  # readable and valid: the denied read below is the only cause
            for how in self.unreadable(path):
                with self.subTest(label=label, how=how):
                    self.fails(call, path, f"{label} config: unreadable", "Permission", "Errno", "13", "Alpha", "Beta")

    def test_denied_path_passes_through_unchanged(self):
        for call in (tracked_items.load, tracked_items.load_characters):
            with self.subTest(call=call.__name__):
                denied = os.path.join(self.tmp, ".codex", "Zzyzx.json")
                with self.assertRaises(tracked_items.TrackedConfigDenied) as cm:
                    call(denied)
                self.assertIn("CREDENTIAL_PATH_DENIED", str(cm.exception))
                self.assertNotIn(self.tmp, str(cm.exception))


class CharacterKeys(unittest.TestCase):
    """LED-67: tracked_items.load_character_keys reads the roster from WTF folder names (wtf_roster) or from the
    tracked characters config. Synthetic temp trees and configs only (ACCT_A, ACCT_B, 1001, Alpha, Beta, TestChar)."""

    BOTH = "tracked characters: pass wtf_root or tracked_characters_path, not both"
    ZIP = os.path.join(ROOT, "dist-pc", "waypoint-pc.zip")

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.wtf = os.path.join(self.tmp, "Zzyzxwtf", "WTF")
        for parts in (("Account", "ACCT_A", "1001", "Beta"), ("Account", "ACCT_A", "1002", "Alpha"),
                      ("Account", "ACCT_B", "1001", "Alpha"), ("Account", "ACCT_B", "1001", "TestChar")):
            os.makedirs(os.path.join(self.wtf, *parts))
        self.roster = os.path.join(self.tmp, "Zzyzxdir", "Zzyzxroster.json")
        os.makedirs(os.path.dirname(self.roster))
        with open(self.roster, "w", encoding="utf-8") as fh:
            json.dump(ConstantConfigErrors.roster(("Beta", "Two"), ("Alpha", "One"), ("TestChar", "Three")), fh)

    def leaks(self, text, *extra):
        for leak in (self.tmp, "Zzyzxwtf", "Zzyzxdir", "Zzyzxroster", "ACCT_A", "ACCT_B", "Alpha", "Beta",
                     "TestChar", *extra):
            self.assertNotIn(leak, text)

    def test_wtf_root_gives_sorted_deduplicated_opaque_keys(self):
        from waypoint import wtf_roster
        got = tracked_items.load_character_keys(wtf_root=self.wtf)
        self.assertIsInstance(got, tuple)
        self.assertEqual(got, ("Alpha", "Beta", "TestChar"))
        self.assertEqual(got, wtf_roster.discover_characters(self.wtf))

    def test_tracked_characters_path_gives_sorted_deduplicated_full_names(self):
        got = tracked_items.load_character_keys(tracked_characters_path=self.roster)
        self.assertIsInstance(got, tuple)
        self.assertEqual(got, ("Alpha One", "Beta Two", "TestChar Three"))

    def test_neither_arg_falls_back_to_load_characters_default(self):
        from unittest import mock
        with mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", os.path.join(self.tmp, "absent.json")):
            got = tracked_items.load_character_keys()
            want = tuple(sorted({f"{n} {s}" for n, s in tracked_items.load_characters(None)}))
        self.assertIsInstance(got, tuple)
        self.assertEqual(got, want)
        self.assertEqual(got, ("Testa Banker", "Testi Nobank", "Testn Ever", "Testo Stale", "Testu Noinv"))

    def test_both_args_fail_closed_with_constant_text(self):
        for wtf_root, path in ((self.wtf, self.roster), ("", self.roster), (self.wtf, ""), ("", "")):
            with self.subTest(wtf_root=wtf_root == "", tracked_characters_path=path == ""):
                with self.assertRaises(tracked_items.TrackedConfigError) as cm:
                    tracked_items.load_character_keys(wtf_root=wtf_root, tracked_characters_path=path)
                self.assertEqual(str(cm.exception), self.BOTH)
                self.assertIsNone(cm.exception.__cause__)
                self.leaks(str(cm.exception))

    def test_bad_wtf_root_raises_wtf_roster_error_unchanged(self):
        from waypoint import wtf_roster
        missing = os.path.join(self.tmp, "Zzyzxabsent", "WTF")
        with self.assertRaises(wtf_roster.WtfRosterError) as direct:
            wtf_roster.discover_characters(missing)
        with self.assertRaises(wtf_roster.WtfRosterError) as cm:
            tracked_items.load_character_keys(wtf_root=missing)
        self.assertNotIsInstance(cm.exception, tracked_items.TrackedConfigError)
        self.assertIs(type(cm.exception), wtf_roster.WtfRosterError)
        self.assertEqual(str(cm.exception), str(direct.exception))
        self.leaks(str(cm.exception), "Zzyzxabsent")

    def test_bad_characters_config_keeps_constant_tracked_config_error(self):
        with self.assertRaises(tracked_items.TrackedConfigError) as cm:
            tracked_items.load_character_keys(tracked_characters_path=os.path.join(self.tmp, "Zzyzxdir", "Zzyzxno.json"))
        self.assertEqual(str(cm.exception), "tracked characters config: unreadable")

    def run_zip(self, code, *args):
        import subprocess
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"}
        for k in ("SYSTEMROOT", "SystemRoot"):  # Windows needs it to start Python
            if k in os.environ:
                env[k] = os.environ[k]
        return subprocess.run([sys.executable, "-B", "-I", "-c", code, self.ZIP, *args], cwd=self.tmp,
                              capture_output=True, text=True, env=env)

    def test_pc_zip_bundles_wtf_roster_and_serves_load_character_keys(self):
        code = ("import json, sys\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "import waypoint.tracked_items as ti, waypoint.wtf_roster as wr\n"
                "keys = ti.load_character_keys(wtf_root=sys.argv[2])\n"
                "print(json.dumps([list(keys), isinstance(keys, tuple), ti.__file__, wr.__file__, ROOT_ON_PATH]))\n"
                ).replace("ROOT_ON_PATH", repr(ROOT) + " in sys.path")
        r = self.run_zip(code, self.wtf)
        self.assertEqual(r.returncode, 0, r.stderr)
        keys, is_tuple, ti_file, wr_file, root_on_path = json.loads(r.stdout)
        self.assertEqual((keys, is_tuple, root_on_path), (["Alpha", "Beta", "TestChar"], True, False))
        for f in (ti_file, wr_file):
            self.assertIn("waypoint-pc.zip", f)

    def test_pc_zip_bad_wtf_root_raises_wtf_roster_error(self):
        code = ("import sys\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "import waypoint.tracked_items as ti, waypoint.wtf_roster as wr\n"
                "try:\n"
                "    ti.load_character_keys(wtf_root=sys.argv[2])\n"
                "except wr.WtfRosterError as e:\n"
                "    print(type(e).__name__, isinstance(e, ti.TrackedConfigError), str(e))\n")
        r = self.run_zip(code, os.path.join(self.tmp, "Zzyzxabsent", "WTF"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("WtfRosterError False wtf roster:"), r.stdout)
