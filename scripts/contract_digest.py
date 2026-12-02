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
Stdlib only, Python >= 3.11, no network. Details: docs/contract-digest.md.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile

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
EXIT_OK, EXIT_DRIFT, EXIT_REFUSED = 0, 1, 2
OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | \
    getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)


class Refused(Exception):
    """Exit 2: an input the guard cannot read exactly. Nothing is reported as ok."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest_of(pairs: list[tuple[str, str]]) -> str:
    """pairs: (vendor path, sha256 hex). Order-independent: sorted by vendor bytes."""
    body = HEADER + b"".join(f"{v}\t{h}\n".encode() for v, h in sorted(pairs, key=lambda p: p[0].encode()))
    return "sha256:" + sha256(body)


def read_file(path: str, what: str) -> bytes:
    """Bytes of one regular file of at most MAX_BYTES; Refused for anything else."""
    try:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            raise Refused(f"{what} is a symlink")
        if not stat.S_ISREG(st.st_mode):
            raise Refused(f"{what} is not a regular file")
        if st.st_size > MAX_BYTES:
            raise Refused(f"{what} is over 1 MiB")
        with open(os.open(path, OPEN_FLAGS), "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                raise Refused(f"{what} is not a regular file")
            data = fh.read(MAX_BYTES + 1)
    except OSError as exc:
        raise Refused(f"{what} is unreadable: {exc.strerror or exc}") from exc
    if len(data) > MAX_BYTES:
        raise Refused(f"{what} is over 1 MiB")
    return data


def name_problem(value: str) -> str | None:
    """Why a path or file name cannot appear in a digest line or a report, or None. A control
    character (tab, newline, ...) would make the digest lines ambiguous or forge report lines."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return "is not valid UTF-8"
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        return "has a control character"
    return None


class DirTree:
    """Files under a directory, addressed by manifest paths. No symlink anywhere below the root."""

    def __init__(self, root: str, label: str):
        if not os.path.isdir(root):
            raise Refused(f"{label} root {root!r} is not a directory")
        self.root, self.label = root, label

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
            except OSError as exc:
                raise Refused(f"{what} is unreadable: {exc.strerror or exc}") from exc
            if stat.S_ISLNK(st.st_mode):
                raise Refused(f"{what}: {'/'.join(parts[:i + 1])} is a symlink")
            if (is_dir or i < len(parts) - 1) and not stat.S_ISDIR(st.st_mode):
                raise Refused(f"{what}: {'/'.join(parts[:i + 1])} is not a directory")
        return path

    def read(self, rel: str, what: str | None = None) -> bytes | None:
        """None only when nothing is at the path (or a parent directory is absent)."""
        what = what or f"{self.label} {rel}"
        path = self._resolve(rel, what, is_dir=False)
        return None if path is None else read_file(path, what)

    def files(self, top: str = "") -> list[str]:
        """Every regular file under top (absent top: none). Refused, never skipped: a directory
        that cannot be listed, a symlink, anything else that is not a directory or a regular
        file, a name that is not UTF-8 or has a control character."""
        base = self._resolve(top, f"{self.label} {top}/", is_dir=True) if top else self.root
        out: list[str] = []
        if base is not None:
            self._list(base, top, out)
        return sorted(out)

    def _list(self, path: str, rel: str, out: list[str]) -> None:
        try:
            with os.scandir(path) as it:
                entries = list(it)
        except OSError as exc:
            raise Refused(f"{self.label} {rel or '.'}/ cannot be listed: {exc.strerror or exc}") from exc
        for entry in entries:
            name = f"{rel}/{entry.name}" if rel else entry.name
            problem = name_problem(entry.name)
            if problem:
                raise Refused(f"{self.label} {name!r}: the name {problem}")
            try:
                mode = entry.stat(follow_symlinks=False).st_mode
            except OSError as exc:
                raise Refused(f"{self.label} {name} is unreadable: {exc.strerror or exc}") from exc
            if stat.S_ISLNK(mode):
                raise Refused(f"{self.label} {name} is a symlink")
            if stat.S_ISDIR(mode):
                self._list(entry.path, name, out)
            elif stat.S_ISREG(mode):
                out.append(name)
            else:
                raise Refused(f"{self.label} {name} is not a regular file")


def git(repo: str, verb: str, *args: str) -> bytes:
    """stdout of one read-only git command (Refused on any failure); a verb outside
    READ_ONLY_GIT is a programming error (ValueError), never run."""
    if verb not in READ_ONLY_GIT:
        raise ValueError(f"contract_digest only runs read-only git verbs {sorted(READ_ONLY_GIT)}, not {verb!r}")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_LITERAL_PATHSPECS="1", GIT_NO_REPLACE_OBJECTS="1")
    try:
        proc = subprocess.run(["git", "-C", repo, verb, *args], capture_output=True, env=env)
    except OSError as exc:
        raise Refused(f"git could not run: {exc}") from exc
    if proc.returncode != 0:
        raise Refused(f"git {verb} {' '.join(args[-2:])} failed (exit {proc.returncode})")
    return proc.stdout


