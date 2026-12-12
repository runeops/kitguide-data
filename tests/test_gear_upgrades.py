"""Gear upgrade suggestions and Forever item data (synthetic data; no network, no live DB)."""
import copy, io, json, os, shutil, sqlite3, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from waypoint import gear_upgrades as gu, inventory as inv, itemdb  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "itemdb")
INV_FIX = os.path.join(HERE, "fixtures", "inventory")
REAL_CFG = itemdb.load_config()


import test_tracked_characters_hygiene as hyg  # noqa: E402

setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the fixture roster's owner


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
TRACKED = {"items": [{"item_id": 8170, "name": "Rugged Leather",
                      "targets": [{"character": "Testa Shaman", "goal": 600}]}]}


def prices_doc(prices, as_of="2026-11-25T15:26:12Z"):
    return {"format": "waypoint-ah-prices", "schema_version": 1, "house": "us-111", "house_id": 111, "house_key": 3,
            "region": "us", "as_of": as_of, "source": "test",
            "prices": {k: {"median_unit": None, "min_unit": v["min_unit"], "quantity": v.get("quantity")}
                       for k, v in prices.items()}}


class ItemDbCompute(unittest.TestCase):
    def test_formula_matches_connector_values(self):
        idx = itemdb.compute_index(FIX)
        self.assertEqual(idx[275010]["stats"], [[45, 15], [6, 21]])            # connector: +15 SP, +21 Spirit
        self.assertEqual(idx[10769]["stats"], [[41, 20], [5, 8], [42, 7]])
        self.assertTrue(idx[275010]["bop"])
        self.assertEqual((idx[90001]["cls"], idx[90001]["sub"]), (4, 4))
        self.assertNotIn(90002, idx)                                              # bags are not gear
        self.assertEqual([s for s, _ in idx[90003]["stats"]], [5])                # unknown stat id dropped

    def test_item_sets(self):
        self.assertEqual(itemdb.compute_sets(FIX), {7: {"name": "Test Vestments", "items": [10769, 275010],
                                                        "thresholds": [2, 4]}})

    def test_connector_first_and_merge(self):
        tmp = tempfile.mkdtemp()
        try:
            ans = os.path.join(tmp, "ans.txt")
            with open(ans, "w", encoding="utf-8") as fh:
                fh.write('prefix {"schemaVersion":1,"dataset":"d1","resource":"items","source":{"build":"b1","observedAt":"2026-11-25"},'
                         '"data":[{"id":275010,"name":"Strongly Scented Hood","quality":3,"class":4,"subclass":1,"slot":1,'
                         '"level":47,"reqLevel":42,"bonding":1,"stats":[[45,16],[6,21],[86,9]]}],"missingIds":[]} suffix')
            out = os.path.join(tmp, "items.json")
            self.assertEqual(itemdb.merge_connector(ans, out, client_build="b1"), 1)
            with self.assertRaises(itemdb.ItemDataError):             # not the pinned build
                itemdb.merge_connector(ans, out, client_build="b2")
            with open(out, encoding="utf-8") as fh:
                doc = json.load(fh)
            db = itemdb.ItemDB(itemdb.compute_index(FIX), {int(k): v for k, v in doc["items"].items()}, "b1")
            rec = db.get(275010)
            self.assertEqual((rec["source"], rec["stats"]), ("warcraft-forever", [[45, 16], [6, 21]]))  # 86 inferred: dropped
            self.assertEqual(db.get(10769)["source"], "computed")
            # a newer build replaces, never mixes
            with open(ans, "w", encoding="utf-8") as fh:
                fh.write('{"resource":"items","source":{"build":"b2"},"data":[{"id":10769,"name":"Eye","stats":[[5,9]]}]}')
            itemdb.merge_connector(ans, out, client_build="b2")
            with open(out, encoding="utf-8") as fh:
                self.assertEqual(sorted(json.load(fh)["items"]), ["10769"])
            with open(ans, "w", encoding="utf-8") as fh:
                fh.write('{"resource":"recipes","data":[]}')
            with self.assertRaises(itemdb.ItemDataError):
                itemdb.merge_connector(ans, out, client_build="b2")
        finally:
            shutil.rmtree(tmp)


