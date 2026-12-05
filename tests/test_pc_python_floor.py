"""KGD-pc-python-floor: the PC zip's __main__.py refuses Python older than 3.11 (guarded_fs and
the readers it ships are written for 3.11+). The check is the startup lines of MAIN in
scripts/build_pc_bundle.py, run as-is against a fake sys; no real 3.10 interpreter is started.
The repo's dist-pc/ is only read."""
import importlib.util, io, os, sys, types, unittest, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("bpb_floor", os.path.join(ROOT, "scripts", "build_pc_bundle.py"))
bpb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bpb)


def startup_lines(main):
    """MAIN's lines before the first entry-point dispatch: the docstring, `import sys` and the
    version check. Nothing after them runs, so no bundled module is imported."""
    lines = main.splitlines(keepends=True)
    cut = next(i for i, line in enumerate(lines) if line.startswith("if '--addons'"))
    return "".join(lines[:cut])


def run_check(version_info):
    """Exec MAIN's startup lines with `import sys` bound to a fake whose version_info is given
    (exit is the real sys.exit, so a refusal raises SystemExit)."""
    fake = types.SimpleNamespace(version_info=version_info, exit=sys.exit, argv=["waypoint-pc"])

    def fake_import(name, *args, **kwargs):
        if name != "sys":
            raise AssertionError(f"the version check imported {name}")
        return fake

    code = compile(startup_lines(bpb.MAIN), "__main__.py", "exec")
    exec(code, {"__builtins__": {"__import__": fake_import}, "__name__": "__main__"})


class PythonFloorTest(unittest.TestCase):
    def test_startup_lines_hold_the_version_check(self):
        snippet = startup_lines(bpb.MAIN)
        self.assertIn("sys.version_info", snippet)
        self.assertIn("sys.exit(", snippet)

    def test_python_3_10_is_refused_with_a_3_11_message(self):
        for v in ((3, 10, 0), (3, 10, 12), (3, 9, 18)):
            with self.subTest(version=v):
                with self.assertRaises(SystemExit) as cm:
                    run_check(v)
                msg = str(cm.exception.code)
                self.assertIn("3.11+", msg)
                self.assertNotIn("3.10+", msg)

    def test_python_3_11_and_3_12_are_accepted(self):
        for v in ((3, 11, 0), (3, 12, 0), (3, 12, 10)):
            with self.subTest(version=v):
                run_check(v)  # no SystemExit

    def test_built_zip_main_carries_the_3_11_check(self):
        with zipfile.ZipFile(os.path.join(ROOT, "dist-pc", "waypoint-pc.zip")) as zf:
            shipped = zf.read("__main__.py")
        self.assertEqual(shipped, bpb.MAIN.encode("utf-8"))
        with zipfile.ZipFile(io.BytesIO(bpb.build_bytes())) as zf:
            self.assertEqual(zf.read("__main__.py"), shipped)
        self.assertIn(b"if sys.version_info < (3, 11):", shipped)
        self.assertIn(b"waypoint-pc needs Python 3.11+ (built for 3.12)", shipped)
        self.assertNotIn(b"3.10", shipped)


if __name__ == "__main__":
    unittest.main()
