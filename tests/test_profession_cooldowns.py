"""KGD-profession-cooldowns: daily snapshot v5, per character `cooldowns` (profession cooldown ready-times).

Source: MastercraftDB.chars[GUID].cooldowns[spellId | "item<itemId>"] = {at, told, dur} (at = absolute epoch, 0 =
ready now) and MastercraftDB.cdKnown[key].name. ready_at / dur only as saved (never from the static table, never
compared to the current time); shared_group only from waypoint.cooldowns.SHARED_GROUPS; cdKnown.prof and told are
never output; every unknown is null with a reason, never [] and never 0; GUIDs never output.
Synthetic fixtures only (tests/fixtures/cooldowns, Player-0000-0000C00x). Stdlib only."""
import builtins, json, os, shutil, sys, tempfile, unittest, zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from waypoint import daily_snapshot as ds, schema_check, sv_characters as svc  # noqa: E402
try:
    from waypoint import cooldowns as cd  # noqa: E402
except ImportError:  # tests first: absent at the base commit
    cd = None

FIX = os.path.join(HERE, "fixtures", "cooldowns")
DATE, SV_MTIME = "2026-11-25", 1795500900
CAST = 1795500000  # the Lead oracle: Transmute: Arcanite cast at CAST, 169200 s cooldown
UPDATED = 1795500600
SLUGS = ("fixa-anvil", "fixa-shaker", "fixa-empty", "fixa-bare", "fixa-broken", "fixa-drift", "fixa-ghost")
NOT_IN_MC = "Not in Mastercraft SavedVariables (only Mastercraft saves profession cooldowns)."
NO_TABLE = ("Mastercraft saved no cooldowns table for this character (none recorded yet; the file is written "
            "on logout or /reload).")
EMPTY = ("Mastercraft tracks no profession cooldown for this character yet (a recipe with a cooldown shows up after "
         "its profession window was opened with Mastercraft on; the file is written on logout or /reload).")
NEITHER = "Character not in Mastercraft or Polestar SavedVariables."
UNREADABLE = "Mastercraft cooldowns unreadable: "
GROUP_310 = {17187, 1317279, 17559, 17560, 17561, 17562, 17563, 17564, 17565, 17566, 25146}


def row(spell=None, item=None, name="", group=None, at=0, dur=None, updated=UPDATED):
    return {"spell_id": spell, "item_id": item, "name": name, "shared_group": group, "ready_at": at,
            "ready_at_ct": svc.ct_time(at) if at else None, "dur": dur, "source": "Mastercraft",
            "scanned_at": svc.ct_time(updated) if updated else None, "time_basis": "character_updated"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.inp = os.path.join(self.tmp, "acct")
        shutil.copytree(os.path.join(FIX, "SavedVariables"), os.path.join(self.inp, "SavedVariables"))
        for f in os.listdir(os.path.join(self.inp, "SavedVariables")):
            os.utime(os.path.join(self.inp, "SavedVariables", f), (SV_MTIME, SV_MTIME))
        self.roster = os.path.join(FIX, "tracked_characters.json")
        self.hist = os.path.join(self.tmp, "hist")
        os.makedirs(self.hist)

    def build(self):
        doc = ds.build(DATE, self.inp, history_dir=self.hist, tracked_characters_path=self.roster)
        return doc, {c["slug"]: c for c in doc["characters"]}

    def mc_edit(self, old, new):
        path = os.path.join(self.inp, "SavedVariables", "Mastercraft.lua")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn(old, text)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text.replace(old, new, 1))


class Oracle(Base):
    def test_arcanite_ready_at_is_cast_plus_169200(self):  # Lead oracle
        c = self.build()[1]["fixa-anvil"]
        got = [e for e in c["cooldowns"] if e["spell_id"] == 17187]
        self.assertEqual(len(got), 1)
        e = got[0]
        self.assertEqual(e["ready_at"], CAST + 169200)
        self.assertEqual(e["dur"], 169200)
        self.assertEqual(e["shared_group"], "310")
        self.assertEqual(e["ready_at_ct"], svc.ct_time(CAST + 169200))
        self.assertEqual(e["name"], "Transmute: Arcanite")  # cdKnown[17187].name
        self.assertEqual(e, row(17187, None, "Transmute: Arcanite", "310", CAST + 169200, 169200))
        self.assertNotIn("cooldowns", c["missing"])


