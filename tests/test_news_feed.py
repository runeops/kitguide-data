"""T-006: poll Blizzard's Forever news feed into news_seen. Offline only:
recorded, trimmed API fixture + fake opener; temp SQLite DBs built from
db/schema.sql (never the real waypoint.db)."""
import copy, http.client, io, json, os, sqlite3, sys, tempfile, unittest
from unittest import mock
from contextlib import redirect_stdout, redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from waypoint import news_feed as nf  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "news_feed", "page1.json")
HOTFIX_URL = "https://news.blizzard.com/en-us/article/24315281/wow-forever-hotfixes-november-20-2026"
NOW = "2026-11-23 17:02:00"


def page1():
    with open(FIX, encoding="utf-8") as fh:
        return json.load(fh)


def item(news_id, title, summary, last="2026-11-22T18:00:00Z", slug="x",
         url=None, category="News"):
    return {"contentId": "blt-test", "contentType": "blogs", "properties": {
        "title": title, "summary": summary, "category": category, "lastUpdated": last,
        "newsUrl": url or f"https://news.blizzard.com/en-us/article/{news_id}/{slug}",
        "newsId": str(news_id), "newsSlug": slug}}


def payload(items):
    return {"feed": {"contentItems": items, "pagination": {
        "offset": 0, "limit": 24, "feedOffset": 0, "feedLimit": 24, "hasNextPage": False}}}


MIDNIGHT = item(99000001, "Midnight: Echoes of the Worldcore Patch Notes",
                "Patch notes for Midnight 12.2 in modern World of Warcraft.", slug="midnight-echoes-patch-notes")
OCT_HOTFIX = item(99000002, "WoW: Forever Hotfixes - October 1, 2026",
                     "A list of hotfixes for World of Warcraft: Forever.", last="2026-10-01T20:00:00Z",
                     slug="wow-forever-hotfixes-october-1-2026")


class Base(unittest.TestCase):
    def setUp(self):
        fd, self.db = tempfile.mkstemp(suffix=".db"); os.close(fd)
        with open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8") as fh:
            sql = fh.read()
        con = sqlite3.connect(self.db); con.executescript(sql); con.close()
        self.con = nf.connect(self.db)

    def tearDown(self):
        self.con.close(); os.unlink(self.db)

    def rows(self):
        return self.con.execute("SELECT url, title, kind, published_at, content_hash, reported_at "
                                "FROM news_seen ORDER BY id").fetchall()

    def poll(self, doc):
        return nf.poll(self.con, nf.items_from_page(doc))


