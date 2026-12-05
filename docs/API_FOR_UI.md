# RecoverReady: API as the UI uses it

Source of truth is `code/src/api/routes.py` and `code/src/main.py` (the interactive OpenAPI page is `/docs`). The UI client is `code/src/ui/assets/js/api.js`. Measured 2026-12-06: `routes.py` defines 26 routes under `/api/v1`, and `main.py` adds `GET /` (the UI) and `GET /health`. All paths below are same-origin; the UI never calls another host.

## Headers the UI sends on every request

| Header | Value | Notes |
|---|---|---|
| `X-Actor` | `operator.one` or `approver.one` | Fixed per persona, not user-editable in the UI |
| `X-Role` | `BackupEngineer` (Operator) or `RecoveryApprover` (Approver) | Self-asserted in the default `demo` auth mode |
| `Content-Type` | `application/json` | On requests with a body |
| `Idempotency-Key` | `crypto.randomUUID()` | Only on `POST /restore` |
| `Authorization: Bearer <token>` | not sent by the UI | Only needed when the server runs with `RECOVERREADY_AUTH_MODE=token` |

Backend roles (`GET /api/v1/roles` returns the matrix): `Viewer`, `AppOwner`, `BackupEngineer`, `RecoveryApprover`. UI personas map to two of them; the Approver restriction in the UI is not enforced by the server (see `KNOWN_ISSUES.md`). Responses carry `"watermark": "RR-SYNTHETIC"` on list endpoints.

Error contract: JSON with a `detail` field. `400` request makes no sense (including an invalid `X-Role`), `401` bad or missing token in token mode, `403` role or guardrail refusal, `404` unknown ID, `409` conflict (idempotency key reused for a different request, restore already decided), `422` schema failure or unusable dataset (also lists `errors`), `500` unexpected (contains a reference, never a traceback). The UI turns a 403 into a persona-aware toast.

## Reference data (no role check, GET)

| Path | Returns |
|---|---|
| `GET /health` | `status`, `simulation_only`, `watermark`, `workloads`, `scenarios` (5, organiser only), `targets`, `data_warnings` |
| `GET /api/v1/roles` | `roles[{role, permissions[]}]`, `four_eyes`, `identity_mode` |
| `GET /api/v1/workloads` | `items[]` workload fields plus `policy`, `recovery_point_count`, `latest_recovery_point_*`, `latest_integrity_status`, `upstream_dependencies`, `downstream_dependents` |
| `GET /api/v1/scenarios?include_extended=true` | `items[]` (13 on the organiser data: SCN001 to SCN013; 5 without the flag), each with `scenario_id`, `scenario_name`, `scenario_type`, `canonical_type`, `source` |
| `GET /api/v1/targets` | recovery targets with capacity, bandwidth, slots, region |
| `GET /api/v1/dependencies` | edges `workload_id` depends on `depends_on_workload_id` |
| `GET /api/v1/recovery-points/{workload_id}?scenario_id=` | points; with a scenario each point carries trust classification and `rule_trace` |
| `GET /api/v1/backup-history/{workload_id}` | backup jobs, newest first |
| `GET /api/v1/data-quality` | what the loader fixed or ignored |

## Simulation