class ItemDbGuards(unittest.TestCase):
    def test_download_needs_approval(self):
        tmp = tempfile.mkdtemp()
        try:
            def opener(*a, **k):
                raise AssertionError("network used without approval")
            with self.assertRaises(itemdb.ItemDataError) as cm:
                itemdb.download("b9", tmp, opener=opener, approved=False)
            self.assertIn("needs the owner's OK", str(cm.exception))
            # The owner approved wago.tools on 2026-11-25 12:26 CT (card): the shipped config must say so,
            # and only a literal true counts (see test_only_a_literal_true_approves_the_download).
            self.assertIs(REAL_CFG["client_tables_download"]["approved"], True)
            self.assertIn("the owner", REAL_CFG["client_tables_download"]["approved_by"])
        finally:
            shutil.rmtree(tmp)

    def test_only_a_literal_true_approves_the_download(self):
        from unittest import mock
        tmp = tempfile.mkdtemp()
        try:
            def opener(*a, **k):
                raise AssertionError("network used without approval")
            for value in ("false", "true", 1, None):
                with mock.patch.object(itemdb, "load_config",
                                       return_value={"client_tables_download": {"approved": value}}):
                    with self.assertRaises(itemdb.ItemDataError):
                        itemdb.download("b9", tmp, opener=opener)
        finally:
            shutil.rmtree(tmp)

    def test_explicit_approval_must_be_literal_true_too(self):
        tmp = tempfile.mkdtemp()
        try:
            def opener(*a, **k):
                raise AssertionError("network used without approval")
            with self.assertRaises(itemdb.ItemDataError):
                itemdb.download("b9", tmp, opener=opener, approved="false")
        finally:
            shutil.rmtree(tmp)

    def test_approved_download_fetches_missing_tables_and_skips_cached_ones(self):
        from unittest import mock
        tmp = tempfile.mkdtemp()
        try:
            folder = os.path.join(tmp, "wago-b9")
            os.makedirs(folder)
            with open(os.path.join(folder, "Item.csv"), "w", encoding="utf-8") as fh:
                fh.write("ID,x\n1,2\n")
            asked = []

            class Resp(io.BytesIO):
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

            def opener(req, timeout):
                asked.append(req.full_url)
                return Resp(b"ID,y\n1,3\n")
            with mock.patch.object(itemdb.time, "sleep"):
                itemdb.download("b9", tmp, opener=opener, approved=True)
            self.assertEqual(len(asked), len(itemdb.TABLES) - 1)          # Item.csv was cached
            self.assertTrue(all("build=b9" in u and u.startswith("https://wago.tools/") for u in asked))
            self.assertEqual(sorted(os.listdir(folder)), sorted(f"{t}.csv" for t in itemdb.TABLES))
            def bad(req, timeout):
                return Resp(b"<html>")
            os.remove(os.path.join(folder, "ItemSet.csv"))
            with mock.patch.object(itemdb.time, "sleep"), self.assertRaises(itemdb.ItemDataError):
                itemdb.download("b9", tmp, opener=bad, approved=True)       # not a CSV: refused
        finally:
            shutil.rmtree(tmp)

    def test_connector_export_without_a_build_is_not_used(self):
        tmp = tempfile.mkdtemp()
        try:
            cfg = os.path.join(tmp, "gear.json")
            with open(cfg, "w", encoding="utf-8") as fh:
                json.dump({"client_build": "b2"}, fh)
            conn = os.path.join(tmp, "items.json")
            with open(conn, "w", encoding="utf-8") as fh:
                json.dump({"items": {"1": {"id": 1, "stats": [[5, 1]]}}}, fh)
            with open(os.path.join(tmp, "itemdb-b2.json"), "w", encoding="utf-8") as fh:
                json.dump({"build": "b1", "items": {"1": {"id": 1}}}, fh)     # index for another build
            db = itemdb.ItemDB.load(cfg, conn, tmp)
            self.assertEqual((db.connector, db.computed), ({}, {}))
            self.assertEqual(len(db.notes), 2)
        finally:
            shutil.rmtree(tmp)

    def test_connector_export_from_another_build_is_not_used(self):
        tmp = tempfile.mkdtemp()
        try:
            cfg = os.path.join(tmp, "gear.json")
            with open(cfg, "w", encoding="utf-8") as fh:
                json.dump({"client_build": "b2"}, fh)
            conn = os.path.join(tmp, "items.json")
            with open(conn, "w", encoding="utf-8") as fh:
                json.dump({"build": "b1", "items": {"1": {"id": 1, "stats": [[5, 1]]}}}, fh)
            db = itemdb.ItemDB.load(cfg, conn, tmp)
            self.assertEqual(db.connector, {})
            self.assertTrue(db.notes)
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
        early_mail = dict(ITEMS[506], req=30)
        self.assertFalse(gu.usable(early_mail, "Shaman", 39, CFG))   # mail opens at 40 (Forever client data)
        self.assertTrue(gu.usable(early_mail, "Shaman", 40, CFG))
        self.assertFalse(u(506, cls="Priest"))
        self.assertTrue(u(505, cls="Priest"))

    def test_forever_weapon_rules(self):
        polearm = item(700, "Polearm", 17, [[3, 10]], req=10, cls=2, sub=6)
        self.assertFalse(gu.usable(polearm, "Hunter", 19, CFG))        # polearms open at 20
        self.assertTrue(gu.usable(polearm, "Hunter", 20, CFG))
        self.assertTrue(gu.usable(polearm, "Druid", 20, CFG))          # Forever: druids too
        off = item(701, "Off-hand Axe", 22, [[3, 10]], req=10, cls=2, sub=0)
        self.assertFalse(gu.usable(off, "Hunter", 19, CFG))            # dual wield at 20
        self.assertTrue(gu.usable(off, "Hunter", 20, CFG))
        self.assertFalse(gu.usable(off, "Shaman", 49, CFG))            # not verified for Forever: off
        mace2h = item(702, "Maul", 17, [[4, 10]], req=10, cls=2, sub=5)
        self.assertTrue(gu.usable(mace2h, "Shaman", 49, CFG))          # Forever: baseline for shamans


