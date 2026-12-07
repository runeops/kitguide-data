"""KGD-aca-standing-favor: daily snapshot v5, per character `supply_factions` (Azeroth Commerce Authority 2586,
Durotar Supply and Logistics 2587) and `favor` (Merchant's Favor, currency 3402).

Mastercraft's rep scan first (absolute v/lo/hi, rep.t), then a box-only --blizzard-dir API fallback that fills
only a null faction (value = raw, lo = raw - value, hi = lo + max, level_name = standing.name; the API tier is
never mapped through STANDINGS). Favor from SavedVariables/EllesmereUIBags_Alts.lua only (opened by exact name;
Syndicator.lua is never opened); every unknown is null with a reason, never 0; GUIDs never output.
Synthetic fixtures only (tests/fixtures/supply_factions, Player-0000-0000F00x). Stdlib only."""
import builtins, contextlib, io, json, os, shutil, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from waypoint import ah_writs, daily_snapshot as ds, day_diff, inventory, schema_check, sv_characters as svc  # noqa: E402
from waypoint.addon_integrations import lines  # noqa: E402
from _symlinks import require_symlinks  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "supply_factions")
SNAP_FIX = os.path.join(HERE, "fixtures", "daily_snapshot")
DATE, SV_MTIME, API_MTIME = "2026-11-23", 1795424940, 1795410000
SLUGS = ("fixa-ledger", "fixa-tallow", "fixa-quill", "fixa-moss")
NOFILE = "No SavedVariables/EllesmereUIBags_Alts.lua read (only EllesmereUIBags_Alts saves Merchant's Favor)."
NOTIN = "Not in EllesmereUIBags_Alts.lua (no entry with this saved full name, or its entry is unreadable)."
NOTSAVED = "not saved by EllesmereUI yet (log in on that character)"  # Lead 23:24 CT: exact, no period
TIME_NOTE = "EllesmereUI lastSeen: the character's last login time, not a currency scan time"
UNPARSED = "EllesmereUIBags_Alts.lua could not be parsed."
DIFFERENT = ("EllesmereUIBags_Alts and Mastercraft saved different characters with this name "
             "(deleted and recreated?): not used.")
NO_SCAN = "No reputation scan saved by Mastercraft for this character"
NOT_IN_SCAN = "Reputation scan saved, but {} ({}) is not in it (not discovered yet)"
ACA, DSL = "Azeroth Commerce Authority", "Durotar Supply and Logistics"


def entry(fid, name, level, value, lo, hi, source, t, basis):
    return {"faction_id": fid, "name": name, "level_name": level, "value": value, "lo": lo, "hi": hi,
            "source": source, "scanned_at": svc.ct_time(t), "time_basis": basis}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.inp = os.path.join(self.tmp, "acct")
        shutil.copytree(os.path.join(FIX, "SavedVariables"), os.path.join(self.inp, "SavedVariables"))
        self.reps = os.path.join(self.tmp, "reps")
        shutil.copytree(os.path.join(FIX, "blizzard_reps"), self.reps)
        for d, _, files in os.walk(self.tmp):
            for f in files:
                t = API_MTIME if f.endswith(".json") else SV_MTIME
                os.utime(os.path.join(d, f), (t, t))
        self.roster = os.path.join(FIX, "tracked_characters.json")
        self.hist = os.path.join(self.tmp, "hist")
        os.makedirs(self.hist)

    def build(self, reps=None, date=DATE, inp=None, hist=None):
        doc = ds.build(date, inp or self.inp, history_dir=hist, tracked_characters_path=self.roster, blizzard_dir=reps)
        return doc, {c["slug"]: c for c in doc["characters"]}

    def sv(self, name, text):
        with open(os.path.join(self.inp, "SavedVariables", name), "w", encoding="utf-8") as fh:
            fh.write(text)

    def eui_edit(self, old, new):
        path = os.path.join(self.inp, "SavedVariables", "EllesmereUIBags_Alts.lua")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn(old, text)
        self.sv("EllesmereUIBags_Alts.lua", text.replace(old, new))

    def main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            for key in ("WAYPOINT_AH_PRICES", "WAYPOINT_SNAPSHOT_DIR", "WAYPOINT_SV_DIR"):
                os.environ.pop(key, None)
            code = ds.main(list(args))
        return code, out.getvalue(), err.getvalue()


