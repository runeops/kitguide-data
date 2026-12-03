"""Addon-checks writer (KGD-C8): one deterministic ``addon-checks`` v1 document from the feature catalog
and the evidence supplied (an ``addon-toc`` scan and/or an Addonwell collection).

    python3 scripts/addon_checks.py --generated-at ISO_UTC [--catalog PATH] [--toc-scan PATH]
                                    [--collection PATH] [--out FILE]

One ``presence`` check per distinct catalog owner addon (same owner: same normalized url, else same
name). Status rules: with a scan, every owner folder listed in it (any record status) is ``pass``,
any folder absent is ``fail``; without a scan, an owner listed in the collection is ``pass`` and any
other is ``unknown`` (the collection lists only Addonwell-managed addons); with neither, ``unknown``.
Never 0, never false. Evidence names the source kind and the first 12 hex digits of the sha256 of
the input bytes, never a path.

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
MAX_NAMES = 3  # folder names spelled out in one observed/evidence part
EXIT_OK, EXIT_REFUSED = 0, 2
ID_PREFIX = "presence."
SLUG_MAX = 80 - len(ID_PREFIX)
BOM = b"\xef\xbb\xbf"
USAGE = ("usage: addon_checks.py --generated-at ISO_UTC [--catalog PATH] [--toc-scan PATH] "
         "[--collection PATH] [--out FILE]")
OPTIONS = ("--generated-at", "--catalog", "--toc-scan", "--collection", "--out")
NOT_MANAGED = "it lists only Addonwell-managed addons, not every installed folder"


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


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _shown(value) -> str:
    return clip(repr(value), 80)


def _names(names: list[str]) -> str:
    """At most MAX_NAMES names, then 'and N more'."""
    head = ", ".join(names[:MAX_NAMES])
    return head if len(names) <= MAX_NAMES else f"{head} and {len(names) - MAX_NAMES} more"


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
        raise AddonChecksError(f"{flag}: cannot read: {tr.why(exc)}") from None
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
        raise AddonChecksError(f"{flag}: cannot read: {tr.why(exc)}") from None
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
        raise AddonChecksError(f"{flag}: cannot read: {tr.why(exc)}") from None
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if len(data) > cap:
        raise AddonChecksError(f"{flag}: larger than the limit of {cap} bytes")
    return data, st


def _same_identity(a, b) -> bool:
    """Device and inode, where both sides know them (Windows may report 0)."""
    return all(x == y for x, y in ((a.st_dev, b.st_dev), (a.st_ino, b.st_ino)) if x and y)


def _no_duplicate_keys(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate key {_shown(key)}")
        out[key] = value
    return out


def _no_constant(name):
    raise ValueError(f"{name} is not JSON")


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
    except (ValueError, RecursionError) as exc:
        raise AddonChecksError(f"{flag}: not JSON ({clip(str(exc), 200)})") from None
    if not isinstance(doc, dict):
        raise AddonChecksError(f"{flag}: not a JSON object")
    return doc


def load(path: str, flag: str, cap: int) -> Source:
    data, st = read_input(path, flag, cap)
    return Source(path, parse_json(data, flag), hashlib.sha256(data).hexdigest(), st)


def expect(doc: dict, key: str, want, flag: str) -> None:
    """Refuse unless doc[key] is exactly want (type included: true is not 1), naming both."""
    found = doc.get(key)
    if type(found) is not type(want) or found != want:
        raise AddonChecksError(f"{flag}: {key}: expected {want!r}, found {_shown(found)}")


def load_toc_scan(path: str, flag: str = "--toc-scan") -> Source:
    """An addon-toc v1 document in scan mode (C7 output), checked against its schema."""
    src = load(path, flag, MAX_SCAN_BYTES)
    expect(src.doc, "format", tr.FORMAT, flag)
    expect(src.doc, "schema_version", tr.SCHEMA_VERSION, flag)
    expect(src.doc, "mode", "scan", flag)
    try:
        schema_check.validate_or_raise(src.doc, TOC_SCHEMA)
    except schema_check.SchemaError as exc:
        lines = [clip(line.strip(), 200) for line in str(exc).splitlines()[1:4]]
        raise AddonChecksError([f"{flag}: not a valid addon-toc v1 document"] + lines) from None
    folded: dict[str, list[str]] = {}
    for record in src.doc["addons"]:
        folded.setdefault(record["folder"].casefold(), []).append(record["folder"])
    clashes = [sorted(names) for names in folded.values() if len(names) > 1]
    if clashes:
        raise AddonChecksError(f"{flag}: folder names differ only by case: {clip(str(sorted(clashes)), 200)}")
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


def load_catalog(path: str, flag: str = "--catalog") -> tuple[Source, list[dict]]:
    """(source, owners): one owner per distinct owner addon, in no particular order:
    {"ref": addon_ref, "features": sorted feature keys, "reason": reason of the first feature}."""
    src = load(path, flag, MAX_INPUT_BYTES)
    features = src.doc.get("features")
    if not isinstance(features, list):
        raise AddonChecksError(f"{flag}: features: expected an array")
    problems, groups, seen = [], {}, set()
    for i, feat in enumerate(features):
        where = f"{flag}: features[{i}]"
        if not isinstance(feat, dict):
            problems.append(f"{where}: not an object")
            continue
        key = feat.get("feature")
        if not isinstance(key, str) or not ae.FEATURE_RE.match(key):
            problems.append(f"{where}.feature: expected a feature key [a-z0-9_-]{{1,80}}, found {_shown(key)}")
            continue
        if key in seen:
            problems.append(f"{where}.feature: {key!r} appears more than once")
            continue
        seen.add(key)
        owner = feat.get("owner")
        if owner is None:
            continue  # no owner addon: nothing to check
        reason = feat.get("reason")
        if reason is not None and not isinstance(reason, str):
            problems.append(f"{where}.reason: not a string")
            continue
        owner_problems = _owner_problems(owner, f"{where}.owner")
        if owner_problems:
            problems += owner_problems
            continue
        ref = ae.addon_ref(owner)
        group = groups.setdefault(owner_key(owner), {"ref": ref, "features": [], "reasons": {}})
        if group["ref"] != ref:
            problems.append(f"{where}: feature {key!r} names the same owner as {group['features'][0]!r} "
                            f"with a different name, url or folder list")
            continue
        group["features"].append(key)
        group["reasons"][key] = reason or ""
    if problems:
        raise AddonChecksError(problems)
    owners = []
    for group in groups.values():
        keys = sorted(group["features"])
        owners.append({"ref": group["ref"], "features": keys, "reason": group["reasons"][keys[0]]})
    return src, owners


def _owner_problems(owner, where: str) -> list[str]:
    if not isinstance(owner, dict):
        return [f"{where}: expected an object or null"]
    errors: list[str] = []
    ae.validate_addon_ref(owner, where, errors)
    if errors:
        return errors
    folders = owner.get("folders") or []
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
    """(status, observed, evidence parts) of one owner's folders against a scan."""
    exact = {r["folder"]: r["status"] for r in scan.doc["addons"]}
    folded = {name.casefold(): name for name in exact}
    missing, by_case, unreadable = [], [], []
    for folder in folders:
        disk = folder if folder in exact else folded.get(folder.casefold())
        if disk is None:
            missing.append(folder)
            continue
        if disk != folder:
            by_case.append(f"{disk} for {folder}")
        if exact[disk] != "ok":
            unreadable.append(f"{disk} ({exact[disk]})")
    n, found = len(folders), len(folders) - len(missing)
    parts = [f"addon-toc scan sha256:{scan.short}", f"found {found} of {n} folders"]
    if by_case:
        parts.append("case-insensitive: " + _names(by_case))
    if unreadable:
        parts.append("without a readable TOC: " + _names(unreadable))
    if missing:
        return "fail", f"missing {len(missing)} of {n} folders: {_names(missing)}", parts
    note = f" ({len(by_case)} by case-insensitive name)" if by_case else ""
    return "pass", f"installed: {n} of {n} folders{note}", parts


