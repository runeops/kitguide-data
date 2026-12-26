"""Offline tests for companion/preview.html (T-010). No network, no secrets, no live DB.

Three layers:
  1. Static checks on the HTML file (CSP, no external URLs, no network or write APIs).
  2. Deterministic logic and DOM rendering in Node (tests/companion_preview_harness.js),
     with a fixed "now" and a DOM mock that throws on innerHTML-style injection.
  3. When google-chrome is installed: a headless file:// render with DNS mapped to
     nowhere, checking page errors, CSP violations, console errors, and the net log.
Fixtures are synthetic (tests/fixtures/companion_preview/).
"""
import contextlib
import datetime
import html as htmllib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PREVIEW = os.path.join(ROOT, 'companion', 'preview.html')
SCHEMA = os.path.join(ROOT, 'companion', 'schema', 'v2.json')
SCHEMA_V3 = os.path.join(ROOT, 'companion', 'schema', 'v3.json')  # owned by T-009; may not exist yet
EXPORTER = os.path.join(ROOT, 'scripts', 'export_companion.py')
V3_FIXTURES = ('latest_v3_no_writer.json', 'latest_v3_unavailable.json', 'latest_v3_no_lockout.json',
               'latest_v3_locked.json')
FIX = os.path.join(HERE, 'fixtures', 'companion_preview')
HARNESS = os.path.join(HERE, 'companion_preview_harness.js')
NODE = shutil.which('node')
CHROME = shutil.which('google-chrome') or shutil.which('chromium') or shutil.which('chromium-browser')

# Newest taken_at in latest_rich.json is 2026-11-26T20:15:00Z.
NOW = '2026-11-26T22:30:00Z'
CSP = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
       "img-src 'none'; connect-src 'none'; font-src 'none'; base-uri 'none'; form-action 'none';")
XSS = '<img src=x onerror=alert(1)>'
DASH = '—'


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def fixture(name):
    return json.loads(read(os.path.join(FIX, name)))


def html_text():
    return read(PREVIEW)


@contextlib.contextmanager
def chrome_tmpdir():
    """Short throwaway TMPDIR for headless Chrome on POSIX (None on Windows), removed on exit.
    Chrome puts its AF_UNIX socket at $TMPDIR/com.google.Chrome.XXXXXX/SingletonSocket even with
    --user-data-dir; Linux caps that path at 108 bytes. Use a kgc- dir under the default temp dir
    when the socket path stays <= 100 bytes, else under /tmp when writable."""
    if os.name == 'nt':
        yield None
        return
    base = None
    sock = os.path.join(tempfile.gettempdir(), 'kgc-12345678', 'com.google.Chrome.123456', 'SingletonSocket')
    if len(os.fsencode(sock)) > 100 and os.path.isdir('/tmp') and os.access('/tmp', os.W_OK | os.X_OK):
        base = '/tmp'
    with tempfile.TemporaryDirectory(prefix='kgc-', dir=base) as d:
        yield d


def validate_v2(data):
    """Validate against companion/schema/v2.json. Uses jsonschema when installed
    (the test venv); otherwise checks the parts of v2 this file relies on."""
    schema = json.loads(read(SCHEMA))
    try:
        import jsonschema
    except ImportError:
        jsonschema = None
    if jsonschema is not None:
        jsonschema.validate(data, schema)
        return
    assert isinstance(data, dict), 'top level must be an object'
    missing = set(schema['required']) - set(data)
    assert not missing, f'missing keys {sorted(missing)}'
    extra = set(data) - set(schema['properties'])
    assert not extra, f'unexpected keys {sorted(extra)}'
    assert data['schema_version'] == schema['properties']['schema_version']['const']
    for key in ('characters', 'latest_snapshots', 'trends', 'professions', 'guildmate_synergy'):
        assert isinstance(data[key], list), key
        assert all(isinstance(x, dict) for x in data[key]), key
    for tr in data['trends']:
        assert isinstance(tr.get('character_id'), int) and isinstance(tr.get('points'), list)
    wk = data['weekly_items']
    assert isinstance(wk, dict) and set(wk) == {'entries', 'watched'}
    assert isinstance(wk['entries'], list) and isinstance(wk['watched'], list)


def run_harness(ops, tz='UTC'):
    """Run ops in Node with a pinned TZ. Naive taken_at values are local time,
    so the zone is fixed per call: UTC by default, America/Chicago (the owner's PC)
    where a test is about local time."""
    env = dict(os.environ, TZ=tz)
    proc = subprocess.run([NODE, HARNESS, PREVIEW], input=json.dumps(ops), capture_output=True,
                          text=True, timeout=60, env=env)
    if proc.returncode != 0:
        raise AssertionError(f'harness failed: {proc.stderr[-2000:]}')
    results = json.loads(proc.stdout)
    for op, res in zip(ops, results):
        if not res['ok']:
            raise AssertionError(f"{op.get('op')} {op.get('fn', '')}: {res['error']}")
    return [r['value'] for r in results]


def one(op, tz='UTC'):
    return run_harness([op], tz)[0]


class Fixtures(unittest.TestCase):
    def test_rich_and_edge_fixtures_validate_against_v2(self):
        for name in ('latest_rich.json', 'latest_sparse.json', 'latest_nulls.json'):
            with self.subTest(name=name):
                validate_v2(fixture(name))

    def test_rich_fixture_covers_the_preview(self):
        data = fixture('latest_rich.json')
        owner_row = [c for c in data['characters'] if c['owner'] == 'Testowner']
        self.assertGreaterEqual(len(owner_row), 3)
        self.assertGreaterEqual(max(len(t['points']) for t in data['trends']), 3)
        self.assertTrue(data['weekly_items']['entries'] and data['weekly_items']['watched'])
        self.assertTrue(data['guildmate_synergy'])
        atts = [s['attunement'] for s in data['latest_snapshots'] if s.get('attunement')]
        self.assertTrue(any(a['last_step'] and a['last_step']['unverified'] for a in atts))
        self.assertTrue(any(s['taken_at'] and 'T' in s['taken_at'] for s in data['latest_snapshots']))
        # Guildmates carry only what v2 exports.
        for s in data['latest_snapshots']:
            if s['owner'] == 'guildmate':
                for banned in ('gold_copper', 'legacy_ids', 'legacy_count', 'gear', 'achievements'):
                    self.assertNotIn(banned, s)

    def test_bad_fixtures_are_bad(self):
        with self.assertRaises(ValueError):
            json.loads(read(os.path.join(FIX, 'latest_invalid.json')))
        self.assertEqual(fixture('latest_v1.json')['schema_version'], 1)
        self.assertEqual(fixture('latest_v99.json')['schema_version'], 99)
        mt = fixture('latest_missing_taken_at.json')
        self.assertTrue(all(not s.get('taken_at') for s in mt['latest_snapshots']))
        self.assertTrue(all('taken_at' not in p for t in mt['trends'] for p in t['points']))

    def test_fixtures_are_synthetic(self):
        blob = ''.join(read(os.path.join(FIX, n)) for n in sorted(os.listdir(FIX)))
        self.assertEqual(set(re.findall(r'Player-(\d+)-', blob)) - {'0000'}, set())
        names = {c['name'] for n in ('latest_rich.json', 'latest_nulls.json') + V3_FIXTURES
                 for c in fixture(n)['characters']}
        self.assertTrue(all(n.startswith('Test') for n in names), names)
        self.assertNotRegex(blob, r'https?://')
        self.assertNotRegex(blob, r'(?i)battle\.?net|bnet|account_id|WTF[\\/]+Account')


class StaticZeroNetwork(unittest.TestCase):
    def setUp(self):
        self.html = html_text()

    def test_csp_meta_tag(self):
        m = re.search(r'<meta\s+http-equiv="Content-Security-Policy"\s+content="([^"]*)"\s*/?>', self.html)
        self.assertIsNotNone(m, 'CSP meta tag missing')
        self.assertEqual(m.group(1), CSP)
        # The CSP must come before any script or style so it governs them.
        self.assertLess(m.start(), self.html.find('<script'))
        self.assertLess(m.start(), self.html.find('<style'))

    def test_no_external_urls(self):
        self.assertNotRegex(self.html, r'(?i)https?:')
        self.assertNotRegex(self.html, r'(?i)\b(?:src|href|action|srcset|poster|data)\s*=\s*["\']?\s*//')
        self.assertNotRegex(self.html, r'(?i)url\s*\(')
        self.assertNotRegex(self.html, r'(?i)@import')
        self.assertNotRegex(self.html, r'(?i)<\s*(?:link|img|iframe|object|embed|base|audio|video|source|form)\b')
        self.assertNotRegex(self.html, r'(?i)<script[^>]*\bsrc\s*=')

    def test_no_network_apis(self):
        for pat in (r'\bfetch\s*\(', r'XMLHttpRequest', r'WebSocket', r'EventSource', r'sendBeacon',
                    r'RTCPeerConnection', r'\bimport\s*\(', r'importScripts', r'serviceWorker',
                    r'new\s+Worker', r'SharedWorker', r'window\.open', r'location\.(?:href|assign|replace)\s*='):
            with self.subTest(pat=pat):
                self.assertNotRegex(self.html, pat)

    def test_no_write_or_install_actions(self):
        for pat in (r'localStorage', r'sessionStorage', r'indexedDB', r'document\.cookie', r'showSaveFilePicker',
                    r'showDirectoryPicker', r'createWritable', r'\bdownload\b\s*=', r'\.download\b',
                    r'createObjectURL', r'(?i)\binstall\b\s*\(', r'navigator\.clipboard'):
            with self.subTest(pat=pat):
                self.assertNotRegex(self.html, pat)

    def test_no_html_string_injection(self):
        for pat in (r'innerHTML', r'outerHTML', r'insertAdjacentHTML', r'document\.write', r'\beval\s*\(',
                    r'new\s+Function', r'setTimeout\s*\(\s*["\']', r'\son[a-z]+\s*=\s*["\']'):
            with self.subTest(pat=pat):
                self.assertNotRegex(self.html, pat)

    def test_offline_entry_points_and_palette(self):
        self.assertIn('<input type="file" accept=".json,application/json"', self.html)
        self.assertIn('id="load-sample"', self.html)
        self.assertIn('id="dropzone"', self.html)
        for token in ('#101c23', '#1b2d36', '#3d515b', '#e1e8eb', '#a7bec8', '#d6bd85',
                      '#492d29', '#a26a59', '#203d37', '#538071', '#36382b', '#8a784e'):
            self.assertIn(token, self.html.lower())
        self.assertIn("'Segoe UI', system-ui, -apple-system, sans-serif", self.html)
        self.assertIn('Georgia, serif', self.html)

    def test_embedded_sample_is_the_synthetic_fixture(self):
        m = re.search(r'<script type="application/json" id="sample-data">([\s\S]*?)</script>', self.html)
        self.assertIsNotNone(m)
        self.assertEqual(json.loads(m.group(1)), fixture('latest_rich.json'))

    def test_no_pc_or_third_party_ids_in_page(self):
        self.assertEqual(set(re.findall(r'Player-(\d+)-', self.html)) - {'0000'}, set())
        self.assertNotRegex(self.html, r'(?i)[A-Za-z]:[\\/]+Users[\\/]+(?!<)')
        self.assertNotRegex(self.html, r'WTF[\\/]+Account[\\/]+(?!<)[A-Za-z0-9#]')


