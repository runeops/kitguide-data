"""KGD-rails-raw-fs-lint (R2b): the no-raw-read lint and its ratchet baseline.

An AST pass over every waypoint/*.py and scripts/*.py except GUARDED (waypoint/guarded_fs.py, the
guarded module itself) and the three ALLOWLIST scripts. No other exclusion: waypoint/path_deny.py is
scanned like any module and has no baseline lines, and a test fails if a Python source file sits
anywhere under waypoint/ or scripts/ where the flat scan does not see it (a subfolder, say).

It flags only calls that OPEN or READ a path's contents (Lead ruling 2026-12-03 21:56 CT): each
reference (a call, or the function passed as a value) and each `from M import name` of one of
  OPEN_CALLS (builtin open, io.open, os.open, os.listdir, os.scandir, os.walk, sqlite3.connect,
  pkgutil.get_data, importlib.util.spec_from_file_location), ALSO_OPENS (other stdlib openers),
  IMPORT_OPENS (import and run paths that read a file), READ_CALLS (the stdlib's other readers in
  modules imported for other reasons too: os.startfile, sqlite3.Connection, pkgutil.iter_modules,
  logging.FileHandler...) and RESOURCE_READS (importlib.resources.files, read_binary...),
and each import of OPEN_MODULES (glob, pathlib, shutil, tempfile, zipfile), ALSO_OPEN_MODULES
(fileinput, linecache) and READ_MODULES (gzip, bz2, lzma, tarfile, dbm, xml.etree, importlib.resources
and the others whose API opens, lists, loads or writes a path), which open or list paths. A flagged
module reached as an attribute of its package (importlib.resources after `import importlib`) is
recorded as an import there. ANNOTATION_TYPES (io.FileIO, sqlite3.Connection) record nothing as an
annotation. Resolve and metadata calls (os.path.realpath/abspath, os.stat/lstat, os.path.exists/
isfile/isdir/islink/getsize/getmtime) and descriptor calls (os.fdopen, mmap.mmap) are not flagged.

Names resolve through the bindings of their scope (`import os as o`, `import os.path as p`,
`from os import listdir as ld`, `from importlib import util`, `from os import *`), flow-insensitively:
a name bound more than once in a scope may be any of its bindings, in any order or branch, and a
reference is recorded once per flagged candidate. A name bound by an assignment (=, :=, annotated,
chained, tuple to same-length tuple) or a parameter with a default holds what its value resolves to
(review 2 of R2b): `opener = os.open` records os.open there, and each later reference to opener, a
call or a value, records os.open again, so a binding and N calls count N + 1. A def, a class, a
parameter's passed value, a for/with/except target or a call's result binds a value the lint does
not resolve. Python's scope rules pick the scope: a scope's own names
(unless global or nonlocal) hide the outer ones; otherwise the enclosing functions', the module's,
then builtins and `__builtins__` (methods skip their class body). Also through the other spellings
in SPELLINGS (_io, _pyio, posix, nt, posixpath, ntpath, sqlite3.dbapi2, _sqlite3,
importlib._bootstrap_external, _frozen_importlib...), getattr(<x>, "<literal>"), and import calls
(IMPORTERS: __import__, importlib.import_module, pkgutil.resolve_name) with a literal name, which
resolve to the module they return.

Aliases (Lead ruling 2026-12-03 23:21 CT: an alias of an open is still an open). A module that owns
a flagged call (OWNER_MODULES, under any spelling) may appear only as the base of `module.name`, or
as the first argument of getattr/hasattr with a literal name (getattr(os, "open") is os.open and is
flagged as such; getattr(os, "O_BINARY", 0) and hasattr(os, "fchmod") are nothing). Any other
reference to it (assignment, argument, default, container, return, getattr(os, variable)) is the
symbol `alias:<module>`, and so is a private or dunder name under it (os.__dict__,
os.stat.__self__, importlib._bootstrap; under builtins only a direct one such as builtins.__dict__,
because Exception.__init__ is ordinary code). os.path owns no flagged call, so `p = os.path` is
nothing. An import call with a non-literal name, or an import function used as a value, is the
symbol `import:<dynamic>`.

This is a ratchet against ordinary code, not a proof. KNOWN_LIMITS lists forms it does not flag
today, each pinned by a test; a deliberate dodge through one of them, or through a form not listed,
is a review finding, not a lint finding.

A module-level `main` or `pc_main` not decorated with waypoint.guarded_fs.exits_2_on_denial(...) is
listed as symbol `main::undecorated` (or `pc_main::undecorated`).

The result must equal tests/raw_fs_baseline.txt exactly: one sorted `file::function::symbol::count`
line per file, function and symbol, tagged `  # <owner>` with the slice that migrates it (OWNERS).
A new line or a higher count fails; a stale line or a lower count fails (a migration must shrink the
baseline). The ratchet counts, it does not locate: a raw read swapped for a guarded one while another
of the same symbol is added in the same function keeps the same count and is not caught (a
KNOWN_LIMITS row; review catches it). The test never writes the baseline;
regenerate it, only when the change is intended, with:

    python3 tests/test_no_raw_fs.py --write-baseline
"""
import ast
import builtins
import collections
import os
import pathlib
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BASELINE = os.path.join(HERE, "raw_fs_baseline.txt")
REGENERATE = "python3 tests/test_no_raw_fs.py --write-baseline"
SCAN_DIRS = ("waypoint", "scripts")
# The one module excluded besides ALLOWLIST, and why.
GUARDED = "waypoint/guarded_fs.py"
GUARDED_REASON = ("the guarded module itself: it holds the real open, list and connect calls, each run only after "
                  "check_path in the same call (tests/test_guarded_fs.py)")
DECORATOR = "waypoint.guarded_fs.exits_2_on_denial"

# Exactly three self-contained scripts, by name (Lead 2026-12-03 21:09 CT ruling 5). If path_deny
# ever needs an exemption it goes here with a reason and the count becomes 4; never a separate skip.
ALLOWLIST = {
    "scripts/build_pc_bundle.py": "builds the PC zip from repo files and must run with no waypoint import side "
                                  "effects",
    "scripts/contract_digest.py": "self-contained contract digest guard that hashes this repo's tree, a git "
                                  "revision, or the App's vendored copy, with no waypoint import",
    "scripts/slice_guard.py": "self-contained D-015 slice gate that reads slice files and git state and must not "
                              "depend on the package it guards",
}

OPEN_CALLS = frozenset({"open", "io.open", "os.open", "os.listdir", "os.scandir", "os.walk", "sqlite3.connect",
                        "pkgutil.get_data", "importlib.util.spec_from_file_location"})
# Other stdlib calls that open or read a path's contents (none is used on trunk).
ALSO_OPENS = frozenset({"io.open_code", "io.FileIO", "codecs.open", "os.fwalk", "runpy.run_path",
                        "importlib.machinery.SourceFileLoader"})
# Import and run paths that read a file (none is used on trunk).
IMPORT_OPENS = frozenset({"runpy.run_module", "importlib.machinery.SourcelessFileLoader", "zipimport.zipimporter"})
# Review 2 (R2b fix 2): the stdlib's other calls that take a path and open, list, load or write it,
# in modules imported for other reasons too, so flagged by name (none is used on trunk).
READ_CALLS = frozenset({
    "os.startfile", "sqlite3.Connection", "pkgutil.iter_modules", "pkgutil.walk_packages", "pkgutil.get_importer",
    "importlib.machinery.ExtensionFileLoader", "importlib.machinery.FileFinder", "importlib.machinery.PathFinder",
    "importlib.abc.FileLoader", "argparse.FileType", "logging.FileHandler", "logging.basicConfig",
    "platform.libc_ver", "winreg.LoadKey", "winreg.SaveKey"})
# LED-53b: raw deletions by path, which go through guarded_fs.unlink.
DELETE_CALLS = frozenset({"os.unlink", "os.remove"})
# importlib.resources is reachable as an attribute of importlib, so its readers are flagged by name
# as well as the module on import.
RESOURCE_READS = frozenset(f"importlib.resources.{name}" for name in (
    "files", "as_file", "read_binary", "read_text", "open_binary", "open_text", "path", "contents", "is_resource"))
# Flagged classes that are types too: as an annotation they record nothing.
ANNOTATION_TYPES = frozenset({"io.FileIO", "sqlite3.Connection"})
OPEN_MODULES = ("glob", "pathlib", "shutil", "tempfile", "zipfile")
ALSO_OPEN_MODULES = ("fileinput", "linecache")
# Review 2 (R2b fix 2): modules whose API opens, lists, loads or writes a path the caller gives,
# flagged on import (none is imported on trunk). mmap takes a descriptor and is not one of them.
READ_MODULES = (
    "gzip", "bz2", "lzma", "tarfile", "zipapp",  # compressed files and archives
    "dbm", "shelve",  # key-value files
    "wave", "mailbox", "netrc", "configparser", "mimetypes", "gettext", "http.cookiejar",  # files read by name
    "xml.etree", "xml.dom", "xml.sax",  # parse(<path>)
    "http.server", "filecmp", "tabnanny", "py_compile", "compileall", "pyclbr", "modulefinder", "tokenize",
    "trace", "profile", "cProfile", "pstats", "tracemalloc", "doctest", "pydoc", "site", "unittest", "optparse",
    "ssl", "ctypes", "tkinter", "turtle", "webbrowser", "pty", "venv", "ensurepip",
    "logging.config", "logging.handlers",
    "importlib.resources", "importlib.metadata", "importlib.readers", "importlib.simple",
    "aifc", "sunau", "imghdr", "sndhdr", "uu", "pipes", "mailcap", "nntplib", "msilib", "spwd",  # 3.12 only
    "_winapi", "_dbm", "_gdbm", "_ssl", "_ctypes", "_tkinter", "_imp",  # C modules that open a path
)
FLAGGED_CALLS = OPEN_CALLS | ALSO_OPENS | IMPORT_OPENS | READ_CALLS | RESOURCE_READS | DELETE_CALLS
FLAGGED_MODULES = OPEN_MODULES + ALSO_OPEN_MODULES + READ_MODULES
# The modules that own a flagged call: one of these may appear only as an attribute base (or as
# getattr/hasattr's first argument with a literal name); any other reference is `alias:<module>`.
OWNER_MODULES = ("os", "io", "builtins", "sqlite3", "pkgutil", "importlib", "importlib.util", "importlib.machinery",
                 "runpy", "zipimport", "codecs", "importlib.abc", "importlib.resources", "argparse", "logging",
                 "platform", "winreg")
# Calls that import a module by name and return it (or, for resolve_name, an object in it).
IMPORTERS = frozenset({"__import__", "importlib.__import__", "importlib.import_module", "pkgutil.resolve_name"})
DYNAMIC = "import:<dynamic>"
MAINS = ("main", "pc_main")
# Other spellings of the same modules, so they cannot dodge the lint (exact names before prefixes).
SPELLINGS = (("builtins", ""), ("_io", "io"), ("_pyio", "io"), ("posix", "os"), ("nt", "os"),
             ("posixpath", "os.path"), ("ntpath", "os.path"), ("genericpath", "os.path"),
             ("sqlite3.dbapi2", "sqlite3"), ("_sqlite3", "sqlite3"),
             # The file loaders and finders live in importlib._bootstrap_external (_frozen_importlib_external) too.
             *((f"{module}.{name}", f"importlib.{home}.{name}")
               for module in ("importlib._bootstrap_external", "_frozen_importlib_external")
               for home, name in (("machinery", "SourceFileLoader"), ("machinery", "SourcelessFileLoader"),
                                  ("machinery", "ExtensionFileLoader"), ("machinery", "FileFinder"),
                                  ("machinery", "PathFinder"), ("abc", "FileLoader"))),
             ("importlib._bootstrap_external", "importlib.util"),
             ("_frozen_importlib_external", "importlib.util"),
             ("_frozen_importlib", "importlib._bootstrap"))
# Public builtin names, plus __import__. A module's own dunders (__name__, __file__, __loader__,
# __spec__) are module globals, not builtins.
BUILTIN_NAMES = frozenset(name for name in dir(builtins) if not name.startswith("_")) | {"__import__"}

# Forms the lint does not flag today (the R2 re-plan's named limits, and the few found while
# writing R2b). Each is pinned by Limits.test_known_limits_are_not_flagged, so it reads as a decision.
KNOWN_LIMITS = (
    ("a name looked up at run time: sys.modules, globals() or locals(), eval or exec of text",
     'import os, sys\nsys.modules["os"].open(p, 0)\nlocals()["os"].open(p, 0)\neval("open")(p)\nexec("os.listdir(p)")'),
    # A flagged function kept in an object or a container is recorded where it is put
    # there (`d = {"o": os.open}` records os.open once); calls through the object are not counted.
    # The import of a flagged module is always recorded; the baseline counts whatever the lint records.
    ("a flagged function held outside a plain name: recorded where stored, calls through it not counted, including a function parameter (`def f(o, p): o(p)` then `f(open, p)`) and `match open: case f: f(p)` (records the subject only). The import of a flagged module is always recorded, and the baseline counts whatever the lint records. Currently records: `import pathlib; d = {\"p\": pathlib}` is `waypoint/x.py::<module>::import:pathlib::1`; `import importlib.resources; d = {\"r\": importlib.resources}` is `waypoint/x.py::<module>::import:importlib.resources::2`",
     "def f(self, d, p):\n    return self.fs.open(p, 0), self.opener(p), d['open'](p), make()(p)"),
    ("a module or function reached at run time through another object's attributes",
     'import os\nos.path.os.open(p, 0)\nlen.__self__.open(p)\n__loader__.get_data(p)'),
    ("a use in a module or class body that runs before that body binds the name or after it runs `del` on it; a module-level `global open; open(p)` is recorded as unscannable (fails closed)",
     "class A:\n    open(p)\n    from waypoint.guarded_fs import open\nopen(p)\nfrom waypoint.guarded_fs import open"
     "\ndel open\nopen(p)"),
    # A (before, after) pair: the baseline counts per file, function and symbol, so a raw read
    # swapped for a guarded one while another raw read of the same symbol is added in the same
    # function keeps the line as it was. The lint does not see the swap; review does.
    ("a swap inside one function that keeps its count per symbol",
     ("from waypoint import guarded_fs\ndef f(p, q):\n"
      "    a = open(p).read()\n    b = guarded_fs.open(q, what='q').read()\n",
      "from waypoint import guarded_fs\ndef f(p, q):\n"
      "    a = guarded_fs.open(p, what='p').read()\n    b = open(q).read()\n")),
    # R2b fix 2: urlopen is used on trunk for HTTP, and the lint does not read strings; running a
    # program is not an open in this process.
    ("a reader the lint cannot tell from a network call or a command: urlopen of a file: URL, a program "
     "run by subprocess or os.system",
     "import os, subprocess, urllib.request\nurllib.request.urlopen('file://' + p)\nsubprocess.run(['cat', p])\n"
     "os.system('cat ' + p)"),
    ("a reader the lists do not name: a third-party package, or a stdlib module they miss (searched on 3.12, 3.13)",
     "import numpy, readline\nnumpy.load(p)\nreadline.read_history_file(p)"),
    ("a call inside a type expression: a flagged type in an annotation, or any call in a def's or class's type parameters",
     "import sqlite3\ndef f(p, c: sqlite3.Connection(p)): pass\ndef g[T: open(p)](): pass\nclass C[T: (open(p), int)]: pass"),
)

