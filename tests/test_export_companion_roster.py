"""export_companion reads the owner from the roster path it is given (LED-62). Placeholder names only."""
import ast, contextlib, glob, importlib.util, io, json, os, sqlite3, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import test_tracked_characters_hygiene as hyg  # noqa: E402
from waypoint import daily_snapshot, tracked_items  # noqa: E402

setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the default roster's owner

DEFAULT_OWNER = "Testowner"   # owner of the pinned fixture roster
OTHER_OWNER = "Zotherowner"   # owner of the explicit roster
LOCK = json.dumps({'writer': 'waypoint.lockouts', 'reason': 'no_kills_recorded', 'lockouts': [], 'source': 'savedvariables'})


def load(name):
    spec = importlib.util.spec_from_file_location(name + '_roster_test', os.path.join(ROOT, 'scripts', name + '.py'))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def roster(folder, name, owner):
    with open(tracked_items.CHARACTERS_DEFAULT_PATH, encoding="utf-8") as fh:
        doc = {k: v for k, v in json.load(fh).items() if k != "owner"} | ({"owner": owner} if owner else {})
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    return path


def make_db(path):
    """Two owned characters (one per owner) and a guildmate who shares a profession with both."""
    con = sqlite3.connect(path)
    with open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8") as fh:
        con.executescript(fh.read())
    rows = [('Arbrook', 'Rosandale', DEFAULT_OWNER), ('Zalt', 'Otherly', OTHER_OWNER), ('Testg', 'Guildmate', 'guildmate')]
    for i, (n, s, o) in enumerate(rows, 1):
        con.execute("INSERT INTO characters(name,surname,region,owner,class) VALUES(?,?,'us',?, 'Shaman')", (n, s, o))
        con.execute("INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,professions_json) VALUES(?,?,?,?,?,?)",
                    (i, '2026-11-23 03:00:00', 'blizzard-api', 47, 40, '[{"name":"Leatherworking","kind":"primaries","skill":100,"max":225}]'))
        if o != 'guildmate':
            con.execute("INSERT INTO weekly_status(character_id,reset_week,item,status,detail,recorded_at) "
                        "VALUES(?,'2026-11-17','raid_lockouts','no_lockout',?,'2026-11-22 12:00:00')", (i, LOCK))
    con.commit(); con.close()


def run(fn, *a, **kw):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = fn(*a, **kw)
        except SystemExit as exc:
            code = exc.code
        except (tracked_items.TrackedConfigError, daily_snapshot.InputRefused) as exc:
            code = f"raised: {type(exc).__name__}: {exc}"
    return code, out.getvalue() + err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(__import__('shutil').rmtree, self.d)
        self.db = os.path.join(self.d, 'waypoint.db')
        make_db(self.db)
        self.other = roster(self.d, "other.json", OTHER_OWNER)
        self.ownerless = roster(self.d, "ownerless.json", None)
        self.refused = os.path.join(self.d, "token-dir", "roster.json")  # never opened: the path part is refused
        self.latest = os.path.join(self.d, 'companion', 'latest.json')

    def seed_latest(self):
        os.makedirs(os.path.dirname(self.latest), exist_ok=True)
        with open(self.latest, "w", encoding="utf-8") as fh:
            fh.write('{"seed": true}\n')
        return hyg.read(self.latest)

    def owners_in(self, data):
        lock = sorted(c['character_id'] for c in data['weekly_items']['lockouts']['characters'])
        syn = sorted(s for g in data['guildmate_synergy'] for p in g['shared_professions'] for s in p['owner_slugs'])
        return lock, syn


class ExplicitRoster(Base):
    def test_build_with_an_explicit_roster_keeps_that_owners_rows(self):
        m = load('export_companion')
        con = sqlite3.connect(self.db)
        try:
            data = m.build(con, roster_path=self.other)
            default = m.build(con)
        finally:
            con.close()
        self.assertEqual(self.owners_in(default), ([1], ['arbrook-rosandale']))
        self.assertEqual(self.owners_in(data), ([2], ['zalt-otherly']))

    def test_export_from_db_with_an_explicit_roster_keeps_that_owners_rows(self):
        m = load('export_companion')
        con = sqlite3.connect(self.db)
        try:
            _, data = m.export_from_db(con, self.latest, roster_path=self.other)
        finally:
            con.close()
        self.assertEqual(self.owners_in(data), ([2], ['zalt-otherly']))

    def test_main_with_an_explicit_roster_keeps_that_owners_rows(self):
        m = load('export_companion')
        code, said = run(m.main, ['--db', self.db, '--out', self.latest, '--tracked-characters', self.other])
        self.assertIn(code, (0, None), said)
        with open(self.latest, encoding="utf-8") as fh:
            self.assertEqual(self.owners_in(json.load(fh)), ([2], ['zalt-otherly']))

    def test_main_loads_the_explicit_owner_before_the_default_one(self):
        # The default roster has no owner; the explicit one does, so the export succeeds.
        hyg.ownerless_roster(self)
        m = load('export_companion')
        code, said = run(m.main, ['--db', self.db, '--out', self.latest, '--tracked-characters=' + self.other])
        self.assertIn(code, (0, None), said)
        self.assertTrue(os.path.exists(self.latest))


