# Profession cooldown timers (Transmute: Arcanite, Salt Shaker)

`scripts/cooldown_timers.py` prints a short plain-text block for the daily report's Cooldowns line.
Box-only, read-only, stdout only: it writes no file and is not in the PC bundle.

    python3 scripts/cooldown_timers.py [--snapshots-dir snapshots] [--now 2026-12-10T15:39:00Z] [--days 7]

`--now` is a UTC stamp (default: the current time). `--days` is how far back to look (default 7).

## Source and data age
- The newest `snapshots/<YYYY-MM-DD>.json` (date from the file name, daily snapshot v5 or v6) within `--days`
  of the CT date of `--now` whose characters list is non-empty. An offline day (characters `[]`) is skipped.
- Ready times come from `characters[].cooldowns`, as Mastercraft saved them (`ready_at` epoch, 0 = ready at
  the save). No duration is ever used to compute a time.
- Mastercraft writes on logout or /reload, so a use after the last save is not in the data. The header names
  the save time and the snapshot date, and adds `older than today; stale if used since` when the snapshot is
  from before today (CT).

## Line forms (all times America/Chicago)
- `ready Thu Dec 10, 11:02 PM CT`: still on cooldown.
- `ready since <time> CT (as of the <save time> save)`: the saved ready time has passed.
- `ready as of the <save time> save`: saved as ready (`ready_at` 0). No save time: `save time unknown`.
- `(shares a timer with Transmute: Fire to Earth)`: other group 310 transmutes on the same timer.
- `unknown (<reason>)`: no data, an unsupported snapshot version, `cooldowns` null (the snapshot's
  `missing.cooldowns` reason), `not saved by Mastercraft`, `unreadable`, or `saved more than once`.
  Unknown is never shown as ready.

Bad `--now`, or an unreadable or invalid snapshot file, exits 2 with one fixed stderr line (no path, no name).

## Saved durations (labels only, never used to compute a time)
- Transmute: Arcanite (spell 17187): 47 h (169200 s).
- Salt Shaker (item 15846): 71 h (255600 s) in the saved data. The 3 days (72 h) figure was an unconfirmed
  assumption.
