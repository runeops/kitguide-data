"""KGD-cooldowns-report-wiring-v1: scripts/cooldowns_report.py writes the daily report's cooldown section to
reports/cooldowns-<CT date>.md from the landed cooldown_timers block(), with the Salt Shaker 71 h duration labelled a
saved cooldown, not confirmed (Lead 00:01 CT Dec 11). Synthetic names only (Goldfix, Testchar)."""
import contextlib, importlib, io, json, os, shutil, subprocess, sys, tempfile, types, unittest, unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, ROOT, os.path.join(ROOT, "scripts")]

import test_cooldown_timers as tct  # noqa: E402  (snapshot builders and the zoneinfo formatter)
try:
    import cooldowns_report as rep  # noqa: E402
except ImportError:  # tests first: absent at the base commit
    rep = None

FIX = os.path.join(HERE, "fixtures", "cooldowns_report")
NOW = tct.NOW  # Thu Dec 10, 9:39 AM CT
HEAD = "**Cooldowns** (paste into the daily report as is)"
LABEL = " (71 h saved cooldown, not confirmed)"
NOW_EPOCH = 1796917140


class Case(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(rep, "scripts/cooldowns_report.py is missing")  # tests first: fails at the base
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.snaps, self.reports = os.path.join(temp.name, "snaps"), os.path.join(temp.name, "reports")
        os.mkdir(self.snaps)

    def put(self, date, *people, raw=None):
        with open(os.path.join(self.snaps, f"{date}.json"), "wb") as fh:
            fh.write(raw if raw is not None else json.dumps(tct.snap(date, *people)).encode("utf-8"))

    def run_main(self, *extra, folder=None, now=NOW, module=None):
        out, err = io.TextIOWrapper(io.BytesIO(), encoding="utf-8"), io.StringIO()
        argv = ["--snapshots-dir", folder or self.snaps, *([] if module else ["--reports-dir", self.reports]),
                *(["--now", now] if now else []), *extra]
        with unittest.mock.patch.object(sys, "stdout", out), contextlib.redirect_stderr(err):
            code = (module or rep).main(argv)
        out.flush()
        return code, out.buffer.getvalue(), err.getvalue()

    def section(self, *extra, folder=None, now=NOW):
        code, raw, err = self.run_main("--stdout", *extra, folder=folder, now=now)
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(raw.endswith(b"\n") and b"\r" not in raw)
        return raw

    def check_label(self, folder=None, now=NOW, days=7):
        """Only the heading line and the Salt Shaker suffix differ from block(); returns the output lines."""
        block = rep.ctm.block(folder or self.snaps, rep.ctm.epoch(now), days)
        lines = self.section("--days", str(days), folder=folder, now=now).decode("utf-8").split("\n")
        self.assertEqual((lines[0], lines[-1], len(lines)), (HEAD, "", len(block) + 2))
        for got, base in zip(lines[1:-1], block):
            if "Salt Shaker" not in base:
                self.assertEqual(got, base)  # byte-identical to block(), whatever text the line holds
            else:  # text rule (Lead 01:20 CT Dec 11): the suffix exactly once, at the end
                self.assertEqual((got.endswith(LABEL), got.count(LABEL)), (True, 1))
                if LABEL not in base:
                    self.assertEqual(got, base + LABEL)
        return lines


class Golden(Case):
    def test_fixture_folder_gives_expected_bytes_in_the_file_and_on_stdout(self):
        with open(os.path.join(FIX, "expected.md"), "rb") as fh:
            expected = fh.read()
        self.assertEqual(self.section(folder=FIX), expected)
        self.assertEqual(self.run_main(folder=FIX), (0, b"", ""))  # success prints nothing
        self.assertEqual(os.listdir(self.reports), ["cooldowns-2026-12-10.md"])
        with open(os.path.join(self.reports, "cooldowns-2026-12-10.md"), "rb") as fh:
            self.assertEqual(fh.read(), expected)

    def test_cooldown_timers_cli_is_byte_identical_to_the_base(self):
        for folder, name in ((FIX, "expected-timers.txt"), (tct.FIX, "expected.txt")):
            with open(os.path.join(folder, name), "rb") as fh:
                self.assertEqual(self.run_main(folder=folder, module=rep.ctm), (0, fh.read(), ""))

    def test_no_cached_or_path_shadowing_module_is_ever_used(self):
        """Review 2 H1: a module cached as 'cooldown_timers' whose __file__ claims the landed path, and a
        cooldown_timers.py earlier on sys.path, are both ignored; sys.modules and sys.path are left as they were."""
        landed = os.path.join(ROOT, "scripts", "cooldown_timers.py")
        fake = types.ModuleType("cooldown_timers")
        fake.__file__, fake.block = landed, lambda *a: ["- Salt Shaker: fake"]
        decoy = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, decoy)
        with open(os.path.join(decoy, "cooldown_timers.py"), "w", encoding="utf-8") as fh:
            fh.write("def block(*a):\n    return ['- Salt Shaker: decoy']\n")
        saved = {name: sys.modules.get(name) for name in ("cooldown_timers", "cooldowns_report")}
        self.addCleanup(lambda: [sys.modules.pop(n, None) if m is None else sys.modules.__setitem__(n, m)
                                 for n, m in saved.items()])
        self.addCleanup(lambda: decoy in sys.path and sys.path.remove(decoy))
        sys.path.insert(0, decoy)
        path, sys.modules["cooldown_timers"] = list(sys.path), fake
        sys.modules.pop("cooldowns_report", None)
        fresh = importlib.import_module("cooldowns_report")
        self.assertIs(sys.modules["cooldown_timers"], fake)
        self.assertEqual(sys.path, path)
        for module in (fresh.ctm, fresh.load_timers()):
            self.assertEqual((module.__file__, module.block.__code__.co_filename), (landed, landed))
        out = "\n".join(fresh.ctm.block(FIX, NOW_EPOCH, 7))
        self.assertNotIn("fake", out)
        self.assertNotIn("decoy", out)

    def test_imports_the_landed_file_and_uses_its_block(self):
        self.assertEqual(os.path.normcase(os.path.abspath(rep.ctm.__file__)),
                         os.path.normcase(os.path.join(ROOT, "scripts", "cooldown_timers.py")))
        fake = ["Profession cooldowns (x)", "- Salt Shaker: unknown (y)", "- Arcanite: z", "foot"]
        with unittest.mock.patch.object(rep.ctm, "block", return_value=fake) as block:
            raw = self.section("--days", "3")
        block.assert_called_once_with(self.snaps, NOW_EPOCH, 3)
        self.assertEqual(raw.decode(), "\n".join([HEAD, fake[0], fake[1] + LABEL, *fake[2:]]) + "\n")


