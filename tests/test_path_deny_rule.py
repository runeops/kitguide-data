"""KGD-rails-deny-rule (R1, tightened by R1b): the credential/token/config path deny rule
(waypoint/path_deny.py).

The rule (docs/credential-deny.md) is driven from tests/fixtures/path_deny_vectors.json: a list of
{"path", "rule" (the expected rule text, or null for allowed), "note"}. path_rule is pure, so every
vector runs the same on every OS. The resolved-path half (os.path.realpath) is tested with real
temp dirs and symlinks (skipped where symlinks cannot be made, tests/_symlinks.py) and, on Windows,
a junction (_winapi.CreateJunction). No reader is wired here (R2 onward).
"""
import builtins
import contextlib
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

VECTORS_FILE = os.path.join(HERE, "fixtures", "path_deny_vectors.json")
with open(VECTORS_FILE, encoding="utf-8") as _fh:
    VECTORS = json.load(_fh)

NAMES = (".codex", "auth.json", ".sandbox-secrets", "cap_sid", "config.wtf", "config-cache.wtf",
         "credentials.json")
WORDS = ("token", "secret", "credential")
TREES = ("wtf/account/", "interface/addons/")


def equals(name):
    return f"a path component equals {name}"


def contains(word):
    return f"a path component contains {word}"


ADDONS = "C:\\WoW\\_forever_\\Interface\\AddOns"
ACCOUNT = "C:\\WoW\\_forever_\\WTF\\Account\\TokenAcct"
# SavedVariables basenames in the repo's fixtures (survey at 4724d64); normal addon files stay allowed in the tree.
FIXTURE_SV = ("Auctionator.lua", "CraftmansHelper.lua", "EllesmereUIBags_Alts.lua", "ForeverLevelingBiS.lua",
              "ItemRack.lua", "Mastercraft.lua", "Polestar.lua", "Questie.lua", "Syndicator.lua", "Wayscribe.lua")

