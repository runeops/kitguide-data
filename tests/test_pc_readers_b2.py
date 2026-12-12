"""KGD-rails-pc-readers-b2 (R3b2): waypoint.inventory reads only through waypoint.guarded_fs (Lead 2026-12-05
15:48 and 16:11 CT: no contract change). A denied SavedVariables folder or file, or a denied dated file in
latest()'s folder, is never opened, listed or statted by waypoint code (spied); main and pc_main exit 0 and, after
the output, write ONE stderr JSON line {"skipped": [{reason, rule, kind, scan}]}: the run's last write, its only
JSON line (base's DB WARNING stays its own line before it). The document is the one the run gives without that
child; a clean run is 286ab3d's bytes (BASE_*) with an empty stderr; a run that does not exit 0 prints no line.
A denied --out (also found only in write()), --input, --pc-json, --db or --tracked-characters exits 2 with one
stderr line, nothing written or connected to. No path or component name in any output or error. A --pc-json
`skipped` key is dropped; other unknown keys are still refused. Synthetic temp fixtures and DBs."""
import contextlib, hashlib, io, json, os, pathlib, shutil, sqlite3, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from waypoint import daily_snapshot as ds, inventory as inv, path_deny, schema_check, wayscribe  # noqa: E402
from waypoint import guarded_fs as gfs  # noqa: E402
from _symlinks import require_symlinks  # noqa: E402  (D-010: skip only where symlinks cannot be made)
from test_pc_readers_b import DENIED_TEXT, folded, spied  # noqa: E402  (R3b1's no-name and no-touch helpers)

FIX = os.path.join(HERE, "fixtures", "inventory")
DATE, MTIME = "2026-11-25", 1795503600
# sha256 of 286ab3d's output for the clean fixture below: main --no-db --stdout (= pc_main's), the --out file.
BASE_STDOUT = "b352ae41072a1db067024b1577a1c6c26450243881df216000258ef3da722c04"
BASE_FILE = "9ccbf63e5e553dfd642fdcaf9fe94971ab5fd1028912c7be444b46b5efd3ba2e"
MC, EUI = "Mastercraft.lua", "EllesmereUIBags_Alts.lua"
NAMES = ("acct-in", ".codex", "xTokenVault", "xSecretStash", "xTokenIn", "xSecretPc.json", "xTokenDb.db",
         "xSecretRoster.json", "E.lua", "M.lua", "outq9", "outlink", "inlink", "pclink.json", "dblink.db",
         "rosterlink", "pc-in.json", "w.db", "x.json")
NAME, WORD = "a path component equals a denied name", "a path component contains a denied word"
PREFIX, PC_PREFIX = "inventory: FAILED, nothing written: ", "waypoint-pc --inventory: FAILED: "


import test_tracked_characters_hygiene as hyg  # noqa: E402

setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the fixture roster's owner


