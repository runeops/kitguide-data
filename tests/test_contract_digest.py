"""KGD-C1 tests for scripts/contract_digest.py: the digest over the vendored contract set,
source / vendor / --rev checks, fail-closed refusals and the pinned digest in
contract/vendor-set.json. Synthetic temp trees and temp git repos only; no network,
never waypoint.db."""
import contextlib
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import contract_digest as cd  # noqa: E402

MANIFEST = "contract/vendor-set.json"
ZERO = "sha256:" + "0" * 64
# source -> (vendor, role, bytes): one file of each kind (contract schema, example,
# companion schema).
FILES = {
    "contract/v1/alpha.schema.json": ("alpha.schema.json", "schema", b'{\n  "title": "alpha"\n}\n'),
    "contract/v1/examples/alpha.json": ("examples/alpha.json", "example", b'{\n  "a": 1\n}\n'),
    "companion/schema/v2.json": ("companion/schema/v2.json", "schema", b'{\n  "title": "companion v2"\n}\n'),
}
NOT_VENDORED = {"contract/v1/beta.schema.json": b"{}\n", "companion/schema/v1.json": b"{}\n"}
IGNORED = {"contract/v1/README.md": b"# readme\n", "contract/v1/seed/catalog.json": b"[]\n"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def spec_digest(pairs) -> str:
    """The digest exactly as the packet defines it, computed independently of the script."""
    body = b"kitguide-contract-digest v1\n" + b"".join(
        f"{vendor}\t{sha(data)}\n".encode() for vendor, data in sorted(pairs))
    return "sha256:" + sha(body)


def write(root, rel, data: bytes):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return path


def read(root, rel) -> bytes:
    with open(os.path.join(root, *rel.split("/")), "rb") as fh:
        return fh.read()


def manifest_doc(digest=ZERO, files=None, not_vendored=None):
    files = FILES if files is None else files
    nv = NOT_VENDORED if not_vendored is None else not_vendored
    return {
        "format": "kitguide-vendor-set",
        "version": 1,
        "description": "synthetic test manifest",
        "digest": digest,
        "files": [{"source": s, "vendor": v, "role": r} for s, (v, r, _) in files.items()],
        "not_vendored": [{"source": s, "reason": "test reason"} for s in nv],
    }


def write_manifest(root, doc, rel=MANIFEST):
    write(root, rel, (json.dumps(doc, indent=2) + "\n").encode())


def snapshot(root):
    """{relative path: bytes} of every regular file under root (symlinks as link text)."""
    out = {}
    for d, _, fs in os.walk(root):
        for f in fs:
            p = os.path.join(d, f)
            rel = os.path.relpath(p, root)
            if os.path.islink(p):
                out[rel] = ("->" + os.readlink(p)).encode()
            else:
                with open(p, "rb") as fh:
                    out[rel] = fh.read()
    return out


def run(*argv, json_out=True):
    """(exit code, parsed --json stdout or None, stdout, stderr) of cd.main."""
    out, err = io.StringIO(), io.StringIO()
    args = list(argv) + (["--json"] if json_out else [])
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cd.main(args)
        except SystemExit as exc:  # argparse; main should not let this escape, but be safe
            code = exc.code
    text = out.getvalue()
    payload = json.loads(text) if json_out and text.strip() else None
    return code, payload, text, err.getvalue()


def git(repo, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    cmd = ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
           "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args]
    return subprocess.run(cmd, check=True, capture_output=True, text=True, env=env).stdout.strip()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="c1-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.src = os.path.join(self.tmp, "src")
        self.build_source(self.src)

    def build_source(self, root, files=None):
        files = FILES if files is None else files
        for s, (_, _, data) in files.items():
            write(root, s, data)
        for s, data in {**NOT_VENDORED, **IGNORED}.items():
            write(root, s, data)
        write_manifest(root, manifest_doc(self.expected_digest(files), files))

    @staticmethod
    def expected_digest(files=None):
        files = FILES if files is None else files
        return spec_digest((v, data) for v, _, data in files.values())

    def vendor_copy(self, name="vendor"):
        dst = os.path.join(self.tmp, name)
        for s, (v, _, _) in FILES.items():
            write(dst, v, read(self.src, s))
        return dst

    def src_args(self, *extra):
        return ("--source-root", self.src) + extra

    def problems(self, payload):
        return [p["code"] for p in payload["problems"]]

    def assertRefused(self, argv, needle=None):
        code, payload, text, err = run(*argv)
        self.assertEqual(code, 2, (text, err))
        if payload is not None:
            self.assertEqual(payload["result"], "refused")
            if needle:
                self.assertIn(needle, payload["error"])
        return payload


class DigestAlgorithm(Base):
    def test_compute_matches_spec(self):
        code, p, _, _ = run("compute", *self.src_args())
        self.assertEqual(code, 0)
        self.assertEqual(p["digest"], self.expected_digest())
        self.assertEqual([f["vendor"] for f in p["files"]], sorted(v for v, _, _ in FILES.values()))
        for f in p["files"]:
            self.assertEqual(f["status"], "ok")
            self.assertEqual(f["sha256"], sha(read(self.src, f["source"])))

    def test_check_ok_at_pin(self):
        code, p, _, _ = run("check", *self.src_args())
        self.assertEqual((code, p["result"], p["problems"]), (0, "ok", []))
        self.assertEqual(p["digest"], p["pinned"])

    def test_single_byte_change_in_each_file_kind(self):
        for source in FILES:
            with self.subTest(source=source):
                original = read(self.src, source)
                for changed in (original[:-2] + b"X" + original[-1:],   # one byte flipped
                                original.replace(b"\n", b"\r\n", 1),     # one LF -> CRLF
                                original + b" "):                        # one byte added
                    write(self.src, source, changed)
                    code, p, _, _ = run("check", *self.src_args())
                    self.assertEqual(code, 1)
                    self.assertNotEqual(p["digest"], self.expected_digest())
                    self.assertIn("STALE_PIN", self.problems(p))
                write(self.src, source, original)
                self.assertEqual(run("check", *self.src_args())[0], 0)

    def test_vendor_rename_changes_digest(self):
        files = dict(FILES)
        v, r, data = files["contract/v1/alpha.schema.json"]
        files["contract/v1/alpha.schema.json"] = ("renamed.schema.json", r, data)
        write_manifest(self.src, manifest_doc(self.expected_digest(), files))
        code, p, _, _ = run("check", *self.src_args())
        self.assertEqual(code, 1)
        self.assertEqual(p["digest"], self.expected_digest(files))
        self.assertNotEqual(p["digest"], self.expected_digest())

    def test_added_or_removed_entry_changes_digest(self):
        removed = dict(FILES)
        del removed["contract/v1/examples/alpha.json"]
        write_manifest(self.src, manifest_doc(self.expected_digest(), removed,
                                              {**NOT_VENDORED, "contract/v1/examples/alpha.json": b""}))
        code, p, _, _ = run("compute", *self.src_args())
        self.assertEqual((code, p["digest"]), (0, self.expected_digest(removed)))
        self.assertNotEqual(p["digest"], self.expected_digest())
        added = dict(FILES)
        added["contract/v1/beta.schema.json"] = ("beta.schema.json", "schema", NOT_VENDORED["contract/v1/beta.schema.json"])
        nv = {k: v for k, v in NOT_VENDORED.items() if k != "contract/v1/beta.schema.json"}
        write_manifest(self.src, manifest_doc(self.expected_digest(), added, nv))
        code, p, _, _ = run("check", *self.src_args())
        self.assertEqual(code, 1)
        self.assertEqual(p["digest"], self.expected_digest(added))

    def test_manifest_order_does_not_matter(self):
        doc = manifest_doc(self.expected_digest())
        doc["files"].reverse()
        doc["not_vendored"].reverse()
        write_manifest(self.src, {k: doc[k] for k in reversed(list(doc))})
        code, p, _, _ = run("check", *self.src_args())
        self.assertEqual((code, p["digest"]), (0, self.expected_digest()))

    def test_source_root_and_vendor_root_give_same_digest(self):
        vendor = self.vendor_copy()
        code, p, _, _ = run("check", *self.src_args("--vendor-root", vendor))
        self.assertEqual((code, p["mode"], p["problems"]), (0, "vendor", []))
        self.assertEqual(p["digest"], self.expected_digest())
        self.assertEqual(p["digest"], run("compute", *self.src_args())[1]["digest"])

    def test_json_output_is_deterministic_and_sorted(self):
        vendor = self.vendor_copy()
        write(vendor, "stray.json", b"{}")
        outs = [run("check", *self.src_args("--vendor-root", vendor))[2] for _ in range(2)]
        self.assertEqual(outs[0], outs[1])
        self.assertEqual(outs[0].strip(), json.dumps(json.loads(outs[0]), indent=2, sort_keys=True))
        self.assertNotIn(self.tmp, outs[0])  # no absolute local paths in the report


class VendorMode(Base):
    def setUp(self):
        super().setUp()
        self.vendor = self.vendor_copy()

    def check(self, *extra):
        return run("check", *self.src_args("--vendor-root", self.vendor, *extra))

    def test_crlf_copy_is_mismatch_with_hint_never_normalised(self):
        crlf = read(self.src, "contract/v1/examples/alpha.json").replace(b"\n", b"\r\n")
        write(self.vendor, "examples/alpha.json", crlf)
        code, p, _, _ = self.check()
        self.assertEqual(code, 1)
        row = next(f for f in p["files"] if f["vendor"] == "examples/alpha.json")
        self.assertEqual(row["status"], "MISMATCH")
        self.assertEqual(row["expected"], sha(read(self.src, "contract/v1/examples/alpha.json")))
        self.assertEqual(row["sha256"], sha(crlf))
        self.assertIn("CRLF", row["hint"])
        self.assertIn("MISMATCH", self.problems(p))
        self.assertNotEqual(p["digest"], self.expected_digest())
        self.assertEqual(read(self.vendor, "examples/alpha.json"), crlf)  # never rewritten
        code, _, text, _ = run("check", *self.src_args("--vendor-root", self.vendor), json_out=False)
        self.assertEqual(code, 1)
        self.assertIn("MISMATCH", text)
        self.assertIn(sha(crlf), text)
        self.assertIn("CRLF", text)

    def test_byte_mismatch_has_no_crlf_hint(self):
        write(self.vendor, "alpha.schema.json", b'{\n  "title": "alphA"\n}\n')
        code, p, _, _ = self.check()
        row = next(f for f in p["files"] if f["vendor"] == "alpha.schema.json")
        self.assertEqual((code, row["status"], row["hint"]), (1, "MISMATCH", None))

    def test_missing_vendor_file_is_drift_and_no_digest(self):
        os.remove(os.path.join(self.vendor, "companion", "schema", "v2.json"))
        code, p, _, _ = self.check()
        self.assertEqual(code, 1)
        row = next(f for f in p["files"] if f["vendor"] == "companion/schema/v2.json")
        self.assertEqual((row["status"], row["side"]), ("MISSING", "vendor"))
        self.assertIsNone(p["digest"])
        self.assertIn("MISSING", self.problems(p))

    def test_missing_source_file_in_vendor_mode_is_named(self):
        os.remove(os.path.join(self.src, "contract", "v1", "alpha.schema.json"))
        code, p, _, _ = self.check()
        row = next(f for f in p["files"] if f["vendor"] == "alpha.schema.json")
        self.assertEqual((code, row["status"], row["side"]), (1, "MISSING", "source"))

    def test_extra_is_reported_and_only_fatal_with_strict(self):
        write(self.vendor, "examples/new.json", b"{}")
        write(self.vendor, "notes.txt", b"x")
        code, p, _, _ = self.check()
        self.assertEqual((code, p["extra"]), (0, ["examples/new.json", "notes.txt"]))
        _, _, text, _ = run("check", *self.src_args("--vendor-root", self.vendor), json_out=False)
        self.assertIn("EXTRA", text)
        self.assertIn("notes.txt", text)
        code, p, _, _ = self.check("--strict")
        self.assertEqual(code, 1)
        self.assertEqual(self.problems(p).count("EXTRA"), 2)

    def test_manifest_copy_inside_vendor_root_is_not_extra(self):
        shutil.copy(os.path.join(self.src, *MANIFEST.split("/")), os.path.join(self.vendor, "vendor-set.json"))
        code, p, _, _ = run("check", "--source-root", self.src, "--vendor-root", self.vendor,
                            "--manifest", os.path.join(self.vendor, "vendor-set.json"), "--strict")
        self.assertEqual((code, p["extra"]), (0, []))

    def test_digest_override(self):
        good = self.expected_digest()
        self.assertEqual(self.check("--digest", good)[0], 0)
        code, p, _, _ = self.check("--digest", "sha256:" + "a" * 64)
        self.assertEqual(code, 1)
        self.assertIn("DIGEST_MISMATCH", self.problems(p))

    def test_stale_pin_when_override_matches_files(self):
        write_manifest(self.src, manifest_doc("sha256:" + "b" * 64))
        code, p, _, _ = self.check("--digest", self.expected_digest())
        self.assertEqual(code, 1)
        self.assertEqual(self.problems(p), ["STALE_PIN"])

    def test_vendor_symlink_refused(self):
        target = os.path.join(self.vendor, "alpha.schema.json")
        os.replace(target, os.path.join(self.tmp, "outside.json"))
        os.symlink(os.path.join(self.tmp, "outside.json"), target)
        self.assertRefused(("check",) + self.src_args("--vendor-root", self.vendor), "symlink")

    def test_vendor_symlinked_directory_refused(self):
        real = os.path.join(self.tmp, "real-examples")
        shutil.move(os.path.join(self.vendor, "examples"), real)
        os.symlink(real, os.path.join(self.vendor, "examples"))
        self.assertRefused(("check",) + self.src_args("--vendor-root", self.vendor), "symlink")


class SourceClassification(Base):
    def test_unclassified_contract_schema_is_drift(self):
        write(self.src, "contract/v9/new.schema.json", b"{}")
        code, p, _, _ = run("check", *self.src_args())
        self.assertEqual((code, p["unclassified"]), (1, ["contract/v9/new.schema.json"]))
        self.assertIn("UNCLASSIFIED", self.problems(p))
        self.assertEqual(run("compute", *self.src_args())[0], 1)

    def test_unclassified_companion_schema_is_drift(self):
        write(self.src, "companion/schema/v9.json", b"{}")
        code, p, _, _ = run("check", *self.src_args())
        self.assertEqual((code, p["unclassified"]), (1, ["companion/schema/v9.json"]))

    def test_non_schema_files_are_not_classified(self):
        write(self.src, "contract/v1/examples/other.json", b"{}")
        write(self.src, "contract/notes.md", b"x")
        self.assertEqual(run("check", *self.src_args())[0], 0)

    def test_not_vendored_entry_must_exist(self):
        os.remove(os.path.join(self.src, "contract", "v1", "beta.schema.json"))
        code, p, _, _ = run("check", *self.src_args())
        self.assertEqual((code, p["not_vendored_missing"]), (1, ["contract/v1/beta.schema.json"]))
        self.assertIn("NOT_VENDORED_MISSING", self.problems(p))

    def test_missing_source_file_is_drift(self):
        os.remove(os.path.join(self.src, "contract", "v1", "examples", "alpha.json"))
        code, p, _, _ = run("check", *self.src_args())
        self.assertEqual(code, 1)
        self.assertIsNone(p["digest"])
        row = next(f for f in p["files"] if f["vendor"] == "examples/alpha.json")
        self.assertEqual(row["status"], "MISSING")


class Refusals(Base):
    """Each exit-2 case: fail closed, never treat an unreadable thing as absent or empty."""

    def manifest_variant(self, mutate):
        doc = manifest_doc(self.expected_digest())
        mutate(doc)
        write_manifest(self.src, doc)
        return self.assertRefused(("check",) + self.src_args())

    def test_missing_manifest(self):
        os.remove(os.path.join(self.src, *MANIFEST.split("/")))
        self.assertRefused(("check",) + self.src_args())

    def test_malformed_manifest_text(self):
        for text in (b"{", b"[]", b'"x"', b"\xff\xfe{}", b'{"format": NaN}',
                     b'{"format": "kitguide-vendor-set", "format": "kitguide-vendor-set"}'):
            with self.subTest(text=text):
                write(self.src, MANIFEST, text)
                self.assertRefused(("check",) + self.src_args())

    def test_unknown_format_or_version(self):
        for key, value in (("format", "other"), ("version", 2), ("version", "1"), ("version", True)):
            with self.subTest(key=key, value=value):
                self.manifest_variant(lambda d: d.__setitem__(key, value))

    def test_missing_or_unknown_keys_and_bad_values(self):
        cases = [
            lambda d: d.pop("files"),
            lambda d: d.pop("not_vendored"),
            lambda d: d.pop("digest"),
            lambda d: d.__setitem__("extra_key", 1),
            lambda d: d["files"][0].__setitem__("sha256", "x"),
            lambda d: d["files"][0].__setitem__("role", "fixture"),
            lambda d: d["files"][0].pop("vendor"),
            lambda d: d["not_vendored"][0].__setitem__("reason", ""),
            lambda d: d["not_vendored"][0].__setitem__("reason", 3),
            lambda d: d.__setitem__("files", {}),
            lambda d: d.__setitem__("files", []),
            lambda d: d.__setitem__("digest", "sha256:" + "A" * 64),
            lambda d: d.__setitem__("digest", "sha256:abc"),
        ]
        for i, mutate in enumerate(cases):
            with self.subTest(case=i):
                self.manifest_variant(mutate)

    def test_duplicates(self):
        def dup_source(d):
            d["files"].append(dict(d["files"][0], vendor="other.json"))

        def dup_vendor(d):
            d["files"][1]["vendor"] = d["files"][0]["vendor"]

        def dup_vendor_case(d):
            d["files"][1]["vendor"] = d["files"][0]["vendor"].upper()

        def both_lists(d):
            d["not_vendored"].append({"source": d["files"][0]["source"], "reason": "r"})

        def dup_not_vendored(d):
            d["not_vendored"].append(dict(d["not_vendored"][0]))

        for mutate in (dup_source, dup_vendor, dup_vendor_case, both_lists, dup_not_vendored):
            with self.subTest(case=mutate.__name__):
                self.assertIn("duplicate", self.manifest_variant(mutate)["error"])

    def test_bad_paths(self):
        bad = ["/abs.json", "../up.json", "a/../b.json", "a\\b.json", "a//b.json", "", "./a.json",
               "a/", "C:/x.json", "a/./b.json", "nul\0.json"]
        for field in ("source", "vendor"):
            for path in bad:
                with self.subTest(field=field, path=path):
                    self.manifest_variant(lambda d: d["files"][0].__setitem__(field, path))
        for path in bad:
            with self.subTest(field="not_vendored", path=path):
                self.manifest_variant(lambda d: d["not_vendored"][0].__setitem__("source", path))

    def test_symlinked_source_file(self):
        p = os.path.join(self.src, "contract", "v1", "alpha.schema.json")
        os.replace(p, p + ".real")
        os.symlink("alpha.schema.json.real", p)
        self.assertRefused(("check",) + self.src_args(), "symlink")

    def test_dangling_symlink_is_not_missing(self):
        p = os.path.join(self.src, "contract", "v1", "alpha.schema.json")
        os.remove(p)
        os.symlink("nowhere.json", p)
        self.assertRefused(("check",) + self.src_args(), "symlink")

    def test_symlinked_manifest(self):
        m = os.path.join(self.src, *MANIFEST.split("/"))
        os.replace(m, m + ".real")
        os.symlink("vendor-set.json.real", m)
        self.assertRefused(("check",) + self.src_args(), "symlink")

    def test_non_regular_files(self):
        p = os.path.join(self.src, "contract", "v1", "examples", "alpha.json")
        os.remove(p)
        os.mkdir(p)
        self.assertRefused(("check",) + self.src_args(), "regular")
        os.rmdir(p)
        if hasattr(os, "mkfifo"):
            os.mkfifo(p)
            self.assertRefused(("check",) + self.src_args(), "regular")  # never blocks on the FIFO

    def test_parent_that_is_a_file_is_refused(self):
        shutil.rmtree(os.path.join(self.src, "contract", "v1", "examples"))
        write(self.src, "contract/v1/examples", b"not a dir")
        self.assertRefused(("check",) + self.src_args())

    def test_oversize_file(self):
        write(self.src, "contract/v1/examples/alpha.json", b"x" * (cd.MAX_BYTES + 1))
        self.assertRefused(("check",) + self.src_args(), "MiB")
        write(self.src, "contract/v1/examples/alpha.json", b"x" * cd.MAX_BYTES)  # exactly 1 MiB is fine
        self.assertEqual(run("check", *self.src_args())[0], 1)  # readable; the pin is now stale

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads any file")
    def test_unreadable_file_is_refused_not_missing(self):
        p = os.path.join(self.src, "contract", "v1", "alpha.schema.json")
        os.chmod(p, 0)
        self.addCleanup(os.chmod, p, stat.S_IRUSR | stat.S_IWUSR)
        self.assertRefused(("check",) + self.src_args())

    def test_bad_digest_argument(self):
        for value in ("abc", "sha256:" + "A" * 64, "sha256:" + "0" * 63, "sha1:" + "0" * 64, "0" * 64, ""):
            with self.subTest(value=value):
                self.assertRefused(("check",) + self.src_args("--digest", value))

    def test_missing_source_root(self):
        self.assertRefused(("check", "--source-root", os.path.join(self.tmp, "nope")))

    def test_conflicting_flags(self):
        vendor = self.vendor_copy()
        m = os.path.join(self.src, *MANIFEST.split("/"))
        cases = [
            ("check", "--rev", "HEAD", "--source-root", self.src),
            ("check", "--repo", self.src),
            ("check", "--rev", "HEAD", "--repo", self.src, "--manifest", m),
            ("check", "--source-root", self.src, "--strict"),
            ("update", "--source-root", self.src, "--vendor-root", vendor),
            ("update", "--rev", "HEAD", "--repo", self.src),
            ("update", "--source-root", self.src, "--digest", ZERO),
            ("compute", "--source-root", self.src, "--digest", ZERO),
            ("verify", "--source-root", self.src),
            ("check", "--source-root", self.src, "--bogus"),
        ]
        before = snapshot(self.tmp)
        for argv in cases:
            with self.subTest(argv=argv):
                self.assertRefused(argv)
        self.assertEqual(snapshot(self.tmp), before)


class RevMode(Base):
    def setUp(self):
        super().setUp()
        self.repo = self.src
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "contract")
        self.head = git(self.repo, "rev-parse", "HEAD")

    def rev(self, *extra, rev=None):
        return run("check", "--rev", rev or self.head, "--repo", self.repo, *extra)

    def test_rev_reads_the_commit_not_the_working_tree(self):
        write(self.repo, "contract/v1/alpha.schema.json", b"working tree edit\n")
        write(self.repo, "contract/v9/untracked.schema.json", b"{}")
        os.remove(os.path.join(self.repo, "contract", "v1", "examples", "alpha.json"))
        code, p, _, _ = self.rev()
        self.assertEqual((code, p["mode"], p["rev"]), (0, "rev", self.head))
        self.assertEqual(p["digest"], self.expected_digest())
        self.assertEqual(run("check", "--source-root", self.repo)[0], 1)  # the tree really differs

    def test_rev_sees_a_committed_change(self):
        write(self.repo, "contract/v1/alpha.schema.json", b"committed edit\n")
        git(self.repo, "commit", "-q", "-am", "edit")
        code, p, _, _ = self.rev(rev="HEAD")
        self.assertEqual(code, 1)
        self.assertIn("STALE_PIN", self.problems(p))
        self.assertEqual(self.rev(rev=self.head)[0], 0)  # the pinned SHA still checks out

    def test_rev_with_vendor_root(self):
        vendor = self.vendor_copy()
        write(self.repo, "contract/v1/alpha.schema.json", b"working tree edit\n")
        code, p, _, _ = self.rev("--vendor-root", vendor, "--digest", self.expected_digest())
        self.assertEqual((code, p["mode"], p["digest"]), (0, "vendor", self.expected_digest()))
        write(vendor, "alpha.schema.json", b"drift\n")
        code, p, _, _ = self.rev("--vendor-root", vendor)
        row = next(f for f in p["files"] if f["vendor"] == "alpha.schema.json")
        self.assertEqual((code, row["status"]), (1, "MISMATCH"))
        self.assertEqual(row["expected"], sha(FILES["contract/v1/alpha.schema.json"][2]))

    def test_rev_classification(self):
        write(self.repo, "contract/v9/new.schema.json", b"{}")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "new schema")
        code, p, _, _ = self.rev(rev="HEAD")
        self.assertEqual((code, p["unclassified"]), (1, ["contract/v9/new.schema.json"]))

    def test_unknown_rev(self):
        for rev in ("0" * 40, "no-such-branch", "--output=x", "HEAD:contract"):
            with self.subTest(rev=rev):
                self.assertRefused(("check", "--rev", rev, "--repo", self.repo))

    def test_rev_without_manifest_names_the_rev(self):
        git(self.repo, "rm", "-q", MANIFEST)
        git(self.repo, "commit", "-q", "-m", "drop manifest")
        new = git(self.repo, "rev-parse", "HEAD")
        payload = self.assertRefused(("check", "--rev", new, "--repo", self.repo))
        self.assertIn(new, payload["error"])

    def test_rev_symlink_refused(self):
        p = os.path.join(self.repo, "contract", "v1", "alpha.schema.json")
        os.remove(p)
        os.symlink("beta.schema.json", p)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "symlink")
        self.assertRefused(("check", "--rev", "HEAD", "--repo", self.repo), "symlink")

    def test_rev_oversize_refused(self):
        write(self.repo, "contract/v1/examples/alpha.json", b"x" * (cd.MAX_BYTES + 1))
        git(self.repo, "commit", "-q", "-am", "big")
        self.assertRefused(("check", "--rev", "HEAD", "--repo", self.repo), "MiB")

    def test_only_read_only_git_verbs(self):
        verbs, real_run = [], subprocess.run

        def spy(cmd, *a, **kw):
            if cmd and os.path.basename(cmd[0]) == "git":
                i = 1
                while cmd[i].startswith("-"):
                    i += 2 if cmd[i] in ("-C", "-c") else 1
                verbs.append(cmd[i])
            return real_run(cmd, *a, **kw)

        before = snapshot(self.repo)
        with mock.patch.object(cd.subprocess, "run", spy):
            self.assertEqual(self.rev()[0], 0)
        self.assertTrue(verbs)
        self.assertLessEqual(set(verbs), set(cd.READ_ONLY_GIT))
        self.assertEqual(snapshot(self.repo), before)
        with self.assertRaises(ValueError):
            cd.git(self.repo, "checkout", "HEAD")


