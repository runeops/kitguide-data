"""ah_prices and bbb_crosscheck reach paths only through waypoint.guarded_fs: a credential path is refused before it is opened or written
(helpers raise CredentialPathDenied; each CLI exits 2 with one stderr line carrying neither the path nor its folder; a denied output leaves no temp file).
Synthetic temp folders only; no network."""
import contextlib, importlib.util, io, json, os, shutil, sqlite3, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from waypoint import ah_prices as ah, guarded_fs as gfs  # noqa: E402
FIX = os.path.join(HERE, "fixtures", "bbb")
_spec = importlib.util.spec_from_file_location("bbb_crosscheck", os.path.join(ROOT, "scripts", "bbb_crosscheck.py"))
bbb = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(bbb)

class Resp(io.BytesIO):
    def __init__(self, body, url=None):
        super().__init__(body if isinstance(body, bytes) else body.encode("utf-8")); self.url = url
    geturl = lambda self: self.url
    __enter__ = lambda self: self
    __exit__ = lambda self, *a: False
def opener(req, timeout=None):  # forever-ah /v1 answers, or the BBB item page
    url = req.full_url
    if "/forever/item/" in url:
        with open(os.path.join(FIX, "4245-us-pve-alliance.html"), encoding="utf-8") as fh:
            return Resp(fh.read(), url)
    if url.endswith("/houses"):
        return Resp(json.dumps([{"house_key": 3, "region": "us", "house_id": 111, "house_type": "real"}]))
    ids = [int(i) for i in url.split("ids=")[1].split("&")[0].split(",")]
    rows = [{"item": {"item_id": i}, "current": {"min_unit": 100, "median_unit": 120, "quantity": 3}} for i in ids]
    return Resp(json.dumps({"house": {"house_id": 111, "region": "us"}, "as_of": "2026-11-23T20:00:00Z", "total": len(rows), "rows": rows}))

class GuardedAhBbb(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        for d in (".codex", "private-secret-folder", "ok"):
            os.makedirs(self.p(d))
        schema = open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8").read()
        for db in (self.p("ok", "waypoint.db"), self.p(".codex", "waypoint.db"), self.p("auth.json")):
            con = sqlite3.connect(db); con.executescript(schema); con.commit(); con.close()
        for d in ("ok", ".codex"):
            shutil.copy(os.path.join(FIX, "us-111-sample.json"), self.p(d, "prices.json"))

    p = lambda self, *parts: os.path.join(self.tmp, *parts)

    def assertDenied(self, fn, *args, **kw):
        with self.assertRaises(gfs.CredentialPathDenied) as cm:
            fn(*args, **kw)
        self.assertFalse(os.path.basename(self.tmp) in str(cm.exception) or "private-secret-folder" in str(cm.exception))

    def assertRefused(self, main, argv, prefix):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv, opener=opener, sleep=lambda s: None)
        text = err.getvalue()
        self.assertEqual((code, len(text.splitlines()), out.getvalue()), (2, 1, ""), text)
        self.assertTrue(text.startswith(prefix + ": refusing") and "CREDENTIAL_PATH_DENIED" in text, text)
        for part in (self.tmp, os.path.basename(self.tmp), "private-secret-folder"):
            self.assertNotIn(part, text)
        self.assertEqual([f for _, _, fs in os.walk(self.tmp) for f in fs if f.endswith(".tmp")], [])

    def test_ah_prices(self):
        for path in (self.p(".codex", "prices.json"), self.p("auth.json")):
            self.assertDenied(ah.load_prices, path)
        for db in (self.p(".codex", "waypoint.db"), self.p("auth.json")):
            self.assertDenied(ah._open_db, db)
        ok_db = self.p("ok", "waypoint.db")
        self.assertRefused(ah.main, ["--load", self.p(".codex", "prices.json"), "--db", ok_db], "ah_prices: FAILED")
        self.assertRefused(ah.main, ["--load", self.p("ok", "prices.json"), "--db", self.p("auth.json")], "ah_prices: FAILED")
        for out in (self.p("auth.json"), self.p(".codex", "out.json"), self.p("private-secret-folder", "out.json")):
            with self.subTest(out=out[-20:]):
                self.assertRefused(ah.main, ["--out", out, "--no-db"], "ah_prices: FAILED")
        self.assertRefused(ah.main, ["--out", self.p("ok", "out.json"), "--db", self.p(".codex", "waypoint.db")], "ah_prices: FAILED")

    def test_ah_prices_db_uri_opens_odd_names(self):
        db = self.p("ok", "a b#c%d.db"); make = self.p("ok", "waypoint.db"); shutil.copy(make, db)
        con = ah._open_db(db); con.execute("SELECT count(*) FROM ah_prices").fetchone(); con.close()
        uri = ah._db_uri(db)
        self.assertTrue(uri.startswith("file:") and uri.endswith("?mode=rw") and "#" not in uri and " " not in uri, uri)
        if os.name == "nt":  # Windows form file:///C:/..., as pathlib.Path.as_uri gave before
            self.assertTrue(uri.startswith("file:///") and "%23" in uri and "%25" in uri, uri)

    def test_ah_prices_db_uri_opens_odd_parent_folder(self):  # hard acceptance case 3: the folder, not the file name
        folder = self.p("a b#c%d"); os.makedirs(folder)
        db = os.path.join(folder, "waypoint.db"); shutil.copy(self.p("ok", "waypoint.db"), db)
        con = ah._open_db(db)
        try: self.assertEqual(con.execute("SELECT count(*) FROM ah_prices").fetchone(), (0,))
        finally: con.close()
        uri = ah._db_uri(db)
        self.assertTrue(uri.startswith("file:") and uri.endswith("?mode=rw") and "#" not in uri and " " not in uri, uri)
        self.assertIn("a%20b%23c%25d/waypoint.db", uri)  # Windows too: file:///C:/.../a%20b%23c%25d/waypoint.db

    def test_bbb(self):
        os.makedirs(self.p(".codex", "bbb")); open(self.p(".codex", "bbb", "4245.html"), "w").close()
        for cache, use in ((self.p(".codex", "bbb"), True), (self.p("private-secret-folder", "bbb"), True), (self.p(".codex", "new"), False)):
            self.assertDenied(bbb.fetch_item_html, 4245, opener, lambda s: None, cache, use)
        self.assertFalse(os.path.exists(self.p(".codex", "new")))
        prices, cached = self.p("ok", "prices.json"), self.p("ok", "bbb")
        self.assertRefused(bbb.main, ["--ids", "4245", "--prices", self.p(".codex", "prices.json"), "--from-cache"], "bbb_crosscheck: FAILED")
        for cache in (self.p(".codex", "bbb"), self.p("private-secret-folder")):
            self.assertRefused(bbb.main, ["--ids", "4245", "--prices", prices, "--from-cache", "--cache-dir", cache], "bbb_crosscheck: FAILED")
        for out in (self.p("auth.json"), self.p("private-secret-folder", "p.json")):
            self.assertRefused(bbb.main, ["--ids", "4245", "--fetch-prices", "--prices-out", out, "--from-cache", "--cache-dir", cached], "bbb_crosscheck: FAILED")
        self.assertFalse(os.path.exists(self.p("private-secret-folder", "p.json")))
