"""Offline tests for scripts/bbb_crosscheck.py. No network.

Fixtures are saved item-page HTML (the stable markers from bootybaybroker.com
Forever item pages) and a synthetic us-111 prices file. Live BBB and forever-ah
calls are not made here.
"""
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from urllib.request import Request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIX = os.path.join(HERE, "fixtures", "bbb")


def load():
    spec = importlib.util.spec_from_file_location(
        "bbb_crosscheck", os.path.join(ROOT, "scripts", "bbb_crosscheck.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def html(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as fh:
        return fh.read()


def prices_path():
    return os.path.join(FIX, "us-111-sample.json")


class Resp(io.BytesIO):
    def __init__(self, body, url):
        super().__init__(body if isinstance(body, bytes) else body.encode("utf-8"))
        self._url = url

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class ParsePage(unittest.TestCase):
    def test_us_pve_alliance(self):
        m = load()
        got = m.parse_item_page(html("4245-us-pve-alliance.html"), 4245)
        self.assertEqual(got["item_id"], 4245)
        self.assertEqual(got["name"], "Small Silk Pack")
        self.assertEqual(got["bbb_realm_id"], 438096)
        self.assertEqual(got["bbb_house"], "alliance")
        self.assertEqual(got["bbb_auction_house_id"], 2)
        self.assertEqual(got["bbb_lowest_buyout"], 2040)
        self.assertEqual(got["bbb_listings"], 487)
        self.assertEqual(got["bbb_market_value"], 2040)
        self.assertEqual(got["bbb_scanned_at"], "2026-11-23T23:25:09.000Z")
        self.assertEqual(got["bbb_url"], "https://bootybaybroker.com/forever/item/4245/small-silk-pack")

    def test_copper_aria_labels(self):
        m = load()
        self.assertEqual(m.parse_aria_copper("20 silver 40 copper"), 2040)
        self.assertEqual(m.parse_aria_copper("30 silver"), 3000)
        self.assertEqual(m.parse_aria_copper("45 copper"), 45)
        self.assertEqual(m.parse_aria_copper("1 gold 2 silver 3 copper"), 10203)
        self.assertIsNone(m.parse_aria_copper("no price"))
        self.assertEqual(m.copper_text(2040), "20s 40c")
        self.assertEqual(m.copper_text(45), "45c")

    def test_refuses_horde(self):
        m = load()
        with self.assertRaises(m.HouseMismatch) as ctx:
            m.parse_item_page(html("4245-horde.html"), 4245)
        self.assertIn("house horde", str(ctx.exception))
        self.assertIn("438096", str(ctx.exception))

    def test_refuses_us_pvp(self):
        m = load()
        with self.assertRaises(m.HouseMismatch) as ctx:
            m.parse_item_page(html("4245-us-pvp.html"), 4245)
        self.assertIn("440477", str(ctx.exception))
        self.assertIn("US PvP", str(ctx.exception))

    def test_refuses_unparseable(self):
        m = load()
        with self.assertRaises(m.ParseError):
            m.parse_item_page(html("4245-empty.html"), 4245)

    def test_ignores_embedded_api_urls(self):
        m = load()
        page = html("4245-us-pve-alliance.html").replace(
            "</body>",
            '<script>fetch("/api/prices/summary?itemId=4245&realmId=438096&auctionHouseId=2")</script></body>')
        got = m.parse_item_page(page, 4245)
        self.assertEqual(got["bbb_lowest_buyout"], 2040)


LN_DD = ('<dd data-listings="32"><span>154</span> <span>units</span> '
         '<span data-slot="in-listings">in 32 listings</span></dd>')


def listed_now(dd):
    page = html("4245-listed-now.html")
    assert LN_DD in page
    return page.replace(LN_DD, dd)


def units_dd(units, tail, attr=None):
    open_tag = "<dd>" if attr is None else f'<dd data-listings="{attr}">'
    return f'{open_tag}<span>{units}</span> <span>units</span>{tail}</dd>'


def in_listings(text):
    return f' <span data-slot="in-listings">{text}</span>'


class ListedNowMarkup(unittest.TestCase):
    """BBB's current item-page markup: <dt>Listed now</dt> shows units; bbb_listings is auctions."""

    def count(self, dd):
        return load().parse_item_page(listed_now(dd), 4245)["bbb_listings"]

    def test_a1_auction_count_not_units(self):
        m = load()
        got = m.parse_item_page(html("4245-listed-now.html"), 4245)
        self.assertEqual(got["bbb_listings"], 32)
        self.assertNotEqual(got["bbb_listings"], 154)
        # From the first <dd> aria-label, not the price-note <dd> (25 silver).
        self.assertEqual(got["bbb_lowest_buyout"], 2040)
        self.assertEqual(got["bbb_market_value"], 2100)
        self.assertEqual(got["bbb_realm_id"], 438096)
        self.assertEqual(got["bbb_house"], "alliance")
        self.assertEqual(got["bbb_scanned_at"], "2026-12-25T15:52:00.000Z")
        old = m.parse_item_page(html("4245-us-pve-alliance.html"), 4245)
        self.assertEqual(set(got), set(old))

    def test_a1_count_from_text_when_attribute_absent(self):
        self.assertEqual(self.count(units_dd(154, in_listings("in 32 listings"))), 32)
        self.assertEqual(self.count(units_dd(154, in_listings("in&nbsp;32&nbsp;listings"))), 32)

    def test_a2_units_equal_listings(self):
        self.assertEqual(self.count(units_dd(206, in_listings("in 206 listings"), "206")), 206)
        self.assertEqual(self.count(units_dd(206, in_listings("in 206 listings"))), 206)

    def test_a3_thousands_separators(self):
        self.assertEqual(self.count(units_dd("4,312", in_listings("in 1,234 listings"), "1,234")), 1234)
        self.assertEqual(self.count(units_dd("4,312", in_listings("in 1,234 listings"))), 1234)

    def test_a4_one_listing(self):
        self.assertEqual(self.count(units_dd(5, in_listings("in 1 listing"), "1")), 1)
        self.assertEqual(self.count(units_dd(5, in_listings("in 1 listing"))), 1)

    def test_a5_old_markup_unchanged(self):
        m = load()
        old_4245 = m.parse_item_page(html("4245-us-pve-alliance.html"), 4245)
        old_4305 = m.parse_item_page(html("4305-us-pve-alliance.html"), 4305)
        self.assertEqual((old_4245["bbb_listings"], old_4245["bbb_lowest_buyout"]), (487, 2040))
        self.assertEqual((old_4305["bbb_listings"], old_4305["bbb_lowest_buyout"]), (104, 857))

    def test_a6_market_section_ignored(self):
        m = load()
        page = html("4245-listed-now.html")
        self.assertIn('<section id="market">', page)
        self.assertEqual(m.parse_item_page(page, 4245)["bbb_listings"], 32)
        # Price-section count gone, readable count only in the market section: refuse.
        block = f'<div data-slot="listed-now"><dt>Listed now</dt>{LN_DD}</div>'
        self.assertIn(block, page)
        moved = page.replace(block, "").replace(
            '<dd><span data-slot="skeleton"></span></dd>', LN_DD.replace('"32"', '"999"'))
        self.assertEqual(moved.count("Listed now"), 1)
        self.assertIn('data-listings="999"', moved)
        with self.assertRaises(m.ParseError):
            m.parse_item_page(moved, 4245)

    def test_a7_unreadable_count_raises(self):
        m = load()
        cases = [
            units_dd(154, ""),
            units_dd(154, "", ""),
            units_dd(154, in_listings("in 32 listings"), "many"),
            units_dd(154, in_listings("in 1,23 listings")),
            units_dd(154, in_listings("in some listings")),
            '<dd><span data-slot="skeleton"></span></dd>',
        ]
        for dd in cases:
            with self.subTest(dd=dd), self.assertRaises(m.ParseError) as ctx:
                m.parse_item_page(listed_now(dd), 4245)
            self.assertIn("listings=None", str(ctx.exception))
        no_block = html("4245-listed-now.html").replace("Listed now", "Coming soon")
        with self.assertRaises(m.ParseError):
            m.parse_item_page(no_block, 4245)

    def test_a8_wrong_house_new_markup(self):
        m = load()
        with self.assertRaises(m.HouseMismatch) as ctx:
            m.parse_item_page(html("4245-listed-now-horde.html"), 4245)
        self.assertIn("house horde", str(ctx.exception))
        with self.assertRaises(m.HouseMismatch) as ctx:
            m.parse_item_page(html("4245-listed-now-us-pvp.html"), 4245)
        self.assertIn("440477", str(ctx.exception))
        self.assertIn("US PvP", str(ctx.exception))


class Gaps(unittest.TestCase):
    def test_flag_over_25_percent_buyout_only(self):
        m = load()
        parsed = m.parse_item_page(html("8170-gap.html"), 8170)
        # BBB min 30s vs FAH min 15s 97c is well over 25%. BBB MV (22s 2c) vs
        # FAH median (23s 17c) would not be, and must not drive the flag.
        row = m.compare_item(parsed, {"min_unit": 1597, "median_unit": 2317, "quantity": 2755},
                             "2026-11-23T23:25:09Z")
        self.assertTrue(row["flagged"])
        self.assertEqual(row["status"], "flagged")
        self.assertGreater(row["buyout_gap_pct"], 25)
        mv_gap = m.gap_pct(parsed["bbb_market_value"], 2317)
        self.assertLess(mv_gap, 25)

    def test_no_flag_when_buyouts_match(self):
        m = load()
        parsed = m.parse_item_page(html("4245-us-pve-alliance.html"), 4245)
        row = m.compare_item(parsed, {"min_unit": 2040, "median_unit": 2042, "quantity": 487},
                             "2026-11-23T23:25:09Z")
        self.assertFalse(row["flagged"])
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["buyout_gap_pct"], 0.0)

    def test_missing_fah(self):
        m = load()
        parsed = m.parse_item_page(html("4234-us-pve-alliance.html"), 4234)
        row = m.compare_item(parsed, None, "2026-11-23T23:25:09Z")
        self.assertEqual(row["status"], "missing_fah")
        self.assertFalse(row["flagged"])
        self.assertEqual(row["bbb_lowest_buyout"], 45)

    def test_listings_are_not_units(self):
        m = load()
        parsed = m.parse_item_page(html("4305-us-pve-alliance.html"), 4305)
        row = m.compare_item(parsed, {"min_unit": 857, "median_unit": 859, "quantity": 956},
                             "2026-11-23T23:25:09Z")
        self.assertEqual(row["bbb_listings"], 104)
        self.assertEqual(row["fah_quantity"], 956)
        self.assertFalse(row["flagged"])
        self.assertEqual(row["bbb_lowest_buyout"], 857)


class UrlsAndFetch(unittest.TestCase):
    def test_allowed_item_urls(self):
        m = load()
        self.assertTrue(m.allowed_item_url("https://bootybaybroker.com/forever/item/4245"))
        self.assertTrue(m.allowed_item_url(
            "https://bootybaybroker.com/forever/item/4245/small-silk-pack"))
        self.assertFalse(m.allowed_item_url(
            "https://bootybaybroker.com/api/prices/summary?itemId=4245"))
        self.assertFalse(m.allowed_item_url("https://bootybaybroker.com/api/realms?gameVersion=forever"))
        self.assertFalse(m.allowed_item_url("https://example.com/forever/item/4245"))
        self.assertFalse(m.allowed_item_url("https://bootybaybroker.com/forever/ah"))

    def test_fetch_uses_item_page_and_user_agent(self):
        m = load()
        calls = []
        body = html("4245-us-pve-alliance.html")

        def opener(req, timeout=None):
            calls.append((req.full_url, req.get_header("User-agent") or req.headers.get("User-Agent"), timeout))
            return Resp(body, "https://bootybaybroker.com/forever/item/4245/small-silk-pack")

        slept = []
        with tempfile.TemporaryDirectory() as d:
            got = m.fetch_item_html(4245, opener, slept.append, d, use_cache=False)
            cached = os.path.isfile(os.path.join(d, "4245.html"))
        self.assertEqual(got, body)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "https://bootybaybroker.com/forever/item/4245")
        self.assertEqual(calls[0][1], m.USER_AGENT)
        self.assertEqual(slept, [m.PAUSE_S])
        self.assertGreaterEqual(m.PAUSE_S, 2.0)
        self.assertTrue(cached)

    def test_fetch_refuses_api_response_url(self):
        m = load()

        def opener(req, timeout=None):
            return Resp("{}", "https://bootybaybroker.com/api/prices/summary?itemId=4245")

        with tempfile.TemporaryDirectory() as d, self.assertRaises(m.CrosscheckError) as ctx:
            m.fetch_item_html(4245, opener, lambda s: None, d, use_cache=False)
        self.assertIn("/api/", str(ctx.exception))
        self.assertFalse(os.path.exists(os.path.join(d, "4245.html")))

    def test_redirect_handler_blocks_api(self):
        m = load()
        handler = m.ItemPageRedirect()
        req = Request("https://bootybaybroker.com/forever/item/4245",
                      headers={"User-Agent": m.USER_AGENT})
        with self.assertRaises(m.CrosscheckError) as ctx:
            handler.redirect_request(
                req, fp=None, code=302, msg="Found", headers={},
                newurl="https://bootybaybroker.com/api/page-data/item?itemId=4245")
        self.assertIn("/api/", str(ctx.exception))

    def test_from_cache_does_not_call_network(self):
        m = load()

        def opener(req, timeout=None):
            raise AssertionError("should not hit the network")

        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "4245.html")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(html("4245-us-pve-alliance.html"))
            got = m.fetch_item_html(4245, opener, lambda s: None, d, use_cache=True)
        self.assertIn("data-market=\"438096\"", got)

    def test_max_ids(self):
        m = load()
        with self.assertRaises(m.CrosscheckError):
            m.parse_ids(",".join(str(i) for i in range(1, m.MAX_IDS + 2)))
        self.assertEqual(m.parse_ids("4245,4245,4305"), [4245, 4305])


