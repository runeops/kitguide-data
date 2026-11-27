"""T-011: source-health and client-build tripwire (box only).

Synthetic fixtures only (tests/fixtures/source_health): Addonwell changes files in
the real shape (created + entries id/name/from_version/to_version, extra url/notes
ignored), the PC digest printed by scripts/pc/source-health-collect.ps1, a trimmed
Warcraft Forever manifest, and v3 daily snapshots / v1 addon reports generated from
other synthetic fixtures (regen.sh). Temp dirs only; no network, no waypoint.db.
"""
import copy, hashlib, io, json, os, re, shutil, sys, tempfile, unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from waypoint import source_health as sh  # noqa: E402
from waypoint.schema_check import validate_or_raise  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "source_health")
CHANGES = os.path.join(FIX, "changes")
PC = os.path.join(FIX, "pc-2026-11-27.json")
MANIFEST = os.path.join(FIX, "manifest.json")
SNAPS = os.path.join(FIX, "daily")  # not "snapshots/": .gitignore drops that name
ADDONS = os.path.join(FIX, "addons-2026-11-27.json")
ROSTER = os.path.join(FIX, "tracked_characters.json")
PS1 = os.path.join(ROOT, "scripts", "pc", "source-health-collect.ps1")
SCHEMA = "v1/source-health.schema.json"


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def dump(path, doc):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="t011-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # A temp repo root holding the pinned-build files the default config names.
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(self.repo, "config"))
        os.makedirs(os.path.join(self.repo, "data", "gear"))
        self.pin("1.60.1.71091", "1.60.1.71091")

    def pin(self, gear, items):
        dump(os.path.join(self.repo, "config", "gear.json"), {"client_build": gear, "other": 1})
        dump(os.path.join(self.repo, "data", "gear", "items-forever.json"), {"build": items, "items": {}})

    def path(self, name, doc):
        p = os.path.join(self.tmp, name)
        dump(p, doc)
        return p

    def run_cli(self, *args, date="2026-11-27", roster=True, repo=True):
        argv = ["--date", date, *args]
        if roster:
            argv += ["--tracked-characters", ROSTER]
        if repo:
            argv += ["--repo-root", self.repo]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = sh.main(argv)
        return code, out.getvalue(), err.getvalue()

    def ok(self, *args, **kw):
        code, out, err = self.run_cli(*args, **kw)
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        validate_or_raise(doc, SCHEMA)
        return doc

    def refused(self, *args, **kw):
        code, out, err = self.run_cli(*args, **kw)
        self.assertEqual(code, 2, err)
        self.assertEqual(out, "")  # nothing partial or invented on stdout
        self.assertNotIn("Traceback", err)
        return err

    @staticmethod
    def parser(doc, addon):
        return next(p for p in doc["parsers"] if p["addon"] == addon)

    @staticmethod
    def codes(doc, level=None):
        return [h["code"] for h in doc["headline"] if level is None or h["level"] == level]

    def copy_changes(self):
        d = os.path.join(self.tmp, "changes")
        shutil.copytree(CHANGES, d)
        return d