def entry(kind, rule):
    return {"reason": "CREDENTIAL_PATH_DENIED", "rule": rule, "kind": kind, "scan": "inventory"}


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read(path):
    return pathlib.Path(path).read_text(encoding="utf-8")


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.inp = os.path.join(self.tmp, "acct-in")
        self.sv = os.path.join(self.inp, "SavedVariables")
        shutil.copytree(os.path.join(FIX, "SavedVariables"), self.sv)
        for name in (MC, EUI):
            os.utime(os.path.join(self.sv, name), (MTIME, MTIME))
        self.roster = os.path.join(self.tmp, "tracked_characters.json")
        shutil.copy(os.path.join(FIX, "tracked_characters.json"), self.roster)
        self.out, self.db = os.path.join(self.tmp, "outq9"), os.path.join(self.tmp, "w.db")

    def link(self, path, target, folder=False):
        require_symlinks(self)
        os.symlink(target, path, target_is_directory=folder)
        return path

    def run_main(self, *args, entry=inv.main, both=False):
        """-> (code, stdout, stderr, seen); both=True sends stderr to the stdout buffer (shows the order)."""
        out = io.StringIO()  # main gets --out and --db every time: no default or environment path is used
        err = out if both else io.StringIO()
        with spied() as seen, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = entry(list(args))
        return code, out.getvalue(), err.getvalue(), seen

    def inv_main(self, *extra, both=False, mode=("--no-db", "--stdout")):
        return self.run_main("--date", DATE, "--input", self.inp, "--tracked-characters", self.roster,
                             "--out", self.out, "--db", self.db, *mode, *extra, both=both)

    def pc(self, *extra, both=False):
        return self.run_main("--inventory", "--date", DATE, "--input", self.inp, "--tracked-characters",
                             self.roster, *extra, entry=inv.pc_main, both=both)

    def assert_no_names(self, text):
        for name in (self.tmp, os.path.basename(self.tmp)) + NAMES:
            self.assertNotIn(name, text)
        for name in DENIED_TEXT:  # a rule that states the denied name would state the component too
            self.assertNotIn(name, folded(text))

    def assert_untouched(self, seen, *denied):
        for path in seen:
            for d in denied:
                for p in (path, os.path.realpath(path)):
                    self.assertFalse(p == d or p.startswith(d + os.sep), f"waypoint touched {p!r}")


