"""KGD-C7a1/C7a2 tests for waypoint/toc_reader.py (addon TOC reader) and scripts/toc_reader.py.

Synthetic fixtures only (tests/fixtures/toc/, invented addon names); every variant that needs
odd bytes (CRLF, BOM, CR, invalid UTF-8, NUL, oversize) or odd files (symlinks, FIFOs,
unreadable entries) is built in a temp dir here. No network, never waypoint.db. Where Windows
cannot build a case (control characters in names) it is simulated with a patch, or the test is
skipped with the reason. Unreadable files and unlistable folders are real on Windows too (an icacls
deny ACE, tests/_winperm.deny_read), with the patched variants kept as *_simulated; a FIFO there is
a symlink to a named pipe (tests/_symlinks.make_fifo), used only where the code under test follows
the path (an lstat-based refusal sees a symlink, so those tests stay POSIX-only).
"""
import contextlib
import errno
import hashlib
import io
import json
import ntpath
import os
import posixpath
import random
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, HERE)

from _symlinks import make_fifo, require_symlinks  # noqa: E402  (D-010: skip only where symlinks cannot be made)
from _winperm import deny_read  # noqa: E402  (chmod on POSIX, an icacls deny ACE on Windows)
from waypoint import schema_check  # noqa: E402
from waypoint import toc_reader as tr  # noqa: E402
from waypoint.lua_sv import FORBIDDEN_NAMES  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "toc")
GOLDEN = os.path.join(FIX, "expected-scan.json")
SCRIPT = os.path.join(ROOT, "scripts", "toc_reader.py")
SCHEMA_NAME = "v1/addon-toc.schema.json"
SCHEMA_SOURCE = "contract/v1/addon-toc.schema.json"
BASE_DIGEST = "sha256:ee03e5e3ac8ab3917d199367c090dba410abbe3b1701df03d97e6c932ac98ecc"  # pinned at 8251624
FIXED_MTIME = 1764504000  # every fixture file gets this mtime before the golden scan
FIXED_MTIME_UTC = "2025-11-30T12:00:00Z"
OLD_NS = FIXED_MTIME * 10 ** 9  # a directory mtime set before a change, so the change always moves it
MIB = 1 << 20
IDENTITY = {"X-Curse-Project-ID": "x_curse_project_id", "X-Wago-ID": "x_wago_id", "X-Website": "x_website",
            "X-GitHub": "x_github", "X-GitHub-Repo": "x_github_repo", "Website": "website", "URL": "url"}
SCALARS = {"Title": "title", "Notes": "notes", "Author": "author", "Version": "version", **IDENTITY}
LIST_NAMES = {"required_deps", "optional_deps", "saved_variables", "saved_variables_per_character",
              "allow_load_game_type", "exclude_load_game_type"}
FIELD_NAMES = set(SCALARS.values()) | LIST_NAMES | {"interface", "interface_by_flavor", "load_on_demand"}
IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0

# KGD-rails-credential-deny: the reader runs the shared credential path check (waypoint/path_deny.py)
# first, and its os.path.realpath lstat()s the path being judged. The tests below script the READER'S
# OWN lstat sequence (the nth lstat of a path reports a change, or a change happens right before it), so
# while this module runs, os.path.realpath resolves with the real os.lstat: its calls are neither counted
# nor altered by those scripts. Nothing else changes: realpath still resolves the real file system.
_REAL_LSTAT, _REAL_REALPATH = os.lstat, os.path.realpath


def _realpath_with_real_lstat(path, *args, **kwargs):
    scripted = os.lstat
    os.lstat = _REAL_LSTAT
    try:
        return _REAL_REALPATH(path, *args, **kwargs)
    finally:
        os.lstat = scripted


_REALPATH_PATCH = mock.patch("os.path.realpath", _realpath_with_real_lstat)


def setUpModule():
    _REALPATH_PATCH.start()


def tearDownModule():
    _REALPATH_PATCH.stop()


def write(path, data: bytes):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return path


def parse(text, name="Test.toc"):
    data = text.encode("utf-8") if isinstance(text, str) else text
    return tr.parse_toc_bytes(data, file_name=name)


def fields(text):
    return parse(text)["fields"]


def issues(text):
    return [(i["field"], i["code"]) for i in parse(text)["issues"]]


def run(*argv):
    """(exit code, stdout text, stderr text) of tr.main in-process."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = tr.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def run_cli(*argv):
    """(exit code, stdout bytes, stderr text) of the script in a real process."""
    proc = subprocess.run([sys.executable, "-B", SCRIPT, *argv], capture_output=True)
    return proc.returncode, proc.stdout, proc.stderr.decode("utf-8", "replace")


def copy_fixture(dest):
    """The committed fixture addons tree copied to dest, every file's mtime set to FIXED_MTIME."""
    shutil.copytree(os.path.join(FIX, "addons"), dest)
    for d, _, fs in os.walk(dest):
        for f in fs:
            os.utime(os.path.join(d, f), (FIXED_MTIME, FIXED_MTIME))
    return dest


def tree_state(root):
    """Every entry under root (never followed): kind, bytes, mode and mtime."""
    out = []
    for d, dirs, fs in os.walk(root):
        for name in sorted(dirs + fs):
            p = os.path.join(d, name)
            st = os.lstat(p)
            data = None
            if stat.S_ISREG(st.st_mode) and st.st_mode & stat.S_IRUSR:
                with open(p, "rb") as fh:
                    data = hashlib.sha256(fh.read()).hexdigest()
            out.append((os.path.relpath(p, root), stat.S_IFMT(st.st_mode), stat.S_IMODE(st.st_mode),
                        st.st_mtime_ns, data))
    return sorted(out)


def symlink_or_skip(test, target, link, **kw):
    """os.symlink, or skip this test (or subtest) with the D-010 reason where the shared probe
    (tests/_symlinks) cannot create symlinks. Any other failure to create the link is an error."""
    require_symlinks(test)
    os.symlink(target, link, **kw)


def open_spy():
    """(list of paths os.open was called with, the patch)."""
    opened, real = [], os.open
    return opened, mock.patch("os.open", side_effect=lambda q, *a, **k: (opened.append(os.fspath(q)), real(q, *a, **k))[1])


class StatProxy:
    """A stat result with some attributes overridden (size, inode, Windows attributes)."""

    def __init__(self, real, **over):
        self._real, self._over = real, over

    def __getattr__(self, name):
        return self._over[name] if name in self._over else getattr(self._real, name)


class EntryProxy:
    """An os.DirEntry whose stat() can fail or report other attributes."""

    def __init__(self, real, exc=None, name=None, **over):
        self._real, self._exc, self._over = real, exc, over
        self.name, self.path = name or real.name, real.path

    def stat(self, follow_symlinks=True):
        if self._exc is not None:
            raise self._exc
        st = self._real.stat(follow_symlinks=follow_symlinks)
        return StatProxy(st, **self._over) if self._over else st


class FakeScandir:
    """Context manager + iterator over a prepared entry list; can fail after `fail_after` entries."""

    def __init__(self, entries, fail_after=None):
        self.entries, self.fail_after = entries, fail_after

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        for i, entry in enumerate(self.entries):
            if self.fail_after is not None and i == self.fail_after:
                raise OSError(errno.EIO, "Input/output error")
            yield entry


REAL_SCANDIR = os.scandir


def scandir_patch(transform):
    """Patch os.scandir: transform(path, [real entries]) -> FakeScandir."""
    def fake(path="."):
        with REAL_SCANDIR(path) as it:
            entries = list(it)
        return transform(os.fspath(path), entries)
    return mock.patch("os.scandir", side_effect=fake)


def lstat_nth(path, nth, onward=False, **over):
    """Patch os.lstat: the nth call (1-based) for `path`, and with onward every later one too, reports
    `over` (callables get the real value)."""
    real, calls = os.lstat, []

    def fake(q, *a, **k):
        st = real(q, *a, **k)
        if os.fspath(q) == path:
            calls.append(q)
            if len(calls) == nth or (onward and len(calls) > nth):
                return StatProxy(st, **{n: v(getattr(st, n)) if callable(v) else v for n, v in over.items()})
        return st
    return mock.patch("os.lstat", side_effect=fake)


def listed_as(name, **over):
    """Patch os.scandir: the listed entry `name` reports `over` from its stat() (callables get the real value)."""
    def transform(path, entries):
        out = []
        for e in entries:
            if e.name == name:
                st = e.stat(follow_symlinks=False)
                e = EntryProxy(e, **{n: v(getattr(st, n)) if callable(v) else v for n, v in over.items()})
            out.append(e)
        return FakeScandir(out)
    return scandir_patch(transform)


def denied(name, target):
    """Patch os.<name> (scandir or open): `target` raises PermissionError, as an unreadable entry would."""
    real = getattr(os, name)

    def fake(q=".", *a, **k):
        if os.fspath(q) == target:
            raise PermissionError(errno.EACCES, "Permission denied")
        return real(q, *a, **k)
    return mock.patch(f"os.{name}", side_effect=fake)


@contextlib.contextmanager
def odd_dir(path):
    """Directory `path`, made for real where the OS allows its name. Windows refuses a name with a
    control character below 0x20 (WinError 123): there a stand-in directory is made, and os.lstat of
    `path` and the parent's listing report it under `path`'s name, so the reader's own name rule is
    still what refuses it. Yields the directory that really holds the files."""
    try:
        os.makedirs(path)
    except OSError:
        if os.name != "nt":
            raise
    else:
        yield path
        return
    parent, name = os.path.split(path)
    stand_in = os.path.join(parent, "StandIn")
    os.makedirs(stand_in)
    real_lstat = os.lstat
    rename = lambda p, es: FakeScandir([EntryProxy(e, name=name) if e.name == "StandIn" else e for e in es])
    with mock.patch("os.lstat", side_effect=lambda q, *a, **k: real_lstat(stand_in if os.fspath(q) == path else q,
                                                                           *a, **k)), scandir_patch(rename):
        yield stand_in


def after_listing(target, action):
    """Patch tr._list_dir: right after directory `target` is listed, action() runs (a change made
    between the reader's first look at the directory and its recheck)."""
    real = tr._list_dir

    def fake(path, what):
        entries = real(path, what)
        if os.fspath(path) == target:
            action()
        return entries
    return mock.patch.object(tr, "_list_dir", side_effect=fake)


def before_nth_lstat(path, nth, action):
    """Patch os.lstat: action() runs right before the nth lstat (1-based) of `path`."""
    real, calls = os.lstat, []

    def fake(q, *a, **k):
        if os.fspath(q) == path:
            calls.append(q)
            if len(calls) == nth:
                action()
        return real(q, *a, **k)
    return mock.patch("os.lstat", side_effect=fake)


CHANGES = ("add", "remove", "rename", "mtime", "replaced", "symlink")


def rename(a, b):
    """os.rename, retried for up to 5 s on PermissionError: on Windows a scanner may hold a file that
    was just written open for a moment, and a directory holding it cannot be renamed until it lets go."""
    for attempt in range(50):
        try:
            return os.rename(a, b)
        except PermissionError:
            if attempt == 49:
                raise
            time.sleep(0.1)


def change_dir(kind, d):
    """Change directory d (which holds a.txt) the way `kind` says."""
    if kind == "add":
        write(os.path.join(d, "new.txt"), b"x")
    elif kind == "remove":
        os.remove(os.path.join(d, "a.txt"))
    elif kind == "rename":
        rename(os.path.join(d, "a.txt"), os.path.join(d, "b.txt"))
    elif kind == "mtime":
        os.utime(d, ns=(OLD_NS + 10 ** 9, OLD_NS + 10 ** 9))
    elif kind == "replaced":  # another directory, same name, entries and mtime: only the identity differs
        st = os.lstat(d)
        rename(d, d + "-old")
        shutil.copytree(d + "-old", d)
        os.utime(d, ns=(st.st_atime_ns, st.st_mtime_ns))
    elif kind == "symlink":
        rename(d, d + "-old")
        os.symlink(d + "-old", d, target_is_directory=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="toc-test-")
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        for d, dirs, _ in os.walk(self.tmp):  # undo chmod 000 so the tree can be removed
            for name in dirs:
                p = os.path.join(d, name)
                if not os.path.islink(p):
                    os.chmod(p, 0o755)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def addon(self, folder, files, parent=None):
        """Create parent/folder with {name: bytes or str}; returns the folder path."""
        base = os.path.join(parent or self.tmp, folder)
        os.makedirs(base, exist_ok=True)
        for name, data in files.items():
            write(os.path.join(base, name), data.encode("utf-8") if isinstance(data, str) else data)
        return base

    def assertRefused(self, *argv, says=None):
        code, out, err = run(*argv)
        self.assertEqual(code, 2, err)
        self.assertEqual(out, "", "nothing on stdout on exit 2")
        self.assertIn("REFUSED (exit 2)", err)
        if says is not None:
            self.assertIn(says, err)
        return err

    def assertOk(self, *argv):
        code, out, err = run(*argv)
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        validate_both(self, doc)
        return doc


def load_schema():
    return schema_check.load_schema(SCHEMA_NAME)


def stdlib_errors(doc):
    schema = load_schema()
    errors = []
    schema_check._check(schema, schema, doc, "$", errors)  # the stdlib validator, even with jsonschema
    return errors


def jsonschema_errors(doc):
    """None if jsonschema is not installed (CI installs it)."""
    try:
        from jsonschema import Draft202012Validator
    except ImportError:
        return None
    return [e.message for e in Draft202012Validator(load_schema()).iter_errors(doc)]


def validate_both(test, doc):
    test.assertEqual(stdlib_errors(doc), [])
    js = jsonschema_errors(doc)
    if js is not None:
        test.assertEqual(js, [])


# ---------------------------------------------------------------------- parsing rules

