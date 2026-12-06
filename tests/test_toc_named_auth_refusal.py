"""KGD-toc-named-auth-refusal: a TOC reader target whose name is a lua_sv.FORBIDDEN_NAMES entry (any case) is
refused from the name alone, before any file system call: exit 2, nothing on stdout, ONE stderr line with no
file, component or folder name (the denied named path shape). A patched FORBIDDEN_NAMES entry (a name the deny
rule does not know) refuses the same way, and as an addon/scan TOC candidate its problem line has no name.
Other refusals keep naming their file. Synthetic temp fixtures only."""
import os, subprocess, sys, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_rails_toc_export import NAME, SCRIPT, Fixture, folded, tr, write  # noqa: E402
from waypoint.lua_sv import FORBIDDEN_NAMES  # noqa: E402

PREFIX = "REFUSED (exit 2): refusing a TOC reader path: CREDENTIAL_PATH_DENIED: "
HOLDER = "HolderAddon"
PATCHED = FORBIDDEN_NAMES | {"hidden.toc"}  # a name the deny rule does not know


class NamedCredential(Fixture):
    def setUp(self):
        super().setUp()
        self.holder = os.path.join(self.tmp, HOLDER)
        os.makedirs(self.holder)

    def assert_one_line_no_name(self, result, *names):
        code, out, err, seen = result
        self.assertEqual((code, out, err), (2, "", PREFIX + NAME + "\n"))
        self.assertEqual(seen, [], "decided from the name: nothing opened, listed or statted")
        self.assert_no_names(err)
        for name in names + (HOLDER,):
            self.assertNotIn(name.casefold(), folded(err))

    def test_each_forbidden_name_in_file_mode(self):
        for base in sorted(FORBIDDEN_NAMES):
            for name in (base, base.upper()):
                for exists in (True, False):
                    with self.subTest(name=name, exists=exists):
                        path = os.path.join(self.holder, name)
                        if exists:
                            write(path, "## Title: dummy, never read\n")
                        self.assert_one_line_no_name(self.call(tr.main, "file", path), name)
                        if exists:
                            os.remove(path)

    def test_cli_process_one_line(self):
        path = write(os.path.join(self.holder, "auth.json"), "dummy\n")
        proc = subprocess.run([sys.executable, "-B", SCRIPT, "file", path], capture_output=True)
        err = proc.stderr.decode("utf-8").replace("\r\n", "\n")
        self.assertEqual((proc.returncode, proc.stdout, err), (2, b"", PREFIX + NAME + "\n"))

    def test_patched_forbidden_name_file_mode(self):
        for exists in (True, False):
            with self.subTest(exists=exists), mock.patch.object(tr, "FORBIDDEN_NAMES", PATCHED):
                path = os.path.join(self.holder, "Hidden.toc")
                if exists:
                    write(path, "## Title: x\n")
                self.assert_one_line_no_name(self.call(tr.main, "file", path), "hidden")

    def test_patched_forbidden_candidate_is_not_named(self):
        """Unreachable with the real names (none is a *.toc candidate); a patched one shows the line."""
        self.assertFalse([n for n in FORBIDDEN_NAMES if tr.is_candidate(n)])
        write(os.path.join(self.holder, f"{HOLDER}.toc"), "## Title: t\n")
        hidden = write(os.path.join(self.holder, "Hidden.toc"), "## Title: x\n")
        expected = (f"REFUSED (exit 2): 1 problem(s):\n  {HOLDER}: a TOC candidate: "
                    "refusing to open a credential/config file\n")
        with mock.patch.object(tr, "FORBIDDEN_NAMES", PATCHED):
            for mode, arg in (("addon", self.holder), ("scan", self.tmp)):
                with self.subTest(mode=mode):
                    code, out, err, seen = self.call(tr.main, mode, arg)
                    self.assertEqual((code, out, err), (2, "", expected))
                    self.assertNotIn("hidden", err.casefold())
                    self.assert_untouched(seen, hidden)

    def test_ordinary_bad_named_file_still_named(self):
        path = write(os.path.join(self.holder, "Plain.lua"), "-- not a TOC\n")
        code, out, err, _ = self.call(tr.main, "file", path)
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, "REFUSED (exit 2): 1 problem(s):\n  'Plain.lua': not a *.toc file name\n")


if __name__ == "__main__":
    unittest.main()
