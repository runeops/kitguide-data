"""source_health reaches paths only through waypoint.guarded_fs: a credential path is refused before it is opened, listed, checked or written
(helpers raise CredentialPathDenied, even for a denied path that does not exist; the CLI exits 2 with one stderr line carrying neither the path nor its folder; a denied output leaves no temp file).
Synthetic temp folders only; no network."""
import contextlib, io, json, os, shutil, sys, tempfile, types, unittest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
from waypoint import source_health as sh, guarded_fs as gfs  # noqa: E402
import test_tracked_characters_hygiene as hyg  # noqa: E402
from _symlinks import require_symlinks  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "source_health")
ROSTER = os.path.join(FIX, "tracked_characters.json")
setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the fixture roster's owner


class GuardedSourceHealth(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        for d in (".codex", "private-secret-folder", "ok", "repo/config", "repo/data/gear"):
            os.makedirs(self.p(d))
        shutil.copytree(os.path.join(FIX, "changes"), self.p("ok", "changes"))
        for f in ("config/gear.json", "data/gear/items-forever.json"):
            self.write(self.p("repo", f), {"client_build": "1.60.1.71091", "build": "1.60.1.71091"})

    p = lambda self, *parts: os.path.join(self.tmp, *parts)

    def write(self, path, doc):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(doc if isinstance(doc, str) else json.dumps(doc))
        return path

    def denied_paths(self):  # denied folder (existing file), denied file name, denied folders whose file does not exist
        return [self.p(".codex", "x.json"), self.p("auth.json"), self.p(".codex", "missing.json"),
                self.p("private-secret-folder", "missing.json")]

    def assertDenied(self, fn, *args, **kw):
        with self.assertRaises(gfs.CredentialPathDenied) as cm:
            fn(*args, **kw)
        self.assertNotIn(os.path.basename(self.tmp), str(cm.exception))
        self.assertNotIn("private-secret-folder", str(cm.exception))

    def leftovers(self):
        return [f for _, _, fs in os.walk(self.tmp) for f in fs if f.endswith(".tmp") or f.startswith(".source-health-")]

    def test_readers_refuse_existing_and_missing_denied_paths(self):
        self.write(self.p(".codex", "x.json"), {})
        self.write(self.p("auth.json"), {})
        for path in self.denied_paths():
            with self.subTest(path=os.path.basename(path)):
                self.assertDenied(sh._read_file, path, "--pc-json")
                self.assertDenied(sh._exists, path, "--snapshot")
                self.assertDenied(sh.load_roster, path)
                self.assertDenied(sh.print_collector, path)
        with open(ROSTER, "rb") as fh:
            self.assertEqual(sh._read_file(ROSTER, "--tracked-characters"), fh.read())

    def test_read_changes_dir_refuses_denied_dir_and_denied_file_inside(self):
        for d in (self.p(".codex"), self.p("private-secret-folder"), self.p(".codex", "missing")):
            self.assertDenied(sh.read_changes_dir, d)
        changes, meta = sh.read_changes_dir(self.p("ok", "changes"))
        self.assertEqual(changes["status"], "ok"); self.assertTrue(changes["entries"]); self.assertEqual(meta["kind"], "changes_dir")
        self.write(self.p("ok", "changes", "auth.json"), {"created": "x", "entries": []})
        self.assertDenied(sh.read_changes_dir, self.p("ok", "changes"))

    def test_read_changes_dir_refuses_denied_symlink_or_oversize_file_inside(self):
        d, f = self.p("ok", "changes"), self.p("ok", "changes", "auth.json")
        self.write(f, " " * (sh.MAX_CHANGES_BYTES + 1))  # oversized credential-named file
        self.assertDenied(sh.read_changes_dir, d)
        os.remove(f)
        require_symlinks(self)
        os.symlink(self.p("ok", "changes", "job-0001.json"), f)  # symlinked credential-named file
        self.assertDenied(sh.read_changes_dir, d)
        os.remove(f)
        os.makedirs(f)  # credential-named folder
        self.assertDenied(sh.read_changes_dir, d)

    def test_cli_refusal_for_empty_string_path_flags(self):
        denied_cwd = self.p(".codex")
        for flag in ("--pc-json", "--changes-dir", "--snapshot", "--addons-json", "--history", "--config",
                     "--tracked-characters", "--repo-root", "--out", "--catalog-manifest"):
            with self.subTest(flag=flag):
                out, err = io.StringIO(), io.StringIO()
                old = os.getcwd(); os.chdir(denied_cwd)
                try:
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = sh.main(["--date", "2026-11-27", "--tracked-characters", ROSTER, flag, ""])
                finally:
                    os.chdir(old)
                self.assertRefused(code, out.getvalue(), err.getvalue())

    def test_read_changes_dir_refuses_denied_file_before_count_check(self):
        d = self.p("ok", "changes")
        for i in range(sh.MAX_CHANGES_FILES + 1):
            self.write(os.path.join(d, "many-%05d.json" % i), {"created": "x", "entries": []})
        self.write(os.path.join(d, "auth.json"), {"created": "x", "entries": []})
        self.assertDenied(sh.read_changes_dir, d)

    def test_write_out_refuses_denied_output_and_writes_atomically(self):
        doc = {"date": "2026-11-27", "b": 1}
        for out in (self.p("auth.json"), self.p(".codex", "out"), self.p("private-secret-folder", "new", "out")):
            self.assertDenied(sh.write_out, out, doc)
        self.assertFalse(os.path.exists(self.p("private-secret-folder", "new")))
        self.assertEqual(self.leftovers(), [])
        out = self.p("ok", "sub", "out")
        path = sh.write_out(out, doc)
        self.assertEqual(path, os.path.join(out, "source-health-2026-11-27.json"))
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), doc)
        os.utime(path, (1, 1))
        sh.write_out(out, dict(doc))  # unchanged content is not rewritten
        self.assertEqual(os.stat(path).st_mtime, 1)
        sh.write_out(out, {"date": "2026-11-27", "b": 2})
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["b"], 2)
        self.assertEqual(self.leftovers(), [])

    def test_print_collector_happy_path(self):
        text = sh.print_collector(ROSTER)
        self.assertIn("$Characters = @(", text); self.assertNotIn("<Name>-<Surname>", text)

    def run_cli(self, extra):
        out, err = io.StringIO(), io.StringIO()
        argv = ["--date", "2026-11-27", "--tracked-characters", ROSTER, "--repo-root", self.p("repo")]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sh.main(argv + extra)
        return code, out.getvalue(), err.getvalue()

    def test_cli_refusal_for_each_denied_flag(self):
        self.write(self.p(".codex", "x.json"), {})
        for flag in ("--pc-json", "--changes-dir", "--snapshot", "--addons-json", "--history", "--config",
                     "--tracked-characters", "--repo-root", "--out", "--catalog-manifest"):
            for path in self.denied_paths():
                with self.subTest(flag=flag, path=os.path.basename(path)):
                    code, out, text = self.run_cli([flag, path])
                    self.assertRefused(code, out, text)
        for path in self.denied_paths():
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = sh.main(["--print-collector", "--tracked-characters", path])
            self.assertRefused(code, out.getvalue(), err.getvalue())
        self.assertFalse(os.path.exists(self.p(".codex", "out")))
        self.assertEqual(self.leftovers(), [])
        code, out, text = self.run_cli(["--changes-dir", self.p("ok", "changes"), "--out", self.p("ok", "reports")])
        self.assertEqual((code, text), (0, ""), text)

    def assertRefused(self, code, out, text):
        self.assertEqual((code, len(text.splitlines()), out), (2, 1, ""), text)
        self.assertIn("refusing", text); self.assertIn("CREDENTIAL_PATH_DENIED", text)
        self.assertNotIn("path part", text)
        for part in (self.tmp, os.path.basename(self.tmp), "private-secret-folder"):
            self.assertNotIn(part, text)


if __name__ == "__main__":
    unittest.main()
