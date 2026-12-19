r"""KGD-source-health-new-home (Coach 5a): the PC collector reads the Kitguide app-data folder first.

%LOCALAPPDATA%\io.kitguide.desktop\changes is read when that app-data folder exists and either the old home
%LOCALAPPDATA%\io.addonwell.desktop does not exist or io.kitguide.desktop\home-migration-done.json exists;
otherwise the old home's changes folder. A new home that is a symlink/junction is refused (exit 2), never
skipped for the old home; so is a chosen old home that is a symlink/junction. One stderr line {"app_data_home": ...} says which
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
from _symlinks import can_symlink  # noqa: E402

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

    def marker(self, la):
        base.write(self.p(la, NEW, "home-migration-done.json"), {"state": "done"})

    def test_both_exist_without_the_done_marker_reads_the_old_home(self):
        self.check(((NEW, ("new-a",)), (OLD, ("old-a", "old-b"))), OLD, ["old-a", "old-b"])

    def test_both_exist_with_the_done_marker_reads_the_new_home(self):
        la, account = self.run_case(((NEW, ("new-a",)), (OLD, ("old-a", "old-b"))))
        self.marker(la)
        for shell in base.SHELLS:
            with self.subTest(shell=os.path.basename(shell)):
                code, out, err = self.run_collector(shell, la, account)
                self.assertEqual(code, 0, err)
                doc = json.loads(out)
                self.assertEqual([f["job"] for f in doc["addonwell"]["files"]], ["new-a"])
                self.assertIn({"app_data_home": NEW}, [json.loads(l) for l in err.decode().splitlines() if l.strip()])

    def test_fresh_new_home_without_old_home_or_marker_reads_the_new_home(self):
        self.check(((NEW, ("new-a",)),), NEW, ["new-a"])

    def test_old_home_is_the_fallback_when_the_new_one_is_absent(self):
        self.check(((OLD, ("old-a",)),), OLD, ["old-a"])

    def test_neither_home_reports_none_and_missing(self):
        self.check((), "none", [])

    def test_done_new_home_without_changes_does_not_fall_back(self):
        la, account = self.run_case([(OLD, ("old-a",))])
        os.makedirs(self.p(la, NEW))
        self.marker(la)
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

    def link_home(self, la, app_id, target_jobs, target_name=None):
        target = self.p(target_name or "link-target-" + app_id)
        changes = os.path.join(target, "changes")
        os.makedirs(changes, exist_ok=True)
        for j in target_jobs:
            base.write(os.path.join(changes, j + ".json"), job(j))
        os.symlink(target, self.p(la, app_id), target_is_directory=True)

    def assert_refused(self, la, account):
        for shell in base.SHELLS:
            with self.subTest(shell=os.path.basename(shell)):
                code, out, err = self.run_collector(shell, la, account)
                self.assertEqual((code, out), (2, b""))
                self.assertEqual(err, b"source-health-collect: refused: app-data folder is a junction/symlink\n")
                self.assert_no_names(out, err)

    @unittest.skipUnless(can_symlink(), "symlinks cannot be created here")
    def test_linked_new_home_is_refused_and_does_not_fall_back(self):
        la, account = self.run_case([(OLD, ("old-a",))])
        self.link_home(la, NEW, ("new-a",))
        self.assert_refused(la, account)

    @unittest.skipUnless(can_symlink(), "symlinks cannot be created here")
    def test_linked_new_home_alone_is_refused(self):
        la, account = self.run_case(())
        self.link_home(la, NEW, ("new-a",))
        self.assert_refused(la, account)

    @unittest.skipUnless(can_symlink(), "symlinks cannot be created here")
    def test_new_home_with_marker_is_read_when_the_old_home_links_to_a_denied_folder(self):
        la, account = self.run_case([(NEW, ("new-a",))])
        self.marker(la)
        self.link_home(la, OLD, ("old-a",), target_name="secret-old-home")
        for shell in base.SHELLS:
            with self.subTest(shell=os.path.basename(shell)):
                code, out, err = self.run_collector(shell, la, account)
                self.assertEqual(code, 0, err)
                doc = json.loads(out)
                self.assertEqual([f["job"] for f in doc["addonwell"]["files"]], ["new-a"])
                self.assertIn({"app_data_home": NEW}, [json.loads(l) for l in err.decode().splitlines() if l.strip()])
                self.assert_no_names(out, err)

    @unittest.skipUnless(can_symlink(), "symlinks cannot be created here")
    def test_new_home_linked_to_a_denied_folder_gets_the_junction_refusal(self):
        la, account = self.run_case([(OLD, ("old-a",))])
        self.link_home(la, NEW, ("new-a",), target_name="secret-new-home")
        self.assert_refused(la, account)

    @unittest.skipUnless(can_symlink(), "symlinks cannot be created here")
    def test_denied_account_path_wins_over_a_linked_new_home(self):
        # Fable re-plan ruling (option a): the argument checks at :107-:109 run first, independently of the app-data checks.
        la, _ = self.run_case([(OLD, ("old-a",))])
        self.link_home(la, NEW, ("new-a",))
        denied = self.p("wow", ".codex", "WTF", "Account", "ACCT")
        for shell in base.SHELLS:
            with self.subTest(shell=os.path.basename(shell)):
                self.assertEqual(self.run_collector(shell, la, denied), (2, b"", base.REFUSED))

    def dangling_link_home(self, la, app_id, junction=False):
        # A link at the home path whose target is gone: on Windows Test-Path is false for it, the link itself stays.
        target = self.p("gone-target-" + app_id)
        os.makedirs(target)
        link = self.p(la, app_id)
        if junction:
            import _winapi
            if not hasattr(_winapi, "CreateJunction"):
                self.skipTest("_winapi.CreateJunction not available")
            _winapi.CreateJunction(target, link)
            self.addCleanup(os.rmdir, link)
        else:
            os.symlink(target, link, target_is_directory=True)
        os.rmdir(target)
        self.assertTrue(os.path.lexists(link))
        self.assertFalse(os.path.exists(link))

    def check_dangling_new_home_refused(self, old_present, junction=False):
        la, account = self.run_case([(OLD, ("old-a",))] if old_present else ())
        self.dangling_link_home(la, NEW, junction=junction)
        self.assert_refused(la, account)

    @unittest.skipUnless(can_symlink(), "symlinks cannot be created here")
    def test_dangling_new_home_link_is_refused_and_does_not_fall_back(self):
        self.check_dangling_new_home_refused(old_present=True)

    @unittest.skipUnless(can_symlink(), "symlinks cannot be created here")
    def test_dangling_new_home_link_alone_is_refused(self):
        self.check_dangling_new_home_refused(old_present=False)

    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_dangling_new_home_junction_is_refused_and_does_not_fall_back(self):
        self.check_dangling_new_home_refused(old_present=True, junction=True)

    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_dangling_new_home_junction_alone_is_refused(self):
        self.check_dangling_new_home_refused(old_present=False, junction=True)

    @unittest.skipUnless(can_symlink(), "symlinks cannot be created here")
    def test_denied_account_path_wins_over_a_dangling_new_home_link(self):
        # The argument checks at :107-:109 run first, independently of the app-data checks (Fable re-plan ruling, option a).
        la, _ = self.run_case([(OLD, ("old-a",))])
        self.dangling_link_home(la, NEW)
        denied = self.p("wow", ".codex", "WTF", "Account", "ACCT")
        for shell in base.SHELLS:
            with self.subTest(shell=os.path.basename(shell)):
                self.assertEqual(self.run_collector(shell, la, denied), (2, b"", base.REFUSED))

    @unittest.skipUnless(can_symlink(), "symlinks cannot be created here")
    def test_linked_old_home_when_chosen_is_refused(self):
        la, account = self.run_case(())
        self.link_home(la, OLD, ("old-a",))
        self.assert_refused(la, account)


class Script(unittest.TestCase):
    def test_script_names_the_new_home_first(self):
        code = base.read_script()
        self.assertIn(NEW, code)
        self.assertLess(code.index(NEW), code.rindex(OLD))

    def test_argument_checks_run_before_any_app_data_probe(self):
        code = base.read_script()
        self.assertLess(code.index("if (Get-PathDenial $WowAccount)"), code.index("$newHome = Join-Path"))

    def test_new_home_link_check_does_not_rely_on_test_path(self):
        # A dangling link: Windows Test-Path is false, so the new home's link check must read the link's own attributes.
        code = base.read_script()
        start = code.index("# 1. After the argument checks above")
        block = code[start:code.index("$oldIs = Test-Path", start)]
        self.assertIn("[IO.File]::GetAttributes($newHome)", block)
        self.assertIn("if ($newLinked) { Fail 'refused: app-data folder is a junction/symlink' }", block)


if __name__ == "__main__":
    unittest.main()
