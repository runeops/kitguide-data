"""KGD-C8 tests for waypoint/addon_checks.py and scripts/addon_checks.py (the addon-checks writer).

One `presence` check per distinct catalog owner addon, from the evidence supplied: an addon-toc
scan (C7 output) and/or an Addonwell collection. Fixtures are the real 2026-11-23 snapshots
(tests/fixtures/addon_checks/README.md); the scan is built here at runtime by running the C7 reader
over a temp AddOns tree of the real folder names with synthetic TOCs. No network, never
waypoint.db, nothing written outside temp dirs.
"""
import ast
import builtins
import contextlib
import errno
import hashlib
import inspect
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, HERE)

import addonwell_export as ae  # noqa: E402
import contract_digest as cd  # noqa: E402
from _symlinks import needs_symlinks  # noqa: E402  (D-010: skip only where symlinks cannot be made)
from _tempfail import refuse_creating  # noqa: E402
from test_no_pc_identifiers_docs import findings as pc_identifier_findings  # noqa: E402
from test_no_third_party_ids import BANNED_SHA256 as GUILDMATE_SHA256, TOKEN as NAME_TOKEN  # noqa: E402
from waypoint import addon_checks as ac  # noqa: E402
from waypoint import guarded_fs as gfs  # noqa: E402
from waypoint import path_deny  # noqa: E402
from waypoint import toc_reader as tr  # noqa: E402
from waypoint.lua_sv import FORBIDDEN_NAMES  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "addon_checks")
CATALOG = os.path.join(FIX, "feature-catalog-2026-12-03.json")
COLLECTION = os.path.join(FIX, "addonwell-collection-2026-11-23-0919.json")
INSTALLED = os.path.join(FIX, "addons-installed-2026-11-23.txt")
GOLDEN_SCAN = os.path.join(FIX, "expected-scan.json")
GOLDEN_COLLECTION = os.path.join(FIX, "expected-collection.json")
GOLDEN_NONE = os.path.join(FIX, "expected-none.json")
SEED_CATALOG = os.path.join(ROOT, "contract", "v1", "seed", "feature-catalog.json")
SCHEMA_PATH = os.path.join(ROOT, "contract", "v1", "addon-checks.schema.json")
SCRIPT = os.path.join(ROOT, "scripts", "addon_checks.py")
GEN = "2026-12-03T23:40:00Z"
FIXED_MTIME = 1764504000  # 2025-11-30T12:00:00Z, every synthetic TOC
MIB = 1 << 20
REFUSED = "REFUSED (exit 2):"
FEW_OWNERS = 21  # distinct owners in the catalog fixture (EllesmereUI, Polestar Guides, ... Wayfarer)

try:
    from jsonschema import Draft202012Validator
except ImportError:  # the box has no jsonschema; CI installs it
    Draft202012Validator = None


def real_folders():
    """The real 2026-11-23 folder names: '(+ ...)' groups are scan notes, not folder names."""
    with open(INSTALLED, encoding="utf-8") as fh:
        text = fh.read()
    return re.sub(r"\([^)]*\)", " ", text).split()


def make_tree(root, folders, *, no_toc=()):
    """An AddOns tree: one folder per name, each with a synthetic <name>.toc (fixed mtime)."""
    os.mkdir(root)
    for name in folders:
        folder = os.path.join(root, name)
        os.mkdir(folder)
        if name in no_toc:
            continue
        toc = os.path.join(folder, name + ".toc")
        with open(toc, "wb") as fh:
            fh.write(f"## Interface: 11508\n## Title: {name} (synthetic test TOC)\n".encode("utf-8"))
        os.utime(toc, (FIXED_MTIME, FIXED_MTIME))
    return root


def write_bytes(path, data):
    with open(path, "wb") as fh:
        fh.write(data)
    return path


def write_json(path, doc):
    return write_bytes(path, (json.dumps(doc, indent=2) + "\n").encode("utf-8"))


def scan_bytes(tmp, folders, **kw):
    """Real C7 scan output for a temp tree of these folders."""
    tree = make_tree(os.path.join(tmp, "AddOns"), folders, **kw)
    data = tr.render(tr.scan_addons_dir(tree)).encode("utf-8")
    shutil.rmtree(tree)
    return data


def read(path):
    with open(path, "rb") as fh:
        return fh.read()


def sha12(data):
    return hashlib.sha256(data).hexdigest()[:12]


def run(*argv):
    """(exit code, stdout text, stderr text) of ac.main in-process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ac.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def run_cli(*argv):
    proc = subprocess.run([sys.executable, "-B", SCRIPT, *argv], capture_output=True, timeout=60)
    return proc.returncode, proc.stdout, proc.stderr.decode("utf-8", "replace")


def by_id(doc):
    return {c["id"]: c for c in doc["checks"]}


def owner_catalog(owners):
    """A catalog with one feature per (name, url, folders) owner."""
    feats = []
    for i, (name, url, folders) in enumerate(owners):
        feats.append({"feature": f"f{i:03d}", "name": f"Feature {i}", "owner": {"url": url, "name": name,
                      "folders": list(folders), "external": False}, "supports": [], "reason": f"Reason {i}."})
    return {"source": "synthetic test catalog", "features": feats}


# Fix 3 (review 3): evidence is built only from fixed phrases, counts, TOC status codes and 12-hex
# digests; never a folder name, never shortened (docs/addon-checks.md "Evidence").
SHA12 = r"sha256:[0-9a-f]{12}"
COLLECTION_CODES = ("listed by url", "name matched but the publisher url did not",
                    "name matched, external addon with no publisher url",
                    "not listed (external addon, not managed by Addonwell)",
                    "not listed (it lists only Addonwell-managed addons, not every installed folder)")
_CODE = "(?:" + "|".join(map(re.escape, COLLECTION_CODES)) + ")"
_N = r"[1-9][0-9]*"
_TOC = (rf"(?:{_N} no_toc(?:, {_N} no_selected_toc)?(?:, {_N} toc_too_large)?"
        rf"|{_N} no_selected_toc(?:, {_N} toc_too_large)?|{_N} toc_too_large)")
EVIDENCE_GRAMMAR = re.compile(
    rf"addon-toc scan {SHA12}; found (?:0|{_N}) of {_N} folders(?:; matched by case only: {_N})?"
    rf"(?:; without a readable TOC: {_TOC})?(?:; addonwell-collection {SHA12}: {_CODE})?"
    rf"|addonwell-collection {SHA12}; {_CODE}; no addon-toc scan supplied"
    r"|no evidence: no addon-toc scan or Addonwell collection supplied")
SCAN_COUNTS = re.compile(r"addon-toc scan \S+; found (\d+) of (\d+) folders(?:; matched by case only: (\d+))?"
                         r"(?:; without a readable TOC: ([^;]+))?")
MISSING = re.compile(r"missing (\d+) of (\d+) folders: (.+?)(?: and (\d+) more)?")


def evidence_problems(check):
    """Why one check's evidence breaks the fix-3 grammar (empty when it holds): the full match, then
    the counts (found <= N = the owner's folder count, case-only and unreadable <= found, status)."""
    evidence = check["evidence"]
    if not EVIDENCE_GRAMMAR.fullmatch(evidence):
        return [f"{check['id']}: evidence outside the grammar: {evidence!r}"]
    m = SCAN_COUNTS.match(evidence)
    if not m:
        return []
    found, n = int(m[1]), int(m[2])
    case = int(m[3] or 0)
    toc = sum(int(term.split()[0]) for term in (m[4] or "").split(", ") if term)
    problems = []
    if n != len(check["addon"]["folders"]) or found > n or case > found or toc > found:
        problems.append(f"{check['id']}: counts do not add up: {evidence!r}")
    if check["status"] != ("pass" if found == n else "fail"):
        problems.append(f"{check['id']}: status {check['status']} for {evidence!r}")
    return problems


def walk(value):
    yield value
    if isinstance(value, dict):
        for v in value.values():
            yield from walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from walk(v)


class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="addon-checks-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def path(self, *parts):
        return os.path.join(self.tmp, *parts)

    def scan(self, folders=None, name="scan.json", **kw):
        return write_bytes(self.path(name), scan_bytes(self.tmp, real_folders() if folders is None else folders, **kw))

    def ok(self, *argv):
        code, out, err = run("--generated-at", GEN, *argv)
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        doc = json.loads(out)
        self.assertEqual([p for c in doc["checks"] for p in evidence_problems(c)], [])
        return doc, out

    def refused(self, *argv, says=(), gen=True):
        code, out, err = run(*(("--generated-at", GEN) if gen else ()), *argv)
        self.assertEqual(code, 2, err)
        self.assertEqual(out, "", "nothing on stdout when refused")
        self.assertTrue(err.startswith(REFUSED), err)
        self.assertNotIn(self.tmp, err, "a refusal never names an input path")
        for text in says:
            self.assertIn(text, err)
        return err


# ------------------------------------------------------------------ goldens

class Goldens(TempCase):
    def test_folder_list_parse(self):
        folders = real_folders()
        self.assertEqual(len(folders), 84)
        self.assertEqual(len(set(folders)), 84)
        self.assertIn("!BugGrabber", folders)
        self.assertNotIn("(+", " ".join(folders))
        self.assertNotIn("Wayscribe", folders)
        self.assertNotIn("EllesmereUIBags_Alts", folders)

    def test_scan_golden(self):
        doc, out = self.ok("--catalog", CATALOG, "--toc-scan", self.scan())
        self.assertEqual(out.encode("utf-8"), read(GOLDEN_SCAN))

    def test_collection_golden(self):
        doc, out = self.ok("--catalog", CATALOG, "--collection", COLLECTION)
        self.assertEqual(out.encode("utf-8"), read(GOLDEN_COLLECTION))

    def test_no_evidence_golden(self):
        doc, out = self.ok("--catalog", CATALOG)
        self.assertEqual(out.encode("utf-8"), read(GOLDEN_NONE))

    def test_reruns_are_byte_identical(self):
        scan = self.scan()
        first = self.ok("--catalog", CATALOG, "--toc-scan", scan, "--collection", COLLECTION)[1]
        again = self.ok("--collection", COLLECTION, "--toc-scan", scan, "--catalog", CATALOG)[1]
        self.assertEqual(first, again, "option order does not matter")
        rescan = self.scan(name="scan2.json")
        self.assertEqual(read(scan), read(rescan), "the C7 scan of the same tree is byte-identical")

    def test_output_encoding(self):
        data = read(GOLDEN_SCAN)
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"}\n"))
        doc = json.loads(data)
        self.assertEqual(data.decode("ascii"),
                         json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=True) + "\n")

    def test_default_catalog_is_the_seed(self):
        doc, _ = self.ok()
        with open(SEED_CATALOG, encoding="utf-8") as fh:
            seed = json.load(fh)
        keys = {ae.normalize_url(f["owner"].get("url")) or f["owner"]["name"].casefold()
                for f in seed["features"] if f.get("owner")}
        self.assertEqual(len(doc["checks"]), len(keys))
        self.assertEqual(ae.validate_document(doc), [])

    def test_process_stdout_and_out_file_match_golden(self):
        scan = self.scan()
        code, out, err = run_cli("--generated-at", GEN, "--catalog", CATALOG, "--toc-scan", scan)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, read(GOLDEN_SCAN), "raw bytes, \\n newlines on every OS")
        target = self.path("addon-checks.json")
        code, out, err = run_cli("--generated-at", GEN, "--catalog", CATALOG, "--toc-scan", scan, "--out", target)
        self.assertEqual((code, out), (0, b""), err)
        self.assertIn("wrote", err)
        self.assertEqual(read(target), read(GOLDEN_SCAN))

    def test_process_refusal_has_nothing_on_stdout(self):
        code, out, err = run_cli("--catalog", CATALOG)  # no --generated-at
        self.assertEqual((code, out), (2, b""))
        self.assertTrue(err.startswith(REFUSED), err)
        self.assertNotIn("Traceback", err)


# ------------------------------------------------------------------ schema and shape

