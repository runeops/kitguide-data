"""T-004: Rugged Leather 8170 + Cured Rugged Hide 15407 in the us-111 fetch, ah_prices rows, report line.

No network (fake opener) and temp databases only, never the real waypoint.db.
"""
import copy, io, json, os, shutil, sqlite3, sys, tempfile, unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from waypoint import ah_prices, ah_writs, leather_prices as lp  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "leather_prices")
SNAP = os.path.join(FIX, "snapshot-2026-11-23.json")
PRICES = os.path.join(FIX, "us-111-leather.json")
NO_HIDE = os.path.join(FIX, "us-111-no-hide.json")
WRONG = os.path.join(FIX, "us-110-wrong-house.json")
SCHEMA_SQL = os.path.join(ROOT, "db", "schema.sql")
AS_OF = "2026-11-23T20:08:00Z"


def make_db(path):
    con = sqlite3.connect(path)
    with open(SCHEMA_SQL, encoding="utf-8") as fh:
        con.executescript(fh.read())
    # Historical rows like the live table: us-110 / us-all only (a stale 8170 among them).
    con.executemany("INSERT INTO ah_prices(item_id,house,scanned_at,min_buyout,market_value,quantity,source,fetched_at) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    [(8170, "us-110", "2026-11-23 01:25", 95, 110, 300, "forever-ah", "2026-11-23 01:25:00"),
                     (8170, "us-all", "2026-11-23 01:25", 90, 105, 2000, "forever-ah", "2026-11-23 01:25:00"),
                     (3383, "us-110", "2026-11-23 02:25", 700, 800, 4, "forever-ah", "2026-11-23 02:25:00")])
    con.commit()
    con.close()


def rows(path):
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT id,item_id,house,scanned_at,min_buyout,market_value,avg_7d,quantity,source,fetched_at "
                           "FROM ah_prices ORDER BY id").fetchall()
    finally:
        con.close()


class Resp(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False


def fake_opener(listed, house_id=111):
    """listed: {item_id: (min, median, qty)}; anything else comes back unlisted (no current price)."""
    calls = []

    def opener(req, timeout=None):
        url = req.full_url
        calls.append(url)
        if url.endswith("/houses"):
            body = [{"house_key": 2, "region": "us", "house_id": 110, "house_type": "real"},
                    {"house_key": 3, "region": "us", "house_id": 111, "house_type": "real"}]
        else:
            ids = [int(i) for i in url.split("ids=")[1].split("&")[0].split(",")]
            rows_ = []
            for i in ids:
                if i in listed:
                    m, med, q = listed[i]
                    rows_.append({"item": {"item_id": i}, "current": {"min_unit": m, "median_unit": med, "quantity": q}})
                elif i % 7 == 0:  # some unlisted items still come back as a row with no current price
                    rows_.append({"item": {"item_id": i}, "current": {"min_unit": None, "quantity": 0}})
            body = {"house": {"house_id": house_id, "region": "us"}, "as_of": AS_OF, "total": len(rows_), "rows": rows_}
        return Resp(json.dumps(body).encode())
    return opener, calls


def ids_in(calls):
    out = set()
    for u in calls:
        if "ids=" in u:
            out |= {int(i) for i in u.split("ids=")[1].split("&")[0].split(",")}
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "test.db")
        make_db(self.db)
        self.out = os.path.join(self.tmp, "cache", "us-111-latest.json")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def main(self, *argv, opener=None):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = ah_prices.main(list(argv), opener=opener, sleep=lambda s: None)
        return code, out.getvalue(), err.getvalue()


class FetchIds(unittest.TestCase):
    def test_ids_are_writs_plus_leather(self):
        ids = ah_prices.fetch_ids()
        self.assertIn(8170, ids); self.assertIn(15407, ids)
        writ_ids = set(ah_writs.price_ids(ah_writs.load_writs()))
        self.assertEqual(set(ids), writ_ids | {8170, 15407})
        self.assertEqual(ids, sorted(ids))

    def test_leather_ids_fixed(self):
        self.assertEqual(ah_prices.LEATHER, {8170: "Rugged Leather", 15407: "Cured Rugged Hide"})


