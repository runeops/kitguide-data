"""KGD-C1 tests for scripts/contract_digest.py: the digest over the vendored contract set,
source / vendor / --rev checks, fail-closed refusals and the pinned digest in
contract/vendor-set.json. Synthetic temp trees and temp git repos only; no network,
never waypoint.db."""
import contextlib
import errno
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import traceback
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, HERE)

import contract_digest as cd  # noqa: E402
from _winperm import deny_read, deny_write  # noqa: E402
from _symlinks import can_symlink, needs_symlinks  # noqa: E402  (D-010: skip only where symlinks cannot be made)
from _tempfail import refuse_creating  # noqa: E402

MANIFEST = "contract/vendor-set.json"
ZERO = "sha256:" + "0" * 64
# The one canonical pin of contract/vendor-set.json's digest (moved by raid-readiness-exchange-v1).
VENDOR_SET_DIGEST = "sha256:58743191cb501912c5d60640831e3d21696c4cc7ced8562ec0d164130705f397"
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
        except Exception:  # an escaped exception is a test failure (exit "traceback"), not an error
            code = "traceback"
            err.write(traceback.format_exc())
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

    def test_digest_overrides_a_stale_pin(self):
        """Acceptance 3: --digest overrides the pinned digest on check (review 2, finding 4)."""
        write_manifest(self.src, manifest_doc("sha256:" + "b" * 64))
        code, p, _, _ = self.check("--digest", self.expected_digest())
        self.assertEqual((code, self.problems(p)), (0, []))
        code, p, _, _ = self.check("--digest", "sha256:" + "a" * 64)
        self.assertEqual((code, self.problems(p)), (1, ["DIGEST_MISMATCH"]))
        code, p, _, _ = self.check()  # without --digest the pin is checked
        self.assertEqual((code, self.problems(p)), (1, ["STALE_PIN"]))

    @needs_symlinks
    def test_vendor_symlink_refused(self):
        target = os.path.join(self.vendor, "alpha.schema.json")
        os.replace(target, os.path.join(self.tmp, "outside.json"))
        os.symlink(os.path.join(self.tmp, "outside.json"), target)
        self.assertRefused(("check",) + self.src_args("--vendor-root", self.vendor), "symlink")

    @needs_symlinks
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

    @needs_symlinks
    def test_symlinked_source_file(self):
        p = os.path.join(self.src, "contract", "v1", "alpha.schema.json")
        os.replace(p, p + ".real")
        os.symlink("alpha.schema.json.real", p)
        self.assertRefused(("check",) + self.src_args(), "symlink")

    @needs_symlinks
    def test_dangling_symlink_is_not_missing(self):
        p = os.path.join(self.src, "contract", "v1", "alpha.schema.json")
        os.remove(p)
        os.symlink("nowhere.json", p)
        self.assertRefused(("check",) + self.src_args(), "symlink")

    @needs_symlinks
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
        deny_read(self, p, 0, stat.S_IRUSR | stat.S_IWUSR)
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

    @needs_symlinks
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

    @needs_symlinks
    def test_update_refuses_symlinked_manifest(self):
        m = os.path.join(self.src, *MANIFEST.split("/"))
        os.replace(m, m + ".real")
        os.symlink("vendor-set.json.real", m)
        self.assertRefused(("update",) + self.src_args(), "symlink")
        self.assertTrue(os.path.islink(m))


NOT_ROOT = unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads any file")


def lock(test, path):
    """Unreadable for the rest of the test (restored before the temp tree is removed): chmod 0
    on POSIX, a deny ACE on Windows (see _winperm)."""
    deny_read(test, path, 0, stat.S_IRWXU)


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

    @needs_symlinks
    def test_symlinked_directory_under_scan_root_is_refused(self):
        outside = os.path.join(self.tmp, "outside")
        write(outside, "new.schema.json", b"{}")
        os.symlink(outside, os.path.join(self.src, "contract", "v9"))
        self.assertRefused(("check",) + self.src_args(), "symlink")

    @needs_symlinks
    def test_symlinked_scan_root_is_refused(self):
        real = os.path.join(self.tmp, "real-companion")
        shutil.move(os.path.join(self.src, "companion"), real)
        os.symlink(real, os.path.join(self.src, "companion"))
        self.assertRefused(("check",) + self.src_args(), "symlink")

    @needs_symlinks
    def test_symlinked_manifest_parent_is_refused(self):
        real = os.path.join(self.tmp, "real-contract")
        shutil.move(os.path.join(self.src, "contract"), real)
        os.symlink(real, os.path.join(self.src, "contract"))
        self.assertRefused(("check",) + self.src_args(), "vendor-set.json")

    def test_non_utf8_or_control_names_are_refused(self):
        vendor = self.vendor_copy()
        # Windows names are UTF-16 and may not hold a C0 control ([WinError 123]); bytes paths
        # are decoded as UTF-8 there. The same two conditions are made with str names: an
        # unpaired surrogate (what os.listdir gives on POSIX for the byte 0xff, surrogateescape)
        # and U+0085 NEXT LINE (a C1 control line break, refused by the same rule as \n).
        root, names = ((vendor, ("bad\udcff.json", "line\x85break.json")) if os.name == "nt" else
                       (os.fsencode(vendor), (b"bad\xff.json", b"line\nbreak.json")))
        for name in names:
            with self.subTest(name=name):
                path = os.path.join(root, name)
                with open(path, "wb") as fh:
                    fh.write(b"{}")
                self.assertIn(name, os.listdir(root))  # the name really is on disk as written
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

    @needs_symlinks
    def test_symlink_is_refused(self):
        os.replace(self.path, self.path + ".real")
        os.symlink("old.schema.json.real", self.path)
        self.assertRefused(("check",) + self.src_args(), "symlink")

    @needs_symlinks
    def test_dangling_symlink_is_refused(self):
        os.remove(self.path)
        os.symlink("nowhere.json", self.path)
        self.assertRefused(("check",) + self.src_args(), "symlink")

    @needs_symlinks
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

    @needs_symlinks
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

    @needs_symlinks
    def test_extra_symlink(self):
        write(self.tmp, "outside.json", b"{}")
        os.symlink(os.path.join(self.tmp, "outside.json"), self.extra)
        self.refused_both_ways("symlink")

    @needs_symlinks
    def test_extra_dangling_symlink(self):
        os.symlink("nowhere.json", self.extra)
        self.refused_both_ways("symlink")

    @needs_symlinks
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
        spelled = os.path.join(self.vendor, ".", "examples", "", "..", "vendor-set.json")
        self.assertRefused(("check",) + self.src_args("--vendor-root", self.vendor, "--manifest", spelled),
                           "'..'")  # fixup 4: a '..' segment is refused, never collapsed
        for spelled in (os.path.join(self.vendor, ".", "vendor-set.json"), self.vendor + "//vendor-set.json"):
            with self.subTest(spelled=spelled):
                code, p, _, _ = run("check", *self.src_args("--vendor-root", self.vendor, "--manifest", spelled,
                                                            "--strict"))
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

    @needs_symlinks
    def test_not_vendored_symlink_is_refused(self):
        p = os.path.join(self.repo, "contract", "v1", "beta.schema.json")
        os.remove(p)
        os.symlink("alpha.schema.json", p)
        self.commit("symlink")
        self.assertRefused(("check", "--rev", "HEAD", "--repo", self.repo), "symlink")

    @needs_symlinks
    def test_symlinked_parent_is_refused_not_missing(self):
        real = os.path.join(self.repo, "contract", "v1", "examples-real")
        shutil.move(os.path.join(self.repo, "contract", "v1", "examples"), real)
        os.symlink("examples-real", os.path.join(self.repo, "contract", "v1", "examples"))
        self.commit("symlinked parent")
        self.assertRefused(("check", "--rev", "HEAD", "--repo", self.repo), "symlink")

    @needs_symlinks
    def test_symlinked_directory_under_scan_root_is_refused(self):
        os.symlink("v1", os.path.join(self.repo, "contract", "v9"))
        self.commit("symlinked dir")
        self.assertRefused(("check", "--rev", "HEAD", "--repo", self.repo), "symlink")

    @needs_symlinks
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