class GitTree:
    """Blobs of one commit, read with rev-parse / ls-tree / cat-file only."""

    def __init__(self, repo: str, rev: str):
        if not rev or rev.startswith("-"):
            raise Refused(f"unknown rev {rev!r}")
        try:
            self.sha = git(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}").decode().strip()
        except (Refused, UnicodeDecodeError) as exc:
            raise Refused(f"unknown rev {rev!r} in {repo!r}") from exc
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", self.sha):
            raise Refused(f"unknown rev {rev!r}: git printed {self.sha!r}")
        self.repo, self.label = repo, f"rev {self.sha}"

    def _ls(self, path: str, recursive: bool = False) -> list[tuple[str, ...]]:
        """(mode, type, oid, size, name) rows of `git ls-tree -l [-r] <sha> -- path`."""
        try:
            out = git(self.repo, "ls-tree", "-z", "-l", *(["-r"] if recursive else []), "--full-tree",
                      self.sha, "--", path)
            rows = []
            for rec in filter(None, out.decode("utf-8").split("\0")):
                meta, name = rec.split("\t", 1)
                mode, kind, oid, size = meta.split()
                rows.append((mode, kind, oid, size, name))
        except (UnicodeDecodeError, ValueError) as exc:
            raise Refused(f"{self.label}: cannot list {path}: {exc}") from exc
        for row in rows:
            problem = name_problem(row[4])
            if problem:
                raise Refused(f"{self.label} {row[4]!r}: the name {problem}")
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
        ref = GitTree(a.repo or ROOT, a.rev)
        raw, mpath = ref.read(MANIFEST), None
        if raw is None:
            raise Refused(f"{MANIFEST} does not exist at rev {a.rev!r} ({ref.sha})")
    else:
        ref = DirTree(a.source_root or ROOT, "source")
        if a.manifest is not None:
            mpath, raw = a.manifest, read_file(a.manifest, "manifest")
        else:  # under the source root: same guarded lookup as every other file (no symlinked parent)
            mpath = os.path.join(ref.root, *MANIFEST.split("/"))
            raw = ref.read(MANIFEST, f"manifest {MANIFEST}")
            if raw is None:
                raise Refused(f"manifest {MANIFEST} does not exist under the source root")
    doc = parse_manifest(raw, "manifest")
    vendor = DirTree(a.vendor_root, "vendor") if a.vendor_root is not None else None
    rows, problems, pairs = [], [], []
    for f in sorted(doc["files"], key=lambda f: f["vendor"].encode()):
        want = ref.read(f["source"])
        got = vendor.read(f["vendor"]) if vendor else want
        row = {"vendor": f["vendor"], "source": f["source"], "role": f["role"], "status": "ok", "side": None,
               "sha256": sha256(got) if got is not None else None, "hint": None,
               "expected": sha256(want) if vendor and want is not None else None}
        if got is None or want is None:
            row.update(status="MISSING", side="vendor" if got is None and vendor else "source")
            problems.append(("MISSING", f"{row['side']} file for {f['vendor']} ({f['source']}) not found"))
        elif got != want:
            row.update(status="MISMATCH", hint="only CRLF vs LF line endings differ; copy byte for byte, "
                       "never normalise" if crlf_only(got, want) else None)
            problems.append(("MISMATCH", f"{f['vendor']}: expected {row['expected']} actual {row['sha256']}"
                             + (f" ({row['hint']})" if row["hint"] else "")))
        if got is not None:
            pairs.append((f["vendor"], row["sha256"]))
        rows.append(row)
    complete = len(pairs) == len(rows)
    digest = digest_of(pairs) if complete else None
    extra, unclassified, nv_missing = [], [], []
    if vendor:
        listed = {f["vendor"] for f in doc["files"]}
        # The --manifest file itself is not EXTRA: matched by its path only, never by inode, so a
        # hard link to it elsewhere under the vendor root is still EXTRA.
        skip = os.path.normcase(os.path.realpath(a.manifest)) if a.manifest is not None else None
        vroot = os.path.realpath(vendor.root)
        for p in vendor.files():
            if p in listed or os.path.normcase(os.path.join(vroot, *p.split("/"))) == skip:
                continue
            if vendor.read(p) is None:  # same guards as a listed file: symlink, size, readable
                raise Refused(f"vendor {p} disappeared while it was being checked")
            extra.append(p)
        if a.strict:
            problems += [("EXTRA", f"{p} is under the vendor root but not in the manifest") for p in extra]
    else:
        known = {f["source"] for f in doc["files"]} | {n["source"] for n in doc["not_vendored"]}
        unclassified = sorted(p for top, suffix in SCAN for p in ref.files(top)
                              if p.endswith(suffix) and p not in known)
        # Guarded read, like a listed file: only a truly absent entry is drift; anything else refuses.
        nv_missing = sorted(n["source"] for n in doc["not_vendored"] if ref.read(n["source"]) is None)
        problems += [("UNCLASSIFIED", f"{p} is in neither files nor not_vendored") for p in unclassified]
        problems += [("NOT_VENDORED_MISSING", f"not_vendored {p} does not exist") for p in nv_missing]
    if a.command == "check" and digest is not None:
        if digest != doc["digest"]:
            problems.append(("STALE_PIN", f"computed {digest}, manifest pins {doc['digest']}"))
        if a.digest is not None and digest != a.digest:
            problems.append(("DIGEST_MISMATCH", f"computed {digest}, --digest {a.digest}"))
    mode = "vendor" if vendor else "rev" if a.rev is not None else "source"
    payload = {"command": a.command, "mode": mode, "rev": getattr(ref, "sha", None), "files": rows,
               "extra": extra, "unclassified": unclassified, "not_vendored_missing": nv_missing,
               "digest": digest, "pinned": doc["digest"], "expected_digest": a.digest,
               "problems": [{"code": c, "detail": d} for c, d in problems]}
    return payload, doc, raw, mpath