# Verdicts the packets (R1, R1b) fix, checked here independently of the JSON so the file cannot drift.
REQUIRED = {
    "C:\\Users\\x\\.codex\\a.lua": equals(".codex"),
    "\\\\server\\share\\tokens\\a": contains("token"),
    "C:\\x\\auth.json:stream": equals("auth.json"),
    "C:\\x\\Config.wtf.": equals("config.wtf"),
    "D:relative\\cap_sid": equals("cap_sid"),
    "/a/CONFIG.WTF": equals("config.wtf"),
    "/a/Auth.Json": equals("auth.json"),
    "/a/.CODEX": equals(".codex"),
    ".codex/": equals(".codex"),
    "token.json": contains("token"),
    "/a/my_tokens/x": contains("token"),
    "/a/TokenCache/x.lua": contains("token"),
    "client-secret.txt": contains("secret"),
    "/a/Secrets/x": contains("secret"),
    "aws_credential": contains("credential"),
    "C:\\WoW\\_forever_\\WTF\\Account\\ACCT\\TokenRealm\\Tokenhoof\\SavedVariables\\Mastercraft.lua": None,
    "C:\\WoW\\_forever_\\WTF\\Account\\ACCT\\Secretvale\\Credentia\\SavedVariables\\x.lua": None,
    "C:\\WoW\\_forever_\\WTF\\Account\\ACCT\\config-cache.wtf": equals("config-cache.wtf"),
    "WTF/Account/ACCT/TokenRealm/Config.wtf": equals("config.wtf"),
    "C:\\WoW\\_forever_\\WTF\\Account\\ACCT\\TokenRealm\\Tokenhoof\\auth.json": equals("auth.json"),
    "C:\\Users\\x\\tokens\\WoW\\_forever_\\WTF\\Account\\ACCT\\SavedVariables\\Mastercraft.lua": contains("token"),
    "/a/codex/x.lua": None,
    "/a/auth.json.md/x.lua": None,
    "/a/Configs/x.lua": None,
    "/a/tok-en/x.lua": None,
    "/a/cap_sid2/x.lua": None,
    "C:\\Users\\runneradmin\\AppData\\Local\\Temp\\tmpab12cd_x\\WTF\\Account\\ACCT\\SavedVariables"
    "\\Mastercraft.lua": None,
    # R1b, Lead ruling 1: a name containing token/secret/credential anywhere (outside the trees).
    "token2.json": contains("token"),
    "/a/TOKENCache/x": contains("token"),
    "/a/accesstoken": contains("token"),
    "\\\\tokenserver\\share\\a.lua": contains("token"),
    "/a/tokenizer/x.lua": contains("token"),
    "/a/Secretariat/x.lua": contains("secret"),
    # R1b, Lead ruling 2: Interface/AddOns is a tree like WTF/Account.
    "Interface/AddOns/TokenTracker": None,
    "Interface/AddOns/TokenTracker/TokenTracker.lua": None,
    ADDONS + "\\TokenTracker": None,
    ADDONS + "\\TokenTracker\\TokenTracker.lua": None,
    ADDONS + "\\TokenTracker\\TokenTracker.toc": None,
    "Interface/AddOns/x/auth.json": equals("auth.json"),
    ADDONS + "\\x\\auth.json": equals("auth.json"),
    "Interface/AddOns/x/.codex/y.lua": equals(".codex"),
    ADDONS + "\\x\\.codex\\y.lua": equals(".codex"),
    "Interface/AddOns/x/Config.wtf": equals("config.wtf"),
    ADDONS + "\\x\\Config.wtf": equals("config.wtf"),
    "AddOns/TokenTracker/TokenTracker.lua": contains("token"),
    "C:\\WoW\\_forever_\\AddOns\\TokenTracker\\TokenTracker.lua": contains("token"),
    "Interface/AddOns/../tokens": contains("token"),
    ADDONS + "\\..\\tokens": contains("token"),
    "C:\\Users\\runneradmin\\AppData\\Local\\Temp\\tmpab12cd_x\\Interface\\AddOns\\TokenTracker"
    "\\TokenTracker.lua": None,
    # path-deny-account-words: in the WTF account tree rule 2 applies to file-like names, not folders.
    ACCOUNT + "\\SavedVariables\\credential-store.lua": contains("credential"),
    "WTF/Account/TokenAcct/TokenRealm/Tokenhoof/SavedVariables/token-cache.lua": contains("token"),
    "D:\\a\\kitguide-data\\kitguide-data\\tests\\fixtures\\path_deny_vectors.json": None,
    "/home/runner/work/kitguide-data/kitguide-data/tests/test_path_deny_rule.py": None,
}


def identity_realpath():
    return mock.patch.object(os.path, "realpath", side_effect=lambda p, *a, **k: p)


class Base(unittest.TestCase):
    def assertDenied(self, path, rule, *, resolved, what="--input"):
        with self.assertRaises(pd.CredentialPathDenied, msg=repr(path)) as cm:
            pd.check_path(path, what=what)
        exc = cm.exception
        self.assertIsInstance(exc, ValueError)
        self.assertEqual(exc.code, "CREDENTIAL_PATH_DENIED")
        self.assertEqual((exc.rule, exc.resolved, exc.what), (rule, resolved, what), repr(path))
        self.assertIn("CREDENTIAL_PATH_DENIED", str(exc))
        self.assertIn(what, str(exc))
        self.assertIn(rule, str(exc))
        self.assertEqual(pd.rule_for(path), rule)
        self.assertTrue(pd.is_denied(path))
        return exc

    def assertAllowed(self, path):
        pd.check_path(path, what="--input")  # no exception
        self.assertIsNone(pd.rule_for(path), repr(path))
        self.assertFalse(pd.is_denied(path), repr(path))


