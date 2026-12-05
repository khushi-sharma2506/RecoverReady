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
    # Extended-scenario inputs (all optional; the defaults change nothing).
    deleted_objects: List[str] = Field(default_factory=list)  # what was deleted (file, table, records)
    granular_restore_available: Optional[bool] = None  # None: decide from the platform (A20)
    failed_components: List[str] = Field(default_factory=list)  # racks, hosts, clusters from the infrastructure overlay
    config_missing: List[str] = Field(default_factory=list)  # workloads whose infrastructure definition is lost
    image_missing: List[str] = Field(default_factory=list)  # workloads whose container image can't be pulled
    volume_unavailable: List[str] = Field(default_factory=list)  # workloads whose persistent volume is lost
    validation_failures: List[str] = Field(default_factory=list)  # workloads whose restored data fails validation
    target_capacity_reduction_pct: Dict[str, float] = Field(default_factory=dict)
    target_slot_overrides: Dict[str, int] = Field(default_factory=dict)
    target_bandwidth_overrides_mbps: Dict[str, int] = Field(default_factory=dict)
    identity_failures: List[str] = Field(default_factory=list)  # see engine.identity.IDENTITY_FAILURES
    compromised_credentials: List[str] = Field(default_factory=list)
    cross_region_bandwidth_mbps: Optional[int] = Field(default=None, gt=0)  # shared link between regions
    additional_targets: List[RecoveryTarget] = Field(default_factory=list)  # synthetic, this scenario only
    restrict_sources_to_required_type: bool = True  # False: any trusted reachable copy may feed the required target
    granular_unavailable: List[str] = Field(default_factory=list)  # workloads whose backup product can't restore one object
    assess_compute: bool = False  # check CPU/memory against the infrastructure overlay (needs overlay data)
    failure_injections: List[str] = Field(default_factory=list)  # reusable injectors, same syntax as condition_flags


class OverlayWorkload(FrozenModel):
    host: Optional[str] = None
    cluster: Optional[str] = None
    shared_storage: List[str] = Field(default_factory=list)
    cpu: float = Field(default=0, ge=0)
    memory_gb: float = Field(default=0, ge=0)
    config_backup: bool = True  # infrastructure definition (VM template, manifests) is backed up
    image_available: Optional[bool] = None  # container image can be pulled; None: not a container
    persistent_volumes: List[str] = Field(default_factory=list)


class OverlayCredential(FrozenModel):
    credential_id: str
    kind: Literal["admin", "break_glass", "service"]
    vault: str
    approved: bool = True
    # break-glass controls: explicit authorisation by two different people, isolated from the primary
    # vault, time-limited, revoked after use (checked by engine.identity)
    authorized_by: List[str] = Field(default_factory=list)
    expires_at: Optional[datetime] = None
    single_use: bool = False


class OverlayIdentity(FrozenModel):
    services: List[str] = Field(default_factory=list)  # workloads that provide identity
    components: Dict[str, Optional[str]] = Field(default_factory=dict)  # SSO / MFA / PKI -> workload (None: not represented)
    primary_vault: str = "primary"
    credentials: List[OverlayCredential] = Field(default_factory=list)
    repository_auth: Dict[str, Literal["directory", "local"]] = Field(default_factory=dict)  # target -> how operators log in
    key_management: Optional[str] = None  # KMS holding backup encryption keys
    key_escrow: bool = False  # an offline copy of the backup keys exists (survives a KMS outage)
    certificate_authority: Optional[str] = None


class InfrastructureOverlay(FrozenModel):
    """Synthetic infrastructure the organisers' files don't describe (racks, hosts, clusters, compute,
    identity). Kept apart from the source data and labelled; an optional 8th file for other datasets."""
    version: str = "1.0"
    source: str = "synthetic_overlay"
    watermark: str = "RR-SYNTHETIC"
    provenance: str = ""
    generation_seed: Optional[int] = None
    locations: Dict[str, str] = Field(default_factory=dict)  # child -> parent: rack -> data centre -> region
    racks: Dict[str, List[str]] = Field(default_factory=dict)  # rack -> hosts, storage and targets inside it
    hosts: Dict[str, str] = Field(default_factory=dict)  # host -> cluster
    workloads: Dict[str, OverlayWorkload] = Field(default_factory=dict)
    target_compute: Dict[str, Dict[str, float]] = Field(default_factory=dict)  # target -> {"cpu", "memory_gb"}
    identity: OverlayIdentity = Field(default_factory=OverlayIdentity)