class Poll(Base):
    def test_fixture_items_append_once(self):
        doc = page1()
        n = len(doc["feed"]["contentItems"])
        res = self.poll(doc)
        self.assertEqual(res["inserted"], n)  # all 24 recorded items are Forever-tagged
        rows = self.rows()
        self.assertEqual(len(rows), n)
        self.assertTrue(all(r[2] == "official" for r in rows))
        self.assertTrue(all(r[5] is None for r in rows), "new rows start unreported")

    def test_second_poll_same_payload_inserts_nothing(self):
        self.poll(page1())
        res = self.poll(page1())
        self.assertEqual(res["inserted"], 0)
        self.assertEqual(res["already_seen"], len(page1()["feed"]["contentItems"]))
        self.assertEqual(len(self.rows()), len(page1()["feed"]["contentItems"]))

    def hot(self, doc):
        return next(i for i in doc["feed"]["contentItems"] if i["properties"]["newsUrl"] == HOTFIX_URL)

    def test_living_page_content_change_inserts_second_row(self):
        self.poll(page1())
        doc = page1()
        self.hot(doc)["properties"]["summary"] += " Updated November 22."
        self.hot(doc)["properties"]["lastUpdated"] = "2026-11-23T01:30:00Z"
        res = self.poll(doc)
        self.assertEqual(res["inserted"], 1)
        hot_rows = [r for r in self.rows() if r[0] == HOTFIX_URL]
        self.assertEqual(len(hot_rows), 2)
        self.assertNotEqual(hot_rows[0][4], hot_rows[1][4])
        self.assertEqual([r[3] for r in hot_rows], ["2026-11-21T00:18:18Z", "2026-11-23T01:30:00Z"])

    def test_title_change_inserts_second_row(self):
        self.poll(page1())
        doc = page1()
        self.hot(doc)["properties"]["title"] += " (Updated)"
        self.assertEqual(self.poll(doc)["inserted"], 1)

    def test_last_updated_only_change_adds_an_update_row(self):
        # Forever hotfix posts grow in place; a body-only edit shows up only as a new lastUpdated.
        self.poll(page1())
        nf.mark_reported(self.con, [r["id"] for r in nf.unreported(self.con)], now=NOW)
        doc = page1()
        self.hot(doc)["properties"]["lastUpdated"] = "2026-11-23T05:00:00Z"
        self.assertEqual(self.poll(doc)["inserted"], 1)
        new = nf.unreported(self.con)
        self.assertEqual([(r["url"], r["is_update"], r["published_at"]) for r in new],
                         [(HOTFIX_URL, True, "2026-11-23T05:00:00Z")])

    def test_whitespace_only_change_inserts_nothing(self):
        self.poll(page1())
        doc = page1()
        self.hot(doc)["properties"]["summary"] = "  " + self.hot(doc)["properties"]["summary"].replace(" ", "  ") + "\n"
        self.assertEqual(self.poll(doc)["inserted"], 0)

    def test_hash_covers_last_updated_and_text(self):
        a = item(1, "WoW: Forever Hotfixes", "v1"); b = copy.deepcopy(a)
        b["properties"]["lastUpdated"] = "2026-12-01T00:00:00Z"
        self.assertNotEqual(nf.content_hash(a["properties"]), nf.content_hash(b["properties"]))
        c = copy.deepcopy(a); c["properties"]["summary"] = "v2"
        self.assertNotEqual(nf.content_hash(a["properties"]), nf.content_hash(c["properties"]))
        d = copy.deepcopy(a); d["properties"]["summary"] = "  v1 \n"
        self.assertEqual(nf.content_hash(a["properties"]), nf.content_hash(d["properties"]))

    def test_identity_is_news_id_else_url(self):
        p = item(24315281, "WoW: Forever Hotfixes", "x")["properties"]
        self.assertEqual(nf.identity(p), "news:24315281")
        h = nf.content_hash(p)
        self.assertTrue(h.startswith("news:24315281#"))
        self.assertRegex(h[-64:], r"^[0-9a-f]{64}$")
        self.assertEqual(nf.identity_of_hash(h), "news:24315281")
        for missing in (None, "", "abc", "12a", " 1"):
            q = dict(p, newsId=missing)
            self.assertEqual(nf.identity(q), "url:" + p["newsUrl"], repr(missing))
        q = dict(p, newsId=24315281)  # a JSON number is the same id
        self.assertEqual(nf.identity(q), "news:24315281")
        q = dict(p); del q["newsId"]
        self.assertEqual(nf.identity_of_hash(nf.content_hash(q)), "url:" + p["newsUrl"])

    def test_url_change_on_same_news_id_is_an_update(self):
        # The hotfix slug carries the date; a new batch can arrive under a new URL with the same newsId.
        self.poll(page1())
        nf.mark_reported(self.con, [r["id"] for r in nf.unreported(self.con)], now=NOW)
        doc = page1()
        hot = self.hot(doc)["properties"]
        new_url = "https://news.blizzard.com/en-us/article/24315281/wow-forever-hotfixes-november-24-2026"
        hot.update(newsUrl=new_url, title="WoW: Forever Hotfixes - November 24, 2026",
                   lastUpdated="2026-11-24T23:00:00Z")
        self.assertEqual(self.poll(doc)["inserted"], 1)
        self.assertEqual([(r["url"], r["is_update"]) for r in nf.unreported(self.con)], [(new_url, True)])

    def test_url_only_change_on_same_news_id_is_an_update(self):
        self.poll(page1())
        nf.mark_reported(self.con, [r["id"] for r in nf.unreported(self.con)], now=NOW)
        doc = page1()
        new_url = HOTFIX_URL.replace("november-20", "november-21")
        self.hot(doc)["properties"]["newsUrl"] = new_url
        self.assertEqual(self.poll(doc)["inserted"], 1)
        self.assertEqual([(r["url"], r["is_update"]) for r in nf.unreported(self.con)], [(new_url, True)])
        self.assertEqual(self.poll(doc)["inserted"], 0, "re-polling the moved item adds nothing")

    def test_different_news_ids_are_different_items(self):
        a = item(1, "WoW: Forever Hotfixes", "World of Warcraft: Forever fixes", slug="same")
        b = item(2, "WoW: Forever Hotfixes", "World of Warcraft: Forever fixes", slug="other")
        self.poll(payload([a, b]))
        self.assertEqual([r["is_update"] for r in nf.unreported(self.con)], [False, False])

    def test_missing_news_id_falls_back_to_url(self):
        a = item(3, "WoW: Forever Hotfixes", "World of Warcraft: Forever fixes")
        del a["properties"]["newsId"]
        self.poll(payload([a]))
        nf.mark_reported(self.con, [r["id"] for r in nf.unreported(self.con)], now=NOW)
        a["properties"]["lastUpdated"] = "2026-11-25T00:00:00Z"
        self.assertEqual(self.poll(payload([a]))["inserted"], 1)
        self.assertEqual([r["is_update"] for r in nf.unreported(self.con)], [True])

    def test_non_forever_item_not_stored(self):
        res = self.poll(payload([MIDNIGHT, OCT_HOTFIX]))
        self.assertEqual(res["inserted"], 1)
        self.assertEqual(res["skipped_not_forever"], 1)
        self.assertNotIn(MIDNIGHT["properties"]["newsUrl"], [r[0] for r in self.rows()])

    def test_mixed_roundup_with_forever_content_is_stored(self):
        doc = page1()
        url = "https://news.blizzard.com/en-us/article/24313102/wow-weekly-highlights-midnight-12-1-5-worldcore-wow-forever-and-more"
        self.poll(doc)
        self.assertIn(url, [r[0] for r in self.rows()])

    def test_stored_url_is_official_news_url(self):
        doc = page1()
        self.poll(doc)
        urls = [r[0] for r in self.rows()]
        self.assertEqual(urls, [i["properties"]["newsUrl"] for i in doc["feed"]["contentItems"]])
        self.assertIn(HOTFIX_URL, urls)

    def test_mirror_url_is_never_stored(self):
        mirror = item(5, "WoW: Forever Hotfixes", "World of Warcraft: Forever fixes",
                      url="https://foreverdb.example/news/5")
        res = self.poll(payload([mirror]))
        self.assertEqual((res["inserted"], res["skipped_unofficial_url"]), (0, 1))
        self.assertEqual(self.rows(), [])

    def test_unparsable_url_fails_loudly_and_writes_nothing(self):
        bad = item(7, "WoW: Forever x", "World of Warcraft: Forever y", url="https://[")
        with self.assertRaises(nf.FeedError):
            self.poll(payload([OCT_HOTFIX, bad]))
        self.assertEqual(self.rows(), [])

    def test_malformed_item_fails_loudly_and_writes_nothing(self):
        bad = item(6, "WoW: Forever x", "World of Warcraft: Forever y"); del bad["properties"]["lastUpdated"]
        with self.assertRaises(nf.FeedError):
            self.poll(payload([OCT_HOTFIX, bad]))
        self.assertEqual(self.rows(), [])

    def test_missing_table_fails_loudly(self):
        fd, path = tempfile.mkstemp(suffix=".db"); os.close(fd)
        try:
            with self.assertRaises(nf.FeedError):
                nf.connect(path)
        finally:
            os.unlink(path)


