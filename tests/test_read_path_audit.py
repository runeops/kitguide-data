"""KGD-rails-credential-deny review 2 (fix round 2): every default and implicit read goes through the
shared check (waypoint/path_deny.py) on the given AND the resolved path before any stat, lstat,
exists/isfile, open, listdir, scandir, glob, sqlite connect, pkgutil.get_data or spec_from_file_location
of that path.

Each case below gives a reader a CLEAN name ("tracked_items.json", "Mastercraft.lua", "Foo.toc", a
clean folder name, ...) that is a symlink resolving into a denied location (".codex/...", "tokens/...",
or a file named "auth.json"). The reader must refuse with CREDENTIAL_PATH_DENIED and the matched rule
(in the resolved full path), and nothing under the denied target may be touched: ReadSpy records every
open / io.open / os.open / os.listdir / os.scandir / os.stat / os.lstat / sqlite3.connect /
pkgutil.get_data / importlib.util.spec_from_file_location made by the reader (the deny check's own
realpath walk is not counted). The read-path audit table (one row per read site, with the test that
covers it) is in the slice NOTES ("Fix round 2: read-path audit") and docs/credential-deny.md.

Symlink cases skip cleanly where symlinks cannot be created (tests/_symlinks.py).
"""
import builtins
import contextlib
import importlib.util
import io
import json
import os
import pkgutil
import shutil
import sqlite3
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
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from _symlinks import needs_symlinks  # noqa: E402
from waypoint import path_deny as pd  # noqa: E402

DATE = "2026-11-25"
CODE = "CREDENTIAL_PATH_DENIED"
RULES = {
    ".codex": "a path component equals .codex",
    "tokens": "a path component contains token",
    "auth.json": "a path component equals auth.json",
}
PATH_DENY_FILE = os.path.normcase(os.path.abspath(pd.__file__))


