#!/usr/bin/env python3
"""Addon-checks writer CLI (KGD-C8): a thin wrapper over waypoint.addon_checks.cli.

    python3 scripts/addon_checks.py --generated-at ISO_UTC [--catalog PATH] [--toc-scan PATH]
                                    [--collection PATH] [--out FILE]

One addon-checks v1 document on stdout, or written to --out (exit 0); or nothing on stdout, the
reason on stderr and --out untouched (exit 2). See docs/addon-checks.md. Writes no __pycache__
(set below, before waypoint is imported).
"""
import os
import sys

sys.dont_write_bytecode = True  # before importing waypoint: a run does not write __pycache__
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from waypoint.addon_checks import cli  # noqa: E402

if __name__ == "__main__":
    sys.exit(cli())
