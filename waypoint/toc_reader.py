"""Read-only reader for WoW addon ``.toc`` files (KGD-C7a1, hardened in C7a2). Facts only: no compatibility
verdicts, and Interface numbers are echoed, never mapped to an expansion or "current".

    python3 scripts/toc_reader.py {file PATH.toc | addon FOLDER | scan ADDONS_DIR} [--json]

Output: one ``addon-toc`` v1 document (contract/v1/addon-toc.schema.json), validated before anything
reaches stdout. Exit 0 ok, 2 refused (reason on stderr, nothing on stdout). Never 1. Only fixed,
recognised TOC keys are read (ASCII case-insensitive); no TOC-supplied key name reaches the output,
and the reader adds no location of its own. Stdlib only, Python >= 3.11, Windows and Linux. Never
writes to the file system or follows a final symlink/reparse point; a directory or entry that changes
while it is read refuses. Outside the scanned tree it opens only the schema file, and os.devnull after
a failed stdout/stderr flush (cli). Details: docs/toc-reader.md.
"""
from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import os
import re
import stat
import sys
import unicodedata

from waypoint import path_deny, schema_check
from waypoint.lua_sv import FORBIDDEN_NAMES

FORMAT, SCHEMA_VERSION, SCHEMA = "addon-toc", 1, "v1/addon-toc.schema.json"
GENERATED_BY = "kitguide-data"
MAX_TOC_BYTES = 1 << 20  # 1 MiB
MAX_ADDONS = 2000
MAX_VALUE_CHARS = 8192
MAX_INTERFACE_TOKEN = 12  # digits; a longer token is invalid_value before int() is called
INTERFACE_MAX = 99999999
MAX_DETAIL = 200
EXIT_OK, EXIT_REFUSED = 0, 2
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | \
    getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
NAME_SEPARATORS = "/\\"  # refused inside a folder or TOC name on every OS (names stay portable)
BLANK = " \t"  # the only characters trimmed or split on (plus commas in lists): no Unicode whitespace

# [GUESS] copied from the App's selected_toc rule; not verified against the game client.
SELECTION = (("_Camelot", "camelot"), ("_Forever", "forever"), ("_Mainline", "mainline"),
             ("", "plain"), ("_Vanilla", "vanilla"))
ISSUE_CODES = ("conditional_value", "duplicate_field", "invalid_value", "value_too_long", "version_placeholder")

# Every pattern below runs in linear time: no two adjacent quantifiers can match the same character,
# and none is searched from every position of an unbounded string.
LINE_BREAK = re.compile(r"\r\n|\r|\n")  # exactly these; never \x0b, \x0c, U+0085, U+2028
CONDITION_GROUP = re.compile(r"\[[ \t]*(?:allow|exclude)loadgametype(?:[ \t][^\[\]]*)?\]",
                             re.IGNORECASE | re.ASCII)  # fullmatch of one suffix group only
PLACEHOLDER = re.compile(r"@[^@ \t]+@")
INTERFACE_SPLIT = re.compile(r"[, \t]+")
INTERFACE_TOKEN = re.compile(r"[0-9]{1,%d}" % MAX_INTERFACE_TOKEN)  # ASCII digits; value checked 1..99999999
FLAVOR_PREFIX = "interface-"
FLAVOR = re.compile(r"[A-Za-z0-9_]{1,32}")  # ASCII, checked before lowering
WORD = re.compile(r"[A-Za-z0-9_]+")  # ASCII only, checked before lowering

# The recognised TOC keys (as usually written; matched ASCII case-insensitively) -> output field.
SCALARS = {"Title": "title", "Notes": "notes", "Author": "author", "Version": "version",
           "X-Curse-Project-ID": "x_curse_project_id", "X-Wago-ID": "x_wago_id", "X-Website": "x_website",
           "X-GitHub": "x_github", "X-GitHub-Repo": "x_github_repo", "Website": "website", "URL": "url"}
LISTS = {"OptionalDeps": "optional_deps", "SavedVariables": "saved_variables",
         "SavedVariablesPerCharacter": "saved_variables_per_character"}
GAME_TYPES = {"AllowLoadGameType": "allow_load_game_type", "ExcludeLoadGameType": "exclude_load_game_type"}
REQUIRED = ("Dependencies", "RequiredDeps")  # [GUESS] no Dep* prefix keys


class TocError(Exception):
    """Exit 2: something the reader cannot read exactly. ``problems`` lists every reason."""

    def __init__(self, problems):
        self.problems = [problems] if isinstance(problems, str) else list(problems)
        super().__init__("; ".join(self.problems))


