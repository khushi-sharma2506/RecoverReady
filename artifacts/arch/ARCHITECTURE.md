# RecoverReady Architecture

![RecoverReady Architecture](architecture.svg)

## Data & Control Flow

```mermaid
flowchart TD
    UI["React + TypeScript Dashboard (code/src/ui)"] -->|HTTP/JSON| API["FastAPI REST Layer (code/src/api/routes.py)"]
    API --> GRD["Guardrails: SIMULATION_ONLY, RBAC, 4-Eyes, RR-SYNTHETIC, Audit Chain"]
    API --> ADP["Adapters: 7-File Loader + Mock REST (Backup, CMDB, ITSM)"]
    API --> ENG["Deterministic Simulation Engine (trust, graph, capacity, rto_rpo, explain)"]
    API --> SBX["Controlled Restore Sandbox (clean-room + SHA-256 + SQLite + optional Restic)"]
    API --> REP["15-Section Report Generator (JSON / HTML / Markdown)"]
    API --> DB["SQLite Persistence (simulations, reports, restores, audit_events)"]
    ADP --> DATA["Organiser Synthetic Datasets (docs/Data and FAQs/data.zip)"]
```

## Key Architectural Principles
1. **Engine Independence:** `code/src/engine/` is pure Python + NetworkX over Pydantic models (`code/src/models.py`), completely decoupled from FastAPI and the UI.
2. **Defense-in-Depth Simulation Guardrails:** Every API mutation and restore checks `SIMULATION_ONLY=true`, 4-role RBAC, distinct four-eyes approval (`requested_by != approved_by`), `RR-SYNTHETIC` watermarking, and a tamper-evident SHA-256 hash-chained audit log.
3. **Contention-Aware Modeling:** Multiple workloads sharing a target split target bandwidth and compete for `concurrent_recoveries` slots; dependency prerequisites delay downstream go-online times.