class FetchAndAppend(Base):
    def test_cache_has_both_and_rows_are_us111(self):
        before = rows(self.db)
        opener, calls = fake_opener({8170: (120, 150, 840), 15407: (271050, 285000, 12), 3383: (650, 700, 9)})
        code, out, err = self.main("--out", self.out, "--db", self.db, opener=opener)
        self.assertEqual(code, 0, err)
        self.assertTrue({8170, 15407} <= ids_in(calls))
        doc, _ = ah_prices.load_prices(self.out)
        self.assertEqual((doc["house"], doc["house_id"], doc["house_key"]), ("us-111", 111, 3))
        self.assertEqual(doc["prices"]["8170"], {"min_unit": 120, "median_unit": 150, "quantity": 840})
        self.assertEqual(doc["prices"]["15407"], {"min_unit": 271050, "median_unit": 285000, "quantity": 12})
        self.assertIn("Forever AH", doc["source"]); self.assertIn("Blizzard Battle.net API", doc["source"])
        after = rows(self.db)
        self.assertEqual(after[:len(before)], before)  # history untouched
        new = after[len(before):]
        self.assertEqual(sorted((r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8]) for r in new),
                         [(3383, "us-111", AS_OF, 650, 700, None, 9, "forever-ah"),
                          (8170, "us-111", AS_OF, 120, 150, None, 840, "forever-ah"),
                          (15407, "us-111", AS_OF, 271050, 285000, None, 12, "forever-ah")])
        self.assertIn("3 rows appended", out)

    def test_missing_listing_is_omitted_not_zero(self):
        opener, _ = fake_opener({8170: (120, 150, 840)})  # 15407 not listed
        code, _, err = self.main("--out", self.out, "--db", self.db, opener=opener)
        self.assertEqual(code, 0, err)
        doc, _ = ah_prices.load_prices(self.out)
        self.assertIn("8170", doc["prices"]); self.assertNotIn("15407", doc["prices"])
        self.assertFalse(any(v["min_unit"] == 0 for v in doc["prices"].values()))
        new = [r for r in rows(self.db) if r[2] == "us-111"]
        self.assertEqual([r[1] for r in new], [8170])

    def test_rerun_same_snapshot_does_not_duplicate(self):
        opener, _ = fake_opener({8170: (120, 150, 840), 15407: (271050, 285000, 12)})
        self.assertEqual(self.main("--out", self.out, "--db", self.db, opener=opener)[0], 0)
        once = rows(self.db)
        code, out, _ = self.main("--out", self.out, "--db", self.db, opener=opener)
        self.assertEqual(code, 0)
        self.assertEqual(rows(self.db), once)
        self.assertIn("0 rows appended", out); self.assertIn("2 already", out)

    def test_wrong_market_house_writes_nothing(self):
        before = rows(self.db)
        opener, _ = fake_opener({8170: (1, 1, 1)}, house_id=110)
        code, _, err = self.main("--out", self.out, "--db", self.db, opener=opener)
        self.assertEqual(code, 2); self.assertIn("FAILED", err)
        self.assertFalse(os.path.exists(self.out))
        self.assertEqual(rows(self.db), before)

    def test_missing_db_fails_before_fetch_and_is_not_created(self):
        opener, calls = fake_opener({8170: (120, 150, 840)})
        nodb = os.path.join(self.tmp, "nope.db")
        code, _, err = self.main("--out", self.out, "--db", nodb, opener=opener)
        self.assertEqual(code, 2); self.assertIn("nope.db", err)
        self.assertEqual(calls, []); self.assertFalse(os.path.exists(nodb)); self.assertFalse(os.path.exists(self.out))

    def test_no_db_flag_only_writes_cache(self):
        opener, _ = fake_opener({8170: (120, 150, 840)})
        before = rows(self.db)
        code, out, err = self.main("--out", self.out, "--no-db", opener=opener)
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.exists(self.out)); self.assertEqual(rows(self.db), before)
        self.assertIn("not written to the database", out)


