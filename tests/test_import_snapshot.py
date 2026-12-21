"""T-005: import snapshots/<date>.json into snapshots rows, seed Garanley + Norordale, roster-based Blizzard targets.

Temp databases and synthetic snapshots only; never the real waypoint.db; no network.
"""
import copy, importlib.util, io, json, os, shutil, sqlite3, sys, tempfile, unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from waypoint import import_snapshot as imp, roster  # noqa: E402
import test_tracked_characters_hygiene as hyg  # noqa: E402
OWNER = "Testowner"  # the owner of the pinned fixture roster (hyg.pin_fixture_roster)

setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the roster the tests seed from

FIX = os.path.join(HERE, "fixtures", "import_snapshot")
SNAPS = os.path.join(FIX, "days")  # not "snapshots/": .gitignore ignores that name
SCHEMA_SQL = os.path.join(ROOT, "db", "schema.sql")
DATE = "2026-11-23"
TAKEN = "2026-11-23 03:09:00"  # latest sources[].modified_ct in the fixture
TC_FIX = os.path.join(FIX, "tracked_characters.json")

COLS = "id,character_id,taken_at,source,level,ilvl,gold_copper,gear_json,talents_json,professions_json,is_summary,extra_json"


def make_db(path, chars=(("Testa", "Banker", "Testowner"), ("Testa", "Second", "Testowner"), ("Testa", "Third", "Testowner"),
                         ("Testa", "Fifth", "Testowner"))):
    con = sqlite3.connect(path)
    with open(SCHEMA_SQL, encoding="utf-8") as fh:
        con.executescript(fh.read())
    for n, s, o in chars:
        con.execute("INSERT INTO characters(name,surname,region,owner,first_seen) VALUES(?,?,'us',?,'2026-11-01 00:00:00')", (n, s, o))
    # Earlier history that must survive untouched.
    con.execute("INSERT INTO snapshots(character_id,taken_at,source,level,extra_json) VALUES(1,'2026-11-22 09:00:00','blizzard-api',46,'{}')")
    con.commit(); con.close()


def dump(path, table):
    con = sqlite3.connect(path)
    try:
        q = f"SELECT {COLS} FROM snapshots ORDER BY id" if table == "snapshots" else \
            "SELECT id,name,surname,region,owner,class,race,faction,nickname,first_seen FROM characters ORDER BY id"
        return con.execute(q).fetchall()
    finally:
        con.close()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "test.db")
        make_db(self.db)
        self.snaps = os.path.join(self.tmp, "snapshots")
        shutil.copytree(SNAPS, self.snaps)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_imp(self, *extra, date=DATE):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WAYPOINT_DB", None)
            code = imp.main(["--date", date, "--snapshots", self.snaps, "--db", self.db, *extra])
        return code, out.getvalue(), err.getvalue()

    def write_snap(self, change, date=DATE):
        with open(os.path.join(SNAPS, f"{DATE}.json"), encoding="utf-8") as fh:
            doc = json.load(fh)
        change(doc)
        with open(os.path.join(self.snaps, f"{date}.json"), "w", encoding="utf-8") as fh:
            json.dump(doc, fh)