class ShapeAndSchema(Base):
    def test_v6_shape_and_schema(self):
        self.assertEqual((schema_check.DAILY_VERSION, schema_check.DAILY_SCHEMA), (6, "v6/daily-snapshot.schema.json"))
        doc, by = self.build(self.reps)
        self.assertEqual((doc["schema_version"], list(by)), (6, list(SLUGS)))
        schema_check.validate_or_raise(doc, "v6/daily-snapshot.schema.json")
        for c in by.values():
            self.assertEqual(sorted(c["supply_factions"]), ["2586", "2587"])
            self.assertIn("favor", c)
            self.assertNotIn("commerce_authority", c)
            self.assertNotIn("commerce_authority", c["missing"])
        self.assertEqual([s["addon"] for s in doc["sources"]], ["Mastercraft"])  # v4 meaning kept

    def test_schema_rejects_bad_shapes(self):
        doc = self.build(self.reps)[0]
        schema = schema_check.load_schema("v6/daily-snapshot.schema.json")
        self.assertEqual(schema_check.errors_for(doc, schema), [])
        for mutate in (lambda c: c["supply_factions"].pop("2587"),
                       lambda c: c["supply_factions"].__setitem__("2588", None),
                       lambda c: c["supply_factions"]["2586"].__setitem__("source", "Syndicator"),
                       lambda c: c["supply_factions"]["2586"].__setitem__("level_name", "Liked"),
                       lambda c: c["supply_factions"]["2586"].__setitem__("time_basis", "guess"),
                       lambda c: c["supply_factions"]["2586"].__setitem__("value", None),
                       lambda c: c["supply_factions"]["2586"].__setitem__("faction_id", 2587),  # fix2: key-bound id
                       lambda c: c["favor"].__setitem__("balance", -1),
                       lambda c: c["favor"].__setitem__("currency_id", 3010),
                       lambda c: c["favor"].__setitem__("source", "Syndicator"),
                       lambda c: c["favor"].__setitem__("time_basis", "last_seen_best_effort"),
                       lambda c: c["favor"].__setitem__("time_note", "lastSeen"),
                       lambda c: c["favor"].pop("time_note"),
                       lambda c: c.pop("favor"),
                       lambda c: c.__setitem__("commerce_authority", None)):
            d = json.loads(json.dumps(doc))
            mutate(d["characters"][0])
            self.assertNotEqual(schema_check.errors_for(d, schema), [], mutate)