@unittest.skipUnless(NODE, 'node not installed')
class Logic(unittest.TestCase):
    def test_parse_taken_at_formats(self):
        vals = run_harness([
            {'op': 'api', 'fn': 'parseTakenAt', 'args': ['2026-11-26 18:00:00']},
            {'op': 'api', 'fn': 'parseTakenAt', 'args': ['2026-11-26T18:00:00Z']},
            {'op': 'api', 'fn': 'parseTakenAt', 'args': ['2026-11-26T12:00:00-06:00']},
            {'op': 'api', 'fn': 'parseTakenAt', 'args': ['2026-11-26T18:00:00.250+00:00']},
            {'op': 'api', 'fn': 'parseTakenAt', 'args': ['2026-11-26 18:00']},
            {'op': 'api', 'fn': 'parseTakenAt', 'args': ['yesterday']},
            {'op': 'api', 'fn': 'parseTakenAt', 'args': ['2026-02-30 10:00:00']},
            {'op': 'api', 'fn': 'parseTakenAt', 'args': [None]},
            {'op': 'api', 'fn': 'parseTakenAt', 'args': [1764180000]},
        ])
        base = 1795716000000  # 2026-11-26T18:00:00Z
        self.assertEqual(vals[:5], [base, base, base, base + 250, base])  # run with TZ=UTC
        self.assertEqual(vals[5:], [None, None, None, None])

    def test_fractional_seconds_are_truncated_not_rounded(self):
        end = int(datetime.datetime(2026, 11, 26, 23, 59, 59, tzinfo=datetime.timezone.utc).timestamp() * 1000)
        cases = [
            ('2026-11-26T23:59:59.999999Z', end + 999),   # rounding would carry into 2026-11-27
            ('2026-11-26T23:59:59.9995Z', end + 999),
            ('2026-11-26 23:59:59.999999999', end + 999),  # naive, TZ=UTC
            ('2026-11-26T23:59:59.5Z', end + 500),
            ('2026-11-26T23:59:59.0006Z', end),
            ('2026-12-31T23:59:59.9999+00:00', int(datetime.datetime(
                2026, 12, 31, 23, 59, 59, tzinfo=datetime.timezone.utc).timestamp() * 1000) + 999),
        ]
        vals = run_harness([{'op': 'api', 'fn': 'parseTakenAt', 'args': [c]} for c, _ in cases])
        self.assertEqual(vals, [want for _, want in cases])

    def test_naive_taken_at_is_local_time_explicit_zone_is_exact(self):
        # blizzard_pull.py writes CT wall-clock time without a zone.
        base = 1795716000000  # 2026-11-26T18:00:00Z == 12:00 CST
        july = int(datetime.datetime(2026, 7, 1, 17, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000)
        cases = [
            ('2026-11-26 12:00:00', base),         # naive, CST (UTC-6)
            ('2026-11-26T12:00:00', base),         # naive with T
            ('2026-11-26 12:00', base),            # naive, no seconds
            ('2026-07-01 12:00:00', july),         # naive, CDT (UTC-5)
            ('2026-11-26T18:00:00Z', base),        # explicit Z kept
            ('2026-11-26T12:00:00-06:00', base),   # explicit offset kept
            ('2026-11-26T18:00:00+00:00', base),
            ('2026-11-26T19:00:00+0100', base),
        ]
        vals = run_harness([{'op': 'api', 'fn': 'parseTakenAt', 'args': [c]} for c, _ in cases],
                           tz='America/Chicago')
        self.assertEqual(vals, [want for _, want in cases])
        # Another zone: naive follows the PC clock, explicit zones do not move.
        tokyo = run_harness([{'op': 'api', 'fn': 'parseTakenAt', 'args': [c]} for c in
                             ('2026-11-27 03:00:00', '2026-11-26T18:00:00Z', '2026-11-26T12:00:00-06:00')],
                            tz='Asia/Tokyo')
        self.assertEqual(tokyo, [base, base, base])

    def test_naive_taken_at_dst_edges_are_documented(self):
        # Naive times cannot say which side of a DST change they are on. Documented
        # in companion/README.md: up to 1h off on the change nights.
        utc = lambda *a: int(datetime.datetime(*a, tzinfo=datetime.timezone.utc).timestamp() * 1000)
        vals = run_harness([{'op': 'api', 'fn': 'parseTakenAt', 'args': [c]} for c in
                            ('2026-03-08 02:30:00', '2026-11-01 01:30:00')], tz='America/Chicago')
        self.assertEqual(vals, [utc(2026, 3, 8, 8, 30),    # nonexistent 02:30 -> 03:30 CDT
                                utc(2026, 11, 1, 6, 30)])  # ambiguous 01:30 -> first (CDT) occurrence
        readme = read(os.path.join(ROOT, 'companion', 'README.md'))
        self.assertIn('daylight saving', readme)
        self.assertIn('up to 1 hour', readme)
        self.assertIn('daylight saving', html_text())

    def test_staleness_naive_local_vs_explicit_zone(self):
        def snap_only(taken_at):
            data = fixture('latest_sparse.json')
            data['latest_snapshots'] = [{'character_id': 1, 'taken_at': taken_at}]
            return data
        now = '2026-11-27T00:05:00Z'  # 18:05 CST on 2026-11-26
        cases = [
            ('2026-11-26 18:00:00', ('fresh', '5m')),        # a just-written CT export is fresh, not 6h old
            ('2026-11-26T18:00:00', ('fresh', '5m')),
            ('2026-11-26T18:00:00-06:00', ('fresh', '5m')),
            ('2026-11-26T18:00:00Z', ('aging', '6h 5m')),    # explicit UTC stays UTC
        ]
        ct = run_harness([{'op': 'model', 'data': snap_only(t), 'now': now} for t, _ in cases],
                         tz='America/Chicago')
        for (taken, want), m in zip(cases, ct):
            with self.subTest(taken_at=taken):
                self.assertEqual((m['staleness']['level'], m['staleness']['age_label']), want)
        # Rich fixture mixes naive CT (18:00 CST = 00:00Z next day) and explicit Z (20:15Z).
        rich = one({'op': 'model', 'data': fixture('latest_rich.json'), 'now': '2026-11-27T02:15:00Z'},
                   tz='America/Chicago')['staleness']
        self.assertEqual(rich['newest_raw'], '2026-11-26 18:00:00')
        self.assertEqual(rich['newest_utc'], '2026-11-27 00:00 UTC')
        self.assertEqual((rich['level'], rich['age_label']), ('fresh', '2h 15m'))

    def test_format_gold(self):
        cases = [(1234567, '123g 45s 67c'), (98765400, '9,876g 54s 0c'), (640, '6s 40c'), (5, '5c'),
                 (0, '0c'), (100000, '10g 0s 0c'), (None, DASH), ('12', DASH), (1.5, DASH)]
        vals = run_harness([{'op': 'api', 'fn': 'formatGold', 'args': [c]} for c, _ in cases])
        self.assertEqual(vals, [want for _, want in cases])

    def test_format_age(self):
        m = 60000
        cases = [(None, 'unknown'), (0, '<1m'), (59000, '<1m'), (45 * m, '45m'), (135 * m, '2h 15m'),
                 (24 * 60 * m, '1d 0h'), ((3 * 24 * 60 + 4 * 60 + 5) * m, '3d 4h')]
        vals = run_harness([{'op': 'api', 'fn': 'formatAge', 'args': [c]} for c, _ in cases])
        self.assertEqual(vals, [want for _, want in cases])

    def test_staleness_fresh_aging_stale_unknown(self):
        rich = fixture('latest_rich.json')
        ops = [{'op': 'model', 'data': rich, 'now': now} for now in
               (NOW, '2026-11-27T09:15:00Z', '2026-11-28T20:15:00Z', '2026-11-26T19:00:00Z')]
        ops.append({'op': 'model', 'data': fixture('latest_missing_taken_at.json'), 'now': NOW})
        ops.append({'op': 'model', 'data': fixture('latest_sparse.json'), 'now': NOW})
        fresh, aging, stale, future, missing, sparse = [m['staleness'] for m in run_harness(ops)]
        self.assertEqual(fresh['age_label'], '2h 15m')
        self.assertEqual(fresh['level'], 'fresh')
        self.assertEqual(fresh['newest_raw'], '2026-11-26T20:15:00Z')
        self.assertEqual(fresh['newest_utc'], '2026-11-26 20:15 UTC')
        self.assertEqual(fresh['age_ms'], 135 * 60000)
        self.assertEqual((aging['level'], aging['age_label']), ('aging', '13h 0m'))
        self.assertEqual((stale['level'], stale['age_label']), ('stale', '2d 0h'))
        self.assertEqual(future['level'], 'future')
        for s in (missing, sparse):
            self.assertEqual((s['level'], s['age_label'], s['newest_raw'], s['age_ms']),
                             ('unknown', 'unknown', None, None))

    def test_newest_taken_at_uses_trends_too(self):
        data = fixture('latest_sparse.json')
        data['trends'] = [{'character_id': 1, 'slug': 'testa-ember', 'owner': 'Testowner',
                           'points': [{'taken_at': '2026-11-26 21:30:00', 'level': 10}]}]
        s = one({'op': 'model', 'data': data, 'now': NOW})['staleness']
        self.assertEqual((s['newest_raw'], s['age_label']), ('2026-11-26 21:30:00', '1h 0m'))

    def test_priorities_capped_and_deterministic(self):
        rich = fixture('latest_rich.json')
        a, b = run_harness([{'op': 'model', 'data': rich, 'now': NOW}] * 2)
        self.assertEqual(a['priorities'], b['priorities'])
        pr = a['priorities']
        self.assertEqual(len(pr), 3)
        # Ticket order: stale, weekly open, profession at rank cap, near 60, profession near cap.
        self.assertEqual([p['kind'] for p in pr], ['weekly', 'weekly', 'prof-cap'])
        self.assertEqual([p['slug'] for p in pr], ['testa-ember', 'testb-stone', 'testa-ember'])
        self.assertIn("Onyxia's Lair", pr[0]['title'])
        self.assertIn("Zul'Gurub", pr[1]['title'])
        self.assertNotIn('Molten Core', pr[1]['title'])  # "saved" is a closed lockout
        self.assertIn('Leatherworking 225/225', pr[2]['title'])
        self.assertEqual(a['priorities_total'], 5)  # + near 60, Skinning near cap
        kinds = [p['kind'] for p in a['priorities_all']]
        self.assertEqual(kinds, ['weekly', 'weekly', 'prof-cap', 'level', 'prof-near'])

    def test_zero_max_profession_is_not_at_cap(self):
        data = fixture('latest_nulls.json')
        data['latest_snapshots'][0]['professions'] = [
            {'kind': 'primaries', 'name': 'Herbalism', 'skill': 0, 'max': 0},
            {'kind': 'primaries', 'name': 'Mining', 'skill': 5, 'max': 0},
        ]
        m = one({'op': 'model', 'data': data, 'now': NOW})
        self.assertEqual([p['state'] for p in m['characters'][0]['professions']], ['unknown', 'unknown'])
        self.assertNotIn('prof-cap', [p['kind'] for p in m['priorities_all']])
        self.assertNotIn('prof-near', [p['kind'] for p in m['priorities_all']])
        dom = one({'op': 'renderData', 'data': data, 'now': NOW})['dom']
        self.assertNotIn('Train next rank', dom['text'])

    def test_priority_order_matches_ticket_and_readme(self):
        # Without weeklies, the profession at cap still outranks the near-60 character.
        data = fixture('latest_rich.json')
        data['weekly_items']['entries'] = []
        kinds = [p['kind'] for p in one({'op': 'model', 'data': data, 'now': NOW})['priorities']]
        self.assertEqual(kinds, ['prof-cap', 'level', 'prof-near'])
        ticket = read(os.path.join(ROOT, 'team', 'tickets', 'T-010-offline-latest-preview.md'))
        readme = read(os.path.join(ROOT, 'companion', 'README.md'))
        words = ('stale data', 'open weekly items', 'rank cap', 'close to 60', 'near its cap')
        for doc, text in (('ticket', ticket), ('README', readme)):
            with self.subTest(doc=doc):
                m = re.search(r'Top 3 priorities\*\*[^\n]*', text)
                self.assertIsNotNone(m)
                pos = [m.group(0).find(w) for w in words]
                self.assertNotIn(-1, pos, m.group(0))
                self.assertEqual(pos, sorted(pos), m.group(0))

    def test_stale_data_is_priority_one(self):
        pr = one({'op': 'model', 'data': fixture('latest_rich.json'), 'now': '2026-11-29T00:00:00Z'})['priorities']
        self.assertEqual(len(pr), 3)
        self.assertEqual(pr[0]['kind'], 'stale')
        mt = one({'op': 'model', 'data': fixture('latest_missing_taken_at.json'), 'now': NOW})['priorities']
        self.assertEqual(mt[0]['kind'], 'unknown-age')

    def test_no_priorities_is_calm(self):
        for name in ('latest_sparse.json', 'latest_nulls.json'):
            data = fixture(name)
            if name == 'latest_sparse.json':
                data['latest_snapshots'] = [{'character_id': 1, 'taken_at': '2026-11-26 22:00:00'}]
            with self.subTest(name=name):
                m = one({'op': 'model', 'data': data, 'now': NOW})
                self.assertEqual(m['priorities'], [])
                r = one({'op': 'renderData', 'data': data, 'now': NOW})
                self.assertIn('No urgent priorities in this snapshot', r['dom']['text'])

    def test_character_rows(self):
        rows = {r['slug']: r for r in one({'op': 'model', 'data': fixture('latest_rich.json'), 'now': NOW})['characters']}
        self.assertEqual(list(rows), ['testa-ember', 'testb-stone', 'testc-willow'])  # the owner only, export order
        a, b, c = rows['testa-ember'], rows['testb-stone'], rows['testc-willow']
        self.assertEqual((a['name'], a['class_label'], a['level_label'], a['ilvl_label']),
                         ('Testa Ember', 'Shaman', '57', '52'))
        self.assertEqual(a['gold_label'], '123g 45s 67c')
        self.assertEqual([p['label'] for p in a['professions']],
                         ['Leatherworking 225/225', 'Skinning 294/300', 'Cooking 150/225'])
        self.assertEqual([p['state'] for p in a['professions']], ['cap', 'near', 'ok'])
        self.assertEqual(a['weeklies']['label'], "Onyxia's Lair: pending · Pix Xizzix: done")
        self.assertEqual(a['weeklies']['reset_week'], '2026-11-24')
        self.assertEqual(a['pace_label'], '0.74 lvl/day · ~4d to 60')
        self.assertEqual(a['attunement_label'], 'unknown (unverified)')
        self.assertEqual(a['legacy_label'], '3')
        self.assertEqual(b['gold_label'], '9,876g 54s 0c')
        self.assertEqual(b['pace_label'], 'Level 60')
        self.assertEqual(b['attunement_label'], '9/16')
        self.assertEqual(b['weeklies']['label'], "Molten Core: saved · Zul'Gurub: open")
        self.assertEqual((c['ilvl_label'], c['gold_label'], c['legacy_label'], c['attunement_label']),
                         (DASH, DASH, DASH, 'unknown'))
        self.assertEqual(c['professions_label'], DASH)
        self.assertEqual(c['pace_label'], 'insufficient history')
        self.assertEqual(c['weeklies']['label'], 'None recorded')

    def test_null_fields_are_dash_or_unknown_never_zero(self):
        rows = one({'op': 'model', 'data': fixture('latest_nulls.json'), 'now': NOW})['characters']
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r['name'], 'Testn')
        for key in ('class_label', 'level_label', 'ilvl_label', 'gold_label', 'legacy_label',
                    'professions_label', 'pace_label'):
            self.assertEqual(r[key], DASH, key)
        self.assertEqual(r['attunement_label'], 'unknown')
        self.assertEqual(r['weeklies']['label'], 'None recorded')
        dom = one({'op': 'renderData', 'data': fixture('latest_nulls.json'), 'now': NOW})['dom']
        row = dom['testids']['char-row'][0]
        self.assertNotRegex(row, r'(?<![\d/])0(?![\d/])')  # no bare 0 standing in for unknown

    def test_character_without_snapshot_and_explicit_empty_professions(self):
        data = fixture('latest_nulls.json')
        data['characters'].append({'id': 8, 'name': 'Testp', 'surname': 'Plain', 'owner': 'Testowner',
                                   'class': 'Priest', 'slug': 'testp-plain'})
        data['latest_snapshots'][0]['professions'] = []
        rows = {r['slug']: r for r in one({'op': 'model', 'data': data, 'now': NOW})['characters']}
        self.assertEqual(rows['testn']['professions_label'], 'None')
        self.assertEqual(rows['testp-plain']['level_label'], DASH)
        self.assertEqual(rows['testp-plain']['taken_at_label'], 'no snapshot')

    def test_pace_needs_distinct_timestamps_and_handles_no_gain(self):
        data = fixture('latest_nulls.json')
        data['latest_snapshots'][0]['level'] = 40
        data['trends'] = [{'character_id': 7, 'slug': 'testn', 'owner': 'Testowner', 'points': [
            {'taken_at': '2026-11-26 10:00:00', 'level': 38}, {'taken_at': '2026-11-26 10:00:00', 'level': 40}]}]
        same = one({'op': 'model', 'data': data, 'now': NOW})['characters'][0]
        self.assertEqual(same['pace_label'], 'insufficient history')
        data['trends'][0]['points'] = [{'taken_at': '2026-11-20 10:00:00', 'level': 40},
                                       {'taken_at': '2026-11-26 10:00:00', 'level': 40}]
        flat = one({'op': 'model', 'data': data, 'now': NOW})['characters'][0]
        self.assertEqual(flat['pace_label'], 'no level gain in 6d')

    def test_attunement_labels(self):
        cases = [
            (None, 'unknown'),
            ({'chain': None, 'steps_done': 0, 'total': None, 'last_step': None}, 'unknown'),
            # No quest id matched (onyxia_attunement.progress() with unverified ids): unknown, never 0/16.
            ({'chain': 'alliance', 'steps_done': 0, 'total': 16, 'last_step': None}, 'unknown'),
            ({'chain': 'alliance', 'steps_done': 3, 'total': 16, 'last_step': None}, 'unknown'),
            ({'chain': 'alliance', 'steps_done': 5, 'total': 16,
              'last_step': {'id': 1, 'name': 'x', 'unverified': True}}, 'unknown (unverified)'),
            # unverified missing or not exactly false: unknown.
            ({'chain': 'alliance', 'steps_done': 5, 'total': 16, 'last_step': {'id': 1, 'name': 'x'}}, 'unknown'),
            ({'chain': 'alliance', 'steps_done': 5, 'total': 16,
              'last_step': {'id': 1, 'name': 'x', 'unverified': None}}, 'unknown'),
            ({'chain': 'alliance', 'steps_done': 5, 'total': 16,
              'last_step': {'id': 1, 'name': 'x', 'unverified': 0}}, 'unknown'),
            ({'chain': 'alliance', 'steps_done': 5, 'total': 16, 'last_step': 'x'}, 'unknown'),
            # Verified last step: n/total.
            ({'chain': 'alliance', 'steps_done': 5, 'total': 16,
              'last_step': {'id': 1, 'name': 'x', 'unverified': False}}, '5/16'),
            ({'chain': 'horde', 'steps_done': 16, 'total': 16,
              'last_step': {'id': 1, 'name': 'x', 'unverified': False}}, '16/16 attuned'),
            ('garbage', 'unknown'),
        ]
        vals = run_harness([{'op': 'api', 'fn': 'attunementLabel', 'args': [c]} for c, _ in cases])
        self.assertEqual(vals, [want for _, want in cases])
        for v in vals:
            self.assertNotIn('0/16', v)

    def test_unmatched_attunement_never_renders_zero_of_sixteen(self):
        data = fixture('latest_rich.json')
        unmatched = {'chain': 'alliance', 'steps_done': 0, 'total': 16, 'last_step': None}
        data['latest_snapshots'][2]['attunement'] = unmatched   # testc-willow
        data['guildmate_synergy'][1]['attunement'] = unmatched  # testh
        m = one({'op': 'model', 'data': data, 'now': NOW})
        self.assertEqual(m['characters'][2]['attunement_label'], 'unknown')
        self.assertEqual(m['synergy'][1]['attunement_label'], 'unknown')
        dom = one({'op': 'renderData', 'data': data, 'now': NOW})['dom']
        self.assertNotIn('/16', dom['testids']['char-row'][2])
        self.assertNotIn('0/16', dom['text'])
        self.assertNotIn('0/16', dom['html'])  # not in the tooltip either

    def test_guildmate_synergy_only_v2_fields(self):
        m = one({'op': 'model', 'data': fixture('latest_rich.json'), 'now': NOW})
        syn = m['synergy']
        self.assertEqual([g['name'] for g in syn], ['Testg Guildmate', 'Testh Guildmate'])
        g = syn[0]
        self.assertEqual(g['shared_label'], 'Leatherworking (theirs 280) ↔ testa-ember · Skinning (theirs 300) ↔ testa-ember')
        self.assertTrue(g['same_class_as_owner'])
        self.assertEqual(g['attunement_label'], '16/16 attuned')
        self.assertEqual(syn[1]['ilvl_label'], DASH)
        self.assertEqual(syn[1]['last_login_label'], DASH)
        dom = one({'op': 'renderData', 'data': fixture('latest_rich.json'), 'now': NOW})['dom']
        section = ' '.join(dom['testids']['synergy'])
        self.assertNotRegex(section, r'\d+g \d+s')  # never invents guildmate gold

    def test_validation_rejects_bad_input(self):
        cases = {
            'invalid': (read(os.path.join(FIX, 'latest_invalid.json')), 'not valid JSON'),
            'v1': (read(os.path.join(FIX, 'latest_v1.json')), 'Unsupported schema_version: 1'),
            'v99': (read(os.path.join(FIX, 'latest_v99.json')), 'Unsupported schema_version: 99'),
            'no-version': (json.dumps({'characters': []}), 'Missing schema_version'),
            'array': ('[1, 2]', 'must be a JSON object'),
            'null': ('null', 'must be a JSON object'),
            'empty': ('', 'empty'),
            'missing-key': (json.dumps({k: v for k, v in fixture('latest_sparse.json').items() if k != 'trends'}),
                            'Missing required key: trends'),
            'wrong-type': (json.dumps({**fixture('latest_sparse.json'), 'characters': {}}),
                           '"characters" must be an array'),
            'weekly-shape': (json.dumps({**fixture('latest_sparse.json'), 'weekly_items': {'entries': []}}),
                             '"weekly_items.watched" must be an array'),
            'string-version': (json.dumps({**fixture('latest_sparse.json'), 'schema_version': '2'}),
                               'Unsupported schema_version: "2"'),
        }
        vals = run_harness([{'op': 'renderText', 'text': t, 'now': NOW} for t, _ in cases.values()])
        for (name, (_, want)), v in zip(cases.items(), vals):
            with self.subTest(case=name):
                self.assertFalse(v['valid'])
                self.assertTrue(any(want in e for e in v['errors']), v['errors'])
                banner = ' '.join(v['dom']['testids'].get('error-banner', []))
                self.assertIn(want, banner)
                self.assertNotIn('char-row', v['dom']['testids'])

    def test_valid_files_render(self):
        for name in ('latest_rich.json', 'latest_sparse.json', 'latest_nulls.json', 'latest_missing_taken_at.json'):
            with self.subTest(name=name):
                v = one({'op': 'renderText', 'text': read(os.path.join(FIX, name)), 'now': NOW})
                self.assertTrue(v['valid'], v['errors'])
                self.assertNotIn('error-banner', v['dom']['testids'])
                self.assertIn('Data age', v['dom']['text'])

    def test_unknown_top_level_key_is_a_warning(self):
        data = {**fixture('latest_sparse.json'), 'extra_thing': 1}
        v = one({'op': 'renderText', 'text': json.dumps(data), 'now': NOW})
        self.assertTrue(v['valid'])
        self.assertIn('extra_thing', ' '.join(v['dom']['testids']['warning-banner']))

    def test_garbage_rows_do_not_crash(self):
        data = fixture('latest_rich.json')
        data['latest_snapshots'].append('not-a-row')
        data['characters'].append(None)
        data['trends'].append({'character_id': 1, 'points': 'nope'})
        data['weekly_items']['entries'].append(7)
        data['professions'].append({'character_id': 'x'})
        data['guildmate_synergy'].append([])
        v = one({'op': 'renderText', 'text': json.dumps(data), 'now': NOW})
        self.assertTrue(v['valid'])
        self.assertEqual(len(v['dom']['testids']['char-row']), 3)

    def test_prototype_named_ids_do_not_crash(self):
        proto = ('constructor', '__proto__', 'toString', 'hasOwnProperty', 'valueOf')
        data = fixture('latest_rich.json')
        for i, name in enumerate(proto):
            data['weekly_items']['entries'].append(
                {'id': 100 + i, 'character_id': name, 'slug': name, 'reset_week': '2026-11-24',
                 'item': 'Test Item ' + name, 'status': 'open', 'detail': None, 'recorded_at': '2026-11-26 10:00:00'})
            data['professions'].append({'character_id': name, 'name': 'Mining', 'skill': 1, 'max': 75})
            data['trends'].append({'character_id': name, 'points': []})
            data['latest_snapshots'].append({'character_id': name, 'name': name, 'taken_at': '2026-11-26 10:00:00'})
            data['characters'].append({'id': name, 'name': name, 'owner': 'Testowner'})
        v3 = fixture('latest_v3_locked.json')
        for name in proto:
            v3['weekly_items']['lockouts']['characters'].append(
                {'character_id': name, 'slug': name, 'status': 'no_lockout', 'reason': None,
                 'reset_week': None, 'observed_at_ct': None, 'lockouts': []})
            v3['weekly_items']['entries'].append(
                {'id': 200, 'character_id': name, 'slug': name, 'reset_week': '2026-11-24',
                 'item': name, 'status': 'open', 'detail': None, 'recorded_at': None})
        for label, doc in (('v2', data), ('v3', v3)):
            with self.subTest(doc=label):
                v = one({'op': 'renderText', 'text': json.dumps(doc), 'now': NOW})
                self.assertTrue(v['valid'], v['errors'])
                self.assertNotIn('error-banner', v['dom']['testids'])
                weekly = ' '.join(v['dom']['testids']['weekly'])
                for name in proto:
                    self.assertIn(name, weekly)  # shown with its slug, never a prototype function
                self.assertNotIn('function', v['dom']['text'])
                self.assertNotIn('[native code]', v['dom']['text'])

    def test_rendered_rich_page(self):
        dom = one({'op': 'renderData', 'data': fixture('latest_rich.json'), 'now': NOW})['dom']
        ids = dom['testids']
        self.assertEqual(ids['data-age'], ['Data age: 2h 15m'])
        self.assertEqual(len(ids['priority']), 3)
        self.assertIn('+2 more', ' '.join(ids['priorities']))
        self.assertEqual(len(ids['char-row']), 3)
        row_a = ids['char-row'][0]
        for want in ('Testa Ember', 'Shaman', '57', '52', '123g 45s 67c', 'Leatherworking 225/225',
                     'Skinning 294/300', "Onyxia's Lair: pending", '0.74 lvl/day', 'unknown (unverified)'):
            self.assertIn(want, row_a)
        self.assertIn('None recorded', ids['char-row'][2])
        self.assertIn('Test Pattern: Fake Cloak', ' '.join(ids['weekly']))
        self.assertIn('Testg Guildmate', ' '.join(ids['synergy']))
        self.assertIn('details', dom['tags'])
        self.assertIn('freshness-fresh', dom['html'])
        # The order on the page: header, priorities, characters, then secondary sections.
        text = dom['text']
        self.assertLess(text.index('Data age'), text.index('Top 3 priorities'))
        self.assertLess(text.index('Top 3 priorities'), text.index('Testa Ember'))
        self.assertLess(text.index('Testc Willow'), text.index('Guildmate synergy'))

    def test_xss_names_render_as_text(self):
        data = fixture('latest_rich.json')
        for coll in ('characters', 'latest_snapshots', 'guildmate_synergy'):
            for row in data[coll]:
                row['name'] = XSS
        data['weekly_items']['entries'][1]['item'] = XSS
        data['weekly_items']['watched'][0]['name'] = '<script>alert(1)</script>'
        data['latest_snapshots'][0]['professions'][0]['name'] = '"><svg onload=alert(1)>'
        data['professions'] = []
        v = one({'op': 'renderText', 'text': json.dumps(data), 'now': NOW})
        self.assertTrue(v['valid'])
        dom = v['dom']
        self.assertIn(XSS, dom['text'])
        self.assertIn('&lt;img src=x onerror=alert(1)&gt;', dom['html'])
        for tag in ('img', 'script', 'svg'):
            self.assertNotIn(tag, dom['tags'])
        self.assertFalse([a for a in dom['attrs'] if a.lower().startswith('on')])
        self.assertNotIn('<img', dom['html'])

    def test_xss_in_error_message(self):
        v = one({'op': 'renderText', 'text': json.dumps({'schema_version': XSS}), 'now': NOW})
        self.assertFalse(v['valid'])
        self.assertNotIn('img', v['dom']['tags'])
        self.assertIn('&lt;img', v['dom']['html'])

    def test_sample_renders_offline(self):
        sample = one({'op': 'sample'})
        self.assertEqual(json.loads(sample), fixture('latest_rich.json'))
        v = one({'op': 'renderText', 'text': sample, 'now': NOW})
        self.assertTrue(v['valid'])
        self.assertEqual(len(v['dom']['testids']['char-row']), 3)


