"""T-006: poll Blizzard's Forever news feed into news_seen. Offline only:
recorded, trimmed API fixture + fake opener; temp SQLite DBs built from
db/schema.sql (never the real waypoint.db)."""
import copy, io, json, os, sqlite3, sys, tempfile, unittest
from contextlib import redirect_stdout, redirect_stderr
from urllib.parse import parse_qs, urlsplit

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


def payload(items, has_next=False, offset=0, limit=24):
    return {"feed": {"contentItems": items, "pagination": {
        "offset": offset, "limit": limit, "feedOffset": offset, "feedLimit": limit, "hasNextPage": has_next}}}


MIDNIGHT = item(99000001, "Midnight: Echoes of the Worldcore Patch Notes",
                "Patch notes for Midnight 12.2 in modern World of Warcraft.", slug="midnight-echoes-patch-notes")
PAGE2_FOREVER = item(99000002, "WoW: Forever Hotfixes - October 1, 2026",
                     "A list of hotfixes for World of Warcraft: Forever.", last="2026-10-01T20:00:00Z",
                     slug="wow-forever-hotfixes-october-1-2026")


class FakeOpener:
    """Serves pages by the `offset` query value; records every URL asked for."""
    def __init__(self, pages):
        self.pages, self.urls = pages, []

    def __call__(self, url):
        self.urls.append(url)
        off = int(parse_qs(urlsplit(url).query).get("offset", ["0"])[0])
        return json.dumps(self.pages[off]).encode("utf-8")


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

    def test_living_page_update_inserts_second_row(self):
        self.poll(page1())
        doc = page1()
        hot = next(i for i in doc["feed"]["contentItems"] if i["properties"]["newsUrl"] == HOTFIX_URL)
        hot["properties"]["lastUpdated"] = "2026-11-23T01:30:00Z"
        res = self.poll(doc)
        self.assertEqual(res["inserted"], 1)
        hot_rows = [r for r in self.rows() if r[0] == HOTFIX_URL]
        self.assertEqual(len(hot_rows), 2)
        self.assertNotEqual(hot_rows[0][4], hot_rows[1][4])
        self.assertEqual([r[3] for r in hot_rows], ["2026-11-21T00:18:18Z", "2026-11-23T01:30:00Z"])

    def test_summary_change_alone_is_a_new_version(self):
        a = item(1, "WoW: Forever Hotfixes", "v1"); b = copy.deepcopy(a)
        b["properties"]["summary"] = "v2"
        self.assertNotEqual(nf.content_hash(a["properties"]), nf.content_hash(b["properties"]))

    def test_non_forever_item_not_stored(self):
        res = self.poll(payload([MIDNIGHT, PAGE2_FOREVER]))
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

    def test_malformed_item_fails_loudly_and_writes_nothing(self):
        bad = item(6, "WoW: Forever x", "World of Warcraft: Forever y"); del bad["properties"]["lastUpdated"]
        with self.assertRaises(nf.FeedError):
            self.poll(payload([PAGE2_FOREVER, bad]))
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
              ("Love the game forever", "A forever-themed sale.")]
        for t, s in no:
            self.assertFalse(nf.is_forever({"title": t, "summary": s}), t)
        self.assertTrue(nf.is_forever({"title": "Prepare for Forever, Try Midnight",
                                       "summary": "the global launch of World of Warcraft: Forever"}))


class Paging(Base):
    def test_follows_has_next_page(self):
        p1 = page1()
        pages = {0: p1, 24: payload([PAGE2_FOREVER, MIDNIGHT], has_next=False, offset=24)}
        op = FakeOpener(pages)
        items, info = nf.fetch_feed(op, sleep=lambda s: None)
        self.assertEqual(len(op.urls), 2, "must not stop after page 1 when hasNextPage is true")
        self.assertEqual(info["pages"], 2)
        self.assertEqual(len(items), len(p1["feed"]["contentItems"]) + 2)
        self.assertTrue(op.urls[0].startswith(nf.FEED_URL))
        self.assertIn("offset=24", op.urls[1])
        res = nf.poll(self.con, items)
        self.assertEqual(res["inserted"], len(p1["feed"]["contentItems"]) + 1)

    def test_stops_when_no_next_page(self):
        op = FakeOpener({0: payload([PAGE2_FOREVER])})
        items, info = nf.fetch_feed(op, sleep=lambda s: None)
        self.assertEqual((len(op.urls), len(items)), (1, 1))

    def test_stalled_pagination_stops_with_flag(self):
        # If the server ignores offset it serves page 1 again: stop, don't loop.
        p = payload([PAGE2_FOREVER], has_next=True)
        op = FakeOpener({0: p, 24: p})
        items, info = nf.fetch_feed(op, sleep=lambda s: None)
        self.assertTrue(info["pagination_stalled"])
        self.assertEqual(len(items), 1)
        self.assertEqual(len(op.urls), 2)

    def test_page_cap_fails_loudly(self):
        pages = {o: payload([item(1000 + o, "WoW: Forever n", "World of Warcraft: Forever")],
                            has_next=True, offset=o, limit=1) for o in range(0, 50)}
        with self.assertRaises(nf.FeedError):
            nf.fetch_feed(FakeOpener(pages), max_pages=3, sleep=lambda s: None)

    def test_bad_shape_fails_loudly(self):
        with self.assertRaises(nf.FeedError):
            nf.fetch_feed(lambda url: b'{"feed": {}}', sleep=lambda s: None)
        with self.assertRaises(nf.FeedError):
            nf.fetch_feed(lambda url: b"<html>", sleep=lambda s: None)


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
        self.poll(payload([PAGE2_FOREVER]))
        new = nf.unreported(self.con)
        self.assertEqual([r["url"] for r in new], [PAGE2_FOREVER["properties"]["newsUrl"]])

    def test_mark_reported_touches_only_given_null_rows(self):
        self.poll(page1())
        ids = [r["id"] for r in nf.unreported(self.con)]
        nf.mark_reported(self.con, ids[:2], now=NOW)
        with self.assertRaises(nf.FeedError):  # already reported: refuse, change nothing
            nf.mark_reported(self.con, ids[1:3], now="2026-11-24 17:00:00")
        reported = self.con.execute("SELECT id, reported_at FROM news_seen WHERE reported_at IS NOT NULL "
                                    "ORDER BY id").fetchall()
        self.assertEqual(reported, sorted([(ids[0], NOW), (ids[1], NOW)]))
        with self.assertRaises(nf.FeedError):  # unknown id
            nf.mark_reported(self.con, [999999], now=NOW)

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

    def test_cli_error_exit_2(self):
        code, _, err = self.run_cli("mark-reported", "--db", self.db, "--ids", "424242", "--now", NOW)
        self.assertEqual(code, 2)
        self.assertIn("news_feed:", err)


if __name__ == "__main__":
    unittest.main()