# The slice that migrates each file's lines (KGD-rails-credential-deny re-plan, "The stack").
OWNERS = {
    # R3: PC bundle readers.
    "waypoint/addon_integrations.py": "R3", "waypoint/ah_writs.py": "R3", "waypoint/daily_snapshot.py": "R3",
    "waypoint/inventory.py": "R3", "waypoint/lua_sv.py": "R3", "waypoint/schema_check.py": "R3",
    "waypoint/tracked_items.py": "R3", "waypoint/wayscribe.py": "R3",
    # R4: TOC reader and Addonwell export.
    "waypoint/toc_reader.py": "R4", "scripts/toc_reader.py": "R4", "scripts/addonwell_export.py": "R4",
    # R5a: box report chain.
    "waypoint/day_diff.py": "R5a", "waypoint/gear_upgrades.py": "R5a", "waypoint/import_snapshot.py": "R5a",
    "waypoint/lockouts.py": "R5a", "waypoint/raid_readiness.py": "R5a", "waypoint/source_health.py": "R5a",
    # R5b: prices, items, box scripts.
    "waypoint/ah_prices.py": "R5b", "waypoint/itemdb.py": "R5b", "waypoint/leather_prices.py": "R5b",
    "waypoint/news_feed.py": "R5b", "scripts/bbb_crosscheck.py": "R5b", "scripts/blizzard_pull.py": "R5b",
    "scripts/export_companion.py": "R5b", "scripts/onyxia_attunement.py": "R5b", "scripts/write_snapshots.py": "R5b",
    "waypoint/addon_checks.py": "R4",  # C8 round 5 (PR #42): its three lines are R4's (Lead 2026-12-04 09:06 CT)
}
SLICES = ("R3", "R4", "R5a", "R5b", "C8r5")
LINE = re.compile(r"^(?P<entry>(?P<file>[\w./-]+\.py)::(?P<function>[\w.<>]+)::(?P<symbol>[\w.:<>*]+)::"
                  r"(?P<count>[1-9]\d*))  # (?P<owner>\S+)$")


def canonical(name):
    """The one spelling of a dotted name: builtins.open -> open, posix.listdir -> os.listdir."""
    for old, new in SPELLINGS:
        if name == old or name.startswith(old + "."):
            rest = name[len(old) + 1:]
            return f"{new}.{rest}".strip(".") if new else rest
    return name


def owner(name):
    """(module, rest) when a dotted name is an OWNER_MODULES module or lies under one, else (None, None).
    rest is the list of names after the module (empty for the module itself)."""
    if name == "builtins" or name.startswith("builtins."):
        return "builtins", name.split(".")[1:]
    name = canonical(name)
    for module in sorted(OWNER_MODULES, key=len, reverse=True):
        if name == module:
            return module, []
        if name.startswith(module + "."):
            return module, name[len(module) + 1:].split(".")
    return None, None


def _private(module, rest):
    """A private or dunder name under the module (for builtins, only directly under it)."""
    names = rest[:1] if module == "builtins" else rest
    return any(name.startswith("_") for name in names)


def _module_import(name):
    """The flagged module a module name imports, or None (`import pathlib.x` imports pathlib)."""
    for module in FLAGGED_MODULES:
        if name == module or name.startswith(module + "."):
            return module
    return None


def _literal_str(node):
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


SCOPE_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef,
               ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
ATTR_FUNCS = frozenset({"builtins.getattr", "builtins.hasattr"})


def _scope_parts(node):
    """(kind, parts run in the enclosing scope, parts run in the node's own scope) for a SCOPE_NODES node."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return "function", node.decorator_list + [node.args] + ([node.returns] if node.returns else []), node.body
    if isinstance(node, ast.Lambda):
        return "function", [node.args], [node.body]
    if isinstance(node, ast.ClassDef):
        return "class", node.decorator_list + node.bases + node.keywords, node.body
    # A comprehension: its first iterable runs outside, the rest in its own scope.
    first, rest = node.generators[0], node.generators[1:]
    inner = [first.target] + first.ifs + [part for gen in rest for part in [gen.target, gen.iter] + gen.ifs]
    return "comprehension", [first.iter], inner + ([node.key, node.value] if isinstance(node, ast.DictComp)
                                                   else [node.elt])


class _Scope:
    """One Python scope and every binding written in it, flow-insensitively: a name bound more than
    once (imports, assignments, def, del, ...) may be any of its bindings. A binding's candidates are
    dotted names, with None for a value the lint does not resolve (an assignment, a def, a parameter)."""

    def __init__(self, kind, parent):
        self.kind, self.parent = kind, parent
        self.written = []  # (name, candidates) in this block, before global/nonlocal are applied
        self.declared = {}  # name -> "global" | "nonlocal"
        self.bindings = {}  # name -> set of candidates, the names that are this scope's own
        self.values = []  # (module scope only) every _Value in the file, in source order

    def value(self, expr):
        """A candidate standing for what expr, run in this scope, resolves to (R2b fix 2)."""
        value = _Value(expr, self)
        self.root().values.append(value)
        return value

    def bind(self, name, candidates=(None,)):
        self.written.append((name, set(candidates)))

    def enclosing(self):
        """The next scope out whose names this one sees (class bodies are skipped)."""
        scope = self.parent
        while scope is not None and scope.kind == "class":
            scope = scope.parent
        return scope

    def root(self):
        return self if self.parent is None else self.parent.root()

    def home(self, name):
        """The scope that owns a name written in this one (global and nonlocal move it out)."""
        declared = self.declared.get(name)
        if declared == "global":
            return self.root()
        if declared == "nonlocal":
            scope = self.enclosing()
            while scope is not None and scope.parent is not None:
                if name in scope.declared or any(n == name for n, _ in scope.written):
                    return scope.home(name)
                scope = scope.enclosing()
            return self.root()
        return self

    def lookup(self, name):
        """Every candidate a name may hold here (possibly empty)."""
        declared = self.declared.get(name)
        if declared == "global":
            return self.root().lookup(name)
        if declared == "nonlocal":
            return self.enclosing().lookup(name)
        if name in self.bindings:  # the scope's own names hide the outer ones
            return self.bindings[name]
        return _builtin(name) if self.parent is None else self.enclosing().lookup(name)


class _Value:
    """An expression bound to a name (an assignment's value, a parameter's default) and the scope it
    runs in. Its result, the dotted names it may resolve to, is filled in by Lint before the visit."""
    __slots__ = ("expr", "scope", "result")

    def __init__(self, expr, scope):
        self.expr, self.scope, self.result = expr, scope, set()


def _builtin(name):
    if name == "__builtins__":
        return {"builtins"}
    return {f"builtins.{name}"} if name in BUILTIN_NAMES else set()


def _bind_target(target, value, scope, package, scopes):
    """Bind an assignment target to value (None: a value the lint does not resolve). A tuple or list
    target takes a same-length tuple or list value element by element; any other unpacking is None."""
    if isinstance(target, ast.Name):
        scope.bind(target.id, {scope.value(value)} if value is not None else (None,))
    elif isinstance(target, (ast.Tuple, ast.List)):
        pairs = (isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts)
                 and not any(isinstance(e, ast.Starred) for e in target.elts + value.elts))
        for i, element in enumerate(target.elts):
            _bind_target(element, value.elts[i] if pairs else None, scope, package, scopes)
    elif isinstance(target, ast.Starred):
        _bind_target(target.value, None, scope, package, scopes)
    else:  # an attribute or subscript target binds no name; its parts are loads
        _collect(target, scope, package, scopes)


def _collect(node, scope, package, scopes):
    """Record every binding under node in its scope; scopes maps id(scope node) -> _Scope."""
    if isinstance(node, SCOPE_NODES):
        kind, outer, inner = _scope_parts(node)
        if not isinstance(node, ast.Lambda) and kind != "comprehension":
            scope.bind(node.name)
        for part in outer:
            _collect(part, scope, package, scopes)
        own = scopes[id(node)] = _Scope(kind, scope)
        if kind == "function":
            # A parameter is what the caller passes (None) or its default, which runs in the enclosing scope.
            args = node.args
            positional = args.posonlyargs + args.args
            defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
            for arg, default in zip(positional + args.kwonlyargs, defaults + list(args.kw_defaults)):
                own.bind(arg.arg, {None, scope.value(default)} if default is not None else (None,))
            for arg in (args.vararg, args.kwarg):
                if arg is not None:
                    own.bind(arg.arg)
        for part in inner:
            _collect(part, own, package, scopes)
        return
    if isinstance(node, ast.NamedExpr):  # := in a comprehension binds in the enclosing function
        target = scope
        while target.kind == "comprehension":
            target = target.parent
        target.bind(node.target.id, {scope.value(node.value)})
        _collect(node.value, scope, package, scopes)
        return
    if isinstance(node, ast.Assign):
        for target in node.targets:
            _bind_target(target, node.value, scope, package, scopes)
        _collect(node.value, scope, package, scopes)
        return
    if isinstance(node, ast.AnnAssign):
        if node.value is not None:
            _bind_target(node.target, node.value, scope, package, scopes)
        else:
            _collect(node.target, scope, package, scopes)
        for part in (node.annotation, node.value):
            if part is not None:
                _collect(part, scope, package, scopes)
        return
    if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
        scope.bind(node.id)  # an assignment, for/with target, del (del makes a function's name local)
    elif isinstance(node, ast.Import):
        for alias in node.names:
            top = alias.name.split(".")[0]
            scope.bind(alias.asname or top, {alias.name if alias.asname else top})
    elif isinstance(node, ast.ImportFrom):
        module = _from_module(node, package)
        for alias in node.names:
            if alias.name == "*":
                for symbol in FLAGGED_CALLS | {DECORATOR}:
                    head, _, tail = symbol.rpartition(".")
                    if head == canonical(module) or (not head and canonical(module) == ""):
                        scope.bind(tail, {symbol})
            else:
                scope.bind(alias.asname or alias.name, {f"{module}.{alias.name}" if module else alias.name})
    elif isinstance(node, (ast.Global, ast.Nonlocal)):
        for name in node.names:
            scope.declared[name] = "global" if isinstance(node, ast.Global) else "nonlocal"
    elif type(node).__name__ in ("ExceptHandler", "MatchAs", "MatchStar", "MatchMapping"):
        name = getattr(node, "rest" if type(node).__name__ == "MatchMapping" else "name")
        if name:
            scope.bind(name)
    for child in ast.iter_child_nodes(node):
        _collect(child, scope, package, scopes)


def _scopes(tree, package):
    """(module scope, {id(scope node): _Scope}) with every binding in the scope that owns it."""
    module, scopes = _Scope("module", None), {}
    for statement in tree.body:
        _collect(statement, module, package, scopes)
    for scope in [module] + list(scopes.values()):
        for name, candidates in scope.written:
            scope.home(name).bindings.setdefault(name, set()).update(candidates)
    return module, scopes


def _from_module(node, package):
    """The absolute module of `from <module> import ...` (relative imports inside waypoint/)."""
    if not node.level:
        return node.module or ""
    parts = package.split(".") if package else []
    base = parts[:len(parts) - node.level + 1] if node.level <= len(parts) else []
    return ".".join(base + ([node.module] if node.module else []))


def _annotations(tree):
    """Every annotation expression in the tree (parameters, returns, annotated assignments)."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            args = node.args
            for arg in args.posonlyargs + args.args + args.kwonlyargs + [args.vararg, args.kwarg]:
                if arg is not None and arg.annotation is not None:
                    yield arg.annotation
            if getattr(node, "returns", None) is not None:
                yield node.returns
        elif isinstance(node, ast.AnnAssign):
            yield node.annotation


NAME_PARTS = 5  # a bound value keeps dotted names of at most this many parts (a longer one is unresolved)