def rich_with_week(statuses):
    """Rich fixture with the newest-week (2026-11-24) weekly statuses replaced, by id."""
    data = fixture('latest_rich.json')
    for e in data['weekly_items']['entries']:
        if e['id'] in statuses:
            e['status'] = statuses[e['id']]
    return data


def weekly_entry(eid, cid, item, status, recorded_at, week='2026-11-24', detail=None):
    slug = {1: 'testa-ember', 2: 'testb-stone', 3: 'testc-willow'}[cid]
    return {'id': eid, 'character_id': cid, 'slug': slug, 'reset_week': week, 'item': item,
            'status': status, 'detail': detail, 'recorded_at': recorded_at}


@unittest.skipUnless(NODE, 'node not installed')
class WeeklyStatus(unittest.TestCase):
    """weekly_status.status is free text and weekly_status is append-only (M1).
    Only an explicit open status is a Top-3 priority; anything else is unknown."""

    def rows(self, data):
        m = one({'op': 'model', 'data': data, 'now': NOW})
        return m, {r['slug']: r for r in m['characters']}

    def test_unknown_null_empty_and_unrecognized_are_unknown_not_open(self):
        # ids 4 (Onyxia's Lair, testa) and 5 (Zul'Gurub, testb) are the open rows in the rich file.
        for status in ('unknown', None, '', '  ', 'mystery', 'locked', 'unavailable', 'no_lockout'):
            with self.subTest(status=status):
                m, rows = self.rows(rich_with_week({4: status, 5: status}))
                self.assertNotIn('weekly', [p['kind'] for p in m['priorities_all']])
                items = rows['testa-ember']['weeklies']['items'] + rows['testb-stone']['weeklies']['items']
                states = {i['item']: i['state'] for i in items}
                self.assertEqual(states["Onyxia's Lair"], 'unknown')
                self.assertEqual(states["Zul'Gurub"], 'unknown')
                self.assertEqual(states['Molten Core'], 'done')
                self.assertIn('unknown', [i['status'] for i in items if i['item'] == "Zul'Gurub"][0])
                wk = {e['item']: e['state'] for e in m['weekly']['entries'] if e['reset_week'] == '2026-11-24'}
                self.assertEqual(wk["Zul'Gurub"], 'unknown')
        dom = one({'op': 'renderData', 'data': rich_with_week({4: 'unknown', 5: None}), 'now': NOW})['dom']
        self.assertNotIn('Weekly open', dom['text'])
        self.assertIn('pill-unknown', dom['html'])
        self.assertNotIn('pill-open', dom['html'])

    def test_live_shape_all_unknown_rows_give_no_priorities(self):
        # The live weekly_status table today: every row is status 'unknown'.
        data = fixture('latest_rich.json')
        for e in data['weekly_items']['entries']:
            e['status'] = 'unknown'
        m, _ = self.rows(data)
        self.assertEqual([p['kind'] for p in m['priorities_all'] if p['kind'] == 'weekly'], [])

    def test_explicit_open_allow_list(self):
        for status in ('open', 'pending', 'todo', 'incomplete', 'not_started', 'due', 'available', ' Open '):
            with self.subTest(status=status):
                m, rows = self.rows(rich_with_week({4: status, 5: 'done'}))
                weekly = [p for p in m['priorities_all'] if p['kind'] == 'weekly']
                self.assertEqual([p['slug'] for p in weekly], ['testa-ember'])
                self.assertIn("Onyxia's Lair", weekly[0]['title'])

    def test_later_done_row_supersedes_earlier_open_row(self):
        data = fixture('latest_rich.json')
        data['weekly_items']['entries'].append(weekly_entry(6, 2, "Zul'Gurub", 'done', '2026-11-26 21:00:00'))
        m, rows = self.rows(data)
        self.assertEqual([p['slug'] for p in m['priorities_all'] if p['kind'] == 'weekly'], ['testa-ember'])
        b = rows['testb-stone']['weeklies']
        self.assertEqual(b['label'], "Molten Core: saved · Zul'Gurub: done")
        self.assertEqual(len(b['items']), 2)
        zg = [e for e in m['weekly']['entries'] if e['item'] == "Zul'Gurub"]
        self.assertEqual([(e['status'], e['state']) for e in zg], [('done', 'done')])
        self.assertEqual(m['weekly']['superseded_count'], 1)

    def test_later_open_row_supersedes_earlier_done_row(self):
        data = fixture('latest_rich.json')
        data['weekly_items']['entries'].append(weekly_entry(6, 1, 'Pix Xizzix', 'open', '2026-11-26 21:00:00'))
        m, rows = self.rows(data)
        self.assertEqual(rows['testa-ember']['weeklies']['label'], "Onyxia's Lair: pending · Pix Xizzix: open")
        weekly = [p for p in m['priorities_all'] if p['kind'] == 'weekly']
        self.assertIn('Pix Xizzix', weekly[0]['title'])

    def test_tie_break_is_numeric_id_after_recorded_at(self):
        data = fixture('latest_rich.json')
        # Same recorded_at; id 10 is newer than id 9 (a string sort would pick "9").
        data['weekly_items']['entries'] += [
            weekly_entry(10, 2, "Zul'Gurub", 'done', '2026-11-26 21:00:00'),
            weekly_entry(9, 2, "Zul'Gurub", 'open', '2026-11-26 21:00:00'),
        ]
        m, rows = self.rows(data)
        self.assertEqual([p['slug'] for p in m['priorities_all'] if p['kind'] == 'weekly'], ['testa-ember'])
        self.assertIn("Zul'Gurub: done", rows['testb-stone']['weeklies']['label'])
        # recorded_at wins over id: an older recorded_at with a bigger id does not supersede.
        data = fixture('latest_rich.json')
        data['weekly_items']['entries'].append(weekly_entry(99, 2, "Zul'Gurub", 'done', '2026-11-25 00:00:00'))
        m, rows = self.rows(data)
        self.assertIn("Zul'Gurub: open", rows['testb-stone']['weeklies']['label'])

    def test_raid_lockouts_rows_are_not_generic_weeklies(self):
        data = fixture('latest_rich.json')
        data['weekly_items']['entries'] += [
            weekly_entry(20, 1, 'raid_lockouts', 'unavailable', '2026-11-26 21:00:00', detail='{"writer": "waypoint.lockouts"}'),
            weekly_entry(21, 2, 'raid_lockouts', 'locked', '2026-11-26 21:00:00'),
            weekly_entry(22, 3, 'raid_lockouts', 'no_lockout', '2026-11-26 21:00:00'),
        ]
        m, rows = self.rows(data)
        self.assertEqual([p['slug'] for p in m['priorities_all'] if p['kind'] == 'weekly'],
                         ['testa-ember', 'testb-stone'])
        for r in rows.values():
            self.assertNotIn('raid_lockouts', [i['item'] for i in r['weeklies']['items']])
        self.assertEqual(rows['testc-willow']['weeklies']['label'], 'None recorded')
        self.assertNotIn('raid_lockouts', [e['item'] for e in m['weekly']['entries']])
        dom = one({'op': 'renderData', 'data': data, 'now': NOW})['dom']
        self.assertNotIn('raid_lockouts', dom['text'])


