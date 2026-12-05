from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class TrustState(str, Enum):
    TRUSTED = "Trusted"
    UNTRUSTED = "Untrusted"
    EXPIRED = "Expired"
    FAILED = "Failed"
    CORRUPTED = "Corrupted"


class Verdict(str, Enum):
    MET = "Met"
    AT_RISK = "At risk"
    FAILED = "Failed"
    BLOCKED = "Blocked"


class Role(str, Enum):
    VIEWER = "Viewer"
    APP_OWNER = "AppOwner"
    BACKUP_ENGINEER = "BackupEngineer"
    RECOVERY_APPROVER = "RecoveryApprover"


class Workload(BaseModel):
    workload_id: str
    workload_name: str
    application: str
    environment: str
    platform: str
    criticality: str
    data_size_gb: float
    rpo_minutes: int
    rto_minutes: int
    business_owner: str
    region: str


class BackupPolicy(BaseModel):
    policy_id: str
    workload_id: str
    policy_name: str
    backup_frequency: str
    interval_hours: int
    retention_days: int
    backup_type: str
    full_backup_day: str
    encryption_enabled: bool
    immutability_enabled: bool
    verification_enabled: bool
    enabled: bool


class RecoveryTarget(BaseModel):
    target_id: str
    target_name: str
    target_type: str
    region: str
    capacity_tb: float
    used_tb: float
    available_tb: float
    bandwidth_mbps: int
    concurrent_recoveries: int
    isolated: bool
    immutable: bool
    enabled: bool


class RecoveryPoint(BaseModel):
    recovery_point_id: str
    workload_id: str
    job_id: str
    created_time: datetime
    backup_type: str
    backup_size_gb: float
    integrity_status: str
    malware_scan_status: str
    immutable: bool
    replicated: bool
    isolated_copy: bool
    trust_state: Optional[TrustState] = None
    rule_trace: List[str] = Field(default_factory=list)


class BackupJob(BaseModel):
    job_id: str
    workload_id: str
    policy_id: str
    start_time: datetime
    end_time: datetime
    status: str
    backup_type: str
    backup_size_gb: float
    duration_minutes: float
    target_id: str
    error_code: Optional[str] = None


class DependencyEdge(BaseModel):
    dependency_id: str
    workload_id: str
    depends_on_workload_id: str
    dependency_type: str


class Scenario(BaseModel):
    scenario_id: str
    scenario_name: str
    description: str
    scenario_type: str
    incident_time: datetime
    compromise_start_time: Optional[datetime] = None
    affected_workloads: List[str] = Field(default_factory=list)
    unavailable_regions: List[str] = Field(default_factory=list)
    unavailable_targets: List[str] = Field(default_factory=list)
    required_target_type: Optional[str] = None
    require_immutable: bool = False
    require_verified_integrity: bool = False
    require_clean_malware_scan: bool = False


class RtoBreakdown(BaseModel):
    queue_minutes: float = 0.0
    retrieve_minutes: float = 0.0
    transfer_minutes: float = 0.0
    restore_minutes: float = 0.0
    dependency_wait_minutes: float = 0.0
    validate_minutes: float = 0.0
    total_minutes: float = 0.0
    p50_minutes: float = 0.0
    p90_minutes: float = 0.0
    measured_fields: List[str] = Field(default_factory=list)


class SimulationRequest(BaseModel):
    scenario_id: str
    workload_ids: Optional[List[str]] = None
    target_id: Optional[str] = None
    bandwidth_mbps_override: Optional[int] = Field(default=None, gt=0)
    concurrency_override: Optional[int] = Field(default=None, gt=0)
    clean_room_capacity_tb_override: Optional[float] = Field(default=None, ge=0)
    condition_flags: List[str] = Field(default_factory=list)
    seed: int = 42


class WhatIfRequest(SimulationRequest):
    rpo_target_override_minutes: Optional[int] = Field(default=None, gt=0)
    rto_target_override_minutes: Optional[int] = Field(default=None, gt=0)
    break_cycle_edge: Optional[str] = None


class WorkloadRecoveryPlan(BaseModel):
    workload_id: str
    workload_name: str
    wave: int
    selected_recovery_point_id: Optional[str] = None
    selected_target_id: Optional[str] = None
    rpo_estimated_minutes: Optional[float] = None
    rto_breakdown: RtoBreakdown = Field(default_factory=RtoBreakdown)
    verdict: Verdict
    bottleneck: Optional[str] = None
    explanation: str
    rule_trace: List[str] = Field(default_factory=list)


class SimulationResult(BaseModel):
    simulation_id: str
    inputs_hash: str
    scenario_id: str
    overall_verdict: Verdict
    circular_dependencies: List[List[str]] = Field(default_factory=list)
    recovery_waves: Dict[int, List[str]] = Field(default_factory=dict)
    critical_path: List[str] = Field(default_factory=list)
    workload_plans: List[WorkloadRecoveryPlan] = Field(default_factory=list)
    bottleneck_summary: str
    corrective_actions: List[str] = Field(default_factory=list)
    simulation_only: bool = True


class RestoreRequest(BaseModel):
    workload_id: str
    recovery_point_id: str
    target_id: str
    requested_by: str
    approved_by: Optional[str] = None
    role: Role = Role.BACKUP_ENGINEER


class RestoreEvidence(BaseModel):
    restore_id: str
    workload_id: str
    recovery_point_id: str
    target_id: str
    status: str
    sha256_before: Optional[str] = None
    sha256_after: Optional[str] = None
    hash_match: bool = False
    elapsed_seconds: float = 0.0
    checks: Dict[str, Any] = Field(default_factory=dict)
    audit_hash: str = ""
