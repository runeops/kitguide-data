"""KGD-rails-guarded-fs (R2): the no-raw-read lint and its ratchet baseline.

An AST pass over every waypoint/*.py and scripts/*.py except waypoint/guarded_fs.py (the guarded
module itself) and the three ALLOWLIST scripts, which cannot import waypoint. No other exclusion:
waypoint/path_deny.py is scanned like any module and has no baseline lines.

It flags only calls that OPEN or READ a path's contents (Lead ruling 2026-12-03 21:56 CT), each
reference (a call, or the function passed as a value) and each `from M import name` of one:
  OPEN_CALLS (builtin open, io.open, os.open, os.listdir, os.scandir, os.walk, sqlite3.connect,
  pkgutil.get_data, importlib.util.spec_from_file_location, plus the other stdlib openers in
  ALSO_OPENS and the import/run paths in IMPORT_OPENS), and imports of OPEN_MODULES (glob, pathlib, shutil, tempfile, zipfile, and
  ALSO_OPEN_MODULES), which open or list paths.
Resolve and metadata calls (os.path.realpath/abspath, os.stat/lstat, os.path.exists/isfile/isdir/
islink/getsize/getmtime) are not flagged. Aliases cannot dodge it: `import os as o`,
`import os.path as p`, `from os import listdir as ld`, `from io import open`, `import builtins`,
`from os import *`, the posix/nt/_io/ntpath/posixpath spellings, getattr(module, "name") with a
literal name, and __import__/importlib.import_module of a literal module name all resolve to the
same symbol. A module-level `main` or `pc_main` not decorated with
waypoint.guarded_fs.exits_2_on_denial(...) is listed as symbol `main::undecorated` (or
`pc_main::undecorated`).

The result must equal tests/raw_fs_baseline.txt exactly: one sorted `file::function::symbol::count`
line per site, tagged `  # <owner>` with the slice that migrates it (OWNERS). A new line fails; a
stale line fails (a migration must shrink the baseline). The test never writes the baseline;
regenerate it, only when the change is intended, with:

    python3 tests/test_no_raw_fs.py --write-baseline
"""
import ast
import builtins
import collections
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BASELINE = os.path.join(HERE, "raw_fs_baseline.txt")
REGENERATE = "python3 tests/test_no_raw_fs.py --write-baseline"
SCAN_DIRS = ("waypoint", "scripts")
GUARDED = "waypoint/guarded_fs.py"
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
# Import and run paths that read a file (and may read or write its bytecode cache) outside
# guarded_fs.load_source (R2 fix 1; none is used on trunk).
IMPORT_OPENS = frozenset({"runpy.run_module", "importlib.machinery.SourcelessFileLoader", "zipimport.zipimporter"})
OPEN_MODULES = ("glob", "pathlib", "shutil", "tempfile", "zipfile")
ALSO_OPEN_MODULES = ("fileinput", "linecache")
FLAGGED_CALLS = OPEN_CALLS | ALSO_OPENS | IMPORT_OPENS
FLAGGED_MODULES = OPEN_MODULES + ALSO_OPEN_MODULES
MAINS = ("main", "pc_main")
# Other spellings of the same modules, so they cannot dodge the lint.
SPELLINGS = (("builtins", ""), ("_io", "io"), ("posix", "os"), ("nt", "os"), ("posixpath", "os.path"),
             ("ntpath", "os.path"), ("genericpath", "os.path"), ("sqlite3.dbapi2", "sqlite3"),
             ("_sqlite3", "sqlite3"),
             # The file loaders live in importlib._bootstrap_external too (exact names first).
             ("importlib._bootstrap_external.SourceFileLoader", "importlib.machinery.SourceFileLoader"),
             ("importlib._bootstrap_external.SourcelessFileLoader", "importlib.machinery.SourcelessFileLoader"),
             ("importlib._bootstrap_external", "importlib.util"))
BUILTIN_NAMES = frozenset(dir(builtins))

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
    # C8r5: waypoint/addon_checks.py arrives with C8 round 5 (PR #42), with no lines; none on trunk.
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