def eio():
    return OSError(errno.EIO, "Input/output error")


def fail_for_path(real, target, exc=eio):
    """real(path, ...) except for target (compared after normpath), which raises exc()."""
    target = os.path.normpath(target)

    def fake(path, *a, **kw):
        if isinstance(path, (str, bytes, os.PathLike)) and os.path.normpath(os.fsdecode(path)) == target:
            raise exc()
        return real(path, *a, **kw)
    return fake


def always_fail(exc=eio):
    def fake(*a, **kw):
        raise exc()
    return fake


@contextlib.contextmanager
def after_evaluate(*patchers):
    """Start patchers once cd.evaluate has returned (the write phase of update only)."""
    real, started = cd.evaluate, []

    def wrapped(a):
        out = real(a)
        for p in patchers:
            p.start()
            started.append(p)
        return out
    with mock.patch.object(cd, "evaluate", wrapped):
        try:
            yield
        finally:
            for p in reversed(started):
                p.stop()


class UnclassifiedRead(Base):
    """Review 2 finding 1: an unclassified schema is read through the guarded reader, so an
    unreadable or oversize one refuses (exit 2) instead of being drift (exit 1)."""

    def setUp(self):
        super().setUp()
        self.rel = "contract/v9/new.schema.json"
        self.path = write(self.src, self.rel, b"{}")
        code, p, _, _ = run("check", *self.src_args())
        self.assertEqual((code, p["unclassified"]), (1, [self.rel]))

    def test_oversize_unclassified_is_refused(self):
        write(self.src, self.rel, b"x" * (cd.MAX_BYTES + 1))
        self.assertRefused(("check",) + self.src_args(), "MiB")
        self.assertRefused(("compute",) + self.src_args(), "MiB")

    @NOT_ROOT
    def test_unreadable_unclassified_is_refused(self):
        lock(self, self.path)
        self.assertRefused(("check",) + self.src_args(), "new.schema.json")

    def test_open_failure_on_unclassified_is_refused(self):
        with mock.patch.object(cd.os, "open", fail_for_path(os.open, self.path)):
            self.assertRefused(("check",) + self.src_args(), "new.schema.json")

    def test_unclassified_companion_schema_is_read(self):
        write(self.src, "companion/schema/v9.json", b"x" * (cd.MAX_BYTES + 1))
        self.assertRefused(("check",) + self.src_args(), "MiB")


class RootsGuarded(Base):
    """Review 2 finding 2: a root that is itself a symlink, not a directory or unreadable is
    refused (lstat, never followed). Ancestors of a root are the caller's responsibility."""

    def link_to(self, target, name):
        link = os.path.join(self.tmp, name)
        os.symlink(target, link)
        return link

    @needs_symlinks
    def test_symlinked_source_root_is_refused(self):
        link = self.link_to(self.src, "src-link")
        for spelled in (link, link + "/", link + "/."):
            with self.subTest(spelled=spelled):
                self.assertRefused(("check", "--source-root", spelled), "symlink")
        self.assertRefused(("update", "--source-root", link), "symlink")

    @needs_symlinks
    def test_symlinked_vendor_root_is_refused(self):
        link = self.link_to(self.vendor_copy(), "vendor-link")
        for spelled in (link, link + "/"):
            with self.subTest(spelled=spelled):
                self.assertRefused(("check",) + self.src_args("--vendor-root", spelled), "symlink")

    @needs_symlinks
    def test_symlinked_repo_is_refused(self):
        git(self.src, "init", "-q", "-b", "main")
        git(self.src, "add", "-A")
        git(self.src, "commit", "-q", "-m", "contract")
        self.assertEqual(run("check", "--rev", "HEAD", "--repo", self.src)[0], 0)
        link = self.link_to(self.src, "repo-link")
        self.assertRefused(("check", "--rev", "HEAD", "--repo", link), "symlink")

    def test_root_that_is_a_file_is_refused(self):
        f = write(self.tmp, "plain-file", b"x")
        self.assertRefused(("check", "--source-root", f), "not a directory")
        self.assertRefused(("check",) + self.src_args("--vendor-root", f), "not a directory")
        self.assertRefused(("check", "--rev", "HEAD", "--repo", f))

    def test_root_lstat_failure_is_refused(self):
        with mock.patch.object(cd.os, "lstat", fail_for_path(os.lstat, self.src)):
            self.assertRefused(("check",) + self.src_args(), "source")

    def test_root_that_cannot_be_listed_is_refused(self):
        real = os.scandir
        with mock.patch.object(cd.os, "scandir", fail_for_path(real, self.src,
                                                               lambda: PermissionError(13, "Permission denied"))):
            self.assertRefused(("check",) + self.src_args(), "source")

    @NOT_ROOT
    def test_root_without_read_permission_is_refused(self):
        deny_read(self, self.src, stat.S_IXUSR, stat.S_IRWXU)  # searchable but not listable
        self.assertRefused(("check",) + self.src_args(), "source")

    def test_nul_in_any_path_argument_is_refused(self):
        bad = self.tmp + "/a\0b"
        for argv in (("check", "--source-root", bad), ("check",) + self.src_args("--vendor-root", bad),
                     ("check",) + self.src_args("--manifest", bad), ("check", "--rev", "HEAD", "--repo", bad),
                     ("check", "--rev", "HEAD\0", "--repo", self.src)):
            with self.subTest(argv=argv):
                self.assertRefused(argv)


class ExplicitManifestGuarded(Base):
    """Review 2 finding 3: an explicit --manifest must not be a symlink, and its parent must be
    a directory and not a symlink; update writes only through that checked path."""

    def setUp(self):
        super().setUp()
        self.real = os.path.join(self.tmp, "m-real")
        os.makedirs(self.real)
        self.m = os.path.join(self.real, "vendor-set.json")
        write_manifest(self.real, manifest_doc(ZERO), "vendor-set.json")
        self.link = os.path.join(self.tmp, "m-link")
        if can_symlink():  # the tests that use it are @needs_symlinks; the others still run (D-010)
            os.symlink(self.real, self.link)

    @needs_symlinks
    def test_symlinked_parent_is_refused_for_check_and_update(self):
        before = read(self.real, "vendor-set.json")
        for cmd in ("compute", "check", "update"):
            for spelled in ("vendor-set.json", "./vendor-set.json"):
                with self.subTest(cmd=cmd, spelled=spelled):
                    self.assertRefused((cmd,) + self.src_args(
                        "--manifest", os.path.join(self.link, spelled)), "symlink")
        self.assertEqual(read(self.real, "vendor-set.json"), before)
        self.assertEqual(os.listdir(self.real), ["vendor-set.json"])

    @needs_symlinks
    def test_symlinked_manifest_is_refused(self):
        os.symlink(self.m, os.path.join(self.tmp, "linked.json"))
        for cmd in ("check", "update"):
            with self.subTest(cmd=cmd):
                self.assertRefused((cmd,) + self.src_args("--manifest", os.path.join(self.tmp, "linked.json")),
                                   "symlink")
        self.assertTrue(os.path.islink(os.path.join(self.tmp, "linked.json")))

    def test_parent_that_is_a_file_is_refused(self):
        f = write(self.tmp, "plain-file", b"x")
        self.assertRefused(("check",) + self.src_args("--manifest", os.path.join(f, "vendor-set.json")))

    def test_update_writes_the_checked_explicit_manifest(self):
        self.assertEqual(run("update", *self.src_args("--manifest", self.m))[0], 0)
        self.assertEqual(read(self.real, "vendor-set.json"),
                         (json.dumps(manifest_doc(self.expected_digest()), indent=2) + "\n").encode())
        self.assertEqual(sorted(os.listdir(self.real)), ["vendor-set.json"])
        self.assertEqual(run("check", *self.src_args("--manifest", self.m))[0], 0)


