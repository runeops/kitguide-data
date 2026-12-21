"""Every entry point resolves load_owner(<its roster path>) first (before any --no-db or DB branch); a roster without an
owner is an error that writes nothing. One parametrized test covers all six callers in each mode. Placeholder names only."""
import ast, contextlib, glob, importlib.util, io, json, os, re, shutil, sqlite3, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(HERE := os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [HERE, ROOT]

from waypoint import import_snapshot, inventory, raid_readiness, roster, tracked_items  # noqa: E402
import names_lint as nl  # noqa: E402

OWNER = "Zowner"
BASE = os.path.join(ROOT, "config", "tracked_characters.json")
MISSING = tracked_items.OWNER_MISSING


def write_roster(folder, name, owner):
    with open(BASE, encoding="utf-8") as fh:
        doc = {k: v for k, v in json.load(fh).items() if k != "owner"} | ({"owner": owner} if owner else {})
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh)
    return path


def fresh_db(path):
    con = sqlite3.connect(path)
    with open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8") as fh:
        con.executescript(fh.read())
    return con


def load_bp():
    spec = importlib.util.spec_from_file_location("bp_owner_chokepoint", os.path.join(ROOT, "scripts", "blizzard_pull.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def captured(fn):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            code = fn()
        except SystemExit as exc:
            code = exc.code
        except tracked_items.TrackedConfigError as exc:
            code = f"raised: {exc}"
    return code, buf.getvalue()


class Callers:
    def __init__(self, tmp, roster_path):
        self.tmp, self.roster = tmp, roster_path
        self.db = os.path.join(tmp, "w.db")
        fresh_db(self.db).close()
        self.out = os.path.join(tmp, "out")
        os.makedirs(os.path.join(tmp, "in")), os.makedirs(os.path.join(tmp, "hist"))

    def db_rows(self):
        with contextlib.closing(sqlite3.connect(self.db)) as con:
            return con.execute("SELECT COUNT(*) FROM characters").fetchone()[0]

    def seed(self, mode):
        con = fresh_db(":memory:")
        got = captured(lambda: roster.seed(con, tracked_items.load_characters(), roster_path=self.roster))
        return got, con.execute("SELECT COUNT(*) FROM characters").fetchone()[0]

    def import_snapshot(self, mode):
        argv = ["--date", "2026-11-23", "--snapshots", os.path.join(self.tmp, "in"), "--db", self.db, "--tracked-characters", self.roster]
        return captured(lambda: import_snapshot.main(argv)), self.db_rows()

    def blizzard_pull(self, mode):
        m = load_bp()
        m.BASE = self.tmp
        argv = ["blizzard_pull.py", "--date", "2026-11-23", "--tracked-characters", self.roster]
        if mode == "no-db":
            argv += ["--no-db", "arbrook-testchar"]
        else:
            m.DB = self.db
        with mock.patch.object(m, "_token") as token, mock.patch.object(sys, "argv", argv):
            got = captured(m.main)
        token.assert_not_called()
        return got, self.db_rows()

    def inventory(self, mode):
        argv = ["--date", "2026-12-01", "--input", os.path.join(self.tmp, "in"), "--tracked-characters", self.roster,
                "--out", self.out, *(["--no-db"] if mode == "no-db" else ["--db", self.db])]
        return captured(lambda: inventory.main(argv)), (os.path.exists(self.out), self.db_rows())

    def raid_readiness(self, mode):
        argv = ["--date", "2026-12-01", "--history", os.path.join(self.tmp, "hist"), "--tracked-characters", self.roster,
                "--out", self.out, "--no-inventory", *(["--no-db"] if mode == "no-db" else ["--db", self.db])]
        return captured(lambda: raid_readiness.main(argv)), (os.path.exists(self.out), self.db_rows())

    def names_lint_regenerate(self, mode):
        cfg = os.path.join(self.tmp, "config")
        os.makedirs(cfg)
        shutil.copy(self.roster, os.path.join(cfg, "tracked_characters.local.json"))
        with open(os.path.join(cfg, "guild.local.json"), "w", encoding="utf-8") as fh:
            json.dump({"slug": "zguild"}, fh)
        deny = os.path.join(cfg, "names_denylist.json")
        shutil.copy(nl.DENYLIST, deny)
        with open(deny, "rb") as fh:
            before = fh.read()
        got = captured(lambda: nl.regenerate(cfg, None))
        with open(deny, "rb") as fh:
            return got, fh.read() == before


CALLERS = (("seed", ("empty-db",), MISSING), ("import_snapshot", ("empty-db",), MISSING),
           ("blizzard_pull", ("no-db", "empty-db"), MISSING), ("inventory", ("no-db", "empty-db"), MISSING),
           ("raid_readiness", ("no-db", "empty-db"), MISSING), ("names_lint_regenerate", ("regenerate",), "no usable owner"))


class OwnerChokepoint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.with_owner = write_roster(self.tmp, "with.json", OWNER)
        self.no_owner = write_roster(self.tmp, "without.json", None)

    def test_every_entry_point_fails_closed_first_in_every_mode(self):
        for name, modes, text in CALLERS:
            for mode in modes:
                with self.subTest(caller=name, mode=mode):
                    tmp = tempfile.mkdtemp(dir=self.tmp)
                    (outcome, said), wrote = getattr(Callers(tmp, self.no_owner), name)(mode)
                    self.assertIn(text, f"{outcome} {said}")
                    self.assertNotIn(outcome, (0, None))
                    self.assertIn(wrote, (0, (False, 0), True))  # no row, no output, denylist untouched

    def test_seed_and_filters_use_the_roster_path_of_the_call(self):
        names = tracked_items.load_characters(self.with_owner)
        con = fresh_db(":memory:")
        self.assertEqual(len(roster.seed(con, names, roster_path=self.with_owner)), len(names))
        self.assertEqual({o for (o,) in con.execute("SELECT owner FROM characters")}, {OWNER})
        db = os.path.join(self.tmp, "w.db")
        with contextlib.closing(fresh_db(db)) as disk:
            roster.seed(disk, names, roster_path=self.with_owner)
            disk.commit()
        doc = {"characters": [{"name": names[0][0], "surname": names[0][1]}], "warnings": []}
        self.assertEqual(inventory.owned_rows(doc, self.with_owner, db), [])
        self.assertEqual(raid_readiness.db_observations(db, "2026-12-01", [], True, self.with_owner)[0], [])


# The pin: the owner is never a parameter (only the roster path travels); every writer of characters and caller of the
# loader is listed. A new site fails here until it joins the list (and CALLERS above).
OWNER_PARAMS = {"addon_checks.py:_owner_problems", "addon_checks.py:build_check", "addon_checks.py:owner_key",  # addon owner dicts
                "blizzard_pull.py:build_journey_row", "blizzard_pull.py:ensure_char", "names_lint.py:denylist_words"}  # row copy, sentinel, pure
WRITERS = {"scripts/blizzard_pull.py", "scripts/write_snapshots.py", "waypoint/roster.py"}
LOADER_CALLERS = {"scripts/blizzard_pull.py", "scripts/export_companion.py", "scripts/write_snapshots.py", "tests/names_lint.py",
                  "waypoint/gear_upgrades.py", "waypoint/import_snapshot.py", "waypoint/inventory.py", "waypoint/lockouts.py",
                  "waypoint/raid_readiness.py", "waypoint/roster.py"}


def scan_sources():
    params, writers, callers, seeds = set(), set(), set(), []
    for rel in sorted([f for d in ("waypoint", "scripts") for f in glob.glob(os.path.join(ROOT, d, "*.py"))] + [nl.__file__]):
        with open(rel, encoding="utf-8") as fh:
            src = fh.read()
        short = os.path.relpath(rel, ROOT).replace(os.sep, "/")
        if re.search(r"(INSERT\s+(OR\s+\w+\s+)?INTO\s+characters|UPDATE\s+characters)", src, re.I):
            writers.add(short)
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.FunctionDef):
                a = node.args
                if "owner" in [x.arg for x in a.posonlyargs + a.args + a.kwonlyargs]:
                    params.add(os.path.basename(rel) + ":" + node.name)
            elif isinstance(node, ast.Call):
                fn = node.func
                name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)
                if name == "load_owner":
                    callers.add(short)
                if name == "seed" and isinstance(fn, ast.Attribute) and getattr(fn.value, "id", None) in ("roster", "roster_seed"):
                    seeds.append((short, [k.arg for k in node.keywords]))
    return params, writers, callers, seeds


