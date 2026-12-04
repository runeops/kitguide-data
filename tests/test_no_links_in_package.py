"""KGD-rails-guarded-fs-core (R2a): no symlink or junction inside waypoint/ or scripts/.

Python imports the package's own code, and reads and writes its __pycache__, without
waypoint.guarded_fs: a link planted there could make an import open a file nobody named (PR #46,
reviews 1 and 3). This test covers that structurally (Lead 2026-12-03 23:21 CT): it walks both
folders of this checkout, every __pycache__ included, without following links, and fails
listing every symlink, junction or other reparse point it finds. links_under(root) is the walk;
LinksUnder shows it finds links planted in a temp copy (a symlink where symlinks can be made,
tests/_symlinks.py; a junction on Windows). Stdlib only; Linux and Windows.
"""
import os
import shutil
import stat
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from _symlinks import require_symlinks  # noqa: E402

FOLDERS = ("waypoint", "scripts")


def link_kind(path):
    """'symlink', 'junction' or 'reparse point' when path itself (never followed) is one, else None.
    POSIX: lstat S_ISLNK. Windows: islink, os.path.isjunction (Python 3.12+), and any other reparse
    point by its file attribute (a junction on 3.11)."""
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or os.path.islink(path):
        return "symlink"
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None and isjunction(path):
        return "junction"
    if getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return "reparse point"
    return None


def links_under(root):
    """Sorted [(path relative to root's parent, kind)] for root and everything below it, walked
    with os.scandir and lstat, never following a link: a linked folder is reported, not entered."""
    root = os.path.abspath(root)
    parent = os.path.dirname(root)
    found, pending = [], [root]
    while pending:
        path = pending.pop()
        kind = link_kind(path)
        if kind:
            found.append((os.path.relpath(path, parent), kind))
        elif stat.S_ISDIR(os.lstat(path).st_mode):
            with os.scandir(path) as listing:
                pending.extend(entry.path for entry in listing)
    return sorted(found)


def describe(found):
    return "symlinks or junctions in the package folders: " + "; ".join(f"{path} ({kind})" for path, kind in found)


class NoLinksInPackage(unittest.TestCase):
    def test_the_checkout_has_no_links_in_waypoint_or_scripts(self):
        found = [hit for folder in FOLDERS for hit in links_under(os.path.join(ROOT, folder))]
        self.assertEqual(found, [], describe(found))

    def test_the_folders_are_the_package(self):
        # A wrong ROOT would walk nothing and pass: both folders hold this repo's code.
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "waypoint", "__init__.py")))
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "waypoint", "guarded_fs.py")))
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "scripts", "build_pc_bundle.py")))


class LinksUnder(unittest.TestCase):
    """links_under on a temp copy of waypoint/ with links planted in it."""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="no-links-")
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.copy = os.path.join(self.base, "waypoint")
        shutil.copytree(os.path.join(ROOT, "waypoint"), self.copy, symlinks=True)
        self.cache = os.path.join(self.copy, "__pycache__")
        os.makedirs(self.cache, exist_ok=True)
        with open(os.path.join(self.cache, "plain.cpython-312.pyc"), "wb") as fh:
            fh.write(b"not bytecode\n")
        self.elsewhere = os.path.join(self.base, "elsewhere")
        os.makedirs(self.elsewhere)
        self.target = os.path.join(self.elsewhere, "plain.bin")
        with open(self.target, "wb") as fh:
            fh.write(b"plain\n")

    def rel(self, *parts):
        return os.path.join("waypoint", *parts)

    def test_a_clean_copy_has_none(self):
        self.assertEqual(links_under(self.copy), [])

    def test_planted_symlinks_are_found_in_pycache_and_anywhere(self):
        require_symlinks(self)
        os.symlink(self.target, os.path.join(self.cache, "path_deny.cpython-312.pyc"))
        os.symlink(self.target, os.path.join(self.copy, "linked.py"))
        os.symlink(self.elsewhere, os.path.join(self.copy, "linked_dir"), target_is_directory=True)
        os.symlink(self.target, os.path.join(self.elsewhere, "inner_link"))  # only reachable through linked_dir
        self.assertEqual(links_under(self.copy), [
            (self.rel("__pycache__", "path_deny.cpython-312.pyc"), "symlink"),
            (self.rel("linked.py"), "symlink"),
            (self.rel("linked_dir"), "symlink"),
        ])
        message = describe(links_under(self.copy))
        self.assertIn(self.rel("linked.py"), message)
        self.assertIn(self.rel("__pycache__", "path_deny.cpython-312.pyc"), message)

    def test_a_linked_root_is_reported_not_entered(self):
        require_symlinks(self)
        link = os.path.join(self.base, "linked_root")
        os.symlink(self.copy, link, target_is_directory=True)
        self.assertEqual(links_under(link), [("linked_root", "symlink")])

    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_a_planted_junction_is_found(self):
        import _winapi
        if not hasattr(_winapi, "CreateJunction"):
            self.skipTest("_winapi.CreateJunction not available")
        junction = os.path.join(self.cache, "junction")
        _winapi.CreateJunction(self.elsewhere, junction)
        self.addCleanup(os.rmdir, junction)  # before the tree removal (cleanups are LIFO)
        found = links_under(self.copy)
        self.assertEqual([path for path, _ in found], [self.rel("__pycache__", "junction")])
        self.assertIn(found[0][1], ("junction", "reparse point"))


if __name__ == "__main__":
    unittest.main()
