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