class OverlayHeader(FrozenModel):
    version: str = "1.0"
    source: str = "synthetic_overlay"
    watermark: str = "RR-SYNTHETIC"
    provenance: str = ""
    generation_seed: Optional[int] = None


class NetworkNode(FrozenModel):
    kind: Literal["region", "availability_zone", "datacenter", "zone", "segment", "router", "switch", "firewall",
                  "gateway", "vpn", "load_balancer", "dns", "repository", "destination", "interface"]
    region: Optional[str] = None
    location: Optional[str] = None  # fault domain (rack / data centre) in the infrastructure overlay
    deny: List[List[str]] = Field(default_factory=list)  # firewall: [source region, destination region] pairs denied


class NetworkLink(FrozenModel):
    link_id: str
    a: str
    b: str
    bidirectional: bool = True
    bandwidth_mbps: float = Field(gt=0)
    utilization_pct: float = Field(default=0.0, ge=0, le=100)  # background traffic already on the link
    latency_ms: float = Field(default=1.0, ge=0)
    jitter_ms: float = Field(default=0.0, ge=0)
    packet_loss_pct: float = Field(default=0.0, ge=0, lt=100)
    availability: float = Field(default=1.0, gt=0, le=1)
    mtu: int = Field(default=1500, gt=0)
    timeout_s: float = Field(default=30.0, gt=0)
    protocol_overhead_pct: float = Field(default=3.0, ge=0, lt=100)
    shared_group: Optional[str] = None  # links that are really one physical path (shared-link identification)
    preference: int = 100  # lower is preferred
    failover_minutes: float = Field(default=2.0, ge=0)  # time to switch onto this link when a better route fails
    provenance: str = "synthetic_overlay"


class NetworkTopology(OverlayHeader):
    nodes: Dict[str, NetworkNode] = Field(default_factory=dict)
    links: List[NetworkLink] = Field(default_factory=list)
    attachments: Dict[str, str] = Field(default_factory=dict)  # target -> node it connects through
    dns_node: Optional[str] = None  # cross-site transfers resolve names through it
    route_policy: Literal["preference", "widest", "lowest_latency"] = "preference"
    max_routes: int = Field(default=3, ge=1, le=10)
    parallel_streams: int = Field(default=32, ge=1)  # TCP streams per transfer (caps throughput under loss)


class ReplicaRecord(FrozenModel):
    recovery_point_id: str
    source_repository: str
    destination_repository: str
    replication_type: Literal["synchronous", "asynchronous", "scheduled", "continuous", "snapshot"] = "scheduled"
    start_time: datetime
    completion_time: Optional[datetime] = None
    status: Literal["COMPLETED", "FAILED", "IN_PROGRESS", "PARTIAL"] = "COMPLETED"
    integrity_status: Literal["VERIFIED", "NOT_VERIFIED", "FAILED"] = "VERIFIED"
    encrypted: bool = True
    immutable: bool = True
    failure_reason: Optional[str] = None


class ReplicationMap(OverlayHeader):
    replicas: List[ReplicaRecord] = Field(default_factory=list)


class ChainMember(FrozenModel):
    recovery_point_id: str
    role: Literal["FULL", "INCREMENTAL", "DIFFERENTIAL", "SNAPSHOT", "LOG"]
    parent: Optional[str] = None
    status: Literal["PRESENT", "MISSING", "CORRUPTED", "EXPIRED", "PRUNED"] = "PRESENT"
    repository: Optional[str] = None
    checkpoint_time: Optional[datetime] = None


class BackupChain(FrozenModel):
    chain_id: str
    workload_id: str
    members: List[ChainMember]
    requires_log_continuity: bool = False  # point-in-time recovery needs every log after the base


class BackupChains(OverlayHeader):
    chains: List[BackupChain] = Field(default_factory=list)


class ThirdPartyService(FrozenModel):
    provider_id: str
    service_name: str
    category: Literal["payment_processor", "banking_api", "cloud_identity", "dns", "email", "saas", "database",
                      "cdn", "monitoring", "notification", "certificate_or_key"]
    region: Optional[str] = None
    endpoint: Optional[str] = None
    availability: float = Field(default=0.999, gt=0, le=1)
    sla: Optional[str] = None
    rate_limit_per_minute: Optional[int] = Field(default=None, gt=0)
    timeout_s: float = Field(default=30.0, gt=0)
    estimated_recovery_minutes: float = Field(default=240.0, ge=0)  # provider's own restoration estimate
    responsibility: str = "external: the provider restores its own service"


class ThirdPartyDependency(FrozenModel):
    workload_id: str
    provider_id: str
    criticality: Literal["mandatory", "optional"] = "mandatory"
    fallback: Literal["none", "fallback_provider", "cached_data", "queue_operations", "degraded_mode"] = "none"
    fallback_provider: Optional[str] = None


