Tracker: https://github.com/runeops/waypoint/issues/4

# T-004 Add Rugged Leather and Cured Rugged Hide to the daily us-111 price fetch (owner: Ledger) — opened 2026-11-23 14:10 CT

Goal: the daily us-111 price fetch includes Rugged Leather (item 8170) and Cured Rugged Hide (item 15407), appends those prices to `waypoint.ah_prices`, and the daily report can show the us-111 price next to `Rugged Leather banked: N / 600` (and the Cured Rugged Hide price in the same block, for the 270–300 re-price reminder).

Item 15407 was looked up and verified live at 2026-11-23 2:08 PM CT with the Forever AH connector: `search_items` "Cured Rugged Hide" returned item_id 15407 (Trade Goods / Leather, COMMON, item level 50); `get_item_price` on house `us-111` returned that same id and name, listed. Item 8170 Rugged Leather was confirmed the same way. Do not substitute another hide or leather id.

Branch: `ledger/t-004-ah-leather-prices` from current main. Worktree under `/workspace/waypoint-wt/` (not the shared main checkout).

## Scope
1. Extend `python3 -m waypoint.ah_prices` so the fetched id list is the current writ ids union 8170 and 15407 (a checked-in config or `config/tracked_items.json` plus a fixed hide id is fine; writ ids stay). The cache file (`cache/ah/us-111-latest.json`, schema `contract/v1/ah-prices.schema.json`) includes both items when they have listings; an item with no listing is absent, never priced as 0.
2. After a successful us-111 fetch, append one `ah_prices` row per priced item in that run (writ ids plus 8170 and 15407; min_buyout, market_value, quantity, scanned_at from the house `as_of`, source `forever-ah`). House on every new row must be `us-111`. The table today holds only `us-110` and `us-all` rows (96 rows, fetched 2026-11-23 1:25–2:25 AM CT, including a stale 8170 on those houses). Leave those historical rows in place (append-only). Never insert `us-110` or `us-all`. A fetch or load of a non-us-111 file still fails loudly (existing `PricesError` behavior).
3. A deterministic helper, given the day's v3 snapshot and the us-111 prices file (or the new `ah_prices` rows), formats the report line so it can print the banked count and the us-111 min buyout together, e.g. `Rugged Leather banked: N / 600` plus the price, and the Cured Rugged Hide us-111 price in the same block. Unknown banked count stays unknown, never 0; a missing listing is "no listing", not 0c. If exposing this in `snapshots/<date>.json` itself requires new fields, bump the daily-snapshot schema (v4) and follow the T-003 baseline-rejection / deploy pattern. Prefer reading the existing prices cache + snapshot counts so a schema bump is not required.
4. Credit Forever AH and Blizzard's Battle.net API, as the current fetch does.

## Out of scope
Changing the routine prompt wording (Waypoint does that after merge, once the data and helper exist). Buying, shopping lists, or pricing the rest of the Wowhead 225–300 route. Rewriting or deleting existing `ah_prices` rows. Fetching any house other than us-111. Companion UI.

## Acceptance criteria
- Test first; deterministic scripts; no live network in unit tests (fake opener / fixtures, as `tests/test_ah_writs.py` already does for `ah_prices.fetch`).
- Tests: fetch id list includes 8170 and 15407; cache JSON is us-111 and contains both when listed; missing listing omitted; wrong-house file (`us-110` fixture) is rejected and writes no DB rows; append to a temp DB writes `house='us-111'` only and does not update or delete prior `us-110`/`us-all` rows; helper renders known count + price, unknown count, and no listing.
- Full suite passes in `/workspace/venvs/waypoint-test` and on system python3; PC subset on Python 3.12 still unaffected (the PC bundle does not ship `ah_prices`).
- Worklog line with the result.

## Data and safety rules
Read-only on the owner's PC (this ticket does not touch it). Never open credential/config files (`auth.json`, `Config.wtf`, `config-cache.wtf`, `.codex`, `cap_sid`, `.sandbox-secrets`). Never print, log, or write `BLIZZARD_CLIENT_ID` or `BLIZZARD_CLIENT_SECRET` (this fetch does not use them). `waypoint.db` is append-only: no UPDATE/DELETE of `ah_prices` history. New price rows are us-111 only (US Normal Alliance); us-110 is PvP Alliance and is never used. No secrets or `waypoint.db` to any CLI or model. No gameplay automation. Forever rulesets, not realms. Synthetic fixtures only (no real player names, GUIDs, or machine identifiers).

## Review
Sentinel cross-model review (Fable + Astra) of the PR. Waypoint then sends the owner a card: merge / changes / drop. Only the owner merges. No force-push or history rewrite. Ledger leaves pushing the branch to Waypoint unless the owner has approved a push.
