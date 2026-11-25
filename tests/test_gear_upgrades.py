"""Gear upgrade suggestions and Forever item data (synthetic data; no network, no live DB)."""
import copy, io, json, os, shutil, sqlite3, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from waypoint import gear_upgrades as gu, inventory as inv, itemdb  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "itemdb")
INV_FIX = os.path.join(HERE, "fixtures", "inventory")
REAL_CFG = itemdb.load_config()


def item(iid, name, inv_type, stats, req=40, cls=4, sub=1, q=2, bop=False, allow=-1, src="computed"):
    return {"id": iid, "name": name, "quality": q, "ilvl": req + 5, "req": req, "inv": inv_type, "cls": cls,
            "sub": sub, "allow": allow, "bop": bop, "stats": stats, "source": src}


ITEMS = {
    275010: item(275010, "Strongly Scented Hood", 1, [[45, 15], [6, 21]], req=42, bop=True),   # equipped head
    10769: item(10769, "Glowing Eye of Mordresh", 2, [[41, 20], [5, 8], [42, 7]], req=36, cls=4, sub=0, bop=True),
    14774: item(14774, "Owned Crown", 1, [[45, 30]], req=40),                                  # in bags: +14.85
    500: item(500, "AH Neck", 2, [[45, 30]], req=45, sub=0),                                    # AH: neck upgrade
    501: item(501, "Pricey Neck", 2, [[45, 60]], req=45, sub=0),                                # over the AH cap
    502: item(502, "Plate Helm", 1, [[45, 90]], req=45, sub=4),                                 # shaman can't wear plate
    503: item(503, "Future Helm", 1, [[45, 90]], req=55),                                       # level too high
    504: item(504, "Trinket", 12, [[45, 90]], req=40, sub=0),                                  # never scored
    505: item(505, "Priest Robe", 5, [[45, 90]], req=40, allow=16),                             # priest only
    506: item(506, "Mail Legs", 7, [[45, 40]], req=40, sub=3),                                  # mail at 40: ok
}
CFG = copy.deepcopy(REAL_CFG)
CFG["characters"] = {"testa-shaman": {"class": "Shaman", "spec": "test", "weights": {"45": 1.0, "6": 0.15, "5": 0.45,
                                                                                    "41": 0.3, "42": 0.85}},
                     "testo-druid": {"class": "Druid", "spec": "test", "weights": {"45": 1.0}}}
CFG["top_n"] = 5


class ItemDbCompute(unittest.TestCase):
    def test_formula_matches_connector_values(self):
        idx = itemdb.compute_index(FIX)
        self.assertEqual(idx[275010]["stats"], [[45, 15], [6, 21]])            # connector: +15 SP, +21 Spirit
        self.assertEqual(idx[10769]["stats"], [[41, 20], [5, 8], [42, 7]])
        self.assertTrue(idx[275010]["bop"])
        self.assertEqual((idx[90001]["cls"], idx[90001]["sub"]), (4, 4))
        self.assertNotIn(90002, idx)                                              # bags are not gear
        self.assertEqual([s for s, _ in idx[90003]["stats"]], [5])                # unknown stat id dropped

    def test_connector_first_and_merge(self):
        tmp = tempfile.mkdtemp()
        try:
            ans = os.path.join(tmp, "ans.txt")
            with open(ans, "w", encoding="utf-8") as fh:
                fh.write('prefix {"schemaVersion":1,"dataset":"d1","resource":"items","source":{"build":"b1","observedAt":"2026-11-25"},'
                         '"data":[{"id":275010,"name":"Strongly Scented Hood","quality":3,"class":4,"subclass":1,"slot":1,'
                         '"level":47,"reqLevel":42,"bonding":1,"stats":[[45,16],[6,21],[86,9]]}],"missingIds":[]} suffix')
            out = os.path.join(tmp, "items.json")
            self.assertEqual(itemdb.merge_connector(ans, out), 1)
            with open(out, encoding="utf-8") as fh:
                doc = json.load(fh)
            db = itemdb.ItemDB(itemdb.compute_index(FIX), {int(k): v for k, v in doc["items"].items()}, "b1")
            rec = db.get(275010)
            self.assertEqual((rec["source"], rec["stats"]), ("warcraft-forever", [[45, 16], [6, 21]]))  # 86 inferred: dropped
            self.assertEqual(db.get(10769)["source"], "computed")
            with open(ans, "w", encoding="utf-8") as fh:
                fh.write('{"resource":"recipes","data":[]}')
            with self.assertRaises(itemdb.ItemDataError):
                itemdb.merge_connector(ans, out)
        finally:
            shutil.rmtree(tmp)