class Vectors(Base):
    def test_file_shape(self):
        self.assertGreater(len(VECTORS), 50)
        paths = [v["path"] for v in VECTORS]
        self.assertEqual(len(paths), len(set(paths)), "duplicate vector paths")
        for v in VECTORS:
            self.assertEqual(set(v), {"path", "rule", "note"}, v)
            self.assertIsInstance(v["path"], str)
            self.assertTrue(v["note"].strip(), v)
            self.assertTrue(v["rule"] is None or v["rule"] in {equals(n) for n in NAMES} | {contains(w) for w in WORDS},
                            v)

    def test_packet_verdicts_are_in_the_file(self):
        table = {v["path"]: v["rule"] for v in VECTORS}
        for path, rule in REQUIRED.items():
            with self.subTest(path=path):
                self.assertIn(path, table)
                self.assertEqual(table[path], rule)

    def test_every_name_as_file_and_as_ancestor_and_every_word(self):
        def last(p):
            return pd.components(p)[-1].casefold()

        def joined(p):
            return "/".join(pd.components(p)).casefold()
        for name in NAMES:
            rows = [v["path"] for v in VECTORS if v["rule"] == equals(name)]
            self.assertTrue(any(last(p) == name for p in rows), f"{name} as the file")
            self.assertTrue(any(last(p) != name for p in rows), f"{name} as an ancestor folder")
        for w in WORDS:
            self.assertTrue(any(v["rule"] == contains(w) for v in VECTORS), w)
            for tree in TREES:
                self.assertTrue(any(v["rule"] is None and tree in joined(v["path"]) and w in joined(v["path"])
                                    for v in VECTORS), f"{w} allowed in {tree}")
        for tree in TREES:  # a listed name is denied in both trees
            self.assertTrue(any(v["rule"] in {equals(n) for n in NAMES} and tree in joined(v["path"])
                                for v in VECTORS), tree)

    def test_path_rule_matches_every_vector(self):
        for v in VECTORS:
            with self.subTest(path=v["path"], note=v["note"]):
                self.assertEqual(pd.path_rule(v["path"]), v["rule"])
                self.assertEqual(pd.path_rule(os.fsencode(v["path"])), v["rule"])  # bytes too

    def test_check_path_matches_every_vector_with_identity_resolve(self):
        # realpath replaced by identity so the verdict is the given path's on every OS.
        with identity_realpath():
            for v in VECTORS:
                with self.subTest(path=v["path"], note=v["note"]):
                    if v["rule"] is None:
                        self.assertAllowed(v["path"])
                    else:
                        self.assertDenied(v["path"], v["rule"], resolved=False)


