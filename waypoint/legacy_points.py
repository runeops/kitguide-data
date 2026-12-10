"""Legacy points from the committed allowlist config/legacy_points.json (box only, not in the PC bundle).

legacy_count means Legacy POINTS earned: the sum of points over the completed Legacy-catalog ids on the
points table, never the number of ids. zero_point_ids (zone exploration) count 0 and are not listed. A
completed catalog id on neither table is unknown: score() raises LegacyPointsError naming the ids only, and
the caller reports unknown (None). Error texts are fixed: never a path or a name.
"""
import json
import os

from . import guarded_fs

DEFAULT_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config', 'legacy_points.json')
KEYS = {'format', 'version', 'source', 'points', 'zero_point_ids'}
UNREADABLE_TEXT = 'legacy points allowlist: missing or not valid JSON'
INVALID_TEXT = 'legacy points allowlist: not format kitguide-legacy-points version 1 with valid ids and points'
BAD_ID_TEXT = 'stored Legacy entry has an id that is not a number'
UNKNOWN_TEXT = 'Legacy achievement id(s) on neither the points nor the zero-point list of the allowlist'
FIXED_TEXTS = (UNREADABLE_TEXT, INVALID_TEXT)


class LegacyPointsError(ValueError):
    def __init__(self, text, ids=()):
        super().__init__(text)
        self.ids = list(ids)


def _pairs(pairs):  # a duplicate JSON key would silently keep one value
    if len({k for k, _ in pairs}) != len(pairs): raise LegacyPointsError(INVALID_TEXT)
    return dict(pairs)


def load(path=None):
    """Read and validate the allowlist: {'points': {id: points}, 'zero_point_ids': frozenset}."""
    try:
        with guarded_fs.open(path or DEFAULT_PATH, encoding='utf-8', what='legacy points allowlist') as fh:
            d = json.load(fh, object_pairs_hook=_pairs)
    except (OSError, ValueError) as e:
        raise e if isinstance(e, LegacyPointsError) else LegacyPointsError(UNREADABLE_TEXT) from None
    ok = (isinstance(d, dict) and set(d) == KEYS and d['format'] == 'kitguide-legacy-points' and d['version'] == 1
          and type(d['version']) is int and isinstance(d['source'], str) and isinstance(d['points'], dict)
          and isinstance(d['zero_point_ids'], list))
    pts = {int(k): v for k, v in d['points'].items() if k.isascii() and k.isdigit() and str(int(k)) == k} if ok else {}
    zero = d['zero_point_ids'] if ok else []
    is_id = lambda i: type(i) is int and i >= 61000  # noqa: E731
    if not (ok and len(pts) == len(d['points']) and all(is_id(i) and type(p) is int and p >= 1 for i, p in pts.items())
            and all(map(is_id, zero)) and len(set(zero)) == len(zero) and not set(zero) & set(pts)):
        raise LegacyPointsError(INVALID_TEXT)
    return {'points': pts, 'zero_point_ids': frozenset(zero)}


def score(done_ids, table):
    """(sorted point-awarding ids, points earned) for completed Legacy-catalog ids; unknown ids raise."""
    done = set(done_ids)
    unknown = sorted(done - set(table['points']) - set(table['zero_point_ids']))
    if unknown: raise LegacyPointsError(f"{UNKNOWN_TEXT}: {', '.join(map(str, unknown))}", unknown)
    ids = sorted(done & set(table['points']))
    return ids, sum(table['points'][i] for i in ids)


def score_entries(done, table):
    """score() for a stored extra_json legacy_completed list (entries with an id; others skipped as before)."""
    try:
        ids = [int(x['id']) for x in done if isinstance(x, dict) and x.get('id') is not None]
    except (TypeError, ValueError):
        raise LegacyPointsError(BAD_ID_TEXT) from None
    return score(ids, table)