class Import(Base):
    def test_rows_and_fields(self):
        before = dump(self.db, "snapshots")
        code, out, err = self.run_imp()
        self.assertEqual(code, 0, err)
        after = dump(self.db, "snapshots")
        self.assertEqual(after[:len(before)], before)
        new = after[len(before):]
        # Testa Fourth has no saved data (sources []): no row, nothing invented.
        con = sqlite3.connect(self.db)
        ids = {s: i for i, s in con.execute("SELECT id, surname FROM characters WHERE name='Testa'")}
        con.close()
        self.assertEqual(sorted(r[1] for r in new), sorted(ids[s] for s in ("Banker", "Second", "Third", "Fifth")))
        by = {r[1]: r for r in new}
        r = by[ids["Banker"]]
        self.assertEqual((r[2], r[3], r[4], r[5], r[6], r[8], r[10]), (TAKEN, "pc-snapshot", 47, None, 268426, None, 0))
        profs = json.loads(r[9])
        self.assertIn({"max": 300, "name": "Skinning", "skill": 286}, profs)
        gear = json.loads(r[7])
        self.assertEqual(gear[0]["slot"], "Head")
        extra = json.loads(r[11])
        self.assertEqual(extra["played_seconds"], 688707)
        self.assertEqual(extra["tracked_items"][0]["item_id"], 8170)
        self.assertEqual(extra["tracked_items"][0]["target"]["text"], "Rugged Leather banked: 0 / 600")
        self.assertEqual(extra["snapshot"]["date"], DATE)
        self.assertEqual(extra["snapshot"]["schema_version"], 4)
        self.assertEqual(len(extra["snapshot"]["file_sha256"]), 64)
        for col in ("level", "ilvl", "gold_copper", "professions", "gear"):
            self.assertNotIn(col, extra)
        r3 = by[ids["Third"]]
        self.assertEqual((r3[4], r3[6]), (1, 0))  # level 1, 0 copper read from the file, not invented
        self.assertIn("4 rows written", out)
        self.assertIn("testa-fourth", out)  # skipped, said out loud

    def test_second_import_changes_nothing(self):
        self.assertEqual(self.run_imp()[0], 0)
        snaps, chars = dump(self.db, "snapshots"), dump(self.db, "characters")
        code, out, err = self.run_imp()
        self.assertEqual(code, 0, err)
        self.assertEqual(dump(self.db, "snapshots"), snaps)
        self.assertEqual(dump(self.db, "characters"), chars)
        self.assertIn("0 rows written", out); self.assertIn("4 already imported", out)

    def test_no_data_writes_no_rows_but_seeds(self):
        self.write_snap(lambda d: d.update(pc_status="no_data", pc_reason="No known SavedVariables files.", characters=[]))
        before = dump(self.db, "snapshots")
        code, out, err = self.run_imp()
        self.assertEqual(code, 0, err)
        self.assertEqual(dump(self.db, "snapshots"), before)
        self.assertIn("no_data", out)
        names = {(r[1], r[2]) for r in dump(self.db, "characters")}
        self.assertTrue({("Arbrook", "Garanley"), ("Arbrook", "Norordale")} <= names)

    def test_empty_characters_with_ok_status(self):
        self.write_snap(lambda d: d.update(characters=[]))
        before = dump(self.db, "snapshots")
        code, out, _ = self.run_imp()
        self.assertEqual(code, 0)
        self.assertEqual(dump(self.db, "snapshots"), before)
        self.assertIn("no characters", out)

    def test_unknown_character_skipped_not_created(self):
        con = sqlite3.connect(self.db)
        con.execute("DELETE FROM characters WHERE surname='Fifth'")  # test setup only (temp DB)
        con.commit(); con.close()
        chars = dump(self.db, "characters")
        code, out, _ = self.run_imp()
        self.assertEqual(code, 0)
        self.assertIn("testa-fifth", out); self.assertIn("not in characters", out)
        self.assertEqual([c for c in dump(self.db, "characters") if c[1] == "Testa"], [c for c in chars if c[1] == "Testa"])

    def test_bad_inputs_fail_without_writing(self):
        before = dump(self.db, "snapshots"), dump(self.db, "characters")
        code, _, err = self.run_imp(date="2026-11-24")  # no file
        self.assertEqual(code, 2); self.assertIn("2026-11-24.json", err)
        self.write_snap(lambda d: d.update(schema_version=2))
        code, _, err = self.run_imp()
        self.assertEqual(code, 2); self.assertIn("schema_version", err)
        self.write_snap(lambda d: d.update(date="2026-11-22"))
        code, _, err = self.run_imp()
        self.assertEqual(code, 2); self.assertIn("2026-11-22", err)
        self.write_snap(lambda d: d["characters"][0].update(level="forty"))
        code, _, err = self.run_imp()
        self.assertEqual(code, 2)
        self.assertEqual((dump(self.db, "snapshots"), dump(self.db, "characters")), before)

    def test_missing_db_is_not_created(self):
        nodb = os.path.join(self.tmp, "nope.db")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = imp.main(["--date", DATE, "--snapshots", self.snaps, "--db", nodb])
        self.assertEqual(code, 2); self.assertFalse(os.path.exists(nodb)); self.assertIn("nope.db", err.getvalue())

    def test_bad_date_and_credential_paths_refused(self):
        self.assertEqual(self.run_imp(date="2026-13-01")[0], 2)
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            code = imp.main(["--date", DATE, "--snapshots", "/x/.codex", "--db", self.db])
        self.assertEqual(code, 2); self.assertIn("refusing --snapshots", err.getvalue())

    def test_insert_only(self):
        """Triggers abort any UPDATE/DELETE on snapshots or characters: import + seed still succeed."""
        con = sqlite3.connect(self.db)
        for t in ("snapshots", "characters"):
            con.executescript(f"""
                CREATE TRIGGER no_upd_{t} BEFORE UPDATE ON {t} BEGIN SELECT RAISE(ABORT, 'update'); END;
                CREATE TRIGGER no_del_{t} BEFORE DELETE ON {t} BEGIN SELECT RAISE(ABORT, 'delete'); END;""")
        con.commit(); con.close()
        self.assertEqual(self.run_imp()[0], 0)
        self.assertEqual(self.run_imp()[0], 0)


