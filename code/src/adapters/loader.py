"""CSV and JSON dataset loader for RecoverReady synthetic data."""

from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from src.models import (
    BackupJob,
    BackupPolicy,
    DependencyEdge,
    RecoveryPoint,
    RecoveryTarget,
    Scenario,
    Workload,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATA_DIR = REPO_ROOT / "docs" / "Data and FAQs" / "data"


def _resolve_default_data_dir() -> Path:
    """Locate the synthetic dataset directory across repo and Docker layouts."""
    here = Path(__file__).resolve()
    candidates = [
        here.parents[3] / "docs" / "Data and FAQs" / "data",
        here.parents[2] / "docs" / "Data and FAQs" / "data",
        Path.cwd() / "docs" / "Data and FAQs" / "data",
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return DEFAULT_DATA_DIR

EXPECTED_DATASET_FILES = (
    "workloads.csv",
    "backup_policies.csv",
    "dependencies.csv",
    "recovery_targets.csv",
    "recovery_points.csv",
    "backup_history.csv",
    "scenarios.json",
)


class DatasetLoadError(RuntimeError):
    """Raised when synthetic dataset files are missing or malformed."""


@dataclass(frozen=True)
class DatasetBundle:
    """In-memory typed container holding all 7 RecoverReady synthetic datasets."""

    workloads: List[Workload]
    backup_policies: List[BackupPolicy]
    dependencies: List[DependencyEdge]
    recovery_targets: List[RecoveryTarget]
    recovery_points: List[RecoveryPoint]
    backup_history: List[BackupJob]
    scenarios: List[Scenario]
    source_dir: Path
    watermark: str = "RR-SYNTHETIC"

    _workloads_by_id: Dict[str, Workload] = field(init=False, repr=False)
    _policies_by_workload: Dict[str, BackupPolicy] = field(init=False, repr=False)
    _policies_by_id: Dict[str, BackupPolicy] = field(init=False, repr=False)
    _targets_by_id: Dict[str, RecoveryTarget] = field(init=False, repr=False)
    _jobs_by_id: Dict[str, BackupJob] = field(init=False, repr=False)
    _rps_by_id: Dict[str, RecoveryPoint] = field(init=False, repr=False)
    _rps_by_workload: Dict[str, List[RecoveryPoint]] = field(init=False, repr=False)
    _scenarios_by_id: Dict[str, Scenario] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "_workloads_by_id", {w.workload_id: w for w in self.workloads}
        )
        object.__setattr__(
            self,
            "_policies_by_workload",
            {p.workload_id: p for p in self.backup_policies},
        )
        object.__setattr__(
            self, "_policies_by_id", {p.policy_id: p for p in self.backup_policies}
        )
        object.__setattr__(
            self, "_targets_by_id", {t.target_id: t for t in self.recovery_targets}
        )
        object.__setattr__(
            self, "_jobs_by_id", {j.job_id: j for j in self.backup_history}
        )
        object.__setattr__(
            self, "_rps_by_id", {rp.recovery_point_id: rp for rp in self.recovery_points}
        )
        rps_by_wl: Dict[str, List[RecoveryPoint]] = {}
        for rp in self.recovery_points:
            rps_by_wl.setdefault(rp.workload_id, []).append(rp)
        for wl_id in rps_by_wl:
            rps_by_wl[wl_id].sort(key=lambda item: item.created_time, reverse=True)
        object.__setattr__(self, "_rps_by_workload", rps_by_wl)
        object.__setattr__(
            self, "_scenarios_by_id", {s.scenario_id: s for s in self.scenarios}
        )

    def get_workload(self, workload_id: str) -> Optional[Workload]:
        return self._workloads_by_id.get(workload_id)

    def get_policy_for_workload(self, workload_id: str) -> Optional[BackupPolicy]:
        return self._policies_by_workload.get(workload_id)

    def get_policy(self, policy_id: str) -> Optional[BackupPolicy]:
        return self._policies_by_id.get(policy_id)

    def get_target(self, target_id: str) -> Optional[RecoveryTarget]:
        return self._targets_by_id.get(target_id)

    def get_job(self, job_id: str) -> Optional[BackupJob]:
        return self._jobs_by_id.get(job_id)

    def get_recovery_point(self, recovery_point_id: str) -> Optional[RecoveryPoint]:
        return self._rps_by_id.get(recovery_point_id)

    def get_recovery_points_for_workload(self, workload_id: str) -> List[RecoveryPoint]:
        return list(self._rps_by_workload.get(workload_id, ()))

    def get_scenario(self, scenario_id: str) -> Optional[Scenario]:
        return self._scenarios_by_id.get(scenario_id)

    def resolve_target_for_recovery_point(
        self, recovery_point_id: str
    ) -> Optional[RecoveryTarget]:
        """Resolve storage target for a recovery point via backup_history.job_id."""
        rp = self.get_recovery_point(recovery_point_id)
        if rp is None:
            return None
        job = self.get_job(rp.job_id)
        if job is None:
            return None
        return self.get_target(job.target_id)


def _read_csv_rows(path: Path) -> List[Dict[str, str]]:
    if not path.is_file():
        raise DatasetLoadError(f"Required dataset file not found: {path}")
    with path.open("r", newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def load_workloads(data_dir: Path = DEFAULT_DATA_DIR) -> List[Workload]:
    return [Workload.model_validate(row) for row in _read_csv_rows(data_dir / "workloads.csv")]


def load_backup_policies(data_dir: Path = DEFAULT_DATA_DIR) -> List[BackupPolicy]:
    return [
        BackupPolicy.model_validate(row)
        for row in _read_csv_rows(data_dir / "backup_policies.csv")
    ]


def load_dependencies(data_dir: Path = DEFAULT_DATA_DIR) -> List[DependencyEdge]:
    return [
        DependencyEdge.model_validate(row)
        for row in _read_csv_rows(data_dir / "dependencies.csv")
    ]


def load_recovery_targets(data_dir: Path = DEFAULT_DATA_DIR) -> List[RecoveryTarget]:
    return [
        RecoveryTarget.model_validate(row)
        for row in _read_csv_rows(data_dir / "recovery_targets.csv")
    ]


def load_recovery_points(data_dir: Path = DEFAULT_DATA_DIR) -> List[RecoveryPoint]:
    return [
        RecoveryPoint.model_validate(row)
        for row in _read_csv_rows(data_dir / "recovery_points.csv")
    ]


def load_backup_history(data_dir: Path = DEFAULT_DATA_DIR) -> List[BackupJob]:
    jobs: List[BackupJob] = []
    for row in _read_csv_rows(data_dir / "backup_history.csv"):
        if row.get("error_code") == "":
            row["error_code"] = None
        jobs.append(BackupJob.model_validate(row))
    return jobs


def load_scenarios(data_dir: Path = DEFAULT_DATA_DIR) -> List[Scenario]:
    path = data_dir / "scenarios.json"
    if not path.is_file():
        raise DatasetLoadError(f"Required scenario file not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    if not isinstance(raw, list):
        raise DatasetLoadError(f"Expected JSON array in {path}")
    return [Scenario.model_validate(item) for item in raw]


def load_all_datasets(data_dir: Optional[Path] = None) -> DatasetBundle:
    """Load all 7 synthetic RecoverReady files into a validated DatasetBundle."""
    if data_dir is not None:
        resolved_dir = Path(data_dir)
    elif os.getenv("RECOVERREADY_DATA_DIR"):
        resolved_dir = Path(os.environ["RECOVERREADY_DATA_DIR"])
    else:
        resolved_dir = _resolve_default_data_dir()
    if not resolved_dir.is_dir():
        raise DatasetLoadError(f"Synthetic data directory does not exist: {resolved_dir}")

    missing = [
        name for name in EXPECTED_DATASET_FILES if not (resolved_dir / name).is_file()
    ]
    if missing:
        raise DatasetLoadError(
            f"Missing synthetic dataset files in {resolved_dir}: {', '.join(missing)}"
        )

    return DatasetBundle(
        workloads=load_workloads(resolved_dir),
        backup_policies=load_backup_policies(resolved_dir),
        dependencies=load_dependencies(resolved_dir),
        recovery_targets=load_recovery_targets(resolved_dir),
        recovery_points=load_recovery_points(resolved_dir),
        backup_history=load_backup_history(resolved_dir),
        scenarios=load_scenarios(resolved_dir),
        source_dir=resolved_dir,
    )
