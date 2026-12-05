"""KGD-rails-pc-readers-b3 (R3b3): waypoint.addon_integrations reads only through waypoint.guarded_fs (Lead
2026-12-05 15:48 and 17:00 CT: no contract change). A denied account SavedVariables folder or file, realm folder,
character folder, character SavedVariables folder or file is never opened, listed or statted by waypoint code
(spied); main and pc_main exit 0 and, after the output, write ONE stderr JSON line {"skipped": [{reason, rule,
kind, scan}]}: the run's last write, its only JSON line (main's --print-lines status line stays its own line
before it). The document is the one the run gives without that child; a clean run is 5793251's bytes (BASE_*)
with an empty stderr; a missing child is absent, never skipped; a folder that cannot be listed is read by known
name as before; a run that does not exit 0 prints no line. A denied --input, --pc-json, --out (also found only
in write()), --tracked-characters, --prices or --inventory-json exits 2 with one stderr line, nothing written.
No path or component name in any output or error. A --pc-json `skipped` key is dropped; other unknown keys are
still refused. The config is read through guarded_fs too. Synthetic temp fixtures only."""
import contextlib, hashlib, io, json, os, pathlib, shutil, stat, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from waypoint import addon_integrations as ai, daily_snapshot as ds, path_deny, schema_check  # noqa: E402
from waypoint import guarded_fs as gfs  # noqa: E402
from _symlinks import require_symlinks  # noqa: E402  (D-010: skip only where symlinks cannot be made)
from _winperm import deny_read  # noqa: E402  (chmod on POSIX, a deny ACE on Windows)
from test_pc_readers_b import DENIED_TEXT, folded, spied  # noqa: E402  (R3b1's no-name and no-touch helpers)

FIX = os.path.join(HERE, "fixtures", "addon_integrations")
DATE, MTIME = "2026-11-25", 1795503600
# 5793251's output for the clean fixture below: main --stdout, pc_main and the --out file give one doc_sha
# (BASE_DOC, the same in any listing order); main --print-lines --stdout is the same bytes in any order (BASE_LINES).
BASE_DOC = "488d9c0e063d5251261854121fae1380c30d491720cd71e5c0f9b43139ecab3e"
BASE_LINES = "c7fd879b60cf1b69409de1bdd73fde77b033ad435bfb12640c2c90983274c175"
SV, TESTA, TESTO = "SavedVariables", os.path.join("91", "Testa-Shaman"), os.path.join("91", "Testo-Druid")
NAMES = ("acct-in", "outq9", ".codex", "xTokenVault", "xSecretStash", "xTokenRealm", "Xtoken-Other", "xTokenIn",
         "xSecretPc.json", "xSecretRoster.json", "xTokenPrices.json", "xTokenInv.json", "Q.lua", "W.lua", "Svq",
         "outlink", "inlink", "pclink.json", "rosterlink", "priceslink.json", "invlink.json", "pc-in.json", "x.json")
NAME, WORD = "a path component equals a denied name", "a path component contains a denied word"
PREFIX, PC_PREFIX = "addon_integrations: FAILED, nothing written: ", "waypoint-pc --addons: FAILED: "


def entry(kind, rule):
    return {"reason": "CREDENTIAL_PATH_DENIED", "rule": rule, "kind": kind, "scan": "addon_integrations"}


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def doc_sha(text):
    """sha256 of the doc with `sources` in a fixed order: they follow the folder listing (pre-existing, the
    order is the filesystem's). The text must be the module's own layout, so nothing else is set aside."""
    doc = json.loads(text)
    if json.dumps(doc, indent=2, sort_keys=True) + "\n" != text:
        return "not the module's JSON layout"
    doc["sources"].sort(key=lambda s: (s["file"], s["addon"], s["sha256"]))
    return sha(json.dumps(doc, indent=2, sort_keys=True) + "\n")


