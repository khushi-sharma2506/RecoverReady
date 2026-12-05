"""Offline property contracts for the shared API once Persons 1 and 3 integrate it.

These tests skip on the isolated Person 4 branch where src.main does not exist.
Once src.main is present, they run as required acceptance tests.
"""

import importlib.util

import pytest


if importlib.util.find_spec("src.main") is None:
    pytest.skip("Shared API and engine have not been integrated", allow_module_level=True)

from hypothesis import given, settings, strategies as st  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from src.main import app  # noqa: E402


client = TestClient(app)


def _plan(path: str, payload: dict) -> dict:
    response = client.post(path, json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    return body.get("result", body)


def _rto(plan: dict) -> float:
    value = plan.get("estimated_rto_minutes")
    if value is None:
        value = (plan.get("timing") or {}).get("estimated_rto_minutes")
    assert value is not None, "The shared contract must expose estimated RTO"
    return float(value)


@given(
    low=st.integers(min_value=20, max_value=800),
    increase=st.integers(min_value=1, max_value=800),
)
@settings(max_examples=25, deadline=None)
def test_more_bandwidth_never_increases_rto(low: int, increase: int):
    common = {"workload_id": "WL001", "scenario_id": "SCN002"}
    first = _plan("/api/v1/what-if", {**common, "bandwidth_mbps": low})
    second = _plan("/api/v1/what-if", {**common, "bandwidth_mbps": low + increase})
    assert _rto(second) <= _rto(first)


def test_corrupted_point_changes_selection():
    common = {"workload_id": "WL001", "scenario_id": "SCN003"}
    original = _plan("/api/v1/simulate", common)
    chosen = original["selected_recovery_point_id"]
    assert chosen
    changed = _plan("/api/v1/what-if", {**common, "corrupted_recovery_point_ids": [chosen]})
    assert changed["selected_recovery_point_id"] != chosen


def test_cycle_blocks_plan():
    # The supplied data already has WL001 -> WL009. Add the reverse dependency.
    plan = _plan("/api/v1/what-if", {
        "workload_id": "WL001", "scenario_id": "SCN003",
        "extra_dependencies": [["WL009", "WL001"]],
    })
    assert plan["status"] == "BLOCKED"
    assert any("cycl" in str(reason).lower() for reason in plan.get("reasons", []))
