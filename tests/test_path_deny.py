"""KGD-rails-credential-deny: one shared full-path credential deny check (waypoint/path_deny.py).

Rule (docs/credential-deny.md): a path is refused when any component of the given path or of its
resolved full path (os.path.realpath: symlinks and Windows junctions followed), split on both '/'
and '\\', casefolded, equals one of DENY_NAMES or contains 'token'. Refusal is CredentialPathDenied
(a ValueError, code CREDENTIAL_PATH_DENIED) naming the rule, never the path.

Near misses that are ALLOWED by this check (documented, tested in test_near_misses_allowed):
codex, .codex2, codex.lua, auth.json.md, auth_json, Configs, config.wtf.lua, config.wtf.bak,
configwtf, credentials.json.example, credential.json, secrets, cap_sid.txt, sandbox-secrets,
tok-en, t0ken, tok_en, Mastercraft.lua, _forever_. (daily_snapshot.check_input_path keeps its
broader substring list on top, so it still refuses e.g. credential.json and secrets.)

The second half proves each wired reader refuses before any open/listdir/scandir of the target.
"""
import builtins
import contextlib
import io
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from _symlinks import needs_symlinks  # noqa: E402
from waypoint import path_deny as pd  # noqa: E402

DATE = "2026-11-25"
NAMES = (".codex", "auth.json", ".sandbox-secrets", "cap_sid", "config.wtf", "config-cache.wtf",
         "credentials.json")
NEAR_MISSES = ("codex", ".codex2", "codex.lua", "auth.json.md", "auth_json", "Configs", "config.wtf.lua",
               "config.wtf.bak", "configwtf", "credentials.json.example", "credential.json", "secrets",
               "cap_sid.txt", "sandbox-secrets", "tok-en", "t0ken", "tok_en", "Mastercraft.lua", "_forever_")
SV_TEXT = "MastercraftDB = {}\n"


def write(path, data=SV_TEXT):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(data)
    return path


def dir_link(target, link):
    os.symlink(target, link, target_is_directory=True)
    return link


class IoSpy:
    """Records the path argument of every open / os.open / os.listdir / os.scandir (passing through)."""
    TARGETS = ((builtins, "open"), (io, "open"), (os, "open"), (os, "listdir"), (os, "scandir"))

    def __init__(self):
        self.calls = []
        self._stack = contextlib.ExitStack()

    def __enter__(self):
        for mod, attr in self.TARGETS:
            original = getattr(mod, attr)

            def spy(*args, _original=original, _name=f"{mod.__name__}.{attr}", **kwargs):
                if args and isinstance(args[0], (str, bytes, os.PathLike)):
                    self.calls.append((_name, os.fsdecode(os.fspath(args[0]))))
                return _original(*args, **kwargs)
            self._stack.enter_context(mock.patch.object(mod, attr, spy))
        return self

    def __exit__(self, *exc):
        return self._stack.__exit__(*exc)

    def touched(self, root):
        """Calls whose path, resolved, is root or under it (root resolved too)."""
        real_root = os.path.normcase(os.path.realpath(root))
        out = []
        for name, path in self.calls:
            real = os.path.normcase(os.path.realpath(path))
            if real == real_root or real.startswith(real_root + os.sep):
                out.append((name, path))
        return out


class TempCase(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="deny-")
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)

    def p(self, *parts):
        return os.path.join(self.base, *parts)


# ----------------------------------------------------------------------------------------- the rule

