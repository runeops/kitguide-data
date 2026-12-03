#!/usr/bin/env python3
"""Addon TOC reader CLI (KGD-C7a1, C7a2): a thin wrapper over waypoint.toc_reader.cli.

    python3 scripts/toc_reader.py {file PATH.toc | addon FOLDER | scan ADDONS_DIR} [--json]

JSON on stdout (exit 0) or nothing on stdout and the reason on stderr (exit 2). See
docs/toc-reader.md. Writes nothing to the file system, not even __pycache__ (set below, before
waypoint is imported, so `-B` is not needed; tested from a fresh copy of the checkout).
"""
import os
import sys

sys.dont_write_bytecode = True  # before importing waypoint: a run does not write __pycache__
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from waypoint.toc_reader import cli  # noqa: E402

if __name__ == "__main__":
    sys.exit(cli())
