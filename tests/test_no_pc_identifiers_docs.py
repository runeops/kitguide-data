"""Docs and contract files carry no PC identifiers (Windows user, PC hostname,
drive + user paths, the real game-drive path). Placeholders only:
$env:USERPROFILE / $env:LOCALAPPDATA, <user>, <host>, <ACCOUNT>, <WOW>.

The identifiers are checked by sha256 so this file never spells them.
(The T-002 branch has its own test_daily_snapshot.NoPrivatePaths for the
bundle and fixtures; this one covers the docs.)
"""
import hashlib
import os
import re
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# sha256 of the lowercased Windows user name and PC hostname.
BANNED_SHA256 = {
    "c2170caea9f699a06fa500b6678f9b7ba2b491638fdb8ced5c7b257abc432561": "Windows user name",
    "dea609cfafd8236102340a6cd5cf24e4955fdac136c9ec00f35af495451726fc": "PC hostname",
}
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{2,}")
USERS_DIR = re.compile(r"Users[\\/]+([^\\/\s`'\"<>)]+)")  # C:\Users\<this>
ALLOWED_USER_DIRS = {"Public", "Default"}
PATTERNS = {
    "drive + user path": re.compile(r"\b[A-Za-z]:[\\/]+Users[\\/]+(?!<)"),
    "real game-drive path": re.compile(r"\b[A-Za-z]:[\\/]+[^`\s]*World of Warcraft", re.I),
    "real account folder": re.compile(r"WTF[\\/]+Account[\\/]+(?!<)[A-Za-z0-9#]"),
}


def scanned_files():
    """Tracked docs and contract files: top-level *.md, docs/, contract/, companion/, team/tickets/,
    and the T-009 lockout fixtures."""
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        files = out.splitlines()
    except (OSError, subprocess.CalledProcessError):
        files = [os.path.relpath(os.path.join(d, f), ROOT) for d, _, fs in os.walk(ROOT) for f in fs]
    return sorted(f for f in files
                  if (("/" not in f and f.endswith(".md"))
                      or f.startswith(("docs/", "contract/", "companion/", "team/tickets/", "tests/fixtures/lockouts/")))
                  and os.path.isfile(os.path.join(ROOT, f)))


def findings(text):
    hits = []
    for tok in set(TOKEN.findall(text)):
        what = BANNED_SHA256.get(hashlib.sha256(tok.lower().encode()).hexdigest())
        if what:
            hits.append(what)
    for m in USERS_DIR.finditer(text):
        if m.group(1) not in ALLOWED_USER_DIRS and not m.group(1).startswith(("$", "%")):
            hits.append("user folder name")
    for what, pat in PATTERNS.items():
        if pat.search(text):
            hits.append(what)
    return sorted(set(hits))


class NoPcIdentifiersInDocs(unittest.TestCase):
    def test_scope_is_not_empty(self):
        files = scanned_files()
        for must in ("README.md", "WAYPOINT.md", "docs/roadmap.md", "contract/v1/README.md"):
            self.assertIn(must, files)

    def test_docs_and_contract_are_clean(self):
        for rel in scanned_files():
            with open(os.path.join(ROOT, rel), "rb") as fh:
                text = fh.read().decode("utf-8", "replace")
            self.assertEqual(findings(text), [], rel)  # names the kind of hit, never the value

    def test_detector_catches_each_kind(self):
        # Made-up identifiers hashed the same way, so no real value appears here.
        fake = {hashlib.sha256(b"fakeuser").hexdigest(): "Windows user name",
                hashlib.sha256(b"desktop-fake123").hexdigest(): "PC hostname"}
        from unittest import mock
        patch = mock.patch.dict(BANNED_SHA256, fake)
        patch.start(); self.addCleanup(patch.stop)
        cases = {
            "C:\\Users\\FakeUser\\AppData": ["Windows user name", "drive + user path", "user folder name"],
            "machine DESKTOP-FAKE123": ["PC hostname"],
            "C:\\Users\\bob\\x": ["drive + user path", "user folder name"],
            "Y:\\Games\\World of Warcraft\\_forever_": ["real game-drive path"],
            "WTF\\Account\\MYACCOUNT1": ["real account folder"],
        }
        for text, want in cases.items():
            self.assertEqual(findings(text), sorted(want))
        for ok in ("$env:LOCALAPPDATA\\io.addonwell.desktop", "C:\\Users\\<user>\\AppData", "<WOW>\\_forever_",
                   "WTF\\Account\\<ACCOUNT>", "machine <host>"):
            self.assertEqual(findings(ok), [], ok)


if __name__ == "__main__":
    unittest.main()
