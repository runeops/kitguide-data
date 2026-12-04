"""Addon-checks writer (KGD-C8): one deterministic ``addon-checks`` v1 document from the feature catalog
and the evidence supplied (an ``addon-toc`` scan and/or an Addonwell collection).

    python3 scripts/addon_checks.py --generated-at ISO_UTC [--catalog PATH] [--toc-scan PATH]
                                    [--collection PATH] [--out FILE]

One ``presence`` check per distinct catalog owner addon (same owner: same normalized url, else same
name). Status rules: with a scan, every owner folder listed in it (any record status) is ``pass``,
any folder absent is ``fail``; without a scan, an owner whose publisher url is listed in the
collection is ``pass`` and any other is ``unknown`` (the collection lists only Addonwell-managed
addons; a row with the same name but another url proves nothing); with neither, ``unknown``.
Never 0, never false. Evidence holds only fixed phrases, counts, TOC status codes and the first 12
hex digits of the sha256 of each input's bytes (never a path or folder name) and is never shortened:
an over-long field fails validation. ``why`` is a fixed template over the owner's feature keys (no
catalog free text is copied). Every catalog text the writer reads and every output text goes
through private_findings (PC paths, waypoint.db, secret-like key names and key/value shapes such as
``password: <value>``, GUIDs and account ids, machine names): a value that looks private refuses. No
refusal names an input value or path (only the option, the JSON field path, and a value's type or
length). --out in a WoW folder refuses (in_wow_folder); WoW folders are only ever read.

Output: sorted-key, 2-space, ASCII JSON with \\n newlines on every OS, validated (the stdlib
validator in scripts/addonwell_export.py, this module's own limits, and jsonschema when it is
installed) before anything is written. Exit 0 ok, 2 refused (reason on stderr, nothing on stdout,
--out untouched). Stdlib only, Python >= 3.11, Windows and Linux. Reads only the files it is given
(each once, size-capped, never through a symlink) and the two schema files; writes only --out (a
temp file in the same directory, then os.replace) or stdout. Details: docs/addon-checks.md.
"""
from __future__ import annotations

import contextlib
import datetime
import errno
import hashlib
import importlib.util
import json
import os
import re
import stat
import sys
import unicodedata

from waypoint import schema_check
from waypoint import toc_reader as tr
from waypoint.lua_sv import FORBIDDEN_NAMES

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CATALOG = os.path.join(ROOT, "contract", "v1", "seed", "feature-catalog.json")
EXPORT_SCRIPT = os.path.join(ROOT, "scripts", "addonwell_export.py")
TOC_SCHEMA = "v1/addon-toc.schema.json"

MAX_INPUT_BYTES = 1 << 20  # catalog and collection
MAX_SCAN_BYTES = 8 << 20  # addon-toc scan (up to 2000 records)
MAX_CHECKS = 30  # schema maxItems; batching is a later slice
MAX_NAMES = 3  # missing catalog folder names spelled out in a fail observed, while they fit
EXIT_OK, EXIT_REFUSED = 0, 2
ID_PREFIX = "presence."
SLUG_MAX = 80 - len(ID_PREFIX)
BOM = b"\xef\xbb\xbf"
USAGE = ("usage: addon_checks.py --generated-at ISO_UTC [--catalog PATH] [--toc-scan PATH] "
         "[--collection PATH] [--out FILE]")
OPTIONS = ("--generated-at", "--catalog", "--toc-scan", "--collection", "--out")
NOT_LISTED = "not listed (it lists only Addonwell-managed addons, not every installed folder)"
TOC_UNREADABLE = ("no_toc", "no_selected_toc", "toc_too_large")  # addon-toc record statuses other than ok


