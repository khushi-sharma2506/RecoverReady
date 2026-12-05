# RecoverReady: Gap Analysis against the official UC02 problem statement

Source: `docs/Use case/UC02_RecoverReady_Problem_Statement.pdf` (text extracted with pypdf on 2026-12-06; item numbers 1 to 15 are the numbering used in the PDF's "Expected Outcomes" and "Core Requirements" lists) plus `Recover_Ready_Hackathon_FAQ.md` where it adds detail. Repo state: `main` at `0dec91f` plus the uncommitted working tree. Statuses: **Done** (implemented and evidenced in the repo), **Partial** (some of it, or only in a weaker form), **Missing** (not in the repo). "Manual" means a person has to produce it; no code can.

Status reflects what files show. It is not a score prediction. Items needing Docker, restic, MinIO, psql or GitHub Actions were **not verified here** (none are installed or run on this machine).

## Expected outcomes and core requirements

| # | Requirement (PDF wording, shortened) | Status | Evidence in repo | What is left / honest caveat |
|---|---|---|---|---|
| 1 | Working prototype, end-to-end backup and recovery simulation | **Done** | `code/src/` (FastAPI app, engine, UI); `POST /api/v1/simulate` returns a plan for each of the 13 scenarios (spot-checked SCN001, SCN002, SCN012, SCN013 against a local server) | Upstream `main` needs the one-line `NameError` fix to simulate at all (`KNOWN_ISSUES.md` section 2) |
| 2a | Configure or integrate **one backup product** | **Missing** | Only mock adapters: `code/src/adapters/rest_adapters.py`; optional restic call in `code/src/sandbox/__init__.py` (`_run_restic_restore`), unverified here | No real product, no scheduler, no real repository is configured or integrated. Decide: stand up restic (or similar) in the Docker image with a scheduled job over generated data, or state this limit in the technical note |
| 2b | Onboard at least 3 workload categories (Windows/Linux, a database, VM or OCP/K8s) | **Done** (as synthetic inventory) | `docs/Data and FAQs/data/workloads.csv` (20 workloads: Oracle, SQL Server, Linux, SAP HANA, Windows, Hadoop, Kubernetes, PostgreSQL, Exchange, VMware, Elasticsearch); per-platform validators in `code/src/engine/validators.py` | "Onboarded" means loaded from CSV, not enrolled in a product |
| 3 | Repeatable synthetic datasets with integrity markers (SHA-256 manifests, expected row counts, referential rules) | **Done** (code); GB-scale runs not evidenced | `code/src/sandbox/generator.py`, CLI `code/src/sandbox/generate.py` (seed, `manifest.json` with per-file SHA-256, 100 account rows, 500 transaction rows, FK relation, `verify_synthetic_dataset`); test in `code/test/test_sandbox_reporting.py` | No generated 1 to 5 GB or 20 to 50 GB output is committed or was produced in this review. Row counts are fixed at 100/500 regardless of size |
| 4 | At least five failure scenarios (ransomware, accidental deletion, DB corruption, OCP/VM loss, capacity shortage) | **Done** | 13 scenarios: `docs/Data and FAQs/data/scenarios.json` (SCN001 to SCN005) + `code/src/adapters/extended_scenarios.json` (SCN006 to SCN013); catalogue in `docs/SCENARIO_CATALOG.md`; golden tests `code/test/test_scenario_golden.py`, `code/test/test_extended_scenarios.py` | Extended scenarios are only offered when the workload inventory matches the organiser's |
| 5 | Calculate RPO, RTO, recovery sequence, required capacity, transfer volume, concurrency, bottlenecks | **Done** | `code/src/engine/` (`rto_rpo.py`, `graph.py`, `capacity.py`, `simulate.py`); result fields `rpo_estimated_minutes`, `recovery_waves`, `required_capacity_gb`, `transfer_volume_gb`, `schedule_stats`, `bottleneck_summary` in `code/src/models.py` | All values are modelled estimates, not measured; the reliability score is an uncalibrated readiness index |
| 6 | At least two controlled recoveries with retained evidence (logs, hashes, timing, service checks) | **Partial** | `artifacts/evidence/controlled_restores.json` (file share and SQLite DB, both PASSED, SHA-256 and row-hash match, `duration_ms`); API flow `POST /api/v1/restore` then `/approve`; tests `code/test/test_sandbox_reporting.py`, `code/test/test_restore_guardrails.py` | Evidence is a 3-file / 3-row synthetic case restored from a temp directory by the Python fallback, not from a backup product. The JSON has hashes and timing but no log lines or service checks. No recovery of a Kubernetes/VM-type workload |
| 7 | Technical result and management summary with assumptions, evidence, risks, corrective actions | **Done** | `artifacts/reports/technical.{md,html,json}`, `management.{md,html,json}`; API `/api/v1/reports/{id}/...` (15 sections, section 13 holds corrective actions, section 15 assumptions) | The committed samples predate the 13-scenario change; regenerate before submission if they should reflect current output |
| 8 | Environment and workload setup: repository, protection policy, schedule, retention, at least two protection tiers | **Partial** | `docs/Data and FAQs/data/backup_policies.csv` (Gold/Silver/Bronze policies with retention); tiers reflected in the engine | Described as data only; nothing is configured in a repository or scheduler |
| 9 | Synthetic data: seed, small (1 to 5 GB) and medium (20 to 50 GB) sets, mixed sizes, structured records, duplicates, compressible and random content, change activity, integrity markers | **Partial** | `code/src/sandbox/generator.py` (seeded; `compressible.bin`, `random.bin`, `duplicate-a.bin`/`duplicate-b.bin`, `accounts.csv`, `transactions.csv`, `change_activity.json`, manifest); CLI limits `small` 1 to 5 GB and `medium` 20 to 50 GB | Only 4 large binaries plus small CSV/JSON files, so file sizes are not really "mixed"; change activity is two static JSON events, not a changing dataset. Not exercised at GB scale here |
| 10 | Failure and recovery simulation: at least five scenarios, no hard-coded answers, results change with inputs | **Done** | Metamorphic and no-hard-coded-ID tests in `code/test/engine/`; what-if overrides (`bandwidth_mbps_override`, `concurrency_override`, RPO/RTO overrides, priority overrides); property tests `code/test/test_engine_contract.py` | None known |
| 11 | Recovery-point evaluation: trusted / untrusted / expired / failed / corrupted, recommend a point and location | **Done** | `code/src/engine/trust.py` (rule traces), `GET /api/v1/recovery-points/{id}?scenario_id=`, UI page Backup trust (`code/src/ui/assets/js/pages/points.js`) | None known |
| 12 | Recovery-time estimation: queue delay, retrieval, throughput, restore processing, dependency wait, validation | **Done** | `code/src/engine/rto_rpo.py` (`rto_breakdown`), Monte Carlo P50/P90 | Modelled constants are documented assumptions, not calibrated against measured restores |
| 13 | Dependency-aware sequencing and circular-dependency detection | **Done** | `code/src/engine/graph.py` (NetworkX waves, `simple_cycles`), `break_cycle_edge` in what-if, UI Dependencies page | None known |
| 14 | Recovery proof: two controlled recoveries, show Met / At risk / Failed / Blocked | **Partial** | Verdicts: **Done** (`overall_verdict`, per-workload verdicts). Proof: same evidence as item 6 | Same limits as item 6 |
| 15 | Guardrails: immutability, isolation, least privilege, approved recovery points, separation from production | **Done** (prototype level) | `code/src/guardrails/` (`SIMULATION_ONLY`, 4-role RBAC, four-eyes, `RR-SYNTHETIC`, hash-chained audit), immutability and clean-room rules in `trust.py`, approved-point check before restore (`assess_restore_point`), CSP and security headers in `code/src/main.py` | Demo auth is self-asserted; the Approver limit is UI-only (`KNOWN_ISSUES.md` sections 3 and 4). Read endpoints are not role-gated |

## Resources and constraints

| Item | Status | Evidence / note |
|---|---|---|
| Use of the provided synthetic data (VMs, PostgreSQL, OCP, backup policies, job histories, recovery points) | **Done** | Loader `code/src/adapters/loader.py`; data not modified (`docs/Data and FAQs/` untouched) |
| Mock REST APIs for backup platform, CMDB, ticketing | **Done** | `code/src/adapters/rest_adapters.py` (allowlist-guarded) |
| Mock monitoring integration | **Missing** | No monitoring adapter in `rest_adapters.py`; low priority |
| Starter scenario packs (deletion, DB corruption, ransomware, rack loss, regional outage, large concurrent recovery) | **Done** | SCN006, SCN005, SCN001, SCN009, SCN013, SCN010 |
| Synthetic or sanitized data only; no production connection; no destructive action | **Done** | `SIMULATION_ONLY` enforced in `policy.py`; no network clients in the app; UI has no external resources |
| Hard-coded results not accepted | **Done** | See item 10 |

## Submission requirements

| Item | Status | Evidence / note |
|---|---|---|
| Working prototype runnable locally or in an approved sandbox | **Done** locally; Docker **not verified here** | `README.md` "How to run"; `Dockerfile` (never built on this machine) |
| Source, README, setup, sample configuration, open-source dependency list | **Partial** | `README.md`, `.env.example`, `code/requirements.txt`. No separate licence list for dependencies and fonts beyond `code/src/ui/assets/fonts/LICENSE.md` |
| Architecture diagram (simulator, data sources, engine, UI, report output) | **Done** | `artifacts/arch/architecture.svg`, `artifacts/arch/ARCHITECTURE.md` (Mermaid) |
| 3 to 5 minute demo video with at least two scenarios (one success, one blocked/delayed) | **Missing (manual)** | `artifacts/demo/DEMO.md` still contains `<PASTE-YOUR-LINK-HERE>`. Script exists in DEMO.md but is stale (see `KNOWN_ISSUES.md` section 7); in the current data SCN001 shows a blocked workload (WL008) |
| Technical note: assumptions, RPO/RTO logic, guardrails, limitations, future integration approach | **Partial** | Assumptions: `code/src/engine/assumptions.py` and report section 15; limitations: `README.md` Security section and `KNOWN_ISSUES.md`. No single technical note, and no "future integration approach" written anywhere |
| Sample evidence report generated by the prototype | **Done** | `artifacts/reports/`, `artifacts/evidence/controlled_restores.json` (regenerate reports for 13 scenarios if desired) |
| One-page business-value summary (target users, benefits, adoption approach, success indicators) | **Missing** | The management summary report is a readiness summary, not this document |
| Presentation deck | **Missing (manual)** | `docs/CodeItOn_LT_Demo_UC02_Team06_2026.pptx` does not exist (template only: `docs/Presentation template/`). `scripts/submission_preflight.py` also flags it |
| Screenshots of the UI for the deck | **Missing (manual)** | None committed |
| CI | **Partial** | `.github/workflows/self-check.yml` (organisers', manual trigger). A push/PR workflow `.github/workflows/ci.yml` was added in the working tree (uncommitted, never run on GitHub: not verified here) |
| AI usage log | **Not required by anything found** | The FAQ (question 18) says AI may be used; no log is asked for in the PDF or FAQ as extracted. If the team wants one, it is Missing |
| Calibration of the RTO/RPO model against measured restores | **Missing** | Not demanded by the PDF. The model's constants are assumptions (`assumptions.py`); say so in the technical note rather than implying accuracy |

## Tests and quality gates

| Item | Status | Note |
|---|---|---|
| Offline test suite | **Partial** | Measured 2026-12-06: `3 failed, 248 passed` of 251 on unmodified upstream tests. After uncommitted work loosened those three assertions (`== 13` to `>= 5`) and added tests, `266 passed`. The root cause (loader 5 vs API 13) is not fixed (`KNOWN_ISSUES.md` section 1) |
| Submission preflight script | **Partial** | `scripts/submission_preflight.py` still expects 5 + 6 = 11 scenarios; with 13 its catalogue check would fail (reasoned from source, not run) |

## Suggested order for what is left

1. Push the one-line `simulate.py` fix and resolve the 3 failing tests (small, high value: a green suite).
2. Decide on the backup product question: either integrate restic (or similar) for real inside the Docker image with a scheduled job, or document honestly that the prototype simulates the product. Do not claim integration that does not exist.
3. Produce evidence for a second recovery type (VM or Kubernetes workload) and include logs and service checks in `controlled_restores.json`.
4. Manual: demo video, deck, screenshots, and the one-page business-value summary and technical note (with a future-integration section).
5. Run the organisers' self-check (Docker or GitHub Actions) once before the freeze.
