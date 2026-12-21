"""KGD-rails-guarded-fs-core (R2a): waypoint/guarded_fs.py, the guarded file-system calls.

Every export runs waypoint.path_deny.check_path on the path it is given (the given path, then
its resolved full path) BEFORE the real call. One table (EXPORTS) drives the 20 exports through
the same cases:

- a denied name (a listed name as an ancestor, a word in the last component): refused;
- a clean name that resolves into a denied folder through a symlink (skipped where symlinks
  cannot be made, tests/_symlinks.py) and, on Windows, a junction: refused;
- a clean path: the real call runs once, with the arguments passed through unchanged.

The real call is replaced by a Recorder: calls made from waypoint.guarded_fs itself (the guarded
real call) are recorded and answered by the row; any other caller (path_deny resolving the
path, the interpreter, unittest) gets the real function, so the check runs on the real file
system. A refusal must leave the Recorder empty. Scans (scandir, glob) are tested for their
children: a denied child is refused, or reported as a DeniedEntry with reason
CREDENTIAL_PATH_DENIED, and never statted or opened. exits_2_on_denial maps a refusal to one
line on stderr and exit 2, without the path. bundled_data checks the path pkgutil.get_data
reads (the imported package's folder) and never lets it import.

SQLite (R2a): SqliteObserved runs the real sqlite3 in a temp folder and pins what this
interpreter's SQLite treats as a URI and which side files (-journal, -wal, -shm) it creates or
opens; SqliteGuard shows the guard checks each of them before connect. OpenerPositional checks
opener= against builtins.open's real signature. NoCodeLoading pins (AST) that the module has no
exec, eval, compile, __import__ or importlib. Fix 1 (review 1): BytesPaths and the bytes cases in
Mkstemp, BundledData, Scans and SqliteGuard: a bytes path is checked and used as bytes, never
mixed with str (mkstemp: dir, prefix and suffix all str or all bytes). R2a-fix (KGD-rails-guarded-fs-uri):
SqliteUriBytes: a 'file:' URI's path and host are checked as the bytes SQLite opens (%FF, a link named
with that byte into a fake .codex; a raw tab, CR or LF; %00), and a name that does not decode is refused
before connect.
Denied fixtures are temp folders such as
vault-N/auth.json holding dummy text; nothing here opens a real credential path.
Fixtures are written in binary mode, so their bytes and sizes are the same on Windows.
Stdlib only; Linux and Windows.
"""
import ast
import builtins
import collections
import contextlib
import functools
import importlib.util
import inspect
import io
import os
import pathlib
import pkgutil
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import types
import unittest
import urllib.parse
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from _symlinks import needs_symlinks, require_symlinks  # noqa: E402
from waypoint import guarded_fs as gfs  # noqa: E402
from waypoint import path_deny as pd  # noqa: E402

WHAT = "--input"
SENTINEL = object()
TABLE_NAMES = ("open", "os_open", "stat", "lstat", "listdir", "isfile", "isdir", "exists", "lexists", "islink",
               "getsize", "getmtime", "makedirs", "sqlite_connect", "resolved")
HAND_NAMES = ("scandir", "glob", "bundled_data", "replace", "mkstemp", "unlink")


def equals(name):
    return f"a path component equals {name}"


def contains(word):
    return f"a path component contains {word}"


class RowDenied(pd.CredentialPathDenied):
    """A reader's own error class: every export passes `error` through to check_path."""


def caller_module(depth=2):
    return sys._getframe(depth).f_globals.get("__name__")


class Recorder:
    """Stands in for one real function. A call made directly by waypoint.guarded_fs is recorded
    and answered by `respond(real, *args, **kwargs)`; every other caller gets the real function."""

    def __init__(self, real, respond):
        self.real, self.respond, self.calls = real, respond, []

    def __call__(self, *args, **kwargs):
        if caller_module() != gfs.__name__:
            return self.real(*args, **kwargs)
        self.calls.append((args, kwargs))
        return self.respond(self.real, *args, **kwargs)


class FakeScan:
    """What os.scandir returns: an iterator and context manager over entries."""

    def __init__(self, entries):
        self.entries, self.closed = list(entries), False

    def __iter__(self):
        return iter(self.entries)

    def __next__(self):
        raise StopIteration

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class TempPath(str):
    """Equal to any path in `folder` named prefix<something>suffix (mkstemp's random name)."""

    def __new__(cls, folder, prefix, suffix):
        obj = super().__new__(cls, os.path.join(folder, prefix + "*" + suffix))
        obj.folder, obj.prefix, obj.suffix = folder, prefix, suffix
        return obj

    def __eq__(self, other):
        if not isinstance(other, str):
            return NotImplemented
        folder, name = os.path.split(other)
        return (os.path.normcase(folder) == os.path.normcase(os.path.abspath(self.folder))
                and name.startswith(self.prefix) and name.endswith(self.suffix)
                and len(name) > len(self.prefix) + len(self.suffix))

    __hash__ = str.__hash__


FAKE_PACKAGE = "guarded_fs_fake_package"


@contextlib.contextmanager
def registered(name, folder):
    """An imported package `name` whose __init__.py is in folder (what get_data reads beside)."""
    module = types.ModuleType(name)
    module.__file__ = os.path.join(folder, "__init__.py")
    old = sys.modules.get(name)
    sys.modules[name] = module
    try:
        yield module
    finally:
        if old is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = old


def bundled(p, other, **kw):
    folder = os.path.dirname(p)
    with registered(FAKE_PACKAGE, folder):
        return gfs.bundled_data(FAKE_PACKAGE, os.path.join(folder, "mod.py"), os.path.basename(p), **kw)


def sentinel(real, *args, **kwargs):
    return SENTINEL


def is_sentinel(result, p, recorded):
    return result is SENTINEL


# One row per checked path position. invoke(p, other, **kw) calls the export with p where the
# check must happen (other: a clean path for the second argument of replace); expect(p, other)
# is the (args, kwargs) the real call must receive; respond answers the recorded call; check
# judges the export's return value. kind is what p is on disk: a file or a folder.
Row = collections.namedtuple("Row", "label export target kind leaf invoke expect respond check")


def plain(export, owner, attr, kind="file", args=(), kwargs=None):
    kwargs = dict(kwargs or {})
    return Row(export, export, (owner, attr), kind, "data.lua" if kind == "file" else "folder",
               lambda p, other, **kw: getattr(gfs, export)(p, *args, **kwargs, **kw),
               lambda p, other: ((p, *args), kwargs), sentinel, is_sentinel)


EXPORTS = (
    plain("open", builtins, "open", args=("rb",)),
    plain("os_open", os, "open", args=(os.O_RDONLY,)),
    plain("stat", os, "stat"),
    plain("lstat", os, "lstat"),
    plain("listdir", os, "listdir", kind="dir"),
    plain("isfile", os.path, "isfile"),
    plain("isdir", os.path, "isdir", kind="dir"),
    plain("exists", os.path, "exists"),
    plain("lexists", os.path, "lexists"),
    plain("islink", os.path, "islink"),
    plain("getsize", os.path, "getsize"),
    plain("getmtime", os.path, "getmtime"),
    plain("makedirs", os, "makedirs", kind="dir", kwargs={"exist_ok": True}),
    plain("sqlite_connect", sqlite3, "connect", kwargs={"timeout": 1}),
    plain("resolved", os.path, "realpath"),
    Row("scandir", "scandir", (os, "scandir"), "dir", "folder",
        lambda p, other, **kw: gfs.scandir(p, **kw),
        lambda p, other: ((p,), {}),
        lambda real, *a, **k: FakeScan([]),
        lambda result, p, recorded: list(result) == []),
    Row("glob", "glob", (gfs._glob, "glob"), "dir", "folder",
        lambda p, other, **kw: gfs.glob(os.path.join(p, "*.lua"), **kw),
        lambda p, other: ((os.path.join(p, "*.lua"),), {}),
        lambda real, *a, **k: [],
        lambda result, p, recorded: result == []),
    Row("bundled_data", "bundled_data", (pkgutil, "get_data"), "file", "data.json",
        bundled,
        lambda p, other: ((FAKE_PACKAGE, os.path.basename(p)), {}), sentinel, is_sentinel),
    Row("replace (source)", "replace", (os, "replace"), "file", "data.lua",
        lambda p, other, **kw: gfs.replace(p, other, **kw),
        lambda p, other: ((p, other), {}), sentinel, is_sentinel),
    Row("replace (target)", "replace", (os, "replace"), "file", "data.lua",
        lambda p, other, **kw: gfs.replace(other, p, **kw),
        lambda p, other: ((other, p), {}), sentinel, is_sentinel),
    Row("unlink", "unlink", (os, "unlink"), "file", "data.lua",
        lambda p, other, **kw: gfs.unlink(p, **kw),
        lambda p, other: ((p,), {}), sentinel, is_sentinel),
    Row("mkstemp", "mkstemp", (os, "open"), "dir", "folder",
        lambda p, other, **kw: gfs.mkstemp(p, prefix=".x.", suffix=".tmp", **kw),
        lambda p, other: ((TempPath(p, ".x.", ".tmp"), gfs.TEMP_OPEN_FLAGS, 0o600), {}),
        sentinel,
        lambda result, p, recorded: result == (SENTINEL, recorded[0][0][0])
        and os.path.isabs(result[1])),
)


class TempCase(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="guarded-fs-")
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)

    def p(self, *parts):
        return os.path.join(self.base, *parts)

    def make(self, kind, *parts):
        path = self.p(*parts)
        if kind == "dir":
            os.makedirs(path, exist_ok=True)
        else:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with builtins.open(path, "wb") as fh:  # binary: 10 bytes on Windows too (no CRLF)
                fh.write(b"VALUE = 1\n")
        return path

    def junction(self, target, link):
        import _winapi
        if not hasattr(_winapi, "CreateJunction"):
            self.skipTest("_winapi.CreateJunction not available")
        _winapi.CreateJunction(target, link)
        self.addCleanup(os.rmdir, link)  # before the tree removal (cleanups are LIFO)
        return link

    def assertRefusal(self, exc, rule, resolved, what=WHAT):
        self.assertIsInstance(exc, pd.CredentialPathDenied)
        self.assertEqual((exc.code, exc.what, exc.rule, exc.resolved), (pd.CODE, what, rule, resolved))
        for text in (str(exc), repr(exc.args)):
            self.assertNotIn(self.base, text)
            self.assertNotIn(os.path.basename(self.base), text)