def _load_export():
    """scripts/addonwell_export.py (validate_document, validate_with_jsonschema, addon_ref,
    normalize_url): the module already imported under that name, else loaded from its file."""
    mod = sys.modules.get("addonwell_export")
    if mod is not None and os.path.realpath(getattr(mod, "__file__", "") or "") == os.path.realpath(EXPORT_SCRIPT):
        return mod
    spec = importlib.util.spec_from_file_location("addonwell_export", EXPORT_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["addonwell_export"] = mod
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop("addonwell_export", None)
        raise
    return mod


ae = _load_export()


class AddonChecksError(Exception):
    """Exit 2. ``problems`` lists every reason found."""

    def __init__(self, problems):
        self.problems = [problems] if isinstance(problems, str) else list(problems)
        super().__init__("; ".join(self.problems))


def _kind(value) -> str:
    """A value described by its type and size only (refusals never show an input value)."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return f"a string (length {len(value)})"
    if isinstance(value, list):
        return f"an array ({len(value)} items)"
    if isinstance(value, dict):
        return "an object"
    return type(value).__name__


def _reason(exc: BaseException) -> str:
    """Why an operation failed, without any path or value: the C library text for the errno of an
    OSError (never its strerror/filename, which can hold a path), else the exception type."""
    errnum = getattr(exc, "errno", None) if isinstance(exc, OSError) else None
    if isinstance(errnum, int) and errnum > 0:
        return os.strerror(errnum)
    return type(exc).__name__


# ---------------------------------------------------------------- private data

PATH_KIND = "a PC path"
PRIVATE_PATTERNS = (
    (PATH_KIND, re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]")),  # a drive letter, a colon, a slash
    (PATH_KIND, re.compile(r"\\\\[^\\\s]+\\")),  # UNC \\host\share
    (PATH_KIND, re.compile(r"[\\/](?:home|Users|root)[\\/]", re.I)),
    (PATH_KIND, re.compile(r"/workspace|/tmp/|~[\\/]", re.I)),
    ("a WoW account folder", re.compile(r"WTF[\\/]+Account", re.I)),
    ("a database file name", re.compile(r"waypoint\.db", re.I)),
    ("a credential file name", re.compile("|".join(re.escape(n) for n in sorted(FORBIDDEN_NAMES)), re.I)),
    ("a secret-like key name", re.compile(r"blizzard_client|client_secret|api[_-]?key", re.I)),
    # a secret key with a value: the key word (anywhere in a longer key: db_password, userPassword,
    # secret_key, access_token), an optional closing quote, then ':' or '='; a bearer credential; a PEM key
    ("a secret key and value", re.compile(r"(?:password|passwd|pwd|secret|token|authorization|bearer|private[ _-]?key)"
                                          r"[a-z0-9_-]*[\"']?\s*[:=]|\bbearer\s+[A-Za-z0-9._~+/-]{8,}|"
                                          r"BEGIN [A-Z0-9 ]*PRIVATE KEY", re.I)),
    ("a GUID", re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")),
    ("an account id", re.compile(r"\bPlayer-\d+-[0-9A-Fa-f]+|#\d{3,}|\b\d{5,}#\d+")),
    ("a machine name", re.compile(r"\b(?:DESKTOP|LAPTOP|WIN)-[A-Z0-9]{5,}\b", re.I)),
)
# sha256 of lowercased tokens: the Windows user name and PC hostname (tests/test_no_pc_identifiers_docs)
# and guildmate names (tests/test_no_third_party_ids); hashes only, so no file spells them.
PC_IDENTIFIER_SHA256 = frozenset({
    "c2170caea9f699a06fa500b6678f9b7ba2b491638fdb8ced5c7b257abc432561",
    "dea609cfafd8236102340a6cd5cf24e4955fdac136c9ec00f35af495451726fc",
})
GUILDMATE_SHA256 = frozenset({
    "c8d2bd2688c9385243a7436f6909811d788bfdfd33acc6ae2e24ce673b9a7fda",
    "57da862ad2470151045a99c7e6247120b0b130722115222c31360ffa744b745d",
    "22bbd8b4d023eed7fd07ff93f60ea03325a66f1b529332b693f7857a6218ffb2",
    "4e6aa841d90a86f175c1298cc23c1ade8b644b70d088adb0ad253ac66fbcd022",
    "64f25197057b351721da772c3448b7c59cbcc774843566afd6f5a442fe189e27",
    "204b1e7cbf83054c40ea71b3ebab45be2e081f7d9e9e732e8901d5c051836bb2",
    "74012866a78f38df50695eac28920f24aea5f18164d294095b56cbd0d54ba253",
})
HASHED_TOKENS = (re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{2,}"), re.compile(r"[A-Za-z0-9]+"))


def private_findings(text: str) -> list[str]:
    """The kinds of private data text appears to hold (sorted, empty when clean); never the text."""
    found = {kind for kind, pattern in PRIVATE_PATTERNS if pattern.search(text)}
    for tokens in HASHED_TOKENS:
        for token in set(tokens.findall(text)):
            digest = hashlib.sha256(token.lower().encode("utf-8")).hexdigest()
            if digest in PC_IDENTIFIER_SHA256:
                found.add("a PC identifier")
            elif digest in GUILDMATE_SHA256:
                found.add("a guildmate name")
    return sorted(found)


def _private_problem(text: str, where: str) -> str | None:
    kinds = private_findings(text)
    if not kinds:
        return None
    return f"{where}: looks like private data ({', '.join(kinds)}); the value is not shown; nothing written"


# ---------------------------------------------------------------- inputs

class Source:
    """One input file read once: its parsed document, the sha256 of its bytes, and its identity."""

    def __init__(self, path: str, doc: dict, digest: str, st: os.stat_result):
        self.path, self.doc, self.digest, self.st = path, doc, digest, st

    @property
    def short(self) -> str:
        return self.digest[:12]


def read_input(path: str, flag: str, cap: int) -> tuple[bytes, os.stat_result]:
    """The bytes of a regular file (never through a symlink or reparse point), at most cap bytes."""
    if os.path.basename(path).lower() in FORBIDDEN_NAMES:
        raise AddonChecksError(f"{flag}: refusing to open a credential/config file name")
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise AddonChecksError(f"{flag}: cannot read: {_reason(exc)}") from None
    if tr.is_link(st):
        raise AddonChecksError(f"{flag}: is a symlink or reparse point (never followed)")
    if not stat.S_ISREG(st.st_mode):
        kind = "a directory" if stat.S_ISDIR(st.st_mode) else "a special file"
        raise AddonChecksError(f"{flag}: not a regular file ({kind})")
    if st.st_size > cap:
        raise AddonChecksError(f"{flag}: {st.st_size} bytes is larger than the limit of {cap} bytes")
    try:
        fd = os.open(path, tr.OPEN_FLAGS)
    except OSError as exc:
        raise AddonChecksError(f"{flag}: cannot read: {_reason(exc)}") from None
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or not _same_identity(st, fst):
            raise AddonChecksError(f"{flag}: changed while it was being read")
        chunks, total = [], 0
        while total <= cap:
            chunk = os.read(fd, min(1 << 16, cap + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
    except OSError as exc:
        raise AddonChecksError(f"{flag}: cannot read: {_reason(exc)}") from None
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if len(data) > cap:
        raise AddonChecksError(f"{flag}: larger than the limit of {cap} bytes")
    return data, st


def _same_identity(a, b) -> bool:
    """Device and inode, where both sides know them (Windows may report 0)."""
    return all(x == y for x, y in ((a.st_dev, b.st_dev), (a.st_ino, b.st_ino)) if x and y)


class _StrictJSON(ValueError):
    """A strict-parse refusal whose message holds no input value."""


def _no_duplicate_keys(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise _StrictJSON("an object has a duplicate key")
        out[key] = value
    return out


def _no_constant(name):
    raise _StrictJSON("NaN and Infinity are not JSON")


def parse_json(data: bytes, flag: str) -> dict:
    """Strict UTF-8 JSON object (one leading BOM allowed); duplicate keys and NaN/Infinity refused."""
    if data.startswith(BOM):
        data = data[len(BOM):]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AddonChecksError(f"{flag}: not valid UTF-8 (byte {exc.start})") from None
    try:
        doc = json.loads(text, object_pairs_hook=_no_duplicate_keys, parse_constant=_no_constant)
    except json.JSONDecodeError as exc:  # msg is json's own fixed text, never the input
        raise AddonChecksError(f"{flag}: not JSON ({exc.msg} at line {exc.lineno} column {exc.colno})") from None
    except _StrictJSON as exc:
        raise AddonChecksError(f"{flag}: not JSON ({exc.args[0]})") from None
    except RecursionError:
        raise AddonChecksError(f"{flag}: not JSON (nested too deeply)") from None
    except ValueError:
        raise AddonChecksError(f"{flag}: not JSON") from None
    if not isinstance(doc, dict):
        raise AddonChecksError(f"{flag}: not a JSON object")
    return doc


def load(path: str, flag: str, cap: int) -> Source:
    data, st = read_input(path, flag, cap)
    return Source(path, parse_json(data, flag), hashlib.sha256(data).hexdigest(), st)


def expect(doc: dict, key: str, want, flag: str) -> None:
    """Refuse unless doc[key] is exactly want (type included: true is not 1), naming the expected value
    and the found one (input) by its type and length only, except a schema_version integer 0..9999."""
    found = doc.get(key)
    if type(found) is not type(want) or found != want:
        if key not in doc:
            shape = "nothing (the field is missing)"
        elif key == "schema_version" and type(found) is int and 0 <= found <= 9999:
            shape = str(found)  # a small integer is named (MODULE §2 rule 3); never a string or bool
        elif type(found) is type(want):
            shape = "a different " + _kind(found).removeprefix("a ")
        else:
            shape = _kind(found)
        raise AddonChecksError(f"{flag}: {key}: expected {want!r}, found {shape}")


def _property_names(schema) -> frozenset:
    """Every property name a JSON schema declares (its "properties" keys, at any depth)."""
    names, stack = set(), [schema]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            names.update(node.get("properties", {}) if isinstance(node.get("properties"), dict) else ())
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return frozenset(names)


def _schema_names(schema: str) -> frozenset:
    if schema not in _SCHEMA_NAMES:
        doc = (schema_check.load_schema(TOC_SCHEMA) if schema == "addon-toc"
               else ae.load_json(ae.schema_path(schema)))
        _SCHEMA_NAMES[schema] = _property_names(doc)
    return _SCHEMA_NAMES[schema]


_SCHEMA_NAMES: dict[str, frozenset] = {}


def _error_paths(errors: list[str], schema: str) -> list[str]:
    """Validator errors ("<path>: <message>") as "<path>: does not match the <schema> schema".
    The message is dropped (validators quote the offending value) and a path is shown only when
    every part is $, an index or a property name the schema itself declares, else "a field"."""
    names, out = _schema_names(schema), []
    for error in errors:
        where = str(error).split(": ", 1)[0].strip()
        parts = [part for part in re.split(r"[/.\[\]]+", where) if part]
        if not (parts and len(where) <= 120
                and all(part == "$" or part.isdigit() and len(part) <= 6 or part in names for part in parts)):
            where = "a field"
        out.append(f"{where}: {_safe_message(str(error), names) or f'does not match the {schema} schema'}")
    return out


SAFE_MESSAGES = (  # validator message shapes that hold no input value (stdlib schema_check, jsonschema)
    re.compile(r"missing required '(?P<name>[a-z_]{1,40})'"),
    re.compile(r"'(?P<name>[a-z_]{1,40})' is a required property"),
    re.compile(r"expected [a-z/]{1,60}, got [a-z]{1,20}"),
    re.compile(r"(?:longer|shorter) than \d{1,6}"),
    re.compile(r"matches \d{1,3} of oneOf \(needs exactly 1\)"),
)


def _safe_message(error: str, names: frozenset) -> str | None:
    """The validator's message when it has a value-free shape (a required property the schema
    declares, a JSON type, a length limit), else None."""
    message = error.split(": ", 1)[1].strip() if ": " in error else ""
    for pattern in SAFE_MESSAGES:
        match = pattern.fullmatch(message)
        if match and (match.groupdict().get("name") is None or match["name"] in names):
            return message
    return None


def load_toc_scan(path: str, flag: str = "--toc-scan") -> Source:
    """An addon-toc v1 document in scan mode (C7 output), checked against its schema."""
    src = load(path, flag, MAX_SCAN_BYTES)
    expect(src.doc, "format", tr.FORMAT, flag)
    expect(src.doc, "schema_version", tr.SCHEMA_VERSION, flag)
    expect(src.doc, "mode", "scan", flag)
    errors = schema_check.errors_for(src.doc, schema_check.load_schema(TOC_SCHEMA))
    if errors:
        raise AddonChecksError([f"{flag}: not a valid addon-toc v1 document"]
                               + [f"{flag}: {where}" for where in _error_paths(errors, "addon-toc")[:3]])
    folded: dict[str, list[int]] = {}
    for i, record in enumerate(src.doc["addons"]):
        folded.setdefault(record["folder"].casefold(), []).append(i)
    clashes = [" and ".join(f"addons[{i}].folder" for i in rows) for rows in folded.values() if len(rows) > 1]
    if clashes:
        raise AddonChecksError([f"{flag}: folder names differ only by case: {c}" for c in clashes[:3]])
    return src


def load_collection(path: str, flag: str = "--collection") -> Source:
    """An addonwell-collection v1 export for wow-forever."""
    src = load(path, flag, MAX_INPUT_BYTES)
    expect(src.doc, "format", "addonwell-collection", flag)
    expect(src.doc, "schema_version", 1, flag)
    expect(src.doc, "game", "wow-forever", flag)
    rows = src.doc.get("addons")
    if not isinstance(rows, list):
        raise AddonChecksError(f"{flag}: addons: expected an array")
    problems = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            problems.append(f"{flag}: addons[{i}]: not an object")
            continue
        for key in ("url", "name"):
            if row.get(key) is not None and not isinstance(row[key], str):
                problems.append(f"{flag}: addons[{i}].{key}: not a string")
    if problems:
        raise AddonChecksError(problems)
    return src


def collection_index(src: Source) -> tuple[set, set]:
    urls, names = set(), set()
    for row in src.doc["addons"]:
        if row.get("url"):
            urls.add(ae.normalize_url(row["url"]))
        if row.get("name") and row["name"].strip():
            names.add(row["name"].strip().casefold())
    return urls, names


# ---------------------------------------------------------------- catalog

def owner_key(owner: dict) -> str:
    return ae.normalize_url(owner.get("url")) or "name:" + owner["name"].strip().casefold()


def slug(name: str) -> str:
    text = re.sub(r"['’]", "", name)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:SLUG_MAX].rstrip("-")
    return text or "addon-" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:8]


def _label(flag: str, i: int, key) -> str:
    """How a refusal names features[i]: its key when that is a valid, clean feature key (keys match
    [a-z0-9_-]{1,80}, so they cannot hold a path), else only the index."""
    if isinstance(key, str) and ae.FEATURE_RE.match(key) and not private_findings(key):
        return f"{flag}: feature {key!r} (features[{i}])"
    return f"{flag}: features[{i}]"


def load_catalog(path: str, flag: str = "--catalog") -> tuple[Source, list[dict]]:
    """(source, owners): one owner per distinct owner addon, in no particular order:
    {"ref": addon_ref, "features": sorted feature keys}. Every catalog text the writer reads for an
    owned feature (feature key, name, reason, owner name, url, folders) goes through
    private_findings; a refusal names the feature and the field, never the value. The feature
    name and reason are only checked: neither reaches the output (why is a template, see why_text)."""
    src = load(path, flag, MAX_INPUT_BYTES)
    features = src.doc.get("features")
    if not isinstance(features, list):
        raise AddonChecksError(f"{flag}: features: expected an array, found {_kind(features)}")
    problems, groups, seen = [], {}, {}
    for i, feat in enumerate(features):
        if not isinstance(feat, dict):
            problems.append(f"{flag}: features[{i}]: expected an object, found {_kind(feat)}")
            continue
        key = feat.get("feature")
        if not isinstance(key, str) or not ae.FEATURE_RE.match(key):
            problems.append(f"{flag}: features[{i}].feature: expected a feature key matching [a-z0-9_-]{{1,80}}, "
                            f"found {_kind(key)}")
            continue
        if problem := _private_problem(key, f"{flag}: features[{i}].feature"):
            problems.append(problem)
            continue
        if key in seen:
            problems.append(f"{flag}: features[{i}].feature: the same key as features[{seen[key]}].feature")
            continue
        seen[key] = i
        owner = feat.get("owner")
        if owner is None:
            continue  # no owner addon: nothing to check (and nothing of it is read)
        label = _label(flag, i, key)
        reason, name = feat.get("reason"), feat.get("name")
        if reason is not None and not isinstance(reason, str):
            problems.append(f"{label}: reason: expected a string, found {_kind(reason)}")
            continue
        owner_problems = _owner_problems(owner, "owner")
        if not owner_problems:
            texts = [("name", name if isinstance(name, str) else ""), ("reason", reason or ""),
                     ("owner.name", owner["name"]), ("owner.url", owner.get("url") or "")]
            texts += [(f"owner.folders[{j}]", folder) for j, folder in enumerate(owner["folders"])]
            owner_problems = [p for field, text in texts if (p := _private_problem(text, field))]
        if owner_problems:
            problems += [f"{label}: {p}" for p in owner_problems]
            continue
        ref = ae.addon_ref(owner)
        group = groups.setdefault(owner_key(owner), {"ref": ref, "features": []})
        if group["ref"] != ref:
            problems.append(f"{label}: names the same owner as feature {group['features'][0]!r} "
                            f"with a different name, url or folder list")
            continue
        group["features"].append(key)
    if problems:
        raise AddonChecksError(problems)
    return src, [{"ref": group["ref"], "features": sorted(group["features"])} for group in groups.values()]


def _owner_problems(owner, where: str) -> list[str]:
    """Strict types first (the reused addonwell_export.validate_addon_ref treats any truthy value as
    external, e.g. the string "false"), then the addon-reference rules, then folder names."""
    if not isinstance(owner, dict):
        return [f"{where}: expected an object or null, found {_kind(owner)}"]
    errors: list[str] = []
    if "external" in owner and not isinstance(owner["external"], bool):
        errors.append(f"{where}.external: expected true or false (a JSON boolean), found {_kind(owner['external'])}")
    if not isinstance(owner.get("name"), str):
        errors.append(f"{where}.name: expected a string, found {_kind(owner.get('name'))}")
    if owner.get("url") is not None and not isinstance(owner["url"], str):
        errors.append(f"{where}.url: expected a string, found {_kind(owner['url'])}")
    folders = owner.get("folders")
    if not isinstance(folders, list):
        errors.append(f"{where}.folders: expected an array of folder names, found {_kind(folders)}")
    else:
        for j, folder in enumerate(folders):
            if not isinstance(folder, str) or not folder:
                errors.append(f"{where}.folders[{j}]: expected a non-empty string, found {_kind(folder)}")
    if errors:
        return errors
    ae.validate_addon_ref(owner, where, errors)  # its messages name the field, never the value
    if errors:
        return errors
    if not folders:
        return [f"{where}.folders: a presence check needs at least one folder"]
    folded = [f.casefold() for f in folders]
    if len(set(folded)) != len(folded):
        errors.append(f"{where}.folders: two folders differ only by case or repeat")
    for j, folder in enumerate(folders):
        if problem := tr.name_problem(folder):
            errors.append(f"{where}.folders[{j}]: the name {problem}")
    return errors


# ---------------------------------------------------------------- checks

def _scan_part(folders: list[str], scan: Source) -> tuple[str, str, list[str]]:
    """(status, observed, evidence parts) of one owner's folders against a scan (evidence: counts only)."""
    exact = {r["folder"]: r["status"] for r in scan.doc["addons"]}
    folded = {name.casefold(): name for name in exact}
    missing, by_case, statuses = [], 0, []
    for folder in folders:
        disk = folder if folder in exact else folded.get(folder.casefold())
        if disk is None:
            missing.append(folder)
            continue
        by_case += disk != folder
        statuses.append(exact[disk])
    n, found = len(folders), len(folders) - len(missing)
    parts = [f"addon-toc scan sha256:{scan.short}", f"found {found} of {n} folders"]
    if by_case:
        parts.append(f"matched by case only: {by_case}")
    toc = [f"{statuses.count(s)} {s}" for s in TOC_UNREADABLE if s in statuses]
    if toc:
        parts.append("without a readable TOC: " + ", ".join(toc))
    if missing:
        return "fail", _missing_text(missing, n), parts
    note = f" ({by_case} by case-insensitive name)" if by_case else ""
    return "pass", f"installed: {n} of {n} folders{note}", parts


