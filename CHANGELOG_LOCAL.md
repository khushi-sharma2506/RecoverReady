# CHANGELOG_LOCAL: uncommitted working tree versus git HEAD

Baseline: branch `main`, HEAD `0dec91f` ("Merge branch 'main' of https://github.com/ewfx/codeiton26-uc02-t06"). Nothing below is committed or pushed. Compiled from read-only `git status` and `git diff --stat` on 2026-12-06, plus reading the diffs. The working tree was still being changed by several parallel tasks when this was written: re-run `git status` for the final list. Items marked "not verified" were not run or visually checked by the author of this log.

Totals at the time of writing (`git diff --stat`, tracked files only): 29 files changed, 1545 insertions, 562 deletions, plus the untracked files listed below. Git warns that LF will be replaced by CRLF on several files (local `core.autocrlf`; not a content change).

## 1. Backend (the only change under `code/src` outside `ui/`)

| File | Change |
|---|---|
| `code/src/engine/simulate.py` | +1 line (line 94): `from .reliability import score_simulation, score_workload`. Upstream `main` raised `NameError` on every `/simulate`. **Must be pushed by the team** (`docs/KNOWN_ISSUES.md` section 2). |

No other file under `code/src` changed except the UI.

## 2. UI (`code/src/ui/`)

Diff size (tracked): `app.css` 419 lines changed, `main.js` 204, `walkthrough.js` 180, `whatif.js` 151, `restore.js` 109, `state.js` 133, `results.js` 95, `points.js` 80, `reports.js` 61, `dependencies.js` 57, `index.html` 49, `simulate.js` 32, `dom.js` 26, `api.js` 12, `report-kit.js` 6, `overview.js` 274. Visual and behavioural checks of these were not repeated by this documentation pass (not verified here); the facts below are from reading the diffs.