class ShapeAndSchema(Base):
    def test_v5_shape_and_schema(self):
        doc, by = self.build()
        self.assertEqual((doc["schema_version"], list(by)), (5, list(SLUGS)))
        schema_check.validate_or_raise(doc, "v5/daily-snapshot.schema.json")
        self.assertEqual(svc.check_missing_reasons(doc["characters"]), [])
        for c in by.values():
            self.assertIn("cooldowns", c)
            self.assertNotEqual(c["cooldowns"], [])  # never an empty list
            self.assertEqual(c["cooldowns"] is None, "cooldowns" in c["missing"], c["slug"])

    def test_schema_rejects_bad_shapes(self):
        doc = self.build()[0]
        schema = schema_check.load_schema("v5/daily-snapshot.schema.json")
        self.assertEqual(schema_check.errors_for(doc, schema), [])
        anvil = [i for i, c in enumerate(doc["characters"]) if c["slug"] == "fixa-anvil"][0]
        for mutate in (lambda e: e.__setitem__("item_id", 15846),  # both ids
                       lambda e: e.__setitem__("spell_id", None),  # neither id
                       lambda e: e.__setitem__("spell_id", 0),
                       lambda e: e.__setitem__("shared_group", "x310"),
                       lambda e: e.__setitem__("shared_group", 310),
                       lambda e: e.__setitem__("ready_at", -1),
                       lambda e: e.__setitem__("ready_at", None),
                       lambda e: e.__setitem__("ready_at_ct", None),  # ready_at > 0 needs a time
                       lambda e: e.update(ready_at=0),  # 0 = ready now: ready_at_ct must be null
                       lambda e: e.__setitem__("dur", 0),
                       lambda e: e.__setitem__("name", ""),
                       lambda e: e.__setitem__("source", "Syndicator"),
                       lambda e: e.__setitem__("time_basis", "scan"),
                       lambda e: e.__setitem__("told", False),
                       lambda e: e.__setitem__("prof", "Alchemy"),
                       lambda e: e.pop("scanned_at")):
            d = json.loads(json.dumps(doc))
            mutate(d["characters"][anvil]["cooldowns"][0])
            self.assertNotEqual(schema_check.errors_for(d, schema), [], mutate)
        d = json.loads(json.dumps(doc))
        d["characters"][anvil].pop("cooldowns")
        self.assertNotEqual(schema_check.errors_for(d, schema), [])
        for bad in (0, []):  # never empty: minItems 1, also in the stdlib validator the PC uses
            d["characters"][anvil]["cooldowns"] = bad
            self.assertNotEqual(schema_check.errors_for(d, schema), [], bad)
            schema_check._check(schema, schema, d, "$", errs := [])
            self.assertTrue(errs, bad)
        with self.assertRaisesRegex(schema_check.SchemaError, "not supported"):  # unknown keywords still refused
            schema_check._check({}, {"minItems": 1, "maxItems": 2}, [], "$", [])

    def test_ready_at_max_is_the_parser_bound(self):  # fix2: schema maximum 2**32 - 1, as in cooldowns.parse
        doc, schema = self.build()[0], schema_check.load_schema("v5/daily-snapshot.schema.json")
        anvil = [i for i, c in enumerate(doc["characters"]) if c["slug"] == "fixa-anvil"][0]
        for at, ok in ((2 ** 32 - 1, True), (2 ** 32, False)):
            d = json.loads(json.dumps(doc))
            d["characters"][anvil]["cooldowns"][0].update(ready_at=at, ready_at_ct=svc.ct_time(at))
            schema_check._check(schema, schema, d, "$", errs := [])
            self.assertEqual((schema_check.errors_for(d, schema) == [], errs == []), (ok, ok), at)


