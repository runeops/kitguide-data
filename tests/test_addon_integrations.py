"""Addon integrations (--addons): six optional read-only sources, no GUIDs, tests use fixtures only."""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from _symlinks import needs_symlinks  # noqa: E402  (D-010: skip only where symlinks cannot be made)
from _winperm import deny_read  # noqa: E402  (chmod on POSIX, an icacls deny ACE on Windows)
from waypoint.addon_integrations import (
    DEFAULT_PLANNED, FORMAT, VERSION, build, dumps, is_retired, lines, load_doc,
    money, parse_char_key, pc_main, scrub, write,
)
import waypoint.addon_integrations as ai  # noqa: E402
from waypoint.cbor_lite import CborError, decode, encode
from waypoint.daily_snapshot import InputRefused
from waypoint.schema_check import SchemaError

DATE = "2026-11-25"
FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "addon_integrations")
ROSTER = (("Testa", "Shaman"), ("Testo", "Druid"))
PLANNED = {"testa-shaman": {"main": "elemental", "off_specs": ["restoration"], "label": "Elemental main + Restoration off-spec"}}
RETIRED = (("Testv", "Retired"),)


def _build(inp, **kw):
    return build(DATE, inp, roster=kw.pop("roster", ROSTER),
                 planned=kw.pop("planned", PLANNED),
                 retired=kw.pop("retired", RETIRED), **kw)


def by_slug(doc):
    return {c["slug"]: c for c in doc["characters"]}


class CborLite(unittest.TestCase):
    def test_roundtrip_types(self):
        values = [
            None, False, True, 0, 23, 24, 255, 256, 65535, 65536, 2 ** 32, -1, -24, -256,
            "", "hello", b"\x00\xff", [], [1, "a"], {"8170": {"m": 12345, "h": {"2520": 12345}}},
        ]
        for v in values:
            self.assertEqual(decode(encode(v)), v, v)

    def test_tag_unwrapped_and_indefinite(self):
        # tag 1 + unsigned 7  => 7
        self.assertEqual(decode(b"\xc1\x07"), 7)
        # indefinite array 1,2 break
        self.assertEqual(decode(b"\x9f\x01\x02\xff"), [1, 2])
        # indefinite map "a": 1 break
        self.assertEqual(decode(b"\xbf\x61a\x01\xff"), {"a": 1})

    def test_trailing_and_truncated(self):
        with self.assertRaises(CborError):
            decode(encode(1) + b"\x00")
        with self.assertRaises(CborError):
            decode(b"\x5a")  # 4-byte length, no payload

    def test_depth_and_unhashable_key_are_cbor_errors(self):
        # tag wrapping repeated past MAX_DEPTH
        deep = b"\xc1" * 40 + b"\x07"
        with self.assertRaises(CborError):
            decode(deep)
        # definite map of 1, array (unhashable) as key, int 1 as value: 0xa1 0x81 0x01 0x01
        with self.assertRaises(CborError):
            decode(b"\xa1\x81\x01\x01")


class Helpers(unittest.TestCase):
    def test_parse_char_key_and_retired(self):
        self.assertEqual(parse_char_key("Testa Shaman-"), ("Testa", "Shaman"))
        self.assertEqual(parse_char_key("-Testa Shaman"), ("Testa", "Shaman"))
        self.assertEqual(parse_char_key("Testa-Shaman"), ("Testa", "Shaman"))
        self.assertIsNone(parse_char_key("Testa Other Shaman"))
        self.assertTrue(is_retired("Arbrook", "Quillmere"))
        self.assertFalse(is_retired("Testa", "Shaman"))

    def test_box_local_addon_config_wins_over_the_committed_one(self):  # the real retired list stays box-only
        with tempfile.TemporaryDirectory() as d:
            local = os.path.join(d, "addon_integrations.local.json")
            with open(local, "w", encoding="utf-8") as fh:
                json.dump({"retired": [["Testv", "Localgone"]]}, fh)
            for path, want in ((os.path.join(d, "addon_integrations.json"), True), (os.path.join(d, "absent.json"), False)):
                with mock.patch.object(ai, "ADDON_CONFIG", path):
                    ai.load_addon_config()
                    self.assertEqual(is_retired("Testv", "Localgone"), want)
        ai.load_addon_config()

    def test_scrub_strips_guids_and_money_format(self):
        self.assertEqual(scrub("see Player-0000-00BAD001 here"), "see [id] here")
        self.assertEqual(money(12345), "1g 23s")  # copper dropped once gold is showing, same as gear_upgrades.money
        self.assertEqual(money(100), "1s")
        self.assertEqual(money(0), "0c")


