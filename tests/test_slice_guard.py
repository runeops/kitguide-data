"""KG-02a: scripts/slice_guard.py (D-015 churn guard core). Temp git repos and slice
folders only; no network, never reads runs/ or another worktree."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import slice_guard as sg  # noqa: E402

NOW = "2026-12-01T20:30:00-06:00"        # 30 min after the fixture's write start
WRITE_START = "write start 2026-12-01 20:00:00 CST HEAD=8c05afa\n"
OVERRIDE = {"approved_by": "Nathan", "approved_at": "2026-12-01T20:10:00-06:00",
            "extra_reviews": 2, "extra_minutes": 30}


class Fixture:
    """A temp git repo (base + one candidate commit) and a slice folder outside it."""

    def __init__(self, tmp):
        self.repo = os.path.join(tmp, "repo")
        self.dir = os.path.join(tmp, "slice")
        os.makedirs(self.repo)
        os.makedirs(self.dir)
        self.git("init", "-q", "-b", "main")
        self.base = self.commit("base")
        self.cand = self.commit("work")
        self.record = {"slice_id": "T-1", "base_sha": self.base, "review_findings": []}
        self.save_record()
        self.write("invocations.txt", "preflight ok\n" + WRITE_START)

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        cmd = ["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
               "-c", "commit.gpgsign=false", *args]
        return subprocess.run(cmd, check=True, capture_output=True, text=True, env=env).stdout.strip()

    def commit(self, name):
        with open(os.path.join(self.repo, name + ".txt"), "w", encoding="utf-8") as fh:
            fh.write(name + "\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", name)
        return self.git("rev-parse", "HEAD")

    def write(self, name, text):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as fh:
            fh.write(text)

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

    def run(self, phase="review", now=NOW, slice_dir=None, repo=None):
        argv = ["check", "--slice-dir", slice_dir or self.dir, "--repo", repo or self.repo,
                "--phase", phase, "--json"] + (["--now", now] if now else [])
        out = io.StringIO()
        with redirect_stdout(out):
            code = sg.main(argv)
        return code, json.loads(out.getvalue())


def codes(payload):
    return [r["code"] for r in payload["refusals"]]


class GuardTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="slice-guard-")
        self.addCleanup(shutil.rmtree, self.tmp)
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
        self.f.review(3, text=f"Reviewed: {self.f.base}..{self.f.cand}\n> verdict: request CHANGES\n", record=False)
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
        proc = subprocess.run(base, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("verdict ok (exit 0)", proc.stdout)
        proc = subprocess.run(base + ["--json"], capture_output=True, text=True)
        self.assertEqual(json.loads(proc.stdout)["verdict"], "ok")

    def test_bad_cli_arguments_exit_2(self):
        for argv in (["--phase", "push"], ["--phase", "write", "--now", "2026-12-01T20:00:00"],
                     ["--phase", "write", "--now", "yesterday"]):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                sg.main(["check", "--slice-dir", self.f.dir, "--repo", self.f.repo, *argv])
            self.assertEqual(caught.exception.code, 2)


class Reviews(GuardTestCase):
    def test_bad_names_and_duplicate_numbers(self):
        near_misses = ("review_1.txt", "review1.txt", "review 1.txt", "reviews-1.txt", "review-1.md",
                       "review-1.txt.bak", "review.txt", "REVIEW-1.txt")
        for names in (["review-abc.txt"], ["Review-1.TXT"], ["review-1.txt", "review-01.txt"],
                      *([n] for n in near_misses)):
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
        bad = {
            "no reviewed line": "Verdict: Approve\n",
            "unknown sha": f"reviewed: {self.f.base}..{'0' * 40}\nVerdict: Approve\n",
            "not a range": f"reviewed: {self.f.cand}\nVerdict: Approve\n",
            "two ranges": f"reviewed: {self.f.base}..{self.f.cand}\nreviewed: {self.f.cand}..{self.f.base}\n"
                          "Verdict: Approve\n",
        }
        valid = f"reviewed: {self.f.base}..{self.f.cand}\n"
        for near in (f"**Reviewed:** {self.f.cand}..{self.f.base}", f"reviewed {self.f.cand}..{self.f.base}",
                     f"Reviewed - {self.f.cand}..{self.f.base}", f"review: {self.f.cand}..{self.f.base}",
                     f"- reviewed: {self.f.base}..{self.f.cand}", f"Reviewed_: {self.f.base}..{self.f.cand}"):
            bad[f"near-miss {near!r}"] = valid + near + "\nVerdict: Approve\n"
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
        self.assertIn("DIAGNOSE_REQUIRED", codes(payload))
        self.assertEqual(payload["state"]["file_request_changes"], 3)

    def test_near_miss_verdicts_are_no_verdict(self):
        """KG-02a review 1 F2: `App_rove` normalised to Approve. Inner characters must match."""
        for n, verdict in enumerate(("App_rove", "Request_changes", "Re*quest changes", "Appr**ove",
                                     "Approve..", "Request  changes", "Approved", "_Approve_ x"), 1):
            self.f.review(n, text=f"reviewed: {self.f.base}..{self.f.cand}\nVerdict: {verdict}\n", record=False)
            self.f.record["review_findings"].append({"verdict": "Request changes", "candidate_sha": self.f.cand})
        self.f.save_record()
        payload = self.assertRefused("REVIEW_UNPARSEABLE", phase="write", exit_code=4)
        self.assertEqual(payload["state"]["file_request_changes"], 8)
        self.assertEqual(codes(payload).count("REVIEW_UNPARSEABLE"), 8)

    def test_emphasis_around_verdicts_is_tolerated(self):
        for n, verdict in enumerate(("**Approve**", "_Request changes_.", "**Approve.**", " __approve__ "), 1):
            self.f.review(n, text=f"reviewed: {self.f.base}..{self.f.cand}\n**Verdict:** {verdict}\n", record=False)
            self.f.record["review_findings"].append({"verbatim": f"review-{n}.txt", "verdict": verdict,
                                                     "candidate_sha": self.f.cand})
        self.f.save_record()
        st = self.assertOk()
        self.assertEqual([r["verdict"] for r in st["reviews"]], ["Approve", "Request changes", "Approve", "Approve"])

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

    def test_prose_is_not_a_key_line(self):
        self.f.review(1, verdict="Approve", text=f"Reviewed the supplied diff.\nReview was read-only.\n"
                      f"reviewed: {self.f.base}..{self.f.cand}\nThe verdict parser is fine.\nVerdict: Approve\n")
        self.assertOk()

    def test_last_verdict_line_wins(self):
        self.f.review(1, text=f"reviewed: {self.f.base}..{self.f.cand}\nVerdict: Approve\n\nVerdict: Request changes\n",
                      record=False)
        self.f.record["review_findings"] = [{"verbatim": "review-1.txt", "verdict": "Approve",
                                             "candidate_sha": self.f.cand}]
        self.f.save_record()
        payload = self.assertRefused("RECORD_REVIEW_MISMATCH")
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
        payload = self.assertRefused("RECORD_REVIEW_MISMATCH", exit_code=4)
        self.assertIn("HARD_STOP", codes(payload))
        st = payload["state"]
        self.assertEqual((st["file_request_changes"], st["record_request_changes"], st["request_changes"]), (4, 5, 5))

    def test_record_entries_without_verbatim_still_count(self):
        for n in range(1, 4):
            self.f.review(n, verdict="Approve", record=False)
            self.f.record["review_findings"].append({"verdict": "Request changes", "candidate_sha": self.f.cand[:7]})
        self.f.save_record()
        payload = self.assertRefused("DIAGNOSE_REQUIRED", phase="write", exit_code=3)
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

    def test_near_miss_write_start_is_refused_not_ignored(self):
        """KG-02a review 1 F1: `write-start ...` was ignored, so the 90-minute clock vanished."""
        for line in ("write-start 2026-12-01 18:00:00", "write_start 2026-12-01 18:00:00",
                     "writestart 2026-12-01 18:00:00", "Write  Start 2026-12-01 18:00:00",
                     "WRITE START 2026-12-01 18:00:00", "- write start 2026-12-01 18:00:00",
                     "writer start 2026-12-01 18:00:00", "write: start 2026-12-01 18:00:00"):
            for phase in sg.PHASES:
                with self.subTest(line=line, phase=phase):
                    self.f.write("invocations.txt", "preflight ok\n" + line + "\n")
                    payload = self.assertRefused("INVOCATIONS_UNPARSEABLE", phase=phase)
                    self.assertIn(repr(line), payload["refusals"][0]["detail"])

    def test_other_write_lines_are_not_write_starts(self):
        self.f.write("invocations.txt", WRITE_START + "write exit=0 20:20:00 HEAD=bf3df82\n"
                     "writer pass1 begin\nrewrite start 2026-12-01 18:00:00\n")
        self.assertEqual(self.assertOk()["elapsed_minutes"], 30.0)

    def test_write_phase_after_a_review_needs_a_write_start(self):
        for logged in ("review 1 bf3df82 start 2026-12-01 20:30:00 CST", "fixup1 start 2026-12-01 20:30:00 CST",
                       "Fix-up 2 start", "review 1 verdict: Request changes",
                       "write exit=0 23:35:56 HEAD=bf3df82", "write committed bf3df82", "fixup1 exit=0"):
            with self.subTest(logged=logged):
                self.f.write("invocations.txt", f"preflight ok\n{logged}\n")
                payload = self.assertRefused("WRITE_START_MISSING", phase="write")
                self.assertIn("a write already ran", payload["refusals"][0]["detail"])

    def test_write_exit_alone_needs_a_write_start(self):
        """KG-02a review 2 F1: `write exit=0` alone ran the write phase with no clock."""
        self.f.write("invocations.txt", "write exit=0 23:35:56 HEAD=bf3df82\n")
        self.assertRefused("WRITE_START_MISSING", phase="write")

    def test_accepted_write_start_forms(self):
        for line in ("write start 2026-12-01 20:00:00", "write start 2026-12-01 20:00:00 CST",
                     "write start 2026-12-01 20:00:00 HEAD=8c05afab59753eb220de8a7cea57ebcd3182f072"):
            with self.subTest(line=line):
                self.f.write("invocations.txt", line + "\n")
                self.assertEqual(self.assertOk()["elapsed_minutes"], 30.0)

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
        payload = self.assertRefused("HARD_STOP", now="2026-11-01T01:30:00-06:00", exit_code=4)
        self.assertEqual(payload["state"]["elapsed_minutes"], 120.0)


class D015(GuardTestCase):
    def test_diagnose_at_three_request_changes(self):
        for n in range(1, 4):
            self.f.review(n)
        for phase in ("write", "fixup"):
            self.assertRefused("DIAGNOSE_REQUIRED", phase=phase, exit_code=3)
        self.assertOk(phase="review")  # diagnose is not a review-phase gate
        self.f.write("diagnosis.md", "  \n")  # empty does not count
        self.assertRefused("DIAGNOSE_REQUIRED", phase="fixup", exit_code=3)
        self.f.write("diagnosis.md", "Root cause: ...\n")
        self.assertOk(phase="fixup")

    def test_hard_stop_at_five_request_changes_writes_card(self):
        for n in range(1, 6):
            self.f.review(n)
        self.f.write("diagnosis.md", "why\n")
        for phase in sg.PHASES:
            with self.subTest(phase=phase):
                with contextlib.suppress(FileNotFoundError):
                    os.remove(self.card_path())
                payload = self.assertRefused("HARD_STOP", phase=phase, exit_code=4)
                self.assertEqual(payload["verdict"], "hard_stop")
                with open(self.card_path(), encoding="utf-8") as fh:
                    card = json.load(fh)
                self.assertEqual([o["id"] for o in card["options"]], ["split", "descope", "continue"])
                self.assertEqual(card["request_changes"], 5)

    def test_hard_stop_at_ninety_minutes(self):
        self.assertOk(phase="write", now="2026-12-01T21:29:59-06:00")
        payload = self.assertRefused("HARD_STOP", phase="write", now="2026-12-01T21:30:00-06:00", exit_code=4)
        self.assertEqual(payload["state"]["elapsed_minutes"], 90.0)

    def test_hard_stop_beats_other_refusals(self):
        for n in range(1, 6):
            self.f.review(n)
        self.f.record["review_findings"].append(None)
        self.f.save_record()
        payload = self.assertRefused("HARD_STOP", phase="fixup", exit_code=4)
        self.assertTrue({"RECORD_REVIEW_MISMATCH", "DIAGNOSE_REQUIRED"} <= set(codes(payload)))


class Override(GuardTestCase):
    def test_approved_override_raises_limits(self):
        for n in range(1, 6):
            self.f.review(n)
        self.f.write("diagnosis.md", "why\n")
        self.f.record["churn_override"] = OVERRIDE
        self.f.save_record()
        st = self.assertOk(phase="fixup", now="2026-12-01T21:59:00-06:00")  # 119 min, limit 120
        self.assertEqual((st["request_changes_limit"], st["minutes_limit"]), (7, 120))
        self.assertIn("approved by Nathan", st["override"])
        self.assertRefused("HARD_STOP", phase="fixup", now="2026-12-01T22:00:00-06:00", exit_code=4)
        self.f.review(6)
        self.f.review(7)
        self.assertRefused("HARD_STOP", phase="fixup", exit_code=4)

    def test_override_without_approved_by_is_ignored_and_reported(self):
        for n in range(1, 6):
            self.f.review(n)
        self.f.record["churn_override"] = {k: v for k, v in OVERRIDE.items() if k != "approved_by"}
        self.f.save_record()
        payload = self.assertRefused("HARD_STOP", exit_code=4)
        self.assertIn("ignored", payload["state"]["override"])
        self.assertNotIn("OVERRIDE_INVALID", codes(payload))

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

    def test_slice_dir_in_repo_with_hard_stop_still_writes_nothing(self):
        for n in range(1, 6):
            self.f.review(n)
        slice_dir = os.path.join(self.f.repo, "slices", "T-1")
        shutil.copytree(self.f.dir, slice_dir)
        code, payload = self.f.run(slice_dir=slice_dir)
        self.assertEqual(code, 4)
        self.assertIn("SLICE_DIR_IN_REPO", codes(payload))
        self.assertFalse(os.path.exists(os.path.join(slice_dir, "guard-state.json")))
        self.assertFalse(os.path.exists(os.path.join(slice_dir, "hard-stop-card.json")))

    def test_output_link_is_replaced_not_written_through(self):
        target = os.path.join(self.f.repo, "base.txt")
        os.symlink(target, os.path.join(self.f.dir, "guard-state.json"))
        os.link(target, os.path.join(self.f.dir, "hard-stop-card.json"))
        self.f.write("invocations.txt", "write start 2026-12-01 18:00:00\n")  # 150 min: hard stop
        self.assertRefused("HARD_STOP", phase="write", exit_code=4)
        with open(target, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "base\n")
        self.assertFalse(os.path.islink(os.path.join(self.f.dir, "guard-state.json")))
        self.assertEqual(self.f.git("status", "--porcelain", "--untracked-files=all"), "")

    def test_repo_unreadable_writes_nothing(self):
        not_repo = os.path.join(self.tmp, "not-a-repo")
        os.makedirs(not_repo)
        code, payload = self.f.run(repo=not_repo)
        self.assertEqual((code, codes(payload)), (2, ["REPO_UNREADABLE"]))
        self.assertFalse(os.path.exists(os.path.join(self.f.dir, "guard-state.json")))


if __name__ == "__main__":
    unittest.main()
