"""KG-02a (D-015 churn guard core), KG-02b (state vs git, push gate), KG-02c (packet
completeness, legacy review names, restarts, input hardening) and KG-02d (amended D-015:
no count/time hard stop, Fable+Astra at 3 Request changes; recurrence detection is out
of this slice) tests for scripts/slice_guard.py. Temp git repos and slice folders only;
no network, never reads runs/ or another worktree.

Portable to Windows: fixture files are written with newline="\n" (the same bytes as on
POSIX), temp trees are removed with rmtree() (git writes .git/objects read-only, which
Windows cannot unlink), and each POSIX-only refusal condition has a Windows equivalent
that creates the same condition (make_fifo from tests/_symlinks, device_symlink,
hold_unreadable). Every test that creates a symlink is guarded by tests/_symlinks
(needs_symlinks / require_symlinks): skipped with the D-010 reason only where symlinks
cannot be created (an unprivileged Windows account)."""
import contextlib
import hashlib
import io
import json
import ntpath
import os
import posixpath
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

sys.path.insert(0, HERE)

import slice_guard as sg  # noqa: E402
from _symlinks import can_symlink, make_fifo, needs_symlinks, require_symlinks  # noqa: E402
from _tempfail import refuse_creating  # noqa: E402
from _winperm import deny_write  # noqa: E402

WINDOWS = os.name == "nt"
# Child Pythons print UTF-8 and the tests decode UTF-8, whatever the console code page is.
CHILD_ENV = dict(os.environ, PYTHONIOENCODING="utf-8")


def _writable_and_retry(func, path, exc):
    """shutil.rmtree error hook: git writes .git/objects files read-only, and Windows
    refuses to unlink a read-only file. Clear the read-only bit and retry once; anything
    else (or a second failure) is raised."""
    if isinstance(exc, tuple):  # onerror (Python 3.11) passes sys.exc_info()
        exc = exc[1]
    if func not in (os.unlink, os.remove, os.rmdir) or os.path.islink(path):
        raise exc
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE | (stat.S_IEXEC if os.path.isdir(path) else 0))
    func(path)


def rmtree(path):
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_writable_and_retry)
    else:
        shutil.rmtree(path, onerror=_writable_and_retry)


@contextlib.contextmanager
def without_os(*names):
    """Run with these os attributes deleted, as on a platform that lacks them (Windows
    has no O_NONBLOCK, O_CLOEXEC, mkfifo; CPython < 3.13 there has no fchmod)."""
    saved = {name: getattr(os, name) for name in names if hasattr(os, name)}
    for name in saved:
        delattr(os, name)
    try:
        yield
    finally:
        for name, value in saved.items():
            setattr(os, name, value)


def device_symlink(path):
    """POSIX: a symlink to the null character device /dev/null. Windows cannot make a
    symlink to a device (measured on the runner: a symlink to \\\\.\\NUL, \\\\?\\GLOBALROOT\\Device\\Null
    or \\??\\NUL is a reparse point that os.stat and open refuse, OSError 22 / WinError 4392),
    so there it is what that attempt really leaves: a present but unopenable symlink. The
    device itself is read in Portability.test_read_text_refuses_a_character_device."""
    os.symlink("\\\\.\\NUL" if WINDOWS else os.devnull, path)


def stat_fails(path):
    """True if os.stat (which follows links) cannot open what is at path."""
    try:
        os.stat(path)
    except OSError:
        return True
    return False


def hold_unreadable(test, path):
    """The file stays a regular file, but this process cannot open it for reading. POSIX:
    mode 000 (not as root). Windows, where chmod only sets the read-only flag: another
    handle holds it open with no sharing, so every open for reading is a sharing violation
    (PermissionError), as mode 000 is on POSIX. Closed by a cleanup before the tree goes."""
    if not WINDOWS:
        os.chmod(path, 0)
        return
    import _winapi
    generic_read, no_sharing, open_existing, normal = 0x80000000, 0, 3, 0x80
    handle = _winapi.CreateFile(path, generic_read, no_sharing, _winapi.NULL, open_existing, normal, _winapi.NULL)
    test.addCleanup(_winapi.CloseHandle, handle)

NOW = "2026-12-01T20:30:00-06:00"        # 30 min after the fixture's write start
WRITE_START = "write start 2026-12-01 20:00:00 CST HEAD=8c05afa\n"
OVERRIDE = {"approved_by": "the owner", "approved_at": "2026-12-01T20:10:00-06:00",
            "extra_reviews": 2, "extra_minutes": 30}
# A complete packet (KG-02c); {head} holds the Base SHA line(s).
PACKET = """# Packet T-1

{head}- Models: writer w effort high; reviewer r effort high

## Goal
Do the thing.

## Acceptance
1. It works.

## Files claimed
- a.txt

## Forbidden paths
Everything else.

## Invariant worksheet
| Invariant | How it could break | Check |
|---|---|---|
| it holds | it breaks | a test |

## Edge cases
- none

## Test commands
- `python3 -B -m unittest`
"""