class Forever(unittest.TestCase):
    def test_rule(self):
        yes = ["WoW: Forever Hotfixes", "Choose Your Ruleset in World of Warcraft: Forever",
               "WoW: Forever– Watch Forging Forever"]
        for t in yes:
            self.assertTrue(nf.is_forever({"title": t, "summary": ""}), t)
        no = [("Midnight 12.2 Patch Notes", "Modern World of Warcraft."),
              ("Classic Era Hardcore Update", "World of Warcraft Classic."),
              ("Gods of Zul'Aman", "Burning Crusade Classic Anniversary content update."),
              ("Love the game forever", "A forever-themed sale."),
              ("WoW Forevermore", "World of Warcraft Forevermore bundle.")]
        for t, s in no:
            self.assertFalse(nf.is_forever({"title": t, "summary": s}), t)
        self.assertTrue(nf.is_forever({"title": "Prepare for Forever, Try Midnight",
                                       "summary": "the global launch of World of Warcraft: Forever"}))

    def check(self, title):
        self.assertTrue(nf.is_forever({"title": title, "summary": ""}), title)
        self.assertTrue(nf.is_forever({"title": "News", "summary": f"About {title} today."}), title)

    def test_no_colon(self):
        self.check("WoW Forever Hotfixes")

    def test_full_name_no_colon(self):
        self.check("World of Warcraft Forever Patch Notes")

    def test_registered_mark(self):
        self.check("WoW®: Forever Hotfixes")
        self.check("World of Warcraft®: Forever Raid Overview")

    def test_trademark_mark(self):
        self.check("WoW™: Forever Hotfixes")

    def test_en_dash(self):
        self.check("WoW – Forever Hotfixes")

    def test_em_dash(self):
        self.check("WoW — Forever Hotfixes")
        self.check("World of Warcraft—Forever Hotfixes")

    def test_hyphen(self):
        self.check("WoW - Forever Hotfixes")
        self.check("WoW-Forever Hotfixes")


