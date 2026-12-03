"""Test helper (stdlib only, D-010): skip what needs symlinks where they cannot be created.

On Windows, os.symlink needs SeCreateSymbolicLinkPrivilege (an elevated account, or Developer
Mode); an unprivileged account gets OSError WinError 1314 ("A required privilege is not held by
the client"). The tests must still pass there, so every test that creates a symlink is guarded:

- can_symlink(): creates one symlink in a fresh temp dir, once per process (cached; tests clear
  the cache with can_symlink.cache_clear()), and is False on OSError, NotImplementedError or no
  os.symlink at all. On Linux, macOS and the windows-latest runner (an administrator) it is
  True, so nothing is skipped there.
- @needs_symlinks on a test method (checked when it runs, before its body) or on a TestCase
  class (checked in setUp, before the class's own setUp): every path of that test needs one.
- require_symlinks(test) inside a `with self.subTest(...)` block, before the symlink is made:
  only that subtest is skipped, the other cases of the loop still run.

Each skip has the same reason, SKIP_REASON. Product code never changes for this.

make_fifo(test, path) (moved here from tests/test_slice_guard.py): a non-regular file that a
naive open+read waits on forever. POSIX: a FIFO with no writer. Windows has no FIFOs in the file
system: a symlink to a named pipe whose server instances never write, so there it needs
symlinks (require_symlinks) and code that lstat()s the path sees a symlink, not a FIFO; only
code that follows the link (os.stat, open) meets the pipe (S_IFIFO)."""
import functools
import os
import shutil
import tempfile
import uuid

SKIP_REASON = "cannot create symlinks (unprivileged Windows account without Developer Mode; D-010)"


@functools.lru_cache(maxsize=None)
def can_symlink():
    probe = tempfile.mkdtemp(prefix="symlink-probe-")
    try:
        target = os.path.join(probe, "target")
        open(target, "wb").close()
        os.symlink(target, os.path.join(probe, "link"))
        return True
    except (OSError, NotImplementedError, AttributeError):
        return False
    finally:
        shutil.rmtree(probe)


def require_symlinks(test):
    if not can_symlink():
        test.skipTest(SKIP_REASON)


def needs_symlinks(obj):
    if isinstance(obj, type):
        original = obj.setUp

        @functools.wraps(original)
        def setUp(self, *args, **kwargs):
            require_symlinks(self)
            return original(self, *args, **kwargs)
        obj.setUp = setUp
        return obj

    @functools.wraps(obj)
    def guarded(self, *args, **kwargs):
        require_symlinks(self)
        return obj(self, *args, **kwargs)
    return guarded


def make_fifo(test, path):
    """POSIX: os.mkfifo. Windows: a symlink to a named pipe whose server instances are never
    connected and never write (each open takes one instance; there are enough for every open the
    code under test and the precondition check make), closed by cleanups."""
    if os.name != "nt":
        os.mkfifo(path)
        return
    require_symlinks(test)
    import _winapi  # stdlib (Windows only); multiprocessing uses the same call
    name = f"\\\\.\\pipe\\waypoint-test-{os.getpid()}-{uuid.uuid4().hex}"
    pipe_access_duplex, byte_wait_mode, unlimited = 0x3, 0x0, 255
    for _ in range(32):
        handle = _winapi.CreateNamedPipe(name, pipe_access_duplex, byte_wait_mode, unlimited, 4096, 4096, 0,
                                         _winapi.NULL)
        test.addCleanup(_winapi.CloseHandle, handle)
    os.symlink(name, path)