class Standing(Base):
    def test_mastercraft_both_ids_absolute_with_scan_time(self):
        by = self.build()[1]
        self.assertEqual(by["fixa-ledger"]["supply_factions"]["2586"],
                         entry(2586, ACA, "Friendly", 4400, 3000, 9000, "Mastercraft", 1795401000, "scan"))
        self.assertEqual(by["fixa-tallow"]["supply_factions"]["2587"],
                         entry(2587, DSL, "Neutral", 1200, 0, 3000, "Mastercraft", 1795400400, "scan"))
        self.assertEqual(by["fixa-ledger"]["missing"]["supply_factions.2587"], NOT_IN_SCAN.format(DSL, 2587) + ".")
        self.assertEqual(by["fixa-moss"]["missing"]["supply_factions.2586"], NO_SCAN + ".")
        for slug, fid in (("fixa-ledger", "2587"), ("fixa-tallow", "2586"), ("fixa-quill", "2586"), ("fixa-moss", "2587")):
            self.assertIsNone(by[slug]["supply_factions"][fid])

    def test_non_int_id_row_is_skipped(self):  # fix2: a table-valued (unhashable) or float id never aborts
        with open(os.path.join(FIX, "SavedVariables", "Mastercraft.lua"), encoding="utf-8") as fh:  # build, then edit
            before, _ = self.build()[1], self.sv("Mastercraft.lua", fh.read().replace('["f"] = {', '["f"] = {{["id"] = {2586}}, {["id"] = 2586.0, ["s"] = 9},', 1))
        self.assertEqual(self.build()[1], before)

    def test_api_mapping_never_uses_tier(self):
        row = {"faction": {"name": ACA, "id": 2586},
               "standing": {"raw": 4400, "value": 1400, "max": 6000, "tier": 4, "name": "Friendly"}}
        want = entry(2586, ACA, "Friendly", 4400, 3000, 9000, "Blizzard API", API_MTIME, "file_mtime")
        self.assertEqual(svc.api_supply_faction({"reputations": [row]}, 2586, API_MTIME), want)
        row["standing"]["tier"] = 5  # STANDINGS[5] is Friendly, [4] Neutral: the tier is never read
        self.assertEqual(svc.api_supply_faction({"reputations": [row]}, 2586, API_MTIME), want)
        self.assertIsNone(svc.api_supply_faction({"reputations": [row]}, 2587, API_MTIME))
        for key, bad in (("raw", "4400"), ("value", None), ("max", 6000.5), ("name", "Liked")):
            broken = json.loads(json.dumps(row))
            broken["standing"][key] = bad
            self.assertIsNone(svc.api_supply_faction({"reputations": [broken]}, 2586, API_MTIME), key)
        for doc in ({}, {"reputations": None}, {"reputations": ["x", None]}, []):
            self.assertIsNone(svc.api_supply_faction(doc, 2586, API_MTIME))

    def test_mastercraft_first_api_fills_only_null(self):
        doc, by = self.build(self.reps)
        sf = {s: by[s]["supply_factions"] for s in SLUGS}
        self.assertEqual(sf["fixa-ledger"]["2586"]["source"], "Mastercraft")  # the API file says Honored 9500
        self.assertEqual(sf["fixa-ledger"]["2586"]["value"], 4400)
        self.assertEqual(sf["fixa-ledger"]["2587"],
                         entry(2587, DSL, "Neutral", 100, 0, 3000, "Blizzard API", API_MTIME, "file_mtime"))
        self.assertEqual(sf["fixa-quill"]["2586"],
                         entry(2586, ACA, "Friendly", 4400, 3000, 9000, "Blizzard API", API_MTIME, "file_mtime"))
        self.assertNotIn("supply_factions.2586", by["fixa-quill"]["missing"])
        self.assertIsNone(sf["fixa-quill"]["2587"])  # raw "4400" is not an int: skipped, never guessed
        self.assertEqual(by["fixa-quill"]["missing"]["supply_factions.2587"],
                         NOT_IN_SCAN.format(DSL, 2587) + "; not usable in the Blizzard API reputations file.")
        self.assertEqual(by["fixa-moss"]["missing"]["supply_factions.2586"],
                         NO_SCAN + "; no Blizzard API reputations file.")
        self.assertIsNone(sf["fixa-tallow"]["2586"])  # malformed file: a warning, left null
        self.assertEqual(by["fixa-tallow"]["missing"]["supply_factions.2586"], NOT_IN_SCAN.format(ACA, 2586) + ".")
        warn = [w for w in doc["warnings"] if w["code"] == "blizzard_reputations_unreadable"]
        self.assertEqual(len(warn), 1)
        self.assertIn("fixa-tallow", warn[0]["text"])
        self.assertEqual(sv_errors := svc.check_missing_reasons(doc["characters"]), [], sv_errors)

    def test_json_in_the_wrong_shape_is_a_warning(self):  # fix1: parses, but is not {"reputations": [...]}
        for bad in ({"reputations": {}}, {"reputations": None}, {}, [], "x"):
            with open(os.path.join(self.reps, "fixa-tallow", "reputations.json"), "w", encoding="utf-8") as fh:
                json.dump(bad, fh)
            doc, by = self.build(self.reps)
            warn = [w["section"] for w in doc["warnings"] if w["code"] == "blizzard_reputations_unreadable"]
            self.assertEqual(warn, ["characters"], bad)
            self.assertIsNone(by["fixa-tallow"]["supply_factions"]["2586"])
            self.assertEqual(by["fixa-tallow"]["missing"]["supply_factions.2586"], NOT_IN_SCAN.format(ACA, 2586) + ".")

    def test_missing_blizzard_dir_exits_2(self):
        code, out, err = self.main("--date", DATE, "--input", self.inp, "--tracked-characters", self.roster,
                                   "--history", self.hist, "--blizzard-dir", os.path.join(self.tmp, "nope"), "--stdout")
        self.assertEqual((code, out, len(err.splitlines())), (2, "", 1), err)
        self.assertNotIn(self.tmp, err)