class LoadFile(Base):
    def test_load_appends_us111(self):
        code, out, err = self.main("--load", PRICES, "--db", self.db)
        self.assertEqual(code, 0, err)
        new = [r for r in rows(self.db) if r[2] == "us-111"]
        self.assertEqual(sorted((r[1], r[4]) for r in new), [(8170, 120), (15407, 271050)])

    def test_wrong_house_file_rejected_and_no_rows(self):
        before = rows(self.db)
        code, _, err = self.main("--load", WRONG, "--db", self.db)
        self.assertEqual(code, 2)
        self.assertIn("us-110", err); self.assertIn("us-111", err)
        self.assertEqual(rows(self.db), before)

    def test_append_rejects_other_houses_directly(self):
        with open(PRICES, encoding="utf-8") as fh:
            doc = json.load(fh)
        for house in (("us-110", 110, 2), ("us-all", None, None), ("us-111", 111, 2)):
            bad = dict(doc, house=house[0], house_id=house[1], house_key=house[2])
            with self.assertRaises(ah_prices.PricesError):
                ah_prices.append_db(bad, self.db)
        self.assertEqual(len(rows(self.db)), 3)

    def test_only_inserts_never_updates(self):
        """Append-only: triggers abort any UPDATE/DELETE; an existing row with the same key keeps its values."""
        con = sqlite3.connect(self.db)
        con.executescript("""
            CREATE TRIGGER no_upd BEFORE UPDATE ON ah_prices BEGIN SELECT RAISE(ABORT, 'update'); END;
            CREATE TRIGGER no_del BEFORE DELETE ON ah_prices BEGIN SELECT RAISE(ABORT, 'delete'); END;""")
        con.execute("INSERT INTO ah_prices(item_id,house,scanned_at,min_buyout,source) VALUES (8170,'us-111',?,999,'forever-ah')",
                    (AS_OF,))
        con.commit(); con.close()
        before = rows(self.db)
        code, out, err = self.main("--load", PRICES, "--db", self.db)
        self.assertEqual(code, 0, err); self.assertIn("1 rows appended", out); self.assertIn("1 already", out)
        after = rows(self.db)
        self.assertEqual(after[:len(before)], before)
        self.assertEqual([(r[1], r[4]) for r in after[len(before):]], [(15407, 271050)])

    def test_out_and_load_are_exclusive(self):
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                ah_prices.main(["--out", self.out, "--load", PRICES])
            with self.assertRaises(SystemExit):
                ah_prices.main([])


def load_snap():
    with open(SNAP, encoding="utf-8") as fh:
        return json.load(fh)


def load_p(path=PRICES):
    return ah_prices.load_prices(path)[0]


TRACKED = {"format": "waypoint-tracked-items", "schema_version": 1,
           "items": [{"item_id": 8170, "name": "Rugged Leather",
                      "targets": [{"character": "Testa Banker", "goal": 600}]}]}
HIDE = "Cured Rugged Hide (15407): us-111 min buyout 27g 10s 50c each (12 listed). Re-price before Leatherworking 270."


