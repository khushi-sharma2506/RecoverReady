import React, { useEffect, useState } from "react";
import {
  Activity,
  Database,
  FileText,
  GitBranch,
  GitCompare,
  HardDrive,
  LayoutDashboard,
  PlayCircle,
  Shield,
  ShieldAlert,
} from "lucide-react";
import { api } from "./api";
import { BackupIntelTab } from "./components/BackupIntelTab";
import { DependencyTab } from "./components/DependencyTab";
import { InventoryTab } from "./components/InventoryTab";
import { OverviewTab } from "./components/OverviewTab";
import { ReportsAuditTab } from "./components/ReportsAuditTab";
import { RestoreTab } from "./components/RestoreTab";
import {
  PlannerTab,
  SimulatorTab,
} from "./components/SimulatorAndPlannerTabs";
import { WhatIfTab } from "./components/WhatIfTab";
import type {
  DependencyEdge,
  RecoveryTarget,
  Role,
  Scenario,
  SimulationResult,
  SimulationSummaryItem,
  Workload,
} from "./types";

type TabKey =
  | "overview"
  | "inventory"
  | "backup"
  | "dependencies"
  | "simulator"
  | "planner"
  | "whatif"
  | "restore"
  | "reports";

const NAV_ITEMS: Array<{ key: TabKey; label: string; icon: React.ReactNode }> = [
  { key: "overview", label: "Overview", icon: <LayoutDashboard size={16} /> },
  { key: "inventory", label: "Workload Inventory", icon: <HardDrive size={16} /> },
  { key: "backup", label: "Backup Intelligence", icon: <Database size={16} /> },
  { key: "dependencies", label: "Dependency Explorer", icon: <GitBranch size={16} /> },
  { key: "simulator", label: "Scenario Simulator", icon: <PlayCircle size={16} /> },
  { key: "planner", label: "Recovery Planning", icon: <Activity size={16} /> },
  { key: "whatif", label: "What-If Comparison", icon: <GitCompare size={16} /> },
  { key: "restore", label: "Controlled Restore", icon: <ShieldAlert size={16} /> },
  { key: "reports", label: "Reports & Audit", icon: <FileText size={16} /> },
];