class Favor(Base):
    def test_favor_and_each_null_reason(self):
        by = self.build()[1]
        self.assertEqual(by["fixa-ledger"]["favor"], {"currency_id": 3402, "balance": 75, "source": "EllesmereUIBags_Alts",
                                                      "scanned_at": svc.ct_time(1795400000),
                                                      "time_basis": "last_login", "time_note": TIME_NOTE})
        self.assertNotIn("favor", by["fixa-ledger"]["missing"])
        reasons = {s: by[s]["missing"].get("favor") for s in SLUGS[1:]}
        self.assertEqual(reasons, {"fixa-tallow": NOTSAVED, "fixa-quill": NOTSAVED, "fixa-moss": NOTIN})
        for s in SLUGS[1:]:
            self.assertIsNone(by[s]["favor"])  # unknown: never 0
        os.remove(os.path.join(self.inp, "SavedVariables", "EllesmereUIBags_Alts.lua"))
        by = self.build()[1]
        self.assertEqual({(c["favor"], c["missing"]["favor"]) for c in by.values()}, {(None, NOFILE)})
        self.assertEqual(len({NOFILE, NOTIN, NOTSAVED, UNPARSED, DIFFERENT}), 5)

    def test_saved_zero_is_zero_and_bad_value_is_null(self):
        self.eui_edit("[3402] = 75", "[3402] = 0")
        self.assertEqual(self.build()[1]["fixa-ledger"]["favor"]["balance"], 0)  # read as saved
        self.eui_edit("[3402] = 0", '[3402] = "lots"')
        c = self.build()[1]["fixa-ledger"]
        self.assertIsNone(c["favor"])
        self.assertIn("3402", c["missing"]["favor"])

    def test_favor_never_needs_the_bag_parse(self):  # fix1: a bad bag item or lastSeen costs no Favor
        self.eui_edit('"Fixa Ledger",', '"Fixa Ledger", ["bags"] = { [0] = { ["items"] = "1:junk" } },')
        w, eui = [], ds.parse_file(os.path.join(self.inp, "SavedVariables", "EllesmereUIBags_Alts.lua"))
        self.assertNotIn("Fixa Ledger", inventory.ellesmere_chars(eui, None, w))  # inventory: skipped as before
        self.assertEqual([x["code"] for x in w], ["crosscheck_entry_skipped"])
        f = self.build()[1]["fixa-ledger"]["favor"]
        self.assertEqual((f["balance"], f["scanned_at"]), (75, svc.ct_time(1795400000)))
        for old, new in (("= 1795400000,", '= "soon",'), ('["lastSeen"] = "soon",', "")):  # unusable, then absent
            self.eui_edit(old, new)
            f = self.build()[1]["fixa-ledger"]["favor"]
            self.assertEqual((f["balance"], f["scanned_at"], f["time_basis"]), (75, None, "last_login"), new)

    def test_unparsable_file_and_other_character(self):
        self.eui_edit('["Player-0000-0000F001"]', '["Player-0000-0000F009"]')  # same name, another GUID
        by = self.build()[1]
        self.assertEqual((by["fixa-ledger"]["favor"], by["fixa-ledger"]["missing"]["favor"]), (None, DIFFERENT))
        self.sv("EllesmereUIBags_Alts.lua", 'EllesmereUIBagsAltsDB = { ["chars"] = { ["Player-0000-0000F001"] = ')
        doc, by = self.build()
        self.assertEqual(doc["pc_status"], "ok")
        self.assertEqual({c["missing"]["favor"] for c in by.values()}, {UNPARSED})

    def test_ellesmere_alone_is_no_data(self):
        os.remove(os.path.join(self.inp, "SavedVariables", "Mastercraft.lua"))
        doc = self.build()[0]
        self.assertEqual((doc["pc_status"], doc["characters"]), ("no_data", []))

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
            by = self.build(self.reps)[1]
        self.assertTrue(any(p.endswith("EllesmereUIBags_Alts.lua") for p in seen))
        self.assertFalse([p for p in seen if "Syndicator" in p])
        self.assertNotIn(999, [(c["favor"] or {}).get("balance") for c in by.values()])