def _listed(ref: dict, index: tuple[set, set]) -> str | None:
    urls, names = index
    if ref.get("url") and ae.normalize_url(ref["url"]) in urls:
        return "listed by url"
    if ref["name"].strip().casefold() in names:
        return "listed by name"
    return None


def build_check(owner: dict, scan: Source | None, collection: Source | None, index=None) -> dict:
    ref = owner["ref"]
    if collection is not None and index is None:
        index = collection_index(collection)
    listed = _listed(ref, index) if collection is not None else None
    external = bool(ref.get("external"))
    if collection is None:
        coll_text = None
    elif listed:
        coll_text = listed
    elif external:
        coll_text = "not listed (external addon, not managed by Addonwell)"
    else:
        coll_text = f"not listed ({NOT_MANAGED})"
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
    reason = " ".join(owner["reason"].split())
    why = f"Catalog owner of {', '.join(owner['features'])}." + (f" {reason}" if reason else "")
    return {
        "id": ID_PREFIX + slug(ref["name"]),
        "kind": "presence",
        "addon": ref,
        "character": "*",
        "feature": owner["features"][0],
        "expect": "installed",
        "observed": clip(observed, 200),
        "evidence": clip("; ".join(parts), 300),
        "status": status,
        "why": clip(why, 500),
        "deadline": None,
    }


