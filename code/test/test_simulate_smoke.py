"""Every scenario (incl. extended SCN006-013) simulates without error and yields a score and verdict.

Also guards the missing-import regression (NameError on score_simulation/score_workload)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

CODE_DIR = Path(__file__).resolve().parents[1]
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import src.api.routes as api_routes  # noqa: E402
from src.main import app  # noqa: E402
from src.models import Verdict  # noqa: E402

client = TestClient(app)
VERDICTS = {v.value for v in Verdict}


@pytest.fixture(autouse=True)
def isolated_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RECOVERREADY_DB_PATH", str(tmp_path / "smoke.db"))
    for name in ("_STORE", "_AUDIT_LOG", "_TICKETING"):
        setattr(api_routes, name, None)
    yield
    for name in ("_STORE", "_AUDIT_LOG", "_TICKETING"):
        setattr(api_routes, name, None)


def _ids() -> list[str]:
    items = client.get("/api/v1/scenarios", params={"include_extended": "true"}).json()["items"]
    return [s["scenario_id"] for s in items]


def test_scenario_list_is_not_empty_and_unique():
    ids = _ids()
    assert ids and len(ids) == len(set(ids))


def test_simulate_every_scenario_returns_score_and_valid_verdict():
    for sid in _ids():
        res = client.post("/api/v1/simulate", json={"scenario_id": sid})
        assert res.status_code == 200, f"{sid}: {res.status_code} {res.text[:200]}"
        body = res.json()
        assert 0 <= body["reliability_score"]["value"] <= 100, sid
        assert body["workload_plans"], sid
        for plan in body["workload_plans"]:
            assert plan["verdict"] in VERDICTS, (sid, plan["verdict"])