class DigestOverride(Base):
    """Review 2 finding 4: --digest overrides the pin in every mode; without it the pin is checked."""

    def test_rev_digest_overrides_stale_pin(self):
        write_manifest(self.src, manifest_doc("sha256:" + "c" * 64))
        git(self.src, "init", "-q", "-b", "main")
        git(self.src, "add", "-A")
        git(self.src, "commit", "-q", "-m", "stale pin")
        base = ("check", "--rev", "HEAD", "--repo", self.src)
        code, p, _, _ = run(*base, "--digest", self.expected_digest())
        self.assertEqual((code, p["problems"], p["expected_digest"]), (0, [], self.expected_digest()))
        code, p, _, _ = run(*base)
        self.assertEqual((code, self.problems(p)), (1, ["STALE_PIN"]))

    def test_source_digest_overrides_stale_pin_and_mismatch_is_named(self):
        write_manifest(self.src, manifest_doc("sha256:" + "c" * 64))
        code, p, _, _ = run("check", *self.src_args("--digest", self.expected_digest()))
        self.assertEqual((code, self.problems(p)), (0, []))
        code, p, _, _ = run("check", *self.src_args("--digest", ZERO))
        self.assertEqual((code, self.problems(p)), (1, ["DIGEST_MISMATCH"]))
        code, p, _, _ = run("check", *self.src_args())
        self.assertEqual((code, self.problems(p)), (1, ["STALE_PIN"]))