class Usable(unittest.TestCase):
    def test_proficiency_level_class_and_slots(self):
        u = lambda i, cls="Shaman", lvl=49: gu.usable(ITEMS[i], cls, lvl, CFG)
        self.assertTrue(u(14774))
        self.assertFalse(u(502))                       # plate
        self.assertFalse(u(503))                       # required level 55
        self.assertFalse(u(504))                       # trinkets never suggested
        self.assertFalse(u(505))                       # AllowableClass = priest
        self.assertTrue(u(506))                        # mail at 40
        self.assertFalse(u(506, lvl=39))
        self.assertFalse(u(506, cls="Priest"))
        self.assertTrue(u(505, cls="Priest"))


class Suggest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.db_path = os.path.join(cls.tmp, "w.db")
        con = sqlite3.connect(cls.db_path)
        with open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8") as fh:
            con.executescript(fh.read())
        con.execute("INSERT INTO characters(id, name, surname, owner, class) VALUES (1,'Testa','Shaman','Nathan','Shaman'),"
                    "(2,'Testo','Druid','Nathan','Druid'),(3,'Testg','Guildmate','guildmate','Shaman')")
        gear = [{"slot": "Head", "id": 275010, "name": "Strongly Scented Hood"},
                {"slot": "Neck", "id": 10769, "name": "Glowing Eye of Mordresh"}]
        con.execute("INSERT INTO snapshots(character_id, taken_at, source, level, gear_json) VALUES "
                    "(1, '2026-11-25 09:46:17', 'blizzard-api', 49, ?), (2, '2026-11-23 03:09:00', 'savedvariables', 5, NULL),"
                    "(3, '2026-11-25 09:46:17', 'blizzard-api', 49, ?)", (json.dumps(gear), json.dumps(gear)))
        con.commit(); con.close()
        cls.inv_doc = inv.build("2026-11-25", INV_FIX, os.path.join(INV_FIX, "tracked_characters.json"))
        cls.inv_path = os.path.join(cls.tmp, "inv.json")
        with open(cls.inv_path, "w", encoding="utf-8") as fh:
            fh.write(inv.dumps(cls.inv_doc))
        cls.ah = os.path.join(cls.tmp, "ah.json")
        with open(cls.ah, "w", encoding="utf-8") as fh:
            json.dump({"house": "us-111", "as_of": "2026-11-25T15:26:12Z", "prices": {
                "500": {"min_unit": 50000, "quantity": 3}, "501": {"min_unit": 500000, "quantity": 1},
                "502": {"min_unit": 100, "quantity": 1}}}, fh)
        cls.db = itemdb.ItemDB(ITEMS, {}, "test")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def build(self, inventory=True, ah=True):
        return gu.build("2026-11-25", self.db_path, os.path.join(self.tmp, "raw"), self.inv_path if inventory else None,
                        self.ah if ah else None, CFG, self.db, rewards=[])

    def test_owned_and_ah_upgrades_ranked(self):
        doc = self.build()
        row = {r["slug"]: r for r in doc["characters"]}["testa-shaman"]
        self.assertEqual(row["equipped_source"], "blizzard-api")
        got = [(u["slot"], u["name"], u["kind"]) for u in row["upgrades"]]
        self.assertEqual(got, [("Neck", "AH Neck", "ah"), ("Head", "Owned Crown", "owned")])
        neck = row["upgrades"][0]
        self.assertEqual((neck["gain"], neck["price"], neck["replaces"]), (14.45, 50000, "Glowing Eye of Mordresh"))
        self.assertEqual(row["upgrades"][1]["where"], "bags")

    def test_set_breaking_swap_flagged_and_last(self):
        items = copy.deepcopy(ITEMS)
        items[275010]["set"] = items[10769]["set"] = 7   # head + neck: a worn 2-piece set
        db = itemdb.ItemDB(items, {}, "test", {7: {"name": "Test Vestments", "items": [275010, 10769], "thresholds": [2]}})
        cfg = copy.deepcopy(CFG)
        doc = gu.build("2026-11-25", self.db_path, os.path.join(self.tmp, "raw"), self.inv_path, self.ah, cfg, db, rewards=[])
        row = {r["slug"]: r for r in doc["characters"]}["testa-shaman"]
        self.assertEqual([u["name"] for u in row["upgrades"]], ["AH Neck", "Owned Crown"])
        for u in row["upgrades"]:
            self.assertEqual(u["breaks_set"], {"name": "Test Vestments", "worn": 2, "lost_bonus_at": 2})
        self.assertIn("loses Test Vestments 2-pc bonus", gu.lines({"characters": [row]})[0])
        # a non-breaking upgrade ranks ahead of a bigger set-breaking one
        items[600] = item(600, "Mail Legs Plus", 7, [[45, 5]], req=40, sub=3)
        with open(self.ah, encoding="utf-8") as fh:
            ah = json.load(fh)
        ah["prices"]["600"] = {"min_unit": 100, "quantity": 1}
        ah_path = os.path.join(self.tmp, "ah2.json")
        with open(ah_path, "w", encoding="utf-8") as fh:
            json.dump(ah, fh)
        doc = gu.build("2026-11-25", self.db_path, os.path.join(self.tmp, "raw"), self.inv_path, ah_path, cfg, db, rewards=[])
        row = {r["slug"]: r for r in doc["characters"]}["testa-shaman"]
        self.assertEqual([u["name"] for u in row["upgrades"]], ["Mail Legs Plus", "AH Neck", "Owned Crown"])

    def test_no_inventory_and_no_ah(self):
        row = {r["slug"]: r for r in self.build(inventory=False, ah=False)["characters"]}["testa-shaman"]
        self.assertEqual(row["upgrades"], [])
        self.assertIn("No inventory scan on the box: bags/bank/mail not checked.", row["notes"])

    def test_under_ten_uses_inventory_gear_or_unknown(self):
        row = {r["slug"]: r for r in self.build()["characters"]}["testo-druid"]
        self.assertIsNone(row["equipped_source"])     # fixture druid has no gear scan
        self.assertTrue(any(n.startswith("Equipped gear unknown") for n in row["notes"]))

    def test_guildmates_never_read(self):
        chars = gu.db_characters(self.db_path)
        self.assertEqual(sorted(chars), ["testa-shaman", "testo-druid"])

    def test_wrong_house_refused(self):
        bad = os.path.join(self.tmp, "bad.json")
        with open(bad, "w", encoding="utf-8") as fh:
            json.dump({"house": "us-110", "prices": {}}, fh)
        with self.assertRaises(gu.GearError):
            gu.load_ah(bad)