class FailsLoud(Base):
    def direct_cases(self):
        return (("ownerless", self.ownerless, tracked_items.OWNER_MISSING), ("refused", self.refused, "refusing"))

    def test_export_from_db_fails_loud_and_leaves_latest_untouched(self):
        m = load('export_companion')
        for label, path, text in self.direct_cases():
            with self.subTest(roster=label):
                before = self.seed_latest()
                con = sqlite3.connect(self.db)
                try:
                    code, said = run(m.export_from_db, con, self.latest, roster_path=path)
                finally:
                    con.close()
                self.assertNotIn(code, (0, None), said)
                self.assertIn(text, str(code) + said)
                self.assertEqual(hyg.read(self.latest), before)

    def test_main_fails_loud_and_leaves_latest_untouched(self):
        m = load('export_companion')
        for label, path, text in self.direct_cases():
            with self.subTest(roster=label):
                before = self.seed_latest()
                code, said = run(m.main, ['--db', self.db, '--out', self.latest, '--tracked-characters', path])
                self.assertNotIn(code, (0, None), said)
                self.assertIn(text, str(code) + said)
                self.assertEqual(hyg.read(self.latest), before)

    def test_build_with_an_ownerless_explicit_roster_raises(self):
        m = load('export_companion')
        con = sqlite3.connect(self.db)
        try:
            with self.assertRaises(tracked_items.TrackedConfigError):
                m.build(con, roster_path=self.ownerless)
        finally:
            con.close()


class BlizzardPullExport(Base):
    """The export after a pull uses the pull's roster; a roster error there is not swallowed (Lead ruling)."""

    def pull(self, roster_path, export_error=None):
        m = load('blizzard_pull')
        m.BASE, m.DB = self.d, self.db
        argv = ['blizzard_pull.py', '--date', '2026-11-23'] + (['--tracked-characters', roster_path] if roster_path else [])
        real = m._export_companion

        def failing(con, *a, **kw):
            real(con, *a, **kw)
            raise export_error

        patches = [mock.patch.object(m, '_token'), mock.patch.object(sys, 'argv', argv),
                   mock.patch.dict(os.environ, {'WAYPOINT_GUILD_SLUG': 'example-guild'}),
                   mock.patch.object(m, 'get', side_effect=lambda *a, **k: (404, None, None))]
        if export_error is not None:
            patches.append(mock.patch.object(m, '_export_companion', side_effect=failing))
        with contextlib.ExitStack() as st:
            for p in patches:
                st.enter_context(p)
            return run(m.main)

    def test_pull_with_an_explicit_roster_exports_that_owners_rows(self):
        code, said = self.pull(self.other)
        self.assertIn(code, (0, None), said)
        with open(self.latest, encoding="utf-8") as fh:
            self.assertEqual(self.owners_in(json.load(fh)), ([2], ['zalt-otherly']))

    def test_roster_errors_during_the_export_exit_non_zero_and_leave_latest_untouched(self):
        for err in (tracked_items.TrackedConfigError(tracked_items.OWNER_MISSING),
                    daily_snapshot.InputRefused("refusing --tracked-characters: test")):
            with self.subTest(error=type(err).__name__):
                before = self.seed_latest()
                code, said = self.pull(self.other, export_error=err)
                self.assertNotIn(code, (0, None), said)
                self.assertNotIn('companion export skipped', said)
                self.assertEqual(hyg.read(self.latest), before)
                con = sqlite3.connect(self.db)  # the pull itself was committed before the export
                try:
                    self.assertGreater(con.execute("SELECT COUNT(*) FROM snapshots WHERE source='blizzard-api'").fetchone()[0], 0)
                finally:
                    con.close()

    def test_other_export_errors_are_still_skipped(self):
        code, said = self.pull(self.other, export_error=RuntimeError("x"))
        self.assertIn(code, (0, None), said)
        self.assertIn('companion export skipped: RuntimeError', said)


class Pins(unittest.TestCase):
    def test_first_statement_loads_the_roster_path_owner(self):
        with open(os.path.join(ROOT, "scripts", "export_companion.py"), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        for name in ("build", "main"):
            fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
            body = [s for i, s in enumerate(fn.body) if not (i == 0 and isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
            call = getattr(body[0], "value", None)
            self.assertIsInstance(call, ast.Call, name)
            self.assertEqual(getattr(call.func, "attr", None), "load_owner", name)
            if name == "build":
                self.assertEqual([getattr(a, "id", None) for a in call.args], ["roster_path"])
            else:  # main resolves the path from argv first, without argparse output
                self.assertEqual(len(call.args), 1, name)
                self.assertIsInstance(call.args[0], ast.Call, name)

    def test_non_test_export_calls_pass_the_roster_path(self):
        calls = []
        for rel in sorted(f for d in ("waypoint", "scripts") for f in glob.glob(os.path.join(ROOT, d, "*.py"))):
            if os.path.basename(rel) == "export_companion.py":
                continue
            with open(rel, encoding="utf-8") as fh:
                for node in ast.walk(ast.parse(fh.read())):
                    if isinstance(node, ast.Call):
                        fn = node.func
                        if (fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", None)) in ("export_from_db", "_export_companion"):
                            kw = [k.arg for k in node.keywords]
                            calls.append((os.path.relpath(rel, ROOT), fn.attr if isinstance(fn, ast.Attribute) else fn.id,
                                          "roster_path" in kw or len(node.args) >= (3 if getattr(fn, "attr", "") == "export_from_db" else 2)))
        self.assertTrue(calls, "no export call found")
        self.assertTrue(all(ok for *_, ok in calls), calls)


if __name__ == '__main__':
    unittest.main()
