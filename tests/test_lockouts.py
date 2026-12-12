"""T-009: lockout source probe for weekly_items. Offline: recorded, sanitized
fixtures and temp databases only (never the real waypoint.db, no network)."""
import copy
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
FIX = os.path.join(HERE, "fixtures", "lockouts")
RAW = os.path.join(FIX, "forever_2026-11-27")

from waypoint import lockouts  # noqa: E402


import test_tracked_characters_hygiene as hyg  # noqa: E402

setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the fixture roster's owner


def fixture(name):
    with open(os.path.join(FIX, name)) as f:
        return json.load(f)


def links_only():
    with open(os.path.join(RAW, "testa-alpha", "encounters_raids.json")) as f:
        return json.load(f)


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = lockouts.main(argv)
    return code, out.getvalue(), err.getvalue()


RESET = "2026-12-15 10:00"  # a test reset start, CT; not a claim about Forever's real reset
OBS = "2026-12-18 09:30:00"  # a test observation inside that reset week


def obs(text=OBS):
    return lockouts.parse_observed(text)


class Classify(unittest.TestCase):
    def test_real_links_only_shape_is_unavailable_never_no_lockout(self):
        r = lockouts.classify(200, links_only())
        self.assertEqual(r["status"], "unavailable")
        self.assertEqual(r["reason"], "links_only")
        self.assertEqual(r["lockouts"], [])
        self.assertIsNone(r["kills_total"])

    def test_links_only_stays_unavailable_with_a_reset_start(self):
        r = lockouts.classify(200, links_only(), lockouts.parse_reset_start(RESET))
        self.assertEqual(r["status"], "unavailable")

    def test_404_not_fetched_and_http_errors(self):
        self.assertEqual(lockouts.classify(404, None)["reason"], "http_404")  # sub-document 404; profile 404 is probe_raw's
        self.assertEqual(lockouts.classify(None, None)["reason"], "not_fetched")
        r = lockouts.classify(500, {"code": 500})
        self.assertEqual((r["status"], r["reason"], r["http_status"]), ("unavailable", "http_500", 500))
        self.assertEqual(lockouts.classify(0, None)["reason"], "http_0")

    def test_unparseable_body(self):
        for body in (None, [], "x", 3):
            r = lockouts.classify(200, body)
            self.assertEqual((r["status"], r["reason"]), ("unavailable", "unparseable"), body)

    def test_zero_kills_is_no_lockout(self):
        r = lockouts.classify(200, fixture("raids_zero_kills.json"))
        self.assertEqual((r["status"], r["reason"], r["kills_total"]), ("no_lockout", "no_kills_recorded", 0))

    def test_kills_since_reset_are_locked(self):
        r = lockouts.classify(200, fixture("raids_with_kills.json"), lockouts.parse_reset_start(RESET), obs())
        self.assertEqual((r["status"], r["reason"], r["kills_total"]), ("locked", "kill_since_reset", 3))
        self.assertEqual(r["lockouts"], [{
            "instance": "Test Raid One", "mode": "Normal",
            "encounters": [{"name": "First Test Boss", "last_kill_ct": "2026-12-17 21:00"},
                           {"name": "Second Test Boss", "last_kill_ct": "2026-12-17 22:00"}],
        }])

    def test_kills_before_reset_are_no_lockout(self):
        r = lockouts.classify(200, fixture("raids_with_kills.json"), lockouts.parse_reset_start("2026-12-22 10:00"),
                              obs("2026-12-23 09:30:00"))
        self.assertEqual((r["status"], r["reason"]), ("no_lockout", "no_kill_since_reset"))
        self.assertEqual(r["lockouts"], [])

    def test_kills_without_a_reset_schedule_are_unavailable_but_listed(self):
        r = lockouts.classify(200, fixture("raids_with_kills.json"))
        self.assertEqual((r["status"], r["reason"]), ("unavailable", "reset_schedule_unknown"))
        self.assertEqual(r["kills_total"], 3)
        self.assertEqual([x["instance"] for x in r["lockouts"]], ["Test Raid One", "Test Raid Two"])

    def test_malformed_shapes_are_unavailable(self):
        base = fixture("raids_with_kills.json")

        def enc0(d):
            return d["expansions"][0]["instances"][0]["modes"][0]["progress"]["encounters"][0]
        cases = {
            "expansions false": lambda d: d.__setitem__("expansions", False),
            "expansions dict": lambda d: d.__setitem__("expansions", {}),
            "instances false": lambda d: d["expansions"][0].__setitem__("instances", False),
            "modes str": lambda d: d["expansions"][0]["instances"][0].__setitem__("modes", "x"),
            "progress list": lambda d: d["expansions"][0]["instances"][0]["modes"][0].__setitem__("progress", []),
            "encounters null": lambda d: d["expansions"][0]["instances"][0]["modes"][0]["progress"].__setitem__("encounters", None),
            "count str": lambda d: enc0(d).__setitem__("completed_count", "1"),
            "count bool": lambda d: enc0(d).__setitem__("completed_count", True),
            "count negative": lambda d: enc0(d).__setitem__("completed_count", -1),
            "kill no timestamp": lambda d: enc0(d).pop("last_kill_timestamp"),
            "timestamp seconds": lambda d: enc0(d).__setitem__("last_kill_timestamp", 1797562800),
            "timestamp huge": lambda d: enc0(d).__setitem__("last_kill_timestamp", 10 ** 17),
            "timestamp float": lambda d: enc0(d).__setitem__("last_kill_timestamp", 1797562800000.0),
            "encounter name missing": lambda d: enc0(d).__setitem__("encounter", None),
        }
        for what, mutate in cases.items():
            body = copy.deepcopy(base)
            mutate(body)
            for reset in (None, lockouts.parse_reset_start(RESET)):
                r = lockouts.classify(200, body, reset, obs())
                self.assertEqual((r["status"], r["reason"]), ("unavailable", "malformed"), what)

    def test_kill_after_the_observation_is_malformed(self):
        body = fixture("raids_with_kills.json")
        for reset in (None, lockouts.parse_reset_start(RESET)):
            r = lockouts.classify(200, body, reset, obs("2026-12-17 21:30:00"))  # second boss "killed" at 22:00
            self.assertEqual((r["status"], r["reason"]), ("unavailable", "malformed"))

    def test_empty_or_partial_structure_is_malformed_not_no_lockout(self):
        base = fixture("raids_zero_kills.json")

        def inst0(d):
            return d["expansions"][0]["instances"][0]
        cases = {
            "expansions empty": lambda d: d.__setitem__("expansions", []),
            "expansion empty object": lambda d: d.__setitem__("expansions", [{}]),
            "instances missing": lambda d: d["expansions"][0].pop("instances"),
            "instances empty": lambda d: d["expansions"][0].__setitem__("instances", []),
            "modes missing": lambda d: inst0(d).pop("modes"),
            "modes empty": lambda d: inst0(d).__setitem__("modes", []),
            "encounters empty": lambda d: inst0(d)["modes"][0]["progress"].__setitem__("encounters", []),
        }
        for what, mutate in cases.items():
            body = copy.deepcopy(base)
            mutate(body)
            for reset in (None, lockouts.parse_reset_start(RESET)):
                r = lockouts.classify(200, body, reset, obs())
                self.assertEqual((r["status"], r["reason"]), ("unavailable", "malformed"), what)

    def test_dst_gap_and_repeated_hour_are_refused(self):
        for bad in ("2026-03-08 02:30", "2026-11-01 01:30"):
            with self.assertRaises(lockouts.LockoutInputError, msg=bad):
                lockouts.parse_reset_start(bad)
        self.assertEqual(lockouts.parse_reset_start("2026-11-01 03:00").utcoffset().total_seconds(), -6 * 3600)

    def test_parse_observed(self):
        self.assertEqual(obs().strftime("%Y-%m-%d %H:%M:%S %Z"), "2026-12-18 09:30:00 CST")
        for bad in ("9999-99-99 99:99:99", "2026-11-27 09:29:30\n", "2026-11-27 09:29", "", None):
            with self.assertRaises(lockouts.LockoutInputError, msg=repr(bad)):
                lockouts.parse_observed(bad)

    def test_parse_reset_start(self):
        dt = lockouts.parse_reset_start(RESET)
        self.assertEqual(dt.strftime("%Y-%m-%d %H:%M %Z"), "2026-12-15 10:00 CST")
        for bad in ("2026-12-15", "2026-12-15T10:00", "tuesday", "2026-13-01 10:00", "", "2026-12-15 10:00\n"):
            with self.assertRaises(lockouts.LockoutInputError, msg=bad):
                lockouts.parse_reset_start(bad)


