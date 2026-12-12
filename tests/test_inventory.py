"""Full inventory + equipped gear from Mastercraft and EllesmereUIBags_Alts (synthetic fixtures only)."""
import io, json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from waypoint import inventory as inv  # noqa: E402
from _symlinks import needs_symlinks  # noqa: E402  (D-010: skip only where symlinks cannot be made)
from waypoint.daily_snapshot import InputRefused  # noqa: E402
from waypoint.schema_check import errors_for, load_schema  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "inventory")
ROSTER = os.path.join(FIX, "tracked_characters.json")
DATE = "2026-11-25"


import test_tracked_characters_hygiene as hyg  # noqa: E402

setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the fixture roster's owner


def build(inp=FIX):
    return inv.build(DATE, inp, ROSTER)


def by_slug(doc):
    return {r["slug"]: r for r in doc["characters"]}


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = inv.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Build(unittest.TestCase):
    def setUp(self):
        self.doc = build()
        self.rows = by_slug(self.doc)

    def test_schema_and_status(self):
        self.assertEqual(errors_for(self.doc, load_schema(inv.SCHEMA)), [])
        self.assertEqual(self.doc["pc_status"], "ok")
        self.assertEqual([s["addon"] for s in self.doc["sources"]], ["Mastercraft", "EllesmereUIBags_Alts"])
        self.assertEqual(list(self.rows), ["testa-shaman", "testo-druid", "testi-hunter", "testn-ever"])

    def test_roster_only_and_no_guids(self):
        text = json.dumps(self.doc)
        self.assertNotIn("Testy", text)          # in Mastercraft, not in the roster
        self.assertNotIn("Testu", text)          # pre-0.10 EUI key, no full name
        self.assertNotIn("Player-0000", text)    # GUIDs are never output

    def test_mastercraft_first_then_ellesmere(self):
        a = self.rows["testa-shaman"]["places"]
        self.assertEqual((a["bags"]["source"], a["bank"]["source"], a["mail"]["source"]), ("Mastercraft",) * 3)
        self.assertEqual(a["auctions"]["source"], "EllesmereUIBags_Alts")  # auctions: EUI only
        self.assertEqual(a["auctions"]["items"], [{"item_id": 4304, "count": 10}])
        self.assertIn({"item_id": 8170, "count": 500}, a["bank"]["items"])
        h = self.rows["testi-hunter"]
        self.assertEqual(h["places"]["bags"]["source"], "EllesmereUIBags_Alts")
        self.assertEqual(h["equipped"]["source"], "EllesmereUIBags_Alts")
        self.assertEqual([(e["slot"], e["item_id"]) for e in h["equipped"]["items"]], [("Chest", 148), ("Ranged", 2504)])

    def test_unscanned_is_unknown_not_empty(self):
        d = self.rows["testo-druid"]["places"]
        for place in ("bank", "mail", "auctions"):
            self.assertEqual(d[place], {"status": "unscanned", "source": None, "scanned_ct": None, "items": None})
        self.assertIn("equipped", self.rows["testo-druid"]["missing"])
        self.assertEqual(self.rows["testn-ever"]["found_in"], [])
        self.assertEqual([w["code"] for w in self.doc["warnings"]], ["character_not_found"])

    def test_disagreements_listed_with_scan_times(self):
        dis = self.rows["testa-shaman"]["disagreements"]
        bank = [d for d in dis if d["place"] == "bank"]
        self.assertEqual(bank, [{"place": "bank", "item_id": 8170, "mastercraft": 500, "ellesmere": 20,
                                 "mastercraft_scanned_ct": "2026-11-21 10:00 CT",
                                 "ellesmere_scanned_ct": "2026-11-21 10:01 CT", "newer": "EllesmereUIBags_Alts"}])
        eq = [d for d in dis if d["place"] == "equipped"]
        self.assertEqual(eq, [{"place": "equipped", "item_id": 279855, "slot_id": 15,
                               "mastercraft_item_id": None, "ellesmere_item_id": 279855,
                               "mastercraft_scanned_ct": "2026-11-22 20:00 CT",
                               "ellesmere_scanned_ct": "2026-11-22 20:01 CT"}])
        self.assertFalse([d for d in dis if d["place"] == "bags"])  # 40 = 20 + 20 across two EUI slots

    def test_item_total(self):
        a = self.rows["testa-shaman"]
        self.assertEqual(inv.item_total(a, 8170),
                         {"bags": 40, "bank": 500, "mail": 20, "auctions": 0, "total": 560, "status": "ok"})
        self.assertEqual(inv.item_total(self.rows["testo-druid"], 8170)["status"], "unknown")
        b = json.loads(json.dumps(a))
        b["places"]["mail"] = {"status": "unscanned", "source": None, "scanned_ct": None, "items": None}
        t = inv.item_total(b, 8170)
        self.assertEqual((t["total"], t["status"]), (540, "partial"))