class Schema(TempCase):
    def goldens(self):
        return {p: json.loads(read(p)) for p in (GOLDEN_SCAN, GOLDEN_COLLECTION, GOLDEN_NONE)}

    def test_stdlib_validator(self):
        for path, doc in self.goldens().items():
            with self.subTest(golden=os.path.basename(path)):
                self.assertEqual(ae.validate_document(doc, read(path).decode("utf-8")), [])

    @unittest.skipIf(Draft202012Validator is None, "jsonschema not installed")
    def test_jsonschema(self):
        with open(SCHEMA_PATH, encoding="utf-8") as fh:
            validator = Draft202012Validator(json.load(fh))
        for path, doc in self.goldens().items():
            with self.subTest(golden=os.path.basename(path)):
                self.assertEqual([e.message for e in validator.iter_errors(doc)], [])

    def test_shape(self):
        with open(CATALOG, encoding="utf-8") as fh:
            catalog = json.load(fh)
        owners = {}
        for f in catalog["features"]:
            owners.setdefault(f["owner"]["name"], []).append(f["feature"])
        for path, doc in self.goldens().items():
            with self.subTest(golden=os.path.basename(path)):
                self.assertEqual((doc["format"], doc["schema_version"], doc["generated_by"], doc["generated_at"]),
                                 ("addon-checks", 1, "waypoint", GEN))
                ids = [c["id"] for c in doc["checks"]]
                self.assertEqual(ids, sorted(ids))
                self.assertEqual(len(set(ids)), FEW_OWNERS)
                for c in doc["checks"]:
                    self.assertRegex(c["id"], r"^presence\.[a-z0-9][a-z0-9._-]{1,79}$")
                    self.assertLessEqual(len(c["id"]), 80)
                    self.assertEqual((c["kind"], c["character"], c["expect"], c["deadline"]),
                                     ("presence", "*", "installed", None))
                    self.assertEqual(c["feature"], sorted(owners[c["addon"]["name"]])[0])
                    self.assertLessEqual(len(c["evidence"]), 300)
                    self.assertLessEqual(len(c["observed"]), 200)
                    self.assertLessEqual(len(c["why"]), 500)
                    self.assertTrue(c["evidence"] and c["why"] and c["observed"])
                    raw = next(f["owner"] for f in catalog["features"] if f["owner"]["name"] == c["addon"]["name"])
                    self.assertEqual(c["addon"], ae.addon_ref(raw))
        ids = by_id(json.loads(read(GOLDEN_NONE)))
        for name in ("presence.ellesmereui", "presence.whats-training-fusionpit", "presence.buggrabber",
                     "presence.wayfarer", "presence.ellesmereuibags-alts", "presence.polestar-guides"):
            self.assertIn(name, ids)
        self.assertEqual(ids["presence.ellesmereui"]["feature"], "buff_reminders")
        self.assertEqual(ids["presence.ellesmereui"]["addon"]["folders"][0], "EllesmereUI")
        self.assertEqual(len(ids["presence.ellesmereui"]["addon"]["folders"]), 14)

    def test_validates_before_writing(self):
        target = write_bytes(self.path("out.json"), b"old\n")
        with mock.patch.object(ae, "validate_document", return_value=["checks[0].id: invalid id"]):
            self.refused("--catalog", CATALOG, "--out", target, says=("checks[0].id",))
        self.assertEqual(read(target), b"old\n")
        self.assertEqual(os.listdir(self.tmp), ["out.json"])

    @unittest.skipIf(Draft202012Validator is None, "jsonschema not installed")
    def test_jsonschema_errors_refuse(self):
        with mock.patch.object(ae, "validate_with_jsonschema", return_value=["checks/0: bad"]):
            self.refused("--catalog", CATALOG, says=("checks/0",))

    def test_own_limits_hold_without_jsonschema(self):
        cat = owner_catalog([("A" * 160, "https://github.com/a/b", ["F" * 80])])
        doc, _ = self.ok("--catalog", write_json(self.path("cat.json"), cat))
        self.assertLessEqual(len(doc["checks"][0]["id"]), 80)
        self.assertEqual(ac.own_errors(doc), [])
        bad = json.loads(json.dumps(doc))
        bad["checks"][0]["evidence"] = "x" * 301
        bad["checks"][0]["feature"] = "Not A Key"
        errors = ac.own_errors(bad)
        self.assertTrue(any("evidence" in e for e in errors), errors)
        self.assertTrue(any("feature" in e for e in errors), errors)


# ------------------------------------------------------------------ status rules

class StatusRules(TempCase):
    def test_no_evidence_is_unknown_never_zero(self):
        doc, _ = self.ok("--catalog", CATALOG)
        for c in doc["checks"]:
            self.assertEqual((c["status"], c["observed"]), ("unknown", "unknown"))
            self.assertIn("no addon-toc scan or Addonwell collection", c["evidence"])
        for c in doc["checks"]:  # addon is the catalog's reference (its external flag is a contract field)
            for v in walk({k: v for k, v in c.items() if k != "addon"}):
                self.assertNotIsInstance(v, (int, float, bool), f"{c['id']}: no number or boolean for a check value")
                self.assertNotEqual(v, "0")

    def test_scan_statuses_from_real_snapshot(self):
        scan = self.scan()
        doc, _ = self.ok("--catalog", CATALOG, "--toc-scan", scan)
        checks = by_id(doc)
        failed = sorted(i for i, c in checks.items() if c["status"] == "fail")
        self.assertEqual(failed, ["presence.ellesmereuibags-alts", "presence.wayscribe"])
        self.assertEqual({c["status"] for i, c in checks.items() if i not in failed}, {"pass"})
        self.assertEqual(checks["presence.wayscribe"]["observed"], "missing 1 of 1 folders: Wayscribe")
        self.assertEqual(checks["presence.ellesmereui"]["observed"], "installed: 14 of 14 folders")
        self.assertEqual(checks["presence.wayfarer"]["status"], "pass", "external addons are checked by folder too")
        for c in checks.values():
            self.assertTrue(c["evidence"].startswith(f"addon-toc scan sha256:{sha12(read(scan))}; "), c["evidence"])
        self.assertIn("found 14 of 14 folders", checks["presence.ellesmereui"]["evidence"])

    def test_removed_folder_fails(self):
        folders = [f for f in real_folders() if f not in ("Questie", "EllesmereUIChat", "EllesmereUIBags")]
        checks = by_id(self.ok("--catalog", CATALOG, "--toc-scan", self.scan(folders))[0])
        self.assertEqual(checks["presence.questie"]["status"], "fail")
        self.assertEqual(checks["presence.questie"]["observed"], "missing 1 of 2 folders: Questie")
        self.assertEqual(checks["presence.ellesmereui"]["observed"],
                         "missing 2 of 14 folders: EllesmereUIBags, EllesmereUIChat")
        self.assertIn("found 12 of 14 folders", checks["presence.ellesmereui"]["evidence"])
        self.assertEqual(checks["presence.openmap"]["status"], "pass")

    def test_many_missing_names_are_capped(self):
        folders = [f for f in real_folders() if not f.startswith("EllesmereUI")]
        checks = by_id(self.ok("--catalog", CATALOG, "--toc-scan", self.scan(folders))[0])
        observed = checks["presence.ellesmereui"]["observed"]
        self.assertEqual(observed, "missing 14 of 14 folders: EllesmereUI, EllesmereUIActionBars, "
                                   "EllesmereUIAuraBuffReminders and 11 more")

    def test_empty_scan_fails_every_owner(self):
        checks = by_id(self.ok("--catalog", CATALOG, "--toc-scan", self.scan([]))[0])
        self.assertEqual({c["status"] for c in checks.values()}, {"fail"})

    def test_case_only_difference_passes_and_is_reported(self):
        folders = ["openmap" if f == "OpenMap" else f for f in real_folders()]
        checks = by_id(self.ok("--catalog", CATALOG, "--toc-scan", self.scan(folders))[0])
        c = checks["presence.openmap"]
        self.assertEqual(c["status"], "pass")
        self.assertEqual(c["observed"], "installed: 1 of 1 folders (1 by case-insensitive name)")
        self.assertTrue(c["evidence"].endswith("; found 1 of 1 folders; matched by case only: 1"), c["evidence"])
        self.assertNotIn("openmap;", c["evidence"])
        self.assertNotIn("matched by case only", checks["presence.questie"]["evidence"])

    def test_folder_without_readable_toc_still_counts_and_is_not_hidden(self):
        scan = self.scan(no_toc=("Spoken",))
        doc = json.loads(read(scan))
        self.assertEqual([r["status"] for r in doc["addons"] if r["folder"] == "Spoken"], ["no_toc"])
        c = by_id(self.ok("--catalog", CATALOG, "--toc-scan", scan)[0])["presence.spoken"]
        self.assertEqual(c["status"], "pass")
        self.assertIn("installed", c["observed"])
        self.assertTrue(c["evidence"].endswith("; found 1 of 1 folders; without a readable TOC: 1 no_toc"), c["evidence"])
        self.assertNotIn("Spoken", c["evidence"])

    def test_collection_only_pass_or_unknown_never_fail(self):
        checks = by_id(self.ok("--catalog", CATALOG, "--collection", COLLECTION)[0])
        self.assertEqual({c["status"] for c in checks.values()}, {"pass", "unknown"})
        digest = sha12(read(COLLECTION))
        c = checks["presence.questie"]
        self.assertEqual((c["status"], c["observed"]), ("pass", "in Addonwell collection"))
        self.assertEqual(c["evidence"], f"addonwell-collection sha256:{digest}; listed by url; no addon-toc scan supplied")
        w = checks["presence.wayfarer"]
        self.assertEqual((w["status"], w["observed"]), ("unknown", "unknown"))
        self.assertIn("external", w["evidence"])

    def test_not_in_collection_is_unknown(self):
        with open(COLLECTION, encoding="utf-8") as fh:
            coll = json.load(fh)
        coll["addons"] = [a for a in coll["addons"] if a["name"] != "Questie"]
        path = write_json(self.path("coll.json"), coll)
        checks = by_id(self.ok("--catalog", CATALOG, "--collection", path)[0])
        q = checks["presence.questie"]
        self.assertEqual((q["status"], q["observed"]), ("unknown", "unknown"))
        self.assertIn("not listed", q["evidence"])
        self.assertIn("lists only Addonwell-managed addons", q["evidence"])

    def collection_without(self, *urls, add=()):
        """The real collection minus the rows with these urls, plus rows `add`."""
        with open(COLLECTION, encoding="utf-8") as fh:
            coll = json.load(fh)
        drop = {ae.normalize_url(u) for u in urls}
        coll["addons"] = [a for a in coll["addons"] if ae.normalize_url(a.get("url")) not in drop] + list(add)
        return write_json(self.path("coll.json"), coll)

    def test_name_only_match_is_unknown(self):
        # review 1 #1: a different project with the owner's name (the Questie case) proves nothing
        path = self.collection_without("https://github.com/Questie/Questie", "https://github.com/openmap-world/openmap",
                                       add=[{"name": "Questie", "url": "https://github.com/someone-else/Questie"},
                                            # round 5: every row has a url (strict rows); name differs by case
                                            {"name": "openmap", "url": "https://github.com/someone-else/openmap"}])
        digest = sha12(read(path))
        checks = by_id(self.ok("--catalog", CATALOG, "--collection", path)[0])
        for cid in ("presence.questie", "presence.openmap"):
            with self.subTest(check=cid):
                c = checks[cid]
                self.assertEqual((c["status"], c["observed"]), ("unknown", "unknown"))
                self.assertEqual(c["evidence"], f"addonwell-collection sha256:{digest}; "
                                                "name matched but the publisher url did not; no addon-toc scan supplied")
        self.assertEqual(checks["presence.auctionator"]["status"], "pass", "url matches still pass")
        both = by_id(self.ok("--catalog", CATALOG, "--toc-scan", self.scan(), "--collection", path)[0])
        q = both["presence.questie"]
        self.assertEqual(q["status"], "pass", "the scan decides")
        self.assertTrue(q["evidence"].endswith(f"; addonwell-collection sha256:{digest}: "
                                               "name matched but the publisher url did not"), q["evidence"])

    def test_external_owner_without_url_is_never_established_by_the_collection(self):
        path = self.collection_without(add=[{"name": "Wayfarer", "url": "https://github.com/someone/wayfarer"}])
        w = by_id(self.ok("--catalog", CATALOG, "--collection", path)[0])["presence.wayfarer"]
        self.assertEqual((w["status"], w["observed"]), ("unknown", "unknown"))
        self.assertIn("name matched", w["evidence"])
        self.assertIn("external addon with no publisher url", w["evidence"])
        cat = owner_catalog([("Ext", "https://github.com/x/ext", ["Ext"])])
        cat["features"][0]["owner"]["external"] = True  # external with a url: a url match counts
        path = self.collection_without(add=[{"name": "renamed", "url": "https://github.com/x/ext"}])
        c = self.ok("--catalog", write_json(self.path("cat.json"), cat), "--collection", path)[0]["checks"][0]
        self.assertEqual(c["status"], "pass")
        self.assertIn("listed by url", c["evidence"])

    def test_url_match_ignores_www_case_and_trailing_slash(self):
        with open(COLLECTION, encoding="utf-8") as fh:
            coll = json.load(fh)
        for a in coll["addons"]:
            if a["name"] == "Auctionator":
                a["url"] = "https://curseforge.com/wow/addons/Auctionator/"
                a["name"] = "renamed"
        checks = by_id(self.ok("--catalog", CATALOG, "--collection", write_json(self.path("c.json"), coll))[0])
        self.assertEqual(checks["presence.auctionator"]["status"], "pass")

    def test_scan_decides_when_both_are_given(self):
        scan = self.scan()
        checks = by_id(self.ok("--catalog", CATALOG, "--toc-scan", scan, "--collection", COLLECTION)[0])
        w = checks["presence.wayscribe"]
        self.assertEqual(w["status"], "fail", "in the collection, but the scan has no Wayscribe folder")
        self.assertIn(f"; addonwell-collection sha256:{sha12(read(COLLECTION))}: listed by url", w["evidence"])
        self.assertTrue(w["evidence"].startswith("addon-toc scan sha256:"))

    def test_status_never_pass_or_fail_without_evidence(self):
        for argv in ((), ("--collection", COLLECTION)):
            doc, _ = self.ok("--catalog", CATALOG, *argv)
            for c in doc["checks"]:
                self.assertNotEqual(c["status"], "fail")
                if not argv:
                    self.assertEqual(c["status"], "unknown")

    def test_limits_at_exactly_30(self):
        owners = [(f"Addon {i}", f"https://github.com/x/a{i}", [f"A{i}"]) for i in range(30)]
        doc, _ = self.ok("--catalog", write_json(self.path("cat.json"), owner_catalog(owners)))
        self.assertEqual(len(doc["checks"]), 30)

    def test_shared_owner_is_one_check(self):
        owners = [("Same", "https://github.com/x/same", ["S"]), ("Same", "https://www.github.com/x/same/", ["S"])]
        cat = owner_catalog(owners)
        cat["features"][1]["owner"]["url"] = "https://github.com/x/same"
        doc, _ = self.ok("--catalog", write_json(self.path("cat.json"), cat))
        self.assertEqual([c["id"] for c in doc["checks"]], ["presence.same"])
        self.assertEqual(doc["checks"][0]["why"], "Owner of the f000 and f001 features in the catalog.")

    def test_owner_null_is_skipped(self):
        cat = owner_catalog([("A", "https://github.com/x/a", ["A"])])
        cat["features"].append({"feature": "nobody", "name": "No owner", "owner": None, "reason": "r"})
        doc, _ = self.ok("--catalog", write_json(self.path("cat.json"), cat))
        self.assertEqual(len(doc["checks"]), 1)


