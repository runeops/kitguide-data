#!/bin/sh
# Regenerate tests/fixtures/daily_snapshot/prev_snapshots/expected-full-2026-11-23.json (run from the worktree root).
# 2026-11-21.json and 2026-11-22.json are v4 history since daily snapshot v5 (KGD-aca-standing-favor): they were
# written by the v4 build (2a2e06b, the commands below with that checkout) and are never regenerated as v5.
#   T=$(mktemp -d); cp -r $F/day_before/SavedVariables $T/; touch -d @1795330800 $T/SavedVariables/*.lua
#   python3 -m waypoint.daily_snapshot --date 2026-11-21 --input $T --history $H --stdout > $P/2026-11-21.json
#   E=$(mktemp -d); mkdir $E/SavedVariables; H1=$(mktemp -d); cp $P/2026-11-21.json $H1/
#   python3 -m waypoint.daily_snapshot --date 2026-11-22 --input $E --history $H1 --stdout > $P/2026-11-22.json
set -e
F=tests/fixtures/daily_snapshot; P=$F/prev_snapshots
T=$(mktemp -d); cp -r $F/full/SavedVariables $T/; touch -d @1795424940 $T/SavedVariables/*.lua
H2=$(mktemp -d); cp $P/2026-11-21.json $P/2026-11-22.json $H2/
python3 -m waypoint.daily_snapshot --date 2026-11-23 --input $T --history $H2 --stdout > $P/expected-full-2026-11-23.json
