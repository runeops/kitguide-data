#!/usr/bin/env python3
"""Slice guard. KG-02a/KG-02d: enforce D-015 (amended 2026-12-02) from a slice's own
files. KG-02b: compute the slice's git state, compare record.json SHAs and the last
review with it, and gate pushes. KG-02c: require a complete packet, accept legacy
review-<sha>.txt names, diagnose at the second restart, and fail closed on unreadable
or repo-linked inputs.

    python3 scripts/slice_guard.py check|state --slice-dir DIR --repo WORKTREE
        --phase write|review|fixup|push [--now ISO-with-offset] [--json]

`check` writes guard-state.json in the slice dir; `state` evaluates exactly the same and
writes nothing. D-015 (amended 2026-12-02): no review-pass cap and no hard stop on
count or time alone. 5 Request changes or 90 minutes since write start are non-blocking
churn warnings. 3 Request changes and no non-empty Fable+Astra evidence
(troubleshoot-fable.md or fable.md, and troubleshoot-astra.md or astra.md) ->
FABLE_ASTRA_REQUIRED (write/fixup). Recurrence detection is out of this slice (a later
optional slice may read structured record.json entries, not review markdown). 2 restarts
(distinct review bases - 1) still need a non-empty diagnosis.md (write/fixup). A
record.json churn_override is still validated if present, but it cannot raise a cap that
no longer exists. Fail closed: input the guard cannot read exactly is a coded refusal,
never "absent". Record SHAs are only compared with SHAs computed from git, never used as
truth. git is only asked READ_ONLY_GIT verbs. Stdlib only, Python >= 3.11, no network.

Exit codes: 0 ok (warnings do not change this), 2 refused, 3 DIAGNOSE_REQUIRED or
FABLE_ASTRA_REQUIRED. Exit 4 is unused (the old D-015 hard stop was removed).
Refusal codes (each check's docstring has the details; process gates listed here
exit 3, everything else exit 2; GUARD_STATE_UNWRITABLE is exit 2 even with a process gate):
  REPO_UNREADABLE          a git query the state depends on failed (any nonzero exit except
                           rev-parse 1 = unknown SHA and merge-base 1 = not an ancestor),
                           --repo has no HEAD commit, or the real path of --repo or one of its
                           git dirs cannot be resolved; every phase, nothing evaluated or written
  PATH_UNRESOLVABLE        the real path of the slice dir (nothing evaluated) or of an input
                           the guard reads (see INPUT_SYMLINK_IN_REPO) cannot be resolved
                           (os.path.realpath raised, e.g. Windows WinError 4392 on a link to a
                           device), so whether it is inside the repo is unknown; every phase,
                           nothing written
  SLICE_DIR_IN_REPO        slice dir inside the repo worktree or its git dir; nothing written
  INPUT_SYMLINK_IN_REPO    an input the guard reads (packet.md, record.json, invocations.txt,
                           diagnosis.md, Fable/Astra evidence files, review*.txt) is a symlink
                           whose real path is inside the repo worktree or its git dirs; nothing
                           written
  NO_PACKET                packet.md missing or unreadable
  PACKET_INCOMPLETE        packet.md lacks a REQUIRED_SECTIONS heading with content (exact, see
                           heading_key; fenced headings are not headings, a subsection heading
                           is not content), a REQUIRED_FIELDS value, or an Invariant worksheet
                           table data row
  PACKET_AMBIGUOUS         a required field or section given twice with different values, or a
                           Models / Test commands field disagreeing with its same-named section
  KITGUIDE_MISMATCH        the packet's KITGUIDE sha256 is not that of the blob committed at HEAD
                           in --repo, its path is unsafe or not committed, or it is given twice
                           with different values (see kitguide_pin)
  DIAGNOSIS_UNREADABLE     diagnosis.md there but unreadable (every phase; missing is fine)
  FABLE_ASTRA_REQUIRED     3 Request changes and no non-empty Fable and Astra evidence
                           (write/fixup only)
  EVIDENCE_UNREADABLE      a Fable or Astra evidence file is there but unreadable
                           (every phase; missing is fine)
  DIAGNOSE_REQUIRED        2 restarts and no non-empty diagnosis.md (write/fixup only)
  BASE_UNRESOLVED          packet.md has no single `Base SHA:` field value starting with a 7-40
                           hex SHA that names exactly one commit in --repo
  BASE_NOT_ANCESTOR        the packet base is not an ancestor of (or equal to) HEAD
  REVIEW_UNPARSEABLE       a review file not named review-<N>.txt or legacy review-<sha>.txt
                           (any `.txt` whose leading letters are `review...` in any case, or a
                           near typo such as `reveiw`), a duplicate N, unreadable, not exactly
                           header-first / verdict-last (see parse_review), a legacy name naming
                           no commit or not its header's candidate, or a reviewed range that is
                           empty (base == candidate) or whose base is not an ancestor of its
                           candidate
  REVIEW_ORDER_AMBIGUOUS   review-<N>.txt and legacy review-<sha>.txt in one slice dir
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
                           <packet base>..HEAD (a review of any other base never approves HEAD);
                           legacy names: not every review of HEAD is such an Approve
  TESTED_SHA_MISMATCH      push: record tested_sha missing, null, or not HEAD
  GUARD_STATE_UNWRITABLE   check: guard-state.json could not be written (the slice dir missing or
                           not a directory, the temp file refused or no usable temp name after
                           TEMP_NAME_ATTEMPTS, a write or os.replace failing); the payload is still
                           printed with this refusal and every other one, nothing is partly
                           written, the temp file is removed (or named here if it cannot be);
                           exit 2 even if FABLE_ASTRA_REQUIRED or DIAGNOSE_REQUIRED is also due
                           (a state the guard could not record is never a process gate); never
                           raised by `state`
Deferred: older free-form invocations.txt dialects (`commit ...`, `pc gate ...`,
`review N verdict: ...`) are still INVOCATIONS_UNPARSEABLE, like every unknown line.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

CT = ZoneInfo("America/Chicago")
UTC = timezone.utc
PHASES = ("write", "review", "fixup", "push")
CANDIDATE_PHASES = ("review", "fixup", "push")  # record candidate_sha must be HEAD
READ_ONLY_GIT = frozenset({"rev-parse", "merge-base", "status", "rev-list", "cat-file"})
# EXIT_HARD_STOP is unused (the old count/time cap was removed) and is never returned.
EXIT_OK, EXIT_REFUSED, EXIT_DIAGNOSE, EXIT_HARD_STOP = 0, 2, 3, 4

# D-015 (amended 2026-12-02). Count and time are warning thresholds only.
FABLE_ASTRA_AT_REQUEST_CHANGES = 3
DIAGNOSE_AT_RESTARTS = 2
WARN_AT_REQUEST_CHANGES = 5
WARN_AT_MINUTES = 90
PROCESS_PHASES = ("write", "fixup")
FABLE_EVIDENCE = ("troubleshoot-fable.md", "fable.md")
ASTRA_EVIDENCE = ("troubleshoot-astra.md", "astra.md")

APPROVE, REQUEST_CHANGES = "Approve", "Request changes"
VERDICTS = {"approve": APPROVE, "request changes": REQUEST_CHANGES}
# Whitelists, not "looks-like" matching: our own scripts write these files, so every line
# the guard reads must fullmatch an exact grammar or it is refused.
H = r"[0-9a-fA-F]{7,40}"
SHA = re.compile(H)
REVIEW_NAME = re.compile(r"review-(\d{1,6})\.txt")      # review-<N>.txt, ordered by N
LEGACY_NAME = re.compile(rf"review-({H})\.txt")         # legacy review-<candidate sha>.txt
# packet.md. Sections are ATX headings outside code fences; the title must equal the name
# (case-insensitive, trimmed, one optional trailing `:`), so `## Goalpost` is not Goal.
# Fields are `Name: value` lines outside fences (`- Base SHA: <sha> (note)`,
# `**Models:** ...`). Models and Test commands may be a field or a section.
REQUIRED_SECTIONS = ("Goal", "Acceptance", "Files claimed", "Forbidden paths", "Invariant worksheet", "Edge cases")
REQUIRED_FIELDS = ("Base SHA", "Models", "Test commands")
FIELD_OR_SECTION = ("Models", "Test commands")
HEADING = re.compile(r" {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*")
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
TABLE_SEPARATOR = re.compile(r"\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?")
LIST_MARKER = re.compile(r"^[-*+](?:[ \t]+|$)")  # a leading list marker, or a line that is only one
BASE_VALUE = re.compile(rf"[`*]*({H})(?![0-9A-Za-z])")  # the Base SHA value must start with the SHA
KITGUIDE_FIELD = r"KITGUIDE(?: sha256)?"               # checked by kitguide_pin
KITGUIDE_DEFAULT = "docs/KITGUIDE.md"
KITGUIDE_SHA = re.compile(r"(?:sha256\W{0,3}|^[`*]*)([0-9a-fA-F]{64})(?![0-9a-fA-F])", re.I)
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
UNSAFE_TO_WRITE = frozenset({"REPO_UNREADABLE", "PATH_UNRESOLVABLE", "SLICE_DIR_IN_REPO", "INPUT_SYMLINK_IN_REPO"})
INPUT_FILES = ("packet.md", "record.json", "invocations.txt", "diagnosis.md") + FABLE_EVIDENCE + ASTRA_EVIDENCE  # plus review files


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
    legacy: bool = False      # named review-<sha>.txt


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
    packet_missing: list[str] = field(default_factory=list)
    packet_ambiguous: list[str] = field(default_factory=list)
    kitguide_path: str | None = None     # from the packet; None checks KITGUIDE_DEFAULT
    kitguide_sha256: str | None = None
    review_scheme: str | None = None     # numbered | legacy | mixed, None without reviews
    last_verdict: str | None = None      # of the last review (by N; legacy: by candidate depth)
    approve_on_head: bool = False        # last review is Approve of exactly <packet base>..HEAD
    reviews: list[Review] = field(default_factory=list)
    restarts: int = 0                    # distinct resolved review bases - 1
    file_request_changes: int = 0
    record_request_changes: int = 0
    request_changes: int = 0          # D-015 count: max(file, record)
    diagnosis_present: bool = False
    diagnosis_error: str | None = None   # diagnosis.md there but unreadable: not a diagnosis
    write_start: str | None = None
    elapsed_minutes: float | None = None
    override: str = "none"
    request_changes_limit: int = WARN_AT_REQUEST_CHANGES  # warning threshold, not a cap
    minutes_limit: int = WARN_AT_MINUTES
    diagnose_due: bool = False
    fable_astra_due: bool = False
    fable_astra_present: bool = False
    warnings: list[dict] = field(default_factory=list)


class GitError(Exception):
    """A git query the state depends on failed; becomes REPO_UNREADABLE."""


def git(repo: str, verb: str, *args: str, answers: tuple[int, ...] = (0,),
        raw: bool = False) -> tuple[int, str | bytes]:
    """(exit code, stripped stdout; raw: its exact bytes) of one read-only git query. A verb outside
    READ_ONLY_GIT is a programming error (ValueError), never run. An exit code outside
    `answers` (or git not running at all) is a GitError, never a "no"."""
    if verb not in READ_ONLY_GIT:
        raise ValueError(f"slice_guard only runs read-only git verbs {sorted(READ_ONLY_GIT)}, not {verb!r}")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"  # `git status` must not refresh the index
    try:
        proc = subprocess.run(["git", "-C", repo, verb, *args], capture_output=True, env=env)
    except OSError as exc:
        raise GitError(f"git could not run: {exc}") from exc
    if proc.returncode not in answers:
        raise GitError(f"git {verb} {' '.join(args)} failed in {repo} (exit {proc.returncode})")
    if raw:
        return proc.returncode, proc.stdout
    # git prints paths as the file system's bytes: decode them like os.listdir does. POSIX:
    # the file system encoding with surrogateescape (never raises; os.fsencode gives the
    # bytes back, so a path that is not UTF-8 still names itself). Windows: UTF-8, which is
    # what git prints there whatever the console code page is.
    return proc.returncode, os.fsdecode(proc.stdout).strip()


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
    try:
        return {real_path(repo), *map(real_path, out)}
    except OSError as exc:
        raise GitError(f"the real path of {repo} or one of its git dirs cannot be resolved "
                       f"({os_error_text(exc)})") from exc


def real_path(path: str) -> str:
    """os.path.realpath, spelled the same whether or not the path exists: the deepest
    existing ancestor goes through realpath, the missing rest is appended unchanged. On
    POSIX this is exactly os.path.realpath (which already resolves every existing part).
    Windows: realpath expands 8.3 short names (C:\\Users\\RUNNER~1) only on a path that
    exists, so a dangling link's target would be spelled unlike the repo it points into.
    Every path compared with the repo roots (is_within) goes through here. OSError if
    realpath raises (Windows non-strict realpath re-raises errors outside a fixed list, e.g.
    WinError 4392 on a symlink to a device): each caller refuses, never skips the check."""
    real = os.path.realpath(path)
    head, rest = real, []
    while not os.path.exists(head):
        parent, name = os.path.split(head)
        if parent == head:  # nothing on the way exists (not even the drive or /)
            return real
        head = parent
        if name:
            rest.append(name)
    return os.path.join(os.path.realpath(head), *reversed(rest))


def os_error_text(exc: OSError) -> str:
    """An OSError without the path it names: its class, errno (Windows: winerror) and
    message. The refusal names the path itself, the way the other refusals do."""
    number = getattr(exc, "winerror", None) or exc.errno
    return " ".join(str(part) for part in (type(exc).__name__, number, exc.strerror) if part is not None)


def is_within(path: str, root: str) -> bool:
    """path is root or below it, compared as the platform compares names (os.path.normcase:
    case-insensitive with either separator on Windows; unchanged on POSIX)."""
    path, root = os.path.normcase(path), os.path.normcase(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


# Open flags for read_text, each only where the platform has it (looked up per call).
# POSIX: O_NONBLOCK (a FIFO is opened without waiting for a writer, then refused by the
# fstat check) and O_CLOEXEC. Windows has neither, and no FIFOs in the file system (a named
# pipe or NUL reached through a link fails the same fstat check): O_NOINHERIT, and O_BINARY
# so the CRT neither translates CRLF nor ends the text at Ctrl-Z, and the decoded text is
# the file's bytes, as on POSIX.
READ_FLAGS = ("O_NONBLOCK", "O_CLOEXEC", "O_NOINHERIT", "O_BINARY")


def read_text(path: str) -> str | None:
    """None only if nothing is at the path (not even a dangling symlink); ValueError if
    something is there but is not a readable regular file of UTF-8 text (a dangling
    symlink, a directory, a FIFO or device, no permission). O_NONBLOCK: a FIFO is refused,
    never waited on. See READ_FLAGS for Windows."""
    if not os.path.lexists(path):
        return None
    flags = os.O_RDONLY
    for name in READ_FLAGS:
        flags |= getattr(os, name, 0)
    try:
        fd = os.open(path, flags)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError("not a regular file")
            fh = open(fd, encoding="utf-8")
        except BaseException:
            os.close(fd)
            raise
        with fh:
            return fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"{os.path.basename(path)} exists but is unreadable: {exc}") from exc


def input_links(slice_dir: str, roots: set[str]) -> list[Refusal]:
    """INPUT_SYMLINK_IN_REPO for each input that is a symlink (dangling or not) whose real
    path is inside the repo worktree or its git dirs. Symlinks elsewhere are read normally.
    PATH_UNRESOLVABLE for each input whose real path cannot be resolved (it may point into
    the repo); the other checks still read it, so an unreadable one is also refused there."""
    try:
        names = set(INPUT_FILES) | {n for n in os.listdir(slice_dir) if is_review_file(n)}
    except OSError:
        names = set(INPUT_FILES)  # review_state refuses the unlistable dir
    out = []
    for name in sorted(names):
        path = os.path.join(slice_dir, name)
        try:
            real = real_path(path)
        except OSError as exc:
            out.append(Refusal("PATH_UNRESOLVABLE", f"{name}: its real path cannot be resolved "
                                                    f"({os_error_text(exc)}), so it may be inside the repo; "
                                                    "nothing written"))
            continue
        inside = [root for root in sorted(roots) if is_within(real, root)]
        if os.path.islink(path) and inside:
            out.append(Refusal("INPUT_SYMLINK_IN_REPO", f"{name} is a symlink to {real}, inside {inside[0]}; "
                                                        "nothing written"))
    return out


def record_verdict(value) -> str | None:
    """A record.json verdict string: exactly the VERDICT_VALUE grammar, else None."""
    m = VERDICT_VALUE.fullmatch(value) if isinstance(value, str) else None
    return VERDICTS[m["verdict"].lower()] if m else None


def parse_review(repo: str, path: str) -> tuple[Review, list[str]]:
    """Exact grammars by position; other body prose is never interpreted. The first
    non-empty line must be `reviewed: <base>..<candidate>` naming two commits in --repo,
    and no other line may be a `reviewed:` line. The last non-empty line must be the
    VERDICT_LINE footer, and no other line may fit that grammar. Without exactly one
    footer, the file counts as Request changes. A legacy review-<sha>.txt may omit the
    header (no `reviewed:` line at all): only its candidate is known (the commit the name
    gives); its base stays unset, never guessed, so it gets no range check and cannot
    approve anything. With a header, the header's candidate must be the commit the name gives."""
    review, problems = Review(file=os.path.basename(path)), []
    legacy = LEGACY_NAME.fullmatch(review.file)
    review.legacy = bool(legacy)
    named = resolve(repo, legacy[1]) if legacy else None
    if legacy and not named:
        problems.append(f"legacy name SHA {legacy[1]} names no single commit in --repo")
    try:
        lines = [ln.strip() for ln in (read_text(path) or "").splitlines() if ln.strip()]
    except ValueError as exc:
        return review, problems + [str(exc)]
    m = REVIEWED_HEADER.fullmatch(lines[0]) if lines else None
    base, cand = (resolve(repo, m[1]), resolve(repo, m[2])) if m else (None, None)
    extra = [ln for ln in lines[1:] if REVIEWED_ANY.fullmatch(ln)]
    if legacy and not any(REVIEWED_ANY.fullmatch(ln) for ln in lines):
        review.candidate_sha = named
    elif base and cand and not extra and (not legacy or cand == named):
        review.base_sha, review.candidate_sha = base, cand
    elif base and cand and not extra:
        problems.append(f"'reviewed:' candidate {cand[:12]} is not the commit {legacy[1]} the name gives")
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