# ------------------------------------------------------------------ evidence grammar (fix 3)

def contract_limits():
    """(folder maxItems, folder maxLength, evidence maxLength, observed maxLength) from the vendored schema."""
    with open(SCHEMA_PATH, encoding="utf-8") as fh:
        schema = json.load(fh)
    folders = schema["$defs"]["addonRef"]["properties"]["folders"]
    props = schema["properties"]["checks"]["items"]["properties"]
    return folders["maxItems"], folders["items"]["maxLength"], props["evidence"]["maxLength"], props["observed"]["maxLength"]


def mem_source(doc):
    """An in-memory input (build_check reads only .doc and .short)."""
    return ac.Source("<memory>", doc, "0" * 64, None)


def mem_owner(folders, *, name="Worst", url="https://github.com/x/worst", external=False):
    raw = {"name": name, "url": url, "folders": list(folders)}
    if external:
        raw["external"] = True
    return {"ref": ae.addon_ref(raw), "features": ["f000"]}


WORST_URL = "https://github.com/x/worst"
# (collection rows, owner keywords) that give each collection code, in COLLECTION_CODES order
CODE_CASES = (([{"name": "renamed", "url": WORST_URL}], {}),
              ([{"name": "Worst", "url": "https://github.com/y/other"}], {}),
              ([{"name": "worst"}], {"url": None, "external": True}),
              ([], {"url": None, "external": True}),
              ([], {}))


class EvidenceGrammar(TempCase):
    """Review 3: evidence and observed hold only fixed phrases, counts, TOC status codes and 12-hex
    digests (observed on fail: whole catalog folder names); nothing is clipped, and an over-long
    field refuses instead (exit 2, nothing written)."""

    def setUp(self):
        super().setUp()
        self.max_folders, self.folder_len, self.evidence_max, self.observed_max = contract_limits()
        with open(os.path.join(ROOT, "contract", "v1", "addon-toc.schema.json"), encoding="utf-8") as fh:
            enums = [v for v in walk(json.load(fh)) if isinstance(v, list) and "no_toc" in v]
        self.unreadable = [s for s in enums[0] if s != "ok"]

    def long_folders(self, n=None, length=None):
        n, length = n or self.max_folders, length or self.folder_len
        return [f"{i:02d}".ljust(length, "Q") for i in range(n)]

    def test_module_has_no_clipping(self):
        with open(ac.__file__, encoding="utf-8") as fh:
            src = fh.read()
        for text in ("clip(", "..."):
            self.assertNotIn(text, src)
        self.assertNotRegex(src, r"\b_names\(")  # the old name lister (not _property_names, _schema_names)
        self.assertFalse(hasattr(ac, "clip") or hasattr(ac, "_names"))

    def test_module_limits_are_the_contract(self):
        self.assertEqual((ac.TEXT_LIMITS["evidence"], ac.TEXT_LIMITS["observed"]), (self.evidence_max, self.observed_max))
        self.assertEqual(self.unreadable, ["no_toc", "no_selected_toc", "toc_too_large"])

    def test_goldens_match_the_grammar(self):
        for path in (GOLDEN_SCAN, GOLDEN_COLLECTION, GOLDEN_NONE):
            with self.subTest(golden=os.path.basename(path)):
                for c in json.loads(read(path))["checks"]:
                    self.assertEqual(evidence_problems(c), [])
                    self.assertTrue(c["observed"] in ("unknown", "in Addonwell collection")
                                    or re.fullmatch(r"installed: (\d+) of \1 folders", c["observed"])
                                    or MISSING.fullmatch(c["observed"]), c["observed"])

    def test_review_3_case_keeps_every_fact(self):
        """Three 80-character folders matched by case only, all without a TOC, plus a collection: the
        scan digest, both counts and the collection digest and code are all there, unshortened."""
        url = "https://github.com/x/long"
        names = [f"EllesmereUIAuraBuffReminders{i}".ljust(self.folder_len, "x") for i in range(3)]
        disk = [n.upper() for n in names]
        scan = self.scan(disk, no_toc=disk)
        coll = write_json(self.path("coll.json"), {"format": "addonwell-collection", "schema_version": 1,
                                                   "game": "wow-forever", "addons": [{"name": "Long", "url": url}]})
        cat = write_json(self.path("cat.json"), owner_catalog([("Long", url, names)]))
        doc, out = self.ok("--catalog", cat, "--toc-scan", scan, "--collection", coll)
        c = doc["checks"][0]
        self.assertEqual(c["status"], "pass")
        self.assertEqual(c["observed"], "installed: 3 of 3 folders (3 by case-insensitive name)")
        self.assertEqual(c["evidence"], f"addon-toc scan sha256:{sha12(read(scan))}; found 3 of 3 folders; "
                                        f"matched by case only: 3; without a readable TOC: 3 no_toc; "
                                        f"addonwell-collection sha256:{sha12(read(coll))}: listed by url")
        for name in disk:
            self.assertNotIn(name, out)

    def test_every_collection_code(self):
        folders = self.long_folders(1)
        for code, (rows, kw) in zip(COLLECTION_CODES, CODE_CASES):
            with self.subTest(code=code):
                coll = mem_source({"addons": rows})
                c = ac.build_check(mem_owner(folders, **kw), None, coll)
                self.assertEqual(c["evidence"], f"addonwell-collection sha256:{'0' * 12}; {code}; no addon-toc scan supplied")
                scan = mem_source({"addons": [{"folder": folders[0], "status": "ok"}]})
                c = ac.build_check(mem_owner(folders, **kw), scan, coll)
                self.assertEqual(c["evidence"], f"addon-toc scan sha256:{'0' * 12}; found 1 of 1 folders; "
                                                f"addonwell-collection sha256:{'0' * 12}: {code}")
                self.assertEqual(evidence_problems(c), [])

    def test_toc_terms_have_a_fixed_order_and_omit_zero(self):
        folders = self.long_folders(5, 8)
        statuses = ["toc_too_large", "ok", "no_toc", "toc_too_large", "ok"]
        scan = mem_source({"addons": [{"folder": f, "status": s} for f, s in zip(folders, statuses)]})
        c = ac.build_check(mem_owner(folders), scan, None)
        self.assertEqual(c["evidence"], f"addon-toc scan sha256:{'0' * 12}; found 5 of 5 folders; "
                                        "without a readable TOC: 1 no_toc, 2 toc_too_large")
        scan = mem_source({"addons": [{"folder": folders[0].lower(), "status": "no_selected_toc"}]})
        c = ac.build_check(mem_owner(folders), scan, None)
        self.assertEqual((c["status"], c["evidence"]),
                         ("fail", f"addon-toc scan sha256:{'0' * 12}; found 1 of 5 folders; matched by case only: 1; "
                                  "without a readable TOC: 1 no_selected_toc"))

    def worst_check(self, split, rows, kw):
        """Every folder (max count, max length) found by case only, the unreadable statuses in counts
        `split`, the rest ok; a collection with rows."""
        folders = self.long_folders()
        statuses = [s for s, k in zip(self.unreadable, split) for _ in range(k)]
        statuses += ["ok"] * (len(folders) - len(statuses))
        scan = mem_source({"addons": [{"folder": f.lower(), "status": s} for f, s in zip(folders, statuses)]})
        return ac.build_check(mem_owner(folders, **kw), scan, mem_source({"addons": rows}))

    def test_worst_case_fits_without_clipping(self):
        """The bound, computed: 32 folders of 80 characters (the contract's maxima), all matched by case
        only, every unreadable status, each collection code. Every term's length is non-decreasing in its
        count (a zero term is omitted), so the longest evidence has all folders unreadable: every split
        of all 32 is tried with the longest code."""
        n = self.max_folders
        for code, (rows, kw) in zip(COLLECTION_CODES, CODE_CASES):
            with self.subTest(code=code):
                c = self.worst_check((10, 11, 11), rows, kw)
                self.assertTrue(c["evidence"].endswith(": " + code), c["evidence"])
                self.assertIn(f"; found {n} of {n} folders; matched by case only: {n}; ", c["evidence"])
                self.assertLessEqual(len(c["evidence"]), self.evidence_max)
                self.assertEqual(evidence_problems(c), [])
        rows, kw = CODE_CASES[max(range(len(COLLECTION_CODES)), key=lambda i: len(COLLECTION_CODES[i]))]
        splits = [(a, b, n - a - b) for a in range(n + 1) for b in range(n + 1 - a)]
        worst = max((self.worst_check(split, rows, kw)["evidence"] for split in splits), key=len)
        self.assertLessEqual(len(worst), self.evidence_max, worst)
        self.assertEqual(evidence_problems(self.worst_check((10, 11, 11), rows, kw)), [])
        c = ac.build_check(mem_owner(self.long_folders()), mem_source({"addons": []}), mem_source({"addons": []}))
        self.assertEqual(c["status"], "fail")
        self.assertLessEqual(len(c["observed"]), self.observed_max, c["observed"])
        self.assertLessEqual(len(c["evidence"]), self.evidence_max, c["evidence"])

    def test_missing_names_are_whole_and_counted(self):
        for length in (2, 30, self.folder_len):
            for n in (1, 2, 3, 4, self.max_folders):
                for m in range(1, n + 1):
                    with self.subTest(length=length, n=n, m=m):
                        folders = self.long_folders(n, length)
                        gone = set(folders[::-1][:m])
                        expected = [f for f in folders if f in gone]  # catalog order
                        scan = mem_source({"addons": [{"folder": f, "status": "ok"} for f in folders if f not in gone]})
                        c = ac.build_check(mem_owner(folders), scan, None)
                        self.assertEqual(c["status"], "fail")
                        observed = c["observed"]
                        self.assertLessEqual(len(observed), self.observed_max)
                        match = MISSING.fullmatch(observed)
                        self.assertTrue(match, observed)
                        self.assertEqual((int(match[1]), int(match[2])), (m, n))
                        shown, more = match[3].split(", "), int(match[4] or 0)
                        self.assertEqual(shown, expected[:len(shown)], "whole names, in catalog order")
                        self.assertTrue(1 <= len(shown) <= 3, observed)
                        self.assertEqual(len(shown) + more, m)
                        if len(shown) < min(3, m):  # the next whole name would not have fit
                            k = len(shown) + 1
                            tail = f" and {m - k} more" if m > k else ""
                            longer = f"missing {m} of {n} folders: {', '.join(expected[:k])}{tail}"
                            self.assertGreater(len(longer), self.observed_max)

    def test_over_long_field_refuses_with_nothing_written(self):
        with open(COLLECTION, encoding="utf-8") as fh:
            coll = json.load(fh)
        coll["addons"] = [a for a in coll["addons"] if a["name"] != "Questie"]  # Questie: not listed
        path = write_json(self.path("coll.json"), coll)
        target = write_bytes(self.path("out.json"), b"old\n")
        with mock.patch.object(ac, "NOT_LISTED", "not listed (" + "x" * self.evidence_max + ")"):
            self.refused("--catalog", CATALOG, "--collection", path, "--out", target,
                         says=("evidence", "up to 300 characters", "nothing written"))
        self.assertEqual(read(target), b"old\n")
        self.assertEqual(sorted(os.listdir(self.tmp)), ["coll.json", "out.json"])

    def test_scan_spelled_folder_names_never_reach_the_output(self):
        spelled = {"OpenMap": "oPENmAP", "Spoken": "sPOKEN", "EllesmereUIChat": "ellesmereuichat"}
        folders = [spelled.get(f, f) for f in real_folders() if f != "Questie"]
        scan = self.scan(folders, no_toc=("oPENmAP", "sPOKEN"))
        for argv in ((), ("--collection", COLLECTION)):
            with self.subTest(collection=bool(argv)):
                doc, out = self.ok("--catalog", CATALOG, "--toc-scan", scan, *argv)
                for name in spelled.values():
                    self.assertNotIn(name, out)
                checks = by_id(doc)
                self.assertTrue(checks["presence.openmap"]["evidence"].startswith(
                    f"addon-toc scan sha256:{sha12(read(scan))}; found 1 of 1 folders; matched by case only: 1; "
                    "without a readable TOC: 1 no_toc"), checks["presence.openmap"]["evidence"])
                self.assertEqual(checks["presence.questie"]["observed"], "missing 1 of 2 folders: Questie")


# ------------------------------------------------------------------ refusals

