"""Daily snapshot v5 `characters[].cooldowns`: profession cooldown ready-times as Mastercraft saved them.

MastercraftDB.chars[GUID].cooldowns[spellId | "item<itemId>"] = {at, told, dur} (Tabs/Cooldowns.lua): `at` is
the absolute epoch the cooldown ends (0 = ready now), `dur` the whole cooldown in seconds (nil when ready).
MastercraftDB.cdKnown[key] = {prof, name, item?, dur?} gives the name only; `prof` is the crafting profession,
never the character's, and `told` is never output. Nothing is compared to the current time.

SHARED_GROUPS: spell id -> shared cooldown category, from the warcraft-forever recipes resource, field
`cooldown.category` (build 1.60.1.71309, dataset gamedata-4ca4d4adb8f0eb7a51be, observed 2026-12-05). Only ids
that have a category are listed (11479, 11480, 18560 and item 15846 have none: their own timer). It is never
used to derive a duration: `dur` comes only from the save.
"""
from __future__ import annotations

import re

from .sv_characters import DataError, _as_map, ct_time

SHARED_GROUPS = {17187: "310", 1317279: "310", 17559: "310", 17560: "310", 17561: "310", 17562: "310",
                 17563: "310", 17564: "310", 17565: "310", 17566: "310", 25146: "310"}
NO_TABLE = ("Mastercraft saved no cooldowns table for this character (none recorded yet; the file is written "
            "on logout or /reload).")
EMPTY = ("Mastercraft tracks no profession cooldown for this character yet (a recipe with a cooldown shows up after "
         "its profession window was opened with Mastercraft on; the file is written on logout or /reload).")
ITEM_KEY = re.compile(r"item([0-9]{1,9})")  # bounded: int() of a huge digit run would raise
_MAX_T = 2 ** 32  # unsigned 32-bit epoch (v5 ready_at maximum 2**32 - 1); keeps ct_time from overflowing


def _ct(t):
    return ct_time(t) if isinstance(t, (int, float)) and not isinstance(t, bool) and t < _MAX_T else None


def _entry(key, e, known, where, scanned):
    if type(key) is int and key > 0:
        spell, item, fallback = key, None, f"spell {key}"
    elif isinstance(key, str) and ITEM_KEY.fullmatch(key):
        if key not in known:
            return None  # stale: Mastercraft deletes "item..." keys missing from cdKnown on load
        spell, item = None, int(key[4:])  # always the key's digits; cdKnown[key].item is never read
        if item <= 0:
            raise DataError(f"{where}: item id {item} is not positive")
        fallback = f"item {item}"
    else:
        raise DataError(f"{where}: key is neither a spell id nor item<id>")
    if not isinstance(e, dict):
        raise DataError(f"{where}: expected a table")
    at, dur = e.get("at"), e.get("dur")  # strict ints: a float (even 5.0), bool or string is unreadable
    if type(at) is not int or not 0 <= at < _MAX_T:
        raise DataError(f"{where}.at: not an integer epoch in range")
    if dur is not None and (type(dur) is not int or dur < 1):
        raise DataError(f"{where}.dur: not a positive integer")
    name = known[key].get("name") if isinstance(known.get(key), dict) else None
    return {"spell_id": spell, "item_id": item, "name": name if isinstance(name, str) and name else fallback,
            "shared_group": SHARED_GROUPS.get(spell), "ready_at": at, "ready_at_ct": ct_time(at) if at else None,
            "dur": dur, "source": "Mastercraft", "scanned_at": scanned, "time_basis": "character_updated"}


def parse(cooldowns, known, updated, where):
    """-> (entries sorted by (ready_at, name), None) or (None, missing reason). Raises nothing: a malformed
    entry nulls the whole field ("unreadable"); the reason names the entry by position, never its key or a GUID."""
    if cooldowns is None:
        return None, NO_TABLE
    out, scanned = [], _ct(updated)
    try:
        known = _as_map(known, "MastercraftDB.cdKnown")
        for n, (key, e) in enumerate(_as_map(cooldowns, where).items(), 1):
            row = _entry(key, e, known, f"{where} entry #{n}", scanned)
            if row is not None:
                out.append(row)
    except DataError as exc:
        return None, f"Mastercraft cooldowns unreadable: {exc}"[:300]
    if not out:
        return None, EMPTY
    return sorted(out, key=lambda r: (r["ready_at"], r["name"])), None
