"""One shared credential/token/config path deny check (KGD-rails-credential-deny).

KITGUIDE section 3 hard rule 3: agents never open credential, token or config files. Every reader
that opens or lists files that can live under Nathan's PC folders calls ``check_path`` (or
``is_denied`` where the reader already skips unrelated entries) BEFORE any open, os.open, listdir,
scandir or stat of the target. Details and the list of wired readers: docs/credential-deny.md.

Rule: the given path AND its resolved full path (os.path.realpath, which follows symlinks and
Windows junctions) are split on both '/' and '\\' (drive and UNC prefixes become ordinary
components, empty parts are skipped). A path is refused when ANY component, casefolded,

- equals one of DENY_NAMES, compared both as written and as Win32 opens it (trailing dots and
  spaces stripped, and only the part before an NTFS ':stream' suffix); or
- contains one of DENY_SUBSTRINGS ("token": token.json, my_tokens, TokenCache).

A path whose full path cannot be resolved (realpath raises) is refused too: fail closed.
Refusal is ``CredentialPathDenied`` (a ValueError; ``code`` CREDENTIAL_PATH_DENIED), whose message
names what was refused (a flag or a role such as "--input") and the rule that matched, never the
path and never anything read from a file (nothing is read). Stdlib only, Python 3.11+, Windows
and Linux. Broader lists (daily_snapshot.FORBIDDEN_PATH_PARTS: "secret", "credential") stay in
force on top of this one where they apply.
"""
from __future__ import annotations

import os
import re

CODE = "CREDENTIAL_PATH_DENIED"
DENY_NAMES = frozenset({".codex", "auth.json", ".sandbox-secrets", "cap_sid", "config.wtf", "config-cache.wtf",
                        "credentials.json"})
DENY_SUBSTRINGS = ("token",)
UNRESOLVED = "the full path could not be resolved"

_SPLIT = re.compile(r"[\\/]+")


class CredentialPathDenied(ValueError):
    """A path names, or resolves into, a credential/token/config location. Never carries the path."""

    code = CODE

    def __init__(self, what: str, rule: str, resolved: bool = False):
        self.what, self.rule, self.resolved = what, rule, resolved
        where = " (in the resolved full path)" if resolved else ""
        super().__init__(f"refusing {what}: {CODE}: {rule}{where}")


def components(path) -> list[str]:
    """Every non-empty component of path, split on '/' and '\\' on every OS."""
    return [part for part in _SPLIT.split(os.fsdecode(os.fspath(path))) if part]


def _forms(name: str) -> set[str]:
    folded = name.casefold()
    stem = folded.split(":", 1)[0]
    return {folded, folded.rstrip(" ."), stem, stem.rstrip(" .")}


def component_rule(name: str) -> str | None:
    """The rule one path component matches, or None."""
    forms = _forms(name)
    for deny in sorted(DENY_NAMES):
        if deny in forms:
            return f"a path component equals {deny}"
    folded = name.casefold()
    for sub in DENY_SUBSTRINGS:
        if sub in folded:
            return f"a path component contains {sub}"
    return None


def path_rule(path) -> str | None:
    """The first rule any component of path (as given, unresolved) matches, or None. No I/O."""
    for part in components(path):
        rule = component_rule(part)
        if rule:
            return rule
    return None


def check_path(path, *, what: str = "path", error: type[CredentialPathDenied] = CredentialPathDenied) -> None:
    """Raise `error` (CredentialPathDenied or a subclass) if path or its resolved full path is denied.
    The given path is judged first, with no file system call at all; only then is it resolved."""
    rule = path_rule(path)
    if rule:
        raise error(what, rule)
    try:
        real = os.path.realpath(os.fspath(path))
    except (OSError, ValueError):
        raise error(what, UNRESOLVED, True) from None
    rule = path_rule(real)
    if rule:
        raise error(what, rule, True)


def bundled_data(package: str, module_file: str, name: str, *, what: str,
                 error: type[CredentialPathDenied] = CredentialPathDenied):
    """pkgutil.get_data(package, name) (a copy shipped inside the package or the PC zip), after
    check_path on the path that call reads: <folder of module_file>/<name> (pkgutil joins the package
    folder and name the same way; inside a zip that path runs through the zip file itself). Pass the
    calling module's __file__ (looked up at call time)."""
    check_path(os.path.join(os.path.dirname(os.path.abspath(module_file)), name), what=what, error=error)
    import pkgutil
    return pkgutil.get_data(package, name)


def is_denied(path) -> bool:
    """True where check_path would refuse: for readers that skip (never touch) a denied entry."""
    try:
        check_path(path)
    except CredentialPathDenied:
        return True
    return False