class Lint(ast.NodeVisitor):
    def __init__(self, tree, package):
        self.package = package
        self.found = collections.Counter()
        module, self.scope_of = _scopes(tree, package)
        self.scopes = [("<module>", module)]  # (qualified name for records, _Scope)
        self.bases = set()  # ids of expressions used as an attribute base (or getattr/hasattr's object)
        self.callees = set()  # ids of import functions in call position
        self.import_calls = set()  # ids of import calls
        self.handled = {}  # id(expression) -> its candidates already recorded through an attribute of it
        self.annotations = {id(part) for root in _annotations(tree) for part in ast.walk(root)}
        # What each bound value resolves to, to a fixed point (a value may name another bound name).
        while True:  # results only grow over a finite set of names of at most NAME_PARTS parts, so this ends
            changed = False
            for value in module.values:
                names = {None if n and n.count(".") >= NAME_PARTS else n for n in self._resolve(value.expr, value.scope)}
                if not names <= value.result:
                    value.result |= names
                    changed = True
            if not changed:
                break
        for value in module.values:  # a cycle of names with nothing else bound
            value.result = value.result or {None}

    def record(self, symbol):
        self.found[(self.scopes[-1][0], symbol)] += 1

    def resolve(self, node, scope=None):
        """Every dotted name an expression may refer to (an import-bound name, a builtin, a name bound
        to one, an attribute of one, getattr(<one>, "<literal>"), the module a literal import call
        returns, either arm of `a if c else b` or `a or b`), as a set; None in it stands for a value
        the lint does not resolve."""
        return self._resolve(node, scope if scope is not None else self.scopes[-1][1]) or {None}

    def _resolve(self, node, scope):
        # Empty only while a bound value is not resolved yet (see __init__).
        if isinstance(node, ast.Name):
            candidates = scope.lookup(node.id)
            if not candidates:
                return {None}
            return set().union(*(c.result if isinstance(c, _Value) else {c} for c in candidates))
        if isinstance(node, ast.Attribute):
            return {f"{base}.{node.attr}" if base else None for base in self._resolve(node.value, scope)}
        if isinstance(node, ast.Call):
            names = set()
            for func in self._resolve(node.func, scope):
                if func and canonical(func) in IMPORTERS:
                    target = self.import_target(node, canonical(func))
                    names.add(None if target in (None, DYNAMIC) else target)
                elif func == "builtins.getattr" and self.attr_funcs(node, scope):
                    names |= {f"{base}.{node.args[1].value}" if base else None
                              for base in self._resolve(node.args[0], scope)}
                else:
                    names.add(None)
            return names
        if isinstance(node, ast.IfExp):
            return self._resolve(node.body, scope) | self._resolve(node.orelse, scope)
        if isinstance(node, ast.BoolOp):
            return set().union(*(self._resolve(value, scope) for value in node.values))
        if isinstance(node, ast.NamedExpr):
            return self._resolve(node.value, scope)
        return {None}

    def attr_funcs(self, node, scope=None):
        """The candidates of node.func when the call has getattr's shape f(<x>, "<literal>", ...), else empty."""
        if len(node.args) < 2 or not _literal_str(node.args[1]) or isinstance(node.args[0], ast.Starred):
            return set()
        return self.resolve(node.func, scope)

    @staticmethod
    def import_target(node, func, imported=False):
        """The module name a literal import call returns (imported=True: the module it imports); None
        for a relative one; DYNAMIC otherwise."""
        if any(isinstance(arg, ast.Starred) for arg in node.args) or any(k.arg is None for k in node.keywords):
            return DYNAMIC
        keywords = {k.arg: k.value for k in node.keywords}
        name = node.args[0] if node.args else keywords.get("name")
        if not _literal_str(name):
            return DYNAMIC
        name = name.value
        if func == "pkgutil.resolve_name":
            return name.replace(":", ".")
        if func == "importlib.import_module":
            return None if name.startswith(".") else name
        # __import__(name, globals, locals, fromlist, level)
        level = node.args[4] if len(node.args) > 4 else keywords.get("level")
        if level is not None:
            if not (isinstance(level, ast.Constant) and isinstance(level.value, int)):
                return DYNAMIC
            if level.value:
                return None
        fromlist = node.args[3] if len(node.args) > 3 else keywords.get("fromlist")
        if fromlist is None or (isinstance(fromlist, ast.Constant) and fromlist.value is None) \
                or (isinstance(fromlist, (ast.List, ast.Tuple)) and not fromlist.elts):
            return name if imported else name.split(".")[0]  # __import__("a.b") imports a.b and returns a
        return name if isinstance(fromlist, (ast.List, ast.Tuple)) else DYNAMIC

    def symbol(self, name, node):
        """The symbol one candidate of an expression records, or None."""
        symbol = canonical(name)
        if symbol in FLAGGED_CALLS:
            return None if symbol in ANNOTATION_TYPES and id(node) in self.annotations else symbol
        if symbol in IMPORTERS:
            return None if id(node) in self.callees else DYNAMIC
        if symbol in FLAGGED_MODULES and not isinstance(node, ast.Name) and id(node) not in self.import_calls:
            return f"import:{symbol}"  # a flagged module reached as an attribute of its package (or getattr)
        module, rest = owner(name)
        if module is not None and (_private(module, rest) or (not rest and id(node) not in self.bases)):
            return f"alias:{module}"
        return None

    def reference(self, node):
        """Record what an expression may refer to, one symbol per flagged candidate. Returns the
        candidates handled here or by an attribute of it (their parts are not recorded again)."""
        skip = self.handled.get(id(node), set())
        handled, symbols = set(skip), set()
        for name in self.resolve(node) - skip - {None}:
            symbol = self.symbol(name, node)
            if symbol:
                symbols.add(symbol)
                handled.add(name)
        for symbol in sorted(symbols):
            self.record(symbol)
        return handled

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            self.reference(node)

    def visit_Attribute(self, node):
        if isinstance(node.ctx, ast.Load):
            suffix = "." + node.attr
            inner = {name[:-len(suffix)] for name in self.reference(node)}
            if inner:
                self.handled[id(node.value)] = inner
        self.bases.add(id(node.value))
        self.generic_visit(node)

    def visit_Call(self, node):
        funcs = self.resolve(node.func)
        importers = sorted({canonical(func) for func in funcs if func and canonical(func) in IMPORTERS})
        symbols = set()
        for func in importers:
            target = self.import_target(node, func, imported=True)
            if target == DYNAMIC:
                symbols.add(DYNAMIC)
            elif target and _module_import(target):
                symbols.add(f"import:{_module_import(target)}")
        for symbol in sorted(symbols):
            self.record(symbol)
        if importers:
            self.callees.add(id(node.func))
            self.import_calls.add(id(node))
        attr = self.attr_funcs(node)
        if attr and attr <= ATTR_FUNCS:  # surely getattr/hasattr: its object is a lookup base
            self.bases.add(id(node.args[0]))
        if importers or "builtins.getattr" in attr:
            handled = self.reference(node)
            if "builtins.getattr" in attr:  # like an attribute: what it recorded is not recorded again in its object
                suffix = "." + node.args[1].value
                inner = {name[:-len(suffix)] for name in handled if name.endswith(suffix)}
                if inner:
                    self.handled[id(node.args[0])] = inner
        self.generic_visit(node)

    def visit_Import(self, node):
        for alias in node.names:
            module = _module_import(alias.name)
            if module:
                self.record(f"import:{module}")

    def visit_ImportFrom(self, node):
        module = _from_module(node, self.package)
        if node.level == 0 and _module_import(module):
            self.record(f"import:{_module_import(module)}")
            return
        for alias in node.names:  # `from os import listdir`: a re-export would dodge use-site checks
            if alias.name == "*":
                names = [s for s in FLAGGED_CALLS if s.rpartition(".")[0] == canonical(module)]
            elif node.level == 0 and module and _module_import(f"{module}.{alias.name}"):
                self.record(f"import:{_module_import(f'{module}.{alias.name}')}")  # from importlib import resources
                continue
            else:
                names = [canonical(f"{module}.{alias.name}" if module else alias.name)]
            for name in names:
                if name in FLAGGED_CALLS:
                    self.record(name)

    def visit_FunctionDef(self, node):
        # Decorators, defaults and annotations run in the enclosing scope; the body in its own.
        _, outer, _ = _scope_parts(node)
        for child in outer:
            self.visit(child)
        if len(self.scopes) == 1 and node.name in MAINS and not any(self.is_guard(d) for d in node.decorator_list):
            self.record_main(node.name)
        self.enter(node.name, node)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        _, outer, _ = _scope_parts(node)
        for child in outer:
            self.visit(child)
        self.enter(node.name, node)

    def visit_Lambda(self, node):
        # A lambda or comprehension has its own names but records under the enclosing function.
        _, outer, inner = _scope_parts(node)
        for child in outer:
            self.visit(child)
        self.scopes.append((self.scopes[-1][0], self.scope_of[id(node)]))
        for child in inner:
            self.visit(child)
        self.scopes.pop()

    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = visit_Lambda

    def record_main(self, name):
        self.found[(name, f"{name}::undecorated")] += 1

    def is_guard(self, decorator):
        if not isinstance(decorator, ast.Call):
            return False
        names = self.resolve(decorator.func)
        return all(name and canonical(name) == DECORATOR for name in names)

    def enter(self, name, node):
        outer = self.scopes[-1][0]
        qualname = name if outer == "<module>" else f"{outer}.{name}"
        self.scopes.append((qualname, self.scope_of[id(node)]))
        for statement in node.body:
            self.visit(statement)
        self.scopes.pop()


MAX_DEPTH = 200  # AST levels the recursive walk takes (up to 3 frames a level, measured; the default limit is 1000)
REASONS = {}  # an unscannable line -> why its file is unscannable, shown by describe() and baseline_text() (R2c fix 3)


def _depth(tree):
    deepest, stack = 0, [(tree, 1)]
    while stack:
        node, depth = stack.pop()
        deepest = max(deepest, depth)
        stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
    return deepest


def lint_source(source, relpath):
    """Counter of (function, symbol) for one file: its text, bytes, or Path (read as bytes, which ast.parse decodes as
    Python does). Any error reading, parsing or walking it, or more than MAX_DEPTH levels, gives `<module>::unscannable`."""
    package = relpath.rsplit("/", 1)[0].replace("/", ".") if relpath.startswith("waypoint/") else ""
    try:
        tree = ast.parse(source.read_bytes() if isinstance(source, pathlib.Path) else source, filename=relpath)
        if _depth(tree) <= MAX_DEPTH:
            lint = Lint(tree, package)
            for statement in tree.body:
                lint.visit(statement)
            return lint.found
        raise RecursionError(f"more than MAX_DEPTH ({MAX_DEPTH}) AST levels")
    except Exception as error:  # fails closed: the line fails the baseline test, and baseline_text() refuses it
        REASONS[f"{relpath}::<module>::<module>::unscannable::1"] = f"  ({type(error).__name__}: {error})"
    return collections.Counter({("<module>", "<module>::unscannable"): 1})


def all_modules(root=ROOT):
    return sorted(f"{d}/{name}" for d in SCAN_DIRS for name in os.listdir(os.path.join(root, d))
                  if name.endswith(".py") and os.path.isfile(os.path.join(root, d, name)))


def scanned_files(root=ROOT):
    return [rel for rel in all_modules(root) if rel != GUARDED and rel not in ALLOWLIST]


def lint_lines(root=ROOT):
    """The sorted `file::function::symbol::count` entries for the tree at root."""
    lines = []
    for rel in scanned_files(root):
        found = lint_source(pathlib.Path(root, rel), rel)
        lines.extend(f"{rel}::{function}::{symbol}::{count}" for (function, symbol), count in found.items())
    return sorted(lines)


def read_baseline(path=BASELINE):
    """[(entry, owner, raw line)] for every non-comment line of the baseline."""
    rows = []
    with open(path, encoding="utf-8") as fh:
        for raw in fh.read().splitlines():
            if not raw.strip() or raw.startswith("#"):
                continue
            match = LINE.match(raw)
            rows.append((match.group("entry") if match else None, match.group("owner") if match else None, raw))
    return rows


def compare(actual, baseline):
    """(new, stale): entries the lint finds that the baseline lacks, and the reverse."""
    actual, baseline = collections.Counter(actual), collections.Counter(baseline)
    return sorted((actual - baseline).elements()), sorted((baseline - actual).elements())


def describe(new, stale):
    out = [f"the raw file-system lint does not match {os.path.relpath(BASELINE, ROOT)} "
           "(it counts raw reads per file, function and symbol, not per line)"]
    if new:
        out.append("new or a higher count (read through waypoint.guarded_fs instead, or decorate the CLI main with "
                   "exits_2_on_denial):")
        out.extend(f"  + {line}{REASONS.get(line, '')}" for line in new)
    if stale:
        out.append("stale (the call is gone or its count changed; shrink the baseline):")
        out.extend(f"  - {line}" for line in stale)
    out.append(f"regenerate only when the change is intended: {REGENERATE}")
    return "\n".join(out)


def baseline_text(lines):
    unscannable = [line + REASONS.get(line, "") for line in lines if "::<module>::unscannable::" in line]
    if unscannable:
        raise SystemExit(f"the lint cannot scan, so the baseline is not written: {'; '.join(unscannable)}")
    missing = sorted({line.split("::", 1)[0] for line in lines} - set(OWNERS))
    if missing:
        raise SystemExit(f"add an owning slice to OWNERS in tests/test_no_raw_fs.py for: {', '.join(missing)}")
    header = ["# Raw file-system reads not yet behind waypoint.guarded_fs (KGD-rails-raw-fs-lint, R2b).",
              "# file::function::symbol::count  # owning slice. Tests: tests/test_no_raw_fs.py.",
              f"# Never edit by hand; regenerate: {REGENERATE}"]
    return "\n".join(header + [f"{line}  # {OWNERS[line.split('::', 1)[0]]}" for line in lines]) + "\n"


class Baseline(unittest.TestCase):
    def test_lint_equals_the_baseline(self):
        new, stale = compare(lint_lines(), [entry for entry, _, _ in read_baseline()])
        if new or stale:
            self.fail(describe(new, stale))

    def test_baseline_lines_are_well_formed_sorted_and_owned(self):
        rows = read_baseline()
        for entry, owner_slice, raw in rows:
            with self.subTest(line=raw):
                self.assertIsNotNone(entry, "expected file::function::symbol::count  # owner")
                self.assertIn(owner_slice, SLICES)
                self.assertEqual(owner_slice, OWNERS.get(entry.split("::", 1)[0]), "owner differs from OWNERS")
        entries = [entry for entry, _, _ in rows]
        self.assertEqual(entries, sorted(entries), "baseline is not sorted")
        self.assertEqual(len(entries), len(set(entries)), "duplicate baseline lines")
        for (entry, _, _), (other, _, _) in zip(rows, rows[1:]):  # one line per file::function::symbol
            self.assertNotEqual(entry.rsplit("::", 1)[0], other.rsplit("::", 1)[0], entry)

    def test_baseline_keys_use_forward_slashes(self):
        for entry, _, raw in read_baseline():
            with self.subTest(line=raw):
                self.assertNotIn("\\", raw)
        for line in lint_lines():
            self.assertNotIn("\\", line)

    def test_owners_are_slices_and_scanned_files(self):
        self.assertTrue(set(OWNERS.values()) <= set(SLICES))
        self.assertTrue(set(OWNERS) <= set(scanned_files()), set(OWNERS) - set(scanned_files()))
        self.assertNotIn("waypoint/path_deny.py", OWNERS)

    def test_the_comparison_fails_on_a_new_or_a_stale_line(self):
        base = ["waypoint/x.py::f::open::1"]
        self.assertEqual(compare(base, base), ([], []))
        self.assertEqual(compare(base + ["waypoint/x.py::g::os.listdir::1"], base),
                         (["waypoint/x.py::g::os.listdir::1"], []))
        self.assertEqual(compare([], base), ([], base))
        self.assertEqual(compare(["waypoint/x.py::f::open::2"], base),
                         (["waypoint/x.py::f::open::2"], base))
        text = describe(["a::b::open::1"], ["c::d::open::1"])
        self.assertIn("+ a::b::open::1", text)
        self.assertIn("- c::d::open::1", text)
        self.assertIn(REGENERATE, text)

    def test_a_new_raw_read_in_any_scanned_module_fails(self):
        actual = lint_lines()
        probes = (("    return open(p).read()\n", "open", 1),
                  ("    return (lambda fs: fs.open(p, 0))(os)\n", "alias:os", 1),
                  # Review 2 (R2b fix 2): a call through a name bound to a flagged function, and a reader module.
                  ("    opener = os.open\n    opener(p, 0)\n    return opener(p, 1)\n", "os.open", 3),
                  ("    import gzip\n    return gzip.open(p).read()\n", "import:gzip", 1))
        for rel in scanned_files():
            source = pathlib.Path(ROOT, rel).read_bytes()  # as the lint reads it (R2c fix 3)
            for probe, symbol, count in probes:
                with self.subTest(module=rel, probe=probe):
                    found = lint_source(source + f"\n\ndef _r2_probe(p):\n    import os\n{probe}".encode(), rel)
                    self.assertEqual(found[("_r2_probe", symbol)], count)
                    extra = [f"{rel}::{f}::{s}::{c}" for (f, s), c in found.items()]
                    others = [line for line in actual if not line.startswith(rel + "::")]
                    new, _ = compare(sorted(others + extra), actual)
                    self.assertEqual(new, [f"{rel}::_r2_probe::{symbol}::{count}"])

    def test_the_test_never_writes_the_baseline(self):
        # Only write_baseline() opens a file for writing, and it is called only from the
        # `if __name__ == "__main__":` block (the --write-baseline mode), never by a test.
        with open(__file__, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        main_block = [node for node in tree.body if isinstance(node, ast.If) and "__main__" in ast.dump(node.test)]
        self.assertEqual(len(main_block), 1)
        in_main = {id(node) for node in ast.walk(main_block[0])}
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)]
        self.assertEqual([id(c) in in_main for c in calls if c.func.id == "write_baseline"], [True])
        writer = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "write_baseline")
        in_writer = {id(node) for node in ast.walk(writer)}
        for call in calls:
            if call.func.id == "open" and any(isinstance(a, ast.Constant) and a.value in ("w", "a", "x", "wb")
                                              for a in call.args[1:]):
                self.assertIn(id(call), in_writer, f"line {call.lineno} opens a file for writing")