def build_document(owners: list[dict], *, generated_at: str, scan: Source | None = None,
                   collection: Source | None = None) -> dict:
    if len(owners) > MAX_CHECKS:
        raise AddonChecksError(f"{len(owners)} checks (one per catalog owner addon) exceeds the limit of "
                               f"{MAX_CHECKS} per addon-checks file (batching is not supported yet)")
    index = collection_index(collection) if collection is not None else None
    checks = [build_check(owner, scan, collection, index) for owner in owners]
    by_id: dict[str, list[str]] = {}
    for check in checks:
        by_id.setdefault(check["id"], []).append(check["addon"]["name"])
    clashes = [f"owners {', '.join(repr(n) for n in sorted(names))} all get the id {cid!r}"
               for cid, names in sorted(by_id.items()) if len(names) > 1]
    if clashes:
        raise AddonChecksError([f"--catalog: {c}" for c in clashes])
    return {"format": "addon-checks", "schema_version": 1, "generated_by": "waypoint",
            "generated_at": generated_at, "checks": sorted(checks, key=lambda c: c["id"])}


def check_generated_at(value: str) -> str:
    bad = AddonChecksError(f"--generated-at: expected ISO-8601 UTC like 2026-12-03T23:40:00Z "
                           f"(Z, +00:00 or -00:00), found {_shown(value)}")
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
    errors = list(ae.validate_document(doc, text)) + own_errors(doc)
    errors += ae.validate_with_jsonschema(doc, "addon-checks") or []
    if errors:
        raise AddonChecksError(["output failed its schema; nothing written"] + [clip(e, 200) for e in errors[:10]])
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
        raise AddonChecksError(f"--out: cannot inspect: {tr.why(exc)}") from None
    if tr.is_link(st):
        raise AddonChecksError("--out: is a symlink or reparse point (never followed); nothing written")
    if stat.S_ISDIR(st.st_mode):
        raise AddonChecksError("--out: is a directory; give a file name")
    if not stat.S_ISREG(st.st_mode):
        raise AddonChecksError("--out: not a regular file; nothing written")
    return st


def write_output(path: str, data: bytes, inputs: list[Source]) -> bool:
    """Write data to path atomically; False (nothing written) when the file already holds exactly
    data. A temp file in the same directory is written, fsynced and os.replace'd onto path; on any
    failure it is removed and path is left as it was."""
    if os.path.basename(path).lower() in FORBIDDEN_NAMES:
        raise AddonChecksError("--out: refusing to write to a credential/config file name")
    parent = os.path.dirname(os.path.abspath(path))
    try:
        if not stat.S_ISDIR(os.stat(parent).st_mode):
            raise AddonChecksError("--out: the parent is not a directory")
    except OSError as exc:
        raise AddonChecksError(f"--out: the output directory: {tr.why(exc)}") from None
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
    except (OSError, ValueError) as exc:
        reason = tr.why(exc).replace(parent, "the output directory")
        raise AddonChecksError(f"--out: cannot create a temporary file: {reason}; nothing written") from None
    try:
        with open(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, stat.S_IMODE(st.st_mode) if st is not None else 0o644)
        now = _out_stat(path)
        if (now is None) != (st is None) or (now is not None and not _same_version(st, now)):
            raise AddonChecksError("--out: changed while it was being written; nothing written")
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
        raise AddonChecksError(f"--out: write failed: {tr.why(exc)}; the file was left as it was{note}") from None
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
            raise AddonChecksError(f"positional arguments are not accepted: {_shown(arg)}. {USAGE}")
        if name not in OPTIONS:
            raise AddonChecksError(f"unknown option {_shown(name)}. {USAGE}")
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
            raise AddonChecksError(f"{name}: the value {_shown(value)} looks like an option (write ./{value} for a file)")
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
    except tr.OutputFailed as exc:
        tr.say(f"REFUSED (exit 2): cannot write to stdout: {exc}")
        return EXIT_REFUSED
    except Exception as exc:  # last resort: never a traceback, never exit 0/1
        tr.say(f"REFUSED (exit 2): internal error: {type(exc).__name__}: {clip(tr.why(exc), 200)}")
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
