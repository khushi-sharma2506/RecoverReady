"""Four-eyes restore flow exactly as the UI drives it (X-Role/X-Actor headers, requested_by/role bodies)."""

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

client = TestClient(app)
OP = {"X-Role": "BackupEngineer", "X-Actor": "operator.one"}
AP = {"X-Role": "RecoveryApprover", "X-Actor": "approver.one"}


@pytest.fixture(autouse=True)
def isolated_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RECOVERREADY_DB_PATH", str(tmp_path / "four_eyes.db"))
    for name in ("_STORE", "_AUDIT_LOG", "_TICKETING"):
        setattr(api_routes, name, None)
    yield
    for name in ("_STORE", "_AUDIT_LOG", "_TICKETING"):
        setattr(api_routes, name, None)


def _selection() -> tuple[str, str, str]:
    """A workload/point/target the simulation itself recommends (passes the isolation guardrail)."""
    plans = client.post("/api/v1/simulate", json={"scenario_id": "SCN001"}, headers=OP).json()["workload_plans"]
    p = next(x for x in plans if x["selected_recovery_point_id"] and x["selected_target_id"])
    return p["workload_id"], p["selected_recovery_point_id"], p["selected_target_id"]


def _request(headers=OP, actor="operator.one", role="BackupEngineer"):
    wid, rp, tgt = _selection()
    body = {"workload_id": wid, "recovery_point_id": rp, "target_id": tgt, "requested_by": actor,
            "role": role, "scenario_id": "SCN001", "execute_immediately": False}
    return client.post("/api/v1/restore", json=body, headers=headers)


def _decide(rid, actor, role, decision, headers):
    return client.post(f"/api/v1/restore/{rid}/approve", headers=headers,
                       json={"approved_by": actor, "approver_role": role, "decision": decision})


def test_operator_request_is_pending_and_operator_cannot_approve():
    res = _request()
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "PENDING_APPROVAL"
    rid = res.json()["restore_id"]
    assert _decide(rid, "operator.one", "BackupEngineer", "APPROVE", OP).status_code == 403


def test_requester_cannot_approve_own_request_even_with_approver_role():
    rid = _request().json()["restore_id"]
    assert _decide(rid, "operator.one", "RecoveryApprover", "APPROVE", AP).status_code == 403


def test_approver_approves_and_restore_completes_with_hash_match():
    rid = _request().json()["restore_id"]
    res = _decide(rid, "approver.one", "RecoveryApprover", "APPROVE", AP)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "COMPLETED"
    assert res.json()["hash_match"] is True
    # the decision is final
    assert _decide(rid, "approver.one", "RecoveryApprover", "APPROVE", AP).status_code == 409


def test_approver_reject_ends_in_rejected():
    rid = _request().json()["restore_id"]
    res = _decide(rid, "approver.one", "RecoveryApprover", "REJECT", AP)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "REJECTED"


def test_approver_cannot_request_restore():
    res = _request(headers=AP, actor="approver.one", role="RecoveryApprover")
    assert res.status_code == 403, res.text