class OfficialUrl(unittest.TestCase):
    def test_accepts_official_hosts(self):
        for u in (HOTFIX_URL, "https://worldofwarcraft.blizzard.com/en-us/news/24315281/x",
                  "https://NEWS.blizzard.com/en-us/article/1/x"):
            self.assertTrue(nf.is_official_url(u), u)

    def test_rejects_bypasses(self):
        bad = ["https://evil.net\\@news.blizzard.com/a", "https://evil.net\\news.blizzard.com/a",
               "https://user:pw@news.blizzard.com/a", "https://news.blizzard.com@evil.net/a",
               "https://news.blizzard.com:8443/a", "https://news.blizzard.com:abc/a",
               "https://news.blizzard.com:/a",
               " https://news.blizzard.com/a", "https://news.blizzard.com/a b", "https://news.blizzard.com/a\tb",
               "https://news.blizzard.com/a\n", "http://news.blizzard.com/a", "https://evilblizzard.com/a",
               "https://news.blizzard.com.evil.net/a", "https://news.blizzard.com./a",
               "https://www.news.blizzard.com/a", "//news.blizzard.com/a", "https:news.blizzard.com/a"]
        for u in bad:
            self.assertFalse(nf.is_official_url(u), repr(u))

    def test_unparsable_raises_feed_error(self):
        with self.assertRaises(nf.FeedError):
            nf.is_official_url("https://[")


class Redirects(unittest.TestCase):
    def test_off_host_or_http_redirect_refused(self):
        import urllib.request
        h = nf.OfficialRedirects()
        req = urllib.request.Request(nf.FEED_URL)
        for target in ("https://evil.net/feed", "http://news.blizzard.com/feed",
                       "https://user@news.blizzard.com/feed"):
            with self.assertRaises(nf.FeedError):
                h.redirect_request(req, None, 302, "Found", {}, target)
        self.assertIsNotNone(h.redirect_request(req, None, 302, "Found", {}, "https://news.blizzard.com/en-us/api/x"))


