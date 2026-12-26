"""Missing vendor recipes per alt (LED-48, Ring 1 Coach, D-035): which endgame-relevant vendor recipes this character does
not know yet, sold in the zone it is leveling in or a neighboring zone, for its faction.

Pure, deterministic and offline: every input is passed in as typed data. Standard library only; no file, network,
subprocess, environment or wall-clock use (ages use only the caller's timezone-aware ``now``). A later wiring slice loads
the vendor catalog and each alt's known recipe ids.

Honest unknowns (KITGUIDE section 3 rule 10): ``known_recipe_ids=None``, or no snapshot for the alt and a recipe's
profession, never means "knows nothing". That profession emits no entries and is listed in ``unknown_characters``
(profession None when the alt has no snapshot at all). ``frozenset()`` is a real snapshot: matching recipes are missing.

Status: ``zone_unknown`` when ``alt.zone`` is None or blank (nothing is returned, never the whole catalog); otherwise
``known_recipes_unavailable`` when nothing matched and ``unknown_characters`` is non-empty; otherwise ``ok``.

Sort: proximity ``current`` before ``nearby``, then zone, profession, name (case-insensitive, trimmed), recipe_id, then
the exact text, vendor_name and the remaining fields, so the order is total and independent of input order. Identical
entries are emitted once. At most ``max_results`` entries (D-035 16 KB cap); ``total_matches`` counts all before the cap.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Optional, Tuple

FACTIONS = ("Alliance", "Horde", "Neutral")
UNAVAILABLE = "known_recipes_unavailable"
_TS = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)")


def _norm(text):
    return text.strip().casefold()


def _text(value, name, blank_ok=False):
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a str, got {type(value).__name__}")
    if not blank_ok and not value.strip():
        raise ValueError(f"{name} must not be blank")
    return value


def _int(value, name, minimum):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an int >= {minimum}, got {value!r}")
    return value


def _bool(value, name):
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {value!r}")
    return value


def _timestamp(value, name):
    """ISO-8601 UTC ('Z' or '+00:00'); returns the aware datetime. Naive, other offsets and bad dates raise."""
    if not isinstance(value, str) or not _TS.fullmatch(value):
        raise ValueError(f"{name} must be an ISO-8601 UTC timestamp ending in Z or +00:00, got {value!r}")
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError as exc:
        raise ValueError(f"{name} is not a valid date and time: {value!r}") from exc


def _set(obj, name, value):
    object.__setattr__(obj, name, value)


@dataclass(frozen=True)
class VendorRecipe:
    recipe_id: int
    name: str
    profession: str
    min_skill: Optional[int]
    vendor_name: str
    zone: str
    coords: Optional[Tuple[float, float]]
    faction: str
    limited_supply: bool
    endgame_relevant: bool
    source: str
    observed_at: str

    def __post_init__(self):
        _int(self.recipe_id, "recipe_id", 1)
        _text(self.name, "name")
        _text(self.profession, "profession")
        _text(self.source, "source")
        _text(self.vendor_name, "vendor_name", blank_ok=True)
        _text(self.zone, "zone", blank_ok=True)
        if self.min_skill is not None:
            _int(self.min_skill, "min_skill", 0)
        if self.coords is not None:
            if not isinstance(self.coords, (tuple, list)) or len(self.coords) != 2:
                raise ValueError(f"coords must be None or two numbers, got {self.coords!r}")
            for c in self.coords:
                if isinstance(c, bool) or not isinstance(c, (int, float)) or not math.isfinite(c) or not 0 <= c <= 100:
                    raise ValueError(f"coords must be finite numbers within 0..100, got {self.coords!r}")
            _set(self, "coords", tuple(float(c) + 0.0 for c in self.coords))  # + 0.0 turns -0.0 into 0.0
        if self.faction not in FACTIONS:
            raise ValueError(f"faction must be one of {FACTIONS}, got {self.faction!r}")
        _bool(self.limited_supply, "limited_supply")
        _bool(self.endgame_relevant, "endgame_relevant")
        _timestamp(self.observed_at, "observed_at")


@dataclass(frozen=True)
class CharacterKnownRecipes:
    character: str
    profession: str
    known_recipe_ids: Optional[frozenset]
    source: str
    observed_at: Optional[str] = None

    def __post_init__(self):
        _text(self.character, "character")
        _text(self.profession, "profession")
        _text(self.source, "source")
        ids = self.known_recipe_ids
        if ids is not None:
            if not isinstance(ids, (set, frozenset, list, tuple)):
                raise ValueError(f"known_recipe_ids must be None or a set, list or tuple of ids, got {type(ids).__name__}")
            for rid in ids:
                _int(rid, "known_recipe_ids item", 1)
            _set(self, "known_recipe_ids", frozenset(ids))
        if self.observed_at is not None:
            _timestamp(self.observed_at, "observed_at")


@dataclass(frozen=True)
class AltContext:
    character: str
    faction: str
    zone: Optional[str] = None
    neighboring_zones: Tuple[str, ...] = ()

    def __post_init__(self):
        _text(self.character, "character")
        if self.faction not in FACTIONS[:2]:
            raise ValueError(f"alt faction must be 'Alliance' or 'Horde', got {self.faction!r}")
        if self.zone is not None:
            _text(self.zone, "zone", blank_ok=True)
        if not isinstance(self.neighboring_zones, tuple):
            raise ValueError(f"neighboring_zones must be a tuple, got {type(self.neighboring_zones).__name__}")
        for zone in self.neighboring_zones:
            _text(zone, "neighboring_zones item")


@dataclass(frozen=True)
class MissingVendorRecipe:
    recipe_id: int
    name: str
    profession: str
    min_skill: Optional[int]
    vendor_name: str
    zone: str
    coords: Optional[Tuple[float, float]]
    faction: str
    limited_supply: bool
    proximity: str
    catalog_source: str
    catalog_observed_at: str
    catalog_age_hours: Optional[float]
    known_source: str
    known_observed_at: Optional[str]
    known_age_hours: Optional[float]


@dataclass(frozen=True)
class UnknownKnownRecipes:
    character: str
    profession: Optional[str]
    reason: str = UNAVAILABLE


@dataclass(frozen=True)
class MissingVendorRecipesResult:
    status: str
    note: Optional[str]
    missing: Tuple[MissingVendorRecipe, ...] = ()
    unknown_characters: Tuple[UnknownKnownRecipes, ...] = ()
    truncated: bool = False
    total_matches: int = 0
    unmatched_zone_count: int = 0


def _items(values, kind, name):
    try:
        items = tuple(values)
    except TypeError:
        raise ValueError(f"{name} must be an iterable of {kind.__name__}") from None
    for item in items:
        if not isinstance(item, kind):
            raise ValueError(f"{name} items must be {kind.__name__}, got {type(item).__name__}")
    return items


def _age(now, stamp, name):
    if now is None or stamp is None:
        return None
    return (now - _timestamp(stamp, name)).total_seconds() / 3600.0


def _sort_key(e):
    rest = (e.min_skill is None, e.min_skill or 0, e.coords is None, e.coords or (0.0, 0.0), e.faction, e.limited_supply,
            e.catalog_source, e.catalog_observed_at, e.known_source, e.known_observed_at or "")
    return (e.proximity != "current", _norm(e.zone), _norm(e.profession), _norm(e.name), e.recipe_id,
            e.zone, e.profession, e.name, _norm(e.vendor_name), e.vendor_name, rest)


def missing_vendor_recipes(catalog: Iterable[VendorRecipe], known: Iterable[CharacterKnownRecipes], alt: AltContext, *,
                           now: Optional[datetime] = None, endgame_only: bool = True,
                           max_results: int = 50) -> MissingVendorRecipesResult:
    """Vendor recipes ``alt`` does not know, sold in its zone or a neighboring one; see the module docstring."""
    catalog = _items(catalog, VendorRecipe, "catalog")
    known = _items(known, CharacterKnownRecipes, "known")
    if not isinstance(alt, AltContext):
        raise ValueError(f"alt must be an AltContext, got {type(alt).__name__}")
    if now is not None and (not isinstance(now, datetime) or now.utcoffset() is None):
        raise ValueError("now must be a timezone-aware datetime or None")
    _bool(endgame_only, "endgame_only")
    _int(max_results, "max_results", 0)
    snapshots = {}
    for rec in known:
        key = (_norm(rec.character), _norm(rec.profession))
        facts = (rec.known_recipe_ids, rec.source, rec.observed_at)
        if snapshots.setdefault(key, facts) != facts:
            raise ValueError(f"conflicting known-recipe snapshots for one character and profession ({rec.profession!r})")
    if alt.zone is None or not alt.zone.strip():
        return MissingVendorRecipesResult("zone_unknown", "the alt's current zone is unknown, so no vendor is near it")

    who, here = _norm(alt.character), _norm(alt.zone)
    nearby = {_norm(z) for z in alt.neighboring_zones} - {here}
    has_any = any(c == who for c, _ in snapshots)
    entries, unknown, unmatched = set(), {}, 0
    for rec in catalog:
        if endgame_only and not rec.endgame_relevant or rec.faction not in (alt.faction, "Neutral"):
            continue
        zone = _norm(rec.zone)
        proximity = "current" if zone == here else "nearby" if zone in nearby else None
        if proximity is None:
            unmatched += 1
            continue
        prof = _norm(rec.profession)
        snap = snapshots.get((who, prof))
        if snap is None or snap[0] is None:
            unknown.setdefault(prof, set()).add(rec.profession.strip())
            continue
        ids, source, observed = snap
        if rec.recipe_id in ids:
            continue
        entries.add(MissingVendorRecipe(
            rec.recipe_id, rec.name, rec.profession, rec.min_skill, rec.vendor_name, rec.zone, rec.coords, rec.faction,
            rec.limited_supply, proximity, rec.source, rec.observed_at, _age(now, rec.observed_at, "observed_at"),
            source, observed, _age(now, observed, "observed_at")))

    character = alt.character.strip()
    if not has_any:
        unknowns = (UnknownKnownRecipes(character, None),)
    else:
        unknowns = tuple(UnknownKnownRecipes(character, min(unknown[p])) for p in sorted(unknown))
    ordered = sorted(entries, key=_sort_key)
    total = len(ordered)
    status, note = "ok", None
    if unknowns:
        which = ", ".join(u.profession or "any profession" for u in unknowns)
        note = f"known recipes unavailable for {character} ({which}); those are not listed as missing"
        if total == 0:
            status = UNAVAILABLE
    return MissingVendorRecipesResult(status, note, tuple(ordered[:max_results]), unknowns, total > max_results, total,
                                      unmatched)
