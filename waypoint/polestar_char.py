"""Daily snapshot v6: per-character Polestar -> characters[].attune_guide_steps_raw and characters[].instance_runs.

Read-only. Opens exactly <realm>/<Name>-<Surname>/SavedVariables/Polestar.lua for each tracked character, through
waypoint.guarded_fs, with the walk of wayscribe.find_journals (tracked folders only, a regular file, never a symlink;
a denied path is passed over unopened and goes to the stderr skipped line with scan "polestar"). The account-level
Polestar.lua is read by daily_snapshot as before. From the Polestar 0.4.2.2 source:
  PolestarCharDB.dungeonAttune["<key>:<id>"] = {"q6402", ...}: the guide stops saved when the attunement guide was
      last built (Dungeons/Attune.lua, Pickup.lua OrderStops). Emitted raw with status "unverified": a saved to-do
      list, not progress. Nothing is inferred (no done, remaining, step or percent).
  PolestarCharDB.instanceRuns = {run, ...} (the last 30; Maps/Instances.lua): run = {id, name, kind, entered, since,
      left, time, xp, level, zone, reset, resumed}, server epochs; left is nil while inside; xp is experience gained
      during the run. Only name, entered, left, level and xp are output.
A file that will not parse or holds no PolestarCharDB table nulls only these two fields (one warning, never exit 2);
a value that does not fit nulls its field. No reason or warning carries a path, GUID or folder name.
"""
from __future__ import annotations

import re

from . import guarded_fs as gfs, lua_sv
from .sv_characters import ct_time
from .wayscribe import find_journals

FILE, FIELDS = "Polestar.lua", ("attune_guide_steps_raw", "instance_runs")
MAX_ENTRIES, MAX_STOPS, MAX_RUNS, EPOCH = 32, 64, 64, 2 ** 32  # CONTROL: C0, DEL and C1; xp has no upper bound
KEY, STOP, CONTROL = re.compile(r"[A-Za-z0-9_.:-]{1,80}"), re.compile(r"[A-Za-z0-9_.:-]{1,40}"), re.compile("[\x00-\x1f\x7f-\x9f]")
_GUARD = {"what": "per-character Polestar.lua", "error": lua_sv.SavedVariablesDenied}
NO_FILE = "No per-character Polestar.lua for this character (Polestar not installed there, or not logged in since)"
UNPARSABLE = "The per-character Polestar.lua could not be parsed"
NO_DB = "The per-character Polestar.lua holds no PolestarCharDB table"
LABEL = {"attune_guide_steps_raw": "attunement guide steps", "instance_runs": "instance runs"}


def read_for_characters(input_dir, characters, skipped=None):
    """-> {"Name Surname": (PolestarCharDB table, mtime) or (reason, None)}. A denial raises (exit 2)."""
    out = {}
    for full, path in find_journals(input_dir, characters, skipped, FILE, "polestar").items():
        if path is None:
            out[full] = (NO_FILE, None)
            continue
        try:
            doc = lua_sv.parse_bytes(lua_sv.read_capped(path), FILE)
            mtime = int(gfs.getmtime(path, **_GUARD))
        except gfs.CredentialPathDenied:
            raise
        except (lua_sv.SavedVariablesError, OSError):  # never the parser text: it can quote saved keys
            out[full] = (UNPARSABLE, None)
            continue
        db = doc.get("PolestarCharDB")
        out[full] = (db, mtime) if isinstance(db, dict) else (NO_DB, None)
    return out


def _attune(value):
    entries = []
    for key, stops in value.items() if isinstance(value, dict) and len(value) <= MAX_ENTRIES else [(None, None)]:
        stops = [] if stops == {} else stops  # a saved empty list
        if not (type(key) is str and KEY.fullmatch(key) and isinstance(stops, list) and len(stops) <= MAX_STOPS
                and all(type(s) is str and STOP.fullmatch(s) for s in stops)):
            return None
        entries.append({"attunement": key, "stops": stops})
    return sorted(entries, key=lambda e: e["attunement"])


def _int(value, low, high, optional=True):
    return value is None and optional or type(value) is int and low <= value < high


def _runs(value):
    runs = []
    for run in value if isinstance(value, list) and len(value) <= MAX_RUNS else [None]:
        name, entered, left, level, xp = (run.get(k) for k in ("name", "entered", "left", "level", "xp")) \
            if isinstance(run, dict) else (None,) * 5
        if not (type(name) is str and 1 <= len(name) <= 80 and not CONTROL.search(name)
                and _int(entered, 1, EPOCH, False) and _int(left, 1, EPOCH) and _int(level, 1, 256)
                and _int(xp, 0, float("inf"))):
            return None
        runs.append({"name": name, "entered": entered, "entered_ct": ct_time(entered), "left": left,
                     "left_ct": ct_time(left), "level": level, "xp": xp})
    return runs


def _field(db, field, key, read):
    """-> (value, None) or (None, reason): absent, empty and malformed each have their own reason."""
    if not isinstance(db, dict):
        return None, f"{db}: {LABEL[field]} unknown."
    saved = db.get(key)
    if saved is None or saved == {}:
        return None, f"Polestar saved {'no' if saved is None else 'an empty'} {key} for this character."
    value = read(saved)
    return (value, None) if value is not None else (
        None, f"Polestar's saved {key} is not in the shape this build reads (see contract/v6/README.md).")


def attach(rows, found, warnings):
    """Set characters[].attune_guide_steps_raw and instance_runs (and their missing reasons) on snapshot rows."""
    for row in rows:
        full = f"{row['name']} {row['surname']}"
        db, mtime = found.get(full, (NO_FILE, None))
        if db in (UNPARSABLE, NO_DB):
            warnings.append({"section": "characters", "code": "polestar_char_unreadable", "text": (
                f"{full}: {db}; only its attunement guide steps and instance runs are unknown.")[:300]})
        when, missing = {"source": "Polestar", "scanned_at": ct_time(mtime), "time_basis": "file_mtime"}, dict(row["missing"])
        attune, why_a = _field(db, FIELDS[0], "dungeonAttune", _attune)
        runs, why_r = _field(db, FIELDS[1], "instanceRuns", _runs)
        row[FIELDS[0]] = attune and {"status": "unverified", **when, "entries": attune}
        row[FIELDS[1]] = runs and {**when, "runs": runs}
        for field, why in zip(FIELDS, (why_a, why_r)):
            missing.pop(field, None)
            missing.update({field: why} if why else {})
        row["missing"] = dict(sorted(missing.items()))
    return rows