class ScanSkipped(Fixture):
    def line(self, err):
        self.assertEqual(len(err.splitlines()), 1, err)
        self.assertTrue(err.endswith("\n"))
        self.assert_no_names(err)
        return json.loads(err)

    def deny(self, *moves):
        """(child of SavedVariables or '', denied place): moved there, a clean run, then a link to it."""
        paths = []
        for child, place in moves:
            src, dst = os.path.join(self.sv, child) if child else self.sv, os.path.join(self.tmp, *place)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.rename(src, dst)
            paths += [src, dst]
        code, clean, err, _ = self.inv_main()
        self.assertEqual((code, err), (0, ""))
        for src, dst in zip(paths[::2], paths[1::2]):
            self.link(src, dst, folder=os.path.isdir(dst))
        return clean, paths

    def check(self, expected, *moves):
        clean, paths = self.deny(*moves)
        for run in (self.inv_main, self.pc):
            with self.subTest(run=run.__name__):
                code, out, err, seen = run()
                self.assertEqual((code, out), (0, clean), err)  # the document without the child, no `skipped`
                self.assertEqual(self.line(err), {"skipped": expected})
                self.assert_no_names(out)
                self.assert_untouched(seen, *paths)
                self.assertEqual(run(both=True)[1], out + err)  # the line comes after the document
        return clean, paths

    def test_clean_runs_are_unchanged_and_print_nothing_on_stderr(self):
        for run in (self.inv_main, self.pc):
            code, out, err, _ = run()
            self.assertEqual((code, err, sha(out)), (0, "", BASE_STDOUT))
        code, _, err, _ = self.inv_main(mode=("--no-db", "--out", self.out))
        self.assertEqual((code, err, sha(read(os.path.join(self.out, f"{DATE}.json")))), (0, "", BASE_FILE))
        os.remove(os.path.join(self.sv, EUI))  # a fixed name that is not there is absent, never skipped
        code, out, err, _ = self.inv_main()
        self.assertEqual((code, err, "no_crosscheck" in out), (0, "", True))

    def test_denied_crosscheck_file_is_skipped_and_never_touched(self):
        clean, paths = self.check([entry("file", NAME)], (EUI, (".codex", "E.lua")))
        self.assertIn("no_crosscheck", clean)
        code, _, err, seen = self.inv_main(mode=("--no-db", "--out", self.out))
        self.assertEqual((code, self.line(err)), (0, {"skipped": [entry("file", NAME)]}))
        text = read(os.path.join(self.out, f"{DATE}.json"))
        self.assertEqual(text, inv.dumps(json.loads(clean)))
        self.assert_no_names(text)
        self.assert_untouched(seen, *paths)

    def test_both_denied_files_are_skipped_in_scan_order(self):
        clean, _ = self.check([entry("file", WORD), entry("file", NAME)],
                              (MC, ("xTokenVault", "M.lua")), (EUI, (".codex", "E.lua")))
        self.assertEqual(json.loads(clean)["pc_status"], "no_data")

    def test_denied_saved_variables_folder_is_skipped_and_never_listed(self):
        clean, _ = self.check([entry("dir", WORD)], ("", ("xSecretStash", "SavedVariables")))
        self.assertEqual(json.loads(clean)["pc_status"], "no_data")

    def test_failed_run_prints_no_skipped_line(self):
        self.deny((EUI, (".codex", "E.lua")))
        code, _, err, _ = self.inv_main(mode=("--db", os.path.join(self.tmp, "nope.db"), "--out", self.out))
        self.assertEqual((code, err.count("\n"), err[:27]), (3, 1, "inventory: DB import failed"), err)

    def test_db_warning_is_its_own_line_and_the_skipped_line_comes_last(self):
        self.deny((EUI, (".codex", "E.lua")))
        mode, line = ("--db", self.db, "--out", self.out), {"skipped": [entry("file", NAME)]}
        with contextlib.closing(sqlite3.connect(self.db)) as con:  # a temp DB: Testa Shaman is the owner's
            con.executescript(read(os.path.join(ROOT, "db", "schema.sql")) + "INSERT INTO characters(name, "
                              "surname, owner) VALUES ('Testa', 'Shaman', 'Testowner');")
        code, out, err, _ = self.inv_main(mode=mode)
        self.assertEqual((code, self.line(err)), (0, line), out)  # rows imported, no DB warning: one line
        with contextlib.closing(sqlite3.connect(self.db)) as con:
            con.executescript("UPDATE snapshots SET gear_json = '[]';")  # insert-only: content now differs
        code, out, err, _ = self.inv_main(mode=mode)
        self.assertEqual((code, len(err.splitlines()), "written 0, already there 1" in out), (0, 2, True), err)
        warning, last = err.splitlines()
        self.assertEqual(warning, "inventory: WARNING: different content at an existing scan time, not updated "
                                  "(insert-only): Testa Shaman")  # base's text: character names only
        self.assertRaises(ValueError, json.loads, warning)  # the only JSON line is the last one
        self.assertEqual((json.loads(last), err[-1]), (line, "\n"))
        self.assertEqual(self.inv_main(mode=mode, both=True)[1].splitlines()[-1], last)  # the final write
        self.assert_no_names(err)

    def test_latest_passes_over_a_denied_dated_file(self):
        self.assertEqual(self.inv_main(mode=("--no-db", "--out", self.out))[0], 0)
        good, codex = os.path.join(self.out, f"{DATE}.json"), os.path.join(self.tmp, ".codex")
        target = os.path.join(shutil.copytree(self.out, codex), f"{DATE}.json")
        link = self.link(os.path.join(self.out, "2026-11-26.json"), target)
        pathlib.Path(self.out, "xToken.json").write_text("{}", encoding="utf-8")  # not a dated name: not reported
        skipped, later = [], []
        with spied() as seen:
            self.assertEqual(inv.latest(self.out, "2026-11-26", skipped), good)
            self.assertEqual(inv.latest(self.out, "2026-11-25", later), good)  # 11-26 not considered
            self.assertEqual(inv.latest(self.out, "2026-11-26"), good)  # no list: passed over silently
        self.assertEqual((skipped, later), ([entry("file", NAME)], []))
        self.assert_untouched(seen, link, target)


