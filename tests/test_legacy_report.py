"""KGD-legacy-earned-cap-line-v1 (LED-47): scripts/legacy_report.py writes reports/legacy-<CT date>.md with the Legacy
earned / 16 spendable line. Synthetic SQLite fixtures, placeholder names only (Goldfix, Testchar, Altchar)."""
import contextlib, io, json, os, sqlite3, sys, tempfile, unittest, unittest.mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "scripts")]
from waypoint import legacy_points as lp  # noqa: E402
try:
    import legacy_report as rep  # noqa: E402
except ImportError:  # tests first: absent at the base commit
    rep = None

AT, NOW, API = "2026-12-10 09:35:36", "2026-12-11T03:00:00Z", "blizzard-api"  # NOW is still Dec 10 in CT
REAL13 = [62006, 62007, 62008, 62012, 62013, 62014, 62018, 62024, 62025, 62026, 62028, 62031, 62032, 62354, 62356]
CH = lp.load()["challenge"]
PAIRS = [sorted(i for i, n in CH.items() if n == c) for c in range(65)]
FIRST = [p[0] for p in PAIRS]
TAIL, HEAD = " earned / 16 spendable (65 possible)", "**Legacy** (paste into the daily report as is)"
UNKNOWN, L13 = f"Legacy: ?{TAIL} (as of unknown)", f"Legacy: 13{TAIL} (as of Dec 10 9:35 AM CT)"


