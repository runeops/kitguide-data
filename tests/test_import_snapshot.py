"""T-005: import snapshots/<date>.json into snapshots rows, seed Galefang + Oathforge, roster-based Blizzard targets.

Temp databases and synthetic snapshots only; never the real waypoint.db; no network.
"""
import copy, importlib.util, io, json, os, shutil, sqlite3, sys, tempfile, unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from waypoint import import_snapshot as imp, roster  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "import_snapshot")
SNAPS = os.path.join(FIX, "snapshots")
SCHEMA_SQL = os.path.join(ROOT, "db", "schema.sql")
DATE = "2026-11-23"
TAKEN = "2026-11-23 00:00:00"

COLS = "id,character_id,taken_at,source,level,ilvl,gold_copper,gear_json,talents_json,professions_json,is_summary,extra_json"


def make_db(path, chars=(("Testa", "Banker", "Nathan"), ("Testa", "Second", "Nathan"), ("Testa", "Third", "Nathan"),
                         ("Testa", "Fifth", "Nathan"))):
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
        self.assertEqual(extra["snapshot"]["schema_version"], 3)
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
        self.assertTrue({("Arcanet", "Galefang"), ("Arcanet", "Oathforge")} <= names)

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
                    "VALUES('Arcanet','Veilwind','us','Nathan','Rogue','Skyborne','Alliance')")
        con.commit()
        added = roster.seed(con); con.commit()
        self.assertEqual(added, ["Arcanet Galefang", "Arcanet Oathforge"])
        rows = con.execute("SELECT name,surname,region,owner,class,race,faction FROM characters "
                           "WHERE surname IN ('Galefang','Oathforge') ORDER BY surname").fetchall()
        self.assertEqual(rows, [("Arcanet", "Galefang", "us", "Nathan", "Hunter", "Skyborne", "Alliance"),
                                ("Arcanet", "Oathforge", "us", "Nathan", "Paladin", "Human", "Alliance")])
        before = con.execute("SELECT * FROM characters ORDER BY id").fetchall()
        self.assertEqual(roster.seed(con), []); con.commit()
        self.assertEqual(con.execute("SELECT * FROM characters ORDER BY id").fetchall(), before)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM characters WHERE surname IN ('Skyweaver')").fetchone()[0], 0)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM characters WHERE surname='Veilwind'").fetchone()[0], 1)
        con.close()

    def test_seed_keeps_existing_row_as_is(self):
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO characters(name,surname,region,owner,class) VALUES('Arcanet','Galefang','us','Nathan',NULL)")
        con.commit()
        self.assertEqual(roster.seed(con), ["Arcanet Oathforge"]); con.commit()
        self.assertIsNone(con.execute("SELECT class FROM characters WHERE surname='Galefang'").fetchone()[0])
        con.close()


def load_bp():
    spec = importlib.util.spec_from_file_location("bp_t005", os.path.join(ROOT, "scripts", "blizzard_pull.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def bp_db(path):
    con = sqlite3.connect(path)
    with open(SCHEMA_SQL, encoding="utf-8") as fh:
        con.executescript(fh.read())
    for n, s, o in (("Arcanet", "Runestorm", "Nathan"), ("Arcanet", "Veilwind", "Nathan"),
                    ("Testg", "Guildmate", "guildmate"), ("Tenacra", "Skyweaver", None)):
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
    if path == "/profile/wow/character/arcanet-runestorm":
        return 200, {"id": 7, "name": "Arcanet", "surname": "Runestorm", "level": 47,
                     "equipped_item_level": 40, "last_login_timestamp": 1763884800000}, None
    if path == "/profile/wow/character/testg-guildmate":
        return 200, {"id": 9, "name": "Testg", "surname": "Guildmate", "level": 30,
                     "equipped_item_level": 25, "last_login_timestamp": 1763884800000}, None
    return 404, None, None  # sub-10 alts (Galefang, Oathforge) and every subdocument


class BlizzardRoster(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "waypoint.db")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_default_targets_roster(self):
        m = load_bp()
        con = bp_db(self.db)
        roster.seed(con); con.commit()
        slugs = {s: o for _, s, o in m.default_targets(con, m.load_roster(None))}
        self.assertEqual(slugs, {"arcanet-runestorm": "Nathan", "arcanet-galefang": "Nathan",
                                 "arcanet-oathforge": "Nathan", "testg-guildmate": "guildmate"})
        con.close()

    def test_tracked_characters_override(self):
        m = load_bp()
        con = bp_db(self.db)
        path = os.path.join(self.tmp, "tc.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"format": "waypoint-tracked-characters", "schema_version": 1,
                       "characters": [{"name": "Arcanet", "surname": "Veilwind"}]}, fh)
        slugs = {s for _, s, _ in m.default_targets(con, m.load_roster(path))}
        self.assertEqual(slugs, {"arcanet-veilwind", "testg-guildmate"})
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
        for slug in ("arcanet-galefang", "arcanet-oathforge"):
            self.assertEqual(summ["characters"][slug]["status"], 404)
            self.assertIn("under level 10", summ["characters"][slug]["why"])
            self.assertIn(f"{slug}: HTTP 404", out)
        self.assertNotIn("arcanet-veilwind", summ["characters"])
        self.assertNotIn("tenacra-skyweaver", summ["characters"])
        con = sqlite3.connect(self.db)
        got = con.execute("SELECT c.surname, s.level FROM snapshots s JOIN characters c ON c.id=s.character_id "
                          "WHERE s.source='blizzard-api' ORDER BY c.surname").fetchall()
        self.assertEqual(got, [("Guildmate", 30), ("Runestorm", 47)])  # no fake level for the 404s
        self.assertEqual(con.execute("SELECT COUNT(*) FROM characters WHERE surname IN ('Galefang','Oathforge')").fetchone()[0], 2)
        con.close()

    def test_no_db_unchanged(self):
        m = load_bp()
        bp_db(self.db).close()
        before = open(self.db, "rb").read()
        self.run_main(m, ["--no-db", "--date", "2026-11-23"])
        self.assertEqual(open(self.db, "rb").read(), before)  # no seed, no rows
        with open(os.path.join(self.tmp, "raw", "blizzard-api", "2026-11-23", "summary.json"), encoding="utf-8") as fh:
            summ = json.load(fh)
        self.assertEqual(set(summ["characters"]), {"arcanet-runestorm", "testg-guildmate"})

    def test_tracked_characters_flag_value_is_not_a_slug(self):
        m = load_bp()
        bp_db(self.db).close()
        path = os.path.join(self.tmp, "tc.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"format": "waypoint-tracked-characters", "schema_version": 1,
                       "characters": [{"name": "Arcanet", "surname": "Runestorm"}]}, fh)
        self.run_main(m, ["--no-db", "--date", "2026-11-23", "--tracked-characters", path])
        with open(os.path.join(self.tmp, "raw", "blizzard-api", "2026-11-23", "summary.json"), encoding="utf-8") as fh:
            self.assertEqual(set(json.load(fh)["characters"]), {"arcanet-runestorm", "testg-guildmate"})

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


if __name__ == "__main__":
    unittest.main()
