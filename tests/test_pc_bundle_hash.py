"""KGD-pc-bundle-hash-pin: dist-pc/waypoint-pc.zip.sha256, written by scripts/build_pc_bundle.py
next to the zip and verified by its --check. Every build and every broken state lives in a temp
dir (the module's OUT_DIR is patched); the repo's dist-pc/ is only read, never written."""
import contextlib, hashlib, importlib.util, io, os, re, shutil, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _symlinks import require_symlinks  # noqa: E402  (D-010: skip only where symlinks cannot be made)
from _winperm import deny_read  # noqa: E402  (chmod on POSIX, an icacls deny ACE on Windows)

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


OLD_NS = 10**18  # 2001-09-09: a write after aging moves a file's or folder's mtime off this


def snapshot(top, age=False, unread=()):
    """Every path under top and top itself (the listing; links not followed) -> (lstat
    st_mtime_ns, the file's bytes, a link's target or None for a folder). age=True first sets
    every mtime to OLD_NS, so a later snapshot shows even a rewrite with the same bytes, except
    a symlink is left alone when os.utime cannot take follow_symlinks=False (Windows would
    follow it, and a dangling target raises FileNotFoundError). A path in `unread` (a file
    the test made unreadable) is recorded by lstat only, not opened."""
    got = {}
    can_lchtimes = os.utime in os.supports_follow_symlinks
    for d, dirs, files in os.walk(top):
        for p in [os.path.join(d, n) for n in files + dirs] + [top] * (d == top):
            if age and not (os.path.islink(p) and not can_lchtimes):
                kw = {"ns": (OLD_NS, OLD_NS)}
                if can_lchtimes:
                    kw["follow_symlinks"] = False
                os.utime(p, **kw)
            if os.path.islink(p):
                body = os.readlink(p)
            elif os.path.isdir(p):
                body = None
            elif p in unread:
                body = "unread"
            else:
                with open(p, "rb") as fh:
                    body = fh.read()
            got[os.path.relpath(p, top)] = (os.lstat(p).st_mtime_ns, body)
    return got


