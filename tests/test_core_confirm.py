"""D-022 slice 2: waypoint.core_confirm reads KitguideExporterDB through waypoint.lua_sv, validates it against the
exporter schema, and emits the exact hub core.confirmation section; every bad input is one CoreConfirmError."""
import ast
import collections
import copy
import json
import os
import random
import re
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from waypoint import core_confirm as cc  # noqa: E402

FIXTURES = os.path.join(ROOT, "tests", "fixtures", "core_confirmation")
VALID = os.path.join(FIXTURES, "valid_core1.lua")
EXPORTED_AT = 1795500600
NOW = EXPORTED_AT + 60
INSTALLED = EXPORTED_AT - 3600
KW = {"core_revision": 1, "core_installed_at": INSTALLED}
FIXTURE_VERSIONS = {"KitguideExporter": "0.1.0", "!ExampleFirst": "2.3.1", "Example_Disabled-2": "1.0.0-beta"}
LISTS = ("confirmed", "mismatched", "unloaded", "missing")


def core(*folders, version=None):
    return [{"folder": f, "version": version or FIXTURE_VERSIONS.get(f, "1")} for f in folders]


CORE = core("KitguideExporter", "!ExampleFirst")
FIELDS = {"kind", "section_version", "consent_group", "observed_at", "source", "confidence", "core_revision", "result"}


def entry(folder, loaded=True, version="1"):
    return f'{{ ["folder"] = "{folder}", ["version"] = "{version}", ["loaded"] = {"true" if loaded else "false"} }}'


def db(addons=None, extra="", schema_version=1):
    addons = addons if addons is not None else entry("KitguideExporter")
    return (f'KitguideExporterDB = {{ ["schema_version"] = {schema_version}, ["exported_at"] = {EXPORTED_AT}, '
            f'["game_interface"] = 11508, {extra} ["loaded_addons"] = {{ {addons} }} }}\n')


class CoreConfirmTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, text, name="KitguideExporter.lua", raw=None):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as fh:
            fh.write(raw if raw is not None else text.encode("utf-8"))
        return path

    def refused(self, reason, fn, *args, **kw):
        with self.assertRaises(cc.CoreConfirmError) as ctx:
            fn(*args, **kw)
        self.assertEqual(ctx.exception.reason, reason)
        return str(ctx.exception)

    def assert_lists(self, out, core):
        """The four lists are sorted, pairwise disjoint, cover exactly the core folders, and stay out of the section."""
        lists = [out[k] for k in LISTS]
        self.assertTrue(all(lst == sorted(lst) for lst in lists))
        self.assertEqual(sorted(sum(lists, [])), sorted(e["folder"] for e in core))
        self.assertEqual(set(out), {"section", *LISTS})
        self.assertEqual(set(out["section"]), FIELDS)

    def test_happy_path_exact_section(self):
        out = cc.confirm_file(VALID, CORE, now=NOW, **KW)
        self.assertEqual(out["section"], {
            "kind": "core.confirmation", "section_version": 1, "consent_group": "core.confirmation",
            "observed_at": "2026-11-24T06:10:00Z", "source": "saved_variables", "confidence": "verified",
            "core_revision": 1, "result": "observed"})
        self.assertEqual(out["confirmed"], ["!ExampleFirst", "KitguideExporter"])
        self.assertEqual((out["mismatched"], out["unloaded"], out["missing"]), ([], [], []))
        section = out["section"]
        self.assertEqual(set(section), FIELDS)
        self.assertRegex(section["observed_at"], r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
        self.assertLessEqual(len(section["observed_at"]), 30)
        text = json.dumps(section)
        for folder in ("KitguideExporter", "Example", "11508", "0.1.0"):
            self.assertNotIn(folder, text)
        out = cc.confirm_file(VALID, CORE, now=NOW, core_revision=9999, core_installed_at=INSTALLED)
        self.assertEqual(out["section"]["core_revision"], 9999)

    def test_classification_unloaded_missing_mixed(self):
        out = cc.confirm_file(VALID, core("KitguideExporter", "Example Bars.Core"), now=NOW, **KW)
        self.assertEqual((out["section"]["result"], out["unloaded"]), ("pending", ["Example Bars.Core"]))
        out = cc.confirm_file(VALID, core("KitguideExporter", "NotInstalled"), now=NOW, **KW)
        self.assertEqual((out["section"]["result"], out["missing"]), ("pending", ["NotInstalled"]))
        mixed = core("Zed", "Example_Disabled-2", "kitguideexporter", "!ExampleFirst", "Example Bars.Core",
                     "KitguideExporter")
        out = cc.confirm_file(VALID, mixed, now=NOW, **KW)
        self.assertEqual(out["confirmed"], ["!ExampleFirst", "KitguideExporter"])
        self.assertEqual(out["unloaded"], ["Example Bars.Core", "Example_Disabled-2"])
        self.assertEqual(out["missing"], ["Zed", "kitguideexporter"])  # exact, case-sensitive match
        self.assert_lists(out, mixed)
        self.assertEqual(out["section"]["result"], "pending")

    def test_version_match_table(self):
        export = cc.read_export(VALID)
        nfc, nfd = "1.0\u00e9", "1.0e\u0301"
        # (label, {folder: (exported version, loaded)} overrides, core, expected lists by name, result)
        cases = [
            ("exact", {}, CORE, {"confirmed": ["!ExampleFirst", "KitguideExporter"]}, "observed"),
            ("newer expected", {}, core("KitguideExporter", "!ExampleFirst", version="0.1.1"),
             {"mismatched": ["!ExampleFirst", "KitguideExporter"]}, "pending"),
            ("one differs", {}, CORE[:1] + core("!ExampleFirst", version="2.3.10"),
             {"confirmed": ["KitguideExporter"], "mismatched": ["!ExampleFirst"]}, "pending"),
            ("case only", {"KitguideExporter": ("1.0.0-beta", True)}, core("KitguideExporter", version="1.0.0-Beta"),
             {"mismatched": ["KitguideExporter"]}, "pending"),
            ("prefix", {}, core("KitguideExporter", version="0.1"), {"mismatched": ["KitguideExporter"]}, "pending"),
            ("suffix", {}, core("KitguideExporter", version="0.1.01"), {"mismatched": ["KitguideExporter"]}, "pending"),
            ("trailing space", {}, core("KitguideExporter", version="0.1.0 "), {"mismatched": ["KitguideExporter"]},
             "pending"),
            ("exported has space", {"KitguideExporter": (" 0.1.0", True)}, CORE[:1],
             {"mismatched": ["KitguideExporter"]}, "pending"),
            ("NFC vs NFD", {"KitguideExporter": (nfd, True)}, core("KitguideExporter", version=nfc),
             {"mismatched": ["KitguideExporter"]}, "pending"),
            ("unicode exact", {"KitguideExporter": (nfc, True)}, core("KitguideExporter", version=nfc),
             {"confirmed": ["KitguideExporter"]}, "observed"),
            ("loaded exported empty", {"KitguideExporter": ("", True)}, CORE[:1], {"mismatched": ["KitguideExporter"]},
             "pending"),
            ("unloaded exported empty", {}, core("Example Bars.Core"), {"unloaded": ["Example Bars.Core"]}, "pending"),
            ("unloaded exact", {}, core("Example_Disabled-2"), {"unloaded": ["Example_Disabled-2"]}, "pending"),
            ("unloaded wrong", {}, core("Example_Disabled-2", version="9"), {"unloaded": ["Example_Disabled-2"]},
             "pending"),
            ("missing", {}, core("NotInstalled"), {"missing": ["NotInstalled"]}, "pending"),
        ]
        for label, overrides, want_core, want, result in cases:
            with self.subTest(label):
                bad = copy.deepcopy(export)
                for a in bad["loaded_addons"]:
                    a["version"], a["loaded"] = overrides.get(a["folder"], (a["version"], a["loaded"]))
                out = cc.evaluate(bad, want_core, now=NOW, **KW)
                self.assertEqual({k: out[k] for k in LISTS}, {k: want.get(k, []) for k in LISTS})
                self.assertEqual(out["section"]["result"], result)
                self.assert_lists(out, want_core)

    def test_expected_version_bytes(self):
        export = cc.read_export(VALID)
        ok = ["a" * 124, "\u00e9" * 62, "\u20ac" * 41, "\U0001f600" * 31, " 1", "x"]
        bad = ["a" * 125, "\u00e9" * 63, "\u20ac" * 42, "\U0001f600" * 32, "a" * 10 ** 6, "1\ud800", "\udfff",
               "", " ", "\t\n", "\u3000", 1, None, b"1", ["1"]]
        for version in ok:
            with self.subTest(ok=repr(version)[:20]):
                same = copy.deepcopy(export)
                same["loaded_addons"][0]["version"] = version
                out = cc.evaluate(same, core("KitguideExporter", version=version), now=NOW, **KW)
                self.assertEqual((out["confirmed"], out["section"]["result"]), (["KitguideExporter"], "observed"))
        for version in bad:
            with self.subTest(bad=repr(version)[:20]):
                entry_ = {"folder": "KitguideExporter", "version": version}
                self.refused("bad_core", cc.evaluate, export, [entry_], now=NOW, **KW)

    def test_install_time_and_required_kwargs(self):
        export = cc.read_export(VALID)
        for installed, now, result in ((INSTALLED, NOW, "observed"), (EXPORTED_AT - 1, NOW, "observed"),
                                       (1, NOW, "observed"), (EXPORTED_AT, NOW, "pending"),
                                       (EXPORTED_AT + 1, NOW, "pending"), (NOW + 1, NOW, "pending"),
                                       (EXPORTED_AT - 1, EXPORTED_AT - 2, "pending"), (10 ** 30, NOW, "pending")):
            with self.subTest(installed=installed, now=now):
                out = cc.evaluate(export, CORE, now=now, core_revision=1, core_installed_at=installed)
                self.assertEqual(out["section"]["result"], result)
                self.assertEqual(out["confirmed"], ["!ExampleFirst", "KitguideExporter"])
        for value in (0, -1, True, False, 1.5, float(INSTALLED), "1", None):
            with self.subTest(core_installed_at=repr(value)):
                self.refused("bad_time", cc.evaluate, export, CORE, now=NOW, core_revision=1, core_installed_at=value)
        for fn, first in ((cc.evaluate, export), (cc.confirm_file, VALID)):
            for drop in KW:
                with self.subTest(fn=fn.__name__, drop=drop), self.assertRaises(TypeError):
                    fn(first, CORE, now=NOW, **{k: v for k, v in KW.items() if k != drop})
            with self.subTest(fn=fn.__name__, positional=True), self.assertRaises(TypeError):
                fn(first, CORE, 1, INSTALLED, now=NOW)

    def test_classification_property(self):
        export = cc.read_export(VALID)
        pool = ["KitguideExporter", "!ExampleFirst", "Example Bars.Core", "Example_Disabled-2", "Zed", "Absent"]
        rng = random.Random(1022)
        for _ in range(60):
            picked = [{"folder": f, "version": rng.choice(["0.1.0", "2.3.1", "1.0.0-beta", "1"])}
                      for f in rng.sample(pool, rng.randint(1, len(pool)))]
            out = cc.evaluate(export, picked, now=NOW, **KW)
            self.assert_lists(out, picked)
            self.assertEqual(out["section"]["result"] == "observed", len(out["confirmed"]) == len(picked))

    def test_freshness(self):
        max_age = cc.DEFAULT_MAX_AGE_SECONDS
        for now, result in ((EXPORTED_AT + max_age + 1, "pending"), (EXPORTED_AT + max_age, "observed"),
                            (EXPORTED_AT, "observed"), (EXPORTED_AT - 1, "pending")):
            with self.subTest(now=now):
                self.assertEqual(cc.confirm_file(VALID, CORE, now=now, **KW)["section"]["result"], result)
        out = cc.confirm_file(VALID, CORE, now=NOW, max_age_seconds=59, **KW)
        self.assertEqual(out["section"]["result"], "pending")
        out = cc.confirm_file(VALID, CORE, now=EXPORTED_AT, max_age_seconds=0, **KW)
        self.assertEqual(out["section"]["result"], "observed")

    def test_pii_fixture_refused(self):
        msg = self.refused("schema", cc.read_export, os.path.join(FIXTURES, "invalid_extra_pii.lua"))
        self.assertNotIn("Exampleplayer", msg)

    def test_file_refusals(self):
        ok = entry("KitguideExporter")
        cases = [
            ("missing file", "unreadable", None),
            ("directory", "unreadable", "DIR"),
            ("corrupt Lua", "parse_error", "KitguideExporterDB = { [\"schema_version\"] = os.exit() }"),
            ("truncated table", "parse_error", db()[:-4]),
            ("non-UTF-8", "parse_error", b"KitguideExporterDB = { [\"x\"] = \"\xff\" }"),
            ("empty file", "missing_db", ""),
            ("no DB", "missing_db", "OtherDB = { }"),
            ("extra global", "extra_global", db() + "OtherDB = { }"),
            ("DB not a table", "schema", "KitguideExporterDB = 5"),
            ("empty DB", "schema", "KitguideExporterDB = { }"),
            ("schema_version 2", "schema", db(schema_version=2)),
            ("loaded_addons dict", "schema", db(addons=f"[2] = {ok}")),
            ("empty loaded_addons", "schema", db(addons="")),
            ("bad folder", "schema", db(addons=entry("../evil"))),
            ("unicode folder", "schema", db(addons=entry("Ex\u00e4mple"))),
            ("loaded not bool", "schema", db(addons=ok.replace("true", "1"))),
            ("bool key", "schema", db(extra="[true] = 1,")),
            ("dup agreeing", "duplicate_folder", db(addons=f"{ok}, {ok}")),
            ("dup conflicting", "duplicate_folder", db(addons=f"{ok}, {entry('KitguideExporter', False)}")),
        ] + [(f"PII {k}", "schema", db(extra=f'["{k}"] = "Exampleplayer-SecretValue",'))
             for k in ("player_name", "guid", "realm", "path")]
        for label, reason, content in cases:
            with self.subTest(label):
                if content is None:
                    path = os.path.join(self.tmp.name, "absent.lua")
                elif content == "DIR":
                    path = os.path.join(self.tmp.name, "adir.lua")
                    os.mkdir(path)
                else:
                    path = self.write(content if isinstance(content, str) else "", name=f"{len(label)}x.lua",
                                      raw=content if isinstance(content, bytes) else None)
                msg = self.refused(reason, cc.confirm_file, path, CORE, now=NOW, **KW)
                for leak in (self.tmp.name, os.path.basename(path), "Exampleplayer", "SecretValue", "evil"):
                    self.assertNotIn(leak, msg)

    def test_nil_and_duplicate_key_refusals(self):
        # lua_sv drops nil entries and keeps the last of a repeated key; core_confirm must refuse both before the
        # schema check so an overwritten PII key can never yield a section (review 1 High).
        ok, other = entry("KitguideExporter"), entry("!ExampleFirst")
        pii = '["player_name"] = "Exampleplayer-SecretValue",'
        cases = [
            ("nil top-level", "nil_value", "KitguideExporterDB = nil\n"),
            ("nil global then DB", "nil_value", "OtherDB = nil\n" + db()),
            ("DB nil then DB", "nil_value", "KitguideExporterDB = nil\n" + db()),
            ("nil keyed", "nil_value", db(extra='["player_name"] = nil,')),
            ("nil bare name", "nil_value", db(extra="player_name = nil,")),
            ("nil positional", "nil_value", db(addons=f"{ok}, nil")),
            ("nil positional first", "nil_value", db(addons=f"nil, {ok}")),
            ("nil in entry", "nil_value", db(addons=ok.replace('"1"', "nil"))),
            ("reviewer PII then nil", "nil_value", db(extra=pii + ' ["player_name"] = nil,')),
            ("nil then PII", "nil_value", db(extra='["player_name"] = nil, ' + pii)),
            ('["a"] and a', "duplicate_key", db(extra="game_interface = 11508,")),
            ("a and a", "duplicate_key", db(extra="player_name = 1, player_name = 2,")),
            ("decimal escape", "duplicate_key", db(extra='["game_\\105nterface"] = 11508,')),
            ("hex escape", "duplicate_key", db(extra='["\\x67ame_interface"] = 11508,')),
            ("long-string key", "duplicate_key", db(extra="[ [[game_interface]] ] = 11508,")),
            ("PII overwritten", "duplicate_key", db(extra=pii + ' ["player_name"] = "",')),
            ("[1] and positional", "duplicate_key", db(addons=f"{ok}, [1] = {other}")),
            ("[1] before positional", "duplicate_key", db(addons=f"[1] = {other}, {ok}")),
            ("[1] and [1.0]", "duplicate_key", db(addons=f"[1] = {ok}, [1.0] = {ok}")),
            ("[0x1] and [1]", "duplicate_key", db(addons=f"[0x1] = {ok}, [1] = {ok}")),
            ("[2] and 2nd positional", "duplicate_key", db(addons=f"{ok}, {other}, [2] = {other}")),
            ("[true] twice", "duplicate_key", db(extra="[true] = 1, [true] = 2,")),
            ("dup in entry", "duplicate_key", db(addons=ok.replace("{ ", '{ ["folder"] = "x", ', 1))),
            ("dup global", "duplicate_key", db() + db()),
            ("PII DB then clean DB", "duplicate_key", db(extra=pii) + db()),
        ]
        for label, reason, content in cases:
            with self.subTest(label):
                path = self.write(content, name="KitguideExporter.lua")
                msg = self.refused(reason, cc.confirm_file, path, CORE, now=NOW, **KW)
                for leak in (self.tmp.name, "KitguideExporter.lua", "player_name", "Exampleplayer", "Secret"):
                    self.assertNotIn(leak, msg)

    def test_nil_and_duplicate_look_alikes_allowed(self):
        ok = entry("KitguideExporter")
        with open(VALID, encoding="utf-8") as fh:
            valid = fh.read()
        for label, content, version in (
                ("same key in different tables", db(addons=f"{ok}, {entry('!ExampleFirst')}"), "1"),
                ('"nil" in a string', db(addons=ok.replace('"1"', '"nil"')), "nil"),
                ("-- nil comment", db().replace("{", "{ -- nil\n", 1), "1"),
                ("long comment nil", db().replace("{", "{ --[[ x = nil ]]", 1), "1"),
                ("BOM", "\ufeff" + db(), "1"),
                ("valid fixture", valid, "0.1.0")):
            with self.subTest(label):
                out = cc.confirm_file(self.write(content), core("KitguideExporter", version=version), now=NOW, **KW)
                self.assertEqual(out["section"]["result"], "observed")
        # BoolKey semantics: [true] != [1], [false] != [0]; these reach the schema (closed keys), not duplicate_key
        for extra in ("[true] = 1, [1] = 2,", "[false] = 1, [0] = 2,", '["1"] = 1, [1] = 2,'):
            with self.subTest(extra):
                self.refused("schema", cc.confirm_file, self.write(db(extra=extra)), CORE, now=NOW, **KW)

    def test_bad_paths_unreadable(self):
        for path in (None, 5, os.path.join(self.tmp.name, "Config.wtf"), os.path.join(self.tmp.name, "a\0b.lua"),
                     os.fsencode(VALID), os.fsencode(os.path.join(self.tmp.name, "Config.wtf"))):
            with self.subTest(path=repr(path)[-12:]):
                self.refused("unreadable", cc.read_export, path)

    def test_oversized_loaded_addons_refused(self):
        export = cc.read_export(VALID)
        big = copy.deepcopy(export)
        big["loaded_addons"] = [{"folder": f"A{i}", "version": "", "loaded": True} for i in range(5001)]
        self.refused("schema", cc.evaluate, big, CORE, now=NOW, **KW)

    def test_argument_refusals(self):
        export = cc.read_export(VALID)
        ke = {"folder": "KitguideExporter", "version": "0.1.0"}
        shapes = [
            [], (), "KitguideExporter", b"KitguideExporter", {"KitguideExporter"}, {"KitguideExporter": 1}, ke,
            ["KitguideExporter"], CORE + ["KitguideExporter"], [ke, ke], [ke, dict(ke, version="9")], [1], [None],
            [("KitguideExporter", "0.1.0")], [{"folder": "KitguideExporter"}], [{"version": "0.1.0"}], [{}],
            [dict(ke, loaded=True)], [{**ke, 1: "x"}], [collections.OrderedDict(ke)], [{"Folder": ke["folder"],
            "version": "0.1.0"}], core(*[f"A{i}" for i in range(501)])]
        folders = ["../evil", "a/b", " x", "x ", "x\n", "", "   ", ".", "a..b", "a" * 129, 1, None, "Ex\u00e4mple"]
        cases = [("bad_core", {"core": c}) for c in shapes + [[{"folder": f, "version": "1"}] for f in folders]]
        cases += [("bad_revision", {"core_revision": r}) for r in (0, 10000, True, 1.0, "1", None, -1)]
        cases += [("bad_time", {"now": n}) for n in (0, -1, True, 1.5, "1", None)]
        cases += [("bad_time", {"max_age_seconds": m}) for m in (-1, True, 1.0, "1", None)]
        for reason, override in cases:
            kw = {"core": CORE, "now": NOW, **KW, **override}
            bad_core = kw.pop("core")
            with self.subTest(override=repr(override)[:60]):
                msg = self.refused(reason, cc.evaluate, export, bad_core, **kw)
                self.assertNotIn("evil", msg)
        self.assertEqual(len(cc.evaluate(export, core(*[f"A{i}" for i in range(500)]), now=NOW, **KW)["missing"]), 500)
        self.assertEqual(cc.evaluate(export, core("a" * 128), now=NOW, **KW)["missing"], ["a" * 128])
        self.assertEqual(cc.evaluate(export, tuple(CORE), now=NOW, **KW)["section"]["result"], "observed")

    def test_huge_exported_at_refused(self):
        export = copy.deepcopy(cc.read_export(VALID))
        export["exported_at"] = 10 ** 12
        self.refused("bad_time", cc.evaluate, export, CORE, now=10 ** 12, **KW)

    def test_hand_built_export_revalidated(self):
        export = cc.read_export(VALID)
        for label, reason, mutate in (
                ("extra key", "schema", lambda e: e.update(realm="X")),
                ("not a dict", "schema", lambda e: e.clear()),
                ("dup folder", "duplicate_folder", lambda e: e["loaded_addons"].append(dict(e["loaded_addons"][0]))),
                ("bool exported_at", "schema", lambda e: e.update(exported_at=True))):
            with self.subTest(label):
                bad = copy.deepcopy(export)
                mutate(bad)
                self.refused(reason, cc.evaluate, bad, CORE, now=NOW, **KW)
        self.refused("schema", cc.evaluate, [export], CORE, now=NOW, **KW)

    def test_deterministic_pure_order_independent(self):
        export = cc.read_export(VALID)
        self.assertEqual(export, cc.read_export(VALID))
        mixed = core("Example Bars.Core", "KitguideExporter", "NotInstalled") + core("!ExampleFirst", version="2.3")
        snap_export, snap_core = copy.deepcopy(export), copy.deepcopy(mixed)
        first = cc.evaluate(export, mixed, now=NOW, **KW)
        self.assertEqual([first[k] for k in LISTS],
                         [["KitguideExporter"], ["!ExampleFirst"], ["Example Bars.Core"], ["NotInstalled"]])
        self.assertEqual(first, cc.evaluate(export, mixed, now=NOW, **KW))
        self.assertEqual((export, mixed), (snap_export, snap_core))
        rng = random.Random(22)
        for _ in range(5):
            shuffled = copy.deepcopy(export)
            rng.shuffle(shuffled["loaded_addons"])
            self.assertEqual(cc.evaluate(shuffled, tuple(rng.sample(mixed, len(mixed))), now=NOW, **KW), first)
        first["section"]["result"] = "tampered"
        first["mismatched"].append("x")
        again = cc.evaluate(export, mixed, now=NOW, **KW)
        self.assertEqual((again["section"]["result"], again["mismatched"]), ("pending", ["!ExampleFirst"]))

    def test_module_reads_only_through_lua_sv_and_no_clock(self):
        with open(os.path.join(ROOT, "waypoint", "core_confirm.py"), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        for banned in ("pathlib", "glob", "shutil", "tempfile", "io", "time", "random"):
            self.assertNotIn(banned, imported)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        self.assertNotIn("open", names | attrs)
        self.assertFalse({"now", "utcnow", "today", "time"} & attrs)
        self.assertNotIn("parse_file", attrs)
        self.assertTrue({"read_capped", "parse_bytes", "_Parser", "BoolKey"} <= attrs)
        self.assertNotIn("compile", attrs)  # no independent Lua tokenizer
        self.assertFalse(re.search(r"lua_sv\.\w+\s*=", ast.unparse(tree)))  # no monkeypatching of lua_sv
        self.assertTrue(re.search(r"schema_check\._check\b", ast.unparse(tree)))
        self.assertIn("errors_for", attrs)


if __name__ == "__main__":
    unittest.main()