class Privacy(Base):
    def test_guid_never_in_output_or_stderr(self):
        self.eui_edit('["Player-0000-0000F001"]', '["Player-0000-0000F009"]')
        code, out, err = self.main("--date", DATE, "--input", self.inp, "--tracked-characters", self.roster,
                                   "--history", self.hist, "--blizzard-dir", self.reps, "--stdout")
        self.assertEqual(code, 0, err)
        for text in (out, err):
            self.assertNotIn("Player-", text)
            self.assertNotIn(self.tmp, text)

    def refused(self, reps):
        code, out, err = self.main("--date", DATE, "--input", self.inp, "--tracked-characters", self.roster,
                                   "--history", self.hist, "--blizzard-dir", reps, "--stdout")
        self.assertEqual((code, out, len(err.splitlines())), (2, "", 1), err)
        self.assertTrue(err.startswith("daily_snapshot: FAILED, nothing written: refusing --blizzard-dir: "
                                       "CREDENTIAL_PATH_DENIED: "), err)
        for name in (self.tmp, "xTokenReps", ".codex", "repslink", "reputations.json", "fixa-quill"):
            self.assertNotIn(name, err)

    def test_denied_blizzard_dir_and_file_refuse(self):
        named = os.path.join(self.tmp, "xTokenReps")
        shutil.copytree(self.reps, named)
        self.refused(named)
        require_symlinks(self)
        vault = os.path.join(self.tmp, ".codex")
        shutil.copytree(self.reps, os.path.join(vault, "reps"))
        os.symlink(os.path.join(vault, "reps"), os.path.join(self.tmp, "repslink"), target_is_directory=True)
        self.refused(os.path.join(self.tmp, "repslink"))
        quill = os.path.join(self.reps, "fixa-quill", "reputations.json")
        os.remove(quill)
        os.symlink(os.path.join(vault, "reps", "fixa-quill", "reputations.json"), quill)
        self.refused(self.reps)


class PcJson(Base):
    def test_v5_pc_json_gets_the_api_fallback(self):
        pc = os.path.join(self.tmp, "pc.json")
        with open(pc, "w", encoding="utf-8") as fh:
            fh.write(ds.dumps(self.build()[0]))
        code, out, err = self.main("--date", DATE, "--pc-json", pc, "--history", self.hist,
                                   "--blizzard-dir", self.reps, "--stdout")
        self.assertEqual(code, 0, err)
        by = {c["slug"]: c for c in json.loads(out)["characters"]}
        self.assertEqual(by["fixa-quill"]["supply_factions"]["2586"]["source"], "Blizzard API")
        self.assertEqual(by["fixa-ledger"]["favor"]["balance"], 75)

    def test_v4_pc_json_exits_2_naming_both(self):
        code, out, err = self.main("--date", "2026-11-21", "--pc-json",
                                   os.path.join(SNAP_FIX, "prev_snapshots", "2026-11-21.json"), "--history", self.hist,
                                   "--stdout")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("is schema_version 4; this build reads schema_version 6", err)


class DayDiff(Base):
    def test_v5_against_v5(self):
        prev = self.build(self.reps, date="2026-11-22")[0]
        led = next(c for c in prev["characters"] if c["slug"] == "fixa-ledger")
        led["supply_factions"]["2586"]["value"] = 4200
        led["favor"]["balance"] = 70
        ds.write(prev, self.hist)
        doc, _ = self.build(self.reps, hist=self.hist)
        self.assertEqual(doc["day_diff"]["status"], "ok")
        rows = {r["slug"]: r for r in doc["day_diff"]["characters"]}
        led = rows["fixa-ledger"]
        self.assertEqual(led["supply_factions"], {"2586": {"level_name": {"from": "Friendly", "to": "Friendly"},
                                                           "value": {"from": 4200, "to": 4400, "delta": 200}},
                                                  "2587": None})
        self.assertEqual((led["favor"], led["changed"]), ({"from": 70, "to": 75, "delta": 5}, True))
        self.assertEqual(rows["fixa-tallow"]["supply_factions"], {"2586": None, "2587": None})
        self.assertFalse(rows["fixa-tallow"]["changed"])
        self.assertIn("favor", rows["fixa-tallow"]["not_compared"])
        self.assertTrue({"supply_factions.2586", "supply_factions.2587", "favor"} <= set(rows["fixa-moss"]["not_compared"]))

    def test_v5_against_v4_is_not_compared(self):
        with open(os.path.join(SNAP_FIX, "prev_snapshots", "2026-11-21.json"), encoding="utf-8") as fh:
            v4 = json.load(fh)
        self.assertEqual(v4["schema_version"], 4)
        v4["date"], v4["characters"][0]["slug"] = "2026-11-22", "fixa-ledger"
        with open(os.path.join(self.hist, "2026-11-22.json"), "w", encoding="utf-8") as fh:
            json.dump(v4, fh)
        doc, _ = self.build(self.reps, hist=self.hist)
        row = next(r for r in doc["day_diff"]["characters"] if r["slug"] == "fixa-ledger")
        self.assertTrue({"supply_factions.2586", "supply_factions.2587", "favor"} <= set(row["not_compared"]))
        self.assertEqual((row["supply_factions"], row["favor"]), ({"2586": None, "2587": None}, None))
        self.assertNotIn("commerce_authority", row)
        row = day_diff.diff_character(v4["characters"][0], doc["characters"][0])
        self.assertTrue({"supply_factions.2586", "supply_factions.2587", "favor"} <= set(row["not_compared"]))


