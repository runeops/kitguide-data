"""D-022 slice 1: the KitguideExporterDB schema (stdlib validator, jsonschema when installed; the folder rule is
the schema's own pattern), the read-only addon (scanned as text, its folder and version rules replayed) and fixtures."""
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
MAX_LEN = 128
ALLOWED_EVENTS = {"PLAYER_ENTERING_WORLD", "PLAYER_LOGOUT"}
FORBIDDEN_API = (
    "CastSpell", "CastSpellByName", "UseAction", "RunMacro", "RunMacroText", "SendChatMessage",
    "SendAddonMessage", "C_ChatInfo", "C_GuildInfo", "GuildRoster", "UnitName", "UnitGUID", "GetRealmName",
    "GetNormalizedRealmName", "ReloadUI", "InviteUnit", "TargetUnit", "MoveForwardStart", "JumpOrAscendStart",
    "SlashCmdList", "loadstring", "setfenv", "C_Timer", "print", "DEFAULT_CHAT_FRAME", "UnitFullName",
    "BNGetInfo", "GetCVar", "SetCVar", "RunScript")
COMPAT = ("GetNumAddOns", "GetAddOnInfo", "IsAddOnLoaded", "GetAddOnMetadata")
DROP = object()


def stdlib_errors(doc, schema):
    errors = []
    schema_check._check(schema, schema, doc, "$", errors)
    return errors


def contract_errors(doc, schema):
    """Every refusal: the stdlib validator plus errors_for (jsonschema when installed)."""
    return stdlib_errors(doc, schema) + schema_check.errors_for(doc, schema)


def lua_bytes_re(lit):
    """A Lua pattern literal as a Python bytes regex: % and \\ddd escapes, '$' is the true end."""
    lit = re.sub(r"\\(\d{1,3})", lambda m: "\\x%02x" % int(m.group(1)), lit.replace("%", "\\"))
    return re.compile(lit.replace("$", r"\Z").encode())


def lua_folder_ok(name):
    """folderOk() from KitguideExporter.lua replayed on UTF-8 bytes with its own pattern literals."""
    code = lua_code()
    pats = [lua_bytes_re(p) for p in re.findall(r'folder:find\("([^"]+)"\)', code)]
    assert len(pats) == 2 and 'not folder:find("..", 1, true)' in code and "#folder <= MAX_LEN" in code
    raw = name.encode("utf-8") if isinstance(name, str) else None
    return raw is not None and len(raw) <= MAX_LEN and b".." not in raw and all(p.search(raw) for p in pats)


def lua_clamp(raw):
    """clampVersion() from KitguideExporter.lua replayed on bytes with its own sub length and gsub pattern."""
    code = lua_code()
    assert "string.sub(version, 1, MAX_LEN)" in code and f"local MAX_LEN = {MAX_LEN}" in code
    pat = lua_bytes_re(re.search(r':gsub\("([^"]+)", ""\)', code).group(1))
    return raw if len(raw) <= MAX_LEN else pat.sub(b"", raw[:MAX_LEN], count=1)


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
        self.assertEqual(self.schema["$defs"]["addon"]["required"], ["folder", "version", "loaded"])
        self.assertEqual(self.schema["properties"]["loaded_addons"]["type"], "array")
        self.assertEqual(self.schema["required"], ["schema_version", "exported_at", "game_interface", "loaded_addons"])

    def test_valid_fixture_validates(self):
        self.assertEqual(list(load_fixture("valid_core1.lua")), ["KitguideExporterDB"])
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
        entry, entry_keys = ("loaded_addons", 0), ("folder", "version", "loaded")  # (container path, key, value|DROP)
        cases = [((), k, "x") for k in ("player_name", "guid", "realm", "path", "account")]
        cases += [((), k, DROP) for k in self.schema["required"]] + [(entry, k, DROP) for k in entry_keys]
        cases += [((), "schema_version", v) for v in (2, 0, "1", True)]
        cases += [((), "exported_at", v) for v in (0, -1, 1.5, "1795500600", True, None)]
        cases += [((), "game_interface", v) for v in (0, "11508", 1.5)]
        cases += [(entry, "loaded", v) for v in (1, "true", None)] + [(entry, "version", v) for v in ("v" * 129, 5)]
        cases += [(entry, "notes", "free text"), (entry, "player_name", "x"), (("loaded_addons",), 0, "1.0"),
                  ((), "loaded_addons", []), ((), "loaded_addons", {}), ((), "loaded_addons", "x"),
                  ((), "loaded_addons", {"Example": {"version": "1.0", "loaded": True}}),  # the old map shape
                  ((), None, ["not", "an", "object"])]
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

    def test_folder_rule_schema_and_lua_agree(self):
        """The whole folder-name class: the schema pattern refuses it and the addon never exports it."""
        rows = [(n, False) for n in (
            "../evil", "..", "a..b", "a/b", "a\\b", "/abs", "", " ", "   ", "\t", ".", ".hidden", "a.", " a", "a ",
            "a\nb", "Example\n", "a\rb", "a\x00b", "a\x7fb", "a\u2028b", "a\u2029b", "a\u00a0", "k" * (MAX_LEN + 1),
            "Ex\u00e4mple", "a:b", "C:x", "a*b", 5, None, True)]
        rows += [(n, True) for n in ("a", "_", "!", "KitguideExporter", "!ExampleFirst", "Example Spaced", "a.b",
                                     "a.b.c", "A  B", "Example_1-2", "k" * MAX_LEN, "-x-")]
        for name, ok in rows:
            with self.subTest(folder=name):
                doc = copy.deepcopy(self.valid)
                doc["loaded_addons"][0]["folder"] = name
                self.assertEqual(stdlib_errors(doc, self.schema) == [], ok)
                self.assertEqual(schema_check.errors_for(doc, self.schema) == [], ok)
                self.assertEqual(lua_folder_ok(name), ok)  # a folder the addon writes always validates
        self.assertTrue(all(lua_folder_ok(e["folder"]) for e in self.valid["loaded_addons"]))

    def test_version_clamp_always_validates(self):
        """The whole version-length class: whatever Version a TOC carries, the clamped value validates."""
        for raw in ("", "0.1.0", "v" * 127, "v" * MAX_LEN, "v" * (MAX_LEN + 1), "v" * 5000, "\u00e9" * 64,
                    "\u00e9" * 65, "a" + "\u00e9" * 64, "\u20ac" * 43, "v" * 127 + "\u20ac", "\U0001f600" * 33,
                    "v" * 126 + "\U0001f600"):
            with self.subTest(length=len(raw.encode("utf-8")), head=raw[:2]):
                out = lua_clamp(data := raw.encode("utf-8"))
                text = out.decode("utf-8")  # never cut inside a UTF-8 sequence (lua_sv decodes strictly)
                self.assertTrue(data.startswith(out) and len(out) <= MAX_LEN)
                self.assertEqual(out == data, len(data) <= MAX_LEN)
                self.assertGreaterEqual(len(out), min(len(data), MAX_LEN - 4))  # drops at most one character
                doc = copy.deepcopy(self.valid)
                doc["loaded_addons"][0]["version"] = text
                self.assertEqual(contract_errors(doc, self.schema), [])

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
        self.assertIn('clampVersion(tostring(GetAddOnMetadata(folder, "Version") or ""))', code)
        self.assertIn("if folderOk(folder) then", code)
        self.assertIn("addons[#addons + 1] = {\n        folder = folder,", code)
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