def load_exporter():
    spec = importlib.util.spec_from_file_location('export_companion_for_preview', EXPORTER)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


NO_WRITER = {'status': 'no_writer', 'writer': None, 'source': None, 'observed_at_ct': None,
             'reset_week': None, 'characters': []}


def minimal_doc(version):
    data = fixture('latest_sparse.json')
    data['schema_version'] = version
    if version >= 3:
        data['weekly_items']['lockouts'] = dict(NO_WRITER)
    return data


class V3Fixtures(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(SCHEMA_V3), 'companion/schema/v3.json not on this branch (T-009)')
    def test_v3_fixtures_validate_against_v3_schema(self):
        try:
            import jsonschema
        except ImportError:
            self.skipTest('jsonschema not installed')
        schema = json.loads(read(SCHEMA_V3))
        for name in V3_FIXTURES:
            with self.subTest(name=name):
                jsonschema.validate(fixture(name), schema)

    def test_v3_fixtures_cover_every_lockout_status(self):
        self.assertEqual({fixture(n)['weekly_items']['lockouts']['status'] for n in V3_FIXTURES},
                         {'no_writer', 'unavailable', 'no_lockout', 'locked'})
        for n in V3_FIXTURES:
            self.assertEqual(fixture(n)['schema_version'], 3)
        self.assertNotIn('lockouts', fixture('latest_v3_missing_lockouts.json')['weekly_items'])


