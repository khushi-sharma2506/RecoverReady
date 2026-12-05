export type Verdict = "Met" | "At risk" | "Failed" | "Blocked";
export type Role = "Viewer" | "AppOwner" | "BackupEngineer" | "RecoveryApprover";

export interface BackupPolicy {
  policy_id: string;
  workload_id: string;
  policy_name: string;
  backup_frequency: string;
  interval_hours: number;
  retention_days: number;
  backup_type: string;
  full_backup_day: string;
  encryption_enabled: boolean;
  immutability_enabled: boolean;
  verification_enabled: boolean;
  enabled: boolean;
}

export interface Workload {
  workload_id: string;
  workload_name: string;
  application: string;
  environment: string;
  platform: string;
  criticality: string;
  data_size_gb: number;
  rpo_minutes: number;
  rto_minutes: number;
  business_owner: string;
  region: string;
  policy?: BackupPolicy | null;
  recovery_point_count?: number;
  latest_recovery_point_id?: string | null;
  latest_recovery_point_time?: string | null;
  latest_integrity_status?: string | null;
  latest_malware_scan_status?: string | null;
  upstream_dependencies?: number;
  downstream_dependents?: number;
}

export interface Scenario {
  scenario_id: string;
  scenario_name: string;
  description: string;
  scenario_type: string;
  incident_time: string;
  compromise_start_time?: string | null;
  affected_workloads: string[];
  unavailable_regions: string[];
  unavailable_targets: string[];
  required_target_type?: string | null;
  require_immutable: boolean;
  require_verified_integrity: boolean;
  require_clean_malware_scan: boolean;
}

export interface RecoveryTarget {
  target_id: string;
  target_name: string;
  target_type: string;
  region: string;
  capacity_tb: number;
  used_tb: number;
  available_tb: number;
  bandwidth_mbps: number;
  concurrent_recoveries: number;
  isolated: boolean;
  immutable: boolean;
  enabled: boolean;
}

export interface DependencyEdge {
  dependency_id: string;
  workload_id: string;
  depends_on_workload_id: string;
  dependency_type: string;
}

export interface RecoveryPoint {
  recovery_point_id: string;
  workload_id: string;
  job_id: string;
  created_time: string;
  backup_type: string;
  backup_size_gb: number;
  integrity_status: string;
  malware_scan_status: string;
  immutable: boolean;
  replicated: boolean;
  isolated_copy: boolean;
  trust_state?: string | null;
  rule_trace: string[];
  job_status?: string | null;
  target_id?: string | null;
  target_name?: string | null;
}

export interface BackupJob {
  job_id: string;
  workload_id: string;
  policy_id: string;
  start_time: string;
  end_time: string;
  status: string;
  backup_type: string;
  backup_size_gb: number;
  duration_minutes: number;
  target_id: string;
  error_code?: string | null;
}

export interface RtoBreakdown {
  queue_minutes: number;
  retrieve_minutes: number;
  transfer_minutes: number;
  restore_minutes: number;
  dependency_wait_minutes: number;
  validate_minutes: number;
  total_minutes: number;
  p50_minutes: number;
  p90_minutes: number;
  exceed_target_probability?: number | null;
}

export interface WorkloadRecoveryPlan {
  workload_id: string;
  workload_name: string;
  wave: number;
  selected_recovery_point_id?: string | null;
  selected_recovery_point_time?: string | null;
  selected_target_id?: string | null;
  rpo_estimated_minutes?: number | null;
  rpo_objective_minutes?: number | null;
  rto_objective_minutes?: number | null;
  rpo_verdict?: Verdict | null;
  rto_verdict?: Verdict | null;
  restore_start_minutes?: number | null;
  restore_finish_minutes?: number | null;
  online_minutes?: number | null;
  effective_bandwidth_mbps?: number | null;
  transfer_volume_gb?: number | null;
  required_capacity_gb?: number | null;
  rto_breakdown: RtoBreakdown;
  verdict: Verdict;
  blocker?: string | null;
  bottleneck?: string | null;
  explanation: string;
  rule_trace: string[];
  rejected_points: Array<{
    recovery_point_id: string;
    created_time: string;
    trust_state: string;
    reason: string;
  }>;
  target_checks: Array<{
    target_id: string;
    eligible: boolean;
    reasons: string[];
    required_gb: number;
    available_gb: number;
  }>;
  corrective_actions: string[];
}