class Cases(Case):
    def test_pending_ready_times_are_ct_as_cooldown_timers_prints_them(self):
        lines = self.check_label(folder=FIX)
        self.assertEqual(lines[3], f"- Goldfix: Salt Shaker: ready {tct.ct_fmt(tct.SALT)}{LABEL}")
        self.assertIn(f"Arcanite: ready {tct.ct_fmt(tct.ARC)} (shares", lines[2])

    def test_stale_flag_is_kept_and_same_day_is_not_stale(self):
        self.assertIn("snapshot 2026-12-09, older than today; stale if used since", self.check_label(folder=FIX)[1])
        self.put("2026-12-10", tct.person("Goldfix", [tct.arc(), tct.salt()]))
        self.assertNotIn("stale", self.check_label()[1])

    def test_unknown_cases_stay_unknown_and_never_ready(self):
        offline = self.check_label(folder=FIX, days=0)
        why = "unknown (no snapshot with character data in the last 0 days)"
        self.assertEqual(offline[2:4], [f"- Transmute: Arcanite: {why}", f"- Salt Shaker: {why}{LABEL}"])
        null = self.check_label(folder=FIX, now="2026-12-08T15:39:00Z")
        self.assertEqual(null[2:4], ["- Goldfix: Transmute: Arcanite: unknown (not saved by Mastercraft)",
                                     f"- Goldfix: Salt Shaker: unknown (not saved by Mastercraft){LABEL}"])
        self.assertTrue(null[5].startswith("- Testchar: Salt Shaker: unknown (Mastercraft saved no cooldowns"))
        self.put("2026-12-10", tct.person("Goldfix", [tct.arc()]))
        self.assertEqual(self.check_label()[3], f"- Goldfix: Salt Shaker: unknown (not saved by Mastercraft){LABEL}")
        for lines in (offline, null):
            self.assertNotIn("ready", "\n".join(lines[2:-2]))

    def test_every_status_form_and_a_unicode_name_get_the_label(self):
        self.put("2026-12-10", tct.person("Goldfix", [tct.arc(0), tct.salt(0, scanned=None)]),
                 tct.person("Tëstchar", [tct.arc(NOW_EPOCH), tct.salt(NOW_EPOCH - 3600)]))
        lines = self.check_label()
        self.assertEqual(lines[3], f"- Goldfix: Salt Shaker: ready as of the last save, save time unknown{LABEL}")
        self.assertEqual(lines[5], f"- Tëstchar: Salt Shaker: ready since {tct.ct_fmt(NOW_EPOCH - 3600)} "
                                   f"(as of the Wed Dec 9, 2:14 AM CT save){LABEL}")
        self.run_main()
        with open(os.path.join(self.reports, "cooldowns-2026-12-10.md"), "rb") as fh:
            self.assertIn("Tëstchar".encode("utf-8"), fh.read())

    def test_suffix_in_a_null_cooldowns_reason_ends_once_on_salt_shaker_and_arcanite_is_block(self):
        for why in ("Kept" + LABEL, "Kept" + LABEL[:6] + LABEL + LABEL[6:]):  # once, then a copy inside a copy
            with self.subTest(why=why):
                self.put("2026-12-10", tct.person("Goldfix", None, why))
                block, lines = rep.ctm.block(self.snaps, NOW_EPOCH, 7), self.check_label()
                self.assertEqual(lines[2:4], [block[1], f"- Goldfix: Salt Shaker: unknown (Kept){LABEL}"])
                self.assertEqual(block[1], f"- Goldfix: Transmute: Arcanite: unknown ({why})")


