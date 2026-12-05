"""RecoverReady simulation engine: pure functions over the shared models in src.models.

Typical use from the API:

    from src.engine import load_dataset, run_simulation
    result = run_simulation(load_dataset(), SimulationRequest(scenario_id="SCN001"))

    run = run_engine(load_dataset(), SimulationRequest(scenario_id="SCN001"))
    plan = report_plan(run, "WL003")   # one workload, in the shape src.reporting reads
"""
from .assumptions import DEFAULT_ASSUMPTIONS, Assumptions
from .dataset import Dataset, dataset_from_bundle, load_dataset
from .report_plan import report_plan, report_plans
from .simulate import (
    RestoreAssessment,
    assess_restore_point,
    classify_points_for_workload,
    compare_results,
    run_engine,
    run_simulation,
)

__all__ = [
    "Assumptions",
    "DEFAULT_ASSUMPTIONS",
    "Dataset",
    "load_dataset",
    "dataset_from_bundle",
    "run_engine",
    "run_simulation",
    "compare_results",
    "assess_restore_point",
    "RestoreAssessment",
    "classify_points_for_workload",
    "report_plan",
    "report_plans",
]