export interface TargetUtilization {
  target_id: string;
  target_name: string;
  target_type: string;
  region: string;
  isolated: boolean;
  immutable: boolean;
  enabled: boolean;
  bandwidth_mbps: number;
  concurrent_recoveries: number;
  assigned_workloads: string[];
  busy_minutes: number;
  used_by_run_gb: number;
  initial_free_gb: number;
  remaining_free_gb: number;
  capacity_utilization_pct: number;
}

export interface WhatIfWorkloadDelta {
  workload_id: string;
  workload_name: string;
  baseline_verdict: Verdict;
  modified_verdict: Verdict;
  baseline_rpo_minutes?: number | null;
  modified_rpo_minutes?: number | null;
  rpo_delta_minutes?: number | null;
  baseline_rto_minutes?: number | null;
  modified_rto_minutes?: number | null;
  rto_delta_minutes?: number | null;
  baseline_target_id?: string | null;
  modified_target_id?: string | null;
  changed: boolean;
}

export interface WhatIfComparison {
  baseline_simulation_id: string;
  modified_simulation_id: string;
  baseline_verdict: Verdict;
  modified_verdict: Verdict;
  status_changes: string[];
  newly_eligible_targets: string[];
  newly_ineligible_targets: string[];
  bottleneck_before: string;
  bottleneck_after: string;
  critical_path_before: string[];
  critical_path_after: string[];
  workload_deltas: WhatIfWorkloadDelta[];
  summary: string;
}

export interface SimulationResult {
  simulation_id: string;
  inputs_hash: string;
  scenario_id: string;
  scenario_name?: string | null;
  incident_timestamp?: string | null;
  random_seed?: number;
  overall_verdict: Verdict;
  affected_workload_count?: number;
  directly_affected_count?: number;
  indirectly_affected_count?: number;
  recovered_count?: number;
  met_count?: number;
  at_risk_count?: number;
  failed_count?: number;
  blocked_count?: number;
  circular_dependencies: string[][];
  recovery_waves: Record<string, string[]>;
  critical_path: string[];
  critical_path_minutes?: number | null;
  workload_plans: WorkloadRecoveryPlan[];
  target_utilization: TargetUtilization[];
  application_rpo_summary?: Record<string, unknown>;
  application_rto_summary?: Record<string, unknown>;
  bottleneck_summary: string;
  corrective_actions: string[];
  assumptions: Record<string, unknown>;
  plausibility_passed?: boolean;
  validation_warnings?: string[];
  comparison?: WhatIfComparison | null;
  simulation_only: boolean;
}

export interface SimulationSummaryItem {
  simulation_id: string;
  scenario_id: string;
  scenario_name?: string | null;
  inputs_hash: string;
  overall_verdict: Verdict;
  created_at: string;
  workload_count: number;
  critical_path: string[];
  critical_path_minutes?: number | null;
  bottleneck_summary: string;
}

export interface RestoreEvidence {
  restore_id: string;
  workload_id: string;
  recovery_point_id: string;
  target_id: string;
  status: string;
  requested_by?: string | null;
  approved_by?: string | null;
  scenario_id?: string | null;
  sha256_before?: string | null;
  sha256_after?: string | null;
  hash_match: boolean;
  elapsed_seconds: number;
  checks: Record<string, unknown>;
  logs: string[];
  watermark: string;
  sandbox_mode: string;
  created_at?: string | null;
  audit_hash: string;
}

export interface AuditEntry {
  seq: number;
  timestamp: string;
  actor: string;
  role: Role;
  action: string;
  resource: string;
  outcome: string;
  details: Record<string, unknown>;
  watermark: string;
  prev_hash: string;
  entry_hash: string;
}
