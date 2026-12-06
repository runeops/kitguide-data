"""KGD-rails-toc-export (R4): waypoint.toc_reader, scripts/addonwell_export.py and waypoint.addon_checks reach
paths only through waypoint.guarded_fs (Lead ruling 4, 2026-12-03 21:09 CT; 2026-12-05 15:48 and 17:00 CT).

A denied child a scan finds (a top-level entry of the toc_reader scan directory, a TOC candidate in an addon
folder, a match of addonwell_export's collection glob) is never statted or opened by waypoint code (spied) and
is passed over: exit 0, the document is the one the run gives without that child, and after it ONE stderr JSON
line {"skipped": [{reason, rule, kind, scan}]} is the last write. A denied named target or --out exits 2 with
one stderr line. No path or component name in any output or error. A clean scan is 3fbcaed's document
(BASE_SCAN) and every pin holds in any listing order. Synthetic temp fixtures only."""
import contextlib, hashlib, importlib, io, json, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from waypoint import addon_checks as ac, guarded_fs as gfs, toc_reader as tr  # noqa: E402
from _symlinks import require_symlinks  # noqa: E402  (D-010: skip only where symlinks cannot be made)
from test_pc_readers_b import DENIED_TEXT, SPIED, folded  # noqa: E402  (R3b1's no-name helpers)

ae = ac.ae  # scripts/addonwell_export.py, as addon_checks loads it
SCRIPT = os.path.join(ROOT, "scripts", "toc_reader.py")
NAME, WORD = "a path component equals a denied name", "a path component contains a denied word"
MTIME, STAMP, DAY = 1764504000, "2026-12-05T00:00:00Z", "2026-12-05"
# sha256 of 3fbcaed's `toc_reader scan` document for the clean fixture in Toc.setUp.
BASE_SCAN = "e04f669eaebc295f1b419d01cd648c3fd2fbac53461757c95d8360f06f3cbb18"
NAMES = (".codex", "xTokenAddon", "LinkAddon", "Beta_Token.toc", "Beta_Mainline.toc", "vault", "xTokenColl",
         "xSecretRoot", "xTokenOut", "2026-12-31", "2026-12-token")


def entry(kind, rule, scan="toc_reader"):
    return {"reason": "CREDENTIAL_PATH_DENIED", "rule": rule, "kind": kind, "scan": scan}


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.utime(path, (MTIME, MTIME))
    return path


@contextlib.contextmanager
def spied():
    """Paths waypoint or addonwell_export code opens, lists or stats itself (R3b1's spy, plus os.open and a
    scandir child's stat())."""
    seen = []
    with contextlib.ExitStack() as stack:
        for module, name in SPIED + (("os", "open"),):
            owner = importlib.import_module(module)

            def spy(path, *args, _real=getattr(owner, name), **kwargs):
                if sys._getframe(1).f_globals.get("__name__", "").startswith(("waypoint", "addonwell_export")) \
                        and isinstance(path, (str, bytes, os.PathLike)):
                    seen.append(os.fsdecode(os.fspath(path)))
                return _real(path, *args, **kwargs)
            stack.enter_context(mock.patch.object(owner, name, spy))
        real_stat = gfs.GuardedEntry.stat
        stack.enter_context(mock.patch.object(gfs.GuardedEntry, "stat",
                                              lambda e, **k: (seen.append(e.path), real_stat(e, **k))[1]))
        yield seen


class Reversed:
    """os.scandir's listing in reverse order (glob lists through os.scandir too)."""

    def __init__(self, listing):
        with listing:
            self.entries = iter(list(listing)[::-1])

    def __iter__(self):
        return self

    def __next__(self):
        return next(self.entries)

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def reversed_listing():
    real = os.scandir
    return mock.patch("os.scandir", side_effect=lambda p=".": Reversed(real(p)))


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="r4-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.vault = os.path.join(self.tmp, "vault", ".codex")  # the denied place links point into

    def link(self, path, target):
        require_symlinks(self)
        os.symlink(target, path, target_is_directory=os.path.isdir(target))
        return path

    def call(self, main, *argv, order=None):
        """(code, stdout, stderr, seen) of main(argv) in-process."""
        out, err = io.StringIO(), io.StringIO()
        with spied() as seen, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                (reversed_listing() if order else contextlib.nullcontext()):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue(), seen

    def assert_no_names(self, *texts):
        for text in texts:
            for name in (self.tmp, os.path.basename(self.tmp)) + NAMES:
                self.assertNotIn(name, text)
            for name in DENIED_TEXT:  # a rule that states the denied name would state the component too
                self.assertNotIn(name, folded(text))

    def assert_untouched(self, seen, *denied):
        for path in seen:
            for d in denied:
                for p in (path, os.path.realpath(path)):
                    self.assertFalse(p == d or p.startswith(d + os.sep), f"touched {p!r}")

    def assert_skipped(self, err, expected):
        """The stderr is exactly ONE JSON line, shown here: {"skipped": [...]}."""
        self.assertEqual(err, json.dumps({"skipped": expected}) + "\n")
        self.assert_no_names(err)

    def assert_refused(self, result, prefix, *denied):
        code, out, err, seen = result
        self.assertEqual((code, out), (2, ""), err)
        self.assertEqual(len(err.splitlines()), 1, err)
        self.assertTrue(err.startswith(prefix), err)
        self.assert_no_names(err)
        self.assert_untouched(seen, *denied)