class Build(unittest.TestCase):
    def setUp(self):
        self.doc = _build(FIX)

    def test_schema_and_status(self):
        dumps(self.doc)  # validates, drops private keys
        self.assertEqual((self.doc["format"], self.doc["schema_version"], self.doc["pc_status"]),
                         (FORMAT, VERSION, "ok"))
        self.assertEqual(self.doc["timezone"], "America/Chicago")
        self.assertEqual(self.doc["date"], DATE)

    def test_roster_only_retired_skipped_and_no_guids(self):
        slugs = [c["slug"] for c in self.doc["characters"]]
        self.assertEqual(slugs, ["testa-shaman", "testo-druid"])
        blob = json.dumps(self.doc) + "".join(w["text"] for w in self.doc["warnings"])
        self.assertNotIn("Player-", blob)
        self.assertNotIn("00BAD", blob)
        self.assertNotIn("Retired", blob)
        self.assertNotIn("7475", blob)  # Wayscribe gold must not be ingested
        self.assertNotIn("should-not-be-read", blob)
        self.assertNotIn("should-not-appear", blob)

    def test_flb_spec_wish_and_mismatch(self):
        a = by_slug(self.doc)["testa-shaman"]
        self.assertEqual(a["flb"]["status"], "ok")
        self.assertEqual(a["flb"]["spec"], "restoration")
        self.assertEqual([w["item_id"] for w in a["flb"]["wish"]], [8170, 4304])
        self.assertEqual(a["flb"]["wish"][1]["suffix"], "of the Bear")
        self.assertTrue(a["flb"]["mismatch"])
        self.assertEqual(a["flb"]["planned_main"], "elemental")
        self.assertEqual(a["flb"]["planned_off_specs"], ["restoration"])
        b = by_slug(self.doc)["testo-druid"]
        self.assertEqual(b["flb"]["status"], "missing")
        self.assertFalse(b["flb"]["mismatch"])

    def test_questie_counts(self):
        a, b = by_slug(self.doc)["testa-shaman"], by_slug(self.doc)["testo-druid"]
        self.assertEqual((a["questie"]["complete"], a["questie"]["journey"]), (3, 2))
        self.assertEqual(b["questie"]["complete"], 1)

    def test_wayscribe_legacy_and_mounts_skips_gear(self):
        a = by_slug(self.doc)["testa-shaman"]["wayscribe"]
        self.assertEqual(a, {"status": "ok", "legacy_done": 2, "mounts": 1})  # hadMount false excluded
        self.assertEqual(by_slug(self.doc)["testo-druid"]["wayscribe"]["legacy_done"], 1)

    def test_craftmans_merges_name_variants(self):
        a = by_slug(self.doc)["testa-shaman"]["craftmans"]
        self.assertEqual(a["status"], "ok")
        self.assertEqual(a["writs"], 2)
        self.assertEqual(a["standing"], {"name": "Friendly", "value": 75, "max": 6000, "next": "Honored"})
        self.assertEqual(a["diplomat"], 40)
        self.assertEqual(by_slug(self.doc)["testo-druid"]["craftmans"]["writs"], 0)

    def test_polestar_last_guide(self):
        a = by_slug(self.doc)["testa-shaman"]["polestar"]
        self.assertEqual(a["last_guide"], "forever/alliance/professions/leatherworking")
        self.assertEqual(a["started"], 3)

    def test_auctionator_pve_alliance_only(self):
        ah = self.doc["auctionator"]
        self.assertEqual(ah["status"], "ok")
        self.assertEqual(ah["realm"], "PvE Alliance")
        self.assertEqual(ah["history_days"], 21)
        self.assertEqual(ah["last_seen_ct"], "2026-11-25 00:00 CT")
        self.assertEqual(ah["prices"]["8170"]["last_min"], 12345)  # numeric key, not the suffix key
        self.assertEqual(ah["prices"]["4304"]["last_min"], 100)
        self.assertEqual(ah["prices"]["8170"]["last_seen_ct"], "2026-11-25 00:00 CT")
        self.assertNotIn("99", ah["prices"])  # Horde realm ignored