class TargetsRefused(Fixture):
    def refused(self, flag, args, *denied, entry=inv.main, prefix=PREFIX):
        with mock.patch.object(sqlite3, "connect", side_effect=AssertionError("connected")):
            code, out, err, seen = self.run_main(*args, entry=entry)
        self.assertEqual((code, out, len(err.splitlines())), (2, "", 1), err)
        self.assertTrue(err.startswith(f"{prefix}refusing {flag}: CREDENTIAL_PATH_DENIED: "), err)
        self.assert_no_names(err)
        self.assert_untouched(seen, *denied)

    def test_denied_out_exits_2_and_writes_nothing(self):
        stash = os.path.join(self.tmp, "xSecretStash")
        os.makedirs(stash)
        cases = (("name", lambda: os.path.join(self.tmp, ".codex", "outq9"), os.path.join(self.tmp, ".codex")),
                 ("link", lambda: self.link(os.path.join(self.tmp, "outlink"), stash, folder=True), stash))
        for case, make, target in cases:
            with self.subTest(case=case):
                out_dir = make()
                self.refused("--out", ("--date", DATE, "--input", self.inp, "--tracked-characters", self.roster,
                                       "--db", self.db, "--no-db", "--out", out_dir), out_dir, target)
                self.assertEqual(os.listdir(target) if os.path.isdir(target) else [], [])

    def test_write_refuses_a_denied_out_and_main_exits_2(self):
        stash = os.path.join(self.tmp, "xSecretStash")
        os.makedirs(stash)
        out_dir = self.link(os.path.join(self.tmp, "outlink"), stash, folder=True)
        doc = inv.build(DATE, self.inp, self.roster)
        with spied() as seen, self.assertRaises(gfs.CredentialPathDenied) as ctx:
            inv.write(doc, out_dir)
        self.assertIsInstance(ctx.exception, ds.InputRefused)
        self.assertEqual(str(ctx.exception), gfs.refusal(ctx.exception))
        self.assert_no_names(str(ctx.exception))
        self.assert_untouched(seen, out_dir, stash)
        with mock.patch.object(path_deny, "check_path"):  # main's own check stood down: write() finds it
            self.refused("--out", ("--date", DATE, "--input", self.inp, "--tracked-characters", self.roster,
                                   "--db", self.db, "--no-db", "--out", out_dir), out_dir, stash)
        self.assertEqual(os.listdir(stash), [])

    def test_denied_targets_exit_2(self):
        codex = os.path.join(self.tmp, ".codex")
        shutil.copytree(self.inp, os.path.join(self.tmp, "xTokenIn"))
        shutil.copytree(self.inp, os.path.join(codex, "acct"))
        pc = inv.dumps(inv.build(DATE, self.inp, self.roster))
        for name, text in (("xSecretPc.json", pc), (os.path.join(".codex", "pc-in.json"), pc),
                           ("xSecretRoster.json", read(self.roster)),
                           (os.path.join(".codex", "tracked_characters.json"), read(self.roster))):
            pathlib.Path(self.tmp, name).write_text(text, encoding="utf-8")
        for name in ("xTokenDb.db", os.path.join(".codex", "w.db")):  # temp DBs, never waypoint.db
            with contextlib.closing(sqlite3.connect(os.path.join(self.tmp, name))) as con:
                con.execute("CREATE TABLE t (x)")
        before = sorted(os.listdir(codex))
        base, ro = ("--date", DATE, "--out", self.out, "--db", self.db), ("--tracked-characters", self.roster)
        cases = (  # (flag, denied name, link name, link target, folder, the other arguments)
            ("--input", "xTokenIn", "inlink", os.path.join(codex, "acct"), True, ro + ("--no-db", "--stdout")),
            ("--pc-json", "xSecretPc.json", "pclink.json", os.path.join(codex, "pc-in.json"), False,
             ro + ("--no-db", "--stdout")),
            ("--db", "xTokenDb.db", "dblink.db", os.path.join(codex, "w.db"), False, ("--input", self.inp) + ro),
            ("--tracked-characters", "xSecretRoster.json", "rosterlink.json",
             os.path.join(codex, "tracked_characters.json"), False, ("--input", self.inp, "--no-db", "--stdout")),
        )
        for flag, name, link, target, folder, rest in cases:
            for case in ("name", "link"):
                with self.subTest(flag=flag, case=case):
                    path, denied = ((os.path.join(self.tmp, name),) * 2 if case == "name"
                                    else (self.link(os.path.join(self.tmp, link), target, folder), target))
                    self.refused(flag, base + rest + (flag, path), path, denied)
        self.assertEqual(sorted(os.listdir(codex)), before)  # no -journal, -wal or -shm beside the DB
        self.assertFalse(os.path.exists(self.out))

    def test_pc_main_refuses_denied_targets(self):
        shutil.copytree(self.inp, os.path.join(self.tmp, "xTokenIn"))
        roster = os.path.join(self.tmp, "xSecretStash", "tracked_characters.json")
        os.makedirs(os.path.dirname(roster))
        shutil.copy(self.roster, roster)
        for flag, path in (("--input", os.path.join(self.tmp, "xTokenIn")), ("--tracked-characters", roster)):
            with self.subTest(flag=flag):
                self.refused(flag, ("--inventory", "--date", DATE, "--input", self.inp, "--tracked-characters",
                                    self.roster, flag, path), path, entry=inv.pc_main, prefix=PC_PREFIX)
        link = os.path.join(self.tmp, "rosterlink", "tracked_characters.json")
        os.makedirs(os.path.dirname(link))
        self.link(link, roster)  # the required name, resolving into a denied folder
        args = ("--inventory", "--date", DATE, "--input", self.inp, "--tracked-characters", link)
        self.refused("--tracked-characters", args, link, roster, entry=inv.pc_main, prefix=PC_PREFIX)