class Merge(unittest.TestCase):
    def place(self, t, counts):
        return {"scanned": t, "counts": counts}

    def eui(self, **places):
        base = {p: {"scanned": None, "counts": None} for p in inv.PLACES}
        base.update(places)
        return {"places": base, "equipped": None, "seen": 1}

    def test_ellesmere_fills_bank_and_mail(self):
        row = inv.merge_character("A", "B", "a-b", None, self.eui(bank=self.place(1795276900, {8170: 30}),
                                                                   mail=self.place(1795276900, {8170: 5})))
        self.assertEqual(row["places"]["bank"]["source"], "EllesmereUIBags_Alts")
        self.assertEqual(inv.item_total(row, 8170)["bank"], 30)
        self.assertEqual(row["places"]["bags"]["status"], "unscanned")

    def test_tracked_item_never_truncated(self):
        mc = {"inv": {"bags": {i: 1 for i in range(1, 60)} | {8170: 9}, "bagsScanned": 1795399200}}
        eui = self.eui(bags=self.place(1795399300, {i: 2 for i in range(1, 60)} | {8170: 4}))
        row = inv.merge_character("A", "B", "a-b", mc, eui, priority=frozenset({8170}))
        self.assertEqual(len(row["disagreements"]), inv.MAX_DISAGREEMENTS)
        self.assertEqual(row["disagreements"][0]["item_id"], 8170)
        self.assertEqual(row["disagreements_truncated"], 60 - inv.MAX_DISAGREEMENTS)

    def test_schema_rejects_ok_place_without_items(self):
        doc = build()
        doc["characters"][0]["places"]["bank"]["items"] = None
        self.assertTrue(errors_for(doc, load_schema(inv.SCHEMA)))
        doc = build()
        d = doc["characters"][0]["disagreements"][0]
        d.pop("ellesmere")
        self.assertTrue(errors_for(doc, load_schema(inv.SCHEMA)))


