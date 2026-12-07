"""T-004: Rugged Leather 8170 + Cured Rugged Hide 15407 in the us-111 fetch, ah_prices rows, report line.

No network (fake opener) and temp databases only, never the real waypoint.db.

scanned_at is stored as America/Chicago local "YYYY-MM-DD HH:MM:SS", converted from the
house as_of (UTC), matching the legacy ah_prices rows (e.g. '2026-11-23 01:25:11').
"""
import copy, gc, io, json, os, shutil, sqlite3, sys, tempfile, unittest
from unittest import mock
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
AS_OF = "2026-11-23T20:08:03Z"       # live as_of format (seconds, UTC)
SCANNED = "2026-11-23 14:08:03"      # what ah_prices stores: CT local, legacy format


def setUpModule():
    # Guard: a test that forgets --db must never reach the live default database.
    global _old_db
    _old_db = os.environ.get("WAYPOINT_DB")
    os.environ["WAYPOINT_DB"] = os.path.join(tempfile.gettempdir(), "t004-no-such-dir", "never.db")


def tearDownModule():
    if _old_db is None:
        os.environ.pop("WAYPOINT_DB", None)
    else:
        os.environ["WAYPOINT_DB"] = _old_db


def make_db(path):
    con = sqlite3.connect(path)
    with open(SCHEMA_SQL, encoding="utf-8") as fh:
        con.executescript(fh.read())
    # Historical rows like the live table: us-110 / us-all only (a stale 8170 among them).
    con.executemany("INSERT INTO ah_prices(item_id,house,scanned_at,min_buyout,market_value,quantity,source,fetched_at) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    [(8170, "us-110", "2026-11-23 01:25:11", 95, 110, 300, "forever-ah", "2026-11-23 01:25:00"),
                     (8170, "us-all", "2026-11-23 01:25:11", 90, 105, 2000, "forever-ah", "2026-11-23 01:25:00"),
                     (3383, "us-110", "2026-11-23 02:25:11", 700, 800, 4, "forever-ah", "2026-11-23 02:25:00")])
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


def fake_opener(listed, house_id=111, as_of=AS_OF):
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
            body = {"house": {"house_id": house_id, "region": "us"}, "as_of": as_of, "total": len(rows_), "rows": rows_}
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
        # A sqlite3 connection nobody closed (ah_prices._open_db leaves one when the database is
        # locked) is freed only by the cycle collector (it and its statement cache refer to each
        # other), and until then the file stays open, which Windows cannot delete.
        gc.collect()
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
                         [(3383, "us-111", SCANNED, 650, 700, None, 9, "forever-ah"),
                          (8170, "us-111", SCANNED, 120, 150, None, 840, "forever-ah"),
                          (15407, "us-111", SCANNED, 271050, 285000, None, 12, "forever-ah")])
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

    def test_missing_db_still_fetches_writes_cache_exit_3(self):
        opener, calls = fake_opener({8170: (120, 150, 840)})
        nodb = os.path.join(self.tmp, "nope.db")
        code, out, err = self.main("--out", self.out, "--db", nodb, opener=opener)
        self.assertEqual(code, ah_prices.EXIT_DB, err); self.assertIn("nope.db", err)
        self.assertTrue(calls, "a missing DB must not block the fetch")
        self.assertTrue(os.path.exists(self.out)); self.assertFalse(os.path.exists(nodb))
        self.assertIn("cache written", err)

    def test_locked_db_exit_3_cache_written(self):
        opener, _ = fake_opener({8170: (120, 150, 840)})
        con = sqlite3.connect(self.db, timeout=0); con.execute("BEGIN EXCLUSIVE")
        try:
            with mock.patch.object(ah_prices, "DB_TIMEOUT_S", 0.05):
                code, _, err = self.main("--out", self.out, "--db", self.db, opener=opener)
        finally:
            con.rollback(); con.close()
        self.assertEqual(code, ah_prices.EXIT_DB, err)
        self.assertTrue(os.path.exists(self.out))
        self.assertEqual([r for r in rows(self.db) if r[2] == "us-111"], [])

    def test_fetch_failure_is_exit_2_not_3(self):
        opener, _ = fake_opener({8170: (1, 1, 1)}, house_id=110)
        code, _, _ = self.main("--out", self.out, "--db", os.path.join(self.tmp, "nope.db"), opener=opener)
        self.assertEqual((code, ah_prices.EXIT_FETCH, ah_prices.EXIT_DB), (2, 2, 3))
        self.assertFalse(os.path.exists(self.out))

    def test_impossible_as_of_writes_no_cache(self):
        for bad in ("2026-02-30T10:00:00Z", "2026-11-23T25:00:00Z", "2026-11-23 16:25:03"):
            opener, _ = fake_opener({8170: (120, 150, 840)}, as_of=bad)
            before = rows(self.db)
            code, _, err = self.main("--out", self.out, "--db", self.db, opener=opener)
            self.assertEqual(code, 2, (bad, err)); self.assertIn("as_of", err)
            self.assertFalse(os.path.exists(self.out), bad)
            self.assertEqual(rows(self.db), before)

    def test_no_db_flag_only_writes_cache(self):
        opener, _ = fake_opener({8170: (120, 150, 840)})
        before = rows(self.db)
        code, out, err = self.main("--out", self.out, "--no-db", opener=opener)
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.exists(self.out)); self.assertEqual(rows(self.db), before)
        self.assertIn("not written to the database", out)


