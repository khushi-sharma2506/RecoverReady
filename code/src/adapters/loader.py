"""CSV and JSON dataset loader for RecoverReady synthetic data."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from src.engine.dataset import DatasetError, parse_tables, read_raw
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
DEFAULT_DATA_ZIP = REPO_ROOT / "docs" / "Data and FAQs" / "data.zip"


def _resolve_default_data_source() -> Path:
    """Locate the synthetic dataset directory or data.zip across repo and Docker layouts."""
    here = Path(__file__).resolve()
    candidates = [
        here.parents[3] / "docs" / "Data and FAQs" / "data",
        here.parents[2] / "docs" / "Data and FAQs" / "data",
        Path.cwd() / "docs" / "Data and FAQs" / "data",
        here.parents[3] / "docs" / "Data and FAQs" / "data.zip",
        here.parents[2] / "docs" / "Data and FAQs" / "data.zip",
        Path.cwd() / "docs" / "Data and FAQs" / "data.zip",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
        # A folder only counts if it really holds the files; also accept the zip's own data/ layout
        # one level down, so a stray or half-extracted folder can't hide data.zip.
        for folder in (candidate, candidate / "data"):
            if folder.is_dir() and all((folder / name).is_file() for name in EXPECTED_DATASET_FILES):
                return folder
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


# One error type for unusable data, whichever loader hit it; the message names file, row and column.
DatasetLoadError = DatasetError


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
    warnings: List[str] = field(default_factory=list)  # data-quality notes (see parse_tables)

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


def load_extended_scenarios(path: Optional[Path] = None) -> List[Scenario]:
    """Load extended scenario packs (SCN006-SCN011) without modifying organiser datasets."""
    resolved = path if path is not None else Path(__file__).resolve().with_name("extended_scenarios.json")
    if not resolved.is_file():
        return []
    with resolved.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    return [Scenario.model_validate(item) for item in raw]


# Workload inventory (id|name|platform|size) of the organisers' data. The extended pack names their
# workload IDs, so it is only offered on that inventory: on any other dataset the same IDs mean
# different workloads and the pack would give confident, wrong verdicts.
ORGANISER_INVENTORY_SHA256 = "e48ad72a56b6ddb30293403ae935c9696556827ac863a5cc1088ae6434b316d9"


def inventory_hash(workloads: Iterable[Workload]) -> str:
    rows = sorted(f"{w.workload_id}|{w.workload_name}|{w.platform}|{w.data_size_gb:g}" for w in workloads)
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


def extended_scenarios_for(workloads: Iterable[Workload]) -> List[Scenario]:
    """The extended pack, but only when the loaded workloads are the organisers' ones."""
    return load_extended_scenarios() if inventory_hash(workloads) == ORGANISER_INVENTORY_SHA256 else []


def load_all_datasets(data_dir: Optional[Path] = None) -> DatasetBundle:
    """Load all 7 synthetic RecoverReady files into a validated DatasetBundle."""
    if data_dir is not None:
        resolved = Path(data_dir)
    elif os.getenv("RECOVERREADY_DATA_DIR"):
        resolved = Path(os.environ["RECOVERREADY_DATA_DIR"])
    elif os.getenv("APP_DATA_DIR") and Path(os.environ["APP_DATA_DIR"]).exists():
        resolved = Path(os.environ["APP_DATA_DIR"])
    else:
        resolved = _resolve_default_data_source()

    tables, warnings = parse_tables(read_raw(resolved))
    return DatasetBundle(
        workloads=tables["workloads.csv"],
        backup_policies=tables["backup_policies.csv"],
        dependencies=tables["dependencies.csv"],
        recovery_targets=tables["recovery_targets.csv"],
        recovery_points=tables["recovery_points.csv"],
        backup_history=tables["backup_history.csv"],
        scenarios=tables["scenarios.json"],
        source_dir=resolved,
        warnings=warnings,
    )
