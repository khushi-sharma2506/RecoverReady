import type {
  AuditEntry,
  BackupJob,
  DependencyEdge,
  RecoveryPoint,
  RecoveryTarget,
  RestoreEvidence,
  Role,
  Scenario,
  SimulationResult,
  SimulationSummaryItem,
  Workload,
} from "./types";

const BASE = "";

async function apiFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${url}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    let message = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data?.detail) message = String(data.detail);
    } catch {
      // ignore non-json body
    }
    throw new Error(message);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () =>
    apiFetch<{
      status: string;
      simulation_only: boolean;
      watermark: string;
      workloads: number;
      scenarios: number;
      targets: number;
    }>("/health"),
  workloads: () =>
    apiFetch<{ items: Workload[]; total: number }>("/api/v1/workloads"),
  scenarios: (includeExtended = true) =>
    apiFetch<{ items: Scenario[]; total: number }>(
      `/api/v1/scenarios?include_extended=${includeExtended ? "true" : "false"}`
    ),
  targets: () =>
    apiFetch<{ items: RecoveryTarget[]; total: number }>("/api/v1/targets"),
  dependencies: () =>
    apiFetch<{ items: DependencyEdge[]; total: number }>("/api/v1/dependencies"),
  recoveryPoints: (workloadId: string, scenarioId?: string) =>
    apiFetch<{ items: RecoveryPoint[]; total: number }>(
      `/api/v1/recovery-points/${encodeURIComponent(workloadId)}${
        scenarioId ? `?scenario_id=${encodeURIComponent(scenarioId)}` : ""
      }`
    ),
  backupHistory: (workloadId: string) =>
    apiFetch<{ items: BackupJob[]; total: number }>(
      `/api/v1/backup-history/${encodeURIComponent(workloadId)}`
    ),
  simulations: () =>
    apiFetch<{ items: SimulationSummaryItem[]; total: number }>(
      "/api/v1/simulations"
    ),
  getSimulation: (id: string) =>
    apiFetch<SimulationResult>(`/api/v1/simulations/${encodeURIComponent(id)}`),
  simulate: (
    payload: Record<string, unknown>,
    actor = "engineer-ui",
    role: Role = "BackupEngineer"
  ) =>
    apiFetch<SimulationResult>("/api/v1/simulate", {
      method: "POST",
      headers: { "X-Actor": actor, "X-Role": role },
      body: JSON.stringify(payload),
    }),
  whatIf: (
    payload: Record<string, unknown>,
    actor = "engineer-ui",
    role: Role = "BackupEngineer"
  ) =>
    apiFetch<SimulationResult>("/api/v1/what-if", {
      method: "POST",
      headers: { "X-Actor": actor, "X-Role": role },
      body: JSON.stringify(payload),
    }),
  restores: () =>
    apiFetch<{ items: RestoreEvidence[]; total: number }>("/api/v1/restores"),
  requestRestore: (payload: Record<string, unknown>) =>
    apiFetch<RestoreEvidence>("/api/v1/restore", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  approveRestore: (
    restoreId: string,
    payload: {
      approved_by: string;
      approver_role: Role;
      decision: "APPROVE" | "REJECT";
      comment?: string;
    }
  ) =>
    apiFetch<RestoreEvidence>(
      `/api/v1/restore/${encodeURIComponent(restoreId)}/approve`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),
  restoreValidation: (restoreId: string) =>
    apiFetch<Record<string, unknown>>(
      `/api/v1/restore/${encodeURIComponent(restoreId)}/validation`
    ),
  getReport: (simulationId: string) =>
    apiFetch<{
      simulation_id: string;
      sections: Record<string, unknown>;
      management_summary: Record<string, unknown>;
      markdown: string;
    }>(`/api/v1/reports/${encodeURIComponent(simulationId)}`),
  audit: () =>
    apiFetch<{
      total: number;
      head_hash: string;
      verification: {
        valid: boolean;
        checked_entries: number;
        broken_at_seq?: number | null;
        reason: string;
      };
      entries: AuditEntry[];
    }>("/api/v1/audit"),
  verifyAudit: () =>
    apiFetch<{
      valid: boolean;
      checked_entries: number;
      broken_at_seq?: number | null;
      reason: string;
      head_hash: string;
    }>("/api/v1/audit/verify"),
};
