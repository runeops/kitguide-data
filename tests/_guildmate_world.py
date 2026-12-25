"""Shared fixture for the guildmate public-data slices (LED-41 S1b-S2; KITGUIDE section 3 hard rule 5): a temp base
with a seeded DB, a fake API, a dirty old raw world, the end-state shape scan (files part), the unknown-sink detector and
the write-site census of scripts/blizzard_pull.py. Synthetic names only; no network, no secrets."""
import ast, collections, contextlib, datetime, gc, importlib.util, io, json, os, re, sqlite3, stat, sys, tempfile
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from waypoint import guildmate_fields as gf  # noqa: E402
SCRIPT = os.path.join(ROOT, 'scripts', 'blizzard_pull.py')
OWNER_SLUG, KNOWN_GM, UNKNOWN_GMS = 'arbrook-rosandale', 'testg-guildmate', ('unknowna-guildmate', 'unknownb-guildmate')
GM_SLUGS = (KNOWN_GM,) + UNKNOWN_GMS
RESERVED, KEEP = ('_guild', '_static'), ('profile.json', 'professions.json', 'attunement.json')
DIRTY_PROFILE = {'id': 9, 'name': 'Testg', 'surname': 'Guildmate', 'level': 50, 'last_login_timestamp': 1763884800000,
                 'average_item_level': 'high', 'character_class': {'name': 'Warrior', 'id': 1, 'key': {'href': 'x'}},
                 'equipment': {'items': [{'id': 1}]}, '_links': {'self': {'href': 'x/testg-guildmate'}}}
DIRTY_PROFESSIONS = {'primaries': [{'profession': {'name': 'Mining', 'id': '186'}, 'skill_points': 10, 'max_skill_points': 75,
                                    'known_recipes': [{'id': 1, 'name': 'R', 'junk': [1]}, None], 'junk': {'a': 1}}],
                     'secondaries': None, 'character': {'name': 'Testg'}}
DIRTY_ATTUNEMENT = {'quests': [{'id': 4182, 'name': 'Q', 'extra': {'n': 1}}, None, 'x'], 'total': 3}
DIRTY_ENTRY = {'id': 9, 'name': 'Testg', 'level': 50, 'class': 'Warrior', 'owner': 'guildmate', 'gear': [{'slot': 'Head'}],
               'legacy_completed': [{'id': 61001}], 'statuses': {'profile': 200, 'equipment': 200}, 'ilvl': 'x'}
OWNER_ENTRY = {'id': 7, 'name': 'Arbrook', 'level': 47, 'owner': 'Testowner', 'gear': [{'slot': 'Head', 'ilvl': 40}],
               'stats': {'a | b': '1 (x)'}, 'legacy_completed': [{'id': 61001, 'name': 'L\u00e9', 'at': None}]}
CENSUS = {  # write-capable calls in scripts/blizzard_pull.py -> enclosing functions; a new write site fails until updated
    'json.dump': ['_write_json'], 'os.fdopen': ['_write_json'], '.write': ['_write_json', 'wrapped'],
    'guarded_fs.mkstemp': ['_write_json'], 'guarded_fs.replace': ['_write_json'],
    'guarded_fs.open:read': ['_strip_guildmate_file', 'guild_slug', 'prune_gear_reports', 'strip_guildmate_raw'],
    'guarded_fs.makedirs': ['main', 'save', 'write_journey_files'], 'guarded_fs.sqlite_connect': ['main', 'main'],
    'json.dumps': ['_j', 'build_journey_row', 'build_journey_row', 'main', 'main', 'upsert_journey_summaries']}
_MODULES, _METHODS = ('os', 'guarded_fs', 'json', 'shutil', 'io', 'tempfile'), ('write', 'writelines', 'write_text', 'write_bytes')
_CALLS = ('dump', 'dumps', 'fdopen', 'mkstemp', 'replace', 'rename', 'open', 'os_open', 'makedirs', 'mkdir',
          'sqlite_connect', 'copy', 'copyfile', 'move', 'symlink', 'link') + _METHODS


