"""ah_prices._get retries 429 once and 502/503/504 with backoff; fake openers and a recording sleep only."""
import email.message
import io
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from waypoint import ah_prices  # noqa: E402
from test_ah_leather import Resp, fake_opener  # noqa: E402

URL = "https://forever-ah.com/v1/houses"
OK = {"ok": True}


def http_error(code, retry_after=None, no_headers=False):
    hdrs = None if no_headers else email.message.Message()
    if retry_after is not None:
        hdrs["Retry-After"] = retry_after
    return urllib.error.HTTPError(URL, code, "err", hdrs, io.BytesIO(b""))


def scripted(*outcomes):
    """Each outcome is an exception to raise, raw bytes, or a JSON-able body."""
    calls = []
    queue = list(outcomes)

    def opener(req, timeout=None):
        calls.append(req)
        item = queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, bytes):
            return Resp(item)
        return Resp(json.dumps(item).encode())
    return opener, calls


class Base(unittest.TestCase):
    def run_get(self, *outcomes):
        opener, self.calls = scripted(*outcomes)
        self.waits = []
        return ah_prices._get(URL, opener, sleep=self.waits.append)

    def assertFails(self, message, *outcomes):
        with self.assertRaises(ah_prices.PricesError) as cm:
            self.run_get(*outcomes)
        self.assertEqual(str(cm.exception), message)


class Gateway(Base):
    def test_503_then_200(self):  # A1
        self.assertEqual(self.run_get(http_error(503), OK), OK)
        self.assertEqual((len(self.calls), self.waits), (2, [2]))
        for req in self.calls:
            self.assertEqual(req.get_header("User-agent"), ah_prices.USER_AGENT)

    def test_502_504_200(self):  # A2
        self.assertEqual(self.run_get(http_error(502), http_error(504), OK), OK)
        self.assertEqual((len(self.calls), self.waits), (3, [2, 4]))

    def test_three_503_fail_after_three(self):  # A3
        self.assertFails(f"GET {URL}: HTTP 503", http_error(503), http_error(503), http_error(503))
        self.assertEqual((len(self.calls), self.waits), (3, [2, 4]))


class RetryAfter(Base):  # A4
    def test_integer_honoured_and_capped(self):
        for code in (502, 503, 504):
            for value, wait in (("7", 7), ("120", 30), ("0", 0), (" 7 ", 7), ("99999999999999", 30)):
                self.assertEqual(self.run_get(http_error(code, value), OK), OK)
                self.assertEqual(self.waits, [wait], (code, value))

    def test_missing_or_bad_falls_back_to_backoff(self):
        bad = (None, "", "soon", "7.5", "-1", "Wed, 21 Oct 2026 07:28:00 GMT")
        for code in (502, 503, 504):
            for value in bad:
                self.assertEqual(self.run_get(http_error(code, value), http_error(code, value), OK), OK)
                self.assertEqual(self.waits, [2, 4], (code, value))
        self.assertEqual(self.run_get(http_error(503, no_headers=True), OK), OK)
        self.assertEqual(self.waits, [2])