class Rule(TempCase):
    def assertDenied(self, path, rule=None, what="--input"):
        with self.assertRaises(pd.CredentialPathDenied, msg=repr(path)) as cm:
            pd.check_path(path, what=what)
        exc = cm.exception
        self.assertIsInstance(exc, ValueError)
        self.assertEqual(exc.code, "CREDENTIAL_PATH_DENIED")
        if rule is not None:
            self.assertEqual(exc.rule, rule, repr(path))
        self.assertIn("CREDENTIAL_PATH_DENIED", str(exc))
        self.assertIn(what, str(exc))
        self.assertIn(exc.rule, str(exc))
        self.assertTrue(pd.is_denied(path), repr(path))
        return exc

    def test_constants(self):
        self.assertEqual(pd.DENY_NAMES, frozenset(NAMES))
        self.assertEqual(pd.DENY_SUBSTRINGS, ("token",))
        self.assertEqual(pd.CODE, "CREDENTIAL_PATH_DENIED")
        from waypoint import lua_sv
        old = {"config.wtf", "config-cache.wtf", "auth.json", "cap_sid", ".sandbox-secrets"}
        self.assertTrue(old <= lua_sv.FORBIDDEN_NAMES)  # never weakened
        self.assertEqual(lua_sv.FORBIDDEN_NAMES, pd.DENY_NAMES)  # one list

    def test_each_name_as_the_file(self):
        for name in NAMES:
            self.assertDenied(self.p("WTF", name), f"a path component equals {name}")

    def test_each_name_as_an_ancestor_folder(self):
        for name in NAMES:
            self.assertDenied(self.p(name, "inner", "x.lua"), f"a path component equals {name}")
        self.assertDenied(os.path.join(".codex", "config.toml"), "a path component equals .codex")
        self.assertDenied("x/.CODEX/y.lua", "a path component equals .codex")

    def test_case_variants(self):
        for name, rule in (("CONFIG.WTF", "config.wtf"), ("Auth.Json", "auth.json"),
                           ("Config-Cache.WTF", "config-cache.wtf"), ("CREDENTIALS.JSON", "credentials.json"),
                           ("Cap_Sid", "cap_sid"), (".Sandbox-Secrets", ".sandbox-secrets"), (".CoDeX", ".codex")):
            self.assertDenied(self.p(name), f"a path component equals {rule}")

    def test_token_components(self):
        for path in ("token.json", "my_tokens", os.path.join("TokenCache", "x.lua"), "ACCESS_TOKEN",
                     "x/refresh-token/y.lua", "a\\TOKENS\\b"):
            self.assertDenied(self.p(path), "a path component contains token")

    def test_windows_and_unc_strings_on_every_os(self):
        cases = (("C:\\Users\\x\\.codex\\a.lua", "a path component equals .codex"),
                 ("\\\\server\\share\\token\\a.lua", "a path component contains token"),
                 ("\\\\tokenserver\\share\\a.lua", "a path component contains token"),
                 ("\\\\?\\C:\\WoW\\WTF\\Config.wtf", "a path component equals config.wtf"),
                 ("C:/Users/x\\auth.json", "a path component equals auth.json"),
                 ("D:relative\\cap_sid", "a path component equals cap_sid"),
                 ("C:\\Users\\x\\AppData\\Local\\credentials.json\\", "a path component equals credentials.json"))
        for path, rule in cases:
            self.assertDenied(path, rule)

    def test_ntfs_stream_and_trailing_dot_or_space(self):
        # Win32 opens 'auth.json.' / 'auth.json ' as auth.json, and 'auth.json:s' is a stream of it.
        for path, rule in (("C:\\x\\auth.json:secret", "auth.json"), ("C:\\x\\auth.json::$DATA", "auth.json"),
                           ("C:\\x\\Config.wtf.", "config.wtf"), ("C:\\x\\Config.wtf ", "config.wtf"),
                           ("C:\\x\\.codex. \\a.lua", ".codex")):
            self.assertDenied(path, f"a path component equals {rule}")

    def test_near_misses_allowed(self):
        for name in NEAR_MISSES:
            for path in (self.p(name), self.p(name, "x.lua"), "C:\\Users\\x\\" + name + "\\a.lua"):
                pd.check_path(path, what="--input")  # no exception
                self.assertFalse(pd.is_denied(path), path)
            self.assertIsNone(pd.component_rule(name), name)

    def test_real_paths_allowed(self):
        for path in (self.base, ROOT, HERE, os.path.join(ROOT, "waypoint", "lua_sv.py"),
                     "C:\\Users\\runneradmin\\AppData\\Local\\Temp\\tmpab12\\WTF\\Account\\ACCT\\SavedVariables"
                     "\\Mastercraft.lua",
                     "X:\\WoW\\_forever_\\WTF\\Account\\ACCT", "/workspace/waypoint/pc/wtf/account"):
            pd.check_path(path, what="--input")

    def test_component_rule(self):
        self.assertEqual(pd.component_rule("Auth.Json"), "a path component equals auth.json")
        self.assertEqual(pd.component_rule("MyTokens"), "a path component contains token")
        self.assertIsNone(pd.component_rule("codex"))
        self.assertEqual(pd.components("\\\\srv\\share\\a//b\\\\c"), ["srv", "share", "a", "b", "c"])
        self.assertEqual(pd.components("C:\\x/y"), ["C:", "x", "y"])

    def test_message_never_names_the_path(self):
        exc = self.assertDenied(self.p("PrivateUserX", "ACCOUNTX", ".codex", "a.lua"))
        for bit in ("PrivateUserX", "ACCOUNTX", "a.lua", self.base):
            self.assertNotIn(bit, str(exc))
            self.assertNotIn(bit, repr(exc.args))

    def test_pathlike_and_bytes(self):
        self.assertDenied(pathlib.Path(self.p("auth.json")))
        self.assertDenied(os.fsencode(self.p("my_token")))
        pd.check_path(pathlib.Path(self.p("ok.lua")))

    def test_unresolvable_path_fails_closed(self):
        for exc in (OSError(5, "Access is denied"), ValueError("embedded null byte")):
            with mock.patch.object(pd.os.path, "realpath", side_effect=exc):
                e = self.assertDenied(self.p("ok.lua"), "the full path could not be resolved")
                self.assertTrue(e.resolved)

    def test_given_path_denied_without_any_file_system_call(self):
        boom = mock.Mock(side_effect=AssertionError("file system touched"))
        with mock.patch.object(builtins, "open", boom), mock.patch.object(os, "open", boom), \
                mock.patch.object(os, "listdir", boom), mock.patch.object(os, "scandir", boom), \
                mock.patch.object(os, "stat", boom), mock.patch.object(os, "lstat", boom), \
                mock.patch.object(os.path, "realpath", boom):
            for path in (os.path.join(".codex", "x"), "C:\\x\\token\\y", self.p("auth.json")):
                with self.assertRaises(pd.CredentialPathDenied):
                    pd.check_path(path)
        boom.assert_not_called()

    @needs_symlinks
    def test_symlinked_file_into_a_denied_folder(self):
        target = write(self.p(".codex", "real.lua"))
        link = self.p("SV", "Mastercraft.lua")
        os.makedirs(os.path.dirname(link))
        os.symlink(target, link)
        with IoSpy() as spy:
            exc = self.assertDenied(link, "a path component equals .codex")
        self.assertTrue(exc.resolved)
        self.assertIn("resolved", str(exc))
        self.assertEqual(spy.touched(self.p(".codex")), [])

    @needs_symlinks
    def test_symlinked_folder_into_a_token_folder(self):
        os.makedirs(self.p("my_tokens", "SavedVariables"))
        dir_link(self.p("my_tokens"), self.p("acct"))
        self.assertDenied(self.p("acct", "SavedVariables", "x.lua"), "a path component contains token")
        self.assertDenied(self.p("acct"), "a path component contains token")

    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_junction_into_a_denied_folder(self):
        import _winapi
        if not hasattr(_winapi, "CreateJunction"):
            self.skipTest("_winapi.CreateJunction not available")
        os.makedirs(self.p(".codex", "inner"))
        junction = self.p("Account")
        _winapi.CreateJunction(self.p(".codex"), junction)
        self.addCleanup(os.rmdir, junction)  # runs before the tree removal (cleanups are LIFO)
        self.assertDenied(os.path.join(junction, "inner", "x.lua"), "a path component equals .codex")


