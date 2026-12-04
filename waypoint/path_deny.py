"""The credential/token/config path deny rule (KGD-rails-deny-rule, R1). Pure; nothing wired yet.

KITGUIDE section 3 hard rule 3: agents never open credential, token or config files. Details,
status and threat model: docs/credential-deny.md. Expected verdicts: tests/fixtures/path_deny_vectors.json.

A path is split on both '/' and '\\' on every OS (drive and UNC prefixes are ordinary components,
empty parts skipped). Every component (the file and every ancestor) is judged, casefolded:

1. Listed names, anywhere: a component equals one of DENY_NAMES as written or as Win32 opens it.
   Each ':'-separated segment is compared (an NTFS stream 'auth.json:s', drive-relative
   'C:auth.json'), as written and with trailing dots and spaces stripped.
2. Stems: one of the component's words, minus one trailing plural 's', is in DENY_STEMS. Words:
   the component split on non-alphanumeric characters and at lower-to-upper case boundaries
   (my_tokens, TokenCache, client-secret.txt, credentials). 'tokenizer' and 'Secretariat' are one
   word each, so they pass.
3. WTF account tree: rule 2 does not apply to components after a 'WTF' component directly followed
   by 'Account' (exact, casefolded), so realm and character names like TokenRealm pass there. A
   component of only dots and spaces other than '.' (such as '..') ends the exemption.

check_path judges the given path first, with no file system call, then its resolved full path
(os.path.realpath, which follows symlinks and Windows junctions). A resolve failure is refused.
The only I/O in this module is that one realpath call.
"""
from __future__ import annotations

import os
import re

CODE = "CREDENTIAL_PATH_DENIED"
DENY_NAMES = frozenset({".codex", "auth.json", ".sandbox-secrets", "cap_sid", "config.wtf", "config-cache.wtf",
                        "credentials.json"})
DENY_STEMS = ("token", "secret", "credential")
UNRESOLVED = "the full path could not be resolved"

_SPLIT = re.compile(r"[\\/]+")
_WORD = re.compile(r"[^\W_]+")  # runs of letters and digits (Unicode)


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


def _listed(name: str) -> str | None:
    folded = name.casefold()
    for segment in folded.split(":"):
        for form in (segment, segment.rstrip(" .")):
            if form in DENY_NAMES:
                return f"a path component equals {form}"
    return None


def _words(name: str):
    for run in _WORD.findall(name):
        start = 0
        for i in range(1, len(run)):
            if run[i - 1].islower() and run[i].isupper():
                yield run[start:i].casefold()
                start = i
        yield run[start:].casefold()


def _stem(name: str) -> str | None:
    for word in _words(name):
        base = word[:-1] if word.endswith("s") else word
        if base in DENY_STEMS:
            return f"a path component has the stem {base}"
    return None


def path_rule(path) -> str | None:
    """The first rule any component of path (as given, unresolved) matches, or None. No I/O."""
    parts = components(path)
    in_tree = False
    for i, part in enumerate(parts):
        rule = _listed(part) or (None if in_tree else _stem(part))
        if rule:
            return rule
        if part != "." and not part.rstrip(" ."):
            in_tree = False
        elif part.casefold() == "wtf" and i + 1 < len(parts) and parts[i + 1].casefold() == "account":
            in_tree = True
    return None


def _verdict(path) -> tuple[str | None, bool]:
    rule = path_rule(path)
    if rule:
        return rule, False
    try:
        real = os.path.realpath(os.fspath(path))
    except (OSError, ValueError, RuntimeError):
        return UNRESOLVED, True
    return path_rule(real), True


def rule_for(path) -> str | None:
    """The rule the given path, then its resolved full path, matches; UNRESOLVED if it cannot be
    resolved; None if allowed. Never raises for a denial (for scan readers that record one)."""
    return _verdict(path)[0]


def is_denied(path) -> bool:
    """True where check_path would refuse."""
    return rule_for(path) is not None


def check_path(path, *, what: str, error: type[CredentialPathDenied] = CredentialPathDenied) -> None:
    """Raise `error` (CredentialPathDenied or a subclass) if path or its resolved full path is denied.
    `what` names the refused input (a flag or role such as "--input"); the message never has the path."""
    rule, resolved = _verdict(path)
    if rule:
        raise error(what, rule, resolved)
