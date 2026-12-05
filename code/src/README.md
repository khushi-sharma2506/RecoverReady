# RecoverReady Source Modules (`code/src/`)

- `models.py`: Shared Pydantic v2 request/response and domain models.
- `main.py`: FastAPI entrypoint, security headers (CSP, nosniff, frame denial), opt-in CORS via `RECOVERREADY_CORS_ORIGINS`, `/health`, OpenAPI `/docs`, and static UI serving from `ui/`.
- `persistence.py`: Thread-safe SQLite store for simulation runs, reports, restore evidence, and audit events.
- `adapters/`: Synthetic 7-file loader (`DatasetBundle`) and allowlist-enforced mock REST adapters (`BackupPlatformAdapter`, `CmdbAdapter`, `TicketingAdapter`).
- `api/`: Versioned `/api/v1/*` FastAPI routes connecting adapters, engine, guardrails, sandbox, reporting, and persistence.
- `engine/`: Pure deterministic simulation engine (`trust`, `graph`, `capacity`, `rto_rpo`, `explain`, `assumptions`, `report_plan`, `simulate`).
- `guardrails/`: `SIMULATION_ONLY=true`, 4-role RBAC, 4-eyes restore approval, `RR-SYNTHETIC` watermark validation, and SHA-256 hash-chained audit log.
- `sandbox/`: Isolated temporary clean-room restore execution (with Restic CLI support when installed) and SHA-256 / SQLite integrity validation.
- `reporting/`: Single-workload and 15-section multi-workload report generators in JSON, HTML, and Markdown.
- `ui/`: static dashboard in plain HTML, CSS and ES modules (no build step), served under a strict CSP. Pages: overview, step-by-step scenario walkthrough with report downloads, what-if lab, backup trust, dependencies, controlled restore, reports and audit trail.
