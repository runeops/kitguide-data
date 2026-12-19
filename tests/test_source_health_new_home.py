"""KGD-source-health-new-home (Coach 5a): the PC collector reads the Kitguide app-data folder first.

%LOCALAPPDATA%\io.kitguide.desktop\changes is read when that app-data folder exists; otherwise
%LOCALAPPDATA%\io.addonwell.desktop\changes (the old home). One stderr line {"app_data_home": ...} says which
home was used ("io.kitguide.desktop", "io.addonwell.desktop" or "none"); the stdout document is unchanged.
Synthetic temp trees only: nothing here runs on or reads the PC.
"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_ps_collector_deny as base  # noqa: E402

NEW, OLD = "io.kitguide.desktop", "io.addonwell.desktop"


def job(name):
    return {"created": "2026-11-20T10:00:00Z", "entries": [
        {"id": 1, "name": name, "from_version": "1.0.0", "to_version": "1.0.1"}]}


@unittest.skipUnless(base.SHELLS, base.NO_SHELL)
class NewHome(base.TempCase):
    save = base.Collector.save
    run_collector = base.Collector.run_collector
    assert_clean = base.Collector.assert_clean
    assert_no_names = base.Collector.assert_no_names
    build = base.Collector.build

    def home(self, la, app_id, *jobs):
        changes = self.p(la, app_id, "changes")
        os.makedirs(changes, exist_ok=True)
        for j in jobs:
            base.write(os.path.join(changes, j + ".json"), job(j))
        return changes

    def run_case(self, homes):
        la, account = self.p("la"), self.p(*base.TREE)
        os.makedirs(la)
        for app_id, jobs in homes:
            self.home(la, app_id, *jobs)
        self.save(base.TREE, "Realm A", "Testa-Shaman", "1.4.0")
        return la, account

    def check(self, homes, want_home, want_jobs):
        la, account = self.run_case(homes)
        for shell in base.SHELLS:
            with self.subTest(shell=os.path.basename(shell)):
                code, out, err = self.run_collector(shell, la, account)
                self.assertEqual(code, 0, err)
                doc = json.loads(out)
                self.assertEqual(sorted(f["job"] for f in doc["addonwell"]["files"]), sorted(want_jobs))
                self.assertEqual(doc["addonwell"]["status"], "ok" if want_jobs else "missing")
                lines = [json.loads(l) for l in err.decode().splitlines() if l.strip()]
                self.assertIn({"app_data_home": want_home}, lines)
                self.assert_no_names(out, err)

    def test_new_home_is_preferred_when_both_exist(self):
        self.check(((NEW, ("new-a",)), (OLD, ("old-a", "old-b"))), NEW, ["new-a"])

    def test_old_home_is_the_fallback_when_the_new_one_is_absent(self):
        self.check(((OLD, ("old-a",)),), OLD, ["old-a"])

    def test_new_home_alone_is_read(self):
        self.check(((NEW, ("new-a",)),), NEW, ["new-a"])

    def test_neither_home_reports_none_and_missing(self):
        self.check((), "none", [])

    def test_new_home_without_changes_does_not_fall_back(self):
        la, account = self.run_case([(OLD, ("old-a",))])
        os.makedirs(self.p(la, NEW))
        for shell in base.SHELLS:
            with self.subTest(shell=os.path.basename(shell)):
                code, out, err = self.run_collector(shell, la, account)
                self.assertEqual(code, 0, err)
                self.assertEqual(json.loads(out)["addonwell"], {"status": "missing", "files": []})
                self.assertIn({"app_data_home": NEW}, [json.loads(l) for l in err.decode().splitlines() if l.strip()])

    def test_stdout_document_is_unchanged_for_the_old_home(self):
        la, account = base.Collector.build(self)  # the pinned clean tree: old home only
        for shell in base.SHELLS:
            with self.subTest(shell=os.path.basename(shell)):
                code, out, err = self.run_collector(shell, la, account)
                self.assertEqual(code, 0, err)
                self.assert_clean(out)


class Script(unittest.TestCase):
    def test_script_names_the_new_home_first(self):
        code = base.read_script()
        self.assertIn(NEW, code)
        self.assertLess(code.index(NEW + r"\changes"), code.index(OLD + r"\changes"))


if __name__ == "__main__":
    unittest.main()