class TocCredentialDenied(TocError, path_deny.CredentialPathDenied):
    """The shared credential path rule refused (waypoint/path_deny.py): a TocError (exit 2, one problem)
    and a CredentialPathDenied with the stable ``code`` CREDENTIAL_PATH_DENIED, like every other reader."""

    def __init__(self, what: str, rule: str, resolved: bool = False):
        denial = path_deny.CredentialPathDenied(what, rule, resolved)
        self.what, self.rule, self.resolved = what, rule, resolved
        self.problems = [str(denial)]
        Exception.__init__(self, str(denial))


def why(exc: BaseException) -> str:
    return (exc.strerror if isinstance(exc, OSError) else None) or str(exc) or type(exc).__name__


# ---------------------------------------------------------------- parsing one TOC

def metadata(line: str) -> tuple[str, str] | None:
    """(key, value) of a metadata line, or None. A metadata line starts with '##' and has at least one
    character before its first ':'; the key is the text in between and the value everything after.
    Both are trimmed of ASCII spaces and tabs only. Linear time."""
    if not line.startswith("##"):
        return None
    key, colon, value = line[2:].partition(":")
    if not colon or not key:
        return None
    return key.strip(BLANK), value.strip(BLANK)


def parse_toc_bytes(data: bytes, *, file_name: str) -> dict:
    """{"fields": ..., "issues": ...} of one TOC. TocError on any refusal."""
    text = _decode(data, file_name)
    meta: dict[str, list[tuple[int, str]]] = {}  # ASCII-lowercased key -> [(line index, value)]
    bad_flavors = 0
    for index, line in enumerate(LINE_BREAK.split(text)):
        found = metadata(line)
        if found is None:
            continue
        key, value = found
        if key[:len(FLAVOR_PREFIX)].isascii() and key[:len(FLAVOR_PREFIX)].lower() == FLAVOR_PREFIX:
            if not FLAVOR.fullmatch(key, len(FLAVOR_PREFIX)):
                bad_flavors += 1  # counted, never echoed
                continue
        elif not key.isascii():
            continue  # never recognised: every recognised key is ASCII, matched without Unicode folding
        meta.setdefault(key.lower(), []).append((index, value))
    issues: list[tuple[str, str, str]] = []
    if bad_flavors:
        issues.append(("interface_by_flavor", "invalid_value", f"{bad_flavors} ## Interface-<Flavor> line(s) "
                       "dropped: the flavor must be 1 to 32 ASCII letters, digits or '_'"))
    fields: dict = {name: _value(meta, key, name, issues, placeholder=key == "Version")
                    for key, name in SCALARS.items()}
    fields["interface"] = _interface(meta, "Interface", "interface", issues)
    fields["interface_by_flavor"] = {
        key[len(FLAVOR_PREFIX):]: _interface(meta, key, f"interface_by_flavor.{key[len(FLAVOR_PREFIX):]}", issues)
        for key in sorted(meta) if key.startswith(FLAVOR_PREFIX)}
    fields["required_deps"] = _required(meta, issues)
    for key, name in LISTS.items():
        fields[name] = _items(_value(meta, key, name, issues), declared=key.lower() in meta)
    for key, name in GAME_TYPES.items():
        fields[name] = _game_types(meta, key, name, issues)
    fields["load_on_demand"] = _flag(meta, issues)
    return {"fields": fields,
            "issues": [{"field": f, "code": c, "detail": d[:MAX_DETAIL]} for f, c, d in sorted(issues)]}


def _decode(data: bytes, file_name: str) -> str:
    if len(data) > MAX_TOC_BYTES:
        raise TocError(f"{file_name}: over 1 MiB")
    if b"\x00" in data:
        raise TocError(f"{file_name}: has a NUL byte")
    try:
        text = data.decode("utf-8")  # strict: invalid UTF-8 is refused, never replaced
    except UnicodeDecodeError as exc:
        raise TocError(f"{file_name}: not valid UTF-8 (byte {exc.start})") from exc
    return text[1:] if text.startswith("﻿") else text