class Refusals(TempCase):
    def test_arguments(self):
        self.refused("--catalog", CATALOG, gen=False, says=("--generated-at",))
        for bad in ("2026-12-03 23:40:00Z", "2026-13-03T00:00:00Z", "2026-12-03T23:40:00+01:00", "", "now"):
            with self.subTest(gen=bad):
                self.refused("--generated-at", bad, gen=False, says=("--generated-at",))
        self.refused("--bogus", "x", says=("unknown option", "argument 3"))
        self.refused("--catalog", CATALOG, "--catalog", CATALOG, says=("more than once",))
        self.refused("--catalog", says=("--catalog",))
        self.refused("positional", says=("positional",))
        self.refused("-h")
        self.refused("--catalog", "", says=("empty",))

    def test_equals_form_is_accepted(self):
        code, out, err = run(f"--generated-at={GEN}", f"--catalog={CATALOG}")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.encode("utf-8"), read(GOLDEN_NONE))

    def test_bad_json(self):
        cases = {"not json": b"{nope", "invalid utf-8": b'{"a": "\xff"}', "duplicate key": b'{"a": 1, "a": 2}',
                 "nan": b'{"a": NaN}', "empty": b"", "not an object": b"[]"}
        for flag in ("--catalog", "--collection", "--toc-scan"):
            for what, data in cases.items():
                with self.subTest(flag=flag, case=what):
                    self.refused(*(("--catalog", CATALOG) if flag != "--catalog" else ()), flag,
                                 write_bytes(self.path("in.json"), data), says=(flag,))

    def test_wrong_format_and_version_name_both(self):
        with open(COLLECTION, encoding="utf-8") as fh:
            coll = json.load(fh)
        scan_doc = json.loads(read(self.scan()))
        # review 1 #3: the expected value is named; the found value only by its type and length
        err = self.refused("--catalog", CATALOG, "--toc-scan", COLLECTION,
                           says=("--toc-scan: format", "'addon-toc'", "found a different string (length 20)"))
        self.assertNotIn("addonwell-collection", err)
        err = self.refused("--catalog", CATALOG, "--collection", write_json(self.path("s.json"), scan_doc),
                           says=("--collection: format", "'addonwell-collection'", "found a different string (length 9)"))
        self.assertNotIn("'addon-toc'", err)
        # fix 3: a found schema_version that is an integer 0..9999 is named (MODULE §2 rule 3); a bool,
        # string, float or out-of-range number still only by its type
        for flag, doc in (("--collection", coll), ("--toc-scan", scan_doc)):
            with self.subTest(flag=flag):
                self.refused("--catalog", CATALOG, flag, write_json(self.path("v.json"), {**doc, "schema_version": 2}),
                             says=(f"{flag}: schema_version: expected 1, found 2",))
                self.refused("--catalog", CATALOG, flag, write_json(self.path("v.json"), {**doc, "schema_version": 0}),
                             says=(f"{flag}: schema_version: expected 1, found 0",))
                self.refused("--catalog", CATALOG, flag, write_json(self.path("v.json"), {**doc, "schema_version": 9999}),
                             says=(f"{flag}: schema_version: expected 1, found 9999",))
                for value, shape in ((10000, "found a different number"), (-1, "found a different number"),
                                     (True, "found a boolean"), (1.0, "found a number"), ("2", "found a string (length 1)")):
                    err = self.refused("--catalog", CATALOG, flag,
                                       write_json(self.path("v.json"), {**doc, "schema_version": value}),
                                       says=("schema_version", "expected 1", shape))
                    self.assertNotIn(f"found {value}", err)
                    self.assertNotIn(f"found {value!r}", err)
        self.refused("--catalog", CATALOG, "--toc-scan", write_json(self.path("t.json"), {**scan_doc, "schema_version": "1"}),
                     says=("schema_version", "expected 1", "found a string (length 1)"))
        err = self.refused("--catalog", CATALOG, "--collection", write_json(self.path("g.json"), {**coll, "game": "retail"}),
                           says=("game", "'wow-forever'", "found a different string (length 6)"))
        self.assertNotIn("retail", err)
        missing = dict(coll)
        del missing["format"]
        self.refused("--catalog", CATALOG, "--collection", write_json(self.path("m.json"), missing),
                     says=("expected 'addonwell-collection'", "found nothing (the field is missing)"))
        self.refused("--catalog", CATALOG, "--collection", write_json(self.path("n.json"), {**coll, "format": None}),
                     says=("expected 'addonwell-collection'", "found null"))

    def test_toc_document_must_be_a_scan(self):
        tree = make_tree(self.path("AddOns"), ["OpenMap"])
        doc = tr.build_document("addon", [tr.read_addon_folder(os.path.join(tree, "OpenMap"))])
        path = write_bytes(self.path("addon.json"), tr.render(doc).encode("utf-8"))
        self.refused("--catalog", CATALOG, "--toc-scan", path, says=("mode", "expected 'scan'", "found a different string"))

    def test_toc_scan_must_match_its_schema(self):
        doc = json.loads(read(self.scan(["OpenMap"])))
        del doc["addons"][0]["issues"]
        self.refused("--catalog", CATALOG, "--toc-scan", write_json(self.path("s.json"), doc), says=("--toc-scan",))
        doc = json.loads(read(self.scan(["OpenMap", "Questie"], name="s2.json")))
        doc["addons"][1]["folder"] = "OPENMAP"
        self.refused("--catalog", CATALOG, "--toc-scan", write_json(self.path("s3.json"), doc),
                     says=("differ only by case",))

    def test_bad_collection_rows(self):
        with open(COLLECTION, encoding="utf-8") as fh:
            coll = json.load(fh)
        for what, rows in {"not a list": {}, "row not object": ["x"], "url not string": [{"name": "a", "url": 5}],
                           "name not string": [{"name": 5}]}.items():
            with self.subTest(case=what):
                self.refused("--catalog", CATALOG, "--collection",
                             write_json(self.path("c.json"), {**coll, "addons": rows}), says=("--collection",))

    def test_bad_catalogs(self):
        good = owner_catalog([("A", "https://github.com/x/a", ["A"])])
        cases = {
            "no features": {"source": "x"},
            "feature key": {"features": [{**good["features"][0], "feature": "Bad Key"}]},
            "owner not object": {"features": [{**good["features"][0], "owner": "A"}]},
            "no url": {"features": [{**good["features"][0], "owner": {"name": "A", "folders": ["A"]}}]},
            "bad host": {"features": [{**good["features"][0], "owner": {"name": "A", "url": "https://evil.example/a",
                                                                        "folders": ["A"]}}]},
            "folder path": {"features": [{**good["features"][0], "owner": {"name": "A", "url": "https://github.com/x/a",
                                                                           "folders": ["A/B"]}}]},
            "dup folder": {"features": [{**good["features"][0], "owner": {"name": "A", "url": "https://github.com/x/a",
                                                                          "folders": ["A", "A"]}}]},
            "no folders": {"features": [{**good["features"][0], "owner": {"name": "A", "url": "https://github.com/x/a",
                                                                          "folders": []}}]},
        }
        for what, cat in cases.items():
            with self.subTest(case=what):
                self.refused("--catalog", write_json(self.path("cat.json"), cat), says=("--catalog",))

    def test_owner_field_types_are_strict(self):
        # review 1 #4: "external": "false" (a string) was accepted and emitted as external: true
        base = {"name": "A", "url": "https://github.com/x/a", "folders": ["A"], "external": False}
        cases = {
            "external string false": ({"external": "false"}, "owner.external"),
            "external string true, no url": ({"external": "true", "url": None}, "owner.external"),
            "external 0": ({"external": 0}, "owner.external"),
            "external 1": ({"external": 1}, "owner.external"),
            "external null": ({"external": None}, "owner.external"),
            "name number": ({"name": 5}, "owner.name"),
            "name list": ({"name": ["A"]}, "owner.name"),
            "url number": ({"url": 5}, "owner.url"),
            "external url number": ({"url": 5, "external": True}, "owner.url"),
            "folders string": ({"folders": "A"}, "owner.folders"),
            "folders object": ({"folders": {"A": 1}}, "owner.folders"),
            "folder number": ({"folders": ["A", 5]}, "owner.folders[1]"),
            "folder empty": ({"folders": [""]}, "owner.folders[0]"),
            "folders repeated": ({"folders": ["A", "A"]}, "owner.folders"),
        }
        for what, (change, field) in cases.items():
            with self.subTest(case=what):
                cat = owner_catalog([("A", "https://github.com/x/a", ["A"])])
                cat["features"][0]["owner"] = {**base, **change}
                target = write_bytes(self.path("out.json"), b"old\n")
                err = self.refused("--catalog", write_json(self.path("cat.json"), cat), "--out", target,
                                   says=("--catalog", "f000", field))
                self.assertNotIn("Traceback", err)
                self.assertNotIn("internal error", err)
                self.assertEqual(read(target), b"old\n")
        for external in (False, True):  # JSON booleans, and no external key at all, are accepted
            cat = owner_catalog([("A", "https://github.com/x/a", ["A"])])
            cat["features"][0]["owner"]["external"] = external
            c = self.ok("--catalog", write_json(self.path("cat.json"), cat))[0]["checks"][0]
            self.assertIs(c["addon"]["external"], external)
        del cat["features"][0]["owner"]["external"]
        c = self.ok("--catalog", write_json(self.path("cat.json"), cat))[0]["checks"][0]
        self.assertNotIn("external", c["addon"])

    def test_inconsistent_shared_owner(self):
        cat = owner_catalog([("A", "https://github.com/x/a", ["A"]), ("A", "https://github.com/x/a", ["A", "B"])])
        self.refused("--catalog", write_json(self.path("cat.json"), cat), says=("--catalog", "f000", "f001"))

    def test_id_collision(self):
        cat = owner_catalog([("Foo Bar", "https://github.com/x/a", ["A"]), ("Foo-Bar", "https://github.com/x/b", ["B"])])
        err = self.refused("--catalog", write_json(self.path("cat.json"), cat), says=("f000", "f001", "same check id"))
        self.assertNotIn("Foo", err, "owner names are input values: never echoed")

    def test_more_than_30_checks(self):
        owners = [(f"Addon {i}", f"https://github.com/x/a{i}", [f"A{i}"]) for i in range(31)]
        target = write_bytes(self.path("out.json"), b"old\n")
        self.refused("--catalog", write_json(self.path("cat.json"), owner_catalog(owners)), "--out", target,
                     says=("31", "30"))
        self.assertEqual(read(target), b"old\n")

    def test_oversized_inputs(self):
        for flag, cap in (("--collection", ac.MAX_INPUT_BYTES), ("--catalog", ac.MAX_INPUT_BYTES),
                          ("--toc-scan", ac.MAX_SCAN_BYTES)):
            with self.subTest(flag=flag):
                self.assertEqual(cap, 8 * MIB if flag == "--toc-scan" else MIB)
                data = b"{" + b" " * (cap - 1) + b"}"  # cap + 1 bytes of valid JSON
                path = write_bytes(self.path("big.json"), data)
                self.refused(*(("--catalog", CATALOG) if flag != "--catalog" else ()), flag, path,
                             says=(flag, str(cap)))

    def test_input_not_a_regular_file(self):
        self.refused("--catalog", self.tmp, says=("--catalog", "not a regular file"))
        self.refused("--catalog", CATALOG, "--collection", self.path("missing.json"), says=("--collection",))
        forbidden = self.path("config.wtf")
        write_bytes(forbidden, b"{}")
        self.refused("--catalog", CATALOG, "--collection", forbidden, says=("--collection", "CREDENTIAL_PATH_DENIED"))

    @needs_symlinks
    def test_input_symlink(self):
        link = self.path("link.json")
        os.symlink(COLLECTION, link)
        self.refused("--catalog", CATALOG, "--collection", link, says=("--collection", "symlink"))


# ------------------------------------------------------------------ output file

