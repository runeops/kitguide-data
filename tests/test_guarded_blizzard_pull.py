"""blizzard_pull reaches paths only through waypoint.guarded_fs: a credential path is refused before it is opened, listed,
checked, connected, removed or written (CredentialPathDenied, even for a denied path that does not exist; the CLI exits 2
with one stderr line carrying neither the path nor its parent folder). Synthetic temp folders only; no network, no secrets."""
import contextlib, datetime, gc, inspect, io, json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
import test_blizzard_pull as tbp  # noqa: E402  (load, fake_get)
import test_tracked_characters_hygiene as hyg  # noqa: E402
from waypoint import guarded_fs as gfs, legacy_points, path_deny, tracked_items  # noqa: E402
import _symlinks  # noqa: E402  (can_symlink patched in the A6 no-symlink check)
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
        self.m.ensure_schema(con); con.commit(); return con
    def denied_paths(self):
        return [self.p(".codex", "x.json"), self.p("auth.json"), self.p(".codex", "missing.json"),
                self.p("private-secret-folder", "missing.json")]
    def assertDenied(self, fn, *args, **kw):
        with self.assertRaises(gfs.CredentialPathDenied) as cm:
            fn(*args, **kw)
        for part in (self.tmp, os.path.basename(self.tmp), "private-secret-folder"):
            self.assertNotIn(part, str(cm.exception))
    def run_main(self, argv, cwd=None, token_side_effect=None):
        out, err, old, code = io.StringIO(), io.StringIO(), os.getcwd(), None
        try:
            if cwd: os.chdir(cwd)
            with mock.patch.object(self.m, "_token", side_effect=token_side_effect) as tok, \
                    mock.patch.object(self.m, "get", side_effect=tbp.fake_get), \
                    mock.patch.object(sys, "argv", ["blizzard_pull.py"] + argv), \
                    mock.patch.dict(os.environ, {"WAYPOINT_GUILD_SLUG": ""}), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try: code = self.m.main()
                except SystemExit as e: code = e.code
        finally:
            os.chdir(old)
        return code, out.getvalue(), err.getvalue(), tok
    def assertRefused(self, code, out, text, *_):
        self.assertEqual((code, len(text.splitlines())), (2, 1), (code, out, text))
        self.assertIn("CREDENTIAL_PATH_DENIED", text)
        for bad in ("WARNING", "path part", "Traceback", self.tmp, os.path.basename(self.tmp), "private-secret-folder"):
            self.assertNotIn(bad, text)
    def test_a1_sweep_full_db_run_every_check_denial_is_one_stderr_line(self):
        missing = self.p("no-local", "tracked_characters.local.json")
        real_check = path_deny.check_path
        seen, k = set(), 1
        while True:
            if os.path.isdir(self.base): shutil.rmtree(self.base)
            os.makedirs(self.base)
            self.db(guildmate=True).close()
            self.m.LEGACY_TABLE = None; tracked_items._warned.clear()
            self.write(self.b("config", "guild.local.json"), {"slug": "test-guild"})
            self.write(self.b("raw", "blizzard-api", "2026-01-01", "old.json"))
            self.write(self.b("reports", "gear", "2026-01-01.json"))
            n = [0]
            def spy(path, *a, **kw):
                n[0] += 1
                if n[0] == k:
                    what = kw.get("what") or (a[0] if a else "path")
                    seen.add(what)
                    err_cls = kw.get("error") or gfs.CredentialPathDenied
                    raise err_cls(what, "a path component equals auth.json")
                return real_check(path, *a, **kw)
            with mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", missing), \
                    mock.patch.object(path_deny, "check_path", side_effect=spy), \
                    mock.patch.object(gfs, "check_path", side_effect=spy):
                code, out, err, _ = self.run_main(["--date", "2026-11-23"])
            if n[0] < k:
                self.assertIsNone(code, (out, err))
                self.assertIn("WARNING", err)
                break
            self.assertRefused(code, out, err)
            gc.collect(); k += 1
        for expected in ("database", "raw output", "journey summary", "raw folder", "gear report",
                         "--out", "tracked characters config", "legacy points allowlist", "guild slug"):
            self.assertIn(expected, seen, f"missing {expected!r} in {sorted(seen)}")
    def test_a2_companion_tmp_symlink_into_denied_folder_exits_2(self):
        require_symlinks(self)
        self.db().close(); tracked_items._warned.clear()
        missing = self.p("no-local", "tracked_characters.local.json")
        os.makedirs(self.b("companion"))
        os.symlink(self.p(".codex", "out.tmp"), self.b("companion", "latest.json.tmp"))
        with mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", missing):
            self.assertRefused(*self.run_main(["--date", "2026-11-23"]))
        self.assertEqual(os.listdir(self.p(".codex")), [])
        con = sqlite3.connect(self.m.DB)
        try: self.assertEqual(con.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0], 0)  # late refusal: rows uncommitted
        finally: con.close()
    def test_a3_review_1_and_2_symlinks_and_sidecars_exit_2(self):
        require_symlinks(self)
        self.db().close()
        local = self.p("local", "tracked_characters.local.json"); os.makedirs(os.path.dirname(local))
        os.symlink(self.p(".codex", "roster.json"), local)
        with mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", local):
            self.assertRefused(*self.run_main(["--no-db", "--date", "2026-11-23"]))
            self.assertDenied(self.m.load_roster, None)
        missing = self.p("no-local", "tracked_characters.local.json")
        cases = [self.m.DB + s for s in ("-wal", "-shm", "-journal")] + [
            self.b("config", "guild.local.json"), self.b("config", "legacy_points.json")]
        for link in cases:
            is_lp = os.path.basename(link) == "legacy_points.json"
            lp_patch = mock.patch.object(self.m.legacy_points, "DEFAULT_PATH", link) if is_lp else contextlib.nullcontext()
            with self.subTest(link=os.path.basename(link)), \
                    mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", missing), lp_patch:
                self.m.LEGACY_TABLE = None; tracked_items._warned.clear()
                os.makedirs(os.path.dirname(link), exist_ok=True)
                os.symlink(self.p(".codex", "target"), link)
                try: self.assertRefused(*self.run_main(["--no-db", "--date", "2026-11-23"]))
                finally: os.remove(link)
        target = self.p("store", "real.db"); self.write(target, "")
        for side in ("-wal", "-shm", "-journal"):
            with self.subTest(linked_side=side), mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", missing):
                tracked_items._warned.clear()
                os.remove(self.m.DB); os.symlink(target, self.m.DB)
                os.symlink(self.p(".codex", "side"), target + side)
                try: self.assertRefused(*self.run_main(["--date", "2026-11-23"]))
                finally: os.remove(self.m.DB); os.remove(target + side); self.db().close()
        ok = self.p("okdir"); self.write(os.path.join(ok, "auth.json"))
        link = self.b("raw", "blizzard-api", "2026-11-01"); os.makedirs(os.path.dirname(link), exist_ok=True)
        os.symlink(ok, link)
        with mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", missing):
            tracked_items._warned.clear()
            self.assertRefused(*self.run_main(["--date", "2026-11-23"]))
        self.assertEqual(sorted(os.listdir(ok)), ["auth.json"])
    def test_a4_no_refusal_stderr_preserved_and_non_denial_errors_propagate(self):
        self.db().close(); gc.collect()
        code, out, err, _ = self.run_main(["--no-db", "--date", "2026-11-23"])
        self.assertEqual((code, err), (None, ""), (code, out, err))
        self.assertTrue(os.path.isfile(self.b("raw", "blizzard-api", "2026-11-23", "summary.json")))
        missing = self.p("no-local", "tracked_characters.local.json")
        with mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", missing):
            tracked_items._warned.clear()
            code, _, err, _ = self.run_main(["--no-db", "--date", "2026-11-23"])
            self.assertIsNone(code); self.assertEqual(err.count("WARNING"), 1, err)
            tracked_items._warned.clear()
            code, _, err, _ = self.run_main(["--no-db", "--date", "2026-11-23"], token_side_effect=SystemExit("no creds"))
            self.assertEqual(code, "no creds"); self.assertEqual(err.count("WARNING"), 1, err)
            tracked_items._warned.clear()
            out2, err2 = io.StringIO(), io.StringIO()
            with mock.patch.object(self.m, "_token", side_effect=RuntimeError("boom")), \
                    mock.patch.object(sys, "argv", ["blizzard_pull.py", "--no-db", "--date", "2026-11-23"]), \
                    contextlib.redirect_stdout(out2), contextlib.redirect_stderr(err2):
                with self.assertRaisesRegex(RuntimeError, "boom"):
                    self.m.main()
            self.assertEqual(err2.getvalue().count("WARNING"), 1, err2.getvalue())
    def test_a5_no_db_ignores_raw_and_gear_while_db_run_refuses(self):
        self.db().close()
        missing = self.p("no-local", "tracked_characters.local.json")
        for parts in (("raw", "blizzard-api"), ("reports", "gear")):
            bad = self.write(self.b(*parts, "auth.json"), "secret")
            with self.subTest(parts=parts), mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", missing):
                tracked_items._warned.clear()
                code, _, err, _ = self.run_main(["--no-db", "--date", "2026-11-23"])
                self.assertIsNone(code, err)
                tracked_items._warned.clear()
                self.assertRefused(*self.run_main(["--date", "2026-11-23"]))
                with open(bad, encoding="utf-8") as fh:
                    self.assertEqual(fh.read(), "secret")
            os.remove(bad)
    def test_a6_direct_writes_scans_guild_slug_and_export_script_refuse_before_probe(self):
        for d in (self.p(".codex"), self.p(".codex", "missing"), self.p("private-secret-folder", "missing")):
            self.assertDenied(self.m.save, d, "slug", "profile", {})
            self.assertFalse(os.path.lexists(os.path.join(d, "slug")))
        self.m.save(self.b("raw", "x"), "slug", "a/b", {"k": 1})
        self.assertTrue(os.path.isfile(self.b("raw", "x", "slug", "a_b.json")))
        con = self.db(guildmate=True)
        for base in (self.p(".codex"), self.p(".codex", "missing"), self.p("private-secret-folder", "missing")):
            self.m.BASE = base
            self.assertDenied(self.m.write_journey_files, con)
            self.assertRefused(*self.run_main(["--no-db", "--date", "2026-11-23"]))
            self.assertFalse(os.path.lexists(os.path.join(base, "journey")))
            self.assertFalse(os.path.lexists(os.path.join(base, "raw")))
        self.m.BASE = self.base
        self.m.write_journey_files(con); self.assertTrue(os.path.isfile(self.b("journey", "summary", "index.json")))
        gear = self.b("reports", "gear"); os.makedirs(gear)
        self.write(os.path.join(gear, "2026-10-23.json"))
        self.assertEqual(self.m.prune_gear_reports(days=30, now=self.now), ["2026-10-23.json"])
        self.write(os.path.join(gear, "auth.json"))
        self.assertDenied(self.m.prune_gear_reports, 30, self.now)
        os.remove(os.path.join(gear, "auth.json")); self.write(os.path.join(gear, "2026-10-23.json"))
        with mock.patch.object(gfs, "open", side_effect=BOOM):
            self.assertDenied(self.m.prune_gear_reports, 30, self.now)
        d = self.b("raw", "blizzard-api", "2026-11-23", "testg-guildmate")
        for fn in ("profile.json", "professions.json", "equipment.json"): self.write(os.path.join(d, fn))
        date_dir = os.path.dirname(d)
        self.m.strip_guildmate_raw(con)
        self.assertEqual(sorted(os.listdir(d)), ["professions.json", "profile.json"])
        for where in (self.b("raw", "blizzard-api"), date_dir, d):
            self.write(os.path.join(where, "auth.json"))
            self.assertDenied(self.m.strip_guildmate_raw, con)
            os.remove(os.path.join(where, "auth.json"))
        self.write(os.path.join(date_dir, "summary.json"), {"characters": {}})
        with mock.patch.object(gfs, "open", side_effect=BOOM):
            self.assertDenied(self.m.strip_guildmate_raw, con)
        with mock.patch.dict(os.environ, {"WAYPOINT_GUILD_SLUG": ""}), mock.patch.object(gfs, "open", side_effect=BOOM):
            self.assertDenied(self.m.guild_slug)
        require_symlinks(self)
        os.makedirs(self.b("out")); os.symlink(self.p(".codex"), self.b("out", "slug"))
        self.assertDenied(self.m.save, self.b("out"), "slug", "profile", {})
        shutil.rmtree(self.b("journey")); os.symlink(self.p(".codex"), self.b("journey"))
        self.assertDenied(self.m.write_journey_files, con); self.assertEqual(os.listdir(self.p(".codex")), [])
        os.symlink(self.p("auth.json"), os.path.join(date_dir, "summary_link"))
        self.assertDenied(self.m.strip_guildmate_raw, con); os.remove(os.path.join(date_dir, "summary_link"))
        self.write(self.p(".codex", "r.json")); os.symlink(self.p(".codex", "r.json"), os.path.join(gear, "2026-10-01.json"))
        self.assertDenied(self.m.prune_gear_reports, 30, self.now)
        pkg = self.p("pkg", "scripts"); os.makedirs(pkg); self.write(self.p(".codex", "export_companion.py"), "")
        os.symlink(self.p(".codex", "export_companion.py"), os.path.join(pkg, "export_companion.py"))
        probed, real = [], os.path.isfile
        with mock.patch.object(self.m, "__file__", os.path.join(pkg, "blizzard_pull.py")), \
                mock.patch.object(self.m.os.path, "isfile", lambda p: (probed.append(p), real(p))[1]):
            self.assertDenied(self.m._export_companion, con)
        self.assertEqual(probed, []); con.close()
    def test_a6_final_summary_write_into_denied_folder_refuses_without_symlinks(self):
        for d in (self.p(".codex"), self.p(".codex", "missing"), self.p("private-secret-folder", "missing")):
            self.assertDenied(self.m._write_json, os.path.join(d, "summary.json"), {"characters": {}}, "raw output")
            self.assertFalse(os.path.lexists(os.path.join(d, "summary.json")))
        self.assertEqual((os.listdir(self.p(".codex")), os.listdir(self.p("private-secret-folder"))), ([], []))
    def test_a6_direct_checks_pass_without_symlinks_and_only_the_run_cases_skip(self):
        with mock.patch.object(_symlinks, "can_symlink", return_value=False):
            for name, skips in (("test_a6_final_summary_write_into_denied_folder_refuses_without_symlinks", []),
                                ("test_a6_final_summary_write_into_denied_folder_refuses_with_base_allowed",
                                 [_symlinks.SKIP_REASON])):
                result = unittest.TestResult(); type(self)(name).run(result)
                self.assertEqual((result.testsRun, [r for _, r in result.skipped], result.errors, result.failures),
                                 (1, skips, [], []), name)
    def test_a6_final_summary_write_into_denied_folder_refuses_with_base_allowed(self):
        require_symlinks(self)  # the run cases below all need a symlinked dated folder
        os.symlink(self.p("private-secret-folder"), self.p("plain-looking"), target_is_directory=True)
        outdir, ok = self.b("raw", "blizzard-api", "2026-11-23"), self.p("okdir")
        os.makedirs(ok)
        for name, target in (("allowed", ok), ("existing", self.p(".codex")), ("missing", self.p(".codex", "missing")),
                             ("symlinked", self.p("plain-looking"))):
            def swap(out, target=target):  # after the dated folder is made, before the summary write
                self.assertEqual(out, outdir); os.rmdir(out); os.symlink(target, out, target_is_directory=True)
                return {}
            with self.subTest(case=name), mock.patch.object(self.m, "legacy_ids", side_effect=swap) as hook, \
                    mock.patch.object(self.m, "_write_json", wraps=self.m._write_json) as writes:
                tracked_items._warned.clear()
                code, out, err, _ = self.run_main(["--no-db", "--date", "2026-11-23"])
                if name == "allowed":  # control: the same swap into an allowed folder completes the run
                    self.assertEqual((code, err, os.listdir(ok)), (None, "", ["summary.json"]), out)
                else:
                    self.assertRefused(code, out, err)
                hook.assert_called_once()
                self.assertEqual(writes.call_args.args[0], os.path.join(outdir, "summary.json"))
                self.assertEqual((os.listdir(self.p(".codex")), os.listdir(self.p("private-secret-folder"))), ([], []))
                os.remove(outdir)  # the link only (a directory link too on Windows)
    def test_a7_prune_raw_checks_whole_tree_before_removal_and_never_follows_symlinked_date(self):
        raw = self.b("raw", "blizzard-api")
        self.write(os.path.join(raw, "2026-01-01", "keep.txt"))
        self.assertEqual(self.m.prune_raw(days=30, now=self.now), ["2026-01-01"])
        self.write(os.path.join(raw, "2026-01-02", "a_first.json"))
        self.write(os.path.join(raw, "2026-01-02", "sub", "deep", "auth.json"))
        self.assertDenied(self.m.prune_raw, 30, self.now)
        self.assertTrue(os.path.isfile(os.path.join(raw, "2026-01-02", "a_first.json")))
        shutil.rmtree(os.path.join(raw, "2026-01-02"))
        require_symlinks(self)
        ok = self.p("allowed_old"); self.write(os.path.join(ok, "keep.txt"))
        os.symlink(ok, os.path.join(raw, "2026-01-03"))
        self.assertEqual(self.m.prune_raw(days=30, now=self.now), [])
        self.assertTrue(os.path.islink(os.path.join(raw, "2026-01-03")))
        self.assertTrue(os.path.isfile(os.path.join(ok, "keep.txt")))
        os.symlink(self.p(".codex"), os.path.join(raw, "2026-01-04"))
        self.assertDenied(self.m.prune_raw, 30, self.now)
    def test_a8_denied_tracked_characters_all_forms_and_child_process(self):
        self.db().close(); self.write(self.p(".codex", "x.json")); self.write(self.p("auth.json"))
        for path in self.denied_paths() + [""]:
            for form in ([f"--tracked-characters={path}"], ["--tracked-characters", path]):
                with self.subTest(form=form[0][:22], path=os.path.basename(path)), \
                        mock.patch.object(tracked_items, "load_owner") as owner:
                    code, out, err, tok = self.run_main(["--no-db"] + form, cwd=self.p(".codex") if path == "" else None)
                    self.assertRefused(code, out, err); tok.assert_not_called(); owner.assert_not_called()
        env = dict(os.environ, PYTHONPATH=ROOT, WAYPOINT_GUILD_SLUG="")
        env.pop("BLIZZARD_CLIENT_ID", None); env.pop("BLIZZARD_CLIENT_SECRET", None)
        for label in ("path", "empty"):
            argv = [sys.executable, "-B", SCRIPT, "--no-db", "--date", "2026-11-23"] + (
                ["--tracked-characters", self.p(".codex", "missing.json")] if label == "path" else ["--tracked-characters="])
            done = subprocess.run(argv, cwd=self.p(".codex") if label == "empty" else self.tmp, env=env,
                                  capture_output=True, text=True, timeout=60)
            self.assertRefused(done.returncode, done.stdout, done.stderr)
    def test_a9_legacy_points_load_denial_and_missing_file(self):
        self.assertDenied(legacy_points.load, self.p(".codex", "missing.json"))
        with self.assertRaises(legacy_points.LegacyPointsError):
            legacy_points.load(self.p("missing.json"))
    def test_a10_module_lint_and_export_companion_load(self):
        src = inspect.getsource(self.m)
        for word in ("shutil", "importlib", "pathlib", "_precheck"):
            self.assertNotIn(word, src)
        con = self.db(); self.m._export_companion(con); con.close()
        self.assertTrue(os.path.isfile(self.b("companion", "latest.json")))


if __name__ == "__main__":
    unittest.main()