@unittest.skipUnless(NODE, 'node not installed')
class SchemaV3(unittest.TestCase):
    """v3 = v2 plus weekly_items.lockouts (T-009). Lockouts are informational:
    unavailable / no_writer never mean zero lockouts, and nothing is "Weekly open"."""

    def model(self, name):
        return one({'op': 'model', 'data': fixture(name), 'now': NOW})

    def render(self, name):
        v = one({'op': 'renderText', 'text': read(os.path.join(FIX, name)), 'now': NOW})
        self.assertTrue(v['valid'], v['errors'])
        return v['dom']

    def test_exporter_schema_version_is_accepted(self):
        version = load_exporter().SCHEMA_VERSION
        self.assertIn(version, one({'op': 'api', 'fn': 'supportedSchemaVersions', 'args': []}))
        v = one({'op': 'renderText', 'text': json.dumps(minimal_doc(version)), 'now': NOW})
        self.assertTrue(v['valid'], v['errors'])
        self.assertNotIn('error-banner', v['dom']['testids'])

    def test_supports_exactly_v2_and_v3(self):
        self.assertEqual(one({'op': 'api', 'fn': 'supportedSchemaVersions', 'args': []}), [2, 3])
        for version in (2, 3):
            with self.subTest(version=version):
                v = one({'op': 'renderText', 'text': json.dumps(minimal_doc(version)), 'now': NOW})
                self.assertTrue(v['valid'], v['errors'])
        for bad in (1, 4, 99, '3', 3.5, None, True):
            with self.subTest(version=bad):
                data = minimal_doc(3)
                data['schema_version'] = bad
                v = one({'op': 'renderText', 'text': json.dumps(data), 'now': NOW})
                self.assertFalse(v['valid'])
                self.assertTrue(any('Unsupported schema_version' in e for e in v['errors']), v['errors'])

    def test_v3_fixtures_render(self):
        for name in V3_FIXTURES:
            with self.subTest(name=name):
                dom = self.render(name)
                self.assertNotIn('error-banner', dom['testids'])
                self.assertEqual(len(dom['testids']['char-row']), 2)
                self.assertIn('lockouts', dom['testids'])
                self.assertIn('schema v3', dom['text'])

    def test_lockouts_never_open_never_a_priority(self):
        for name in V3_FIXTURES:
            with self.subTest(name=name):
                m = self.model(name)
                pr = m['priorities_all']
                # Only the one explicit "pending" weekly row (Onyxia's Lair) is a weekly priority.
                self.assertEqual([(p['kind'], p['slug']) for p in pr if p['kind'] == 'weekly'],
                                 [('weekly', 'testa-ember')])
                self.assertNotIn('raid_lockouts', json.dumps(pr))
                self.assertNotIn('Molten Core', json.dumps(pr))
                for r in m['characters']:
                    self.assertNotIn('raid_lockouts', [i['item'] for i in r['weeklies']['items']])
                dom = self.render(name)
                self.assertNotIn('raid_lockouts', dom['text'])
                section = ' '.join(dom['testids']['lockouts'])
                self.assertNotIn('Weekly open', section)
                self.assertNotRegex(section, r'\b0 lockouts?\b')
                self.assertNotIn('pill-open', ''.join(dom['testids']['lockouts']))

    def test_no_writer(self):
        lk = self.model('latest_v3_no_writer.json')['lockouts']
        self.assertEqual((lk['status'], lk['label']), ('no_writer', 'No lockout writer'))
        self.assertEqual(lk['characters'], [])
        rows = self.model('latest_v3_no_writer.json')['characters']
        self.assertEqual([r['lockout_label'] for r in rows], ['No lockout writer'] * 2)
        section = ' '.join(self.render('latest_v3_no_writer.json')['testids']['lockouts'])
        self.assertIn('No lockout writer', section)
        self.assertNotIn('No lockouts', section)

    def test_unavailable(self):
        m = self.model('latest_v3_unavailable.json')
        lk = m['lockouts']
        self.assertEqual((lk['status'], lk['label']), ('unavailable', 'Lockouts unavailable'))
        by = {c['slug']: c for c in lk['characters']}
        self.assertEqual(by['testa-ember']['label'], 'Lockouts unavailable (links_only)')
        self.assertEqual(by['testb-stone']['label'], 'No lockouts')
        rows = {r['slug']: r for r in m['characters']}
        self.assertEqual(rows['testa-ember']['lockout_label'], 'Lockouts unavailable (links_only)')
        self.assertEqual(rows['testb-stone']['lockout_label'], 'No lockouts')
        dom = self.render('latest_v3_unavailable.json')
        self.assertIn('Lockouts unavailable (links_only)', dom['testids']['char-row'][0])
        self.assertIn('Lockouts unavailable', ' '.join(dom['testids']['lockouts']))

    def test_no_lockout(self):
        m = self.model('latest_v3_no_lockout.json')
        self.assertEqual((m['lockouts']['status'], m['lockouts']['label']), ('no_lockout', 'No lockouts'))
        self.assertEqual([r['lockout_label'] for r in m['characters']], ['No lockouts', 'No lockouts'])

    def test_locked(self):
        m = self.model('latest_v3_locked.json')
        lk = m['lockouts']
        self.assertEqual(lk['status'], 'locked')
        self.assertEqual(lk['label'], 'Locked: Molten Core')
        by = {c['slug']: c for c in lk['characters']}
        self.assertEqual(by['testa-ember']['label'], 'No lockouts')
        self.assertEqual(by['testb-stone']['label'], 'Locked: Molten Core (40 player)')
        self.assertEqual(by['testb-stone']['instances'],
                         [{'instance': 'Molten Core', 'mode': '40 player',
                           'encounters': ['Lucifron (2026-11-25 21:10)', 'Magmadar (2026-11-25 21:35)']}])
        rows = {r['slug']: r for r in m['characters']}
        self.assertEqual(rows['testb-stone']['lockout_label'], 'Locked: Molten Core (40 player)')
        section = ' '.join(self.render('latest_v3_locked.json')['testids']['lockouts'])
        for want in ('Locked: Molten Core', 'Lucifron (2026-11-25 21:10)', 'Magmadar (2026-11-25 21:35)',
                     'blizzard-api encounters/raids', '2026-11-26 09:30:00'):
            self.assertIn(want, section)

    def test_character_not_in_observation_is_unknown(self):
        data = fixture('latest_v3_locked.json')
        data['weekly_items']['lockouts']['characters'] = data['weekly_items']['lockouts']['characters'][1:]
        rows = {r['slug']: r for r in one({'op': 'model', 'data': data, 'now': NOW})['characters']}
        self.assertEqual(rows['testa-ember']['lockout_label'], 'Lockouts unknown')

    def test_v2_has_no_lockouts_view(self):
        m = one({'op': 'model', 'data': fixture('latest_rich.json'), 'now': NOW})
        self.assertIsNone(m['lockouts'])
        self.assertEqual({r['lockout_label'] for r in m['characters']}, {None})
        dom = one({'op': 'renderData', 'data': fixture('latest_rich.json'), 'now': NOW})['dom']
        self.assertNotIn('lockouts', dom['testids'])

    def test_malformed_v3_is_rejected(self):
        base = fixture('latest_v3_locked.json')

        def variant(fn):
            d = json.loads(json.dumps(base))
            fn(d['weekly_items']['lockouts'] if 'lockouts' in d['weekly_items'] else None, d)
            return json.dumps(d)

        def setk(k, v):
            return lambda lk, d: lk.__setitem__(k, v)

        def setc(k, v):
            return lambda lk, d: lk['characters'][1].__setitem__(k, v)

        cases = {
            'missing': (read(os.path.join(FIX, 'latest_v3_missing_lockouts.json')), 'weekly_items.lockouts'),
            'not-object': (variant(lambda lk, d: d['weekly_items'].__setitem__('lockouts', [])), 'weekly_items.lockouts'),
            'null': (variant(lambda lk, d: d['weekly_items'].__setitem__('lockouts', None)), 'weekly_items.lockouts'),
            'bad-status': (variant(setk('status', 'open')), 'weekly_items.lockouts.status'),
            'no-status': (variant(lambda lk, d: lk.pop('status')), 'weekly_items.lockouts.status'),
            'no-characters': (variant(lambda lk, d: lk.pop('characters')), 'weekly_items.lockouts.characters'),
            'characters-object': (variant(setk('characters', {})), 'weekly_items.lockouts.characters'),
            'character-not-object': (variant(setk('characters', ['x'])), 'weekly_items.lockouts.characters'),
            'character-bad-status': (variant(setc('status', 'no_writer')), 'weekly_items.lockouts.characters'),
            'character-lockouts-not-array': (variant(setc('lockouts', 'Molten Core')), 'weekly_items.lockouts.characters'),
        }
        vals = run_harness([{'op': 'renderText', 'text': t, 'now': NOW} for t, _ in cases.values()])
        for (name, (_, want)), v in zip(cases.items(), vals):
            with self.subTest(case=name):
                self.assertFalse(v['valid'])
                self.assertTrue(any(want in e for e in v['errors']), v['errors'])
                self.assertNotIn('char-row', v['dom']['testids'])

    def test_lockout_strings_render_as_text(self):
        data = fixture('latest_v3_locked.json')
        c = data['weekly_items']['lockouts']['characters'][1]
        c['lockouts'][0]['instance'] = XSS
        c['lockouts'][0]['encounters'][0]['name'] = '<script>alert(1)</script>'
        data['weekly_items']['lockouts']['source'] = XSS
        v = one({'op': 'renderText', 'text': json.dumps(data), 'now': NOW})
        self.assertTrue(v['valid'], v['errors'])
        self.assertIn(XSS, v['dom']['text'])
        for tag in ('img', 'script'):
            self.assertNotIn(tag, v['dom']['tags'])