class ExportTable(TempCase):
    """Each export: refused on a denied name and on a clean name resolving into a denied folder,
    before the real call; a clean path passes through unchanged."""

    def run_row(self, row, path, other):
        """(result or raised exception, recorded real calls) for row on path."""
        owner, attr = row.target
        recorder = Recorder(getattr(owner, attr), row.respond)
        with mock.patch.object(owner, attr, recorder):
            try:
                result = row.invoke(path, other, what=WHAT, error=RowDenied)
            except pd.CredentialPathDenied as exc:
                result = exc
        return result, recorder.calls

    def assertRefusedFirst(self, row, path, other, rule, resolved):
        result, calls = self.run_row(row, path, other)
        self.assertIsInstance(result, RowDenied, f"{row.label}: {path!r} was not refused")
        self.assertRefusal(result, rule, resolved)
        self.assertEqual(calls, [], f"{row.label}: the real call ran before the refusal")

    def other(self):
        return self.make("file", "elsewhere", "other.lua")

    def test_rows_cover_every_export(self):
        self.assertEqual(tuple(gfs.TABLE), TABLE_NAMES)
        self.assertEqual({r.export for r in EXPORTS}, set(TABLE_NAMES) | set(HAND_NAMES))
        for name in TABLE_NAMES + HAND_NAMES + ("exits_2_on_denial", "DeniedEntry", "CredentialPathDenied"):
            self.assertIn(name, gfs.__all__)
            self.assertTrue(callable(getattr(gfs, name)), name)
        self.assertIs(gfs.CredentialPathDenied, pd.CredentialPathDenied)
        for name in TABLE_NAMES:  # table-built: (owner, attribute) looked up at call time
            owner, attr = gfs.TABLE[name]
            self.assertTrue(callable(getattr(owner, attr)), name)

    def test_denied_names_are_refused_before_the_real_call(self):
        other = self.other()
        for row in EXPORTS:
            denied = ((self.p(".codex", row.leaf), equals(".codex")),
                      (self.p("ok", "secret_" + row.leaf), contains("secret")),
                      (self.p("my_TOKENS", row.leaf), contains("token")))
            for path, rule in denied:
                with self.subTest(row=row.label, path=os.path.relpath(path, self.base)):
                    self.assertRefusedFirst(row, path, other, rule, False)

    def test_a_clean_name_linked_into_a_denied_folder_is_refused_before_the_real_call(self):
        other = self.other()
        for row in EXPORTS:
            with self.subTest(row=row.label):
                require_symlinks(self)
                self.make(row.kind, "Secrets", row.leaf)
                link = self.p("plain")
                if not os.path.lexists(link):
                    os.symlink(self.p("Secrets"), link, target_is_directory=True)
                self.assertRefusedFirst(row, os.path.join(link, row.leaf), other, contains("secret"), True)

    def test_a_link_named_as_a_listed_file_is_refused_before_the_real_call(self):
        other = self.other()
        for row in EXPORTS:
            with self.subTest(row=row.label):
                require_symlinks(self)
                target = self.make(row.kind, f"{row.kind}-targets", "auth.json")
                link = self.p(f"{row.kind}-links", row.leaf)
                os.makedirs(os.path.dirname(link), exist_ok=True)
                if not os.path.lexists(link):
                    os.symlink(target, link, target_is_directory=row.kind == "dir")
                self.assertRefusedFirst(row, link, other, equals("auth.json"), True)

    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_a_junction_into_a_denied_folder_is_refused_before_the_real_call(self):
        other = self.other()
        self.make("dir", "Tokens")
        junction = self.junction(self.p("Tokens"), self.p("plainj"))
        for row in EXPORTS:
            with self.subTest(row=row.label):
                self.make(row.kind, "Tokens", row.leaf)
                self.assertRefusedFirst(row, os.path.join(junction, row.leaf), other, contains("token"), True)

    def test_a_clean_path_passes_through_unchanged(self):
        other = self.other()
        for row in EXPORTS:
            with self.subTest(row=row.label):
                path = self.make(row.kind, "clean", row.leaf)
                result, calls = self.run_row(row, path, other)
                self.assertNotIsInstance(result, BaseException, row.label)
                self.assertEqual(calls, [row.expect(path, other)], row.label)
                self.assertTrue(row.check(result, path, calls), f"{row.label}: {result!r}")

    def test_what_is_a_required_keyword(self):
        other = self.other()
        for row in EXPORTS:
            with self.subTest(row=row.label):
                path = self.make(row.kind, "clean", row.leaf)
                owner, attr = row.target
                recorder = Recorder(getattr(owner, attr), row.respond)
                with mock.patch.object(owner, attr, recorder), self.assertRaises(TypeError):
                    row.invoke(path, other)
                self.assertEqual(recorder.calls, [])

    def test_the_default_error_is_credential_path_denied(self):
        for row in EXPORTS:
            with self.subTest(row=row.label):
                owner, attr = row.target
                recorder = Recorder(getattr(owner, attr), row.respond)
                with mock.patch.object(owner, attr, recorder), \
                        self.assertRaises(pd.CredentialPathDenied) as cm:
                    row.invoke(self.p(".codex", row.leaf), self.p("x.lua"), what="--out")
                self.assertIs(type(cm.exception), pd.CredentialPathDenied)
                self.assertRefusal(cm.exception, equals(".codex"), False, what="--out")
                self.assertEqual(recorder.calls, [])


class CallShapes(TempCase):
    """Arguments that would make the real call open something other than the checked path."""

    def test_dir_fd_and_opener_are_refused(self):
        path = self.make("file", "clean", "a.lua")
        with mock.patch.object(os, "open") as real_open, mock.patch.object(builtins, "open") as real_bopen:
            for call in (lambda: gfs.os_open(path, os.O_RDONLY, what=WHAT, dir_fd=None),
                         lambda: gfs.stat(path, what=WHAT, dir_fd=None),
                         lambda: gfs.lstat(path, what=WHAT, dir_fd=None),
                         lambda: gfs.open(path, "rb", what=WHAT, opener=lambda *a: 3)):
                with self.assertRaises(TypeError):
                    call()
        real_open.assert_not_called()
        real_bopen.assert_not_called()

    def test_a_file_descriptor_is_not_a_path(self):
        with mock.patch.object(os, "stat") as real_stat:
            with self.assertRaises(TypeError):
                gfs.stat(0, what=WHAT)
        real_stat.assert_not_called()

    def test_sqlite_uri_is_checked_on_the_path_it_names(self):
        # The raw URI names no denied component; the path sqlite opens (percent-decoded) does.
        uri = pathlib.Path(self.p("db", "a")).as_uri() + "%75th.json?mode=ro"
        self.assertNotIn("auth.json", uri)
        with mock.patch.object(sqlite3, "connect") as real_connect:
            with self.assertRaises(pd.CredentialPathDenied) as cm:
                gfs.sqlite_connect(uri, uri=True, what="--db")
            self.assertRefusal(cm.exception, equals("auth.json"), False, what="--db")
            for uri in (pathlib.Path(self.p("db", ".codex", "w.db")).as_uri() + "?mode=ro",
                        pathlib.Path(self.p("db")).as_uri() + "/%74oken.db",  # FILE: is a literal name (SqliteObserved)
                        "file:" + urllib.parse.quote(self.p("db", "secret.db").replace(os.sep, "/")),
                        "file://localhost" + pathlib.Path(self.p("db", "Config.wtf")).as_uri()[len("file://"):],
                        "file://tokenserver/share/w.db"):
                with self.subTest(uri=uri), self.assertRaises(pd.CredentialPathDenied):
                    gfs.sqlite_connect(uri, uri=True, what="--db")
        real_connect.assert_not_called()

    def test_sqlite_clean_uri_and_positional_options(self):
        db = self.p("clean", "w.db")
        os.makedirs(os.path.dirname(db))
        con = gfs.sqlite_connect(pathlib.Path(db).as_uri() + "?mode=rwc", uri=True, what="--db")
        con.close()
        self.assertTrue(os.path.isfile(db))
        with mock.patch.object(sqlite3, "connect") as real_connect:
            with self.assertRaises(TypeError):
                gfs.sqlite_connect(db, 5.0, what="--db")  # a positional uri= could follow
        real_connect.assert_not_called()

    def test_real_calls_on_a_clean_folder(self):
        folder = self.make("dir", "clean")
        path = self.make("file", "clean", "a.lua")
        with gfs.open(path, encoding="utf-8", what=WHAT) as fh:
            self.assertEqual(fh.read(), "VALUE = 1\n")
        fd = gfs.os_open(path, os.O_RDONLY, what=WHAT)
        os.close(fd)
        self.assertEqual(gfs.listdir(folder, what=WHAT), ["a.lua"])
        self.assertTrue(gfs.isfile(path, what=WHAT) and gfs.exists(path, what=WHAT) and gfs.isdir(folder, what=WHAT))
        self.assertEqual(gfs.getsize(path, what=WHAT), len(b"VALUE = 1\n"))
        self.assertEqual(gfs.stat(path, what=WHAT).st_size, gfs.lstat(path, what=WHAT).st_size)
        self.assertFalse(gfs.islink(path, what=WHAT))
        self.assertTrue(gfs.lexists(path, what=WHAT))
        self.assertGreater(gfs.getmtime(path, what=WHAT), 0)
        self.assertEqual(gfs.resolved(path, what=WHAT), os.path.realpath(path))
        gfs.makedirs(os.path.join(folder, "sub"), exist_ok=True, what=WHAT)
        gfs.replace(path, os.path.join(folder, "sub", "b.lua"), what=WHAT)
        self.assertEqual(os.listdir(os.path.join(folder, "sub")), ["b.lua"])
        self.assertEqual(gfs.bundled_data("waypoint", pd.__file__, "path_deny.py", what="bundled copy")[:3], b'"""')


class Flip:
    """A path object (os.PathLike) whose __fspath__ answers `first` on its first call and `later`
    on every call after (R2 fix 2, review 2 High): an export that converts the path more than
    once, or hands this object to the real call, checks one path and uses another."""

    def __init__(self, first, later):
        self.first, self.later, self.calls = first, later, 0

    def __fspath__(self):
        self.calls += 1
        return self.first if self.calls == 1 else self.later


def fspath_type_error(value):
    try:
        os.fspath(value)
    except TypeError as exc:
        return str(exc)
    raise AssertionError(f"os.fspath took {value!r}")