def _module_import(name):
    """The flagged module a module name imports, or None (`import pathlib.x` imports pathlib)."""
    for module in FLAGGED_MODULES:
        if name == module or name.startswith(module + "."):
            return module
    return None


def _scope_bindings(body, package):
    """Names bound by import statements in one scope (not inside nested functions or classes)."""
    bindings, todo = {}, list(body)
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    bindings[alias.asname] = alias.name
                else:
                    top = alias.name.split(".")[0]
                    bindings[top] = top
        elif isinstance(node, ast.ImportFrom):
            module = _from_module(node, package)
            for alias in node.names:
                if alias.name == "*":
                    for symbol in FLAGGED_CALLS | {DECORATOR}:
                        head, _, tail = symbol.rpartition(".")
                        if head == canonical(module) or (not head and canonical(module) == ""):
                            bindings[tail] = symbol
                else:
                    bindings[alias.asname or alias.name] = f"{module}.{alias.name}" if module else alias.name
        todo.extend(ast.iter_child_nodes(node))
    return bindings


def _from_module(node, package):
    """The absolute module of `from <module> import ...` (relative imports inside waypoint/)."""
    if not node.level:
        return node.module or ""
    parts = package.split(".") if package else []
    base = parts[:len(parts) - node.level + 1] if node.level <= len(parts) else []
    return ".".join(base + ([node.module] if node.module else []))


class Lint(ast.NodeVisitor):
    def __init__(self, tree, package):
        self.package = package
        self.found = collections.Counter()
        self.scopes = [("<module>", _scope_bindings(tree.body, package))]

    def record(self, symbol):
        self.found[(self.scopes[-1][0], symbol)] += 1

    def lookup(self, name):
        for _, bindings in reversed(self.scopes):
            if name in bindings:
                return bindings[name]
        return f"builtins.{name}" if name in BUILTIN_NAMES else None

    def resolve(self, node):
        """The dotted name an expression refers to (an import-bound name, a builtin, an attribute
        of one, or getattr(<one>, "<literal>")), or None."""
        if isinstance(node, ast.Name):
            return self.lookup(node.id)
        if isinstance(node, ast.Attribute):
            base = self.resolve(node.value)
            return f"{base}.{node.attr}" if base else None
        if isinstance(node, ast.Call) and self._getattr_literal(node):
            base = self.resolve(node.args[0])
            return f"{base}.{node.args[1].value}" if base else None
        return None

    def _getattr_literal(self, node):
        return (isinstance(node.func, ast.Name) and self.lookup(node.func.id) == "builtins.getattr"
                and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str))

    def flag_reference(self, node):
        name = self.resolve(node)
        if name and canonical(name) in FLAGGED_CALLS:
            self.record(canonical(name))
            return True
        return False

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            self.flag_reference(node)

    def visit_Attribute(self, node):
        if isinstance(node.ctx, ast.Load) and self.flag_reference(node):
            return
        self.generic_visit(node)

    def visit_Call(self, node):
        if self._getattr_literal(node) and self.flag_reference(node):
            return
        func = self.resolve(node.func)
        if func and canonical(func) in ("__import__", "importlib.import_module") and node.args \
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            module = _module_import(node.args[0].value)
            if module:
                self.record(f"import:{module}")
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
            else:
                names = [canonical(f"{module}.{alias.name}" if module else alias.name)]
            for name in names:
                if name in FLAGGED_CALLS:
                    self.record(name)

    def visit_FunctionDef(self, node):
        # Decorators, defaults and annotations run in the enclosing scope; the body in its own.
        for child in node.decorator_list + [node.args, node.returns]:
            if child is not None:
                self.visit(child)
        if len(self.scopes) == 1 and node.name in MAINS and not any(self.is_guard(d) for d in node.decorator_list):
            self.record_main(node.name)
        self.enter(node.name, node.body)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        for child in node.decorator_list + node.bases + node.keywords:
            self.visit(child)
        self.enter(node.name, node.body)

    def record_main(self, name):
        self.found[(name, f"{name}::undecorated")] += 1

    def is_guard(self, decorator):
        if not isinstance(decorator, ast.Call):
            return False
        name = self.resolve(decorator.func)
        return bool(name) and canonical(name) == DECORATOR

    def enter(self, name, body):
        outer = self.scopes[-1][0]
        qualname = name if outer == "<module>" else f"{outer}.{name}"
        self.scopes.append((qualname, _scope_bindings(body, self.package)))
        for statement in body:
            self.visit(statement)
        self.scopes.pop()


