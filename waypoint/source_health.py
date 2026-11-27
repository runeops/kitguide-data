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
import hashlib
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import date as _date, datetime, timedelta

from .daily_snapshot import InputRefused, check_input_path
from .schema_check import SchemaError, validate_or_raise
from .tracked_items import TrackedConfigError, load_characters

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
    check_input_path(path, flag)
    if os.path.islink(path) or not os.path.isfile(path):
        raise SourceHealthError(f"{flag}: {os.path.basename(path)} is not a regular file")
    if os.path.getsize(path) > limit:
        raise SourceHealthError(f"{flag}: {os.path.basename(path)} is larger than {limit} bytes")
    with open(path, "rb") as fh:
        return fh.read(limit + 1)


def _json(data: bytes, label: str):
    try:
        return json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise SourceHealthError(f"{label}: not valid UTF-8 JSON ({type(exc).__name__})") from None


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
        check_input_path(path, "--tracked-characters")
    chars = load_characters(path)
    src = path or os.path.join(ROOT, "config", "tracked_characters.json")
    with open(src, "rb") as fh:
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
    check_input_path(path, "--changes-dir")
    if not os.path.lexists(path):
        return {"status": "missing", "entries": []}, None
    if os.path.islink(path) or not os.path.isdir(path):
        raise SourceHealthError("--changes-dir is not a folder")
    names = sorted(n for n in os.listdir(path) if n.endswith(".json") and not n.endswith(".brief.json"))
    if len(names) > MAX_CHANGES_FILES:
        raise SourceHealthError(f"--changes-dir: more than {MAX_CHANGES_FILES} changes files")
    entries, digest = [], hashlib.sha256()
    for n in names:
        full = os.path.join(path, n)
        if os.path.islink(full) or not os.path.isfile(full):
            raise SourceHealthError(f"changes file {n}: not a regular file (symlink or folder)")
        if os.path.getsize(full) > MAX_CHANGES_BYTES:
            raise SourceHealthError(f"changes file {n}: larger than {MAX_CHANGES_BYTES} bytes")
        with open(full, "rb") as fh:
            raw = fh.read(MAX_CHANGES_BYTES + 1)
        entries += _entries_from_doc(_json(raw, f"changes file {n}"), f"changes file {n}")
        digest.update(f"{n}:{_sha(raw)}\n".encode())
    return ({"status": "ok", "entries": entries},
            {"kind": "changes_dir", "file": os.path.basename(os.path.normpath(path)), "sha256": digest.hexdigest()})


def read_pc_json(path: str):
    raw = _read_file(path, "--pc-json")
    doc = _json(raw, "--pc-json")
    if not isinstance(doc, dict) or (doc.get("format"), doc.get("schema_version")) != (PC_FORMAT, 1):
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
        seen.add(key)
    meta = {"kind": "pc_json", "file": os.path.basename(path), "sha256": _sha(raw)}
    return changes, (ws if ws["status"] == "ok" else None), meta


