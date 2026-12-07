"""KGD-bundle-char-fields-v1: daily snapshot v6 (contract/v6/): Mastercraft durability_min and bags, per-character
Polestar attune_guide_steps_raw (raw, unverified) and instance_runs, the retired 600 target, the rebuilt PC bundle and
the lua_sv [true] key that never folds onto [1] (Lead 1:36 PM CT; skills_exchange regression in test_skills_exchange).
Synthetic fixtures only (tests/fixtures/char_fields, fake names and GUIDs); temp dirs."""
import contextlib, hashlib, io, json, os, shutil, sys, tempfile, unittest, zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, ROOT]

from waypoint import daily_compat, daily_snapshot as ds, day_diff, lua_sv, raid_readiness, schema_check, tracked_items  # noqa: E402
from waypoint.sv_characters import build_character, ct_time  # noqa: E402
from _symlinks import require_symlinks  # noqa: E402
from test_pc_readers_b import NAME, spied  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "char_fields")
CHARS, DATE, MTIME = (("Testa", "Shaman"), ("Testo", "Druid")), "2026-11-23", 1795424940
MC, PS = ("SavedVariables", "Mastercraft.lua"), ("91", "Testa-Shaman", "SavedVariables", "Polestar.lua")
NEW = ("durability_min", "bags", "attune_guide_steps_raw", "instance_runs")
FROZEN = {"contract/v5/daily-snapshot.schema.json": "72fb157f755e36d96df0af9963a0f257222ac5105479b7db15d077bccdcbab3a",
          "contract/v5/README.md": "ce58fbf0f44ed5c5da656484b838a9a911fa3c86511f092deb3e3f678c8196ea",
          "tests/raw_fs_baseline.txt": "cc5aca9e2dc6d112314c840bdf7f07c5581ae6cb70531afa46fabbe1978157e7"}
DESCRIPTION = "Polestar's saved to-do list from its last guide build, not progress."


def parse(text):
    return lua_sv.parse_text(f"X = {text}")["X"]


def keys_of(value):
    if isinstance(value, dict):
        return list(value) + [k for v in value.values() for k in keys_of(v)]
    return [k for v in value for k in keys_of(v)] if isinstance(value, list) else []