class AddonUpdateWatch(Base):
    def test_changes_dir_marks_updated_parser_unverified(self):
        doc = self.ok("--changes-dir", CHANGES)
        ch = self.parser(doc, "CraftmansHelper")
        self.assertEqual(ch["status"], "unverified_after_update")
        self.assertEqual((ch["verified_version"], ch["from_version"], ch["to_version"]), ("1.11.1", "1.11.1", "1.14.0"))
        self.assertEqual(ch["changed_ct"], "2026-11-26 13:54 CT")
        self.assertEqual(ch["version_source"], "addonwell")
        warn = [h for h in doc["headline"] if h["code"] == "parser_unverified_after_update"]
        self.assertEqual(len(warn), 1)
        self.assertEqual(warn[0]["level"], "warn")
        self.assertIn("CraftmansHelper 1.11.1 → 1.14.0", warn[0]["text"])
        self.assertIn("unverified", warn[0]["text"])

    def test_latest_change_wins_and_matching_version_is_verified(self):
        doc = self.ok("--changes-dir", CHANGES)
        mc = self.parser(doc, "Mastercraft")  # v2.1.1 on Nov 23, then v2.1.3 on Nov 26
        self.assertEqual((mc["status"], mc["to_version"]), ("verified", "v2.1.3"))
        self.assertEqual(self.parser(doc, "Polestar")["status"], "verified")  # "Polestar Guides" in Addonwell
        self.assertEqual(self.parser(doc, "EllesmereUI")["status"], "verified")

    def test_never_verified_parser(self):
        doc = self.ok("--changes-dir", CHANGES)
        au = self.parser(doc, "Auctionator")
        self.assertEqual((au["status"], au["verified_version"], au["to_version"]), ("never_verified", None, "354"))
        self.assertIn("parser_never_verified", self.codes(doc, "info"))

    def test_order_is_by_created_not_file_name(self):
        d = self.copy_changes()
        dump(os.path.join(d, "aaa-first.json"), {"created": "2026-11-27T12:00:00+00:00", "entries": [
            {"id": None, "name": "Mastercraft", "from_version": "v2.1.3", "to_version": "v2.2.0"}]})
        dump(os.path.join(d, "zzz-old.json"), {"created": "2026-11-01T12:00:00+00:00", "entries": [
            {"name": "Mastercraft", "from_version": "v1.0", "to_version": "v2.1.3"}]})
        mc = self.parser(self.ok("--changes-dir", d), "Mastercraft")
        self.assertEqual((mc["status"], mc["from_version"], mc["to_version"]), ("unverified_after_update", "v2.1.3", "v2.2.0"))
        self.assertEqual(mc["changed_ct"], "2026-11-27 06:00 CT")

    def test_version_and_name_normalization(self):
        d = os.path.join(self.tmp, "norm")
        os.makedirs(d)
        dump(os.path.join(d, "j.json"), {"created": "2026-11-27T01:00:00+00:00", "entries": [
            {"name": "Craftman's Helper", "from_version": "1.11.0", "to_version": "v1.11.1"},
            {"name": "MASTERCRAFT", "from_version": "2.1.1", "to_version": " 2.1.3 "}]})
        doc = self.ok("--changes-dir", d)
        self.assertEqual(self.parser(doc, "CraftmansHelper")["status"], "verified")
        self.assertEqual(self.parser(doc, "Mastercraft")["status"], "verified")

    def test_brief_files_are_never_read(self):
        d = self.copy_changes()
        with open(os.path.join(d, "job-0002.brief.json"), "w") as fh:
            fh.write("{not json")
        self.ok("--changes-dir", d)

    def test_no_change_for_parser_is_no_changes(self):
        doc = self.ok("--changes-dir", CHANGES)
        self.assertEqual(self.parser(doc, "Wayscribe")["status"], "unknown")  # wayscribe_meta: needs --pc-json
        d = os.path.join(self.tmp, "empty")
        os.makedirs(d)
        doc = self.ok("--changes-dir", d)
        mc = self.parser(doc, "Mastercraft")
        self.assertEqual((mc["status"], mc["to_version"]), ("no_changes", None))

    def test_missing_changes_source_is_unknown_not_failure(self):
        doc = self.ok("--changes-dir", os.path.join(self.tmp, "nope"))
        self.assertEqual({p["status"] for p in doc["parsers"]}, {"unknown"})
        self.assertIn("addonwell_changes_missing", self.codes(doc, "info"))
        doc = self.ok()  # nothing given at all
        self.assertEqual({p["status"] for p in doc["parsers"]}, {"unknown"})
        self.assertIn("addonwell_changes_not_given", self.codes(doc, "info"))

    def test_malformed_changes_fail_closed(self):
        cases = {
            "not json": "{oops",
            "top not object": json.dumps([1]),
            "no entries": json.dumps({"created": "2026-11-26T19:54:12+00:00"}),
            "entries not list": json.dumps({"created": "2026-11-26T19:54:12+00:00", "entries": {}}),
            "entry not object": json.dumps({"created": "2026-11-26T19:54:12+00:00", "entries": ["x"]}),
            "to_version number": json.dumps({"created": "2026-11-26T19:54:12+00:00", "entries": [
                {"name": "Mastercraft", "from_version": "1", "to_version": 2}]}),
            "empty name": json.dumps({"created": "2026-11-26T19:54:12+00:00", "entries": [
                {"name": "", "from_version": "1", "to_version": "2"}]}),
            "from_version missing": json.dumps({"created": "2026-11-26T19:54:12+00:00", "entries": [
                {"name": "Mastercraft", "to_version": "2"}]}),
            "created naive": json.dumps({"created": "2026-11-26T19:54:12", "entries": []}),
            "created missing": json.dumps({"entries": []}),
            "bad id": json.dumps({"created": "2026-11-26T19:54:12+00:00", "entries": [
                {"id": 5, "name": "Mastercraft", "from_version": "1", "to_version": "2"}]}),
        }
        for what, text in cases.items():
            with self.subTest(what):
                d = self.copy_changes()
                with open(os.path.join(d, "bad.json"), "w") as fh:
                    fh.write(text)
                err = self.refused("--changes-dir", d)
                self.assertIn("bad.json", err)
                shutil.rmtree(d)

    def test_oversize_and_symlink_changes_fail_closed(self):
        d = self.copy_changes()
        with open(os.path.join(d, "big.json"), "w") as fh:
            fh.write(" " * (sh.MAX_CHANGES_BYTES + 1))
        self.refused("--changes-dir", d)
        shutil.rmtree(d)
        d = self.copy_changes()
        os.symlink(os.path.join(CHANGES, "job-0001.json"), os.path.join(d, "link.json"))
        self.refused("--changes-dir", d)

    def test_pc_digest_matches_changes_dir(self):
        a = self.ok("--changes-dir", CHANGES)
        b = self.ok("--pc-json", PC)
        for addon in ("CraftmansHelper", "Mastercraft", "Auctionator", "Questie"):
            self.assertEqual(self.parser(a, addon), self.parser(b, addon))
        self.assertEqual(self.parser(b, "Wayscribe")["status"], "verified")

    def test_pc_digest_unreadable_file_fails_closed(self):
        doc = load(PC)
        doc["addonwell"]["files"][0].update(unreadable=True, created=None, entries=[])
        err = self.refused("--pc-json", self.path("pc.json", doc))
        self.assertIn("job-0001", err)

    def test_pc_digest_schema_and_shape_fail_closed(self):
        for mutate in (
            lambda d: d.update(format="other"),
            lambda d: d.update(schema_version=2),
            lambda d: d["addonwell"]["files"][0]["entries"][0].update(notes="leaked notes"),
            lambda d: d["addonwell"]["files"][0].update(created="yesterday"),
            lambda d: d["wayscribe"]["saves"][0].update(clientBuild="1.60.1.71139"),
            lambda d: d["wayscribe"]["saves"][0].update(character="..\\x"),
        ):
            doc = load(PC)
            mutate(doc)
            self.refused("--pc-json", self.path("pc.json", doc))

    def test_pc_digest_and_changes_dir_together_is_refused(self):
        self.refused("--pc-json", PC, "--changes-dir", CHANGES)

    def test_pc_digest_addonwell_missing(self):
        doc = load(PC)
        doc["addonwell"] = {"status": "missing", "files": []}
        out = self.ok("--pc-json", self.path("pc.json", doc))
        self.assertEqual(self.parser(out, "Mastercraft")["status"], "unknown")
        self.assertIn("addonwell_changes_missing", self.codes(out, "info"))

    def test_wayscribe_version_drift_from_meta(self):
        doc = load(PC)
        for s in doc["wayscribe"]["saves"]:
            if s["character"] == "Testo-Druid":
                s["addonVersion"] = "0.2.0"
            if s["character"] == "Other-Alt":  # not tracked: ignored
                s["addonVersion"] = "9.9.9"
        out = self.ok("--pc-json", self.path("pc.json", doc))
        ws = self.parser(out, "Wayscribe")
        self.assertEqual((ws["status"], ws["from_version"], ws["to_version"], ws["version_source"]),
                         ("unverified_after_update", "0.1.1", "0.2.0", "wayscribe_meta"))
        self.assertNotIn("9.9.9", json.dumps(out))


