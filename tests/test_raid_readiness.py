"""T-008: raid readiness and pace to 60 (python3 -m waypoint.raid_readiness).

Synthetic data only: fake characters, temp folders and temp DBs (never the
real waypoint.db), no account ids, GUIDs or machine identifiers.
"""
import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

from waypoint import inventory as inv_mod
from waypoint import raid_readiness as rr
from waypoint import guarded_fs
from waypoint.schema_check import errors_for, load_schema

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _winperm import deny_read, deny_write  # noqa: E402  (chmod on POSIX, a deny ACE on Windows)
from _tempfail import refuse_creating  # noqa: E402
ROOT = os.path.dirname(HERE)
FIX = os.path.join(HERE, "fixtures", "raid_readiness")
LIST_NEW = os.path.join(FIX, "addons-installed-2026-11-26.txt")
LIST_OLD = os.path.join(FIX, "addons-installed-legacy-2026-11-20.txt")
COLLECTION = os.path.join(FIX, "addonwell-collection-2026-11-27-0900.json")
CHARS = (("Testa", "Shaman"), ("Testo", "Druid"))


import test_tracked_characters_hygiene as hyg  # noqa: E402

setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the fixture roster's owner


def snapshot(day, chars, status="ok", version=3):
    return {"format": "waypoint-daily-snapshot", "schema_version": version, "date": day,
            "timezone": "America/Chicago", "pc_status": status, "pc_reason": None,
            "characters": [dict({"name": s.split("-")[0].title(), "surname": s.split("-")[1].title(),
                                 "slug": s, "xp": None, "xp_max": None}, **c)
                           for s, c in chars.items()] if status == "ok" else []}


