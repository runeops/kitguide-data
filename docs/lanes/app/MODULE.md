# App MODULE.md (planning copy; additive only)

> Additive only (D-021). Read `docs/KITGUIDE.md` first; it wins every conflict. If anything here conflicts, stop and report; do not pick. Builds on `module-app.stub.md`; the stub's UI-library list is not repeated. Lives in `runeops/kitguide-data` at `docs/lanes/app/` until the App lane moves it into `runeops/kitguide-app` (G0 start gate waived for App, D-020; KITGUIDE §5). Tracks KITGUIDE v0.9 (kitguide-data d0d471d, checked 2026-12-26; D-015 amended 2026-12-03 and 2026-12-04; App rename/G0 start gate waived 2026-12-02).

## 1. Owns
Windows app: manager, updater, Today, News UI, Guild tab UI, installer, Gate and logbook rails, Windows CI. Paths: `tools/desktop/` (React UI in `src/`, Rust host in `src-tauri/`), `tools/portable_steward/`, `tools/desktop_bridge.py`, `tools/home_migration.py`, `tools/windows_acceptance.py`, `tools/app_release/`, `tools/guildhub/`, `tools/build_windows.ps1`, `.github/workflows/`, `tests/e2e/`, `config/`, `design/`, `design.lock.json`, `docs/WINDOWS-ACCEPTANCE.md`, `docs/acceptance/`, `docs/lanes/app/`, and app-side tests for those trees. Not owned: Worker/D1 (Hub), SavedVariables parser and `contract/` (Coach/data), and `tools/coach/` in `runeops/kitguide-app` (Coach brain pack compiler and `prompts/`; Coach-lane owned per the 2026-12-25 ruling, KITGUIDE §4). The Guild tab talks to the hub only through the hub contract, and only through the Gate.

## 2. Workflow additions (on top of KITGUIDE §7)
- Own box worktree, branch `lane/app/<slice-id>` (kitguide-app `lanes.toml`; prefixes there are `lane/app/`, `lane/coach/` and `rails/`; bare `app/` fails the ownership check). Never use another lane's worktree. Never touch `main`, release tags or artifacts. Never force-push.
- Writer `claude-opus-5-5` at high effort; reviewer `gpt-6-sol` at high effort, read-only, on the exact `base..candidate` SHAs. Any later edit voids review and tests.
- CI for a slice is a PR into `build/windows-first`, so CI runs and there is a record. No `push` trigger for `lane/app/**` branches for now.
- Landing (KITGUIDE §3 rule 8): slices auto-land on `build/windows-first`, fast-forward only, never force-push, once all three hold on the exact SHA: the SHA-bound gpt-6-sol review approves, the full suite passes, and CI is green. Only merges to `main` and releases need the owner. Landing stays serial. Only Kitguide Lead fast-forwards the trunk. This bot prepares the candidate SHA (branch, PR, review, tests, CI) and hands it off; it does not land the trunk.
- If the base moved, rebase, then fresh CI and a fresh review on the new SHA. Report a landing collision in the stage ping (D-020 safety valve). Packet first, with the invariant worksheet and the KITGUIDE SHA. One-line stage ping (D-017).

## 3. Contract changes
A change to anything the app reads from kitguide-data (`contract/waypoint-v1/`), or to hub formats, is a paired, sequential landing, reader first, new producer disabled until both land (KITGUIDE §6). The app reader and its fixtures land first, behind a shape probe that fails closed; the screen lands after the producer exists. A screen never ships ahead of its reader. The App may bundle the exact same pinned kitguide-data parser (D-023) and must never implement a second one. Vendoring the hub's guildhub formats into the App is an App-lane change at `tools/guildhub/vendor/v1/` (Lead ruling, 2026-12-02 4:03 AM CT); that path is not `contract/**` (Coach's Waypoint exchange) and needs no `paired-contract` label. A change to the hub formats themselves remains a paired, sequential landing, reader first.

## 4. Churn
D-015 applies (amended 2026-12-03 12:41 PM CT and 2026-12-04 2:39 AM CT): Low/Medium findings are fixed with a sibling audit and re-reviewed until Approve, then land per KITGUIDE §3 rule 8. At a slice's 3rd review round (3rd Request changes), escalate the design to Fable (`claude --model fable`, high effort), which splits or re-plans the slice instead of more fix rounds; the Fable prompt must read KITGUIDE, the dev plan, this MODULE, the slice goal/acceptance, the hard rules and the open findings, and is saved in the slice folder. Fable+Astra stay as independent troubleshooters at a 2nd failed fix attempt or a recurring CI failure: post their exact prompts in chat, run them at high effort without waiting, and verify their claims. A finding that recurs twice means split or re-plan. Review Highs: Lead decides them without stopping for the owner, as long as they are fixed before landing, and reports them in the landing ping. Stop and ask the owner only for security findings, a hard-rule change, a release, or over-budget spend. Lead decides product calls that follow approved decisions and reports them in the landing ping. The owner waived this lane's rename/G0 start gate at 1:53 AM CT; G0 remains the signed-updater gate.

## 5. Tests the lane expects
- `python -B -m unittest discover -s tests -v` (all files, per CI truth).
- `npm test --prefix tools/desktop` and `npx tsc --noEmit -p tools/desktop`.
- `node tests/test-catalogue.cjs`, `node tests/test-update-selection.cjs`.
- `cargo test --release --locked --manifest-path tools/desktop/src-tauri/Cargo.toml` (CI only).
- Packaged acceptance (`tests/desktop_packaged_acceptance.py`) and the non-admin gate (D-010) for install, update, recovery or engine-launch changes. That gate on the owner's PC is run by Lead's rails executor (KITGUIDE §7). This bot only reads results handed to it and never touches the PC.
- A UI slice adds a Vitest case for each new state (loading, empty, unknown, stale, error) and a keyboard and reduced-motion check.

## 6. UI rules (KITGUIDE §4.1 applies; these add)
- No font files are bundled today and none are added. New colors become named tokens in their own slice first; new files must not add raw hex.
- Errors and actionable states use `.notice`. A library (see stub) is its own slice with a WebView2 portal, focus and reduced-motion check.
- Every shown value goes through one shared fact component showing source and age; unknown renders as "Unknown" with a reason, never 0 or blank (hard rule 10).
- New screens are their own files and components, not more state in `App.tsx`.

## 7. Boundary tests the lane owns
- A test fails if `tauri.conf.json` CSP `connect-src` gains any host beyond the allowed value `ipc: http://ipc.localhost` (KITGUIDE §5; `http://ipc.localhost` is the WebView2 IPC endpoint, not an internet host), or if the capability file gains filesystem or shell permissions.
- A test fails if UI code calls `fetch`, `XMLHttpRequest` or `WebSocket`.
- Anything a hub, share file, news feed or model supplies is rendered as text and never becomes a path, URL, command or install.

## 8. Reminders specific to this lane
KITGUIDE §3 binds every slice. This lane is most exposed to rules 1–4 and 7. The app never writes addon, SavedVariables or WTF content, and never opens `Config.wtf`. D-027: the in-game version check lives in the Kitguide addon (installed only on the user's click) and shows only online members, via hidden guild messages. The App may, with consent, upload installed addon name and version, and it is the place that displays Hub fill-in for offline guildmates, each value with sync age; forget removes it. The App never writes those rows into the addon, SavedVariables or the WoW folder. Lead ruling, 2026-12-02 4:03 AM CT: the guildhub reader is vendored at `tools/guildhub/vendor/v1/` (App lane), not `contract/**` (Coach's Waypoint exchange), and needs no `paired-contract` label.