class Fixture:
    """A temp git repo (base + one candidate commit) and a slice folder outside it, with a
    packet naming the base and a record whose candidate_sha follows HEAD."""

    def __init__(self, tmp):
        self.repo = os.path.join(tmp, "repo")
        self.dir = os.path.join(tmp, "slice")
        os.makedirs(self.repo)
        os.makedirs(self.dir)
        self.git("init", "-q", "-b", "main")
        self.base = self.commit("base")
        self.cand = self.commit("work")
        self.record = {"slice_id": "T-1", "base_sha": self.base, "candidate_sha": self.cand, "review_findings": []}
        self.save_record()
        self.write_packet(f"- Base SHA: {self.base} (= main)\n")
        self.write("invocations.txt", "preflight ok\n" + WRITE_START)

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        cmd = ["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
               "-c", "commit.gpgsign=false", *args]
        return subprocess.run(cmd, check=True, capture_output=True, text=True, encoding="utf-8",
                              env=env).stdout.strip()

    def commit(self, name):
        with open(os.path.join(self.repo, name + ".txt"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(name + "\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", name)
        head = self.git("rev-parse", "HEAD")
        if hasattr(self, "record"):  # the orchestrator records each new candidate
            self.record["candidate_sha"] = head
            self.save_record()
        return head

    def write(self, name, text):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    def write_packet(self, head):
        self.write("packet.md", PACKET.format(head=head))

    def write_fable_astra(self):
        self.write("troubleshoot-fable.md", "Fable report\n")
        self.write("troubleshoot-astra.md", "Astra report\n")

    def save_record(self):
        self.write("record.json", json.dumps(self.record))

    def review(self, n, verdict="Request changes", candidate=None, record=True, text=None):
        """Write review-<n>.txt and (by default) its matching record entry."""
        candidate = candidate or self.cand
        name = n if isinstance(n, str) else f"review-{n}.txt"
        self.write(name, text if text is not None else
                   f"reviewed: {self.base}..{candidate}\n\n- **High** finding\n\nVerdict: {verdict}\n")
        if record:
            self.record["review_findings"].append({"verbatim": name, "verdict": verdict, "candidate_sha": candidate})
            self.save_record()
        return name

    def run(self, phase="review", now=NOW, slice_dir=None, repo=None, command="check"):
        argv = [command, "--slice-dir", slice_dir or self.dir, "--repo", repo or self.repo,
                "--phase", phase, "--json"] + (["--now", now] if now else [])
        out = io.StringIO()
        with redirect_stdout(out):
            code = sg.main(argv)
        return code, json.loads(out.getvalue())


def codes(payload):
    return [r["code"] for r in payload["refusals"]]


def warn_codes(payload_or_state):
    state = payload_or_state["state"] if "state" in payload_or_state and "warnings" not in payload_or_state else payload_or_state
    return [w["code"] for w in state.get("warnings") or []]


class GuardTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="slice-guard-")
        self.addCleanup(rmtree, self.tmp)
        self.f = Fixture(self.tmp)

    def assertRefused(self, code_name, phase="review", exit_code=2, **kw):
        code, payload = self.f.run(phase=phase, **kw)
        self.assertIn(code_name, codes(payload))
        self.assertEqual(code, exit_code, payload["refusals"])
        return payload

    def assertOk(self, phase="review", **kw):
        code, payload = self.f.run(phase=phase, **kw)
        self.assertEqual((code, payload["verdict"], payload["refusals"]), (0, "ok", []))
        return payload["state"]

    def card_path(self):
        return os.path.join(self.f.dir, "hard-stop-card.json")


class GreenPath(GuardTestCase):
    def test_write_with_no_reviews_writes_guard_state_only(self):
        before = self.f.git("status", "--porcelain", "--untracked-files=all")
        st = self.assertOk(phase="write")
        self.assertEqual((st["request_changes"], st["elapsed_minutes"]), (0, 30.0))
        with open(os.path.join(self.f.dir, "guard-state.json"), encoding="utf-8") as fh:
            self.assertEqual(set(json.load(fh)), {"state", "refusals", "verdict"})
        self.assertFalse(os.path.exists(self.card_path()))
        self.assertEqual(self.f.git("status", "--porcelain", "--untracked-files=all"), before)
        self.assertEqual([n for n in os.listdir(self.f.dir) if n.startswith(".")], [])  # no temp files

    def test_review_fixup_cycle(self):
        self.f.review(1)
        self.assertOk(phase="fixup")
        self.f.cand = self.f.commit("fixup1")
        self.f.review(2, verdict="Approve")
        st = self.assertOk(phase="review")
        self.assertEqual((len(st["reviews"]), st["request_changes"]), (2, 1))
        self.assertEqual(st["reviews"][1]["candidate_sha"], self.f.cand)

    def test_verdict_spellings_short_shas_and_logs(self):
        self.f.review(1, text=f"reviewed: {self.f.base[:7]}..{self.f.cand[:9]}\n**Verdict:** Request changes\n",
                      record=False)
        self.f.review(2, text=f"reviewed: {self.f.base}..{self.f.cand}\nVerdict: Approve.\n", record=False)
        self.f.review(3, text=f"reviewed: {self.f.base}..{self.f.cand}\n> verdict: request CHANGES\n", record=False)
        self.f.write("review-4.log", "Verdict: Request changes\n")  # .log is ignored
        self.f.record["review_findings"] = [
            {"verbatim": f"review-{n}.txt", "verdict": v, "candidate_sha": self.f.cand}
            for n, v in ((1, "Request changes"), (2, "Approve"), (3, "request changes"))]
        self.f.save_record()
        st = self.assertOk()
        self.assertEqual([r["verdict"] for r in st["reviews"]], ["Request changes", "Approve", "Request changes"])
        self.assertEqual(st["request_changes"], 2)

    def test_re_review_of_the_same_candidate_counts_twice(self):
        for n in range(1, 5):
            self.f.review(n, verdict="Approve" if n < 4 else "Request changes")
        self.f.review(5)  # review-5 re-reviews review-4's candidate
        st = self.assertOk()
        self.assertEqual(st["request_changes"], 2)

    def test_invocations_missing_in_write_phase_is_unknown_not_a_stop(self):
        os.remove(os.path.join(self.f.dir, "invocations.txt"))
        st = self.assertOk(phase="write")
        self.assertIsNone(st["elapsed_minutes"])

    def test_first_write_start_counts(self):
        self.f.write("invocations.txt", WRITE_START + "write start 2026-12-01 18:00:00\n")
        self.assertEqual(self.assertOk()["elapsed_minutes"], 30.0)

    def test_cli_text_output_and_json_shape(self):
        script = os.path.join(ROOT, "scripts", "slice_guard.py")
        base = [sys.executable, "-B", script, "check", "--slice-dir", self.f.dir, "--repo", self.f.repo,
                "--phase", "write", "--now", NOW]
        proc = subprocess.run(base, capture_output=True, text=True, encoding="utf-8", env=CHILD_ENV)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("verdict ok (exit 0)", proc.stdout)
        proc = subprocess.run(base + ["--json"], capture_output=True, text=True, encoding="utf-8", env=CHILD_ENV)
        self.assertEqual(json.loads(proc.stdout)["verdict"], "ok")

    def test_bad_cli_arguments_exit_2(self):
        for argv in (["--phase", "land"], [], ["--phase", "write", "--now", "2026-12-01T20:00:00"],
                     ["--phase", "write", "--now", "yesterday"]):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                sg.main(["check", "--slice-dir", self.f.dir, "--repo", self.f.repo, *argv])
            self.assertEqual(caught.exception.code, 2)


class Reviews(GuardTestCase):
    def test_bad_names_and_duplicate_numbers(self):
        # Other misnamed files (`reveiw-4.txt`, `review_1.txt`) are KG-02b: MisnamedReviewFiles.
        for names in (["review-abc.txt"], ["review-1-extra.txt"], ["review-.txt"], ["review-1.txt", "review-01.txt"]):
            with self.subTest(names=names):
                self.setUp()
                for name in names:
                    self.f.review(name, verdict="Approve")
                self.assertRefused("REVIEW_UNPARSEABLE")

    def test_logs_and_other_names_are_ignored(self):
        for name in ("review-1.log", "review-1-sweep.log", "Review-2.LOG", "reviewer-prompt.md", "preview-1.txt"):
            self.f.write(name, "Verdict: Request changes\n")
        self.assertOk()

    def test_unbound_review_files(self):
        valid = f"reviewed: {self.f.base}..{self.f.cand}"
        bad = {
            "no reviewed line": "Verdict: Approve\n",
            "unknown sha": f"reviewed: {self.f.base}..{'0' * 40}\nVerdict: Approve\n",
            "not a range": f"reviewed: {self.f.cand}\nVerdict: Approve\n",
            "header not first": f"Summary\n{valid}\nVerdict: Approve\n",
            "two ranges": f"{valid}\nreviewed: {self.f.cand}..{self.f.base}\nVerdict: Approve\n",
            "duplicate identical header": f"{valid}\n{valid}\nVerdict: Approve\n",  # Astra 3.4
            "second header any case": f"{valid}\n  REVIEWED : later\nVerdict: Approve\n",
        }
        for first in (f"**Reviewed:** {self.f.base}..{self.f.cand}", f"reviewed {self.f.base}..{self.f.cand}",
                      f"Reviewed: {self.f.base}..{self.f.cand}", f"review: {self.f.base}..{self.f.cand}",
                      f"- {valid}", f"reviewed:  {self.f.base}..{self.f.cand}", f"Range {valid}"):
            bad[f"inexact first line {first!r}"] = first + "\nVerdict: Approve\n"
        for why, text in bad.items():
            with self.subTest(why):
                self.f.review(1, text=text, record=False)
                self.f.record["review_findings"] = [{"verdict": "Approve", "candidate_sha": self.f.cand}]
                self.f.save_record()
                self.assertRefused("REVIEW_UNPARSEABLE")

    def test_unreadable_review_file(self):
        os.mkdir(os.path.join(self.f.dir, "review-1.txt"))
        self.f.record["review_findings"] = [{"verdict": "Approve", "candidate_sha": self.f.cand}]
        self.f.save_record()
        payload = self.assertRefused("REVIEW_UNPARSEABLE")
        self.assertEqual(payload["state"]["request_changes"], 1)

    def test_no_readable_verdict_counts_as_request_changes(self):
        texts = ["no verdict here\n", "Verdict: Maybe\n", "Verdict: Approve\nVerdict: lgtm\n"]
        for n, tail in enumerate(texts, 1):
            self.f.review(n, text=f"reviewed: {self.f.base}..{self.f.cand}\n{tail}", record=False)
            self.f.record["review_findings"].append({"verdict": "Approve", "candidate_sha": self.f.cand})
        self.f.save_record()
        payload = self.assertRefused("REVIEW_UNPARSEABLE", phase="fixup", exit_code=3)
        self.assertIn("FABLE_ASTRA_REQUIRED", codes(payload))
        self.assertEqual(payload["state"]["file_request_changes"], 3)

    def test_near_miss_verdicts_are_no_verdict(self):
        """KG-02a review 1 F2: `App_rove` normalised to Approve. Inner characters must match."""
        for n, verdict in enumerate(("App_rove", "Request_changes", "Re*quest changes", "Appr**ove",
                                     "Approve..", "Request  changes", "Approved", "_Approve_ x"), 1):
            self.f.review(n, text=f"reviewed: {self.f.base}..{self.f.cand}\nVerdict: {verdict}\n", record=False)
            self.f.record["review_findings"].append({"verdict": "Request changes", "candidate_sha": self.f.cand})
        self.f.save_record()
        payload = self.assertRefused("REVIEW_UNPARSEABLE", phase="write", exit_code=3)
        self.assertIn("FABLE_ASTRA_REQUIRED", codes(payload))
        self.assertEqual(payload["state"]["file_request_changes"], 8)
        self.assertEqual(codes(payload).count("REVIEW_UNPARSEABLE"), 8)
        self.assertIn("CHURN_REVIEWS", warn_codes(payload))

    def test_emphasis_around_verdicts_is_tolerated(self):
        footers = ("**Verdict:** **Approve**", "**Verdict:** _Request changes_.", "**Verdict:** **Approve.**",
                   "  **Verdict:** __approve__  ", "**Verdict**: Approve", "**Verdict: Request changes.**",
                   "**Verdict: Approve**.", "> _Verdict_: Approve", "__VERDICT: REQUEST CHANGES__")
        for n, footer in enumerate(footers, 1):
            self.f.review(n, text=f"reviewed: {self.f.base}..{self.f.cand}\n{footer}\n", record=False)
            verdict = "Request changes" if "request" in footer.lower() else "**Approve.**"
            self.f.record["review_findings"].append({"verbatim": f"review-{n}.txt", "verdict": verdict,
                                                     "candidate_sha": self.f.cand})
        self.f.save_record()
        st = self.assertOk()
        self.assertEqual([r["verdict"] for r in st["reviews"]],
                         ["Request changes" if "request" in f.lower() else "Approve" for f in footers])

    def test_unbalanced_or_extra_footer_marks_are_no_verdict(self):
        for n, footer in enumerate(("**Verdict:** Approve**", "**Verdict: Approve", "_Verdict:_ _Approve",
                                    "**Verdict:** **Approve.**.", "> > Verdict: Approve", "Verdict:Approve",
                                    "Verdict:  Approve", "# Verdict: Approve", "- Verdict: Approve"), 1):
            self.f.review(n, text=f"reviewed: {self.f.base}..{self.f.cand}\n{footer}\n", record=False)
            self.f.record["review_findings"].append({"verdict": "Approve", "candidate_sha": self.f.cand})
        self.f.save_record()
        payload = self.assertRefused("REVIEW_UNPARSEABLE", phase="write", exit_code=3)
        self.assertIn("FABLE_ASTRA_REQUIRED", codes(payload))
        self.assertEqual(payload["state"]["file_request_changes"], 9)
        self.assertIn("CHURN_REVIEWS", warn_codes(payload))

    def test_near_miss_last_verdict_line_is_no_verdict(self):
        for near in ("Verdict - Request changes", "**Verdict** Request changes", "Final verdict: Request changes",
                     "Verdict Request changes", "VERDICTS: Request changes"):
            with self.subTest(near=near):
                self.f.review(1, text=f"reviewed: {self.f.base}..{self.f.cand}\nVerdict: Approve\n{near}\n",
                              record=False)
                self.f.record["review_findings"] = [{"verdict": "Approve", "candidate_sha": self.f.cand}]
                self.f.save_record()
                payload = self.assertRefused("REVIEW_UNPARSEABLE")
                self.assertEqual(payload["state"]["request_changes"], 1)

    def test_body_prose_is_not_interpreted(self):
        """Findings may quote verdicts and headers; only the first and last lines are read."""
        self.f.review(1, verdict="Approve", text=f"reviewed: {self.f.base}..{self.f.cand}\n"
                      "- Reviewed the supplied diff; the verdict parser is fine.\n"
                      "- It ignored `Review verdict: Request changes` before; **Reviewed:** a..b is prose.\n"
                      "Review verdict: Request changes\nVerdict - Request changes\n\nVerdict: Approve\n")
        self.assertOk()

    def test_verdict_must_be_the_only_and_last_line(self):
        """KG-02a review 3 F2: `Review verdict: Request changes` after `Verdict: Approve` kept the Approve."""
        base = f"reviewed: {self.f.base}..{self.f.cand}\n"
        for tail in ("Verdict: Approve\nReview verdict: Request changes\n",
                     "Verdict: Approve\n\nVerdict: Request changes\n",
                     "Verdict: Approve\nVerdict: Approve\n",
                     "Verdict: Approve\nThanks for the quick fix.\n"):
            with self.subTest(tail=tail):
                self.f.review(1, text=base + tail, record=False)
                self.f.record["review_findings"] = [{"verbatim": "review-1.txt", "verdict": "Approve",
                                                     "candidate_sha": self.f.cand}]
                self.f.save_record()
                payload = self.assertRefused("REVIEW_UNPARSEABLE")
                self.assertEqual(payload["state"]["request_changes"], 1)


class Record(GuardTestCase):
    def test_unreadable_record(self):
        for text in (None, "{", '{"review_findings": [NaN]}', '{"a": Infinity}',
                     '{"review_findings": [], "review_findings": []}', "[]", "null", b"{\xff}"):
            with self.subTest(text=text):
                path = os.path.join(self.f.dir, "record.json")
                if text is None:
                    os.remove(path)
                else:
                    with open(path, "wb") as fh:
                        fh.write(text if isinstance(text, bytes) else text.encode())
                self.assertRefused("RECORD_UNREADABLE")

    def test_null_entry_is_refused_not_skipped(self):
        """KG-02 review 5: one Approve file + review_findings [null] passed."""
        self.f.review(1, verdict="Approve", record=False)
        self.f.record["review_findings"] = [None]
        self.f.save_record()
        payload = self.assertRefused("RECORD_REVIEW_MISMATCH", phase="fixup")
        self.assertIn("review_findings[0] must be an object, not null", payload["refusals"][0]["detail"])

    def test_malformed_entries_are_refused(self):
        cand = self.f.cand
        good = {"verbatim": "review-1.txt", "verdict": "Approve", "candidate_sha": cand}
        entries = [
            None, 1, "Approve", [], {},
            {"verdict": None, "candidate_sha": cand}, {"verdict": 1, "candidate_sha": cand},
            {"verdict": "Maybe", "candidate_sha": cand}, {"verdict": "Approve"},
            {"verdict": "App_rove", "candidate_sha": cand}, {"verdict": "Request_changes", "candidate_sha": cand},
            {"verdict": "Re*quest changes", "candidate_sha": cand}, dict(good, verdict="App_rove"),
            {"verdict": "Approve", "candidate_sha": None}, {"verdict": "Approve", "candidate_sha": 123},
            {"verdict": "Approve", "candidate_sha": "not-a-sha"},
            {"verdict": "Approve", "candidate_sha": "0000000"}, {"verdict": "Approve", "candidate_sha": "0" * 40},
            {"verdict": " Approve", "candidate_sha": cand}, {"verdict": "**Approve", "candidate_sha": cand},
            {"verdict": "Approve..", "candidate_sha": cand}, {"verdict": "approve\n", "candidate_sha": cand},
            dict(good, verbatim=None), dict(good, verbatim=1), dict(good, verbatim="review-9.txt"),
            dict(good, verdict="Request changes"), dict(good, candidate_sha=self.f.base),
        ]
        self.f.review(1, verdict="Approve", record=False)
        for entry in entries:
            with self.subTest(entry=entry):
                self.f.record["review_findings"] = [entry]
                self.f.save_record()
                self.assertRefused("RECORD_REVIEW_MISMATCH", phase="write")

    def test_review_findings_must_be_a_list(self):
        for value in (None, {}, "[]", 0):
            with self.subTest(value=value):
                self.f.record["review_findings"] = value
                self.f.save_record()
                self.assertRefused("RECORD_REVIEW_MISMATCH", phase="write")
        del self.f.record["review_findings"]
        self.f.save_record()
        self.assertRefused("RECORD_REVIEW_MISMATCH", phase="write")

    def test_count_mismatch_and_double_binding(self):
        self.f.review(1, verdict="Approve", record=False)
        self.assertRefused("RECORD_REVIEW_MISMATCH")  # 0 entries, 1 file
        self.f.review(2, verdict="Approve")
        self.f.record["review_findings"].append(self.f.record["review_findings"][0])  # review-2 bound twice
        self.f.save_record()
        payload = self.assertRefused("RECORD_REVIEW_MISMATCH")
        self.assertIn("already bound", payload["refusals"][0]["detail"])

    def test_overwritten_review_file_cannot_lower_the_count(self):
        for n in range(1, 6):
            self.f.review(n)
        self.f.review(5, verdict="Approve", record=False)  # rewrite the file only
        payload = self.assertRefused("RECORD_REVIEW_MISMATCH")
        self.assertNotIn("HARD_STOP", codes(payload))
        st = payload["state"]
        self.assertEqual((st["file_request_changes"], st["record_request_changes"], st["request_changes"]), (4, 5, 5))
        self.assertIn("CHURN_REVIEWS", warn_codes(payload))

    def test_unresolvable_candidate_without_verbatim(self):
        """Fable 3.4: a hex candidate_sha that names no commit was accepted."""
        self.f.review(1, verdict="Approve", record=False)
        self.f.record["review_findings"] = [{"verdict": "Approve", "candidate_sha": "0000000"}]
        self.f.save_record()
        payload = self.assertRefused("RECORD_REVIEW_MISMATCH", phase="write")
        self.assertIn("'0000000'", payload["refusals"][0]["detail"])

    def test_malformed_entry_request_changes_still_count(self):
        """Astra 3.3: a Request changes entry with a null candidate was not counted."""
        for n in range(1, 6):
            self.f.review(n, verdict="Approve", record=False)
            self.f.record["review_findings"].append({"verdict": "Request changes",
                                                     "candidate_sha": self.f.cand if n < 5 else None})
        self.f.save_record()
        self.f.write("diagnosis.md", "why\n")
        payload = self.assertRefused("RECORD_REVIEW_MISMATCH")
        self.assertNotIn("HARD_STOP", codes(payload))
        self.assertEqual(payload["state"]["record_request_changes"], 5)
        self.assertIn("CHURN_REVIEWS", warn_codes(payload))

    def test_record_entries_without_verbatim_still_count(self):
        for n in range(1, 4):
            self.f.review(n, verdict="Approve", record=False)
            self.f.record["review_findings"].append({"verdict": "Request changes", "candidate_sha": self.f.cand[:7]})
        self.f.save_record()
        payload = self.assertRefused("FABLE_ASTRA_REQUIRED", phase="write", exit_code=3)
        self.assertEqual(payload["state"]["request_changes"], 3)


class Time(GuardTestCase):
    def test_malformed_write_start_lines(self):
        for line in ("write start garbage", "write start 2026-12-01 20:00:00 pst", "write start 2026-12-01 20:00:00 UTC",
                     "write start 2026-13-01 20:00:00", "Write Start 2026-12-01 20:00:00",
                     "write start 2026-12-01 20:00:00 CST HEAD=xyz", "write start 2026-12-01 20:00:00 extra",
                     "write  start 2026-12-01 20:00:00", "write start 2026-12-01T20:00:00",
                     "write start 2026-12-01 20:00:00 cst", "write start 2026-12-01 20:00:00 CST head=8c05afa",
                     "write start 2026-12-01 20:00:00 CST HEAD:8c05afa", "write start 2026-12-01 20:00:00 CDT CST"):
            for phase in ("write", "review"):
                with self.subTest(line=line, phase=phase):
                    self.f.write("invocations.txt", WRITE_START + line + "\n")
                    self.assertRefused("INVOCATIONS_UNPARSEABLE", phase=phase)

    def test_unknown_lines_are_refused_not_ignored(self):
        """KG-02a reviews 1 and 3: `write-start ...` and `writing start ...` were ignored, so the
        90-minute clock vanished. Every line must fit a whitelisted grammar."""
        for line in ("write-start 2026-12-01 18:00:00", "write_start 2026-12-01 18:00:00",
                     "writestart 2026-12-01 18:00:00", "Write  Start 2026-12-01 18:00:00",
                     "WRITE START 2026-12-01 18:00:00", "- write start 2026-12-01 18:00:00",
                     "writer start 2026-12-01 18:00:00", "write: start 2026-12-01 18:00:00",
                     "writing start 2026-12-01 18:00:00", "wrte start 2026-12-01 18:00:00",
                     "1. write start 2026-12-01 18:00:00", " write start 2026-12-01 18:00:00",
                     "writer pass1 begin", "Fix-up 2 start", "fixup1 exit=0", "review 1 verdict: Request changes",
                     "#no space note", "preflight", "fixup1 start 2026-12-01 18:00:00 CST (unclosed",
                     "write exit=0 24:00:00", "write committed bf3df82 20:00"):
            for phase in sg.PHASES:
                with self.subTest(line=line, phase=phase):
                    self.f.write("invocations.txt", "preflight ok\n" + line + "\n")
                    payload = self.assertRefused("INVOCATIONS_UNPARSEABLE", phase=phase)
                    self.assertIn(repr(line), payload["refusals"][0]["detail"])

    def test_other_write_lines_are_not_write_starts(self):
        self.f.write("invocations.txt", WRITE_START + "write exit=0 20:20:00 HEAD=bf3df82\n"
                     "fixup1 start 2026-12-01 18:00:00 CST\n# write start 2026-12-01 18:00:00\n")
        self.assertEqual(self.assertOk()["elapsed_minutes"], 30.0)

    def test_every_whitelisted_line_form_is_accepted(self):
        lines = ["preflight ok", "preflight 2026-12-01 19:59:00 CST packet ok", "# orchestrator note (any text)",
                 WRITE_START.strip(), "write exit=0 20:10:00 HEAD=bf3df82", "write committed bf3df82 20:10:05",
                 "write committed bf3df82", "review 1 bf3df82 start 2026-12-01 20:11:00 CST",
                 "review 1 exit=0 20:13:00 (wrapper interrupted; files copied by orchestrator)",
                 "fixup1 start 2026-12-01 20:14:00 CST HEAD=bf3df82 (resumed)", "fixup1 exit=130 20:15:00 (killed)",
                 "fixup12 committed 824de24 20:16:00 (by hand)", "review 2 824de24 start 2026-12-01 20:17:00 (no zone)",
                 "", "   "]
        self.f.write("invocations.txt", "\n".join(lines) + "\n")
        self.f.review(1, verdict="Approve")  # so the push phase is green too (KG-02b)
        self.f.record["tested_sha"] = self.f.cand
        self.f.save_record()
        for phase in sg.PHASES:
            with self.subTest(phase=phase):
                self.assertEqual(self.assertOk(phase=phase)["elapsed_minutes"], 30.0)

    def test_zone_label_must_match_the_instant(self):
        """Fable 3.2: `CDT` in December was read as CST, under-counting elapsed by 60 minutes."""
        for line in ("write start 2026-12-01 20:00:00 CDT", "write start 2026-07-01 20:00:00 CST",
                     "write start 2026-03-08 02:30:00", "write start 2026-03-08 02:30:00 CST",
                     "write start 2026-02-30 20:00:00",
                     "review 1 bf3df82 start 2026-12-01 20:10:00 CDT", "preflight 2026-12-01 19:00:00 CDT ok"):
            with self.subTest(line=line):
                self.f.write("invocations.txt", WRITE_START + line + "\n")
                payload = self.assertRefused("INVOCATIONS_UNPARSEABLE", phase="write")
                self.assertIn("line 2", payload["refusals"][0]["detail"])

    def test_fall_back_hour_label_picks_the_pass(self):
        # 01:30 occurs twice on 2026-11-01: CDT (06:30Z) then CST (07:30Z). Unlabelled is the earlier.
        for label, minutes in ((" CDT", 90.0), (" CST", 30.0), ("", 90.0)):
            with self.subTest(label=label):
                self.f.write("invocations.txt", f"write start 2026-11-01 01:30:00{label}\n")
                code, payload = self.f.run(now="2026-11-01T02:00:00-06:00")
                self.assertEqual((code, payload["state"]["elapsed_minutes"]), (0, minutes))
                self.assertEqual("CHURN_TIME" in warn_codes(payload), minutes >= 90)

    def test_bad_line_does_not_hide_the_churn_clock(self):
        """Astra 3.2: a valid start 90 minutes ago plus a garbage line still reports elapsed."""
        self.f.write("invocations.txt", WRITE_START + "write start garbage\n")
        for phase in sg.PHASES:
            with self.subTest(phase=phase):
                payload = self.assertRefused("INVOCATIONS_UNPARSEABLE", phase=phase,
                                             now="2026-12-01T21:30:00-06:00")
                self.assertNotIn("HARD_STOP", codes(payload))
                self.assertEqual(payload["state"]["elapsed_minutes"], 90.0)
                self.assertIn("CHURN_TIME", warn_codes(payload))

    def test_write_phase_after_a_review_needs_a_write_start(self):
        for logged in ("review 1 bf3df82 start 2026-12-01 20:30:00 CST", "fixup1 start 2026-12-01 20:30:00 CST",
                       "review 1 exit=0 20:32:00", "fixup2 committed 824de24 20:40:00 (note)",
                       "write exit=0 23:35:56 HEAD=bf3df82", "write committed bf3df82", "fixup1 exit=0 20:40:00"):
            with self.subTest(logged=logged):
                self.f.write("invocations.txt", f"preflight ok\n{logged}\n")
                payload = self.assertRefused("WRITE_START_MISSING", phase="write")
                self.assertIn("a write already ran", payload["refusals"][0]["detail"])

    def test_write_exit_alone_needs_a_write_start(self):
        """KG-02a review 2 F1: `write exit=0` alone ran the write phase with no clock."""
        self.f.write("invocations.txt", "write exit=0 23:35:56 HEAD=bf3df82\n")
        self.assertRefused("WRITE_START_MISSING", phase="write")

    def test_review_file_without_invocations_in_write_phase(self):
        """Astra 3.1 / Fable 3.1: a review file proves work began, so write needs a clock."""
        os.remove(os.path.join(self.f.dir, "invocations.txt"))
        self.f.review(1, verdict="Approve")
        payload = self.assertRefused("WRITE_START_MISSING", phase="write")
        self.assertIn("a write already ran", payload["refusals"][0]["detail"])

    def test_accepted_write_start_forms(self):
        for line in ("write start 2026-12-01 20:00:00", "write start 2026-12-01 20:00:00 CST",
                     "write start 2026-12-01 20:00:00 HEAD=8c05afab59753eb220de8a7cea57ebcd3182f072"):
            with self.subTest(line=line):
                self.f.write("invocations.txt", line + "\n")
                self.assertEqual(self.assertOk()["elapsed_minutes"], 30.0)

    @needs_symlinks
    def test_unreadable_invocations(self):
        path = os.path.join(self.f.dir, "invocations.txt")
        os.remove(path)
        os.symlink(os.path.join(self.tmp, "nowhere"), path)  # dangling: not "absent"
        self.assertRefused("INVOCATIONS_UNPARSEABLE", phase="write")

    def test_write_start_after_now(self):
        self.assertRefused("INVOCATIONS_UNPARSEABLE", now="2026-12-01T19:59:00-06:00")

    def test_write_start_missing_after_write(self):
        for text in (None, "preflight ok\n"):
            for phase in ("review", "fixup"):
                with self.subTest(text=text, phase=phase):
                    path = os.path.join(self.f.dir, "invocations.txt")
                    if text is None:
                        with contextlib.suppress(FileNotFoundError):
                            os.remove(path)
                    else:
                        self.f.write("invocations.txt", text)
                    self.assertRefused("WRITE_START_MISSING", phase=phase)

    def test_elapsed_is_real_time_across_dst(self):
        # 00:30 CDT -> 01:30 CST on fall-back day is 120 real minutes, 60 on the wall clock.
        self.f.write("invocations.txt", "write start 2026-11-01 00:30:00 CDT\n")
        st = self.assertOk(now="2026-11-01T01:30:00-06:00")
        self.assertEqual(st["elapsed_minutes"], 120.0)
        self.assertIn("CHURN_TIME", warn_codes(st))


class D015(GuardTestCase):
    def test_fable_astra_at_three_request_changes(self):
        for n in range(1, 4):
            self.f.review(n)
        for phase in ("write", "fixup"):
            self.assertRefused("FABLE_ASTRA_REQUIRED", phase=phase, exit_code=3)
        self.assertOk(phase="review")  # Fable+Astra is not a review-phase gate
        self.f.write("troubleshoot-fable.md", "  \n")  # empty does not count
        self.f.write("troubleshoot-astra.md", "Astra report\n")
        self.assertRefused("FABLE_ASTRA_REQUIRED", phase="fixup", exit_code=3)
        self.f.write("troubleshoot-fable.md", "Fable report\n")
        self.assertOk(phase="fixup")
        os.remove(os.path.join(self.f.dir, "troubleshoot-fable.md"))
        self.f.write("diagnosis.md", "Root cause: ...\n")
        self.assertRefused("FABLE_ASTRA_REQUIRED", phase="fixup", exit_code=3)

    def test_five_request_changes_is_a_warning_not_a_hard_stop(self):
        for n in range(1, 6):
            self.f.review(n)
        self.f.write_fable_astra()
        for phase in sg.PHASES:
            with self.subTest(phase=phase):
                if phase == "push":
                    self.f.review(6, verdict="Approve")
                    self.f.record.update(tested_sha=self.f.cand, reviewed_sha=self.f.cand)
                    self.f.save_record()
                st = self.assertOk(phase=phase)
                self.assertIn("CHURN_REVIEWS", warn_codes(st))
                self.assertEqual(st["request_changes"], 5)
                self.assertFalse(os.path.exists(self.card_path()))

    def test_ninety_minutes_is_a_warning_not_a_hard_stop(self):
        st = self.assertOk(phase="write", now="2026-12-01T21:29:59-06:00")
        self.assertNotIn("CHURN_TIME", warn_codes(st))
        self.assertLess(st["elapsed_minutes"], 90)
        self.assertNotEqual(st["elapsed_minutes"], 90.0)
        st = self.assertOk(phase="write", now="2026-12-01T21:29:59.999400-06:00")
        self.assertNotIn("CHURN_TIME", warn_codes(st))
        self.assertLess(st["elapsed_minutes"], 90)
        self.assertNotEqual(st["elapsed_minutes"], 90.0)
        st = self.assertOk(phase="write", now="2026-12-01T21:30:00-06:00")
        self.assertEqual(st["elapsed_minutes"], 90.0)
        self.assertIn("CHURN_TIME", warn_codes(st))
        self.assertFalse(os.path.exists(self.card_path()))

    def test_process_gate_collects_other_refusals(self):
        for n in range(1, 6):
            self.f.review(n)
        self.f.record["review_findings"].append(None)
        self.f.save_record()
        payload = self.assertRefused("FABLE_ASTRA_REQUIRED", phase="fixup", exit_code=3)
        self.assertIn("RECORD_REVIEW_MISMATCH", codes(payload))
        self.assertNotIn("HARD_STOP", codes(payload))
        self.assertNotIn("DIAGNOSE_REQUIRED", codes(payload))
        self.assertIn("CHURN_REVIEWS", warn_codes(payload))


class Override(GuardTestCase):
    def test_approved_override_does_not_raise_warning_thresholds(self):
        for n in range(1, 6):
            self.f.review(n)
        self.f.write_fable_astra()
        self.f.record["churn_override"] = OVERRIDE
        self.f.save_record()
        st = self.assertOk(phase="fixup", now="2026-12-01T21:59:00-06:00")  # 119 min
        self.assertEqual((st["request_changes_limit"], st["minutes_limit"]), (5, 90))
        self.assertIn("approved by the owner", st["override"])
        self.assertIn("no cap to raise", st["override"])
        self.assertIn("CHURN_TIME", warn_codes(st))
        self.assertIn("CHURN_REVIEWS", warn_codes(st))
        st = self.assertOk(phase="fixup", now="2026-12-01T22:00:00-06:00")
        self.assertIn("CHURN_TIME", warn_codes(st))
        self.f.review(6)
        self.f.review(7)
        st = self.assertOk(phase="fixup")
        self.assertEqual(st["request_changes"], 7)
        self.assertIn("CHURN_REVIEWS", warn_codes(st))
        self.assertFalse(os.path.exists(self.card_path()))

    def test_override_without_approved_by_is_ignored_and_reported(self):
        for n in range(1, 6):
            self.f.review(n)
        self.f.record["churn_override"] = {k: v for k, v in OVERRIDE.items() if k != "approved_by"}
        self.f.save_record()
        st = self.assertOk()
        self.assertIn("ignored", st["override"])
        self.assertIn("CHURN_REVIEWS", warn_codes(st))
        self.assertFalse(os.path.exists(self.card_path()))

    def test_malformed_override(self):
        bad = [None, [], "yes", 1,
               dict(OVERRIDE, approved_by=True), dict(OVERRIDE, approved_by=1), dict(OVERRIDE, approved_by=None),
               dict(OVERRIDE, approved_by="  "), dict(OVERRIDE, approved_at="2026-12-01T20:10:00"),
               dict(OVERRIDE, approved_at=None), dict(OVERRIDE, approved_at="today"),
               dict(OVERRIDE, extra_reviews=-1), dict(OVERRIDE, extra_reviews=True),
               dict(OVERRIDE, extra_minutes=1.5), dict(OVERRIDE, extra_minutes="30"),
               {k: v for k, v in OVERRIDE.items() if k != "extra_minutes"}]
        for value in bad:
            with self.subTest(value=value):
                self.f.record["churn_override"] = value
                self.f.save_record()
                payload = self.assertRefused("OVERRIDE_INVALID", phase="write")
                self.assertEqual(payload["state"]["minutes_limit"], 90)


class Outputs(GuardTestCase):
    def test_slice_dir_in_repo_writes_nothing(self):
        for inside in ("slices/T-1", ".git/slices/T-1"):
            with self.subTest(inside=inside):
                slice_dir = os.path.join(self.f.repo, inside)
                shutil.copytree(self.f.dir, slice_dir)
                before = sorted(os.listdir(slice_dir))
                code, payload = self.f.run(slice_dir=slice_dir)
                self.assertIn("SLICE_DIR_IN_REPO", codes(payload))
                self.assertEqual(code, 2)
                self.assertEqual(sorted(os.listdir(slice_dir)), before)

    def test_slice_dir_in_repo_with_churn_warnings_still_writes_nothing(self):
        for n in range(1, 6):
            self.f.review(n)
        slice_dir = os.path.join(self.f.repo, "slices", "T-1")
        shutil.copytree(self.f.dir, slice_dir)
        code, payload = self.f.run(slice_dir=slice_dir)
        self.assertEqual(code, 2)
        self.assertIn("SLICE_DIR_IN_REPO", codes(payload))
        self.assertIn("CHURN_REVIEWS", warn_codes(payload))
        self.assertFalse(os.path.exists(os.path.join(slice_dir, "guard-state.json")))
        self.assertFalse(os.path.exists(os.path.join(slice_dir, "hard-stop-card.json")))

    @needs_symlinks
    def test_output_link_is_replaced_not_written_through(self):
        target = os.path.join(self.f.repo, "base.txt")
        os.symlink(target, os.path.join(self.f.dir, "guard-state.json"))
        os.link(target, os.path.join(self.f.dir, "hard-stop-card.json"))
        self.f.write("invocations.txt", "write start 2026-12-01 18:00:00\n")  # 150 min: warning only
        st = self.assertOk(phase="write")
        self.assertIn("CHURN_TIME", warn_codes(st))
        with open(target, encoding="utf-8", newline="") as fh:
            self.assertEqual(fh.read(), "base\n")
        self.assertFalse(os.path.islink(os.path.join(self.f.dir, "guard-state.json")))
        with open(os.path.join(self.f.dir, "hard-stop-card.json"), encoding="utf-8", newline="") as fh:
            self.assertEqual(fh.read(), "base\n")
        self.assertEqual(self.f.git("status", "--porcelain", "--untracked-files=all"), "")

    def test_repo_unreadable_writes_nothing(self):
        not_repo = os.path.join(self.tmp, "not-a-repo")
        os.makedirs(not_repo)
        code, payload = self.f.run(repo=not_repo)
        self.assertEqual((code, codes(payload)), (2, ["REPO_UNREADABLE"]))
        self.assertFalse(os.path.exists(os.path.join(self.f.dir, "guard-state.json")))


class GuardStateUnwritable(GuardTestCase):
    """`check` cannot write guard-state.json (temp file refused or no name left, os.replace or a
    write failing, the slice dir unwritable or missing): GUARD_STATE_UNWRITABLE, exit 2, the
    payload still printed with that refusal (never a silent green), no partial guard-state.json,
    no temp file left (or named in the refusal if it cannot be removed), never a traceback.
    `state` writes nothing and is never refused for it. A state the guard could not record is
    exit 2 even when a process gate (exit 3) is also due.

    The refusal names paths as the guard resolves them (os.path.realpath of the slice dir), so
    the expected strings are built from the realpath of the fixture dir, not its spelling as
    created: on Windows the temp dir may be created through its 8.3 short name
    (C:\\Users\\RUNNER~1\\...) that realpath expands (run 47221636948).
    GuardStateUnwritableThroughAlias runs every test with that difference on any platform."""

    def setUp(self):
        super().setUp()
        self.state_path = os.path.join(self.f.dir, "guard-state.json")
        self.real_state_path = os.path.join(os.path.realpath(self.f.dir), "guard-state.json")
        self.before = sorted(os.listdir(self.f.dir))

    def refused(self, phase="write", **kw):
        code, payload = self.f.run(phase=phase, **kw)
        self.assertEqual(codes(payload), ["GUARD_STATE_UNWRITABLE"], payload["refusals"])
        self.assertEqual((code, payload["verdict"]), (2, "refused"))
        self.assertFalse(os.path.lexists(self.state_path))
        self.assertEqual(sorted(os.listdir(self.f.dir)), self.before)
        return payload["refusals"][0]["detail"]

    def test_temp_file_refused(self):
        patcher, attempts = refuse_creating(sg, lambda: PermissionError(13, "Permission denied"))
        with patcher:
            detail = self.refused()
        self.assertIn(self.real_state_path, detail)
        # Windows retries a PermissionError in an existing directory os.access calls writable
        self.assertIn("no usable temporary file name after 16 attempts" if WINDOWS else "Permission denied", detail)
        self.assertLessEqual(len(attempts), sg.TEMP_NAME_ATTEMPTS)

    def test_no_temp_name_left_is_bounded(self):
        patcher, attempts = refuse_creating(sg, lambda: FileExistsError(17, "File exists"))
        with patcher:
            detail = self.refused()
        self.assertIn("no usable temporary file name after 16 attempts", detail)
        self.assertEqual(len(attempts), 16)

    def test_replace_fails(self):
        with mock.patch.object(sg.os, "replace", side_effect=OSError(5, "Input/output error")):
            detail = self.refused()
        self.assertIn("Input/output error", detail)

    def test_disk_full_while_writing(self):
        with mock.patch.object(sg.json, "dump", side_effect=OSError(28, "No space left on device")):
            detail = self.refused()
        self.assertIn("No space left on device", detail)

    def test_previous_guard_state_is_left_as_it_was(self):
        self.f.write("guard-state.json", "previous\n")
        self.before = sorted(os.listdir(self.f.dir))
        with mock.patch.object(sg.os, "replace", side_effect=OSError(5, "Input/output error")):
            code, payload = self.f.run(phase="write")
        self.assertEqual((code, codes(payload)), (2, ["GUARD_STATE_UNWRITABLE"]))
        with open(self.state_path, encoding="utf-8", newline="") as fh:
            self.assertEqual(fh.read(), "previous\n")
        self.assertEqual(sorted(os.listdir(self.f.dir)), self.before)

    def test_temp_file_that_cannot_be_removed_is_named(self):
        with mock.patch.object(sg.os, "replace", side_effect=OSError(5, "Input/output error")), \
                mock.patch.object(sg.os, "unlink", side_effect=OSError(5, "Input/output error")):
            code, payload = self.f.run(phase="write")
        self.assertEqual((code, codes(payload)), (2, ["GUARD_STATE_UNWRITABLE"]))
        left = sorted(set(os.listdir(self.f.dir)) - set(self.before))
        self.assertEqual(len(left), 1)
        self.assertIn(os.path.join(os.path.realpath(self.f.dir), left[0]), payload["refusals"][0]["detail"])
        self.assertFalse(os.path.lexists(self.state_path))

    def test_refusals_already_there_are_kept(self):
        os.remove(os.path.join(self.f.dir, "packet.md"))
        self.before = sorted(os.listdir(self.f.dir))
        patcher, _ = refuse_creating(sg, lambda: PermissionError(13, "Permission denied"))
        with patcher:
            code, payload = self.f.run(phase="write")
        self.assertEqual(code, 2)
        self.assertIn("NO_PACKET", codes(payload))
        self.assertEqual(codes(payload)[-1], "GUARD_STATE_UNWRITABLE")
        self.assertEqual(sorted(os.listdir(self.f.dir)), self.before)

    def three_request_changes(self):
        """3 Request changes and no Fable/Astra evidence: FABLE_ASTRA_REQUIRED (exit 3) in
        write and fixup."""
        for n in range(1, 4):
            self.f.review(n)
        self.before = sorted(os.listdir(self.f.dir))

    def test_process_gate_with_a_writable_slice_dir_is_still_exit_3(self):
        self.three_request_changes()
        for phase in ("write", "fixup"):
            with self.subTest(phase=phase):
                code, payload = self.f.run(phase=phase)
                self.assertEqual((code, payload["verdict"], codes(payload)),
                                 (3, "fable_astra_required", ["FABLE_ASTRA_REQUIRED"]))
                self.assertTrue(os.path.isfile(self.state_path))
                os.remove(self.state_path)

    def test_unwritable_with_a_process_gate_due_is_exit_2(self):
        """Review 1 finding: the process gate must not hide that nothing was recorded."""
        self.three_request_changes()
        patcher, _ = refuse_creating(sg, lambda: PermissionError(13, "Permission denied"))
        for phase in ("write", "fixup"):
            with self.subTest(phase=phase):
                with patcher:
                    code, payload = self.f.run(phase=phase)
                self.assertEqual((code, payload["verdict"]), (2, "refused"), payload["refusals"])
                self.assertEqual(codes(payload), ["FABLE_ASTRA_REQUIRED", "GUARD_STATE_UNWRITABLE"])
                self.assertFalse(os.path.lexists(self.state_path))
                self.assertEqual(sorted(os.listdir(self.f.dir)), self.before)
                out = io.StringIO()
                with patcher, redirect_stdout(out):
                    code = sg.main(["check", "--slice-dir", self.f.dir, "--repo", self.f.repo, "--phase", phase,
                                    "--now", NOW])
                self.assertEqual(code, 2)
                self.assertIn("verdict refused (exit 2)", out.getvalue())
                self.assertIn("FABLE_ASTRA_REQUIRED: ", out.getvalue())
                self.assertIn("GUARD_STATE_UNWRITABLE: ", out.getvalue())

    def test_verdict_for_puts_an_unrecorded_state_before_the_process_gates(self):
        unwritable = sg.Refusal("GUARD_STATE_UNWRITABLE", "x")
        for gate in ("FABLE_ASTRA_REQUIRED", "DIAGNOSE_REQUIRED"):
            with self.subTest(gate=gate):
                self.assertEqual(sg.verdict_for([sg.Refusal(gate, "x"), unwritable]), ("refused", 2))
                self.assertEqual(sg.verdict_for([unwritable, sg.Refusal(gate, "x")]), ("refused", 2))
                self.assertEqual(sg.verdict_for([sg.Refusal(gate, "x")])[1], 3)

    def test_missing_slice_dir(self):
        missing = os.path.join(self.tmp, "no-such-slice")
        code, payload = self.f.run(phase="write", slice_dir=missing)
        self.assertEqual(code, 2)
        self.assertIn("GUARD_STATE_UNWRITABLE", codes(payload))
        self.assertFalse(os.path.lexists(missing))

    def test_state_writes_nothing_and_is_not_refused_for_it(self):
        patcher, attempts = refuse_creating(sg, lambda: PermissionError(13, "Permission denied"))
        with patcher:
            code, payload = self.f.run(phase="write", command="state")
        self.assertEqual((code, payload["verdict"], payload["refusals"]), (0, "ok", []))
        self.assertEqual(attempts, [])
        self.assertFalse(os.path.lexists(self.state_path))

    def test_text_output_shows_the_refusal(self):
        patcher, _ = refuse_creating(sg, lambda: PermissionError(13, "Permission denied"))
        out = io.StringIO()
        with patcher, redirect_stdout(out):
            code = sg.main(["check", "--slice-dir", self.f.dir, "--repo", self.f.repo, "--phase", "write",
                            "--now", NOW])
        self.assertEqual(code, 2)
        self.assertIn("verdict refused (exit 2)", out.getvalue())
        self.assertIn("GUARD_STATE_UNWRITABLE: ", out.getvalue())

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root creates files in any directory")
    def test_unwritable_slice_dir_in_a_real_process(self):
        """A real directory no file can be created in (POSIX r-x; Windows: an icacls deny ACE,
        where the name loop is bounded by TEMP_NAME_ATTEMPTS): exit 2, the refusal printed, no
        traceback."""
        deny_write(self, self.f.dir)
        proc = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "scripts", "slice_guard.py"), "check",
                               "--slice-dir", self.f.dir, "--repo", self.f.repo, "--phase", "write",
                               "--now", NOW, "--json"], capture_output=True, env=CHILD_ENV, timeout=300)
        out, err = proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8", "replace")
        self.assertEqual(proc.returncode, 2, (out, err))
        self.assertNotIn("Traceback", err)
        self.assertEqual(codes(json.loads(out)), ["GUARD_STATE_UNWRITABLE"])
        self.assertEqual(sorted(os.listdir(self.f.dir)), self.before)