def packet_lines(text: str) -> list[tuple[str, bool]]:
    """(line, fenced) pairs. A ``` or ~~~ fence runs to a closing fence of the same
    character at least as long (or to the end); the fence lines themselves are fenced."""
    out, fence = [], None
    for line in text.splitlines():
        m = FENCE.fullmatch(line)
        if fence is None and m:
            fence = m[1]
        elif fence is not None and m and m[1][0] == fence[0] and len(m[1]) >= len(fence) and not m[2].strip():
            out.append((line, True))
            fence = None
            continue
        out.append((line, fence is not None))
    return out


def heading_key(title: str) -> str:
    """Heading identity: trimmed, one trailing `:` dropped, case-folded. Nothing else is
    normalised, so `Goalpost` stays `goalpost`, never `goal`."""
    title = title.strip()
    return (title[:-1].rstrip() if title.endswith(":") else title).lower()


def packet_sections(lines: list[tuple[str, bool]]) -> dict[str, list[list[tuple[str, bool]]]]:
    """Heading key -> one body per occurrence. A body runs to the next heading of the
    same or a higher level (subsections belong to it)."""
    sections, open_ = {}, []  # open_: (level, body) of the enclosing headings
    for line, fenced in lines:
        m = None if fenced else HEADING.fullmatch(line)
        if m:
            open_ = [(lv, body) for lv, body in open_ if lv < len(m[1])]
        for _, body in open_:
            body.append((line, fenced))
        if m:
            body = []
            sections.setdefault(heading_key(m[2] or ""), []).append(body)
            open_.append((len(m[1]), body))
    return sections


