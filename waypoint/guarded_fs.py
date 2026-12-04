"""Guarded file-system calls (KGD-rails-guarded-fs, R2): the one place readers open, list, stat or
write a path. Every call runs waypoint.path_deny.check_path on the path it is given (the given path
with no file-system call, then its resolved full path) and only then the real function, so a
path that names or resolves into a credential, token or config location is refused before
anything touches it (KITGUIDE section 3 hard rule 3). Stdlib only, Python 3.11+, Windows and Linux.

    guarded_fs.open(path, "rb", what="--input")      # builtins.open after the check
    guarded_fs.listdir(folder, what="--input", error=ReaderDenied)

`what` (a required keyword) names the refused input for the message, which never carries the
path; `error` is CredentialPathDenied or a reader's subclass. Each path argument is converted once
with os.fspath (str or bytes; anything else, an integer file descriptor too, is os.fspath's
TypeError) and that one value is both checked and passed to the real call, so a path object is
never asked twice (R2 fix 2). TABLE lists the exports built by
one factory (looked up on the real module at call time); scandir, glob, bundled_data,
load_source, replace and mkstemp are written by hand. exits_2_on_denial(prefix) maps a refusal
in a CLI main to one line on stderr and exit 2. tests/test_no_raw_fs.py fails on any raw open or
read outside this module (docs/credential-deny.md, "Guarded file system").

Threat model: misdirected paths and links that already exist; not a concurrent local attacker
(check-then-open races are out of scope).
"""
from __future__ import annotations

import builtins
import errno
import functools
import glob as _glob
import importlib.machinery
import importlib.util
import os
import pkgutil
import re
import sqlite3
import sys
import urllib.parse
from typing import NamedTuple

from . import path_deny
from .path_deny import CODE, CredentialPathDenied, check_path

__all__ = ["CredentialPathDenied", "DeniedEntry", "GuardedEntry", "Scan", "TABLE", "bundled_data",
           "exists", "exits_2_on_denial", "getmtime", "getsize", "glob", "isdir", "isfile", "islink", "lexists",
           "listdir", "load_source", "lstat", "makedirs", "mkstemp", "open", "os_open", "replace", "resolved",
           "scandir", "sqlite_connect", "stat"]

# export -> (module, function): the real call, looked up when the export is called.
TABLE = {
    "open": (builtins, "open"),
    "os_open": (os, "open"),
    "stat": (os, "stat"),
    "lstat": (os, "lstat"),
    "listdir": (os, "listdir"),
    "isfile": (os.path, "isfile"),
    "isdir": (os.path, "isdir"),
    "exists": (os.path, "exists"),
    "lexists": (os.path, "lexists"),
    "islink": (os.path, "islink"),
    "getsize": (os.path, "getsize"),
    "getmtime": (os.path, "getmtime"),
    "makedirs": (os, "makedirs"),
    "sqlite_connect": (sqlite3, "connect"),
    "resolved": (os.path, "realpath"),
}
# Keywords that would make the real call open something other than the checked path.
_REDIRECTS = ("dir_fd", "opener")


class DeniedEntry(NamedTuple):
    """A scan child that was not statted or opened: its listed name, the rule, whether the resolved
    full path matched, and reason CREDENTIAL_PATH_DENIED (Lead 2026-12-03 21:09 CT ruling 2)."""
    name: str
    rule: str
    resolved: bool
    reason: str = CODE


def _verdict(path) -> tuple[str | None, bool]:
    rule = path_deny.path_rule(path)
    if rule:
        return rule, False
    rule = path_deny.rule_for(path)
    return rule, rule is not None


def _guarded(name, targets=None):
    """The export `name`: the path converted once (os.fspath), check_path on it (or on what
    targets(path, args, kwargs) says the real call opens), then TABLE[name]'s function on that same
    value, looked up now so a test can stand in for it."""
    owner, attr = TABLE[name]

    def call(path, *args, what: str, error: type[CredentialPathDenied] = CredentialPathDenied, **kwargs):
        for key in _REDIRECTS:
            if key in kwargs:
                raise TypeError(f"guarded {name}() does not take {key}=: the checked path must be the one used")
        path = os.fspath(path)  # once: this value is checked and used
        for target in targets(path, args, kwargs) if targets else (path,):
            check_path(target, what=what, error=error)
        return getattr(owner, attr)(path, *args, **kwargs)

    call.__name__ = call.__qualname__ = name
    call.__doc__ = (f"{getattr(owner, '__name__', owner)}.{attr}(path, ...) after "
                    "path_deny.check_path(path, what=what, error=error).")
    return call


_DRIVE_URI = re.compile(r"/[A-Za-z]:")