class Api(Base):
    def test_constants(self):
        self.assertEqual(pd.CODE, "CREDENTIAL_PATH_DENIED")
        self.assertEqual(pd.DENY_NAMES, frozenset(NAMES))
        self.assertEqual(pd.DENY_WORDS, WORDS)
        self.assertEqual(pd.UNRESOLVED, "the full path could not be resolved")
        self.assertFalse(hasattr(pd, "bundled_data"))
        self.assertFalse(hasattr(pd, "DENY_SUBSTRINGS"))
        self.assertFalse(hasattr(pd, "DENY_STEMS"))  # R1's word-stem rule is replaced, not kept beside

    def test_a_word_anywhere_in_a_component_outside_the_trees_only(self):
        for w in WORDS:
            for name in (w, w.upper(), f"x{w}y", f"{w.capitalize()}2", f"ACCESS{w.upper()}Cache", f"de{w}ize.lua"):
                with self.subTest(name=name):
                    self.assertEqual(pd.path_rule(f"/a/{name}/x.lua"), contains(w))
                    self.assertEqual(pd.path_rule(f"C:\\a\\{name}"), contains(w))
                    self.assertIsNone(pd.path_rule(f"/a/Interface/AddOns/{name}/x.lua"))
                    self.assertEqual(pd.path_rule(f"C:\\a\\WTF\\Account\\{name}"), contains(w) if "." in name else None)
                    self.assertEqual(pd.path_rule(f"/a/AddOns/{name}/x.lua"), contains(w))
                    self.assertEqual(pd.path_rule(f"/a/Interface/AddOns/../{name}"), contains(w))

    def test_account_tree_word_checks_file_like_names_only(self):
        for w in WORDS:
            for name in (f"{w}-store.lua", f"my{w.upper()}.lua.bak", f"x.txt:{w}", f"{w}.d", f"a:{w}.lua"):
                with self.subTest(name=name):
                    self.assertEqual(pd.path_rule(f"{ACCOUNT}\\SavedVariables\\{name}"), contains(w))
                    self.assertEqual(pd.path_rule(f"WTF/Account/TokenAcct/{name}/x.lua"), contains(w))
                    self.assertIsNone(pd.path_rule(f"{ADDONS}\\TokenTracker\\{name}"))  # AddOns tree unchanged
            for name in (w, f"{w.capitalize()}Acct", f"{w}.", f"{w} . ", f"{w}:..", f"{w.upper()}S"):
                with self.subTest(name=name):  # not file-like: account, realm and character folders
                    self.assertIsNone(pd.path_rule(f"WTF/Account/{name}/{name}/{name}/SavedVariables/x.lua"))
        self.assertEqual(pd.path_rule("WTF/Account/A/Interface/AddOns/x/WTF/Account/token.lua"), contains("token"))

    def test_fixture_saved_variables_names_stay_allowed(self):
        found = {f for d, _, files in os.walk(os.path.join(HERE, "fixtures"))
                 if os.path.basename(d) == "SavedVariables" for f in files}
        self.assertLessEqual(set(FIXTURE_SV), found)
        for name in sorted(found):
            for base in (ACCOUNT, "WTF/Account/TokenAcct/TokenRealm/Tokenhoof"):
                with self.subTest(name=name, base=base):
                    self.assertIsNone(pd.path_rule(f"{base}/SavedVariables/{name}"))
                    self.assertIsNone(pd.path_rule(f"{base}\\SavedVariables\\{name}.bak"))

    def test_components(self):
        self.assertEqual(pd.components("\\\\srv\\share\\a//b\\\\c"), ["srv", "share", "a", "b", "c"])
        self.assertEqual(pd.components("C:\\x/y"), ["C:", "x", "y"])
        self.assertEqual(pd.components("/a/b/"), ["a", "b"])
        self.assertEqual(pd.components(""), [])
        self.assertEqual(pd.components(pathlib.PurePosixPath("/a/b")), ["a", "b"])
        self.assertEqual(pd.components(b"a\\b"), ["a", "b"])

    def test_what_is_a_required_keyword(self):
        with self.assertRaises(TypeError):
            pd.check_path("x.lua")  # noqa
        with self.assertRaises(TypeError):
            pd.check_path("x.lua", "--input")  # noqa

    def test_error_subclass(self):
        class ReaderDenied(pd.CredentialPathDenied):
            pass
        with self.assertRaises(ReaderDenied) as cm:
            pd.check_path("a/.codex/b", what="--sv", error=ReaderDenied)
        self.assertEqual(cm.exception.rule, equals(".codex"))
        self.assertIn("--sv", str(cm.exception))

    def test_pathlike_and_bytes(self):
        with identity_realpath():
            self.assertDenied(pathlib.PurePath("a", "auth.json"), equals("auth.json"), resolved=False)
            self.assertDenied(os.fsencode(os.path.join("a", "my_token")), contains("token"), resolved=False)
            self.assertAllowed(pathlib.PurePath("a", "ok.lua"))

    def test_message_never_names_the_path(self):
        path = os.path.join("PrivateUserX", "ACCOUNTX", ".codex", "SecretFolderName", "a.lua")
        exc = self.assertDenied(path, equals(".codex"), resolved=False)
        for bit in ("PrivateUserX", "ACCOUNTX", "SecretFolderName", "a.lua"):
            self.assertNotIn(bit, str(exc))
            self.assertNotIn(bit, repr(exc))
            self.assertNotIn(bit, repr(exc.args))
            self.assertNotIn(bit, repr(vars(exc)))