class Toc(Fixture):
    def setUp(self):
        super().setUp()
        self.scan = os.path.join(self.tmp, "AddOns")
        write(os.path.join(self.scan, "Alpha", "Alpha.toc"), "## Title: Alpha\n## Interface: 11508\n")
        write(os.path.join(self.scan, "Beta", "Beta.toc"), "## Title: Beta\n## SavedVariables: BetaDB\n")
        write(os.path.join(self.scan, "Beta", "Beta_Vanilla.toc"), "## Title: Beta V\n")
        write(os.path.join(self.scan, "notes.txt"), "a plain file: counted in skipped_entries\n")
        self.beta = os.path.join(self.scan, "Beta")
        code, self.clean, err, _ = self.call(tr.main, "scan", self.scan)
        self.assertEqual((code, err, sha(self.clean)), (0, "", BASE_SCAN))
        self.clean_addon = self.call(tr.main, "addon", self.beta)[1]

    def deny_top_level(self, links=False):
        denied = [os.path.dirname(write(os.path.join(self.scan, name, f"{name}.toc"), "## Title: x\n"))
                  for name in (".codex", "xTokenAddon")]
        if not links:
            return denied, [entry("dir", NAME), entry("dir", WORD)]
        target = os.path.dirname(write(os.path.join(self.vault, "LinkAddon", "LinkAddon.toc"), "## Title: x\n"))
        return denied + [self.link(os.path.join(self.scan, "LinkAddon"), target), target], \
            [entry("dir", NAME), entry("dir", NAME), entry("dir", WORD)]  # .codex, LinkAddon, xTokenAddon

    def deny_candidates(self, links=False):
        denied = [write(os.path.join(self.beta, "Beta_Token.toc"), "## Title: x\n")]
        write(os.path.join(self.beta, "token-notes.lua"), "-- not a TOC: never reported\n")
        if not links:
            return denied, [entry("file", WORD)]
        target = write(os.path.join(self.vault, "x.toc"), "## Title: x\n")  # Beta_Mainline would be selected
        return denied + [self.link(os.path.join(self.beta, "Beta_Mainline.toc"), target), target], \
            [entry("file", NAME), entry("file", WORD)]  # Beta_Mainline.toc, Beta_Token.toc

    def check(self, mode, arg, clean, denied, expected):
        for order in (None, "reversed"):
            with self.subTest(mode=mode, order=order):
                code, out, err, seen = self.call(tr.main, mode, arg, order=order)
                self.assertEqual((code, out), (0, clean), err)  # the document without the child
                self.assert_skipped(err, expected)
                self.assert_no_names(out)
                self.assert_untouched(seen, *denied)

    def test_denied_scan_entries_are_passed_over(self):
        for links in (False, True):
            with self.subTest(links=links):
                denied, expected = self.deny_top_level(links)
                self.check("scan", self.scan, self.clean, denied, expected)

    def test_denied_toc_candidates_are_passed_over(self):
        for links in (False, True):
            with self.subTest(links=links):
                denied, expected = self.deny_candidates(links)
                self.check("addon", self.beta, self.clean_addon, denied, expected)
                self.check("scan", self.scan, self.clean, denied, expected)

    def test_skipped_line_order_is_the_scan_order(self):
        top, top_expected = self.deny_top_level()
        inner, inner_expected = self.deny_candidates()
        self.check("scan", self.scan, self.clean, top + inner, top_expected + inner_expected)

    def test_denied_named_targets_exit_2(self):
        codex = os.path.dirname(write(os.path.join(self.tmp, ".codex", "Foo", "Foo.toc"), "## Title: x\n"))
        token = os.path.dirname(write(os.path.join(self.tmp, "xTokenAddon", "xTokenAddon.toc"), "## Title: x\n"))
        word_toc = write(os.path.join(self.beta, "Beta_Token.toc"), "## Title: x\n")
        prefix = "REFUSED (exit 2): refusing a TOC reader path: CREDENTIAL_PATH_DENIED: "
        for mode, arg, rule in (("file", os.path.join(codex, "Foo.toc"), NAME), ("file", word_toc, WORD),
                                ("addon", codex, NAME), ("addon", token, WORD), ("scan", os.path.dirname(codex), NAME)):
            with self.subTest(mode=mode, rule=rule):
                self.assert_refused(self.call(tr.main, mode, arg), prefix + rule, codex, token, word_toc)
        target = os.path.dirname(write(os.path.join(self.vault, "Foo", "Foo.toc"), "## Title: x\n"))
        for mode in ("addon", "scan"):  # a named link into a denied place: refused, never followed
            with self.subTest(mode=mode, link=True):
                link = self.link(os.path.join(self.tmp, f"Link{mode}"), target if mode == "addon" else self.vault)
                self.assert_refused(self.call(tr.main, mode, link), prefix + NAME + " (in the resolved full path)",
                                    target)

    def test_clean_and_missing_children_print_nothing(self):
        self.assertEqual(self.call(tr.main, "scan", self.scan, order="reversed")[1:3], (self.clean, ""))
        shutil.rmtree(self.beta)  # a child that is not there is not listed: no entry
        code, out, err, _ = self.call(tr.main, "scan", self.scan)
        self.assertEqual((code, err, json.loads(out)["skipped_entries"]), (0, "", 1))

    def test_cli_process_and_no_stderr(self):
        _, expected = self.deny_top_level()
        proc = subprocess.run([sys.executable, "-B", SCRIPT, "scan", self.scan], capture_output=True)
        self.assertEqual((proc.returncode, proc.stdout.decode("utf-8")), (0, self.clean))
        self.assert_skipped(proc.stderr.decode("utf-8").replace("\r\n", "\n"), expected)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(sys, "stderr", None):
            self.assertEqual(tr.main(["scan", self.scan]), 0)  # say() drops the line: never on stdout
        self.assertEqual(out.getvalue(), self.clean)


