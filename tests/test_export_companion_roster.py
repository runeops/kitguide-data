"""export_companion reads the owner from the roster path it is given (LED-62). Placeholder names only."""
import ast, contextlib, datetime, glob, importlib.util, io, json, os, re, shutil, sqlite3, sys, tempfile, unittest
from unittest import mock
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import test_tracked_characters_hygiene as hyg  # noqa: E402
from waypoint import daily_snapshot, tracked_items  # noqa: E402

setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # the default roster's owner
DEFAULT_OWNER, OTHER_OWNER = "Testowner", "Zotherowner"  # pinned fixture roster owner; explicit roster owner
LOCK = json.dumps({'writer': 'waypoint.lockouts', 'reason': 'no_kills_recorded', 'lockouts': [], 'source': 'savedvariables'})
BY_DEFAULT, BY_OTHER = ([1], ['arbrook-rosandale']), ([2], ['zalt-otherly'])  # lockout character ids, synergy owner slugs


def load(name):
    spec = importlib.util.spec_from_file_location(name + '_roster_test', os.path.join(ROOT, 'scripts', name + '.py'))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def roster(folder, name, owner):
    with open(tracked_items.CHARACTERS_DEFAULT_PATH, encoding="utf-8") as fh:
        doc = {k: v for k, v in json.load(fh).items() if k != "owner"} | ({"owner": owner} if owner else {})
    with open(os.path.join(folder, name), "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    return os.path.join(folder, name)


def run(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            code = fn(*a, **kw)
        except SystemExit as exc:
            code = exc.code
        except (tracked_items.TrackedConfigError, daily_snapshot.InputRefused) as exc:
            code = f"raised: {type(exc).__name__}: {exc}"
    return code, buf.getvalue()


def owners_in(data):
    lock = sorted(c['character_id'] for c in data['weekly_items']['lockouts']['characters'])
    return lock, sorted(s for g in data['guildmate_synergy'] for p in g['shared_professions'] for s in p['owner_slugs'])


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d)
        self.db, self.latest = os.path.join(self.d, 'waypoint.db'), os.path.join(self.d, 'companion', 'latest.json')
        con = sqlite3.connect(self.db)
        with open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8") as fh:
            con.executescript(fh.read())
        # 3 days old in CT, the pull's 30-day condense clock: inside the window on any run date
        taken = (datetime.datetime.now(ZoneInfo('America/Chicago')) - datetime.timedelta(days=3)).strftime('%Y-%m-%d %H:%M:%S')
        for i, (n, s, o) in enumerate([('Arbrook', 'Rosandale', DEFAULT_OWNER), ('Zalt', 'Otherly', OTHER_OWNER),
                                       ('Testg', 'Guildmate', 'guildmate')], 1):
            con.execute("INSERT INTO characters(name,surname,region,owner,class) VALUES(?,?,'us',?,'Shaman')", (n, s, o))
            con.execute("INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,professions_json) VALUES(?,?,?,?,?,?)",
                        (i, taken, 'blizzard-api', 47, 40,
                         '[{"name":"Leatherworking","kind":"primaries","skill":100,"max":225}]'))
            if o != 'guildmate':
                con.execute("INSERT INTO weekly_status(character_id,reset_week,item,status,detail,recorded_at) "
                            "VALUES(?,'2026-11-17','raid_lockouts','no_lockout',?,'2026-11-22 12:00:00')", (i, LOCK))
        con.commit(); con.close()
        self.other, self.ownerless = roster(self.d, "other.json", OTHER_OWNER), roster(self.d, "ownerless.json", None)
        self.refused = os.path.join(self.d, "token-dir", "roster.json")  # never opened: the path part is refused
        self.bad = (("ownerless", self.ownerless, tracked_items.OWNER_MISSING), ("refused", self.refused, "refusing"))

    def connect(self):
        con = sqlite3.connect(self.db); con.row_factory = sqlite3.Row  # build() reads rows by column name
        self.addCleanup(con.close)
        return con

    def seed_latest(self):
        os.makedirs(os.path.dirname(self.latest), exist_ok=True)
        with open(self.latest, "w", encoding="utf-8") as fh:
            fh.write('{"seed": true}\n')
        return hyg.read(self.latest)

    def exported(self):
        with open(self.latest, encoding="utf-8") as fh:
            return owners_in(json.load(fh))


class ExplicitRoster(Base):
    def test_build_and_export_from_db_keep_the_explicit_owners_rows(self):
        m, con = load('export_companion'), self.connect()
        self.assertEqual(owners_in(m.build(con)), BY_DEFAULT)
        self.assertEqual(owners_in(m.build(con, roster_path=self.other)), BY_OTHER)
        self.assertEqual(owners_in(m.export_from_db(con, self.latest, roster_path=self.other)[1]), BY_OTHER)

    def test_main_keeps_the_explicit_owners_rows_even_if_the_default_roster_has_no_owner(self):
        m = load('export_companion')
        for flag in ('--tracked-characters', '--tracked-characters='):
            with self.subTest(flag=flag):
                argv = ['--db', self.db, '--out', self.latest] + ([flag, self.other] if flag[-1] != '=' else [flag + self.other])
                code, said = run(m.main, argv)
                self.assertIn(code, (0, None), said)
                self.assertEqual(self.exported(), BY_OTHER)
        hyg.ownerless_roster(self)
        code, said = run(m.main, ['--db', self.db, '--out', self.latest, '--tracked-characters', self.other])
        self.assertIn(code, (0, None), said)


class FailsLoud(Base):
    def test_ownerless_or_refused_explicit_roster_fails_loud_and_leaves_latest_untouched(self):
        m = load('export_companion')
        with self.assertRaises(tracked_items.TrackedConfigError):
            m.build(self.connect(), roster_path=self.ownerless)
        before = self.seed_latest()  # Low 1: the refused path directly on build
        with self.assertRaises(daily_snapshot.InputRefused):
            m.build(self.connect(), roster_path=self.refused)
        self.assertEqual(hyg.read(self.latest), before)
        for label, path, text in self.bad:
            for how in ("export_from_db", "main"):
                with self.subTest(roster=label, how=how):
                    before = self.seed_latest()
                    if how == "main":
                        code, said = run(m.main, ['--db', self.db, '--out', self.latest, '--tracked-characters', path])
                    else:
                        code, said = run(m.export_from_db, self.connect(), self.latest, roster_path=path)
                    self.assertNotIn(code, (0, None), said)
                    self.assertIn(text, str(code) + said)
                    self.assertEqual(hyg.read(self.latest), before)

    def test_main_rejects_an_abbreviated_roster_flag(self):  # Medium: never silently the default owner
        m = load('export_companion')
        for tail in (['--tracked-char', self.other], ['--tracked-c=' + self.other]):
            with self.subTest(flag=tail[0]):
                before = self.seed_latest()
                code, said = run(m.main, ['--db', self.db, '--out', self.latest] + tail)
                self.assertEqual(code, 2, said)
                self.assertIn('unrecognized arguments', said)
                self.assertEqual(hyg.read(self.latest), before)


class BlizzardPullExport(Base):
    """The export after a pull uses the pull's roster; a roster error there is not swallowed (Lead ruling)."""

    def pull(self, roster_path, export_error=None):
        m = load('blizzard_pull')
        m.BASE, m.DB = self.d, self.db
        argv = ['blizzard_pull.py', '--date', '2026-11-23', '--tracked-characters', roster_path]
        stack = contextlib.ExitStack()
        def fake_get(path, *a, **k):  # the explicit roster's own character answers, so this pull writes a row
            if path == '/profile/wow/character/testa-banker':
                return 200, {'id': 8, 'name': 'Testa', 'surname': 'Banker', 'level': 52,
                             'equipped_item_level': 41, 'last_login_timestamp': 1763884800000}, None
            return 404, None, None
        for p in (mock.patch.object(m, '_token'), mock.patch.object(sys, 'argv', argv),
                  mock.patch.dict(os.environ, {'WAYPOINT_GUILD_SLUG': 'example-guild'}),
                  mock.patch.object(m, 'get', side_effect=fake_get)):
            stack.enter_context(p)
        if export_error is not None:  # the roster error happens before the export writes
            stack.enter_context(mock.patch.object(m, '_export_companion', side_effect=export_error))
        with stack:
            return run(m.main)

    def test_pull_with_an_explicit_roster_exports_that_owners_rows(self):
        code, said = self.pull(self.other)
        self.assertIn(code, (0, None), said)
        self.assertEqual(self.exported(), BY_OTHER)

    def test_roster_errors_during_the_export_exit_non_zero_and_leave_latest_untouched(self):
        for err in (tracked_items.TrackedConfigError(tracked_items.OWNER_MISSING),
                    daily_snapshot.InputRefused("refusing --tracked-characters: test")):
            with self.subTest(error=type(err).__name__):
                before, rows = self.seed_latest(), self.pulled_rows()
                code, said = self.pull(self.other, export_error=err)
                self.assertNotIn(code, (0, None), said)
                self.assertNotIn('companion export skipped', said)
                self.assertEqual(hyg.read(self.latest), before)
                self.assertEqual(self.pulled_rows(), rows + 1)  # Low 2: this pull's own row (level 52) was committed before the export

    def pulled_rows(self):
        return self.connect().execute("SELECT COUNT(*) FROM snapshots WHERE character_id=4 AND level=52 AND source='blizzard-api'").fetchone()[0]

    def test_other_export_errors_are_still_skipped(self):
        code, said = self.pull(self.other, export_error=RuntimeError("x"))
        self.assertIn(code, (0, None), said)
        self.assertIn('companion export skipped: RuntimeError', said)


class SeededRowsInWindow(Base):
    """The seeded rows sit inside the pull's real-clock 30-day condense, so the tests above do not rot."""

    def test_seeded_snapshots_survive_condense_today_and_condense_after_the_window(self):
        m, con = load('blizzard_pull'), sqlite3.connect(self.db)
        self.addCleanup(con.close)
        q = "SELECT taken_at, is_summary, professions_json IS NULL FROM snapshots WHERE source='blizzard-api'"
        m.condense_old(con)  # the real clock, as the pull's cleanup uses it
        rows = con.execute(q).fetchall()
        self.assertEqual([r[1:] for r in rows], [(0, 0)] * 3)
        self.assertTrue(all(re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}', r[0]) for r in rows), rows)
        m.condense_old(con, now=datetime.datetime.now(m.CT) + datetime.timedelta(days=31))  # the rule still bites
        self.assertEqual([r[1:] for r in con.execute(q)], [(1, 1)] * 3)


class ExportCallPin(unittest.TestCase):
    def test_non_test_export_calls_pass_the_roster_path(self):
        calls = []
        for rel in sorted(f for d in ("waypoint", "scripts") for f in glob.glob(os.path.join(ROOT, d, "*.py"))):
            with open(rel, encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "export_from_db":
                    calls.append((os.path.relpath(rel, ROOT), "roster_path" in [k.arg for k in node.keywords] or len(node.args) >= 3))
        self.assertTrue(calls, "no export call found")
        self.assertTrue(all(ok for _, ok in calls), calls)