@needs_symlinks
class GuardStateUnwritableThroughAlias(GuardStateUnwritable):
    """Every GuardStateUnwritable test with the fixture reached through another name of its
    temp dir (a directory symlink), so the spelling the test builds paths from differs from
    os.path.realpath, as the 8.3 short name of the Windows temp dir does (C:\\Users\\RUNNER~1
    vs C:\\Users\\runneradmin)."""

    # The real-process test changes ACLs (icacls) on Windows; through a link that is unmeasured
    # there, and it asserts no path text, so it runs once, in the base class.
    test_unwritable_slice_dir_in_a_real_process = None

    def setUp(self):
        GuardTestCase.setUp(self)
        holder = tempfile.mkdtemp(prefix="slice-guard-alias-")
        self.addCleanup(rmtree, holder)
        alias = os.path.join(holder, "alias")
        os.symlink(self.tmp, alias, target_is_directory=True)
        self.f.dir, self.f.repo = os.path.join(alias, "slice"), os.path.join(alias, "repo")
        # precondition: the spelling differs from the real path, as on the Windows runner
        self.assertNotEqual(os.path.realpath(self.f.dir), self.f.dir)
        self.state_path = os.path.join(self.f.dir, "guard-state.json")
        self.real_state_path = os.path.join(os.path.realpath(self.f.dir), "guard-state.json")
        self.before = sorted(os.listdir(self.f.dir))


