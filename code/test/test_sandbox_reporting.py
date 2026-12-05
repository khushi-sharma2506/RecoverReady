"""Person 4 tests: restore proof and report generation, with no network needed."""

import json

import pytest
from pydantic import ValidationError

from src.adapters import load_all_datasets
from src.engine import dataset_from_bundle, report_plans, run_engine
from src.models import SimulationRequest
from src.reporting import generate_reports, generate_simulation_reports
from src.sandbox import run_controlled_restores
from src.sandbox.generator import generate_synthetic_dataset, verify_synthetic_dataset


PLAN = {
    "status": "AT_RISK", "workload_id": "WL001", "scenario_id": "SCN001",
    "selected_recovery_point_id": "RP00002", "target_id": "TGT004",
    "rpo_met": False, "rto_met": True, "data_loss_minutes": 1440.0,
    "timing": {"estimated_rto_minutes": 55.0},
    "reasons": ["RPO exceeded"],
    "corrective_actions": ["Increase backup frequency"],
    "recovery_sequence": ["WL009", "WL001"],
    "assumptions": ["Synthetic simulation only"],
}


def test_file_and_db_restore_evidence(tmp_path):
    evidence = run_controlled_restores(tmp_path)
    assert evidence["all_passed"]
    assert evidence["file_share"]["expected_file_count"] == 3
    assert evidence["file_share"]["source_sha256_manifest"] == evidence["file_share"]["sha256_manifest"]
    assert evidence["file_share"]["sha256_manifest"] == evidence["file_share"]["restored_sha256_manifest"]
    assert evidence["database"]["expected_row_count"] == evidence["database"]["restored_row_count"] == 3
    assert evidence["database"]["expected_rows_sha256"] == evidence["database"]["restored_rows_sha256"]
    assert evidence["file_share"]["duration_ms"] >= 0
    assert evidence["database"]["duration_ms"] >= 0
    assert json.loads((tmp_path / "controlled_restores.json").read_text())["all_passed"]


def test_reports_have_six_formats_and_evidence():
    evidence = run_controlled_restores()
    reports = generate_reports(PLAN, evidence)
    assert set(reports) == {
        "technical_json", "technical_markdown", "technical_html",
        "management_json", "management_markdown", "management_html",
    }
    assert reports["technical_json"]["plan"] == PLAN
    assert reports["technical_json"]["controlled_restores"]["all_passed"]
    assert reports["management_json"]["corrective_actions"] == ["Increase backup frequency"]
    assert "RPO exceeded" in reports["management_markdown"]
    assert "<html" in reports["management_html"]


def test_report_escapes_user_controlled_text():
    plan = {**PLAN, "reasons": ["<script>alert(1)</script>"], "data_loss_minutes": "<b>bad</b>"}
    html = generate_reports(plan)["management_html"]
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "<b>bad</b>" not in html


def test_multi_workload_management_summary_is_separate_and_compact():
    dataset = dataset_from_bundle(load_all_datasets())
    run = run_engine(dataset, SimulationRequest(scenario_id="SCN002"))
    reports = generate_simulation_reports(
        run.to_result(), dataset.scenarios["SCN002"], report_plans(run)
    )
    assert len(reports["technical_json"]["sections"]) == 15
    assert reports["management_markdown"] != reports["technical_markdown"]
    assert reports["management_html"] != reports["technical_html"]
    assert len(reports["management_markdown"]) < 2500
    assert "@page{size:A4" in reports["management_html"]
    assert reports["management_json"]["affected_workloads_count"] == 8
    assert reports["management_json"]["reliability_score"]["value"] == run.to_result().reliability_score.value
    assert reports["technical_json"]["sections"]["1_executive_summary"]["reliability_score"]["value"] == run.to_result().reliability_score.value
    assert "readiness index" in reports["management_markdown"]
    assert "/100" in reports["management_html"]


def test_multi_workload_report_includes_what_if_comparison():
    dataset = dataset_from_bundle(load_all_datasets())
    run = run_engine(dataset, SimulationRequest(scenario_id="SCN002"))
    result = run.to_result().model_dump(mode="json")
    result["comparison"] = {"summary": "Bandwidth improved recovery time", "baseline_simulation_id": "SIM-BASE"}
    reports = generate_simulation_reports(result, dataset.scenarios["SCN002"], report_plans(run))
    assert reports["technical_json"]["sections"]["13_what_if_recommendations"]["comparison"]["baseline_simulation_id"] == "SIM-BASE"
    assert "Bandwidth improved recovery time" in reports["management_markdown"]


def test_shared_contract_models_are_frozen():
    workload = load_all_datasets().workloads[0]
    with pytest.raises(ValidationError):
        workload.workload_name = "changed"


def test_reproducible_synthetic_payload_and_manifest(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    one = generate_synthetic_dataset(first, total_mb=1, seed=19)
    two = generate_synthetic_dataset(second, total_mb=1, seed=19)
    assert one["payload_bytes"] == 1024 * 1024
    assert {k: v["sha256"] for k, v in one["files"].items()} == {
        k: v["sha256"] for k, v in two["files"].items()
    }
    assert one["files"]["duplicate-a.bin"]["sha256"] == one["files"]["duplicate-b.bin"]["sha256"]
    assert verify_synthetic_dataset(first)["verified"]
    (first / "unexpected.txt").write_text("unexpected", encoding="utf-8")
    with pytest.raises(ValueError, match="inventory"):
        verify_synthetic_dataset(first)
    (first / "unexpected.txt").unlink()
    with (first / "transactions.csv").open("a", encoding="utf-8") as stream:
        stream.write("501,9999,12.00\n")
    with pytest.raises(ValueError, match="Manifest mismatch"):
        verify_synthetic_dataset(first)