class GivenPathFirst(Base):
    """The given path is judged with no file system call at all; only then is it resolved."""
    FS = ((builtins, "open"), (os, "open"), (os, "stat"), (os, "lstat"), (os, "listdir"), (os, "scandir"),
          (os, "readlink"), (os, "getcwd"), (os.path, "exists"), (os.path, "realpath"), (os.path, "abspath"))

    def run_without_fs(self, fn, realpath=None):
        """fn() with every file system call above replaced by one that records and raises (realpath
        optionally by the given mock). Only fn runs while patched: assertions run after, so a failure
        report (which reads source lines) never meets the patches. Returns (result, touched)."""
        touched = []

        def boom(*args, **kwargs):
            touched.append(args)
            raise AssertionError("file system touched")
        with contextlib.ExitStack() as stack:
            for mod, attr in self.FS:
                stub = realpath if (attr == "realpath" and realpath is not None) else boom
                stack.enter_context(mock.patch.object(mod, attr, stub))
            result = fn()
        return result, touched

    @staticmethod
    def verdicts(paths):
        out = []
        for path in paths:
            try:
                pd.check_path(path, what="--input")
                raised = None
            except pd.CredentialPathDenied as exc:
                raised = (exc.rule, exc.resolved)
            out.append((pd.path_rule(path), pd.rule_for(path), raised))
        return out

    def test_denied_given_paths_make_no_file_system_call(self):
        denied = [v for v in VECTORS if v["rule"]]
        got, touched = self.run_without_fs(lambda: self.verdicts([v["path"] for v in denied]))
        self.assertEqual(touched, [])
        for v, (rule, rule_for, raised) in zip(denied, got):
            self.assertEqual((rule, rule_for, raised), (v["rule"], v["rule"], (v["rule"], False)), v["path"])

    def test_path_rule_is_pure_for_allowed_paths(self):
        allowed = [v["path"] for v in VECTORS if v["rule"] is None]
        got, touched = self.run_without_fs(lambda: [pd.path_rule(p) for p in allowed])
        self.assertEqual(touched, [])
        self.assertEqual(got, [None] * len(allowed))

    def test_allowed_given_path_then_one_realpath_call(self):
        given = os.path.join("SV", "Mastercraft.lua")
        realpath = mock.Mock(return_value=os.path.join("elsewhere", ".codex", "real.lua"))
        got, touched = self.run_without_fs(lambda: self.verdicts([given]), realpath=realpath)
        self.assertEqual(touched, [])
        self.assertEqual(got, [(None, equals(".codex"), (equals(".codex"), True))])
        self.assertEqual([c.args for c in realpath.call_args_list], [(given,)] * 2)  # check_path, rule_for
        with mock.patch.object(os.path, "realpath", realpath):
            exc = self.assertDenied(given, equals(".codex"), resolved=True)
        self.assertIn("resolved", str(exc))
        for bit in ("elsewhere", "real.lua", "Mastercraft"):
            self.assertNotIn(bit, str(exc))


class Unresolvable(Base):
    def test_realpath_failure_fails_closed(self):
        for err in (OSError(5, "Access is denied"), ValueError("embedded null byte"), RecursionError("loop")):
            with self.subTest(err=type(err).__name__), \
                    mock.patch.object(os.path, "realpath", side_effect=err):
                self.assertEqual(pd.rule_for("ok.lua"), pd.UNRESOLVED)  # returned, not raised
                exc = self.assertDenied("ok.lua", pd.UNRESOLVED, resolved=True)
                self.assertIsNone(exc.__cause__)
                self.assertNotIn("Access is denied", str(exc))

    @unittest.skipIf(os.name == "nt", "a real realpath failure (embedded NUL) is a POSIX case")
    def test_real_realpath_failure(self):
        path = "ok\x00.lua"
        self.assertIsNone(pd.path_rule(path))
        self.assertDenied(path, pd.UNRESOLVED, resolved=True)


