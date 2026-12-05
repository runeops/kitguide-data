"""KGD-pc-bundle-hash-pin: dist-pc/waypoint-pc.zip.sha256, written by scripts/build_pc_bundle.py
next to the zip and verified by its --check. Every build and every broken state lives in a temp
dir (the module's OUT_DIR is patched); the repo's dist-pc/ is only read, never written."""
import contextlib, hashlib, importlib.util, io, os, re, shutil, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist-pc")
_spec = importlib.util.spec_from_file_location("bpb_hash", os.path.join(ROOT, "scripts", "build_pc_bundle.py"))
bpb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bpb)
ZIP, HASH = "waypoint-pc.zip", "waypoint-pc.zip.sha256"
LINE = re.compile(rb"[0-9a-f]{64}  waypoint-pc\.zip\n")
RERUN = "rerun python3 scripts/build_pc_bundle.py"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = bpb.main(argv)
    return rc, out.getvalue(), err.getvalue()


def snapshot(top):
    """Every path under top, with the bytes of each file (None for a folder)."""
    got = {}
    for d, dirs, files in os.walk(top):
        for n in dirs:
            got[os.path.relpath(os.path.join(d, n), top)] = None
        for n in files:
            with open(os.path.join(d, n), "rb") as fh:
                got[os.path.relpath(os.path.join(d, n), top)] = fh.read()
    return got


class HashFile(unittest.TestCase):
    """A build into a temp OUT_DIR, then --check on it as built and in each broken state."""

    @classmethod
    def setUpClass(cls):
        cls.data = bpb.build_bytes()
        cls.sha = sha(cls.data)

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.out = os.path.join(self.tmp, "dist-pc")
        patch = mock.patch.object(bpb, "OUT_DIR", self.out)
        patch.start()
        self.addCleanup(patch.stop)
        rc, _, err = run([])
        self.assertEqual(rc, 0, err)
        self.hash = os.path.join(self.out, HASH)

    def put(self, name, data):
        with open(os.path.join(self.out, name), "wb") as fh:
            fh.write(data)

    def assert_check_fails(self, problem):
        before = snapshot(self.tmp)
        rc, out, err = run(["--check"])
        self.assertEqual(rc, 1, err)
        self.assertIn("STALE", out)
        self.assertIn(f"dist-pc: {problem}", err)  # names the problem
        self.assertIn(RERUN, err.splitlines()[-1])  # and the fix, last
        self.assertEqual(snapshot(self.tmp), before)  # --check writes nothing

    def test_build_writes_zip_readme_and_hash_line(self):
        self.assertEqual(sorted(os.listdir(self.out)), ["README.md", ZIP, HASH])
        with open(os.path.join(self.out, ZIP), "rb") as fh:
            built = fh.read()
        self.assertEqual(built, self.data)
        with open(self.hash, "rb") as fh:
            self.assertEqual(fh.read(), f"{sha(built)}  {ZIP}\n".encode("ascii"))

    def test_check_passes_on_a_fresh_build_and_writes_nothing(self):
        before = snapshot(self.tmp)
        self.assertEqual(run(["--check"]), (0, f"dist-pc up to date (sha256 {self.sha})\n", ""))
        self.assertEqual(snapshot(self.tmp), before)

    def test_missing_hash_file(self):
        os.remove(self.hash)
        self.assert_check_fails(f"{HASH} is missing")

    def test_stale_hash(self):
        self.put(HASH, f"{sha(b'other bytes')}  {ZIP}\n".encode("ascii"))
        self.assert_check_fails(f"{HASH} does not match {ZIP}")
        self.assert_check_fails(f"{HASH} is not what the source builds")

    def test_stale_zip_with_a_hash_that_matches_it(self):
        other = self.data + b"stale"
        self.put(ZIP, other)
        self.put(HASH, f"{sha(other)}  {ZIP}\n".encode("ascii"))
        self.assert_check_fails(f"{ZIP} is stale")
        self.assert_check_fails(f"{HASH} is not what the source builds")

    def test_malformed_hash_lines(self):
        h = self.sha
        for label, text in {
            "wrong filename": f"{h}  other.zip\n",
            "path, not the name": f"{h}  dist-pc/{ZIP}\n",
            "uppercase hex": f"{h.upper()}  {ZIP}\n",
            "CRLF": f"{h}  {ZIP}\r\n",
            "no trailing newline": f"{h}  {ZIP}",
            "single space": f"{h} {ZIP}\n",
            "binary marker": f"{h} *{ZIP}\n",
            "two spaces and a binary marker": f"{h}  *{ZIP}\n",
            "extra second line": f"{h}  {ZIP}\n{h}  {ZIP}\n",
            "trailing blank line": f"{h}  {ZIP}\n\n",
            "empty": "",
        }.items():
            with self.subTest(label):
                self.put(HASH, text.encode("ascii"))
                self.assert_check_fails(f"{HASH} is not one line")

    def test_hash_path_is_a_directory(self):
        os.remove(self.hash)
        os.mkdir(self.hash)
        self.assert_check_fails(f"{HASH} is not a regular file")

    def test_build_refuses_a_directory_at_the_hash_path(self):
        os.remove(self.hash)
        os.mkdir(self.hash)
        before = snapshot(self.tmp)
        rc, _, err = run([])
        self.assertEqual(rc, 1)
        self.assertIn(f"{HASH} is not a regular file", err)
        self.assertEqual(snapshot(self.tmp), before)  # refused before any write


class CommittedHash(unittest.TestCase):
    """The real tree: read only."""

    def test_committed_hash_file_is_the_committed_zips(self):
        with open(os.path.join(DIST, HASH), "rb") as fh:
            raw = fh.read()
        with open(os.path.join(DIST, ZIP), "rb") as fh:
            zbytes = fh.read()
        self.assertTrue(LINE.fullmatch(raw), raw)
        self.assertEqual(raw, f"{sha(zbytes)}  {ZIP}\n".encode("ascii"))

    def test_repo_check_passes(self):
        self.assertEqual(os.path.normcase(bpb.OUT_DIR), os.path.normcase(DIST))
        rc, out, err = run(["--check"])
        self.assertEqual(rc, 0, out + err)