class OutFile(TempCase):
    def argv(self, target, catalog=CATALOG):
        return ("--catalog", catalog, "--collection", COLLECTION, "--out", target)

    def test_write_then_unchanged(self):
        target = self.path("addon-checks.json")
        code, out, err = run("--generated-at", GEN, *self.argv(target))
        self.assertEqual((code, out), (0, ""), err)
        self.assertIn("wrote 21 checks", err)
        self.assertEqual(read(target), read(GOLDEN_COLLECTION))
        old = FIXED_MTIME * 10 ** 9
        os.utime(target, ns=(old, old))
        before = os.stat(target)
        code, out, err = run("--generated-at", GEN, *self.argv(target))
        self.assertEqual((code, out), (0, ""), err)
        self.assertIn("unchanged", err)
        after = os.stat(target)
        self.assertEqual((after.st_mtime_ns, after.st_ino), (before.st_mtime_ns, before.st_ino), "not rewritten")
        self.assertEqual(os.listdir(self.tmp), ["addon-checks.json"])

    def test_changed_content_is_replaced(self):
        target = write_bytes(self.path("addon-checks.json"), b"old\n")
        code, _, err = run("--generated-at", GEN, *self.argv(target))
        self.assertEqual(code, 0, err)
        self.assertIn("wrote", err)
        self.assertEqual(read(target), read(GOLDEN_COLLECTION))
        self.assertEqual(os.listdir(self.tmp), ["addon-checks.json"])

    def test_out_is_a_directory(self):
        os.mkdir(self.path("d"))
        self.refused(*self.argv(self.path("d")), says=("--out", "directory"))

    def test_out_parent_missing(self):
        self.refused(*self.argv(self.path("no", "out.json")), says=("--out",))

    def test_out_is_an_input(self):
        cat = shutil.copy(CATALOG, self.path("cat.json"))
        before = read(cat)
        self.refused("--catalog", cat, "--out", cat, says=("--out", "input"))
        self.assertEqual(read(cat), before)

    @needs_symlinks
    def test_out_is_a_symlink(self):
        target = write_bytes(self.path("real.json"), b"old\n")
        link = self.path("link.json")
        os.symlink(target, link)
        self.refused(*self.argv(link), says=("--out", "symlink"))
        self.assertEqual(read(target), b"old\n")
        self.assertTrue(os.path.islink(link))

    @needs_symlinks
    def test_dangling_symlink_out(self):
        link = self.path("link.json")
        os.symlink(self.path("nowhere.json"), link)
        self.refused(*self.argv(link), says=("--out", "symlink"))
        self.assertFalse(os.path.exists(self.path("nowhere.json")))

    def test_replace_failure_cleans_up(self):
        target = write_bytes(self.path("addon-checks.json"), b"old\n")
        with mock.patch.object(ac.os, "replace", side_effect=OSError(errno.EIO, "I/O error")):
            self.refused(*self.argv(target), says=("--out", "write failed", os.strerror(errno.EIO)))
        self.assertEqual(read(target), b"old\n")
        self.assertEqual(os.listdir(self.tmp), ["addon-checks.json"], "temp file removed")

    def test_write_failure_cleans_up(self):
        target = self.path("addon-checks.json")
        with mock.patch.object(ac.os, "fsync", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            self.refused(*self.argv(target), says=("No space left",))
        self.assertEqual(os.listdir(self.tmp), [])

    def test_temp_file_creation_refused(self):
        target = write_bytes(self.path("addon-checks.json"), b"old\n")
        patcher, attempts = refuse_creating(ac, lambda: PermissionError(errno.EACCES, "Permission denied"))
        with patcher:  # Windows retries a PermissionError in a writable directory, up to the bound
            self.refused(*self.argv(target), says=("--out",))
        self.assertEqual(len(attempts), 16 if os.name == "nt" else 1)
        self.assertEqual(read(target), b"old\n")
        self.assertEqual(os.listdir(self.tmp), ["addon-checks.json"])

    def test_temp_name_attempts_are_bounded(self):
        target = self.path("addon-checks.json")
        patcher, attempts = refuse_creating(ac, lambda: FileExistsError(errno.EEXIST, "File exists"))
        with patcher:
            self.refused(*self.argv(target), says=("no usable temporary file name",))
        self.assertEqual(len(attempts), 16)

    def test_temp_file_is_the_guarded_mkstemp(self):
        """Round 5: the private make_temp_file copy is gone; guarded_fs.mkstemp has the same bound,
        flags (O_EXCL, O_NOFOLLOW where it exists), mode 0600 and Windows retry, and checks the
        folder and each candidate name first."""
        self.assertFalse(hasattr(ac, "make_temp_file"))
        self.assertEqual((gfs.TEMP_NAME_ATTEMPTS, gfs.TEMP_OPEN_FLAGS), (cd.TEMP_NAME_ATTEMPTS, cd.TEMP_OPEN_FLAGS))
        target = self.path("addon-checks.json")
        with mock.patch.object(gfs, "mkstemp", wraps=gfs.mkstemp) as temp:
            code, _, err = run("--generated-at", GEN, *self.argv(target))
        self.assertEqual(code, 0, err)
        temp.assert_called_once_with(self.tmp, ".addon-checks.", ".tmp", what="--out")
        if os.name != "nt":
            self.assertEqual(os.stat(target).st_mode & 0o777, 0o644, "a new --out keeps the 0644 chmod")


# Review 2 #1: never write in a WoW folder. Path parts that make a folder a WoW folder (any case).
WOW_PARTS = ("AddOns", "Interface", "WTF", "SavedVariables", "World of Warcraft", "_forever_", "_retail_",
             "_classic_", "_classic_era_", "_ptr_", "_beta_", "_classic_ptr_", "_xptr_", "_anniversary_")
NOT_WOW_PARTS = ("AddOns-backup", "Interfaces", "WTF2", "my_forever_", "_forever", "forever_", "__", "_",
                 "World of Warcraft notes", "wow", "Saved Variables", "addon-checks")


def case_variants(name):
    return sorted({name, name.lower(), name.upper(), name.swapcase()})


class WowFolderOut(TempCase):
    """--out inside a WoW folder refuses (exit 2): nothing written, no temp file, the temp-file
    helper never called, the message names --out and the rule, never the path. Reads from WoW
    folders stay allowed."""

    def argv(self, target):
        return ("--catalog", CATALOG, "--collection", COLLECTION, "--out", target)

    def tree(self):
        out = []
        for root, dirs, files in os.walk(self.tmp):
            out += [os.path.relpath(os.path.join(root, n), self.tmp) for n in dirs + files]
        return sorted(out)

    def refused_out(self, target):
        before = self.tree()
        with mock.patch.object(gfs, "mkstemp", wraps=gfs.mkstemp) as temp, \
                mock.patch.object(ac.os, "replace", wraps=ac.os.replace) as replace:
            err = self.refused(*self.argv(target), says=("--out", "WoW folder", "nothing written"))
        temp.assert_not_called()
        replace.assert_not_called()
        self.assertEqual(self.tree(), before, "no file or temp file created")
        self.assertNotIn(MARK, err.lower())
        self.assertNotIn(os.path.basename(self.tmp), err)
        return err

    def wow_dir(self, *parts):
        path = self.path(MARK + "-games", *parts)
        os.makedirs(path)
        return path

    def test_each_part_in_any_case(self):
        for part in WOW_PARTS:
            for name in case_variants(part):
                with self.subTest(part=name):
                    directory = self.wow_dir(name, "sub")
                    self.refused_out(os.path.join(directory, "addon-checks.json"))  # an ancestor
                    self.refused_out(os.path.join(os.path.dirname(directory), "addon-checks.json"))  # the parent
                    shutil.rmtree(self.path(MARK + "-games"))

    def test_a_real_wow_layout(self):
        for parts in (("World of Warcraft", "_forever_", "Interface", "AddOns", "Wayscribe"),
                      ("Program Files (x86)", "World of Warcraft", "_retail_", "WTF", "Account", "X", "SavedVariables"),
                      ("WoW", "_classic_era_", "Logs")):
            with self.subTest(parts=parts):
                self.refused_out(os.path.join(self.wow_dir(*parts), "addon-checks.json"))
                shutil.rmtree(self.path(MARK + "-games"))

    def test_existing_target_in_a_wow_folder_is_not_touched(self):
        directory = self.wow_dir("_forever_", "WTF")
        for data in (b"old\n", read(GOLDEN_COLLECTION)):  # also when the bytes would be unchanged
            with self.subTest(same=data != b"old\n"):
                target = write_bytes(os.path.join(directory, "addon-checks.json"), data)
                os.utime(target, ns=(FIXED_MTIME * 10 ** 9,) * 2)
                before = os.stat(target)
                self.refused_out(target)
                after = os.stat(target)
                self.assertEqual((after.st_ino, after.st_mtime_ns), (before.st_ino, before.st_mtime_ns))
                self.assertEqual(read(target), data)

    def test_relative_out_from_a_wow_working_directory(self):
        directory = self.wow_dir("_forever_", "Interface", "AddOns")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(directory)
        self.refused_out("addon-checks.json")
        os.chdir(self.wow_dir("plain"))
        self.refused_out(os.path.join("..", "_forever_", "WTF-not-yet", "x.json"))  # '..' into a WoW folder

    def test_both_separators(self):
        """A backslash is a separator in the rule on every OS (on Linux it would be part of one
        file name: refusing it there too keeps the rule the same on both)."""
        os.mkdir(self.path(MARK))
        for rel in ("AddOns\\addon-checks.json", "x\\_retail_\\addon-checks.json", "WTF/../WTF\\out.json"):
            with self.subTest(rel=rel):
                self.refused_out(os.path.join(self.path(MARK), rel))
        self.refused_out(self.path(MARK) + "\\Interface\\AddOns\\out.json")

    def test_windows_spellings_of_a_part(self):
        """Windows drops trailing dots and spaces from a path part and reads 'name::$INDEX_ALLOCATION'
        as the folder itself; the rule matches those spellings on every OS."""
        os.mkdir(self.path(MARK))
        for part in ("AddOns.", "AddOns ", "WTF. .", "Interface::$INDEX_ALLOCATION", "_retail_:stream"):
            with self.subTest(part=part):
                self.refused_out(os.path.join(self.path(MARK), part, "out.json"))

    @needs_symlinks
    def test_symlink_into_a_wow_folder(self):
        real = self.wow_dir("World of Warcraft", "_forever_", "Interface", "AddOns")
        for name, target in (("plain", real), ("deeper", os.path.dirname(os.path.dirname(real)))):
            with self.subTest(link=name):
                link = self.path(name)
                os.symlink(target, link, target_is_directory=True)
                self.refused_out(os.path.join(link, "addon-checks.json"))
                if name == "deeper":
                    os.mkdir(self.path("deeper", "plain-sub"))
                    self.refused_out(os.path.join(link, "plain-sub", "addon-checks.json"))
        os.mkdir(self.path("outside"))
        chain = self.path("outside", "hop")
        os.symlink(self.path("plain"), chain, target_is_directory=True)  # a link to a link
        self.refused_out(os.path.join(chain, "addon-checks.json"))

    def test_a_wow_install_root_by_its_markers(self):
        """A renamed install folder (e.g. D:\\Games\\WoW) is still a WoW folder: a folder holding
        Blizzard's .build.info or a game-flavor folder, and everything below it, refuses."""
        for marker, is_dir in ((".build.info", False), (".product.db", False), ("_forever_", True),
                               ("_retail_", True), ("Wow.exe", False), ("WowClassic.exe", False)):
            with self.subTest(marker=marker):
                root = self.wow_dir("Games-root")
                if is_dir:
                    os.mkdir(os.path.join(root, marker))
                else:
                    write_bytes(os.path.join(root, marker), b"synthetic marker\n")
                os.mkdir(os.path.join(root, "notes"))
                self.refused_out(os.path.join(root, "addon-checks.json"))
                self.refused_out(os.path.join(root, "notes", "addon-checks.json"))
                shutil.rmtree(self.path(MARK + "-games"))

    def test_similar_names_are_not_wow_folders(self):
        for part in NOT_WOW_PARTS:
            with self.subTest(part=part):
                directory = self.path(part)
                os.makedirs(directory, exist_ok=True)
                target = os.path.join(directory, "addon-checks.json")
                code, out, err = run("--generated-at", GEN, *self.argv(target))
                self.assertEqual((code, out), (0, ""), err)
                self.assertEqual(read(target), read(GOLDEN_COLLECTION))
                os.remove(target)
        os.mkdir(self.path("AddOns"))  # '..' out of a WoW-named folder: the resolved path is outside it
        code, _, err = run("--generated-at", GEN, *self.argv(self.path("AddOns", "..", "resolved.json")))
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.isfile(self.path("resolved.json")))

    def test_reads_from_wow_folders_stay_allowed(self):
        addons = self.wow_dir("World of Warcraft", "_forever_", "Interface", "AddOns")
        wtf = self.wow_dir("World of Warcraft", "_forever_", "WTF")
        scan = write_bytes(os.path.join(addons, "scan.json"), scan_bytes(self.tmp, real_folders()))
        coll = shutil.copy(COLLECTION, os.path.join(wtf, "collection.json"))
        cat = shutil.copy(CATALOG, os.path.join(wtf, "catalog.json"))
        listing = self.tree()
        target = self.path("addon-checks.json")
        code, out, err = run("--generated-at", GEN, "--catalog", cat, "--toc-scan", scan, "--collection", coll,
                             "--out", target)
        self.assertEqual((code, out), (0, ""), err)
        self.assertEqual(self.tree(), sorted(listing + ["addon-checks.json"]), "only --out was written")
        _, out = self.ok("--catalog", cat, "--collection", coll)  # stdout: nothing written anywhere
        self.assertEqual(out.encode("ascii"), read(GOLDEN_COLLECTION))

    def test_checked_again_just_before_the_replace(self):
        """The parent could be swapped for a link into a WoW folder after the first check: the rule
        runs again on the resolved parent right before os.replace; the temp file is removed."""
        target = self.path("addon-checks.json")
        with mock.patch.object(ac, "in_wow_folder", side_effect=[False, True]) as rule, \
                mock.patch.object(ac.os, "replace") as replace:
            self.refused(*self.argv(target), says=("--out", "WoW folder", "nothing written"))
        self.assertEqual(rule.call_count, 2)
        replace.assert_not_called()
        self.assertEqual(os.listdir(self.tmp), [])

    def test_unresolvable_parent_refuses(self):
        real = os.path.realpath

        def realpath(path, *a, **kw):  # only --out's folder fails to resolve (the inputs still read)
            if os.fsdecode(os.fspath(path)).startswith(self.tmp):
                raise OSError(errno.EINVAL, self.tmp)
            return real(path, *a, **kw)
        with mock.patch.object(ac.os.path, "realpath", realpath), \
                mock.patch.object(gfs, "mkstemp") as temp:
            err = self.refused(*self.argv(self.path("addon-checks.json")), says=("--out", "nothing written"))
        temp.assert_not_called()
        self.assertEqual(os.listdir(self.tmp), [])
        self.assertNotIn(self.tmp, err)

    def test_rule_function(self):
        for path in ("C:\\Games\\World of Warcraft\\_forever_\\out.json", "/mnt/c/wow/_RETAIL_/x.json",
                     "\\\\nas\\share\\wtf\\x.json", "D:/Battle.net/World Of Warcraft/x.json"):
            with self.subTest(path=path):
                self.assertTrue(ac.wow_path_parts(path), path)
        for path in ("C:\\Games\\out.json", "/home/x/addon-checks.json", "D:/Battle.net/x.json"):
            with self.subTest(clean=path):
                self.assertFalse(ac.wow_path_parts(path), path)


