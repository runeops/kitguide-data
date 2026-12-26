"""ah_writs after the ranking was retired (OWNER, 2026-12-25): the daily snapshot keeps the schema-required
ah_writs stub as 'unavailable'; the shared writ-data and price helpers stay. Plus the ah_prices fetcher. No network."""
import hashlib, io, json, os, shutil, sys, tempfile, unittest, zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from waypoint import ah_prices, ah_writs, daily_snapshot as ds, guarded_fs as gfs, schema_check  # noqa: E402
from test_daily_snapshot import FIX, fixture_copy, run, setUpModule, tearDownModule  # noqa: E402,F401

PRICES = os.path.join(FIX, "prices", "us-111-2026-11-23.json")
WRONG = os.path.join(FIX, "prices", "us-110-wrong-house.json")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.inp = fixture_copy("full", self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def snap(self, *extra, env=None):
        code, out, err = run("--date", "2026-11-23", "--input", self.inp, *extra, "--stdout", env=env)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def assertRetired(self, doc):
        ah = doc["ah_writs"]
        self.assertEqual((doc["sections"]["ah_writs"], ah["ah_status"]), ("unavailable", "unavailable"))
        self.assertEqual((ah["ranked"], ah["unpriced"], ah["to_next_standing"]), ([], [], []))
        self.assertTrue("retired" in ah["reason"] and len(ah["reason"]) <= 300)
        self.assertEqual(ah, ah_writs.unavailable(ds.RETIRED_REASON))


class Retired(Base):
    def test_valid_us111_prices_give_the_retired_stub(self):
        """A1: a good us-111 file is accepted and not ranked; nothing else in the snapshot changes."""
        doc = self.snap("--prices", PRICES)
        self.assertRetired(doc)
        plain = self.snap()
        plain["ah_writs"]["reason"] = ds.RETIRED_REASON
        self.assertEqual(doc, plain)

    def test_prices_run_matches_the_fixture(self):
        """A1, byte level: regen.sh writes expected-full-us111.json with --prices."""
        code, out, err = run("--date", "2026-11-23", "--input", self.inp, "--prices", PRICES, "--stdout")
        self.assertEqual(code, 0, err)
        with open(os.path.join(FIX, "prices", "expected-full-us111.json"), encoding="utf-8") as fh:
            self.assertEqual(out, fh.read())

    def test_env_prices_give_the_retired_stub(self):
        """A2: WAYPOINT_AH_PRICES stays accepted and no longer ranks."""
        self.assertRetired(self.snap(env={"WAYPOINT_AH_PRICES": PRICES}))

    def test_no_prices_path_is_unchanged(self):
        """A3: no path (or an empty one) keeps the trunk reason, so every expected fixture stays byte-identical."""
        for extra, env in (((), None), (("--prices", ""), None), ((), {"WAYPOINT_AH_PRICES": ""})):
            with self.subTest(extra=extra, env=env):
                doc = self.snap(*extra, env=env)
                self.assertEqual(doc["sections"]["ah_writs"], "unavailable")
                self.assertEqual(doc["ah_writs"], ah_writs.unavailable("No --prices file given."))
        with open(os.path.join(FIX, "full", "expected.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["ah_writs"], ah_writs.unavailable("No --prices file given."))

    def edited(self, name, key, value):
        with open(PRICES, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc[key] = value
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        return path

    def test_bad_prices_files_no_longer_fail(self):
        """A4: missing, malformed, us-110, bad as_of, wrong house_key, future as_of: exit 0, the same stub."""
        bad = os.path.join(self.tmp, "bad.json")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        edits = (("bad-as-of.json", "as_of", "2026-13-99T99:99:99Z"), ("house-key-2.json", "house_key", 2),
                 ("future-as-of.json", "as_of", "2027-01-01T12:00:00Z"))
        edited = {self.edited(*e): e[1:] for e in edits}
        self.assertEqual(len(edited), 3)  # three distinct files, no edit shares a path
        with open(PRICES, encoding="utf-8") as fh:
            base = json.load(fh)
        paths = (os.path.join(self.tmp, "nope.json"), os.path.join(self.tmp, "no-dir", "p.json"), bad, WRONG,
                 *edited, self.tmp)  # the last is a folder, not a file
        self.assertEqual(len(paths), 8)
        for path in paths:
            with self.subTest(path=os.path.basename(path)):
                if path in edited:  # the file still holds its own edit, and only that, when its snapshot runs
                    key, value = edited[path]
                    self.assertNotEqual(base[key], value)
                    with open(path, encoding="utf-8") as fh:
                        self.assertEqual(json.load(fh), dict(base, **{key: value}))
                self.assertRetired(self.snap("--prices", path))

    def test_prices_file_is_never_opened(self):
        """A4: the section does not open, stat or load the prices file."""
        with mock.patch.object(ah_prices, "load_prices", side_effect=AssertionError), \
                mock.patch.object(gfs, "open", wraps=gfs.open) as o, mock.patch.object(gfs, "isfile", wraps=gfs.isfile) as f:
            self.assertRetired(self.snap("--prices", PRICES))
        touched = [c.args[0] for m in (o, f) for c in m.call_args_list if c.args]
        self.assertTrue(touched)  # the spies did see the SavedVariables reads
        self.assertNotIn(PRICES, touched)

    def test_path_guard_covers_every_path_flag(self):
        """Review #11: --prices / --pc-json / --history / --out get the credential-name guard too."""
        for flag in ("--prices", "--pc-json", "--history", "--out"):
            code, _, err = run("--date", "2026-11-23", "--input", self.inp, flag, "/x/.codex/auth.json", "--stdout")
            self.assertEqual(code, 2, flag); self.assertIn(f"refusing {flag}", err)
        code, _, err = run("--date", "2026-11-23", "--input", self.inp, "--stdout",
                           env={"WAYPOINT_AH_PRICES": "/x/.codex/auth.json"})
        self.assertEqual(code, 2); self.assertIn("refusing --prices", err)


class KeptHelpers(unittest.TestCase):
    """A6: the ranking names are gone; the shared helpers behave as on trunk 06514db."""

    def test_ranking_names_are_gone(self):
        for name in ("build", "check_house", "FLAGS", "SKIP_FOR_PLAN", "SIDE"):
            self.assertFalse(hasattr(ah_writs, name), name)
        self.assertNotIn("copper per rep", ah_writs.__doc__)
        self.assertIn("retired", ah_writs.__doc__)

    def test_load_writs_and_price_ids(self):
        loaded = ah_writs.load_writs()
        self.assertEqual(len(loaded[0]), 150)
        ids = ah_writs.price_ids(loaded)
        self.assertEqual(len(ids), 300)
        self.assertEqual(hashlib.sha256(json.dumps(ids).encode()).hexdigest(),
                         "88f3806eefc557afce394b5d27311d1445bab47074ea0697c869eb7d4c7e8893")
        with self.assertRaises(ah_writs.WritsDataError):
            ah_writs.load_writs(os.path.join(HERE, "no-such-writs.json"))

    def test_errors_constants_and_stub(self):
        self.assertTrue(issubclass(ah_writs.WritsDataDenied, ah_writs.WritsDataError))
        self.assertTrue(issubclass(ah_writs.WritsDataDenied, gfs.CredentialPathDenied))
        self.assertTrue(issubclass(ah_writs.WritsDataError, ValueError))
        self.assertTrue(issubclass(ah_writs.PricesInvalid, ValueError))
        self.assertEqual(ah_writs.STALE_AFTER_DAYS, 1)
        self.assertEqual((ah_writs.HOUSE, ah_writs.HOUSE_ID, ah_writs.HOUSE_KEY), ("us-111", 111, 3))
        stub = ah_writs.unavailable("r")
        self.assertEqual(set(stub), set(schema_check.load_schema(ds.SCHEMA)["$defs"]["ah_writs"]["required"]))
        self.assertEqual(hashlib.sha256(json.dumps(stub, sort_keys=True).encode()).hexdigest(),
                         "0947f0c2f6fdd0e8b4947a8ca2175459783739b4589df56880831e5d303360e1")

    def test_parse_as_of(self):
        got = ah_writs.parse_as_of("2026-11-23T16:25:03Z")
        self.assertEqual((got.isoformat(), got.utcoffset().total_seconds()), ("2026-11-23T16:25:03+00:00", 0))
        for bad in ("2026-11-23T16:25:03.5Z", None, "2026-13-99T99:99:99Z", "", 5):
            with self.subTest(bad=bad), self.assertRaises(ah_writs.PricesInvalid) as ctx:
                ah_writs.parse_as_of(bad)
            self.assertIn("is not a real UTC time", str(ctx.exception))

    def test_zip_ships_the_retired_module(self):
        """A7: the committed PC zip still ships ah_writs.py, the same bytes as the source."""
        with zipfile.ZipFile(os.path.join(ROOT, "dist-pc", "waypoint-pc.zip")) as z:
            shipped = z.read("waypoint/ah_writs.py")
            self.assertIn("waypoint/daily_snapshot.py", z.namelist())
        with open(os.path.join(ROOT, "waypoint", "ah_writs.py"), "rb") as fh:
            self.assertEqual(shipped, fh.read())
        self.assertNotIn(b"def build(", shipped)


class Fetcher(unittest.TestCase):
    """ah_prices.fetch against a fake opener: house lookup by id, chunks of 100, house checks."""

    def opener_for(self, market_house_id=111):
        calls = []

        class Resp(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def opener(req, timeout=None):
            url = req.full_url
            calls.append(url)
            if url.endswith("/houses"):
                body = [{"house_key": 2, "region": "us", "house_id": 110, "house_type": "real"},
                        {"house_key": 3, "region": "us", "house_id": 111, "house_type": "real"},
                        {"house_key": 19, "region": "eu", "house_id": 111, "house_type": "real"}]
            else:
                ids = [int(i) for i in url.split("ids=")[1].split("&")[0].split(",")]
                rows = [{"item": {"item_id": i}, "current": {"min_unit": 10, "median_unit": 12, "quantity": 3}}
                        for i in ids if i % 2 == 0]
                body = {"house": {"house_id": market_house_id, "region": "us"}, "as_of": "2026-11-23T16:25:03Z",
                        "total": len(rows), "rows": rows}
            return Resp(json.dumps(body).encode())
        return opener, calls

    def test_fetch(self):
        opener, calls = self.opener_for()
        doc = ah_prices.fetch(range(1, 251), opener=opener, sleep=lambda s: None)
        self.assertEqual(len(calls), 4)  # houses + 3 chunks
        self.assertTrue(all("/houses/3/market" in u for u in calls[1:]))
        self.assertFalse(any("/houses/2/" in u for u in calls))
        self.assertEqual(len(doc["prices"]), 125)
        self.assertEqual((doc["house"], doc["house_key"], doc["as_of"]), ("us-111", 3, "2026-11-23T16:25:03Z"))

    def test_house_key_change_fails(self):
        opener, _ = self.opener_for()
        orig = ah_prices.HOUSE_KEY
        ah_prices.HOUSE_KEY = 4
        try:
            with self.assertRaises(ah_prices.PricesError):
                ah_prices.fetch([1, 2], opener=opener, sleep=lambda s: None)
        finally:
            ah_prices.HOUSE_KEY = orig

    def test_wrong_market_house(self):
        opener, _ = self.opener_for(market_house_id=110)
        with self.assertRaises(ah_prices.PricesError):
            ah_prices.fetch([1, 2], opener=opener, sleep=lambda s: None)

    def test_fixture_prices_validate(self):
        doc, _ = ah_prices.load_prices(PRICES)
        self.assertEqual(doc["house"], "us-111")
        self.assertTrue(all(i in doc["prices"] for i in map(str, ah_writs.price_ids(ah_writs.load_writs())))
                        is False)  # 6 artisan items were not listed on 23 Nov


if __name__ == "__main__":
    unittest.main()
