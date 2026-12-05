import React, { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Play } from "lucide-react";
import { api } from "../api";
import type { RecoveryTarget, Role, Scenario, SimulationResult } from "../types";
import { StatusBadge } from "./StatusBadge";

interface SimProps {
  scenarios: Scenario[];
  targets: RecoveryTarget[];
  role: Role;
  latestSim: SimulationResult | null;
  onSimulated: (res: SimulationResult) => void;
}

export const SimulatorTab: React.FC<SimProps> = ({
  scenarios,
  targets,
  role,
  latestSim,
  onSimulated,
}) => {
  const [scenarioId, setScenarioId] = useState("SCN002");
  const [targetId, setTargetId] = useState("");
  const [bandwidth, setBandwidth] = useState("");
  const [concurrency, setConcurrency] = useState("");
  const [cleanRoomTb, setCleanRoomTb] = useState("");
  const [flagsText, setFlagsText] = useState("");
  const [seed, setSeed] = useState("42");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const selectedScenario = scenarios.find((s) => s.scenario_id === scenarioId);

  const run = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const payload: Record<string, unknown> = {
        scenario_id: scenarioId,
        seed: Number(seed) || 42,
      };
      if (targetId) payload.target_id = targetId;
      if (bandwidth) payload.bandwidth_mbps_override = Number(bandwidth);
      if (concurrency) payload.concurrency_override = Number(concurrency);
      if (cleanRoomTb !== "") payload.clean_room_capacity_tb_override = Number(cleanRoomTb);
      if (flagsText.trim()) {
        payload.condition_flags = flagsText
          .split(",")
          .map((x) => x.trim())
          .filter(Boolean);
      }
      const res = await api.simulate(payload, "simulator-ui", role);
      onSimulated(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <form className="card" onSubmit={run}>
        <div className="card-title">
          <span>Scenario Simulator</span>
          <span className="badge badge-blue">Deterministic Engine</span>
        </div>

        <div className="form-row" style={{ marginBottom: 12 }}>
          <div className="field">
            <label>Disaster / Cyber Scenario</label>
            <select
              className="select"
              value={scenarioId}
              onChange={(e) => setScenarioId(e.target.value)}
            >
              {scenarios.map((s) => (
                <option key={s.scenario_id} value={s.scenario_id}>
                  {s.scenario_id} — {s.scenario_name} ({s.scenario_type})
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>Target Override (Optional)</label>
            <select className="select" value={targetId} onChange={(e) => setTargetId(e.target.value)}>
              <option value="">Auto-select best eligible target</option>
              {targets.map((t) => (
                <option key={t.target_id} value={t.target_id}>
                  {t.target_id} — {t.target_name} ({t.region})
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>Bandwidth Override (Mbps)</label>
            <input
              className="input"
              type="number"
              min={1}
              placeholder="Default from target"
              value={bandwidth}
              onChange={(e) => setBandwidth(e.target.value)}
            />
          </div>
          <div className="field">
            <label>Concurrency Slots Override</label>
            <input
              className="input"
              type="number"
              min={1}
              placeholder="Default from target"
              value={concurrency}
              onChange={(e) => setConcurrency(e.target.value)}
            />
          </div>
          <div className="field">
            <label>Clean-Room Free TB Override</label>
            <input
              className="input"
              type="number"
              min={0}
              step="0.5"
              placeholder="Default from target"
              value={cleanRoomTb}
              onChange={(e) => setCleanRoomTb(e.target.value)}
            />
          </div>
          <div className="field">
            <label>Seed</label>
            <input
              className="input"
              type="number"
              value={seed}
              onChange={(e) => setSeed(e.target.value)}
            />
          </div>
        </div>

        <div className="form-row" style={{ marginBottom: 12 }}>
          <div className="field">
            <label>Condition Flags (comma-separated, optional)</label>
            <input
              className="input"
              placeholder="e.g. target_down:TGT004, region_down:India, add_dependency:WL009->WL001"
              value={flagsText}
              onChange={(e) => setFlagsText(e.target.value)}
            />
          </div>
          <div>
            <button className="btn btn-primary" type="submit" disabled={loading}>
              <Play size={14} /> {loading ? "Running Simulation..." : "Run Simulation"}
            </button>
          </div>
        </div>

        {selectedScenario && (
          <div className="alert alert-info" style={{ fontSize: 12 }}>
            <strong>{selectedScenario.scenario_name}:</strong> {selectedScenario.description} •{" "}
            Incident: <span className="mono">{selectedScenario.incident_time}</span> •{" "}
            Affected: <span className="mono">{selectedScenario.affected_workloads.join(", ")}</span> •{" "}
            Unavailable regions: {selectedScenario.unavailable_regions.join(", ") || "None"} •{" "}
            Required target type: {selectedScenario.required_target_type ?? "Any"}
          </div>
        )}
      </form>

      {error && <div className="alert alert-error">{error}</div>}

      {latestSim && (
        <div className="card">
          <div className="card-title">
            <span>
              Simulation Result — <span className="mono">{latestSim.simulation_id}</span> ({latestSim.scenario_id})
            </span>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <span className={`badge ${latestSim.plausibility_passed === false ? "badge-amber" : "badge-green"}`}>
                {latestSim.plausibility_passed === false ? "Plausibility Warnings" : "Plausibility Verified"}
              </span>
              <StatusBadge value={latestSim.overall_verdict} />
            </div>
          </div>

          <div className="grid-4" style={{ marginBottom: 14 }}>
            <div className="card" style={{ padding: 10 }}>
              <div className="kpi-label">Affected (Direct / Indirect)</div>
              <div style={{ fontSize: 18, fontWeight: 700 }}>
                {latestSim.directly_affected_count ?? latestSim.workload_plans.length} / {latestSim.indirectly_affected_count ?? 0}
              </div>
              <div className="kpi-sub">Recoverable: {latestSim.recovered_count ?? 0}</div>
            </div>
            <div className="card" style={{ padding: 10 }}>
              <div className="kpi-label">Verdicts (Met / Risk / Fail / Blk)</div>
              <div style={{ fontSize: 16, fontWeight: 700 }} className="mono">
                {latestSim.met_count ?? 0} / {latestSim.at_risk_count ?? 0} / {latestSim.failed_count ?? 0} / {latestSim.blocked_count ?? 0}
              </div>
            </div>
            <div className="card" style={{ padding: 10 }}>
              <div className="kpi-label">Aggregate Makespan (App RTO)</div>
              <div style={{ fontSize: 18, fontWeight: 700 }}>
                {String(latestSim.application_rto_summary?.makespan_minutes ?? "—")} min
              </div>
              <div className="kpi-sub">Critical path: {latestSim.critical_path_minutes ?? 0} min</div>
            </div>
            <div className="card" style={{ padding: 10 }}>
              <div className="kpi-label">Worst-Case Data Loss (RPO)</div>
              <div style={{ fontSize: 18, fontWeight: 700 }}>
                {String(latestSim.application_rpo_summary?.worst_case_rpo_minutes ?? "—")} min
              </div>
            </div>
          </div>

          <div style={{ marginBottom: 10, fontSize: 13 }}>
            <strong>Bottleneck:</strong> {latestSim.bottleneck_summary}
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Workload</th>
                  <th>Wave</th>
                  <th>Selected RP</th>
                  <th>Target</th>
                  <th>RPO (est / obj)</th>
                  <th>RTO (est / obj)</th>
                  <th>P50 / P90 (P miss)</th>
                  <th>Verdict</th>
                  <th>Explainability</th>
                </tr>
              </thead>
              <tbody>
                {latestSim.workload_plans.slice(0, 50).map((p) => (
                  <tr key={p.workload_id}>
                    <td>
                      <strong className="mono">{p.workload_id}</strong>
                      <div style={{ fontSize: 11, color: "var(--text-muted)" }}>{p.workload_name}</div>
                    </td>
                    <td>{p.wave}</td>
                    <td className="mono">{p.selected_recovery_point_id ?? "None"}</td>
                    <td className="mono">{p.selected_target_id ?? "None"}</td>
                    <td className="mono">
                      {p.rpo_estimated_minutes ?? "—"} / {p.rpo_objective_minutes ?? "—"}m
                    </td>
                    <td className="mono">
                      {p.verdict === "Blocked" ? "Blocked" : `${p.rto_breakdown.total_minutes}m`} / {p.rto_objective_minutes ?? "—"}m
                    </td>
                    <td className="mono">
                      {p.verdict === "Blocked"
                        ? "—"
                        : `${p.rto_breakdown.p50_minutes} / ${p.rto_breakdown.p90_minutes}m${
                            p.rto_breakdown.exceed_target_probability != null
                              ? ` (${Math.round(p.rto_breakdown.exceed_target_probability * 100)}%)`
                              : ""
                          }`}
                    </td>
                    <td><StatusBadge value={p.verdict} /></td>
                    <td style={{ fontSize: 12, maxWidth: 380 }}>{p.explanation}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {latestSim.workload_plans.length > 50 && (
            <div style={{ marginTop: 8, fontSize: 12, color: "var(--text-muted)" }}>
              Showing first 50 of {latestSim.workload_plans.length} workloads (full results available in downloadable JSON/HTML report).
            </div>
          )}

          {latestSim.corrective_actions.length > 0 && (
            <div style={{ marginTop: 14 }}>
              <strong>Engine Recommendations:</strong>
              <ul style={{ margin: "6px 0 0 18px", fontSize: 13 }}>
                {latestSim.corrective_actions.map((act, i) => (
                  <li key={i}>{act}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export const PlannerTab: React.FC<{ latestSim: SimulationResult | null }> = ({ latestSim }) => {
  if (!latestSim) {
    return (
      <div className="alert alert-info">
        Run a simulation in <strong>Overview</strong> or <strong>Scenario Simulator</strong> to view the recovery schedule, Gantt timeline, and target utilization.
      </div>
    );
  }

  const ganttData = latestSim.workload_plans
    .filter((p) => p.verdict !== "Blocked")
    .map((p) => ({
      name: `${p.workload_id} (W${p.wave})`,
      queue: p.rto_breakdown.queue_minutes,
      retrieve: p.rto_breakdown.retrieve_minutes,
      transfer: p.rto_breakdown.transfer_minutes,
      restore: p.rto_breakdown.restore_minutes,
      dep_wait: p.rto_breakdown.dependency_wait_minutes,
      validate: p.rto_breakdown.validate_minutes,
    }));

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="card">
        <div className="card-title">
          <span>Recovery Schedule & Stage Breakdown (Modeled Minutes)</span>
          <span className="mono">
            Critical Path: {latestSim.critical_path.join(" → ") || "None"} ({latestSim.critical_path_minutes ?? 0} min)
          </span>
        </div>
        <div style={{ height: 320 }}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={ganttData} layout="vertical" margin={{ left: 30 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#263248" />
              <XAxis type="number" stroke="#94a3b8" fontSize={11} unit="m" />
              <YAxis type="category" dataKey="name" stroke="#94a3b8" fontSize={11} width={95} />
              <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #263248" }} />
              <Bar dataKey="queue" stackId="a" fill="#64748b" name="Queue" />
              <Bar dataKey="retrieve" stackId="a" fill="#a855f7" name="Retrieve" />
              <Bar dataKey="transfer" stackId="a" fill="#38bdf8" name="Transfer" />
              <Bar dataKey="restore" stackId="a" fill="#10b981" name="Restore" />
              <Bar dataKey="dep_wait" stackId="a" fill="#f59e0b" name="Dep Wait" />
              <Bar dataKey="validate" stackId="a" fill="#22d3ee" name="Validate" />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-title">Recovery Waves</div>
          {Object.entries(latestSim.recovery_waves).map(([wave, ids]) => (
            <div key={wave} style={{ marginBottom: 8 }}>
              <span className="badge badge-blue" style={{ marginRight: 8 }}>Wave {wave}</span>
              <span className="mono">{ids.join(", ")}</span>
            </div>
          ))}
        </div>
        <div className="card">
          <div className="card-title">Target Resource Utilization</div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Target</th>
                  <th>Assigned</th>
                  <th>Busy (min)</th>
                  <th>Space Used</th>
                </tr>
              </thead>
              <tbody>
                {latestSim.target_utilization.map((tu) => (
                  <tr key={tu.target_id}>
                    <td className="mono">{tu.target_id} ({tu.region})</td>
                    <td className="mono">{tu.assigned_workloads.join(", ") || "—"}</td>
                    <td>{tu.busy_minutes}</td>
                    <td>{tu.used_by_run_gb} GB ({tu.capacity_utilization_pct}%)</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
};