class Entries(Base):
    def test_sorted_by_ready_at_then_name_and_stale_item_skipped(self):
        c = self.build()[1]["fixa-anvil"]
        self.assertEqual(c["cooldowns"], [
            row(11479, None, "Transmute: Iron to Gold", None, CAST + 86400, 172800),
            row(17559, None, "Transmute: Air to Fire", "310", CAST + 169200, 169200),
            row(17187, None, "Transmute: Arcanite", "310", CAST + 169200, 169200)])
        self.assertNotIn(99999, [e["item_id"] for e in c["cooldowns"]])  # "item99999" is not in cdKnown

    def test_salt_shaker_ready_now_and_past(self):
        c = self.build()[1]["fixa-shaker"]  # no `updated`: scanned_at null
        self.assertEqual(c["cooldowns"], [
            row(18560, None, "Mooncloth", None, 0, None, None),  # ready now: 0, never unknown
            row(17560, None, "spell 17560", "310", 1795400000, 169200, None),  # past `at` kept as saved
            row(None, 15846, "Salt Shaker", None, 1795755600, 255600, None)])
        self.assertEqual(c["professions"], None)  # cdKnown.prof (Engineering) is never the character's
        self.assertNotIn("Engineering", json.dumps(c))

    def test_each_null_reason_is_distinct(self):
        by = self.build()[1]
        reasons = {s: (by[s]["cooldowns"], by[s]["missing"].get("cooldowns")) for s in SLUGS[2:]}
        self.assertEqual(reasons["fixa-empty"], (None, EMPTY))
        self.assertEqual(reasons["fixa-bare"], (None, NO_TABLE))
        self.assertEqual(reasons["fixa-drift"], (None, NOT_IN_MC))
        self.assertEqual(reasons["fixa-ghost"], (None, NEITHER))
        self.assertIsNone(reasons["fixa-broken"][0])
        self.assertTrue(reasons["fixa-broken"][1].startswith(UNREADABLE), reasons["fixa-broken"])
        self.assertEqual(len({r for _, r in reasons.values()}), 5)

    def test_bad_entry_costs_this_field_only(self):
        c = self.build()[1]["fixa-broken"]
        self.assertEqual((c["level"], c["class"]), (40, "Mage"))
        self.assertNotIn("17187", c["missing"]["cooldowns"])


class Parse(unittest.TestCase):
    def parse(self, cooldowns, known=None, updated=UPDATED):
        return cd.parse(cooldowns, {} if known is None else known, updated, "MastercraftDB.chars[Fixa Anvil].cooldowns")

    def test_table_is_category_only_int_to_digits(self):
        self.assertIsInstance(cd.SHARED_GROUPS, dict)
        self.assertEqual(set(cd.SHARED_GROUPS), GROUP_310)
        for k, v in cd.SHARED_GROUPS.items():
            self.assertIs(type(k), int)
            self.assertTrue(isinstance(v, str) and v.isdigit(), (k, v))
        for own_timer in (11479, 11480, 18560, 15846, 19566, 19567):
            self.assertNotIn(own_timer, cd.SHARED_GROUPS)
        self.assertIn("1.60.1.71309", cd.__doc__)
        self.assertIn("cooldown.category", cd.__doc__)

    def test_duration_never_from_the_table_or_cdknown(self):
        known = {17187: {"prof": "Alchemy", "name": "Transmute: Arcanite", "dur": 169200}}
        got, why = self.parse({17187: {"at": CAST + 169200, "told": False}}, known)
        self.assertIsNone(why)
        self.assertEqual(got, [row(17187, None, "Transmute: Arcanite", "310", CAST + 169200, None)])

    def test_prof_and_told_never_used(self):
        base = {"item15846": {"at": 1795755600, "told": False, "dur": 255600}}
        outs = set()
        for prof in ("Engineering", "Leatherworking", None, 7):
            for told in (True, False):
                known = {"item15846": {"prof": prof, "name": "Salt Shaker", "item": 15846}}
                entry = {"item15846": dict(base["item15846"], told=told)}
                outs.add(json.dumps(self.parse(entry, known)))
        self.assertEqual(len(outs), 1)
        self.assertEqual(json.loads(outs.pop())[0], [row(None, 15846, "Salt Shaker", None, 1795755600, 255600)])

    def test_item_id_and_name_fallbacks(self):
        got, _ = self.parse({"item15846": {"at": 0}}, {"item15846": {"name": ""}})
        self.assertEqual((got[0]["item_id"], got[0]["name"]), (15846, "item 15846"))
        got, _ = self.parse({"item15846": {"at": 0}}, {"item15846": {"item": 15999, "name": 5}})  # key wins
        self.assertEqual((got[0]["item_id"], got[0]["spell_id"], got[0]["name"]), (15846, None, "item 15846"))
        got, _ = self.parse({17187: {"at": 0}}, None)
        self.assertEqual(got[0]["name"], "spell 17187")

    def test_empty_absent_and_only_stale(self):
        for cooldowns, want in (({}, EMPTY), ([], EMPTY), ({"item77777": {"at": 5}}, EMPTY), (None, NO_TABLE)):
            self.assertEqual(self.parse(cooldowns), (None, want), cooldowns)

    def test_malformed_nulls_the_whole_field_without_key_or_guid(self):
        good = {17187: {"at": 0}}
        for bad in ({"Player-0000-0000C001": {"at": 0}}, {"17187": {"at": 0}}, {"itemABC": {"at": 0}},
                    {0: {"at": 0}}, {-17187: {"at": 0}}, {True: {"at": 0}}, {17187.5: {"at": 0}},
                    {11479: "ready"}, {11479: {"told": True}}, {11479: {"at": -1}}, {11479: {"at": "soon"}},
                    {11479: {"at": True}}, {11479: {"at": 0, "dur": 0}}, {11479: {"at": 5, "dur": "1d"}},
                    {11479: {"at": 2 ** 40}}, {"item0": {"at": 0}}, {"item" + "9" * 5000: {"at": 0}},
                    {11479: {"at": 5.0}}, {11479: {"at": float(CAST)}}, {11479: {"at": "5"}},  # strict ints only
                    {11479: {"at": 5, "dur": 255600.0}}, {11479: {"at": 5, "dur": True}}):
            known = {k: {"name": "x"} for k in bad if isinstance(k, str)}
            got, why = self.parse({**good, **bad}, known)
            self.assertIsNone(got, bad)
            self.assertTrue(why.startswith(UNREADABLE), (bad, why))
            self.assertLessEqual(len(why), 300)
            for leak in ("Player-", "11479", "17187", "ABC", "item0"):
                self.assertNotIn(leak, why, (bad, why))
        for bad in ("x", 5, True):
            got, why = self.parse(bad)
            self.assertIsNone(got)
            self.assertTrue(why.startswith(UNREADABLE), why)

    def test_at_bound_is_unsigned_32_bit(self):  # fix2: the last accepted epoch, then the whole field null
        got, why = self.parse({11479: {"at": 2 ** 32 - 1}})
        self.assertEqual((got[0]["ready_at"], got[0]["ready_at_ct"], why), (2 ** 32 - 1, "2106-02-07 00:28 CT", None))
        got, why = self.parse({11479: {"at": 2 ** 32}})
        self.assertTrue(got is None and why.startswith(UNREADABLE), why)

    def test_scanned_at_from_updated(self):
        for updated, want in ((UPDATED, svc.ct_time(UPDATED)), (None, None), ("x", None), (0, None), (2 ** 40, None)):
            got, _ = self.parse({17187: {"at": 0}}, updated=updated)
            self.assertEqual((got[0]["scanned_at"], got[0]["time_basis"]), (want, "character_updated"), updated)


