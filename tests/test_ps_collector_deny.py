"""KGD-rails-ps-collector (R6): scripts/pc/source-health-collect.ps1 applies the credential deny rule.

The collector carries a PowerShell port of waypoint.path_deny (Get-DenyRule = path_rule, the
resolved half Get-PathDenial = rule_for, Get-SafeRule = wayscribe.safe_rule) between the
`# BEGIN/END GENERATED DENY RULE` lines. Its $Deny lists are generated from path_deny by
waypoint.source_health.deny_block (print_collector uses it too), and Parity fails on drift.
Regenerate the committed block with:

    python3 tests/test_ps_collector_deny.py --write-deny-block

The PowerShell tests run through every shell found (pwsh and, where it exists, Windows PowerShell
5.1 `powershell`) and skip only when there is none. Synthetic temp trees only: nothing here runs on
or reads the PC. The clean run's stdout is pinned to base 098b410's (same tree, pwsh 7.5.4).
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from _symlinks import can_symlink, require_symlinks  # noqa: E402
from waypoint import path_deny as pd  # noqa: E402
from waypoint import source_health as sh  # noqa: E402
from waypoint import wayscribe  # noqa: E402

BEGIN, END = "# BEGIN GENERATED DENY RULE", "# END GENERATED DENY RULE"
REGENERATE = "python3 tests/test_ps_collector_deny.py --write-deny-block"
SHELLS = [s for s in (shutil.which("pwsh"), shutil.which("powershell")) if s]
NO_SHELL = "no PowerShell (pwsh or powershell) on PATH"
ROSTER = os.path.join(HERE, "fixtures", "source_health", "tracked_characters.json")
ACCOUNT_PLACEHOLDER = "$WowAccount = '<WOW>\\_forever_\\WTF\\Account\\<ACCOUNT>'"
# sha256 of base 098b410's stdout (CRLF read as LF) on Collector.build()'s clean tree.
BASE_CLEAN_SHA256 = "c07ccb35572f917086e5ae23919a8d73bdc54240cd6f103246ca34a3668b1f7b"
EXCLUDED = {}  # vector path -> why PowerShell cannot reproduce it (none today)
REFUSED = b"source-health-collect: refused: credential/config path\n"
TREE = ("wow", "_forever_", "WTF", "Account", "ACCT")
CHARS = ("Testa-Shaman", "Testo-Druid")
JOB = {"created": "2026-11-20T10:00:00Z", "entries": [
    {"id": 101, "name": "Questie", "from_version": "1.0.1", "to_version": "1.0.2", "url": "u", "notes": "n"}]}
LUA = ('WayscribeDB = {\n  ["meta"] = {\n    ["clientBuild"] = "71091",\n    ["interface"] = 11508,\n'
       '    ["addonVersion"] = "%s",\n  },\n}\n')


def read_script():
    with open(sh.PS1, encoding="utf-8", newline="") as fh:
        return fh.read()


def block(text):
    """The deny block of a collector text, marker lines included."""
    start = text.index(BEGIN)
    return text[start:text.index(END, start) + len(END)]


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(data if isinstance(data, str) else json.dumps(data))


def run_ps(shell, script, *args, env=None, merge=False):
    """(exit code, stdout, stderr) of one PowerShell run, CRLF read as LF."""
    cmd = [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script, *args]
    full_env = dict(os.environ, POWERSHELL_TELEMETRY_OPTOUT="1", POWERSHELL_UPDATECHECK="Off", **(env or {}))
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT if merge else subprocess.PIPE,
                          env=full_env, timeout=600)
    return proc.returncode, proc.stdout.replace(b"\r\n", b"\n"), (proc.stderr or b"").replace(b"\r\n", b"\n")


def skipped(*entries):
    """The expected stderr skipped line for (rule, kind) pairs, parsed."""
    return {"skipped": [wayscribe.skipped_entry(rule, kind, scan="source_health_collect") for rule, kind in entries]}


class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ps-collector-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def p(self, *parts):
        return os.path.join(self.tmp, *parts)

    def link(self, target, *parts):
        os.makedirs(target, exist_ok=True)
        os.makedirs(os.path.dirname(self.p(*parts)), exist_ok=True)
        os.symlink(target, self.p(*parts), target_is_directory=True)
        return self.p(*parts)


class Parity(unittest.TestCase):
    def test_committed_block_is_the_generated_block(self):
        text = read_script()
        self.assertEqual((text.count(BEGIN), text.count(END)), (1, 1))
        self.assertEqual(block(sh.deny_block(text)), block(text),
                         f"the collector's deny lists differ from waypoint/path_deny; regenerate with: {REGENERATE}")
        self.assertEqual(sh.deny_block(text), text)

    def test_generator_follows_path_deny(self):
        text = read_script()
        for attr, value, shown in (("DENY_NAMES", pd.DENY_NAMES | {"extra.ini"}, "'extra.ini'"),
                                   ("DENY_WORDS", pd.DENY_WORDS + ("passwd",), "'passwd'"),
                                   ("CODE", "OTHER_CODE", "'OTHER_CODE'")):
            with self.subTest(attr=attr), mock.patch.object(pd, attr, value):
                changed = sh.deny_block(text)
                self.assertNotEqual(changed, text)
                self.assertIn(shown, block(changed))
                self.assertEqual(changed.replace(block(changed), ""), text.replace(block(text), ""))

    def test_print_collector_carries_the_python_lists(self):
        with mock.patch.object(pd, "DENY_NAMES", pd.DENY_NAMES | {"extra.ini"}):
            printed = sh.print_collector(ROSTER)
        self.assertIn("'extra.ini'", block(printed))
        self.assertIn("$Characters = @('Testa-Shaman', 'Testo-Druid')", printed)

    def test_old_substring_check_is_gone(self):
        self.assertNotIn("$Refused", read_script())


@unittest.skipUnless(SHELLS, NO_SHELL)
class Vectors(TempCase):
    """Every path_deny vector and a set of temp links through the PowerShell functions, one run per shell."""

    HARNESS = (". $args[0]\n"
               "$in = [IO.File]::ReadAllText($args[1]) | ConvertFrom-Json\n"
               "$rules = New-Object System.Collections.ArrayList\n"
               "foreach ($p in $in.rule) { $r = Get-DenyRule $p; $s = $null; if ($r) { $s = Get-SafeRule $r }; "
               "[void]$rules.Add(@($r, $s)) }\n"
               "$res = New-Object System.Collections.ArrayList\n"
               "foreach ($p in $in.resolve) { [void]$res.Add((Get-PathDenial $p)) }\n"
               "ConvertTo-Json -InputObject ([ordered]@{ rule = $rules.ToArray(); resolve = $res.ToArray() }) "
               "-Compress -Depth 4\n")

    def links(self):
        """(path, expected rule_for) on temp paths, links where they can be made."""
        cases = [(self.p("plain", "x.lua"), None), (self.p("a", "..", ".codex", "x"), "a path component equals .codex"),
                 (self.p("WTF", "Account", "A", "TokenRealm", "x.lua"), None)]
        if not can_symlink():
            return cases
        codex, tokens, acct = self.p(".codex"), self.p("tokens"), self.p("WTF", "Account", "A")
        os.makedirs(self.p("WTF", "Account", "A", "TokenRealm"))
        self.link(codex, "lnk")
        self.link(self.p("lnk"), "chain")
        os.symlink(".codex", self.p("rel"), target_is_directory=True)
        return cases + [
            (self.p("lnk", "x.json"), "a path component equals .codex"),
            (self.p("chain", "missing", "deeper"), "a path component equals .codex"),
            (self.p("rel", "x"), "a path component equals .codex"),
            (self.link(tokens, "WTF", "Account", "A", "out") + os.sep + "x.lua", "a path component contains token"),
            (os.path.join(self.link(os.path.join(acct, "TokenRealm"), "WTF", "Account", "B", "back"), "x.lua"), None)]

    def test_every_vector_and_the_resolved_half_match_python(self):
        with open(os.path.join(HERE, "fixtures", "path_deny_vectors.json"), encoding="utf-8") as fh:
            vectors = [v for v in json.load(fh) if v["path"] not in EXCLUDED]
        self.assertEqual(len(vectors), 139 - len(EXCLUDED))
        links = self.links()
        write(self.p("block.ps1"), block(read_script()) + "\n")
        write(self.p("harness.ps1"), self.HARNESS)
        write(self.p("in.json"), {"rule": [v["path"] for v in vectors], "resolve": [p for p, _ in links]})
        for shell in SHELLS:
            with self.subTest(shell=shell):
                code, out, err = run_ps(shell, self.p("harness.ps1"), self.p("block.ps1"), self.p("in.json"))
                self.assertEqual((code, err), (0, b""), out)
                got = json.loads(out)
                for v, (rule, safe) in zip(vectors, got["rule"], strict=True):
                    self.assertEqual(rule, v["rule"], v["path"])
                    self.assertEqual(rule, pd.path_rule(v["path"]), v["path"])
                    self.assertEqual(safe, v["rule"] and wayscribe.safe_rule(v["rule"]), v["path"])
                for (path, want), rule in zip(links, got["resolve"], strict=True):
                    self.assertEqual((rule, pd.rule_for(path)), (want, want), path)


@unittest.skipUnless(SHELLS, NO_SHELL)
class Collector(TempCase):
    """The real script on a synthetic tree, placeholders replaced in a copy, LOCALAPPDATA in the temp dir."""

    def build(self, account=TREE, la="la"):
        changes = self.p(la, "io.addonwell.desktop", "changes")  # Join-Path makes it two folders, also on POSIX
        write(os.path.join(changes, "job-a.json"), JOB)
        write(os.path.join(changes, "job-b.brief.json"), JOB)
        write(os.path.join(changes, "job-c.json"), "{not json")
        self.save(account, "Realm A", "Testa-Shaman", "1.4.0")
        os.makedirs(self.p(*account, "Realm B"))
        os.makedirs(self.p(*account, "SavedVariables"))
        return self.p(la), self.p(*account)

    def save(self, account, realm, char, version):
        write(self.p(*account, realm, char, "SavedVariables", "Wayscribe.lua"), LUA % version)

    def run_collector(self, shell, la, account, chars=CHARS, text=None, merge=False):
        text = text or read_script()
        if account is not None:
            text = text.replace(ACCOUNT_PLACEHOLDER, "$WowAccount = '%s'" % account.replace("'", "''"))
            text = text.replace(sh.CHARACTERS_PLACEHOLDER, "$Characters = @(%s)" % ", ".join(f"'{c}'" for c in chars))
        write(self.p("collector.ps1"), text)
        return run_ps(shell, self.p("collector.ps1"), env={"LOCALAPPDATA": la}, merge=merge)

    def assert_clean(self, out):
        self.assertEqual(out.count(b"\n"), 1)
        self.assertEqual(hashlib.sha256(out).hexdigest(), BASE_CLEAN_SHA256, out)

    def assert_no_names(self, *outputs):
        for data in outputs:
            for bit in [self.tmp, "Testo", "Tokenhoof", "Realm", *pd.DENY_NAMES]:
                self.assertNotIn(os.fsencode(bit).lower(), data.lower())

    def test_clean_run_is_base_stdout(self):
        la, account = self.build()
        for shell in SHELLS:
            with self.subTest(shell=shell):
                code, out, err = self.run_collector(shell, la, account)
                self.assertEqual((code, err), (0, b""))
                self.assert_clean(out)
                doc = json.loads(out)
                self.assertEqual([f["job"] for f in doc["addonwell"]["files"]], ["job-a", "job-c"])
                self.assertEqual([s["addonVersion"] for s in doc["wayscribe"]["saves"]], ["1.4.0"])

    def test_denied_children_are_passed_over_and_reported_once(self):
        la, account = self.build()
        auth = self.p("la", "io.addonwell.desktop", "changes", "auth.json")
        write(auth, JOB)  # read, it would add a record
        if os.name != "nt" and os.geteuid() != 0:
            os.chmod(auth, 0)  # read, it would be an unreadable record
        self.save(TREE, "Config.wtf", "Testa-Shaman", "9.9.9")  # read, it would add a second save
        want = [("a path component equals auth.json", "file"), ("a path component equals config.wtf", "dir")]
        if can_symlink():  # a character folder that resolves outside the tree into a secret folder
            target = self.p("secret-saves", "Testo-Druid")
            write(os.path.join(target, "SavedVariables", "Wayscribe.lua"), LUA % "8.8.8")
            self.link(target, *TREE, "Realm B", "Testo-Druid")
            want.append(("a path component contains secret", "dir"))
        for shell in SHELLS:
            with self.subTest(shell=shell):
                code, out, err = self.run_collector(shell, la, account)
                self.assertEqual(code, 0, err)
                self.assert_clean(out)
                self.assertEqual(err.count(b"\n"), 1)
                self.assertEqual(json.loads(err), skipped(*want))
                self.assert_no_names(out, err)
                code, merged, _ = self.run_collector(shell, la, account, merge=True)
                self.assertEqual((code, merged), (0, out + err))  # the document, then the skipped line last

    def test_denied_character_outside_the_tree_is_reported_per_realm(self):
        la, account = self.build(account=("plain", "ACCT"))
        self.save(("plain", "ACCT"), "Realm A", "Tokenhoof-Shaman", "7.7.7")
        for shell in SHELLS:
            with self.subTest(shell=shell):
                code, out, err = self.run_collector(shell, la, account, chars=("Testa-Shaman", "Tokenhoof-Shaman"))
                self.assertEqual(code, 0, err)
                self.assert_clean(out)
                word = ("a path component contains token", "dir")
                self.assertEqual(json.loads(err), skipped(word, word))  # Realm A, Realm B

    def test_tree_account_named_like_a_token_now_passes(self):
        # The old substring check refused any 'token' in $WowAccount; the Python rule exempts the WTF\Account tree.
        la, account = self.build(account=("wow", "_forever_", "WTF", "Account", "TokenAcct"))
        for shell in SHELLS:
            with self.subTest(shell=shell):
                code, out, err = self.run_collector(shell, la, account)
                self.assertEqual((code, err), (0, b""))
                self.assert_clean(out)

    def test_denied_named_targets_exit_2_with_one_nameless_line(self):
        la, account = self.build()
        cases = [(la, self.p("wow", ".codex", "WTF", "Account", "ACCT")),
                 (la, self.p(*TREE, "Config.wtf")),
                 (self.p("tokens"), account)]
        os.makedirs(cases[0][1])
        os.makedirs(cases[1][1])
        shutil.copytree(la, self.p("tokens"))
        if can_symlink():  # an ancestor of the account folder links into a secret folder
            shutil.copytree(self.p("wow"), self.p("secret-wow"))
            cases.append((la, os.path.join(self.link(self.p("secret-wow"), "linked-wow"), *TREE[1:])))
        for shell in SHELLS:
            for i, (local, acct) in enumerate(cases):
                with self.subTest(shell=shell, case=i):
                    self.assertEqual(self.run_collector(shell, local, acct), (2, b"", REFUSED))

    def test_placeholders_still_refuse(self):
        for shell in SHELLS:
            with self.subTest(shell=shell):
                self.assertEqual(self.run_collector(shell, self.p("la"), None),
                                 (2, b"", b"source-health-collect: set $WowAccount and $Characters first\n"))


if __name__ == "__main__":
    if sys.argv[1:] == ["--write-deny-block"]:
        TEXT = sh.deny_block(read_script())
        with open(sh.PS1, "w", encoding="utf-8", newline="") as fh:
            fh.write(TEXT)
    else:
        unittest.main()