def _value(meta: dict, key: str, field: str, issues: list, *, placeholder: bool = False) -> str | None:
    """The one value of a recognised key, or None (with an issue unless it is absent). Every problem
    is reported, also when they overlap: one issue per code. The value is never put in a detail."""
    occurrences = meta.get(key.lower())
    if not occurrences:
        return None
    found: dict[str, str] = {}
    if len(occurrences) > 1:
        found["duplicate_field"] = f"## {key} is declared {len(occurrences)} times"
    for _, value in occurrences:
        if len(value) > MAX_VALUE_CHARS:
            found.setdefault("value_too_long", f"## {key} value is {len(value)} characters "
                                               f"(limit {MAX_VALUE_CHARS})")
        if conditional_suffix(value):
            found.setdefault("conditional_value", f"## {key} has an inline [Allow/ExcludeLoadGameType] "
                                                  "condition (per-flavor resolution is not implemented)")
        if placeholder and PLACEHOLDER.search(value):
            found.setdefault("version_placeholder", f"{key} has an unsubstituted @...@ packager token")
    issues += [(field, code, detail) for code, detail in found.items()]
    return None if found else occurrences[0][1]


def conditional_suffix(value: str) -> bool:
    """True if value ENDS with one or more [AllowLoadGameType ...] / [ExcludeLoadGameType ...] groups
    (ASCII spaces or tabs between and after them). The same text anywhere else is literal. Linear:
    each group is found by one backwards search from the end of the previous one."""
    end, found = len(value), False
    while True:
        while end and value[end - 1] in BLANK:
            end -= 1
        if not end or value[end - 1] != "]":
            return found
        start = value.rfind("[", 0, end)
        if start < 0 or not CONDITION_GROUP.fullmatch(value, start, end):
            return found
        found, end = True, start


def _interface(meta: dict, key: str, field: str, issues: list) -> list[int] | None:
    value = _value(meta, key, field, issues)
    if value is None:
        return None
    tokens = [t for t in INTERFACE_SPLIT.split(value) if t]
    # ASCII digits only and at most 12 of them (int() never sees a huge or non-ASCII string); leading
    # zeros are fine: the range is checked on the value.
    numbers = [int(t) for t in tokens if INTERFACE_TOKEN.fullmatch(t)]
    if not tokens or len(numbers) != len(tokens) or not all(1 <= n <= INTERFACE_MAX for n in numbers):
        issues.append((field, "invalid_value", f"## {key} must be decimal numbers 1..{INTERFACE_MAX} "
                                               "separated by commas, spaces or tabs"))
        return None
    return numbers


def _items(value: str | None, *, declared: bool) -> list[str] | None:
    """Comma-separated items, trimmed of ASCII blanks, empties dropped. Absent: []. Declared but
    unusable: None."""
    if value is None:
        return None if declared else []
    return [item for item in (part.strip(BLANK) for part in value.split(",")) if item]


def _required(meta: dict, issues: list) -> list[str] | None:
    """Union, in file order, de-duplicated, of Dependencies and RequiredDeps; a problem in either: None."""
    values = [(meta[k.lower()][0][0], _value(meta, k, "required_deps", issues)) for k in REQUIRED if k.lower() in meta]
    if any(v is None for _, v in values):
        return None
    out: list[str] = []
    for _, value in sorted(values):
        out += _items(value, declared=True)
    return list(dict.fromkeys(out))


def _game_types(meta: dict, key: str, field: str, issues: list) -> list[str] | None:
    items = _items(_value(meta, key, field, issues), declared=key.lower() in meta)
    if items is None:
        return None
    if not all(WORD.fullmatch(item) for item in items):  # ASCII first: 'K' (Kelvin) must not lower to 'k'
        issues.append((field, "invalid_value", f"## {key} items must be words [a-z0-9_] separated by commas"))
        return None
    return [item.lower() for item in items]


def _flag(meta: dict, issues: list) -> bool | None:
    value = _value(meta, "LoadOnDemand", "load_on_demand", issues)
    if value is None or value in ("0", "1"):
        return None if value is None else value == "1"
    issues.append(("load_on_demand", "invalid_value", "## LoadOnDemand must be 1 or 0"))
    return None


# ---------------------------------------------------------------- filesystem (read-only)

def name_problem(name: str) -> str | None:
    """Why a folder or TOC name is refused, or None (the schema's name patterns say the same)."""
    if not name or name == ".":
        return "is empty or '.'"
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return "is not valid UTF-8"
    if ".." in name:
        return "contains '..'"
    if any(c in NAME_SEPARATORS for c in name):
        return "contains a path separator"
    if any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in name):
        return "contains a control character (or a Unicode line or paragraph separator)"
    return None


def is_candidate(name: str) -> bool:  # judged by toc_name_problem, so '.toc' alone is a candidate too
    return name[-4:].lower() == ".toc"