def payloads(snap):
    """Link targets (os.readlink) and file/folder contents only, no mtimes."""
    return {k: body for k, (_mtime, body) in snap.items()}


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

    @contextlib.contextmanager
    def out_removed_after(self):
        try:
            yield
        finally:
            os.remove(self.out)

    def put(self, name, data):
        with open(os.path.join(self.out, name), "wb") as fh:
            fh.write(data)

    def assert_check_fails(self, problem, unread=()):
        before = snapshot(self.tmp, age=True, unread=unread)
        rc, out, err = run(["--check"])
        self.assertEqual(rc, 1, err)
        self.assertIn("STALE", out)
        self.assertIn(f"dist-pc: {problem}", err)  # names the problem
        self.assertIn(RERUN, err.splitlines()[-1])  # and the fix, last
        after = snapshot(self.tmp, unread=unread)
        self.assertEqual(payloads(after), payloads(before))  # link targets and contents unchanged
        self.assertEqual(after, before)  # --check writes nothing

    def test_build_writes_zip_readme_and_hash_line(self):
        self.assertEqual(sorted(os.listdir(self.out)), ["README.md", ZIP, HASH])
        with open(os.path.join(self.out, ZIP), "rb") as fh:
            built = fh.read()
        self.assertEqual(built, self.data)
        with open(self.hash, "rb") as fh:
            self.assertEqual(fh.read(), f"{sha(built)}  {ZIP}\n".encode("ascii"))

    def test_check_passes_on_a_fresh_build_and_writes_nothing(self):
        before = snapshot(self.tmp, age=True)
        self.assertEqual(run(["--check"]), (0, f"dist-pc up to date (sha256 {self.sha})\n", ""))
        after = snapshot(self.tmp)
        self.assertEqual(payloads(after), payloads(before))  # link targets and contents unchanged
        self.assertEqual(after, before)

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
            "three spaces": f"{h}   {ZIP}\n",
            "two spaces and a trailing space": f"{h}  {ZIP} \n",
            "leading space": f" {h}  {ZIP}\n",
            "binary marker": f"{h} *{ZIP}\n",
            "two spaces and a binary marker": f"{h}  *{ZIP}\n",
            "extra second line": f"{h}  {ZIP}\n{h}  {ZIP}\n",
            "trailing blank line": f"{h}  {ZIP}\n\n",
            "empty": "",
        }.items():
            with self.subTest(label):
                self.put(HASH, text.encode("ascii"))
                self.assert_check_fails(f"{HASH} is not one line")

    @unittest.skipIf(os.name != "nt" and os.geteuid() == 0, "root can read a file whatever its mode")
    def test_unreadable_hash_file(self):
        restore = deny_read(self, self.hash)  # asserts open() really raises PermissionError
        self.assert_check_fails(f"{HASH} cannot be read", unread=(self.hash,))
        restore()

    def test_hash_path_is_a_directory(self):
        os.remove(self.hash)
        os.mkdir(self.hash)
        self.assert_check_fails(f"{HASH} is not a regular file")

    def test_build_refuses_a_directory_at_the_hash_path(self):
        os.remove(self.hash)
        os.mkdir(self.hash)
        before = snapshot(self.tmp, age=True)
        rc, _, err = run([])
        self.assertEqual(rc, 1)
        self.assertIn(f"{HASH} is not a regular file", err)
        after = snapshot(self.tmp)
        self.assertEqual(payloads(after), payloads(before))  # link targets and contents unchanged
        self.assertEqual(after, before)  # refused before any write

    def test_build_refuses_a_linked_or_non_folder_out_dir(self):
        shutil.rmtree(self.out)
        elsewhere = os.path.join(self.tmp, "elsewhere")  # e.g. a WoW folder
        os.mkdir(elsewhere)
        for label, make in {
            "link to a folder": lambda: os.symlink(elsewhere, self.out),
            "dangling link": lambda: os.symlink(os.path.join(self.tmp, "nowhere"), self.out),
            "file": lambda: open(self.out, "wb").close(),
        }.items():
            with self.subTest(label), contextlib.ExitStack() as stack:
                if "link" in label:  # make() calls os.symlink; skip before out_removed_after, which removes dist-pc
                    require_symlinks(self)
                stack.enter_context(self.out_removed_after())
                make()
                before = snapshot(self.tmp, age=True)
                rc, out, err = run([])
                self.assertEqual((rc, out), (1, ""), err)
                self.assertEqual(err, f"dist-pc: dist-pc is a link or not a folder; remove it; fix that and {RERUN}\n")
                after = snapshot(self.tmp)
                self.assertEqual(payloads(after), payloads(before))  # link target and files under it unchanged
                self.assertEqual(after, before)  # refused before any write
                rc, _, err = run(["--check"])  # reads only: no crash, nothing written
                self.assertEqual(rc, 1, err)
                self.assertIn(RERUN, err.splitlines()[-1])
                after = snapshot(self.tmp)
                self.assertEqual(payloads(after), payloads(before))
                self.assertEqual(after, before)

    def assert_replaces_hard_link(self, name):
        """An output name that is a hard link to a file outside dist-pc/ (e.g. in a WoW folder on the
        same volume): the build swaps in a new file and never writes through the link."""
        want = {ZIP: self.data, "README.md": bpb.readme(self.sha, len(self.data)).encode("utf-8"),
                HASH: f"{self.sha}  {ZIP}\n".encode("ascii")}[name]
        os.mkdir(os.path.join(self.tmp, "outside"))
        victim, path = os.path.join(self.tmp, "outside", name + ".victim"), os.path.join(self.out, name)
        sentinel = b"outside file, must not change: " + name.encode("ascii")
        with open(victim, "wb") as fh:
            fh.write(sentinel)
        os.remove(path)
        try:
            os.link(victim, path)
        except (AttributeError, NotImplementedError, OSError) as e:
            self.skipTest(f"no hard links here: {e!r}")
        self.assertEqual(os.stat(path).st_nlink, 2)
        rc, _, err = run([])
        self.assertEqual(rc, 0, err)
        with open(victim, "rb") as fh:
            self.assertEqual(fh.read(), sentinel)  # the outside file was not written through the link
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(), want)
        self.assertEqual(os.stat(path).st_nlink, 1)  # a new file, no longer linked
        self.assertEqual(run(["--check"]), (0, f"dist-pc up to date (sha256 {self.sha})\n", ""))
        self.assertEqual(sorted(os.listdir(self.out)), ["README.md", ZIP, HASH])  # no temp file left

    def test_build_replaces_a_hard_linked_zip(self):
        self.assert_replaces_hard_link(ZIP)

    def test_build_replaces_a_hard_linked_readme(self):
        self.assert_replaces_hard_link("README.md")

    def test_build_replaces_a_hard_linked_hash_file(self):
        self.assert_replaces_hard_link(HASH)

    def test_a_failed_replace_leaves_no_temp_file(self):
        for name in ("README.md", ZIP, HASH):
            self.put(name, b"previous " + name.encode("ascii"))
        before = payloads(snapshot(self.out))
        with mock.patch.object(bpb.os, "replace", side_effect=OSError(28, "No space left on device")):
            rc, out, err = run([])
        self.assertEqual((rc, out), (1, ""), err)
        self.assertEqual(err, f"dist-pc: [Errno 28] No space left on device; fix that and {RERUN}\n")
        self.assertEqual(sorted(os.listdir(self.out)), ["README.md", ZIP, HASH])  # temp file removed
        self.assertEqual(payloads(snapshot(self.out)), before)  # the final names still hold their old bytes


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
