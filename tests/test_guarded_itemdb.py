"""itemdb reaches paths only through waypoint.guarded_fs: a credential path is refused before it is opened, checked with isfile, or written
(helpers raise CredentialPathDenied, even for a denied path that does not exist; the CLI exits 2 with one stderr line carrying neither the path nor its folder; a denied output leaves no temp file).
Synthetic temp folders only; no network."""
import contextlib, io, json, os, shutil, stat, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from waypoint import guarded_fs as gfs, itemdb  # noqa: E402
FIX = os.path.join(HERE, "fixtures", "itemdb")
ANS = ('{"resource":"items","source":{"build":"b1"},"data":[{"id":10769,"name":"Eye","stats":[[5,9]]}]}')

class GuardedItemdb(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        for d in (".codex", "private-secret-folder", "ok", "ok/tables"):
            os.makedirs(self.p(d))
        for name in os.listdir(FIX):
            if name.endswith(".csv"):
                shutil.copy(os.path.join(FIX, name), self.p("ok", "tables", name))
        self.cfg = self.write(self.p("ok", "gear.json"), {"client_build": "b1"})
        self.ans = self.write(self.p("ok", "ans.txt"), ANS)

    p = lambda self, *parts: os.path.join(self.tmp, *parts)

    def write(self, path, doc):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(doc if isinstance(doc, str) else json.dumps(doc))
        return path

    def denied_paths(self):  # denied folder (existing file), denied file name, denied folders whose file does not exist
        return [self.p(".codex", "x.json"), self.p("auth.json"), self.p(".codex", "missing.json"),
                self.p("private-secret-folder", "missing.json")]

    def assertDenied(self, fn, *args, **kw):
        with self.assertRaises(gfs.CredentialPathDenied) as cm:
            fn(*args, **kw)
        self.assertNotIn(os.path.basename(self.tmp), str(cm.exception))
        self.assertNotIn("private-secret-folder", str(cm.exception))

    def assertNoTmp(self):
        self.assertEqual([f for _, _, fs in os.walk(self.tmp) for f in fs if f.endswith(".tmp")], [])

    def test_readers_refuse_credential_paths(self):
        for path in self.denied_paths():
            with self.subTest(path=os.path.basename(path)):
                self.assertDenied(itemdb.load_config, path)
                self.assertDenied(itemdb.merge_connector, path, self.p("ok", "out.json"), client_build="b1")
        for folder in (self.p(".codex"), self.p("private-secret-folder")):
            self.assertDenied(itemdb.compute_index, folder)
            self.assertDenied(itemdb.compute_sets, folder)
        self.assertFalse(os.path.exists(self.p("ok", "out.json")))

    def test_itemdb_load_refuses_existing_and_missing_denied_paths(self):
        self.write(self.p(".codex", "x.json"), {"build": "b1", "items": {}})
        self.write(self.p("auth.json"), {"build": "b1", "items": {}})
        for path in self.denied_paths():
            with self.subTest(path=os.path.basename(path)):
                self.assertDenied(itemdb.ItemDB.load, self.cfg, self.p("ok", "none.json"), path)   # denied cache dir
                self.assertDenied(itemdb.ItemDB.load, self.cfg, path, self.p("ok"))                 # denied connector_path
        self.assertDenied(itemdb.ItemDB.load, self.p(".codex", "x.json"), self.p("ok", "none.json"), self.p("ok"))

    def test_merge_connector_refuses_denied_output(self):
        self.write(self.p(".codex", "x.json"), {"build": "b1", "items": {}})
        for out in self.denied_paths():
            with self.subTest(out=os.path.basename(out)):
                self.assertDenied(itemdb.merge_connector, self.ans, out, client_build="b1")
                self.assertFalse(os.path.exists(out) and out.endswith("missing.json"))
        self.assertFalse(os.path.exists(self.p("private-secret-folder", "missing.json")))
        self.assertNoTmp()

    def test_atomic_writes_refuse_denied_output_and_keep_mode(self):
        for out in (self.p("auth.json"), self.p(".codex", "c.json"), self.p("private-secret-folder", "new", "c.json")):
            self.assertDenied(itemdb._atomic_write, out, b"{}")
        self.assertFalse(os.path.exists(self.p("private-secret-folder", "new")))
        os.makedirs(self.p(".codex", "wago-b1"))  # tables cached: no download
        for name in os.listdir(self.p("ok", "tables")):
            shutil.copy(self.p("ok", "tables", name), self.p(".codex", "wago-b1", name))
        self.assertDenied(itemdb.build_cache, "b1", self.p(".codex"))
        self.assertFalse(os.path.exists(self.p(".codex", "itemdb-b1.json")))
        shutil.rmtree(self.p(".codex", "wago-b1"))
        self.assertDenied(itemdb.download, "b1", self.p(".codex"), opener=lambda *a, **k: self.fail("network"), approved=True)
        self.assertEqual(os.listdir(self.p(".codex")), [])  # refused before the cache folder is created
        self.assertNoTmp()
        path = self.p("ok", "sub", "c.json")
        itemdb._atomic_write(path, b"{}")
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(), b"{}")
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o644)
        out = self.p("ok", "items.json")
        self.assertEqual(itemdb.merge_connector(self.ans, out, client_build="b1"), 1)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(out).st_mode), 0o644)
        self.assertNoTmp()

    def test_cli_merge_connector_refusal(self):
        self.write(self.p(".codex", "x.json"), ANS)
        for path in self.denied_paths():
            with self.subTest(path=os.path.basename(path)):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = itemdb.main(["--merge-connector", path])
                text = err.getvalue()
                self.assertEqual((code, len(text.splitlines()), out.getvalue()), (2, 1, ""), text)
                self.assertTrue(text.startswith("itemdb: FAILED: refusing") and "CREDENTIAL_PATH_DENIED" in text, text)
                for part in (self.tmp, os.path.basename(self.tmp), "private-secret-folder"):
                    self.assertNotIn(part, text)
        self.assertNoTmp()
