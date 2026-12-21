"""Ring 0 synthetic rehearsal for the D-027 version rows: waypoint.toc_reader.version_rows.

Synthetic fixtures only (tests/fixtures/d027_rehearsal/, invented addon names): one known version,
one expected addon that is not installed, and every "Unknown" carrying its reason. Details:
docs/d027-rehearsal.md. No network, never waypoint.db.
"""
import copy
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from waypoint import toc_reader as tr  # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "d027_rehearsal")
EXPECTED_FOLDERS = ("RehearsalKnown", "RehearsalMissing")
REASONS = ("not_installed", "no_toc", "no_selected_toc", "toc_too_large", "missing_version",
           "version_placeholder", "invalid_version")


def ok(folder, version=None, issues=()):
    return {"folder": folder, "status": "ok", "fields": {"version": version}, "issues": list(issues)}


def scan(*records):
    return {"addons": list(records)}


def issue(code, field="version"):
    return {"field": field, "code": code, "detail": "synthetic"}


class RehearsalFixture(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(tr.UNKNOWN_VERSION, "Unknown")
        self.assertEqual(tr.UNKNOWN_VERSION_REASONS, REASONS)

    def test_fixture_matches_expected_rows(self):
        doc = tr.scan_addons_dir(os.path.join(FIXTURE, "addons"))
        self.assertEqual({a["folder"]: a["status"] for a in doc["addons"]},
                         {"RehearsalKnown": "ok", "RehearsalNoVersion": "ok",
                          "RehearsalPlaceholder": "ok", "RehearsalNoToc": "no_toc"})
        with open(os.path.join(FIXTURE, "expected-version-rows.json"), encoding="utf-8") as fh:
            expected = json.load(fh)
        rows = tr.version_rows(doc, expected_folders=EXPECTED_FOLDERS)
        self.assertEqual(rows, expected)
        self.assertEqual([set(r) for r in rows], [{"folder", "version", "reason"}] * len(rows))
        for row in rows:
            self.assertTrue(row["reason"] is None or row["reason"] in REASONS, row)
            self.assertEqual(row["reason"] is None, row["version"] != "Unknown", row)

    def test_without_expected_folders_only_scanned_addons(self):
        doc = tr.scan_addons_dir(os.path.join(FIXTURE, "addons"))
        self.assertEqual([r["folder"] for r in tr.version_rows(doc)],
                         ["RehearsalKnown", "RehearsalNoToc", "RehearsalNoVersion", "RehearsalPlaceholder"])


class VersionMapping(unittest.TestCase):
    def rows(self, *records, **kw):
        return tr.version_rows(scan(*records), **kw)

    def test_unreadable_statuses_keep_their_status_as_reason(self):
        for status in ("no_toc", "no_selected_toc", "toc_too_large"):
            with self.subTest(status=status):
                rec = {"folder": "A", "status": status, "fields": None, "issues": []}
                self.assertEqual(self.rows(rec), [{"folder": "A", "version": "Unknown", "reason": status}])

    def test_version_issues(self):
        cases = [("version_placeholder", "version_placeholder"), ("duplicate_field", "invalid_version"),
                 ("value_too_long", "invalid_version"), ("conditional_value", "invalid_version"),
                 ("invalid_value", "invalid_version")]
        for code, reason in cases:
            with self.subTest(code=code):
                self.assertEqual(self.rows(ok("A", None, [issue(code)])),
                                 [{"folder": "A", "version": "Unknown", "reason": reason}])
        both = [issue("duplicate_field"), issue("version_placeholder")]
        self.assertEqual(self.rows(ok("A", None, both))[0]["reason"], "version_placeholder")
        self.assertEqual(self.rows(ok("A", None, [issue("duplicate_field", "title"), issue("invalid_value", "notes")])),
                         [{"folder": "A", "version": "Unknown", "reason": "missing_version"}])

    def test_missing_and_known_versions(self):
        for version in (None, "", "  ", "\t", "\u00a0", 5):
            with self.subTest(version=version):
                self.assertEqual(self.rows(ok("A", version))[0],
                                 {"folder": "A", "version": "Unknown", "reason": "missing_version"})
        self.assertEqual(self.rows(ok("A", "2.0-beta"))[0], {"folder": "A", "version": "2.0-beta", "reason": None})
        self.assertEqual(self.rows(ok("A", "Unknowns"))[0], {"folder": "A", "version": "Unknowns", "reason": None})

    def test_literal_unknown_version_is_invalid(self):
        for version in ("Unknown", "unknown", "UNKNOWN", " Unknown ", "\tunknown\t", "\u00a0Unknown\u00a0"):
            with self.subTest(version=version):
                self.assertEqual(self.rows(ok("A", version)),
                                 [{"folder": "A", "version": "Unknown", "reason": "invalid_version"}])

    def test_nbsp_only_version_in_a_real_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "Nb"))
            with open(os.path.join(tmp, "Nb", "Nb.toc"), "w", encoding="utf-8") as fh:
                fh.write("## Version: \u00a0\n")
            self.assertEqual(tr.version_rows(tr.scan_addons_dir(tmp)),
                             [{"folder": "Nb", "version": "Unknown", "reason": "missing_version"}])
    def test_expected_folders_missing_duplicates_and_case(self):
        rows = self.rows(ok("Beta", "1"), expected_folders=["zeta", "Alpha", "Beta", "zeta", "beta"])
        self.assertEqual(rows, [{"folder": "Alpha", "version": "Unknown", "reason": "not_installed"},
                                {"folder": "Beta", "version": "1", "reason": None},
                                {"folder": "beta", "version": "Unknown", "reason": "not_installed"},
                                {"folder": "zeta", "version": "Unknown", "reason": "not_installed"}])
        self.assertEqual(self.rows(expected_folders=iter(["B", "a"])),
                         [{"folder": "a", "version": "Unknown", "reason": "not_installed"},
                          {"folder": "B", "version": "Unknown", "reason": "not_installed"}])

    def test_input_is_not_modified(self):
        doc = scan(ok("B", "1"), {"folder": "A", "status": "no_toc", "fields": None, "issues": []})
        before = copy.deepcopy(doc)
        tr.version_rows(doc, expected_folders=["C"])
        self.assertEqual(doc, before)