class Http(unittest.TestCase):
    def test_capped_read(self):
        self.assertEqual(nf.read_capped(io.BytesIO(b"abc"), 3), b"abc")
        with self.assertRaises(nf.FeedError):
            nf.read_capped(io.BytesIO(b"abcd"), 3)

    def test_protocol_errors_become_feed_error(self):
        for exc in (http.client.IncompleteRead(b""), http.client.BadStatusLine("x")):
            with mock.patch.object(nf.OPENER, "open", side_effect=exc):
                with self.assertRaises(nf.FeedError):
                    nf.http_get(nf.FEED_URL)


class Fetch(Base):
    def test_one_request_even_when_has_next_page(self):
        p1 = page1()
        self.assertTrue(p1["feed"]["pagination"]["hasNextPage"])
        urls = []

        def opener(url):
            urls.append(url)
            return json.dumps(p1).encode("utf-8")

        items, has_next = nf.fetch_feed(opener)
        self.assertTrue(has_next)
        self.assertEqual(urls, [nf.FEED_URL], "page 1 only: one request, no offset param")
        self.assertNotIn("offset", urls[0].lower())
        n = len(p1["feed"]["contentItems"])
        self.assertEqual(len(items), n)
        self.assertEqual(nf.poll(self.con, items)["inserted"], n)
        self.assertEqual([r[0] for r in self.rows()], [i["properties"]["newsUrl"] for i in p1["feed"]["contentItems"]])

    def test_bad_shape_fails_loudly(self):
        with self.assertRaises(nf.FeedError):
            nf.fetch_feed(lambda url: b'{"feed": {}}')
        with self.assertRaises(nf.FeedError):
            nf.fetch_feed(lambda url: b"<html>")


class Digest(Base):
    def test_unreported_then_mark_reported(self):
        self.poll(page1())
        new = nf.unreported(self.con)
        self.assertEqual(len(new), len(page1()["feed"]["contentItems"]))
        pubs = [r["published_at"] for r in new]
        self.assertEqual(pubs, sorted(pubs), "publish order")
        self.assertEqual(new[-1]["url"], HOTFIX_URL)
        self.assertEqual(new[-1]["published_ct"], "2026-11-20 18:18 CST")
        n = nf.mark_reported(self.con, [r["id"] for r in new], now=NOW)
        self.assertEqual(n, len(new))
        self.assertEqual(nf.unreported(self.con), [])
        self.assertTrue(all(r[5] == NOW for r in self.rows()))

    def test_only_new_rows_after_second_poll(self):
        self.poll(page1())
        nf.mark_reported(self.con, [r["id"] for r in nf.unreported(self.con)], now=NOW)
        self.poll(payload([OCT_HOTFIX]))
        new = nf.unreported(self.con)
        self.assertEqual([r["url"] for r in new], [OCT_HOTFIX["properties"]["newsUrl"]])

    def reported(self):
        return self.con.execute("SELECT id, reported_at FROM news_seen WHERE reported_at IS NOT NULL "
                                "ORDER BY id").fetchall()

    def test_mark_reported_rerun_is_a_no_op(self):
        self.poll(page1())
        ids = [r["id"] for r in nf.unreported(self.con)]
        self.assertEqual(nf.mark_reported(self.con, ids[:2], now=NOW), 2)
        before = self.reported()
        self.assertEqual(nf.mark_reported(self.con, ids[:2], now="2026-11-24 17:00:00"), 0)
        self.assertEqual(self.reported(), before, "already-reported timestamps never change")
        self.assertEqual(nf.mark_reported(self.con, ids[1:3], now="2026-11-24 17:00:00"), 1)
        self.assertEqual(self.reported(), sorted(before + [(ids[2], "2026-11-24 17:00:00")]))

    def test_mark_reported_unknown_or_non_official_changes_nothing(self):
        self.poll(page1())
        ids = [r["id"] for r in nf.unreported(self.con)]
        with self.assertRaises(nf.FeedError):
            nf.mark_reported(self.con, [ids[0], 999999], now=NOW)
        self.con.execute("INSERT INTO news_seen(url,title,kind,published_at,content_hash,reported_at) "
                         "VALUES('https://example.org/c','c','community','2026-11-22',NULL,NULL)")
        self.con.commit()
        cid = self.con.execute("SELECT id FROM news_seen WHERE kind='community'").fetchone()[0]
        with self.assertRaises(nf.FeedError):
            nf.mark_reported(self.con, [ids[0], cid], now=NOW)
        self.assertEqual(self.reported(), [])

    def test_unreported_flags_updates_of_known_urls(self):
        self.poll(page1())
        nf.mark_reported(self.con, [r["id"] for r in nf.unreported(self.con)], now=NOW)
        doc = page1()
        hot = next(i for i in doc["feed"]["contentItems"] if i["properties"]["newsUrl"] == HOTFIX_URL)
        hot["properties"]["summary"] += " More fixes."
        self.poll(payload([hot, OCT_HOTFIX]))
        flags = {r["url"]: r["is_update"] for r in nf.unreported(self.con)}
        self.assertEqual(flags, {HOTFIX_URL: True, OCT_HOTFIX["properties"]["newsUrl"]: False})

    def test_community_rows_are_not_digest_input(self):
        self.con.execute("INSERT INTO news_seen(url,title,kind,published_at,content_hash,reported_at) "
                         "VALUES('https://example.org/x','c','community','2026-11-22',NULL,NULL)")
        self.con.commit()
        self.assertEqual(nf.unreported(self.con), [])