def load_bp():
    spec = importlib.util.spec_from_file_location('bp_world', SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.LEGACY_TABLE = {'points': {61001: 1}, 'zero_point_ids': frozenset()}
    return m


class World:
    """One test's temp base: m.BASE and m.DB point into it; the DB has OWNER's row and one known guildmate row."""
    def __init__(self, test, m=None):
        tmp = tempfile.TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        test.addCleanup(gc.collect)  # Windows: an unclosed sqlite handle blocks the temp cleanup
        self.m = m or load_bp()
        self.tmp = os.path.realpath(tmp.name)
        self.base = os.path.join(self.tmp, 'base')
        self.m.BASE, self.m.DB = self.base, os.path.join(self.base, 'waypoint.db')
        os.makedirs(self.base)
        self.con = sqlite3.connect(self.m.DB)
        test.addCleanup(self.con.close)
        with open(os.path.join(ROOT, 'db', 'schema.sql'), encoding='utf-8') as fh:
            self.con.executescript(fh.read())
        for first, last, owner in (('Arbrook', 'Rosandale', 'Testowner'), ('Testg', 'Guildmate', 'guildmate')):
            self.con.execute("INSERT INTO characters(name,surname,region,owner) VALUES(?,?,'us',?)", (first, last, owner))
        self.m.ensure_schema(self.con)
        self.con.commit()
        self.today = datetime.datetime.now(self.m.CT).date()  # relative dates: never aged out by the 30-day rule

    def day(self, back):
        return (self.today - datetime.timedelta(days=back)).isoformat()

    def raw(self, back, *parts):
        return os.path.join(self.base, 'raw', 'blizzard-api', self.day(back), *parts)

    def write(self, path, doc):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as fh:
            fh.write(doc if isinstance(doc, bytes) else (doc if isinstance(doc, str) else json.dumps(doc)).encode())
        return path

    def run_main(self, argv):
        with mock.patch.object(self.m, '_token'), mock.patch.object(self.m, 'get', side_effect=fake_get), \
                mock.patch.object(sys, 'argv', ['blizzard_pull.py'] + argv), \
                mock.patch.dict(os.environ, {'WAYPOINT_GUILD_SLUG': ''}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                return self.m.main()
            except SystemExit as e:
                return e.code


def fake_get(path, ns, **params):
    if path == '/data/wow/achievement-category/index':
        return 200, {'root_categories': []}, None
    if path == '/profile/wow/character/' + OWNER_SLUG:
        return 200, {'id': 7, 'name': 'Arbrook', 'surname': 'Rosandale', 'level': 47}, None
    slug, _, doc = path[len('/profile/wow/character/'):].partition('/')
    body = {'': DIRTY_PROFILE, 'professions': DIRTY_PROFESSIONS, 'quests/completed': DIRTY_ATTUNEMENT}
    return (200, body[doc], None) if slug in GM_SLUGS and doc in body else (404, None, None)


def seed_dirty(w, back):
    """An old dated folder: dirty, unreadable, non-object and extra guildmate files; OWNER, _guild and _static data; a summary."""
    for fn, doc in (('profile', DIRTY_PROFILE), ('professions', DIRTY_PROFESSIONS), ('attunement', DIRTY_ATTUNEMENT),
                    ('equipment', {'items': [1]})):
        w.write(w.raw(back, KNOWN_GM, fn + '.json'), doc)
        w.write(w.raw(back, OWNER_SLUG, fn + '.json'), {k: v for k, v in doc.items() if k != '_links'})
    w.write(w.raw(back, UNKNOWN_GMS[0], 'profile.json'), b'\xff{not json')
    w.write(w.raw(back, UNKNOWN_GMS[0], 'professions.json'), [1, 2])
    w.write(w.raw(back, UNKNOWN_GMS[0], 'attunement.json'), DIRTY_ATTUNEMENT)
    w.write(w.raw(back, '_guild', 'roster.json'), {'members': [{'character': {'slug': KNOWN_GM}}]})
    w.write(w.raw(back, '_static', 'achievement-category-index.json'), {'root_categories': []})
    chars = {KNOWN_GM: DIRTY_ENTRY, UNKNOWN_GMS[0]: {'status': 404, 'owner': 'guildmate', 'why': 'not found', 'x': [1]},
             UNKNOWN_GMS[1]: 5, OWNER_SLUG: OWNER_ENTRY}
    return w.write(w.raw(back, 'summary.json'), {'pulled_at_ct': 'x', 'guild': {'members': []}, 'characters': chars})


def snapshot(top):
    """{path: lstat view} under top; links are recorded, never followed."""
    out = {}
    for dirpath, dirs, files in os.walk(top):
        for p in (os.path.join(dirpath, n) for n in dirs + files):
            st = os.lstat(p)
            with open(p, 'rb') if stat.S_ISREG(st.st_mode) else contextlib.nullcontext() as fh:
                out[p] = (stat.S_IFMT(st.st_mode), os.readlink(p) if os.path.islink(p) else None,
                          fh.read() if fh else None, st.st_ino, st.st_mtime_ns)
    return out


def _load(path):
    try:
        with open(path, encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError, RecursionError):
        return None


def scan_files(base, owners):
    """End-state scan, files part: (problems, walked). Walks every non-reserved, non-OWNER folder of each dated folder
    (closed rule): only kept regular files that pass their raw shape; each guildmate summary entry passes its shape."""
    problems, walked, root = [], [], os.path.join(base, 'raw', 'blizzard-api')
    for date in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        dd = os.path.join(root, date)
        if os.path.islink(dd) or not os.path.isdir(dd):
            continue
        for name in sorted(os.listdir(dd)):
            p = os.path.join(dd, name)
            if name in RESERVED or name.lower() in owners or not os.path.isdir(p):
                continue
            walked.append(f'{date}/{name}')
            for fn in [] if os.path.islink(p) else sorted(os.listdir(p)):
                body = _load(os.path.join(p, fn)) if fn in KEEP else None
                if os.path.islink(os.path.join(p, fn)) or not isinstance(body, dict) or gf.project(body, 'raw ' + fn[:-5]) != body:
                    problems.append(f'{date}/{name}/{fn}')
            problems += [f'{date}/{name}: link'] if os.path.islink(p) else []
        summary = os.path.join(dd, 'summary.json')
        report = None if os.path.islink(summary) else _load(summary)
        if report is None and os.path.isfile(summary) and not os.path.islink(summary):
            problems.append(f'{date}/summary.json: unparseable')  # fail closed: it may hold dirty guildmate data
        chars = report.get('characters') if isinstance(report, dict) else None
        for slug, e in chars.items() if isinstance(chars, dict) else []:
            gm = slug.lower() not in owners or (isinstance(e, dict) and e.get('owner') == 'guildmate')
            kind = 'report failure' if isinstance(e, dict) and 'why' in e else 'report entry'
            if gm and (not isinstance(e, dict) or gf.project(e, kind) != e):
                problems.append(f'{date}/summary.json:{slug}')
    return problems, walked


def stray_files(base, gm_slugs=GM_SLUGS):
    """Unknown-sink detector: files under base outside the listed sinks whose bytes hold a guildmate slug."""
    alt, day = '|'.join(map(re.escape, gm_slugs)), r'raw/blizzard-api/\d{4}-\d{2}-\d{2}/'
    sinks = [r'waypoint\.db(-wal|-shm|-journal)?', day + r'summary\.json', day + r'_guild/(roster|guild)\.json',
             day + f'({alt})/(profile|professions|attunement)\\.json', f'journey/summary/(index|{alt})\\.json',
             r'companion/latest\.json']
    out = []
    for dirpath, _, files in os.walk(base):
        for p in (os.path.join(dirpath, n) for n in files):
            rel = os.path.relpath(p, base).replace(os.sep, '/')
            if any(re.fullmatch(s, rel) for s in sinks) or not stat.S_ISREG(os.lstat(p).st_mode):
                continue
            with open(p, 'rb') as fh:
                data = fh.read()
            out += [rel] if any(s.encode() in data for s in gm_slugs) else []
    return sorted(out)


def _call_key(call):
    f = call.func
    if isinstance(f, ast.Name):
        return f.id if f.id == 'open' else None
    if not isinstance(f, ast.Attribute) or f.attr not in _CALLS:
        return None
    base = f.value.id if isinstance(f.value, ast.Name) and f.value.id in _MODULES else None
    if base == 'guarded_fs' and f.attr == 'open':
        mode = call.args[1] if len(call.args) > 1 else next((k.value for k in call.keywords if k.arg == 'mode'), None)
        text = 'r' if mode is None else (mode.value if isinstance(mode, ast.Constant) else 'w')
        return 'guarded_fs.open:' + ('write' if set(str(text)) & set('wax+') else 'read')
    return f'{base}.{f.attr}' if base else ('.' + f.attr if f.attr in _METHODS else None)


def census(src):
    """{write-capable call: sorted enclosing function names} in the source of scripts/blizzard_pull.py."""
    found = collections.defaultdict(list)
    todo = [(ast.parse(src), '<module>')]
    while todo:
        node, where = todo.pop()
        for child in ast.iter_child_nodes(node):
            inner = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else where
            key = _call_key(child) if isinstance(child, ast.Call) else None
            if key:
                found[key].append(where)
            todo.append((child, inner))
    return {k: sorted(v) for k, v in found.items()}