def parser_rows(cfg, changes, wayscribe, roster):
    rows, lines = [], []
    for p in cfg["parsers"]:
        names = {norm_name(n) for n in p["names"]}
        verified = p["verified_version"]
        row = {"addon": p["addon"], "status": "unknown", "verified_version": verified, "from_version": None,
               "to_version": None, "changed_ct": None, "version_source": p["version_source"]}
        if p["version_source"] == "wayscribe_meta":
            versions = sorted({s["addonVersion"] for s in (wayscribe or {}).get("saves", [])
                               if s["character"].lower() in roster and s["addonVersion"] and not s["unreadable"]})
            if versions:
                drift = [v for v in versions if norm_version(v) != norm_version(verified)]
                if verified is None:
                    row.update(status="never_verified", to_version=versions[0])
                elif drift:
                    row.update(status="unverified_after_update", from_version=verified, to_version=drift[0])
                else:
                    row.update(status="verified", to_version=verified)
        elif changes is not None and changes["status"] == "ok":
            mine = [(e["created"], i, e) for i, e in enumerate(changes["entries"]) if norm_name(e["name"]) in names]
            if not mine:
                row["status"] = "no_changes"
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
    if changes is None:
        lines.append(_line("info", "addonwell_changes_not_given", "addonwell",
                           "Addonwell update history not read (no --pc-json / --changes-dir): parser trust unknown."))
    elif changes["status"] == "missing":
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
    except (urllib.error.URLError, OSError, ValueError) as exc:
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
    rows, lines = [], []
    root = os.path.realpath(repo_root)
    for pin in cfg["pinned_builds"]:
        path = os.path.join(root, pin["file"])
        real = os.path.realpath(path)
        if not real.startswith(root + os.sep) or not os.path.isfile(real):
            raise SourceHealthError(f"pinned build file {pin['file']} not found in the repo")
        with open(real, "rb") as fh:
            doc = _json(fh.read(MAX_INPUT_BYTES), pin["file"])
        value = doc.get(pin["field"]) if isinstance(doc, dict) else None
        if not isinstance(value, str) or not BUILD_RE.match(value):
            raise SourceHealthError(f"{pin['file']} {pin['field']}: not a 1.2.3.4 build string")
        status = "unknown" if catalog is None else ("match" if value == catalog else "mismatch")
        rows.append({"file": pin["file"], "field": pin["field"], "build": value, "status": status})
        if status == "mismatch":
            lines.append(_line("warn", "pinned_build_mismatch", pin["file"],
                               f"{pin['file']} {pin['field']} pins {value}; Warcraft Forever catalog is {catalog}. "
                               f"{pin['fix']}"))
    return rows, lines


def client_rows(wayscribe, roster, catalog):
    out = {"status": "unknown", "build": None, "characters": [], "ignored_saves": 0}
    lines = []
    if wayscribe is None:
        lines.append(_line("info", "client_build_unknown", "wayscribe",
                           "PC client build unknown (no Wayscribe save read): unknown, not 0."))
        return out, lines
    by_slug = {}
    for s in wayscribe["saves"]:
        slug = s["character"].lower()
        if slug in roster:
            by_slug[slug] = s
        else:
            out["ignored_saves"] += 1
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
                stale.append(f"{slug} ({build})")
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


def history_block(hist_dir, day: _date, today_status):
    check_input_path(hist_dir, "--history")
    if os.path.islink(hist_dir) or not os.path.isdir(hist_dir):
        raise SourceHealthError("--history is not a folder")
    statuses, missing = {}, []
    for back in range(HISTORY_DAYS - 1, 0, -1):
        d = (day - timedelta(days=back)).isoformat()
        p = os.path.join(hist_dir, f"{d}.json")
        if not os.path.lexists(p):
            missing.append(d)
            continue
        doc, _ = _load_snapshot(p, "--history", d)
        statuses[d] = doc["pc_status"]
    today = day.isoformat()
    if today_status is None:
        p = os.path.join(hist_dir, f"{today}.json")
        if os.path.lexists(p):
            today_status = _load_snapshot(p, "--history", today)[0]["pc_status"]
    if today_status is not None:
        statuses[today] = today_status
    bad = [{"date": d, "pc_status": s} for d, s in sorted(statuses.items()) if s != "ok"]
    streak, d = 0, day
    while statuses.get(d.isoformat(), "ok") != "ok":
        streak += 1
        d -= timedelta(days=1)
    return {"window_days": HISTORY_DAYS, "bad_days": bad, "missing_days": missing, "streak": streak}


