"""Offline tests for T-002 item 2 (us-111 writs cost per rep). No network."""
import csv, io, json, os, shutil, sys, tempfile, unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from waypoint import ah_prices, ah_writs, daily_snapshot as ds  # noqa: E402
from test_daily_snapshot import FIX, fixture_copy, run, setUpModule, tearDownModule  # noqa: E402,F401

PRICES = os.path.join(FIX, "prices", "us-111-2026-11-23.json")
WRONG = os.path.join(FIX, "prices", "us-110-wrong-house.json")
CSV = os.path.join(ROOT, "research", "writs-cost-per-rep-us111-2026-11-23.csv")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.inp = fixture_copy("full", self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def snap(self, prices=PRICES, date="2026-11-23"):
        code, out, err = run("--date", date, "--input", self.inp, "--prices", prices, "--stdout")
        return code, (json.loads(out) if code == 0 else None), err


class Ranking(Base):
    def test_matches_expected(self):
        code, out, err = run("--date", "2026-11-23", "--input", self.inp, "--prices", PRICES, "--stdout")
        self.assertEqual(code, 0, err)
        with open(os.path.join(FIX, "prices", "expected-full-us111.json"), encoding="utf-8") as fh:
            self.assertEqual(out, fh.read())

    def test_net_matches_research_csv(self):
        """Independent check: every ranked net equals the 9:25 AM CT research pass."""
        ah = self.snap()[1]["ah_writs"]
        with open(CSV, encoding="utf-8") as fh:
            want = {int(r["writ_item"]): int(r["net_copper"]) for r in csv.DictReader(fh) if r["writ_copper"] and r["item_copper"]}
        self.assertEqual({r["writ_id"]: r["net_copper"] for r in ah["ranked"]}, want)
        self.assertEqual(len(ah["ranked"]), 144)
        self.assertEqual(sorted(u["writ_id"] for u in ah["unpriced"]), [264127, 264128, 264130, 264132, 264137, 264157])

    def test_research_totals(self):
        ranked = self.snap()[1]["ah_writs"]["ranked"]
        cheapest = ranked[:76]  # research section 2: 76 cheapest = 9,150 rep for about 19g 16s
        self.assertEqual(sum(r["rep"] for r in cheapest), 9150)
        self.assertEqual(sum(r["net_copper"] for r in cheapest), 191631)
        self.assertEqual([r["rank"] for r in ranked], list(range(1, 145)))
        per = [r["net_copper"] / r["rep"] for r in ranked]
        self.assertEqual(per, sorted(per))

    def test_flags_and_plan(self):
        doc = self.snap()[1]
        by = {r["writ_id"]: r for r in doc["ah_writs"]["ranked"]}
        self.assertEqual(by[264012]["flags"], ["horde_only_unverified"])
        self.assertEqual(by[264037]["flags"], ["multi_item_min_unit_estimate"])
        self.assertEqual(by[264037]["item_copper"], 800)  # 200 x 4c
        plan = doc["ah_writs"]["to_next_standing"]
        self.assertEqual(len(plan), 1)  # only Runestorm has a Commerce Authority scan
        p = plan[0]
        self.assertEqual((p["slug"], p["to_next"], p["writs"], p["rep"], p["reachable_today"]),
                         ("arcanet-runestorm", 350, 3, 375, True))
        self.assertEqual(p["net_copper"], sum(r["net_copper"] for r in doc["ah_writs"]["ranked"][:3]))

    def test_plan_skips_flagged(self):
        loaded = ah_writs.load_writs()
        with open(PRICES, "rb") as fh:
            raw = fh.read()
        prices = json.loads(raw)
        prices["prices"]["264012"]["min_unit"] = 1  # make a Horde-only writ the cheapest
        prices["prices"]["3383"]["min_unit"] = 1
        chars = [{"slug": "x-y", "display_name": "X Y", "faction": "Alliance",
                  "supply_factions": {"2586": {"level_name": "Neutral", "value": 0, "hi": 50}}}]
        sec = ah_writs.build(prices, raw, "2026-11-23", chars, loaded)
        self.assertEqual(sec["ranked"][0]["writ_id"], 264012)
        self.assertEqual(sec["to_next_standing"][0]["writs"], 1)
        self.assertNotEqual(sec["to_next_standing"][0]["net_copper"], sec["ranked"][0]["net_copper"])


class Status(Base):
    def test_no_prices_is_unavailable(self):
        code, out, _ = run("--date", "2026-11-23", "--input", self.inp, "--stdout")
        doc = json.loads(out)
        self.assertEqual((doc["sections"]["ah_writs"], doc["ah_writs"]["ah_status"], doc["ah_writs"]["ranked"]),
                         ("unavailable", "unavailable", []))

    def test_missing_prices_file_fails(self):
        """Review #10: an explicit --prices (or WAYPOINT_AH_PRICES) that is missing exits 2."""
        code, doc, err = self.snap(prices=os.path.join(self.tmp, "nope.json"))
        self.assertEqual((code, doc), (2, None)); self.assertIn("--prices file not found: nope.json", err)

    def edited(self, change):
        with open(PRICES, encoding="utf-8") as fh:
            doc = json.load(fh)
        change(doc)
        path = os.path.join(self.tmp, "edited.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        return path

    def test_bad_as_of_fails_cleanly(self):
        """Review #8: passes the schema pattern, is not a real time -> exit 2, not a traceback."""
        code, _, err = self.snap(prices=self.edited(lambda d: d.__setitem__("as_of", "2026-13-99T99:99:99Z")))
        self.assertEqual(code, 2); self.assertIn("not a real UTC time", err)

    def test_staleness_uses_ct_days(self):
        """Review #9: 2026-11-22T01:00Z is 21 Nov 7 PM CT -> 2 CT days before 23 Nov -> stale."""
        code, doc, err = self.snap(prices=self.edited(lambda d: d.__setitem__("as_of", "2026-11-22T01:00:00Z")))
        self.assertEqual(code, 0, err)
        ah = doc["ah_writs"]
        self.assertEqual((ah["ah_status"], ah["as_of_ct"]), ("stale", "2026-11-21 19:00 CT"))
        code, doc, _ = self.snap(prices=self.edited(lambda d: d.__setitem__("as_of", "2026-11-22T07:00:00Z")))
        self.assertEqual(doc["ah_writs"]["ah_status"], "ok")  # 22 Nov 1 AM CT: one day old

    def test_future_prices_not_used(self):
        code, doc, err = self.snap(prices=self.edited(lambda d: d.__setitem__("as_of", "2027-01-01T12:00:00Z")))
        self.assertEqual(code, 0, err)
        ah = doc["ah_writs"]
        self.assertEqual((ah["ah_status"], ah["ranked"], doc["sections"]["ah_writs"]), ("unavailable", [], "unavailable"))
        self.assertIn("after the report date", ah["reason"])

    def test_house_key_must_match(self):
        """Review #7: house_key is tied to us-111 (key 3)."""
        code, _, err = self.snap(prices=self.edited(lambda d: d.__setitem__("house_key", 2)))
        self.assertEqual(code, 2); self.assertIn("key 2", err)

    def test_build_rejects_other_houses_directly(self):
        """Review #6: ah_writs.build() itself refuses us-110, not only load_prices."""
        with open(WRONG, "rb") as fh:
            raw = fh.read()
        with self.assertRaises(ah_writs.PricesInvalid):
            ah_writs.build(json.loads(raw), raw, "2026-11-23", [])
        doc = json.loads(raw); doc.update(house="us-111", house_id=111, house_key=2)
        with self.assertRaises(ah_writs.PricesInvalid):
            ah_writs.build(doc, raw, "2026-11-23", [])

    def test_assumptions_are_machine_readable(self):
        ah = self.snap()[1]["ah_writs"]
        by = {a["id"]: a for a in ah["assumptions"]}
        self.assertTrue(by["one_of_each_order_per_day"]["disputed"])
        self.assertFalse(by["wowhead_coin_pouch_average"]["disputed"])
        self.assertTrue(by["artisan_pouch_average_disputed"]["disputed"])
        self.assertEqual(json.loads(run("--date", "2026-11-23", "--input", self.inp, "--stdout")[1])["ah_writs"]["assumptions"],
                         ah["assumptions"])  # labelled even when unavailable

    def test_path_guard_covers_every_path_flag(self):
        """Review #11: --prices / --pc-json / --history / --out get the credential-name guard too."""
        for flag in ("--prices", "--pc-json", "--history", "--out"):
            code, _, err = run("--date", "2026-11-23", "--input", self.inp, flag, "/x/.codex/auth.json", "--stdout")
            self.assertEqual(code, 2, flag); self.assertIn(f"refusing {flag}", err)

    def test_old_prices_are_stale(self):
        code, doc, _ = self.snap(date="2026-11-26")
        self.assertEqual((doc["ah_writs"]["ah_status"], doc["sections"]["ah_writs"]), ("stale", "stale"))
        self.assertEqual(len(doc["ah_writs"]["ranked"]), 144)

    def test_wrong_house_rejected(self):
        code, doc, err = self.snap(prices=WRONG)
        self.assertEqual(code, 2)
        self.assertIn("us-111", err); self.assertIn("us-110", err)

    def test_malformed_prices_fail(self):
        bad = os.path.join(self.tmp, "bad.json")
        for text in ("{not json", json.dumps({"house": "us-111", "house_id": 111})):
            with open(bad, "w") as fh:
                fh.write(text)
            self.assertEqual(self.snap(prices=bad)[0], 2)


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