def _missing_text(missing: list[str], n: int) -> str:
    """'missing M of N folders: ', whole catalog folder names in catalog order (at most MAX_NAMES, as
    many as fit the observed limit, the first always), then 'and K more'."""
    texts = [f"missing {len(missing)} of {n} folders: {', '.join(missing[:k])}"
             + (f" and {len(missing) - k} more" if len(missing) > k else "") for k in range(1, MAX_NAMES + 1)]
    return next((t for t in reversed(texts) if len(t) <= TEXT_LIMITS["observed"]), texts[0])


NAME_ONLY = "name matched but the publisher url did not"
EXTERNAL_NAME_ONLY = "name matched, external addon with no publisher url"


def _collection_text(ref: dict, index: tuple[set, set]) -> tuple[bool, str]:
    """(listed, evidence code) for one owner against a collection. Only the owner's own publisher
    url (normalized) establishes presence: another project with the same name is not this addon,
    and an external owner without a url has nothing the collection can match."""
    urls, names = index
    if ref.get("url") and ae.normalize_url(ref["url"]) in urls:
        return True, "listed by url"
    if ref["name"].strip().casefold() in names:
        return False, NAME_ONLY if ref.get("url") else EXTERNAL_NAME_ONLY
    return False, "not listed (external addon, not managed by Addonwell)" if ref.get("external") else NOT_LISTED


