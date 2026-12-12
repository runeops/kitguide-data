"""One roster-owner loader (tracked_items.load_owner) for every caller that stores or filters by characters.owner.

Each caller takes the roster path the call actually uses (not only the default roster), and a roster without an
owner is an error that stops the call before anything is written. Placeholder names only.
"""
import contextlib, io, json, os, shutil, sqlite3, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, ROOT]

from waypoint import inventory, raid_readiness, roster, tracked_items  # noqa: E402
import names_lint as nl  # noqa: E402

OWNER = "Zowner"
BASE = os.path.join(ROOT, "config", "tracked_characters.json")


def write_roster(folder, name, owner):
    with open(BASE, encoding="utf-8") as fh:
        doc = json.load(fh)
    doc.pop("owner", None)
    if owner:
        doc["owner"] = owner
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh)
    return path


def fresh_db(path):
    con = sqlite3.connect(path)
    with open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8") as fh:
        con.executescript(fh.read())
    return con


class OwnerChokepoint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.with_owner = write_roster(self.tmp, "with.json", OWNER)
        self.no_owner = write_roster(self.tmp, "without.json", None)
        self.names = tracked_items.load_characters(self.with_owner)

    def test_loader_reads_the_given_path_and_a_missing_owner_is_an_error(self):
        self.assertEqual(tracked_items.load_owner(self.with_owner), OWNER)
        with self.assertRaises(tracked_items.TrackedConfigError) as ctx:
            tracked_items.load_owner(self.no_owner)
        self.assertEqual(str(ctx.exception), tracked_items.OWNER_MISSING)

    def test_seed_uses_the_roster_path_of_the_call(self):
        con = fresh_db(":memory:")
        added = roster.seed(con, self.names, roster_path=self.with_owner)
        self.assertEqual(len(added), len(self.names))
        self.assertEqual({o for (o,) in con.execute("SELECT owner FROM characters")}, {OWNER})

    def test_seed_missing_owner_is_an_error_and_writes_nothing(self):
        con = fresh_db(":memory:")
        with self.assertRaises(tracked_items.TrackedConfigError):
            roster.seed(con, self.names, roster_path=self.no_owner)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM characters").fetchone()[0], 0)

    def test_inventory_import_db_missing_owner_is_an_error(self):
        db = os.path.join(self.tmp, "w.db")
        fresh_db(db).close()
        with self.assertRaises(tracked_items.TrackedConfigError):
            inventory.import_db({"characters": []}, db, "0" * 64, self.no_owner)

    def test_inventory_owned_rows_filters_by_the_owner_of_the_given_roster(self):
        db = os.path.join(self.tmp, "w.db")
        con = fresh_db(db)
        roster.seed(con, self.names, roster_path=self.with_owner)
        con.commit()
        con.close()
        name, surname = self.names[0]
        doc = {"characters": [{"name": name, "surname": surname}], "warnings": []}
        self.assertEqual(inventory.owned_rows(doc, self.with_owner, db), [])
        with self.assertRaises(tracked_items.TrackedConfigError):
            inventory.owned_rows(doc, self.no_owner, db)

    def test_raid_readiness_db_levels_missing_owner_is_an_error(self):
        db = os.path.join(self.tmp, "w.db")
        fresh_db(db).close()
        warnings = []
        self.assertEqual(raid_readiness.db_observations(db, "2026-12-01", warnings, True, self.with_owner)[0], [])
        with self.assertRaises(tracked_items.TrackedConfigError):
            raid_readiness.db_observations(db, "2026-12-01", warnings, True, self.no_owner)

    def test_names_lint_regenerate_missing_owner_leaves_the_denylist_untouched(self):
        cfg = os.path.join(self.tmp, "config")
        os.mkdir(cfg)
        shutil.copy(self.no_owner, os.path.join(cfg, "tracked_characters.local.json"))
        with open(os.path.join(cfg, "guild.local.json"), "w", encoding="utf-8") as fh:
            json.dump({"slug": "zguild"}, fh)
        deny = os.path.join(cfg, "names_denylist.json")
        shutil.copy(nl.DENYLIST, deny)
        with open(deny, "rb") as fh:
            before = fh.read()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(nl.regenerate(cfg, None), 2)
        with open(deny, "rb") as fh:
            self.assertEqual(fh.read(), before)
        self.assertIn("no usable owner", err.getvalue())


if __name__ == "__main__":
    unittest.main()