class Helper(unittest.TestCase):
    def test_known_count_and_price(self):
        out = lp.build(load_snap(), load_p(), TRACKED)
        self.assertEqual(out["lines"], [
            "Rugged Leather banked: 137 / 600 · us-111 min buyout 1s 20c each (840 listed)",
            HIDE,
            "us-111 prices as of 2026-11-23 14:08 CT (Forever AH, Blizzard Battle.net API).",
        ])
        leather = out["items"][0]
        self.assertEqual((leather["item_id"], leather["have"], leather["goal"], leather["min_unit"]), (8170, 137, 600, 120))

    def test_unknown_count_stays_unknown(self):
        snap = load_snap()
        t = snap["characters"][0]["tracked_items"][0]
        t.update(bank=None, total=None, total_status="unknown", unknown=["bank"])
        t["target"].update(have=None, remaining=None, met=None, text="Rugged Leather banked: unknown / 600")
        out = lp.build(snap, load_p(), TRACKED)
        self.assertEqual(out["lines"][0], "Rugged Leather banked: unknown / 600 · us-111 min buyout 1s 20c each (840 listed)")
        self.assertIsNone(out["items"][0]["have"])

    def test_qualifier_kept(self):
        snap = load_snap()
        snap["characters"][0]["tracked_items"][0]["target"]["text"] = "Rugged Leather banked: 137 / 600 (partial: no mail scan)"
        out = lp.build(snap, load_p(), TRACKED)
        self.assertTrue(out["lines"][0].startswith("Rugged Leather banked: 137 / 600 (partial: no mail scan) · us-111"))

    def test_no_listing_is_not_zero(self):
        out = lp.build(load_snap(), load_p(NO_HIDE), TRACKED)
        self.assertEqual(out["lines"][1], "Cured Rugged Hide (15407): us-111 no listing. Re-price before Leatherworking 270.")
        hide = out["items"][1]
        self.assertEqual((hide["listed"], hide["min_unit"]), (False, None))
        self.assertNotRegex(" ".join(out["lines"]), r"(?<![0-9])0c")

    def test_no_pc_data_is_unknown_from_config(self):
        snap = load_snap()
        snap.update(pc_status="no_data", characters=[])
        out = lp.build(snap, load_p(), TRACKED)
        self.assertEqual(out["lines"][0],
                         "Rugged Leather banked: unknown / 600 (Testa Banker: no PC data today) · us-111 min buyout 1s 20c each (840 listed)")

    def test_no_prices(self):
        out = lp.build(load_snap(), None, TRACKED)
        self.assertEqual(out["lines"], [
            "Rugged Leather banked: 137 / 600 · us-111 price unavailable",
            "Cured Rugged Hide (15407): us-111 price unavailable. Re-price before Leatherworking 270.",
            "us-111 prices unavailable: no prices file.",
        ])

    def test_stale_and_future_prices(self):
        p = load_p(); p["as_of"] = "2026-11-21T20:08:00Z"
        out = lp.build(load_snap(), p, TRACKED)
        self.assertEqual(out["prices_status"], "stale")
        self.assertEqual(out["lines"][-1], "us-111 prices as of 2026-11-21 14:08 CT, STALE (2 days before 2026-11-23) "
                                           "(Forever AH, Blizzard Battle.net API).")
        p["as_of"] = "2026-11-25T20:08:00Z"
        out = lp.build(load_snap(), p, TRACKED)
        self.assertEqual(out["prices_status"], "unavailable")
        self.assertTrue(out["lines"][0].endswith("us-111 price unavailable"))

    def test_rejects_wrong_house_and_schema(self):
        with open(WRONG, encoding="utf-8") as fh:
            wrong = json.load(fh)
        with self.assertRaises(ah_prices.PricesError):
            lp.build(load_snap(), wrong, TRACKED)
        snap = load_snap(); snap["schema_version"] = 2
        with self.assertRaises(lp.ReportError):
            lp.build(snap, load_p(), TRACKED)

    def test_copper_format(self):
        self.assertEqual([lp.money(v) for v in (1, 100, 120, 10000, 271050, 1000000)],
                         ["1c", "1s", "1s 20c", "1g", "27g 10s 50c", "100g"])

    def test_cli(self):
        out, err = io.StringIO(), io.StringIO()
        tracked = os.path.join(tempfile.mkdtemp(), "t.json")
        with open(tracked, "w", encoding="utf-8") as fh:
            json.dump(TRACKED, fh)
        try:
            with redirect_stdout(out), redirect_stderr(err):
                code = lp.main(["--snapshot", SNAP, "--prices", PRICES, "--tracked-items", tracked])
            self.assertEqual(code, 0, err.getvalue())
            self.assertEqual(out.getvalue().splitlines()[0], "Rugged Leather banked: 137 / 600 · us-111 min buyout 1s 20c each (840 listed)")
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = lp.main(["--snapshot", SNAP, "--prices", WRONG, "--tracked-items", tracked])
            self.assertEqual(code, 2); self.assertIn("us-110", err.getvalue()); self.assertEqual(out.getvalue(), "")
            with redirect_stdout(io.StringIO()) as o, redirect_stderr(io.StringIO()):
                code = lp.main(["--snapshot", SNAP, "--prices", PRICES, "--tracked-items", tracked, "--json"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(o.getvalue())["items"][1]["item_id"], 15407)
        finally:
            shutil.rmtree(os.path.dirname(tracked))


if __name__ == "__main__":
    unittest.main()
