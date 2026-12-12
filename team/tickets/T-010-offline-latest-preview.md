# T-010 Offline `latest.json` static HTML preview trial (owner: Smith) — opened 2026-11-27

Goal: the owner opens a manually transferred companion `latest.json` (schema v2) on his Windows PC in a single self-contained HTML file, with zero network access, and says whether the view is useful. This is the "Manual `latest.json` trial" row in `docs/roadmap.md`. It comes before any desktop shell (open decision 1). The data layer stays `scripts/export_companion.py`; this ticket only reads its output.

Branch: `smith/t-010-offline-latest-preview` from then-current main. Worktree under `/workspace/waypoint-wt/` (not the shared main checkout).

## Scope
1. `companion/preview.html`: one static file, no build step, no dependencies. The owner double-clicks it, then opens `latest.json` with a file picker or drag-and-drop. A "Load sample" button renders embedded synthetic data so the layout can be judged before a real file is copied over.
2. Strict zero-network Content-Security-Policy meta tag (`default-src 'none'`; inline style and script only; no images, fonts, or connections). No CDN fonts, scripts, stylesheets, or images. Addonwell dark-gold palette, system fonts only.
3. Validation: `schema_version` must be 2 and the required v2 top-level keys must be present with the right types. Invalid JSON, a wrong version (1, 99, missing), or a missing key shows a clear error banner, never a blank page or a crash.
4. Staleness: data age = now minus the newest `taken_at` in `latest_snapshots` and `trends` (the export has no clock timestamp by design). A naive `YYYY-MM-DD HH:MM:SS` (or `T` separator, no zone) is read as local time on the PC, since `scripts/blizzard_pull.py` writes CT wall-clock time without a zone; ISO-8601 with `Z` or an offset keeps its exact zone. No valid `taken_at` means `Data age: unknown`. Fresh / aging / stale badge.
5. Layout, top to bottom: header with data age; **Top 3 priorities** derived only from the file (stale data, open weekly items in the newest reset week, a profession at its rank cap, a character close to 60 by level pace, a profession near its cap), or a calm "No urgent priorities in this snapshot"; compact per-character rows for the owner's characters (class/level, ilvl, gold, weeklies, professions, pace to 60, Onyxia attunement, Legacy count); collapsible weekly/watched items and guildmate synergy sections.
6. A pure JS API (`window.WaypointPreview`) so tests can drive parsing, validation, the view model, and DOM rendering in Node and headless Chrome with a fixed "now".
7. Short `companion/README.md` section on opening the preview offline.

## Out of scope
The Tauri / TypeScript / Python desktop shell or an Addonwell module (open decision 1, after the trial). Any change to the export or schema v2. Writing anything anywhere: no saving, no downloads, no local storage, no WoW folder access. Fetching or refreshing data. Install actions. Sending anything to a model. Getting the file onto the PC (the owner copies it himself).

## Acceptance criteria
- Test first; deterministic; synthetic fixtures only (fake names like "Testa Ember", "Testg Guildmate"; GUIDs `Player-0000-...` only; no account folder ids or PC identifiers).
- Fixtures: a rich v2 file that validates against `companion/schema/v2.json` (several the owner characters, multi-point trends, weekly items, an unverified attunement step, guildmate synergy), plus sparse, invalid JSON, wrong version, missing `taken_at`, and null-field cases.
- Static checks: the CSP tag is present; no `http://`, `https://`, or protocol-relative URLs; no `fetch`, `XMLHttpRequest`, `WebSocket`, `EventSource`, `sendBeacon`; no storage, download, or `innerHTML`-style HTML injection.
- Node tests cover staleness, priorities (capped at 3, deterministic), row formatting, null fields shown as `—` / `unknown`, unverified attunement shown as unknown, rejection of bad input, and XSS (a name like `<img src=x onerror=alert(1)>` renders as text).
- When `google-chrome` is present, a headless `file://` render with DNS mapped to nowhere shows no page errors, no CSP violations, and no non-`file:` requests in the net log.
- Full suite passes in `/workspace/venvs/waypoint-test` and on system python3.

## Data and safety rules
Read-only. The page reads only the file the owner picks, in memory, and never writes. Never open credential/config files or `waypoint.db`. Missing data is shown as unknown (`—`), never as 0; "no weekly rows" is not "0 lockouts". Guildmate fields are only what v2 carries (no gear, gold, achievements, Legacy, statistics, or quest lists); the page never adds any. No secrets, `waypoint.db`, or `latest.json` to any CLI or model. No gameplay automation. Only the owner installs or removes addons, through Addonwell.

## Review
Sentinel cross-model review (Fable + Astra) of the PR, when one exists. Waypoint then sends the owner a card: merge / changes / drop, plus the trial question "is this view useful?". Only the owner merges. No force-push or history rewrite. Smith leaves pushing the branch to Waypoint unless the owner has approved a push.