class PathConvertedOnce(TempCase):
    """Every entry point converts each path argument once with os.fspath and uses that value
    for both the check and the real call (R2 fix 2): a path object that answers a clean path
    first and a denied auth.json after is asked once, and the real call receives the clean value."""

    def cases(self):
        """(label, row, first, later, invoke(path, **kw), expected recorded call) per path argument
        of every entry point: each EXPORTS row (both replace arguments, mkstemp's dir), glob's
        pattern, bundled_data's module_file and the sqlite_connect URI form."""
        other = self.make("file", "elsewhere", "other.lua")
        for i, row in enumerate(EXPORTS):
            clean = self.make(row.kind, f"clean-{i}", row.leaf)
            denied = self.make(row.kind, f"vault-{i}", "auth.json")
            if row.export == "glob":
                yield (row.label, row, os.path.join(clean, "*.lua"), denied,
                       lambda path, **kw: gfs.glob(path, **kw), row.expect(clean, other))
            elif row.export == "bundled_data":
                folder = os.path.dirname(clean)

                def invoke(path, folder=folder, leaf=os.path.basename(clean), **kw):
                    with registered(FAKE_PACKAGE, folder):
                        return gfs.bundled_data(FAKE_PACKAGE, path, leaf, **kw)
                yield (row.label + " (module_file)", row, os.path.join(folder, "mod.py"), denied, invoke,
                       row.expect(clean, other))
            else:
                yield (row.label, row, clean, denied, functools.partial(row.invoke, other=other),
                       row.expect(clean, other))
        row = Row("sqlite_connect (uri)", "sqlite_connect", (sqlite3, "connect"), "file", "w.db",
                  lambda p, other, **kw: gfs.sqlite_connect(p, uri=True, **kw),
                  lambda p, other: ((p,), {"uri": True}), sentinel, is_sentinel)
        uri = pathlib.Path(self.make("file", "clean-uri", "w.db")).as_uri() + "?mode=ro"
        denied = pathlib.Path(self.make("file", "vault-uri", "auth.json")).as_uri() + "?mode=ro"
        yield row.label, row, uri, denied, functools.partial(row.invoke, other=other), row.expect(uri, other)

    def run_case(self, row, invoke, path):
        """(result or raised exception, recorded real calls). The real call is never handed the
        path object or anything naming auth.json: that fails the test instead of running."""
        owner, attr = row.target

        def respond(real, *args, **kwargs):
            for value in (*args, *kwargs.values()):
                if isinstance(value, Flip) or (isinstance(value, (str, bytes))
                                               and "auth.json" in os.fsdecode(value)):
                    raise AssertionError(f"{row.label}: the real call was handed {value!r}")
            return row.respond(real, *args, **kwargs)
        recorder = Recorder(getattr(owner, attr), respond)
        with mock.patch.object(owner, attr, recorder):
            try:
                result = invoke(path, what=WHAT, error=RowDenied)
            except (pd.CredentialPathDenied, TypeError, ValueError) as exc:  # not the AssertionError above
                result = exc
        return result, recorder.calls

    def test_cases_cover_every_entry_point(self):
        labels = [case[0] for case in self.cases()]
        self.assertEqual({label.split(" ")[0] for label in labels}, set(TABLE_NAMES) | set(HAND_NAMES))
        for label in ("replace (source)", "replace (target)", "mkstemp", "sqlite_connect (uri)",
                      "bundled_data (module_file)", "glob", "scandir", "resolved", "makedirs"):
            self.assertIn(label, labels)

    def test_a_path_object_is_asked_once_and_the_checked_value_is_used(self):
        for label, row, first, later, invoke, expect in self.cases():
            with self.subTest(case=label):
                flip = Flip(first, later)
                result, calls = self.run_case(row, invoke, flip)
                self.assertEqual(flip.calls, 1, f"{label}: __fspath__ was called {flip.calls} times")
                self.assertNotIsInstance(result, BaseException, label)
                self.assertEqual(calls, [expect], label)
                self.assertTrue(row.check(result, first, calls), f"{label}: {result!r}")

    def test_the_later_answer_alone_is_refused(self):
        # The same path object asked for the denied answer first: refused, the real call never runs.
        for label, row, first, later, invoke, expect in self.cases():
            if label == "bundled_data (module_file)":
                continue  # module_file is matched to the package folder, not opened (ValueError below)
            with self.subTest(case=label):
                flip = Flip(later, first)
                result, calls = self.run_case(row, invoke, flip)
                self.assertIsInstance(result, RowDenied, label)
                self.assertRefusal(result, equals("auth.json"), False)
                self.assertEqual((flip.calls, calls), (1, []), label)
        flip = Flip(self.make("file", "vault-b", "auth.json"), "unused")
        folder = self.make("dir", "pkg")
        with registered(FAKE_PACKAGE, folder), mock.patch.object(pkgutil, "get_data") as real_get_data, \
                self.assertRaises(ValueError):
            gfs.bundled_data(FAKE_PACKAGE, flip, "data.json", what=WHAT)
        self.assertEqual(flip.calls, 1)
        real_get_data.assert_not_called()

    def test_a_value_that_is_not_a_path_gets_the_fspath_type_error(self):
        # Including an integer file descriptor: no export takes one (as before fix 2).
        for label, row, first, later, invoke, expect in self.cases():
            for value in (3, object(), None):
                with self.subTest(case=label, value=value):
                    result, calls = self.run_case(row, invoke, value)
                    self.assertIsInstance(result, TypeError, label)
                    self.assertEqual(str(result), fspath_type_error(value))
                    self.assertEqual(calls, [], label)


class GlobBytes(TempCase):
    def test_a_bytes_pattern_is_refused_before_any_check_or_listing(self):
        folder = self.make("dir", "scan")
        self.make("file", "scan", "a.lua")
        for pattern in (os.fsencode(os.path.join(folder, "*.lua")), Flip(os.fsencode(folder), "unused"), b"*"):
            with self.subTest(pattern=pattern):
                with mock.patch.object(gfs, "check_path") as check, mock.patch.object(gfs._glob, "glob") as real_glob, \
                        self.assertRaises(ValueError) as cm:
                    gfs.glob(pattern, what=WHAT)
                self.assertNotIsInstance(cm.exception, TypeError)
                self.assertEqual(str(cm.exception), "guarded_fs.glob takes a str pattern, not bytes")
                check.assert_not_called()
                real_glob.assert_not_called()
        self.assertEqual(gfs.glob(os.path.join(folder, "*.lua"), what=WHAT), [os.path.join(folder, "a.lua")])


class BytesPaths(TempCase):
    """R2a fix 1 (review 1): a bytes path is checked and passed on as bytes, with no str mixed into
    it. The EXPORTS rows run with bytes paths, except glob (str pattern only, GlobBytes) and
    bundled_data (its row builds str folders; BundledData has the bytes module_file cases).
    mkstemp's row takes bytes prefix and suffix here (a mix is a TypeError, Mkstemp); its clean
    bytes call is in Mkstemp (the row's TempPath matches a str name)."""

    ROWS = tuple(row._replace(invoke=lambda p, other, **kw: gfs.mkstemp(p, prefix=b".x.", suffix=b".tmp", **kw))
                 if row.export == "mkstemp" else row
                 for row in EXPORTS if row.export not in ("glob", "bundled_data"))
    run_row = ExportTable.run_row
    assertRefusedFirst = ExportTable.assertRefusedFirst

    def other(self):
        return os.fsencode(self.make("file", "elsewhere", "other.lua"))

    def test_denied_bytes_names_are_refused_before_the_real_call(self):
        other = self.other()
        for row in self.ROWS:
            for path, rule in ((self.p(".codex", row.leaf), equals(".codex")),
                               (self.p("my_TOKENS", row.leaf), contains("token"))):
                with self.subTest(row=row.label, path=os.path.relpath(path, self.base)):
                    self.assertRefusedFirst(row, os.fsencode(path), other, rule, False)

    def test_a_bytes_name_linked_into_a_denied_folder_is_refused_before_the_real_call(self):
        other = self.other()
        for row in self.ROWS:
            with self.subTest(row=row.label):
                require_symlinks(self)
                self.make(row.kind, "Secrets", row.leaf)
                link = self.p("plain")
                if not os.path.lexists(link):
                    os.symlink(self.p("Secrets"), link, target_is_directory=True)
                self.assertRefusedFirst(row, os.fsencode(os.path.join(link, row.leaf)), other,
                                        contains("secret"), True)

    def test_a_clean_bytes_path_passes_through_unchanged(self):
        other = self.other()
        for row in self.ROWS:
            if row.export == "mkstemp":
                continue
            with self.subTest(row=row.label):
                path = os.fsencode(self.make(row.kind, "clean", row.leaf))
                result, calls = self.run_row(row, path, other)
                self.assertNotIsInstance(result, BaseException, row.label)
                self.assertEqual(calls, [row.expect(path, other)], row.label)  # bytes in, bytes out (b"x" != "x")

    def test_real_bytes_calls(self):
        folder = os.fsencode(self.make("dir", "clean"))
        path = os.fsencode(self.make("file", "clean", "a.lua"))
        self.assertEqual(gfs.listdir(folder, what=WHAT), [b"a.lua"])
        self.assertEqual(gfs.resolved(path, what=WHAT), os.path.realpath(path))
        gfs.makedirs(os.path.join(folder, b"sub"), exist_ok=True, what=WHAT)
        gfs.replace(path, os.path.join(folder, b"sub", b"b.lua"), what=WHAT)
        self.assertEqual(os.listdir(os.path.join(folder, b"sub")), [b"b.lua"])
        with gfs.open(os.path.join(folder, b"sub", b"b.lua"), "rb", what=WHAT) as fh:
            self.assertEqual(fh.read(), b"VALUE = 1\n")
        con = gfs.sqlite_connect(os.path.join(folder, b"w.db"), what="--db")
        con.close()
        self.assertTrue(os.path.isfile(os.path.join(folder, b"w.db")))