class Files(Case):
    def test_rerun_same_bytes_same_file_stdout_writes_nothing_and_daily_untouched(self):
        os.mkdir(self.reports)
        daily = os.path.join(self.reports, "daily-2026-12-10.md")
        with open(daily, "wb") as fh:
            fh.write(b"daily report \xc3\xa9\r\n")
        before = (os.stat(daily).st_mtime_ns, b"daily report \xc3\xa9\r\n")
        self.assertEqual(self.section(folder=FIX), self.section(folder=FIX))
        self.assertEqual(os.listdir(self.reports), ["daily-2026-12-10.md"])  # --stdout wrote nothing
        target = os.path.join(self.reports, "cooldowns-2026-12-10.md")
        outputs = []
        for _ in range(2):
            self.assertEqual(self.run_main(folder=FIX), (0, b"", ""))
            with open(target, "rb") as fh:
                outputs.append(fh.read())
        self.assertEqual(outputs, [self.section(folder=FIX)] * 2)
        self.assertEqual(sorted(os.listdir(self.reports)), ["cooldowns-2026-12-10.md", "daily-2026-12-10.md"])
        with open(daily, "rb") as fh:
            self.assertEqual((os.stat(daily).st_mtime_ns, fh.read()), before)

    def test_file_date_is_the_ct_date_of_now_and_the_folder_is_created(self):
        self.assertFalse(os.path.exists(self.reports))
        self.assertEqual(self.run_main(folder=FIX, now="2026-12-11T05:30:00Z")[0], 0)  # Dec 10, 11:30 PM CT
        self.assertEqual(os.listdir(self.reports), ["cooldowns-2026-12-10.md"])

    def test_failed_replace_keeps_the_old_file_and_leaves_no_temp(self):
        self.assertEqual(self.run_main(folder=FIX)[0], 0)
        with unittest.mock.patch.object(rep.gfs, "replace", side_effect=PermissionError(13, "x", self.reports)):
            code, out, err = self.run_main(folder=FIX, now="2026-12-08T15:39:00Z")
        self.assertEqual((code, out), (2, b""))
        self.assertEqual(err, "cooldowns_report: FAILED: cannot write the report file (PermissionError)\n")
        self.assertEqual(os.listdir(self.reports), ["cooldowns-2026-12-10.md"])
        made, mkstemp = [], rep.gfs.mkstemp
        spy = lambda *a, **k: made.append(mkstemp(*a, **k)) or made[-1]  # noqa: E731
        with unittest.mock.patch.object(rep.gfs, "mkstemp", spy), \
                unittest.mock.patch.object(rep.os, "fdopen", side_effect=OSError(28, "x", self.reports)):
            code, out, err = self.run_main(folder=FIX)  # a failed write unlinks its temp file too
        self.assertEqual((code, out), (2, b""))
        self.assertEqual(err, "cooldowns_report: FAILED: cannot write the report file (OSError)\n")
        self.assertRaises(OSError, os.fstat, made[0][0])  # CI fix 2: fd closed, else Windows cannot unlink the temp
        self.assertEqual(os.listdir(self.reports), ["cooldowns-2026-12-10.md"])

    @unittest.skipUnless(shutil.which("git") and os.path.exists(os.path.join(ROOT, ".git")), "needs a git checkout")
    def test_default_report_file_is_gitignored(self):
        """Lead 00:21 CT Dec 11: the file holds character data and must never be committed."""
        done = subprocess.run(["git", "check-ignore", "-q", "reports/cooldowns-2026-12-10.md"], cwd=ROOT)
        self.assertEqual(done.returncode, 0)