class Update(Base):
    def test_update_rewrites_only_the_digest(self):
        write_manifest(self.src, manifest_doc(ZERO))
        before_raw = read(self.src, MANIFEST)
        before_tree = snapshot(self.src)
        code, p, _, _ = run("update", *self.src_args())
        self.assertEqual(code, 0)
        after_raw = read(self.src, MANIFEST)
        self.assertEqual(after_raw, before_raw.replace(ZERO.encode(), self.expected_digest().encode()))
        after_tree = snapshot(self.src)
        del before_tree[os.path.join("contract", "vendor-set.json")]
        del after_tree[os.path.join("contract", "vendor-set.json")]
        self.assertEqual(after_tree, before_tree)  # nothing else written, no temp files left
        self.assertEqual(run("check", *self.src_args())[0], 0)

    def test_update_keeps_formatting(self):
        doc = manifest_doc(ZERO)
        text = json.dumps(doc, indent=4, separators=(",", " : ")) + "\n\n"
        write(self.src, MANIFEST, text.encode())
        self.assertEqual(run("update", *self.src_args())[0], 0)
        self.assertEqual(read(self.src, MANIFEST).decode(), text.replace(ZERO, self.expected_digest()))

    def test_update_when_current_does_not_write(self):
        m = os.path.join(self.src, *MANIFEST.split("/"))
        ino = os.stat(m).st_ino
        code, p, _, _ = run("update", *self.src_args())
        self.assertEqual((code, os.stat(m).st_ino), (0, ino))

    def test_update_refuses_to_pin_over_drift(self):
        write_manifest(self.src, manifest_doc(ZERO))
        os.remove(os.path.join(self.src, "contract", "v1", "examples", "alpha.json"))
        before = read(self.src, MANIFEST)
        self.assertEqual(run("update", *self.src_args())[0], 1)
        write(self.src, "contract/v1/examples/alpha.json", FILES["contract/v1/examples/alpha.json"][2])
        write(self.src, "contract/v9/new.schema.json", b"{}")
        self.assertEqual(run("update", *self.src_args())[0], 1)
        self.assertEqual(read(self.src, MANIFEST), before)

    def test_update_refuses_symlinked_manifest(self):
        m = os.path.join(self.src, *MANIFEST.split("/"))
        os.replace(m, m + ".real")
        os.symlink("vendor-set.json.real", m)
        self.assertRefused(("update",) + self.src_args(), "symlink")
        self.assertTrue(os.path.islink(m))