# ----------------------------------------------------------------------------------------- readers

class LuaSv(TempCase):
    def test_read_capped_and_parse_file_refuse_before_open(self):
        from waypoint import lua_sv
        for path in (write(self.p(".codex", "Mastercraft.lua")), write(self.p("Tokens", "Polestar.lua")),
                     write(self.p("acct", "credentials.json"))):
            for fn in (lua_sv.read_capped, lua_sv.parse_file):
                with IoSpy() as spy, self.assertRaises(lua_sv.SavedVariablesError) as cm:
                    fn(path)
                self.assertIsInstance(cm.exception, pd.CredentialPathDenied)
                self.assertEqual(spy.touched(path), [], fn.__name__)

    @needs_symlinks
    def test_symlink_into_denied_folder_refused(self):
        from waypoint import lua_sv
        target = write(self.p("tokens", "Polestar.lua"))
        os.makedirs(self.p("SV"))
        os.symlink(target, self.p("SV", "Polestar.lua"))
        with IoSpy() as spy:
            for fn in (lua_sv.read_capped, lua_sv.parse_file):
                with self.assertRaises(pd.CredentialPathDenied):
                    fn(self.p("SV", "Polestar.lua"))
        self.assertEqual(spy.touched(self.p("tokens")), [])


@needs_symlinks
class DailySnapshot(TempCase):
    def setUp(self):
        super().setUp()
        os.makedirs(self.p(".codex", "acct", "SavedVariables"))
        write(self.p(".codex", "acct", "SavedVariables", "Mastercraft.lua"))
        dir_link(self.p(".codex", "acct"), self.p("acct"))

    def test_check_input_path_resolves_links(self):
        from waypoint import daily_snapshot as ds
        with self.assertRaises(ds.InputRefused) as cm:
            ds.check_input_path(self.p("acct"), "--input")
        self.assertIsInstance(cm.exception, pd.CredentialPathDenied)
        self.assertIn("refusing --input", str(cm.exception))
        self.assertNotIn(self.base, str(cm.exception))

    def test_read_input_saved_variables_link_refused_before_listing(self):
        from waypoint import daily_snapshot as ds
        os.makedirs(self.p("my_tokens", "SV"))
        write(self.p("my_tokens", "SV", "Mastercraft.lua"))
        os.makedirs(self.p("clean"))
        dir_link(self.p("my_tokens", "SV"), self.p("clean", "SavedVariables"))
        with IoSpy() as spy, self.assertRaises(pd.CredentialPathDenied):
            ds.read_input(self.p("clean"))
        self.assertEqual(spy.touched(self.p("my_tokens")), [])

    def test_clis_exit_2(self):
        from waypoint import daily_snapshot as ds
        os.makedirs(self.p("out"))
        for fn, argv, prefix in (
                (ds.main, ["--date", DATE, "--input", self.p("acct"), "--out", self.p("out"), "--stdout"],
                 "daily_snapshot: FAILED"),
                (ds.pc_main, ["--date", DATE, "--input", self.p("acct")], "waypoint-pc: FAILED")):
            err, out = io.StringIO(), io.StringIO()
            with IoSpy() as spy, contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                code = fn(argv)
            self.assertEqual(code, 2, err.getvalue())
            self.assertIn(prefix, err.getvalue())
            self.assertIn("CREDENTIAL_PATH_DENIED", err.getvalue())
            self.assertNotIn(self.base, err.getvalue())
            self.assertEqual(out.getvalue(), "")
            self.assertEqual(spy.touched(self.p(".codex")), [])

    def test_plain_denial_from_a_reader_maps_to_exit_2(self):
        from waypoint import daily_snapshot as ds
        denial = pd.CredentialPathDenied("Wayscribe journal", "a path component equals .codex")
        for fn, argv in ((ds.main, ["--date", DATE, "--input", self.p("x"), "--out", self.p("x"), "--stdout"]),
                         (ds.pc_main, ["--date", DATE, "--input", self.p("x")])):
            err = io.StringIO()
            with mock.patch.object(ds, "build", side_effect=denial), contextlib.redirect_stderr(err):
                self.assertEqual(fn(argv), 2)
            self.assertIn("FAILED", err.getvalue())
            self.assertIn("CREDENTIAL_PATH_DENIED", err.getvalue())


