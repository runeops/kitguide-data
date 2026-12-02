#!/usr/bin/env python3
"""Slice guard. KG-02a: enforce D-015 (the churn budget) from a slice's own files, so an
orchestrator cannot keep a churning slice going on self-report. KG-02b: compute the
slice's git state, compare record.json SHAs and the last review with it, and gate pushes.

    python3 scripts/slice_guard.py check|state --slice-dir DIR --repo WORKTREE
        --phase write|review|fixup|push [--now ISO-with-offset] [--json]

`check` writes guard-state.json (and hard-stop-card.json on a hard stop) in the slice
dir; `state` evaluates exactly the same and writes nothing. D-015: 3 Request changes and
no non-empty diagnosis.md -> diagnose (write/fixup); 5 Request changes or 90 minutes since
write start -> hard stop (every phase), limits raised only by an approved record.json
churn_override. Fail closed: input the guard cannot read exactly is a coded refusal,
never "absent". Record SHAs are only compared with SHAs computed from git, never used as
truth. git is only asked READ_ONLY_GIT verbs. Stdlib only, Python >= 3.11, no network.

Exit codes: 0 ok, 2 refused, 3 DIAGNOSE_REQUIRED, 4 HARD_STOP (hard stop wins).
Refusal codes (exit 2; each check's docstring has the details):
  REPO_UNREADABLE          a git query the state depends on failed (any nonzero exit except
                           rev-parse 1 = unknown SHA and merge-base 1 = not an ancestor), or
                           --repo has no HEAD commit; every phase, nothing evaluated or written
  SLICE_DIR_IN_REPO        slice dir inside the repo worktree or its git dir; nothing written
  NO_PACKET                packet.md missing or unreadable
  BASE_UNRESOLVED          packet.md has no single `Base SHA:` field value starting with a 7-40
                           hex SHA that names exactly one commit in --repo
  BASE_NOT_ANCESTOR        the packet base is not an ancestor of (or equal to) HEAD
  REVIEW_UNPARSEABLE       a review file not named review-<N>.txt (any `.txt` whose leading
                           letters are `review...` in any case, or a near typo such as `reveiw`),
                           a duplicate N, unreadable, not exactly header-first / verdict-last
                           (see parse_review), or a reviewed range that is empty
                           (base == candidate) or whose base is not an ancestor of its candidate
  HISTORY_REWRITTEN        a review of <packet base>..<candidate> whose candidate is neither
                           HEAD nor an ancestor of HEAD
  RECORD_UNREADABLE        record.json missing, unreadable, not a strict JSON object
  RECORD_REVIEW_MISMATCH   review_findings not a list, a null/malformed entry, a candidate_sha
                           that is no commit in --repo, a verbatim entry that disagrees with
                           its review file, or entries != files
  RECORD_BASE_MISMATCH     record base_sha present but not the packet base commit
  RECORD_CANDIDATE_MISMATCH  review/fixup/push: record candidate_sha missing, null or not HEAD
  RECORD_REVIEWED_UNAPPROVED record reviewed_sha present and not null, but no Approve review
                           of exactly <packet base>..<reviewed_sha>
  INVOCATIONS_UNPARSEABLE  invocations.txt unreadable, a non-empty line that fits no
                           INVOCATION_LINES grammar, a date that is no real America/Chicago
                           time or has the wrong CST/CDT label, or a write start after --now
  WRITE_START_MISSING      no write start in review/fixup/push, or in write once a review file
                           exists or any line but `preflight ...` / `# ...` is logged
  OVERRIDE_INVALID         churn_override present but malformed (no approved_by: ignored)
  DIRTY_TREE               push: `git status --porcelain --untracked-files=all` is not empty
  PUSH_NOT_APPROVED        push: the last review by N is not Approve of exactly
                           <packet base>..HEAD (a review of any other base never approves HEAD)
  TESTED_SHA_MISMATCH      push: record tested_sha missing, null, or not HEAD
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

CT = ZoneInfo("America/Chicago")
UTC = timezone.utc
PHASES = ("write", "review", "fixup", "push")
CANDIDATE_PHASES = ("review", "fixup", "push")  # record candidate_sha must be HEAD
READ_ONLY_GIT = frozenset({"rev-parse", "merge-base", "status", "rev-list", "cat-file"})
EXIT_OK, EXIT_REFUSED, EXIT_DIAGNOSE, EXIT_HARD_STOP = 0, 2, 3, 4

# D-015 churn budget.
DIAGNOSE_AT_REQUEST_CHANGES = 3
HARD_STOP_REQUEST_CHANGES = 5
HARD_STOP_MINUTES = 90
DIAGNOSE_PHASES = ("write", "fixup")

APPROVE, REQUEST_CHANGES = "Approve", "Request changes"
VERDICTS = {"approve": APPROVE, "request changes": REQUEST_CHANGES}
# Whitelists, not "looks-like" matching: our own scripts write these files, so every line
# the guard reads must fullmatch an exact grammar or it is refused.
H = r"[0-9a-fA-F]{7,40}"
SHA = re.compile(H)
REVIEW_NAME = re.compile(r"review-(\d{1,6})\.txt")      # the only valid review file name
# packet.md `Base SHA:` field (`- Base SHA: <sha> (note)`, `**Base SHA:** <sha>`); the
# value must start with the SHA.
BASE_FIELD = re.compile(r"[\s*-]*\**base sha\**\s*:\**\s*(.*?)\s*", re.I)
BASE_VALUE = re.compile(rf"[`*]*({H})(?![0-9A-Za-z])")
REVIEWED_HEADER = re.compile(rf"reviewed: ({H})\.\.({H})")
REVIEWED_ANY = re.compile(r"\s*reviewed\s*:.*", re.I)  # no second header, not even a copy
# Verdict: Approve | Request changes, any case; balanced **, __ or _ around the label, the
# value and/or the whole line; an optional leading `> `; at most one `.` (after the value).
EMPH, ONE_DOT = r"\*\*|__|_", r"(?!.*\..*\.)"
VALUE = rf"(?P<v>{EMPH})?(?P<verdict>approve|request changes)\.?(?(v)(?P=v))\.?"
VERDICT_VALUE = re.compile(ONE_DOT + VALUE, re.I)  # record.json entry verdicts
VERDICT_LINE = re.compile(rf"{ONE_DOT}(?:> )?(?P<w>{EMPH})?(?P<l>{EMPH})?verdict(?P<c>:)?(?(l)(?P=l))(?(c)|:)"
                          rf" {VALUE}(?(w)(?P=w))\.?", re.I)
# invocations.txt: D is a Chicago wall time with an optional CST|CDT label (checked by
# chicago_instant), T a time of day, N an optional ` (note)`. `# ...` lines are notes.
D = r"(?P<d>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?: (?P<z>CST|CDT))?"
T, N, HEAD = r" (?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d", r"(?: \(.*\))?", rf"(?: HEAD={H})?"
INVOCATION_LINES = {kind: re.compile(grammar) for kind, grammar in {
    "write start": rf"write start {D}{HEAD}",
    "fixup start": rf"fixup\d+ start {D}{HEAD}{N}",
    "writer exit": rf"(?:write|fixup\d+) exit=\d+{T}{HEAD}{N}",
    "writer committed": rf"(?:write|fixup\d+) committed {H}(?:{T})?{N}",
    "review start": rf"review \d+ {H} start {D}{N}",
    "review exit": rf"review \d+ exit=\d+{T}{N}",
    "preflight": rf"preflight ok|preflight {D}(?: .*)?",
    "note": r"# .*",
}.items()}
NOT_A_WRITE = ("preflight", "note")  # every other line proves a write already ran
UNSAFE_TO_WRITE = frozenset({"REPO_UNREADABLE", "SLICE_DIR_IN_REPO"})


@dataclass
class Refusal:
    code: str
    detail: str


@dataclass
class Review:
    file: str
    base_sha: str | None = None
    candidate_sha: str | None = None
    verdict: str | None = None
    range_ok: bool = False    # base..candidate resolved, non-empty, base an ancestor of candidate


@dataclass
class State:
    slice: str
    phase: str
    now: str
    head_sha: str | None = None          # every SHA below is computed from git, never from record.json
    branch: str | None = None            # None when HEAD is detached
    dirty: bool | None = None            # untracked files count
    base_sha: str | None = None          # packet Base SHA, resolved to a full commit
    base_is_ancestor: bool | None = None
    commits_since_base: int | None = None
    last_verdict: str | None = None      # of the last review by N
    approve_on_head: bool = False        # last review is Approve of exactly <packet base>..HEAD
    reviews: list[Review] = field(default_factory=list)
    file_request_changes: int = 0
    record_request_changes: int = 0
    request_changes: int = 0          # D-015 count: max(file, record)
    diagnosis_present: bool = False
    write_start: str | None = None
    elapsed_minutes: float | None = None
    override: str = "none"
    request_changes_limit: int = HARD_STOP_REQUEST_CHANGES
    minutes_limit: int = HARD_STOP_MINUTES
    diagnose_due: bool = False
    hard_stop_due: bool = False


class GitError(Exception):
    """A git query the state depends on failed; becomes REPO_UNREADABLE."""


def git(repo: str, verb: str, *args: str, answers: tuple[int, ...] = (0,)) -> tuple[int, str]:
    """(exit code, stripped stdout) of one read-only git query. A verb outside
    READ_ONLY_GIT is a programming error (ValueError), never run. An exit code outside
    `answers` (or git not running at all) is a GitError, never a "no"."""
    if verb not in READ_ONLY_GIT:
        raise ValueError(f"slice_guard only runs read-only git verbs {sorted(READ_ONLY_GIT)}, not {verb!r}")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"  # `git status` must not refresh the index
    try:
        proc = subprocess.run(["git", "-C", repo, verb, *args], capture_output=True, text=True, env=env)
    except OSError as exc:
        raise GitError(f"git could not run: {exc}") from exc
    if proc.returncode not in answers:
        raise GitError(f"git {verb} {' '.join(args)} failed in {repo} (exit {proc.returncode})")
    return proc.returncode, proc.stdout.strip()


def resolve(repo: str, sha) -> str | None:
    """Full commit SHA for a hex SHA string, else None (also when a short SHA is
    ambiguous: rev-parse exit 1). The answer must start with the given hex, so a branch
    or tag named like a SHA never stands in for a commit."""
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        return None
    sha = sha.lower()
    rc, out = git(repo, "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}", answers=(0, 1))
    return out if rc == 0 and out.startswith(sha) else None


def is_ancestor(repo: str, ancestor: str, descendant: str) -> bool:
    """True if ancestor is descendant or in its history (merge-base exit 0), False on
    exit 1; any other exit is a GitError, never "not an ancestor"."""
    return git(repo, "merge-base", "--is-ancestor", ancestor, descendant, answers=(0, 1))[0] == 0


def commit_count(repo: str, rev_range: str) -> int:
    out = git(repo, "rev-list", "--count", rev_range)[1]
    if not out.isdigit():
        raise GitError(f"git rev-list --count {rev_range} printed {out!r}")
    return int(out)


def git_state(st: State, repo: str) -> None:
    """HEAD, branch and dirty, all from git. No HEAD commit, or any failing query, is a
    GitError: a failed `git status` is never "clean"."""
    st.head_sha = git(repo, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")[1]
    if not re.fullmatch(r"[0-9a-f]{40}", st.head_sha):
        raise GitError(f"git rev-parse HEAD printed {st.head_sha!r} in {repo}")
    branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD")[1]
    st.branch = None if branch == "HEAD" else branch
    st.dirty = bool(git(repo, "status", "--porcelain", "--untracked-files=all")[1])


def repo_roots(repo: str) -> set[str]:
    """Real paths of the worktree and its git dirs: the guard must never write there."""
    out = git(repo, "rev-parse", "--path-format=absolute", "--show-toplevel",
              "--absolute-git-dir", "--git-common-dir")[1].splitlines()
    if len(out) != 3 or not all(out):
        raise GitError(f"git rev-parse did not name the worktree and git dirs of {repo}")
    return {os.path.realpath(repo), *map(os.path.realpath, out)}


def is_within(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def read_text(path: str) -> str | None:
    """None only if nothing is at the path (not even a dangling symlink); ValueError if
    something is there but is not readable UTF-8 text."""
    if not os.path.lexists(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"{os.path.basename(path)} exists but is unreadable: {exc}") from exc


def record_verdict(value) -> str | None:
    """A record.json verdict string: exactly the VERDICT_VALUE grammar, else None."""
    m = VERDICT_VALUE.fullmatch(value) if isinstance(value, str) else None
    return VERDICTS[m["verdict"].lower()] if m else None


def parse_review(repo: str, path: str) -> tuple[Review, list[str]]:
    """Exact grammars by position; other body prose is never interpreted. The first
    non-empty line must be `reviewed: <base>..<candidate>` naming two commits in --repo,
    and no other line may be a `reviewed:` line. The last non-empty line must be the
    VERDICT_LINE footer, and no other line may fit that grammar. Without exactly one
    footer, the file counts as Request changes."""
    review, problems = Review(file=os.path.basename(path)), []
    try:
        lines = [ln.strip() for ln in (read_text(path) or "").splitlines() if ln.strip()]
    except ValueError as exc:
        return review, [str(exc)]
    m = REVIEWED_HEADER.fullmatch(lines[0]) if lines else None
    base, cand = (resolve(repo, m[1]), resolve(repo, m[2])) if m else (None, None)
    extra = [ln for ln in lines[1:] if REVIEWED_ANY.fullmatch(ln)]
    if base and cand and not extra:
        review.base_sha, review.candidate_sha = base, cand
    else:
        problems.append("the first line must be the only 'reviewed: <base>..<candidate>' line, naming two "
                        "commits in --repo" + (f"; also {extra[0]!r}" if extra else ""))
    footer = VERDICT_LINE.fullmatch(lines[-1]) if lines else None
    others = [ln for ln in lines[:-1] if VERDICT_LINE.fullmatch(ln)]
    if footer and not others:
        review.verdict = VERDICTS[footer["verdict"].lower()]
    else:
        last = f"; last line {lines[-1]!r}" if lines and not footer else ""
        problems.append("the last line must be the only 'Verdict: Approve|Request changes' line (counted as "
                        "Request changes)" + last + (f"; also {others[0]!r}" if others else ""))
    return review, problems


def packet_state(st: State, slice_dir: str, repo: str) -> list[Refusal]:
    """The packet's Base SHA, resolved in --repo and checked against HEAD. Only the
    `Base SHA:` field is read here; section and worksheet checks are KG-02c."""
    try:
        text = read_text(os.path.join(slice_dir, "packet.md"))
    except ValueError as exc:
        return [Refusal("NO_PACKET", str(exc))]
    if text is None:
        return [Refusal("NO_PACKET", f"no packet.md in {slice_dir}")]
    values = sorted({m[1] for m in map(BASE_FIELD.fullmatch, text.splitlines()) if m})
    sha = BASE_VALUE.match(values[0]) if len(values) == 1 else None
    st.base_sha = resolve(repo, sha[1]) if sha else None
    if st.base_sha is None:
        why = ("has no `Base SHA:` field" if not values else
               f"gives `Base SHA:` {len(values)} different ways {values}" if len(values) > 1 else
               f"Base SHA {values[0]!r} does not start with a hex SHA naming exactly one commit in --repo")
        return [Refusal("BASE_UNRESOLVED", f"packet.md {why}")]
    st.base_is_ancestor = is_ancestor(repo, st.base_sha, st.head_sha)
    if not st.base_is_ancestor:
        return [Refusal("BASE_NOT_ANCESTOR", f"packet base {st.base_sha} is not an ancestor of HEAD {st.head_sha}")]
    st.commits_since_base = commit_count(repo, f"{st.base_sha}..{st.head_sha}")
    return []


def typo_distance(a: str, b: str) -> int:
    """Edits (insert, delete, substitute, swap two neighbours) turning a into b."""
    prev2, prev = [], list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[-1]


def is_review_file(name: str) -> bool:
    """A `.txt` (any case) whose leading letters start with `review` (any case) or are a
    near typo of it beginning with `r` (`reveiw`, `rewiev`, `reviw`). Only review-<N>.txt
    is a valid name; the others are refused, never skipped. `.log` files and `preview-*`
    are not review files."""
    low = name.lower()
    word = re.match(r"[a-z]*", low)[0]
    return low.endswith(".txt") and (word.startswith("review") or (
        word[:1] == "r" and typo_distance(word, "review") <= 2))


def review_order(name: str) -> tuple:
    m = REVIEW_NAME.fullmatch(name)
    return (0, int(m[1]), name) if m else (1, 0, name)


def range_problem(repo: str, base: str, candidate: str) -> str | None:
    """Why base..candidate reviewed nothing reviewable, or None."""
    if base == candidate:
        return f"range {base[:12]}..{candidate[:12]} is empty (base == candidate)"
    if not is_ancestor(repo, base, candidate):
        return f"base {base[:12]} is not an ancestor of candidate {candidate[:12]}"
    return None


def review_state(st: State, slice_dir: str, repo: str) -> list[Refusal]:
    """Reviews in order of N. Every reviewed range must be non-empty and forward; a
    review of the packet base whose candidate left HEAD's history is HISTORY_REWRITTEN.
    approve_on_head only if every name is a unique review-<N>.txt (else "last" is
    unknown) and the last is Approve of exactly <packet base>..HEAD."""
    names = sorted((n for n in os.listdir(slice_dir) if is_review_file(n)), key=review_order)
    out, numbers = [], {}
    for name in names:
        m = REVIEW_NAME.fullmatch(name)
        if not m:
            out.append(Refusal("REVIEW_UNPARSEABLE", f"{name}: not named review-<N>.txt"))
        elif int(m.group(1)) in numbers:
            out.append(Refusal("REVIEW_UNPARSEABLE", f"{name}: same N as {numbers[int(m.group(1))]}"))
        else:
            numbers[int(m.group(1))] = name
        review, problems = parse_review(repo, os.path.join(slice_dir, name))
        st.reviews.append(review)
        out += [Refusal("REVIEW_UNPARSEABLE", f"{name}: {p}") for p in problems]
        if review.base_sha and review.candidate_sha:
            problem = range_problem(repo, review.base_sha, review.candidate_sha)
            review.range_ok = problem is None
            out += [Refusal("REVIEW_UNPARSEABLE", f"{name}: {problem}")] if problem else []
            if review.base_sha == st.base_sha and not is_ancestor(repo, review.candidate_sha, st.head_sha):
                out.append(Refusal("HISTORY_REWRITTEN", f"{name}: candidate {review.candidate_sha} of the packet "
                                                        f"base is neither HEAD nor an ancestor of HEAD"))
    st.file_request_changes = sum(r.verdict != APPROVE for r in st.reviews)
    if st.reviews:
        last = st.reviews[-1]
        st.last_verdict = last.verdict
        st.approve_on_head = (len(numbers) == len(names) and last.verdict == APPROVE and last.range_ok
                              and st.base_sha is not None and last.base_sha == st.base_sha
                              and last.candidate_sha == st.head_sha)
    return out


def chicago_instant(wall: str, label: str | None) -> datetime:
    """UTC instant of an America/Chicago wall time. Unlabelled, a repeated fall-back time
    is its earlier instant (elapsed is never under-counted); labelled, the label must be that
    instant's real one (CDT = first pass, CST = second). ValueError for an impossible date,
    a time skipped by spring-forward, or a wrong label (`CDT` in December)."""
    naive = datetime.strptime(wall, "%Y-%m-%d %H:%M:%S")
    for fold in (0, 1):
        local = naive.replace(tzinfo=CT, fold=fold)
        if local.astimezone(UTC).astimezone(CT).replace(tzinfo=None) == naive and label in (None, local.tzname()):
            return local.astimezone(UTC)
    raise ValueError(f"{wall} {label or ''} is not a real America/Chicago time (with that label)")


def read_invocations(path: str) -> tuple[datetime | None, bool, list[str]]:
    """(first valid `write start` as a UTC instant, whether a write ran, problems). Every
    non-empty line must fullmatch one INVOCATION_LINES grammar with a real Chicago time;
    each other line is one problem, and the remaining lines still count (a bad line never
    hides the clock). ValueError only if the file is there but unreadable."""
    first, wrote, problems = None, False, []
    for n, line in enumerate((read_text(path) or "").splitlines(), 1):
        if not line.strip():
            continue
        kind = next((k for k, grammar in INVOCATION_LINES.items() if grammar.fullmatch(line)), None)
        if kind is None:
            problems.append(f"line {n} {line!r} fits no invocation line grammar")
            continue
        wrote = wrote or kind not in NOT_A_WRITE
        fields = INVOCATION_LINES[kind].fullmatch(line).groupdict()
        try:
            instant = chicago_instant(fields["d"], fields["z"]) if fields.get("d") else None
        except ValueError as exc:
            problems.append(f"line {n} {line!r}: {exc}")
            continue
        if kind == "write start" and first is None:
            first = instant
    return first, wrote, problems


def time_state(st: State, slice_dir: str, now: datetime) -> tuple[float | None, list[Refusal]]:
    """Elapsed real minutes (both instants in UTC), unrounded: 89.98 is not 90."""
    try:
        start, wrote, problems = read_invocations(os.path.join(slice_dir, "invocations.txt"))
    except ValueError as exc:
        return None, [Refusal("INVOCATIONS_UNPARSEABLE", f"invocations.txt: {exc}")]
    out = [Refusal("INVOCATIONS_UNPARSEABLE", f"invocations.txt {p}") for p in problems]
    if start is None:
        if st.phase == "write" and not wrote and not st.reviews:
            return None, out  # not started yet: elapsed unknown, not a stop
        why = "" if st.phase != "write" else ", but a review file or a logged line shows a write already ran"
        return None, out + [Refusal("WRITE_START_MISSING", f"no valid 'write start' line in invocations.txt{why}; "
                                                           "the 90-minute limit cannot be checked")]
    st.write_start = start.astimezone(CT).isoformat()
    elapsed = (now - start).total_seconds() / 60
    if elapsed < 0:
        return None, out + [Refusal("INVOCATIONS_UNPARSEABLE", f"write start {st.write_start} is after now {st.now}")]
    st.elapsed_minutes = round(elapsed, 1)
    return elapsed, out


def _no_duplicate_keys(pairs: list) -> dict:
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError(f"duplicate keys {sorted({k for k in keys if keys.count(k) > 1})}")
    return dict(pairs)


def _no_constants(name: str):
    raise ValueError(f"{name} is not JSON")


def read_record(path: str) -> dict:
    """record.json as a dict; ValueError if missing, unreadable, not strict JSON (NaN,
    Infinity, a repeated key that json would silently collapse) or not an object."""
    text = read_text(path)
    if text is None:
        raise ValueError("record.json is missing")
    try:
        record = json.loads(text, object_pairs_hook=_no_duplicate_keys, parse_constant=_no_constants)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"record.json is not strict JSON: {exc}") from exc
    if not isinstance(record, dict):
        raise ValueError(f"record.json is a JSON {type(record).__name__}, not an object")
    return record


def is_budget(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def is_iso_with_offset(value) -> bool:
    try:
        return isinstance(value, str) and datetime.fromisoformat(value).utcoffset() is not None
    except ValueError:
        return False


def read_override(record: dict) -> tuple[int, int, str, Refusal | None]:
    """(extra_reviews, extra_minutes, status, refusal) from record.churn_override. Absent
    -> no budget. Without an approved_by key -> ignored (no budget) and reported. Any
    other value that is not exactly right (null included) -> OVERRIDE_INVALID, no budget."""
    if "churn_override" not in record:
        return 0, 0, "none", None
    ov = record["churn_override"]

    def invalid(why: str):
        return 0, 0, f"invalid: {why}", Refusal("OVERRIDE_INVALID", f"churn_override {why}")
    if not isinstance(ov, dict):
        return invalid(f"must be an object, not {json_type(ov)}")
    if "approved_by" not in ov:
        return 0, 0, "ignored: no approved_by, no budget granted", None
    by = ov["approved_by"]
    if not isinstance(by, str) or not by.strip():
        return invalid(f"approved_by must be a non-empty string, not {by!r}")
    if not is_iso_with_offset(ov.get("approved_at")):
        return invalid(f"approved_at {ov.get('approved_at')!r} is not ISO-8601 with a UTC offset")
    reviews, minutes = ov.get("extra_reviews"), ov.get("extra_minutes")
    if not (is_budget(reviews) and is_budget(minutes)):
        return invalid(f"extra_reviews {reviews!r} / extra_minutes {minutes!r} must be integers >= 0")
    return reviews, minutes, f"approved by {by.strip()} at {ov['approved_at']}", None


def json_type(value) -> str:
    return "null" if value is None else {dict: "object", list: "array", str: "string"}.get(
        type(value), type(value).__name__)


def bind_record_reviews(st: State, record: dict, repo: str) -> list[Refusal]:
    """Every review_findings entry must be an object with a VERDICT_VALUE verdict and a
    candidate_sha naming a commit in --repo; null, non-object and malformed entries are
    refused, never skipped, and a parsed Request changes counts even in a malformed entry.
    An entry with `verbatim` must name a review file (each file once) whose parsed verdict
    and candidate it matches. D-015 counts the
    larger of the file and record Request changes, so neither an overwritten review file
    nor an edited record can lower it."""
    if "review_findings" not in record:
        return [Refusal("RECORD_REVIEW_MISMATCH", "record.json has no review_findings list")]
    findings = record["review_findings"]
    if not isinstance(findings, list):
        return [Refusal("RECORD_REVIEW_MISMATCH", f"review_findings must be a list, not {json_type(findings)}")]
    out, by_file, bound = [], {r.file: r for r in st.reviews}, set()
    for i, entry in enumerate(findings):
        where = f"review_findings[{i}]"
        if not isinstance(entry, dict):
            out.append(Refusal("RECORD_REVIEW_MISMATCH", f"{where} must be an object, not {json_type(entry)}"))
            continue
        verdict, cand = record_verdict(entry.get("verdict")), entry.get("candidate_sha")
        st.record_request_changes += verdict == REQUEST_CHANGES
        commit = resolve(repo, cand)
        if verdict is None or commit is None:
            out.append(Refusal("RECORD_REVIEW_MISMATCH",
                               f"{where} needs a verdict (Approve|Request changes) and a candidate_sha naming a "
                               f"commit in --repo, has {entry.get('verdict')!r} @ {cand!r}"))
            continue
        if "verbatim" not in entry:
            continue
        name = entry["verbatim"]
        review = by_file.get(name) if isinstance(name, str) else None
        if review is None or name in bound:
            out.append(Refusal("RECORD_REVIEW_MISMATCH",
                               f"{where} verbatim {name!r} names no review-*.txt file, or one already bound"))
            continue
        bound.add(name)
        if review.candidate_sha is None or verdict != review.verdict or commit != review.candidate_sha:
            out.append(Refusal("RECORD_REVIEW_MISMATCH", f"{where} {verdict!r} @ {cand} != {name}: "
                                                         f"{review.verdict!r} @ {review.candidate_sha}"))
    if len(findings) != len(st.reviews):
        out.append(Refusal("RECORD_REVIEW_MISMATCH",
                           f"{len(findings)} review_findings entries != {len(st.reviews)} review-*.txt files"))
    return out


def compare_record(st: State, record: dict, repo: str) -> list[Refusal]:
    """record.json SHAs, each resolved and compared with a SHA computed from git. A key
    that is present but null, empty or not a commit is a mismatch, never "unset" (except
    reviewed_sha null, which means not yet reviewed)."""
    out = []
    if st.base_sha and "base_sha" in record and resolve(repo, record["base_sha"]) != st.base_sha:
        out.append(Refusal("RECORD_BASE_MISMATCH",
                           f"record base_sha {record['base_sha']!r} is not the packet base {st.base_sha}"))
    if st.phase in CANDIDATE_PHASES and resolve(repo, record.get("candidate_sha")) != st.head_sha:
        out.append(Refusal("RECORD_CANDIDATE_MISMATCH",
                           f"record candidate_sha {record.get('candidate_sha')!r} is not HEAD {st.head_sha}"))
    reviewed = record.get("reviewed_sha")
    if reviewed is not None:
        approved = {r.candidate_sha for r in st.reviews
                    if r.verdict == APPROVE and r.range_ok and st.base_sha and r.base_sha == st.base_sha}
        if resolve(repo, reviewed) not in approved:
            out.append(Refusal("RECORD_REVIEWED_UNAPPROVED", f"record reviewed_sha {reviewed!r} has no Approve "
                                                             f"review of {st.base_sha}..{reviewed}"))
    return out


def push_gate(st: State, record: dict | None, repo: str) -> list[Refusal]:
    """--phase push: clean tree, Approve of exactly <packet base>..HEAD, tested_sha == HEAD."""
    out = []
    if st.dirty:
        out.append(Refusal("DIRTY_TREE", "worktree has modified, staged or untracked files"))
    if not st.approve_on_head:
        last = st.reviews[-1] if st.reviews else None
        what = f"{last.file}: {last.verdict} of {last.base_sha}..{last.candidate_sha}" if last else "no review"
        out.append(Refusal("PUSH_NOT_APPROVED", f"last review ({what}) is not Approve of exactly "
                                                f"{st.base_sha}..{st.head_sha}"))
    tested = record.get("tested_sha") if record is not None else None
    if resolve(repo, tested) != st.head_sha:
        out.append(Refusal("TESTED_SHA_MISMATCH", f"record tested_sha {tested!r} is not HEAD {st.head_sha}"))
    return out


def churn_gate(st: State, elapsed: float | None, extra_reviews: int, extra_minutes: int) -> list[Refusal]:
    """D-015. An approved override raises the hard-stop limits; it never resets counts."""
    st.request_changes = max(st.file_request_changes, st.record_request_changes)
    st.request_changes_limit = HARD_STOP_REQUEST_CHANGES + extra_reviews
    st.minutes_limit = HARD_STOP_MINUTES + extra_minutes
    st.diagnose_due = st.request_changes >= DIAGNOSE_AT_REQUEST_CHANGES and not st.diagnosis_present
    st.hard_stop_due = st.request_changes >= st.request_changes_limit or (
        elapsed is not None and elapsed >= st.minutes_limit)
    out = []
    if st.hard_stop_due:
        out.append(Refusal("HARD_STOP", f"{st.request_changes} request changes (limit {st.request_changes_limit}), "
                                        f"{st.elapsed_minutes} min since write start (limit {st.minutes_limit}), "
                                        f"override {st.override}"))
    if st.diagnose_due and st.phase in DIAGNOSE_PHASES:
        out.append(Refusal("DIAGNOSE_REQUIRED", f"{st.request_changes} request changes and no non-empty "
                                                "diagnosis.md in the slice dir"))
    return out


def evaluate(st: State, slice_dir: str, repo: str, now: datetime) -> list[Refusal]:
    """All checks. The guard never writes inside the --repo worktree or its git dirs
    (SLICE_DIR_IN_REPO); slice dirs elsewhere (including untracked folders of other
    checkouts) are allowed."""
    inside = [root for root in sorted(repo_roots(repo)) if is_within(slice_dir, root)]
    out = [Refusal("SLICE_DIR_IN_REPO", f"slice dir {slice_dir} is inside {inside[0]}; nothing written")] \
        if inside else []
    git_state(st, repo)
    out += packet_state(st, slice_dir, repo)
    if os.path.isdir(slice_dir):
        out += review_state(st, slice_dir, repo)
    elapsed, problems = time_state(st, slice_dir, now)
    out += problems
    try:  # an unreadable diagnosis.md is not a diagnosis: the trigger stays armed
        st.diagnosis_present = bool((read_text(os.path.join(slice_dir, "diagnosis.md")) or "").strip())
    except ValueError:
        pass
    extra_reviews = extra_minutes = 0
    try:
        record = read_record(os.path.join(slice_dir, "record.json"))
    except ValueError as exc:
        record = None
        out.append(Refusal("RECORD_UNREADABLE", str(exc)))
    else:
        extra_reviews, extra_minutes, st.override, problem = read_override(record)
        out += [problem] if problem else []
        out += bind_record_reviews(st, record, repo)
        out += compare_record(st, record, repo)
    if st.phase == "push":
        out += push_gate(st, record, repo)
    return out + churn_gate(st, elapsed, extra_reviews, extra_minutes)


def verdict_for(refusals: list[Refusal]) -> tuple[str, int]:
    """Hard stop beats everything, then diagnose, then any other refusal."""
    codes = {r.code for r in refusals}
    if "HARD_STOP" in codes:
        return "hard_stop", EXIT_HARD_STOP
    if "DIAGNOSE_REQUIRED" in codes:
        return "diagnose_required", EXIT_DIAGNOSE
    return ("refused", EXIT_REFUSED) if refusals else ("ok", EXIT_OK)


def hard_stop_card(st: State) -> dict:
    return {
        "slice": st.slice, "phase": st.phase, "at": st.now,
        "request_changes": st.request_changes, "request_changes_limit": st.request_changes_limit,
        "elapsed_minutes": st.elapsed_minutes, "minutes_limit": st.minutes_limit,
        "question": f"{st.slice} hit the D-015 hard stop. How should it continue?",
        "options": [
            {"id": "split", "label": "Split the slice",
             "detail": "Keep the approved part as this slice; move the rest to a new packet."},
            {"id": "descope", "label": "Descope",
             "detail": "Drop the failing acceptance items from this slice and record them as follow-ups."},
            {"id": "continue", "label": "Continue with a budget",
             "detail": "Nathan sets record.json churn_override {approved_by, approved_at, extra_reviews, extra_minutes}."},
        ],
    }


def write_json(path: str, doc: dict) -> None:
    """Write a new temp file in the same dir, then os.replace it onto `path`, so a link
    at `path` is replaced, never written through. The temp file is removed on failure."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=f".{os.path.basename(path)}.")
    try:
        with open(fd, "w", encoding="utf-8") as fh:
            os.fchmod(fh.fileno(), 0o644)
            json.dump(doc, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def parse_now(value: str) -> datetime:
    try:
        now = datetime.fromisoformat(value)
    except ValueError:
        now = None
    if now is None or now.utcoffset() is None:
        raise argparse.ArgumentTypeError(f"{value!r} is not ISO-8601 with a UTC offset")
    return now.astimezone(UTC)


def render_text(st: State, refusals: list[Refusal], verdict: str, code: int) -> str:
    head = (f"slice {st.slice}  phase {st.phase}  verdict {verdict} (exit {code})  request changes "
            f"{st.request_changes}/{st.request_changes_limit}  elapsed {st.elapsed_minutes}/{st.minutes_limit} min  "
            f"diagnosis {st.diagnosis_present}  override {st.override}")
    git_line = (f"head {st.head_sha}  branch {st.branch or '(detached)'}  dirty {st.dirty}  base {st.base_sha}  "
                f"ancestor {st.base_is_ancestor}  commits since base {st.commits_since_base}  "
                f"last verdict {st.last_verdict}  approve on head {st.approve_on_head}")
    return "\n".join([head, git_line] + [f"{r.code}: {r.detail}" for r in refusals])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Slice guard: D-015 churn budget, slice state vs git, push gate.")
    parser.add_argument("command", choices=("check", "state"),
                        help="check writes guard-state.json (and the hard-stop card); state writes nothing")
    parser.add_argument("--slice-dir", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--phase", required=True, choices=PHASES)
    parser.add_argument("--now", type=parse_now, help="ISO time with offset (default: the current time)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    slice_dir, now = os.path.realpath(args.slice_dir), args.now or datetime.now(UTC)
    st = State(slice=os.path.basename(slice_dir), phase=args.phase, now=now.astimezone(CT).isoformat())
    try:
        refusals = evaluate(st, slice_dir, args.repo, now)
    except GitError as exc:  # nothing the guard computed can be trusted; write nothing
        refusals = [Refusal("REPO_UNREADABLE", str(exc))]
    verdict, code = verdict_for(refusals)
    payload = {"state": asdict(st), "refusals": [asdict(r) for r in refusals], "verdict": verdict}
    if args.command == "check" and os.path.isdir(slice_dir) and not UNSAFE_TO_WRITE & {r.code for r in refusals}:
        write_json(os.path.join(slice_dir, "guard-state.json"), payload)
        if code == EXIT_HARD_STOP:
            write_json(os.path.join(slice_dir, "hard-stop-card.json"), hard_stop_card(st))
    print(json.dumps(payload, indent=2) if args.json else render_text(st, refusals, verdict, code))
    return code


if __name__ == "__main__":
    sys.exit(main())