class Mkstemp(TempCase):
    def test_new_private_file_in_the_folder(self):
        folder = self.make("dir", "out")
        fd, path = gfs.mkstemp(folder, prefix=".2026-12-03.", suffix=".tmp", what="--out")
        os.close(fd)
        self.assertTrue(os.path.isabs(path))
        self.assertEqual(os.path.dirname(path), os.path.abspath(folder))
        self.assertTrue(os.path.basename(path).startswith(".2026-12-03.") and path.endswith(".tmp"))
        self.assertEqual(os.path.getsize(path), 0)
        if os.name != "nt":
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_bounded_attempts_like_make_temp_file(self):
        from waypoint import raid_readiness
        self.assertEqual(gfs.TEMP_NAME_ATTEMPTS, raid_readiness.TEMP_NAME_ATTEMPTS)
        self.assertEqual(gfs.TEMP_OPEN_FLAGS, raid_readiness.TEMP_OPEN_FLAGS)
        folder = self.make("dir", "out")
        taken = mock.Mock(side_effect=FileExistsError(17, "File exists"))
        with mock.patch.object(os, "open", taken), self.assertRaises(FileExistsError) as cm:
            gfs.mkstemp(folder, what="--out")
        self.assertEqual(taken.call_count, gfs.TEMP_NAME_ATTEMPTS)
        self.assertIn(str(gfs.TEMP_NAME_ATTEMPTS), str(cm.exception))
        # As make_temp_file: a PermissionError is raised at once, except on Windows while the folder
        # exists and os.access calls it writable (retried, then the bound ends it).
        other = mock.Mock(side_effect=PermissionError(13, "Permission denied"))
        expected = FileExistsError if os.name == "nt" else PermissionError
        with mock.patch.object(os, "open", other), self.assertRaises(expected):
            gfs.mkstemp(folder, what="--out")
        self.assertEqual(other.call_count, gfs.TEMP_NAME_ATTEMPTS if os.name == "nt" else 1)

    def test_a_denied_name_in_prefix_or_suffix_is_refused_before_opening(self):
        folder = self.make("dir", "out")
        with mock.patch.object(os, "open") as real_open:
            for kw in ({"prefix": "token."}, {"suffix": ".secret"}, {"prefix": ".codex" + os.sep}):
                with self.subTest(kw=kw), self.assertRaises(pd.CredentialPathDenied):
                    gfs.mkstemp(folder, what="--out", **kw)
        real_open.assert_not_called()

    # R2a fix 1 (review 1 Medium): tempfile.mkstemp's type rule. dir, prefix and suffix are all str
    # or all bytes; a bytes dir with the default prefix and suffix gives a bytes path.

    def test_a_bytes_dir_gives_a_bytes_path_in_it(self):
        folder = os.fsencode(self.make("dir", "out"))
        for kw in ({}, {"prefix": b".2026-12-03.", "suffix": b".tmp"}):
            with self.subTest(**{k: v.decode() for k, v in kw.items()}):
                fd, path = gfs.mkstemp(folder, what="--out", **kw)
                os.close(fd)
                self.assertIsInstance(path, bytes)
                self.assertTrue(os.path.isabs(path))
                self.assertEqual(os.path.dirname(path), os.path.abspath(folder))
                name = os.path.basename(path)
                self.assertTrue(name.startswith(kw.get("prefix", b"")) and name.endswith(kw.get("suffix", b"")))
                self.assertEqual(os.path.getsize(path), 0)
                if os.name != "nt":
                    self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_the_checked_name_is_the_opened_name(self):
        for folder, kw in ((self.make("dir", "out"), {"prefix": ".x."}),
                           (os.fsencode(self.make("dir", "out")), {"suffix": b".tmp"})):
            with self.subTest(type=type(folder).__name__):
                check = mock.Mock(wraps=pd.check_path)
                real_open = Recorder(os.open, lambda real, *a, **k: real(*a, **k))
                with mock.patch.object(gfs, "check_path", check), mock.patch.object(os, "open", real_open):
                    fd, path = gfs.mkstemp(folder, what="--out", **kw)
                os.close(fd)
                opened = real_open.calls[0][0][0]
                self.assertIs(check.call_args_list[-1].args[0], opened)
                self.assertIs(opened, path)
                self.assertIsInstance(opened, type(folder))

    def test_mixed_str_and_bytes_are_refused_before_any_check_or_io(self):
        folder = self.make("dir", "out")
        for dir_, kw in ((os.fsencode(folder), {"prefix": "x."}), (os.fsencode(folder), {"suffix": ".tmp"}),
                         (folder, {"prefix": b"x."}), (folder, {"suffix": b".tmp"}),
                         (os.fsencode(folder), {"prefix": b"x.", "suffix": ".tmp"}),
                         (pathlib.Path(folder), {"prefix": b"x."})):
            with self.subTest(dir=type(dir_).__name__, kw=kw):
                with mock.patch.object(gfs, "check_path") as check, mock.patch.object(os, "open") as real_open, \
                        mock.patch.object(os.path, "realpath") as realpath, self.assertRaises(TypeError) as cm:
                    gfs.mkstemp(dir_, what="--out", **kw)
                self.assertIn("all str or all bytes", str(cm.exception))
                check.assert_not_called()
                real_open.assert_not_called()
                realpath.assert_not_called()
        self.assertEqual(os.listdir(folder), [])

    def test_a_bytes_dir_linked_into_a_denied_folder_is_refused(self):
        require_symlinks(self)
        secrets = self.make("dir", "Secrets")
        link = self.p("plain")
        os.symlink(secrets, link, target_is_directory=True)
        with mock.patch.object(os, "open") as real_open:
            for kw in ({}, {"prefix": b"x.", "suffix": b".tmp"}):
                with self.subTest(kw=kw), self.assertRaises(pd.CredentialPathDenied) as cm:
                    gfs.mkstemp(os.fsencode(link), what="--out", **kw)
                self.assertRefusal(cm.exception, contains("secret"), True, what="--out")
        real_open.assert_not_called()
        self.assertEqual(os.listdir(secrets), [])


class BundledData(TempCase):
    """bundled_data checks the path pkgutil.get_data reads: <imported package's folder>/<name>.
    The package must already be imported (get_data would otherwise find and import it, reading
    and writing caches on the way), and module_file must be in its folder."""

    def test_a_package_that_is_not_imported_is_refused_before_get_data(self):
        folder = self.make("dir", "pkg")
        sys.modules.pop("guarded_fs_not_imported", None)
        with mock.patch.object(pkgutil, "get_data") as real_get_data, \
                mock.patch.object(importlib.util, "find_spec") as find_spec:
            with self.assertRaises(ImportError):
                gfs.bundled_data("guarded_fs_not_imported", os.path.join(folder, "mod.py"), "data.json", what=WHAT)
            with registered(FAKE_PACKAGE, folder) as package:
                del package.__file__  # a namespace package: no folder to check
                with self.assertRaises(ImportError):
                    gfs.bundled_data(FAKE_PACKAGE, os.path.join(folder, "mod.py"), "data.json", what=WHAT)
        real_get_data.assert_not_called()
        find_spec.assert_not_called()

    def test_the_package_folder_is_the_one_checked(self):
        clean = self.make("dir", "clean")
        with mock.patch.object(pkgutil, "get_data") as real_get_data:
            # The package was imported from a denied folder; module_file names a clean one.
            with registered(FAKE_PACKAGE, self.p("ok", ".codex")), \
                    self.assertRaises(pd.CredentialPathDenied) as cm:
                gfs.bundled_data(FAKE_PACKAGE, os.path.join(clean, "mod.py"), "data.json", what=WHAT)
            self.assertRefusal(cm.exception, equals(".codex"), False)
            # A clean package folder that is not module_file's folder: get_data would read elsewhere.
            with registered(FAKE_PACKAGE, self.make("dir", "other")), self.assertRaises(ValueError):
                gfs.bundled_data(FAKE_PACKAGE, os.path.join(clean, "mod.py"), "data.json", what=WHAT)
            # A resource in a sub-folder is checked as get_data joins it.
            with registered(FAKE_PACKAGE, clean), self.assertRaises(pd.CredentialPathDenied) as cm:
                gfs.bundled_data(FAKE_PACKAGE, os.path.join(clean, "mod.py"), "my_tokens/data.json", what=WHAT)
            self.assertRefusal(cm.exception, contains("token"), False)
        real_get_data.assert_not_called()

    def test_a_bytes_module_file_is_matched_to_the_folder(self):
        # R2a fix 1 (review 1 Low): the folders are compared as str (os.fsdecode of the bytes).
        folder = self.make("dir", "pkg")
        with registered(FAKE_PACKAGE, folder), \
                mock.patch.object(pkgutil, "get_data", return_value=b"DATA") as real_get_data:
            self.assertEqual(gfs.bundled_data(FAKE_PACKAGE, os.fsencode(os.path.join(folder, "mod.py")), "data.json",
                                              what=WHAT), b"DATA")
            real_get_data.assert_called_once_with(FAKE_PACKAGE, "data.json")
            real_get_data.reset_mock()
            with self.assertRaises(ValueError):  # a bytes module_file elsewhere: still refused
                gfs.bundled_data(FAKE_PACKAGE, os.fsencode(self.p("other", "mod.py")), "data.json", what=WHAT)
            real_get_data.assert_not_called()
        self.assertEqual(gfs.bundled_data("waypoint", os.fsencode(pd.__file__), "path_deny.py", what="bundled copy")[:3],
                         b'"""')


class FakeEntry:
    """An os.DirEntry stand-in that records every method call (the file-system touches)."""

    def __init__(self, folder, name, calls):
        self.name, self.path, self._calls = name, os.path.join(folder, name), calls

    def _touch(self, method):
        self._calls.append((self.name, method))
        return method

    def stat(self, *, follow_symlinks=True):
        return self._touch("stat")

    def is_file(self, *, follow_symlinks=True):
        return self._touch("is_file")

    def is_dir(self, *, follow_symlinks=True):
        return self._touch("is_dir")

    def is_symlink(self):
        return self._touch("is_symlink")

    def inode(self):
        return self._touch("inode")


METHODS = ("stat", "is_file", "is_dir", "is_symlink", "inode")