class ScannedAt(Base):
    def test_ct_local_format(self):
        self.assertEqual(ah_prices.scanned_at_ct("2026-11-23T16:25:03Z"), "2026-11-23 10:25:03")   # CST, -6
        self.assertEqual(ah_prices.scanned_at_ct("2026-07-04T17:30:05Z"), "2026-07-04 12:30:05")   # CDT, -5
        self.assertEqual(ah_prices.scanned_at_ct("2026-03-08T07:59:59Z"), "2026-03-08 01:59:59")   # last CST second
        self.assertEqual(ah_prices.scanned_at_ct("2026-03-08T08:00:00Z"), "2026-03-08 03:00:00")   # DST starts
        self.assertEqual(ah_prices.scanned_at_ct("2026-11-24T05:59:59Z"), "2026-11-23 23:59:59")   # CT date, not UTC date

    def test_dst_rows_stored_in_ct(self):
        p = load_p(); p["as_of"] = "2026-07-04T17:30:05Z"
        added, _ = ah_prices.append_db(p, self.db)
        self.assertEqual(added, 2)
        self.assertEqual({r[3] for r in rows(self.db) if r[2] == "us-111"}, {"2026-07-04 12:30:05"})

    def test_fall_back_hour_collision_is_skipped_not_duplicated(self):
        # 01:30 CDT and 01:30 CST on 2026-11-01 are one CT string; the second snapshot is skipped (documented).
        a, b = "2026-11-01T06:30:00Z", "2026-11-01T07:30:00Z"
        self.assertEqual(ah_prices.scanned_at_ct(a), ah_prices.scanned_at_ct(b))
        p = load_p(); p["as_of"] = a
        self.assertEqual(ah_prices.append_db(p, self.db), (2, 0))
        p["as_of"] = b
        self.assertEqual(ah_prices.append_db(p, self.db), (0, 2))

    def test_sorts_and_buckets_with_legacy_rows(self):
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO ah_prices(item_id,house,scanned_at,min_buyout,source) "
                    "VALUES (8170,'us-111','2026-11-23 01:25:11',100,'forever-ah')")
        con.commit(); con.close()
        p = load_p(); p["as_of"] = "2026-11-23T16:25:03Z"
        ah_prices.append_db(p, self.db)
        con = sqlite3.connect(self.db)
        try:
            order = [r[0] for r in con.execute("SELECT scanned_at FROM ah_prices WHERE item_id=8170 AND house='us-111' "
                                               "ORDER BY scanned_at DESC")]
            today = con.execute("SELECT COUNT(*) FROM ah_prices WHERE house='us-111' AND scanned_at BETWEEN "
                                "'2026-11-23 00:00:00' AND '2026-11-23 23:59:59'").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(order, ["2026-11-23 10:25:03", "2026-11-23 01:25:11"])
        self.assertEqual(today, 3)

    def test_rerun_dedupes_on_the_stored_value(self):
        self.assertEqual(ah_prices.append_db(load_p(), self.db), (2, 0))
        self.assertEqual(ah_prices.append_db(load_p(), self.db), (0, 2))
        con = sqlite3.connect(self.db)
        try:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM ah_prices WHERE scanned_at=?", (AS_OF,)).fetchone()[0], 0)
        finally:
            con.close()