class Seed(Base):
    def test_seed_once(self):
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO characters(name,surname,region,owner,class,race,faction) "
                    "VALUES('Arbrook','Quillmere','us','" + OWNER + "','Rogue','Skyborne','Alliance')")
        con.commit()
        con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Arbrook','rosandale','us','" + OWNER + "')")
        added = roster.seed(con, roster.load()); con.commit()  # roster = config/tracked_characters.json
        self.assertEqual(added, ["Arbrook Selorbrook", "Arbrook Rosanbrook", "Arbrook Garanley", "Arbrook Norordale"])
        rows = con.execute("SELECT name,surname,region,owner,class,race,faction FROM characters "
                           "WHERE surname IN ('Garanley','Norordale') ORDER BY surname").fetchall()
        self.assertEqual(rows, [("Arbrook", "Garanley", "us", OWNER, None, None, None),
                                ("Arbrook", "Norordale", "us", OWNER, None, None, None)])
        self.assertEqual(con.execute("SELECT COUNT(*) FROM characters WHERE lower(surname)='rosandale'").fetchone()[0], 1)
        before = con.execute("SELECT * FROM characters ORDER BY id").fetchall()
        self.assertEqual(roster.seed(con, roster.load()), []); con.commit()
        self.assertEqual(con.execute("SELECT * FROM characters ORDER BY id").fetchall(), before)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM characters WHERE surname IN ('Hollowfen')").fetchone()[0], 0)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM characters WHERE surname='Quillmere'").fetchone()[0], 1)
        con.close()

    def test_seed_keeps_existing_row_as_is(self):
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO characters(name,surname,region,owner,class) VALUES('Arbrook','Garanley','us','" + OWNER + "',NULL)")
        con.commit()
        self.assertEqual(roster.seed(con, [("Arbrook", "Garanley"), ("Arbrook", "Norordale")],
                                     {("arbrook", "norordale"): {"class": "Paladin", "race": "Human", "faction": "Alliance"}}),
                         ["Arbrook Norordale"]); con.commit()
        self.assertEqual(con.execute("SELECT class,race,faction FROM characters WHERE surname='Norordale'").fetchone(),
                         ("Paladin", "Human", "Alliance"))
        self.assertIsNone(con.execute("SELECT class FROM characters WHERE surname='Garanley'").fetchone()[0])
        con.close()



def empty_db(path):
    con = sqlite3.connect(path)
    with open(SCHEMA_SQL, encoding="utf-8") as fh:
        con.executescript(fh.read())
    con.commit(); con.close()


