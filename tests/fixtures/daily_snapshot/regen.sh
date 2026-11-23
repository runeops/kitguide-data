#!/bin/sh
# Regenerate every daily_snapshot expected output (run from the worktree root).
set -e
F=tests/fixtures/daily_snapshot; H=$(mktemp -d)
regen(){ T=$(mktemp -d); cp -r $F/$1/SavedVariables $T/; touch -d @1795424940 $T/SavedVariables/*.lua; echo $T; }
for f in full polestar_only gear_real_shape; do
  python3 -m waypoint.daily_snapshot --date 2026-11-23 --input $(regen $f) --history $H --stdout > $F/$f/expected.json
done
python3 -m waypoint.daily_snapshot --date 2026-11-23 --input $(regen full) --history $H \
  --prices $F/prices/us-111-2026-11-23.json --stdout > $F/prices/expected-full-us111.json
sh $F/prev_snapshots/regen.sh
