# Waypoint dev team

GitHub Issues is now the tracker: [runeops/waypoint issues](https://github.com/runeops/waypoint/issues), and [runeops/PRIVATE-Addonwell issues](https://github.com/runeops/PRIVATE-Addonwell/issues) for Addonwell work. The markdown files in `tickets/` are kept as pointers to those issues; do not treat them as the live tracker.

Manager: Waypoint. Authority: the owner.
- Smith: builder, cloud-agent PRs
- Sentinel: reviewer, Fable + Astra single pass
- Ledger: deterministic data pipeline

## Workflow
1. Waypoint turns the owner's goal into a GitHub Issue: goal, acceptance criteria, test to add, out-of-scope, hard rules touched.
2. Ledger or Smith builds (test first, small PR).
3. Sentinel reviews once; verified findings only.
4. Waypoint sends the owner a card: merge / changes / drop. Only the owner merges.
5. Retro: model calls removed, time saved, what broke.

## Standing rules
Model policy: scripts first; Haiku/Luna for write-ups; Sonnet/Sol research; Opus/Sol code; Fable+Astra final review only; always pin model.
Stack: thin Tauri Rust host + TS UI + frozen Python engine (same as Addonwell).
Git: each bot works in its own worktree under `/workspace/waypoint-wt/<bot>`; `/workspace/waypoint` stays on main.
Hard rules: no gameplay automation; read-only on PC, never write WoW folder; no credentials/tokens/config; no secrets to CLIs; no merge/force-push without the owner.
