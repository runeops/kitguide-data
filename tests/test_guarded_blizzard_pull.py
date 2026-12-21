"""blizzard_pull reaches paths only through waypoint.guarded_fs: a credential path is refused before it is opened,
listed, checked, connected, removed or written (CredentialPathDenied, even for a denied path that does not exist; the CLI
exits 2 with one stderr line carrying neither the path nor its parent folder). Synthetic temp folders only; no network,
no secrets, no live API."""
import contextlib, datetime, inspect, io, json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
import test_blizzard_pull as tbp  # noqa: E402  (load, Tmp, fake_get, SYNTH)
import test_tracked_characters_hygiene as hyg  # noqa: E402
from waypoint import guarded_fs as gfs, tracked_items  # noqa: E402
from _symlinks import require_symlinks  # noqa: E402

setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the fixture roster's owner
SCRIPT = os.path.join(ROOT, "scripts", "blizzard_pull.py")


class GuardedBlizzardPull(unittest.TestCase):
    def setUp(self):
        self.m = tbp.load()
        self.now = datetime.datetime(2026, 11, 23, 12, 0, tzinfo=self.m.CT)
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.base = self.p("base"); os.makedirs(self.base)
        self.m.BASE, self.m.DB = self.base, os.path.join(self.base, "waypoint.db")
        for d in (".codex", "private-secret-folder"):
            os.makedirs(self.p(d))

    p = lambda self, *parts: os.path.join(self.tmp, *parts)
    b = lambda self, *parts: os.path.join(self.base, *parts)

    def write(self, path, doc="{}"):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(doc if isinstance(doc, str) else json.dumps(doc))
        return path

    def db(self, guildmate=False):
        con = sqlite3.connect(self.m.DB)
        with open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8") as fh:
            con.executescript(fh.read())
        con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Arbrook','Rosandale','us','Testowner')")
        if guildmate:
            con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Testg','Guildmate','us','guildmate')")
        self.m.ensure_schema(con); con.commit()
        return con

    def denied_paths(self):  # denied folder (existing file), denied file name, denied folders whose file does not exist
        return [self.p(".codex", "x.json"), self.p("auth.json"), self.p(".codex", "missing.json"),
                self.p("private-secret-folder", "missing.json")]

    def assertDenied(self, fn, *args, **kw):
        with self.assertRaises(gfs.CredentialPathDenied) as cm:
            fn(*args, **kw)
        for part in (self.tmp, os.path.basename(self.tmp), "private-secret-folder"):
            self.assertNotIn(part, str(cm.exception))

    def run_main(self, argv, cwd=None):
        out, err = io.StringIO(), io.StringIO()
        old = os.getcwd()
        patches = [mock.patch.object(self.m, "_token"), mock.patch.object(self.m, "get", side_effect=tbp.fake_get),
                   mock.patch.object(sys, "argv", ["blizzard_pull.py"] + argv),
                   mock.patch.dict(os.environ, {"WAYPOINT_GUILD_SLUG": ""})]
        code = None
        try:
            if cwd:
                os.chdir(cwd)
            with contextlib.ExitStack() as stack:
                for pt in patches:
                    stack.enter_context(pt)
                stack.enter_context(contextlib.redirect_stdout(out)); stack.enter_context(contextlib.redirect_stderr(err))
                try:
                    code = self.m.main()
                except SystemExit as e:
                    code = e.code
        finally:
            os.chdir(old)
        return code, out.getvalue(), err.getvalue()

    def assertRefused(self, code, out, text):
        self.assertEqual((code, len(text.splitlines())), (2, 1), (code, out, text))
        self.assertIn("CREDENTIAL_PATH_DENIED", text); self.assertNotIn("WARNING", text)
        self.assertNotIn("path part", text); self.assertNotIn("Traceback", text)
        for part in (self.tmp, os.path.basename(self.tmp), "private-secret-folder"):
            self.assertNotIn(part, text)

    # --- module hygiene -------------------------------------------------------------------------
    def test_no_raw_fs_imports_left(self):
        src = inspect.getsource(self.m)
        self.assertNotIn("shutil", src); self.assertNotIn("importlib", src); self.assertNotIn("pathlib", src)

    def test_export_companion_loads_the_script_without_a_dynamic_import(self):
        con = self.db()
        self.m._export_companion(con)
        con.close()
        self.assertTrue(os.path.isfile(self.b("companion", "latest.json")))

    # --- writes ---------------------------------------------------------------------------------
    def test_save_refuses_denied_outdir_existing_and_missing(self):
        for d in (self.p(".codex"), self.p(".codex", "missing"), self.p("private-secret-folder", "missing")):
            with self.subTest(d=os.path.basename(d)):
                self.assertDenied(self.m.save, d, "slug", "profile", {})
                self.assertFalse(os.path.lexists(os.path.join(d, "slug")))
        self.m.save(self.b("raw", "x"), "slug", "a/b", {"k": 1})
        self.assertTrue(os.path.isfile(self.b("raw", "x", "slug", "a_b.json")))

    def test_save_refuses_symlinked_slug_folder_into_denied_place(self):
        require_symlinks(self)
        os.makedirs(self.b("out")); os.symlink(self.p(".codex"), self.b("out", "slug"))
        self.assertDenied(self.m.save, self.b("out"), "slug", "profile", {})
        self.assertEqual(os.listdir(self.p(".codex")), [])

    def test_write_journey_files_refuses_denied_journey_folder(self):
        require_symlinks(self)
        con = self.db()
        os.symlink(self.p(".codex"), self.b("journey"))
        try:
            self.assertDenied(self.m.write_journey_files, con)
            self.assertEqual(os.listdir(self.p(".codex")), [])
        finally:
            con.close()
        os.remove(self.b("journey"))
        con = sqlite3.connect(self.m.DB)
        try:
            self.assertEqual(self.m.write_journey_files(con), self.b("journey", "summary"))
        finally:
            con.close()
        self.assertTrue(os.path.isfile(self.b("journey", "summary", "index.json")))

    def test_main_summary_write_refuses_symlinked_summary(self):
        require_symlinks(self)
        self.db().close()
        day = datetime.datetime.now(self.m.CT).date().isoformat()
        os.makedirs(self.b("raw", "blizzard-api", day))
        self.write(self.p("auth.json"))
        os.symlink(self.p("auth.json"), self.b("raw", "blizzard-api", day, "summary.json"))
        self.assertRefused(*self.run_main(["--no-db"]))

    # --- database -------------------------------------------------------------------------------
    def test_main_refuses_denied_database_before_connect(self):
        require_symlinks(self)

        os.symlink(self.p(".codex", "waypoint.db"), self.m.DB)  # missing target inside a denied folder
        for argv in (["--no-db"], []):
            with self.subTest(argv=argv):
                self.assertRefused(*self.run_main(argv))
        self.assertEqual(os.listdir(self.p(".codex")), [])

    # --- prune_raw ------------------------------------------------------------------------------
    def test_prune_raw_refuses_denied_root_and_listed_entries(self):
        raw = self.b("raw", "blizzard-api")
        os.makedirs(os.path.join(raw, "2026-01-01")); self.write(os.path.join(raw, "2026-01-01", "keep.txt"))
        self.assertEqual(self.m.prune_raw(days=30, now=self.now), ["2026-01-01"])
        self.write(os.path.join(raw, "auth.json"))  # not a dated name, still checked
        self.assertDenied(self.m.prune_raw, 30, self.now)
        os.remove(os.path.join(raw, "auth.json"))
        os.makedirs(os.path.join(raw, "2026-01-02"))
        self.write(os.path.join(raw, "2026-01-02", "sub", "auth.json"))  # nested denied entry, ahead of the removal
        self.assertDenied(self.m.prune_raw, 30, self.now)
        self.assertTrue(os.path.isdir(os.path.join(raw, "2026-01-02")))

    def test_prune_raw_refuses_denied_root_symlink(self):
        require_symlinks(self)
        os.makedirs(self.p(".codex", "blizzard-api")); os.makedirs(self.b("raw"))
        os.symlink(self.p(".codex", "blizzard-api"), self.b("raw", "blizzard-api"))
        self.assertDenied(self.m.prune_raw, 30, self.now)

    # --- prune_gear_reports ---------------------------------------------------------------------
    def test_prune_gear_reports_refuses_listed_denied_entries_before_filters(self):
        gear = self.b("reports", "gear"); os.makedirs(gear)
        self.write(os.path.join(gear, "2026-10-23.json"))
        self.assertEqual(self.m.prune_gear_reports(days=30, now=self.now), ["2026-10-23.json"])
        self.write(os.path.join(gear, "auth.json"))  # not a report name, still checked
        self.assertDenied(self.m.prune_gear_reports, 30, self.now)
        os.remove(os.path.join(gear, "auth.json"))
        require_symlinks(self)
        self.write(self.p(".codex", "r.json"))
        os.symlink(self.p(".codex", "r.json"), os.path.join(gear, "2026-10-01.json"))  # skipped as a symlink before
        self.assertDenied(self.m.prune_gear_reports, 30, self.now)

    def test_prune_gear_reports_reraise_denial_from_read(self):
        gear = self.b("reports", "gear"); os.makedirs(gear)
        self.write(os.path.join(gear, "2026-10-23.json"))
        boom = gfs.CredentialPathDenied("gear report", "a path component equals auth.json")
        with mock.patch.object(gfs, "open", side_effect=boom):
            self.assertDenied(self.m.prune_gear_reports, 30, self.now)
        self.assertTrue(os.path.isfile(os.path.join(gear, "2026-10-23.json")))

    # --- strip_guildmate_raw --------------------------------------------------------------------
    def guildmate_raw(self):
        con = self.db(guildmate=True)
        d = self.b("raw", "blizzard-api", "2026-11-23", "testg-guildmate")
        for fn in ("profile.json", "professions.json", "equipment.json"):
            self.write(os.path.join(d, fn))
        return con, d

    def test_strip_guildmate_raw_refuses_denied_entries_at_every_level(self):
        con, d = self.guildmate_raw()
        try:
            self.m.strip_guildmate_raw(con)
            self.assertEqual(sorted(os.listdir(d)), ["professions.json", "profile.json"])
            root = self.b("raw", "blizzard-api")
            for where in (root, os.path.dirname(d), d):
                with self.subTest(where=os.path.basename(where)):
                    self.write(os.path.join(where, "auth.json"))
                    self.assertDenied(self.m.strip_guildmate_raw, con)
                    os.remove(os.path.join(where, "auth.json"))
            self.write(os.path.join(os.path.dirname(d), "summary.json"), {"characters": {}})
            require_symlinks(self)
            os.remove(os.path.join(os.path.dirname(d), "summary.json"))
            self.write(self.p(".codex", "summary.json"), {"characters": {}})
            os.symlink(self.p(".codex", "summary.json"), os.path.join(os.path.dirname(d), "summary.json"))
            self.assertDenied(self.m.strip_guildmate_raw, con)
        finally:
            con.close()

    def test_strip_guildmate_raw_reraises_denial_from_summary_read(self):
        con, d = self.guildmate_raw()
        try:
            self.write(os.path.join(os.path.dirname(d), "summary.json"), {"characters": {}})
            boom = gfs.CredentialPathDenied("summary", "a path component equals auth.json")
            with mock.patch.object(gfs, "open", side_effect=boom):
                self.assertDenied(self.m.strip_guildmate_raw, con)
        finally:
            con.close()

    # --- guild slug -----------------------------------------------------------------------------
    def test_guild_slug_reraises_denial(self):
        boom = gfs.CredentialPathDenied("guild slug", "a path component equals auth.json")
        with mock.patch.dict(os.environ, {"WAYPOINT_GUILD_SLUG": ""}), mock.patch.object(gfs, "open", side_effect=boom):
            self.assertDenied(self.m.guild_slug)

    # --- export companion -----------------------------------------------------------------------
    def test_export_companion_refuses_script_symlink_into_denied_place_before_probe(self):
        require_symlinks(self)
        con = self.db()
        pkg = self.p("pkg"); os.makedirs(os.path.join(pkg, "scripts"))
        self.write(self.p(".codex", "export_companion.py"), "")
        os.symlink(self.p(".codex", "export_companion.py"), os.path.join(pkg, "scripts", "export_companion.py"))
        probed, real = [], os.path.isfile
        def spy(path):
            probed.append(path); return real(path)
        try:
            with mock.patch.object(self.m, "__file__", os.path.join(pkg, "scripts", "blizzard_pull.py")), \
                    mock.patch.object(self.m.os.path, "isfile", spy):
                self.assertDenied(self.m._export_companion, con)
            self.assertEqual(probed, [])
        finally:
            con.close()

    def test_main_reraises_denial_from_companion_export(self):
        self.db().close()
        boom = gfs.CredentialPathDenied("--out", "a path component equals auth.json")
        with mock.patch.object(self.m, "_export_companion", side_effect=boom):
            self.assertRefused(*self.run_main([]))

    # --- roster ---------------------------------------------------------------------------------
    def test_load_roster_checks_path_deny_before_check_input_path(self):
        for path in self.denied_paths() + [""]:
            with self.subTest(path=os.path.basename(path)):
                old = os.getcwd()
                try:
                    if path == "":
                        os.chdir(self.p(".codex"))
                    with mock.patch.object(tracked_items, "load_owner") as owner:
                        self.assertDenied(self.m.load_roster, path)
                        owner.assert_not_called()
                finally:
                    os.chdir(old)

    # --- CLI ------------------------------------------------------------------------------------
    def test_cli_happy_path_still_writes_summary(self):
        self.db().close()
        code, out, err = self.run_main(["--no-db", "--date", "2026-11-23"])
        self.assertEqual((code, err), (None, ""), (code, out, err))
        self.assertTrue(os.path.isfile(self.b("raw", "blizzard-api", "2026-11-23", "summary.json")))

    def test_cli_refusal_for_denied_tracked_characters(self):
        self.db().close()
        self.write(self.p(".codex", "x.json")); self.write(self.p("auth.json"))
        for path in self.denied_paths():
            for form in ([f"--tracked-characters={path}"], ["--tracked-characters", path]):
                with self.subTest(form=form[0][:22], path=os.path.basename(path)):
                    self.assertRefused(*self.run_main(["--no-db"] + form))
        self.assertFalse(os.path.exists(self.b("raw")))

    def test_cli_refusal_for_empty_tracked_characters_in_denied_cwd(self):
        self.db().close()
        for form in (["--tracked-characters="], ["--tracked-characters", ""]):
            with self.subTest(form=form):
                self.assertRefused(*self.run_main(["--no-db"] + form, cwd=self.p(".codex")))

    def test_cli_no_local_roster_denied_paths_are_one_stderr_line(self):
        """Child process, default roster = committed one (no local roster file): a denied --tracked-characters, a denied
        listed entry under raw/ or reports/gear, still exits 2 with the one refusal line (no placeholder warning)."""
        env = dict(os.environ, PYTHONPATH=ROOT, WAYPOINT_GUILD_SLUG="")
        env.pop("BLIZZARD_CLIENT_ID", None); env.pop("BLIZZARD_CLIENT_SECRET", None)
        cases = {"roster": None, "roster empty": None, "raw entry": ("raw", "blizzard-api"), "gear entry": ("reports", "gear")}
        for label in cases:
            with self.subTest(case=label):
                argv = [sys.executable, "-B", SCRIPT, "--no-db", "--date", "2026-11-23"]
                if label == "roster":
                    argv += ["--tracked-characters", self.p(".codex", "missing.json")]
                elif label == "roster empty":
                    argv += ["--tracked-characters="]
                else:
                    self.write(self.b(*cases[label], "auth.json"))
                cwd = self.p(".codex") if label == "roster empty" else self.tmp
                done = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=60)
                self.assertEqual((done.returncode, done.stdout), (2, ""), (done.stdout, done.stderr))
                self.assertRefused(done.returncode, done.stdout, done.stderr)
                for parts in (("raw", "blizzard-api"), ("reports", "gear")):
                    f = self.b(*parts, "auth.json")
                    if os.path.lexists(f):
                        os.remove(f)


def _sym():
    try:
        d = tempfile.mkdtemp()
        os.symlink(d, os.path.join(d, "l"))
        return True
    except (OSError, NotImplementedError, AttributeError):
        return False
    finally:
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