class Scope(unittest.TestCase):
    def test_allowlist_is_exactly_three_named_scripts_with_reasons(self):
        self.assertEqual(set(ALLOWLIST), {"scripts/build_pc_bundle.py", "scripts/contract_digest.py",
                                          "scripts/slice_guard.py"})
        self.assertEqual(len(ALLOWLIST), 3)
        for rel, reason in ALLOWLIST.items():
            with self.subTest(script=rel):
                self.assertTrue(os.path.isfile(os.path.join(ROOT, *rel.split("/"))))
                self.assertIsInstance(reason, str)
                self.assertTrue(reason.strip())
                self.assertNotIn("\n", reason)

    def test_the_guarded_module_is_named_with_its_reason(self):
        self.assertEqual(GUARDED, "waypoint/guarded_fs.py")
        self.assertTrue(os.path.isfile(os.path.join(ROOT, *GUARDED.split("/"))))
        self.assertNotIn(GUARDED, ALLOWLIST)
        self.assertIsInstance(GUARDED_REASON, str)
        self.assertTrue(GUARDED_REASON.strip())
        self.assertNotIn("\n", GUARDED_REASON)

    def test_only_guarded_fs_and_the_allowlist_are_not_scanned(self):
        modules = all_modules()
        self.assertIn(GUARDED, modules)
        self.assertEqual(set(modules) - set(scanned_files()), {GUARDED} | set(ALLOWLIST))
        self.assertTrue(any(rel.startswith("waypoint/") for rel in scanned_files()))
        self.assertTrue(any(rel.startswith("scripts/") for rel in scanned_files()))

    def test_no_python_source_outside_the_flat_scan(self):
        # The scan lists waypoint/*.py and scripts/*.py only. A .py (or Windows .pyw) file in a
        # subfolder, or one whose suffix differs in case, would be skipped silently; none may exist.
        # Links are not followed (tests/test_no_links_in_package.py fails on any link there).
        listed = set(all_modules())
        for top in SCAN_DIRS:
            for folder, _, files in os.walk(os.path.join(ROOT, top)):
                for name in files:
                    if not name.lower().endswith((".py", ".pyw")):
                        continue
                    rel = os.path.relpath(os.path.join(folder, name), ROOT).replace(os.sep, "/")
                    with self.subTest(file=rel):
                        self.assertIn(rel, listed, "a Python file the flat scan does not see")

    def test_path_deny_is_scanned_and_has_no_baseline_lines(self):
        self.assertIn("waypoint/path_deny.py", scanned_files())
        self.assertEqual(lint_source(pathlib.Path(ROOT, "waypoint", "path_deny.py"), "waypoint/path_deny.py"), {})
        self.assertEqual([raw for entry, _, raw in read_baseline() if raw.startswith("waypoint/path_deny.py::")], [])
        self.assertEqual([line for line in lint_lines() if line.startswith("waypoint/path_deny.py::")], [])


def found(source, relpath="waypoint/x.py"):
    return dict(lint_source(source, relpath))


class Symbols(unittest.TestCase):
    """What is flagged, under every alias, and what is not."""

    FLAGGED = (
        ("open(p)", {("<module>", "open"): 1}),
        ("import builtins\nbuiltins.open(p)", {("<module>", "open"): 1}),
        ("__builtins__.open(p)", {("<module>", "open"): 1}),
        ("from builtins import open as o\no(p)", {("<module>", "open"): 2}),
        ("import io\nio.open(p)", {("<module>", "io.open"): 1}),
        ("import io as i\ni.open(p)", {("<module>", "io.open"): 1}),
        ("from io import open\nopen(p)", {("<module>", "io.open"): 2}),
        ("import _io\n_io.open(p)", {("<module>", "io.open"): 1}),
        ("import _pyio\n_pyio.open(p)", {("<module>", "io.open"): 1}),
        ("import os\nos.open(p, 0)", {("<module>", "os.open"): 1}),
        ("import os\nos.listdir(p)", {("<module>", "os.listdir"): 1}),
        ("import os as o\no.scandir(p)", {("<module>", "os.scandir"): 1}),
        ("from os import listdir\nlistdir(p)", {("<module>", "os.listdir"): 2}),
        ("from os import listdir as ld\nld(p)", {("<module>", "os.listdir"): 2}),
        ("from os import walk, path\nfor x in walk(p): pass", {("<module>", "os.walk"): 2}),
        ("from os import *\nscandir(p)", {("<module>", "os.scandir"): 2, ("<module>", "os.open"): 1,
                                          ("<module>", "os.listdir"): 1, ("<module>", "os.walk"): 1,
                                          ("<module>", "os.fwalk"): 1, ("<module>", "os.startfile"): 1,
                                          ("<module>", "os.unlink"): 1, ("<module>", "os.remove"): 1}),
        # (a star import binds them all; os.startfile since R2b fix 2)
        ("import posix\nposix.listdir(p)", {("<module>", "os.listdir"): 1}),
        ("import nt\nnt.scandir(p)", {("<module>", "os.scandir"): 1}),
        ("import os\nf = os.listdir", {("<module>", "os.listdir"): 1}),
        ("import os\ngetattr(os, 'listdir')(p)", {("<module>", "os.listdir"): 1}),
        ("import os as o\ngetattr(o, 'open')(p, 0)", {("<module>", "os.open"): 1}),
        ("import os\ngetattr(os, 'open', None)", {("<module>", "os.open"): 1}),
        ("import builtins\nbuiltins.getattr(builtins, 'open')(p)", {("<module>", "open"): 1}),
        # The default is recorded where it is written; a call through the parameter counts too (R2b fix 2).
        ("def f(p, opener=open):\n    return opener(p)", {("<module>", "open"): 1, ("f", "open"): 1}),
        ("import sqlite3\nsqlite3.connect(p)", {("<module>", "sqlite3.connect"): 1}),
        ("import sqlite3 as s\ns.connect(p)", {("<module>", "sqlite3.connect"): 1}),
        ("from sqlite3 import connect as c\nc(p)", {("<module>", "sqlite3.connect"): 2}),
        ("from sqlite3 import dbapi2\ndbapi2.connect(p)", {("<module>", "sqlite3.connect"): 1}),
        ("import pkgutil\npkgutil.get_data('waypoint', n)", {("<module>", "pkgutil.get_data"): 1}),
        ("from pkgutil import get_data\nget_data('w', n)", {("<module>", "pkgutil.get_data"): 2}),
        ("import importlib.util\nimportlib.util.spec_from_file_location(n, p)",
         {("<module>", "importlib.util.spec_from_file_location"): 1}),
        ("import importlib.util as iu\niu.spec_from_file_location(n, p)",
         {("<module>", "importlib.util.spec_from_file_location"): 1}),
        ("from importlib import util\nutil.spec_from_file_location(n, p)",
         {("<module>", "importlib.util.spec_from_file_location"): 1}),
        ("from importlib.util import spec_from_file_location as sf\nsf(n, p)",
         {("<module>", "importlib.util.spec_from_file_location"): 2}),
        ("import codecs\ncodecs.open(p)", {("<module>", "codecs.open"): 1}),
        ("import io\nio.FileIO(p)", {("<module>", "io.FileIO"): 1}),
        ("import runpy\nrunpy.run_path(p)", {("<module>", "runpy.run_path"): 1}),
        ("import runpy\nrunpy.run_module(n)", {("<module>", "runpy.run_module"): 1}),
        ("from runpy import run_path as rp\nrp(p)", {("<module>", "runpy.run_path"): 2}),
        ("from importlib.machinery import SourceFileLoader\nSourceFileLoader(n, p)",
         {("<module>", "importlib.machinery.SourceFileLoader"): 2}),
        ("import importlib.machinery as m\nm.SourcelessFileLoader(n, p)",
         {("<module>", "importlib.machinery.SourcelessFileLoader"): 1}),
        ("from importlib import machinery\nmachinery.SourceFileLoader(n, p).exec_module(m)",
         {("<module>", "importlib.machinery.SourceFileLoader"): 1}),
        ("from importlib._bootstrap_external import SourceFileLoader as L\nL(n, p)",
         {("<module>", "importlib.machinery.SourceFileLoader"): 2}),
        ("import importlib._bootstrap_external as be\nbe.SourcelessFileLoader(n, p)",
         {("<module>", "importlib.machinery.SourcelessFileLoader"): 1}),
        ("import importlib._bootstrap_external as be\nbe.spec_from_file_location(n, p)",
         {("<module>", "importlib.util.spec_from_file_location"): 1}),
        ("import _frozen_importlib_external as fe\nfe.SourceFileLoader(n, p)",
         {("<module>", "importlib.machinery.SourceFileLoader"): 1}),
        ("import zipimport\nzipimport.zipimporter(p)", {("<module>", "zipimport.zipimporter"): 1}),
        ("from zipimport import zipimporter\nzipimporter(p).load_module(n)", {("<module>", "zipimport.zipimporter"): 2}),
        ("import glob", {("<module>", "import:glob"): 1}),
        ("from glob import glob\nglob(p)", {("<module>", "import:glob"): 1}),
        ("import pathlib as pl\npl.Path(p).read_text()", {("<module>", "import:pathlib"): 1}),
        ("from shutil import rmtree", {("<module>", "import:shutil"): 1}),
        ("import tempfile, zipfile", {("<module>", "import:tempfile"): 1, ("<module>", "import:zipfile"): 1}),
        ("import zipfile._path", {("<module>", "import:zipfile"): 1}),
        ("from glob import *", {("<module>", "import:glob"): 1}),
        ("import linecache", {("<module>", "import:linecache"): 1}),
        ("__import__('glob')", {("<module>", "import:glob"): 1}),
        ("import importlib\nimportlib.import_module('pathlib')", {("<module>", "import:pathlib"): 1}),
        ("import importlib\nimportlib.import_module('glob').glob(p)", {("<module>", "import:glob"): 1}),
        ("__import__('os').open(p, 0)", {("<module>", "os.open"): 1}),
        ("import importlib\nimportlib.import_module('os').listdir(p)", {("<module>", "os.listdir"): 1}),
        ("import pkgutil\npkgutil.resolve_name('os:open')(p, 0)", {("<module>", "os.open"): 1}),
        ("import os\ngetattr(__import__('os'), 'scandir')(p)", {("<module>", "os.scandir"): 1}),
        ("def read(p):\n    import os\n    return os.listdir(p)", {("read", "os.listdir"): 1}),
        ("class A:\n    def m(self, p):\n        def inner():\n            return open(p)\n        return inner",
         {("A.m.inner", "open"): 1}),
        ("class A:\n    X = open", {("A", "open"): 1}),
        ("def f():\n    import tempfile\n    return tempfile.mkstemp()", {("f", "import:tempfile"): 1}),
        ("def f(p):\n    with open(p) as a, open(p) as b:\n        return a, b", {("f", "open"): 2}),
        ("g = lambda p: open(p)", {("<module>", "open"): 1}),
    )

    NOT_FLAGGED = (
        "import os\nos.path.realpath(p)", "import os\nos.path.abspath(p)", "import os\nos.stat(p)",
        "import os\nos.lstat(p)", "import os\nos.path.exists(p)", "import os\nos.path.isfile(p)",
        "import os\nos.path.isdir(p)", "import os\nos.path.islink(p)", "import os\nos.path.getsize(p)",
        "import os\nos.path.getmtime(p)", "import os.path as op\nop.realpath(p); op.exists(p)",
        "from os import path\npath.isfile(p)", "from os.path import realpath, exists",
        "import os\nos.fdopen(fd)", "import os\nos.replace(a, b); os.makedirs(p)",
        "self.open(p)", "OPENER.open(req)", "import urllib.request\nurllib.request.urlopen(u)",
        "fh.read()", "x = {'open': 1}['open']", "import io\nio.StringIO(s)", "import os\nos.path.join(a, 'open')",
        "def opener(p):\n    return p", "from . import lua_sv\nlua_sv.parse_file(p)",
        "import importlib.util\nimportlib.util.module_from_spec(s)", "getattr(obj, 'open')", "open = 3",
        "import os\nos.environ.get('open')",
        "import importlib.util\nimportlib.util.cache_from_source(p)", "compile(source, p, 'exec')",
        "exec(code, namespace)", "import importlib.machinery\nimportlib.machinery.ModuleSpec(n, None, origin=p)",
        "import importlib\nimportlib.import_module('waypoint.lua_sv')", "import runpy",
    )

    def test_unlink_and_remove_are_flagged(self):  # LED-53b
        for source, symbol in (("import os\nos.unlink(p)", "os.unlink"), ("import os\nos.remove(p)", "os.remove"),
                               ("from os import unlink, remove\nunlink(p); remove(p)", None),
                               ("import posix\nposix.unlink(p)", "os.unlink"), ("import nt\nnt.remove(p)", "os.remove")):
            with self.subTest(source=source):
                self.assertEqual(found(source), {("<module>", symbol): 1} if symbol else
                                 {("<module>", "os.unlink"): 2, ("<module>", "os.remove"): 2})

    def test_flagged_under_every_alias(self):
        for source, expected in self.FLAGGED:
            with self.subTest(source=source):
                self.assertEqual(found(source), expected)

    def test_resolve_and_metadata_calls_are_not_flagged(self):
        for source in self.NOT_FLAGGED:
            with self.subTest(source=source):
                self.assertEqual(found(source), {})

    def test_spellings(self):
        self.assertEqual(canonical("builtins.open"), "open")
        self.assertEqual(canonical("posix.listdir"), "os.listdir")
        self.assertEqual(canonical("posixpath.realpath"), "os.path.realpath")
        self.assertEqual(canonical("_io.open"), "io.open")
        self.assertEqual(canonical("posixx.listdir"), "posixx.listdir")
        self.assertEqual(canonical("os.listdir"), "os.listdir")
        self.assertEqual(canonical("importlib._bootstrap_external.spec_from_file_location"),
                         "importlib.util.spec_from_file_location")
        self.assertEqual(canonical("importlib._bootstrap_external.SourceFileLoader"),
                         "importlib.machinery.SourceFileLoader")
        self.assertEqual(canonical("_frozen_importlib_external.SourcelessFileLoader"),
                         "importlib.machinery.SourcelessFileLoader")
        self.assertEqual(canonical("_frozen_importlib._gcd_import"), "importlib._bootstrap._gcd_import")


