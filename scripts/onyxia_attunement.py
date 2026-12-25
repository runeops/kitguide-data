#!/usr/bin/env python3
"""Onyxia attunement quest ids and progress for Waypoint.

Chain names and order come from Blizzard's 20 Oct 2026 raid overview:
https://worldofwarcraft.blizzard.com/en-us/news/24303009

Id sources, checked 2026-11-23:
  - Warcraft Forever official connector has no quest dataset.
  - Everloot / WoW Forever KB had no observed or catalog record for
    these quest names or a Forever id map.
  - Well-known Classic (Vanilla) quest ids are used for every step
    that existed in Classic, and are marked verified=False.
  - "Blood and Thunder" (Horde opener named in the Blizzard post) has
    no Classic id. Forever community databases (wowhelm, Icy Veins,
    Jigma) list it as 98325. That id is also marked verified=False.

Do not treat these ids as confirmed Forever facts.
"""
from __future__ import annotations

BLIZZARD_RAID_OVERVIEW = 'https://worldofwarcraft.blizzard.com/en-us/news/24303009'


def _step(name, qid, *, verified=False, source='classic'):
    return {'name': name, 'id': qid, 'verified': verified, 'source': source}


# Alliance: Dragonkin Menace, six "The True Masters", then Windsor through Drakefire Amulet.
ALLIANCE_STEPS = [
    _step('Dragonkin Menace', 4182),
    _step('The True Masters', 4183),
    _step('The True Masters', 4184),
    _step('The True Masters', 4185),
    _step('The True Masters', 4186),
    _step('The True Masters', 4223),
    _step('The True Masters', 4224),
    _step('Marshal Windsor', 4241),
    _step('Abandoned Hope', 4242),
    _step('A Crumpled Up Note', 4264),
    _step('A Shred of Hope', 4282),
    _step('Jail Break!', 4322),
    _step('Stormwind Rendezvous', 6402),
    _step('The Great Masquerade', 6403),
    _step('The Dragon\'s Eye', 6501),
    _step('Drakefire Amulet', 6502),
]

# Horde: Blizzard opener "Blood and Thunder", then the Classic Goretooth/Rexxar chain.
HORDE_STEPS = [
    _step('Blood and Thunder', 98325, source='forever-community'),
    _step("Warlord's Command", 4903),
    _step("Eitrigg's Wisdom", 4941),
    _step('For the Horde!', 4974),
    _step('What the Wind Carries', 6566),
    _step('The Champion of the Horde', 6567),
    _step('The Testament of Rexxar', 6568),
    _step('Oculus Illusions', 6569),
    _step('Emberstrife', 6570),
    _step('The Test of Skulls', 6582),  # Scryer
    _step('The Test of Skulls', 6583),  # Somnus
    _step('The Test of Skulls', 6584),  # Chronalis
    _step('The Test of Skulls', 6585),  # Axtroz
    _step('Ascension...', 6601),
    _step('Blood of the Black Dragon Champion', 6602),
]

CHAINS = {'alliance': ALLIANCE_STEPS, 'horde': HORDE_STEPS}

ALL_ATTUNE_IDS = frozenset(s['id'] for steps in CHAINS.values() for s in steps if s['id'] is not None)

UNVERIFIED_IDS = {s['id']: s for steps in CHAINS.values() for s in steps if s['id'] is not None and not s['verified']}


def completed_quest_ids(docs_or_body):
    """Return a set of completed quest ids, or None if the subdoc was not fetched."""
    if docs_or_body is None:
        return None
    body = docs_or_body.get('quests/completed', docs_or_body) if isinstance(docs_or_body, dict) else None
    if body is None:
        return None
    if 'quests/completed' in (docs_or_body or {}) and docs_or_body.get('quests/completed') is None:
        return None
    quests = body.get('quests') if isinstance(body, dict) else None
    if quests is None and isinstance(body, dict) and 'quests' not in body and 'quests/completed' not in docs_or_body:
        # docs without the key means unknown; a body that is the subdoc uses 'quests'
        if 'quests/completed' not in docs_or_body:
            # if this is already the sub-document
            quests = body.get('quests')
    if not isinstance(body, dict):
        return None
    if 'quests' not in body:
        # distinguish missing subdoc (handled by caller) from empty
        return set()
    quests = body.get('quests')
    if quests is not None and not isinstance(quests, list):
        return None  # a malformed quests value is unknown, never an empty (zero) set
    ids = set()
    for item in quests or []:
        qid = _quest_id(item)
        if qid is not None:
            ids.add(qid)
    return ids


def _quest_id(item):
    """The one total id reader for quests/completed elements: an exact int id, else None."""
    qid = item.get('id') if isinstance(item, dict) else item
    return qid if type(qid) is int else None