NOT_ROOT = unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads any file")


def lock(test, path):
    """chmod path to 0 for the rest of the test (restored before the temp tree is removed)."""
    os.chmod(path, 0)
    test.addCleanup(os.chmod, path, stat.S_IRWXU)


class FailingScandir:
    """A scandir iterator that fails on its first entry (an I/O error mid-listing)."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def __iter__(self):
        return self

    def __next__(self):
        raise OSError(5, "Input/output error")

    def close(self):
        pass


class ListingFailsClosed(Base):
    """Review finding 1: a directory that cannot be listed is refused (exit 2), never empty."""

    def scandir_failing_at(self, target, how):
        real = os.scandir
        target = os.path.normpath(target)

        def fake(path=".", *a, **kw):
            if os.path.normpath(os.fspath(path)) == target:
                if how == "open":
                    raise PermissionError(13, "Permission denied", os.fspath(path))
                return FailingScandir()
            return real(path, *a, **kw)
        return mock.patch.object(os, "scandir", fake)

    @NOT_ROOT
    def test_unreadable_contract_subtree_is_refused(self):
        write(self.src, "contract/v9/new.schema.json", b"{}")
        lock(self, os.path.join(self.src, "contract", "v9"))
        self.assertRefused(("check",) + self.src_args(), "contract/v9")
        self.assertRefused(("compute",) + self.src_args(), "contract/v9")

    @NOT_ROOT
    def test_unreadable_companion_schema_dir_is_refused(self):
        write(self.src, "companion/schema/old/v0.json", b"{}")
        lock(self, os.path.join(self.src, "companion", "schema", "old"))
        self.assertRefused(("check",) + self.src_args(), "companion/schema/old")

    def test_scandir_failure_is_refused(self):
        write(self.src, "contract/v9/new.schema.json", b"{}")
        for how in ("open", "iterate"):
            with self.subTest(how=how), self.scandir_failing_at(os.path.join(self.src, "contract", "v9"), how):
                self.assertRefused(("check",) + self.src_args(), "contract/v9")

    def test_vendor_scandir_failure_is_refused_with_or_without_strict(self):
        vendor = self.vendor_copy()
        write(vendor, "hidden/extra.json", b"{}")
        for how in ("open", "iterate"):
            for strict in ((), ("--strict",)):
                with self.subTest(how=how, strict=strict), \
                        self.scandir_failing_at(os.path.join(vendor, "hidden"), how):
                    self.assertRefused(("check",) + self.src_args("--vendor-root", vendor, *strict), "hidden")

    @NOT_ROOT
    def test_unreadable_vendor_subtree_is_refused(self):
        vendor = self.vendor_copy()
        write(vendor, "hidden/extra.json", b"{}")
        lock(self, os.path.join(vendor, "hidden"))
        for strict in ((), ("--strict",)):
            with self.subTest(strict=strict):
                self.assertRefused(("check",) + self.src_args("--vendor-root", vendor, *strict), "hidden")

    def test_symlinked_directory_under_scan_root_is_refused(self):
        outside = os.path.join(self.tmp, "outside")
        write(outside, "new.schema.json", b"{}")
        os.symlink(outside, os.path.join(self.src, "contract", "v9"))
        self.assertRefused(("check",) + self.src_args(), "symlink")

    def test_symlinked_scan_root_is_refused(self):
        real = os.path.join(self.tmp, "real-companion")
        shutil.move(os.path.join(self.src, "companion"), real)
        os.symlink(real, os.path.join(self.src, "companion"))
        self.assertRefused(("check",) + self.src_args(), "symlink")

    def test_symlinked_manifest_parent_is_refused(self):
        real = os.path.join(self.tmp, "real-contract")
        shutil.move(os.path.join(self.src, "contract"), real)
        os.symlink(real, os.path.join(self.src, "contract"))
        self.assertRefused(("check",) + self.src_args(), "vendor-set.json")

    def test_non_utf8_or_control_names_are_refused(self):
        vendor = self.vendor_copy()
        for name in (b"bad\xff.json", b"line\nbreak.json"):
            with self.subTest(name=name):
                path = os.path.join(os.fsencode(vendor), name)
                with open(path, "wb") as fh:
                    fh.write(b"{}")
                self.assertRefused(("check",) + self.src_args("--vendor-root", vendor))
                os.remove(path)
        self.assertEqual(run("check", *self.src_args("--vendor-root", vendor))[0], 0)

    def test_absent_scan_root_is_empty_not_refused(self):
        shutil.rmtree(os.path.join(self.src, "companion"))
        code, p, _, _ = run("check", *self.src_args())
        self.assertEqual(code, 1)  # the vendored companion schema is MISSING, nothing refused
        self.assertIn("MISSING", self.problems(p))


class NotVendoredGuarded(Base):
    """Review finding 2: not_vendored entries go through the same guarded reader as files."""

    def setUp(self):
        super().setUp()
        self.nv = "contract/v0/old.schema.json"  # alone in its directory
        write(self.src, self.nv, b"{}\n")
        write_manifest(self.src, manifest_doc(self.expected_digest(), FILES, {**NOT_VENDORED, self.nv: b""}))
        self.path = os.path.join(self.src, *self.nv.split("/"))
        self.assertEqual(run("check", *self.src_args())[0], 0)

    def test_truly_absent_is_drift(self):
        os.remove(self.path)
        code, p, _, _ = run("check", *self.src_args())
        self.assertEqual((code, p["not_vendored_missing"]), (1, [self.nv]))

    def test_symlink_is_refused(self):
        os.replace(self.path, self.path + ".real")
        os.symlink("old.schema.json.real", self.path)
        self.assertRefused(("check",) + self.src_args(), "symlink")

    def test_dangling_symlink_is_refused(self):
        os.remove(self.path)
        os.symlink("nowhere.json", self.path)
        self.assertRefused(("check",) + self.src_args(), "symlink")

    def test_symlinked_parent_is_refused(self):
        real = os.path.join(self.tmp, "real-v0")
        shutil.move(os.path.dirname(self.path), real)
        os.symlink(real, os.path.dirname(self.path))
        self.assertRefused(("check",) + self.src_args(), "symlink")

    def test_directory_is_refused(self):
        os.remove(self.path)
        os.mkdir(self.path)
        self.assertRefused(("check",) + self.src_args(), "regular")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no FIFOs")
    def test_fifo_is_refused(self):
        os.remove(self.path)
        os.mkfifo(self.path)
        self.assertRefused(("check",) + self.src_args(), "regular")

    def test_oversize_is_refused(self):
        write(self.src, self.nv, b"x" * (cd.MAX_BYTES + 1))
        self.assertRefused(("check",) + self.src_args(), "MiB")

    @NOT_ROOT
    def test_unreadable_is_refused(self):
        lock(self, self.path)
        self.assertRefused(("check",) + self.src_args(), "old.schema.json")

    def test_outside_the_scan_roots_uses_the_guarded_reader_too(self):
        nv = "legacy/schemas/old.schema.json"  # not under a scanned directory: no listing guard
        write(self.src, nv, b"{}\n")
        write_manifest(self.src, manifest_doc(self.expected_digest(), FILES, {**NOT_VENDORED, self.nv: b"", nv: b""}))
        self.assertEqual(run("check", *self.src_args())[0], 0)
        real = os.path.join(self.tmp, "real-schemas")
        shutil.move(os.path.join(self.src, "legacy", "schemas"), real)
        os.symlink(real, os.path.join(self.src, "legacy", "schemas"))
        self.assertRefused(("check",) + self.src_args(), "legacy/schemas is a symlink")
        os.remove(os.path.join(self.src, "legacy", "schemas"))
        os.mkdir(os.path.join(self.src, "legacy", "schemas"))
        os.symlink(os.path.join(real, "old.schema.json"), os.path.join(self.src, *nv.split("/")))
        self.assertRefused(("check",) + self.src_args(), "symlink")


class ExtrasValidated(Base):
    """Review finding 3: every EXTRA file under a vendor root is validated like a listed file."""

    def setUp(self):
        super().setUp()
        self.vendor = self.vendor_copy()
        self.extra = os.path.join(self.vendor, "examples", "extra.json")

    def refused_both_ways(self, needle):
        for strict in ((), ("--strict",)):
            with self.subTest(strict=strict):
                self.assertRefused(("check",) + self.src_args("--vendor-root", self.vendor, *strict), needle)

    def test_extra_symlink(self):
        write(self.tmp, "outside.json", b"{}")
        os.symlink(os.path.join(self.tmp, "outside.json"), self.extra)
        self.refused_both_ways("symlink")

    def test_extra_dangling_symlink(self):
        os.symlink("nowhere.json", self.extra)
        self.refused_both_ways("symlink")

    def test_extra_symlinked_directory(self):
        os.makedirs(os.path.join(self.tmp, "outside-dir"))
        os.symlink(os.path.join(self.tmp, "outside-dir"), os.path.join(self.vendor, "more"))
        self.refused_both_ways("symlink")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no FIFOs")
    def test_extra_fifo(self):
        os.mkfifo(self.extra)
        self.refused_both_ways("regular")

    def test_extra_oversize(self):
        write(self.vendor, "examples/extra.json", b"x" * (cd.MAX_BYTES + 1))
        self.refused_both_ways("MiB")

    @NOT_ROOT
    def test_extra_unreadable(self):
        write(self.vendor, "examples/extra.json", b"{}")
        lock(self, self.extra)
        self.refused_both_ways("extra.json")

    def test_valid_extra_is_still_only_reported(self):
        write(self.vendor, "examples/extra.json", b"x" * cd.MAX_BYTES)
        code, p, _, _ = run("check", *self.src_args("--vendor-root", self.vendor))
        self.assertEqual((code, p["extra"]), (0, ["examples/extra.json"]))


class ManifestExclusionByPath(Base):
    """Review finding 4: only the --manifest path itself is skipped, never another link to it."""

    def setUp(self):
        super().setUp()
        self.vendor = self.vendor_copy()

    def test_hard_link_to_external_manifest_is_extra(self):
        m = os.path.join(self.src, *MANIFEST.split("/"))
        os.link(m, os.path.join(self.vendor, "linked-manifest.json"))
        code, p, _, _ = run("check", *self.src_args("--vendor-root", self.vendor, "--manifest", m, "--strict"))
        self.assertEqual((code, p["extra"]), (1, ["linked-manifest.json"]))
        self.assertIn("EXTRA", self.problems(p))

    def test_hard_link_to_manifest_inside_vendor_root_is_extra(self):
        m = os.path.join(self.vendor, "vendor-set.json")
        shutil.copy(os.path.join(self.src, *MANIFEST.split("/")), m)
        os.link(m, os.path.join(self.vendor, "examples", "second-name.json"))
        code, p, _, _ = run("check", *self.src_args("--vendor-root", self.vendor, "--manifest", m, "--strict"))
        self.assertEqual((code, p["extra"]), (1, ["examples/second-name.json"]))

    def test_manifest_given_by_another_spelling_is_still_skipped(self):
        m = os.path.join(self.vendor, "vendor-set.json")
        shutil.copy(os.path.join(self.src, *MANIFEST.split("/")), m)
        spelled = os.path.join(self.vendor, "examples", "..", "vendor-set.json")
        code, p, _, _ = run("check", *self.src_args("--vendor-root", self.vendor, "--manifest", spelled, "--strict"))
        self.assertEqual((code, p["extra"]), (0, []))


class RevModeGuarded(Base):
    """The same fail-closed rules for a commit: symlinks (also as parents or under a scan root)
    and a symlinked not_vendored entry are refused, never absent or ignored."""

    def setUp(self):
        super().setUp()
        self.repo = self.src
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "contract")

    def commit(self, msg):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", msg)

    def rev(self):
        return run("check", "--rev", "HEAD", "--repo", self.repo)

    def test_not_vendored_absent_is_drift(self):
        git(self.repo, "rm", "-q", "contract/v1/beta.schema.json")
        git(self.repo, "commit", "-q", "-m", "drop")
        code, p, _, _ = self.rev()
        self.assertEqual((code, p["not_vendored_missing"]), (1, ["contract/v1/beta.schema.json"]))

    def test_not_vendored_symlink_is_refused(self):
        p = os.path.join(self.repo, "contract", "v1", "beta.schema.json")
        os.remove(p)
        os.symlink("alpha.schema.json", p)
        self.commit("symlink")
        self.assertRefused(("check", "--rev", "HEAD", "--repo", self.repo), "symlink")

    def test_symlinked_parent_is_refused_not_missing(self):
        real = os.path.join(self.repo, "contract", "v1", "examples-real")
        shutil.move(os.path.join(self.repo, "contract", "v1", "examples"), real)
        os.symlink("examples-real", os.path.join(self.repo, "contract", "v1", "examples"))
        self.commit("symlinked parent")
        self.assertRefused(("check", "--rev", "HEAD", "--repo", self.repo), "symlink")

    def test_symlinked_directory_under_scan_root_is_refused(self):
        os.symlink("v1", os.path.join(self.repo, "contract", "v9"))
        self.commit("symlinked dir")
        self.assertRefused(("check", "--rev", "HEAD", "--repo", self.repo), "symlink")

    def test_symlinked_scan_root_is_refused(self):
        os.makedirs(os.path.join(self.repo, "elsewhere"))
        shutil.move(os.path.join(self.repo, "companion"), os.path.join(self.repo, "elsewhere", "companion"))
        os.symlink(os.path.join("elsewhere", "companion"), os.path.join(self.repo, "companion"))
        self.commit("symlinked companion")
        self.assertRefused(("check", "--rev", "HEAD", "--repo", self.repo), "symlink")


class PathCharacters(Base):
    """Manifest paths with control characters or lone surrogates would make the digest lines
    ambiguous or crash the encoder: refused."""

    def test_control_characters_and_surrogates_refused(self):
        for path in ("a\tb.json", "a\nb.json", "a\x7fb.json", "a\x1bb.json", "\ud800.json"):
            for field in ("source", "vendor"):
                with self.subTest(field=field, path=path):
                    doc = manifest_doc(self.expected_digest())
                    doc["files"][0][field] = path
                    write_manifest(self.src, doc)
                    self.assertRefused(("check",) + self.src_args())

    def test_digest_line_injection_is_impossible(self):
        h = sha(FILES["contract/v1/alpha.schema.json"][2])
        doc = manifest_doc(self.expected_digest())
        doc["files"][0]["vendor"] = f"a\t{h}\nb"
        write_manifest(self.src, doc)
        self.assertRefused(("check",) + self.src_args())


class RealRepo(unittest.TestCase):
    """The committed manifest: pinned digest == computed at HEAD, every schema classified,
    and the vendored set is exactly the KGD-C1 acceptance list."""

    def load(self):
        with open(os.path.join(ROOT, *MANIFEST.split("/")), encoding="utf-8") as fh:
            return json.load(fh)

    def test_pinned_digest_matches_computed(self):
        code, p, text, err = run("check")
        self.assertEqual(code, 0, (text, err))
        self.assertEqual(p["digest"], self.load()["digest"])
        self.assertEqual(p["digest"], spec_digest(
            (f["vendor"], read(ROOT, f["source"])) for f in self.load()["files"]))

    def test_every_schema_is_classified(self):
        doc = self.load()
        classified = {f["source"] for f in doc["files"]} | {n["source"] for n in doc["not_vendored"]}
        found = set()
        for top, suffix in (("contract", ".schema.json"), ("companion/schema", ".json")):
            for d, _, fs in os.walk(os.path.join(ROOT, *top.split("/"))):
                for f in fs:
                    if f.endswith(suffix):
                        found.add(os.path.relpath(os.path.join(d, f), ROOT).replace(os.sep, "/"))
        self.assertIn("companion/schema/v1.json", found)
        self.assertEqual(found - classified, set())
        schemas = {f["source"] for f in doc["files"] if f["role"] == "schema"}
        self.assertEqual((schemas | {n["source"] for n in doc["not_vendored"]}) - found, set())

    def test_vendored_set_is_the_acceptance_list(self):
        names = ("waypoint-suggestions", "feature-owner-map", "feature-plan-proposals", "addon-checks")
        want = {(f"contract/v1/{n}.schema.json", f"{n}.schema.json", "schema") for n in names}
        want |= {(f"contract/v1/examples/{n}.json", f"examples/{n}.json", "example") for n in names}
        want |= {(f"companion/schema/v{n}.json", f"companion/schema/v{n}.json", "schema") for n in (2, 3)}
        doc = self.load()
        self.assertEqual({(f["source"], f["vendor"], f["role"]) for f in doc["files"]}, want)
        self.assertEqual((doc["format"], doc["version"]), ("kitguide-vendor-set", 1))
        for n in doc["not_vendored"]:
            self.assertTrue(n["reason"].strip(), n["source"])


if __name__ == "__main__":
    unittest.main()