class OwnerPin(unittest.TestCase):
    def test_no_function_takes_the_owner_and_every_site_is_pinned(self):
        params, writers, callers, seeds = scan_sources()
        self.assertEqual(params, OWNER_PARAMS)
        self.assertEqual(writers, WRITERS)
        self.assertEqual(callers, LOADER_CALLERS)
        self.assertTrue(seeds and all("roster_path" in kw for _, kw in seeds), seeds)

# Default-roster readers: the loader call is the first statement (a docstring may precede it), so no input check,
# argument parse, warning or output can come before a missing-owner error.
FIRST = (("waypoint/lockouts.py", "probe_raw"), ("waypoint/gear_upgrades.py", "main"),
         ("scripts/export_companion.py", "build"), ("scripts/export_companion.py", "main"))


class FirstStatementPin(unittest.TestCase):
    def test_each_listed_function_starts_with_load_owner(self):
        for rel, name in FIRST:
            with self.subTest(function=rel + ":" + name):
                with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                    fn = next(n for n in ast.parse(fh.read()).body if isinstance(n, ast.FunctionDef) and n.name == name)
                body = [s for i, s in enumerate(fn.body) if not (i == 0 and isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
                first = body[0]
                call = getattr(first, "value", None)
                target = call.func if isinstance(call, ast.Call) else None
                if (rel, name) == ("scripts/export_companion.py", "main"):  # Lead ask-2r5jn4: only the CLI path pre-check may precede
                    self.assertEqual(getattr(target, "id", None), "_precheck_cli_paths")
                    body = body[1:]
                    call = getattr(body[0], "value", None)
                    target = call.func if isinstance(call, ast.Call) else None
                if (rel, name) == ("waypoint/lockouts.py", "probe_raw"):  # Lead ask-yo6sx6: only the --raw path-deny guard may precede
                    self.assertEqual(getattr(target, "attr", None), "check_path")
                    body = body[1:]
                    call = getattr(body[0], "value", None)
                    target = call.func if isinstance(call, ast.Call) else None
                self.assertEqual(getattr(target, "attr", getattr(target, "id", None)), "load_owner")
                if rel == "scripts/export_companion.py":  # LED-62: the explicit roster path travels to the loader
                    self.assertEqual(len(call.args), 1, name)
                    self.assertEqual(call.keywords, [])
                    if name == "build":  # the path check wraps the parameter; it loads nothing
                        arg = call.args[0]
                        if isinstance(arg, ast.Call):
                            self.assertEqual(getattr(arg.func, "id", None), "_checked_roster")
                            arg = arg.args[0]
                        self.assertEqual(getattr(arg, "id", None), "roster_path")
                else:
                    self.assertEqual(call.args + call.keywords, [])