class Suggest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.db_path = os.path.join(cls.tmp, "w.db")
        con = sqlite3.connect(cls.db_path)
        with open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8") as fh:
            con.executescript(fh.read())
        con.execute("INSERT INTO characters(id, name, surname, owner, class) VALUES (1,'Testa','Shaman','Testowner','Shaman'),"
                    "(2,'Testo','Druid','Testowner','Druid'),(3,'Testg','Guildmate','guildmate','Shaman')")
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
        cls.ah = cls.write_ah({"500": {"min_unit": 50000, "quantity": 3}, "501": {"min_unit": 500000, "quantity": 1},
                               "502": {"min_unit": 100, "quantity": 1}})
        cls.db = itemdb.ItemDB(ITEMS, {}, "test")

    @classmethod
    def write_ah(cls, prices, name="ah.json", as_of="2026-11-25T15:26:12Z"):
        path = os.path.join(cls.tmp, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(prices_doc(prices, as_of), fh)
        return path

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def build(self, inventory=True, ah=True, db=None, cfg=None, ah_path=None, date="2026-11-25"):
        return gu.build(date, self.db_path, os.path.join(self.tmp, "raw"), self.inv_path if inventory else None,
                        (ah_path or self.ah) if ah else None, cfg or CFG, db or self.db, rewards=[], tracked=TRACKED)

    def row(self, doc, slug="testa-shaman"):
        return {r["slug"]: r for r in doc["characters"]}[slug]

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
        row = self.row(self.build(db=db, cfg=cfg))
        self.assertEqual([u["name"] for u in row["upgrades"]], ["AH Neck", "Owned Crown"])
        for u in row["upgrades"]:
            self.assertEqual(u["breaks_set"], {"name": "Test Vestments", "worn": 2, "lost_bonus_at": 2})
        self.assertIn("loses Test Vestments 2-pc bonus", gu.lines({"characters": [row]})[0])
        # a non-breaking upgrade ranks ahead of a bigger set-breaking one
        items[600] = item(600, "Mail Legs Plus", 7, [[45, 5]], req=45, sub=3)
        ah_path = self.write_ah({"500": {"min_unit": 50000}, "600": {"min_unit": 100}}, "ah2.json")
        row = self.row(self.build(db=db, cfg=cfg, ah_path=ah_path))
        self.assertEqual([u["name"] for u in row["upgrades"]], ["Mail Legs Plus", "AH Neck", "Owned Crown"])

    def test_safe_swap_beats_bigger_set_breaking_swap_in_the_same_slot(self):
        items = copy.deepcopy(ITEMS)
        items[275010]["set"] = items[10769]["set"] = 7
        items[601] = item(601, "Safe Neck", 2, [[45, 20]], req=45, sub=0)   # +4.45, below AH Neck's +14.45
        items[601]["set"] = 7                                    # same set: keeps the bonus
        db = itemdb.ItemDB(items, {}, "test", {7: {"name": "Test Vestments", "items": [275010, 10769, 601],
                                                   "thresholds": [2]}})
        ah_path = self.write_ah({"500": {"min_unit": 50000}, "601": {"min_unit": 900}}, "ah3.json")
        neck = [u for u in self.row(self.build(db=db, ah_path=ah_path))["upgrades"] if u["slot"] == "Neck"]
        self.assertEqual([(u["name"], u["gain"], "breaks_set" in u) for u in neck], [("Safe Neck", 4.45, False)])

    def test_no_inventory_and_no_ah(self):
        row = {r["slug"]: r for r in self.build(inventory=False, ah=False)["characters"]}["testa-shaman"]
        self.assertEqual(row["upgrades"], [])
        self.assertIn("No inventory scan on the box: bags/bank/mail not checked.", row["notes"])

    def test_unknown_gear_gives_no_suggestions(self):
        items = copy.deepcopy(ITEMS)
        items[800] = item(800, "Cheap Druid Neck", 2, [[45, 30]], req=1, sub=0)   # would be "+30" against 0
        ah_path = self.write_ah({"800": {"min_unit": 10}}, "ah4.json")
        row = self.row(self.build(db=itemdb.ItemDB(items, {}, "test"), ah_path=ah_path), "testo-druid")
        self.assertIsNone(row["equipped_source"])     # fixture druid has no gear scan
        self.assertEqual(row["upgrades"], [])
        self.assertTrue(any(n.startswith("Equipped gear unknown") for n in row["notes"]))
        self.assertEqual(gu.lines({"characters": [row]}), ["Druid: gear unknown"])

    def test_slot_with_unknown_stats_is_skipped(self):
        items = copy.deepcopy(ITEMS)
        items[10769]["stats"] = []                   # green neck, no stats seen (random suffix?)
        row = self.row(self.build(db=itemdb.ItemDB(items, {}, "test")))
        self.assertNotIn("Neck", [u["slot"] for u in row["upgrades"]])
        self.assertEqual(row["unknown_slots"], ["Neck"])
        self.assertIn("[Neck: stats unknown]", gu.lines({"characters": [row]})[0])

    def test_ah_level_window_per_character(self):
        items = copy.deepcopy(ITEMS)
        items[801] = item(801, "Low Neck", 2, [[45, 40]], req=10, sub=0)   # fetched for a low alt
        ah_path = self.write_ah({"801": {"min_unit": 10}}, "ah5.json")
        row = self.row(self.build(db=itemdb.ItemDB(items, {}, "test"), ah_path=ah_path, inventory=False))
        self.assertEqual(row["upgrades"], [])        # req 10 is outside 49's window of 8

    def test_report_date_cutoff(self):
        row = self.row(self.build(date="2026-11-24", inventory=False, ah=False))
        self.assertIsNone(row["equipped_source"])    # the 25 Nov API row is in the future for 24 Nov
        with self.assertRaises(gu.GearError):
            self.build(date="2026-11-24")             # 25 Nov inventory file is after --date

    def test_stale_ah_prices_noted(self):
        old = self.write_ah({"500": {"min_unit": 50000}}, "ah6.json", as_of="2026-11-20T15:00:00Z")
        doc = self.build(ah_path=old)
        self.assertTrue(any("stale" in n for n in doc["notes"]))

    def test_reward_candidates(self):
        rewards = [{"item_id": 506, "source": "Quest: Test Legs"}]
        doc = gu.build("2026-11-25", self.db_path, os.path.join(self.tmp, "raw"), None, None, CFG, self.db,
                       rewards=rewards, tracked=TRACKED)
        up = self.row(doc)["upgrades"]
        self.assertEqual([(u["name"], u["kind"], u["where"]) for u in up], [("Mail Legs", "reward", "Quest: Test Legs")])

    def test_ah_candidate_ids_window_and_weapons(self):
        items = copy.deepcopy(ITEMS)
        items[901] = item(901, "Sword", 13, [[45, 50]], req=45, cls=2, sub=7)          # shaman: no swords
        items[902] = item(902, "Mace", 13, [[45, 50]], req=45, cls=2, sub=4)
        db = itemdb.ItemDB(items, {}, "test")
        w = {"45": 1.0}
        ids = gu.ah_candidate_ids(db, "Shaman", 49, CFG, w)
        self.assertIn(902, ids)
        self.assertNotIn(901, ids)
        self.assertNotIn(275010, ids)                                                    # BoP
        self.assertNotIn(14774, ids)                                                     # req 40 < 41
        self.assertNotIn(902, gu.ah_candidate_ids(db, "Shaman", 49, CFG, w, score_weapons=False))

    def test_fetch_ah_writes_its_own_cache(self):
        from unittest import mock
        from waypoint import ah_prices
        items = copy.deepcopy(ITEMS)
        items[902] = item(902, "Mace", 13, [[45, 50]], req=45, cls=2, sub=4)
        cfg = copy.deepcopy(CFG)
        path = os.path.join(self.tmp, "gear-cache.json")
        with mock.patch.object(ah_prices, "fetch", return_value=prices_doc({"902": {"min_unit": 5}})) as f:
            n = gu.fetch_ah("2026-11-25", self.db_path, cfg, itemdb.ItemDB(items, {}, "test"), path)
        self.assertGreaterEqual(n, 1)
        self.assertIn(902, f.call_args[0][0])
        self.assertEqual(gu.load_ah(path)[0][902]["min_unit"], 5)

    def dual_cfg(self, weights):
        cfg = copy.deepcopy(CFG)
        cfg["characters"]["testa-shaman"]["dual_spec"] = {"spec": "test tank", "label": "Slot 2 Tank", "weights": weights}
        return cfg

    def test_dual_spec_scored_with_its_own_weights(self):
        items = copy.deepcopy(ITEMS)
        items[700] = item(700, "Tank Neck", 2, [[7, 30]], req=45, sub=0)              # Stamina only
        db = itemdb.ItemDB(items, {}, "test")
        ah_path = self.write_ah({"500": {"min_unit": 50000}, "700": {"min_unit": 40000}}, "ah-dual.json")
        doc = self.build(db=db, cfg=self.dual_cfg({"7": 1.0}), ah_path=ah_path)
        row = self.row(doc)
        # the main spec's list is exactly what it was without dual_spec
        plain = self.row(self.build(db=db, ah_path=ah_path))
        self.assertEqual(row["upgrades"], plain["upgrades"])
        self.assertNotIn("Tank Neck", [u["name"] for u in row["upgrades"]])
        dual = row["dual_spec"]
        self.assertEqual((dual["spec"], dual["label"]), ("test tank", "Slot 2 Tank"))
        self.assertEqual([(u["slot"], u["name"], u["gain"], u["replaces"]) for u in dual["upgrades"]],
                         [("Neck", "Tank Neck", 30.0, "Glowing Eye of Mordresh")])        # SP items score 0 here
        line = gu.lines({"characters": [row]})[0]
        self.assertIn("in your bags) · Slot 2 Tank: Neck: Tank Neck (+30 est., AH 4g) · Rugged", line)
        self.assertLess(line.index("Slot 2 Tank"), line.index("Rugged Leather banked"))  # goals stay last

    def test_dual_spec_with_nothing_better_says_so(self):
        row = self.row(self.build(cfg=self.dual_cfg({"7": 1.0})))
        self.assertEqual(row["dual_spec"]["upgrades"], [])
        self.assertIn(" · Slot 2 Tank: no upgrades found · ", gu.lines({"characters": [row]})[0])

    def test_no_dual_spec_means_no_second_list(self):
        doc = self.build()
        for r in doc["characters"]:
            self.assertNotIn("dual_spec", r)
        self.assertFalse(any("Slot 2" in ln or "2nd spec" in ln for ln in gu.lines(doc)))
        # an empty weights block is the same as none
        row = self.row(self.build(cfg=self.dual_cfg({})))
        self.assertNotIn("dual_spec", row)

    def test_fetch_ah_prices_the_dual_spec_candidates_too(self):
        from unittest import mock
        from waypoint import ah_prices
        items = copy.deepcopy(ITEMS)
        items[700] = item(700, "Tank Neck", 2, [[7, 30]], req=45, sub=0)
        db = itemdb.ItemDB(items, {}, "test")
        path = os.path.join(self.tmp, "gear-cache-dual.json")
        for cfg, priced in ((CFG, False), (self.dual_cfg({"7": 1.0}), True)):
            with mock.patch.object(ah_prices, "fetch", return_value=prices_doc({"700": {"min_unit": 5}})) as f:
                gu.fetch_ah("2026-11-25", self.db_path, cfg, db, path)
            self.assertEqual(700 in f.call_args[0][0], priced)

    def test_observed_api_stats_keep_each_ring(self):
        raw = os.path.join(self.tmp, "raw2")
        d = os.path.join(raw, "2026-11-25", "testa-shaman")
        os.makedirs(d)
        with open(os.path.join(d, "equipment.json"), "w", encoding="utf-8") as fh:
            json.dump({"equipped_items": [
                {"slot": {"type": "FINGER_1", "name": "Ring 1"}, "item": {"id": 77},
                 "stats": [{"type": {"type": "INTELLECT"}, "value": 5}]},
                {"slot": {"type": "FINGER_2", "name": "Ring 2"}, "item": {"id": 77},
                 "stats": [{"type": {"type": "SPIRIT"}, "value": 7}, {"type": {"type": "NEW_STAT"}, "value": 1}]}]}, fh)
        notes = []
        got = gu.api_observed(raw, "testa-shaman", "2026-11-25 09:46:17", notes)
        self.assertEqual(got, {11: (77, [[5, 5]]), 12: (77, [[6, 7]])})
        self.assertIn("NEW_STAT", notes[0])

    def test_not_checked_is_not_no_upgrades(self):
        row = self.row(self.build(inventory=False, ah=False))
        self.assertIn("upgrades not checked", gu.lines({"characters": [row]})[0])

    def test_guildmates_never_read(self):
        chars = gu.db_characters(self.db_path)
        self.assertEqual(sorted(chars), ["testa-shaman", "testo-druid"])

    def test_no_item_data_still_reports_goals(self):
        doc = self.build(db=itemdb.ItemDB({}, {}, "test"))
        line = gu.lines(doc)[0]
        self.assertIn("upgrades not checked (no Forever item data)", line)
        self.assertIn("Rugged Leather banked:", line)

    def test_unusable_or_future_ah_cache_is_a_note(self):
        bad = os.path.join(self.tmp, "corrupt.json")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        doc = self.build(ah_path=bad)
        self.assertIsNone(doc["ah_as_of"])
        self.assertTrue(any(n.startswith("AH not checked") for n in doc["notes"]))
        self.assertTrue(gu.lines(doc)[-1].startswith("Gear notes: AH not checked"))
        future = self.write_ah({"500": {"min_unit": 50000}}, "future.json", as_of="2026-12-10T00:00:00Z")
        doc = self.build(ah_path=future)
        self.assertNotIn("us-111 AH", self.row(doc)["checked"])
        self.assertTrue(any("after --date" in n for n in doc["notes"]))

    def test_evening_ah_prices_are_the_same_ct_day(self):
        evening = self.write_ah({"500": {"min_unit": 50000}}, "evening.json", as_of="2026-11-26T02:00:00Z")  # 8 PM CT
        doc = self.build(ah_path=evening)
        self.assertIn("us-111 AH", self.row(doc)["checked"])
        future = self.write_ah({"500": {"min_unit": 50000}}, "future2.json", as_of="2026-11-26T07:00:00Z")  # 1 AM CT
        doc = self.build(ah_path=future)
        self.assertNotIn("us-111 AH", self.row(doc)["checked"])
        self.assertIn("after --date 2026-11-25", gu.lines(doc)[-1])
        stale = self.write_ah({"500": {"min_unit": 50000}}, "stale2.json", as_of="2026-11-20T15:00:00Z")
        self.assertIn("AH prices stale (from 2026-11-20 CT)", gu.lines(self.build(ah_path=stale))[-1])

    def test_corrupt_item_index_is_a_note_and_the_connector_still_used(self):
        tmp = tempfile.mkdtemp()
        try:
            cfg = os.path.join(tmp, "gear.json")
            with open(cfg, "w", encoding="utf-8") as fh:
                json.dump({"client_build": "b2"}, fh)
            with open(os.path.join(tmp, "itemdb-b2.json"), "w", encoding="utf-8") as fh:
                fh.write("[1, 2")
            conn = os.path.join(tmp, "items.json")
            with open(conn, "w", encoding="utf-8") as fh:
                json.dump({"build": "b2", "items": {"1": {"id": 1, "stats": [[5, 1]]}}}, fh)
            db = itemdb.ItemDB.load(cfg, conn, tmp)
            self.assertEqual((len(db.connector), db.computed), (1, {}))
            self.assertTrue(any("unreadable" in n for n in db.notes))
            with open(conn, "w", encoding="utf-8") as fh:
                fh.write("[]")                                      # not even a dict
            self.assertEqual(itemdb.ItemDB.load(cfg, conn, tmp).connector, {})
        finally:
            shutil.rmtree(tmp)

    def test_unmapped_api_slot_falls_back_to_the_addon_gear_scan(self):
        info = dict(gu.db_characters(self.db_path)["testa-shaman"])
        info["api_gear"] = info["api_gear"] + [{"slot": "Mystery Slot", "id": 1}]
        row = gu.suggest("testa-shaman", info, {r["slug"]: r for r in self.inv_doc["characters"]}["testa-shaman"],
                         self.db, CFG, None, [], os.path.join(self.tmp, "raw"), "2026-11-25")
        self.assertNotEqual(row["equipped_source"], "blizzard-api")
        self.assertIsNotNone(row["equipped_source"])

    def test_checked_names_only_scanned_places(self):
        inv_doc = copy.deepcopy(self.inv_doc)
        for r in inv_doc["characters"]:
            for p in ("bags", "bank", "mail"):
                r["places"][p] = {"status": "unscanned", "source": None, "scanned_ct": None, "items": None}
        row = gu.suggest("testa-shaman", gu.db_characters(self.db_path)["testa-shaman"],
                         {r["slug"]: r for r in inv_doc["characters"]}["testa-shaman"], self.db, CFG, None, [],
                         os.path.join(self.tmp, "raw"), "2026-11-25")
        self.assertEqual(row["checked"], [])

    def test_wrong_house_refused(self):
        bad = os.path.join(self.tmp, "bad.json")
        with open(bad, "w", encoding="utf-8") as fh:
            json.dump(dict(prices_doc({}), house="us-110", house_id=110), fh)
        with self.assertRaises(gu.GearError):
            gu.load_ah(bad)
        with open(bad, "w", encoding="utf-8") as fh:
            json.dump(dict(prices_doc({}), house_key=2), fh)          # right name, wrong key: refused too
        with self.assertRaises(gu.GearError):
            gu.load_ah(bad)


class Direct(unittest.TestCase):
    """suggest() on hand-made gear (no DB)."""
    W = {"45": 1.0}

    def cfg(self):
        cfg = copy.deepcopy(CFG)
        cfg["characters"]["testa-shaman"]["weights"] = dict(self.W)
        cfg["characters"]["testa-shaman"]["score_weapons"] = True
        return cfg

    def run_suggest(self, gear, items, prices, sets=None, taken="2026-11-25 09:00:00", date="2026-11-25"):
        info = {"name": "Testa", "surname": "Shaman", "class": "Shaman", "level": 49, "api_gear": gear,
                "api_taken_at": taken}
        db = itemdb.ItemDB(items, {}, "test", sets or {})
        return gu.suggest("testa-shaman", info, None, db, self.cfg(), prices, [], "/nonexistent", date)

    def test_ring_goes_where_it_keeps_the_set_bonus(self):
        items = {1: item(1, "Set Hood", 1, [[45, 10]], req=40, sub=1), 2: item(2, "Set Ring", 11, [[45, 1]], sub=0),
                 3: item(3, "Plain Ring", 11, [[45, 4]], sub=0), 4: item(4, "New Ring", 11, [[45, 10]], req=45, sub=0)}
        items[1]["set"] = items[2]["set"] = 9
        gear = [{"slot": "Head", "id": 1}, {"slot": "Finger 1", "id": 2}, {"slot": "Finger 2", "id": 3}]
        sets = {9: {"name": "Pair", "items": [1, 2], "thresholds": [2]}}
        row = self.run_suggest(gear, items, {4: {"min_unit": 100}}, sets)
        # +9 over the set ring would break the pair: +6 over the plain ring keeps it
        self.assertEqual([(u["replaces"], u["gain"], "breaks_set" in u) for u in row["upgrades"]],
                         [("Plain Ring", 6.0, False)])

    def test_two_hander_taking_off_two_pieces_of_one_set(self):
        items = {1: item(1, "Set Hood", 1, [[45, 1]], sub=1), 2: item(2, "Set Mace", 13, [[45, 1]], cls=2, sub=4),
                 3: item(3, "Set Shield", 14, [[45, 1]], sub=6), 4: item(4, "Big Staff", 17, [[45, 30]], req=45, cls=2, sub=10)}
        for i in (1, 2, 3):
            items[i]["set"] = 9
        gear = [{"slot": "Head", "id": 1}, {"slot": "Main Hand", "id": 2}, {"slot": "Off Hand", "id": 3}]
        sets = {9: {"name": "Trio", "items": [1, 2, 3], "thresholds": [2]}}
        row = self.run_suggest(gear, items, {4: {"min_unit": 100}}, sets)
        self.assertEqual(row["upgrades"][0]["breaks_set"], {"name": "Trio", "worn": 3, "lost_bonus_at": 2})

    def test_same_set_two_hander_replacing_two_set_pieces_breaks_the_bonus(self):
        items = {1: item(1, "Set Hood", 1, [[45, 1]], sub=1), 2: item(2, "Set Mace", 13, [[45, 1]], cls=2, sub=4),
                 3: item(3, "Set Shield", 14, [[45, 1]], sub=6), 4: item(4, "Set Staff", 17, [[45, 30]], req=45, cls=2, sub=10)}
        for i in (1, 2, 3, 4):
            items[i]["set"] = 9
        gear = [{"slot": "Head", "id": 1}, {"slot": "Main Hand", "id": 2}, {"slot": "Off Hand", "id": 3}]
        sets = {9: {"name": "Trio", "items": [1, 2, 3, 4], "thresholds": [3]}}    # 3 worn -> 2 after the swap
        row = self.run_suggest(gear, items, {4: {"min_unit": 100}}, sets)
        self.assertEqual(row["upgrades"][0]["breaks_set"], {"name": "Trio", "worn": 3, "lost_bonus_at": 3})

    def test_no_off_hand_or_one_hander_beside_a_main_hand_record_without_a_slot(self):
        conn = {77: {"id": 77, "name": "Partial Mace", "quality": 2, "class": 2, "subclass": 4,
                     "reqLevel": 40, "stats": [[45, 5]]}}       # no "slot": inv 0
        items = {3: item(3, "Shield", 14, [[45, 10]], req=45, sub=6),
                 5: item(5, "Dagger", 13, [[45, 10]], req=45, cls=2, sub=15)}
        info = {"name": "Testa", "surname": "Shaman", "class": "Shaman", "level": 49,
                "api_gear": [{"slot": "Main Hand", "id": 77}], "api_taken_at": "2026-11-25 09:00:00"}
        db = itemdb.ItemDB(items, conn, "test")
        row = gu.suggest("testa-shaman", info, None, db, self.cfg(), {3: {"min_unit": 100}, 5: {"min_unit": 100}},
                         [], "/nonexistent", "2026-11-25")
        self.assertEqual(row["upgrades"], [])

    def test_api_gear_age_boundary(self):
        items = {1: item(1, "Hood", 1, [[45, 1]], sub=1)}
        self.assertEqual(self.run_suggest([{"slot": "Head", "id": 1}], items, None,
                                          taken="2026-11-18 09:00:00")["equipped_source"], "blizzard-api")   # 7 days
        self.assertIsNone(self.run_suggest([{"slot": "Head", "id": 1}], items, None,
                                           taken="2026-11-17 09:00:00")["equipped_source"])                # 8 days

    def test_no_off_hand_beside_a_main_hand_of_unknown_type(self):
        items = {3: item(3, "Shield", 14, [[45, 10]], req=45, sub=6)}
        gear = [{"slot": "Main Hand", "id": 77, "name": "Mystery"}]      # not in the item data
        row = self.run_suggest(gear, items, {3: {"min_unit": 100}})
        self.assertEqual(row["upgrades"], [])

    def test_unmapped_slot_name_means_gear_unknown(self):
        items = {1: item(1, "Hood", 1, [[45, 1]], sub=1), 4: item(4, "Belt", 6, [[45, 10]], req=45, sub=1)}
        row = self.run_suggest([{"slot": "Head", "id": 1}, {"slot": "Waist Thing", "id": 5}], items,
                               {4: {"min_unit": 100}})
        self.assertIsNone(row["equipped_source"])
        self.assertEqual(row["upgrades"], [])

    def test_api_gear_older_than_7_days_is_not_used(self):
        items = {1: item(1, "Hood", 1, [[45, 1]], sub=1)}
        row = self.run_suggest([{"slot": "Head", "id": 1}], items, None, taken="2026-11-10 09:00:00")
        self.assertIsNone(row["equipped_source"])
        self.assertTrue(any("over 7 days old" in n for n in row["notes"]))


class Hands(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Suggest.setUpClass()

    @classmethod
    def tearDownClass(cls):
        Suggest.tearDownClass()

    W = {"45": 1.0, "3": 1.0}

    def slots(self, main_inv):
        return {16: {"item_id": 1, "name": "Staff", "stats": [[45, 20]], "inv": main_inv, "known": True}}

    def test_no_off_hand_beside_a_two_hander(self):
        shield = item(2, "Shield", 14, [[45, 5]], cls=4, sub=6)
        s = self.slots(17)
        self.assertEqual(gu.gain_for(shield, gu.slot_baseline(s, self.W), self.W, s), (None, None, ()))
        s = self.slots(13)                                        # one-hander: the shield fits
        self.assertEqual(gu.gain_for(shield, gu.slot_baseline(s, self.W), self.W, s)[:2], (5.0, 17))

    def test_one_hander_replacing_a_two_hander_and_dual_wield(self):
        sword = item(3, "Sword", 13, [[3, 30]], req=20, cls=2, sub=7)
        s = self.slots(17)
        self.assertEqual(gu.gain_for(sword, gu.slot_baseline(s, self.W), self.W, s)[:3], (10.0, 16, (16, 17)))
        s = self.slots(13)
        s[17] = {"item_id": 9, "name": "Dagger", "stats": [[3, 5]], "inv": 13, "known": True}
        g = gu.gain_for(sword, gu.slot_baseline(s, self.W), self.W, s, "Hunter", 25, CFG)
        self.assertEqual(g[:2], (25.0, 17))                       # off hand, with dual wield at 20+
        g = gu.gain_for(sword, gu.slot_baseline(s, self.W), self.W, s, "Shaman", 49, CFG)
        self.assertEqual(g[:2], (10.0, 16))                       # no dual wield: main hand only

    def test_weapons_skipped_for_physical_specs_and_labeled_for_casters(self):
        cfg = copy.deepcopy(CFG)
        cfg["characters"]["testa-shaman"]["score_weapons"] = False
        items = copy.deepcopy(ITEMS)
        items[900] = item(900, "Big Mace", 13, [[45, 90]], req=45, cls=2, sub=4)
        db = itemdb.ItemDB(items, {}, "test")
        t = Suggest
        ah_path = t.write_ah({"900": {"min_unit": 100}}, "ah7.json")
        rows = lambda c: {r["slug"]: r for r in gu.build("2026-11-25", t.db_path, os.path.join(t.tmp, "raw"), None,
                                                         ah_path, c, db, rewards=[], tracked=TRACKED)["characters"]}
        self.assertEqual(rows(cfg)["testa-shaman"]["upgrades"], [])
        up = rows(CFG)["testa-shaman"]["upgrades"]
        self.assertTrue(up[0]["stats_only"])
        self.assertIn("stats only (DPS not scored)", gu.lines({"characters": [rows(CFG)["testa-shaman"]]})[0])


class Goals(unittest.TestCase):
    def rows(self):
        doc = inv.build("2026-11-25", INV_FIX, os.path.join(INV_FIX, "tracked_characters.json"))
        return {r["slug"]: r for r in doc["characters"]}

    def test_counts_scan_date_stale_and_disagreement(self):
        r = gu.goal_line(self.rows()["testa-shaman"], "2026-11-25", 8170, "Rugged Leather", 600, "2026-11-25")
        self.assertEqual(r["total"], 560)
        self.assertTrue(r["text"].startswith("Rugged Leather banked: 560 / 600 (bags 40, bank 500, mail 20; "
                                             "bank scan 2026-11-21;"))
        self.assertIn("bank Mastercraft 500 vs EllesmereUI 20 (newer: EllesmereUI)", r["text"])
        self.assertFalse(r["bank_stale"])
        late = gu.goal_line(self.rows()["testa-shaman"], "2026-11-25", 8170, "Rugged Leather", 600, "2026-12-05")
        self.assertIn("bank scan >7 days old", late["text"])

    def test_unknown_and_at_least(self):
        rows = self.rows()
        self.assertIn("unknown / 600 (bank never scanned)",
                      gu.goal_line(rows["testo-druid"], "2026-11-25", 8170, "Rugged Leather", 600, "2026-11-25")["text"])
        self.assertIn("unknown / 600 (no inventory scan",
                      gu.goal_line(None, None, 8170, "Rugged Leather", 600, "2026-11-25")["text"])
        a = json.loads(json.dumps(rows["testa-shaman"]))
        a["places"]["mail"] = {"status": "unscanned", "source": None, "scanned_ct": None, "items": None}
        t = gu.goal_line(a, "2026-11-25", 8170, "Rugged Leather", 600, "2026-11-25")["text"]
        self.assertIn("banked: at least 540 / 600", t)
        self.assertIn("mail never scanned", t)

    def test_goal_from_tracked_items_config(self):
        lines = gu.tracked_lines(self.rows()["testa-shaman"], "2026-11-25", "Testa Shaman", "2026-11-25", TRACKED)
        self.assertEqual([g["item_id"] for g in lines], [8170])
        self.assertEqual(gu.tracked_lines(None, None, "Testo Druid", "2026-11-25", TRACKED), [])

    def test_lines(self):
        doc = {"characters": [
            {"slug": "arbrook-rosandale", "equipped_source": "blizzard-api", "level": 49, "checked": ["us-111 AH"],
             "upgrades": [{"slot": "Neck", "name": "AH Neck", "gain": 14.45, "kind": "ah", "price": 50000,
                           "where": "us-111 AH"}],
             "goals": [{"text": "Rugged Leather banked: unknown / 600 (no inventory scan on the box)"}]},
            {"slug": "arbrook-selorbrook", "equipped_source": "blizzard-api", "level": 10, "checked": ["us-111 AH"],
             "upgrades": []},
            {"slug": "arbrook-garanley", "equipped_source": None, "level": None, "upgrades": []}]}
        self.assertEqual(gu.lines(doc), [
            "Rosandale: Neck: AH Neck (+14.45 est., AH 5g) · Rugged Leather banked: unknown / 600 (no inventory scan on the box)",
            "Selorbrook: no upgrades found (checked us-111 AH)",
            "Garanley: gear unknown"])
        self.assertEqual((gu.money(238), gu.money(57400), gu.money(80000)), ("2s 38c", "5g 74s", "8g"))


class Cli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Suggest.setUpClass()

    @classmethod
    def tearDownClass(cls):
        Suggest.tearDownClass()

    def test_ah_refresh_failure_does_not_block_the_report(self):
        from unittest import mock
        from waypoint import ah_prices
        t = Suggest
        out = os.path.join(t.tmp, "reports")
        with mock.patch.object(gu, "fetch_ah", side_effect=ah_prices.PricesError("down")), \
                mock.patch.object(gu, "load_config", return_value=CFG), \
                mock.patch.object(gu.ItemDB, "load", return_value=t.db):
            buf, err = io.StringIO(), io.StringIO()
            from contextlib import redirect_stderr, redirect_stdout
            with redirect_stdout(buf), redirect_stderr(err):
                code = gu.main(["--date", "2026-11-25", "--db", t.db_path, "--inventory", t.inv_path, "--ah", t.ah,
                                "--fetch-ah", "--out", out, "--lines", "--raw", os.path.join(t.tmp, "raw")])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("AH refresh failed", err.getvalue())
        self.assertTrue(buf.getvalue().startswith("Shaman: "))
        with open(os.path.join(out, "2026-11-25.json"), encoding="utf-8") as fh:
            self.assertTrue(any("AH refresh failed" in n for n in json.load(fh)["notes"]))


    def test_any_ah_refresh_error_does_not_block_the_report(self):
        import http.client
        from unittest import mock
        t = Suggest
        out = os.path.join(t.tmp, "reports2")
        with mock.patch.object(gu, "fetch_ah", side_effect=http.client.IncompleteRead(b"")), \
                mock.patch.object(gu, "load_config", return_value=CFG), \
                mock.patch.object(gu.ItemDB, "load", return_value=t.db):
            buf, err = io.StringIO(), io.StringIO()
            from contextlib import redirect_stderr, redirect_stdout
            with redirect_stdout(buf), redirect_stderr(err):
                code = gu.main(["--date", "2026-11-25", "--db", t.db_path, "--inventory", t.inv_path, "--ah", t.ah,
                                "--fetch-ah", "--out", out, "--lines", "--raw", os.path.join(t.tmp, "raw")])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("Gear notes: AH refresh failed (IncompleteRead)", buf.getvalue())


class Config(unittest.TestCase):
    def test_every_roster_character_has_weights(self):
        import test_tracked_characters_hygiene as hyg  # the real roster's names, from the fixture saves
        from waypoint.daily_snapshot import _companion
        slugs = {_companion().slug_of(n, s) for n, s in hyg.fixture_characters()}
        self.assertEqual(slugs, set(REAL_CFG["characters"]))
        self.assertIn("ESTIMATES", REAL_CFG["weights_note"])
        for c in REAL_CFG["characters"].values():
            self.assertIn(c["class"], REAL_CFG["proficiency"])
            for k in c["weights"]:
                self.assertIn(int(k), itemdb.STAT_NAMES)



class OwnerFirst(unittest.TestCase):
    def test_main_loads_the_owner_first(self):  # before argument parsing (a bad flag would exit 2), AH refresh or output
        ti = hyg.ownerless_roster(self)
        self.assertRaises(ti.TrackedConfigError, gu.main, ["--no-such-flag"])


if __name__ == "__main__":
    unittest.main()
