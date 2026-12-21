"""Legacy points from the committed allowlist config/legacy_points.json (box only, not in the PC bundle).

legacy_count means Legacy POINTS earned: 1 per challenge (version 2: 65, two ids each, Onyxia 684) with either id
completed. The old flat version 1 file is rejected loudly. zero_point_ids (zone exploration) count 0, not listed. A
completed catalog id on neither table is unknown: score() raises LegacyPointsError naming the ids only, and
the caller reports unknown (None). Error texts are fixed: never a path or a name.
"""
import json
import os

from . import guarded_fs

DEFAULT_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config', 'legacy_points.json')
KEYS = {'format', 'version', 'source', 'challenges', 'zero_point_ids'}
CATEGORIES = {'Classes', 'Tradeskills', 'Player vs. Player', 'Adventure', 'Dungeons', 'Raids'}
UNREADABLE_TEXT = 'legacy points allowlist: missing or not valid JSON'
INVALID_TEXT = 'legacy points allowlist: not format kitguide-legacy-challenges version 2 with 65 valid challenges'
OLD_FORMAT_TEXT = 'legacy points allowlist: old flat format (version 1); must be kitguide-legacy-challenges version 2'
BAD_ID_TEXT = 'stored Legacy entry has an id that is not a number'
UNKNOWN_TEXT = 'Legacy achievement id(s) on neither the points nor the zero-point list of the allowlist'
FIXED_TEXTS = (UNREADABLE_TEXT, INVALID_TEXT, OLD_FORMAT_TEXT)


class LegacyPointsError(ValueError):
    def __init__(self, text, ids=()):
        super().__init__(text)
        self.ids = list(ids)


def _pairs(pairs):  # a duplicate JSON key would silently keep one value
    if len({k for k, _ in pairs}) != len(pairs): raise LegacyPointsError(INVALID_TEXT)
    return dict(pairs)


def load(path=None):
    """Read and validate the allowlist: {'points': {id: 1}, 'zero_point_ids': frozenset, 'challenge': {id: index}}."""
    try:
        with guarded_fs.open(path or DEFAULT_PATH, encoding='utf-8', what='legacy points allowlist') as fh:
            d = json.load(fh, object_pairs_hook=_pairs)
    except guarded_fs.CredentialPathDenied: raise
    except (OSError, ValueError) as e:
        raise e if isinstance(e, LegacyPointsError) else LegacyPointsError(UNREADABLE_TEXT) from None
    if isinstance(d, dict) and ('points' in d or d.get('format') == 'kitguide-legacy-points'):
        raise LegacyPointsError(OLD_FORMAT_TEXT)  # never read the old flat list as challenges
    ok = (isinstance(d, dict) and set(d) == KEYS and d['format'] == 'kitguide-legacy-challenges' and d['version'] == 2
          and type(d['version']) is int and isinstance(d['source'], str) and isinstance(d['challenges'], list)
          and isinstance(d['zero_point_ids'], list) and len(d['challenges']) == 65)
    chs = d['challenges'] if ok else []
    zero = d['zero_point_ids'] if ok else []
    is_id = lambda i: type(i) is int and i >= 1  # noqa: E731  (684, Onyxia, is below 61000)
    ok = ok and all(isinstance(c, dict) and set(c) == {'category', 'ids'} and isinstance(c['category'], str)
                    and c['category'] in CATEGORIES and isinstance(c['ids'], list) and len(c['ids']) == 2
                    and all(map(is_id, c['ids'])) for c in chs)
    of = {i: n for n, c in enumerate(chs) for i in c['ids']} if ok else {}
    if not (ok and len(of) == sum(len(c['ids']) for c in chs) and all(map(is_id, zero))
            and len(set(zero)) == len(zero) and not set(zero) & set(of)):
        raise LegacyPointsError(INVALID_TEXT)
    return {'points': dict.fromkeys(of, 1), 'zero_point_ids': frozenset(zero), 'challenge': of}


def score(done_ids, table):
    """(sorted point-awarding ids, points earned) for completed Legacy-catalog ids; unknown ids raise."""
    done = set(done_ids)
    unknown = sorted(done - set(table['points']) - set(table['zero_point_ids']))
    if unknown: raise LegacyPointsError(f"{UNKNOWN_TEXT}: {', '.join(map(str, unknown))}", unknown)
    ids = sorted(done & set(table['points']))
    return ids, sum({table.get('challenge', {}).get(i, i): table['points'][i] for i in ids}.values())  # once each


def score_entries(done, table):
    """score() for a stored extra_json legacy_completed list (entries with an id; others skipped as before)."""
    try:
        ids = [int(x['id']) for x in done if isinstance(x, dict) and x.get('id') is not None]
    except (TypeError, ValueError):
        raise LegacyPointsError(BAD_ID_TEXT) from None
    return score(ids, table)
