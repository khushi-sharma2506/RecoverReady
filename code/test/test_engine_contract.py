"""Offline property contracts for the shared API (Person 1 routes + Person 3 engine).

Written against the request and response models in src/models.py: SimulationRequest / WhatIfRequest
in, SimulationResult (one entry per workload in ``workload_plans``) out. These tests skip where
src.main does not exist.
"""

import importlib.util

import pytest


if importlib.util.find_spec("src.main") is None:
    pytest.skip("Shared API and engine have not been integrated", allow_module_level=True)

from hypothesis import given, settings, strategies as st  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from src.main import app  # noqa: E402


client = TestClient(app)


def _result(path: str, payload: dict) -> dict:
    response = client.post(path, json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["simulation_only"] is True
    return body


def _plan(body: dict, workload_id: str = "WL001") -> dict:
    return next(p for p in body["workload_plans"] if p["workload_id"] == workload_id)


def _rto(plan: dict) -> float:
    assert plan["verdict"] != "Blocked", plan["explanation"]
    return float(plan["rto_breakdown"]["total_minutes"])


@given(
    low=st.integers(min_value=20, max_value=800),
    increase=st.integers(min_value=1, max_value=800),
)
@settings(max_examples=25, deadline=None)
def test_more_bandwidth_never_increases_rto(low: int, increase: int):
    common = {"workload_ids": ["WL001"], "scenario_id": "SCN002"}
    first = _plan(_result("/api/v1/what-if", {**common, "bandwidth_mbps_override": low}))
    second = _plan(_result("/api/v1/what-if", {**common, "bandwidth_mbps_override": low + increase}))
    assert _rto(second) <= _rto(first)


def test_corrupted_point_changes_selection():
    common = {"workload_ids": ["WL001"], "scenario_id": "SCN003"}
    chosen = _plan(_result("/api/v1/simulate", common))["selected_recovery_point_id"]
    assert chosen
    changed = _plan(_result("/api/v1/what-if", {**common, "condition_flags": [f"corrupt_point:{chosen}"]}))
    assert changed["selected_recovery_point_id"] != chosen
    assert any(chosen in line and "CORRUPTED" in line for line in changed["rule_trace"])


def test_cycle_blocks_plan():
    # The supplied data already has WL001 depending on WL009. Make WL009 depend on WL001 too.
    body = _result("/api/v1/what-if", {
        "workload_ids": ["WL001"], "scenario_id": "SCN003",
        "condition_flags": ["add_dependency:WL009->WL001"],
    })
    plan = _plan(body)
    assert plan["verdict"] == "Blocked"
    assert ["WL001", "WL009"] in body["circular_dependencies"]
    assert "cycle" in plan["explanation"].lower()