class Wayscribe(TempCase):
    CHARS = (("Arcanet", "Runestorm"),)

    def journal(self, realm, root="acct"):
        return write(self.p(root, realm, "Arcanet-Runestorm", "SavedVariables", "Wayscribe.lua"), "X = {}\n")

    def test_denied_realm_folder_skipped_never_touched(self):
        from waypoint import wayscribe
        self.journal("MyTokenRealm")
        os.makedirs(self.p("acct", ".codex"))
        with IoSpy() as spy, mock.patch.object(os.path, "isfile", wraps=os.path.isfile) as isfile:
            found = wayscribe.find_journals(self.p("acct"), self.CHARS)
        self.assertEqual(found, {"Arcanet Runestorm": None})
        self.assertEqual(spy.touched(self.p("acct", "MyTokenRealm")), [])
        self.assertFalse([c for c in isfile.call_args_list if "MyTokenRealm" in str(c)])

    @needs_symlinks
    def test_input_folder_resolving_into_denied_folder_refused(self):
        from waypoint import wayscribe
        self.journal("Realm", root=".codex")
        dir_link(self.p(".codex"), self.p("acct"))
        with IoSpy() as spy:
            for fn in (lambda: wayscribe.find_journals(self.p("acct"), self.CHARS),
                       lambda: wayscribe.read_for_characters(self.p("acct"), self.CHARS, DATE)):
                with self.assertRaises(pd.CredentialPathDenied):
                    fn()
        self.assertEqual(spy.touched(self.p(".codex")), [])

    @needs_symlinks
    def test_character_folder_resolving_into_denied_folder_refused(self):
        from waypoint import wayscribe
        write(self.p("tokens", "char", "SavedVariables", "Wayscribe.lua"), "X = {}\n")
        os.makedirs(self.p("acct", "Realm"))
        dir_link(self.p("tokens", "char"), self.p("acct", "Realm", "Arcanet-Runestorm"))
        with IoSpy() as spy, self.assertRaises(pd.CredentialPathDenied):
            wayscribe.read_for_characters(self.p("acct"), self.CHARS, DATE)
        self.assertEqual(spy.touched(self.p("tokens")), [])


@needs_symlinks
class Inventory(TempCase):
    ROSTER = os.path.join(HERE, "fixtures", "inventory", "tracked_characters.json")

    def test_saved_variables_link_into_token_folder_refused(self):
        from waypoint import inventory as inv
        from waypoint.daily_snapshot import InputRefused
        write(self.p("my_tokens", "SV", "Mastercraft.lua"))
        os.makedirs(self.p("acct"))
        dir_link(self.p("my_tokens", "SV"), self.p("acct", "SavedVariables"))
        with IoSpy() as spy, self.assertRaises(InputRefused) as cm:
            inv.read_input(self.p("acct"))
        self.assertIsInstance(cm.exception, pd.CredentialPathDenied)
        self.assertEqual(spy.touched(self.p("my_tokens")), [])

    def test_crosscheck_file_into_denied_folder_is_a_refusal_not_a_warning(self):
        from waypoint import inventory as inv
        target = write(self.p(".codex", "EllesmereUIBags_Alts.lua"), "EllesmereUIBagsAltsDB = {}\n")
        os.makedirs(self.p("acct", "SavedVariables"))
        os.symlink(target, self.p("acct", "SavedVariables", "EllesmereUIBags_Alts.lua"))
        with IoSpy() as spy, self.assertRaises(pd.CredentialPathDenied):
            inv.read_input(self.p("acct"))
        self.assertEqual(spy.touched(self.p(".codex")), [])

    def test_pc_main_exit_2(self):
        from waypoint import inventory as inv
        os.makedirs(self.p(".codex", "acct", "SavedVariables"))
        dir_link(self.p(".codex", "acct"), self.p("acct"))
        err, out = io.StringIO(), io.StringIO()
        with IoSpy() as spy, contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            code = inv.pc_main(["--inventory", "--date", DATE, "--input", self.p("acct"),
                                "--tracked-characters", self.ROSTER])
        self.assertEqual(code, 2, err.getvalue())
        self.assertIn("waypoint-pc --inventory: FAILED", err.getvalue())
        self.assertIn("CREDENTIAL_PATH_DENIED", err.getvalue())
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(spy.touched(self.p(".codex")), [])


class AddonIntegrations(TempCase):
    ROSTER = (("Arcanet", "Runestorm"),)

    def build(self, inp):
        from waypoint import addon_integrations as ai
        return ai.build(DATE, inp, roster=self.ROSTER)

    def test_denied_realm_folder_skipped_never_touched(self):
        os.makedirs(self.p("acct", "SavedVariables"))
        write(self.p("acct", "TokenRealm", "Arcanet-Runestorm", "SavedVariables", "Wayscribe.lua"), "X = {}\n")
        with IoSpy() as spy:
            doc = self.build(self.p("acct"))
        self.assertEqual(doc["sources"], [])
        self.assertEqual(spy.touched(self.p("acct", "TokenRealm")), [])

    def test_open_sv_reraises_instead_of_warning(self):
        from waypoint import addon_integrations as ai
        path = write(self.p(".codex", "Questie.lua"), "QuestieConfig = {}\n")
        warnings = []
        with IoSpy() as spy, self.assertRaises(pd.CredentialPathDenied):
            ai._open_sv(path, "Questie", warnings)
        self.assertEqual(warnings, [])
        self.assertEqual(spy.touched(path), [])

    @needs_symlinks
    def test_input_link_into_denied_folder_refused(self):
        os.makedirs(self.p(".codex", "acct", "SavedVariables"))
        dir_link(self.p(".codex", "acct"), self.p("acct"))
        with IoSpy() as spy, self.assertRaises(pd.CredentialPathDenied):
            self.build(self.p("acct"))
        self.assertEqual(spy.touched(self.p(".codex")), [])
        from waypoint import addon_integrations as ai
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            code = ai.pc_main(["--addons", "--date", DATE, "--input", self.p("acct")])
        self.assertEqual(code, 2)
        self.assertIn("waypoint-pc --addons: FAILED", err.getvalue())
        self.assertIn("CREDENTIAL_PATH_DENIED", err.getvalue())
        self.assertEqual(out.getvalue(), "")

    @needs_symlinks
    def test_character_folder_link_into_denied_folder_refused(self):
        os.makedirs(self.p("acct", "SavedVariables"))
        write(self.p("tokens", "char", "SavedVariables", "Wayscribe.lua"), "X = {}\n")
        os.makedirs(self.p("acct", "Realm"))
        dir_link(self.p("tokens", "char"), self.p("acct", "Realm", "Arcanet-Runestorm"))
        with IoSpy() as spy, self.assertRaises(pd.CredentialPathDenied):
            self.build(self.p("acct"))
        self.assertEqual(spy.touched(self.p("tokens")), [])