class RateLimit(Base):  # A5
    def test_429_once_then_200(self):
        for value, wait in ((None, 5), ("", 5), ("12", 12), ("120", 30), ("0", 0)):
            self.assertEqual(self.run_get(http_error(429, value), OK), OK)
            self.assertEqual((len(self.calls), self.waits), (2, [wait]), value)

    def test_429_bad_retry_after_raises_at_once_as_before(self):
        for value in ("soon", "7.5", "Wed, 21 Oct 2026 07:28:00 GMT"):
            with self.assertRaises(ValueError, msg=value) as cm:
                self.run_get(http_error(429, value), OK)
            self.assertNotIsInstance(cm.exception, ah_prices.PricesError)
            self.assertEqual((len(self.calls), self.waits), (1, []), value)
        with self.assertRaises(AttributeError):
            self.run_get(http_error(429, no_headers=True), OK)
        self.assertEqual((len(self.calls), self.waits), (1, []))
        with self.assertRaises(ValueError):
            self.run_get(http_error(503), http_error(429, "soon"), OK)
        self.assertEqual((len(self.calls), self.waits), (2, [2]))

    def test_429_negative_retry_after_passed_through_as_before(self):
        self.assertEqual(self.run_get(http_error(429, "-3"), OK), OK)
        self.assertEqual(self.waits, [-3])
        opener, calls = scripted(http_error(429, "-3"), OK)
        with self.assertRaises(ValueError):  # default sleep is time.sleep: sleep(-3) refuses at once, as before
            ah_prices._get(URL, opener)

    def test_two_429_fail_after_two(self):
        self.assertFails(f"GET {URL}: HTTP 429", http_error(429), http_error(429), OK)
        self.assertEqual((len(self.calls), self.waits), (2, [5]))

    def test_mixed_never_more_than_three(self):
        self.assertEqual(self.run_get(http_error(503), http_error(429), OK), OK)
        self.assertEqual(self.waits, [2, 5])
        self.assertEqual(self.run_get(http_error(429), http_error(503), OK), OK)
        self.assertEqual(self.waits, [5, 4])
        self.assertFails(f"GET {URL}: HTTP 503", http_error(429), http_error(503), http_error(503), OK)
        self.assertEqual((len(self.calls), self.waits), (3, [5, 4]))
        self.assertFails(f"GET {URL}: HTTP 429", http_error(503), http_error(503), http_error(429), OK)
        self.assertEqual((len(self.calls), self.waits), (3, [2, 4]))


class OtherCodes(Base):  # A6
    def test_fail_at_once(self):
        for code in (400, 403, 404, 500, 501):
            self.assertFails(f"GET {URL}: HTTP {code}", http_error(code, "1"), OK)
            self.assertEqual((len(self.calls), self.waits), (1, []))


class NetworkErrors(Base):  # A7
    def test_fail_at_once(self):
        for outcome in (urllib.error.URLError("down"), TimeoutError("timed out"), b"not json", b"\xff\xfe"):
            with self.assertRaises(ah_prices.PricesError, msg=outcome) as cm:
                self.run_get(outcome, OK)
            self.assertTrue(str(cm.exception).startswith(f"GET {URL}: "))
            self.assertNotIn("HTTP", str(cm.exception))
            self.assertEqual((len(self.calls), self.waits), (1, []))

    def test_gateway_then_network_error_stops(self):
        with self.assertRaises(ah_prices.PricesError):
            self.run_get(http_error(503), urllib.error.URLError("down"), OK)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.waits, [2])


class ThroughMain(unittest.TestCase):  # A3 (main) and A8
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.out = os.path.join(self.tmp, "cache", "us-111-latest.json")
        self.waits = []

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def main(self, opener):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = ah_prices.main(["--out", self.out, "--no-db"], opener=opener, sleep=self.waits.append)
        return code, err.getvalue()

    def test_market_502_once(self):
        inner, _ = fake_opener({8170: (120, 150, 840)})
        seen = []

        def opener(req, timeout=None):
            seen.append(req.full_url)
            if "/market" in req.full_url and len(seen) == 2:
                raise http_error(502)
            return inner(req, timeout=timeout)
        code, err = self.main(opener)
        self.assertEqual(code, 0, err)
        pages = math.ceil(len(ah_prices.fetch_ids()) / ah_prices.MAX_IDS)
        self.assertEqual(self.waits, [ah_prices.PAUSE_S, 2] + [ah_prices.PAUSE_S] * (pages - 1))
        self.assertEqual(seen[1], seen[2])
        self.assertEqual(len(seen), 1 + pages + 1)
        doc, _ = ah_prices.load_prices(self.out)
        self.assertEqual(doc["prices"]["8170"]["min_unit"], 120)

    def test_houses_503_persistent_exit_2_no_cache(self):
        opener, calls = scripted(http_error(503), http_error(503), http_error(503))
        code, err = self.main(opener)
        self.assertEqual(code, ah_prices.EXIT_FETCH)
        self.assertIn(f"GET {URL}: HTTP 503", err)
        self.assertEqual((len(calls), self.waits), (3, [2, 4]))
        self.assertFalse(os.path.exists(os.path.dirname(self.out)))


if __name__ == "__main__":
    unittest.main()
