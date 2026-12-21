"""Source health and client-build tripwire for the daily report (T-011, box only).

    python3 -m waypoint.source_health --date YYYY-MM-DD
        [--pc-json FILE | --changes-dir DIR]
        [--catalog-manifest FILE | --fetch-catalog | --catalog-build 1.60.1.NNNNN]
        [--snapshot FILE] [--addons-json FILE] [--history DIR]
        [--config FILE] [--tracked-characters FILE] [--repo-root DIR]
        [--json | --print-lines] [--out DIR]

Format ``waypoint-source-health`` schema_version 1 (contract/v1/source-health.schema.json).
Three checks, one top-line status (``error`` > ``warn`` > ``ok``; ``info`` never raises it):

1. Addon update watch. Addonwell's ``changes\\<job>.json`` (``--changes-dir``, the real
   format) or the PC digest (``--pc-json``, printed by scripts/pc/source-health-collect.ps1)
   gives, per addon, the newest selected release (by ``created``). Each parser in
   config/source_health.json is ``verified`` when that release is the version it was checked
   against, else ``unverified_after_update`` (a warning). Only id, name, from_version,
   to_version and created are read; url, notes and ``*.brief.json`` never are. Addonwell
   records the selected release, not the committed outcome, so this can over-warn.
   Wayscribe is not installed through Addonwell: its version is ``meta.addonVersion``.
2. Client-build tripwire. The Warcraft Forever catalog build (``--catalog-manifest``,
   ``--fetch-catalog`` or ``--catalog-build``) against every pinned build in the config
   (``config/gear.json`` ``client_build``, ...) and against the PC's build, the newest
   Wayscribe ``meta.clientBuild`` among tracked characters.
3. Headline SavedVariables problems: a daily snapshot (``--snapshot``) or addon report
   (``--addons-json``) with ``pc_status`` other than ok is an error, unreadable addon files
   and unavailable sections are warnings, and ``--history`` adds the run of bad days.

A source that is not given or not found is ``unknown`` (info), never a zero. Malformed
input, an unsupported format, a date mismatch, a symlinked or oversized changes file, or a
path argument with a credential/config name exits 2 with nothing on stdout. Output names
input files only (never a folder path), no GUIDs, tracked characters only. No wall clock:
the output depends only on --date and the inputs.
"""
from __future__ import annotations

import argparse
import codecs
import hashlib
import http.client
import json
import os
import platform
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date as _date, datetime, timedelta

from . import guarded_fs, path_deny
from .daily_snapshot import InputRefused, check_input_path
from .schema_check import SchemaError, validate_or_raise
from .tracked_items import TrackedConfigError, characters_path, load_characters

FORMAT, VERSION, SCHEMA = "waypoint-source-health", 1, "v1/source-health.schema.json"
PC_FORMAT, PC_SCHEMA = "waypoint-source-health-pc", "v1/source-health-pc.schema.json"
CONFIG_SCHEMA = "v1/source-health-config.schema.json"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG = os.path.join(ROOT, "config", "source_health.json")
CATALOG_HOST = "warcraftforever.com"
TZ_NAME = "America/Chicago"
MAX_CHANGES_BYTES = 2 * 1024 * 1024
MAX_CHANGES_FILES = 1000
MAX_INPUT_BYTES = 32 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
HISTORY_DAYS = 7
STREAK_SCAN_DAYS = 366  # how far back a no-data run is followed before it reads "at least"
OUT_PREFIX = "source-health-"
PS1 = os.path.join(ROOT, "scripts", "pc", "source-health-collect.ps1")
CHARACTERS_PLACEHOLDER = "$Characters = @('<Name>-<Surname>')"
DENY_BEGIN, DENY_END = "# BEGIN GENERATED DENY RULE", "# END GENERATED DENY RULE"
BUILD_RE = re.compile(r"^\d+\.\d+\.\d+\.\d+$")
BAD_SECTIONS = ("offline", "no_data", "unavailable", "stale", "no_current_data")
LEVEL_RANK = {"error": 0, "warn": 1, "info": 2}


class SourceHealthError(ValueError):
    """Malformed or unsupported input: exit 2, nothing on stdout."""


# ---------------------------------------------------------------- small helpers

def _ct(dt: datetime) -> str:
    from zoneinfo import ZoneInfo
    return dt.astimezone(ZoneInfo(TZ_NAME)).strftime("%Y-%m-%d %H:%M CT")