def build_check(owner: dict, scan: Source | None, collection: Source | None, index=None) -> dict:
    ref = owner["ref"]
    if collection is not None and index is None:
        index = collection_index(collection)
    listed, coll_text = _collection_text(ref, index) if collection is not None else (False, None)
    if scan is not None:
        status, observed, parts = _scan_part(ref["folders"], scan)
        if collection is not None:
            parts.append(f"addonwell-collection sha256:{collection.short}: {coll_text}")
    elif collection is not None:
        status, observed = ("pass", "in Addonwell collection") if listed else ("unknown", "unknown")
        parts = [f"addonwell-collection sha256:{collection.short}", coll_text, "no addon-toc scan supplied"]
    else:
        status, observed = "unknown", "unknown"
        parts = ["no evidence: no addon-toc scan or Addonwell collection supplied"]
    check = {
        "id": ID_PREFIX + slug(ref["name"]),
        "kind": "presence",
        "addon": ref,
        "character": "*",
        "feature": owner["features"][0],
        "expect": "installed",
        "observed": observed,
        "evidence": "; ".join(parts),
        "status": status,
        "why": why_text(owner["features"]),
        "deadline": None,
    }
    _refuse_private(check)
    return check


WHY_KEYS = 5  # feature keys spelled out in why (keys are at most 80 characters: 5 fit in 500)