class ClientBuildTripwire(Base):
    def test_pinned_build_mismatch_is_a_named_warning(self):
        doc = self.ok("--catalog-manifest", MANIFEST)
        self.assertEqual(doc["builds"]["catalog"], {"status": "ok", "build": "1.60.1.71139", "source": "manifest_file"})
        pins = {(p["file"], p["field"]): p for p in doc["builds"]["pinned"]}
        self.assertEqual(pins[("config/gear.json", "client_build")]["status"], "mismatch")
        self.assertEqual(pins[("data/gear/items-forever.json", "build")]["build"], "1.60.1.71091")
        warns = [h for h in doc["headline"] if h["code"] == "pinned_build_mismatch"]
        self.assertEqual(len(warns), 2)
        text = next(h["text"] for h in warns if "gear.json" in h["text"])
        for must in ("config/gear.json", "client_build", "1.60.1.71091", "1.60.1.71139", "--build-cache"):
            self.assertIn(must, text)
        self.assertEqual(doc["status"], "warn")

    def test_matching_pins(self):
        self.pin("1.60.1.71139", "1.60.1.71139")
        doc = self.ok("--catalog-manifest", MANIFEST)
        self.assertEqual({p["status"] for p in doc["builds"]["pinned"]}, {"match"})
        self.assertNotIn("pinned_build_mismatch", self.codes(doc))

    def test_client_build_from_wayscribe_meta(self):
        self.pin("1.60.1.71139", "1.60.1.71139")
        doc = self.ok("--catalog-manifest", MANIFEST, "--pc-json", PC)
        cl = doc["builds"]["client"]
        self.assertEqual((cl["status"], cl["build"], cl["ignored_saves"]), ("match", "71139", 1))
        chars = {c["character"]: c for c in cl["characters"]}
        self.assertEqual(set(chars), {"testa-shaman", "testo-druid"})
        self.assertEqual(chars["testa-shaman"]["status"], "current")
        self.assertEqual((chars["testo-druid"]["status"], chars["testo-druid"]["build"]), ("stale", "71037"))
        self.assertIn("wayscribe_save_stale", self.codes(doc, "info"))
        self.assertNotIn("other-alt", json.dumps(doc).lower())

    def test_client_behind_catalog_and_catalog_behind_client(self):
        self.pin("1.60.1.71139", "1.60.1.71139")
        doc = self.ok("--catalog-build", "1.60.1.71200", "--pc-json", PC)
        self.assertEqual(doc["builds"]["client"]["status"], "mismatch")
        self.assertIn("client_build_behind_catalog", self.codes(doc, "warn"))
        doc = self.ok("--catalog-build", "1.60.1.71100", "--pc-json", PC)
        self.assertIn("catalog_behind_client", self.codes(doc, "warn"))
        self.assertEqual(doc["builds"]["catalog"]["source"], "flag")

    def test_no_catalog_is_unknown(self):
        doc = self.ok("--pc-json", PC)
        self.assertEqual(doc["builds"]["catalog"], {"status": "unknown", "build": None, "source": None})
        self.assertEqual({p["status"] for p in doc["builds"]["pinned"]}, {"unknown"})
        self.assertEqual(doc["builds"]["client"]["status"], "unknown")
        self.assertIn("catalog_build_unknown", self.codes(doc, "info"))

    def test_no_wayscribe_is_unknown_not_zero(self):
        doc = load(PC)
        doc["wayscribe"] = {"status": "missing", "saves": []}
        out = self.ok("--catalog-manifest", MANIFEST, "--pc-json", self.path("pc.json", doc))
        self.assertEqual((out["builds"]["client"]["status"], out["builds"]["client"]["build"]), ("unknown", None))
        self.assertIn("client_build_unknown", self.codes(out, "info"))

    def test_unreadable_wayscribe_meta_warns(self):
        doc = load(PC)
        doc["wayscribe"]["saves"][1].update(unreadable=True, clientBuild=None, interface=None, addonVersion=None)
        out = self.ok("--catalog-manifest", MANIFEST, "--pc-json", self.path("pc.json", doc))
        chars = {c["character"]: c for c in out["builds"]["client"]["characters"]}
        self.assertEqual(chars["testa-shaman"]["status"], "unreadable")
        self.assertIn("wayscribe_meta_unreadable", self.codes(out, "warn"))

    def test_malformed_catalog_fails_closed(self):
        for doc in ({"channels": {}}, {"defaultChannel": "live", "channels": {"live": {"build": "71139"}}},
                    {"defaultChannel": "live", "channels": {"live": {"build": 1}}}, []):
            self.refused("--catalog-manifest", self.path("m.json", doc))
        self.refused("--catalog-build", "71139")
        self.refused("--catalog-build", "1.60.1.71139", "--catalog-manifest", MANIFEST)

    def test_bad_pinned_file_fails_closed(self):
        dump(os.path.join(self.repo, "config", "gear.json"), {"client_build": 71091})
        self.refused("--catalog-manifest", MANIFEST)
        os.remove(os.path.join(self.repo, "config", "gear.json"))
        self.refused("--catalog-manifest", MANIFEST)

    def test_fetch_catalog_uses_fixed_https_url(self):
        with open(MANIFEST, "rb") as fh:
            body = fh.read()
        calls = []

        def fake(url, limit):
            calls.append(url)
            return body
        with mock.patch.object(sh, "http_get", fake):
            doc = self.ok("--fetch-catalog")
        self.assertEqual(calls, ["https://warcraftforever.com/api/data/v1/manifest"])
        self.assertEqual(doc["builds"]["catalog"]["source"], "manifest_fetch")

    def test_fetch_failure_exits_2(self):
        def boom(url, limit):
            raise sh.SourceHealthError("catalog fetch failed: timed out")
        with mock.patch.object(sh, "http_get", boom):
            self.refused("--fetch-catalog")

    def test_redirect_off_host_is_refused(self):
        h = sh.SameHostRedirects()
        req = mock.Mock(full_url="https://warcraftforever.com/api/data/v1/manifest")
        with self.assertRaises(Exception):
            h.redirect_request(req, None, 302, "Found", {}, "https://evil.example/manifest")
        with self.assertRaises(Exception):
            h.redirect_request(req, None, 302, "Found", {}, "http://warcraftforever.com/api/data/v1/manifest")