class NotDeclared(unittest.TestCase):
    """Missing is never 0/false: null for scalars (and interface), [] for lists."""

    def test_empty_toc(self):
        f = fields(b"")
        self.assertEqual(set(f), FIELD_NAMES)
        for name in set(SCALARS.values()) | {"interface", "load_on_demand"}:
            self.assertIsNone(f[name], name)
        for name in LIST_NAMES:
            self.assertEqual(f[name], [], name)
        self.assertEqual(f["interface_by_flavor"], {})
        self.assertEqual(parse(b"")["issues"], [])

    def test_absent_is_null_not_false(self):
        f = fields("## Title: x\nA.lua\n")
        self.assertIsNone(f["load_on_demand"])
        self.assertIsNone(f["interface"])

    def test_declared_empty_values(self):
        f = fields("## Notes:\n## SavedVariables:\n## OptionalDeps: ,\n## X-Wago-ID:\n")
        self.assertEqual((f["notes"], f["x_wago_id"]), ("", ""))
        self.assertEqual(f["saved_variables"], [])
        self.assertEqual(f["optional_deps"], [])


class Scalars(unittest.TestCase):
    def test_every_recognised_scalar_echoes_in_any_ascii_case(self):
        for key, field in SCALARS.items():
            for spelled in (key, key.upper(), key.lower(), key.swapcase()):
                with self.subTest(key=spelled):
                    f = fields(f"## {spelled}: value of {field}: kept\n")
                    self.assertEqual(f[field], f"value of {field}: kept")
                    self.assertEqual(issues(f"## {spelled}: v\n"), [])

    def test_non_ascii_key_is_not_recognised(self):
        # long s (casefolds to 's'), Kelvin sign (lowercases to 'k'), dotted I, fullwidth letters
        for text in ("## Verſion: 1\n", "## Title\u0130: x\n", "## \uff34itle: x\n", "## LoadOnDemand\u212a: 1\n",
                     "## X-Wago-\u0130D: x\n", "## U\u0280L: x\n"):
            with self.subTest(text=text):
                r = parse(text)
                self.assertEqual(r, parse(b""))

    def test_keys_and_values_trimmed(self):
        f = fields("##   TITLE  :   Spaced  \n##notes:x\n")
        self.assertEqual((f["title"], f["notes"]), ("Spaced", "x"))

    def test_metadata_anywhere(self):
        self.assertEqual(fields("A.lua\nB.lua\n## Title: late\n")["title"], "late")

    def test_version_placeholder(self):
        for v in ("@project-version@", "v@project-abbreviated-hash@", "1.0-@build@"):
            self.assertIsNone(fields(f"## Version: {v}\n")["version"], v)
            self.assertEqual(issues(f"## Version: {v}\n"), [("version", "version_placeholder")])
        self.assertEqual(fields("## Version: 1.0@beta\n")["version"], "1.0@beta")
        self.assertEqual(fields("## Notes: @project-version@\n")["notes"], "@project-version@")

    def test_no_toc_key_name_reaches_the_output(self):
        keys = ("Title-deDE", "X-Category", "Group", "IconTexture", "K" * 300, "/home/someone/key", "X-Secret-Key",
                "Dep-Something", "")
        text = "".join(f"##{' ' if k else ''}{k}: secretvalue\n" for k in keys) + "## Title: t\n"
        r = parse(text)
        self.assertEqual(r["issues"], [])
        self.assertEqual(r["fields"], {**parse(b"")["fields"], "title": "t"})
        blob = json.dumps(r)
        for needle in ("secretvalue", "dede", "category", "Group", "KKKK", "someone", "Secret", "Dep-"):
            self.assertNotIn(needle, blob)


class Interface(unittest.TestCase):
    def test_valid(self):
        for value, want in (("11507", [11507]), ("11507,11508", [11507, 11508]), ("11507 11508", [11507, 11508]),
                            (" 11507 ,\t 11508 ", [11507, 11508]), ("11507,,11508", [11507, 11508]), ("1", [1]),
                            ("99999999", [99999999]), ("011507", [11507]), ("000000000001", [1]),
                            ("11507,11507", [11507, 11507])):
            self.assertEqual(fields(f"## Interface: {value}\n")["interface"], want, value)
            self.assertEqual(issues(f"## Interface: {value}\n"), [], value)

    def test_invalid_token_nulls_whole_field(self):
        for value in ("0", "00", "-1", "1.5", "abc", "11507, abc", "100000000", "0100000000", "", "+11507",
                      "11507a", "1" * 13, "0000000000001", "9" * 8000, "1_000", "0x10", "1e3",
                      "\u0661\u0661\u0665\u0660\u0667", "110000\u2028110100", "110000\u00a0", "\x0b110000"):
            with self.subTest(value=value[:20]):
                self.assertIsNone(fields(f"## Interface: {value}\n")["interface"])
                self.assertEqual(issues(f"## Interface: {value}\n"), [("interface", "invalid_value")])

    def test_by_flavor(self):
        f = fields("## Interface-Vanilla: 11508, 11509\n## Interface-MAINLINE: 011507\n")
        self.assertEqual(f["interface_by_flavor"], {"vanilla": [11508, 11509], "mainline": [11507]})
        self.assertIsNone(f["interface"])
        f = fields("## Interface-Vanilla: x\n## Interface-Classic_2: 11504\n")
        self.assertEqual(f["interface_by_flavor"], {"vanilla": None, "classic_2": [11504]})
        self.assertEqual(issues("## Interface-Vanilla: x\n"), [("interface_by_flavor.vanilla", "invalid_value")])
        self.assertEqual(fields("## Interface-" + "a" * 32 + ": 1\n")["interface_by_flavor"], {"a" * 32: [1]})

    def test_by_flavor_duplicate(self):
        text = "## Interface-Vanilla: 1\n## interface-VANILLA: 2\n"
        self.assertEqual(fields(text)["interface_by_flavor"], {"vanilla": None})
        self.assertEqual(issues(text), [("interface_by_flavor.vanilla", "duplicate_field")])

    def test_bad_flavor_dropped_with_one_issue(self):
        bad = ("Interface-", "Interface- Vanilla", "Interface-Van illa", "Interface-" + "a" * 33, "Interface-main-line",
               "Interface-\u212a", "INTERFACE-stra\u00dfe", "Interface-/home/someone", "Interface-a.b")
        for key in bad:
            with self.subTest(key=key):
                r = parse(f"## {key}: 1\n## Interface-Vanilla: 2\n")
                self.assertEqual(r["fields"]["interface_by_flavor"], {"vanilla": [2]})
                self.assertEqual([(i["field"], i["code"]) for i in r["issues"]],
                                 [("interface_by_flavor", "invalid_value")])
                self.assertNotIn(key[10:].lower() or "\x00", json.dumps(r, ensure_ascii=False).lower())
        r = parse("".join(f"## {k}: 1\n" for k in bad))
        self.assertEqual(len(r["issues"]), 1)
        self.assertTrue(r["issues"][0]["detail"].startswith(f"{len(bad)} "), r["issues"][0]["detail"])
        self.assertEqual(fields("## Interface -Vanilla: 1\n## InterfaceVanilla: 1\n"), parse(b"")["fields"])

    def test_numbers_are_only_echoed(self):
        """No Interface guessing: changing the numbers changes only the interface fields."""
        with open(os.path.join(FIX, "addons", "ExampleBars", "ExampleBars_Mainline.toc"), "rb") as fh:
            data = fh.read()
        a = tr.parse_toc_bytes(data, file_name="a.toc")
        b = tr.parse_toc_bytes(data.replace(b"11507", b"99999999").replace(b"11508", b"1"), file_name="a.toc")
        self.assertEqual((a["fields"]["interface"], b["fields"]["interface"]), ([11507], [99999999]))
        self.assertEqual(b["fields"]["interface_by_flavor"], {"vanilla": [1, 11509]})
        changed = {k for k in a["fields"] if a["fields"][k] != b["fields"][k]}
        self.assertEqual(changed, {"interface", "interface_by_flavor"})
        self.assertEqual(a["issues"], b["issues"])
        self.assertEqual(set(a["fields"]), FIELD_NAMES)  # no derived field (expansion, flavor, current)


class Lists(unittest.TestCase):
    def test_required_deps_union_in_file_order_deduplicated(self):
        self.assertEqual(fields("## Dependencies: A, B\n## RequiredDeps: B, C\n")["required_deps"], ["A", "B", "C"])
        self.assertEqual(fields("## RequiredDeps: C, A\n## Dependencies: A, B, A\n")["required_deps"], ["C", "A", "B"])
        self.assertEqual(fields("## requireddeps: X\n")["required_deps"], ["X"])

    def test_required_deps_problem_in_either_key_nulls_union(self):
        for text, code in (("## Dependencies: A\n## dependencies: B\n## RequiredDeps: C\n", "duplicate_field"),
                           ("## Dependencies: A\n## RequiredDeps: C [AllowLoadGameType x]\n", "conditional_value"),
                           ("## RequiredDeps: " + "x" * 8193 + "\n## Dependencies: A\n", "value_too_long")):
            with self.subTest(code=code):
                self.assertIsNone(fields(text)["required_deps"])
                self.assertEqual(issues(text), [("required_deps", code)])

    def test_dep_prefix_keys_are_not_read(self):
        self.assertEqual(fields("## Dep1: A\n## DepFoo: B\n## Deps: C\n")["required_deps"], [])

    def test_empty_items_dropped_without_issue(self):
        text = "## OptionalDeps: a,,b, ,c,\n## SavedVariables: X,,Y\n## SavedVariablesPerCharacter: ,Z\n"
        f = fields(text)
        self.assertEqual((f["optional_deps"], f["saved_variables"], f["saved_variables_per_character"]),
                         (["a", "b", "c"], ["X", "Y"], ["Z"]))
        self.assertEqual(issues(text), [])

    def test_items_trimmed_of_ascii_blanks_only(self):
        for ch in ("\u2028", "\u00a0", "\x0b"):
            f = fields(f"## OptionalDeps: A,{ch}B{ch}, C ,\t\n## SavedVariables: {ch}\n")
            self.assertEqual((f["optional_deps"], f["saved_variables"]), (["A", f"{ch}B{ch}", "C"], [ch]))

    def test_duplicate_list_key_is_null_not_empty(self):
        text = "## SavedVariables: A\n## SAVEDVARIABLES: B\n"
        self.assertIsNone(fields(text)["saved_variables"])
        self.assertEqual(issues(text), [("saved_variables", "duplicate_field")])

    def test_game_types_lowercase_ascii_words(self):
        f = fields("## AllowLoadGameType: Mainline, Classic\n## ExcludeLoadGameType: vanilla\n")
        self.assertEqual((f["allow_load_game_type"], f["exclude_load_game_type"]), (["mainline", "classic"], ["vanilla"]))
        for bad in ("mainline classic", "main-line", "mainline, plunder storm", "\u212aitty", "ma\u0130nline",
                    "mainline\u2028"):
            text = f"## AllowLoadGameType: {bad}\n"
            self.assertIsNone(fields(text)["allow_load_game_type"], bad)
            self.assertEqual(issues(text), [("allow_load_game_type", "invalid_value")], bad)


class LoadOnDemand(unittest.TestCase):
    def test_values(self):
        self.assertIs(fields("## LoadOnDemand: 1\n")["load_on_demand"], True)
        self.assertIs(fields("## LoadOnDemand: 0\n")["load_on_demand"], False)
        self.assertIs(fields("## loadondemand:\t1 \t\n")["load_on_demand"], True)
        for bad in ("yes", "true", "", "2", "01", "1\u2028", "\u00a01", "0\x0c"):
            text = f"## LoadOnDemand: {bad}\n"
            self.assertIsNone(fields(text)["load_on_demand"], bad)
            self.assertEqual(issues(text), [("load_on_demand", "invalid_value")], bad)

    def test_duplicate(self):
        text = "## LoadOnDemand: 1\n## LoadOnDemand: 1\n"
        self.assertIsNone(fields(text)["load_on_demand"])
        self.assertEqual(issues(text), [("load_on_demand", "duplicate_field")])


class ValueRules(unittest.TestCase):
    def test_value_too_long(self):
        self.assertEqual(fields("## Title: " + "x" * 8192 + "\n")["title"], "x" * 8192)
        long = "x" * 8193
        for key, field in (("Title", "title"), ("SavedVariables", "saved_variables"), ("Interface", "interface"),
                           ("X-GitHub-Repo", "x_github_repo")):
            text = f"## {key}: {long}\n"
            self.assertIsNone(fields(text)[field], key)
            self.assertEqual(issues(text), [(field, "value_too_long")], key)

    def test_duplicate_recognised_key_is_null(self):
        for key, field in SCALARS.items():
            text = f"## {key}: 1\n## {key.upper()}: 1\n"
            self.assertIsNone(fields(text)[field], key)
            self.assertEqual(issues(text), [(field, "duplicate_field")], key)

    def test_conditional_value(self):
        for key, field in (("Title", "title"), ("Dependencies", "required_deps"), ("SavedVariables", "saved_variables"),
                           ("Interface", "interface"), ("URL", "url")):
            for cond in ("[AllowLoadGameType mainline]", "[excludeloadgametype classic]",
                         "[ AllowLoadGameType vanilla, mainline ]"):
                text = f"## {key}: Value {cond}\n"
                self.assertEqual(issues(text), [(field, "conditional_value")], text)
                self.assertIsNone(fields(text)[field], text)

    def test_issues_sorted_and_detail_bounded(self):
        text = "## Version: @v@\n## Title: a\n## Title: b\n## X-Wago-ID: 1\n## x-wago-id: 2\n## LoadOnDemand: x\n"
        got = parse(text)["issues"]
        self.assertEqual([(i["field"], i["code"]) for i in got],
                         sorted([("version", "version_placeholder"), ("title", "duplicate_field"),
                                 ("x_wago_id", "duplicate_field"), ("load_on_demand", "invalid_value")]))
        self.assertTrue(all(len(i["detail"]) <= 200 and set(i) == {"field", "code", "detail"} for i in got))
        self.assertEqual(tr.ISSUE_CODES, ("conditional_value", "duplicate_field", "invalid_value", "value_too_long",
                                          "version_placeholder"))

    def test_detail_never_carries_values(self):
        text = ("## Title: SecretTitleA\n## Title: SecretTitleB\n## LoadOnDemand: SecretFlag\n"
                "## Interface: Secret1\n## Author: Secret" + "x" * 9000 + "\n")
        for i in parse(text)["issues"]:
            self.assertNotIn("Secret", i["detail"])

    def test_overlaps_report_every_code(self):
        cases = {
            "## Version: @build@ [AllowLoadGameType game]\n": [("version", "conditional_value"),
                                                                ("version", "version_placeholder")],
            "## Version: @build@\n## Version: x [AllowLoadGameType game]\n": [
                ("version", "conditional_value"), ("version", "duplicate_field"), ("version", "version_placeholder")],
            "## Version: @build@\n## Version: 1.0\n": [("version", "duplicate_field"), ("version", "version_placeholder")],
            "## Title: a [AllowLoadGameType x]\n## Title: b\n": [("title", "conditional_value"),
                                                                ("title", "duplicate_field")],
            "## Title: " + "x" * 8193 + " [AllowLoadGameType x]\n": [("title", "conditional_value"),
                                                                     ("title", "value_too_long")],
        }
        for text, want in cases.items():
            with self.subTest(text=text[:40]):
                self.assertEqual(issues(text), want)
                self.assertIsNone(fields(text)["version" if "Version" in text else "title"])


