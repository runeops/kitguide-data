"""D-022 slice 1: the KitguideExporterDB schema (stdlib validator, jsonschema when installed, plus the
folder-key rule the stdlib validator cannot express), the read-only addon (scanned as text) and fixtures (lua_sv)."""
import copy
import json
import os
import re
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from waypoint import lua_sv, schema_check, toc_reader  # noqa: E402

SCHEMA_NAME = "v1/kitguide-exporter-sv.schema.json"
ADDON_DIR = os.path.join(ROOT, "addon", "KitguideExporter")
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "core_confirmation")
MAX_KEY = 128
ALLOWED_EVENTS = {"PLAYER_ENTERING_WORLD", "PLAYER_LOGOUT"}
FORBIDDEN_API = (
    "CastSpell", "CastSpellByName", "UseAction", "RunMacro", "RunMacroText", "SendChatMessage",
    "SendAddonMessage", "C_ChatInfo", "C_GuildInfo", "GuildRoster", "UnitName", "UnitGUID", "GetRealmName",
    "GetNormalizedRealmName", "ReloadUI", "InviteUnit", "TargetUnit", "MoveForwardStart", "JumpOrAscendStart",
    "SlashCmdList", "loadstring", "setfenv", "C_Timer", "print", "DEFAULT_CHAT_FRAME", "UnitFullName",
    "BNGetInfo", "GetCVar", "SetCVar", "RunScript")
COMPAT = ("GetNumAddOns", "GetAddOnInfo", "IsAddOnLoaded", "GetAddOnMetadata")
DROP = object()


def key_problem(key):
    """Why a loaded_addons folder key is refused, or None: toc_reader.name_problem (empty, '.', '..',
    separators, control/U+2028/U+2029) plus whitespace-only and over 128 characters."""
    if not isinstance(key, str):
        return "not a string"
    if problem := toc_reader.name_problem(key):
        return problem
    if not key.strip():
        return "is whitespace-only"
    return f"is over {MAX_KEY} characters" if len(key) > MAX_KEY else None


def stdlib_errors(doc, schema):
    errors = []
    schema_check._check(schema, schema, doc, "$", errors)
    return errors


def contract_errors(doc, schema):
    """Every refusal: stdlib validator, errors_for (jsonschema when installed) and the folder-key rule."""
    errors = stdlib_errors(doc, schema) + schema_check.errors_for(doc, schema)
    addons = doc.get("loaded_addons") if isinstance(doc, dict) else None
    if isinstance(addons, dict):
        errors += [f"loaded_addons key {k!r}: {p}" for k in addons if (p := key_problem(k))]
    return errors


def load_fixture(name):
    return lua_sv.parse_file(os.path.join(FIXTURES, name))  # D-008: the one SavedVariables parser


def lua_code():
    with open(os.path.join(ADDON_DIR, "KitguideExporter.lua"), encoding="utf-8") as fh:
        text = fh.read()
    return re.sub(r"--[^\n]*", "", re.sub(r"--\[(=*)\[.*?\]\1\]", "", text, flags=re.S))


class ExporterContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = schema_check.load_schema(SCHEMA_NAME)
        cls.valid = load_fixture("valid_core1.lua")["KitguideExporterDB"]

    def test_schema_uses_only_stdlib_keywords_and_is_closed(self):
        def walk(node):  # node is a (sub)schema
            for key, sub in node.items():
                self.assertIn(key, schema_check._SUPPORTED)
                if key in ("properties", "$defs"):
                    for child in sub.values():
                        walk(child)
                elif key in ("items", "additionalProperties") and isinstance(sub, dict):
                    walk(sub)
                elif key == "oneOf":
                    for child in sub:
                        walk(child)
        walk(self.schema)
        self.assertEqual(self.schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertIs(self.schema["additionalProperties"], False)
        self.assertIs(self.schema["$defs"]["addon"]["additionalProperties"], False)
        self.assertEqual(set(self.schema["required"]),
                         {"schema_version", "exported_at", "game_interface", "loaded_addons"})

    def test_valid_fixture_validates(self):
        parsed = load_fixture("valid_core1.lua")
        self.assertEqual(list(parsed), ["KitguideExporterDB"])
        self.assertEqual(stdlib_errors(self.valid, self.schema), [])
        self.assertEqual(contract_errors(self.valid, self.schema), [])
        try:
            import jsonschema  # type: ignore
        except ImportError:
            return  # the stdlib path above already ran; only the jsonschema comparison is skipped
        self.assertEqual(list(jsonschema.Draft202012Validator(self.schema).iter_errors(self.valid)), [])

    def test_pii_fixture_is_rejected(self):
        parsed = load_fixture("invalid_extra_pii.lua")
        self.assertEqual(list(parsed), ["KitguideExporterDB"])
        self.assertEqual(stdlib_errors(parsed["KitguideExporterDB"], self.schema), ["$: unexpected property 'player_name'"])

    def test_negatives_are_rejected(self):
        entry = ("loaded_addons", "KitguideExporter")  # (path to the dict, key, value or DROP)
        cases = [((), k, "x") for k in ("player_name", "guid", "realm", "path", "account")]
        cases += [((), k, DROP) for k in self.schema["required"]] + [(entry, k, DROP) for k in ("version", "loaded")]
        cases += [((), "schema_version", v) for v in (2, 0, "1", True)]
        cases += [((), "exported_at", v) for v in (0, -1, 1.5, "1795500600", True, None)]
        cases += [((), "game_interface", v) for v in (0, "11508", 1.5)]
        cases += [(entry, "loaded", v) for v in (1, "true", None)] + [(entry, "version", v) for v in ("v" * 129, 5)]
        cases += [(entry, "notes", "free text"), (("loaded_addons",), "X", "1.0"), ((), "loaded_addons", []),
                  ((), "loaded_addons", "x"), ((), None, ["not", "an", "object"])]
        cases += [(("loaded_addons",), k, {"version": "1.0", "loaded": True}) for k in (
            "../evil", "..", "a/b", "a\\b", "", "   ", "\t", ".", "k" * (MAX_KEY + 1), "a\nb", "a\x00b", "a\u2028b",
            "a\u2029b")]
        for path, key, value in cases:
            with self.subTest(path=path, key=key, value=value):
                doc = copy.deepcopy(self.valid)
                target = doc
                for part in path:
                    target = target[part]
                if key is None:
                    doc = value
                elif value is DROP:
                    del target[key]
                else:
                    target[key] = value
                self.assertTrue(contract_errors(doc, self.schema))

    def test_positive_keys_and_bounds(self):
        for key in ("ExampleBars", "Example Spaced", "a.b", "k" * MAX_KEY, "Exämple_1-2"):
            with self.subTest(key=key):
                doc = copy.deepcopy(self.valid)
                doc["loaded_addons"][key] = {"version": "v" * 128, "loaded": False}
                doc["exported_at"], doc["loaded_addons"]["KitguideExporter"]["version"] = 1, ""
                self.assertEqual(contract_errors(doc, self.schema), [])
        self.assertEqual(contract_errors({**self.valid, "loaded_addons": {}}, self.schema), [])
        self.assertTrue(all(key_problem(k) is None for k in self.valid["loaded_addons"]))

    def test_toc_is_account_wide(self):
        record = toc_reader.read_addon_folder(ADDON_DIR)
        self.assertEqual(record["status"], "ok")
        self.assertEqual((record["toc"]["file"], record["toc"]["selected_by"]),
                         ("KitguideExporter_Forever.toc", "forever"))
        fields = record["fields"]
        self.assertEqual(fields["saved_variables"], ["KitguideExporterDB"])
        self.assertEqual(fields["saved_variables_per_character"], [])
        self.assertEqual(fields["interface_by_flavor"], {"forever": [11508]})
        self.assertEqual(record["issues"], [])
        with open(os.path.join(ADDON_DIR, "KitguideExporter_Forever.toc"), encoding="utf-8") as fh:
            self.assertNotIn("PerCharacter", fh.read())

    def test_lua_static_safety_scan(self):
        code, hit = lua_code(), lambda name, text: re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text)
        self.assertTrue(hit("UnitName", "x = C.UnitName(u)") and not hit("UnitName", "UnitNameX"))  # whole ids
        for name in FORBIDDEN_API:
            with self.subTest(api=name):
                self.assertIsNone(hit(name, code))
        events = re.findall(r"RegisterEvent\(\s*\"([A-Z_]+)\"\s*\)", code)
        self.assertEqual(len(events), code.count("RegisterEvent"))  # every call takes a literal event
        self.assertEqual(sorted(events), sorted(ALLOWED_EVENTS))
        self.assertEqual(code.count("CreateFrame("), 1)
        self.assertIn('CreateFrame("Frame")', code)
        self.assertNotIn(":Show(", code)
        for api in COMPAT:
            with self.subTest(compat=api):
                self.assertRegex(code, rf"local {api} = \(C_AddOns and C_AddOns\.{api}\) or {api}\b")
        self.assertIn('tostring(GetAddOnMetadata(folder, "Version") or "")', code)
        self.assertRegex(code, r"loaded = \(loaded == true or loaded == 1\)")

    def test_lua_rebuilds_db_from_scratch(self):
        code = lua_code()
        writes = re.findall(r"KitguideExporterDB\s*(=|\[|\.)", code)
        self.assertEqual(writes, ["="])  # one fresh assignment; never indexed or merged into the old table
        body = re.search(r"KitguideExporterDB = \{(.*?)\n\s*\}", code, re.S).group(1)
        self.assertEqual(re.findall(r"(\w+)\s*=", body),
                         ["schema_version", "exported_at", "game_interface", "loaded_addons"])
        self.assertRegex(body, r"schema_version = 1,")
        self.assertRegex(body, r"exported_at = time\(\),")
        self.assertRegex(body, r"game_interface = select\(4, GetBuildInfo\(\)\),")
        self.assertIsNone(re.search(r"\b(_G|rawset|setglobal|hooksecurefunc)\b", code))  # no other globals touched

    def test_vendor_set_classifies_schema_once_digest_unchanged(self):
        with open(os.path.join(ROOT, "contract", "vendor-set.json"), encoding="utf-8") as fh:
            doc = json.load(fh)
        source = "contract/v1/" + SCHEMA_NAME[3:]
        self.assertEqual([n["source"] for n in doc["not_vendored"]].count(source), 1)
        self.assertNotIn(source, [f["source"] for f in doc["files"]])
        run = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "scripts", "contract_digest.py"), "check"],
                             capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()