def read(path):
    return pathlib.Path(path).read_text(encoding="utf-8")


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.inp = shutil.copytree(FIX, os.path.join(self.tmp, "acct-in"))
        for d, _, files in os.walk(self.inp):
            for f in files:
                os.utime(os.path.join(d, f), (MTIME, MTIME))
        self.roster = shutil.copy(os.path.join(FIX, "tracked_characters.json"), self.tmp)
        self.out, self.file = os.path.join(self.tmp, "outq9"), os.path.join(self.tmp, "outq9", f"{DATE}.json")
        env = {k: v for k, v in os.environ.items() if not k.startswith("WAYPOINT_")}  # no default --prices/--out
        self.enterContext(mock.patch.dict(os.environ, env, clear=True))
        self.enterContext(mock.patch.multiple(ai, _ITEMDB=None, _ITEMDB_TRIED=True))  # never the item cache
        self.addCleanup(ai.load_addon_config)

    def link(self, path, target, folder=False):
        require_symlinks(self)
        os.symlink(target, path, target_is_directory=folder)
        return path

    def run_main(self, *args, entry=ai.main, both=False):
        """-> (code, stdout, stderr, seen); both=True sends stderr to the stdout buffer (shows the order)."""
        out = io.StringIO()  # main gets --out every time: no default or environment path is used
        err = out if both else io.StringIO()
        with spied() as seen, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = entry(list(args))
        return code, out.getvalue(), err.getvalue(), seen

    def ai_main(self, *extra, both=False, mode=("--stdout",)):
        return self.run_main("--date", DATE, "--input", self.inp, "--tracked-characters", self.roster,
                             "--out", self.out, *mode, *extra, both=both)

    def pc(self, *extra, both=False):
        return self.run_main("--addons", "--date", DATE, "--input", self.inp, "--tracked-characters",
                             self.roster, *extra, entry=ai.pc_main, both=both)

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

    def check(self, expected, *moves):
        """(child of --input, denied place): moved there, clean runs, then a link to it; both mains."""
        paths = []
        for child, place in moves:
            src, dst = os.path.join(self.inp, child), os.path.join(self.tmp, *place)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.rename(src, dst)
            paths += [src, dst]
        cleans = (self.ai_main(), self.pc())
        self.assertEqual([(c[0], c[2]) for c in cleans], [(0, "")] * 2)
        for src, dst in zip(paths[::2], paths[1::2]):
            self.link(src, dst, folder=os.path.isdir(dst))
        for run, clean in zip((self.ai_main, self.pc), cleans):
            with self.subTest(run=run.__name__):
                code, out, err, seen = run()
                self.assertEqual((code, out), (0, clean[1]), err)  # the document without the child, no `skipped`
                self.assertEqual(self.line(err), {"skipped": expected})
                self.assert_no_names(out)
                self.assert_untouched(seen, *paths)
                self.assertEqual(run(both=True)[1], out + err)  # the line comes after the document
        return cleans[0][1], paths

    def test_clean_runs_are_unchanged_and_print_nothing_on_stderr(self):
        for (code, out, err, _), how, base in ((self.ai_main(), doc_sha, BASE_DOC), (self.pc(), doc_sha, BASE_DOC),
                                               (self.ai_main(mode=("--print-lines", "--stdout")), sha, BASE_LINES)):
            self.assertEqual((code, err, how(out)), (0, "", base))
        code, _, err, _ = self.ai_main(mode=())
        self.assertEqual((code, err, doc_sha(read(self.file))), (0, "", BASE_DOC))
        os.remove(os.path.join(self.inp, SV, "Questie.lua"))  # a fixed name that is not there: absent, not skipped
        shutil.rmtree(os.path.join(self.inp, TESTO, SV))
        for code, out, err, _ in (self.ai_main(), self.pc()):
            self.assertEqual((code, err, "Questie.lua not found" in out), (0, "", True))

    def test_the_pins_hold_in_any_listing_order(self):
        real = os.listdir  # `sources` follows the listing (pre-existing): the pin must not depend on it
        for rev in (False, True):
            listing = mock.patch.object(os, "listdir", lambda p=".": sorted(real(p), reverse=rev))
            with self.subTest(reverse=rev), listing:
                for code, out, err, _ in (self.ai_main(), self.pc()):
                    self.assertEqual((code, err, doc_sha(out)), (0, "", BASE_DOC))
                self.assertEqual(sha(self.ai_main(mode=("--print-lines", "--stdout"))[1]), BASE_LINES)

    def test_denied_realm_folder_is_skipped_by_name_and_never_listed(self):
        realm = shutil.copytree(os.path.join(self.inp, "91"), os.path.join(self.inp, "xTokenRealm"))
        other = os.path.join(self.inp, "91", "Xtoken-Other")  # not a tracked character's folder: never looked at
        os.makedirs(os.path.join(other, SV))
        for run in (self.ai_main, self.pc):
            with self.subTest(run=run.__name__):
                code, out, err, seen = run()
                self.assertEqual((code, doc_sha(out), self.line(err)), (0, BASE_DOC, {"skipped": [entry("dir", WORD)]}))
                self.assert_untouched(seen, realm, other)

    def test_status_line_stays_its_own_line_and_the_skipped_line_comes_last(self):
        os.makedirs(os.path.join(self.inp, "xTokenRealm"))
        line = {"skipped": [entry("dir", WORD)]}
        code, out, err, _ = self.ai_main(mode=("--print-lines", "--stdout"))
        self.assertEqual((code, sha(out), self.line(err)), (0, BASE_LINES, line))
        code, out, err, _ = self.ai_main("--print-lines", mode=())
        self.assertEqual((code, len(err.splitlines())), (0, 2), err)
        status, last = err.splitlines()
        self.assertTrue(status.startswith("addon_integrations: ") and "written;" in status, status)
        self.assertRaises(ValueError, json.loads, status)  # the only JSON line is the last one
        self.assertEqual((json.loads(last), err[-1], doc_sha(read(self.file))), (line, "\n", BASE_DOC))
        self.assertEqual(self.ai_main("--print-lines", mode=(), both=True)[1].splitlines()[-1], last)
        self.assert_no_names(last)

    def test_denied_account_and_character_files_are_skipped_and_never_touched(self):
        expected = [entry("file", NAME), entry("file", WORD)]  # account files first, then the characters
        clean, paths = self.check(expected, (os.path.join(SV, "Questie.lua"), (".codex", "Q.lua")),
                                  (os.path.join(TESTA, SV, "Wayscribe.lua"), ("xTokenVault", "W.lua")))
        code, _, err, seen = self.ai_main(mode=())
        self.assertEqual((code, self.line(err)), (0, {"skipped": expected}))
        self.assertEqual(read(self.file), ai.dumps(json.loads(clean)))
        self.assert_no_names(read(self.file))
        self.assert_untouched(seen, *paths)

    def test_denied_saved_variables_folders_are_skipped_and_never_listed(self):
        clean, _ = self.check([entry("dir", WORD), entry("dir", NAME)],
                              (SV, ("xSecretStash", SV)), (os.path.join(TESTO, SV), (".codex", "Svq")))
        self.assertEqual(json.loads(clean)["pc_status"], "ok")

    def test_denied_character_folder_is_skipped_and_never_listed(self):
        clean, _ = self.check([entry("dir", WORD)], (TESTA, ("xSecretStash", "Testa-Shaman")))
        self.assertIn("No Wayscribe character save.", clean)

    def test_a_folder_that_cannot_be_listed_is_read_by_name_as_before(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("running as a user that can list mode-0100 folders")
        for folder in (os.path.join(self.inp, TESTA), os.path.join(self.inp, TESTA, SV)):
            deny_read(self, folder, posix_mode=stat.S_IXUSR)  # searchable, not listable: cannot tell, not missing
        code, out, err, _ = self.ai_main()
        self.assertEqual((code, err, doc_sha(out)), (0, "", BASE_DOC))
        deny_read(self, os.path.join(self.inp, SV), posix_mode=stat.S_IXUSR)
        code, out, err, _ = self.ai_main()
        self.assertEqual((code, err, "account_sv_unreadable" in out), (0, "", True))  # base's note, no line


class TargetsRefused(Fixture):
    def refused(self, flag, args, *denied, entry=ai.main, prefix=PREFIX):
        code, out, err, seen = self.run_main(*args, entry=entry)
        self.assertEqual((code, out, len(err.splitlines())), (2, "", 1), err)
        self.assertTrue(err.startswith(f"{prefix}refusing {flag}: CREDENTIAL_PATH_DENIED: "), err)
        self.assert_no_names(err)
        self.assert_untouched(seen, *denied)

    def test_denied_targets_exit_2(self):
        codex = os.path.join(self.tmp, ".codex")
        os.makedirs(codex)
        base, inp, ro = ("--date", DATE, "--out", self.out), ("--input", self.inp), ("--tracked-characters", self.roster)
        cases = (  # (flag, denied name, link name (into .codex), the other arguments)
            ("--input", "xTokenIn", "inlink", ro + ("--stdout",)),
            ("--pc-json", "xSecretPc.json", "pclink.json", ro + ("--stdout",)),
            ("--out", os.path.join(".codex", "outq9"), "outlink", inp + ro),
            ("--tracked-characters", "xSecretRoster.json", "rosterlink", inp + ("--stdout",)),
            ("--prices", "xTokenPrices.json", "priceslink.json", inp + ro + ("--stdout",)),
            ("--inventory-json", "xTokenInv.json", "invlink.json", inp + ro + ("--stdout",)),
        )
        for flag, name, link, rest in cases:
            for case in ("name", "link"):
                with self.subTest(flag=flag, case=case):
                    target = os.path.join(codex, link)  # need not exist: the resolved path is denied
                    path, denied = ((os.path.join(self.tmp, name),) * 2 if case == "name"
                                    else (self.link(os.path.join(self.tmp, link), target), target))
                    self.refused(flag, base + rest + (flag, path), path, denied)
        self.assertEqual((os.listdir(codex), os.path.exists(self.out)), ([], False))

    def test_write_refuses_a_denied_out_and_main_exits_2_without_a_skipped_line(self):
        stash = os.path.join(self.tmp, "xSecretStash")
        os.makedirs(stash)
        out_dir = self.link(os.path.join(self.tmp, "outlink"), stash, folder=True)
        os.makedirs(os.path.join(self.inp, "xTokenRealm"))  # a denied scan child too: a failed run has no line
        doc = ai.build(DATE, self.inp, self.roster)
        with spied() as seen, self.assertRaises(gfs.CredentialPathDenied) as ctx:
            ai.write(doc, out_dir)
        self.assertIsInstance(ctx.exception, ds.InputRefused)
        self.assertEqual(str(ctx.exception), gfs.refusal(ctx.exception))
        self.assert_no_names(str(ctx.exception))
        self.assert_untouched(seen, out_dir, stash)
        with mock.patch.object(path_deny, "check_path"):  # main's own check stood down: write() finds it
            self.refused("--out", ("--date", DATE, "--input", self.inp, "--tracked-characters", self.roster,
                                   "--out", out_dir), out_dir, stash)
        self.assertEqual(os.listdir(stash), [])

    def test_pc_main_refuses_denied_targets(self):
        roster = os.path.join(self.tmp, "xSecretStash", "tracked_characters.json")
        os.makedirs(os.path.dirname(roster))
        shutil.copy(self.roster, roster)
        args = ("--addons", "--date", DATE, "--input", self.inp, "--tracked-characters", self.roster)
        for flag, path in (("--input", os.path.join(self.tmp, "xTokenIn")), ("--tracked-characters", roster)):
            with self.subTest(flag=flag):
                self.refused(flag, args + (flag, path), path, entry=ai.pc_main, prefix=PC_PREFIX)
        link = os.path.join(self.tmp, "rosterlink", "tracked_characters.json")
        os.makedirs(os.path.dirname(link))
        self.link(link, roster)  # the required name, resolving into a denied folder
        self.refused("--tracked-characters", args[:-1] + (link,), link, roster, entry=ai.pc_main, prefix=PC_PREFIX)

    def test_config_is_read_through_guarded_fs(self):
        denied = os.path.join(self.tmp, ".codex", "addon_integrations.json")
        with mock.patch.object(ai, "ADDON_CONFIG", denied), spied() as seen:
            self.assertRaises(gfs.CredentialPathDenied, ai.load_addon_config)
        self.assertEqual(seen, [])
        bundled = json.dumps({"retired": [["Testa", "Shaman"]]}).encode("utf-8")
        with mock.patch.object(ai, "ADDON_CONFIG", os.path.join(self.tmp, "none.json")), \
                mock.patch.object(gfs, "bundled_data", return_value=bundled) as got:
            ai.load_addon_config()
        self.assertEqual((got.call_args.args[2], ai.is_retired("Testa", "Shaman")), ("addon_integrations.json", True))


class PcJson(Fixture):
    def run_pc_json(self, doc, *args):
        path = os.path.join(self.tmp, "pc-in.json")
        pathlib.Path(path).write_text(json.dumps(doc), encoding="utf-8")
        return self.run_main("--date", DATE, "--pc-json", path, "--tracked-characters", self.roster,
                             "--out", self.out, *args)[:3]

    def test_skipped_key_is_dropped_and_other_keys_still_refused(self):
        pc = json.loads(self.pc()[1])
        code, clean, err = self.run_pc_json(pc, "--stdout")
        self.assertEqual((code, err, doc_sha(clean)), (0, "", BASE_DOC))
        self.assertEqual(self.run_pc_json(pc)[0], 0)
        clean_file = read(self.file)
        secret, good = os.path.join(self.tmp, "xSecretStash", "auth.json"), entry("dir", NAME)
        for skipped in ([dict(good, rule=secret)], [dict(good, path=secret)], [{**good, secret: "x"}],
                        [dict(good, scan="xSecretStash")], [secret], secret, {"rule": secret}, [good]):
            for args in (("--stdout",), ()):
                with self.subTest(skipped=skipped, args=args):
                    code, out, err = self.run_pc_json(dict(pc, skipped=skipped), *args)
                    self.assertEqual((code, err), (0, ""))
                    if not args:
                        self.assertIn("unchanged", out)
                        out = read(self.file)
                    self.assertEqual(out, clean if args else clean_file)  # no `skipped`: the same bytes
                    self.assert_no_names(out)
        code, out, err = self.run_pc_json(dict(pc, extra=1), "--stdout")  # the schema stays strict
        self.assertEqual((code, out, "extra" in err), (2, "", True), err)
        path = os.path.join(self.tmp, "x.json")  # not --pc-json (other readers): refused as before
        pathlib.Path(path).write_text(json.dumps(dict(pc, skipped=[good])), encoding="utf-8")
        with self.assertRaises(schema_check.SchemaError):
            ai.load_doc(path, DATE)


if __name__ == "__main__":
    unittest.main()