class ReviewFixes(Base):
    """Sentinel T-005 review (2026-11-23 14:27 CT) findings #2-#9."""

    def test_empty_db_twice_seeds_first_then_writes_nothing(self):  # #2
        os.remove(self.db); empty_db(self.db)
        code, out, err = self.run_imp("--tracked-characters", TC_FIX)
        self.assertEqual(code, 0, err)
        self.assertIn("4 rows written", out)  # Fourth has no saved data
        self.assertIn("seeded characters: Testa Banker, Testa Second, Testa Third, Testa Fourth, Testa Fifth", out)
        con = sqlite3.connect(self.db)
        self.assertEqual(con.execute("SELECT class, race, faction FROM characters WHERE surname='Banker'").fetchone(),
                         ("Shaman", "Dwarf", "Alliance"))  # filled from the snapshot at seed time
        self.assertEqual(con.execute("SELECT class, race, faction FROM characters WHERE surname='Fourth'").fetchone(),
                         ("Hunter", "Skyborne", "Alliance"))  # no saved data: config fills
        con.close()
        snaps, chars = dump(self.db, "snapshots"), dump(self.db, "characters")
        code, out, err = self.run_imp("--tracked-characters", TC_FIX)
        self.assertEqual(code, 0, err)
        self.assertIn("0 rows written", out); self.assertNotIn("seeded", out)
        self.assertEqual((dump(self.db, "snapshots"), dump(self.db, "characters")), (snaps, chars))

    def test_seed_character_in_snapshot_written_on_first_run(self):  # #2, Sentinel proof B
        self.write_snap(lambda d: d["characters"][0].update(name="Arbrook", surname="Garanley", slug="arbrook-garanley",
                                                            display_name="Arbrook Garanley"))
        code, out, err = self.run_imp()  # default roster config (has Garanley); temp DB lacks it
        self.assertEqual(code, 0, err)
        self.assertNotIn("arbrook-garanley", out.split("written")[-1])  # not in the "not written" list
        con = sqlite3.connect(self.db)
        n = con.execute("SELECT COUNT(*) FROM snapshots s JOIN characters c ON c.id=s.character_id "
                        "WHERE c.surname='Garanley' AND s.source='pc-snapshot'").fetchone()[0]
        con.close()
        self.assertEqual(n, 1)
        before = dump(self.db, "snapshots")
        code, out, _ = self.run_imp()
        self.assertIn("0 rows written", out); self.assertEqual(dump(self.db, "snapshots"), before)

    def test_taken_at_from_sources_and_fallback(self):  # #3
        doc = json.load(open(os.path.join(SNAPS, f"{DATE}.json"), encoding="utf-8"))
        self.assertEqual(imp.taken_at(doc), "2026-11-23 03:09:00")
        doc["sources"] = [dict(doc["sources"][0], modified_ct="2026-11-22 23:50 CT"),
                          dict(doc["sources"][1], modified_ct="2026-11-23 10:15 CT")]
        self.assertEqual(imp.taken_at(doc), "2026-11-23 10:15:00")
        doc["sources"] = []
        self.assertEqual(imp.taken_at(doc), "2026-11-23 00:00:00")

    def test_pc_capture_after_api_pull_is_latest(self):  # #3, Sentinel proof-levelup repro
        bp = load_bp()
        con = sqlite3.connect(self.db)
        cid = con.execute("SELECT id FROM characters WHERE surname='Banker'").fetchone()[0]
        con.execute("DELETE FROM snapshots")  # temp DB setup only
        con.commit(); con.close()
        for day, lvl in (("2026-11-23", 47), ("2026-11-24", 48)):
            def change(d, day=day, lvl=lvl):
                d["date"] = day
                d["sources"] = [dict(x, modified_ct=f"{day} 10:15 CT") for x in d["sources"]]
                d["characters"][0]["level"] = lvl
            self.write_snap(change, date=day)
            self.assertEqual(self.run_imp(date=day)[0], 0)
        con = sqlite3.connect(self.db)
        for at, lvl in (("2026-11-23 09:38:00", 46), ("2026-11-24 09:30:00", 47)):
            con.execute("INSERT INTO snapshots(character_id,taken_at,source,level) VALUES(?,?,'blizzard-api',?)", (cid, at, lvl))
        latest = con.execute("SELECT taken_at, source, level FROM snapshots WHERE character_id=? AND source!='journey-summary' "
                             "ORDER BY taken_at DESC, id DESC LIMIT 1", (cid,)).fetchone()
        self.assertEqual(latest, ("2026-11-24 10:15:00", "pc-snapshot", 48))
        r = bp.build_journey_row(con, cid, "Testa", "Banker", "Testowner", None, "2026-11-01 00:00:00")
        self.assertEqual((r["level"], r["last_level_up_at"]), (48, "2026-11-24 10:15:00"))
        con.close()

    def test_changed_snapshot_warns(self):  # #4
        self.assertEqual(self.run_imp()[0], 0)
        before = dump(self.db, "snapshots")
        self.write_snap(lambda d: d["characters"][1].update(level=10))
        code, out, err = self.run_imp()
        self.assertEqual(code, 0)
        self.assertIn("WARNING", err); self.assertIn("changed since it was imported", err); self.assertIn("testa-second", err)
        self.assertEqual(dump(self.db, "snapshots"), before)

    def test_same_save_files_next_day_is_not_a_warning(self):  # #4: unchanged files, new report date
        self.assertEqual(self.run_imp()[0], 0)
        before = dump(self.db, "snapshots")
        self.write_snap(lambda d: d.update(date="2026-11-24"), date="2026-11-24")
        code, out, err = self.run_imp(date="2026-11-24")
        self.assertEqual(code, 0); self.assertEqual(err, "")
        self.assertIn("same save files already imported from 2026-11-23", out)
        self.assertEqual(dump(self.db, "snapshots"), before)

    def test_tracked_characters_path_guard(self):  # #5 (importer side)
        code, _, err = self.run_imp("--tracked-characters", "/x/.codex/auth.json")
        self.assertEqual(code, 2); self.assertIn("refusing --tracked-characters", err)

    def test_case_insensitive_character_match(self):  # #6
        con = sqlite3.connect(self.db)
        con.execute("UPDATE characters SET name='TESTA', surname='banker' WHERE surname='Banker'")  # temp DB setup only
        con.commit(); con.close()
        code, out, err = self.run_imp("--tracked-characters", TC_FIX)
        self.assertEqual(code, 0, err)
        con = sqlite3.connect(self.db)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM characters WHERE lower(surname)='banker'").fetchone()[0], 1)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM snapshots s JOIN characters c ON c.id=s.character_id "
                                     "WHERE c.surname='banker' AND s.source='pc-snapshot'").fetchone()[0], 1)
        con.close()

    def test_guildmate_row_never_gets_pc_data(self):  # Astra nit: owner check
        con = sqlite3.connect(self.db)
        con.execute("UPDATE characters SET owner='guildmate' WHERE surname='Third'")  # temp DB setup only
        con.commit(); con.close()
        code, out, err = self.run_imp()
        self.assertEqual(code, 0)
        self.assertIn("testa-third", err); self.assertIn("guildmate", err)
        con = sqlite3.connect(self.db)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM snapshots s JOIN characters c ON c.id=s.character_id "
                                     "WHERE c.surname='Third' AND s.source='pc-snapshot'").fetchone()[0], 0)
        con.close()

    def test_write_lock_held_fails_cleanly(self):  # #9: BEGIN IMMEDIATE before the check
        other = sqlite3.connect(self.db, isolation_level=None)
        other.execute("BEGIN IMMEDIATE")
        try:
            before = None
            with mock.patch.object(imp, "LOCK_TIMEOUT_S", 0.1):
                code, _, err = self.run_imp()
            self.assertEqual(code, 2); self.assertIn("locked", err)
        finally:
            other.execute("ROLLBACK"); other.close()
        con = sqlite3.connect(self.db)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM snapshots WHERE source='pc-snapshot'").fetchone()[0], 0)
        con.close()

    def test_insert_guard_skips_existing_key(self):  # #9: the INSERT itself refuses a duplicate key
        con = sqlite3.connect(self.db)
        cid = con.execute("SELECT id FROM characters WHERE surname='Banker'").fetchone()[0]
        self.assertTrue(imp.insert_row(con, (cid, TAKEN, "pc-snapshot", 1, None, None, None, None, "{}")))
        self.assertFalse(imp.insert_row(con, (cid, TAKEN, "pc-snapshot", 2, None, None, None, None, "{}")))
        self.assertEqual(con.execute("SELECT level FROM snapshots WHERE character_id=? AND source='pc-snapshot'", (cid,)).fetchall(),
                         [(1,)])
        con.close()