class Aliases(unittest.TestCase):
    """Lead ruling 2026-12-03 23:21 CT: an alias of an open is still an open. A module that owns a
    flagged call may appear only as an attribute base, or as getattr/hasattr's first argument with
    a literal name; any other reference is `alias:<module>`."""

    ALIASED = (
        # An assigned name or a default holds the module, so a call through it is recorded too (R2b fix 2).
        ("import os\nfs = os\nfs.open(p, 0)", {("<module>", "alias:os"): 1, ("<module>", "os.open"): 1}),  # review 3
        ("import os\ndef f(m):\n    return m.open(p, 0)\nf(os)", {("<module>", "alias:os"): 1}),  # argument
        ("import os\ndef f(p, m=os):\n    return m.open(p, 0)",
         {("<module>", "alias:os"): 1, ("f", "os.open"): 1}),  # default
        ("import os\nf = lambda p, m=os: m.open(p, 0)",
         {("<module>", "alias:os"): 1, ("<module>", "os.open"): 1}),  # lambda default
        ("import os, io\nmods = [os, io]\nmods[0].open(p, 0)",
         {("<module>", "alias:os"): 1, ("<module>", "alias:io"): 1}),  # container
        ("import os, io\nfor m in (os, io):\n    m.listdir(p)",
         {("<module>", "alias:os"): 1, ("<module>", "alias:io"): 1}),
        ("import os\nkeep = {'fs': os}", {("<module>", "alias:os"): 1}),
        ("import os\ndef fs():\n    return os\nfs().open(p, 0)", {("fs", "alias:os"): 1}),  # return
        ("import os\nclass A:\n    fs = os", {("A", "alias:os"): 1}),
        ("import os\ngetattr(os, name)(p, 0)", {("<module>", "alias:os"): 1}),  # getattr, non-literal
        ("import os\nhasattr(os, name)", {("<module>", "alias:os"): 1}),
        ("import os\ngetattr(os, *names)", {("<module>", "alias:os"): 1}),
        ("import os\nos.__dict__['open'](p, 0)", {("<module>", "alias:os"): 1}),  # dunder
        ("import os\ngetattr(os, '__dict__')['open'](p, 0)", {("<module>", "alias:os"): 1}),
        ("import os\nvars(os)['open'](p, 0)", {("<module>", "alias:os"): 1}),
        ("import os\nos.stat.__self__.open(p, 0)", {("<module>", "alias:os"): 1}),  # dunder below a function
        ("import os\nos._exit", {("<module>", "alias:os"): 1}),  # private
        ("import builtins\nbuiltins.__dict__['open'](p)", {("<module>", "alias:builtins"): 1}),
        ("__builtins__['open'](p)", {("<module>", "alias:builtins"): 1}),
        ("import builtins\nb = builtins", {("<module>", "alias:builtins"): 1}),
        ("import io\nimport functools\nfunctools.partial(getattr, io)", {("<module>", "alias:io"): 1}),
        ("import posix\nfs = posix", {("<module>", "alias:os"): 1}),  # other spellings
        ("import nt as fs\nx = fs", {("<module>", "alias:os"): 1}),
        ("import _io\nx = _io", {("<module>", "alias:io"): 1}),
        ("from sqlite3 import dbapi2\ndb = dbapi2", {("<module>", "alias:sqlite3"): 1}),
        ("import sqlite3\nimport _sqlite3\nx = (sqlite3, _sqlite3)", {("<module>", "alias:sqlite3"): 2}),
        ("import pkgutil, runpy, zipimport, codecs\nx = [pkgutil, runpy, zipimport, codecs]",
         {("<module>", "alias:pkgutil"): 1, ("<module>", "alias:runpy"): 1, ("<module>", "alias:zipimport"): 1,
          ("<module>", "alias:codecs"): 1}),
        ("from importlib import util as u\nu.spec_from_file_location",
         {("<module>", "importlib.util.spec_from_file_location"): 1}),  # an import alias resolves
        ("from importlib import util\nm = util", {("<module>", "alias:importlib.util"): 1}),
        ("import importlib\nm = importlib.util", {("<module>", "alias:importlib.util"): 1}),
        ("import importlib.util\nimportlib.util.__dict__", {("<module>", "alias:importlib.util"): 1}),
        ("from importlib import machinery\nloaders = [machinery]", {("<module>", "alias:importlib.machinery"): 1}),
        ("import importlib\nm = importlib", {("<module>", "alias:importlib"): 1}),
        ("import importlib\nimportlib._bootstrap._gcd_import('os')", {("<module>", "alias:importlib"): 1}),
        ("import _frozen_importlib as b\nb._gcd_import('os')", {("<module>", "alias:importlib"): 1}),
        ("import importlib._bootstrap_external as be\nx = be", {("<module>", "alias:importlib.util"): 1}),
        # Import calls with a literal resolve to the module they return.
        ("m = __import__('os')\nm.open(p, 0)", {("<module>", "alias:os"): 1, ("<module>", "os.open"): 1}),
        ("__import__('os')", {("<module>", "alias:os"): 1}),
        ("__import__('importlib.util', fromlist=['x'])", {("<module>", "alias:importlib.util"): 1}),
        ("__import__('importlib.util')", {("<module>", "alias:importlib"): 1}),  # returns the top package
        ("import importlib\nm = importlib.import_module('sqlite3')", {("<module>", "alias:sqlite3"): 1}),
        ("import importlib\nf = getattr(importlib, 'import_module')('io')", {("<module>", "alias:io"): 1}),
        ("import builtins\nm = builtins.__import__('codecs')", {("<module>", "alias:codecs"): 1}),
        ("import importlib\nm = importlib.__import__('runpy')", {("<module>", "alias:runpy"): 1}),
        ("import pkgutil\nm = pkgutil.resolve_name('os')", {("<module>", "alias:os"): 1}),
        # A non-literal name, or an import function used as a value, is import:<dynamic>.
        ("import importlib\nimportlib.import_module(name)", {("<module>", "import:<dynamic>"): 1}),
        ("import importlib\nimportlib.import_module(name=n)", {("<module>", "import:<dynamic>"): 1}),
        ("import importlib\nimportlib.import_module(f'o{s}').open(p, 0)", {("<module>", "import:<dynamic>"): 1}),
        ("__import__(name)", {("<module>", "import:<dynamic>"): 1}),
        ("__import__(*args)", {("<module>", "import:<dynamic>"): 1}),
        ("__import__('os', fromlist=names)", {("<module>", "import:<dynamic>"): 1}),
        ("__import__('os', level=n)", {("<module>", "import:<dynamic>"): 1}),
        ("import pkgutil\npkgutil.resolve_name(spec)", {("<module>", "import:<dynamic>"): 1}),
        ("imp = __import__", {("<module>", "import:<dynamic>"): 1}),
        ("import importlib\nload = importlib.import_module", {("<module>", "import:<dynamic>"): 1}),
        ("from importlib import import_module as im\nim(n)", {("<module>", "import:<dynamic>"): 1}),
        # load may be __import__ (its default), so load('os') returns os, passed on (R2b fix 2).
        ("def f(load=__import__):\n    return load('os')", {("<module>", "import:<dynamic>"): 1, ("f", "alias:os"): 1}),
        # A def or assignment that shadows getattr is not getattr, so os is its argument (a
        # KNOWN_LIMITS row before R2b fix 1, when the lint took the builtin).
        ('import os\ndef getattr(m, n):\n    return m\ngetattr(os, "path").open(p, 0)', {("<module>", "alias:os"): 1}),
        ('import os\ndef f(p):\n    getattr = g\n    return getattr(os, "open")(p, 0)', {("f", "alias:os"): 1}),
    )

    NO_RECORD = (
        "import os\ngetattr(os, 'O_BINARY', 0)",
        "import os\nhasattr(os, 'fchmod')",
        # os.path owns no flagged call (realpath, exists and the rest are not flagged), so an
        # alias of it adds no open: not recorded.
        "import os\np = os.path",
        "from os import path\np = path",
        "import os.path as op\nx = op",
        "import posixpath\nx = posixpath",
        "import os\nflags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)",
        "import os\nx = os.sep; y = os.name == 'nt'; z = os.environ.get('HOME')",
        "import os\nisinstance(p, os.PathLike)",
        "import os\ndef f(p: os.PathLike) -> os.PathLike:\n    return p",
        "import io\nclass W(io.TextIOWrapper):\n    pass",
        "import os\nos.x = 1",
        "import sys\nx = getattr(sys, name, None)",
        "x = getattr(obj, name)",
        "if __name__ == '__main__':\n    print(__file__, __spec__, __doc__)",
        "class E(Exception):\n    def __init__(self, m):\n        Exception.__init__(self, m)\n"
        "        object.__setattr__(self, 'm', m)",
        "import importlib\nm = importlib.import_module('waypoint.lua_sv')",
        "import importlib\nm = importlib.import_module('.lua_sv', 'waypoint')",
        "m = __import__('os', globals(), None, [], 1)",  # relative: <package>.os, not the stdlib os
        "import os.path",
        "from importlib import util",
        "import os as fs",
        "import os\ndel os",
    )

    def test_aliases_are_recorded(self):
        for source, expected in self.ALIASED:
            with self.subTest(source=source):
                self.assertEqual(found(source), expected)

    def test_attribute_bases_and_literal_lookups_are_not_recorded(self):
        for source in self.NO_RECORD:
            with self.subTest(source=source):
                self.assertEqual(found(source), {})

    def test_owner_modules(self):
        self.assertEqual(owner("os"), ("os", []))
        self.assertEqual(owner("posix.__dict__"), ("os", ["__dict__"]))
        self.assertEqual(owner("os.path"), ("os", ["path"]))
        self.assertEqual(owner("importlib.util"), ("importlib.util", []))
        self.assertEqual(owner("importlib.utilx"), ("importlib", ["utilx"]))
        self.assertEqual(owner("builtins"), ("builtins", []))
        self.assertEqual(owner("builtins.len.__self__"), ("builtins", ["len", "__self__"]))
        self.assertEqual(owner("posixpath"), ("os", ["path"]))
        self.assertEqual(owner("waypoint.lua_sv"), (None, None))
        self.assertEqual(owner("osx"), (None, None))
        self.assertFalse(_private("builtins", ["len", "__self__"]))
        self.assertTrue(_private("builtins", ["__dict__"]))
        self.assertTrue(_private("os", ["stat", "__self__"]))
        # R2b fix 2: the modules of the readers flagged by name.
        self.assertEqual(owner("logging"), ("logging", []))
        self.assertEqual(owner("importlib.resources.files"), ("importlib.resources", ["files"]))
        self.assertEqual(owner("importlib.abc"), ("importlib.abc", []))
        for module in ("argparse", "platform", "winreg"):
            self.assertEqual(owner(module), (module, []))


GUARDED_FS = "from waypoint import guarded_fs as fs\n"
OS_FS = "import os as fs\n"


class Bindings(unittest.TestCase):
    """Review 1 (R2b fix 1): a name bound more than once in one scope (by imports, assignments, def,
    del...) may be any of its bindings, whatever their order or the branch they sit in; a reference
    is recorded for each flagged candidate. Python's scope rules decide which scope's bindings a
    name sees: a function's own names (unless global or nonlocal), else the enclosing functions',
    then the module's; a class body or the module level may also see the next scope out."""

    FLAGGED = (
        # Review 1's example, in both orders, at module level and in a function.
        (GUARDED_FS + OS_FS + "fs.open(p, 0)", {("<module>", "os.open"): 1}),
        (OS_FS + GUARDED_FS + "fs.open(p, 0)", {("<module>", "os.open"): 1}),
        ("def f(p):\n    from waypoint import guarded_fs as fs\n    import os as fs\n    return fs.open(p, 0)",
         {("f", "os.open"): 1}),
        ("def f(p):\n    import os as fs\n    from waypoint import guarded_fs as fs\n    return fs.open(p, 0)",
         {("f", "os.open"): 1}),
        ("from waypoint.guarded_fs import scandir as ls\nfrom os import listdir as ls\nls(p)",
         {("<module>", "os.listdir"): 2}),
        ("from os import listdir as ls\nfrom waypoint.guarded_fs import scandir as ls\nls(p)",
         {("<module>", "os.listdir"): 2}),
        # An import and an assignment, either order; the use before or after.
        (OS_FS + "fs = g\nfs.open(p, 0)", {("<module>", "os.open"): 1}),
        ("fs = g\n" + OS_FS + "fs.open(p, 0)", {("<module>", "os.open"): 1}),
        ("fs.open(p, 0)\n" + OS_FS, {("<module>", "os.open"): 1}),
        ("def f(p):\n    fs = g\n    import os as fs\n    return fs.open(p, 0)", {("f", "os.open"): 1}),
        ("def f(p):\n    with g() as fs:\n        pass\n    import os as fs\n    return fs.open(p, 0)",
         {("f", "os.open"): 1}),
        # if/else and try/except, either branch.
        ("if c:\n    import os as fs\nelse:\n    from waypoint import guarded_fs as fs\nfs.open(p, 0)",
         {("<module>", "os.open"): 1}),
        ("if c:\n    from waypoint import guarded_fs as fs\nelse:\n    import os as fs\nfs.open(p, 0)",
         {("<module>", "os.open"): 1}),
        ("try:\n    from waypoint import guarded_fs as fs\nexcept ImportError:\n    import os as fs\nfs.open(p, 0)",
         {("<module>", "os.open"): 1}),
        ("try:\n    import os as fs\nexcept ImportError:\n    from waypoint import guarded_fs as fs\nfs.open(p, 0)",
         {("<module>", "os.open"): 1}),
        ("def f(p):\n    try:\n        from waypoint import guarded_fs as fs\n    except ImportError:\n"
         "        import os as fs\n    return fs.open(p, 0)", {("f", "os.open"): 1}),
        # A later del unbinds nothing for the lint.
        (OS_FS + "del fs\n" + GUARDED_FS + "fs.open(p, 0)", {("<module>", "os.open"): 1}),
        (GUARDED_FS + OS_FS + "del fs\nfs.open(p, 0)", {("<module>", "os.open"): 1}),
        ("def f(p):\n    import os as fs\n    del fs\n    from waypoint import guarded_fs as fs\n"
         "    return fs.open(p, 0)", {("f", "os.open"): 1}),
        # Two flagged candidates: one symbol each. An alias candidate is an alias.
        ("import os as fs\nimport io as fs\nfs.open(p)", {("<module>", "os.open"): 1, ("<module>", "io.open"): 1}),
        ("import sqlite3 as db\nfrom waypoint import guarded_fs as db\ndb.connect(p)",
         {("<module>", "sqlite3.connect"): 1}),
        ("import os as m\nfrom waypoint import guarded_fs as m\nx = m", {("<module>", "alias:os"): 1}),
        # A function-local import shadows a module-level one inside the function.
        (GUARDED_FS + "def f(p):\n    import os as fs\n    return fs.open(p, 0)", {("f", "os.open"): 1}),
        # A function sees the module's bindings of a name it does not bind, wherever they sit.
        (GUARDED_FS + "def f(p):\n    return fs.open(p, 0)\n" + OS_FS, {("f", "os.open"): 1}),
        (GUARDED_FS + "def f(p):\n    return fs.open(p, 0)\nif c:\n    import os as fs", {("f", "os.open"): 1}),
        # global: a function's import of a global name binds the module's name.
        (GUARDED_FS + "def load():\n    global fs\n    import os as fs\ndef f(p):\n    return fs.open(p, 0)",
         {("f", "os.open"): 1}),
        ("def load():\n    global fs\n    import os as fs\ndef f(p):\n    return fs.open(p, 0)", {("f", "os.open"): 1}),
        (GUARDED_FS + "def f(p):\n    global fs\n    return fs.open(p, 0)\ndef load():\n    global fs\n"
         "    import os as fs", {("f", "os.open"): 1}),
        # nonlocal: an inner function's import binds the enclosing function's name.
        ("def outer(p):\n    from waypoint import guarded_fs as fs\n    def load():\n        nonlocal fs\n"
         "        import os as fs\n    load()\n    return fs.open(p, 0)", {("outer", "os.open"): 1}),
        ("def outer(p):\n    import os as fs\n    def inner():\n        return fs.open(p, 0)\n    return inner",
         {("outer.inner", "os.open"): 1}),
        # A class body is a scope like the others; its methods skip it and see the module.
        ("class A:\n    from waypoint import guarded_fs as fs\n    if c:\n        import os as fs\n"
         "    x = fs.open(p, 0)", {("A", "os.open"): 1}),
        (OS_FS + "class A:\n    x = fs.open(p, 0)", {("A", "os.open"): 1}),
        (OS_FS + "class A:\n    from waypoint import guarded_fs as fs\n    def m(self, p):\n"
         "        return fs.open(p, 0)", {("A.m", "os.open"): 1}),
        # A builtin's name bound to a module is the module (called, it is an alias).
        ("import os as open\nopen(p, 0)", {("<module>", "alias:os"): 1}),
    )

    NOT_FLAGGED = (
        # A function-local import shadows a module-level one: inside the function the name is
        # only ever the local one (before the import runs it is unbound, not the module's).
        (OS_FS + "def f(p):\n    from waypoint import guarded_fs as fs\n    return fs.open(p, 0)"),
        (OS_FS + "def f(p):\n    fs = g\n    return fs.open(p, 0)"),
        # An inner function's import does not reach the outer one; a class's does not reach its methods.
        ("def f(p):\n    from waypoint import guarded_fs as fs\n    def g():\n        import os as fs\n"
         "        fs.stat(p)\n    return fs.open(p, 0)"),
        (GUARDED_FS + "class A:\n    import os as fs\n    def m(self, p):\n        return fs.open(p, 0)"),
        # Parameters and comprehension variables are local; what is passed in is checked where it is passed.
        ("import os\ndef f(os, p):\n    return os.open(p, 0)"),
        ("import os\nx = [os.open(p, 0) for os in handles]"),
    )

    def test_any_binding_in_a_scope(self):
        for source, expected in self.FLAGGED:
            with self.subTest(source=source):
                self.assertEqual(found(source), expected)

    def test_python_scopes_keep_other_bindings_out(self):
        for source in self.NOT_FLAGGED:
            with self.subTest(source=source):
                self.assertEqual(found(source), {})


