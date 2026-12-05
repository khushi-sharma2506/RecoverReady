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
- **Isolated Controlled Restore Sandbox:** Enforces four-eyes approval (`requested_by != approved_by`), restores synthetic file and SQLite database payloads inside an isolated temporary clean-room (with Restic CLI support when available), and verifies SHA-256 manifests and DB row integrity.
- **15-Section Reports & Audit Trail:** Generates downloadable JSON, HTML, and Markdown reports persisted in SQLite alongside a SHA-256 hash-chained audit log.
- **Interactive Enterprise Dashboard:** 9-screen React + TypeScript UI featuring Recharts analytics, Gantt-style schedule breakdown, and React Flow dependency exploration.

## Architecture
See [artifacts/arch/architecture.svg](artifacts/arch/architecture.svg) and [artifacts/arch/ARCHITECTURE.md](artifacts/arch/ARCHITECTURE.md).

The FastAPI backend (`code/src/main.py`, `code/src/api/routes.py`) serves both the compiled React frontend (`code/src/ui/dist/`) and the `/api/v1/*` REST endpoints on `0.0.0.0:8080`. It coordinates data loading (`code/src/adapters/`), deterministic simulation (`code/src/engine/`), security guardrails (`code/src/guardrails/`), isolated sandbox execution (`code/src/sandbox/`), 15-section reporting (`code/src/reporting/`), and SQLite persistence (`code/src/persistence.py`).

### Repository Structure
- `code/src/models.py` — Shared Pydantic v2 schemas and enums
- `code/src/main.py` & `code/src/api/routes.py` — FastAPI app, static UI serving, and `/api/v1/*` routes
- `code/src/adapters/` — 7-file synthetic loader (`DatasetBundle`) and allowlist-guarded mock REST adapters
- `code/src/engine/` — Pure deterministic simulation engine (`trust`, `graph`, `capacity`, `rto_rpo`, `explain`, `simulate`, `report_plan`)
- `code/src/guardrails/` — `SIMULATION_ONLY`, 4-role RBAC, 4-eyes approval, `RR-SYNTHETIC` watermark, and SHA-256 hash-chained audit log
- `code/src/sandbox/` — Isolated synthetic restore sandbox and SHA-256 / DB integrity validation
- `code/src/reporting/` — Single-workload and 15-section multi-workload report generators (JSON, HTML, Markdown)
- `code/src/persistence.py` — SQLite persistence for simulations, reports, restores, and audit events
- `code/src/ui/` — React + TypeScript + Vite + React Flow + Recharts dashboard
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

### Run Offline Tests inside Docker
```bash
docker run --rm --network=none recoverready python -m pytest -q -p no:cacheprovider
```

### Local Development
```bash
# 1. Backend
cd code
pip install -r requirements.txt
cd src/ui && npm install && npm run build && cd ../..
PYTHONPATH=. uvicorn src.main:app --host 0.0.0.0 --port 8080

# 2. Frontend dev server (optional hot reload on :5173)
cd code/src/ui && npm run dev

# 3. Tests
python -m pytest code/test -v
```

### API Endpoints
- `GET /health` — Service health & dataset counts
- `GET /api/v1/workloads`, `/scenarios`, `/targets`, `/dependencies` — Synthetic estate inventory
- `GET /api/v1/recovery-points/{workload_id}?scenario_id=...`, `/backup-history/{workload_id}`
- `POST /api/v1/simulate`, `POST /api/v1/what-if`, `GET /api/v1/simulations`, `GET /api/v1/simulations/{simulation_id}`
- `POST /api/v1/restore`, `POST /api/v1/restore/{restore_id}/approve`, `GET /api/v1/restores`, `GET /api/v1/restore/{restore_id}`, `GET /api/v1/restore/{restore_id}/validation`
- `GET /api/v1/reports/{simulation_id}`, `/reports/{simulation_id}/json`, `/html`, `/markdown`
- `GET /api/v1/audit`, `GET /api/v1/audit/verify`

## Tech stack
- **Frontend:** React 18, TypeScript, Vite, React Flow (`@xyflow/react`), Recharts, Lucide Icons
- **Backend:** Python 3.12, FastAPI, Pydantic v2, Uvicorn, NetworkX, Pandas
- **Database:** SQLite (`code/src/persistence.py`)
- **Testing & Tooling:** Pytest, Hypothesis, HTTPX, Ruff, Docker (multi-stage Node + Python)

## Security
- **Non-Production Only:** `SIMULATION_ONLY=true` is enforced fail-closed across adapters, engine, API routes, and sandbox restores. Secrets/config come strictly from environment variables (see `.env.example`); no credentials or production endpoints exist.
- **Guardrails:** 4-role RBAC (`Viewer`, `AppOwner`, `BackupEngineer`, `RecoveryApprover`), four-eyes approval for controlled restores, idempotency keys, `RR-SYNTHETIC` payload watermarking, endpoint host allowlisting, and a SHA-256 hash-chained append-only audit trail.
- **Limitations:** Transfer and restore timings are modeled estimates (`P50`/`P90` ranges via Monte Carlo), not measured production timings; `MockBackupPlatformAdapter`, `MockCmdbAdapter`, and `MockTicketingAdapter` simulate external enterprise integrations; Restic CLI runs only when the `restic` binary is present on `PATH`, otherwise falling back to the isolated Python synthetic sandbox.

## Team
- [khushi-sharma2506](https://github.com/khushi-sharma2506): Backend API & Pydantic Shared Contract
- [swordboom](https://github.com/swordboom): Data Adapters, Security Guardrails & Full-Stack Integration
- [mrinalg297](https://github.com/mrinalg297): Deterministic Simulation Engine
- [Ahsan47-HQ](https://github.com/Ahsan47-HQ): Docker, Sandbox Restores, Reporting & Offline Tests
- [Tashya924](https://github.com/Tashya924): Frontend & Presentation
