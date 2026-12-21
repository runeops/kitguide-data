"""gear_upgrades reaches paths only through waypoint.guarded_fs: a credential path is refused before it is opened, checked with isfile, or written
(helpers raise CredentialPathDenied, even for a denied path that does not exist; the CLI exits 2 with one stderr line carrying neither the path nor its folder; a denied output leaves no temp file).
Synthetic temp folders only; no network."""
import contextlib, io, json, os, shutil, sqlite3, stat, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from waypoint import gear_upgrades as gu, guarded_fs as gfs  # noqa: E402
import test_tracked_characters_hygiene as hyg  # noqa: E402

setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the fixture roster's owner


class GuardedGearUpgrades(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        for d in (".codex", "private-secret-folder", "ok"):
            os.makedirs(self.p(d))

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

    def make_db(self, folder):
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "w.db")
        con = sqlite3.connect(path)
        with open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8") as fh:
            con.executescript(fh.read())
        con.execute("INSERT INTO characters(id, name, surname, owner, class) VALUES (1,'Testa','Shaman','Testowner','Shaman')")
        con.execute("INSERT INTO snapshots(character_id, taken_at, source, level) VALUES (1, '2026-11-25 09:46:17', 'savedvariables', 49)")
        con.commit(); con.close()
        return path

    def test_db_characters_refuses_credential_db_and_reads_uri_special_folder(self):
        self.make_db(self.p(".codex"))
        for path in (self.p(".codex", "w.db"), self.p("auth.json"), self.p("private-secret-folder", "w.db")):
            with self.subTest(path=os.path.basename(path)):
                self.assertDenied(gu.db_characters, path, "2026-11-25")
        chars = gu.db_characters(self.make_db(self.p("a b#c%d")), "2026-11-25")  # space, # and % in the folder name
        self.assertEqual({k: v["level"] for k, v in chars.items()}, {"testa-shaman": 49})

    def test_readers_refuse_existing_and_missing_denied_paths(self):
        self.write(self.p(".codex", "x.json"), {"equipped_items": [], "items": []})
        self.write(self.p("auth.json"), {"equipped_items": [], "items": []})
        for path in self.denied_paths():
            with self.subTest(path=os.path.basename(path)):
                notes = []  # not swallowed by except (OSError, ValueError, AttributeError)
                self.assertDenied(gu.api_observed, path, "s", "2026-11-25 09:46:17", notes)  # <denied>/2026-11-25/s/equipment.json
                self.assertEqual(notes, [])
                self.assertDenied(gu.load_rewards, path)
                self.assertDenied(gu.load_ah, path)  # not wrapped into GearError
        for raw in (self.p(".codex"), self.p("private-secret-folder")):  # denied --raw folder, <date>/<slug>/equipment.json
            day = os.path.join(raw, "2026-11-25", "s")
            self.assertDenied(gu.api_observed, raw, "s", "2026-11-25 09:46:17", [])
            os.makedirs(day, exist_ok=True); self.write(os.path.join(day, "equipment.json"), {"equipped_items": []})
            self.assertDenied(gu.api_observed, raw, "s", "2026-11-25 09:46:17", [])

    def test_write_json_refuses_denied_output_and_keeps_mode(self):
        for out in (self.p("auth.json"), self.p(".codex", "c.json"), self.p("private-secret-folder", "new", "c.json")):
            self.assertDenied(gu._write_json, out, {"b": 1})
        self.assertFalse(os.path.exists(self.p("private-secret-folder", "new")))
        self.assertNoTmp()
        path = self.p("ok", "sub", "c.json")
        gu._write_json(path, {"b": 1, "a": 2})
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"a": 2, "b": 1})
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o644)
        self.assertNoTmp()

    def run_cli(self, extra):
        out, err = io.StringIO(), io.StringIO()
        argv = ["--date", "2026-11-25", "--db", self.p("ok", "w.db"), "--raw", self.p("ok"), "--ah", self.p("ok", "ah.json"),
                "--out", self.p("ok", "reports"), "--stdout"]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(gu, "fetch_ah", side_effect=AssertionError("network")):
            code = gu.main(argv + extra)
        return code, out.getvalue(), err.getvalue()

    def test_cli_refusal_for_each_denied_flag(self):
        self.write(self.p(".codex", "x.json"), {})
        for flag in ("--inventory", "--db", "--raw", "--ah", "--out"):
            for path in self.denied_paths():
                for fetch in ([], ["--fetch-ah"] if flag == "--ah" else []):
                    with self.subTest(flag=flag, path=os.path.basename(path), fetch=bool(fetch)):
                        code, out, text = self.run_cli([flag, path] + fetch)
                        self.assertEqual((code, len(text.splitlines()), out), (2, 1, ""), text)
                        self.assertTrue(text.startswith("gear_upgrades: FAILED: refusing") and "CREDENTIAL_PATH_DENIED" in text, text)
                        for part in (self.tmp, os.path.basename(self.tmp), "private-secret-folder"):
                            self.assertNotIn(part, text)
        self.assertFalse(os.path.exists(self.p("ok", "reports")))
        self.assertNoTmp()


if __name__ == "__main__":
    unittest.main()
