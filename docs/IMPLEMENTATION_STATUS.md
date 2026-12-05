# RecoverReady — Implementation Status & Audit

Last updated: 2026-12-06 (documentation corrected against measurements; phase checklist below is the team's original record).

## 0. Measured status (2026-12-06)

| Item | Measured value | How |
|---|---|---|
| Scenarios | 13 (SCN001 to SCN013) through the API; 5 in the loader, adapter and `/health` | `GET /api/v1/scenarios?include_extended=true` on a private server returned `total: 13`; without the flag, 5 |
| Tests | 251 collected, `3 failed, 248 passed` on unmodified upstream tests; later `266 passed` after uncommitted work loosened those 3 assertions and added tests | `python -m pytest -q` from `code/`, Python 3.12. Root cause not fixed; see `docs/KNOWN_ISSUES.md` |
| API routes | 26 under `/api/v1`, plus `/` and `/health` | counted in `code/src/api/routes.py` and `code/src/main.py` |
| UI | 7 pages, vanilla ES modules, no build, Operator and Approver personas | `code/src/ui/` |
| Backend roles | 4 (`Viewer`, `AppOwner`, `BackupEngineer`, `RecoveryApprover`); Approver limit is UI-only | `code/src/guardrails/policy.py`; `POST /simulate` as `RecoveryApprover` returned 200 |
| Docker, restic, MinIO, psql | not installed, not verified here | |
| Preflight and lint results below | historical; not re-run; preflight expects 11 scenarios | `scripts/submission_preflight.py` |

Open items are in `docs/KNOWN_ISSUES.md` and `docs/GAP_ANALYSIS.md`; the local change log is `CHANGELOG_LOCAL.md`.

## 1. Phase Checklist

- [x] **Phase A–B — Audit & Scenario Catalog:** Audited repo and evaluator (`.github/scripts/self-check.sh`), created `docs/FINAL_AUDIT.md`, `docs/SCENARIO_CATALOG.md`, and `code/src/adapters/extended_scenarios.json` (originally `SCN006`–`SCN011`, now through `SCN013`) preserving `SCN001`–`SCN005`.
- [x] **Phase C — Engine Correctness & Plausibility:** Added `code/src/engine/validate.py` post-run plausibility checks, aggregate application RPO/RTO summaries, `rpo_variance_minutes`, `exceed_target_probability`, granular restore volume scaling, `target_capacity_overrides_tb`, platform compatibility for Kubernetes/OpenShift/VMware, and deterministic 200+ workload stress scaling.
- [x] **Phase D — Scenario Golden, Property & Stress Tests:** Added `code/test/test_scenario_golden.py` covering all scenarios (written for `SCN001`–`SCN011`; `SCN012`–`SCN013` were added later and are also in the file), Hypothesis invariants, and 220-workload stress test (`101 passed`).
- [x] **Phase E–F — Frontend & FK Sandbox Validation:** Wired extended scenarios into the API (`/scenarios?include_extended=true`; `simulate`, `what-if` and `restore` accept `SCN006`–`SCN011`; the UI pickers originally listed the five organiser scenarios; they now list all 13), upgraded sandbox SQLite verification with `PRAGMA foreign_key_check`, and generated `artifacts/evidence/controlled_restores.json`.
- [x] **UI Redesign:** Replaced the dashboard with a static, no-build web UI in `code/src/ui/` (7 tabs, a 10-step simulation walkthrough, report exports as PDF/HTML/Markdown/JSON/CSV, self-hosted fonts), served by FastAPI under a strict CSP; full suite `163 passed` on 2026-12-06 (historical figure; current: see section 0).
- [x] **UI polish and personas (uncommitted working tree):** red header, Operator | Approver switch with a decision queue for Approvers, per-page CSS; details in `CHANGELOG_LOCAL.md`.
- [x] **Phase G–H — Preflight & Verification:** Created `scripts/submission_preflight.py` (`10/10` mandatory checks passed on 2026-12-05, not re-run since the move to 13 scenarios; `artifacts/reports/preflight.{json,md}` generated).

## 2. Environment Notes & Remaining Manual Steps
- **Host Python `hypothesis`:** `code/test/test_engine_contract.py` requires `hypothesis` (included in `code/requirements.txt` for Docker/CI, not installed on the local host Python 3.13 environment).
- **Docker Daemon:** Docker is not installed on the machine used for the 2026-12-06 review, and on 2026-12-05 the Docker Desktop engine was not running (`npipe:////./pipe/dockerDesktopLinuxEngine` unavailable), so `docker build` and `.github/scripts/self-check.sh` were not executed locally—run **Actions → Submission self-check → Run workflow** on GitHub (or start Docker Desktop locally) to verify the container build.
- **Manual Submission Deliverables:**
  - Record and paste the unlisted YouTube/Loom demo link into `artifacts/demo/DEMO.md` (still `<PASTE-YOUR-LINK-HERE>`; its walkthrough text is partly stale, see `docs/KNOWN_ISSUES.md` section 7).
  - Complete the presentation deck `docs/CodeItOn_LT_Demo_UC02_Team06_2026.pptx` from `docs/Presentation template/` (file does not exist yet).
  - Push the one-line `simulate.py` import fix and decide how to resolve the 3 failing tests (`docs/KNOWN_ISSUES.md`).