def why_text(keys: list[str]) -> str:
    """The fixed why template over the owner's sorted feature keys, which load_catalog validated
    ([a-z0-9_-]{1,80}, private_findings clean). No catalog free text (reason, names) is copied:
    third-party text cannot be proven free of secrets by a denylist."""
    if len(keys) == 1:
        return f"Owner of the {keys[0]} feature in the catalog."
    if len(keys) <= WHY_KEYS:
        listed = f"{', '.join(keys[:-1])} and {keys[-1]}"
    else:
        listed = f"{', '.join(keys[:WHY_KEYS - 1])} and {len(keys) - WHY_KEYS + 1} more"
    return f"Owner of the {listed} features in the catalog."


def _texts(check: dict) -> list[tuple[str, str]]:
    """(field, text) of every string of one check that reaches the output."""
    addon = check["addon"]
    texts = [("feature", check["feature"]), ("addon.name", addon["name"]), ("addon.url", addon.get("url") or "")]
    texts += [(f"addon.folders[{j}]", folder) for j, folder in enumerate(addon["folders"])]
    texts += [(key, check[key]) for key in ("id", "kind", "character", "expect", "observed", "evidence", "why")]
    return texts


def _refuse_private(check: dict) -> None:
    """Refuse a check any of whose output texts looks private, naming its feature and the fields."""
    hits = [(field, private_findings(text)) for field, text in _texts(check)]
    hits = [(field, kinds) for field, kinds in hits if kinds]
    if hits:
        kinds = sorted({kind for _, found in hits for kind in found})
        key = check["feature"]
        label = f"feature {key!r}" if ae.FEATURE_RE.match(key) and not private_findings(key) else "a feature"
        raise AddonChecksError(f"--catalog: the check for {label}: {', '.join(field for field, _ in hits)}: "
                               f"looks like private data ({', '.join(kinds)}); the value is not shown; nothing written")


