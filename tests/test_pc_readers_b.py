"""KGD-rails-pc-readers-b (R3b1): waypoint.daily_snapshot and waypoint.wayscribe read only through
waypoint.guarded_fs (Lead rulings 2026-12-05 14:44 and 15:48 CT: no contract change, a stderr line).

- Scan: a denied Wayscribe realm child (realm folder .codex or xTokenRealm, a character folder or journal
  linked into a denied folder) is never opened, listed or statted by waypoint code (spied; path_deny's own
  realpath not counted); main and pc_main exit 0 and, after the output, write ONE stderr JSON line
  {"skipped": [{reason, rule, kind, scan}]}. The document has no `skipped` and is byte for byte ce725e8's
  clean output (BASE_SHA256); nothing is on stderr when nothing is denied or the run fails.
- A denied --out, --input, --pc-json or --prices exits 2 with one stderr line and nothing written.
- No path or component name (temp dir, fixture names, deny names and words) in the output, stderr or errors;
  only the contract's fixed names (CONTRACT_NAMES) may appear.
- contract/v4 has no `skipped`; one in --pc-json input is dropped, whatever it holds (fix round 3).
- A wanted character folder that is not listed is absent, not skipped (fix rounds 1 and 2).
Synthetic temp fixtures only ($TMPDIR; tests/fixtures/wayscribe, fake names). Stdlib only."""
import contextlib, hashlib, importlib, io, json, os, shutil, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from waypoint import daily_snapshot as ds, path_deny, schema_check, wayscribe  # noqa: E402
from waypoint import guarded_fs as gfs  # noqa: E402
from _symlinks import require_symlinks  # noqa: E402  (D-010: skip only where symlinks cannot be made)

FIX = os.path.join(HERE, "fixtures", "wayscribe")
FIXED_MTIME = 1795503600  # 2026-11-24 01:00 CT, as tests/test_wayscribe.py
DATE = "2026-11-24"
# sha256 of the --stdout output for the clean fixture below (happy, realm folder renamed): daily snapshot v6.
BASE_SHA256 = "4c20ed4260bc774b5223aba9585106a9f7f5ff6539dfbe0544099c09d4f0a949"
CONTRACT_NAMES = ("SavedVariables", "Wayscribe.lua", "Polestar.lua", "tracked_characters.json")  # fixed by v4
NAMES = ("acct-in", "Quuxrealm", "Zedrealm", "xTokenRealm", "Testa-Shaman", "Testo-Druid", "ItemRack.lua",
         ".codex", "xTokenVault", "xSecretStash", "xSecretPc.json", "xTokenIn", "W.lua", "outlink", "inlink",
         "pclink.json", "priceslink.json", "pc-in.json", "prices-in.json", "histq", "outq9")
SPIED = (("builtins", "open"), ("os", "listdir"), ("os", "scandir"), ("os", "stat"), ("os", "lstat"),
         ("os.path", "isdir"), ("os.path", "isfile"), ("os.path", "islink"), ("os.path", "exists"),
         ("os.path", "getmtime"), ("os.path", "getsize"))
DENIED_TEXT = tuple(path_deny.DENY_NAMES) + path_deny.DENY_WORDS


def folded(text):
    """text casefolded, without the reason code (CREDENTIAL_PATH_DENIED holds a deny word)."""
    return text.replace(path_deny.CODE, "").casefold()


