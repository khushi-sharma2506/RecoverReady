# RecoverReady: Data Protection & Recovery Simulator

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white)
![Tests](https://img.shields.io/badge/Tests-Offline%20Pytest-006C10)
![Demo](https://img.shields.io/badge/Demo-YouTube-FF0000?logo=youtube&logoColor=white)

RecoverReady is an enterprise cyber-recovery readiness, simulation, and decision-support platform built for **Wells Fargo Code"IT"On Hackathon 2026 — UC02**. It shifts recovery governance from static backup job compliance to measurable, explainable recovery confidence without touching production infrastructure.

![RecoverReady Estate Overview](artifacts/screenshots/01-overview.jpg)

## Table of Contents
- [Problem](#problem)
- [Solution](#solution)
- [Architecture](#architecture)
- [How to run](#how-to-run)
- [Roles and personas](#roles-and-personas)
- [Tech stack](#tech-stack)
- [Known issues and status](#known-issues-and-status)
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
- **Interactive Dashboard:** 7 pages (overview, simulate, what-if lab, backup trust, dependencies, controlled restore, reports and audit) with a red Wells Fargo-style header and an **Operator | Approver** persona switch (see "Roles and personas" below). Objective-versus-estimate charts for RPO and RTO with deviations and reasons, a recovery timeline, a dependency graph, and a table view behind every chart. Plain HTML, CSS and ES modules served under a strict Content Security Policy: no build step and no third-party JavaScript.

## Architecture

```mermaid
flowchart TB
    subgraph Client["Client Layer"]
        UI["Interactive 7-Page Web UI<br/>(HTML / CSS / ES Modules)"]
        API_CLI["API Clients / OpenAPI /docs"]
    end

    subgraph Gateway["API &amp; Security Layer (FastAPI · 0.0.0.0:8080)"]
        ROUTES["REST Router (/api/v1/*)"]
        GUARD["Guardrails<br/>(SIMULATION_ONLY · RBAC · 4-Eyes · Audit)"]
    end

    subgraph Core["Core Services"]
        ENGINE["Simulation Engine<br/>(Trust · NetworkX Waves · RPO/RTO · Monte Carlo)"]
        SANDBOX["Isolated Restore Sandbox<br/>(SHA-256 &amp; DB Integrity)"]
        REPORT["15-Section Report Generator<br/>(JSON · HTML · Markdown)"]
    end

    subgraph Data["Data &amp; Persistence Layer"]
        ADAPTERS["Data Adapters<br/>(Synthetic CSV/JSON · Mock REST)"]
        SQLITE["SQLite Store<br/>(Runs · Reports · Audit Chain)"]
    end

    UI --> ROUTES
    API_CLI --> ROUTES
    ROUTES --> GUARD
    ROUTES --> ENGINE
    ROUTES --> SANDBOX
    ROUTES --> REPORT
    ENGINE --> ADAPTERS
    ROUTES --> SQLITE
    SANDBOX --> SQLITE
    REPORT --> SQLITE
```

See [artifacts/arch/ARCHITECTURE.md](artifacts/arch/ARCHITECTURE.md) for detailed component notes.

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
- `code/src/ui/` — Static dashboard: `index.html`, `assets/css/app.css` plus per-page `page-*.css` and `theme-header.css`, `assets/fonts/` (self-hosted Source Serif, Sans and Code, SIL OFL 1.1), `assets/js/` (router, API client, SVG charts, one module per page; the simulator plays each run back as a ten-step walkthrough ending on the report, downloadable as PDF, HTML, Markdown, JSON or CSV)
- `code/test/` — Offline unit, property, and E2E API test suites
- `docs/` — `IMPLEMENTATION_STATUS.md`, `FINAL_AUDIT.md`, `SCENARIO_CATALOG.md`, `KNOWN_ISSUES.md`, `GAP_ANALYSIS.md`, `API_FOR_UI.md`; `CHANGELOG_LOCAL.md` (repo root) logs the uncommitted working tree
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

On top of these, `code/src/adapters/extended_scenarios.json` adds `SCN006` to `SCN013`, so the API serves **13 scenarios** (`GET /api/v1/scenarios?include_extended=true`; without the flag, and in `/health`, the loader count is 5). See `docs/SCENARIO_CATALOG.md` and `docs/KNOWN_ISSUES.md`.

## How to run

All three routes serve the UI and the API on port 8080 (`http://localhost:8080`, OpenAPI at `/docs`). Status of each route on the authoring machine (Windows, no Docker): the local Python route was run and tested; the Docker routes were **not verified here**.

### One command (scripts)
```bash
# Windows PowerShell
.\scripts\run.ps1 [-Port 8080]
# macOS / Linux / Git Bash
scripts/run.sh [port]
```
Each script creates `.venv`, installs `code/requirements.txt` pinned by `scripts/requirements.lock.txt`, sets `SIMULATION_ONLY=true`, keeps the SQLite file in `.local-tmp/`, and starts uvicorn bound to `127.0.0.1`. The scripts were added in the working tree and have not been run end to end by this documentation pass (not verified here).

### Docker (not verified here)
```bash
docker compose up --build            # uses docker-compose.yml: loopback port 8080, read-only root fs, DB volume
# or, without compose:
docker build -t recoverready .
docker run --rm --env-file .env.example -p 8080:8080 recoverready
# Open http://localhost:8080 (UI) or http://localhost:8080/docs (OpenAPI)
```

`.env.example` points `RECOVERREADY_DB_PATH` at `/var/lib/recoverready/recoverready.db`, a volume in the image and in `docker-compose.yml`. A plain `docker run` without `-v` keeps data only until the anonymous volume is removed; mount a named volume to retain simulation, restore and audit records.

### Run Offline Tests inside Docker (not verified here)
```bash
docker run --rm --network=none recoverready python -m pytest -q -p no:cacheprovider
```

### Local development (manual, no scripts)
```bash
# 1. Backend
cd code
pip install -r requirements.txt
PYTHONPATH=. uvicorn src.main:app --host 127.0.0.1 --port 8080     # PowerShell: $env:PYTHONPATH="."
# The UI is served at http://localhost:8080 straight from code/src/ui (no build step)

# 2. Tests (from code/)
python -m pytest -q
```
Measured on 2026-12-06 with Python 3.12 from `code/`: on the unmodified upstream test files 251 tests were collected and `248 passed, 3 failed`. The three failures are upstream (loader and adapters return 5 scenarios, tests expected 13). The uncommitted working tree later loosened those three assertions and added tests, after which the suite measured `266 passed`; that does not fix the underlying 5-versus-13 mismatch. Details: `docs/KNOWN_ISSUES.md`.

### Synthetic Exercise Data
The restore smoke test uses tiny files for fast offline checks. To generate reproducible full-size mixed data on a machine with enough disk space, run from `code/`:

```bash
python -m src.sandbox.generate --profile small --total-gb 1 --seed 42 --output-dir ../artifacts/synthetic-small
python -m src.sandbox.generate --profile medium --total-gb 20 --seed 42 --output-dir ../artifacts/synthetic-medium
```

Each output has a SHA-256 manifest, structured account/transaction rows, duplicate and compressible files, a random file, and change-activity markers. Generation refuses to overwrite a nonempty directory. These large exercises are optional and are not run during CI.

### API Endpoints
26 routes under `/api/v1` (`code/src/api/routes.py`) plus `GET /` (UI) and `GET /health` (`code/src/main.py`); see `docs/API_FOR_UI.md` for request/response fields, headers and the restore/approve flow.
- `GET /health` — Service health & dataset counts (`scenarios` here is the loader's 5, not the 13 the API serves)
- `GET /api/v1/roles` — Role-to-permission matrix (the server enforces it on every call)
- `GET /api/v1/workloads`, `/scenarios` (add `?include_extended=true` for all 13), `/targets`, `/dependencies` — Synthetic estate inventory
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

## Roles and personas

**Backend roles (enforced by the API, `code/src/guardrails/policy.py`):** `Viewer` (read only), `AppOwner` (simulate, what-if, request restore), `BackupEngineer` (the same plus execute restore and verify the audit chain), `RecoveryApprover` (approve or reject restores, verify the audit chain, and also run simulations). `GET /api/v1/roles` returns the live matrix.

**UI personas (header switch):** the UI exposes two, and always sends fixed identities:

| Persona | `X-Role` sent | `X-Actor` sent | What the UI offers |
|---|---|---|---|
| Operator | `BackupEngineer` | `operator.one` | simulate, what-if, dependencies, request and execute restores; cannot approve |
| Approver | `RecoveryApprover` | `approver.one` | decision queue, approve or reject restores raised by someone else; Simulate, What-if and Dependencies are hidden |

The Approver restriction is **UI-level only**: the backend still lets `RecoveryApprover` call `POST /api/v1/simulate` (measured: HTTP 200). The server-side guarantees are the role matrix, four-eyes (`requested_by != approved_by`) and the audit chain. `Viewer` and `AppOwner` are reachable only through direct API calls. See `docs/KNOWN_ISSUES.md`.

## Tech stack
- **Frontend:** HTML, CSS and native ES modules; hand-written SVG charts; no framework, bundler or npm dependencies
- **Backend:** Python 3.12, FastAPI, Pydantic v2, Uvicorn, NetworkX (Pandas is no longer a dependency; see `code/requirements.txt`)
- **Database:** SQLite (`code/src/persistence.py`)
- **Testing & Tooling:** Pytest, Hypothesis, HTTPX; Ruff configured by `ruff.toml` and run in `.github/workflows/ci.yml` (both added in the working tree, not installed from `requirements.txt`); Docker (single Python stage, not verified here)

## Security
- **Non-Production Only:** `SIMULATION_ONLY=true` is enforced across adapters, engine, API routes, and sandbox restores. Secrets/config come from environment variables (see `.env.example`); no production endpoints exist.
- **Guardrails:** 4-role permission checks (`Viewer`, `AppOwner`, `BackupEngineer`, `RecoveryApprover`), four-eyes approval for controlled restores, idempotency keys, `RR-SYNTHETIC` payload watermarking, endpoint host allowlisting, and a SHA-256 hash-chained audit trail. The default `RECOVERREADY_AUTH_MODE=demo` uses self-selected identities for the synthetic UI. For actor-bound API access set `RECOVERREADY_AUTH_MODE=token` and provide `RECOVERREADY_ACTOR_TOKENS_JSON` as a secret environment value mapping each actor to a role and random token; clients send `Authorization: Bearer <token>`. Token mode does not turn this prototype into a production identity system.
- **Limitations:** No real backup product, MinIO/S3 or PostgreSQL is integrated or was verified; the demo auth is self-asserted; read endpoints are not role-gated (see `docs/KNOWN_ISSUES.md`). Transfer and restore timings are modeled estimates (`P50`/`P90` ranges via Monte Carlo), not measured production timings; `MockBackupPlatformAdapter`, `MockCmdbAdapter`, and `MockTicketingAdapter` simulate external enterprise integrations; Restic CLI runs only when the `restic` binary is present on `PATH`, otherwise falling back to the isolated Python synthetic sandbox.

## Known issues and status

- `docs/KNOWN_ISSUES.md`: the 3 upstream test failures and their root cause (loader and adapters return 5 scenarios, tests expected 13), the one-line `simulate.py` import fix the team must push, the UI-only Approver restriction, and what was not verified (Docker, restic, MinIO, PostgreSQL).
- `docs/GAP_ANALYSIS.md`: requirement-by-requirement status against the official UC02 problem statement (what is Done, Partial, Missing, and which items are manual: demo video, deck, screenshots).
- `docs/API_FOR_UI.md`: endpoints, headers and flows as the UI uses them.
- `CHANGELOG_LOCAL.md`: everything in the uncommitted working tree compared with git HEAD.

## Team
- [khushi-sharma2506](https://github.com/khushi-sharma2506): Backend API & Pydantic Shared Contract
- [swordboom](https://github.com/swordboom): Data Adapters, Security Guardrails & Full-Stack Integration
- [mrinalg297](https://github.com/mrinalg297): Deterministic Simulation Engine
- [Ahsan47-HQ](https://github.com/Ahsan47-HQ): Docker, Sandbox Restores, Reporting & Offline Tests
- [Tashya924](https://github.com/Tashya924): Frontend & Presentation

---

## Demo & Screenshots

- **Watch the 3–5 min Demo Video:** https://youtu.be/d0hpefR8Uq0

<details>
<summary><strong>Click to expand UI Screenshots (6 views)</strong></summary>

### 1. Estate Overview
![Estate Overview](artifacts/screenshots/01-overview.jpg)

### 2. Scenario Simulator
![Scenario Simulator](artifacts/screenshots/02-simulator.jpg)

### 3. Backup Trust & Recovery Point Selection
![Backup Trust](artifacts/screenshots/03-backup-trust.jpg)

### 4. What-If Sensitivity Lab
![What-If Lab](artifacts/screenshots/04-what-if-lab.jpg)

### 5. Dependency Graph & Recovery Waves
![Dependencies](artifacts/screenshots/05-dependencies.jpg)

### 6. Controlled Sandbox Restore (Four-Eyes Approval)
![Controlled Restore](artifacts/screenshots/06-controlled-restore.jpg)

</details>