class ConfigDetails(Base):
    """Waypoint 2026-11-23 ~14:32 CT: optional class / race / faction in tracked_characters.json fill the seed.
    Snapshot (or API) values win; config only fills NULLs on INSERT; existing rows are never changed."""

    def row(self, surname):
        con = sqlite3.connect(self.db)
        try:
            return con.execute("SELECT class, race, faction FROM characters WHERE surname=?", (surname,)).fetchone()
        finally:
            con.close()

    def test_live_config_values_and_spelling(self):
        details = roster.load_details()
        self.assertEqual(details, {
            ("arbrook", "rosandale"): {"class": "Shaman", "race": "Dwarf", "faction": "Alliance"},
            ("arbrook", "selorbrook"): {"class": "Priest", "race": "Gnome", "faction": "Alliance"},
            ("arbrook", "rosanbrook"): {"class": "Druid", "race": "Night Elf", "faction": "Alliance"},
            ("arbrook", "garanley"): {"class": "Hunter", "race": "Skyborne", "faction": "Alliance"},
            ("arbrook", "norordale"): {"class": "Paladin", "race": "Human", "faction": "Alliance"},
        })

    def test_config_values_land_on_seeded_character(self):
        code, out, err = self.run_imp()  # default config; temp DB has no Arbrook rows; snapshot has none either
        self.assertEqual(code, 0, err)
        self.assertEqual(self.row("Garanley"), ("Hunter", "Skyborne", "Alliance"))
        self.assertEqual(self.row("Norordale"), ("Paladin", "Human", "Alliance"))
        self.assertEqual(self.row("Rosanbrook"), ("Druid", "Night Elf", "Alliance"))

    def test_snapshot_beats_config_and_config_fills_gaps(self):
        os.remove(self.db); empty_db(self.db)
        self.write_snap(lambda d: d["characters"][1].update(race=None))  # Second: snapshot lacks race
        tc = json.load(open(TC_FIX, encoding="utf-8"))
        tc["characters"][1].update({"race": "Gnome"})  # config fills only that gap
        path = os.path.join(self.tmp, "tc.json")
        json.dump(tc, open(path, "w", encoding="utf-8"))
        code, out, err = self.run_imp("--tracked-characters", path)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.row("Banker"), ("Shaman", "Dwarf", "Alliance"))  # config says Warrior/Orc/Horde: snapshot wins
        self.assertEqual(self.row("Second"), ("Priest", "Gnome", "Alliance"))  # class/faction from snapshot, race from config
        self.assertEqual(self.row("Fourth"), ("Hunter", "Skyborne", "Alliance"))  # no saved data: config only
        self.assertEqual(self.row("Third")[0], "Druid")  # no optional fields in config: snapshot only

    def test_missing_optional_fields_stay_null(self):
        os.remove(self.db); empty_db(self.db)
        tc = json.load(open(TC_FIX, encoding="utf-8"))
        for c in tc["characters"]:
            for k in ("class", "race", "faction"):
                c.pop(k, None)
        path = os.path.join(self.tmp, "tc.json")
        json.dump(tc, open(path, "w", encoding="utf-8"))
        self.assertEqual(self.run_imp("--tracked-characters", path)[0], 0)
        self.assertEqual(self.row("Fourth"), (None, None, None))  # nothing known anywhere: NULL, not invented

    def test_existing_rows_untouched(self):
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO characters(name,surname,region,owner,class,race,faction) "
                    "VALUES('Arbrook','Rosandale','us','" + OWNER + "',NULL,NULL,NULL)")
        con.execute("INSERT INTO characters(name,surname,region,owner,class,race,faction) "
                    "VALUES('Arbrook','Garanley','us','" + OWNER + "','Rogue','Goblin','Horde')")  # e.g. API-written values
        con.commit(); con.close()
        before = dump(self.db, "characters")
        self.assertEqual(self.run_imp()[0], 0)
        after = dump(self.db, "characters")
        self.assertEqual(after[:len(before)], before)  # NULLs stay NULL (no UPDATE path), API values stay
        self.assertEqual(self.row("Garanley"), ("Rogue", "Goblin", "Horde"))
        self.assertEqual(self.row("Rosandale"), (None, None, None))

    def test_wrong_type_fails_loudly(self):
        tc = json.load(open(TC_FIX, encoding="utf-8"))
        tc["characters"][0]["class"] = 5
        path = os.path.join(self.tmp, "tc.json")
        json.dump(tc, open(path, "w", encoding="utf-8"))
        before = dump(self.db, "characters"), dump(self.db, "snapshots")
        code, _, err = self.run_imp("--tracked-characters", path)
        self.assertEqual(code, 2); self.assertIn("tracked characters config", err)
        self.assertEqual((dump(self.db, "characters"), dump(self.db, "snapshots")), before)
        tc["characters"][0]["class"] = ""
        json.dump(tc, open(path, "w", encoding="utf-8"))
        self.assertEqual(self.run_imp("--tracked-characters", path)[0], 2)

    def test_blizzard_db_run_seeds_config_values(self):
        m = load_bp()
        db = os.path.join(self.tmp, "bp.db")
        bp_db(db).close()
        m.BASE, m.DB = self.tmp, db
        with mock.patch.object(m, "_token"), mock.patch.object(m, "get", side_effect=fake_get), \
             mock.patch.object(sys, "argv", ["blizzard_pull.py", "--date", "2026-11-23"]), redirect_stdout(io.StringIO()):
            m.main()
        con = sqlite3.connect(db)
        self.assertEqual(con.execute("SELECT class, race, faction FROM characters WHERE surname='Norordale'").fetchone(),
                         ("Paladin", "Human", "Alliance"))
        self.assertEqual(con.execute("SELECT race, faction FROM characters WHERE surname='Rosandale'").fetchone(),
                         (None, None))  # existing row: config never writes it
        con.close()