class Inputs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def copy(self, *names):
        dst = os.path.join(self.tmp, "acct", "SavedVariables")
        os.makedirs(dst)
        for n in names:
            shutil.copy(os.path.join(FIX, "SavedVariables", n), dst)
        return os.path.dirname(dst)

    def test_mastercraft_only_warns_no_crosscheck(self):
        doc = build(self.copy("Mastercraft.lua"))
        self.assertIn("no_crosscheck", [w["code"] for w in doc["warnings"]])
        a = by_slug(doc)["testa-shaman"]
        self.assertEqual(a["places"]["auctions"]["status"], "unscanned")
        self.assertEqual(a["disagreements"], [])

    def test_offline_and_no_data(self):
        self.assertEqual(build(os.path.join(self.tmp, "missing"))["pc_status"], "offline")
        os.makedirs(os.path.join(self.tmp, "empty", "SavedVariables"))
        doc = build(os.path.join(self.tmp, "empty"))
        self.assertEqual((doc["pc_status"], doc["characters"]), ("no_data", []))

    def test_refuses_credential_paths(self):
        for bad in ("WTF/Config.wtf", "x/auth.json", "a/.codex/b"):
            with self.assertRaises(InputRefused):
                inv.build(DATE, os.path.join(self.tmp, bad), ROSTER)

    def edit(self, inp, name, old, new):
        p = os.path.join(inp, "SavedVariables", name)
        with open(p, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn(old, text)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text.replace(old, new))

    def test_bad_crosscheck_entry_is_a_warning_not_a_failure(self):
        inp = self.copy("Mastercraft.lua", "EllesmereUIBags_Alts.lua")
        self.edit(inp, "EllesmereUIBags_Alts.lua", '"1:8170,20;', '"1:notanitem;')
        doc = build(inp)
        self.assertIn("crosscheck_entry_skipped", [w["code"] for w in doc["warnings"]])
        a = by_slug(doc)["testa-shaman"]
        self.assertEqual(a["found_in"], ["Mastercraft"])            # Mastercraft data kept
        self.assertIn({"item_id": 8170, "count": 500}, a["places"]["bank"]["items"])
        self.assertNotIn("Player-0000", json.dumps(doc))

    def test_unreadable_crosscheck_file_is_a_warning(self):
        inp = self.copy("Mastercraft.lua", "EllesmereUIBags_Alts.lua")
        self.edit(inp, "EllesmereUIBags_Alts.lua", '["schema"] = 1,', '["schema"] = = 1,')
        doc = build(inp)
        self.assertEqual(doc["pc_status"], "ok")
        self.assertIn("crosscheck_unreadable", [w["code"] for w in doc["warnings"]])
        self.assertEqual([s["addon"] for s in doc["sources"]], ["Mastercraft"])

    def test_untracked_bad_entry_is_never_parsed(self):
        inp = self.copy("Mastercraft.lua", "EllesmereUIBags_Alts.lua")
        self.edit(inp, "EllesmereUIBags_Alts.lua", '"1:2504,1,!"', '"1:junk"')  # Testi Hunter's bags
        doc = inv.build(DATE, inp, self.roster(["Testa", "Shaman"]))
        self.assertEqual([w["code"] for w in doc["warnings"]], [])

    def roster(self, *people):
        p = os.path.join(self.tmp, "roster.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"format": "waypoint-tracked-characters", "schema_version": 1, "owner": "Testowner",
                       "characters": [{"name": n, "surname": s} for n, s in people]}, fh)
        return p

    def test_errors_never_name_a_guid(self):
        inp = self.copy("Mastercraft.lua")
        self.edit(inp, "Mastercraft.lua", '["Player-0000-0000E009"] = {\n\t\t\t["name"] = "Testy",',
                  '["Player-0000-0000E009"] = 5, ["X"] = {\n\t\t\t["name"] = "Testy",')
        with self.assertRaises(Exception) as cm:
            build(inp)
        self.assertIn("entry #", str(cm.exception))
        self.assertNotIn("Player-", str(cm.exception))
        code, out, err = run("--date", DATE, "--input", inp, "--tracked-characters", ROSTER, "--stdout")
        self.assertEqual((code, out), (2, ""))
        self.assertNotIn("Player-", err)

    def test_empty_bag_table_is_unscanned(self):
        # EllesmereUIBags_Alts resets bags to {} on load: no backpack (bag 0) saved = not scanned.
        inp = self.copy("EllesmereUIBags_Alts.lua")
        self.edit(inp, "EllesmereUIBags_Alts.lua", '[0] = { ["size"] = 16, ["items"] = "1:2504,1,!" },', '')
        h = by_slug(build(inp))["testi-hunter"]
        self.assertEqual(h["places"]["bags"]["status"], "unscanned")

    def test_duplicate_names_keep_newest_and_warn(self):
        inp = self.copy("Mastercraft.lua", "EllesmereUIBags_Alts.lua")
        self.edit(inp, "EllesmereUIBags_Alts.lua", '["Testu-Normal"] = {',
                  '["Player-0000-0000E0FF"] = { ["name"] = "Testi Hunter", ["lastSeen"] = 1700000000,'
                  ' ["bags"] = { [0] = { ["size"] = 4, ["items"] = "1:9999,7" } } },\n\t\t["Testu-Normal"] = {')
        doc = build(inp)
        self.assertIn("duplicate_name", [w["code"] for w in doc["warnings"]])
        h = by_slug(doc)["testi-hunter"]
        self.assertEqual(h["places"]["bags"]["items"], [{"item_id": 2504, "count": 1}])  # newer entry, not merged

    @needs_symlinks
    def test_symlinked_saved_variables_refused(self):
        inp = self.copy("Mastercraft.lua")
        target = os.path.join(self.tmp, "elsewhere.lua")
        shutil.copy(os.path.join(FIX, "SavedVariables", "EllesmereUIBags_Alts.lua"), target)
        os.symlink(target, os.path.join(inp, "SavedVariables", "EllesmereUIBags_Alts.lua"))
        doc = build(inp)  # the cross-check file is optional: refused with a warning, never read
        self.assertIn("crosscheck_unreadable", [w["code"] for w in doc["warnings"]])
        self.assertEqual([s["addon"] for s in doc["sources"]], ["Mastercraft"])
        mc = os.path.join(inp, "SavedVariables", "Mastercraft.lua")
        os.rename(mc, os.path.join(self.tmp, "mc.lua"))
        os.symlink(os.path.join(self.tmp, "mc.lua"), mc)
        with self.assertRaises(inv.InventoryError):  # Mastercraft is required: a symlink fails the scan
            build(inp)

    def test_parser_errors_never_quote_a_saved_string(self):
        inp = self.copy("Mastercraft.lua")
        self.edit(inp, "Mastercraft.lua", '["Player-0000-0000E009"] = {', '[9] "Player-0000-0000E009" = {')
        with self.assertRaises(Exception) as cm:
            build(inp)
        self.assertNotIn("Player-", str(cm.exception))
        self.assertIn("a string", str(cm.exception))

    def test_crosscheck_parse_error_warning_names_no_guid(self):
        inp = self.copy("Mastercraft.lua", "EllesmereUIBags_Alts.lua")
        self.edit(inp, "EllesmereUIBags_Alts.lua", '["Player-0000-0000E003"] = {', '"Player-0000-0000E003" {')
        doc = build(inp)
        self.assertIn("crosscheck_unreadable", [w["code"] for w in doc["warnings"]])
        self.assertNotIn("Player-", json.dumps(doc))

    def test_unreadable_crosscheck_read_is_a_warning(self):
        inp = self.copy("Mastercraft.lua", "EllesmereUIBags_Alts.lua")
        real = inv.read_capped
        def fake(path):
            if path.endswith("EllesmereUIBags_Alts.lua"):
                raise inv.SavedVariablesError("EllesmereUIBags_Alts.lua: larger than the cap")
            return real(path)
        inv.read_capped = fake
        try:
            doc = build(inp)
        finally:
            inv.read_capped = real
        self.assertEqual(doc["pc_status"], "ok")
        self.assertIn("crosscheck_unreadable", [w["code"] for w in doc["warnings"]])

    def test_scan_time_without_container_is_unscanned(self):
        inp = self.copy("Mastercraft.lua")
        self.edit(inp, "Mastercraft.lua", '["Player-0000-0000E001"] = {\n\t\t\t["bags"] = {',
                  '["Player-0000-0000E001"] = {\n\t\t\t["nobags"] = {')
        a = by_slug(build(inp))["testa-shaman"]
        self.assertEqual(a["places"]["bags"]["status"], "unscanned")

    def test_mail_entry_key_never_reaches_a_warning(self):
        inp = self.copy("Mastercraft.lua", "EllesmereUIBags_Alts.lua")
        self.edit(inp, "EllesmereUIBags_Alts.lua", '{ ["e"] = "8170,20", ["x"] = 1795999999 },',
                  '["Player-0000-0000E777"] = 5,')
        doc = build(inp)
        self.assertIn("crosscheck_entry_skipped", [w["code"] for w in doc["warnings"]])
        self.assertNotIn("Player-", json.dumps(doc))

    def test_bad_optional_time_is_a_warning_and_mastercraft_kept(self):
        inp = self.copy("Mastercraft.lua", "EllesmereUIBags_Alts.lua")
        self.edit(inp, "EllesmereUIBags_Alts.lua", '["bankAt"] = 1795276900,', '["bankAt"] = 99999999999999999,')
        doc = build(inp)
        self.assertIn("crosscheck_entry_skipped", [w["code"] for w in doc["warnings"]])
        self.assertEqual(by_slug(doc)["testa-shaman"]["found_in"], ["Mastercraft"])

    def test_false_backpack_is_unscanned(self):
        inp = self.copy("EllesmereUIBags_Alts.lua")
        self.edit(inp, "EllesmereUIBags_Alts.lua", '[0] = { ["size"] = 16, ["items"] = "1:2504,1,!" },', '[0] = false,')
        self.assertEqual(by_slug(build(inp))["testi-hunter"]["places"]["bags"]["status"], "unscanned")

    def test_item_id_zero_skips_the_entry(self):
        inp = self.copy("Mastercraft.lua", "EllesmereUIBags_Alts.lua")
        self.edit(inp, "EllesmereUIBags_Alts.lua", '"1:2504,1,!"', '"1:0,1"')
        doc = build(inp)
        self.assertEqual(errors_for(doc, load_schema(inv.SCHEMA)), [])
        self.assertIn("crosscheck_entry_skipped", [w["code"] for w in doc["warnings"]])

    def test_different_guids_with_one_name_are_never_merged(self):
        inp = self.copy("Mastercraft.lua", "EllesmereUIBags_Alts.lua")
        self.edit(inp, "EllesmereUIBags_Alts.lua", '["Player-0000-0000E001"] = {', '["Player-0000-0000E0FF"] = {')
        doc = build(inp)
        self.assertIn("different_characters", [w["code"] for w in doc["warnings"]])
        a = by_slug(doc)["testa-shaman"]
        self.assertEqual(a["found_in"], ["Mastercraft"])
        self.assertNotIn("Player-", json.dumps(doc))

    def test_zero_counts_are_dropped(self):
        inp = self.copy("EllesmereUIBags_Alts.lua")
        self.edit(inp, "EllesmereUIBags_Alts.lua", '"1:2504,1,!"', '"1:2504,1,!;2:6948,0"')
        doc = build(inp)
        self.assertEqual(errors_for(doc, load_schema(inv.SCHEMA)), [])
        self.assertEqual(by_slug(doc)["testi-hunter"]["places"]["bags"]["items"], [{"item_id": 2504, "count": 1}])

    def test_decode_enc(self):
        self.assertEqual(inv.decode_enc("14774,1,!item:14774::::", "x"), (14774, 1))
        self.assertEqual(inv.decode_enc("6948,1,!", "x"), (6948, 1))
        for bad in ("", "abc", ",1", None, 5):
            with self.assertRaises(inv.InventoryError):
                inv.decode_enc(bad, "x")


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "w.db")
        con = sqlite3.connect(self.db)
        with open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8") as fh:
            con.executescript(fh.read())
        con.execute("INSERT INTO characters(name, surname, owner) VALUES ('Testa','Shaman','Testowner'),"
                    "('Testi','Hunter','guildmate')")
        con.commit(); con.close()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def rows(self):
        con = sqlite3.connect(self.db)
        try:
            return con.execute("SELECT c.name, s.source, s.taken_at, s.gear_json, s.extra_json FROM snapshots s "
                               "JOIN characters c ON c.id = s.character_id").fetchall()
        finally:
            con.close()

    def test_write_import_idempotent_and_no_guildmates(self):
        out = os.path.join(self.tmp, "inv")
        args = ("--date", DATE, "--input", FIX, "--tracked-characters", ROSTER, "--out", out, "--db", self.db)
        code, msg, err = run(*args)
        self.assertEqual(code, 0, err)
        self.assertIn("written", msg)
        rows = self.rows()
        self.assertEqual([(r[0], r[1], r[2]) for r in rows], [("Testa", "pc-inventory", "2026-11-22 20:00:00")])
        with open(os.path.join(out, f"{DATE}.json"), encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertNotIn("Testi", json.dumps(saved))     # a guildmate in the DB: dropped before the file
        self.assertIn("rows_dropped", [w["code"] for w in saved["warnings"]])
        extra = json.loads(rows[0][4])
        self.assertEqual(extra["inventory"]["places"]["bank"]["items"][1], {"item_id": 8170, "count": 500})
        self.assertNotIn("Player-0000", rows[0][4])
        code, msg, _ = run(*args)
        self.assertEqual(code, 0)
        self.assertIn("unchanged", msg)
        self.assertIn("already there 1", msg)
        self.assertEqual(len(self.rows()), 1)

    def test_pc_json_round_trip_and_date_check(self):
        pc = os.path.join(self.tmp, "pc.json")
        with open(pc, "w", encoding="utf-8") as fh:
            fh.write(inv.dumps(build()))
        out = os.path.join(self.tmp, "inv")
        code, _, err = run("--date", DATE, "--pc-json", pc, "--out", out, "--no-db")
        self.assertEqual(code, 0, err)
        self.assertEqual(inv.latest(out, "2026-11-30"), os.path.join(out, f"{DATE}.json"))
        self.assertIsNone(inv.latest(out, "2026-11-24"))
        code, _, err = run("--date", "2026-11-26", "--pc-json", pc, "--out", out, "--no-db")
        self.assertEqual(code, 2)
        self.assertIn("is not --date 2026-11-26", err)

    def test_inventory_rows_never_become_the_companion_latest(self):
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO snapshots(character_id, taken_at, source, level, gold_copper) "
                    "VALUES (1, '2026-11-22 19:00:00', 'blizzard-api', 49, 100)")
        con.commit(); con.close()
        out = os.path.join(self.tmp, "inv")
        self.assertEqual(run("--date", DATE, "--input", FIX, "--tracked-characters", ROSTER, "--out", out,
                             "--db", self.db)[0], 0)
        con = sqlite3.connect(self.db)
        try:
            latest = con.execute("SELECT source, level FROM v_companion_latest WHERE character_id=1").fetchone()
        finally:
            con.close()
        self.assertEqual(latest, ("blizzard-api", 49))   # the newer pc-inventory row has no level

    def test_changed_content_at_same_scan_time_is_reported_not_updated(self):
        out = os.path.join(self.tmp, "inv")
        args = ["--date", DATE, "--input", FIX, "--tracked-characters", ROSTER, "--out", out, "--db", self.db]
        self.assertEqual(run(*args)[0], 0)
        con = sqlite3.connect(self.db)
        con.execute("UPDATE snapshots SET extra_json = json_set(extra_json, '$.inventory.missing.x', 'y')")
        con.commit(); con.close()
        code, msg, err = run(*args)
        self.assertEqual(code, 0)
        self.assertIn("different content at an existing scan time", err)
        self.assertEqual(len(self.rows()), 1)

    def test_latest_skips_offline_days(self):
        out = os.path.join(self.tmp, "inv")
        self.assertEqual(run("--date", DATE, "--input", FIX, "--tracked-characters", ROSTER, "--out", out,
                             "--no-db")[0], 0)
        self.assertEqual(run("--date", "2026-11-26", "--input", os.path.join(self.tmp, "gone"),
                             "--tracked-characters", ROSTER, "--out", out, "--no-db")[0], 0)
        self.assertTrue(os.path.isfile(os.path.join(out, "2026-11-26.json")))
        self.assertEqual(inv.latest(out, "2026-11-26"), os.path.join(out, f"{DATE}.json"))

    def test_offline_rerun_never_replaces_the_days_good_scan(self):
        out = os.path.join(self.tmp, "inv")
        base = ("--date", DATE, "--tracked-characters", ROSTER, "--out", out, "--no-db")
        self.assertEqual(run("--input", FIX, *base)[0], 0)
        code, msg, _ = run("--input", os.path.join(self.tmp, "gone"), *base)
        self.assertEqual(code, 0); self.assertIn("unchanged", msg)
        self.assertEqual(inv.load_doc(os.path.join(out, f"{DATE}.json"))["pc_status"], "ok")

    def test_latest_skips_a_file_that_no_longer_validates(self):
        out = os.path.join(self.tmp, "inv")
        self.assertEqual(run("--date", DATE, "--input", FIX, "--tracked-characters", ROSTER, "--out", out,
                             "--no-db")[0], 0)
        with open(os.path.join(out, "2026-11-26.json"), "w", encoding="utf-8") as fh:
            json.dump({"format": inv.FORMAT, "schema_version": inv.VERSION, "pc_status": "ok"}, fh)
        self.assertEqual(inv.latest(out, "2026-11-26"), os.path.join(out, f"{DATE}.json"))

    def test_latest_skips_a_misdated_file(self):
        out = os.path.join(self.tmp, "inv")
        self.assertEqual(run("--date", DATE, "--input", FIX, "--tracked-characters", ROSTER, "--out", out,
                             "--no-db")[0], 0)
        shutil.copy(os.path.join(out, f"{DATE}.json"), os.path.join(out, "2026-11-27.json"))  # says 11-25 inside
        self.assertEqual(inv.latest(out, "2026-11-27"), os.path.join(out, f"{DATE}.json"))

    def test_gear_only_change_at_same_scan_time_is_reported(self):
        out = os.path.join(self.tmp, "inv")
        args = ["--date", DATE, "--input", FIX, "--tracked-characters", ROSTER, "--out", out, "--db", self.db]
        self.assertEqual(run(*args)[0], 0)
        con = sqlite3.connect(self.db)
        con.execute("UPDATE snapshots SET gear_json = '[]'")
        con.commit(); con.close()
        code, _, err = run(*args)
        self.assertEqual(code, 0)
        self.assertIn("different content at an existing scan time", err)

    def test_dropped_rows_leave_no_warnings_behind(self):
        doc = build()
        doc["warnings"].append({"code": "x", "text": "Testi Hunter something"})
        dropped = inv.owned_rows(doc, ROSTER, self.db)
        self.assertEqual(dropped, ["Testi Hunter"])
        self.assertNotIn("Testi Hunter", json.dumps(doc))

    def test_missing_db_is_exit_3_and_file_kept(self):
        out = os.path.join(self.tmp, "inv")
        code, _, err = run("--date", DATE, "--input", FIX, "--tracked-characters", ROSTER, "--out", out,
                           "--db", os.path.join(self.tmp, "nope.db"))
        self.assertEqual(code, 3)
        self.assertTrue(os.path.isfile(os.path.join(out, f"{DATE}.json")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "nope.db")))  # never created


