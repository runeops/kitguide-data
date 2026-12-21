"""day_diff, leather_prices and scripts/write_snapshots.py reach paths only through waypoint.guarded_fs.

A credential, token or config path is refused before it is opened or listed: day_diff raises
CredentialPathDenied, and the leather_prices and write_snapshots CLIs exit 2 with one stderr line that
carries neither the path nor its folder. Synthetic temp folders only; no real database is touched."""
import contextlib
import io
import os
import runpy
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from waypoint import day_diff, guarded_fs, leather_prices  # noqa: E402

SCRIPT = os.path.join(ROOT, "scripts", "write_snapshots.py")


class GuardedSmallModules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def assertNoLeak(self, text, path):
        self.assertNotIn(path, text)
        self.assertNotIn(self.tmp, text)

    def test_day_diff_load_refuses_a_credential_path(self):
        path = os.path.join(self.tmp, "auth.json")
        with self.assertRaises(guarded_fs.CredentialPathDenied) as cm:
            day_diff._load(path)
        self.assertNoLeak(str(cm.exception), path)

    def test_day_diff_find_previous_refuses_a_denied_folder(self):
        folder = os.path.join(self.tmp, ".codex")
        os.makedirs(folder)
        with self.assertRaises(guarded_fs.CredentialPathDenied) as cm:
            day_diff.find_previous(folder, "2026-11-24")
        self.assertNoLeak(str(cm.exception), folder)

    def test_leather_prices_refuses_a_credential_snapshot_and_exits_2(self):
        path = os.path.join(self.tmp, "auth.json")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = leather_prices.main(["--snapshot", path])
        self.assertEqual(code, 2)
        self.assertIn("leather_prices: FAILED", err.getvalue())
        self.assertIn("CREDENTIAL_PATH_DENIED", err.getvalue())
        self.assertNoLeak(err.getvalue(), path)

    def test_write_snapshots_refuses_a_credential_db_and_exits_2(self):
        folder = os.path.join(self.tmp, ".codex")
        os.makedirs(folder)
        path = os.path.join(folder, "waypoint.db")
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"WAYPOINT_DB": path}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                runpy.run_path(SCRIPT, run_name="__main__")
        self.assertEqual(cm.exception.code, 2)
        self.assertEqual(len(err.getvalue().splitlines()), 1, err.getvalue())
        self.assertIn("CREDENTIAL_PATH_DENIED", err.getvalue())
        self.assertNoLeak(err.getvalue(), path)
        self.assertEqual(os.listdir(folder), [])

    def test_write_snapshots_refuses_a_db_named_auth_json_with_one_stderr_line(self):
        path = os.path.join(self.tmp, "auth.json")
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"WAYPOINT_DB": path}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                runpy.run_path(SCRIPT, run_name="__main__")
        self.assertEqual(cm.exception.code, 2)
        self.assertEqual(len(err.getvalue().splitlines()), 1, err.getvalue())
        self.assertTrue(err.getvalue().startswith("write_snapshots: refusing WAYPOINT_DB: CREDENTIAL_PATH_DENIED"))
        self.assertNoLeak(err.getvalue(), path)
        self.assertEqual(os.listdir(self.tmp), [])


if __name__ == "__main__":
    unittest.main()