class ReportAndMain(unittest.TestCase):
    def opener_for(self, mapping):
        def opener(req, timeout=None):
            url = req.full_url
            if "/api/" in url:
                raise AssertionError(f"test opener must not be asked for {url}")
            item_id = int(url.rstrip("/").split("/")[-1])
            name = mapping[item_id]
            final = f"https://bootybaybroker.com/forever/item/{item_id}/slug"
            return Resp(html(name), final)
        return opener

    def test_report_four_items(self):
        m = load()
        with open(prices_path(), encoding="utf-8") as fh:
            prices = json.load(fh)
        mapping = {
            4245: "4245-us-pve-alliance.html",
            4305: "4305-us-pve-alliance.html",
            4234: "4234-us-pve-alliance.html",
            8170: "8170-gap.html",
        }
        with tempfile.TemporaryDirectory() as d:
            doc = m.report(
                [4245, 4305, 4234, 8170], prices, self.opener_for(mapping),
                lambda s: None, d, use_cache=False)
        by_id = {it["item_id"]: it for it in doc["items"]}
        self.assertEqual(doc["bbb_realm_id"], 438096)
        self.assertEqual(doc["bbb_auction_house_id"], 2)
        self.assertEqual(doc["forever_ah_house"], "us-111")
        self.assertIn("booty_bay_broker", doc["market_value_definitions"])
        self.assertEqual(by_id[4245]["status"], "ok")
        self.assertFalse(by_id[4245]["flagged"])
        self.assertEqual(by_id[4305]["status"], "ok")
        self.assertEqual(by_id[4305]["bbb_listings"], 104)
        self.assertEqual(by_id[4305]["fah_quantity"], 956)
        self.assertEqual(by_id[4234]["status"], "missing_fah")
        self.assertEqual(by_id[8170]["status"], "flagged")
        self.assertTrue(by_id[8170]["flagged"])
        self.assertEqual(by_id[4245]["bbb_scanned_at_ct"], "2026-11-23 17:25:09 CT")

    def test_main_refuses_wrong_house_exit_2(self):
        m = load()

        def opener(req, timeout=None):
            return Resp(html("4245-horde.html"),
                        "https://bootybaybroker.com/forever/item/4245/small-silk-pack")

        with tempfile.TemporaryDirectory() as d:
            buf, err = io.StringIO(), io.StringIO()
            with redirect_stdout(buf), redirect_stderr(err):
                code = m.main(
                    ["--ids", "4245", "--prices", prices_path(), "--cache-dir", d, "--json"],
                    opener=opener, sleep=lambda s: None)
        self.assertEqual(code, 2)
        doc = json.loads(buf.getvalue())
        self.assertEqual(doc["items"][0]["status"], "refused")

    def test_main_ok_json(self):
        m = load()

        def opener(req, timeout=None):
            return Resp(html("4245-us-pve-alliance.html"),
                        "https://bootybaybroker.com/forever/item/4245/small-silk-pack")

        with tempfile.TemporaryDirectory() as d:
            buf, err = io.StringIO(), io.StringIO()
            with redirect_stdout(buf), redirect_stderr(err):
                code = m.main(
                    ["--ids", "4245", "--prices", prices_path(), "--cache-dir", d, "--json"],
                    opener=opener, sleep=lambda s: None)
        self.assertEqual(code, 0, err.getvalue())
        doc = json.loads(buf.getvalue())
        self.assertEqual(doc["items"][0]["status"], "ok")
        self.assertEqual(doc["items"][0]["bbb_lowest_buyout"], 2040)
        self.assertEqual(doc["attribution"], m.ATTRIBUTION)
        self.assertEqual(m.ATTRIBUTION, "Price data: Booty Bay Broker (bootybaybroker.com)")

    def test_attribution_in_table_and_failure(self):
        m = load()
        with open(prices_path(), encoding="utf-8") as fh:
            prices = json.load(fh)
        parsed = m.parse_item_page(html("4245-us-pve-alliance.html"), 4245)
        doc = {
            "bbb_house": m.BBB_MARKET_LABEL,
            "bbb_realm_id": m.BBB_REALM_ID,
            "bbb_auction_house_id": m.BBB_HOUSE_ID,
            "forever_ah_house": "us-111",
            "forever_ah_as_of": prices["as_of"],
            "forever_ah_as_of_ct": "2026-11-23 17:25:09 CT",
            "market_value_definitions": m.MV_DEFINITIONS,
            "flag_threshold_pct": m.FLAG_PCT,
            "fah_quantity_note": "note",
            "attribution": m.ATTRIBUTION,
            "items": [m.compare_item(parsed, prices["prices"]["4245"], prices["as_of"])],
        }
        table = m.format_table(doc)
        self.assertTrue(table.startswith(m.ATTRIBUTION + "\n"))
        self.assertIn("permissions/bootybaybroker-2026-11-23.md", m.PERMISSION)
        # Failure path also credits BBB.
        with tempfile.TemporaryDirectory() as d:
            buf, err = io.StringIO(), io.StringIO()
            with redirect_stdout(buf), redirect_stderr(err):
                code = m.main(
                    ["--ids", "4245", "--prices", os.path.join(d, "missing.json"), "--cache-dir", d],
                    opener=lambda *a, **k: (_ for _ in ()).throw(AssertionError("no BBB")),
                    sleep=lambda s: None)
        self.assertEqual(code, 2)
        self.assertIn(m.ATTRIBUTION, err.getvalue())

    def test_wrong_fah_house_fails_before_bbb(self):
        m = load()
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, "us-110.json")
            with open(prices_path(), encoding="utf-8") as fh:
                doc = json.load(fh)
            doc["house"] = "us-110"
            doc["house_id"] = 110
            doc["house_key"] = 2
            with open(bad, "w", encoding="utf-8") as fh:
                json.dump(doc, fh)
            buf, err = io.StringIO(), io.StringIO()
            with redirect_stdout(buf), redirect_stderr(err):
                code = m.main(
                    ["--ids", "4245", "--prices", bad, "--cache-dir", d],
                    opener=lambda *a, **k: (_ for _ in ()).throw(AssertionError("no BBB")),
                    sleep=lambda s: None)
        self.assertEqual(code, 2)
        self.assertIn("us-111", err.getvalue())


if __name__ == "__main__":
    unittest.main()