class Case(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(rep, "scripts/legacy_report.py is missing")  # tests first: fails at the base
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db, self.reports = os.path.join(temp.name, "w.db"), os.path.join(temp.name, "reports")

    def make(self, *rows):  # (character id, owner, taken_at, source, ids | None | "missing"); a fresh db each call
        if os.path.exists(self.db): os.remove(self.db)
        con = sqlite3.connect(self.db)
        con.executescript("CREATE TABLE characters(id INTEGER PRIMARY KEY, name TEXT, surname TEXT, owner TEXT);"
                          "CREATE TABLE snapshots(id INTEGER PRIMARY KEY, character_id INTEGER, taken_at TEXT, "
                          "source TEXT, extra_json TEXT);")
        for cid, owner, at, src, ids in rows:
            con.execute("INSERT OR IGNORE INTO characters VALUES(?,?,'Example',?)",
                        (cid, ("Goldfix", "Testchar", "Altchar")[cid - 1], owner))
            extra = {} if ids == "missing" else {"legacy_completed": ids and [{"id": i, "name": "x"} for i in ids]}
            con.execute("INSERT INTO snapshots(character_id, taken_at, source, extra_json) VALUES(?,?,?,?)",
                        (cid, at, src, json.dumps(extra)))
        con.commit(); con.close()

    def put(self, name, data):
        with open(os.path.join(self.reports, name), "wb") as fh: fh.write(data)

    def get(self, path):
        with open(path, "rb") as fh: return fh.read()

    def run_main(self, *extra, now=NOW):
        out, err = io.TextIOWrapper(io.BytesIO(), encoding="utf-8"), io.StringIO()
        with unittest.mock.patch.object(sys, "stdout", out), contextlib.redirect_stderr(err):
            code = rep.main(["--db", self.db, "--reports-dir", self.reports, "--now", now, *extra])
        out.flush()
        return code, out.buffer.getvalue().decode("utf-8"), err.getvalue()

    def line(self, *rows):
        rows and self.make(*rows)
        code, out, err = self.run_main("--stdout")
        self.assertEqual((code, err, out.split("\n")[0], out.count("\n")), (0, "", HEAD, 2))
        return out.split("\n")[1]

    def test_counts_and_overflow(self):
        self.assertEqual(self.line((1, "player", AT, API, REAL13)), L13)  # Explore 62354, 62356 count 0
        self.assertEqual(self.line((1, "player", AT, API, FIRST[:16] + PAIRS[0][1:])), f"Legacy: 16{TAIL} (as of Dec 10 9:35 AM CT)")
        self.assertEqual(self.line((1, "player", AT, API, FIRST[:18])), "Legacy: 18 earned / 16 spendable (65 possible); "
                         "2 more count toward account rewards only (as of Dec 10 9:35 AM CT)")
        self.assertEqual(self.line((1, "player", AT, API, [])), f"Legacy: 0{TAIL} (as of Dec 10 9:35 AM CT)")

    def test_union_newest_as_of_guildmate_ignored(self):
        a, b = FIRST[:5] + [PAIRS[9][0]], FIRST[3:8] + [FIRST[10], PAIRS[9][1]]  # overlap 3-4, pair 9 split
        self.assertEqual(self.line((1, "player", AT, API, a), (2, None, "2026-12-10 21:05:00", API, b),
                                   (3, "guildmate", "2026-12-10 23:59:00", API, FIRST[20:40])), f"Legacy: 10{TAIL} (as of Dec 10 9:05 PM CT)")

    def test_newest_blizzard_row_decides(self):
        old, as_of = (1, "player", "2026-12-09 00:10:00", API, REAL13), " (as of Dec 9 12:10 AM CT)"
        for newer in (None, "missing"):
            self.assertEqual(self.line(old, (1, "player", AT, API, newer)), UNKNOWN)
        self.assertEqual(self.line(old, (1, "player", AT, "pc-inventory", None)), f"Legacy: 13{TAIL}{as_of}")

    def test_floor_when_an_own_character_is_unknown(self):  # Lead 02:26/02:28 CT: table-driven; never a bare floor
        one, floor = (1, "player", AT, API, REAL13), f"Legacy: 13+{TAIL} (1 character unknown) (as of Dec 10 9:35 AM CT)"
        old = (1, "player", "2026-12-09 00:10:00", API, REAL13)
        cases = [  # (rows, extra characters without any snapshot: (id, owner), expected line)
            ([one, (2, "player", AT, API, None)], [], floor),
            ([one, (2, "player", AT, API, "missing")], [], floor),
            ([one], [(2, "player")], floor),  # an own character with no snapshot at all
            ([one], [(2, "player"), (3, "guildmate")], floor),  # a guildmate with no snapshot is not counted
            ([old, (2, "player", AT, API, None)], [], f"Legacy: 13+{TAIL} (1 character unknown) (as of Dec 9 12:10 AM CT)"),
            ([one, (2, "player", AT, API, None), (3, "player", AT, API, "missing")], [],
             f"Legacy: 13+{TAIL} (2 characters unknown) (as of Dec 10 9:35 AM CT)"),
            ([(1, "player", AT, API, FIRST[:18]), (2, "player", AT, API, None)], [], "Legacy: 18+ earned / 16 spendable "
             "(65 possible) (1 character unknown); 2 more count toward account rewards only (as of Dec 10 9:35 AM CT)"),
        ]
        for rows, extra, want in cases:
            with self.subTest(rows=rows, extra=extra):
                self.make(*rows)
                con = sqlite3.connect(self.db)
                con.executemany("INSERT INTO characters VALUES(?,?,'Example',?)",
                                [(cid, ("Goldfix", "Testchar", "Altchar")[cid - 1], owner) for cid, owner in extra])
                con.commit(); con.close()
                self.assertEqual(self.line(), want)

    def test_unknown(self):
        self.assertEqual((self.line(), os.path.exists(self.db)), (UNKNOWN, False))  # missing db: not created
        for row in [(1, "guildmate", AT, API, REAL13), (1, "player", AT, "pc-inventory", REAL13),
                    (1, "player", AT, API, [99999]), (1, "player", AT, API, ["x"]),
                    (1, "player", "2026-12-10T15:35:36Z", API, REAL13)]:  # a UTC-stored value is not assumed
            self.assertEqual(self.line(row), UNKNOWN, row)

    def test_possible_from_allowlist(self):
        small = {**lp.load(), "challenge": {i: n % 7 for i, n in CH.items()}}
        with unittest.mock.patch.object(rep.lp, "load", return_value=small):
            self.assertIn("(7 possible)", self.line((1, "player", AT, API, REAL13)))
        with unittest.mock.patch.object(rep.lp, "load", side_effect=lp.LegacyPointsError("x")):
            self.assertEqual(self.line(), "Legacy: ? earned / 16 spendable (? possible) (as of unknown)")

    def test_file_rerun_stdout_others_untouched(self):
        self.make((1, "player", AT, API, REAL13))
        os.makedirs(self.reports)
        keep = {n: b"keep\r\n" for n in ("daily-2026-12-10.md", "cooldowns-2026-12-10.md")}
        for name, data in keep.items(): self.put(name, data)
        db, want = self.get(self.db), f"{HEAD}\n{L13}\n".encode()
        for _ in range(2):
            self.assertEqual(self.run_main(), (0, "", ""))
            self.assertEqual(self.get(os.path.join(self.reports, "legacy-2026-12-10.md")), want)
        self.assertEqual(self.run_main("--stdout", now="2026-12-20T12:00:00Z"), (0, want.decode(), ""))
        self.assertEqual(sorted(os.listdir(self.reports)), sorted([*keep, "legacy-2026-12-10.md"]))
        for name, data in [*keep.items(), (self.db, db)]:
            self.assertEqual(self.get(name if name == self.db else os.path.join(self.reports, name)), data)

    def test_bad_now_or_argument(self):
        for now in ("2026-12-10 15:39", "nope", self.db):
            self.assertEqual(self.run_main(now=now), (2, "", "legacy_report: FAILED: --now must be UTC like "
                                                            "2026-12-10T15:39:00Z, 1970 to 2106\n"))
        self.assertEqual(self.run_main("--bogus"), (2, "", "legacy_report: FAILED: bad or missing argument value\n"))
        self.assertFalse(os.path.exists(self.reports))


if __name__ == "__main__":
    unittest.main()