class Lines(unittest.TestCase):
    def setUp(self):
        import waypoint.addon_integrations as m
        self._db, self._tried = m._ITEMDB, m._ITEMDB_TRIED
        m._ITEMDB, m._ITEMDB_TRIED = None, True  # do not read the checkout item cache

    def tearDown(self):
        import waypoint.addon_integrations as m
        m._ITEMDB, m._ITEMDB_TRIED = self._db, self._tried

    def test_mismatch_wish_and_crosscheck(self):
        doc = _build(FIX)
        inv = {
            "characters": [{
                "slug": "testa-shaman",
                "places": {
                    "bags": {"status": "ok", "items": [{"item_id": 8170, "count": 40}]},
                    "bank": {"status": "ok", "items": [{"item_id": 8170, "count": 500}]},
                    "mail": {"status": "ok", "items": [{"item_id": 8170, "count": 20}]},
                },
            }]
        }
        prices = {"as_of": "2026-11-25T18:00:00Z", "prices": {"8170": {"min_unit": 20000}}}
        text = "\n".join(lines(doc, inv, prices))
        self.assertIn("Shaman:", text)
        self.assertIn("FLB Restoration", text)
        self.assertIn("planned Elemental main", text)
        self.assertIn("does not blend 30/0/21", text)
        self.assertIn("wish:", text)
        self.assertIn("40 bags", text)
        self.assertIn("500 bank", text)
        self.assertIn("20 mail", text)
        self.assertIn("2g", text)  # forever-ah 20000 copper
        self.assertIn("Auctionator", text)
        self.assertIn("Questie 3 complete, 2 journey", text)
        self.assertIn("2 Legacy done", text)
        self.assertIn("1 mount", text)
        self.assertIn("writs 2 held", text)
        self.assertIn("supply rep Friendly 75/6000 to Honored", text)  # CraftmansHelper's standing, not Favor
        self.assertIn("guide leatherworking", text)
        self.assertIn("Waypoint hybrid weights are estimates", text)
        self.assertNotIn("Player-", text)
        self.assertIn("21-day history", text)

    def test_auctionator_fallback_when_no_forever_ah(self):
        doc = _build(FIX)
        text = "\n".join(lines(doc, None, None))
        self.assertIn("Auctionator 1g 23s", text)
        self.assertIn("no forever-ah", text)

    def test_flb_match_mentions_estimate(self):
        doc = _build(FIX, planned={"testa-shaman": {"main": "restoration", "off_specs": [], "label": "Resto"}})
        text = "\n".join(lines(doc))
        self.assertIn("matches plan", text)
        self.assertIn("not a 30/0/21 blend", text)
        self.assertNotIn("planned Elemental", text)