class Readers(unittest.TestCase):
    """Review 2 (R2b fix 2): the stdlib's other readers. A module whose API opens, lists, loads or
    writes a path the caller gives is flagged on import (`import:<module>`, as glob, pathlib, shutil,
    tempfile and zipfile are). A reader in a module that other code imports for other reasons (os,
    sqlite3, pkgutil, importlib, argparse, logging, platform, winreg), or one reachable as an
    attribute of such a module, is flagged by name, so each call counts."""

    MODULES = (
        "gzip", "bz2", "lzma", "tarfile", "zipapp",  # compressed files and archives
        "dbm", "shelve",  # key-value files
        "wave", "mailbox", "netrc", "configparser", "mimetypes", "gettext", "http.cookiejar",  # files read by name
        "xml.etree", "xml.dom", "xml.sax",  # parse(<path>)
        "http.server", "filecmp", "tabnanny", "py_compile", "compileall", "pyclbr", "modulefinder", "tokenize",
        "trace", "profile", "cProfile", "pstats", "tracemalloc", "doctest", "pydoc", "site", "unittest", "optparse",
        "ssl", "ctypes", "tkinter", "turtle", "webbrowser", "pty", "venv", "ensurepip",
        "logging.config", "logging.handlers",
        "importlib.resources", "importlib.metadata", "importlib.readers", "importlib.simple",
        # Removed in 3.13, still importable on 3.12.
        "aifc", "sunau", "imghdr", "sndhdr", "uu", "pipes", "mailcap", "nntplib", "msilib", "spwd",
        # C modules that open a path.
        "_winapi", "_dbm", "_gdbm", "_ssl", "_ctypes", "_tkinter", "_imp",
    )
    REMOVED_IN_3_13 = frozenset({"aifc", "sunau", "imghdr", "sndhdr", "uu", "pipes", "mailcap", "nntplib", "msilib",
                                 "spwd"})
    CALLS = (
        "os.startfile", "sqlite3.Connection", "pkgutil.iter_modules", "pkgutil.walk_packages", "pkgutil.get_importer",
        "importlib.machinery.ExtensionFileLoader", "importlib.machinery.FileFinder", "importlib.machinery.PathFinder",
        "importlib.abc.FileLoader", "argparse.FileType", "logging.FileHandler", "logging.basicConfig",
        "platform.libc_ver", "winreg.LoadKey", "winreg.SaveKey",
    )
    RESOURCES = tuple(f"importlib.resources.{name}" for name in (
        "files", "as_file", "read_binary", "read_text", "open_binary", "open_text", "path", "contents", "is_resource"))

    FLAGGED = (
        # Review 2's two examples.
        ("import gzip\ngzip.open(p)", {("<module>", "import:gzip"): 1}),
        ("import importlib.resources\nimportlib.resources.read_binary('waypoint', n)",
         {("<module>", "import:importlib.resources"): 1, ("<module>", "importlib.resources.read_binary"): 1}),
        ("from gzip import open as gz\ngz(p)\ngz(q)", {("<module>", "import:gzip"): 1}),
        ("def f(p):\n    import bz2, lzma, tarfile\n    return tarfile.open(p)",
         {("f", "import:bz2"): 1, ("f", "import:lzma"): 1, ("f", "import:tarfile"): 1}),
        ("import xml.etree.ElementTree as ET\nET.parse(p)", {("<module>", "import:xml.etree"): 1}),
        ("from xml.etree.ElementTree import parse", {("<module>", "import:xml.etree"): 1}),
        ("import dbm.sqlite3", {("<module>", "import:dbm"): 1}),
        # importlib.resources: its readers by name (each call counts) and the module on import.
        ("from importlib import resources\nresources.files('waypoint').joinpath(n).read_text()",
         {("<module>", "import:importlib.resources"): 1, ("<module>", "importlib.resources.files"): 1}),
        ("from importlib.resources import files as f\nf('w')\nf('x')",
         {("<module>", "import:importlib.resources"): 1, ("<module>", "importlib.resources.files"): 2}),
        ("import importlib.resources as r\nr.read_text('w', n)\nr.open_binary('w', n)\nr.as_file(t)",
         {("<module>", "import:importlib.resources"): 1, ("<module>", "importlib.resources.read_text"): 1,
          ("<module>", "importlib.resources.open_binary"): 1, ("<module>", "importlib.resources.as_file"): 1}),
        ("import importlib\nimportlib.resources.files('w')\nimportlib.resources.path('w', n)",
         {("<module>", "importlib.resources.files"): 1, ("<module>", "importlib.resources.path"): 1}),
        ("import importlib\ngetattr(importlib.resources, 'contents')('w')",
         {("<module>", "importlib.resources.contents"): 1}),
        ("import importlib\nrd = importlib.resources.is_resource\nrd('w', n)",
         {("<module>", "importlib.resources.is_resource"): 2}),
        # A reader module reached as an attribute of its package is flagged where it is reached.
        ("import importlib\nimportlib.resources.abc.Traversable", {("<module>", "import:importlib.resources"): 1}),
        ("import importlib\nr = importlib.resources\nr.files('w')",
         {("<module>", "import:importlib.resources"): 1, ("<module>", "importlib.resources.files"): 1}),
        ("import importlib\ngetattr(importlib, 'metadata').distributions(path=[p])",
         {("<module>", "import:importlib.metadata"): 1}),
        ("import xml\nxml.etree.ElementTree.parse(p)", {("<module>", "import:xml.etree"): 1}),
        ("import http.client\nhttp.server.SimpleHTTPRequestHandler", {("<module>", "import:http.server"): 1}),
        ("import logging\nlogging.handlers.RotatingFileHandler(p)", {("<module>", "import:logging.handlers"): 1}),
        # The module __import__ loads is the one named, though it returns the top package.
        ("__import__('importlib.resources').resources.files('w')",
         {("<module>", "import:importlib.resources"): 1, ("<module>", "importlib.resources.files"): 1}),
        # A flagged class used as a value is recorded; as an annotation it is a type, not an open.
        ("import sqlite3\ncon = sqlite3.Connection(p)", {("<module>", "sqlite3.Connection"): 1}),
        ("import sqlite3\ncon: sqlite3.Connection = sqlite3.Connection(p)", {("<module>", "sqlite3.Connection"): 1}),
        ("import sqlite3\nisinstance(c, sqlite3.Connection)", {("<module>", "sqlite3.Connection"): 1}),
        ("import _sqlite3\n_sqlite3.Connection(p)", {("<module>", "sqlite3.Connection"): 1}),
        ("import nt\nnt.startfile(p)", {("<module>", "os.startfile"): 1}),
        ("import _frozen_importlib_external as fe\nfe.FileFinder(p)", {("<module>", "importlib.machinery.FileFinder"): 1}),
        ("from importlib._bootstrap_external import FileLoader\nFileLoader(n, p).get_data(p)",
         {("<module>", "importlib.abc.FileLoader"): 2}),
        ("import importlib._bootstrap_external as be\nbe.ExtensionFileLoader(n, p)\nbe.PathFinder.find_spec(n, [p])",
         {("<module>", "importlib.machinery.ExtensionFileLoader"): 1, ("<module>", "importlib.machinery.PathFinder"): 1}),
        ("from logging import *\nbasicConfig(filename=p)",
         {("<module>", "logging.basicConfig"): 2, ("<module>", "logging.FileHandler"): 1}),
    )

    NOT_FLAGGED = (
        "import mmap\nmmap.mmap(fd, 0)",  # takes a descriptor, like os.fdopen: the open is elsewhere
        "import sqlite3\ndef f(con: sqlite3.Connection) -> sqlite3.Connection:\n    return con",
        "import sqlite3\ncon.row_factory = sqlite3.Row",
        "import io\ndef f(fh: io.FileIO):\n    return fh",
        "import logging\nlog = logging.getLogger(__name__)\nlog.info(m)",
        "import argparse\nargparse.ArgumentParser(prog='x').parse_args()",
        "import platform\nplatform.system()",
        "import zoneinfo\nzoneinfo.ZoneInfo('America/Chicago')",
        "import http.client\nhttp.client.HTTPSConnection(h)",
        "import importlib\nimportlib.util.find_spec(n)",
        "import pkgutil\npkgutil.get_data",  # an existing symbol: still one record, see Symbols
    )

    def test_the_reader_lists(self):
        self.assertEqual(set(READ_MODULES), set(self.MODULES))
        self.assertTrue(set(self.CALLS) | set(self.RESOURCES) <= FLAGGED_CALLS)
        for module in self.MODULES:
            with self.subTest(module=module):
                top = module.split(".")[0]
                self.assertTrue(top in sys.stdlib_module_names or module in self.REMOVED_IN_3_13)
                self.assertEqual(_module_import(module), module)
        for symbol in self.CALLS + self.RESOURCES:
            with self.subTest(symbol=symbol):
                self.assertIn(symbol.split(".")[0], sys.stdlib_module_names)
                self.assertIsNotNone(owner(symbol)[0], "a reader flagged by name lies under an owner module")

    def test_every_import_form_of_a_reader_module(self):
        for module in self.MODULES:
            expected = {("<module>", f"import:{module}"): 1}
            parent, _, leaf = module.rpartition(".")
            sources = [f"import {module}", f"import {module} as x", f"from {module} import y",
                       f"__import__({module!r}).x", f"__import__({module!r}, fromlist=['y']).y",
                       f"import importlib\nimportlib.import_module({module!r}).x"]
            if parent:
                sources += [f"from {parent} import {leaf}", f"import {parent}\n{parent}.{leaf}.x",
                            f"import {parent}\ngetattr({parent}, {leaf!r}).x"]
            for source in sources:
                with self.subTest(source=source):
                    self.assertEqual(found(source), expected)

    def test_every_form_of_a_reader_flagged_by_name(self):
        for symbol in self.CALLS:
            module, _, name = symbol.rpartition(".")
            rows = (
                (f"import {module}\n{module}.{name}(p)", {("<module>", symbol): 1}),
                (f"from {module} import {name}\n{name}(p)", {("<module>", symbol): 2}),
                (f"from {module} import {name} as x\nx(p)\nx(q)", {("<module>", symbol): 3}),
                (f"import {module} as m\ngetattr(m, {name!r})(p)", {("<module>", symbol): 1}),
                (f"import {module}\nx = {module}.{name}\nx(p)\nx(q)", {("<module>", symbol): 3}),
                (f"import {module}\nm = {module}\nm.{name}(p)", {("<module>", f"alias:{module}"): 1,
                                                                ("<module>", symbol): 1}),
                (f"def f(p):\n    import {module}\n    return {module}.{name}(p)", {("f", symbol): 1}),
            )
            for source, expected in rows:
                with self.subTest(source=source):
                    self.assertEqual(found(source), expected)

    def test_readers_are_flagged(self):
        for source, expected in self.FLAGGED:
            with self.subTest(source=source):
                self.assertEqual(found(source), expected)

    def test_descriptors_types_and_other_calls_are_not_flagged(self):
        for source in self.NOT_FLAGGED[:-1]:
            with self.subTest(source=source):
                self.assertEqual(found(source), {})
        self.assertEqual(found(self.NOT_FLAGGED[-1]), {("<module>", "pkgutil.get_data"): 1})