# ------------------------------------------------------------------ round 5: the shared credential check

# Review 4 High: a credential, token or config path named by --catalog, --toc-scan, --collection
# or --out is refused through waypoint.guarded_fs (path_deny.check_path on the given path, then
# on its resolved full path) before any open or stat. Each path is a tuple of parts under the temp
# dir; its first part is the denied component. Fake files only, made here inside the temp dir.
DENIED_FILES = tuple((name,) for name in sorted(FORBIDDEN_NAMES | {n.upper() for n in FORBIDDEN_NAMES})) + (
    ("credentials.json",), ("Credentials.JSON",), ("token.json",), ("my-secrets.json",), ("api-token",),
    (".codex", "config.toml"), (".codex", "auth.json"), (".Codex", "collection.json"))
RECORDED = ((os, "open"), (os, "lstat"), (os, "stat"), (os, "replace"), (os, "listdir"), (os, "scandir"),
            (builtins, "open"))


@contextlib.contextmanager
def recorded_fs():
    """Every path (an int fd is not one) given to the RECORDED calls while the block runs, as
    (call, path); the real calls still run."""
    calls = []
    with contextlib.ExitStack() as stack:
        for owner, name in RECORDED:
            def fake(*args, _real=getattr(owner, name), _call=f"{owner.__name__}.{name}", **kw):
                for arg in args[:2] if _call == "os.replace" else args[:1]:
                    if isinstance(arg, (str, bytes, os.PathLike)):
                        calls.append((_call, os.fsdecode(os.fspath(arg))))
                return _real(*args, **kw)
            stack.enter_context(mock.patch.object(owner, name, fake))
        yield calls


def touching(calls, part):
    return [call for call in calls if part.casefold() in call[1].casefold()]


class CredentialPaths(TempCase):
    """Round 5: every input and --out goes through the shared check (exit 2, nothing written, the
    rule named, never the path), refused before anything opens or stats the path."""

    def tree(self):
        out = []
        for root, dirs, files in os.walk(self.tmp):
            out += [os.path.relpath(os.path.join(root, n), self.tmp) for n in dirs + files]
        return sorted(out)

    def inputs(self):
        """Valid bytes per input flag, so a reader that skipped the check would succeed."""
        return {"--catalog": read(CATALOG), "--collection": read(COLLECTION),
                "--toc-scan": scan_bytes(self.tmp, real_folders())}

    def denied(self, argv, path, part, says=()):
        before = self.tree()
        with recorded_fs() as calls:
            err = self.refused(*argv, says=("CREDENTIAL_PATH_DENIED", "nothing written") + says)
        self.assertEqual(touching(calls, part), [], "refused before any open or stat")
        self.assertEqual(self.tree(), before, "nothing written, no temp file")
        self.assertNotIn(path, err)
        self.assertEqual(err.count("\n"), 1, "one stderr line")
        return err

    def test_the_shared_rule_covers_every_old_basename(self):
        """The private basename checks (lua_sv.FORBIDDEN_NAMES) are gone; path_deny covers each name."""
        for name in sorted(FORBIDDEN_NAMES):
            for spelled in (name, name.upper(), os.path.join("x", name)):
                with self.subTest(name=spelled):
                    self.assertIsNotNone(path_deny.path_rule(spelled))
        with open(ac.__file__, encoding="utf-8") as fh:
            self.assertNotRegex(fh.read(), r"basename\([^)]*\)\.lower\(\) in FORBIDDEN_NAMES")

    def test_inputs_are_refused_before_any_open(self):
        for flag, data in self.inputs().items():
            pre = () if flag == "--catalog" else ("--catalog", CATALOG)
            for parts in DENIED_FILES:
                with self.subTest(flag=flag, path=parts):
                    os.makedirs(os.path.dirname(self.path(*parts)), exist_ok=True)
                    path = write_bytes(self.path(*parts), data)
                    self.denied((*pre, flag, path), path, parts[0], says=(f"refusing {flag}:",))
                    os.remove(path)

    def test_out_is_refused_before_any_open_or_write(self):
        for parts in DENIED_FILES:
            for existing in (False, True):
                with self.subTest(path=parts, existing=existing):
                    target = self.path(*parts)
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    if existing:
                        write_bytes(target, b"old\n")
                    self.denied(("--catalog", CATALOG, "--collection", COLLECTION, "--out", target), target,
                                parts[0], says=("refusing --out:",))
                    if existing:
                        self.assertEqual(read(target), b"old\n")
                        os.remove(target)
                    else:
                        self.assertFalse(os.path.lexists(target))

    @needs_symlinks
    def test_links_resolving_into_a_codex_folder(self):
        """A plain name in a linked folder, and a file link, that resolve into .codex/: refused on the
        resolved full path; nothing opens the given path or anything in .codex (resolving a path
        lstat()s its components, which is how the link is seen)."""
        codex = self.path("home", ".codex")
        os.makedirs(codex)
        linked = self.path("linked")
        os.symlink(codex, linked, target_is_directory=True)
        for flag, data in self.inputs().items():
            name = flag.strip("-") + ".json"
            write_bytes(os.path.join(codex, name), data)
            file_link = self.path(flag.strip("-") + "-link.json")
            os.symlink(os.path.join(codex, name), file_link)
            pre = () if flag == "--catalog" else ("--catalog", CATALOG)
            for path in (os.path.join(linked, name), file_link):
                with self.subTest(flag=flag, path=os.path.relpath(path, self.tmp)):
                    with recorded_fs() as calls:
                        err = self.refused(*pre, flag, path, says=(f"refusing {flag}:", "CREDENTIAL_PATH_DENIED",
                                                                   "(in the resolved full path)", "nothing written"))
                    opened = [c for c in calls if c[0] != "os.lstat"]
                    self.assertEqual(touching(opened, ".codex") + [c for c in opened if c[1] == path], [])
                    if path != file_link:
                        self.assertNotIn(("os.lstat", path), calls)
                    self.assertNotIn(path, err)
        listing = sorted(os.listdir(codex))
        for target in (os.path.join(linked, "out.json"), os.path.join(linked, "catalog.json")):
            with self.subTest(out=os.path.relpath(target, self.tmp)):
                with recorded_fs() as calls:
                    err = self.refused("--catalog", CATALOG, "--out", target,
                                       says=("refusing --out:", "CREDENTIAL_PATH_DENIED", "nothing written"))
                self.assertEqual(touching([c for c in calls if c[0] != "os.lstat"], ".codex"), [])
                self.assertEqual(sorted(os.listdir(codex)), listing, "nothing written in .codex")
                self.assertNotIn(target, err)
        self.assertEqual(read(os.path.join(codex, "catalog.json")), read(CATALOG))


class NoRawFileSystemCalls(unittest.TestCase):
    """Round 5: waypoint/addon_checks.py and scripts/addon_checks.py reach a path only through
    waypoint.guarded_fs. Allowed: open(fd, ...) on the int fd guarded_fs.mkstemp returned, and in
    _load_export (which loads our own scripts/addonwell_export.py) its spec_from_file_location and
    the two realpath calls that compare the module file (R4 owns its lint baseline line)."""

    RAW = frozenset({
        "open", "io.open", "os.open", "os.lstat", "os.stat", "os.replace", "os.rename", "os.listdir", "os.scandir",
        "os.walk", "os.mkdir", "os.makedirs", "os.path.realpath", "os.path.exists", "os.path.lexists",
        "os.path.isdir", "os.path.isfile", "os.path.islink", "os.path.samefile", "os.path.getsize",
        "os.path.getmtime", "glob.glob", "tempfile.mkstemp", "pkgutil.get_data", "sqlite3.connect",
        "importlib.util.spec_from_file_location"})
    ALLOWED_IN_LOAD_EXPORT = ("os.path.realpath", "os.path.realpath")  # R4: the source is read via read_input
    GUARDED = frozenset({"lstat", "os_open", "stat", "resolved", "lexists", "mkstemp", "replace", "unlink"})

    @staticmethod
    def dotted(node):
        parts = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        return ".".join([node.id, *reversed(parts)]) if isinstance(node, ast.Name) else None

    def calls(self, path):
        """(function name or None, dotted call, call node) for every call in the file."""
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read(), path)
        out = []

        def visit(node, where):
            for child in ast.iter_child_nodes(node):
                inner = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else where
                if isinstance(child, ast.Call):
                    out.append((where, self.dotted(child.func), child))
                visit(child, inner)
        visit(tree, None)
        return tree, out

    def test_no_raw_path_calls(self):
        for path in (ac.__file__, SCRIPT):
            with self.subTest(file=os.path.basename(os.path.dirname(path))):
                tree, calls = self.calls(path)
                raw, allowed = [], []
                for where, name, call in calls:
                    if name not in self.RAW:
                        continue
                    if name == "open" and call.args and isinstance(call.args[0], ast.Name) and call.args[0].id == "fd":
                        continue  # the int fd from guarded_fs.mkstemp
                    (allowed if where == "_load_export" else raw).append((name, call.lineno))
                self.assertEqual(raw, [])
                self.assertEqual(sorted(n for n, _ in allowed),
                                 sorted(self.ALLOWED_IN_LOAD_EXPORT) if path == ac.__file__ else [])
                for node in ast.walk(tree):  # no way around the names above: no aliases or other file modules
                    if isinstance(node, ast.ImportFrom):
                        self.assertNotIn(node.module, ("os", "os.path", "io", "builtins", "shutil", "glob",
                                                       "tempfile", "pathlib", "pkgutil", "sqlite3"))
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertNotIn(alias.name, ("io", "builtins", "shutil", "glob", "tempfile", "pathlib",
                                                          "pkgutil", "sqlite3"))
                            self.assertIsNone(alias.asname if alias.name in ("os", "os.path") else None)

    def test_guarded_calls_name_their_flag(self):
        _, calls = self.calls(ac.__file__)
        used = {}
        for _, name, call in calls:
            if name and name.startswith("gfs.") and name not in ("gfs.refusal", "gfs.CredentialPathDenied"):
                what = [k.value for k in call.keywords if k.arg == "what"]
                self.assertEqual(len(what), 1, f"line {call.lineno}: {name} without what=")
                used.setdefault(name[4:], set()).add(ast.unparse(what[0]))
        self.assertEqual(set(used), self.GUARDED)
        for name in ("resolved", "lexists", "mkstemp", "replace", "stat", "unlink"):
            self.assertEqual(used[name], {"'--out'"}, name)
        self.assertEqual((used["os_open"], used["lstat"]), ({"flag"}, {"flag", "'--out'"}))  # read_input, _out_stat


class StrictCollectionRows(TempCase):
    """Round 5 (review 4 Medium): every row of a collection's addons has "name" and "url", each a
    non-empty string that is not only whitespace. Anything else refuses (exit 2, nothing written),
    naming addons[i].key and the found type or length, never the value."""

    def collection(self, change):
        with open(COLLECTION, encoding="utf-8") as fh:
            coll = json.load(fh)
        change(coll["addons"])
        return write_json(self.path("coll.json"), coll)

    def test_bad_rows_refuse(self):
        good = {"name": "Zq Addon", "url": "https://github.com/x/zq", "channel": "stable"}
        cases = {
            "missing name": ({"url": good["url"]}, ["name: expected a non-empty string, found nothing (the field "
                                                    "is missing)"]),
            "missing url": ({"name": "Zq"}, ["url: expected a non-empty string, found nothing (the field is missing)"]),
            "missing both": ({"channel": MARK}, ["name: expected a non-empty string, found nothing",
                                                 "url: expected a non-empty string, found nothing"]),
            "null name": ({**good, "name": None}, ["name: expected a non-empty string, found null"]),
            "null url": ({**good, "url": None}, ["url: expected a non-empty string, found null"]),
            "number name": ({**good, "name": 5}, ["name: expected a non-empty string, found a number"]),
            "boolean url": ({**good, "url": True}, ["url: expected a non-empty string, found a boolean"]),
            "array url": ({**good, "url": [MARK]}, ["url: expected a non-empty string, found an array (1 items)"]),
            "object name": ({**good, "name": {MARK: MARK}}, ["name: expected a non-empty string, found an object"]),
            "empty name": ({**good, "name": ""}, ["name: expected a non-empty string, found a string (length 0)"]),
            "empty url": ({**good, "url": ""}, ["url: expected a non-empty string, found a string (length 0)"]),
            "blank name": ({**good, "name": " \t "}, ["name: expected a non-empty string, found a string (length 3)"]),
            "blank url": ({**good, "url": "  "}, ["url: expected a non-empty string, found a string (length 2)"]),
        }
        scan = self.scan()
        for what, (row, says) in cases.items():
            for flags in ((), ("--toc-scan", scan)):  # also when a scan would decide every status
                with self.subTest(case=what, scan=bool(flags)):
                    path = self.collection(lambda rows: rows.append(row))
                    target = write_bytes(self.path("out.json"), b"old\n")
                    err = self.refused("--catalog", CATALOG, *flags, "--collection", path, "--out", target,
                                       says=[f"--collection: addons[21].{s}" for s in says])
                    self.assertNotIn(MARK, err.lower())
                    self.assertNotIn("Zq", err)
                    self.assertEqual(read(target), b"old\n")
                    self.assertEqual(sorted(os.listdir(self.tmp)), ["coll.json", "out.json", "scan.json"])

    def test_review_4_row_with_only_a_matching_url(self):
        """Before round 5 this row made presence.questie pass; now it is malformed input."""
        def only_url(rows):
            i = next(i for i, row in enumerate(rows) if row["name"] == "Questie")
            rows[i] = {"url": rows[i]["url"]}
            self.index = i
        path = self.collection(only_url)
        self.refused("--catalog", CATALOG, "--collection", path,
                     says=(f"--collection: addons[{self.index}].name: expected a non-empty string, found nothing",))

    def test_real_collections_have_strict_rows(self):
        for path in (COLLECTION, os.path.join(ROOT, "pc", "addonwell-collection-2026-11-23-0919.json")):
            with self.subTest(path=os.path.relpath(path, ROOT)):
                rows = ac.load_collection(path).doc["addons"]
                self.assertEqual(len(rows), 21)
                self.assertTrue(all(isinstance(r[k], str) and r[k].strip() for r in rows for k in ("name", "url")))
        path = self.collection(lambda rows: rows.append({"name": " Padded ", "url": "https://github.com/x/padded "}))
        self.ok("--catalog", CATALOG, "--collection", path)  # surrounding spaces are not blank


