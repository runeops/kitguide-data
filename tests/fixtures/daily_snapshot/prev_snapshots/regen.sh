#!/bin/sh
# Regenerate tests/fixtures/daily_snapshot/prev_snapshots/ (run from the worktree root).
set -e
F=tests/fixtures/daily_snapshot; P=$F/prev_snapshots; H=$(mktemp -d)
T=$(mktemp -d); cp -r $F/day_before/SavedVariables $T/; touch -d @1795330800 $T/SavedVariables/*.lua
python3 -m waypoint.daily_snapshot --date 2026-11-21 --input $T --history $H --stdout > $P/2026-11-21.json
E=$(mktemp -d); mkdir $E/SavedVariables
H1=$(mktemp -d); cp $P/2026-11-21.json $H1/
python3 -m waypoint.daily_snapshot --date 2026-11-22 --input $E --history $H1 --stdout > $P/2026-11-22.json
T=$(mktemp -d); cp -r $F/full/SavedVariables $T/; touch -d @1795424940 $T/SavedVariables/*.lua
H2=$(mktemp -d); cp $P/2026-11-21.json $P/2026-11-22.json $H2/
python3 -m waypoint.daily_snapshot --date 2026-11-23 --input $T --history $H2 --stdout > $P/expected-full-2026-11-23.json