class Snapshot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.inp, self.skipped = os.path.join(self.tmp, "acct"), []
        shutil.copytree(FIX, self.inp)

    def path(self, parts):
        return os.path.join(self.inp, *parts)

    def edit(self, parts, old, new):
        with open(self.path(parts), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn(old, text)
        with open(self.path(parts), "w", encoding="utf-8") as fh:
            fh.write(text.replace(old, new))

    def build(self, chars=CHARS):
        for top, _, files in os.walk(self.inp):
            for f in files:
                os.utime(os.path.join(top, f), (MTIME, MTIME))
        return ds.build(DATE, self.inp, characters=chars, skipped=self.skipped)

    def rows(self, chars=CHARS):
        return [(r, r["missing"]) for r in self.build(chars)["characters"]]


class CharFields(Snapshot):
    def test_version_plumbing(self):
        self.assertEqual((schema_check.DAILY_VERSION, schema_check.DAILY_SCHEMA), (6, "v6/daily-snapshot.schema.json"))
        self.assertEqual(schema_check.load_schema("v6/daily-snapshot.schema.json")["properties"]["schema_version"]["const"], 6)
        self.assertEqual(sorted(daily_compat.READ_SCHEMAS.items()), [(3, "v3/daily-snapshot.schema.json"), (
            4, "v4/daily-snapshot.schema.json"), (5, "v5/daily-snapshot.schema.json"), (6, "v6/daily-snapshot.schema.json")])
        self.assertEqual(raid_readiness.HISTORY_VERSIONS, (3, 4, 5, 6))

    def test_fixture_fields_and_existing_fields(self):
        doc = self.build()
        (testa, _), (testo, why) = [(r, r["missing"]) for r in doc["characters"]]
        mc = {"source": "Mastercraft", "scanned_at": ct_time(1795424000), "time_basis": "character_updated"}
        self.assertEqual(testa["durability_min"], {"fraction": 0.83, **mc})
        self.assertEqual(testa["bags"], {"free": 29, "total": 68, **mc})
        ps = {"source": "Polestar", "scanned_at": ct_time(MTIME), "time_basis": "file_mtime"}
        self.assertEqual(testa["attune_guide_steps_raw"], {"status": "unverified", **ps, "entries": [
            {"attunement": "blackrock-spire:seal-a", "stops": ["q4903", "i12344", "q4903"]},
            {"attunement": "molten-core:core-a", "stops": []},
            {"attunement": "onyxias-lair:drakefire-a", "stops": ["q6402", "q6403", "q6501", "q6502"]}]})
        run = {"name": "Blackrock Spire", "entered": 1795390000, "entered_ct": ct_time(1795390000), "left": 1795395400,
               "left_ct": ct_time(1795395400), "level": 57, "xp": 48210}
        self.assertEqual(testa["instance_runs"], {**ps, "runs": [run, {
            "name": "Blackrock Depths", "entered": 1795410000, "entered_ct": ct_time(1795410000), "left": None,
            "left_ct": None, "level": 58, "xp": 0}]})
        self.assertFalse(set(NEW) & set(testa["missing"]))
        self.assertEqual([testo[k] for k in NEW], [None] * 4)
        self.assertEqual(len({why[k] for k in NEW}), 4)
        # v5's fields, from the same saved values, are unchanged and not duplicated
        self.assertEqual((testa["rested_xp"], testa["zone"], testa["last_seen_ct"]), (1200, "Burning Steppes", ct_time(1795424000)))
        props = schema_check.load_schema(schema_check.DAILY_SCHEMA)["$defs"]["character"]["properties"]
        self.assertFalse({"rested", "updated", "durability", "recipes", "dungeon_attune"} & set(props))
        self.assertTrue(set(NEW) <= set(props))
        text = json.dumps(doc)
        self.assertNotIn("Player-0000", text)
        self.assertNotIn(self.tmp, text)
        for name in (n for n in os.listdir(os.path.join(ROOT, "waypoint")) if n.endswith(".py")):
            with open(os.path.join(ROOT, "waypoint", name), encoding="utf-8") as fh:
                self.assertNotRegex(fh.read(), r"""["']recipes["']""", name)  # MastercraftDB.recipes is never read

    def reasons(self, field, line, values, chars=CHARS):
        out = set()
        for value in values:
            self.setUp()
            if value is not None:
                self.edit(MC, line, line.split("=")[0] + "= " + value + ",")
            else:
                self.edit(MC, "\t\t\t" + line + "\n", "")
            row, why = self.rows(chars)[0]
            self.assertIsNone(row[field], value)
            out.add(why[field])
        return out

    def test_durability_min_null_reasons(self):
        bad = self.reasons("durability_min", '["durability"] = 0.83,', ("true", '"0.5"', "-0.1", "1.01", "1e999", "{}"))
        absent = self.reasons("durability_min", '["durability"] = 0.83,', (None,))
        gone = self.rows((("Testu", "Ghost"),))[0][1]  # in no addon; then Polestar only: each field its own reason
        ps = build_character("Pola", "Only", None, {"name": "Pola Only", "seen": 1}, lambda *n: "x")["missing"]
        self.assertEqual(len(bad | absent | {gone["durability_min"], gone["bags"], ps["durability_min"], ps["bags"]}), 6)
        for value, want in (("0", 0), ("1", 1)):
            self.setUp()
            self.edit(MC, '= 0.83,', f"= {value},")
            self.assertEqual(self.rows()[0][0]["durability_min"]["fraction"], want)

    def test_bags_null_reasons(self):
        free = '["bagsFree"] = 29,'
        bad = self.reasons("bags", free, ("29.0", "true", "-1", "69", '"29"'))
        bad |= self.reasons("bags", '["bagsTotal"] = 68,', ("0", "68.0"))
        absent = self.reasons("bags", free, (None,)) | self.reasons("bags", '["bagsTotal"] = 68,', (None,))
        self.assertEqual((len(bad), len(absent), bad & absent), (1, 1, set()))
        self.setUp()
        self.edit(MC, free, '["bagsFree"] = 68,')
        self.assertEqual(self.rows()[0][0]["bags"]["free"], 68)

    def test_polestar_fields_null_reasons(self):
        attune, runs = set(), set()
        cases = {"attune": [("q6402", "q 6402"), ("q6402", "q" * 41), ('"q6402"', "6402"), ('"q6402"', "true"),
                            ('["onyxias-lair:drakefire-a"]', '["bad key"]'), ('"q6402"', '{"q1"}'),
                            ('"q6402", -- [1]', ",".join(['"q1"'] * 65) + ","),
                            ('["molten-core:core-a"] = {', "".join(f'["k{i}"] = {{}}, ' for i in range(30)) + '["x"] = {')],
                 "runs": [('"Blackrock Spire"', '""'), ('"Blackrock Spire"', '"a\\1b"'), ('"Blackrock Spire"', '"' + "n" * 81 + '"'),
                          ("1795390000,", '"1795390000",'), ("1795390000,", "4294967296,"), ("1795390000,", "0,"),
                          ("1795395400,", "1795395400.5,"), ("= 57,", "= 0,"), ("= 57,", "= 256,"), ("= 48210,", "= -1,"),
                          ("= 48210,", "= true,"), ("}, -- [2]", "}, [4] = {},"), ('"Blackrock Spire"', '"a\\133b"'),
                          ('"Blackrock Spire"', '"a\\127b"')]}  # C1 (NEL) and DEL are control characters too
        for kind, edits in cases.items():
            for old, new in edits:
                with self.subTest(kind=kind, new=new[:20]):
                    self.setUp()
                    self.edit(PS, old, new)
                    (row, why), (other, _) = self.rows()
                    bad, good = ("attune_guide_steps_raw", "instance_runs")[::1 if kind == "attune" else -1]
                    self.assertIsNone(row[bad])
                    self.assertIsNotNone(row[good])
                    self.assertEqual((row["durability_min"]["fraction"], row["bags"]["free"]), (0.83, 29))
                    (attune if kind == "attune" else runs).add(why[bad])
        self.assertEqual((len(attune), len(runs)), (1, 1))
        self.setUp()
        self.edit(PS, "= 48210,", f"= {2 ** 53},")  # xp is any int >= 0, as the schema says
        self.assertEqual(self.rows()[0][0]["instance_runs"]["runs"][0]["xp"], 2 ** 53)
        for old, new, field in (('["dungeonAttune"]', '["otherList"]', "attune_guide_steps_raw"),
                                ('["instanceRuns"]', '["otherRuns"]', "instance_runs")):
            self.setUp()
            self.edit(PS, old, new)
            row, why = self.rows()[0]
            self.assertIsNone(row[field])
            self.assertNotIn(why[field], attune | runs)
        schema = schema_check.load_schema(schema_check.DAILY_SCHEMA)["$defs"]
        self.assertEqual((schema["attune_guide_steps_raw"]["properties"]["status"]["const"],
                          schema["attune_guide_steps_raw"]["description"]), ("unverified", DESCRIPTION))
        for word in ("done", "remaining", "step", "percent", "progress_", "recipes"):
            self.assertNotIn(f'"{word}', json.dumps(schema["attune_guide_steps_raw"]) + json.dumps(schema["instance_run"]))

    def test_bad_polestar_file_costs_only_its_two_fields_and_exits_0(self):
        good = self.rows()
        reasons = set()
        for text in ("PolestarCharDB = {", "OtherDB = { }", "PolestarCharDB = 7", b"\xff"):
            with self.subTest(text=text):
                self.setUp()
                with open(self.path(PS), "wb") as fh:
                    fh.write(text if isinstance(text, bytes) else text.encode())
                doc = self.build()
                (row, why), other = [(r, r["missing"]) for r in doc["characters"]]
                self.assertEqual((row["attune_guide_steps_raw"], row["instance_runs"]), (None, None))
                reasons |= {why["attune_guide_steps_raw"], why["instance_runs"]}
                self.assertEqual({k: v for k, v in row.items() if k not in ("attune_guide_steps_raw", "instance_runs", "missing")},
                                 {k: v for k, v in good[0][0].items() if k not in ("attune_guide_steps_raw", "instance_runs", "missing")})
                self.assertEqual(other, good[1])
                self.assertEqual([w["code"] for w in doc["warnings"]], ["polestar_char_unreadable"])
                self.assertNotIn("Player-0000", json.dumps(doc))
        self.assertEqual(len(reasons), 4)  # parse error and no table: each field its own text
        roster = os.path.join(self.inp, "tracked_characters.json")
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            code = ds.main(["--date", DATE, "--input", self.inp, "--tracked-characters", roster, "--history", self.tmp, "--stdout"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())["schema_version"], 6)

    def test_linked_or_denied_polestar_file_is_never_opened(self):
        require_symlinks(self)
        os.makedirs(os.path.join(self.tmp, ".codex"))
        for target in (os.path.join(self.tmp, "P.lua"), os.path.join(self.tmp, ".codex", "P.lua")):
            with self.subTest(target=os.path.basename(os.path.dirname(target))):
                self.setUp()
                shutil.move(self.path(PS), target)
                os.symlink(target, self.path(PS))
                opened, real = [], lua_sv.read_capped
                with spied() as seen, mock.patch.object(lua_sv, "read_capped", lambda p: opened.append(p) or real(p)):
                    (row, why), _ = self.rows()
                self.assertIsNone(row["attune_guide_steps_raw"])
                self.assertNotIn(self.path(PS), opened)
                self.assertFalse([p for p in seen if p == target or p.startswith(os.path.join(self.tmp, ".codex"))])
                denied = [s for s in self.skipped if s["scan"] == "polestar"]
                self.assertEqual(denied, [{"reason": "CREDENTIAL_PATH_DENIED", "rule": NAME, "kind": "file",
                                           "scan": "polestar"}] if ".codex" in target else [])

    def test_day_diff_v5_against_v6_lists_new_fields(self):
        cur = self.build()
        prev = dict(json.loads(json.dumps(cur)), date="2026-11-22", schema_version=5)
        for row in prev["characters"]:
            for k in NEW:
                del row[k]
                row["missing"].pop(k, None)
        schema_check.validate_or_raise(prev, "v5/daily-snapshot.schema.json")
        hist, out = tempfile.mkdtemp(dir=self.tmp), {}
        for version, doc in ((5, prev), (6, dict(cur, date="2026-11-22"))):
            with open(os.path.join(hist, "2026-11-22.json"), "w", encoding="utf-8") as fh:
                json.dump(doc, fh)
            out[version] = day_diff.build(hist, DATE, cur)[1]["characters"]
        for v5, v6 in zip(out[5], out[6]):
            self.assertEqual(v5["not_compared"], v6["not_compared"] + list(NEW))
            self.assertFalse(set(NEW) & set(v6["not_compared"]))
            self.assertEqual(dict(v5, not_compared=None), dict(v6, not_compared=None))
        pc_json = os.path.join(self.tmp, "pc.json")
        with open(pc_json, "w", encoding="utf-8") as fh:
            json.dump(dict(prev, date=DATE), fh)
        with self.assertRaises(schema_check.SchemaError) as cm:
            ds.build(DATE, self.inp, pc_json=pc_json)
        self.assertIn("schema_version 5; this build reads schema_version 6", str(cm.exception))


class Frozen(unittest.TestCase):
    def test_forbidden_files_unchanged(self):
        for rel, want in FROZEN.items():
            with open(os.path.join(ROOT, rel), "rb") as fh:
                self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), want, rel)
        with open(os.path.join(ROOT, "contract", "vendor-set.json"), encoding="utf-8") as fh:
            vs = json.load(fh)  # v6 is box-internal: not_vendored, never in files; the digest pin is unchanged
        self.assertEqual(vs["digest"], "sha256:a388db1e5d9badbcd8e5a01f4dccd7514dfcb9ad0648fdbe9653269c406947e7")
        self.assertNotIn("contract/v6/daily-snapshot.schema.json", [f["source"] for f in vs["files"]])
        self.assertIn("contract/v6/daily-snapshot.schema.json", [f["source"] for f in vs["not_vendored"]])

    def test_tracked_items_target_retired(self):
        cfg = tracked_items.load()
        self.assertEqual([(i["item_id"], i["name"], i["targets"]) for i in cfg["items"]], [(8170, "Rugged Leather", [])])

    def test_bundle_carries_v6_and_the_polestar_module(self):
        with open(os.path.join(ROOT, "dist-pc", "waypoint-pc.zip"), "rb") as fh:
            data = fh.read()
        self.assertNotEqual(hashlib.sha256(data).hexdigest(), "6a9f489af806ee115ff36a7888480648c8ad258b123eb7dfdd098c7a309727d3")
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for arc, src in (("waypoint/polestar_char.py", "waypoint/polestar_char.py"),
                             ("waypoint/daily-snapshot.schema.json", "contract/v6/daily-snapshot.schema.json")):
                with open(os.path.join(ROOT, src), "rb") as fh:
                    self.assertEqual(zf.read(arc), fh.read(), arc)