def load_bp():
    spec = importlib.util.spec_from_file_location("bp_t005", os.path.join(ROOT, "scripts", "blizzard_pull.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def bp_db(path):
    con = sqlite3.connect(path)
    with open(SCHEMA_SQL, encoding="utf-8") as fh:
        con.executescript(fh.read())
    for n, s, o in (("Arbrook", "Rosandale", OWNER), ("Arbrook", "Quillmere", OWNER),
                    ("Testg", "Guildmate", "guildmate"), ("Tavrin", "Hollowfen", None)):
        con.execute("INSERT INTO characters(name,surname,region,owner) VALUES(?,?,'us',?)", (n, s, o))
    con.commit()
    return con


def fake_get(path, ns, **params):
    if path.endswith("/roster"):
        return 200, {"members": []}, None
    if path.startswith("/data/wow/guild/"):
        return 200, {"member_count": 0}, None
    if path == "/data/wow/achievement-category/index":
        return 200, {"root_categories": []}, None
    if path == "/profile/wow/character/arbrook-rosandale":
        return 200, {"id": 7, "name": "Arbrook", "surname": "Rosandale", "level": 47,
                     "equipped_item_level": 40, "last_login_timestamp": 1763884800000}, None
    if path == "/profile/wow/character/testg-guildmate":
        return 200, {"id": 9, "name": "Testg", "surname": "Guildmate", "level": 30,
                     "equipped_item_level": 25, "last_login_timestamp": 1763884800000}, None
    return 404, None, None  # sub-10 alts (Garanley, Norordale) and every subdocument


class BlizzardRoster(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "waypoint.db")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_default_targets_roster(self):
        m = load_bp()
        con = bp_db(self.db)
        roster.seed(con, roster.load()); con.commit()
        slugs = {s: o for _, s, o in m.default_targets(con, m.load_roster(None)[0])}
        # The seed now covers the whole config roster (review #10: no second hard-coded list).
        self.assertEqual(slugs, {"arbrook-rosandale": OWNER, "arbrook-selorbrook": OWNER, "arbrook-rosanbrook": OWNER,
                                 "arbrook-garanley": OWNER, "arbrook-norordale": OWNER, "testg-guildmate": "guildmate"})
        con.close()

    def test_tracked_characters_override(self):
        m = load_bp()
        con = bp_db(self.db)
        path = os.path.join(self.tmp, "tc.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"format": "waypoint-tracked-characters", "schema_version": 1, "owner": "Testowner",
                       "characters": [{"name": "Arbrook", "surname": "Quillmere"}]}, fh)
        slugs = {s for _, s, _ in m.default_targets(con, m.load_roster(path)[0])}
        self.assertEqual(slugs, {"arbrook-quillmere", "testg-guildmate"})
        con.close()

    def run_main(self, m, argv):
        m.BASE, m.DB = self.tmp, self.db
        out = io.StringIO()
        with mock.patch.object(m, "_token"), mock.patch.object(m, "get", side_effect=fake_get), \
             mock.patch.object(sys, "argv", ["blizzard_pull.py"] + argv), redirect_stdout(out):
            m.main()
        return out.getvalue()

    def test_default_run_seeds_and_404_is_expected(self):
        m = load_bp()
        bp_db(self.db).close()
        out = self.run_main(m, ["--date", "2026-11-23"])  # no SystemExit: 404s are not failures
        with open(os.path.join(self.tmp, "raw", "blizzard-api", "2026-11-23", "summary.json"), encoding="utf-8") as fh:
            summ = json.load(fh)
        for slug in ("arbrook-garanley", "arbrook-norordale"):
            self.assertEqual(summ["characters"][slug]["status"], 404)
            self.assertIn("under level 10", summ["characters"][slug]["why"])
            self.assertIn(f"{slug}: HTTP 404", out)
        self.assertNotIn("arbrook-quillmere", summ["characters"])
        self.assertNotIn("tavrin-hollowfen", summ["characters"])
        con = sqlite3.connect(self.db)
        got = con.execute("SELECT c.surname, s.level FROM snapshots s JOIN characters c ON c.id=s.character_id "
                          "WHERE s.source='blizzard-api' ORDER BY c.surname").fetchall()
        self.assertEqual(got, [("Guildmate", 30), ("Rosandale", 47)])  # no fake level for the 404s
        self.assertEqual(con.execute("SELECT COUNT(*) FROM characters WHERE surname IN ('Garanley','Norordale')").fetchone()[0], 2)
        con.close()

    def test_no_db_unchanged(self):
        m = load_bp()
        bp_db(self.db).close()
        before = open(self.db, "rb").read()
        self.run_main(m, ["--no-db", "--date", "2026-11-23"])
        self.assertEqual(open(self.db, "rb").read(), before)  # no seed, no rows
        with open(os.path.join(self.tmp, "raw", "blizzard-api", "2026-11-23", "summary.json"), encoding="utf-8") as fh:
            summ = json.load(fh)
        self.assertEqual(set(summ["characters"]), {"arbrook-rosandale", "testg-guildmate"})

    def test_tracked_characters_flag_value_is_not_a_slug(self):
        m = load_bp()
        bp_db(self.db).close()
        path = os.path.join(self.tmp, "tc.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"format": "waypoint-tracked-characters", "schema_version": 1, "owner": "Testowner",
                       "characters": [{"name": "Arbrook", "surname": "Rosandale"}]}, fh)
        self.run_main(m, ["--no-db", "--date", "2026-11-23", "--tracked-characters", path])
        with open(os.path.join(self.tmp, "raw", "blizzard-api", "2026-11-23", "summary.json"), encoding="utf-8") as fh:
            self.assertEqual(set(json.load(fh)["characters"]), {"arbrook-rosandale", "testg-guildmate"})

    def test_bad_roster_fails_before_login(self):
        m = load_bp()
        bp_db(self.db).close()
        m.BASE, m.DB = self.tmp, self.db
        with mock.patch.object(m, "_token") as tok, mock.patch.object(sys, "argv", ["blizzard_pull.py", "--tracked-characters",
                                                                                os.path.join(self.tmp, "missing.json")]):
            with self.assertRaises(SystemExit):
                m.main()
        tok.assert_not_called()
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "raw")))


