import React from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Play, ShieldAlert, ShieldCheck } from "lucide-react";
import type { RecoveryTarget, SimulationResult, Workload } from "../types";
import { StatusBadge } from "./StatusBadge";

interface Props {
  workloads: Workload[];
  targets: RecoveryTarget[];
  latestSim: SimulationResult | null;
  onRunScn002: () => void;
  running: boolean;
}

const VERDICT_COLORS: Record<string, string> = {
  Met: "#10b981",
  "At risk": "#f59e0b",
  Failed: "#ef4444",
  Blocked: "#a855f7",
};

export const OverviewTab: React.FC<Props> = ({
  workloads,
  targets,
  latestSim,
  onRunScn002,
  running,
}) => {
  const tier1 = workloads.filter((w) => w.criticality === "Tier-1").length;
  const cleanVerified = workloads.filter(
    (w) =>
      w.latest_integrity_status === "VERIFIED" &&
      w.latest_malware_scan_status === "CLEAN"
  ).length;
  const missingClean = workloads.length - cleanVerified;
  const totalTb = targets.reduce((acc, t) => acc + t.capacity_tb, 0);
  const freeTb = targets.reduce((acc, t) => acc + t.available_tb, 0);

  const plans = latestSim?.workload_plans ?? [];
  const rpoMetCount = plans.filter(
    (p) => p.rpo_verdict === "Met" || p.rpo_verdict === "At risk"
  ).length;
  const rtoMetCount = plans.filter(
    (p) => p.rto_verdict === "Met" || p.rto_verdict === "At risk"
  ).length;

  const targetChartData = targets.map((t) => ({
    name: `${t.target_id} (${t.region})`,
    used: Number(t.used_tb.toFixed(1)),
    available: Number(t.available_tb.toFixed(1)),
  }));

  const verdictCounts = ["Met", "At risk", "Failed", "Blocked"].map((v) => ({
    name: v,
    value: plans.filter((p) => p.verdict === v).length,
  }));

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      <div className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
        <div>
          <div style={{ fontSize: 16, fontWeight: 700 }}>
            Enterprise Cyber-Recovery Readiness Estate
          </div>
          <div style={{ color: "var(--text-muted)", fontSize: 13 }}>
            Real-time inventory, backup trust, target capacity, and discrete-event RPO/RTO simulation over synthetic datasets.
          </div>
        </div>
        <button className="btn btn-primary" onClick={onRunScn002} disabled={running}>
          <Play size={15} />
          {running ? "Simulating SCN002..." : "Run SCN002 (Primary DC Failure)"}
        </button>
      </div>

      <div className="grid-4">
        <div className="card">
          <div className="kpi-label">Protected Workloads</div>
          <div className="kpi-value">{workloads.length}</div>
          <div className="kpi-sub">{tier1} Tier-1 mission-critical workloads</div>
        </div>
        <div className="card">
          <div className="kpi-label">Latest Backup Trust</div>
          <div className="kpi-value">
            {cleanVerified} / {workloads.length}
          </div>
          <div className="kpi-sub">
            {missingClean > 0 ? (
              <span style={{ color: "var(--amber)" }}>
                {missingClean} lack latest VERIFIED+CLEAN copy
              </span>
            ) : (
              "All latest backups verified & clean"
            )}
          </div>
        </div>
        <div className="card">
          <div className="kpi-label">Recovery Target Free Space</div>
          <div className="kpi-value">{freeTb.toFixed(0)} TB</div>
          <div className="kpi-sub">of {totalTb.toFixed(0)} TB total across {targets.length} targets</div>
        </div>
        <div className="card">
          <div className="kpi-label">Latest Simulation Status</div>
          <div className="kpi-value" style={{ fontSize: 20, marginTop: 8 }}>
            {latestSim ? (
              <StatusBadge value={latestSim.overall_verdict} />
            ) : (
              <span className="badge badge-muted">No run yet</span>
            )}
          </div>
          <div className="kpi-sub">
            {latestSim
              ? `${latestSim.scenario_id} • RPO ${rpoMetCount}/${plans.length} • RTO ${rtoMetCount}/${plans.length}`
              : "Run a scenario to measure RPO & RTO compliance"}
          </div>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-title">
            <span>Recovery Target Capacity (TB)</span>
            <span className="badge badge-blue">{targets.length} Targets</span>
          </div>
          <div style={{ height: 260 }}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={targetChartData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#263248" />
                <XAxis dataKey="name" stroke="#94a3b8" fontSize={11} />
                <YAxis stroke="#94a3b8" fontSize={11} />
                <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #263248" }} />
                <Bar dataKey="used" stackId="a" fill="#475569" name="Used TB" />
                <Bar dataKey="available" stackId="a" fill="#38bdf8" name="Available TB" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="card">
          <div className="card-title">
            <span>Latest Simulation Verdict Breakdown</span>
            {latestSim && <span className="mono">{latestSim.simulation_id}</span>}
          </div>
          {latestSim ? (
            <div style={{ display: "grid", gridTemplateColumns: "180px 1fr", gap: 12, alignItems: "center" }}>
              <div style={{ height: 220 }}>
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={verdictCounts.filter((x) => x.value > 0)}
                      dataKey="value"
                      nameKey="name"
                      innerRadius={45}
                      outerRadius={78}
                    >
                      {verdictCounts
                        .filter((x) => x.value > 0)
                        .map((entry) => (
                          <Cell key={entry.name} fill={VERDICT_COLORS[entry.name] ?? "#64748b"} />
                        ))}
                    </Pie>
                    <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #263248" }} />
                  </PieChart>
                </ResponsiveContainer>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {verdictCounts.map((vc) => (
                  <div key={vc.name} style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <StatusBadge value={vc.name} />
                    <strong>{vc.value} workload(s)</strong>
                  </div>
                ))}
                <div style={{ marginTop: 8, fontSize: 12, color: "var(--text-muted)" }}>
                  <ShieldAlert size={13} style={{ verticalAlign: "middle", marginRight: 4 }} />
                  {latestSim.bottleneck_summary}
                </div>
              </div>
            </div>
          ) : (
            <div className="alert alert-info">
              <ShieldCheck size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
              Click <strong>Run SCN002 (Primary DC Failure)</strong> above or open <strong>Scenario Simulator</strong> to compute RPO, RTO, and bottleneck metrics.
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
