Tracker: https://github.com/runeops/waypoint/issues/6

# T-006 Poll Blizzard's Forever news feed for the 5 PM digest (owner: Ledger) — opened 2026-11-23 14:10 CT

Goal: a deterministic script polls Blizzard's Forever-filtered news API, appends new items to `news_seen`, and the 5 PM CT official news digest summarizes only those new rows, citing the official article, while keeping the Forever-only rule.

Endpoint (verified live 2026-11-23 2:08 PM CT): `https://news.blizzard.com/en-us/api/news/blizzard?feedCxpProductIds[]=world-of-warcraft-forever`. The feed returns `feed.contentItems[]` with `properties.title`, `properties.newsUrl` (canonical article, e.g. `https://news.blizzard.com/en-us/article/24315281/wow-forever-hotfixes-november-20-2026`), `properties.newsId`, `properties.summary`, `properties.lastUpdated` (UTC), and `properties.category`. Pagination: `feed.pagination.hasNextPage` was true (`limit` 24). The product filter is real, but "This Week in WoW" roundups still mix Midnight / retail with Forever, so the Forever-only rule is a content filter, not only the query string.

`news_seen` (`url`, `title`, `kind`, `published_at`, `content_hash`, `reported_at`; UNIQUE `(url, content_hash)`) is empty as of 2026-11-23 2:08 PM CT. The digest routine already says to append to this table and to summarize only what matters for the owner's play; this ticket makes that path a script.

Branch: `ledger/t-006-forever-news-feed` from current main. Worktree under `/workspace/waypoint-wt/` (not the shared main checkout).

## Scope
1. A deterministic poller, e.g. `python3 -m waypoint.news_feed` or `scripts/news_feed.py`, GETs the official API, page 1 only with one request per poll (the feed ignores offset/feedOffset; Waypoint live check 2026-11-23 2:16 PM CT), and appends rows for items that are not already in `news_seen` with the same `url` + `content_hash`. `url` is `properties.newsUrl` (the official article, never a mirror). `published_at` is the version's `lastUpdated`; the hash covers url, title, summary and `lastUpdated`, so a living page such as the Forever hotfixes article inserts a new row when its content changes, including a body-only edit that only bumps `lastUpdated`. An item's identity (for `is_update`) is its numeric `newsId`, falling back to the url; it is stored as the `content_hash` prefix (`news:<newsId>#<sha256>`), no schema change. (Ledger briefly dropped `lastUpdated` from the hash on its own call, not at Sentinel's request; reverted 2026-11-23 per Waypoint because hotfix posts grow in place.) `kind` distinguishes official Forever news (e.g. `official`) from any later community kind already reserved by the daily report.
2. Forever-only rule: drop or skip items that are not about World of Warcraft: Forever (retail, Classic Era, Midnight-only). A mixed weekly roundup may be stored only if it has Forever content, and the digest must cite the official Forever-relevant article, not a non-Forever sidebar. ForeverDB `/feed.xml` and other mirrors may be used only as an optional discovery aid; always store and cite `news.blizzard.com` (or `worldofwarcraft.blizzard.com`) official URLs.
3. A deterministic digest input, e.g. `--new-since` or "unreported rows": select `news_seen` rows whose `reported_at` is null (or not yet set for this digest), in publish order. After the digest is written, set `reported_at` on exactly those rows (this is the one allowed UPDATE, and only on `reported_at` from null to a timestamp; do not edit url/title/hash). If there are no new rows, the script exits 0 and prints nothing to summarize (matches "If nothing new, send nothing").
4. The 5 PM routine prompt stays Forever-only, ADHD-short, times in CT, official sources only. Prompt wording changes are Waypoint's after merge; this ticket ships the script and a short note of the command the routine should run.
5. Network in the live command only. Unit tests use a recorded, sanitized fixture of the API JSON (trimmed; no need for the full 50kb payload).

## Out of scope
Podcast / livestream transcripts (the current prompt still covers those; this ticket is the news API + `news_seen`). Community trend-scan items (`kind='community'`). Rewriting historical `news_seen` columns other than filling `reported_at`. Fetching or storing any auction house other than us-111 (this ticket should not write `ah_prices`). Companion UI.

## Acceptance criteria
- Test first; deterministic scripts; no live network in unit tests.
- Tests: fixture items append once; a second poll with the same payload inserts 0 rows; a living-page update (changed title, summary or `lastUpdated`) inserts a second row flagged `is_update`; a url change on the same `newsId` is an update, not a new item; an identical re-poll or a whitespace-only change inserts none; a clearly non-Forever item is not stored; unreported-row selection returns only new rows and, after a mark-reported helper, returns none; official `newsUrl` is the stored url; exactly one request with no offset param, even when `hasNextPage` is true.
- Full suite passes in `/workspace/venvs/waypoint-test` and on system python3.
- Worklog line with the result.

## Data and safety rules
Read-only on the owner's PC (this ticket does not touch it). Never open credential/config files (`auth.json`, `Config.wtf`, `config-cache.wtf`, `.codex`, `cap_sid`, `.sandbox-secrets`). Never print, log, or write `BLIZZARD_CLIENT_ID` or `BLIZZARD_CLIENT_SECRET` (this public news API does not use them; do not add them). `waypoint.db` is append-only except the documented `reported_at` null-to-timestamp update. No us-110 / us-all price rows (this ticket does not write prices; if it ever did, us-111 only). No secrets or `waypoint.db` to any CLI or model. No gameplay automation. Public official news only; do not sign in to Blizzard.

## Review
Sentinel cross-model review (Fable + Astra) of the PR. Waypoint then sends the owner a card: merge / changes / drop. Only the owner merges. No force-push or history rewrite. Ledger leaves pushing the branch to Waypoint unless the owner has approved a push.