class ProbeRaw(unittest.TestCase):
    def test_fixture_folder(self):
        p = lockouts.probe_raw(RAW)
        self.assertEqual(p["observed_at_ct"], "2026-11-27 09:29:30")
        self.assertEqual(p["source"], "blizzard-api encounters/raids")
        self.assertEqual(p["reset_week"], "unknown")
        by = {c["slug"]: c for c in p["characters"]}
        self.assertEqual(sorted(by), ["testa-alpha", "testb-beta", "testc-gamma"])  # no guildmate
        self.assertEqual((by["testa-alpha"]["status"], by["testa-alpha"]["reason"]), ("unavailable", "links_only"))
        self.assertEqual(by["testa-alpha"]["http_status"], 200)
        self.assertEqual((by["testb-beta"]["status"], by["testb-beta"]["reason"]), ("unavailable", "character_not_found"))
        self.assertNotIn("no_lockout", {c["status"] for c in p["characters"]})

    def tmp_raw(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        dst = os.path.join(d, "raw")
        shutil.copytree(RAW, dst)
        return dst

    def edit_summary(self, raw, fn):
        path = os.path.join(raw, "summary.json")
        with open(path) as f:
            s = json.load(f)
        fn(s)
        with open(path, "w") as f:
            json.dump(s, f)

    def test_reset_week_and_locked_from_raw(self):
        raw = self.tmp_raw()
        shutil.copy(os.path.join(FIX, "raids_with_kills.json"), os.path.join(raw, "testa-alpha", "encounters_raids.json"))
        self.edit_summary(raw, lambda s: s.__setitem__("pulled_at_ct", OBS))
        p = lockouts.probe_raw(raw, lockouts.parse_reset_start(RESET))
        self.assertEqual(p["reset_week"], "2026-12-15")
        by = {c["slug"]: c for c in p["characters"]}
        self.assertEqual(by["testa-alpha"]["status"], "locked")
        self.assertEqual(by["testc-gamma"]["status"], "unavailable")

    def test_reset_start_must_contain_the_pull(self):
        # fixture pull: 2026-11-27 09:29:30 CT
        for bad in (RESET, "2026-11-27 09:30", "2026-11-20 09:29", "2026-01-01 10:00"):
            with self.assertRaises(lockouts.LockoutInputError, msg=bad):
                lockouts.probe_raw(RAW, lockouts.parse_reset_start(bad))
        for ok in ("2026-11-27 09:29", "2026-11-20 09:30", "2026-11-24 10:00"):
            self.assertEqual(lockouts.probe_raw(RAW, lockouts.parse_reset_start(ok))["reset_week"], ok[:10])

    def test_sub_document_404_is_not_character_not_found(self):
        raw = self.tmp_raw()
        self.edit_summary(raw, lambda s: s["characters"]["testc-gamma"]["statuses"].__setitem__("encounters/raids", 404))
        by = {c["slug"]: c for c in lockouts.probe_raw(raw)["characters"]}
        self.assertEqual(by["testc-gamma"]["reason"], "http_404")
        self.assertEqual(by["testb-beta"]["reason"], "character_not_found")

    def test_status_200_but_file_missing(self):
        raw = self.tmp_raw()
        os.remove(os.path.join(raw, "testc-gamma", "encounters_raids.json"))
        by = {c["slug"]: c for c in lockouts.probe_raw(raw)["characters"]}
        self.assertEqual((by["testc-gamma"]["status"], by["testc-gamma"]["reason"]), ("unavailable", "file_missing"))

    def test_unparseable_file(self):
        raw = self.tmp_raw()
        with open(os.path.join(raw, "testc-gamma", "encounters_raids.json"), "w") as f:
            f.write("{not json")
        by = {c["slug"]: c for c in lockouts.probe_raw(raw)["characters"]}
        self.assertEqual(by["testc-gamma"]["reason"], "unparseable")

    def test_no_raids_status_recorded(self):
        raw = self.tmp_raw()
        self.edit_summary(raw, lambda s: s["characters"]["testc-gamma"]["statuses"].pop("encounters/raids"))
        by = {c["slug"]: c for c in lockouts.probe_raw(raw)["characters"]}
        self.assertEqual(by["testc-gamma"]["reason"], "not_fetched")

    def test_failed_pull_status(self):
        raw = self.tmp_raw()
        self.edit_summary(raw, lambda s: s["characters"].__setitem__(
            "testc-gamma", {"status": 503, "owner": "Testowner", "why": "error"}))
        by = {c["slug"]: c for c in lockouts.probe_raw(raw)["characters"]}
        self.assertEqual(by["testc-gamma"]["reason"], "http_503")

    def test_bad_inputs_raise(self):
        for slug in ("../evil", "a/b", "..", "Testa-Alpha", "", "a--b", "testa-alpha\n"):
            raw = self.tmp_raw()
            self.edit_summary(raw, lambda s: s["characters"].__setitem__(slug, {"owner": "Testowner", "statuses": {}}))
            with self.assertRaises(lockouts.LockoutInputError, msg=slug):
                lockouts.probe_raw(raw)
        bad_summaries = [
            lambda s: s.pop("pulled_at_ct"),
            lambda s: s.__setitem__("pulled_at_ct", "2026-11-27T09:29"),
            lambda s: s.__setitem__("pulled_at_ct", "9999-99-99 99:99:99"),
            lambda s: s.__setitem__("pulled_at_ct", "2026-11-27 09:29:30\n"),
            lambda s: s.__setitem__("characters", []),
            lambda s: s["characters"].__setitem__("testa-alpha", "x"),
        ]
        for fn in bad_summaries:
            raw = self.tmp_raw()
            self.edit_summary(raw, fn)
            with self.assertRaises(lockouts.LockoutInputError):
                lockouts.probe_raw(raw)
        with self.assertRaises(lockouts.LockoutInputError):
            lockouts.probe_raw(os.path.join(FIX, "does-not-exist"))
        raw = self.tmp_raw()
        with open(os.path.join(raw, "summary.json"), "w") as f:
            f.write("[]")
        with self.assertRaises(lockouts.LockoutInputError):
            lockouts.probe_raw(raw)


class TempDb:
    def __init__(self, test, schema=True, characters=True):
        self.d = tempfile.mkdtemp()
        test.addCleanup(shutil.rmtree, self.d)
        self.path = os.path.join(self.d, "waypoint.db")
        con = sqlite3.connect(self.path)
        if schema:
            with open(os.path.join(ROOT, "db", "schema.sql")) as f:
                con.executescript(f.read())
            if characters:
                con.execute("INSERT INTO characters(name,surname,owner) VALUES('Testa','Alpha','Testowner')")
                con.execute("INSERT INTO characters(name,surname,owner) VALUES('Testc','Gamma','Testowner')")
        else:
            con.execute("CREATE TABLE characters(id INTEGER PRIMARY KEY, name TEXT, surname TEXT, region TEXT, owner TEXT)")
        con.commit()
        con.close()

    def rows(self):
        con = sqlite3.connect(self.path)
        try:
            return con.execute("SELECT character_id, reset_week, item, status, detail, recorded_at "
                               "FROM weekly_status ORDER BY id").fetchall()
        finally:
            con.close()


class AppendDb(unittest.TestCase):
    def test_append_once_then_idempotent(self):
        db = TempDb(self)
        probe = lockouts.probe_raw(RAW)
        added, skipped, missing = lockouts.append_db(probe, db.path)
        self.assertEqual((added, skipped, missing), (2, 0, ["testb-beta"]))
        rows = db.rows()
        self.assertEqual([(r[0], r[1], r[2], r[3], r[5]) for r in rows], [
            (1, "unknown", "raid_lockouts", "unavailable", "2026-11-27 09:29:30"),
            (2, "unknown", "raid_lockouts", "unavailable", "2026-11-27 09:29:30"),
        ])
        detail = json.loads(rows[0][4])
        self.assertEqual(detail["writer"], "waypoint.lockouts")
        self.assertEqual(detail["source"], "blizzard-api encounters/raids")
        self.assertEqual(detail["reason"], "links_only")
        self.assertEqual(detail["observed_at_ct"], "2026-11-27 09:29:30")
        self.assertEqual(lockouts.append_db(probe, db.path), (0, 2, ["testb-beta"]))
        self.assertEqual(len(db.rows()), 2)

    def test_rerun_with_reset_start_appends_and_is_then_idempotent(self):
        db = TempDb(self)
        self.assertEqual(lockouts.append_db(lockouts.probe_raw(RAW), db.path)[:2], (2, 0))
        p2 = lockouts.probe_raw(RAW, lockouts.parse_reset_start("2026-11-24 10:00"))
        self.assertEqual(lockouts.append_db(p2, db.path)[:2], (2, 0))
        self.assertEqual(lockouts.append_db(p2, db.path)[:2], (0, 2))
        self.assertEqual([r[1] for r in db.rows()], ["unknown", "unknown", "2026-11-24", "2026-11-24"])

    def test_lookup_is_owner_us_only_and_refuses_ambiguous(self):
        db = TempDb(self, characters=False)
        con = sqlite3.connect(db.path)
        con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Testa','Alpha','eu','guildmate')")
        con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Testa','ALPHA','eu','Testowner')")
        con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('TESTA','Alpha','us','guildmate')")
        con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Testa','Alpha','us','Testowner')")  # id 4
        con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Testc','Gamma','us','Testowner')")  # id 5
        con.execute("INSERT INTO characters(name,surname,region,owner) VALUES('Testc','GAMMA','us','Testowner')")  # id 6
        con.commit()
        con.close()
        added, skipped, missing = lockouts.append_db(lockouts.probe_raw(RAW), db.path)
        self.assertEqual((added, skipped, missing), (1, 0, ["testb-beta", "testc-gamma"]))
        self.assertEqual([r[0] for r in db.rows()], [4])

    def test_missing_db_is_not_created(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        path = os.path.join(d, "nope.db")
        with self.assertRaises(lockouts.DbError):
            lockouts.append_db(lockouts.probe_raw(RAW), path)
        self.assertFalse(os.path.exists(path))

    def test_db_without_weekly_status(self):
        db = TempDb(self, schema=False)
        with self.assertRaises(lockouts.DbError):
            lockouts.append_db(lockouts.probe_raw(RAW), db.path)


class Cli(unittest.TestCase):
    def test_dry_run_json(self):
        code, out, err = run(["--raw", RAW, "--json"])
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertEqual(doc["observed_at_ct"], "2026-11-27 09:29:30")
        self.assertEqual({c["status"] for c in doc["characters"]}, {"unavailable"})

    def test_dry_run_text(self):
        code, out, _ = run(["--raw", RAW])
        self.assertEqual(code, 0)
        self.assertIn("testa-alpha: unavailable (links_only)", out)
        self.assertIn("not written", out)

    def test_db_write_and_exit_codes(self):
        db = TempDb(self)
        code, out, err = run(["--raw", RAW, "--db", db.path])
        self.assertEqual(code, 0, err)
        self.assertIn("appended 2", out)
        self.assertIn("testb-beta", err)  # no characters row: warned, not seeded
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        self.assertEqual(run(["--raw", RAW, "--db", os.path.join(d, "x.db")])[0], 3)
        self.assertFalse(os.path.exists(os.path.join(d, "x.db")))
        self.assertEqual(run(["--raw", os.path.join(d, "none")])[0], 2)
        self.assertEqual(run(["--raw", RAW, "--reset-start", "tuesday"])[0], 2)
        self.assertEqual(run(["--raw", RAW, "--reset-start", RESET])[0], 2)  # pull is not in that week

    def test_refuses_credential_paths(self):
        code, _, err = run(["--raw", os.path.join(FIX, "auth.json")])
        self.assertEqual(code, 2)
        self.assertIn("refusing", err)

    def test_refuses_credential_db_paths_before_opening(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        os.makedirs(os.path.join(d, ".codex"))
        for name in ("auth.json", os.path.join(".codex", "waypoint.db"), "config-cache.wtf"):
            path = os.path.join(d, name)
            with open(path, "wb") as f:
                f.write(b"secret-ish bytes, not sqlite")
            before = os.stat(path)
            code, out, err = run(["--raw", RAW, "--db", path])
            self.assertEqual(code, 2, name)
            self.assertIn("refusing --db", err)
            self.assertEqual(out, "")  # refused before the probe prints anything
            after = os.stat(path)
            self.assertEqual((before.st_size, before.st_mtime_ns), (after.st_size, after.st_mtime_ns))


def load_export():
    spec = importlib.util.spec_from_file_location("export_companion", os.path.join(ROOT, "scripts", "export_companion.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class CompanionLockouts(unittest.TestCase):
    def setUp(self):
        self.m = load_export()
        self.db = TempDb(self)
        con = sqlite3.connect(self.db.path)
        con.execute("INSERT INTO characters(name,surname,owner) VALUES('Testg','Guildmate','guildmate')")
        con.commit()
        con.close()

    def add(self, cid, status, recorded_at, reason="r", lockouts_=None, detail=None, item="raid_lockouts"):
        if detail is None:
            detail = json.dumps({"writer": "waypoint.lockouts", "source": "blizzard-api encounters/raids",
                                 "observed_at_ct": recorded_at, "reason": reason, "http_status": 200,
                                 "kills_total": None, "lockouts": lockouts_ or []}, sort_keys=True)
        con = sqlite3.connect(self.db.path)
        con.execute("INSERT INTO weekly_status(character_id,reset_week,item,status,detail,recorded_at) VALUES(?,?,?,?,?,?)",
                    (cid, "unknown", item, status, detail, recorded_at))
        con.commit()
        con.close()

    def export(self):
        con = sqlite3.connect(self.db.path)
        con.row_factory = sqlite3.Row
        try:
            return self.m.build(con)["weekly_items"]
        finally:
            con.close()

    def test_no_writer(self):
        self.add(1, "done", "2026-11-22 12:00:00", item="Pix Xizzix", detail=" ")
        w = self.export()
        self.assertEqual(w["lockouts"], {"status": "no_writer", "writer": None, "source": None,
                                         "observed_at_ct": None, "reset_week": None, "characters": []})
        self.assertEqual(w["entries"][0]["item"], "Pix Xizzix")

    def test_unavailable_from_real_probe(self):
        lockouts.append_db(lockouts.probe_raw(RAW), self.db.path)
        w = self.export()["lockouts"]
        self.assertEqual(w["status"], "unavailable")
        self.assertEqual(w["writer"], "waypoint.lockouts")
        self.assertEqual(w["source"], "blizzard-api encounters/raids")
        self.assertEqual(w["observed_at_ct"], "2026-11-27 09:29:30")
        self.assertEqual([(c["slug"], c["status"], c["reason"]) for c in w["characters"]],
                         [("testa-alpha", "unavailable", "links_only"), ("testc-gamma", "unavailable", "links_only")])

    def test_all_no_lockout(self):
        self.add(1, "no_lockout", "2026-12-16 09:30:00", reason="no_kills_recorded")
        self.add(2, "no_lockout", "2026-12-16 09:30:00", reason="no_kill_since_reset")
        self.assertEqual(self.export()["lockouts"]["status"], "no_lockout")

    def test_unavailable_beats_no_lockout(self):
        self.add(1, "no_lockout", "2026-12-16 09:30:00", reason="no_kills_recorded")
        self.add(2, "unavailable", "2026-12-16 09:30:00", reason="links_only")
        self.assertEqual(self.export()["lockouts"]["status"], "unavailable")

    def test_locked(self):
        lk = [{"instance": "Test Raid One", "mode": "Normal",
               "encounters": [{"name": "First Test Boss", "last_kill_ct": "2026-12-17 21:00"}]}]
        self.add(1, "locked", "2026-12-18 09:30:00", reason="kill_since_reset", lockouts_=lk)
        self.add(2, "no_lockout", "2026-12-18 09:30:00", reason="no_kills_recorded")
        w = self.export()["lockouts"]
        self.assertEqual(w["status"], "locked")
        self.assertEqual(w["characters"][0]["lockouts"], lk)

    def test_only_latest_observation_counts(self):
        self.add(1, "unavailable", "2026-12-17 09:30:00", reason="links_only")
        self.add(1, "no_lockout", "2026-12-24 09:30:00", reason="no_kills_recorded")
        w = self.export()["lockouts"]
        self.assertEqual(w["status"], "no_lockout")
        self.assertEqual(w["observed_at_ct"], "2026-12-24 09:30:00")
        self.assertEqual(len(w["characters"]), 1)

    def test_bad_rows_fail_closed(self):
        self.add(1, "no_lockout", "2026-12-16 09:30:00", detail="{broken")
        w = self.export()["lockouts"]
        self.assertEqual(w["status"], "unavailable")
        self.assertEqual(w["characters"][0]["reason"], "bad_detail")

    def test_unknown_status_fails_closed(self):
        self.add(1, "maybe", "2026-12-16 09:30:00")
        w = self.export()["lockouts"]
        self.assertEqual(w["status"], "unavailable")
        self.assertEqual(w["characters"][0]["reason"], "bad_status")

    def test_shallow_or_inconsistent_detail_is_bad_detail(self):
        good = {"writer": "waypoint.lockouts", "source": "blizzard-api encounters/raids",
                "observed_at_ct": "2026-12-16 09:30:00", "reason": "no_kills_recorded", "http_status": 200,
                "kills_total": 0, "lockouts": []}
        lk = {"instance": "Test Raid One", "mode": "Normal",
              "encounters": [{"name": "First Test Boss", "last_kill_ct": "2026-12-15 21:00"}]}
        cases = [
            ("no_lockout", {}),
            ("no_lockout", {**good, "writer": "someone-else"}),
            ("no_lockout", {k: v for k, v in good.items() if k != "writer"}),
            ("no_lockout", {**good, "reason": 2}),
            ("no_lockout", {**good, "reason": None}),
            ("no_lockout", {**good, "lockouts": [1]}),
            ("no_lockout", {**good, "lockouts": "x"}),
            ("no_lockout", {**good, "reason": "kill_since_reset"}),
            ("no_lockout", {**good, "lockouts": [lk]}),
            ("locked", {**good, "reason": "kill_since_reset"}),  # locked with no lockouts
            ("locked", {**good, "reason": "kill_since_reset", "lockouts": [{"instance": "X"}]}),
            ("locked", {**good, "reason": "kill_since_reset", "lockouts": [{**lk, "encounters": [{"name": 3}]}]}),
            ("locked", {**good, "reason": "no_kills_recorded", "lockouts": [lk]}),
            ("unavailable", {**good, "reason": "no_kills_recorded"}),
            ("no_lockout", {**good, "source": 5}),
        ]
        for status, detail in cases:
            with self.subTest(status=status, detail=detail):
                self.setUp()
                self.add(1, status, "2026-12-16 09:30:00", detail=json.dumps(detail))
                w = self.export()["lockouts"]
                self.assertEqual(w["status"], "unavailable")
                self.assertEqual(w["characters"][0]["reason"], "bad_detail")
                self.assertEqual(w["characters"][0]["lockouts"], [])
                self.assertIsNone(w["writer"])
                self.assertIsNone(w["source"])
                self.assert_valid_v3()
        self.setUp()
        self.add(1, "locked", "2026-12-16 09:30:00", detail=json.dumps({**good, "reason": "kill_since_reset", "lockouts": [lk]}))
        self.assertEqual(self.export()["lockouts"]["status"], "locked")

    def test_character_missing_from_newest_pull_is_stale_not_hidden(self):
        lk = [{"instance": "Test Raid One", "mode": "Normal",
               "encounters": [{"name": "First Test Boss", "last_kill_ct": "2026-12-15 21:00"}]}]
        self.add(1, "locked", "2026-12-16 09:30:00", reason="kill_since_reset", lockouts_=lk)
        self.add(2, "no_lockout", "2026-12-16 09:30:00", reason="no_kills_recorded")
        self.add(2, "no_lockout", "2026-12-17 09:30:00", reason="no_kills_recorded")  # partial pull: only char 2
        w = self.export()["lockouts"]
        self.assertEqual(w["status"], "unavailable")
        self.assertEqual(w["observed_at_ct"], "2026-12-17 09:30:00")
        by = {c["character_id"]: c for c in w["characters"]}
        self.assertEqual((by[1]["status"], by[1]["reason"], by[1]["observed_at_ct"]), ("unavailable", "stale", "2026-12-16 09:30:00"))
        self.assertEqual(by[2]["status"], "no_lockout")
        self.assert_valid_v3()

    def test_every_summary_shape_validates_against_v3_without_jsonschema(self):
        from waypoint import schema_check
        lk = [{"instance": "Test Raid One", "mode": "Normal",
               "encounters": [{"name": "First Test Boss", "last_kill_ct": "2026-12-15 21:00"}]}]
        shapes = {
            "no_writer": [],
            "unavailable": [(1, "unavailable", "links_only", None)],
            "no_lockout": [(1, "no_lockout", "no_kills_recorded", None), (2, "no_lockout", "no_kill_since_reset", None)],
            "locked": [(1, "locked", "kill_since_reset", lk), (2, "no_lockout", "no_kills_recorded", None)],
        }
        with open(os.path.join(ROOT, "companion", "schema", "v3.json")) as f:
            schema = json.load(f)
        for want, rows in shapes.items():
            with self.subTest(want=want):
                self.setUp()
                for cid, status, reason, lks in rows:
                    self.add(cid, status, "2026-12-16 09:30:00", reason=reason, lockouts_=lks)
                con = sqlite3.connect(self.db.path)
                con.row_factory = sqlite3.Row
                data = self.m.build(con)
                con.close()
                self.assertEqual(data["weekly_items"]["lockouts"]["status"], want)
                schema_check._check(schema, schema, data, "$", errs := [])  # stdlib validator, no jsonschema
                self.assertEqual(errs, [])
                self.assertEqual(schema_check.errors_for(data, schema), [])
                bad = copy.deepcopy(data)
                bad["weekly_items"]["lockouts"]["status"] = "zero"
                errs2 = []
                schema_check._check(schema, schema, bad, "$", errs2)
                self.assertTrue(errs2)

    def assert_valid_v3(self):
        from waypoint import schema_check
        con = sqlite3.connect(self.db.path)
        con.row_factory = sqlite3.Row
        data = self.m.build(con)
        con.close()
        with open(os.path.join(ROOT, "companion", "schema", "v3.json")) as f:
            schema = json.load(f)
        errs = []
        schema_check._check(schema, schema, data, "$", errs)
        self.assertEqual(errs, [])

    def test_guildmate_rows_ignored(self):
        self.add(3, "locked", "2026-12-16 09:30:00")
        self.assertEqual(self.export()["lockouts"]["status"], "no_writer")

    def test_export_validates_against_schema_v3(self):
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema not installed")
        lockouts.append_db(lockouts.probe_raw(RAW), self.db.path)
        con = sqlite3.connect(self.db.path)
        con.row_factory = sqlite3.Row
        data = self.m.build(con)
        con.close()
        with open(os.path.join(ROOT, "companion", "schema", "v3.json")) as f:
            schema = json.load(f)
        jsonschema.validate(data, schema)
        data["weekly_items"]["lockouts"]["status"] = "zero"
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(data, schema)


class OwnerFirst(unittest.TestCase):
    """An ownerless roster stops probe_raw() before any input check, and lockouts.main() exits 2 with the fixed text."""

    def setUp(self):
        self.ti = hyg.ownerless_roster(self)
        self.absent = os.path.join(tempfile.mkdtemp(), "no-such-raw")
        self.addCleanup(shutil.rmtree, os.path.dirname(self.absent))

    def test_probe_raw_loads_the_owner_first(self):  # not LockoutInputError("--raw folder not found")
        self.assertRaises(self.ti.TrackedConfigError, lockouts.probe_raw, self.absent)

    def test_main_exits_2_with_the_fixed_text_and_no_traceback(self):
        code, out, err = run(["--raw", self.absent])
        self.assertEqual((code, out, err), (2, "", "lockouts: " + self.ti.OWNER_MISSING + "\n"))


if __name__ == "__main__":
    unittest.main()