def write(path, data="X = {}\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(data)
    return path


def real_text(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


def load_script(name):
    spec = importlib.util.spec_from_file_location(f"{name}_audit", os.path.join(ROOT, "scripts", f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _in_path_deny():
    frame = sys._getframe(2)
    while frame is not None:
        if os.path.normcase(os.path.abspath(frame.f_code.co_filename)) == PATH_DENY_FILE:
            return True
        frame = frame.f_back
    return False


class ReadSpy:
    """Records the path of every read-side call the code under test makes (passing through). Calls
    made inside waypoint/path_deny.py (the check's own realpath) are not recorded."""
    TARGETS = ((builtins, "open"), (io, "open"), (os, "open"), (os, "listdir"), (os, "scandir"), (os, "stat"),
               (os, "lstat"), (sqlite3, "connect"), (importlib.util, "spec_from_file_location"))

    def __init__(self):
        self.calls, self.get_data = [], []
        self._stack = contextlib.ExitStack()

    def __enter__(self):
        for mod, attr in self.TARGETS:
            original = getattr(mod, attr)
            arg = 1 if attr == "spec_from_file_location" else 0

            def spy(*args, _original=original, _name=f"{mod.__name__}.{attr}", _arg=arg, **kwargs):
                if len(args) > _arg and isinstance(args[_arg], (str, bytes, os.PathLike)) and not _in_path_deny():
                    self.calls.append((_name, os.fsdecode(os.fspath(args[_arg]))))
                return _original(*args, **kwargs)
            self._stack.enter_context(mock.patch.object(mod, attr, spy))
        original_get_data = pkgutil.get_data

        def get_data(package, resource, _original=original_get_data):
            self.get_data.append((package, resource))
            return _original(package, resource)
        self._stack.enter_context(mock.patch.object(pkgutil, "get_data", get_data))
        return self

    def __exit__(self, *exc):
        return self._stack.__exit__(*exc)

    def touched(self, root):
        """Recorded calls whose path, resolved, is root or under it (root resolved too)."""
        real_root = os.path.normcase(os.path.realpath(root))
        out = []
        for name, path in self.calls:
            if path.startswith("file:"):  # a sqlite URI
                path = urllib.parse.unquote(path[len("file:"):].split("?", 1)[0])
            real = os.path.normcase(os.path.realpath(path))
            if real == real_root or real.startswith(real_root + os.sep):
                out.append((name, path))
        return out


@needs_symlinks
class Case(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="audit-")
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.n = 0

    def p(self, *parts):
        return os.path.join(self.base, *parts)

    def denied_target(self, denied, name, data):
        """A file under a fresh denied location -> (file path, denied root)."""
        self.n += 1
        if denied == "auth.json":  # the file itself is named auth.json
            root = write(self.p(f"d{self.n}", "auth.json"), data)
            return root, root
        root = self.p(f"d{self.n}", denied)
        return write(os.path.join(root, name), data), root

    def link_file(self, clean, denied, data="X = {}\n"):
        """clean (a path under base) -> symlink to a file in a denied location. -> (link, denied root)."""
        target, root = self.denied_target(denied, os.path.basename(clean), data)
        link = self.p(clean)
        os.makedirs(os.path.dirname(link), exist_ok=True)
        os.symlink(target, link)
        return link, root

    def link_dir(self, clean, denied, files=None):
        """clean (a folder path under base) -> symlink to a folder inside a denied location, holding files
        ({relative path: text}). -> (link, denied root)."""
        self.n += 1
        root = self.p(f"d{self.n}", denied)
        target = os.path.join(root, "x")
        os.makedirs(target)
        for rel, text in (files or {}).items():
            write(os.path.join(target, rel), text)
        link = self.p(clean)
        os.makedirs(os.path.dirname(link), exist_ok=True)
        os.symlink(target, link, target_is_directory=True)
        return link, root

    def assertDenial(self, exc, denied, what=None):
        self.assertIsInstance(exc, pd.CredentialPathDenied)
        self.assertEqual(exc.code, CODE)
        self.assertEqual(exc.rule, RULES[denied])
        self.assertTrue(exc.resolved, "the clean name matched; the resolved full path must be what refused")
        self.assertIn(CODE, str(exc))
        self.assertIn(RULES[denied], str(exc))
        self.assertNotIn(self.base, str(exc))
        if what is not None:
            self.assertIn(what, str(exc))

    def assertRefused(self, fn, root, denied, *, also=None, what=None):
        """fn() raises CredentialPathDenied (and `also`, the reader's own error type, when given) with
        the rule for `denied`; nothing under root was touched. -> (exception, spy)."""
        with ReadSpy() as spy, self.assertRaises(pd.CredentialPathDenied) as cm:
            fn()
        self.assertDenial(cm.exception, denied, what)
        if also is not None:
            self.assertIsInstance(cm.exception, also)
        self.assertEqual(spy.touched(root), [])
        return cm.exception, spy

    def assertCliRefused(self, fn, root, denied, *, code=2, marker=None):
        """fn() returns (or exits with) `code`; stderr carries the status and the rule; nothing touched."""
        err, out = io.StringIO(), io.StringIO()
        with ReadSpy() as spy, contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            try:
                got = fn()
            except SystemExit as exc:
                got = exc.code
        self.assertEqual(got, code, err.getvalue())
        self.assertIn(CODE, err.getvalue())
        self.assertIn(RULES[denied], err.getvalue())
        self.assertNotIn(self.base, err.getvalue())
        if marker:
            self.assertIn(marker, err.getvalue())
        self.assertEqual(spy.touched(root), [])
        return err.getvalue(), out.getvalue()

    def linked_package_file(self, module_file_name, denied):
        """A module __file__ inside a clean-named package folder that resolves into a denied location
        (the bundled-copy path pkgutil.get_data would open). -> (fake __file__, denied root)."""
        link, root = self.link_dir("pkg", denied, {"placeholder.txt": "x"})
        return os.path.join(link, module_file_name), root


# ------------------------------------------------------------------ review 2 High: tracked_items defaults

class TrackedItemsDefaults(Case):
    def test_default_items_config_resolving_into_denied_location_refused(self):
        from waypoint import tracked_items as ti
        for denied in RULES:
            with self.subTest(denied=denied):
                link, root = self.link_file(f"cfg-{list(RULES).index(denied)}/tracked_items.json", denied,
                                            real_text("config", "tracked_items.json"))
                with mock.patch.object(ti, "DEFAULT_PATH", link):
                    self.assertRefused(ti.load, root, denied, also=ti.TrackedConfigError,
                                       what="tracked items config")

    def test_default_characters_config_resolving_into_denied_location_refused(self):
        from waypoint import roster, tracked_items as ti
        for denied in RULES:
            with self.subTest(denied=denied):
                link, root = self.link_file(f"cfg-{list(RULES).index(denied)}/tracked_characters.json", denied,
                                            real_text("config", "tracked_characters.json"))
                with mock.patch.object(ti, "CHARACTERS_DEFAULT_PATH", link):
                    self.assertRefused(ti.load_characters, root, denied, also=ti.TrackedConfigError,
                                       what="tracked characters config")
                    self.assertRefused(lambda: roster.load_details(None), root, denied, also=ti.TrackedConfigError)

    def test_bundled_copy_location_checked_before_get_data(self):
        from waypoint import tracked_items as ti
        fake_file, root = self.linked_package_file("tracked_items.py", ".codex")
        for attr, fn in (("DEFAULT_PATH", ti.load), ("CHARACTERS_DEFAULT_PATH", ti.load_characters)):
            with self.subTest(attr=attr), mock.patch.object(ti, attr, self.p("absent", "x.json")), \
                    mock.patch.object(ti, "__file__", fake_file):
                _, spy = self.assertRefused(fn, root, ".codex", also=ti.TrackedConfigError)
                self.assertEqual(spy.get_data, [])

    def test_callers_exit_2(self):
        from waypoint import daily_snapshot as ds, import_snapshot as imp, inventory as inv
        link, root = self.link_file("cfg/tracked_characters.json", "tokens",
                                    real_text("config", "tracked_characters.json"))
        os.makedirs(self.p("acct", "SavedVariables"))
        from waypoint import tracked_items as ti
        with mock.patch.object(ti, "CHARACTERS_DEFAULT_PATH", link):
            self.assertCliRefused(lambda: ds.pc_main(["--input", self.p("acct"), "--date", DATE]), root, "tokens",
                                  marker="waypoint-pc: FAILED")
            self.assertCliRefused(lambda: inv.pc_main(["--inventory", "--input", self.p("acct"), "--date", DATE]),
                                  root, "tokens")
            self.assertCliRefused(lambda: imp.main(["--date", DATE, "--snapshots", self.p("snaps"),
                                                    "--db", self.p("w.db")]), root, "tokens",
                                  marker="import_snapshot: FAILED")


# ------------------------------------------------------------------ review 2 High: addon_integrations config

class AddonIntegrationsConfig(Case):
    ROSTER = (("Arcanet", "Runestorm"),)

    def test_build_config_candidate_resolving_into_denied_location_refused(self):
        from waypoint import addon_integrations as ai
        os.makedirs(self.p("acct", "SavedVariables"))
        for denied in RULES:
            with self.subTest(denied=denied):
                link, root = self.link_file(f"cfg-{list(RULES).index(denied)}/addon_integrations.json", denied,
                                            real_text("config", "addon_integrations.json"))
                with mock.patch.object(ai, "ADDON_CONFIG", link):
                    self.assertRefused(lambda: ai.build(DATE, self.p("acct"), roster=self.ROSTER), root, denied)
                    self.assertRefused(ai.load_addon_config, root, denied)
                self.assertRefused(lambda: ai.load_addon_config(link), root, denied)

    def test_pc_main_exit_2(self):
        from waypoint import addon_integrations as ai
        os.makedirs(self.p("acct", "SavedVariables"))
        link, root = self.link_file("cfg/addon_integrations.json", ".codex",
                                    real_text("config", "addon_integrations.json"))
        with mock.patch.object(ai, "ADDON_CONFIG", link):
            out = self.assertCliRefused(lambda: ai.pc_main(["--addons", "--date", DATE, "--input", self.p("acct")]),
                                        root, ".codex", marker="waypoint-pc --addons: FAILED")[1]
        self.assertEqual(out, "")

    def test_bundled_copy_location_checked_before_get_data(self):
        from waypoint import addon_integrations as ai
        fake_file, root = self.linked_package_file("addon_integrations.py", "tokens")
        with mock.patch.object(ai, "ADDON_CONFIG", self.p("absent", "addon_integrations.json")), \
                mock.patch.object(ai, "__file__", fake_file):
            _, spy = self.assertRefused(ai.load_addon_config, root, "tokens")
        self.assertEqual(spy.get_data, [])

    def test_clean_default_still_loads(self):
        from waypoint import addon_integrations as ai
        ai.load_addon_config()
        self.assertTrue(ai.PLANNED_FLB)


# ------------------------------------------------------------------ review 2 Medium: toc_reader candidates

class TocCandidates(Case):
    def setUp(self):
        super().setUp()
        from waypoint import toc_reader
        self.tr = toc_reader

    def lstat_names(self):
        names, real = [], self.tr._entry_lstat

        def spy(entry, what):
            names.append(entry.name)
            return real(entry, what)
        return names, mock.patch.object(self.tr, "_entry_lstat", spy)

    def assertCandidateDenied(self, problems, denied, name):
        text = "\n".join(problems)
        self.assertIn(CODE, text)
        self.assertIn(RULES[denied], text)
        self.assertIn("in the resolved full path", text)
        mine = [p for p in problems if name in p]
        self.assertTrue(mine, problems)
        for p in mine:
            self.assertNotIn("symlink", p, "a clean name resolving into a denied path gets the shared status")
        self.assertNotIn(self.base, text)

    def test_selected_and_other_candidates_resolving_into_denied_location_refused_before_stat(self):
        tr = self.tr
        for denied, name in ((".codex", "Foo.toc"), ("tokens", "Foo_Vanilla.toc"), ("auth.json", "Foo.toc")):
            with self.subTest(denied=denied, name=name):
                folder = self.p(f"AddOns-{self.n}", "Foo")
                os.makedirs(folder)
                if name != "Foo.toc":
                    write(os.path.join(folder, "Foo.toc"), "## Title: t\n")
                link, root = self.link_file(os.path.relpath(os.path.join(folder, name), self.base), denied,
                                            "## Title: t\n")
                names, patch = self.lstat_names()
                with ReadSpy() as spy, patch, self.assertRaises(tr.TocError) as cm:
                    tr.read_addon_folder(folder)
                self.assertCandidateDenied(cm.exception.problems, denied, name)
                self.assertNotIn(name, names, "the candidate was lstat'ed before the check")
                self.assertEqual(spy.touched(root), [])

    def test_scan_entry_resolving_into_denied_location_refused_before_stat(self):
        tr = self.tr
        write(self.p("AddOns", "Foo", "Foo.toc"), "## Title: t\n")
        link, root = self.link_dir(os.path.join("AddOns", "Bar"), "tokens", {"Bar.toc": "## Title: t\n"})
        names, patch = self.lstat_names()
        with ReadSpy() as spy, patch, self.assertRaises(tr.TocError) as cm:
            tr.scan_addons_dir(self.p("AddOns"))
        self.assertCandidateDenied(cm.exception.problems, "tokens", "'Bar'")
        self.assertNotIn("Bar", names)
        self.assertEqual(spy.touched(root), [])

    def test_file_mode_clean_name_resolving_into_auth_json_refused(self):
        tr = self.tr
        os.makedirs(self.p("AddOns", "Foo"))
        link, root = self.link_file(os.path.join("AddOns", "Foo", "Foo.toc"), "auth.json", "## Title: t\n")
        exc, _ = self.assertRefused(lambda: tr.read_file_record(link), root, "auth.json", also=tr.TocError)

    def test_cli_names_the_status_and_rule(self):
        tr = self.tr
        folder = self.p("AddOns", "Foo")
        os.makedirs(folder)
        link, root = self.link_file(os.path.join("AddOns", "Foo", "Foo.toc"), ".codex", "## Title: t\n")
        err, out = self.assertCliRefused(lambda: tr.main(["addon", folder]), root, ".codex",
                                         marker="REFUSED (exit 2)")
        self.assertNotIn("symlink", err)
        self.assertEqual(out, "")


# ------------------------------------------------------------------ every other wired PC reader

class PcReaders(Case):
    def test_lua_sv(self):
        from waypoint import lua_sv
        link, root = self.link_file("SavedVariables/Mastercraft.lua", "auth.json", "MastercraftDB = {}\n")
        for fn in (lua_sv.read_capped, lua_sv.parse_file):
            self.assertRefused(lambda: fn(link), root, "auth.json", also=lua_sv.SavedVariablesError)

    def test_daily_snapshot_saved_variables_file(self):
        from waypoint import daily_snapshot as ds
        os.makedirs(self.p("acct", "SavedVariables"))
        link, root = self.link_file("acct/SavedVariables/Mastercraft.lua", ".codex", "MastercraftDB = {}\n")
        self.assertRefused(lambda: ds.read_input(self.p("acct")), root, ".codex", also=ds.InputRefused)
        self.assertCliRefused(lambda: ds.pc_main(["--input", self.p("acct"), "--date", DATE]), root, ".codex")

    def test_daily_snapshot_companion_script(self):
        from waypoint import daily_snapshot as ds
        os.makedirs(self.p("repo"))
        link, root = self.link_dir("repo/scripts", ".codex", {"export_companion.py": "slug_of = None\n"})
        with mock.patch.object(ds, "ROOT", self.p("repo")):
            _, spy = self.assertRefused(ds._companion, root, ".codex")
        self.assertEqual([c for c in spy.calls if c[0].endswith("spec_from_file_location")], [])

    def test_wayscribe_journal(self):
        from waypoint import wayscribe
        os.makedirs(self.p("acct", "Realm", "Arcanet-Runestorm", "SavedVariables"))
        link, root = self.link_file("acct/Realm/Arcanet-Runestorm/SavedVariables/Wayscribe.lua", "tokens")
        self.assertRefused(lambda: wayscribe.find_journals(self.p("acct"), (("Arcanet", "Runestorm"),)), root,
                           "tokens")

    def test_inventory_saved_variables_file(self):
        from waypoint import inventory as inv
        os.makedirs(self.p("acct", "SavedVariables"))
        link, root = self.link_file("acct/SavedVariables/EllesmereUIBags_Alts.lua", "auth.json")
        self.assertRefused(lambda: inv.read_input(self.p("acct")), root, "auth.json")

    def test_addon_integrations_account_and_character_files(self):
        from waypoint import addon_integrations as ai
        os.makedirs(self.p("acct", "SavedVariables"))
        link, root = self.link_file("acct/SavedVariables/Questie.lua", ".codex")
        self.assertRefused(lambda: ai.build(DATE, self.p("acct"), roster=(("Arcanet", "Runestorm"),)), root,
                           ".codex")
        os.remove(link)
        os.makedirs(self.p("acct", "Realm", "Arcanet-Runestorm", "SavedVariables"))
        link, root = self.link_file("acct/Realm/Arcanet-Runestorm/SavedVariables/Polestar.lua", "tokens")
        self.assertRefused(lambda: ai.build(DATE, self.p("acct"), roster=(("Arcanet", "Runestorm"),)), root,
                           "tokens")

    def test_ah_writs_default_and_bundled_copy(self):
        from waypoint import ah_writs
        link, root = self.link_file("research/writs.json", ".codex",
                                    real_text("research", "writs-data-craftmanshelper-1.11.1.json"))
        with mock.patch.object(ah_writs, "WRITS_PATH", link):
            self.assertRefused(lambda: ah_writs.load_writs(link), root, ".codex", also=ah_writs.WritsDataError)
        fake_file, root = self.linked_package_file("ah_writs.py", "tokens")
        missing = self.p("absent", "writs-data-craftmanshelper-1.11.1.json")
        with mock.patch.object(ah_writs, "WRITS_PATH", missing), mock.patch.object(ah_writs, "__file__", fake_file):
            _, spy = self.assertRefused(lambda: ah_writs.load_writs(missing), root, "tokens",
                                        also=ah_writs.WritsDataError)
        self.assertEqual(spy.get_data, [])

    def test_schema_check_contract_folder_and_bundled_copy(self):
        from waypoint import schema_check as sc
        os.makedirs(self.p("repo"))
        link, root = self.link_dir("repo/contract", "auth.json",
                                   {"v1/tracked-items.schema.json": real_text("contract", "v1",
                                                                              "tracked-items.schema.json")})
        with mock.patch.object(sc, "CONTRACT_DIR", link):
            self.assertRefused(lambda: sc.load_schema("v1/tracked-items.schema.json"), root, "auth.json",
                               also=sc.SchemaError)
        fake_file, root = self.linked_package_file("schema_check.py", ".codex")
        with mock.patch.object(sc, "CONTRACT_DIR", self.p("absent")), mock.patch.object(sc, "__file__", fake_file):
            _, spy = self.assertRefused(lambda: sc.load_schema("v1/tracked-items.schema.json"), root, ".codex",
                                        also=sc.SchemaError)
        self.assertEqual(spy.get_data, [])

    def test_addonwell_export_defaults_and_helpers(self):
        mod = load_script("addonwell_export")
        catalog = real_text("contract", "v1", "seed", "feature-catalog.json")
        # default --catalog under --root: root/contract resolves into .codex
        os.makedirs(self.p("root1"))
        link, root = self.link_dir("root1/contract", ".codex", {"v1/seed/feature-catalog.json": catalog})
        self.assertCliRefused(lambda: mod.main(["--root", self.p("root1"), "--out", self.p("out1"),
                                                "--generated-at", "2026-11-25T00:00:00Z", "--date", DATE]),
                              root, ".codex", marker="addonwell_export: REFUSED (exit 2)")
        # default trends file: root/research resolves into tokens
        os.makedirs(self.p("root2"))
        link, root = self.link_dir("root2/research", "tokens",
                                   {"addon-trends/suggestions-latest.json": json.dumps({"suggestions": []})})
        self.assertCliRefused(lambda: mod.main(["--root", self.p("root2"), "--out", self.p("out2"),
                                                "--catalog", os.path.join(ROOT, "contract", "v1", "seed",
                                                                          "feature-catalog.json"),
                                                "--generated-at", "2026-11-25T00:00:00Z", "--date", DATE]),
                              root, "tokens")
        # the low-level helpers check too
        link, root = self.link_file("c/addonwell-collection-1.json", "auth.json", json.dumps({"addons": []}))
        for fn in (mod.load_json, mod.sha256_file, mod.load_trends):
            with self.subTest(fn=fn.__name__):
                self.assertRefused(lambda: fn(link), root, "auth.json")


# ------------------------------------------------------------------ box readers (audit siblings)

class BoxReaders(Case):
    def test_ah_prices(self):
        from waypoint import ah_prices
        link, root = self.link_file("cache/prices.json", ".codex", "{}")
        self.assertRefused(lambda: ah_prices.load_prices(link), root, ".codex", also=ah_prices.PricesError)
        link, root = self.link_file("db/waypoint.db", "tokens", "")
        self.assertRefused(lambda: ah_prices._open_db(link), root, "tokens", also=ah_prices.DbError)
        link, root = self.link_file("p2.json", "auth.json", "{}")
        self.assertCliRefused(lambda: ah_prices.main(["--load", link, "--db", self.p("none.db")]), root,
                              "auth.json", code=ah_prices.EXIT_FETCH)

    def test_day_diff(self):
        from waypoint import day_diff
        link, root = self.link_dir("history", ".codex", {"2026-11-24.json": "{}"})
        self.assertRefused(lambda: day_diff.find_previous(link, DATE), root, ".codex", also=day_diff.DiffError)
        os.makedirs(self.p("hist"))
        link, root = self.link_file("hist/2026-11-24.json", "tokens", "{}")
        self.assertRefused(lambda: day_diff.find_previous(self.p("hist"), DATE), root, "tokens",
                           also=day_diff.DiffError)
        self.assertRefused(lambda: day_diff._load(link), root, "tokens", also=day_diff.DiffError)

    def test_daily_snapshot_box_reads(self):
        from waypoint import daily_snapshot as ds
        link, root = self.link_file("pc/pc.json", ".codex", "{}")
        self.assertRefused(lambda: ds.load_pc_json(link, DATE), root, ".codex")
        self.assertRefused(lambda: ds.section_ah_writs({"prices_path": link, "date": DATE, "doc": {}}), root,
                           ".codex")
        out, root = self.link_dir("out", "tokens", {f"{DATE}.json": "{}"})
        self.assertRefused(lambda: ds.write({"date": DATE}, out), root, "tokens")

    def test_gear_upgrades(self):
        from waypoint import gear_upgrades as gu
        link, root = self.link_file("data/reward_candidates.json", ".codex", json.dumps({"items": []}))
        self.assertRefused(lambda: gu.load_rewards(link), root, ".codex")
        link, root = self.link_file("cache/us-111-gear.json", "tokens", "{}")
        self.assertRefused(lambda: gu.load_ah(link), root, "tokens")
        raw, root = self.link_dir("raw", "auth.json", {"2026-11-24/arcanet-runestorm/equipment.json": "{}"})
        notes = []
        self.assertRefused(lambda: gu.api_observed(raw, "arcanet-runestorm", "2026-11-24 10:00:00", notes), root,
                           "auth.json")
        self.assertEqual(notes, [], "a denial is a refusal, never a note")
        link, root = self.link_file("db/waypoint.db", ".codex", "")
        self.assertRefused(lambda: gu.db_characters(link, DATE), root, ".codex")

    def test_import_snapshot(self):
        from waypoint import import_snapshot as imp
        snaps, root = self.link_dir("snapshots", ".codex", {f"{DATE}.json": "{}"})
        self.assertRefused(lambda: imp.load_snapshot(snaps, DATE), root, ".codex", also=imp.SnapshotImportError)
        link, root = self.link_file("db/waypoint.db", "tokens", "")
        self.assertRefused(lambda: imp.open_db(link), root, "tokens", also=imp.SnapshotImportError)

    def test_inventory_box_reads(self):
        from waypoint import inventory as inv
        link, root = self.link_file("inv/2026-11-25.json", ".codex", "{}")
        self.assertRefused(lambda: inv.load_doc(link), root, ".codex")
        out, root = self.link_dir("out", "tokens", {f"{DATE}.json": "{}"})
        self.assertRefused(lambda: inv.write({"date": DATE, "pc_status": "ok"}, out), root, "tokens")
        db, root = self.link_file("db/waypoint.db", "auth.json", "")
        doc = {"characters": []}
        self.assertRefused(lambda: inv.import_db(doc, db, "0" * 64), root, "auth.json")
        self.assertRefused(lambda: inv.owned_rows(doc, None, db), root, "auth.json")

    def test_addon_integrations_write(self):
        from waypoint import addon_integrations as ai
        out, root = self.link_dir("out", ".codex", {f"{DATE}.json": "{}"})
        self.assertRefused(lambda: ai.write({"date": DATE}, out), root, ".codex")

    def test_itemdb(self):
        from waypoint import itemdb
        cfg = os.path.join(ROOT, "config", "gear.json")
        link, root = self.link_file("config/gear.json", ".codex", real_text("config", "gear.json"))
        self.assertRefused(lambda: itemdb.load_config(link), root, ".codex")
        self.assertRefused(lambda: itemdb.ItemDB.load(config_path=link), root, ".codex")
        link, root = self.link_file("data/items-forever.json", "tokens", "{}")
        self.assertRefused(lambda: itemdb.ItemDB.load(config_path=cfg, connector_path=link,
                                                      cache_dir=self.p("absent")), root, "tokens")
        cache, root = self.link_dir("cache", "auth.json", {"x.txt": "x"})
        self.assertRefused(lambda: itemdb.ItemDB.load(config_path=cfg, connector_path=self.p("absent.json"),
                                                      cache_dir=cache), root, "auth.json")
        self.assertRefused(lambda: itemdb.download("1", cache_dir=cache, approved=False), root, "auth.json")
        tables, root = self.link_dir("tables", ".codex", {"ItemSet.csv": "ID\n", "RandPropPoints.csv": "ID\n"})
        self.assertRefused(lambda: itemdb.compute_index(tables), root, ".codex")
        self.assertRefused(lambda: itemdb.compute_sets(tables), root, ".codex")
        link, root = self.link_file("answer.json", "tokens", "{}")
        self.assertRefused(lambda: itemdb.merge_connector(link, connector_path=self.p("absent.json"),
                                                          client_build="1"), root, "tokens")
        conn, root = self.link_file("data/conn.json", ".codex", "{}")
        answer = write(self.p("answer2.json"), json.dumps({"resource": "items", "data": [],
                                                           "source": {"build": "1"}}))
        self.assertRefused(lambda: itemdb.merge_connector(answer, connector_path=conn, client_build="1"), root,
                           ".codex")

    def test_leather_prices_snapshot(self):
        from waypoint import leather_prices
        link, root = self.link_file("snapshots/2026-11-25.json", ".codex", "{}")
        self.assertCliRefused(lambda: leather_prices.main(["--snapshot", link]), root, ".codex",
                              marker="leather_prices: FAILED")

    def test_lockouts(self):
        from waypoint import lockouts
        summary = {"pulled_at_ct": "2026-11-24 10:00:00",
                   "characters": {"arcanet-runestorm": {"owner": "Nathan",
                                                        "statuses": {"encounters/raids": 200}}}}
        write(self.p("raw", "summary.json"), json.dumps(summary))
        link, root = self.link_dir("raw/arcanet-runestorm", "tokens", {"encounters_raids.json": "{}"})
        self.assertRefused(lambda: lockouts.probe_raw(self.p("raw")), root, "tokens",
                           also=lockouts.LockoutInputError)
        os.makedirs(self.p("raw2"))
        link, root = self.link_file("raw2/summary.json", ".codex", json.dumps(summary))
        self.assertRefused(lambda: lockouts.probe_raw(self.p("raw2")), root, ".codex",
                           also=lockouts.LockoutInputError)
        link, root = self.link_file("db/waypoint.db", "auth.json", "")
        self.assertRefused(lambda: lockouts._open_db(link), root, "auth.json", also=lockouts.DbError)

    def test_news_feed(self):
        from waypoint import news_feed
        link, root = self.link_file("db/waypoint.db", ".codex", "")
        self.assertRefused(lambda: news_feed.connect(link), root, ".codex", also=news_feed.FeedError)
        page, root = self.link_file("page.json", "tokens", "{}")
        self.assertRefused(lambda: news_feed._load(types.SimpleNamespace(from_file=page)), root, "tokens",
                           also=news_feed.FeedError)

    def test_raid_readiness(self):
        from waypoint import raid_readiness as rr
        link, root = self.link_file("snap.json", ".codex", "{}")
        self.assertRefused(lambda: rr._read_capped(link, "snapshot"), root, ".codex",
                           also=rr.RaidReadinessError)
        os.makedirs(self.p("hist"))
        link, root = self.link_file("hist/2026-11-24.json", "tokens", "{}")
        self.assertRefused(lambda: rr.history_observations(self.p("hist"), DATE, []), root, "tokens")
        out, root = self.link_dir("out", "auth.json", {f"{DATE}.json": "{}"})
        self.assertRefused(lambda: rr.write({"date": DATE}, out), root, "auth.json")
        os.makedirs(self.p("repo", "waypoint"))
        link, root = self.link_dir("repo/scripts", ".codex", {"onyxia_attunement.py": "UNKNOWN_REASON = 'x'\n"})
        with mock.patch.object(rr, "__file__", self.p("repo", "waypoint", "raid_readiness.py")):
            _, spy = self.assertRefused(rr._attunement_reason, root, ".codex")
        self.assertEqual([c for c in spy.calls if c[0].endswith("spec_from_file_location")], [])

    def test_source_health(self):
        from waypoint import schema_check as sc, source_health as sh
        os.makedirs(self.p("changes"))
        link, root = self.link_file("changes/changes-1.json", ".codex", "{}")
        self.assertRefused(lambda: sh.read_changes_dir(self.p("changes")), root, ".codex")
        hist, root = self.link_dir("history", "tokens", {"2026-11-24.json": "{}"})
        import datetime
        self.assertRefused(lambda: sh.history_block(hist, datetime.date(2026, 11, 25), None), root, "tokens")
        out, root = self.link_dir("out", "auth.json", {f"source-health-{DATE}.json": "{}"})
        self.assertRefused(lambda: sh.write_out(out, {"date": DATE}), root, "auth.json")
        os.makedirs(self.p("repo"))
        link, root = self.link_dir("repo/config", ".codex",
                                   {"tracked_characters.json": real_text("config", "tracked_characters.json")})
        with mock.patch.object(sh, "ROOT", self.p("repo")):
            self.assertRefused(lambda: sh.load_roster(None), root, ".codex")
        link, root = self.link_file("pc/source-health-collect.ps1", "tokens", "$Characters = @('<Name>-<Surname>')\n")
        with mock.patch.object(sh, "PS1", link):
            self.assertRefused(sh.print_collector, root, "tokens")
        snap = write(self.p("snaps", f"{DATE}.json"), json.dumps({"format": "waypoint-daily-snapshot",
                                                                   "schema_version": 4, "date": DATE}))
        os.makedirs(self.p("repo2"))
        contract, root = self.link_dir("repo2/contract", "auth.json", {"v4/daily-snapshot.schema.json": "{}"})
        with mock.patch.object(sc, "CONTRACT_DIR", contract):
            self.assertRefused(lambda: sh._load_snapshot(snap, "--snapshot", DATE), root, "auth.json")

    def test_bbb_crosscheck_cache(self):
        bbb = load_script("bbb_crosscheck")
        cache, root = self.link_dir("cache/bbb", ".codex", {"1.html": "<html></html>"})
        self.assertRefused(lambda: bbb.fetch_item_html(1, None, None, cache, True), root, ".codex",
                           also=bbb.CrosscheckError)

    def test_export_companion(self):
        ec = load_script("export_companion")
        db, root = self.link_file("db/waypoint.db", "tokens", "")
        self.assertCliRefused(lambda: ec.main(["--db", db, "--out", self.p("out.json")]), root, "tokens")
        os.makedirs(self.p("repo"))
        here, root = self.link_dir("repo/scripts", ".codex", {"onyxia_attunement.py": "def display(v): return v\n"})
        with mock.patch.object(ec, "HERE", here):
            self.assertRefused(lambda: ec._attunement(None), root, ".codex")

    def test_blizzard_pull_companion_script(self):
        if importlib.util.find_spec("requests") is None:  # blizzard_pull imports it (CI installs it)
            self.skipTest("requests is not installed")
        bp = load_script("blizzard_pull")
        here, root = self.link_dir("repo/scripts", "tokens", {"export_companion.py": "x = 1\n"})
        with mock.patch.object(bp, "__file__", os.path.join(here, "blizzard_pull.py")):
            _, spy = self.assertRefused(lambda: bp._export_companion(None), root, "tokens")
        self.assertEqual([c for c in spy.calls if c[0].endswith("spec_from_file_location")], [])


class AuditTableIsComplete(unittest.TestCase):
    """docs/credential-deny.md lists every module that reads files, with its status. A new reader
    module must be added there (and to the slice NOTES audit table)."""

    def test_every_reading_module_is_listed(self):
        import re
        with open(os.path.join(ROOT, "docs", "credential-deny.md"), encoding="utf-8") as fh:
            doc = fh.read()
        reads = re.compile(r"\b(open|listdir|scandir|isfile|isdir|exists|getsize|getmtime|glob|"
                           r"spec_from_file_location|connect|get_data)\(")
        missing = []
        for folder in ("waypoint", "scripts"):
            for name in sorted(os.listdir(os.path.join(ROOT, folder))):
                if not name.endswith(".py") or name == "path_deny.py":
                    continue
                with open(os.path.join(ROOT, folder, name), encoding="utf-8") as fh:
                    if reads.search(fh.read()) and f"{folder}/{name}" not in doc:
                        missing.append(f"{folder}/{name}")
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