def lint_source(source, relpath):
    """Counter of (function, symbol) for one file's source."""
    package = relpath.rsplit("/", 1)[0].replace("/", ".") if relpath.startswith("waypoint/") else ""
    tree = ast.parse(source, filename=relpath)
    lint = Lint(tree, package)
    for statement in tree.body:
        lint.visit(statement)
    return lint.found


def all_modules(root=ROOT):
    return sorted(f"{d}/{name}" for d in SCAN_DIRS for name in os.listdir(os.path.join(root, d))
                  if name.endswith(".py") and os.path.isfile(os.path.join(root, d, name)))


def scanned_files(root=ROOT):
    return [rel for rel in all_modules(root) if rel != GUARDED and rel not in ALLOWLIST]


def lint_lines(root=ROOT):
    """The sorted `file::function::symbol::count` entries for the tree at root."""
    lines = []
    for rel in scanned_files(root):
        with open(os.path.join(root, *rel.split("/")), encoding="utf-8") as fh:
            found = lint_source(fh.read(), rel)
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
    out = [f"the raw file-system lint does not match {os.path.relpath(BASELINE, ROOT)}"]
    if new:
        out.append("new (read through waypoint.guarded_fs instead, or decorate the CLI main with "
                   "exits_2_on_denial):")
        out.extend(f"  + {line}" for line in new)
    if stale:
        out.append("stale (the call is gone or its count changed; shrink the baseline):")
        out.extend(f"  - {line}" for line in stale)
    out.append(f"regenerate only when the change is intended: {REGENERATE}")
    return "\n".join(out)


