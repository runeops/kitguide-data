"""KGD-wtf-roster-discovery-v1 (LED-54): waypoint.wtf_roster, read-only roster discovery from WTF folder names
(docs/wtf-roster.md). Synthetic temp trees only (ACCT_A, ACCT_B, Alpha, Beta, Goldfix, TestChar)."""
import builtins, os, stat, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT]

from waypoint import guarded_fs, wtf_roster as wr  # noqa: E402


def can_symlink():
    with tempfile.TemporaryDirectory() as d:
        try:
            os.symlink(d, os.path.join(d, "probe"), target_is_directory=True)
            return True
        except (OSError, NotImplementedError):
            return False


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.wtf = self.p("WTF")

    def p(self, *parts):
        return os.path.join(self.root, *parts)

    def mk(self, *parts):
        path = os.path.join(self.wtf, *parts)
        os.makedirs(path, exist_ok=True)
        return path

    def touch(self, *parts):
        path = os.path.join(self.wtf, *parts)
        with open(path, "w", encoding="utf-8") as f:
            f.write("synthetic")
        return path

    def standard(self):
        for parts in (("Account", "ACCT_A", "1001", "Alpha"), ("Account", "ACCT_A", "1001", "Goldfix"),
                      ("Account", "ACCT_A", "1002", "Beta"), ("Account", "ACCT_B", "1001", "Alpha"),
                      ("Account", "ACCT_B", "1001", "TestChar")):
            self.mk(*parts)
        return ("Alpha", "Beta", "Goldfix", "TestChar")

    def refused(self, root=None):
        with self.assertRaises(wr.WtfRosterError) as cm:
            wr.discover_characters(self.wtf if root is None else root)
        text = str(cm.exception)
        for leak in (self.root, "ACCT_A", "ACCT_B", "Alpha", "Beta", "Goldfix", "TestChar"):
            self.assertNotIn(leak, text)
        return text


class Discovery(Base):
    def test_nested_layout_gives_sorted_deduplicated_opaque_keys(self):
        want = self.standard()
        got = wr.discover_characters(self.wtf)
        self.assertIsInstance(got, tuple)
        self.assertEqual(got, want)
        self.assertEqual(wr.discover_characters(os.fsencode(self.wtf)), want)

    def test_skips_savedvariables_non_numeric_realm_dirs_and_files(self):
        want = self.standard()
        for parts in (("Account", "ACCT_A", "SavedVariables"), ("Account", "ACCT_A", "realmname", "Ghost"),
                      ("Account", "ACCT_A", "1001", "Alpha", "SavedVariables"), ("Account", "ACCT_A", "12a", "Ghost")):
            self.mk(*parts)
        for parts in (("Config.wtf",), ("Account", "config-cache.wtf"), ("Account", "ACCT_A", "auth.json"),
                      ("Account", "ACCT_A", "1001", "Config.wtf"), ("Account", "ACCT_A", "1001", "Alpha", "x.lua")):
            self.touch(*parts)
        self.assertEqual(wr.discover_characters(self.wtf), want)

    def test_no_file_is_ever_opened(self):
        want = self.standard()
        for parts in (("Config.wtf",), ("Account", "ACCT_A", "config-cache.wtf"), ("Account", "ACCT_A", "1001", "auth.json")):
            self.touch(*parts)
        opened = []
        real_open, real_os_open = builtins.open, os.open

        def spy_open(file, *a, **k):
            opened.append(os.fsdecode(file) if not isinstance(file, int) else "")
            return real_open(file, *a, **k)

        def spy_os_open(file, *a, **k):
            opened.append(os.fsdecode(file))
            return real_os_open(file, *a, **k)

        with mock.patch("builtins.open", spy_open), mock.patch("os.open", spy_os_open), \
                mock.patch.object(guarded_fs, "open", spy_open):
            self.assertEqual(wr.discover_characters(self.wtf), want)
        self.assertEqual([p for p in opened if p.startswith(self.root)], [])

    def test_missing_or_non_directory_roots_are_refused_with_one_fixed_text(self):
        texts = {self.refused(self.p("absent"))}
        self.mk(); self.touch("afile")
        texts.add(self.refused(self.p("WTF", "afile")))
        self.mk("Account2")
        texts.add(self.refused())  # WTF exists, Account missing
        self.touch("Account")
        texts.add(self.refused())  # Account is a file
        texts.add(self.refused(123))
        self.assertEqual(len(texts), 1)
        self.assertTrue(issubclass(wr.WtfRosterError, ValueError))

    def test_empty_account_folder_gives_no_characters(self):
        self.mk("Account")
        self.assertEqual(wr.discover_characters(self.wtf), ())

    def test_invalid_character_folder_names_are_refused(self):
        leading = self.mk("Account", "ACCT_A", "1001", " Alpha")  # a leading space: NTFS can hold it, made on disk
        self.refused()
        os.rmdir(leading)  # clean base tree, so each listed name below is refused on its own
        # Names NTFS cannot hold as written are listed via a patched guarded_fs.scandir: same on Linux and Windows.
        real, realm = guarded_fs.scandir, self.mk("Account", "ACCT_A", "1001")

        class Listed:  # guarded_fs.Scan's context manager, plus one extra listed folder
            def __init__(self, scan, bad):
                self.entries = list(scan) + [mock.Mock(name=bad, **{"stat.return_value":
                                                                  mock.Mock(st_mode=stat.S_IFDIR | 0o755, st_file_attributes=0)})]
                self.entries[-1].name = bad
                scan.close()

            def __enter__(self):
                return self.entries

            def __exit__(self, *exc):
                pass

        for bad in ("", "   ", "...", "Alpha ", "Alpha.", "Al" + chr(92) + "pha", "Al/pha", "Al\x01pha", "Al\u0080pha"):
            with self.subTest(bad=repr(bad)):
                listing = lambda path, **kw: Listed(real(path, **kw), bad) if os.path.basename(path) == "1001" else real(path, **kw)
                with mock.patch.object(guarded_fs, "scandir", listing):
                    self.refused()

    def test_link_check_treats_missing_file_attributes_as_no_reparse_point(self):
        self.assertFalse(wr._is_link(mock.Mock(st_mode=stat.S_IFDIR | 0o755, st_file_attributes=None)))
        self.assertTrue(wr._is_link(mock.Mock(st_mode=stat.S_IFDIR | 0o755, st_file_attributes=0x400)))

    def test_limits_fail_closed(self):
        self.standard()
        for attr in ("MAX_ACCOUNTS", "MAX_REALM_DIRS", "MAX_CHARACTERS"):
            with self.subTest(attr=attr), mock.patch.object(wr, attr, 1):
                self.refused()

    def test_denied_wtf_root_is_refused_with_fixed_text(self):
        denied = self.p("secrets", "WTF")
        os.makedirs(os.path.join(denied, "Account"))
        self.refused(denied)


