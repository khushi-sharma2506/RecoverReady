# RecoverReady: Data Protection & Recovery Simulator

RecoverReady is an enterprise cyber-recovery readiness, simulation, and decision-support platform built for **Wells Fargo Code"IT"On Hackathon 2026 — UC02**. It shifts recovery governance from static backup job compliance to measurable, explainable recovery confidence without touching production infrastructure.

## Table of Contents
- [Problem](#problem)
- [Solution](#solution)
- [Architecture](#architecture)
- [How to run](#how-to-run)
- [Tech stack](#tech-stack)
- [Security](#security)
- [Team](#team)

---

## Problem
Backup job `SUCCESS` proves only that a snapshot ran—not that an application can be recovered cleanly after ransomware, regional outage, storage failure, or database corruption within its **RPO** and **RTO** commitments. Application owners, backup engineers, SREs, and resiliency leaders lack a safe, repeatable way to evaluate recovery-point trust, model target capacity/bandwidth contention, verify dependency ordering, and validate clean-room restores before an actual incident.

## Solution
RecoverReady ingests synthetic inventory, backup policies, job histories, recovery points, dependencies, target capacities, and failure scenarios to provide an end-to-end workflow:

**Import Environment → Select Scenario → Evaluate Backup Trust → Select Recovery Points → Determine Eligible Targets → Schedule Recovery → Simulate Recovery → Validate Results → Generate Recovery Report**

### Key Features
- **Backup Trust Engine (`T1`–`T12`):** Evaluates job completion, integrity status, retention expiry, compromise windows, malware scan status, immutability, and reachable target copies—explaining why every skipped point was rejected.
- **Dependency-Aware Wave & Cycle Analysis:** Uses NetworkX to compute topological recovery waves, critical paths, blast radius, and detect circular dependencies.
- **Contention-Aware Discrete-Event Scheduler:** Models queue delays, retrieval latency, shared target bandwidth across parallel streams, restore processing, dependency wait, validation time, and Monte Carlo `P50`/`P90` ranges.
- **What-If Comparison Engine:** Compares baseline vs modified bandwidth, concurrency slots, clean-room capacity, scheduling policy, RPO/RTO targets, or broken cycle edges.
- **Explainable Reliability Score:** Each workload and simulation has a 0–100 modeled readiness index. The five workload components are trusted recovery point (25), RPO fit (25), RTO fit (25), eligible target (15), and dependency path (10). Tier-1/2/3 workloads have 3/2/1 weights in the simulation score. Failed and blocked verdicts lower the score; the component points, verdict limit, and explanation are returned by the API and shown in the UI and reports. This index is not a measured recovery probability.

The index uses `round(raw component points × verdict limit / 100)`, with verdict limits of Met 100, At risk 79, Failed 59, and Blocked 20. RPO/RTO points fall as modeled time exceeds 80% of the objective. The simulation score applies the same verdict limit to the tier-weighted average of raw workload points. The API includes each component's observed basis so the number can be checked against the selected recovery point and timing plan.
- **Isolated Controlled Restore Sandbox:** Enforces four-eyes approval (`requested_by != approved_by`), restores synthetic file and SQLite database payloads inside an isolated temporary clean-room (with Restic CLI support when available), and verifies SHA-256 manifests and DB row integrity.
- **15-Section Reports & Audit Trail:** Generates downloadable JSON, HTML, and Markdown reports persisted in SQLite alongside a SHA-256 hash-chained audit log.
- **Interactive Dashboard:** 7 role-aware pages (estate, simulator, what-if lab, backup trust, dependencies, controlled restore, reports and audit). Objective-versus-estimate charts for RPO and RTO with deviations and reasons, a recovery timeline, a dependency graph, and a table view behind every chart. Plain HTML, CSS and ES modules served under a strict Content Security Policy: no build step and no third-party JavaScript.

## Architecture
See [artifacts/arch/architecture.svg](artifacts/arch/architecture.svg) and [artifacts/arch/ARCHITECTURE.md](artifacts/arch/ARCHITECTURE.md).

The FastAPI backend (`code/src/main.py`, `code/src/api/routes.py`) serves both the static frontend (`code/src/ui/`: plain HTML, CSS and ES modules, no build step) and the `/api/v1/*` REST endpoints on `0.0.0.0:8080`. It coordinates data loading (`code/src/adapters/`), deterministic simulation (`code/src/engine/`), security guardrails (`code/src/guardrails/`), isolated sandbox execution (`code/src/sandbox/`), 15-section reporting (`code/src/reporting/`), and SQLite persistence (`code/src/persistence.py`).

### Repository Structure
- `code/src/models.py` — Shared Pydantic v2 schemas and enums
- `code/src/main.py` & `code/src/api/routes.py` — FastAPI app, static UI serving, and `/api/v1/*` routes
- `code/src/adapters/` — 7-file synthetic loader (`DatasetBundle`) and allowlist-guarded mock REST adapters
- `code/src/engine/` — Pure deterministic simulation engine (`trust`, `graph`, `capacity`, `rto_rpo`, `explain`, `simulate`, `report_plan`)
- `code/src/guardrails/` — `SIMULATION_ONLY`, 4-role RBAC, 4-eyes approval, `RR-SYNTHETIC` watermark, and SHA-256 hash-chained audit log
- `code/src/sandbox/` — Isolated synthetic restore sandbox and SHA-256 / DB integrity validation
- `code/src/reporting/` — Single-workload and 15-section multi-workload report generators (JSON, HTML, Markdown)
- `code/src/persistence.py` — SQLite persistence for simulations, reports, restores, and audit events
- `code/src/ui/` — Static dashboard: `index.html`, `assets/css/app.css`, `assets/fonts/` (self-hosted Source Serif, Sans and Code, SIL OFL 1.1), `assets/js/` (router, API client, SVG charts, one module per page; the simulator plays each run back as a ten-step walkthrough ending on the report, downloadable as PDF, HTML, Markdown, JSON or CSV)
- `code/test/` — Offline unit, property, and E2E API test suites
- `docs/Data and FAQs/` — Organiser-provided synthetic datasets (`data.zip` / `data/`) and FAQ

### Synthetic Dataset
Provided in `docs/Data and FAQs/data.zip`:
- `workloads.csv` (20 workloads across Oracle, SQL Server, Linux, SAP HANA, Windows, Hadoop, Kubernetes, PostgreSQL, Exchange, VMware, Elasticsearch)
- `backup_policies.csv` (20 Gold/Silver/Bronze policies)
- `dependencies.csv` (12 directed dependency edges)
- `recovery_targets.csv` (4 targets across Disk, Object Storage, DR Storage, Isolated Vault)
- `backup_history.csv` (1,683 historical backup jobs linking recovery points to targets)
- `recovery_points.csv` (1,499 recovery points with integrity/malware/immutability attributes)
- `scenarios.json` (5 starter scenarios: `SCN001` Ransomware, `SCN002` Primary DC Failure, `SCN003` Storage Failure, `SCN004` Network Outage, `SCN005` Database Corruption)

## How to run

### Docker (Recommended)
```bash
docker build -t recoverready .
docker run --rm --env-file .env.example -p 8080:8080 recoverready
# Open http://localhost:8080 (UI) or http://localhost:8080/docs (OpenAPI)
```

The example SQLite path is temporary. For retained simulation, restore, and audit records, point `RECOVERREADY_DB_PATH` at a writable mounted volume when deploying the container.

### Run Offline Tests inside Docker
```bash
docker run --rm --network=none recoverready python -m pytest -q -p no:cacheprovider
```

### Local Development
```bash
# 1. Backend
cd code
pip install -r requirements.txt
PYTHONPATH=. uvicorn src.main:app --host 0.0.0.0 --port 8080
# The UI is served at http://localhost:8080 straight from code/src/ui (no build step)

# 2. Tests (from the repository root)
cd ..
python -m pytest code/test -v
```

### Synthetic Exercise Data
The restore smoke test uses tiny files for fast offline checks. To generate reproducible full-size mixed data on a machine with enough disk space, run from `code/`:

```bash
python -m src.sandbox.generate --profile small --total-gb 1 --seed 42 --output-dir ../artifacts/synthetic-small
python -m src.sandbox.generate --profile medium --total-gb 20 --seed 42 --output-dir ../artifacts/synthetic-medium
```

Each output has a SHA-256 manifest, structured account/transaction rows, duplicate and compressible files, a random file, and change-activity markers. Generation refuses to overwrite a nonempty directory. These large exercises are optional and are not run during CI.

### API Endpoints
- `GET /health` — Service health & dataset counts
- `GET /api/v1/roles` — Role-to-permission matrix (the server enforces it on every call)
- `GET /api/v1/workloads`, `/scenarios`, `/targets`, `/dependencies` — Synthetic estate inventory
- `GET /api/v1/recovery-points/{workload_id}?scenario_id=...`, `/backup-history/{workload_id}`
- `POST /api/v1/simulate`, `POST /api/v1/what-if`, `GET /api/v1/simulations`, `GET /api/v1/simulations/{simulation_id}`
- `POST /api/v1/restore`, `POST /api/v1/restore/{restore_id}/approve`, `GET /api/v1/restores`, `GET /api/v1/restore/{restore_id}`, `GET /api/v1/restore/{restore_id}/validation`
- `GET /api/v1/reports/{simulation_id}`, `/reports/{simulation_id}/json`, `/html`, `/markdown`
- `GET /api/v1/reports/{simulation_id}/management/json`, `/management/html`, `/management/markdown` — concise one-page summary
- `GET /api/v1/audit`, `GET /api/v1/audit/verify`
- `GET /api/v1/data-quality` — what the loader fixed or ignored in the dataset (references to missing records, unknown values); each simulation also lists the ones it touches in `data_warnings`

### Resilience engine (fault domains, network, replication, backup chains)

Synthetic overlays sit next to the organisers' files and never change them. Each is versioned, schema-validated and carries its provenance, and any dataset can ship its own copy:

| File | What it adds | Without it |
|---|---|---|
| `infrastructure_overlay.json` | region > data centre > rack > host / SAN / repository > workload, clusters, compute, identity | placement from the scenario's own lists |
| `network_topology.json` | switches, routers, firewalls, gateways, VPN, DNS; links with bandwidth, utilisation, latency, jitter, loss, MTU, availability, shared cable groups, preference, failover | direct links between targets |
| `replication_map.json` | where each replicated point really went, when it completed, status and integrity | replica assumed on the DR target (A10), labelled as an assumption |
| `backup_chains.json` | FULL / INCREMENTAL / LOG chains | every point's chain is `UNKNOWN` (reported, never treated as verified) |

| `third_party_services.json` | external providers (payments, banking API, cloud identity, DNS, email, CDN, monitoring, notifications, certificates) and which workloads need them, with fallbacks | no external dependencies modelled |
| `business_impact.json` | revenue per hour, maximum tolerable downtime, manual workarounds, business priority; business services as capabilities at MINIMUM_VIABLE / DEGRADED / FULLY_OPERATIONAL | no business layer |

**Identity and secrets.** The infrastructure overlay's identity block covers credentials, break-glass, KMS and escrow, and the CA.
- A break-glass credential is trusted only with two distinct authorisers, isolation from the primary vault, and no expiry; its use is reported as audit-logged and revoked after use.
- Compromised or escalated credentials are never trusted.
- A KMS outage or invalid keys block restores of encrypted workloads (`ENCRYPTION_KEYS_UNAVAILABLE`) unless the keys are escrowed.
- Certificate or CA failures fail authentication checks for identity-dependent workloads.

**Platform validation.** File-system, database, PostgreSQL, VM, Kubernetes and application validators each have their own checks. Every check is marked `simulated` unless a live validator ran, and a failed check is never a successful recovery.

**Third-party services.** A provider outage gives `BLOCKED_EXTERNAL` (mandatory, no fallback) or `DEGRADED` (fallback provider, cached data, queued operations, degraded mode); full function returns at the provider's own estimate, and providers are never "restored" by us.

**Business impact.** Each business service reports when it reaches MINIMUM_VIABLE, PARTIAL and FULLY_OPERATIONAL, plus downtime cost and maximum-tolerable-downtime breaches per workload, and a `business_impact` scheduling policy is available. More injectors:
- `identity_failure:<KMS_OUTAGE|INVALID_ENCRYPTION_KEYS|CERTIFICATE_EXPIRED|CA_UNAVAILABLE|PRIVILEGE_ESCALATION|...>`
- `provider_outage`, `api_timeout`, `provider_auth_failure`, `provider_dns_failure`, `provider_tls_error`, `regional_provider_outage`, `vendor_maintenance:<provider>=<minutes>`, `rate_limit`, `provider_degraded`, `data_inconsistency`
- `validation_fail:<workload>=<check>`

`python -m src.adapters.generate_overlays` regenerates the replication map and chain manifest deterministically (seed 42).

**How it changes results.** A failure takes down only what it contains: a rack takes its hosts, SAN, repository and top-of-rack switch; the rest of the region keeps running. Transfers follow a resolved route (route policy, failover delay onto alternates) and share every link fairly. A replica counts only if replication completed before the incident and its integrity held. A broken chain makes a point unrestorable (rule T13). Dependencies have an operational class (A24): blocking ones gate going online, soft ones leave the workload `DEGRADED`, and an identity prerequisite can never be downgraded. Each result adds `fault_domains` (failed roots, propagation, common-mode risks), `network_assessment`, `replication_summary`, per-workload `route`, `replica`, `integrity_dimensions` (point, chain, repository and restore validation, kept separate) and `readiness`, and an ordered `events` log.

**Reusable failure injectors** work as `condition_flags` on a request or as `failure_injections` in a scenario:
- Network outages: `link_down`, `node_down`, `gateway_failure`, `vpn_failure`, `firewall_deny`, `routing_misconfig`, `mtu_mismatch`, `connection_timeout`, `tls_failure`, `region_partition:A|B`, `dns_outage`.
- Network degradation: `bandwidth_reduction`, `saturation`, `latency_spike`, `jitter`, `packet_loss`, `intermittent`, `cross_region_congestion`, and timed `link_outage:<link>=<from>-<to>`.
- Replication: `replication_lag`, `replication_failed`, `replica_corrupt`, `replication_credentials_unavailable`.
- Backup chains: `chain_member_missing`, `chain_member_corrupt`, `log_gap`.
- Infrastructure and dependencies: `component_down`, `dependency_class:<dependency>=<class>`.

Any dataset in the organisers' 7-file format can be loaded with `RECOVERREADY_DATA_DIR` (folder or zip). A file that can't be used returns `422` with every bad cell named as file, row and column. Errors are always JSON with a `detail` field: `400` for a request that makes no sense, `404` for an unknown ID in the URL, `422` for schema failures or an unusable dataset, and `500` (with a reference, never a traceback) for anything unexpected. The extended scenarios SCN006–013 (see `docs/SCENARIO_CATALOG.md`) are only offered on the organisers' workload inventory.

## Tech stack
- **Frontend:** HTML, CSS and native ES modules; hand-written SVG charts; no framework, bundler or npm dependencies
- **Backend:** Python 3.12, FastAPI, Pydantic v2, Uvicorn, NetworkX, Pandas
- **Database:** SQLite (`code/src/persistence.py`)
- **Testing & Tooling:** Pytest, Hypothesis, HTTPX, Ruff, Docker (single Python stage)

## Security
- **Non-Production Only:** `SIMULATION_ONLY=true` is enforced across adapters, engine, API routes, and sandbox restores. Secrets/config come from environment variables (see `.env.example`); no production endpoints exist.
- **Guardrails:** 4-role permission checks (`Viewer`, `AppOwner`, `BackupEngineer`, `RecoveryApprover`), four-eyes approval for controlled restores, idempotency keys, `RR-SYNTHETIC` payload watermarking, endpoint host allowlisting, and a SHA-256 hash-chained audit trail. The default `RECOVERREADY_AUTH_MODE=demo` uses self-selected identities for the synthetic UI. For actor-bound API access set `RECOVERREADY_AUTH_MODE=token` and provide `RECOVERREADY_ACTOR_TOKENS_JSON` as a secret environment value mapping each actor to a role and random token; clients send `Authorization: Bearer <token>`. Token mode does not turn this prototype into a production identity system.
- **Limitations:** Transfer and restore timings are modeled estimates (`P50`/`P90` ranges via Monte Carlo), not measured production timings; `MockBackupPlatformAdapter`, `MockCmdbAdapter`, and `MockTicketingAdapter` simulate external enterprise integrations; Restic CLI runs only when the `restic` binary is present on `PATH`, otherwise falling back to the isolated Python synthetic sandbox.

## Team
- [khushi-sharma2506](https://github.com/khushi-sharma2506): Backend API & Pydantic Shared Contract
- [swordboom](https://github.com/swordboom): Data Adapters, Security Guardrails & Full-Stack Integration
- [mrinalg297](https://github.com/mrinalg297): Deterministic Simulation Engine
- [Ahsan47-HQ](https://github.com/Ahsan47-HQ): Docker, Sandbox Restores, Reporting & Offline Tests
- [Tashya924](https://github.com/Tashya924): Frontend & Presentation