LOCAL_SCHEMES = ('file', 'data', 'about', 'blob', 'chrome', 'chrome-extension', 'chrome-untrusted', 'devtools')
# Chrome's own background requests (update checks, time, account probes) have
# no requesting document: URL_REQUEST_START_JOB logs initiator "not an origin".
# Anything a document asked for has a real (or opaque "null") initiator and a
# network isolation key naming its site, "file://" for this page.
BROWSER_INITIATOR = 'not an origin'


def netlog_page_requests(path):
    """Parse a Chrome --log-net-log file (strict JSON) and return the
    non-local URL requests that a page initiated, or that cannot be shown
    to be browser-initiated. No host allowlist: who asked, not where to."""
    with open(path, encoding='utf-8') as f:
        log = json.load(f)
    names = {v: k for k, v in log['constants']['logEventTypes'].items()}
    sources = {v: k for k, v in log['constants']['logSourceType'].items()}
    phases = {v: k for k, v in log['constants']['logEventPhase'].items()}
    by_source = {}
    for ev in log['events']:
        src = ev.get('source') or {}
        if sources.get(src.get('type')) != 'URL_REQUEST':
            continue
        by_source.setdefault(src.get('id'), []).append(ev)
    flagged = []
    for evs in by_source.values():
        urls = {(ev.get('params') or {}).get('url') for ev in evs} - {None}
        remote = sorted(u for u in urls if urlsplit(u).scheme.lower() not in LOCAL_SCHEMES)
        if not remote:
            continue
        # The BEGIN phase carries the request params; the END phase only net_error.
        starts = [ev.get('params') or {} for ev in evs if names.get(ev.get('type')) == 'URL_REQUEST_START_JOB'
                  and phases.get(ev.get('phase')) == 'PHASE_BEGIN']
        browser = starts and all(
            p.get('initiator') == BROWSER_INITIATOR and 'file:' not in str(p.get('network_isolation_key', ''))
            for p in starts)
        if not browser:
            flagged.extend(remote)
    return sorted(set(flagged))


