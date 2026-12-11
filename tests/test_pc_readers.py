"""KGD-rails-pc-readers (R3a): the four PC-bundle library readers (lua_sv, tracked_items, ah_writs,
schema_check) read only through waypoint.guarded_fs, so a path that names or resolves into a
credential/token/config location is refused before it is opened, statted or read.

- Readers: each entry point, given <tmp>/.codex/x.json, a denied name in <tmp> (Config.wtf; lua_sv:
  Token.lua, as its FORBIDDEN_NAMES pre-check, unchanged, meets Config.wtf first) or a link in <tmp>
  into <tmp>/.codex/ (skipped where symlinks cannot be made, tests/_symlinks.py), raises the module's
  error that is also a CredentialPathDenied, with the refusal text only (no part of the path beyond
  the denied name the rule states), and the real open/getsize/isfile/get_data is never called.
- Bundled branch: a zip built from the current sources into <tmp> (scripts/build_pc_bundle.py
  build_bytes) is imported in a child Python. From a clean place it returns the same data as the
  repo files; as <tmp>/.../token.zip, or a link to a zip in <tmp>/.codex/, each bundled read is
  refused and pkgutil.get_data is never called.
- CLI: daily_snapshot.pc_main (not edited) exits 2 with one stderr line, without the path, when
  SavedVariables/Mastercraft.lua links into a denied folder.
Synthetic temp paths only ($TMPDIR); no real PC data, SavedVariables or secrets. Stdlib only."""
import contextlib, importlib.util, io, json, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from waypoint import ah_writs, daily_snapshot, lua_sv, path_deny, schema_check, tracked_items  # noqa: E402
from waypoint import guarded_fs as gfs  # noqa: E402
from _symlinks import require_symlinks  # noqa: E402  (D-010: skip only where symlinks cannot be made)

# (label, reader, module error, a denied file name in <tmp>)
READERS = (
    ("lua_sv.parse_file", lua_sv.parse_file, lua_sv.SavedVariablesError, "Token.lua"),
    ("lua_sv.read_capped", lua_sv.read_capped, lua_sv.SavedVariablesError, "Token.lua"),
    ("tracked_items.load", tracked_items.load, tracked_items.TrackedConfigError, "Config.wtf"),
    ("tracked_items.load_characters", tracked_items.load_characters, tracked_items.TrackedConfigError, "Config.wtf"),
    ("ah_writs.load_writs", ah_writs.load_writs, ah_writs.WritsDataError, "Config.wtf"),
    ("schema_check.load_schema", schema_check.load_schema, schema_check.SchemaError, "Config.wtf"),
)
# The real calls a reader would make on the path; none may run for a refused one.
REAL_CALLS = ("builtins.open", "os.path.getsize", "os.path.isfile", "pkgutil.get_data")


def _parts(path):
    """Every component of path and of its resolved full path, except the denied names a rule states."""
    return {p for q in (path, os.path.realpath(path)) for p in path_deny.components(q)
            if p.casefold() not in path_deny.DENY_NAMES}


class RefusalChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        os.mkdir(os.path.join(self.tmp, ".codex"))

    def write(self, *parts, data=b"{}"):
        path = os.path.join(self.tmp, *parts)
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def link(self, name, target):
        require_symlinks(self)
        path = os.path.join(self.tmp, name)
        os.symlink(target, path)
        return path

    def assert_refusal(self, exc, error, path, text):
        self.assertIsInstance(exc, error)
        self.assertIsInstance(exc, gfs.CredentialPathDenied)
        self.assertEqual(str(exc), gfs.refusal(exc))  # what, rule and resolved only: never the path
        self.assertIn("CREDENTIAL_PATH_DENIED", text)
        self.assertIsNone(exc.__cause__)
        for part in _parts(path):
            self.assertNotIn(part, text)


class ReadersRefuse(RefusalChecks):
    def cases(self, label, denied_name):
        yield "listed folder", lambda: self.write(".codex", "x.json")
        yield "denied name", lambda: self.write(denied_name)
        yield "link into .codex", lambda: self.link(f"{label}.json", self.write(".codex", "x.json"))

    def test_each_reader_refuses_before_the_real_call(self):
        for label, reader, error, denied_name in READERS:
            for case, make in self.cases(label, denied_name):
                with self.subTest(reader=label, case=case):
                    path = make()
                    with contextlib.ExitStack() as stack:
                        mocks = [stack.enter_context(mock.patch(name, side_effect=AssertionError(f"{name} reached")))
                                 for name in REAL_CALLS]
                        with self.assertRaises(error) as ctx:
                            reader(path)
                    for name, m in zip(REAL_CALLS, mocks):
                        self.assertFalse(m.called, name)
                    self.assert_refusal(ctx.exception, error, path, str(ctx.exception))