def _sqlite_targets(database, args, kwargs):
    """What sqlite3.connect opens: the name as given, or with uri=True and a 'file:' name, the
    percent-decoded path of the URI (a host other than localhost kept as a leading //host component)."""
    if args:
        raise TypeError("guarded sqlite_connect() takes its options as keywords (a positional uri= could follow)")
    text = os.fsdecode(database)  # already converted once by the factory
    if not kwargs.get("uri") or text[:5].casefold() != "file:":
        return (database,)
    parts = urllib.parse.urlsplit("file:" + text[5:])
    path = urllib.parse.unquote(parts.path)
    if parts.netloc and parts.netloc.casefold() != "localhost":
        return (f"//{urllib.parse.unquote(parts.netloc)}{path}",)
    if os.name == "nt" and _DRIVE_URI.match(path):
        path = path[1:]
    return (path,)


open = _guarded("open")  # noqa: A001 (the guarded builtin)
os_open = _guarded("os_open")
stat = _guarded("stat")
lstat = _guarded("lstat")
listdir = _guarded("listdir")
isfile = _guarded("isfile")
isdir = _guarded("isdir")
exists = _guarded("exists")
lexists = _guarded("lexists")
islink = _guarded("islink")
getsize = _guarded("getsize")
getmtime = _guarded("getmtime")
makedirs = _guarded("makedirs")
sqlite_connect = _guarded("sqlite_connect", _sqlite_targets)
resolved = _guarded("resolved")


class GuardedEntry:
    """One scandir child. name and path come from the listing (no I/O); stat() and is_*() check
    the child path first, so a denied child is refused before it is statted."""

    __slots__ = ("_entry", "_what", "_error", "name", "path")

    def __init__(self, entry, what, error):
        self._entry, self._what, self._error = entry, what, error
        self.name, self.path = entry.name, entry.path

    def _checked(self):
        check_path(self.path, what=self._what, error=self._error)
        return self._entry

    def stat(self, *, follow_symlinks=True):
        return self._checked().stat(follow_symlinks=follow_symlinks)

    def is_file(self, *, follow_symlinks=True):
        return self._checked().is_file(follow_symlinks=follow_symlinks)

    def is_dir(self, *, follow_symlinks=True):
        return self._checked().is_dir(follow_symlinks=follow_symlinks)

    def is_symlink(self):
        return self._checked().is_symlink()

    def inode(self):
        return self._checked().inode()

    def __fspath__(self):
        return self.path

    def __repr__(self):
        return f"<GuardedEntry {self.name!r}>"


class Scan:
    """What scandir returns: an iterator of GuardedEntry and a context manager (closes the listing).
    With denied_entries (a list), a denied child is appended as a DeniedEntry and skipped."""

    def __init__(self, listing, what, error, denied_entries):
        self._listing, self._what, self._error, self._denied = listing, what, error, denied_entries
        self._it = iter(listing)

    def __iter__(self):
        return self

    def __next__(self):
        while True:
            entry = next(self._it)
            if self._denied is not None:
                rule, resolved_match = _verdict(entry.path)
                if rule:
                    self._denied.append(DeniedEntry(entry.name, rule, resolved_match))
                    continue
            return GuardedEntry(entry, self._what, self._error)

    def close(self):
        close = getattr(self._listing, "close", None)
        if close is not None:
            close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def scandir(path, *, what: str, error: type[CredentialPathDenied] = CredentialPathDenied,
            denied_entries: list | None = None) -> Scan:
    """os.scandir(path) after the check. Each child is checked before stat()/is_*() on it; with a
    denied_entries list, a denied child is reported there (CREDENTIAL_PATH_DENIED) and the scan
    carries on."""
    path = os.fspath(path)  # once: this value is checked and listed
    check_path(path, what=what, error=error)
    return Scan(os.scandir(path), what, error, denied_entries)


def glob(pattern, *, what: str, error: type[CredentialPathDenied] = CredentialPathDenied,
         denied_entries: list | None = None) -> list:
    """glob.glob(pattern) with wildcards in the last component only (no '**'), so the only listing
    is of the folder, which is checked first; a pattern with no wildcard is checked as a path.
    Each match is then checked: refused, or with denied_entries reported there and left out.
    A bytes pattern is a ValueError, before any check or listing."""
    pattern = os.fspath(pattern)  # once: this value is checked and globbed
    if isinstance(pattern, bytes):
        raise ValueError("guarded_fs.glob takes a str pattern, not bytes")
    folder, last = os.path.split(pattern)
    if not last or _glob.has_magic(folder) or "**" in last:
        raise ValueError("guarded glob takes wildcards in the last component only, without '**'")
    check_path(folder or os.curdir, what=what, error=error)
    if not _glob.has_magic(last):
        check_path(pattern, what=what, error=error)
    matches = []
    for match in _glob.glob(pattern):
        rule, resolved_match = _verdict(match)
        if not rule:
            matches.append(match)
        elif denied_entries is None:
            raise error(what, rule, resolved_match)
        else:
            denied_entries.append(DeniedEntry(os.path.basename(match), rule, resolved_match))
    return matches