def norm_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def norm_version(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.strip().casefold()
    return v[1:] if re.match(r"^v\d", v) else v


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_file(path: str, flag: str, limit: int = MAX_INPUT_BYTES) -> bytes:
    path_deny.check_path(path, what=flag)  # ahead of check_input_path, whose refusal names the path part
    check_input_path(path, flag)
    if os.path.islink(path) or not os.path.isfile(path):
        raise SourceHealthError(f"{flag}: {os.path.basename(path)} is not a regular file")
    if os.path.getsize(path) > limit:
        raise SourceHealthError(f"{flag}: {os.path.basename(path)} is larger than {limit} bytes")
    with guarded_fs.open(path, "rb", what=flag) as fh:
        return fh.read(limit + 1)


def _exists(path: str, flag: str) -> bool:
    """A named input that is not there is a missing source (unknown), not a failure.
    The credential/config path guard runs first, so a refused name still exits 2."""
    path_deny.check_path(path, what=flag)
    check_input_path(path, flag)
    return os.path.lexists(path)


def _decode(data: bytes) -> str:
    """UTF-8 (BOM optional), or UTF-16 with a BOM (Windows PowerShell 5.1 `>` writes that)."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    return data.decode("utf-8-sig")


def _json(data: bytes, label: str):
    try:
        return json.loads(_decode(data))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise SourceHealthError(f"{label}: not valid JSON (UTF-8, or UTF-16 with a BOM) ({type(exc).__name__})") from None


def _parse_created(value, label: str) -> datetime:
    if not isinstance(value, str) or len(value) > 40:
        raise SourceHealthError(f"{label}: created must be an ISO-8601 string")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise SourceHealthError(f"{label}: created {value!r} is not ISO-8601") from None
    if dt.tzinfo is None:
        raise SourceHealthError(f"{label}: created has no UTC offset")
    return dt


def _line(level, code, source, text):
    return {"level": level, "code": code, "source": source, "text": text[:400]}


# ---------------------------------------------------------------- config / roster

def load_config(path: str | None):
    path = path or DEFAULT_CONFIG
    raw = _read_file(path, "--config")
    doc = _json(raw, "config")
    validate_or_raise(doc, CONFIG_SCHEMA)
    seen, names = set(), set()
    for p in doc["parsers"]:
        if p["addon"] in seen:
            raise SourceHealthError(f"config: parser {p['addon']} listed twice")
        seen.add(p["addon"])
        if not p["names"]:
            raise SourceHealthError(f"config: parser {p['addon']} has no names")
        mine = {norm_name(n) for n in p["names"]}
        if "" in mine or mine & names:
            raise SourceHealthError(f"config: parser {p['addon']} has an empty name or one another parser uses")
        names |= mine
    return doc, {"kind": "config", "file": os.path.basename(path), "sha256": _sha(raw)}


def load_roster(path: str | None):
    if path:
        path_deny.check_path(path, what="--tracked-characters")
        check_input_path(path, "--tracked-characters")
    chars = load_characters(src := characters_path(path) or os.path.join(ROOT, "config", "tracked_characters.json"))
    with guarded_fs.open(src, "rb", what="--tracked-characters") as fh:
        raw = fh.read()
    slugs = [f"{n}-{s}".lower() for n, s in chars]
    return slugs, {"kind": "tracked_characters", "file": os.path.basename(src), "sha256": _sha(raw)}


# ---------------------------------------------------------------- 1. Addonwell changes

def _entries_from_doc(doc, label: str):
    """Validate one changes file (native or digest) -> list of entry dicts (read fields only)."""
    if not isinstance(doc, dict):
        raise SourceHealthError(f"{label}: not a JSON object")
    created = _parse_created(doc.get("created"), label)
    entries = doc.get("entries")
    if not isinstance(entries, list):
        raise SourceHealthError(f"{label}: entries must be a list")
    out = []
    for i, e in enumerate(entries):
        where = f"{label} entry {i}"
        if not isinstance(e, dict):
            raise SourceHealthError(f"{where}: not an object")
        if "from_version" not in e or "to_version" not in e or "name" not in e:
            raise SourceHealthError(f"{where}: needs name, from_version and to_version")
        name, frm, to, ident = e["name"], e["from_version"], e["to_version"], e.get("id")
        if not isinstance(name, str) or not name.strip() or len(name) > 120:
            raise SourceHealthError(f"{where}: name must be a non-empty string")
        if not isinstance(to, str) or not to.strip() or len(to) > 80:
            raise SourceHealthError(f"{where}: to_version must be a non-empty string")
        if frm is not None and (not isinstance(frm, str) or not frm.strip() or len(frm) > 80):
            raise SourceHealthError(f"{where}: from_version must be a string or null")
        if ident is not None and (not isinstance(ident, str) or not re.match(r"^[A-Za-z0-9_-]{1,80}$", ident)):
            raise SourceHealthError(f"{where}: id must be a short string or null")
        out.append({"created": created, "name": name, "from_version": frm, "to_version": to})
    return out


def read_changes_dir(path: str):
    """-> (changes, input_meta). changes is {"status": "missing"} or {"status": "ok", "entries": [...]}."""
    path_deny.check_path(path, what="--changes-dir")
    check_input_path(path, "--changes-dir")
    if not os.path.lexists(path):
        return {"status": "missing", "entries": []}, None
    if os.path.islink(path) or not os.path.isdir(path):
        raise SourceHealthError("--changes-dir is not a folder")
    listed = guarded_fs.listdir(path, what="--changes-dir")
    for n in listed:  # every listed path, ahead of the .json filter, the count check and file validation
        path_deny.check_path(os.path.join(path, n), what="--changes-dir")
    names = sorted(n for n in listed if n.endswith(".json") and not n.endswith(".brief.json"))
    if len(names) > MAX_CHANGES_FILES:
        raise SourceHealthError(f"--changes-dir: more than {MAX_CHANGES_FILES} changes files")
    entries, digest = [], hashlib.sha256()
    for n in names:
        full = os.path.join(path, n)
        if os.path.islink(full) or not os.path.isfile(full):
            raise SourceHealthError(f"changes file {n}: not a regular file (symlink or folder)")
        if os.path.getsize(full) > MAX_CHANGES_BYTES:
            raise SourceHealthError(f"changes file {n}: larger than {MAX_CHANGES_BYTES} bytes")
        with guarded_fs.open(full, "rb", what="--changes-dir") as fh:
            raw = fh.read(MAX_CHANGES_BYTES + 1)
        entries += _entries_from_doc(_json(raw, f"changes file {n}"), f"changes file {n}")
        digest.update(f"{n}:{_sha(raw)}\n".encode())
    return ({"status": "ok", "entries": entries},
            {"kind": "changes_dir", "file": os.path.basename(os.path.normpath(path)), "sha256": digest.hexdigest()})


def read_pc_json(path: str, roster):
    raw = _read_file(path, "--pc-json")
    doc = _json(raw, "--pc-json")
    if (not isinstance(doc, dict) or doc.get("format") != PC_FORMAT
            or type(doc.get("schema_version")) is not int or doc["schema_version"] != 1):
        raise SourceHealthError(f"--pc-json: not {PC_FORMAT} v1")
    try:
        validate_or_raise(doc, PC_SCHEMA)
    except SchemaError as exc:
        raise SourceHealthError(f"--pc-json: {str(exc)[:300]}") from None
    aw = doc["addonwell"]
    changes = {"status": aw["status"], "entries": []}
    if aw["status"] == "ok":
        for f in aw["files"]:
            label = f"Addonwell changes file {f['job']}.json"
            if f["unreadable"]:
                raise SourceHealthError(f"{label}: unreadable on the PC (fail closed)")
            changes["entries"] += _entries_from_doc(f, label)
    elif aw["files"]:
        raise SourceHealthError("--pc-json: addonwell status missing but files listed")
    ws = doc["wayscribe"]
    if ws["status"] == "missing" and ws["saves"]:
        raise SourceHealthError("--pc-json: wayscribe status missing but saves listed")
    seen = set()
    for s in ws["saves"]:
        key = s["character"].lower()
        if key in seen or ".." in key:
            raise SourceHealthError("--pc-json: a Wayscribe character is listed twice")
        if key not in roster:  # the collector must be given tracked names only; never echo the name
            raise SourceHealthError("--pc-json: an untracked character's Wayscribe save is listed (collector must "
                                    "get tracked names only; regenerate it with --print-collector)")
        seen.add(key)
    meta = {"kind": "pc_json", "file": os.path.basename(path), "sha256": _sha(raw)}
    return changes, (ws if ws["status"] == "ok" else None), meta


def _vkey(v: str):
    return tuple(int(x) for x in re.findall(r"\d+", v)), v


def _wayscribe_version(wayscribe, roster):
    """The addonVersion of the newest tracked save (highest clientBuild); older saves are stale, not drift."""
    saves = [s for s in (wayscribe or {}).get("saves", [])
             if s["character"].lower() in roster and s["addonVersion"] and not s["unreadable"]]
    builds = [int(s["clientBuild"]) for s in saves if s["clientBuild"]]
    if builds:
        saves = [s for s in saves if s["clientBuild"] and int(s["clientBuild"]) == max(builds)]
    versions = {s["addonVersion"] for s in saves}
    return max(versions, key=_vkey) if versions else None


def parser_rows(cfg, changes, wayscribe, roster, changes_note=True):
    rows, lines, quiet = [], [], []
    for p in cfg["parsers"]:
        names = {norm_name(n) for n in p["names"]}
        verified = p["verified_version"]
        row = {"addon": p["addon"], "status": "unknown", "verified_version": verified, "from_version": None,
               "to_version": None, "changed_ct": None, "version_source": p["version_source"]}
        if p["version_source"] == "wayscribe_meta":
            current = _wayscribe_version(wayscribe, roster)
            if current:
                if verified is None:
                    row.update(status="never_verified", to_version=current)
                elif norm_version(current) != norm_version(verified):
                    row.update(status="unverified_after_update", from_version=verified, to_version=current)
                else:
                    row.update(status="verified", to_version=verified)
        elif changes is not None and changes["status"] == "ok":
            mine = [(e["created"], i, e) for i, e in enumerate(changes["entries"]) if norm_name(e["name"]) in names]
            if not mine:
                row["status"] = "no_changes"
                quiet.append(p["addon"])
            else:
                created, _, e = max(mine, key=lambda t: (t[0], t[1]))
                row.update(from_version=e["from_version"], to_version=e["to_version"], changed_ct=_ct(created))
                if verified is None:
                    row["status"] = "never_verified"
                elif norm_version(e["to_version"]) == norm_version(verified):
                    row["status"] = "verified"
                else:
                    row["status"] = "unverified_after_update"
        rows.append(row)
        name = p["addon"]
        if row["status"] == "unverified_after_update":
            where = (f"selected in Addonwell {row['changed_ct']}" if row["changed_ct"]
                     else "seen in Wayscribe meta.addonVersion")
            lines.append(_line("warn", "parser_unverified_after_update", name,
                               f"{name} {row['from_version'] or '?'} → {row['to_version']} {where}; parser checked "
                               f"against {verified}: fields unverified until re-checked (used by {p['used_by']})."))
        elif row["status"] == "never_verified":
            lines.append(_line("info", "parser_never_verified", name,
                               f"{name} {row['to_version'] or ''}: parser never verified. {p['basis']}".replace("  ", " ")))
    if quiet:
        lines.append(_line("info", "parser_no_changes", "addonwell",
                           f"No Addonwell change seen for {', '.join(quiet)} (renamed in Addonwell, or installed "
                           "by hand?): trust rests on the verified baseline."))
    if changes is None and changes_note:
        lines.append(_line("info", "addonwell_changes_not_given", "addonwell",
                           "Addonwell update history not read (no --pc-json / --changes-dir): parser trust unknown."))
    elif changes is not None and changes["status"] == "missing":
        lines.append(_line("info", "addonwell_changes_missing", "addonwell",
                           "No Addonwell changes folder: parser trust unknown (not verified, not stale)."))
    return rows, lines


# ---------------------------------------------------------------- 2. builds

class SameHostRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to https://warcraftforever.com."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urllib.parse.urlsplit(newurl)
        if u.scheme != "https" or (u.hostname or "").lower() != CATALOG_HOST:
            raise SourceHealthError("catalog fetch: redirect off https://warcraftforever.com refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def http_get(url: str, limit: int) -> bytes:
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or (u.hostname or "").lower() != CATALOG_HOST:
        raise SourceHealthError("catalog fetch: only https://warcraftforever.com is allowed")
    opener = urllib.request.build_opener(SameHostRedirects)
    req = urllib.request.Request(url, headers={"User-Agent": "waypoint-source-health/1", "Accept": "application/json"})
    try:
        with opener.open(req, timeout=20) as resp:
            data = resp.read(limit + 1)
    except SourceHealthError:
        raise  # e.g. an off-host redirect: keep the reason
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
        raise SourceHealthError(f"catalog fetch failed: {type(exc).__name__}") from None
    if len(data) > limit:
        raise SourceHealthError(f"catalog fetch: response larger than {limit} bytes")
    return data


def catalog_from_manifest(doc, label: str) -> str:
    if not isinstance(doc, dict):
        raise SourceHealthError(f"{label}: not a JSON object")
    ch = doc.get("defaultChannel")
    channels = doc.get("channels")
    if not isinstance(ch, str) or not isinstance(channels, dict) or not isinstance(channels.get(ch), dict):
        raise SourceHealthError(f"{label}: no channels.<defaultChannel>")
    build = channels[ch].get("build")
    if not isinstance(build, str) or not BUILD_RE.match(build):
        raise SourceHealthError(f"{label}: channels.{ch}.build is not a 1.2.3.4 build string")
    return build


def pinned_rows(cfg, repo_root, catalog):
    rows, lines, inputs = [], [], []
    root = os.path.realpath(repo_root)
    for pin in cfg["pinned_builds"]:
        path = os.path.join(root, pin["file"])
        real = os.path.realpath(path)
        if not real.startswith(root + os.sep) or not os.path.isfile(real):
            raise SourceHealthError(f"pinned build file {pin['file']} not found in the repo")
        raw = _read_file(real, f"pinned build file {pin['file']}")  # same path guard + size cap as inputs
        doc = _json(raw, pin["file"])
        inputs.append({"kind": "pinned_build", "file": os.path.basename(real), "sha256": _sha(raw)})
        value = doc.get(pin["field"]) if isinstance(doc, dict) else None
        if not isinstance(value, str) or not BUILD_RE.match(value):
            raise SourceHealthError(f"{pin['file']} {pin['field']}: not a 1.2.3.4 build string")
        status = "unknown" if catalog is None else ("match" if value == catalog else "mismatch")
        rows.append({"file": pin["file"], "field": pin["field"], "build": value, "status": status})
        if status == "mismatch":
            lines.append(_line("warn", "pinned_build_mismatch", pin["file"],
                               f"{pin['file']} {pin['field']} pins {value}; Warcraft Forever catalog is {catalog}. "
                               f"{pin['fix']}"))
    return rows, lines, inputs


def client_rows(wayscribe, roster, catalog):
    out = {"status": "unknown", "build": None, "characters": []}
    lines = []
    if wayscribe is None:
        lines.append(_line("info", "client_build_unknown", "wayscribe",
                           "PC client build unknown (no Wayscribe save read): unknown, not 0."))
        return out, lines
    by_slug = {s["character"].lower(): s for s in wayscribe["saves"]}  # tracked only (checked on read)
    readable = [int(s["clientBuild"]) for s in by_slug.values() if not s["unreadable"] and s["clientBuild"]]
    newest = max(readable) if readable else None
    stale, unreadable = [], []
    for slug in roster:
        s = by_slug.get(slug)
        if s is None:
            continue
        build = s["clientBuild"] if not s["unreadable"] else None
        if build is None:
            status = "unreadable"
            unreadable.append(slug)
        else:
            status = "current" if int(build) == newest else "stale"
            if status == "stale":
                stale.append(f"{slug} ({build}, Wayscribe {s['addonVersion']})")
        out["characters"].append({"character": slug, "build": build,
                                  "addon_version": None if s["unreadable"] else s["addonVersion"], "status": status})
    if unreadable:
        lines.append(_line("warn", "wayscribe_meta_unreadable", "wayscribe",
                           f"Wayscribe meta unreadable for {', '.join(unreadable)}: client build and addon version unknown there."))
    if stale:
        lines.append(_line("info", "wayscribe_save_stale", "wayscribe",
                           f"Older Wayscribe saves (not logged in since the patch): {', '.join(stale)}; newest is {newest}."))
    if newest is None:
        lines.append(_line("info", "client_build_unknown", "wayscribe",
                           "PC client build unknown (no readable Wayscribe save for a tracked character)."))
        return out, lines
    out["build"] = str(newest)
    if catalog is None:
        return out, lines
    cat = int(catalog.rsplit(".", 1)[1])
    out["status"] = "match" if cat == newest else "mismatch"
    if newest < cat:
        lines.append(_line("warn", "client_build_behind_catalog", "wayscribe",
                           f"PC client build {newest} (newest tracked Wayscribe save) is behind the catalog {catalog}: "
                           "patch the game and open Addonwell for addon updates before raid."))
    elif newest > cat:
        lines.append(_line("warn", "catalog_behind_client", "catalog",
                           f"Warcraft Forever catalog {catalog} is behind the PC client build {newest}: item data may "
                           "predate the patch; no new-raid item suggestions until it catches up."))
    return out, lines


# ---------------------------------------------------------------- 3. SavedVariables headline

def _load_snapshot(path: str, flag: str, want_date: str):
    raw = _read_file(path, flag)
    doc = _json(raw, os.path.basename(path))
    if not isinstance(doc, dict) or doc.get("format") != "waypoint-daily-snapshot":
        raise SourceHealthError(f"{flag}: {os.path.basename(path)} is not a waypoint-daily-snapshot")
    v = doc.get("schema_version")
    from .schema_check import CONTRACT_DIR
    if type(v) is not int or not os.path.isfile(os.path.join(CONTRACT_DIR, f"v{v}", "daily-snapshot.schema.json")):
        raise SourceHealthError(f"{flag}: {os.path.basename(path)} has unsupported schema_version {v!r}")
    if v < 3:
        raise SourceHealthError(f"{flag}: {os.path.basename(path)} is schema_version {v}; need 3 or later")
    try:
        validate_or_raise(doc, f"v{v}/daily-snapshot.schema.json")
    except SchemaError as exc:
        raise SourceHealthError(f"{flag}: {os.path.basename(path)}: {str(exc)[:300]}") from None
    if doc.get("date") != want_date:
        raise SourceHealthError(f"{flag}: {os.path.basename(path)} is for {doc.get('date')}, not {want_date}")
    return doc, raw


def history_block(hist_dir, day: _date, today_doc):
    """-> (history, today's doc read from --history or None, inputs). A missing day is unknown:
    it is listed in missing_days and ends a no-data run as "at least N", never as ok."""
    if os.path.islink(hist_dir) or not os.path.isdir(hist_dir):
        raise SourceHealthError("--history is not a folder")
    inputs, statuses, missing = [], {}, []

    def load(d):
        p = os.path.join(hist_dir, f"{d}.json")
        if not os.path.lexists(p):
            return None
        doc, raw = _load_snapshot(p, "--history", d)
        inputs.append({"kind": "history_snapshot", "file": f"{d}.json", "sha256": _sha(raw)})
        return doc

    for back in range(HISTORY_DAYS - 1, 0, -1):
        d = (day - timedelta(days=back)).isoformat()
        doc = load(d)
        if doc is None:
            missing.append(d)
        else:
            statuses[d] = doc["pc_status"]
    today, from_history = day.isoformat(), None
    if today_doc is None:
        today_doc = from_history = load(today)
    if today_doc is None:
        missing.append(today)
    else:
        statuses[today] = today_doc["pc_status"]
    bad = [{"date": d, "pc_status": st} for d, st in sorted(statuses.items()) if st != "ok"]
    streak, at_least, d = 0, False, day
    if statuses.get(today, "ok") != "ok":
        while True:
            iso = d.isoformat()
            if iso in statuses:
                st = statuses[iso]
            elif (day - d).days >= HISTORY_DAYS:  # past the window: follow the run further back
                doc = load(iso)
                st = doc["pc_status"] if doc else None
            else:
                st = None
            if st is None:
                at_least = True
                break
            if st == "ok":
                break
            streak += 1
            if streak >= STREAK_SCAN_DAYS:
                at_least = True
                break
            d -= timedelta(days=1)
    return ({"window_days": HISTORY_DAYS, "bad_days": bad, "missing_days": missing, "streak": streak,
             "streak_at_least": at_least}, from_history, inputs)


def snapshot_lines(doc, history):
    lines = []
    st, reason, day = doc["pc_status"], doc.get("pc_reason"), doc["date"]
    if st != "ok":
        text = f"No character data for {day}: daily snapshot pc_status {st}" + (f" ({reason})" if reason else "") + "."
        if history and history["streak"] >= 2:
            first = (_date.fromisoformat(day) - timedelta(days=history["streak"] - 1)).isoformat()
            text += f" {'at least ' if history['streak_at_least'] else ''}{history['streak']} days in a row since {first}."
        lines.append(_line("error", f"pc_{st}", "daily_snapshot", text))
    for name, sst in sorted(doc.get("sections", {}).items()):
        if name == "characters" and st != "ok":
            continue
        if sst in BAD_SECTIONS:
            extra = doc.get(name, {}).get("reason") if isinstance(doc.get(name), dict) else None
            lines.append(_line("warn", f"section_{name}_{sst}", "daily_snapshot",
                               f"Daily snapshot section {name}: {sst}" + (f" ({extra})" if isinstance(extra, str) and extra else "") + "."))
    grouped = {}
    for w in doc.get("warnings", []):
        grouped.setdefault(w["code"], []).append(w["text"])
    for code, texts in sorted(grouped.items()):
        lines.append(_line("info", code, "daily_snapshot", " ".join(texts)))
    return lines


def load_addons(path: str, want_date: str):
    raw = _read_file(path, "--addons-json")
    doc = _json(raw, os.path.basename(path))
    if not isinstance(doc, dict) or (doc.get("format"), doc.get("schema_version")) != ("waypoint-addon-integrations", 1):
        raise SourceHealthError("--addons-json: not waypoint-addon-integrations v1")
    try:
        validate_or_raise(doc, "v1/addon-integrations.schema.json")
    except SchemaError as exc:
        raise SourceHealthError(f"--addons-json: {str(exc)[:300]}") from None
    if doc["date"] != want_date:
        raise SourceHealthError(f"--addons-json is for {doc['date']}, not {want_date}")
    return doc, raw


def addons_block(doc):
    lines = []
    st = doc["pc_status"]
    if st != "ok":
        lines.append(_line("error", f"addons_{st}", "addon_integrations",
                           f"No addon SavedVariables for {doc['date']}: addon report pc_status {st}"
                           + (f" ({doc['pc_reason']})" if doc.get("pc_reason") else "") + "."))
    unreadable = sorted({w["code"] for w in doc["warnings"] if w["code"].endswith("_unreadable")})
    other = {}
    for w in doc["warnings"]:
        if w["code"].endswith("_unreadable"):
            lines.append(_line("warn", w["code"], "addon_integrations", w["text"]))
        else:
            other.setdefault(w["code"], []).append(w["text"])
    for code, texts in sorted(other.items()):  # drift signals such as flb_entry_skipped: info, never dropped
        lines.append(_line("info", code, "addon_integrations", " ".join(texts)))
    au = doc["auctionator"]
    if st == "ok" and au["status"] != "ok" and "auctionator_unreadable" not in unreadable:
        lines.append(_line("warn", f"auctionator_{au['status']}", "addon_integrations",
                           f"Auctionator SavedVariables {au['status']} (realm {au.get('realm')}): no fallback prices."))
    missing = {}
    chars = doc["characters"]
    for c in chars:
        for key, val in c.items():
            if isinstance(val, dict) and val.get("status") == "missing":
                missing.setdefault(key, []).append(c["slug"])
    partial = []
    for key, slugs in sorted(missing.items()):
        if st == "ok" and chars and len(slugs) == len(chars):
            lines.append(_line("warn", "addon_missing_for_all_characters", "addon_integrations",
                               f"{key}: no save for any tracked character (addon off, renamed file, or not logged in)."))
        else:
            partial.append(f"{key} ({', '.join(slugs)})")
    if partial:
        lines.append(_line("info", "addon_missing_for_characters", "addon_integrations",
                           "No save yet for some characters: " + "; ".join(partial) + "."))
    return {"pc_status": st, "unreadable": unreadable, "missing": dict(sorted(missing.items()))}, lines


# ---------------------------------------------------------------- build / output

def build(args) -> dict:
    try:
        day = _date.fromisoformat(args.date)
    except (TypeError, ValueError):
        raise SourceHealthError(f"--date {args.date!r} is not YYYY-MM-DD") from None
    cfg, cfg_meta = load_config(args.config)
    roster, roster_meta = load_roster(args.tracked_characters)
    repo_root = args.repo_root or ROOT
    path_deny.check_path(repo_root, what="--repo-root")
    check_input_path(repo_root, "--repo-root")
    inputs, headline = [], []

    changes, wayscribe, changes_note = None, None, True
    if args.pc_json:
        if _exists(args.pc_json, "--pc-json"):
            changes, wayscribe, meta = read_pc_json(args.pc_json, set(roster))
            inputs.append(meta)
        else:
            changes_note = False
            headline.append(_line("info", "pc_json_missing", "pc_json",
                                  "No PC digest for today (PC offline or collector not run): parser trust and PC "
                                  "client build unknown."))
    if args.changes_dir:
        changes, meta = read_changes_dir(args.changes_dir)
        if meta:
            inputs.append(meta)

    catalog, cat_source = None, None
    if args.catalog_manifest:
        if _exists(args.catalog_manifest, "--catalog-manifest"):
            raw = _read_file(args.catalog_manifest, "--catalog-manifest", MAX_MANIFEST_BYTES)
            catalog = catalog_from_manifest(_json(raw, "--catalog-manifest"), "--catalog-manifest")
            cat_source = "manifest_file"
            inputs.append({"kind": "catalog_manifest", "file": os.path.basename(args.catalog_manifest), "sha256": _sha(raw)})
        else:
            headline.append(_line("info", "catalog_manifest_missing", "catalog",
                                  "Saved catalog manifest not found: catalog build unknown."))
    elif args.fetch_catalog:
        raw = http_get(cfg["catalog_manifest_url"], MAX_MANIFEST_BYTES)
        catalog, cat_source = catalog_from_manifest(_json(raw, "catalog manifest"), "catalog manifest"), "manifest_fetch"
        inputs.append({"kind": "catalog_fetch", "file": "manifest", "sha256": _sha(raw)})
    elif args.catalog_build:
        if not BUILD_RE.match(args.catalog_build):
            raise SourceHealthError("--catalog-build must look like 1.60.1.71139")
        catalog, cat_source = args.catalog_build, "flag"

    parsers, lines = parser_rows(cfg, changes, wayscribe, set(roster), changes_note)
    headline += lines
    pinned, lines, pin_inputs = pinned_rows(cfg, repo_root, catalog)
    headline += lines
    inputs += pin_inputs
    client, lines = client_rows(wayscribe, roster, catalog)
    headline += lines
    if catalog is None:
        headline.append(_line("info", "catalog_build_unknown", "catalog",
                              "Catalog build not checked (no --catalog-manifest / --fetch-catalog / --catalog-build): "
                              "pinned and client builds unknown."))

    snap_doc = None
    if args.snapshot:
        if _exists(args.snapshot, "--snapshot"):
            snap_doc, raw = _load_snapshot(args.snapshot, "--snapshot", day.isoformat())
            inputs.append({"kind": "snapshot", "file": os.path.basename(args.snapshot), "sha256": _sha(raw)})
        else:
            headline.append(_line("warn", "snapshot_missing", "daily_snapshot",
                                  f"No daily snapshot file for {day.isoformat()}: character SavedVariables unknown."))
    history = None
    if args.history:
        if _exists(args.history, "--history"):
            history, from_history, hist_inputs = history_block(args.history, day, snap_doc)
            inputs += hist_inputs
            if snap_doc is None and from_history is not None:
                snap_doc = from_history
            if snap_doc is None:
                headline.append(_line("warn", "snapshot_today_missing", "history",
                                      f"No daily snapshot for {day.isoformat()} in --history: today's SavedVariables "
                                      "unknown (counted as missing, not ok)."))
        else:
            headline.append(_line("warn", "history_missing", "history",
                                  "Snapshot history folder not found: run of no-data days unknown."))
    if snap_doc:
        headline += snapshot_lines(snap_doc, history)
    elif not args.snapshot and not args.history:
        headline.append(_line("info", "snapshot_not_given", "daily_snapshot",
                              "Daily snapshot not checked (no --snapshot / --history)."))
    if history and history["bad_days"]:
        first_bad = day - timedelta(days=history["streak"] - 1) if history["streak"] else None
        earlier = [b for b in history["bad_days"] if first_bad is None or b["date"] < first_bad.isoformat()]
        if earlier:
            days = ", ".join(f"{b['date']} {b['pc_status']}" for b in earlier)
            text = (f"pc_status was not ok on {len(earlier)} of the last {HISTORY_DAYS} days ({days})."
                    if not history["streak"] else f"Also not ok earlier in the last {HISTORY_DAYS} days: {days}.")
            headline.append(_line("info", "recent_no_data_days", "history", text))

    addons = None
    if args.addons_json:
        if _exists(args.addons_json, "--addons-json"):
            adoc, raw = load_addons(args.addons_json, day.isoformat())
            inputs.append({"kind": "addons_json", "file": os.path.basename(args.addons_json), "sha256": _sha(raw)})
            addons, lines = addons_block(adoc)
            headline += lines
        else:
            headline.append(_line("warn", "addons_missing", "addon_integrations",
                                  f"No addon report file for {day.isoformat()}: addon SavedVariables unknown."))
    else:
        headline.append(_line("info", "addons_not_given", "addon_integrations",
                              "Addon report not checked (no --addons-json)."))
    if snap_doc is None and addons is None:
        headline.append(_line("warn", "no_savedvariables_evidence", "savedvariables",
                              "No SavedVariables evidence read (no daily snapshot or addon report): health cannot be OK."))

    inputs += [cfg_meta, roster_meta]
    headline.sort(key=lambda h: (LEVEL_RANK[h["level"]], h["code"], h["source"], h["text"]))
    levels = {h["level"] for h in headline}
    status = "error" if "error" in levels else "warn" if "warn" in levels else "ok"
    snapshot = None
    if snap_doc:
        snapshot = {"schema_version": snap_doc["schema_version"], "pc_status": snap_doc["pc_status"],
                    "pc_reason": snap_doc.get("pc_reason"), "sections": dict(sorted(snap_doc.get("sections", {}).items()))}
    doc = {
        "format": FORMAT, "schema_version": VERSION, "date": day.isoformat(), "timezone": TZ_NAME,
        "status": status, "headline": headline, "parsers": parsers,
        "builds": {"catalog": {"status": "ok" if catalog else "unknown", "build": catalog, "source": cat_source},
                   "pinned": pinned, "client": client},
        "savedvariables": {"snapshot": snapshot, "addons": addons, "history": history},
        "inputs": sorted(inputs, key=lambda i: (i["kind"], i["file"])),
    }
    validate_or_raise(doc, SCHEMA)
    return doc


def lines(doc) -> list[str]:
    n_err = sum(h["level"] == "error" for h in doc["headline"])
    n_warn = sum(h["level"] == "warn" for h in doc["headline"])
    out = [f"Source health {doc['date']}: {doc['status'].upper()} ({n_err} errors, {n_warn} warnings)"]
    out += [f"{h['level'].upper()} {h['text']}" for h in doc["headline"]]
    return out


def _dump(doc) -> str:
    return json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def out_path(out_dir: str, day: str) -> str:
    return os.path.join(out_dir, f"{OUT_PREFIX}{day}.json")


def check_out(args) -> None:
    """--out may never replace an input: refuse when the output file is an input file, or the
    output folder is the --history folder (where the daily snapshots live)."""
    path_deny.check_path(args.out, what="--out")
    check_input_path(args.out, "--out")
    target = os.path.realpath(out_path(args.out, args.date))
    for flag in ("pc_json", "snapshot", "addons_json", "catalog_manifest", "config", "tracked_characters"):
        given = getattr(args, flag)
        if given and os.path.realpath(given) == target:
            raise SourceHealthError(f"--out would overwrite the --{flag.replace('_', '-')} input")
    if args.history and os.path.realpath(args.history) == os.path.realpath(args.out):
        raise SourceHealthError("--out must not be the --history folder (daily snapshots live there)")


def write_out(out_dir: str, doc) -> str:
    path_deny.check_path(out_dir, what="--out")  # a denied output is refused before any folder or temp file is made
    guarded_fs.makedirs(out_dir, exist_ok=True, what="--out")
    path = out_path(out_dir, doc["date"])
    data = _dump(doc).encode("utf-8")
    if os.path.isfile(path) and not os.path.islink(path):
        with guarded_fs.open(path, "rb", what="--out") as fh:
            if fh.read() == data:
                return path  # unchanged content is not rewritten
    fd, tmp = guarded_fs.mkstemp(out_dir, prefix=".source-health-", suffix=".json", what="--out")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        guarded_fs.replace(tmp, path, what="--out")
    finally:
        if os.path.exists(tmp):
            guarded_fs.unlink(tmp, what="--out")
    return path


def deny_block(text: str) -> str:
    """The collector text with the $Deny lines at the top of its deny block regenerated from
    waypoint.path_deny (one source) and str.casefold ($DenyFold: every code point it changes, hex);
    the PowerShell port of the rule below them is kept as written."""
    def q(item):
        return "'" + item.replace("'", "''") + "'"
    lists = {"Names": sorted(path_deny.DENY_NAMES), "Words": path_deny.DENY_WORDS,
             "Trees": sorted("/".join(t) for t in path_deny._TREES)}
    lines = [f"$Deny{k} = @({', '.join(map(q, v))})\n" for k, v in lists.items()]
    lines += [f"$DenyCode = {q(path_deny.CODE)}\n", f"$DenyUnresolved = {q(path_deny.UNRESOLVED)}\n"]
    fold = {c: f for c in range(sys.maxunicode + 1) if (f := chr(c).casefold()) != chr(c)}
    lines += [f"# DenyFold: generated by Python {platform.python_version()}, unicodedata {unicodedata.unidata_version}\n",
              "$DenyFold = '" + ";".join(f"{c:X}=" + " ".join(f"{ord(x):X}" for x in f) for c, f in fold.items()) + "'\n"]
    if text.count(DENY_BEGIN) != 1 or text.count(DENY_END) != 1 or text.index(DENY_BEGIN) > text.index(DENY_END):
        raise SourceHealthError("collector script has no generated deny block")
    return re.sub(r"(?m)^(# BEGIN GENERATED DENY RULE.*\n)(?:(?:\$|# )Deny.*\n)*", lambda m: m.group(1) + "".join(lines), text)


def print_collector(tracked_characters=None) -> str:
    """The PC collector with $Characters filled from the tracked roster ($WowAccount stays a placeholder)."""
    if tracked_characters:
        path_deny.check_path(tracked_characters, what="--tracked-characters")
        check_input_path(tracked_characters, "--tracked-characters")
    names = [f"{n}-{s}" for n, s in load_characters(tracked_characters)]
    for name in names:
        if not re.match(r"^[^\\/.\s'-]+-[^\\/.\s'-]+$", name):
            raise SourceHealthError("tracked character name not usable in the collector")
    with guarded_fs.open(PS1, encoding="utf-8", what="collector script") as fh:
        text = deny_block(fh.read())
    if text.count(CHARACTERS_PLACEHOLDER) != 1:
        raise SourceHealthError("collector script has no $Characters placeholder")
    return text.replace(CHARACTERS_PLACEHOLDER, "$Characters = @(" + ", ".join(f"'{n}'" for n in names) + ")")


@guarded_fs.exits_2_on_denial("source_health: FAILED")
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.source_health", description=__doc__.split("\n\n")[0])
    ap.add_argument("--date")
    ap.add_argument("--print-collector", action="store_true",
                    help="print scripts/pc/source-health-collect.ps1 with $Characters from the tracked roster")
    ap.add_argument("--pc-json")
    ap.add_argument("--changes-dir")
    cat = ap.add_mutually_exclusive_group()
    cat.add_argument("--catalog-manifest")
    cat.add_argument("--fetch-catalog", action="store_true")
    cat.add_argument("--catalog-build")
    ap.add_argument("--snapshot")
    ap.add_argument("--addons-json")
    ap.add_argument("--history")
    ap.add_argument("--config")
    ap.add_argument("--tracked-characters")
    ap.add_argument("--repo-root")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--json", action="store_true", help="print JSON (the default)")
    mode.add_argument("--print-lines", action="store_true")
    ap.add_argument("--out", help=f"folder; writes {OUT_PREFIX}<date>.json (never over an input)")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    for flag in ("pc_json", "changes_dir", "snapshot", "addons_json", "history", "config", "tracked_characters",
                 "repo_root", "out", "catalog_manifest"):
        if getattr(args, flag) is not None:
            path_deny.check_path(getattr(args, flag), what="--" + flag.replace("_", "-"))
    try:
        if args.print_collector:
            text = print_collector(args.tracked_characters)
            sys.stdout.write(text)
            return 0
        if not args.date:
            raise SourceHealthError("--date is required")
        if args.pc_json and args.changes_dir:
            raise SourceHealthError("give --pc-json or --changes-dir, not both")
        if args.out:
            check_out(args)
        doc = build(args)
        if args.out:
            write_out(args.out, doc)
    except guarded_fs.CredentialPathDenied:
        raise  # exits_2_on_denial prints the one refusal line
    except (SourceHealthError, InputRefused, SchemaError, TrackedConfigError) as exc:
        print(f"source_health: error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"source_health: error: {type(exc).__name__}: {exc.strerror}", file=sys.stderr)
        return 2
    except Exception as exc:  # anything else still exits 2 with nothing on stdout (the routine handles 2 only)
        print(f"source_health: error: unexpected {type(exc).__name__}", file=sys.stderr)
        return 2
    sys.stdout.write("\n".join(lines(doc)) + "\n" if args.print_lines else _dump(doc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
