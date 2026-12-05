import React, { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { GitCompare } from "lucide-react";
import { api } from "../api";
import type {
  RecoveryTarget,
  Role,
  Scenario,
  SimulationResult,
  SimulationSummaryItem,
} from "../types";
import { StatusBadge } from "./StatusBadge";

interface Props {
  scenarios: Scenario[];
  targets: RecoveryTarget[];
  simulations: SimulationSummaryItem[];
  role: Role;
  onSimulated: (res: SimulationResult) => void;
}

export const WhatIfTab: React.FC<Props> = ({
  scenarios,
  targets,
  simulations,
  role,
  onSimulated,
}) => {
  const [scenarioId, setScenarioId] = useState("SCN002");
  const [baselineId, setBaselineId] = useState("");
  const [targetId, setTargetId] = useState("");
  const [bandwidth, setBandwidth] = useState(1600);
  const [concurrency, setConcurrency] = useState(8);
  const [cleanRoomTb, setCleanRoomTb] = useState(80);
  const [schedPolicy, setSchedPolicy] = useState("tier_weighted");
  const [rpoOverride, setRpoOverride] = useState("");
  const [rtoOverride, setRtoOverride] = useState("");
  const [result, setResult] = useState<SimulationResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const runComparison = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const payload: Record<string, unknown> = {
        scenario_id: scenarioId,
        bandwidth_mbps_override: bandwidth,
        concurrency_override: concurrency,
        clean_room_capacity_tb_override: cleanRoomTb,
        scheduling_policy: schedPolicy,
      };
      if (baselineId) payload.baseline_simulation_id = baselineId;
      if (targetId) payload.target_id = targetId;
      if (rpoOverride) payload.rpo_target_override_minutes = Number(rpoOverride);
      if (rtoOverride) payload.rto_target_override_minutes = Number(rtoOverride);

      const res = await api.whatIf(payload, "whatif-ui", role);
      setResult(res);
      onSimulated(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  const comp = result?.comparison;
  const chartData =
    comp?.workload_deltas.map((d) => ({
      workload: d.workload_id,
      baselineRto: d.baseline_rto_minutes ?? 0,
      modifiedRto: d.modified_rto_minutes ?? 0,
    })) ?? [];

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <form className="card" onSubmit={runComparison}>
        <div className="card-title">
          <span>What-If Capacity, Bandwidth & Policy Comparison</span>
          <span className="badge badge-blue">Baseline vs Modified</span>
        </div>

        <div className="form-row" style={{ marginBottom: 14 }}>
          <div className="field">
            <label>Scenario</label>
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
          <div className="field">
            <label>Baseline Simulation (Optional)</label>
            <select
              className="select"
              value={baselineId}
              onChange={(e) => setBaselineId(e.target.value)}
            >
              <option value="">Auto-compute un-modified baseline</option>
              {simulations.map((s) => (
                <option key={s.simulation_id} value={s.simulation_id}>
                  {s.simulation_id} ({s.scenario_id} • {s.overall_verdict})
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>Target Scope</label>
            <select className="select" value={targetId} onChange={(e) => setTargetId(e.target.value)}>
              <option value="">All eligible targets</option>
              {targets.map((t) => (
                <option key={t.target_id} value={t.target_id}>
                  {t.target_id} — {t.target_name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>Scheduling Policy</label>
            <select
              className="select"
              value={schedPolicy}
              onChange={(e) => setSchedPolicy(e.target.value)}
            >
              <option value="tier_weighted">Tier-Weighted Priority</option>
              <option value="rto_first">Tightest RTO First</option>
              <option value="size_first">Smallest Data Size First</option>
            </select>
          </div>
        </div>

        <div className="form-row" style={{ marginBottom: 14 }}>
          <div className="field">
            <label>Bandwidth Override: {bandwidth} Mbps</label>
            <input
              type="range"
              min={100}
              max={5000}
              step={100}
              value={bandwidth}
              onChange={(e) => setBandwidth(Number(e.target.value))}
              style={{ width: "100%" }}
            />
          </div>
          <div className="field">
            <label>Concurrent Slots: {concurrency}</label>
            <input
              type="range"
              min={1}
              max={16}
              step={1}
              value={concurrency}
              onChange={(e) => setConcurrency(Number(e.target.value))}
              style={{ width: "100%" }}
            />
          </div>
          <div className="field">
            <label>Clean-Room Free TB: {cleanRoomTb} TB</label>
            <input
              type="range"
              min={1}
              max={200}
              step={1}
              value={cleanRoomTb}
              onChange={(e) => setCleanRoomTb(Number(e.target.value))}
              style={{ width: "100%" }}
            />
          </div>
          <div className="field">
            <label>RPO / RTO Target Override (min)</label>
            <div style={{ display: "flex", gap: 6 }}>
              <input
                className="input"
                type="number"
                placeholder="RPO"
                value={rpoOverride}
                onChange={(e) => setRpoOverride(e.target.value)}
              />
              <input
                className="input"
                type="number"
                placeholder="RTO"
                value={rtoOverride}
                onChange={(e) => setRtoOverride(e.target.value)}
              />
            </div>
          </div>
          <div>
            <button className="btn btn-primary" type="submit" disabled={loading}>
              <GitCompare size={14} /> {loading ? "Comparing..." : "Run What-If"}
            </button>
          </div>
        </div>
      </form>

      {error && <div className="alert alert-error">{error}</div>}

      {comp && (
        <>
          <div className="card">
            <div className="card-title">
              <span>Comparison Summary</span>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <StatusBadge value={comp.baseline_verdict} />
                <span>→</span>
                <StatusBadge value={comp.modified_verdict} />
              </div>
            </div>
            <div style={{ fontSize: 13, marginBottom: 8 }}>{comp.summary}</div>
            <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
              <strong>Bottleneck Before:</strong> {comp.bottleneck_before}
              <br />
              <strong>Bottleneck After:</strong> {comp.bottleneck_after}
            </div>
          </div>

          <div className="card">
            <div className="card-title">Baseline vs Modified Estimated RTO (Minutes)</div>
            <div style={{ height: 260 }}>
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#263248" />
                  <XAxis dataKey="workload" stroke="#94a3b8" fontSize={11} />
                  <YAxis stroke="#94a3b8" fontSize={11} unit="m" />
                  <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #263248" }} />
                  <Legend />
                  <Bar dataKey="baselineRto" fill="#64748b" name="Baseline RTO (min)" />
                  <Bar dataKey="modifiedRto" fill="#38bdf8" name="Modified RTO (min)" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="card">
            <div className="card-title">Per-Workload Delta</div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Workload</th>
                    <th>Status Change</th>
                    <th>Target</th>
                    <th>RPO Delta (min)</th>
                    <th>RTO Before → After (Delta)</th>
                  </tr>
                </thead>
                <tbody>
                  {comp.workload_deltas.map((d) => (
                    <tr key={d.workload_id}>
                      <td>
                        <strong className="mono">{d.workload_id}</strong>{" "}
                        <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                          {d.workload_name}
                        </span>
                      </td>
                      <td>
                        <StatusBadge value={d.baseline_verdict} /> →{" "}
                        <StatusBadge value={d.modified_verdict} />
                      </td>
                      <td className="mono">
                        {d.baseline_target_id ?? "—"} → {d.modified_target_id ?? "—"}
                      </td>
                      <td className="mono">{d.rpo_delta_minutes ?? 0}</td>
                      <td className="mono">
                        {d.baseline_rto_minutes ?? "—"} → {d.modified_rto_minutes ?? "—"} (
                        <span
                          style={{
                            color:
                              (d.rto_delta_minutes ?? 0) < 0
                                ? "#34d399"
                                : (d.rto_delta_minutes ?? 0) > 0
                                ? "#f87171"
                                : "var(--text-muted)",
                          }}
                        >
                          {d.rto_delta_minutes ?? 0}m
                        </span>
                        )
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </div>
  );
};