def toc_name_problem(name: str) -> str | None:
    """Why a TOC file name is refused, or None. The one name rule for the file given in file mode,
    the selected TOC and every other candidate. The shared credential rule first (its refusal names
    CREDENTIAL_PATH_DENIED); the older FORBIDDEN_NAMES guard stays behind it as a backstop."""
    if rule := path_deny.component_rule(name):
        return f"refusing to open a credential/config file ({path_deny.CODE}: {rule})"
    if name.lower() in FORBIDDEN_NAMES:
        return "refusing to open a credential/config file"
    if not is_candidate(name):
        return "not a *.toc file name"
    if len(name) == 4:
        return "the name is empty before '.toc'"
    problem = name_problem(name)
    return f"the name {problem}" if problem else None


def is_link(st) -> bool:
    """A symlink, or (Windows) any reparse point such as a junction."""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def toc_stat_problem(st) -> str | None:
    """Why a TOC's lstat result is refused (link or type), or None. Size is judged by the caller."""
    if is_link(st):
        return "is a symlink or reparse point"
    if not stat.S_ISREG(st.st_mode):
        return "not a regular file"
    return None


def _deny(path: str, what: str) -> None:
    """The shared credential path rule (waypoint/path_deny.py: every component of the given and the
    resolved full path), before any other check and before any stat, listing or open of path. A refusal
    is a TocCredentialDenied (a TocError, code CREDENTIAL_PATH_DENIED) naming `what` and the rule, never
    the path."""
    path_deny.check_path(path, what=what, error=TocCredentialDenied)


def _deny_given(path: str, what: str) -> None:
    """The shared rule on the path AS GIVEN only (no file system call, not even getcwd): run before
    every other check, so a credential name is refused with CREDENTIAL_PATH_DENIED first, while a '..'
    path is still refused before anything resolves it. _deny (given and resolved) follows."""
    if rule := path_deny.path_rule(path):
        raise TocCredentialDenied(what, rule)


def _guarded(what: str, fn, *args, **kwargs):
    """fn(*args, **kwargs); any OSError or ValueError is a refusal named `what`."""
    try:
        return fn(*args, **kwargs)
    except (OSError, ValueError) as exc:
        raise TocError(f"{what}: {why(exc)}") from exc