def write_pin(path: str, raw: bytes, doc: dict, digest: str) -> None:
    """Replace only the digest value in the manifest text, then os.replace a temp file onto it."""
    text = raw.decode("utf-8")
    hits = list(PIN.finditer(text))
    if len(hits) != 1 or hits[0].group(2) != doc["digest"]:
        raise Refused("manifest: cannot find exactly one \"digest\": \"sha256:...\" to rewrite")
    new = text[:hits[0].start(2)] + digest + text[hits[0].end(2):]
    if parse_manifest(new.encode("utf-8"), "rewritten manifest") != {**doc, "digest": digest}:
        raise Refused("manifest: rewriting the digest would change something else")
    mode = stat.S_IMODE(os.lstat(path).st_mode)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=".vendor-set.")
    try:
        with open(fd, "wb") as fh:
            fh.write(new.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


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
    lines = [f"contract digest {p['command']} ({p['mode']}{', rev ' + p['rev'] if p['rev'] else ''})"]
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
    lines.append(f"digest  {p['digest'] or '(not computed: a file is missing)'}")
    lines.append(f"pinned  {p['pinned']}" + (f"  --digest {p['expected_digest']}" if p["expected_digest"] else ""))
    lines += [f"{q['code']}: {q['detail']}" for q in p["problems"]]
    lines.append(f"result {p['result']} (exit {p['exit']})")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Digest guard for the vendored contract set (KGD-C1).")
    parser.add_argument("command", choices=("compute", "check", "update"))
    parser.add_argument("--source-root", help="reference tree (default: this repo)")
    parser.add_argument("--rev", help="reference commit of --repo instead of a tree")
    parser.add_argument("--repo", help="git repo for --rev (default: this repo)")
    parser.add_argument("--vendor-root", help="check the files at their vendor paths under DIR")
    parser.add_argument("--manifest", help=f"manifest file (default: <source-root>/{MANIFEST})")
    parser.add_argument("--digest", help="check: expected digest sha256:<64 hex> instead of the pin")
    parser.add_argument("--strict", action="store_true", help="EXTRA files under --vendor-root are drift")
    parser.add_argument("--json", action="store_true")
    try:
        a = parser.parse_args(argv)
    except SystemExit as exc:  # usage errors are refusals (argparse already exits 2)
        return exc.code if isinstance(exc.code, int) else EXIT_REFUSED
    try:
        conflict = flag_conflict(a)
        if conflict:
            raise Refused(f"conflicting flags: {conflict}")
        if a.digest is not None and not DIGEST.fullmatch(a.digest):
            raise Refused(f"--digest {a.digest!r} is not sha256:<64 lowercase hex>")
        payload, doc, raw, mpath = evaluate(a)
        code = EXIT_DRIFT if payload["problems"] else EXIT_OK
        if a.command == "update":
            payload["updated"] = False
            if code == EXIT_OK and payload["digest"] != doc["digest"]:
                write_pin(mpath, raw, doc, payload["digest"])
                payload.update(updated=True, pinned=payload["digest"])
    except Refused as exc:
        if a.json:
            print(json.dumps({"command": a.command, "error": str(exc), "exit": EXIT_REFUSED,
                              "result": "refused"}, indent=2, sort_keys=True))
        else:
            print(f"REFUSED (exit 2): {exc}", file=sys.stderr)
        return EXIT_REFUSED
    payload.update(result="drift" if code else "ok", exit=code)
    print(json.dumps(payload, indent=2, sort_keys=True) if a.json else render(payload))
    return code


if __name__ == "__main__":
    sys.exit(main())
