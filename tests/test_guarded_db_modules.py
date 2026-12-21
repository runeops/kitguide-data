"""import_snapshot, lockouts and news_feed reach paths only through waypoint.guarded_fs: a credential path is
refused before it is opened (helpers raise CredentialPathDenied; each CLI exits 2 with one stderr line carrying
neither the path nor its folder, before any roster load or warning). Synthetic temp folders only."""
import contextlib, io, os, shutil, sqlite3, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from waypoint import guarded_fs as gfs, import_snapshot as imp, lockouts, news_feed as nf, tracked_items  # noqa: E402
DATE = "2026-11-23"


def make_db(path):
    con = sqlite3.connect(path)
    with open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8") as fh:
        con.executescript(fh.read())
    con.commit(); con.close()


class GuardedDbModules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        os.makedirs(self.p(".codex"))
        p = mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", self.p("no-local-roster.json"))
        p.start(); self.addCleanup(p.stop)  # no local roster: a refusal must come before the placeholder warning
        make_db(self.p(".codex", "waypoint.db"))

    def p(self, *parts):
        return os.path.join(self.tmp, *parts)
    def link(self, target, name):
        try:
            os.symlink(target, self.p(name))
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not available")
        return self.p(name)

    def assertDenied(self, fn, *args):
        with self.assertRaises(gfs.CredentialPathDenied) as cm:
            fn(*args)
        self.assertNotIn(self.tmp, str(cm.exception))

    def assertRefused(self, main, argv, path, prefix):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        text = err.getvalue()
        self.assertEqual((code, len(text.splitlines()), out.getvalue()), (2, 1, ""), text)
        self.assertTrue(text.startswith(prefix + ": refusing") and "CREDENTIAL_PATH_DENIED" in text, text)
        for part in (path, self.tmp, os.path.basename(self.tmp), "private-secret-folder"):
            self.assertNotIn(part, text)

    def test_import_snapshot(self):
        self.assertDenied(imp.load_snapshot, self.p(".codex"), DATE)
        make_db(self.p("auth.json"))
        for db in (self.p(".codex", "waypoint.db"), self.p("auth.json")):
            self.assertDenied(imp.open_db, db)
        os.makedirs(self.p("snaps"))
        db = self.link(self.p(".codex", "waypoint.db"), "linked.db")
        self.assertRefused(imp.main, ["--date", DATE, "--snapshots", self.p("snaps"), "--db", db], db, "import_snapshot: FAILED")
        snaps = self.link(self.p(".codex"), "snaps-link")
        self.assertRefused(imp.main, ["--date", DATE, "--snapshots", snaps, "--db", self.p("snaps")], snaps, "import_snapshot: FAILED")

    def test_lockouts(self):
        open(self.p("auth.json"), "w").close()
        self.assertDenied(lockouts._read_json, self.p("auth.json"))
        self.assertDenied(lockouts._open_db, self.p(".codex", "waypoint.db"))
        raw = self.link(self.p(".codex"), "raw-link")
        self.assertRefused(lockouts.main, ["--raw", raw], raw, "lockouts: FAILED")
        db = self.link(self.p(".codex", "waypoint.db"), "db-link")
        self.assertRefused(lockouts.main, ["--raw", self.p("no-such-raw"), "--db", db], db, "lockouts: FAILED")
        os.makedirs(self.p("raw"))
        self.link(self.p("auth.json"), os.path.join("raw", "summary.json"))
        self.assertDenied(lockouts.probe_raw, self.p("raw"))

    def test_lockouts_db_uri_opens_odd_names(self):
        os.makedirs(self.p("a b#c%d"))
        db = self.p("a b#c%d", "waypoint.db")
        make_db(db)
        con = lockouts._open_db(db)
        con.execute("SELECT count(*) FROM weekly_status").fetchone(); con.close()
        uri = lockouts._db_uri(db)
        self.assertTrue(uri.startswith("file:") and uri.endswith("?mode=rw"), uri)
        self.assertFalse("#" in uri or " " in uri, uri)
        if os.name == "nt":  # Windows form file:///C:/..., as pathlib.Path.as_uri gave before
            import pathlib
            self.assertEqual(uri, pathlib.Path(os.path.abspath(db)).as_uri() + "?mode=rw")

    def test_news_feed(self):
        self.assertDenied(nf._load, mock.Mock(from_file=self.p(".codex", "waypoint.db")))
        self.assertDenied(nf.connect, self.p(".codex", "waypoint.db"))
        make_db(self.p("auth.json"))
        self.assertRefused(nf.main, ["unreported", "--db", self.p("auth.json")], self.p("auth.json"), "news_feed: FAILED")
        make_db(self.p("waypoint.db"))
        page = self.p(".codex", "page.json")
        shutil.copy(os.path.join(HERE, "fixtures", "news_feed", "page1.json"), page)
        self.assertRefused(nf.main, ["poll", "--db", self.p("waypoint.db"), "--from-file", page], page, "news_feed: FAILED")

    def test_denied_parent_folder_name_never_leaked(self):  # Review 1 finding 1: ahead of check_input_path
        folder = self.p("private-secret-folder")
        os.makedirs(folder)
        make_db(self.p("waypoint.db")); os.makedirs(self.p("snaps"))
        for main, argv, prefix in (
                (imp.main, ["--date", DATE, "--snapshots", self.p("snaps"), "--db", os.path.join(folder, "waypoint.db")], "import_snapshot: FAILED"),
                (imp.main, ["--date", DATE, "--snapshots", folder, "--db", self.p("waypoint.db")], "import_snapshot: FAILED"),
                (lockouts.main, ["--raw", folder], "lockouts: FAILED"),
                (lockouts.main, ["--raw", self.p("snaps"), "--db", os.path.join(folder, "waypoint.db")], "lockouts: FAILED")):
            with self.subTest(prefix=prefix, argv=argv[1]):
                self.assertRefused(main, argv, folder, prefix)

    def test_probe_raw_refuses_denied_folder_before_load_owner(self):  # Review 1 finding 2
        folder = self.p("private-secret-folder")
        os.makedirs(folder)
        err = io.StringIO()
        with mock.patch.object(lockouts, "load_owner", side_effect=AssertionError("roster loaded")) as lo, \
                contextlib.redirect_stderr(err), self.assertRaises(gfs.CredentialPathDenied) as cm:
            lockouts.probe_raw(folder)
        lo.assert_not_called(); self.assertEqual(err.getvalue(), "")
        self.assertNotIn("private-secret-folder", str(cm.exception))