def _mtime_utc(st) -> str:
    try:
        when = datetime.datetime.fromtimestamp(st.st_mtime_ns // 1_000_000_000, datetime.timezone.utc)
    except (OverflowError, OSError, ValueError) as exc:
        raise TocError(f"modification time out of range: {why(exc)}") from exc
    return f"{when.year:04d}-{when.month:02d}-{when.day:02d}T{when:%H:%M:%S}Z"


def _same_identity(a, b) -> bool:
    """Same device and inode. A 0 on either side (Windows DirEntry.stat() reports both as 0; some file
    systems have no inode numbers) is not compared: only what both sides know is."""
    return all(x == y or not x or not y for x, y in ((a.st_dev, b.st_dev), (a.st_ino, b.st_ino)))


def _same_file(a, b) -> bool:
    """An lstat and an fstat (or two lstats) of one unchanged file: same identity, size and mtime."""
    return _same_identity(a, b) and (a.st_size, a.st_mtime_ns) == (b.st_size, b.st_mtime_ns)


def _version(st) -> tuple:
    """What changes when a file is rewritten, replaced or touched (ctime: POSIX inode-change time)."""
    return st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_dev, st.st_ino


def _read_toc_file(path: str, listed=None) -> tuple[str, bytes, dict]:
    """(holder folder name, bytes, {"size_bytes", "sha256", "mtime_utc"}) of one regular ``*.toc`` file
    of at most MAX_TOC_BYTES. Refuses a '..' segment (before abspath). The holder folder must be a
    directory, not a link, with a name the name rule accepts; the file must not be a link (lstat,
    O_NOFOLLOW, fstat identity) and must have the identity its folder listing reported (`listed`, the
    entry's stat). Any change seen by the fstat after the read, the lstat after it or the holder
    folder's recheck refuses."""
    name = os.path.basename(path)
    _deny_given(path, "the TOC file")  # first: a credential name or folder is refused with CREDENTIAL_PATH_DENIED
    if dotdot(path):
        raise TocError(f"{name!r}: the path has a '..' segment (refused, never collapsed)")
    _deny(path, "the TOC file")  # the resolved full path too, before any stat or open
    if problem := toc_name_problem(name):  # its credential-name check is now only a backstop
        raise TocError(f"{name!r}: {problem}")
    holder = f"the folder holding {name}"
    holder_path, holder_st = _check_dir(os.path.dirname(path) or os.curdir, holder)
    folder, data, before = _then_recheck(lambda: _read_in_holder(path, name, holder, listed),
                                         holder_path, holder_st, holder)
    return folder, data, {"size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                          "mtime_utc": _mtime_utc(before)}  # before == after: verified in _read_in_holder


def _read_in_holder(path: str, name: str, holder: str, listed) -> tuple[str, bytes, os.stat_result]:
    """_read_toc_file's checks and read once its holder folder was checked: (folder, bytes, fstat)."""
    folder = os.path.basename(os.path.dirname(_guarded(f"{holder}: cannot be named", os.path.abspath, path)))
    if problem := name_problem(folder):
        raise TocError(f"{holder}: its name {problem}")
    st = _guarded(f"{name}: cannot stat", os.lstat, path)
    if problem := toc_stat_problem(st):
        raise TocError(f"{name}: {problem}")
    if listed is not None and not _same_identity(listed, st):
        raise TocError(f"{name}: changed while it was being read")
    if st.st_size > MAX_TOC_BYTES:
        raise TocError(f"{name}: over 1 MiB")
    try:
        with open(os.open(path, OPEN_FLAGS), "rb") as fh:
            before = os.fstat(fh.fileno())
            if is_link(before) or not stat.S_ISREG(before.st_mode) or not _same_file(before, st):
                raise TocError(f"{name}: changed while it was being opened")
            data = fh.read(MAX_TOC_BYTES + 1)
            after = os.fstat(fh.fileno())
    except (OSError, ValueError) as exc:
        raise TocError(f"{name}: cannot read: {why(exc)}") from exc
    if len(data) > MAX_TOC_BYTES:
        raise TocError(f"{name}: over 1 MiB")
    again = _guarded(f"{name}: cannot stat", os.lstat, path)
    if len(data) != before.st_size or _version(after) != _version(before) \
            or is_link(again) or not stat.S_ISREG(again.st_mode) or not _same_file(again, before):
        raise TocError(f"{name}: changed while it was being read")
    return folder, data, before


def _separators(pathmod) -> str:
    """The path module's own separators: '/' on POSIX (a backslash is a name character there),
    '\\' and '/' on Windows."""
    return pathmod.sep + (pathmod.altsep or "")


def dotdot(path: str, pathmod=None) -> bool:
    """True if path has a '..' component. Split on the separators of pathmod (os.path by default)
    only, after its drive or UNC prefix is split off, so Windows 'C:..\\Foo' counts."""
    pathmod = pathmod or os.path
    split = re.compile(f"[{re.escape(_separators(pathmod))}]").split
    drive, rest = pathmod.splitdrive(path)
    return ".." in split(rest) or ".." in split(drive)


def strip_trailing_separators(path: str, pathmod=None) -> str:
    """path without trailing separators and trailing '<sep>.', never stripping a root ('/' or a drive root).
    Only pathmod's own separators count (os.path by default): on POSIX a trailing backslash stays."""
    pathmod = pathmod or os.path
    seps = _separators(pathmod)
    drive, rest = pathmod.splitdrive(path)
    end = len(rest)
    while True:
        if end > 1 and rest[end - 1] in seps:
            end -= 1
        elif end > 2 and rest[end - 1] == "." and rest[end - 2] in seps:
            end -= 2
        else:
            return drive + rest[:end]


def _list_dir(path: str, what: str) -> list:
    """Every entry of a directory, sorted by name; any error, at open or mid-iteration, refuses."""
    def listing():
        with os.scandir(path) as it:
            return sorted(it, key=lambda e: e.name)
    return _guarded(f"{what}: cannot be listed", listing)


def _entry_lstat(entry, what: str):
    return _guarded(f"{what}: cannot stat", entry.stat, follow_symlinks=False)


def _check_dir(path: str, what: str) -> tuple[str, os.stat_result]:
    """(path without trailing separators and '<sep>.', its lstat) if it is a directory that is not a
    symlink or reparse point. The stripping (this OS's separators only) makes lstat see the directory
    itself, never a link target. Pass both to _recheck_dir once the directory has been used."""
    _deny_given(path, what)  # first, on the path as given: CREDENTIAL_PATH_DENIED wins
    if dotdot(path):
        raise TocError(f"{what}: the path has a '..' segment (refused, never collapsed)")
    path = strip_trailing_separators(path)
    _deny(path, what)  # given and resolved, before any stat or listing
    st = _guarded(f"{what}: cannot stat", os.lstat, path)
    if is_link(st):
        raise TocError(f"{what}: is a symlink or reparse point")
    if not stat.S_ISDIR(st.st_mode):
        raise TocError(f"{what}: not a directory")
    return path, st


def _recheck_dir(path: str, before, what: str) -> None:
    """Refuse unless path is still the directory _check_dir saw: not a link, same identity, same mtime
    (an entry added, removed or renamed in it moves the mtime, in the file system's time steps)."""
    st = _guarded(f"{what}: cannot stat", os.lstat, path)
    if is_link(st) or not stat.S_ISDIR(st.st_mode) or not _same_identity(st, before) \
            or st.st_mtime_ns != before.st_mtime_ns:
        raise TocError(f"{what}: changed while it was being read")


def _then_recheck(read, path: str, before, what: str):
    """read() of a directory checked by _check_dir, then its recheck, on success and on refusal alike:
    a refusal keeps every problem read() found and the recheck adds its own."""
    try:
        result = read()
    except TocError as exc:
        try:
            _recheck_dir(path, before, what)
        except TocError as changed:
            raise TocError(exc.problems + changed.problems) from exc
        raise
    _recheck_dir(path, before, what)
    return result


def _casefold_duplicates(names) -> list[list[str]]:
    groups: dict[str, list[str]] = {}
    for name in names:
        groups.setdefault(name.casefold(), []).append(name)
    return [sorted(g) for _, g in sorted(groups.items()) if len(g) > 1]


def read_addon_folder(folder_path: str, *, listed=None) -> dict:
    """One addon record. TocError (with every problem found) on any refusal. A selected TOC over 1 MiB
    (by lstat) is not opened: status toc_too_large. `listed` (scan mode): the scan listing's stat of the
    folder, whose identity must equal the folder's lstat. The folder is rechecked after it is read."""
    path, st = _check_dir(folder_path, "addon folder")
    folder = os.path.basename(path)
    if problem := name_problem(folder):
        raise TocError(f"addon folder {folder!r}: the name {problem}")
    if listed is not None and not _same_identity(listed, st):
        raise TocError(f"addon folder {folder}: changed while it was being read")
    # the listing and the read came from this directory
    return _then_recheck(lambda: _addon_record(path, folder), path, st, f"addon folder {folder}")


def _addon_record(path: str, folder: str) -> dict:
    problems, candidates, listed = [], [], {}
    for entry in _list_dir(path, folder):
        if not is_candidate(entry.name):
            continue  # not a TOC: seen by name only, never stat'ed or opened
        # Every candidate meets the name, link and type rules (lstat only; only the selected one is
        # opened). Every problem is collected: one failing does not hide the others.
        if problem := toc_name_problem(entry.name):
            problems.append(f"{folder}/{entry.name!r}: {problem}")
            continue
        try:  # the shared rule on the candidate's resolved full path, before its lstat (a clean name
            # that links into a denied location is refused with CREDENTIAL_PATH_DENIED, not as a link)
            _deny(os.path.join(path, entry.name), "the TOC candidate")
        except TocCredentialDenied as exc:
            problems += [f"{folder}/{entry.name}: {p}" for p in exc.problems]
            continue
        candidates.append(entry.name)
        try:
            st = _entry_lstat(entry, f"{folder}/{entry.name}")
        except TocError as exc:
            problems += exc.problems
            continue
        if problem := toc_stat_problem(st):
            problems.append(f"{folder}/{entry.name}: {problem}")
        listed[entry.name] = st
    problems += [f"{folder}: TOC names differ only by case: {g}" for g in _casefold_duplicates(candidates)]
    if problems:
        raise TocError(problems)
    record = {"folder": folder, "status": "no_toc", "toc": None, "fields": None, "issues": []}
    if not candidates:
        return record
    by_name = {name.casefold(): name for name in candidates}
    selected = label = None
    for suffix, lab in SELECTION:
        if (name := by_name.get(f"{folder}{suffix}.toc".casefold())) is not None:
            selected, label = name, lab
            break
    toc = {"file": selected, "selected_by": label, "candidates": sorted(candidates),
           "size_bytes": None, "sha256": None, "mtime_utc": None}
    if selected is None:
        return {**record, "status": "no_selected_toc", "toc": toc}
    if listed[selected].st_size > MAX_TOC_BYTES:  # a fact, not a refusal: never opened
        return {**record, "status": "toc_too_large", "toc": {**toc, "size_bytes": listed[selected].st_size}}
    try:
        _, data, facts = _read_toc_file(os.path.join(path, selected), listed[selected])
        parsed = parse_toc_bytes(data, file_name=selected)
    except TocError as exc:
        raise TocError([f"{folder}/{p}" for p in exc.problems]) from exc
    return {"folder": folder, "status": "ok", "toc": {**toc, **facts}, **parsed}


def read_file_record(path: str) -> dict:
    """The addon record for one TOC file given directly (file mode; the folder is not listed, but it
    is checked as in addon mode). Over 1 MiB refuses here: the caller named the file."""
    folder, data, facts = _read_toc_file(path)
    name = os.path.basename(path)
    return {"folder": folder, "status": "ok", "toc": {"file": name, "selected_by": "file", "candidates": [name],
                                                     **facts}, **parse_toc_bytes(data, file_name=name)}


def scan_addons_dir(addons_dir: str) -> dict:
    """The full scan document. TocError carrying every problem found in the whole directory."""
    path, scan_st = _check_dir(addons_dir, "scan directory")
    records, skipped = _then_recheck(lambda: _scan_records(path), path, scan_st, "scan directory")
    return build_document("scan", records, skipped)


def _scan_records(path: str) -> tuple[list, int]:
    """(records, skipped entries) of a checked scan directory; TocError carrying every problem found."""
    problems, folders, skipped = [], {}, 0
    for entry in _list_dir(path, "scan directory"):
        if path_deny.component_rule(entry.name):
            # A credential/token/config name: counted like a plain file, never stat'ed, listed or read.
            skipped += 1
            continue
        try:  # a clean name whose resolved full path is denied: refused with CREDENTIAL_PATH_DENIED before
            # its lstat (never reported as a mere link)
            _deny(os.path.join(path, entry.name), f"scan entry {entry.name!r}")
        except TocCredentialDenied as exc:
            problems += exc.problems
            continue
        try:
            st = _entry_lstat(entry, f"entry {entry.name!r}")
        except TocError as exc:
            problems += exc.problems
            continue
        if is_link(st):
            problems.append(f"{entry.name!r}: is a symlink or reparse point")
        elif stat.S_ISREG(st.st_mode):
            skipped += 1  # a plain file next to the addon folders: counted, never listed or read
        elif not stat.S_ISDIR(st.st_mode):
            problems.append(f"{entry.name!r}: neither a directory nor a regular file")
        elif problem := name_problem(entry.name):
            problems.append(f"addon folder {entry.name!r}: the name {problem}")
        else:
            folders[entry.name] = st
    problems += [f"addon folder names differ only by case: {g}" for g in _casefold_duplicates(folders)]
    records = []
    if len(folders) > MAX_ADDONS:
        problems.append(f"{len(folders)} addon folders (limit {MAX_ADDONS})")
    else:
        for folder, st in folders.items():
            try:
                records.append(read_addon_folder(os.path.join(path, folder), listed=st))
            except TocError as exc:
                problems += exc.problems
    if problems:
        raise TocError(problems)
    return records, skipped


def build_document(mode: str, records: list, skipped: int | None = None) -> dict:
    return {"format": FORMAT, "schema_version": SCHEMA_VERSION, "generated_by": GENERATED_BY,
            "mode": mode, "skipped_entries": skipped,
            "addons": sorted(records, key=lambda r: (r["folder"].casefold(), r["folder"]))}


def render(doc: dict) -> str:
    """The exact output text; validated against the schema first (SchemaError otherwise)."""
    schema_check.validate_or_raise(doc, SCHEMA)
    return json.dumps(doc, indent=2, sort_keys=True) + "\n"


# ---------------------------------------------------------------- command line

USAGE = "usage: toc_reader.py {file PATH.toc | addon FOLDER | scan ADDONS_DIR} [--json]"
MODES = {"file": lambda p: build_document("file", [read_file_record(p)]),
         "addon": lambda p: build_document("addon", [read_addon_folder(p)]),
         "scan": scan_addons_dir}


class OutputFailed(Exception):
    """stdout could not take the document: exit 2."""


def parse_args(argv: list[str]) -> tuple[str, str]:
    rest = [a for a in argv if a != "--json"]
    if len(argv) - len(rest) > 1:
        raise TocError("--json given more than once")
    if len(rest) != 2 or rest[0] not in MODES:
        raise TocError(f"expected a mode and one path. {USAGE}")
    mode, path = rest
    if not path.strip():
        raise TocError("the path argument must not be empty")
    if path.startswith("-"):
        raise TocError(f"unknown option {path!r}. {USAGE}")
    if dotdot(path):
        raise TocError("the path argument has a '..' segment (refused, never collapsed)")
    return mode, path


def _write_all(sink, data: bytes) -> None:
    """Every byte of data to a binary sink, continuing after short writes. A sink that takes nothing
    (would block: None or BlockingIOError; or 0) fails: OutputFailed, and nothing more is written."""
    view = memoryview(data)
    while view:
        try:
            n = sink.write(view)
        except BlockingIOError as exc:
            raise OutputFailed("stdout would block (a full non-blocking pipe)") from exc
        if n is None:
            raise OutputFailed("stdout would block (a full non-blocking pipe)")
        if type(n) is not int or not 0 < n <= len(view):
            raise OutputFailed(f"stdout took {n!r} of {len(view)} bytes")
        view = view[n:]


def emit(text: str) -> None:
    """Write the whole document as UTF-8 bytes (\\n kept on Windows) and flush, or raise OutputFailed.
    The bytes go to the unbuffered raw stream where there is one, so a failure leaves nothing of the
    document waiting in a buffer. A prefix already taken by a failing sink cannot be un-written."""
    out = sys.stdout
    if out is None:
        raise OutputFailed("stdout is closed")
    try:
        buffer = getattr(out, "buffer", None)
        if buffer is None:  # a text-only stream (no bytes layer)
            n = out.write(text)
            if n != len(text):
                raise OutputFailed(f"stdout took {n!r} of {len(text)} characters")
            out.flush()
            return
        out.flush()
        buffer.flush()
        raw = getattr(buffer, "raw", None)
        sink = raw if raw is not None else buffer
        _write_all(sink, text.encode("utf-8"))
        sink.flush()
    except (OSError, ValueError) as exc:
        raise OutputFailed(why(exc)) from exc


def say(message: str) -> None:
    """One diagnostic line on stderr; dropped (never sent to stdout) when there is no stderr."""
    err = sys.stderr
    if err is None or err is sys.stdout:
        return
    with contextlib.suppress(Exception):
        err.write(message + "\n")
        err.flush()


def main(argv: list[str] | None = None) -> int:
    try:
        mode, path = parse_args(sys.argv[1:] if argv is None else list(argv))
        emit(render(MODES[mode](path)))
    except TocError as exc:
        say(f"REFUSED (exit 2): {len(exc.problems)} problem(s):\n  " + "\n  ".join(exc.problems))
        return EXIT_REFUSED
    except schema_check.SchemaError as exc:
        say(f"REFUSED (exit 2): output failed its schema: {exc}")
        return EXIT_REFUSED
    except OutputFailed as exc:
        say(f"REFUSED (exit 2): cannot write to stdout: {exc}")
        return EXIT_REFUSED
    except Exception as exc:  # last resort: never a traceback, never exit 0/1
        say(f"REFUSED (exit 2): internal error: {type(exc).__name__}: {why(exc)}")
        return EXIT_REFUSED
    return EXIT_OK


def _drop(stream) -> None:
    """After a failed flush: what the stream holds goes nowhere and the interpreter's shutdown flush
    skips it. Each step stands alone (none needs a free descriptor but the first): the descriptor is
    pointed at os.devnull if one can be opened; the raw layer, then the stream, is closed (a closed
    raw layer makes the buffer report closed without writing; the std streams keep their descriptor,
    closefd=False); a stream that still is not closed is taken out of sys."""
    with contextlib.suppress(Exception):
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, stream.fileno())
        finally:
            os.close(devnull)
    for layer in (getattr(getattr(stream, "buffer", None), "raw", None), stream):
        with contextlib.suppress(Exception):
            layer.close()
    with contextlib.suppress(Exception):
        if stream.closed is True:
            return
    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is stream:
            setattr(sys, name, None)


def cli() -> int:
    """main() for a process. A failed flush leaves bytes in the stream's buffer; the interpreter would
    flush them again at shutdown, fail and exit 120. So both streams are flushed here, and one that
    fails is dropped (_drop): what was pending is never written a second time, and the exit code
    stays. A failed stdout flush turns exit 0 into 2; a failed stderr flush only loses diagnostics."""
    code = main()
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.flush()
        except Exception:
            if stream is sys.stdout and code == EXIT_OK:
                code = EXIT_REFUSED
                say("REFUSED (exit 2): cannot write to stdout: the final flush failed")
            _drop(stream)
    return code


if __name__ == "__main__":
    sys.exit(cli())
