# RecoverReady Test Suite (`code/test/`)

Offline unit, property-based, and end-to-end API tests (no internet access required).

## Running Tests
From the repository root:
```bash
python -m pytest code/test -v
```

Inside the Docker image (offline):
```bash
docker run --rm --network=none recoverready python -m pytest -q -p no:cacheprovider
```

## Coverage
- `code/test/engine/`: Unit and metamorphic tests for trust rules, NetworkX waves/cycles, capacity ledger, RPO/RTO scheduler, Monte Carlo P50/P90, and no-hardcoded-ID verification.
- `code/test/test_engine_contract.py`: Hypothesis property-based API contracts.
- `code/test/test_adapters_guardrails.py`: 7-file dataset loading, REST allowlist checks, `SIMULATION_ONLY`, 4-role RBAC, 4-eyes approval, `RR-SYNTHETIC` watermark, and audit tamper detection.
- `code/test/test_sandbox_reporting.py`: Synthetic file/DB restore proofs and HTML/Markdown/JSON report generation.
- `code/test/test_api_e2e.py`: End-to-end FastAPI integration tests covering inventory, `SCN002` simulation, what-if comparisons, 2-step restore approval, validation evidence, 15-section reports, and audit verification.
