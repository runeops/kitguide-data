"""KGD-rails-pc-readers-b (R3b1): waypoint.daily_snapshot and waypoint.wayscribe read only through
waypoint.guarded_fs (Lead ruling 3, 2026-12-05 14:44 CT).

- Scan: a Wayscribe realm child (a realm folder named .codex or xTokenRealm, a character folder or a
  journal linked into a denied folder) is reported in the snapshot's optional top-level `skipped`
  ({reason, rule, kind, scan: "wayscribe"}), the run exits 0, and no waypoint code opens, lists or
  stats it (the real calls are spied; path_deny's own realpath is not counted).
- Clean input: no `skipped` key, and the output is byte for byte what ce725e8 printed (BASE_SHA256).
- Targets the user named: a denied --out (a link into a denied folder, or a denied name) exits 2 from
  main with one stderr line and nothing written; so does a denied --input, --pc-json and --prices.
- No path or component name (the temp dir, each folder and file name used) appears in the JSON, an
  exception's text or stderr. Only the contract's fixed names (CONTRACT_NAMES) are allowed in them.
- `skipped` validates against contract/v4; an entry with an extra key, a rule outside safe_rule's fixed texts
  or a scan other than wayscribe does not. --pc-json rebuilds a PC doc's `skipped` from its fields; a
  malformed one exits 2 quoting nothing from it (fix round 1).
- Only a child the scan listed is reported: a wanted character folder that is not there is absent, not
  skipped (fix round 1).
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
# sha256 of ce725e8's --stdout output for the clean fixture below (happy, realm folder renamed).
BASE_SHA256 = "888ff4c0d283de0b624d2ae658fa04cc7e62627008a27ecd8ca15fafbf5fc054"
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

    def run_main(self, *args):
        with mock.patch.dict(os.environ), spied() as seen:
            for key in ("WAYPOINT_AH_PRICES", "WAYPOINT_SNAPSHOT_DIR", "WAYPOINT_SV_DIR"):
                os.environ.pop(key, None)
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = ds.main(list(args))
        return code, out.getvalue(), err.getvalue(), seen

    def snap(self, *extra):
        return self.run_main("--date", DATE, "--input", self.inp, "--tracked-characters", self.roster,
                             "--history", self.hist, "--stdout", *extra)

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


def entry(kind):
    return {"reason": "CREDENTIAL_PATH_DENIED", "kind": kind, "scan": "wayscribe"}


class ScanSkipped(Fixture):
    def doc(self, *extra):
        code, out, err, seen = self.snap(*extra)
        self.assertEqual((code, err), (0, ""))
        self.assert_no_names(out)
        doc = json.loads(out)
        self.assertEqual(schema_check.errors_for(doc, schema_check.load_schema(schema_check.DAILY_SCHEMA)), [])
        return doc, seen

    def check_skipped(self, doc, kinds):
        got = doc["skipped"]
        self.assertEqual([{k: v for k, v in e.items() if k != "rule"} for e in got], [entry(k) for k in kinds])
        for e in got:
            self.assertEqual(sorted(e), ["kind", "reason", "rule", "scan"])
            self.assertIsInstance(e["rule"], str)
            self.assertTrue(e["rule"])

    def test_denied_realm_folders_are_skipped_and_never_touched(self):
        self.journal("acct-in", ".codex", "Testa-Shaman", "SavedVariables", "Wayscribe.lua")
        self.journal("acct-in", "xTokenRealm", "Testo-Druid", "SavedVariables", "Wayscribe.lua")
        doc, seen = self.doc()
        self.check_skipped(doc, ["dir", "dir"])  # sorted: .codex, Quuxrealm, xTokenRealm
        by = {c["slug"]: c for c in doc["characters"]}
        self.assertIsNotNone(by["testa-shaman"]["wayscribe"])  # still read from Quuxrealm
        self.assertIsNone(by["testo-druid"]["wayscribe"])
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
        doc, seen = self.doc()
        self.check_skipped(doc, ["dir", "file"])  # Quuxrealm/Testo-Druid, then Zedrealm/Testa-Shaman's journal
        by = {c["slug"]: c for c in doc["characters"]}
        self.assertIsNotNone(by["testa-shaman"]["wayscribe"])
        self.assertIsNone(by["testo-druid"]["wayscribe"])
        self.assert_untouched(seen, dir_link, file_link, vault, os.path.join(self.tmp, ".codex"))

    def test_clean_output_has_no_skipped_and_is_unchanged(self):
        code, out, err, _ = self.snap()
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("skipped", json.loads(out))
        self.assertEqual(hashlib.sha256(out.encode("utf-8")).hexdigest(), BASE_SHA256)

    def test_pc_json_carries_skipped_through(self):
        code, out, err, _ = self.snap()
        self.assertEqual(code, 0, err)
        pc = json.loads(out)
        pc["skipped"] = [dict(entry("dir"), rule="a path component equals a denied name"),
                         dict(entry("file"), rule=path_deny.UNRESOLVED)]
        code, out, err = self.run_pc_json(pc, "--stdout")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["skipped"], pc["skipped"])

    def run_pc_json(self, pc, *args):
        path = os.path.join(self.tmp, "pc-in.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(pc, fh)
        code, out, err, _ = self.run_main("--date", DATE, "--pc-json", path, "--history", self.hist, *args)
        return code, out, err

    def test_pc_json_malformed_skipped_exits_2_and_quotes_nothing(self):
        code, out, err = self.snap()[:3]
        self.assertEqual(code, 0, err)
        pc = json.loads(out)
        secret = os.path.join(self.tmp, "xSecretStash", "auth.json")
        good = dict(entry("dir"), rule="a path component is denied")
        out_dir = os.path.join(self.tmp, "outq9")
        for bad in (dict(good, rule=secret), dict(good, rule="a path component equals auth.json"),
                    dict(good, path=secret), {**good, secret: "x"}, dict(good, scan="xSecretStash"),
                    dict(good, kind="xTokenIn"), dict(good, reason="xTokenIn"), {"rule": secret}, secret):
            for skipped in ([good, bad], secret):
                with self.subTest(bad=bad, skipped=skipped):
                    code, out, err = self.run_pc_json(dict(pc, skipped=skipped), "--out", out_dir)
                    self.assertEqual((code, out), (2, ""))
                    self.assertEqual(len(err.splitlines()), 1, err)
                    self.assert_no_names(err)
                    self.assertNotIn("auth.json", err.casefold())
                    self.assertFalse(os.path.exists(out_dir))

    def test_missing_character_folder_is_absent_not_skipped(self):
        with open(self.roster, encoding="utf-8") as fh:
            roster = json.load(fh)
        roster["characters"].append({"name": "Token", "surname": "Paladin"})
        with open(self.roster, "w", encoding="utf-8") as fh:
            json.dump(roster, fh)
        skipped = []
        found = wayscribe.find_journals(self.inp, (("Token", "Paladin"), ("Testa", "Shaman")), skipped)
        self.assertEqual((found["Token Paladin"], skipped), (None, []))
        self.assertIsNotNone(found["Testa Shaman"])
        code, out, err, seen = self.snap()  # the roster's own name is in the output, so not self.doc()
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertNotIn("skipped", doc)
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
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ds.pc_main(["--input", os.path.join(self.tmp, "xTokenIn"), "--date", DATE])
        self.assertEqual((code, out.getvalue()), (2, ""))
        self.assertTrue(err.getvalue().startswith("waypoint-pc: FAILED: refusing --input: CREDENTIAL_PATH_DENIED"))
        self.assertEqual(len(err.getvalue().splitlines()), 1)
        self.assert_no_names(err.getvalue())

    def test_wayscribe_scan_of_a_denied_input_refuses(self):
        os.makedirs(os.path.join(self.tmp, ".codex"))
        with spied() as seen, self.assertRaises(gfs.CredentialPathDenied) as ctx:
            wayscribe.find_journals(os.path.join(self.tmp, ".codex"), (("Testa", "Shaman"),), [])
        self.assertIsInstance(ctx.exception, wayscribe.WayscribeError)
        self.assert_no_names(str(ctx.exception))
        self.assertEqual(seen, [])


class SkippedContract(unittest.TestCase):
    def setUp(self):
        self.schema = schema_check.load_schema(schema_check.DAILY_SCHEMA)
        with open(os.path.join(ROOT, "tests", "fixtures", "daily_snapshot", "full", "expected.json"),
                  encoding="utf-8") as fh:
            self.doc = json.load(fh)

    def test_schema_takes_skipped_and_refuses_extra_keys(self):
        good = dict(entry("file"), rule="a path component equals a denied name")
        self.assertEqual(schema_check.errors_for(dict(self.doc, skipped=[good]), self.schema), [])
        for bad in (dict(good, path="x"), dict(good, kind="link"), dict(good, reason="OTHER"),
                    {k: v for k, v in good.items() if k != "rule"}, dict(good, rule="a rule"),
                    dict(good, rule="/private/auth.json"), dict(good, scan="inventory")):
            with self.subTest(bad=bad):
                self.assertNotEqual(schema_check.errors_for(dict(self.doc, skipped=[bad]), self.schema), [])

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

    def test_schema_enums_match_what_the_writer_can_emit(self):
        item = self.schema["properties"]["skipped"]["items"]["properties"]
        texts = {wayscribe.safe_rule(r) for r in (path_deny.UNRESOLVED, "a path component equals x",
                                                   "a path component contains y", "z")}
        self.assertEqual(sorted(item["rule"]["enum"]), sorted(texts))
        self.assertEqual(item["scan"]["enum"], ["wayscribe"])


if __name__ == "__main__":
    unittest.main()
