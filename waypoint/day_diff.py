"""T-002 item 3: day-over-day diff against the previous daily snapshot.

The previous snapshot is the newest snapshots/<YYYY-MM-DD>.json dated before
the report date whose pc_status is "ok" (offline/no_data days carry no
character data and are listed in skipped_previous). Its format must match,
its schema_version must be 6 (this build), 5, 4 or 3 (read as history and never rewritten; the v6 fields
(V6_ONLY) are never compared and are listed in not_compared only against a v5 or older day; a v4 day has no
supply_factions / favor and a v3 day no wayscribe either, so those land in not_compared), it must validate
against its own version's schema, and its own
`date` must equal its file name, or the run fails (exit 2): a diff against a
document we cannot read exactly would be a guess.
A <date>.json name that is not a real calendar date also exits 2. The history
folder (snapshots/, where the routine saves) must exist: a missing folder
exits 2 (a typo must not look like a first run). "first_run" only when the
folder exists and holds no earlier ok snapshot.

Per character (by slug): level, xp, gold (with the WAYPOINT.md ~20g swing
flag), profession skill, supply faction standing (v5: 2586 / 2587, level and value) and
Merchant's Favor balance, gear slots, tracked items, and
(T-007) the Wayscribe journal totals: played seconds, sessions and skill-ups. A field that
is null on either day is listed in not_compared instead of being diffed.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date as _date

from . import guarded_fs as gfs
from .daily_compat import read_schema
from .schema_check import DAILY_FORMAT, DAILY_SCHEMA, DAILY_VERSION, SchemaError, errors_for, load_schema

FORMAT, VERSION, SCHEMA = DAILY_FORMAT, DAILY_VERSION, DAILY_SCHEMA
GOLD_SWING_COPPER = 200000  # ~20g (WAYPOINT.md "gold swings over ~20g")
DATE_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.json$")  # then checked with a real date parse


class DiffError(ValueError):
    """The previous snapshot cannot be used (unreadable, other version, invalid)."""


def _load(path):
    try:
        with gfs.open(path, "rb", what="previous snapshot") as fh:
            raw = fh.read()
        doc = json.loads(raw.decode("utf-8"))
    except gfs.CredentialPathDenied:
        raise  # never wrapped: DiffError quotes the exception and the file name
    except (OSError, ValueError) as exc:
        raise DiffError(f"previous snapshot {os.path.basename(path)}: unreadable ({exc})") from exc
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise DiffError(f"previous snapshot {os.path.basename(path)}: format is not {FORMAT}")
    schema = read_schema(doc)
    if schema is None:
        raise DiffError(f"previous snapshot {os.path.basename(path)} is schema_version {doc.get('schema_version')!r}; "
                        f"this build reads and writes schema_version {VERSION} and reads 5, 4 and 3 as history. "
                        f"Regenerate it with this build or move it out of the history folder.")
    name_date = os.path.basename(path)[:-len(".json")]
    if doc.get("date") != name_date:
        raise DiffError(f"previous snapshot {os.path.basename(path)} says date {doc.get('date')!r}; "
                        f"the file name says {name_date} (misnamed or hand-placed file)")
    errors = errors_for(doc, load_schema(schema))
    if errors:
        raise DiffError(f"previous snapshot {os.path.basename(path)} does not match the current schema for "
                        f"schema_version {doc['schema_version']} (same version, older shape?): {errors[0]}")
    return doc, raw


def find_previous(history_dir, report_date):
    """-> (doc, raw, date, skipped_dates) or (None, None, None, skipped_dates)."""
    try:
        names = gfs.listdir(history_dir, what="--history")
    except FileNotFoundError:
        raise DiffError(f"history folder not found: {history_dir} (--history, default --out; "
                        f"create it or fix the path; a missing folder is not a first run)") from None
    except OSError as exc:
        raise DiffError(f"history folder unreadable: {exc.strerror}") from exc
    dates = []
    for m in filter(None, map(DATE_FILE.match, names)):
        try:
            _date.fromisoformat(m.group(1))
        except ValueError:
            raise DiffError(f"history file {m.group(0)}: {m.group(1)} is not a real date") from None
        if m.group(1) < report_date:
            dates.append(m.group(1))
    dates.sort(reverse=True)
    skipped = []
    for d in dates:
        doc, raw = _load(os.path.join(history_dir, f"{d}.json"))
        if doc["pc_status"] == "ok":
            return doc, raw, d, skipped
        skipped.append(d)
    return None, None, None, skipped


def _pair(a, b):
    return {"from": a, "to": b}


def _profs(prev, cur):
    p = {x["name"]: x["skill"] for x in prev}
    c = {x["name"]: x["skill"] for x in cur}
    out = []
    for name in sorted(set(p) | set(c)):
        if p.get(name) != c.get(name):
            out.append({"name": name, "from": p.get(name), "to": c.get(name)})
    return out


def _gear(prev, cur):
    p = {g["slot_id"]: g for g in prev}
    c = {g["slot_id"]: g for g in cur}
    out = []
    for sid in sorted(set(p) | set(c)):
        a, b = p.get(sid), c.get(sid)
        if (a or {}).get("item_id") != (b or {}).get("item_id"):
            item = lambda g: {"item_id": g["item_id"], "name": g["name"]} if g else None  # noqa: E731
            out.append({"slot": (b or a)["slot"], "slot_id": sid, "from": item(a), "to": item(b)})
    return out


def _tracked(prev, cur):
    """-> (changes, one_day). changes: per tracked item present on both days,
    bags/bank/mail/total from -> to (null = unknown that day). total.delta is
    null unless both totals are known with the same total_status: a partial
    total (mail never scanned) against a complete one is not comparable, so a
    first mail scan is never reported as a gain. one_day: items in only one
    day's snapshot (tracked-items config changed), listed, not compared."""
    p = {x["item_id"]: x for x in prev}
    c_ids = {x["item_id"] for x in cur}
    out = []
    one_day = [{"item_id": a["item_id"], "name": a["name"], "present_on": "previous"}
               for a in prev if a["item_id"] not in c_ids]
    for c in cur:
        a = p.get(c["item_id"])
        if a is None:
            one_day.append({"item_id": c["item_id"], "name": c["name"], "present_on": "current"})
            continue
        if all(a[k] == c[k] for k in ("bags", "bank", "mail", "total", "total_status")):
            continue
        comparable = a["total"] is not None and c["total"] is not None and a["total_status"] == c["total_status"]
        out.append({"item_id": c["item_id"], "name": c["name"], "bags": _pair(a["bags"], c["bags"]),
                    "bank": _pair(a["bank"], c["bank"]), "mail": _pair(a["mail"], c["mail"]),
                    "total": {"from": a["total"], "to": c["total"],
                              "delta": c["total"] - a["total"] if comparable else None},
                    "total_status": _pair(a["total_status"], c["total_status"])})
    return out, sorted(one_day, key=lambda x: x["item_id"])