class AddonwellExport(Fixture):
    def setUp(self):
        super().setUp()
        self.root, self.out = os.path.join(self.tmp, "root"), os.path.join(self.tmp, "outbox")
        self.pc = os.path.join(self.root, "pc")
        self.catalog = write(os.path.join(self.tmp, "catalog.json"), '{"features": [], "suggestions": []}\n')
        write(os.path.join(self.pc, "addonwell-collection-2026-11-01.json"),
              '{"addons": [{"name": "Alpha", "url": "https://github.com/example/alpha"}]}\n')

    def export(self, *extra, order=None):
        result = self.call(ae.main, "--root", self.root, "--catalog", self.catalog, "--out", self.out,
                          "--date", DAY, "--generated-at", STAMP, *extra, order=order)
        files = {}
        if os.path.isdir(self.out):
            for name in sorted(os.listdir(self.out)):
                with open(os.path.join(self.out, name), encoding="utf-8") as fh:
                    files[name] = fh.read()
            shutil.rmtree(self.out)
        return result, files

    def test_denied_collection_matches_are_passed_over(self):
        (code, clean_out, err, _), clean_files = self.export()
        self.assertEqual((code, err), (0, ""))
        denied = [write(os.path.join(self.pc, "addonwell-collection-2026-12-token.json"), '{"addons": []}\n')]
        expected = [entry("file", WORD, "addonwell_export")]
        for links in (False, True):
            if links:
                target = write(os.path.join(self.vault, "c.json"), '{"addons": []}\n')
                denied += [self.link(os.path.join(self.pc, "addonwell-collection-2026-12-31.json"), target), target]
                expected = [entry("file", NAME, "addonwell_export")] + expected  # 2026-12-31 before 2026-12-token
            for order in (None, "reversed"):
                with self.subTest(links=links, order=order):
                    (code, out, err, seen), files = self.export(order=order)
                    self.assertEqual((code, out, files), (0, clean_out, clean_files), err)
                    self.assert_skipped(err, expected)
                    self.assert_no_names(*files.values())
                    for name in ("2026-12-31", "2026-12-token", ".codex"):  # stdout names only the outbox
                        self.assertNotIn(name, out)
                    self.assert_untouched(seen, *denied)

    def test_denied_named_inputs_and_out_exit_2(self):
        codex = write(os.path.join(self.tmp, ".codex", "in.json"), '{"addons": []}\n')
        token = write(os.path.join(self.tmp, "xTokenColl.json"), '{"addons": []}\n')
        secret_root = os.path.join(self.tmp, "xSecretRoot")
        shutil.copytree(self.root, secret_root)
        for flag, value, rule in (("--catalog", codex, NAME), ("--collection", token, WORD), ("--plan", codex, NAME),
                                  ("--trends", token, WORD), ("--root", secret_root, WORD),
                                  ("--out", os.path.join(self.tmp, "xTokenOut"), WORD)):
            with self.subTest(flag=flag):
                (result, files) = self.export(flag, value)
                self.assert_refused(result, f"addonwell_export: FAILED: refusing {flag}: CREDENTIAL_PATH_DENIED: "
                                            f"{rule}", codex, token, secret_root)
                self.assertEqual(files, {})
                self.assertFalse(os.path.exists(os.path.join(self.tmp, "xTokenOut")))

    def given(self):
        """--collection and --trends outside --root (with --catalog and --out: nothing read under --root), and --plan."""
        given = ("--collection", write(os.path.join(self.tmp, "coll.json"), '{"addons": []}\n'),
                 "--trends", write(os.path.join(self.tmp, "trends.json"), '{"suggestions": []}\n'))
        plan = ("--plan", write(os.path.join(self.tmp, "plan.json"), '{"format": "feature-owner-map", "features": []}\n'))
        for extra in ((), plan):  # a clean --root with the same inputs exits 0 and writes the outbox
            (code, _, err, _), files = self.export(*given, *extra)
            self.assertEqual((code, err, sorted(files)), (0, "", ["feature-plan-proposals.json", "manifest.json",
                                                                 "waypoint-suggestions.json"]))
        return given, plan

    def refuse_root(self, root, rule, *denied):
        given, plan = self.given()
        for extra in ((), plan):
            with self.subTest(rule=rule, plan=bool(extra)):
                result, files = self.export(*given, *extra, "--root", root)
                self.assert_refused(result, "addonwell_export: FAILED: refusing --root: CREDENTIAL_PATH_DENIED: "
                                            + rule, root, *denied)  # never listed, statted or opened
                self.assertEqual(files, {})
                self.assertFalse(os.path.exists(self.out))
        with self.assertRaises(ae.ExportDenied):  # a library caller of generate() too
            ae.generate(root=root, out_dir=self.out, catalog_path=self.catalog, collection_path=given[1],
                        trends_path=given[3], generated_at=STAMP)
        self.assertFalse(os.path.exists(self.out))

    def test_denied_root_is_refused_when_every_other_input_is_given(self):
        for name, rule in (("xSecretRoot", WORD), (".codex", NAME)):
            root = os.path.join(self.tmp, name)
            shutil.copytree(self.root, root)
            self.refuse_root(root, rule)

    def test_root_link_into_a_denied_place_is_refused_when_every_other_input_is_given(self):
        shutil.copytree(self.root, self.vault)
        link = self.link(os.path.join(self.tmp, "LinkAddon"), self.vault)
        self.refuse_root(link, NAME + " (in the resolved full path)", self.vault)