class SavedVariablesHeadline(Base):
    def snap(self, date):
        return os.path.join(SNAPS, f"{date}.json")

    def test_no_data_day_is_a_top_line_error(self):
        doc = self.ok("--snapshot", self.snap("2026-11-26"), date="2026-11-26")
        self.assertEqual(doc["status"], "error")
        first = doc["headline"][0]
        self.assertEqual((first["level"], first["code"]), ("error", "pc_no_data"))
        self.assertIn("no_data", first["text"])
        self.assertIn("Mastercraft.lua", first["text"])  # pc_reason carried, not buried
        self.assertEqual(doc["savedvariables"]["snapshot"]["pc_status"], "no_data")

    def test_streak_of_no_data_days(self):
        doc = self.ok("--snapshot", self.snap("2026-11-26"), "--history", SNAPS, date="2026-11-26")
        h = doc["savedvariables"]["history"]
        self.assertEqual(h["streak"], 4)
        self.assertEqual([b["date"] for b in h["bad_days"]], ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26"])
        self.assertIn("4 days in a row", doc["headline"][0]["text"])
        self.assertIn("2026-11-23", doc["headline"][0]["text"])

    def test_recent_bad_days_after_recovery(self):
        doc = self.ok("--snapshot", self.snap("2026-11-27"), "--history", SNAPS)
        h = doc["savedvariables"]["history"]
        self.assertEqual((h["streak"], h["window_days"]), (0, 7))
        self.assertEqual(len(h["bad_days"]), 4)
        self.assertEqual(h["missing_days"], ["2026-11-21", "2026-11-22"])
        line = next(x for x in doc["headline"] if x["code"] == "recent_no_data_days")
        self.assertEqual(line["level"], "info")
        self.assertIn("4 of the last 7 days", line["text"])
        self.assertNotIn("pc_no_data", self.codes(doc))

    def test_unavailable_section_warns(self):
        doc = self.ok("--snapshot", self.snap("2026-11-27"))
        self.assertIn("section_ah_writs_unavailable", self.codes(doc, "warn"))
        self.assertIn("tracked_character_not_found", self.codes(doc, "info"))

    def test_snapshot_checks_fail_closed(self):
        self.refused("--snapshot", self.snap("2026-11-26"))  # date differs from --date
        bad = load(self.snap("2026-11-27"))
        bad["pc_status"] = "weird"
        self.refused("--snapshot", self.path("2026-11-27.json", bad))
        bad = load(self.snap("2026-11-27"))
        bad["format"] = "other"
        self.refused("--snapshot", self.path("2026-11-27.json", bad))
        bad = load(self.snap("2026-11-27"))
        bad["schema_version"] = 99
        self.refused("--snapshot", self.path("2026-11-27.json", bad))
        with open(os.path.join(self.tmp, "x.json"), "w") as fh:
            fh.write("{")
        self.refused("--snapshot", os.path.join(self.tmp, "x.json"))

    def test_malformed_history_file_fails_closed(self):
        d = os.path.join(self.tmp, "hist")
        shutil.copytree(SNAPS, d)
        with open(os.path.join(d, "2026-11-25.json"), "w") as fh:
            fh.write("[]")
        self.refused("--snapshot", self.snap("2026-11-27"), "--history", d)

    def test_unreadable_addon_savedvariables_surface(self):
        doc = load(ADDONS)
        doc["auctionator"].update(status="missing", items=0, prices={}, last_seen_ct=None)
        doc["warnings"].append({"code": "auctionator_unreadable", "text": "Auctionator SavedVariables unreadable, skipped: Auctionator.lua: not UTF-8"})
        out = self.ok("--addons-json", self.path("addons.json", doc))
        warns = [h for h in out["headline"] if h["code"] == "auctionator_unreadable"]
        self.assertEqual(len(warns), 1)  # status "missing" is the same problem: one line, not two
        self.assertEqual(warns[0]["level"], "warn")
        self.assertIn("not UTF-8", warns[0]["text"])
        self.assertEqual(out["savedvariables"]["addons"]["unreadable"], ["auctionator_unreadable"])
        self.assertNotIn("auctionator_missing", self.codes(out))

    def test_addon_missing_status_without_warning(self):
        doc = load(ADDONS)
        doc["auctionator"]["status"] = "no_realm"
        out = self.ok("--addons-json", self.path("addons.json", doc))
        self.assertIn("auctionator_no_realm", self.codes(out, "warn"))

    def test_per_character_missing_addons(self):
        out = self.ok("--addons-json", ADDONS)
        self.assertEqual(out["savedvariables"]["addons"]["missing"], {"flb": ["testo-druid"]})
        line = next(h for h in out["headline"] if h["code"] == "addon_missing_for_characters")
        self.assertEqual(line["level"], "info")
        doc = load(ADDONS)
        for c in doc["characters"]:
            c["questie"] = {"status": "missing", "complete": 0, "journey": None}
        out = self.ok("--addons-json", self.path("addons.json", doc))
        self.assertIn("addon_missing_for_all_characters", self.codes(out, "warn"))

    def test_addons_no_data_is_error(self):
        doc = load(ADDONS)
        doc.update(pc_status="no_data", pc_reason="No addon SavedVariables found.", characters=[], sources=[])
        doc["auctionator"].update(status="missing", items=0, prices={}, last_seen_ct=None)
        out = self.ok("--addons-json", self.path("addons.json", doc))
        self.assertEqual(out["status"], "error")
        self.assertIn("addons_no_data", self.codes(out, "error"))

    def test_addons_checks_fail_closed(self):
        self.refused("--addons-json", ADDONS, date="2026-11-26")
        doc = load(ADDONS)
        doc["schema_version"] = 2
        self.refused("--addons-json", self.path("addons.json", doc))


class CliAndSafety(Base):
    def test_restricted_paths_refused(self):
        for flag in ("--pc-json", "--snapshot", "--addons-json", "--catalog-manifest"):
            for bad in ("auth.json", "Config.wtf", "config-cache.wtf", ".sandbox-secrets/x.json", ".codex/x.json",
                        "cap_sid", "my-token.json"):
                with self.subTest(flag=flag, bad=bad):
                    self.refused(flag, os.path.join(self.tmp, bad))
        self.refused("--changes-dir", os.path.join(self.tmp, ".sandbox-secrets"))
        self.refused("--history", os.path.join(self.tmp, "Config.wtf"))
        self.refused("--out", os.path.join(self.tmp, "auth.json"))

    def test_full_run_is_deterministic_schema_valid_and_path_free(self):
        args = ("--pc-json", PC, "--catalog-manifest", MANIFEST, "--snapshot",
                os.path.join(SNAPS, "2026-11-27.json"), "--history", SNAPS, "--addons-json", ADDONS)
        a = self.run_cli(*args)
        b = self.run_cli(*args)
        self.assertEqual(a, b)
        doc = json.loads(a[1])
        validate_or_raise(doc, SCHEMA)
        text = a[1]
        for leak in (self.tmp, FIX, ROOT, "Other-Alt", "notes", "example.invalid", "0000000000000000000000000000000b"):
            self.assertNotIn(leak, text)
        self.assertEqual({i["kind"] for i in doc["inputs"]},
                         {"pc_json", "catalog_manifest", "snapshot", "addons_json", "config", "tracked_characters"})
        for i in doc["inputs"]:
            self.assertNotIn("/", i["file"])
        # Headline order: error, warn, info.
        rank = {"error": 0, "warn": 1, "info": 2}
        levels = [rank[h["level"]] for h in doc["headline"]]
        self.assertEqual(levels, sorted(levels))

    def test_status_ok_when_only_info(self):
        self.pin("1.60.1.71139", "1.60.1.71139")
        cfg = load(os.path.join(ROOT, "config", "source_health.json"))
        for p in cfg["parsers"]:
            if p["addon"] == "CraftmansHelper":
                p["verified_version"] = "1.14.0"
            if p["addon"] == "Auctionator":
                p["verified_version"] = "354"
        doc = self.ok("--pc-json", PC, "--catalog-manifest", MANIFEST, "--config", self.path("source_health.json", cfg))
        self.assertEqual(doc["status"], "ok", doc["headline"])

    def test_print_lines(self):
        code, out, err = self.run_cli("--changes-dir", CHANGES, "--catalog-manifest", MANIFEST, "--print-lines")
        self.assertEqual(code, 0, err)
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("Source health 2026-11-27: WARN"), lines[0])
        self.assertTrue(any(l.startswith("WARN ") and "config/gear.json" in l for l in lines))
        self.assertTrue(any("CraftmansHelper 1.11.1 → 1.14.0" in l for l in lines))
        self.assertFalse(out.lstrip().startswith("{"))

    def test_out_writes_dated_file_once(self):
        out_dir = os.path.join(self.tmp, "out")
        code, out, err = self.run_cli("--changes-dir", CHANGES, "--out", out_dir)
        self.assertEqual(code, 0, err)
        path = os.path.join(out_dir, "2026-11-27.json")
        validate_or_raise(load(path), SCHEMA)
        os.utime(path, (1, 1))
        self.run_cli("--changes-dir", CHANGES, "--out", out_dir)
        self.assertEqual(os.stat(path).st_mtime, 1)  # unchanged content is not rewritten

    def test_bad_config_fails_closed(self):
        cfg = load(os.path.join(ROOT, "config", "source_health.json"))
        cfg["parsers"].append(copy.deepcopy(cfg["parsers"][0]))
        self.refused("--config", self.path("source_health.json", cfg))
        cfg = load(os.path.join(ROOT, "config", "source_health.json"))
        cfg["pinned_builds"][0]["file"] = "../outside.json"
        self.refused("--config", self.path("source_health.json", cfg))

    def test_bad_date(self):
        self.refused(date="2026-13-01")

    def test_fixtures_are_tracked_by_git(self):
        import subprocess
        try:
            out = subprocess.run(["git", "ls-files", "tests/fixtures/source_health"], cwd=ROOT,
                                 capture_output=True, text=True, check=True).stdout.split()
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("not a git checkout")
        on_disk = sorted(os.path.relpath(os.path.join(d, f), ROOT).replace(os.sep, "/")
                         for d, _, fs in os.walk(FIX) for f in fs)
        self.assertEqual(sorted(out), on_disk)  # a .gitignore'd fixture would pass here and fail after merge

    def test_repo_config_is_valid(self):
        validate_or_raise(load(os.path.join(ROOT, "config", "source_health.json")), "v1/source-health-config.schema.json")


