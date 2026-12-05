import React, { useMemo, useState } from "react";
import {
  Background,
  Controls,
  MarkerType,
  ReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { DependencyEdge, SimulationResult, Workload } from "../types";
import { StatusBadge } from "./StatusBadge";

interface Props {
  workloads: Workload[];
  dependencies: DependencyEdge[];
  latestSim: SimulationResult | null;
}

export const DependencyTab: React.FC<Props> = ({
  workloads,
  dependencies,
  latestSim,
}) => {
  const [selectedId, setSelectedId] = useState<string>("WL020");

  const { nodes, edges, upstreamMap, downstreamMap, waveById } = useMemo(() => {
    const connected = new Set<string>();
    const up = new Map<string, string[]>();
    const down = new Map<string, string[]>();
    for (const d of dependencies) {
      connected.add(d.workload_id);
      connected.add(d.depends_on_workload_id);
      up.set(d.workload_id, [...(up.get(d.workload_id) ?? []), d.depends_on_workload_id]);
      down.set(
        d.depends_on_workload_id,
        [...(down.get(d.depends_on_workload_id) ?? []), d.workload_id]
      );
    }

    // Compute topological waves over dependency edges (prerequisite -> dependent)
    const waveMap = new Map<string, number>();
    const ids = workloads.map((w) => w.workload_id).filter((id) => connected.has(id));
    const calcWave = (id: string, stack = new Set<string>()): number => {
      if (waveMap.has(id)) return waveMap.get(id)!;
      if (stack.has(id)) return 1;
      stack.add(id);
      const prereqs = up.get(id) ?? [];
      const w = prereqs.length === 0 ? 1 : 1 + Math.max(...prereqs.map((p) => calcWave(p, stack)));
      waveMap.set(id, w);
      return w;
    };
    ids.forEach((id) => calcWave(id));

    const byWave = new Map<number, string[]>();
    ids.forEach((id) => {
      const w = waveMap.get(id) ?? 1;
      byWave.set(w, [...(byWave.get(w) ?? []), id]);
    });

    const planById = new Map((latestSim?.workload_plans ?? []).map((p) => [p.workload_id, p]));
    const cycleSet = new Set((latestSim?.circular_dependencies ?? []).flat());

    const rfNodes: Node[] = [];
    Array.from(byWave.keys())
      .sort((a, b) => a - b)
      .forEach((wave) => {
        const list = (byWave.get(wave) ?? []).sort();
        list.forEach((id, idx) => {
          const wl = workloads.find((w) => w.workload_id === id);
          const plan = planById.get(id);
          const inCycle = cycleSet.has(id);
          const isSelected = id === selectedId;
          let border = "#334155";
          if (inCycle) border = "#ef4444";
          else if (isSelected) border = "#38bdf8";
          else if (plan?.verdict === "Met") border = "#10b981";
          else if (plan?.verdict === "At risk") border = "#f59e0b";
          else if (plan?.verdict === "Failed" || plan?.verdict === "Blocked") border = "#ef4444";

          rfNodes.push({
            id,
            position: { x: (wave - 1) * 260 + 20, y: idx * 105 + 20 },
            data: {
              label: `${id}: ${wl?.workload_name ?? id}\nWave ${wave}${plan ? ` • ${plan.verdict}` : ""}`,
            },
            style: {
              background: isSelected ? "#0f2942" : "#161f33",
              color: "#f1f5f9",
              border: `2px solid ${border}`,
              borderRadius: 8,
              padding: "8px 10px",
              fontSize: 12,
              width: 210,
              whiteSpace: "pre-line",
            },
          });
        });
      });

    const rfEdges: Edge[] = dependencies.map((d) => ({
      id: d.dependency_id,
      source: d.depends_on_workload_id,
      target: d.workload_id,
      label: d.dependency_type,
      animated: d.depends_on_workload_id === selectedId || d.workload_id === selectedId,
      markerEnd: { type: MarkerType.ArrowClosed, color: "#38bdf8" },
      style: {
        stroke:
          d.depends_on_workload_id === selectedId || d.workload_id === selectedId
            ? "#38bdf8"
            : "#64748b",
        strokeWidth: 2,
      },
      labelStyle: { fill: "#cbd5e1", fontSize: 10 },
      labelBgStyle: { fill: "#0b1120" },
    }));

    return {
      nodes: rfNodes,
      edges: rfEdges,
      upstreamMap: up,
      downstreamMap: down,
      waveById: waveMap,
    };
  }, [workloads, dependencies, latestSim, selectedId]);

  const selectedWorkload = workloads.find((w) => w.workload_id === selectedId);
  const directUp = upstreamMap.get(selectedId) ?? [];
  const directDown = downstreamMap.get(selectedId) ?? [];

  const getTransitive = (start: string, map: Map<string, string[]>) => {
    const visited = new Set<string>();
    const queue = [...(map.get(start) ?? [])];
    while (queue.length > 0) {
      const cur = queue.shift()!;
      if (visited.has(cur)) continue;
      visited.add(cur);
      for (const nxt of map.get(cur) ?? []) queue.push(nxt);
    }
    return Array.from(visited).sort();
  };

  const allUpstream = getTransitive(selectedId, upstreamMap);
  const allDownstream = getTransitive(selectedId, downstreamMap);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="card">
        <div className="card-title">
          <span>Dependency Explorer (Prerequisite → Dependent)</span>
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            {latestSim?.circular_dependencies?.length ? (
              <StatusBadge value="Blocked" />
            ) : (
              <span className="badge badge-green">Acyclic (0 Cycles)</span>
            )}
            <span className="badge badge-blue">{dependencies.length} Edges</span>
          </div>
        </div>
        <div style={{ height: 470, background: "#090e1a", borderRadius: 8, border: "1px solid var(--border)" }}>
          <ReactFlow
            nodes={nodes}
            edges={edges}
            fitView
            onNodeClick={(_, node) => setSelectedId(node.id)}
          >
            <Background color="#1e293b" gap={18} />
            <Controls />
          </ReactFlow>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <div className="card-title">
            <span>Selected Workload: {selectedId}</span>
            <select
              className="select"
              style={{ width: 240 }}
              value={selectedId}
              onChange={(e) => setSelectedId(e.target.value)}
            >
              {workloads.map((w) => (
                <option key={w.workload_id} value={w.workload_id}>
                  {w.workload_id} — {w.workload_name}
                </option>
              ))}
            </select>
          </div>
          {selectedWorkload && (
            <div style={{ display: "flex", flexDirection: "column", gap: 8, fontSize: 13 }}>
              <div>
                <strong>{selectedWorkload.workload_name}</strong> ({selectedWorkload.application}) •{" "}
                <span className="badge badge-muted">Wave {waveById.get(selectedId) ?? 1}</span>
              </div>
              <div style={{ color: "var(--text-muted)" }}>
                Owner: {selectedWorkload.business_owner} • Platform: {selectedWorkload.platform} • Region: {selectedWorkload.region}
              </div>
              <div>
                <strong>Direct Prerequisites (must recover first):</strong>{" "}
                {directUp.length ? directUp.join(", ") : "None (Wave 1 root)"}
              </div>
              <div>
                <strong>All Upstream Chain:</strong>{" "}
                {allUpstream.length ? allUpstream.join(" → ") : "None"}
              </div>
            </div>
          )}
        </div>

        <div className="card">
          <div className="card-title">Blast Radius & Downstream Impact</div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8, fontSize: 13 }}>
            <div>
              <strong>Direct Dependents:</strong>{" "}
              {directDown.length ? directDown.join(", ") : "None"}
            </div>
            <div>
              <strong>Total Downstream (Direct + Indirect):</strong>{" "}
              {allDownstream.length ? allDownstream.join(", ") : "None"}
            </div>
            <div style={{ color: "var(--text-muted)", fontSize: 12 }}>
              If {selectedId} is blocked or delayed, {allDownstream.length} downstream workload(s) wait before coming online.
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