def bundled_data(package: str, module_file, name: str, *, what: str,
                 error: type[CredentialPathDenied] = CredentialPathDenied) -> bytes:
    """pkgutil.get_data(package, name) (a copy shipped inside the package or the PC zip), after
    checking the path that call reads: <folder of the imported package>/<name split on '/'>. The
    package must already be imported (get_data would otherwise find and import it, reading and
    writing caches on the way) and module_file (pass the calling module's __file__) must be in its
    folder, so the checked path is the one read."""
    module_file = os.fspath(module_file)  # once: this value is matched to the folder
    origin = getattr(sys.modules.get(package), "__file__", None)
    if origin is None:
        raise ImportError(f"bundled_data: package {package!r} is not imported from a folder")
    folder = os.path.dirname(os.path.abspath(origin))
    check_path(os.path.join(folder, *name.split("/")), what=what, error=error)
    if os.path.normcase(folder) != os.path.normcase(os.path.dirname(os.path.abspath(module_file))):
        raise ValueError(f"bundled_data: module_file is not in package {package!r}'s folder, which get_data reads")
    return pkgutil.get_data(package, name)


def load_source(name: str, path, *, what: str, error: type[CredentialPathDenied] = CredentialPathDenied):
    """The module at path (a .py source file), loaded under `name` after the check: the source
    bytes are read through the guarded open and compiled and run in memory, in a module whose
    spec has no loader, so no bytecode cache (__pycache__) is read or written (with
    sys.dont_write_bytecode set while it runs, for imports the module makes). Not added to
    sys.modules; ImportError for a path that is not a source file."""
    path = os.fspath(path)  # once: this value is checked and read
    check_path(path, what=what, error=error)
    filename = os.path.abspath(os.fsdecode(path))
    if not filename.endswith(tuple(importlib.machinery.SOURCE_SUFFIXES)):
        raise ImportError(f"cannot load {name}: not a source file")
    with open(path, "rb", what=what, error=error) as fh:
        source = fh.read()
    module = importlib.util.module_from_spec(importlib.machinery.ModuleSpec(name, None, origin=filename))
    module.__file__ = filename
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        exec(compile(source, filename, "exec", dont_inherit=True), module.__dict__)
    finally:
        sys.dont_write_bytecode = saved
    return module


def replace(src, dst, *, what: str, error: type[CredentialPathDenied] = CredentialPathDenied) -> None:
    """os.replace(src, dst) after checking both."""
    src, dst = os.fspath(src), os.fspath(dst)  # once each: these values are checked and used
    check_path(src, what=what, error=error)
    check_path(dst, what=what, error=error)
    return os.replace(src, dst)


TEMP_NAME_ATTEMPTS = 16  # as waypoint.raid_readiness.make_temp_file; tempfile.mkstemp tries TMP_MAX names
TEMP_OPEN_FLAGS = (os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NOINHERIT", 0)
                   | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0))


def mkstemp(dir, prefix: str = "", suffix: str = "", *, what: str,  # noqa: A002 (tempfile.mkstemp's name)
            error: type[CredentialPathDenied] = CredentialPathDenied) -> tuple[int, str]:
    """(fd, absolute path) of a new empty file in `dir`, as tempfile.mkstemp gives (mode 0600 on
    POSIX, not inherited, binary), after checking the folder and each candidate name; at most
    TEMP_NAME_ATTEMPTS names, retried as waypoint.raid_readiness.make_temp_file retries them."""
    dir = os.fspath(dir)  # once: this value is checked and joined
    check_path(dir, what=what, error=error)
    for _ in range(TEMP_NAME_ATTEMPTS):
        path = os.path.abspath(os.path.join(dir, f"{prefix}{os.urandom(6).hex()}{suffix}"))
        check_path(path, what=what, error=error)
        try:
            return os.open(path, TEMP_OPEN_FLAGS, 0o600), path
        except FileExistsError:
            continue
        except PermissionError:
            if os.name == "nt" and os.path.isdir(dir) and os.access(dir, os.W_OK):
                continue
            raise
    raise FileExistsError(errno.EEXIST, f"no usable temporary file name after {TEMP_NAME_ATTEMPTS} attempts: "
                                        f"{dir} may not be writable")


def refusal(exc: CredentialPathDenied) -> str:
    """The refusal text rebuilt from what, rule and resolved, so a subclass cannot add the path."""
    return str(CredentialPathDenied(exc.what, exc.rule, exc.resolved))


def exits_2_on_denial(prefix: str):
    """Decorator for a CLI main: a CredentialPathDenied raised inside it (for a target the user
    named: an input or --out) prints `<prefix>: <refusal>` on stderr, one line without the path,
    and the main returns 2. Everything else passes through unchanged."""
    if not isinstance(prefix, str):
        raise TypeError("exits_2_on_denial(prefix) takes the CLI's refusal prefix, e.g. 'daily_snapshot: FAILED'")
    if not prefix.strip():
        raise ValueError("exits_2_on_denial(prefix) needs a non-empty prefix")

    def decorate(main):
        @functools.wraps(main)
        def guarded_main(*args, **kwargs):
            try:
                return main(*args, **kwargs)
            except CredentialPathDenied as exc:
                print(f"{prefix}: {refusal(exc)}", file=sys.stderr, flush=True)
                return 2
        return guarded_main
    return decorate