class PcCollectorScript(unittest.TestCase):
    """scripts/pc/source-health-collect.ps1 cannot run on the box (no PowerShell);
    these checks pin its read-only shape. Ledger dry-ran it read-only on the PC."""

    @classmethod
    def setUpClass(cls):
        with open(PS1, encoding="utf-8") as fh:
            cls.text = fh.read()
        cls.code = "\n".join(l for l in cls.text.splitlines()
                             if not l.lstrip().startswith("#") and not l.startswith("$WowAccount = '<WOW>"))

    def test_placeholder_account_only(self):
        self.assertIn("$WowAccount = '<WOW>\\_forever_\\WTF\\Account\\<ACCOUNT>'", self.text)
        from test_no_pc_identifiers_docs import findings
        self.assertEqual(findings(self.text), [])
        with open(os.path.join(ROOT, "config", "source_health.json"), encoding="utf-8") as fh:
            self.assertEqual(findings(fh.read()), [])

    def test_writes_nothing(self):
        for verb in ("Remove-Item", "Set-Content", "Out-File", "Copy-Item", "Move-Item", "New-Item", "Add-Content",
                     "Rename-Item", "WriteAllText", "WriteAllBytes", "Start-Process", "Invoke-WebRequest", ">"):
            self.assertNotIn(verb, self.code.replace("-gt", "").replace("2>", ""), verb)

    def test_reads_only_changes_and_wayscribe(self):
        self.assertIn("'io.addonwell.desktop\\changes'", self.code)
        self.assertIn("-notlike '*.brief.json'", self.code)
        self.assertIn("'SavedVariables\\Wayscribe.lua'", self.code)
        self.assertEqual(re.findall(r"ReadAllText\(", self.code).__len__(), 2)
        for word in ("Config.wtf", "auth.json"):
            self.assertNotIn(f"Join-Path $WowAccount '{word}'", self.code)
        for bad in ("config.wtf", "config-cache.wtf", "auth.json", "cap_sid", ".sandbox-secrets", ".codex"):
            self.assertIn(f"'{bad}'", self.code)

    def test_output_fields_match_schema(self):
        self.assertIn("format = 'waypoint-source-health-pc'; schema_version = 1", self.code)
        self.assertIn("id = $e.id; name = $e.name; from_version = $e.from_version; to_version = $e.to_version", self.code)
        self.assertNotIn("$e.notes", self.code)
        self.assertNotIn("$e.url", self.code)


if __name__ == "__main__":
    unittest.main()