class Errors(Case):
    def test_bad_input_exits_2_with_one_fixed_line_naming_no_path(self):
        bad_now = "cooldowns_report: FAILED: --now must be UTC like 2026-12-10T15:39:00Z, 1970 to 2106\n"
        bad_days = "cooldowns_report: FAILED: --days must be a whole number, 0 to 99999\n"
        cases = [((), "2026-12-10 15:39", bad_now), ((), "9999-12-31T00:00:00Z", bad_now),
                 (("--days", "x"), NOW, bad_days), (("--days", "-1"), NOW, bad_days), (("--days", "1.5"), NOW, bad_days),
                 (("--days", "9" * 4301), NOW, bad_days), (("--days", "100000"), NOW, bad_days)]  # review 1 H2
        bad_arg = "cooldowns_report: FAILED: bad or missing argument value (see --help)\n"  # review 2 H2
        cases += [(("--days", "--stdout"), NOW, bad_arg), (("--days",), NOW, bad_arg), (("--now",), None, bad_arg),
                  (("--now", "--stdout"), None, bad_arg), (("--bogus", self.snaps), NOW, bad_arg)]
        for extra, now, want in cases:
            with self.subTest(extra=extra, now=now):
                self.assertEqual(self.run_main(*extra, now=now), (2, b"", want))
        self.put("2026-12-10", raw=b"{not json")
        self.assertEqual(self.run_main(), (2, b"", "cooldowns_report: FAILED: a snapshot file is unreadable or "
                                                    "not valid JSON\n"))
        code, out, err = self.run_main(folder=os.path.join(self.snaps, "absent"))
        self.assertEqual((code, out, err), (2, b"", "cooldowns_report: FAILED: cannot list the snapshots folder "
                                                    "(FileNotFoundError)\n"))
        self.assertFalse(os.path.exists(self.reports))

    def test_guarded_main_not_in_pc_bundle_and_doc_facts(self):
        self.assertTrue(hasattr(rep.main, "__wrapped__"))  # exits_2_on_denial (functools.wraps)
        with open(os.path.join(ROOT, "scripts", "build_pc_bundle.py"), encoding="utf-8") as fh:
            self.assertNotIn("cooldowns_report", fh.read())
        with open(os.path.join(ROOT, "docs", "cooldowns-report.md"), encoding="utf-8") as fh:
            doc = fh.read()
        for fact in (HEAD, LABEL.strip(), "reports/cooldowns-", "--stdout", "--now", "--days", "--reports-dir",
                     "older than today; stale if used since", "unknown (", "daily-", "cooldown-timers.md"):
            self.assertIn(fact, doc)


if __name__ == "__main__":
    unittest.main()
