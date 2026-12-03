#!/usr/bin/env python3
"""Addon TOC reader CLI (KGD-C7a1): a thin wrapper over waypoint.toc_reader.

    python3 scripts/toc_reader.py {file PATH.toc | addon FOLDER | scan ADDONS_DIR} [--json]

JSON on stdout (exit 0) or nothing on stdout and the reason on stderr (exit 2). See
docs/toc-reader.md.
"""
import os
import sys

sys.dont_write_bytecode = True  # before importing waypoint: a run does not write __pycache__
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from waypoint.toc_reader import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