class TempCase(Base):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="deny-rule-")
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)

    def p(self, *parts):
        return os.path.join(self.base, *parts)

    def mkdir(self, *parts):
        os.makedirs(self.p(*parts), exist_ok=True)
        return self.p(*parts)

    def touch(self, *parts):
        os.makedirs(os.path.dirname(self.p(*parts)), exist_ok=True)
        with open(self.p(*parts), "w", encoding="utf-8") as fh:
            fh.write("MastercraftDB = {}\n")
        return self.p(*parts)


class RealPathsAllowed(TempCase):
    def test_suite_temp_and_repo_paths_never_match(self):
        for path in (self.base, tempfile.gettempdir(), ROOT, HERE, VECTORS_FILE, os.path.abspath(pd.__file__),
                     self.mkdir("WTF", "Account", "ACCT", "TokenRealm", "Tokenhoof", "SavedVariables"),
                     self.touch("Interface", "AddOns", "TokenTracker", "TokenTracker.lua")):
            with self.subTest(path=path):
                self.assertAllowed(path)


@needs_symlinks
class Symlinks(TempCase):
    def test_file_link_into_a_denied_folder(self):
        target = self.touch(".codex", "real.lua")
        link = self.p("SV", "Mastercraft.lua")
        os.makedirs(os.path.dirname(link))
        os.symlink(target, link)
        exc = self.assertDenied(link, equals(".codex"), resolved=True)
        self.assertIn("resolved", str(exc))
        self.assertNotIn(self.base, str(exc))

    def test_folder_link_into_a_token_folder(self):
        self.mkdir("my_tokens", "SavedVariables")
        os.symlink(self.p("my_tokens"), self.p("acct"), target_is_directory=True)
        self.assertDenied(self.p("acct"), contains("token"), resolved=True)
        self.assertDenied(self.p("acct", "SavedVariables", "x.lua"), contains("token"), resolved=True)

    def test_link_inside_the_wtf_tree_to_a_token_folder_outside_it(self):
        self.mkdir("Secrets", "SavedVariables")
        self.mkdir("WTF", "Account", "ACCT", "Realm")
        link = self.p("WTF", "Account", "ACCT", "Realm", "Char")
        os.symlink(self.p("Secrets"), link, target_is_directory=True)
        self.assertDenied(os.path.join(link, "SavedVariables", "x.lua"), contains("secret"), resolved=True)

    def test_link_inside_the_addons_tree_to_a_token_folder_outside_it(self):
        self.touch("accesstokens", "x.lua")
        self.mkdir("Interface", "AddOns")
        link = self.p("Interface", "AddOns", "TokenTracker")
        os.symlink(self.p("accesstokens"), link, target_is_directory=True)
        self.assertDenied(os.path.join(link, "x.lua"), contains("token"), resolved=True)

    def test_link_into_the_addons_tree_resolves_to_an_exempt_location(self):
        self.touch("Interface", "AddOns", "TokenTracker", "Core.lua")
        os.symlink(self.p("Interface", "AddOns", "TokenTracker"), self.p("addon"), target_is_directory=True)
        self.assertAllowed(self.p("addon", "Core.lua"))

    def test_a_link_named_like_a_secret_outside_the_trees_is_denied_before_it_is_resolved(self):
        # The given path is judged first: the link's own name is outside both trees, so it is denied
        # (resolved=False) even though it resolves into the AddOns or WTF tree.
        self.touch("Interface", "AddOns", "TokenTracker", "Core.lua")
        self.mkdir("WTF", "Account", "ACCT", "TokenRealm", "Tokenhoof")
        os.symlink(self.p("Interface", "AddOns", "TokenTracker"), self.p("TokenTracker"), target_is_directory=True)
        os.symlink(self.p("WTF", "Account", "ACCT", "TokenRealm"), self.p("realm"), target_is_directory=True)
        self.assertDenied(self.p("TokenTracker", "Core.lua"), contains("token"), resolved=False)
        self.assertDenied(self.p("realm", "Tokenhoof"), contains("token"), resolved=False)

    def test_link_to_a_listed_file_inside_the_addons_tree(self):
        target = self.touch("Interface", "AddOns", "TokenTracker", "auth.json")
        os.symlink(target, self.p("addon.txt"))
        self.assertDenied(self.p("addon.txt"), equals("auth.json"), resolved=True)

    def test_link_into_the_wtf_tree_resolves_to_an_exempt_location(self):
        self.touch("WTF", "Account", "ACCT", "TokenRealm", "Tokenhoof", "SavedVariables", "x.lua")
        os.symlink(self.p("WTF", "Account", "ACCT", "TokenRealm", "Tokenhoof"), self.p("char"),
                   target_is_directory=True)
        self.assertAllowed(self.p("char", "SavedVariables", "x.lua"))

    def test_link_to_a_listed_file_inside_the_wtf_tree(self):
        target = self.touch("WTF", "Account", "ACCT", "config-cache.wtf")
        os.symlink(target, self.p("cache.txt"))
        self.assertDenied(self.p("cache.txt"), equals("config-cache.wtf"), resolved=True)