export function App() {
  const [tab, setTab] = useState<TabKey>("overview");
  const [role, setRole] = useState<Role>("BackupEngineer");
  const [workloads, setWorkloads] = useState<Workload[]>([]);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [targets, setTargets] = useState<RecoveryTarget[]>([]);
  const [dependencies, setDependencies] = useState<DependencyEdge[]>([]);
  const [simulations, setSimulations] = useState<SimulationSummaryItem[]>([]);
  const [latestSim, setLatestSim] = useState<SimulationResult | null>(null);
  const [selectedWorkloadId, setSelectedWorkloadId] = useState<string>("WL001");
  const [loading, setLoading] = useState(true);
  const [runningScn002, setRunningScn002] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refreshSimulations = async () => {
    const res = await api.simulations();
    setSimulations(res.items);
    if (res.items.length > 0 && !latestSim) {
      const full = await api.getSimulation(res.items[0].simulation_id);
      setLatestSim(full);
    }
  };

  useEffect(() => {
    let active = true;
    setLoading(true);
    Promise.all([
      api.workloads(),
      api.scenarios(),
      api.targets(),
      api.dependencies(),
      api.simulations(),
    ])
      .then(async ([wl, scn, tgt, dep, sim]) => {
        if (!active) return;
        setWorkloads(wl.items);
        setScenarios(scn.items);
        setTargets(tgt.items);
        setDependencies(dep.items);
        setSimulations(sim.items);
        if (wl.items.length > 0) setSelectedWorkloadId(wl.items[0].workload_id);
        if (sim.items.length > 0) {
          const full = await api.getSimulation(sim.items[0].simulation_id);
          if (active) setLatestSim(full);
        }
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
  }, []);

  const handleSimulated = (res: SimulationResult) => {
    setLatestSim(res);
    refreshSimulations().catch(() => {});
  };

  const runScn002 = async () => {
    setRunningScn002(true);
    setError(null);
    try {
      const res = await api.simulate({ scenario_id: "SCN002", seed: 42 }, "demo-lead", role);
      handleSimulated(res);
      setTab("simulator");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRunningScn002(false);
    }
  };

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-title">
            <Shield size={20} color="#38bdf8" />
            RecoverReady
          </div>
          <div className="brand-sub">Cyber Recovery Readiness & Simulator</div>
        </div>

        <nav className="nav-list">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.key}
              className={`nav-btn ${tab === item.key ? "active" : ""}`}
              onClick={() => setTab(item.key)}
            >
              {item.icon}
              <span>{item.label}</span>
            </button>
          ))}
        </nav>

        <div style={{ marginTop: "auto", padding: "8px 10px", borderTop: "1px solid var(--border)", fontSize: 11, color: "var(--text-muted)" }}>
          <div>Guardrail: <strong style={{ color: "#34d399" }}>SIMULATION_ONLY</strong></div>
          <div>Watermark: <span className="mono">RR-SYNTHETIC</span></div>
          <div>API Docs: <a href="/docs" target="_blank" rel="noreferrer" style={{ color: "var(--accent)" }}>/docs</a></div>
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <strong>{NAV_ITEMS.find((n) => n.key === tab)?.label}</strong>
            <span className="badge badge-green">SIMULATION_ONLY • RR-SYNTHETIC</span>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <span style={{ fontSize: 12, color: "var(--text-muted)" }}>Active RBAC Role:</span>
            <select
              className="select"
              style={{ width: 170 }}
              value={role}
              onChange={(e) => setRole(e.target.value as Role)}
            >
              <option value="BackupEngineer">BackupEngineer</option>
              <option value="AppOwner">AppOwner</option>
              <option value="RecoveryApprover">RecoveryApprover</option>
              <option value="Viewer">Viewer (Read-Only)</option>
            </select>
          </div>
        </header>

        <main className="content">
          {error && <div className="alert alert-error">{error}</div>}
          {loading ? (
            <div className="alert alert-info">Loading synthetic inventory and simulation state from backend API...</div>
          ) : (
            <>
              {tab === "overview" && (
                <OverviewTab
                  workloads={workloads}
                  targets={targets}
                  latestSim={latestSim}
                  onRunScn002={runScn002}
                  running={runningScn002}
                />
              )}
              {tab === "inventory" && (
                <InventoryTab
                  workloads={workloads}
                  onInspectWorkload={(wid) => {
                    setSelectedWorkloadId(wid);
                    setTab("backup");
                  }}
                />
              )}
              {tab === "backup" && (
                <BackupIntelTab
                  workloads={workloads}
                  scenarios={scenarios}
                  selectedWorkloadId={selectedWorkloadId}
                  onSelectWorkload={setSelectedWorkloadId}
                />
              )}
              {tab === "dependencies" && (
                <DependencyTab
                  workloads={workloads}
                  dependencies={dependencies}
                  latestSim={latestSim}
                />
              )}
              {tab === "simulator" && (
                <SimulatorTab
                  scenarios={scenarios}
                  targets={targets}
                  role={role}
                  latestSim={latestSim}
                  onSimulated={handleSimulated}
                />
              )}
              {tab === "planner" && <PlannerTab latestSim={latestSim} />}
              {tab === "whatif" && (
                <WhatIfTab
                  scenarios={scenarios}
                  targets={targets}
                  simulations={simulations}
                  role={role}
                  onSimulated={handleSimulated}
                />
              )}
              {tab === "restore" && (
                <RestoreTab
                  workloads={workloads}
                  targets={targets}
                  scenarios={scenarios}
                  role={role}
                  onChanged={() => refreshSimulations().catch(() => {})}
                />
              )}
              {tab === "reports" && <ReportsAuditTab simulations={simulations} />}
            </>
          )}
        </main>
      </div>
    </div>
  );
}

export default App;