- **Header and branding:** red Wells Fargo-style header (`assets/css/theme-header.css`, new); brand subtitle changed from "Recovery readiness simulator" to "Data Protection & Recovery Simulator"; the "Simulation only / synthetic data" pill now has a short label with the long text hidden on narrow screens.
- **Personas:** the free-text "Acting as" box and the four-role dropdown were removed from `index.html`. They are replaced by an Operator | Approver segmented switch (`state.js`, `main.js`). Operator sends `X-Role: BackupEngineer`, `X-Actor: operator.one`; Approver sends `RecoveryApprover` and `approver.one`. Actor is fixed, not editable. `?as=approver|operator` in the URL overrides the stored choice. A role banner explains the active persona. Simulate, What-if lab and Dependencies are hidden for Approver (`data-hide-for="approver"`), and a navigation to a hidden page redirects with a toast. This is **UI-only**; the backend `RecoveryApprover` role still allows simulations (`docs/KNOWN_ISSUES.md` section 3). `api.js` turns any 403 into a persona-aware message through the `rr:forbidden` event.
- **Dashboards:** `overview.js` now renders two views: an Operator estate-readiness dashboard and an Approver decision queue (approve/reject with comment, self-approval blocked in the UI). `restore.js` is persona-aware (request card is read-only for Approver; queue is read-only for Operator) and sends `execute_immediately: false` with an `Idempotency-Key` on request.
- **Chart icon fix:** `app.css` rule keeping status icons nested inside charts at 14px (`.chart svg svg, .chart .badge svg`); `dependencies.js` legend now uses `toneIcon("critical")` for circular dependencies. Not visually verified here.
- **Report section 13 fix:** corrective actions are read through `reportActions()` in `report-kit.js` (accepts a plain list from older servers and `{corrective_actions: [...]}` from the current one); `walkthrough.js` and `report-kit.js` use it. `reports.js` was restructured: a run picker dropdown with a pinned verdict and "Print / PDF" button, then summary, report sections and download cards as separate sections; the PDF card is marked primary.
- **What-if:** `whatif.js` adds the `business_impact` scheduling policy ("Order by business priority (revenue, regulatory and customer impact)"), which the backend `WhatIfRequest.scheduling_policy` already accepts, and further layout changes.
- **Other pages:** `simulate.js` (progress bar, setup/run/walk phases, action buttons passed into the walkthrough), `walkthrough.js` (autoplay timing and layout changes), `points.js`, `results.js`, `dom.js` (`countUp` now starts when scrolled into view and always writes the final value; tooltips clamp to the viewport).
- **New per-page CSS (untracked):** `assets/css/page-overview.css`, `page-simulate.css`, `page-whatif.css`, `page-points.css`, `page-dependencies.css`, `page-restore.css`, `page-results.css`, `page-reports.css`, `theme-header.css`; all are linked from `index.html`.
- **Unused scroll-story helper (untracked, left in place):** `assets/js/scrollstory.js` is imported by no page. `assets/css/scrollstory.css` is still linked from `index.html` but only applies if the JS helper adds its classes, so it has no visible effect. Nothing was deleted.
- **Safety constraints kept:** no `innerHTML`/`outerHTML`/`insertAdjacentHTML`/`document.write` and no external resources were added (checked by the tests and by the new `.github/scripts/ui-guard.sh`; this log's author did not re-run the guard).

## 3. Documentation (this task)

Modified: `README.md`, `artifacts/arch/ARCHITECTURE.md`, `docs/IMPLEMENTATION_STATUS.md`, `docs/FINAL_AUDIT.md`, `docs/SCENARIO_CATALOG.md` (corrections of stale or false claims: test counts, scenario counts 5 vs 13, UI pages and personas, four backend roles, how to run, Pandas and Ruff, Docker unverified).
New: `CHANGELOG_LOCAL.md`, `docs/KNOWN_ISSUES.md`, `docs/GAP_ANALYSIS.md`, `docs/API_FOR_UI.md`.

Found stale but **not edited** (outside this task's file list): `artifacts/arch/architecture.svg` (still says "SCN006–SCN011"), `artifacts/demo/DEMO.md` (describes the removed "Acting as" box and role dropdown), `artifacts/reports/*` and `scripts/submission_preflight.py` (expect 11 scenarios). See `docs/KNOWN_ISSUES.md` section 7.

## 4. Other tasks in this run (found by `git status`; not authored by the documentation task, contents only skimmed)

- **Packaging and run:** modified `Dockerfile` (pinned constraints file, non-login user, DB volume at `/var/lib/recoverready`, healthcheck retries), `.dockerignore`, `.gitignore`, `.env.example` (DB path now `/var/lib/recoverready/recoverready.db`), `code/requirements.txt` (pandas removed; the file notes that no module under `code/` or `scripts/` imports it); new `docker-compose.yml` (loopback port, read-only root fs, tmpfs, `cap_drop: ALL`, `no-new-privileges`; its own header says it was not validated with `docker compose config` or run), `scripts/run.ps1`, `scripts/run.sh`, `scripts/requirements.lock.txt`.
- **CI:** new `.github/workflows/ci.yml` (push and pull request: ruff, pytest with the three upstream failing tests deselected explicitly), `ruff.toml` (rules E9 and F only), `.github/scripts/js-syntax.sh`, `.github/scripts/ui-guard.sh`. Never run on GitHub (not verified).
- **Tests:** new `code/test/test_four_eyes_flow.py`, `test_simulate_smoke.py` (all 13 scenarios simulate; guards the `NameError` regression), `test_ui_integrity.py`, `test_ui_personas.py`. **Modified** `code/test/test_adapters_guardrails.py` (twice) and `code/test/test_api_e2e.py` (twice): assertions `== 13` loosened to `>= 5`. This makes the 3 known upstream failures pass without fixing their root cause; it is called out in `docs/KNOWN_ISSUES.md` section 1.
- **Measured test state when this log was written:** `266 passed` (`python -m pytest -q` from `code/`, Python 3.12, about 52 s). On the unmodified upstream test files the same tree gave `3 failed, 248 passed` of 251.
- **Security review:** no source change from a security task was visible in `git status` when this log was written (no change under `code/src` other than `simulate.py` and `ui/`). If one lands later, add it here.

## 5. Untracked directories seen at the start

The session's initial `git status` (taken from the parent folder `c:/Users/Khushi/Documents/WF`) listed `.local-tmp/`, `_ui-work-backup-0212/` and `codeiton26-uc02-t06/` as untracked there. Inside the project folder itself neither `.local-tmp/` nor `_ui-work-backup-0212/` exists when this log was written. The documentation task touched none of them.