class BlizzardReviewFixes(BlizzardRoster):
    def tc(self, chars):
        path = os.path.join(self.tmp, "tc.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"format": "waypoint-tracked-characters", "schema_version": 1, "owner": "Testowner",
                       "characters": [{"name": n, "surname": s} for n, s in chars]}, fh)
        return path

    def summary(self):
        with open(os.path.join(self.tmp, "raw", "blizzard-api", "2026-11-23", "summary.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def test_tracked_characters_credential_path_refused(self):  # #5
        m = load_bp(); bp_db(self.db).close()
        m.BASE, m.DB = self.tmp, self.db
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(m, "_token") as tok, redirect_stdout(out), redirect_stderr(err), \
             mock.patch.object(sys, "argv", ["blizzard_pull.py", "--tracked-characters", "/x/.codex/auth.json"]):
            code = m.main()  # repo-wide exits_2_on_denial contract (Lead ruling ask-lrtvoa / ask-v544db)
        self.assertEqual((code, len(err.getvalue().splitlines())), (2, 1), err.getvalue())
        self.assertIn("refusing --tracked-characters", err.getvalue())
        self.assertIn("CREDENTIAL_PATH_DENIED", err.getvalue())
        for bad in ("/x", "Traceback", "path part"):  # the generic rule reason may name the denied component
            self.assertNotIn(bad, err.getvalue())
        tok.assert_not_called()

    def test_roster_case_insensitive_and_missing_warned(self):  # #6
        m = load_bp(); con = bp_db(self.db)
        out = io.StringIO()
        with redirect_stdout(out):
            got = m.default_targets(con, [("ARBROOK", "rosandale"), ("Testa", "Nobody")])
        con.close()
        self.assertEqual({s for _, s, _ in got}, {"arbrook-rosandale", "testg-guildmate"})
        self.assertIn("Testa Nobody", out.getvalue()); self.assertIn("not in characters", out.getvalue())

    def test_no_db_explicit_slugs_ignore_roster_list(self):  # #7, owner rule: the roster file must still carry an owner (checked first)
        m = load_bp(); bp_db(self.db).close()
        self.run_main(m, ["--no-db", "--date", "2026-11-23", "--tracked-characters", TC_FIX, "arbrook-rosandale"])
        self.assertEqual(set(self.summary()["characters"]), {"arbrook-rosandale"})

    def test_off_roster_own_slug_keeps_owner(self):  # #8
        m = load_bp(); bp_db(self.db).close()
        self.run_main(m, ["--no-db", "--date", "2026-11-23", "arbrook-quillmere", "brand-new"])
        ch = self.summary()["characters"]
        self.assertEqual(ch["arbrook-quillmere"]["owner"], OWNER)  # not the guildmate branch
        self.assertEqual(ch["brand-new"]["owner"], "guildmate")  # unknown slug: as before

    def test_off_roster_own_slug_uses_full_subdocs(self):  # #8
        m = load_bp(); bp_db(self.db).close()
        seen = []
        def pull(slug, outdir, subdocs=None, slim_attunement_quests=False):
            seen.append((slug, subdocs is m.SUBDOCS, slim_attunement_quests))
            return 404, None
        with mock.patch.object(m, "pull_char", side_effect=pull):
            self.run_main(m, ["--no-db", "--date", "2026-11-23", "arbrook-quillmere"])
        self.assertEqual(seen, [("arbrook-quillmere", True, False)])

    def test_db_run_seeds_from_config_roster(self):  # roster.py reads the config, no second list
        m = load_bp(); bp_db(self.db).close()
        self.run_main(m, ["--date", "2026-11-23", "--tracked-characters", self.tc([("Arbrook", "Rosandale"), ("Testa", "Newalt")])])
        con = sqlite3.connect(self.db)
        names = {(n, s) for n, s in con.execute("SELECT name, surname FROM characters")}
        con.close()
        self.assertIn(("Testa", "Newalt"), names)
        self.assertNotIn(("Arbrook", "Garanley"), names)  # not in this roster, so not seeded
        self.assertEqual(self.summary()["characters"]["testa-newalt"]["status"], 404)


def v3_of(doc):
    """A v4 daily snapshot -> the same day as a valid v3 document (no Wayscribe fields), like the
    box's pre-T-007 snapshots/2026-11-23 .. 2026-12-01."""
    d = copy.deepcopy(doc)
    d["schema_version"] = 3
    d.pop("wayscribe_note", None)
    for c in d["characters"]:
        c.pop("wayscribe", None)
        (c.get("missing") or {}).pop("wayscribe", None)
    for r in (d.get("day_diff") or {}).get("characters") or []:
        r.pop("wayscribe", None)
        if "wayscribe" in r["not_compared"]:
            r["not_compared"].remove("wayscribe")
    return d


class ReadsV3History(Base):
    """KG-WP-reportfix: the nine live v3 days (2026-11-23 .. 12-01) import; other versions are refused."""

    def test_v3_day_imports_and_records_its_version(self):
        from waypoint import schema_check
        def to_v3(d):
            v3 = v3_of(d)
            d.clear(); d.update(v3)
        self.write_snap(to_v3)
        with open(os.path.join(self.snaps, f"{DATE}.json"), encoding="utf-8") as fh:
            doc = json.load(fh)
        self.assertEqual(schema_check.errors_for(doc, schema_check.load_schema("v3/daily-snapshot.schema.json")), [])
        before = len(dump(self.db, "snapshots"))
        code, out, err = self.run_imp()
        self.assertEqual(code, 0, err)
        new = dump(self.db, "snapshots")[before:]
        self.assertEqual(len(new), 4)
        for r in new:
            extra = json.loads(r[11])
            self.assertEqual(extra["snapshot"]["schema_version"], 3)
            self.assertNotIn("wayscribe", extra)
        self.assertEqual(self.run_imp()[0], 0)  # idempotent like v4
        self.assertEqual(len(dump(self.db, "snapshots")), before + 4)

    def test_v4_shape_labelled_v3_is_refused(self):
        self.write_snap(lambda d: d.update(schema_version=3))  # still has wayscribe: not a valid v3 file
        before = dump(self.db, "snapshots")
        code, _, err = self.run_imp()
        self.assertEqual(code, 2); self.assertIn("v3/daily-snapshot.schema.json", err)
        self.assertEqual(dump(self.db, "snapshots"), before)

    def test_other_versions_still_refused(self):
        before = dump(self.db, "snapshots")
        for v in (1, 2, 7, "4", True):
            self.write_snap(lambda d: d.update(schema_version=v))
            code, _, err = self.run_imp()
            self.assertEqual(code, 2, v); self.assertIn(f"schema_version {v!r} is not waypoint-daily-snapshot v3 or v4 or v5 or v6", err)
        self.assertEqual(dump(self.db, "snapshots"), before)


if __name__ == "__main__":
    unittest.main()