def build_document(owners: list[dict], *, generated_at: str, scan: Source | None = None,
                   collection: Source | None = None) -> dict:
    if len(owners) > MAX_CHECKS:
        raise AddonChecksError(f"{len(owners)} checks (one per catalog owner addon) exceeds the limit of "
                               f"{MAX_CHECKS} per addon-checks file (batching is not supported yet)")
    index = collection_index(collection) if collection is not None else None
    checks = [build_check(owner, scan, collection, index) for owner in owners]
    by_id: dict[str, list[str]] = {}
    for check in checks:
        by_id.setdefault(check["id"], []).append(check["feature"])
    clashes = [f"the owners of features {', '.join(repr(k) for k in sorted(keys))} get the same check id "
               f"(their names differ only in punctuation, case or accents)"
               for _, keys in sorted(by_id.items()) if len(keys) > 1]
    if clashes:
        raise AddonChecksError([f"--catalog: {c}" for c in clashes])
    return {"format": "addon-checks", "schema_version": 1, "generated_by": "waypoint",
            "generated_at": generated_at, "checks": sorted(checks, key=lambda c: c["id"])}


def check_generated_at(value: str) -> str:
    bad = AddonChecksError(f"--generated-at: expected ISO-8601 UTC like 2026-12-03T23:40:00Z "
                           f"(Z, +00:00 or -00:00), found {_kind(value)}")
    if not isinstance(value, str) or len(value) > 40 or not ae.ISO_RE.match(value):
        raise bad
    try:
        datetime.datetime.strptime(value[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        raise bad from None
    return value


# ---------------------------------------------------------------- validation and output

TEXT_LIMITS = {"character": 80, "expect": 200, "observed": 200, "evidence": 300, "why": 500}


def own_errors(doc: dict) -> list[str]:
    """Schema limits the stdlib validate_document does not cover (lengths, feature pattern,
    folder uniqueness), so they hold where jsonschema is not installed."""
    errors = []
    checks = doc.get("checks") if isinstance(doc, dict) else None
    if not isinstance(checks, list):
        return ["checks: must be an array"]
    if len(checks) > MAX_CHECKS:
        errors.append(f"checks: {len(checks)} items exceeds {MAX_CHECKS}")
    for i, check in enumerate(checks):
        p = f"checks[{i}]"
        if not isinstance(check, dict):
            continue  # validate_document reports it
        if len(str(check.get("id", ""))) > 80:
            errors.append(f"{p}.id: longer than 80")
        feature = check.get("feature")
        if feature is not None and (not isinstance(feature, str) or not ae.FEATURE_RE.match(feature)):
            errors.append(f"{p}.feature: must match [a-z0-9_-]{{1,80}}")
        for key, limit in TEXT_LIMITS.items():
            value = check.get(key)
            if value is None:
                continue
            if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 for c in value):
                errors.append(f"{p}.{key}: must be a single-line string up to {limit} characters")
        addon = check.get("addon")
        if isinstance(addon, dict) and isinstance(addon.get("folders"), list):
            folders = addon["folders"]
            if len(set(map(str, folders))) != len(folders):
                errors.append(f"{p}.addon.folders: items must be unique")
    return errors


def render(doc: dict) -> bytes:
    """The exact output bytes, after every validator passed (AddonChecksError otherwise)."""
    text = json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    errors = own_errors(doc)  # fixed texts: field paths and limits, never a value
    found = list(ae.validate_document(doc, text)) + list(ae.validate_with_jsonschema(doc, "addon-checks") or [])
    errors += _error_paths(found, "addon-checks")  # these quote values: paths only
    if errors:
        raise AddonChecksError(["output failed its schema; nothing written"] + errors[:10])
    return text.encode("ascii")


TEMP_NAME_ATTEMPTS = 16  # tempfile.mkstemp would try tempfile.TMP_MAX (>= 10000) names; see make_temp_file
TEMP_OPEN_FLAGS = (os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NOINHERIT", 0)
                   | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0))


