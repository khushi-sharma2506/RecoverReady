from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator


class FrozenModel(BaseModel):
    """Shared contract values are replaced with model_copy, never edited in place."""

    model_config = ConfigDict(frozen=True)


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


class Workload(FrozenModel):
    workload_id: str
    workload_name: str
    application: str
    environment: str
    platform: str
    criticality: str
    data_size_gb: float = Field(ge=0)
    rpo_minutes: int = Field(ge=0)
    rto_minutes: int = Field(ge=0)
    business_owner: str
    region: str


class BackupPolicy(FrozenModel):
    policy_id: str
    workload_id: str
    policy_name: str
    backup_frequency: str
    interval_hours: float = Field(gt=0)
    retention_days: int = Field(ge=0)
    backup_type: str
    full_backup_day: str
    encryption_enabled: bool
    immutability_enabled: bool
    verification_enabled: bool
    enabled: bool


class RecoveryTarget(FrozenModel):
    target_id: str
    target_name: str
    target_type: str
    region: str
    capacity_tb: float = Field(ge=0)
    used_tb: float = Field(ge=0)
    available_tb: float = Field(ge=0)
    bandwidth_mbps: int = Field(ge=0)
    concurrent_recoveries: int = Field(ge=0)
    isolated: bool
    immutable: bool
    enabled: bool


class RecoveryPoint(FrozenModel):
    recovery_point_id: str
    workload_id: str
    job_id: str
    created_time: datetime
    backup_type: str
    backup_size_gb: float = Field(ge=0)
    integrity_status: str
    malware_scan_status: str
    immutable: bool
    replicated: bool
    isolated_copy: bool
    trust_state: Optional[TrustState] = None
    rule_trace: List[str] = Field(default_factory=list)


class BackupJob(FrozenModel):
    job_id: str
    workload_id: str
    policy_id: str
    start_time: datetime
    end_time: datetime
    status: str
    backup_type: str
    backup_size_gb: float = Field(ge=0)
    duration_minutes: float = Field(ge=0)
    target_id: str
    error_code: Optional[str] = None


class DependencyEdge(FrozenModel):
    dependency_id: str
    workload_id: str
    depends_on_workload_id: str
    dependency_type: str


class Scenario(FrozenModel):
    scenario_id: str
    scenario_name: str
    description: str
    scenario_type: str
    canonical_type: Optional[str] = None
    source: str = "organiser"
    incident_time: datetime
    compromise_start_time: Optional[datetime] = None
    affected_workloads: List[str] = Field(default_factory=list)
    unavailable_regions: List[str] = Field(default_factory=list)
    unavailable_targets: List[str] = Field(default_factory=list)
    required_target_type: Optional[str] = None
    require_immutable: bool = False
    require_verified_integrity: bool = False
    require_clean_malware_scan: bool = False
    granular_volume_fraction: Optional[float] = None
    target_capacity_overrides_tb: Dict[str, float] = Field(default_factory=dict)
    synthetic_scale_count: int = 0


class RtoBreakdown(FrozenModel):
    queue_minutes: float = 0.0
    retrieve_minutes: float = 0.0
    transfer_minutes: float = 0.0
    restore_minutes: float = 0.0
    dependency_wait_minutes: float = 0.0
    validate_minutes: float = 0.0
    total_minutes: float = 0.0
    p50_minutes: float = 0.0
    p90_minutes: float = 0.0
    exceed_target_probability: Optional[float] = None
    measured_fields: List[str] = Field(default_factory=list)


class ReliabilityComponent(FrozenModel):
    name: str
    earned: int = Field(ge=0)
    possible: int = Field(gt=0)
    basis: str


class ReliabilityScore(FrozenModel):
    """Explainable readiness index, never a probability or measured SLA."""

    value: int = Field(ge=0, le=100)
    raw_value: int = Field(ge=0, le=100)
    verdict_cap: int = Field(ge=0, le=100)
    band: Literal["Ready", "At risk", "Unreliable", "Blocked"]
    components: List[ReliabilityComponent] = Field(default_factory=list)
    explanation: str
    methodology: str = "RR-READINESS-v1: modeled index, not a recovery probability"


class SimulationRequest(FrozenModel):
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
    baseline_simulation_id: Optional[str] = None
    priority_overrides: Dict[str, int] = Field(default_factory=dict)
    unavailable_regions_override: Optional[List[str]] = None
    unavailable_targets_override: Optional[List[str]] = None
    require_clean_room_override: Optional[bool] = None
    scheduling_policy: Literal["tier_weighted", "rto_first", "size_first"] = "tier_weighted"


class WorkloadRecoveryPlan(FrozenModel):
    workload_id: str
    workload_name: str
    wave: int
    incident_timestamp: Optional[datetime] = None
    selected_recovery_point_id: Optional[str] = None
    selected_recovery_point_time: Optional[datetime] = None
    selected_point_trust_state: Optional[TrustState] = None
    selection_reason: Optional[str] = None
    timestamp_assumption: str = "job.start_time used as conservative data-consistent timestamp (A0)"
    selected_target_id: Optional[str] = None
    rpo_estimated_minutes: Optional[float] = None
    rpo_objective_minutes: Optional[int] = None
    rpo_variance_minutes: Optional[float] = None
    rto_objective_minutes: Optional[int] = None
    rpo_verdict: Optional[Verdict] = None
    rto_verdict: Optional[Verdict] = None
    restore_start_minutes: Optional[float] = None
    restore_finish_minutes: Optional[float] = None
    online_minutes: Optional[float] = None
    effective_bandwidth_mbps: Optional[float] = None
    transfer_volume_gb: Optional[float] = None
    required_capacity_gb: Optional[float] = None
    rto_breakdown: RtoBreakdown = Field(default_factory=RtoBreakdown)
    verdict: Verdict
    blocker: Optional[str] = None
    bottleneck: Optional[str] = None
    explanation: str
    rule_trace: List[str] = Field(default_factory=list)
    rejected_points: List[Dict[str, Any]] = Field(default_factory=list)
    target_checks: List[Dict[str, Any]] = Field(default_factory=list)
    corrective_actions: List[str] = Field(default_factory=list)
    reliability_score: Optional[ReliabilityScore] = None


