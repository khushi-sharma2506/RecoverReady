# RecoverReady — Final Engineering Audit

Date: 2026-12-05  
Branch: `feat/soham` (`9d01cc0`, synced with `main` `aaae07c`)

## 1. Existing Implementation
- **API & Persistence (`code/src/main.py`, `code/src/api/routes.py`, `code/src/persistence.py`):** FastAPI server on `0.0.0.0:8080`, serves the static UI from `code/src/ui/`, SQLite persistence for simulations/reports/restores/audit events, and full CRUD/workflow routes.
- **Data Adapters (`code/src/adapters/`):** 7-file synthetic loader (`DatasetBundle`) reading `docs/Data and FAQs/data/` or `data.zip`, plus allowlist-guarded `MockBackupPlatformAdapter`, `MockCmdbAdapter`, and `MockTicketingAdapter`.
- **Simulation Engine (`code/src/engine/`):** `T1`–`T12` trust rules, NetworkX DAG waves & `simple_cycles`, `CapacityLedger`, contention-aware discrete-event scheduler, Monte Carlo `P50`/`P90`, `WhatIfComparison`, and plain-English explainability.
- **Guardrails, Sandbox & Reporting (`code/src/guardrails/`, `code/src/sandbox/`, `code/src/reporting/`):** `SIMULATION_ONLY=true`, 4-role RBAC, 4-eyes approval, `RR-SYNTHETIC` watermark, SHA-256 hash-chained audit log, isolated file + SQLite clean-room restore, and 15-section JSON/HTML/Markdown reports.
- **Frontend (`code/src/ui/`):** 7-tab static web UI: plain HTML/CSS and vanilla ES modules, with no build step and no third-party JavaScript. FastAPI serves it at `/` and `/assets` under a strict Content-Security-Policy. Charts are hand-built SVG with table views; the simulator plays a 10-step walkthrough and ends on a report that exports as PDF (print), HTML, Markdown, JSON or CSV.
- **Baseline Tests:** `86 passed` (`pytest code/test -q`, including Hypothesis property tests in `test_engine_contract.py`).

## 2. Incomplete Modules / Gaps Identified
1. **Scenario Coverage (5 vs 8 Packs):** `scenarios.json` has 5 scenarios (`SCN001`–`SCN005`), missing explicit data-driven definitions for `Accidental Deletion`, `OCP/VM Loss`, `Capacity Shortage`, `Rack Loss`, `Regional Outage` (distinct from DC failure), and `Mass Concurrent Recovery` (200+ workloads).
2. **Standardized Output Fields & Aggregates (`Section 7, 11, 14`):** Missing explicit `directly_affected_count`, `indirectly_affected_count`, verdict counts (`met_count`, `at_risk_count`, `failed_count`, `blocked_count`), `application_rpo_summary`, `application_rto_summary`, `rpo_variance_minutes`, `exceed_target_probability` (Monte Carlo), `scheduled_start_minutes` / `estimated_completion_minutes`, and `measured_parameters` vs `estimated_parameters` separation on `SimulationResult`.
3. **Post-Simulation Plausibility Validator (`Section 15`):** No automated post-run invariant checker flagging timing/dependency/capacity anomalies.
4. **DB Foreign-Key Validation (`Section 4`):** `code/src/sandbox/__init__.py` verifies `PRAGMA integrity_check` and row SHA-256 on a single `accounts` table, but does not verify relational foreign-key constraints (`PRAGMA foreign_key_check`).
5. **Automated Preflight Script (`Section 18`):** `scripts/submission_preflight.py` (`artifacts/reports/preflight.json` / `preflight.md`) does not exist yet.

## 3. Incorrect / Uncalibrated Assumptions Audited
- `capacity.py` / `assumptions.py`: `compatibility` only constrained `SAP HANA`, allowing `Kubernetes`/`VMware` onto raw `Object Storage` without staging. Adding `Kubernetes`/`OpenShift`/`VMware` compatibility (`Disk`, `DR Storage`, `Isolated Vault`) makes `OCP/VM Loss` target filtering realistic while preserving existing tests.
- `rto_rpo.py`: `online == rto_breakdown.total` already holds (`start + retrieve + transfer + restore + dep_wait + validate`). Monte Carlo `P50`/`P90` existed, but lacked `exceed_target_probability` and minute-level rounding consistency.

## 4. Automated Evaluator Requirements Discovered
Inspected `.github/workflows/self-check.yml` and `.github/scripts/self-check.sh`:
1. Root `Dockerfile` (non-placeholder) builds from a fresh clone.
2. `docker run --rm --network=none ... python -m pytest -q -p no:cacheprovider` passes inside the image with `pytest` and `hypothesis` installed.
3. Container starts with `--env-file .env.example` and answers HTTP on `EXPOSE 8080` (`/` returns 200).
4. `README.md` (custom), `.env.example` (present), no `.env` committed, diagram in `artifacts/arch/`, and demo URL in `artifacts/demo/DEMO.md`.

## 5. Implementation Plan (Phases B–H)
- **Phase B:** Add `code/src/adapters/extended_scenarios.json` (`SCN006`–`SCN011`) + `docs/SCENARIO_CATALOG.md` without modifying `docs/Data and FAQs/data.zip`.
- **Phase C:** Add `code/src/engine/validate.py` plausibility checker, aggregate application RPO/RTO summaries, `exceed_target_probability`, granular transfer factor, `target_capacity_overrides_tb`, and `synthetic_scale_count` (200+ deterministic workloads) in `models.py` + `simulate.py`.
- **Phase D:** Add golden tests for all scenarios (`SCN001`–`SCN011`), expanded Hypothesis invariants (all 11 properties), and 200+ workload stress test.
- **Phase E–F:** Wire extended scenarios into the API (`/scenarios?include_extended=true`; `simulate`, `what-if` and `restore` accept `SCN006`–`SCN011`; the UI pickers list the five organiser scenarios), upgrade sandbox SQLite validation with `PRAGMA foreign_key_check`, and generate controlled restore evidence.
- **Phase G–H:** Create `scripts/submission_preflight.py`, run full verification + preflight, and update `docs/FINAL_AUDIT.md` & `docs/IMPLEMENTATION_STATUS.md`.

## 6. Final Verification Results
- **Test suite (`python -m pytest code/test -q`):** `163 passed` (re-run on 2026-12-06 after the UI merge and the hidden-dataset tests: engine unit/metamorphic tests, Hypothesis property tests, 11-scenario golden tests, 220-workload stress test, adapter/guardrail tests, sandbox/reporting tests, API E2E tests, hidden-dataset loading tests, and UI safety and security-header tests).
- **Preflight (`python scripts/submission_preflight.py`):** `10/10` mandatory checks passed (`artifacts/reports/preflight.json` and `preflight.md` generated); 2 advisory manual items remain (`demo_video_link`, `presentation_deck`).
- **Lint (`ruff check`):** `All checks passed!`
- **UI:** no build step. FastAPI serves `code/src/ui/` as static files; `code/test/test_ui_and_security.py` checks that every referenced asset is served, that the UI never injects HTML or runs inline code, and that the security headers are set.
- **Docker / CI:** Docker Desktop daemon was unavailable on this host during verification; `.github/workflows/self-check.yml` must be run on GitHub Actions after pushing.
