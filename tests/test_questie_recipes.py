"""KGD-recipe-sources-v1: waypoint/questie_recipes.py and scripts/recipe_sources_cache.py. Synthetic Lua fixtures only
(tests/fixtures/questie_recipes: invented items, NPCs and zones); a fake runner, so no git, no Lua, no network."""
import contextlib, hashlib, io, os, subprocess, sys, tempfile, unittest, unittest.mock as um

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "scripts")]
FIX = os.path.join(ROOT, "tests", "fixtures", "questie_recipes")
try:
    from waypoint import questie_recipes as qr
    import recipe_sources_cache as cli
except ImportError:  # tests first: absent at the base commit
    qr = cli = None
LUA, KINDS = ["unshare", "-rn", "--kill-child", "tools/lua-binary/linux-x64/lua"], ("Quest", "Npc", "Item", "Object")
ENV = {"PATH": "/fake/bin", "HOME": "/fake/home", "LANG": "C.UTF-8", "BLIZZARD_CLIENT_ID": "fake-id",
       "BLIZZARD_CLIENT_SECRET": "fake-secret", "UNRELATED": "x"}


def fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as fh:
        return fh.read()


def put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode("utf-8"))


class Case(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(qr, "waypoint/questie_recipes.py or scripts/recipe_sources_cache.py is missing")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root, self.calls = temp.name, []
        self.dest = os.path.join(self.root, qr.PIN)
        self.items, self.npcs = qr.parse_rows(fixture("items.lua"), "item"), qr.parse_rows(fixture("npcs.lua"), "npc")
        self.zones = qr.zone_names(fixture("zones.lua"))

    def runner(self, sha=None, lua=b"fake lua", fail=None, export=True):
        def run(argv, cwd, env):
            self.calls.append((argv, cwd, env))
            if fail and argv[0] == fail:
                raise subprocess.CalledProcessError(1, argv) if fail == "unshare" else FileNotFoundError(2, "x")
            if argv[:2] == ["git", "checkout"]:
                put(os.path.join(cwd, *LUA[3].split("/")), lua)
            if argv[0] == "unshare" and export:
                for kind in KINDS:
                    put(os.path.join(cwd, *qr.COMBINED.split("/"), f"forever{kind}DB.lua"), "")
            return (sha or qr.PIN) if argv[1] == "rev-parse" else ""
        return run

    def ensure(self, **kw):
        with um.patch.dict(os.environ, ENV, clear=True), um.patch.object(qr, "LUA_SHA256", hashlib.sha256(b"fake lua").hexdigest()):
            return qr.ensure_cache(self.root, self.runner(**kw))

    def test_parse_rows(self):
        rows = qr.parse_rows("-- c\r\nlocal item = {}\r\nitem[1]={nil,'a\\'b',\"c\\\"d\",-3,2.5,1e2,{1,{2,3}},{[7]={{1.5,2}}},}\r\n", "item")
        self.assertEqual(rows, {1: [None, "a'b", 'c"d', -3, 2.5, 100.0, [1, [2, 3]], {7: [[1.5, 2]]}] + [None] * 8})
        for bad in ("item[2]={'x',", "item[2]={'x'}junk", "item[2]={@}", "item[2]={[1]=}", "item[x]={}", "item[2]={1 2}"):
            with self.assertRaisesRegex(qr.QuestieError, "^a QuestieDB row did not parse$"):
                qr.parse_rows(bad, "item")
        self.assertEqual(self.items[990004][0], "Pattern: Testy's Plain Cloak")
        self.assertEqual(len(self.items[990002]), 16)
        mixed = qr.parse_rows("npc[3]={'Test Mix',nil,nil,1,2,0,{{{1.5,2.5}},[90001]={{3.5,4.5}}}}", "npc")[3][6]
        self.assertEqual(mixed, {0: [[[1.5, 2.5]]], 90001: [[3.5, 4.5]]})  # positional entries under 0, never a zone id
        self.assertEqual(self.npcs[980006][6][0], [[[1.5, 2.5]]])

    def test_zone_names(self):
        self.assertEqual(self.zones[97012], "Glimmer Vale")  # an enum NAME_WORDS = id line, title-cased
        self.assertNotIn(97099, self.zones)

    def test_recipe_vendors(self):
        rows = {(r["item_id"], r["npc_id"]): r for r in qr.recipe_vendors(self.items, self.npcs, self.zones)}
        self.assertEqual(sorted(rows), [(990001, 980001), (990001, 980002), (990002, 980003), (990002, 980004),
                                        (990006, 980006), (990006, 980007)])  # no class 4, no subClass 1, no zoneless NPC
        self.assertEqual(rows[990001, 980001], {"item_id": 990001, "item": "Pattern: Glimmer Test Robe", "recipe": "Glimmer Test Robe",
                         "profession": "Tailoring", "npc_id": 980001, "npc": "Ada Testvendor", "level": [20, 21],
                         "zone": "Glimmer Vale", "x": 45.5, "y": 30.25, "faction": "A"})
        got = {k: (r["zone"], r["x"], r["y"], r["faction"], r["level"], r["profession"]) for k, r in rows.items()}
        self.assertEqual(got[990001, 980002], ("area 97099", None, None, "AH", [30, 32], "Tailoring"))
        self.assertEqual(got[990002, 980003], ("Brine Marsh", None, None, "H", [10, 12], "Enchanting"))
        self.assertEqual(got[990002, 980004], ("Glimmer Vale", -5, 7, None, [0, 0], "Enchanting"))
        self.assertEqual(got[990006, 980006], ("Brine Marsh", 3.5, 4.5, "H", [25, 25], "Enchanting"))  # keyed zone's first spawn
        self.assertEqual(got[990006, 980007][:3], ("Ember Steppe", None, None))  # mixed table, own zone absent: never positional

    def test_build_keeps_item_and_spell_ids(self):
        doc = qr.build(self.items, self.npcs, self.zones)
        self.assertEqual((doc["format"], doc["schema_version"], doc["pin"]), ("questie-recipe-sources", 1, qr.PIN))
        self.assertEqual(sorted(doc), ["format", "pin", "recipes", "schema_version"])
        with open(qr.__file__, encoding="utf-8") as fh:  # same rule as test_bundle_char_fields' scan of waypoint/
            self.assertNotRegex(fh.read(), r"""["']recipes["']""")  # MastercraftDB.recipes is never read
        recipes = {r["item_id"]: r for r in doc["recipes"]}
        self.assertEqual([r["item_id"] for r in doc["recipes"]], [990006, 990002, 990001, 990004, 990007])
        self.assertEqual(set(recipes[990001]), {"item_id", "spell_id", "item", "recipe", "profession", "vendors"})
        self.assertEqual((recipes[990001]["spell_id"], recipes[990002]["spell_id"]), (997001, None))
        self.assertEqual(recipes[990002]["vendors"][1], {"npc_id": 980004, "npc": "Di Testmonger", "level": [0, 0],
                                                         "zone": "Glimmer Vale", "x": -5, "y": 7, "faction": None})
        self.assertEqual(recipes[990004]["vendors"], [])  # its only NPCs have no zone or no row

    def test_ensure_cache_order_env_isolation_then_no_calls(self):
        self.assertEqual((qr.PIN, qr.LUA_SHA256), ("fd2269f554a8a27947ac252c1de539eca3b07946",
                                                   "09ed2876c2a50bf92dcac38e6db97555f1ab3fef812bdc9b9b823a4c19e33ff2"))
        self.assertEqual(self.ensure(), self.dest)
        want = [["git", "init", "-q", "."], ["git", "fetch", "-q", "--depth", "1", qr.URL, qr.PIN],
                ["git", "checkout", "-q", "FETCH_HEAD"], ["git", "rev-parse", "HEAD"],
                LUA + ["tools/export-forever.lua", "--include-authored"]]
        self.assertEqual([c[0] for c in self.calls], want)
        env = {"PATH": "/fake/bin", "HOME": "/fake/home", "LANG": "C.UTF-8", "GIT_TERMINAL_PROMPT": "0"}
        self.assertTrue(all(c[1] == self.dest and c[2] == env for c in self.calls))
        self.calls.clear()
        self.assertEqual((self.ensure(), self.calls), (self.dest, []))  # complete cache: zero runner calls

    def test_mismatch_or_failed_isolation_runs_no_lua(self):
        for kw, msg, runs in (({"sha": "0" * 40}, "commit does not match the pin", 0), ({"lua": b"other"}, "Lua does not match the pinned hash", 0),
                              ({"fail": "unshare"}, "isolated QuestieDB export failed", 1), ({"export": False}, "isolated QuestieDB export failed", 1),
                              ({"fail": "git"}, "QuestieDB fetch failed", 0)):
            self.calls.clear()
            with self.subTest(kw), self.assertRaisesRegex(qr.QuestieError, msg):
                self.ensure(**kw)
            lua = [c[0] for c in self.calls if LUA[3] in c[0]]
            self.assertTrue(all(a[:3] == LUA[:3] for a in lua))
            self.assertEqual(len(lua), runs)  # one isolated try at most, never a retry without unshare

    def test_real_runner_box_only_argv_timeout(self):
        done = subprocess.CompletedProcess([], 0, stdout=" abc\n")
        with um.patch.object(qr.subprocess, "run", return_value=done) as run, um.patch.object(qr.sys, "platform", "linux"):
            self.assertEqual(qr.run(["git", "x"], "d", {"PATH": "p"}), "abc")
        self.assertEqual(run.call_args.kwargs, {"cwd": "d", "env": {"PATH": "p"}, "capture_output": True, "text": True, "timeout": 300, "check": True})
        with um.patch.object(qr.subprocess, "run") as run, um.patch.object(qr.sys, "platform", "win32"), self.assertRaises(OSError):
            qr.run(["git", "x"], "d", {})
        run.assert_not_called()

    def test_cli_writes_same_bytes_and_one_summary_line(self):
        for kind, text in (("Quest", ""), ("Npc", fixture("npcs.lua")), ("Item", fixture("items.lua")), ("Object", "")):
            put(os.path.join(self.dest, *qr.COMBINED.split("/"), f"forever{kind}DB.lua"), text)
        put(os.path.join(self.dest, "src", "corrections", "enum", "zones.lua"), fixture("zones.lua"))
        got = []
        for _ in range(2):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), um.patch.object(qr, "run", side_effect=AssertionError):
                self.assertEqual(cli.main(["--cache", self.root]), 0)
            with open(os.path.join(self.dest, "recipe-sources.json"), "rb") as fh:
                got.append((out.getvalue(), fh.read()))
        self.assertEqual(got[0], got[1])
        self.assertEqual(got[0][0], "recipe sources: 5 recipes, 6 vendor rows (QuestieDB fd2269f)\n")
        self.assertTrue(got[0][1].startswith(b'{\n "format": "questie-recipe-sources",') and got[0][1].endswith(b"}\n"))
        self.assertEqual(cli.main.__code__.co_name, "guarded_main")  # decorated with guarded_fs.exits_2_on_denial

    def test_cli_failure_is_one_fixed_line_without_path(self):
        for fake in ({"side_effect": FileNotFoundError(2, "no git", self.root)}, {"return_value": "0" * 40}):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()) as out, um.patch.object(qr, "run", **fake):
                self.assertEqual(cli.main(["--cache", self.root]), 2)
            self.assertRegex(err.getvalue(), r"^recipe_sources_cache: FAILED: [^\n]+\n$")
            self.assertNotIn(self.root, err.getvalue())
            self.assertEqual(out.getvalue(), "")

    def test_gitignore_keeps_cache(self):
        with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as fh:
            self.assertIn("cache/", fh.read().splitlines())


if __name__ == "__main__":
    unittest.main()