def _counted(t):
    """A tracked-item row counts as a change only when a count known on both days
    moved; an unknown -> known transition (first scan) is listed but not a change."""
    return any(t[k]["from"] is not None and t[k]["to"] is not None and t[k]["from"] != t[k]["to"]
               for k in ("bags", "bank", "mail")) or bool(t["total"]["delta"])


def _wayscribe(prev, cur):
    """T-007: journal totals (through each snapshot's own date) from -> to, or None if unchanged."""
    a, b = prev["totals"], cur["totals"]
    keys = ("played_seconds", "sessions", "skill_ups")
    if all(a[k] == b[k] for k in keys):
        return None
    return {k: {"from": a[k], "to": b[k], "delta": b[k] - a[k]} for k in keys}


SUPPLY = ("2586", "2587")
V6_ONLY = ("durability_min", "bags", "attune_guide_steps_raw", "instance_runs")  # not compared (v6)


def _field(row, name):
    """A character field; "supply_factions.<id>" is one faction (a v4 or v3 row has none: not compared)."""
    head, _, fid = name.partition(".")
    return (row.get(head) or {}).get(fid) if fid else row.get(head)


def diff_character(prev, cur):
    row = {"slug": cur["slug"], "display_name": cur.get("display_name"), "changed": False,
           "level": None, "xp": None, "gold": None, "professions": [], "supply_factions": dict.fromkeys(SUPPLY),
           "favor": None, "gear": [], "tracked_items": [], "tracked_items_one_day": [], "wayscribe": None,
           "not_compared": []}
    for field in ("level", "xp", "gold_copper", "professions", "supply_factions.2586", "supply_factions.2587",
                  "favor", "gear", "tracked_items", "wayscribe"):
        if _field(prev, field) is None or _field(cur, field) is None:
            row["not_compared"].append(field)
    row["not_compared"] += [f for f in V6_ONLY if f not in prev]  # a v5 or older day has none of them
    nc = set(row["not_compared"])
    if "level" not in nc and prev["level"] != cur["level"]:
        row["level"] = _pair(prev["level"], cur["level"])
    if "xp" not in nc and (prev["xp"] != cur["xp"] or row["level"]):
        row["xp"] = _pair(prev["xp"], cur["xp"])
    if "gold_copper" not in nc and prev["gold_copper"] != cur["gold_copper"]:
        delta = cur["gold_copper"] - prev["gold_copper"]
        row["gold"] = {"from": prev["gold_copper"], "to": cur["gold_copper"], "delta": delta,
                       "swing_over_20g": abs(delta) >= GOLD_SWING_COPPER}
    if "professions" not in nc:
        row["professions"] = _profs(prev["professions"], cur["professions"])
    for k in SUPPLY:
        a, b = _field(prev, f"supply_factions.{k}"), _field(cur, f"supply_factions.{k}")
        if f"supply_factions.{k}" not in nc and (a["level_name"], a["value"]) != (b["level_name"], b["value"]):
            row["supply_factions"][k] = {"level_name": _pair(a["level_name"], b["level_name"]),
                                         "value": {"from": a["value"], "to": b["value"], "delta": b["value"] - a["value"]}}
    if "favor" not in nc and prev["favor"]["balance"] != cur["favor"]["balance"]:
        a, b = prev["favor"]["balance"], cur["favor"]["balance"]
        row["favor"] = {"from": a, "to": b, "delta": b - a}
    if "gear" not in nc:
        row["gear"] = _gear(prev["gear"], cur["gear"])
    if "tracked_items" not in nc:
        row["tracked_items"], row["tracked_items_one_day"] = _tracked(prev["tracked_items"], cur["tracked_items"])
    if "wayscribe" not in nc:
        row["wayscribe"] = _wayscribe(prev["wayscribe"], cur["wayscribe"])
    row["changed"] = bool(row["level"] or row["xp"] or row["gold"] or row["professions"] or row["favor"]
                          or any(row["supply_factions"].values()) or row["gear"] or row["wayscribe"]
                          or any(_counted(t) for t in row["tracked_items"]))
    return row


def build(history_dir, report_date, current_doc):
    """-> (section_status, section). Raises DiffError on an unusable previous snapshot."""
    prev, raw, prev_date, skipped = find_previous(history_dir, report_date)
    base = {"previous_date": prev_date, "previous_sha256": hashlib.sha256(raw).hexdigest() if raw else None,
            "skipped_previous": skipped, "characters": [], "added": [], "removed": []}
    if prev is None:
        return "first_run", dict(base, status="first_run")
    if current_doc["pc_status"] != "ok":
        return "no_current_data", dict(base, status="no_current_data")
    # "Present" = some addon saved the character that day (tracked rows always exist).
    p = {x["slug"]: x for x in prev["characters"] if x["sources"]}
    c = {x["slug"]: x for x in current_doc["characters"] if x["sources"]}
    base["added"] = sorted(set(c) - set(p))
    base["removed"] = sorted(set(p) - set(c))
    base["characters"] = [diff_character(p[s], c[s]) for s in c if s in p]
    return "ok", dict(base, status="ok")
