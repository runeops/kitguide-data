"""KGD-profession-cooldowns-v1: scripts/cooldown_timers.py prints Transmute: Arcanite and Salt Shaker ready times
from the newest daily snapshot with character data, in America/Chicago. Synthetic names only (Goldfix, Testchar)."""
import builtins, contextlib, copy, io, json, os, socket, subprocess, sys, tempfile, unittest, unittest.mock
from datetime import datetime
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, ROOT, os.path.join(ROOT, "scripts")]

from waypoint.sv_characters import ct_time  # noqa: E402
try:
    import cooldown_timers as ctm  # noqa: E402
except ImportError:  # tests first: absent at the base commit
    ctm = None

FIX = os.path.join(HERE, "fixtures", "cooldown_timers")
CT = ZoneInfo("America/Chicago")
NOW = "2026-12-10T15:39:00Z"  # Thu Dec 10, 9:39 AM CT
SAVE = "2026-12-09 02:14 CT"
ARC, FTE, SALT = 1796965320, 1796965320, 1797048480  # Thu Dec 10 11:02 PM, same, Fri Dec 11 10:08 PM CT
FOOT = "Ready times are as saved at the last logout or /reload; a use after that is not recorded."

def ct_fmt(epoch):  # independent of the script: zoneinfo directly
    t = datetime.fromtimestamp(epoch, CT)
    return f"{t:%a %b} {t.day}, {t.hour % 12 or 12}:{t:%M %p} CT"

def entry(name, at, spell=17187, item=None, group="310", dur=169200, scanned=SAVE):
    return {"spell_id": spell, "item_id": item, "name": name, "shared_group": group, "ready_at": at,
            "ready_at_ct": ct_time(at) if type(at) is int and at > 0 else None, "dur": dur,
            "source": "Mastercraft", "scanned_at": scanned, "time_basis": "character_updated"}

def arc(at=ARC, **kw):
    return entry("Transmute: Arcanite", at, **kw)

def salt(at=SALT, **kw):
    return entry("Salt Shaker", at, **{"spell": None, "item": 15846, "group": None, "dur": 255600} | kw)

def person(name, cooldowns, why=None):
    return {"slug": name.lower() + "-test", "name": name, "surname": "", "display_name": name,
            "cooldowns": cooldowns, "missing": {"cooldowns": why} if why else {}}

def snap(date, *people, version=6):
    return {"format": "waypoint-daily-snapshot", "schema_version": version, "date": date, "pc_status": "ok",
            "pc_reason": None, "timezone": "America/Chicago", "characters": list(people)}