class Calls(unittest.TestCase):
    """Review 2 (R2b fix 2): a name bound to a flagged function or module (an assignment, `:=`, an
    annotated, chained or tuple-to-tuple assignment, a parameter's default) holds what its value
    resolves to. The value is recorded where it is written, and each later reference to the name, a
    call or a value, is recorded again: a binding and N calls through it count N + 1."""

    FLAGGED = (
        # Review 2's example: each call through the assigned name counts.
        ("import os\ndef f(path, flags):\n    opener = os.open\n    opener(path, flags)\n    return opener(path, flags)",
         {("f", "os.open"): 3}),
        ("import os\nopener = os.open\nopener(p, 0)", {("<module>", "os.open"): 2}),
        ("import io\nrd = io.open\nrd(p)\nrd(q)\nrd(r)", {("<module>", "io.open"): 4}),
        ("from os import open as o\no(p, 0)\no(q, 0)", {("<module>", "os.open"): 3}),
        ("o = open\no(p)", {("<module>", "open"): 2}),
        # Bound at module level, called in a function (before or after the binding in the file).
        ("import os\nopener = os.open\ndef f(p):\n    return opener(p, 0)",
         {("<module>", "os.open"): 1, ("f", "os.open"): 1}),
        ("def f(p):\n    return opener(p, 0)\nimport os\nopener = os.open",
         {("<module>", "os.open"): 1, ("f", "os.open"): 1}),
        ("def load():\n    global opener\n    import os\n    opener = os.open\ndef f(p):\n    return opener(p, 0)",
         {("load", "os.open"): 1, ("f", "os.open"): 1}),
        # The conservative multi-binding rule (R2b fix 1): either branch may hold it.
        ("from waypoint import guarded_fs\nimport os\nif c:\n    opener = guarded_fs.open\nelse:\n"
         "    opener = os.open\nopener(p, 0)", {("<module>", "os.open"): 2}),
        ("from waypoint import guarded_fs\nimport os\nopener = guarded_fs.open if c else os.open\nopener(p, 0)",
         {("<module>", "os.open"): 2}),
        ("opener = custom or open\nopener(p)", {("<module>", "open"): 2}),
        # Other binding forms.
        ("import os, io\na, b = os.open, io.open\na(p, 0)\nb(p)", {("<module>", "os.open"): 2, ("<module>", "io.open"): 2}),
        ("import os\na = b = os.listdir\na(p)\nb(p)", {("<module>", "os.listdir"): 3}),
        ("import os\nopener: object = os.open\nopener(p, 0)", {("<module>", "os.open"): 2}),
        ("import os\nif (o := os.open):\n    o(p, 0)", {("<module>", "os.open"): 2}),
        ("import os\no = getattr(os, 'scandir')\no(p)", {("<module>", "os.scandir"): 2}),
        ("import os\na = os.open\nb = a\nb(p, 0)", {("<module>", "os.open"): 3}),  # a, then b
        ("import os\ndef f(p, opener=os.open):\n    return opener(p, 0)", {("<module>", "os.open"): 1, ("f", "os.open"): 1}),
        ("def f(p, *, rd=open):\n    return rd(p), rd(p)", {("<module>", "open"): 1, ("f", "open"): 2}),
        ("import os\nopener = os.open\ng(opener)", {("<module>", "os.open"): 2}),  # passed on as a value
        ("class A:\n    rd = open\n    x = rd(p)", {("A", "open"): 2}),
        ("import sqlite3\nconnect = sqlite3.connect\ndef f(p):\n    return connect(p)",
         {("<module>", "sqlite3.connect"): 1, ("f", "sqlite3.connect"): 1}),
        # A module bound to a name: the alias where it is bound, then each call through the name.
        ("import os\nfs = os\nfs.open(p, 0)\nfs.listdir(p)",
         {("<module>", "alias:os"): 1, ("<module>", "os.open"): 1, ("<module>", "os.listdir"): 1}),
        # A cycle of names ends: a, b and the call each record.
        ("import os\na = os.open\na = b\nb = a\nb(p, 0)", {("<module>", "os.open"): 4}),
    )

    NOT_FLAGGED = (
        "opener = make_opener()\nopener(p)",
        "from waypoint import guarded_fs\nopener = guarded_fs.open\nopener(p, what='p')",
        "import os\njoin = os.path.join\njoin(a, b)",
        "a = b\nb = a\na(p)",
        "import os\ndef f(opener):\n    return opener(p, 0)",  # a parameter with no default
        "import os\nfor opener in openers:\n    opener(p, 0)",
        "import os\nwith ctx() as opener:\n    opener(p, 0)",
        "open = g\nopen(p)",  # a module binding hides the builtin (R2b fix 1)
    )

    def test_calls_through_a_bound_name_count(self):
        for source, expected in self.FLAGGED:
            with self.subTest(source=source):
                self.assertEqual(found(source), expected)

    def test_names_bound_to_other_values_record_nothing(self):
        for source in self.NOT_FLAGGED:
            with self.subTest(source=source):
                self.assertEqual(found(source), {})

    # R2c (review 3 of R2b, Fable's re-plan): bound values resolve to a true fixed point over a bounded
    # domain, so any chain of names is followed to its end and the lint ends on every file.
    @staticmethod
    def reverse_chain(n):
        """f calls a0; a0 = a1, ..., a<n-1> = open, in the source order that needs one pass per name."""
        return ("def f(p):\n    return a0(p)\n" + "".join(f"a{i} = a{i + 1}\n" for i in range(n - 1))
                + f"a{n - 1} = open\n")

    def test_a_reverse_order_chain_of_names_ending_in_open_records_the_call(self):
        # Review 3's example is 21 names; R2b stopped after 20 passes and recorded nothing in f.
        for n in (21, 50, 200):
            with self.subTest(names=n):
                self.assertEqual(found(self.reverse_chain(n)), {("f", "open"): 1, ("<module>", "open"): n})

    def test_name_parts_leaves_two_parts_below_every_flagged_name(self):
        names = (FLAGGED_CALLS | set(FLAGGED_MODULES) | set(OWNER_MODULES) | IMPORTERS | ATTR_FUNCS | {DECORATOR}
                 | {name for pair in SPELLINGS for name in pair if name})
        longest = max(name.count(".") + 1 for name in names)
        self.assertEqual(longest, 3)
        self.assertLessEqual(longest + 2, NAME_PARTS)

    def test_a_name_bound_to_its_own_attribute_ends(self):
        # Each pass adds one part (datetime.datetime.datetime...); a fixed point with no bound never ends.
        self.assertEqual(found("import datetime\ndatetime = datetime.datetime\ndatetime.now()"), {})

    TWO_BRANCHES = "import config\nc = config\nif x:\n    c = c.dev\nelse:\n    c = c.prod\nc.open(p)"

    @staticmethod
    def bound_names(source):
        """Every name a bound value in the file holds after the lint's fixed point."""
        return {name for value in Lint(ast.parse(source), "waypoint").scopes[0][1].values for name in value.result}

    def test_a_name_bound_to_its_own_attributes_in_two_branches_ends(self):
        # Not in R2c 1/3: at R2b's lint (20 passes, no bound) the names double each pass and exhaust memory.
        self.assertEqual(found(self.TWO_BRANCHES), {})
        # config, then each of .dev / .prod up to NAME_PARTS parts: 1 + 2 + 4 + 8 + 16 names.
        self.assertEqual(len(self.bound_names(self.TWO_BRANCHES) - {None}), 2 ** NAME_PARTS - 1)

    def test_no_value_holds_a_name_longer_than_name_parts(self):
        for source in (self.TWO_BRANCHES, "import datetime\ndatetime = datetime.datetime", self.reverse_chain(200)):
            with self.subTest(source=source[:40]):
                names = self.bound_names(source) - {None}
                self.assertTrue(names)
                self.assertLessEqual(max(name.count(".") + 1 for name in names), NAME_PARTS)
        # Kept up to exactly NAME_PARTS parts; the longer one is a value the lint does not resolve.
        self.assertEqual(self.bound_names("import datetime\ndatetime = datetime.datetime"),
                         {".".join(["datetime"] * parts) for parts in range(2, NAME_PARTS + 1)} | {None})

    def test_one_more_call_through_the_name_fails_the_baseline(self):
        before = "import os\ndef f(path, flags):\n    opener = os.open\n    a = opener(path, flags)\n    return a\n"
        self.assertEqual(baseline_entries(before), ["waypoint/x.py::f::os.open::2"])
        after = before.replace("    return a\n", "    b = opener(path, flags)\n    return a, b\n")
        self.assertEqual(compare(baseline_entries(after), baseline_entries(before)),
                         (["waypoint/x.py::f::os.open::3"], ["waypoint/x.py::f::os.open::2"]))
        # Bound at module level and called from a new function: a new line.
        before = "import os\nopener = os.open\ndef f(p):\n    return opener(p, 0)\n"
        after = before + "def g(p):\n    return opener(p, 1)\n"
        self.assertEqual(compare(baseline_entries(after), baseline_entries(before)),
                         (["waypoint/x.py::g::os.open::1"], []))

    # R2c fix 1 (review 1 of R2c): the walk recurses, so a file Python parses but deeper than MAX_DEPTH
    # AST levels is not walked. It is the one symbol `<module>::unscannable`, which fails the baseline test.
    UNSCANNABLE = {("<module>", "<module>::unscannable"): 1}
    DEEP = {  # n nested levels; ast.parse takes each at n = 700 (R2b's walk raised RecursionError there)
        "unary": lambda n: "x = " + "+" * n + "1\nopen(p)\n",  # review 1's example
        "binop": lambda n: "x = 1" + " + 1" * n + "\nopen(p)\n",
        "attribute": lambda n: "x = a" + ".b" * n + "\nopen(p)\n",
        "call": lambda n: "x = f" + "()" * n + "\nopen(p)\n",
    }

    @staticmethod
    def from_deep_stack(frames, source):
        """found(source), called with `frames` more frames on the stack."""
        return Calls.from_deep_stack(frames - 1, source) if frames else found(source)

    def test_a_file_too_deep_to_walk_is_unscannable_on_every_run(self):
        for shape, make in self.DEEP.items():
            with self.subTest(shape=shape):
                self.assertEqual(found(make(700)), self.UNSCANNABLE)
                self.assertEqual(found(make(700)), self.UNSCANNABLE)  # the same on a second run
                self.assertEqual(self.from_deep_stack(250, make(700)), self.UNSCANNABLE)

    def test_the_depth_bound_does_not_depend_on_the_callers_stack(self):
        at_bound = self.DEEP["unary"](MAX_DEPTH - 3)  # Module, Assign, then n UnaryOps and a Constant
        self.assertEqual(_depth(ast.parse(at_bound)), MAX_DEPTH)
        beyond = self.DEEP["unary"](MAX_DEPTH - 2)
        for frames in (0, 250):
            with self.subTest(frames=frames):
                self.assertEqual(self.from_deep_stack(frames, at_bound), {("<module>", "open"): 1})
                self.assertEqual(self.from_deep_stack(frames, beyond), self.UNSCANNABLE)

    def test_a_file_of_normal_depth_is_walked_as_before(self):
        for shape, make in self.DEEP.items():
            with self.subTest(shape=shape):
                self.assertEqual(found(make(50)), {("<module>", "open"): 1})

    def test_an_unscannable_file_fails_the_baseline_test(self):
        actual = lint_lines()
        self.assertEqual([line for line in actual if "unscannable" in line], [])  # none on this tree
        self.assertEqual(baseline_entries(self.DEEP["unary"](700)),
                         ["waypoint/x.py::<module>::<module>::unscannable::1"])
        rel = "waypoint/addon_checks.py"  # a scanned module with baseline lines, made too deep to walk
        source = pathlib.Path(ROOT, rel).read_bytes() + b"\n" + self.DEEP["unary"](700).encode()
        extra = baseline_entries(source, rel)
        self.assertEqual(extra, [f"{rel}::<module>::<module>::unscannable::1"])
        self.assertTrue(LINE.match(f"{extra[0]}  # {OWNERS[rel]}"))
        new, stale = compare([line for line in actual if not line.startswith(rel + "::")] + extra, actual)
        self.assertEqual(new, extra)
        self.assertEqual(stale, [line for line in actual if line.startswith(rel + "::")])
        self.assertIn(f"  + {extra[0]}", describe(new, stale))

    # R2c fix 3 (review 3 of R2c): a file is read as bytes and parsed as Python reads it; any error is `unscannable`.
    UNSCANNABLE_LINE = ["waypoint/x.py::<module>::<module>::unscannable::1"]

    @staticmethod
    def scan(data):
        """lint_lines() of a temporary tree whose one scanned file, waypoint/x.py, holds data (bytes)."""
        import tempfile
        with tempfile.TemporaryDirectory() as root:  # the only place a test writes
            for folder in SCAN_DIRS:
                os.mkdir(os.path.join(root, folder))
            pathlib.Path(root, "waypoint", "x.py").write_bytes(data)
            return lint_lines(root)

    def test_a_file_is_scanned_from_its_bytes_as_python_reads_it(self):
        for name, data in (("UTF-8 BOM", b"\xef\xbb\xbfopen(p)\n"), ("latin-1", b"# coding: latin-1\nx = '\xe9'\nopen(p)\n"),
                           ("shebang, then a coding line",
                            b"#!/usr/bin/env python3\n# -*- coding: latin-1 -*-\nx = '\xe9'\nopen(p)\n"),
                           ("CRLF", b"x = 1\r\nopen(p)\r\n")):
            with self.subTest(file=name):
                compile(data, "x.py", "exec")  # Python takes it
                self.assertEqual(self.scan(data), ["waypoint/x.py::<module>::open::1"])

    def test_a_file_python_refuses_is_unscannable_on_every_run(self):
        for name, data in (("bad UTF-8", b"x = '\xff'\n"), ("unknown coding", b"# coding: no-such-codec\nopen(p)\n"),
                           ("NUL byte", b"x = 1\x00\nopen(p)\n"), ("def f(:", b"def f(:\nopen(p)\n"),
                           ("700 parentheses", ("x = " + "(" * 700 + "1" + ")" * 700 + "\nopen(p)\n").encode()),
                           ("100000 unary", ("x = " + "+" * 100000 + "1\nopen(p)\n").encode()),
                           ("100000 binop", ("x = 1" + " + 1" * 100000 + "\nopen(p)\n").encode())):
            with self.subTest(file=name):
                with self.assertRaises((SyntaxError, MemoryError, RecursionError)):
                    compile(data, "x.py", "exec")  # Python refuses it
                self.assertEqual(self.scan(data), self.UNSCANNABLE_LINE)
                self.assertEqual(self.scan(data), self.UNSCANNABLE_LINE)  # the same on a second run

    def test_any_error_reading_parsing_or_walking_a_file_is_unscannable(self):
        from unittest import mock
        for target, name, error in ((pathlib.Path, "read_bytes", PermissionError(13, "denied")),
                                    (ast, "parse", ValueError("injected")), (Lint, "visit", KeyError("injected"))):
            with self.subTest(fails=name), mock.patch.object(target, name, side_effect=error):
                self.assertEqual(self.scan(b"open(p)\n"), self.UNSCANNABLE_LINE)
        # ast.parse takes `nonlocal` at module level (compile refuses it); R2c's walk raised AttributeError on it.
        self.assertEqual(self.scan(b"nonlocal open\nopen(p)\n"), self.UNSCANNABLE_LINE)

    def test_an_unscannable_file_is_never_written_to_the_baseline_and_the_failure_says_why(self):
        lines = self.scan(b"x = '\xff'\n")
        with self.assertRaises(SystemExit) as refused:
            baseline_text(lines)
        self.assertIn("waypoint/x.py::<module>::<module>::unscannable::1  (SyntaxError: ", str(refused.exception))
        self.assertIn("  + waypoint/x.py::<module>::<module>::unscannable::1  (SyntaxError: ", describe(lines, []))