class Scans(TempCase):
    """scandir and glob children: a denied child is refused, or reported as a DeniedEntry, and is
    never statted or opened."""

    def setUp(self):
        super().setUp()
        self.folder = self.make("dir", "scan")
        self.make("file", "scan", "ok.lua")
        self.make("dir", "scan", "Realm")
        self.make("dir", "scan", ".codex")
        self.make("dir", "scan", "my_tokens")
        self.make("file", "scan", "Config.wtf")
        self.make("file", "scan", "token.lua")
        self.denied = {".codex": (equals(".codex"), False), "my_tokens": (contains("token"), False),
                       "Config.wtf": (equals("config.wtf"), False), "token.lua": (contains("token"), False)}
        self.clean = ["Realm", "ok.lua"]
        self.make("file", "Secrets", "x.lua")
        self.make("dir", "Secrets", "inner")

    def add_links(self):
        require_symlinks(self)
        os.symlink(self.p("Secrets", "x.lua"), os.path.join(self.folder, "linked.lua"))
        os.symlink(self.p("Secrets", "inner"), os.path.join(self.folder, "Char"), target_is_directory=True)
        self.denied.update({"linked.lua": (contains("secret"), True), "Char": (contains("secret"), True)})

    @contextlib.contextmanager
    def fake_scandir(self):
        calls, scans = [], []

        def fake(path):
            scan = FakeScan(FakeEntry(path, name, calls) for name in sorted(os.listdir(path)))
            scans.append(scan)
            return scan
        with mock.patch.object(os, "scandir", fake):
            yield calls, scans

    def test_scandir_refuses_a_denied_child_on_stat_and_is(self):
        for links in (False, True):
            with self.subTest(links=links):
                if links:
                    self.add_links()
                with self.fake_scandir() as (calls, scans), gfs.scandir(self.folder, what="--input") as scan:
                    entries = {e.name: e for e in scan}
                self.assertTrue(scans[0].closed)
                self.assertEqual(sorted(entries), sorted(self.clean + list(self.denied)))
                for name, (rule, resolved) in self.denied.items():
                    entry = entries[name]
                    self.assertEqual(entry.path, os.path.join(self.folder, name))
                    for method in METHODS:
                        with self.assertRaises(pd.CredentialPathDenied) as cm:
                            getattr(entry, method)()
                        self.assertRefusal(cm.exception, rule, resolved)
                for name in self.clean:
                    for method in METHODS:
                        self.assertEqual(getattr(entries[name], method)(), method)
                self.assertEqual(sorted({n for n, _ in calls}), sorted(self.clean))  # denied: never touched

    def test_scandir_reports_denied_entries_and_carries_on(self):
        for links in (False, True):
            with self.subTest(links=links):
                if links:
                    self.add_links()
                denied = []
                with self.fake_scandir() as (calls, scans):
                    entries = list(gfs.scandir(self.folder, what="--input", denied_entries=denied))
                self.assertEqual(sorted(e.name for e in entries), sorted(self.clean))
                self.assertEqual(sorted(denied), sorted(gfs.DeniedEntry(name, rule, resolved)
                                                        for name, (rule, resolved) in self.denied.items()))
                for d in denied:
                    self.assertEqual(d.reason, "CREDENTIAL_PATH_DENIED")
                    self.assertNotIn(self.base, repr(d))
                self.assertEqual(calls, [])  # nothing was statted while scanning
                for entry in entries:
                    entry.is_dir()
                self.assertEqual(sorted(n for n, _ in calls), sorted(self.clean))

    def test_a_bytes_folder(self):
        # R2a fix 1: os.scandir's children are bytes (GuardedEntry keeps them, as os.DirEntry has them);
        # a DeniedEntry's name is os.fsdecode of the listed name, a str like glob's.
        self.add_links()
        folder = os.fsencode(self.folder)
        denied = []
        with gfs.scandir(folder, what="--input", denied_entries=denied) as scan:
            entries = {e.name: e for e in scan}
        self.assertEqual(sorted(entries), sorted(os.fsencode(n) for n in self.clean))
        self.assertEqual(sorted(denied), sorted(gfs.DeniedEntry(name, rule, resolved)
                                                for name, (rule, resolved) in self.denied.items()))
        self.assertTrue(all(isinstance(d.name, str) for d in denied))
        self.assertEqual(entries[b"ok.lua"].path, os.path.join(folder, b"ok.lua"))
        self.assertEqual(entries[b"ok.lua"].stat().st_size, len(b"VALUE = 1\n"))
        with gfs.scandir(folder, what="--input") as scan:
            entries = {e.name: e for e in scan}
        for name, (rule, resolved) in self.denied.items():
            with self.subTest(name=name), self.assertRaises(pd.CredentialPathDenied) as cm:
                entries[os.fsencode(name)].stat()
            self.assertRefusal(cm.exception, rule, resolved)

    def test_scandir_real_entries(self):
        with gfs.scandir(self.folder, what="--input", denied_entries=[]) as scan:
            entries = {e.name: e for e in scan}
        self.assertEqual(sorted(entries), sorted(self.clean))
        self.assertTrue(entries["Realm"].is_dir() and entries["ok.lua"].is_file())
        self.assertFalse(entries["ok.lua"].is_symlink())
        self.assertEqual(entries["ok.lua"].stat().st_size, len(b"VALUE = 1\n"))
        self.assertEqual(os.fspath(entries["ok.lua"]), os.path.join(self.folder, "ok.lua"))
        with gfs.open(entries["ok.lua"], "rb", what="--input") as fh:
            self.assertEqual(fh.read(), b"VALUE = 1\n")
        entries["ok.lua"].inode()

    def test_scandir_of_a_denied_folder_lists_nothing(self):
        with mock.patch.object(os, "scandir") as real_scandir:
            with self.assertRaises(pd.CredentialPathDenied):
                gfs.scandir(self.p("scan", "my_tokens"), what="--input", denied_entries=[])
        real_scandir.assert_not_called()

    @contextlib.contextmanager
    def no_child_touch(self):
        """Record any stat/lstat/open of a denied child that path_deny itself did not make."""
        touched = []
        denied = {os.path.normcase(os.path.join(self.folder, n)) for n in self.denied}

        def guard(real):
            def call(path, *args, **kwargs):
                frame = sys._getframe(1)
                ours = False
                while frame is not None:
                    if frame.f_globals.get("__name__") == pd.__name__:
                        ours = True
                        break
                    frame = frame.f_back
                if not ours and isinstance(path, (str, bytes, os.PathLike)) \
                        and os.path.normcase(os.fsdecode(os.fspath(path))) in denied:
                    touched.append((real.__name__, path))
                return real(path, *args, **kwargs)
            return call
        with contextlib.ExitStack() as stack:
            for owner, attr in ((os, "stat"), (os, "lstat"), (os, "open"), (builtins, "open")):
                stack.enter_context(mock.patch.object(owner, attr, guard(getattr(owner, attr))))
            yield touched

    def test_glob_refuses_or_reports_a_denied_match_never_touching_it(self):
        for links in (False, True):
            with self.subTest(links=links):
                if links:
                    self.add_links()
                pattern = os.path.join(self.folder, "*.lua")
                with self.no_child_touch() as touched, self.assertRaises(pd.CredentialPathDenied) as cm:
                    gfs.glob(pattern, what="--input")
                self.assertEqual(touched, [])
                self.assertNotIn(self.base, str(cm.exception))
                denied = []
                with self.no_child_touch() as touched:
                    got = gfs.glob(pattern, what="--input", denied_entries=denied)
                self.assertEqual(touched, [])
                self.assertEqual(got, [os.path.join(self.folder, "ok.lua")])
                expect = [gfs.DeniedEntry(n, r, res) for n, (r, res) in self.denied.items() if n.endswith(".lua")]
                self.assertEqual(sorted(denied), sorted(expect))

    def test_glob_checks_the_folder_and_a_plain_name_before_globbing(self):
        with mock.patch.object(gfs._glob, "glob") as real_glob:
            for pattern in (self.p("scan", "my_tokens", "*.lua"), self.p("scan", "token.lua"),
                            self.p("scan", ".codex", "*")):
                with self.subTest(pattern=pattern), self.assertRaises(pd.CredentialPathDenied):
                    gfs.glob(pattern, what="--input", denied_entries=[])
        real_glob.assert_not_called()

    def test_glob_takes_wildcards_in_the_last_component_only(self):
        with mock.patch.object(gfs._glob, "glob") as real_glob:
            for pattern in (self.p("*", "x.lua"), self.p("scan", "**", "*.lua"), self.p("scan", "**"),
                            self.p("scan", "[ab]", "x.lua"), self.p("scan") + os.sep):
                with self.subTest(pattern=pattern), self.assertRaises(ValueError):
                    gfs.glob(pattern, what="--input")
            with self.assertRaises(TypeError):
                gfs.glob(self.p("scan", "*.lua"), what="--input", recursive=True)
        real_glob.assert_not_called()


