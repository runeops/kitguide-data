Tracker: https://github.com/runeops/PRIVATE-Addonwell/issues/2

# T-001 Finish PRIVATE-Addonwell PR #1 (owner: Smith) — opened 2026-11-23 10:28 CT
PR: https://github.com/runeops/PRIVATE-Addonwell/pull/1 (branch cursor/waypoint-file-exchange-73ac)
Status: cloud agent bc-2f0c2cc6 is still working on these fixes (not reported as of 10:28). Do NOT launch a duplicate agent; wait for it, then verify. Only if it fails or stalls, follow up on the same branch.
Spec of required fixes: /workspace/waypoint/research/addonwell-pr1-review.md

## Acceptance criteria
1. Import accepts a feature-plan-proposals.json with null `based_on_plan_revision` and null `expect_before`.
2. Evidence `url` optional for kinds `files` and `savedvariables`; still required for web kinds.
3. `clean_after()` preserves `after.protected` and `after.hidden`.
4. Dotted ids up to 80 chars accepted; feature-owner-map has a size cap; `collection_digest` documented.
5. On launch Addonwell scans %USERPROFILE%\Downloads\Waypoint, shows "New Waypoint proposals" banner (Review / Dismiss), tracks seen files by sha256, never edits or deletes them; manual Import still works.
6. The 28-proposal seed batch (/workspace/waypoint/exchange/outbox/2026-11-23/) imports cleanly end to end.

## Tests to add
- Python unittest: seed batch fixture imports with 0 rejections; null-field and evidence-kind cases; clean_after round-trip keeps protected/hidden.
- Frontend unit test: banner appears for unseen hash, not for seen/dismissed; no file write in Downloads\Waypoint.
- Windows CI green.

## Out of scope
Any WoW folder writes, addon install changes, merging (the owner only).
## Done =
CI green + criteria checked in PR body → hand to Sentinel → log in worklog.
