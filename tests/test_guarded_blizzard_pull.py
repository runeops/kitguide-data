"""blizzard_pull reaches paths only through waypoint.guarded_fs: a credential path is refused before it is opened, listed,
checked, connected, removed or written (CredentialPathDenied, even for a denied path that does not exist; the CLI exits 2
with one stderr line carrying neither the path nor its parent folder). Synthetic temp folders only; no network, no secrets."""
import contextlib, datetime, inspect, io, json, os, sqlite3, subprocess, sys, tempfile, unittest
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
import test_blizzard_pull as tbp  # noqa: E402  (load, fake_get)
import test_tracked_characters_hygiene as hyg  # noqa: E402
from waypoint import guarded_fs as gfs, tracked_items  # noqa: E402
from _symlinks import require_symlinks  # noqa: E402
setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the fixture roster's owner
SCRIPT = os.path.join(ROOT, "scripts", "blizzard_pull.py")
BOOM = gfs.CredentialPathDenied("x", "a path component equals auth.json")
class GuardedBlizzardPull(unittest.TestCase):
    def setUp(self):
        self.m = tbp.load()
        self.now = datetime.datetime(2026, 11, 23, 12, 0, tzinfo=self.m.CT)
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.base = self.p("base"); os.makedirs(self.base)
        self.m.BASE, self.m.DB = self.base, self.b("waypoint.db")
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
        return con
        self.m.ensure_schema(con); con.commit(); return con
    def denied_paths(self):  # existing and missing files in denied folders, and a denied file name
        return [self.p(".codex", "x.json"), self.p("auth.json"), self.p(".codex", "missing.json"),
                self.p("private-secret-folder", "missing.json")]
    def assertDenied(self, fn, *args, **kw):
        with self.assertRaises(gfs.CredentialPathDenied) as cm:
            fn(*args, **kw)
        for part in (self.tmp, os.path.basename(self.tmp), "private-secret-folder"):
            self.assertNotIn(part, str(cm.exception))
    def run_main(self, argv, cwd=None):
        out, err, old, code = io.StringIO(), io.StringIO(), os.getcwd(), None
        try:
            if cwd: os.chdir(cwd)
            with mock.patch.object(self.m, "_token"), mock.patch.object(self.m, "get", side_effect=tbp.fake_get), \
                    mock.patch.object(sys, "argv", ["blizzard_pull.py"] + argv), \
                    mock.patch.dict(os.environ, {"WAYPOINT_GUILD_SLUG": ""}), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try: code = self.m.main()
                except SystemExit as e: code = e.code
        finally:
            os.chdir(old)
        return code, out.getvalue(), err.getvalue()
    def assertRefused(self, code, out, text):
        self.assertEqual((code, len(text.splitlines())), (2, 1), (code, out, text))
        self.assertIn("CREDENTIAL_PATH_DENIED", text)
        for bad in ("WARNING", "path part", "Traceback", self.tmp, os.path.basename(self.tmp), "private-secret-folder"):
            self.assertNotIn(bad, text)
    def test_module_uses_no_raw_fs_imports_and_loads_export_companion(self):
        src = inspect.getsource(self.m)
        for word in ("shutil", "importlib", "pathlib"):
            self.assertNotIn(word, src)
        con = self.db(); self.m._export_companion(con); con.close()
        self.assertTrue(os.path.isfile(self.b("companion", "latest.json")))
    def test_writes_refuse_denied_folders_existing_missing_and_symlinked(self):
        for d in (self.p(".codex"), self.p(".codex", "missing"), self.p("private-secret-folder", "missing")):
            with self.subTest(d=os.path.basename(d)):
                self.assertDenied(self.m.save, d, "slug", "profile", {})
                self.assertFalse(os.path.lexists(os.path.join(d, "slug")))
        self.m.save(self.b("raw", "x"), "slug", "a/b", {"k": 1})
        self.assertTrue(os.path.isfile(self.b("raw", "x", "slug", "a_b.json")))
        require_symlinks(self)
        os.makedirs(self.b("out")); os.symlink(self.p(".codex"), self.b("out", "slug"))
        self.assertDenied(self.m.save, self.b("out"), "slug", "profile", {})
        os.symlink(self.p(".codex"), self.b("journey"))
        con = self.db(); self.assertDenied(self.m.write_journey_files, con); con.close()
        self.assertEqual(os.listdir(self.p(".codex")), [])
        os.remove(self.b("journey"))
        con = sqlite3.connect(self.m.DB); self.m.write_journey_files(con); con.close()
        self.assertTrue(os.path.isfile(self.b("journey", "summary", "index.json")))
    def test_main_refuses_symlinked_summary_and_database(self):
        require_symlinks(self)
        self.db().close()
        day = datetime.datetime.now(self.m.CT).date().isoformat()
        os.makedirs(self.b("raw", "blizzard-api", day)); self.write(self.p("auth.json"))
        link = self.b("raw", "blizzard-api", day, "summary.json")
        os.symlink(self.p("auth.json"), link)
        self.assertRefused(*self.run_main(["--no-db"]))
        os.remove(link); os.remove(self.m.DB)
        os.symlink(self.p(".codex", "waypoint.db"), self.m.DB)  # missing target inside a denied folder
        for argv in (["--no-db"], []):
            with self.subTest(argv=argv):
                self.assertRefused(*self.run_main(argv))
        self.assertEqual(os.listdir(self.p(".codex")), [])
    def test_prune_raw_refuses_denied_root_and_listed_entries(self):
        raw = self.b("raw", "blizzard-api")
        os.makedirs(os.path.join(raw, "2026-01-01")); self.write(os.path.join(raw, "2026-01-01", "keep.txt"))
        self.assertEqual(self.m.prune_raw(days=30, now=self.now), ["2026-01-01"])
        self.write(os.path.join(raw, "auth.json"))  # not a dated name, still checked
        self.assertDenied(self.m.prune_raw, 30, self.now)
        os.remove(os.path.join(raw, "auth.json"))
        os.makedirs(os.path.join(raw, "2026-01-02")); self.write(os.path.join(raw, "2026-01-02", "sub", "auth.json"))
        self.assertDenied(self.m.prune_raw, 30, self.now)  # nested denied entry, ahead of the removal
        self.assertTrue(os.path.isdir(os.path.join(raw, "2026-01-02")))
        require_symlinks(self)
        os.symlink(self.p(".codex"), os.path.join(raw, "2026-01-03"))  # dated symlink into a denied folder
        self.assertDenied(self.m.prune_raw, 30, self.now)
    def test_prune_gear_reports_refuses_listed_denied_entries_and_reraises(self):
        gear = self.b("reports", "gear"); os.makedirs(gear)
        self.write(os.path.join(gear, "2026-10-23.json"))
        self.assertEqual(self.m.prune_gear_reports(days=30, now=self.now), ["2026-10-23.json"])
        self.write(os.path.join(gear, "auth.json"))  # not a report name, still checked
        self.assertDenied(self.m.prune_gear_reports, 30, self.now)
        os.remove(os.path.join(gear, "auth.json")); self.write(os.path.join(gear, "2026-10-23.json"))
        with mock.patch.object(gfs, "open", side_effect=BOOM):
            self.assertDenied(self.m.prune_gear_reports, 30, self.now)
        self.assertTrue(os.path.isfile(os.path.join(gear, "2026-10-23.json")))
        require_symlinks(self)
        self.write(self.p(".codex", "r.json"))
        os.symlink(self.p(".codex", "r.json"), os.path.join(gear, "2026-10-01.json"))  # skipped as a symlink before
        self.assertDenied(self.m.prune_gear_reports, 30, self.now)
    def test_strip_guildmate_raw_refuses_denied_entries_at_every_level_and_reraises(self):
        con = self.db(guildmate=True)
        d = self.b("raw", "blizzard-api", "2026-11-23", "testg-guildmate")
        for fn in ("profile.json", "professions.json", "equipment.json"):
            self.write(os.path.join(d, fn))
        date_dir = os.path.dirname(d)
        try:
            self.m.strip_guildmate_raw(con)
            self.assertEqual(sorted(os.listdir(d)), ["professions.json", "profile.json"])
            for where in (self.b("raw", "blizzard-api"), date_dir, d):
                with self.subTest(where=os.path.basename(where)):
                    self.write(os.path.join(where, "auth.json"))
                    self.assertDenied(self.m.strip_guildmate_raw, con)
                    os.remove(os.path.join(where, "auth.json"))
            self.write(os.path.join(date_dir, "summary.json"), {"characters": {}})
            with mock.patch.object(gfs, "open", side_effect=BOOM):
                self.assertDenied(self.m.strip_guildmate_raw, con)
            require_symlinks(self)
            os.remove(os.path.join(date_dir, "summary.json"))
            self.write(self.p(".codex", "summary.json"), {"characters": {}})
            os.symlink(self.p(".codex", "summary.json"), os.path.join(date_dir, "summary.json"))
            self.assertDenied(self.m.strip_guildmate_raw, con)
        finally:
            con.close()
    def test_guild_slug_reraises_denial(self):
        with mock.patch.dict(os.environ, {"WAYPOINT_GUILD_SLUG": ""}), mock.patch.object(gfs, "open", side_effect=BOOM):
            self.assertDenied(self.m.guild_slug)
    def test_export_companion_refuses_script_symlink_before_probe_and_main_reraises(self):
        self.db().close()
        with mock.patch.object(self.m, "_export_companion", side_effect=BOOM):
            self.assertRefused(*self.run_main([]))
        require_symlinks(self)
        con = sqlite3.connect(self.m.DB)
        pkg = self.p("pkg", "scripts"); os.makedirs(pkg)
        self.write(self.p(".codex", "export_companion.py"), "")
        os.symlink(self.p(".codex", "export_companion.py"), os.path.join(pkg, "export_companion.py"))
        probed, real = [], os.path.isfile
        def spy(path):
            probed.append(path); return real(path)
        with mock.patch.object(self.m, "__file__", os.path.join(pkg, "blizzard_pull.py")), \
                mock.patch.object(self.m.os.path, "isfile", spy):
            self.assertDenied(self.m._export_companion, con)
        self.assertEqual(probed, []); con.close()
    def test_load_roster_checks_path_deny_before_check_input_path(self):
        for path in self.denied_paths() + [""]:
            with self.subTest(path=os.path.basename(path)):
                old = os.getcwd()
                try:
                    if path == "": os.chdir(self.p(".codex"))
                    with mock.patch.object(tracked_items, "load_owner") as owner:
                        self.assertDenied(self.m.load_roster, path); owner.assert_not_called()
                finally: os.chdir(old)
    def test_cli_refusals_and_happy_path(self):
        self.db().close()
        code, out, err = self.run_main(["--no-db", "--date", "2026-11-23"])
        self.assertEqual((code, err), (None, ""), (code, out, err))
        self.assertTrue(os.path.isfile(self.b("raw", "blizzard-api", "2026-11-23", "summary.json")))
        self.write(self.p(".codex", "x.json")); self.write(self.p("auth.json"))
        for path in self.denied_paths():
            for form in ([f"--tracked-characters={path}"], ["--tracked-characters", path]):
                with self.subTest(form=form[0][:22], path=os.path.basename(path)):
                    self.assertRefused(*self.run_main(["--no-db"] + form))
        for form in (["--tracked-characters="], ["--tracked-characters", ""]):  # "" is the working directory
            with self.subTest(form=form):
                self.assertRefused(*self.run_main(["--no-db"] + form, cwd=self.p(".codex")))
    def test_no_local_roster_denied_paths_are_one_stderr_line(self):
        """No local roster (child process: committed roster): denied --tracked-characters, also "", and denied entries
        under raw/blizzard-api or reports/gear exit 2 with the one refusal line (no placeholder warning)."""
        env = dict(os.environ, PYTHONPATH=ROOT, WAYPOINT_GUILD_SLUG="")
        env.pop("BLIZZARD_CLIENT_ID", None); env.pop("BLIZZARD_CLIENT_SECRET", None)
        for label in ("roster", "roster empty"):
            with self.subTest(case=label):
                argv = [sys.executable, "-B", SCRIPT, "--no-db", "--date", "2026-11-23"] + (
                    ["--tracked-characters", self.p(".codex", "missing.json")] if label == "roster" else ["--tracked-characters="])
                done = subprocess.run(argv, cwd=self.p(".codex") if label == "roster empty" else self.tmp, env=env,
                                      capture_output=True, text=True, timeout=60)
                self.assertRefused(done.returncode, done.stdout, done.stderr)
        missing = self.p("no-local", "tracked_characters.local.json")
        for parts in (("raw", "blizzard-api"), ("reports", "gear")):
            with self.subTest(parts=parts), mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", missing):
                self.write(self.b(*parts, "auth.json"))
                self.assertRefused(*self.run_main(["--no-db", "--date", "2026-11-23"]))
                os.remove(self.b(*parts, "auth.json"))
    def test_writes_refuse_existing_and_missing_denied_journey_and_summary_folders(self):
        con = self.db()
        for base in (self.p(".codex"), self.p(".codex", "missing"), self.p("private-secret-folder", "missing")):
            with self.subTest(base=base.replace(self.tmp, "")):
                self.m.BASE = base
                self.assertDenied(self.m.write_journey_files, con)
                self.assertRefused(*self.run_main(["--no-db", "--date", "2026-11-23"]))
                self.assertFalse(os.path.lexists(os.path.join(base, "journey")))
                self.assertFalse(os.path.lexists(os.path.join(base, "raw")))
        con.close()
    def test_default_local_roster_symlink_into_denied_place_exits_2(self):
        require_symlinks(self)
        self.db().close()
        local = self.p("local", "tracked_characters.local.json"); os.makedirs(os.path.dirname(local))
        os.symlink(self.p(".codex", "roster.json"), local)  # missing target inside a denied folder
        with mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", local):
            self.assertRefused(*self.run_main(["--no-db", "--date", "2026-11-23"]))
        with mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", local):
            self.assertDenied(self.m.load_roster, None)
    def test_no_local_roster_denied_database_sidecars_and_later_config_reads_are_one_stderr_line(self):
        require_symlinks(self)
        self.db().close()
        missing = self.p("no-local", "tracked_characters.local.json")
        cases = [self.m.DB + side for side in ("-wal", "-shm", "-journal")] + [
            self.b("config", "guild.local.json"), self.b("config", "legacy_points.json")]
        for link in cases:
            with self.subTest(link=os.path.basename(link)), \
                    mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", missing), \
                    mock.patch.object(self.m.legacy_points, "DEFAULT_PATH", self.b("config", "legacy_points.json")):
                os.makedirs(os.path.dirname(link), exist_ok=True)
                os.symlink(self.p(".codex", "target"), link)  # missing target inside a denied folder
                self.assertRefused(*self.run_main(["--no-db", "--date", "2026-11-23"]))
                os.remove(link)

    def test_linked_database_denied_target_sidecars_and_symlinked_raw_dirs_are_one_stderr_line(self):
        require_symlinks(self)
        missing = self.p("no-local", "tracked_characters.local.json")
        target = self.p("store", "real.db"); self.write(target, "")
        for side in ("-wal", "-shm", "-journal"):
            with self.subTest(side=side), mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", missing):
                self.db().close(); os.remove(self.m.DB)
                os.symlink(target, self.m.DB)  # waypoint.db -> allowed database
                os.symlink(self.p(".codex", "side"), target + side)  # its side file beside the target -> denied folder
                self.assertRefused(*self.run_main(["--date", "2026-11-23"]))
                os.remove(self.m.DB); os.remove(target + side)
        self.db().close()
        ok = self.p("okdir"); self.write(os.path.join(ok, "auth.json"))
        loop = self.b("raw", "blizzard-api", "2026-11-02"); os.makedirs(loop)
        os.symlink(loop, os.path.join(loop, "loop"))  # a cycle must not hang the scan
        for argv in (["--no-db", "--date", "2026-11-23"], ["--date", "2026-11-23"]):
            for link in ("2026-11-01", "2026-11-23"):
                path = self.b("raw", "blizzard-api", link)
                with self.subTest(argv=argv, link=link), mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", missing):
                    os.symlink(ok, path)  # dated raw folder -> allowed folder holding auth.json
                    self.assertRefused(*self.run_main(argv))
                    self.assertEqual(sorted(os.listdir(ok)), ["auth.json"])  # nothing written through the link
                    os.remove(path)


if __name__ == "__main__":
    unittest.main()