class AddonChecks(Fixture):
    def test_load_export_reads_the_script_through_guarded_fs(self):
        saved = sys.modules.pop("addonwell_export")
        self.addCleanup(sys.modules.__setitem__, "addonwell_export", saved)
        checked, real = [], gfs.check_path
        with mock.patch.object(gfs, "check_path", lambda p, **k: (checked.append(os.fspath(p)), real(p, **k))[1]), \
                mock.patch("importlib.util.spec_from_file_location", side_effect=AssertionError("a raw path load")):
            mod = ac._load_export()
        self.assertIn(ac.EXPORT_SCRIPT, checked)
        self.assertIsNot(mod, saved)
        self.assertEqual((mod.__name__, mod.__file__), ("addonwell_export", ac.EXPORT_SCRIPT))
        for name in ("validate_document", "validate_with_jsonschema", "addon_ref", "FEATURE_RE", "ISO_RE"):
            self.assertEqual(type(getattr(mod, name)), type(getattr(saved, name)), name)
        self.assertEqual(mod.normalize_url("https://www.GitHub.com/a/"), saved.normalize_url("https://www.GitHub.com/a/"))

    def test_denied_inputs_and_out_exit_2_without_a_name(self):
        codex = write(os.path.join(self.tmp, ".codex", "in.json"), "{}\n")
        token = os.path.join(self.tmp, "xTokenOut", "checks.json")
        os.makedirs(os.path.dirname(token))
        prefix = "REFUSED (exit 2): refusing {}: CREDENTIAL_PATH_DENIED: {}"
        for flag, value, rule in (("--catalog", codex, NAME), ("--toc-scan", codex, NAME),
                                  ("--collection", codex, NAME), ("--out", token, WORD)):
            with self.subTest(flag=flag):
                self.assert_refused(self.call(ac.main, "--generated-at", STAMP, flag, value),
                                    prefix.format(flag, rule), codex, token)
                self.assertEqual(os.listdir(os.path.dirname(token)), [])


if __name__ == "__main__":
    unittest.main()
