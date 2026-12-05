"""Load the organisers' synthetic data into the shared Pydantic models.

Reads straight out of ``data.zip`` (nothing is extracted or edited) or from a folder holding the
same files. The engine itself is pure; this is the only module that touches the filesystem.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Union

from src.models import (
    BackupJob,
    BackupPolicy,
    DependencyEdge,
    RecoveryPoint,
    RecoveryTarget,
    Scenario,
    Workload,
)

DATA_FILES = (
    "workloads.csv",
    "backup_policies.csv",
    "backup_history.csv",
    "recovery_points.csv",
    "dependencies.csv",
    "recovery_targets.csv",
    "scenarios.json",
)
ZIP_RELATIVE = Path("docs") / "Data and FAQs" / "data.zip"


@dataclass
class Dataset:
    workloads: Dict[str, Workload]
    policies: Dict[str, BackupPolicy]  # keyed by workload_id
    targets: Dict[str, RecoveryTarget]
    jobs: Dict[str, BackupJob]
    recovery_points: List[RecoveryPoint]
    dependencies: List[DependencyEdge]
    scenarios: Dict[str, Scenario]
    _points_by_workload: Dict[str, List[RecoveryPoint]] = field(default_factory=dict, repr=False, init=False)
    _fingerprint: Optional[str] = field(default=None, repr=False, init=False)

    def __post_init__(self) -> None:
        index: Dict[str, List[RecoveryPoint]] = {}
        for rp in self.recovery_points:
            index.setdefault(rp.workload_id, []).append(rp)
        for points in index.values():
            points.sort(key=lambda p: (p.created_time, p.recovery_point_id), reverse=True)
        self._points_by_workload = index

    def with_scenarios(self, *scenarios: Scenario) -> "Dataset":
        """A copy with extra or replaced scenarios (custom scenarios, what-ifs, tests)."""
        merged = dict(self.scenarios)
        merged.update({s.scenario_id: s for s in scenarios})
        return Dataset(self.workloads, self.policies, self.targets, self.jobs, self.recovery_points,
                       self.dependencies, merged)

    def points_for(self, workload_id: str) -> List[RecoveryPoint]:
        """Recovery points of one workload, newest first."""
        return list(self._points_by_workload.get(workload_id, []))

    def fingerprint(self) -> str:
        """Stable hash of the whole inventory, so a result can name the data it came from."""
        if self._fingerprint is not None:
            return self._fingerprint
        digest = hashlib.sha256()
        groups: Iterable[Iterable] = (
            self.workloads.values(),
            self.policies.values(),
            self.targets.values(),
            self.jobs.values(),
            self.recovery_points,
            self.dependencies,
            self.scenarios.values(),
        )
        for group in groups:
            for item in group:
                digest.update(item.model_dump_json().encode())
        self._fingerprint = digest.hexdigest()
        return self._fingerprint


def _blank_to_none(row: Dict[str, str]) -> Dict[str, Optional[str]]:
    return {k: (v if v != "" else None) for k, v in row.items()}


def _parse_rows(text: str) -> List[Dict[str, Optional[str]]]:
    return [_blank_to_none(r) for r in csv.DictReader(io.StringIO(text))]


def build_dataset(raw: Dict[str, str]) -> Dataset:
    """Build a Dataset from file name -> file text (useful for tests and uploads)."""
    workloads = {r["workload_id"]: Workload(**r) for r in _parse_rows(raw["workloads.csv"])}
    policies = {r["workload_id"]: BackupPolicy(**r) for r in _parse_rows(raw["backup_policies.csv"])}
    targets = {r["target_id"]: RecoveryTarget(**r) for r in _parse_rows(raw["recovery_targets.csv"])}
    jobs = {r["job_id"]: BackupJob(**r) for r in _parse_rows(raw["backup_history.csv"])}
    points = [RecoveryPoint(**r) for r in _parse_rows(raw["recovery_points.csv"])]
    deps = [DependencyEdge(**r) for r in _parse_rows(raw["dependencies.csv"])]
    scenarios = {}
    for s in json.loads(raw["scenarios.json"]):
        clean = {k: v for k, v in s.items() if v is not None}
        scenarios[s["scenario_id"]] = Scenario(**clean)
    return Dataset(workloads, policies, targets, jobs, points, deps, scenarios)


def dataset_from_bundle(bundle) -> Dataset:
    """Use data already loaded by src.adapters.load_all_datasets (a DatasetBundle) in the engine."""
    return Dataset(
        workloads={w.workload_id: w for w in bundle.workloads},
        policies={p.workload_id: p for p in bundle.backup_policies},
        targets={t.target_id: t for t in bundle.recovery_targets},
        jobs={j.job_id: j for j in bundle.backup_history},
        recovery_points=list(bundle.recovery_points),
        dependencies=list(bundle.dependencies),
        scenarios={s.scenario_id: s for s in bundle.scenarios},
    )


def _read_zip(path: Path) -> Dict[str, str]:
    raw: Dict[str, str] = {}
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            base = name.rsplit("/", 1)[-1]
            if base in DATA_FILES:
                raw[base] = zf.read(name).decode("utf-8-sig")
    return raw


def _read_dir(path: Path) -> Dict[str, str]:
    raw: Dict[str, str] = {}
    for base in DATA_FILES:
        hits = sorted(path.rglob(base))
        if hits:
            raw[base] = hits[0].read_text(encoding="utf-8-sig")
    return raw


def default_data_path() -> Path:
    """Where the data lives, first match wins.

    RECOVERREADY_DATA_ZIP, DATA_ZIP or RECOVERREADY_DATA_DIR (a zip or folder; the last is the one
    src.adapters uses), then APP_DATA_DIR (the folder the Dockerfile and .env.example set) when it
    exists, then the organisers' zip found above this file.
    """
    for var in ("RECOVERREADY_DATA_ZIP", "DATA_ZIP", "RECOVERREADY_DATA_DIR"):
        if os.getenv(var):
            return Path(os.environ[var])
    app_dir = os.getenv("APP_DATA_DIR")
    if app_dir and Path(app_dir).exists():
        return Path(app_dir)
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / ZIP_RELATIVE
        if candidate.exists():
            return candidate
    raise FileNotFoundError("data.zip not found: set RECOVERREADY_DATA_ZIP to its path")


def load_dataset(source: Union[str, Path, None] = None) -> Dataset:
    path = Path(source) if source is not None else default_data_path()
    raw = _read_zip(path) if path.is_file() else _read_dir(path)
    missing = [f for f in DATA_FILES if f not in raw]
    if missing:
        raise FileNotFoundError(f"{path}: missing {missing}")
    return build_dataset(raw)