class Cli(Base):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = nf.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_poll_from_file_then_digest_flow(self):
        code, out, _ = self.run_cli("poll", "--db", self.db, "--from-file", FIX)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["inserted"], len(page1()["feed"]["contentItems"]))
        code, out, _ = self.run_cli("unreported", "--db", self.db)
        self.assertEqual(code, 0)
        rows = json.loads(out)
        ids = ",".join(str(r["id"]) for r in rows)
        code, out, _ = self.run_cli("mark-reported", "--db", self.db, "--ids", ids, "--now", NOW)
        self.assertEqual(code, 0)
        code, out, _ = self.run_cli("unreported", "--db", self.db)
        self.assertEqual((code, out), (0, ""), "nothing new: exit 0, print nothing")

    def assert_clean_2(self, *args):
        code, out, err = self.run_cli(*args)
        self.assertEqual(code, 2, (args, out, err))
        self.assertIn("news_feed:", err)
        self.assertNotIn("Traceback", err)
        return err

    def write_page(self, doc):
        path = self.db + ".page.json"
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        self.addCleanup(os.unlink, path)
        return path

    def test_has_next_page_is_an_output_field_not_a_warning(self):
        for cmd in ("poll", "seed"):
            code, out, err = self.run_cli(cmd, "--db", self.db, "--from-file", FIX)
            self.assertEqual(code, 0)
            self.assertIs(json.loads(out)["has_next_page"], True)
            self.assertEqual(err, "", "no stderr warning for hasNextPage")
        code, out, err = self.run_cli("poll", "--db", self.db, "--from-file", self.write_page(payload([OCT_HOTFIX])))
        self.assertEqual(code, 0)
        self.assertIs(json.loads(out)["has_next_page"], False)
        self.assertEqual(err, "")

    def test_empty_feed_exits_2(self):
        self.assert_clean_2("poll", "--db", self.db, "--from-file", self.write_page(payload([])))

    def test_bad_url_in_feed_exits_2(self):
        bad = item(7, "WoW: Forever x", "World of Warcraft: Forever y", url="https://[")
        self.assert_clean_2("poll", "--db", self.db, "--from-file", self.write_page(payload([bad])))
        self.assertEqual(self.rows(), [])

    def test_oversized_response_exits_2(self):
        with mock.patch.object(nf, "MAX_BYTES", 1000):
            self.assert_clean_2("poll", "--db", self.db, "--from-file", FIX)
        self.assertEqual(self.rows(), [])

    def test_bad_ids_exit_2(self):
        self.run_cli("poll", "--db", self.db, "--from-file", FIX)
        for ids in ("", ",", "1_0", "99999999999999999999999", "abc", "-1", "1,,2", " 1"):
            self.assert_clean_2("mark-reported", "--db", self.db, "--ids", ids, "--now", NOW)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM news_seen WHERE reported_at IS NOT NULL").fetchone()[0], 0)

    def test_bad_now_exit_2(self):
        self.run_cli("poll", "--db", self.db, "--from-file", FIX)
        for now in ("banana", "", "2026-1-1 1:1:1", "2026-11-23T17:02:00", "2026-13-40 25:00:00", "9" * 5000):
            self.assert_clean_2("mark-reported", "--db", self.db, "--ids", "1", "--now", now)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM news_seen WHERE reported_at IS NOT NULL").fetchone()[0], 0)

    def test_missing_db_exits_2_and_is_not_created(self):
        missing = self.db + ".missing.db"
        for cmd in (("unreported",), ("poll", "--from-file", FIX), ("seed", "--from-file", FIX),
                    ("mark-reported", "--ids", "1")):
            self.assert_clean_2(cmd[0], "--db", missing, *cmd[1:])
            self.assertFalse(os.path.exists(missing), cmd)

    def test_mark_reported_rerun_exits_0(self):
        self.run_cli("poll", "--db", self.db, "--from-file", FIX)
        code, out, _ = self.run_cli("mark-reported", "--db", self.db, "--ids", "1,2", "--now", NOW)
        self.assertEqual((code, json.loads(out)["marked"]), (0, 2))
        code, out, _ = self.run_cli("mark-reported", "--db", self.db, "--ids", "1,2", "--now", "2026-11-24 17:00:00")
        self.assertEqual((code, json.loads(out)["marked"]), (0, 0))

    def test_seed_marks_current_items_without_listing(self):
        stray = "https://news.blizzard.com/en-us/article/1/older"
        self.con.execute("INSERT INTO news_seen(url,title,kind,published_at,content_hash,reported_at) "
                         "VALUES(?,'old','official','2026-01-01T00:00:00Z','h',NULL)", (stray,))
        self.con.commit()
        code, out, _ = self.run_cli("seed", "--db", self.db, "--from-file", FIX, "--now", NOW)
        self.assertEqual(code, 0)
        n = len(page1()["feed"]["contentItems"])
        doc = json.loads(out)
        self.assertEqual((doc["inserted"], doc["seeded"]), (n, n))
        self.assertNotIn("article/", out, "seed never lists items")
        self.assertNotIn("new", doc)
        self.assertEqual([r["url"] for r in nf.unreported(self.con)], [stray], "only current feed items are seeded")
        before = self.con.execute("SELECT id, reported_at FROM news_seen ORDER BY id").fetchall()
        code, out, _ = self.run_cli("seed", "--db", self.db, "--from-file", FIX, "--now", "2026-11-24 17:00:00")
        self.assertEqual((code, json.loads(out)["inserted"], json.loads(out)["seeded"]), (0, 0, 0))
        self.assertEqual(self.con.execute("SELECT id, reported_at FROM news_seen ORDER BY id").fetchall(), before)
        self.assertTrue(all(r[5] == NOW for r in self.rows() if r[0] != stray))

    def test_seed_covers_older_url_of_a_current_news_id(self):
        doc = page1()
        hot = next(i for i in doc["feed"]["contentItems"] if i["properties"]["newsUrl"] == HOTFIX_URL)
        old = copy.deepcopy(hot)
        old["properties"].update(newsUrl=HOTFIX_URL.replace("november-20", "november-13"),
                                 lastUpdated="2026-11-14T00:00:00Z")
        nf.poll(self.con, [old])
        code, out, _ = self.run_cli("seed", "--db", self.db, "--from-file", FIX, "--now", NOW)
        self.assertEqual(code, 0)
        self.assertEqual(nf.unreported(self.con), [])

    def test_cli_error_exit_2(self):
        code, _, err = self.run_cli("mark-reported", "--db", self.db, "--ids", "424242", "--now", NOW)
        self.assertEqual(code, 2)
        self.assertIn("news_feed:", err)


if __name__ == "__main__":
    unittest.main()