class LinkCases:
    """The link refusal cases, shared by Links and Junctions (each keeps its own class skip)."""
    def levels(self):
        return {"wtf_root": (), "Account": ("Account",), "acct": ("Account", "ACCT_A"),
                "realm": ("Account", "ACCT_A", "1001"), "char": ("Account", "ACCT_A", "1001", "Alpha")}

    def link(self, parts, dangling):
        target = self.p("link-target")
        os.makedirs(target, exist_ok=True)
        path = self.wtf if not parts else os.path.join(self.wtf, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.lexists(path):
            if os.path.isdir(path):
                import shutil
                shutil.rmtree(path)
            else:
                os.remove(path)
        os.symlink(target if not dangling else self.p("gone"), path, target_is_directory=True)

    def test_symlink_at_every_level_is_refused(self):
        for level, parts in self.levels().items():
            for dangling in (False, True):
                with self.subTest(level=level, dangling=dangling):
                    self.setUp()
                    self.standard()
                    self.link(parts, dangling)
                    self.refused()

    def test_skipped_level_symlink_is_refused_too(self):
        self.standard()
        self.link(("Account", "ACCT_A", "SavedVariables"), True)
        self.refused()


@unittest.skipUnless(can_symlink(), "symlinks cannot be created here")
class Links(LinkCases, Base):
    pass


@unittest.skipUnless(os.name == "nt", "junctions are Windows only")
class Junctions(LinkCases, Base):  # not Links: a Windows account that cannot make symlinks can still make junctions
    def link(self, parts, dangling):
        import _winapi
        if not hasattr(_winapi, "CreateJunction"):
            self.skipTest("_winapi.CreateJunction not available")
        target = self.p("junction-target")
        os.makedirs(target, exist_ok=True)
        path = self.wtf if not parts else os.path.join(self.wtf, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.lexists(path):
            import shutil
            shutil.rmtree(path)
        _winapi.CreateJunction(target, path)
        if dangling:
            import shutil
            shutil.rmtree(target)
            self.addCleanup(os.rmdir, path)


class Source(unittest.TestCase):
    def test_module_has_no_raw_file_system_calls(self):
        with open(os.path.join(ROOT, "waypoint", "wtf_roster.py"), encoding="utf-8") as f:
            text = f.read()
        for raw in ("open(", "os.listdir", "os.scandir", "os.walk", "iterdir", "read_text", "read_bytes", "pathlib",
                    "os.stat", ".write("):
            self.assertNotIn(raw, text)
        self.assertIn("guarded_fs", text)

    def test_junctions_skip_does_not_inherit_links_symlink_skip(self):
        self.assertFalse(issubclass(Junctions, Links))
        self.assertEqual(bool(getattr(Links, "__unittest_skip__", False)), not can_symlink())
        self.assertEqual(bool(getattr(Junctions, "__unittest_skip__", False)), os.name != "nt")
        for cls in (Links, Junctions):
            self.assertIn("test_symlink_at_every_level_is_refused", unittest.defaultTestLoader.getTestCaseNames(cls))


if __name__ == "__main__":
    unittest.main()