| Path | Permission | Request key fields | Response key fields |
|---|---|---|---|
| `POST /api/v1/simulate` | `run_simulation` (Viewer: 403) | `scenario_id` (required), `workload_ids`, `target_id`, `bandwidth_mbps_override`, `concurrency_override`, `clean_room_capacity_tb_override`, `condition_flags[]`, `seed` (default 42) | `simulation_id`, `overall_verdict` (Met / At risk / Failed / Blocked), `reliability_score`, counts (`met_count`, `at_risk_count`, `failed_count`, `blocked_count`), `recovery_waves`, `critical_path`, `circular_dependencies`, `workload_plans[]` (per workload: selected point, target, `rpo_estimated_minutes`, `rto_*`, verdicts, blockers), `target_utilization`, `bottleneck_summary`, `corrective_actions`, `assumptions`, `plausibility_passed` |
| `POST /api/v1/what-if` | `run_what_if` | all of the above plus `rpo_target_override_minutes`, `rto_target_override_minutes`, `break_cycle_edge`, `baseline_simulation_id`, `priority_overrides`, `unavailable_regions_override`, `unavailable_targets_override`, `require_clean_room_override`, `scheduling_policy` (`tier_weighted`, `rto_first`, `size_first`, `fair_share`, `business_impact`) | a `SimulationResult` plus `comparison` against the baseline (run on the fly when no `baseline_simulation_id`) |
| `GET /api/v1/simulations` | none | | `items[]` summaries (`simulation_id`, `scenario_id`, `scenario_name`, `overall_verdict`, `reliability_score`, `created_at`) |
| `GET /api/v1/simulations/{id}` | none | | full `SimulationResult` |

Same inputs give the same result (seeded); `inputs_hash` identifies the inputs.

## Restore flow (four-eyes)

1. Operator: `POST /api/v1/restore` with `{workload_id, recovery_point_id, target_id, requested_by, role, scenario_id, execute_immediately: false}` and an `Idempotency-Key`. The server first runs the engine's trust rules on the point: an untrusted point is refused before any approver sees it (status `BLOCKED`). Otherwise it returns `RestoreEvidence` with `status: "PENDING_APPROVAL"`. `requested_by` must differ from the later approver.
2. Approver: `POST /api/v1/restore/{restore_id}/approve` with `{approved_by, approver_role, decision: "APPROVE" | "REJECT", comment}`. `decision` is required (anything else is a 422). The approver must hold `approve_restore`, must not be the requester (403), and a request that is already decided returns 409. `APPROVE` runs the restore in the isolated synthetic sandbox; `REJECT` ends it with status `REJECTED`.
3. Evidence: `GET /api/v1/restores` (list), `GET /api/v1/restore/{restore_id}`, `GET /api/v1/restore/{restore_id}/validation`. `RestoreEvidence` key fields: `restore_id`, `status` (`PENDING_APPROVAL`, `COMPLETED`, `FAILED`, `BLOCKED`, `REJECTED`), `requested_by`, `approved_by`, `sha256_before`, `sha256_after`, `hash_match`, `elapsed_seconds`, `checks` (file and database integrity), `logs`, `sandbox_mode`, `audit_hash`.

API-only callers can still send `execute_immediately: true` with `approved_by` in demo mode (still checked for a distinct approver with the approve permission); token mode forbids that and requires the two-step flow.

## Reports and audit

| Path | Notes |
|---|---|
| `GET /api/v1/reports/{simulation_id}` | `{simulation_id, result, sections, management_summary, markdown}`; `sections` holds the 15 sections (`1_executive_summary` to `15_simulation_assumptions_and_limitations`); section 13 (`13_what_if_recommendations`) is read by the UI through `reportActions()` |
| `GET /api/v1/reports/{id}/json`, `/html`, `/markdown` | full technical report downloads; the UI also builds PDF (print dialog) and CSV client-side |
| `GET /api/v1/reports/{id}/management/json`, `/html`, `/markdown` | one-page management summary |
| `GET /api/v1/audit` | `{total, head_hash, verification, entries[]}` newest first; entries have `seq`, `timestamp`, `actor`, `role`, `action`, `resource`, `outcome` (including `DENIED`), `prev_hash`, `entry_hash` |
| `GET /api/v1/audit/verify` | `{valid, checked_entries, broken_at_seq, reason, head_hash}` |

HTML report responses use a stricter Content-Security-Policy (no scripts). Everything else, including the UI, is served with `default-src 'self'` and no third-party origins.

## Not role-gated

Read endpoints (inventory, reports, audit, simulations, restores) do not check the role in demo mode. Only `simulate`, `what-if`, `restore` and `restore/approve` enforce the role matrix. Treat this as a prototype property, not an access-control design.