class ConditionalSuffix(unittest.TestCase):
    """An inline condition is a SUFFIX: one or more [AllowLoadGameType ...] / [ExcludeLoadGameType ...]
    groups at the end of the value. The same text anywhere else is literal."""

    def test_mid_text_is_literal(self):
        for value in ("Discuss [AllowLoadGameType Mainline] below", "[ExcludeLoadGameType classic] first",
                      "A [AllowLoadGameType x] B", "Bars [Beta]", "Bars [AllowLoadGameTypes x]",
                      "Bars [AllowLoadGameType x] [Beta]", "Bars [AllowLoadGameType x"):
            with self.subTest(value=value):
                self.assertEqual(fields(f"## Title: {value}\n")["title"], value)
                self.assertEqual(issues(f"## Title: {value}\n"), [])
        self.assertEqual(issues("## Interface: [AllowLoadGameType mainline] 110000\n"), [("interface", "invalid_value")])

    def test_suffix_groups(self):
        for value in ("Bars [AllowLoadGameType mainline]", "Bars [allowloadgametype mainline]  ",
                      "Bars [AllowLoadGameType mainline] [ExcludeLoadGameType classic]",
                      "Bars [AllowLoadGameType mainline][ExcludeLoadGameType vanilla, classic]\t",
                      "[AllowLoadGameType mainline]", "Bars [ AllowLoadGameType vanilla ]",
                      "A [AllowLoadGameType x] B [ExcludeLoadGameType y]", "Bars [AllowLoadGameType]"):
            with self.subTest(value=value):
                self.assertIsNone(fields(f"## Title: {value}\n")["title"])
                self.assertEqual(issues(f"## Title: {value}\n"), [("title", "conditional_value")])


class Lines(unittest.TestCase):
    BASE = ["## Title: Example", "# a comment", "", "Core.lua", "## Notes: n", "Bars.lua"]

    def test_line_endings_equivalent(self):
        want = parse("\n".join(self.BASE) + "\n")
        for sep in ("\r\n", "\r", "\n"):
            for tail in ("", sep):
                self.assertEqual(parse(sep.join(self.BASE) + tail), want, repr(sep))
        self.assertEqual(parse("## Title: Example\r\n# a comment\r\rCore.lua\n## Notes: n\r\nBars.lua"), want)
        self.assertEqual((want["fields"]["title"], want["fields"]["notes"]), ("Example", "n"))

    def test_bom_stripped_once(self):
        data = b"\xef\xbb\xbf" + "\r\n".join(self.BASE).encode()
        self.assertEqual(parse(data), parse("\n".join(self.BASE)))
        self.assertIsNone(fields(b"\xef\xbb\xbf\xef\xbb\xbf## Title: x\n")["title"])  # a second BOM is text

    def test_only_cr_lf_split(self):
        for sep in ("\x0b", "\x0c", "\x85", "\u2028", "\u2029", "\x1c", "\x1e"):
            f = fields(f"## Title: T{sep}## Notes: N\n")
            self.assertEqual(f["title"], f"T{sep}## Notes: N", repr(sep))
            self.assertIsNone(f["notes"], repr(sep))

    def test_comments_and_non_metadata(self):
        f = fields("# comment\n#Title: not metadata\n## no colon here\n ## Notes: leading space\n## Title: y\n")
        self.assertEqual((f["title"], f["notes"]), ("y", None))
        self.assertEqual(fields(f"##{chr(0x2028)}Title: x\n##\tTitle\t: y\n")["title"], "y")


class DecodeRefusals(unittest.TestCase):
    def test_invalid_utf8(self):
        for data in (b"## Title: \xff\n", b"\xc3\x28", b"## Title: \xed\xa0\x80\n", b"\xef\xbb"):
            with self.assertRaises(tr.TocError, msg=data):
                parse(data)

    def test_nul(self):
        for data in (b"\x00", b"## Title: a\x00b\n", "## Title: \u0000".encode()):
            with self.assertRaises(tr.TocError, msg=data):
                parse(data)

    def test_oversize_bytes(self):
        tr.parse_toc_bytes(b"#" * MIB, file_name="x.toc")
        with self.assertRaises(tr.TocError):
            tr.parse_toc_bytes(b"#" * (MIB + 1), file_name="x.toc")

    def test_constants(self):
        self.assertEqual((tr.MAX_TOC_BYTES, tr.MAX_ADDONS, tr.MAX_VALUE_CHARS), (MIB, 2000, 8192))


def timed_parse(test, expr):
    """Parse the bytes `expr` evaluates to in a child process; (seconds, result). A hang fails after 30 s."""
    code = ("import json, sys, time\n"
            f"sys.path.insert(0, {ROOT!r})\n"
            "from waypoint import toc_reader as t\n"
            f"data = {expr}\n"
            "start = time.perf_counter()\n"
            "result = t.parse_toc_bytes(data, file_name='A.toc')\n"
            "print(json.dumps({'seconds': time.perf_counter() - start, 'result': result}))\n")
    try:
        proc = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        test.fail(f"parse of {expr} did not finish in 30 s")
    test.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
    out = json.loads(proc.stdout)
    return out["seconds"], out["result"]


class LinearTime(unittest.TestCase):
    """Every pattern applied to TOC text is linear: a 1 MiB TOC parses in well under 2 s."""

    def assertFast(self, expr):
        seconds, result = timed_parse(self, expr)
        self.assertLess(seconds, 2.0, expr)
        return result

    def test_colonless_line(self):
        for ws in ("b' '", "b'\\t'", "b'k'"):
            r = self.assertFast(f"b'##' + {ws} * ({MIB} - 2)")
            self.assertEqual(r["issues"], [])

    def test_long_lines_with_a_colon(self):
        self.assertEqual(self.assertFast(f"b'##' + b' ' * ({MIB} - 10) + b'Title: x'")["fields"]["title"], "x")
        r = self.assertFast(f"b'## Notes: ' + b'x' * ({MIB} - 10)")
        self.assertEqual([i["code"] for i in r["issues"]], ["value_too_long"])
        r = self.assertFast(f"b'## Title: ' + b'[AllowLoadGameType x]' * ({MIB} // 24)")
        self.assertIn("value_too_long", [i["code"] for i in r["issues"]])
        r = self.assertFast(f"b'## Interface-' + b'a' * ({MIB} - 16) + b': 1'")
        self.assertEqual([i["code"] for i in r["issues"]], ["invalid_value"])

    def test_bounded_values(self):
        n = tr.MAX_VALUE_CHARS
        for body in ("@a", "[AllowLoadGameType x", "[AllowLoadGameType x] ", " ["):
            with self.subTest(body=body):
                value = f"{body!r} * {n // len(body)}"
                r = self.assertFast(f"('## Title: ' + {value} + '\\n' + ('## Version: ' + {value} + '\\n## Notes: '"
                                    f" + {value} + '\\n') * 60).encode()")
                self.assertGreater(len(r["issues"]), 0)


# ---------------------------------------------------------------------- selection and TOC size