# ------------------------------------------------------------------ private data

# Plain substrings the fixed fixtures and outputs must not hold either. Broader than the library
# detector (ac.private_findings), which refuses catalog text and so cannot ban words like "Users".
PRIVATE = ("C:\\", "c:\\", "/home/", "/workspace", "/tmp", "Users", "waypoint.db", "BLIZZARD", "WTF",
           "Account", ".sandbox-secrets", "auth.json")
# One sample per kind the library detector must catch (review 1 #2). Synthetic values only.
PRIVATE_SAMPLES = {
    "drive path": "C:\\Games\\x",
    "drive path, forward slash": "d:/games/x",
    "UNC path": "\\\\nas\\share",
    "/home/": "/home/someone",
    "/Users/": "/Users/someone",
    "backslash Users": "\\Users\\someone",
    "/workspace": "/workspace/x",
    "~/": "~/games",
    "WTF account folder": "WTF\\Account\\X",
    "waypoint.db": "waypoint.db",
    "BLIZZARD_CLIENT": "BLIZZARD_CLIENT_ID",
    "client_secret": "client_secret",
    "token=": "token=abc",
    # review 2 #2: key/value secret shapes, ':' or '=', any case, quoted keys, suffixed keys
    "password colon": "password: hunter2",
    "password equals, upper": "PASSWORD=hunter2",
    "db_password": "db_password = hunter2",
    "camelCase password": "userPassword:hunter2",
    "passwd": "passwd: hunter2",
    "pwd": "pwd=hunter2",
    "secret colon": "Secret: hunter2",
    "secret_key": "secret_key=hunter2",
    "api key, hyphen": "api-key: hunter2",
    "apikey": "APIKEY=hunter2",
    "bearer colon": "bearer: hunter2",
    "bearer token": "Bearer abcdef0123456789",
    "authorization header": "Authorization: Basic aHVudGVyMg",
    "private key colon": "private key: hunter2",
    "private_key equals": "private_key=hunter2",
    "private key block": "-----BEGIN RSA PRIVATE KEY-----",
    "token colon": "token: hunter2",
    "access token, JSON": '"access_token": "hunter2"',
    "credential file": "config.wtf",
    "GUID": "0123abcd-0123-4567-89ab-0123456789ab",
    "character GUID": "Player-0000-0ABC1234",
    "BattleTag-like": "Someone#12345",
    "machine name": "DESKTOP-ABC1234",
    "laptop name": "laptop-7k3m2qp",
}
CLEAN_SAMPLES = ("https://github.com/Questie/Questie", "https://www.curseforge.com/wow/addons/auctionator",
                 "SavedVariables", "Account-wide settings", "Users of the guild", "win-rate", "Note: it is 1:2",
                 "presence.ellesmereui", "addon-toc scan sha256:073541074b3a; found 14 of 14 folders",
                 "Owner of the auction_house feature in the catalog.", "Keep the private key of your choice off",
                 "a secret stash of herbs", "Token of Esteem drops here")


class NoPrivateData(TempCase):
    def hits(self, text):
        found = [p for p in PRIVATE if p in text]
        return found + ac.private_findings(text) + pc_identifier_findings(text)

    def test_detector(self):
        for what, text in PRIVATE_SAMPLES.items():
            with self.subTest(kind=what):
                self.assertTrue(ac.private_findings(f"before {text} after"), text)
                self.assertTrue(self.hits(text), text)
        for text in CLEAN_SAMPLES:
            with self.subTest(clean=text):
                self.assertEqual(ac.private_findings(text), [])
        self.assertEqual(self.hits(read(GOLDEN_NONE).decode("utf-8")), [])

    def test_library_detector_holds_the_test_suite_identifiers(self):
        """The library carries the hashed guildmate names and PC identifiers the repo's own
        privacy tests ban (the hashes only; the tests stay the source of truth)."""
        self.assertLessEqual(set(GUILDMATE_SHA256), set(ac.GUILDMATE_SHA256))
        from test_no_pc_identifiers_docs import BANNED_SHA256 as PC_SHA256
        self.assertLessEqual(set(PC_SHA256), set(ac.PC_IDENTIFIER_SHA256))
        self.assertEqual(NAME_TOKEN.pattern, "[A-Za-z0-9]+")

    def test_real_catalogs_and_collection_are_clean(self):
        for path in (SEED_CATALOG, CATALOG, COLLECTION):
            with self.subTest(path=os.path.basename(path)):
                with open(path, encoding="utf-8") as fh:
                    doc = json.load(fh)
                for f in doc.get("features", []):
                    if f.get("owner"):  # what the writer reads
                        for v in walk({k: f.get(k) for k in ("feature", "name", "reason", "owner")}):
                            if isinstance(v, str):
                                self.assertEqual(ac.private_findings(v), [], f["feature"])
                for row in doc.get("addons", []):
                    for key in ("name", "url"):
                        if isinstance(row.get(key), str):
                            self.assertEqual(ac.private_findings(row[key]), [])

    def test_fixtures(self):
        for name in sorted(os.listdir(FIX)):
            with self.subTest(fixture=name):
                self.assertEqual(self.hits(read(os.path.join(FIX, name)).decode("utf-8")), [])

    def test_outputs_never_name_an_input_path(self):
        scan = self.scan(name="Users-scan.json")
        coll = shutil.copy(COLLECTION, self.path("home-collection.json"))
        cat = shutil.copy(CATALOG, self.path("workspace-catalog.json"))
        _, out = self.ok("--catalog", cat, "--toc-scan", scan, "--collection", coll)
        self.assertEqual(self.hits(out), [])
        for part in (self.tmp, os.path.basename(self.tmp), "Users-scan", "home-collection", "workspace-catalog"):
            self.assertNotIn(part, out)
        target = self.path("out.json")
        code, out, err = run("--generated-at", GEN, "--catalog", cat, "--toc-scan", scan, "--out", target)
        self.assertEqual(code, 0, err)
        self.assertNotIn(self.tmp, err)
        self.assertNotIn(os.path.basename(self.tmp), err)


class PrivateCatalogValues(TempCase):
    """Review 1 #2: every text that reaches the output goes through ac.private_findings; a catalog
    value that looks private refuses (exit 2, nothing written), naming the feature key and the field
    and never the value."""

    def refused_catalog(self, cat, *says):
        target = write_bytes(self.path("out.json"), b"old\n")
        err = self.refused("--catalog", write_json(self.path("cat.json"), cat), "--out", target,
                           says=("--catalog", "private data", "nothing written") + says)
        self.assertEqual(read(target), b"old\n")
        self.assertEqual(sorted(os.listdir(self.tmp)), ["cat.json", "out.json"])
        return err

    def test_reason(self):
        for what, value in PRIVATE_SAMPLES.items():
            with self.subTest(kind=what):
                cat = owner_catalog([("A", "https://github.com/x/a", ["A"])])
                cat["features"][0]["reason"] = f"Turn it on. Kept in {value} for now."
                err = self.refused_catalog(cat, "feature 'f000'", "reason")
                self.assertNotIn(value, err)

    def test_reason_of_a_later_feature_of_the_same_owner(self):
        cat = owner_catalog([("A", "https://github.com/x/a", ["A"]), ("A", "https://github.com/x/a", ["A"])])
        cat["features"][1]["reason"] = "See /home/someone/notes."
        err = self.refused_catalog(cat, "feature 'f001'", "reason")
        self.assertNotIn("/home/someone", err)

    def test_owner_name(self):
        for what, value in PRIVATE_SAMPLES.items():
            with self.subTest(kind=what):
                cat = owner_catalog([(f"Addon {value}", "https://github.com/x/a", ["A"])])
                err = self.refused_catalog(cat, "feature 'f000'", "owner.name")
                self.assertNotIn(value, err)

    def test_owner_folder(self):
        for value in ("DESKTOP-ABC1234", "waypoint.db", "client_secret", "token=abc", "Player-0000-0ABC1234",
                      "0123abcd-0123-4567-89ab-0123456789ab"):
            with self.subTest(folder=value):
                cat = owner_catalog([("A", "https://github.com/x/a", ["A", value])])
                err = self.refused_catalog(cat, "feature 'f000'", "owner.folders[1]")
                self.assertNotIn(value, err)

    def test_feature_key(self):
        cat = owner_catalog([("A", "https://github.com/x/a", ["A"])])
        cat["features"][0]["feature"] = "desktop-abc1234"  # a valid key pattern that looks like a machine name
        err = self.refused_catalog(cat, "features[0].feature")
        self.assertNotIn("abc1234", err.lower())

    def test_output_fields_are_checked_too(self):
        owner = {"ref": {"name": "Fine", "url": "https://github.com/x/a", "folders": ["A"]},
                 "features": ["f000"], "reason": "fine"}
        for field, change in (("addon.name", {"name": "DESKTOP-ABC1234"}),
                              ("addon.folders[0]", {"folders": ["DESKTOP-ABC1234"]})):
            with self.subTest(field=field):
                bad = {**owner, "ref": {**owner["ref"], **change}}
                with self.assertRaises(ac.AddonChecksError) as ctx:
                    ac.build_document([bad], generated_at=GEN)
                msg = str(ctx.exception)
                self.assertIn("f000", msg)
                self.assertIn(field, msg)
                self.assertNotIn("ABC1234", msg)
        with self.assertRaises(ac.AddonChecksError) as ctx:  # why is built from the keys: a private key shows there too
            ac.build_document([{**owner, "features": ["desktop-abc12345"]}], generated_at=GEN)
        self.assertIn("why", str(ctx.exception))
        self.assertIn("feature", str(ctx.exception))
        self.assertNotIn("abc12345", str(ctx.exception).lower())
        # review 2 #2: a reason never reaches the output, so an owner dict's reason cannot leak
        doc = ac.build_document([{**owner, "reason": "kept in /Users/someone; password: hunter2"}], generated_at=GEN)
        self.assertEqual(doc["checks"][0]["why"], "Owner of the f000 feature in the catalog.")
        self.assertEqual(len(ac.build_document([owner], generated_at=GEN)["checks"]), 1)

    def test_features_without_an_owner_are_not_read(self):
        cat = owner_catalog([("A", "https://github.com/x/a", ["A"])])
        cat["features"].append({"feature": "nobody", "owner": None, "reason": "see /home/someone"})
        self.ok("--catalog", write_json(self.path("cat.json"), cat))


SECRET = "hunter2"
SECRET_FORMS = ("password: hunter2", "PASSWORD=hunter2", "passwd: hunter2", "pwd=hunter2", "secret: hunter2",
                "api_key=hunter2", "Authorization: Bearer hunter2", "bearer: hunter2", "private key: hunter2",
                "token: hunter2", '"access_token": "hunter2"')


