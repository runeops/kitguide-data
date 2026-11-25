"""Full inventory + equipped gear from Mastercraft and EllesmereUIBags_Alts (synthetic fixtures only)."""
import io, json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from waypoint import inventory as inv  # noqa: E402
from waypoint.daily_snapshot import InputRefused  # noqa: E402
from waypoint.schema_check import errors_for, load_schema  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "inventory")
ROSTER = os.path.join(FIX, "tracked_characters.json")
DATE = "2026-11-25"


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
        self.assertNotIn("Player-0000", text)    # GUIDs join the addons but are never output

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
                                 "ellesmere_scanned_ct": "2026-11-21 10:01 CT"}])
        eq = [d for d in dis if d["place"] == "equipped"]
        self.assertEqual(eq, [{"place": "equipped", "item_id": 279855, "slot_id": 15,
                               "mastercraft_item_id": None, "ellesmere_item_id": 279855}])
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

    def test_bad_item_string_fails_loudly(self):
        inp = self.copy("Mastercraft.lua", "EllesmereUIBags_Alts.lua")
        p = os.path.join(inp, "SavedVariables", "EllesmereUIBags_Alts.lua")
        with open(p, encoding="utf-8") as fh:
            text = fh.read().replace('"1:8170,20;', '"1:notanitem;')
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        with self.assertRaises(inv.InventoryError):
            build(inp)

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
        con.execute("INSERT INTO characters(name, surname, owner) VALUES ('Testa','Shaman','Nathan'),"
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

    def test_missing_db_is_exit_3_and_file_kept(self):
        out = os.path.join(self.tmp, "inv")
        code, _, err = run("--date", DATE, "--input", FIX, "--tracked-characters", ROSTER, "--out", out,
                           "--db", os.path.join(self.tmp, "nope.db"))
        self.assertEqual(code, 3)
        self.assertTrue(os.path.isfile(os.path.join(out, f"{DATE}.json")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "nope.db")))  # never created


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