def content_lines(body: list[tuple[str, bool]]) -> list[str]:
    """Stripped lines that are neither fence lines, headings (a subsection heading is not
    content of its parent; text inside a fence is) nor empty once a leading list marker
    (`-`, `*`, `+`) is dropped."""
    return [line.strip() for line, fenced in body
            if LIST_MARKER.sub("", line.strip()) and not FENCE.fullmatch(line)
            and (fenced or not HEADING.fullmatch(line))]


def has_content(body: list[tuple[str, bool]]) -> bool:
    return bool(content_lines(body))


def section_value(body: list[tuple[str, bool]], name: str) -> str:
    """A field-or-section body as one value to compare with the field: content lines,
    a leading list marker or `Name:` dropped, joined by newlines."""
    pattern = field_pattern(re.escape(name))
    return "\n".join(m[1] if (m := pattern.fullmatch(ln)) else LIST_MARKER.sub("", ln)
                     for ln in content_lines(body))


def table_data_rows(body: list[tuple[str, bool]]) -> int:
    """Data rows of the best unfenced pipe table: a `|` row, a `|---|` separator, then
    contiguous `|` rows with at least one non-empty cell."""
    rows = [None if fenced or HEADING.fullmatch(line) else line.strip() for line, fenced in body]
    best = 0
    for i in range(1, len(rows)):
        if rows[i] and "|" in rows[i] and TABLE_SEPARATOR.fullmatch(rows[i]) and rows[i - 1] and "|" in rows[i - 1]:
            n = 0
            for row in rows[i + 1:]:
                if not row or "|" not in row:
                    break
                n += not TABLE_SEPARATOR.fullmatch(row) and any(c.strip() for c in row.strip("|").split("|"))
            best = max(best, n)
    return best