class Selection(Base):
    ORDER = (("_Camelot", "camelot"), ("_Forever", "forever"), ("_Mainline", "mainline"), ("", "plain"),
             ("_Vanilla", "vanilla"))

    def test_order(self):
        for i, (suffix, label) in enumerate(self.ORDER):
            folder = self.addon(f"Foo{i}", {f"Foo{i}{s}.toc": f"## Title: {lab}\n" for s, lab in self.ORDER[i:]})
            rec = tr.read_addon_folder(folder)
            self.assertEqual((rec["status"], rec["toc"]["selected_by"]), ("ok", label))
            self.assertEqual(rec["toc"]["file"], f"Foo{i}{suffix}.toc")
            self.assertEqual(rec["fields"]["title"], label)
            self.assertEqual(rec["toc"]["candidates"], sorted(f"Foo{i}{s}.toc" for s, _ in self.ORDER[i:]))

    def test_casefold_match_keeps_disk_name(self):
        rec = tr.read_addon_folder(self.addon("Foo", {"FOO_mainline.TOC": "## Title: m\n", "foo.toc": "x"}))
        self.assertEqual((rec["toc"]["file"], rec["toc"]["selected_by"]), ("FOO_mainline.TOC", "mainline"))

    def test_no_selected_toc(self):
        rec = tr.read_addon_folder(self.addon("Foo", {"Other.toc": "## Title: o\n", "Foo_TBC.toc": "x"}))
        self.assertEqual(rec, {"folder": "Foo", "status": "no_selected_toc", "fields": None, "issues": [],
                               "toc": {"file": None, "selected_by": None, "candidates": ["Foo_TBC.toc", "Other.toc"],
                                       "size_bytes": None, "sha256": None, "mtime_utc": None}})

    def test_no_toc(self):
        for files in ({}, {"Foo.lua": "x", "Foo.toc.bak": "x", "readme.txt": "x", "Libs/Foo.toc": "x"}):
            folder = self.addon(f"Foo{len(files)}", files)
            self.assertEqual(tr.read_addon_folder(folder), {"folder": os.path.basename(folder), "status": "no_toc",
                                                            "toc": None, "fields": None, "issues": []})

    def test_only_selected_toc_opened(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: p\n", "Foo_Vanilla.toc": "x", "Other.toc": "x",
                                    "Core.lua": "x", "Foo_Mainline.toc": "## Title: m\n"})
        opened, patch = open_spy()
        with patch:
            rec = tr.read_addon_folder(folder)
        self.assertEqual(rec["toc"]["file"], "Foo_Mainline.toc")
        self.assertEqual(opened, [os.path.join(folder, "Foo_Mainline.toc")])

    def test_toc_case_collision_refused(self):
        folder = self.addon("Foo", {"Foo.toc": "a", "FOO.toc": "b"})
        if len(os.listdir(folder)) != 2:
            self.skipTest("case-insensitive file system")
        self.assertRefused("addon", folder, says="differ only by case")

    def test_non_toc_entries_never_inspected(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        pipe = os.path.join(folder, "pipe.lua")
        make_fifo(self, pipe)  # POSIX: a FIFO; Windows: a symlink to a named pipe (tests/_symlinks)
        self.assertTrue(stat.S_ISFIFO(os.stat(pipe).st_mode), "precondition: pipe.lua is a FIFO or named pipe")
        os.mkdir(os.path.join(folder, "Libs"))
        self.assertEqual(tr.read_addon_folder(folder)["status"], "ok")

    def test_record_shape(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        os.utime(os.path.join(folder, "Foo.toc"), (1700000000, 1700000000))
        rec = tr.read_addon_folder(folder)
        self.assertEqual(set(rec), {"folder", "status", "toc", "fields", "issues"})
        self.assertEqual(rec["toc"], {"file": "Foo.toc", "selected_by": "plain", "candidates": ["Foo.toc"],
                                      "size_bytes": 12, "sha256": hashlib.sha256(b"## Title: t\n").hexdigest(),
                                      "mtime_utc": "2023-11-14T22:13:20Z"})
        self.assertEqual(set(rec["fields"]), FIELD_NAMES)


class TocTooLarge(Base):
    """A selected TOC over 1 MiB (by lstat) is a fact in addon and scan mode (status toc_too_large, never
    opened); an oversize unselected candidate is only listed; in file mode an oversize file refuses."""

    BIG = b"#" * (MIB + 1)
    EXACT = b"## Title: t\n" + b"#" * (MIB - 12)

    def test_selected_oversize_is_a_record_and_never_opened(self):
        folder = self.addon("Foo", {"Foo.toc": self.BIG, "Foo_Vanilla.toc": "## Title: v\n"})
        os.utime(os.path.join(folder, "Foo.toc"), (FIXED_MTIME, FIXED_MTIME))
        want = {"folder": "Foo", "status": "toc_too_large", "fields": None, "issues": [],
                "toc": {"file": "Foo.toc", "selected_by": "plain", "candidates": ["Foo.toc", "Foo_Vanilla.toc"],
                        "size_bytes": MIB + 1, "sha256": None, "mtime_utc": None}}
        opened, patch = open_spy()
        with patch:
            self.assertEqual(tr.read_addon_folder(folder), want)
            self.assertEqual(self.assertOk("addon", folder)["addons"], [want])
            self.assertEqual(self.assertOk("scan", self.tmp)["addons"], [want])
        self.assertEqual([p for p in opened if p.startswith(self.tmp)], [])

    def test_scan_does_not_fail_on_an_oversize_toc(self):
        self.addon("Big", {"Big.toc": self.BIG})
        self.addon("Good", {"Good.toc": "## Title: g\n"})
        code, out, err = run_cli("scan", self.tmp)
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertEqual([(r["folder"], r["status"]) for r in doc["addons"]], [("Big", "toc_too_large"), ("Good", "ok")])
        validate_both(self, doc)

    def test_size_comes_from_lstat_and_nothing_is_opened(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        big = lambda p, es: FakeScandir([EntryProxy(e, st_size=MIB + 5) if e.name == "Foo.toc" else e for e in es])
        opened, patch = open_spy()
        with scandir_patch(big), patch:
            rec = tr.read_addon_folder(folder)
        self.assertEqual((rec["status"], rec["toc"]["size_bytes"]), ("toc_too_large", MIB + 5))
        self.assertEqual(opened, [])

    def test_exactly_1_mib_is_read(self):
        folder = self.addon("Foo", {"Foo.toc": self.EXACT})
        rec = self.assertOk("addon", folder)["addons"][0]
        self.assertEqual((rec["status"], rec["toc"]["size_bytes"], rec["fields"]["title"]), ("ok", MIB, "t"))
        self.assertEqual(self.assertOk("file", os.path.join(folder, "Foo.toc"))["addons"][0]["status"], "ok")

    def test_oversize_unselected_candidates_do_not_refuse(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n", "Foo_Vanilla.toc": self.BIG, "Other.toc": self.BIG})
        for doc in (self.assertOk("addon", folder), self.assertOk("scan", self.tmp)):
            rec = doc["addons"][0]
            self.assertEqual((rec["status"], rec["toc"]["file"]), ("ok", "Foo.toc"))
            self.assertEqual(rec["toc"]["candidates"], ["Foo.toc", "Foo_Vanilla.toc", "Other.toc"])
        none = self.addon("Bar", {"Other.toc": self.BIG})
        self.assertEqual(self.assertOk("addon", none)["addons"][0]["status"], "no_selected_toc")

    def test_file_mode_refuses_oversize_and_never_opens(self):
        p = write(os.path.join(self.tmp, "Foo", "Foo.toc"), self.BIG)
        opened, patch = open_spy()
        with patch:
            self.assertRefused("file", p, says="over 1 MiB")
        self.assertEqual(opened, [])
        code, out, err = run_cli("file", p)
        self.assertEqual((code, out), (2, b""), err)

    def test_growth_beyond_cap_detected_by_the_read(self):
        p = write(os.path.join(self.tmp, "A", "A.toc"), self.BIG)
        real_lstat, real_fstat = os.lstat, os.fstat
        with mock.patch("os.lstat", side_effect=lambda q, *a, **k: StatProxy(real_lstat(q, *a, **k), st_size=5)), \
                mock.patch("os.fstat", side_effect=lambda fd: StatProxy(real_fstat(fd), st_size=5)):
            with self.assertRaisesRegex(tr.TocError, "over 1 MiB"):
                tr.read_file_record(p)
            with scandir_patch(lambda q, es: FakeScandir([EntryProxy(e, st_size=5) for e in es])):
                self.assertRefused("addon", os.path.dirname(p), says="over 1 MiB")


# ---------------------------------------------------------------------- reading one file

class ReadTocFile(Base):
    def test_ok_and_facts(self):
        p = write(os.path.join(self.tmp, "ExampleBars", "A.toc"), b"## Title: a\n")
        os.utime(p, (0, 0))
        folder, data, facts = tr._read_toc_file(p)
        self.assertEqual((folder, data), ("ExampleBars", b"## Title: a\n"))
        self.assertEqual(facts, {"size_bytes": 12, "sha256": hashlib.sha256(data).hexdigest(),
                                 "mtime_utc": "1970-01-01T00:00:00Z"})

    def test_mtime_out_of_range_refused(self):
        with self.assertRaises(tr.TocError):
            tr._mtime_utc(StatProxy(os.stat(self.tmp), st_mtime_ns=10 ** 30))

    def test_reparse_point_refused(self):
        p = write(os.path.join(self.tmp, "A", "A.toc"), b"## Title: a\n")
        self.assertTrue(tr.is_link(StatProxy(os.lstat(p), st_file_attributes=0x400)))
        self.assertFalse(tr.is_link(StatProxy(os.lstat(p), st_file_attributes=0x20)))
        with lstat_nth(p, 1, st_file_attributes=0x400):
            self.assertRefused("file", p, says="reparse")

    def test_symlink_refused(self):
        target = write(os.path.join(self.tmp, "real.toc"), b"## Title: a\n")
        link = os.path.join(self.tmp, "A", "A.toc")
        os.makedirs(os.path.dirname(link))
        symlink_or_skip(self, target, link)
        self.assertRefused("file", link, says="symlink")
        self.assertRefused("addon", os.path.dirname(link), says="symlink")

    def test_not_regular_refused(self):
        d = os.path.join(self.tmp, "A", "A.toc")
        os.makedirs(d)
        self.assertRefused("file", d, says="not a regular file")
        self.assertRefused("addon", os.path.dirname(d), says="not a regular file")
        if hasattr(os, "mkfifo"):
            fifo = os.path.join(self.tmp, "B", "B.toc")
            os.makedirs(os.path.dirname(fifo))
            os.mkfifo(fifo)
            self.assertRefused("file", fifo, says="not a regular file")
            self.assertRefused("addon", os.path.dirname(fifo), says="not a regular file")

    def test_name_outside_toc_refused_never_opened(self):
        names = ["A.lua", "A.txt", "A.toc.bak", "A.tocx", ".toc", ".TOC", "toc", "A.json", "a..b.toc"]
        names += sorted(FORBIDDEN_NAMES) + [n.upper() for n in FORBIDDEN_NAMES]
        for name in names:
            p = write(os.path.join(self.tmp, "A", name), b"## Title: a\n")
            opened, patch = open_spy()
            with patch:
                with self.assertRaises(tr.TocError, msg=name):
                    tr.read_file_record(p)
                self.assertRefused("file", p)
            self.assertEqual(opened, [], name)
            os.remove(p)

    def test_toc_suffix_case_insensitive(self):
        for name in ("A.TOC", "A.Toc", "A.toc"):
            p = write(os.path.join(self.tmp, "A", name), b"## Title: a\n")
            self.assertEqual(self.assertOk("file", p)["addons"][0]["toc"]["file"], name)
            os.remove(p)

    def test_unreadable_refused(self):
        if IS_ROOT:
            self.skipTest("root reads everything")
        p = write(os.path.join(self.tmp, "A", "A.toc"), b"## Title: a\n")
        # POSIX chmod 0; Windows a deny ACE (RD), where chmod cannot; asserts open() is refused
        deny_read(self, p, posix_mode=0, posix_restore=0o644)
        self.assertRefused("file", p, says="cannot read")
        self.assertRefused("addon", os.path.dirname(p))
        self.assertRefused("scan", self.tmp)

    def test_unreadable_refused_simulated(self):  # every OS, root included: the open is denied
        p = write(os.path.join(self.tmp, "A", "A.toc"), b"## Title: a\n")
        with denied("open", p):
            self.assertRefused("file", p, says="A.toc: cannot read: Permission denied")
            self.assertRefused("addon", os.path.dirname(p), says="A.toc: cannot read: Permission denied")
            self.assertRefused("scan", self.tmp, says="A.toc: cannot read: Permission denied")

    def test_bad_bytes_refused_in_every_mode(self):
        for i, data in enumerate((b"## Title: \xff\n", b"## Title: a\x00\n")):
            p = write(os.path.join(self.tmp, f"A{i}", f"A{i}.toc"), data)
            self.assertRefused("file", p)
            self.assertRefused("addon", os.path.dirname(p))
            self.assertRefused("scan", self.tmp)
            os.remove(p)


class HolderFolder(Base):
    """The folder holding a TOC is checked on every path (file mode included): a directory, not a link,
    with a name the name rule accepts."""

    def test_symlinked_folder_refused_in_file_mode(self):
        real = self.addon("Real", {"A.toc": "## Title: t\n"}, parent=os.path.join(self.tmp, "elsewhere"))
        link = os.path.join(self.tmp, "LinkFolder")
        symlink_or_skip(self, real, link, target_is_directory=True)
        for p in (os.path.join(link, "A.toc"), link + os.sep + "." + os.sep + "A.toc", link + os.sep + os.sep + "A.toc"):
            with self.subTest(path=p):
                with self.assertRaisesRegex(tr.TocError, "symlink"):
                    tr.read_file_record(p)
                self.assertRefused("file", p, says="symlink")
        self.assertRefused("addon", link, says="symlink")

    def test_reparse_point_folder_refused_in_file_mode(self):
        p = write(os.path.join(self.tmp, "A", "A.toc"), b"## Title: t\n")
        with lstat_nth(os.path.dirname(p), 1, st_file_attributes=0x400):
            self.assertRefused("file", p, says="reparse")

    def test_folder_not_a_directory(self):
        f = write(os.path.join(self.tmp, "plain.txt"), b"x")
        self.assertRefused("file", os.path.join(f, "A.toc"), says="not a directory")

    def test_bare_name_checks_the_current_directory(self):
        folder = self.addon("ExampleBars", {"ExampleBars.toc": "## Title: t\n"})
        cwd = os.getcwd()
        os.chdir(folder)
        self.addCleanup(os.chdir, cwd)
        for arg in ("ExampleBars.toc", os.curdir + os.sep + "ExampleBars.toc"):
            with self.subTest(arg=arg):
                self.assertEqual(self.assertOk("file", arg)["addons"][0]["folder"], "ExampleBars")
                with lstat_nth(os.curdir, 1, st_file_attributes=0x400):
                    self.assertRefused("file", arg, says="reparse")

    def test_folder_name_rule_applies_in_file_mode(self):
        for i, name in enumerate(("Bad\nName", "Del\x7fName", "Sep\u2028Name", "C1\x85Name", "Foo..Bar")):
            with self.subTest(name=name), odd_dir(os.path.join(self.tmp, str(i), name)) as real:
                write(os.path.join(real, "A.toc"), b"## Title: t\n")
                p = os.path.join(self.tmp, str(i), name, "A.toc")
                opened, patch = open_spy()
                with patch:
                    with self.assertRaisesRegex(tr.TocError, "the folder holding A.toc: its name"):
                        tr.read_file_record(p)
                    self.assertRefused("file", p, says="its name")
                self.assertEqual(opened, [])

    def test_folder_naming_failure_is_a_refusal(self):
        p = write(os.path.join(self.tmp, "A", "A.toc"), b"## Title: t\n")
        with mock.patch("os.path.abspath", side_effect=FileNotFoundError(errno.ENOENT, "No such file")):
            with self.assertRaises(tr.TocError):
                tr.read_file_record(p)


class ChangeDuringRead(Base):
    def setUp(self):
        super().setUp()
        self.path = write(os.path.join(self.tmp, "A", "A.toc"), b"## Title: old\n")
        os.utime(self.path, (FIXED_MTIME, FIXED_MTIME))

    def test_same_size_rewrite_during_read_refused(self):
        path, real_open = self.path, open

        class Rewriting:
            """The real file object; right after read(), the file is rewritten in place (same size,
            new mtime), as an addon updater would between the read and the post-read check."""

            def __init__(self, fh):
                self.fh = fh

            def fileno(self):
                return self.fh.fileno()

            def read(self, n=-1):
                data = self.fh.read(n)
                with real_open(path, "r+b") as w:
                    w.write(b"## Title: new\n")
                os.utime(path, (FIXED_MTIME + 60, FIXED_MTIME + 60))
                return data

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.fh.close()
                return False

        with mock.patch.object(tr, "open", side_effect=lambda f, *a, **k: Rewriting(real_open(f, *a, **k)), create=True):
            self.assertRefused("file", self.path, says="changed while it was being read")
            write(self.path, b"## Title: old\n")
            self.assertRefused("addon", os.path.dirname(self.path), says="changed while it was being read")

    def test_any_post_read_fstat_difference_refused(self):
        real_fstat = os.fstat
        for attr in ("st_size", "st_mtime_ns", "st_ctime_ns", "st_dev", "st_ino"):
            calls = []

            def fake(fd, attr=attr, calls=calls):
                st = real_fstat(fd)
                calls.append(fd)
                return StatProxy(st, **{attr: getattr(st, attr) + 1}) if len(calls) >= 2 else st
            with self.subTest(attr=attr), mock.patch("os.fstat", side_effect=fake):
                with self.assertRaisesRegex(tr.TocError, "changed while it was being read"):
                    tr.read_file_record(self.path)

    def test_pre_open_lstat_differs_from_fstat(self):
        for over in ({"st_size": lambda v: v + 3}, {"st_mtime_ns": lambda v: v + 1}, {"st_ino": lambda v: v + 1}):
            with self.subTest(over=sorted(over)), lstat_nth(self.path, 1, **over):
                self.assertRefused("file", self.path, says="changed while it was being opened")

    def test_post_read_lstat_differs(self):
        for over in ({"st_size": lambda v: v + 3}, {"st_mtime_ns": lambda v: v + 1}, {"st_ino": lambda v: v + 1},
                     {"st_file_attributes": 0x400}):
            with self.subTest(over=sorted(over)), lstat_nth(self.path, 2, **over):
                with self.assertRaisesRegex(tr.TocError, "changed while it was being read"):
                    tr.read_file_record(self.path)

    def test_replaced_after_read_refused(self):
        other = write(os.path.join(self.tmp, "other.toc"), b"## Title: new\n")
        real, calls = os.lstat, []

        def fake(q, *a, **k):
            if os.fspath(q) == self.path:
                calls.append(q)
                if len(calls) == 2:
                    os.replace(other, self.path)  # a new file (new inode) under the same name
            return real(q, *a, **k)
        with mock.patch("os.lstat", side_effect=fake):
            with self.assertRaisesRegex(tr.TocError, "changed while it was being read"):
                tr.read_file_record(self.path)

    def test_unchanged_read_keeps_pre_read_mtime(self):
        self.assertEqual(tr.read_file_record(self.path)["toc"]["mtime_utc"], FIXED_MTIME_UTC)


class DirectoryChange(Base):
    """(C7a2) An addon folder, the scan directory or (file mode) the folder holding the TOC whose
    identity or mtime changed between the first check and the end of its listing and reads, or that
    became a link, refuses. Each case changes a real directory at that point."""

    def make(self, folder, files):
        """parent/folder (a fresh parent) holding files and a.txt, its mtime set back to OLD_NS."""
        d = self.addon(folder, {**files, "a.txt": "x"}, parent=tempfile.mkdtemp(dir=self.tmp))
        os.utime(d, ns=(OLD_NS, OLD_NS))
        return d

    def cases(self):
        return list(CHANGES)

    def subtest_needs(self, kind):
        """Inside the subtest of `kind`: the symlink change is skipped with the D-010 reason where
        symlinks cannot be created (shared probe); every other change still runs."""
        if kind == "symlink":
            require_symlinks(self)

    def test_addon_folder(self):
        for files in ({}, {"Foo.toc": "## Title: t\n"}):
            folder = self.make("Foo", files)
            with after_listing(folder, lambda: None):
                self.assertOk("addon", folder)
            for kind in self.cases():
                with self.subTest(kind=kind, toc=bool(files)):
                    self.subtest_needs(kind)
                    folder = self.make("Foo", files)
                    with after_listing(folder, lambda: change_dir(kind, folder)):
                        err = self.assertRefused("addon", folder)
                    self.assertRegex(err, "changed while it was being read" if kind != "symlink" or not files
                                     else "changed while it was being read|symlink")
        folder = self.make("Foo", {})
        with after_listing(folder, lambda: change_dir("add", folder)):
            with self.assertRaisesRegex(tr.TocError, "addon folder Foo: changed while it was being read"):
                tr.read_addon_folder(folder)

    def test_scan_dir(self):
        scan = self.make("AddOns", {})
        self.addon("Foo", {"Foo.toc": "## Title: t\n"}, parent=scan)
        os.utime(scan, ns=(OLD_NS, OLD_NS))
        with after_listing(scan, lambda: None):
            self.assertEqual(self.assertOk("scan", scan)["skipped_entries"], 1)
        for kind in self.cases():
            with self.subTest(kind=kind):
                self.subtest_needs(kind)
                scan = self.make("AddOns", {})
                self.addon("Foo", {"Foo.toc": "## Title: t\n"}, parent=scan)
                os.utime(scan, ns=(OLD_NS, OLD_NS))
                # after every scan entry was stat'ed: while the addon folder is being read
                with after_listing(os.path.join(scan, "Foo"), lambda: change_dir(kind, scan)):
                    err = self.assertRefused("scan", scan, says="changed while it was being read")
                if kind not in ("replaced",):  # a replaced scan dir is caught at its first copied folder
                    self.assertIn("scan directory: changed while it was being read", err)

    def test_folder_holding_the_toc_in_file_mode(self):
        for kind in self.cases():
            with self.subTest(kind=kind):
                self.subtest_needs(kind)
                holder = self.make("Foo", {"Foo.toc": "## Title: t\n"})
                toc = os.path.join(holder, "Foo.toc")
                with before_nth_lstat(toc, 2, lambda: change_dir(kind, holder)):  # after the read
                    self.assertRefused("file", toc, says="changed while it was being read")
        holder = self.make("Foo", {"Foo.toc": "## Title: t\n"})
        with before_nth_lstat(holder, 2, lambda: change_dir("add", holder)):  # the holder's recheck
            with self.assertRaisesRegex(tr.TocError, "the folder holding Foo.toc: changed while it was being read"):
                tr.read_file_record(os.path.join(holder, "Foo.toc"))

    def test_recheck_runs_when_the_read_already_refused(self):
        """A directory that changed while it was read is named even when the read already found a
        problem: the problems are collected, then the recheck adds its reason. An unchanged tree's
        refusal is exactly the problems found, as before."""
        bad = {"Foo.toc": "## Title: \udcff\n".encode("utf-8", "surrogateescape")}  # not UTF-8
        stat_problem = {"a.txt": "x"}  # plus a directory named like a candidate: not a regular file
        for files, problem in ((bad, "Foo/Foo.toc: not valid UTF-8"), (stat_problem, "Foo/Foo.toc: ")):
            with self.subTest(problem=problem):
                folder = self.make("Foo", files)
                if files is stat_problem:
                    os.mkdir(os.path.join(folder, "Foo.toc"))
                    os.utime(folder, ns=(OLD_NS, OLD_NS))
                unchanged = self.assertRefused("addon", folder, says=problem)
                self.assertNotIn("changed while it was being read", unchanged)
                with after_listing(folder, lambda: change_dir("add", folder)):
                    err = self.assertRefused("addon", folder, says=problem)
                self.assertIn("addon folder Foo: changed while it was being read", err)
                self.assertEqual(err, unchanged.replace("1 problem(s)", "2 problem(s)").rstrip("\n")
                                 + "\n  addon folder Foo: changed while it was being read\n")

    def test_scan_recheck_runs_when_the_read_already_refused(self):
        scan = self.make("AddOns", {})
        self.addon("Foo", {"Foo.toc": "## Title: t\n"}, parent=scan)
        os.mkdir(os.path.join(scan, "Foo", "Foo_Mainline.toc"))  # a candidate that is not a regular file
        os.utime(scan, ns=(OLD_NS, OLD_NS))
        unchanged = self.assertRefused("scan", scan, says="Foo/Foo_Mainline.toc: ")
        self.assertNotIn("changed while it was being read", unchanged)
        with after_listing(os.path.join(scan, "Foo"), lambda: change_dir("add", scan)):
            err = self.assertRefused("scan", scan, says="Foo/Foo_Mainline.toc: ")
        self.assertTrue(err.endswith("\n  scan directory: changed while it was being read\n"), err)
        # an entry of the scan listing refused (it cannot be stat'ed) and the directory changed
        scan = self.make("AddOns", {})
        self.addon("Foo", {"Foo.toc": "## Title: t\n"}, parent=scan)
        os.utime(scan, ns=(OLD_NS, OLD_NS))
        with after_listing(scan, lambda: change_dir("add", scan)), \
                mock.patch.object(tr, "_entry_lstat", side_effect=tr.TocError("entry 'Foo': cannot stat: gone")):
            err = self.assertRefused("scan", scan, says="entry 'Foo': cannot stat: gone")
        self.assertIn("scan directory: changed while it was being read", err)

    def test_listing_refused_and_directory_changed(self):
        """A listing that fails (the directory was replaced mid-listing) still gets the recheck."""
        for mode in ("addon", "scan"):
            with self.subTest(mode=mode):
                d = self.make("Foo", {})
                real = tr._list_dir

                def failing(path, what, d=d):
                    if os.fspath(path) == d:
                        change_dir("add", d)
                        raise tr.TocError(f"{what}: cannot be listed: Input/output error")
                    return real(path, what)
                with mock.patch.object(tr, "_list_dir", side_effect=failing):
                    err = self.assertRefused(mode, d, says="cannot be listed: Input/output error")
                what = "addon folder Foo" if mode == "addon" else "scan directory"
                self.assertIn(f"{what}: changed while it was being read", err)

    def test_file_mode_holder_recheck_runs_when_the_read_already_refused(self):
        holder = self.make("Foo", {"Foo.toc": "## Title: t\n"})
        toc = os.path.join(holder, "Foo.toc")

        def both():
            write(toc, b"## Title: longer now\n")
            change_dir("add", holder)
        with before_nth_lstat(toc, 2, both):  # after the read: the file and its folder changed
            err = self.assertRefused("file", toc, says="Foo.toc: changed while it was being read")
        self.assertIn("the folder holding Foo.toc: changed while it was being read", err)

    def test_identity_compared_where_the_platform_has_it(self):
        """Every lstat of the directory after its first reports another inode, device or mtime, or a
        reparse point: refused. An inode of 0 (a platform without one) is not compared."""
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        modes = {"addon": (folder, folder), "file": (os.path.join(folder, "Foo.toc"), folder), "scan": (self.tmp, self.tmp)}
        for over, says in (({"st_ino": lambda v: v + 1}, "changed while it was being read"),
                           ({"st_dev": lambda v: v + 1}, "changed while it was being read"),
                           ({"st_mtime_ns": lambda v: v + 1}, "changed while it was being read"),
                           ({"st_file_attributes": 0x400}, ""), ({"st_ino": 0}, None)):
            for mode, (arg, directory) in modes.items():
                with self.subTest(over=sorted(over), mode=mode), lstat_nth(directory, 2, onward=True, **over):
                    if says is None:
                        self.assertOk(mode, arg)
                    else:
                        self.assertRefused(mode, arg, says=says)


class ListingIdentity(Base):
    """(C7a2) The identity a listing reported for an entry (an addon folder in a scan, a candidate TOC
    in a folder) must equal the later lstat's; a device or inode of 0 on either side is not compared."""

    def setUp(self):
        super().setUp()
        self.folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        self.toc = os.path.join(self.folder, "Foo.toc")

    def test_listed_identity_differs(self):
        for over in ({"st_ino": lambda v: v + 1}, {"st_dev": lambda v: v + 1}):
            with self.subTest(over=sorted(over)):
                with listed_as("Foo", **over):
                    self.assertRefused("scan", self.tmp, says="addon folder Foo: changed while it was being read")
                with listed_as("Foo.toc", **over):
                    self.assertRefused("addon", self.folder, says="Foo.toc: changed while it was being read")
                    self.assertRefused("scan", self.tmp, says="Foo.toc: changed while it was being read")

    def test_later_lstat_differs(self):
        with lstat_nth(self.folder, 1, st_ino=lambda v: v + 1):
            self.assertRefused("scan", self.tmp, says="addon folder Foo: changed while it was being read")

    def test_zero_is_not_compared(self):
        """Windows DirEntry.stat() reports st_ino and st_dev 0; a platform may report 0 everywhere."""
        want = self.assertOk("scan", self.tmp)
        for over in ({"st_ino": 0}, {"st_ino": 0, "st_dev": 0}):
            for name in ("Foo", "Foo.toc"):
                with self.subTest(over=sorted(over), name=name), listed_as(name, **over):
                    self.assertEqual(self.assertOk("scan", self.tmp), want)
        with listed_as("Foo", st_ino=0), lstat_nth(self.folder, 1, onward=True, st_ino=0):  # 0 on both sides
            self.assertEqual(self.assertOk("scan", self.tmp), want)
        with listed_as("Foo.toc", st_ino=0), lstat_nth(self.toc, 1, onward=True, st_ino=0):
            self.assertEqual(self.assertOk("scan", self.tmp), want)
            self.assertEqual(self.assertOk("file", self.toc)["addons"][0]["toc"]["file"], "Foo.toc")


# ---------------------------------------------------------------------- modes and output

class Modes(Base):
    def test_file_mode(self):
        p = write(os.path.join(self.tmp, "ExampleBars", "ExampleBars_Vanilla.toc"), b"## Interface: 11508\n")
        os.utime(p, (FIXED_MTIME, FIXED_MTIME))
        doc = self.assertOk("file", p)
        self.assertEqual((doc["mode"], doc["skipped_entries"], len(doc["addons"])), ("file", None, 1))
        rec = doc["addons"][0]
        self.assertEqual((rec["folder"], rec["toc"]["selected_by"]), ("ExampleBars", "file"))
        self.assertEqual(rec["toc"]["candidates"], ["ExampleBars_Vanilla.toc"])
        self.assertEqual(rec["toc"]["mtime_utc"], FIXED_MTIME_UTC)
        self.assertEqual(rec["fields"]["interface"], [11508])

    def test_addon_mode(self):
        folder = self.addon("ExampleBars", {"ExampleBars.toc": "## Title: t\n"})
        for arg in (folder, folder + os.sep, folder + os.sep + "."):
            doc = self.assertOk("addon", arg)
            self.assertEqual((doc["mode"], doc["skipped_entries"]), ("addon", None))
            self.assertEqual([r["folder"] for r in doc["addons"]], ["ExampleBars"])

    def test_json_flag_accepted(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        plain = run("addon", folder)
        self.assertEqual(run("--json", "addon", folder), plain)
        self.assertEqual(run("addon", folder, "--json"), plain)
        self.assertEqual(plain[0], 0)

    def test_scan_counts_plain_files_never_reads_them(self):
        self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        write(os.path.join(self.tmp, "Config.wtf"), b"secret")
        write(os.path.join(self.tmp, "stray.toc"), b"x")
        opened, patch = open_spy()
        with patch:
            doc = self.assertOk("scan", self.tmp)
        self.assertEqual(doc["skipped_entries"], 2)
        self.assertEqual(opened, [os.path.join(self.tmp, "Foo", "Foo.toc")])

    def test_empty_scan(self):
        doc = self.assertOk("scan", self.tmp)
        self.assertEqual((doc["addons"], doc["skipped_entries"]), ([], 0))

    def test_sorted_by_casefold_then_name(self):
        for name in ("beta", "Alpha", "gamma", "Delta"):
            self.addon(name, {})
        self.assertEqual([r["folder"] for r in self.assertOk("scan", self.tmp)["addons"]],
                         ["Alpha", "beta", "Delta", "gamma"])

    def test_output_bytes_format(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: f\u00fcr\n"})
        code, out, err = run_cli("addon", folder)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, (json.dumps(json.loads(out), indent=2, sort_keys=True) + "\n").encode())
        self.assertNotIn(b"\r", out)
        self.assertIn(b"f\\u00fcr", out)

    def test_script_sets_dont_write_bytecode_before_importing_waypoint(self):
        with open(SCRIPT, encoding="utf-8") as fh:
            source = fh.read()
        self.assertLess(source.index("sys.dont_write_bytecode = True"), source.index("from waypoint"))

    def test_fresh_checkout_gets_no_pycache(self):
        """(C7a2) Run without -B from a fresh copy of the checkout: no __pycache__ anywhere."""
        root = os.path.join(self.tmp, "repo")
        shutil.copytree(os.path.join(ROOT, "waypoint"), os.path.join(root, "waypoint"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(os.path.join(ROOT, "contract"), os.path.join(root, "contract"))
        os.makedirs(os.path.join(root, "scripts"))
        script = shutil.copy2(SCRIPT, os.path.join(root, "scripts"))
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX")}
        for argv, want in ((["bogus"], 2), (["addon", folder], 0)):
            proc = subprocess.run([sys.executable, script, *argv], capture_output=True, env=env)
            self.assertEqual(proc.returncode, want, proc.stderr)
        caches = [os.path.relpath(d, root) for d, dirs, _ in os.walk(root) if "__pycache__" in dirs]
        self.assertEqual(caches, [])


class Golden(Base):
    def setUp(self):
        super().setUp()
        self.addons = copy_fixture(os.path.join(self.tmp, "AddOns"))

    def golden(self):
        with open(GOLDEN, "rb") as fh:
            return fh.read()

    def test_scan_matches_golden_byte_for_byte(self):
        code, out, err = run_cli("scan", self.addons)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, self.golden())

    def test_golden_validates_both_validators(self):
        doc = json.loads(self.golden())
        self.assertEqual(stdlib_errors(doc), [])
        js = jsonschema_errors(doc)
        if js is None:
            self.skipTest("jsonschema is not installed (CI installs it)")
        self.assertEqual(js, [])

    def test_golden_covers_every_status_label_and_code(self):
        doc = json.loads(self.golden())
        self.assertEqual({r["status"] for r in doc["addons"]}, {"ok", "no_toc", "no_selected_toc"})
        self.assertEqual({r["toc"]["selected_by"] for r in doc["addons"] if r["status"] == "ok"},
                         {"camelot", "forever", "mainline", "plain", "vanilla"})
        self.assertEqual(doc["skipped_entries"], 1)
        self.assertEqual({i["code"] for r in doc["addons"] for i in r["issues"]}, set(tr.ISSUE_CODES))
        bars = next(r for r in doc["addons"] if r["folder"] == "ExampleBars")["fields"]
        self.assertEqual((bars["x_curse_project_id"], bars["x_wago_id"], bars["x_website"], bars["url"]),
                         ("example-curse-id", "example-wago-id", "https://example.invalid/bars", None))

    def test_deterministic_two_runs_and_listing_order(self):
        self.assertEqual(run("scan", self.addons), run("scan", self.addons))
        for seed in range(3):
            rng = random.Random(seed)
            with scandir_patch(lambda p, es: FakeScandir(rng.sample(es, len(es)))):
                code, out, _ = run("scan", self.addons)
            self.assertEqual((code, out.encode()), (0, self.golden()), seed)

    def test_no_scanned_location_in_output(self):
        outs = [run("scan", self.addons)[1], run("addon", os.path.join(self.addons, "ExampleBars"))[1],
                run("file", os.path.join(self.addons, "ExampleBars", "ExampleBars_Mainline.toc"))[1]]
        for out in outs:
            self.assertTrue(out)
            for needle in (self.tmp, os.path.realpath(self.tmp), tempfile.gettempdir(), ROOT, os.path.expanduser("~")):
                self.assertNotIn(needle, out)
                self.assertNotIn(json.dumps(needle)[1:-1], out)

    def test_read_only(self):
        before = tree_state(self.tmp)
        for argv in (("scan", self.addons), ("addon", os.path.join(self.addons, "ExampleIssues")),
                     ("file", os.path.join(self.addons, "ExampleBars", "ExampleBars.toc"))):
            self.assertEqual(run(*argv)[0], 0)
        self.assertEqual(tree_state(self.tmp), before)

    def test_only_selected_toc_files_opened(self):
        opened = []
        real_os_open, real_open = os.open, open

        def spy_os_open(p, *a, **k):
            opened.append(os.fspath(p))
            return real_os_open(p, *a, **k)

        def spy_open(p, *a, **k):
            if isinstance(p, (str, bytes, os.PathLike)):
                opened.append(os.fsdecode(p))
            return real_open(p, *a, **k)

        with mock.patch("os.open", side_effect=spy_os_open), mock.patch("builtins.open", side_effect=spy_open), \
                mock.patch("io.open", side_effect=spy_open):
            self.assertEqual(run("scan", self.addons)[0], 0)
        inside = sorted(os.path.relpath(p, self.addons) for p in opened
                        if os.path.abspath(p).startswith(self.addons + os.sep))
        doc = json.loads(self.golden())
        want = sorted(os.path.join(r["folder"], r["toc"]["file"]) for r in doc["addons"] if r["status"] == "ok")
        self.assertEqual(inside, want)

    def test_interface_numbers_only_echoed(self):
        doc = json.loads(self.golden())
        for rec in doc["addons"]:
            self.assertEqual(set(rec), {"folder", "status", "toc", "fields", "issues"})
            if rec["fields"] is not None:
                self.assertEqual(set(rec["fields"]), FIELD_NAMES)
        text = self.golden().decode().lower()
        for word in ("expansion", "retail", "classic_era", "current", "compatible", "outdated", "tbc"):
            self.assertNotIn(f'"{word}', text)


# ---------------------------------------------------------------------- refusals (exit 2, nothing on stdout)

class Refusals(Base):
    def test_cli_usage(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        for argv in ([], ["scan"], ["bogus", folder], ["--mode", "scan", folder], ["--mode=scan", folder],
                     ["scan", folder, "extra"], ["scan", folder, "--json", "--json"], ["-h"], ["--help"],
                     ["scan", "--verbose"], ["SCAN", folder], ["--json"], ["file", folder, "addon", folder]):
            with self.subTest(argv=argv):
                self.assertRefused(*argv)

    def test_empty_path_argument(self):
        for mode in ("file", "addon", "scan"):
            for path in ("", "  "):
                self.assertRefused(mode, path, says="empty")

    def test_dotdot_in_cli_and_every_library_entry(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        self.assertRefused("addon", os.path.join(folder, "..", "Foo"), says="..")
        self.assertRefused("scan", os.path.join(folder, ".."), says="..")
        self.assertRefused("file", os.path.join(folder, "..", "Foo", "Foo.toc"), says="..")
        opened, patch = open_spy()
        with patch:
            for call, arg in ((tr.read_addon_folder, os.path.join(folder, "..", "Foo")),
                              (tr.scan_addons_dir, os.path.join(folder, "..")),
                              (tr.read_file_record, os.path.join(folder, "..", "Foo", "Foo.toc")),
                              (tr.read_file_record, folder + "/../Foo/Foo.toc"),
                              (tr._read_toc_file, os.path.join(folder, "..", "Foo", "Foo.toc"))):
                with self.subTest(call=call.__name__, arg=arg):
                    with self.assertRaisesRegex(tr.TocError, "'..' segment"):
                        call(arg)
        self.assertEqual(opened, [])

    def test_dotdot_refused_before_abspath(self):
        with mock.patch("os.path.abspath", side_effect=AssertionError("abspath called")), \
                mock.patch("os.getcwd", side_effect=AssertionError("getcwd called")):
            with self.assertRaisesRegex(tr.TocError, "'..' segment"):
                tr.read_file_record(os.path.join("A", "..", "Folder", "File.toc"))

    def test_scan_dir_problems(self):
        f = write(os.path.join(self.tmp, "file.toc"), b"x")
        self.assertRefused("scan", f, says="not a directory")
        self.assertRefused("scan", os.path.join(self.tmp, "absent"))
        self.assertRefused("addon", f, says="not a directory")
        self.assertRefused("file", os.path.join(self.tmp, "absent.toc"))

    def test_scan_dir_symlink(self):
        real = os.path.join(self.tmp, "real")
        self.addon("Foo", {"Foo.toc": "## Title: t\n"}, parent=real)
        link = os.path.join(self.tmp, "AddOns")
        symlink_or_skip(self, real, link, target_is_directory=True)
        for arg in (link, link + os.sep, link + os.sep + "."):
            self.assertRefused("scan", arg, says="symlink")

    def test_addon_folder_symlink(self):
        scan = os.path.join(self.tmp, "AddOns")
        real = self.addon("Real", {"Real.toc": "## Title: t\n"}, parent=os.path.join(self.tmp, "elsewhere"))
        os.makedirs(scan)
        symlink_or_skip(self, real, os.path.join(scan, "Real"), target_is_directory=True)
        self.assertRefused("scan", scan, says="symlink")
        self.assertRefused("addon", os.path.join(scan, "Real"), says="symlink")

    def test_reparse_point_folder_and_scan_dir(self):
        scan = os.path.join(self.tmp, "AddOns")
        self.addon("Foo", {"Foo.toc": "## Title: t\n"}, parent=scan)
        with scandir_patch(lambda p, es: FakeScandir([EntryProxy(e, st_file_attributes=0x400) for e in es])):
            self.assertRefused("scan", scan, says="reparse")
        with lstat_nth(scan, 1, st_file_attributes=0x400):
            self.assertRefused("scan", scan, says="reparse")
        with lstat_nth(os.path.join(scan, "Foo"), 1, st_file_attributes=0x400):
            self.assertRefused("addon", os.path.join(scan, "Foo"), says="reparse")

    def test_special_file_at_top_level(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("no FIFOs here")
        os.mkfifo(os.path.join(self.tmp, "pipe"))
        self.assertRefused("scan", self.tmp, says="neither a directory nor a regular file")

    def test_bad_folder_names(self):
        bad = ["Foo..Bar", "Tab\tName", "New\nLine", "Sep\u2028Name", "Del\x7fName", "C1\x85Name"]
        if os.sep == "/":
            bad.append("Back\\Slash")
        for i, name in enumerate(bad):
            scan = os.path.join(self.tmp, f"scan-{i}")
            with self.subTest(name=name), odd_dir(os.path.join(scan, name)):
                self.assertRefused("scan", scan, says="the name")
                self.assertRefused("addon", os.path.join(scan, name), says="the name")

    def test_name_problem(self):
        for name in ("", ".", "..", "a/b", "a\\b", "x..y", "a\x00b", "a\nb", "\udcff", "a\x9fb", "a\u2029"):
            self.assertIsNotNone(tr.name_problem(name), repr(name))
        for name in ("ExampleBars", "Example Bars", "Example-Bars_2", "Ex.ample", "\u00c9xample", ".hidden"):
            self.assertIsNone(tr.name_problem(name), name)

    def test_folders_differing_by_case(self):
        self.addon("ExampleBars", {})
        self.addon("examplebars", {})
        if len(os.listdir(self.tmp)) != 2:
            self.skipTest("case-insensitive file system")
        self.assertRefused("scan", self.tmp, says="differ only by case")

    def test_too_many_folders(self):
        for i in range(tr.MAX_ADDONS):
            os.mkdir(os.path.join(self.tmp, f"A{i:04d}"))
        self.assertEqual(len(self.assertOk("scan", self.tmp)["addons"]), 2000)
        os.mkdir(os.path.join(self.tmp, "Z9999"))
        self.assertRefused("scan", self.tmp, says="limit 2000")

    def test_unreadable_dirs(self):
        if IS_ROOT:
            self.skipTest("root lists everything")
        scan = os.path.join(self.tmp, "AddOns")
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"}, parent=scan)
        # POSIX chmod 0; Windows a deny ACE (RD: list), where chmod cannot; asserts the listing is refused
        restore = deny_read(self, folder, posix_mode=0, posix_restore=0o755)
        self.assertRefused("scan", scan, says="cannot be listed")
        self.assertRefused("addon", folder, says="cannot be listed")
        restore()
        deny_read(self, scan, posix_mode=0, posix_restore=0o755)
        self.assertRefused("scan", scan, says="cannot be listed")

    def test_unreadable_dirs_simulated(self):  # every OS, root included: the listing is denied
        scan = os.path.join(self.tmp, "AddOns")
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"}, parent=scan)
        with denied("scandir", folder):
            self.assertRefused("scan", scan, says="Foo: cannot be listed: Permission denied")
            self.assertRefused("addon", folder, says="Foo: cannot be listed: Permission denied")
        with denied("scandir", scan):
            self.assertRefused("scan", scan, says="scan directory: cannot be listed: Permission denied")

    def test_mid_listing_error(self):
        for i in range(3):
            self.addon(f"Foo{i}", {f"Foo{i}.toc": "## Title: t\n", "a.lua": "x", "b.lua": "x"})
        with scandir_patch(lambda p, es: FakeScandir(es, fail_after=1) if p == self.tmp else FakeScandir(es)):
            self.assertRefused("scan", self.tmp, says="cannot be listed")
        folder = os.path.join(self.tmp, "Foo1")
        with scandir_patch(lambda p, es: FakeScandir(es, fail_after=2) if p == folder else FakeScandir(es)):
            self.assertRefused("scan", self.tmp, says="cannot be listed")
            self.assertRefused("addon", folder, says="cannot be listed")

    def test_entry_stat_error(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        boom = OSError(errno.EACCES, "Permission denied")
        with scandir_patch(lambda p, es: FakeScandir([EntryProxy(e, exc=boom) for e in es])):
            self.assertRefused("scan", self.tmp, says="cannot stat")
            self.assertRefused("addon", folder, says="cannot stat")

    def test_all_problems_collected(self):
        good = self.addon("Good", {"Good.toc": "## Title: t\n"})
        self.addon("BadBytes", {"BadBytes.toc": b"\xff"})
        self.addon("NulByte", {"NulByte.toc": b"a\x00"})  # not "Nul": a reserved device name on Windows
        with odd_dir(os.path.join(self.tmp, "Bad\nName")):
            with self.assertRaises(tr.TocError) as ctx:
                tr.scan_addons_dir(self.tmp)
            err = self.assertRefused("scan", self.tmp)
        text = "\n".join(ctx.exception.problems)
        for needle in ("BadBytes", "NulByte", "Bad\\nName"):
            self.assertIn(needle, text)
        self.assertNotIn("Good", text)
        self.assertIn("BadBytes", err)
        self.assertTrue(os.path.isdir(good))

    def test_never_exit_1_and_nothing_on_stdout_in_a_real_process(self):
        f = write(os.path.join(self.tmp, "A", "A.lua"), b"x")
        for argv in (["file", f], ["scan", f], ["bogus"], ["scan", ""], ["--help"]):
            code, out, err = run_cli(*argv)
            self.assertEqual((code, out), (2, b""), (argv, err))
            self.assertIn("REFUSED (exit 2)", err)

    def test_output_validated_before_writing(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        real = tr.build_document

        def broken(*a, **k):
            doc = real(*a, **k)
            doc["addons"][0]["fields"]["load_on_demand"] = 0  # unknown shown as 0: the schema refuses it
            return doc
        with mock.patch.object(tr, "build_document", side_effect=broken):
            self.assertRefused("addon", folder, says="schema")

    def test_internal_error_is_exit_2(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        with mock.patch.object(tr, "parse_toc_bytes", side_effect=RuntimeError("boom")):
            self.assertRefused("addon", folder, says="internal error")


class CandidateRules(Base):
    """Every *.toc candidate (selected or not) meets the name, link and type rules; only its lstat is
    taken. Every candidate's problem is collected."""

    def test_unselected_link_and_special_candidates_refused(self):
        self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        os.mkdir(os.path.join(self.tmp, "Foo", "Foo_Vanilla.toc"))
        self.assertRefused("addon", os.path.join(self.tmp, "Foo"), says="Foo_Vanilla.toc: not a regular file")
        self.assertRefused("scan", self.tmp, says="Foo_Vanilla.toc: not a regular file")
        folder = self.addon("Bar", {"Bar.toc": "## Title: t\n", "Other.toc": "x"})
        reparse = lambda p, es: FakeScandir([EntryProxy(e, st_file_attributes=0x400) if e.name == "Other.toc"
                                             else e for e in es])
        with scandir_patch(reparse):
            self.assertRefused("addon", folder, says="Other.toc: is a symlink or reparse point")
        os.remove(os.path.join(folder, "Other.toc"))
        symlink_or_skip(self, os.path.join(folder, "Bar.toc"), os.path.join(folder, "Bar_Vanilla.toc"))
        self.assertRefused("addon", folder, says="Bar_Vanilla.toc: is a symlink or reparse point")

    def test_forbidden_name_rule_applies_to_every_candidate(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n", "Secret.toc": "x"})
        with mock.patch.object(tr, "FORBIDDEN_NAMES", FORBIDDEN_NAMES | {"secret.toc"}):
            self.assertRefused("file", os.path.join(folder, "Secret.toc"), says="credential")
            self.assertRefused("addon", folder, says="Secret.toc")
            self.assertRefused("scan", self.tmp, says="Secret.toc")

    def test_candidate_problems_all_collected(self):
        folder = self.addon("ExampleBars", {"ExampleBars.toc": "a", "ExampleBars_Vanilla.toc": "b",
                                            "ExampleBars_Mainline.toc": "c", "a..b.toc": "d"})
        os.mkdir(os.path.join(folder, "Dir.toc"))
        boom = OSError(errno.EACCES, "Permission denied")
        failing = lambda p, es: FakeScandir([EntryProxy(e, exc=boom) if e.name.startswith("ExampleBars_") else e
                                             for e in es])
        with scandir_patch(failing):
            with self.assertRaises(tr.TocError) as ctx:
                tr.read_addon_folder(folder)
            err = self.assertRefused("scan", self.tmp)
        self.assertEqual(sorted(ctx.exception.problems),
                         ["ExampleBars/'a..b.toc': the name contains '..'", "ExampleBars/Dir.toc: not a regular file",
                          "ExampleBars/ExampleBars_Mainline.toc: cannot stat: Permission denied",
                          "ExampleBars/ExampleBars_Vanilla.toc: cannot stat: Permission denied"])
        self.assertIn("ExampleBars_Mainline.toc", err)

    def test_empty_stem_toc_refused(self):
        for name in (".toc", ".TOC", ".Toc"):
            with self.subTest(name=name):
                folder = self.addon(f"Foo{len(os.listdir(self.tmp))}", {name: "## Title: t\n"})
                self.assertRefused("addon", folder, says=name)
                self.assertIsNotNone(tr.toc_name_problem(name))
        self.assertRefused("scan", self.tmp, says=".toc")


# ---------------------------------------------------------------------- paths

class PathSeparators(Base):
    """Only the OS's own separators split or strip a path. On POSIX a backslash is an ordinary name
    character, so 'ExampleBars\\' names a different (here absent) folder."""

    def setUp(self):
        super().setUp()
        if os.sep != "/" or os.altsep:
            self.skipTest("POSIX only: on Windows a backslash is a separator")

    def test_trailing_backslash_is_part_of_the_name(self):
        folder = self.addon("ExampleBars", {"ExampleBars.toc": "## Title: t\n"})
        for arg in (folder + "\\", folder + "\\.", folder + "/\\"):
            with self.subTest(arg=arg):
                self.assertRefused("addon", arg)
                self.assertRefused("scan", arg)
                code, out, err = run_cli("addon", arg)
                self.assertEqual((code, out), (2, b""), err)
        self.assertRefused("file", folder + "\\" + os.sep + "ExampleBars.toc")

    def test_existing_backslash_folder_is_refused_by_name_not_rewritten(self):
        real = self.addon("ExampleBars", {"ExampleBars.toc": "## Title: real\n"})
        odd = self.addon("ExampleBars\\", {"ExampleBars\\.toc": "## Title: odd\n"})
        self.assertRefused("addon", odd, says="path separator")
        self.assertRefused("file", os.path.join(odd, "ExampleBars\\.toc"), says="path separator")
        self.assertEqual(self.assertOk("addon", real)["addons"][0]["fields"]["title"], "real")

    def test_backslash_dotdot_is_a_name_and_never_opened(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        opened, patch = open_spy()
        with patch:
            with self.assertRaisesRegex(tr.TocError, "contains '..'"):
                tr.read_file_record(folder + "\\..\\Foo\\Foo.toc")
        self.assertEqual(opened, [])


class PathHelpers(unittest.TestCase):
    """The '..' and trailing-separator helpers, parametrised on the path module, so the Windows rules
    (drive prefixes, both separators) are tested on any host with ntpath."""

    def test_strip_trailing_posix(self):
        cases = {"a/b/": "a/b", "a/b/.": "a/b", "a/b//": "a/b", "a/./": "a", "a/b\\": "a/b\\",
                 "a/b\\.": "a/b\\.", "/": "/", "a": "a", ".": "."}
        for path, want in cases.items():
            self.assertEqual(tr.strip_trailing_separators(path, posixpath), want, path)

    def test_strip_trailing_windows(self):
        cases = {"C:\\a\\": "C:\\a", "C:\\a/": "C:\\a", "C:\\a\\.": "C:\\a", "C:\\": "C:\\", "C:": "C:",
                 "\\\\srv\\share\\a\\": "\\\\srv\\share\\a", "a\\b\\\\": "a\\b"}
        for path, want in cases.items():
            self.assertEqual(tr.strip_trailing_separators(path, ntpath), want, path)

    def test_dotdot_posix(self):
        for path in ("a/../b", "../a", "a/..", "..", "/a/../b"):
            self.assertTrue(tr.dotdot(path, posixpath), path)
        for path in ("a\\..\\b", "C:..\\Foo", "...", "a..b", "a/...", "..a/b"):
            self.assertFalse(tr.dotdot(path, posixpath), path)

    def test_dotdot_windows_drive_relative(self):
        for path in ("C:..\\Foo", "C:..\\Foo\\Foo.toc", "C:..", "c:../Foo", "C:\\a\\..\\b", "a/../b",
                     "..\\a", "\\\\srv\\share\\..\\x", "D:\\x\\.."):
            self.assertTrue(tr.dotdot(path, ntpath), path)
        for path in ("C:\\a\\b", "C:a..b", "C:...\\x", "C:\\..a\\b", "\\\\srv\\share\\a"):
            self.assertFalse(tr.dotdot(path, ntpath), path)

    def test_dotdot_defaults_to_this_os(self):
        self.assertEqual(tr.dotdot("C:..\\Foo"), tr.dotdot("C:..\\Foo", os.path))
        self.assertEqual(tr.dotdot("a\\..\\b"), os.sep == "\\")


# ---------------------------------------------------------------------- stdout carries only the document

class StdoutOnlyTheDocument(Base):
    class Sink:
        """A binary stdout.buffer: takes at most `limit` bytes per write; after `fail_after` bytes it
        fails as `mode` says (none = would block, zero, block = BlockingIOError, else OSError)."""

        def __init__(self, limit=7, fail_after=None, mode=None):
            self.data, self.limit, self.fail_after, self.mode = bytearray(), limit, fail_after, mode

        def write(self, b):
            b = bytes(b)
            if self.fail_after is not None and len(self.data) >= self.fail_after:
                if self.mode == "none":
                    return None
                if self.mode == "zero":
                    return 0
                if self.mode == "block":
                    raise BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable", 0)
                raise OSError(errno.EPIPE, "Broken pipe")
            n = min(self.limit, len(b))
            self.data += b[:n]
            return n

        def flush(self):
            pass

    class Stdout:
        def __init__(self, buffer):
            self.buffer, self.text = buffer, []

        def write(self, s):
            self.text.append(s)
            return len(s)

        def flush(self):
            pass

    def run_with(self, stdout, argv, stderr="capture"):
        err = io.StringIO()
        with mock.patch.object(sys, "stdout", stdout), \
                mock.patch.object(sys, "stderr", err if stderr == "capture" else stderr):
            code = tr.main(argv)
        return code, err.getvalue()

    def test_short_writes_are_completed(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        want = run("addon", folder)[1].encode()
        for limit in (1, 7, 4096):
            with self.subTest(limit=limit):
                sink = self.Sink(limit=limit)
                out = self.Stdout(sink)
                self.assertEqual(self.run_with(out, ["addon", folder]), (0, ""))
                self.assertEqual((bytes(sink.data), out.text), (want, []))

    def test_sink_failure_after_a_prefix_is_exit_2_and_nothing_more(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        for mode in ("none", "zero", "block", "error"):
            with self.subTest(mode=mode):
                sink = self.Sink(limit=10, fail_after=30, mode=mode)
                code, err = self.run_with(self.Stdout(sink), ["addon", folder])
                self.assertEqual(code, 2, err)
                self.assertIn("cannot write", err)
                self.assertEqual(len(sink.data), 30, "nothing further after the failure")

    def test_text_stream_failures_are_exit_2(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})

        class Short(io.StringIO):
            def write(self, s):
                super().write(s[:5])
                return 5

        class Broken(io.StringIO):
            def write(self, s):
                raise OSError(errno.ENOSPC, "No space left on device")
        for stream in (Short(), Broken(), None):
            code, err = self.run_with(stream, ["addon", folder])
            self.assertEqual(code, 2, err)
            self.assertIn("cannot write", err)

    def test_no_stderr(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        for argv in (["bogus"], ["scan", os.path.join(self.tmp, "absent")], ["--help"]):
            with self.subTest(argv=argv):
                out = io.StringIO()
                self.assertEqual((self.run_with(out, argv, stderr=None)[0], out.getvalue()), (2, ""))
        out = io.StringIO()
        self.assertEqual(self.run_with(out, ["addon", folder], stderr=None)[0], 0)
        self.assertEqual(out.getvalue(), tr.render(json.loads(out.getvalue())))

    def test_stderr_closed_in_a_real_process(self):
        if os.name != "posix":
            self.skipTest("closes fd 2 in the child (POSIX)")
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        want = run("addon", folder)[1].encode()
        for argv, code_want, out_want in ((["bogus"], 2, b""), (["addon", folder], 0, want),
                                          (["scan", os.path.join(self.tmp, "absent")], 2, b"")):
            with self.subTest(argv=argv):
                proc = subprocess.run([sys.executable, "-B", SCRIPT, *argv], stdout=subprocess.PIPE,
                                      preexec_fn=lambda: os.close(2))
                self.assertEqual((proc.returncode, proc.stdout), (code_want, out_want))

    def test_module_never_prints(self):
        with open(tr.__file__, encoding="utf-8") as fh:
            self.assertNotIn("print(", fh.read())


class CliShutdownFlush(Base):
    """(C7a2) cli(): a stdout or stderr flush that fails at interpreter shutdown never turns exit 2 into
    120, never hides a stdout failure behind exit 0, and never writes the document a second time."""

    class FailingFlush:
        def __init__(self, fd):
            self.fd = fd

        def fileno(self):
            if self.fd is None:
                raise io.UnsupportedOperation("fileno")
            return self.fd

        def write(self, s):
            return len(s)

        def flush(self):
            raise OSError(errno.ENOSPC, "No space left on device")

    def test_failed_flush_in_process(self):
        sink = os.path.join(self.tmp, "sink")
        for failing in ("stdout", "stderr"):
            for decided in (0, 2):
                with self.subTest(failing=failing, decided=decided):
                    fd = os.open(sink, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
                    try:
                        streams = {"stdout": io.StringIO(), "stderr": io.StringIO()}
                        streams[failing] = self.FailingFlush(fd)
                        with mock.patch.object(tr, "main", return_value=decided), \
                                mock.patch.object(sys, "stdout", streams["stdout"]), \
                                mock.patch.object(sys, "stderr", streams["stderr"]):
                            code = tr.cli()
                        os.write(fd, b"late")  # the descriptor now points at os.devnull, not the sink
                    finally:
                        os.close(fd)
                    self.assertEqual(code, 2 if failing == "stdout" else decided)
                    self.assertEqual(os.path.getsize(sink), 0)
                    if failing == "stdout" and decided == 0:
                        self.assertIn("REFUSED (exit 2): cannot write to stdout", streams["stderr"].getvalue())
        for decided in (0, 2):  # no descriptor to redirect: still no crash
            with mock.patch.object(tr, "main", return_value=decided), \
                    mock.patch.object(sys, "stdout", self.FailingFlush(None)), mock.patch.object(sys, "stderr", None):
                self.assertEqual(tr.cli(), 2)

    class FullRaw(io.RawIOBase):
        """A raw sink whose every write fails (ENOSPC); counts the attempts."""
        writes = 0

        def writable(self):
            return True

        def write(self, b):
            self.writes += 1
            raise OSError(errno.ENOSPC, "No space left on device")

    def test_no_descriptor_left_for_devnull(self):
        """os.open(os.devnull) fails too (EMFILE: no descriptor left). The failing stream must still be
        one the interpreter's shutdown flush skips (closed, or no longer sys.stdout/sys.stderr), so the
        exit code is never 120; what was pending is dropped, never written again."""
        emfile = OSError(errno.EMFILE, "Too many open files")
        for failing in ("stdout", "stderr"):
            for decided in (0, 2):
                with self.subTest(failing=failing, decided=decided):
                    raw = self.FullRaw()
                    stream = io.TextIOWrapper(io.BufferedWriter(raw), encoding="utf-8")
                    stream.write("pending")  # left in the buffer by a failed flush
                    streams = {"stdout": io.StringIO(), "stderr": io.StringIO(), failing: stream}
                    with mock.patch.object(tr, "main", return_value=decided), \
                            mock.patch("os.open", side_effect=emfile), \
                            mock.patch.object(sys, "stdout", streams["stdout"]), \
                            mock.patch.object(sys, "stderr", streams["stderr"]):
                        code = tr.cli()
                        left = getattr(sys, failing)
                        self.assertTrue(left is None or left.closed, "the shutdown flush would fail: 120")
                    self.assertEqual(code, 2 if failing == "stdout" else decided)
                    self.assertEqual(raw.writes, 1, "the failed flush only: nothing written again")
        for decided in (0, 2):  # neither a descriptor nor a close(): the stream is taken out of sys
            with mock.patch.object(tr, "main", return_value=decided), mock.patch("os.open", side_effect=emfile), \
                    mock.patch.object(sys, "stdout", self.FailingFlush(1)), mock.patch.object(sys, "stderr", None):
                self.assertEqual(tr.cli(), 2)
                self.assertIsNone(sys.stdout)

    EXHAUSTED = "\n".join((
        "import os, resource, sys",
        "sys.dont_write_bytecode = True",
        "sys.path.insert(0, sys.argv[1])",
        "from waypoint import toc_reader as tr",
        "pending, sys.argv[1:] = sys.argv[2], sys.argv[3:]",
        "real_main, held = tr.main, []",
        "def main():",
        "    code = real_main()",
        "    if pending:",
        "        getattr(sys, pending).write('pending')  # left in the stream's buffer",
        "    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)",
        "    resource.setrlimit(resource.RLIMIT_NOFILE, (min(soft, 256), hard))",
        "    try:",
        "        while True:",
        "            held.append(os.dup(0))  # every descriptor taken: os.open(os.devnull) fails EMFILE",
        "    except OSError:",
        "        pass",
        "    return code",
        "tr.main = main",
        "sys.exit(tr.cli())"))

    @unittest.skipUnless(os.name == "posix" and os.path.exists("/dev/full"),
                         "RLIMIT_NOFILE (resource) and /dev/full are POSIX")
    def test_no_descriptor_left_in_a_real_process(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        want = run("addon", folder)[1].encode()
        out_path = os.path.join(self.tmp, "out.json")

        def script(pending, argv, stdout, stderr):
            return subprocess.run([sys.executable, "-B", "-c", self.EXHAUSTED, ROOT, pending, *argv],
                                  stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr).returncode
        with open("/dev/full", "wb") as full:
            for pending, argv, stdout, stderr in (("", ["bogus"], subprocess.DEVNULL, full),  # was 120
                                                  ("", ["addon", folder], full, full),
                                                  ("stdout", ["addon", folder], full, subprocess.DEVNULL),
                                                  ("stdout", ["bogus"], full, full)):
                with self.subTest(pending=pending, argv=argv[0], stdout=stdout, stderr=stderr):
                    self.assertEqual(script(pending, argv, stdout, stderr), 2)
            with open(out_path, "wb") as out:
                self.assertEqual(script("stderr", ["addon", folder], out, full), 0)
        with open(out_path, "rb") as fh:
            self.assertEqual(fh.read(), want, "the document once, whole")

    def script(self, argv, stdout, stderr):
        return subprocess.run([sys.executable, "-B", SCRIPT, *argv], stdout=stdout, stderr=stderr).returncode

    @unittest.skipUnless(os.path.exists("/dev/full"), "needs /dev/full (every write fails with ENOSPC)")
    def test_full_device_in_a_real_process(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        want = run("addon", folder)[1].encode()
        out_path = os.path.join(self.tmp, "out.json")
        with open("/dev/full", "wb") as full:
            self.assertEqual(self.script(["bogus"], subprocess.DEVNULL, full), 2)  # was 120
            self.assertEqual(self.script(["addon", folder], full, subprocess.DEVNULL), 2)
            self.assertEqual(self.script(["addon", folder], full, full), 2)
            with open(out_path, "wb") as out:
                self.assertEqual(self.script(["addon", folder], out, full), 0)
        with open(out_path, "rb") as fh:
            self.assertEqual(fh.read(), want, "the document once, whole")

    @unittest.skipUnless(os.name == "posix" and os.path.exists("/dev/full"),
                         "a pipe without a reader (EPIPE) and /dev/full are POSIX")
    def test_closed_pipe_in_a_real_process(self):
        folder = self.addon("Foo", {"Foo.toc": "## Title: t\n"})
        r, w = os.pipe()
        os.close(r)
        try:
            with open("/dev/full", "wb") as full:
                for argv in (["addon", folder], ["bogus"]):
                    for stderr in (subprocess.DEVNULL, full):
                        with self.subTest(argv=argv[0], stderr=stderr):
                            self.assertEqual(self.script(argv, w, stderr), 2)
        finally:
            os.close(w)


# ---------------------------------------------------------------------- contract, schema, docs

def schema_nodes(node, path="$"):
    """Every subschema in the addon-toc schema, with its path."""
    yield path, node
    for key in ("properties", "$defs"):
        for name, sub in node.get(key, {}).items():
            yield from schema_nodes(sub, f"{path}/{key}/{name}")
    for key in ("items", "additionalProperties"):
        if isinstance(node.get(key), dict):
            yield from schema_nodes(node[key], f"{path}/{key}")
    for i, sub in enumerate(node.get("oneOf", ())):
        yield from schema_nodes(sub, f"{path}/oneOf/{i}")


class Contract(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "contract", "vendor-set.json"), encoding="utf-8") as fh:
            self.manifest = json.load(fh)
        with open(GOLDEN, encoding="utf-8") as fh:
            self.base = json.load(fh)

    def rec(self, d, folder):
        return next(r for r in d["addons"] if r["folder"] == folder)

    def test_schema_classified_not_vendored(self):
        entries = [n for n in self.manifest["not_vendored"] if n["source"] == SCHEMA_SOURCE]
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0]["reason"].strip())
        self.assertNotIn(SCHEMA_SOURCE, [f["source"] for f in self.manifest["files"]])
        self.assertEqual((self.manifest["digest"], len(self.manifest["files"])), (BASE_DIGEST, 10))

    def test_contract_digest_check_unchanged(self):
        import contract_digest as cd
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cd.main(["check", "--json"])
        payload = json.loads(out.getvalue())
        self.assertEqual(code, 0, payload["problems"])
        self.assertEqual((payload["digest"], payload["unclassified"]), (BASE_DIGEST, []))

    def test_schema_uses_only_stdlib_keywords_and_is_valid_2020_12(self):
        for path, node in schema_nodes(load_schema()):
            self.assertEqual(set(node) - schema_check._SUPPORTED, set(), path)
        try:
            from jsonschema import Draft202012Validator
        except ImportError:
            self.skipTest("jsonschema is not installed (CI installs it)")
        Draft202012Validator.check_schema(load_schema())

    def test_every_const_enum_and_bound_has_a_type(self):
        schema, checked = load_schema(), 0
        for path, node in schema_nodes(schema):
            values = ([node["const"]] if "const" in node else []) + list(node.get("enum", ()))
            bounded = "minimum" in node or "maximum" in node
            if "const" not in node and "enum" not in node and not bounded:
                continue
            checked += 1
            self.assertIn("type", node, path)
            types = node["type"] if isinstance(node["type"], list) else [node["type"]]
            self.assertNotIn("number", types, path)
            for value in values:
                self.assertTrue(any(schema_check._TYPES[t](value) for t in types), f"{path}: {value!r}")
            if bounded:
                self.assertIn("integer", types, path)
        self.assertGreaterEqual(checked, 19)  # every typed node the walker reaches at 1st commit
        self.assertEqual(schema["properties"]["schema_version"], {"type": "integer", "const": 1})
        self.assertEqual(schema["$defs"]["issue"]["properties"]["code"]["enum"], list(tr.ISSUE_CODES))

    def test_name_patterns_equal_the_reader_name_rule(self):
        defs = load_schema()["$defs"]
        folder, toc = defs["folder"]["pattern"], defs["toc_name"]["pattern"]
        alphabet = ["a", "B", ".", "..", "/", "\\", "\n", "\r", "\t", "\x00", "\x7f", "\x85", "\x9f", "\xa0",
                    "\u2028", "\u2029", "\udcff", "\u00e9", " ", "toc", "TOC", ".toc", ".Toc", "\u212a"]
        rng = random.Random(11)
        names = ["", ".", "..", ".toc", "a.toc", "a.toc\n", "a\n", "A..B.toc", ".hidden"]
        names += ["".join(rng.choice(alphabet) for _ in range(rng.randint(1, 6))) for _ in range(20000)]
        for name in names:
            self.assertEqual(re.search(folder, name) is not None, tr.name_problem(name) is None, repr(name))
            self.assertEqual(re.search(toc, name) is not None, tr.toc_name_problem(name) is None, repr(name))

    def test_validators_agree_on_mutations(self):
        def ok_rec(d):
            return self.rec(d, "ExampleBars")
        big = {"folder": "Big", "status": "toc_too_large", "fields": None, "issues": [],
               "toc": {"file": "Big.toc", "selected_by": "plain", "candidates": ["Big.toc"], "size_bytes": MIB + 1,
                       "sha256": None, "mtime_utc": None}}
        valid = [self.base, {**self.base, "addons": self.base["addons"] + [big]},
                 {**self.base, "mode": "file", "skipped_entries": None, "addons": self.base["addons"][:1]}]
        mutations = [
            lambda d: d.__setitem__("schema_version", True),
            lambda d: d.__setitem__("schema_version", 2),
            lambda d: d.__setitem__("skipped_entries", True),
            lambda d: d.__setitem__("skipped_entries", None),
            lambda d: d.__setitem__("mode", "dir"),
            lambda d: d.__setitem__("generated_at", "2026-12-02"),
            lambda d: ok_rec(d).__setitem__("status", "maybe"),
            lambda d: ok_rec(d).__setitem__("folder", "ExampleBars\n"),
            lambda d: ok_rec(d).__setitem__("folder", "A..B"),
            lambda d: ok_rec(d).__setitem__("folder", "."),
            lambda d: ok_rec(d).__setitem__("folder", "Sep\u2028Name"),
            lambda d: ok_rec(d).__setitem__("folder", "../x"),
            lambda d: ok_rec(d)["toc"].__setitem__("file", "ExampleBars_Mainline.toc\n"),
            lambda d: ok_rec(d)["toc"].__setitem__("file", "A..B.toc"),
            lambda d: ok_rec(d)["toc"].__setitem__("file", ".toc"),
            lambda d: ok_rec(d)["toc"]["candidates"].append("x.toc\n"),
            lambda d: ok_rec(d)["toc"].__setitem__("sha256", ok_rec(d)["toc"]["sha256"] + "\n"),
            lambda d: ok_rec(d)["toc"].__setitem__("mtime_utc", FIXED_MTIME_UTC + "\n"),
            lambda d: ok_rec(d)["toc"].__setitem__("size_bytes", True),
            lambda d: ok_rec(d)["toc"].__setitem__("size_bytes", MIB + 1),
            lambda d: ok_rec(d)["toc"].__setitem__("selected_by", "classic"),
            lambda d: ok_rec(d)["toc"].__setitem__("extra", 1),
            lambda d: ok_rec(d)["fields"].__setitem__("load_on_demand", 0),
            lambda d: ok_rec(d)["fields"].__setitem__("interface", [True]),
            lambda d: ok_rec(d)["fields"].__setitem__("interface", [0]),
            lambda d: ok_rec(d)["fields"]["interface_by_flavor"].__setitem__("vanilla", [True]),
            lambda d: ok_rec(d)["fields"].__setitem__("expansion", "vanilla"),
            lambda d: ok_rec(d)["fields"].__setitem__("x_fields", {}),
            lambda d: ok_rec(d)["fields"].pop("x_wago_id"),
            lambda d: ok_rec(d)["fields"].__setitem__("allow_load_game_type", ["mainline\n"]),
            lambda d: ok_rec(d)["issues"].append({"field": "x_fields.x-note", "code": "duplicate_field", "detail": ""}),
            lambda d: ok_rec(d)["issues"].append({"field": "title", "code": "key_too_long", "detail": ""}),
            lambda d: self.rec(d, "ExampleIssues")["issues"][0].__setitem__("detail", "x" * 201),
            lambda d: self.rec(d, "ExampleNoToc").__setitem__("fields", {}),
            lambda d: self.rec(d, "ExampleNoToc")["issues"].append({"field": "x", "code": "invalid_value", "detail": ""}),
            lambda d: self.rec(d, "ExampleMismatch")["toc"].__setitem__("file", "Other.toc"),
            lambda d: d["addons"].append({**big, "toc": {**big["toc"], "size_bytes": MIB}}),
            lambda d: d["addons"].append({**big, "toc": {**big["toc"], "sha256": "0" * 64}}),
            lambda d: d["addons"].append({**big, "toc": {**big["toc"], "selected_by": "file"}}),
            lambda d: d["addons"].append({**big, "fields": ok_rec(d)["fields"]}),
        ]
        docs = [(d, False) for d in valid]
        for mutate in mutations:
            d = json.loads(json.dumps(self.base))
            mutate(d)
            docs.append((d, True))
        js_available = jsonschema_errors(self.base) is not None
        for i, (d, bad) in enumerate(docs):
            self.assertEqual(bool(stdlib_errors(d)), bad, f"doc {i}")
            if js_available:
                self.assertEqual(bool(jsonschema_errors(d)), bad, f"doc {i} (jsonschema)")


class Docs(unittest.TestCase):
    def test_guess_labelled_and_no_interface_mapping(self):
        with open(os.path.join(ROOT, "docs", "toc-reader.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("[GUESS]", text)
        self.assertIn("never mapped", text)

    def test_c7a2_limits_replaced_by_what_is_verified(self):
        with open(os.path.join(ROOT, "docs", "toc-reader.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertLessEqual(len(text.splitlines()), 150)
        self.assertNotIn("Deferred to C7a2", text)
        for needle in ("changed while it was being read", "os.devnull", "__pycache__", "windows-latest",
                       "OneDrive"):
            self.assertIn(needle, text)

    def test_fixtures_have_no_paths_or_ids(self):
        pattern = re.compile(r"\b[A-Za-z]:[\\/]|/home/|/workspace|/Users/|\\Users\\|WTF[\\/]Account", re.I)
        for d, _, fs in os.walk(FIX):
            for f in fs:
                with open(os.path.join(d, f), "rb") as fh:
                    self.assertIsNone(pattern.search(fh.read().decode("utf-8")), f)


if __name__ == "__main__":
    unittest.main()
