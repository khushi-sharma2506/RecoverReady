import React, { useEffect, useState } from "react";
import { api } from "../api";
import type { BackupJob, RecoveryPoint, Scenario, Workload } from "../types";
import { StatusBadge } from "./StatusBadge";

interface Props {
  workloads: Workload[];
  scenarios: Scenario[];
  selectedWorkloadId: string;
  onSelectWorkload: (id: string) => void;
}

export const BackupIntelTab: React.FC<Props> = ({
  workloads,
  scenarios,
  selectedWorkloadId,
  onSelectWorkload,
}) => {
  const [scenarioId, setScenarioId] = useState<string>(scenarios[0]?.scenario_id ?? "SCN002");
  const [points, setPoints] = useState<RecoveryPoint[]>([]);
  const [jobs, setJobs] = useState<BackupJob[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedWorkloadId) return;
    let active = true;
    setLoading(true);
    setError(null);
    Promise.all([
      api.recoveryPoints(selectedWorkloadId, scenarioId),
      api.backupHistory(selectedWorkloadId),
    ])
      .then(([rpRes, jobRes]) => {
        if (!active) return;
        setPoints(rpRes.items);
        setJobs(jobRes.items);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [selectedWorkloadId, scenarioId]);

  const trustedCount = points.filter((p) => p.trust_state === "Trusted").length;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="card">
        <div className="card-title">
          <span>Backup Intelligence & Recovery-Point Trust Evaluation</span>
          <span className="badge badge-blue">
            {trustedCount} Trusted / {points.length} Total
          </span>
        </div>
        <div className="form-row">
          <div className="field">
            <label>Workload</label>
            <select
              className="select"
              value={selectedWorkloadId}
              onChange={(e) => onSelectWorkload(e.target.value)}
            >
              {workloads.map((w) => (
                <option key={w.workload_id} value={w.workload_id}>
                  {w.workload_id} — {w.workload_name} ({w.platform})
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>Evaluate Trust Under Scenario</label>
            <select
              className="select"
              value={scenarioId}
              onChange={(e) => setScenarioId(e.target.value)}
            >
              {scenarios.map((s) => (
                <option key={s.scenario_id} value={s.scenario_id}>
                  {s.scenario_id} — {s.scenario_name}
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {error && <div className="alert alert-error">{error}</div>}
      {loading && <div className="alert alert-info">Loading recovery-point timeline and job history...</div>}

      <div className="card">
        <div className="card-title">Recovery-Point Timeline (Newest First)</div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Recovery Point</th>
                <th>Created (UTC)</th>
                <th>Target</th>
                <th>Trust Verdict</th>
                <th>Integrity / Malware</th>
                <th>Flags</th>
                <th>Rule Trace & Rejection Reasons</th>
              </tr>
            </thead>
            <tbody>
              {points.slice(0, 30).map((rp) => (
                <tr key={rp.recovery_point_id}>
                  <td className="mono">
                    <strong>{rp.recovery_point_id}</strong>
                    <div style={{ fontSize: 11, color: "var(--text-muted)" }}>{rp.job_id}</div>
                  </td>
                  <td className="mono">{new Date(rp.created_time).toISOString().replace("T", " ").slice(0, 19)}</td>
                  <td>
                    <span className="mono">{rp.target_id ?? "N/A"}</span>
                    <div style={{ fontSize: 11, color: "var(--text-muted)" }}>{rp.target_name}</div>
                  </td>
                  <td>
                    <StatusBadge value={rp.trust_state ?? "Unknown"} />
                  </td>
                  <td>
                    <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                      <StatusBadge value={rp.integrity_status} />
                      <StatusBadge value={rp.malware_scan_status} />
                    </div>
                  </td>
                  <td style={{ fontSize: 11 }}>
                    {rp.immutable ? "Immutable" : "Mutable"} •{" "}
                    {rp.replicated ? "Replicated" : "Local"} •{" "}
                    {rp.isolated_copy ? "Isolated" : "Shared"}
                  </td>
                  <td style={{ fontSize: 12, maxWidth: 360 }}>
                    {rp.rule_trace.map((line, i) => (
                      <div key={i}>{line}</div>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <div className="card-title">
          <span>Backup Job History</span>
          <span className="badge badge-muted">{jobs.length} Jobs</span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Job ID</th>
                <th>End Time</th>
                <th>Status</th>
                <th>Target</th>
                <th>Size (GB)</th>
                <th>Duration (min)</th>
                <th>Error Code</th>
              </tr>
            </thead>
            <tbody>
              {jobs.slice(0, 25).map((j) => (
                <tr key={j.job_id}>
                  <td className="mono">{j.job_id}</td>
                  <td className="mono">{new Date(j.end_time).toISOString().replace("T", " ").slice(0, 19)}</td>
                  <td><StatusBadge value={j.status} /></td>
                  <td className="mono">{j.target_id}</td>
                  <td>{j.backup_size_gb}</td>
                  <td>{j.duration_minutes}</td>
                  <td className="mono" style={{ color: j.error_code ? "#f87171" : "var(--text-muted)" }}>
                    {j.error_code ?? "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