class TrackedItems(TempCase):
    def test_config_path_refused_before_open(self):
        from waypoint import tracked_items
        with open(os.path.join(ROOT, "config", "tracked_characters.json"), encoding="utf-8") as fh:
            roster = fh.read()
        with open(os.path.join(ROOT, "config", "tracked_items.json"), encoding="utf-8") as fh:
            items = fh.read()
        for fn, path in ((tracked_items.load_characters, write(self.p(".codex", "tracked_characters.json"), roster)),
                         (tracked_items.load, write(self.p("tokens", "tracked_items.json"), items))):
            with IoSpy() as spy, self.assertRaises(pd.CredentialPathDenied):
                fn(path)
            self.assertEqual(spy.touched(path), [])


class TocReader(TempCase):
    def setUp(self):
        super().setUp()
        from waypoint import toc_reader
        self.tr = toc_reader

    def test_file_addon_and_scan_roots_refused(self):
        tr = self.tr
        toc = write(self.p(".codex", "AddOns", "Foo", "Foo.toc"), "## Title: t\n")
        for fn, path in ((tr.read_file_record, toc), (tr.read_addon_folder, os.path.dirname(toc)),
                         (tr.scan_addons_dir, self.p(".codex", "AddOns"))):
            with IoSpy() as spy, self.assertRaises(tr.TocError) as cm:
                fn(path)
            self.assertIn("CREDENTIAL_PATH_DENIED", str(cm.exception))
            self.assertNotIn(self.base, str(cm.exception))
            self.assertEqual(spy.touched(self.p(".codex")), [])

    @needs_symlinks
    def test_file_whose_holder_resolves_into_token_folder_refused(self):
        tr = self.tr
        write(self.p("my_tokens", "Foo", "Foo.toc"), "## Title: t\n")
        dir_link(self.p("my_tokens"), self.p("AddOns"))
        for fn, path in ((tr.read_file_record, self.p("AddOns", "Foo", "Foo.toc")),
                         (tr.read_addon_folder, self.p("AddOns", "Foo"))):
            with IoSpy() as spy, self.assertRaises(tr.TocError) as cm:
                fn(path)
            self.assertIn("CREDENTIAL_PATH_DENIED", str(cm.exception))
            self.assertEqual(spy.touched(self.p("my_tokens")), [])

    def test_scan_skips_denied_entries_without_stat_or_open(self):
        tr = self.tr
        write(self.p("AddOns", "Foo", "Foo.toc"), "## Title: t\n")
        write(self.p("AddOns", "TokenTracker", "TokenTracker.toc"), "## Title: t\n")
        write(self.p("AddOns", ".codex", "x.toc"), "## Title: t\n")
        write(self.p("AddOns", "auth.json"), "{}")
        stat_names = []
        real_lstat = tr._entry_lstat

        def lstat(entry, what):
            stat_names.append(entry.name)
            return real_lstat(entry, what)
        with IoSpy() as spy, mock.patch.object(tr, "_entry_lstat", lstat):
            doc = tr.scan_addons_dir(self.p("AddOns"))
        self.assertEqual([a["folder"] for a in doc["addons"]], ["Foo"])
        self.assertEqual(doc["skipped_entries"], 3)
        self.assertEqual(stat_names, ["Foo", "Foo.toc"])
        for name in ("TokenTracker", ".codex", "auth.json"):
            self.assertEqual(spy.touched(self.p("AddOns", name)), [], name)

    def test_cli_exit_2(self):
        tr = self.tr
        write(self.p("Tokens", "AddOns", "Foo", "Foo.toc"), "## Title: t\n")
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            code = tr.main(["scan", self.p("Tokens", "AddOns")])
        self.assertEqual(code, 2)
        self.assertIn("REFUSED (exit 2)", err.getvalue())
        self.assertIn("CREDENTIAL_PATH_DENIED", err.getvalue())
        self.assertNotIn(self.base, err.getvalue())
        self.assertEqual(out.getvalue(), "")