class ExitsTwo(TempCase):
    PREFIX = "daily_snapshot: FAILED, nothing written"

    def cli(self):
        @gfs.exits_2_on_denial(self.PREFIX)
        def main(argv=None):
            """The CLI."""
            with gfs.open(argv[0], "rb", what="--input") as fh:
                fh.read()
            return 0
        return main

    def run_cli(self, main, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_a_refusal_is_one_line_and_exit_2_without_the_path(self):
        main = self.cli()
        path = self.p("PrivateUserX", ".codex", "SecretName", "a.lua")
        code, out, err = self.run_cli(main, [path])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(err, f"{self.PREFIX}: refusing --input: CREDENTIAL_PATH_DENIED: "
                              f"{equals('.codex')}\n")
        for bit in (self.base, "PrivateUserX", "SecretName", "a.lua"):
            self.assertNotIn(bit, err)

    @needs_symlinks
    def test_a_resolved_refusal_says_so(self):
        main = self.cli()
        target = self.make("file", "tokens", "a.lua")
        os.symlink(target, self.p("plain.lua"))
        code, out, err = self.run_cli(main, [self.p("plain.lua")])
        self.assertEqual(code, 2)
        self.assertEqual(err, f"{self.PREFIX}: refusing --input: CREDENTIAL_PATH_DENIED: {contains('token')} "
                              "(in the resolved full path)\n")
        self.assertNotIn(self.base, err)

    def test_a_subclass_message_is_rebuilt_without_the_path(self):
        class Leaky(pd.CredentialPathDenied):
            def __str__(self):
                return "leaked " + LEAK
        LEAK = self.p("LeakyPathPart")

        @gfs.exits_2_on_denial("x")
        def main(argv=None):
            raise Leaky("--out", equals("auth.json"))
        code, _, err = self.run_cli(main, None)
        self.assertEqual(code, 2)
        self.assertEqual(err, f"x: refusing --out: CREDENTIAL_PATH_DENIED: {equals('auth.json')}\n")

    def test_everything_else_passes_through(self):
        main = self.cli()
        path = self.make("file", "clean", "a.lua")
        self.assertEqual(self.run_cli(main, [path]), (0, "", ""))
        self.assertEqual(main.__name__, "main")
        self.assertEqual(main.__doc__, "The CLI.")
        self.assertTrue(callable(main.__wrapped__))
        with self.assertRaises(FileNotFoundError):
            main([self.p("clean", "missing.lua")])

        @gfs.exits_2_on_denial("x")
        def usage(argv=None):
            raise SystemExit(2)
        with self.assertRaises(SystemExit):
            usage()

        @gfs.exits_2_on_denial("x")
        def value_error(argv=None):
            raise ValueError("not a refusal")
        with self.assertRaises(ValueError):
            value_error()

    def test_the_prefix_is_required(self):
        with self.assertRaises(TypeError):
            gfs.exits_2_on_denial()  # noqa
        for bad in ("", None, 3):
            with self.subTest(prefix=bad), self.assertRaises((TypeError, ValueError)):
                gfs.exits_2_on_denial(bad)
        with self.assertRaises(TypeError):
            @gfs.exits_2_on_denial  # bare, without the prefix
            def main(argv=None):
                return 0


class OpenerPositional(TempCase):
    """opener (builtins.open's 8th parameter) makes the real open use whatever descriptor it returns,
    so the guarded open refuses it by keyword and by position, with the same TypeError (R2a)."""

    def real_params(self):
        return list(inspect.signature(builtins.open).parameters.values())

    def test_opener_is_the_eighth_parameter_and_redirects_the_real_open(self):
        params = self.real_params()
        self.assertEqual([p.name for p in params].index("opener"), 7)
        self.assertIs(params[7].kind, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        path = self.make("file", "clean", "a.lua")
        other = self.p("clean", "b.lua")
        with builtins.open(other, "wb") as fh:
            fh.write(b"OTHER\n")
        with builtins.open(path, "rb", -1, None, None, None, True, lambda p, flags: os.open(other, flags)) as fh:
            self.assertEqual(fh.read(), b"OTHER\n")  # the real open read the opener's file, not path

    def test_a_positional_opener_gets_the_keyword_refusal(self):
        path = self.make("file", "clean", "a.lua")
        before = ["rb"] + [p.default for p in self.real_params()[2:7]]  # mode .. closefd, as the real call takes them
        opener = lambda p, flags: os.open(p, flags)  # noqa: E731
        with mock.patch.object(builtins, "open") as real_open:
            with self.assertRaises(TypeError) as by_keyword:
                gfs.open(path, *before, what=WHAT, opener=opener)
            for value in (opener, None):
                with self.subTest(opener=value):
                    with self.assertRaises(TypeError) as by_position:
                        gfs.open(path, *before, value, what=WHAT)
                    self.assertEqual(str(by_position.exception), str(by_keyword.exception))
        real_open.assert_not_called()
        with gfs.open(path, *before, what=WHAT) as fh:  # up to closefd still passes through
            self.assertEqual(fh.read(), b"VALUE = 1\n")

    def test_no_other_table_function_takes_a_redirect_by_position(self):
        for name, (owner, attr) in gfs.TABLE.items():
            if name in ("open", "sqlite_connect"):  # above; sqlite_connect takes its options as keywords only
                continue
            with self.subTest(export=name):
                try:
                    params = inspect.signature(getattr(owner, attr)).parameters.values()
                except ValueError:
                    self.skipTest(f"{owner.__name__}.{attr} has no signature on this interpreter")
                for param in params:
                    if param.name in ("dir_fd", "opener"):
                        self.assertIs(param.kind, inspect.Parameter.KEYWORD_ONLY, f"{name}: {param.name}")


def code_loading(source, filename="<source>"):
    """[(line, what)] for every way source could load or run code: a name, attribute or literal
    exec, eval, compile or __import__, and any import of importlib, runpy or zipimport."""
    names = {"exec", "eval", "compile", "__import__"}
    modules = ("importlib", "runpy", "zipimport")
    found = []
    for node in ast.walk(ast.parse(source, filename)):
        if isinstance(node, ast.Name) and node.id in names | set(modules):
            found.append((node.lineno, node.id))
        elif isinstance(node, ast.Attribute) and node.attr in names | set(modules):
            found.append((node.lineno, node.attr))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in names | set(modules):
            found.append((node.lineno, repr(node.value)))
        elif isinstance(node, ast.Import):
            found += [(node.lineno, a.name) for a in node.names if a.name.split(".")[0] in modules]
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] in modules:
                found.append((node.lineno, node.module))
            found += [(node.lineno, a.name) for a in node.names if a.name in names | set(modules)]
    return sorted(found)


class NoCodeLoading(unittest.TestCase):
    """guarded_fs loads no code (R2a: load_source dropped, Fable re-plan, Lead 23:21 CT)."""

    def test_the_module_has_no_exec_compile_import_or_importlib(self):
        with builtins.open(gfs.__file__, "rb") as fh:
            self.assertEqual(code_loading(fh.read(), gfs.__file__), [])
        self.assertFalse(hasattr(gfs, "load_source"))
        self.assertNotIn("load_source", gfs.__all__)

    def test_the_check_finds_each_form(self):
        source = ("import importlib.util\nfrom importlib import machinery\nimport runpy as r\nexec('x')\n"
                  "eval('1')\ncompile('1', 'f', 'single')\n__import__('os')\nimport builtins\n"
                  "getattr(builtins, 'exec')\nbuiltins.compile\nfrom zipimport import zipimporter\n"
                  "x = importlib\n")
        self.assertEqual([line for line, _ in code_loading(source)], [1, 2, 3, 4, 5, 6, 7, 9, 10, 11, 12])
        self.assertEqual(code_loading("import os\nos.open\nprint('exec is a word')\n"), [])


SIDES = ("-journal", "-wal", "-shm")
PREFIXES = ("file:", "FILE:", "File:", "fILE:")


def compile_options():
    con = sqlite3.connect(":memory:")  # no file
    try:
        return {row[0] for row in con.execute("pragma compile_options")}
    finally:
        con.close()


def open_files_under(folder):
    """Linux: the basenames of the files this process holds open under folder (/proc/self/fd)."""
    names = []
    for fd in os.listdir("/proc/self/fd"):
        with contextlib.suppress(OSError):
            target = os.readlink(os.path.join("/proc/self/fd", fd))
            if os.path.dirname(target) == os.path.realpath(folder):
                names.append(os.path.basename(target))
    return sorted(set(names))


class SqliteCase(TempCase):
    def chdir_base(self):
        old = os.getcwd()
        os.chdir(self.base)
        self.addCleanup(os.chdir, old)

    def connect_refused(self, database, **kwargs):
        """(result or raised exception, recorded sqlite3.connect calls) with the real connect replaced."""
        recorder = Recorder(sqlite3.connect, sentinel)
        with mock.patch.object(sqlite3, "connect", recorder):
            try:
                result = gfs.sqlite_connect(database, what="--db", error=RowDenied, **kwargs)
            except (pd.CredentialPathDenied, ValueError) as exc:
                result = exc
        return result, recorder.calls

    def wal_database(self, *parts):
        db = self.p(*parts)
        os.makedirs(os.path.dirname(db), exist_ok=True)
        con = sqlite3.connect(db, isolation_level=None)
        try:
            con.execute("pragma journal_mode=wal")
            con.execute("create table t(x)")
            con.execute("insert into t values (1)")
        finally:
            con.close()
        return db


class SqliteObserved(SqliteCase):
    """The real sqlite3 of this interpreter, in this test's temp folder only. Seen on Linux on
    2026-12-03 (python3 3.13.5 with SQLite 3.46.1 built with USE_URI; python3.12 3.12.15 with
    SQLite 3.53.1 without it; NOTES of KGD-rails-guarded-fs-core): only a lowercase 'file:' name is a
    URI, under uri=False only on a USE_URI build; a write in rollback mode creates <db>-journal;
    WAL mode creates <db>-wal and <db>-shm, a mode=ro reader opens them and creates them when
    they are missing; a side file that is a link fails to open (OperationalError, its target
    unchanged); for a database that is a link, the side files go beside its resolved target."""

    def observed_uri(self):
        """{(prefix, uri): SQLite opened '<prefix>s<i>/p.db?mode=rwc' as a URI (it made s<i>/p.db)}."""
        self.chdir_base()
        seen = {}
        for i, key in enumerate((prefix, uri) for prefix in PREFIXES for uri in (True, False)):
            os.mkdir(f"s{i}")
            with contextlib.suppress(sqlite3.OperationalError):  # read literally: no folder '<prefix>s<i>'
                con = sqlite3.connect(f"{key[0]}s{i}/p.db?mode=rwc", uri=key[1])
                try:
                    con.execute("create table t(x)")
                finally:
                    con.close()
            seen[key] = os.path.isfile(os.path.join(f"s{i}", "p.db"))
        return seen

    def test_only_a_lowercase_file_prefix_is_a_uri(self):
        use_uri = bool({"USE_URI", "USE_URI=1"} & compile_options())
        expected = {(prefix, uri): prefix == "file:" and (uri or use_uri) for prefix in PREFIXES for uri in (True, False)}
        self.assertEqual(self.observed_uri(), expected)

    def test_the_guard_reads_each_prefix_as_sqlite_does(self):
        seen = self.observed_uri()  # cwd is the temp folder now: the names below are relative to it
        for (prefix, uri), sqlite_uri in seen.items():
            uri_only = f"{prefix}a%75th.json"  # as a URI: auth.json; as a literal name: clean
            literal_only = f"{prefix}x#/auth.json"  # as a literal name: .../auth.json; as a URI: x
            with self.subTest(prefix=prefix, uri=uri):
                refused = {name: isinstance(self.connect_refused(name, uri=uri)[0], RowDenied)
                           for name in (uri_only, literal_only)}
                self.assertTrue(refused[uri_only] if sqlite_uri else refused[literal_only])
                # The guard does not depend on the build: file: under uri=False is read both ways.
                if prefix == "file:":
                    expected = (True, False) if uri else (True, True)
                else:
                    expected = (False, True)  # a literal name only
                self.assertEqual((refused[uri_only], refused[literal_only]), expected)

    def test_a_write_in_rollback_mode_creates_the_journal(self):
        db = self.p("db", "w.db")
        os.makedirs(os.path.dirname(db))
        con = sqlite3.connect(db, isolation_level=None)
        try:
            con.execute("create table t(x)")
            con.execute("begin immediate")
            con.execute("insert into t values (1)")
            self.assertEqual(sorted(os.listdir(self.p("db"))), ["w.db", "w.db-journal"])
            con.execute("commit")
        finally:
            con.close()
        self.assertEqual(os.listdir(self.p("db")), ["w.db"])

    def test_wal_mode_creates_wal_and_shm_also_for_a_read_only_reader(self):
        db = self.p("db", "w.db")
        os.makedirs(os.path.dirname(db))
        con = sqlite3.connect(db, isolation_level=None)
        try:
            con.execute("pragma journal_mode=wal")
            con.execute("create table t(x)")
            self.assertEqual(sorted(os.listdir(self.p("db"))), ["w.db", "w.db-shm", "w.db-wal"])
        finally:
            con.close()
        self.assertEqual(os.listdir(self.p("db")), ["w.db"])
        con = sqlite3.connect(pathlib.Path(db).as_uri() + "?mode=ro", uri=True)
        try:
            self.assertEqual(con.execute("select count(*) from t").fetchone(), (0,))
            made = sorted(os.listdir(self.p("db")))
        finally:
            con.close()
        if os.name == "nt":  # not observed on Windows when written: the side files made are checked ones
            self.assertLessEqual(set(made), {"w.db", "w.db-shm", "w.db-wal"})
        else:
            self.assertEqual(made, ["w.db", "w.db-shm", "w.db-wal"])

    @unittest.skipUnless(os.path.isdir("/proc/self/fd"), "lists open files through /proc/self/fd (Linux only)")
    def test_a_read_only_reader_opens_existing_wal_and_shm(self):
        db = self.p("db", "w.db")
        os.makedirs(os.path.dirname(db))
        # Another process holds the database open in WAL mode, so -wal and -shm exist.
        code = ("import sqlite3, sys\nc = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
                "c.execute('pragma journal_mode=wal')\nc.execute('create table t(x)')\n"
                "c.execute('insert into t values (1)')\nprint('ready', flush=True)\nsys.stdin.read()\nc.close()\n")
        writer = subprocess.Popen([sys.executable, "-I", "-B", "-c", code, db], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True)
        self.addCleanup(writer.wait, 30)
        self.addCleanup(writer.stdin.close)
        self.addCleanup(writer.stdout.close)
        self.assertEqual(writer.stdout.readline(), "ready\n")
        self.assertEqual(sorted(os.listdir(self.p("db"))), ["w.db", "w.db-shm", "w.db-wal"])
        self.assertEqual(open_files_under(self.p("db")), [])
        con = sqlite3.connect(pathlib.Path(db).as_uri() + "?mode=ro", uri=True)
        try:
            self.assertEqual(con.execute("select count(*) from t").fetchone(), (1,))
            self.assertEqual(open_files_under(self.p("db")), ["w.db", "w.db-shm", "w.db-wal"])
        finally:
            con.close()

    def test_side_file_links_and_a_linked_database(self):
        require_symlinks(self)
        # A side file that is a link to a clean file: POSIX SQLite refuses to open it.
        outcomes = {}
        for side in SIDES:
            folder = f"db{side}"
            target = self.make("file", f"else{side}", "plain")
            if side == "-journal":
                db = self.p(folder, "w.db")
                os.makedirs(os.path.dirname(db))
                con = sqlite3.connect(db)
                con.execute("create table t(x)")
                con.commit()
                con.close()
                sql = "insert into t values (2)"
            else:
                db, sql = self.wal_database(folder, "w.db"), "select count(*) from t"
            os.symlink(target, db + side)
            try:
                con = sqlite3.connect(db, isolation_level=None)
                try:
                    con.execute(sql).fetchall()
                finally:
                    con.close()
                outcome = "opened"
            except sqlite3.OperationalError:
                outcome = "refused"
            with builtins.open(target, "rb") as fh:
                outcomes[side] = (outcome, fh.read() == b"VALUE = 1\n")
        if os.name == "nt":  # not observed on Windows when written; the guard checks the side files either way
            self.assertLessEqual({o for o, _ in outcomes.values()}, {"opened", "refused"})
        else:
            self.assertEqual(outcomes, {side: ("refused", True) for side in SIDES})
        # A database that is a link: the journal goes beside the resolved target on POSIX.
        real = self.p("real", "real.db")
        os.makedirs(os.path.dirname(real))
        os.makedirs(self.p("given"))
        sqlite3.connect(real).close()
        os.symlink(real, self.p("given", "w.db"))
        con = sqlite3.connect(self.p("given", "w.db"), isolation_level=None)
        try:
            con.execute("create table t(x)")
            con.execute("begin immediate")
            con.execute("insert into t values (1)")
            beside = sorted(os.listdir(self.p("real"))), sorted(os.listdir(self.p("given")))
            con.execute("commit")
        finally:
            con.close()
        if os.name == "nt":
            self.assertIn(beside, ((["real.db", "real.db-journal"], ["w.db"]), (["real.db"], ["w.db", "w.db-journal"])))
        else:
            self.assertEqual(beside, (["real.db", "real.db-journal"], ["w.db"]))


class SqliteGuard(SqliteCase):
    """Every target SqliteObserved found is checked before connect: the database and its -journal,
    -wal and -shm beside the given name and beside the resolved one, the decoded path of a URI,
    and the literal name wherever SQLite may read it literally. URI parameters that name another
    file or VFS (vfs=, modeof=) are refused."""

    def assertRefusedBeforeConnect(self, database, rule, resolved, **kwargs):
        result, calls = self.connect_refused(database, **kwargs)
        self.assertIsInstance(result, RowDenied, f"{database!r} was not refused")
        self.assertRefusal(result, rule, resolved, what="--db")
        self.assertEqual(calls, [], "sqlite3.connect ran before the refusal")

    def test_an_existing_side_file_link_into_a_denied_folder_is_refused_before_connect(self):
        for i, side in enumerate(SIDES):
            with self.subTest(side=side):
                require_symlinks(self)
                target = self.make("file", f"vault-{i}", "auth.json")  # dummy text, never opened
                before = os.stat(target)
                db = self.p(f"db-{i}", "w.db")
                os.makedirs(os.path.dirname(db))
                os.symlink(target, db + side)
                for name, kwargs in ((db, {}), (pathlib.Path(db).as_uri() + "?mode=ro", {"uri": True}),
                                     (pathlib.Path(db), {"timeout": 1})):
                    self.assertRefusedBeforeConnect(name, equals("auth.json"), True, **kwargs)
                with self.assertRaises(pd.CredentialPathDenied):  # the real connect: never reached
                    gfs.sqlite_connect(db, what="--db")
                self.assertFalse(os.path.exists(db))  # connect would have created it
                self.assertEqual(sorted(os.listdir(self.p(f"db-{i}"))), ["w.db" + side])
                with builtins.open(target, "rb") as fh:
                    self.assertEqual(fh.read(), b"VALUE = 1\n")
                self.assertEqual((os.stat(target).st_size, os.stat(target).st_mtime_ns), (before.st_size, before.st_mtime_ns))

    def test_a_side_file_beside_the_resolved_database_is_checked(self):
        for i, side in enumerate(SIDES):
            with self.subTest(side=side):
                require_symlinks(self)
                target = self.make("file", f"vault-r{i}", "auth.json")
                real = self.make("file", f"real-{i}", "real.db")
                os.symlink(target, real + side)
                given = self.p(f"given-{i}", "w.db")
                os.makedirs(os.path.dirname(given))
                os.symlink(real, given)
                self.assertRefusedBeforeConnect(given, equals("auth.json"), True)
                self.assertRefusedBeforeConnect(pathlib.Path(given).as_uri(), equals("auth.json"), True, uri=True)

    def test_a_literal_name_is_checked_where_sqlite_reads_it_literally(self):
        self.chdir_base()
        for name in ("FILE:x?/auth.json", "File:x#/auth.json", "FILE:" + pathlib.Path(self.p("v", "auth.json")).as_posix()):
            for uri in (True, False):
                with self.subTest(name=name, uri=uri):
                    self.assertRefusedBeforeConnect(name, equals("auth.json"), False, uri=uri)
        # A lowercase file: name under uri=False: a URI on a USE_URI build, a literal name elsewhere.
        self.assertRefusedBeforeConnect("file:x#/auth.json", equals("auth.json"), False)
        self.assertRefusedBeforeConnect("file:a%75th.json", equals("auth.json"), False)

    def test_every_target_in_order(self):
        db = self.make("file", "clean", "w.db")
        uri = pathlib.Path(db).as_uri()
        decoded = db.replace(os.sep, "/") if os.name == "nt" else db  # the URI's path, as SQLite opens it

        def seven(name):
            return [name] + [name + side for side in SIDES] + [os.path.realpath(name) + side for side in SIDES]
        cases = ((db, {}, seven(db)),
                 (uri + "?mode=ro", {"uri": True}, seven(decoded)),
                 (uri, {}, seven(decoded) + seven(uri)))  # uri=False: a URI or a literal name, by build
        with mock.patch.object(gfs, "check_path") as check, mock.patch.object(sqlite3, "connect"):
            for database, kwargs, expected in cases:
                with self.subTest(database=database, **kwargs):
                    check.reset_mock()
                    gfs.sqlite_connect(database, what="--db", **kwargs)
                    self.assertEqual([c.args[0] for c in check.call_args_list], expected)

    def test_a_bytes_name(self):
        # R2a fix 1: the bytes name itself is checked and passed to connect; its side files and
        # resolved name are built from os.fsdecode of it (no str + bytes).
        db = self.make("file", "clean", "w.db")
        bdb = os.fsencode(db)
        with mock.patch.object(gfs, "check_path") as check, mock.patch.object(sqlite3, "connect") as real_connect:
            gfs.sqlite_connect(bdb, what="--db")
        self.assertEqual([c.args[0] for c in check.call_args_list],
                         [bdb] + [db + side for side in SIDES] + [os.path.realpath(db) + side for side in SIDES])
        self.assertIs(check.call_args_list[0].args[0], real_connect.call_args.args[0])
        for i, side in enumerate(SIDES):
            with self.subTest(side=side):
                require_symlinks(self)
                target = self.make("file", f"vault-b{i}", "auth.json")
                linked = self.p(f"db-b{i}", "w.db")
                os.makedirs(os.path.dirname(linked))
                os.symlink(target, linked + side)
                self.assertRefusedBeforeConnect(os.fsencode(linked), equals("auth.json"), True)
                self.assertRefusedBeforeConnect(os.fsencode(pathlib.Path(linked).as_uri()), equals("auth.json"), True,
                                                uri=True)

    def test_uri_parameters_other_than_the_known_ones_are_refused(self):
        db = self.make("file", "clean", "w.db")
        uri = pathlib.Path(db).as_uri()
        modeof = urllib.parse.quote(self.make("file", "vault-m", "auth.json").replace(os.sep, "/"))
        for query in ("vfs=unix-dotfile", f"modeof={modeof}", "mode=ro&vfs=unix-none", "bogus=1", "mo%64e=ro&vfs",
                      "x?/auth.json"):
            for kwargs in ({"uri": True}, {}):
                with self.subTest(query=query, **kwargs):
                    result, calls = self.connect_refused(f"{uri}?{query}", **kwargs)
                    self.assertIsInstance(result, ValueError)
                    self.assertNotIsInstance(result, pd.CredentialPathDenied)
                    self.assertIn("URI parameter", str(result))
                    self.assertEqual(calls, [])
        for query in ("mode=ro", "mode=rwc&cache=shared", "immutable=1", "nolock=1", "psow=0", "mo%64e=ro", ""):
            with self.subTest(query=query):
                result, calls = self.connect_refused(f"{uri}?{query}", uri=True)
                self.assertIs(result, SENTINEL)
                self.assertEqual(calls, [((f"{uri}?{query}",), {"uri": True})])


NOT_A_POSIX_NAME = "a Windows file name cannot hold the byte 0xFF (names are UTF-16)"


class SqliteUriBytes(SqliteCase):
    """R2a-fix (KGD-rails-guarded-fs-uri): a 'file:' URI's path and host are checked as the bytes
    SQLite opens. SQLite turns each %HH into that byte; urllib.parse.unquote replaced a byte that is
    not UTF-8 (%FF) with U+FFFD, so the guard checked a name that does not exist while SQLite
    opened the real one. Siblings (3/3): the URI is split as SQLite splits it, so a raw tab, CR or
    LF stays in the name (urllib.parse.urlsplit drops them), and the name ends at %00 as in SQLite.
    The fake .codex below is a folder this test makes in its temp folder, holding a database it
    writes; nothing here opens a real credential path."""

    def database(self, *parts, marker):
        db = self.p(*parts)
        os.makedirs(os.path.dirname(db), exist_ok=True)
        con = sqlite3.connect(db)
        try:
            con.execute("create table t(x)")
            con.execute("insert into t values (?)", (marker,))
            con.commit()
        finally:
            con.close()
        return db

    def link(self, name, target):
        """A symlink named `name` (bytes) in the temp folder, pointing at target; skipped where the
        file system does not take that name."""
        require_symlinks(self)
        link = os.path.join(os.fsencode(self.base), name)
        try:
            os.symlink(os.fsencode(target), link)
        except (OSError, UnicodeError) as exc:
            self.skipTest(f"this file system does not take the name {name!r}: {exc}")
        return link

    def read(self, uri):
        """The marker SQLite really reads through uri (the real sqlite3.connect, no guard)."""
        con = sqlite3.connect(uri, uri=True)
        try:
            return con.execute("select x from t").fetchone()[0]
        finally:
            con.close()

    def forms(self, link):
        """The URI of <link>/w.db as Path.as_uri() writes it (path form), and with a localhost host."""
        uri = pathlib.Path(os.fsdecode(link + b"/w.db")).as_uri() + "?mode=ro"
        return {"path": uri, "host": "file://localhost" + uri[len("file://"):]}

    def assertNoConnect(self, uri, folder):
        """Refused with the guard's error before connect: the recorded connect is empty, and with the
        real connect the database's folder gains no side file and the database is unchanged."""
        result, calls = self.connect_refused(uri, uri=True)
        self.assertIsInstance(result, RowDenied, f"{uri!r} was not refused")
        self.assertEqual(calls, [], "sqlite3.connect ran before the refusal")
        before = sorted(os.listdir(folder)), os.stat(os.path.join(folder, "w.db")).st_mtime_ns
        with self.assertRaises(pd.CredentialPathDenied):
            gfs.sqlite_connect(uri, uri=True, what="--db")
        self.assertEqual((sorted(os.listdir(folder)), os.stat(os.path.join(folder, "w.db")).st_mtime_ns), before)
        return result

    @unittest.skipIf(os.name == "nt", NOT_A_POSIX_NAME)
    def test_a_link_named_with_byte_ff_into_a_fake_codex_is_refused_before_connect(self):
        self.database(".codex", "w.db", marker="fake-codex")
        link = self.link(b"\xfflink", self.p(".codex"))
        for form, uri in self.forms(link).items():
            with self.subTest(form=form):
                self.assertIn("%FFlink/w.db", uri)
                self.assertNotIn(".codex", uri)
                result = self.assertNoConnect(uri, self.p(".codex"))
                self.assertRefusal(result, equals(".codex"), True, what="--db")
                # What the guard stands in front of: SQLite itself opens the fake .codex through it.
                self.assertEqual(self.read(uri), "fake-codex")

    @unittest.skipIf(os.name == "nt", NOT_A_POSIX_NAME)
    def test_the_same_database_through_a_clean_folder_still_connects(self):
        self.database("data", "w.db", marker="clean")
        for name in (b"plainlink", b"\xffdata"):
            link = self.link(name, self.p("data"))
            for form, uri in self.forms(link).items():
                with self.subTest(name=name, form=form):
                    con = gfs.sqlite_connect(uri, uri=True, what="--db")
                    try:
                        self.assertEqual(con.execute("select x from t").fetchone()[0], "clean")
                    finally:
                        con.close()

    def test_a_name_that_does_not_decode_is_refused_before_connect(self):
        # On POSIX os.fsdecode never fails (surrogateescape), so the error Windows gives for %FF
        # (not UTF-8) is forced here for a decoded name holding that byte; on Windows it is real.
        db = self.database("data", "w.db", marker="clean")
        uri = pathlib.Path(db).as_uri()[:-len("w.db")] + "%FFw.db?mode=ro"
        real_fsdecode = os.fsdecode

        def fsdecode(value):
            if isinstance(value, bytes) and b"\xff" in value:
                raise UnicodeDecodeError("utf-8", value, value.index(b"\xff"), value.index(b"\xff") + 1,
                                         "invalid start byte")
            return real_fsdecode(value)
        runs = [("forced", mock.patch.object(os, "fsdecode", fsdecode))]
        if os.name == "nt":
            runs.append(("real", contextlib.nullcontext()))
        for run, patch in runs:
            for form, text in (("path", uri), ("host", "file://localhost" + uri[len("file://"):]),
                               ("other host", "file://h%FFst/share/w.db")):
                with self.subTest(run=run, form=form), patch:
                    result = self.assertNoConnect(text, self.p("data"))
                    self.assertRefusal(result, gfs.UNDECODABLE, False, what="--db")
                    self.assertNotIn("%FF", str(result))
                    self.assertNotIsInstance(result, UnicodeError)

    @unittest.skipIf(os.name == "nt", "a Windows file name cannot hold a tab, CR or LF")
    def test_a_raw_tab_cr_or_lf_is_part_of_the_name_sqlite_opens(self):
        # Sibling (R2a-fix 3/3): urllib.parse.urlsplit drops every tab, CR and LF in a URL; SQLite
        # keeps them in the name it opens. Here they are written raw into the URI (as_uri would
        # write %09, %0D, %0A, which the decode already covers).
        self.database(".codex", "w.db", marker="fake-codex")
        self.database("data", "w.db", marker="clean")
        base = "file:" + urllib.parse.quote(os.fsdecode(self.base))
        for i, char in enumerate("\t\r\n"):
            with self.subTest(char=char):
                self.link(f"a{char}b".encode(), self.p(".codex"))
                self.link(f"c{char}d".encode(), self.p("data"))
                uri = f"{base}/a{char}b/w.db?mode=ro"
                result = self.assertNoConnect(uri, self.p(".codex"))
                self.assertRefusal(result, equals(".codex"), True, what="--db")
                self.assertEqual(self.read(uri), "fake-codex")
                con = gfs.sqlite_connect(f"{base}/c{char}d/w.db?mode=ro", uri=True, what="--db")
                try:
                    self.assertEqual(con.execute("select x from t").fetchone()[0], "clean")
                finally:
                    con.close()

    def test_an_encoded_nul_ends_the_name_as_in_sqlite(self):
        # Sibling (R2a-fix 3/3): SQLite ends the name at %00 (it opened <data>/w.db for
        # '<data>/w.db%00/x.db', seen 2026-12-04); the guard checks that same name.
        self.database("data", "w.db", marker="clean")
        clean = pathlib.Path(self.p("data", "w.db")).as_uri() + "%00/.codex/x.db?mode=ro"
        self.assertEqual(self.read(clean), "clean")
        con = gfs.sqlite_connect(clean, uri=True, what="--db")
        try:
            self.assertEqual(con.execute("select x from t").fetchone()[0], "clean")
        finally:
            con.close()
        require_symlinks(self)
        self.database(".codex", "w.db", marker="fake-codex")
        os.symlink(self.p(".codex"), self.p("lnk"), target_is_directory=True)
        denied = pathlib.Path(self.p("lnk", "w.db")).as_uri() + "%00/x.db?mode=ro"
        result = self.assertNoConnect(denied, self.p(".codex"))
        self.assertRefusal(result, equals(".codex"), True, what="--db")
        self.assertEqual(self.read(denied), "fake-codex")

class Unlink(TempCase):
    """guarded_fs.unlink (LED-53a): os.unlink after check_path on the literal path and its resolved full path."""

    def refuse(self, path, error=pd.CredentialPathDenied, **kw):
        with mock.patch.object(os, "unlink") as real, self.assertRaises(error) as cm:
            gfs.unlink(path, what=WHAT, **kw)
        self.assertIs(type(cm.exception), error)
        self.assertEqual(real.call_args_list, [], "os.unlink ran before the refusal")
        return cm.exception

    def test_removes_an_allowed_file(self):
        for form in (str, pathlib.Path, os.fsencode):
            with self.subTest(form=form.__name__):
                path = self.make("file", "clean", "tmp.lua")
                self.assertIsNone(gfs.unlink(form(path), what=WHAT))
                self.assertFalse(os.path.lexists(path))

    def test_refuses_a_denied_file_and_leaves_it(self):
        for parts, rule in ((("auth.json",), equals("auth.json")), (("Config.wtf",), equals("config.wtf")),
                            ((".codex", "x.tmp"), equals(".codex")), (("secret.tmp",), contains("secret"))):
            for error in (pd.CredentialPathDenied, RowDenied):
                with self.subTest(parts=parts, error=error.__name__):
                    path = self.make("file", *parts)
                    kw = {} if error is pd.CredentialPathDenied else {"error": error}
                    self.assertRefusal(self.refuse(path, error, **kw), rule, False)
                    self.assertTrue(os.path.isfile(path))

    @needs_symlinks
    def test_refuses_a_symlink_to_a_denied_file_and_leaves_it(self):
        target = self.make("file", "vault", "auth.json")
        for broken in (False, True):
            with self.subTest(broken=broken):
                if broken:
                    os.unlink(target)
                link = self.p(f"link-{broken}.tmp")
                os.symlink(target, link)
                self.assertRefusal(self.refuse(link), equals("auth.json"), True)
                self.assertTrue(os.path.islink(link))
                self.assertEqual(os.path.lexists(target), not broken)

    def test_a_missing_denied_path_is_refused_before_file_not_found(self):
        self.assertRefusal(self.refuse(self.p("missing", "auth.json")), equals("auth.json"), False)

    def test_an_allowed_missing_path_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            gfs.unlink(self.p("clean", "missing.tmp"), what=WHAT)

    def test_unlink_is_exported(self):
        self.assertIn("unlink", gfs.__all__)


if __name__ == "__main__":
    unittest.main()