class Inputs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def copy_tree(self, *account_files, chars=True):
        root = os.path.join(self.tmp, "acct")
        sv = os.path.join(root, "SavedVariables")
        os.makedirs(sv)
        for name in account_files:
            shutil.copy(os.path.join(FIX, "SavedVariables", name), sv)
        if chars:
            shutil.copytree(os.path.join(FIX, "91"), os.path.join(root, "91"))
        return root

    def test_offline_and_no_data(self):
        missing = _build(os.path.join(self.tmp, "missing"))
        self.assertEqual(missing["pc_status"], "offline")
        self.assertEqual(len(missing["characters"]), 2)
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(os.path.join(empty, "SavedVariables"))
        doc = _build(empty)
        self.assertEqual(doc["pc_status"], "no_data")
        self.assertEqual(doc["characters"][0]["flb"]["status"], "missing")

    def test_missing_source_is_a_note_not_a_failure(self):
        doc = _build(self.copy_tree("Questie.lua"), planned=PLANNED)
        dumps(doc)
        self.assertEqual(doc["pc_status"], "ok")
        self.assertEqual(by_slug(doc)["testa-shaman"]["questie"]["complete"], 3)
        self.assertEqual(by_slug(doc)["testa-shaman"]["flb"]["status"], "missing")
        self.assertEqual(doc["auctionator"]["status"], "missing")
        self.assertTrue(any("ForeverLevelingBiS" in (c["missing"].get("flb") or "") for c in doc["characters"]))

    def test_bad_auctionator_is_a_warning(self):
        root = self.copy_tree("Auctionator.lua")
        path = os.path.join(root, "SavedVariables", "Auctionator.lua")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write('AUCTIONATOR_PRICE_DATABASE = { ["__dbversion"] = 8, ["PvE Alliance"] = "not-cbor", }\n')
        doc = _build(root)
        dumps(doc)
        self.assertEqual(doc["auctionator"]["status"], "unreadable")
        self.assertIn("auctionator_unreadable", [w["code"] for w in doc["warnings"]])
        self.assertEqual(len(doc["characters"]), 2)  # report still built

    def test_no_pve_alliance_realm(self):
        root = self.copy_tree("Auctionator.lua")
        path = os.path.join(root, "SavedVariables", "Auctionator.lua")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write('AUCTIONATOR_PRICE_DATABASE = { ["__dbversion"] = 8, ["PvE Horde"] = {}, }\n')
        doc = _build(root)
        self.assertEqual(doc["auctionator"]["status"], "no_realm")

    def test_refuses_credential_paths(self):
        for bad in ("WTF/Config.wtf", "x/auth.json", "a/.codex/b"):
            with self.assertRaises(InputRefused):
                _build(os.path.join(self.tmp, bad))

    @needs_symlinks
    def test_symlinked_saved_variables_skipped(self):
        root = self.copy_tree("Questie.lua", chars=False)
        src = os.path.join(root, "SavedVariables", "Questie.lua")
        dst = os.path.join(root, "SavedVariables", "ForeverLevelingBiS.lua")
        os.symlink(src, dst)
        doc = _build(root)
        self.assertEqual(by_slug(doc)["testa-shaman"]["flb"]["status"], "missing")
        self.assertTrue(any(s["addon"] == "Questie" for s in doc["sources"]))
        self.assertFalse(any(s["addon"] == "ForeverLevelingBiS" for s in doc["sources"]))

    def test_errors_never_name_a_guid(self):
        root = self.copy_tree("ForeverLevelingBiS.lua", chars=False)
        path = os.path.join(root, "SavedVariables", "ForeverLevelingBiS.lua")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        # Break the file after a GUID-like synthetic id; warnings and errors must not echo it.
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n this is not lua Player-0000-00BAD001 {\n")
        doc = _build(root)
        blob = json.dumps(doc)
        self.assertNotIn("Player-", blob)
        self.assertNotIn("00BAD", blob)
        self.assertTrue(doc["warnings"])

    def test_duplicate_character_folders_keep_newest(self):
        root = self.copy_tree("Questie.lua")
        alt = os.path.join(root, "92", "Testa-Shaman", "SavedVariables")
        os.makedirs(alt)
        newer = os.path.join(alt, "Wayscribe.lua")
        with open(newer, "w", encoding="utf-8") as fh:
            fh.write('WayscribeCharDB = { ["state"] = { ["legacy"] = { ["done"] = { ["only"] = true } }, '
                     '["collections"] = { ["mounts"] = {} } } }\n')
        # Make it newer than the copy under 91/
        old = os.path.join(root, "91", "Testa-Shaman", "SavedVariables", "Wayscribe.lua")
        os.utime(old, (1_000_000, 1_000_000))
        os.utime(newer, (2_000_000, 2_000_000))
        doc = _build(root)
        self.assertEqual(by_slug(doc)["testa-shaman"]["wayscribe"]["legacy_done"], 1)
        self.assertIn("duplicate_character_folder", [w["code"] for w in doc["warnings"]])

    def test_unreadable_account_file_is_a_warning(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("running as a user that can read mode-0 files")
        root = self.copy_tree("Questie.lua", "ForeverLevelingBiS.lua", chars=False)
        path = os.path.join(root, "SavedVariables", "ForeverLevelingBiS.lua")
        # POSIX chmod 0; Windows a deny ACE (RD), where chmod cannot (and os.access ignores ACLs);
        # asserts open() is refused. Restored before tearDown removes the tree.
        restore = deny_read(self, path, posix_mode=0, posix_restore=0o644)
        try:
            doc = _build(root)
        finally:
            restore()
        self.assertEqual(by_slug(doc)["testa-shaman"]["questie"]["status"], "ok")
        self.assertTrue(any("flb" in w["code"] or "unreadable" in w["code"] for w in doc["warnings"]))

    def test_dense_questie_complete_is_counted(self):
        root = self.copy_tree("Questie.lua", chars=False)
        path = os.path.join(root, "SavedVariables", "Questie.lua")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("QuestieConfig = { [\"char\"] = { [\"Testa Shaman\"] = { "
                     "[\"complete\"] = { [1] = true, [2] = true }, "
                     "[\"journey\"] = { { [\"Event\"] = \"Quest\" }, { [\"Event\"] = \"Level\" } } } } }\n")
        doc = _build(root)
        self.assertEqual(by_slug(doc)["testa-shaman"]["questie"]["complete"], 2)
        self.assertEqual(by_slug(doc)["testa-shaman"]["questie"]["journey"], 2)

    def test_float_price_and_suffix_key_are_skipped_for_base(self):
        from waypoint.cbor_lite import encode
        root = self.copy_tree(chars=False)
        realm = {
            "8170": {"m": 0.5, "h": {"2520": 0.5}},
            "gr:4304:of the Bear": {"m": 50, "h": {"2520": 50}},
        }
        esc = "".join("\\%03d" % b for b in encode(realm))
        path = os.path.join(root, "SavedVariables", "Auctionator.lua")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("AUCTIONATOR_PRICE_DATABASE = { [\"__dbversion\"] = 8, "
                     f"[\"PvE Alliance\"] = \"{esc}\", }}\n")
        doc = _build(root)
        dumps(doc)
        # no usable plain-id prices
        self.assertEqual(doc["auctionator"]["prices"], {})

    @needs_symlinks
    def test_character_folder_symlink_is_skipped(self):
        root = self.copy_tree("Questie.lua", chars=True)
        real = os.path.join(root, "91", "Testa-Shaman")
        moved = os.path.join(self.tmp, "elsewhere")
        os.rename(real, moved)
        os.symlink(moved, real)
        doc = _build(root)
        self.assertEqual(by_slug(doc)["testa-shaman"]["wayscribe"]["status"], "missing")
        self.assertEqual(by_slug(doc)["testo-druid"]["wayscribe"]["status"], "ok")

    def test_offline_rerun_does_not_replace_ok_scan(self):
        out = os.path.join(self.tmp, "snaps")
        ok = _build(FIX)
        path, changed = write(ok, out)
        self.assertTrue(changed)
        offline = _build(os.path.join(self.tmp, "missing"))
        self.assertEqual(offline["pc_status"], "offline")
        path2, changed = write(offline, out)
        self.assertFalse(changed)
        self.assertEqual(path, path2)
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["pc_status"], "ok")


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_pc_json_round_trip_and_lines(self):
        doc = _build(FIX)
        path = os.path.join(self.tmp, "out.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(dumps(doc))
        loaded = load_doc(path, DATE)
        self.assertEqual(loaded["auctionator"]["items"], doc["auctionator"]["items"])
        out_dir = os.path.join(self.tmp, "snaps")
        p1, changed = write(doc, out_dir)
        self.assertTrue(changed)
        p2, changed = write(doc, out_dir)
        self.assertFalse(changed)
        self.assertEqual(p1, p2)
        with self.assertRaises(SchemaError):
            load_doc(path, "1999-01-01")

    def test_pc_main_stdout(self):
        roster = os.path.join(FIX, "tracked_characters.json")
        # pc_main uses load_characters from the file; planned comes from default config
        # so also point at our fixture roster which does not include Quillmere.
        buf = io.StringIO()
        err = io.StringIO()
        old_out, old_err = sys.stdout, sys.stderr
        try:
            sys.stdout, sys.stderr = buf, err
            code = pc_main(["--addons", "--date", DATE, "--input", FIX, "--tracked-characters", roster])
        finally:
            sys.stdout, sys.stderr = old_out, old_err
        self.assertEqual(code, 0, err.getvalue())
        doc = json.loads(buf.getvalue())
        self.assertEqual(doc["format"], FORMAT)
        self.assertEqual([c["slug"] for c in doc["characters"]], ["testa-shaman", "testo-druid"])
        self.assertNotIn("Player-", buf.getvalue())

    def test_pc_main_refuses_arbitrary_roster_name(self):
        other = os.path.join(self.tmp, "other.json")
        shutil.copy(os.path.join(FIX, "tracked_characters.json"), other)
        err = io.StringIO()
        old = sys.stderr
        try:
            sys.stderr = err
            code = pc_main(["--addons", "--date", DATE, "--input", FIX, "--tracked-characters", other])
        finally:
            sys.stderr = old
        self.assertEqual(code, 2)
        self.assertIn("FAILED", err.getvalue())
        self.assertNotIn("Player-", err.getvalue())


if __name__ == "__main__":
    unittest.main()