def write_history(folder, docs):
    os.makedirs(folder, exist_ok=True)
    for doc in docs:
        with open(os.path.join(folder, f"{doc['date']}.json"), "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
    return folder


def ok_place(items, when="2026-11-26 21:00 CT"):
    return {"status": "ok", "source": "Mastercraft", "scanned_ct": when,
            "items": [{"item_id": i, "count": n} for i, n in items]}


UNSCANNED = {"status": "unscanned", "source": None, "scanned_ct": None, "items": None}


def inv_char(slug, bags=UNSCANNED, bank=UNSCANNED, mail=UNSCANNED, equipped=None):
    name, surname = (p.title() for p in slug.split("-"))
    return {"slug": slug, "name": name, "surname": surname, "found_in": ["Mastercraft"],
            "places": {"bags": bags, "bank": bank, "mail": mail, "auctions": UNSCANNED},
            "equipped": equipped, "disagreements": [], "disagreements_truncated": 0, "missing": {}}


def inventory_doc(day, chars):
    return {"format": "waypoint-inventory", "schema_version": 1, "date": day, "timezone": "America/Chicago",
            "pc_status": "ok", "pc_reason": None, "sources": [], "characters": chars, "warnings": []}


def equipped(items, when="2026-11-26 21:00 CT"):
    return {"source": "Mastercraft", "scanned_ct": when,
            "items": [{"slot_id": sid, "slot": slot, "item_id": iid} for sid, slot, iid in items]}


def elapsed(a, b):
    """Days between two CT minute stamps (naive local; the tests avoid DST)."""
    from datetime import datetime
    f = "%Y-%m-%d %H:%M"
    return (datetime.strptime(b, f) - datetime.strptime(a, f)).total_seconds() / 86400


def read(path, mode="r"):
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as fh:
        return fh.read()


def make_db(path, rows):
    con = sqlite3.connect(path)
    with open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8") as fh:
        con.executescript(fh.read())
    ids = {}
    for name, surname, owner, region in (("Testa", "Shaman", "Testowner", "us"), ("Testo", "Druid", "Testowner", "us"),
                                         ("Testg", "Guildmate", "guildmate", "us"), ("Testa", "Shaman", "Testowner", "eu")):
        cur = con.execute("INSERT INTO characters(name,surname,owner,region) VALUES(?,?,?,?)",
                          (name, surname, owner, region))
        ids[f"{name}-{surname}".lower() + ("" if region == "us" else f"@{region}")] = cur.lastrowid
    for slug, taken_at, source, level, summary in rows:
        con.execute("INSERT INTO snapshots(character_id,taken_at,source,level,is_summary) VALUES(?,?,?,?,?)",
                    (ids[slug], taken_at, source, level, summary))
    con.commit()
    con.close()
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.hist = os.path.join(self.tmp.name, "snapshots")
        os.makedirs(self.hist)

    def build(self, day="2026-11-27", **kw):
        kw.setdefault("characters", CHARS)
        kw.setdefault("history_dir", self.hist)
        kw.setdefault("db_path", None)
        doc = rr.build(day, **kw)
        self.assertEqual(errors_for(doc, load_schema(rr.SCHEMA)), [])
        return doc

    def char(self, doc, slug):
        return next(c for c in doc["characters"] if c["slug"] == slug)


# --------------------------------------------------------------------------- attunement + Drakefire

class Attunement(Base):
    def test_attunement_is_unknown_never_zero_of_sixteen(self):
        doc = self.build()
        for c in doc["characters"]:
            att = c["onyxia_attunement"]
            self.assertEqual(att["status"], "unknown")
            self.assertIn("not verified", att["reason"])
            self.assertNotIn("steps_done", att)
        self.assertNotIn("0/16", "\n".join(rr.lines(doc)))
        self.assertNotIn("0 / 16", "\n".join(rr.lines(doc)))

    def test_drakefire_item_id_is_16309(self):
        self.assertEqual(rr.DRAKEFIRE_AMULET, 16309)


class Drakefire(Base):
    def inv(self, chars, day="2026-11-26"):
        path = os.path.join(self.tmp.name, f"inventory-{day}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(inventory_doc(day, chars), fh)
        inv_mod.load_doc(path)  # the synthetic file is a valid waypoint-inventory v1 document
        return path

    def test_present_in_bags(self):
        path = self.inv([inv_char("testa-shaman", bags=ok_place([(16309, 1), (8170, 20)]), bank=ok_place([]),
                                  equipped=equipped([]))])
        d = self.char(self.build(inventory_path=path), "testa-shaman")["drakefire_amulet"]
        self.assertEqual(d["status"], "present")
        self.assertEqual(d["where"], ["bags"])
        self.assertEqual(d["inventory_date"], "2026-11-26")

    def test_present_when_equipped_even_if_bank_unscanned(self):
        path = self.inv([inv_char("testa-shaman", bags=ok_place([]), equipped=equipped([(2, "Neck", 16309)]))])
        d = self.char(self.build(inventory_path=path), "testa-shaman")["drakefire_amulet"]
        self.assertEqual((d["status"], d["where"]), ("present", ["equipped"]))

    def test_present_in_bank(self):
        path = self.inv([inv_char("testa-shaman", bags=ok_place([]), bank=ok_place([(16309, 1)]))])
        d = self.char(self.build(inventory_path=path), "testa-shaman")["drakefire_amulet"]
        self.assertEqual((d["status"], d["where"]), ("present", ["bank"]))

    def test_absent_only_when_bags_bank_and_gear_were_scanned(self):
        path = self.inv([inv_char("testa-shaman", bags=ok_place([(8170, 3)]), bank=ok_place([], "2026-11-25 20:00 CT"),
                                  equipped=equipped([(2, "Neck", 12345)]))])
        d = self.char(self.build(inventory_path=path), "testa-shaman")["drakefire_amulet"]
        self.assertEqual(d["status"], "absent")
        self.assertIsNone(d["where"])
        self.assertEqual(d["scanned_ct"], {"bags": "2026-11-26 21:00 CT", "bank": "2026-11-25 20:00 CT",
                                           "equipped": "2026-11-26 21:00 CT"})

    def test_unscanned_bank_is_unknown_not_absent(self):
        path = self.inv([inv_char("testa-shaman", bags=ok_place([]), equipped=equipped([]))])
        d = self.char(self.build(inventory_path=path), "testa-shaman")["drakefire_amulet"]
        self.assertEqual(d["status"], "unknown")
        self.assertIn("bank", d["reason"])

    def test_unknown_gear_is_unknown_not_absent(self):
        path = self.inv([inv_char("testa-shaman", bags=ok_place([]), bank=ok_place([]))])
        d = self.char(self.build(inventory_path=path), "testa-shaman")["drakefire_amulet"]
        self.assertEqual(d["status"], "unknown")
        self.assertIn("equipped", d["reason"])

    def test_character_missing_from_inventory_is_unknown(self):
        path = self.inv([inv_char("testa-shaman", bags=ok_place([]), bank=ok_place([]), equipped=equipped([]))])
        d = self.char(self.build(inventory_path=path), "testo-druid")["drakefire_amulet"]
        self.assertEqual(d["status"], "unknown")

    def test_no_inventory_file_is_unknown(self):
        doc = self.build(inventory_path=None)
        for c in doc["characters"]:
            self.assertEqual(c["drakefire_amulet"]["status"], "unknown")
            self.assertIsNone(c["drakefire_amulet"]["inventory_date"])

    def test_inventory_after_report_date_exits_2(self):
        path = self.inv([], day="2026-11-28")
        with self.assertRaises(rr.RaidReadinessError):
            self.build(inventory_path=path)

    def test_invalid_inventory_exits_2(self):
        path = os.path.join(self.tmp.name, "inventory-bad.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"format": "waypoint-inventory", "schema_version": 1, "date": "2026-11-26"}, fh)
        with self.assertRaises(Exception) as ctx:
            self.build(inventory_path=path)
        self.assertIsInstance(ctx.exception, rr.ERRORS)

    def test_default_inventory_is_newest_ok_file_in_folder(self):
        inv_dir = os.path.join(self.tmp.name, "inventory")
        os.makedirs(inv_dir)
        for day, amulet in (("2026-11-25", []), ("2026-11-26", [(16309, 1)])):
            with open(os.path.join(inv_dir, f"{day}.json"), "w", encoding="utf-8") as fh:
                json.dump(inventory_doc(day, [inv_char("testa-shaman", bags=ok_place(amulet), bank=ok_place([]),
                                                       equipped=equipped([]))]), fh)
        d = self.char(self.build(inventory_dir=inv_dir), "testa-shaman")["drakefire_amulet"]
        self.assertEqual((d["status"], d["inventory_date"]), ("present", "2026-11-26"))


# --------------------------------------------------------------------------- pace to 60

class Pace(Base):
    def test_required_rate_and_observed_average(self):
        write_history(self.hist, [
            snapshot("2026-11-22", {"testa-shaman": {"level": 47, "last_seen_ct": "2026-11-22 20:00 CT"}}),
            snapshot("2026-11-25", {"testa-shaman": {"level": 48, "last_seen_ct": "2026-11-24 23:00 CT"}}),
            snapshot("2026-11-27", {"testa-shaman": {"level": 51, "xp": 500, "xp_max": 1000,
                                                     "last_seen_ct": "2026-11-27 00:11 CT"}}),
        ])
        doc = self.build()
        self.assertEqual(doc["raid_unlock"]["date"], "2026-12-09")
        self.assertEqual(doc["raid_unlock"]["days_left"], 12)
        p = self.char(doc, "testa-shaman")["pace"]
        self.assertEqual(p["level"], 51)
        self.assertEqual(p["level_observed_ct"], "2026-11-27 00:11 CT")
        self.assertEqual(p["level_source"], "daily-snapshot")
        self.assertEqual(p["levels_needed"], 9)
        self.assertEqual(p["days_left"], 12)
        self.assertEqual(p["required_levels_per_day"], 0.75)
        obs = p["observed"]
        self.assertEqual(obs["window_days"], 7)
        self.assertEqual((obs["from_date"], obs["from_level"], obs["to_date"], obs["to_level"]),
                         ("2026-11-22", 47, "2026-11-27", 51))
        self.assertEqual(obs["levels_per_day"], round(4 / elapsed("2026-11-22 20:00", "2026-11-27 00:11"), 2))
        self.assertEqual(obs["levels_per_day"], 0.96)
        self.assertEqual(p["status"], "on_track")
        self.assertEqual(doc["planning_rate"], {"levels_per_day": 0.81, "as_of": "2026-11-23",
                                                "source": "docs/roadmap.md"})

    def test_behind(self):
        write_history(self.hist, [
            snapshot("2026-11-22", {"testa-shaman": {"level": 47, "last_seen_ct": "2026-11-22 20:00 CT"}}),
            snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 00:11 CT"}}),
        ])
        p = self.char(self.build(), "testa-shaman")["pace"]
        self.assertEqual(p["status"], "behind")
        self.assertEqual(p["required_levels_per_day"], 0.92)
        self.assertEqual(p["observed"]["levels_per_day"], 0.48)

    def test_single_observation_is_insufficient_history(self):
        write_history(self.hist, [
            snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 00:11 CT"}})])
        p = self.char(self.build(), "testa-shaman")["pace"]
        self.assertEqual(p["status"], "insufficient_history")
        self.assertIsNone(p["observed"]["levels_per_day"])
        self.assertEqual(p["required_levels_per_day"], 0.92)
        self.assertIn("insufficient history", "\n".join(rr.lines(self.build())))

    def test_same_day_observations_are_insufficient_history(self):
        write_history(self.hist, [
            snapshot("2026-11-26", {"testa-shaman": {"level": 48, "last_seen_ct": "2026-11-27 00:01 CT"}}),
            snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 09:00 CT"}})])
        self.assertEqual(self.char(self.build(), "testa-shaman")["pace"]["status"], "insufficient_history")

    def test_observations_outside_the_window_are_ignored(self):
        write_history(self.hist, [
            snapshot("2026-11-10", {"testa-shaman": {"level": 30, "last_seen_ct": "2026-11-10 20:00 CT"}}),
            snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 00:11 CT"}})])
        p = self.char(self.build(), "testa-shaman")["pace"]
        self.assertEqual(p["status"], "insufficient_history")
        p = self.char(self.build(window_days=30), "testa-shaman")["pace"]
        self.assertEqual(p["observed"]["window_days"], 30)
        self.assertEqual(p["observed"]["levels_per_day"], round(19 / elapsed("2026-11-10 20:00", "2026-11-27 00:11"), 2))

    def test_unplayed_character_is_dated_by_last_seen(self):
        same = {"level": 10, "last_seen_ct": "2026-11-23 20:39 CT"}
        write_history(self.hist, [snapshot("2026-11-24", {"testo-druid": same}),
                                  snapshot("2026-11-27", {"testo-druid": same})])
        p = self.char(self.build(), "testo-druid")["pace"]
        self.assertEqual(p["level_observed_ct"], "2026-11-23 20:39 CT")
        self.assertEqual(p["status"], "insufficient_history")

    def test_level_60_is_at_cap(self):
        write_history(self.hist, [
            snapshot("2026-11-27", {"testa-shaman": {"level": 60, "last_seen_ct": "2026-11-27 00:11 CT"}})])
        p = self.char(self.build(), "testa-shaman")["pace"]
        self.assertEqual((p["status"], p["levels_needed"], p["required_levels_per_day"]), ("at_cap", 0, None))

    def test_on_or_after_unlock_is_past_deadline(self):
        write_history(self.hist, [
            snapshot("2026-12-09", {"testa-shaman": {"level": 58, "last_seen_ct": "2026-12-09 08:00 CT"}})])
        doc = self.build("2026-12-09")
        p = self.char(doc, "testa-shaman")["pace"]
        self.assertEqual((p["status"], p["days_left"], p["required_levels_per_day"]), ("past_deadline", 0, None))
        self.assertEqual(doc["raid_unlock"]["days_left"], 0)

    def test_no_level_anywhere(self):
        p = self.char(self.build(), "testo-druid")["pace"]
        self.assertEqual(p["status"], "no_level")
        self.assertIsNone(p["level"])

    def test_snapshots_after_report_date_are_not_read(self):
        write_history(self.hist, [
            snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 00:11 CT"}}),
            snapshot("2026-11-28", {"testa-shaman": {"level": 52, "last_seen_ct": "2026-11-28 00:11 CT"}})])
        self.assertEqual(self.char(self.build(), "testa-shaman")["pace"]["level"], 49)

    def test_offline_and_unknown_version_snapshots_are_skipped_with_a_note(self):
        write_history(self.hist, [
            snapshot("2026-11-25", {}, status="no_data"),
            snapshot("2026-11-26", {"testa-shaman": {"level": 40, "last_seen_ct": "2026-11-26 00:11 CT"}}, version=2),
            snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 00:11 CT"}})])
        doc = self.build()
        self.assertEqual(self.char(doc, "testa-shaman")["pace"]["status"], "insufficient_history")
        self.assertIn("history_version_skipped", [w["code"] for w in doc["warnings"]])

    def test_v4_snapshots_are_read(self):
        write_history(self.hist, [
            snapshot("2026-11-22", {"testa-shaman": {"level": 47, "last_seen_ct": "2026-11-22 20:00 CT"}}),
            snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 00:11 CT"}}, version=4)])
        self.assertEqual(self.char(self.build(), "testa-shaman")["pace"]["status"], "behind")

    def test_malformed_snapshot_exits_2(self):
        for bad in ({"level": "49", "last_seen_ct": "2026-11-27 00:11 CT"},
                    {"level": 61, "last_seen_ct": "2026-11-27 00:11 CT"},
                    {"level": 49, "last_seen_ct": "yesterday"}):
            with self.subTest(bad=bad):
                write_history(self.hist, [snapshot("2026-11-27", {"testa-shaman": bad})])
                with self.assertRaises(rr.RaidReadinessError):
                    self.build()

    def test_misdated_or_unreadable_snapshot_exits_2(self):
        doc = snapshot("2026-11-26", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-26 00:11 CT"}})
        with open(os.path.join(self.hist, "2026-11-27.json"), "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        with self.assertRaises(rr.RaidReadinessError):
            self.build()
        with open(os.path.join(self.hist, "2026-11-27.json"), "w", encoding="utf-8") as fh:
            fh.write("{not json")
        with self.assertRaises(rr.RaidReadinessError):
            self.build()

    def test_missing_history_folder_exits_2(self):
        with self.assertRaises(rr.RaidReadinessError):
            self.build(history_dir=os.path.join(self.tmp.name, "typo"))

    def test_bad_window_exits_2(self):
        with self.assertRaises(rr.RaidReadinessError):
            self.build(window_days=0)


class PaceFromDb(Base):
    def test_db_levels_are_read_only_and_join_snapshot_history(self):
        db = make_db(os.path.join(self.tmp.name, "w.db"), [
            ("testa-shaman", "2026-11-22 20:45:46", "armory", 47, 0),
            ("testa-shaman", "2026-11-25 09:46:17", "blizzard-api", 49, 0),
            ("testa-shaman", "2026-11-26 09:00:00", "journey-summary", 55, 1),   # summary rows are ignored
            ("testa-shaman", "2026-11-26 10:00:00", "owner_chat", 58, 0),       # chat-reported levels are ignored
            ("testa-shaman", "2026-11-28 09:00:00", "blizzard-api", 52, 0),      # after the report date
            ("testg-guildmate", "2026-11-26 09:00:00", "blizzard-api", 60, 0),
        ])
        before = os.stat(db).st_mtime_ns, read(db, "rb")
        write_history(self.hist, [
            snapshot("2026-11-27", {"testa-shaman": {"level": 50, "last_seen_ct": "2026-11-27 00:11 CT"}})])
        doc = self.build(db_path=db)
        p = self.char(doc, "testa-shaman")["pace"]
        self.assertEqual((p["level"], p["level_source"]), (50, "daily-snapshot"))
        self.assertEqual((p["observed"]["from_date"], p["observed"]["from_level"]), ("2026-11-22", 47))
        self.assertEqual(p["observed"]["levels_per_day"], round(3 / elapsed("2026-11-22 20:45", "2026-11-27 00:11"), 2))
        self.assertNotIn("testg-guildmate", [c["slug"] for c in doc["characters"]])
        self.assertEqual((os.stat(db).st_mtime_ns, read(db, "rb")), before)

    def test_db_only_level(self):
        db = make_db(os.path.join(self.tmp.name, "w.db"), [
            ("testo-druid", "2026-11-24 09:38:43", "blizzard-api", 10, 0)])
        p = self.char(self.build(db_path=db), "testo-druid")["pace"]
        self.assertEqual((p["level"], p["level_source"], p["level_observed_ct"]),
                         (10, "waypoint.db:blizzard-api", "2026-11-24 09:38 CT"))

    def test_stale_lower_level_later_does_not_lower_the_level(self):
        db = make_db(os.path.join(self.tmp.name, "w.db"), [
            ("testa-shaman", "2026-11-25 09:00:00", "blizzard-api", 49, 0),
            ("testa-shaman", "2026-11-26 09:00:00", "armory", 47, 0)])
        p = self.char(self.build(db_path=db), "testa-shaman")["pace"]
        self.assertEqual(p["level"], 49)

    def test_missing_explicit_db_exits_2_and_is_not_created(self):
        db = os.path.join(self.tmp.name, "nope.db")
        with self.assertRaises(rr.RaidReadinessError):
            self.build(db_path=db)
        self.assertFalse(os.path.exists(db))


# --------------------------------------------------------------------------- DBM presence

class Dbm(Base):
    def pkgs(self, doc):
        return {p["key"]: p for p in doc["dbm"]["packages"]}

    def test_three_packages_named_with_verified_folders(self):
        doc = self.build()
        self.assertEqual([(p["key"], p["name"], p["folders"], p["curseforge"]) for p in doc["dbm"]["packages"]], [
            ("deadly-boss-mods", "Deadly Boss Mods", ["DBM-Core"],
             "https://www.curseforge.com/wow/addons/deadly-boss-mods"),
            ("dbm-dungeons", "DBM Dungeons", ["DBM-Party-Vanilla", "DBM-Party-Forever"],
             "https://www.curseforge.com/wow/addons/deadly-boss-mods-dbm-dungeons"),
            ("dbm-raids-vanilla", "DBM Forever & Vanilla", ["DBM-Raids-Vanilla"],
             "https://www.curseforge.com/wow/addons/dbm-vanilla"),
        ])

    def test_no_source_is_unknown(self):
        doc = self.build()
        for p in doc["dbm"]["packages"]:
            self.assertEqual((p["status"], p["observed_date"], p["source"]), ("unknown", None, None))

    def test_folder_list_gives_present_and_absent_with_date(self):
        doc = self.build(addons_list=LIST_NEW)
        pk = self.pkgs(doc)
        self.assertEqual(pk["deadly-boss-mods"]["status"], "present")
        self.assertEqual(pk["dbm-dungeons"]["status"], "present")
        self.assertEqual(pk["dbm-dungeons"]["folders_found"], ["DBM-Party-Forever"])
        self.assertEqual(pk["dbm-raids-vanilla"]["status"], "absent")
        for p in pk.values():
            self.assertEqual((p["observed_date"], p["source"]), ("2026-11-26", "pc_addons_folder_list"))
            self.assertEqual(p["source_file"], "addons-installed-2026-11-26.txt")
            self.assertEqual(p["age_days"], 1)

    def test_space_separated_legacy_list_exits_2(self):
        """Sentinel M4: one folder name per line only; anything else is not a listing."""
        with self.assertRaises(rr.RaidReadinessError):
            self.build(addons_list=LIST_OLD)

    def write_list(self, text, name="addons-installed-2026-11-27.txt", mode="w", encoding="utf-8"):
        path = os.path.join(self.tmp.name, name)
        with open(path, mode, **({} if "b" in mode else {"encoding": encoding})) as fh:
            fh.write(text)
        return path

    def test_captured_powershell_error_exits_2(self):
        path = self.write_list("Get-ChildItem : Access is denied.\r\n    + CategoryInfo : PermissionDenied\r\n")
        with self.assertRaises(rr.RaidReadinessError):
            self.build(addons_list=path)

    def test_listing_without_a_known_installed_folder_exits_2(self):
        path = self.write_list("Foo\nBar\nDBM-Core\n")
        with self.assertRaises(rr.RaidReadinessError) as ctx:
            self.build(addons_list=path)
        self.assertIn("Polestar", str(ctx.exception))

    def test_utf16_listing_and_truncated_utf16_exits_2(self):
        good = "\r\n".join(["Polestar", "EllesmereUI", "DBM-Core"]).encode("utf-16")
        pk = self.pkgs(self.build(addons_list=self.write_list(good, mode="wb")))
        self.assertEqual(pk["deadly-boss-mods"]["status"], "present")
        with self.assertRaises(rr.RaidReadinessError):
            self.build(addons_list=self.write_list(good[:-1], name="addons-installed-2026-11-26.txt", mode="wb"))

    def test_folder_names_match_exactly(self):
        pk = self.pkgs(self.build(addons_list=self.write_list("Polestar\ndbm-core\n")))
        self.assertEqual(pk["deadly-boss-mods"]["status"], "absent")

    def test_collection_presence_counts_absence_stays_unknown(self):
        pk = self.pkgs(self.build(collection=COLLECTION))
        self.assertEqual(pk["deadly-boss-mods"]["status"], "present")
        self.assertEqual(pk["deadly-boss-mods"]["source"], "addonwell_collection")
        self.assertEqual(pk["deadly-boss-mods"]["observed_date"], "2026-11-27")
        self.assertEqual(pk["dbm-raids-vanilla"]["status"], "present")
        self.assertEqual(pk["dbm-dungeons"]["status"], "unknown")
        self.assertIn("Addonwell-managed", pk["dbm-dungeons"]["detail"])

    def test_newest_definite_source_wins(self):
        pk = self.pkgs(self.build(addons_list=LIST_NEW, collection=COLLECTION))
        self.assertEqual((pk["dbm-raids-vanilla"]["status"], pk["dbm-raids-vanilla"]["source"]),
                         ("present", "addonwell_collection"))
        # the collection says nothing about DBM Dungeons, so the (older) folder list answers
        self.assertEqual((pk["dbm-dungeons"]["status"], pk["dbm-dungeons"]["source"]),
                         ("present", "pc_addons_folder_list"))

    def test_coverage_is_never_claimed(self):
        doc = self.build(addons_list=LIST_NEW)
        self.assertEqual(doc["dbm"]["raid_module_coverage"], "unknown")
        self.assertIn("not raid-module coverage", doc["dbm"]["coverage_note"])
        text = "\n".join(rr.lines(doc))
        self.assertIn("coverage unknown", text)

    def test_list_without_date_needs_explicit_date(self):
        path = os.path.join(self.tmp.name, "addons.txt")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("DBM-Core\nPolestar\n")
        with self.assertRaises(rr.RaidReadinessError):
            self.build(addons_list=path)
        pk = self.pkgs(self.build(addons_list=path, addons_list_date="2026-11-27"))
        self.assertEqual((pk["deadly-boss-mods"]["status"], pk["deadly-boss-mods"]["observed_date"]),
                         ("present", "2026-11-27"))

    def test_future_dated_or_empty_list_exits_2(self):
        empty = os.path.join(self.tmp.name, "addons-installed-2026-11-27.txt")
        open(empty, "w").close()
        with self.assertRaises(rr.RaidReadinessError):
            self.build(addons_list=empty)
        with self.assertRaises(rr.RaidReadinessError):
            self.build("2026-11-25", addons_list=LIST_NEW)

    def test_bad_collection_exits_2(self):
        path = os.path.join(self.tmp.name, "addonwell-collection-2026-11-27-0900.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"format": "something-else", "schema_version": 1, "addons": []}, fh)
        with self.assertRaises(rr.RaidReadinessError):
            self.build(collection=path)

    def test_collection_for_another_game_exits_2(self):
        doc = json.loads(read(COLLECTION))
        doc["game"] = "wow-retail"
        path = os.path.join(self.tmp.name, "addonwell-collection-2026-11-27-0900.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        with self.assertRaises(rr.RaidReadinessError):
            self.build(collection=path)

    def test_credential_like_paths_are_refused(self):
        for kw in ({"addons_list": os.path.join(self.tmp.name, "Config.wtf")},
                   {"collection": os.path.join(self.tmp.name, "auth.json")}):
            with self.subTest(kw=kw), self.assertRaises(Exception) as ctx:
                self.build(**kw)
            self.assertIsInstance(ctx.exception, rr.ERRORS)


# --------------------------------------------------------------------------- CLI, lines, determinism

class Cli(Base):
    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rr.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def roster(self):
        path = os.path.join(self.tmp.name, "tracked_characters.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"format": "waypoint-tracked-characters", "schema_version": 1, "owner": "Testowner",
                       "characters": [{"name": n, "surname": s} for n, s in CHARS]}, fh)
        return path

    def test_writes_file_idempotently_and_prints_lines(self):
        write_history(self.hist, [
            snapshot("2026-11-22", {"testa-shaman": {"level": 47, "last_seen_ct": "2026-11-22 20:00 CT"}}),
            snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 00:11 CT"}})])
        out_dir = os.path.join(self.tmp.name, "out")
        args = ("--date", "2026-11-27", "--history", self.hist, "--no-db", "--no-inventory",
                "--tracked-characters", self.roster(), "--addons-list", LIST_NEW, "--out", out_dir)
        code, out, _ = self.run_main(*args)
        self.assertEqual(code, 0, out)
        path = os.path.join(out_dir, "2026-11-27.json")
        first = read(path)
        code, out, _ = self.run_main(*args)
        self.assertEqual(code, 0)
        self.assertIn("unchanged", out)
        self.assertEqual(read(path), first)
        code, out, _ = self.run_main(*args, "--stdout", "--print-lines")
        self.assertEqual(code, 0)
        self.assertIn("Pace to 60", out)
        self.assertIn("Testa Shaman: level 49", out)
        self.assertIn("Onyxia attunement: unknown", out)
        self.assertIn("Drakefire Amulet", out)
        self.assertIn("DBM-Raids-Vanilla", out)

    def test_failure_exits_2_and_writes_nothing(self):
        write_history(self.hist, [snapshot("2026-11-27", {"testa-shaman": {"level": "x", "last_seen_ct": None}})])
        out_dir = os.path.join(self.tmp.name, "out")
        code, _, err = self.run_main("--date", "2026-11-27", "--history", self.hist, "--no-db", "--no-inventory",
                                     "--tracked-characters", self.roster(), "--out", out_dir)
        self.assertEqual(code, 2)
        self.assertIn("FAILED", err)
        self.assertFalse(os.path.exists(out_dir))

    def unwritable_args(self):
        write_history(self.hist, [
            snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 00:11 CT"}})])
        self.out_dir = os.path.join(self.tmp.name, "out")
        os.makedirs(self.out_dir)
        return ("--date", "2026-11-27", "--history", self.hist, "--no-db", "--no-inventory",
                "--tracked-characters", self.roster(), "--out", self.out_dir)

    def assertWriteRefused(self, code, out, err, needle):
        """Exit 2 with the usual FAILED line on stderr, no traceback, nothing in --out."""
        self.assertEqual(code, 2, (out, err))
        self.assertIn("raid_readiness: FAILED, nothing written: ", err)
        self.assertIn(needle, err)
        self.assertNotIn("Traceback", err)
        self.assertNotIn("written;", out)
        self.assertEqual(os.listdir(self.out_dir), [])

    def test_no_temp_name_left_exits_2(self):
        args = self.unwritable_args()
        patcher, attempts = refuse_creating(rr, lambda: FileExistsError(17, "File exists"))
        with patcher:
            code, out, err = self.run_main(*args)
        self.assertWriteRefused(code, out, err, f"no usable temporary file name after 16 attempts: {self.out_dir} "
                                                "may not be writable")
        self.assertEqual(len(attempts), 16)

    def test_temp_file_refused_exits_2(self):
        args = self.unwritable_args()
        patcher, attempts = refuse_creating(rr, lambda: PermissionError(13, "Permission denied"))
        with patcher:
            code, out, err = self.run_main(*args)
        # Windows retries a PermissionError in an existing directory os.access calls writable
        self.assertWriteRefused(code, out, err, "no usable temporary file name after 16 attempts"
                                if os.name == "nt" else "Permission denied")
        self.assertLessEqual(len(attempts), guarded_fs.TEMP_NAME_ATTEMPTS)

    def test_replace_fails_exits_2_and_removes_the_temp_file(self):
        args = self.unwritable_args()
        with mock.patch.object(rr.os, "replace", side_effect=OSError(5, "Input/output error")):
            code, out, err = self.run_main(*args)
        self.assertWriteRefused(code, out, err, "Input/output error")

    def test_out_is_a_file_exits_2(self):
        args = self.unwritable_args()
        os.rmdir(self.out_dir)
        with open(self.out_dir, "w", encoding="utf-8") as fh:
            fh.write("x")
        code, out, err = self.run_main(*args)
        self.assertEqual(code, 2, (out, err))
        self.assertIn("raid_readiness: FAILED, nothing written: ", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(read(self.out_dir), "x")

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root creates files in any directory")
    def test_unwritable_out_folder_exits_2(self):
        """A real folder no file can be created in (POSIX r-x; Windows: an icacls deny ACE, where
        the name loop is bounded by TEMP_NAME_ATTEMPTS)."""
        args = self.unwritable_args()
        deny_write(self, self.out_dir)
        code, out, err = self.run_main(*args)
        self.assertWriteRefused(code, out, err, "nothing written")

    def test_output_has_no_guids_or_paths(self):
        write_history(self.hist, [
            snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 00:11 CT"}})])
        blob = json.dumps(self.build(addons_list=LIST_NEW, collection=COLLECTION))
        self.assertNotIn("Player-", blob)
        self.assertNotIn(self.tmp.name, blob)

    def test_same_inputs_same_bytes(self):
        write_history(self.hist, [
            snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 00:11 CT"}})])
        self.assertEqual(rr.dumps(self.build(addons_list=LIST_NEW)), rr.dumps(self.build(addons_list=LIST_NEW)))


# --------------------------------------------------------------------------- Sentinel 2026-11-27 fixes

class PaceReview(Base):
    def test_stale_newest_reading_is_insufficient_history(self):
        """M1: readings from early November must not give a verdict on Nov 27."""
        write_history(self.hist, [
            snapshot("2026-11-01", {"testa-shaman": {"level": 30, "last_seen_ct": "2026-11-01 20:00 CT"}}),
            snapshot("2026-11-05", {"testa-shaman": {"level": 40, "last_seen_ct": "2026-11-05 20:00 CT"}})])
        p = self.char(self.build(window_days=30), "testa-shaman")["pace"]
        self.assertEqual(p["status"], "insufficient_history")
        self.assertIn("stale", p["reason"])
        self.assertEqual(p["level"], 40)

    def test_window_is_anchored_on_the_report_date(self):
        write_history(self.hist, [
            snapshot("2026-11-18", {"testa-shaman": {"level": 40, "last_seen_ct": "2026-11-18 20:00 CT"}}),
            snapshot("2026-11-26", {"testa-shaman": {"level": 48, "last_seen_ct": "2026-11-26 20:00 CT"}})])
        p = self.char(self.build(), "testa-shaman")["pace"]  # 11-18 is more than 7 days before 11-27
        self.assertEqual(p["status"], "insufficient_history")

    def test_less_than_24_hours_across_midnight_is_insufficient(self):
        """M2: 23:59 -> 00:01 is two minutes, not one day."""
        write_history(self.hist, [
            snapshot("2026-11-26", {"testa-shaman": {"level": 48, "last_seen_ct": "2026-11-26 23:59 CT"}}),
            snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 00:01 CT"}})])
        p = self.char(self.build(), "testa-shaman")["pace"]
        self.assertEqual(p["status"], "insufficient_history")
        self.assertIsNone(p["observed"]["levels_per_day"])

    def test_snapshot_and_its_import_row_count_once(self):
        """M2: import_snapshot's pc-snapshot row (dated at the file mtime) duplicates the snapshot."""
        db = make_db(os.path.join(self.tmp.name, "w.db"), [
            ("testa-shaman", "2026-11-25 10:05:00", "pc-snapshot", 48, 0),
            ("testa-shaman", "2026-11-27 00:15:00", "pc-snapshot", 49, 0)])
        write_history(self.hist, [
            snapshot("2026-11-25", {"testa-shaman": {"level": 48, "last_seen_ct": "2026-11-25 10:00 CT"}}),
            snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 00:11 CT"}})])
        p = self.char(self.build(db_path=db), "testa-shaman")["pace"]
        self.assertEqual(p["observed"]["observations"], 2)
        self.assertEqual(p["level_source"], "daily-snapshot")

    def test_import_row_alone_still_counts(self):
        db = make_db(os.path.join(self.tmp.name, "w.db"), [
            ("testa-shaman", "2026-11-25 10:05:00", "pc-snapshot", 48, 0)])
        write_history(self.hist, [
            snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 00:11 CT"}})])
        p = self.char(self.build(db_path=db), "testa-shaman")["pace"]
        self.assertEqual((p["observed"]["from_level"], p["observed"]["observations"]), (48, 2))

    def test_lagging_reading_on_the_first_day_does_not_inflate_the_rate(self):
        """Low 14: armory 44 and a snapshot 47 on the same first day -> from_level 47."""
        db = make_db(os.path.join(self.tmp.name, "w.db"), [
            ("testa-shaman", "2026-11-22 08:00:00", "armory", 44, 0)])
        write_history(self.hist, [
            snapshot("2026-11-22", {"testa-shaman": {"level": 47, "last_seen_ct": "2026-11-22 20:00 CT"}}),
            snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 00:11 CT"}})])
        obs = self.char(self.build(db_path=db), "testa-shaman")["pace"]["observed"]
        self.assertEqual(obs["from_level"], 47)

    def test_db_region_is_us_only(self):
        """Low 7: an EU namesake at 60 is not the US character."""
        db = make_db(os.path.join(self.tmp.name, "w.db"), [
            ("testa-shaman@eu", "2026-11-26 09:00:00", "blizzard-api", 60, 0),
            ("testa-shaman", "2026-11-26 09:00:00", "blizzard-api", 49, 0)])
        p = self.char(self.build(db_path=db), "testa-shaman")["pace"]
        self.assertEqual((p["level"], p["status"]), (49, "insufficient_history"))

    def test_snapshot_without_pc_status_exits_2(self):
        """Low 6."""
        doc = snapshot("2026-11-27", {"testa-shaman": {"level": 49, "last_seen_ct": "2026-11-27 00:11 CT"}})
        del doc["pc_status"]
        write_history(self.hist, [doc])
        with self.assertRaises(rr.RaidReadinessError):
            self.build()

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads any folder")
    def test_unreadable_history_folder_exits_2(self):
        deny_read(self, self.hist, 0, 0o755)
        with self.assertRaises(rr.RaidReadinessError):
            self.build()

    def test_slug_without_surname(self):
        """Low 18: same rule as daily_snapshot.slug_of."""
        self.assertEqual(rr.slug_of("Testa", ""), "testa")
        self.assertEqual(rr.slug_of("Testa", "Shaman"), "testa-shaman")


class DrakefireReview(Base):
    def inv(self, row, day="2026-11-26"):
        path = os.path.join(self.tmp.name, f"inventory-{day}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(inventory_doc(day, [row]), fh)
        inv_mod.load_doc(path)
        return path

    def disagree(self, place, mc, eui, newer):
        return {"place": place, "item_id": 16309, "mastercraft": mc, "ellesmere": eui,
                "mastercraft_scanned_ct": "2026-11-25 20:00 CT", "ellesmere_scanned_ct": "2026-11-26 21:00 CT",
                "newer": newer}

    def scanned(self, **kw):
        row = inv_char("testa-shaman", bags=ok_place([]), bank=ok_place([], "2026-11-25 20:00 CT"),
                       equipped=equipped([]))
        row.update(kw)
        return row

    def test_newer_scan_with_the_amulet_is_present(self):
        """M3: Mastercraft (older) bank says 0, the newer EllesmereUIBags_Alts bank has it."""
        row = self.scanned(disagreements=[self.disagree("bank", 0, 1, "EllesmereUIBags_Alts")])
        d = self.char(self.build(inventory_path=self.inv(row)), "testa-shaman")["drakefire_amulet"]
        self.assertEqual((d["status"], d["where"]), ("present", ["bank"]))

    def test_older_scan_with_the_amulet_is_unknown_not_absent(self):
        row = self.scanned(disagreements=[self.disagree("bank", 0, 1, "Mastercraft")])
        d = self.char(self.build(inventory_path=self.inv(row)), "testa-shaman")["drakefire_amulet"]
        self.assertEqual(d["status"], "unknown")
        self.assertIn("disagree", d["reason"])

    def test_equipped_slot_disagreement_is_not_absent(self):
        row = self.scanned(disagreements=[{
            "place": "equipped", "item_id": 16309, "slot_id": 2, "mastercraft_item_id": None,
            "ellesmere_item_id": 16309, "mastercraft_scanned_ct": "2026-11-25 20:00 CT",
            "ellesmere_scanned_ct": "2026-11-26 21:00 CT"}])
        d = self.char(self.build(inventory_path=self.inv(row)), "testa-shaman")["drakefire_amulet"]
        self.assertNotEqual(d["status"], "absent")

    def test_truncated_disagreements_are_unknown_not_absent(self):
        row = self.scanned(disagreements_truncated=3)
        d = self.char(self.build(inventory_path=self.inv(row)), "testa-shaman")["drakefire_amulet"]
        self.assertEqual(d["status"], "unknown")
        self.assertIn("truncated", d["reason"])

    def test_unrelated_disagreement_keeps_absent(self):
        other = dict(self.disagree("bags", 2, 3, "EllesmereUIBags_Alts"), item_id=8170)
        row = self.scanned(disagreements=[other])
        d = self.char(self.build(inventory_path=self.inv(row)), "testa-shaman")["drakefire_amulet"]
        self.assertEqual(d["status"], "absent")

    def test_printed_line_has_reason_and_scan_times(self):
        """Low 9."""
        row = self.scanned()
        text = "\n".join(rr.lines(self.build(inventory_path=self.inv(row))))
        self.assertIn("bags 2026-11-26 21:00 CT", text)
        self.assertIn("bank 2026-11-25 20:00 CT", text)
        self.assertIn("Testo Druid unknown (Character not in the 2026-11-26 inventory scan)", text)  # reason printed

    def test_newer_skipped_inventory_file_is_noted(self):
        """Low 17: a newer but unusable file is not silently passed over."""
        inv_dir = os.path.join(self.tmp.name, "inventory")
        os.makedirs(inv_dir)
        with open(os.path.join(inv_dir, "2026-11-25.json"), "w", encoding="utf-8") as fh:
            json.dump(inventory_doc("2026-11-25", [self.scanned()]), fh)
        with open(os.path.join(inv_dir, "2026-11-26.json"), "w", encoding="utf-8") as fh:
            fh.write("{broken")
        doc = self.build(inventory_dir=inv_dir)
        self.assertEqual(self.char(doc, "testa-shaman")["drakefire_amulet"]["inventory_date"], "2026-11-25")
        self.assertIn("inventory_newer_skipped", [w["code"] for w in doc["warnings"]])


class SchemaAndAttunementReview(Base):
    def test_schema_ties_where_to_status(self):
        """Low 11: present needs a where list; absent/unknown have none."""
        doc = self.build()
        d = doc["characters"][0]["drakefire_amulet"]
        d.update(status="present", where=None)
        self.assertNotEqual(errors_for(doc, load_schema(rr.SCHEMA)), [])
        d.update(status="absent", where=["bags"])
        self.assertNotEqual(errors_for(doc, load_schema(rr.SCHEMA)), [])

    def test_attunement_reason_comes_from_onyxia_module(self):
        """Low 13: one source of truth; a fully verified chain must trip this test."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("onyxia_attunement",
                                                      os.path.join(ROOT, "scripts", "onyxia_attunement.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        self.assertEqual(rr.ATTUNEMENT_REASON, m.UNKNOWN_REASON)
        self.assertTrue(all(not all(st["verified"] for st in steps) for steps in m.CHAINS.values()),
                        "a chain is now verified: raid_readiness must report real attunement progress")


class CliReview(Cli):
    def test_out_equal_to_history_exits_2(self):
        """Low 16: --out must not overwrite daily snapshots."""
        code, _, err = self.run_main("--date", "2026-11-27", "--history", self.hist, "--no-db", "--no-inventory",
                                     "--tracked-characters", self.roster(), "--out", self.hist)
        self.assertEqual(code, 2)
        self.assertIn("--out", err)

    def test_env_vars_pick_db_and_inventory_dir(self):
        """Low 15: WAYPOINT_DB and WAYPOINT_INVENTORY_DIR, like waypoint.inventory."""
        db = make_db(os.path.join(self.tmp.name, "env.db"), [
            ("testa-shaman", "2026-11-26 09:00:00", "blizzard-api", 49, 0)])
        inv_dir = os.path.join(self.tmp.name, "inv")
        os.makedirs(inv_dir)
        with open(os.path.join(inv_dir, "2026-11-26.json"), "w", encoding="utf-8") as fh:
            json.dump(inventory_doc("2026-11-26", []), fh)
        from unittest import mock
        with mock.patch.dict(os.environ, {"WAYPOINT_DB": db, "WAYPOINT_INVENTORY_DIR": inv_dir}):
            code, out, _ = self.run_main("--date", "2026-11-27", "--history", self.hist, "--stdout",
                                         "--tracked-characters", self.roster())
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertEqual(doc["inputs"]["db"]["file"], "env.db")
        self.assertEqual(doc["inputs"]["inventory_file"], "2026-11-26.json")


if __name__ == "__main__":
    unittest.main()