def field_pattern(name: str) -> re.Pattern:
    return re.compile(rf"[\s*-]*\**(?:{name})\**\s*:\**\s*(.*?)\s*", re.I)


def field_values(lines: list[tuple[str, bool]], name: str) -> list[str]:
    """Distinct values of unfenced `Name: value` lines, sorted. `name` is a regex."""
    pattern = field_pattern(name)
    return sorted({m[1] for m in (pattern.fullmatch(ln) for ln, fenced in lines if not fenced) if m})


def parse_packet(text: str) -> tuple[dict[str, list[str]], list[str], list[str]]:
    """(field values, missing, ambiguous). A required section needs a heading with
    content; Invariant worksheet also a table data row. A field or section given twice
    with different values, or a field whose same-named section says something else, is
    ambiguous, never "first one wins"."""
    lines = packet_lines(text)
    sections = packet_sections(lines)
    fields = {name: field_values(lines, re.escape(name)) for name in REQUIRED_FIELDS}
    fields["KITGUIDE"] = field_values(lines, KITGUIDE_FIELD)
    missing, ambiguous = [], []
    for name in REQUIRED_SECTIONS + REQUIRED_FIELDS:
        bodies = sections.get(name.lower(), []) if name in REQUIRED_SECTIONS + FIELD_OR_SECTION else []
        values = fields.get(name, [])
        if len(values) > 1 or len({tuple(ln.strip() for ln, _ in b if ln.strip()) for b in bodies}) > 1 or (
                values and {section_value(b, name) for b in bodies if has_content(b)} - set(values)):
            ambiguous.append(name)
        elif not any(values) and not any(map(has_content, bodies)):
            missing.append(name)
        elif name == "Invariant worksheet" and not table_data_rows(bodies[0]):
            missing.append("Invariant worksheet table data row")
    return fields, missing, ambiguous