class Privacy(Base):
    def test_guid_never_in_output(self):
        self.mc_edit('["at"] = "soon",', '["at"] = "Player-0000-0000C005",')
        text = ds.dumps(self.build()[0])
        self.assertNotIn("Player-", text)
        self.assertNotIn("told", text)

    def test_syndicator_is_never_opened(self):
        seen = []
        real = {n: getattr(o, n) for o, n in ((builtins, "open"), (os, "stat"), (os, "lstat"))}

        def spy(name):
            def call(path, *a, **k):
                if isinstance(path, (str, bytes, os.PathLike)):
                    seen.append(os.fsdecode(os.fspath(path)))
                return real[name](path, *a, **k)
            return call
        with mock.patch.object(builtins, "open", spy("open")), mock.patch.object(os, "stat", spy("stat")), \
                mock.patch.object(os, "lstat", spy("lstat")):
            by = self.build()[1]
        self.assertTrue(any(p.endswith("Mastercraft.lua") for p in seen))
        self.assertFalse([p for p in seen if "Syndicator" in p])
        self.assertNotIn(1700000000, [e["ready_at"] for c in by.values() for e in c["cooldowns"] or ()])


class Bundle(unittest.TestCase):
    def test_bundle_ships_cooldowns(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("bpb_cd", os.path.join(ROOT, "scripts", "build_pc_bundle.py"))
        bpb = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bpb)
        self.assertIn(("waypoint/cooldowns.py", "waypoint/cooldowns.py"), bpb.FILES)
        with zipfile.ZipFile(os.path.join(ROOT, "dist-pc", "waypoint-pc.zip")) as zf:
            self.assertIn("waypoint/cooldowns.py", zf.namelist())


if __name__ == "__main__":
    unittest.main()
