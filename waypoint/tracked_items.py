"""T-003: tracked item counts per character (e.g. Rugged Leather 8170 for a bank goal).

Source: Mastercraft's saved per-item counts, MastercraftDB.inv[GUID] = {bags,
bagsScanned, bank, bankScanned, mail, mailScanned} (Mastercraft Inventory.lua).
A place never scanned is unknown (count null, listed in `unknown`), never 0.
total is null when bags or bank are unknown (field names follow the writs
block: bags / bank / mail, bags_scanned_ct / bank_scanned_ct / mail_scanned_ct); when only mail is unknown, total
is bags + bank and total_status is "partial". A bank scan more than
BANK_STALE_DAYS CT calendar days before the report date sets bank_stale.

Targets match a character only by the full name the addons saved or by its
Mastercraft GUID. A target whose character is not in the data (or is not a
tracked character) becomes a warning in the snapshot, never a silent skip.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date as _date

from . import guarded_fs as gfs
from . import sv_characters as svc
from .schema_check import SchemaError, validate_or_raise

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PATH = os.path.join(ROOT, "config", "tracked_items.json")
BUNDLED_NAME = "tracked_items.json"  # inside the PC zip (waypoint/tracked_items.json)
SCHEMA = "v1/tracked-items.schema.json"
BANK_STALE_DAYS = 7
PLACES = (("bags", "bags", "bagsScanned"), ("bank", "bank", "bankScanned"), ("mail", "mail", "mailScanned"))


# Which characters the snapshot reports (WAYPOINT.md roster); same loading rules.
CHARACTERS_DEFAULT_PATH = os.path.join(ROOT, "config", "tracked_characters.json")
PC_PLACEHOLDER_WARNING = ("WAYPOINT WARNING: no tracked_characters.local.json in the Waypoint folder; "
                          "tracking the bundled PLACEHOLDER characters, not the real roster")


def pc_local_path(zip_path, env=os.environ):
    """PC: <Waypoint>\\tracked_characters.local.json, outside engine\\; else %USERPROFILE%\\Waypoint (if set)."""
    engine = os.path.dirname(zip_path)
    if os.path.basename(engine).lower() == "engine":
        return os.path.join(os.path.dirname(engine), "tracked_characters.local.json")
    return env.get("USERPROFILE") and os.path.join(env["USERPROFILE"], "Waypoint", "tracked_characters.local.json")


CHARACTERS_LOCAL_PATH = (pc_local_path(ROOT) if os.path.isfile(ROOT)  # real roster, gitignored; PC: ROOT is the zip
                         else os.path.join(ROOT, "config", "tracked_characters.local.json"))
CHARACTERS_BUNDLED_NAME = "tracked_characters.json"  # inside the PC zip (waypoint/tracked_characters.json)
CHARACTERS_SCHEMA = "v1/tracked-characters.schema.json"
_warned = []  # PC_PLACEHOLDER_WARNING already printed in this run


class TrackedConfigError(ValueError):
    """A tracked-items or tracked-characters config is missing or malformed."""


class TrackedConfigDenied(TrackedConfigError, gfs.CredentialPathDenied):
    """A config path that names or resolves into a credential/token/config location."""


def characters_path(path: str | None = None) -> str | None:
    """Explicit path as given, else the local roster if present (a bad one fails), else None (committed/bundled)."""
    local = not path and CHARACTERS_LOCAL_PATH and gfs.lexists(CHARACTERS_LOCAL_PATH, what="tracked characters config", error=TrackedConfigDenied)
    return CHARACTERS_LOCAL_PATH if local else (path or None)


def _load_json(path, default_path, bundled_name, schema, label):
    if not path and default_path == CHARACTERS_DEFAULT_PATH:  # also roster.load_details
        path = characters_path()
    name = os.path.basename(path) if path else bundled_name
    guard = {"what": f"{label} config", "error": TrackedConfigDenied}
    try:
        if path is None and not gfs.isfile(default_path, **guard):  # PC bundle
            raw = gfs.bundled_data(__package__ or "waypoint", __file__, bundled_name, **guard)
            if raw is None:
                raise OSError("not bundled")
            if bundled_name == CHARACTERS_BUNDLED_NAME and not _warned:  # one loud line per run
                _warned.append(bundled_name)
                print(PC_PLACEHOLDER_WARNING, file=sys.stderr)
            doc = json.loads(raw.decode("utf-8"))
        else:
            with gfs.open(path or default_path, encoding="utf-8", **guard) as fh:
                doc = json.load(fh)
        validate_or_raise(doc, schema)
    except gfs.CredentialPathDenied:  # unchanged: never rewrapped with the file name
        raise
    except OSError as exc:  # strerror only: str(exc) carries the full path (a Windows user name on the PC)
        raise TrackedConfigError(f"{label} config {name}: {exc.strerror or type(exc).__name__}") from None
    except (ValueError, SchemaError) as exc:
        raise TrackedConfigError(f"{label} config {name}: {exc}") from None
    return name, doc


def load_characters(path: str | None = None) -> tuple:
    """-> ((name, surname), ...) in config order. Default: characters_path()."""
    name, doc = _load_json(path, CHARACTERS_DEFAULT_PATH, CHARACTERS_BUNDLED_NAME, CHARACTERS_SCHEMA,
                           "tracked characters")
    if not doc["characters"]:
        raise TrackedConfigError(f"tracked characters config {name}: no characters listed")
    out = []
    for c in doc["characters"]:
        key = (c["name"], c["surname"])
        if key in out:
            raise TrackedConfigError(f"tracked characters config {name}: {' '.join(key)} listed twice")
        out.append(key)
    return tuple(out)


OWNER_MISSING = "tracked characters config: no owner listed"
OWNER_UNREADABLE = "tracked characters config: unreadable or invalid"


def load_owner(path: str | None = None) -> str:
    """The owner value stored in characters.owner, from the roster config (same precedence and warning as load_characters).
    A local or explicit roster without an owner fails closed; no local file -> the committed placeholder plus one
    WAYPOINT WARNING. Never falls back to a hardcoded name. The errors are fixed strings (no file name, no value)."""
    try:
        _, doc = _load_json(path, CHARACTERS_DEFAULT_PATH, CHARACTERS_BUNDLED_NAME, CHARACTERS_SCHEMA, "tracked characters")
    except TrackedConfigDenied:
        raise
    except TrackedConfigError:
        raise TrackedConfigError(OWNER_UNREADABLE) from None
    if not characters_path(path) and not _warned:  # box with no local roster: the placeholder, loudly (the PC bundle warned in _load_json)
        _warned.append(CHARACTERS_BUNDLED_NAME)
        print(PC_PLACEHOLDER_WARNING, file=sys.stderr)
    if not doc.get("owner"):
        raise TrackedConfigError(OWNER_MISSING)
    return doc["owner"]


def load(path: str | None = None) -> dict:
    name, doc = _load_json(path, DEFAULT_PATH, BUNDLED_NAME, SCHEMA, "tracked items")
    seen = set()
    for item in doc["items"]:
        if item["item_id"] in seen:
            raise TrackedConfigError(f"tracked items config {name}: item {item['item_id']} listed twice")
        seen.add(item["item_id"])
        who = set()
        for t in item["targets"]:
            if ("character" in t) == ("guid" in t):  # also in the schema (oneOf); kept for a clear message
                raise TrackedConfigError(f"tracked items config {name}: item {item['item_id']} target needs "
                                         "exactly one of character / guid")
            key = t.get("character") or t.get("guid")
            if key in who:
                label = t.get("character") or "one GUID"  # never print a GUID
                raise TrackedConfigError(f"tracked items config {name}: item {item['item_id']} has two targets "
                                         f"for {label}")
            who.add(key)
    return doc


def _place_counts(inv, where, area, stamp):
    """-> (counts dict or None when never scanned, scan epoch or None)."""
    t = svc._int(inv.get(stamp), f"{where}.{stamp}", 0)
    if not t or inv.get(area) is None:  # a scan time with no saved container proves nothing
        return None, None
    counts = {}
    for item, n in svc._as_map(inv.get(area), f"{where}.{area}").items():
        counts[svc._int(item, f"{where}.{area} key", 1)] = svc._int(n, f"{where}.{area}[{item}]", 0)
    return counts, t


def for_character(inv, where, config, report_date, targets_for):
    """-> (tracked_items list or None, missing reason or None).
    targets_for(item) -> list of matching target dicts for this character."""
    no_inv = not isinstance(inv, dict)
    # No inventory entry at all: every place unknown, but the rows (and any goal) stay visible.
    places = ({key: (None, None) for key, _, _ in PLACES} if no_inv else
              {key: _place_counts(inv, where, area, stamp) for key, area, stamp in PLACES})
    report = _date.fromisoformat(report_date)
    out = []
    for item in config["items"]:
        iid = item["item_id"]
        row = {"item_id": iid, "name": item["name"]}
        unknown = []
        for key, _, _ in PLACES:
            counts, t = places[key]
            row[key] = None if counts is None else counts.get(iid, 0)
            row[f"{key}_scanned_ct"] = svc.ct_time(t) if t else None
            if counts is None:
                unknown.append(key)
        bank_t = places["bank"][1]
        row["bank_stale"] = None if bank_t is None else (
            (report - svc.ct_datetime(bank_t).date()).days > BANK_STALE_DAYS)
        notes = [NO_INV] if no_inv else []
        if "bags" in unknown or "bank" in unknown:
            row["total"], row["total_status"] = None, "unknown"
            if not no_inv:
                notes.append(f"Total unknown: Mastercraft never scanned {' or '.join(k for k in ('bags', 'bank') if k in unknown)} "
                             "for this character (open it once).")
        else:
            row["total"] = row["bags"] + row["bank"] + (row["mail"] or 0)
            row["total_status"] = "partial" if "mail" in unknown else "ok"
            if "mail" in unknown:
                notes.append("Mailbox never scanned: total is bags + bank only.")
        if row["bank_stale"]:
            notes.append(f"Bank scan is more than {BANK_STALE_DAYS} days old ({row['bank_scanned_ct']}); "
                         "open the bank to refresh.")
        row["unknown"] = unknown
        targets = targets_for(item)
        if targets:
            goal = targets[0]["goal"]
            have = row["total"]
            quals = []
            if row["total_status"] == "partial":
                quals.append("partial: no mail scan")
            if row["bank_stale"]:
                quals.append(f"bank scan >{BANK_STALE_DAYS} days old")
            text = f"{item['name']} banked: {'unknown' if have is None else have} / {goal}"
            row["target"] = {
                "goal": goal, "have": have,
                "remaining": None if have is None else max(0, goal - have),
                "met": None if have is None else have >= goal,
                "text": text + (f" ({'; '.join(quals)})" if quals else ""),
                "note": targets[0].get("note"),
            }
        else:
            row["target"] = None
        row["note"] = " ".join(notes) or None
        out.append(row)
    return out, None


NO_INV = "No Mastercraft inventory scan saved for this character (log in once with Mastercraft on); all counts unknown."


def match(target, saved_names, guid):
    return (target.get("character") is not None and target["character"] in saved_names) or \
           (target.get("guid") is not None and target["guid"] == guid)


def saved_names(mc_chars, ps_chars):
    """Full names exactly as the addons saved them (never derived from a save key)."""
    names = {m["full"] for m in mc_chars.values() if " " in m["full"]}
    names |= {e["name"].strip() for e in ps_chars.values()
              if isinstance(e.get("name"), str) and " " in e["name"].strip()}
    return names


def target_warnings(config, matched, mc_chars, ps_chars):
    """Warnings for targets no tracked character matched. matched: set of (item_id, index)."""
    names = saved_names(mc_chars, ps_chars)
    warnings = []
    for item in config["items"]:
        for i, t in enumerate(item["targets"]):
            if (item["item_id"], i) in matched:
                continue
            who = t.get("character") or "a GUID target"  # never print a GUID
            in_data = ((t.get("character") is not None and t["character"] in names)
                       or (t.get("guid") is not None and any(m["guid"] == t["guid"] for m in mc_chars.values())))
            code = "target_character_not_tracked" if in_data else "target_character_not_found"
            text = (f"{item['name']} ({item['item_id']}) target {t['goal']} for {who}: "
                    + ("that character is in the saved data but not a tracked character."
                       if in_data else "no character with that saved name/GUID in the saved data."))
            warnings.append({"section": "characters", "code": code, "text": text[:300]})
    return warnings