def slim_completed_quests(body):
    """Keep only Onyxia attunement quests from a quests/completed payload."""
    if not isinstance(body, dict):
        return {'quests': []}
    kept = []
    seen = set()
    quests = body.get('quests')
    for item in quests if isinstance(quests, list) else []:
        qid = _quest_id(item)
        if qid is None:
            continue
        name = item.get('name') if isinstance(item, dict) else None
        if qid in ALL_ATTUNE_IDS and qid not in seen:
            kept.append({'id': qid, 'name': name} if type(name) is str else {'id': qid})
            seen.add(qid)
    return {'quests': sorted(kept, key=lambda x: x['id'])}


def _faction_key(faction):
    if not faction:
        return None
    f = faction.lower()
    if f.startswith('alliance'):
        return 'alliance'
    if f.startswith('horde'):
        return 'horde'
    return None


def _chain_for(completed, faction):
    key = _faction_key(faction)
    if key:
        return key
    if not completed:
        return None
    for name, steps in CHAINS.items():
        ids = {s['id'] for s in steps if s['id'] is not None}
        if completed & ids:
            return name
    return None


def progress(completed_ids, faction=None):
    """Build the compact attunement object, or None if completed quests are unknown."""
    if completed_ids is None:
        return None
    chain = _chain_for(completed_ids, faction)
    if chain is None:
        return {'chain': None, 'steps_done': 0, 'total': None, 'last_step': None}
    steps = CHAINS[chain]
    done_steps = [s for s in steps if s['id'] is not None and s['id'] in completed_ids]
    last = done_steps[-1] if done_steps else None
    last_step = None
    if last:
        last_step = {'id': last['id'], 'name': last['name'], 'unverified': not last['verified']}
    return {
        'chain': chain,
        'steps_done': len(done_steps),
        'total': len(steps),
        'last_step': last_step,
    }


def attunement_from_docs(docs, faction=None):
    if docs is None or 'quests/completed' not in docs:
        return None
    body = docs.get('quests/completed')
    if body is None:
        return None
    return progress(completed_quest_ids(body), faction)


# T-008: what the export and the daily report show. Stored rows keep the raw
# progress() object (evidence); display() is applied when reading them, so old
# rows holding the false zero "0 of 16" are shown as unknown too.
UNKNOWN_REASON = ('Forever attunement quest ids are not verified from a cited source '
                  '(Classic ids plus one community id), so a count of matched steps, '
                  'including 0, is not progress. Practical check: Drakefire Amulet (item 16309) in bags/bank.')


def _chain_verified(chain):
    steps = CHAINS.get(chain) or []
    return bool(steps) and all(s['verified'] for s in steps)


def display(att):
    """Raw progress() object -> display object. None (quests not fetched) stays None.

    While any step id of the chain is unverified: {'status': 'unknown', 'reason',
    'chain', 'unverified_match': {'steps_matched', 'chain_length', 'last_step'}};
    no steps_done/total, so nothing can render "0 of 16". A fully verified chain gives
    status not_started / in_progress / complete with steps_done and total.
    Idempotent: an object that already has a status is returned unchanged."""
    if att is None:
        return None
    if not isinstance(att, dict):
        return {'status': 'unknown', 'reason': UNKNOWN_REASON, 'chain': None, 'unverified_match': None}
    chain = att.get('chain')
    if 'status' in att:
        # Already a display object. Trust it only if it is unknown or its chain is verified.
        if att.get('status') == 'unknown' or _chain_verified(chain):
            return att
        att = {'chain': chain, 'steps_done': att.get('steps_done'), 'total': att.get('total'),
               'last_step': att.get('last_step')}
    if chain is None or not _chain_verified(chain):
        return {
            'status': 'unknown',
            'reason': UNKNOWN_REASON,
            'chain': chain,
            'unverified_match': {
                'steps_matched': att.get('steps_done'),
                'chain_length': att.get('total'),
                'last_step': att.get('last_step'),
            },
        }
    done, total = att.get('steps_done') or 0, att.get('total')
    status = 'complete' if total and done >= total else ('in_progress' if done else 'not_started')
    return {'status': status, 'reason': None, 'chain': chain, 'steps_done': done, 'total': total,
            'last_step': att.get('last_step')}


def label(att):
    """Short console form for scripts/blizzard_pull.py: 'attune ?' (not fetched),
    'attune unknown' (unverified ids), or 'attune in_progress 3/16' once verified."""
    out = display(att)
    if out is None:
        return 'attune ?'
    if out['status'] == 'unknown':
        return 'attune unknown'
    return f"attune {out['status']} {out['steps_done']}/{out['total']}"