class ReadPathsFailClosed(Base):
    """Sibling audit: every OSError on a read path is a refusal (exit 2) naming the file."""

    def test_lstat_failure_on_a_file(self):
        p = os.path.join(self.src, "contract", "v1", "alpha.schema.json")
        with mock.patch.object(cd.os, "lstat", fail_for_path(os.lstat, p)):
            self.assertRefused(("check",) + self.src_args(), "alpha.schema.json")

    def test_lstat_failure_on_a_parent(self):
        p = os.path.join(self.src, "contract", "v1")
        with mock.patch.object(cd.os, "lstat", fail_for_path(os.lstat, p)):
            self.assertRefused(("check",) + self.src_args(), "contract/v1")

    def test_open_failure(self):
        p = os.path.join(self.src, "contract", "v1", "examples", "alpha.json")
        with mock.patch.object(cd.os, "open", fail_for_path(os.open, p)):
            self.assertRefused(("check",) + self.src_args(), "alpha.json")

    def test_fstat_failure(self):
        with mock.patch.object(cd.os, "fstat", always_fail()):
            self.assertRefused(("check",) + self.src_args(), "manifest")

    def test_fstat_says_not_regular(self):
        fifo = os.stat_result((stat.S_IFIFO | 0o644, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        with mock.patch.object(cd.os, "fstat", lambda fd: fifo):
            self.assertRefused(("check",) + self.src_args(), "regular")

    def test_read_failure(self):
        class Unreadable:
            def __init__(self, fd, mode):
                self.fh = io.open(fd, mode)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.fh.close()

            def fileno(self):
                return self.fh.fileno()

            def read(self, *a):
                raise eio()
        with mock.patch.object(cd, "open", Unreadable, create=True):
            self.assertRefused(("check",) + self.src_args(), "manifest")

    def test_entry_stat_failure_while_listing(self):
        class Entry:
            name, path = "x.schema.json", os.path.join(self.src, "contract", "x.schema.json")

            def stat(self, follow_symlinks=True):
                raise eio()

        class Listing(FailingScandir):
            def __init__(self):
                self.left = [Entry()]

            def __next__(self):
                if not self.left:
                    raise StopIteration
                return self.left.pop()

        target, real = os.path.normpath(os.path.join(self.src, "contract")), os.scandir
        fake = lambda path=".", *a, **kw: Listing() if os.path.normpath(os.fspath(path)) == target \
            else real(path, *a, **kw)  # noqa: E731
        with mock.patch.object(cd.os, "scandir", fake):
            self.assertRefused(("check",) + self.src_args(), "x.schema.json")

    def test_realpath_failure(self):
        vendor = self.vendor_copy()
        m = os.path.join(self.src, *MANIFEST.split("/"))
        with mock.patch.object(cd.os.path, "realpath", always_fail()):
            self.assertRefused(("check",) + self.src_args("--vendor-root", vendor, "--manifest", m))

    def test_deep_tree_is_listed_without_recursion_limit(self):
        depth, limit = 300, 200  # deeper than the (lowered) recursion limit: the walk is iterative
        path = os.path.join(self.src, "contract")
        for _ in range(depth):
            path = os.path.join(path, "d")
            os.mkdir(path)
        write(path, "deep.schema.json", b"{}")
        rel = "contract/" + "/".join(["d"] * depth) + "/deep.schema.json"
        old = sys.getrecursionlimit()
        sys.setrecursionlimit(limit)
        try:
            code, p, text, err = run("check", *self.src_args())
        finally:
            sys.setrecursionlimit(old)
        self.assertEqual((code, p["unclassified"] if p else None), (1, [rel]), err[-2000:])


class GitPathsFailClosed(Base):
    """Sibling audit for --rev: git failures, odd ls-tree output, non-blob entries and short
    blobs are refusals (exit 2), never drift or ok."""

    def setUp(self):
        super().setUp()
        git(self.src, "init", "-q", "-b", "main")
        git(self.src, "add", "-A")
        git(self.src, "commit", "-q", "-m", "contract")
        self.argv = ("check", "--rev", "HEAD", "--repo", self.src)
        self.assertEqual(run(*self.argv)[0], 0)

    def commit(self, msg):
        git(self.src, "add", "-A")
        git(self.src, "commit", "-q", "-m", msg)

    def faking(self, verb, returncode=0, stdout=b"", exc=None, when=None):
        real = subprocess.run

        def fake(cmd, *a, **kw):
            if cmd[0] == "git" and cmd[3] == verb and (when is None or when(cmd)):
                if exc is not None:
                    raise exc
                return subprocess.CompletedProcess(cmd, returncode, stdout, b"")
            return real(cmd, *a, **kw)
        return mock.patch.object(cd.subprocess, "run", fake)

    def test_git_missing(self):
        with self.faking("rev-parse", exc=FileNotFoundError(errno.ENOENT, "No such file or directory", "git")):
            self.assertRefused(self.argv, "git could not run")

    def test_rev_parse_prints_garbage(self):
        with self.faking("rev-parse", stdout=b"not-a-sha\n"):
            self.assertRefused(self.argv, "unknown rev")

    def test_ls_tree_fails(self):
        with self.faking("ls-tree", returncode=128):
            self.assertRefused(self.argv, "ls-tree")

    def test_ls_tree_garbage_or_non_utf8(self):
        for out in (b"garbage\0", b"100644 blob abc\tx\0", b"100644 blob abc 3\t\xff.json\0"):
            with self.subTest(out=out), self.faking("ls-tree", stdout=out):
                self.assertRefused(self.argv)

    def test_cat_file_fails(self):
        with self.faking("cat-file", returncode=128):
            self.assertRefused(self.argv, "cat-file")

    def test_short_blob(self):
        with self.faking("cat-file", stdout=b""):
            self.assertRefused(self.argv, "size changed")

    def test_cat_file_failure_on_unclassified_schema(self):
        data = b'{"unclassified": true}\n'
        write(self.src, "contract/v9/new.schema.json", data)
        self.commit("unclassified")
        oid = git(self.src, "hash-object", "contract/v9/new.schema.json")
        with self.faking("cat-file", returncode=128, when=lambda cmd: oid in cmd):
            self.assertRefused(self.argv, "cat-file")

    def test_oversize_unclassified_blob(self):
        write(self.src, "contract/v9/new.schema.json", b"x" * (cd.MAX_BYTES + 1))
        self.commit("big unclassified")
        self.assertRefused(self.argv, "MiB")

    def gitlink(self, rel):
        head = git(self.src, "rev-parse", "HEAD")
        git(self.src, "update-index", "--add", "--cacheinfo", f"160000,{head},{rel}")
        git(self.src, "commit", "-q", "-m", "gitlink")

    def test_gitlink_at_a_listed_source_is_refused(self):
        git(self.src, "rm", "-q", "--cached", "contract/v1/examples/alpha.json")
        self.gitlink("contract/v1/examples/alpha.json")
        self.assertRefused(self.argv, "regular")

    def test_gitlink_under_a_scan_root_is_refused(self):
        self.gitlink("contract/v9/sub")
        self.assertRefused(self.argv, "regular")


class UpdateFailsClosed(Base):
    """Sibling audit for update: any failure while writing is a refusal (exit 2); the manifest
    stays byte-identical and no temp file is left behind."""

    def setUp(self):
        super().setUp()
        write_manifest(self.src, manifest_doc(ZERO))
        self.m = os.path.join(self.src, *MANIFEST.split("/"))
        self.dir = os.path.dirname(self.m)
        self.before = (read(self.src, MANIFEST), sorted(os.listdir(self.dir)))

    def assertUntouched(self):
        self.assertEqual((read(self.src, MANIFEST), sorted(os.listdir(self.dir))), self.before)

    def refused_while_writing(self, *patchers, needle=None):
        with after_evaluate(*patchers):
            payload = self.assertRefused(("update",) + self.src_args(), needle)
        self.assertUntouched()
        return payload

    def test_lstat_fails(self):
        self.refused_while_writing(mock.patch.object(cd.os, "lstat", fail_for_path(os.lstat, self.m)))

    def test_temp_file_creation_fails(self):
        patcher, attempts = refuse_creating(cd, lambda: PermissionError(13, "Permission denied"))
        self.refused_while_writing(patcher)
        self.assertGreaterEqual(len(attempts), 1)
        self.assertLessEqual(len(attempts), cd.TEMP_NAME_ATTEMPTS)

    def test_fsync_fails(self):
        self.refused_while_writing(mock.patch.object(cd.os, "fsync", always_fail()))

    def test_chmod_fails(self):
        patchers = [mock.patch.object(cd.os, "chmod", always_fail())]
        if hasattr(os, "fchmod"):
            patchers.append(mock.patch.object(cd.os, "fchmod", always_fail()))
        self.refused_while_writing(*patchers)

    def test_replace_fails(self):
        self.refused_while_writing(mock.patch.object(cd.os, "replace", always_fail()))

    def test_replace_and_cleanup_fail(self):
        with after_evaluate(mock.patch.object(cd.os, "replace", always_fail()),
                            mock.patch.object(cd.os, "unlink", always_fail())):
            payload = self.assertRefused(("update",) + self.src_args(), "temp file")
        self.assertEqual(read(self.src, MANIFEST), self.before[0])
        left = sorted(set(os.listdir(self.dir)) - set(self.before[1]))
        self.assertEqual(len(left), 1)
        self.assertIn(left[0], payload["error"])  # the leftover temp file is named, never hidden

    @NOT_ROOT
    def test_read_only_directory(self):
        deny_write(self, self.dir, stat.S_IRUSR | stat.S_IXUSR, stat.S_IRWXU)
        # Windows: the deny ACE makes the temp-name loop retry; cd.make_temp_file stops after
        # TEMP_NAME_ATTEMPTS names (tempfile.mkstemp would try tempfile.TMP_MAX of them)
        self.assertRefused(("update",) + self.src_args())
        self.assertUntouched()

    def test_temp_names_exhausted_is_bounded(self):
        """Every temp name refused as taken (what a directory whose ACL denies creating files
        looks like to the Windows name loop): TEMP_NAME_ATTEMPTS names, then a refusal (exit 2,
        no traceback), the manifest untouched and nothing left in its directory."""
        patcher, attempts = refuse_creating(cd, lambda: FileExistsError(errno.EEXIST, "File exists"))
        self.refused_while_writing(patcher, needle=(
            "manifest: cannot prepare the update: no usable temporary file name after 16 attempts: "
            f"{self.dir} may not be writable; nothing written"))
        self.assertEqual(len(attempts), 16)
        self.assertEqual(cd.TEMP_NAME_ATTEMPTS, 16)

    def test_manifest_changed_after_it_was_read(self):
        concurrent = read(self.src, MANIFEST) + b"\n"
        real = cd.evaluate

        def racing(a):
            out = real(a)
            write(self.src, MANIFEST, concurrent)
            return out
        with mock.patch.object(cd, "evaluate", racing):
            self.assertRefused(("update",) + self.src_args(), "changed")
        self.assertEqual(read(self.src, MANIFEST), concurrent)

    @needs_symlinks
    def test_parent_swapped_for_a_symlink_after_it_was_read(self):
        moved = os.path.join(self.tmp, "contract-moved")
        real = cd.evaluate

        def racing(a):
            out = real(a)
            os.rename(self.dir, moved)
            os.symlink(moved, self.dir)
            return out
        with mock.patch.object(cd, "evaluate", racing):
            self.assertRefused(("update",) + self.src_args(), "symlink")
        self.assertEqual((read(moved, "vendor-set.json"), sorted(os.listdir(moved))), self.before)


class LastResort(Base):
    """main never lets an exception out (except KeyboardInterrupt): internal error, exit 2."""

    def test_unexpected_exception_is_refused(self):
        for json_out in (True, False):
            with self.subTest(json_out=json_out), \
                    mock.patch.object(cd, "evaluate", side_effect=RuntimeError("boom")):
                code, p, text, err = run("check", *self.src_args(), json_out=json_out)
                self.assertEqual(code, 2, (text, err))
                if json_out:
                    self.assertEqual(p["result"], "refused")
                    self.assertIn("internal error", p["error"])
                else:
                    self.assertIn("REFUSED (exit 2): internal error: ", err)
                    self.assertNotIn("Traceback", err)

    def test_keyboard_interrupt_is_not_swallowed(self):
        with mock.patch.object(cd, "evaluate", side_effect=KeyboardInterrupt), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(KeyboardInterrupt):
                cd.main(["check", *self.src_args()])

    def test_output_failure_is_refused_not_ok(self):
        class Broken(io.StringIO):
            def write(self, s):
                raise BrokenPipeError(errno.EPIPE, "Broken pipe")
        for json_out in ((), ("--json",)):
            with self.subTest(json_out=json_out):
                err = io.StringIO()
                with contextlib.redirect_stdout(Broken()), contextlib.redirect_stderr(err):
                    try:
                        code = cd.main(["check", *self.src_args(), *json_out])
                    except Exception:  # escaped: a failure, not an error
                        code = "traceback"
                self.assertEqual(code, 2)
                self.assertIn("REFUSED (exit 2)", err.getvalue())


def iterate_fails_at(target):
    """Patch os.scandir so listing target opens fine but fails on its first entry."""
    real, target = os.scandir, os.path.normpath(target)

    def fake(path=".", *a, **kw):
        if os.path.normpath(os.fspath(path)) == target:
            return FailingScandir()
        return real(path, *a, **kw)
    return mock.patch.object(cd.os, "scandir", fake)


class ListingsIteratedFully(Base):
    """Review 3 finding 1: check_dir lists every directory it guards to the end; an error while
    iterating (not only at open) refuses (exit 2), never ok."""

    def test_source_root_iteration_failure_is_refused(self):
        for cmd in ("compute", "check", "update"):
            with self.subTest(cmd=cmd), iterate_fails_at(self.src):
                self.assertRefused((cmd,) + self.src_args(), "source root")

    def test_vendor_root_iteration_failure_is_refused(self):
        vendor = self.vendor_copy()
        for strict in ((), ("--strict",)):
            with self.subTest(strict=strict), iterate_fails_at(vendor):
                self.assertRefused(("check",) + self.src_args("--vendor-root", vendor, *strict), "vendor")

    def test_repo_iteration_failure_is_refused(self):
        git(self.src, "init", "-q", "-b", "main")
        git(self.src, "add", "-A")
        git(self.src, "commit", "-q", "-m", "contract")
        self.assertEqual(run("check", "--rev", "HEAD", "--repo", self.src)[0], 0)
        for cmd in ("compute", "check"):
            with self.subTest(cmd=cmd), iterate_fails_at(self.src):
                self.assertRefused((cmd, "--rev", "HEAD", "--repo", self.src), "repo")

    def test_manifest_directory_iteration_failure_is_refused(self):
        mdir = os.path.join(self.tmp, "m")
        os.makedirs(mdir)
        m = write(mdir, "vendor-set.json", read(self.src, MANIFEST))
        self.assertEqual(run("check", *self.src_args("--manifest", m))[0], 0)
        for cmd in ("compute", "check", "update"):
            with self.subTest(cmd=cmd), iterate_fails_at(mdir):
                self.assertRefused((cmd,) + self.src_args("--manifest", m), "manifest directory")

    def test_update_recheck_iteration_failure_writes_nothing(self):
        mdir = os.path.join(self.tmp, "m")
        os.makedirs(mdir)
        write_manifest(mdir, manifest_doc(ZERO), "vendor-set.json")  # stale pin: update would write
        m, before = os.path.join(mdir, "vendor-set.json"), read(mdir, "vendor-set.json")
        with after_evaluate(iterate_fails_at(mdir)):
            self.assertRefused(("update",) + self.src_args("--manifest", m), "manifest directory")
        self.assertEqual((read(mdir, "vendor-set.json"), os.listdir(mdir)), (before, ["vendor-set.json"]))


class EmptyArgumentsRefused(Base):
    """Review 3 finding 2: an empty or all-whitespace path, rev or digest is refused (exit 2),
    never treated as "not given" (which would check the default repo or the current directory)."""

    BLANKS = ("", " ", "\t\n")

    def setUp(self):
        super().setUp()
        cwd = os.path.join(self.tmp, "cwd")  # an empty current directory: '' must not mean '.'
        os.makedirs(cwd)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(cwd)
        git(self.src, "init", "-q", "-b", "main")
        git(self.src, "add", "-A")
        git(self.src, "commit", "-q", "-m", "contract")
        self.real_manifest = read(ROOT, MANIFEST)
        self.addCleanup(lambda: self.assertEqual(read(ROOT, MANIFEST), self.real_manifest))

    def cases(self, v):
        return {
            "--source-root": [(cmd, "--source-root", v) for cmd in ("compute", "check", "update")],
            "--vendor-root": [("check",) + self.src_args("--vendor-root", v, *s) for s in ((), ("--strict",))],
            "--manifest": [(cmd,) + self.src_args("--manifest", v) for cmd in ("compute", "check", "update")],
            "--repo": [(cmd, "--rev", "HEAD", "--repo", v) for cmd in ("compute", "check")],
            "--rev": [(cmd, "--rev", v, "--repo", self.src) for cmd in ("compute", "check")]
            + [("check", "--rev", v)],
            "--digest": [("check",) + self.src_args("--digest", v), ("check", "--digest", v)],
        }

    def test_blank_arguments_are_refused(self):
        for v in self.BLANKS:
            for flag, argvs in self.cases(v).items():
                for argv in argvs:
                    with self.subTest(value=v, argv=argv):
                        self.assertRefused(argv, f"{flag} must not be empty")

    def test_blank_arguments_are_refused_in_text_mode(self):
        for flag, argvs in self.cases("").items():
            with self.subTest(flag=flag):
                code, _, text, err = run(*argvs[0], json_out=False)
                self.assertEqual(code, 2, (text, err))
                self.assertIn(f"REFUSED (exit 2): {flag} must not be empty", err)
                self.assertEqual(text, "")

    def test_equals_spelling_is_refused_too(self):
        self.assertRefused(("check", "--source-root="), "--source-root must not be empty")
        self.assertRefused(("check", f"--source-root={self.src}", "--vendor-root="),
                           "--vendor-root must not be empty")

    def test_non_blank_arguments_still_work(self):
        self.assertEqual(run("check", *self.src_args())[0], 0)
        self.assertEqual(run("check", "--rev", "HEAD", "--repo", self.src)[0], 0)
        self.assertEqual(run("check", *self.src_args("--digest", self.expected_digest()))[0], 0)


SCRIPT = os.path.join(ROOT, "scripts", "contract_digest.py")


class InCwd(Base):
    """Base for tests that run from a chosen current directory (restored afterwards)."""

    def chdir(self, path):
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(path)

    def init_repo(self, repo=None):
        repo = repo or self.src
        git(repo, "init", "-q", "-b", "main")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "contract")
        return repo


class WrongTreeArguments(InCwd):
    """Fixup 4 / finding 1: a path argument is never normalised. `x/..` is refused (exit 2), and
    every other spelling goes to the OS as given, so `file/.` is not silently the file."""

    def test_dotdot_root_arguments_are_refused(self):
        vendor = self.vendor_copy()
        self.init_repo()
        for cwd, argv, flag in (
                (self.src, ("check", "--source-root", "KGD-absent/.."), "--source-root"),
                (self.src, ("compute", "--source-root", "KGD-absent/../"), "--source-root"),
                (self.src, ("check", "--rev", "HEAD", "--repo", "KGD-absent/.."), "--repo"),
                (vendor, ("check", "--source-root", self.src, "--vendor-root", "KGD-absent/.."), "--vendor-root"),
                (vendor, ("check", "--source-root", self.src, "--vendor-root", "KGD-absent/../.", "--strict"),
                 "--vendor-root"),
                (self.src, ("check", "--source-root", ".", "--manifest", "KGD-absent/../" + MANIFEST),
                 "--manifest")):
            with self.subTest(argv=argv):
                self.chdir(cwd)
                self.assertRefused(argv, f"{flag} ")
                self.assertRefused(argv, "'..'")

    @needs_symlinks
    def test_dotdot_through_a_symlink_is_refused(self):
        other = os.path.join(self.tmp, "other", "inner")
        os.makedirs(other)
        os.symlink(other, os.path.join(self.src, "L"))  # L/.. is "other" for the OS, src textually
        self.chdir(self.tmp)
        self.assertRefused(("check", "--source-root", "src/L/.."), "'..'")
        self.assertRefused(("check", "--source-root", os.path.join(self.src, "L", "..")), "'..'")

    def test_leading_dotdot_is_refused_too(self):
        self.chdir(os.path.join(self.src, "contract"))
        self.assertRefused(("check", "--source-root", ".."), "'..'")

    def test_manifest_spelled_as_a_directory_is_refused(self):
        self.chdir(self.src)
        for spelled in (MANIFEST + "/.", MANIFEST + "/", "./" + MANIFEST + "/."):
            for cmd in ("compute", "check"):
                with self.subTest(cmd=cmd, spelled=spelled):
                    self.assertRefused((cmd, "--source-root", ".", "--manifest", spelled))

    def test_update_through_a_directory_spelling_writes_nothing(self):
        write_manifest(self.src, manifest_doc(ZERO))  # stale pin: update would write
        before = snapshot(self.src)
        self.chdir(self.src)
        for spelled in (MANIFEST + "/.", MANIFEST + "/", "contract/v1/../vendor-set.json"):
            with self.subTest(spelled=spelled):
                self.assertRefused(("update", "--source-root", ".", "--manifest", spelled))
        self.assertEqual(snapshot(self.src), before)

    def test_ordinary_spellings_still_work(self):
        vendor = self.vendor_copy()
        self.chdir(self.tmp)
        for argv in (("check", "--source-root", "src"), ("check", "--source-root", "src/"),
                     ("check", "--source-root", "./src/."), ("check", "--source-root", self.src + "/"),
                     ("check", "--source-root", "src", "--manifest", "./src/" + MANIFEST),
                     ("check", "--source-root", "src", "--manifest", "src/./contract//vendor-set.json"),
                     ("check", "--source-root", "src", "--vendor-root", "vendor/", "--strict")):
            with self.subTest(argv=argv):
                code, p, text, err = run(*argv)
                self.assertEqual(code, 0, (text, err))
        self.chdir(self.src)
        self.assertEqual(run("check", "--source-root", ".")[0], 0)
        self.assertEqual(run("check", "--source-root", "./")[0], 0)
        self.assertEqual(vendor, os.path.join(self.tmp, "vendor"))


class RepeatedOptions(Base):
    """Fixup 4 / finding 2: an option given twice is a usage error (exit 2); argparse would keep
    only the last value, so a bad first value would never be validated."""

    def test_repeated_value_options_are_refused(self):
        vendor = self.vendor_copy()
        good = self.expected_digest()
        for argv in (("check",) + self.src_args("--digest", "garbage", "--digest", good),
                     ("check", "--source-root", os.path.join(self.tmp, "KGD-absent"), "--source-root", self.src),
                     ("check", f"--source-root={self.tmp}", f"--source-root={self.src}"),
                     ("check",) + self.src_args("--vendor-root", self.tmp, "--vendor-root", vendor),
                     ("check",) + self.src_args("--manifest", self.tmp, "--manifest",
                                                os.path.join(self.src, *MANIFEST.split("/"))),
                     ("check", "--rev", "nope", "--rev", "HEAD", "--repo", self.src),
                     ("check", "--rev", "HEAD", "--repo", self.tmp, "--repo", self.src)):
            with self.subTest(argv=argv):
                code, _, text, err = run(*argv)
                self.assertEqual(code, 2, (text, err))
                self.assertIn("more than once", err)

    def test_repeated_switches_are_refused(self):
        vendor = self.vendor_copy()
        for argv in (("check",) + self.src_args("--vendor-root", vendor, "--strict", "--strict"),
                     ("check",) + self.src_args("--json")):
            with self.subTest(argv=argv):
                code, _, text, err = run(*argv)  # run() adds --json: the second --json repeats it
                self.assertEqual(code, 2, (text, err))
                self.assertIn("more than once", err)

    def test_single_options_still_work(self):
        self.assertEqual(run("check", *self.src_args("--digest", self.expected_digest()))[0], 0)


def subprocess_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.pop("PYTHONWARNINGS", None)
    return env


@unittest.skipUnless(os.path.exists("/dev/full") and os.name == "posix", "needs /dev/full and POSIX fds")
class OutputFailures(Base):
    """Fixup 4 / finding 3: a report that cannot be written is exit 2 with a stderr message,
    in a real process: stdout on /dev/full (fails only at flush), closed, or a pipe with no
    reader. Never 0 with no report, never 120 from the interpreter's shutdown flush."""

    def script(self, *argv, stdout=None, preexec=None):
        proc = subprocess.run([sys.executable, "-B", SCRIPT, *argv], stdout=stdout, stderr=subprocess.PIPE,
                              stdin=subprocess.DEVNULL, env=subprocess_env(), preexec_fn=preexec, timeout=120)
        return proc.returncode, proc.stderr.decode("utf-8", "replace")

    def to_dev_full(self, *argv):
        with open("/dev/full", "wb") as full:
            return self.script(*argv, stdout=full)

    def assertReportFailed(self, code, err, *needles):
        self.assertEqual(code, 2, err)
        self.assertIn("REFUSED (exit 2)", err)
        self.assertNotIn("Traceback", err)
        self.assertNotIn("Exception ignored", err)
        for n in needles:
            self.assertIn(n, err)

    def test_baseline_report_goes_to_stdout(self):
        proc = subprocess.run([sys.executable, "-B", SCRIPT, "check", *self.src_args()], capture_output=True,
                              env=subprocess_env(), timeout=120)
        self.assertEqual((proc.returncode, proc.stderr), (0, b""))
        self.assertIn(b"result ok (exit 0)", proc.stdout)

    def test_dev_full(self):
        for json_out in ((), ("--json",)):
            for cmd in ("compute", "check"):
                with self.subTest(cmd=cmd, json_out=json_out):
                    self.assertReportFailed(*self.to_dev_full(cmd, *self.src_args(*json_out)), "report")

    def test_dev_full_json_refusal(self):
        code, err = self.to_dev_full("check", "--source-root", os.path.join(self.tmp, "KGD-absent"), "--json")
        self.assertReportFailed(code, err, "does not exist")

    def test_dev_full_after_update_says_the_manifest_was_written(self):
        write_manifest(self.src, manifest_doc(ZERO))
        for json_out in ((), ("--json",)):
            with self.subTest(json_out=json_out):
                write_manifest(self.src, manifest_doc(ZERO))
                code, err = self.to_dev_full("update", *self.src_args(*json_out))
                self.assertReportFailed(code, err, "was updated", self.expected_digest())
                self.assertEqual(json.loads(read(self.src, MANIFEST))["digest"], self.expected_digest())

    def test_stdout_closed(self):
        for json_out in ((), ("--json",)):
            with self.subTest(json_out=json_out):
                code, err = self.script("check", *self.src_args(*json_out), preexec=lambda: os.close(1))
                self.assertReportFailed(code, err, "stdout")

    def test_pipe_with_no_reader(self):
        for json_out in ((), ("--json",)):
            with self.subTest(json_out=json_out):
                r, w = os.pipe()
                os.close(r)  # closed before the child starts: every write is EPIPE
                try:
                    code, err = self.script("check", *self.src_args(*json_out), stdout=w)
                finally:
                    os.close(w)
                self.assertReportFailed(code, err, "report")

    def test_stdout_none_in_process(self):
        err = io.StringIO()
        for json_out in ((), ("--json",)):
            with self.subTest(json_out=json_out), mock.patch.object(sys, "stdout", None), \
                    contextlib.redirect_stderr(err):
                self.assertEqual(cd.main(["check", *self.src_args(*json_out)]), 2)
        self.assertIn("REFUSED (exit 2)", err.getvalue())

    def test_flush_failure_in_process(self):
        class FailsOnFlush(io.StringIO):
            def flush(self):
                raise OSError(errno.ENOSPC, "No space left on device")
        for json_out in ((), ("--json",)):
            with self.subTest(json_out=json_out):
                err = io.StringIO()
                with contextlib.redirect_stdout(FailsOnFlush()), contextlib.redirect_stderr(err):
                    self.assertEqual(cd.main(["check", *self.src_args(*json_out)]), 2)
                self.assertIn("REFUSED (exit 2)", err.getvalue())


class RealpathStrict(Base):
    """Fixup 4 / finding 4: an lstat error inside os.path.realpath (stdlib) is a refusal; the
    default strict=False would swallow it and the check would pass."""

    def eio_resolving(self, ancestor):
        """realpath(strict=True) of a path below `ancestor` raises EIO. POSIX: lstat of the
        ancestor fails (realpath lstats every component). Windows: realpath resolves a path
        with one _getfinalpathname call (never lstat), so that call fails for every path at
        or below the ancestor, as it would with an I/O error there."""
        if os.name != "nt":
            return mock.patch.object(os, "lstat", fail_for_path(os.lstat, ancestor))
        import ntpath
        real, top = ntpath._getfinalpathname, os.path.normcase(os.path.normpath(ancestor))

        def fake(path, *a, **kw):
            p = os.path.normcase(os.path.normpath(os.fsdecode(path)))
            if p == top or p.startswith(top.rstrip(os.sep) + os.sep):
                raise eio()
            return real(path, *a, **kw)
        return mock.patch.object(ntpath, "_getfinalpathname", fake)

    def assertEioResolving(self, path):
        """Precondition: inside eio_resolving, strict realpath of `path` really fails."""
        with self.assertRaises(OSError):
            os.path.realpath(path, strict=True)

    def test_eio_on_an_ancestor_of_the_vendor_root(self):
        vendor = self.vendor_copy()
        self.assertEqual(run("check", *self.src_args("--vendor-root", vendor))[0], 0)
        with self.eio_resolving(self.tmp):
            self.assertEioResolving(vendor)
            self.assertRefused(("check",) + self.src_args("--vendor-root", vendor))
            self.assertRefused(("check",) + self.src_args("--vendor-root", vendor, "--strict"))

    def test_eio_on_an_ancestor_of_the_manifest(self):
        vendor = self.vendor_copy()
        mparent = os.path.join(self.tmp, "mparent")
        m = write(os.path.join(mparent, "m"), "vendor-set.json", read(self.src, MANIFEST))
        argv = ("check",) + self.src_args("--vendor-root", vendor, "--manifest", m)
        self.assertEqual(run(*argv)[0], 0)
        with self.eio_resolving(mparent):
            self.assertEioResolving(m)
            self.assertRefused(argv)


class UnicodeControls(Base):
    """Fixup 4 / finding 5: C1 controls (U+0085 ...) and Unicode line/paragraph separators
    (U+2028, U+2029) are refused in manifest paths and listed names, like C0 and DEL."""

    BAD = ("\u0085", "\u0080", "\u009f", " ", " ")

    def test_correctly_pinned_vendor_path_is_refused(self):
        for ch in self.BAD:
            with self.subTest(ch=hex(ord(ch))):
                files = dict(FILES)
                s = "contract/v1/alpha.schema.json"
                files[s] = (f"alpha{ch}.schema.json",) + FILES[s][1:]
                write_manifest(self.src, manifest_doc(self.expected_digest(files), files))
                self.assertRefused(("check",) + self.src_args(), "control character")

    def test_correctly_pinned_source_path_is_refused(self):
        for ch in self.BAD:
            with self.subTest(ch=hex(ord(ch))):
                files = {k: v for k, v in FILES.items() if k != "contract/v1/examples/alpha.json"}
                files[f"contract/v1/examples/al{ch}pha.json"] = FILES["contract/v1/examples/alpha.json"]
                self.build_source(self.src, files)
                self.assertRefused(("check",) + self.src_args(), "control character")

    def test_listed_names_are_refused(self):
        vendor = self.vendor_copy()
        for ch in self.BAD:
            with self.subTest(ch=hex(ord(ch))):
                p = write(self.src, f"contract/v1/notes{ch}.md", b"x")
                self.assertRefused(("check",) + self.src_args(), "control character")
                os.remove(p)
                p = write(vendor, f"extra{ch}.txt", b"x")
                self.assertRefused(("check",) + self.src_args("--vendor-root", vendor), "control character")
                os.remove(p)

    def test_listed_names_in_a_commit_are_refused(self):
        write(self.src, "contract/v1/notes .md", b"x")
        git(self.src, "init", "-q", "-b", "main")
        git(self.src, "add", "-A")
        git(self.src, "commit", "-q", "-m", "odd name")
        self.assertRefused(("check", "--rev", "HEAD", "--repo", self.src), "control character")

    def test_ordinary_unicode_is_still_allowed(self):
        files = dict(FILES)
        s = "contract/v1/alpha.schema.json"
        files[s] = ("alpha-é中.schema.json",) + FILES[s][1:]
        write_manifest(self.src, manifest_doc(self.expected_digest(files), files))
        self.assertEqual(run("check", *self.src_args())[0], 0)


class GitOutputStrict(Base):
    """Fixup 4 / finding 6: git output must have exactly the expected shape: ls-tree a sequence
    of complete NUL-terminated records naming the requested path, rev-parse one object id and a
    newline, cat-file exactly the blob listed (its object id is recomputed)."""

    def setUp(self):
        super().setUp()
        git(self.src, "init", "-q", "-b", "main")
        git(self.src, "add", "-A")
        git(self.src, "commit", "-q", "-m", "contract")
        self.argv = ("check", "--rev", "HEAD", "--repo", self.src)
        self.assertEqual(run(*self.argv)[0], 0)

    def rewriting(self, verb, fn, when=None):
        real = subprocess.run

        def fake(cmd, *a, **kw):
            proc = real(cmd, *a, **kw)
            if cmd[0] == "git" and cmd[3] == verb and (when is None or when(cmd)):
                return subprocess.CompletedProcess(cmd, proc.returncode, fn(proc.stdout), proc.stderr)
            return proc
        return mock.patch.object(cd.subprocess, "run", fake)

    def test_ls_tree_without_final_nul(self):
        with self.rewriting("ls-tree", lambda out: out[:-1] if out.endswith(b"\0") else out):
            self.assertRefused(self.argv)

    def test_ls_tree_last_name_truncated(self):
        def cut(out):
            return out[:-2] + b"\0" if out.endswith(b"\0") else out
        with self.rewriting("ls-tree", cut, when=lambda cmd: cmd[-1] == "contract/v1/alpha.schema.json"):
            self.assertRefused(self.argv)
        with self.rewriting("ls-tree", lambda out: out[:-2] if out.endswith(b"\0") else out,
                            when=lambda cmd: cmd[-1] == "contract/v1/alpha.schema.json"):
            self.assertRefused(self.argv)

    def test_ls_tree_empty_record(self):
        with self.rewriting("ls-tree", lambda out: out + b"\0" if out else out):
            self.assertRefused(self.argv)

    def test_ls_tree_names_another_path(self):
        with self.rewriting("ls-tree", lambda out: out.replace(b"\tcontract/v1/alpha.schema.json\0",
                                                               b"\tcontract/v1/alphA.schema.json\0"),
                            when=lambda cmd: cmd[-1] == "contract/v1/alpha.schema.json" and "-r" not in cmd):
            self.assertRefused(self.argv)

    def test_ls_tree_duplicate_record(self):
        with self.rewriting("ls-tree", lambda out: out * 2,
                            when=lambda cmd: cmd[-1] == "contract/v1/alpha.schema.json"):
            self.assertRefused(self.argv)

    def test_rev_parse_without_newline(self):
        with self.rewriting("rev-parse", lambda out: out.rstrip(b"\n")):
            self.assertRefused(self.argv)

    def test_rev_parse_with_extra_text(self):
        with self.rewriting("rev-parse", lambda out: b" " + out):
            self.assertRefused(self.argv)

    def test_cat_file_same_length_other_bytes(self):
        flip = lambda out: bytes([out[0] ^ 1]) + out[1:] if out else out  # noqa: E731
        oid = git(self.src, "hash-object", "contract/v1/alpha.schema.json")
        alpha = lambda cmd: cmd[-1] == oid  # noqa: E731  (not the manifest: that would fail to parse)
        with self.rewriting("cat-file", flip, when=alpha):
            self.assertRefused(self.argv, "object id")
        vendor = self.vendor_copy()
        with self.rewriting("cat-file", flip, when=alpha):
            self.assertRefused(self.argv + ("--vendor-root", vendor), "object id")

    def test_real_output_still_parses(self):
        self.assertEqual(run(*self.argv)[0], 0)
        self.assertEqual(run(*self.argv, "--vendor-root", self.vendor_copy(), "--strict")[0], 0)


class ChangedWhileChecking(Base):
    """Fixup 4 / finding 7: a file read OK that is gone from the later listing (or the reverse)
    means the tree changed while it was being checked: refused, never ok."""

    def deleting_after_read(self, target):
        real = cd.read_file

        def fake(path, what):
            data = real(path, what)
            if os.path.normpath(path) == os.path.normpath(target):
                os.remove(path)
            return data
        return mock.patch.object(cd, "read_file", fake)

    def test_vendor_file_deleted_after_read(self):
        vendor = self.vendor_copy()
        for strict in ((), ("--strict",)):
            with self.subTest(strict=strict):
                write(vendor, "examples/alpha.json", read(self.src, "contract/v1/examples/alpha.json"))
                with self.deleting_after_read(os.path.join(vendor, "examples", "alpha.json")):
                    self.assertRefused(("check",) + self.src_args("--vendor-root", vendor, *strict), "changed")

    def test_vendor_file_appearing_after_a_missing_read(self):
        vendor = self.vendor_copy()
        target = os.path.join(vendor, "examples", "alpha.json")
        data = read(vendor, "examples/alpha.json")
        os.remove(target)
        real = cd.DirTree.read

        def fake(tree, rel, what=None):
            out = real(tree, rel, what)
            if tree.label == "vendor" and rel == "examples/alpha.json" and out is None:
                write(vendor, rel, data)
            return out
        with mock.patch.object(cd.DirTree, "read", fake):
            self.assertRefused(("check",) + self.src_args("--vendor-root", vendor), "changed")

    def test_source_file_deleted_after_read(self):
        with self.deleting_after_read(os.path.join(self.src, "contract", "v1", "alpha.schema.json")):
            self.assertRefused(("check",) + self.src_args(), "changed")

    def test_not_vendored_file_deleted_after_listing(self):
        target = os.path.join(self.src, "contract", "v1", "beta.schema.json")
        real = cd.DirTree.files

        def fake(tree, top=""):
            out = real(tree, top)
            if top == "contract" and os.path.exists(target):
                os.remove(target)
            return out
        with mock.patch.object(cd.DirTree, "files", fake):
            self.assertRefused(("check",) + self.src_args(), "changed")


class MissingSides(Base):
    """Fixup 4 / finding 8: MISSING names the side (source, vendor or both); the digest is only
    computed when both sides of every file were read."""

    def setUp(self):
        super().setUp()
        self.vendor = self.vendor_copy()

    def row(self, p, vendor):
        return next(f for f in p["files"] if f["vendor"] == vendor)

    def test_source_missing_vendor_present(self):
        os.remove(os.path.join(self.src, "contract", "v1", "alpha.schema.json"))
        code, p, _, _ = run("check", *self.src_args("--vendor-root", self.vendor))
        self.assertEqual((code, self.row(p, "alpha.schema.json")["side"], p["digest"]), (1, "source", None))
        self.assertIn("MISSING", self.problems(p))

    def test_both_missing(self):
        os.remove(os.path.join(self.src, "contract", "v1", "alpha.schema.json"))
        os.remove(os.path.join(self.vendor, "alpha.schema.json"))
        code, p, _, _ = run("check", *self.src_args("--vendor-root", self.vendor))
        self.assertEqual((code, self.row(p, "alpha.schema.json")["side"], p["digest"]), (1, "both", None))
        _, _, text, _ = run("check", *self.src_args("--vendor-root", self.vendor), json_out=False)
        self.assertIn("source and vendor", text)

    def test_vendor_missing(self):
        os.remove(os.path.join(self.vendor, "alpha.schema.json"))
        code, p, _, _ = run("check", *self.src_args("--vendor-root", self.vendor))
        self.assertEqual((code, self.row(p, "alpha.schema.json")["side"], p["digest"]), (1, "vendor", None))

    def test_update_never_pins_with_a_missing_file(self):
        write_manifest(self.src, manifest_doc(ZERO))
        os.remove(os.path.join(self.src, "contract", "v1", "alpha.schema.json"))
        before = read(self.src, MANIFEST)
        code, p, _, _ = run("update", *self.src_args())
        self.assertEqual((code, p["digest"], p["updated"]), (1, None, False))
        self.assertEqual(read(self.src, MANIFEST), before)


class UpdateRace(Base):
    """Fixup 4 / finding 9: a manifest changed between update's re-read and its os.replace
    (different identity: device, inode, size or mtime) is never overwritten: exit 2, nothing
    written, temp removed."""

    def setUp(self):
        super().setUp()
        write_manifest(self.src, manifest_doc(ZERO))
        self.m = os.path.join(self.src, *MANIFEST.split("/"))
        self.dir = os.path.dirname(self.m)
        self.names = sorted(os.listdir(self.dir))

    def racing_fsync(self, change):
        real, done = os.fsync, []

        def fake(fd):
            if not done:  # the temp file's fsync: after the re-read, before os.replace
                done.append(True)
                change()
            return real(fd)
        return mock.patch.object(cd.os, "fsync", fake)

    def test_rewritten_in_place(self):
        concurrent = read(self.src, MANIFEST).replace(b"synthetic", b"concurrent edit of the")
        with self.racing_fsync(lambda: write(self.src, MANIFEST, concurrent)):
            self.assertRefused(("update",) + self.src_args(), "changed")
        self.assertEqual((read(self.src, MANIFEST), sorted(os.listdir(self.dir))), (concurrent, self.names))

    def test_replaced_by_another_file_of_the_same_size(self):
        concurrent = read(self.src, MANIFEST).replace(b"synthetic", b"SYNTHETIC")

        def swap():
            other = write(self.tmp, "other.json", concurrent)
            os.replace(other, self.m)
        with self.racing_fsync(swap):
            self.assertRefused(("update",) + self.src_args(), "changed")
        self.assertEqual((read(self.src, MANIFEST), sorted(os.listdir(self.dir))), (concurrent, self.names))

    def test_unchanged_manifest_is_still_updated(self):
        self.assertEqual(run("update", *self.src_args())[0], 0)
        self.assertEqual(json.loads(read(self.src, MANIFEST))["digest"], self.expected_digest())


class GitEnvironment(Base):
    """Fixup 4 / finding 10: git runs with GIT_NO_LAZY_FETCH=1 and GIT_TERMINAL_PROMPT=0 after
    every caller GIT_* variable is removed, so a partial clone never fetches (or writes) objects."""

    def setUp(self):
        super().setUp()
        git(self.src, "init", "-q", "-b", "main")
        git(self.src, "add", "-A")
        git(self.src, "commit", "-q", "-m", "contract")

    def test_environment_passed_to_git(self):
        seen, real = [], subprocess.run

        def spy(cmd, *a, **kw):
            seen.append(kw.get("env"))
            return real(cmd, *a, **kw)
        caller = {"GIT_DIR": os.path.join(self.tmp, "nowhere"), "GIT_NO_LAZY_FETCH": "0",
                  "GIT_TERMINAL_PROMPT": "1", "GIT_CONFIG_PARAMETERS": "'core.bare'='true'"}
        with mock.patch.dict(os.environ, caller), mock.patch.object(cd.subprocess, "run", spy):
            self.assertEqual(run("check", "--rev", "HEAD", "--repo", self.src)[0], 0)
        self.assertTrue(seen)
        for env in seen:
            self.assertEqual((env.get("GIT_NO_LAZY_FETCH"), env.get("GIT_TERMINAL_PROMPT")), ("1", "0"))
            self.assertNotIn("GIT_DIR", env)
            self.assertNotIn("GIT_CONFIG_PARAMETERS", env)

    def test_partial_clone_does_not_lazy_fetch(self):
        version = git(self.src, "--version").split()[2]
        if tuple(int(x) for x in version.split(".")[:2] if x.isdigit()) < (2, 44):
            self.skipTest(f"git {version} does not honour GIT_NO_LAZY_FETCH")
        git(self.src, "config", "uploadpack.allowFilter", "true")
        clone = os.path.join(self.tmp, "clone")
        git(self.tmp, "clone", "-q", "--no-checkout", "--filter=blob:none", "file://" + self.src, clone)

        def objects():
            return sorted(os.path.relpath(os.path.join(d, f), clone) for d, _, fs in
                          os.walk(os.path.join(clone, ".git", "objects")) for f in fs)
        before = objects()
        self.assertRefused(("check", "--rev", "HEAD", "--repo", clone))
        self.assertEqual(objects(), before)  # nothing fetched, nothing written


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
        names = ("waypoint-suggestions", "feature-owner-map", "feature-plan-proposals", "addon-checks",
                 "profession-cooldowns", "profession-skills")
        want = {(f"contract/v1/{n}.schema.json", f"{n}.schema.json", "schema") for n in names}
        want |= {(f"contract/v1/examples/{n}.json", f"examples/{n}.json", "example") for n in names}
        want |= {(f"companion/schema/v{n}.json", f"companion/schema/v{n}.json", "schema") for n in (2, 3)}
        want |= {("contract/v1/raid-readiness-exchange.schema.json", "raid-readiness.schema.json", "schema"),
                 ("contract/v1/examples/raid-readiness-exchange.json", "examples/raid-readiness.json", "example")}
        doc = self.load()
        self.assertEqual({(f["source"], f["vendor"], f["role"]) for f in doc["files"]}, want)
        self.assertEqual((doc["format"], doc["version"]), ("kitguide-vendor-set", 1))
        self.assertEqual(doc["digest"], VENDOR_SET_DIGEST)  # the one canonical pin; contract_digest check recomputes it
        for n in doc["not_vendored"]:
            self.assertTrue(n["reason"].strip(), n["source"])


if __name__ == "__main__":
    unittest.main()
