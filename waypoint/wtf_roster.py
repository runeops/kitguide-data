"""Read-only roster discovery from WTF folder names (KGD-wtf-roster-discovery-v1, LED-54).

discover_characters(wtf_root) walks <wtf_root>/Account/<acct>/<numeric realm dir>/<char dir> by folder
names only and returns the character folder names as a sorted, deduplicated tuple of opaque keys
(D-034: the whole CHARDIR is the key; Forever has no realms). No file is opened, read or written.
Every listing and lstat goes through waypoint.guarded_fs. A symlink or (Windows) reparse point, live
or dangling, is refused wherever it is met. Every WtfRosterError has constant text: no path, folder
name or count. Standalone in v1 (pc_gate none). Details: docs/wtf-roster.md.
"""
from __future__ import annotations

import os
import stat

from . import guarded_fs as gfs
from .path_deny import CredentialPathDenied

__all__ = ["WtfRosterError", "discover_characters"]

MAX_ACCOUNTS = 64  # account folders under Account
MAX_REALM_DIRS = 64  # numeric realm dirs in one account folder
MAX_CHARACTERS = 4096  # character folders in the whole tree, before deduplication
REPARSE_POINT = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT
ACCOUNT = "Account"
SAVED_VARIABLES = "savedvariables"
WHAT = "the WTF folder"
DENY = {"what": WHAT}

BAD_ROOT = "wtf roster: the WTF folder or its Account folder is missing, not a directory, or cannot be read"
LINK = "wtf roster: a symlink or junction was found in the WTF folder tree"
BAD_NAME = "wtf roster: a character folder name is not valid"
TOO_MANY = "wtf roster: the WTF folder tree is over a folder limit"
DENIED = "wtf roster: a path in the WTF folder tree is refused by the credential deny rule"


class WtfRosterError(ValueError):
    """A refusal with constant text. Never carries a path, a folder name or a count."""


def _fail(message: str):
    raise WtfRosterError(message) from None


def _is_link(st) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool((getattr(st, "st_file_attributes", 0) or 0) & REPARSE_POINT)


def _check_dir(path: str) -> None:
    """Refuse unless path is a directory that is not a link (lstat, so a dangling link is seen)."""
    try:
        st = gfs.lstat(path, **DENY)
    except CredentialPathDenied:
        _fail(DENIED)
    except (OSError, ValueError):
        _fail(BAD_ROOT)
    if _is_link(st):
        _fail(LINK)
    if not stat.S_ISDIR(st.st_mode):
        _fail(BAD_ROOT)


def _folders(path: str) -> list[str]:
    """Sorted names of the folders directly in path. Files are skipped; a link or (Windows) reparse point
    among the entries is refused; a child the credential deny rule refuses is skipped unstatted."""
    denied: list = []
    try:
        with gfs.scandir(path, denied_entries=denied, **DENY) as scan:
            entries = list(scan)
    except CredentialPathDenied:
        _fail(DENIED)
    except (OSError, ValueError):
        _fail(BAD_ROOT)
    names = []
    for entry in entries:
        try:
            st = entry.stat(follow_symlinks=False)
        except CredentialPathDenied:
            _fail(DENIED)
        except OSError:
            _fail(BAD_ROOT)
        if _is_link(st):
            _fail(LINK)
        name = os.fsdecode(entry.name)
        if stat.S_ISDIR(st.st_mode) and name.casefold() != SAVED_VARIABLES:
            names.append(name)
    return sorted(names)


def _bad_name(name: str) -> bool:
    return (not name.strip() or name != name.strip() or not name.strip(". ") or name.endswith(".") or "/" in name
            or "\\" in name or any(ord(ch) < 32 or 0x7F <= ord(ch) <= 0x9F for ch in name))


def discover_characters(wtf_root) -> tuple[str, ...]:
    """The character folder names under wtf_root, sorted and deduplicated. Raises WtfRosterError."""
    try:
        root = os.fsdecode(os.fspath(wtf_root))
    except TypeError:
        _fail(BAD_ROOT)
    _check_dir(root)
    account = os.path.join(root, ACCOUNT)
    _check_dir(account)
    accounts = _folders(account)
    if len(accounts) > MAX_ACCOUNTS:
        _fail(TOO_MANY)
    found: set[str] = set()
    seen = 0
    for acct in accounts:
        acct_dir = os.path.join(account, acct)
        realms = [r for r in _folders(acct_dir) if r.isascii() and r.isdigit()]
        if len(realms) > MAX_REALM_DIRS:
            _fail(TOO_MANY)
        for realm in realms:
            for char in _folders(os.path.join(acct_dir, realm)):
                seen += 1
                if seen > MAX_CHARACTERS:
                    _fail(TOO_MANY)
                if _bad_name(char):
                    _fail(BAD_NAME)
                found.add(char)
    return tuple(sorted(found))