def baseline_text(lines):
    missing = sorted({line.split("::", 1)[0] for line in lines} - set(OWNERS))
    if missing:
        raise SystemExit(f"add an owning slice to OWNERS in tests/test_no_raw_fs.py for: {', '.join(missing)}")
    header = ["# Raw file-system reads not yet behind waypoint.guarded_fs (KGD-rails-guarded-fs, R2).",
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
        for entry, owner, raw in rows:
            with self.subTest(line=raw):
                self.assertIsNotNone(entry, "expected file::function::symbol::count  # owner")
                self.assertIn(owner, SLICES)
                self.assertEqual(owner, OWNERS.get(entry.split("::", 1)[0]), "owner differs from OWNERS")
        entries = [entry for entry, _, _ in rows]
        self.assertEqual(entries, sorted(entries), "baseline is not sorted")
        self.assertEqual(len(entries), len(set(entries)), "duplicate baseline lines")
        for (entry, _, _), (other, _, _) in zip(rows, rows[1:]):  # one line per site
            self.assertNotEqual(entry.rsplit("::", 1)[0], other.rsplit("::", 1)[0], entry)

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
        for rel in scanned_files():
            with self.subTest(module=rel):
                with open(os.path.join(ROOT, *rel.split("/")), encoding="utf-8") as fh:
                    source = fh.read()
                found = lint_source(source + "\n\ndef _r2_probe(p):\n    return open(p).read()\n", rel)
                self.assertEqual(found[("_r2_probe", "open")], 1)
                extra = [f"{rel}::{f}::{s}::{c}" for (f, s), c in found.items()]
                others = [line for line in actual if not line.startswith(rel + "::")]
                new, _ = compare(sorted(others + extra), actual)
                self.assertEqual(new, [f"{rel}::_r2_probe::open::1"])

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

    def test_only_guarded_fs_and_the_allowlist_are_not_scanned(self):
        modules = all_modules()
        self.assertIn(GUARDED, modules)
        self.assertEqual(set(modules) - set(scanned_files()), {GUARDED} | set(ALLOWLIST))
        self.assertTrue(any(rel.startswith("waypoint/") for rel in scanned_files()))
        self.assertTrue(any(rel.startswith("scripts/") for rel in scanned_files()))

    def test_path_deny_is_scanned_and_has_no_baseline_lines(self):
        self.assertIn("waypoint/path_deny.py", scanned_files())
        with open(os.path.join(ROOT, "waypoint", "path_deny.py"), encoding="utf-8") as fh:
            self.assertEqual(lint_source(fh.read(), "waypoint/path_deny.py"), collections.Counter())
        self.assertEqual([raw for entry, _, raw in read_baseline() if raw.startswith("waypoint/path_deny.py::")], [])
        self.assertEqual([line for line in lint_lines() if line.startswith("waypoint/path_deny.py::")], [])


def found(source, relpath="waypoint/x.py"):
    return dict(lint_source(source, relpath))


class Symbols(unittest.TestCase):
    """What is flagged, under every alias, and what is not."""

    FLAGGED = (
        ("open(p)", {("<module>", "open"): 1}),
        ("import builtins\nbuiltins.open(p)", {("<module>", "open"): 1}),
        ("from builtins import open as o\no(p)", {("<module>", "open"): 2}),
        ("import io\nio.open(p)", {("<module>", "io.open"): 1}),
        ("import io as i\ni.open(p)", {("<module>", "io.open"): 1}),
        ("from io import open\nopen(p)", {("<module>", "io.open"): 2}),
        ("import _io\n_io.open(p)", {("<module>", "io.open"): 1}),
        ("import os\nos.open(p, 0)", {("<module>", "os.open"): 1}),
        ("import os\nos.listdir(p)", {("<module>", "os.listdir"): 1}),
        ("import os as o\no.scandir(p)", {("<module>", "os.scandir"): 1}),
        ("from os import listdir\nlistdir(p)", {("<module>", "os.listdir"): 2}),
        ("from os import listdir as ld\nld(p)", {("<module>", "os.listdir"): 2}),
        ("from os import walk, path\nfor x in walk(p): pass", {("<module>", "os.walk"): 2}),
        ("from os import *\nscandir(p)", {("<module>", "os.scandir"): 2, ("<module>", "os.open"): 1,
                                          ("<module>", "os.listdir"): 1, ("<module>", "os.walk"): 1,
                                          ("<module>", "os.fwalk"): 1}),  # a star import binds them all
        ("import posix\nposix.listdir(p)", {("<module>", "os.listdir"): 1}),
        ("import nt\nnt.scandir(p)", {("<module>", "os.scandir"): 1}),
        ("import os\nf = os.listdir", {("<module>", "os.listdir"): 1}),
        ("import os\ngetattr(os, 'listdir')(p)", {("<module>", "os.listdir"): 1}),
        ("import os as o\ngetattr(o, 'open')(p, 0)", {("<module>", "os.open"): 1}),
        ("def f(p, opener=open):\n    return opener(p)", {("<module>", "open"): 1}),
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
        "import os\nos.fdopen(fd)", "import os\nos.replace(a, b); os.makedirs(p); os.unlink(p)",
        "self.open(p)", "OPENER.open(req)", "import urllib.request\nurllib.request.urlopen(u)",
        "fh.read()", "x = {'open': 1}['open']", "import io\nio.StringIO(s)", "import os\nos.path.join(a, 'open')",
        "def opener(p):\n    return p", "from . import lua_sv\nlua_sv.parse_file(p)",
        "import importlib.util\nimportlib.util.module_from_spec(s)", "getattr(obj, 'open')", "open = 3",
        "import os\nos.environ.get('open')", "importlib.import_module(name)", "__import__('os')",
        "import importlib.util\nimportlib.util.cache_from_source(p)", "compile(source, p, 'exec')",
        "exec(code, namespace)", "import importlib.machinery\nimportlib.machinery.ModuleSpec(n, None, origin=p)",
        "import importlib\nimportlib.import_module('waypoint.lua_sv')", "import runpy",
    )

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
    for owner in SLICES:
        print(f"  {owner}: {by_owner.get(owner, 0)}")


if __name__ == "__main__":
    if sys.argv[1:] == ["--write-baseline"]:
        write_baseline()
    else:
        unittest.main()