def make_temp_file(directory: str, prefix: str = "", suffix: str = "") -> tuple[int, str]:
    """(fd, absolute path) of a new empty file in `directory`, trying at most TEMP_NAME_ATTEMPTS
    random names. The same code as scripts/contract_digest.make_temp_file (see its docstring;
    tests/test_addon_checks.py checks the code is identical)."""
    for _ in range(TEMP_NAME_ATTEMPTS):
        path = os.path.abspath(os.path.join(directory, f"{prefix}{os.urandom(6).hex()}{suffix}"))
        try:
            return os.open(path, TEMP_OPEN_FLAGS, 0o600), path
        except FileExistsError:
            continue
        except PermissionError:
            if os.name == "nt" and os.path.isdir(directory) and os.access(directory, os.W_OK):
                continue
            raise
    raise FileExistsError(errno.EEXIST, f"no usable temporary file name after {TEMP_NAME_ATTEMPTS} attempts: "
                                        f"{directory} may not be writable")


def _out_stat(path: str):
    """lstat of --out, or None if it does not exist; a link, directory or special file refuses."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise AddonChecksError(f"--out: cannot inspect: {_reason(exc)}") from None
    if tr.is_link(st):
        raise AddonChecksError("--out: is a symlink or reparse point (never followed); nothing written")
    if stat.S_ISDIR(st.st_mode):
        raise AddonChecksError("--out: is a directory; give a file name")
    if not stat.S_ISREG(st.st_mode):
        raise AddonChecksError("--out: not a regular file; nothing written")
    return st


# ---------------------------------------------------------------- never write in a WoW folder

# A path part that makes a folder a WoW folder (compared casefolded): the game's own folders, the
# install folder's default name, and every game-flavor folder (_retail_, _classic_era_, _forever_ and others).
WOW_PART_NAMES = frozenset({"addons", "interface", "wtf", "savedvariables", "world of warcraft"})
WOW_FLAVOR_RE = re.compile(r"_[a-z0-9_]+_")
# Entries that mark a folder as a WoW install (or game-flavor) folder whatever it is named, e.g. a
# renamed install folder: Blizzard's install metadata, the game executables, the game-flavor folders.
WOW_MARKERS = (".build.info", ".product.db", "Wow.exe", "WowClassic.exe", "WowT.exe", "WowB.exe",
               "World of Warcraft Launcher.exe", "_retail_", "_classic_", "_classic_era_", "_forever_",
               "_ptr_", "_beta_", "_classic_ptr_", "_xptr_", "_anniversary_")
WOW_RULE = ("--out: refusing to write inside a WoW folder (a path part named AddOns, Interface, WTF, "
            "SavedVariables, World of Warcraft or _<flavor>_ in any case, or a folder holding a WoW install "
            "marker, checked after resolving links); WoW folders are only ever read; nothing written")


def _wow_part(part: str) -> bool:
    """A path part names a WoW folder. Windows reads 'name.' and 'name ' as 'name', and
    'name::$INDEX_ALLOCATION' (or any 'name:stream') as the folder itself, so those spellings count
    on every OS."""
    name = part.split(":", 1)[0].rstrip(" .").casefold()
    return name in WOW_PART_NAMES or WOW_FLAVOR_RE.fullmatch(name) is not None


def wow_path_parts(path: str) -> list[str]:
    """The parts of path (split on / and \\ on every OS) that name a WoW folder; empty when none.
    Lexical only: in_wow_folder applies it to the resolved path too."""
    return [part for part in re.split(r"[\\/]+", path) if part and _wow_part(part)]


def _ancestors(directory: str):
    while True:
        yield directory
        parent = os.path.dirname(directory)
        if parent == directory:
            return
        directory = parent


def in_wow_folder(path: str) -> bool:
    """True when the output path is in a WoW folder: a WoW part in the absolute path, in the path
    with its parent resolved (symlinks, junctions; os.path.realpath) or in the fully resolved path,
    or a WoW marker in the parent or any folder above it (lexical or resolved). Read-only (lstat).
    A parent that cannot be resolved refuses (AddonChecksError): fail closed, never a guess."""
    lexical = os.path.abspath(path)
    if wow_path_parts(lexical):
        return True
    try:
        real_parent = os.path.realpath(os.path.dirname(lexical))
        real = os.path.realpath(lexical)
    except (OSError, ValueError) as exc:
        raise AddonChecksError(f"--out: cannot resolve the output directory to check it is not a WoW folder: "
                               f"{_reason(exc)}; nothing written") from None
    if wow_path_parts(real_parent) or wow_path_parts(real):
        return True
    folders = dict.fromkeys([*_ancestors(os.path.dirname(lexical)), *_ancestors(real_parent)])
    return any(os.path.lexists(os.path.join(folder, marker)) for folder in folders for marker in WOW_MARKERS)


def write_output(path: str, data: bytes, inputs: list[Source]) -> bool:
    """Write data to path atomically; False (nothing written) when the file already holds exactly
    data. A temp file in the same directory is written, fsynced and os.replace'd onto path; on any
    failure it is removed and path is left as it was. A path in a WoW folder refuses before
    anything else (in_wow_folder), and again right before the replace."""
    if in_wow_folder(path):
        raise AddonChecksError(WOW_RULE)
    if os.path.basename(path).lower() in FORBIDDEN_NAMES:
        raise AddonChecksError("--out: refusing to write to a credential/config file name")
    parent = os.path.dirname(os.path.abspath(path))
    try:
        if not stat.S_ISDIR(os.stat(parent).st_mode):
            raise AddonChecksError("--out: the parent is not a directory")
    except OSError as exc:
        raise AddonChecksError(f"--out: the output directory: {_reason(exc)}") from None
    st = _out_stat(path)
    if st is not None:
        for src in inputs:
            with contextlib.suppress(OSError):
                if os.path.samefile(path, src.path):
                    raise AddonChecksError("--out: is one of the input files; nothing written")
        if st.st_size == len(data) and read_input(path, "--out", len(data))[0] == data:
            return False
    try:
        fd, tmp = make_temp_file(parent, prefix=".addon-checks.", suffix=".tmp")
    except FileExistsError:  # make_temp_file's own: every name it tried exists (its text names the directory)
        raise AddonChecksError(f"--out: cannot create a temporary file: no usable temporary file name after "
                               f"{TEMP_NAME_ATTEMPTS} attempts; nothing written") from None
    except (OSError, ValueError) as exc:
        raise AddonChecksError(f"--out: cannot create a temporary file: {_reason(exc)}; nothing written") from None
    try:
        with open(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, stat.S_IMODE(st.st_mode) if st is not None else 0o644)
        now = _out_stat(path)
        if (now is None) != (st is None) or (now is not None and not _same_version(st, now)):
            raise AddonChecksError("--out: changed while it was being written; nothing written")
        if in_wow_folder(path):  # the parent could have been swapped for a link into a WoW folder
            raise AddonChecksError(WOW_RULE)
        os.replace(tmp, path)
    except BaseException as exc:
        left = None
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        except OSError:
            left = os.path.basename(tmp)
        note = f"; could not remove the temporary file {left}" if left else ""
        if isinstance(exc, AddonChecksError):
            raise AddonChecksError(f"{exc}{note}") from None
        if not isinstance(exc, (OSError, ValueError)):
            raise
        raise AddonChecksError(f"--out: write failed: {_reason(exc)}; the file was left as it was{note}") from None
    return True


def _same_version(a, b) -> bool:
    return _same_identity(a, b) and (a.st_size, a.st_mtime_ns) == (b.st_size, b.st_mtime_ns)


# ---------------------------------------------------------------- command line

def parse_args(argv: list[str]) -> dict:
    opts: dict[str, str] = {}
    i = 0
    while i < len(argv):
        arg = argv[i]
        name, eq, value = arg.partition("=") if arg.startswith("--") else (arg, "", "")
        if not name.startswith("-"):
            raise AddonChecksError(f"argument {i + 1}: positional arguments are not accepted. {USAGE}")
        if name not in OPTIONS:
            raise AddonChecksError(f"argument {i + 1}: unknown option. {USAGE}")
        if not eq:
            if i + 1 >= len(argv):
                raise AddonChecksError(f"{name} needs a value. {USAGE}")
            i += 1
            value = argv[i]
        if name in opts:
            raise AddonChecksError(f"{name} given more than once")
        if not value.strip():
            raise AddonChecksError(f"{name}: empty value")
        if value.startswith("-"):
            raise AddonChecksError(f"{name}: the value looks like an option (for a file name starting with -, "
                                   f"write it as ./-name)")
        opts[name] = value
        i += 1
    if "--generated-at" not in opts:
        raise AddonChecksError("--generated-at is required (ISO-8601 UTC, e.g. 2026-12-03T23:40:00Z); "
                               "there is no wall-clock default")
    return opts


def run(opts: dict) -> tuple[bytes, dict, list[Source]]:
    """(output bytes, document, inputs read) for parsed options."""
    generated_at = check_generated_at(opts["--generated-at"])
    catalog, owners = load_catalog(opts.get("--catalog", DEFAULT_CATALOG))
    scan = load_toc_scan(opts["--toc-scan"]) if "--toc-scan" in opts else None
    collection = load_collection(opts["--collection"]) if "--collection" in opts else None
    doc = build_document(owners, generated_at=generated_at, scan=scan, collection=collection)
    return render(doc), doc, [s for s in (catalog, scan, collection) if s is not None]


def summary(doc: dict) -> str:
    counts = {s: sum(c["status"] == s for c in doc["checks"]) for s in ("pass", "fail", "unknown")}
    return f"{len(doc['checks'])} checks ({counts['pass']} pass, {counts['fail']} fail, {counts['unknown']} unknown)"


def refusal(problems: list[str]) -> str:
    if len(problems) == 1:
        return f"REFUSED (exit 2): {problems[0]}"
    return f"REFUSED (exit 2): {len(problems)} problems:\n  " + "\n  ".join(problems)


def main(argv: list[str] | None = None) -> int:
    try:
        opts = parse_args(sys.argv[1:] if argv is None else list(argv))
        data, doc, inputs = run(opts)
        if "--out" in opts:
            if write_output(opts["--out"], data, inputs):
                tr.say(f"addon-checks: wrote {summary(doc)}")
            else:
                tr.say(f"addon-checks: unchanged, {summary(doc)}; not rewritten")
        else:
            tr.emit(data.decode("ascii"))
    except AddonChecksError as exc:
        tr.say(refusal(exc.problems))
        return EXIT_REFUSED
    except tr.OutputFailed:
        tr.say("REFUSED (exit 2): cannot write to stdout")
        return EXIT_REFUSED
    except Exception as exc:  # last resort: never a traceback, never exit 0/1, never the message
        tr.say(f"REFUSED (exit 2): internal error: {type(exc).__name__}")
        return EXIT_REFUSED
    return EXIT_OK


def cli() -> int:
    """main() for a process, with the same shutdown-flush handling as waypoint.toc_reader.cli: a
    stream whose final flush fails is dropped so Python never exits 120; a failed stdout flush
    turns exit 0 into 2."""
    code = main()
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.flush()
        except Exception:
            if stream is sys.stdout and code == EXIT_OK:
                code = EXIT_REFUSED
                tr.say("REFUSED (exit 2): cannot write to stdout: the final flush failed")
            tr._drop(stream)
    return code


if __name__ == "__main__":
    sys.exit(cli())