def baseline_entries(source, relpath="waypoint/x.py"):
    """The baseline entries one file's source gives."""
    return sorted(f"{relpath}::{function}::{symbol}::{count}"
                  for (function, symbol), count in lint_source(source, relpath).items())


class Limits(unittest.TestCase):
    def test_known_limits_are_not_flagged(self):
        # Each row is a form the lint does not flag today (a documented limit, not a bug to rely on).
        # A source row records nothing; a (before, after) row changes no baseline line.
        # If the lint learns one, this fails: move the row to Aliases and update the docs.
        self.assertLessEqual(len(KNOWN_LIMITS), 8, "keep the limits table short")
        for limit, source in KNOWN_LIMITS:
            with self.subTest(limit=limit):
                self.assertTrue(limit.strip())
                if isinstance(source, tuple):
                    before, after = source
                    self.assertNotEqual(before, after)
                    self.assertTrue(baseline_entries(before), "the pair must have raw reads")
                    self.assertEqual(baseline_entries(after), baseline_entries(before))
                    self.assertEqual(compare(baseline_entries(after), baseline_entries(before)), ([], []))
                else:
                    self.assertEqual(found(source), {})

    def test_a_swap_inside_one_function_is_a_known_limit(self):
        # Review 1 (R2b fix 1): the ratchet is per file, function and symbol count, not per line.
        pairs = [source for _, source in KNOWN_LIMITS if isinstance(source, tuple)]
        self.assertEqual(len(pairs), 1)
        before, after = pairs[0]
        self.assertEqual(baseline_entries(before), ["waypoint/x.py::f::open::1"])
        # The same new read in another function, or a second one in the same function, does show.
        self.assertEqual(compare(baseline_entries(after + "def g(p):\n    return open(p)\n"),
                                 baseline_entries(before)), (["waypoint/x.py::g::open::1"], []))
        self.assertEqual(compare(baseline_entries(before.replace("guarded_fs.open(q, what='q')", "open(q)")),
                                 baseline_entries(before)),
                         (["waypoint/x.py::f::open::2"], ["waypoint/x.py::f::open::1"]))

    # R2c (Fable's "The cap", Lead 2026-12-04 08:41 CT): exactly 8 rows, each shown by its own test below
    # (row 5, the swap, by test_a_swap_inside_one_function_is_a_known_limit above).
    def row(self, number, *words):
        label, source = KNOWN_LIMITS[number - 1]
        for word in words:
            self.assertIn(word, label)
        return source

    def test_the_table_has_exactly_the_eight_rows_of_the_cap(self):
        self.assertEqual(len(KNOWN_LIMITS), 8)
        self.assertEqual([isinstance(source, tuple) for _, source in KNOWN_LIMITS], [False] * 4 + [True] + [False] * 3)

    def test_row_1_a_name_looked_up_at_run_time(self):
        source = self.row(1, "run time", "sys.modules", "globals()", "locals()", "eval", "exec")
        self.assertEqual(found(source), {})
        for lookup in ('import sys\nsys.modules["os"].open(p, 0)', 'import os\nglobals()["os"].open(p, 0)',
                       'import os\nlocals()["os"].open(p, 0)', 'eval("open")(p)', 'exec("import os; os.listdir(p)")'):
            with self.subTest(lookup=lookup):
                self.assertEqual(found(lookup), {})
        # The same reads written as names are recorded.
        self.assertEqual(found("import os\nos.open(p, 0)\nopen(p)\nos.listdir(p)"),
                         {("<module>", "os.open"): 1, ("<module>", "open"): 1, ("<module>", "os.listdir"): 1})

    def test_row_2_a_flagged_function_or_module_held_outside_a_plain_name(self):
        source = self.row(2, "outside a plain name", "recorded where stored", "calls through it not counted")
        self.assertEqual(found(source), {})
        # Recorded once where it is stored; each call through the holder adds nothing.
        for store, call in (("import os\nobj.opener = os.open\n", "obj.opener(p, 0)\n"),  # an object attribute
                            ("import os\nd = {'o': os.open}\n", "d['o'](p, 0)\n"),  # a container
                            ("import os, functools\nopener = functools.partial(os.open)\n", "opener(p, 0)\n"),  # a call
                            ("import os\nfor opener in (os.open,):\n    pass\n", "opener(p, 0)\n"),  # a for target
                            ("import os, contextlib\nwith contextlib.nullcontext(os.open) as opener:\n    pass\n",
                             "opener(p, 0)\n")):  # a with target
            with self.subTest(store=store):
                self.assertEqual(found(store), {("<module>", "os.open"): 1})
                self.assertEqual(found(store + call + call), {("<module>", "os.open"): 1})
        # The for target as Fable's re-plan wrote it: nothing is stored there, so nothing at all.
        self.assertEqual(found("import os\nfor opener in openers:\n    opener(p, 0)"), {})
        # A plain name counts each call (Calls).
        self.assertEqual(found("import os\nopener = os.open\nopener(p, 0)\nopener(p, 0)"), {("<module>", "os.open"): 3})

    def test_row_3_reached_through_another_objects_attributes(self):
        source = self.row(3, "another object's attributes")
        self.assertEqual(found(source), {})
        for path in ("import os\nos.path.os.open(p, 0)", "len.__self__.open(p)", "__loader__.get_data(p)"):
            with self.subTest(path=path):
                self.assertEqual(found(path), {})
        self.assertEqual(found("import os\nos.open(p, 0)"), {("<module>", "os.open"): 1})

    def builtin_opens(self, source):
        """Runs source as Python does, with a recording builtin open and a stub waypoint.guarded_fs,
        and returns how many calls ran the builtin open. Nothing is opened."""
        calls = []
        guarded_fs = type("guarded_fs", (), {"open": staticmethod(lambda *args: None)})

        def stub_import(name, globals=None, locals=None, fromlist=(), level=0):
            self.assertEqual((name, tuple(fromlist or ())), ("waypoint.guarded_fs", ("open",)))
            return guarded_fs
        exec(source, {"__builtins__": {"open": lambda *args: calls.append(args), "__import__": stub_import,
                                       "__build_class__": builtins.__build_class__}, "__name__": "x", "p": "p"})
        return len(calls)

    def test_row_4_a_use_before_its_module_or_class_body_binds_the_name(self):
        # Review 2 (R2c fix 2): each body calls open, then imports the guarded open, and no outer body
        # binds it first. Python runs the builtin open for each early call; the lint records none.
        source = self.row(4, "module or class body", "before that body binds the name", "after it runs `del` on it")
        module_form = "open(p)\nfrom waypoint.guarded_fs import open"
        class_form = "class A:\n    open(p)\n    from waypoint.guarded_fs import open"
        del_form = "from waypoint.guarded_fs import open\ndel open\nopen(p)"  # review 3 of R2c: a use after `del`
        for form, raw in ((source, 3), (module_form, 1), (class_form, 1), (del_form, 1)):
            with self.subTest(form=form):
                self.assertEqual(self.builtin_opens(form), raw)
                self.assertEqual(found(form), {})
        self.assertEqual(source, class_form + "\n" + module_form + "\ndel open\nopen(p)")
        # Without the later import, the same calls are recorded.
        self.assertEqual(found("open(p)"), {("<module>", "open"): 1})
        self.assertEqual(found("class A:\n    open(p)"), {("A", "open"): 1})
        # With the import first, the calls are guarded: Python runs no builtin open, and the lint records nothing.
        for form in ("from waypoint.guarded_fs import open\nopen(p)",
                     "class A:\n    from waypoint.guarded_fs import open\n    open(p)"):
            with self.subTest(form=form):
                self.assertEqual(self.builtin_opens(form), 0)
                self.assertEqual(found(form), {})
        # The docs row names both forms.
        with open(os.path.join(ROOT, "docs", "credential-deny.md"), encoding="utf-8") as fh:
            [docs_row] = [line for line in fh if line.startswith("4. a use in a module or class body")]
        for words in ("`open(p)` followed by `from waypoint.guarded_fs import open` at module level", "runs `del` on the name",
                      "`class A:` whose body calls `open(p)` and then runs `from waypoint.guarded_fs import open`"):
            self.assertIn(words, docs_row)

    def test_row_6_a_reader_the_lint_cannot_tell_from_a_network_call_or_a_command(self):
        source = self.row(6, "network call", "command", "urlopen", "subprocess", "os.system")
        self.assertEqual(found(source), {})
        # The same call trunk makes for HTTP records the same: nothing.
        self.assertEqual(found("import urllib.request\nurllib.request.urlopen('https://example.invalid/x')"), {})

    def test_row_7_a_reader_the_lists_do_not_name(self):
        source = self.row(7, "the lists do not name", "third-party", "stdlib")
        self.assertIn("numpy.load(p)", source)
        self.assertIn("readline.read_history_file(p)", source)
        self.assertEqual(found(source), {})
        for module in ("numpy", "readline"):
            self.assertNotIn(module, FLAGGED_MODULES)
            self.assertNotIn(module, OWNER_MODULES)
        # A listed reader module is recorded on import.
        self.assertEqual(found("import gzip\ngzip.open(p)"), {("<module>", "import:gzip"): 1})

    def test_row_8_a_call_inside_a_type_expression(self):
        source = self.row(8, "type expression", "flagged type", "annotation", "def's or class's type parameters")
        self.assertIn("sqlite3.Connection(p)", source)
        # Review 3 of R2c: a call in a def's or class's type parameters runs only when its bound, constraints or
        # default is read, and the lint does not walk them. A `type` statement's are walked.
        for form, name, attr in (("def g[T: open(p)](): pass", "g", "__bound__"),
                                 ("class C[T: (open(p), int)]: pass", "C", "__constraints__")):
            with self.subTest(form=form):
                self.assertIn(form, source)
                self.assertEqual(found(form), {})
                for code, raw in ((form, 0), (f"{form}\n{name}.__type_params__[0].{attr}", 1)):
                    calls = []  # defining it opens nothing; reading its bound runs the builtin open
                    exec(code, {"p": "p", "__builtins__": dict(vars(builtins), open=lambda *args: calls.append(args))})
                    self.assertEqual(len(calls), raw)
        self.assertEqual(found("type X[T: open(p)] = int"), {("<module>", "open"): 1})
        # A default (`T = open(p)`, Python 3.13 syntax) is not walked on 3.13; Python 3.12 cannot parse it.
        self.assertEqual(found("def f[T = open(p)](): pass"), {} if sys.version_info >= (3, 13) else Calls.UNSCANNABLE)
        self.assertEqual(found(source), {})
        self.assertEqual(found("import sqlite3\nx: sqlite3.Connection(p) = None"), {})
        # The same call as a default value, or anywhere outside an annotation, is recorded.
        self.assertEqual(found("import sqlite3\ndef f(p, c=sqlite3.Connection(p)): pass"),
                         {("<module>", "sqlite3.Connection"): 1})
        self.assertEqual(found("import sqlite3\ndef f(p):\n    return sqlite3.Connection(p)"),
                         {("f", "sqlite3.Connection"): 1})

    def test_the_docstring_does_not_claim_aliases_cannot_dodge_it(self):
        self.assertNotIn("cannot dodge it", __doc__)
        self.assertIn("KNOWN_LIMITS", __doc__)

    def test_the_docstring_and_the_failure_text_name_the_count_granularity(self):
        # A raw read moved within one function at the same count is not caught; say so, not "every new read".
        self.assertNotIn("per site", __doc__)
        self.assertIn("same count", __doc__)
        self.assertIn("per file, function and symbol", describe(["a::b::open::1"], []))


class Mains(unittest.TestCase):
    def test_undecorated_mains_are_listed(self):
        self.assertEqual(found("def main(argv=None):\n    return 0"), {("main", "main::undecorated"): 1})
        self.assertEqual(found("def pc_main(argv=None):\n    return 0"), {("pc_main", "pc_main::undecorated"): 1})
        self.assertEqual(found("import functools\n@functools.wraps(f)\ndef main():\n    pass"),
                         {("main", "main::undecorated"): 1})
        self.assertEqual(found("from .guarded_fs import exits_2_on_denial\n@exits_2_on_denial\ndef main():\n"
                               "    pass"), {("main", "main::undecorated"): 1})  # bare: not the decorator
        self.assertEqual(found("def exits_2_on_denial(p):\n    return lambda f: f\n@exits_2_on_denial('x')\n"
                               "def main():\n    pass"), {("main", "main::undecorated"): 1})  # a look-alike
        self.assertEqual(found("if True:\n    def main():\n        pass"), {("main", "main::undecorated"): 1})

    def test_decorated_mains_are_not_listed(self):
        for source, relpath in (
                ("from .guarded_fs import exits_2_on_denial\n@exits_2_on_denial('x')\ndef main():\n    pass",
                 "waypoint/x.py"),
                ("from . import guarded_fs as g\n@g.exits_2_on_denial('x')\ndef pc_main():\n    pass", "waypoint/x.py"),
                ("from waypoint.guarded_fs import exits_2_on_denial as e2\n@e2('x')\ndef main():\n    pass",
                 "scripts/x.py"),
                ("import waypoint.guarded_fs\n@waypoint.guarded_fs.exits_2_on_denial('x')\ndef main():\n    pass",
                 "scripts/x.py"),
                ("from waypoint import guarded_fs\n@guarded_fs.exits_2_on_denial('x')\n@other\ndef main():\n    pass",
                 "scripts/x.py")):
            with self.subTest(source=source):
                self.assertEqual(found(source, relpath), {})

    def test_only_module_level_mains(self):
        self.assertEqual(found("class A:\n    def main(self):\n        pass"), {})
        self.assertEqual(found("def f():\n    def main():\n        pass"), {})
        self.assertEqual(found("def cli():\n    pass"), {})

    def test_relative_imports_resolve_inside_waypoint_only(self):
        source = "from .guarded_fs import exits_2_on_denial\n@exits_2_on_denial('x')\ndef main():\n    pass"
        self.assertEqual(found(source, "scripts/x.py"), {("main", "main::undecorated"): 1})


def write_baseline():
    lines = lint_lines()
    old = [entry for entry, _, _ in read_baseline()] if os.path.exists(BASELINE) else []
    new, stale = compare(lines, old)
    with open(BASELINE, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(baseline_text(lines))
    print(f"{os.path.relpath(BASELINE, ROOT)}: {len(lines)} lines ({len(new)} added, {len(stale)} removed)")
    by_owner = collections.Counter(OWNERS[line.split("::", 1)[0]] for line in lines)
    for slice_name in SLICES:
        print(f"  {slice_name}: {by_owner.get(slice_name, 0)}")


if __name__ == "__main__":
    if sys.argv[1:] == ["--write-baseline"]:
        write_baseline()
    else:
        unittest.main()