class Rugged(unittest.TestCase):
    def test_counts_and_disagreement_text(self):
        doc = inv.build("2026-11-25", INV_FIX, os.path.join(INV_FIX, "tracked_characters.json"))
        rows = {r["slug"]: r for r in doc["characters"]}
        r = gu.rugged(rows["testa-shaman"], "2026-11-25")
        self.assertEqual(r["total"], 560)
        self.assertIn("Rugged Leather banked: 560 / 600 (bags 40, bank 500, mail 20; inventory 2026-11-25", r["text"])
        self.assertIn("bank Mastercraft 500 vs EllesmereUI 20", r["text"])
        self.assertIn("unknown / 600 (bank never scanned)", gu.rugged(rows["testo-druid"], "2026-11-25")["text"])
        self.assertIn("unknown / 600 (no inventory scan", gu.rugged(None, None)["text"])

    def test_lines(self):
        doc = {"characters": [
            {"slug": "arcanet-runestorm", "equipped_source": "blizzard-api", "upgrades": [
                {"slot": "Neck", "name": "AH Neck", "gain": 14.45, "kind": "ah", "price": 50000, "where": "us-111 AH"}],
             "rugged_leather": {"text": "Rugged Leather banked: unknown / 600 (no inventory scan on the box)"}},
            {"slug": "arcanet-galefang", "equipped_source": None, "upgrades": []}]}
        self.assertEqual(gu.lines(doc), [
            "Runestorm: Neck: AH Neck (+14.45, AH 5g) · Rugged Leather banked: unknown / 600 (no inventory scan on the box)",
            "Galefang: gear unknown"])
        self.assertEqual((gu.money(238), gu.money(57400), gu.money(80000)), ("2s 38c", "5g 74s", "8g"))


class Config(unittest.TestCase):
    def test_every_roster_character_has_weights(self):
        with open(os.path.join(ROOT, "config", "tracked_characters.json"), encoding="utf-8") as fh:
            roster = json.load(fh)["characters"]
        from waypoint.daily_snapshot import _companion
        slugs = {_companion().slug_of(c["name"], c["surname"]) for c in roster}
        self.assertEqual(slugs, set(REAL_CFG["characters"]))
        self.assertIn("ESTIMATES", REAL_CFG["weights_note"])
        for c in REAL_CFG["characters"].values():
            self.assertIn(c["class"], REAL_CFG["proficiency"])
            for k in c["weights"]:
                self.assertIn(int(k), itemdb.STAT_NAMES)


if __name__ == "__main__":
    unittest.main()