def snapshot_lines(doc, history):
    lines = []
    st, reason, day = doc["pc_status"], doc.get("pc_reason"), doc["date"]
    if st != "ok":
        text = f"No character data for {day}: daily snapshot pc_status {st}" + (f" ({reason})" if reason else "") + "."
        if history and history["streak"] >= 2:
            first = (_date.fromisoformat(day) - timedelta(days=history["streak"] - 1)).isoformat()
            text += f" {history['streak']} days in a row since {first}."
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
    for w in doc["warnings"]:
        if w["code"].endswith("_unreadable"):
            lines.append(_line("warn", w["code"], "addon_integrations", w["text"]))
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
    except ValueError:
        raise SourceHealthError(f"--date {args.date!r} is not YYYY-MM-DD") from None
    cfg, cfg_meta = load_config(args.config)
    roster, roster_meta = load_roster(args.tracked_characters)
    repo_root = args.repo_root or ROOT
    check_input_path(repo_root, "--repo-root")
    inputs, headline = [], []

    changes, wayscribe = None, None
    if args.pc_json:
        changes, wayscribe, meta = read_pc_json(args.pc_json)
        inputs.append(meta)
    if args.changes_dir:
        changes, meta = read_changes_dir(args.changes_dir)
        if meta:
            inputs.append(meta)

    catalog, cat_source = None, None
    if args.catalog_manifest:
        raw = _read_file(args.catalog_manifest, "--catalog-manifest", MAX_MANIFEST_BYTES)
        catalog, cat_source = catalog_from_manifest(_json(raw, "--catalog-manifest"), "--catalog-manifest"), "manifest_file"
        inputs.append({"kind": "catalog_manifest", "file": os.path.basename(args.catalog_manifest), "sha256": _sha(raw)})
    elif args.fetch_catalog:
        raw = http_get(cfg["catalog_manifest_url"], MAX_MANIFEST_BYTES)
        catalog, cat_source = catalog_from_manifest(_json(raw, "catalog manifest"), "catalog manifest"), "manifest_fetch"
        inputs.append({"kind": "catalog_fetch", "file": "manifest", "sha256": _sha(raw)})
    elif args.catalog_build:
        if not BUILD_RE.match(args.catalog_build):
            raise SourceHealthError("--catalog-build must look like 1.60.1.71139")
        catalog, cat_source = args.catalog_build, "flag"

    parsers, lines = parser_rows(cfg, changes, wayscribe, set(roster))
    headline += lines
    pinned, lines = pinned_rows(cfg, repo_root, catalog)
    headline += lines
    client, lines = client_rows(wayscribe, roster, catalog)
    headline += lines
    if catalog is None:
        headline.append(_line("info", "catalog_build_unknown", "catalog",
                              "Catalog build not checked (no --catalog-manifest / --fetch-catalog / --catalog-build): "
                              "pinned and client builds unknown."))

    snap_doc = None
    if args.snapshot:
        snap_doc, raw = _load_snapshot(args.snapshot, "--snapshot", day.isoformat())
        inputs.append({"kind": "snapshot", "file": os.path.basename(args.snapshot), "sha256": _sha(raw)})
    history = history_block(args.history, day, snap_doc["pc_status"] if snap_doc else None) if args.history else None
    if snap_doc:
        headline += snapshot_lines(snap_doc, history)
    elif history and history["streak"]:
        headline.append(_line("error", "pc_no_data_streak", "history",
                              f"pc_status not ok for {history['streak']} day(s) in a row up to {day.isoformat()}."))
    if history and history["streak"] == 0 and history["bad_days"]:
        days = ", ".join(f"{b['date']} {b['pc_status']}" for b in history["bad_days"])
        headline.append(_line("info", "recent_no_data_days", "history",
                              f"pc_status was not ok on {len(history['bad_days'])} of the last {HISTORY_DAYS} days ({days})."))
    addons = None
    if args.addons_json:
        adoc, raw = load_addons(args.addons_json, day.isoformat())
        inputs.append({"kind": "addons_json", "file": os.path.basename(args.addons_json), "sha256": _sha(raw)})
        addons, lines = addons_block(adoc)
        headline += lines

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


def write_out(out_dir: str, doc) -> str:
    check_input_path(out_dir, "--out")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{doc['date']}.json")
    text = _dump(doc)
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            if fh.read() == text:
                return path
    fd, tmp = tempfile.mkstemp(dir=out_dir, prefix=".source-health-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.source_health", description=__doc__.split("\n\n")[0])
    ap.add_argument("--date", required=True)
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
    ap.add_argument("--out")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    try:
        if args.pc_json and args.changes_dir:
            raise SourceHealthError("give --pc-json or --changes-dir, not both")
        if args.out:
            check_input_path(args.out, "--out")
        doc = build(args)
        if args.out:
            write_out(args.out, doc)
    except (SourceHealthError, InputRefused, SchemaError, TrackedConfigError, OSError) as exc:
        msg = str(exc) if not isinstance(exc, OSError) else f"{type(exc).__name__}: {exc.strerror}"
        print(f"source_health: error: {msg}", file=sys.stderr)
        return 2
    sys.stdout.write("\n".join(lines(doc)) + "\n" if args.print_lines else _dump(doc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