class DbSafety(Base):
    def test_uri_special_characters_in_path(self):
        q = "" if os.name == "nt" else "?"  # '?' is not allowed in a Windows file name; '#' and '%' are
        for name in (f"a{q}b.db", "a#b.db", "a%20b.db", f"we{q}ird#na%me.db"):
            d = os.path.join(self.tmp, f"dir#{q}%x")
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, name)
            shutil.copy(self.db, path)
            before = set(os.listdir(d)) | set(os.listdir(self.tmp))
            self.assertEqual(ah_prices.append_db(load_p(), path), (2, 0), name)
            self.assertEqual(len([r for r in rows(path) if r[2] == "us-111"]), 2)
            self.assertEqual(set(os.listdir(d)) | set(os.listdir(self.tmp)), before, "no stray file created")
            missing = os.path.join(d, f"no{q}" + name)
            with self.assertRaises(ah_prices.PricesError):
                ah_prices.append_db(load_p(), missing)
            self.assertFalse(os.path.exists(missing))
            self.assertEqual(set(os.listdir(d)) | set(os.listdir(self.tmp)), before)

    def test_insert_is_conditional_and_under_write_lock(self):
        # Statements run against the DB: BEGIN IMMEDIATE first, then INSERT ... WHERE NOT EXISTS (no bare check-then-insert).
        seen = []
        real = sqlite3.connect

        def tracing(*a, **kw):
            con = real(*a, **kw)
            con.set_trace_callback(seen.append)
            return con
        with mock.patch.object(ah_prices.sqlite3, "connect", side_effect=tracing):
            ah_prices.append_db(load_p(), self.db)
        stmts = [x.strip().upper() for x in seen]
        first_write = next(i for i, x in enumerate(stmts) if x.startswith(("BEGIN", "INSERT")))
        self.assertTrue(stmts[first_write].startswith("BEGIN IMMEDIATE"), stmts)
        inserts = [x for x in stmts if x.startswith("INSERT")]
        self.assertTrue(inserts and all("WHERE NOT EXISTS" in x for x in inserts), inserts)

    def test_concurrent_writers_do_not_duplicate(self):
        import threading
        errs = []

        def go():
            try:
                ah_prices.append_db(load_p(), self.db)
            except Exception as exc:  # noqa: BLE001
                errs.append(exc)
        ts = [threading.Thread(target=go) for _ in range(6)]
        for t in ts: t.start()
        for t in ts: t.join()
        self.assertEqual(errs, [])
        self.assertEqual(sorted(r[1] for r in rows(self.db) if r[2] == "us-111"), [8170, 15407])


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
                    (SCANNED,))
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
            "Testa Banker: Rugged Leather banked: 137 / 600 · us-111 min buyout 1s 20c each (840 listed)",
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
        self.assertEqual(out["lines"][0], "Testa Banker: Rugged Leather banked: unknown / 600 · us-111 min buyout 1s 20c each (840 listed)")
        self.assertIsNone(out["items"][0]["have"])

    def test_qualifier_kept(self):
        snap = load_snap()
        snap["characters"][0]["tracked_items"][0]["target"]["text"] = "Rugged Leather banked: 137 / 600 (partial: no mail scan)"
        out = lp.build(snap, load_p(), TRACKED)
        self.assertTrue(out["lines"][0].startswith("Testa Banker: Rugged Leather banked: 137 / 600 (partial: no mail scan) · us-111"))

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
                         "Testa Banker: Rugged Leather banked: unknown / 600 (no PC data today) · us-111 min buyout 1s 20c each (840 listed)")

    def test_no_prices(self):
        out = lp.build(load_snap(), None, TRACKED)
        self.assertEqual(out["lines"], [
            "Testa Banker: Rugged Leather banked: 137 / 600 · us-111 price unavailable",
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

    def test_missing_target_gets_its_own_line(self):
        tracked = copy.deepcopy(TRACKED)
        tracked["items"][0]["targets"].append({"character": "Testa Absent", "goal": 300})
        out = lp.build(load_snap(), load_p(), tracked)
        self.assertEqual(out["lines"][:2], [
            "Testa Banker: Rugged Leather banked: 137 / 600 · us-111 min buyout 1s 20c each (840 listed)",
            "Testa Absent: Rugged Leather banked: unknown / 300 (no PC data today) · us-111 min buyout 1s 20c each (840 listed)",
        ])
        self.assertEqual([(i["character"], i["have"], i["goal"]) for i in out["items"][:2]],
                         [("Testa Banker", 137, 600), ("Testa Absent", None, 300)])

    def test_two_snapshot_targets_each_named(self):
        snap = load_snap()
        t = copy.deepcopy(snap["characters"][0]["tracked_items"][0])
        t["target"].update(have=5, goal=50, remaining=45, text="Rugged Leather banked: 5 / 50")
        snap["characters"][1]["tracked_items"] = [t]
        tracked = copy.deepcopy(TRACKED)
        tracked["items"][0]["targets"].append({"character": "Testa Second", "goal": 50})
        out = lp.build(snap, load_p(), tracked)
        self.assertEqual(out["lines"][:2], [
            "Testa Banker: Rugged Leather banked: 137 / 600 · us-111 min buyout 1s 20c each (840 listed)",
            "Testa Second: Rugged Leather banked: 5 / 50 · us-111 min buyout 1s 20c each (840 listed)",
        ])

    def test_never_prints_a_guid(self):
        guid = "Player-0000-0ABCDEF1"
        tracked = copy.deepcopy(TRACKED)
        tracked["items"][0]["targets"] = [{"guid": guid, "goal": 600}]
        snap = load_snap(); snap.update(pc_status="no_data", characters=[])
        out = lp.build(snap, load_p(), tracked)
        blob = json.dumps(out)
        self.assertNotIn(guid, blob); self.assertNotIn("Player-", blob)
        self.assertTrue(out["lines"][0].startswith("tracked character (by GUID): Rugged Leather banked: unknown / 600"))
        # With PC data, the GUID target is shown under the snapshot's character name.
        out = lp.build(load_snap(), load_p(), tracked)
        self.assertNotIn(guid, json.dumps(out))
        self.assertTrue(out["lines"][0].startswith("Testa Banker: Rugged Leather banked: 137 / 600"))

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
            self.assertEqual(out.getvalue().splitlines()[0], "Testa Banker: Rugged Leather banked: 137 / 600 · us-111 min buyout 1s 20c each (840 listed)")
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


FRAC = "2026-12-02T05:33:01.825922Z"   # what forever-ah sends since Dec 2026 (live, 2 Dec 2026)
FRAC_CT = "2026-12-01 23:33:01"        # CST (UTC-6): previous CT day, fraction dropped


class FractionalAsOf(Base):
    """KG-WP-reportfix: as_of with a 1-9 digit fraction of a second is accepted everywhere it is read."""

    def write_prices(self, as_of, src=PRICES):
        with open(src, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["as_of"] = as_of
        path = os.path.join(self.tmp, "frac.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        return path

    def test_schema_and_parser_accept(self):
        from waypoint import schema_check
        for good in (FRAC, "2026-12-02T05:33:01.1Z", "2026-12-02T05:33:01.123456789Z", "2026-12-02T05:33:01Z"):
            p = load_p(); p["as_of"] = good
            schema_check.validate_or_raise(p, ah_prices.SCHEMA)
            ah_prices.check_doc(p)
            self.assertEqual(ah_prices.parse_as_of(good).isoformat(), "2026-12-02T05:33:01+00:00")
            self.assertEqual(ah_prices.canonical_as_of(good), "2026-12-02T05:33:01Z")

    def test_schema_and_parser_reject(self):
        from waypoint import schema_check
        pattern_bad = ("2026-12-02T05:33:01.", "2026-12-02T05:33:01.Z", "2026-12-02T05:33:01.1234567890Z",
                       "2026-12-02T05:33:01.825922z", "2026-12-02T05:33:01z", "2026-12-02t05:33:01Z",
                       "2026-12-02T05:33:01+00:00", "2026-12-02T05:33:01.825922+00:00", "2026-12-02 05:33:01Z", "")
        real_bad = ("2026-13-01T05:33:01Z", "2026-12-02T05:33:60Z", "2026-12-02T05:33:61.5Z", "2026-02-30T10:00:00Z")
        for bad in pattern_bad + real_bad:
            p = load_p(); p["as_of"] = bad
            if bad in pattern_bad:
                with self.assertRaises(schema_check.SchemaError, msg=bad):
                    schema_check.validate_or_raise(p, ah_prices.SCHEMA)
            with self.assertRaises(ah_prices.PricesError, msg=bad) as cm:
                ah_prices.check_doc(p)
            self.assertIn("as_of", str(cm.exception))
        for bad in pattern_bad + real_bad + (None, 1764653581, "٢٠٢٦-12-02T05:33:01Z"):
            with self.assertRaises(ah_prices.PricesError, msg=bad) as cm:
                ah_prices.parse_as_of(bad)
            if bad in real_bad:
                self.assertIn("YYYY-MM-DDTHH:MM:SS[.fff]Z", str(cm.exception))

    def test_scanned_at_ct_drops_fraction(self):
        self.assertEqual(ah_prices.scanned_at_ct(FRAC), FRAC_CT)
        self.assertEqual(ah_prices.scanned_at_ct("2026-07-04T17:30:05.999999999Z"), "2026-07-04 12:30:05")  # CDT

    def test_fetch_with_fractional_as_of(self):
        before = rows(self.db)
        opener, _ = fake_opener({8170: (120, 150, 840), 15407: (271050, 285000, 12)}, as_of=FRAC)
        code, out, err = self.main("--out", self.out, "--db", self.db, opener=opener)
        self.assertEqual(code, 0, err)
        with open(self.out, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["as_of"], FRAC)  # cache keeps what forever-ah sent
        new = rows(self.db)[len(before):]
        self.assertEqual(sorted((r[1], r[2], r[3]) for r in new),
                         [(8170, "us-111", FRAC_CT), (15407, "us-111", FRAC_CT)])
        self.assertIn("2 rows appended", out)
        # Rerun of the same snapshot: dedupe on the stored (whole-second) scanned_at, as before.
        code, out, _ = self.main("--out", self.out, "--db", self.db, opener=opener)
        self.assertEqual(code, 0); self.assertIn("0 rows appended", out)
        # --load of the fractional cache into another database.
        db2 = os.path.join(self.tmp, "second.db"); make_db(db2)
        code, out, err = self.main("--load", self.out, "--db", db2)
        self.assertEqual(code, 0, err); self.assertIn(f"scanned_at {FRAC_CT} CT", out)
        self.assertEqual(sorted(r[3] for r in rows(db2) if r[2] == "us-111"), [FRAC_CT, FRAC_CT])

    def test_load_prices_canonicalizes_but_keeps_raw(self):
        import hashlib
        path = self.write_prices(FRAC)
        with open(path, "rb") as fh:
            on_disk = fh.read()
        doc, raw = ah_prices.load_prices(path)
        self.assertEqual(doc["as_of"], "2026-12-02T05:33:01Z")
        self.assertEqual(raw, on_disk)
        with open(path, "rb") as fh:
            self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), hashlib.sha256(on_disk).hexdigest())
        ah_writs.parse_as_of(doc["as_of"])  # the bundled reader takes the returned doc unchanged

    def test_daily_snapshot_prices_with_fractional_cache(self):
        import hashlib
        sys.path.insert(0, HERE)
        from test_daily_snapshot import FIX as DS_FIX, fixture_copy, run as ds_run
        inp = fixture_copy("full", self.tmp)
        plain = os.path.join(DS_FIX, "prices", "us-111-2026-11-23.json")
        with open(plain, encoding="utf-8") as fh:
            as_of = json.load(fh)["as_of"]
        frac = self.write_prices(as_of[:-1] + ".5Z", src=plain)
        results = []
        for path in (plain, frac):
            code, out, err = ds_run("--date", "2026-11-23", "--input", inp, "--prices", path, "--stdout")
            self.assertEqual(code, 0, err)
            results.append(json.loads(out)["ah_writs"])
        a, b = results
        self.assertEqual(b["ah_status"], "ok")
        self.assertEqual(b["as_of_ct"], a["as_of_ct"])
        with open(frac, "rb") as fh:
            self.assertEqual(b["prices_sha256"], hashlib.sha256(fh.read()).hexdigest())
        self.assertEqual({k: v for k, v in b.items() if k != "prices_sha256"},
                         {k: v for k, v in a.items() if k != "prices_sha256"})

    def test_leather_with_fractional_prices(self):
        p = load_p(); p["as_of"] = "2026-11-23T20:08:03.825922Z"  # a doc passed straight in, not via load_prices
        out = lp.build(load_snap(), p, TRACKED)
        self.assertEqual(out["lines"][-1], "us-111 prices as of 2026-11-23 14:08 CT (Forever AH, Blizzard Battle.net API).")
        path = self.write_prices("2026-11-23T20:08:03.825922Z")
        tracked = os.path.join(self.tmp, "t.json")
        with open(tracked, "w", encoding="utf-8") as fh:
            json.dump(TRACKED, fh)
        o, e = io.StringIO(), io.StringIO()
        with redirect_stdout(o), redirect_stderr(e):
            code = lp.main(["--snapshot", SNAP, "--prices", path, "--tracked-items", tracked])
        self.assertEqual(code, 0, e.getvalue())
        self.assertEqual(o.getvalue().splitlines()[-1], out["lines"][-1])


class LeatherReadsV3(unittest.TestCase):
    """KG-WP-reportfix: the leather block reads the v3 days (2026-11-23 .. 12-01) as well as v4."""

    def test_v3_and_v4_snapshots(self):
        sys.path.insert(0, HERE)
        from test_import_snapshot import v3_of
        v4 = load_snap()
        self.assertEqual(v4["schema_version"], 4)
        a = lp.build(v4, load_p(), TRACKED)
        b = lp.build(v3_of(v4), load_p(), TRACKED)
        self.assertEqual(a, b)
        self.assertEqual(a["lines"][0], "Testa Banker: Rugged Leather banked: 137 / 600 · us-111 min buyout 1s 20c each (840 listed)")

    def test_v3_cli(self):
        sys.path.insert(0, HERE)
        from test_import_snapshot import v3_of
        tmp = tempfile.mkdtemp()
        try:
            snap = os.path.join(tmp, "2026-11-23.json")
            with open(snap, "w", encoding="utf-8") as fh:
                json.dump(v3_of(load_snap()), fh)
            tracked = os.path.join(tmp, "t.json")
            with open(tracked, "w", encoding="utf-8") as fh:
                json.dump(TRACKED, fh)
            o, e = io.StringIO(), io.StringIO()
            with redirect_stdout(o), redirect_stderr(e):
                code = lp.main(["--snapshot", snap, "--prices", PRICES, "--tracked-items", tracked])
            self.assertEqual(code, 0, e.getvalue())
            self.assertIn("Rugged Leather banked: 137 / 600", o.getvalue())
        finally:
            shutil.rmtree(tmp)

    def test_other_versions_refused(self):
        for v in (1, 2, 7, "4"):
            snap = load_snap(); snap["schema_version"] = v
            with self.assertRaises(lp.ReportError) as cm:
                lp.build(snap, load_p(), TRACKED)
            self.assertIn("schema_version 3 or 4 or 5 or 6", str(cm.exception))
        snap = load_snap(); snap["schema_version"] = 3  # v4 shape labelled 3: fails the v3 schema
        with self.assertRaises(lp.ReportError):
            lp.build(snap, load_p(), TRACKED)


if __name__ == "__main__":
    unittest.main()
