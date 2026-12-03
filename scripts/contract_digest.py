#!/usr/bin/env python3
"""Contract digest guard (KGD-C1). One digest over the official vendored contract set
(coach MODULE §2.1), pinned in contract/vendor-set.json, checked against this repo's tree,
a git revision of it, or the App's vendored copy (contract/waypoint-v1/).

    python3 scripts/contract_digest.py compute|check|update
        [--source-root DIR | --rev REV [--repo DIR]] [--vendor-root DIR [--strict]]
        [--manifest FILE] [--digest sha256:HEX] [--json]

Reference: --source-root (default: this repo) or --rev, a commit of --repo read with
read-only git verbs (never the working tree). Checked side: the reference, or --vendor-root
(files at their `vendor` paths). Digest: sha256 of b"kitguide-contract-digest v1\\n" plus
"<vendor>\\t<sha256 of raw bytes>\\n" per entry sorted by vendor; nothing is normalised.
Exit 0 ok, 1 drift, 2 refused (fail closed; unreadable is never absent or empty).
Stdlib only, Python >= 3.11. The script opens no network connection; git runs with
GIT_NO_LAZY_FETCH=1 (see docs/contract-digest.md for older git). Details: docs/contract-digest.md.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = "contract/vendor-set.json"
FORMAT, VERSION = "kitguide-vendor-set", 1
HEADER = b"kitguide-contract-digest v1\n"
MAX_BYTES = 1 << 20  # 1 MiB per file
ROLES = ("schema", "example")
SCAN = (("contract", ".schema.json"), ("companion/schema", ".json"))  # must be classified
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
PIN = re.compile(r'("digest"\s*:\s*")(sha256:[0-9a-f]{64})(")')
READ_ONLY_GIT = frozenset({"rev-parse", "ls-tree", "cat-file"})
REGULAR_MODES = ("100644", "100755")
# `git ls-tree -l` record: mode, type, object id, size (padded; '-' for a tree), tab, name
LS_TREE_RECORD = re.compile(r"([0-7]{6}) (blob|tree|commit) ([0-9a-f]{40}|[0-9a-f]{64}) +(-|[0-9]+)\t(.+)",
                            re.DOTALL)
EXIT_OK, EXIT_DRIFT, EXIT_REFUSED = 0, 1, 2
OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | \
    getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)


class Refused(Exception):
    """Exit 2: an input the guard cannot read exactly. Nothing is reported as ok."""


class GitFailed(Refused):
    """A git command ran and exited non-zero."""


class OutputFailed(Exception):
    """The report could not be written to stdout (closed, full, broken pipe): exit 2."""


def why(exc: BaseException) -> str:
    return (exc.strerror if isinstance(exc, OSError) else None) or str(exc) or type(exc).__name__


SEPARATORS = "".join(sorted({"/", os.sep, os.altsep or "/"}))


def dotdot_problem(path: str) -> str | None:
    """Why a path argument is refused, or None. A '..' segment is never collapsed textually
    (`absent/..` is not '.', and `link/..` is the link target's parent for the OS)."""
    if ".." in re.split(f"[{re.escape(SEPARATORS)}]", path):
        return "has a '..' segment (refused, never collapsed; give the path without '..')"
    return None


def directory_spelling(path: str) -> str:
    """path without trailing separators and trailing '/.' segments, nothing else: `link/` and
    `link/.` would make lstat follow the link. Sound because the result must itself be a
    directory (check_dir); nothing in the middle of the path is touched (the OS resolves it)."""
    while True:
        for sep in SEPARATORS:
            if len(path) > 1 and path.endswith(sep):
                path = path[:-1]
                break
            if len(path) > 2 and path.endswith(sep + "."):
                path = path[:-2]
                break
        else:
            return path


def check_dir(path: str, what: str) -> str:
    """path (trailing '/' and '/.' removed, otherwise as given) if it is itself a directory that
    can be listed: lstat, never followed, so a symlink is refused; a '..' segment is refused.
    What lies above it is the caller's responsibility."""
    problem = dotdot_problem(path)
    if problem:
        raise Refused(f"{what} {path!r} {problem}")
    path = directory_spelling(path)
    try:
        st = os.lstat(path)
    except FileNotFoundError as exc:
        raise Refused(f"{what} {path!r} does not exist") from exc
    except (OSError, ValueError) as exc:
        raise Refused(f"{what} {path!r} is unreadable: {why(exc)}") from exc
    if stat.S_ISLNK(st.st_mode):
        raise Refused(f"{what} {path!r} is a symlink")
    if not stat.S_ISDIR(st.st_mode):
        raise Refused(f"{what} {path!r} is not a directory")
    try:  # list to the end: a listing can fail at open or at any later entry
        with os.scandir(path) as it:
            list(it)
    except (OSError, ValueError) as exc:
        raise Refused(f"{what} {path!r} cannot be listed: {why(exc)}") from exc
    return path


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest_of(pairs: list[tuple[str, str]]) -> str:
    """pairs: (vendor path, sha256 hex). Order-independent: sorted by vendor bytes."""
    body = HEADER + b"".join(f"{v}\t{h}\n".encode() for v, h in sorted(pairs, key=lambda p: p[0].encode()))
    return "sha256:" + sha256(body)


def read_file(path: str, what: str) -> bytes:
    """Bytes of one regular file of at most MAX_BYTES; Refused for anything else."""
    return read_file_stat(path, what)[0]


def read_file_stat(path: str, what: str) -> tuple[bytes, os.stat_result]:
    """read_file, plus the fstat of the file that was read (its identity for update)."""
    try:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            raise Refused(f"{what} is a symlink")
        if not stat.S_ISREG(st.st_mode):
            raise Refused(f"{what} is not a regular file")
        if st.st_size > MAX_BYTES:
            raise Refused(f"{what} is over 1 MiB")
        with open(os.open(path, OPEN_FLAGS), "rb") as fh:
            st = os.fstat(fh.fileno())
            if not stat.S_ISREG(st.st_mode):
                raise Refused(f"{what} is not a regular file")
            data = fh.read(MAX_BYTES + 1)
    except (OSError, ValueError) as exc:
        raise Refused(f"{what} is unreadable: {why(exc)}") from exc
    if len(data) > MAX_BYTES:
        raise Refused(f"{what} is over 1 MiB")
    return data, st


def identity(st: os.stat_result) -> tuple[int, int, int, int]:
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def name_problem(value: str) -> str | None:
    """Why a path or file name cannot appear in a digest line or a report, or None. A control
    character (C0, DEL, C1 such as U+0085) or a Unicode line or paragraph separator (U+2028,
    U+2029) would make the digest lines ambiguous or forge report lines."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return "is not valid UTF-8"
    if any(c == "\x7f" or unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in value):
        return "has a control character (or a Unicode line or paragraph separator)"
    return None


class DirTree:
    """Files under a directory, addressed by manifest paths. No symlink anywhere below the root."""

    def __init__(self, root: str, label: str):
        self.root, self.label = check_dir(root, f"{label} root"), label

    def _resolve(self, rel: str, what: str, is_dir: bool) -> str | None:
        """Local path of rel, each component checked with lstat: never a symlink, every parent a
        directory (and rel too if is_dir). None only when a component is absent."""
        parts, path = rel.split("/"), self.root
        for i, part in enumerate(parts):
            path = os.path.join(path, part)
            try:
                st = os.lstat(path)
            except FileNotFoundError:
                return None
            except (OSError, ValueError) as exc:
                raise Refused(f"{what} is unreadable: {why(exc)}") from exc
            if stat.S_ISLNK(st.st_mode):
                raise Refused(f"{what}: {'/'.join(parts[:i + 1])} is a symlink")
            if (is_dir or i < len(parts) - 1) and not stat.S_ISDIR(st.st_mode):
                raise Refused(f"{what}: {'/'.join(parts[:i + 1])} is not a directory")
        return path

    def read(self, rel: str, what: str | None = None) -> bytes | None:
        """None only when nothing is at the path (or a parent directory is absent)."""
        what = what if what is not None else f"{self.label} {rel}"
        path = self._resolve(rel, what, is_dir=False)
        return None if path is None else read_file(path, what)

    def files(self, top: str = "") -> list[str]:
        """Every regular file under top (absent top: none). Refused, never skipped: a directory
        that cannot be listed, a symlink, anything else that is not a directory or a regular
        file, a name that is not UTF-8 or has a control character."""
        base = self._resolve(top, f"{self.label} {top}/", is_dir=True) if top else self.root
        out: list[str] = []
        todo = [(base, top)] if base is not None else []
        while todo:  # iterative: no recursion limit on a deep tree
            path, rel = todo.pop()
            for entry in self._entries(path, rel):
                name = f"{rel}/{entry.name}" if rel else entry.name
                problem = name_problem(entry.name)
                if problem:
                    raise Refused(f"{self.label} {name!r}: the name {problem}")
                try:
                    mode = entry.stat(follow_symlinks=False).st_mode
                except (OSError, ValueError) as exc:
                    raise Refused(f"{self.label} {name} is unreadable: {why(exc)}") from exc
                if stat.S_ISLNK(mode):
                    raise Refused(f"{self.label} {name} is a symlink")
                if stat.S_ISDIR(mode):
                    todo.append((entry.path, name))
                elif stat.S_ISREG(mode):
                    out.append(name)
                else:
                    raise Refused(f"{self.label} {name} is not a regular file")
        return sorted(out)

    def _entries(self, path: str, rel: str) -> list:
        try:
            with os.scandir(path) as it:
                return list(it)
        except (OSError, ValueError) as exc:
            raise Refused(f"{self.label} {rel or '.'}/ cannot be listed: {why(exc)}") from exc


def git(repo: str, verb: str, *args: str) -> bytes:
    """stdout of one read-only git command (Refused on any failure); a verb outside
    READ_ONLY_GIT is a programming error (ValueError), never run."""
    if verb not in READ_ONLY_GIT:
        raise ValueError(f"contract_digest only runs read-only git verbs {sorted(READ_ONLY_GIT)}, not {verb!r}")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    # No lock files, literal paths, no replace refs, never a lazy fetch from a promisor remote
    # (partial clone: git >= 2.44 honours GIT_NO_LAZY_FETCH), never a credential prompt.
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_LITERAL_PATHSPECS="1", GIT_NO_REPLACE_OBJECTS="1",
               GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")
    try:
        proc = subprocess.run(["git", "-C", repo, verb, *args], capture_output=True, env=env)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise Refused(f"git could not run: {why(exc)}") from exc
    if proc.returncode != 0:
        raise GitFailed(f"git {verb} {' '.join(args[-2:])} failed (exit {proc.returncode})")
    return proc.stdout


class GitTree:
    """Blobs of one commit, read with rev-parse / ls-tree / cat-file only."""

    def __init__(self, repo: str, rev: str):
        repo = check_dir(repo, "repo")
        if not rev or rev.startswith("-") or "\0" in rev:
            raise Refused(f"unknown rev {rev!r}")
        try:
            out = git(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
        except GitFailed as exc:
            raise Refused(f"unknown rev {rev!r} in {repo!r}") from exc
        if not re.fullmatch(rb"[0-9a-f]{40}\n|[0-9a-f]{64}\n", out):  # exactly one id and a newline
            raise Refused(f"unknown rev {rev!r}: git rev-parse printed {out[:200]!r}")
        self.sha = out[:-1].decode("ascii")
        self.repo, self.label = repo, f"rev {self.sha}"

    def _ls(self, path: str, recursive: bool = False) -> list[tuple[str, ...]]:
        """(mode, type, oid, size, name) rows of `git ls-tree -l [-r] <sha> -- path`. Strict:
        complete NUL-terminated records only, each well formed and naming path (or, with -r, a
        path under it), no name twice; anything else (truncated, reshaped output) is Refused."""
        out = git(self.repo, "ls-tree", "-z", "-l", *(["-r"] if recursive else []), "--full-tree",
                  self.sha, "--", path)
        if out and not out.endswith(b"\0"):
            raise Refused(f"{self.label}: cannot list {path}: git ls-tree output is truncated (no final NUL)")
        rows, names = [], set()
        for rec in out[:-1].split(b"\0") if out else []:
            try:
                m = LS_TREE_RECORD.fullmatch(rec.decode("utf-8"))
            except UnicodeDecodeError as exc:
                raise Refused(f"{self.label}: cannot list {path}: {exc}") from exc
            if not m:
                raise Refused(f"{self.label}: cannot list {path}: malformed git ls-tree record {rec[:200]!r}")
            name = m.group(5)
            problem = name_problem(name)
            if problem:
                raise Refused(f"{self.label} {name!r}: the name {problem}")
            if name in names or not (name == path or recursive and name.startswith(path + "/")):
                raise Refused(f"{self.label}: cannot list {path}: git ls-tree printed an unexpected "
                              f"entry {name!r}")
            names.add(name)
            rows.append(m.groups())
        return rows

    def _check_parents(self, rel: str) -> None:
        """For a path with no entry: Refused if a leading component exists but is not a tree
        (a symlinked or file parent hides the path; it is not simply absent)."""
        parts = rel.split("/")
        for i in range(1, len(parts)):
            prefix = "/".join(parts[:i])
            rows = [r for r in self._ls(prefix) if r[4] == prefix]
            if not rows:
                return
            if rows[0][0] == "120000":
                raise Refused(f"{self.label} {rel}: {prefix} is a symlink")
            if rows[0][1] != "tree":
                raise Refused(f"{self.label} {rel}: {prefix} is not a directory (mode {rows[0][0]})")

    def read(self, rel: str) -> bytes | None:
        rows = [r for r in self._ls(rel) if r[4] == rel]
        if not rows:
            self._check_parents(rel)
            return None
        mode, kind, oid, size, _ = rows[0]
        if mode == "120000":
            raise Refused(f"{self.label} {rel} is a symlink")
        if kind != "blob" or mode not in REGULAR_MODES:
            raise Refused(f"{self.label} {rel} is not a regular file (mode {mode})")
        if not size.isdigit() or int(size) > MAX_BYTES:
            raise Refused(f"{self.label} {rel} is over 1 MiB")
        data = git(self.repo, "cat-file", "blob", oid)
        if len(data) != int(size):
            raise Refused(f"{self.label} {rel}: blob size changed while reading")
        algo = hashlib.sha1 if len(oid) == 40 else hashlib.sha256  # the repo's object format
        if algo(b"blob %d\0" % len(data) + data).hexdigest() != oid:
            raise Refused(f"{self.label} {rel}: git cat-file output does not match object id {oid}")
        return data

    def files(self, top: str) -> list[str]:
        """Every regular file under top (absent top: none). Refused: top or a parent of it that
        is not a tree, and any symlink or submodule under top."""
        rows = self._ls(top, recursive=True)
        if not rows:
            self._check_parents(top)
        for mode, _, _, _, name in rows:
            if mode == "120000":
                raise Refused(f"{self.label} {name} is a symlink")
            if name == top:
                raise Refused(f"{self.label} {top} is not a directory (mode {mode})")
            if mode not in REGULAR_MODES:
                raise Refused(f"{self.label} {name} is not a regular file (mode {mode})")
        return sorted(r[4] for r in rows)


def strict_json(data: bytes, what: str):
    def no_duplicates(pairs):
        keys = [k for k, _ in pairs]
        if len(keys) != len(set(keys)):
            raise ValueError(f"duplicate key {sorted(k for k in set(keys) if keys.count(k) > 1)}")
        return dict(pairs)

    def no_constants(name):
        raise ValueError(f"{name} is not JSON")

    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=no_duplicates, parse_constant=no_constants)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise Refused(f"{what} is not strict UTF-8 JSON: {exc}") from exc


def check_path(value, what: str) -> str:
    if not isinstance(value, str) or not value:
        raise Refused(f"{what} must be a non-empty string")
    problem = name_problem(value)
    if problem:
        raise Refused(f"{what} {value!r} {problem}")
    if value.startswith("/") or any(c in value for c in "\\:\0"):
        raise Refused(f"{what} {value!r} is absolute or has a backslash, ':' or NUL")
    if any(seg in ("", ".", "..") for seg in value.split("/")):
        raise Refused(f"{what} {value!r} has an empty, '.' or '..' segment")
    return value


def check_keys(obj, required: set, optional: set, what: str) -> None:
    if not isinstance(obj, dict):
        raise Refused(f"{what} is not an object")
    if not required <= obj.keys() <= required | optional:
        raise Refused(f"{what} keys {sorted(obj)} are not {sorted(required)} (+ optional {sorted(optional)})")


def parse_manifest(data: bytes, what: str) -> dict:
    doc = strict_json(data, what)
    if not isinstance(doc, dict):
        raise Refused(f"{what} is not a JSON object")
    if doc.get("format") != FORMAT or type(doc.get("version")) is not int or doc["version"] != VERSION:
        raise Refused(f"{what}: unknown format/version {doc.get('format')!r}/{doc.get('version')!r}, "
                      f"expected {FORMAT!r}/{VERSION}")
    check_keys(doc, {"format", "version", "digest", "files", "not_vendored"}, {"description"}, what)
    if not isinstance(doc["digest"], str) or not DIGEST.fullmatch(doc["digest"]):
        raise Refused(f"{what}: digest {doc['digest']!r} is not sha256:<64 lowercase hex>")
    if not isinstance(doc.get("description", ""), str):
        raise Refused(f"{what}: description is not a string")
    if not isinstance(doc["files"], list) or not doc["files"] or not isinstance(doc["not_vendored"], list):
        raise Refused(f"{what}: files must be a non-empty list and not_vendored a list")
    sources, vendors = [], []
    for i, f in enumerate(doc["files"]):
        check_keys(f, {"source", "vendor", "role"}, set(), f"{what} files[{i}]")
        sources.append(check_path(f["source"], f"files[{i}].source"))
        vendors.append(check_path(f["vendor"], f"files[{i}].vendor"))
        if f["role"] not in ROLES:
            raise Refused(f"{what} files[{i}].role {f['role']!r} is not one of {ROLES}")
    for i, n in enumerate(doc["not_vendored"]):
        check_keys(n, {"source", "reason"}, set(), f"{what} not_vendored[{i}]")
        sources.append(check_path(n["source"], f"not_vendored[{i}].source"))
        if not isinstance(n["reason"], str) or not n["reason"].strip():
            raise Refused(f"{what} not_vendored[{i}].reason must be a non-empty string")
    for kind, values in (("source", sources), ("vendor", vendors), ("vendor (case-insensitive)",
                                                                    [v.casefold() for v in vendors])):
        dups = sorted({v for v in values if values.count(v) > 1})
        if dups:
            raise Refused(f"{what}: duplicate {kind} {dups}")
    return doc


def crlf_only(a: bytes, b: bytes) -> bool:
    return a != b and a.replace(b"\r\n", b"\n") == b.replace(b"\r\n", b"\n")


def evaluate(a: argparse.Namespace) -> tuple[dict, dict, bytes, str | None]:
    """(payload, manifest doc, manifest bytes, manifest path or None for --rev)."""
    if a.rev is not None:
        ref = GitTree(a.repo if a.repo is not None else ROOT, a.rev)
        raw, mpath = ref.read(MANIFEST), None
        if raw is None:
            raise Refused(f"{MANIFEST} does not exist at rev {a.rev!r} ({ref.sha})")
    else:
        ref = DirTree(a.source_root if a.source_root is not None else ROOT, "source")
        if a.manifest is not None:  # itself not a symlink (read_file); its parent is checked like a root
            mpath = a.manifest  # as given, never normalised: `file/.` stays a path the OS refuses
            check_dir(os.path.dirname(mpath) or os.curdir, "manifest directory")
            raw = read_file(mpath, "manifest")
        else:  # under the source root: same guarded lookup as every other file (no symlinked parent)
            mpath = os.path.join(ref.root, *MANIFEST.split("/"))
            raw = ref.read(MANIFEST, f"manifest {MANIFEST}")
            if raw is None:
                raise Refused(f"manifest {MANIFEST} does not exist under the source root")
    doc = parse_manifest(raw, "manifest")
    vendor = DirTree(a.vendor_root, "vendor") if a.vendor_root is not None else None
    rows, problems, pairs = [], [], []
    present: dict[str, bool] = {}  # reference path -> it was read (True) or absent (False)
    vendor_present: dict[str, bool] = {}
    for f in sorted(doc["files"], key=lambda f: f["vendor"].encode()):
        want = ref.read(f["source"])
        present[f["source"]] = want is not None
        got = vendor.read(f["vendor"]) if vendor else want
        if vendor:
            vendor_present[f["vendor"]] = got is not None
        row = {"vendor": f["vendor"], "source": f["source"], "role": f["role"], "status": "ok", "side": None,
               "sha256": sha256(got) if got is not None else None, "hint": None,
               "expected": sha256(want) if vendor and want is not None else None}
        if got is None or want is None:
            side = "both" if got is None and want is None and vendor else "source" if want is None else "vendor"
            row.update(status="MISSING", side=side)
            what = "source and vendor files" if side == "both" else f"{side} file"
            problems.append(("MISSING", f"{what} for {f['vendor']} ({f['source']}) not found"))
        elif got != want:
            row.update(status="MISMATCH", hint="only CRLF vs LF line endings differ; copy byte for byte, "
                       "never normalise" if crlf_only(got, want) else None)
            problems.append(("MISMATCH", f"{f['vendor']}: expected {row['expected']} actual {row['sha256']}"
                             + (f" ({row['hint']})" if row["hint"] else "")))
        if got is not None and want is not None:  # both sides read: only then does it count
            pairs.append((f["vendor"], row["sha256"]))
        rows.append(row)
    complete = len(pairs) == len(rows)  # every file read on every side, else no digest at all
    digest = digest_of(pairs) if complete else None
    extra, unclassified, nv_missing = [], [], []
    if vendor:
        listed = {f["vendor"] for f in doc["files"]}
        # The --manifest file itself is not EXTRA: matched by its path only, never by inode, so a
        # hard link to it elsewhere under the vendor root is still EXTRA.
        try:  # strict: an lstat error anywhere on the way is raised, never swallowed by the stdlib
            skip = os.path.normcase(os.path.realpath(mpath, strict=True)) if a.manifest is not None else None
            vroot = os.path.realpath(vendor.root, strict=True)
        except (OSError, ValueError) as exc:
            raise Refused(f"cannot resolve the manifest or vendor root path: {why(exc)}") from exc
        listing = vendor.files()
        reconcile("vendor", vendor_present, set(listing))
        for p in listing:
            if p in listed or os.path.normcase(os.path.join(vroot, *p.split("/"))) == skip:
                continue
            if vendor.read(p) is None:  # same guards as a listed file: symlink, size, readable
                raise Refused(f"vendor {p} disappeared while it was being checked")
            extra.append(p)
        if a.strict:
            problems += [("EXTRA", f"{p} is under the vendor root but not in the manifest") for p in extra]
    else:
        known = {f["source"] for f in doc["files"]} | {n["source"] for n in doc["not_vendored"]}
        listing = {top: ref.files(top) for top, _ in SCAN}
        unclassified = sorted(p for top, suffix in SCAN for p in listing[top]
                              if p.endswith(suffix) and p not in known)
        for p in unclassified:  # read like a listed file: unreadable, oversize, ... refuse, never drift
            if ref.read(p) is None:
                raise Refused(f"{ref.label} {p} disappeared while it was being checked (changed)")
        # Guarded read, like a listed file: only a truly absent entry is drift; anything else refuses.
        for n in doc["not_vendored"]:
            present[n["source"]] = ref.read(n["source"]) is not None
        nv_missing = sorted(n["source"] for n in doc["not_vendored"] if not present[n["source"]])
        # Every manifest path under a scanned top must agree with that top's listing.
        listed_paths = {p for paths in listing.values() for p in paths}
        reconcile(ref.label, {p: ok for p, ok in present.items()
                              if any(p.startswith(top + "/") for top, _ in SCAN)}, listed_paths)
        problems += [("UNCLASSIFIED", f"{p} is in neither files nor not_vendored") for p in unclassified]
        problems += [("NOT_VENDORED_MISSING", f"not_vendored {p} does not exist") for p in nv_missing]
    if a.command == "check" and digest is not None:  # --digest overrides the pin (Acceptance 3)
        if a.digest is not None:
            if digest != a.digest:
                problems.append(("DIGEST_MISMATCH", f"computed {digest}, --digest {a.digest}"))
        elif digest != doc["digest"]:
            problems.append(("STALE_PIN", f"computed {digest}, manifest pins {doc['digest']}"))
    mode = "vendor" if vendor else "rev" if a.rev is not None else "source"
    payload = {"command": a.command, "mode": mode, "rev": getattr(ref, "sha", None), "files": rows,
               "extra": extra, "unclassified": unclassified, "not_vendored_missing": nv_missing,
               "digest": digest, "pinned": doc["digest"], "expected_digest": a.digest,
               "problems": [{"code": c, "detail": d} for c, d in problems]}
    return payload, doc, raw, mpath


def reconcile(label: str, present: dict[str, bool], listing: set[str]) -> None:
    """Refused unless every path read (True) is in the directory listing and every path found
    absent (False) is not: otherwise the tree changed between the read and the listing."""
    odd = sorted(p for p, ok in present.items() if ok != (p in listing))
    if odd:
        raise Refused(f"{label} changed while it was being checked: {odd} read and listing disagree "
                      "(added or removed meanwhile, or a name that differs only in case)")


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
    once. The same function is in scripts/contract_digest.py, scripts/slice_guard.py and
    waypoint/raid_readiness.py (self-contained files); tests/test_bounded_temp.py keeps the
    three copies identical."""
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


def write_pin(path: str, raw: bytes, doc: dict, digest: str) -> None:
    """Replace only the digest value in the manifest text, then os.replace a temp file onto it.
    path is the manifest path evaluate() read; its directory is checked again (directory, not a
    symlink) and the manifest re-read right before the write. The identity of the file re-read
    (device, inode, size, mtime) is compared again immediately before os.replace; a change
    refuses. Any failure is Refused with the manifest untouched and the temp file removed (or
    named, if even that fails)."""
    text = raw.decode("utf-8")
    hits = list(PIN.finditer(text))
    if len(hits) != 1 or hits[0].group(2) != doc["digest"]:
        raise Refused("manifest: cannot find exactly one \"digest\": \"sha256:...\" to rewrite")
    new = text[:hits[0].start(2)] + digest + text[hits[0].end(2):]
    if parse_manifest(new.encode("utf-8"), "rewritten manifest") != {**doc, "digest": digest}:
        raise Refused("manifest: rewriting the digest would change something else")
    parent = check_dir(os.path.dirname(path) or os.curdir, "manifest directory")
    current, st = read_file_stat(path, "manifest")
    if current != raw:
        raise Refused("manifest changed while it was being updated; nothing written")
    seen, mode = identity(st), stat.S_IMODE(st.st_mode)
    try:
        fd, tmp = make_temp_file(parent, prefix=".vendor-set.")  # bounded: a denied directory is refused
    except (OSError, ValueError) as exc:
        raise Refused(f"manifest: cannot prepare the update: {why(exc)}; nothing written") from exc
    try:
        with open(fd, "wb") as fh:
            fh.write(new.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
            if hasattr(os, "fchmod"):
                os.fchmod(fh.fileno(), mode)
        if not hasattr(os, "fchmod"):
            os.chmod(tmp, mode)
        if identity(os.lstat(path)) != seen:  # last check; the race window left is documented
            raise Refused("manifest changed while it was being updated; nothing written")
        os.replace(tmp, path)
    except BaseException as exc:
        left = None
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        except OSError:
            left = tmp
        note = f"; could not remove temp file {left}" if left else ""
        if isinstance(exc, Refused):
            raise Refused(f"{exc}{note}") from exc
        if not isinstance(exc, (OSError, ValueError)):
            raise
        raise Refused(f"manifest: update failed: {why(exc)}; manifest left unchanged{note}") from exc


def flag_conflict(a: argparse.Namespace) -> str | None:
    if a.rev is not None and a.source_root is not None:
        return "--rev and --source-root are two different references; give one"
    if a.repo is not None and a.rev is None:
        return "--repo only goes with --rev"
    if a.rev is not None and a.manifest is not None:
        return "--rev reads the manifest from the commit; --manifest conflicts"
    if a.strict and a.vendor_root is None:
        return "--strict only applies with --vendor-root"
    if a.digest is not None and a.command != "check":
        return "--digest only applies to check"
    if a.command == "update" and (a.vendor_root is not None or a.rev is not None):
        return "update is source-root mode only"
    return None


def render(p: dict) -> str:
    rev = f", rev {p['rev']}" if p["rev"] is not None else ""
    lines = [f"contract digest {p['command']} ({p['mode']}{rev})"]
    for f in p["files"]:
        if f["status"] == "ok":
            lines.append(f"  ok        {f['vendor']}  {f['sha256']}")
        elif f["status"] == "MISSING":
            lines.append(f"  MISSING   {f['vendor']}  ({f['side']} copy of {f['source']} not found)")
        else:
            lines.append(f"  MISMATCH  {f['vendor']}  expected {f['expected']} actual {f['sha256']}"
                         + (f"  hint: {f['hint']}" if f["hint"] else ""))
    lines += [f"  EXTRA     {e}  (not in the manifest)" for e in p["extra"]]
    lines += [f"  UNCLASSIFIED  {u}" for u in p["unclassified"]]
    lines += [f"  NOT_VENDORED_MISSING  {n}" for n in p["not_vendored_missing"]]
    lines.append("digest  " + (p["digest"] if p["digest"] is not None else "(not computed: a file is missing)"))
    lines.append(f"pinned  {p['pinned']}"
                 + (f"  --digest {p['expected_digest']}" if p["expected_digest"] is not None else ""))
    lines += [f"{q['code']}: {q['detail']}" for q in p["problems"]]
    lines.append(f"result {p['result']} (exit {p['exit']})")
    return "\n".join(lines)


class Once(argparse.Action):
    """Store an option; giving it twice is a usage error (exit 2). argparse would keep only the
    last value, so a bad first value (`--digest garbage --digest <pin>`) would never be seen."""

    def __call__(self, parser, namespace, values, option_string=None):
        given = vars(namespace).setdefault("_given", set())
        if self.dest in given:
            raise argparse.ArgumentError(self, "given more than once")
        given.add(self.dest)
        setattr(namespace, self.dest, True if self.nargs == 0 else values)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Digest guard for the vendored contract set (KGD-C1).")
    parser.add_argument("command", choices=("compute", "check", "update"))
    for flag, text in (("--source-root", "reference tree (default: this repo)"),
                       ("--rev", "reference commit of --repo instead of a tree"),
                       ("--repo", "git repo for --rev (default: this repo)"),
                       ("--vendor-root", "check the files at their vendor paths under DIR"),
                       ("--manifest", f"manifest file (default: <source-root>/{MANIFEST})"),
                       ("--digest", "check: expected digest sha256:<64 hex> instead of the pin")):
        parser.add_argument(flag, action=Once, help=text)
    parser.add_argument("--strict", action=Once, nargs=0, default=False,
                        help="EXTRA files under --vendor-root are drift")
    parser.add_argument("--json", action=Once, nargs=0, default=False)
    try:
        a = parser.parse_args(argv)
    except SystemExit as exc:  # usage errors are refusals (argparse already exits 2)
        return exc.code if isinstance(exc.code, int) else EXIT_REFUSED
    try:
        return execute(a)
    except OutputFailed as exc:  # stdout is gone: never retried there, stderr says so
        return say_refused(f"cannot write the report to stdout: {exc}")
    except Refused as exc:
        return refuse(a, str(exc))
    except Exception as exc:  # last resort: never a traceback, never exit 0/1 (KeyboardInterrupt passes)
        return refuse(a, f"internal error: {type(exc).__name__}: {why(exc)}")


def emit(text: str) -> None:
    """Write text and a newline to stdout and flush now, so a full disk, closed stdout or broken
    pipe is seen here (exit 2), not at interpreter shutdown (exit 120) or never (stdout None)."""
    out = sys.stdout
    if out is None:
        raise OutputFailed("stdout is closed")
    try:
        out.write(text + "\n")
        out.flush()
    except (OSError, ValueError) as exc:
        raise OutputFailed(why(exc)) from exc


def say_refused(msg: str) -> int:
    """The refusal line on stderr; if even stderr fails, the exit code still says 2."""
    with contextlib.suppress(Exception):
        print(f"REFUSED (exit 2): {msg}", file=sys.stderr, flush=True)
    return EXIT_REFUSED


def refuse(a: argparse.Namespace, msg: str) -> int:
    """Report a refusal (exit 2): JSON on stdout with --json, else stderr. If the JSON cannot be
    written, stderr says so with the refusal; the exit stays 2."""
    if a.json:
        try:
            emit(json.dumps({"command": a.command, "error": msg, "exit": EXIT_REFUSED,
                             "result": "refused"}, indent=2, sort_keys=True))
            return EXIT_REFUSED
        except OutputFailed as exc:
            msg = f"{msg} (and the JSON report could not be written to stdout: {exc})"
    return say_refused(msg)


VALUE_FLAGS = ("source_root", "vendor_root", "repo", "manifest", "rev", "digest")


def blank_flag(a: argparse.Namespace) -> str | None:
    """The first value flag given as an empty or all-whitespace string. Given means `is not
    None`; a blank value is never "not given" (that would check the default repo or '.')."""
    for name in VALUE_FLAGS:
        value = getattr(a, name)
        if value is not None and not value.strip():
            return "--" + name.replace("_", "-")
    return None


PATH_FLAGS = ("source_root", "vendor_root", "repo", "manifest")


def execute(a: argparse.Namespace) -> int:
    blank = blank_flag(a)
    if blank:
        raise Refused(f"{blank} must not be empty")
    for name in PATH_FLAGS:  # used as given (never normalised), so '..' is refused up front
        value = getattr(a, name)
        problem = dotdot_problem(value) if value is not None else None
        if problem:
            raise Refused(f"--{name.replace('_', '-')} {value!r} {problem}")
    conflict = flag_conflict(a)
    if conflict:
        raise Refused(f"conflicting flags: {conflict}")
    if a.digest is not None and not DIGEST.fullmatch(a.digest):
        raise Refused(f"--digest {a.digest!r} is not sha256:<64 lowercase hex>")
    payload, doc, raw, mpath = evaluate(a)
    code = EXIT_DRIFT if payload["problems"] else EXIT_OK
    if a.command == "update":
        payload["updated"] = False
        # Only with every file read on both sides (digest not None) and nothing else wrong.
        if code == EXIT_OK and payload["digest"] is not None and payload["digest"] != doc["digest"]:
            write_pin(mpath, raw, doc, payload["digest"])
            payload.update(updated=True, pinned=payload["digest"])
    payload.update(result="drift" if code else "ok", exit=code)
    try:
        emit(json.dumps(payload, indent=2, sort_keys=True) if a.json else render(payload))
    except OutputFailed as exc:
        if payload.get("updated"):
            raise OutputFailed(f"{exc}; note: the manifest digest was updated to {payload['digest']} "
                               f"before the report failed") from exc
        raise
    return code


def drop_unwritten_output(code: int) -> int:
    """After main: a report that could not be written may still sit in the stdout buffer, and
    the interpreter's shutdown flush would fail again and exit 120. Point the descriptor at
    os.devnull so the leftover bytes drain harmlessly; main already reported the failure (exit
    2). Process-level, so only for the command line, never for main() called in-process."""
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            stream.flush()
        except (OSError, ValueError):
            code = code or EXIT_REFUSED
            with contextlib.suppress(OSError, ValueError):
                devnull = os.open(os.devnull, os.O_WRONLY)
                try:
                    os.dup2(devnull, stream.fileno())
                finally:
                    os.close(devnull)
    return code


if __name__ == "__main__":
    sys.exit(drop_unwritten_output(main()))
