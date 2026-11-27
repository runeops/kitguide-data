#!/bin/sh
# Regenerate the synthetic daily-snapshot (v3) and addon-integrations (v1) fixtures from
# other synthetic fixtures (run from the worktree root). Hermetic: synthetic roster and
# tracked items only; temp dirs are removed on exit. No real SavedVariables.
set -e
F=tests/fixtures/source_health; R=$F/tracked_characters.json; I=$F/tracked_items.json
H=$(mktemp -d); E=$(mktemp -d); T=$(mktemp -d); A=$(mktemp -d)
trap 'rm -rf "$H" "$E" "$T" "$A"' EXIT
mkdir -p $E/SavedVariables
for d in 2026-11-23 2026-11-24 2026-11-25 2026-11-26; do
  python3 -m waypoint.daily_snapshot --date $d --input $E --history $H --tracked-characters $R --tracked-items $I --stdout > $F/daily/$d.json
done
cp -r tests/fixtures/daily_snapshot/full/SavedVariables $T/; touch -d @1795424940 $T/SavedVariables/*.lua
python3 -m waypoint.daily_snapshot --date 2026-11-27 --input $T --history $H --tracked-characters $R --tracked-items $I --stdout > $F/daily/2026-11-27.json
cp -r tests/fixtures/addon_integrations/SavedVariables tests/fixtures/addon_integrations/91 $A/
find $A -name '*.lua' -exec touch -d @1795424940 {} +
python3 -m waypoint.addon_integrations --date 2026-11-27 --input $A \
  --tracked-characters $R --stdout > $F/addons-2026-11-27.json
