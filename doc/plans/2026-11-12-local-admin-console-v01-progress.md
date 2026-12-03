# Execution ledger — 2026-11-12-local-admin-console-v01-plan.md

Branch: codex/local-admin-console-v01. Base: c1b7970.

- User approved implementation on 2026-11-12; Native execution; feature branch reuses current checkout and preserves unrelated untracked files.
- Baseline: 394 project tests passed in WSL (53.30s).
- Task 1 RED: two new test modules fail collection because admin_console does not exist. Implementing path policy and durable state machine.
- Task 1 complete: path/state tests 7 passed; full project suite 401 passed (50.54s). No HTTP server or graph mutation added.
- Task 2 RED: preflight tests fail because admin_console.commands does not exist.
- Task 2 Ruling: raw pre-decompiled directory execution is blocked until its unknown-artifact provenance can be bound by collectors; registration/reporting remains possible. Do not silently treat decompiled Java as original source. This narrows first execution coverage and requires follow-up adapter work.
- Task 2: 4 targeted tests passed; full project suite 405 passed (53.71s). Input directories use explicit partial scope, no implicit vendor/local build input scanning.
- Task 3 RED/GREEN: event module absent -> 1 passed; rebuild shell syntax passed. Existing flock remains authoritative, no second parent lock added.
- Task 4 RED/GREEN: result/worker modules absent -> real process cancellation, identity and log tests passed. Existing CLI lock test passes with an actually occupied flock.
- Regression finding: full suite 409 passed / 1 failed in existing test_exports_real_fields_and_only_active_endpoints; isolated export suite 4 passed. Fixture committed but did not close its WAL writer; explicit close before byte snapshot removes GC-time checkpoint race. No exporter behavior changed.
- Task 3–5 regression: 413 project tests passed (55.79s). HTTP auth tests exercise a real loopback server; worker test uses a real temporary subprocess, not an AOSP build.
- Task 6 RED/GREEN: payload exclusion tests 2 failed before admin_console registration; full root install suite now 61 passed (56.90s). Frontend state tests absent module -> 2 passed.
- Temporary WSL installation /tmp/aci-admin-console-20261112: fresh and payload verification passed (257 managed files). Windows in-app browser reached localhost, authenticated, and switched to task page. Full fixture build/UI workflow not yet verified.
- Independent feature review underway. Findings under investigation include trusted installation vs source root separation, worker survival after deleted inputs, cancellation after commit, and stage display.
- Final independent review: 7 Important issues, no confirmed Critical. Single RED/GREEN correction pass covers trusted executable allowlist + managed-script hash, deleted-install resilience, commit-vs-cancel identity, escaping artifact/source links, consistent publication view, project-local newest pagination with cached pages, and real stage/elapsed/diagnostics.
- Review regression tests: 7 failed / 10 passed before corrections; 21 targeted tests passed after backend corrections. Stage view test and frontend page cache test also passed.
- E2E found a real integration mismatch: generated empty Vendor input was placed under data/admin, which the Vendor importer forbids. Moved generated empty inputs to installation .cache/admin-empty-vendor/<job-id>; no user input is moved.

## Checkpoint requested 2026-12-03

- User requested preserving and committing the current stage, cleaning extra worktrees, and preparing for their own GitHub push. No push performed.
- This is an incomplete feature checkpoint, not an accepted release; do not merge into main until the remaining E2E gate is green.
- Latest real fixture E2E after the Vendor path fix fails at source-scope post-import validation: `no_source_backed_node: no node belongs to an enabled repository`. Java symbols were imported but repository attribution/config adaptation still requires investigation. No validation gate was weakened.
- Previous full suite during the Vendor-path failure: 418 passed / 1 failed. No final all-green full-suite claim is made for this checkpoint.
- Additional snapshot-incremental worktree contains an unfinished inheritance-adapter test. Preserve it on its own branch before archiving; do not merge that incomplete branch into main.
- Unrelated `.codex_runtime/` and `tools/` remain outside this commit and must not be included in a broad `git add .` before push.
- Checkpoint verification: management targeted Python tests 24 passed (5.07s); frontend state tests 3 passed. These do not supersede the failing fixture E2E.