def _build_zip(dest):
    spec = importlib.util.spec_from_file_location("bpb_pc_readers", os.path.join(ROOT, "scripts", "build_pc_bundle.py"))
    bpb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bpb)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as fh:
        fh.write(bpb.build_bytes())
    return dest


# Run in a child Python with only the zip on the path: each bundled read, get_data counted.
PROBE = r"""
import json, pkgutil, sys
sys.path.insert(0, sys.argv[1])
calls, real = [], pkgutil.get_data
pkgutil.get_data = lambda *a: (calls.append(a), real(*a))[1]
from waypoint import ah_writs, schema_check, tracked_items
out = {}
for name, call in (("schema", lambda: schema_check.load_schema("v1/tracked-items.schema.json")),
                   ("items", tracked_items.load), ("characters", tracked_items.load_characters),
                   ("writs", ah_writs.load_writs)):
    try:
        out[name] = {"ok": call()}
    except Exception as exc:
        out[name] = {"mro": [c.__name__ for c in type(exc).__mro__], "text": str(exc), "unchained": exc.__cause__ is None}
out["get_data"] = len(calls)
print(json.dumps(out))
"""
ZIP_ERRORS = {"schema": "SchemaError", "items": "TrackedConfigError", "characters": "TrackedConfigError",
              "writs": "WritsDataError"}


class BundledBranch(RefusalChecks):
    def probe(self, zip_path):
        r = subprocess.run([sys.executable, "-I", "-B", "-c", PROBE, zip_path], capture_output=True, text=True,
                           cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_clean_zip_reads_the_same_data_as_the_repo(self):
        out = self.probe(_build_zip(os.path.join(self.tmp, "clean", "waypoint-pc.zip")))
        expected = {"schema": schema_check.load_schema("v1/tracked-items.schema.json"),
                    "items": tracked_items.load(),  # the committed roster: green with a local one present
                    "characters": tracked_items.load_characters(tracked_items.CHARACTERS_DEFAULT_PATH),
                    "writs": ah_writs.load_writs()}
        for name, value in expected.items():
            self.assertEqual(out[name], {"ok": json.loads(json.dumps(value))}, name)
        self.assertGreaterEqual(out["get_data"], len(expected))

    def test_zip_in_a_denied_place_is_refused_before_get_data(self):
        for case in ("token.zip", "link into .codex"):
            with self.subTest(case=case):
                if case == "token.zip":
                    zip_path = _build_zip(os.path.join(self.tmp, "outbox", "token.zip"))
                else:
                    target = _build_zip(os.path.join(self.tmp, ".codex", "w.zip"))
                    os.makedirs(os.path.join(self.tmp, "pcdir"), exist_ok=True)
                    zip_path = self.link(os.path.join("pcdir", "w.zip"), target)
                out = self.probe(zip_path)
                self.assertEqual(out.pop("get_data"), 0)
                for name, error in ZIP_ERRORS.items():
                    got = out[name]
                    self.assertIn(error, got.get("mro", []), (name, got))
                    self.assertIn("CredentialPathDenied", got["mro"], name)
                    self.assertTrue(got["text"].startswith("refusing "), got["text"])
                    self.assertIn("CREDENTIAL_PATH_DENIED", got["text"])
                    self.assertTrue(got["unchained"], name)
                    for part in _parts(os.path.join(zip_path, "waypoint")):
                        self.assertNotIn(part, got["text"], name)


class CliExits2(RefusalChecks):
    def test_daily_snapshot_pc_main_exits_2_without_the_path(self):
        """A refusal from lua_sv reaches daily_snapshot's existing handler: exit 2, one line, no path.
        (daily_snapshot's own raw reads are R3b; this checks only that the R3a refusal surfaces.)"""
        target = self.write(".codex", "Mastercraft.lua", data=b"MastercraftDB = {}\n")
        os.makedirs(os.path.join(self.tmp, "wow-input", "SavedVariables"))
        path = self.link(os.path.join("wow-input", "SavedVariables", "Mastercraft.lua"), target)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = daily_snapshot.pc_main(["--input", os.path.join(self.tmp, "wow-input"), "--date", "2026-11-23"])
        self.assertEqual(rc, 2, err.getvalue())
        self.assertEqual(out.getvalue(), "")
        lines = err.getvalue().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith("waypoint-pc: FAILED: refusing SavedVariables file: "
                                            "CREDENTIAL_PATH_DENIED"), lines[0])
        for part in _parts(path) - {"SavedVariables"}:  # the fixed WoW folder name is also the role ("what")
            self.assertNotIn(part, lines[0])


if __name__ == "__main__":
    unittest.main()