class Consumers(unittest.TestCase):
    def test_ah_writs_plans_from_the_side_faction(self):
        def rep(level, value, hi):
            return {"faction_id": 0, "name": "x", "level_name": level, "value": value, "lo": 0, "hi": hi,
                    "source": "Mastercraft", "scanned_at": None, "time_basis": "unknown"}
        chars = [
            {"slug": "a-ally", "faction": "Alliance", "supply_factions": {"2586": rep("Friendly", 4400, 9000),
                                                                         "2587": rep("Neutral", 0, 3000)}},
            {"slug": "b-horde", "faction": "Horde", "supply_factions": {"2586": rep("Neutral", 0, 3000),
                                                                       "2587": rep("Neutral", 1200, 3000)}},
            {"slug": "c-exalted", "faction": "Alliance", "supply_factions": {"2586": rep("Exalted", 42000, 42999),
                                                                            "2587": None}},
            {"slug": "d-unknown", "faction": None, "supply_factions": {"2586": rep("Neutral", 0, 3000), "2587": None}},
            {"slug": "e-horde-null", "faction": "Horde", "supply_factions": {"2586": rep("Neutral", 0, 3000),
                                                                            "2587": None}},
        ]
        path = os.path.join(SNAP_FIX, "prices", "us-111-2026-11-23.json")
        with open(path, "rb") as fh:
            raw = fh.read()
        plans = ah_writs.build(json.loads(raw), raw, DATE, chars)["to_next_standing"]
        self.assertEqual({p["slug"]: (p["standing"], p["to_next"]) for p in plans},
                         {"a-ally": ("Friendly", 4600), "b-horde": ("Neutral", 1800)})

    def test_summarize_keeps_faction_id_and_raw(self):
        import importlib.util, types
        stub = types.ModuleType("requests")  # summarize is pure; bare python3.12 has no requests
        stub.Session, stub.RequestException = object, Exception
        spec = importlib.util.spec_from_file_location("bp_sf", os.path.join(ROOT, "scripts", "blizzard_pull.py"))
        bp = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {"requests": stub}):
            spec.loader.exec_module(bp)
        row = {"faction": {"name": ACA, "id": 2586},
               "standing": {"raw": 4400, "value": 1400, "max": 6000, "tier": 4, "name": "Friendly"}}
        out = bp.summarize({"reputations": {"reputations": [row]}}, {})["reputations"]
        self.assertEqual(out, [{"name": ACA, "id": 2586, "standing": "Friendly", "raw": 4400, "value": 1400, "max": 6000}])

    def test_craftmans_standing_is_not_labelled_merchants_favor(self):
        doc = {"characters": [{"surname": "Shaman", "craftmans": {"status": "ok", "writs": 2, "standing": {
            "name": "Friendly", "value": 1400, "max": 6000, "next": "Honored"}}}]}
        text = "\n".join(lines(doc))
        self.assertIn("writs 2 held, supply rep Friendly 1400/6000 to Honored", text)
        self.assertNotIn("Merchant's Favor", text)


if __name__ == "__main__":
    unittest.main()