@contextlib.contextmanager
def spied():
    """Paths that waypoint code itself opens, lists or stats (the caller frame is a waypoint module)."""
    seen = []
    with contextlib.ExitStack() as stack:
        for module, name in SPIED:
            owner = importlib.import_module(module)

            def spy(path, *args, _real=getattr(owner, name), **kwargs):
                if sys._getframe(1).f_globals.get("__name__", "").startswith("waypoint") \
                        and isinstance(path, (str, bytes, os.PathLike)):
                    seen.append(os.fsdecode(os.fspath(path)))
                return _real(path, *args, **kwargs)
            stack.enter_context(mock.patch.object(owner, name, spy))
        yield seen


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.inp = os.path.join(self.tmp, "acct-in")
        shutil.copytree(os.path.join(FIX, "happy"), self.inp)
        os.rename(os.path.join(self.inp, "91"), os.path.join(self.inp, "Quuxrealm"))
        for d, _, files in os.walk(self.inp):
            for f in files:
                os.utime(os.path.join(d, f), (FIXED_MTIME, FIXED_MTIME))
        self.roster = os.path.join(self.tmp, "tracked_characters.json")
        shutil.copy(os.path.join(FIX, "tracked_characters.json"), self.roster)
        self.hist = os.path.join(self.tmp, "histq")
        os.makedirs(self.hist)

    def journal(self, *parts):
        path = os.path.join(self.tmp, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        shutil.copy(os.path.join(self.inp, "Quuxrealm", "Testa-Shaman", "SavedVariables", "Wayscribe.lua"), path)
        return path

    def link(self, path, target, folder=False):
        require_symlinks(self)
        os.symlink(target, path, target_is_directory=folder)
        return path

    def run_main(self, *args, both=False, entry=ds.main):
        """-> (code, stdout, stderr, seen); both=True sends stderr to the stdout buffer (shows the order)."""
        with mock.patch.dict(os.environ), spied() as seen:
            for key in ("WAYPOINT_AH_PRICES", "WAYPOINT_SNAPSHOT_DIR", "WAYPOINT_SV_DIR"):
                os.environ.pop(key, None)
            out = io.StringIO()
            err = out if both else io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = entry(list(args))
        return code, out.getvalue(), err.getvalue(), seen

    def run_pc(self, *args, both=False):
        return self.run_main("--date", DATE, "--tracked-characters", self.roster, *args, both=both,
                             entry=ds.pc_main)[:3]

    def snap(self, *extra, both=False, mode=("--stdout",)):
        return self.run_main("--date", DATE, "--input", self.inp, "--tracked-characters", self.roster,
                             "--history", self.hist, *mode, *extra, both=both)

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


NAME, WORD = "a path component equals a denied name", "a path component contains a denied word"


def entry(kind, rule, scan="wayscribe"):  # v6: the per-character Polestar.lua walk reports its own (scan "polestar")
    return {"reason": "CREDENTIAL_PATH_DENIED", "rule": rule, "kind": kind, "scan": scan}


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ScanSkipped(Fixture):
    def line(self, err):
        """The stderr skipped line: exactly one line, one JSON object, no path or name in it."""
        self.assertEqual(len(err.splitlines()), 1, err)
        self.assertTrue(err.endswith("\n"))
        self.assert_no_names(err)
        return json.loads(err)

    def doc(self, *extra):
        code, out, err, seen = self.snap(*extra)
        self.assertEqual(code, 0, err)
        self.assert_no_names(out)
        doc = json.loads(out)
        self.assertEqual(sha(out), BASE_SHA256)  # the clean document (no `skipped`): denied children change nothing
        self.assertEqual(self.snap(*extra, both=True)[1], out + err)  # the line comes after the document
        return doc, self.line(err), seen

    def test_denied_realm_folders_are_skipped_and_never_touched(self):
        self.journal("acct-in", ".codex", "Testa-Shaman", "SavedVariables", "Wayscribe.lua")
        self.journal("acct-in", "xTokenRealm", "Testo-Druid", "SavedVariables", "Wayscribe.lua")
        doc, line, seen = self.doc()
        self.assertEqual(line, {"skipped": [entry("dir", NAME), entry("dir", WORD), entry("dir", NAME, "polestar"),
                                            entry("dir", WORD, "polestar")]})  # .codex, Quuxrealm, xTokenRealm
        self.assertEqual([c["wayscribe"] is None for c in doc["characters"]], [False, True])  # Testa from Quuxrealm
        self.assert_untouched(seen, os.path.join(self.inp, ".codex"), os.path.join(self.inp, "xTokenRealm"))
        self.assertIn(os.path.join(self.inp, "Quuxrealm", "Testa-Shaman", "SavedVariables", "Wayscribe.lua"), seen)

    def test_linked_character_folder_and_journal_are_skipped(self):
        vault = os.path.join(self.tmp, "xTokenVault")
        self.journal("xTokenVault", "Testo-Druid", "SavedVariables", "Wayscribe.lua")
        shutil.rmtree(os.path.join(self.inp, "Quuxrealm", "Testo-Druid"))
        dir_link = self.link(os.path.join(self.inp, "Quuxrealm", "Testo-Druid"),
                             os.path.join(vault, "Testo-Druid"), folder=True)
        os.makedirs(os.path.join(self.inp, "Zedrealm", "Testa-Shaman", "SavedVariables"))
        file_link = self.link(os.path.join(self.inp, "Zedrealm", "Testa-Shaman", "SavedVariables", "Wayscribe.lua"),
                              self.journal(".codex", "W.lua"))
        doc, line, seen = self.doc()  # Quuxrealm/Testo-Druid (into xTokenVault), then Zedrealm's journal (.codex)
        self.assertEqual(line, {"skipped": [entry("dir", WORD), entry("file", NAME), entry("dir", WORD, "polestar")]})
        self.assertEqual([c["wayscribe"] is None for c in doc["characters"]], [False, True])  # Testa, Testo
        self.assert_untouched(seen, dir_link, file_link, vault, os.path.join(self.tmp, ".codex"))

    def test_clean_output_has_no_skipped_and_is_unchanged(self):
        code, out, err, _ = self.snap()
        self.assertEqual((code, err, sha(out)), (0, "", BASE_SHA256))
        self.assertNotIn("skipped", sorted(json.loads(out)))

    def test_v4_schema_has_no_skipped(self):  # contract/v4 is ce725e8's: a strict reader refuses `skipped`
        schema, doc = schema_check.load_schema(schema_check.DAILY_SCHEMA), json.loads(self.snap()[1])
        self.assertNotIn("skipped", schema["properties"])
        self.assertEqual(schema_check.errors_for(doc, schema), [])
        self.assertNotEqual(schema_check.errors_for(dict(doc, skipped=[entry("dir", NAME)]), schema), [])

    def test_out_file_is_the_clean_document_and_the_line_is_on_stderr(self):
        self.journal("acct-in", ".codex", "Testa-Shaman", "SavedVariables", "Wayscribe.lua")
        out_dir = os.path.join(self.tmp, "outq9")
        code, out, err, _ = self.snap(mode=("--out", out_dir))
        self.assertEqual(code, 0, err)
        with open(os.path.join(out_dir, f"{DATE}.json"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertEqual(sha(text), BASE_SHA256)
        self.assert_no_names(text)
        self.assertEqual(self.line(err), {"skipped": [entry("dir", NAME), entry("dir", NAME, "polestar")]})

    def test_pc_main_prints_the_line_only_when_something_is_denied(self):
        code, clean, err = self.run_pc("--input", self.inp)
        self.assertEqual((code, err), (0, ""))
        self.journal("acct-in", ".codex", "Testa-Shaman", "SavedVariables", "Wayscribe.lua")
        code, out, err = self.run_pc("--input", self.inp)
        self.assertEqual((code, out), (0, clean))
        self.assertEqual(self.line(err), {"skipped": [entry("dir", NAME), entry("dir", NAME, "polestar")]})
        self.assertEqual(self.run_pc("--input", self.inp, both=True)[1], out + err)

    def test_failed_run_prints_no_skipped_line(self):
        self.journal("acct-in", ".codex", "Testa-Shaman", "SavedVariables", "Wayscribe.lua")
        code, out, err, _ = self.snap("--history", os.path.join(self.tmp, "nohist"))  # the last --history wins
        self.assertEqual((code, out, len(err.splitlines())), (2, "", 1), err)
        self.assertTrue(err.startswith("daily_snapshot: FAILED, nothing written: "), err)

    def run_pc_json(self, pc, *args):
        with open(os.path.join(self.tmp, "pc-in.json"), "w", encoding="utf-8") as fh:
            json.dump(pc, fh)
        return self.run_main("--date", DATE, "--pc-json", fh.name, "--history", self.hist, *args)[:3]

    def test_pc_json_skipped_key_is_dropped(self):
        pc = json.loads(self.snap()[1])
        code, clean, err = self.run_pc_json(pc, "--stdout")
        self.assertEqual((code, err), (0, ""))
        secret, good = os.path.join(self.tmp, "xSecretStash", "auth.json"), entry("dir", NAME)
        out_dir, written = os.path.join(self.tmp, "outq9"), os.path.join(self.tmp, "outq9", f"{DATE}.json")
        for skipped in ([dict(good, rule=secret)], [dict(good, path=secret)], [{**good, secret: "x"}],
                        [dict(good, scan="xSecretStash")], [secret], secret, {"rule": secret}, [good]):
            for args in (("--stdout",), ("--out", out_dir)):
                with self.subTest(skipped=skipped, args=args):
                    code, out, err = self.run_pc_json(dict(pc, skipped=skipped), *args)
                    self.assertEqual((code, err), (0, ""))
                    if args[0] == "--out":
                        with open(written, encoding="utf-8") as fh:
                            out = fh.read()
                    self.assertEqual(out, clean)  # no `skipped`, the same bytes as without the key
                    self.assert_no_names(out)
                    self.assertNotIn("auth.json", out)

    def test_missing_character_folder_is_absent_not_skipped(self):
        with open(self.roster, encoding="utf-8") as fh:
            roster = json.load(fh)
        with open(self.roster, "w", encoding="utf-8") as fh:
            json.dump(dict(roster, characters=roster["characters"] + [{"name": "Token", "surname": "Paladin"}]), fh)
        skipped = []
        found = wayscribe.find_journals(self.inp, (("Token", "Paladin"), ("Testa", "Shaman")), skipped)
        self.assertEqual((found["Token Paladin"], skipped), (None, []))
        self.assertIsNotNone(found["Testa Shaman"])
        code, out, err, seen = self.snap()  # the roster's own name is in the output, so not self.doc()
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertNotIn("skipped", sorted(doc))
        self.assertIsNone({c["slug"]: c for c in doc["characters"]}["token-paladin"]["wayscribe"])
        self.assert_untouched(seen, os.path.join(self.inp, "Quuxrealm", "Token-Paladin"))

    def listing(self, folder, names):
        """gfs.listdir with `folder` listed as `names` (an exception instance: raised instead)."""
        real = gfs.listdir

        def fake(path, *args, **kwargs):
            if os.path.normcase(os.fspath(path)) != os.path.normcase(folder):
                return real(path, *args, **kwargs)
            if isinstance(names, Exception):
                raise names
            return list(names)
        return mock.patch.object(gfs, "listdir", fake)

    def test_unlistable_folder_still_finds_the_journal(self):
        sv = os.path.join(self.inp, "Quuxrealm", "Testa-Shaman", "SavedVariables")
        chars = (("Testa", "Shaman"),)
        want = wayscribe.read_for_characters(self.inp, chars, DATE)["Testa Shaman"]
        self.assertIsNotNone(want)
        for folder in (os.path.dirname(os.path.dirname(sv)), os.path.dirname(sv), sv):
            with self.subTest(folder=folder):
                skipped = []
                with self.listing(folder, PermissionError(13, "Permission denied")):
                    self.assertEqual(wayscribe.find_journals(self.inp, chars, skipped)["Testa Shaman"],
                                     os.path.join(sv, "Wayscribe.lua"))
                    self.assertEqual(wayscribe.read_for_characters(self.inp, chars, DATE)["Testa Shaman"], want)
                self.assertEqual(skipped, [])
                with self.listing(folder, ["Other"]):  # listed, name absent: absent, not skipped
                    self.assertEqual((wayscribe.find_journals(self.inp, chars, skipped)["Testa Shaman"], skipped),
                                     (None, []))


class TargetsRefused(Fixture):
    def refused(self, flag, args, *denied, prefix="daily_snapshot: FAILED, nothing written: "):
        code, out, err, seen = self.run_main(*args)
        self.assertEqual((code, out), (2, ""), err)
        lines = err.splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith(f"{prefix}refusing {flag}: CREDENTIAL_PATH_DENIED: "), lines[0])
        self.assert_no_names(err)
        self.assert_untouched(seen, *denied)

    def test_denied_out_exits_2_and_writes_nothing(self):
        self.journal("acct-in", ".codex", "Testa-Shaman", "SavedVariables", "Wayscribe.lua")  # one line still
        cases = [("name", lambda: os.path.join(self.tmp, ".codex", "outq9"), os.path.join(self.tmp, ".codex"))]
        stash = os.path.join(self.tmp, "xSecretStash")
        os.makedirs(stash)
        cases.append(("link", lambda: self.link(os.path.join(self.tmp, "outlink"), stash, folder=True), stash))
        for case, make, target in cases:
            with self.subTest(case=case):
                out_dir = make()
                self.refused("--out", ("--date", DATE, "--input", self.inp, "--tracked-characters", self.roster,
                                       "--history", self.hist, "--out", out_dir), out_dir, target)
                self.assertEqual(os.listdir(target) if os.path.isdir(target) else [], [])

    def test_write_refuses_a_denied_out_before_any_write(self):
        stash = os.path.join(self.tmp, "xSecretStash")
        os.makedirs(stash)
        out_dir = self.link(os.path.join(self.tmp, "outlink"), stash, folder=True)
        doc = ds.build(DATE, self.inp, history_dir=self.hist, tracked_characters_path=self.roster)
        with spied() as seen, self.assertRaises(gfs.CredentialPathDenied) as ctx:
            ds.write(doc, out_dir)
        self.assertIsInstance(ctx.exception, ds.InputRefused)
        self.assertEqual(str(ctx.exception), gfs.refusal(ctx.exception))
        self.assert_no_names(str(ctx.exception))
        self.assert_untouched(seen, out_dir, stash)
        self.assertEqual(os.listdir(stash), [])

    def test_denied_inputs_exit_2(self):
        base = ("--date", DATE, "--tracked-characters", self.roster, "--history", self.hist, "--stdout")
        codex = os.path.join(self.tmp, ".codex")
        shutil.copytree(self.inp, os.path.join(self.tmp, "xTokenIn"))
        shutil.copytree(self.inp, os.path.join(codex, "acct"))
        for name in ("xSecretPc.json", os.path.join(".codex", "pc-in.json"), os.path.join(".codex", "prices-in.json")):
            with open(os.path.join(self.tmp, name), "w", encoding="utf-8") as fh:
                fh.write("{}")
        cases = (  # (flag, denied name, link name, link target, folder)
            ("--input", "xTokenIn", "inlink", os.path.join(codex, "acct"), True),
            ("--pc-json", "xSecretPc.json", "pclink.json", os.path.join(codex, "pc-in.json"), False),
            ("--prices", "xSecretPc.json", "priceslink.json", os.path.join(codex, "prices-in.json"), False),
        )
        for flag, name, link, target, folder in cases:
            for case in ("name", "link"):
                with self.subTest(flag=flag, case=case):
                    if case == "name":
                        path = denied = os.path.join(self.tmp, name)
                    else:
                        path, denied = self.link(os.path.join(self.tmp, link), target, folder), target
                    args = {"--input": base + (flag, path), "--pc-json": base[:2] + base[4:] + (flag, path),
                            "--prices": base + ("--input", self.inp, flag, path)}[flag]
                    self.refused(flag, args, path, denied)

    def test_pc_main_refuses_a_denied_input(self):
        code, out, err = self.run_pc("--input", os.path.join(self.tmp, "xTokenIn"))
        self.assertEqual((code, out, len(err.splitlines())), (2, "", 1), err)
        self.assertTrue(err.startswith("waypoint-pc: FAILED: refusing --input: CREDENTIAL_PATH_DENIED"))
        self.assert_no_names(err)

    def test_wayscribe_scan_of_a_denied_input_refuses(self):
        os.makedirs(os.path.join(self.tmp, ".codex"))
        with spied() as seen, self.assertRaises(gfs.CredentialPathDenied) as ctx:
            wayscribe.find_journals(os.path.join(self.tmp, ".codex"), (("Testa", "Shaman"),), [])
        self.assertIsInstance(ctx.exception, wayscribe.WayscribeError)
        self.assert_no_names(str(ctx.exception))
        self.assertEqual(seen, [])


class SkippedRule(unittest.TestCase):
    def test_rule_never_states_the_matched_name(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        for name in DENIED_TEXT + ("Auth.JSON:stream", "config.wtf. ", "myTokenStash"):
            rule = path_deny.rule_for(os.path.join(tmp, name))
            self.assertIsNotNone(rule, name)
            for text in (wayscribe.skipped_entry(rule, "dir")["rule"], str(ds.InputDenied("--out", rule))):
                with self.subTest(name=name, text=text):
                    for denied in DENIED_TEXT:
                        self.assertNotIn(denied, folded(text))
        self.assertEqual(wayscribe.skipped_entry(path_deny.UNRESOLVED, "file")["rule"], path_deny.UNRESOLVED)


if __name__ == "__main__":
    unittest.main()