class FailClosed(unittest.TestCase):
    def test_malformed_scan(self):
        bad = [None, [], "x", {}, {"addons": None}, {"addons": {}}, {"addons": ["A"]}, {"addons": [None]},
               scan({"status": "ok"}), scan({"folder": 5, "status": "ok"}), scan({"folder": "", "status": "ok"}),
               scan({"folder": "a/b", "status": "ok"}), scan({"folder": "a..b", "status": "ok"}),
               scan({"folder": "A", "status": "weird"}), scan({"folder": "A"}), scan({"folder": "A", "status": None}),
               scan(ok("A", "1"), ok("A", "2")),
               scan({"folder": "A", "status": "ok", "fields": None, "issues": []}),
               scan({"folder": "A", "status": "ok", "fields": {"version": "1"}}),
               scan({"folder": "A", "status": "ok", "fields": {"version": "1"}, "issues": "x"}),
               scan({"folder": "A", "status": "ok", "fields": {"version": "1"}, "issues": ["x"]}),
               scan(ok("A", "1", [{}])), scan(ok("A", "1", [issue("not_a_code")])),
               scan(ok("A", "1", [{"field": "version", "code": "duplicate_field", "detail": 5}])),
               scan(ok("A", "1", [{"field": "", "code": "duplicate_field", "detail": "d"}])),
               scan(ok("A", "1", [{"field": 5, "code": "duplicate_field", "detail": "d"}])),
               scan(ok("A", "1", [{"code": "duplicate_field", "detail": "d"}])),
               scan(ok("A", "1", [{"field": "version", "code": ["duplicate_field"], "detail": "d"}])),
               scan({"folder": "A", "status": "no_toc", "fields": None, "issues": [issue("duplicate_field")]}),
               scan({"folder": "A", "status": "toc_too_large", "fields": None, "issues": "x"})]
        for value in bad:
            with self.subTest(scan=value):
                with self.assertRaises(tr.TocError):
                    tr.version_rows(value)

    def test_malformed_expected_folders(self):
        for value in ("Alpha", b"Alpha", 5, None, ["a/b"], [""], [None], [".."], ["a\nb"], [["A"]]):
            with self.subTest(expected=value):
                with self.assertRaises(tr.TocError):
                    tr.version_rows(scan(ok("A", "1")), expected_folders=value)


if __name__ == "__main__":
    unittest.main()
