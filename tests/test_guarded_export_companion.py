"""export_companion reaches paths only through waypoint.guarded_fs: credential paths are refused (also when missing); the CLI exits 2, one stderr line, no path or folder. Synthetic only."""
import contextlib, importlib.util, io, json, os, sqlite3, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(ROOT, "scripts", "export_companion.py")
sys.path[:0] = [ROOT, HERE]
from waypoint import guarded_fs as gfs  # noqa: E402
import test_tracked_characters_hygiene as hyg  # noqa: E402
setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the fixture roster's owner


def load():
    spec = importlib.util.spec_from_file_location("export_companion_guarded_test", SCRIPT)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


class GuardedExportCompanion(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        for d in (".codex", "private-secret-folder", "ok"):
            os.makedirs(self.p(d))
        self.m = load()
        self.db = self.make_db(self.p("ok"))
        self.make_db(self.p(".codex"))
        with open(hyg.fixture_roster_path(self.tmp), encoding="utf-8") as src, open(self.p("roster.json"), "w", encoding="utf-8") as dst:
            dst.write(src.read())  # explicit roster for script mode: no placeholder warning there
    p = lambda self, *parts: os.path.join(self.tmp, *parts)
    def make_db(self, folder):
        con = sqlite3.connect(os.path.join(folder, "w.db"))
        with open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8") as fh:
            con.executescript(fh.read())
        con.commit(); con.close()
        return os.path.join(folder, "w.db")
    denied_dbs = lambda self: [self.p(".codex", "w.db"), self.p("auth.json"), self.p(".codex", "missing.db"), self.p("private-secret-folder", "missing.db")]
    denied_outs = lambda self: [self.p(".codex", "c.json"), self.p("auth.json"), self.p("private-secret-folder", "new", "c.json")]
    def assertDenied(self, fn, *args):
        with self.assertRaises(gfs.CredentialPathDenied) as cm:
            fn(*args)
        for part in (os.path.basename(self.tmp), "private-secret-folder"):
            self.assertNotIn(part, str(cm.exception))
    def assertNoTmp(self):
        self.assertEqual([f for _, _, fs in os.walk(self.tmp) for f in fs if f.endswith(".tmp")], [])
    def test_connect_refuses_credential_db_and_opens_valid_db(self):
        for path in self.denied_dbs():
            with self.subTest(path=os.path.basename(path)):
                self.assertDenied(self.m._connect, path)
        con = self.m._connect(self.db)
        try:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM characters").fetchone()[0], 0)
            self.assertIs(con.row_factory, sqlite3.Row)
        finally:
            con.close()
    def test_export_refuses_denied_output_before_build_and_writes_atomically(self):
        con = self.m._connect(self.db)
        try:
            for out in self.denied_outs():
                with self.subTest(out=os.path.basename(out)), mock.patch.object(self.m, "build", wraps=self.m.build) as built:
                    self.assertDenied(self.m.export_from_db, con, out)
                    self.assertEqual(built.call_count, 0)  # refused before any read
                    self.assertFalse(os.path.exists(out) or os.path.exists(out + ".tmp"))
            self.assertFalse(os.path.exists(self.p("private-secret-folder", "new")))
            dest, data = self.m.export_from_db(con, self.p("ok", "sub", "latest.json"))
            with open(dest, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), json.loads(json.dumps(data)))
            self.assertNoTmp()
        finally:
            con.close()
    def test_attunement_uses_normal_import_of_onyxia_attunement(self):
        from scripts import onyxia_attunement
        raw = {"chain": "alliance", "steps_done": 2, "total": 16, "last_step": {"id": 4183, "name": "The True Masters", "unverified": True}}
        for value in (None, raw, {"chain": "alliance", "steps_done": 0, "total": 16, "last_step": None}):
            self.assertEqual(self.m._attunement(value), onyxia_attunement.display(value))
        self.assertEqual(self.m._attunement(raw)["status"], "unknown")
        with open(SCRIPT, encoding="utf-8") as fh:
            self.assertNotIn("spec_from_file_location", fh.read())
    def run_cli(self, flag, path, script_mode):
        argv = ["--db", self.db, "--out", self.p("ok", "latest.json")] + (["--tracked-characters", self.p("roster.json")] if script_mode else [])
        if flag:
            argv = [a for i, a in enumerate(argv) if a != flag and argv[i - 1] != flag] + [flag, path]
        if script_mode:
            r = subprocess.run([sys.executable, "-B", SCRIPT] + argv, cwd=self.tmp, capture_output=True, text=True, timeout=120)
            return r.returncode, r.stdout, r.stderr
        out, err = io.StringIO(), io.StringIO()
        hyg.pin_fixture_roster(); self.addCleanup(hyg.unpin_fixture_roster)  # fresh pin: the placeholder warning prints once per pin
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = self.m.main(argv)
            except SystemExit as exc:
                code = exc.code
            except Exception as exc:  # a refusal that escapes main() (e.g. InputRefused) is recorded, not an error
                code = "raised " + type(exc).__name__
        return code, out.getvalue(), err.getvalue()
    def test_cli_refusal_for_each_denied_flag(self):
        cases = [("--tracked-characters", p) for p in (self.p(".codex", "r.json"), self.p("auth.json"))]
        cases += [("--db", p) for p in self.denied_dbs()] + [("--out", p) for p in self.denied_outs()]
        for script_mode in (False, True):
            for flag, path in cases:
                with self.subTest(flag=flag, path=os.path.basename(path), script_mode=script_mode):
                    code, out, text = self.run_cli(flag, path, script_mode)
                    self.assertEqual((code, len(text.splitlines()), out), (2, 1, ""), (code, text))
                    self.assertTrue(text.startswith("export_companion: FAILED: refusing " + flag) and "CREDENTIAL_PATH_DENIED" in text, text)
                    self.assertIn("a path component ", text)
                    for part in (self.tmp, os.path.basename(self.tmp), "private-secret-folder"):
                        self.assertNotIn(part, text)
        self.assertFalse(os.path.exists(self.p("ok", "latest.json")) or os.path.exists(self.p("private-secret-folder", "new")))
        self.assertNoTmp()
        self.assertEqual(self.run_cli(None, None, True)[::2], (0, ""))  # happy path in script mode still exits 0
        self.assertTrue(os.path.exists(self.p("ok", "latest.json")))
    def run_unpinned(self, flag, path):  # clean checkout: no local roster, so load_owner() would print the placeholder warning
        if hyg._pins:
            hyg.unpin_fixture_roster(); self.addCleanup(hyg.pin_fixture_roster)
        with mock.patch.object(self.m.tracked_items, "CHARACTERS_LOCAL_PATH", self.p("ok", "no-local-roster.json")):
            argv = ["--db", self.db, "--out", self.p("ok", "latest.json"), flag, path]
            r = subprocess.run([sys.executable, "-B", SCRIPT] + argv, cwd=self.tmp, capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout, r.stderr
    def test_refusals_stay_one_line_without_a_local_roster_and_for_account_folder_rosters(self):
        cases = [("--db", self.p(".codex", "missing.db")), ("--out", self.p("auth.json")), ("--tracked-characters", self.p(".codex", "r.json")),
                 ("--tracked-characters", self.p("WTF", "Account", "SecretRealm", "roster.json"))]
        for flag, path in cases:
            with self.subTest(flag=flag, path=os.path.basename(os.path.dirname(path))):
                code, out, text = self.run_unpinned(flag, path)
                self.assertEqual((code, len(text.splitlines()), out), (2, 1, ""), (code, text))
                self.assertTrue(text.startswith("export_companion: FAILED: refusing ") and "a path component " in text, text)
                for part in (self.tmp, os.path.basename(self.tmp), "SecretRealm", "Account", "Traceback", "WAYPOINT WARNING"):
                    self.assertNotIn(part, text)
        self.assertFalse(os.path.exists(self.p("ok", "latest.json")))


if __name__ == "__main__":
    unittest.main()