class PcJson(Fixture):
    def run_pc_json(self, doc, *args):
        path = os.path.join(self.tmp, "pc-in.json")
        pathlib.Path(path).write_text(json.dumps(doc), encoding="utf-8")
        return self.run_main("--date", DATE, "--pc-json", path, "--tracked-characters", self.roster,
                             "--out", self.out, "--db", self.db, "--no-db", *args)[:3]

    def test_skipped_key_is_dropped_and_other_keys_still_refused(self):
        pc = json.loads(self.inv_main()[1])
        code, clean, err = self.run_pc_json(pc, "--stdout")
        self.assertEqual((code, err, sha(clean)), (0, "", BASE_STDOUT))
        self.assertEqual(self.run_pc_json(pc, "--out", self.out)[0], 0)
        clean_file = read(os.path.join(self.out, f"{DATE}.json"))
        secret, good = os.path.join(self.tmp, "xSecretStash", "auth.json"), entry("dir", NAME)
        for skipped in ([dict(good, rule=secret)], [dict(good, path=secret)], [{**good, secret: "x"}],
                        [dict(good, scan="xSecretStash")], [secret], secret, {"rule": secret}, [good]):
            for args in (("--stdout",), ("--out", self.out)):
                with self.subTest(skipped=skipped, args=args):
                    code, out, err = self.run_pc_json(dict(pc, skipped=skipped), *args)
                    self.assertEqual((code, err), (0, ""))
                    if args[0] == "--out":
                        self.assertIn("unchanged", out)
                        out = read(os.path.join(self.out, f"{DATE}.json"))
                    self.assertEqual(out, clean_file if args[0] == "--out" else clean)  # no `skipped`: same bytes
                    self.assert_no_names(out)
        code, out, err = self.run_pc_json(dict(pc, extra=1), "--stdout")  # the schema stays strict
        self.assertEqual((code, out, "'extra'" in err), (2, "", True), err)
        path = os.path.join(self.tmp, "x.json")  # not --pc-json (latest(), other readers): refused as before
        pathlib.Path(path).write_text(json.dumps(dict(pc, skipped=[good])), encoding="utf-8")
        with self.assertRaises(schema_check.SchemaError):
            inv.load_doc(path)

    def test_skipped_entry_scan_names_the_reader(self):
        rule = "a path component equals .codex"
        got = [wayscribe.skipped_entry(rule, "file", **kw) for kw in ({"scan": "inventory"}, {})]
        self.assertEqual(got, [entry("file", NAME), dict(entry("file", NAME), scan="wayscribe")])


if __name__ == "__main__":
    unittest.main()
