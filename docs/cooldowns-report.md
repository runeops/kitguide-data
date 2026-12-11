# Daily report Cooldowns section file (Transmute: Arcanite, Salt Shaker)

`scripts/cooldowns_report.py` writes the daily report's Cooldowns section as its own file,
`reports/cooldowns-<CT date>.md`, so the ready times reach the report without a model step. Box-only: it is not in the PC bundle.

    python3 scripts/cooldowns_report.py [--snapshots-dir snapshots] [--reports-dir reports]
                                        [--now 2026-12-10T15:39:00Z] [--days 7] [--stdout]

- The text comes from `block()` in the landed `scripts/cooldown_timers.py`, which is read and run from that exact
  file (a cached module or another file of the same name is never used) and left unchanged (see docs/cooldown-timers.md for the
  source, the line forms and the data age). All times are America/Chicago.
- The first line is `**Cooldowns** (paste into the daily report as is)`, followed by the block as is.
- Every line naming Salt Shaker ends with `(71 h saved cooldown, not confirmed)` (Lead, 00:01 CT Dec 11):
  the 71 h duration is the saved one and the game has not confirmed it yet.
- This is a text rule (Lead, 01:20 CT Dec 11): on a line containing "Salt Shaker" every copy of the suffix is
  removed, repeated until none is left, then it is appended once, so it appears exactly once, at the end. An
  Arcanite line is labelled only if its text names Salt Shaker; every other line is block()'s line byte for byte.
- The header keeps the save time, the snapshot date and `older than today; stale if used since`. Missing
  data stays `unknown (<reason>)` and is never shown as ready.

## Output
- Default: writes `<reports-dir>/cooldowns-<CT date of --now>.md`, where `--reports-dir` defaults to
  `reports/` (gitignored, box-local) and is created if missing. The file goes through a temp file in the same
  folder and an atomic replace. On success nothing is printed.
- A rerun with the same inputs writes the same bytes to the same file. LF line ends, UTF-8, final newline.
- `--stdout` prints the same bytes and writes no file.
- `reports/daily-*.md` is never read or written. To get the section into the delivered report, the daily
  routine still has to paste this file in; that routine change is Lead's call.

Bad `--now` or `--days` (a whole number, 0 to 99999), a missing or unknown argument, an unlistable snapshots folder, an unreadable or invalid snapshot, or a failed
write all exit 2 with one fixed stderr line (no path, no name).