class ThirdPartyServices(OverlayHeader):
    services: List[ThirdPartyService] = Field(default_factory=list)
    dependencies: List[ThirdPartyDependency] = Field(default_factory=list)


class BusinessAttributes(FrozenModel):
    business_owner: Optional[str] = None
    revenue_impact_per_hour: float = Field(default=0.0, ge=0)
    customer_impact: Literal["none", "low", "medium", "high", "severe"] = "medium"
    transaction_volume_per_hour: float = Field(default=0.0, ge=0)
    operational_importance: Literal["low", "medium", "high", "critical"] = "medium"
    regulatory_importance: Literal["low", "medium", "high", "critical"] = "medium"
    max_tolerable_downtime_minutes: Optional[float] = Field(default=None, gt=0)
    minimum_service_level: Optional[str] = None
    manual_workaround: bool = False
    business_priority: Optional[int] = Field(default=None, ge=1)  # 1 = first


class BusinessCapability(FrozenModel):
    capability: str
    level: Literal["MINIMUM_VIABLE", "DEGRADED", "FULLY_OPERATIONAL"]  # the service level this capability belongs to
    workloads: List[str]


class BusinessService(FrozenModel):
    service_id: str
    name: str
    capabilities: List[BusinessCapability]
    degraded_operation_allowed: bool = True


class BusinessImpact(OverlayHeader):
    workloads: Dict[str, BusinessAttributes] = Field(default_factory=dict)
    services: List[BusinessService] = Field(default_factory=list)


class RtoBreakdown(FrozenModel):
    provision_minutes: float = 0.0  # infrastructure rebuild (A22); 0 unless the scenario needs it
    queue_minutes: float = 0.0
    retrieve_minutes: float = 0.0
    transfer_minutes: float = 0.0
    restore_minutes: float = 0.0
    dependency_wait_minutes: float = 0.0
    startup_minutes: float = 0.0  # application start after prerequisites (A23); 0 unless rebuilt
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
    scheduling_policy: Literal["tier_weighted", "rto_first", "size_first", "fair_share", "business_impact"] = "tier_weighted"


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
    restore_mode: Optional[Literal["granular", "full"]] = None
    restore_mode_reason: Optional[str] = None
    full_restore_extra_minutes: Optional[float] = None  # what a full restore costs over a granular one
    deleted_objects: List[str] = Field(default_factory=list)
    validation_result: Optional[Literal["PASSED", "FAILED", "NOT_RUN"]] = None
    validation_checks: List[Dict[str, str]] = Field(default_factory=list)
    infrastructure: Dict[str, Any] = Field(default_factory=dict)  # rack, host, cluster, rebuild times
    route: Dict[str, Any] = Field(default_factory=dict)  # network path the data took and its limits
    replica: Dict[str, Any] = Field(default_factory=dict)  # replication record behind a replica source
    integrity_dimensions: Dict[str, str] = Field(default_factory=dict)  # point / chain / repository / restore, never merged
    readiness: Dict[str, Optional[float]] = Field(default_factory=dict)  # minutes to each readiness milestone
    readiness_state: Optional[str] = None  # READY / DEGRADED / NOT_READY / BLOCKED / BLOCKED_EXTERNAL
    external_dependencies: List[Dict[str, Any]] = Field(default_factory=list)  # third-party services and how they affect it
    business: Dict[str, Any] = Field(default_factory=dict)  # downtime cost, tolerable downtime, priority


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
    incident_details: Dict[str, Any] = Field(default_factory=dict)
    capacity_summary: Dict[str, Any] = Field(default_factory=dict)
    schedule_stats: Dict[str, Any] = Field(default_factory=dict)
    infrastructure_assessment: Dict[str, Any] = Field(default_factory=dict)
    identity_assessment: Dict[str, Any] = Field(default_factory=dict)
    indirect_impacts: List[Dict[str, Any]] = Field(default_factory=list)  # running workloads that wait on a failed prerequisite
    fault_domains: Dict[str, Any] = Field(default_factory=dict)  # failed roots, propagation, common-mode risks
    network_assessment: Dict[str, Any] = Field(default_factory=dict)
    replication_summary: Dict[str, Any] = Field(default_factory=dict)
    events: List[Dict[str, Any]] = Field(default_factory=list)  # ordered environment events (time, kind, subject)
    business_services: List[Dict[str, Any]] = Field(default_factory=list)  # partial-recovery levels per business service
    third_party_assessment: Dict[str, Any] = Field(default_factory=dict)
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