class AddonwellExport(TempCase):
    def load(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("addonwell_export_t",
                                                      os.path.join(ROOT, "scripts", "addonwell_export.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_input_paths_refused_before_open_exit_2(self):
        mod = self.load()
        plan = write(self.p("my_tokens", "plan.json"), json.dumps({"format": "feature-owner-map"}))
        coll = write(self.p(".codex", "addonwell-collection-1.json"), json.dumps({"addons": []}))
        for flag, path in (("--plan", plan), ("--collection", coll), ("--trends", plan), ("--catalog", coll)):
            out = self.p("out-" + flag.strip("-"))
            err, sout = io.StringIO(), io.StringIO()
            with IoSpy() as spy, contextlib.redirect_stderr(err), contextlib.redirect_stdout(sout):
                code = mod.main(["--root", ROOT, "--out", out, "--generated-at", "2026-11-25T00:00:00Z",
                                 flag, path])
            self.assertEqual(code, 2, flag)
            self.assertIn("addonwell_export: REFUSED (exit 2)", err.getvalue())
            self.assertIn("CREDENTIAL_PATH_DENIED", err.getvalue())
            self.assertNotIn(self.base, err.getvalue())
            self.assertFalse(os.path.exists(out), flag)
            self.assertEqual(spy.touched(path), [], flag)


# ------------------------------------------------------------------ review 1 (fix round 1) and siblings
#
# Finding 1 class: every listing (listdir / scandir / glob) in a wired reader is preceded by the shared
# check on the directory being listed (given and resolved), and every discovered file is checked before
# it is opened. Finding 2 class: a refusal for a name the shared rule matches carries the stable status
# CREDENTIAL_PATH_DENIED (exception code and CLI stderr) on every reader; the older name guards stay
# only as backstops behind it. Inputs only daily_snapshot's broader list matches keep their refusal.

CATALOG = os.path.join(ROOT, "contract", "v1", "seed", "feature-catalog.json")


class GlobSpy:
    """Records every pattern the addonwell_export module globs (passing through)."""

    def __init__(self, mod):
        self.mod, self.patterns = mod, []

    def __enter__(self):
        original = self.mod.glob

        def spy(pattern, *args, **kwargs):
            self.patterns.append(pattern)
            return original(pattern, *args, **kwargs)
        self._patch = mock.patch.object(self.mod, "glob", spy)
        self._patch.start()
        return self

    def __exit__(self, *exc):
        self._patch.stop()


class AddonwellDefaultCollection(TempCase):
    """Review 1 finding 1: the default collection discovery (newest pc/addonwell-collection-*.json)."""

    def run_export(self, root, out_name="out"):
        mod = AddonwellExport.load(self)
        out = self.p(out_name)
        err, sout = io.StringIO(), io.StringIO()
        with IoSpy() as spy, GlobSpy(mod) as globs, contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(sout):
            code = mod.main(["--root", root, "--catalog", CATALOG, "--out", out,
                             "--generated-at", "2026-11-25T00:00:00Z", "--date", DATE])
        return code, err.getvalue(), out, spy, globs.patterns

    def assertRefusedBeforeListing(self, root, denied):
        code, err, out, spy, patterns = self.run_export(root)
        self.assertEqual(code, 2, err)
        self.assertIn("addonwell_export: REFUSED (exit 2)", err)
        self.assertIn("CREDENTIAL_PATH_DENIED", err)
        self.assertNotIn(self.base, err)
        self.assertEqual(patterns, [], "the pc folder was globbed before the check")
        self.assertEqual(spy.touched(denied), [])
        self.assertFalse(os.path.exists(out))

    @needs_symlinks
    def test_pc_folder_resolving_into_denied_folder_refused_before_listing(self):
        for i, target in enumerate((".codex", "my_tokens", "auth.json")):
            with self.subTest(target=target):
                write(self.p(target, "addonwell-collection-1.json"), json.dumps({"addons": []}))
                root = self.p(f"root{i}")
                os.makedirs(root)
                dir_link(self.p(target), os.path.join(root, "pc"))
                self.assertRefusedBeforeListing(root, self.p(target))

    def test_root_given_through_a_denied_folder_refused_before_listing(self):
        for target in ("TokenRoot", ".codex"):
            with self.subTest(target=target):
                write(self.p(target, "pc", "addonwell-collection-1.json"), json.dumps({"addons": []}))
                self.assertRefusedBeforeListing(self.p(target), self.p(target))

    @needs_symlinks
    def test_discovered_collection_into_denied_folder_refused_before_open(self):
        write(self.p("root", "pc", "addonwell-collection-1.json"), json.dumps({"addons": []}))
        target = write(self.p(".codex", "c.json"), json.dumps({"addons": []}))
        os.symlink(target, self.p("root", "pc", "addonwell-collection-2.json"))
        code, err, out, spy, _ = self.run_export(self.p("root"))
        self.assertEqual(code, 2, err)
        self.assertIn("CREDENTIAL_PATH_DENIED", err)
        self.assertEqual(spy.touched(self.p(".codex")), [])
        self.assertFalse(os.path.exists(out))

    def test_discovered_collection_with_a_token_name_refused_before_open(self):
        write(self.p("root", "pc", "addonwell-collection-1.json"), json.dumps({"addons": []}))
        newest = write(self.p("root", "pc", "addonwell-collection-token.json"), json.dumps({"addons": []}))
        code, err, out, spy, _ = self.run_export(self.p("root"))
        self.assertEqual(code, 2, err)
        self.assertIn("CREDENTIAL_PATH_DENIED", err)
        self.assertEqual(spy.touched(newest), [])

    def test_clean_default_collection_still_read(self):
        coll = write(self.p("root", "pc", "addonwell-collection-1.json"), json.dumps({"addons": []}))
        code, err, out, spy, patterns = self.run_export(self.p("root"))
        self.assertEqual(code, 0, err)
        self.assertEqual(len(patterns), 1)
        self.assertIn(("builtins.open", coll), spy.calls)


class InventoryLatest(TempCase):
    """Sibling (finding 1 class): inventory.latest lists a folder and opens the files it finds."""

    def test_folder_given_or_resolved_into_denied_folder_refused_before_listing(self):
        from waypoint import inventory as inv
        write(self.p(".codex", "inv", f"{DATE}.json"), "{}")
        cases = [(self.p(".codex", "inv"), self.p(".codex"))]
        if hasattr(os, "symlink"):
            write(self.p("my_tokens", "inv", f"{DATE}.json"), "{}")
            try:
                dir_link(self.p("my_tokens", "inv"), self.p("inv"))
                cases.append((self.p("inv"), self.p("my_tokens")))
            except OSError:
                pass
        for folder, denied in cases:
            with self.subTest(folder=folder), IoSpy() as spy:
                with self.assertRaises(pd.CredentialPathDenied) as cm:
                    inv.latest(folder, DATE)
                self.assertNotIn(self.base, str(cm.exception))
                self.assertEqual(spy.touched(denied), [])

    @needs_symlinks
    def test_discovered_file_into_denied_folder_refused_before_open(self):
        from waypoint import inventory as inv
        target = write(self.p(".codex", "x.json"), "{}")
        os.makedirs(self.p("inv"))
        os.symlink(target, self.p("inv", f"{DATE}.json"))
        with IoSpy() as spy, self.assertRaises(pd.CredentialPathDenied):
            inv.latest(self.p("inv"), DATE)
        self.assertEqual(spy.touched(self.p(".codex")), [])

    def test_gear_upgrades_default_inventory_folder_exit_2(self):
        """gear_upgrades takes its inventory folder from WAYPOINT_INVENTORY_DIR unchecked: latest checks."""
        from waypoint import gear_upgrades
        write(self.p("my_tokens", "inv", f"{DATE}.json"), "{}")
        err, out = io.StringIO(), io.StringIO()
        with IoSpy() as spy, mock.patch.dict(os.environ, {"WAYPOINT_INVENTORY_DIR": self.p("my_tokens", "inv")}), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            code = gear_upgrades.main(["--date", DATE, "--stdout", "--db", self.p("w.db"), "--raw", self.p("raw"),
                                       "--ah", self.p("ah.json"), "--out", self.p("gear")])
        self.assertEqual(code, 2, err.getvalue())
        self.assertIn("gear_upgrades: FAILED", err.getvalue())
        self.assertIn("CREDENTIAL_PATH_DENIED", err.getvalue())
        self.assertNotIn(self.base, err.getvalue())
        self.assertEqual(spy.touched(self.p("my_tokens")), [])


class ListingSites(TempCase):
    """Sibling audit (finding 1 class): each remaining listing site in the wired readers, given and
    resolved. (daily_snapshot, inventory and wayscribe --input/SavedVariables sites: the classes above.)"""
    ROSTER = (("Arcanet", "Runestorm"),)

    @needs_symlinks
    def test_addon_integrations_account_saved_variables_link_refused_before_listing(self):
        from waypoint import addon_integrations as ai
        write(self.p("my_tokens", "SV", "Questie.lua"), "QuestieConfig = {}\n")
        os.makedirs(self.p("acct"))
        dir_link(self.p("my_tokens", "SV"), self.p("acct", "SavedVariables"))
        with IoSpy() as spy, self.assertRaises(pd.CredentialPathDenied):
            ai.build(DATE, self.p("acct"), roster=self.ROSTER)
        self.assertEqual(spy.touched(self.p("my_tokens")), [])

    @needs_symlinks
    def test_addon_integrations_char_docs_input_refused_before_listing(self):
        from waypoint import addon_integrations as ai
        write(self.p(".codex", "acct", "Realm", "Arcanet-Runestorm", "SavedVariables", "Wayscribe.lua"), "X = {}\n")
        dir_link(self.p(".codex", "acct"), self.p("acct"))
        for inp in (self.p("acct"), self.p(".codex", "acct")):
            with self.subTest(inp=inp), IoSpy() as spy, self.assertRaises(pd.CredentialPathDenied):
                ai._char_docs(inp, self.ROSTER, [])
            self.assertEqual(spy.touched(self.p(".codex")), [])

    @needs_symlinks
    def test_realm_link_into_denied_folder_skipped_never_listed(self):
        from waypoint import addon_integrations as ai
        from waypoint import wayscribe
        write(self.p(".codex", "Realm", "Arcanet-Runestorm", "SavedVariables", "Wayscribe.lua"), "X = {}\n")
        os.makedirs(self.p("acct", "SavedVariables"))
        dir_link(self.p(".codex", "Realm"), self.p("acct", "Realm"))
        with IoSpy() as spy:
            self.assertEqual(ai._char_docs(self.p("acct"), self.ROSTER, []), ({}, []))
            self.assertEqual(wayscribe.find_journals(self.p("acct"), self.ROSTER), {"Arcanet Runestorm": None})
        self.assertEqual(spy.touched(self.p(".codex")), [])

    @needs_symlinks
    def test_toc_scan_and_addon_folders_resolving_into_denied_folder_refused_before_listing(self):
        from waypoint import toc_reader as tr
        write(self.p("my_tokens", "AddOns", "Foo", "Foo.toc"), "## Title: t\n")
        os.makedirs(self.p("wow"))
        dir_link(self.p("my_tokens", "AddOns"), self.p("wow", "AddOns"))
        for fn, path in ((tr.scan_addons_dir, self.p("wow", "AddOns")),
                         (tr.read_addon_folder, self.p("wow", "AddOns", "Foo"))):
            with self.subTest(fn=fn.__name__), IoSpy() as spy, self.assertRaises(tr.TocError) as cm:
                fn(path)
            self.assertIn("CREDENTIAL_PATH_DENIED", str(cm.exception))
            self.assertEqual(spy.touched(self.p("my_tokens")), [])


class CredentialStatusWins(TempCase):
    """Review 1 finding 2 and its siblings: the shared status wins over every older name guard."""
    FILE_NAMES = NAMES + ("AUTH.JSON", "Config.WTF", "auth.json.", "MyToken.toc", "token.toc")

    def setUp(self):
        super().setUp()
        from waypoint import toc_reader
        self.tr = toc_reader

    def assertStatus(self, exc):
        self.assertIsInstance(exc, pd.CredentialPathDenied)
        self.assertEqual(exc.code, "CREDENTIAL_PATH_DENIED")
        self.assertIn("CREDENTIAL_PATH_DENIED", str(exc))
        self.assertNotIn(self.base, str(exc))

    def test_toc_file_mode_credential_name_carries_the_status(self):
        tr = self.tr
        for name in self.FILE_NAMES:
            path = write(self.p("A", name), "## Title: t\n")
            with self.subTest(name=name):
                with IoSpy() as spy, self.assertRaises(tr.TocError) as cm:
                    tr.read_file_record(path)
                self.assertStatus(cm.exception)
                self.assertEqual(spy.touched(path), [])
                err, out = io.StringIO(), io.StringIO()
                with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                    code = tr.main(["file", path])
                self.assertEqual((code, out.getvalue()), (2, ""))
                self.assertIn("REFUSED (exit 2)", err.getvalue())
                self.assertIn("CREDENTIAL_PATH_DENIED", err.getvalue())
                self.assertNotIn(self.base, err.getvalue())
            os.remove(path)

    def test_toc_script_file_auth_json_stderr(self):
        import subprocess
        path = write(self.p("A", "auth.json"), "{}")
        proc = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "scripts", "toc_reader.py"), "file", path],
                              capture_output=True)
        err = proc.stderr.decode("utf-8", "replace")
        self.assertEqual((proc.returncode, proc.stdout), (2, b""), err)
        self.assertIn("CREDENTIAL_PATH_DENIED", err)
        self.assertNotIn(self.base, err)

    def test_toc_denied_folders_raise_the_status(self):
        tr = self.tr
        toc = write(self.p(".codex", "AddOns", "Foo", "Foo.toc"), "## Title: t\n")
        for fn, path in ((tr.read_file_record, toc), (tr.read_addon_folder, os.path.dirname(toc)),
                         (tr.scan_addons_dir, self.p(".codex", "AddOns"))):
            with self.subTest(fn=fn.__name__), self.assertRaises(tr.TocError) as cm:
                fn(path)
            self.assertStatus(cm.exception)

    def test_toc_candidate_with_a_denied_name_names_the_status(self):
        tr = self.tr
        write(self.p("AddOns", "Foo", "Foo.toc"), "## Title: t\n")
        write(self.p("AddOns", "Foo", "FooToken.toc"), "## Title: t\n")
        with self.assertRaises(tr.TocError) as cm:
            tr.read_addon_folder(self.p("AddOns", "Foo"))
        self.assertTrue(any("FooToken.toc" in p and "CREDENTIAL_PATH_DENIED" in p for p in cm.exception.problems),
                        cm.exception.problems)

    def test_toc_old_name_guard_is_still_a_backstop(self):
        tr = self.tr
        path = write(self.p("A", "Secret.toc"), "## Title: t\n")
        with mock.patch.object(tr, "FORBIDDEN_NAMES", tr.FORBIDDEN_NAMES | {"secret.toc"}), \
                self.assertRaises(tr.TocError) as cm:
            tr.read_file_record(path)
        self.assertNotIsInstance(cm.exception, pd.CredentialPathDenied)
        self.assertIn("credential/config", str(cm.exception))

    def test_lua_sv_each_name_carries_the_status(self):
        from waypoint import lua_sv
        for name in self.FILE_NAMES:
            for fn in (lua_sv.read_capped, lua_sv.parse_file):
                with self.subTest(name=name, fn=fn.__name__), self.assertRaises(lua_sv.SavedVariablesError) as cm:
                    fn(self.p("SV", name))
                self.assertStatus(cm.exception)

    def test_daily_snapshot_shared_rule_wins_over_the_broad_list(self):
        from waypoint import daily_snapshot as ds
        for name in NAMES + ("my_tokens", "Config.WTF"):
            with self.subTest(name=name):
                with self.assertRaises(ds.InputRefused) as cm:
                    ds.check_input_path(self.p(name, "acct"), "--input")
                self.assertStatus(cm.exception)
                with self.assertRaises(ds.InputRefused) as cm:
                    ds.check_pc_config_file(self.p("x", name), "--tracked-items", "tracked_items.json")
                self.assertStatus(cm.exception)

    def test_daily_snapshot_broad_only_inputs_keep_their_refusal(self):
        from waypoint import daily_snapshot as ds
        for name in ("secrets", "my_secret", "credential.json", "credential_store", "Credentials"):
            with self.subTest(name=name):
                with self.assertRaises(ds.InputRefused) as cm:
                    ds.check_input_path(self.p(name, "acct"), "--input")
                self.assertNotIsInstance(cm.exception, pd.CredentialPathDenied)
                self.assertIn("looks like a credential/config location", str(cm.exception))
                self.assertNotIn("CREDENTIAL_PATH_DENIED", str(cm.exception))

    def test_daily_snapshot_cli_status_only_for_the_shared_rule(self):
        from waypoint import daily_snapshot as ds
        for name, status in (("auth.json", True), ("my_secret", False)):
            err, out = io.StringIO(), io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                code = ds.pc_main(["--date", DATE, "--input", self.p(name, "acct")])
            self.assertEqual(code, 2, name)
            self.assertIn("waypoint-pc: FAILED", err.getvalue())
            self.assertEqual("CREDENTIAL_PATH_DENIED" in err.getvalue(), status, err.getvalue())


class NotReaders(unittest.TestCase):
    """sv_characters is judged not a PC reader: it only transforms parsed tables (NOTES.md)."""

    def test_sv_characters_does_no_file_io(self):
        with open(os.path.join(ROOT, "waypoint", "sv_characters.py"), encoding="utf-8") as fh:
            src = fh.read()
        for call in ("open(", "listdir", "scandir", "os.stat", "lstat", "isfile", "isdir", "glob"):
            self.assertNotIn(call, src)


if __name__ == "__main__":
    unittest.main()