# --- KG-02b: state vs git ----------------------------------------------------

class PushGuardTestCase(GuardTestCase):
    def setUp(self):
        super().setUp()
        self.f.review(1, verdict="Approve")
        self.f.record.update(reviewed_sha=self.f.cand, tested_sha=self.f.cand)
        self.f.save_record()

    def side_branch_commit(self):
        """A commit that is not in HEAD's history (HEAD is left where it was)."""
        head = self.f.git("rev-parse", "HEAD")
        self.f.git("checkout", "-q", "-b", "side", self.f.base)
        side = self.f.commit("side")
        self.f.git("checkout", "-q", "main")
        self.f.record["candidate_sha"] = head
        self.f.save_record()
        return side


class GitState(PushGuardTestCase):
    def test_green_push_and_computed_state(self):
        st = self.assertOk(phase="push")
        self.assertEqual((st["head_sha"], st["branch"], st["dirty"], st["base_sha"], st["base_is_ancestor"],
                          st["commits_since_base"], st["last_verdict"], st["approve_on_head"]),
                         (self.f.cand, "main", False, self.f.base, True, 1, "Approve", True))
        self.assertTrue(st["reviews"][0]["range_ok"])

    def test_push_with_diagnosis_after_three_request_changes(self):
        for n in range(2, 5):
            self.f.review(n)
        self.f.review(5, verdict="Approve")
        self.f.write("diagnosis.md", "Root cause: ...\n")
        st = self.assertOk(phase="push")
        self.assertEqual(st["request_changes"], 3)
        self.assertTrue(st["fable_astra_due"])  # evidence was not provided; push is not gated

    def test_detached_head_and_short_shas(self):
        self.f.git("checkout", "-q", "--detach")
        self.f.write_packet(f"- **Base SHA:** `{self.f.base[:7]}` (short)\n")
        self.f.record.update(base_sha=self.f.base, candidate_sha=self.f.cand[:8], tested_sha=self.f.cand[:9],
                             reviewed_sha=self.f.cand[:10])
        self.f.save_record()
        st = self.assertOk(phase="push")
        self.assertIsNone(st["branch"])
        self.assertEqual(st["base_sha"], self.f.base)
        self.f.write_packet(f"- Base SHA: {self.f.base}\n")  # full packet, short record
        self.f.record["base_sha"] = self.f.base[:7]
        self.f.save_record()
        self.assertOk(phase="push")

    def test_state_command_writes_nothing(self):
        self.f.write("invocations.txt", "write start 2026-12-01 18:00:00\n")  # 150 min: warning only
        code, payload = self.f.run(phase="push", command="state")
        self.assertEqual((code, payload["verdict"]), (0, "ok"))
        self.assertIn("CHURN_TIME", warn_codes(payload))
        self.assertEqual(sorted(n for n in os.listdir(self.f.dir) if n.endswith(".json")), ["record.json"])
        self.f.write("invocations.txt", WRITE_START)
        proc = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "scripts", "slice_guard.py"), "state",
                               "--slice-dir", self.f.dir, "--repo", self.f.repo, "--phase", "push", "--now", NOW],
                              capture_output=True, text=True, encoding="utf-8", env=CHILD_ENV)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn(f"head {self.f.cand}  branch main  dirty False", proc.stdout)
        self.assertIn("approve on head True", proc.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.f.dir, "guard-state.json")))
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            sg.main(["state", "--slice-dir", self.f.dir, "--repo", self.f.repo])
        self.assertEqual(caught.exception.code, 2)

    def test_git_status_failure_is_repo_unreadable_in_every_phase(self):
        with open(os.path.join(self.f.repo, ".git", "index"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("garbage\n")  # rev-parse still works; `git status` exits 128
        for phase in sg.PHASES:
            with self.subTest(phase=phase):
                code, payload = self.f.run(phase=phase)
                self.assertEqual((code, codes(payload)), (2, ["REPO_UNREADABLE"]))
                self.assertIn("git status", payload["refusals"][0]["detail"])
                self.assertIsNone(payload["state"]["dirty"])
                self.assertFalse(os.path.exists(os.path.join(self.f.dir, "guard-state.json")))

    def test_repo_without_head_is_repo_unreadable(self):
        empty = os.path.join(self.tmp, "empty")
        subprocess.run(["git", "init", "-q", empty], check=True)
        code, payload = self.f.run(phase="write", repo=empty)
        self.assertEqual((code, codes(payload)), (2, ["REPO_UNREADABLE"]))

    def test_failing_merge_base_and_rev_list_raise(self):
        missing = "1" * 40
        with self.assertRaises(sg.GitError):
            sg.is_ancestor(self.f.repo, missing, self.f.cand)
        with self.assertRaises(sg.GitError):
            sg.commit_count(self.f.repo, f"{missing}..{self.f.cand}")
        self.assertFalse(sg.is_ancestor(self.f.repo, self.f.cand, self.f.base))  # exit 1 is an answer
        self.assertIsNone(sg.resolve(self.f.repo, missing))  # rev-parse exit 1 is an answer

    def test_only_read_only_git_verbs_run(self):
        for verb in ("push", "fetch", "commit", "checkout", "reset", "log", "config", "-c", ""):
            with self.subTest(verb=verb), self.assertRaises(ValueError):
                sg.git(self.f.repo, verb)
        self.assertEqual(sg.READ_ONLY_GIT, {"rev-parse", "merge-base", "status", "rev-list", "cat-file"})
        self.assertEqual(sg.git(self.f.repo, "cat-file", "-t", self.f.cand), (0, "commit"))


class Packet(PushGuardTestCase):
    def test_no_packet(self):
        os.remove(os.path.join(self.f.dir, "packet.md"))
        for phase in sg.PHASES:
            with self.subTest(phase=phase):
                self.assertRefused("NO_PACKET", phase=phase)
        os.mkdir(os.path.join(self.f.dir, "packet.md"))  # there but unreadable
        self.assertRefused("NO_PACKET", phase="write")

    def test_base_unresolved(self):
        for text in ("# Packet\n", "- Base SHA:\n", "- Base SHA: main\n", "- Base SHA: see below\n",
                     f"- Base SHA: (was {self.f.base})\n", f"- Base SHA: {self.f.base}x\n",
                     f"- Base SHA: {'0' * 40}\n", f"- Base SHA: {self.f.base[:6]}\n",
                     f"- Base SHA: {self.f.base}\n- Base SHA: {self.f.cand}\n"):
            with self.subTest(text=text):
                self.f.write_packet(text)
                payload = self.assertRefused("BASE_UNRESOLVED", phase="write")
                self.assertIsNone(payload["state"]["base_sha"])
                self.assertRefused("PUSH_NOT_APPROVED", phase="push")

    def test_same_base_given_twice_is_one_value(self):
        self.f.write_packet(f"- Base SHA: {self.f.base}\nnotes\n- Base SHA: {self.f.base}\n")
        self.assertOk(phase="push")

    def test_base_not_ancestor(self):
        side = self.side_branch_commit()
        self.f.write_packet(f"- Base SHA: {side}\n")
        self.f.record["base_sha"] = side
        self.f.save_record()
        payload = self.assertRefused("BASE_NOT_ANCESTOR", phase="write")
        self.assertIs(payload["state"]["base_is_ancestor"], False)
        self.assertIsNone(payload["state"]["commits_since_base"])


class RecordShas(PushGuardTestCase):
    def test_record_base_mismatch(self):
        for value in (self.f.cand, None, "", "main", "0" * 40, 1):
            with self.subTest(value=value):
                self.f.record["base_sha"] = value
                self.f.save_record()
                self.assertRefused("RECORD_BASE_MISMATCH", phase="write")
        del self.f.record["base_sha"]  # absent is not compared
        self.f.save_record()
        self.assertOk(phase="push")

    def test_record_candidate_mismatch(self):
        for value in (self.f.base, None, "", self.f.cand + "0", "HEAD", "main"):
            for phase in ("review", "fixup", "push"):
                with self.subTest(value=value, phase=phase):
                    self.f.record["candidate_sha"] = value
                    self.f.save_record()
                    self.assertRefused("RECORD_CANDIDATE_MISMATCH", phase=phase)
        del self.f.record["candidate_sha"]
        self.f.save_record()
        self.assertRefused("RECORD_CANDIDATE_MISMATCH", phase="review")
        self.assertOk(phase="write")  # not compared before there is a candidate

    def test_reviewed_sha_of_an_unapproved_candidate(self):
        self.f.cand = self.f.commit("fixup1")
        self.f.review(2)  # Request changes of base..new HEAD
        self.f.record["reviewed_sha"] = self.f.cand
        self.f.save_record()
        payload = self.assertRefused("RECORD_REVIEWED_UNAPPROVED", phase="fixup")
        self.assertEqual(codes(payload), ["RECORD_REVIEWED_UNAPPROVED"])

    def test_reviewed_sha_values(self):
        first = self.f.cand
        self.f.cand = self.f.commit("fixup1")
        self.f.review(2, verdict="Approve")
        for value in ("", 0, False, [], "main", self.f.base, "0" * 40):
            with self.subTest(value=value):
                self.f.record["reviewed_sha"] = value
                self.f.save_record()
                self.assertRefused("RECORD_REVIEWED_UNAPPROVED", phase="review")
        for value in (None, first, first[:7], self.f.cand):  # an earlier approved candidate is still approved
            with self.subTest(value=value):
                self.f.record["reviewed_sha"] = value
                self.f.save_record()
                self.assertOk(phase="review")

    def test_reviewed_sha_approved_under_another_base_is_unapproved(self):
        self.f.write_packet(f"- Base SHA: {self.f.cand}\n")  # restarted from the candidate
        self.f.record["base_sha"] = self.f.cand
        self.f.save_record()
        self.assertRefused("RECORD_REVIEWED_UNAPPROVED", phase="review")


class ReviewBinding(PushGuardTestCase):
    def test_head_dot_dot_head_is_an_empty_range(self):
        self.f.review(2, verdict="Approve", text=f"reviewed: {self.f.cand}..{self.f.cand}\nVerdict: Approve\n")
        payload = self.assertRefused("REVIEW_UNPARSEABLE", phase="push")
        self.assertIn("is empty (base == candidate)", payload["refusals"][0]["detail"])
        self.assertIn("PUSH_NOT_APPROVED", codes(payload))
        self.assertFalse(payload["state"]["reviews"][1]["range_ok"])

    def test_base_dot_dot_base_when_head_is_the_base(self):
        self.f.git("reset", "-q", "--hard", self.f.base)  # nothing committed yet: HEAD == packet base
        self.f.record = {"base_sha": self.f.base, "candidate_sha": self.f.base, "tested_sha": self.f.base,
                         "review_findings": []}
        for name in os.listdir(self.f.dir):
            if name.startswith("review-"):
                os.remove(os.path.join(self.f.dir, name))
        self.f.review(1, verdict="Approve", candidate=self.f.base)
        self.f.record["reviewed_sha"] = self.f.base
        self.f.save_record()
        payload = self.assertRefused("PUSH_NOT_APPROVED", phase="push")
        self.assertTrue({"REVIEW_UNPARSEABLE", "RECORD_REVIEWED_UNAPPROVED"} <= set(codes(payload)))
        self.assertEqual(payload["state"]["commits_since_base"], 0)

    def test_base_not_ancestor_of_candidate(self):
        self.f.review(2, verdict="Approve", text=f"reviewed: {self.f.cand}..{self.f.base}\nVerdict: Approve\n",
                      candidate=self.f.base)
        payload = self.assertRefused("REVIEW_UNPARSEABLE", phase="review")
        self.assertIn("not an ancestor of candidate", payload["refusals"][0]["detail"])

    def test_history_rewritten(self):
        self.f.cand = self.f.commit("fixup1")
        self.f.review(2)
        rewritten = self.f.cand
        self.f.git("reset", "-q", "--hard", "HEAD~1")
        self.f.cand = self.f.commit("fixup1-amended")
        self.f.review(3, verdict="Approve")
        self.f.record.update(reviewed_sha=self.f.cand, tested_sha=self.f.cand)
        self.f.save_record()
        for phase in sg.PHASES:
            with self.subTest(phase=phase):
                payload = self.assertRefused("HISTORY_REWRITTEN", phase=phase)
                self.assertEqual(codes(payload), ["HISTORY_REWRITTEN"])
                self.assertIn(rewritten, payload["refusals"][0]["detail"])

    def test_candidate_off_history_under_another_base_is_not_a_rewrite(self):
        """A previous generation (another base) is history, not a rewrite of this one."""
        side = self.side_branch_commit()
        self.f.review(2, candidate=side, text=f"reviewed: {self.f.base}..{side}\nVerdict: Request changes\n")
        new_base = self.f.cand
        self.f.write_packet(f"- Base SHA: {new_base}\n")  # restarted from the approved candidate
        self.f.cand = self.f.commit("next")
        self.f.review(3, verdict="Approve", text=f"reviewed: {new_base}..{self.f.cand}\nVerdict: Approve\n")
        self.f.record.update(base_sha=new_base, reviewed_sha=self.f.cand, tested_sha=self.f.cand)
        self.f.save_record()
        st = self.assertOk(phase="push")
        self.assertEqual((st["approve_on_head"], st["commits_since_base"]), (True, 1))

    def test_approve_of_another_base_cannot_approve_head(self):
        self.f.cand = self.f.commit("fixup1")
        self.f.review(2, verdict="Approve",
                      text=f"reviewed: {self.f.record['review_findings'][0]['candidate_sha']}..{self.f.cand}\n"
                           "Verdict: Approve\n")
        self.f.record["tested_sha"] = self.f.cand
        self.f.save_record()
        payload = self.assertRefused("PUSH_NOT_APPROVED", phase="push")
        self.assertEqual(codes(payload), ["PUSH_NOT_APPROVED"])
        self.assertFalse(payload["state"]["approve_on_head"])

    def test_last_review_is_by_number_not_by_name(self):
        for n in range(2, 10):
            self.f.review(n, verdict="Approve")
        self.f.review(10)  # review-10 sorts before review-2 by name; it is the last by N
        payload = self.assertRefused("PUSH_NOT_APPROVED", phase="push")
        self.assertEqual(payload["state"]["last_verdict"], "Request changes")
        self.assertEqual(payload["state"]["reviews"][-1]["file"], "review-10.txt")


class MisnamedReviewFiles(PushGuardTestCase):
    def test_misnamed_review_files_are_refused(self):
        # review-abc1234.txt is a legacy name since KG-02c (LegacyReviews).
        for name in ("reveiw-4.txt", "review_4.txt", "review-abc123.txt", "Review-2.txt", "REVIEW-2.TXT",
                     "review-2.TXT", "review4.txt", "reviews.txt", "review.txt", "rewiev-2.txt", "reviw-2.txt",
                     "review-9-sweep.txt", "review-2.txt.txt"):
            with self.subTest(name=name):
                self.setUp()
                self.f.review(name, verdict="Approve")
                payload = self.assertRefused("REVIEW_UNPARSEABLE", phase="push")
                self.assertIn(f"{name}: not named review-<N>.txt", payload["refusals"][0]["detail"])
                self.assertIn("PUSH_NOT_APPROVED", codes(payload))  # order unknown: nothing is "last"

    def test_other_files_are_not_review_files(self):
        self.assertFalse(sg.is_review_file("invocations.txt"))
        for name in ("review-4.log", "reveiw-4.log", "review_4.LOG", "preview-1.txt", "writer-write.txt", "writer-fixup3.txt", "reviewer-prompt.md", "readme.txt", "result.txt",
                     "scale-f5df3bf.txt", "timing-receipt-aba38f4.txt", "notes.txt", "rerun.txt"):
            self.f.write(name, "Verdict: Request changes\n")
        self.assertOk(phase="push")

    def test_misnamed_file_counts_toward_d015(self):
        for n in range(2, 6):
            self.f.review(n)
        self.f.review("reveiw-6.txt")  # the fifth Request changes
        payload = self.assertRefused("REVIEW_UNPARSEABLE", phase="review")
        self.assertNotIn("HARD_STOP", codes(payload))
        self.assertEqual(payload["state"]["file_request_changes"], 5)
        self.assertIn("CHURN_REVIEWS", warn_codes(payload))


class PushGate(PushGuardTestCase):
    def test_dirty_tree(self):
        cases = {"untracked": ("new.txt", None), "modified": ("base.txt", None), "staged": ("base.txt", "add")}
        for why, (name, git_verb) in cases.items():
            with self.subTest(why=why):
                self.setUp()
                with open(os.path.join(self.f.repo, name), "a", encoding="utf-8", newline="\n") as fh:
                    fh.write("change\n")
                if git_verb:
                    self.f.git(git_verb, name)
                payload = self.assertRefused("DIRTY_TREE", phase="push")
                self.assertEqual(codes(payload), ["DIRTY_TREE"])
                self.assertTrue(payload["state"]["dirty"])
                self.assertOk(phase="review")  # only push needs a clean tree

    def test_untracked_file_in_a_new_directory(self):
        os.makedirs(os.path.join(self.f.repo, "a", "b"))
        with open(os.path.join(self.f.repo, "a", "b", "c.txt"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("x\n")
        self.assertRefused("DIRTY_TREE", phase="push")

    def test_push_not_approved(self):
        os.remove(os.path.join(self.f.dir, "review-1.txt"))
        self.f.record.update(review_findings=[], reviewed_sha=None)
        self.f.save_record()
        payload = self.assertRefused("PUSH_NOT_APPROVED", phase="push")  # no review at all
        self.assertIn("no review", payload["refusals"][0]["detail"])
        self.f.review(1, verdict="Approve")
        self.f.review(2)  # last is Request changes
        self.assertRefused("PUSH_NOT_APPROVED", phase="push")

    def test_approve_of_an_older_candidate(self):
        self.f.cand = self.f.commit("fixup1")  # HEAD moved after the Approve
        self.f.record["tested_sha"] = self.f.cand
        self.f.save_record()
        payload = self.assertRefused("PUSH_NOT_APPROVED", phase="push")
        self.assertEqual(codes(payload), ["PUSH_NOT_APPROVED"])

    def test_tested_sha_mismatch(self):
        for value in (None, "", self.f.base, "main", "0" * 40, 7):
            with self.subTest(value=value):
                self.f.record["tested_sha"] = value
                self.f.save_record()
                payload = self.assertRefused("TESTED_SHA_MISMATCH", phase="push")
                self.assertEqual(codes(payload), ["TESTED_SHA_MISMATCH"])
                self.assertOk(phase="review")
        del self.f.record["tested_sha"]
        self.f.save_record()
        self.assertRefused("TESTED_SHA_MISMATCH", phase="push")

    def test_push_needs_a_write_start(self):
        self.f.write("invocations.txt", "preflight ok\n")
        payload = self.assertRefused("WRITE_START_MISSING", phase="push")
        self.assertEqual(codes(payload), ["WRITE_START_MISSING"])

    def test_push_hard_stop_and_no_diagnose_gate(self):
        for n in range(2, 5):
            self.f.review(n)
        self.f.review(5, verdict="Approve")
        self.assertOk(phase="push")  # 3 Request changes, no Fable+Astra: that gate is write/fixup only
        st = self.assertOk(phase="push", now="2026-12-01T21:30:00-06:00")
        self.assertIn("CHURN_TIME", warn_codes(st))

    def test_unreadable_record_still_refuses_push(self):
        self.f.write("record.json", "{")
        payload = self.assertRefused("TESTED_SHA_MISMATCH", phase="push")
        self.assertIn("RECORD_UNREADABLE", codes(payload))


# --- KG-02c: packet completeness, legacy names, restarts, input hardening ----------

class PacketCompleteness(GuardTestCase):
    def packet(self):
        return PACKET.format(head=f"- Base SHA: {self.f.base}\n")

    def write_raw(self, text):
        self.f.write("packet.md", text)

    def assertIncomplete(self, text, missing):
        self.write_raw(text)
        payload = self.assertRefused("PACKET_INCOMPLETE", phase="write")
        self.assertIn(missing, payload["state"]["packet_missing"])
        return payload

    def test_every_required_part(self):
        drops = {"Goal": "## Goal\nDo the thing.\n", "Acceptance": "## Acceptance\n1. It works.\n",
                 "Files claimed": "## Files claimed\n- a.txt\n", "Forbidden paths": "## Forbidden paths\nEverything else.\n",
                 "Edge cases": "## Edge cases\n- none\n", "Test commands": "## Test commands\n- `python3 -B -m unittest`\n",
                 "Models": "- Models: writer w effort high; reviewer r effort high\n",
                 "Base SHA": f"- Base SHA: {self.f.base}\n"}
        for name, part in drops.items():
            with self.subTest(name=name):
                self.assertIn(part, self.packet())
                payload = self.assertIncomplete(self.packet().replace(part, ""), name)
                self.assertEqual(payload["state"]["packet_missing"], [name])
        worksheet = self.packet()[self.packet().index("## Invariant worksheet"):self.packet().index("## Edge cases")]
        self.assertIncomplete(self.packet().replace(worksheet, ""), "Invariant worksheet")
        self.assertIn("BASE_UNRESOLVED", codes(self.assertIncomplete(self.packet().replace(f" {self.f.base}", ""),
                                                                     "Base SHA")))

    def test_empty_section_or_field_is_missing(self):
        self.assertIncomplete(self.packet().replace("Do the thing.\n", "\n  \n"), "Goal")
        self.assertIncomplete(self.packet().replace("Do the thing.\n", "```\n```\n"), "Goal")
        self.assertIncomplete(self.packet().replace("writer w effort high; reviewer r effort high", ""), "Models")

    def test_subsection_heading_is_not_content(self):
        payload = self.assertIncomplete(self.packet().replace("Do the thing.\n", "### Notes\n"), "Goal")
        self.assertEqual(payload["state"]["packet_missing"], ["Goal"])
        self.write_raw(self.packet().replace("Do the thing.\n", "### Notes\nDo the thing.\n"))
        self.assertOk(phase="write")

    def test_bare_list_marker_is_not_content(self):
        for marker in ("-", "- ", "*", "+", "  -"):
            with self.subTest(marker=marker):
                payload = self.assertIncomplete(self.packet().replace("Do the thing.\n", marker + "\n"), "Goal")
                self.assertEqual(payload["state"]["packet_missing"], ["Goal"])

    def test_field_and_section_must_agree(self):
        self.write_raw(self.packet().replace("- Models: writer w effort high; reviewer r effort high\n",
                                             "- Models: writer A\n") + "\n## Models\nwriter B\n")
        payload = self.assertRefused("PACKET_AMBIGUOUS", phase="write")
        self.assertEqual(payload["state"]["packet_ambiguous"], ["Models"])
        self.write_raw(self.packet() + "\n## Models\n- writer w effort high; reviewer r effort high\n")
        self.assertOk(phase="write")

    def test_goalpost_is_not_goal(self):
        for heading in ("## Goalpost", "## Goals", "## Goal post", "## The Goal", "##Goal", "## Goal.", "- Goal:"):
            with self.subTest(heading=heading):
                self.assertIncomplete(self.packet().replace("## Goal\n", heading + "\n"), "Goal")

    def test_exact_heading_variants_are_accepted(self):
        variants = {"## Goal\n": ("# goal:\n", "### GOAL\n", "##   Goal  \n", "## Goal :\n", "  ## Goal ##\n"),
                    "## Test commands\n": ("## Test commands:\n",)}
        for old, news in variants.items():
            for new in news:
                with self.subTest(new=new):
                    self.write_raw(self.packet().replace(old, new))
                    self.assertOk(phase="write")

    def test_models_and_test_commands_as_field_or_section(self):
        text = self.packet().replace("- Models: writer w effort high; reviewer r effort high\n", "")
        text = text.replace("## Test commands\n- `python3 -B -m unittest`\n",
                            "- **Test commands:** `python3 -B -m unittest`\n\n## Models\nwriter w; reviewer r\n")
        self.write_raw(text)
        self.assertOk(phase="write")

    def test_fenced_headings_and_fields_are_ignored(self):
        for fence in ("```", "~~~", "````md"):
            with self.subTest(fence=fence):
                close = fence.rstrip("md")
                self.assertIncomplete(self.packet().replace("## Goal\nDo the thing.\n",
                                                            f"{fence}\n## Goal\nDo the thing.\n{close}\n"), "Goal")
        other = self.f.commit("other")
        self.write_raw(self.packet() + f"\n```\n- Base SHA: {other}\n- Models: x\n## Goal\nother\n```\n")
        self.assertOk(phase="review")

    def test_fenced_test_commands_are_content(self):
        self.write_raw(self.packet().replace("- `python3 -B -m unittest`\n", "```sh\npython3 -B -m unittest\n```\n"))
        self.assertOk(phase="write")

    def test_worksheet_needs_a_table_data_row(self):
        rows = "| it holds | it breaks | a test |\n"
        for why, new in {"header only": "", "empty cells": "|  |  |  |\n", "second separator": "|---|---|---|\n",
                         "not a table": "it holds, it breaks, a test\n",
                         "fenced table": None}.items():
            with self.subTest(why=why):
                text = self.packet().replace(rows, new) if new is not None else self.packet().replace(
                    "| Invariant |", "```\n| Invariant |").replace(rows, rows + "```\n")
                payload = self.assertIncomplete(text, "Invariant worksheet table data row")
                self.assertEqual(payload["state"]["packet_missing"], ["Invariant worksheet table data row"])
        self.write_raw(self.packet().replace("|---|---|---|", "| :--- | :---: | ---: |"))
        self.assertOk(phase="write")

    def test_heading_with_a_pipe_is_not_a_table_row(self):
        rows = "| it holds | it breaks | a test |\n"
        for new in ("### Notes | context\n", "```\n| a | b | c |\n```\n"):
            with self.subTest(new=new):
                payload = self.assertIncomplete(self.packet().replace(rows, new), "Invariant worksheet table data row")
                self.assertEqual(payload["state"]["packet_missing"], ["Invariant worksheet table data row"])

    def test_worksheet_table_under_a_subsection_counts(self):
        self.write_raw(self.packet().replace("| Invariant |", "### Core\n\n| Invariant |"))
        self.assertOk(phase="write")

    def test_field_or_section_twice_with_different_values_is_ambiguous(self):
        other = self.f.commit("other")
        cases = {"Base SHA": f"- Base SHA: {other}\n", "Models": "- Models: someone else\n",
                 "Goal": "## Goal\nAnother goal.\n", "Test commands": "- Test commands: make test\n- Test commands: x\n"}
        for name, extra in cases.items():
            with self.subTest(name=name):
                self.write_raw(self.packet() + "\n" + extra)
                payload = self.assertRefused("PACKET_AMBIGUOUS", phase="write")
                self.assertEqual(payload["state"]["packet_ambiguous"], [name])
                if name == "Base SHA":
                    self.assertIn("BASE_UNRESOLVED", codes(payload))
        self.write_raw(self.packet() + f"\n- Base SHA: {self.f.base}\n- Models: writer w effort high; reviewer r "
                                       "effort high\n## Goal\nDo the thing.\n")  # same values twice: one value
        self.assertOk(phase="write")

    def test_kitguide_without_a_committed_file_is_not_refused(self):
        sha = "ab" * 32
        for line, path in ((f"- KITGUIDE: KITGUIDE.md sha256={sha}\n", "KITGUIDE.md"),
                           (f"- KITGUIDE sha256: `{sha.upper()}`\n", None)):
            with self.subTest(line=line):
                self.write_raw(line + self.packet())  # no KITGUIDE committed in --repo: no refusal
                st = self.assertOk(phase="write")
                self.assertEqual((st["kitguide_path"], st["kitguide_sha256"]), (path, sha))
        self.write_raw(self.packet())
        st = self.assertOk(phase="write")
        self.assertIsNone(st["kitguide_sha256"])
        st = sg.State(slice="s", phase="write", now=NOW, head_sha=self.f.cand)
        self.assertEqual(sg.kitguide_pin(st, [f"/nonexistent/KITGUIDE.md sha256={sha}"], self.f.repo), [])
        with open(sg.__file__, encoding="utf-8") as fh:
            self.assertNotIn("TODO(KITGUIDE pin", fh.read())


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class KitguidePin(GuardTestCase):
    """The packet's KITGUIDE sha256 is checked against the blob committed at HEAD in --repo."""
    A, B = "# KITGUIDE \u00e9\n\nv1\n", "# KITGUIDE \u00e9\n\nv2\n"  # LF only: same blob under autocrlf

    def put(self, name, text):  # working tree only
        path = os.path.join(self.f.repo, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    def commit_file(self, name, text):
        self.put(name, text)
        self.f.git("add", "--", name)
        self.f.git("commit", "-q", "-m", name)

    def pin(self, line):
        self.f.write("packet.md", line + PACKET.format(head=f"- Base SHA: {self.f.base}\n"))

    def assertMismatch(self, *parts):
        code, payload = self.f.run(phase="write")
        self.assertEqual((code, codes(payload)), (2, ["KITGUIDE_MISMATCH"]), payload["refusals"])
        for part in parts:
            self.assertIn(part, payload["refusals"][0]["detail"])

    def test_match_and_mismatch_against_committed_default(self):
        self.commit_file("docs/KITGUIDE.md", self.A)
        for line in (f"- KITGUIDE: docs/KITGUIDE.md sha256={sha256(self.A)}\n",
                     f"- KITGUIDE sha256: `{sha256(self.A).upper()}`\n"):
            with self.subTest(line=line):
                self.pin(line)
                self.assertOk(phase="write")
        self.pin(f"- KITGUIDE sha256: {sha256(self.B)}\n")
        self.assertMismatch("docs/KITGUIDE.md", sha256(self.A)[:12], sha256(self.B)[:12])

    def test_head_not_working_tree_or_index(self):
        self.commit_file("docs/KITGUIDE.md", self.A)
        self.put("docs/KITGUIDE.md", self.B)
        self.pin(f"- KITGUIDE sha256: {sha256(self.A)}\n")
        self.assertOk(phase="write")
        self.pin(f"- KITGUIDE sha256: {sha256(self.B)}\n")
        self.assertMismatch(sha256(self.A)[:12])
        self.f.git("add", "--", "docs/KITGUIDE.md")  # staged, not committed
        self.assertMismatch(sha256(self.A)[:12])

    def test_unsafe_path_is_never_read(self):
        outside = os.path.join(self.tmp, "KITGUIDE.md")  # a real file outside --repo with the packet's hash
        with open(outside, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(self.B)
        self.pin(f"- KITGUIDE: ../KITGUIDE.md sha256={sha256(self.B)}\n")
        self.assertOk(phase="write")  # no committed docs/KITGUIDE.md: old behavior
        self.commit_file("docs/KITGUIDE.md", self.A)
        self.commit_file("docs/KIT..GUIDE.md", self.B)  # committed and matching, but has ".."
        for path, text in (("docs/KIT..GUIDE.md", self.B), ("../KITGUIDE.md", self.B), ("docs/../../KITGUIDE.md", self.B), (outside, self.B),
                           (outside.replace("\\", "/"), self.B), ("C:/KITGUIDE.md", self.B), ("C:KITGUIDE.md", self.B),
                           ("..\\KITGUIDE.md", self.B), ("docs\\KITGUIDE.md", self.A), ("./docs/KITGUIDE.md", self.A),
                           ("docs//KITGUIDE.md", self.A), ("/docs/KITGUIDE.md", self.A)):
            with self.subTest(path=path):
                self.pin(f"- KITGUIDE: {path} sha256={sha256(text)}\n")
                with mock.patch.object(sg, "git", wraps=sg.git) as spy:
                    self.assertMismatch(repr(path), "not a safe repo-relative path", "while docs/KITGUIDE.md is committed")
                self.assertFalse([c for c in spy.call_args_list if any(path in str(a) for a in c.args)])

    def test_explicit_path_missing_or_not_a_blob(self):
        self.put("docs/other.md", self.A)  # untracked: in the working tree, not at HEAD
        self.pin(f"- KITGUIDE: docs/other.md sha256={sha256(self.A)}\n")
        self.assertOk(phase="write")  # nothing committed: old behavior
        self.f.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},docs/sub")  # a gitlink
        self.commit_file("docs/KITGUIDE.md", self.A)
        for path in ("docs/other.md", "docs", "docs/sub", "docs/kitguide.md"):
            with self.subTest(path=path):
                self.pin(f"- KITGUIDE: {path} sha256={sha256(self.A)}\n")
                self.assertMismatch(path, "not a file committed", "while docs/KITGUIDE.md is committed at HEAD")

    def test_gitlink_at_the_default_path_is_no_committed_kitguide(self):
        self.f.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},docs/KITGUIDE.md")
        self.f.git("commit", "-q", "-m", "gitlink")
        self.pin(f"- KITGUIDE sha256: {sha256(self.A)}\n")
        self.assertOk(phase="write")

    def test_explicit_committed_path_is_checked(self):
        self.commit_file("KITGUIDE.md", self.A)
        self.pin(f"- KITGUIDE: `KITGUIDE.md` sha256={sha256(self.A)}\n")
        self.assertEqual(self.assertOk(phase="write")["kitguide_path"], "KITGUIDE.md")
        self.pin(f"- KITGUIDE: KITGUIDE.md sha256={sha256(self.B)}\n")
        self.assertMismatch("KITGUIDE.md", sha256(self.A)[:12], sha256(self.B)[:12])
        self.commit_file("docs/KITGUIDE.md", self.B)  # the given path wins over docs/KITGUIDE.md
        self.assertMismatch("KITGUIDE.md committed", sha256(self.A)[:12])

    def test_kitguide_given_more_than_one_way(self):
        good = f"- KITGUIDE: docs/KITGUIDE.md sha256={sha256(self.A)}\n"
        for second in ("- KITGUIDE: v0.8\n", f"- KITGUIDE sha256: {sha256(self.B)}\n"):
            with self.subTest(second=second):
                self.pin(good + second)
                self.assertOk(phase="write")  # no committed docs/KITGUIDE.md: old behavior
        self.commit_file("docs/KITGUIDE.md", self.A)
        self.pin(good + good)  # the same line twice is one value
        self.assertOk(phase="write")
        self.pin("- KITGUIDE: v0.8\n- KITGUIDE: v0.9\n")  # no sha256 at all: no pin
        self.assertOk(phase="write")
        for second in ("- KITGUIDE: v0.8\n", f"- KITGUIDE sha256: {sha256(self.B)}\n", f"- KITGUIDE sha256: {sha256(self.A)}\n"):
            with self.subTest(second=second):
                self.pin(good + second)
                self.assertMismatch("more than one way", "while docs/KITGUIDE.md is committed")

    def test_no_packet_sha256_is_never_refused(self):
        self.commit_file("docs/KITGUIDE.md", self.A)
        for line in ("", "- KITGUIDE: v0.8 (docs/KITGUIDE.md at 378b94a)\n", "- KITGUIDE: ../KITGUIDE.md\n",
                     "- KITGUIDE: docs/KITGUIDE.md sha256=abc\n"):
            with self.subTest(line=line):
                self.pin(line)
                self.assertOk(phase="write")

    def test_missing_blob_object_is_repo_unreadable(self):
        self.commit_file("docs/KITGUIDE.md", self.A)
        oid = self.f.git("rev-parse", "HEAD:docs/KITGUIDE.md")
        loose = os.path.join(self.f.repo, ".git", "objects", oid[:2], oid[2:])
        os.chmod(loose, stat.S_IREAD | stat.S_IWRITE)
        os.remove(loose)  # git status still passes: only the pin reads the blob
        self.pin(f"- KITGUIDE sha256: {sha256(self.A)}\n")
        code, payload = self.f.run(phase="write")
        self.assertEqual((code, codes(payload)), (2, ["REPO_UNREADABLE"]))
        self.assertIn(oid, payload["refusals"][0]["detail"])


class LegacyReviews(GuardTestCase):
    def setUp(self):
        super().setUp()
        self.first = self.f.cand
        self.f.cand = self.f.commit("fixup1")

    def legacy(self, sha, verdict="Request changes", width=7, header=False):
        text = (f"reviewed: {self.f.base}..{sha}\n" if header else "") + f"- finding\n\nVerdict: {verdict}\n"
        return self.f.review(f"review-{sha[:width]}.txt", verdict=verdict, candidate=sha, text=text)

    def ready_to_push(self):
        self.f.record.update(reviewed_sha=self.f.cand, tested_sha=self.f.cand)
        self.f.save_record()

    def test_legacy_folder_ordered_by_candidate_depth(self):
        self.legacy(self.f.cand, verdict="Approve", width=40, header=True)
        self.legacy(self.first, width=7)  # headerless: candidate from the name, base unknown
        self.ready_to_push()
        st = self.assertOk(phase="push")
        self.assertEqual([r["candidate_sha"] for r in st["reviews"]], [self.first, self.f.cand])
        self.assertEqual([(r["legacy"], r["base_sha"], r["range_ok"]) for r in st["reviews"]],
                         [(True, None, False), (True, self.f.base, True)])
        self.assertEqual((st["review_scheme"], st["last_verdict"], st["approve_on_head"], st["restarts"]),
                         ("legacy", "Approve", True, 0))

    def test_mixed_schemes_are_ambiguous(self):
        self.f.review(1, candidate=self.first)
        self.legacy(self.f.cand, verdict="Approve")
        self.ready_to_push()
        for phase in sg.PHASES:
            with self.subTest(phase=phase):
                payload = self.assertRefused("REVIEW_ORDER_AMBIGUOUS", phase=phase)
                self.assertFalse(payload["state"]["approve_on_head"])
                self.assertEqual(payload["state"]["review_scheme"], "mixed")
        self.assertIn("PUSH_NOT_APPROVED", codes(self.f.run(phase="push")[1]))

    def test_two_legacy_reviews_of_head_must_both_approve(self):
        self.legacy(self.f.cand, verdict="Approve", width=40, header=True)
        self.legacy(self.f.cand, verdict="Request changes", width=7)
        self.ready_to_push()
        for _ in range(2):  # whichever name sorts first, the Request changes is "last"
            payload = self.assertRefused("PUSH_NOT_APPROVED", phase="push")
            self.assertEqual(codes(payload), ["PUSH_NOT_APPROVED"])
            self.assertEqual(payload["state"]["last_verdict"], "Request changes")
        os.remove(os.path.join(self.f.dir, f"review-{self.f.cand[:7]}.txt"))
        self.f.record["review_findings"].pop()
        self.f.save_record()
        self.assertOk(phase="push")

    def test_legacy_approve_of_another_base_does_not_approve_head(self):
        self.f.review(f"review-{self.f.cand[:7]}.txt", verdict="Approve", candidate=self.f.cand,
                      text=f"reviewed: {self.first}..{self.f.cand}\nVerdict: Approve\n")
        self.ready_to_push()
        self.f.record["reviewed_sha"] = None
        self.f.save_record()
        payload = self.assertRefused("PUSH_NOT_APPROVED", phase="push")
        self.assertEqual(codes(payload), ["PUSH_NOT_APPROVED"])

    def test_bad_legacy_reviews(self):
        cases = {
            "name names no commit": ("review-0000000.txt", "Verdict: Approve\n"),
            "header candidate is not the name": (f"review-{self.first[:7]}.txt",
                                                 f"reviewed: {self.f.base}..{self.f.cand}\nVerdict: Approve\n"),
            "empty range (review of the base)": (f"review-{self.f.base[:7]}.txt",
                                                 f"reviewed: {self.f.base}..{self.f.base}\nVerdict: Approve\n"),
            "header not first": (f"review-{self.f.cand[:7]}.txt",
                                 f"Summary\nreviewed: {self.f.base}..{self.f.cand}\nVerdict: Approve\n"),
            "no verdict footer": (f"review-{self.f.cand[:7]}.txt", "Verdict: Approve\nthanks\n"),
        }
        for why, (name, text) in cases.items():
            with self.subTest(why=why):
                self.setUp()
                self.f.review(name, verdict="Approve", candidate=self.f.cand, text=text, record=False)
                self.f.record["review_findings"] = [{"verdict": "Approve", "candidate_sha": self.f.cand}]
                self.ready_to_push()
                payload = self.assertRefused("REVIEW_UNPARSEABLE", phase="push")
                self.assertIn("PUSH_NOT_APPROVED", codes(payload))

    def test_headerless_approve_of_head_does_not_approve_a_push(self):
        self.legacy(self.f.cand, verdict="Approve")
        self.ready_to_push()
        self.f.record["reviewed_sha"] = None
        self.f.save_record()
        payload = self.assertRefused("PUSH_NOT_APPROVED", phase="push")
        self.assertEqual(codes(payload), ["PUSH_NOT_APPROVED"])
        self.assertEqual((payload["state"]["reviews"][0]["base_sha"], payload["state"]["reviews"][0]["candidate_sha"]),
                         (None, self.f.cand))

    def test_restart_from_a_headerless_legacy_candidate(self):
        """The packet base moves to a candidate that has a headerless legacy review: that
        review is not read as an empty <base>..<base> range (no base is guessed)."""
        self.legacy(self.first, verdict="Approve")
        self.f.base = self.first
        self.f.write_packet(f"- Base SHA: {self.f.base}\n")
        self.f.record["base_sha"] = self.f.base
        self.legacy(self.f.cand, verdict="Approve", header=True)
        self.ready_to_push()
        st = self.assertOk(phase="push")
        self.assertEqual((st["approve_on_head"], st["restarts"]), (True, 0))

    def test_name_fitting_neither_scheme_is_still_unparseable(self):
        self.legacy(self.f.cand, verdict="Approve")
        self.f.review("review-final.txt", verdict="Approve")
        self.ready_to_push()
        payload = self.assertRefused("REVIEW_UNPARSEABLE", phase="push")
        self.assertIn("PUSH_NOT_APPROVED", codes(payload))
        self.assertNotIn("REVIEW_ORDER_AMBIGUOUS", codes(payload))

    def test_seven_digit_name_is_legacy_six_digit_is_numbered(self):
        self.assertIsNone(sg.REVIEW_NAME.fullmatch("review-1234567.txt"))
        self.assertTrue(sg.LEGACY_NAME.fullmatch("review-1234567.txt"))
        self.assertIsNone(sg.LEGACY_NAME.fullmatch("review-123456.txt"))


class Restarts(GuardTestCase):
    def restart(self):
        """Approve the current candidate, then restart the packet from it with a new commit."""
        self.f.review(len(self.f.record["review_findings"]) + 1, verdict="Approve")
        self.f.base = self.f.cand
        self.f.write_packet(f"- Base SHA: {self.f.base}\n")
        self.f.record["base_sha"] = self.f.base
        self.f.cand = self.f.commit(f"restart{len(self.f.record['review_findings'])}")

    def test_diagnose_at_the_second_restart(self):
        self.restart()
        self.f.review(2, verdict="Approve")
        self.assertEqual(self.assertOk(phase="fixup")["restarts"], 1)
        self.f.base = self.f.cand
        self.f.write_packet(f"- Base SHA: {self.f.base}\n")
        self.f.record["base_sha"] = self.f.base
        self.f.cand = self.f.commit("restart2")
        self.f.review(3, verdict="Approve")
        for phase in ("write", "fixup"):
            with self.subTest(phase=phase):
                payload = self.assertRefused("DIAGNOSE_REQUIRED", phase=phase, exit_code=3)
                self.assertEqual(codes(payload), ["DIAGNOSE_REQUIRED"])
                st = payload["state"]
                self.assertEqual((st["restarts"], st["request_changes"]), (2, 0))
                self.assertIn("2 restarts", payload["refusals"][0]["detail"])
        self.assertOk(phase="review")  # a restart is not a hard stop; diagnose gates write/fixup only
        self.f.write("diagnosis.md", "Root cause: ...\n")
        self.assertOk(phase="fixup")

    def test_unresolved_review_bases_do_not_count(self):
        self.f.review(1, text=f"reviewed: {'0' * 40}..{self.f.cand}\nVerdict: Approve\n", record=False)
        self.f.record["review_findings"] = [{"verdict": "Approve", "candidate_sha": self.f.cand}]
        self.f.save_record()
        self.assertEqual(self.f.run(phase="fixup")[1]["state"]["restarts"], 0)


class InputHardening(GuardTestCase):
    CODES = {"packet.md": "NO_PACKET", "record.json": "RECORD_UNREADABLE",
             "invocations.txt": "INVOCATIONS_UNPARSEABLE", "review-1.txt": "REVIEW_UNPARSEABLE"}

    def replace(self, name, make):
        path = os.path.join(self.f.dir, name)
        with contextlib.suppress(FileNotFoundError):
            os.remove(path)
        make(path)

    def test_present_but_unopenable_inputs_are_refused_not_absent(self):
        makers = {"dangling symlink": lambda p: os.symlink(os.path.join(self.tmp, "nowhere"), p),
                  "directory": os.mkdir, "fifo": lambda p: make_fifo(self, p),
                  "symlink to a device": device_symlink}
        # The condition really exists (on Windows too: a named pipe is S_IFIFO; a symlink to a
        # device cannot be made there, see device_symlink: present but unopenable instead).
        is_condition = {"dangling symlink": lambda p: os.path.lexists(p) and not os.path.exists(p),
                        "directory": lambda p: stat.S_ISDIR(os.stat(p).st_mode),
                        "fifo": lambda p: stat.S_ISFIFO(os.stat(p).st_mode),
                        "symlink to a device": (lambda p: os.path.lexists(p) and stat_fails(p)) if WINDOWS else
                        (lambda p: os.path.islink(p) and stat.S_ISCHR(os.stat(p).st_mode))}
        needs_links = {"dangling symlink", "symlink to a device"} | ({"fifo"} if WINDOWS else set())
        for how, make in makers.items():
            for name, code in self.CODES.items():
                with self.subTest(how=how, name=name):
                    if how in needs_links:
                        require_symlinks(self)
                    self.setUp()
                    if name.startswith("review-"):
                        self.f.review(1)
                    self.replace(name, make)
                    self.assertTrue(is_condition[how](os.path.join(self.f.dir, name)), how)
                    payload = self.assertRefused(code, phase="write")
                    self.assertTrue(any("unreadable" in r["detail"] for r in payload["refusals"] if r["code"] == code))

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads mode-000 files")
    def test_unreadable_permissions(self):
        for name, code in self.CODES.items():
            with self.subTest(name=name):
                self.setUp()
                if name.startswith("review-"):
                    self.f.review(1)
                path = os.path.join(self.f.dir, name)
                hold_unreadable(self, path)
                self.assertTrue(os.path.isfile(path))
                with self.assertRaises(PermissionError):  # this process really cannot read it
                    open(path, "rb").close()
                self.assertRefused(code, phase="write")

    def test_dangling_diagnosis_is_not_a_diagnosis(self):
        for n in range(1, 4):
            self.f.review(n)
        for make in (lambda p: os.symlink(os.path.join(self.tmp, "nowhere"), p), os.mkdir):
            with self.subTest(make=make):
                if make is not os.mkdir:
                    require_symlinks(self)
                self.replace("diagnosis.md", make)
                payload = self.assertRefused("FABLE_ASTRA_REQUIRED", phase="fixup", exit_code=3)
                self.assertFalse(payload["state"]["diagnosis_present"])
                self.assertIn("DIAGNOSIS_UNREADABLE", codes(payload))
                self.assertNotIn("DIAGNOSE_REQUIRED", codes(payload))
                self.assertTrue(any("diagnosis.md exists but is unreadable" in r["detail"]
                                    for r in payload["refusals"]))
                shutil.rmtree(os.path.join(self.f.dir, "diagnosis.md"), ignore_errors=True)
                with contextlib.suppress(FileNotFoundError):
                    os.remove(os.path.join(self.f.dir, "diagnosis.md"))

    @needs_symlinks
    def test_unreadable_diagnosis_is_refused_when_not_due(self):
        self.replace("diagnosis.md", lambda p: os.symlink(os.path.join(self.tmp, "nowhere"), p))
        for phase in ("write", "review", "fixup"):
            with self.subTest(phase=phase):
                payload = self.assertRefused("DIAGNOSIS_UNREADABLE", phase=phase)
                self.assertEqual(codes(payload), ["DIAGNOSIS_UNREADABLE"])
                self.assertEqual(payload["state"]["request_changes"], 0)
        os.remove(os.path.join(self.f.dir, "diagnosis.md"))
        self.assertOk(phase="fixup")  # missing is "no diagnosis", not a refusal

    @needs_symlinks
    def test_unreadable_evidence_is_refused_when_not_due(self):
        self.replace("fable.md", lambda p: os.symlink(os.path.join(self.tmp, "nowhere"), p))
        for phase in ("write", "review", "fixup"):
            with self.subTest(phase=phase):
                payload = self.assertRefused("EVIDENCE_UNREADABLE", phase=phase)
                self.assertEqual(codes(payload), ["EVIDENCE_UNREADABLE"])
                self.assertFalse(payload["state"]["fable_astra_present"])
        os.remove(os.path.join(self.f.dir, "fable.md"))
        self.assertOk(phase="fixup")  # missing is "no evidence", not a refusal

    @needs_symlinks
    def test_dangling_evidence_is_not_evidence(self):
        for n in range(1, 4):
            self.f.review(n)
        self.replace("troubleshoot-fable.md", lambda p: os.symlink(os.path.join(self.tmp, "nowhere"), p))
        self.f.write("troubleshoot-astra.md", "Astra report\n")
        payload = self.assertRefused("FABLE_ASTRA_REQUIRED", phase="fixup", exit_code=3)
        self.assertIn("EVIDENCE_UNREADABLE", codes(payload))
        self.assertFalse(payload["state"]["fable_astra_present"])

    @needs_symlinks
    def test_input_symlink_into_the_repo_writes_nothing(self):
        for name in ("packet.md", "record.json", "invocations.txt", "diagnosis.md",
                     "troubleshoot-fable.md", "review-1.txt", "reveiw-2.txt"):
            for where in ("worktree", "git dir", "dangling in worktree"):
                with self.subTest(name=name, where=where):
                    self.setUp()
                    if name.startswith(("review", "reveiw")):
                        self.f.review(name)
                    elif name in ("diagnosis.md", "troubleshoot-fable.md"):
                        self.f.write(name, "x\n")
                    src = os.path.join(self.f.dir, name)
                    target = os.path.join(self.f.repo, *((".git",) if where == "git dir" else ()), "planted-" + name)
                    if where != "dangling in worktree":
                        shutil.copy(src, target)
                    self.replace(name, lambda p: os.symlink(target, p))
                    code, payload = self.f.run(phase="write")
                    self.assertIn("INPUT_SYMLINK_IN_REPO", codes(payload))
                    self.assertIn(code, (2, 3, 4))
                    self.assertEqual(sorted(n for n in os.listdir(self.f.dir) if n.endswith(".json")
                                            and n != "record.json"), [])

    @needs_symlinks
    def test_input_symlink_outside_the_repo_is_read(self):
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere)
        for name in ("packet.md", "record.json", "invocations.txt"):
            shutil.move(os.path.join(self.f.dir, name), os.path.join(elsewhere, name))
            os.symlink(os.path.join(elsewhere, name), os.path.join(self.f.dir, name))
        self.assertOk(phase="write")
        self.assertTrue(os.path.isfile(os.path.join(self.f.dir, "guard-state.json")))

    @needs_symlinks
    def test_symlinked_slice_dir_into_repo(self):
        inside = os.path.join(self.f.repo, "slice-copy")
        shutil.copytree(self.f.dir, inside)
        link = os.path.join(self.tmp, "link")
        os.symlink(inside, link)
        code, payload = self.f.run(phase="write", slice_dir=link)
        self.assertEqual(code, 2)
        self.assertIn("SLICE_DIR_IN_REPO", codes(payload))
        self.assertFalse(os.path.exists(os.path.join(inside, "guard-state.json")))


class UnresolvablePaths(GuardTestCase):
    """os.path.realpath may raise OSError (measured on the windows-latest runner: a symlink
    to \\\\.\\NUL is a reparse point whose realpath raises WinError 4392, which non-strict
    ntpath.realpath re-raises). Every real_path call site then refuses with a code and writes
    nothing; it never crashes and never skips the check. Simulated here on every OS by making
    realpath raise for one path."""

    @contextlib.contextmanager
    def realpath_fails(self, fails):
        """os.path.realpath raises OSError for every path `fails(path)` is true for."""
        real_realpath = os.path.realpath

        def realpath(path, *args, **kwargs):
            if fails(os.fspath(path)):
                raise OSError(22, "The data present in the reparse point buffer is invalid", os.fspath(path))
            return real_realpath(path, *args, **kwargs)
        with mock.patch.object(os.path, "realpath", realpath):
            yield

    def run_quietly(self, phase="write"):
        """(exit code, payload) of `check`, which writes guard-state.json unless it refuses
        to; nothing may reach stderr (no traceback)."""
        err = io.StringIO()
        with redirect_stderr(err):
            code, payload = self.f.run(phase=phase)
        self.assertEqual(err.getvalue(), "")
        return code, payload

    def assertNothingWritten(self, before):
        self.assertEqual(sorted(os.listdir(self.f.dir)), before)
        self.assertFalse(os.path.lexists(os.path.join(self.f.dir, "guard-state.json")))

    def test_unresolvable_input_is_refused_and_nothing_written(self):
        for name in InputHardening.CODES:
            with self.subTest(name=name):
                self.setUp()
                if name.startswith("review-"):
                    self.f.review(1)
                before = sorted(os.listdir(self.f.dir))
                with self.realpath_fails(lambda p: os.path.basename(p) == name):
                    code, payload = self.run_quietly()
                self.assertEqual(code, 2, payload["refusals"])
                self.assertEqual(payload["verdict"], "refused")
                self.assertIn("PATH_UNRESOLVABLE", codes(payload))
                self.assertIn("PATH_UNRESOLVABLE", sg.UNSAFE_TO_WRITE)
                details = [r["detail"] for r in payload["refusals"] if r["code"] == "PATH_UNRESOLVABLE"]
                self.assertEqual(len(details), 1, details)
                self.assertTrue(details[0].startswith(name), details[0])  # names the input file
                self.assertNotIn(self.f.dir, details[0])  # not the OS error's full path
                self.assertNothingWritten(before)
                # without the failure the same slice dir is accepted and written
                self.assertNotIn("PATH_UNRESOLVABLE", codes(self.run_quietly()[1]))

    @needs_symlinks
    def test_unresolvable_unreadable_input_is_also_refused_by_its_reader(self):
        """The Windows symlink to a device: realpath raises and the file cannot be opened.
        The link check refuses it, and the per-file read still refuses it with its own code."""
        for name, code_name in InputHardening.CODES.items():
            with self.subTest(name=name):
                self.setUp()
                if name.startswith("review-"):
                    self.f.review(1)
                path = os.path.join(self.f.dir, name)
                os.remove(path)
                os.symlink(os.path.join(self.tmp, "nowhere"), path)
                before = sorted(os.listdir(self.f.dir))
                with self.realpath_fails(lambda p: os.path.basename(p) == name):
                    code, payload = self.run_quietly()
                self.assertEqual(code, 2, payload["refusals"])
                self.assertIn("PATH_UNRESOLVABLE", codes(payload))
                self.assertIn(code_name, codes(payload))
                self.assertTrue(any("unreadable" in r["detail"] for r in payload["refusals"] if r["code"] == code_name))
                self.assertNothingWritten(before)

    def test_unresolvable_repo_is_repo_unreadable_and_nothing_written(self):
        repo = os.path.normcase(self.f.repo)
        before = sorted(os.listdir(self.f.dir))
        with self.realpath_fails(lambda p: os.path.normcase(p) == repo):
            code, payload = self.run_quietly()
        self.assertEqual(code, 2, payload["refusals"])
        self.assertEqual(codes(payload), ["REPO_UNREADABLE"])
        self.assertNothingWritten(before)

    def test_unresolvable_slice_dir_evaluates_and_writes_nothing(self):
        slice_dir = os.path.normcase(self.f.dir)
        before = sorted(os.listdir(self.f.dir))
        with self.realpath_fails(lambda p: os.path.normcase(p) == slice_dir), \
                mock.patch.object(sg, "evaluate", side_effect=AssertionError("evaluated")) as evaluate:
            code, payload = self.run_quietly()
        evaluate.assert_not_called()
        self.assertEqual(code, 2, payload["refusals"])
        self.assertEqual((payload["verdict"], codes(payload)), ("refused", ["PATH_UNRESOLVABLE"]))
        self.assertIsNone(payload["state"]["head_sha"])
        self.assertEqual(payload["state"]["slice"], "slice")
        self.assertNothingWritten(before)


class ChicagoDst(GuardTestCase):
    """KG-02a's UTC subtraction and label check, on 2026's two America/Chicago transitions."""

    def test_fall_back_label_selects_the_pass(self):
        cst = sg.chicago_instant("2026-11-01 01:30:00", "CST")
        cdt = sg.chicago_instant("2026-11-01 01:30:00", "CDT")
        self.assertEqual((cdt.isoformat(), cst.isoformat()), ("2026-11-01T06:30:00+00:00", "2026-11-01T07:30:00+00:00"))
        self.assertEqual((cst.astimezone(sg.CT).fold, cdt.astimezone(sg.CT).fold), (1, 0))  # CST later, CDT earlier
        self.assertEqual(sg.chicago_instant("2026-11-01 01:30:00", None), cdt)

    def test_spring_forward_boundaries(self):
        self.assertEqual(sg.chicago_instant("2026-03-08 01:59:59", "CST").isoformat(), "2026-03-08T07:59:59+00:00")
        self.assertEqual(sg.chicago_instant("2026-03-08 03:00:00", "CDT").isoformat(), "2026-03-08T08:00:00+00:00")
        self.f.write("invocations.txt", "write start 2026-03-08 01:30:00 CST\n")
        code, payload = self.f.run(now="2026-03-08T03:30:00-05:00")  # 01:30 CST -> 03:30 CDT is one real hour
        self.assertEqual((code, payload["state"]["elapsed_minutes"]), (0, 60.0))

    def test_label_disagreeing_with_the_wall_time_or_nonexistent_time(self):
        for wall, label in (("2026-11-01 00:30:00", "CST"), ("2026-11-01 02:30:00", "CDT"),
                            ("2026-03-08 01:30:00", "CDT"), ("2026-03-08 03:30:00", "CST"),
                            ("2026-03-08 02:30:00", None), ("2026-03-08 02:30:00", "CST"),
                            ("2026-03-08 02:30:00", "CDT")):
            with self.subTest(wall=wall, label=label):
                with self.assertRaises(ValueError):
                    sg.chicago_instant(wall, label)
                self.f.write("invocations.txt", f"write start {wall}{' ' + label if label else ''}\n")
                self.assertRefused("INVOCATIONS_UNPARSEABLE", phase="write")


class InvocationDialects(GuardTestCase):
    def test_historical_dialects_are_deferred_and_still_refused(self):
        """KG-02c item 7 is deferred: old AW lines stay unknown, so the whitelist still refuses them."""
        for line in ("commit bf3df82 KG-01 writer", "pc gate ok", "pc gate 2026-12-01 20:05:00",
                     "review 1 verdict: Request changes", "review 2 verdict: Approve"):
            with self.subTest(line=line):
                self.f.write("invocations.txt", WRITE_START + line + "\n")
                self.assertRefused("INVOCATIONS_UNPARSEABLE", phase="review")


class Portability(GuardTestCase):
    """Windows portability, checked on every platform: no POSIX-only os attribute is
    required, and the bytes read and written are the same everywhere."""

    POSIX_ONLY = ("O_NONBLOCK", "O_CLOEXEC", "mkfifo", "fchmod")  # absent on Windows (fchmod: < 3.13)

    def test_read_text_without_posix_open_flags(self):
        """No O_NONBLOCK / O_CLOEXEC (Windows): a regular file is still read; a directory, a
        device and a dangling symlink are still refused; nothing at the path is still None."""
        regular = os.path.join(self.tmp, "regular.md")
        with open(regular, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("text é\n")
        directory = os.path.join(self.tmp, "a-directory")
        os.mkdir(directory)
        device = os.path.join(self.tmp, "device.md")
        dangling = os.path.join(self.tmp, "dangling.md")
        if can_symlink():  # else only their subtests are skipped (D-010)
            device_symlink(device)
            os.symlink(os.path.join(self.tmp, "nowhere"), dangling)
        with without_os("O_NONBLOCK", "O_CLOEXEC"):
            self.assertFalse(hasattr(os, "O_NONBLOCK") or hasattr(os, "O_CLOEXEC"))
            self.assertEqual(sg.read_text(regular), "text é\n")
            self.assertIsNone(sg.read_text(os.path.join(self.tmp, "absent.md")))
            for path in (directory, device, dangling):
                with self.subTest(path=os.path.basename(path)):
                    if path != directory:
                        require_symlinks(self)
                    with self.assertRaisesRegex(ValueError, "exists but is unreadable"):
                        sg.read_text(path)

    def test_guard_runs_without_posix_only_os_functions(self):
        """The whole check, its reads and its guard-state.json write, on an os without
        O_NONBLOCK, O_CLOEXEC, mkfifo or fchmod, as with CPython 3.12 on Windows."""
        self.f.review(1, verdict="Approve")
        with without_os(*self.POSIX_ONLY):
            st = self.assertOk(phase="review")
            self.assertEqual([r["verdict"] for r in st["reviews"]], ["Approve"])
            with open(os.path.join(self.f.dir, "guard-state.json"), encoding="utf-8") as fh:
                self.assertEqual(json.load(fh)["verdict"], "ok")
            os.remove(os.path.join(self.f.dir, "packet.md"))
            os.mkdir(os.path.join(self.f.dir, "packet.md"))
            payload = self.assertRefused("NO_PACKET", phase="write")
            self.assertTrue(any("packet.md exists but is unreadable" in r["detail"] for r in payload["refusals"]))

    def test_open_flags(self):
        """POSIX: O_NONBLOCK (a FIFO is refused, never waited on) and O_CLOEXEC, as before.
        Windows: O_BINARY (no CRT text-mode translation) and O_NOINHERIT."""
        names = ("O_BINARY", "O_NOINHERIT") if WINDOWS else ("O_NONBLOCK", "O_CLOEXEC")
        expected = os.O_RDONLY
        for name in names:
            expected |= getattr(os, name)
        seen, real_open = [], os.open

        def spy(path, flags, *args, **kwargs):
            seen.append(flags)
            return real_open(path, flags, *args, **kwargs)

        with mock.patch.object(os, "open", spy):
            self.assertIn("## Goal", sg.read_text(os.path.join(self.f.dir, "packet.md")))
        self.assertEqual(seen, [expected])

    def test_read_text_is_the_files_bytes(self):
        """Decoded from the file's own bytes, as on POSIX: a Windows CRT text-mode fd would end
        the text at Ctrl-Z (0x1a). Universal newlines (the text layer's) are unchanged."""
        path = os.path.join(self.tmp, "ctrl-z.md")
        with open(path, "wb") as fh:
            fh.write(b"a\x1ab\r\nc\rd\n\xc3\xa9\n")
        self.assertEqual(sg.read_text(path), "a\x1ab\nc\nd\né\n")

    def test_guard_state_is_lf_utf8(self):
        """guard-state.json is LF-only UTF-8 JSON on every platform (no CRLF on Windows);
        on POSIX its mode is still 0644."""
        self.assertOk(phase="write")
        path = os.path.join(self.f.dir, "guard-state.json")
        with open(path, "rb") as fh:
            data = fh.read()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"}\n"))
        self.assertEqual(json.loads(data.decode("utf-8"))["verdict"], "ok")
        if not WINDOWS:  # Windows has no mode bits beyond the read-only flag
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o644)

    def test_non_ascii_repo_path_outside_utf8_mode(self):
        """git prints paths as UTF-8; the guard decodes them as UTF-8, not in the locale's code
        page (cp1252 on Windows without UTF-8 mode), so a slice dir inside a repo whose path
        is not ASCII is still caught, and an outside one still passes."""
        f = Fixture(os.path.join(self.tmp, "dépôt"))
        inside = os.path.join(f.repo, "slices", "T-1")
        shutil.copytree(f.dir, inside)
        script = os.path.join(ROOT, "scripts", "slice_guard.py")
        env = dict(CHILD_ENV, PYTHONUTF8="0")
        for slice_dir, verdict in ((inside, "refused"), (f.dir, "ok")):
            with self.subTest(slice_dir=slice_dir):
                proc = subprocess.run([sys.executable, "-B", script, "state", "--slice-dir", slice_dir, "--repo", f.repo,
                                       "--phase", "write", "--now", NOW, "--json"],
                                      capture_output=True, text=True, encoding="utf-8", env=env)
                payload = json.loads(proc.stdout)
                self.assertEqual(payload["verdict"], verdict, payload["refusals"])
                self.assertEqual("SLICE_DIR_IN_REPO" in codes(payload), verdict == "refused")

    def test_read_text_refuses_a_character_device(self):
        """The null device itself (/dev/null; NUL on Windows): it is there and opens, but it is
        not a regular file, so it is refused like a FIFO, with or without the POSIX flags."""
        self.assertTrue(os.path.lexists(os.devnull))
        self.assertTrue(stat.S_ISCHR(os.stat(os.devnull).st_mode))
        for names in ((), ("O_NONBLOCK", "O_CLOEXEC")):
            with self.subTest(without=names), without_os(*names), \
                    self.assertRaisesRegex(ValueError, "exists but is unreadable"):
                sg.read_text(os.devnull)

    def test_git_output_is_decoded_like_file_names(self):
        """git prints paths as bytes. They are decoded like os.listdir decodes names: UTF-8 on
        Windows (git prints UTF-8 there); on POSIX the file system encoding with
        surrogateescape, so bytes that are not UTF-8 never raise and still name the same path
        (os.fsencode gives the bytes back). Review 1 finding 1."""
        raw = "C:/Users/dépôt/repo\n".encode("utf-8") if WINDOWS else b"/tmp/d\xe9p\xf4t/repo\n"
        done = subprocess.CompletedProcess(["git"], 0, stdout=raw, stderr=b"")
        with mock.patch.object(sg.subprocess, "run", return_value=done):
            rc, out = sg.git(self.f.repo, "rev-parse", "--show-toplevel")
        self.assertEqual((rc, out), (0, os.fsdecode(raw.strip())))
        self.assertEqual(os.fsencode(out), raw.strip())

    def test_repo_path_that_is_not_utf8(self):
        """POSIX: a repo path whose bytes are not UTF-8 (made under a Latin-1 locale, say) is a
        path like any other: a slice dir inside it is SLICE_DIR_IN_REPO, one outside is ok, and
        the guard never crashes on git's output. Windows names are UTF-16 and cannot hold such
        bytes; there the closest real name is used (non-ASCII, which git prints as UTF-8)."""
        f = Fixture(os.path.join(self.tmp, "dépôt" if WINDOWS else os.fsdecode(b"d\xe9p\xf4t")))
        inside = os.path.join(f.repo, "slices", "T-1")
        shutil.copytree(f.dir, inside)
        for slice_dir, verdict in ((inside, "refused"), (f.dir, "ok")):
            with self.subTest(slice_dir=slice_dir):
                code, payload = f.run(phase="write", slice_dir=slice_dir, command="state")
                self.assertEqual(payload["verdict"], verdict, payload["refusals"])
                self.assertEqual("SLICE_DIR_IN_REPO" in codes(payload), verdict == "refused")

    @needs_symlinks
    def test_dangling_link_spelled_differently_is_still_in_the_repo(self):
        """Windows (run 47196392627): realpath of a dangling symlink keeps the 8.3 short name of
        the temp dir (C:\\Users\\RUNNER~1\\...), realpath of the existing repo expands it
        (C:\\Users\\runneradmin\\...), so a dangling link into the worktree was not seen as
        inside it and was read as absent: the guard failed open. Simulated on every platform:
        realpath spells a path that does not exist through another name (a symlink) of the
        same directory. The link must still be INPUT_SYMLINK_IN_REPO."""
        real_realpath = os.path.realpath
        for name, code in (("packet.md", "NO_PACKET"), ("record.json", "RECORD_UNREADABLE")):
            with self.subTest(name=name):
                self.setUp()
                real_tmp, real_repo = real_realpath(self.tmp), real_realpath(self.f.repo)
                short = os.path.join(self.tmp, "short")  # another name of the temp dir
                os.symlink(real_tmp, short, target_is_directory=True)

                def short_for_missing(path, *args, **kwargs):
                    out = real_realpath(path, *args, **kwargs)
                    if not os.path.exists(out) and out.startswith(real_tmp + os.sep):
                        out = short + out[len(real_tmp):]
                    return out

                link = os.path.join(self.f.dir, name)
                os.remove(link)
                os.symlink(os.path.join(self.f.repo, "planted-" + name), link)
                with mock.patch.object(os.path, "realpath", short_for_missing):
                    # the condition exists: the link's realpath is not spelled under the repo's
                    self.assertFalse(os.path.realpath(link).startswith(real_repo + os.sep))
                    exit_code, payload = self.f.run(phase="write")
                self.assertIn("INPUT_SYMLINK_IN_REPO", codes(payload))
                self.assertIn(code, codes(payload))  # still unreadable, never absent
                self.assertEqual(exit_code, 2)
                self.assertFalse(os.path.exists(os.path.join(self.f.dir, "guard-state.json")))

    def test_real_path_resolves_the_part_that_exists(self):
        """real_path: the deepest existing ancestor through realpath, the missing rest appended.
        On POSIX that is exactly os.path.realpath; on every platform the result is inside the
        realpath of the directory it is under, however the input was spelled."""
        real_tmp = sg.real_path(self.tmp)
        dangling = os.path.join(self.tmp, "dangling")
        loop = os.path.join(self.tmp, "loop")
        if can_symlink():  # else only their subtests are skipped (D-010)
            os.symlink(os.path.join(self.f.repo, "nowhere", "deeper.md"), dangling)
            os.symlink(loop, loop)
        for path in (self.f.repo, os.path.join(self.f.dir, "packet.md"), dangling, loop,
                     os.path.join(self.tmp, "missing", "a", "b.md"), os.path.join(self.f.repo, ".", "x", "..", "y")):
            with self.subTest(path=path):
                if path in (dangling, loop):
                    require_symlinks(self)
                self.assertTrue(sg.is_within(sg.real_path(path), real_tmp))
                if not WINDOWS:
                    self.assertEqual(sg.real_path(path), os.path.realpath(path))
        with self.subTest(path=dangling, within="repo"):
            require_symlinks(self)
            self.assertTrue(sg.is_within(sg.real_path(dangling), sg.real_path(self.f.repo)))

    def test_is_within_compares_as_the_platform_does(self):
        """Windows paths are compared case-insensitively and with either separator
        (os.path.normcase); POSIX paths exactly, as before."""
        with mock.patch.object(os, "path", ntpath), mock.patch.object(os, "sep", "\\"):
            self.assertTrue(sg.is_within(r"C:\Users\RunnerAdmin\T\repo\x.md", r"c:\users\runneradmin\t\repo"))
            self.assertTrue(sg.is_within("C:/Users/a/repo/x.md", "C:\\Users\\a\\Repo\\"))
            self.assertFalse(sg.is_within(r"C:\Users\a\repo2\x.md", r"C:\Users\a\repo"))
        with mock.patch.object(os, "path", posixpath), mock.patch.object(os, "sep", "/"):
            self.assertTrue(sg.is_within("/t/repo/x.md", "/t/repo"))
            self.assertTrue(sg.is_within("/t/repo", "/t/repo"))
            self.assertTrue(sg.is_within("/t/repo/x.md", "/"))
            self.assertFalse(sg.is_within("/t/Repo/x.md", "/t/repo"))
            self.assertFalse(sg.is_within("/t/repo2/x.md", "/t/repo"))

    def test_rmtree_removes_read_only_files(self):
        """Test cleanup: git's read-only .git/objects files (and any read-only file) go, on
        Windows too, where a read-only file cannot be unlinked."""
        objects = os.path.join(self.f.repo, ".git", "objects")
        read_only = [os.path.join(d, n) for d, _, names in os.walk(objects) for n in names
                     if not os.stat(os.path.join(d, n)).st_mode & stat.S_IWRITE]
        self.assertTrue(read_only)  # the fixture's commits are there, read-only
        other = os.path.join(self.tmp, "other")
        os.mkdir(other)
        with open(os.path.join(other, "read-only.txt"), "wb") as fh:
            fh.write(b"x")
        os.chmod(os.path.join(other, "read-only.txt"), stat.S_IREAD)
        for tree in (self.f.repo, other):
            rmtree(tree)
            self.assertFalse(os.path.lexists(tree))


if __name__ == "__main__":
    unittest.main()