class PcRoster(unittest.TestCase):
    def test_pc_opens_only_a_file_named_tracked_characters_json(self):
        tmp = tempfile.mkdtemp()
        try:
            other = os.path.join(tmp, "notes.json")
            shutil.copy(ROSTER, other)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = inv.pc_main(["--inventory", "--input", FIX, "--date", DATE, "--tracked-characters", other])
            self.assertEqual((code, out.getvalue()), (2, ""))
            self.assertIn("tracked_characters.json", err.getvalue())
        finally:
            shutil.rmtree(tmp)


class PcZipInventory(unittest.TestCase):
    def test_zip_inventory_mode_is_read_only(self):
        z = os.path.join(ROOT, "dist-pc", "waypoint-pc.zip")
        tmp = tempfile.mkdtemp()
        try:
            inp = os.path.join(tmp, "acct")
            shutil.copytree(FIX, inp)
            before = sorted(os.walk(tmp))
            r = subprocess.run([sys.executable, "-B", z, "--inventory", "--input", inp, "--date", DATE,
                                "--tracked-characters", os.path.join(inp, "tracked_characters.json")],
                               cwd=tmp, capture_output=True, env={"PATH": os.environ.get("PATH", "")})
            self.assertEqual(r.returncode, 0, r.stderr)
            doc = json.loads(r.stdout)
            self.assertEqual((doc["format"], doc["schema_version"]), ("waypoint-inventory", 1))
            self.assertEqual(by_slug(doc)["testa-shaman"]["places"]["bank"]["items"][1]["count"], 500)
            self.assertEqual(sorted(os.walk(tmp)), before)  # wrote nothing
            r = subprocess.run([sys.executable, "-B", z, "--inventory", "--input", os.path.join(tmp, "Config.wtf")],
                               cwd=tmp, capture_output=True, env={"PATH": os.environ.get("PATH", "")})
            self.assertEqual(r.returncode, 2)
            self.assertEqual(r.stdout, b"")
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
