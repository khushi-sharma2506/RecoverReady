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
    ADP --> EXT["Extended scenario pack SCN006-SCN011 (adapters/extended_scenarios.json)"]
    GRD -->|audit_events| DB
```

The UI is served by FastAPI itself (`/` and `/assets`) under a strict Content-Security-Policy: no third-party JavaScript, hand-built SVG charts with table views, self-hosted fonts, and report exports as PDF (print), HTML, Markdown, JSON and CSV.

## Key Architectural Principles
1. **Engine Independence:** `code/src/engine/` is pure Python + NetworkX over Pydantic models (`code/src/models.py`), completely decoupled from FastAPI and the UI.
2. **Defense-in-Depth Simulation Guardrails:** Every API mutation and restore checks `SIMULATION_ONLY=true`, 4-role RBAC, distinct four-eyes approval (`requested_by != approved_by`), `RR-SYNTHETIC` watermarking, and a tamper-evident SHA-256 hash-chained audit log.
3. **Contention-Aware Modeling:** Multiple workloads sharing a target split target bandwidth and compete for `concurrent_recoveries` slots; dependency prerequisites delay downstream go-online times.