class LuaBoolKey(unittest.TestCase):
    def test_bool_key_stays_distinct_and_never_folds(self):
        t = parse("{[1] = 3, [true] = 5, [2] = 42}")
        self.assertEqual((type(t), len(t), t[1], t[2], t[lua_sv.BoolKey(True)]), (dict, 3, 3, 42, 5))
        t = parse("{[true] = 3, [2] = 42}")
        self.assertEqual((type(t), 1 in t), (dict, False))  # a dict, not a list, and key 1 is absent
        self.assertEqual(parse("{[1] = 3, [1.0] = 4}"), [4])  # Lua folds 1 and 1.0; so does the reader
        t = parse('{["true"] = 1, [false] = 2, [0] = 3, [true] = 4}')
        self.assertEqual((len(t), t["true"], t[0], t[lua_sv.BoolKey(False)]), (4, 1, 3, 2))
        key = lua_sv.BoolKey(True)
        self.assertNotIn(key, (1, 1.0, "true", lua_sv.BoolKey(False), False, 0))  # never == an int, float or string key
        self.assertEqual((key, key, repr(key)), (lua_sv.BoolKey(True), True, "<lua_sv.BoolKey>"))
        self.assertEqual(parse("{true, false}"), [True, False])  # a bool value is still a bool

    def test_every_fixture_parses_without_a_bool_key(self):  # so each one parses exactly as before
        seen = 0
        for top, _, files in os.walk(os.path.join(HERE, "fixtures")):
            for name in (f for f in files if f.endswith(".lua")):
                with open(os.path.join(top, name), "rb") as fh:
                    try:
                        doc = lua_sv.parse_bytes(fh.read(), name)
                    except lua_sv.SavedVariablesError:
                        continue  # the deliberately malformed fixtures
                seen += 1
                self.assertFalse([k for k in keys_of(doc) if isinstance(k, lua_sv.BoolKey)], name)
        self.assertGreater(seen, 20)


if __name__ == "__main__":
    unittest.main()
