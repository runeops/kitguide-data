"""raid_readiness reaches paths only through waypoint.guarded_fs: a credential path is refused before it is opened,
listed, checked, connected or written (CredentialPathDenied, even for a denied path that does not exist; the CLI exits 2
with one stderr line carrying neither the path nor its parent folder; a denied output leaves no temp file).
Synthetic temp folders only; no network."""
import ast, contextlib, inspect, io, json, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
from waypoint import raid_readiness as rr, guarded_fs as gfs, tracked_items  # noqa: E402
import test_raid_readiness as trr  # noqa: E402  (snapshot, write_history, make_db, CHARS)
import test_tracked_characters_hygiene as hyg  # noqa: E402
from _symlinks import require_symlinks  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "raid_readiness")
LIST_NEW, COLLECTION = os.path.join(FIX, "addons-installed-2026-11-26.txt"), os.path.join(FIX, "addonwell-collection-2026-11-27-0900.json")
DAY = "2026-11-27"
setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the fixture roster's owner
FLAGS = ("--history", "--db", "--inventory-json", "--inventory-dir", "--addons-list", "--collection",
         "--tracked-characters", "--out")


class GuardedRaidReadiness(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        for d in (".codex", "private-secret-folder", "hist", "inv", "out"):
            os.makedirs(self.p(d))
        trr.write_history(self.p("hist"), [trr.snapshot("2026-11-26", {"testa-shaman": {"level": 50, "last_seen_ct": "2026-11-26 20:00 CT"}})])
        self.roster = self.write(self.p("tracked_characters.json"), {"format": "waypoint-tracked-characters", "schema_version": 1,
                                 "owner": "Testowner", "characters": [{"name": n, "surname": s} for n, s in trr.CHARS]})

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
        for part in (self.tmp, os.path.basename(self.tmp), "private-secret-folder"):
            self.assertNotIn(part, str(cm.exception))

    def leftovers(self):
        return [f for _, _, fs in os.walk(self.tmp) for f in fs if f.endswith(".tmp")]

    def test_read_capped_refuses_existing_and_missing_denied_paths(self):
        self.write(self.p(".codex", "x.json"), {})
        self.write(self.p("auth.json"), {})
        for path in self.denied_paths():
            with self.subTest(path=os.path.basename(path)):
                self.assertDenied(rr._read_capped, path, "snapshot")
        with open(LIST_NEW, "rb") as fh:
            self.assertEqual(rr._read_capped(LIST_NEW, "--addons-list"), fh.read())
        for fn in (rr.read_addons_list, rr.read_collection):
            for path in self.denied_paths():  # existing and missing denied paths, both readers
                with self.subTest(reader=fn.__name__, path=os.path.basename(path)):
                    self.assertDenied(fn, path, None, DAY)
        self.assertTrue(rr.read_addons_list(LIST_NEW, None, DAY)["folders"])
        self.assertTrue(rr.read_collection(COLLECTION, None, DAY)["slugs"] is not None)

    def test_attunement_reason_reads_the_script_without_a_dynamic_import(self):
        tree = ast.parse(open(os.path.join(ROOT, "scripts", "onyxia_attunement.py"), encoding="utf-8").read())
        want = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", None) == "UNKNOWN_REASON" for t in n.targets))
        self.assertEqual(rr.ATTUNEMENT_REASON, want)
        self.assertEqual(rr._attunement_reason(), want)
        src = inspect.getsource(rr)
        self.assertNotIn("importlib", src); self.assertNotIn("pathlib", src)

    def test_history_observations_refuses_denied_dir_and_every_listed_entry(self):
        for d in (self.p(".codex"), self.p("private-secret-folder"), self.p(".codex", "missing")):
            self.assertDenied(rr.history_observations, d, DAY, [])
        obs, read = rr.history_observations(self.p("hist"), DAY, [])
        self.assertEqual((len(obs), read), (1, ["2026-11-26.json"]))
        self.write(self.p("hist", "auth.json"), {})  # not a dated snapshot name, still checked
        self.assertDenied(rr.history_observations, self.p("hist"), DAY, [])
        os.remove(self.p("hist", "auth.json"))
        require_symlinks(self)
        os.symlink(self.p("hist", "2026-11-26.json"), self.p("hist", "auth.json"))
        self.assertDenied(rr.history_observations, self.p("hist"), DAY, [])

    def test_db_observations_refuses_denied_db_before_owner_and_existence(self):
        db = trr.make_db(self.p("waypoint.db"), [("testa-shaman", "2026-11-26 20:00:00", "savedvariables", 50, 0)])
        obs, info = rr.db_observations(db, DAY, [], True, self.roster)
        self.assertEqual(info["rows_used"], len(obs)); self.assertTrue(obs)
        for path in self.denied_paths() + [self.p(".codex", "missing.db")]:
            for explicit in (True, False):
                with self.subTest(path=os.path.basename(path), explicit=explicit), mock_load_owner() as owner:
                    self.assertDenied(rr.db_observations, path, DAY, [], explicit, self.roster)
                    owner.assert_not_called()

    def test_load_inventory_refuses_denied_file_dir_and_listed_entries(self):
        self.assertDenied(rr.load_inventory, self.p("auth.json"), None, DAY)
        for d in (self.p(".codex"), self.p("private-secret-folder", "missing")):
            self.assertDenied(rr.load_inventory, None, d, DAY)
        self.assertEqual(rr.load_inventory(None, self.p("inv"), DAY), (None, None))
        self.write(self.p("inv", "auth.json"), {})
        self.assertDenied(rr.load_inventory, None, self.p("inv"), DAY)
        os.remove(self.p("inv", "auth.json"))
        require_symlinks(self)
        os.symlink(self.p("inv"), self.p("inv", "auth.json"))  # symlinked credential-named entry
        self.assertDenied(rr.load_inventory, None, self.p("inv"), DAY)

    def test_build_checks_every_input_before_load_owner(self):
        base = dict(characters=None, tracked_characters_path=self.roster, history_dir=self.p("hist"), db_path=None)
        self.assertEqual(rr.build(DAY, **base)["format"], rr.FORMAT)
        for key, flag in (("history_dir", "--history"), ("db_path", "--db"), ("inventory_path", "--inventory-json"),
                          ("inventory_dir", "--inventory-dir"), ("addons_list", "--addons-list"),
                          ("collection", "--collection"), ("tracked_characters_path", "--tracked-characters")):
            with self.subTest(flag=flag), mock_load_owner() as owner:
                self.assertDenied(rr.build, DAY, **dict(base, **{key: self.p(".codex", "missing.json")}))
                owner.assert_not_called()

    def test_write_refuses_denied_output_and_writes_atomically(self):
        doc = rr.build(DAY, characters=trr.CHARS, history_dir=self.p("hist"), db_path=None)
        for out in (self.p("auth.json"), self.p(".codex", "out"), self.p("private-secret-folder", "new", "out")):
            self.assertDenied(rr.write, doc, out)
        self.assertFalse(os.path.exists(self.p("private-secret-folder", "new")))
        self.assertEqual(self.leftovers(), [])
        out = self.p("out", "sub")
        path, changed = rr.write(doc, out)
        self.assertEqual((path, changed), (self.p("out", "sub", DAY + ".json"), True))
        self.assertEqual(rr.write(doc, out), (path, False))  # unchanged content is not rewritten
        self.assertEqual(self.leftovers(), [])
        self.assertFalse(hasattr(rr, "make_temp_file"))

    def run_cli(self, extra, cwd=None):
        out, err = io.StringIO(), io.StringIO()
        inv = [] if extra and extra[0] in ("--inventory-json", "--inventory-dir") else ["--inventory-dir", self.p("inv")]
        argv = ["--date", DAY, "--history", self.p("hist")] + ([] if extra and extra[0] == "--db" else ["--no-db"]) + inv + [
                "--tracked-characters", self.roster, "--out", self.p("out")]
        old = os.getcwd()
        try:
            if cwd:
                os.chdir(cwd)
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = rr.main(argv + extra)
        finally:
            os.chdir(old)
        return code, out.getvalue(), err.getvalue()

    def assertRefused(self, code, out, text):
        self.assertEqual((code, len(text.splitlines()), out), (2, 1, ""), text)
        self.assertIn("refusing", text); self.assertIn("CREDENTIAL_PATH_DENIED", text)
        self.assertNotIn("path part", text); self.assertNotIn("Traceback", text)
        for part in (self.tmp, os.path.basename(self.tmp), "private-secret-folder"):
            self.assertNotIn(part, text)
        self.assertEqual(os.listdir(self.p("out")), []); self.assertEqual(self.leftovers(), [])

    def test_cli_refusal_for_each_denied_flag(self):
        self.write(self.p(".codex", "x.json"), {})
        self.write(self.p("auth.json"), {})
        for flag in FLAGS:
            for path in self.denied_paths():
                with self.subTest(flag=flag, path=os.path.basename(path)):
                    self.assertRefused(*self.run_cli([flag, path]))
        self.assertFalse(os.path.exists(self.p(".codex", "out")))
        code, out, err = self.run_cli([])
        self.assertEqual((code, err), (0, ""), (out, err)); self.assertTrue(os.path.isfile(self.p("out", DAY + ".json")))

    def test_cli_refusal_for_empty_string_path_flags(self):
        for flag in FLAGS:
            with self.subTest(flag=flag):
                self.assertRefused(*self.run_cli([flag, ""], cwd=self.p(".codex")))

    def test_cli_refuses_denied_listed_entry_in_history_and_inventory_dirs(self):
        self.write(self.p("hist", "notes.txt"), "x")
        os.rename(self.p("hist", "notes.txt"), self.p("hist", "auth.json"))
        self.assertRefused(*self.run_cli([]))
        os.remove(self.p("hist", "auth.json"))
        self.write(self.p("inv", "auth.json"), {})
        self.assertRefused(*self.run_cli(["--inventory-dir", self.p("inv")]))

    def test_db_observations_checks_empty_tracked_characters_path(self):
        old = os.getcwd(); os.chdir(self.p(".codex"))
        try:
            with mock_load_owner() as owner:
                self.assertDenied(rr.db_observations, self.p("missing.db"), DAY, [], False, "")
                owner.assert_not_called()
        finally:
            os.chdir(old)

    def test_write_refuses_report_symlink_into_denied_place_before_probe(self):
        require_symlinks(self)
        doc = rr.build(DAY, characters=trr.CHARS, history_dir=self.p("hist"), db_path=None)
        self.write(self.p("auth.json"), {})
        os.symlink(self.p("auth.json"), self.p("out", DAY + ".json"))
        probed, real = [], os.path.isfile
        def spy(path):
            probed.append(path); return real(path)
        with mock.patch.object(rr.os.path, "isfile", spy):
            self.assertDenied(rr.write, doc, self.p("out"))
        self.assertEqual(probed, [])
        self.assertEqual(self.leftovers(), [])

    def test_attunement_reason_refuses_script_symlink_into_denied_place_before_probe(self):
        require_symlinks(self)
        pkg = self.p("pkg"); os.makedirs(self.p("pkg", "waypoint")); os.makedirs(self.p("pkg", "scripts"))
        self.write(self.p(".codex", "onyxia_attunement.py"), "UNKNOWN_REASON = 'x'\n")
        os.symlink(self.p(".codex", "onyxia_attunement.py"), self.p("pkg", "scripts", "onyxia_attunement.py"))
        probed, real = [], os.path.isfile
        def spy(path):
            probed.append(path); return real(path)
        with mock.patch.object(rr, "__file__", self.p("pkg", "waypoint", "raid_readiness.py")), \
                mock.patch.object(rr.os.path, "isfile", spy):
            self.assertDenied(rr._attunement_reason)
        self.assertEqual(probed, [])

    def test_cli_no_local_roster_denied_listed_entry_is_one_stderr_line(self):
        """No local roster and no --tracked-characters: a denied entry inside --history, --inventory-dir or the report
        file itself still exits 2 with the one refusal line (no placeholder-owner warning ahead of it)."""
        missing = self.p("no-local", "tracked_characters.local.json")
        base = [sys.executable, "-B", "-m", "waypoint.raid_readiness", "--date", DAY, "--no-db", "--out", self.p("out")]
        cases = {"history": [], "inventory": ["--inventory-dir", self.p("inv")], "report symlink": []}
        for label, extra in cases.items():
            with self.subTest(case=label):
                if label == "report symlink":
                    require_symlinks(self)
                    self.write(self.p("auth.json"), {})
                    os.symlink(self.p("auth.json"), self.p("out", DAY + ".json"))
                else:
                    self.write(self.p("hist" if label == "history" else "inv", "auth.json"), {})
                argv = base + ["--history", self.p("hist")] + (extra or ["--no-inventory"])
                env = dict(os.environ, PYTHONPATH=ROOT)
                with mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", missing):
                    # the CLI runs in a child whose default roster is the committed one (no local roster file)
                    done = subprocess.run(argv, cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
                self.assertEqual((done.returncode, len(done.stderr.splitlines()), done.stdout), (2, 1, ""), done.stderr)
                self.assertIn("CREDENTIAL_PATH_DENIED", done.stderr); self.assertNotIn("WARNING", done.stderr)
                self.assertNotIn("Traceback", done.stderr); self.assertNotIn(os.path.basename(self.tmp), done.stderr)
                for f in (self.p("hist", "auth.json"), self.p("inv", "auth.json"), self.p("out", DAY + ".json")):
                    if os.path.lexists(f):
                        os.remove(f)


@contextlib.contextmanager
def mock_load_owner():
    from unittest import mock
    with mock.patch.object(rr, "load_owner", wraps=rr.load_owner) as m:
        yield m


if __name__ == "__main__":
    unittest.main()
