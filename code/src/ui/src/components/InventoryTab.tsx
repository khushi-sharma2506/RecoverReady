import React, { useMemo, useState } from "react";
import { Search } from "lucide-react";
import type { Workload } from "../types";
import { StatusBadge } from "./StatusBadge";

interface Props {
  workloads: Workload[];
  onInspectWorkload: (workloadId: string) => void;
}

export const InventoryTab: React.FC<Props> = ({ workloads, onInspectWorkload }) => {
  const [query, setQuery] = useState("");
  const [tier, setTier] = useState("ALL");
  const [region, setRegion] = useState("ALL");

  const regions = useMemo(
    () => ["ALL", ...Array.from(new Set(workloads.map((w) => w.region)))],
    [workloads]
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return workloads.filter((w) => {
      if (tier !== "ALL" && w.criticality !== tier) return false;
      if (region !== "ALL" && w.region !== region) return false;
      if (
        q &&
        !`${w.workload_id} ${w.workload_name} ${w.application} ${w.platform} ${w.business_owner}`
          .toLowerCase()
          .includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [workloads, query, tier, region]);

  return (
    <div className="card">
      <div className="card-title">
        <span>Workload Inventory & Protection Policies</span>
        <span className="badge badge-blue">{filtered.length} of {workloads.length}</span>
      </div>

      <div className="form-row" style={{ marginBottom: 14 }}>
        <div className="field">
          <label>Search Workload / Platform / Owner</label>
          <div style={{ position: "relative" }}>
            <input
              className="input"
              placeholder="e.g. Core Banking, Oracle, WL001..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
        </div>
        <div className="field">
          <label>Criticality Tier</label>
          <select className="select" value={tier} onChange={(e) => setTier(e.target.value)}>
            <option value="ALL">All Tiers</option>
            <option value="Tier-1">Tier-1</option>
            <option value="Tier-2">Tier-2</option>
            <option value="Tier-3">Tier-3</option>
          </select>
        </div>
        <div className="field">
          <label>Region</label>
          <select className="select" value={region} onChange={(e) => setRegion(e.target.value)}>
            {regions.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>ID</th>
              <th>Workload & App</th>
              <th>Criticality</th>
              <th>Platform / Region</th>
              <th>Size (GB)</th>
              <th>RPO / RTO Target</th>
              <th>Backup Policy</th>
              <th>Latest Copy</th>
              <th>Action</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((w) => (
              <tr key={w.workload_id}>
                <td className="mono">{w.workload_id}</td>
                <td>
                  <strong>{w.workload_name}</strong>
                  <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                    {w.application} • {w.business_owner}
                  </div>
                </td>
                <td>
                  <StatusBadge value={w.criticality === "Tier-1" ? "Failed" : w.criticality === "Tier-2" ? "At risk" : "Met"} />
                  <div style={{ fontSize: 11, marginTop: 2 }}>{w.criticality}</div>
                </td>
                <td>
                  {w.platform}
                  <div style={{ fontSize: 11, color: "var(--text-muted)" }}>{w.region}</div>
                </td>
                <td>{w.data_size_gb.toLocaleString()}</td>
                <td className="mono">
                  {w.rpo_minutes}m / {w.rto_minutes}m
                </td>
                <td>
                  {w.policy ? (
                    <>
                      <strong>{w.policy.policy_name}</strong>
                      <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                        every {w.policy.interval_hours}h • {w.policy.retention_days}d •{" "}
                        {w.policy.immutability_enabled ? "Immutable" : "Mutable"}
                      </div>
                    </>
                  ) : (
                    "None"
                  )}
                </td>
                <td>
                  <div className="mono">{w.latest_recovery_point_id ?? "None"}</div>
                  <div style={{ display: "flex", gap: 4, marginTop: 4, flexWrap: "wrap" }}>
                    <StatusBadge value={w.latest_integrity_status} />
                    <StatusBadge value={w.latest_malware_scan_status} />
                  </div>
                </td>
                <td>
                  <button
                    className="btn"
                    style={{ padding: "5px 10px", fontSize: 12 }}
                    onClick={() => onInspectWorkload(w.workload_id)}
                  >
                    <Search size={13} /> Inspect
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};
