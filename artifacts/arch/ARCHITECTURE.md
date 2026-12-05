# RecoverReady Architecture

![RecoverReady Architecture](architecture.svg)

## Data & Control Flow

```mermaid
flowchart TD
    UI["Static Web UI: HTML/CSS + vanilla ES modules, no build step (code/src/ui)"] -->|HTTP/JSON| API["FastAPI REST Layer (code/src/main.py + code/src/api/routes.py)"]
    API --> GRD["Guardrails: SIMULATION_ONLY, RBAC, 4-Eyes, RR-SYNTHETIC, Audit Chain, optional token auth"]
    API --> ADP["Adapters: 7-File Loader + Mock REST (Backup, CMDB, ITSM)"]
    API --> ENG["Deterministic Simulation Engine (trust, graph, capacity, rto_rpo, explain, validate)"]
    API --> SBX["Controlled Restore Sandbox (clean-room + SHA-256 + SQLite + optional Restic)"]
    API --> REP["Reports: 15-section technical + management summary (JSON / HTML / Markdown)"]
    API --> DB["SQLite Persistence (simulations, reports, restores, audit_events)"]
    ADP -->|dataset| ENG
    ADP --> DATA["Organiser Synthetic Datasets (docs/Data and FAQs/data or data.zip; any 7-file dataset via RECOVERREADY_DATA_DIR)"]
    API --> EXT["Extended scenario pack SCN006-SCN013 (adapters/extended_scenarios.json), appended in api/routes.py"]
    GRD -->|audit_events| DB
```

The UI is served by FastAPI itself (`/` and `/assets`) under a strict Content-Security-Policy: no third-party JavaScript, hand-built SVG charts with table views, self-hosted fonts, and report exports as PDF (print), HTML, Markdown, JSON and CSV.

## Key Architectural Principles
1. **Engine Independence:** `code/src/engine/` is pure Python + NetworkX over Pydantic models (`code/src/models.py`), completely decoupled from FastAPI and the UI.
2. **Defense-in-Depth Simulation Guardrails:** Every API mutation and restore checks `SIMULATION_ONLY=true`, 4-role RBAC, distinct four-eyes approval (`requested_by != approved_by`), `RR-SYNTHETIC` watermarking, and a tamper-evident SHA-256 hash-chained audit log.
3. **Contention-Aware Modeling:** Multiple workloads sharing a target split target bandwidth and compete for `concurrent_recoveries` slots; dependency prerequisites delay downstream go-online times.

## Measured facts (checked 2026-12-06)

- **UI technology:** plain HTML, CSS and native ES modules under `code/src/ui/`, served by FastAPI at `/` and `/assets`. There is no React, no TypeScript, no Node build and no third-party JavaScript or CDN. Charts are hand-written SVG.
- **UI pages (7):** Overview, Simulate (10-step walkthrough ending on the report), What-if lab, Backup trust, Dependencies, Controlled restore, Reports and audit. The header has an Operator | Approver persona switch.
- **Roles:** the backend has four roles (`Viewer`, `AppOwner`, `BackupEngineer`, `RecoveryApprover`) enforced in `code/src/guardrails/policy.py`. The UI exposes two personas: Operator sends `BackupEngineer` as actor `operator.one`, Approver sends `RecoveryApprover` as actor `approver.one`. Hiding Simulate, What-if and Dependencies from the Approver is a UI-level restriction; the backend `RecoveryApprover` role still holds `run_simulation`.
- **API surface:** 26 routes under `/api/v1` (`code/src/api/routes.py`) plus `GET /` and `GET /health` (`code/src/main.py`). Field-level detail: `docs/API_FOR_UI.md`.
- **Scenarios:** the loader and mock adapter return the organiser's 5 (SCN001 to SCN005). The 8 extended scenarios (SCN006 to SCN013) are appended only inside `code/src/api/routes.py` (`get_catalog_dataset()` and `GET /scenarios?include_extended=true`), giving 13 through the API. This split is the root cause of 3 failing upstream tests; see `docs/KNOWN_ISSUES.md`.
- **Persistence:** SQLite at `RECOVERREADY_DB_PATH`; the audit chain is rebuilt from the database on start.
- **Not integrated:** no real backup product, MinIO/S3 or PostgreSQL client; the restic path in the sandbox is optional and was not verified on the authoring machine. All integrations are mocks over synthetic files.
- **Deployment artefacts:** `Dockerfile` and `docker-compose.yml` (not built or run on the authoring machine); `scripts/run.ps1` and `scripts/run.sh` for a local run.