def safe_repo_path(path: str) -> bool:
    """A repo-relative path: no `..` anywhere, no empty or `.` segment (so no leading `/`), no
    drive letter, backslash or NUL."""
    return not (re.match(r"[A-Za-z]:", path) or "\\" in path or "\0" in path or ".." in path
                or any(seg in ("", ".") for seg in path.split("/")))


def committed_sha256(repo: str, commit: str, path: str) -> str | None:
    """sha256 of the blob at <commit>:<path> (git cat-file's raw bytes, never the working tree
    or index), None if the path is missing there or names a tree or gitlink. An object the
    commit names but the repo lacks, other than a gitlink, is a GitError."""
    rc, oid = git(repo, "rev-parse", "--verify", "--quiet", f"{commit}:{path}", answers=(0, 1))
    if rc:
        return None
    if git(repo, "cat-file", "-e", oid, answers=(0, 1))[0]:
        if f"160000 commit {oid}\t" not in git(repo, "cat-file", "-p", f"{commit}:{path.rpartition('/')[0]}")[1]:
            raise GitError(f"{commit}:{path} names object {oid}, which {repo} lacks")
        return None
    if git(repo, "cat-file", "-t", oid)[1] != "blob":
        return None
    return hashlib.sha256(git(repo, "cat-file", "blob", oid, raw=True)[1]).hexdigest()


def kitguide_pin(st: State, values: list[str], repo: str) -> list[Refusal]:
    """KITGUIDE_MISMATCH when the packet's `KITGUIDE:` / `KITGUIDE sha256:` sha256 is not that
    of the blob committed at HEAD in --repo (the path given with it, else KITGUIDE_DEFAULT),
    or the given path is unsafe (never read) or not a committed blob while KITGUIDE_DEFAULT
    is, or the packet gives KITGUIDE more than one way with a sha256 while KITGUIDE_DEFAULT is
    committed. No refusal without a packet sha256 or with neither committed (a draft outside
    the repo is never a source of truth)."""
    sha = KITGUIDE_SHA.search(values[0]) if len(values) == 1 else None
    if sha:
        path = values[0].split()[0].strip("`*")
        st.kitguide_sha256 = sha[1].lower()
        st.kitguide_path = None if path.lower().startswith("sha256") or path.lower() == st.kitguide_sha256 else path
    many = len(values) > 1 and any(map(KITGUIDE_SHA.search, values))  # values are distinct
    if not (sha or many):
        return []
    path = st.kitguide_path or KITGUIDE_DEFAULT
    safe = safe_repo_path(path)
    actual = committed_sha256(repo, st.head_sha, path) if safe else None
    if sha and actual == st.kitguide_sha256 or actual is None and (
            path == KITGUIDE_DEFAULT or committed_sha256(repo, st.head_sha, KITGUIDE_DEFAULT) is None):
        return []
    at = f"at HEAD {st.head_sha[:12]}"
    why = (f"packet gives KITGUIDE more than one way ({len(values)} different values)" if many else
           f"packet KITGUIDE path {path!r} is not a safe repo-relative path (never read)" if not safe else
           f"packet KITGUIDE path {path} is not a file committed {at}" if actual is None else
           f"{path} committed {at} has sha256 {actual[:12]}..., the packet expects {st.kitguide_sha256[:12]}...")
    return [Refusal("KITGUIDE_MISMATCH", why + (f", while {KITGUIDE_DEFAULT} is committed {at}"
                                                if many or actual is None else ""))]