CAPTURE = """<script>
window.__wpErrors = [];
window.addEventListener('error', function (e) { window.__wpErrors.push('error: ' + e.message); });
window.addEventListener('unhandledrejection', function (e) { window.__wpErrors.push('rejection: ' + e.reason); });
document.addEventListener('securitypolicyviolation', function (e) {
  window.__wpErrors.push('csp: ' + e.violatedDirective + ' ' + e.blockedURI);
});
</script>"""

SCENARIOS = """<script>
(function () {
  var out = {};
  var api = window.WaypointPreview;
  var app = document.getElementById('app');
  out.initial = app.textContent;
  document.getElementById('load-sample').click();
  out.afterSample = app.textContent;
  out.sampleRows = app.querySelectorAll('[data-testid="char-row"]').length;
  out.sampleError = app.querySelectorAll('[data-testid="error-banner"]').length;
  out.dataAge = (app.querySelector('[data-testid="data-age"]') || {}).textContent || null;
  api.showText('{"schema_version": 2,', Date.parse('2026-11-26T22:30:00Z'));
  out.invalid = (app.querySelector('[data-testid="error-banner"]') || {}).textContent || null;
  api.showText('{"schema_version": 1}', Date.parse('2026-11-26T22:30:00Z'));
  out.v1 = (app.querySelector('[data-testid="error-banner"]') || {}).textContent || null;
  var data = JSON.parse(document.getElementById('sample-data').textContent);
  data.characters.forEach(function (c) { c.name = '<img src=x onerror="window.__xss=1">'; });
  data.latest_snapshots.forEach(function (c) { c.name = '<img src=x onerror="window.__xss=1">'; });
  api.showText(JSON.stringify(data), Date.parse('2026-11-26T22:30:00Z'));
  out.xssImgs = document.querySelectorAll('img').length;
  out.xssText = app.textContent.indexOf('<img src=x') !== -1;
  out.xssFired = !!window.__xss;
  out.resources = performance.getEntriesByType('resource').map(function (r) { return r.name; });
  out.errors = window.__wpErrors.slice();
  var pre = document.createElement('pre');
  pre.id = 't-results';
  pre.textContent = JSON.stringify(out);
  document.body.appendChild(pre);
})();
</script>"""


# Real file picker ("change") and drop paths, plus the stale-read race (m5).
# FileReader is wrapped only to count finished reads, so the script knows
# when the page's own load handler has run.
FILE_SCENARIOS = """<script>
(function () {
  var out = {};
  var app = document.getElementById('app');
  var input = document.getElementById('file-input');
  // Event-driven waits (no polling timers), so waiting on real file I/O does
  // not burn Chrome's virtual-time budget.
  var Real = window.FileReader, done = 0, waiters = [];
  function settle() {
    // Take the due waiters out before calling them; a callback may add more.
    var due = waiters.filter(function (w) { return done >= w.k; });
    waiters = waiters.filter(function (w) { return done < w.k; });
    due.forEach(function (w) { w.cb(); });
  }
  window.FileReader = function () {
    var r = new Real();
    // loadend fires after the page's own load handler has rendered.
    r.addEventListener('loadend', function () { done += 1; settle(); });
    return r;
  };
  function n(id) { return app.querySelectorAll('[data-testid="' + id + '"]').length; }
  function has(s) { return app.textContent.indexOf(s) !== -1; }
  function waitReads(k, cb) { waiters.push({ k: k, cb: cb }); settle(); }
  function file(text, name) { return new File([text], name, { type: 'application/json' }); }
  function pick(f) {
    var dt = new DataTransfer();
    dt.items.add(f);
    input.files = dt.files;
    input.dispatchEvent(new Event('change', { bubbles: true }));
  }
  // Written after every step, so a stalled step still shows how far it got.
  function report(step) {
    out.step = step;
    out.errors = window.__wpErrors.slice();
    out.resources = performance.getEntriesByType('resource').map(function (r) { return r.name; });
    var pre = document.getElementById('t-results') || document.body.appendChild(document.createElement('pre'));
    pre.id = 't-results';
    pre.textContent = JSON.stringify(out);
  }
  function finish() { report('done'); }
  window.addEventListener('error', function () { report('error'); });
  var sample = document.getElementById('sample-data').textContent;
  report('start');
  pick(file(sample, 'picked.json'));
  report('picked');
  waitReads(1, function () {
    out.change = { rows: n('char-row'), err: n('error-banner'), sample: n('sample-banner'),
                   name: has('File: picked.json'), inputCleared: input.value === '' };
    var dt = new DataTransfer();
    dt.items.add(file(__V3__, 'dropped.json'));
    document.dispatchEvent(new DragEvent('drop', { dataTransfer: dt, bubbles: true, cancelable: true }));
    waitReads(2, function () {
      out.drop = { rows: n('char-row'), err: n('error-banner'), lockouts: n('lockouts'),
                   name: has('File: dropped.json'), locked: has('Locked: Molten Core') };
      // Race: a file read starts, then "Load sample" is clicked before it finishes.
      pick(file('{"schema_version": 1}', 'stale.json'));
      document.getElementById('load-sample').click();
      waitReads(3, function () {
        out.raceSample = { sample: n('sample-banner'), err: n('error-banner'), stale: has('stale.json') };
        // Race: two picks in a row; only the newer one may render.
        pick(file('{"schema_version": 99}', 'older.json'));
        pick(file(sample, 'newer.json'));
        waitReads(5, function () {
          out.raceFiles = { err: n('error-banner'), newer: has('File: newer.json'), rows: n('char-row') };
          finish();
        });
      });
    });
  });
})();
</script>"""