class Case(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(ctm, "scripts/cooldown_timers.py is missing")  # tests first: fails at the base
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = temp.name

    def put(self, date, doc):
        with open(os.path.join(self.dir, f"{date}.json"), "wb") as fh:
            fh.write(doc if isinstance(doc, bytes) else json.dumps(doc).encode("utf-8"))

    def run_main(self, folder=None, now=NOW, *extra):
        out, err = io.TextIOWrapper(io.BytesIO(), encoding="utf-8"), io.StringIO()
        argv = ["--snapshots-dir", folder or self.dir, *(["--now", now] if now else []), *extra]
        with unittest.mock.patch.object(sys, "stdout", out), contextlib.redirect_stderr(err):
            code = ctm.main(argv)
        out.flush()
        return code, out.buffer.getvalue(), err.getvalue()

    def lines(self, *args):
        code, raw, err = self.run_main(None, *args)
        self.assertEqual((code, err), (0, ""))
        return raw.decode("utf-8").split("\n")


class Golden(Case):
    def test_fixture_folder_matches_expected_bytes(self):
        with open(os.path.join(FIX, "expected.txt"), "rb") as fh:
            expected = fh.read()
        code, raw, err = self.run_main(FIX)
        self.assertEqual((code, err, raw), (0, "", expected))
        self.assertNotIn(b"\r", raw)

    def test_offline_today_falls_back_to_the_newest_earlier_day_with_data(self):
        with open(os.path.join(FIX, "2026-12-10.json"), encoding="utf-8") as fh:
            offline = json.load(fh)
        self.assertEqual((offline["characters"], offline["pc_status"]), ([], "offline"))
        head = self.run_main(FIX)[1].decode().split("\n")[0]
        self.assertIn("snapshot 2026-12-09, older than today; stale if used since", head)
        self.assertIn("saved Wed Dec 9, 2:14 AM CT", head)

    def test_same_day_snapshot_is_not_marked_stale(self):
        self.put("2026-12-10", snap("2026-12-10", person("Goldfix", [arc(), salt()])))
        self.assertNotIn("stale", self.lines()[0])

    def test_no_day_with_data_within_days_prints_both_unknown_and_exits_0(self):
        self.put("2026-12-10", snap("2026-12-10"))
        self.put("2026-12-09", snap("2026-12-09", person("Goldfix", [arc(), salt()])))
        self.put("2026-12-11", snap("2026-12-11", person("Goldfix", [arc(), salt()])))  # future: never read
        why = "unknown (no snapshot with character data in the last 0 days)"
        out = self.lines(NOW, "--days", "0")
        self.assertEqual(out[1:3], [f"- Transmute: Arcanite: {why}", f"- Salt Shaker: {why}"])
        self.assertNotIn("ready", "\n".join(out[:3]))


class Status(Case):
    def test_pending_lines_match_zoneinfo_and_name_the_shared_timer(self):
        fte = entry("Transmute: Fire to Earth", FTE, spell=17560)
        self.put("2026-12-10", snap("2026-12-10", person("Goldfix", [salt(), fte, arc()])))
        out = self.lines()
        self.assertEqual(out[1], f"- Goldfix: Transmute: Arcanite: ready {ct_fmt(ARC)} "
                                 "(shares a timer with Transmute: Fire to Earth)")
        self.assertEqual(out[2], f"- Goldfix: Salt Shaker: ready {ct_fmt(SALT)}")
        self.assertEqual((ct_fmt(ARC), ct_fmt(SALT)), ("Thu Dec 10, 11:02 PM CT", "Fri Dec 11, 10:08 PM CT"))

    def test_ready_at_0_is_ready_as_of_the_save_never_ready_now(self):
        self.put("2026-12-10", snap("2026-12-10", person("Goldfix", [arc(0), salt(0, scanned=None)])))
        out = self.lines()
        self.assertEqual(out[1], "- Goldfix: Transmute: Arcanite: ready as of the Wed Dec 9, 2:14 AM CT save")
        self.assertEqual(out[2], "- Goldfix: Salt Shaker: ready as of the last save, save time unknown")
        self.assertNotIn("ready now", "\n".join(out))

    def test_passed_ready_at_is_ready_since_as_of_the_save(self):
        now = 1796917140  # NOW as an epoch; one entry exactly at now
        self.put("2026-12-10", snap("2026-12-10", person("Goldfix", [arc(now), salt(now - 3600)])))
        out = self.lines()
        self.assertEqual(out[1], f"- Goldfix: Transmute: Arcanite: ready since {ct_fmt(now)} "
                                 "(as of the Wed Dec 9, 2:14 AM CT save)")
        self.assertEqual(out[2], f"- Goldfix: Salt Shaker: ready since {ct_fmt(now - 3600)} "
                                 "(as of the Wed Dec 9, 2:14 AM CT save)")
        self.assertNotIn("ready now", "\n".join(out))

    def test_duration_never_changes_a_time(self):
        self.put("2026-12-10", snap("2026-12-10", person("Goldfix", [arc(), salt()])))
        first = self.run_main()[1]
        self.put("2026-12-10", snap("2026-12-10", person("Goldfix", [arc(dur=None), salt(dur=1)])))
        self.assertEqual(self.run_main()[1], first)

    def test_dst_both_sides_use_the_right_ct_offset_and_never_utc(self):
        cases = {1805009400: "Sun Mar 14, 1:30 AM CT", 1805013000: "Sun Mar 14, 3:30 AM CT",  # 07:30Z, 08:30Z
                 1825569000: "Sun Nov 7, 1:30 AM CT", 1825576200: "Sun Nov 7, 2:30 AM CT"}  # 06:30Z, 08:30Z
        for epoch, want in cases.items():
            with self.subTest(epoch):
                self.assertEqual(ct_fmt(epoch), want)
                self.put("2027-03-13", snap("2027-03-13", person("Goldfix", [arc(epoch), salt()])))
                out = "\n".join(self.lines("2027-03-13T12:00:00Z"))
                self.assertIn(f"Arcanite: ready {want}", out)
                self.assertEqual([bad for bad in ("UTC", "GMT", "Z ", "+00:00") if bad in out], [])


class Unknown(Case):
    def test_all_null_cooldowns_use_the_missing_reason(self):
        self.put("2026-12-10", snap("2026-12-10", person("Testchar", None, "No table saved (on logout)."),
                                    person("Goldfix", None)))
        out = self.lines()
        self.assertIn("save time unknown", out[0])
        self.assertEqual(out[1:5], ["- Goldfix: Transmute: Arcanite: unknown (not saved by Mastercraft)",
                                    "- Goldfix: Salt Shaker: unknown (not saved by Mastercraft)",
                                    "- Testchar: Transmute: Arcanite: unknown (No table saved (on logout))",
                                    "- Testchar: Salt Shaker: unknown (No table saved (on logout))"])

    def test_null_characters_are_skipped_when_another_has_a_target(self):
        self.put("2026-12-10", snap("2026-12-10", person("Testchar", None, "x."), person("Goldfix", [arc()])))
        self.assertNotIn("Testchar", "\n".join(self.lines()))

    def test_target_missing_from_a_list_is_not_saved_and_never_ready(self):
        self.put("2026-12-10", snap("2026-12-10", person("Goldfix", [arc(0)])))
        self.assertEqual(self.lines()[2], "- Goldfix: Salt Shaker: unknown (not saved by Mastercraft)")

    def test_malformed_entries_are_unreadable(self):
        bad = {"string": arc() | {"ready_at": "soon"}, "float": arc() | {"ready_at": 1.5}, "bool": arc(True),
               "negative": arc(-1), "past 2**32": arc(2 ** 32), "ct mismatch": arc() | {"ready_at_ct": "x"},
               "scanned type": arc(scanned=5), "scanned text": arc(scanned="yesterday"),
               "scanned date": arc(scanned="2026-13-40 02:14 CT"), "list": {"spell_id": 17187, "ready_at": []}}
        for label, item in bad.items():
            with self.subTest(label):
                self.put("2026-12-10", snap("2026-12-10", person("Goldfix", [17187, item, salt()])))
                self.assertEqual(self.lines()[1], "- Goldfix: Transmute: Arcanite: unknown (unreadable)")
        self.put("2026-12-10", snap("2026-12-10", person("Goldfix", {"17187": arc()})))
        self.assertEqual(self.lines()[1:3], ["- Goldfix: Transmute: Arcanite: unknown (unreadable)",
                                             "- Goldfix: Salt Shaker: unknown (unreadable)"])
        self.put("2026-12-10", snap("2026-12-10", person("Goldfix", [arc(), arc(0), salt()])))
        self.assertEqual(self.lines()[1], "- Goldfix: Transmute: Arcanite: unknown (saved more than once)")

    def test_unsupported_schema_version_is_unknown_and_named(self):
        for version in (4, 7, True, 6.0):
            with self.subTest(version):
                self.put("2026-12-10", snap("2026-12-10", person("Goldfix", [arc(), salt()]), version=version))
                out = self.lines()
                why = f"unknown (snapshot is not a waypoint-daily-snapshot v5 or v6: schema_version {version!r})"
                self.assertEqual(out[1:3], [f"- Transmute: Arcanite: {why}", f"- Salt Shaker: {why}"])
        self.put("2026-12-10", snap("2026-12-10", person("Goldfix", [arc(), salt()]), version=5))
        self.assertIn("Arcanite: ready", self.lines()[1])

    def test_invalid_json_exits_2_with_fixed_text_and_no_path(self):
        for raw in (b"{not json", b'{"a": 1, "a": 2}', b'{"x": NaN}', b"\xff\xfe{"):
            with self.subTest(raw):
                self.put("2026-12-10", raw)
                code, out, err = self.run_main()
                self.assertEqual((code, out), (2, b""))
                self.assertEqual(err, "cooldown_timers: FAILED: a snapshot file is unreadable or not valid JSON\n")
                self.assertNotIn(self.dir, err)

    def test_bad_now_and_missing_folder_exit_2_with_one_line(self):
        for now in ("2026-12-10 15:39", "yesterday", "9999-12-31T00:00:00Z"):
            code, out, err = self.run_main(None, now)
            self.assertEqual((code, out, err), (2, b"", "cooldown_timers: FAILED: --now must be UTC like "
                                                        "2026-12-10T15:39:00Z, 1970 to 2106\n"))
        code, out, err = self.run_main(os.path.join(self.dir, "absent"))
        self.assertEqual((code, out, err.count("\n")), (2, b"", 1))
        self.assertNotIn(self.dir, err)


class Stable(Case):
    def test_twice_and_reordered_give_identical_bytes(self):
        people = [person("Testchar", [salt(0), arc()]), person("Goldfix", [arc(0), entry("Transmute: Fire to "
                  "Earth", 0, spell=17560), salt()]), person("Goldfix", [salt(1)])]
        self.put("2026-12-10", snap("2026-12-10", *people))
        first, second = self.run_main()[1], self.run_main()[1]
        flipped = [p | {"cooldowns": p["cooldowns"][::-1]} for p in copy.deepcopy(people)[::-1]]
        self.put("2026-12-10", snap("2026-12-10", *flipped))
        self.assertEqual((first, second), (self.run_main()[1], first))
        labels = [line.split(":")[0] for line in first.decode().split("\n")[1:7]]
        self.assertEqual(labels, ["- Goldfix"] * 4 + ["- Testchar"] * 2)

    def test_read_only_no_network_no_process(self):
        before = {n: os.stat(os.path.join(FIX, n)).st_mtime_ns for n in os.listdir(FIX)}
        modes, real_open = [], builtins.open

        def spy(path, mode="r", *a, **k):
            modes.append(mode)
            return real_open(path, mode, *a, **k)

        no = unittest.mock.Mock(side_effect=AssertionError("not allowed"))
        with unittest.mock.patch.object(builtins, "open", spy), unittest.mock.patch.object(socket, "socket", no), \
                unittest.mock.patch.object(subprocess, "Popen", no), unittest.mock.patch.object(os, "system", no):
            code = self.run_main(FIX)[0]
        self.assertEqual((code, set(modes)), (0, {"rb"}))
        self.assertEqual({n: os.stat(os.path.join(FIX, n)).st_mtime_ns for n in os.listdir(FIX)}, before)

    def test_guarded_main_not_in_pc_bundle_and_doc_facts(self):
        self.assertTrue(hasattr(ctm.main, "__wrapped__"))  # exits_2_on_denial (functools.wraps)
        with open(os.path.join(ROOT, "scripts", "build_pc_bundle.py"), encoding="utf-8") as fh:
            self.assertNotIn("cooldown_timers", fh.read())
        with open(os.path.join(ROOT, "docs", "cooldown-timers.md"), encoding="utf-8") as fh:
            doc = fh.read()
        for fact in ("71 h (255600 s)", "3 days", "unconfirmed", "47 h (169200 s)", "--now", "--days",
                     "older than today; stale if used since", "unknown (", "ready since", "ready as of the"):
            self.assertIn(fact, doc)


if __name__ == "__main__":
    unittest.main()
