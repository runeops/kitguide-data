# Daily report Legacy line file (LED-47)

`python3 scripts/legacy_report.py [--db waypoint.db] [--reports-dir reports] [--now 2026-12-10T15:39:00Z] [--stdout]` (box-only)
writes `reports/legacy-<CT date of --now>.md`: `**Legacy** (paste into the daily report as is)`, then
`Legacy: X earned / 16 spendable (65 possible) (as of Dec 10 9:35 AM CT)`. Above 16 it adds `; N more count toward account rewards only`.
X scores the union of completed Legacy ids over the owner's characters (not guildmates), each from its newest blizzard-api row, once per challenge (waypoint/legacy_points.py).
65 is the allowlist's challenge count. The as-of time is the newest taken_at used, as stored CT text (never converted). The API can lag the game.
If an own character has no blizzard-api snapshot or an unknown newest row, the count is a floor: `Legacy: 13+ earned / 16 spendable (65 possible) (1 character unknown) (as of ...)`. No db, no known character, null on a newest row, or an unknown id gives `Legacy: ? earned / 16 spendable (65 possible) (as of unknown)`.
Same inputs give the same bytes (temp file, atomic replace); `--stdout` prints them and writes nothing. The db opens read-only.
Errors exit 2 with one fixed stderr line, no path. The routine does not paste this file yet (Lead).