@unittest.skipUnless(CHROME, 'google-chrome not installed')
class HeadlessChromeOffline(unittest.TestCase):
    """file:// render with DNS mapped to nowhere. Chrome's own headless mode
    uses a throwaway profile when no --user-data-dir is given; on POSIX it gets
    a short TMPDIR from chrome_tmpdir() so its SingletonSocket path fits."""

    def chrome(self, path, netlog):
        args = [CHROME, '--headless=new', '--no-sandbox', '--disable-gpu', '--no-first-run',
                '--disable-background-networking', '--disable-component-update', '--disable-sync',
                '--disable-default-apps', '--disable-extensions', '--host-resolver-rules=MAP * ~NOTFOUND',
                '--enable-logging=stderr', '--v=0', f'--log-net-log={netlog}', '--virtual-time-budget=3000',
                '--dump-dom', 'file://' + path]
        with chrome_tmpdir() as tmp:
            env = None if tmp is None else dict(os.environ, TMPDIR=tmp)
            proc = subprocess.run(args, capture_output=True, text=True, timeout=90, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        return proc.stdout, proc.stderr

    def assert_offline(self, stderr, netlog):
        console = [l for l in stderr.splitlines() if ':CONSOLE' in l]
        self.assertEqual(console, [], 'console output / CSP violations')
        self.assertEqual(netlog_page_requests(netlog), [], 'non-file requests from the page')

    def test_netlog_check_catches_page_requests(self):
        # Canary without the CSP: the page asks for an image and a fetch. DNS is
        # mapped to nowhere (and .invalid never resolves), so nothing leaves the box.
        canary = os.path.join(self.tmp, 'canary.html')
        with open(canary, 'w', encoding='utf-8') as f:
            f.write('<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>'
                    '<img src="http://wp-canary-img.invalid/x.png">'
                    '<script>fetch("https://wp-canary-fetch.invalid/y.json").catch(function () {});</script>'
                    '</body></html>')
        netlog = os.path.join(self.tmp, 'canary-net.json')
        self.chrome(canary, netlog)
        flagged = netlog_page_requests(netlog)
        self.assertIn('http://wp-canary-img.invalid/x.png', flagged)
        self.assertIn('https://wp-canary-fetch.invalid/y.json', flagged)
        # Chrome's own background traffic in the same log is not flagged.
        self.assertFalse([u for u in flagged if 'canary' not in u], flagged)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='wp-preview-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_plain_file_renders_empty_state(self):
        netlog = os.path.join(self.tmp, 'net.json')
        dom, err = self.chrome(PREVIEW, netlog)
        self.assertIn('id="app"', dom)
        self.assertIn('Open a latest.json', dom)
        self.assertNotIn('data-testid="error-banner"', dom)
        self.assert_offline(err, netlog)

    def test_sample_button_and_scenarios_in_real_dom(self):
        page = html_text()
        page = page.replace('</head>', CAPTURE + '\n</head>', 1).replace('</body>', SCENARIOS + '\n</body>', 1)
        path = os.path.join(self.tmp, 'preview-under-test.html')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(page)
        netlog = os.path.join(self.tmp, 'net.json')
        dom, err = self.chrome(path, netlog)
        m = re.search(r'<pre id="t-results">([\s\S]*?)</pre>', dom)
        self.assertIsNotNone(m, dom[-2000:])
        out = json.loads(htmllib.unescape(m.group(1)))
        self.assertIn('Open a latest.json', out['initial'])
        self.assertEqual(out['sampleRows'], 3)
        self.assertEqual(out['sampleError'], 0)
        self.assertIn('Sample data', out['afterSample'])
        self.assertTrue(out['dataAge'].startswith('Data age: '))
        self.assertIn('not valid JSON', out['invalid'])
        self.assertIn('Unsupported schema_version: 1', out['v1'])
        self.assertEqual(out['xssImgs'], 0)
        self.assertTrue(out['xssText'])
        self.assertFalse(out['xssFired'])
        self.assertEqual(out['resources'], [])
        self.assertEqual(out['errors'], [])
        self.assert_offline(err, netlog)

    def test_file_picker_drop_and_stale_read_race(self):
        page = html_text()
        v3 = json.dumps(read(os.path.join(FIX, 'latest_v3_locked.json')))
        page = (page.replace('</head>', CAPTURE + '\n</head>', 1)
                .replace('</body>', FILE_SCENARIOS.replace('__V3__', v3) + '\n</body>', 1))
        path = os.path.join(self.tmp, 'preview-files-under-test.html')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(page)
        netlog = os.path.join(self.tmp, 'net.json')
        dom, err = self.chrome(path, netlog)
        m = re.search(r'<pre id="t-results">([\s\S]*?)</pre>', dom)
        self.assertIsNotNone(m, dom[-2000:])
        out = json.loads(htmllib.unescape(m.group(1)))
        self.assertEqual((out['step'], out['errors']), ('done', []), out)
        self.assertEqual(out['change'], {'rows': 3, 'err': 0, 'sample': 0, 'name': True, 'inputCleared': True})
        self.assertEqual(out['drop'], {'rows': 2, 'err': 0, 'lockouts': 1, 'name': True, 'locked': True})
        # The stale read finished after "Load sample" and must not replace it.
        self.assertEqual(out['raceSample'], {'sample': 1, 'err': 0, 'stale': False})
        self.assertEqual(out['raceFiles'], {'err': 0, 'newer': True, 'rows': 3})
        self.assertEqual(out['resources'], [])
        self.assertEqual(out['errors'], [])
        self.assert_offline(err, netlog)


@unittest.skipIf(os.name == 'nt', 'the AF_UNIX socket path limit is POSIX-only')
@unittest.skipUnless(os.path.isdir('/tmp') and os.access('/tmp', os.W_OK | os.X_OK), 'no writable /tmp')
class ChromeTmpdir(unittest.TestCase):
    """chrome_tmpdir() keeps Chrome's SingletonSocket path short under a long TMPDIR. No Chrome needed."""

    def setUp(self):
        for p in (mock.patch.dict(os.environ), mock.patch.object(tempfile, 'tempdir', None)):
            p.start()
            self.addCleanup(p.stop)

    def use_tmpdir(self, prefix):
        d = tempfile.mkdtemp(prefix=prefix, dir='/tmp')
        self.addCleanup(shutil.rmtree, d, True)
        os.environ['TMPDIR'] = d
        tempfile.tempdir = None  # gettempdir() re-reads TMPDIR
        self.assertEqual(tempfile.gettempdir(), d)
        return d

    def test_long_tmpdir_falls_back_to_short_tmp(self):
        # 'é' * 25: under 100 characters for the socket path but over 100 bytes.
        for prefix in ('kgc-long-' + 'x' * 90, 'é' * 25):
            with self.subTest(prefix=prefix[:12]):
                if not prefix.isascii() and sys.getfilesystemencoding().lower() not in ('utf-8', 'utf8'):
                    self.skipTest('filesystem encoding is not UTF-8')
                long_dir = self.use_tmpdir(prefix)
                self.assertGreaterEqual(len(long_dir), 90 if prefix.isascii() else 30)
                with chrome_tmpdir() as d:
                    self.assertTrue(os.path.isdir(d))
                    self.assertEqual(os.path.dirname(d), '/tmp')
                    self.assertTrue(os.path.basename(d).startswith('kgc-'))
                    for sock in (os.path.join(d, 'SingletonSocket'),
                                 os.path.join(d, 'com.google.Chrome.123456', 'SingletonSocket')):
                        self.assertLessEqual(len(os.fsencode(sock)), 100, sock)
                self.assertFalse(os.path.exists(d))

    def test_short_tmpdir_used_directly_and_cleaned_on_error(self):
        short = self.use_tmpdir('kgc-s')
        with self.assertRaises(RuntimeError), chrome_tmpdir() as d:
            self.assertEqual(os.path.dirname(d), short)
            raise RuntimeError('chrome failed')
        self.assertFalse(os.path.exists(d))

    def test_chrome_gets_short_tmpdir_and_cleans_up_on_timeout(self):
        self.use_tmpdir('kgc-long-' + 'x' * 90)
        before, seen = dict(os.environ), {}

        def fake_run(args, **kw):
            seen['tmp'] = kw['env']['TMPDIR']
            seen['existed'] = os.path.isdir(seen['tmp'])
            raise subprocess.TimeoutExpired(args, 90)
        with mock.patch.object(subprocess, 'run', fake_run), self.assertRaises(subprocess.TimeoutExpired):
            HeadlessChromeOffline('chrome').chrome(PREVIEW, 'net.json')
        self.assertTrue(seen['existed'])
        self.assertLessEqual(len(os.fsencode(os.path.join(seen['tmp'], 'SingletonSocket'))), 100)
        self.assertFalse(os.path.exists(seen['tmp']))
        self.assertEqual(dict(os.environ), before)


class ChromeTmpdirWindows(unittest.TestCase):
    def test_chrome_command_unchanged_on_windows(self):
        seen = {}

        def fake_run(args, **kw):
            seen.update(args=args, env=kw.get('env'))
            return subprocess.CompletedProcess(args, 0, '', '')
        with mock.patch.object(os, 'name', 'nt'), mock.patch.object(subprocess, 'run', fake_run):
            with chrome_tmpdir() as d:
                self.assertIsNone(d)
            HeadlessChromeOffline('chrome').chrome(PREVIEW, 'net.json')
        self.assertIsNone(seen['env'])
        self.assertFalse([a for a in seen['args'] if str(a).startswith('--user-data-dir')])


if __name__ == '__main__':
    unittest.main()