class SecretCatalogValues(TempCase):
    """Review 2 #2: secret key/value shapes in every catalog text field the writer reads (feature
    key, feature name, reason, owner name, url, folders) refuse, naming the field and never the
    value; and `why` is a fixed template over validated feature keys, never catalog free text."""

    def refused_catalog(self, feats, field, private=True):
        target = write_bytes(self.path("out.json"), b"old\n")
        says = ("--catalog", field) + (("private data", "nothing written") if private else ())
        with mock.patch.object(gfs, "mkstemp") as temp:
            err = self.refused("--catalog", write_json(self.path("cat.json"), {"features": feats}), "--out", target,
                               says=says)
        temp.assert_not_called()
        self.assertNotIn(SECRET, err)
        self.assertEqual(read(target), b"old\n")
        self.assertEqual(sorted(os.listdir(self.tmp)), ["cat.json", "out.json"])
        return err

    def test_each_field(self):
        f0 = owner_catalog([("A", "https://github.com/x/a", ["A"])])["features"][0]
        for value in SECRET_FORMS:
            with self.subTest(value=value):
                cases = {
                    "reason": ({**f0, "reason": f"Use it. {value}"}, "reason", True),
                    "feature name": ({**f0, "name": f"Feature {value}"}, "name", True),
                    "owner name": ({**f0, "owner": {**f0["owner"], "name": f"A {value}"}}, "owner.name", True),
                    "owner url": ({**f0, "owner": {**f0["owner"], "url": f"https://github.com/x/a?{value}"}},
                                  "owner.url", False),
                    "owner url path": ({**f0, "owner": {**f0["owner"], "url": "https://github.com/x/"
                                                        + re.sub(r'[\s"]', "", value)}}, "owner.url", True),
                    "owner folder": ({**f0, "owner": {**f0["owner"], "folders": ["A", value.replace('"', "")]}},
                                     "owner.folders[1]", True),
                    "feature key": ({**f0, "feature": value}, "features[0].feature", False),
                }
                for what, (feat, field, private) in cases.items():
                    with self.subTest(field=what):
                        self.refused_catalog([feat], field, private)

    def test_feature_key_with_a_secret_name(self):
        f0 = owner_catalog([("A", "https://github.com/x/a", ["A"])])["features"][0]
        for key in ("api_key", "client_secret", "my-api-key"):
            with self.subTest(key=key):
                err = self.refused_catalog([{**f0, "feature": key}], "features[0].feature")
                self.assertNotIn(key, err)

    def test_why_is_a_template_of_the_feature_keys(self):
        marker = "Zqreason stays in the catalog"  # clean text: it would pass the detector, but is never copied
        feats = owner_catalog([("A", "https://github.com/x/a", ["A"])] * 7 + [("B", "https://github.com/x/b", ["B"])])
        for i, feat in enumerate(feats["features"]):
            feat["reason"] = f"{marker} {i}."
        doc, out = self.ok("--catalog", write_json(self.path("cat.json"), feats))
        self.assertNotIn("Zqreason", out)
        whys = {c["id"]: c["why"] for c in doc["checks"]}
        self.assertEqual(whys["presence.b"], "Owner of the f007 feature in the catalog.")
        self.assertEqual(whys["presence.a"], "Owner of the f000, f001, f002, f003 and 3 more features in the catalog.")
        two = owner_catalog([("A", "https://github.com/x/a", ["A"])] * 5)
        doc, _ = self.ok("--catalog", write_json(self.path("cat.json"), two))
        self.assertEqual(doc["checks"][0]["why"], "Owner of the f000, f001, f002, f003 and f004 features in the catalog.")

    def test_why_fits_the_schema_with_the_longest_keys(self):
        keys = [f"{i}{'k' * 79}" for i in range(9)]
        owner = {"ref": {"name": "A", "url": "https://github.com/x/a", "folders": ["A"]}, "features": keys}
        doc = ac.build_document([owner], generated_at=GEN)
        why = doc["checks"][0]["why"]
        self.assertLessEqual(len(why), 500)
        self.assertTrue(why.endswith(" and 5 more features in the catalog."), why)
        self.assertFalse(why.endswith("..."), "never clipped mid-key")
        ac.render(doc)

    def test_goldens_carry_no_catalog_reason(self):
        with open(CATALOG, encoding="utf-8") as fh:
            reasons = [f["reason"] for f in json.load(fh)["features"] if f.get("owner") and f.get("reason")]
        for golden in (GOLDEN_SCAN, GOLDEN_COLLECTION, GOLDEN_NONE):
            with self.subTest(golden=os.path.basename(golden)):
                doc = json.loads(read(golden))
                for check in doc["checks"]:
                    keys = check["why"].removeprefix("Owner of the ").split(" feature")[0]
                    self.assertIn(check["feature"], keys)
                    self.assertRegex(check["why"], r"^Owner of the [a-z0-9_, -]+(?: and [a-z0-9_-]+)? features? "
                                                   r"in the catalog\.$")
                text = read(golden).decode("utf-8")
                for reason in reasons:
                    self.assertNotIn(" ".join(reason.split())[:40], text)


MARK = "zqprivate"  # in every injected value; never in any stderr line
PC_LIKE = (f"C:\\Users\\{MARK}\\WTF\\Account", f"/home/{MARK}/waypoint.db", f"\\\\{MARK}-host\\share",
           f"DESKTOP-{MARK.upper()}1", f"~/{MARK}/BLIZZARD_CLIENT_SECRET")


class NoValuesInMessages(TempCase):
    """Review 1 #3: no refusal or stderr line holds an input value or input path: it names the
    argument or input kind and the JSON field path; a value only by its type, length or the
    expected shape."""

    def clean(self, err):
        self.assertTrue(err.startswith(REFUSED), err)
        self.assertNotIn(MARK, err.lower(), err)
        for value in PC_LIKE:
            self.assertNotIn(value, err)
        self.assertNotIn(self.tmp, err)
        self.assertNotIn("Traceback", err)
        return err

    def bad(self, *argv, says=(), gen=True):
        return self.clean(self.refused(*argv, says=says, gen=gen))

    def docs(self):
        with open(COLLECTION, encoding="utf-8") as fh:
            coll = json.load(fh)
        return coll, json.loads(read(self.scan(["OpenMap", "Questie"])))

    def test_arguments(self):
        for value in PC_LIKE:
            with self.subTest(value=value):
                self.bad("--generated-at", value, gen=False, says=("--generated-at", "expected ISO-8601 UTC"))
                self.bad("--catalog", CATALOG, value, says=("positional",))
                self.bad("--catalog", "-" + value, says=("--catalog", "looks like an option"))
                self.bad("--" + value, "x", says=("unknown option",))
                self.bad(f"--{MARK}={value}", says=("unknown option",))
        self.bad("--generated-at", f"2026-12-03T23:40:00Z{MARK}", gen=False, says=("--generated-at",))

    def test_input_paths(self):
        missing = self.path(MARK, "x.json")
        for flag in ("--catalog", "--collection", "--toc-scan"):
            with self.subTest(flag=flag):
                pre = () if flag == "--catalog" else ("--catalog", CATALOG)
                self.bad(*pre, flag, missing, says=(flag, "cannot read"))
                os.makedirs(self.path(MARK + "-dir"), exist_ok=True)
                self.bad(*pre, flag, self.path(MARK + "-dir"), says=(flag, "directory"))
                bad = write_bytes(self.path(MARK + ".json"), b"{nope")
                self.bad(*pre, flag, bad, says=(flag, "not JSON"))
                dup = write_bytes(self.path("dup.json"), f'{{"{MARK}": 1, "{MARK}": 2}}'.encode())
                self.bad(*pre, flag, dup, says=(flag, "duplicate"))
                for value in PC_LIKE:  # an object key that is a PC path
                    data = json.dumps({value: 1}).encode()
                    dup = write_bytes(self.path("dup2.json"), data[:-1] + b", " + data[1:])
                    self.bad(*pre, flag, dup, says=(flag, "duplicate"))

    def test_document_fields(self):
        coll, scan = self.docs()
        for value in PC_LIKE:
            with self.subTest(value=value):
                for key in ("format", "schema_version", "game"):
                    self.bad("--catalog", CATALOG, "--collection", write_json(self.path("c.json"), {**coll, key: value}),
                             says=("--collection: " + key, "found a"))
                for key in ("format", "schema_version", "mode"):
                    self.bad("--catalog", CATALOG, "--toc-scan", write_json(self.path("s.json"), {**scan, key: value}),
                             says=("--toc-scan: " + key, "found a"))
                self.bad("--catalog", CATALOG, "--collection",
                         write_json(self.path("c.json"), {**coll, "addons": [value]}), says=("addons[0]",))

    def test_scan_folder_names(self):
        _, scan = self.docs()
        for value in PC_LIKE:
            with self.subTest(value=value):
                if "/" in value or "\\" in value:  # a folder value that breaks the addon-toc schema
                    doc = json.loads(json.dumps(scan))
                    doc["addons"][0]["folder"] = value
                    self.bad("--catalog", CATALOG, "--toc-scan", write_json(self.path("s.json"), doc),
                             says=("--toc-scan", "addon-toc"))
                doc = json.loads(json.dumps(scan))
                doc["addons"][0][value] = 1  # an unexpected property named like a path
                self.bad("--catalog", CATALOG, "--toc-scan", write_json(self.path("s.json"), doc),
                         says=("--toc-scan", "addon-toc"))
        doc = json.loads(json.dumps(scan))
        doc["addons"][0]["folder"], doc["addons"][1]["folder"] = f"{MARK}Folder", f"{MARK.upper()}FOLDER"
        doc["addons"].sort(key=lambda r: r["folder"])
        self.bad("--catalog", CATALOG, "--toc-scan", write_json(self.path("s.json"), doc),
                 says=("differ only by case", "addons[0].folder", "addons[1].folder"))

    def test_catalog_fields(self):
        base = owner_catalog([("A", "https://github.com/x/a", ["A"])])
        f0 = base["features"][0]
        for value in PC_LIKE:
            with self.subTest(value=value):
                cases = {
                    "feature key": ([{**f0, "feature": value}], "features[0].feature"),
                    "feature key, valid pattern": ([{**f0, "feature": f"desktop-{MARK}"}], "features[0].feature"),
                    "duplicate key": ([{**f0, "feature": f"k-{MARK}"}, {**f0, "feature": f"k-{MARK}"}],
                                      "features[1].feature"),
                    "owner": ([{**f0, "owner": value}], "owner"),
                    "owner name": ([{**f0, "owner": {**f0["owner"], "name": value}}], "owner.name"),
                    "owner url": ([{**f0, "owner": {**f0["owner"], "url": value}}], "owner.url"),
                    "external url": ([{**f0, "owner": {**f0["owner"], "url": value, "external": True}}], "owner.url"),
                    "owner external": ([{**f0, "owner": {**f0["owner"], "external": value}}], "owner.external"),
                    "owner folder": ([{**f0, "owner": {**f0["owner"], "folders": [value]}}], "owner.folders[0]"),
                    "reason": ([{**f0, "reason": value}], "reason"),
                    "reason type": ([{**f0, "reason": [value]}], "reason"),
                    "same owner, other name": ([f0, {**f0, "feature": "f001",
                                                     "owner": {**f0["owner"], "name": f"A {value}"}}], "f001"),
                }
                for what, (feats, field) in cases.items():
                    with self.subTest(case=what):
                        self.bad("--catalog", write_json(self.path("cat.json"), {"features": feats}),
                                 says=("--catalog", field))
        cat = owner_catalog([(f"{MARK} a", "https://github.com/x/a", ["A"]), (f"{MARK}-a", "https://github.com/x/b", ["B"])])
        self.bad("--catalog", write_json(self.path("cat.json"), cat), says=("same check id",))

    def test_out_path(self):
        os.mkdir(self.path(MARK + "-dir"))
        self.bad("--catalog", CATALOG, "--out", self.path(MARK + "-dir"), says=("--out", "directory"))
        self.bad("--catalog", CATALOG, "--out", self.path(MARK, "out.json"), says=("--out",))
        cat = shutil.copy(CATALOG, self.path(MARK + ".json"))
        self.bad("--catalog", cat, "--out", cat, says=("--out", "input"))
        target = self.path(MARK + "-out.json")
        with mock.patch.object(ac.os, "replace", side_effect=OSError(errno.EIO, f"I/O error on {target}", target)):
            self.bad("--catalog", CATALOG, "--out", target, says=("--out", "write failed"))
        with mock.patch.object(gfs, "mkstemp", side_effect=PermissionError(errno.EACCES, target, target)):
            self.bad("--catalog", CATALOG, "--out", target, says=("--out", "temporary file"))
        with mock.patch.object(gfs, "mkstemp", side_effect=ValueError(target)):
            self.bad("--catalog", CATALOG, "--out", target, says=("--out", "temporary file"))
        with mock.patch.object(ac.os, "fsync", side_effect=OSError(f"no errno, {target}")):
            self.bad("--catalog", CATALOG, "--out", target, says=("--out", "write failed"))
        self.assertEqual(sorted(os.listdir(self.tmp)), [MARK + "-dir", MARK + ".json"])

    def test_validator_and_internal_messages(self):
        for value in PC_LIKE:
            with self.subTest(value=value):
                msg = f"checks[0].addon.name: {value!r} is not allowed"
                with mock.patch.object(ae, "validate_document", return_value=[msg]):
                    self.bad("--catalog", CATALOG, says=("checks[0].addon.name",))
                with mock.patch.object(ae, "validate_with_jsonschema", return_value=[f"checks/0/addon/name: {value!r}"]):
                    self.bad("--catalog", CATALOG, says=("checks/0/addon/name",))
                with mock.patch.object(ae, "validate_with_jsonschema", return_value=[f"{value}/x: {value!r}"]):
                    self.bad("--catalog", CATALOG, says=("output failed its schema",))
                with mock.patch.object(ac, "build_document", side_effect=RuntimeError(value)):
                    self.bad("--catalog", CATALOG, says=("internal error", "RuntimeError"))
                with mock.patch.object(ac, "build_document", side_effect=OSError(errno.EIO, value, value)):
                    self.bad("--catalog", CATALOG, says=("internal error",))

    def test_sources_never_format_an_input_value(self):
        """Every refusal message is built from constants, option names, JSON paths, counts and
        types: no f-string in the module interpolates a raw input value through repr/str."""
        with open(ac.__file__, encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn("_shown(", src)
        self.assertNotIn("tr.why(", src)
        self.assertNotIn("str(exc)", src)


if __name__ == "__main__":
    unittest.main()