@unittest.skipUnless(os.name == "nt", "Windows junctions")
class Junctions(TempCase):
    def junction(self, target, link):
        import _winapi
        if not hasattr(_winapi, "CreateJunction"):
            self.skipTest("_winapi.CreateJunction not available")
        _winapi.CreateJunction(target, link)
        self.addCleanup(os.rmdir, link)  # runs before the tree removal (cleanups are LIFO)
        return link

    def test_junction_into_a_denied_folder(self):
        self.mkdir(".codex", "inner")
        self.mkdir("WTF", "Account", "ACCT")
        junction = self.junction(self.p(".codex"), self.p("WTF", "Account", "ACCT", "SavedVariables"))
        self.assertDenied(os.path.join(junction, "inner", "x.lua"), equals(".codex"), resolved=True)

    def test_junction_into_a_token_folder(self):
        self.mkdir("Tokens", "SavedVariables")
        junction = self.junction(self.p("Tokens"), self.p("acct"))
        self.assertDenied(os.path.join(junction, "SavedVariables"), contains("token"), resolved=True)

    def test_junction_into_the_wtf_tree_is_allowed(self):
        self.mkdir("WTF", "Account", "ACCT", "TokenRealm", "Tokenhoof", "SavedVariables")
        junction = self.junction(self.p("WTF", "Account", "ACCT", "TokenRealm", "Tokenhoof"), self.p("char"))
        self.assertAllowed(os.path.join(junction, "SavedVariables"))

    def test_junction_into_the_addons_tree_is_allowed(self):
        self.mkdir("Interface", "AddOns", "TokenTracker", "Locales")
        junction = self.junction(self.p("Interface", "AddOns", "TokenTracker"), self.p("addon"))
        self.assertAllowed(os.path.join(junction, "Locales"))

    def test_junction_inside_the_addons_tree_to_a_secret_folder_outside_it(self):
        self.mkdir("Secretariat", "inner")
        self.mkdir("Interface", "AddOns")
        junction = self.junction(self.p("Secretariat"), self.p("Interface", "AddOns", "SecretSauce"))
        self.assertDenied(os.path.join(junction, "inner"), contains("secret"), resolved=True)


if __name__ == "__main__":
    unittest.main()