class WhatIfWorkloadDelta(FrozenModel):
    workload_id: str
    workload_name: str
    baseline_verdict: Verdict
    modified_verdict: Verdict
    baseline_rpo_minutes: Optional[float] = None
    modified_rpo_minutes: Optional[float] = None
    rpo_delta_minutes: Optional[float] = None
    baseline_rto_minutes: Optional[float] = None
    modified_rto_minutes: Optional[float] = None
    rto_delta_minutes: Optional[float] = None
    baseline_target_id: Optional[str] = None
    modified_target_id: Optional[str] = None
    changed: bool = False


class WhatIfComparison(FrozenModel):
    baseline_simulation_id: str
    modified_simulation_id: str
    baseline_verdict: Verdict
    modified_verdict: Verdict
    baseline_reliability_score: Optional[int] = None
    modified_reliability_score: Optional[int] = None
    reliability_score_delta: Optional[int] = None
    status_changes: List[str] = Field(default_factory=list)
    newly_eligible_targets: List[str] = Field(default_factory=list)
    newly_ineligible_targets: List[str] = Field(default_factory=list)
    bottleneck_before: str = ""
    bottleneck_after: str = ""
    critical_path_before: List[str] = Field(default_factory=list)
    critical_path_after: List[str] = Field(default_factory=list)
    workload_deltas: List[WhatIfWorkloadDelta] = Field(default_factory=list)
    summary: str = ""


class SimulationResult(FrozenModel):
    simulation_id: str
    inputs_hash: str
    scenario_id: str
    scenario_name: Optional[str] = None
    incident_timestamp: Optional[datetime] = None
    random_seed: int = 42
    overall_verdict: Verdict
    affected_workload_count: int = 0
    directly_affected_count: int = 0
    indirectly_affected_count: int = 0
    recovered_count: int = 0
    met_count: int = 0
    at_risk_count: int = 0
    failed_count: int = 0
    blocked_count: int = 0
    reliability_score: Optional[ReliabilityScore] = None
    circular_dependencies: List[List[str]] = Field(default_factory=list)
    recovery_waves: Dict[int, List[str]] = Field(default_factory=dict)
    critical_path: List[str] = Field(default_factory=list)
    critical_path_minutes: Optional[float] = None
    workload_plans: List[WorkloadRecoveryPlan] = Field(default_factory=list)
    target_utilization: List[Dict[str, Any]] = Field(default_factory=list)
    application_rpo_summary: Dict[str, Any] = Field(default_factory=dict)
    application_rto_summary: Dict[str, Any] = Field(default_factory=dict)
    bottleneck_summary: str
    corrective_actions: List[str] = Field(default_factory=list)
    assumptions: Dict[str, Any] = Field(default_factory=dict)
    measured_parameters: List[str] = Field(default_factory=list)
    estimated_parameters: List[str] = Field(default_factory=list)
    plausibility_passed: bool = True
    validation_warnings: List[str] = Field(default_factory=list)
    data_warnings: List[str] = Field(default_factory=list)  # data-quality notes from loading that touch this run
    comparison: Optional[WhatIfComparison] = None
    simulation_only: bool = True


class RestoreRequest(FrozenModel):
    workload_id: str
    recovery_point_id: str
    target_id: str
    requested_by: str
    approved_by: Optional[str] = None
    role: Role = Role.BACKUP_ENGINEER
    scenario_id: Optional[str] = None
    idempotency_key: Optional[str] = None
    execute_immediately: bool = True


class RestoreApprovalRequest(FrozenModel):
    approved_by: str
    approver_role: Role = Role.RECOVERY_APPROVER
    decision: Literal["APPROVE", "REJECT"]  # required: anything else is rejected, never treated as approval
    comment: Optional[str] = None

    @field_validator("decision", mode="before")
    @classmethod
    def _normalise_decision(cls, value: Any) -> Any:
        return value.strip().upper() if isinstance(value, str) else value


class RestoreEvidence(FrozenModel):
    restore_id: str
    workload_id: str
    recovery_point_id: str
    target_id: str
    status: str
    requested_by: Optional[str] = None
    approved_by: Optional[str] = None
    scenario_id: Optional[str] = None
    sha256_before: Optional[str] = None
    sha256_after: Optional[str] = None
    hash_match: bool = False
    elapsed_seconds: float = 0.0
    checks: Dict[str, Any] = Field(default_factory=dict)
    logs: List[str] = Field(default_factory=list)
    watermark: str = "RR-SYNTHETIC"
    sandbox_mode: str = "isolated_synthetic_sandbox"
    created_at: Optional[datetime] = None
    audit_hash: str = ""