def packet_state(st: State, slice_dir: str, repo: str) -> list[Refusal]:
    """Packet completeness, then its Base SHA, resolved in --repo and checked against
    HEAD. An incomplete packet still has its base resolved, so the state stays useful."""
    try:
        text = read_text(os.path.join(slice_dir, "packet.md"))
    except ValueError as exc:
        return [Refusal("NO_PACKET", str(exc))]
    if text is None:
        return [Refusal("NO_PACKET", f"no packet.md in {slice_dir}")]
    fields, st.packet_missing, st.packet_ambiguous = parse_packet(text)
    out = [Refusal("PACKET_INCOMPLETE", "packet.md is missing (or has empty) " + ", ".join(st.packet_missing))] \
        if st.packet_missing else []
    out += [Refusal("PACKET_AMBIGUOUS", "packet.md gives these twice with different values: "
                    + ", ".join(st.packet_ambiguous))] if st.packet_ambiguous else []
    out += kitguide_pin(st, fields["KITGUIDE"], repo)
    values = fields["Base SHA"]
    sha = BASE_VALUE.match(values[0]) if len(values) == 1 else None
    st.base_sha = resolve(repo, sha[1]) if sha else None
    if st.base_sha is None:
        why = ("has no `Base SHA:` field" if not values else
               f"gives `Base SHA:` {len(values)} different ways {values}" if len(values) > 1 else
               f"Base SHA {values[0]!r} does not start with a hex SHA naming exactly one commit in --repo")
        return out + [Refusal("BASE_UNRESOLVED", f"packet.md {why}")]
    st.base_is_ancestor = is_ancestor(repo, st.base_sha, st.head_sha)
    if not st.base_is_ancestor:
        return out + [Refusal("BASE_NOT_ANCESTOR", f"packet base {st.base_sha} is not an ancestor of HEAD "
                                                   f"{st.head_sha}")]
    st.commits_since_base = commit_count(repo, f"{st.base_sha}..{st.head_sha}")
    return out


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
    unknown) and the last is Approve of exactly <packet base>..HEAD. A folder of legacy
    review-<sha>.txt names only is ordered by candidate depth (reviews of one candidate
    cannot be ordered, so a non-Approve sorts last), and approve_on_head needs every
    review of HEAD to be Approve of exactly <packet base>..HEAD. The two schemes cannot
    be interleaved: mixing them is REVIEW_ORDER_AMBIGUOUS and nothing is "last"."""
    try:
        names = sorted((n for n in os.listdir(slice_dir) if is_review_file(n)), key=review_order)
    except OSError as exc:
        return [Refusal("REVIEW_UNPARSEABLE", f"the slice dir cannot be listed: {exc}")]
    out, numbers, legacy = [], {}, []
    for name in names:
        m = REVIEW_NAME.fullmatch(name)
        if LEGACY_NAME.fullmatch(name):
            legacy.append(name)
        elif not m:
            out.append(Refusal("REVIEW_UNPARSEABLE", f"{name}: not named review-<N>.txt or legacy review-<sha>.txt"))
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
    st.restarts = max(0, len({r.base_sha for r in st.reviews if r.base_sha}) - 1)
    st.review_scheme = "mixed" if numbers and legacy else "legacy" if legacy else "numbered" if numbers else None
    if st.review_scheme == "mixed":
        out.append(Refusal("REVIEW_ORDER_AMBIGUOUS", f"review-<N>.txt ({', '.join(numbers.values())}) and legacy "
                                                     f"review-<sha>.txt ({', '.join(legacy)}) cannot be ordered "
                                                     "together; nothing is the last review"))
    elif st.review_scheme == "legacy":
        st.reviews.sort(key=lambda r: (commit_count(repo, r.candidate_sha) if r.candidate_sha else -1,
                                       r.verdict != APPROVE, r.file))
    if st.reviews:
        last, approves_head = st.reviews[-1], lambda r: (
            r.verdict == APPROVE and r.range_ok and st.base_sha is not None and r.base_sha == st.base_sha
            and r.candidate_sha == st.head_sha)
        st.last_verdict = last.verdict
        if st.review_scheme == "legacy":
            on_head = [r for r in st.reviews if r.candidate_sha == st.head_sha]
            st.approve_on_head = len(legacy) == len(names) and bool(on_head) and all(map(approves_head, on_head))
        else:
            st.approve_on_head = st.review_scheme == "numbered" and len(numbers) == len(names) and approves_head(last)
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
                                                           "elapsed time cannot be computed")]
    st.write_start = start.astimezone(CT).isoformat()
    elapsed = (now - start).total_seconds() / 60
    if elapsed < 0:
        return None, out + [Refusal("INVOCATIONS_UNPARSEABLE", f"write start {st.write_start} is after now {st.now}")]
    st.elapsed_minutes = elapsed  # same unrounded value the churn-time warning uses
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


def nonempty_evidence(slice_dir: str, names: tuple[str, ...]) -> bool:
    """True if one of `names` in slice_dir is a non-empty readable file.
    Unreadable files are not evidence; evidence_unreadability() refuses them."""
    for name in names:
        try:
            if (read_text(os.path.join(slice_dir, name)) or "").strip():
                return True
        except ValueError:
            continue
    return False


def evidence_unreadability(slice_dir: str) -> list[Refusal]:
    """An evidence file that is present but unreadable is refused in every phase,
    never treated as absent (KG-02c fail-closed, sibling of DIAGNOSIS_UNREADABLE)."""
    out = []
    for name in FABLE_EVIDENCE + ASTRA_EVIDENCE:
        path = os.path.join(slice_dir, name)
        if not os.path.lexists(path):
            continue
        try:
            read_text(path)
        except ValueError as exc:
            out.append(Refusal("EVIDENCE_UNREADABLE", str(exc)))
    return out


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


def churn_gate(st: State, elapsed: float | None, slice_dir: str) -> list[Refusal]:
    """D-015 amended 2026-12-02. Count and time never refuse. A third Request changes
    requires Fable+Astra evidence on write/fixup. A second restart still needs a
    diagnosis. Recurrence detection is not in this slice."""
    st.request_changes = max(st.file_request_changes, st.record_request_changes)
    st.request_changes_limit = WARN_AT_REQUEST_CHANGES
    st.minutes_limit = WARN_AT_MINUTES
    st.diagnose_due = st.restarts >= DIAGNOSE_AT_RESTARTS and not st.diagnosis_present
    st.fable_astra_present = (nonempty_evidence(slice_dir, FABLE_EVIDENCE)
                              and nonempty_evidence(slice_dir, ASTRA_EVIDENCE))
    st.fable_astra_due = (st.request_changes >= FABLE_ASTRA_AT_REQUEST_CHANGES
                          and not st.fable_astra_present)
    st.warnings = []
    if st.request_changes >= st.request_changes_limit:
        st.warnings.append({
            "code": "CHURN_REVIEWS",
            "detail": (f"{st.request_changes} request changes (warn at {st.request_changes_limit}); "
                       "not a hard stop under amended D-015"),
        })
    if elapsed is not None and elapsed >= st.minutes_limit:
        st.warnings.append({
            "code": "CHURN_TIME",
            "detail": (f"{st.elapsed_minutes} min since write start (warn at {st.minutes_limit}); "
                       "not a hard stop under amended D-015"),
        })
    out = []
    if st.fable_astra_due and st.phase in PROCESS_PHASES:
        out.append(Refusal("FABLE_ASTRA_REQUIRED",
                           f"{st.request_changes} request changes (Fable+Astra at "
                           f"{FABLE_ASTRA_AT_REQUEST_CHANGES}) and no non-empty Fable and Astra "
                           "evidence (troubleshoot-fable.md or fable.md, and troubleshoot-astra.md "
                           "or astra.md) in the slice dir"))
    if st.diagnose_due and st.phase in PROCESS_PHASES:
        why = f"; {st.diagnosis_error}, not a diagnosis" if st.diagnosis_error else ""
        out.append(Refusal("DIAGNOSE_REQUIRED", f"{st.restarts} restarts (diagnose at "
                                                f"{DIAGNOSE_AT_RESTARTS}) and no non-empty diagnosis.md in the slice "
                                                f"dir{why}"))
    return out


def evaluate(st: State, slice_dir: str, repo: str, now: datetime) -> list[Refusal]:
    """All checks. The guard never writes inside the --repo worktree or its git dirs
    (SLICE_DIR_IN_REPO) and reads no input through a symlink into them
    (INPUT_SYMLINK_IN_REPO); slice dirs elsewhere (including untracked folders of other
    checkouts) are allowed."""
    roots = repo_roots(repo)
    inside = [root for root in sorted(roots) if is_within(slice_dir, root)]
    out = [Refusal("SLICE_DIR_IN_REPO", f"slice dir {slice_dir} is inside {inside[0]}; nothing written")] \
        if inside else []
    out += input_links(slice_dir, roots) if os.path.isdir(slice_dir) else []
    git_state(st, repo)
    out += packet_state(st, slice_dir, repo)
    if os.path.isdir(slice_dir):
        out += review_state(st, slice_dir, repo)
    elapsed, problems = time_state(st, slice_dir, now)
    out += problems
    try:  # an unreadable diagnosis.md (dangling link, directory) is refused and is not a diagnosis
        st.diagnosis_present = bool((read_text(os.path.join(slice_dir, "diagnosis.md")) or "").strip())
    except ValueError as exc:
        st.diagnosis_error = str(exc)
        out.append(Refusal("DIAGNOSIS_UNREADABLE", str(exc)))
    extra_reviews = extra_minutes = 0
    try:
        record = read_record(os.path.join(slice_dir, "record.json"))
    except ValueError as exc:
        record = None
        out.append(Refusal("RECORD_UNREADABLE", str(exc)))
    else:
        extra_reviews, extra_minutes, st.override, problem = read_override(record)
        if extra_reviews or extra_minutes or st.override.startswith("approved by"):
            st.override = (st.override + "; ignored: no cap to raise under amended D-015"
                           if st.override.startswith("approved by") else st.override)
        out += [problem] if problem else []
        out += bind_record_reviews(st, record, repo)
        out += compare_record(st, record, repo)
    out += evidence_unreadability(slice_dir)
    if st.phase == "push":
        out += push_gate(st, record, repo)
    return out + churn_gate(st, elapsed, slice_dir)


def verdict_for(refusals: list[Refusal]) -> tuple[str, int]:
    """GUARD_STATE_UNWRITABLE first: a state the guard could not record is exit 2, never a
    process gate. Then the process gates (Fable+Astra, then diagnose) beat other refusals.
    Warnings never refuse."""
    codes = {r.code for r in refusals}
    if "GUARD_STATE_UNWRITABLE" in codes:
        return "refused", EXIT_REFUSED
    if "FABLE_ASTRA_REQUIRED" in codes:
        return "fable_astra_required", EXIT_DIAGNOSE
    if "DIAGNOSE_REQUIRED" in codes:
        return "diagnose_required", EXIT_DIAGNOSE
    return ("refused", EXIT_REFUSED) if refusals else ("ok", EXIT_OK)


TEMP_NAME_ATTEMPTS = 16  # tempfile.mkstemp would try tempfile.TMP_MAX (>= 10000) names; see make_temp_file
TEMP_OPEN_FLAGS = (os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NOINHERIT", 0)
                   | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0))


def make_temp_file(directory: str, prefix: str = "", suffix: str = "") -> tuple[int, str]:
    """(fd, absolute path) of a new empty file in `directory`, as tempfile.mkstemp gives
    (mode 0600 on POSIX, not inherited, binary; prefix and suffix kept), but trying at most
    TEMP_NAME_ATTEMPTS random names. As in mkstemp, a name that exists is retried, and so is
    a PermissionError on Windows while the directory exists and os.access calls it writable
    (the name may be a directory or a file being deleted). os.access ignores ACLs, so in a
    directory whose ACL denies creating files mkstemp tries tempfile.TMP_MAX names; here the
    bound ends it with FileExistsError naming the directory. Every other error is raised at
    once. The same function is in scripts/contract_digest.py and scripts/slice_guard.py
    (self-contained files); tests/test_bounded_temp.py keeps the two copies identical."""
    for _ in range(TEMP_NAME_ATTEMPTS):
        path = os.path.abspath(os.path.join(directory, f"{prefix}{os.urandom(6).hex()}{suffix}"))
        try:
            return os.open(path, TEMP_OPEN_FLAGS, 0o600), path
        except FileExistsError:
            continue
        except PermissionError:
            if os.name == "nt" and os.path.isdir(directory) and os.access(directory, os.W_OK):
                continue
            raise
    raise FileExistsError(errno.EEXIST, f"no usable temporary file name after {TEMP_NAME_ATTEMPTS} attempts: "
                                        f"{directory} may not be writable")


def write_json(path: str, doc: dict) -> None:
    """Write a new temp file in the same dir (make_temp_file: a bounded number of names), then
    os.replace it onto `path`, so a link at `path` is replaced, never written through, and
    `path` is never partly written. The temp file is removed on failure; if even that fails,
    a note naming it is added to the exception. LF on every platform. Mode 0644 where
    os.fchmod exists (not CPython < 3.13 on Windows, whose only mode bit is the read-only
    flag, which the temp file does not have)."""
    fd, tmp = make_temp_file(os.path.dirname(path), prefix=f".{os.path.basename(path)}.")
    try:
        with open(fd, "w", encoding="utf-8", newline="\n") as fh:
            if hasattr(os, "fchmod"):
                os.fchmod(fh.fileno(), 0o644)
            json.dump(doc, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException as exc:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        except OSError as cleanup:
            exc.add_note(f"the temp file {tmp} could not be removed ({os_error_text(cleanup)})")
        raise


def write_guard_state(slice_dir: str, payload: dict) -> Refusal | None:
    """`check` only: write guard-state.json, or the GUARD_STATE_UNWRITABLE refusal saying why
    it was not written (any OSError: the slice dir missing or unwritable, the temp file refused
    or no name left, a write or os.replace failing)."""
    path = os.path.join(slice_dir, "guard-state.json")
    if not os.path.isdir(slice_dir):
        return Refusal("GUARD_STATE_UNWRITABLE", f"{path} not written: the slice dir is not a directory")
    try:
        write_json(path, payload)
    except OSError as exc:
        notes = "".join(f"; {note}" for note in getattr(exc, "__notes__", ()))
        return Refusal("GUARD_STATE_UNWRITABLE", f"{path} not written ({os_error_text(exc)}){notes}; "
                                                 "any earlier guard-state.json is left as it was")
    return None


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
            f"{st.request_changes} (warn at {st.request_changes_limit})  elapsed {st.elapsed_minutes} "
            f"(warn at {st.minutes_limit}) min  diagnosis {st.diagnosis_present}  "
            f"fable+astra {st.fable_astra_present}  override {st.override}")
    git_line = (f"head {st.head_sha}  branch {st.branch or '(detached)'}  dirty {st.dirty}  base {st.base_sha}  "
                f"ancestor {st.base_is_ancestor}  commits since base {st.commits_since_base}  "
                f"last verdict {st.last_verdict}  approve on head {st.approve_on_head}  restarts {st.restarts}  "
                f"kitguide {st.kitguide_path} sha256 {st.kitguide_sha256}")
    warn_lines = [f"warning {w['code']}: {w['detail']}" for w in st.warnings]
    return "\n".join([head, git_line] + warn_lines + [f"{r.code}: {r.detail}" for r in refusals])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Slice guard: D-015 churn signals, slice state vs git, push gate.")
    parser.add_argument("command", choices=("check", "state"),
                        help="check writes guard-state.json; state writes nothing")
    parser.add_argument("--slice-dir", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--phase", required=True, choices=PHASES)
    parser.add_argument("--now", type=parse_now, help="ISO time with offset (default: the current time)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    now = args.now or datetime.now(UTC)
    try:
        slice_dir = real_path(args.slice_dir)
    except OSError as exc:  # unknown whether it is inside the repo: evaluate nothing, write nothing
        slice_dir = None
        refusals = [Refusal("PATH_UNRESOLVABLE", f"the real path of the slice dir {args.slice_dir} cannot be "
                                                 f"resolved ({os_error_text(exc)}); nothing evaluated or written")]
    st = State(slice=os.path.basename(slice_dir or os.path.normpath(args.slice_dir)), phase=args.phase,
               now=now.astimezone(CT).isoformat())
    if slice_dir is not None:
        try:
            refusals = evaluate(st, slice_dir, args.repo, now)
        except GitError as exc:  # nothing the guard computed can be trusted; write nothing
            refusals = [Refusal("REPO_UNREADABLE", str(exc))]
    verdict, code = verdict_for(refusals)
    payload = {"state": asdict(st), "refusals": [asdict(r) for r in refusals], "verdict": verdict}
    if args.command == "check" and not UNSAFE_TO_WRITE & {r.code for r in refusals}:
        unwritable = write_guard_state(slice_dir, payload)
        if unwritable is not None:  # printed, never silently green; nothing (partial) was written; exit 2
            refusals.append(unwritable)
            verdict, code = verdict_for(refusals)
            payload = {"state": asdict(st), "refusals": [asdict(r) for r in refusals], "verdict": verdict}
    print(json.dumps(payload, indent=2) if args.json else render_text(st, refusals, verdict, code))
    return code


if __name__ == "__main__":
    sys.exit(main())
